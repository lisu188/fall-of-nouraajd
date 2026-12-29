"""Test clang-tidy source selection and analysis results."""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.run_clang_tidy import analyze, projectSources


class StaticAnalysisSourceSelectionTest(unittest.TestCase):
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
                json.dumps([{"directory": str(root), "file": str(source)} for source in sources]),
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


class StaticAnalysisResultTest(unittest.TestCase):
    def testSkippedOrFlaglessTranslationUnitsFailEvenWithZeroExitStatus(self):
        for output in (
            "Error while trying to load a compilation database:\nNo compilation database found\n",
            "No compilation database found\nRunning without flags.\n",
            "Skipping Test.cpp. Compile command not found.\n",
            "Error while processing Test.cpp.\n",
            "Test.cpp:1:1: error: unknown type [clang-diagnostic-error]\n",
        ):
            with self.subTest(output=output):
                self.assertEqual(1, self.analyzeFixture(0, "progress", output))
        self.assertEqual(1, self.analyzeFixture(0, "Running without flags.\n", ""))

    def testWarningsRemainAdvisoryAndToolErrorsKeepTheirStatus(self):
        self.assertEqual(0, self.analyzeFixture(0, "", "Test.cpp:1:1: warning: use nullptr [modernize-use-nullptr]\n"))
        self.assertEqual(0, self.analyzeFixture(0, "", ""))
        self.assertEqual(2, self.analyzeFixture(2, "", "Error while processing Test.cpp.\n"))

    def analyzeFixture(self, status, stdout, stderr):
        result = subprocess.CompletedProcess(["clang-tidy"], status, stdout, stderr)
        with tempfile.TemporaryDirectory() as directory, patch(
            "scripts.run_clang_tidy.subprocess.run", return_value=result
        ):
            root = Path(directory)
            code = analyze(root / "src/Test.cpp", root, root / "build", root / "reports", "clang-tidy")
            report = (root / "reports/src/Test.txt").read_text(encoding="utf-8")
            self.assertEqual(stdout + stderr or "No findings.\n", report)
            return code


if __name__ == "__main__":
    unittest.main()
