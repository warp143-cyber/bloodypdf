"""F-7001, F-7002 and F-7004. Set BLOODYPDF_CLI and BLOODYPDF_PYTHON for the CLI."""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import pymupdf


SOURCE = "original pages.pdf"
LOCKED = "protected copy.pdf"
USER = "reader password.txt"
OWNER = "owner password.txt"
PASSWORDS = {USER: "Reader-example-072", OWNER: "Owner-example-419", "wrong.txt": "Other-example-953"}
PROTECT = ("protect", SOURCE, "--password-file", USER, "--owner-password-file", OWNER)
AUTHOR = "Synthetic author"
XMP = """<x:xmpmeta xmlns:x="adobe:ns:meta/">
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
<rdf:Description rdf:about="" xmlns:pdf="http://ns.adobe.com/pdf/1.3/"
 pdf:Keywords="Internal-XMP-marker"/>
</rdf:RDF></x:xmpmeta>"""


class ProtectionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cli = Path(os.environ["BLOODYPDF_CLI"]).resolve(strict=True)

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.work = Path(directory.name)
        for name, password in PASSWORDS.items():
            (self.work / name).write_bytes(password.encode() + b"\r\n")
        with pymupdf.open() as doc:
            for line in ("Reference 72", "Approved"):
                doc.new_page().insert_text((40, 60), line)
            doc.set_metadata({"author": AUTHOR})
            doc.set_xml_metadata(XMP)
            doc.save(self.work / SOURCE)

    def snapshot(self):
        return {path.name: path.read_bytes() for path in self.work.iterdir()}

    def command(self, *args, out=None, status=0):
        before = self.snapshot()
        flags = ["--out", out] if out else []
        result = subprocess.run(
            [self.cli, "security", *args, *flags, "--json"], cwd=self.work,
            stdin=subprocess.DEVNULL, capture_output=True, timeout=60,
        )
        for password in PASSWORDS.values():
            self.assertNotIn(password.encode(), result.stdout + result.stderr)
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        after = self.snapshot()
        if status == 0 and out:
            self.assertNotIn(out, before)
            self.assertTrue(after.pop(out).startswith(b"%PDF-"))
        self.assertEqual(after, before, "changed input, unexpected output or partial write")
        report = json.loads(result.stdout)
        if status:
            self.assertEqual(report["outcome"], "invalid_input" if status == 3 else "output_error")
        return report

    def check_copy(self, filename, *, locked=False, clean=False, printing=False, copying=False):
        with pymupdf.open(self.work / filename) as copy, pymupdf.open(self.work / SOURCE) as source:
            self.assertEqual(bool(copy.needs_pass), locked)
            if locked:
                self.assertFalse(copy.authenticate(PASSWORDS["wrong.txt"]))
                self.assertEqual(copy.authenticate(PASSWORDS[USER]), 2)
                self.assertIn("256", copy.metadata["encryption"])
                self.assertIn("AES", copy.metadata["encryption"])
                self.assertEqual(bool(copy.permissions & pymupdf.PDF_PERM_PRINT), printing)
                self.assertEqual(bool(copy.permissions & pymupdf.PDF_PERM_COPY), copying)
                self.assertFalse(copy.permissions & pymupdf.PDF_PERM_MODIFY)
            if clean:
                self.assertFalse(copy.metadata["author"])
                self.assertFalse(copy.get_xml_metadata())
                self.assertEqual(copy.xref_get_key(-1, "Info")[0], "null")
                self.assertEqual(copy.xref_get_key(copy.pdf_catalog(), "Metadata")[0], "null")
            else:
                self.assertEqual(copy.metadata["author"], AUTHOR)
                self.assertIn("Internal-XMP-marker", copy.get_xml_metadata())
            self.assertEqual(len(copy), len(source))
            for old, page in zip(source, copy):
                self.assertEqual(page.get_text(), old.get_text())
                self.assertTrue(page.get_pixmap().samples == old.get_pixmap().samples)

    def test_protect_and_change_permissions_independently(self):
        for index, flags in enumerate(((), ("--allow-print",), ("--allow-copy",))):
            with self.subTest(flags=flags):
                name = f"protected-{index}.pdf"
                self.command(*PROTECT, *flags, out=name)
                self.check_copy(name, locked=True, printing="--allow-print" in flags,
                                copying="--allow-copy" in flags)

    def test_open_requires_a_valid_password_and_export_requires_the_owner(self):
        # Use another writer here so open is also exercised on an external PDF.
        with pymupdf.open(self.work / SOURCE) as doc:
            doc.save(self.work / LOCKED, encryption=pymupdf.PDF_ENCRYPT_AES_256,
                     owner_pw=PASSWORDS[OWNER], user_pw=PASSWORDS[USER], permissions=0)
        args = ("open", LOCKED, "--password-file")
        self.assertEqual(self.command(*args, "wrong.txt", status=3)["reason"], "invalid_password")
        self.assertEqual(self.command(*args, USER)["page_count"], 2)
        denied = self.command(*args, USER, out="denied.pdf", status=3)
        self.assertEqual(denied["reason"], "owner_password_required")
        self.command(*args, OWNER, out="unprotected.pdf")
        self.check_copy("unprotected.pdf")

    def test_remove_info_and_xmp_on_plain_and_protected_copies(self):
        self.command("clean", SOURCE, out="clean.pdf")
        self.check_copy("clean.pdf", clean=True)
        self.command(*PROTECT, "--clean-metadata", out=LOCKED)
        self.check_copy(LOCKED, locked=True, clean=True)

    def test_protected_source_needs_opening_before_rewrite(self):
        self.command(*PROTECT, out=LOCKED)
        for args in (("clean", LOCKED), ("protect", LOCKED, *PROTECT[2:]),
                     ("sign", LOCKED, "--p12", "unused.p12", "--password-file", USER)):
            with self.subTest(operation=args[0]):
                result = self.command(*args, out="new.pdf", status=3)
                self.assertEqual(result["reason"], "encrypted_input")
        self.command("open", LOCKED, "--password-file", OWNER, out="opened.pdf")
        self.command("clean", "opened.pdf", out="new.pdf")

    def test_refuse_invalid_requests_without_partial_output(self):
        (self.work / "broken.pdf").write_bytes(b"%PDF-1.7\ntruncated")
        (self.work / "same.txt").write_bytes(PASSWORDS[USER].encode())
        (self.work / "marked.txt").write_bytes(b"\xef\xbb\xbf" + PASSWORDS[USER].encode())
        for reason, args in (
            ("invalid_input", ("clean", "broken.pdf")),
            ("invalid_arguments", ("clean", SOURCE, "--allow-copy")),
            ("invalid_arguments", ("protect", SOURCE, "--password-file", USER)),
            ("duplicate_owner_password", ("protect", SOURCE, "--password-file", USER,
                                          "--owner-password-file", "same.txt")),
            ("invalid_password_file", ("protect", SOURCE, "--password-file", "marked.txt",
                                       "--owner-password-file", OWNER)),
            ("invalid_arguments", (*PROTECT, "--password-file", OWNER)),
            ("invalid_password_file", ("open", SOURCE, "--password-file", "missing.txt")),
        ):
            with self.subTest(args=args):
                report = self.command(*args, out="rejected.pdf", status=3)
                self.assertEqual(report["reason"], reason)

    def test_password_file_errors_name_the_cause(self):
        password = PASSWORDS[USER].encode()
        for name, content in (
            ("marked.txt", b"\xef\xbb\xbf" + password),
            ("empty.txt", b""),
            ("lines.txt", password + b"\nsecond"),
            ("encoding.txt", b"\xff\xfe"),
            ("long.txt", b"x" * 128),
            ("same.txt", password),
        ):
            (self.work / name).write_bytes(content)
        for name in ("missing.txt", "marked.txt", "empty.txt", "lines.txt", "encoding.txt", "long.txt"):
            for args in (
                ("protect", SOURCE, "--password-file", name, "--owner-password-file", OWNER),
                ("protect", SOURCE, "--password-file", USER, "--owner-password-file", name),
                ("open", SOURCE, "--password-file", name),
            ):
                with self.subTest(args=args):
                    result = self.command(*args, out="rejected.pdf", status=3)
                    self.assertEqual(result["reason"], "invalid_password_file")
        same = ("protect", SOURCE, "--password-file", USER, "--owner-password-file", "same.txt")
        self.assertEqual(self.command(*same, out="rejected.pdf", status=3)["reason"], "duplicate_owner_password")
        self.assertEqual(self.command("protect", SOURCE, out="rejected.pdf", status=3)["reason"], "invalid_arguments")

        # The readable message says what to fix without showing the file's content.
        result = subprocess.run(
            [self.cli, "security", "open", SOURCE, "--password-file", "marked.txt"], cwd=self.work,
            stdin=subprocess.DEVNULL, capture_output=True, timeout=60,
        )
        self.assertEqual(result.returncode, 3)
        self.assertIn(b"byte order mark", result.stdout + result.stderr)
        self.assertNotIn(password, result.stdout + result.stderr)

        self.command(*PROTECT, out=LOCKED)
        self.assertEqual(self.command("open", LOCKED, "--password-file", "same.txt")["page_count"], 2)
        wrong = self.command("open", LOCKED, "--password-file", "wrong.txt", status=3)
        self.assertEqual(wrong["reason"], "invalid_password")

    def test_refuse_existing_destinations_including_credentials(self):
        (self.work / LOCKED).write_bytes(b"do not replace")
        for target in (SOURCE, USER, OWNER, LOCKED):
            with self.subTest(target=target):
                report = self.command(*PROTECT, out=target, status=4)
                self.assertEqual(report["reason"], "already_exists" if target == LOCKED else "source_alias")
                self.assertEqual(report["path"], target)


if __name__ == "__main__":
    unittest.main()
