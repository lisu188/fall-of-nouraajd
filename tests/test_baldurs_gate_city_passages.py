# Copyright (C) 2026 Andrzej Lis
# SPDX-License-Identifier: GPL-3.0-or-later
"""Verify source-linked city passage markers against actual map recipes and geometry."""

import hashlib
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
CITY = ROOT / "res/maps/baldursGate"
SEWERS = {"AR0224", "AR0225", "AR0226"}
THRESHOLD = "maps/baldursGate/images/passages/stoneThreshold"
GRATE = "maps/baldursGate/images/passages/sewerGrate"
ASCENT = "images/buildings/stairs_up"
DESCENT = "images/buildings/stairs_down"
# Independent ARE region audit and classic guide floor decisions for 498 travel markers.
REVIEWED_PASSAGES_SHA256 = "d45dddcc90f9071704e4920c20e3747cc7488d13fdb9ad9f4403a51a773886ef"


def readJson(path):
    return json.loads(path.read_text(encoding="utf-8"))


def normalizePassageAnimations(config):
    landmarks = readJson(ROOT / "docs/art/baldurs_gate_city_environment_mapping.json")["portalAssignments"]
    landmark_names = {row["object"] for row in landmarks}
    old_underground = SEWERS | {"AR0112", "AR0123", "AR0125", "AR0146"}
    reviewed = []
    for name, row in sorted(config.items()):
        props = row["properties"]
        if row.get("class") != "BaldursGatePortal" or not props.get("sourceRegion") or name in landmark_names:
            continue
        reviewed.append("|".join((name, props["sourceArea"], props["destinationArea"], props["animation"])))
        props["animation"] = DESCENT if props["sourceArea"] in old_underground else "images/buildings/town_hall"
    if hashlib.sha256("\n".join(reviewed).encode()).hexdigest() != REVIEWED_PASSAGES_SHA256:
        raise ValueError("Unexpected city passage appearance assignment")


class BaldursGatePassageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        config = readJson(CITY / "config.json")
        cls.portals = {name: row["properties"] for name, row in config.items() if row["class"] == "BaldursGatePortal"}
        cls.links = readJson(ROOT / "tests/fixtures/baldurs_gate_city_geometry.json")["connections"]
        cls.areas = readJson(ROOT / "tests/fixtures/baldurs_gate_city_source.json")["areas"]

    def testConnectedPortalsKeepTheirOriginalSourceAndDestinationAndLoseTownHalls(self):
        self.assertEqual(574, len(self.links))
        for link in self.links:
            with self.subTest(portal=link["object"]):
                props = self.portals[link["object"]]
                self.assertEqual((link["from"], link["to"]), (props["sourceArea"], props["destinationArea"]))
                self.assertEqual(link["target"], [props["targetX"], props["targetY"], props["targetZ"]])
                self.assertTrue(props["canStep"])
        self.assertFalse(any(p["animation"] == "images/buildings/town_hall" for p in self.portals.values()))

    def testStreetGratesHaveReturnAscentsAndKeepTheirSourceTriggerIdentity(self):
        street_grates, return_routes = [], []
        for props in self.portals.values():
            origin, destination = props["sourceArea"], props["destinationArea"]
            if self.areas[origin]["classification"] == "exterior" and destination in SEWERS:
                self.assertRegex(props["sourceEntrance"].lower(), r"^(?:extsew|exitsewr)\d+$")
                self.assertEqual(GRATE, props["animation"])
                street_grates.append((origin, destination))
            elif origin in SEWERS and self.areas[destination]["classification"] == "exterior":
                self.assertEqual(ASCENT, props["animation"])
                return_routes.append((destination, origin))
        self.assertEqual(41, len(street_grates))
        self.assertCountEqual(street_grates, return_routes)

    def testGuideFloorOrderingAndSourcePassages(self):
        pairs = {
            # The sixth floor of Ramazith's tower has a lower resref than the fifth.
            ("AR0142", "AR0138"): ASCENT,
            ("AR0138", "AR0142"): DESCENT,
            # Additional decks of the Low Lantern lie below its entrance.
            ("AR0133", "AR0134"): DESCENT,
            ("AR0134", "AR0133"): ASCENT,
            ("AR0601", "AR0603"): DESCENT,
            ("AR0603", "AR0601"): ASCENT,
            ("AR0705", "AR0706"): ASCENT,
            ("AR0114", "AR0115"): ASCENT,
            ("AR0002", "AR0200"): THRESHOLD,
            ("AR0151", "AR0153"): THRESHOLD,
            ("AR0225", "AR0224"): THRESHOLD,
            ("AR0100", "AR0200"): "images/misc/signpost",
        }
        for pair, expected in pairs.items():
            with self.subTest(pair=pair):
                self.assertEqual(
                    {expected},
                    {p["animation"] for p in self.portals.values() if (p["sourceArea"], p["destinationArea"]) == pair},
                )

    def testSavedPortalArtRestoresOnlyMatchingLegacyInstancesOnce(self):
        from tests.test_baldurs_gate_city_content import CityModel

        model = CityModel()
        index = (CITY / "data/passageArtwork.json").read_text(encoding="utf-8")
        model.getResourcesProvider = Mock()
        model.getResourcesProvider.return_value.load.return_value = index
        names = ("cityAr0002Portal1", "cityAr0004Portal2", "cityAr0100Portal6", "cityAr0125Portal1")
        installed = {}
        for name in names:
            p = self.portals[name]
            portal = model.createObject("BaldursGatePortal")
            portal.setStringProperty("name", name)
            portal.setStringProperty("sourceRegion", p["sourceRegion"])
            portal.setStringProperty("animation", "images/buildings/town_hall")
            portal.setBoolProperty("locked", True)
            model.game_map.addObject(portal)
            installed[name] = portal
        wrong_source, custom, underground = (installed[name] for name in names[1:])
        wrong_source.setStringProperty("sourceRegion", "AR0004#region77")
        custom.setStringProperty("animation", "customDoor")
        underground.setStringProperty("animation", DESCENT)
        with patch.object(model.game_map, "getObjectByName", wraps=model.game_map.getObjectByName) as lookup:
            model.clock.restorePassageArtwork()
            self.assertEqual(498, lookup.call_count)
            model.clock.restorePassageArtwork()
            self.assertEqual(498, lookup.call_count)
        model.getResourcesProvider.return_value.load.assert_called_once_with(
            "maps/baldursGate/data/passageArtwork.json"
        )
        self.assertEqual(THRESHOLD, installed[names[0]].getStringProperty("animation"))
        self.assertEqual("images/buildings/town_hall", wrong_source.getStringProperty("animation"))
        self.assertEqual("customDoor", custom.getStringProperty("animation"))
        self.assertEqual(THRESHOLD, underground.getStringProperty("animation"))
        self.assertTrue(all(portal.getBoolProperty("locked") for portal in installed.values()))

    def testCityPassageArtMatchesDeclaredFilesProvenanceAndNativePixelBudget(self):
        from PIL import Image

        records = readJson(ROOT / "docs/art/baldurs_gate_city_passages.json")["assets"]
        declared = {row["path"] for row in readJson(CITY / "map.json")["assets"] if "images/passages/" in row["path"]}
        self.assertEqual({row["path"] for row in records}, declared)
        used = {props["animation"] for props in self.portals.values()}
        for record in records:
            path = CITY / record["path"]
            with self.subTest(file=record["path"]), Image.open(path) as image:
                self.assertIn("maps/baldursGate/" + record["path"].removesuffix(".png"), used)
                self.assertEqual(record["bytes"], path.stat().st_size)
                self.assertEqual(record["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
                self.assertEqual(("PNG", "RGBA", tuple(record["size"])), (image.format, image.mode, image.size))
                self.assertLessEqual(image.width * image.height, 4_000_000)
                self.assertGreater(image.getchannel("A").getextrema()[1], 240)
                for x in (0, image.width - 1):
                    for y in (0, image.height - 1):
                        self.assertEqual(0, image.getpixel((x, y))[3])
