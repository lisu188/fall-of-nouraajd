#!/usr/bin/env python3
"""Compare first-party clang-tidy diagnostics with the reviewed Git base using the same target flags."""

from __future__ import annotations

import argparse
import json
import math
import re
import subprocess
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Sequence

ENGINE_PATHS = ("src", "native_plugins")
UNIT_PATHS = ("tests/unit",)
ANDROID_HOST = "src/platform/android"
MAX_SHARDS = 4
UNITS_PER_SHARD = 26
TARGETS = {
    "desktop": ENGINE_PATHS + UNIT_PATHS,
    "engine": ENGINE_PATHS,
    "unit": UNIT_PATHS,
    "json": ("tests/json", "src/core/CJson.cpp"),
    "sdl3": ("tests/sdl3", "src/gui/CRenderContext.cpp", "src/gui/CTextureUtil.cpp"),
    "navigation": ("scripts/navigation_profile/profile.cpp",),
    "ui": ("scripts/ui_text_profile",),
    "linux-profiles": (
        "scripts/navigation_profile/callgrind.cpp",
        "scripts/navigation_profile/live-client.cpp",
        "scripts/pursuit_profile",
        "src/core/CNavigationFlow.cpp",
        "src/core/CPathFinder.cpp",
        "src/core/CNavigationSearch.cpp",
        "src/core/CNavigation.cpp",
        "src/core/CFuture.cpp",
    ),
    "android": (ANDROID_HOST, "android/tests"),
    "android-engine": ("src",),
}
WINDOWS_PROFILES = {"ui": "scripts/ui_text_profile/", "navigation": "scripts/navigation_profile/"}
LINUX_PROFILE_DRIVERS = frozenset({"scripts/pursuit_profile/run.py", "scripts/navigation_profile/run-callgrind.sh"})
TARGET_INPUTS = {
    **{
        target: (directory, "cmake/", ".github/workflows/static-analysis.yml")
        for target, directory in WINDOWS_PROFILES.items()
    },
    "android": ("android/", ".github/workflows/android.yml", "scripts/analysis_commands.py"),
    "android-engine": ("android/", ".github/workflows/android.yml", "scripts/analysis_commands.py"),
}
SOURCE_ROOTS = frozenset(Path(path).parts[0] for paths in TARGETS.values() for path in paths)
SOURCE_EXTENSIONS = frozenset({".cc", ".cpp", ".cxx"})
HEADER_EXTENSIONS = frozenset({".h", ".hh", ".hpp", ".hxx", ".inl", ".ipp", ".tpp"})
GATED_CHECKS = frozenset(
    {
        "cppcoreguidelines-owning-memory",
        "cppcoreguidelines-virtual-class-destructor",
        "cppcoreguidelines-pro-type-member-init",
        "bugprone-dangling-handle",
        "bugprone-use-after-move",
        "modernize-use-override",
        "modernize-use-nullptr",
    }
)
ANALYSIS_FAILURE = re.compile(
    r"^(?:Skipping |Error while processing|Error while trying to load a compilation database:|Running without flags\.)",
    re.MULTILINE,
)
DIAGNOSTIC = re.compile(r"^(.+?):(\d+):(\d+): warning: (.+) \[([^\]]+)\]$")


def projectSources(database: Path, repository: Path, changed: set[str] | None = None) -> list[Path]:
    rows: object = json.loads(database.read_text(encoding="utf-8"))
    if not isinstance(rows, list):
        raise ValueError("compile_commands.json must contain an array")

    sources: set[Path] = set()
    root = repository.resolve()
    for row in rows:
        if not isinstance(row, dict):
            continue
        directory, filename = row.get("directory"), row.get("file")
        if not isinstance(directory, str) or not isinstance(filename, str):
            continue
        command, arguments = row.get("command"), row.get("arguments")
        if not (isinstance(command, str) and command.strip()) and not (
            isinstance(arguments, list)
            and arguments
            and all(isinstance(arg, str) for arg in arguments)
            and arguments[0].strip()
        ):
            continue
        source = (Path(directory) / filename).resolve()
        try:
            relative = source.relative_to(root)
        except ValueError:
            continue
        if not relative.parts or relative.parts[0] not in SOURCE_ROOTS:
            continue
        if source.suffix not in SOURCE_EXTENSIONS or not source.is_file():
            continue
        sources.add(source)
    return selectedSources(sources, root, changed)


def selectedSources(sources: set[Path], repository: Path, changed: set[str] | None) -> list[Path]:
    if changed is not None and any(
        Path(path).suffix.lower() in HEADER_EXTENSIONS | {".cmake"}
        or Path(path).name
        in {
            "CMakeLists.txt",
            ".clang-tidy",
            "static-analysis.yml",
            "android.yml",
            "run_clang_tidy.py",
            "analysis_commands.py",
            "vcpkg.json",
            "check-toolchain.sh",
            "bootstrap-deps.sh",
            "build.gradle.kts",
        }
        or path in {"vstd", "random-dungeon-generator"}
        for path in changed
    ):
        changed = None
    return sorted(sources if changed is None else sources.intersection(repository / path for path in changed))


def gitPaths(repository: Path, *args: str) -> set[str]:
    result = subprocess.check_output(["git", *args], cwd=repository, text=True, encoding="utf-8")
    return set(result.rstrip("\0").split("\0")) if result else set()


def expectedSources(repository: Path, target: str) -> set[Path]:
    expected = {
        repository / path
        for path in gitPaths(repository, "ls-files", "-z", "--", *TARGETS[target])
        if Path(path).suffix in SOURCE_EXTENSIONS
        and not (target == "android-engine" and path.startswith(ANDROID_HOST + "/"))
    }
    if not expected:
        raise ValueError(f"{target}: missing expected translation units in the checkout")
    return expected


def affectedSources(repository: Path, target: str, expected: set[Path], changed: set[str] | None) -> list[Path]:
    if target == "linux-profiles" and changed is not None and changed.intersection(LINUX_PROFILE_DRIVERS):
        return sorted(expected)
    if changed is not None and target in TARGET_INPUTS:
        changed = {
            path
            for path in changed
            if path.startswith((*TARGET_INPUTS[target], "src/", "third_party/simdjson/"))
            or path
            in {
                ".clang-tidy",
                "scripts/run_clang_tidy.py",
                "vcpkg.json",
                "vstd",
                "random-dungeon-generator",
            }
        }
    return selectedSources(expected, repository, changed)


def windowsProfileTargets(repository: Path, changed: set[str] | None) -> list[str]:
    return [
        target
        for target in WINDOWS_PROFILES
        if affectedSources(repository, target, expectedSources(repository, target), changed)
    ]


def targetSources(database: Path, repository: Path, target: str, changed: set[str] | None) -> list[Path]:
    expected = expectedSources(repository, target)
    missing = expected.difference(projectSources(database, repository))
    if missing:
        raise ValueError(f"{target}: missing expected translation units in {database}: {sorted(missing)}")
    return affectedSources(repository, target, expected, changed)


def shardPlan(sources: list[Path]) -> list[dict[str, int]]:
    count = min(MAX_SHARDS, math.ceil(len(sources) / UNITS_PER_SHARD))
    return [{"index": index, "count": count} for index in range(count)]


def shardSources(sources: list[Path], index: int, count: int) -> list[Path]:
    if not 0 <= index < count <= len(sources):
        raise ValueError(f"Invalid shard {index} of {count} for {len(sources)} selected units")
    return sources[index::count]


@dataclass(frozen=True, order=True)
class Finding:
    path: str
    line: int
    column: int
    check: str
    message: str
    context: str

    def key(self) -> tuple[str, int, str, str, str]:
        # Line numbers shift when code is inserted above an unchanged warning.
        return self.path, self.column, self.check, self.message, self.context


def newFindings(base: set[Finding], current: set[Finding]) -> list[Finding]:
    # Deduplicate header diagnostics across translation units, but count repeated identical statements.
    remaining = Counter(finding.key() for finding in base)
    added = []
    for finding in sorted(current):
        if remaining[finding.key()]:
            remaining[finding.key()] -= 1
        else:
            added.append(finding)
    return added


def findings(output: str, root: Path, originals: dict[Path, Path]) -> set[Finding]:
    result = set()
    files: dict[Path, list[str]] = {}
    for text in output.splitlines():
        match = DIAGNOSTIC.match(text)
        if not match:
            continue
        filename, line, column, message, checks = match.groups()
        selected = GATED_CHECKS.intersection(check.strip() for check in checks.split(","))
        path = (root / filename).resolve()
        if not selected or not path.is_relative_to(root):
            continue
        relative = path.relative_to(root)
        if relative.parts[0] not in SOURCE_ROOTS:
            continue
        if path not in files:
            files[path] = originals.get(path, path).read_text(encoding="utf-8").splitlines()
        context = files[path][int(line) - 1].strip()
        for check in selected:
            result.add(Finding(relative.as_posix(), int(line), int(column), check, message, context))
    return result


def baseOverlay(repository: Path, base: str, scratch: Path) -> tuple[Path, dict[Path, Path]]:
    # Keep compiler flags, generated headers and submodule installations identical. Overlay only
    # tracked native inputs that differ, without checking out a second copy of the game assets.
    originals = {}
    for name in gitPaths(
        repository, "diff", "--no-renames", "--name-only", "-z", "--diff-filter=MDT", base, "HEAD", "--", *SOURCE_ROOTS
    ):
        if Path(name).suffix not in HEADER_EXTENSIONS | SOURCE_EXTENSIONS:
            continue
        copy = scratch / name
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_bytes(subprocess.check_output(["git", "show", f"{base}:{name}"], cwd=repository))
        originals[repository / name] = copy
    roots = [
        {"type": "file", "name": path.as_posix(), "external-contents": copy.as_posix()}
        for path, copy in originals.items()
    ]
    overlay = scratch / "baseline.json"
    overlay.write_text(json.dumps({"version": 0, "use-external-names": False, "roots": roots}), encoding="utf-8")
    return overlay, originals


def scan(
    sources: list[Path],
    repository: Path,
    build_dir: Path,
    report_dir: Path,
    executable: str,
    jobs: int,
    originals: dict[Path, Path],
    overlay: Path | None = None,
    *,
    advisory: bool = False,
) -> set[Finding]:
    checks = ",".join(sorted(GATED_CHECKS))
    # Reset inherited checks for both sides of the comparison. The advisory report uses
    # the complete .clang-tidy configuration independently of the gate.
    selection = checks if advisory else "-*," + checks
    command = [executable, "--quiet", "--use-color=false", "--checks=" + selection, "-p", str(build_dir)]
    if overlay:
        command.append(f"--vfsoverlay={overlay}")

    def analyze(source: Path) -> set[Finding]:
        relative = source.relative_to(repository)
        proc = subprocess.run(
            [*command, str(source)],
            cwd=repository,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        output = proc.stdout + proc.stderr
        destination = report_dir / relative.with_suffix(".txt")
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(output or "No findings.\n", encoding="utf-8")
        if proc.returncode or "[clang-diagnostic-error]" in output or ANALYSIS_FAILURE.search(output):
            raise RuntimeError(f"{relative}: clang-tidy analysis failed ({proc.returncode})\n{output[-5000:]}")
        print(f"{report_dir.name}: scanned {relative}", flush=True)
        return findings(output, repository, originals)

    results: set[Finding] = set()
    report_dir.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=jobs) as executor:
        pending = [executor.submit(analyze, source) for source in sources]
        try:
            for future in as_completed(pending):
                results.update(future.result())
        except BaseException:
            for future in pending:
                future.cancel()
            raise
    (report_dir / "findings.json").write_text(
        json.dumps([asdict(f) for f in sorted(results)], indent=2), encoding="utf-8"
    )
    return results


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--build-dir", type=Path)
    mode.add_argument("--list-windows-profiles", action="store_true", help="List affected profiles before setup")
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parent.parent)
    parser.add_argument("--report-dir", type=Path, default=Path("analysis-reports/clang-tidy"))
    parser.add_argument("--changed-base")
    parser.add_argument("--target", choices=tuple(TARGETS), default="desktop")
    parser.add_argument("--advisory", action="store_true", help="Run the broader report without comparing findings")
    parser.add_argument("--all", action="store_true", help="Scan every target source regardless of the diff")
    shards = parser.add_mutually_exclusive_group()
    shards.add_argument("--plan-shards", action="store_true", help="Print the affected target's CI matrix as JSON")
    shards.add_argument("--shard", type=int, nargs=2, metavar=("INDEX", "COUNT"), help="Analyze one zero-based shard")
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--executable", default="clang-tidy-22")
    args = parser.parse_args(argv)

    if args.jobs < 1:
        parser.error("--jobs must be positive")

    repository = args.repo_root.resolve()
    base = args.changed_base
    changed = gitPaths(repository, "diff", "--name-only", "-z", "--no-renames", base, "HEAD") if base else None
    if args.all:
        changed = None
    if args.list_windows_profiles:
        print(",".join(windowsProfileTargets(repository, changed)))
        return 0
    build_dir = args.build_dir.resolve()
    database = build_dir / "compile_commands.json"
    sources = targetSources(database, repository, args.target, changed)
    if args.plan_shards:
        print(json.dumps(shardPlan(sources)))
        return 0
    if args.shard:
        sources = shardSources(sources, *args.shard)
    print(f"clang-tidy selected {len(sources)} {args.target} translation units", flush=True)
    if not sources:
        return 0

    enabled = subprocess.check_output(
        [args.executable, "--list-checks", "--checks=-*," + ",".join(sorted(GATED_CHECKS))],
        cwd=repository,
        text=True,
    )
    missing = GATED_CHECKS.difference(enabled.split())
    if missing:
        raise RuntimeError(f"clang-tidy cannot run required checks: {sorted(missing)}")

    report_dir = args.report_dir.resolve() / args.target
    advisory = args.advisory or not base
    current = scan(
        sources, repository, build_dir, report_dir / "current", args.executable, args.jobs, {}, advisory=advisory
    )
    if advisory:
        print(f"Advisory scan: {len(current)} selected diagnostics")
        return 0
    added = gitPaths(repository, "diff", "--name-only", "-z", "--no-renames", "--diff-filter=A", base, "HEAD")
    previous_sources = [source for source in sources if source.relative_to(repository).as_posix() not in added]
    with tempfile.TemporaryDirectory() as work:
        overlay, originals = baseOverlay(repository, base, Path(work))
        previous = scan(
            previous_sources, repository, build_dir, report_dir / "base", args.executable, args.jobs, originals, overlay
        )
    new = newFindings(previous, current)
    for finding in new:
        print(f"{finding.path}:{finding.line}:{finding.column}: {finding.message} [{finding.check}]")
    print(f"{len(previous)} baseline findings, {len(current)} current, {len(new)} new")
    return int(bool(new))


if __name__ == "__main__":
    raise SystemExit(main())
