import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"


class CIWorkflowConsistencyTest(unittest.TestCase):
    def testCodeqlActionsUseOneRevisionAndDependabotUpdatesThemTogether(self):
        workflow = (WORKFLOWS / "codeql.yml").read_text(encoding="utf-8")
        revisions = re.findall(r"uses: github/codeql-action/(init|analyze)@([0-9a-f]{40})", workflow)
        self.assertEqual({"init", "analyze"}, {step for step, _ in revisions})
        self.assertEqual(1, len({revision for _, revision in revisions}))
        dependabot = (ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8")
        actions = dependabot.split('package-ecosystem: "github-actions"', 1)[1].split("  - package-ecosystem:", 1)[0]
        self.assertRegex(actions, r'groups:\s+codeql-action:\s+patterns:\s+- "github/codeql-action\*"')

    def testAndroidAndReleaseUseCompatibleIdenticalGradleVersions(self):
        source = (ROOT / "android" / "build.gradle.kts").read_text(encoding="utf-8")
        plugin = re.search(r'id\("com.android.application"\) version "([0-9.]+)"', source)
        self.assertIsNotNone(plugin)
        agp = tuple(map(int, plugin.group(1).split(".")))[:2]
        minimum_gradle = {(9, 3): (9, 5, 0), (9, 4): (9, 6, 0), (9, 5): (9, 6, 0)}
        self.assertIn(agp, minimum_gradle, "Review the official AGP/Gradle compatibility table for this upgrade")
        versions = set()
        for name in ("android.yml", "release.yml"):
            with self.subTest(workflow=name):
                workflow = (WORKFLOWS / name).read_text(encoding="utf-8")
                pins = re.findall(r'gradle-version: "([0-9.]+)"', workflow)
                self.assertEqual(1, len(pins))
                version = tuple(map(int, pins[0].split(".")))
                self.assertGreaterEqual(version, minimum_gradle[agp])
                versions.add(version)
        self.assertEqual(1, len(versions))

    def testSupersededPullRequestAnalysisIsCancelled(self):
        for name in ("static-analysis.yml", "codeql.yml"):
            with self.subTest(workflow=name):
                workflow = (WORKFLOWS / name).read_text(encoding="utf-8")
                self.assertIn("concurrency:", workflow)
                self.assertIn("github.event.pull_request.number", workflow)
                self.assertIn("cancel-in-progress: ${{ github.event_name == 'pull_request' }}", workflow)


    def testFastValidationPrecedesFullDiscovery(self):
        workflow = (WORKFLOWS / "build.yml").read_text(encoding="utf-8")
        self.assertLess(
            workflow.index("python3 test.py --suite fast"),
            workflow.index("python3 -m unittest discover -s tests -t ."),
        )


if __name__ == "__main__":
    unittest.main()
