"""Contract tests for target coverage and the C++ diagnostic comparison."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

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
    def testIndependentEngineAndTestJobsCoverDesktopWithoutOverlap(self):
        self.assertEqual(set(TARGETS["desktop"]), set(TARGETS["engine"]) | set(TARGETS["unit"]))
        self.assertTrue(set(TARGETS["engine"]).isdisjoint(TARGETS["unit"]))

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
