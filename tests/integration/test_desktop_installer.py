"""Windows installer checks. makensis is always mocked and no installer is launched."""

import importlib.util
import io
import json
import subprocess
import sys
import tempfile
import unittest
import warnings
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
WINDOWS = ROOT / "packaging" / "desktop" / "windows"
SCRIPT = WINDOWS / "installer.py"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


installer = load("bloodypdf_windows_installer", SCRIPT)
# Share the synthetic PE images and the real ZIP builder with the bundle checks.
fixtures = load("bundle_fixtures", Path(__file__).with_name("test_windows_bundle.py"))
bundle, digest, pe = fixtures.bundle, fixtures.digest, fixtures.pe
OLD, NEW, MEMBERS = fixtures.OLD, fixtures.NEW, fixtures.MEMBERS

SETUP = pe() + b"compiled installer"
REFUSED = (OSError, ValueError, RuntimeError, zipfile.BadZipFile, subprocess.SubprocessError)
FILE, LINK, FOLDER = 0o100000, 0o120000, 0o040000


def pack(rows):
    """Zip (name, mode, data) rows like the bundle, but allow unsafe names and modes."""
    buffer = io.BytesIO()
    with warnings.catch_warnings(), zipfile.ZipFile(buffer, "w") as package:
        warnings.simplefilter("ignore", UserWarning)  # Duplicate names.
        for name, mode, data in rows:
            info = zipfile.ZipInfo(name, bundle.archive.ZIP_EPOCH)
            info.create_system = 3
            info.external_attr = mode << 16
            package.writestr(info, data, zipfile.ZIP_DEFLATED)
    return buffer.getvalue()


class DesktopInstallerTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve() / "private build"
        self.root.mkdir()
        self.output = self.root / "BloodyPDF bloodypdf-setup.exe"
        self.makensis = self.write("makensis tool", b"never launched")
        self.makensis.chmod(0o755)
        self.programs = [
            pe() + b"candidate",
            pe(subsystem=fixtures.CONSOLE) + b"candidate CLI",
            fixtures.pe_image("dll", ["KERNEL32.dll"], b"pdf"),
            "PDFium notices ©\r\n".encode(),
        ]
        self.archive = self.build_archive(NEW)
        with zipfile.ZipFile(self.archive) as package:
            self.rows = [
                (info.filename, info.external_attr >> 16, package.read(info))
                for info in package.infolist()
            ]
        self.workdirs = []

    def write(self, name, data):
        path = self.root / name
        path.write_bytes(data)
        return path

    def build_archive(self, revision):
        names = ("desktop.exe", "cli.exe", "runtime.dll", "notices.txt")
        *paths, notices = [self.write(*item) for item in zip(names, self.programs)]
        output = self.root / f"{revision}.zip"
        bundle.build(*paths, digest(self.programs[2]), notices, revision, output)
        return output

    def patched(self, offset, value):
        """Return the ZIP with bytes changed in its first central directory record."""
        data = bytearray(self.archive.read_bytes())
        start = data.index(b"PK\x01\x02") + offset
        data[start : start + len(value)] = value
        return bytes(data)

    def compiler(self, emit=lambda path: path.write_bytes(SETUP), returncode=0):
        """Stand in for subprocess.run and record the staged input."""

        def run(command, **options):
            self.assertNotIsInstance(command, (str, bytes))
            self.assertFalse(options.get("shell"))
            workdir = Path(options["cwd"])
            self.workdirs.append(workdir)
            files = [path for path in workdir.rglob("*") if not path.is_dir()]
            self.assertFalse(any(path.is_symlink() for path in files))
            self.staged = {
                path.relative_to(workdir).as_posix(): path.read_bytes() for path in files
            }
            emit(workdir / "bloodypdf-setup.exe")
            if returncode and options.get("check"):
                raise subprocess.CalledProcessError(returncode, command)
            empty = "" if options.get("text") or options.get("encoding") else b""
            return subprocess.CompletedProcess(command, returncode, empty, empty)

        return mock.patch("subprocess.run", side_effect=run)

    def build(self, archive=None, revision=NEW, output=None):
        paths = archive or self.archive, revision, output or self.output
        return installer.build(*paths, makensis=str(self.makensis))

    def snapshot(self):
        paths = self.root.rglob("*")
        return {path: path.read_bytes() if path.is_file() else None for path in paths}

    def assert_refused(self, compiler=None, **changes):
        """The build fails, changes no file and leaves no staging directory."""
        before = self.snapshot()
        with compiler or self.compiler() as run, self.assertRaises(REFUSED):
            self.build(**changes)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse([path for path in self.workdirs if path.exists()])
        return run

    def assert_archives_refused(self, cases):
        """Each damaged ZIP is refused before the compiler starts."""
        for label, data in cases.items():
            with self.subTest(label):
                path = self.write("case.zip", data)
                self.assert_refused(archive=path).assert_not_called()

    def test_compiler_receives_verified_payload(self):
        self.archive.unlink()
        for revision in (OLD, NEW, "c" * 64):
            with self.subTest(revision=revision):
                archive = self.build_archive(revision)
                output = self.root / f"setup {revision}.exe"
                with self.compiler() as run:
                    result = self.build(archive, revision, output)
                run.assert_called_once()
                command = [str(part) for part in run.call_args.args[0]]
                expected = [str(self.makensis), "-NOCONFIG", "-WX", f"-DREVISION={revision}", "setup.nsi"]
                self.assertEqual(command, expected)
                with zipfile.ZipFile(archive) as package:
                    expected = {f"payload/{name}": package.read(name) for name in MEMBERS}
                expected["setup.nsi"] = (WINDOWS / "setup.nsi").read_bytes()
                expected["bloodypdf.ico"] = (ROOT / "assets" / "bloodypdf.ico").read_bytes()
                self.assertEqual(self.staged, expected)
                self.assertEqual((output.read_bytes(), result), (SETUP, digest(SETUP)))
                self.assertFalse(self.workdirs[-1].exists())

    def test_setup_uses_a_revision_folder_and_the_expected_filename(self):
        lines = (WINDOWS / "setup.nsi").read_text(encoding="utf-8").splitlines()
        self.assertIn('Name "BloodyPDF"', lines)
        self.assertIn(f'OutFile "{installer.INSTALLER_NAME}"', lines)
        self.assertIn(r'!define PROGRAM_FOLDER "$LOCALAPPDATA\Programs\BloodyPDF"', lines)
        self.assertIn(r'!define DEFAULT_FOLDER "${PROGRAM_FOLDER}\${REVISION}"', lines)

    def test_script_checks_the_installed_programs_without_failing(self):
        script = (WINDOWS / "setup.nsi").read_text(encoding="utf-8")
        section = script.split('Section "BloodyPDF"\n')[1].split("SectionEnd")[0]
        self.assertIn("  Call Publish\n  Call CheckPrograms\n", section)
        self.assertIn("!define CHECK_LIMIT 60000 ", script)
        self.assertIn("!define CREATE_NO_WINDOW 0x08000000 ", script)
        steps = {
            "StartCheck": ("CreateProcessW(p 0, w r1, p 0, p 0, i 0, i ${CREATE_NO_WINDOW},",),
            "FinishCheck": (
                "StrCpy $2 1 ",  # The check counts as failed until the program returned 0.
                "WaitForSingleObject(p r6, i r5) i .r5'\n    ${If} $5 <> 0 ",
                "TerminateProcess(p r6, i 1)",
                "GetExitCodeProcess(p r6, *i .r2)",
                '  ${If} $2 <> 0\n    DetailPrint "$1"',
            ),
            "CheckPrograms": (
                """StrCpy $1 '"$INSTDIR\\BloodyPDF.exe" --check-install'\n  Call StartCheck\n""",
                """StrCpy $1 '"$INSTDIR\\bin\\bloodypdf.exe" --version'\n  Call StartCheck\n""",
                "IntOp $8 $8 + ${CHECK_LIMIT}\n",
                'StrCpy $1 "BloodyPDF is installed, but the check of bin\\bloodypdf.exe failed.',
                'StrCpy $1 "BloodyPDF is installed, but the check failed.',
            ),
        }
        for name, expected in steps.items():
            with self.subTest(name):
                check = script.split(f"Function {name}\n")[1].split("FunctionEnd")[0]
                places = [check.find(step) for step in expected]
                self.assertNotIn(-1, places)
                self.assertEqual(places, sorted(places))
                calls = {line.split()[1] for line in check.splitlines() if line.startswith("  Call ")}
                self.assertLessEqual(calls, {"StartCheck", "FinishCheck"})
                for word in ("Abort", "Quit", "SetErrorLevel"):
                    self.assertNotIn(word, check)

    def test_unexpected_members_are_refused(self):
        rows = self.rows
        # The helper reproduces the real ZIP, so each case differs only as labeled.
        self.assertEqual(pack(rows), self.archive.read_bytes())
        cases = {f"missing {row[0]}": [r for r in rows if r != row] for row in rows}
        for name in ("extra.txt", "../escape.txt", "/absolute.txt", "PDFIUM.DLL"):
            cases[f"extra {name}"] = [*rows, (name, FILE | 0o644, b"extra")]
        cases["extra folder"] = [*rows, ("bin/", FOLDER | 0o755, b"")]
        cases["duplicate"] = [*rows, rows[2]]
        name, mode, data = rows[2]
        for alias in (name.upper(), f"./{name}", f"bin/../{name}", f"{name}."):
            cases[f"renamed {alias}"] = [*rows[:2], (alias, mode, data), *rows[3:]]
        for changed in (LINK | 0o777, FOLDER | 0o755, FILE | 0o755):
            cases[f"mode {changed:o}"] = [*rows[:2], (name, changed, data), *rows[3:]]
        self.assert_archives_refused({key: pack(value) for key, value in cases.items()})

    def test_tampered_content_is_refused(self):
        cases = {}
        for index, (name, mode, data) in enumerate(self.rows[:-1]):
            changed = (name, mode, data + b"tampered")
            cases[name] = pack([*self.rows[:index], changed, *self.rows[index + 1 :]])
        name, mode, data = self.rows[-1]
        original = json.loads(data)
        documents = {"not JSON": b"{", "not an object": b"[]", "not UTF-8": b"\xff"}
        wrong_hash = {**original["files"], "pdfium.dll": "0" * 64}
        changes = [("revision", OLD), ("channel", "release"), ("version", "0.2.0"), ("target", "linux-x64")]
        changes += [("executable", "pdfium.dll"), ("extra", True)]
        for key, value in [*changes, ("files", wrong_hash), ("files", {})]:
            text = json.dumps({**original, key: value}, indent=2, sort_keys=True) + "\n"
            documents[f"{key} {value}"] = text.encode()
        for label, document in documents.items():
            cases[label] = pack([*self.rows[:-1], (name, mode, document)])
        # These hashes match, but the files are not what their names promise.
        desktop, cli, runtime, notices = self.programs
        swapped, library = (cli, desktop, runtime, notices), (desktop, cli, desktop, notices)
        for programs in (swapped, library, (desktop, cli, runtime, b" \r\n")):
            files = bundle.package_files(*programs, NEW)
            cases[f"wrong files {len(cases)}"] = bundle.archive.zipped(files)
        self.assert_archives_refused(cases)

    def test_runtime_must_be_pdfium_even_with_matching_hashes(self):
        desktop, cli, _, notices = self.programs
        cases = {"bare header": pe(fixtures.LIBRARY)}
        for marker in (b"", b"FPDF_InitLibrary", b"heif", b"webp"):
            cases[f"marker {marker}"] = fixtures.pe_image("dll", ["KERNEL32.dll"], marker)
        for label, runtime in cases.items():
            files = bundle.package_files(desktop, cli, runtime, notices, NEW)
            cases[label] = bundle.archive.zipped(files)
        self.assert_archives_refused(cases)

    def test_damaged_or_excessive_archives_are_refused(self):
        # Central directory offsets: 8 flags, 16 CRC-32, 24 uncompressed size.
        cases = {
            "encrypted": self.patched(8, b"\x01"),
            "checksum": self.patched(16, bytes(4)),
            "excessive size": self.patched(24, b"\xf0\xff\xff\xff"),
            "empty": b"",
            "truncated": self.archive.read_bytes()[:-30],
        }
        self.assert_archives_refused(cases)
        for path in (self.root, self.root / "absent.zip"):
            self.assert_refused(archive=path).assert_not_called()

    def test_revision_must_be_valid_and_match(self):
        for revision in (OLD, "b" * 64, "b" * 39, "B" * 40, NEW + "\n", ""):
            with self.subTest(revision=revision):
                self.assert_refused(revision=revision).assert_not_called()

    def test_compiler_failure_leaves_nothing_and_can_retry(self):
        cases = {
            "exit status": self.compiler(returncode=1),
            "missing tool": mock.patch("subprocess.run", side_effect=FileNotFoundError),
            "no output": self.compiler(lambda path: None),
            "empty output": self.compiler(lambda path: path.write_bytes(b"")),
            "not a program": self.compiler(lambda path: path.write_bytes(b"text" * 99)),
            "32-bit stub": self.compiler(lambda path: path.write_bytes(pe(machine=0x14C, magic=0x10B))),
            "folder output": self.compiler(lambda path: path.mkdir()),
        }
        for label, compiler in cases.items():
            with self.subTest(label):
                self.assert_refused(compiler).assert_called_once()
        with mock.patch("os.fsync", side_effect=OSError("disk full")):
            self.assert_refused()
        with self.compiler():
            self.assertEqual(self.build(), digest(SETUP))
        self.assert_refused()  # The finished installer is never replaced.

    def test_command_reports_failure_without_traceback(self):
        # The tool path does not exist, so even the valid archive cannot compile.
        damaged = self.write("damaged.zip", self.patched(16, bytes(4)))
        before = self.snapshot()
        options = ["--revision", NEW, "--output", self.output, "--makensis", self.root / "no"]
        for path in (self.archive, damaged, self.makensis):
            with self.subTest(archive=path.name):
                command = [sys.executable, "-B", SCRIPT, "--archive", path, *options]
                result = subprocess.run(command, capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertTrue(result.stderr.strip())
                self.assertNotIn("Traceback", result.stderr)
                self.assertEqual(self.snapshot(), before)


if __name__ == "__main__":
    unittest.main()
