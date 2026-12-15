# Copyright (C) 2026 Andrzej Lis
# SPDX-License-Identifier: GPL-3.0-or-later
"""City ARE container identities, exact appearance assignments, and legacy upgrade bounds."""

from collections import Counter
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import struct
import unittest
from unittest.mock import Mock

from scripts.audit_baldurs_gate_city_containers import containerRecords

ROOT = Path(__file__).resolve().parents[1]
MAP = ROOT / "res/maps/baldursGate"
LOCAL = "maps/baldursGate/images/interactions/"
EXPECTED = {
    1: LOCAL + "clothBag",
    2: LOCAL + "woodenChest",
    3: LOCAL + "woodenDrawers",
    4: LOCAL + "gearPile",
    5: LOCAL + "woodenTable",
    6: LOCAL + "woodenShelves",
    8: LOCAL + "nonvisible",
    9: LOCAL + "openSpellbook",
    10: "maps/baldursGate/images/npc/corpse",
    11: LOCAL + "woodenBarrel",
    12: LOCAL + "shippingCrate",
}


def readJson(path):
    return json.loads(path.read_text(encoding="utf-8"))


def normalizeContainerAnimations(config):
    areas = readJson(ROOT / "tests/fixtures/baldurs_gate_city_container_types.json")["areas"]
    for code, evidence in areas.items():
        for index, kind in enumerate(evidence["types"], 1):
            props = config[f"cityAr{code[2:]}Container{index}"]["properties"]
            if props["sourceContainer"] != f"{code}#container{index}" or props["animation"] != EXPECTED[kind]:
                raise ValueError(f"Unexpected City container appearance for {code} slot {index}")
            if kind != 2:
                props["animation"] = "images/misc/chest"


class BaldursGateContainerArtworkTest(unittest.TestCase):
    def testTypeWordDoesNotReadAdjacentLockDifficulty(self):
        data = bytearray(0x11C + 2 * 0xC0)
        data[:8] = b"AREAV1.0"
        struct.pack_into("<IH", data, 0x70, 0x11C, 2)
        for i, kind in enumerate((3, 11)):
            row = 0x11C + i * 0xC0
            data[row : row + 4] = b"Spot"
            struct.pack_into("<HHHH", data, row + 32, 87, 22, kind, 100)
        self.assertEqual(
            [("Spot", [87, 22], 3), ("Spot", [87, 22], 11)],
            containerRecords(data, hashlib.sha256(data).hexdigest()),
        )
        with self.assertRaisesRegex(ValueError, "fingerprint"):
            containerRecords(data, "changed")
        truncated = data[:-1]
        with self.assertRaises(ValueError):
            containerRecords(truncated, hashlib.sha256(truncated).hexdigest())

    def testSourceCountsCurrentRecipesAndLegacyIndexAgree(self):
        audit = readJson(ROOT / "tests/fixtures/baldurs_gate_city_container_types.json")
        source = readJson(ROOT / "tests/fixtures/baldurs_gate_city_source.json")
        config = readJson(MAP / "config.json")
        self.assertFalse(audit["originalParityEstablished"])
        self.assertEqual(212, len(audit["areas"]))
        self.assertEqual(source["areas"].keys(), audit["areas"].keys())
        counts = Counter()
        groups = {}
        for code, area in audit["areas"].items():
            self.assertEqual(source["areas"][code]["sha256"], area["sha256"])
            self.assertEqual(len(source["areas"][code]["containers"]), len(area["types"]))
            counts.update(area["types"])
            for index, kind in enumerate(area["types"], 1):
                row = config[f"cityAr{code[2:]}Container{index}"]
                self.assertEqual("BaldursGateContainer", row["class"])
                self.assertEqual(f"{code}#container{index}", row["properties"]["sourceContainer"])
                self.assertEqual(EXPECTED[kind], row["properties"]["animation"])
                if kind != 2:
                    groups.setdefault(EXPECTED[kind], {}).setdefault(code, []).append(index)
        self.assertEqual({1: 31, 2: 92, 3: 139, 4: 1, 5: 114, 6: 148, 8: 7, 9: 1, 10: 7, 11: 138, 12: 53}, counts)
        self.assertEqual(groups, readJson(MAP / "data/containerArtwork.json"))
        patch = audit["classicPatch14315"]
        self.assertEqual(
            {"AR0109": 2, "AR0111": 1, "AR0145": 3, "AR0146": 0},
            {code: evidence["matchedNamesAndTypes"] for code, evidence in patch.items()},
        )
        self.assertEqual([2], patch["AR0109"]["differentPositions"])
        normalizeContainerAnimations(config)

    def testLegacyUpgradePreservesObjectStateAndSkipsMissingOrReplacedSlots(self):
        from tests.test_baldurs_gate_city_content import CityModel

        model = CityModel()
        provider = Mock()
        provider.load.return_value = (MAP / "data/containerArtwork.json").read_text(encoding="utf-8")
        model.getResourcesProvider = lambda: provider
        objects = []
        for name, key, animation in (
            ("cityAr0004Container1", "AR0004#container1", "images/misc/chest"),
            ("cityAr0006Container2", "AR0006#container2", "images/custom/shelf"),
            ("cityAr0100Container1", "AR0100#container4", "images/misc/chest"),
        ):
            obj = model.createObject("BaldursGateContainer")
            obj.setStringProperty("name", name)
            obj.properties.update(
                sourceContainer=key,
                animation=animation,
                contents="city-json:[]",
                locked=False,
                trapped=False,
                plugin_cityLooted=True,
            )
            model.game_map.addObject(obj)
            objects.append(obj)
        before = [deepcopy(obj.properties) for obj in objects]
        model.game_map.getObjectByName = Mock(wraps=model.game_map.getObjectByName)
        model.clock.restoreContainerArtwork()
        self.assertEqual(639, model.game_map.getObjectByName.call_count)
        self.assertEqual(639, len({call.args[0] for call in model.game_map.getObjectByName.call_args_list}))
        model.clock.restoreContainerArtwork()
        self.assertEqual(639, model.game_map.getObjectByName.call_count)
        before[0]["animation"] = EXPECTED[3]
        self.assertEqual(before, [obj.properties for obj in objects])
        provider.load.assert_called_once_with("maps/baldursGate/data/containerArtwork.json")

    def testContainerArtworkRunsOnceOnlyAfterVerifiedCityLoad(self):
        from tests.test_baldurs_gate_city_content import CityModel

        model = CityModel()
        provider = Mock()
        provider.load.side_effect = lambda path: (ROOT / "res" / path).read_text(encoding="utf-8")
        model.getResourcesProvider = lambda: provider
        model.game_map.setStringProperty("mapName", "other")
        list(model.clock.resumeAfterVerifiedLoadFlow())
        provider.load.assert_not_called()
        model.game_map.setStringProperty("mapName", "baldursGate")
        list(model.clock.resumeAfterVerifiedLoadFlow())
        list(model.clock.resumeAfterVerifiedLoadFlow())
        self.assertCountEqual(
                [("maps/baldursGate/data/containerArtwork.json",), ("maps/baldursGate/data/passageArtwork.json",)],
                [call.args for call in provider.load.call_args_list],
            )

    def testNewPngsAreVisibleAndDistinctExceptForSourceNonvisible(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow is required to decode the artwork")

        hashes = set()
        for kind, animation in EXPECTED.items():
            if not animation.startswith(LOCAL):
                continue
            path = ROOT / "res" / (animation + ".png")
            with self.subTest(path=path.name), Image.open(path) as image:
                self.assertEqual("RGBA", image.mode)
                self.assertLessEqual(image.width * image.height, 4000000)
                alpha = image.getchannel("A")
                if kind == 8:
                    self.assertIsNone(alpha.getbbox())
                else:
                    self.assertIsNotNone(alpha.getbbox())
                    self.assertEqual(255, alpha.getextrema()[1])
                    for x in (0, image.width - 1):
                        for y in (0, image.height - 1):
                            self.assertEqual(0, alpha.getpixel((x, y)))
            hashes.add(hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertEqual(len({path for path in EXPECTED.values() if path.startswith(LOCAL)}), len(hashes))
