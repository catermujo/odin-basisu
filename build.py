#!/usr/bin/env python3
"""Build Basis Universal native libraries for basisu_odin."""

from __future__ import annotations

import argparse
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

UPSTREAM_REMOTE = "https://github.com/BinomialLLC/basis_universal.git"
UPSTREAM_REVISION = "1e9ab1f575cd52d2bfc053dd4def2da5f091316f"

DARWIN_INSTALL_NAME = "@rpath/libbasisu_c.dylib"


def run_cmd(cmd: list[str], cwd: Path | None = None, capture: bool = False) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            cmd,
            cwd=cwd,
            check=True,
            text=True,
            capture_output=capture,
        )
    except FileNotFoundError as exc:
        raise SystemExit(f"Required executable not found: {cmd[0]}") from exc
    except subprocess.CalledProcessError as exc:
        details = ""
        if capture:
            stderr = (exc.stderr or "").strip()
            stdout = (exc.stdout or "").strip()
            details = f"\n{stderr or stdout}" if (stderr or stdout) else ""
        raise SystemExit(f"Command failed ({exc.returncode}): {' '.join(cmd)}{details}") from exc


def detect_os() -> str:
    system = platform.system().lower()
    if system == "darwin":
        return "darwin"
    if system == "linux":
        return "linux"
    if system == "windows":
        return "windows"
    raise SystemExit(f"Unsupported host OS: {platform.system()}")


def normalize_arch(raw_arch: str, host_os: str) -> str:
    arch = raw_arch.strip().lower()
    if arch in {"x86_64", "amd64", "x64"}:
        return "x64"
    if arch in {"aarch64", "arm64"}:
        return "arm64"
    if host_os == "windows" and arch == "x86":
        return "x64"
    raise SystemExit(f"Unsupported architecture: {raw_arch}")


def detect_arch(host_os: str, arch_override: str | None) -> str:
    if arch_override:
        return normalize_arch(arch_override, host_os)
    if host_os == "windows":
        raw = os.environ.get("VSCMD_ARG_TGT_ARCH") or os.environ.get("PROCESSOR_ARCHITECTURE") or platform.machine()
    else:
        raw = platform.machine()
    return normalize_arch(raw, host_os)


def git_stdout(repo_dir: Path, *args: str) -> str:
    result = run_cmd(["git", "-C", str(repo_dir), *args], capture=True)
    return result.stdout.strip()


def ensure_upstream_source(source_dir: Path, remote: str, revision: str) -> None:
    if source_dir.exists():
        if not (source_dir / ".git").exists():
            raise SystemExit(f"Upstream source directory exists but is not a git repository: {source_dir}")
        status = git_stdout(source_dir, "status", "--porcelain")
        if status:
            raise SystemExit(
                f"Upstream source directory has uncommitted changes: {source_dir}\n"
                "Clean or remove it before rebuilding."
            )
        head = git_stdout(source_dir, "rev-parse", "HEAD")
        if head != revision:
            print(f"Updating {source_dir.name} to {revision}...")
            has_local = subprocess.run(
                ["git", "-C", str(source_dir), "rev-parse", "--verify", f"{revision}^{{commit}}"],
                check=False,
                text=True,
                capture_output=True,
            ).returncode == 0
            if has_local:
                run_cmd(["git", "-C", str(source_dir), "checkout", "--detach", revision])
            else:
                run_cmd(["git", "-C", str(source_dir), "fetch", "--depth=1", "origin", revision])
                run_cmd(["git", "-C", str(source_dir), "checkout", "--detach", "FETCH_HEAD"])
        return

    print(f"Cloning {remote} into {source_dir}...")
    run_cmd(["git", "clone", "--depth=1", remote, str(source_dir)])
    head = git_stdout(source_dir, "rev-parse", "HEAD")
    if head != revision:
        run_cmd(["git", "-C", str(source_dir), "fetch", "--depth=1", "origin", revision])
        run_cmd(["git", "-C", str(source_dir), "checkout", "--detach", "FETCH_HEAD"])


def expected_artifacts(output_dir: Path, host_os: str, mode: str) -> list[Path]:
    modes = ("shared", "static") if mode == "all" else (mode,)
    files: list[Path] = []
    for item in modes:
        if host_os == "darwin":
            if item == "shared":
                files.append(output_dir / "libbasisu_c.dylib")
            else:
                files.extend([output_dir / "basisu_c.darwin.a", output_dir / "basisu_encoder.darwin.a"])
        elif host_os == "linux":
            if item == "shared":
                files.append(output_dir / "libbasisu_c.so")
            else:
                files.extend([output_dir / "basisu_c.linux.a", output_dir / "basisu_encoder.linux.a"])
        elif host_os == "windows":
            if item == "shared":
                files.extend([output_dir / "basisu_c.dll", output_dir / "basisu_c_shared.lib"])
            else:
                files.extend([output_dir / "basisu_c.lib", output_dir / "basisu_encoder.lib"])
    return files


def artifact_copies(build_dir: Path, output_dir: Path, host_os: str, mode: str) -> list[tuple[Path, Path]]:
    if host_os == "darwin":
        if mode == "shared":
            return [(build_dir / "libbasisu_c.dylib", output_dir / "libbasisu_c.dylib")]
        return [
            (build_dir / "libbasisu_c.a", output_dir / "basisu_c.darwin.a"),
            (build_dir / "basis_universal" / "libbasisu_encoder.a", output_dir / "basisu_encoder.darwin.a"),
        ]
    if host_os == "linux":
        if mode == "shared":
            return [(build_dir / "libbasisu_c.so", output_dir / "libbasisu_c.so")]
        return [
            (build_dir / "libbasisu_c.a", output_dir / "basisu_c.linux.a"),
            (build_dir / "basis_universal" / "libbasisu_encoder.a", output_dir / "basisu_encoder.linux.a"),
        ]
    if host_os == "windows":
        if mode == "shared":
            return [
                (build_dir / "Release" / "basisu_c.dll", output_dir / "basisu_c.dll"),
                (build_dir / "Release" / "basisu_c.lib", output_dir / "basisu_c_shared.lib"),
            ]
        return [
            (build_dir / "Release" / "basisu_c.lib", output_dir / "basisu_c.lib"),
            (build_dir / "basis_universal" / "Release" / "basisu_encoder.lib", output_dir / "basisu_encoder.lib"),
        ]
    raise SystemExit(f"Unsupported host OS: {host_os}")


def ensure_darwin_install_name(dylib_path: Path) -> None:
    result = run_cmd(["otool", "-D", str(dylib_path)], capture=True)
    lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    current_id = lines[1] if len(lines) >= 2 else ""
    if current_id != DARWIN_INSTALL_NAME:
        print(f"Setting install name on {dylib_path.name} ({current_id or '<empty>'} -> {DARWIN_INSTALL_NAME})...")
        run_cmd(["install_name_tool", "-id", DARWIN_INSTALL_NAME, str(dylib_path)])


def build_variant(base_dir: Path, output_dir: Path, host_os: str, arch: str, mode: str, jobs: int) -> None:
    build_dir = base_dir / f"build_{mode}_{host_os}_{arch}"
    shared_flag = "ON" if mode == "shared" else "OFF"

    configure_cmd = [
        "cmake",
        "-S",
        str(base_dir),
        "-B",
        str(build_dir),
        "-DCMAKE_BUILD_TYPE=Release",
        f"-DBASISU_BUILD_SHARED={shared_flag}",
    ]
    if host_os == "windows":
        configure_cmd.extend(["-A", arch])

    print(f"Configuring {mode} build in {build_dir.name}...")
    run_cmd(configure_cmd)

    build_cmd = [
        "cmake",
        "--build",
        str(build_dir),
        "--target",
        "basisu_c",
        "--config",
        "Release",
        "--parallel",
        str(jobs),
    ]
    print(f"Building {mode} library ({jobs} jobs)...")
    run_cmd(build_cmd)

    output_dir.mkdir(parents=True, exist_ok=True)
    for src, dst in artifact_copies(build_dir, output_dir, host_os, mode):
        if not src.is_file():
            raise SystemExit(f"Expected build output missing: {src}")
        shutil.copy2(src, dst)
        if host_os == "darwin" and mode == "shared" and dst.suffix == ".dylib":
            ensure_darwin_install_name(dst)


def verify_artifacts(output_dir: Path, host_os: str, mode: str) -> None:
    artifacts = expected_artifacts(output_dir, host_os, mode)
    missing_or_empty: list[Path] = []
    for path in artifacts:
        if not path.is_file() or path.stat().st_size == 0:
            missing_or_empty.append(path)
    if missing_or_empty:
        formatted = "\n".join(f"  - {path}" for path in missing_or_empty)
        raise SystemExit(f"Missing or empty artifacts:\n{formatted}")
    for path in artifacts:
        print(f"Verified {path} ({path.stat().st_size} bytes)")


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build Basis Universal native libraries for basisu_odin.")
    parser.add_argument(
        "--mode",
        choices=("all", "shared", "static"),
        default="all",
        help="Build mode to run or verify (default: all).",
    )
    parser.add_argument(
        "--arch",
        default=None,
        help="Target architecture override (x64 or arm64; auto-detected by default).",
    )
    parser.add_argument(
        "--jobs",
        type=int,
        default=os.cpu_count() or 1,
        help="Number of parallel build jobs (default: CPU count).",
    )
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="Verify expected artifacts exist and are non-empty without building.",
    )
    args = parser.parse_args(argv)
    if args.jobs < 1:
        parser.error("--jobs must be at least 1")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    base_dir = Path(__file__).resolve().parent
    host_os = detect_os()
    arch = detect_arch(host_os, args.arch)
    output_dir = base_dir / f"{host_os}_{arch}"

    if args.verify_only:
        verify_artifacts(output_dir, host_os, args.mode)
        return 0

    ensure_upstream_source(base_dir / "basis_universal", UPSTREAM_REMOTE, UPSTREAM_REVISION)

    modes = ("shared", "static") if args.mode == "all" else (args.mode,)
    for mode in modes:
        build_variant(base_dir, output_dir, host_os, arch, mode, args.jobs)

    verify_artifacts(output_dir, host_os, args.mode)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
