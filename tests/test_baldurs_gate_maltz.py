# Copyright (C) 2026 Andrzej Lis
# SPDX-License-Identifier: GPL-3.0-or-later
"""Maltz's original shop binding and the actual generated dialogue graph."""

import json
from pathlib import Path
import unittest

from scripts.build_baldurs_gate_city_dialogs import prepareStores
from tests.test_baldurs_gate_city_content import CityModel

ROOT = Path(__file__).resolve().parents[1]
ACTOR = "cityAr0803Actor1"


class MaltzOriginalShopTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = json.loads((ROOT / "res/maps/baldursGate/config.json").read_bytes())
        cls.source = json.loads((ROOT / "tests/fixtures/baldurs_gate_city_source.json").read_bytes())

    def testSpeakProceedsToTheOriginalSharedWeaponStockOnEveryVisit(self):
        self.assertEqual(["TAV0810"], self.source["references"]["MALTZ.DLG"]["storeReferences"])
        self.assertEqual("STO1112", self.config[ACTOR]["properties"]["sourceStore"])
        dialog = self.config[ACTOR + "Dialog"]["properties"]
        self.assertEqual("STO1112", dialog["sourceStore"])
        states = {row["properties"]["stateId"]: row["properties"] for row in dialog["states"]}
        speak = next(
            row["properties"] for row in states["ENTRY"]["options"] if row["properties"].get("action") == "talk"
        )
        self.assertNotIn("condition", speak)
        self.assertEqual("stock0", speak["nextStateId"])
        self.assertIn("Maltz", dialog["talkText"])
        self.assertEqual("buyStoreSto11120", states["stock0"]["options"][0]["properties"]["action"])

    def testLegacyMaltzUsesTheNewDialogAndSharesFiniteStockWithTheOtherStorekeeper(self):
        model = CityModel()
        stores = prepareStores(self.source["stores"], self.source["items"])
        model.clock.setStringProperty("storeDefinitions", json.dumps(stores))
        owner = model.actor("Maltz", "AR0803", sourceStore="TAV0810", sourceDialogue="MALTZ")
        dialog = model.dialog(owner)
        configured = self.config[ACTOR + "Dialog"]["properties"]
        dialog.setStringProperty("sourceStore", configured["sourceStore"])
        dialog.setStringProperty("talkText", configured["talkText"])
        for count in (1, 2):
            dialog.talk()
            self.assertEqual(configured["talkText"], model.readers[-1][-1])
            self.assertEqual(count, owner.getNumericProperty("plugin_cityTalkCount"))
        row = stores["STO1112"]["stock"][0]
        self.assertEqual(("AX1H01", 5, 7), (row["item"], row["stock"], row["price"]))
        model.player.addGold(100)
        start = model.player.getGold()
        self.assertFalse(dialog.canUseStore("TAV0810"))
        self.assertTrue(dialog.buyStock("STO1112", 0))
        peer = model.dialog(model.actor("Storekeep", "AR1112", sourceStore="STO1112"))
        for _ in range(4):
            self.assertTrue(peer.buyStock("STO1112", 0))
        self.assertFalse(dialog.buyStock("STO1112", 0))
        self.assertEqual(start - 35, model.player.getGold())
        self.assertEqual(5, model.game_map.getNumericProperty("plugin_cityStockSold_STO1112_0"))

    def testLedgerKeepsBothSourceVersionsAndTheActualShopCallback(self):
        ledger = json.loads((ROOT / "tests/fixtures/baldurs_gate_city_ledger.json").read_bytes())
        entry = next(row for row in ledger["entries"] if row["id"] == "MALTZ.DLG:behavior")
        self.assertEqual(
            {
                "182e4ff80334bd9fe649d989be399bac2e719119fc5b1fbbd35eeb62cdba1e53",
                "fd1bb110cdb586ae35467745bd69fffebc69abc4b97dc0d7dd99b156dc99cdcd",
            },
            {item["sha256"] for item in entry["evidence"]},
        )
        self.assertEqual(["TAV0810"], entry["facts"]["enhancedEditionStoreReferences"])
        self.assertEqual({"action": "StartStore", "customer": "LastTalkedToBy()", "store": "STO1112"}, entry["effects"])
        self.assertEqual([ACTOR], entry["implementation"]["targets"])
        self.assertEqual(["baldurs-gate-maltz-shop_Warrior"], entry["testStatus"]["nativeCases"])
