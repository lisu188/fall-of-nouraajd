# Copyright (C) 2026 Andrzej Lis
# SPDX-License-Identifier: GPL-3.0-or-later
import json
import unittest

from tests.test_baldurs_gate_city_content import CityModel


class ScarAudienceTest(unittest.TestCase):
    def setUp(self):
        self.makeCity()

    def makeCity(self):
        self.city = CityModel()
        self.world = self.city.game_map
        self.scar = self.npc("cityAr0607ScriptActorScar", "SCAR", "Scar", "AR0607")
        self.duke = self.npc("cityAr0608ScriptActorDeltan", "DELTAN", "Duke Eltan", "AR0608")
        self.city.clock.setStringProperty(
            "scarAudienceLocations",
            json.dumps({"street": [14, 14, 0], "hero": [4, 5, 1], "scar": [5, 5, 1], "duke": [5, 6, 1]}),
        )

    def npc(self, name, creature, label, area):
        actor = self.city.actor(label, area, sourceCreature=creature, sourceDialogue=creature)
        self.world.removeObject(actor)
        actor.setStringProperty("name", name)
        self.world.addObject(actor)
        return actor

    def testBridgeHistoriesMoveOneScarOutsideWithoutPlayingOptionalQuests(self):
        for history in ("denied", "declined"):
            with self.subTest(history=history):
                self.makeCity()
                start = self.npc("cityStart", "", "Gate", "AR0800")
                dialog = self.city.dialog(start)
                self.assertTrue(dialog.recordScarBridgeHistory(history))
                self.assertFalse(dialog.recordScarBridgeHistory("declined"))
                self.assertEqual(8, self.world.getNumericProperty("plugin_cityScarMission"))
                self.assertEqual("AR1100", self.scar.getStringProperty("sourceArea"))
                self.assertEqual(
                    "notStarted", self.world.getStringProperty("plugin_cityQuest_scarSewers") or "notStarted"
                )
                self.assertFalse(self.city.dialog(self.duke).canAcceptQuest("eltanIronThrone"))

    def testNothingToReportAndSecondRefusalAllowReturnWithoutSewerCredit(self):
        dialog = self.city.dialog(self.scar)
        self.assertTrue(dialog.acceptQuest("scarSevenSuns"))
        self.assertTrue(dialog.scarAnswer("noFindings"))
        self.assertFalse(dialog.scarAnswer("noFindings"))
        self.assertEqual("closedUnsolved", self.world.getStringProperty("plugin_cityQuest_scarSevenSuns"))
        self.assertEqual(5, self.world.getNumericProperty("plugin_cityScarMission"))
        dialog = self.city.dialog(self.scar)
        self.assertTrue(dialog.scarAnswer("refuse"))
        self.assertTrue(dialog.scarAnswer("persist"))
        self.assertEqual(6, self.world.getNumericProperty("plugin_cityScarMission"))
        self.assertTrue(dialog.scarAnswer("refuseAgain"))
        self.assertTrue(dialog.scarAnswer("accept"))
        self.assertFalse(dialog.scarAnswer("accept"))
        self.assertEqual("AR0608", self.world.getStringProperty("activeSimulationRegion"))
        self.assertEqual("notStarted", self.world.getStringProperty("plugin_cityQuest_scarSewers") or "notStarted")
        self.assertTrue(self.city.dialog(self.duke).canAcceptQuest("eltanIronThrone"))

    def testVerifiedFindingsAndRefusalOfSewerWorkDoNotRepeatRewards(self):
        dialog = self.city.dialog(self.scar)
        self.assertTrue(dialog.acceptQuest("scarSevenSuns"))
        self.assertNotIn("reportAndStop", dialog.scarChoices())
        self.world.setStringProperty("plugin_citySourceGlobals", json.dumps({"GLOBAL": {"CheckedSevenSuns": 2}}))
        gold, exp = self.city.player.getGold(), self.city.player.getNumericProperty("exp")
        self.assertTrue(dialog.scarAnswer("reportAndStop"))
        self.assertEqual(gold + 4000, self.city.player.getGold())
        self.assertEqual(exp + 5000, self.city.player.getNumericProperty("exp"))
        self.assertFalse(dialog.scarAnswer("reportAndStop"))
        self.assertEqual("completed", self.world.getStringProperty("plugin_cityQuest_scarSevenSuns"))
        self.makeCity()
        dialog = self.city.dialog(self.scar)
        self.world.setStringProperty("plugin_cityQuest_scarDoppelgangers", "completed")
        self.assertTrue(dialog.scarAnswer("declineSewers"))
        self.assertFalse(dialog.canAcceptQuest("scarSewers"))
        self.assertFalse(self.world.getStringProperty("plugin_cityQuest_scarSewers"))

    def testFailedClearancePaysOnceAndOffersSewerAssignmentImmediatelyOrOnReturn(self):
        for final_answer, brief in (("declineSewers", False), ("declineSewers", True), ("acceptSewerJob", True)):
            with self.subTest(final_answer=final_answer, brief=brief):
                self.makeCity()
                dialog = self.city.dialog(self.scar)
                self.world.setStringProperty("plugin_cityQuest_scarDoppelgangers", "active")
                gold, exp = self.city.player.getGold(), self.city.player.getNumericProperty("exp")
                self.assertFalse(dialog.canAcceptQuest("scarSewers"))
                self.assertTrue(dialog.scarAnswer("failedClearance"))
                self.assertFalse(dialog.scarAnswer("failedClearance"))
                dialog = self.city.dialog(self.scar)
                self.assertEqual("closedUnsolved", self.world.getStringProperty("plugin_cityQuest_scarDoppelgangers"))
                if brief:
                    self.assertTrue(dialog.scarAnswer("hearSewerJob"))
                    self.assertFalse(dialog.scarAnswer("hearSewerJob"))
                self.assertTrue(dialog.scarAnswer(final_answer))
                self.assertFalse(dialog.scarAnswer(final_answer))
                accepted = final_answer == "acceptSewerJob"
                self.assertEqual(gold + 2000 + (300 if accepted else 0), self.city.player.getGold())
                self.assertEqual(exp, self.city.player.getNumericProperty("exp"))
                self.assertEqual("active" if accepted else "", self.world.getStringProperty("plugin_cityQuest_scarSewers"))
                self.assertEqual(0 if accepted else 5, self.world.getNumericProperty("plugin_cityScarMission"))

    def testScarDeathRequiresRealIdentityAndUpstairsArrivalAndIsConsumedOnce(self):
        decoy = self.city.actor("Scar", "AR0607", sourceCreature="SCAR")
        self.city.kill(decoy)
        self.assertEqual(0, self.world.getNumericProperty("plugin_cityScarKilled"))
        self.city.kill(self.scar)
        self.assertEqual(1, self.world.getNumericProperty("plugin_cityScarKilled"))
        self.city.clock.observeScarArrival("AR1100")
        self.assertFalse(self.city.dialog(self.duke).canAcceptQuest("eltanIronThrone"))
        self.city.clock.observeScarArrival("AR0608")
        self.assertEqual(2, self.world.getNumericProperty("plugin_cityScarKilled"))
        self.city.clock.observeScarArrival("AR0608")
        self.assertTrue(self.city.dialog(self.duke).canAcceptQuest("eltanIronThrone"))
        self.assertEqual(2, self.world.getNumericProperty("plugin_cityScarKilled"))
