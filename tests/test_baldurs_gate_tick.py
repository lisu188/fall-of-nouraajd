# Copyright (C) 2026 Andrzej Lis
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tick's four original dialogue paths, driven through the authored Talk callback."""

import json
import unittest
from pathlib import Path

from tests.gameplay_routes_baldurs_gate import TICK_REPLIES

from tests.test_baldurs_gate_city_content import CityModel


class TickConversationTest(unittest.TestCase):
    def begin(self):
        model = CityModel()
        actor = model.actor("Tick", "AR0200", sourceDialogue="TICK", sourceCreature="TICK")
        dialog = model.dialog(actor)
        return model, actor, dialog

    def play(self, dialog, replies):
        trace = []
        flow = dialog.talkFlow()
        response = None
        answers = iter(replies)
        while True:
            try:
                request = flow.send(response)
            except StopIteration:
                self.assertEqual([], list(answers))
                return trace
            args = request["args"]
            if request["operation"] == "showReader":
                self.assertEqual("Tick", args[-2])
                trace.append(args[-1])
                response = None
            else:
                self.assertEqual("gui.showChoice", request["operation"])
                choices = json.loads(args[1])
                trace.append([row["id"] for row in choices])
                response = next(answers)

    def testAllOriginalEdgesAreReachableThroughTheRegisteredRoutes(self):
        fixture = Path(__file__).parent / "fixtures" / "baldurs_gate_city_classic_patch.json"
        original = json.loads(fixture.read_bytes())["resources"]["TICK.DLG"]
        self.assertEqual("db0690e139d1f4d22edd82c2de6012a1f58c63d741e6bfd318d16232710c61da", original["classicSha256"])
        states = original["classicStates"]
        self.assertEqual([18864, 18867, 18870, 18871, 18872, 18875], [state["speakerRef"] for state in states])
        reached = set()
        for replies, _, _ in TICK_REPLIES.values():
            state = 0
            for reply in replies:
                edges = {str(edge["edge"]): edge for edge in states[state]["edges"]}
                edge = edges[reply]
                self.assertFalse(edge["escapeArea"])
                reached.add(edge["edge"])
                state = edge["nextState"]
            (terminal,) = states[state]["edges"]
            self.assertTrue(terminal["escapeArea"])
            self.assertIsNone(terminal["nextState"])
            reached.add(terminal["edge"])
        self.assertEqual(set(range(9)), reached)

    def testLedgerConnectsTheSpecificNorthWardActorToEveryPlayablePath(self):
        fixture = Path(__file__).parent / "fixtures" / "baldurs_gate_city_ledger.json"
        entries = {row["id"]: row for row in json.loads(fixture.read_bytes())["entries"]}
        actor = entries["AR0200#actor49:conversation"]
        self.assertEqual(["cityAr0200Actor49Dialog"], actor["implementation"]["targets"])
        self.assertEqual(["talk", "tickConversation"], actor["implementation"]["callbacks"])
        graph = entries[actor["facts"]["sourceGraph"]]
        self.assertEqual("partial", graph["implementation"]["status"])
        self.assertEqual({"baldurs-gate-tick-" + path for path in TICK_REPLIES}, set(graph["facts"]["nativeCases"]))

    def testOriginalPathsAndSharedSewerDirections(self):
        endings = {}
        for first, second, available, ending in (
            ("0", "2", ["2", "3"], "dictionary"),
            ("0", "3", ["2", "3"], "grates"),
            ("1", "6", ["6", "7"], "grates"),
            ("1", "7", ["6", "7"], "kid"),
        ):
            with self.subTest(first=first, second=second):
                model, actor, dialog = self.begin()
                before = (model.player.getGold(), model.player.getNumericProperty("exp"))
                trace = self.play(dialog, (first, second))
                self.assertEqual(5, len(trace))
                self.assertEqual(["0", "1"], trace[1])
                self.assertEqual(available, trace[3])
                self.assertIn(ending, trace[-1].lower())
                self.assertEqual(endings.setdefault(ending, trace[-1]), trace[-1])
                self.assertTrue(actor.getBoolProperty("plugin_cityDeparted"))
                self.assertIsNone(model.game_map.getObjectByName(actor.getName()))
                model.clock.applySchedules()
                self.assertIsNone(model.game_map.getObjectByName(actor.getName()))
                self.assertEqual([], self.play(dialog, ()))
                self.assertEqual(before, (model.player.getGold(), model.player.getNumericProperty("exp")))
                self.assertEqual([], list(model.player.getQuests()))
        self.assertEqual(3, len(set(endings.values())))

    def testInterruptionWhileReadingCannotRetireAnAbsentActor(self):
        model, actor, dialog = self.begin()
        flow = dialog.talkFlow()
        self.assertEqual("showReader", next(flow)["operation"])
        model.game_map.removeObject(actor)
        with self.assertRaises(StopIteration) as done:
            flow.send(None)
        self.assertFalse(done.exception.value)
        self.assertFalse(actor.getBoolProperty("plugin_cityDeparted"))

    def testCancelledChoicesKeepTickAvailableAndRestartAtGreeting(self):
        for replies in ((None,), ("1", None), ("0", "7")):
            with self.subTest(replies=replies):
                model, actor, dialog = self.begin()
                interrupted = self.play(dialog, replies)
                self.assertFalse(actor.getBoolProperty("plugin_cityDeparted"))
                self.assertIs(actor, model.game_map.getObjectByName(actor.getName()))
                finished = self.play(dialog, ("1", "6"))
                self.assertEqual(interrupted[0], finished[0])
                self.assertTrue(actor.getBoolProperty("plugin_cityDeparted"))
