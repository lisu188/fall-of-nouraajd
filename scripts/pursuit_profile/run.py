import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import platform
import random
import shutil
import statistics
import subprocess

ROOT = Path(__file__).resolve().parents[2]
SOURCE_FILES = (
    "src/core/CNavigationFlow.cpp",
    "src/core/CNavigationFlow.h",
    "src/core/CNavigation.cpp",
    "src/core/CNavigation.h",
    "src/core/CUtil.h",
)
SCENARIOS = (
    "cold_field",
    "warm_stationary",
    "moving_goal",
    "moving_chasers",
    "weighted_maze",
    "terrain_edit",
    "directed_connectors",
    "dynamic_provider",
)
FIELDS = (
    "scenario",
    "chasers",
    "mode",
    "turns",
    "milliseconds",
    "requests",
    "complete",
    "unreachable",
    "deferred",
    "checksum",
    "expansions",
    "rebuilds",
    "repairs",
    "cache_hits",
    "budget_peak",
    "dynamic_samples",
    "revalidations",
    "cell_probes",
    "node_lookups",
    "solver_cell_lookups",
    "heap_comparisons",
    "batch_requests",
)


def runCommand(command, **kwargs):
    return subprocess.check_output(command, text=True, **kwargs).strip()


def snapshotSources(ref, destination):
    hashes = {}
    for name in SOURCE_FILES:
        if ref == "WORKTREE":
            data = (ROOT / name).read_bytes()
        else:
            data = subprocess.check_output(["git", "show", f"{ref}:{name}"], cwd=ROOT)
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        hashes[name] = hashlib.sha256(data).hexdigest()
    return hashes


def prepareAdapter(source, destination):
    util = (source / "src/core/CUtil.h").read_text()
    begin = util.index("struct Coords {")
    end = util.index("\nstatic_assert", begin)
    preamble = """#pragma once
#include <algorithm>
#include <array>
#include <atomic>
#include <cmath>
#include <compare>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <map>
#include <memory>
#include <memory_resource>
#include <mutex>
#include <optional>
#include <span>
#include <vector>
"""
    path = destination / "core/CUtil.h"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(preamble + util[begin:end])
    navigation = (source / "src/core/CNavigation.cpp").read_text()
    begin = navigation.index("CNavigationBudget::CNavigationBudget")
    end = navigation.index("\nstruct CNavigationSnapshot::Data", begin)
    budget = destination / "budget.cpp"
    budget.write_text('#include "core/CNavigation.h"\n' + navigation[begin:end])
    return budget


def solverFlags(source, adapter, sanitize=False):
    has_batch = "void nextSteps(" in (source / "src/core/CNavigationFlow.h").read_text(encoding="utf-8")
    flags = ["-std=c++20", "-O3", "-DNDEBUG", "-march=native", "-pthread"]
    if sanitize:
        flags = ["-std=c++20", "-O1", "-g", "-fno-omit-frame-pointer", "-fsanitize=address,undefined", "-pthread"]
    flags.extend(["-I", str(adapter), "-I", str(source / "src")])
    if has_batch:
        flags.append("-DPURSUIT_HAS_BATCH=1")
    return flags, has_batch


def compileVersion(label, ref, output, compiler, sanitize):
    source = output / label / "source"
    hashes = snapshotSources(ref, source)
    adapter = output / label / "adapter"
    budget = prepareAdapter(source, adapter)
    executable = output / label / "profile"
    flags, has_batch = solverFlags(source, adapter, sanitize)
    command = [compiler, *flags]
    command.extend(
        [
            str(source / "src/core/CNavigationFlow.cpp"),
            str(budget),
            str(output / "profile.cpp"),
            "-o",
            str(executable),
        ]
    )
    subprocess.run(command, check=True)
    return {"executable": str(executable), "ref": ref, "hashes": hashes, "command": command, "batch": has_batch}


def measure(config, scenario, chasers, mode):
    command = [config["executable"], scenario, str(chasers), mode]
    try:
        output = runCommand(command, timeout=120, stderr=subprocess.STDOUT)
    except subprocess.CalledProcessError as error:
        Path(config["executable"]).with_name("failure.txt").write_text(json.dumps(command) + "\n" + error.output)
        raise
    values = next(csv.reader([output]))
    if len(values) != len(FIELDS):
        raise RuntimeError(f"unexpected benchmark output: {output}")
    return dict(zip(FIELDS, values))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline", default="36e2873cb035b8cbd29e6b28dc804d14222f2030")
    parser.add_argument("--after", default="WORKTREE")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--compiler", default="g++")
    parser.add_argument("--samples", type=int, default=7)
    parser.add_argument("--warmups", type=int, default=1)
    parser.add_argument("--chasers", type=int, nargs="+", default=[1, 32, 128, 512])
    parser.add_argument("--scenarios", nargs="+", choices=SCENARIOS, default=list(SCENARIOS))
    parser.add_argument("--baseline-only", action="store_true")
    parser.add_argument("--sanitize", action="store_true")
    args = parser.parse_args()
    if args.samples < 1 or args.warmups < 0 or any(n < 1 or n > 512 for n in args.chasers):
        parser.error("samples must be positive, warmups nonnegative, and chasers within 1..512")
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    shutil.copyfile(ROOT / "scripts/pursuit_profile/profile.cpp", output / "profile.cpp")
    shutil.copyfile(Path(__file__).resolve(), output / "runner.py")
    compiler = shutil.which(args.compiler)
    if not compiler:
        raise RuntimeError(f"compiler unavailable: {args.compiler}")
    affinity = None
    if hasattr(os, "sched_getaffinity"):
        try:
            affinity = min(os.sched_getaffinity(0))
            os.sched_setaffinity(0, {affinity})
        except OSError:
            affinity = None
    versions = {"before": compileVersion("before", args.baseline, output, compiler, args.sanitize)}
    if not args.baseline_only:
        versions["after"] = compileVersion("after", args.after, output, compiler, args.sanitize)
    metadata = {
        "scope": "isolated production CNavigationFlow solver with map/snapshot adapters; not full engine",
        "versions": versions,
        "compiler": runCommand([compiler, "--version"]),
        "platform": platform.platform(),
        "cpu_affinity": affinity,
        "sanitizer_environment": {
            key: os.environ.get(key) for key in ("ASAN_OPTIONS", "UBSAN_OPTIONS", "LSAN_OPTIONS")
        },
        "cpu_info": Path("/proc/cpuinfo").read_text() if Path("/proc/cpuinfo").exists() else platform.processor(),
        "harness_sha256": hashlib.sha256((output / "profile.cpp").read_bytes()).hexdigest(),
        "arguments": vars(args) | {"output": str(output)},
    }
    (output / "metadata.json").write_text(json.dumps(metadata, indent=2) + "\n")
    configurations = [(label, "scalar") for label in versions]
    if "after" in versions and versions["after"]["batch"]:
        configurations.append(("after", "batch"))
    rng = random.Random(20261207)
    rows = []
    expected = {}
    expected_work = {}
    raw_path = output / "results.csv"
    with raw_path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["round", "version", *FIELDS])
        writer.writeheader()
        for iteration in range(-args.warmups, args.samples):
            tasks = [(s, n, v, m) for s in args.scenarios for n in args.chasers for v, m in configurations]
            rng.shuffle(tasks)
            for scenario, chasers, label, mode in tasks:
                row = measure(versions[label], scenario, chasers, mode)
                key = scenario, chasers
                identity = tuple(row[name] for name in ("requests", "complete", "unreachable", "deferred", "checksum"))
                if key in expected and identity != expected[key]:
                    raise RuntimeError(f"work/result mismatch for {key}: {identity} != {expected[key]}")
                expected[key] = identity
                work_key = scenario, chasers, label, mode
                counters = tuple(row[name] for name in FIELDS[5:])
                if work_key in expected_work and counters != expected_work[work_key]:
                    raise RuntimeError(f"nondeterministic work counters for {work_key}")
                expected_work[work_key] = counters
                if iteration >= 0:
                    row.update({"round": iteration, "version": label})
                    writer.writerow(row)
                    handle.flush()
                    rows.append(row)
            print(f"completed round {iteration + 1}/{args.samples}", flush=True)
    summaries = []
    for scenario in args.scenarios:
        for chasers in args.chasers:
            for version, mode in configurations:
                selected = [
                    r
                    for r in rows
                    if r["scenario"] == scenario
                    and int(r["chasers"]) == chasers
                    and r["version"] == version
                    and r["mode"] == mode
                ]
                times = [float(r["milliseconds"]) for r in selected]
                summary = {
                    "scenario": scenario,
                    "chasers": chasers,
                    "version": version,
                    "mode": mode,
                    "median_ms": statistics.median(times),
                    "min_ms": min(times),
                    "max_ms": max(times),
                }
                summary.update({"turns": selected[0]["turns"]})
                summary.update({name: selected[0][name] for name in FIELDS[5:]})
                summaries.append(summary)
    with (output / "summary.csv").open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(summaries[0]))
        writer.writeheader()
        writer.writerows(summaries)
    print(json.dumps(summaries, indent=2))


if __name__ == "__main__":
    main()
