# Copyright (C) 2026 Andrzej Lis
# SPDX-License-Identifier: GPL-3.0-or-later
"""City appearance source/model and resource checks; these do not award native or source-parity credit."""

from copy import deepcopy
from functools import lru_cache
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts import build_baldurs_gate_city as builder
from tests.city_item_art_review import normalizeItemAnimations
from tests.test_baldurs_gate_city_environment import normalizeEnvironmentAnimations
from tests.city_material_review import normalizeFloorMaterials

ROOT = Path(__file__).resolve().parents[1]
MAP_ROOT = ROOT / "res/maps/baldursGate"
PREFIX = "maps/baldursGate/images/npc/"
# Reviewed Fenten dialogue, Harbor delivery consumption and the independent Tamoko source dialogue union.
GAMEPLAY_SHA256_WITH_SEVEN_SUNS = "92886760d2bc896e419c81ae354718c8482c6a3947e1ef778d40c7dc636d8aad"


def readJson(path):
    return json.loads(path.read_text(encoding="utf-8"))


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def sourceActors(config):
    return {
        name: row
        for name, row in config.items()
        if row.get("properties", {}).get("sourceCreature")
        and (
            row.get("class") == "CCreature"
            or (row.get("class") == "BaldursGateContainer" and row["properties"].get("sourceCorpse"))
        )
    }


@lru_cache(maxsize=1)
def previousMaltzDialog():
    """Build the previous store pages with the same inventory and pricing rules."""
    quests = readJson(builder.QUESTS)
    del quests["classicStoreDialogs"]
    _, config, _ = builder.compileCity(readJson(builder.SOURCE), quests)
    return config["cityAr0803Actor1Dialog"]


def verifiedMaltzDefinitions(config):
    """Check the complete #1744 exception before comparing the older snapshots."""
    clock = config["cityClock"]["properties"]
    definitions = json.loads(clock["questDefinitions"].removeprefix("city-json:"))
    if clock["questDefinitions"] != "city-json:" + json.dumps(definitions, separators=(",", ":")):
        raise ValueError("Noncanonical city quest encoding")
    actor = config["cityAr0803Actor1"]["properties"]
    reviewed = [definitions.pop("classicStoreDialogs"), actor["sourceStore"], config["cityAr0803Actor1Dialog"]]
    if digest(reviewed) != "12a8444b3b2c3fd68047637ebadd575622de67e01d4632b6dd71d5ea430f6183":
        raise ValueError("Unreviewed change to Maltz's store or dialogue")
    return definitions


def projectMaltzShop(config):
    definitions = verifiedMaltzDefinitions(config)
    clock = config["cityClock"]["properties"]
    actor = config["cityAr0803Actor1"]["properties"]
    clock["questDefinitions"] = "city-json:" + json.dumps(definitions, separators=(",", ":"))
    actor["sourceStore"] = "TAV0810"
    config["cityAr0803Actor1Dialog"] = deepcopy(previousMaltzDialog())


# Only these former area-code placeholders changed names in #1745.
NAMED_INTERIORS = """
AR0004 AR0005 AR0006 AR0007 AR0008 AR0009 AR0010 AR0011 AR0012 AR0013 AR0014 AR0015 AR0016 AR0017 AR0018 AR0019
AR0020 AR0021 AR0155 AR0156 AR0159 AR0160 AR0163 AR0164 AR0165 AR0166 AR0169 AR0170 AR0302 AR0303 AR0304 AR0305
AR0306 AR0707 AR0708 AR0709 AR0710 AR0711 AR0712 AR0713 AR0714 AR0717 AR0718 AR0722 AR0723 AR0801 AR0802 AR0807
AR0808 AR0811 AR0812 AR1101 AR1102 AR1103 AR1104 AR1105 AR1106 AR1107 AR1108 AR1110 AR1201 AR1202 AR1203 AR1204
AR1205 AR1206 AR1210 AR1301 AR1304 AR1305 AR1306 AR1307 AR1308 AR1309 AR1310 AR1311 AR1314 AR1315 AR1316 AR1317
""".split()


def projectInteriorNames(config, geometry, dialogs):
    """Verify the reviewed names, migration index and directions before restoring the old labels."""
    index = config.pop("cityInteriorLabels")
    clock = config["cityClock"]["properties"]
    if digest(index) != "0a4d42b125e57e9deaca99e52a1704443b0d010a7b5d4ef988e0b46f4a9733a2":
        raise ValueError("Unreviewed interior name or portal index")
    if clock.pop("plugin_cityInteriorLabelsCurrent") is not True:
        raise ValueError("Missing new-game interior name marker")
    atlas = geometry["atlas"]
    if clock["areaAtlas"] != "city-json:" + json.dumps(atlas, separators=(",", ":")):
        raise ValueError("Runtime and geometry area names disagree")
    names = json.loads(index["properties"]["plugin_cityInteriorNames"].removeprefix("city-json:"))
    for code in NAMED_INTERIORS:
        name = names[code]["label"]
        if atlas[code]["label"] != name:
            raise ValueError("Unexpected interior name for " + code)
        atlas[code]["label"] = code
        for key in names[code]["portals"]:
            portal = config[key]["properties"]
            label = "Passage to " + name
            if portal["destinationArea"] != code or portal["label"] != label:
                raise ValueError("Unexpected destination or name on " + key)
            portal["label"] = "Passage to " + code
            if key + "Dialog" in dialogs:
                dialog = dialogs[key + "Dialog"]["properties"]
                entry = dialog["states"][0]["properties"]
                if dialog["actorId"] != key or dialog["speaker"] != label or entry["text"] != label:
                    raise ValueError("Unexpected entrance dialogue on " + key)
                dialog["speaker"] = entry["text"] = portal["label"]
    clock["areaAtlas"] = "city-json:" + json.dumps(atlas, separators=(",", ":"))


def withoutAppearance(document, config, geometry, dialogs):
    document, config = deepcopy(document), deepcopy(config)
    projectMaltzShop(config)
    geometry, dialogs = deepcopy(geometry), deepcopy(dialogs)
    projectInteriorNames(config, geometry, dialogs)
    document.pop("assets", None)
    normalizeFloorMaterials(document, config, geometry)
    normalizeEnvironmentAnimations(config)
    normalizeItemAnimations(config)
    for row in sourceActors(config).values():
        row["properties"].pop("animation", None)
    # Compare against the pre-AR0111 gameplay digest only after verifying the complete added records.
    captive = "cityAr0111Actor4"
    layer = next(layer for layer in document["layers"] if layer["name"] == "City objects 1")
    addition = [config.pop(captive), config.pop(captive + "Dialog"), layer["objects"].pop()]
    if digest(addition) != "865cb696cc689a1b98d04e0d34589307d59f4588111027cb69f23cfe8593d3e9":
        raise ValueError("Unreviewed palace captive, dialogue, or placement")
    document["nextobjectid"] -= 1
    chest = config["cityAr0111Container1"]["properties"]
    if (chest["sourceLockDifficulty"], chest["forbidPicking"], chest["forbidForcing"]) != (100, True, True):
        raise ValueError("Unreviewed palace basement lock")
    chest.update(sourceLockDifficulty=90, forbidPicking=False, forbidForcing=False)
    return {"map": document, "config": config, "geometry": geometry, "dialogs": dialogs}


class BaldursGateCityAppearanceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = readJson(ROOT / "tests/fixtures/baldurs_gate_city_source.json")
        cls.quests = readJson(ROOT / "tests/fixtures/baldurs_gate_city_quests.json")
        cls.document, cls.config, cls.geometry = builder.compileCity(deepcopy(cls.source))
        cls.dialogs = builder.compileDialogs(cls.config, cls.quests)

    def requireAppearanceHelper(self):
        self.assertTrue(callable(getattr(builder, "applyCityAppearances", None)), "A final appearance pass is required")
        return builder.applyCityAppearances

    def testItemAndChestArtTargetsMatchAuditedSourceIdentities(self):
        self.assertEqual(
            "maps/baldursGate/images/items/understandingTomeV2",
            self.config["cityItemBook08"]["properties"]["animation"],
        )
        config = deepcopy(self.config)
        normalizeItemAnimations(config)
        classes = {name: row["class"] for name, row in config.items()}
        self.assertEqual("BaldursGateUnderstandingTome", classes["cityItemBook08"])
        self.assertEqual(
            {"images/misc/chest"},
            {
                config["cityAr0004Container1"]["properties"]["animation"],
                config["cityAr0006Container1"]["properties"]["animation"],
            },
        )

    def testItemArtCannotHideSwappedChestIdentitiesOrAClosedSpriteOnAnOpenDoor(self):
        chest = "maps/baldursGate/images/interactions/woodenChest"
        door = "maps/baldursGate/images/interactions/closedDoor"
        swapped = deepcopy(self.config)
        swapped["cityAr0006Container1"]["properties"]["animation"] = "images/misc/chest"
        swapped["cityAr0004Container1"]["properties"]["animation"] = chest
        with self.assertRaisesRegex(ValueError, "chest identities"):
            normalizeItemAnimations(swapped)
        swapped = deepcopy(self.config)
        source_door = next(row for row in swapped.values() if row["class"] == "BaldursGateDoor")
        source_door["properties"]["animation"] = door
        with self.assertRaisesRegex(ValueError, "Unreviewed city interaction"):
            normalizeItemAnimations(swapped)

    def testNamedActorsUseAuditedRolesInsteadOfOneSharedHumanSprite(self):
        expected = {
            "cityAr0100Actor43": "guardMan",
            "cityAr0002Actor1": "priestMan",
            "cityAr0105Actor2": "priestWoman",
            "cityAr0100Actor3": "nobleMan",
            "cityAr0012Actor1": "boy",
            "cityAr0162Actor1": "girl",
            "cityAr0004Actor1": "elfMan",
            "cityAr0132Actor2": "elfWoman",
            "cityAr0157Actor1": "dwarfMan",
            "cityAr0167Actor1": "dwarfWoman",
            "cityAr0116Actor5": "halflingMan",
            "cityCampaignNpc1": "halflingWoman",
            "cityCampaignNpc13": "gnomeMan",
            "cityAr0005Actor2": "cat",
            "cityAr0224Actor10": "rat",
            "cityAr0706Actor1": "merchantWoman",
            "cityAr0153Actor5": "rogueWoman",
            "cityAr0703Actor2": "mageMan",
        }
        for name, role in expected.items():
            with self.subTest(actor=name, role=role):
                self.assertEqual(PREFIX + role, self.config[name]["properties"]["animation"])
        self.assertEqual("CATP", self.config["cityAr0005Actor2"]["properties"]["sourceCreature"])
        self.assertEqual("Angel the Cat", self.config["cityAr0005Actor2"]["properties"]["label"])

    def testGuardAndStorePrecedencePreserveActualSourcePresentationAndDisguises(self):
        guard = self.config["cityAr0100Actor43"]["properties"]
        priest = self.config["cityAr0002Actor1"]["properties"]
        self.assertEqual("FLAMGATE", guard["sourceCreature"])
        self.assertEqual("PRIHEL", priest["sourceCreature"])
        self.assertEqual(PREFIX + "guardMan", guard["animation"])
        self.assertEqual(PREFIX + "priestMan", priest["animation"])
        expected = {
            "cityAr0706Actor1": ("ALYTH", "merchantWoman"),
            "cityAr0153Actor5": ("BLACKL", "rogueWoman"),
            "cityAr0703Actor2": ("HALBAZ", "mageMan"),
        }
        for name, (code, role) in expected.items():
            with self.subTest(actor=name):
                properties = self.config[name]["properties"]
                self.assertEqual(code, properties["sourceCreature"])
                self.assertTrue(properties.get("sourceStore") or properties.get("sourceStores"))
                self.assertEqual(PREFIX + role, properties["animation"])
        for suffix in ("", "1", "2", "3", "4", "5"):
            with self.subTest(disguise=suffix):
                properties = self.config["cityAr0108ScriptActorNoblpa" + suffix]["properties"]
                self.assertEqual("NOBLPA" + suffix, properties["sourceCreature"])
                self.assertEqual(PREFIX + "nobleMan", properties["animation"])
        self.assertFalse(
            any("player" in row["properties"]["animation"].lower() for row in sourceActors(self.config).values())
        )

    def testFinalPassReachesTheActualPoisonFactoryClonesAndTheSourceCorpse(self):
        from tests.test_baldurs_gate_city_content import CityModel

        expected = {
            "cityPoisonMarek1": ("MAREK1", "mageMan"),
            "cityPoisonLothander": ("LOTHAN", "rogueMan"),
            "cityPoisonTenya2": ("TENYA2", "priestWoman"),
        }
        model = CityModel()
        model.resources.update(deepcopy(self.config))
        instances = []
        for name, (code, role) in expected.items():
            with self.subTest(factory=name):
                properties = self.config[name]["properties"]
                self.assertEqual(code, properties["sourceCreature"])
                self.assertEqual(name, properties["sourceActor"])
                self.assertEqual(PREFIX + role, properties["animation"])
                instance = model.createObject(name)
                instances.append(instance)
                self.assertEqual(code, instance.getStringProperty("sourceCreature"))
                self.assertEqual(PREFIX + role, instance.getStringProperty("animation"))
        self.assertEqual(3, len({id(instance) for instance in instances}))
        corpses = [
            row["properties"]
            for row in self.config.values()
            if row.get("class") == "BaldursGateContainer"
            and row.get("properties", {}).get("sourceCreature")
            and row["properties"].get("sourceCorpse")
        ]
        self.assertEqual(1, len(corpses))
        self.assertEqual("EMITAR2", corpses[0]["sourceCreature"])
        self.assertEqual(PREFIX + "corpse", corpses[0]["animation"])

    def testShopProjectionRejectsChangedStockActionsAndStoreOwnership(self):
        for name in ("cityAr0803Actor1", "cityAr0803Actor1Dialog"):
            with self.subTest(name=name):
                config = deepcopy(self.config)
                props = config[name]["properties"]
                if name.endswith("Dialog"):
                    props["states"][1]["properties"]["options"][0]["properties"]["action"] = "talk"
                else:
                    props["sourceStore"] = "TAV0810"
                with self.assertRaisesRegex(ValueError, "Maltz"):
                    projectMaltzShop(config)

    def testInteriorProjectionRejectsMisdirectedDoorsAndEditedDialogue(self):
        key = "cityAr0100Portal10"
        for field in ("destinationArea", "label", "speaker", "text"):
            with self.subTest(field=field):
                config, geometry, dialogs = deepcopy((self.config, self.geometry, self.dialogs))
                dialog = dialogs[key + "Dialog"]["properties"]
                if field in ("label", "destinationArea"):
                    config[key]["properties"][field] = "AR0004"
                elif field == "speaker":
                    dialog[field] = "Different speaker"
                else:
                    dialog["states"][0]["properties"][field] = "Different reply"
                with self.assertRaisesRegex(ValueError, key):
                    projectInteriorNames(config, geometry, dialogs)

    def testOnlySourceActorAppearanceAndDeclaredAssetsDifferFromFrozenGameplay(self):
        actors = sourceActors(self.config)
        self.assertEqual(1328, len(actors.keys() - {"citySevenSunsRevealedDoppss"}))
        self.assertEqual(PREFIX + "commonerMan", actors["cityAr0111Actor4"]["properties"]["animation"])
        self.assertEqual(PREFIX + "doppelganger", actors["citySevenSunsRevealedDoppss"]["properties"]["animation"])
        self.assertEqual(
            GAMEPLAY_SHA256_WITH_SEVEN_SUNS,
            digest(withoutAppearance(self.document, self.config, self.geometry, self.dialogs)),
            "Actor identity, ownership, stats, placement, schedules, quests, dialogue and collision must remain intact",
        )
        apply = self.requireAppearanceHelper()
        config = deepcopy(self.config)
        name = "cityPoisonMarek1"
        config[name]["properties"].update(
            gold=321,
            sourceInventory='city-json:[{"item":"DAGG01","sourceIndex":7}]',
            sourceSchedule=12345,
        )
        config[name]["properties"]["baseStats"]["properties"]["strength"] = 91
        before = deepcopy(config)
        apply(self.source, config)
        for key, row in sourceActors(before).items():
            row["properties"].pop("animation")
            changed = deepcopy(config[key])
            changed["properties"].pop("animation")
            self.assertEqual(row, changed, key)
        untouched = self.config.keys() - sourceActors(self.config).keys()
        self.assertEqual({key: before[key] for key in untouched}, {key: config[key] for key in untouched})

    def testHarborDeliveryExtendsFrozenGameplayOnlyAtAuditedConsumption(self):
        baseline = withoutAppearance(self.document, self.config, self.geometry, self.dialogs)
        properties = baseline["config"]["cityClock"]["properties"]
        quests = json.loads(properties["questDefinitions"].removeprefix("city-json:"))
        delivery = next(row for row in quests["quests"] if row["id"] == "rescueEltan")
        complete = next(row for row in delivery["outcomes"] if row["id"] == "complete")
        self.assertEqual([{"anyOf": ["MISC55"], "count": 1, "consume": True}], complete["effects"]["takeItems"])
        del complete["effects"]["takeItems"][0]["consume"]
        self.assertEqual(
            "Delivery consumes the portable body; source journals, EltanMove/BroughtEltan and the returned Duke remain pending.",
            delivery["acceptanceGaps"].pop(),
        )
        properties["questDefinitions"] = "city-json:" + json.dumps(quests, separators=(",", ":"))
        self.assertEqual("7c6146fb23ed3469a4694b012d0cf5039779f601036864015bfadd723847e133", digest(baseline))

    def testAppearanceCoverageIsCompleteStableAndIndependentOfInputOrdering(self):
        apply = self.requireAppearanceHelper()
        groups = builder.CITY_APPEARANCE_SOURCE_GROUPS
        codes = [code for values in groups.values() for code in values]
        self.assertEqual(425, len(codes))
        self.assertEqual(len(codes), len(set(codes)))
        self.assertEqual(
            {row["properties"]["sourceCreature"] for row in sourceActors(self.config).values()}, set(codes) | {"SLAVE4"}
        )
        source = deepcopy(self.source)
        source["creatures"] = dict(reversed(list(source["creatures"].items())))
        before_source = deepcopy(source)
        config = dict(reversed(list(deepcopy(self.config).items())))
        reversed_groups = {key: list(reversed(values)) for key, values in reversed(list(groups.items()))}
        with patch.object(builder, "CITY_APPEARANCE_SOURCE_GROUPS", reversed_groups):
            assets = apply(source, config)
        self.assertEqual(self.config, config)
        self.assertEqual([row for row in self.document["assets"] if row["path"].startswith("images/npc/")], assets)
        self.assertEqual(before_source, source)
        self.assertEqual(assets, apply(source, config), "Reapplying appearance must be idempotent")

    def testSourceFingerprintOrDuplicateEvidenceFailsBeforeChangingActorState(self):
        apply = self.requireAppearanceHelper()
        for mutation in ("changed", "added", "removed"):
            with self.subTest(mutation=mutation):
                source = deepcopy(self.source)
                if mutation == "changed":
                    source["creatures"]["CATP"]["sha256"] = "0" * 64
                elif mutation == "added":
                    source["creatures"]["UNREVIEWED"] = deepcopy(source["creatures"]["CATP"])
                else:
                    del source["creatures"]["CATP"]
                config = deepcopy(self.config)
                before = deepcopy(config)
                with self.assertRaisesRegex(ValueError, "CRE fingerprints"):
                    apply(source, config)
                self.assertEqual(before, config)
        groups = deepcopy(builder.CITY_APPEARANCE_SOURCE_GROUPS)
        groups[("UNREVIEWED", "MALE")] = ["CATP"]
        config = deepcopy(self.config)
        before = deepcopy(config)
        with patch.object(builder, "CITY_APPEARANCE_SOURCE_GROUPS", groups):
            with self.assertRaisesRegex(ValueError, "Duplicate source appearance"):
                apply(self.source, config)
        self.assertEqual(before, config)

        reviewed = {
            code: appearance for appearance, codes in builder.CITY_APPEARANCE_SOURCE_GROUPS.items() for code in codes
        }
        unreviewed = sorted(self.source["creatures"].keys() - reviewed.keys())
        self.assertEqual(146, len(unreviewed))
        with self.assertRaisesRegex(ValueError, "Unaudited City appearance for " + unreviewed[0]):
            builder.cityActorAppearance({"sourceCreature": unreviewed[0]}, self.source, reviewed)

    def testDeclaredAssetsExactlyCoverAllStaticMapLocalActorReferences(self):
        assets = self.document.get("assets")
        self.assertIsInstance(assets, list)
        assets = [row for row in assets if row["path"].startswith("images/npc/")]
        self.assertEqual(41, len(assets))
        self.assertEqual(assets, sorted(assets, key=lambda row: row["path"]))
        paths = [row["path"] for row in assets]
        self.assertEqual(len(paths), len(set(paths)))
        expected = set()
        for row in sourceActors(self.config).values():
            animation = row["properties"]["animation"]
            self.assertFalse(animation.endswith(".png"), "The animation provider appends the extension")
            if animation.startswith(PREFIX):
                expected.add(animation.removeprefix("maps/baldursGate/") + ".png")
            else:
                self.assertTrue((ROOT / "res" / (animation + ".png")).is_file(), animation)
        self.assertEqual(expected, set(paths))
        for row in assets:
            self.assertEqual({"path", "kind"}, set(row))
            self.assertEqual("file", row["kind"])
            path = PurePosixPath(row["path"])
            self.assertFalse(path.is_absolute())
            self.assertNotIn("..", path.parts)
            self.assertEqual(("images", "npc"), path.parts[:2])
            self.assertEqual(".png", path.suffix)

    def testProductionDeclaredAssetStagingCopiesExactFixtureBytesAndOnlyDeclaredFiles(self):
        assets = self.document.get("assets")
        self.assertIsInstance(assets, list)
        self.assertEqual(41, sum(row["path"].startswith("images/npc/") for row in assets))
        self.assertEqual(73, len(assets))
        cmake_source = (ROOT / "CMakeLists.txt").read_text(encoding="utf-8")
        match = re.search(r"(?ms)^function\(stage_map_declared_assets map_name\).*?^endfunction\(\)", cmake_source)
        self.assertIsNotNone(match)
        registered = re.search(r"set\(GAME_STAGED_MAPS\s+(.*?)\)", cmake_source, flags=re.DOTALL)
        self.assertIsNotNone(registered)
        self.assertIn("baldursGate", registered.group(1).split())
        self.assertIn("install(DIRECTORY res/maps DESTINATION fall-of-nouraajd)", cmake_source)
        cmake = [shutil.which("cmake")] if shutil.which("cmake") else [sys.executable, "-m", "cmake"]
        # Exercise the new item and interaction PNGs themselves through the production CMake copy hook.
        payload = b"synthetic city appearance staging fixture\x00\xff"
        with tempfile.TemporaryDirectory(prefix="city-appearance-staging-") as temporary:
            root = Path(temporary)
            source, staged = root / "source", root / "build"
            map_root = source / "res/maps/baldursGate"
            map_root.mkdir(parents=True)
            (map_root / "map.json").write_text(json.dumps({"assets": assets}), encoding="utf-8")
            for row in assets:
                target = map_root / row["path"]
                target.parent.mkdir(parents=True, exist_ok=True)
                data = (
                    (MAP_ROOT / row["path"]).read_bytes()
                    if row["path"].startswith(("images/items/", "images/interactions/"))
                    else payload
                )
                target.write_bytes(data)
            (map_root / "images/npc/notDeclared.png").write_bytes(payload)
            (source / "CMakeLists.txt").write_text(
                "cmake_minimum_required(VERSION 3.20)\nproject(cityAppearanceStaging NONE)\n"
                + match.group(0)
                + "\nstage_map_declared_assets(baldursGate)\n",
                encoding="utf-8",
            )
            result = subprocess.run(
                [*cmake, "-S", str(source), "-B", str(staged)], capture_output=True, text=True, timeout=30
            )
            self.assertEqual(0, result.returncode, result.stdout + result.stderr)
            staged_root = staged / "maps/baldursGate"
            self.assertEqual(
                set(row["path"] for row in assets),
                {p.relative_to(staged_root).as_posix() for p in staged_root.rglob("*.png")},
            )
            for row in assets:
                self.assertEqual(
                    (map_root / row["path"]).read_bytes(), (staged_root / row["path"]).read_bytes(), row["path"]
                )


class BaldursGateCityAppearanceAssetTest(unittest.TestCase):
    def testDeclaredItemInteractionPngsMatchTheirProvenanceAndAlphaBudget(self):
        from PIL import Image

        manifest = readJson(ROOT / "docs/art/baldurs_gate_city_items_interactions_prompts.json")
        document = readJson(MAP_ROOT / "map.json")
        paths = {
            row["path"]
            for row in document["assets"]
            if row["path"].startswith(("images/items/", "images/interactions/"))
        }
        expected = {row["path"].removeprefix("res/maps/baldursGate/"): row for row in manifest["assets"]}
        self.assertEqual(paths, expected.keys())
        self.assertEqual(8, len(paths))
        self.assertEqual(8, len({row["sha256"] for row in expected.values()}))
        for name, record in expected.items():
            with self.subTest(name=name):
                path = MAP_ROOT / name
                self.assertEqual(record["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
                with Image.open(path) as image:
                    self.assertEqual(("PNG", "RGBA", (1254, 1254)), (image.format, image.mode, image.size))
                    self.assertLessEqual(image.width * image.height, manifest["nativePixelBudget"]["value"])
                    for x in (0, image.width - 1):
                        for y in (0, image.height - 1):
                            self.assertEqual(0, image.getpixel((x, y))[3])

    def testDeclaredGeneratedPngsAreDistinctTransparentAndFitTheNativePixelBudget(self):
        try:
            from PIL import Image
        except ImportError as error:
            self.skipTest("Existing development Pillow dependency is unavailable: " + str(error))
        document = readJson(MAP_ROOT / "map.json")
        assets = document.get("assets")
        self.assertIsInstance(assets, list)
        assets = [row for row in assets if row["path"].startswith("images/npc/")]
        self.assertEqual(41, len(assets))
        native = (ROOT / "src/gui/CTextureUtil.cpp").read_text(encoding="utf-8")
        limit = re.search(r"constexpr int MAX_ALPHA_MASK_PIXELS = ([\d']+);", native)
        self.assertIsNotNone(limit)
        pixel_budget = int(limit.group(1).replace("'", ""))
        hashes = set()
        for row in assets:
            path = MAP_ROOT / row["path"]
            with self.subTest(path=row["path"]):
                self.assertTrue(path.is_file())
                raw = path.read_bytes()
                self.assertTrue(raw)
                sha = hashlib.sha256(raw).hexdigest()
                self.assertNotIn(sha, hashes, "Different appearances require different artwork")
                hashes.add(sha)
                with Image.open(path) as image:
                    image.load()
                    self.assertEqual("PNG", image.format)
                    self.assertEqual("RGBA", image.mode)
                    self.assertGreater(image.width, 0)
                    self.assertGreater(image.height, 0)
                    self.assertLessEqual(image.width * image.height, pixel_budget)
                    alpha = image.getchannel("A")
                    low, high = alpha.getextrema()
                    self.assertEqual(0, low)
                    self.assertGreater(high, 0)
                    for point in (
                        (0, 0),
                        (image.width - 1, 0),
                        (0, image.height - 1),
                        (image.width - 1, image.height - 1),
                    ):
                        self.assertEqual(0, alpha.getpixel(point), "Keep corner transparency supplied by the generator")


if __name__ == "__main__":
    unittest.main()
