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
from tests.test_baldurs_gate_city_container_art import normalizeContainerAnimations
from tests.test_baldurs_gate_city_environment import normalizeDoorAnimations, normalizeEnvironmentAnimations
from tests.test_baldurs_gate_city_passages import normalizePassageAnimations
from tests.city_material_review import normalizeFloorMaterials
from tests.test_ui_dialogue import beforeEltanReports, beforeVoletaMazeChoices

ROOT = Path(__file__).resolve().parents[1]
MAP_ROOT = ROOT / "res/maps/baldursGate"
PREFIX = "maps/baldursGate/images/npc/"
# Reviewed Fenten dialogue, Harbor delivery consumption and the independent Tamoko source dialogue union.
GAMEPLAY_SHA256_WITH_SEVEN_SUNS = "92886760d2bc896e419c81ae354718c8482c6a3947e1ef778d40c7dc636d8aad"
GAMEPLAY_SHA256 = "71d2dff59214ca3a47fbbb8be6142aeac94031015289bc02b6248466beee01df"
GAMEPLAY_SHA256_BEFORE_ITEM_NAMES = "f46b02e45a954e65ed98a2073007157e57ca71e7e9cfc62d72d64f9749ae2b6e"
GAMEPLAY_SHA256_WITHOUT_DUCAL_CAPTIVE = "9021ba6d1dd1c69d970ee597f4386f7b1785ad2268084cc5b4b40dfba05b0912"
GAMEPLAY_SHA256_BEFORE_HARBOR_DELIVERY = "0911bc7fc8fa49de9ddae742ff9a885ec62fdeb0311a27a20a5d2bca28582c95"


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


def projectCompanionOptions(config):
    """The frozen snapshots predate availability checks for the five recruitable actors."""
    expected = {
        "recruit": "canAskAboutRecruitment",
        "dismiss": "canManageCompanion",
        "inspectCompanion": "canManageCompanion",
        "takeCompanionItem": "canTakeCompanionItem",
    }
    for actor in (1, 13, 15, 16, 19):
        name = f"cityCampaignNpc{actor}Dialog"
        config[name] = deepcopy(config[name])
        states = config[name]["properties"]["states"]
        (entry,) = [row["properties"] for row in states if row["properties"]["stateId"] == "ENTRY"]
        seen = set()
        for option in entry["options"]:
            props = option["properties"]
            action = props.get("action")
            if action not in expected:
                continue
            if action in seen or props.pop("condition", None) != expected[action]:
                raise ValueError(f"Unreviewed companion condition for {name} {action}")
            seen.add(action)
        if seen != expected.keys():
            raise ValueError(f"Missing companion options for {name}")


def projectReviewedCityChanges(config):
    """Project the patrol and Eltan reports back to the appearance baseline at b8437d06."""
    custody = config["cityCustody"]["properties"]
    patrol = (
        "I doubt the charges against you. The Fist trusted Scar more than we trust Angelo. "
        "Still, Angelo commands us now, and even for a friend I must carry out his orders."
    )
    encoded = custody["custodyDefinitions"]
    reply = json.loads(encoded.removeprefix("city-json:"))["dialogues"]["FFHUNT"][1]
    if reply["text"] != patrol or encoded.count(patrol) != 1:
        raise ValueError("The reviewed FFHUNT reply changed")
    custody["custodyDefinitions"] = encoded.replace(
        patrol,
        "I distrust these charges too, but Angelo commands the Fist now. Friendship cannot release me from his orders.",
    )

    duke, rescue = "cityAr0608ScriptActorDeltanDialog", "cityAr0608ScriptActorDeltan2Dialog"
    config[duke], config[rescue] = beforeEltanReports(config[duke], config[rescue])
    clock = config["cityClock"]["properties"]
    definitions = json.loads(clock["questDefinitions"].removeprefix("city-json:"))
    if clock["questDefinitions"] != "city-json:" + json.dumps(definitions, separators=(",", ":")):
        raise ValueError("Noncanonical city quest encoding")
    (rescue_quest,) = (row for row in definitions["quests"] if row["id"] == "rescueEltan")
    (carry,) = (row for row in rescue_quest["outcomes"] if row["id"] == "carry")
    if carry["at"] != [{"label": "Duke Eltan", "area": "AR0608", "creature": "DELTAN2"}]:
        raise ValueError("The rescue item must belong to the return visit")
    del carry["at"][0]["creature"]
    (quest,) = (row for row in definitions["quests"] if row["id"] == "eltanIronThrone")
    # Pin the complete source-backed DELTAN quest from 68562e8d before undoing its two report paths.
    if digest(quest) != "2efbf4166fc93499f2c95d6c85bc93ae3c48ab8a733b49ed1011705a5b42c72f":
        raise ValueError("Eltan's reviewed Iron Throne investigation changed")
    del quest["phaseMax"]
    quest["givers"] = [{"label": "Duke Eltan", "area": "AR0608"}]
    complete, _ = quest["outcomes"]
    complete["text"] = "Complete: Eltan: investigate the Iron Throne"
    complete["conditions"] = {"items": [{"anyOf": [code], "count": 1} for code in ("SCRL2O", "SCRL2P")]}
    del complete["effects"]["items"]
    quest["outcomes"] = [complete]
    quest["sources"] = quest["sources"][:1]
    quest["sourceStatus"] = "classic-guide-supported; original-data parity pending"
    quest["acceptanceGaps"] = [
        "Exact revealing letter IDs require original-source confirmation before parity approval."
    ]
    clock["questDefinitions"] = "city-json:" + json.dumps(definitions, separators=(",", ":"))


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
    if digest(reviewed[0]) != "d52f44df86d272628647a5794e4c62212db70dab62524eaeb0c3a885fe586c6e":
        raise ValueError("The reviewed Maltz store source changed")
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


def projectMazeWalls(config):
    """Reconstruct the pre-wall snapshots only for the reviewed 709 crossings."""
    if digest(config.get("cityMazeWalls")) != "f1b2359a900d8d0693a081a3e3af7d91dd5725ba89bb9c7458ddafcecffa6e71":
        raise ValueError("The reviewed Maze crossings changed")
    del config["cityMazeWalls"]


def projectPalaceAndMaze(config, standalone):
    """Retain only the requested standalone change when checking its historical snapshot."""
    clock = config["cityClock"]["properties"]
    document = json.loads(clock["questDefinitions"].removeprefix("city-json:"))
    quests = {row["id"]: row for row in document["quests"]}
    palace = quests["ducalPalace"]
    if digest(palace) != "24f12608af92e9ef547204d2ec47bc41d54d130e78803de1d48f85d030caafc6":
        raise ValueError("The reviewed palace quest changed")
    replacements = {name: row for name, row in config.items() if name.startswith("cityPalaceGdopp7")}
    if digest(replacements) != "e2ef286b88db84ad68715f43011879e783b76f7ae97d4e1d8bbe4b41bbd73901":
        raise ValueError("The six reviewed palace replacements changed")
    if standalone != "ducalPalace":
        for name in replacements:
            del config[name]
        # The serialized quest payload preserves field order, including the removed acceptance effect.
        (outcome,) = palace["outcomes"]
        conditions = outcome["conditions"]
        outcome["conditions"] = {
            "kills": [{"creature": "NOBLPA", "area": "AR0108", "minimum": 6}],
            "all": conditions["all"],
        }
        palace["acceptEffects"] = {"hostile": [{"creature": "NOBLPA", "area": "AR0108"}]}
        for key in ("outcomes", "sources", "sourceStatus", "acceptanceGaps"):
            palace[key] = palace.pop(key)
        palace["acceptanceGaps"] = [
            "Native protection encounter uses actual six hostile actors; source transformation scripting, "
            "Sarevok damage threshold and Winski extraction need original-data confirmation."
        ]

    maze = quests["voletaMaze"]
    if digest(maze) != "714484ba38eb44807d75b08a5990cd3957dfdf5efb06bdb5f7e08fb45389124c":
        raise ValueError("The reviewed Voleta quest changed")
    if standalone != "voletaMaze":
        config["cityAr0146Actor8Dialog"] = beforeVoletaMazeChoices(config["cityAr0146Actor8Dialog"])
        del maze["classicDialogue"]
        maze["acceptConditions"] = {"flags": ["palaceCleared"]}
        del maze["outcomes"][0]["effects"]["journal"]
        maze["sourceStatus"] = "classic-guide-supported; original-data parity pending"
        maze["acceptanceGaps"] = []
    clock["questDefinitions"] = "city-json:" + json.dumps(document, separators=(",", ":"))


def projectCharmScroll(config):
    """Check the complete scroll introduced by #1753 before reconstructing its former inventory entry."""
    scroll = config["cityItemScrl69"]
    if digest(scroll) != "0b776ddd7a4fd722eb4ab6ead842b0460bf8d316f290f42c8eb6becc68f02b22":
        raise ValueError("Unreviewed Charm Person scroll or saving throw profiles")
    scroll["class"] = "CItem"
    props = scroll["properties"]
    del props["plugin_cityCharmProfiles"], props["plugin_cityCharmProtection"]
    props["description"] = (
        "A city possession converted to native item rules. Its source identity and ownership persist."
    )


def withoutAppearance(document, config, geometry, dialogs, *, standalone=None):
    document, config = deepcopy(document), deepcopy(config)
    projectReviewedCityChanges(config)
    projectCompanionOptions(config)
    projectCharmScroll(config)
    projectPalaceAndMaze(config, standalone)
    projectMazeWalls(config)
    projectMaltzShop(config)
    geometry, dialogs = deepcopy(geometry), deepcopy(dialogs)
    projectInteriorNames(config, geometry, dialogs)
    # Verify the bounded Scar additions before comparing every older gameplay obligation.
    points = {"street": [28, 149, 0], "hero": [176, 69, 3], "scar": [177, 69, 3], "duke": [173, 73, 3]}
    props = config["cityClock"]["properties"]
    assert json.loads(props.pop("scarAudienceLocations").removeprefix("city-json:")) == points
    replacements = {
        ("AR1100", (1568, 1439)): ([28, 148, 0], points["street"]),
        ("AR0608", (387, 213)): ([176, 69, 3], points["scar"]),
    }
    for key, (initial, placed) in replacements.items():
        needle = {
            "area": key[0],
            "source": list(key[1]),
            "initial": tuple(initial),
            "placed": tuple(placed),
            "reason": "nearest unoccupied native walkable cell",
        }
        matches = [index for index, row in enumerate(geometry["placementAdaptations"]) if digest(row) == digest(needle)]
        assert len(matches) == 1
        geometry["placementAdaptations"].pop(matches[0])
    for owner, name, actions in (
        (dialogs, "cityStartDialog", {"historyScarDenied", "historyScarDeclined"}),
        (config, "cityAr0607ScriptActorScarDialog", {"acceptScarAudience"}),
    ):
        options = owner[name]["properties"]["states"][0]["properties"]["options"]
        assert {o["properties"].get("action") for o in options} >= actions
        options[:] = [o for o in options if o["properties"].get("action") not in actions]
        for number, option in enumerate(options):
            option["properties"]["number"] = number
    document.pop("assets", None)
    assert config.pop("cityCharmEffect") == {
        "class": "CEffect",
        "properties": {"label": "Charmed", "plugin_cityCharmArea": "", "plugin_cityCharmExpiresAt": 0},
    }
    # Reconstruct the frozen dialogue before the patched English forge reference was restored.
    captive = config["cityAr0111Actor4Dialog"]["properties"]["states"]
    lines = {row["properties"]["stateId"]: row["properties"] for row in captive}
    for state, current, previous in (
        ("ENTRY", "The captive looks up.", "A captive works at the forge."),
        (
            "FORGE",
            "The heat from the forge is unbearable. Have you come to free us?",
            "The heat is unbearable. Did you come to get us out?",
        ),
    ):
        assert lines[state]["text"] == current
        lines[state]["text"] = previous
    normalizeFloorMaterials(document, config, geometry)
    normalizePassageAnimations(config)
    normalizeEnvironmentAnimations(config)
    normalizeDoorAnimations(config)
    normalizeContainerAnimations(config)
    normalizeItemAnimations(config)
    liia = config["cityAr0108ScriptActorLiia"]["properties"]["baseStats"]["properties"]
    if type(liia["stamina"]) is not int or liia["stamina"] != 8:
        raise ValueError("Patched-original Liia has 53 HP and must have 8 stamina")
    liia["stamina"] = 7  # Both frozen gameplay comparisons predate the original palace vitality record.
    for row in sourceActors(config).values():
        row["properties"].pop("animation", None)
    return {"map": document, "config": config, "geometry": geometry, "dialogs": dialogs}


def withoutItemNameRestoration(value):
    previous = deepcopy(value)
    config = previous["config"]
    assert config["cityClock"]["properties"].pop("plugin_cityItemNamesCurrent") is True
    for code, label in (
        ("GHOUL1", "Ghoul Touch"),
        ("MAGE04", "Ring"),
        ("MAGE06", "Ring"),
        ("REGHP2", "Ring"),
        ("SW1H11", "Flame Blade"),
    ):
        item = config["cityItem" + code.capitalize()]["properties"]
        assert (item["plugin_citySourceItem"], item["label"]) == (code, label)
        item["label"] = code
    return previous


def withoutDucalCaptive(value):
    previous = deepcopy(value)
    assert previous["config"].pop("cityAr0111Actor4")["properties"]["sourceCreature"] == "SLAVE4"
    previous["config"].pop("cityAr0111Actor4Dialog")
    lock = previous["config"]["cityAr0111Container1"]["properties"]
    assert (lock["sourceLockDifficulty"], lock["forbidPicking"], lock["forbidForcing"]) == (100, True, True)
    lock.update(sourceLockDifficulty=90, forbidPicking=False, forbidForcing=False)
    removed = 0
    for layer in previous["map"]["layers"]:
        if layer.get("type") == "objectgroup":
            before = len(layer["objects"])
            layer["objects"] = [obj for obj in layer["objects"] if obj["name"] != "cityAr0111Actor4"]
            removed += before - len(layer["objects"])
    assert removed == 1
    previous["map"]["nextobjectid"] -= 1
    start = previous["dialogs"]["cityStartDialog"]["properties"]["states"][0]["properties"]
    before = len(start["options"])
    start["options"] = [
        row
        for row in start["options"]
        if row["properties"].get("action") not in ("historyCloakwoodWorkersHeld", "historyCloakwoodWorkersFreed")
    ]
    assert before - len(start["options"]) == 2
    return previous


def withoutHarborDelivery(value):
    previous = deepcopy(value)
    properties = previous["config"]["cityClock"]["properties"]
    quests = json.loads(properties["questDefinitions"].removeprefix("city-json:"))
    delivery = next(row for row in quests["quests"] if row["id"] == "rescueEltan")
    complete = next(row for row in delivery["outcomes"] if row["id"] == "complete")
    assert complete["effects"]["takeItems"] == [{"anyOf": ["MISC55"], "count": 1, "consume": True}]
    del complete["effects"]["takeItems"][0]["consume"]
    assert delivery["acceptanceGaps"].pop() == (
        "Delivery consumes the portable body; source journals, EltanMove/BroughtEltan and the returned Duke remain pending."
    )
    properties["questDefinitions"] = "city-json:" + json.dumps(quests, separators=(",", ":"))
    return previous


def beforeNadineRestoration(value):
    """Remove the audited Nadine fields absent from the standalone palace and maze revisions."""
    previous = deepcopy(value)
    for name, initial in (("plugin_cityFlag_euricAmuletGiven", False), ("plugin_cityNadineQuestRestored", True)):
        assert previous["map"]["properties"].pop(name) is initial
        assert previous["map"]["propertytypes"].pop(name) == "bool"
    clock = previous["config"]["cityClock"]["properties"]
    definitions = json.loads(clock["questDefinitions"].removeprefix("city-json:"))
    (nadine,) = (row for row in definitions["quests"] if row["id"] == "nadineEuric")
    if digest(nadine) != "339f70822b56f663d7a9f60e4c8e2d5ca1230a131155e1505717f0c232fc102a":
        raise ValueError("Nadine's reviewed outcomes changed")
    favorable, ordinary, delivery = nadine["outcomes"]
    for row in (favorable, ordinary):
        del row["conditions"]["not"]
        del row["effects"]["departActors"]
    del ordinary["conditions"]["minSocial"]
    del delivery["conditions"]["items"][0]["fromParty"]
    del delivery["effects"]["takeItems"][0]["fromParty"]
    nadine["sources"] = nadine["sources"][:1]
    nadine["sourceStatus"] = "classic-guide-supported; original-data parity pending"
    del nadine["classicDialogue"]
    nadine["acceptanceGaps"] = []
    clock["questDefinitions"] = "city-json:" + json.dumps(definitions, separators=(",", ":"))
    return previous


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
        normalizeDoorAnimations(config)
        normalizeContainerAnimations(config)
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
        normalizeDoorAnimations(swapped)
        normalizeContainerAnimations(swapped)
        swapped["cityAr0006Container1"]["properties"]["animation"] = "images/misc/chest"
        swapped["cityAr0004Container1"]["properties"]["animation"] = chest
        with self.assertRaisesRegex(ValueError, "chest identities"):
            normalizeItemAnimations(swapped)
        swapped = deepcopy(self.config)
        source_door = next(row for row in swapped.values() if row["class"] == "BaldursGateDoor")
        source_door["properties"].update(open=True, animation=door)
        with self.assertRaisesRegex(ValueError, "Unexpected reviewed City door"):
            normalizeDoorAnimations(swapped)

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

    def testFrozenCompanionReviewRejectsMissingSwappedAndDuplicatedConditions(self):
        for mutation in ("missing", "swapped", "duplicate"):
            with self.subTest(mutation=mutation):
                config = deepcopy(self.config)
                options = config["cityCampaignNpc13Dialog"]["properties"]["states"][0]["properties"]["options"]
                (transfer,) = [row for row in options if row["properties"].get("action") == "takeCompanionItem"]
                if mutation == "missing":
                    options.remove(transfer)
                elif mutation == "swapped":
                    transfer["properties"]["condition"] = "canAskAboutRecruitment"
                else:
                    options.append(deepcopy(transfer))
                with self.assertRaisesRegex(ValueError, "companion"):
                    projectCompanionOptions(config)

    def testAppearanceProjectionRejectsUnreviewedCustodyAndEltanChanges(self):
        names = ("cityCustody", "cityClock", "cityAr0608ScriptActorDeltanDialog", "cityAr0608ScriptActorDeltan2Dialog")
        for owner, field, before, after in (
            ("cityCustody", "custodyDefinitions", "The Fist trusted Scar", "The Fist trusted Angelo"),
            ("cityClock", "questDefinitions", "SCRL3C", "SCRL2O"),
        ):
            with self.subTest(owner=owner):
                config = {name: deepcopy(self.config[name]) for name in names}
                props = config[owner]["properties"]
                self.assertIn(before, props[field])
                props[field] = props[field].replace(before, after)
                with self.assertRaises(ValueError):
                    projectReviewedCityChanges(config)

    def testCharmScrollProjectionRejectsChangedProfiles(self):
        scroll = deepcopy(self.config["cityItemScrl69"])
        scroll["properties"]["plugin_cityCharmProfiles"] = "{}"
        with self.assertRaisesRegex(ValueError, "Charm Person"):
            projectCharmScroll({"cityItemScrl69": scroll})

    def testFrozenGameplayRejectsUnreviewedLiiaStats(self):
        stats = self.config["cityAr0108ScriptActorLiia"]["properties"]["baseStats"]["properties"]
        with patch.dict(stats, stamina=7), self.assertRaisesRegex(ValueError, "Liia"):
            withoutAppearance(self.document, self.config, self.geometry, self.dialogs)
        with patch.dict(stats, strength=stats["strength"] + 1):
            baseline = withoutAppearance(self.document, self.config, self.geometry, self.dialogs)
            self.assertNotEqual(GAMEPLAY_SHA256, digest(baseline))
            self.assertEqual(8, stats["stamina"])

    def testOnlySourceActorAppearanceAndDeclaredAssetsDifferFromFrozenGameplay(self):
        actors = sourceActors(self.config)
        self.assertEqual(1334, len(actors.keys() - {"citySevenSunsRevealedDoppss"}))
        self.assertEqual(PREFIX + "commonerMan", actors["cityAr0111Actor4"]["properties"]["animation"])
        self.assertEqual(1333, len(actors.keys() - {"citySevenSunsRevealedDoppss", "cityAr0111Actor4"}))
        self.assertEqual("SLAVE4", actors["cityAr0111Actor4"]["properties"]["sourceCreature"])
        self.assertEqual(PREFIX + "doppelganger", actors["citySevenSunsRevealedDoppss"]["properties"]["animation"])
        self.assertEqual(
            GAMEPLAY_SHA256,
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

    def testStandalonePalaceAndMazeSnapshotsRetainTheirReviewedGameplayAndHarborChecks(self):
        for standalone, gameplay, harbor in (
            (
                None,
                GAMEPLAY_SHA256_WITH_SEVEN_SUNS,
                "7c6146fb23ed3469a4694b012d0cf5039779f601036864015bfadd723847e133",
            ),
            (
                "ducalPalace",
                "0f76fac399e161e7e24e2d924af080c59963b95b4fff9098b14cfc4ee0df66ee",
                "0b357fdd01dc3fa4537b029d0396742ca6efcb894c5cd2702d090aa0ea7d0c1d",
            ),
            (
                "voletaMaze",
                "ab4e6e54051523c83d5f6353d589df7f83817a59280ebf1683c63acf75c106ec",
                "d8f79e6ab85d1d4c9517ce2bf81c77b32ee569e4a4bdae22b5fca24c06c4eea9",
            ),
        ):
            with self.subTest(standalone=standalone):
                current = withoutAppearance(
                    self.document, self.config, self.geometry, self.dialogs, standalone=standalone
                )
                previous = beforeNadineRestoration(withoutDucalCaptive(withoutItemNameRestoration(current)))
                self.assertEqual(gameplay, digest(previous))
                self.assertEqual(harbor, digest(withoutHarborDelivery(previous)))

    def testFrozenMazeReviewRejectsMissingOrChangedCrossings(self):
        with self.assertRaisesRegex(ValueError, "Maze crossings"):
            projectMazeWalls({})
        walls = deepcopy(self.config["cityMazeWalls"])
        cells = walls["properties"]["plugin_cityWallCells"]
        rows = json.loads(cells.removeprefix("city-json:"))
        self.assertEqual(709, len(rows))
        rows[0] = rows[1]
        walls["properties"]["plugin_cityWallCells"] = "city-json:" + json.dumps(rows, separators=(",", ":"))
        with self.assertRaisesRegex(ValueError, "Maze crossings"):
            projectMazeWalls({"cityMazeWalls": walls})

    def testProjectionRejectsUnreviewedPalaceFactoriesAndMazeJournalChanges(self):
        props = self.config["cityPalaceGdopp71"]["properties"]
        with patch.dict(props, sourceKillXp=3999), self.assertRaisesRegex(ValueError, "palace replacements"):
            projectPalaceAndMaze(deepcopy(self.config), None)
        for key, field, value, message in (
            ("ducalPalace", "palaceAssassinsDefeated", False, "palace quest"),
            ("voletaMaze", "journal", 11734, "Voleta quest"),
        ):
            with self.subTest(quest=key):
                config = deepcopy(self.config)
                clock = config["cityClock"]["properties"]
                document = json.loads(clock["questDefinitions"].removeprefix("city-json:"))
                quest = next(q for q in document["quests"] if q["id"] == key)
                outcome = quest["outcomes"][0]
                section = "conditions" if key == "ducalPalace" else "effects"
                self.assertIn(field, outcome[section])
                outcome[section][field] = value
                clock["questDefinitions"] = "city-json:" + json.dumps(document, separators=(",", ":"))
                with self.assertRaisesRegex(ValueError, message):
                    projectPalaceAndMaze(config, None)

    def testFiveReviewedNamesAndTheMigrationMarkerReconstructThePreviousGameplay(self):
        current = withoutAppearance(self.document, self.config, self.geometry, self.dialogs)
        self.assertEqual(GAMEPLAY_SHA256_BEFORE_ITEM_NAMES, digest(withoutItemNameRestoration(current)))

    def testDucalCaptiveAndOriginalLockAreTheOnlyPalaceGameplayChanges(self):
        current = withoutAppearance(self.document, self.config, self.geometry, self.dialogs)
        self.assertEqual(GAMEPLAY_SHA256_WITHOUT_DUCAL_CAPTIVE, digest(withoutDucalCaptive(current)))

    def testHarborDeliveryExtendsFrozenGameplayOnlyAtAuditedConsumption(self):
        current = withoutAppearance(self.document, self.config, self.geometry, self.dialogs)
        self.assertEqual(GAMEPLAY_SHA256_BEFORE_HARBOR_DELIVERY, digest(withoutHarborDelivery(current)))

    def testAppearanceCoverageIsCompleteStableAndIndependentOfInputOrdering(self):
        apply = self.requireAppearanceHelper()
        groups = builder.CITY_APPEARANCE_SOURCE_GROUPS
        codes = [code for values in groups.values() for code in values]
        self.assertEqual(425, len(codes))
        self.assertEqual(len(codes), len(set(codes)))
        self.assertEqual(
            {row["properties"]["sourceCreature"] for row in sourceActors(self.config).values()},
            set(codes) | set(builder.PALACE_ASSASSINS) | {"SLAVE4"},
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
        self.assertEqual(87, len(assets))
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
                    if row["path"].startswith(("images/items/", "images/interactions/", "images/passages/", "data/"))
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
                {p.relative_to(staged_root).as_posix() for p in staged_root.rglob("*") if p.is_file()},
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
        extra = {"images/interactions/openDoor.png"} | {
            animation.removeprefix("maps/baldursGate/") + ".png"
            for animation in builder.CONTAINER_ANIMATIONS.values()
            if animation.startswith(builder.INTERACTION_ART)
        }
        self.assertEqual(paths, set(expected) | extra)
        self.assertEqual(8, len(expected))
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
