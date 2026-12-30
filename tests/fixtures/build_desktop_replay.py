"""Build the desktop replay used by tests/integration/test_desktop.py.

Run from the project root, with an absolute output folder outside the project:
    BLOODYPDF_OUT=/outside/dir python3 -B tests/fixtures/build_desktop_replay.py

The real desktop entry is linked with tests/fixtures/desktop_host.c in a temporary
copy of the workspace. The result is BLOODYPDF_OUT/desktop/replay, or replay.exe on
Windows. It is a test double. Never ship it or install it over the real application.
"""

import hashlib
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

FILES = ("workspace.blood", "package.lock")
FOLDERS = ("apps", "libs", "tests/fixtures/photo_consumer")
IGNORED = shutil.ignore_patterns(".*", "__pycache__")

# Keep the dependencies in step with apps/desktop/package.blood.
MANIFEST = """\
Package {
    name: "desktop"
    caps: [.Fs]
    deps: [
        Dep { name: "bloodypdf", source: .Path { path: "../../libs/bloodypdf" }, caps: [] }
        Dep { name: "photocodec", source: .Path { path: "../../libs/photocodec" }, caps: [], allow_ffi: true }
        Dep { name: "output", source: .Path { path: "../../libs/output" }, caps: [.Fs], allow_ffi: true }
    ]
    ffi: Ffi {
        symbols: ["bp_ui_*", "bp_image_*"]
        common: Link { c_sources: ["desktop_host.c"] }
    }
}
"""


def output_path():
    """Return the replay path, refusing an output folder inside the project."""
    value = os.environ.get("BLOODYPDF_OUT")
    if not value:
        raise SystemExit("BLOODYPDF_OUT is not set")
    if not Path(value).is_absolute():
        raise SystemExit(f"BLOODYPDF_OUT must be absolute: {value}")
    folder = (Path(value) / "desktop").resolve()
    if any(path.exists() and path.samefile(ROOT) for path in (folder, *folder.parents)):
        raise SystemExit(f"BLOODYPDF_OUT must be outside the project: {value}")
    return folder / ("replay.exe" if os.name == "nt" else "replay")


def copy_workspace(workspace):
    """Copy the build inputs, then swap the native window for the scripted host."""
    for name in FILES:
        target = workspace / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, target)
    for name in FOLDERS:
        shutil.copytree(ROOT / name, workspace / name, ignore=IGNORED)
    desktop = workspace / "apps" / "desktop"
    shutil.copyfile(ROOT / "tests" / "fixtures" / "desktop_host.c", desktop / "desktop_host.c")
    (desktop / "package.blood").write_bytes(MANIFEST.encode("utf-8"))


def build(output):
    with tempfile.TemporaryDirectory(prefix="bloodypdf-replay-") as holder:
        scratch = Path(holder).resolve()
        workspace = scratch / "workspace"
        output.parent.mkdir(parents=True, exist_ok=True)
        # A failed build must not leave an older replay for the tests to run.
        output.unlink(missing_ok=True)
        copy_workspace(workspace)
        subprocess.run(
            ["blood", "build", "desktop.main", "--offline", "--release", "-o", str(output)],
            cwd=workspace, env={**os.environ, "BLOOD_DB": str(scratch / "blood-db")}, check=True,
        )


def main():
    output = output_path()
    build(output)
    print(f"{hashlib.sha256(output.read_bytes()).hexdigest()}  {output}")


if __name__ == "__main__":
    main()
