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
DEFAULT_ANDROID_SDK_FALLBACK = Path("/Volumes/gamedev/android/sdk")


def run_cmd(
    cmd: list[str],
    cwd: Path | None = None,
    capture: bool = False,
    dry_run: bool = False,
) -> subprocess.CompletedProcess[str]:
    if dry_run:
        prefix = f"(cwd={cwd}) " if cwd is not None else ""
        print(f"[dry-run] {prefix}{' '.join(cmd)}")
        return subprocess.CompletedProcess(cmd, 0, "", "")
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


def normalize_arch(raw_arch: str, host_os: str, target: str) -> str:
    arch = raw_arch.strip().lower()
    if arch in {"x86_64", "amd64", "x64"}:
        return "x64"
    if arch in {"aarch64", "arm64", "arm64-v8a"}:
        return "arm64"
    if target == "host" and host_os == "windows" and arch == "x86":
        return "x64"
    raise SystemExit(f"Unsupported architecture: {raw_arch}")


def resolve_arch(host_os: str, target: str, arch_override: str | None) -> str:
    if target == "host":
        if arch_override:
            return normalize_arch(arch_override, host_os, target)
        if host_os == "windows":
            raw = os.environ.get("VSCMD_ARG_TGT_ARCH") or os.environ.get("PROCESSOR_ARCHITECTURE") or platform.machine()
        else:
            raw = platform.machine()
        return normalize_arch(raw, host_os, target)

    arch = normalize_arch(arch_override, host_os, target) if arch_override else "arm64"
    if target == "ios" and arch != "arm64":
        raise SystemExit(f"Unsupported iOS architecture: {arch} (only arm64 is supported)")
    if target in {"android", "iossim"} and arch not in {"arm64", "x64"}:
        raise SystemExit(f"Unsupported {target} architecture: {arch}")
    return arch


def resolve_mode(target: str, mode_override: str | None) -> str:
    if target in {"ios", "iossim"}:
        if mode_override is None:
            return "static"
        if mode_override != "static":
            raise SystemExit(f"Target {target} supports static builds only (got --mode {mode_override})")
        return "static"
    return mode_override or "all"


def parse_version_key(name: str) -> tuple[int | str, ...]:
    parts: list[int | str] = []
    for token in name.replace("-", ".").split("."):
        parts.append(int(token) if token.isdigit() else token)
    return tuple(parts)


def resolve_android_ndk() -> Path:
    for env_name in ("ODIN_ANDROID_NDK", "ANDROID_NDK_HOME", "ANDROID_NDK_ROOT"):
        value = os.environ.get(env_name)
        if value:
            ndk_dir = Path(value)
            if ndk_dir.is_dir():
                return ndk_dir
            raise SystemExit(f"{env_name} points to a missing directory: {ndk_dir}")

    sdk_dir: Path | None = None
    for env_name in ("ODIN_ANDROID_SDK", "ANDROID_SDK_ROOT", "ANDROID_HOME"):
        value = os.environ.get(env_name)
        if value:
            candidate = Path(value)
            if candidate.is_dir():
                sdk_dir = candidate
                break
    if sdk_dir is None and DEFAULT_ANDROID_SDK_FALLBACK.is_dir():
        sdk_dir = DEFAULT_ANDROID_SDK_FALLBACK

    if sdk_dir is not None:
        ndk_root = sdk_dir / "ndk"
        if ndk_root.is_dir():
            candidates = [p for p in ndk_root.iterdir() if p.is_dir()]
            if candidates:
                candidates.sort(key=lambda p: parse_version_key(p.name), reverse=True)
                return candidates[0]

    raise SystemExit(
        "Android NDK not found. Set ODIN_ANDROID_NDK/ANDROID_NDK_HOME/ANDROID_NDK_ROOT "
        "or ODIN_ANDROID_SDK/ANDROID_SDK_ROOT/ANDROID_HOME."
    )


def git_stdout(repo_dir: Path, *args: str) -> str:
    result = run_cmd(["git", "-C", str(repo_dir), *args], capture=True)
    return result.stdout.strip()


def ensure_upstream_source(source_dir: Path, remote: str, revision: str, dry_run: bool = False) -> None:
    if source_dir.exists():
        if not (source_dir / ".git").exists():
            raise SystemExit(f"Upstream source directory exists but is not a git repository: {source_dir}")
        status = git_stdout(source_dir, "status", "--porcelain", "--untracked-files=no")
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
                run_cmd(["git", "-C", str(source_dir), "checkout", "--detach", revision], dry_run=dry_run)
            else:
                run_cmd(["git", "-C", str(source_dir), "fetch", "--depth=1", "origin", revision], dry_run=dry_run)
                run_cmd(["git", "-C", str(source_dir), "checkout", "--detach", "FETCH_HEAD"], dry_run=dry_run)
        return

    print(f"Cloning {remote} into {source_dir}...")
    run_cmd(["git", "clone", "--depth=1", remote, str(source_dir)], dry_run=dry_run)
    if dry_run:
        run_cmd(["git", "-C", str(source_dir), "fetch", "--depth=1", "origin", revision], dry_run=True)
        run_cmd(["git", "-C", str(source_dir), "checkout", "--detach", "FETCH_HEAD"], dry_run=True)
        return
    head = git_stdout(source_dir, "rev-parse", "HEAD")
    if head != revision:
        run_cmd(["git", "-C", str(source_dir), "fetch", "--depth=1", "origin", revision])
        run_cmd(["git", "-C", str(source_dir), "checkout", "--detach", "FETCH_HEAD"])


def expected_artifacts(output_dir: Path, platform_tag: str, mode: str) -> list[Path]:
    modes = ("shared", "static") if mode == "all" else (mode,)
    files: list[Path] = []
    for item in modes:
        if platform_tag == "darwin":
            if item == "shared":
                files.append(output_dir / "libbasisu_c.dylib")
            else:
                files.extend([output_dir / "basisu_c.darwin.a", output_dir / "basisu_encoder.darwin.a"])
        elif platform_tag in {"linux", "android"}:
            if item == "shared":
                files.append(output_dir / "libbasisu_c.so")
            else:
                files.extend(
                    [
                        output_dir / f"basisu_c.{platform_tag}.a",
                        output_dir / f"basisu_encoder.{platform_tag}.a",
                    ]
                )
        elif platform_tag in {"ios", "iossim"}:
            files.extend(
                [
                    output_dir / f"basisu_c.{platform_tag}.a",
                    output_dir / f"basisu_encoder.{platform_tag}.a",
                ]
            )
        elif platform_tag == "windows":
            if item == "shared":
                files.extend([output_dir / "basisu_c.dll", output_dir / "basisu_c_shared.lib"])
            else:
                files.extend([output_dir / "basisu_c.lib", output_dir / "basisu_encoder.lib"])
    return files


def artifact_copies(build_dir: Path, output_dir: Path, platform_tag: str, mode: str) -> list[tuple[Path, Path]]:
    if platform_tag == "darwin":
        if mode == "shared":
            return [(build_dir / "libbasisu_c.dylib", output_dir / "libbasisu_c.dylib")]
        return [
            (build_dir / "libbasisu_c.a", output_dir / "basisu_c.darwin.a"),
            (build_dir / "basis_universal" / "libbasisu_encoder.a", output_dir / "basisu_encoder.darwin.a"),
        ]
    if platform_tag in {"linux", "android"}:
        if mode == "shared":
            return [(build_dir / "libbasisu_c.so", output_dir / "libbasisu_c.so")]
        return [
            (build_dir / "libbasisu_c.a", output_dir / f"basisu_c.{platform_tag}.a"),
            (build_dir / "basis_universal" / "libbasisu_encoder.a", output_dir / f"basisu_encoder.{platform_tag}.a"),
        ]
    if platform_tag in {"ios", "iossim"}:
        return [
            (build_dir / "libbasisu_c.a", output_dir / f"basisu_c.{platform_tag}.a"),
            (build_dir / "basis_universal" / "libbasisu_encoder.a", output_dir / f"basisu_encoder.{platform_tag}.a"),
        ]
    if platform_tag == "windows":
        if mode == "shared":
            return [
                (build_dir / "Release" / "basisu_c.dll", output_dir / "basisu_c.dll"),
                (build_dir / "Release" / "basisu_c.lib", output_dir / "basisu_c_shared.lib"),
            ]
        return [
            (build_dir / "Release" / "basisu_c.lib", output_dir / "basisu_c.lib"),
            (build_dir / "basis_universal" / "Release" / "basisu_encoder.lib", output_dir / "basisu_encoder.lib"),
        ]
    raise SystemExit(f"Unsupported platform tag: {platform_tag}")


def ensure_darwin_install_name(dylib_path: Path, dry_run: bool = False) -> None:
    if dry_run:
        print(f"[dry-run] Verify install name {DARWIN_INSTALL_NAME} on {dylib_path}")
        return
    result = run_cmd(["otool", "-D", str(dylib_path)], capture=True)
    lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    current_id = lines[1] if len(lines) >= 2 else ""
    if current_id != DARWIN_INSTALL_NAME:
        print(f"Setting install name on {dylib_path.name} ({current_id or '<empty>'} -> {DARWIN_INSTALL_NAME})...")
        run_cmd(["install_name_tool", "-id", DARWIN_INSTALL_NAME, str(dylib_path)])


def build_variant(
    base_dir: Path,
    output_dir: Path,
    host_os: str,
    target: str,
    platform_tag: str,
    arch: str,
    mode: str,
    jobs: int,
    android_api: str,
    ios_min_os: str,
    dry_run: bool = False,
) -> None:
    build_dir = base_dir / f"build_{mode}_{platform_tag}_{arch}"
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
    if target == "host":
        if host_os == "windows":
            configure_cmd.extend(["-A", arch])
    elif target == "android":
        ndk_dir = resolve_android_ndk()
        toolchain = ndk_dir / "build" / "cmake" / "android.toolchain.cmake"
        if not toolchain.is_file():
            raise SystemExit(f"Android NDK CMake toolchain missing: {toolchain}")
        abi = "arm64-v8a" if arch == "arm64" else "x86_64"
        configure_cmd.extend(
            [
                f"-DCMAKE_TOOLCHAIN_FILE={toolchain}",
                f"-DANDROID_ABI={abi}",
                f"-DANDROID_PLATFORM=android-{android_api}",
            ]
        )
    elif target in {"ios", "iossim"}:
        if host_os != "darwin":
            raise SystemExit(f"Target {target} requires a macOS host")
        sysroot = "iphoneos" if target == "ios" else "iphonesimulator"
        apple_arch = "arm64" if arch == "arm64" else "x86_64"
        configure_cmd.extend(
            [
                "-DCMAKE_SYSTEM_NAME=iOS",
                f"-DCMAKE_OSX_SYSROOT={sysroot}",
                f"-DCMAKE_OSX_ARCHITECTURES={apple_arch}",
                f"-DCMAKE_OSX_DEPLOYMENT_TARGET={ios_min_os}",
            ]
        )

    print(f"Configuring {mode} build ({platform_tag}_{arch}) in {build_dir.name}...")
    run_cmd(configure_cmd, dry_run=dry_run)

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
    run_cmd(build_cmd, dry_run=dry_run)

    if not dry_run:
        output_dir.mkdir(parents=True, exist_ok=True)
    for src, dst in artifact_copies(build_dir, output_dir, platform_tag, mode):
        if dry_run:
            print(f"[dry-run] copy {src} -> {dst}")
        else:
            if not src.is_file():
                raise SystemExit(f"Expected build output missing: {src}")
            shutil.copy2(src, dst)
        if platform_tag == "darwin" and mode == "shared" and dst.suffix == ".dylib":
            ensure_darwin_install_name(dst, dry_run=dry_run)


def verify_artifacts(output_dir: Path, platform_tag: str, mode: str) -> None:
    artifacts = expected_artifacts(output_dir, platform_tag, mode)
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
        "--target",
        choices=("host", "android", "ios", "iossim"),
        default="host",
        help="Target platform to build or verify (default: host).",
    )
    parser.add_argument(
        "--mode",
        choices=("all", "shared", "static"),
        default=None,
        help="Build mode (default: all on host/android, static on ios/iossim).",
    )
    parser.add_argument(
        "--arch",
        default=None,
        help="Target architecture override (x64 or arm64; auto-detected on host, arm64 on mobile).",
    )
    parser.add_argument(
        "--android-api",
        default=os.environ.get("ANDROID_API", "34"),
        help="Android API level (default: ANDROID_API or 34).",
    )
    parser.add_argument(
        "--ios-min-os",
        default=os.environ.get("IOS_MIN_OS") or os.environ.get("IOS_SIM_MIN") or "18.0",
        help="Minimum iOS / iOS Simulator deployment target (default: IOS_MIN_OS, IOS_SIM_MIN, or 18.0).",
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
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print build commands without running them.",
    )
    args = parser.parse_args(argv)
    if args.jobs < 1:
        parser.error("--jobs must be at least 1")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    base_dir = Path(__file__).resolve().parent
    host_os = detect_os()
    arch = resolve_arch(host_os, args.target, args.arch)
    mode = resolve_mode(args.target, args.mode)
    platform_tag = host_os if args.target == "host" else args.target
    output_dir = base_dir / f"{platform_tag}_{arch}"

    if args.verify_only:
        verify_artifacts(output_dir, platform_tag, mode)
        return 0

    ensure_upstream_source(base_dir / "basis_universal", UPSTREAM_REMOTE, UPSTREAM_REVISION, dry_run=args.dry_run)

    modes = ("shared", "static") if mode == "all" else (mode,)
    for item in modes:
        build_variant(
            base_dir,
            output_dir,
            host_os,
            args.target,
            platform_tag,
            arch,
            item,
            args.jobs,
            args.android_api,
            args.ios_min_os,
            dry_run=args.dry_run,
        )

    if not args.dry_run:
        verify_artifacts(output_dir, platform_tag, mode)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
