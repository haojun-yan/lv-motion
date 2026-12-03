"""Rebuild LV Motion's pure-Python Deformetrica wheel using its pinned source and patch."""
import argparse
import hashlib
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys
import tarfile
import tempfile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-archive", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--work-dir", type=Path, help="Existing short, writable directory for the temporary build")
    args = parser.parse_args()
    vendor = Path(__file__).resolve().parents[1] / "dependencies" / "vendor"
    archive = args.source_archive.resolve()
    output_dir = args.output.resolve()
    patch = vendor / "windows_compatibility.patch"
    with archive.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    if digest != "17c54ef6881e89186e7080d56c5c2f39050852b47fccdd164314e868afad1a16":
        raise ValueError("Deformetrica source checksum mismatch.")
    if hashlib.sha256(patch.read_bytes()).hexdigest() != "90c41a83ebb027dd7320169d3da501e655fa9fbf29df6173865e6e888a9034c9":
        raise ValueError("Deformetrica patch checksum mismatch.")
    # Legacy setuptools resolves some paths relative to its current working directory.
    # Prefer the shorter writable root when Windows has a deeply nested system temp path.
    candidates = [Path(tempfile.gettempdir()).resolve(), Path.cwd().resolve()]
    parent = args.work_dir.resolve() if args.work_dir else min(
        (path for path in candidates if os.access(path, os.W_OK)), key=lambda path: len(str(path)))
    if os.name == "nt" and not str(parent).startswith("\\\\?\\"):
        parent = Path("\\\\?\\" + str(parent))
    with tempfile.TemporaryDirectory(prefix="df-", dir=parent) as temporary:
        base = Path(temporary)
        directory = base / "src"
        with tarfile.open(archive) as source:
            for member in source:
                path = PurePosixPath(member.name)
                if (path.is_absolute() or ".." in path.parts or path.parts[:1] != ("deformetrica-4.3.0",)
                        or not (member.isdir() or member.isfile())):
                    raise ValueError("Unexpected entry in the Deformetrica source archive.")
                if member.isfile():
                    dest = directory.joinpath(*path.parts[1:])
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with source.extractfile(member) as original, dest.open("wb") as extracted:
                        shutil.copyfileobj(original, extracted)
        subprocess.run(["git", "-c", "core.longpaths=true", "apply", "--ignore-space-change", str(patch)],
                       cwd=directory, check=True)
        env = dict(os.environ, BUILD_GUI="True", SOURCE_DATE_EPOCH="315532800", PYTHONDONTWRITEBYTECODE="1")
        # Distutils substitutes brace expressions in its installation root. Keep this
        # argument relative so a sandbox or Windows user directory may contain braces.
        subprocess.run([sys.executable, "setup.py", "build", "--build-base", str(base / "b"),
                        "bdist_wheel", "--bdist-dir", "../i", "--dist-dir", "../w"],
                       cwd=directory, env=env, check=True)
        output_dir.mkdir(exist_ok=True, parents=True)
        wheel = "deformetrica-4.3.0+windows.3-py3-none-any.whl"
        shutil.copyfile(base / "w" / wheel, output_dir / wheel)


if __name__ == "__main__":
    main()
