"""F-7005. Exercise the CLI using disposable PKCS#12 credentials.

Run in the protection environment with BLOODYPDF_CLI and BLOODYPDF_PYTHON set.
The independent CMS check also needs OpenSSL 3 on PATH.
"""

import io
import json
import os
import secrets
import signal
import subprocess
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pikepdf
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import pkcs12


def identity(password, *, expired=False, can_sign=True):
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "Offline signing test")])
    now = datetime.now(timezone.utc)
    usage = x509.KeyUsage(
        digital_signature=can_sign, content_commitment=can_sign, key_encipherment=False,
        data_encipherment=False, key_agreement=not can_sign, key_cert_sign=False,
        crl_sign=False, encipher_only=False, decipher_only=False,
    )
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=2))
        .not_valid_after(now + timedelta(days=-1 if expired else 1))
        .add_extension(usage, critical=True)
        .sign(key, hashes.SHA256())
    )
    bundle = pkcs12.serialize_key_and_certificates(
        b"Test", key, cert, None, serialization.BestAvailableEncryption(password)
    )
    return bundle, cert.public_bytes(serialization.Encoding.PEM)


def signed_parts(data):
    with pikepdf.Pdf.open(io.BytesIO(data), attempt_recovery=False) as pdf:
        field, = (item for item in pdf.Root.AcroForm.Fields if item.get("/FT") == "/Sig")
        assert field.FT == "/Sig" and field.V.SubFilter == "/ETSI.CAdES.detached"
        start, size, tail, length = field.V.ByteRange
        assert start == 0 and 0 < size < tail and tail + length == len(data)
        gap = data[size:tail]
        assert gap.startswith(b"<") and gap.endswith(b">")
        assert bytes.fromhex(gap[1:-1].decode("ascii")) == bytes(field.V.Contents)
        return bytes(field.V.Contents), data[:size] + data[tail:]


class SigningTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.secret = secrets.token_hex(20).encode()
        self.p12 = self.root / "test.p12"
        self.password = self.root / "secret.txt"
        self.password.write_bytes(self.secret + b"\n")
        self.source = self.root / "source.pdf"
        self.output = self.root / "signed.pdf"
        with pikepdf.Pdf.new() as pdf:
            pdf.add_blank_page()
            pdf.save(self.source)

    def command(self, source, output, action="sign"):
        args = [os.environ["BLOODYPDF_CLI"], "security", action, str(source)]
        if action == "sign":
            args += ["--p12", str(self.p12), "--password-file", str(self.password)]
        return [*args, "--out", str(output), "--json"]

    def invoke(self, expected, *, env=None, timeout=60):
        before = {p: p.read_bytes() for p in self.root.iterdir()}
        result = subprocess.run(
            self.command(self.source, self.output), env=env,
            stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout,
        )
        self.assertNotIn(self.secret, result.stdout + result.stderr)
        self.assertEqual(result.returncode, expected, result.stderr)
        self.assertEqual(result.stderr, b"")
        for path, content in before.items():
            self.assertEqual(path.read_bytes(), content)
        self.assertEqual(set(self.root.iterdir()), set(before) | ({self.output} if expected == 0 else set()))
        return json.loads(result.stdout)

    def test_missing_or_unusable_credentials_leave_no_copy(self):
        self.invoke(3)
        for scenario, bundle in (
            ("damaged", b"bad PKCS#12"),
            ("password", identity(b"another credential")[0]),
            ("expired", identity(self.secret, expired=True)[0]),
            ("usage", identity(self.secret, can_sign=False)[0]),
        ):
            with self.subTest(scenario=scenario):
                self.p12.write_bytes(bundle)
                self.assertEqual(self.invoke(3)["reason"], "invalid_certificate")

    def test_signature_covers_the_entire_revision(self):
        bundle, _ = identity(self.secret)
        self.p12.write_bytes(bundle)
        self.assertEqual(self.invoke(0)["outcome"], "saved")
        data = self.output.read_bytes()
        self.assertTrue(data.startswith(self.source.read_bytes()))
        cms, content = signed_parts(data)
        self.assertTrue(cms and content)
        self.invoke(4)

    def test_existing_field_with_the_same_name_is_left_alone(self):
        self.p12.write_bytes(identity(self.secret)[0])
        for kind in ("/Sig", "/Tx"):
            with self.subTest(kind=kind):
                with pikepdf.Pdf.open(self.source, allow_overwriting_input=True) as pdf:
                    box = pdf.make_indirect(pikepdf.Dictionary(
                        Type=pikepdf.Name.Annot, Subtype=pikepdf.Name.Widget, FT=pikepdf.Name(kind), F=4,
                        T=pikepdf.String("BloodyPDFSignature"), Rect=[60, 630, 330, 680], P=pdf.pages[0].obj))
                    pdf.pages[0].Annots = pikepdf.Array([box])
                    form = pikepdf.Dictionary(Fields=pdf.make_indirect(pikepdf.Array([box])))
                    pdf.Root.AcroForm = pdf.make_indirect(form)
                    pdf.save(self.source)
                self.invoke(0)
                with pikepdf.Pdf.open(self.output) as pdf:
                    old, new = pdf.Root.AcroForm.Fields
                    self.assertNotIn("/V", old)
                    self.assertNotIn("/AP", old)
                    self.assertEqual([int(n) for n in new.Rect], [0, 0, 0, 0])
                    self.assertIn("/V", new)
                self.output.unlink()

    def test_existing_field_below_empty_or_named_parents_is_left_alone(self):
        self.p12.write_bytes(identity(self.secret)[0])
        # Parent names run from the innermost to the outermost.
        for parents, expected in (
            (("",), "BloodyPDFSignature_"),
            (("", ""), "BloodyPDFSignature_"),
            (("Group",), "BloodyPDFSignature"),
        ):
            with self.subTest(parents=parents):
                with pikepdf.Pdf.open(self.source, allow_overwriting_input=True) as pdf:
                    box = pdf.make_indirect(pikepdf.Dictionary(
                        Type=pikepdf.Name.Annot, Subtype=pikepdf.Name.Widget, FT=pikepdf.Name.Sig, F=4,
                        T=pikepdf.String("BloodyPDFSignature"), Rect=[60, 630, 330, 680], P=pdf.pages[0].obj))
                    pdf.pages[0].Annots = pikepdf.Array([box])
                    top = box
                    for name in parents:
                        parent = pdf.make_indirect(pikepdf.Dictionary(
                            T=pikepdf.String(name), Kids=pikepdf.Array([top])))
                        top.Parent = parent
                        top = parent
                    pdf.Root.AcroForm = pdf.make_indirect(pikepdf.Dictionary(Fields=pikepdf.Array([top])))
                    pdf.save(self.source)
                self.invoke(0)
                with pikepdf.Pdf.open(self.output) as pdf:
                    old, new = pdf.Root.AcroForm.Fields
                    for _ in parents:
                        old = old.Kids[0]
                    self.assertEqual(str(old.T), "BloodyPDFSignature")
                    self.assertNotIn("/V", old)
                    self.assertNotIn("/AP", old)
                    self.assertEqual(str(new.T), expected)
                    self.assertIn("/V", new)
                self.output.unlink()

    def test_form_errors_are_not_reported_as_credential_errors(self):
        self.p12.write_bytes(identity(self.secret)[0])
        for kind in ("no field list", "cycle", "null field", "valid"):
            with self.subTest(kind=kind):
                with pikepdf.Pdf.open(self.source, allow_overwriting_input=True) as pdf:
                    form = pikepdf.Dictionary()
                    if kind != "no field list":
                        form.Fields = pikepdf.Array([])
                    if kind == "null field":
                        form.Fields = pikepdf.Array([None])
                    if kind == "cycle":
                        loop = pdf.make_indirect(pikepdf.Dictionary(T=pikepdf.String("")))
                        loop.Kids = pikepdf.Array([loop])
                        form.Fields = pikepdf.Array([loop])
                    pdf.Root.AcroForm = pdf.make_indirect(form)
                    pdf.save(self.source)
                if kind == "valid":
                    self.assertEqual(self.invoke(0)["outcome"], "saved")
                else:
                    self.assertEqual(self.invoke(3)["reason"], "invalid_form")

    def test_password_file_errors_are_not_reported_as_credential_errors(self):
        self.p12.write_bytes(identity(self.secret)[0])
        self.password.unlink()
        self.assertEqual(self.invoke(3)["reason"], "invalid_password_file")
        for content in (b"", b"\xef\xbb\xbf" + self.secret, b"\xff\xfe"):
            with self.subTest(content=content[:3]):
                self.password.write_bytes(content)
                self.assertEqual(self.invoke(3)["reason"], "invalid_password_file")
        self.password.write_bytes(self.secret)
        self.assertEqual(self.invoke(0)["outcome"], "saved")

    @unittest.skipUnless(os.name == "posix", "requires a POSIX shell")
    def test_provider_timeout_differs_from_unavailable(self):
        # The timeout case takes the full 60 seconds.
        self.p12.write_bytes(identity(self.secret)[0])
        wrapper = self.root / "provider"
        env = dict(os.environ, REAL_PYTHON=os.environ["BLOODYPDF_PYTHON"], BLOODYPDF_PYTHON=str(wrapper))
        for body, reason in (
            ("exit 1", "provider_unavailable"),
            ("exec sleep 100", "provider_timeout"),
            ('exec "$REAL_PYTHON" "$@"', None),
        ):
            with self.subTest(body=body):
                wrapper.write_text(f"#!/bin/sh\n{body}\n")
                wrapper.chmod(0o700)
                started = time.monotonic()
                result = self.invoke(3 if reason else 0, env=env, timeout=90)
                self.assertEqual(result.get("reason"), reason)
                if reason == "provider_timeout":
                    self.assertGreaterEqual(time.monotonic() - started, 59)

    def test_signed_document_refuses_changes(self):
        self.p12.write_bytes(identity(self.secret)[0])
        self.invoke(0)
        before = self.output.read_bytes()
        destination = self.root / "changed.pdf"
        for action in ("clean", "sign"):
            with self.subTest(action=action):
                result = subprocess.run(
                    self.command(self.output, destination, action),
                    stdin=subprocess.DEVNULL, capture_output=True, timeout=60,
                )
                self.assertEqual(result.returncode, 3, result.stderr)
                self.assertEqual(json.loads(result.stdout)["reason"], "signature_would_be_invalidated")
                self.assertFalse(destination.exists())
                self.assertEqual(self.output.read_bytes(), before)

    @unittest.skipUnless(os.name == "posix", "requires a POSIX signal and shell")
    def test_interrupt_during_signing_discards_the_provider_result(self):
        self.p12.write_bytes(identity(self.secret)[0])
        original = self.source.read_bytes()
        # Hold the provider until the CLI has received SIGINT. Then let it sign
        # normally to prove even a late successful result is never published.
        wrapper = self.root / "wait-for-interrupt"
        wrapper.write_text(
            '#!/bin/sh\nset -eu\ncd "$GATE"\n: >ready\n'
            'while [ ! -f resume ]; do sleep 0.02; done\n'
            'exec "$REAL_PYTHON" "$@"\n'
        )
        wrapper.chmod(0o700)
        env = dict(os.environ, REAL_PYTHON=os.environ["BLOODYPDF_PYTHON"],
                   BLOODYPDF_PYTHON=str(wrapper), GATE=str(self.root))
        with subprocess.Popen(
            self.command(self.source, self.output), env=env,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        ) as process:
            deadline = time.monotonic() + 15
            try:
                while not (self.root / "ready").exists():
                    self.assertIsNone(process.poll())
                    self.assertLess(time.monotonic(), deadline, "provider did not start")
                    time.sleep(0.02)
                process.send_signal(signal.SIGINT)
            finally:
                (self.root / "resume").touch()
            stdout, stderr = process.communicate(timeout=60)
        self.assertEqual(process.returncode, 130, stderr)
        self.assertEqual(json.loads(stdout)["reason"], "cancelled")
        self.assertEqual(self.source.read_bytes(), original)
        self.assertFalse(self.output.exists())

    def test_openssl_accepts_signature_and_rejects_changed_content(self):
        bundle, pem = identity(self.secret)
        self.p12.write_bytes(bundle)
        self.invoke(0)
        cms, content = signed_parts(self.output.read_bytes())
        (self.root / "identity.pem").write_bytes(pem)
        (self.root / "signature.der").write_bytes(cms)

        def verify(payload):
            (self.root / "content").write_bytes(payload)
            return subprocess.run(
                ["openssl", "cms", "-verify", "-binary", "-cades", "-inform", "DER",
                 "-in", "signature.der", "-content", "content", "-CAfile", "identity.pem",
                 "-no-CApath", "-no-CAstore", "-purpose", "any", "-out", os.devnull],
                cwd=self.root, capture_output=True, timeout=15,
            )

        valid = verify(content)
        self.assertEqual(valid.returncode, 0, valid.stderr)
        self.assertNotEqual(verify(content.replace(b"%PDF-", b"%PDX-", 1)).returncode, 0)


if __name__ == "__main__":
    unittest.main()
