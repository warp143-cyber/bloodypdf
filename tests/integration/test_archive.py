"""Packaging checks. Synthetic binaries are only packaged and hashed, never executed."""

import contextlib
import gzip
import hashlib
import importlib.util
import io
import json
import os
import platform
import subprocess
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import test_archive_codecs as fixtures

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "bloodypdf_archive", ROOT / "packaging" / "cli" / "archive.py"
)
archive = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(archive)

OLD, NEW = "a" * 40, "b" * 40
HEADERS = {
    "linux-x64": b"\x7fELF\x02\x01" + bytes(12) + b"\x3e\x00",
    "linux-arm64": b"\x7fELF\x02\x01" + bytes(12) + b"\xb7\x00",
    "windows-x64": b"MZ" + bytes(58) + b"\x40\0\0\0" + b"PE\0\0\x64\x86",
    "macos-arm64": b"\xcf\xfa\xed\xfe\x0c\x00\x00\x01",
}
HOSTS = {
    ("Darwin", "arm64"): "macos-arm64",
    ("Linux", "x86_64"): "linux-x64",
    ("Linux", "aarch64"): "linux-arm64",
    ("Linux", "arm64"): "linux-arm64",
    ("Windows", "AMD64"): "windows-x64",
}
HOST = HOSTS.get((platform.system(), platform.machine()))
OUT = os.environ.get("BLOODYPDF_OUT")


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def read_package(path):
    """Return {name: (mode, bytes)}, rejecting duplicates and non-regular members."""
    if path.name.endswith(".tar.gz"):
        with tarfile.open(path, "r:gz") as tar:
            members = [
                (item.name, item.mode, tar.extractfile(item).read())
                for item in tar.getmembers()
                if item.isreg()
            ]
            count = len(tar.getmembers())
    else:
        with zipfile.ZipFile(path) as source:
            infos = source.infolist()
            members = [
                (item.filename, (item.external_attr >> 16) & 0o777, source.read(item))
                for item in infos
            ]
            count = len(infos)
    files = {name: (mode, data) for name, mode, data in members}
    if len(files) != count:
        raise AssertionError("duplicate or non-regular archive member")
    return files


def install(package, directory):
    """Extract over any previous version and return the package-owned paths."""
    owned = []
    for name, (mode, data) in read_package(package).items():
        if name not in {"bloodypdf", "bloodypdf.exe", "metadata.json", "LICENSE"}:
            raise AssertionError(f"unexpected archive member: {name}")
        staged = directory / f"{name}.new"
        staged.write_bytes(data)
        staged.chmod(mode)
        os.replace(staged, directory / name)
        owned.append(directory / name)
    return owned


class ArchiveTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def synthetic(self, target, label):
        path = self.root / f"{target}-{label}"
        path.write_bytes(fixtures.image(target, fixtures.LEAN[target]) + label.encode())
        return path

    def package(self, binary, revision, target, name="package"):
        suffix = ".tar.gz" if target.startswith("linux-") else ".zip"
        output = self.root / f"{name}{suffix}"
        return self.run_main(binary, revision, target, output), output

    def run_main(self, binary, revision, target, output):
        arguments = ["--binary", binary, "--revision", revision]
        arguments += ["--target", target, "--output", output]
        self.stdout, self.stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(self.stdout):
            with contextlib.redirect_stderr(self.stderr):
                return archive.main([str(item) for item in arguments])

    def assert_installed(self, directory, binary, revision, target):
        metadata = json.loads((directory / "metadata.json").read_text())
        executable = directory / archive.EXECUTABLES[target]
        digest = sha256(executable.read_bytes())
        self.assertEqual(digest, sha256(binary.read_bytes()))
        expected = {"executable": executable.name, "revision": revision}
        expected.update(sha256=digest, target=target)
        self.assertEqual(metadata, expected)
        if os.name == "posix":
            self.assertTrue(os.access(executable, os.X_OK))
        return digest

    def check_lifecycle(self, target, candidate):
        previous = self.synthetic(target, "previous")
        prefix = self.root / f"installed {target}"
        prefix.mkdir()
        documents = {prefix / "photo A.pdf": b"kept", prefix / "notes.txt": b"mine"}
        for path, data in documents.items():
            path.write_bytes(data)
        digests = []
        for binary, revision in ((previous, OLD), (candidate, NEW)):
            code, package = self.package(binary, revision, target, f"{target}-{revision}")
            self.assertEqual(code, 0, self.stderr.getvalue())
            owned = install(package, prefix)
            digests.append(self.assert_installed(prefix, binary, revision, target))
        self.assertNotEqual(*digests)
        for path in owned:
            path.unlink()
        self.assertEqual(set(prefix.iterdir()), set(documents))
        for path, data in documents.items():
            self.assertEqual(path.read_bytes(), data)

    def test_incomplete_executable_never_published(self):
        for target, prefix in HEADERS.items():
            binary = self.synthetic(target, "control")
            whole = binary.read_bytes()
            code, package = self.package(binary, NEW, target, target)
            self.assertEqual(code, 0, self.stderr.getvalue())
            self.assertEqual(read_package(package)[archive.EXECUTABLES[target]][1], whole)
            image = fixtures.image(target, fixtures.LEAN[target])
            tail = 1 + (len(b"\0libpdfium.so\0") if target.startswith("linux") else 0)
            for label, data in (("signature", prefix), ("cut", image[:len(image) // 2]),
                                ("missing payload", image[:-tail])):
                with self.subTest(target=target, label=label):
                    binary.write_bytes(data)
                    before = set(self.root.iterdir())
                    code, path = self.package(binary, NEW, target, target + label)
                    self.assertEqual(code, 1)
                    self.assertIn("archive: cli", self.stderr.getvalue())
                    self.assertFalse(path.exists())
                    self.assertEqual(binary.read_bytes(), data)
                    self.assertEqual(set(self.root.iterdir()), before)

    def test_layout_and_reproducible_bytes(self):
        for target, executable in archive.EXECUTABLES.items():
            with self.subTest(target=target):
                binary = self.synthetic(target, "one")
                code, first = self.package(binary, NEW, target, f"{target}-first")
                self.assertEqual(code, 0, self.stderr.getvalue())
                digest = sha256(first.read_bytes())
                self.assertEqual(self.stdout.getvalue(), f"{digest}  {first.name}\n")
                files = read_package(first)
                self.assertEqual(set(files), {executable, "metadata.json", "LICENSE"})
                self.assertEqual(files[executable], (0o755, binary.read_bytes()))
                self.assertEqual(files["LICENSE"][1], (ROOT / "LICENSE").read_bytes())
                _, second = self.package(binary, NEW, target, f"{target}-second")
                self.assertEqual(first.read_bytes(), second.read_bytes())

    def test_gzip_header_is_portable_and_tar_is_intact(self):
        for target in ("linux-x64", "linux-arm64"):
            with self.subTest(target=target):
                binary = self.synthetic(target, "one")
                code, package = self.package(binary, NEW, target, target)
                self.assertEqual(code, 0, self.stderr.getvalue())
                data = package.read_bytes()
                self.assertEqual(data[:3], b"\x1f\x8b\x08")  # gzip magic, deflate
                self.assertEqual(data[3], 0)  # no optional fields, such as a name
                self.assertEqual(data[4:8], bytes(4))  # no timestamp
                self.assertEqual(data[8], 0)  # neither best nor fastest level
                self.assertEqual(data[9], 255)  # unknown operating system
                files = archive.package_files(binary.read_bytes(), NEW, target)
                with tarfile.open(fileobj=io.BytesIO(gzip.decompress(data)), mode="r:") as tar:
                    members = [
                        (item.name, item.mode, tar.extractfile(item).read())
                        for item in tar.getmembers()
                    ]
                self.assertEqual(members, files)

    def test_upgrade_and_removal_preserve_documents(self):
        for target in archive.EXECUTABLES:
            with self.subTest(target=target):
                self.check_lifecycle(target, self.synthetic(target, "candidate"))

    def test_invalid_input_writes_nothing(self):
        linux = self.synthetic("linux-x64", "one")
        arm = self.synthetic("linux-arm64", "one")
        big_endian = self.root / "big-endian"
        big_endian.write_bytes(b"\x7fELF\x02\x02" + bytes(12) + b"\x00\xb7")
        output = self.root / "bad.tar.gz"
        cases = {
            "short revision": (linux, "abc123", "linux-x64", output),
            "path revision": (linux, "../" + "a" * 37, "linux-x64", output),
            "wrong system": (linux, NEW, "macos-arm64", self.root / "bad.zip"),
            "x64 as arm64": (linux, NEW, "linux-arm64", output),
            "arm64 as x64": (arm, NEW, "linux-x64", output),
            "big endian arm64": (big_endian, NEW, "linux-arm64", output),
            "wrong suffix": (linux, NEW, "linux-x64", self.root / "bad.zip"),
            "wrong arm64 suffix": (arm, NEW, "linux-arm64", self.root / "bad.zip"),
            "missing binary": (self.root / "absent", NEW, "linux-x64", output),
        }
        for label, arguments in cases.items():
            with self.subTest(label):
                self.assertEqual(self.run_main(*arguments), 1)
                self.assertTrue(self.stderr.getvalue().startswith("archive: "))
                self.assertFalse(arguments[3].exists())

    def test_occupied_output_is_unchanged(self):
        output = self.root / "package.tar.gz"
        output.write_bytes(b"existing")
        code, _ = self.package(self.synthetic("linux-x64", "one"), NEW, "linux-x64")
        self.assertEqual(code, 1)
        self.assertEqual(output.read_bytes(), b"existing")

    def test_failed_write_leaves_nothing_and_can_retry(self):
        binary = self.synthetic("linux-x64", "one")
        with mock.patch.object(archive.os, "fsync", side_effect=OSError("disk full")):
            code, output = self.package(binary, NEW, "linux-x64")
        self.assertEqual(code, 1)
        self.assertFalse(output.exists())
        self.assertEqual(self.package(binary, NEW, "linux-x64")[0], 0)

    def test_close_failure_removes_incomplete_archive(self):
        binary = self.synthetic("linux-x64", "one")

        class FailedClose:
            def __init__(self, path, mode):
                self.file = open(path, mode)

            def __enter__(self):
                return self.file

            def __exit__(self, *args):
                self.file.close()
                raise OSError("close failed")

        with mock.patch.object(archive, "open", FailedClose, create=True):
            code, output = self.package(binary, NEW, "linux-x64")
        self.assertEqual(code, 1)
        self.assertFalse(output.exists())
        self.assertEqual(self.package(binary, NEW, "linux-x64")[0], 0)

    @unittest.skipUnless(
        OUT and HOST,
        "needs BLOODYPDF_OUT on macOS arm64, Linux x64, Linux arm64 or Windows x64",
    )
    def test_real_binary_installs_and_starts(self):
        name = archive.EXECUTABLES[HOST]
        built = Path(OUT).resolve() / "cli" / name
        self.assertTrue(built.is_file(), f"missing built CLI: {built}")
        self.check_lifecycle(HOST, built)
        code, package = self.package(built, NEW, HOST, "clean")
        self.assertEqual(code, 0, self.stderr.getvalue())
        prefix = self.root / "clean install"
        prefix.mkdir()
        install(package, prefix)
        self.assert_installed(prefix, built, NEW, HOST)
        # A missing input proves startup and error reporting. Other suites cover PDF behavior.
        arguments = ["prepare", "absent.pdf", "--output", "result.pdf", "--json"]
        expected = {"outcome": "invalid_input", "reason": "file_missing", "path": "absent.pdf"}
        environment = {"HOME": str(prefix), "PATH": ""}
        if os.name == "nt":  # Windows needs this to load system libraries.
            environment["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
        for executable in (built, prefix / name):
            with self.subTest(executable=str(executable)):
                result = subprocess.run(
                    [str(executable), *arguments],
                    cwd=prefix,
                    env=environment,
                    capture_output=True,
                    timeout=30,
                )
                self.assertEqual(result.returncode, 3, result.stderr)
                self.assertEqual(json.loads(result.stdout), expected)
                self.assertFalse((prefix / "result.pdf").exists())


if __name__ == "__main__":
    unittest.main()
