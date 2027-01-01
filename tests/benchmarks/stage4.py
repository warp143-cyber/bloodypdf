"""Measure fresh CLI processes on synthetic Stage 4 inputs, including their writes.

Use the provider interpreter with PyMuPDF and psutil installed. Set absolute
BLOODYPDF_PYTHON and BLOODYPDF_CLI paths. Run stage4.py --revision COMMIT.
A separate run samples resident bytes across the command and its children.
"""
import argparse
import hashlib
import json
import os
import platform
import random
import secrets
import shutil
import statistics
import subprocess
import tempfile
import time
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

# Run a minimal standalone driver so the competitor only imports its own dependencies.
REFERENCE = """
import pymupdf, shutil, sys
source, target = sys.argv[1:]
shutil.copyfile(source, target)
with pymupdf.open(target) as doc:
    for i, page in enumerate(doc, 1):
        number = str(i)
        width = pymupdf.get_text_length(number, fontname='helv', fontsize=10)
        page.insert_text((page.rect.width - 18 - width, page.rect.height - 18),
                         number, fontsize=10, fontname='helv')
    doc.saveIncr()
"""


def digest(data):
    return hashlib.sha256(data).hexdigest()


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def stream(payload, dictionary=b""):
    return b"<<" + dictionary + b"/Length %d>>\nstream\n" % len(payload) + payload + b"\nendstream"


def fixture(pages):
    """Freeze inputs across MuPDF versions, which generate different resource names."""
    kids = " ".join(f"{4 + i * 2} 0 R" for i in range(pages))
    objects = [
        b"<</Type/Catalog/Pages 2 0 R>>",
        f"<</Type/Pages/Count {pages}/Kids[{kids}]>>".encode(),
    ]
    if pages == 1:
        objects.extend([
            stream(random.Random(7001).randbytes(1600 * 2080 * 3),
                   b"/Type/XObject/Subtype/Image/Width 1600/Height 2080/ColorSpace/DeviceRGB/BitsPerComponent 8"),
            b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 480 624]/Resources<</XObject<</Scan 3 0 R>>>>/Contents 5 0 R>>",
            stream(b"q 480 0 0 624 0 0 cm /Scan Do Q"),
        ])
    else:
        objects.append(b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>")
        for i in range(1, pages + 1):
            objects.append(b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Resources<</Font<</F1 3 0 R>>>>"
                           b"/Contents %d 0 R>>" % (3 + 2 * i))
            objects.append(stream(b"BT /F1 11 Tf 36 720 Td (Record-%04d) Tj ET" % i))
    data = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n")
    offsets = bytearray(b"0000000000 65535 f \n")
    for i, obj in enumerate(objects, 1):
        offsets.extend(b"%010d 00000 n \n" % len(data))
        data.extend(b"%d 0 obj\n" % i + obj + b"\nendobj\n")
    start = len(data)
    count = len(objects) + 1
    data.extend(b"xref\n0 %d\n" % count + offsets + b"trailer\n<</Size %d/Root 1 0 R>>\n" % count)
    end = b"startxref\n%d\n" % start + b"%%EOF\n"
    if pages == 1:
        data.extend(b" " * (10_000_000 - len(data) - len(end)))
    return bytes(data) + end


def identity(root):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.serialization import pkcs12

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "Temporary benchmark")])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().issuer_name(name).subject_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=1))
            .sign(key, hashes.SHA256()))
    password = secrets.token_hex(20).encode()
    (root / "bundle-password").write_bytes(password)
    (root / "identity.p12").write_bytes(pkcs12.serialize_key_and_certificates(
        b"benchmark", key, cert, None, serialization.BestAvailableEncryption(password)))
    return cert.public_key()


def check_signature(path, key):
    import pikepdf
    from asn1crypto import cms
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec

    data = path.read_bytes()
    with pikepdf.open(path, attempt_recovery=False) as doc:
        field, = doc.Root.AcroForm.Fields
        sig = field.V
        start, end, tail, length = sig.ByteRange
        require(start == 0 and 0 < end < tail and tail + length == len(data), "signature range")
        gap = data[end:tail]
        require(gap[:1] == b"<" and gap[-1:] == b">" and
                bytes.fromhex(gap[1:-1].decode()) == bytes(sig.Contents), "signature gap")
        info, = cms.ContentInfo.load(bytes(sig.Contents))["content"]["signer_infos"]
    attrs = info["signed_attrs"]
    value, = [a["values"][0].native for a in attrs if a["type"].native == "message_digest"]
    require(value == hashlib.sha256(data[:end] + data[tail:]).digest(), "signed content")
    key.verify(info["signature"].native, attrs.untag().dump(), ec.ECDSA(hashes.SHA256()))


NUMBER_CLIP = (550, 750, 612, 792)


@lru_cache(maxsize=1000)
def number_pixels(number):
    """Render the expected label alone in the fixture's otherwise blank corner."""
    import pymupdf

    with pymupdf.open() as reference:
        page = reference.new_page(width=612, height=792)
        x = 594 - pymupdf.get_text_length(number, fontname="helv", fontsize=10)
        page.insert_text((x, 774), number, fontname="helv", fontsize=10)
        return page.get_pixmap(clip=NUMBER_CLIP).samples


def check_labels(doc):
    for i, page in enumerate(doc, 1):
        original, label = page.get_text("words")
        require(original[4] == f"Record-{i:04d}" and label[4] == str(i), "page content")
        require(abs(label[2] - 594) < 0.1 and label[1] < 774 < label[3], "number position")
        pixels = page.get_pixmap(clip=NUMBER_CLIP).samples
        require(min(pixels) < 128 and pixels == number_pixels(str(i)), f"invisible number on page {i}")


def check_result(path, case, pages, raw, key, password):
    import pymupdf as pdf

    with pdf.open(path) as doc:
        if case == "protect":
            require(doc.needs_pass and doc.authenticate(password) == 2, "reader access")
            require("AES" in doc.metadata["encryption"] and "256" in doc.metadata["encryption"],
                    "protection settings")
            with pdf.open(stream=raw, filetype="pdf") as source:
                require(source[0].get_pixmap().samples == doc[0].get_pixmap().samples, "render")
        elif case == "sign":
            require(path.read_bytes().startswith(raw), "modified before signing")
            check_signature(path, key)
        else:
            check_labels(doc)
        require(len(doc) == pages and not doc.is_repaired, "damaged PDF or wrong page count")


def memory_run(cmd, root, include_children):
    import psutil

    peak = samples = 0
    deadline = time.monotonic() + 120
    with subprocess.Popen(cmd, cwd=root, stdin=subprocess.DEVNULL,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as proc:
        try:
            try:
                parent = psutil.Process(proc.pid)
            except psutil.NoSuchProcess:
                proc.wait(timeout=120)
            while proc.poll() is None:
                if time.monotonic() >= deadline:
                    raise TimeoutError("memory run timed out")
                try:
                    rss = parent.memory_info().rss
                    if include_children:
                        rss += sum(p.memory_info().rss for p in parent.children(recursive=True))
                    peak = max(peak, rss)
                    samples += 1
                except psutil.NoSuchProcess:
                    pass
                time.sleep(0.002)
        finally:
            if proc.poll() is None:
                proc.kill()
    require(proc.returncode == 0, f"memory run exit {proc.returncode}")
    return {"sampled_peak_rss_bytes": peak or None, "samples": samples}


def schedule(tools, warmups, runs):
    for n in range(-warmups, runs):
        for tool in tools[::-1] if n % 2 else tools:
            yield tool, "warmup" if n < 0 else "timed"
    for tool in tools:
        yield tool, "memory"


def summarize(attempts):
    times = [r["seconds"] for r in attempts if r["phase"] == "timed" and "error" not in r]
    result = {"passed": len(times), "failures": sum("error" in r for r in attempts)}
    if times:
        result.update(median_s=statistics.median(times), min_s=min(times), max_s=max(times))
    return result


def commands(cli, python, case, source):
    if case == "sign":
        args = ["security", "sign", source, "--p12", "identity.p12",
                "--password-file", "bundle-password"]
    elif case == "protect":
        args = ["security", "protect", source, "--password-file", "reader",
                "--owner-password-file", "owner"]
    else:
        args = ["forms", "label", source, "--numbers"]
    commands = {"bloodypdf": [cli, *args, "--out", "output.pdf", "--json"]}
    if case == "label":
        commands["pymupdf"] = [python, "-I", "-B", "reference.py", source, "output.pdf"]
    return commands


def benchmark(args, root, cli, python):
    key = identity(root)
    password = secrets.token_hex(18)
    (root / "reader").write_text(password, encoding="ascii")
    (root / "owner").write_text(secrets.token_hex(18), encoding="ascii")
    (root / "reference.py").write_text(REFERENCE, encoding="ascii")
    output = root / "output.pdf"
    results = {}
    for case, pages in (("label", 100), ("label", 1000), ("protect", 1), ("sign", 100)):
        src = root / f"pages-{pages}.pdf"
        raw = fixture(pages)
        src.write_bytes(raw)
        tools = commands(cli, python, case, src.name)
        runs = {name: [] for name in tools}
        for name, phase in schedule(list(tools), args.warmups, args.runs):
            row = {"phase": phase}
            runs[name].append(row)
            cmd = tools[name]
            try:
                if phase == "memory":
                    row.update(memory_run(cmd, root, include_children=case != "label"))
                else:
                    start = time.perf_counter()
                    result = subprocess.run(cmd, cwd=root, capture_output=True,
                                            stdin=subprocess.DEVNULL, timeout=120)
                    row["seconds"] = time.perf_counter() - start
                    require(result.returncode == 0, f"command exit {result.returncode}")
                row["output_bytes"] = output.stat().st_size
                check_result(output, case, pages, raw, key, password)
            except Exception as exc:
                row["error"] = type(exc).__name__ + (f" {exc}" if isinstance(exc, ValueError) else "")
            finally:
                output.unlink(missing_ok=True)
            if not src.exists() or src.read_bytes() != raw:
                row["error"] = "source changed"
                src.write_bytes(raw)
        results[f"{case}_{pages}"] = {
            "input": src.name, "pages": pages, "dimensions_pt": [480, 624] if pages == 1 else [612, 792],
            "sha256": digest(raw), "input_bytes": len(raw), "attempts": runs,
            "commands": {k: v[1:] for k, v in tools.items()},
            "summary": {k: summarize(v) for k, v in runs.items()},
        }
    return results


def main():
    import psutil
    import pymupdf
    from importlib.metadata import version

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--runs", type=int, default=10)
    parser.add_argument("--warmups", type=int, default=1)
    parser.add_argument("--build", default="blood build cli.main --release --offline")
    parser.add_argument("--power", default="unspecified")
    parser.add_argument("--load", default="unspecified")
    parser.add_argument("--cpu", default=platform.processor() or platform.machine())
    args = parser.parse_args()
    cli = os.environ["BLOODYPDF_CLI"]
    python = os.environ["BLOODYPDF_PYTHON"]
    if not all(Path(path).is_absolute() and Path(path).is_file() for path in (cli, python)):
        parser.error("provide absolute CLI and Python executable paths")
    if args.runs < 1 or args.warmups < 0:
        parser.error("need positive runs and nonnegative warmups")
    with tempfile.TemporaryDirectory() as tmp:
        report = {
            **vars(args), "started_utc": datetime.now(timezone.utc).isoformat(),
            "platform": platform.platform(),
            "cores": psutil.cpu_count(), "ram_bytes": psutil.virtual_memory().total,
            "free_disk_bytes": shutil.disk_usage(tmp).free, "python": platform.python_version(),
            "cli_sha256": digest(Path(cli).read_bytes()), "pymupdf": pymupdf.VersionBind,
            "versions": {k: version(k) for k in ("cryptography", "pikepdf", "pyHanko", "psutil")},
            "memory": "Separate pass with 2 ms sleep. Maximum sampled RSS, including children for signing and protection. Shared pages may count twice. Null means no sample.",
            "measurement": "Fresh process through exit, including imports and file I/O. Local synthetic inputs.",
            "cases": benchmark(args, Path(tmp), cli, python),
        }
    print(json.dumps(report, indent=2))
    return int(any(s["failures"] for case in report["cases"].values() for s in case["summary"].values()))


if __name__ == "__main__":
    raise SystemExit(main())
