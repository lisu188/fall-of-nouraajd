# Copyright (C) 2026 Andrzej Lis
# SPDX-License-Identifier: GPL-3.0-or-later
"""Ducal Palace basement original placement and separately identified EE supporting behavior."""

import json
from pathlib import Path
import tempfile
import unittest

from scripts import audit_baldurs_gate_ducal_captive as audit

ROOT = Path(__file__).resolve().parents[1]


def read(relative):
    return json.loads((ROOT / relative).read_text(encoding="utf-8"))


class DucalCaptiveSourceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = read("tests/fixtures/baldurs_gate_ducal_captive.json")

    def testRequiresExactOriginalPatchAreaBeforeOpeningEE(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "AR0111.ARE"
            path.write_bytes(b"AREA V1.0")
            with self.assertRaisesRegex(ValueError, "original international 1.1.4315"):
                audit.auditCaptive(path, directory)
        facts = self.source
        placement = facts["classicPlacement"]
        self.assertEqual(audit.PATCH_AREA_SHA256, placement["areaSha256"])
        self.assertEqual(
            ("AR0111#actor4", "SLAVE4", [996, 278]),
            (placement["sourceId"], placement["creature"], placement["position"]),
        )
        self.assertEqual(0xFFFFFFFF, placement["schedule"])
        self.assertEqual(["FLAM7", "FLAM7", "FLAM9"], facts["eeAreaActorCodes"])
        self.assertFalse(facts["originalParityEstablished"])
        self.assertTrue(all(row["origin"] == "key_biff" for row in facts["resources"].values()))
        lock = facts["classicContainerLock"]
        self.assertEqual(
            ("AR0111#container1", [375, 1009], 100, 90, True),
            (
                lock["sourceId"],
                lock["position"],
                lock["originalDifficulty"],
                lock["eeDifficulty"],
                lock["otherParsedFieldsEqual"],
            ),
        )

    def testOriginalExecutableAndEnglishFeedbackIdentifyBothHundredLockFailures(self):
        with tempfile.TemporaryDirectory() as directory:
            wrong = Path(directory) / "wrong.exe"
            wrong.write_bytes(b"MZ")
            with self.assertRaisesRegex(ValueError, "BGMain.exe"):
                audit.auditOriginalLock(wrong, wrong, [])
        original = self.source["originalEngineLock"]
        self.assertEqual(
            (audit.PATCH_ENGINE_SHA256, 5022720), (original["engine"]["sha256"], original["engine"]["size"])
        )
        english = original["englishTlk"]
        self.assertEqual((audit.PATCH_TLK_SHA256, 3100553), (english["sha256"], english["size"]))
        self.assertEqual((0x26, 0x4C8), (original["load"]["areaLockOffset"], original["load"]["objectLockOffset"]))
        for action, success, failure in (("pick", 16517, 16518), ("bash", 9916, 9914)):
            record = original["actions"][action]
            self.assertEqual((0x4C8, 100), (record["objectLockOffset"], record["rejectAtOrAbove"]))
            self.assertEqual((success, failure), (record["success"]["strref"], record["failure"]["strref"]))
            self.assertEqual(record["success"]["dispatcherVA"], record["failure"]["dispatcherVA"])
        used = {s["speakerStrref"] for s in self.source["dialogueStates"]}
        used.update(
            e["replyStrref"] for s in self.source["dialogueStates"] for e in s["edges"] if e["replyStrref"] is not None
        )
        self.assertEqual(used | {16517, 16518, 9914, 9916}, {int(k) for k in english["strrefs"]})
        self.assertTrue(all(text["length"] and len(text["sha256"]) == 64 for text in english["strrefs"].values()))

    def testActorCarriesNothingAndHasIndependentFiveStateSixEdgeDialogue(self):
        facts = self.source
        creature = facts["creature"]
        self.assertEqual("835b279052a6c33899dde32b2e24a44f8f5858aab1f048b8c0a71af5997a242a", creature["sha256"])
        self.assertEqual(
            "8004f567c4e13c838c01aca43e398954c20792674c41ba6a41f5482405fb3322",
            facts["resources"]["SLAVE4.DLG"]["sha256"],
        )
        self.assertEqual(
            (2, 2, 7, 0, [], 0),
            tuple(creature[k] for k in ("hit_points", "max_hit_points", "kill_xp", "gold", "items", "effect_count")),
        )
        states = facts["dialogueStates"]
        self.assertEqual([1, None, None, 0, None], [s["triggerIndex"] for s in states])
        self.assertEqual(
            ["True", "StateCheck"], [s["entryConditions"][0]["op"] for s in states if s["entryConditions"]]
        )
        self.assertEqual([1, 2, None, None, None, None], [e["target"]["state"] for s in states for e in s["edges"]])
        self.assertEqual(list(range(6)), [e["index"] for s in states for e in s["edges"]])
        self.assertTrue(all(not e["actions"] and e["journalStrref"] is None for s in states for e in s["edges"]))

    def testShippedCaptiveUsesSupportedPluginPropertiesAndOnlyReachableDialogue(self):
        config = read("res/maps/baldursGate/config.json")
        actor = config["cityAr0111Actor4"]["properties"]
        self.assertEqual(self.source["classicPlacement"]["areaSha256"], actor["plugin_cityOriginalAreaSha256"])
        self.assertEqual(self.source["creature"]["sha256"], actor["plugin_cityCreatureSha256"])
        self.assertEqual((141, 52, 1), tuple(actor["plugin_citySourcePlacement" + axis] for axis in "XYZ"))
        authored = config["cityAr0111Actor4Dialog"]["properties"]["states"]
        self.assertEqual(
            {"ENTRY", "FORGE", "WORK", "FREE", "CHARMED"}, {row["properties"]["stateId"] for row in authored}
        )
        text = {row["properties"]["stateId"]: row["properties"]["text"].lower() for row in authored}
        self.assertEqual(4420, self.source["dialogueStates"][0]["speakerStrref"])
        self.assertIn("forge", text["FORGE"])
        self.assertNotIn("forge", text["ENTRY"])
        warning = self.source["dialogueStates"][4]
        self.assertIsNone(warning["triggerIndex"])
        self.assertFalse(
            any(edge["target"]["state"] == 4 for row in self.source["dialogueStates"] for edge in row["edges"])
        )

    def testOriginalHundredLockRefusesStrengthAndAgilityWhileRetainingSourceLoot(self):
        chest = read("res/maps/baldursGate/config.json")["cityAr0111Container1"]["properties"]
        self.assertEqual(self.source["classicContainerLock"]["originalDifficulty"], chest["sourceLockDifficulty"])
        self.assertTrue(chest["forbidForcing"])
        self.assertTrue(chest["forbidPicking"])
        self.assertEqual(0, chest["sourceBreakDifficulty"])
        contents = json.loads(chest["contents"].removeprefix("city-json:"))
        self.assertEqual(9560, next(row for row in contents if row["item"] == "MISC07")["charges"][0])

    def testIndependentMinePaymentAndAllWeightedScriptResponsesRetainTheirRecords(self):
        source = self.source
        self.assertEqual(["SLAVE", "RUNENEMY", "NONE", "NONE", "WTASIGHT"], source["creature"]["scripts"])
        self.assertEqual(
            {"SLAVE": 1, "RUNENEMY": 2, "WTASIGHT": 6}, {k: len(v) for k, v in source["scriptBlocks"].items()}
        )
        for blocks in source["scriptBlocks"].values():
            for block in blocks:
                self.assertEqual(
                    [row["sourceId"] for row in block["actions"]],
                    [i for r in block["responses"] for i in r["actionIds"]],
                )
                self.assertTrue(all(response["weight"] > 0 for response in block["responses"]))
        block = source["scriptBlocks"]["SLAVE"][0]
        self.assertEqual("GLOBALFREESLAV", block["conditions"][0]["strings"][0])
        self.assertEqual("DestroySelf", block["actions"][0]["operation"])
        self.assertEqual(
            [
                {"op": "TakePartyGold", "args": [100]},
                {"op": "SetGlobal", "args": ["FREESLAV", "GLOBAL", 1]},
                {"op": "EscapeArea", "args": []},
            ],
            source["outsideMineProducer"]["actions"],
        )
