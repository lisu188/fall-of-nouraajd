"""Contract tests for target coverage and the C++ diagnostic comparison."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import analysis_commands, run_clang_tidy
from scripts.run_clang_tidy import (
    GATED_CHECKS,
    TARGETS,
    baseOverlay,
    findings,
    newFindings,
    projectSources,
    scan,
    targetSources,
)


class StaticAnalysisSourceSelectionTest(unittest.TestCase):
    def testAndroidEngineShardsCoverEachSelectedUnitOnceWithoutIdleRunners(self):
        for size, runners in ((0, 0), (1, 1), (26, 1), (27, 2), (104, 4), (105, 4)):
            with self.subTest(size=size):
                sources = [Path(f"src/{index}.cpp") for index in range(size)]
                plan = run_clang_tidy.shardPlan(sources)
                self.assertEqual(runners, len(plan))
                shards = [run_clang_tidy.shardSources(sources, item["index"], item["count"]) for item in plan]
                self.assertTrue(all(shards))
                self.assertCountEqual(sources, [source for shard in shards for source in shard])
        for index, count in ((-1, 1), (0, 0), (1, 1), (0, 2)):
            with self.subTest(index=index, count=count), self.assertRaises(ValueError):
                run_clang_tidy.shardSources([Path("src/a.cpp")], index, count)

    def testAndroidEngineAnalysisUsesOnlyKnownVariantInputsOutsideApkJob(self):
        root = Path(__file__).resolve().parents[1]
        workflow = (root / ".github/workflows/android.yml").read_text(encoding="utf-8")
        self.assertIn("  android-engine:", workflow)
        assembly, engine = workflow.split("  android-engine:", 1)
        self.assertIn("timeout-minutes: 90", assembly)
        self.assertIn("--plan-shards", assembly)
        self.assertIn("android/.deps/vcpkg_installed/arm64-android-dynamic/include", assembly)
        self.assertIn("android/.deps/python-*-aarch64-linux-android/**/include/python3.*", assembly)
        self.assertIn("android/app/.cxx/Debug/*/arm64-v8a/compile_commands.json", assembly)
        self.assertIn("needs: build-arm64", engine)
        self.assertIn("needs.build-arm64.outputs.engine-shards != '[]'", engine)
        self.assertIn("--target android-engine", engine)
        self.assertIn("--shard", engine)
        self.assertNotIn("bootstrap-deps.sh", engine)
        self.assertNotIn("assembleDebug", engine)

    def testIndependentEngineAndTestJobsCoverDesktopWithoutOverlap(self):
        self.assertEqual(set(TARGETS["desktop"]), set(TARGETS["engine"]) | set(TARGETS["unit"]))
        self.assertTrue(set(TARGETS["engine"]).isdisjoint(TARGETS["unit"]))

    def testWindowsProfilesRestoreSuffixedBuildCachesAndValidatePartialHits(self):
        workflows = Path(__file__).resolve().parents[1] / ".github" / "workflows"
        job = (workflows / "static-analysis.yml").read_text(encoding="utf-8").split("  windows-profiles:", 1)[1]
        key = next(line.strip().removeprefix("key: ") for line in job.splitlines() if line.strip().startswith("key: "))
        producer = (workflows / "build.yml").read_text(encoding="utf-8")
        producer_key = key.replace("x64-windows-release", "${{ env.VCPKG_TARGET_TRIPLET }}")
        self.assertIn("key: " + producer_key, producer)
        self.assertIn(
            "key: ${{ steps.restore-vcpkg-installed.outputs.cache-primary-key }}-${{ github.run_id }}-${{ github.run_attempt }}",
            producer,
        )
        self.assertIn(f"restore-keys: |\n            {key}-", job)
        self.assertIn('if ($env:DEPS_HIT -ne "true")', job)

    def testWindowsProfileSelectionFollowsTargetInputs(self):
        ui = "scripts/ui_text_profile"
        navigation = "scripts/navigation_profile"
        profiles = {
            ui: {f"{ui}/profile.cpp", f"{ui}/choice_profile.cpp"},
            f"{navigation}/profile.cpp": {f"{navigation}/profile.cpp"},
        }
        both = ["ui", "navigation"]
        with patch("scripts.run_clang_tidy.gitPaths", side_effect=lambda *args: profiles[args[-1]]):
            for changed, expected in (
                (None, both),
                (set(), []),
                ({"src/core/CGame.cpp", "tests/unit/Fixture.h", f"{navigation}/live-client.cpp"}, []),
                ({f"{navigation}/callgrind.cpp", f"{ui}/choice_profile.cpp"}, ["ui"]),
                ({f"{navigation}/profile.cpp"}, ["navigation"]),
                ({f"{ui}/ProfileDisplay.h"}, ["ui"]),
                ({f"{navigation}/CMakeLists.txt"}, ["navigation"]),
                ({"src/core/CGame.h"}, both),
                ({"third_party/simdjson/simdjson.h"}, both),
                ({"cmake/triplets/x64-windows-release.cmake"}, both),
                ({"vstd"}, both),
                ({"scripts/run_clang_tidy.py"}, both),
                ({".github/workflows/static-analysis.yml"}, both),
            ):
                with self.subTest(changed=changed):
                    self.assertEqual(expected, run_clang_tidy.windowsProfileTargets(Path.cwd(), changed))

    def testWindowsProfileTargetsEnableSdlArchitectureProbe(self):
        # SDL3ConfigVersion.cmake uses try_compile on SDL_detect_arch.c before importing its targets.
        root = Path(__file__).resolve().parents[1]
        for profile in ("navigation_profile", "ui_text_profile"):
            with self.subTest(profile=profile):
                cmake = (root / "scripts" / profile / "CMakeLists.txt").read_text(encoding="utf-8")
                self.assertRegex(cmake, r"project\([^)]*LANGUAGES\s+C\s+CXX\)")

    def test_excludes_dependencies_generated_files_and_external_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sources = [
                root / "src" / "core" / "CMap.cpp",
                root / "native_plugins" / "plugin.cpp",
                root / "vstd" / "dependency.cpp",
                root / "build" / "generated.cpp",
            ]
            for source in sources:
                source.parent.mkdir(parents=True, exist_ok=True)
                source.write_text("int main() { return 0; }\n", encoding="utf-8")
            database = root / "compile_commands.json"
            database.write_text(
                json.dumps(
                    [
                        {"directory": str(root), "file": str(source), "arguments": ["clang++", "-c", str(source)]}
                        for source in sources
                    ]
                ),
                encoding="utf-8",
            )

            self.assertEqual(
                projectSources(database, root),
                [root / "native_plugins" / "plugin.cpp", root / "src" / "core" / "CMap.cpp"],
            )
            self.assertEqual(
                projectSources(database, root, {"src/core/CMap.cpp"}),
                [root / "src" / "core" / "CMap.cpp"],
            )
            self.assertEqual(projectSources(database, root, set()), [])
            self.assertEqual(
                projectSources(database, root, {"src/core/CMap.hpp"}),
                [root / "native_plugins" / "plugin.cpp", root / "src" / "core" / "CMap.cpp"],
            )
            self.assertEqual(
                projectSources(database, root, {"src/core/CMap.h", "src/core/CMap.cpp"}),
                [root / "native_plugins" / "plugin.cpp", root / "src" / "core" / "CMap.cpp"],
            )

    def test_rejects_invalid_compile_database(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database = root / "compile_commands.json"
            database.write_text("{}", encoding="utf-8")
            with self.assertRaises(ValueError):
                projectSources(database, root)


class AnalysisGateTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.path = "src/core/CTest.cpp"
        self.source = self.root / self.path
        self.source.parent.mkdir(parents=True)
        self.statement = "int *p = 0;"
        self.source.write_text(self.statement + "\n" + self.statement + "\n", encoding="utf-8")
        self.database = self.root / "compile_commands.json"
        rows = [{"directory": str(self.root), "file": self.path, "command": "clang++ -c " + self.path}]
        self.database.write_text(json.dumps(rows), encoding="utf-8")

    def testLinuxProfileDriversInvalidateTheProfileTarget(self):
        target = "linux-profiles"
        expected = {
            self.root / path for path in ("src/core/CNavigationFlow.cpp", "scripts/pursuit_profile/profile.cpp")
        }
        for driver in ("scripts/pursuit_profile/run.py", "scripts/navigation_profile/run-callgrind.sh"):
            with self.subTest(driver=driver):
                self.assertCountEqual(expected, run_clang_tidy.affectedSources(self.root, target, expected, {driver}))
                self.assertEqual([], run_clang_tidy.affectedSources(self.root, "engine", expected, {driver}))
        self.assertEqual([], run_clang_tidy.affectedSources(self.root, target, expected, {"scripts/unrelated/run.py"}))

    def testLinuxProfilesUseTheDriverFlagsForEachCompiledSource(self):
        root = Path(__file__).resolve().parents[1]
        with patch.dict("os.environ", CXX="clang++"):
            subprocess.run(
                [sys.executable, "-B", "scripts/analysis_commands.py", "linux-profiles", str(self.root)],
                check=True,
                cwd=root,
            )
        rows = json.loads(self.database.read_text(encoding="utf-8"))
        flags = {Path(row["file"]).relative_to(root).as_posix(): row["arguments"][1:-2] for row in rows}
        pursuit = {"scripts/pursuit_profile/profile.cpp", "src/core/CNavigationFlow.cpp"}
        callgrind = {
            "scripts/navigation_profile/callgrind.cpp",
            "src/core/CPathFinder.cpp",
            "src/core/CNavigationSearch.cpp",
            "src/core/CNavigation.cpp",
            "src/core/CFuture.cpp",
        }
        client = "scripts/navigation_profile/live-client.cpp"
        self.assertCountEqual(pursuit | callgrind | {client}, flags)
        self.assertEqual(len(rows), len(flags))
        self.assertTrue((self.root / "adapter/core/CUtil.h").is_file())
        solver_flags = flags["scripts/pursuit_profile/profile.cpp"]
        self.assertIn("-std=c++20", solver_flags)
        self.assertIn("-DPURSUIT_HAS_BATCH=1", solver_flags)
        includes = [solver_flags[i + 1] for i, flag in enumerate(solver_flags) if flag == "-I"]
        self.assertEqual([str(self.root / "adapter"), str(root / "src")], includes)
        self.assertEqual(solver_flags, flags["src/core/CNavigationFlow.cpp"])
        harness_flags = flags["scripts/navigation_profile/callgrind.cpp"]
        for flag in ("-std=c++26", "-O2", "-g", "-ffunction-sections", "-fdata-sections", "-Isrc/core"):
            self.assertIn(flag, harness_flags)
        for path in callgrind:
            self.assertEqual(harness_flags, flags[path])
        self.assertEqual(["-std=c++26", "-O2", "-g"], flags[client])
        for path in pursuit | callgrind:
            if path.startswith("src/"):
                self.assertIn(path, TARGETS["linux-profiles"])
        with patch("scripts.run_clang_tidy.gitPaths", return_value=set(flags)):
            for path in pursuit | callgrind | {client}:
                self.assertEqual([root / path], targetSources(self.database, root, "linux-profiles", {path}))

    def testAndroidEngineAndHostUseTheRealVariantDatabaseWithoutOverlap(self):
        host = "src/platform/android/Game.cpp"
        probe = "android/tests/toolchain.cpp"
        second = "src/gui/CGui.cpp"
        variant = self.root / "android/app/.cxx/Debug/hash/arm64-v8a"
        variant.mkdir(parents=True)
        rows = []
        for path in (self.path, second, host):
            (self.root / path).parent.mkdir(parents=True, exist_ok=True)
            (self.root / path).touch()
            command = "clang++ --target=aarch64-linux-android28 -std=c++26 -c " + path
            rows.append({"directory": str(self.root), "file": path, "command": command})
        (variant / "compile_commands.json").write_text(json.dumps(rows), encoding="utf-8")
        (self.root / probe).parent.mkdir(parents=True)
        (self.root / probe).touch()
        with patch.object(analysis_commands, "ROOT", self.root), patch.dict("os.environ", ANDROID_NDK_HOME="ndk"):
            commands = analysis_commands.androidCommands()
        self.assertEqual(rows, commands[:-1])
        self.database.write_text(json.dumps(commands), encoding="utf-8")
        with patch("scripts.run_clang_tidy.gitPaths", return_value={host, probe}):
            self.assertCountEqual(
                [self.root / host, self.root / probe], targetSources(self.database, self.root, "android", None)
            )
        engine = [self.source, self.root / second]
        with patch("scripts.run_clang_tidy.gitPaths", return_value={self.path, second, host}):
            for changed, expected in (
                (None, engine),
                ({self.path}, [self.source]),
                ({host, probe, "res/config.json", "tests/unit/Fixture.h"}, []),
                ({"src/core/CTest.h"}, engine),
                ({"android/CMakeLists.txt"}, engine),
                ({"android/bootstrap-deps.sh"}, engine),
                ({"android/app/build.gradle.kts"}, engine),
                ({".github/workflows/android.yml"}, engine),
                ({"scripts/analysis_commands.py"}, engine),
            ):
                with self.subTest(changed=changed):
                    self.assertEqual(expected, targetSources(self.database, self.root, "android-engine", changed))
            self.database.write_text(json.dumps(rows[:1]), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "CGui.cpp"):
                targetSources(self.database, self.root, "android-engine", {self.path})

    def testWindowsProfileSelectionUsesOnlyChangedUnitsUnlessAnIncludedHeaderChanged(self):
        ui = "scripts/ui_text_profile"
        profile, choice = f"{ui}/profile.cpp", f"{ui}/choice_profile.cpp"
        (self.root / ui).mkdir(parents=True)
        rows = []
        for path in (profile, choice):
            (self.root / path).touch()
            rows.append({"directory": str(self.root), "file": path, "command": "clang-cl /c " + path})
        self.database.write_text(json.dumps(rows), encoding="utf-8")
        with patch("scripts.run_clang_tidy.gitPaths", return_value={profile, choice}):
            self.assertEqual(
                [self.root / choice],
                targetSources(self.database, self.root, "ui", {choice, "tests/unit/Fixture.h"}),
            )
            self.assertEqual(
                [self.root / choice, self.root / profile],
                targetSources(self.database, self.root, "ui", {f"{ui}/ProfileDisplay.h"}),
            )

    def testMissingExpectedUnitFailsEvenWhenDiffWouldSelectNothing(self):
        for paths, pattern in (({self.path, "tests/unit/new.cpp"}, "new.cpp"), (set(), "missing expected")):
            with patch("scripts.run_clang_tidy.gitPaths", return_value=paths), self.assertRaisesRegex(
                ValueError, pattern
            ):
                targetSources(self.database, self.root, "desktop", set())

    def testDatabaseEntryWithoutCompileCommandDoesNotCountAsCoverage(self):
        for fields in ({}, {"arguments": []}, {"arguments": [None]}, {"command": "  "}):
            entry = {"directory": str(self.root), "file": self.path, **fields}
            self.database.write_text(json.dumps([entry]), encoding="utf-8")
            with self.subTest(fields=fields), patch(
                "scripts.run_clang_tidy.gitPaths", return_value={self.path}
            ), self.assertRaisesRegex(ValueError, "missing expected"):
                targetSources(self.database, self.root, "desktop", None)

    def testCurrentAndBaseRunIdenticalFocusedChecks(self):
        proc = subprocess.CompletedProcess([], 0, "", "")
        args = ([self.source], self.root, self.root, self.root / "output", "clang-tidy", 1, {})
        with patch("scripts.run_clang_tidy.subprocess.run", return_value=proc) as tool:
            scan(*args)
            scan(*args, overlay=self.root / "baseline.json")
            scan(*args, advisory=True)
        current, base, broad = [call.args[0] for call in tool.call_args_list]
        checks = "--checks=-*," + ",".join(sorted(GATED_CHECKS))
        self.assertIn(checks, current)
        self.assertIn(checks, base)
        self.assertNotIn(checks, broad)
        self.assertNotIn(f"--vfsoverlay={self.root / 'baseline.json'}", current)
        self.assertIn(f"--vfsoverlay={self.root / 'baseline.json'}", base)

    def testHeaderAndConfigurationChangesInvalidateWholeTarget(self):
        with patch("scripts.run_clang_tidy.gitPaths", return_value={self.path}):
            for path in (
                "src/gui/Gui.h",
                "tests/unit/Fixture.hpp",
                "cmake/flags.cmake",
                ".clang-tidy",
                "CMakeLists.txt",
                "scripts/run_clang_tidy.py",
                "vcpkg.json",
                "vstd",
                "random-dungeon-generator",
            ):
                with self.subTest(path=path):
                    self.assertEqual([self.source], targetSources(self.database, self.root, "desktop", {path}))
            self.assertEqual([], targetSources(self.database, self.root, "desktop", {"src/other.cpp"}))

    def testSelectsNativeTestsAndPlatformTargetsByRealDatabase(self):
        for target, path in (
            ("desktop", "tests/unit/example.cpp"),
            ("json", "tests/json/json.cpp"),
            ("sdl3", "tests/sdl3/SDL.cpp"),
            ("android", "android/tests/toolchain.cpp"),
            ("ui", "scripts/ui_text_profile/profile.cpp"),
            ("linux-profiles", "scripts/pursuit_profile/profile.cpp"),
        ):
            with self.subTest(target=target), patch("scripts.run_clang_tidy.gitPaths", return_value={path}):
                source = self.root / path
                source.parent.mkdir(parents=True)
                source.touch()
                self.database.write_text(
                    json.dumps([{"directory": str(self.root), "file": path, "command": "clang++ -c " + path}]),
                    encoding="utf-8",
                )
                self.assertEqual([source], targetSources(self.database, self.root, target, {path}))

    def diagnostic(self, line, check="modernize-use-nullptr"):
        return f"{self.source}:{line}:10: warning: use nullptr [{check}]\n"

    def testMovingWarningIsAllowedButAnAdditionalOccurrenceIsRejected(self):
        baseline = findings(self.diagnostic(1), self.root, {})
        current = findings(self.diagnostic(2) * 2, self.root, {})
        self.assertEqual([], newFindings(baseline, current))
        current.update(baseline)
        self.assertEqual([2], [f.line for f in newFindings(baseline, current)])
        self.assertEqual(set(), findings(self.diagnostic(1, "performance-unnecessary-value-param"), self.root, {}))

    def testBaselineUsesOriginalSourceForDiagnosticContextWithoutEditingCheckout(self):
        original = b"int *q = 0;\n"
        with patch("scripts.run_clang_tidy.gitPaths", return_value={self.path}), patch(
            "scripts.run_clang_tidy.subprocess.check_output", return_value=original
        ):
            overlay, copies = baseOverlay(self.root, "main", self.root / "scratch")
        data = json.loads(overlay.read_text(encoding="utf-8"))
        self.assertEqual(self.source.as_posix(), data["roots"][0]["name"])
        self.assertFalse(data["use-external-names"])
        old = findings(self.diagnostic(1), self.root, copies)
        new = findings(self.diagnostic(1), self.root, {})
        self.assertEqual([self.statement], [f.context for f in newFindings(old, new)])

    def testAnalyzerFailureAndSkippedTranslationUnitsAreNeverClean(self):
        for status, output in (
            (1, "compile failed"),
            (
                0,
                "Error while trying to load a compilation database:\nNo compilation database found\nRunning without flags.",
            ),
            (0, "Running without flags.\n"),
            (0, "Skipping Test.cpp. Compile command not found."),
            (0, "Error while processing source"),
            (0, "File.h:8:2: error: failed to parse [clang-diagnostic-error]"),
        ):
            result = subprocess.CompletedProcess([], status, "", output)
            with self.subTest(output=output), patch("scripts.run_clang_tidy.subprocess.run", return_value=result):
                with self.assertRaisesRegex(RuntimeError, "analysis failed"):
                    scan([self.source], self.root, self.root, self.root / "logs", "clang-tidy", 1, {})
                self.assertEqual(output, (self.root / "logs/src/core/CTest.txt").read_text(encoding="utf-8"))

    def testRealAnalyzerUsesTheOverlayAndDoesNotMaskANewWarning(self):
        executable = shutil.which("clang-tidy-22") or shutil.which("clang-tidy")
        if not executable:
            self.skipTest("clang-tidy is required for the native smoke test")
        self.source.write_text(self.statement + "\n", encoding="utf-8")
        shutil.copyfile(Path(__file__).resolve().parents[1] / ".clang-tidy", self.root / ".clang-tidy")
        with patch("scripts.run_clang_tidy.gitPaths", return_value={self.path}), patch(
            "scripts.run_clang_tidy.subprocess.check_output", return_value=b"int *p = nullptr;\n"
        ):
            overlay, copies = baseOverlay(self.root, "main", self.root / "input")
        old = scan([self.source], self.root, self.root, self.root / "base", executable, 1, copies, overlay)
        current = scan([self.source], self.root, self.root, self.root / "new", executable, 1, {})
        self.assertEqual(["modernize-use-nullptr"], [f.check for f in newFindings(old, current)])


if __name__ == "__main__":
    unittest.main()
