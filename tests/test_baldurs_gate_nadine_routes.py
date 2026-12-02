# Copyright (C) 2026 Andrzej Lis
# SPDX-License-Identifier: GPL-3.0-or-later
"""Contracts for Nadine's offscreen city routes. Runtime receipts are produced by the MCP suite."""

import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from tests import gameplay_routes_baldurs_gate as routes
from tests.gameplay_branch_types import testName


class NadineRouteTest(unittest.TestCase):
    def testKeyboardRoutesReachAllThreeSpeakersWithoutOpeningIncidentalDialogs(self):
        streets, portals = routes.cityMovementCells(avoid_interactions=True)
        walkable, _ = routes.cityMovementCells()
        commoner = (173, 112, 0)
        self.assertIn(commoner, walkable)
        self.assertNotIn(commoner, streets)
        geometry = routes.documents()["geometry"]
        for speaker, doorstep in routes.NADINE_DOORSTEPS.items():
            area = routes.documents()["config"][speaker]["properties"]["sourceArea"]
            path = routes.cityTravelPath(
                (207, 85, 0),
                "AR0800",
                area,
                geometry["connections"],
                lambda link: link["to"] != "AR0108",
                geometry["atlas"],
                streets,
                portals,
                target=doorstep,
            )
            self.assertEqual(area, path[-1]["to"])
            self.assertIn(doorstep, streets - portals)

    def testClassicStateCasesAndUnplayedAlternativesAreDistinct(self):
        prefix = "baldurs-gate-nadine-"
        ledger = json.loads((routes.ROOT / "tests/fixtures/baldurs_gate_city_ledger.json").read_text(encoding="utf-8"))
        entries = {row["id"]: row for row in ledger["entries"]}
        cases = {
            case.id.removeprefix(prefix): testName(case, case.classes[0]).split(".test_", 1)[1]
            for case in routes.CASES
            if case.id.startswith(prefix)
        }
        for state, roles in enumerate(
            (
                ("refused",),
                ("ordinary", "favorable", "stolen-reward"),
                ("ordinary", "favorable", "stolen-reward"),
                ("ordinary",),
                (),
                (),
                ("favorable", "stolen-reward"),
            )
        ):
            with self.subTest(state=state):
                row = entries[f"NADIN.DLG:classicState{state}"]
                self.assertCountEqual([cases[role] for role in roles], row["testStatus"]["nativeCases"])
        declared = {branch for case in routes.CASES for branch in case.branches}
        for key, helper in (
            ("legacyCompletedSave", "restoreNadineQuest"),
            ("companionAmulet", "itemShares"),
            ("unfavorableAfterDelivery", "nadineConversation"),
            ("euricDeadBeforeReward", "canQuestOutcome"),
        ):
            branch = "baldursGate.nadine." + key
            row = routes.PENDING_GAMEPLAY_OBLIGATIONS[branch]
            self.assertNotIn(branch, declared)
            self.assertIn(row["sourceId"], entries)
            self.assertIn(helper, row["callbacks"])
            self.assertEqual([], row["nativeCases"])
            self.assertEqual("partial", row["implementationStatus"])

    def testRegisteredRoutesUseTheNativeUiAndMapSourceCallbacks(self):
        expected = {"ordinary": "Warrior", "favorable": "Sorcerer", "refused": "Warrior", "stolen-reward": "Assasin"}
        cases = {
            case.id.removeprefix("baldurs-gate-nadine-"): case
            for case in routes.CASES
            if case.id.startswith("baldurs-gate-nadine-")
        }
        self.assertEqual(expected.keys(), cases.keys())
        for outcome, hero in expected.items():
            case = cases[outcome]
            self.assertTrue(case.isolated_gui)
            self.assertEqual(("baldursGate",), case.maps)
            self.assertEqual((hero,), case.classes)
            self.assertIs(case.run.func, routes.nadineRoute)
            self.assertEqual({"outcome": outcome}, case.run.keywords)
            branch = "baldursGate.nadine." + outcome
            self.assertEqual((branch,), case.branches)
            for name in ("talk", "nadineConversation", "euricConversation"):
                identity = "res/maps/baldursGate/script.py:BaldursGateDialog." + name
                self.assertEqual(
                    name != "euricConversation" or outcome != "refused", branch in routes.SOURCE_BRANCHES[identity]
                )

    def testTalkRequiresOrderedCompleteNativeReadersFromTheContactedSpeaker(self):
        first = {"kind": "nativeReader", "title": "Euric", "body": "First line"}
        second = {"kind": "nativeReader", "title": "Euric", "body": "Second line"}
        driver = SimpleNamespace(test=self, chooseUi=Mock(return_value={"panels": [first, second]}))
        with patch.object(routes, "approachCitySpeakerUi") as approach:
            routes.nadineTalk(driver, routes.EURIC, "First line", "Second line")
            approach.assert_called_once_with(driver, routes.EURIC, routes.NADINE_DOORSTEPS[routes.EURIC])
            driver.chooseUi.assert_called_once_with(routes.EURIC + "Dialog", "talk", dialogue_choices=[])
            for panels in (
                [second, first],
                [first],
                [first, second, first],
                [dict(first, title="Nadine"), second],
                [dict(first, kind="nativeChoice"), second],
            ):
                with self.subTest(panels=panels), self.assertRaises(AssertionError):
                    driver.chooseUi.return_value = {"panels": panels}
                    routes.nadineTalk(driver, routes.EURIC, "First line", "Second line")

    def testOwnershipRequiresOneRealUnstackedCopyAndRetainsIdentity(self):
        original = {"__handle__": 17, "plugin_citySourceItem": "AMUL14", "plugin_cityQuantity": 1}
        other = {"__handle__": 19, "plugin_citySourceItem": "RING10", "plugin_cityQuantity": 4}
        driver = SimpleNamespace(test=self, call=lambda obj, method, field: obj[field])
        with patch.object(routes, "alatosOwnedItems", return_value={"original": original, "unrelated": other}) as bags:
            self.assertEqual({"AMUL14": ("original", 17)}, routes.nadineItems(driver, "owner"))
            bags.assert_called_once_with(driver, "owner")
            for items in (
                {"original": original, "clone": dict(original, __handle__=20)},
                {"original": dict(original, plugin_cityQuantity=2)},
            ):
                with self.subTest(items=items), self.assertRaises(AssertionError):
                    bags.return_value = items
                    routes.nadineItems(driver, "owner")
