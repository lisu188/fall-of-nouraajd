# Copyright (C) 2026 Andrzej Lis
# SPDX-License-Identifier: GPL-3.0-or-later
"""Actual route/catalog source checks, not executed MCP or accepted stock/gameplay receipts."""

import ast
from copy import deepcopy
import json
from pathlib import Path
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from tests import gameplay_routes_baldurs_gate as routes
from tests.gameplay_branch_types import PLAYER_CLASSES

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / "tests/gameplay_branch_driver.py"


class SevenSunsMerchantRoutesTest(unittest.TestCase):

    def testMerchantResultOwnerChecksTheOptionalReplacementBeforeReadingIt(self):
        lineage = "cityAr0601Actor1"
        key = "plugin_citySevenSunsMerchantNew_" + lineage
        original, replacement = object(), object()
        properties = {}

        def read(clock, method, name):
            self.assertIs(clock, properties)
            self.assertEqual(key, name)
            self.assertEqual("getObjectProperty", method)
            return properties[name]

        driver = SimpleNamespace(
            test=self, call=read, properties=dict, object={"cityClock": properties, lineage: original}.__getitem__
        )
        self.assertIs(original, routes.merchantResultOwner(driver, lineage, False))
        with self.assertRaises(AssertionError):
            routes.merchantResultOwner(driver, lineage, True)
        properties[key] = None
        self.assertIs(original, routes.merchantResultOwner(driver, lineage, False))
        properties[key] = replacement
        self.assertIs(replacement, routes.merchantResultOwner(driver, lineage, True))
        with self.assertRaises(AssertionError):
            routes.merchantResultOwner(driver, lineage, False)

    def testDefeatStockRequiresUniqueTransferAndRetainedWeaponOnTheCorpse(self):
        lineage = routes.SEVEN_SUNS_MERCHANT_LINEAGES[0]
        weapon, gem = ({"__handle__": name} for name in ("weapon", "gem"))
        bags = {"hero": [gem], "corpse": []}
        gear = {"hero": {}, "corpse": {"hand": weapon}}
        source = {
            "outcome": {"gold": 3},
            "owned": [
                {"name": "weapon", "resourceId": "weaponType", "undroppable": True},
                {"name": "gem", "resourceId": "gemType", "undroppable": False},
            ],
        }
        reward = {"defeated": {"name": lineage}, "ownedGold": 3, "items": [{"name": "gem", "typeId": "gemType"}]}

        def call(owner, method, *args):
            if isinstance(owner, dict):
                return {"getName": owner["__handle__"], "getTypeId": owner["__handle__"] + "Type"}[method]
            if method == "getObjectProperty":
                self.assertEqual(("clock", "plugin_cityCorpse_" + lineage), (owner, *args))
                return "corpse"
            if method == "getGold":
                return 0
            return {"getItems": bags, "getEquipped": gear}[method][owner]

        driver = SimpleNamespace(test=self, player="hero", object=lambda name: "clock", call=call)
        with patch.object(routes, "merchantRow", return_value={"stock": source}):
            routes.sevenSunsLootOwnership(driver, [reward])
            for owner, item in (("hero", weapon), ("corpse", gem)):
                bags[owner].append(item)
                with self.assertRaises(AssertionError):
                    routes.sevenSunsLootOwnership(driver, [reward])
                bags[owner].pop()
            bags["hero"].clear()
            with self.assertRaises(AssertionError):
                routes.sevenSunsLootOwnership(driver, [reward])

    def testDeathCountMcpDispatchIsClockSpecificReadonlyAndChecksBeforeDescriptors(self):
        import mcp

        denied = (
            "initializeActor",
            "onTurn",
            "recordSevenSunsDeath",
            "setSevenSunsDeathCount",
            "bindSevenSunsDeathOwner",
        )
        denied_reads = []

        class CBuilding:
            @property
            def sevenSunsDeathCount(self):
                raise AssertionError("Wrong class descriptor must not be touched")

        class BaldursGateClock(CBuilding):
            def __init__(self):
                self.count = 0
                self.reads = 0

            def __getattribute__(self, name):
                if name in denied:
                    denied_reads.append(name)
                    raise AssertionError("Denied clock method was accessed")
                return object.__getattribute__(self, name)

            def sevenSunsDeathCount(self):
                self.reads += 1
                return self.count

        clock = BaldursGateClock()
        server = mcp.EngineMcpServer(Path("."), Path("unused-native-build"))
        server.handles.update(clock=clock, unrelated=CBuilding())
        try:
            self.assertEqual({"sevenSunsDeathCount"}, mcp.MCP_ALLOWED_HANDLE_METHODS["BaldursGateClock"])
            for count in (0, 2, 4, 5):
                clock.count = count
                response = server._engine_handle_call({"handle": "clock", "method": "sevenSunsDeathCount"})
                self.assertFalse(response["isError"], response)
                self.assertEqual(count, response["structuredContent"]["result"])
            for method in denied:
                response = server._engine_handle_call({"handle": "clock", "method": method})
                self.assertTrue(response["isError"], response)
                self.assertIn("not exported", response["structuredContent"]["error"])
            response = server._engine_handle_call({"handle": "unrelated", "method": "sevenSunsDeathCount"})
            self.assertTrue(response["isError"], response)
            self.assertIn("not exported", response["structuredContent"]["error"])
            self.assertEqual(4, clock.reads)
            self.assertEqual([], denied_reads)
        finally:
            server.close()

    def testFiveDeathFinalTraceCursorExcludesEarlierFloorsAfterFinalReload(self):
        import tests.gameplay_branch_driver as branch_driver

        source = (ROOT / "tests/gameplay_routes_baldurs_gate.py").read_text()
        tree = ast.parse(source)
        callback = next(
            node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "sevenSunsFiveDeathRoute"
        )
        body = ast.get_source_segment(source, callback)
        self.assertEqual(1, body.count("trace = merchantTraceCursor(d)"))
        self.assertLess(body.index("d.saveAndReload"), body.index("trace = merchantTraceCursor(d)"))
        self.assertLess(body.index("final = sevenSunsDeathSnapshot"), body.index("trace = merchantTraceCursor(d)"))
        current, turn = [(0, 0, 0)], [1]
        driver = SimpleNamespace(
            test=self,
            _combat_trace_seq=10,
            coords=lambda: current[0],
            game_map="map",
            trace_path=Path("unused"),
            canStep=lambda p: True,
        )
        driver.assertNativeCombatOutcomes = lambda: setattr(driver, "_combat_trace_seq", 30)
        trace = routes.merchantTraceCursor(driver)
        self.assertEqual(30, trace["sequence"])

        def navigate(point, limit):
            current[0] = point
            turn[0] += 1

        driver.navigateCoords = navigate
        driver.call = lambda owner, method: turn[0]
        rows = [
            {"seq": 11, "area": "AR0601"},
            {"seq": 22, "area": "AR0602"},
            {
                "seq": 31,
                "area": "AR0603",
                "event": "seven_suns_merchants_settle",
                "status": "settled",
                "capabilityVersion": 1,
                "turn": 2,
                "checked": 0,
                "replaced": 0,
                "attackRevealSupported": False,
            },
        ]

        def readTrace(path, positions, after):
            self.assertEqual(30, after)
            return [row for row in rows if row["seq"] > after]

        with patch.object(routes, "currentArea", return_value="AR0603"), patch.object(
            routes, "cityMovementCells", return_value=({(0, 0, 0), (1, 0, 0)}, set())
        ), patch.object(branch_driver, "readNewNativeTrace", side_effect=readTrace):
            observed = routes.merchantNaturalTurn(driver, trace)
        self.assertEqual([rows[-1]], observed)
        self.assertEqual(31, trace["sequence"])

    def testFiveDeathCaseUsesOneWarriorAndPreservesPendingOriginalAlternate(self):
        cases = [case for case in routes.CASES if case.id == "baldurs-gate-seven-suns-five-deaths"]
        self.assertEqual(1, len(cases))
        case = cases[0]
        self.assertEqual(("Warrior",), case.classes)
        self.assertTrue(case.isolated_gui)
        self.assertEqual(1200, case.duration_seconds)
        self.assertEqual(routes.SEVEN_SUNS_DEATH_BRANCHES, case.branches)
        self.assertEqual(5, len(routes.SEVEN_SUNS_DEATH_LINEAGES))
        self.assertIn(routes.SEVEN_SUNS_MERCHANT_PREFIX + "attackedSourceEntry", routes.PENDING_GAMEPLAY_OBLIGATIONS)
        self.assertFalse(
            any(
                "DOPMER/DOPPSS:SSDopple" == value.get("sourceId")
                for value in routes.PENDING_GAMEPLAY_OBLIGATIONS.values()
            )
        )
        self.assertEqual(17, len(routes.sevenSunsMerchantCases()))

    def testFiveDeathRouteRequiresNaturalRevealsVictoriesDurableCountsAndNoRewards(self):
        source = (ROOT / "tests/gameplay_routes_baldurs_gate.py").read_text()
        tree = ast.parse(source)
        callback = next(
            node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "sevenSunsFiveDeathRoute"
        )
        body = ast.get_source_segment(source, callback)
        self.assertLess(
            body.index("merchantConversation(d, first, (1, 5, 11, 12))"),
            body.index("for area, names, branch in floors"),
        )
        for token in (
            "merchantRevealForFloor(d, area)",
            "nativeVictory(d, name)",
            "d.playerVictoryAgainst(MAP, name, after_seq=first_combat_sequence)",
            '"AR0601": 2',
            '"AR0602": 4',
            '"AR0603": 5',
            "if len(expected) in (2, 5):",
            "d.saveAndReload",
            "merchantNaturalTurn(d, trace)",
            "resources(d)",
        ):
            self.assertIn(token, body)
        for forbidden in (
            "setBoolProperty",
            "setNumericProperty",
            "setStringProperty",
            "removeObject",
            "trigger",
            "sevenSunsDeathCount",
            "addExp",
            "addGold",
        ):
            self.assertNotIn(forbidden, body)
        snapshot = next(
            node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "sevenSunsDeathSnapshot"
        )
        observable = ast.get_source_segment(source, snapshot)
        for token in (
            '"plugin_citySevenSunsDeaths"',
            '"plugin_cityCorpse_"',
            '"plugin_citySevenSunsOriginal_"',
            '"isAlive"',
            "required=False",
            '"plugin_citySevenSunsMerchantNew_"',
            '"replaced"',
        ):
            self.assertIn(token, observable)

    def testFiveDeathSnapshotModelRejectsLivingMissingAndRegisteredCorpses(self):
        name = "cityAr0603Actor2"
        props = routes.documents()["config"][name]["properties"]
        row = {
            "sourceActor": props["sourceActor"],
            "area": props["sourceArea"],
            "creature": "DOPPSS",
            "role": "original",
        }
        document = {"version": 1, "lineages": {name: row}}
        corpse = {"__handle__": "actual-dead-basement"}
        state = {"alive": False, "registered": None, "corpse": corpse, "count": 1}

        class Driver:
            test = self
            game_map = {"__handle__": "map"}

            def object(self, actor, required=True):
                return {"__handle__": "clock"} if actor == "cityClock" else state["registered"]

            def call(self, actor, method, *args):
                if method == "getStringProperty" and actor == self.game_map:
                    return "city-json:" + json.dumps(document)
                if method == "getObjectProperty":
                    return state["corpse"]
                if method == "isAlive":
                    return state["alive"]
                if method == "sevenSunsDeathCount":
                    return state["count"]
                if method == "getStringProperty":
                    return {"sourceActor": row["sourceActor"], "sourceArea": row["area"], "sourceCreature": "DOPPSS"}[
                        args[0]
                    ]
                raise AssertionError((method, args))

        driver = Driver()
        self.assertEqual(document, routes.sevenSunsDeathSnapshot(driver, (name,)))
        for key, value in (
            ("alive", True),
            ("registered", corpse),
            ("corpse", None),
            ("count", True),
            ("count", 1.0),
            ("count", 0),
        ):
            before = state[key]
            state[key] = value
            with self.assertRaises(AssertionError):
                routes.sevenSunsDeathSnapshot(driver, (name,))
            state[key] = before
        with self.assertRaises(AssertionError):
            routes.sevenSunsDeathSnapshot(driver, ())

    def testAllThirteenSourcePathsAndFourLineagesHaveRealCasesAcrossFiveHeroes(self):
        cases = routes.sevenSunsMerchantCases()
        facts = json.loads((ROOT / "tests/fixtures/baldurs_gate_seven_suns_merchants.json").read_text(encoding="utf-8"))
        paths = [case for case in cases if getattr(case.run, "func", None) is routes.sevenSunsMerchantRoute]
        self.assertEqual((17, 13), (len(cases), len(paths)))
        self.assertEqual(len(cases), len({case.id for case in cases}))
        self.assertEqual(
            {tuple(row["edges"]) for row in facts["completePaths"]},
            {tuple(case.run.keywords["path"]) for case in paths},
        )
        self.assertEqual(set(PLAYER_CLASSES), {hero for case in paths for hero in case.classes})
        self.assertEqual(
            {tuple(row["edges"]) for row in facts["completePaths"] if row["setsRevealGlobal"]},
            {tuple(case.run.keywords["path"]) for case in paths if case.collect_combat_loot},
        )
        self.assertEqual(
            {"floor-scheduling", "shared-globals", "combat-persistence"},
            {case.id.split("-merchant-")[1] for case in cases if case not in paths and case.collect_combat_loot},
        )
        self.assertEqual({row["id"] for row in facts["lineages"]}, {case.run.keywords["lineage"] for case in paths})
        self.assertTrue(all(case.isolated_gui and case.duration_seconds <= 1200 for case in cases))
        declared = {branch for case in cases for branch in case.branches}
        self.assertTrue({routes.SEVEN_SUNS_MERCHANT_PREFIX + "edge." + str(index) for index in range(24)} <= declared)
        self.assertTrue({case.id for case in cases} <= {case.id for case in routes.CASES})

    def testPrerequisitesUseNativeUiAndKeepRealThreeFloorFightRequirements(self):
        source = (ROOT / "tests/gameplay_routes_baldurs_gate.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        owner = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "QuestRoute")
        method = next(node for node in owner.body if isinstance(node, ast.FunctionDef) and node.name == "conditions")
        body = ast.get_source_segment(source, method)
        self.assertIn("merchantPrerequisiteTalk(self.d, name)", body)
        self.assertIn("merchantRevealForFloor(self.d, area_id)", body)
        self.assertIn('condition.get("clearedAreas", [])', body)
        self.assertIn("nativeVictory(self.d, name)", body)
        self.assertIn('not self.d.call(actor, "isNpc")', body)
        self.assertIn('condition.get("talked", [])', body)

    def testQuestMerchantChoiceReturnsToHeadlessMovementWithItsNativeReceipt(self):
        lineage = routes.SEVEN_SUNS_MERCHANT_LINEAGES[0]
        for reveal, count, edges, loot in (
            (False, 0, [0, 3], False),
            (True, 1, [14, 17], False),
            (True, 1, [14, 17], True),
        ):
            with self.subTest(reveal=reveal, loot=loot):
                game, game_map = object(), object()
                driver = SimpleNamespace(
                    test=self,
                    game=game,
                    game_map=game_map,
                    case=SimpleNamespace(collect_combat_loot=loot),
                    object=lambda name: name,
                )
                talked, row = {}, {}
                gui = None

                def chooseUi(dialog, action, *, dialogue_choices):
                    nonlocal gui
                    self.assertEqual((lineage + "Dialog", "talk", [str(edges[0])]), (dialog, action, dialogue_choices))
                    gui = object()
                    talked[lineage] = {"creature": "DOPMER", "area": "AR0601", "label": "Merchant"}
                    row.update(status="closed", edges=edges, lastEdge=edges[-1])
                    return {"nativeOptionSeq": 2501}

                def reloadGame(label):
                    nonlocal gui
                    self.assertIsNotNone(gui)
                    self.assertEqual(edges, row["edges"])
                    driver.game, driver.game_map, gui = object(), object(), None

                def call(owner, method, *args):
                    if method == "getGui":
                        self.assertIs(owner, driver.game)
                        return gui
                    if method == "getTurn":
                        return 248
                    self.assertEqual(
                        (lineage, "getNumericProperty", ("plugin_cityDopmerTalkCount",)), (owner, method, args)
                    )
                    return count

                driver.chooseUi, driver.call, driver.saveAndReload = chooseUi, call, reloadGame
                with patch.object(routes, "read", return_value=talked), patch.object(
                    routes, "merchantRow", return_value=row
                ):
                    result = routes.merchantPrerequisiteTalk(driver, lineage, reveal=reveal)
                self.assertEqual(2501, result["nativeOptionSeq"])
                self.assertEqual(loot, game_map is driver.game_map)
                self.assertEqual(loot, gui is not None)

    def testSettlementUsesActualMovementAndNativeTraceNeverDirectMcpIntent(self):
        source = (ROOT / "tests/gameplay_routes_baldurs_gate.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        callback = next(
            node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "merchantNaturalTurn"
        )
        body = ast.get_source_segment(source, callback)
        self.assertIn("d.navigateCoords", body)
        self.assertIn("readNewNativeTrace", body)
        self.assertIn('"seven_suns_merchants_settle"', body)
        for callback in (
            node
            for node in tree.body
            if isinstance(node, ast.FunctionDef)
            and (node.name.startswith("merchant") or node.name.startswith("sevenSunsMerchant"))
        ):
            self.assertNotIn('"gui.settleSevenSunsMerchants"', ast.get_source_segment(source, callback))

    def testNewRoutesUseActualDriverApisWithoutProgressManufacturing(self):
        tree = ast.parse((ROOT / "tests/gameplay_routes_baldurs_gate.py").read_text(encoding="utf-8"))
        driver = next(
            node
            for node in ast.parse(DRIVER.read_text(encoding="utf-8")).body
            if isinstance(node, ast.ClassDef) and node.name == "GameplayBranchDriver"
        )
        methods = {node.name for node in driver.body if isinstance(node, ast.FunctionDef)}
        forbidden = {
            "setCoords",
            "moveTo",
            "setNumericProperty",
            "setBoolProperty",
            "setStringProperty",
            "addQuest",
            "addGold",
            "addExp",
            "addObject",
            "removeObject",
            "invokeAction",
        }
        for callback in (
            node
            for node in tree.body
            if isinstance(node, ast.FunctionDef)
            and (node.name.startswith("merchant") or node.name.startswith("sevenSunsMerchant"))
        ):
            for node in ast.walk(callback):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "d"
                ):
                    self.assertIn(node.func.attr, methods, (callback.name, node.func.attr))
                    self.assertNotIn(node.func.attr, {"_rawCall", "engine", "tick", "step", "fight"})
                    if node.func.attr == "call" and len(node.args) > 1 and isinstance(node.args[1], ast.Constant):
                        self.assertNotIn(node.args[1].value, forbidden)

    def testCancellationSharedGlobalsAndCombatPersistenceAreConcreteFunctions(self):
        source = (ROOT / "tests/gameplay_routes_baldurs_gate.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        functions = {
            node.name: ast.get_source_segment(source, node) for node in tree.body if isinstance(node, ast.FunctionDef)
        }
        self.assertIn("cancel_after_dialogue_choices=True", functions["merchantCounterRoute"])
        self.assertIn('"CheckedSevenSuns"', functions["merchantCounterRoute"])
        self.assertIn('"4", "5", "6"', functions["merchantCounterRoute"])
        self.assertIn("Committed prefix survives cancel", functions["merchantCounterRoute"])
        self.assertIn("dialogue_dialog_ids=()", functions["merchantCounterRoute"])
        self.assertIn('dialogue_choices=["1", "5"]', functions["merchantSharedGlobalRoute"])
        self.assertIn('travel(d, "AR0602")', functions["merchantScheduleRoute"])
        self.assertIn("nativeVictory(d, lineage)", functions["merchantCombatPersistenceRoute"])
        self.assertIn("actual-combat-owned-state", functions["merchantCombatPersistenceRoute"])
        self.assertNotIn("merchantStockCertificate", functions["merchantCombatPersistenceRoute"])

    def testExistingMappingsAndPendingSourceRecordsAreNotRemoved(self):
        talk = routes.SOURCE_BRANCHES["res/maps/baldursGate/script.py:BaldursGateDialog.talk"]
        self.assertIn("baldursGate.quest.petrineRing.complete", talk)
        self.assertIn("baldursGate.sevenSunsWarning.journalVisible", talk)
        clock = routes.SOURCE_BRANCHES["res/maps/baldursGate/script.py:BaldursGateClock.onTurn"]
        self.assertIn("baldursGate.travel.AR0700", clock)
        self.assertTrue(any(key.startswith("baldursGate.source.") for key in routes.PENDING_GAMEPLAY_OBLIGATIONS))
        for name in ("attackedSourceEntry", "stockAbilitiesAndClassicParity"):
            self.assertIn(routes.SEVEN_SUNS_MERCHANT_PREFIX + name, routes.PENDING_GAMEPLAY_OBLIGATIONS)

    def testOnlySourceDependentGeneratedQuestsBecomeIsolated(self):
        required = routes.sevenSunsUiQuestIds()
        self.assertEqual(
            {
                "cythandriaDiary",
                "ducalAssassins",
                "ducalPalace",
                "eltanIronThrone",
                "rescueEltan",
                "sarevokFinale",
                "scarDoppelgangers",
                "scarSevenSuns",
                "scarSewers",
                "tamokoMercy",
                "thievesMaze",
                "voletaMaze",
                "winskiMaze",
            },
            set(required),
        )
        for case in routes.generatedQuestCases():
            self.assertEqual(case.run.keywords["key"] in required, case.isolated_gui)
        self.assertFalse(any(case.isolated_gui for case in routes.generatedStoreCases()))

    def testConstructorCertificateAllowsRealPostTurnMutableOwnershipWithoutAcceptingPlaceholders(self):
        lineage = routes.SEVEN_SUNS_MERCHANT_LINEAGES[0]
        weapon = {"__handle__": "actual-weapon"}
        actor = {"__handle__": "new-doppss"}
        receipt = {
            "version": 1,
            "lineage": lineage,
            "area": "AR0601",
            "creature": "DOPPSS",
            "originalParity": False,
            "itemAbilitiesEstablished": False,
            "rolls": [{"family": "RNDTRE05", "row": 5, "column": 1, "token": "073"}],
            "outcome": {"kind": "gold", "code": "", "quantity": 0, "gold": 73, "charges": [0, 0, 0]},
            "owned": [
                {
                    "role": "weapon",
                    "name": "actualSword",
                    "resourceId": "citySevenSunsDoppssWeapon",
                    "sourceCode": "S1-12",
                    "quantity": 1,
                    "charges": [0, 0, 0],
                    "undroppable": False,
                }
            ],
            "native": {
                "hpMax": 28,
                "initialHp": 28,
                "mana": 0,
                "killXp": 420,
                "dmgMin": 1,
                "dmgMax": 12,
                "hit": 75,
                "damage": 0,
                "crit": 0,
            },
        }
        code = "S1-12"
        calls = []

        def call(owner, method, *args):
            calls.append((owner, method, args))
            if owner == actor:
                if method == "getStringProperty":
                    return "city-json:" + json.dumps(receipt)
                return {"getItems": [], "getEquipped": {"0": weapon}}[method]
            if owner == weapon:
                if method == "getStringProperty":
                    return "city-json:[0,0,0]" if args[0] == "plugin_cityCharges" else code
                return {"getName": "actualSword", "getTypeId": "citySevenSunsDoppssWeapon", "getNumericProperty": 1}[
                    method
                ]
            raise AssertionError((owner, method, args))

        driver = SimpleNamespace(test=self, call=call)
        with patch.object(routes, "currentArea", return_value="AR0601"):
            self.assertEqual(receipt, routes.merchantStockCertificate(driver, actor, lineage))
            self.assertFalse(any(method in ("getHp", "getGold") for _, method, _ in calls))
            receipt["native"]["initialHp"] = 29
            with self.assertRaises(AssertionError):
                routes.merchantStockCertificate(driver, actor, lineage)
            receipt["native"]["initialHp"] = 28
            code = "RNDTRE05"
            with self.assertRaises(AssertionError):
                routes.merchantStockCertificate(driver, actor, lineage)

    def testNaturalMovementReadsBoundedNativeCoordinatorTraceAndRejectsWrongArea(self):
        import tests.gameplay_branch_driver as branch_driver

        current = [(0, 0, 0)]
        turn = [8]
        calls = []

        def navigate(point, limit):
            calls.append((point, limit))
            current[0] = point
            turn[0] += 1

        driver = SimpleNamespace(
            test=self,
            coords=lambda: current[0],
            game_map="map",
            trace_path=Path("unused"),
            call=lambda owner, method: turn[0],
            canStep=lambda point: True,
            navigateCoords=navigate,
        )
        row = {
            "seq": 12,
            "event": "seven_suns_merchants_settle",
            "status": "settled",
            "capabilityVersion": 1,
            "turn": 9,
            "area": "AR0601",
            "checked": 2,
            "replaced": 0,
            "attackRevealSupported": False,
        }
        trace = {"positions": {}, "sequence": 11}
        with patch.object(routes, "currentArea", return_value="AR0601"), patch.object(
            routes, "cityMovementCells", return_value=({(1, 0, 0), (2, 0, 0)}, set())
        ), patch.object(branch_driver, "readNewNativeTrace", return_value=[row]):
            self.assertEqual([row], routes.merchantNaturalTurn(driver, trace))
            self.assertEqual([((1, 0, 0), 128)], calls)
            self.assertEqual(12, trace["sequence"])
            row["area"] = "AR0602"
            with self.assertRaises(AssertionError):
                routes.merchantNaturalTurn(driver, trace)

    def testSourceChecksAreRegisteredOnceInFastAndFullRunner(self):
        tree = ast.parse((ROOT / "test.py").read_text(encoding="utf-8"))
        names = {
            "SevenSunsMerchantSourceTest",
            "SevenSunsMerchantPresentationTest",
            "SevenSunsMerchantRoutesTest",
            "BaldursGateMerchantStockTest",
        }
        fast = next(
            ast.literal_eval(node.value)
            for node in tree.body
            if isinstance(node, ast.Assign)
            and any(isinstance(target, ast.Name) and target.id == "FAST_TEST_PREFIXES" for target in node.targets)
        )
        deleted = {
            target.id
            for node in ast.walk(tree)
            if isinstance(node, ast.Delete)
            for target in node.targets
            if isinstance(target, ast.Name)
        }
        for name in names:
            self.assertIn(name + ".", fast)
            self.assertIn("_" + name, deleted)
            wrappers = [node for node in ast.walk(tree) if isinstance(node, ast.ClassDef) and node.name == name]
            self.assertEqual(1, len(wrappers))


if __name__ == "__main__":
    unittest.main(verbosity=2)
