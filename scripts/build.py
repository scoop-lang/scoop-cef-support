#!/usr/bin/env python3
"""Build a native, non-component CEF SDK with deferred GPU frame release."""

from __future__ import annotations

import argparse
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BRANCH = "8127"
CEF_VERSION = "158.0.7"
CEF = "89004482e7003e635a6178275ac8c294c1512103"
DEPOT = "132599ebbd8d22d1b1bd5ea703a6d3bc493edd71"
CHROMIUM = "158.0.8127.108"
SHA256 = "599f17abc63ad485a1aad779ed1f6086273cd0bb3785edd5e3a1a7073c6a71f3"
URL = f"https://storage.googleapis.com/chromium-browser-official/chromium-{CHROMIUM}.tar.xz"
PATCH = ROOT / "patches" / f"cef-{CEF[:7]}-deferred-paint.patch"
WINDOWS_PATCH = ROOT / "patches/windows-link/instance-tracer.patch"
PLATFORMS = {
    ("darwin", "arm64"): ("macosarm64", "arm64", []),
    ("linux", "x86_64"): ("linux64", "x64", ["chrome_sandbox"]),
    ("win32", "amd64"): ("windows64", "x64", ["bootstrap", "bootstrapc"]),
}
PGO_TARGETS = {"macosarm64": "mac-arm", "linux64": "linux", "windows64": "win64"}


def release_flags(target: str) -> str:
    # Keep CEF's default ThinLTO link level. The compiler still optimizes
    # with the profile pinned by this Chromium revision.
    flags = (
        "symbol_level=0 is_component_build=false generate_about_credits=true "
        "is_official_build=true use_thin_lto=true chrome_pgo_phase=2"
    )
    if target == "linux64":
        flags += " use_sysroot=true"
    return flags


def run(directory: Path, *args: object) -> None:
    command = [str(value) for value in args]
    print(f"[{directory}] {subprocess.list2cmdline(command)}", flush=True)
    subprocess.run(command, cwd=directory, check=True)


def checkout(directory: Path, url: str, revision: str) -> None:
    if not directory.exists():
        run(
            directory.parent,
            "git",
            "clone",
            "-c",
            "core.autocrlf=false",
            "--no-checkout",
            url,
            directory,
        )
        run(directory, "git", "checkout", "--detach", revision)
    verify_revision(directory, revision)


def verify_revision(directory: Path, revision: str) -> None:
    head = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=directory, text=True
    ).strip()
    if head != revision:
        raise SystemExit(
            f"{directory}: expected {revision}, found {head}. Choose a matching workspace."
        )


def prepare(work: Path, arch: str, archive: Path | None) -> None:
    tools = work / "depot_tools"
    cef = work / "cef"
    checkout(
        tools, "https://chromium.googlesource.com/chromium/tools/depot_tools.git", DEPOT
    )
    checkout(cef, "https://github.com/chromiumembedded/cef.git", CEF)
    automate = cef / "tools/automate/automate-git.py"
    if sys.platform == "win32":
        # Windows 11 bsdtar can reject Unicode paths in the official tarball
        # under a non-UTF-8 system locale. Use the Python extractor that CEF
        # already ships for earlier Windows versions, in a workspace copy.
        source = automate.read_text(encoding="utf-8")
        automate = work / "automate-win.py"
        automate.write_text(
            source.replace(" and sys.getwindowsversion().build < 22000:", ":", 1),
            encoding="utf-8",
        )
        run(tools, tools / "bootstrap/win_tools.bat")
    else:
        run(tools, "bash", "-ec", "source ./bootstrap_python3 && bootstrap_python3")
    src = work / "chromium/src"
    if archive is None:
        archive = work / "chromium.tar.xz"
        if not archive.exists() and not src.exists():
            temp = archive.with_name(archive.name + ".part")
            run(work, "curl", "-fL", "--retry", 4, "-C", "-", URL, "-o", temp)
            temp.replace(archive)
    if src.exists() and not (src / "cef").exists():
        # automate-git skips both the archive patches and sync on a retry.
        # Its patcher checks for already applied patches before modifying files.
        check_chromium(src)

        def patch(name: str, directory: Path) -> None:
            run(
                src,
                tools / "python-bin" / executable("python3"),
                cef / "tools/patcher.py",
                "--patch-file",
                cef / "patch/patches" / name,
                "--patch-dir",
                directory,
            )

        patch("tarball_deps", src)
        patch("tarball_gclient", tools)
        run(work / "chromium", tools / executable("gclient"), "sync", "--nohooks")
        patch("runhooks", src)
        run(work / "chromium", tools / executable("gclient"), "runhooks")
    run(
        work,
        sys.executable,
        automate,
        f"--download-dir={work}",
        f"--branch={BRANCH}",
        f"--checkout={CEF}",
        f"--{arch}-build",
        f"--chromium-archive={archive}",
        f"--chromium-archive-sha256={SHA256}",
        "--no-cef-update",
        "--no-depot-tools-update",
        "--no-build",
        "--no-distrib",
    )


def check_chromium(src: Path) -> None:
    values = dict(
        line.split("=", 1)
        for line in (src / "chrome/VERSION").read_text().splitlines()
        if "=" in line
    )
    version = ".".join(values[key] for key in ("MAJOR", "MINOR", "BUILD", "PATCH"))
    if version != CHROMIUM:
        raise SystemExit(f"Expected Chromium {CHROMIUM}, found {version}")


def apply_patch(directory: Path, patch: Path) -> None:
    if subprocess.run(
        ["git", "apply", "--reverse", "--check", patch],
        cwd=directory,
        stderr=subprocess.DEVNULL,
        check=False,
    ).returncode:
        run(directory, "git", "apply", patch)


def executable(name: str) -> str:
    return name + ".bat" if sys.platform == "win32" else name


def prepare_windows_archive(src: Path, tools: Path) -> None:
    # The source archive includes Linux's extensionless python3. CIPD installs
    # python3.exe alongside it, but GN tries the exact path in .gn first.
    python = src / "third_party/cpython3/host/bin/python3"
    if python.is_file() and python.with_suffix(".exe").is_file():
        with python.open("rb") as stream:
            linux_binary = stream.read(4) == b"\x7fELF"
        if linux_binary:
            python.replace(python.with_suffix(".elf"))

    # CEF's tarball mode skips all Git checkouts. These Windows-only DEPS
    # are absent from the Linux source archive, even after gclient sync.
    repos = {
        "gperf": "chromium/deps/gperf",
        "microsoft_dxheaders/src": "external/github.com/microsoft/DirectX-Headers",
        "microsoft_multimedia_redirection/src": "external/github.com/microsoft/multimedia-redirection",
        "microsoft_webauthn/src": "external/github.com/microsoft/webauthn",
        "perl": "chromium/deps/perl",
    }
    command = [str(tools / "gclient.bat"), "getdep", "--var", "chromium_git"]
    for name in repos:
        command.extend(["-r", f"src/third_party/{name}"])
    host, *revisions = subprocess.check_output(command, cwd=src, text=True).splitlines()
    if len(revisions) != len(repos):
        raise SystemExit("gclient getdep did not return all Windows dependencies")
    for (name, repo), revision in zip(repos.items(), revisions):
        directory = src / "third_party" / name
        if not (directory / ".git/HEAD").exists():
            # gperf already contains the Linux cipd subdirectory.
            run(src, "git", "init", "-q", directory)
        if subprocess.run(
            ["git", "rev-parse", "--verify", "--quiet", "HEAD"],
            cwd=directory,
            stdout=subprocess.DEVNULL,
            check=False,
        ).returncode:
            run(directory, "git", "fetch", "--depth=1", f"{host}/{repo}.git", revision)
            run(
                directory,
                "git",
                "-c",
                "core.autocrlf=false",
                "checkout",
                "--detach",
                revision,
            )
        verify_revision(directory, revision)


def verify_sdk(sdk: Path, target: str) -> None:
    binaries = {
        "macosarm64": [
            "Chromium Embedded Framework.framework/Chromium Embedded Framework"
        ],
        "linux64": ["libcef.so", "chrome-sandbox"],
        "windows64": ["libcef.dll", "bootstrapc.exe", "bootstrap.exe"],
    }
    for name in binaries[target]:
        if not (sdk / "Release" / name).is_file():
            raise SystemExit(f"Missing SDK binary: {name}")
    for name, symbol in (
        ("include/cef_version.h", CHROMIUM),
        ("include/cef_render_handler.h", "OnAcceleratedPaintWithFrame"),
        ("include/capi/cef_render_handler_capi.h", "on_accelerated_paint_with_frame"),
        ("libcef_dll/cpptoc/render_handler_cpptoc.cc", "OnAcceleratedPaintWithFrame"),
    ):
        if symbol not in (sdk / name).read_text(encoding="utf-8"):
            raise SystemExit(f"Missing {symbol} in {name}")
    print(sdk, flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "stage",
        choices=["all", "prepare", "configure", "build", "package", "verify"],
        nargs="?",
        default="all",
    )
    parser.add_argument(
        "--work",
        type=Path,
        default=ROOT / ".build/work",
        help="Dedicated automate-git workspace",
    )
    parser.add_argument(
        "--archive", type=Path, help="Local official Chromium source .tar.xz"
    )
    parser.add_argument(
        "--output", type=Path, help="Parent directory for cef-deferred_minimal"
    )
    parser.add_argument("-j", "--jobs", type=int, help="Override autoninja concurrency")
    args = parser.parse_args()
    host = (sys.platform, platform.machine().lower())
    if host not in PLATFORMS:
        parser.error(f"Unsupported native host: {host}")
    target, arch, extra = PLATFORMS[host]
    work = args.work.resolve()
    tools = work / "depot_tools"
    src = work / "chromium/src"
    out = args.output.resolve() if args.output else ROOT / ".build" / target
    sdk = out / "cef-deferred_minimal"
    if args.stage == "verify":
        return verify_sdk(sdk, target)
    if args.jobs is not None and args.jobs < 1:
        parser.error("jobs must be positive")
    config = f"Release_GN_{arch}"
    os.environ["DEPOT_TOOLS_UPDATE"] = "0"
    os.environ["PATH"] = os.pathsep.join(
        (str(tools), str(tools / "python-bin"), os.environ["PATH"])
    )
    os.environ["GN_OUT_CONFIGS"] = config
    flags = os.environ.setdefault("GN_DEFINES", release_flags(target))
    if target == "windows64":
        os.environ["DEPOT_TOOLS_WIN_TOOLCHAIN"] = "0"
        if not shutil.which("patch.exe"):
            # Git for Windows normally adds only its cmd directory to PATH.
            git = Path(
                subprocess.check_output(["git", "--exec-path"], text=True).strip()
            )
            patch_bin = git.parents[2] / "usr/bin"
            if not (patch_bin / "patch.exe").is_file():
                raise SystemExit(
                    "Add the Git for Windows usr/bin directory to PATH for patch.exe"
                )
            os.environ["PATH"] += os.pathsep + str(patch_bin)
    if args.stage in ("all", "prepare", "configure"):
        work.mkdir(parents=True, exist_ok=True)
        prepare(work, arch, args.archive.resolve() if args.archive else None)
    verify_revision(tools, DEPOT)
    check_chromium(src)
    cef = src / "cef"
    if args.stage != "package":
        verify_revision(cef, CEF)
        apply_patch(cef, PATCH)
        if target == "windows64" and not (src / ".git").exists():
            prepare_windows_archive(src, tools)
        if "chrome_pgo_phase=2" in flags.split() and "pgo_data_path=" not in flags:
            # Tarball builds skip the optional checkout_pgo_profiles hooks.
            # Fetch only the native profile before GN resolves its path.
            run(
                src,
                tools / "python-bin" / executable("python3"),
                "tools/update_pgo_profiles.py",
                f"--target={PGO_TARGETS[target]}",
                "update",
                "--gs-url-base=chromium-optimization-profiles/pgo_profiles",
            )
        if args.stage == "prepare":
            return
        if target == "macosarm64":
            run(src, "xcrun", "metal", "--version")
        create = (
            "cef_create_projects.bat"
            if target == "windows64"
            else "cef_create_projects.sh"
        )
        run(cef, cef / create)
        if args.stage == "configure":
            return
        if target == "windows64":
            # Full local builds link here. Split builds apply the same patch
            # when the final Ninja graph is assembled by the link job.
            apply_patch(src, WINDOWS_PATCH)
        jobs = ["-j", args.jobs] if args.jobs else []
        run(
            src,
            tools / executable("autoninja"),
            "-C",
            "out/" + config,
            *jobs,
            "cefclient",
            *extra,
        )
    out.mkdir(parents=True, exist_ok=True)
    run(
        cef / "tools",
        tools / "python-bin" / executable("python3"),
        "make_distrib.py",
        "--ninja-build",
        "--minimal",
        f"--{arch}-build",
        "--no-symbols",
        "--no-docs",
        "--no-archive",
        f"--output-dir={out}",
        "--distrib-subdir=cef-deferred",
    )
    verify_sdk(sdk, target)


if __name__ == "__main__":
    main()
