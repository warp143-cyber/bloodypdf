"""Translate one immutable snapshot of the window into a local CLI invocation."""

import hashlib
import json
import os
from pathlib import Path
import secrets
import signal
import stat
import subprocess
import sys
import tempfile
from threading import Lock, Thread

SOURCE_LIMIT = 512 * 1024 * 1024

if os.name == "nt":
    import ctypes
    from ctypes import wintypes

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.CreateEventW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR)
    _kernel32.CreateEventW.restype = wintypes.HANDLE
    _kernel32.SetEvent.argtypes = _kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    _kernel32.SetEvent.restype = _kernel32.CloseHandle.restype = wintypes.BOOL

    def _create_event(name):
        """Create an unsignaled manual-reset event. Never adopt one that already exists."""
        event = _kernel32.CreateEventW(None, True, False, name)
        error = ctypes.get_last_error()
        if not event:
            raise ctypes.WinError(error)
        if error == 183:  # ERROR_ALREADY_EXISTS
            _kernel32.CloseHandle(event)
            raise ctypes.WinError(error)
        return event

    def _set_event(event):
        if not _kernel32.SetEvent(event):
            raise ctypes.WinError(ctypes.get_last_error())


def arguments(action, source, options):
    if not source:
        raise ValueError("Choose a PDF first.")
    family = "forms" if action in ("inspect", "validate", "fill", "flatten", "label") else "security"
    args = [family, action, source]
    if action == "inspect":
        args.append("--check-fill")
    if action == "label":
        for key in ("header", "footer"):
            text = options[key]
            if text:
                if not text.isascii() or not text.isprintable() or not text.strip():
                    raise ValueError("Use printable ASCII text in the header and footer.")
                if text.startswith("--"):
                    raise ValueError("The header and footer cannot start with --. Use a single dash instead.")
                if len(text) > 1024:
                    raise ValueError("Use at most 1024 characters in each header and footer.")
                args.extend(["--" + key, text])
        if options["numbers"]:
            first = options["start"]
            if not first.isascii() or not first.isdigit() or len(first) > 6 or int(first) == 0:
                raise ValueError("Enter a starting number from 1 to 999999.")
            args.extend(["--numbers", "--start", first])
        if len(args) == 3:
            raise ValueError("Enter a header or footer, or turn on page numbers.")
    if action in ("protect", "open", "sign"):
        credentials = {"password": "--password-file"}
        if action == "protect":
            credentials["owner"] = "--owner-password-file"
        if action == "sign":
            credentials["p12"] = "--p12"
        for key, flag in credentials.items():
            if not Path(options[key]).is_absolute():
                raise ValueError("Choose a file for each credential.")
            args.extend([flag, options[key]])
        if action == "protect":
            for key in ("allow_copy", "allow_print", "clean_metadata"):
                if options[key]:
                    args.append("--" + key.replace("_", "-"))
    if action not in ("inspect", "validate") and (action != "open" or options["export"]):
        target = options["output"]
        if not Path(target).is_absolute() or Path(target).suffix.lower() != ".pdf":
            raise ValueError("Choose a new PDF destination.")
        if os.path.lexists(target):
            raise ValueError("That file already exists. Choose a new name.")
        args.extend(["--out", target])
    return args


class SourceError(Exception):
    """The source PDF cannot be used for this job."""


class Cancelled(Exception):
    """The user cancelled before the CLI started."""


def _open_source(path):
    """Open a regular file. Refuse links, and never wait on a pipe."""
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode):
            raise SourceError
        flags = os.O_RDONLY
        for name in ("O_BINARY", "O_NOFOLLOW", "O_NONBLOCK"):
            flags |= getattr(os, name, 0)
        stream = os.fdopen(os.open(path, flags), "rb")
    except OSError as error:
        raise SourceError from error
    if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
        stream.close()
        raise SourceError
    return stream


class Job(Thread):
    """Keep credential contents in the provider and form answers off the command line."""

    def __init__(self, cli, args, values, expected_digest=None):
        super().__init__()
        self.cli = cli
        self.args = args
        self.values = values
        self.expected_digest = expected_digest
        self.source_digest = None  # SHA-256 of the snapshot the CLI reads.
        self.process = None
        self.result = {}
        self.code = -1
        self.cancelled = False
        self._cancel_lock = Lock()
        self._cancel_event = None  # Windows only. Guarded by the lock.

    def cancel(self):
        if os.name == "nt":
            # The lock keeps a late cancel from signaling a closed handle.
            with self._cancel_lock:
                self.cancelled = True
                if self._cancel_event is not None:
                    _set_event(self._cancel_event)
            return
        self.cancelled = True
        if self.process is not None and self.process.poll() is None:
            try:
                self.process.send_signal(signal.SIGINT)
            except ProcessLookupError:
                pass

    def run(self):
        try:
            if self.expected_digest is None and self.args[1] not in ("inspect", "validate", "fill"):
                self._call(self.args)
                return
            with tempfile.TemporaryDirectory(prefix="bloodypdf-") as folder:
                folder = Path(folder).resolve()
                args = [*self.args[:2], self._snapshot(folder), *self.args[3:]]
                if self.values is not None:
                    values = folder / "values.json"
                    with values.open("x", encoding="utf-8") as handle:
                        json.dump(self.values, handle, ensure_ascii=False)
                    args[3:3] = ["--values", str(values)]
                self._call(args)
        except Cancelled:
            self.code = 130
        except SourceError:
            self.code = -1
            self.result = {"reason": "source_changed" if self.expected_digest else "invalid_input"}
        except (OSError, ValueError):
            self.code = -1
            self.result = {"reason": "command_failed"}

    def _snapshot(self, folder):
        """Copy the source once, so the bytes that were checked are the bytes the CLI reads."""
        source = Path(self.args[2])
        # A separate folder keeps the original name without meeting values.json.
        target = folder / "source" / source.name
        target.parent.mkdir(mode=0o700)
        digest = hashlib.sha256()
        size = 0
        with _open_source(source) as stream, target.open("xb") as copy:
            while True:
                if self.cancelled:
                    raise Cancelled
                try:
                    chunk = stream.read(1024 * 1024)
                except OSError as error:
                    raise SourceError from error
                if not chunk:
                    break
                size += len(chunk)
                if size > SOURCE_LIMIT:
                    raise SourceError
                digest.update(chunk)
                copy.write(chunk)
        self.source_digest = digest.hexdigest()
        if self.expected_digest and self.source_digest != self.expected_digest:
            raise SourceError
        return str(target)

    def _call(self, args):
        env = {**os.environ, "BLOODYPDF_PYTHON": sys.executable}
        if os.name != "nt":
            self._communicate(args, env)
            return
        name = "Local\\BloodyPDF-cancel-" + secrets.token_hex(16)
        env["BLOODYPDF_CANCEL_EVENT"] = name
        event = _create_event(name)
        try:
            with self._cancel_lock:
                self._cancel_event = event
                # A cancel from before this point has had no event to signal.
                if self.cancelled:
                    _set_event(event)
            # The event stays open until the CLI exits, so the CLI can always find it.
            self._communicate(args, env)
        finally:
            with self._cancel_lock:
                self._cancel_event = None
                _kernel32.CloseHandle(event)

    def _communicate(self, args, env):
        self.process = subprocess.Popen(
            [self.cli, *args, "--json"],
            env=env,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            # On macOS this selects posix_spawn. Tcl 9 can crash a forked child before it starts.
            # Python already keeps its own files private to this process.
            close_fds=sys.platform != "darwin",
        )
        if self.cancelled:
            self.cancel()
        output, _ = self.process.communicate()
        self.code = self.process.returncode
        if self.code not in (130, -signal.SIGINT):
            data = json.loads(output)
            if not isinstance(data, dict):
                raise ValueError("Expected a CLI result.")
            self.result = data
