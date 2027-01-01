# Copyright (C) 2026-2027 Andrzej Lis
# SPDX-License-Identifier: GPL-3.0-or-later
"""Route-planning and assertion regressions; these doubles are not native MCP gameplay evidence."""

import ast
from collections import Counter
import json
from pathlib import Path
import unittest
from unittest import mock

from scripts.build_baldurs_gate_city import decodeCityData
from tests import gameplay_routes_baldurs_gate as routes
from tests.gameplay_branch_types import PLAYER_CLASSES

ROOT = Path(__file__).resolve().parents[1]


class BaldursGateCityRoutesTest(unittest.TestCase):
    def testCustodyPrerequisiteReadersAndQuestRewardsUseTheirActualKeyboardChoices(self):
        driver = mock.Mock(test=self)
        driver.case.isolated_gui = True
        planner = routes.QuestRoute(driver)
        planner.reply("cityAr0603Actor1Dialog", "talk", reader=True)
        planner.reply("cityAr0607ScriptActorScarDialog", "questScarSevenSunsComplete", quest="scarSevenSuns")
        planner.reply("cityStartDialog", "cityInterlude", reader=True)
        planner.reply("cityStartDialog", "returnFromInterlude")
        self.assertEqual(
            [
                mock.call("cityAr0603Actor1Dialog", "talk", dialogue_choices=[]),
                mock.call("cityAr0607ScriptActorScarDialog", "questScarSevenSunsComplete", immediate=True),
                mock.call("cityStartDialog", "cityInterlude", dialogue_choices=[]),
                mock.call("cityStartDialog", "returnFromInterlude", immediate=True),
            ],
            driver.chooseUi.call_args_list,
        )
        driver.case.isolated_gui = False
        planner.reply("cityAr0603Actor1Dialog", "talk", reader=True)
        driver.choose.assert_called_once_with("cityAr0603Actor1Dialog", "talk")

    def testSevenSunsExitAvoidsAnUnrequestedMerchantButAllowsIntentionalContact(self):
        origin, incidental, exit_cell = (68, 72, 3), (70, 72, 3), (74, 72, 3)
        driver = mock.Mock(test=self, turns=0)
        driver.case.isolated_gui = True
        driver.object.return_value = "portal"
        position = [origin]
        driver.coords.side_effect = lambda handle=None: exit_cell if handle else position[0]
        driver.navigateCoords.side_effect = lambda point, **kw: position.__setitem__(0, point)
        driver.call.return_value = False
        with mock.patch.object(routes, "currentArea", return_value="AR0601"):
            routes.approachCityObject(driver, "cityAr0601Portal1")
        path = [call.args[0] for call in driver.navigateCoords.call_args_list]
        self.assertNotIn(incidental, path)
        self.assertEqual(exit_cell, path[-1])
        self.assertIn(incidental, routes.cityTransitCells(driver, incidental)[0])
        self.assertNotIn(incidental, routes.cityTransitCells(driver, exit_cell)[0])

    def testGuiRouteOpensLockedPortalFromAdjacentFloorBeforeCommittingMovement(self):
        driver = mock.Mock(test=self, turns=0)
        origin, door = (0, 0, 0), (1, 0, 0)
        locked = True
        driver.coords.side_effect = lambda actor=None: door if actor else origin
        driver.call.side_effect = lambda actor, method, key: locked if key == "locked" else ""
        driver.condition.side_effect = lambda dialog, method: method == "canForce"

        def choose(dialog, action, *, immediate):
            nonlocal locked
            self.assertEqual(("doorDialog", "force", True), (dialog, action, immediate))
            self.assertEqual(origin, driver.coords())
            locked = False

        driver.chooseUi.side_effect = choose
        driver.navigateCoords.side_effect = lambda point, **options: self.assertFalse(locked)
        with (
            mock.patch.object(routes, "currentArea", return_value="AR0600"),
            mock.patch.object(
                routes, "documents", return_value={"geometry": {"atlas": {"AR0600": {"bounds": (0, 0, 0, 2, 1)}}}}
            ),
        ):
            routes.approachCityObject(driver, "door", movement_cells=({origin, door}, {door}))
        driver.chooseUi.assert_called_once()
        driver.navigateCoords.assert_called_once()

    def testFentenGuiRouteCanWalkToTheHouseWithoutOpeningAStreetResidentsDialog(self):
        geometry = routes.documents()["geometry"]
        default, default_portals = routes.cityMovementCells()
        streets, portals = routes.cityMovementCells(avoid_interactions=True)
        self.assertEqual(default_portals, portals)
        self.assertIn((196, 85, 0), default)
        self.assertNotIn((196, 85, 0), streets)  # The native trace identified AR0800 actor 42 at this cell.
        path = routes.cityTravelPath(
            (207, 85, 0),
            "AR0800",
            "AR0619",
            geometry["connections"],
            lambda link: True,
            geometry["atlas"],
            streets,
            portals,
            target=(202, 97, 3),
        )
        self.assertEqual("AR0619", path[-1]["to"])
        self.assertIn((202, 97, 3), streets)
        self.assertNotIn((203, 97, 3), streets)  # Fenten is reached from the adjacent empty floor.

    def testPresentedTradeApproachWalksPastTheGuildContainerWithoutEnteringTheExit(self):
        data = routes.documents()
        geometry = data["geometry"]
        start, merchant = (207, 85, 0), (38, 93, 2)
        driver = mock.Mock(test=self)
        driver.case.isolated_gui = True
        driver.coords.return_value = start
        streets, portals = routes.cityTransitCells(driver, merchant)
        path = routes.cityTravelPath(
            start,
            "AR0800",
            "AR0153",
            geometry["connections"],
            lambda link: not data["config"][link["object"]]["properties"].get("requiredFlag"),
            geometry["atlas"],
            streets,
            portals,
            target=merchant,
        )
        approach = routes.cityApproachPath(
            path[-1]["target"], merchant, geometry["atlas"]["AR0153"]["bounds"], streets, portals
        )
        self.assertEqual(((38, 92, 2), merchant), approach[-2:])
        self.assertIn((37, 93, 2), portals)
        self.assertFalse(set(approach) & portals)

    def testGuildContainerTransitRequiresTheAuditedPassableUntrappedContainer(self):
        container = routes.documents()["config"]["cityAr0153Container9"]
        self.assertFalse(routes.blocksCityTransit(container))
        for key, value in (
            ("sourceContainer", "AR0153#container8"),
            ("canStep", False),
            ("locked", True),
            ("trapped", True),
            ("sourceScript", "guard"),
        ):
            with self.subTest(key=key):
                changed = {**container, "properties": {**container["properties"], key: value}}
                self.assertTrue(routes.blocksCityTransit(changed))

    def testPresentedTempleApproachCrossesDoorBatsButStillRequiresPalaceClearance(self):
        data = routes.documents()
        geometry = data["geometry"]
        start = (207, 85, 0)
        driver = mock.Mock(test=self)
        driver.case.isolated_gui = True
        driver.coords.return_value = start
        streets, portals = routes.cityTransitCells(driver)

        def plan(cleared):
            def allowed(link):
                properties = data["config"][link["object"]]["properties"]
                return link["to"] != "AR0108" and (
                    not properties.get("requiredFlag") or cleared and properties["requiredFlag"] == "palaceCleared"
                )

            return routes.cityTravelPath(
                start, "AR0800", "AR0125", geometry["connections"], allowed, geometry["atlas"], streets, portals
            )

        with self.assertRaisesRegex(AssertionError, "No currently permitted source route"):
            plan(False)
        path = plan(True)
        self.assertEqual(["AR0150", "AR0153", "AR0146", "AR0123", "AR0125"], [link["to"] for link in path])
        entrance = path[-1]
        self.assertEqual("cityAr0123Portal1", entrance["object"])
        approach = routes.cityApproachPath(
            path[-2]["target"], entrance["origin"], geometry["atlas"]["AR0123"]["bounds"], streets, portals
        )
        self.assertIn(approach[-2], {(31, 126, 1), (30, 127, 1)})
        self.assertFalse(set(approach[:-1]) & portals)
        self.assertNotIn((80, 121, 1), streets)  # The unrelated BAT_OUT is still an incidental contact.
        self.assertNotIn((45, 121, 1), streets)

    def testMazeWallsKeepTheFullWindingRouteAndTheAuthoredPortalGates(self):
        data = routes.documents()
        atlas = data["geometry"]["atlas"]
        bounds = atlas["AR0146"]["bounds"]
        cells, portals = routes.cityMovementCells(avoid_interactions=True)
        paths = []
        for start, end, steps in (
            ((109, 76, 2), (111, 50, 2), 368),
            ((112, 50, 2), (108, 77, 2), 369),
        ):
            path = routes.cityApproachPath(start, end, bounds, cells, portals)
            self.assertEqual(steps, len(path))
            self.assertEqual(end, path[-1])
            self.assertFalse(set(path[:-1]) & portals)
            for first, second in zip((start,) + path, path):
                self.assertEqual(1, sum(abs(a - b) for a, b in zip(first, second)))
                self.assertNotIn((first, second), routes.cityWalls())
                self.assertNotIn((second, first), routes.cityWalls())
            paths.append(path)
        # A guard and trap region in the one-cell passage cannot be jumped.
        self.assertTrue(all({(145, 60, 2), (147, 57, 2)} <= set(path) for path in paths))
        self.assertNotIn((110, 74, 2), cells)
        self.assertNotIn((111, 51, 2), cells)

    def testMazeTransitRejectsUnreviewedIdentitiesAndNewInteractions(self):
        config = routes.documents()["config"]
        for name, changes in (
            ("cityAr0146Actor1", {"sourceActor": "AR0146#actor8", "npc": True, "sourceDialogue": "VOLETA"}),
            ("cityAr0146Region16", {"sourceRegion": "AR0146#region1", "regionEffectApproved": True, "cueText": "!"}),
        ):
            definition = config[name]
            self.assertFalse(routes.blocksCityTransit(definition))
            for key, changed in {**changes, "sourceArea": "AR0123", "canStep": False}.items():
                with self.subTest(name=name, key=key):
                    mutated = {**definition, "properties": {**definition["properties"], key: changed}}
                    self.assertTrue(routes.blocksCityTransit(mutated))

    def testDoorBatTransitRequiresThePassableNonSpeakingUndercityNpc(self):
        bat = routes.documents()["config"]["cityAr0123Actor12"]
        self.assertFalse(routes.blocksCityTransit(bat))
        for key, value in (
            ("sourceArea", "AR0146"),
            ("sourceCreature", "BAT_OUT"),
            ("sourceDialogue", "VOLETA"),
            ("npc", False),
            ("canStep", False),
        ):
            with self.subTest(key=key):
                changed = {**bat, "properties": {**bat["properties"], key: value}}
                self.assertTrue(routes.blocksCityTransit(changed))
        for kind in ("BaldursGateDoor", "BaldursGateRegion", "BaldursGateContainer"):
            self.assertTrue(routes.blocksCityTransit({**bat, "class": kind}))

    def testJailRouteCanReachNebWithoutSteppingOntoHisBlockingDialog(self):
        data = routes.documents()
        custody = decodeCityData(data["config"]["cityCustody"]["properties"]["custodyDefinitions"])
        origin = tuple(custody["jail"]["partyPositions"][0])
        bounds = data["geometry"]["atlas"]["AR0607"]["bounds"]
        walkable, portals = routes.cityMovementCells(avoid_interactions=True)
        path = routes.cityApproachPath(origin, routes.NEB_JAIL_APPROACH, bounds, walkable, portals)
        self.assertEqual(routes.NEB_JAIL_APPROACH, path[-1])
        self.assertEqual(1, sum(abs(a - b) for a, b in zip(path[-1], (151, 73, 3))))
        self.assertNotIn((151, 73, 3), walkable)

    def testCityTravelTargetAliasesPreservePlannerRoutesAndRejectDisagreement(self):
        geometry = routes.documents()["geometry"]
        walkable, portals = routes.cityMovementCells()
        args = (
            (186, 51, 0),
            "AR0300",
            "AR0300",
            geometry["connections"],
            lambda _link: True,
            geometry["atlas"],
            walkable,
            portals,
        )
        point = (161, 51, 0)
        expected = routes.cityTravelPath(*args, destination_point=point)
        self.assertEqual(["cityAr0300Portal12", "cityAr0226Portal5"], [row["object"] for row in expected])
        for options in (
            {"target": point},
            {"destination_point": point},
            {"target": point, "destination_point": list(point)},
        ):
            with self.subTest(options=options):
                self.assertEqual(expected, routes.cityTravelPath(*args, **options))
        self.assertEqual(expected, routes.cityTravelPath(*args, point))
        self.assertEqual((), routes.cityTravelPath(*args))
        with self.assertRaisesRegex(ValueError, "Conflicting city travel destination points"):
            routes.cityTravelPath(*args, target=point, destination_point=(183, 48, 0))

    def testCityTravelTargetAliasesForwardBothNamesAndKeepAreaOnlyDefaults(self):
        from types import SimpleNamespace

        driver = SimpleNamespace(test=self, number=lambda _key: 5, flag=lambda _key: False, coords=lambda: (186, 51, 0))
        point = (161, 51, 0)
        for options in (
            {},
            {"target": point},
            {"destination_point": point},
            {"target": point, "destination_point": point},
        ):
            with (
                self.subTest(options=options),
                mock.patch.object(routes, "currentArea", return_value="AR0300"),
                mock.patch.object(routes, "cityTravelPath", return_value=()) as path,
            ):
                routes.travel(driver, "AR0300", **options)
                self.assertEqual(options or {"target": None}, path.call_args.kwargs)
        with (
            mock.patch.object(routes, "currentArea", return_value="AR0300"),
            self.assertRaisesRegex(ValueError, "Conflicting city travel destination points"),
        ):
            routes.travel(driver, "AR0300", target=point, destination_point=(183, 48, 0))

    def testCordyrCompleteEarnsLowReputationThroughTheActualPetrineOutcomeWithoutReusingRewards(self):
        from unittest.mock import patch
        from tests.test_baldurs_gate_city_content import CityModel

        class SourcePrefixCompleted(Exception):
            pass

        for outcome_key in ("complete", "ordinary"):
            with self.subTest(outcome=outcome_key):
                model = CityModel()
                model.player.addQuest("cityQuinnDaggerQuest")
                model.game_map.setStringProperty("plugin_cityQuest_quinnDagger", "active")
                petrine = model.actor("Petrine", "AR0200")
                cordyr = model.actor("Cordyr", "AR1213", sourceCreature="CORDYR")
                cat = model.actor("Angel the Cat", "AR0005", sourceCreature="CATP", sourceActor="AR0005#actor2")
                ring = model.item("RING16")
                events, deaths = [], []
                test = self

                class SourcePlanner:
                    quests = {row["id"]: row for row in routes.documents()["quests"]}
                    tamoko_refuse = False

                    def settle(self, key, outcome):
                        events.append((key, outcome))
                        owner = petrine if key == "petrineRing" else cordyr
                        dialog = model.dialog(owner)
                        test.assertTrue(dialog.acceptQuest(key))
                        if key == "petrineRing":
                            test.assertEqual("catKilled", outcome)
                            test.assertTrue(cat.isAlive())
                            test.assertTrue(model.dialog(cat).attack())
                            model.kill(cat)
                            deaths.append(cat)
                            test.assertEqual(8, model.game_map.getNumericProperty("plugin_cityReputation"))
                            dialog = model.dialog(petrine)
                            gold, xp = model.player.getGold(), model.player.getNumericProperty("exp")
                            test.assertTrue(dialog.questPetrineRingCatKilled())
                            test.assertEqual(7, model.game_map.getNumericProperty("plugin_cityReputation"))
                            test.assertEqual(
                                (gold, xp), (model.player.getGold(), model.player.getNumericProperty("exp"))
                            )
                            test.assertIn(ring, model.player.items)
                            test.assertNotIn(ring, petrine.items)
                            test.assertFalse(dialog.questPetrineRingCatKilled())
                            test.assertEqual(7, model.game_map.getNumericProperty("plugin_cityReputation"))
                            return owner.getName(), self.quests[key]["outcomes"][1]
                        test.assertEqual("cordyrSirines", key)
                        test.assertEqual("active", model.game_map.getStringProperty("plugin_cityQuest_cordyrSirines"))
                        test.assertFalse(dialog.canQuestOutcome(key, outcome))
                        ticks = model.game_map.getNumericProperty("plugin_cityTicks")
                        test.assertTrue(dialog.excursionSilKill())
                        test.assertTrue(model.game_map.getBoolProperty("plugin_cityFlag_excursionSilResolved"))
                        test.assertEqual(ticks + 2400, model.game_map.getNumericProperty("plugin_cityTicks"))
                        test.assertTrue(dialog.canQuestOutcome(key, outcome))
                        code = "SCRL1F" if outcome == "complete" else "SCRL1H"
                        other_code = "SCRL1H" if outcome == "complete" else "SCRL1F"
                        scroll = next(
                            item for item in cordyr.items if item.getStringProperty("plugin_citySourceItem") == code
                        )
                        other_scroll = next(
                            item
                            for item in cordyr.items
                            if item.getStringProperty("plugin_citySourceItem") == other_code
                        )
                        gold, xp = model.player.getGold(), model.player.getNumericProperty("exp")
                        standing = model.game_map.getNumericProperty("plugin_cityStanding")
                        reputation = model.game_map.getNumericProperty("plugin_cityReputation")
                        test.assertEqual(7 if outcome == "complete" else 10, reputation)
                        test.assertTrue(dialog.performQuestOutcome(key, outcome))
                        test.assertEqual(gold, model.player.getGold())
                        test.assertEqual(
                            xp + (1000 if outcome == "complete" else 0), model.player.getNumericProperty("exp")
                        )
                        delta = int(outcome == "complete")
                        test.assertEqual(standing + delta, model.game_map.getNumericProperty("plugin_cityStanding"))
                        test.assertEqual(reputation + delta, model.game_map.getNumericProperty("plugin_cityReputation"))
                        test.assertIn(scroll, model.player.items)
                        test.assertNotIn(scroll, cordyr.items)
                        test.assertIn(other_scroll, cordyr.items)
                        test.assertNotIn(other_scroll, model.player.items)
                        test.assertIn(ring, model.player.items)
                        test.assertNotIn(ring, petrine.items)
                        snapshot = (
                            model.player.getGold(),
                            model.player.getNumericProperty("exp"),
                            model.game_map.getNumericProperty("plugin_cityStanding"),
                            model.game_map.getNumericProperty("plugin_cityReputation"),
                            tuple(model.player.items),
                            tuple(cordyr.items),
                            tuple(petrine.items),
                        )
                        test.assertFalse(dialog.performQuestOutcome(key, outcome))
                        test.assertEqual(
                            snapshot,
                            (
                                model.player.getGold(),
                                model.player.getNumericProperty("exp"),
                                model.game_map.getNumericProperty("plugin_cityStanding"),
                                model.game_map.getNumericProperty("plugin_cityReputation"),
                                tuple(model.player.items),
                                tuple(cordyr.items),
                                tuple(petrine.items),
                            ),
                        )
                        raise SourcePrefixCompleted()

                with (
                    patch.object(routes, "start"),
                    patch.object(routes, "QuestRoute", return_value=SourcePlanner()),
                    self.assertRaises(SourcePrefixCompleted),
                ):
                    routes.questRoute(object(), "cordyrSirines", outcome_key)
                self.assertEqual([cat] if outcome_key == "complete" else [], deaths)
                self.assertEqual(
                    (
                        [("petrineRing", "catKilled"), ("cordyrSirines", "complete")]
                        if outcome_key == "complete"
                        else [("cordyrSirines", "ordinary")]
                    ),
                    events,
                )
                completed = {quest.getTypeId() for quest in model.player.getCompletedQuests()}
                self.assertEqual(
                    (
                        {"cityPetrineRingQuest", "cityCordyrSirinesQuest"}
                        if outcome_key == "complete"
                        else {"cityCordyrSirinesQuest"}
                    ),
                    completed,
                )
                test.assertEqual("active", model.game_map.getStringProperty("plugin_cityQuest_quinnDagger"))
                test.assertIn("cityQuinnDaggerQuest", {quest.getTypeId() for quest in model.player.getQuests()})
                test.assertEqual("", model.game_map.getStringProperty("plugin_cityQuest_bherenCat"))

    def testPlannerAppliesPalaceAdmissionOnlyToTheNorthernStreetEntrance(self):
        data = routes.documents()
        links = [row for row in data["geometry"]["connections"] if row["to"] == "AR0108"]
        expected = {"AR0200#region13": False, "AR0109#region2": True, "AR0109#region4": True, "AR0111#region1": True}
        driver = mock.Mock(test=self)
        driver.flag.return_value = False

        def verify_links(origin, source, destination, connections, allowed, *args, **kwargs):
            actual = {data["config"][row["object"]]["properties"]["sourceRegion"]: allowed(row) for row in links}
            self.assertEqual(expected, actual)
            return ()

        with (
            mock.patch.object(routes, "currentArea", return_value="AR0108"),
            mock.patch.object(routes, "cityTravelPath", side_effect=verify_links),
            mock.patch.object(routes, "resources", return_value=(0, 0, Counter())),
        ):
            for phase in (5, 7):
                with self.subTest(phase=phase):
                    driver.number.return_value = phase
                    routes.travel(driver, "AR0108", movement_cells=(set(), set()))

    def testSameDistrictTargetTravelUsesTheAuditedReachableSewerReentry(self):
        from unittest.mock import patch

        data = routes.documents()
        geometry, config = data["geometry"], data["config"]
        walkable, portals = routes.cityMovementCells()
        origin, target = (186, 51, 0), (161, 51, 0)

        def allowed(link):
            properties = config[link["object"]]["properties"]
            return (
                properties.get("phaseMin", 5) <= 5 <= properties.get("phaseMax", 7)
                and not properties.get("requiredFlag")
                and properties.get("sourceRegion") != "AR0200#region13"
            )

        args = (origin, "AR0300", "AR0300", geometry["connections"], allowed, geometry["atlas"], walkable, portals)
        self.assertEqual((), routes.cityTravelPath(*args), "Area-only callers must retain their existing behavior")
        with self.assertRaisesRegex(AssertionError, "No portal-safe city approach"):
            routes.cityApproachPath(origin, target, geometry["atlas"]["AR0300"]["bounds"], walkable, portals)
        with patch.object(routes, "cityApproachParents", wraps=routes.cityApproachParents) as visits:
            chosen = routes.cityTravelPath(*args, target=target)
        self.assertEqual(["cityAr0300Portal12", "cityAr0226Portal5"], [row["object"] for row in chosen])
        state_bound = 1 + len({(row["to"], tuple(row["target"])) for row in geometry["connections"]})
        self.assertLessEqual(visits.call_count, state_bound)
        states = [(tuple(call.args[0]), tuple(call.args[1])) for call in visits.call_args_list]
        self.assertEqual(len(states), len(set(states)), "The existing search must not revisit an arrival state")
        point = origin
        for link in chosen:
            properties = config[link["object"]]["properties"]
            self.assertTrue(allowed(link))
            self.assertFalse(properties.get("locked", False))
            self.assertTrue(properties.get("sourceRegion"))
            local = routes.cityApproachPath(
                point, link["origin"], geometry["atlas"][link["from"]]["bounds"], walkable, portals
            )
            self.assertEqual(tuple(link["origin"]), local[-1])
            self.assertFalse(set(local[:-1]) & portals)
            for before, after in zip((point,) + local, local):
                self.assertEqual(1, sum(abs(a - b) for a, b in zip(before, after)))
            point = tuple(link["target"])
        final = routes.cityApproachPath(point, target, geometry["atlas"]["AR0300"]["bounds"], walkable, portals)
        self.assertEqual(target, final[-1])
        self.assertFalse(set(final) & portals)

    def testTargetTravelRejectsBlockedReentriesAndExhaustsCyclesWithinArrivalStates(self):
        from unittest.mock import patch

        atlas = {"A": {"bounds": [0, 0, 0, 4, 1]}, "B": {"bounds": [6, 0, 0, 2, 1]}}
        walkable = frozenset({(0, 0, 0), (1, 0, 0), (3, 0, 0), (6, 0, 0), (7, 0, 0)})
        portals = frozenset({(1, 0, 0), (7, 0, 0)})
        links = [
            {"object": "exit", "from": "A", "to": "B", "origin": [1, 0, 0], "target": [6, 0, 0]},
            {"object": "return", "from": "B", "to": "A", "origin": [7, 0, 0], "target": [3, 0, 0]},
            {"object": "cycle", "from": "B", "to": "B", "origin": [7, 0, 0], "target": [6, 0, 0]},
        ]
        args = ((0, 0, 0), "A", "A", links, lambda _link: True, atlas, walkable, portals)
        self.assertEqual((), routes.cityTravelPath(*args))
        chosen = routes.cityTravelPath(*args, target=(3, 0, 0))
        self.assertEqual(["exit", "return"], [row["object"] for row in chosen])
        for blocked in ("phase", "flag", "wrongArrival"):
            with self.subTest(blocked=blocked):
                changed = [dict(row) for row in links]
                returning = changed[1]
                if blocked == "phase":
                    returning["phaseMin"] = 7
                elif blocked == "flag":
                    returning["requiredFlag"] = "unearnedAccess"
                else:
                    returning["target"] = [0, 0, 0]
                calls = []

                def allowed(link):
                    calls.append(link["object"])
                    return link.get("phaseMin", 5) <= 5 and not link.get("requiredFlag")

                with patch.object(routes, "cityApproachParents", wraps=routes.cityApproachParents) as visits:
                    with self.assertRaisesRegex(AssertionError, "No currently permitted source route"):
                        routes.cityTravelPath(
                            (0, 0, 0), "A", "A", changed, allowed, atlas, walkable, portals, target=(3, 0, 0)
                        )
                self.assertEqual([row["object"] for row in changed], calls)
                bound = 1 + len({(row["to"], tuple(row["target"])) for row in changed})
                self.assertLessEqual(visits.call_count, bound)

    def testCityContactAndTravelForwardTheActualTargetWithoutChangingAreaOnlyCalls(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch

        name, target = "cityAr0153Actor3", (161, 51, 0)
        for present in (True, False):
            with self.subTest(present=present):
                actor = {"__handle__": "sameActualNarlen"} if present else None
                driver = SimpleNamespace(object=Mock(return_value=actor), coords=Mock(return_value=target))
                planner = routes.QuestRoute(driver)
                with (
                    patch.object(routes, "currentArea", return_value="AR0300"),
                    patch.object(routes, "travel") as travel,
                    patch.object(routes, "contactCityObject") as contact,
                ):
                    planner.contact(name)
                travel.assert_called_once_with(
                    driver, "AR0300" if present else "AR0153", target=target if present else None
                )
                contact.assert_called_once_with(driver, name)
        driver = SimpleNamespace(test=self, number=lambda _key: 5, flag=lambda _key: False, coords=lambda: (186, 51, 0))
        for point in (None, target):
            with self.subTest(target=point):
                with (
                    patch.object(routes, "currentArea", return_value="AR0300"),
                    patch.object(routes, "cityTravelPath", return_value=()) as path,
                ):
                    routes.travel(driver, "AR0300", target=point)
                self.assertEqual({"target": point}, path.call_args.kwargs)

    def testBherenLowStandingRouteReportsTheSameCatToPetrineBeforeClaimingItsCloak(self):
        from unittest.mock import patch
        from tests.test_baldurs_gate_city_content import CityModel

        class SourcePrefixCompleted(Exception):
            pass

        for outcome_key in ("complete", "lowStanding"):
            with self.subTest(outcome=outcome_key):
                model = CityModel()
                model.player.addQuest("cityQuinnDaggerQuest")
                model.game_map.setStringProperty("plugin_cityQuest_quinnDagger", "active")
                petrine = model.actor("Petrine", "AR0200")
                bheren = model.actor("Bheren", "AR0004", sourceCreature="BHEREN")
                cat = model.actor("Angel the Cat", "AR0005", sourceCreature="CATP", sourceActor="AR0005#actor2")
                events = []
                combats = []
                test = self

                class SourcePlanner:
                    quests = {row["id"]: row for row in routes.documents()["quests"]}

                    def settle(self, key, outcome):
                        events.append((key, outcome))
                        owner = petrine if key == "petrineRing" else bheren
                        dialog = model.dialog(owner)
                        test.assertTrue(dialog.acceptQuest(key))
                        if cat.isAlive():
                            test.assertEqual(10, model.game_map.getNumericProperty("plugin_cityReputation"))
                            test.assertTrue(model.dialog(cat).attack())
                            model.kill(cat)
                            combats.append(cat)
                            test.assertEqual(8, model.game_map.getNumericProperty("plugin_cityReputation"))
                        dialog = model.dialog(owner)
                        if key == "petrineRing":
                            test.assertEqual("catKilled", outcome)
                            test.assertEqual([cat], combats)
                            gold, xp = model.player.getGold(), model.player.getNumericProperty("exp")
                            test.assertTrue(dialog.questPetrineRingCatKilled())
                            test.assertEqual(7, model.game_map.getNumericProperty("plugin_cityReputation"))
                            test.assertEqual(
                                (gold, xp), (model.player.getGold(), model.player.getNumericProperty("exp"))
                            )
                            return owner.getName(), self.quests[key]["outcomes"][1]
                        test.assertEqual("bherenCat", key)
                        test.assertTrue(dialog.canQuestOutcome(key, outcome))
                        cloak = next(
                            item for item in bheren.items if item.getStringProperty("plugin_citySourceItem") == "CLCK01"
                        )
                        gold, xp = model.player.getGold(), model.player.getNumericProperty("exp")
                        test.assertTrue(dialog.performQuestOutcome(key, outcome))
                        test.assertEqual(gold, model.player.getGold())
                        test.assertEqual(
                            xp + (400 if outcome == "complete" else 0), model.player.getNumericProperty("exp")
                        )
                        if outcome == "lowStanding":
                            test.assertIn(cloak, model.player.items)
                            test.assertNotIn(cloak, bheren.items)
                        else:
                            test.assertNotIn(cloak, model.player.items)
                            test.assertIn(cloak, bheren.items)
                        before = (
                            model.player.getGold(),
                            model.player.getNumericProperty("exp"),
                            tuple(model.player.items),
                        )
                        test.assertFalse(dialog.performQuestOutcome(key, outcome))
                        test.assertEqual(
                            before,
                            (model.player.getGold(), model.player.getNumericProperty("exp"), tuple(model.player.items)),
                        )
                        raise SourcePrefixCompleted()

                planner = SourcePlanner()
                with (
                    patch.object(routes, "start"),
                    patch.object(routes, "QuestRoute", return_value=planner),
                    self.assertRaises(SourcePrefixCompleted),
                ):
                    routes.questRoute(object(), "bherenCat", outcome_key)
                self.assertEqual([cat], combats, "The same recorded cat death must not be fought again")
                self.assertEqual(
                    (
                        [("petrineRing", "catKilled"), ("bherenCat", "lowStanding")]
                        if outcome_key == "lowStanding"
                        else [("bherenCat", "complete")]
                    ),
                    events,
                )
                completed = {quest.getTypeId() for quest in model.player.getCompletedQuests()}
                self.assertEqual(
                    (
                        {"cityPetrineRingQuest", "cityBherenCatQuest"}
                        if outcome_key == "lowStanding"
                        else {"cityBherenCatQuest"}
                    ),
                    completed,
                )
                self.assertEqual("active", model.game_map.getStringProperty("plugin_cityQuest_quinnDagger"))
                self.assertIn("cityQuinnDaggerQuest", {quest.getTypeId() for quest in model.player.getQuests()})

    def testJalanthaQuestAcceptanceRequestsTheActualPaidAudienceAfterItsPrerequisite(self):
        from types import SimpleNamespace
        from tests.test_baldurs_gate_city_content import CityCreature, CityModel

        def exercise(gold, prepaid=False):
            model = CityModel()
            model.player.addGold(gold - model.player.getGold())
            config = routes.documents()["config"]
            priest = "cityAr0609Actor1"
            jalantha = "cityAr0609ScriptActorJalant"
            lothander = next(
                name
                for name, entry in config.items()
                if entry.get("class") in routes.ACTOR_CLASSES and entry["properties"].get("label") == "Lothander"
            )
            for name in (priest, lothander):
                properties = {key: config[name]["properties"][key] for key in ("label", "sourceArea", "sourceCreature")}
                model.game_map.addObject(CityCreature(model, name, **properties))
            model.resources[jalantha] = {
                "class": "CCreature",
                "properties": {
                    key: config[jalantha]["properties"][key]
                    for key in ("label", "sourceArea", "sourceCreature", "sourceSpawnFact")
                },
            }
            definition = next(
                row
                for row in decodeCityData(config["cityClock"]["properties"]["actorDefinitions"])
                if row["id"] == jalantha
            )
            self.assertEqual("jalanthaSummoned", definition["requiresFlag"])
            self.assertEqual("JALANT", definition["sourceCreature"])
            model.clock.setStringProperty("actorDefinitions", json.dumps([definition]))
            events = []

            def objectByName(name, required=True):
                actor = model.game_map.getObjectByName(name)
                if required:
                    self.assertIsNotNone(actor, name)
                return actor

            def contact(name):
                events.append(("contact", name))
                actor = objectByName(name)
                model.player.moveTo(*vars(actor.getCoords()).values())

            def choose(dialog_name, action):
                name = dialog_name.removesuffix("Dialog")
                self.assertEqual(("contact", name), events[-1])
                events.append(("choose", name, action))
                if action == "requestJalanthaAudience":
                    self.assertEqual("active", model.game_map.getStringProperty("plugin_cityQuest_marekPoison"))
                return getattr(model.dialog(objectByName(name)), action)()

            driver = SimpleNamespace(
                test=self,
                player=model.player,
                game_map=model.game_map,
                object=objectByName,
                string=model.game_map.getStringProperty,
                number=model.game_map.getNumericProperty,
                flag=model.game_map.getBoolProperty,
                call=lambda owner, method, *args: getattr(owner, method)(*args),
                gold=model.player.getGold,
                choose=choose,
                questNames=lambda: [quest.getTypeId() for quest in model.player.getQuests()],
            )
            planner = routes.QuestRoute(driver)
            planner.contact = contact
            if prepaid:
                model.game_map.setStringProperty("plugin_cityQuest_marekPoison", "active")
                contact(priest)
                self.assertTrue(choose(priest + "Dialog", "requestJalanthaAudience"))
                events.clear()
            original_conditions = planner.conditions

            def conditions(value):
                events.append(("conditions", value))
                return original_conditions(value)

            planner.conditions = conditions
            before = model.player.getGold()
            if gold < 50:
                with self.assertRaises(AssertionError):
                    planner.accept("jalanthaBook")
                self.assertEqual(before, model.player.getGold())
                self.assertFalse(model.game_map.getBoolProperty("plugin_cityFlag_jalanthaSummoned"))
                self.assertIsNone(model.game_map.getObjectByName(jalantha))
                self.assertEqual("", model.game_map.getStringProperty("plugin_cityQuest_jalanthaBook"))
            else:
                planner.accept("jalanthaBook")
                actual = objectByName(jalantha)
                self.assertEqual("JALANT", actual.getStringProperty("sourceCreature"))
                self.assertEqual("AR0609", actual.getStringProperty("sourceArea"))
                self.assertEqual(before - (0 if prepaid else 50), model.player.getGold())
                self.assertEqual("active", model.game_map.getStringProperty("plugin_cityQuest_jalanthaBook"))
                snapshot = list(events)
                planner.accept("jalanthaBook")
                self.assertEqual(snapshot, events)
                self.assertIs(actual, objectByName(jalantha))
                self.assertEqual(before - (0 if prepaid else 50), model.player.getGold())
            self.assertEqual(("conditions", {"questStages": {"marekPoison": "active"}}), events[0])
            requests = [entry for entry in events if entry[:2] == ("choose", priest)]
            self.assertEqual([] if prepaid else [("choose", priest, "requestJalanthaAudience")], requests)
            if not prepaid:
                self.assertLess(
                    events.index(("choose", lothander, "acceptMarekPoison")),
                    events.index(("choose", priest, "requestJalanthaAudience")),
                )
            if gold >= 50:
                self.assertEqual(("choose", jalantha, "acceptJalanthaBook"), events[-1])

        for gold, prepaid in ((100, False), (50, False), (49, False), (100, True)):
            with self.subTest(gold=gold, prepaid=prepaid):
                exercise(gold, prepaid)

    def book08McpExports(self):
        tree = ast.parse((ROOT / "mcp.py").read_text(encoding="utf-8"))
        names = {}
        for node in tree.body:
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id in {
                        "MCP_ALLOWED_HANDLE_METHODS",
                        "MCP_ALLOWED_EXPORTS",
                    }:
                        names[target.id] = ast.literal_eval(node.value)
        self.assertEqual({"MCP_ALLOWED_HANDLE_METHODS", "MCP_ALLOWED_EXPORTS"}, set(names))
        return names

    def testBook08PublicRouteUsesOnlyActuallyExportedMcpHandleAndModuleMethods(self):
        import inspect

        exports = self.book08McpExports()
        methods = exports["MCP_ALLOWED_HANDLE_METHODS"]
        base = methods["CGameObject"]
        item = base | methods.get("CMapObject", set()) | methods.get("CItem", set())
        creature = base | methods.get("CMapObject", set()) | methods["CCreature"]
        self.assertNotIn("isDisposable", item, "An unexported disposal hook cannot serve as a public MCP assertion")
        for name in ("book08StatsSnapshot", "book08DisabledSnapshot", "book08DisabledUse"):
            with self.subTest(function=name):
                tree = ast.parse(inspect.getsource(getattr(routes, name)))
                for node in ast.walk(tree):
                    if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                        continue
                    if node.func.attr == "properties":
                        self.assertIn("jsonify", exports["MCP_ALLOWED_EXPORTS"])
                    if node.func.attr != "call":
                        continue
                    self.assertGreaterEqual(len(node.args), 2)
                    self.assertIsInstance(node.args[1], ast.Constant)
                    method = node.args[1].value
                    owner = node.args[0]
                    if isinstance(owner, ast.Name) and owner.id in {"book", "item", "carried"}:
                        allowed = item
                    elif isinstance(owner, ast.Name) and owner.id in {"base", "clock"}:
                        allowed = base
                    else:
                        allowed = creature
                    self.assertIn(
                        method, allowed, ("Public MCP method is not exported for this receiver", name, method)
                    )

    def testBook08ItemDoubleRejectsUnexportedHooksLikeTheRealMcpServer(self):
        driver = self.book08DisabledDriver()
        with self.assertRaisesRegex(AssertionError, "MCP item method is not exported"):
            driver.call(driver.book, "isDisposable")
        self.assertFalse(driver.call(driver.book, "getBoolProperty", "plugin_cityBook08Consumed"))

    def book08DisabledDriver(self, mutation=None):
        """Native-shaped source double; only the registered MCP route can provide gameplay evidence."""
        from copy import deepcopy

        test = self
        methods = self.book08McpExports()["MCP_ALLOWED_HANDLE_METHODS"]
        item_methods = methods["CGameObject"] | methods.get("CMapObject", set()) | methods.get("CItem", set())

        class Driver:
            game_map, player = "map", "player"
            gold_value, base_int, composed_int, other_stat = 1000, 7, 9, 10

            def __init__(self):
                self.test, self.events, self.saves, self.records, self.uses = test, [], [], [], 0
                self.flags = {
                    "plugin_cityBook08NativeConversionEnabled": False,
                    "plugin_cityPoisonSourceEnabled": False,
                }
                if mutation in self.flags:
                    self.flags[mutation] = True
                self.book = {
                    "__handle__": "original-book",
                    "name": "native-chanthalas-book3",
                    "code": "BOOK08",
                    "type": "cityItemBook08",
                    "quantity": 1,
                    "charges": [0, 0, 0],
                    "consumed": False,
                    "unidentified": True,
                    "stolen": False,
                }
                if mutation == "wrongType":
                    self.book["type"] = "cityOtherItem"
                self.gear = {
                    "__handle__": "gear",
                    "name": "native-helmet",
                    "code": "",
                    "type": "CHelmet",
                    "quantity": 1,
                }
                self.owner_items = [] if mutation == "missingBook" else [self.book]
                self.player_items = [self.gear]
                self.equipment = {"2": self.gear}
                self.source_state = {}
                self.gui_enabled, self.native_popup, self.use_gui_states = False, False, []

            def startMap(self, map_name):
                test.assertEqual("baldursGate", map_name)
                self.events.append(("start", map_name))

            def flag(self, key):
                return key == "plugin_cityInitialized"

            def number(self, key):
                return {
                    "plugin_cityStartingGoldGrant": 1000,
                    "plugin_cityStartingExpGrant": 10000,
                    "plugin_cityPhase": 5,
                    "plugin_cityStanding": 0,
                    "plugin_cityCrimes": 0,
                }[key]

            def properties(self, stats):
                result = {
                    key: 0
                    for key in (
                        "strength",
                        "agility",
                        "stamina",
                        "intelligence",
                        "armor",
                        "block",
                        "dmgMin",
                        "dmgMax",
                        "attack",
                        "hit",
                        "crit",
                        "fireResist",
                        "frostResist",
                        "normalResist",
                        "thunderResist",
                        "shadowResist",
                        "damage",
                    )
                }
                result.update(
                    strength=self.other_stat,
                    intelligence=self.base_int if stats == "base" else self.composed_int,
                    mainStat="agility",
                )
                return result

            def gold(self):
                return self.gold_value

            def object(self, name, **_kwargs):
                test.assertIn(name, ("cityClock", "cityAr0132Actor1"))
                return name

            def contact(self, name):
                test.assertEqual("cityAr0132Actor1", name)
                self.events.append(("contact", name))

            def call(self, owner, method, *args):
                if isinstance(owner, dict):
                    test.assertIn(method, item_methods, "MCP item method is not exported")
                if method == "getItems":
                    return list(self.player_items if owner == self.player else self.owner_items)
                if method == "getEquipped":
                    return self.equipment
                if method == "getObjectProperty":
                    test.assertEqual("baseStats", args[0])
                    return "base"
                if method == "getStats":
                    return "composed"
                if method == "getName":
                    return owner["name"]
                if method == "getType":
                    return "CItem" if mutation == "wrongNativeType" else "BaldursGateUnderstandingTome"
                if method == "getTypeId":
                    return owner["type"]
                if method == "getBoolProperty":
                    key = args[0]
                    if owner == "cityClock":
                        return self.flags[key]
                    if key == "plugin_cityUnavoidableDetection":
                        return mutation == "unavoidableDetection"
                    if key in {"plugin_cityUnstealable", "plugin_cityUndroppable"}:
                        return mutation == "unstealable" and key == "plugin_cityUnstealable"
                    return owner[
                        {
                            "plugin_cityBook08Consumed": "consumed",
                            "plugin_cityUnidentified": "unidentified",
                            "plugin_cityStolen": "stolen",
                        }[key]
                    ]
                if method == "getNumericProperty":
                    key = args[0]
                    if key == "exp":
                        return 10000
                    if key == "agility":
                        return 15 if mutation == "lowAgility" else 18
                    if key == "plugin_cityTheftAgility":
                        return 16
                    if key == "intelligence":
                        return self.base_int if owner == "base" else self.composed_int
                    return owner["quantity"]
                if method == "getStringProperty":
                    key = args[0]
                    if key == "sourceCreature":
                        return "CHANTH"
                    if key == "plugin_citySourceItem":
                        return owner["code"]
                    if key == "plugin_cityCharges":
                        return json.dumps(owner["charges"])
                    if key == "plugin_cityPoisonSourceState":
                        return json.dumps(self.source_state)
                    if key == "plugin_cityHistory":
                        return json.dumps({"aldeth": "unspecified", "tenya": "unspecified", "eldoth": "unspecified"})
                if method == "useItem":
                    test.assertEqual(self.player, owner)
                    test.assertTrue(
                        any(item is args[0] for item in self.player_items),
                        "The native use needs the current owned instance",
                    )
                    self.use_gui_states.append(self.gui_enabled)
                    self.uses += 1
                    self.events.append(("useItem", args[0]["__handle__"]))
                    if mutation == "defaultScrollPopup":
                        self.native_popup = self.gui_enabled
                    elif mutation == "baseMutation":
                        self.base_int += 1
                    elif mutation == "composedMutation":
                        self.composed_int += 1
                    elif mutation == "otherStatMutation":
                        self.other_stat += 1
                    elif mutation == "chargesMutation":
                        self.book["charges"] = [1, 0, 0]
                    elif mutation == "quantityMutation":
                        self.book["quantity"] = 2
                    elif mutation == "consumedMutation":
                        self.book["consumed"] = True
                    elif mutation == "receiptMutation":
                        self.source_state = {"receipts": {"book08Use:" + self.book["name"]: {"status": "complete"}}}
                    elif mutation == "goldMutation":
                        self.gold_value += 1
                    elif mutation == "equipmentMutation":
                        self.equipment = {}
                    elif mutation == "duplicateMutation":
                        duplicate = deepcopy(self.book)
                        duplicate.update(name="cloned-tome", __handle__="clone")
                        self.player_items.append(duplicate)
                    elif mutation == "flagMutation":
                        self.flags["plugin_cityBook08NativeConversionEnabled"] = True
                    return None
                raise AssertionError((owner, method, args))

            def chooseUi(self, dialog, action, *, selected_id):
                test.assertEqual([("start", "baldursGate"), ("contact", "cityAr0132Actor1")], self.events)
                test.assertEqual(
                    ("cityAr0132Actor1Dialog", "pickPocket", self.book["name"]), (dialog, action, selected_id)
                )
                self.events.append(("chooseUi", action, selected_id))
                transferred = self.book
                if mutation == "clonedTransfer":
                    transferred = deepcopy(self.book)
                    transferred["__handle__"] = "cloned-transfer"
                self.owner_items.remove(self.book)
                self.player_items.append(transferred)
                transferred["stolen"] = True
                return {"nativeOptionSeq": 12, "kind": "nativeChoice", "action": action}

            def questNames(self, completed=False):
                return [] if completed else ["cityOptionalQuest"]

            def enableIsolatedGui(self):
                self.gui_enabled = True
                return "current-reloaded-native-gui"

            def nativePanel(self, panel_type, *, required):
                test.assertFalse(required)
                return (
                    "default-native-text-panel"
                    if self.gui_enabled and self.native_popup and panel_type == "CGameTextPanel"
                    else None
                )

            def saveAndReload(self, label):
                self.saves.append(label)
                self.gui_enabled, self.native_popup = False, False
                # Rebind the carried native item as a real save/reload does; stale handles must never drive use.
                old = self.book
                self.book = deepcopy(old)
                self.book["__handle__"] = "reloaded-book-" + str(len(self.saves))
                self.player_items = [self.book if item is old else item for item in self.player_items]
                if mutation == "reloadMutation" and len(self.saves) == 2:
                    self.base_int += 1

            def pump(self):
                self.events.append(("pump",))

            def record(self, record, **_kwargs):
                self.records.append(record)

            def check(self, branch, condition, **evidence):
                test.assertTrue(condition)
                self.records.append({"branch": branch, **evidence})

        return Driver()

    def runBook08DisabledModel(self, mutation=None):
        from types import SimpleNamespace
        from unittest.mock import patch

        callback = getattr(routes, "book08DisabledUse", None)
        self.assertTrue(callable(callback), "An actual public native route is required for disabled Book08 use")
        driver = self.book08DisabledDriver(mutation)
        with (
            patch.object(routes, "QuestRoute", lambda _driver: SimpleNamespace(contact=driver.contact)),
            patch.object(routes, "currentArea", return_value="AR0132"),
        ):
            callback(driver)
        return driver

    def testBook08DisabledUseHasOnlyItsRealPublicDenialBranchAndKeepsPositiveHolds(self):
        cases = [case for case in routes.CASES if case.id == "baldurs-gate-book08-disabled-use"]
        self.assertEqual(1, len(cases), "Book08 needs its own public MCP case")
        case = cases[0]
        self.assertEqual(("Assasin",), case.classes)
        self.assertEqual("wandererRace", case.race)
        self.assertTrue(case.isolated_gui)
        self.assertEqual(("baldursGate.book08.disabledUseNoMutation",), case.branches)
        self.assertEqual(300, case.duration_seconds)
        callback = "res/maps/baldursGate/script.py:BaldursGateUnderstandingTome.onUse"
        self.assertEqual(case.branches, routes.SOURCE_BRANCHES.get(callback))
        self.assertNotIn(callback, routes.DEFENSIVE_SOURCE_BRANCHES)
        self.assertEqual(
            ("successfulUse", "handInBeforeUse", "useBeforeHandIn", "originalParity"), routes.BOOK08_PENDING_OUTCOMES
        )
        ledger = json.loads((ROOT / "tests/fixtures/baldurs_gate_city_ledger.json").read_text())
        books = [row for row in ledger["entries"] if row["id"].startswith("BOOK08")]
        self.assertTrue(books)
        self.assertTrue(all(row["implementation"]["status"] in {"partial", "planned"} for row in books))
        self.assertFalse(ledger["acceptanceReady"])
        self.assertFalse(ledger["originalParityEstablished"])

    def testBook08DisabledRouteUsesOriginalOwnershipNativeChoiceAndFourPersistedNoOps(self):
        driver = self.runBook08DisabledModel()
        self.assertEqual(4, driver.uses)
        self.assertEqual(["city-book08-disabled-before-use", "city-book08-disabled-after-use"], driver.saves)
        use_handles = [row[1] for row in driver.events if row[0] == "useItem"]
        self.assertEqual(["reloaded-book-1"] * 2 + ["reloaded-book-2"] * 2, use_handles)
        witness = driver.records[-1]
        self.assertEqual("baldursGate.book08.disabledUseNoMutation", witness["branch"])
        self.assertFalse(witness["sourceFlagsEnabled"])
        self.assertEqual(routes.BOOK08_PENDING_OUTCOMES, witness["pendingOutcomes"])
        self.assertEqual((7, 9, 1000), (driver.base_int, driver.composed_int, driver.gold_value))
        self.assertEqual({}, driver.source_state)

    def testBook08DisabledRouteRejectsEnabledFlagsWithoutSelectingOrUsingAnything(self):
        self.assertTrue(
            callable(getattr(routes, "book08DisabledUse", None)),
            "The public route must exist before rejection coverage can pass",
        )
        for flag in ("plugin_cityBook08NativeConversionEnabled", "plugin_cityPoisonSourceEnabled"):
            with self.subTest(flag=flag), self.assertRaises(AssertionError):
                self.runBook08DisabledModel(flag)

    def testBook08DisabledRouteRejectsMissingWrongUnstealableOrClonedSourcePossessions(self):
        self.assertTrue(
            callable(getattr(routes, "book08DisabledUse", None)),
            "The public route must exist before rejection coverage can pass",
        )
        for mutation in (
            "missingBook",
            "wrongType",
            "wrongNativeType",
            "unstealable",
            "lowAgility",
            "unavoidableDetection",
            "clonedTransfer",
        ):
            with self.subTest(mutation=mutation), self.assertRaises(AssertionError):
                self.runBook08DisabledModel(mutation)

    def testBook08DisabledRouteRejectsStatChargeOwnershipReceiptOrResourceMutations(self):
        self.assertTrue(
            callable(getattr(routes, "book08DisabledUse", None)),
            "The public route must exist before rejection coverage can pass",
        )
        for mutation in (
            "baseMutation",
            "composedMutation",
            "otherStatMutation",
            "chargesMutation",
            "quantityMutation",
            "consumedMutation",
            "receiptMutation",
            "goldMutation",
            "equipmentMutation",
            "duplicateMutation",
            "flagMutation",
            "reloadMutation",
        ):
            with self.subTest(mutation=mutation), self.assertRaises(AssertionError):
                self.runBook08DisabledModel(mutation)

    def testBook08DisabledPublicRouteCannotActivateFlagsCreateItemsOrCallPrivateHooks(self):
        callback = getattr(routes, "book08DisabledUse", None)
        self.assertTrue(callable(callback), "The route must exist before its native action surface can be reviewed")
        import inspect

        text = inspect.getsource(callback)
        tree = ast.parse(text)
        self.assertIn("QuestRoute(d).contact", text)
        self.assertIn("d.chooseUi", text)
        self.assertIn('d.call(d.player, "useItem", carried)', text)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                self.assertNotIn(
                    node.func.attr,
                    {
                        "moveTo",
                        "setBoolProperty",
                        "setNumericProperty",
                        "addItem",
                        "createObject",
                        "onUse",
                        "poisonUseUnderstandingTome",
                    },
                )
                if node.func.attr == "call" and len(node.args) >= 2 and isinstance(node.args[1], ast.Constant):
                    self.assertNotIn(
                        node.args[1].value,
                        {
                            "setBoolProperty",
                            "setNumericProperty",
                            "addItem",
                            "createObject",
                            "onUse",
                            "poisonUseUnderstandingTome",
                        },
                    )

    def testBook08DisabledUseRequiresReloadedNativeGuiAndRejectsDefaultScrollPopup(self):
        self.assertTrue(callable(getattr(routes, "book08DisabledUse", None)), "The actual native route must exist")
        driver = self.runBook08DisabledModel()
        self.assertEqual([True] * 4, driver.use_gui_states, "Each use must retain the real reloaded GUI")
        with self.assertRaisesRegex(AssertionError, "default native scroll text"):
            self.runBook08DisabledModel("defaultScrollPopup")

    def testInterludeMappingsSeparateUnavailableOffersFromSuccessfulReturn(self):
        prefix = "res/maps/baldursGate/script.py:BaldursGateDialog."
        for predicate in ("canCityInterlude", "canReturnFromInterlude"):
            self.assertEqual(
                ("baldursGate.interlude.earlyReturnRefused",), routes.SOURCE_BRANCHES.get(prefix + predicate)
            )
        for action in ("cityInterlude", "returnFromInterlude"):
            self.assertEqual(
                ("baldursGate.quest.cythandriaDiary.complete",), routes.SOURCE_BRANCHES.get(prefix + action)
            )
        positive = [case for case in routes.CASES if "baldursGate.quest.cythandriaDiary.complete" in case.branches]
        self.assertEqual(1, len(positive), "Successful return needs its existing positive registered quest plan")
        quest = next(row for row in routes.documents()["quests"] if row["id"] == "cythandriaDiary")
        self.assertEqual(7, quest["phase"], "The positive plan must actually request the later city visit")
        history = {
            case.id: case
            for case in routes.CASES
            if case.id in {"baldurs-gate-history-helped", "baldurs-gate-history-killed"}
        }
        self.assertEqual(2, len(history))
        self.assertTrue(all(case.isolated_gui for case in history.values()))
        self.assertTrue(all("baldursGate.interlude.earlyReturnRefused" in case.branches for case in history.values()))

    def testPositiveInterludePlanSettlesPrerequisitesThenChoosesBothAuthoredActions(self):
        from types import SimpleNamespace

        events = []
        phase = [5]

        def choose(dialog, action):
            events.append(("choose", dialog, action))
            if action == "returnFromInterlude":
                phase[0] = 7

        planner = routes.QuestRoute.__new__(routes.QuestRoute)
        planner.d = SimpleNamespace(test=self, number=lambda _key: phase[0], choose=choose)
        planner.settle = lambda key, choice: events.append(("settle", key, choice))
        planner.contact = lambda actor: events.append(("contact", actor))
        planner.ensurePhase(7)
        self.assertEqual(
            [
                ("settle", "eltanIronThrone", "complete"),
                ("contact", "cityStart"),
                ("choose", "cityStartDialog", "cityInterlude"),
                ("choose", "cityStartDialog", "returnFromInterlude"),
            ],
            events,
        )
        self.assertEqual(7, phase[0])
        planner.ensurePhase(7)
        self.assertEqual(4, len(events), "An existing later visit must not replay departure")

    def historyUiDriver(self, mutation=None):
        """A paged native-API double; this is source regression evidence only."""
        from tempfile import TemporaryDirectory

        home = TemporaryDirectory()
        self.addCleanup(home.cleanup)
        test = self

        class Driver:
            game, game_map, player = "game", "map", "player"
            trace_path = Path(home.name) / "native.jsonl"
            _combat_trace_seq = 0
            position = (207, 85, 0)
            history = None
            frozen = False
            panel_open = False
            focused = -1
            page = 0

            def __init__(self):
                self.test = test
                self.history, self.records, self.choices, self.moves, self.saves = {}, [], [], [], []
                self.trace_path.write_text("", encoding="utf-8")
                actions = [
                    "historyAldethHelped",
                    "historyAldethKilled",
                    "historyTenyaHelped",
                    "historyTenyaKilled",
                    "cityInterlude",
                    "returnFromInterlude",
                    "historyEldothAbsent",
                    "finishHistoryChoices",
                    "",
                ]
                self.rows = []
                for number, action in enumerate(actions):
                    row = {"number": number, "action": action, "text": "Reply " + (action or "Leave")}
                    condition = {
                        "cityInterlude": "canCityInterlude",
                        "returnFromInterlude": "canReturnFromInterlude",
                        "finishHistoryChoices": "canFinishHistoryChoices",
                    }.get(action)
                    if condition:
                        row["condition"] = condition
                    self.rows.append(row)

            def available(self):
                return [
                    row
                    for row in self.rows
                    if not row.get("condition") or self.condition("cityStartDialog", row["condition"])
                ]

            def condition(self, _dialog_id, method):
                if method == "canFinishHistoryChoices":
                    return not self.frozen
                return mutation == "unearnedOffer" and method == "canCityInterlude"

            def apply(self, action):
                self.choices.append(action)
                if action.startswith("history"):
                    key = next(key for key in ("aldeth", "tenya", "eldoth") if key in action.lower())
                    if not self.frozen and key not in self.history:
                        self.history[key] = next(
                            value for value in ("helped", "killed", "absent") if value in action.lower()
                        )
                elif action == "finishHistoryChoices":
                    self.frozen = True
                    for key in ("aldeth", "tenya", "eldoth"):
                        self.history.setdefault(key, "unspecified")

            def call(self, owner, method, *args):
                if method == "createObject":
                    return "dialog"
                if method == "invokeCondition":
                    return self.condition("cityStartDialog", args[0])
                if method == "getGuiHandler":
                    return "handler"
                if method == "openDialog":
                    self.panel_open, self.focused, self.page = True, -1, 0
                    return "panel"
                if method == "getObjectProperty":
                    return "dialog"
                if method == "getTypeId":
                    return "cityStartDialog"
                if method == "getChildren":
                    indexes = list(range(self.page, min(self.page + 2, len(self.available()))))
                    if mutation == "missingPage":
                        indexes = [index for index in indexes if index != len(self.available()) - 1]
                    if mutation == "foreignButton":
                        indexes.append(len(self.available()))
                    return indexes
                if method == "getType":
                    return "CButton"
                if method == "getParent":
                    return "gui" if self.panel_open else None
                if method == "getStringProperty" and isinstance(owner, int):
                    if args[0] == "click":
                        return "chooseReply" + str(owner)
                    row = self.available()[owner]
                    return str(owner + 1) + "  " + ("wrong native text" if mutation == "wrongText" else row["text"])
                if method == "keyboardEvent":
                    key = args[-1]
                    if key == 1073741905:
                        self.focused = min(self.focused + 1, len(self.available()) - 1)
                        if not self.page <= self.focused < self.page + 2:
                            self.page = self.focused
                    elif key == 13:
                        row = self.available()[self.focused]
                        record = {
                            "seq": len(self.choices) + 1,
                            "event": "dialog_option_selected",
                            "dialog": {"typeId": "cityStartDialog"},
                            "stateId": "ENTRY",
                            "action": row["action"],
                            "optionNumber": row["number"],
                        }
                        if mutation == "wrongNumber":
                            record["optionNumber"] += 1
                        if mutation != "missingTrace":
                            with self.trace_path.open("a", encoding="utf-8") as stream:
                                stream.write(json.dumps(record) + "\n")
                        self.apply(row["action"])
                    elif key == 27:
                        self.panel_open = False
                    return True
                if method == "getItems":
                    return []
                if method == "getNumericProperty":
                    return 10000
                if method == "getStringProperty":
                    data = self.history if args[0] == "plugin_cityHistory" else {"history": self.history}
                    return json.dumps(data)
                raise AssertionError((owner, method, args))

            def _dialogStates(self, _dialog_id):
                return {"ENTRY": {"options": [{"properties": row} for row in self.rows]}}

            def enableIsolatedGui(self):
                return "gui"

            def nativePanel(self, _type_name, *, required=True):
                panel = "panel" if self.panel_open else None
                if required:
                    test.assertIsNotNone(panel)
                return panel

            def assertNativeCombatOutcomes(self):
                if self.trace_path.read_text():
                    self._combat_trace_seq = json.loads(self.trace_path.read_text().splitlines()[-1])["seq"]

            def pump(self):
                pass

            def record(self, record, **_kwargs):
                self.records.append(record)

            def startMap(self, _name):
                pass

            def flag(self, key):
                return self.frozen if key == "plugin_cityHistoryFrozen" else key == "plugin_cityInitialized"

            def number(self, key):
                return {
                    "plugin_cityStartingGoldGrant": 1000,
                    "plugin_cityStartingExpGrant": 10000,
                    "plugin_cityPhase": 5,
                }[key]

            def coords(self):
                return self.position

            def navigateTo(self, _name):
                self.position = (207, 85, 0)
                self.moves.append(self.position)

            def canStep(self, _point):
                return True

            def navigateCoords(self, point, *, limit):
                self.position = point
                self.moves.append(point)

            def gold(self):
                return 1000

            def choose(self, _dialog_id, action):
                test.assertNotIn(action, ("cityInterlude", "returnFromInterlude"), "Cannot select an unoffered reply")
                self.apply(action)

            def saveAndReload(self, label):
                self.saves.append((label, dict(self.history), self.frozen))

            def check(self, branch, condition, **evidence):
                test.assertTrue(condition)
                self.records.append({"branch": branch, **evidence})

        return Driver()

    def requireHistoryUiHelper(self):
        helper = getattr(routes, "historyDialogUi", None)
        self.assertTrue(callable(helper), "History routes must inspect the actual native filtered replies")
        return helper

    def testHistoryNativeInspectionVisitsAllFilteredPagesWithoutSelectingHiddenOffers(self):
        driver = self.historyUiDriver()
        witness = self.requireHistoryUiHelper()(driver)
        self.assertEqual("nativeUnofferedHistoryInspection", witness["kind"])
        self.assertEqual(7, len(witness["replies"]))
        self.assertEqual([], driver.choices)
        self.assertFalse(driver.panel_open)
        self.assertFalse({"cityInterlude", "returnFromInterlude"} & {row["action"] for row in witness["replies"]})

    def testHistoryNativeSelectionUsesFilteredIndexButOriginalResourceNumber(self):
        driver = self.historyUiDriver()
        witness = self.requireHistoryUiHelper()(driver, "finishHistoryChoices")
        self.assertEqual(["finishHistoryChoices"], driver.choices)
        self.assertEqual(1, witness["nativeOptionSeq"])
        self.assertEqual({"aldeth": "unspecified", "tenya": "unspecified", "eldoth": "unspecified"}, driver.history)
        self.assertFalse(driver.panel_open)

    def testHistoryNativeInspectionRejectsForeignRepliesWrongTextAndMissingPages(self):
        helper = self.requireHistoryUiHelper()
        for mutation in ("foreignButton", "wrongText", "missingPage", "unearnedOffer"):
            with self.subTest(mutation=mutation), self.assertRaises(AssertionError):
                helper(self.historyUiDriver(mutation))

    def testHistoryNativeChoiceRequiresTheExactActualInputReceipt(self):
        helper = self.requireHistoryUiHelper()
        for mutation in ("missingTrace", "wrongNumber"):
            with self.subTest(mutation=mutation), self.assertRaises(AssertionError):
                helper(self.historyUiDriver(mutation), "finishHistoryChoices")

    def testHistoryRoutePreservesFreezeDefaultsAndUsesNativeChoicesAfterRealMovement(self):
        from unittest.mock import patch

        for outcome in ("Helped", "Killed"):
            with self.subTest(outcome=outcome):
                driver = self.historyUiDriver()
                with patch.object(routes, "cityMovementCells", return_value=(frozenset({(208, 85, 0)}), frozenset())):
                    routes.history(driver, outcome)
                expected = {"aldeth": outcome.lower(), "tenya": outcome.lower(), "eldoth": "unspecified"}
                self.assertEqual(expected, driver.history)
                self.assertEqual(expected, driver.saves[0][1])
                self.assertTrue(driver.saves[0][2])
                self.assertIn((208, 85, 0), driver.moves)
                self.assertEqual((207, 85, 0), driver.moves[-1])
                selected = [
                    row["nativeHistoryUi"]
                    for row in driver.records
                    if row.get("nativeHistoryUi", {}).get("kind") == "nativeHistoryChoice"
                ]
                self.assertEqual(6, len(selected), "Every history choice needs its actual native callback receipt")
                early_return = next(
                    row for row in driver.records if row.get("branch") == "baldursGate.interlude.earlyReturnRefused"
                )
                self.assertEqual("unavailable-unoffered", early_return["outcome"])
                self.assertTrue(early_return["nativeInspection"])

    def testHistoryRoutesDeclareIsolatedGuiPreserveClassesAndBudgets(self):
        selected = {case.id: case for case in routes.CASES if case.id.startswith("baldurs-gate-history-")}
        self.assertEqual({"baldurs-gate-history-helped", "baldurs-gate-history-killed"}, set(selected))
        for identity, class_id in (
            ("baldurs-gate-history-helped", "Wayfarer"),
            ("baldurs-gate-history-killed", "Inquisitor"),
        ):
            with self.subTest(route=identity):
                case = selected[identity]
                self.assertTrue(case.isolated_gui, "Native history panels require the declared isolated GUI route")
                self.assertEqual((class_id,), case.classes)
                self.assertEqual(90, case.duration_seconds)
                self.assertIn("baldursGate.interlude.earlyReturnRefused", case.branches)

    def jalanthaAudienceModel(self):
        from types import SimpleNamespace

        from tests.test_baldurs_gate_city_content import CityModel

        model = CityModel()
        data = routes.documents()
        names = ("cityAr0300Actor28", "cityAr0609Actor1", "cityAr0609ScriptActorJalant")
        for name in names:
            model.resources[name] = data["config"][name]
        for name in names[:2]:
            model.game_map.addObject(model.createObject(name))
        definitions = decodeCityData(data["config"]["cityClock"]["properties"]["actorDefinitions"])
        model.clock.setStringProperty(
            "actorDefinitions", json.dumps([row for row in definitions if row["id"] == names[2]])
        )
        choices, contacts = [], []

        def choose(dialog_id, action):
            actor = model.game_map.getObjectByName(dialog_id.removesuffix("Dialog"))
            self.assertIsNotNone(actor, "The route must choose on an actual placed actor")
            choices.append((actor.getName(), action))
            definition = data["config"][dialog_id]["properties"]
            self.assertEqual(actor.getName(), definition["actorId"])
            dialog = model.createObject("BaldursGateDialog")
            dialog.setStringProperty("actorId", actor.getName())
            entry = next(row["properties"] for row in definition["states"] if row["properties"]["stateId"] == "ENTRY")
            visible = [
                row["properties"]
                for row in entry["options"]
                if not row["properties"].get("condition") or getattr(dialog, row["properties"]["condition"])()
            ]
            self.assertEqual(1, sum(row.get("action") == action for row in visible), (dialog_id, action))
            self.assertTrue(getattr(dialog, action)(), (actor.getName(), action))

        driver = SimpleNamespace(
            test=self,
            player=model.player,
            game_map=model.game_map,
            object=lambda name, required=False: model.game_map.getObjectByName(name),
            call=lambda owner, method, *args: getattr(owner, method)(*args),
            string=model.game_map.getStringProperty,
            number=model.game_map.getNumericProperty,
            flag=model.game_map.getBoolProperty,
            gold=model.player.getGold,
            questNames=lambda: [quest.getTypeId() for quest in model.player.getQuests()],
            choose=choose,
        )
        planner = routes.QuestRoute(driver)

        def contact(name):
            actor = model.game_map.getObjectByName(name)
            self.assertIsNotNone(actor)
            contacts.append(name)
            model.dialog(actor)  # Model contact only; real routes still use authored travel and movement.

        planner.contact = contact
        return model, driver, planner, choices, contacts

    def testJalanthaQuestRouteRequestsPaidAudienceBeforeResolvingItsScriptedGiver(self):
        model, driver, planner, choices, contacts = self.jalanthaAudienceModel()
        self.assertIsNone(driver.object("cityAr0609ScriptActorJalant"))
        planner.accept("jalanthaBook")
        self.assertEqual(
            [
                ("cityAr0300Actor28", "acceptMarekPoison"),
                ("cityAr0609Actor1", "requestJalanthaAudience"),
                ("cityAr0609ScriptActorJalant", "acceptJalanthaBook"),
            ],
            choices,
        )
        self.assertEqual([actor for actor, _ in choices], contacts)
        self.assertEqual(50, driver.gold())
        self.assertTrue(driver.flag("plugin_cityFlag_jalanthaSummoned"))
        actual = driver.object("cityAr0609ScriptActorJalant")
        self.assertEqual("JALANT", actual.getStringProperty("sourceCreature"))
        self.assertEqual("AR0609", actual.getStringProperty("sourceArea"))
        self.assertEqual("PUMBERL.DLG#spawn0", actual.getStringProperty("sourceSpawnFact"))
        self.assertEqual((195, 74, 3), tuple(vars(actual.getCoords()).values()))
        self.assertEqual("active", routes.state(driver, "marekPoison"))
        self.assertEqual("active", routes.state(driver, "jalanthaBook"))
        self.assertEqual([actual.getName()], decodeCityData(model.clock.getStringProperty("plugin_citySpawnedActors")))

    def testJalanthaQuestRouteReusesAnAudienceWithoutAnotherChargeOrActor(self):
        model, driver, planner, choices, _contacts = self.jalanthaAudienceModel()
        planner.contact("cityAr0609Actor1")
        driver.choose("cityAr0609Actor1Dialog", "requestJalanthaAudience")
        actual = driver.object("cityAr0609ScriptActorJalant")
        choices.clear()
        planner.accept("jalanthaBook")
        planner.accept("jalanthaBook")
        self.assertEqual(50, driver.gold())
        self.assertIs(actual, driver.object(actual.getName()))
        self.assertEqual(
            [("cityAr0300Actor28", "acceptMarekPoison"), (actual.getName(), "acceptJalanthaBook")], choices
        )
        self.assertEqual([actual.getName()], decodeCityData(model.clock.getStringProperty("plugin_citySpawnedActors")))
        self.assertEqual(1, driver.questNames().count("cityJalanthaBookQuest"))

    def testJalanthaQuestRouteDoesNotBypassAudienceRefusalOrResurrectMissingGiver(self):
        for refusal in ("poor", "wrongPriest", "missingAfterAudience"):
            with self.subTest(refusal=refusal):
                model, driver, planner, choices, _contacts = self.jalanthaAudienceModel()
                if refusal == "poor":
                    model.player.addGold(-51)
                elif refusal == "wrongPriest":
                    driver.object("cityAr0609Actor1").setStringProperty("sourceCreature", "PUMBER2")
                else:
                    planner.contact("cityAr0609Actor1")
                    driver.choose("cityAr0609Actor1Dialog", "requestJalanthaAudience")
                    model.game_map.removeObject(driver.object("cityAr0609ScriptActorJalant"))
                before = driver.gold()
                with self.assertRaises(AssertionError):
                    planner.accept("jalanthaBook")
                self.assertEqual(before, driver.gold())
                self.assertEqual("notStarted", routes.state(driver, "jalanthaBook"))
                self.assertNotIn("cityJalanthaBookQuest", driver.questNames())
                self.assertIsNone(driver.object("cityAr0609ScriptActorJalant"))
                self.assertNotIn(("cityAr0609ScriptActorJalant", "acceptJalanthaBook"), choices)

    def testOtherQuestAcceptanceDoesNotRequestOrChargeForJalanthaAudience(self):
        _model, driver, planner, choices, _contacts = self.jalanthaAudienceModel()
        planner.accept("marekPoison")
        self.assertEqual([("cityAr0300Actor28", "acceptMarekPoison")], choices)
        self.assertEqual(100, driver.gold())
        self.assertFalse(driver.flag("plugin_cityFlag_jalanthaSummoned"))
        self.assertIsNone(driver.object("cityAr0609ScriptActorJalant"))

    def testComponentAwarePlanningHasBoundedExpansionAndCellWork(self):
        geometry = routes.documents()["geometry"]
        walkable, portals = routes.cityMovementCells()
        approach = routes.cityApproachParents
        work = {"expansions": 0, "cells": 0}

        def counted(*args):
            work["expansions"] += 1
            self.assertLessEqual(work["expansions"], 40, "Fixed Lothander planner expansion budget")
            result = approach(*args)
            work["cells"] += len(result)
            self.assertLessEqual(work["cells"], 20000, "Fixed Lothander planner reachable-cell budget")
            return result

        with mock.patch.object(routes, "cityApproachParents", side_effect=counted):
            path = routes.cityTravelPath(
                (156, 35, 0),
                "AR0300",
                "AR0300",
                geometry["connections"],
                lambda _link: True,
                geometry["atlas"],
                walkable,
                portals,
                destination_point=(183, 48, 0),
            )
        self.assertEqual(["cityAr0300Portal11", "cityAr0226Portal12"], [link["object"] for link in path])
        self.assertEqual({"expansions": 34, "cells": 18210}, work)

    def testUnreachableComponentCycleStopsAtDistinctArrivalBudget(self):
        atlas = {"A": {"bounds": [0, 0, 0, 4, 1]}, "B": {"bounds": [6, 0, 0, 2, 1]}}
        cells = frozenset({(0, 0, 0), (1, 0, 0), (3, 0, 0), (6, 0, 0), (7, 0, 0)})
        portals = frozenset({(1, 0, 0), (7, 0, 0)})
        links = [
            {"object": "out", "from": "A", "to": "B", "origin": [1, 0, 0], "target": [6, 0, 0]},
            {"object": "back", "from": "B", "to": "A", "origin": [7, 0, 0], "target": [0, 0, 0]},
        ]
        approach, visits = routes.cityApproachParents, []

        def counted(*args):
            visits.append(tuple(args[0]))
            self.assertLessEqual(len(visits), 2, "Repeated arrival must not expand the cyclic route again")
            return approach(*args)

        with mock.patch.object(routes, "cityApproachParents", side_effect=counted):
            with self.assertRaisesRegex(AssertionError, "No currently permitted source route"):
                routes.cityTravelPath(
                    (0, 0, 0), "A", "A", links, lambda _link: True, atlas, cells, portals, destination_point=(3, 0, 0)
                )
        self.assertEqual([(0, 0, 0), (6, 0, 0)], visits)

    def testLothanderContactNeedsTheAuthoredReturnToItsOwnStreetComponent(self):
        geometry = routes.documents()["geometry"]
        walkable, portals = routes.cityMovementCells()
        origin, target = (156, 35, 0), (183, 48, 0)
        bounds = geometry["atlas"]["AR0300"]["bounds"]
        self.assertIn(origin, walkable)
        self.assertIn(target, walkable)
        with self.assertRaisesRegex(AssertionError, "No portal-safe city approach"):
            routes.cityApproachPath(origin, target, bounds, walkable, portals)
        route = routes.cityTravelPath(
            origin,
            "AR0300",
            "AR0300",
            geometry["connections"],
            lambda _link: True,
            geometry["atlas"],
            walkable,
            portals,
            destination_point=target,
        )
        self.assertEqual(["cityAr0300Portal11", "cityAr0226Portal12"], [link["object"] for link in route])
        self.assertEqual((187, 38, 0), tuple(route[-1]["target"]))
        path = routes.cityApproachPath(tuple(route[-1]["target"]), target, bounds, walkable, portals)
        self.assertEqual(14, len(path))
        self.assertEqual(target, path[-1])
        self.assertFalse(set(path[:-1]) & portals)
        self.assertEqual(
            (),
            routes.cityTravelPath(
                origin,
                "AR0300",
                "AR0300",
                geometry["connections"],
                lambda _link: True,
                geometry["atlas"],
                walkable,
                portals,
            ),
        )

    def testTargetComponentPlannerCannotInventLinksPermissionsOrArrivals(self):
        atlas = {"A": {"bounds": [0, 0, 0, 4, 1]}, "B": {"bounds": [6, 0, 0, 2, 1]}}
        cells = frozenset({(0, 0, 0), (1, 0, 0), (3, 0, 0), (6, 0, 0), (7, 0, 0)})
        portals = frozenset({(1, 0, 0), (7, 0, 0)})
        links = [
            {"object": "out", "from": "A", "to": "B", "origin": [1, 0, 0], "target": [6, 0, 0]},
            {"object": "back", "from": "B", "to": "A", "origin": [7, 0, 0], "target": [3, 0, 0]},
        ]
        for mutation in (None, "denied", "missing", "wrongArrival", "notWalkable"):
            with self.subTest(mutation=mutation):
                candidate = links[:-1] if mutation == "missing" else links
                if mutation == "wrongArrival":
                    candidate = [links[0], dict(links[1], target=[0, 0, 0])]
                target = (2, 0, 0) if mutation == "notWalkable" else (3, 0, 0)

                def plan():
                    return routes.cityTravelPath(
                        (0, 0, 0),
                        "A",
                        "A",
                        candidate,
                        lambda link: mutation != "denied" or link["object"] != "back",
                        atlas,
                        cells,
                        portals,
                        destination_point=target,
                    )

                if mutation:
                    with self.assertRaisesRegex(AssertionError, "No currently permitted source route"):
                        plan()
                else:
                    self.assertEqual(["out", "back"], [link["object"] for link in plan()])

    def testContactUsesActualSourcePortalsBeforeOrdinaryNativeContactAndRejectsActorReplacement(self):
        from types import SimpleNamespace

        geometry = routes.documents()["geometry"]
        walkable, portals = routes.cityMovementCells()
        links = {tuple(link["origin"]): link for link in geometry["connections"]}
        by_name = {link["object"]: link for link in geometry["connections"]}
        name, target = "cityAr0300Actor28", (183, 48, 0)
        for mutation in (None, "actorReplaced", "wrongArrival", "budget"):
            with self.subTest(mutation=mutation):
                actor = {"__handle__": "same-lothander"}
                driver = SimpleNamespace(test=self, turns=0, position=(156, 35, 0), transitions=[], contacts=[])
                driver.coords = lambda owner=None: (
                    target
                    if isinstance(owner, dict)
                    else tuple(by_name[owner]["origin"]) if owner is not None else driver.position
                )
                driver.object = lambda key, required=True: actor if key == name else key
                driver.number, driver.flag = lambda _key: 5, lambda _key: False
                driver.string = lambda _key: routes.currentArea(driver)

                def call(owner, method, key):
                    if method == "getNumericProperty" and key in ("targetX", "targetY", "targetZ"):
                        return by_name[owner]["target"]["XYZ".index(key[-1])]
                    self.assertEqual(("getBoolProperty", "locked"), (method, key))
                    return False

                def navigate(point, *, limit):
                    point = tuple(point)
                    self.assertGreater(limit, 0)
                    self.assertEqual(1, sum(abs(a - b) for a, b in zip(driver.position, point)))
                    self.assertIn(point, walkable)
                    driver.position = point
                    driver.turns += 10000 if mutation == "budget" else 1
                    if point in links:
                        link = links[point]
                        driver.transitions.append(link["object"])
                        driver.position = tuple(link["target"])
                        if mutation == "actorReplaced":
                            actor["__handle__"] = "different-lothander"
                        if mutation == "wrongArrival":
                            driver.position = (156, 35, 0)

                def contact(key, *, after_tick, can_depart):
                    self.assertEqual(name, key)
                    self.assertEqual(["cityAr0300Portal11", "cityAr0226Portal12"], driver.transitions)
                    self.assertEqual(1, sum(abs(a - b) for a, b in zip(driver.position, target)))
                    self.assertTrue(can_depart(driver.position))
                    self.assertFalse(any(can_depart(portal) for portal in portals))
                    self.assertFalse(can_depart((-1, -1, 0)))
                    after_tick()
                    driver.contacts.append(key)

                driver.call, driver.navigateCoords, driver.navigateTo = call, navigate, contact
                if mutation:
                    with self.assertRaisesRegex(
                        AssertionError, "City contact identity changed|Actual portal arrival|City approach turn budget"
                    ):
                        routes.contactCityObject(driver, name)
                    self.assertEqual([], driver.contacts)
                else:
                    routes.contactCityObject(driver, name)
                    self.assertEqual([name], driver.contacts)
                    self.assertGreater(driver.turns, 14)

    def eldothSnapshotDriver(self, present=True, wrong_owner=False):
        from tests.gameplay_branch_driver import GameplayBranchDriver

        driver = GameplayBranchDriver.__new__(GameplayBranchDriver)
        driver.test = self
        driver.game_map, driver.player = object(), object()
        clock, actor = object(), object()
        history = {"eldoth": "joined" if present else "absent"}

        def call(owner, method, *args):
            if owner is driver.game_map:
                if method == "getObjectByName":
                    return clock if args[0] == "cityClock" else actor if present else None
                if method == "getBoolProperty":
                    return present and args[0] == "plugin_cityFlag_eldothJoined"
                if method == "getStringProperty":
                    return (
                        "city-json:" + json.dumps(history)
                        if args[0] == "plugin_cityHistory"
                        else "cityCampaignNpc16" if present else ""
                    )
            if owner is clock:
                if method == "getObjectProperty":
                    return object() if wrong_owner else actor if present else None
                if method == "getStringProperty":
                    return "city-json:" + json.dumps(["cityCampaignNpc16"] if present else [])
            if owner is driver.player:
                if method == "getItems":
                    return []
                if method == "getGold":
                    return 1000
                if method == "getNumericProperty":
                    return 1000 if args[0] == "gold" else 10000
            if owner is actor:
                values = {
                    "getHp": 14,
                    "getItems": [],
                    "getEquipped": {},
                    "getStringProperty": "cityParty",
                    "isPlayer": False,
                }
                if method in values:
                    return values[method]
            raise AssertionError(("Unexpected driver API call", method, args))

        driver.call = call
        return driver

    def testEldothSnapshotUsesActualDriverMapForPresentAndAbsentActors(self):
        for present in (False, True):
            with self.subTest(present=present):
                driver = self.eldothSnapshotDriver(present)
                snapshot = routes.eldothHistorySnapshot(driver)
                self.assertEqual("joined" if present else "absent", snapshot["history"]["eldoth"])
                self.assertEqual(present, snapshot["joined"])
                self.assertEqual(1000, snapshot["resources"][0])
                self.assertEqual(present, snapshot["actor"] is not None)

    def testEldothSnapshotRejectsAnUnownedRegisteredCompanion(self):
        with self.assertRaises(AssertionError):
            routes.eldothHistorySnapshot(self.eldothSnapshotDriver(wrong_owner=True))

    def testNortheastArrivalCannotReachItsWestExitEvenWithOtherPortalCellsAllowed(self):
        walkable, portals = routes.cityMovementCells()
        bounds = routes.documents()["geometry"]["atlas"]["AR0300"]["bounds"]
        origin, target = (186, 51, 0), (157, 35, 0)
        self.assertIn(origin, walkable)
        self.assertIn(target, walkable)
        for forbidden in (portals, frozenset()):
            with (
                self.subTest(portal_safety=bool(forbidden)),
                self.assertRaisesRegex(AssertionError, "No portal-safe city approach"),
            ):
                routes.cityApproachPath(origin, target, bounds, walkable, forbidden)

    def testCityTravelFromActualNortheastArrivalUsesReachableSourceBoundaries(self):
        driver, _optional_path = self.boundaryTravelDriver()
        driver.position = (186, 51, 0)
        geometry = routes.documents()["geometry"]
        old_route = routes.pathBetween("AR0300", "AR0200", geometry["connections"], lambda _link: True)
        self.assertEqual(["cityAr0300Boundary6"], [row["object"] for row in old_route])
        traversed = routes.travel(driver, "AR0200")
        self.assertEqual("cityAr0300Boundary7", driver.transitions[0])
        self.assertEqual("AR0200", routes.currentArea(driver))
        self.assertEqual(len(driver.transitions), len(traversed))
        self.assertGreater(len(driver.transitions), 1)
        self.assertTrue(all(name.startswith("cityAr") for name in driver.transitions))
        for name in driver.transitions:
            self.assertIn(name, {row["object"] for row in geometry["connections"]})

    def testComponentRouteCanReturnToAnotherStreetComponentButCannotInventAccessOrArrival(self):
        atlas = {
            "A": {"bounds": [0, 0, 0, 4, 2]},
            "B": {"bounds": [6, 0, 0, 2, 1]},
            "C": {"bounds": [10, 0, 0, 2, 1]},
        }
        walkable = frozenset({(0, 0, 0), (1, 0, 0), (3, 0, 0), (3, 1, 0), (6, 0, 0), (7, 0, 0), (10, 0, 0)})
        portals = frozenset({(1, 0, 0), (7, 0, 0), (3, 0, 0)})
        links = [
            {"object": "aToC", "from": "A", "to": "C", "origin": [3, 0, 0], "target": [10, 0, 0]},
            {"object": "aToB", "from": "A", "to": "B", "origin": [1, 0, 0], "target": [6, 0, 0]},
            {"object": "bToA", "from": "B", "to": "A", "origin": [7, 0, 0], "target": [3, 1, 0]},
        ]
        route = routes.cityTravelPath((0, 0, 0), "A", "C", links, lambda _link: True, atlas, walkable, portals)
        self.assertEqual(["aToB", "bToA", "aToC"], [row["object"] for row in route])
        for denied in ("aToB", "bToA", "aToC"):
            with (
                self.subTest(denied=denied),
                self.assertRaisesRegex(AssertionError, "No currently permitted source route"),
            ):
                routes.cityTravelPath(
                    (0, 0, 0), "A", "C", links, lambda link: link["object"] != denied, atlas, walkable, portals
                )
        wrong_arrival = [dict(row, target=[0, 0, 0]) if row["object"] == "bToA" else row for row in links]
        with self.assertRaisesRegex(AssertionError, "No currently permitted source route"):
            routes.cityTravelPath((0, 0, 0), "A", "C", wrong_arrival, lambda _link: True, atlas, walkable, portals)

    def testTravelRejectsChangedActualPortalDestinationsAndWrongArrivalCoordinates(self):
        for mutation in ("destination", "arrival"):
            with self.subTest(mutation=mutation):
                driver, _ = self.boundaryTravelDriver()
                if mutation == "destination":
                    original_call = driver.call
                    driver.call = lambda owner, method, key: original_call(owner, method, key) + int(key == "targetX")
                else:
                    original_move = driver.navigateCoords

                    def move(point, *, limit):
                        before = len(driver.transitions)
                        original_move(point, limit=limit)
                        if len(driver.transitions) > before:
                            driver.position = (driver.position[0] + 1, driver.position[1], driver.position[2])

                    driver.navigateCoords = move
                with self.assertRaisesRegex(
                    AssertionError, "Actual source destination|Actual source arrival coordinates"
                ):
                    routes.travel(driver, "AR0100")
                if mutation == "destination":
                    self.assertEqual([], driver.moves)

    def testNineWardTravelUsesRealArrivalComponentsAndCompulsoryPortalEntries(self):
        driver, _ = self.boundaryTravelDriver()
        driver.position = (186, 66, 0)
        for area_id in routes.WARDS:
            with self.subTest(destination=area_id):
                before = len(driver.transitions)
                traversed = routes.travel(driver, area_id)
                self.assertEqual(area_id, routes.currentArea(driver))
                self.assertEqual(len(traversed), len(driver.transitions) - before)
        self.assertLess(driver.turns, 20000)

    def testPortalApproachAvoidsUnselectedForcedEdgesButAllowsItsActualDestination(self):
        walkable, portals = routes.cityMovementCells()
        geometry = routes.documents()["geometry"]
        chosen = next(row for row in geometry["connections"] if row["object"] == "cityAr0200Boundary3")
        east = next(row for row in geometry["connections"] if row["object"] == "cityAr0200Boundary5")
        returning = next(row for row in geometry["connections"] if row["object"] == "cityAr0300Boundary6")
        origin, target = tuple(returning["target"]), tuple(chosen["origin"])
        self.assertEqual((144, 35, 0), origin)
        self.assertEqual((143, 35, 0), tuple(east["origin"]))
        self.assertEqual((80, 30, 0), target)
        path = routes.cityApproachPath(origin, target, geometry["atlas"]["AR0200"]["bounds"], walkable, portals)
        self.assertEqual(target, path[-1], "The selected source entrance remains the actual final step")
        self.assertNotIn(tuple(east["origin"]), path)
        self.assertFalse(set(path[:-1]) & portals)
        self.assertLessEqual(len(path), 404)
        for before, after in zip((origin,) + path, path):
            self.assertEqual(1, sum(abs(a - b) for a, b in zip(before, after)))
            self.assertIn(after, walkable)

    def testPortalApproachAllowsTheSelectedPortalAndRejectsRoutesThroughAnotherOne(self):
        cells = frozenset((x, 0, 0) for x in range(3))
        portals = frozenset({(1, 0, 0), (2, 0, 0)})
        self.assertEqual(((1, 0, 0),), routes.cityApproachPath((0, 0, 0), (1, 0, 0), [0, 0, 0, 3, 1], cells, portals))
        with self.assertRaisesRegex(AssertionError, "No portal-safe city approach"):
            routes.cityApproachPath((0, 0, 0), (2, 0, 0), [0, 0, 0, 3, 1], cells, portals)
        self.assertEqual(((0, 0, 0),), routes.cityApproachPath((1, 0, 0), (0, 0, 0), [0, 0, 0, 3, 1], cells, portals))

    def testOrdinaryCityApproachStaysInsideItsAreaAndFailsClosedWithoutWalkableAccess(self):
        cells = frozenset({(0, 0, 0), (0, 1, 0), (1, 1, 0), (2, 1, 0), (2, 0, 0)})
        path = routes.cityApproachPath((0, 0, 0), (2, 0, 0), [0, 0, 0, 3, 2], cells, frozenset())
        self.assertEqual(((0, 1, 0), (1, 1, 0), (2, 1, 0), (2, 0, 0)), path)
        self.assertEqual((), routes.cityApproachPath((0, 0, 0), (0, 0, 0), [0, 0, 0, 3, 2], cells, frozenset()))
        for target, bounds in (((1, 0, 0), [0, 0, 0, 3, 2]), ((2, 0, 0), [0, 0, 0, 2, 2])):
            with (
                self.subTest(target=target, bounds=bounds),
                self.assertRaisesRegex(AssertionError, "No portal-safe city approach"),
            ):
                routes.cityApproachPath((0, 0, 0), target, bounds, cells, frozenset())

    def boundaryTravelDriver(self):
        """Model optional navigation edges plus mandatory portal entry, without native gameplay credit."""
        from collections import defaultdict, deque
        from functools import lru_cache

        test, geometry = self, routes.documents()["geometry"]
        document = json.loads((ROOT / "res/maps/baldursGate/map.json").read_text(encoding="utf-8"))
        ground = next(
            layer
            for layer in document["layers"]
            if layer["type"] == "tilelayer" and layer["properties"]["level"] == "0"
        )
        tile_names = {
            tileset["firstgid"] + int(index): row["type"]
            for tileset in document["tilesets"]
            for index, row in tileset["tileproperties"].items()
        }
        tile_names[0] = ground["properties"]["default"]
        tile_recipes = json.loads((ROOT / "res/config/tiles.json").read_text(encoding="utf-8"))
        tile_recipes.update(routes.documents()["config"])
        cells = {
            (index % document["width"], index // document["width"], 0)
            for index, gid in enumerate(ground["data"])
            if tile_recipes[tile_names[gid]]["properties"]["canStep"]
        }
        links = {tuple(row["origin"]): row for row in geometry["connections"]}
        optional = defaultdict(list)
        for point, row in links.items():
            optional[point].append(tuple(row["target"]))

        @lru_cache(maxsize=None)
        def optionalPath(origin, target):
            pending, previous = deque([origin]), {origin: None}
            while pending:
                point = pending.popleft()
                if point == target:
                    result = []
                    while previous[point] is not None:
                        result.append(point)
                        point = previous[point]
                    return tuple(reversed(result))
                x, y, z = point
                for candidate in ((x - 1, y, z), (x + 1, y, z), (x, y - 1, z), (x, y + 1, z), *optional[point]):
                    if candidate in cells and candidate not in previous:
                        previous[candidate] = point
                        pending.append(candidate)
            raise AssertionError(("No modeled native route", origin, target))

        class Driver:
            def __init__(self):
                self.test, self.turns, self.position = test, 0, (144, 35, 0)
                self.moves, self.limits, self.transitions = [], [], []

            def coords(self, owner=None):
                if owner is None:
                    return self.position
                return tuple(next(row["origin"] for row in geometry["connections"] if row["object"] == owner))

            def object(self, name):
                return name

            def call(self, owner, method, key):
                if method == "getNumericProperty" and key in ("targetX", "targetY", "targetZ"):
                    link = next(row for row in geometry["connections"] if row["object"] == owner)
                    return link["target"]["XYZ".index(key[-1])]
                if method == "getBoolProperty" and key == "locked":
                    return False
                raise AssertionError((owner, method, key))

            def number(self, _key):
                return 5

            def flag(self, _key):
                return False

            def string(self, _key):
                return routes.currentArea(self)

            def canStep(self, point):
                return tuple(point) in cells

            def navigateCoords(self, point, *, limit=None):
                point = tuple(point)
                test.assertGreater(limit, 0)
                test.assertEqual(1, sum(abs(a - b) for a, b in zip(self.position, point)))
                test.assertIn(point, cells)
                self.moves.append((self.position, point))
                self.limits.append(limit)
                self.position, self.turns = point, self.turns + 1
                if point in links:
                    self.transitions.append(links[point]["object"])
                    self.position = tuple(links[point]["target"])

            def navigateTo(self, name):
                target = self.coords(name)
                budget = max(128, 4 * sum(abs(a - b) for a, b in zip(self.position, target)) + 128)
                for _ in range(budget):
                    if self.position == target:
                        return
                    self.navigateCoords(optionalPath(self.position, target)[0], limit=budget)
                    if self.transitions and self.transitions[-1] == name:
                        return
                raise AssertionError(("Authored route budget exhausted", name, budget, self.position))

        return Driver(), optionalPath

    def testCityTravelAvoidsTheActualEastBoundaryOscillationWithAdjacentNativeTargets(self):
        driver, optional_path = self.boundaryTravelDriver()
        self.assertEqual((143, 35, 0), optional_path((144, 35, 0), (80, 30, 0))[0])
        self.assertEqual((157, 35, 0), optional_path((156, 35, 0), (80, 30, 0))[0])
        traversed = routes.travel(driver, "AR0100")
        self.assertEqual(["WORLDMAP.WMP#cityLink3"], traversed)
        self.assertEqual(["cityAr0200Boundary3"], driver.transitions)
        self.assertEqual((67, 31, 0), driver.coords())
        self.assertEqual("AR0100", routes.currentArea(driver))
        self.assertLessEqual(driver.turns, 404)
        self.assertEqual(list(range(404, 404 - driver.turns, -1)), driver.limits)

    def testOrdinaryCityApproachRequiresActualArrivalsAndKeepsTheOriginalTurnBudget(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        cells = frozenset({(0, 0, 0), (1, 0, 0), (2, 0, 0), (0, 1, 0)})
        for mutation in (None, "intermediateArrival", "finalArrival", "budget"):
            with self.subTest(mutation=mutation):
                driver = SimpleNamespace(test=self, turns=0, position=(0, 0, 0), limits=[])
                driver.coords = lambda owner=None: (2, 0, 0) if owner else driver.position
                driver.object = lambda name: name

                def navigate(point, *, limit):
                    self.assertEqual(1, sum(abs(a - b) for a, b in zip(driver.position, point)))
                    driver.limits.append(limit)
                    driver.position = tuple(point)
                    driver.turns += 137 if mutation == "budget" else 1
                    if mutation == "intermediateArrival" or (mutation == "finalArrival" and point == (2, 0, 0)):
                        driver.position = (0, 1, 0)

                driver.navigateCoords = navigate
                with (
                    patch.object(routes, "cityMovementCells", return_value=(cells, frozenset())),
                    patch.object(
                        routes, "documents", return_value={"geometry": {"atlas": {"A": {"bounds": [0, 0, 0, 3, 2]}}}}
                    ),
                ):
                    if mutation:
                        with self.assertRaisesRegex(AssertionError, "City waypoint|City approach turn budget"):
                            routes.approachCityObject(driver, "ordinary")
                    else:
                        routes.approachCityObject(driver, "ordinary")
                        self.assertEqual((2, 0, 0), driver.position)
                        self.assertEqual([136, 135], driver.limits)
                        self.assertEqual(2, driver.turns)

    def testAuthoredEastToNortheastPortalRunsWithExactNativePluginBuiltins(self):
        from types import SimpleNamespace
        from unittest.mock import Mock

        from tests.test_baldurs_gate_city_content import CityModel

        model = CityModel()
        self.assertNotIn("next", model.namespace["__builtins__"])
        link = next(
            row for row in routes.documents()["geometry"]["connections"] if row["object"] == "cityAr0800Boundary15"
        )
        self.assertEqual(("AR0800", "AR0300"), (link["from"], link["to"]))
        portal = model.createObject("BaldursGatePortal")
        portal.setStringProperty("name", link["object"])
        portal.properties.update(routes.documents()["config"][link["object"]]["properties"])
        portal.moveTo(*link["origin"])
        model.game_map.addObject(portal)
        model.player.moveTo(*link["origin"])
        model.game_map.setStringProperty("activeSimulationRegion", link["from"])
        model.clock.applySchedules = Mock()
        self.assertTrue(portal.usable())
        self.assertEqual(tuple(link["target"]), tuple(vars(portal.target()).values()))
        portal.onEnter(SimpleNamespace(getCause=lambda: model.player))
        self.assertEqual(tuple(link["target"]), tuple(vars(model.player.getCoords()).values()))
        self.assertEqual(link["to"], model.game_map.getStringProperty("activeSimulationRegion"))
        self.assertIn(link["to"], routes.decodeCityData(model.game_map.getStringProperty("plugin_cityVisitedAreas")))
        self.assertEqual("", model.player.getStringProperty("plugin_cityPortalGuard"))
        model.clock.applySchedules.assert_called_once_with()

    def testNativeTradePlanRejectsWrongGoldAndDuplicatedSoldInstances(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch

        for mutation in (None, "incidentalLoot", "wrongPurchase", "wrongGold", "duplicate"):
            with self.subTest(mutation=mutation):
                state = {
                    "gold": 1000,
                    "hero": {},
                    "shop": {},
                    "checks": [],
                    "saves": [],
                    "selections": [],
                    "presented": False,
                }
                item = {
                    "name": "source-dart-instance",
                    "plugin_citySourceItem": "DART02",
                    "plugin_cityQuantity": 5,
                    "plugin_cityValue": 8,
                    "plugin_citySoldToStore": False,
                }
                driver = SimpleNamespace(
                    test=self,
                    player="hero",
                    gold=lambda: state["gold"],
                    object=lambda name: "clock" if name == "cityClock" else "shop",
                    saveAndReload=lambda label: state["saves"].append(label),
                    check=lambda branch, condition, **evidence: state["checks"].append(branch),
                )

                def call(owner, method, *args):
                    if method == "getItems":
                        return list(state[owner].values())
                    if method == "getName":
                        return owner["name"]
                    if method == "getNumericProperty":
                        return 10000 if owner == "hero" else owner.get(args[0], 0)
                    if method == "getBoolProperty":
                        return owner.get(args[0], False)
                    if method == "getStringProperty":
                        if owner == "clock":
                            return json.dumps({"STOBLACK": {"buy_markup": 50, "sell_markup": 200}})
                        return owner.get(args[0], "")
                    raise AssertionError((owner, method, args))

                def approach(name):
                    self.assertEqual("cityAr0153Actor5", name)
                    self.assertTrue(state["presented"], "Open the native interface before walking through the guild")
                    if mutation == "incidentalLoot":
                        state["gold"] += 1

                def choose(dialog, action, *, selected_id=None, immediate=False, page="ENTRY"):
                    self.assertEqual("cityAr0153Actor5Dialog", dialog)
                    state["selections"].append(action)
                    if action == "buyStoreStoblack1":
                        self.assertTrue(immediate)
                        self.assertEqual("stock0", page)
                        self.assertIsNone(selected_id)
                        state["gold"] -= 79 if mutation == "wrongPurchase" else 80
                        state["hero"][item["name"]] = item
                        return {"kind": "sourceModelOnly"}
                    self.assertFalse(immediate)
                    self.assertEqual("ENTRY", page)
                    self.assertEqual(item["name"], selected_id)
                    if action == "sell":
                        state["shop"][selected_id] = state["hero"].pop(selected_id)
                        item["plugin_citySoldToStore"] = True
                        state["gold"] += 21 if mutation == "wrongGold" else 20
                    else:
                        self.assertEqual("buyBack", action)
                        state["hero"][selected_id] = state["shop"][selected_id]
                        if mutation != "duplicate":
                            del state["shop"][selected_id]
                        item["plugin_citySoldToStore"] = False
                        state["gold"] -= 80
                    return {"kind": "sourceModelOnly"}

                driver.call, driver.chooseUi = call, choose
                driver.enableIsolatedGui = lambda: state.update(presented=True)
                driver.choose = Mock(side_effect=AssertionError("Trade must use the visible shop options"))
                with (
                    patch.object(routes, "start"),
                    patch.object(routes, "QuestRoute", return_value=SimpleNamespace(contact=approach)),
                ):
                    if mutation:
                        with self.assertRaises(AssertionError):
                            routes.tradeUi(driver)
                    else:
                        routes.tradeUi(driver)
                        self.assertEqual(["buyStoreStoblack1", "sell", "buyBack"], state["selections"])
                        self.assertEqual(860, state["gold"])
                        driver.choose.assert_not_called()
                        self.assertEqual(3, len(state["saves"]))
                        self.assertEqual(
                            ["baldursGate.trade.nativeSell", "baldursGate.trade.nativeBuyBack"], state["checks"]
                        )

    def testCompanionTransferRequiresPresentedRecruitmentAndTheSameRosterOwnerAcrossReloads(self):
        from types import SimpleNamespace

        name = "cityCampaignNpc13"
        for fault in (
            None,
            "earlyJoin",
            "changedKit",
            "orphan",
            "duplicate",
            "restoredItem",
            "lostAlly",
            "renamedType",
            "duplicateName",
            "healed",
            "readerChangedQuantity",
            "temporaryEquipmentLoss",
        ):
            with self.subTest(fault=fault):
                item = {"name": "backpackItem", "plugin_citySourceItem": "DART02", "plugin_cityQuantity": 3}
                hero = {"items": [], "affiliation": "ally"}
                actor = {"items": [item], "affiliation": "guest", "npc": True, "label": "Quayle"}
                equipped = {"rightHand": {"name": "retainedWeapon", "plugin_citySourceItem": "SW1H01"}}
                actor["equipped"] = equipped
                clock = {"plugin_cityRoster": "[]"}
                panels, saves, receipts = [], [], {}
                objects = {"cityClock": clock, name: actor}

                def call(owner, method, *args):
                    if method == "getItems":
                        return owner["items"]
                    if method == "getName":
                        return owner["name"]
                    if method == "isNpc":
                        return owner["npc"]
                    if method == "isPlayer":
                        return owner is hero
                    if method == "getHp":
                        return owner.get("hp", 17)
                    if method == "getTypeId":
                        return owner.get("typeId", "cityItemDart02")
                    if method == "getEquipped":
                        return owner.get("equipped", {})
                    self.assertIn(
                        method, {"getStringProperty", "getBoolProperty", "getNumericProperty", "getObjectProperty"}
                    )
                    return owner.get(args[0], 0)

                def select(dialog, action, **kwargs):
                    panels.append(action)
                    if action == "encounterQuayle":
                        self.assertEqual("cityStartDialog", dialog)
                        self.assertEqual("At Wyrm's Crossing", kwargs["reader_title"])
                        self.assertIn("Quayle", kwargs["reader_lines"][0])
                    else:
                        self.assertEqual(name + "Dialog", dialog)
                    if action == "recruit":
                        self.assertEqual({"immediate": True}, kwargs)
                        actor.update(affiliation="ally", npc=False, alwaysSimulate=True)
                        clock["plugin_cityRoster"] = json.dumps([name])
                        clock["plugin_cityCompanion_" + name] = actor
                    if action == "inspectCompanion":
                        self.assertCountEqual(["DART02 x3", "SW1H01 x1"], kwargs["reader_lines"])
                        if fault == "readerChangedQuantity":
                            item["plugin_cityQuantity"] = 4
                    if action == "takeCompanionItem":
                        self.assertEqual(item["name"], kwargs["selected_id"])
                        item["plugin_cityQuantity"] = 3
                        hero["items"].append(actor["items"].pop())
                        if fault == "temporaryEquipmentLoss":
                            actor["equipped"] = {}
                    return {"action": action}

                def reload(label):
                    saves.append(label)
                    if label == "city-before-native-recruitment":
                        if fault == "earlyJoin":
                            clock["plugin_cityRoster"] = json.dumps([name])
                        if fault == "changedKit":
                            actor["items"].append({"name": "unexpected"})
                    if label == "city-before-companion-inventory" and fault == "orphan":
                        clock["plugin_cityCompanion_" + name] = None
                    if label == "city-after-companion-item-transfer":
                        actor["equipped"] = equipped
                        if fault == "renamedType":
                            item["typeId"] = "cityItemDart03"
                        if fault == "duplicateName":
                            hero["items"].append({"name": item["name"]})
                        if fault == "healed":
                            actor["hp"] = 18
                        if fault == "duplicate":
                            clock["plugin_cityRoster"] = json.dumps([name, name])
                        if fault == "lostAlly":
                            actor["affiliation"] = "guest"
                        if fault == "restoredItem":
                            actor["items"].append(item)

                driver = SimpleNamespace(
                    test=self,
                    player=hero,
                    object=objects.__getitem__,
                    gold=lambda: 1000,
                    call=call,
                    enableIsolatedGui=mock.Mock(),
                    saveAndReload=reload,
                    chooseUi=select,
                    choose=mock.Mock(side_effect=AssertionError("Recruitment must use the visible replies")),
                    check=lambda branch, ok, **proof: receipts.update({branch: proof}),
                )
                planner = mock.Mock()
                planner.contact.side_effect = lambda _: driver.enableIsolatedGui.assert_called_once()
                with mock.patch.object(routes, "start"), mock.patch.object(routes, "QuestRoute", return_value=planner):
                    if fault:
                        with self.assertRaises(AssertionError):
                            routes.companionInventoryUi(driver)
                        self.assertNotIn("baldursGate.companions.nativeItemTransfer", receipts)
                    else:
                        routes.companionInventoryUi(driver)
                        self.assertEqual(
                            ["encounterQuayle", "recruit", "inspectCompanion", "takeCompanionItem"], panels
                        )
                        self.assertEqual(
                            [
                                "city-before-native-recruitment",
                                "city-before-companion-inventory",
                                "city-after-companion-item-transfer",
                            ],
                            saves,
                        )
                        proof = receipts["baldursGate.companions.nativeInventory"]
                        self.assertEqual(panels[:2], [proof["meetingPanel"]["action"], proof["recruitPanel"]["action"]])
                        self.assertEqual(item["name"], receipts["baldursGate.companions.nativeItemTransfer"]["item"])
                    driver.choose.assert_not_called()

    def testTempleShortfallUsesNativeStockAndPreservesAnUnpaidAudience(self):
        import mcp

        self.assertIn("getUiHistory", mcp.MCP_ALLOWED_HANDLE_METHODS["CGui"])
        self.assertNotIn("notify", mcp.MCP_ALLOWED_HANDLE_METHODS["CGui"])
        case = next(case for case in routes.CASES if case.id == "baldurs-gate-temple-audience-shortfall")
        self.assertTrue(case.isolated_gui)
        self.assertEqual(("Inquisitor",), case.classes)
        branch = "baldursGate.temple.audienceShortfall"
        self.assertEqual((branch,), case.branches)
        callback = "res/maps/baldursGate/script.py:BaldursGateDialog.requestJalanthaAudience"
        self.assertEqual(("baldursGate.temple.audience", branch), routes.SOURCE_BRANCHES[callback])
        config = routes.documents()["config"]
        stores = routes.decodeCityData(config["cityClock"]["properties"]["storeDefinitions"])
        spent = 0
        for owner, purchases in routes.AUDIENCE_PURCHASES:
            store = stores[config[owner]["properties"]["sourceStore"]]
            self.assertTrue(store["flags"] & 1)
            for index in purchases:
                row = store["stock"][index]
                self.assertLess(index, 8)
                self.assertGreaterEqual(row["stock"], purchases.count(index))
                spent += row["price"]
        self.assertEqual(49, 1000 - spent)

    def testExcursionsPresentTheirOwnReadersAndPreserveEveryChoiceAcrossReload(self):
        cases = {case.id: case for case in routes.CASES if case.id.startswith("baldurs-gate-excursion-")}
        document = json.loads((ROOT / "tests/fixtures/baldurs_gate_city_quests.json").read_text(encoding="utf-8"))
        self.assertEqual(7, len(cases))
        for excursion in document["excursions"]:
            for choice in excursion["choices"]:
                key, option = excursion["id"], choice["id"]
                with self.subTest(key=key, option=option):
                    case = cases["baldurs-gate-excursion-" + key + "-" + option]
                    self.assertTrue(case.isolated_gui)
                    self.assertEqual(("baldursGate.excursion." + key + "." + option,), case.branches)
                    driver = mock.Mock(test=self, case=case)
                    planner = routes.QuestRoute(driver)
                    planner.reply(
                        "giverDialog", "accept" + routes.upperFirst(excursion["quest"]), quest=excursion["quest"]
                    )
                    driver.chooseUi.assert_called_once_with(
                        "giverDialog", "accept" + routes.upperFirst(excursion["quest"]), immediate=True
                    )
                    driver.choose.assert_not_called()
                    self.replayExcursion(excursion, choice, case)

    def testExcursionCreditRejectsLostOrDuplicatedState(self):
        cases = {case.id: case for case in routes.CASES}
        data = json.loads((ROOT / "tests/fixtures/baldurs_gate_city_quests.json").read_text(encoding="utf-8"))
        for key, option, mutation in (
            ("nester", "recover", "swapItem"),
            ("algernon", "steal", "stolen"),
            ("algernon", "kill", "standing"),
            ("algernon", "kill", "reputation"),
            ("nester", "later", "time"),
            ("sil", "kill", "flag"),
            ("sil", "spare", "choice"),
            ("sil", "spare", "stage"),
            ("algernon", "later", "offer"),
            ("nester", "recover", "duplicate"),
        ):
            with self.subTest(key=key, option=option, mutation=mutation):
                excursion = next(row for row in data["excursions"] if row["id"] == key)
                choice = next(row for row in excursion["choices"] if row["id"] == option)
                case = cases["baldurs-gate-excursion-" + key + "-" + option]
                self.replayExcursion(excursion, choice, case, mutation)

    def testAlgernonShortfallUsesTheHumanWarriorBeforeDeferring(self):
        plan = {case.id: case for case in routes.CASES}
        name = "baldurs-gate-algernon-agility-shortfall"
        self.assertIn(name, plan)
        case = plan[name]
        self.assertTrue(case.isolated_gui)
        self.assertEqual((("Warrior",), "humanRace"), (case.classes, case.race))
        expected = "baldursGate.excursion.algernon.insufficientAgility"
        self.assertEqual((expected, "baldursGate.excursion.algernon.later"), case.branches)
        prefix = "res/maps/baldursGate/script.py:BaldursGateDialog."
        for callback in ("canExcursionAlgernon", "excursionAlgernonSteal"):
            self.assertIn(expected, routes.SOURCE_BRANCHES[prefix + callback])
        document = json.loads((ROOT / "tests/fixtures/baldurs_gate_city_quests.json").read_text(encoding="utf-8"))
        excursion = next(row for row in document["excursions"] if row["id"] == "algernon")
        choice = next(row for row in excursion["choices"] if row["id"] == "later")
        self.replayExcursion(excursion, choice, case, shortfall=True)

    def replayExcursion(self, excursion, choice, case, mutation=None, *, shortfall=False):
        d = mock.Mock(test=self, case=case, player="hero")
        key, option, quest = excursion["id"], choice["id"], excursion["quest"]
        pending = choice.get("pending", False)
        numbers = {"plugin_cityTicks": 81, "plugin_cityStanding": 1, "plugin_cityReputation": 10}
        flags, items, strings = {}, {}, {"plugin_cityQuest_" + quest: "active"}
        d.coords.return_value = (1, 2, 3)
        d.number.side_effect = lambda name: numbers.get(name, 0)
        d.flag.side_effect = lambda name: flags.get(name, False)
        d.string.side_effect = lambda name: strings.get(name, "")
        d.condition.side_effect = lambda *_: not flags.get("plugin_cityExcursion_" + key)
        d.questNames.side_effect = lambda completed=False: (
            [] if completed else ["city" + routes.upperFirst(quest) + "Quest"]
        )
        d.gold.return_value = 1000

        def call(owner, method, *args):
            if method == "getStats":
                return "stats"
            if method == "getItems":
                return list(items)
            if method == "getEquipped":
                return {}
            if owner == "hero" and args == ("exp",):
                return 10000
            if owner == "stats" and args == ("agility",):
                return 15 if shortfall else 16
            if method == "getUiHistory":
                return json.dumps(["You cannot carry out that plan with your present skills."])
            if method == "getName":
                return owner
            if method == "getTypeId":
                return routes.sourceItemId(items[owner]["plugin_citySourceItem"])
            return items[owner][args[0]]

        def respond(*_args, **_kwargs):
            if not pending:
                numbers["plugin_cityTicks"] += excursion["hours"] * 50
                for field in ("plugin_cityStanding", "plugin_cityReputation"):
                    numbers[field] += choice.get("crime", 0)
                strings["plugin_cityExcursionChoice_" + key] = option
                flags["plugin_cityExcursion_" + key] = True
                flags.update({"plugin_cityFlag_" + k: v for k, v in choice.get("flags", {}).items()})
                for item in choice.get("items", []):
                    items["new-item"] = {
                        "plugin_citySourceItem": item["item"],
                        "plugin_cityQuantity": 1,
                        "plugin_citySourceFlags": item["flags"],
                        "plugin_cityStolen": option == "steal",
                    }
            return {"kind": "nativeReader", "title": excursion["title"], "body": choice["text"]}

        def reload(_label):
            if mutation == "swapItem":
                items["replacement"] = items.pop("new-item")
            elif mutation == "duplicate":
                items["extra"] = dict(items["new-item"])
            elif mutation == "stolen":
                items["new-item"]["plugin_cityStolen"] = False
            elif mutation in ("standing", "reputation", "time"):
                numbers["plugin_city" + {"time": "Ticks"}.get(mutation, mutation.title())] += 1
            elif mutation == "flag":
                flags["plugin_cityFlag_excursionSilResolved"] = False
            elif mutation == "choice":
                strings["plugin_cityExcursionChoice_" + key] = "kill"
            elif mutation == "stage":
                strings["plugin_cityQuest_" + quest] = "complete"
            elif mutation == "offer":
                d.condition.side_effect = None
                d.condition.return_value = False

        d.call.side_effect, d.chooseUi.side_effect, d.saveAndReload.side_effect = call, respond, reload
        d.choose.side_effect = respond
        d.check.side_effect = lambda _branch, condition, **_evidence: self.assertTrue(condition)
        with (
            mock.patch.object(routes, "start"),
            mock.patch.object(routes, "read", return_value={"excursions": [excursion]}),
            mock.patch.object(routes, "QuestRoute") as planner,
        ):
            planner.return_value.actorName.return_value = "giver"
            planner.return_value.accept.return_value = {"kind": "nativeImmediate"}
            if mutation:
                with self.assertRaises(AssertionError):
                    case.run(d)
                d.saveAndReload.assert_called_once()
                return
            case.run(d)
        planner.return_value.accept.assert_called_once_with(quest)
        d.choose.assert_not_called()
        d.saveAndReload.assert_called_once()
        expected = mock.call(
            "giverDialog",
            "excursion" + routes.upperFirst(key) + routes.upperFirst(option),
            reader_title=excursion["title"],
            reader_lines=choice["text"].splitlines(),
        )
        refusal = [mock.call("giverDialog", "excursionAlgernonSteal", immediate=True)] if shortfall else []
        self.assertEqual(refusal + [expected] * (2 if pending else 1), d.chooseUi.call_args_list)
        self.assertEqual([(branch, True) for branch in case.branches], [row.args for row in d.check.call_args_list])

    def testInventorySelectionCallbacksHaveExplicitIsolatedNativePlans(self):
        cases = {case.id: case for case in routes.CASES if case.isolated_gui}
        inventory_ids = {
            "baldurs-gate-native-inventory",
            "baldurs-gate-native-failed-theft",
            "baldurs-gate-native-trading",
            "baldurs-gate-native-companion-inventory",
            "baldurs-gate-native-custody",
        }
        early_ids = {"baldurs-gate-native-early-tamoko-pair" + str(index) for index in range(1, 9)}
        early_ids.add("baldurs-gate-native-early-tamoko-rescued")
        final_ids = {
            "baldurs-gate-native-tamoko-" + name
            for name in (
                "threaten",
                "removeObstacle",
                "unavoidableFight",
                "forgivingFight",
                "notEnemyFight",
                "philosophyPeace",
                "notEnemyPeace",
                "philosophyFight",
            )
        }
        generated_ids = {
            "baldurs-gate-quest-cythandriaDiary-complete",
            "baldurs-gate-quest-tamokoMercy-complete",
            "baldurs-gate-quest-tamokoMercy-fight",
        }
        self.assertEqual(
            {
                "baldurs-gate-native-inventory",
                "baldurs-gate-palace-basement-door",
                "baldurs-gate-north-ward-door",
                "baldurs-gate-native-failed-theft",
                "baldurs-gate-ducal-captive-held",
                "baldurs-gate-native-trading",
                "baldurs-gate-native-companion-inventory",
                "baldurs-gate-native-custody",
                "baldurs-gate-fenten-shells",
                "baldurs-gate-fenten-departure",
                "baldurs-gate-maltz-shop",
                "baldurs-gate-temple-audience-shortfall",
                "baldurs-gate-book08-disabled-use",
                "baldurs-gate-history-helped",
                "baldurs-gate-history-killed",
                "baldurs-gate-seven-suns-five-deaths",
                "baldurs-gate-degrodel-ring-name",
                "baldurs-gate-nadine-refused",
                "baldurs-gate-nadine-ordinary",
                "baldurs-gate-nadine-favorable",
                "baldurs-gate-nadine-stolen-reward",
                "baldurs-gate-voleta-maze-warning",
                "baldurs-gate-charm-person-scroll",
                "baldurs-gate-scar-audience-denied",
                "baldurs-gate-scar-audience-declined",
                "baldurs-gate-scar-audience-nothing",
                "baldurs-gate-scar-audience-report",
                "baldurs-gate-scar-audience-sewerOffer",
                "baldurs-gate-scar-audience-killed",
            }
            | {"baldurs-gate-tick-" + outcome for outcome in routes.TICK_REPLIES}
            | {
                "baldurs-gate-algernon-agility-shortfall",
                "baldurs-gate-excursion-nester-recover",
                "baldurs-gate-excursion-nester-later",
                "baldurs-gate-excursion-algernon-steal",
                "baldurs-gate-excursion-algernon-kill",
                "baldurs-gate-excursion-algernon-later",
                "baldurs-gate-excursion-sil-kill",
                "baldurs-gate-excursion-sil-spare",
            }
            | {case.id for case in routes.sevenSunsWarningCases()}
            | {case.id for case in routes.sevenSunsMerchantCases()}
            | {case.id for case in routes.generatedQuestCases() if case.isolated_gui}
            | early_ids
            | final_ids,
            set(cases),
        )
        covered = {branch for case in cases.values() for branch in case.branches}
        for callback in ("showInventory", "pickPocket", "sell", "buyBack", "inspectCompanion", "takeCompanionItem"):
            identity = "res/maps/baldursGate/script.py:BaldursGateDialog." + callback
            self.assertTrue(set(routes.SOURCE_BRANCHES[identity]) <= covered)
        tree = ast.parse((ROOT / "tests/gameplay_routes_baldurs_gate.py").read_text(encoding="utf-8"))
        for method in ("inventoryUi", "tradeUi", "companionInventoryUi"):
            source = ast.unparse(
                next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == method)
            )
            self.assertIn("d.chooseUi", source)
            self.assertIn("saveAndReload", source)
            self.assertIn("itemInstances", source)
        tamoko_covered = {
            branch for identity in early_ids | final_ids | generated_ids for branch in cases[identity].branches
        }
        for callback in (
            "BaldursGateDialog.canTamokoFirstMeeting",
            "BaldursGateDialog.discussTamokoFirstMeeting",
            "BaldursGateDialog.canTamokoSecondMeeting",
            "BaldursGateDialog.discussTamokoSecondMeeting",
            "BaldursGateDialog.canDiscussTamokoFinalMeeting",
            "BaldursGateDialog.discussTamokoFinalMeeting",
            "BaldursGateTamokoJournalQuest.isCompleted",
        ):
            self.assertTrue(set(routes.SOURCE_BRANCHES["res/maps/baldursGate/script.py:" + callback]) <= tamoko_covered)
        for identity in early_ids | final_ids:
            self.assertEqual(1200, cases[identity].duration_seconds)
        generated = routes.generatedQuestCases()
        self.assertEqual(
            generated_ids | {case.id for case in generated if case.run.keywords["key"] in routes.sevenSunsUiQuestIds()},
            {case.id for case in generated if case.isolated_gui},
        )
        for case in generated:
            self.assertIs(
                case.id in generated_ids or case.run.keywords["key"] in routes.sevenSunsUiQuestIds(), case.isolated_gui
            )

    def testVoletaWaitsForHerPanelAndContactTurnDuringMazeSimulation(self):
        for opening in (True, False):
            with self.subTest(opening=opening):
                driver = mock.Mock(test=self)
                polls = 0

                def call(owner, method):
                    nonlocal polls
                    if owner == "turn" and method == "poll":
                        polls += 1
                        return not opening and polls == 85
                    self.assertEqual(("loop", "run"), (owner, method))

                driver.call.side_effect = call
                driver.nativePanel.side_effect = lambda *args, **kwargs: "voleta panel" if polls == 85 else None
                panel = routes.waitForVoletaTurn(driver, "turn", "loop", opening=opening)
                self.assertEqual("voleta panel" if opening else None, panel)
                self.assertEqual(85, polls)

    def testVoletaWaitRejectsACompletedTurnWithoutContact(self):
        driver = mock.Mock(test=self)
        driver.call.return_value = True
        with self.assertRaisesRegex(AssertionError, "Contact finished before Voleta spoke"):
            routes.waitForVoletaTurn(driver, "turn", "loop", opening=True)
        driver.nativePanel.assert_not_called()

    def testVoletaWaitExpiresIfTheMazeTurnStopsMakingProgress(self):
        for opening, message in ((True, "did not open"), (False, "did not finish")):
            with self.subTest(opening=opening):
                driver = mock.Mock(test=self)
                driver.call.return_value = False
                driver.nativePanel.return_value = None
                with mock.patch.object(routes, "monotonic", side_effect=[100, 100, 130]):
                    with self.assertRaisesRegex(AssertionError, message):
                        routes.waitForVoletaTurn(driver, "turn", "loop", opening=opening)
                driver.call.assert_has_calls([mock.call("turn", "poll"), mock.call("loop", "run")])

    def testMazeEntryRequiresTheNativePartitionBeforeAndAfterReload(self):
        for exposed_side in (75, 76):
            for after_reload in (False, True):
                with self.subTest(y=exposed_side, after_reload=after_reload):
                    driver = mock.Mock(test=self)
                    driver._coordinateHandle.side_effect = tuple
                    driver.canStep.return_value = True
                    with (
                        mock.patch.object(routes, "voletaApproach"),
                        mock.patch.object(routes, "voletaConversations") as talk,
                    ):

                        def neighbors(handle, method, point):
                            self.assertIs(driver.game_map, handle)
                            self.assertEqual("getNavigationNeighbors", method)
                            x, y, z = point
                            result = [(x - 1, y, z), (x + 1, y, z)]
                            if y == exposed_side and talk.called == after_reload:
                                result.append((x, 76 if y == 75 else 75, z))
                            return result

                        driver.call.side_effect = neighbors
                        with self.assertRaisesRegex(AssertionError, "Maze wall"):
                            routes.voletaRoute(driver)

    def testVoletaNativeRouteMatchesEveryIndexedClassicChoice(self):
        quest = next(row for row in routes.documents()["quests"] if row["id"] == "voletaMaze")
        expected = tuple(
            tuple("EXIT" if option["next"] is None else option["next"] for option in state["choices"])
            for state in quest["classicDialogue"]["states"]
        )
        self.assertEqual(expected, routes.VOLETA_GRAPH)
        self.assertEqual(14, len(set(routes.VOLETA_EDGES)))
        plans = {case.id: case for case in routes.CASES}
        case = plans["baldurs-gate-voleta-maze-warning"]
        self.assertEqual(routes.VOLETA_BRANCHES, case.branches)
        self.assertTrue(case.isolated_gui)
        self.assertTrue(plans["baldurs-gate-quest-voletaMaze-hear"].isolated_gui)

    def testCityHasNaturalRoutePlansForAllFiveExistingHeroClasses(self):
        self.assertEqual(set(PLAYER_CLASSES), {hero for case in routes.CASES for hero in case.classes})
        self.assertTrue(all(case.group == "baldursGate" and case.maps == ("baldursGate",) for case in routes.CASES))
        identifiers = [case.id for case in routes.CASES]
        self.assertEqual(len(identifiers), len(set(identifiers)))
        self.assertTrue(all(case.initial_reputation is None for case in routes.CASES))
        self.assertTrue(all(case.duration_seconds <= 1200 for case in routes.CASES))

    def testSourceDistrictsInteriorsSaveHistoryAndLockAlternativesRemainExplicit(self):
        declared = {branch for case in routes.CASES for branch in case.branches}
        self.assertTrue({"baldursGate.travel." + area for area in routes.WARDS} <= declared)
        self.assertTrue(
            {
                "baldursGate.history.helped",
                "baldursGate.history.killed",
                "baldursGate.interlude.earlyReturnRefused",
                "baldursGate.ownership.exactLootAndReload",
                "baldursGate.locks.picked",
                "baldursGate.locks.forced",
                "baldursGate.locks.refused",
                "baldursGate.travel.revisitAndReload",
            }
            <= declared
        )
        for identity, witnesses in routes.SOURCE_BRANCHES.items():
            path, method = identity.split(":")
            self.assertTrue((ROOT / path).is_file())
            self.assertTrue(set(witnesses) <= declared, method)

    def testDirectedSourceNavigationHonorsBlockedBranchesAndCannotInventReverseEdges(self):
        links = [
            {"object": "ab", "from": "A", "to": "B"},
            {"object": "ac", "from": "A", "to": "C"},
            {"object": "cb", "from": "C", "to": "B"},
        ]
        chosen = routes.pathBetween("A", "B", links, lambda edge: edge["object"] != "ab")
        self.assertEqual(["ac", "cb"], [edge["object"] for edge in chosen])
        self.assertEqual((), routes.pathBetween("A", "A", links, lambda edge: True))
        with self.assertRaisesRegex(AssertionError, "No currently permitted source route"):
            routes.pathBetween("B", "A", links, lambda edge: True)

    def testEveryUnresolvedSourceObligationRemainsPendingWithoutCatalogAcceptanceCredit(self):
        ledger = json.loads((ROOT / "tests/fixtures/baldurs_gate_city_ledger.json").read_text(encoding="utf-8"))
        expected = {entry["id"] for entry in ledger["entries"] if entry["implementation"]["status"] != "excluded"}
        actual = {entry["sourceId"] for entry in routes.PENDING_GAMEPLAY_OBLIGATIONS.values()}
        self.assertEqual(expected, actual)
        self.assertTrue(all("pending" in entry["reason"] for entry in routes.PENDING_GAMEPLAY_OBLIGATIONS.values()))
        self.assertFalse(ledger["acceptanceReady"])
        self.assertFalse(ledger["originalParityEstablished"])

    def testWarningPendingEntriesReferenceRetainedLedgerIdsAndStatuses(self):
        ledger = json.loads((ROOT / "tests/fixtures/baldurs_gate_city_ledger.json").read_text(encoding="utf-8"))
        by_id = {entry["id"]: entry for entry in ledger["entries"]}
        for suffix, source_id in (
            ("originalSourceAndExternalEntries", "DOPPSM.DLG:behavior"),
            ("nativeOwnerAcceptance", "AR0601#actor2"),
        ):
            with self.subTest(boundary=suffix):
                pending = routes.PENDING_GAMEPLAY_OBLIGATIONS[routes.SEVEN_SUNS_WARNING_PREFIX + suffix]
                self.assertEqual(source_id, pending["sourceId"])
                self.assertEqual("tests/fixtures/baldurs_gate_city_ledger.json", pending["ledger"])
                self.assertEqual(by_id[source_id]["implementation"]["status"], pending["implementationStatus"])
                self.assertIn("pending", pending["reason"])
                self.assertEqual("pending", by_id[source_id]["testStatus"]["native"])

    def testRouteCodeCannotSetProgressMoveActorsDirectlyOrAnswerNativeChoiceByFixture(self):
        tree = ast.parse((ROOT / "tests/gameplay_routes_baldurs_gate.py").read_text(encoding="utf-8"))
        forbidden = {
            "setBoolProperty",
            "setStringProperty",
            "setNumericProperty",
            "setObjectProperty",
            "moveTo",
            "setCoords",
            "addItem",
            "addGold",
            "addExp",
            "heal",
            "hurt",
            "removeObject",
            "addObject",
            "invokeAction",
            "chooseMock",
            "setFightController",
        }
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if isinstance(node.func, ast.Attribute):
                self.assertNotIn(node.func.attr, forbidden)
                if node.func.attr == "call" and len(node.args) >= 2 and isinstance(node.args[1], ast.Constant):
                    self.assertNotIn(node.args[1].value, forbidden)
        self.assertIn("d.startMap(MAP)", ast.unparse(tree))
        self.assertIn("d.navigateTo", ast.unparse(tree))
        self.assertIn("d.choose", ast.unparse(tree))

    def containerApproachModel(self, mutation=None):
        from contextlib import ExitStack
        from unittest.mock import patch

        name = "cityAr0145Container3"
        driver = self.ownershipDriver(duplicate=mutation == "duplicate", wrong_gold=mutation == "wrongGold")
        driver.position, driver.target_position, driver.turns = (85, 40, 2), (88, 40, 2), 0
        driver.waypoints, driver.moves, driver.limits = [], [], []
        driver.identity = {"__handle__": "chest"}
        original_call = driver.call
        driver.call = lambda owner, method, *args: original_call(
            "chest" if isinstance(owner, dict) else owner, method, *args
        )
        self._lastContainerApproachDriver = driver
        portal = (86, 40, 2)
        cells = frozenset((x, y, 2) for x in range(85, 89) for y in (39, 40))
        if mutation == "blocked":
            cells = frozenset(point for point in cells if point[1] == 40)

        def objectByName(actual, required=True):
            self.assertEqual(name, actual)
            return driver.identity

        def coords(owner=None):
            return driver.target_position if owner else driver.position

        def area(owner, actor=None):
            point = coords(actor)
            return "AR0145" if 83 <= point[0] < 98 and 33 <= point[1] < 45 and point[2] == 2 else "outside"

        def navigate(point, *, limit):
            self.assertEqual(1, sum(abs(a - b) for a, b in zip(driver.position, point)))
            self.assertIn(tuple(point), cells)
            driver.waypoints.append(tuple(point))
            driver.limits.append(limit)
            driver.moves.append((driver.position, tuple(point)))
            driver.position = tuple(point)
            driver.turns += 141 if mutation == "budget" else 1
            if mutation == "areaHop":
                driver.position = (69, 40, 2)
            elif mutation == "replacement":
                driver.identity = {"__handle__": "replacement"}
            elif mutation == "missing":
                driver.identity = None

        def visit(actual, *, after_tick=None, can_depart=None):
            self.assertEqual(name, actual)
            driver.actions.append(("navigate", actual))
            budget = max(128, 4 * sum(abs(a - b) for a, b in zip(driver.position, driver.target_position)) + 128)
            for _ in range(budget):
                if driver.position == driver.target_position:
                    return
                x, y, z = driver.position
                tx, ty, _ = driver.target_position
                point = (x + (tx > x) - (tx < x), y, z) if x != tx else (x, y + (ty > y) - (ty < y), z)
                driver.moves.append((driver.position, point))
                # The transport model exposes a compulsory portal, not a native route replay.
                if point == portal:
                    driver.position = (69, 40, 2)
                elif x < 83:
                    driver.position = (85, 40, 2)
                else:
                    self.assertIn(point, cells)
                    driver.position = point
                driver.turns += 1
                if after_tick:
                    after_tick()
            raise AssertionError(("Authored route budget exhausted", actual, budget, driver.position))

        driver.object, driver.coords = objectByName, coords
        driver.navigateCoords, driver.navigateTo = navigate, visit
        data = {
            "config": {name: {"properties": {"sourceArea": "AR0145"}}},
            "geometry": {"atlas": {"AR0145": {"bounds": [83, 33, 2, 15, 12]}}},
            "source": {"items": {}},
        }
        with ExitStack() as stack:
            travel = stack.enter_context(patch.object(routes, "travel"))
            stack.enter_context(patch.object(routes, "documents", return_value=data))
            stack.enter_context(patch.object(routes, "currentArea", side_effect=area))
            stack.enter_context(patch.object(routes, "cityMovementCells", return_value=(cells, frozenset({portal}))))
            result = routes.openContainer(driver, name)
            travel.assert_called_once_with(driver, "AR0145")
        return driver, result

    def testContainerContactAvoidsCompulsoryPortalsWithoutChangingRewardsOrBudget(self):
        driver, result = self.containerApproachModel()
        self.assertEqual((88, 40, 2), driver.position)
        self.assertEqual((1017, 10000, Counter({"RING10": 2})), result)
        self.assertEqual(140, max(128, 4 * 3 + 128), "The original three-cell approach budget is unchanged")
        self.assertLessEqual(driver.turns, 140)
        self.assertTrue(driver.waypoints)
        self.assertNotIn((86, 40, 2), driver.waypoints)
        self.assertTrue(all(sum(abs(a - b) for a, b in zip(before, after)) == 1 for before, after in driver.moves))
        self.assertEqual(2, sum(action[0] == "choice" for action in driver.actions))
        self.assertTrue(driver.looted)
        self.assertEqual([], driver.contents)

    def testContainerContactRejectsStaleIdentityAreaBudgetAndIncompleteAccessBeforeOpening(self):
        for mutation in ("replacement", "missing", "areaHop", "budget", "blocked"):
            with self.subTest(mutation=mutation), self.assertRaises(AssertionError):
                self.containerApproachModel(mutation)
            driver = self._lastContainerApproachDriver
            self.assertFalse(any(action[0] == "choice" for action in driver.actions))
            self.assertEqual(1000, driver.gold_value)
            self.assertEqual({}, driver.items)
            self.assertFalse(driver.looted)
        for mutation in ("wrongGold", "duplicate"):
            with self.subTest(mutation=mutation), self.assertRaises(AssertionError):
                self.containerApproachModel(mutation)

    def ownershipDriver(self, *, duplicate=False, wrong_gold=False):
        test = self

        class Driver:
            def __init__(self):
                self.test, self.player, self.game_map = test, "hero", "map"
                self.class_id = "Wayfarer"
                self.gold_value, self.exp = 1000, 10000
                self.items, self.looted = {}, False
                self.contents = [{"item": "RING10", "quantity": 2}, {"item": "MISC07", "charges": [17, 0, 0]}]
                self.actions = []

            def call(self, owner, method, *args):
                if method == "getStringProperty":
                    return json.dumps(self.contents) if owner == "chest" else self.items[owner][args[0]]
                if method == "getNumericProperty":
                    return self.exp if owner == "hero" else self.items[owner][args[0]]
                if method == "getBoolProperty":
                    return self.looted if args[0] == "looted" else False
                if method == "getItems":
                    return list(self.items)
                raise AssertionError((owner, method, args))

            def gold(self):
                return self.gold_value

            def object(self, name):
                return "chest"

            def navigateTo(self, name):
                self.actions.append(("navigate", name))

            def condition(self, *_args):
                return False

            def choose(self, dialog, action):
                self.actions.append(("choice", dialog, action))
                if action == "open" and (not self.looted or duplicate):
                    self.gold_value += 18 if wrong_gold else 17
                    self.items["ring" + str(len(self.items))] = {
                        "plugin_citySourceItem": "RING10",
                        "plugin_cityQuantity": 2,
                    }
                    self.looted, self.contents = True, []

        return Driver()

    def testGenericContainerRevisitUsesActualTargetAndAvoidsTheRetainedCompulsorySewerLoop(self):
        from unittest.mock import patch

        data = routes.documents()
        geometry = data["geometry"]
        walkable, portals = routes.cityMovementCells()
        name, target = "cityAr0800Container1", (176, 67, 0)
        self.assertEqual("AR0800#container1", data["config"][name]["properties"]["sourceContainer"])
        map_data = json.loads((ROOT / "res/maps/baldursGate/map.json").read_text(encoding="utf-8"))
        authored = next(row for layer in map_data["layers"] for row in layer.get("objects", []) if row["name"] == name)
        self.assertEqual(target[:2], (authored["x"] // map_data["tilewidth"], authored["y"] // map_data["tileheight"]))
        links = {row["object"]: row for row in geometry["connections"]}
        entrance, returning = links["cityAr0800Portal21"], links["cityAr0226Portal10"]
        self.assertEqual(([171, 88, 0], [125, 26, 3]), (entrance["origin"], entrance["target"]))
        self.assertEqual(([125, 25, 3], [172, 88, 0]), (returning["origin"], returning["target"]))
        forced = {tuple(row["origin"]): tuple(row["target"]) for row in (entrance, returning)}

        for origin, expected_steps in (((157, 111, 0), 67), ((172, 88, 0), 29)):
            with self.subTest(origin=origin):
                driver = self.ownershipDriver()
                driver.position, driver.turns = origin, 0
                driver.identity = {"__handle__": "sameAlreadyLootedContainer"}
                driver.looted, driver.contents, driver.gold_value = True, [], 1017
                ring = {"plugin_citySourceItem": "RING10", "plugin_cityQuantity": 1}
                driver.items = {"originalSourceRing": ring}
                driver.moves, driver.portal_entries, driver.native_contacts = [], [], []
                original_call, original_choose = driver.call, driver.choose
                driver.object = lambda actual, required=True: driver.identity if actual == name else None
                driver.coords = lambda owner=None: target if owner is not None else driver.position
                driver.number = lambda _key: 5
                driver.flag = lambda _key: False
                driver.call = lambda owner, method, *args: original_call(
                    "chest" if isinstance(owner, dict) else owner, method, *args
                )

                def advance(point):
                    point = tuple(point)
                    self.assertIn(point, walkable)
                    self.assertEqual(1, sum(abs(a - b) for a, b in zip(driver.position, point)))
                    driver.moves.append((driver.position, point))
                    driver.position = forced.get(point, point)
                    if point in forced:
                        driver.portal_entries.append(point)
                    driver.turns += 1

                def navigateCoords(point, *, limit):
                    self.assertGreater(limit, 0)
                    advance(point)

                def navigateTo(actual, *, after_tick=None, can_depart=None):
                    self.assertEqual(name, actual)
                    budget = max(128, 4 * sum(abs(a - b) for a, b in zip(driver.position, target)) + 128)
                    for _ in range(budget):
                        if driver.position == target:
                            driver.native_contacts.append(driver.identity)
                            return
                        area_id = routes.currentArea(driver)
                        goal = target if area_id == "AR0800" else tuple(returning["origin"])
                        # This source-geometry transport model exposes compulsory entrance effects; it is not native replay.
                        path = routes.cityApproachPath(
                            driver.position, goal, geometry["atlas"][area_id]["bounds"], walkable, frozenset()
                        )
                        advance(path[0])
                        if after_tick:
                            after_tick()
                    raise AssertionError(("Authored route budget exhausted", actual, budget, driver.position))

                def choose(dialog, action):
                    self.assertEqual((name + "Dialog", "open"), (dialog, action))
                    self.assertEqual(target, driver.position)
                    self.assertTrue(driver.native_contacts)
                    return original_choose(dialog, action)

                driver.navigateCoords, driver.navigateTo, driver.choose = navigateCoords, navigateTo, choose
                before = routes.resources(driver)
                with patch.object(routes, "travel", wraps=routes.travel) as travel:
                    self.assertIsNone(routes.visit(driver, name, "open"))
                    self.assertIsNone(routes.visit(driver, name, "open"))
                self.assertEqual(2, travel.call_count)
                for call in travel.call_args_list:
                    self.assertEqual((driver, "AR0800"), call.args)
                    self.assertEqual({"target": target}, call.kwargs)
                self.assertEqual(target, driver.position)
                self.assertEqual(expected_steps, driver.turns)
                self.assertLessEqual(driver.turns, max(128, 4 * sum(abs(a - b) for a, b in zip(origin, target)) + 128))
                self.assertEqual([], driver.portal_entries)
                self.assertEqual([driver.identity, driver.identity], driver.native_contacts)
                self.assertEqual(before, routes.resources(driver))
                self.assertIs(ring, driver.items["originalSourceRing"])
                self.assertEqual([], driver.contents)
                self.assertTrue(driver.looted)
                self.assertEqual(2, sum(action[0] == "choice" for action in driver.actions))

    def testOwnershipRouteRequiresNaturalContactExactDeltasAndAnInertRepeatedOpen(self):
        from unittest.mock import patch

        driver = self.ownershipDriver()
        with (
            patch.object(routes, "travel") as travel,
            patch.object(
                routes, "contactCityObject", side_effect=lambda owner, name: owner.navigateTo(name)
            ) as contact,
        ):
            after = routes.openContainer(driver, "cityAr0800Container1")
        travel.assert_called_once_with(driver, "AR0800")
        contact.assert_called_once_with(driver, "cityAr0800Container1")
        self.assertEqual((1017, 10000, Counter({"RING10": 2})), after)
        self.assertEqual(("navigate", "cityAr0800Container1"), driver.actions[0])
        self.assertEqual(2, sum(action[0] == "choice" for action in driver.actions))
        for mutations in ({"duplicate": True}, {"wrong_gold": True}):
            with (
                self.subTest(mutations=mutations),
                patch.object(routes, "travel"),
                patch.object(routes, "contactCityObject", side_effect=lambda owner, name: owner.navigateTo(name)),
            ):
                with self.assertRaises(AssertionError):
                    routes.openContainer(self.ownershipDriver(**mutations), "cityAr0800Container1")

    def testPalaceRouteCoversTheSixAuditedReplacementIdentities(self):
        source = json.loads((ROOT / "tests/fixtures/baldurs_gate_palace_scene_audit.json").read_bytes())
        codes = [row["replacements"][0]["creature"] for row in source["transformations"]]
        self.assertCountEqual(codes, routes.PALACE_ASSASSINS.values())
        self.assertEqual(len(routes.PALACE_ASSASSINS), 6)
        case = next(case for case in routes.CASES if case.id == "baldurs-gate-quest-ducalPalace-complete")
        self.assertTrue(set(routes.PALACE_WITNESSES) <= set(case.branches))
        for name, code in routes.PALACE_ASSASSINS.items():
            actor = routes.documents()["config"][name]["properties"]
            self.assertEqual((code, 4000), (actor["sourceCreature"], actor["sourceKillXp"]))

    def testEveryAuthoredQuestOutcomeHasAnIndividualSourceNamedNaturalRoutePlan(self):
        declared = {branch for case in routes.CASES for branch in case.branches}
        for quest in routes.documents()["quests"]:
            for outcome in quest["outcomes"]:
                branch = "baldursGate.quest." + quest["id"] + "." + outcome["id"]
                self.assertIn(branch, declared)
                action = "quest" + routes.upperFirst(quest["id"]) + routes.upperFirst(outcome["id"])
                callback = "res/maps/baldursGate/script.py:BaldursGateDialog." + action
                self.assertIn(branch, routes.SOURCE_BRANCHES[callback])

    def testOnlyActualStoreOwnersReceiveConcreteRowPlansAndOutsideClosureStoresRemainPending(self):
        from scripts.build_baldurs_gate_city_dialogs import storeDialogRows

        config = routes.documents()["config"]
        stores = decodeCityData(config["cityClock"]["properties"]["storeDefinitions"])
        owners = {
            entry["properties"]["sourceStore"]
            for entry in config.values()
            if entry.get("class") in routes.ACTOR_CLASSES and entry["properties"].get("sourceStore")
        }
        cases = routes.generatedStoreCases()
        self.assertEqual(owners, {case.id.removeprefix("baldurs-gate-store-") for case in cases})
        for case in cases:
            store_id = case.id.removeprefix("baldurs-gate-store-")
            expected = {
                "baldursGate.store." + store_id + "." + row["action"]
                for row in storeDialogRows(store_id, stores[store_id])
            }
            self.assertEqual(expected, set(case.branches))
        self.assertNotIn("TEM2601", owners, "Candlekeep's source store has no city owner")

    def testContainerQuantityExpectationsDistinguishActualAmmoStacksFromWandCharges(self):
        self.assertEqual(10, routes.sourceQuantity({"item": "BULL02", "charges": [10, 0, 0]}))
        self.assertEqual(1, routes.sourceQuantity({"item": "WAND05", "charges": [20, 20, 0]}))
        self.assertEqual(17, routes.sourceQuantity({"item": "MISC07", "charges": [17, 0, 0]}))
        self.assertEqual(3, routes.sourceQuantity({"item": "BULL02", "quantity": 3, "charges": [20, 0, 0]}))

    def vailAcceptanceModel(self, *, gold=1000, owned_scroll=False, restored=False, broken_restore=False):
        from types import SimpleNamespace
        from tests.test_baldurs_gate_city_content import CityModel

        model = CityModel()
        model.player.addGold(gold - model.player.getGold())
        config = routes.documents()["config"]
        stores = decodeCityData(config["cityClock"]["properties"]["storeDefinitions"])
        model.clock.setStringProperty("storeDefinitions", json.dumps(stores))
        owner_name = next(
            name
            for name, entry in config.items()
            if entry.get("class") in routes.ACTOR_CLASSES and entry["properties"].get("sourceStore") == "TEM0002"
        )
        vail_name = "cityAr0719Actor2"
        for index, name in enumerate((vail_name, owner_name)):
            model.resources[name] = config[name]
            actor = model.createObject(name)
            actor.setNumericProperty("posx", 10 + index * 10)
            actor.setNumericProperty("posy", 10 + index * 10)
            model.game_map.addObject(actor)
            model.clock.initializeActor(actor)
        vail = model.game_map.getObjectByName(vail_name)
        dialogs = {**json.loads((ROOT / "res/maps/baldursGate/dialog.json").read_text(encoding="utf-8")), **config}
        actions, contacts = [], []
        driver = SimpleNamespace(
            test=self,
            player=model.player,
            class_id="Warrior",
            object=lambda name, required=False: model.game_map.getObjectByName(name),
            call=lambda owner, method, *args: getattr(owner, method)(*args),
            gold=model.player.getGold,
            number=model.game_map.getNumericProperty,
            string=model.game_map.getStringProperty,
            questNames=lambda completed=False: [
                quest.getName()
                for quest in (model.player.getCompletedQuests() if completed else model.player.getQuests())
            ],
        )

        def contact(name):
            actor = driver.object(name)
            self.assertIsNotNone(actor)
            point = actor.getCoords()
            model.player.moveTo(point.x, point.y, point.z)
            contacts.append(name)

        def choose(dialog_id, action):
            actor_name = dialog_id.removesuffix("Dialog")
            self.assertEqual(actor_name, contacts[-1], "Acquisition must return to the original speaker")
            dialog = model.createObject("BaldursGateDialog")
            dialog.setStringProperty("actorId", actor_name)
            option = next(
                option["properties"]
                for state in dialogs[dialog_id]["properties"]["states"]
                for option in state["properties"]["options"]
                if option["properties"].get("action") == action
            )
            condition = option.get("condition")
            self.assertTrue(not condition or getattr(dialog, condition)(), ("Authored option is unavailable", action))
            actions.append((actor_name, action))
            if action == "restoreStatue" and broken_restore:
                return
            result = getattr(dialog, action)()
            self.assertIsNot(result, False, ("Authored action rejected", action))

        driver.choose = choose
        planner = routes.QuestRoute(driver)
        planner.contact = contact
        if owned_scroll or restored:
            model.item("SCRLPET")
        if restored:
            contact(vail_name)
            dialog = model.createObject("BaldursGateDialog")
            dialog.setStringProperty("actorId", vail_name)
            self.assertTrue(dialog.restoreStatue())
        return model, planner, vail, owner_name, actions

    def testVailQuestAcceptanceRestoresItsGiverUsingActualOwnedOrPurchasedScroll(self):
        for owned, restored in ((False, False), (True, False), (False, True)):
            with self.subTest(owned_scroll=owned, already_restored=restored):
                model, planner, vail, merchant, actions = self.vailAcceptanceModel(
                    owned_scroll=owned, restored=restored
                )
                self.assertEqual(restored, not vail.getBoolProperty("plugin_cityPetrified"))
                clue = next(
                    item for item in vail.getItems() if item.getStringProperty("plugin_citySourceItem") == "SCRLVAIL"
                )
                planner.accept("vailClue")
                self.assertFalse(vail.getBoolProperty("plugin_cityPetrified"))
                self.assertEqual("active", routes.state(planner.d, "vailClue"))
                self.assertEqual(["cityVailClueQuest"], planner.d.questNames())
                self.assertEqual(1000 if owned or restored else 775, model.player.getGold())
                self.assertEqual(0 if owned or restored else 1, planner.d.number("plugin_cityStockSold_TEM0002_2"))
                expected = []
                if not owned and not restored:
                    expected.append((merchant, "buyStoreTem00022"))
                if not restored:
                    expected.append((vail.getName(), "restoreStatue"))
                expected.append((vail.getName(), "acceptVailClue"))
                self.assertEqual(expected, actions)
                self.assertNotIn("SCRLPET", routes.resources(planner.d)[2])
                self.assertIs(clue, next(item for item in vail.getItems() if item is clue))
                dialog = model.createObject("BaldursGateDialog")
                dialog.setStringProperty("actorId", vail.getName())
                self.assertTrue(dialog.questVailClueHear())
                self.assertEqual(500, model.player.getNumericProperty("exp"))
                self.assertIn(clue, model.player.getItems())
                self.assertNotIn(clue, vail.getItems())
                self.assertFalse(dialog.questVailClueHear())
                before = (routes.resources(planner.d), list(actions))
                planner.accept("vailClue")
                self.assertEqual(before, (routes.resources(planner.d), actions))

    def testVailQuestAcceptanceCannotBypassFailedStatueRestoration(self):
        model, planner, vail, _merchant, actions = self.vailAcceptanceModel(broken_restore=True)
        with self.assertRaises(AssertionError):
            planner.accept("vailClue")
        self.assertTrue(vail.getBoolProperty("plugin_cityPetrified"))
        self.assertEqual("notStarted", routes.state(planner.d, "vailClue"))
        self.assertEqual([], planner.d.questNames())
        self.assertNotIn("acceptVailClue", [action for _actor, action in actions])

    def testActiveQuestDependenciesDoNotCompleteThePoisonQuestBeforeItsSubquests(self):
        from types import SimpleNamespace
        from unittest.mock import Mock

        driver = SimpleNamespace(
            test=self,
            player="hero",
            number=lambda key: 10,
            call=lambda owner, method, *args: "stats" if method == "getStats" else 20,
        )
        planner = routes.QuestRoute(driver)
        planner.accept, planner.settle = Mock(), Mock()
        planner.conditions({"questStages": {"marekPoison": "active", "scarSevenSuns": "completed"}})
        planner.accept.assert_called_once_with("marekPoison")
        planner.settle.assert_called_once_with("scarSevenSuns")

    def testIdentificationRouteRequiresOneActualFlagChangeEvenWhenTheSourceServiceIsFree(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch

        def exercise(price, mutation):
            state = {"gold": 1000, "unknown": {"sourceStaff", "sourcePotion"}, "count": 0}

            def choose(dialog, action):
                self.assertEqual(("sourceOwnerDialog", "identifyStoreSource"), (dialog, action))
                if mutation != "noIdentification":
                    state["unknown"].remove("sourceStaff")
                    state["count"] += 1
                if mutation == "twoItems":
                    state["unknown"].clear()
                state["gold"] -= price + int(mutation == "wrongGold")

            driver = SimpleNamespace(
                test=self,
                object=lambda name: name,
                number=lambda key: state["count"] if key == "plugin_cityIdentifications" else 0,
                choose=choose,
                check=Mock(),
                saveAndReload=Mock(),
            )
            store = {"flags": 4, "identify_price": price}
            with (
                patch.object(routes, "start"),
                patch.object(routes, "QuestRoute"),
                patch.object(routes, "prepareIdentification"),
                patch.object(routes, "read", return_value={"SOURCE": store}),
                patch.object(routes, "resources", side_effect=lambda unused: (state["gold"], 10000, {"STAF25": 1})),
                patch.object(routes, "unknownPossessions", side_effect=lambda unused: state["unknown"].copy()),
            ):
                routes.storeRequests(driver, "SOURCE", "sourceOwner")
            driver.check.assert_called_once()

        for price in (0, 100):
            with self.subTest(price=price, mutation="none"):
                exercise(price, "none")
            for mutation in ("noIdentification", "twoItems", "wrongGold"):
                with self.subTest(price=price, mutation=mutation):
                    with self.assertRaises(AssertionError):
                        exercise(price, mutation)

    def testNarlenRogueStoneReturnsToGuildThroughOrdinaryScheduleTicksBeforeTurnIn(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from tests.gameplay_branch_driver import GameplayBranchDriver
        from tests.test_baldurs_gate_city_content import CityModel

        for travel_ticks, unavailable in ((3, ""), (20, ""), (3, "dead"), (3, "missing")):
            with self.subTest(travel_ticks=travel_ticks, unavailable=unavailable):
                model = CityModel(agility=12)
                narlen = model.canonical("NARLEN")
                ring = model.item("RING16", narlen)
                self.assertTrue(model.dialog(narlen).acceptNarlenLookout())
                model.clock.advanceTicks(700)
                model.installLookoutOfficer()
                self.assertTrue(model.dialog(narlen).beginNarlenLookout())
                model.clock.advanceTicks(20)
                self.assertTrue(model.dialog(narlen).warnNarlen())
                self.assertTrue(model.dialog(narlen).questNarlenLookoutComplete())
                self.assertTrue(model.dialog(narlen).acceptNarlenRogueStone())
                model.clock.advanceTicks(410)
                self.assertEqual(1130, model.game_map.getNumericProperty("plugin_cityTicks"))
                self.assertEqual("AR1300", narlen.getStringProperty("sourceArea"))
                model.player.addQuest("cityQuinnDaggerQuest")
                model.game_map.setStringProperty("plugin_cityQuest_quinnDagger", "active")
                events, choices, stones = [], [], []
                location = {"area": "AR0130", "waits": 0}
                driver = SimpleNamespace(
                    test=self,
                    player=model.player,
                    game_map=model.game_map,
                    object=lambda name, required=False: model.game_map.getObjectByName(name),
                    call=lambda owner, method, *args: getattr(owner, method)(*args),
                    number=model.game_map.getNumericProperty,
                    string=model.game_map.getStringProperty,
                    gold=model.player.getGold,
                    coords=lambda: tuple(vars(model.player.getCoords()).values()),
                    snapshot=lambda: dict(location),
                    questNames=lambda completed=False: [
                        quest.getName()
                        for quest in (model.player.getCompletedQuests() if completed else model.player.getQuests())
                    ],
                )

                def tick():
                    self.assertIn(stones[0], model.player.items, "The same stone must remain owned until handover")
                    self.assertNotIn(stones[0], narlen.items)
                    model.clock.advanceTicks(1)

                def waitTurns(limit, predicate):
                    self.assertEqual(25, limit)
                    before = model.game_map.getNumericProperty("plugin_cityTicks")
                    try:
                        GameplayBranchDriver.waitTurns(driver, limit, predicate)
                    finally:
                        location["waits"] += model.game_map.getNumericProperty("plugin_cityTicks") - before

                def hold(point):
                    self.assertEqual(driver.coords(), point)
                    events.append(("hold", location["area"]))

                def travel(actual, area):
                    self.assertIs(driver, actual)
                    self.assertEqual("AR0153", area)
                    self.assertEqual("AR1300", narlen.getStringProperty("sourceArea"))
                    self.assertIn(stones[0], model.player.items)
                    events.append(("travel", area))
                    location["area"] = area
                    for _ in range(travel_ticks):
                        tick()

                def acquire(requirement):
                    self.assertEqual({"anyOf": ["MISC45"], "count": 1}, requirement)
                    stones.append(model.item("MISC45"))
                    if unavailable == "dead":
                        model.kill(narlen)
                    elif unavailable == "missing":
                        model.game_map.removeObject(narlen)
                        model.clock.setStringProperty("relocationDefinitions", "[]")

                def contact(name):
                    self.assertEqual(narlen.getName(), name)
                    self.assertEqual("AR0153", location["area"])
                    self.assertIs(narlen, driver.object(name))
                    self.assertTrue(narlen.isAlive())
                    self.assertEqual("AR0153", narlen.getStringProperty("sourceArea"))
                    self.assertIn(stones[0], model.player.items)
                    events.append(("contact", name))

                def choose(dialog_id, action):
                    self.assertEqual(
                        (narlen.getName() + "Dialog", "questNarlenRogueStoneComplete"), (dialog_id, action)
                    )
                    self.assertEqual("AR0153", location["area"])
                    choices.append((dialog_id, action))
                    self.assertTrue(getattr(model.dialog(narlen), action)())

                driver.tick, driver.waitTurns, driver.navigateCoords, driver.choose = tick, waitTurns, hold, choose
                planner = routes.QuestRoute(driver)
                planner.item, planner.contact = acquire, contact
                with patch.object(routes, "travel", side_effect=travel):
                    if unavailable:
                        with self.assertRaisesRegex(AssertionError, "Turn budget exhausted.*25"):
                            planner.settle("narlenRogueStone", "complete")
                        self.assertEqual(25, location["waits"])
                        self.assertFalse(choices)
                        self.assertEqual("active", routes.state(driver, "narlenRogueStone"))
                        self.assertIn(stones[0], model.player.items)
                        self.assertNotIn(stones[0], narlen.items)
                    else:
                        name, outcome = planner.settle("narlenRogueStone", "complete")
                        self.assertEqual((narlen.getName(), "complete"), (name, outcome["id"]))
                        self.assertEqual(17 if travel_ticks == 3 else 0, location["waits"])
                        self.assertIs(narlen, model.game_map.getObjectByName(name))
                        self.assertIs(narlen, model.clock.getObjectProperty("plugin_cityRelocationActor_narlen"))
                        self.assertIn(stones[0], narlen.items)
                        self.assertNotIn(stones[0], model.player.items)
                        self.assertIn(ring, narlen.items)
                        pearls = [
                            item
                            for item in model.player.items
                            if item.getStringProperty("plugin_citySourceItem") == "MISC36"
                        ]
                        self.assertEqual(1, len(pearls))
                        self.assertEqual(3, pearls[0].getNumericProperty("plugin_cityQuantity"))
                        before = routes.resources(driver), tuple(events), tuple(choices), tuple(narlen.items)
                        self.assertIsNone(planner.settle("narlenRogueStone", "complete"))
                        self.assertEqual(
                            before, (routes.resources(driver), tuple(events), tuple(choices), tuple(narlen.items))
                        )
                self.assertEqual([("travel", "AR0153"), ("hold", "AR0153")], events[:2])
                self.assertEqual("active", routes.state(driver, "quinnDagger"))
                self.assertIn("cityQuinnDaggerQuest", driver.questNames())
                self.assertFalse(planner.pending)
                self.assertFalse(planner.pending_outcomes)

    def testNarlenWarningWaitsForActualSourceOfficerAfterBeginningTheNightLookout(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch

        def exercise(spawn_fact):
            state = {"plugin_cityTicks": 0, "plugin_cityNarlenOfficerAt": 0}
            flags, choices = set(), []

            def waitTurns(limit, predicate):
                for _ in range(limit):
                    if predicate():
                        return
                    state["plugin_cityTicks"] += 1
                    if "plugin_cityFlag_narlenLookoutStarted" in flags:
                        if state["plugin_cityTicks"] >= state["plugin_cityNarlenOfficerAt"]:
                            flags.add("plugin_cityFlag_narlenOfficerDue")
                self.assertTrue(predicate())

            def choose(dialog, action):
                self.assertEqual("actualNarlenDialog", dialog)
                choices.append((action, state["plugin_cityTicks"]))
                if action == "beginNarlenLookout":
                    flags.add("plugin_cityFlag_narlenLookoutStarted")
                    state["plugin_cityNarlenOfficerAt"] = state["plugin_cityTicks"] + 20
                elif action == "warnNarlen":
                    self.assertIn("plugin_cityFlag_narlenOfficerDue", flags)
                    flags.add("plugin_cityFlag_narlenWarning")

            driver = SimpleNamespace(
                test=self,
                number=lambda key: state.get(key, 0),
                flag=lambda key: key in flags,
                condition=lambda dialog, method: method == "canBeginNarlenLookout",
                object=lambda name: name,
                call=lambda owner, method, *args: True if method == "isAlive" else spawn_fact,
                waitTurns=waitTurns,
                choose=choose,
            )
            planner = routes.QuestRoute(driver)
            planner.accept, planner.contact = Mock(), Mock()
            planner.actorName = lambda selectors: (
                "actualNarlen" if selectors[0]["creature"] == "NARLEN" else "actualOfficer"
            )
            with patch.object(routes, "travel") as travel:
                planner.narlenLookout(warn=True)
            travel.assert_called_once_with(driver, "AR0300")
            self.assertEqual([("beginNarlenLookout", 700), ("warnNarlen", 720)], choices)

        exercise("AR0300.BCS#spawn7")
        with self.assertRaises(AssertionError):
            exercise("inventedOfficer")

    def narlenOfficerReceptionModel(self, *, stall=False):
        from types import SimpleNamespace
        from unittest.mock import patch
        from tests.gameplay_branch_driver import GameplayBranchDriver

        test = self
        data = routes.documents()
        walkable, portals = routes.cityMovementCells()
        bounds = data["geometry"]["atlas"]["AR0300"]["bounds"]
        hero = {"__handle__": "actualPlayer"}
        officer = {"__handle__": "actualWatchman"}
        state = SimpleNamespace(
            test=test,
            player=hero,
            game_map={"__handle__": "map"},
            map_name="baldursGate",
            trace_path="modeled-native-trace",
            _combat_trace_seq=0,
            turns=0,
            steps=0,
            hero=(161, 51, 0),
            officer=(155, 32, 0),
            planned=None,
            entry=None,
            _coordinate_values={},
            contact=False,
            npc_entries=0,
            waits=0,
        )

        def coords(owner=None):
            return state.officer if owner is officer else state.hero

        def call(owner, method, *args):
            if method == "isAlive":
                return True
            if method == "getStringProperty":
                test.assertEqual(("sourceSpawnFact",), args)
                return "AR0300.BCS#spawn7"
            if method == "getBoolProperty":
                test.assertEqual(("npc",), args)
                return True
            if method == "getController":
                return "playerController"
            if method == "getCoords":
                return {"__handle__": "officerPoint"}
            if method == "setTarget":
                point = args[-1]
                state.planned = state.officer if isinstance(point, dict) else tuple(point)
                return
            if method == "getNavigationNeighbors":
                x, y, z = args[0]
                return [(x + dx, y + dy, z) for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1))]
            raise AssertionError(("Unexpected modeled call", method))

        def nextStep(origin, target):
            if origin == target:
                return origin
            return routes.cityApproachPath(origin, target, bounds, walkable, portals)[0]

        def tick():
            old_hero, old_officer = state.hero, state.officer
            # Both controllers plan from start-of-turn positions; officer commits first.
            officer_step = old_officer if stall else nextStep(old_officer, old_hero)
            player_step = nextStep(old_hero, state.planned)
            state.officer = officer_step
            if officer_step != old_officer and officer_step == old_hero:
                state.npc_entries += 1
            state.hero = player_step
            state.turns += 1
            state._combat_trace_seq += 1
            if player_step != old_hero and player_step == state.officer:
                state.entry = {"seq": state._combat_trace_seq, "target": officer}

        def remember(actor, identities, entry):
            test.assertIs(actor, officer)
            test.assertIs(entry, state.entry)
            state.contact = True

        state.object = lambda name, required=True: officer
        state.coords, state.call, state.tick = coords, call, tick
        state.assertNativeCombatOutcomes = lambda: None
        state._nativeObjectIdentity = lambda owner: {"name": owner["__handle__"]}
        state._playerEntryForTarget = lambda identities, after_seq: (
            state.entry if state.entry and state.entry["seq"] > after_seq else None
        )
        state._rememberNpcContact = remember
        state._continuedNpcContact = lambda *args: False
        state._coordinateHandle = tuple
        state._traversedTarget = lambda *args: False
        state.snapshot = lambda: {"hero": state.hero, "officer": state.officer, "turn": state.turns}
        state.canStep = lambda point: point in walkable and point not in portals
        state.number = lambda key: 720 + state.turns if key == "plugin_cityTicks" else 0
        state.flag = lambda key: key in {"plugin_cityFlag_narlenLookoutStarted", "plugin_cityFlag_narlenOfficerDue"}
        state.assertSurvival = lambda: None
        state.waitTurns = lambda limit, predicate: GameplayBranchDriver.waitTurns(state, limit, predicate)
        state.navigateCoords = lambda point: GameplayBranchDriver.navigateCoords(state, point)
        planner = routes.QuestRoute(state)
        planner.accept = planner.contact = lambda *args: None
        planner.actorName = lambda selectors: (
            "actualWatchman" if selectors[0]["creature"] == "WATCHM" else "actualNarlen"
        )
        with patch.object(routes, "travel"):
            test.assertEqual("actualWatchman", planner.narlenLookout(warn=False))
        received = state.hero, state.officer, state.turns, state.entry
        GameplayBranchDriver.navigateTo(state, "actualWatchman")
        test.assertEqual(
            ((161, 51, 0), (161, 49, 0), 23, None),
            received,
            "The real player-entry witness must still be absent at the authored reception checkpoint",
        )
        test.assertTrue(state.contact)
        test.assertIsNotNone(state.entry)
        test.assertEqual(24, state.turns)
        test.assertEqual(0, state.npc_entries)
        return state

    def testNarlenOfficerReceptionPreservesTheNativePlayerEntryAndFailsIfPatrolStalls(self):
        state = self.narlenOfficerReceptionModel()
        self.assertEqual((161, 50, 0), state.hero)
        self.assertEqual(state.hero, state.officer)
        with self.assertRaisesRegex(AssertionError, "Turn budget exhausted.*23"):
            self.narlenOfficerReceptionModel(stall=True)

    def testGuardKillPrerequisiteUsesAnAuthoredHallGuardAndRequiresItsRecordedDeath(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        config = routes.documents()["config"]
        guards = {
            name: entry["properties"]
            for name, entry in config.items()
            if entry.get("class") in routes.ACTOR_CLASSES
            and entry["properties"].get("sourceCreature") == "FLAM6"
            and entry["properties"].get("sourceArea") == "AR0130"
        }
        self.assertEqual(3, len(guards))

        def exercise(initial_kills, records_death):
            counters = {"plugin_cityGuardKills": initial_kills, "plugin_cityReputation": 10}

            def call(owner, method, *args):
                if method == "getStats":
                    return "stats"
                if method == "getNumericProperty":
                    return 12 if owner == "stats" else 5
                if method == "getStringProperty":
                    return guards[owner].get(args[0], "")
                if method == "getBoolProperty":
                    return False
                self.fail(("Unexpected guard-prerequisite call", owner, method, args))

            driver = SimpleNamespace(
                test=self,
                player="hero",
                number=lambda key: counters.get(key, 0),
                object=lambda name, required=False: name if name in guards else None,
                call=call,
            )

            def victory(actual_driver, name):
                self.assertIs(driver, actual_driver)
                self.assertIn(name, guards)
                self.assertIn("flaming fist", guards[name]["label"].casefold())
                if records_death:
                    counters["plugin_cityGuardKills"] += 1

            with patch.object(routes, "nativeVictory", side_effect=victory) as fight:
                if not initial_kills and not records_death:
                    with self.assertRaisesRegex(AssertionError, "0 not greater than 0"):
                        routes.QuestRoute(driver).conditions({"guardKills": True})
                else:
                    routes.QuestRoute(driver).conditions({"guardKills": True})
            self.assertEqual(int(initial_kills == 0), fight.call_count)
            self.assertEqual(initial_kills or int(records_death), counters["plugin_cityGuardKills"])

        exercise(0, True)
        exercise(2, False)
        exercise(0, False)

    def testCanonicalRelocatedActorMatchesLaterAreaAlternativeWithoutCreatingAnotherActor(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        properties = {"sourceArea": "AR0123", "sourceCreature": "TAMOKO", "label": "Tamoko"}
        driver = SimpleNamespace(
            test=self,
            object=lambda name, required=False: "actualTamoko",
            call=lambda actor, method, key: properties[key] if method == "getStringProperty" else False,
        )
        data = {
            "config": {"canonicalTamoko": {"class": "CCreature", "properties": dict(properties, sourceArea="AR0800")}},
            "quests": [],
        }
        with patch.object(routes, "documents", return_value=data):
            planner = routes.QuestRoute(driver)
            selected = planner.actorName(
                [{"creature": "TAMOKO", "area": "AR1100"}, {"creature": "TAMOKO", "area": "AR0123"}]
            )
        self.assertEqual("canonicalTamoko", selected)

    def testNativeCombatWitnessBeginsBeforeTravelAndRetainsAnOpponentKilledDuringArrival(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        events = []
        alive = [True]
        driver = SimpleNamespace(
            test=self,
            _combat_trace_seq=41,
            combats=0,
            object=lambda name, required=True: "foe" if alive[0] else None,
            assertNativeCombatOutcomes=lambda: events.append("trace"),
            call=lambda owner, method, *args: alive[0] if method == "isAlive" else False,
            navigateTo=lambda name: self.fail("A resolved arrival fight must not move toward the removed actor"),
            playerVictoryAgainst=lambda map_name, name, after_seq: {"seq": 42} if after_seq == 41 else None,
        )

        def arrive(*_args):
            events.append("travel")
            alive[0] = False

        with (
            patch.object(routes, "travel", side_effect=arrive),
            patch.object(routes, "currentArea", return_value="AR0224"),
            patch.object(
                routes, "documents", return_value={"config": {"opponent": {"properties": {"sourceArea": "AR0224"}}}}
            ),
        ):
            routes.nativeVictory(driver, "opponent")
        self.assertEqual(["trace", "travel", "trace"], events)
        self.assertEqual(1, driver.combats)

    def testHostileAlreadySharingHeroCellRequiresFreshNativeDepartureAndCombatEntry(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        alive, revisits = [True], []

        def revisit(name):
            revisits.append(name)
            alive[0] = False

        driver = SimpleNamespace(
            test=self,
            _combat_trace_seq=10,
            combats=0,
            object=lambda name, required=True: "foe" if alive[0] else None,
            assertNativeCombatOutcomes=lambda: None,
            call=lambda owner, method, *args: alive[0] if method == "isAlive" else False,
            coords=lambda owner=None: (3, 4, 0),
            revisit=revisit,
            navigateTo=lambda name: self.fail("An overlapping hostile cannot count as a completed ordinary visit"),
            playerVictoryAgainst=lambda *_args, **_kwargs: {"seq": 11},
        )
        with patch.object(routes, "travel"), patch.object(routes, "currentArea", return_value="AR0123"):
            routes.nativeVictory(driver, "opponent")
        self.assertEqual(["opponent"], revisits)
        self.assertEqual(1, driver.combats)

    def cityContactModel(self, mutation=None):
        from contextlib import ExitStack
        from types import SimpleNamespace
        from unittest.mock import patch

        from tests.gameplay_branch_driver import GameplayBranchDriver

        target_name = "cityCampaignNpc19"
        origin, target = (69, 143, 0), (26, 151, 0)
        portals = {(68, 143, 0): (81, 143, 0), (80, 143, 0): (69, 143, 0)}
        cells = frozenset((x, y, 0) for x in range(26, 82) for y in range(143, 153))
        interior = mutation in {"interior", "interiorMissingArrival"}
        building = mutation in {"lastAllowed", "oneOver"}
        if building:
            target_name = "ordinaryBuilding"
        if interior:
            target_name = "interiorSpeaker"
            origin, target = (33, 40, 2), (26, 44, 2)
            portals = {}
            cells = frozenset((x, y, 2) for x in range(26, 34) for y in range(40, 45))
        driver = SimpleNamespace(
            test=self,
            player={"__handle__": "player"},
            actor={"__handle__": "tiax"},
            position=target if mutation in {"zeroTick", "zeroTickReplacement"} else origin,
            target_position=target,
            turns=0,
            steps=0,
            map_name="baldursGate",
            trace_path="modeled-native-trace",
            _combat_trace_seq=0,
            entry=None,
            planned=None,
            waypoints=[],
            moves=[],
            final_calls=0,
            contact_acknowledged=False,
            initial_distance=51,
            contact_entries=0,
            travel_calls=[],
        )
        if interior:
            driver.position = (69, 143, 0)
        self._lastCityContactDriver = driver

        def objectByName(name, required=True):
            self.assertEqual(target_name, name)
            if required:
                self.assertIsNotNone(driver.actor)
            return driver.actor

        def coords(owner=None):
            return driver.target_position if owner and owner is not driver.player else driver.position

        def call(owner, method, *args):
            if method == "getBoolProperty":
                self.assertEqual("npc", args[0])
                return not building
            if method == "getController":
                return "controller"
            if method == "getCoords":
                return {"__handle__": "target-coordinates"}
            if method == "setTarget":
                value = args[-1]
                driver.planned = driver.target_position if isinstance(value, dict) else tuple(value)
                return None
            if method == "getNavigationNeighbors":
                point = tuple(args[0])
                return [(point[0] + dx, point[1] + dy, point[2]) for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1))]
            self.fail(("Unexpected modeled call", method))

        def tick():
            before = driver.position
            destination = driver.planned
            self.assertIsNotNone(destination)
            x, y, z = before
            # West-first ordinary native planning reproduces the retained two-portal cycle.
            after = (x + (destination[0] > x) - (destination[0] < x), y, z)
            if x == destination[0]:
                after = (x, y + (destination[1] > y) - (destination[1] < y), z)
            self.assertIn(after, cells)
            driver.moves.append((before, after))
            driver.position = portals.get(after, after)
            if building and driver.turns == 0:
                driver.turns += 282
            elif mutation == "oneOver" and before == (26, 150, 0):
                driver.turns += 2
            else:
                driver.turns += 333 if mutation == "budget" else 1
            if mutation == "moving" and driver.turns == 3:
                driver.target_position = (27, 151, 0)
            if mutation == "areaHop" and driver.turns == 1:
                driver.position = (81, 143, 0)
            if mutation == "streetReplacement" and driver.turns == 1:
                driver.actor = {"__handle__": "replacement"}
            if mutation == "missing" and driver.turns == 1:
                driver.actor = None
            if driver.position == driver.target_position:
                if mutation == "finalReplacement":
                    driver.actor = {"__handle__": "replacement"}
                driver.entry = {"seq": driver.turns, "target": driver.actor}

        def remember(actor, identities, entry):
            self.assertIs(actor, driver.actor)
            self.assertEqual(driver.target_position, driver.position)
            self.assertIs(entry, driver.entry)
            driver.contact_acknowledged = True
            driver.contact_entries += 1

        def nativeVisit(name, **kwargs):
            driver.final_calls += 1
            GameplayBranchDriver.navigateTo(driver, name, **kwargs)
            if mutation == "zeroTickReplacement":
                driver.actor = {"__handle__": "replacement"}

        def navigate(point, *, limit):
            driver.waypoints.append((tuple(point), limit))
            if mutation == "falseArrival":
                driver.turns += 1
                return
            GameplayBranchDriver.navigateCoords(driver, point, limit=limit)

        driver.object, driver.coords, driver.call, driver.tick = objectByName, coords, call, tick
        driver.assertNativeCombatOutcomes = lambda: None
        driver._nativeObjectIdentity = lambda owner: {"name": owner["__handle__"]}
        driver._playerEntryForTarget = lambda identities, after_seq: (
            driver.entry
            if driver.entry and driver.entry["target"] and driver.entry["target"]["__handle__"] == identities[0]["name"]
            else None
        )
        driver._continuedNpcContact = lambda actor, identities: mutation in {"zeroTick", "zeroTickReplacement"}
        driver._rememberNpcContact = remember
        driver._coordinateHandle = tuple
        driver._coordinate_values = {}
        driver._traversedTarget = lambda origin, target, arrival: mutation == "areaHop" and arrival == (81, 143, 0)
        driver.snapshot = lambda: {"coords": driver.position, "turn": driver.turns}
        driver.canStep = lambda point: tuple(point) in cells
        driver.navigateCoords, driver.navigateTo = navigate, nativeVisit
        planner = object.__new__(routes.QuestRoute)
        planner.d = driver
        area_id = "AR0162" if interior else "AR1100"
        planner.data = {"config": {target_name: {"properties": {"sourceArea": area_id}}}}

        def area(owner, actor=None):
            if interior:
                return "AR0162" if coords(actor)[2] == 2 else "AR0800"
            return "AR1100" if coords(actor)[0] < 71 else "AR1200"

        def travel(owner, destination, *, target=None):
            self.assertEqual(area_id, destination)
            if target is not None:
                self.assertEqual(driver.target_position, target)
            driver.travel_calls.append((driver.position, destination))
            if interior and mutation != "interiorMissingArrival":
                driver.position = origin

        with ExitStack() as stack:
            stack.enter_context(patch.object(routes, "currentArea", side_effect=area))
            stack.enter_context(patch.object(routes, "travel", side_effect=travel))
            bounds = [26, 40, 2, 8, 5] if interior else [4, 126, 0, 67, 54]
            stack.enter_context(
                patch.object(routes, "documents", return_value={"geometry": {"atlas": {area_id: {"bounds": bounds}}}})
            )
            stack.enter_context(patch.object(routes, "cityMovementCells", return_value=(cells, frozenset(portals))))
            planner.contact(target_name)
            if mutation == "returnVisit":
                driver.position, driver.entry = origin, None
                driver.contact_acknowledged = False
                planner.contact(target_name)
        return driver

    def testCityContactAvoidsTheRetainedCompanionPortalLoopAtTheOriginalBudget(self):
        driver = self.cityContactModel()
        self.assertEqual((26, 151, 0), driver.position)
        self.assertEqual(332, max(128, 4 * driver.initial_distance + 128))
        self.assertLessEqual(driver.turns, 332)
        self.assertTrue(driver.contact_acknowledged, "The ordinary native-entry witness remains required")
        self.assertEqual(1, driver.final_calls)
        self.assertTrue(driver.waypoints)
        self.assertFalse({point for point, _ in driver.waypoints} & {(68, 143, 0), (80, 143, 0)})
        self.assertTrue(all(sum(abs(a - b) for a, b in zip(before, after)) == 1 for before, after in driver.moves))

    def testCityContactKeepsMovingNpcEntryAndZeroTickContinuationSemantics(self):
        moving = self.cityContactModel("moving")
        self.assertEqual((27, 151, 0), moving.position)
        self.assertTrue(moving.contact_acknowledged)
        zero = self.cityContactModel("zeroTick")
        self.assertEqual(0, zero.turns)
        self.assertEqual(1, zero.final_calls, "A zero-length street plan must still call the native contact verifier")

    def testCityContactRejectsUnselectedAreaHopsAndFalseWaypointArrivals(self):
        for mutation, message in (
            ("areaHop", "Unselected city transition"),
            ("falseArrival", "waypoint was not actually reached"),
        ):
            with self.subTest(mutation=mutation), self.assertRaisesRegex(AssertionError, message):
                self.cityContactModel(mutation)

    def testCityContactRejectsIdentityReplacementDuringStreetAndFinalEntry(self):
        for mutation in ("streetReplacement", "finalReplacement"):
            with (
                self.subTest(mutation=mutation),
                self.assertRaisesRegex(AssertionError, "identity changed|NPC identity changed"),
            ):
                self.cityContactModel(mutation)

    def testCityContactRejectsMissingTargetsAndTheOriginalAggregateBudgetOverrun(self):
        allowed = self.cityContactModel("lastAllowed")
        self.assertEqual(332, allowed.turns)
        self.assertEqual((26, 151, 0), allowed.position)
        self.assertEqual(1, allowed.final_calls)
        with self.assertRaisesRegex(AssertionError, "City contact turn budget exhausted"):
            self.cityContactModel("oneOver")
        self.assertEqual(333, self._lastCityContactDriver.turns)
        for mutation, message in (("missing", "target disappeared"), ("budget", "City contact turn budget exhausted")):
            with self.subTest(mutation=mutation), self.assertRaisesRegex(AssertionError, message):
                self.cityContactModel(mutation)
        self.assertEqual(
            333, self._lastCityContactDriver.turns, "Reject the first over-budget arrival without more work"
        )

    def testCityContactRechecksIdentityAfterAnAlreadyCompletedNativeVisit(self):
        with self.assertRaisesRegex(AssertionError, "City contact identity changed"):
            self.cityContactModel("zeroTickReplacement")

    def testCityContactRequiresActualInteriorArrivalBeforePlanningOrNativeVisit(self):
        driver = self.cityContactModel("interior")
        self.assertEqual([((69, 143, 0), "AR0162")], driver.travel_calls)
        self.assertEqual((26, 44, 2), driver.position)
        self.assertTrue(driver.contact_acknowledged)
        with self.assertRaisesRegex(AssertionError, "City contact target left its area"):
            self.cityContactModel("interiorMissingArrival")
        self.assertEqual([], self._lastCityContactDriver.waypoints)
        self.assertEqual(0, self._lastCityContactDriver.final_calls)

    def testCityContactRequiresAnotherActualEntryAfterReturningToASpeaker(self):
        driver = self.cityContactModel("returnVisit")
        self.assertEqual(2, driver.contact_entries)
        self.assertEqual(2, driver.final_calls)
        self.assertEqual(2, len(driver.travel_calls))
        self.assertTrue(driver.contact_acknowledged)
        self.assertEqual((26, 151, 0), driver.position)

    def testEltanCarryRouteVerifiesSourceItemAndReload(self):
        for mutation in (None, "duplicated", "replaced", "missingFlag"):
            with self.subTest(mutation=mutation):
                if mutation:
                    with self.assertRaises(AssertionError):
                        self.eltanRouteModel("carry", mutation)
                else:
                    model, _, duke, reads, reloads = self.eltanRouteModel("carry")
                    self.assertEqual(["city-quest-rescueEltan-carry"], reloads)
                    for owner in (duke, model.player):
                        for index in (0, 1):
                            self.assertIn((owner.getName(), index), reads)

    def testRescuedTamokoMeetingRequiresTheDukesActualInventoryItem(self):
        case = next(case for case in routes.CASES if case.id == "baldurs-gate-native-early-tamoko-rescued")
        model, _, _, _, _ = self.eltanRouteModel("carry")
        driver = mock.Mock(test=self, player=model.player)
        driver.flag.side_effect = model.game_map.getBoolProperty
        driver.call.side_effect = lambda owner, method: getattr(owner, method)()
        driver.stringProperties.side_effect = lambda items, key: [item.getStringProperty(key) for item in items]
        with (
            mock.patch.object(routes, "start"),
            mock.patch.object(routes, "QuestRoute"),
            mock.patch.object(routes, "state", return_value="active"),
            mock.patch.object(routes, "tamokoEarlyNativeChoice", return_value={"sourceEltanState": 1}),
        ):
            case.run(driver)
            driver.check.assert_called_once()
            model.player.removeQuestItem(lambda item: item.getStringProperty("plugin_citySourceItem") == "MISC55")
            with self.assertRaisesRegex(AssertionError, "MISC55"):
                case.run(driver)

    def testEltanDeliveryRouteMeasuresActualInputAndRecipientBagsAcrossReload(self):
        model, harbor, _, reads, reloads = self.eltanRouteModel("complete")
        self.assertEqual(["city-quest-rescueEltan-complete"], reloads)
        self.assertIn((harbor.getName(), 0), reads)
        self.assertIn((harbor.getName(), 1), reads)
        self.assertEqual(2500, model.player.getNumericProperty("exp"))

    def eltanRouteModel(self, outcome, mutation=None):
        from types import SimpleNamespace
        from unittest.mock import patch
        from tests.test_baldurs_gate_city_content import BaldursGateCityContentTest

        fixture = BaldursGateCityContentTest()
        delivery = outcome == "complete"
        model, harbor, duke, rashad = fixture.eltanDeliveryModel(carry=delivery)
        if not delivery:
            model.kill(rashad)
        reads, reloads = [], []

        def reload(key):
            reloads.append(key)
            if mutation == "duplicated":
                model.item("MISC55", duke)
            elif mutation == "replaced":
                model.player.removeQuestItem(lambda item: item.getStringProperty("plugin_citySourceItem") == "MISC55")
                model.item("MISC55", model.player).name = "replacement"
            elif mutation == "missingFlag":
                model.game_map.setBoolProperty("plugin_cityFlag_eltanCarried", False)

        def call(owner, method, *args):
            if method == "getItems":
                reads.append((owner.getName(), len(reloads)))
            return getattr(owner, method)(*args)

        def choose(dialog_id, action):
            actor = model.game_map.getObjectByName(dialog_id.removesuffix("Dialog"))
            return getattr(model.dialog(actor), action)()

        driver = SimpleNamespace(
            test=self,
            player=model.player,
            class_id="Warrior",
            combats=0,
            object=lambda name, required=True: model.game_map.getObjectByName(name),
            call=call,
            string=model.game_map.getStringProperty,
            number=model.game_map.getNumericProperty,
            flag=model.game_map.getBoolProperty,
            gold=model.player.getGold,
            choose=choose,
            questNames=lambda completed=False: [
                q.getTypeId() for q in (model.player.getCompletedQuests() if completed else model.player.getQuests())
            ],
            condition=lambda dialog_id, action: getattr(
                model.dialog(model.game_map.getObjectByName(dialog_id.removesuffix("Dialog"))), action
            )(),
            saveAndReload=reload,
            game_map=model.game_map,
            check=lambda *_args, **_kwargs: None,
        )
        planner = routes.QuestRoute(driver)
        planner.contact = lambda name: model.dialog(model.game_map.getObjectByName(name))
        self.assertTrue(
            callable(getattr(routes, "eltanBodyHoldings", None)), "The MCP delivery ownership witness is missing"
        )
        if delivery:
            self.assertEqual((1, 0), routes.eltanBodyHoldings(driver, harbor.getName()))
        with patch.object(routes, "start"), patch.object(routes, "QuestRoute", return_value=planner):
            routes.questRoute(driver, "rescueEltan", outcome)
        if delivery:
            self.assertEqual((0, 0), routes.eltanBodyHoldings(driver, harbor.getName()))
        return model, harbor, duke, reads, reloads

    def alatosBetrayalRouteModel(self, mutation=None):
        from contextlib import ExitStack
        from unittest.mock import patch
        from tests.gameplay_branch_driver import GameplayBranchDriver

        case = self
        codes = ("WAND04", "STAF01", "CLCK14", "SCRL1W")

        class Driver:
            test = case
            _combat_trace_seq = 41
            combats = 0
            trace_path = "source-only-api-trace"
            playerVictoryAgainst = GameplayBranchDriver.playerVictoryAgainst

            def __init__(self):
                self.events, self.checks = [], []
                self.registry, self.transfers = {}, []
                self.player = {"__handle__": "hero"}
                self.alatos = {"__handle__": "alatos"}
                self.resar = {"__handle__": "resar"}
                self.stage, self.exp, self.coins = "active", 10000, 1614
                self.alive, self.present, self.npc = True, True, True
                self.hero_items = [self.item(code, "quest-" + code) for code in ("MISC69", "MISC70", "MISC71")]
                self.resar_items = [self.item(code, "resar-" + code) for code in codes]
                self.captured_handles = {item["__handle__"] for item in self.resar_items}
                self.victory = None
                self._player_victory_history = []

            def item(self, code, name, suffix=""):
                handle = {"__handle__": name + suffix}
                self.registry[handle["__handle__"]] = {"name": name, "code": code, "quantity": 1}
                return handle

            def startMap(self, name):
                case.assertEqual("baldursGate", name)
                self.events.append("start")

            def flag(self, key):
                return key == "plugin_cityInitialized"

            def number(self, key):
                return {
                    "plugin_cityStartingGoldGrant": 1000,
                    "plugin_cityStartingExpGrant": 10000,
                    "plugin_cityPhase": 5,
                    "plugin_cityStanding": 0,
                    "plugin_cityReputation": 10,
                }.get(key, 0)

            def string(self, key):
                return self.stage if key == "plugin_cityQuest_alatosTheft" else ""

            def gold(self):
                return self.coins

            def questNames(self, completed=False):
                return ["cityAlatosTheftQuest"] if completed and self.stage == "completed" else []

            def object(self, name, required=True):
                value = self.resar if name == "resar" and self.present else self.alatos if name == "alatos" else None
                if required:
                    case.assertIsNotNone(value, name)
                return value

            def call(self, owner, method, *args):
                if owner["__handle__"] in self.registry:
                    item = self.registry[owner["__handle__"]]
                    if method == "getName":
                        return item["name"]
                    if method == "getStringProperty":
                        return item["code"] if args[0] == "plugin_citySourceItem" else ""
                    if method == "getNumericProperty":
                        return item["quantity"] if args[0] == "plugin_cityQuantity" else 0
                    if method == "getBoolProperty":
                        return False
                if owner == self.player:
                    if method == "getName":
                        return "player"
                    if method == "getItems":
                        return list(self.hero_items)
                    if method == "getEquipped":
                        return {}
                    if method == "getNumericProperty":
                        return self.exp if args[0] == "exp" else 1
                    if method == "getStats":
                        return {"__handle__": "stats"}
                if owner["__handle__"] == "stats" and method == "getNumericProperty":
                    return 6
                if owner == self.resar or owner == self.alatos:
                    if method == "getItems":
                        return list(self.resar_items[:2]) if owner == self.resar else []
                    if method == "getEquipped":
                        return (
                            {str(index): item for index, item in enumerate(self.resar_items[2:])}
                            if owner == self.resar
                            else {}
                        )
                    if method == "isAlive":
                        return self.alive if owner == self.resar else True
                    if method == "isNpc":
                        return self.npc if owner == self.resar else True
                    if method == "getBoolProperty":
                        return False
                    if method == "getStringProperty":
                        if args[0] == "sourceInventory":
                            return "city-json:" + json.dumps([{"item": code, "charges": [0, 0, 0]} for code in codes])
                        return {
                            "sourceArea": "AR0153",
                            "sourceCreature": "RESAR" if owner == self.resar else "ALATOS",
                            "label": "Resar" if owner == self.resar else "Alatos",
                        }[args[0]]
                case.fail(("Unexpected actual-route API call", owner, method, args))

            def resolve(self):
                if not self.present:
                    return
                self.events.append("native-death")
                self.alive = mutation == "removedAlive"
                self.present = False
                for item in self.resar_items:
                    self.transfers.append(item["__handle__"])
                    transferred = item
                    if mutation == "clonedLoot":
                        row = self.registry[item["__handle__"]]
                        transferred = self.item(row["code"], row["name"], "-clone")
                    self.hero_items.append(transferred)
                self.resar_items.clear()
                if mutation == "changedQuantity":
                    self.registry[self.hero_items[0]["__handle__"]]["quantity"] += 1
                self.victory = {
                    "seq": 41 if mutation == "staleReceipt" else 42,
                    "map": "baldursGate",
                    "survivor": {"name": "player"},
                    "attacker": {"isPlayer": False, "name": "anotherActor" if mutation == "wrongOpponent" else "resar"},
                }
                self._player_victory_history = [] if mutation == "missingReceipt" else [self.victory]

            def choose(self, dialog, action):
                case.assertEqual("alatosDialog", dialog)
                self.events.append(action)
                if action == "questAlatosTheftComplete":
                    self.stage, self.exp, self.npc = "completed", 14000, False
                    self.hero_items.clear()
                    if mutation in {
                        "alreadyWon",
                        "missingReceipt",
                        "staleReceipt",
                        "wrongOpponent",
                        "removedAlive",
                        "earlyXp",
                    }:
                        self.resolve()
                        if mutation == "earlyXp":
                            self.exp += 73
                elif action == "talk":
                    if mutation == "repeatReward":
                        self.coins += 1
                else:
                    case.fail(action)

            def contact(self, name):
                case.assertEqual("alatos", name)
                self.events.append("contact")
                # Reproduce the hosted race: the first post-reload approach finishes pending betrayal.
                if self.stage == "completed" and "save-reload" in self.events:
                    self.resolve()

            def condition(self, *args):
                return False

            def navigateTo(self, name):
                case.assertEqual("resar", name)
                self.events.append("native-approach")
                self.resolve()

            def revisit(self, name):
                self.navigateTo(name)

            def coords(self, owner=None):
                return (2, 1, 0) if owner == self.resar else (1, 1, 0)

            def assertNativeCombatOutcomes(self):
                if self.victory:
                    self._combat_trace_seq = self.victory["seq"]

            def saveAndReload(self, label):
                case.assertEqual("city-quest-alatosTheft-complete", label)
                self.events.append("save-reload")
                # A real reload changes protocol handles; only persisted names/properties can be compared afterward.
                self.player = {"__handle__": "restoredHero"}
                rebound = []
                for item in self.hero_items:
                    row = self.registry[item["__handle__"]]
                    fresh = self.item(row["code"], row["name"], "-restored")
                    self.registry[fresh["__handle__"]]["quantity"] = row["quantity"]
                    rebound.append(fresh)
                self.hero_items = rebound

            def check(self, key, condition, **evidence):
                case.assertTrue(condition)
                self.checks.append((key, evidence))

        data = {
            "config": {
                "alatos": {"class": "CCreature", "properties": {"label": "Alatos", "sourceArea": "AR0153"}},
                "resar": {"class": "CCreature", "properties": {"label": "Resar", "sourceArea": "AR0153"}},
            },
            "source": {"items": {code: {"stack_size": 1} for code in codes}},
            "quests": [
                {
                    "id": "alatosTheft",
                    "givers": [{"label": "Alatos"}],
                    "outcomes": [
                        {
                            "id": "complete",
                            "conditions": {
                                "items": [{"anyOf": [code], "count": 1} for code in ("MISC69", "MISC70", "MISC71")]
                            },
                            "effects": {"xp": 4000, "hostile": [{"label": "Resar"}]},
                            "terminal": True,
                        }
                    ],
                }
            ],
        }
        driver = Driver()
        with ExitStack() as stack:
            stack.enter_context(patch.object(routes, "documents", return_value=data))
            stack.enter_context(patch.object(routes, "currentArea", return_value="AR0153"))
            stack.enter_context(patch.object(routes, "travel", side_effect=lambda *_args, target=None: None))
            stack.enter_context(
                patch.object(routes, "contactCityObject", side_effect=lambda _driver, name: driver.contact(name))
            )
            routes.questRoute(driver, "alatosTheft", "complete")
        return driver

    def testAlatosCompletesTheDelayedNativeBetrayalBeforeTheUnchangedRepeatBaseline(self):
        driver = self.alatosBetrayalRouteModel()
        self.assertLess(driver.events.index("native-death"), driver.events.index("save-reload"))
        self.assertEqual(driver.captured_handles, set(driver.transfers))
        self.assertEqual(4, len(driver.transfers))
        self.assertEqual(1, driver.combats)
        self.assertEqual((1614, 14000), (driver.coins, driver.exp))
        self.assertEqual(42, driver.checks[0][1]["resarNativeVictorySeq"])
        self.assertEqual(4, len(driver.checks[0][1]["resarSourcePossessions"]))

    def testAlatosCreditsAnEarlierNativeVictoryOnlyWithActualDeathAndFreshReceipt(self):
        driver = self.alatosBetrayalRouteModel("alreadyWon")
        self.assertNotIn("native-approach", driver.events)
        self.assertEqual(1, driver.combats)
        for mutation, message in [
            ("missingReceipt", "Missing fresh native Resar victory"),
            ("staleReceipt", "Missing fresh native Resar victory"),
            ("wrongOpponent", "Missing fresh native Resar victory"),
            ("removedAlive", "removed living actor"),
        ]:
            with self.subTest(mutation=mutation), self.assertRaisesRegex(AssertionError, message):
                self.alatosBetrayalRouteModel(mutation)

    def testAlatosRejectsClonedLootAndChangedSourceQuantities(self):
        for mutation, message in [("clonedLoot", "new item replaced owned Resar loot"), ("changedQuantity", "1 != 2")]:
            with self.subTest(mutation=mutation), self.assertRaisesRegex(AssertionError, message):
                self.alatosBetrayalRouteModel(mutation)

    def testAlatosDoesNotHideAnEarlyCombatXpDeltaOrASecondQuestReward(self):
        for mutation, message in [
            ("earlyXp", "14000 != 14073"),
            ("repeatReward", "Returning after a quest reward paid twice"),
        ]:
            with self.subTest(mutation=mutation), self.assertRaisesRegex(AssertionError, message):
                self.alatosBetrayalRouteModel(mutation)


if __name__ == "__main__":
    unittest.main()
