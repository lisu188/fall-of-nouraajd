# fall-of-nouraajd c++ dark fantasy game
# Copyright (C) 2026 Andrzej Lis
# SPDX-License-Identifier: GPL-3.0-or-later
"""Pure source/catalog regressions; these do not stand in for MCP gameplay receipts."""

import ast
from collections import deque
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

from tests import gameplay_branch_catalog as catalog
from tests.gameplay_branch_types import PLAYER_CLASSES, testName


def sourceMethod(source, class_id, method_name, **namespace):
    tree = ast.parse((catalog.ROOT / source).read_text(encoding="utf-8"))
    cls = next(node for node in ast.walk(tree) if isinstance(node, ast.ClassDef) and node.name == class_id)
    method = next(node for node in cls.body if isinstance(node, ast.FunctionDef) and node.name == method_name)
    from tests.test_gameplay_route_dialogs import compileAuthoredFunction

    return compileAuthoredFunction(method, namespace, source)


class GameplayBranchCatalogTest(unittest.TestCase):
    def multilevelAllFloorsModel(self, mutation=None):
        from tests import gameplay_routes_maps as maps

        source = (catalog.ROOT / "res/maps/multilevel/script.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        owner = next(n for n in ast.walk(tree) if isinstance(n, ast.ClassDef) and n.name == "MultilevelGoal")
        method = next(n for n in owner.body if isinstance(n, ast.FunctionDef) and n.name == "onEnter")
        scope = {}
        exec(
            compile(ast.fix_missing_locations(ast.Module(body=[method], type_ignores=[])), "actual-goal-hook", "exec"),
            scope,
        )
        test = self
        flags = {}
        world = types.SimpleNamespace(setBoolProperty=lambda name, value: flags.__setitem__(name, value))

        class Driver:
            def __init__(self):
                self.test, self.turns, self.transitions = test, 0, 0
                self.player, self.game_map = {"__handle__": "beforePlayer"}, {"__handle__": "beforeMap"}
                self.position, self.receipts, self.saves, self.moves = (1, 1, 0), {}, [], []

            def startMap(self, name):
                test.assertEqual("multilevel", name)

            def object(self, name, required=True):
                return {"__handle__": name}

            def objectPosition(self, name):
                if name == "multilevelStart":
                    return 1, 1, 0
                if name in {"multilevelLowerGoal", "multilevelUpperGoal"}:
                    return 2, 0, int(name == "multilevelUpperGoal")
                if name.startswith("multilevelGoalLevel"):
                    return 2, 0, int(name.removeprefix("multilevelGoalLevel"))
                if name in {"stairsUp", "stairsDown"}:
                    return 0, 0, int(name == "stairsDown")
                return 0, 0, int(name.split("Level")[1])

            def coords(self, owner=None):
                return self.objectPosition(owner["__handle__"]) if owner else self.position

            def call(self, owner, method, *args):
                name = owner["__handle__"]
                if method in {"getName", "getTypeId"}:
                    return (
                        "different"
                        if mutation == "reloadIdentity" and self.saves
                        else ("unitPlayer" if method == "getName" else "Warrior")
                    )
                if method == "getTurn":
                    return self.turns
                if method == "getBoolProperty":
                    test.assertEqual(("waypoint",), args)
                    return True
                if method == "getNumericProperty":
                    point = self.objectPosition(name)
                    target = (point[0], point[1], point[2] + (1 if name.startswith("stairsUp") else -1))
                    return target["XYZ".index(args[0].removeprefix("target"))]
                raise AssertionError(("Unexpected modeled native getter", method))

            def number(self, name):
                test.assertEqual("levelTransitionCount", name)
                return self.transitions

            def flag(self, name):
                return flags.get(name, False)

            def _hasNavigationEdge(self, origin, destination):
                return mutation != "missingEdge" and abs(origin[2] - destination[2]) == 1

            def navigateTo(self, name, *, after_tick=None):
                origin = self.position
                destination = self.objectPosition(name)
                if name.startswith("stairs"):
                    test.assertEqual(destination[2], origin[2])
                    destination = (
                        destination[0],
                        destination[1],
                        destination[2] + (1 if name.startswith("stairsUp") else -1),
                    )
                    self.transitions += 2 if mutation == "extraTransition" else 1
                    flags["used_stairs_up" if name.startswith("stairsUp") else "used_stairs_down"] = True
                self.position = destination
                self.turns += 33 if mutation == "budget" else 1
                if mutation == "wrongLanding" and name.startswith("stairs"):
                    self.position = (7, 7, destination[2])
                if name.startswith("multilevel") and name != "multilevelStart":
                    goal = types.SimpleNamespace(
                        getCoords=lambda: types.SimpleNamespace(z=self.position[2]), getMap=lambda: world
                    )
                    event = types.SimpleNamespace(getCause=lambda: types.SimpleNamespace(isPlayer=lambda: True))
                    scope["onEnter"](goal, event)
                    if mutation == "missedGoal":
                        flags.pop(f"visited_level_{self.position[2]}_goal", None)
                if name == "multilevelStart":
                    flags["visited_multilevel_start"] = True
                self.moves.append((name, origin, self.position))
                if after_tick:
                    after_tick()

            def revisit(self, name):
                self.navigateTo(name)

            def check(self, branch, condition, **evidence):
                test.assertTrue(condition, (branch, evidence))
                test.assertNotIn(branch, self.receipts)
                self.receipts[branch] = evidence

            def saveAndReload(self, label):
                self.saves.append((label, self.position, self.transitions, self.turns))
                self.player, self.game_map = {"__handle__": "afterPlayer"}, {"__handle__": "afterMap"}
                if mutation == "reloadFlags":
                    flags.pop("visited_level_7_goal", None)

        driver = Driver()
        self._lastMultilevelDriver = driver
        getattr(maps, "multilevelAllFloors", maps.multilevel)(driver)
        return driver, flags

    def testMultilevelAllFloorsNaturallyCreditsEveryDeclaredGoalStairAndSummitCheckpoint(self):
        driver, flags = self.multilevelAllFloorsModel()
        expected = {f"multilevel.all.goal.{level}" for level in range(15)}
        expected |= {f"multilevel.all.stairs.up.{level}" for level in range(1, 15)}
        expected |= {f"multilevel.all.stairs.down.{level}" for level in range(14, 0, -1)}
        expected |= {"multilevel.all.summit.reloaded", "multilevel.all.return"}
        self.assertEqual(45, len(expected))
        self.assertEqual(expected, set(driver.receipts))
        self.assertEqual(28, driver.transitions)
        self.assertEqual(0, driver.position[2])
        self.assertEqual(1, len(driver.saves))
        self.assertEqual((14, 14), (driver.saves[0][1][2], driver.saves[0][2]))
        self.assertTrue(all(flags[f"visited_level_{level}_goal"] for level in range(15)))

    def testMultilevelAllFloorsRejectsFalseLandingsMissingEdgesGoalsBudgetsAndReloadState(self):
        for mutation in (
            "missingEdge",
            "wrongLanding",
            "missedGoal",
            "extraTransition",
            "budget",
            "reloadFlags",
            "reloadIdentity",
        ):
            with self.subTest(mutation=mutation), self.assertRaises(AssertionError):
                self.multilevelAllFloorsModel(mutation)
            self.assertNotIn("multilevel.all.return", self._lastMultilevelDriver.receipts)

    def testMultilevelAllFloorsCatalogPreservesTheOldCaseAndMapsOnlyRealCallbackOutcomes(self):
        from tests import gameplay_routes_maps as maps

        old = next(case for case in maps.CASES if case.id == "multilevel-return")
        new = next((case for case in maps.CASES if case.id == "multilevel-all-floors"), None)
        self.assertIsNotNone(new, "The added floors require their own natural route obligations")
        self.assertEqual(6, len(old.branches))
        self.assertEqual(45, len(new.branches))
        self.assertEqual(45, len(set(new.branches)))
        self.assertEqual(old.classes, new.classes)
        self.assertEqual(old.duration_seconds, new.duration_seconds)
        self.assertEqual(old.sources, new.sources)
        self.assertEqual(old.maps, new.maps)
        self.assertEqual(PLAYER_CLASSES, new.classes)
        self.assertEqual(200.0, new.duration_seconds)
        self.assertFalse(new.isolated_gui)
        self.assertIsNone(new.initial_reputation)
        prefix = "res/maps/multilevel/script.py:"
        goals = {branch for branch in new.branches if ".goal." in branch}
        stairs = {branch for branch in new.branches if ".stairs." in branch}
        self.assertEqual(15, len(goals))
        self.assertEqual(28, len(stairs))
        self.assertTrue(goals <= set(maps.SOURCE_BRANCHES[prefix + "MultilevelGoal.onEnter"]))
        self.assertTrue(stairs <= set(maps.SOURCE_BRANCHES[prefix + "LevelStairs.onEnter"]))

    def testCityInventoryUiMappingsRequireDeclaredIsolatedCasesWithoutClaimingSourceParity(self):
        from tests.gameplay_routes_baldurs_gate import CASES, SOURCE_BRANCHES

        ui_branches = {branch for case in CASES if case.isolated_gui for branch in case.branches}
        for callback in ("showInventory", "pickPocket", "sell", "buyBack", "inspectCompanion", "takeCompanionItem"):
            identity = "res/maps/baldursGate/script.py:BaldursGateDialog." + callback
            self.assertIn(identity, catalog.sourceCallbacks())
            self.assertTrue(set(SOURCE_BRANCHES[identity]) <= ui_branches)
            self.assertNotIn(identity, catalog.defensiveContracts())
        self.assertTrue(all(not branch.startswith("baldursGate.source.") for branch in ui_branches))

    def testDeferredEncounterCallbacksKeepTheirOriginalOutcomeObligations(self):
        mapping = catalog.sourceBranches()
        callbacks = catalog.sourceCallbacks()
        for map_name, class_name in (
            ("kadath", "DreamGate"),
            ("kadath", "OnyxThrone"),
            ("ninemarches", "DigSite"),
            ("sunderedmarch", "DigSite"),
            ("vhulmarn", "TideBell"),
            ("vhulmarn", "AltarThreshold"),
        ):
            identity = f"res/maps/{map_name}/script.py:{class_name}"
            with self.subTest(callback=identity):
                self.assertIn(identity + ".onTurn", callbacks)
                self.assertTrue(mapping[identity + ".onEnter"])
                self.assertEqual(mapping[identity + ".onEnter"], mapping[identity + ".onTurn"])

    def testBranchReceiptResourcesAreCopiedByteForByte(self):
        rules = set((catalog.ROOT / "CMakeLists.txt").read_text(encoding="utf-8").splitlines())
        resources = {name for case in catalog.getCases() for name in case.sources if name.startswith("res/")}
        required = {f"configure_file({name} {name.removeprefix('res/')} COPYONLY)" for name in resources}
        self.assertFalse(required - rules, sorted(required - rules))

    def testEveryAuthoredMapAndApplicableClassHasNamedRoutes(self):
        cases = catalog.getCases()
        self.assertEqual(len(cases), len({case.id for case in cases}))
        for case in cases:
            with self.subTest(case=case.id):
                self.assertTrue(callable(case.run))
                self.assertTrue(case.maps)
                self.assertTrue(case.classes)
                self.assertTrue(set(case.classes) <= set(PLAYER_CLASSES))
                self.assertEqual(len(case.classes), len(set(case.classes)))
                self.assertTrue(case.branches)
                self.assertEqual(len(case.branches), len(set(case.branches)))
                self.assertGreater(case.duration_seconds, 0)
                self.assertTrue(case.sources)
                for source in case.sources:
                    self.assertFalse(Path(source).is_absolute())
                    resolved = (catalog.ROOT / source).resolve()
                    self.assertTrue(resolved.is_relative_to(catalog.ROOT))
                    self.assertTrue(resolved.is_file(), source)
        self.assertEqual(set(catalog.AUTHORED_MAPS), {name for case in cases for name in case.maps})
        for map_name in catalog.AUTHORED_MAPS:
            self.assertEqual(
                set(PLAYER_CLASSES),
                {class_id for case in cases if map_name in case.maps for class_id in case.classes},
                map_name,
            )

    def testSelectorsReturnExactlyTheCanonicalCaseClassProduct(self):
        cases = catalog.getCases()
        expected = tuple(testName(case, class_id) for case in cases for class_id in case.classes)
        self.assertEqual(expected, catalog.selectedTestNames())
        self.assertEqual(len(expected), len(set(expected)))
        for class_id in PLAYER_CLASSES:
            self.assertEqual(
                tuple(testName(case, class_id) for case in cases if class_id in case.classes),
                catalog.selectedTestNames(class_id=class_id),
            )
        for group in {case.group for case in cases}:
            self.assertEqual(
                tuple(testName(case, class_id) for case in cases if case.group == group for class_id in case.classes),
                catalog.selectedTestNames(group=group),
            )
        for args in ({"class_id": "unknown"}, {"group": "unknown"}):
            with self.assertRaises(ValueError):
                catalog.selectedTestNames(**args)

    def testAuthoredCallbacksAndCampaignEdgesHaveExplicitMappings(self):
        report = catalog.auditCatalog()
        self.assertEqual((), report["issues"])
        self.assertIn("structural-only", report["proof"])
        self.assertEqual(catalog.campaignEdges(), frozenset(catalog.CAMPAIGN_EDGE_BRANCHES))

    def testSharedCallbacksAreDiscoveredThroughAuthoredActorReferencesAndBases(self):
        callbacks = catalog.sourceCallbacks()
        for identity in (
            "res/plugins/object.py:WayPoint.onEnter",
            "res/plugins/object.py:WayPoint.onCreate",
            "res/plugins/object.py:WayPoint.onTurn",
            "res/plugins/object.py:WayPoint.onDestroy",
            "res/plugins/object.py:Cave.onEnter",
            "res/plugins/object.py:Cave.onTurn",
            "res/plugins/object.py:Chest.onEnter",
            "res/plugins/object.py:SignPost.onEnter",
            "res/plugins/object.py:TownPortalScroll.onUse",
            "res/plugins/crafting.py:CraftingStation.onEnter",
            "res/plugins/octobogz_hunt.py:OctobogzLair.onEnter",
            "res/plugins/castle_campaign.py:CastleMissionStart.onCreate",
            "res/plugins/castle_campaign.py:CastlePortal.onTurn",
        ):
            with self.subTest(identity=identity):
                self.assertIn(identity, callbacks)
        uses = catalog.sharedActorCallbacks()
        portals = uses["res/plugins/object.py:WayPoint.onEnter"]
        self.assertEqual(10, len(portals))
        self.assertEqual({"ninemarches", "sunderedmarch", "test"}, {use["map"] for use in portals})
        self.assertIn(
            {"map": "test", "actor": "groundHole", "type": "GroundHole", "class": "GroundHole", "coords": (12, 7, 0)},
            portals,
        )
        self.assertNotIn("res/plugins/object.py:AdventureObelisk.onEnter", callbacks)
        self.assertNotIn("res/plugins/object.py:TreeOfKnowledge.onEnter", callbacks)

    def testSharedActorAuditResolvesAliasChainsAndPersistentPluginPrecedence(self):
        with tempfile.TemporaryDirectory(prefix="gameplay-shared-source-") as temporary:
            root = Path(temporary)
            for directory in ("res/config", "res/plugins", "res/maps/example"):
                (root / directory).mkdir(parents=True)
            (root / "res/plugins/shared.py").write_text(
                "class SharedBase(CBuilding):\n"
                "    def onEnter(self, event):\n        self.entered()\n"
                "    def onTurn(self, event):\n        self.turned()\n"
                "class Connector(SharedBase):\n"
                "    def onTurn(self, event):\n        self.updated()\n"
                "class Unused(CBuilding):\n"
                "    def onCreate(self, event):\n        self.unused()\n",
                encoding="utf-8",
            )
            (root / "res/maps/example/script.py").write_text(
                "class Connector(CBuilding):\n    def onEnter(self, event):\n        self.wrong()\n",
                encoding="utf-8",
            )
            (root / "res/config/buildings.json").write_text(
                json.dumps({"configuredConnector": {"class": "Connector"}}), encoding="utf-8"
            )
            (root / "res/maps/example/config.json").write_text(
                json.dumps({"localAlias": {"ref": "configuredConnector"}, "deepAlias": {"ref": "localAlias"}}),
                encoding="utf-8",
            )
            actor = {"name": "actualConnector", "type": "deepAlias", "x": 64, "y": 96, "width": 32, "height": 32}
            (root / "res/maps/example/map.json").write_text(
                json.dumps({"layers": [{"type": "objectgroup", "properties": {"level": "-1"}, "objects": [actor]}]}),
                encoding="utf-8",
            )
            uses = catalog.sharedActorCallbacks(root)
            self.assertEqual(
                {"res/plugins/shared.py:SharedBase.onEnter", "res/plugins/shared.py:Connector.onTurn"}, set(uses)
            )
            self.assertEqual(
                (
                    {
                        "map": "example",
                        "actor": "actualConnector",
                        "type": "deepAlias",
                        "class": "Connector",
                        "coords": (2, 3, -1),
                    },
                ),
                uses["res/plugins/shared.py:SharedBase.onEnter"],
            )
            self.assertNotIn("res/plugins/shared.py:SharedBase.onTurn", uses)
            self.assertNotIn("res/plugins/shared.py:Unused.onCreate", uses)

    def testNewCallbackOnUsedSharedClassRequiresItsOwnMapping(self):
        source = catalog.ROOT / "res/plugins/object.py"
        original_read = Path.read_text

        def changed_read(path, *args, **kwargs):
            text = original_read(path, *args, **kwargs)
            if path == source:
                text = text.replace(
                    "class Teleporter(WayPoint):",
                    "class Teleporter(WayPoint):\n        def onTurn(self, event):\n            self.changed()\n",
                    1,
                )
            return text

        with patch.object(Path, "read_text", changed_read):
            callbacks = catalog.sourceCallbacks()
        identity = "res/plugins/object.py:Teleporter.onTurn"
        self.assertIn(identity, callbacks)
        issues = catalog.auditMappings(callbacks, catalog.sourceBranches(), catalog.defensiveContracts(), set())
        self.assertIn("Unmapped authored callback: " + identity, issues)

    def testNestedAuthoredStockAndInstalledHuntTriggersAreAudited(self):
        uses = catalog.sharedActorCallbacks()
        life = uses["res/plugins/potion.py:LifePotion.onUse"]
        mana = uses["res/plugins/potion.py:ManaPotion.onUse"]
        self.assertEqual(
            {"nouraajd", "ninemarches", "vhulmarn", "kadath", "sunderedmarch", "test", "candlekeep"},
            {use["map"] for use in life},
        )
        self.assertEqual(
            {"nouraajd", "ninemarches", "vhulmarn", "kadath", "sunderedmarch"}, {use["map"] for use in mana}
        )
        self.assertTrue(all("/market/" in use["property"] for use in (*life, *mana) if use["map"] != "candlekeep"))
        clinic_uses = [use for use in life if use["map"] == "candlekeep"]
        self.assertEqual({"clinicPriest"}, {use["actor"] for use in clinic_uses})
        self.assertEqual({"/properties/items/0", "/properties/items/1"}, {use["property"] for use in clinic_uses})
        hunt = uses["res/plugins/octobogz_hunt.py:OctobogzHuntDefeatTrigger.trigger"]
        self.assertEqual(1, len(hunt))
        self.assertEqual(("nouraajd", "cave2"), (hunt[0]["map"], hunt[0]["actor"]))
        self.assertIn("registerDefeat/createObject(OctobogzHuntDefeatTrigger)", hunt[0]["property"])
        self.assertIn("res/plugins/octobogz_hunt.py:OctobogzHuntDefeatTrigger.trigger", catalog.sourceCallbacks())

    def testUnknownAuthoredNestedStockReferenceFailsInsteadOfDisappearing(self):
        source = catalog.ROOT / "res/maps/test/config.json"
        original_read = Path.read_text

        def changed_read(path, *args, **kwargs):
            text = original_read(path, *args, **kwargs)
            return text.replace('"LesserLifePotion"', '"missingAuthoredPotion"') if path == source else text

        with patch.object(Path, "read_text", changed_read):
            with self.assertRaisesRegex(ValueError, "Missing resource reference: missingAuthoredPotion"):
                catalog.sharedActorCallbacks()

    def testSharedServiceRequirementsKeepEveryApplicableRecipeOutcomeMandatory(self):
        requirements = catalog.sharedServiceObligations()
        entries = catalog.branchCatalog()
        recipes = json.loads((catalog.ROOT / "res/config/crafting.json").read_text(encoding="utf-8"))
        expected = set()
        for map_name, station_ids in (("nouraajd", {"alchemyTable", "scribeDesk"}), ("ninemarches", {"scribeDesk"})):
            for recipe_id, recipe in recipes.items():
                if recipe["station"] not in station_ids:
                    continue
                outcomes = {"missingIngredients", "insufficientGold", "success"}
                if recipe.get("unlockFlag"):
                    outcomes.add("locked")
                if recipe.get("successChance", 100) < 100:
                    outcomes.add("failure")
                expected.update(map_name + ".crafting." + recipe_id + "." + outcome for outcome in outcomes)
        actual = {branch for branch, evidence in requirements.items() if evidence.get("recipe")}
        self.assertEqual(expected, actual)
        self.assertEqual(45, len(actual))
        for branch in requirements:
            with self.subTest(branch=branch):
                self.assertEqual(set(PLAYER_CLASSES), set(entries[branch]["classes"]))
                self.assertNotIn(branch, catalog.defensiveContracts())
                self.assertTrue(entries[branch]["callbacks"])
        pending = catalog.pendingGameplayObligations()
        raw = tuple(case for module in catalog.routeModules() for case in module.CASES)
        for branch in set(pending) & set(requirements):
            actual_classes = {class_id for case in raw if branch in case.branches for class_id in case.classes}
            self.assertNotEqual(set(PLAYER_CLASSES), actual_classes)
            self.assertEqual(PLAYER_CLASSES, pending[branch]["classes"])
        self.assertNotIn("ninemarches.crafting.brew_full_life_potion.success", requirements)
        self.assertNotIn("nouraajd.crafting.brew_life_potion.locked", requirements)
        self.assertNotIn("nouraajd.crafting.brew_life_potion.failure", requirements)

    def testSharedCraftingCodeAndRecipeDataBothInvalidateReviewedDigest(self):
        original_read = Path.read_text
        before = catalog.sourceReviewDigest()
        for relative, old, new in (
            ("res/plugins/crafting.py", "if gold_cost <= 0:", "if gold_cost <= 1:"),
            ("res/config/crafting.json", '"gold": 20', '"gold": 21'),
            ("res/plugins/potion.py", "power * 20", "power * 21"),
        ):
            with self.subTest(source=relative):
                source = catalog.ROOT / relative

                def changed_read(path, *args, **kwargs):
                    text = original_read(path, *args, **kwargs)
                    if path == source:
                        self.assertIn(old, text)
                        text = text.replace(old, new, 1)
                    return text

                with patch.object(Path, "read_text", changed_read):
                    self.assertNotEqual(before, catalog.sourceReviewDigest())

    def testSaveAdmissionMetadataChangesDigestWithoutInventingCallbackBranches(self):
        with tempfile.TemporaryDirectory(prefix="gameplay-digest-metadata-") as directory:
            root = Path(directory)
            sources = {
                "res/maps/example/script.py": "class Actor:\n    def onEnter(self, cause):\n        return None\n",
                "res/narrative.py": "pass\n",
                "res/plugins/castle_campaign.py": "pass\n",
                "res/plugins/object.py": "pass\n",
                "res/plugins/octobogz_hunt.py": "pass\n",
                "res/config/crafting.json": "{}",
            }
            for relative, source in sources.items():
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(source, encoding="utf-8")
            map_path = root / "res/maps/example/map.json"
            document = {"properties": {}, "propertytypes": {}, "layers": []}
            map_path.write_text(json.dumps(document), encoding="utf-8")
            before_callbacks = catalog.classDefinitions(root)[1]
            mapping = {"res/maps/example/script.py:Actor.onEnter": ("example.entry",)}
            self.assertEqual((), catalog.auditMappings(before_callbacks, mapping, (), {"example.entry"}))
            with patch.object(catalog, "sharedActorCallbacks", return_value={}):
                before = catalog.sourceReviewDigest(root)
                document["properties"]["guardNativeEncounterSaves"] = True
                document["propertytypes"]["guardNativeEncounterSaves"] = "bool"
                map_path.write_text(json.dumps(document), encoding="utf-8")
                after = catalog.sourceReviewDigest(root)
                self.assertNotEqual(before, after, "Authored admission metadata must remain inside the digest")
                after_callbacks = catalog.classDefinitions(root)[1]
                self.assertEqual(before_callbacks, after_callbacks)
                self.assertEqual((), catalog.auditMappings(after_callbacks, mapping, (), {"example.entry"}))
                source = root / "res/maps/example/script.py"
                source.write_text(
                    "class Actor:\n    def onEnter(self, cause):\n        if cause:\n            return None\n",
                    encoding="utf-8",
                )
                self.assertNotEqual(
                    after, catalog.sourceReviewDigest(root), "A new internal branch still requires review"
                )

    def testReviewedSourceDigestRequiresReviewForNewInternalBranches(self):
        self.assertEqual(
            catalog.REVIEWED_GAMEPLAY_DIGEST,
            catalog.sourceReviewDigest(),
            "Authored content changed: review branch obligations before updating the source digest",
        )

    def testSharedObjectCallbackMutationInvalidatesReviewedDigest(self):
        source = catalog.ROOT / "res/plugins/object.py"
        original_read = Path.read_text

        def changed_read(path, *args, **kwargs):
            text = original_read(path, *args, **kwargs)
            if path == source:
                guard = "if cause in active_waypoint_causes:"
                self.assertIn(guard, text)
                return text.replace(guard, "if False and cause in active_waypoint_causes:", 1)
            return text

        before = catalog.sourceReviewDigest()
        with patch.object(Path, "read_text", changed_read):
            after = catalog.sourceReviewDigest()
        self.assertNotEqual(before, after, "The shared authored object callbacks must remain inside the source audit")

    def testAstNormalizationIgnoresOnlyEmptyVersionSpecificTypeParameters(self):
        source = (
            "class Quest:\n    def completed(self):\n        return True\n    async def advance(self):\n        pass\n"
        )
        legacy, modern = ast.parse(source), ast.parse(source)
        definition_types = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
        for node in ast.walk(legacy):
            if isinstance(node, definition_types):
                node._fields = tuple(name for name in node._fields if name != "type_params")
                if hasattr(node, "type_params"):
                    del node.type_params
        for node in ast.walk(modern):
            if isinstance(node, definition_types):
                if "type_params" not in node._fields:
                    node._fields = (*node._fields, "type_params")
                node.type_params = []
        # Python 3.13 and later omit empty lists by default, hiding the type_params difference.
        dump_options = {"show_empty": True} if sys.version_info >= (3, 13) else {}
        legacy_dump = ast.dump(legacy, **dump_options)
        self.assertNotEqual(
            legacy_dump, ast.dump(modern, **dump_options), "The fixture must reproduce the version mismatch"
        )
        self.assertEqual(legacy_dump, catalog.stableAstDump(legacy))
        self.assertEqual(catalog.stableAstDump(legacy), catalog.stableAstDump(modern))
        modern.body[0].type_params = [ast.Name(id="QuestState", ctx=ast.Load())]
        self.assertNotEqual(catalog.stableAstDump(legacy), catalog.stableAstDump(modern))
        self.assertIn("type_params", catalog.stableAstDump(modern))

    def testReviewedDigestIsPortableWithPython312DefinitionFields(self):
        original_parse = ast.parse

        def parseWithTypeParameters(*args, **kwargs):
            tree = original_parse(*args, **kwargs)
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    if "type_params" not in node._fields:
                        node._fields = (*node._fields, "type_params")
                    node.type_params = []
            return tree

        with patch.object(catalog.ast, "parse", parseWithTypeParameters):
            self.assertEqual(catalog.REVIEWED_GAMEPLAY_DIGEST, catalog.sourceReviewDigest())

    def testAstNormalizationRetainsNewInternalBranches(self):
        original = "def completed(self):\n    return self.cleared\n"
        formatted = "def completed( self ):\n    # formatting is not gameplay\n    return (self.cleared)\n"
        changed = "def completed(self):\n    if self.failed:\n        return False\n    return self.cleared\n"
        normalized = catalog.stableAstDump(ast.parse(original))
        self.assertEqual(normalized, catalog.stableAstDump(ast.parse(formatted)))
        self.assertNotEqual(normalized, catalog.stableAstDump(ast.parse(changed)))

    def testEveryDefensiveContractNamesAnExistingAutomatedRegression(self):
        evidence = catalog.contractEvidence()
        self.assertEqual(set(catalog.defensiveContracts()), set(evidence))
        parsed = {}
        for contract, (proof, test_id) in evidence.items():
            with self.subTest(contract=contract):
                self.assertIn(proof, {"native-direct", "source-double", "structural"})
                source, test_name = test_id.split(":", 1)
                if source not in parsed:
                    tree = ast.parse((catalog.ROOT / source).read_text(encoding="utf-8"))
                    parsed[source] = {
                        node.name + "." + method.name
                        for node in ast.walk(tree)
                        if isinstance(node, ast.ClassDef)
                        for method in node.body
                        if isinstance(method, ast.FunctionDef)
                    }
                self.assertIn(test_name, parsed[source])

    def testMissingAndDanglingWitnessesFailTheStructuralAudit(self):
        self.assertEqual(
            ("Unmapped authored callback: script:NewDialog.choose",),
            catalog.auditMappings({"script:NewDialog.choose"}, {}, {}, set()),
        )
        issues = catalog.auditMappings({"script:Dialog.choose"}, {"script:Dialog.choose": ("missing",)}, {}, {"known"})
        self.assertEqual(("Unknown branch witness: script:Dialog.choose -> missing",), issues)
        self.assertEqual(
            (), catalog.auditMappings({"script:Dialog.guard"}, {}, {"script:Dialog.guard": "contract"}, set())
        )
        self.assertTrue(catalog.auditMappings((), {"script:Dialog.choose": ()}, {}, set()))

    def testResolvedDialogReferencesRetainActionsConditionsAndPostActionEdges(self):
        resources = {
            "baseOption": {
                "class": "CDialogOption",
                "properties": {
                    "number": 0,
                    "action": "accept",
                    "condition": "can_accept",
                    "nextStateId": "JOINED",
                    "afterCondition": "has_left",
                    "afterStateId": "GONE",
                },
            },
            "dialog": {
                "class": "CompanionDialog",
                "properties": {
                    "states": [
                        {
                            "class": "CDialogState",
                            "properties": {"stateId": "ENTRY", "options": [{"ref": "baseOption"}]},
                        },
                        {"class": "CDialogState", "properties": {"stateId": "JOINED", "options": []}},
                        {"class": "CDialogState", "properties": {"stateId": "GONE", "options": []}},
                    ]
                },
            },
        }
        self.assertEqual(
            ("CompanionDialog", frozenset({"accept", "can_accept", "has_left"})),
            catalog.dialogCallbacks(resources["dialog"], resources),
        )
        resources["baseOption"]["properties"]["afterStateId"] = "MISSING"
        with self.assertRaisesRegex(ValueError, "Missing dialog state"):
            catalog.dialogCallbacks(resources["dialog"], resources)

    def testDialogAuditsRejectCyclesMissingReferencesAndAmbiguousOptions(self):
        for value, resources in (({"ref": "absent"}, {}), ({"ref": "loop"}, {"loop": {"ref": "loop"}})):
            with self.assertRaises(ValueError):
                catalog.resolveResource(value, resources)
        dialog = {
            "class": "CDialog",
            "properties": {
                "states": [
                    {
                        "class": "CDialogState",
                        "properties": {
                            "stateId": "ENTRY",
                            "options": [
                                {"class": "CDialogOption", "properties": {"number": 0, "nextStateId": "EXIT"}},
                                {"class": "CDialogOption", "properties": {"number": 0, "nextStateId": "EXIT"}},
                            ],
                        },
                    },
                ]
            },
        }
        with self.assertRaisesRegex(ValueError, "Duplicate dialog option"):
            catalog.dialogCallbacks(dialog, {})

    def testDynamicTownRestOptionsAreIncludedInTheCallbackInventory(self):
        source = "res/plugins/castle_campaign.py"
        tree = ast.parse((catalog.ROOT / source).read_text(encoding="utf-8"))
        expected = {source + ":CastleTownRestDialog." + method for method in ("configureTown", "canRest", "rest")}
        self.assertEqual(expected, set(catalog.dynamicDialogCallbacks(tree, source)))
        self.assertTrue(expected <= catalog.sourceCallbacks())
        for identity in expected:
            self.assertIn("castle.town.insufficientGold", catalog.sourceBranches()[identity])
        self.assertNotIn("castle.town.insufficientGold", catalog.defensiveContracts())
        self.assertNotIn("castle.town.insufficientGold", catalog.contractEvidence())

    def testDynamicDialogAuditRejectsMissingAndUnresolvedAuthoredCallbacks(self):
        source = """
class TownDialog:
    def configure(self):
        for number, (label, action, condition) in enumerate((("Rest", "rest", "canRest"), ("Leave", "", ""))):
            option.setStringProperty("action", action)
            option.setStringProperty("condition", condition)
        self.setStates({state})
    def rest(self):
        pass
    def canRest(self):
        pass
"""
        expected = {"script:TownDialog." + method for method in ("configure", "canRest", "rest")}
        self.assertEqual(expected, set(catalog.dynamicDialogCallbacks(ast.parse(source), "script")))
        with self.assertRaisesRegex(ValueError, "Missing exact dynamic dialog callback.*newRest"):
            catalog.dynamicDialogCallbacks(ast.parse(source.replace('"rest"', '"newRest"')), "script")
        with self.assertRaisesRegex(ValueError, "Unresolved dynamic dialog callback"):
            catalog.dynamicDialogCallbacks(
                ast.parse(source.replace('"action", action', '"action", unresolved')), "script"
            )
        with self.assertRaisesRegex(ValueError, "Unresolved dynamic dialog callback"):
            catalog.dynamicDialogCallbacks(
                ast.parse(source.replace('("Leave", "", "")', '("Leave", computedAction, "")')), "script"
            )

    def testEveryDeclaredBranchHasReviewedPrerequisitesOutcomesAndSources(self):
        entries = catalog.branchCatalog()
        self.assertEqual({branch for case in catalog.getCases() for branch in case.branches}, set(entries))
        for branch, entry in entries.items():
            with self.subTest(branch=branch):
                self.assertTrue(entry["prerequisites"])
                self.assertTrue(entry["outcomes"])
                self.assertTrue(entry["sources"])
                self.assertTrue(entry["cases"])
                expected_classes = (
                    {branch.rsplit(".", 1)[-1]}
                    if branch.startswith("nouraajd.deed.") and (branch.rsplit(".", 1)[-1] in PLAYER_CLASSES)
                    else None
                )
                if expected_classes:
                    self.assertEqual(expected_classes, set(entry["classes"]))

    def testPendingCastleDefendersRemainRequiredAndSeparateFromContracts(self):
        pending = catalog.pendingGameplayObligations()
        self.assertTrue(pending)
        declared = {branch for case in catalog.getCases() for branch in case.branches}
        from tests.gameplay_routes_baldurs_gate import PENDING_GAMEPLAY_OBLIGATIONS as CITY_SOURCE_PENDING
        from tests.gameplay_routes_candlekeep import PENDING_GAMEPLAY_OBLIGATIONS

        selected_gui_pending = set(PENDING_GAMEPLAY_OBLIGATIONS)
        city_source_pending = set(CITY_SOURCE_PENDING)
        self.assertTrue((set(pending) - selected_gui_pending - city_source_pending) <= declared)
        self.assertFalse(selected_gui_pending & declared)
        self.assertFalse(city_source_pending & declared)
        self.assertFalse(set(pending) & set(catalog.defensiveContracts()))
        for branch, evidence in pending.items():
            if not branch.startswith("castle."):
                continue
            self.assertIn(".defender.", branch)
            self.assertGreater(evidence["componentCells"], 0)
            self.assertEqual(3, len(evidence["coords"]))
            self.assertIn("disconnected", evidence["reason"])

    def testEveryNonexcludedCityLedgerIdRemainsRequiredWithoutReceivingBranchOrContractCredit(self):
        ledger_path = "tests/fixtures/baldurs_gate_city_ledger.json"
        ledger = json.loads((catalog.ROOT / ledger_path).read_text(encoding="utf-8"))
        expected = {
            "baldursGate.source." + entry["id"]: (entry["id"], entry["implementation"]["status"], ledger_path)
            for entry in ledger["entries"]
            if entry["implementation"]["status"] != "excluded"
        }
        self.assertTrue(expected)
        followup_ids = {"TENYA2.DLG:state" + str(index) for index in range(12)}
        followup_ids.update("TENYA2.DLG:edge" + str(index) for index in range(23))
        followup_ids.update(
            (
                "BDMAREK.SPL:header",
                "BDMAREK.SPL:ability0",
                "BDMAREK.SPL:effect0",
                "BDMAREK.SPL:effect1",
                "GTIMES.IDS:ONE_DAY",
                "GTIMES.IDS:TEN_DAYS",
            )
        )
        self.assertEqual(41, len(followup_ids))
        self.assertTrue({"baldursGate.source." + key for key in followup_ids} <= set(expected))
        pending = {
            branch: evidence
            for branch, evidence in catalog.pendingGameplayObligations().items()
            if branch.startswith("baldursGate.source.")
        }
        self.assertEqual(
            expected,
            {
                branch: (entry["sourceId"], entry["implementationStatus"], entry["ledger"])
                for branch, entry in pending.items()
            },
        )
        self.assertTrue(all(entry["reason"] for entry in pending.values()))
        declared = {branch for case in catalog.getCases() for branch in case.branches}
        self.assertFalse(set(expected) & declared)
        self.assertFalse(set(expected) & set(catalog.branchCatalog()))
        self.assertFalse(set(expected) & set(catalog.defensiveContracts()))
        self.assertFalse(set(expected) & set(catalog.contractEvidence()))

    def testPrematureThroneRemainsMandatoryForEveryWardenRouteAndClass(self):
        branch = "usurpergate.throne.premature"
        pending = catalog.pendingGameplayObligations()
        self.assertEqual(14, len([name for name in pending if name.startswith("castle.") or name == branch]))
        self.assertIn(branch, pending)
        self.assertNotIn(branch, catalog.defensiveContracts())
        self.assertNotIn(branch, catalog.contractEvidence())
        entry = catalog.branchCatalog()[branch]
        self.assertEqual(
            {"wardens-mercy", "wardens-wrath", "wardens-standalone-spared", "wardens-standalone-executed"},
            set(entry["cases"]),
        )
        self.assertEqual(set(PLAYER_CLASSES), set(entry["classes"]))
        self.assertIn("res/maps/usurpergate/script.py:ObsidianThrone.onEnter", entry["callbacks"])
        self.assertEqual((12, 3, 0), pending[branch]["coords"])
        self.assertIn("unordered", pending[branch]["reason"])
        self.assertIn("unresolved", entry["outcomes"])

    def testTestMapMarketRequiresSeparatePurchaseAndInsufficientFundsWitnesses(self):
        entries = catalog.branchCatalog()
        identity = "res/plugins/object.py:Market.onEnter"
        branches = {"test.market.insufficientGold", "test.market.purchased"}
        self.assertNotIn("test.market", entries, "One outcome must not substitute for the other market branch")
        self.assertIn(identity, catalog.sourceCallbacks())
        self.assertTrue(branches <= set(catalog.sourceBranches()[identity]))
        for branch in branches:
            entry = entries[branch]
            self.assertEqual(set(PLAYER_CLASSES), set(entry["classes"]))
            self.assertIn(identity, entry["callbacks"])
            self.assertIn("src/object/CMarket.cpp", entry["sources"])
        self.assertIn("before", entries["test.market.insufficientGold"]["prerequisites"])
        self.assertIn("enough earned gold", entries["test.market.purchased"]["prerequisites"])

    def testOnlyTheFirstCandlekeepArmorScrollHasAnAuthoredSource(self):
        path = catalog.ROOT / "res/maps/candlekeep/config.json"
        config = json.loads(path.read_text(encoding="utf-8"))
        sources = [
            name
            for name, entry in config.items()
            for item in entry.get("properties", {}).get("contents", "").split(",")
            if item == "candlekeepArmorScroll"
        ]
        self.assertEqual(["innOffice"], sources)
        callback = "res/maps/candlekeep/script.py:CandlekeepSpellScroll.onUse"
        self.assertIn("candlekeep.scroll.armorConsumed", catalog.sourceBranches()[callback])
        duplicate = "candlekeep.scroll.armorAlreadyActive"
        self.assertNotIn(duplicate, catalog.branchCatalog())
        self.assertIn(duplicate, catalog.defensiveContracts())
        self.assertEqual("source-double", catalog.contractEvidence()[duplicate][0])

    def testLegacyTransitionHasNoAuthoredActor(self):
        directory = catalog.ROOT / "res/maps/nouraajd"
        resources = {}
        for path in (catalog.ROOT / "res/config").glob("*.json"):
            resources.update(json.loads(path.read_text(encoding="utf-8")))
        for path in directory.glob("*.json"):
            if path.name != "map.json":
                resources.update(json.loads(path.read_text(encoding="utf-8")))
        document = json.loads((directory / "map.json").read_text(encoding="utf-8"))
        for layer in document["layers"]:
            for actor in layer.get("objects", ()):
                definition = catalog.resolveResource(resources.get(actor["type"], {"class": actor["type"]}), resources)
                self.assertNotEqual("ChangeMap", definition.get("class"), actor.get("name"))

    def testNineMarchesNonplayerEventsAreInertContracts(self):
        event = types.SimpleNamespace(getCause=lambda: types.SimpleNamespace(isPlayer=lambda: False))
        actor = types.SimpleNamespace(
            getBoolProperty=lambda _key: False,
            getMap=lambda: self.fail("Nonplayer entry reached player gameplay effects"),
        )
        for class_id in (
            "StartEvent",
            "LearningStone",
            "WitchHut",
            "GoldMine",
            "KeymasterCache",
            "GateThreshold",
            "Obelisk",
            "ItemCache",
            "DigSite",
        ):
            with self.subTest(class_id=class_id):
                sourceMethod("res/maps/ninemarches/script.py", class_id, "onEnter")(actor, event)

    def testConnectorDestructionUnregistersOnlyItsOwnPublishedEdges(self):
        for source, class_id in (
            ("res/maps/multilevel/script.py", "LevelStairs"),
            ("res/plugins/castle_campaign.py", "CastlePortal"),
            ("res/plugins/object.py", "WayPoint"),
        ):
            with self.subTest(class_id=class_id):
                removed = []
                world = types.SimpleNamespace(unregisterNavigationEdgesForObject=removed.append)
                actor = types.SimpleNamespace(getMap=lambda: world, getName=lambda: "authoredConnector")
                if class_id in ("LevelStairs", "WayPoint"):
                    actor.clearNavigationEdge = types.MethodType(
                        sourceMethod(source, class_id, "clearNavigationEdge"), actor
                    )
                sourceMethod(source, class_id, "onDestroy")(actor, None)
                self.assertEqual(["authoredConnector"], removed)

    def testRetainedChapterDialogsRejectAlreadySettledActions(self):
        for map_name, class_id, settled, query in (
            ("hearthfall", "ElderDialog", "victory_reported", "victory_reported"),
            ("gravemoor", "VossDialog", "voss_judged", "already_judged"),
        ):
            with self.subTest(map_name=map_name):
                world = types.SimpleNamespace(
                    getBoolProperty=lambda key: key == settled,
                    getPlayer=lambda: self.fail("Retained settled action attempted a reward"),
                )
                game = types.SimpleNamespace(getMap=lambda: world)
                actor = types.SimpleNamespace(getGame=lambda: game)
                source = "res/maps/" + map_name + "/script.py"
                self.assertTrue(sourceMethod(source, class_id, query)(actor))
                if map_name == "hearthfall":
                    actor.captain_down = lambda: False
                    sourceMethod(source, class_id, "report_victory")(actor)
                else:
                    actor.ready_to_judge = lambda: False
                    actor._pass_judgment = types.MethodType(sourceMethod(source, class_id, "_pass_judgment"), actor)
                    actor._pass_judgmentFlow = types.MethodType(actor._pass_judgment.__wrapped__, actor)
                    sourceMethod(source, class_id, "spare_voss")(actor)
                    sourceMethod(source, class_id, "execute_voss")(actor)

    def testCastlePaidRestRejectsInsufficientGoldAndFullHealth(self):
        source = "res/plugins/castle_campaign.py"
        tree = ast.parse((catalog.ROOT / source).read_text(encoding="utf-8"))
        function = next(
            node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "canRestAtTown"
        )
        namespace = {"canUseTown": lambda *_args: True, "TOWN_REST_GOLD": 10}
        exec(compile(ast.Module(body=[function], type_ignores=[]), source, "exec"), namespace)
        values = {"hp": 2, "max": 10, "gold": 9}
        player = types.SimpleNamespace(
            getHp=lambda: values["hp"], getHpMax=lambda: values["max"], getGold=lambda: values["gold"]
        )
        self.assertFalse(namespace["canRestAtTown"](object(), player))
        values["gold"] = 10
        self.assertTrue(namespace["canRestAtTown"](object(), player))
        values["hp"] = 10
        self.assertFalse(namespace["canRestAtTown"](object(), player))

    def testVhulmarnBellIsOnEveryAuthoredRouteToTheFinale(self):
        from tests.narrative_walkthrough import authoredRegion

        objects, walkable = authoredRegion("vhulmarn")

        def reachable(blocked):
            queue = deque([objects["vhulmarnStart"]])
            seen = set(queue)
            while queue:
                x, y, z = queue.popleft()
                for candidate in ((x - 1, y, z), (x + 1, y, z), (x, y - 1, z), (x, y + 1, z)):
                    if candidate in walkable and candidate not in seen and candidate != blocked:
                        seen.add(candidate)
                        queue.append(candidate)
            return seen

        self.assertIn(objects["altarThreshold"], reachable(None))
        self.assertNotIn(objects["altarThreshold"], reachable(objects["tideBell"]))

    def testCityCustodyNativeCaseAndCompletionMappingAreExplicit(self):
        source = (catalog.ROOT / "tests/gameplay_routes_baldurs_gate.py").read_text(encoding="utf-8")
        module = ast.parse(source)
        cases = [
            node
            for node in ast.walk(module)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "RouteCase"
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and node.args[0].value == "baldurs-gate-native-custody"
        ]
        self.assertEqual(1, len(cases), "The real custody route must be declared exactly once")
        case = cases[0]
        self.assertEqual("custodyUi", case.args[4].id)
        self.assertEqual(
            ("baldursGate.custody.surrender", "baldursGate.custody.escapeNoReward", "baldursGate.custody.saveReload"),
            ast.literal_eval(case.args[3]),
        )
        options = {keyword.arg: keyword.value for keyword in case.keywords}
        for key, value in (
            ("classes", ("Warrior",)),
            ("race", "highlanderRace"),
            ("duration_seconds", 1200),
            ("isolated_gui", True),
        ):
            self.assertEqual(value, ast.literal_eval(options[key]), key)
        self.assertIsInstance(options["sources"], ast.BinOp)
        self.assertEqual("SOURCES", options["sources"].left.id)
        self.assertEqual(
            ("tests/fixtures/baldurs_gate_city_prison_source.json",), ast.literal_eval(options["sources"].right)
        )
        mappings = [
            node.value
            for node in module.body
            if isinstance(node, ast.Assign)
            and any(isinstance(target, ast.Name) and target.id == "SOURCE_BRANCHES" for target in node.targets)
        ]
        self.assertEqual(1, len(mappings))
        found = [
            ast.literal_eval(value)
            for key, value in zip(mappings[0].keys, mappings[0].values)
            if isinstance(key, ast.Constant)
            and key.value == "res/maps/baldursGate/script.py:BaldursGateCustodyQuest.isCompleted"
        ]
        self.assertEqual([("baldursGate.custody.escapeNoReward",)], found)

    def testCityCustodyRouteUsesNaturalUiAndTwoRealSaveCheckpoints(self):
        source = (catalog.ROOT / "tests/gameplay_routes_baldurs_gate.py").read_text(encoding="utf-8")
        module = ast.parse(source)
        functions = {node.name: node for node in module.body if isinstance(node, ast.FunctionDef)}
        self.assertIn("custodyInventory", functions)
        self.assertIn("custodyUi", functions)
        route = functions["custodyUi"]
        calls = sorted((node for node in ast.walk(route) if isinstance(node, ast.Call)), key=lambda node: node.lineno)
        names = [node for node in calls if isinstance(node.func, ast.Name)]
        self.assertTrue(any(node.func.id == "start" for node in names))
        self.assertTrue(any(node.func.id == "travel" and ast.literal_eval(node.args[1]) == "AR0800" for node in names))
        members = [node for node in calls if isinstance(node.func, ast.Attribute)]
        phase = [node for node in members if node.func.attr == "ensurePhase"]
        self.assertEqual([7], [ast.literal_eval(node.args[0]) for node in phase])
        choices = [node for node in members if node.func.attr == "chooseUi"]
        self.assertEqual(
            [["0", "5"], ["2", "5"], [], ["9", "15"]],
            [
                ast.literal_eval(next(keyword.value for keyword in node.keywords if keyword.arg == "dialogue_choices"))
                for node in choices
            ],
        )
        contacts = [node for node in members if node.func.attr == "contact"]
        self.assertEqual(["planner.contact(patrol)"], [ast.unparse(node) for node in contacts])
        self.assertLess(contacts[0].lineno, choices[0].lineno)
        neb_approach = [node for node in names if node.func.id == "approachCitySpeakerUi"]
        self.assertEqual(
            ["approachCitySpeakerUi(d, neb, NEB_JAIL_APPROACH)"], [ast.unparse(node) for node in neb_approach]
        )
        self.assertLess(neb_approach[0].lineno, choices[1].lineno)
        saves = [node for node in members if node.func.attr == "saveAndReload"]
        self.assertEqual(
            ["city-custody-jailed", "city-custody-escaped"], [ast.literal_eval(node.args[0]) for node in saves]
        )
        self.assertLess(choices[0].lineno, saves[0].lineno)
        self.assertLess(saves[0].lineno, neb_approach[0].lineno)
        self.assertLess(choices[-1].lineno, saves[-1].lineno)
        forbidden = {
            "setBoolProperty",
            "setNumericProperty",
            "setStringProperty",
            "addGold",
            "addExp",
            "addItem",
            "relocateWithoutMoveHooks",
            "invokeAction",
        }
        for node in members:
            self.assertNotIn(node.func.attr, forbidden)
            if node.func.attr == "call" and len(node.args) >= 2 and isinstance(node.args[1], ast.Constant):
                self.assertNotIn(node.args[1].value, forbidden)
        text = ast.get_source_segment(source, route)
        for witness in (
            "nativePanel=surrender",
            "nativePanel=escape",
            "nativeCustodyTrace=trace",
            "custodyInventory(d, d.player)",
            "retainedAngelo()",
            "d.questNames(completed=True)",
        ):
            self.assertIn(witness, text)
        self.assertNotIn('"baldursGate.source.', text)


if __name__ == "__main__":
    unittest.main()
