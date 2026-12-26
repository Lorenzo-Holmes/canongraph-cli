from __future__ import annotations

import argparse
import hashlib
import os
import runpy
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

import setuptools
import wheel


ROOT = Path(__file__).resolve().parents[1]
SOURCE_DATE_EPOCH = 1_787_184_000  # 2026-08-20T00:00:00Z
EXPECTED_BACKEND = {"setuptools": "75.1.0", "wheel": "0.44.0"}


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build reproducible CanonGraph wheel and source ZIP artifacts."
    )
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    parser.add_argument(
        "--allow-dirty",
        action="store_true",
        help="Allow a source ZIP from a working tree with tracked changes.",
    )
    args = parser.parse_args()

    _check_backend()
    files = _tracked_files(allow_dirty=args.allow_dirty)
    version = str(runpy.run_path(ROOT / "src" / "canongraph" / "version.py")["__version__"])
    output = args.output.expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="canongraph-release-") as temporary:
        temporary_root = Path(temporary)
        first = _build_wheel(temporary_root / "wheel-a")
        second = _build_wheel(temporary_root / "wheel-b")
        if first.name != second.name or first.read_bytes() != second.read_bytes():
            raise RuntimeError("wheel rebuilds were not byte-for-byte reproducible")
        wheel_target = output / first.name
        _replace_file(first, wheel_target)

        source_name = f"CanonGraph-{version}-source.zip"
        first_source = temporary_root / "source-a" / source_name
        second_source = temporary_root / "source-b" / source_name
        _write_source_zip(first_source, files, version)
        _write_source_zip(second_source, files, version)
        if first_source.read_bytes() != second_source.read_bytes():
            raise RuntimeError("source ZIP rebuilds were not byte-for-byte reproducible")
        source_target = output / source_name
        _replace_file(first_source, source_target)

    for artifact in (wheel_target, source_target):
        print(f"{_sha256(artifact)}  {artifact.name}")
    return 0


def _check_backend() -> None:
    actual = {"setuptools": setuptools.__version__, "wheel": wheel.__version__}
    if actual != EXPECTED_BACKEND:
        expected = ", ".join(f"{key}=={value}" for key, value in EXPECTED_BACKEND.items())
        found = ", ".join(f"{key}=={value}" for key, value in actual.items())
        raise RuntimeError(
            f"release backend mismatch; expected {expected}; found {found}. "
            "Install requirements/release.txt first."
        )


def _tracked_files(*, allow_dirty: bool) -> list[Path]:
    if not allow_dirty:
        status = subprocess.run(
            [
                "git",
                "status",
                "--porcelain=v1",
                "-z",
                "--untracked-files=all",
                "--ignore-submodules=none",
            ],
            cwd=ROOT,
            check=True,
            capture_output=True,
        )
        if status.stdout:
            raise RuntimeError(
                "release checkout is not clean; commit or remove tracked and untracked changes"
            )
    result = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=ROOT,
        check=True,
        capture_output=True,
    )
    paths = [ROOT / item.decode("utf-8") for item in result.stdout.split(b"\0") if item]
    missing = [path for path in paths if not path.is_file()]
    if missing:
        raise RuntimeError(f"tracked release input is not a regular file: {missing[0]}")
    return sorted(paths, key=lambda path: path.relative_to(ROOT).as_posix())


def _build_wheel(destination: Path) -> Path:
    destination.mkdir(parents=True)
    environment = os.environ.copy()
    environment["SOURCE_DATE_EPOCH"] = str(SOURCE_DATE_EPOCH)
    cache = destination.parent / "pip-cache"
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "wheel",
            str(ROOT),
            "--no-deps",
            "--no-build-isolation",
            "--wheel-dir",
            str(destination),
            "--cache-dir",
            str(cache),
        ],
        cwd=ROOT,
        env=environment,
        check=True,
    )
    wheels = list(destination.glob("*.whl"))
    if len(wheels) != 1:
        raise RuntimeError(f"expected one wheel, found {len(wheels)}")
    return wheels[0]


def _write_source_zip(target: Path, files: list[Path], version: str) -> None:
    timestamp = (2026, 8, 20, 0, 0, 0)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.tmp")
    prefix = f"CanonGraph-{version}"
    try:
        with zipfile.ZipFile(
            temporary,
            "w",
            compression=zipfile.ZIP_DEFLATED,
            compresslevel=9,
        ) as archive:
            for path in files:
                relative = path.relative_to(ROOT).as_posix()
                info = zipfile.ZipInfo(f"{prefix}/{relative}", timestamp)
                info.compress_type = zipfile.ZIP_DEFLATED
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                archive.writestr(info, path.read_bytes(), compresslevel=9)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def _replace_file(source: Path, target: Path) -> None:
    temporary = target.with_name(f".{target.name}.tmp")
    try:
        shutil.copyfile(source, temporary)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


if __name__ == "__main__":
    raise SystemExit(main())
