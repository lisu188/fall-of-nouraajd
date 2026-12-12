#!/usr/bin/env python3
"""Generate compile commands for native probes which run outside the main CMake build."""

from __future__ import annotations

import argparse
import json
import os
import sysconfig
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def command(source: str, compiler: str, *flags: str) -> dict[str, object]:
    path = str(ROOT / source)
    return {"directory": str(ROOT), "arguments": [compiler, *flags, "-c", path], "file": path}


def linuxProfiles(build: Path) -> list[dict[str, object]]:
    from pursuit_profile.run import prepareAdapter, solverFlags

    compiler = os.environ["CXX"]
    # The standalone solver uses an extracted Coords definition ahead of the engine headers.
    adapter = build / "adapter"
    prepareAdapter(ROOT, adapter)
    pursuit, _ = solverFlags(ROOT, adapter)
    callgrind = (
        "-std=c++26",
        "-O2",
        "-g",
        "-ffunction-sections",
        "-fdata-sections",
        "-DBOOST_ALLOW_DEPRECATED_HEADERS",
        "-DBOOST_BIND_GLOBAL_PLACEHOLDERS",
        "-DSDL_MAIN_HANDLED",
        "-DVSTD_USE_SDL3=1",
        "-Ivstd",
        "-Irandom-dungeon-generator",
        "-Ithird_party/simdjson",
        f"-I{sysconfig.get_path('include')}",
        "-Isrc",
        "-Isrc/core",
    )
    return [
        command("scripts/pursuit_profile/profile.cpp", compiler, *pursuit),
        command("src/core/CNavigationFlow.cpp", compiler, *pursuit),
        command("scripts/navigation_profile/callgrind.cpp", compiler, *callgrind),
        command("src/core/CPathFinder.cpp", compiler, *callgrind),
        command("src/core/CNavigationSearch.cpp", compiler, *callgrind),
        command("src/core/CNavigation.cpp", compiler, *callgrind),
        command("src/core/CFuture.cpp", compiler, *callgrind),
        command("scripts/navigation_profile/live-client.cpp", compiler, "-std=c++26", "-O2", "-g"),
    ]


def androidCommands() -> list[dict[str, object]]:
    # Only use the installed Gradle variant, including its real CPython and SDL include directories.
    (database,) = (ROOT / "android/app/.cxx").glob("Debug/*/arm64-v8a/compile_commands.json")
    commands: list[dict[str, object]] = json.loads(database.read_text(encoding="utf-8"))
    ndk = Path(os.environ["ANDROID_NDK_HOME"]) / "toolchains/llvm/prebuilt/linux-x86_64"
    commands.append(
        command(
            "android/tests/toolchain.cpp",
            str(ndk / "bin/clang++"),
            "--target=aarch64-linux-android28",
            f"--sysroot={ndk / 'sysroot'}",
            "-std=c++26",
            "-Wall",
            "-Wextra",
            "-pedantic-errors",
            "-pthread",
            "-fPIE",
            "-Ivstd",
        )
    )
    return commands


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", choices=("linux-profiles", "android"))
    parser.add_argument("build_dir", type=Path)
    args = parser.parse_args()
    build_dir = args.build_dir.resolve()
    build_dir.mkdir(parents=True, exist_ok=True)
    rows = androidCommands() if args.target == "android" else linuxProfiles(build_dir)
    (build_dir / "compile_commands.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
