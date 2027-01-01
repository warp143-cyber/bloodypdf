"""Time local AES-256 protection of a 10 MB PDF and verify each copy with MuPDF."""

import hashlib
import json
import os
from pathlib import Path
import random
import secrets
import statistics
import subprocess
import tempfile
import time

import pymupdf


def fixture():
    """A reproducible, incompressible RGB scan with a small trailing PDF comment."""
    data = random.Random(7001).randbytes(1600 * 2080 * 3)
    image = pymupdf.Pixmap(pymupdf.csRGB, 1600, 2080, data, False)
    with pymupdf.open() as doc:
        page = doc.new_page(width=480, height=624)
        page.insert_image(page.rect, pixmap=image)
        pdf = doc.tobytes()
    padding = 10_000_000 - len(pdf)
    assert padding > 0
    # Whitespace before the final marker leaves the xref offsets unchanged.
    start = pdf.rindex(b"startxref")
    return pdf[:start] + b" " * padding + pdf[start:]


def main():
    cli = os.environ["BLOODYPDF_CLI"]
    python = os.environ["BLOODYPDF_PYTHON"]
    raw = fixture()
    assert len(raw) == 10_000_000
    with pymupdf.open(stream=raw, filetype="pdf") as original:
        assert not original.is_repaired
        expected = original[0].get_pixmap().samples
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        path = root / "scan.pdf"
        path.write_bytes(raw)
        password = secrets.token_hex(18)
        (root / "reader").write_text(password, encoding="ascii")
        (root / "owner").write_text(secrets.token_hex(18), encoding="ascii")
        args = ["protect", path.name, "--password-file", "reader", "--owner-password-file", "owner"]
        samples = {"cli": [], "provider": []}
        for i in range(11):
            for name in (["cli", "provider"] if i % 2 == 0 else ["provider", "cli"]):
                target = root / f"result-{i}.pdf"
                cmd = ([cli, "security", *args, "--out", target.name, "--json"] if name == "cli"
                       else [python, "-I", "-B", "-m", "bloodypdf_protection", *args])
                start = time.perf_counter()
                run = subprocess.run(cmd, cwd=root, capture_output=True, timeout=65, check=True)
                elapsed = time.perf_counter() - start
                result = target.read_bytes() if name == "cli" else run.stdout
                with pymupdf.open(stream=result, filetype="pdf") as copy:
                    assert copy.needs_pass and copy.authenticate(password) == 2
                    assert "256" in copy.metadata["encryption"]
                    assert copy[0].get_pixmap().samples == expected
                assert path.read_bytes() == raw
                if i:
                    samples[name].append(elapsed)
    print(json.dumps({"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest(),
                      "load": os.getloadavg() if hasattr(os, "getloadavg") else None,
                      "seconds": samples,
                      "median": {key: statistics.median(times) for key, times in samples.items()}}))
    if max(samples["cli"]) > 5:
        raise SystemExit("Protection exceeded the five-second budget")


if __name__ == "__main__":
    main()
