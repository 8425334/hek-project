#!/usr/bin/env python3
"""Build offline HEK release artifacts: wheels, optional single-file CLI, manifest.

Usage:
    python scripts/build_release.py                 # core + desktop wheels + manifest
    python scripts/build_release.py --single-file   # also PyInstaller one-file CLI
    python scripts/build_release.py --skip-desktop  # core only
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "hek-core" / "src"))

from hek_core.config import assets_root as _assets_root  # noqa: E402
from hek_core.kernel.versioning import source_fingerprint as _source_fingerprint  # noqa: E402


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _record_hash(data: bytes) -> str:
    return (
        "sha256="
        + base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode("ascii")
    )


def _project_meta(project_dir: Path) -> tuple[dict, dict]:
    data = tomllib.loads((project_dir / "pyproject.toml").read_text(encoding="utf-8"))
    return data["project"], data.get("tool", {}).get("setuptools", {})


def _iter_package(root: Path, package_name: str) -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        parts = path.relative_to(root).parts
        if "__pycache__" in parts or path.suffix in (".pyc", ".pyo"):
            continue
        files[f"{package_name}/{path.relative_to(root).as_posix()}"] = path.read_bytes()
    return files


def _build_wheel(
    project_dir: Path,
    package_dir: Path,
    package_name: str,
    extra_dirs: dict[str, Path],
    out_dir: Path,
) -> Path:
    project, _tool = _project_meta(project_dir)
    dist_name = str(project["name"])
    version = str(project["version"])
    normalized = dist_name.replace("-", "_")
    dist_info = f"{normalized}-{version}.dist-info"
    files = _iter_package(package_dir, package_name)
    for arc_prefix, source in extra_dirs.items():
        files.update(_iter_package(source, arc_prefix))
    metadata_lines = [
        "Metadata-Version: 2.1",
        f"Name: {dist_name}",
        f"Version: {version}",
        f"Summary: {project.get('description', '')}",
        f"Requires-Python: {project.get('requires-python', '>=3.11')}",
    ]
    for requirement in project.get("dependencies", []) or []:
        metadata_lines.append(f"Requires-Dist: {requirement}")
    files[f"{dist_info}/METADATA"] = ("\n".join(metadata_lines) + "\n").encode("utf-8")
    scripts = project.get("scripts", {}) or {}
    entry_lines = ["[console_scripts]"]
    for name, target in scripts.items():
        entry_lines.append(f"{name} = {target}")
    if len(entry_lines) > 1:
        files[f"{dist_info}/entry_points.txt"] = ("\n".join(entry_lines) + "\n").encode("utf-8")
    files[f"{dist_info}/WHEEL"] = (
        "Wheel-Version: 1.0\nGenerator: hek-build-release\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
    ).encode("utf-8")
    files[f"{dist_info}/top_level.txt"] = (package_name + "\n").encode("utf-8")
    record_lines: list[str] = []
    for arcname in sorted(files):
        data = files[arcname]
        record_lines.append(f"{arcname},{_record_hash(data)},{len(data)}")
    record_lines.append(f"{dist_info}/RECORD,,")
    files[f"{dist_info}/RECORD"] = ("\n".join(record_lines) + "\n").encode("utf-8")

    out_dir.mkdir(parents=True, exist_ok=True)
    wheel_path = out_dir / f"{normalized}-{version}-py3-none-any.whl"
    with zipfile.ZipFile(wheel_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for arcname in sorted(files):
            info = zipfile.ZipInfo(arcname, date_time=(2020, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, files[arcname])
    return wheel_path


def _clean_env(**overrides: str) -> dict[str, str]:
    env = dict(os.environ)
    for key in ("PYTHONPATH", "HEK_ASSETS_ROOT", "HEK_GLOBAL_DIR"):
        env.pop(key, None)
    env.update(overrides)
    return env


def _validate_envelope(text: str, expected_operation: str) -> dict:
    payload = json.loads(text)
    if not isinstance(payload, dict):
        raise RuntimeError("envelope is not a JSON object")
    for key in ("schema_version", "operation", "status", "data", "errors", "error_code", "exit_code"):
        if key not in payload:
            raise RuntimeError(f"envelope missing key: {key}")
    if payload.get("schema_version") != 1:
        raise RuntimeError(f"unsupported envelope schema_version: {payload.get('schema_version')!r}")
    if payload.get("status") != "ok" or payload.get("exit_code") != 0:
        raise RuntimeError(f"envelope status is not ok: {payload.get('status')!r} {payload.get('errors')}")
    if payload.get("operation") != expected_operation:
        raise RuntimeError(f"unexpected operation: {payload.get('operation')!r}")
    return payload


def _check_version_data(payload: dict, version: str, fingerprint: str) -> None:
    data = payload.get("data") or {}
    expected = {
        "core_version": version,
        "kit_version": version,
        "api_schema_version": 1,
        "protocol": "jsonrpc-2.0",
        "source_fingerprint": fingerprint,
    }
    for key, value in expected.items():
        if data.get(key) != value:
            raise RuntimeError(f"version envelope mismatch for {key}: {data.get(key)!r} != {value!r}")


def _check_catalog_data(payload: dict) -> int:
    data = payload.get("data") or {}
    groups = data.get("groups")
    total = int(data.get("total_gates") or 0)
    if not isinstance(groups, list) or not groups or total <= 0:
        raise RuntimeError("gates catalog envelope has no gates")
    return total


def _verify_wheel(wheel: Path, version: str, fingerprint: str, expected_gates: int) -> dict:
    with tempfile.TemporaryDirectory(prefix="hek-wheel-verify-") as directory:
        site = Path(directory) / "site"
        with zipfile.ZipFile(wheel) as archive:
            archive.extractall(site)
        runner = (
            "import sys; sys.path.insert(0, sys.argv[1]); "
            "from hek_core.cli.main import main; raise SystemExit(main(sys.argv[2:]))"
        )
        version_result = subprocess.run(
            [sys.executable, "-c", runner, str(site), "--version", "--json"],
            cwd=directory,
            env=_clean_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=120,
        )
        if version_result.returncode != 0:
            raise RuntimeError(f"wheel version command failed: {version_result.stderr or version_result.stdout}")
        version_payload = _validate_envelope(version_result.stdout, "app.version")
        _check_version_data(version_payload, version, fingerprint)
        catalog_result = subprocess.run(
            [sys.executable, "-c", runner, str(site), "gates", "catalog", "--json"],
            cwd=directory,
            env=_clean_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=120,
        )
        if catalog_result.returncode != 0:
            raise RuntimeError(f"wheel catalog command failed: {catalog_result.stderr or catalog_result.stdout}")
        catalog_payload = _validate_envelope(catalog_result.stdout, "gates.catalog")
        total = _check_catalog_data(catalog_payload)
        if total != expected_gates:
            raise RuntimeError(f"wheel catalog gate count {total} != expected {expected_gates}")
        return {
            "wheel": wheel.name,
            "version_envelope": "ok",
            "catalog_envelope": "ok",
            "total_gates": total,
        }


def _build_single_file(
    staged_package: Path,
    package_name: str,
    out_dir: Path,
    version: str,
    fingerprint: str,
    expected_gates: int,
) -> dict:
    try:
        import PyInstaller  # noqa: F401
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"PyInstaller is required for --single-file: {exc}") from exc
    out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="hek-pyinstaller-") as directory:
        base = Path(directory)
        stage_src = base / "src"
        package_target = stage_src / package_name
        shutil.copytree(staged_package, package_target)
        entry = base / "entry_hek.py"
        entry.write_text(
            "from hek_core.cli.main import main\n\nif __name__ == '__main__':\n    raise SystemExit(main())\n",
            encoding="utf-8",
        )
        command = [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--clean",
            "--onefile",
            "--name",
            "hek",
            "--distpath",
            str(out_dir),
            "--workpath",
            str(base / "build"),
            "--specpath",
            str(base / "spec"),
            "--paths",
            str(stage_src),
            "--collect-submodules",
            "hek_core",
            "--add-data",
            f"{stage_src / package_name / 'assets'}{os.pathsep}{package_name}/assets",
            "--add-data",
            f"{stage_src / package_name / 'contracts'}{os.pathsep}{package_name}/contracts",
            str(entry),
        ]
        result = subprocess.run(
            command,
            cwd=directory,
            env=_clean_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=900,
        )
        if result.returncode != 0:
            raise RuntimeError(
                "PyInstaller build failed:\n" + (result.stderr or result.stdout)[-4000:]
            )
    executable = out_dir / ("hek.exe" if os.name == "nt" else "hek")
    if not executable.is_file():
        raise RuntimeError(f"single-file executable not found: {executable}")
    with tempfile.TemporaryDirectory(prefix="hek-exe-verify-") as directory:
        version_result = subprocess.run(
            [str(executable), "--version", "--json"],
            cwd=directory,
            env=_clean_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=180,
        )
        if version_result.returncode != 0:
            raise RuntimeError(f"single-file version failed: {version_result.stderr or version_result.stdout}")
        version_payload = _validate_envelope(version_result.stdout, "app.version")
        _check_version_data(version_payload, version, fingerprint)
        catalog_result = subprocess.run(
            [str(executable), "gates", "catalog", "--json"],
            cwd=directory,
            env=_clean_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=180,
        )
        if catalog_result.returncode != 0:
            raise RuntimeError(f"single-file catalog failed: {catalog_result.stderr or catalog_result.stdout}")
        catalog_payload = _validate_envelope(catalog_result.stdout, "gates.catalog")
        total = _check_catalog_data(catalog_payload)
        if total != expected_gates:
            raise RuntimeError(f"single-file catalog gate count {total} != expected {expected_gates}")
    return {
        "executable": executable.name,
        "version_envelope": "ok",
        "catalog_envelope": "ok",
        "total_gates": total,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build HEK release artifacts")
    parser.add_argument("--single-file", action="store_true", help="also build PyInstaller one-file CLI")
    parser.add_argument("--skip-desktop", action="store_true", help="skip the Desktop wheel")
    parser.add_argument("--dist-dir", default=str(ROOT / "dist"), help="output directory (default: dist/)")
    args = parser.parse_args(argv)
    dist_dir = Path(args.dist_dir).resolve()
    dist_dir.mkdir(parents=True, exist_ok=True)

    core_project, _ = _project_meta(ROOT / "hek-core")
    desktop_project, _ = _project_meta(ROOT / "hek-desktop")
    core_version = str(core_project["version"])
    desktop_version = str(desktop_project["version"])
    if core_version != desktop_version:
        raise SystemExit(f"version mismatch: core {core_version} != desktop {desktop_version}")
    fingerprint = _source_fingerprint(_assets_root())

    with tempfile.TemporaryDirectory(prefix="hek-wheel-stage-") as directory:
        staged_core = Path(directory) / "hek_core"
        shutil.copytree(
            ROOT / "hek-core" / "src" / "hek_core",
            staged_core,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
        )
        shutil.copytree(
            ROOT / "hek-core" / "assets",
            staged_core / "assets",
            dirs_exist_ok=True,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
        )
        artifacts: list[dict] = []
        verification: dict = {}

        core_wheel = _build_wheel(
            ROOT / "hek-core",
            staged_core,
            "hek_core",
            {},
            dist_dir,
        )
        # Determine expected gate count from the staged package before verification.
        sys.path.insert(0, str(ROOT / "hek-core" / "src"))
        from hek_core.engine.gates.catalog import catalog as _catalog  # noqa: PLC0415

        expected_gates = int(_catalog()["total_gates"])
        verification["core_wheel"] = _verify_wheel(core_wheel, core_version, fingerprint, expected_gates)
        artifacts.append(
            {
                "name": core_wheel.name,
                "kind": "wheel",
                "package": "hek-core",
                "version": core_version,
                "path": core_wheel.relative_to(ROOT).as_posix() if core_wheel.is_relative_to(ROOT) else str(core_wheel),
                "sha256": _sha256_file(core_wheel),
                "size": core_wheel.stat().st_size,
            }
        )

        if not args.skip_desktop:
            desktop_wheel = _build_wheel(
                ROOT / "hek-desktop",
                ROOT / "hek-desktop" / "src" / "hek_desktop",
                "hek_desktop",
                {},
                dist_dir,
            )
            artifacts.append(
                {
                    "name": desktop_wheel.name,
                    "kind": "wheel",
                    "package": "hek-desktop",
                    "version": desktop_version,
                    "path": desktop_wheel.relative_to(ROOT).as_posix() if desktop_wheel.is_relative_to(ROOT) else str(desktop_wheel),
                    "sha256": _sha256_file(desktop_wheel),
                    "size": desktop_wheel.stat().st_size,
                }
            )

        if args.single_file:
            exe_dir = dist_dir / "single"
            verification["single_file"] = _build_single_file(
                staged_core, "hek_core", exe_dir, core_version, fingerprint, expected_gates
            )
            executable = exe_dir / ("hek.exe" if os.name == "nt" else "hek")
            artifacts.append(
                {
                    "name": executable.name,
                    "kind": "single-file-executable",
                    "package": "hek-core",
                    "version": core_version,
                    "platform": sys.platform,
                    "path": executable.relative_to(ROOT).as_posix() if executable.is_relative_to(ROOT) else str(executable),
                    "sha256": _sha256_file(executable),
                    "size": executable.stat().st_size,
                }
            )

    manifest = {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "core_version": core_version,
        "desktop_version": desktop_version,
        "kit_version": core_version,
        "api_schema_version": 1,
        "protocol": "jsonrpc-2.0",
        "source_fingerprint": fingerprint,
        "container_recipe": "hek-core/packaging/cli/Dockerfile",
        "artifacts": artifacts,
        "verification": verification,
    }
    manifest_path = dist_dir / "release-manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    checksum_lines = [f"{item['sha256']}  {item['name']}" for item in artifacts]
    checksum_lines.append(f"{_sha256_file(manifest_path)}  {manifest_path.name}")
    (dist_dir / "SHA256SUMS").write_text("\n".join(checksum_lines) + "\n", encoding="utf-8")

    print(f"core {core_version} · desktop {desktop_version} · fingerprint {fingerprint}")
    for item in artifacts:
        print(f"- {item['kind']}: {item['path']} ({item['size']} bytes) sha256={item['sha256'][:16]}…")
    print(f"manifest: {manifest_path}")
    print(f"checksums: {dist_dir / 'SHA256SUMS'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
