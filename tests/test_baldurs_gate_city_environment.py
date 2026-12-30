# Copyright (C) 2026 Andrzej Lis
# SPDX-License-Identifier: GPL-3.0-or-later
"""City-local environment artwork contracts; no native gameplay or original-art parity credit."""

from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path, PurePosixPath
import re
import unittest
from unittest.mock import patch

from scripts import build_baldurs_gate_city as builder
from tests.city_material_review import (
    REVIEWED_AREA_MATERIALS,
    REVIEWED_FLOOR_ACCENTS,
    normalizeFloorMaterials,
    reviewedMaterialCells,
    reviewedRecipes,
)

ROOT = Path(__file__).resolve().parents[1]
MAP_ROOT = ROOT / "res/maps/baldursGate"
# Test-owned source identities and old paths are independent of the production appearance table.
REVIEWED_BUILDING_TARGETS = {
    "timberHouse": {
        "cityAr0100Portal4": "AR0162",
        "cityAr0100Portal5": "AR0157",
        "cityAr0100Portal9": "AR0167",
        "cityAr0600Portal1": "AR0617",
        "cityAr0600Portal9": "AR0619",
        "cityAr0700Portal11": "AR0715",
        "cityAr0800Portal9": "AR0805",
        "cityAr1200Portal8": "AR1213",
        "cityAr1200Portal11": "AR1209",
        "cityAr1200Portal12": "AR1211",
        "cityAr1300Portal2": "AR1312",
        "cityAr1300Portal18": "AR0813",
    },
    "stoneTownhouse": {
        "cityAr0100Portal1": "AR0101",
        "cityAr0100Portal8": "AR0161",
        "cityAr0700Portal20": "AR0143",
        "cityAr0700Portal5": "AR0719",
        "cityAr0700Portal6": "AR0719",
    },
    "merchantShop": {
        "cityAr0800Portal8": "AR0803",
        "cityAr0800Portal11": "AR0809",
        "cityAr0800Portal12": "AR0810",
        "cityAr1100Portal3": "AR1115",
        "cityAr1100Portal6": "AR1112",
        "cityAr1100Portal13": "AR1116",
        "cityAr1100Portal14": "AR1117",
        "cityAr1300Portal6": "AR1320",
        "cityAr1300Portal8": "AR1302",
        "cityAr1300Portal9": "AR1302",
    },
    "innTavern": {
        "cityAr0100Portal7": "AR0116",
        "cityAr0200Portal9": "AR0119",
        "cityAr0300Portal3": "AR0114",
        "cityAr0300Portal4": "AR0103",
        "cityAr0700Portal3": "AR0720",
        "cityAr0700Portal4": "AR0720",
        "cityAr0800Portal5": "AR0154",
        "cityAr0800Portal10": "AR0705",
        "cityAr1100Portal2": "AR1113",
        "cityAr1100Portal8": "AR1109",
        "cityAr1200Portal7": "AR1215",
        "cityAr1300Portal1": "AR0105",
    },
    "magicShop": {"cityAr0800Portal6": "AR0703"},
    "temple": {"cityAr0200Portal1": "AR0002", "cityAr0600Portal7": "AR0131", "cityAr1200Portal5": "AR0609"},
    "cityGate": {"cityAr0800Boundary18": "AR0900"},
    "guardBarracks": {"cityAr1100Portal1": "AR0607"},
    "ducalPalace": {"cityAr0200Portal13": "AR0108"},
    "guildhall": {"cityAr1100Portal5": "AR0127", "cityAr1100Portal4": "AR0601", "cityAr0300Portal6": "AR0307"},
    "dockWarehouse": {
        "cityAr1200Portal9": "AR1207",
        "cityAr1200Portal10": "AR1208",
        "cityAr1300Portal11": "AR1303",
        "cityAr0700Portal2": "AR0721",
    },
}
REVIEWED_TILE_ASSETS = (
    "streetCobble",
    "flagstonePaving",
    "packedEarth",
    "grassCourtyard",
    "woodenFloor",
    "marbleFloor",
    "dungeonFlagstone",
    "sewerWalkway",
    "sewerWater",
    "riverWater",
    "stoneWall",
    "rockWall",
)


def reviewedEnvironmentAnimations():
    result = {
        name: (
            "maps/baldursGate/images/buildings/" + appearance,
            "images/misc/signpost" if appearance == "cityGate" else "images/buildings/town_hall",
        )
        for appearance, targets in REVIEWED_BUILDING_TARGETS.items()
        for name in targets
    }
    result.update(
        {
            "cityStreetTile": ("maps/baldursGate/images/tiles/streetCobble", "images/tiles/road"),
            "cityWallTile": ("maps/baldursGate/images/tiles/stoneWall", "images/tiles/wasteland"),
        }
    )
    return result


def normalizeDoorAnimations(config):
    for name, source in (("cityAr0111Door1", "AR0111#door1"), ("cityAr0200Door12", "AR0200#door12")):
        row = config[name]
        props = row["properties"]
        if (
            row["class"] != "BaldursGateDoor"
            or props["sourceDoor"] != source
            or props["open"]
            or props["animation"] != "maps/baldursGate/images/interactions/closedDoor"
        ):
            raise ValueError("Unexpected reviewed City door: " + name)
        props["animation"] = "images/misc/closed_door"


def normalizeEnvironmentAnimations(config):
    for name, (current, original) in reviewedEnvironmentAnimations().items():
        if config[name]["properties"].get("animation") != current:
            raise ValueError("Unexpected reviewed City environment animation: " + name)
        config[name]["properties"]["animation"] = original


def readJson(path):
    return json.loads(path.read_text(encoding="utf-8"))


class BaldursGateCityEnvironmentTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = readJson(ROOT / "tests/fixtures/baldurs_gate_city_source.json")
        cls.document, cls.config, cls.geometry = builder.compileCity(deepcopy(cls.source))

    def testOnlyTheTwoStandaloneDoorsUseStatefulArtAndTheirNativeCellsRemainAccessible(self):
        from tests.test_baldurs_gate_city_content import CityModel

        expected = {"cityAr0111Door1": ("AR0111", 1, True), "cityAr0200Door12": ("AR0200", 12, False)}
        prefix = "maps/baldursGate/images/interactions/"
        self.assertEqual(
            set(expected), {name for name, row in self.config.items() if row.get("class") == "BaldursGateDoor"}
        )
        self.assertEqual(
            {"images/interactions/closedDoor.png", "images/interactions/openDoor.png"},
            {
                row["path"]
                for row in self.document["assets"]
                if row["path"] in {"images/interactions/closedDoor.png", "images/interactions/openDoor.png"}
            },
        )
        model = CityModel(agility=18)
        model.resources.update(self.config)
        for name, (area, index, one_way) in expected.items():
            record = self.source["areas"][area]["doors"][index - 1]
            self.assertFalse(record["travel_trigger"])
            self.assertEqual(one_way, bool(record["flags"] & 32))
            door = model.createObject(name)
            model.game_map.addObject(door)
            dialog = model.dialog(door)
            self.assertEqual(prefix + "closedDoor", door.getStringProperty("animation"))
            if record["flags"] & 2:
                self.assertFalse(dialog.open())
                self.assertEqual(prefix + "closedDoor", door.getStringProperty("animation"))
                self.assertTrue(dialog.unlock())
            self.assertTrue(dialog.open())
            self.assertEqual(prefix + "openDoor", door.getStringProperty("animation"))
            self.assertTrue(door.getBoolProperty("canStep"))
            self.assertIs(dialog.close(), not one_way)
            self.assertEqual(prefix + ("openDoor" if one_way else "closedDoor"), door.getStringProperty("animation"))
            self.assertTrue(door.getBoolProperty("canStep"))
            old_state = dict(door.properties)
            door.setStringProperty("animation", "images/misc/closed_door")
            with patch.object(model.clock, "ensureCitySourceKillXp", return_value=True):
                list(model.clock.resumeAfterVerifiedLoadFlow())
            self.assertEqual(old_state, door.properties)

            search = self.source["areas"][area]["searchMap"]
            terrain = builder.rowsFromRuns(search)
            for state in ("open", "closed"):
                blocked = set(map(tuple, record[state + "_impeded"]))
                for column, row in {(x // 4, y * 12 // 64) for x, y in blocked}:
                    native_cell = {
                        (x, y)
                        for x in range(column * 4, min((column + 1) * 4, search["width"]))
                        for y in range(row * 64 // 12, min(math.ceil((row + 1) * 64 / 12), search["height"]))
                        if terrain[y][x] not in builder.BLOCKED_TERRAINS
                    }
                    self.assertEqual(bool(native_cell), bool(native_cell - blocked), (area, state, column, row))

    def testOnlyReviewedOutdoorLandmarksReceiveBuildingSprites(self):
        expected = reviewedEnvironmentAnimations()
        self.assertEqual(55, len(expected))
        actual = {
            name: row["properties"]["animation"]
            for name, row in self.config.items()
            if row.get("properties", {}).get("animation", "").startswith("maps/baldursGate/images/buildings/")
        }
        self.assertEqual(
            {name: paths[0] for name, paths in expected.items() if "Portal" in name or "Boundary" in name}, actual
        )
        for appearance, targets in REVIEWED_BUILDING_TARGETS.items():
            for name, destination in targets.items():
                with self.subTest(name=name):
                    row = self.config[name]
                    properties = row["properties"]
                    self.assertEqual("BaldursGatePortal", row["class"])
                    self.assertEqual(name[4:10].upper(), properties["sourceArea"])
                    self.assertEqual(destination, properties["destinationArea"])
                    self.assertEqual("exterior", self.source["areas"][properties["sourceArea"]]["classification"])
                    if appearance == "cityGate":
                        self.assertEqual("east", properties["sourceDirection"])
                    else:
                        self.assertEqual("interior", self.source["areas"][destination]["classification"])

    def testTwoExistingTileRecipesChangeOnlyTheirTextureReferences(self):
        self.assertNotIn("GroundTile", self.config, "City artwork must not shadow the global ground recipe")
        expected = {
            "cityStreetTile": {
                "class": "CTile",
                "properties": {
                    "animation": "maps/baldursGate/images/tiles/streetCobble",
                    "canStep": True,
                    "label": "City paving",
                    "tileType": "cityStreet",
                },
            },
            "cityWallTile": {
                "class": "CTile",
                "properties": {
                    "animation": "maps/baldursGate/images/tiles/stoneWall",
                    "canStep": False,
                    "label": "City masonry",
                    "tileType": "cityWall",
                },
            },
        }
        for name, row in expected.items():
            self.assertEqual(row, self.config[name])
        types = self.document["tilesets"][0]["tileproperties"]
        self.assertEqual("cityStreetTile", types["5"]["type"])
        self.assertEqual("GroundTile", types["9"]["type"])
        self.assertEqual("cityWallTile", types["11"]["type"])
        self.assertNotIn("staticTerrainData", self.document["properties"])
        normalized_document, normalized_config = deepcopy(self.document), deepcopy(self.config)
        normalizeFloorMaterials(normalized_document, normalized_config, self.geometry)
        for layer in normalized_document["layers"]:
            if layer["type"] == "tilelayer":
                self.assertEqual({6, 12} if layer["properties"]["level"] == "0" else {10, 12}, set(layer["data"]))

    def testEnvironmentPassIsDeterministicAndChangesNoNonAppearanceFields(self):
        self.assertTrue(callable(getattr(builder, "applyCityEnvironmentAppearances", None)))
        config = dict(reversed(list(deepcopy(self.config).items())))
        before, source = deepcopy(config), deepcopy(self.source)
        assets = builder.applyCityEnvironmentAppearances(source, config)
        self.assertEqual(assets, builder.applyCityEnvironmentAppearances(source, config))
        self.assertEqual(before, config)
        normalizeEnvironmentAnimations(before)
        normalizeEnvironmentAnimations(config)
        self.assertEqual(before, config)
        self.assertEqual(self.source, source)
        for name, (_current, original) in reviewedEnvironmentAnimations().items():
            config[name]["properties"]["animation"] = original
        legacy = deepcopy(config)
        builder.applyCityEnvironmentAppearances(source, config)
        normalizeEnvironmentAnimations(config)
        self.assertEqual(legacy, config)

    def testEnvironmentValidationFailsBeforeChangingAnyOtherTarget(self):
        for mutation in ("missing", "interior", "wrongClass", "wrongGate"):
            config, source = deepcopy(self.config), deepcopy(self.source)
            if mutation == "missing":
                del config["cityAr0200Portal13"]
            elif mutation == "interior":
                config["cityAr0200Portal13"]["properties"]["sourceArea"] = "AR0108"
            elif mutation == "wrongClass":
                config["cityWallTile"]["class"] = "RoadTile"
            else:
                config["cityAr0800Boundary18"]["properties"]["sourceDirection"] = "west"
            before = deepcopy(config)
            with self.subTest(mutation=mutation), self.assertRaisesRegex(ValueError, "Unreviewed City"):
                builder.applyCityEnvironmentAppearances(source, config)
            self.assertEqual(before, config)

    def testFrozenGameplayGuardStillDetectsNonVisualMutations(self):
        from tests.test_baldurs_gate_city_appearances import digest, withoutAppearance, GAMEPLAY_SHA256

        dialogs = builder.compileDialogs(self.config, readJson(ROOT / "tests/fixtures/baldurs_gate_city_quests.json"))
        for name, field, value in (
            ("cityStreetTile", "canStep", False),
            ("cityWallTile", "canStep", True),
            ("cityWallTile", "tileType", "water"),
            ("cityWallTile", "movementCost", 7),
            ("cityAr0200Portal13", "targetX", -999),
            ("cityAr0200Portal13", "locked", False),
            ("cityPoisonMarek1", "gold", 123456),
            ("cityPoisonMarek1", "sourceInventory", "city-json:[]"),
        ):
            config = deepcopy(self.config)
            config[name]["properties"][field] = value
            with self.subTest(name=name, field=field):
                if name == "cityWallTile":
                    # The blocked fallback is checked before the normalized gameplay digest is built.
                    with self.assertRaisesRegex(ValueError, "Unreviewed city material fallback"):
                        withoutAppearance(self.document, config, self.geometry, dialogs)
                    continue
                self.assertNotEqual(
                    GAMEPLAY_SHA256,
                    digest(withoutAppearance(self.document, config, self.geometry, dialogs)),
                )
        config = deepcopy(self.config)
        config["cityAr0200Portal13"]["properties"]["animation"] = "maps/baldursGate/images/buildings/timberHouse"
        with self.assertRaisesRegex(ValueError, "Unexpected reviewed City environment animation"):
            normalizeEnvironmentAnimations(config)
        document = deepcopy(self.document)
        document["layers"][0]["data"][0] = 6
        with self.assertRaisesRegex(ValueError, "Unreviewed city material cell assignment"):
            withoutAppearance(document, self.config, self.geometry, dialogs)

    def testDeclarationsIncludeAllTwentyFourEnvironmentAssetsAndAllTwelveTileTextures(self):
        expected = {
            "images/buildings/" + appearance + ".png" for appearance in (*REVIEWED_BUILDING_TARGETS, "ruinedTemple")
        } | {"images/tiles/" + appearance + ".png" for appearance in REVIEWED_TILE_ASSETS}
        assets = self.document["assets"]
        self.assertEqual(87, len(assets))
        self.assertEqual(assets, sorted(assets, key=lambda row: row["path"]))
        self.assertEqual(len(assets), len({row["path"] for row in assets}))
        environment = [row for row in assets if row["path"].startswith(("images/buildings/", "images/tiles/"))]
        self.assertEqual(expected, {row["path"] for row in environment})
        for row in environment:
            self.assertEqual({"path", "kind"}, set(row))
            self.assertEqual("file", row["kind"])
            path = PurePosixPath(row["path"])
            self.assertFalse(path.is_absolute())
            self.assertNotIn("..", path.parts)
            self.assertEqual(".png", path.suffix)
        active_tiles = {
            row["properties"]["animation"]
            for row in self.config.values()
            if row.get("properties", {}).get("animation", "").startswith("maps/baldursGate/images/tiles/")
        }
        self.assertEqual(
            {"maps/baldursGate/images/tiles/" + material for material in REVIEWED_TILE_ASSETS}, active_tiles
        )

    def testUndergroundAndGuildAccentsStayOnTheirSourceCells(self):
        manifest = readJson(ROOT / "docs/art/baldurs_gate_city_floor_materials.json")
        accents = {key: row["floorAccents"] for key, row in manifest["areas"].items() if "floorAccents" in row}
        expected_counts = {
            "AR0112": 231,
            "AR0123": 111,
            "AR0125": 9,
            "AR0153": 23,
            "AR0224": 4,
            "AR0225": 7,
            "AR0226": 4,
        }
        layers = {
            int(row["properties"]["level"]): row["data"]
            for row in self.document["layers"]
            if row["type"] == "tilelayer"
        }
        _, expected, _ = reviewedMaterialCells()
        palette = self.document["tilesets"][0]["tileproperties"]
        for area, (sample, material) in REVIEWED_FLOOR_ACCENTS.items():
            with self.subTest(area=area):
                x, y, level, width, height = self.geometry["atlas"][area]["bounds"]
                cells = [
                    row * self.document["width"] + column
                    for row in range(y, y + height)
                    for column in range(x, x + width)
                ]
                name = "cityMaterialGround" + material[0].upper() + material[1:] + "Tile"
                (gid,) = [int(key) + 1 for key, row in palette.items() if row["type"] == name]
                actual = [index for index in cells if layers[level][index] == gid]
                self.assertEqual(expected_counts[area], len(actual))
                self.assertEqual([index for index in cells if expected[level][index] == gid], actual)
                self.assertEqual({str(sample): material}, accents[area])
        self.assertEqual(set(expected_counts), set(accents))

    def testEveryDeclaredAreaHasAnExplicitMaterialDecisionAndEveryCellKeepsItsNativeSemantics(self):
        manifest = readJson(ROOT / "docs/art/baldurs_gate_city_floor_materials.json")
        assignments = {area: material for material, areas in REVIEWED_AREA_MATERIALS.items() for area in areas}
        self.assertEqual(212, len(assignments))
        self.assertEqual(set(self.source["areas"]), set(assignments))
        self.assertEqual(set(assignments), set(manifest["areas"]))
        self.assertFalse(manifest["originalArtworkParityEstablished"])
        self.assertEqual(
            hashlib.sha256((ROOT / manifest["sourceFixture"]).read_bytes()).hexdigest(), manifest["sourceFixtureSha256"]
        )
        for area, facts in self.source["areas"].items():
            with self.subTest(area=area):
                decision = manifest["areas"][area]
                self.assertEqual(assignments[area], decision["floorMaterial"])
                self.assertEqual(facts["sha256"], decision["areaSha256"])
                self.assertEqual(facts["searchMap"]["sha256"], decision["searchMapSha256"])
                self.assertEqual(facts["classification"], decision["classification"])
                self.assertIn("visual adaptation", decision["materialEvidence"])
        self.assertEqual(203, sum(row["classification"] != "exterior" for row in manifest["areas"].values()))
        document, config = deepcopy(self.document), deepcopy(self.config)
        normalizeFloorMaterials(document, config, self.geometry)
        self.assertEqual(self.config.keys() - config.keys(), {name for _base, name, _row in reviewedRecipes().values()})
        self.assertEqual(self.document["assets"], document["assets"])
        self.assertEqual(self.document["properties"], document["properties"])
        self.assertEqual(
            [row for row in self.document["layers"] if row["type"] == "objectgroup"],
            [row for row in document["layers"] if row["type"] == "objectgroup"],
        )

    def testMaterialConservationRejectsWrongAppearanceClassMovementAndAnyCellChange(self):
        old, expected, _baseline = reviewedMaterialCells()
        self.assertEqual(215040, sum(map(len, old.values())))
        for mutation in (
            "walkAppearance",
            "blockedAppearance",
            "outside",
            "materializedPadding",
            "missingAreaTile",
            "walkableDefault",
            "walkableOutOfBounds",
            "class",
            "canStep",
            "tileType",
            "movementCost",
            "image",
        ):
            document, config = deepcopy(self.document), deepcopy(self.config)
            layer = next(
                row for row in document["layers"] if row["type"] == "tilelayer" and row["properties"]["level"] == "1"
            )
            name = reviewedRecipes()[18][1]
            if mutation == "walkAppearance":
                index = expected[1].index(18)
                layer["data"][index] = 20
            elif mutation == "blockedAppearance":
                index = next(index for index, gid in enumerate(expected[1]) if gid in (26, 27, 28))
                layer["data"][index] = 12
            elif mutation == "outside":
                layer["data"][0] = 26
            elif mutation == "materializedPadding":
                layer["data"][expected[1].index(0)] = 12
            elif mutation == "missingAreaTile":
                layer["data"][expected[1].index(12)] = 0
            elif mutation == "walkableDefault":
                layer["properties"]["default"] = "cityStreetTile"
            elif mutation == "walkableOutOfBounds":
                layer["properties"]["outOfBounds"] = "cityStreetTile"
            elif mutation == "class":
                config[name]["class"] = "RoadTile"
            elif mutation == "image":
                document["tilesets"][0]["tiles"][-1]["image"] = "images/tiles/woodenFloor.png"
            else:
                config[name]["properties"][mutation] = {"canStep": False, "tileType": "road", "movementCost": 7}[
                    mutation
                ]
            with self.subTest(mutation=mutation), self.assertRaisesRegex(ValueError, "Unreviewed city material"):
                normalizeFloorMaterials(document, config, self.geometry)

    def testMaterialPassIsDeterministicAndUsesEveryExistingMaterialOnActualCells(self):
        document, config = deepcopy(self.document), deepcopy(self.config)
        builder.applyCityFloorMaterials(self.source, document, config, self.geometry)
        self.assertTrue(self.document == document, "Reapplying materials must preserve the complete map")
        self.assertTrue(self.config == config, "Reapplying materials must preserve every complete recipe")
        types = document["tilesets"][0]["tileproperties"]
        materials = {
            config[types[str(gid - 1)]["type"]]["properties"]["animation"].rsplit("/", 1)[1]
            for layer in document["layers"]
            if layer["type"] == "tilelayer"
            for gid in set(layer["data"])
            if gid != 0
        }
        self.assertEqual(set(REVIEWED_TILE_ASSETS), materials)
        self.assertEqual(0, document["tilesets"][0]["columns"])
        self.assertEqual(len(document["tilesets"][0]["tiles"]), document["tilesets"][0]["tilecount"])
        for row in document["tilesets"][0]["tiles"]:
            self.assertTrue((MAP_ROOT / row["image"]).is_file(), row)

    def testMaterialSourceAndRecipeRejectionsOccurBeforeAnyMutation(self):
        for mutation in ("areaMissing", "areaFingerprint", "searchFingerprint", "recipe", "class"):
            source, document, config = deepcopy(self.source), deepcopy(self.document), deepcopy(self.config)
            if mutation == "areaMissing":
                del source["areas"]["AR0125"]
            elif mutation == "areaFingerprint":
                source["areas"]["AR0125"]["sha256"] = "0" * 64
            elif mutation == "searchFingerprint":
                source["areas"]["AR0125"]["searchMap"]["sha256"] = "0" * 64
            elif mutation == "class":
                config["cityStreetTile"]["class"] = "RoadTile"
            else:
                config[reviewedRecipes()[18][1]]["properties"]["canStep"] = False
            before = deepcopy((document, config))
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                builder.applyCityFloorMaterials(source, document, config, self.geometry)
            self.assertEqual(before, (document, config))


class BaldursGateCityEnvironmentAssetTest(unittest.TestCase):
    def testGeneratedDoorFramesMatchTheReviewedSprites(self):
        for frame, expected in (
            ("closedDoor", "bb8eba391a7b6c1b2e8c080d04af0f1abf4380c01f9b6147b66ee6d2498fd3b5"),
            ("openDoor", "6630fea5943940d6857c12ff954eea626862f121be32a815780628e470d718fe"),
        ):
            data = (MAP_ROOT / "images" / "interactions" / (frame + ".png")).read_bytes()
            self.assertEqual(expected, hashlib.sha256(data).hexdigest())

    def testSundriesArtMatchesOneAuditedEntranceAndItsSourceFootprint(self):
        source = readJson(ROOT / "tests/fixtures/baldurs_gate_city_source.json")["areas"]["AR0800"]
        provenance = readJson(ROOT / "docs/art/baldurs_gate_sundries_landmark.json")
        (landmark,) = readJson(ROOT / "res/maps/baldursGate/data/landmarkArtwork.json")
        self.assertEqual(source["sha256"], provenance["eastAreSha256"])
        self.assertEqual(source["wedSha256"], provenance["eastDayWedSha256"])
        self.assertEqual(source["searchMap"]["sha256"], provenance["eastSearchMapSha256"])
        region = source["regions"][5]
        self.assertEqual(
            ("Door0703", "AR0703", [997, 1896, 1048, 1995]),
            (region["name"], region["destination"], region["bounding_box"]),
        )
        rows = builder.rowsFromRuns(source["searchMap"])
        width, height = landmark["width"], landmark["height"]
        left, top = landmark["origin"]
        columns = range(left, left + width)
        grid = []
        for y in range(top, top + height):
            grid.append(
                "".join(
                    (
                        "#"
                        if all(
                            v in builder.BLOCKED_TERRAINS
                            for row in rows[y * 64 // 12 : ((y + 1) * 64 + 11) // 12]
                            for v in row[x * 4 : (x + 1) * 4]
                        )
                        else "."
                    )
                    for x in columns
                )
            )
        self.assertEqual(
            [
                "...####...",
                ".########.",
                "##########",
                "##########",
                "##########",
                "##########",
                ".#########",
                "...#####..",
            ],
            grid,
        )
        self.assertEqual([width] * height, [len(row) for row in landmark["rows"]])
        expected = {
            f"r{y}c{x}.png" for y, row in enumerate(landmark["rows"]) for x, bit in enumerate(row) if bit == "1"
        }
        folder = ROOT / "res" / landmark["folder"]
        self.assertEqual(expected, {p.name for p in folder.iterdir()})
        for filename in expected:
            data = (folder / filename).read_bytes()
            self.assertEqual(b"\x89PNG\r\n\x1a\n", data[:8])
            self.assertEqual((64).to_bytes(4, "big") * 2, data[16:24], filename)

    def testPromptManifestMatchesEverySelectedPng(self):
        manifest = readJson(ROOT / "docs/art/baldurs_gate_city_environment_prompts.json")
        self.assertEqual(1, manifest["schemaVersion"])
        self.assertEqual(24, len(manifest["assets"]))
        expected = {
            "res/maps/baldursGate/" + row["path"]
            for row in readJson(MAP_ROOT / "map.json")["assets"]
            if row["path"].startswith(("images/buildings/", "images/tiles/"))
        }
        self.assertEqual(expected, {row["path"] for row in manifest["assets"]})
        self.assertEqual(24, len({row["sha256"] for row in manifest["assets"]}))
        for row in manifest["assets"]:
            with self.subTest(asset=row["id"]):
                relative = PurePosixPath(row["path"])
                self.assertFalse(relative.is_absolute())
                self.assertNotIn("..", relative.parts)
                raw = (ROOT / row["path"]).read_bytes()
                self.assertEqual(row["bytes"], len(raw))
                self.assertEqual(row["sha256"], hashlib.sha256(raw).hexdigest())
                self.assertEqual(row["path"].removeprefix("res/").removesuffix(".png"), row["animation"])
                self.assertTrue(row["creationPrompt"].strip())
                self.assertTrue(all(prompt.strip() for prompt in row["followupPrompts"]))
                self.assertFalse(row["pixelEditsAfterGeneration"])
        self.assertNotRegex(json.dumps(manifest), r"[A-Za-z]:[\\/]")

    def testPngsFitNativePixelBudgetAndUseNativeSafeCornerAlpha(self):
        try:
            from PIL import Image
        except ImportError as error:
            self.skipTest("Existing development Pillow dependency is unavailable: " + str(error))
        native = (ROOT / "src/gui/CTextureUtil.cpp").read_text(encoding="utf-8")
        limit = re.search(r"constexpr int MAX_ALPHA_MASK_PIXELS = ([\d']+);", native)
        self.assertIsNotNone(limit)
        pixel_budget = int(limit.group(1).replace("'", ""))
        assets = [
            row
            for row in readJson(MAP_ROOT / "map.json")["assets"]
            if row["path"].startswith(("images/buildings/", "images/tiles/"))
        ]
        self.assertEqual(24, len(assets))
        hashes = set()
        for row in assets:
            path = MAP_ROOT / row["path"]
            with self.subTest(path=row["path"]):
                self.assertTrue(path.is_file())
                raw = path.read_bytes()
                self.assertTrue(raw)
                sha = hashlib.sha256(raw).hexdigest()
                self.assertNotIn(sha, hashes)
                hashes.add(sha)
                with Image.open(path) as image:
                    image.load()
                    self.assertEqual("PNG", image.format)
                    self.assertGreater(image.width, 0)
                    self.assertGreater(image.height, 0)
                    self.assertLessEqual(image.width * image.height, pixel_budget)
                    rgba = image.convert("RGBA")
                    corners = [
                        rgba.getpixel(point)
                        for point in (
                            (0, 0),
                            (image.width - 1, 0),
                            (0, image.height - 1),
                            (image.width - 1, image.height - 1),
                        )
                    ]
                    if row["path"].startswith("images/tiles/"):
                        self.assertEqual((255, 255), rgba.getchannel("A").getextrema())
                        self.assertGreater(
                            len(set(corners)), 1, "Equal opaque corners trigger native color-key masking"
                        )
                    else:
                        self.assertEqual("RGBA", image.mode)
                        self.assertTrue(all(pixel[3] == 0 for pixel in corners))
                        self.assertEqual(0, rgba.getchannel("A").getextrema()[0])
                        self.assertGreater(rgba.getchannel("A").getextrema()[1], 0)


if __name__ == "__main__":
    unittest.main()
