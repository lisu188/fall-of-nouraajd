# Copyright (C) 2026 Andrzej Lis
# SPDX-License-Identifier: GPL-3.0-or-later
"""Execute authored city callbacks with native-shaped doubles; no native gameplay credit."""

import ast
import builtins
import gc
import json
from pathlib import Path
import re
import symtable
import sys
from types import ModuleType, SimpleNamespace
import unittest
import weakref
from unittest.mock import Mock, patch

from scripts.build_baldurs_gate_city import compileDialogs, decodeCityData
from scripts.build_baldurs_gate_city_dialogs import (
    prepareStores,
    questDialogRows,
    renderCallbacks,
    renderStoreCallbacks,
    storeDialogRows,
)
from scripts.build_baldurs_gate_city_relocations import buildRelocations
from tests.hook_flow_support import installHookFlows
from tests.test_candlekeep_content import ModelMap, ModelObject, ModelPlayer

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "res/maps/baldursGate/script.py"
DOCUMENT = json.loads((ROOT / "tests/fixtures/baldurs_gate_city_quests.json").read_text(encoding="utf-8"))


def nativePluginBuiltins(resource_api=None):
    source = (ROOT / "src/core/CLoader.cpp").read_text(encoding="utf-8")
    declaration = re.search(r"const std::vector<std::string> allowedNames = \{(.*?)\};", source, re.S)
    if not declaration:
        raise ValueError("Cannot locate native resource builtin contract")
    result = {name: getattr(builtins, name) for name in re.findall(r'"([^"\\]+)"', declaration.group(1))}

    def resourceImport(name, globals=None, locals=None, fromlist=(), level=0):
        if level or name not in ("game", "json"):
            raise ImportError("Native resource plugins may only import game and json")
        if name == "game" and resource_api is not None:
            return resource_api
        return builtins.__import__(name, globals, locals, fromlist, level)

    result["__import__"] = resourceImport
    return result


def unsupportedPluginBuiltins(source, allowed):
    module = symtable.symtable(source, "<resource-plugin>", "exec")
    module_bindings = {symbol.get_name() for symbol in module.get_symbols() if symbol.is_local()}
    references = set()
    pending = [module]
    while pending:
        scope = pending.pop()
        references.update(
            symbol.get_name() for symbol in scope.get_symbols() if symbol.is_referenced() and symbol.is_global()
        )
        pending.extend(scope.get_children())
    return sorted(references.intersection(vars(builtins)).difference(allowed, module_bindings))


def relocationFixture():
    ids = (
        "AR0153.BCS#spawn6",
        "AR0153.BCS#spawn7",
        "AR0300.BCS#spawn3",
        "AR1300.BCS#spawn3",
        "AR0128.BCS#spawn0",
        "AR1100.BCS#spawn9",
        "AR0123.BCS#spawn0",
        "AR1100.BCS#spawn8",
        "AR0800.BCS#spawn7",
    )
    source = json.loads((ROOT / "tests/fixtures/baldurs_gate_city_source.json").read_text(encoding="utf-8"))
    return {
        "scriptedActors": [row for row in source["scriptedActors"] if row["sourceId"] in ids],
        "stores": source["stores"],
        "items": source["items"],
        "stackContainers": [
            container
            for area in ("AR0111", "AR0136", "AR0308", "AR0700")
            for container in source["areas"][area]["containers"]
            if container["sourceId"]
            in ("AR0111#container1", "AR0136#container2", "AR0308#container1", "AR0700#container10")
        ],
        "stackNpcPotion": next(row for row in source["creatures"]["GSARCH01"]["items"] if row["item"] == "POTN08"),
    }


RELOCATION_SOURCE = relocationFixture()


class CityObject(ModelObject):
    def __getattribute__(self, key):
        if key in {"getExp", "hasProperty", "setPosX", "setPosY", "setPosZ", "setNpc", "setName"}:
            raise AttributeError("No such native binding: " + key)
        return super().__getattribute__(key)

    def __getattr__(self, key):
        properties = object.__getattribute__(self, "properties")
        if key in properties:
            return properties[key]
        raise AttributeError(key)

    def __setattr__(self, key, value):
        if key not in {
            "game",
            "name",
            "properties",
            "items",
            "equipped",
            "effects",
            "stats",
            "base_stats",
            "quests",
            "completed",
        } and isinstance(value, (dict, list, set)):
            raise TypeError("Unsupported CGameObject property type")
        object.__setattr__(self, key, value)

    def setName(self, value):
        self.name = value

    def addTag(self, value):
        self.properties.setdefault("tags", []).append(value)

    def relocateWithoutMoveHooks(self, point):
        self.moveTo(point.x, point.y, point.z)


class CityCreature(ModelPlayer, CityObject):
    def __init__(self, game=None, name="", **properties):
        ModelPlayer.__init__(self, game)
        self.name = name
        self.properties.update(properties)

    def isPlayer(self):
        return False

    def equipItem(self, slot, item):
        previous = self.equipped.pop(slot, None)
        if previous:
            self.items.append(previous)
        if item:
            self.items.remove(item)
            self.equipped[slot] = item


class CityPlayer(ModelPlayer, CityObject):
    def getPlayerClassId(self):
        return self.getStringProperty("classId") or "Warrior"


class CityMap(ModelMap):

    def setNavigationWalls(self, walls):
        self.navigationWalls = walls

    def setViewAreas(self, areas):
        self.viewAreas = areas

    def registerTrigger(self, trigger):
        for existing in self.registered_triggers:
            if (
                existing.getStringProperty("object") == trigger.getStringProperty("object")
                and existing.getStringProperty("event") == trigger.getStringProperty("event")
                and type(existing) is type(trigger)
                and existing.getTypeId() == trigger.getTypeId()
                and existing.getName() == trigger.getName()
            ):
                return
        super().registerTrigger(trigger)

    def removeObject(self, obj):
        super().removeObject(obj)
        for hook in self.registered_triggers:
            if hook.getStringProperty("event") == "onDestroy" and hook.getStringProperty("object") == obj.getName():
                hook.trigger(obj, None)


class CityModel:
    def __init__(self, **stats):
        self.types, self.resources, self.readers = {}, {}, []
        self.actor_count = 0
        self.gui = Mock()
        self.player = CityPlayer(self, **stats)
        self.game_map = CityMap(self)
        self.game_map.setStringProperty("mapName", "baldursGate")
        self.map_binding_epoch = 0
        self.context = SimpleNamespace(generation=0, active=True)
        self.context.getTransitionGeneration = lambda: self.context.generation
        self.context.isTransitionGenerationCurrent = (
            lambda value: self.context.active and value == self.context.generation
        )
        self.game_map.setNumericProperty("plugin_cityPhase", 5)
        self.game_map.setNumericProperty("plugin_cityReputation", 10)
        self.game_map.setStringProperty("activeSimulationRegion", "AR0100")
        api = ModuleType("game")
        api.CCreature = CityCreature
        api.CGameObject = type(
            "BoundGameObjectApi",
            (),
            {
                name: staticmethod(getattr(ModelObject, name))
                for name in ("getGame", "getStringProperty", "getBoolProperty", "setBoolProperty")
            },
        )
        api.CGame = type(
            "BoundGameApi",
            (),
            {name: staticmethod(getattr(CityModel, name)) for name in ("getMap", "getContext", "getMapBindingEpoch")},
        )
        api.CMap = type("BoundMapApi", (), {"getObjectByName": staticmethod(ModelMap.getObjectByName)})
        api.CMapObject = type("BoundMapObjectApi", (), {"getMap": staticmethod(ModelObject.getMap)})
        for name in ("CDialog", "CBuilding", "CQuest", "CTrigger", "CEvent", "CScrollBase", "CEffect"):
            setattr(api, name, type(name, (CityObject,), {}))

        def register(_context):
            def save(cls):
                self.types[cls.__name__] = cls
                return cls

            return save

        api.register = register
        api.mapQuest = lambda _map: lambda cls: cls
        api.Coords = lambda x, y, z: SimpleNamespace(x=x, y=y, z=z)

        def claimOnce(obj, key):
            if obj.getBoolProperty(key):
                return False
            obj.setBoolProperty(key, True)
            return True

        api.claim_once = claimOnce
        installHookFlows(api)
        api.flowGame = lambda game: SimpleNamespace(resolve=lambda: game)
        api.showReader = lambda *_args: self.readers.append(_args)
        api.choose = lambda *_args: getattr(self, "choice", "")
        namespace = {"__builtins__": nativePluginBuiltins(api), "__name__": "baldursGateResource"}
        with patch.dict(sys.modules, game=api):
            exec(compile(SCRIPT.read_text(encoding="utf-8"), str(SCRIPT), "exec"), namespace)
            namespace["load"](None, self)
        self.effect_type = api.CEffect
        self.namespace = namespace
        self.clock = self.createObject("BaldursGateClock")
        self.clock.setStringProperty("name", "cityClock")
        self.game_map.addObject(self.clock)
        self.clock.setStringProperty("questDefinitions", json.dumps(DOCUMENT))
        area = {"label": "Northwest District", "classification": "district", "bounds": [0, 0, 0, 100, 100]}
        self.clock.setStringProperty("areaAtlas", json.dumps({"AR0100": area}))
        for row in DOCUMENT["quests"]:
            self.resources[namespace["questId"](row["id"])] = {
                "class": "BaldursGateQuest",
                "properties": {"questKey": row["id"]},
            }

    def getMap(self):
        return self.game_map

    def getResourcesProvider(self):
        return SimpleNamespace(load=lambda path: (ROOT / "res" / path).read_text(encoding="utf-8"))

    def getContext(self):
        return self.context

    def getMapBindingEpoch(self):
        return self.map_binding_epoch

    def getGuiHandler(self):
        return self.gui

    def getSlotConfiguration(self):
        return SimpleNamespace(getFittingSlots=lambda _item: ["rightHand"])

    def createObject(self, name):
        row = self.resources.get(name, {})
        cls = self.types.get(row.get("class", name), CityCreature if row.get("class") == "CCreature" else CityObject)
        properties = {"typeId": name, **row.get("properties", {})}
        if name.startswith("cityItem"):
            code = name[len("cityItem") :].upper()
            properties["plugin_citySourceItem"] = code
            metadata = RELOCATION_SOURCE["items"].get(code, {})
            for key, source in (
                ("plugin_cityStackSize", "stack_size"),
                ("plugin_cityItemType", "item_type"),
                ("plugin_cityValue", "price"),
            ):
                properties.setdefault(key, metadata.get(source, 0))
        return cls(self, name, **properties)

    def actor(self, label, area="AR0100", **properties):
        self.actor_count += 1
        actor = CityCreature(self, "actor" + str(self.actor_count), label=label, sourceArea=area, **properties)
        self.game_map.addObject(actor)
        return actor

    def dialog(self, actor):
        self.player.moveTo(*vars(actor.getCoords()).values())
        dialog = self.createObject("BaldursGateDialog")
        dialog.setStringProperty("actorId", actor.getName())
        return dialog

    def item(self, code, owner=None, **properties):
        item = self.createObject(self.namespace["itemId"](code))
        item.setStringProperty("name", code + str(len((owner or self.player).items)))
        item.properties.update(properties)
        (owner or self.player).addItem(item)
        return item

    def kill(self, actor):
        actor.setHp(0)
        self.createObject("BaldursGateDeathTrigger").trigger(actor, None)
        self.game_map.removeObject(actor)

    def installRelocations(self):
        definitions = buildRelocations(
            RELOCATION_SOURCE, usablePosition=lambda _area, point: (point[0] // 64, point[1] // 64, 0)
        )
        self.clock.setStringProperty("relocationDefinitions", json.dumps(definitions))
        return definitions

    def installLookoutOfficer(self):
        name = "cityAr0300ScriptActorWatchm"
        self.resources[name] = {
            "class": "CCreature",
            "properties": {
                "sourceCreature": "WATCHM",
                "sourceArea": "AR0300",
                "label": "Watchman",
                "sourceSpawnFact": "AR0300.BCS#spawn7",
            },
        }
        self.clock.setStringProperty(
            "actorDefinitions",
            json.dumps(
                [
                    {
                        "id": name,
                        "sourceCreature": "WATCHM",
                        "x": 0,
                        "y": 28,
                        "z": 0,
                        "phase": 5,
                        "phaseMax": 7,
                        "requiresFlag": "narlenOfficerDue",
                    }
                ]
            ),
        )
        return name

    def canonical(self, code):
        definitions = self.installRelocations()
        row = next(entry for entry in definitions if entry["sourceCreature"] == code)
        actor = CityCreature(
            self,
            row["canonicalActorId"],
            label={"NARLEN": "Narlen Darkwalk", "ALDETH": "Aldeth Sashenstar", "TAMOKO": "Tamoko"}[code],
            sourceCreature=code,
            sourceArea=row["scenes"][-1]["sourceArea"],
        )
        self.game_map.addObject(actor)
        self.clock.initializeActor(actor)
        self.clock.applySchedules()
        return actor


class BaldursGateCityContentTest(unittest.TestCase):
    def testGeneratedDialogCallbacksMatchTheCityScript(self):
        source = json.loads((ROOT / "tests/fixtures/baldurs_gate_city_source.json").read_text(encoding="utf-8"))
        callbacks = renderCallbacks(DOCUMENT) + "\n" + renderStoreCallbacks(source.get("stores", {}))
        script = SCRIPT.read_text(encoding="utf-8")
        block = script.split("        # QUEST_CALLBACKS_BEGIN\n", 1)[1].split("        # QUEST_CALLBACKS_END", 1)[0]
        self.assertEqual(callbacks + "\n", block)

    def testCityFrameUsesTheAuthoredNameAtCreationAndAfterVerifiedLoad(self):
        model = CityModel()
        authored = json.loads((ROOT / "res/maps/baldursGate/map.json").read_text(encoding="utf-8"))
        title = authored["properties"]["label"]
        self.assertEqual("Baldur's Gate", title)
        model.clock.onCreate(None)
        self.assertEqual(title, model.game_map.getStringProperty("label"))
        model.game_map.setStringProperty("label", "")
        list(model.clock.resumeAfterVerifiedLoadFlow())
        self.assertEqual(title, model.game_map.getStringProperty("label"))
        model.game_map.setStringProperty("label", "Custom save label")
        list(model.clock.resumeAfterVerifiedLoadFlow())
        self.assertEqual("Custom save label", model.game_map.getStringProperty("label"))

    def eltanInvestigation(self):
        model = CityModel()
        duke = model.actor("Duke Eltan", "AR0608", sourceCreature="DELTAN")
        book = model.item("BOOK68", duke)
        model.game_map.setStringProperty("plugin_cityQuest_scarSewers", "completed")
        dialog = model.dialog(duke)
        self.assertTrue(dialog.acceptEltanIronThrone())
        return model, duke, dialog, book

    def testEltanReportsRequireTheInvitationOrAnActualIronThroneSearch(self):
        for area in ("AR0616", "AR0612", "AR0613", "AR0614", "AR0615", "AR0611", "AR0621", "AR0128"):
            with self.subTest(area=area):
                model, duke, dialog, book = self.eltanInvestigation()
                for code in ("SCRL2O", "SCRL2P", "SCRL3A"):
                    model.item(code)
                model.game_map.setStringProperty("plugin_cityVisitedAreas", json.dumps([area]))
                house = area in ("AR0616", "AR0612", "AR0613", "AR0614", "AR0615")
                self.assertEqual(house, dialog.canQuestEltanIronThroneComplete())
                self.assertFalse(dialog.canQuestEltanIronThroneInvitation())
                if house:
                    gold = model.player.getGold()
                    self.assertTrue(dialog.questEltanIronThroneComplete())
                    self.assertEqual(gold + 2000, model.player.getGold())
                    self.assertIn(book, model.player.getItems())
                    self.assertNotIn(book, duke.getItems())
                    self.assertTrue(model.game_map.getBoolProperty("plugin_cityFlag_cityInterludeReady"))
                    self.assertFalse(dialog.questEltanIronThroneComplete())
                    self.assertFalse(dialog.questEltanIronThroneInvitation())

    def testEltanRecognizesTuthInvitationAndPreservesStolenBook(self):
        model, duke, dialog, book = self.eltanInvestigation()
        letter = model.item("SCRL3C")
        self.assertTrue(dialog.canQuestEltanIronThroneInvitation())
        self.assertFalse(dialog.canQuestEltanIronThroneComplete())
        model.game_map.setStringProperty("plugin_cityVisitedAreas", json.dumps(["AR0616"]))
        self.assertTrue(dialog.canQuestEltanIronThroneComplete())
        duke.removeQuestItem(lambda item: item is book)
        model.player.addItem(book)
        gold = model.player.getGold()
        self.assertTrue(dialog.questEltanIronThroneInvitation())
        self.assertEqual(gold + 2000, model.player.getGold())
        self.assertIn(letter, model.player.getItems())
        self.assertEqual([book], [item for item in model.player.getItems() if item.getTypeId() == "cityItemBook68"])
        self.assertFalse(dialog.canQuestEltanIronThroneComplete())
        self.assertFalse(dialog.canQuestEltanIronThroneInvitation())

    def testEltanCannotCreateAReplacementForAnAlreadyStolenBook(self):
        model = CityModel()
        duke = model.actor("Duke Eltan", "AR0608", sourceCreature="DELTAN")
        stolen = model.item("BOOK68")
        model.game_map.setStringProperty("plugin_cityQuest_scarSewers", "completed")
        dialog = model.dialog(duke)
        self.assertTrue(dialog.acceptEltanIronThrone())
        self.assertFalse(any(item.getTypeId() == "cityItemBook68" for item in duke.getItems()))
        model.item("SCRL3C")
        self.assertTrue(dialog.questEltanIronThroneInvitation())
        self.assertEqual([stolen], [item for item in model.player.getItems() if item.getTypeId() == "cityItemBook68"])

    def testEltanReadsUpdatedReportFromAnOlderActiveSave(self):
        model, duke, dialog, book = self.eltanInvestigation()
        document = json.loads(model.clock.getStringProperty("questDefinitions"))
        old = next(row for row in document["quests"] if row["id"] == "eltanIronThrone")
        old["outcomes"] = [
            {
                "id": "complete",
                "conditions": {"items": [{"anyOf": [code], "count": 1} for code in ("SCRL2O", "SCRL2P")]},
                "effects": {"gold": 2000, "flags": {"cityInterludeReady": True}},
            }
        ]
        model.clock.setStringProperty("questDefinitions", json.dumps(document))
        model.resources["cityClock"] = {
            "class": "BaldursGateClock",
            "properties": {"questDefinitions": json.dumps(DOCUMENT)},
        }
        model.game_map.setStringProperty("plugin_cityVisitedAreas", json.dumps(["AR0612"]))
        self.assertTrue(dialog.canQuestEltanIronThroneComplete())
        self.assertTrue(dialog.questEltanIronThroneComplete())
        self.assertIn(book, model.player.getItems())
        self.assertFalse(dialog.questEltanIronThroneComplete())

    def testSickEltanCannotOfferTheFirstVisitReport(self):
        model = CityModel()
        model.game_map.setNumericProperty("plugin_cityPhase", 7)
        other = model.actor("Duke Eltan", "AR0608", sourceCreature="DELTAN2")
        model.game_map.setStringProperty("plugin_cityQuest_eltanIronThrone", "active")
        model.item("SCRL3C")
        model.game_map.setStringProperty("plugin_cityVisitedAreas", json.dumps(["AR0612"]))
        dialog = model.dialog(other)
        self.assertFalse(dialog.canQuestEltanIronThroneComplete())
        self.assertFalse(dialog.canQuestEltanIronThroneInvitation())

    def charmPersonModel(self):
        model = CityModel()
        config = json.loads((ROOT / "res/maps/baldursGate/config.json").read_text(encoding="utf-8"))
        model.resources.update({key: config[key] for key in ("cityItemScrl69", "cityCharmEffect")})
        model.player.setStringProperty("classId", "Sorcerer")
        target = model.actor("Flaming Fist", sourceCreature="FLAM7")
        target.moveTo(2, 0, 0)
        model.game_map.getObjectsAtCoords = lambda cell: [
            actor for actor in model.game_map.getObjects() if actor.getCoords() == cell
        ]
        model.game_map.canStep = lambda cell: True
        api = model.namespace["__builtins__"]["__import__"]("game")
        api.randint = Mock()
        model.gui.showChoice.return_value = target.getName()
        return model, target, api

    def testCharmPersonRequiresACasterVisibleHumanoidAndConfirmedTarget(self):
        model, target, api = self.charmPersonModel()
        item = model.item("SCRL69")
        event = SimpleNamespace(getCause=lambda: model.player)
        model.player.setStringProperty("classId", "Warrior")
        self.assertFalse(item.onUse(event))
        model.player.setStringProperty("classId", "Sorcerer")
        for code, position, blocked in (("CATP", 2, False), ("FLAM7", 7, False), ("FLAM7", 2, True)):
            target.setStringProperty("sourceCreature", code)
            target.moveTo(position, 0, 0)
            model.game_map.canStep = lambda cell: not blocked
            self.assertFalse(item.onUse(event))
        model.game_map.canStep = lambda cell: True
        model.gui.showChoice.return_value = ""
        self.assertFalse(item.onUse(event))
        model.gui.showChoice.side_effect = lambda *args: (target.moveTo(8, 0, 0), target.getName())[1]
        self.assertFalse(item.onUse(event))
        self.assertIn(item, model.player.getItems())
        self.assertFalse(target.getEffects())
        api.randint.assert_not_called()

    def testCharmPersonSavingThrowConsumptionExpiryAndNonstacking(self):
        model, target, api = self.charmPersonModel()
        event = SimpleNamespace(getCause=lambda: model.player)
        profiles = decodeCityData(model.resources["cityItemScrl69"]["properties"]["plugin_cityCharmProfiles"])
        self.assertEqual(16, profiles["FLAM7"][0])
        self.assertEqual([19, 0, False], profiles["SLAVE4"])
        api.randint.side_effect = [13, 12, 12]
        for expected in (0, 1, 1):
            item = model.item("SCRL69")
            self.assertTrue(item.onUse(event))
            self.assertNotIn(item, model.player.getItems())
            self.assertEqual(expected, len(target.getEffects()))
            if expected:
                effect = target.getEffects()[0]
                self.assertEqual("cityCharmEffect", effect.getTypeId())
                self.assertEqual(17, effect.getNumericProperty("duration"))
                self.assertEqual("AR0100", effect.getStringProperty("plugin_cityCharmArea"))
                # Mirror CEffect.setDuration for the lightweight source-callback double.
                effect.setNumericProperty("timeLeft", 17)
        model.clock.advanceTicks(16)
        self.assertEqual(1, len(target.getEffects()))
        model.clock.advanceTicks(1)
        self.assertEqual([], target.getEffects())
        self.assertFalse(model.game_map.getBoolProperty("nativeCombatFacts"))

    def testFentenStartingShellsAreOptionalWriteOnceAndRollBackOnFailedDelivery(self):
        model = CityModel()
        start = model.createObject("BaldursGateStart")
        start.setStringProperty("name", "cityStart")
        model.game_map.addObject(start)
        dialog = model.dialog(start)
        self.assertFalse(model.player.getItems())
        add = model.player.addItem
        model.player.addItem = lambda item: None if model.player.getItems() else add(item)
        self.assertFalse(dialog.historyBringAnkhegShells())
        self.assertFalse(model.player.getItems())
        self.assertTrue(dialog.canBringAnkhegShells())
        model.player.addItem = add
        self.assertTrue(dialog.historyBringAnkhegShells())
        self.assertFalse(dialog.historyBringAnkhegShells())
        self.assertTrue(dialog.finishHistoryChoices())
        self.assertFalse(dialog.canBringAnkhegShells())
        self.assertEqual(2, len(model.player.getItems()))
        self.assertEqual(
            {"ankhegShell1", "ankhegShell2"},
            {shell.getStringProperty("plugin_cityStartingPossession") for shell in model.player.getItems()},
        )
        self.assertEqual(
            "notStarted", model.game_map.getStringProperty("plugin_cityQuest_fentenShells") or "notStarted"
        )

    def testVoletaOriginalChoicesKeepTheirOrderAndOnlyTheFarewellRecordsHerWarning(self):
        config = json.loads((ROOT / "res/maps/baldursGate/config.json").read_bytes())
        dialog = config["cityAr0146Actor8Dialog"]["properties"]
        classic = next(row["classicDialogue"] for row in DOCUMENT["quests"] if row["id"] == "voletaMaze")
        self.assertEqual("42492a57619c219735b7c15a7bfd559388f0677f5889ce6a09303f42840e1b21", classic["sha256"])
        self.assertEqual(
            [10833, 10834, 10835, 10840, 10843, 10844, 10848, 11733, 11734],
            [state["line"] for state in classic["states"]],
        )
        edges = [edge for state in classic["states"] for edge in state["choices"]]
        self.assertEqual(list(range(14)), [edge["transition"] for edge in edges])
        self.assertEqual(
            [10836, 10838, 10839, 10837, 10842, 10849, 10850, 10845, 10846, 11730, 11729, 11727, None, 10029],
            [edge["reply"] for edge in edges],
        )
        self.assertEqual([(12, 11735)], [(edge["transition"], edge["journal"]) for edge in edges if "journal" in edge])
        states = {row["properties"]["stateId"]: row["properties"] for row in dialog["states"]}
        expected = [[1, 3, 2], [4, 5], [6, 5], [6, 5], [8], [8], [8], [None], [7]]
        self.assertEqual({"ENTRY", *(f"STATE{i}" for i in range(1, 9))}, states.keys())
        for index, destinations in enumerate(expected):
            state = states["ENTRY" if index == 0 else f"STATE{index}"]
            options = [opt["properties"] for opt in state["options"]]
            replies = options[: len(destinations)]
            self.assertEqual(list(range(len(replies))), [opt["number"] for opt in replies])
            self.assertEqual(
                ["EXIT" if dst is None else f"STATE{dst}" for dst in destinations],
                [opt["nextStateId"] for opt in replies],
            )
            if index == 0:
                self.assertEqual(
                    {"showInventory", "pickPocket", "attack", None},
                    {opt.get("action") for opt in options[len(replies) :]},
                )
            else:
                self.assertEqual(len(replies), len(options))
            if index == 7:
                self.assertEqual("questVoletaMazeHear", replies[0]["action"])
            else:
                self.assertNotIn("questVoletaMazeHear", [opt.get("action") for opt in replies])

    def testVoletaWarningPersistsOnceAndCanBeHeardAgainAfterOldOrNewCompletion(self):
        for prior in ("", "active", "completed"):
            with self.subTest(prior=prior):
                model = CityModel()
                actor = model.actor(
                    "Voleta Stiletto",
                    "AR0146",
                    sourceActor="AR0146#actor8",
                    sourceCreature="VOLETA",
                    sourceDialogue="VOLETA",
                )
                dialog = model.dialog(actor)
                actor.setStringProperty("sourceCreature", "IMPOSTOR")
                self.assertFalse(dialog.canAcceptVoletaMaze())
                self.assertFalse(dialog.questVoletaMazeHear())
                actor.setStringProperty("sourceCreature", "VOLETA")
                game_map = model.game_map
                key = "cityVoletaMazeQuest"
                if prior:
                    model.player.addQuest(key)
                    game_map.setStringProperty("plugin_cityQuest_voletaMaze", prior)
                    model.player.checkQuests()
                before = model.player.getGold(), model.player.getNumericProperty("exp"), set(model.player.items)
                self.assertTrue(dialog.acceptVoletaMaze())
                self.assertEqual(prior, game_map.getStringProperty("plugin_cityQuest_voletaMaze"))
                self.assertEqual(0, game_map.getNumericProperty("plugin_cityVoletaJournal"))
                self.assertTrue(dialog.questVoletaMazeHear())
                self.assertTrue(dialog.acceptVoletaMaze())
                self.assertTrue(dialog.questVoletaMazeHear())
                self.assertEqual(11735, game_map.getNumericProperty("plugin_cityVoletaJournal"))
                self.assertEqual("completed", game_map.getStringProperty("plugin_cityQuest_voletaMaze"))
                self.assertTrue(game_map.getBoolProperty("plugin_cityFlag_voletaWarned"))
                self.assertEqual(1, len(model.player.getCompletedQuests()))
                self.assertFalse(model.player.getQuests())
                entry = next(iter(model.player.getCompletedQuests()))
                self.assertIn("Undercity", entry.getObjective())
                self.assertIn("jellies", entry.getObjective())
                self.assertEqual("No reward.", entry.getReward())
                self.assertEqual(
                    before, (model.player.getGold(), model.player.getNumericProperty("exp"), set(model.player.items))
                )
                model.player.moveTo(20, 20, 0)
                self.assertFalse(dialog.canAcceptVoletaMaze())
                self.assertFalse(dialog.questVoletaMazeHear())

    def testFentenUsesFirstReactionBeforeCheckingThePartyShells(self):
        for reaction, expected in ((6, "departed"), (7, "ordinary"), (11, "ordinary"), (12, "favorable")):
            with self.subTest(reaction=reaction):
                model = CityModel(intelligence=reaction)
                actor = model.actor("Fenten", "AR0619", sourceCreature="FENTEN", sourceDialogue="FENTEN")
                shell = model.item("MISC12")
                dialog = model.dialog(actor)
                gold = model.player.getGold()
                dialog.talk()
                self.assertEqual(expected, actor.getStringProperty("plugin_cityFentenGreeting"))
                self.assertIn(shell, model.player.getItems())
                self.assertEqual(gold, model.player.getGold())
                if reaction < 7:
                    self.assertTrue(actor.getBoolProperty("plugin_cityDeparted"))
                    self.assertIsNone(model.game_map.getObjectByName(actor.getName()))
                    model.clock.applySchedules()
                    self.assertIsNone(model.game_map.getObjectByName(actor.getName()))
                else:
                    self.assertEqual("active", model.game_map.getStringProperty("plugin_cityQuest_fentenShells"))
                    self.assertFalse(dialog.acceptFentenShells())

    def testFentenBuysAllActualPartyShellsForOnePaymentAndAcceptsLaterLots(self):
        model = CityModel(intelligence=11)
        actor = model.actor("Fenten", "AR0619", sourceCreature="FENTEN", sourceDialogue="FENTEN")
        follower = model.actor("Follower", "AR0619")
        model.clock.setObjectProperty("plugin_cityCompanion_" + follower.getName(), follower)
        model.clock.setStringProperty("plugin_cityRoster", json.dumps([follower.getName()]))
        dialog = model.dialog(actor)
        self.assertTrue(dialog.acceptFentenShells())  # Includes the previously supported quest-menu entry.
        shells = [model.item("MISC12"), model.item("MISC12"), model.item("MISC12", follower)]
        other = model.item("MISC55", follower)
        gold = model.player.getGold()
        dialog.talk()
        self.assertEqual(gold + 250, model.player.getGold())
        self.assertEqual(set(shells), set(actor.getItems()))
        self.assertEqual([other], follower.getItems())
        self.assertEqual([], model.player.getItems())
        self.assertFalse(dialog.questFentenShellsComplete())
        dialog.talk()
        self.assertEqual(gold + 250, model.player.getGold())
        later = model.item("MISC12", follower)
        self.assertTrue(dialog.canQuestFentenShellsComplete())
        self.assertTrue(dialog.questFentenShellsComplete())
        self.assertIn(later, actor.getItems())
        self.assertEqual(gold + 500, model.player.getGold())

    def testFentenRestoresShellsToTheirOwnersIfRemovalFailsMidSale(self):
        model = CityModel(intelligence=12)
        actor = model.actor("Fenten", "AR0619", sourceCreature="FENTEN", sourceDialogue="FENTEN")
        dialog = model.dialog(actor)
        self.assertTrue(dialog.acceptFentenShells())
        first, second = model.item("MISC12"), model.item("MISC12")
        remove = model.player.removeQuestItem
        model.player.removeQuestItem = lambda predicate: None if predicate(second) else remove(predicate)
        gold = model.player.getGold()
        self.assertFalse(dialog.questFentenShellsComplete())
        self.assertEqual({first, second}, set(model.player.getItems()))
        self.assertEqual([], actor.getItems())
        self.assertEqual(gold, model.player.getGold())
        model.player.removeQuestItem = remove
        self.assertTrue(dialog.questFentenShellsComplete())
        self.assertEqual({first, second}, set(actor.getItems()))
        self.assertEqual(gold + 250, model.player.getGold())

    def testCityItemNameUsesTheIdentifiedThenUnidentifiedNameThenSourceCode(self):
        from scripts.build_baldurs_gate_city import nativeItem

        source = json.loads((ROOT / "tests/fixtures/baldurs_gate_city_source.json").read_text(encoding="utf-8"))
        fallback = {
            key: row["unidentifiedName"]
            for key, row in source["items"].items()
            if not row.get("displayName") and row.get("unidentifiedName")
        }
        self.assertEqual(
            {"MAGE04": "Ring", "MAGE06": "Ring", "REGHP2": "Ring", "SW1H11": "Flame Blade", "GHOUL1": "Ghoul Touch"},
            fallback,
        )
        for code, label in fallback.items():
            with self.subTest(code=code):
                row = source["items"][code]
                self.assertEqual(0xFFFFFFFF, row["identified_name_strref"])
                self.assertEqual(label, nativeItem(code, row)["properties"]["label"])
                self.assertEqual(code, nativeItem(code, {**row, "unidentifiedName": ""})["properties"]["label"])
                self.assertEqual(
                    "Identified", nativeItem(code, {**row, "displayName": "Identified"})["properties"]["label"]
                )

    def testOldCityItemNamesUpdateOnceAcrossOwnersEquipmentAndGround(self):
        model = CityModel()
        model.resources.update(json.loads((ROOT / "res/maps/baldursGate/config.json").read_text(encoding="utf-8")))
        clock = model.clock
        owner = model.createObject("cityAr0132Actor1")
        model.game_map.addObject(owner)
        book = model.createObject("cityItemBook10")
        model.player.addItem(book)
        held = []
        for code, expected, identified in (
            ("MAGE04", "Ring", False),
            ("SW1H11", "Flame Blade", True),
            ("GHOUL1", "Ghoul Touch", False),
            ("MAGE06", "Ring", True),
            ("REGHP2", "Ring", False),
        ):
            key = "cityItem" + code.capitalize()
            item = model.createObject(key)
            item.setStringProperty("label", code)
            item.setBoolProperty("plugin_cityUnidentified", not identified)
            held.append((item, expected, identified))
        model.player.items.append(held[0][0])
        model.player.equipped["rightHand"] = held[1][0]
        owner.items.append(held[2][0])
        owner.equipped["other"] = held[3][0]
        model.game_map.addObject(held[4][0])
        renamed = model.createObject("cityItemMage04")
        renamed.setStringProperty("label", "Copper band")
        owner.items.append(renamed)
        parked = model.createObject("cityAr0161Actor1")
        parked_ring = model.createObject("cityItemMage04")
        parked_ring.setStringProperty("label", "MAGE04")
        parked.addItem(parked_ring)
        clock.setObjectProperty("plugin_cityParked_" + parked.getName(), parked)
        clock.setStringProperty("plugin_cityParkedActors", "city-json:" + json.dumps([parked.getName()]))
        clock.restoreLegacyItemNames()
        for item, expected, identified in held:
            self.assertEqual(expected, item.getStringProperty("label"))
            self.assertEqual(not identified, item.getBoolProperty("plugin_cityUnidentified"))
        self.assertIs(model.player.equipped["rightHand"], held[1][0])
        self.assertIs(owner.equipped["other"], held[3][0])
        self.assertEqual("Copper band", renamed.getStringProperty("label"))
        self.assertEqual("Ring", parked_ring.getStringProperty("label"))
        self.assertEqual("History of Calimshan", book.getStringProperty("label"))
        self.assertTrue(clock.getBoolProperty("plugin_cityItemNamesCurrent"))
        with patch.object(
            model.game_map, "getObjects", side_effect=AssertionError("Completed name migration repeated")
        ):
            clock.restoreLegacyItemNames()

    def testDucalCaptiveOlderSaveMigrationPreservesLootAndUsesLiveCharm(self):
        from tests.gameplay_routes_baldurs_gate import documents

        city = CityModel()
        actor_id, chest_id = "cityAr0111Actor4", "cityAr0111Container1"
        city.resources[actor_id] = documents()["config"][actor_id]
        chest = CityObject(
            city,
            chest_id,
            sourceContainer="AR0111#container1",
            sourceLockDifficulty=90,
            locked=False,
            looted=True,
            contents="city-json:[]",
        )
        city.game_map.addObject(chest)
        city.clock.setStringProperty("areaAtlas", json.dumps(documents()["geometry"]["atlas"]))
        list(city.clock.resumeAfterVerifiedLoadFlow())
        self.assertEqual(90, chest.getNumericProperty("sourceLockDifficulty"))
        self.assertIsNone(city.game_map.getObjectByName(actor_id))
        city.player.moveTo(131, 63, 1)
        list(city.clock.resumeAfterVerifiedLoadFlow())
        actor = city.game_map.getObjectByName(actor_id)
        self.assertIsNotNone(actor)
        self.assertEqual(100, chest.getNumericProperty("sourceLockDifficulty"))
        self.assertTrue(chest.getBoolProperty("forbidPicking"))
        self.assertFalse(chest.getBoolProperty("locked"))
        self.assertTrue(chest.getBoolProperty("looted"))
        self.assertEqual("city-json:[]", chest.getStringProperty("contents"))
        list(city.clock.resumeAfterVerifiedLoadFlow())
        self.assertIs(actor, city.game_map.getObjectByName(actor_id))
        dialog = city.dialog(actor)
        self.assertTrue(dialog.canSpeakDucalCaptive())
        city.game_map.setNumericProperty("plugin_cityTicks", 20)
        for effect_id, area, deadline, turns, expected in (
            ("cityCharmEffect", "AR0111", 21, 1, True),
            ("cityCharmEffect", "AR0111", 20, 1, False),
            ("cityCharmEffect", "AR0111", 21, 0, False),
            ("cityCharmEffect", "AR0100", 21, 1, False),
            ("otherEffect", "AR0111", 21, 1, False),
        ):
            with self.subTest(effect=effect_id, area=area, deadline=deadline, turns=turns):
                active = city.effect_type(
                    city, effect_id, timeLeft=turns, plugin_cityCharmArea=area, plugin_cityCharmExpiresAt=deadline
                )
                actor.setEffects([active])
                self.assertEqual(expected, dialog.canSpeakCharmedDucalCaptive())
                self.assertEqual(not expected, dialog.canSpeakDucalCaptive())
        city.player.moveTo(0, 0, 0)
        self.assertFalse(dialog.canSpeakDucalCaptive())

    def testPreviouslySettledPalaceSaveCorrectsBashingWithoutUndoingPlayerProgress(self):
        city = CityModel()
        city.game_map.setBoolProperty("plugin_cityDucalCaptiveSettled", True)
        chest = CityObject(
            city,
            "cityAr0111Container1",
            sourceContainer="AR0111#container1",
            sourceLockDifficulty=100,
            forbidPicking=True,
            forbidForcing=False,
            locked=False,
            looted=True,
            contents="city-json:[]",
        )
        city.game_map.addObject(chest)
        city.clock.settleDucalCaptive()
        self.assertTrue(chest.getBoolProperty("forbidForcing"))
        self.assertTrue(chest.getBoolProperty("looted"))
        self.assertFalse(chest.getBoolProperty("locked"))
        self.assertEqual("city-json:[]", chest.getStringProperty("contents"))
        self.assertIsNone(city.game_map.getObjectByName("cityAr0111Actor4"))

    def testLoadedBasementDoesNotPlaceTheCaptiveOnTheHero(self):
        from tests.gameplay_routes_baldurs_gate import documents

        city = CityModel()
        actor_id = "cityAr0111Actor4"
        city.resources[actor_id] = documents()["config"][actor_id]
        city.clock.setStringProperty("areaAtlas", json.dumps(documents()["geometry"]["atlas"]))
        city.player.moveTo(141, 52, 1)
        list(city.clock.resumeAfterVerifiedLoadFlow())
        self.assertIsNone(city.game_map.getObjectByName(actor_id))
        self.assertFalse(city.game_map.getBoolProperty("plugin_cityDucalCaptiveSettled"))
        city.player.moveTo(141, 53, 1)
        city.clock.settleDucalCaptive()
        actor = city.game_map.getObjectByName(actor_id)
        self.assertEqual((141, 52, 1), (actor.getCoords().x, actor.getCoords().y, actor.getCoords().z))
        self.assertTrue(city.game_map.getBoolProperty("plugin_cityDucalCaptiveSettled"))

    def testDucalCaptiveReleaseAndRecordedDeathDoNotRematerialize(self):
        from tests.gameplay_routes_baldurs_gate import documents

        actor_id = "cityAr0111Actor4"
        for freed in (False, True):
            with self.subTest(freed=freed):
                city = CityModel()
                city.resources[actor_id] = documents()["config"][actor_id]
                if freed:
                    actor = city.createObject(actor_id)
                    city.game_map.addObject(actor)
                    city.clock.initializeActor(actor)
                    city.game_map.setStringProperty("plugin_cityHistory", '{"cloakwoodWorkers":"freed"}')
                else:
                    city.game_map.setStringProperty("plugin_cityDeaths", json.dumps({actor_id: True}))
                deaths = city.game_map.getStringProperty("plugin_cityDeaths")
                city.clock.settleDucalCaptive()
                city.clock.settleDucalCaptive()
                self.assertIsNone(city.game_map.getObjectByName(actor_id))
                self.assertEqual(deaths, city.game_map.getStringProperty("plugin_cityDeaths"))
                self.assertTrue(city.game_map.getBoolProperty("plugin_cityDucalCaptiveSettled"))

    def testNadineFirstRefusalSurvivesAHigherReactionAndEuricNeedsHisMothersQuest(self):
        model = CityModel(intelligence=6)
        mother = model.actor("Nadine", "AR0715", sourceCreature="NADINE")
        son = model.actor("Euric", "AR1306", sourceCreature="EURIC")
        amulet = model.item("AMUL14")
        dialog = model.dialog(mother)
        dialog.talk()
        self.assertTrue(mother.getBoolProperty("plugin_cityNadineRefusedHelp"))
        model.player.stats.setNumericProperty("intelligence", 12)
        self.assertFalse(dialog.acceptNadineEuric())
        dialog.talk()
        self.assertFalse(model.game_map.getNumericProperty("plugin_cityNadineJournal"))
        model.dialog(son).talk()
        self.assertIn(amulet, model.player.items)
        self.assertFalse(model.game_map.getBoolProperty("plugin_cityFlag_euricAmuletGiven"))
        self.assertEqual(0, model.player.getNumericProperty("exp"))

    def testRestoringAnOlderCompletedNadineQuestDoesNotRegrantHerReward(self):
        model = CityModel()
        mother = model.actor("Nadine", "AR0715", sourceCreature="NADINE")
        model.game_map.removeObject(mother)
        mother.setStringProperty("name", "cityAr0715Actor1")
        model.game_map.addObject(mother)
        document = json.loads(json.dumps(DOCUMENT))
        saved = next(row for row in document["quests"] if row["id"] == "nadineEuric")
        del saved["classicDialogue"]
        saved["outcomes"][0]["effects"].pop("departActors")
        model.clock.setStringProperty("questDefinitions", json.dumps(document))
        model.resources["cityClock"] = {"properties": {"questDefinitions": json.dumps(DOCUMENT)}}
        model.game_map.setStringProperty("plugin_cityQuest_nadineEuric", "completed")
        before = (model.player.getGold(), model.player.getNumericProperty("exp"), tuple(model.player.items))
        self.assertFalse(model.game_map.getBoolProperty("plugin_cityNadineQuestRestored"))
        self.assertIs(mother, model.game_map.getObjectByName(mother.getName()))
        tick = model.game_map.getNumericProperty("plugin_cityTicks")
        list(model.clock.resumeAfterVerifiedLoadFlow())
        list(model.clock.resumeAfterVerifiedLoadFlow())
        self.assertEqual(tick, model.game_map.getNumericProperty("plugin_cityTicks"))
        self.assertIs(mother, model.clock.getObjectProperty("plugin_cityParked_" + mother.getName()))
        parked = decodeCityData(model.clock.getStringProperty("plugin_cityParkedActors"))
        self.assertEqual(1, parked.count(mother.getName()))
        self.assertTrue(model.game_map.getBoolProperty("plugin_cityNadineQuestRestored"))
        self.assertEqual(15780, model.game_map.getNumericProperty("plugin_cityNadineJournal"))
        self.assertIsNone(model.game_map.getObjectByName(mother.getName()))
        self.assertTrue(mother.getBoolProperty("plugin_cityDeparted"))
        self.assertEqual(
            before, (model.player.getGold(), model.player.getNumericProperty("exp"), tuple(model.player.items))
        )

    def testEuricTakesTheActualCompanionsAmuletOnceAndNadineTransfersHerOwnNecklace(self):
        model = CityModel(intelligence=12)
        mother = model.actor("Nadine", "AR0715", sourceCreature="NADINE")
        son = model.actor("Euric", "AR1306", sourceCreature="EURIC")
        companion = model.actor("Companion")
        model.clock.setStringProperty("plugin_cityRoster", json.dumps([companion.getName()]))
        model.clock.setObjectProperty("plugin_cityCompanion_" + companion.getName(), companion)
        model.dialog(mother).talk()
        self.assertEqual(15780, model.game_map.getNumericProperty("plugin_cityNadineJournal"))
        amulet = next(
            item for item in model.player.items if item.getStringProperty("plugin_citySourceItem") == "AMUL14"
        )
        reward = next(item for item in mother.items if item.getStringProperty("plugin_citySourceItem") == "AMUL01")
        model.player.removeQuestItem(lambda item: item is amulet)
        companion.addItem(amulet)
        dialog = model.dialog(son)
        self.assertTrue(dialog.canQuestNadineEuricDeliver())
        dialog.talk()
        self.assertIn(amulet, son.items)
        self.assertNotIn(amulet, companion.items)
        dialog.talk()
        self.assertEqual(1100, model.player.getNumericProperty("exp"))
        model.dialog(mother).talk()
        self.assertIn(reward, model.player.items)
        self.assertTrue(mother.getBoolProperty("plugin_cityDeparted"))
        self.assertEqual(1500, model.player.getNumericProperty("exp"))

    def testNadineRewardsOnlyALivingEuricAtAnEligibleReactionAndLeavesOnce(self):
        for reaction, dead, outcome, award in (
            (6, False, None, 0),
            (7, False, "complete", 300),
            (11, False, "complete", 300),
            (12, False, "favorable", 400),
            (11, True, None, 0),
            (12, True, None, 0),
        ):
            with self.subTest(reaction=reaction, dead=dead):
                model = CityModel(intelligence=10)
                mother = model.actor("Nadine", "AR0715", sourceCreature="NADINE")
                son = model.actor("Euric", "AR1306", sourceCreature="EURIC")
                dialog = model.dialog(mother)
                self.assertTrue(dialog.acceptNadineEuric())
                necklace = next(i for i in mother.items if i.getStringProperty("plugin_citySourceItem") == "AMUL01")
                self.assertTrue(model.dialog(son).questNadineEuricDeliver())
                if dead:
                    model.kill(son)
                model.player.stats.setNumericProperty("intelligence", reaction)
                dialog = model.dialog(mother)
                before = model.player.getNumericProperty("exp")
                visible = [key for key in ("complete", "favorable") if dialog.canQuestOutcome("nadineEuric", key)]
                self.assertEqual([outcome] if outcome else [], visible)
                if outcome:
                    self.assertTrue(dialog.performQuestOutcome("nadineEuric", outcome))
                    self.assertIn(necklace, model.player.items)
                    self.assertNotIn(necklace, mother.items)
                    self.assertTrue(mother.getBoolProperty("plugin_cityDeparted"))
                    self.assertFalse(dialog.performQuestOutcome("nadineEuric", outcome))
                else:
                    self.assertIn(necklace, mother.items)
                    self.assertFalse(mother.getBoolProperty("plugin_cityDeparted"))
                self.assertEqual(before + award, model.player.getNumericProperty("exp"))

    def testAngelKillSelectorsUseTheSameAuditedAreaCreature(self):
        from tests.gameplay_routes_baldurs_gate import documents, selectorMatches

        source = documents()["source"]["areas"]["AR0005"]["actors"]
        actual = [row for row in source if row["creature"] == "CATP"]
        self.assertEqual(1, len(actual))
        self.assertEqual("AR0005#actor2", actual[0]["sourceId"])
        self.assertEqual("Angel the Cat", actual[0]["displayName"])
        selector = {"creature": actual[0]["creature"], "area": "AR0005"}
        outcomes = [
            outcome
            for row in DOCUMENT["quests"]
            for outcome in row["outcomes"]
            if (row["id"] == "bherenCat" or row["id"] == "petrineRing" and outcome["id"] == "catKilled")
        ]
        self.assertEqual(3, len(outcomes))
        for outcome in outcomes:
            with self.subTest(outcome=outcome["id"]):
                self.assertEqual([selector], outcome["conditions"]["kills"])
                matches = [
                    name
                    for name, entry in documents()["config"].items()
                    if entry.get("class") == "CCreature"
                    and selectorMatches(entry["properties"], outcome["conditions"]["kills"][0], name)
                ]
                self.assertEqual(["cityAr0005Actor2"], matches)
        self.assertFalse(
            selectorMatches({"label": "Angel", "sourceCreature": "CAT", "sourceArea": "AR0005"}, selector, "decoy")
        )
        self.assertFalse(
            selectorMatches(
                {"label": "Angel the Cat", "sourceCreature": "CATP", "sourceArea": "AR0004"}, selector, "decoy"
            )
        )

    def testBherenCatRewardsRejectLookalikesAndTransferTheActualCloakOnce(self):
        for reputation, outcome, alternate in ((8, "complete", "lowStanding"), (7, "lowStanding", "complete")):
            with self.subTest(reputation=reputation, outcome=outcome):
                model = CityModel()
                model.game_map.setNumericProperty("plugin_cityReputation", reputation)
                bheren = model.actor("Bheren", "AR0004", sourceCreature="BHEREN")
                dialog = model.dialog(bheren)
                self.assertTrue(dialog.acceptBherenCat())
                cloak = next(
                    item for item in bheren.items if item.getStringProperty("plugin_citySourceItem") == "CLCK01"
                )
                self.assertFalse(dialog.canQuestOutcome("bherenCat", outcome))
                for label, area, creature in (("Angel", "AR0005", "CAT"), ("Angel the Cat", "AR0004", "CATP")):
                    model.kill(model.actor(label, area, sourceCreature=creature))
                    self.assertFalse(dialog.canQuestOutcome("bherenCat", outcome))
                cat = model.actor("Angel the Cat", "AR0005", sourceCreature="CATP", sourceActor="AR0005#actor2")
                self.assertFalse(dialog.canQuestOutcome("bherenCat", outcome))
                model.kill(cat)
                self.assertTrue(dialog.canQuestOutcome("bherenCat", outcome))
                self.assertFalse(dialog.canQuestOutcome("bherenCat", alternate))
                gold = model.player.getGold()
                xp = model.player.getNumericProperty("exp")
                standing = model.game_map.getNumericProperty("plugin_cityStanding")
                self.assertTrue(dialog.performQuestOutcome("bherenCat", outcome))
                self.assertEqual(gold, model.player.getGold())
                self.assertEqual(xp + (400 if reputation == 8 else 0), model.player.getNumericProperty("exp"))
                self.assertEqual(
                    standing - (1 if reputation == 8 else 0), model.game_map.getNumericProperty("plugin_cityStanding")
                )
                self.assertEqual("completed", model.game_map.getStringProperty("plugin_cityQuest_bherenCat"))
                if reputation == 7:
                    self.assertIn(cloak, model.player.items)
                    self.assertNotIn(cloak, bheren.items)
                else:
                    self.assertIn(cloak, bheren.items)
                    self.assertNotIn(cloak, model.player.items)
                before = (model.player.getGold(), model.player.getNumericProperty("exp"), tuple(model.player.items))
                self.assertFalse(dialog.performQuestOutcome("bherenCat", outcome))
                self.assertEqual(
                    before, (model.player.getGold(), model.player.getNumericProperty("exp"), tuple(model.player.items))
                )

    def testPetrineCatDeathRequiresTheAuditedCatAndRetainsTheUnreturnedRing(self):
        model = CityModel()
        petrine = model.actor("Petrine", "AR0200")
        dialog = model.dialog(petrine)
        self.assertTrue(dialog.acceptPetrineRing())
        ring = model.item("RING16")
        for label, area, creature in (("Angel", "AR0005", "CAT"), ("Angel the Cat", "AR0004", "CATP")):
            model.kill(model.actor(label, area, sourceCreature=creature))
            self.assertFalse(dialog.canQuestPetrineRingCatKilled())
        cat = model.actor("Angel the Cat", "AR0005", sourceCreature="CATP", sourceActor="AR0005#actor2")
        self.assertFalse(dialog.canQuestPetrineRingCatKilled())
        model.kill(cat)
        self.assertTrue(dialog.canQuestPetrineRingCatKilled())
        gold = model.player.getGold()
        xp = model.player.getNumericProperty("exp")
        standing = model.game_map.getNumericProperty("plugin_cityStanding")
        self.assertIn("Angel", model.player.getQuests()[0].getHint())
        self.assertTrue(dialog.questPetrineRingCatKilled())
        self.assertTrue(model.game_map.getBoolProperty("plugin_cityOutcome_petrineRing_catKilled"))
        self.assertFalse(model.game_map.getBoolProperty("plugin_cityOutcome_petrineRing_complete"))
        entry = model.player.getCompletedQuests()[0]
        self.assertIn("died", entry.getObjective())
        self.assertIn("standing", entry.getReward())
        self.assertNotIn("500", entry.getReward())
        self.assertNotIn("returned", entry.getObjective())
        self.assertEqual(gold, model.player.getGold())
        self.assertEqual(xp, model.player.getNumericProperty("exp"))
        self.assertEqual(standing - 1, model.game_map.getNumericProperty("plugin_cityStanding"))
        self.assertIn(ring, model.player.items)
        self.assertNotIn(ring, petrine.items)
        self.assertEqual("completed", model.game_map.getStringProperty("plugin_cityQuest_petrineRing"))
        self.assertFalse(dialog.questPetrineRingCatKilled())
        self.assertEqual(standing - 1, model.game_map.getNumericProperty("plugin_cityStanding"))
        self.assertIn(ring, model.player.items)

    def testOptionalRelocationReferencesUseNativePresenceBeforeTypedObjectReads(self):
        original = ModelObject.getObjectProperty

        def strict_object(owner, key):
            if key not in owner.properties:
                raise IndexError("vstd::meta: property not found: " + key)
            value = original(owner, key)
            if value is not None and not isinstance(value, ModelObject):
                raise RuntimeError("bad any_cast")
            return value

        for location in ("absent", "live", "cached", "parked", "corpse", "wrongType"):
            with self.subTest(location=location):
                model = CityModel()
                name = "optionalCanonical"
                actor = model.actor(name, "AR0100", sourceCreature="NARLEN")
                model.clock.setStringProperty(
                    "relocationDefinitions",
                    json.dumps(
                        [
                            {
                                "id": "narlen",
                                "canonicalActorId": actor.getName(),
                                "sourceCreature": "NARLEN",
                                "scenes": [],
                            }
                        ]
                    ),
                )
                cache = "plugin_cityRelocationActor_narlen"
                if location != "live":
                    model.game_map.removeObject(actor)
                if location in ("cached", "parked", "corpse"):
                    key = cache if location == "cached" else "plugin_city" + location.title() + "_" + actor.getName()
                    model.clock.setObjectProperty(key, actor)
                if location == "wrongType":
                    model.clock.setStringProperty(cache, "wrong primitive type")
                with patch.object(ModelObject, "getObjectProperty", strict_object):
                    if location == "wrongType":
                        with self.assertRaisesRegex(RuntimeError, "bad any_cast"):
                            model.clock.relocateActors()
                    else:
                        model.clock.relocateActors()
                        if location == "absent":
                            self.assertFalse(hasattr(model.clock, cache))
                        else:
                            self.assertIs(actor, model.clock.getObjectProperty(cache))

    def testCityModelKeepsLateResourceImportsBoundToItsNativeShapedApi(self):
        model = CityModel()
        other = CityModel()
        source_method = type(model.clock).ensureCitySourceKillXp
        self.assertEqual(str(SCRIPT), source_method.__code__.co_filename)
        resource_import = source_method.__globals__["__builtins__"]["__import__"]
        api = resource_import("game", fromlist=("CGame",))
        other_api = type(other.clock).ensureCitySourceKillXp.__globals__["__builtins__"]["__import__"]("game")
        self.assertIsNot(api, other_api)
        self.assertFalse(hasattr(api.CGameObject, "getMap"))
        self.assertTrue(hasattr(api.CMapObject, "getMap"))
        self.assertFalse(hasattr(model, "resolve"))
        self.assertFalse(hasattr(api.CGame, "resolve"))
        with patch.dict(sys.modules, game=ModuleType("foreignGame")):
            self.assertIs(api, resource_import("game"))
            self.assertTrue(model.clock.ensureCitySourceKillXp())
        self.assertTrue(model.game_map.getBoolProperty("plugin_citySourceKillXp"))
        self.assertFalse(other.game_map.getBoolProperty("plugin_citySourceKillXp"))
        for name, level in (("os", 0), ("_game", 0), ("game", 1)):
            with self.subTest(name=name, level=level), self.assertRaises(ImportError):
                resource_import(name, level=level)

    def testCityModelUsesRealPolicyToRefuseForeignAndStaleBindings(self):
        for invalid in ("foreignMap", "inactiveContext", "missingClock", "epochChangedAfterWrite"):
            with self.subTest(invalid=invalid):
                model = CityModel()
                if invalid == "foreignMap":
                    model.game_map.setStringProperty("mapName", "candlekeep")
                    self.assertFalse(model.clock.ensureCitySourceKillXp())
                    self.assertFalse(model.game_map.getBoolProperty("plugin_citySourceKillXp"))
                    continue
                if invalid == "inactiveContext":
                    model.context.active = False
                elif invalid == "missingClock":
                    model.game_map.removeObject(model.clock)
                else:
                    original = ModelObject.setBoolProperty

                    def setAndInvalidate(obj, key, value):
                        original(obj, key, value)
                        model.map_binding_epoch += 1

                    api = type(model.clock).ensureCitySourceKillXp.__globals__["__builtins__"]["__import__"]("game")
                    api.CGameObject.setBoolProperty = staticmethod(setAndInvalidate)
                with self.assertRaises(model.clock.PoisonBindingChanged):
                    model.clock.ensureCitySourceKillXp()
                self.assertEqual(
                    invalid == "epochChangedAfterWrite",
                    model.game_map.getBoolProperty("plugin_citySourceKillXp"),
                )

    def sevenSunsDeathModel(self):
        model = CityModel()
        originals = []
        for name, source, area, creature in (
            ("cityAr0601Actor1", "AR0601#actor1", "AR0601", "DOPMER"),
            ("cityAr0601Actor3", "AR0601#actor3", "AR0601", "DOPMER"),
            ("cityAr0602Actor1", "AR0602#actor1", "AR0602", "DOPMER"),
            ("cityAr0602Actor2", "AR0602#actor2", "AR0602", "DOPMER"),
            ("cityAr0603Actor2", "AR0603#actor2", "AR0603", "DOPPSS"),
        ):
            actor = CityCreature(
                model,
                name,
                sourceActor=source,
                sourceArea=area,
                sourceCreature=creature,
                sourceDialogue="DOPMER" if creature == "DOPMER" else "",
            )
            model.game_map.addObject(actor)
            model.clock.initializeActor(actor)
            originals.append(actor)
        return model, originals

    def sevenSunsModelCount(self, model):
        count = getattr(model.clock, "sevenSunsDeathCount", None)
        return count() if count else 0

    def sevenSunsReplacement(self, model, old):
        actor = CityCreature(
            model,
            old.getName(),
            typeId="citySevenSunsRevealedDoppss",
            sourceActor=old.getStringProperty("sourceActor"),
            sourceArea=old.getStringProperty("sourceArea"),
            sourceCreature="DOPPSS",
        )
        model.game_map.removeObject(old)
        model.game_map.addObject(actor)
        model.clock.setObjectProperty("plugin_citySevenSunsMerchantOld_" + old.getName(), old)
        model.clock.setObjectProperty("plugin_citySevenSunsMerchantNew_" + old.getName(), actor)
        model.game_map.setStringProperty(
            "plugin_citySevenSunsMerchantState",
            "city-json:" + json.dumps({"version": 1, "actors": {old.getName(): {"status": "replaced"}}}),
        )
        return actor

    def sevenSunsDestroyEvent(self, model, actor):
        actor.setHp(0)
        if model.game_map.getObjectByName(actor.getName()) is actor:
            model.game_map.removeObject(actor)
        model.createObject("BaldursGateDeathTrigger").trigger(actor, None)

    def testSevenSunsRetiredOriginalCannotStealGenericClaimOrReplacementCredit(self):
        model, originals = self.sevenSunsDeathModel()
        old = originals[0]
        current = self.sevenSunsReplacement(model, old)
        self.sevenSunsDestroyEvent(model, old)
        self.assertFalse(model.game_map.getBoolProperty("plugin_cityDeath_" + old.getName()))
        self.assertIsNone(model.clock.getObjectProperty("plugin_cityCorpse_" + old.getName()))
        self.assertEqual(0, self.sevenSunsModelCount(model))
        self.assertIs(current, model.game_map.getObjectByName(old.getName()))
        self.sevenSunsDestroyEvent(model, current)
        self.assertEqual(1, self.sevenSunsModelCount(model))
        self.assertIs(current, model.clock.getObjectProperty("plugin_cityCorpse_" + old.getName()))
        self.assertEqual(
            "DOPPSS", decodeCityData(model.game_map.getStringProperty("plugin_cityDeaths"))[old.getName()]["creature"]
        )

    def testSevenSunsCountsExactlyFiveOwnedDeathsOnceAndPreservesGenericRecords(self):
        model, originals = self.sevenSunsDeathModel()
        for expected, actor in enumerate(originals, 1):
            self.sevenSunsDestroyEvent(model, actor)
            self.assertEqual(expected, self.sevenSunsModelCount(model))
            self.sevenSunsDestroyEvent(model, actor)
            self.assertEqual(expected, self.sevenSunsModelCount(model))
            self.assertIs(actor, model.clock.getObjectProperty("plugin_cityCorpse_" + actor.getName()))
        rows = decodeCityData(model.game_map.getStringProperty("plugin_cityDeaths"))
        self.assertEqual({actor.getName() for actor in originals}, set(rows))
        for area in ("AR0601", "AR0602", "AR0603"):
            self.assertTrue(model.game_map.getBoolProperty("plugin_cityCombatObserved_" + area))
        self.assertFalse(model.game_map.getBoolProperty("plugin_cityOutcome_scarDoppelgangers_complete"))

    def testSevenSunsLivingActorsAndForgedFlagsOrRowsCannotGrantCredit(self):
        model, originals = self.sevenSunsDeathModel()
        actor = originals[0]
        model.createObject("BaldursGateDeathTrigger").trigger(actor, None)
        self.assertEqual(0, self.sevenSunsModelCount(model))
        row = {
            "sourceActor": actor.getStringProperty("sourceActor"),
            "area": "AR0601",
            "creature": "DOPMER",
            "role": "original",
        }
        model.game_map.setStringProperty(
            "plugin_citySevenSunsDeaths", "city-json:" + json.dumps({"version": 1, "lineages": {actor.getName(): row}})
        )
        model.game_map.setBoolProperty("plugin_cityDeath_" + actor.getName(), True)
        model.game_map.setBoolProperty("plugin_cityFlag_fiveSSDoppleDead", True)
        self.assertEqual(0, self.sevenSunsModelCount(model))
        model.clock.setObjectProperty("plugin_cityCorpse_" + actor.getName(), actor)
        self.assertEqual(0, self.sevenSunsModelCount(model))
        model.game_map.removeObject(actor)
        self.assertTrue(actor.isAlive())
        self.assertEqual(0, self.sevenSunsModelCount(model))

    def testSevenSunsSameNameCloneDoesNotReplaceCanonicalOwner(self):
        model, originals = self.sevenSunsDeathModel()
        original = originals[4]
        impostor = CityCreature(model, original.getName(), **original.properties)
        model.game_map.removeObject(original)
        model.game_map.addObject(impostor)
        model.clock.initializeActor(impostor)
        self.sevenSunsDestroyEvent(model, impostor)
        self.assertEqual(0, self.sevenSunsModelCount(model))
        self.assertIs(original, model.clock.getObjectProperty("plugin_citySevenSunsOriginal_" + original.getName()))

    def testSevenSunsWrongSourceAndUnrelatedDeathsKeepGenericBookkeepingOnly(self):
        model, originals = self.sevenSunsDeathModel()
        originals[0].setStringProperty("sourceActor", "AR0601#actor99")
        self.sevenSunsDestroyEvent(model, originals[0])
        for name, creature in (("cityAr0601Actor2", "DOPPSM"), ("cityAr0603Actor1", "JHASSO")):
            actor = CityCreature(model, name, sourceCreature=creature, sourceArea="AR0603", sourceActor="AR0603#actor1")
            model.game_map.addObject(actor)
            model.clock.setObjectProperty("plugin_citySevenSunsMerchantOld_" + name, actor)
            self.sevenSunsDestroyEvent(model, actor)
            self.assertIs(actor, model.clock.getObjectProperty("plugin_cityCorpse_" + name))
        self.assertEqual(0, self.sevenSunsModelCount(model))
        self.assertEqual(3, len(decodeCityData(model.game_map.getStringProperty("plugin_cityDeaths"))))

    def testSevenSunsJsonRoundtripKeepsOnceCountWithSameOwnedAliases(self):
        model, originals = self.sevenSunsDeathModel()
        actor = originals[4]
        self.sevenSunsDestroyEvent(model, actor)
        self.assertEqual(1, self.sevenSunsModelCount(model))
        witness = decodeCityData(model.game_map.getStringProperty("plugin_citySevenSunsDeaths"))
        model.game_map.setStringProperty(
            "plugin_citySevenSunsDeaths", "city-json:" + json.dumps(json.loads(json.dumps(witness)))
        )
        self.assertEqual(1, self.sevenSunsModelCount(model))
        self.sevenSunsDestroyEvent(model, actor)
        self.assertEqual(1, self.sevenSunsModelCount(model))
        self.assertEqual(witness, decodeCityData(model.game_map.getStringProperty("plugin_citySevenSunsDeaths")))

    def testSevenSunsExistingDeathRecordWithoutWitnessIsNotInferred(self):
        model = CityModel()
        actor = CityCreature(
            model, "cityAr0603Actor2", sourceActor="AR0603#actor2", sourceArea="AR0603", sourceCreature="DOPPSS"
        )
        model.game_map.addObject(actor)
        self.sevenSunsDestroyEvent(model, actor)
        self.assertEqual(0, self.sevenSunsModelCount(model))
        self.assertIs(actor, model.clock.getObjectProperty("plugin_cityCorpse_" + actor.getName()))

    def testSevenSunsReplacementRestoreBindsExistingOldNewAliasesWithoutInferringDeaths(self):
        model, originals = self.sevenSunsDeathModel()
        old = originals[0]
        current = self.sevenSunsReplacement(model, old)
        model.clock.properties.pop("plugin_citySevenSunsOriginal_" + old.getName(), None)
        model.clock.initializeActor(current)
        self.assertIs(old, model.clock.getObjectProperty("plugin_citySevenSunsOriginal_" + old.getName()))
        self.assertEqual(0, self.sevenSunsModelCount(model))
        self.sevenSunsDestroyEvent(model, current)
        self.assertEqual(1, self.sevenSunsModelCount(model))

    def testSevenSunsReplacementNeedsExactOldNewPointersAndCommittedRole(self):
        for mismatch in ("new", "old", "status", "masqueradeOriginal"):
            with self.subTest(mismatch=mismatch):
                model, originals = self.sevenSunsDeathModel()
                old = originals[0]
                current = self.sevenSunsReplacement(model, old)
                if mismatch == "new":
                    model.clock.setObjectProperty("plugin_citySevenSunsMerchantNew_" + old.getName(), originals[1])
                elif mismatch == "old":
                    model.clock.setObjectProperty(
                        "plugin_citySevenSunsMerchantOld_" + old.getName(),
                        CityCreature(model, old.getName(), **old.properties),
                    )
                elif mismatch == "masqueradeOriginal":
                    current.setStringProperty("sourceCreature", "DOPMER")
                    current.setStringProperty("sourceDialogue", "DOPMER")
                    current.setStringProperty("typeId", current.getName())
                else:
                    model.game_map.setStringProperty(
                        "plugin_citySevenSunsMerchantState",
                        'city-json:{"actors":{"cityAr0601Actor1":{"status":"pending"}}}',
                    )
                self.sevenSunsDestroyEvent(model, current)
                self.assertEqual(0, self.sevenSunsModelCount(model))
                self.assertIs(current, model.clock.getObjectProperty("plugin_cityCorpse_" + current.getName()))

    def testSevenSunsInvalidWitnessLeavesGenericDeathRecordCorpseAndCombatObservation(self):
        for document in (
            {"version": True, "lineages": {}},
            {"version": 1, "lineages": {}, "count": 5},
            {"version": 1, "lineages": {"unrelated": {}}},
        ):
            with self.subTest(document=document):
                model, originals = self.sevenSunsDeathModel()
                actor = originals[4]
                text = "city-json:" + json.dumps(document)
                model.game_map.setStringProperty("plugin_citySevenSunsDeaths", text)
                self.sevenSunsDestroyEvent(model, actor)
                self.assertEqual(0, self.sevenSunsModelCount(model))
                self.assertEqual(text, model.game_map.getStringProperty("plugin_citySevenSunsDeaths"))
                self.assertIs(actor, model.clock.getObjectProperty("plugin_cityCorpse_" + actor.getName()))
                self.assertTrue(model.game_map.getBoolProperty("plugin_cityCombatObserved_AR0603"))

    def testSevenSunsCanonicalSourceRequiresExactAreaActorDialogueAndConfiguredType(self):
        for key, wrong in (
            ("sourceArea", "AR0602"),
            ("sourceActor", "AR0601#actor99"),
            ("sourceDialogue", "DOPPSM"),
            ("typeId", "unrelatedCreature"),
        ):
            with self.subTest(key=key):
                model, originals = self.sevenSunsDeathModel()
                actor = originals[0]
                actor.setStringProperty(key, wrong)
                self.sevenSunsDestroyEvent(model, actor)
                self.assertEqual(0, self.sevenSunsModelCount(model))

    def testSevenSunsMalformedMerchantReceiptFailsClosedWithoutBreakingGenericDeath(self):
        for document in (
            [],
            {"actors": []},
            {"actors": {"cityAr0601Actor1": []}},
            {"actors": {"cityAr0601Actor1": None}},
        ):
            with self.subTest(document=document):
                model, originals = self.sevenSunsDeathModel()
                current = self.sevenSunsReplacement(model, originals[0])
                model.game_map.setStringProperty(
                    "plugin_citySevenSunsMerchantState", "city-json:" + json.dumps(document)
                )
                self.sevenSunsDestroyEvent(model, current)
                self.assertEqual(0, self.sevenSunsModelCount(model))
                self.assertIs(current, model.clock.getObjectProperty("plugin_cityCorpse_" + current.getName()))
                self.assertTrue(model.game_map.getBoolProperty("plugin_cityCombatObserved_AR0601"))

    def testSevenSunsMalformedJsonCannotBreakGenericDeathOrGrantCount(self):
        for key in ("plugin_citySevenSunsDeaths", "plugin_citySevenSunsMerchantState"):
            with self.subTest(key=key):
                model, originals = self.sevenSunsDeathModel()
                actor = (
                    self.sevenSunsReplacement(model, originals[0]) if key.endswith("MerchantState") else originals[4]
                )
                model.game_map.setStringProperty(key, "city-json:{broken")
                self.sevenSunsDestroyEvent(model, actor)
                self.assertEqual(0, self.sevenSunsModelCount(model))
                self.assertIs(actor, model.clock.getObjectProperty("plugin_cityCorpse_" + actor.getName()))
                self.assertTrue(
                    model.game_map.getBoolProperty("plugin_cityCombatObserved_" + actor.getStringProperty("sourceArea"))
                )

    def testSevenSunsMcpCannotDispatchTriggerOrGameEventDirectly(self):
        import mcp

        class CTrigger:
            def trigger(self, *_args):
                raise AssertionError("A direct MCP trigger must remain denied")

        class CEventHandler:
            def gameEvent(self, *_args):
                raise AssertionError("A direct MCP event must remain denied")

        server = mcp.EngineMcpServer(Path("."), Path("unused-native-build"))
        server.handles.update(trigger=CTrigger(), handler=CEventHandler(), clock=CityModel().clock)
        try:
            for handle, method in (
                ("trigger", "trigger"),
                ("trigger", "triggerFlow"),
                ("handler", "gameEvent"),
                ("handler", "gameEventAsync"),
                ("clock", "recordSevenSunsDeath"),
                ("clock", "bindSevenSunsDeathOwner"),
                ("clock", "initializeActor"),
            ):
                response = server._engine_handle_call({"handle": handle, "method": method})
                self.assertTrue(response["isError"], response)
                self.assertIn("not exported", response["structuredContent"]["error"])
            response = server._engine_handle_call({"handle": "clock", "method": "sevenSunsDeathCount"})
            self.assertFalse(response["isError"], response)
            self.assertEqual(0, response["structuredContent"]["result"])
            self.assertNotIn("CTrigger.trigger", mcp.MCP_ALLOWED_EXPORTS)
            self.assertNotIn("CEventHandler.gameEvent", mcp.MCP_ALLOWED_EXPORTS)
        finally:
            server.close()

    def testResourceCallbacksUseOnlyNativeAllowedBuiltins(self):
        allowed = nativePluginBuiltins()
        unsupported = unsupportedPluginBuiltins(SCRIPT.read_text(encoding="utf-8"), allowed)
        self.assertEqual([], unsupported)
        model = CityModel()
        self.assertEqual(set(allowed), set(model.namespace["__builtins__"]))
        for missing in ("next", "zip", "id", "KeyError"):
            self.assertNotIn(missing, model.namespace["__builtins__"])

    def testNativeIterationHelpersKeepFirstMatchAndShortestPairSemantics(self):
        model = CityModel()
        observed = []

        def values():
            for value in (7, 8, 9):
                observed.append(value)
                yield value

        self.assertEqual(7, model.namespace["firstMatch"](values(), -1))
        self.assertEqual([7], observed)
        self.assertEqual(-1, model.namespace["firstMatch"]([], -1))
        self.assertIsNone(model.namespace["firstMatch"]([]))
        self.assertEqual([(1, "a"), (2, "b")], list(model.namespace["pairedValues"]([1, 2, 3], ("a", "b"))))
        self.assertEqual([], list(model.namespace["pairedValues"]([], [1])))

    def testEveryAuthoredQuestAndExcursionHasRealConcreteCallbacks(self):
        model = CityModel()
        dialog = model.createObject("BaldursGateDialog")
        for quest in DOCUMENT["quests"]:
            for selector in quest["givers"] + [s for row in quest["outcomes"] for s in row.get("at", [])]:
                properties = {
                    "label": selector.get("label", ""),
                    "sourceArea": selector.get("area", ""),
                    "sourceCreature": selector.get("creature", ""),
                }
                for row in questDialogRows(DOCUMENT, properties):
                    self.assertTrue(callable(getattr(dialog, row["action"], None)), row)
                    self.assertTrue(callable(getattr(dialog, row["condition"], None)), row)
        tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
        self.assertNotIn(
            "BaldursGateCreature", {node.name for node in ast.walk(tree) if isinstance(node, ast.ClassDef)}
        )
        self.assertFalse(DOCUMENT["originalParityEstablished"])

    def testInventoryUsesOriginalSourceIndicesAfterExcludedEditionRows(self):
        model = CityModel()
        actor = model.actor(
            "Guard",
            sourceInventory=json.dumps(
                [
                    {"sourceIndex": 0, "item": "MISC01", "flags": 1},
                    {"sourceIndex": 2, "item": "SW1H01", "flags": 15, "expiration": 77, "charges": [3, 4, 5]},
                ]
            ),
            sourceItemSlots=json.dumps([2] + [65535] * 39),
        )
        model.clock.initializeActor(actor)
        sword = actor.getEquipped()["rightHand"]
        self.assertEqual("SW1H01", sword.getStringProperty("plugin_citySourceItem"))
        self.assertEqual([3, 4, 5], decodeCityData(sword.getStringProperty("plugin_cityCharges")))
        self.assertEqual(1, sword.getNumericProperty("plugin_cityQuantity"))
        self.assertEqual(77, sword.getNumericProperty("plugin_cityExpiration"))
        self.assertTrue(sword.getBoolProperty("plugin_cityUnstealable"))
        self.assertTrue(sword.getBoolProperty("plugin_cityUndroppable"))
        self.assertTrue(sword.getBoolProperty("plugin_cityStolen"))
        model.clock.initializeActor(actor)
        self.assertEqual(2, len(actor.items) + len(actor.equipped))

    def testQuestOutcomeCommitsOnceBeforeYieldingTheNativeJournalCheck(self):
        model = CityModel(intelligence=12)
        actor = model.actor("Quinn", "AR0157")
        model.clock.initializeActor(actor)
        dialog = model.dialog(actor)
        self.assertTrue(dialog.acceptQuinnDagger())
        model.item("DAGG06")
        before = model.player.getNumericProperty("exp"), model.player.getGold()
        model.player.checkQuests = Mock(wraps=model.player.checkQuests)
        flow = dialog.performQuestOutcomeFlow("quinnDagger", "complete")
        try:
            pending = next(flow)
            self.assertEqual("gui.checkQuests", pending["operation"])
            self.assertEqual((model.player,), pending["args"])
            model.player.checkQuests.assert_not_called()
            self.assertEqual("completed", model.game_map.getStringProperty("plugin_cityQuest_quinnDagger"))
            expected = before[0] + 950, before[1]
            self.assertEqual(expected, (model.player.getNumericProperty("exp"), model.player.getGold()))
            self.assertFalse(dialog.questQuinnDaggerComplete(), "A suspended journal check cannot grant twice")
            pending["args"][0].checkQuests()
            with self.assertRaises(StopIteration) as completed:
                flow.send(None)
            self.assertIs(True, completed.exception.value)
            model.player.checkQuests.assert_called_once_with()
            self.assertEqual(expected, (model.player.getNumericProperty("exp"), model.player.getGold()))
            self.assertEqual(1, len(model.player.getCompletedQuests()))
        finally:
            flow.close()

    def testRewardStockAndPriorTheftShareOneItemAndDoNotRespawn(self):
        model = CityModel(intelligence=12)
        actor = model.actor("Quinn", "AR0157")
        model.clock.initializeActor(actor)
        reward = next(item for item in actor.items if item.getStringProperty("plugin_citySourceItem") == "MISC32")
        actor.removeQuestItem(lambda item: item == reward)
        model.player.addItem(reward)
        model.clock.initializeActor(actor)
        dialog = model.dialog(actor)
        self.assertTrue(dialog.acceptQuinnDagger())
        model.item("DAGG06")
        before = model.player.getNumericProperty("exp"), model.player.getGold()
        self.assertTrue(dialog.questQuinnDaggerComplete())
        self.assertEqual((before[0] + 950, before[1]), (model.player.getNumericProperty("exp"), model.player.getGold()))
        self.assertEqual(
            [reward],
            [item for item in model.player.items if item.getStringProperty("plugin_citySourceItem") == "MISC32"],
        )
        self.assertFalse(dialog.questQuinnDaggerComplete())
        self.assertEqual("completed", model.game_map.getStringProperty("plugin_cityQuest_quinnDagger"))

    def testSocialBoundarySelectsExactlyOneConditionalReward(self):
        for intelligence, expected_xp, expected_gold in ((11, 400, 80), (12, 900, 0)):
            with self.subTest(intelligence=intelligence):
                model = CityModel(intelligence=intelligence)
                actor = model.actor("Rinnie", "AR0006")
                model.clock.initializeActor(actor)
                dialog = model.dialog(actor)
                self.assertTrue(dialog.acceptRinnieBook())
                model.item("BOOK55")
                before = model.player.getGold()
                eligible = [row for row in DOCUMENT["quests"] if row["id"] == "rinnieBook"][0]
                choices = [row for row in eligible["outcomes"] if dialog.canQuestOutcome("rinnieBook", row["id"])]
                self.assertEqual(1, len(choices))
                self.assertTrue(dialog.performQuestOutcome("rinnieBook", choices[0]["id"]))
                self.assertEqual(expected_xp, model.player.getNumericProperty("exp"))
                self.assertEqual(before + expected_gold, model.player.getGold())

    def testLockThresholdsAndSourceProhibitionsTakePrecedence(self):
        model = CityModel()
        box = model.createObject("BaldursGateContainer")
        box.setStringProperty("name", "box")
        box.setBoolProperty("locked", True)
        model.game_map.addObject(box)
        dialog = model.dialog(box)
        for threshold in (12, 16, 18):
            box.setNumericProperty("lockAgility", threshold)
            model.player.stats.setNumericProperty("agility", threshold - 1)
            self.assertFalse(dialog.canUnlock())
            model.player.stats.setNumericProperty("agility", threshold)
            self.assertTrue(dialog.canUnlock())
        box.setBoolProperty("forbidPicking", True)
        self.assertFalse(dialog.canUnlock())
        for threshold in (12, 14):
            box.setNumericProperty("forceStrength", threshold)
            model.player.stats.setNumericProperty("strength", threshold - 1)
            self.assertFalse(dialog.canForce())
            model.player.stats.setNumericProperty("strength", threshold)
            self.assertTrue(dialog.canForce())
        box.setBoolProperty("magicallyLocked", True)
        self.assertFalse(dialog.canForce())

    def testPoisonStartsAtLothanderAcceptanceAndExpiresAtExactDeadline(self):
        model = CityModel()
        marek = model.actor("Marek")
        model.dialog(marek).talk()
        self.assertEqual("", model.game_map.getStringProperty("plugin_cityDeadlines"))
        lothander = model.actor("Lothander")
        self.assertTrue(model.dialog(lothander).acceptMarekPoison())
        model.clock.advanceTicks(11999)
        self.assertEqual("active", model.game_map.getStringProperty("plugin_cityQuest_marekPoison"))
        model.clock.advanceTicks(1)
        self.assertEqual("failed", model.game_map.getStringProperty("plugin_cityQuest_marekPoison"))
        self.assertTrue(model.game_map.getBoolProperty("plugin_cityFlag_poisonFatal"))

    def testPhaseParkingRetainsSameActorInventoryAndDoesNotRecordDeath(self):
        model = CityModel()
        actor = model.actor("Scar", phaseMin=5, phaseMax=5)
        item = model.item("RING16", actor)
        model.clock.initializeActor(actor)
        model.game_map.setNumericProperty("plugin_cityPhase", 7)
        model.clock.applySchedules()
        self.assertIsNone(model.game_map.getObjectByName(actor.getName()))
        self.assertIs(actor, model.clock.getObjectProperty("plugin_cityParked_" + actor.getName()))
        self.assertFalse(model.game_map.getBoolProperty("plugin_cityDeath_" + actor.getName()))
        model.game_map.setNumericProperty("plugin_cityPhase", 5)
        model.clock.applySchedules()
        self.assertIs(actor, model.game_map.getObjectByName(actor.getName()))
        self.assertIn(item, actor.items)

    def testScheduleBitsUseHalfHourCenteredSourceHours(self):
        model = CityModel()
        slot = model.namespace["scheduleSlot"]
        self.assertEqual(7, slot(0))  # 08:00 belongs to bit7, which spans07:30-08:29.
        self.assertEqual(8, slot(25))
        actor = model.actor("Night watch", sourceSchedule=1 << 23)
        model.game_map.setNumericProperty("plugin_cityTicks", 775)  # 23:30
        model.clock.applySchedules()
        self.assertIs(actor, model.game_map.getObjectByName(actor.getName()))
        model.game_map.setNumericProperty("plugin_cityTicks", 825)  # 00:30
        model.clock.applySchedules()
        self.assertIsNone(model.game_map.getObjectByName(actor.getName()))

    def testExcursionRefusalIsPendingAndSuccessfulItemCannotBeGrantedTwice(self):
        model = CityModel()
        actor = model.actor("Quinn", "AR0157")
        dialog = model.dialog(actor)
        self.assertTrue(dialog.acceptQuinnDagger())
        self.assertTrue(dialog.excursionNesterLater())
        self.assertEqual(0, model.game_map.getNumericProperty("plugin_cityTicks"))
        self.assertEqual([], model.player.items)
        self.assertTrue(dialog.excursionNesterRecover())
        self.assertEqual(1200, model.game_map.getNumericProperty("plugin_cityTicks"))
        self.assertEqual(1, len(model.player.items))
        self.assertFalse(dialog.excursionNesterRecover())
        self.assertEqual("active", model.game_map.getStringProperty("plugin_cityQuest_quinnDagger"))

    def palaceModel(self):
        model = CityModel()
        config = json.loads((ROOT / "res/maps/baldursGate/config.json").read_text(encoding="utf-8"))
        model.resources.update(config)
        clock_properties = config["cityClock"]["properties"]
        model.clock.setStringProperty("actorDefinitions", clock_properties["actorDefinitions"])
        model.game_map.setNumericProperty("plugin_cityPhase", 7)
        model.clock.spawnActors("BELT")
        model.clock.spawnActors("LIIA")
        belt = model.game_map.getObjectByName("cityAr0108ScriptActorBelt")
        model.item("MISC78")
        return model, model.dialog(belt)

    def testPalaceNeedsSixRealDeathsButOnlyOneSurvivingDukeAndAlternativeEvidence(self):
        model, dialog = self.palaceModel()
        self.assertTrue(dialog.acceptDucalPalace())
        model.game_map.setBoolProperty("plugin_cityFlag_assassinsExposed", True)
        with patch.object(
            model.clock, "getObjectProperty", side_effect=AssertionError("absent native object property")
        ):
            self.assertFalse(dialog.canQuestDucalPalaceComplete())
        audit = json.loads((ROOT / "tests/fixtures/baldurs_gate_palace_scene_audit.json").read_text(encoding="utf-8"))
        replacements = []
        for shape in audit["transformations"]:
            code = shape["replacements"][0]["creature"]
            old_name = "cityAr0108ScriptActor" + shape["disguise"].capitalize()
            name = "cityPalace" + code.capitalize()
            creature = model.game_map.getObjectByName(name)
            self.assertIsNotNone(creature, name)
            self.assertIsNone(model.game_map.getObjectByName(old_name))
            self.assertEqual(code, creature.getStringProperty("sourceCreature"))
            self.assertEqual("AR0108", creature.getStringProperty("sourceArea"))
            self.assertEqual("cityHostile", creature.getStringProperty("affiliation"))
            self.assertEqual(4000, creature.getNumericProperty("sourceKillXp"))
            self.assertEqual("maps/baldursGate/images/npc/doppelganger", creature.getStringProperty("animation"))
            self.assertFalse(creature.getBoolProperty("npc"))
            replacements.append(creature)
        model.kill(model.game_map.getObjectByName("cityAr0108ScriptActorLiia"))
        for actor in replacements[:-1]:
            model.kill(actor)
        for code in ("NOBLPA", "NOBLPA5", "GDOPP75"):
            model.kill(model.actor("Unrelated creature", "AR0108", sourceCreature=code))
        self.assertFalse(dialog.canQuestDucalPalaceComplete())
        model.clock.spawnActors()
        self.assertIs(replacements[-1], model.game_map.getObjectByName(replacements[-1].getName()))
        self.assertIsNone(model.game_map.getObjectByName(replacements[0].getName()))
        model.kill(replacements[-1])
        self.assertTrue(dialog.questDucalPalaceComplete())
        self.assertFalse(dialog.questDucalPalaceComplete())
        self.assertTrue(model.game_map.getBoolProperty("plugin_cityFlag_palaceCleared"))

    def testPalaceRevealResumesAnInterruptedReplacementAtItsOriginalPosition(self):
        model, dialog = self.palaceModel()
        with patch.object(type(model.clock), "revealPalaceAssassins"):
            self.assertTrue(dialog.acceptDucalPalace())
        old = model.game_map.getObjectByName("cityAr0108ScriptActorNoblpa")
        before = old.getCoords()
        add_object = model.game_map.addObject

        def interrupt(actor):
            if actor.getName() == "cityPalaceGdopp7":
                raise RuntimeError("interrupted replacement")
            add_object(actor)

        with patch.object(model.game_map, "addObject", side_effect=interrupt):
            with self.assertRaisesRegex(RuntimeError, "interrupted replacement"):
                model.clock.revealPalaceAssassins()
        self.assertIsNone(model.game_map.getObjectByName(old.getName()))
        self.assertIsNone(model.game_map.getObjectByName("cityPalaceGdopp7"))
        model.clock.revealPalaceAssassins()
        actor = model.game_map.getObjectByName("cityPalaceGdopp7")
        self.assertEqual(before, actor.getCoords())
        inventory = actor.getItems(), actor.getEquipped()
        model.clock.revealPalaceAssassins()
        self.assertIs(actor, model.game_map.getObjectByName(actor.getName()))
        self.assertEqual(inventory, (actor.getItems(), actor.getEquipped()))

    def testPalaceResumesLegacyActiveFightWithoutRecreatingOrRepayingItsFallenAttacker(self):
        model, dialog = self.palaceModel()
        old_document = json.loads(json.dumps(DOCUMENT))
        palace = next(row for row in old_document["quests"] if row["id"] == "ducalPalace")
        palace["acceptEffects"] = {"hostile": [{"creature": "NOBLPA", "area": "AR0108"}]}
        conditions = palace["outcomes"][0]["conditions"]
        del conditions["palaceAssassinsDefeated"]
        conditions["kills"] = [{"creature": "NOBLPA", "area": "AR0108", "minimum": 6}]
        model.clock.setStringProperty("questDefinitions", "city-json:" + json.dumps(old_document))
        with patch.object(type(model.clock), "revealPalaceAssassins"):
            self.assertTrue(dialog.acceptDucalPalace())
        old = model.game_map.getObjectByName("cityAr0108ScriptActorNoblpa")
        old.setStringProperty("affiliation", "cityHostile")
        old.setBoolProperty("npc", False)
        model.kill(old)
        before_xp = model.player.getNumericProperty("exp")
        model.clock.revealPalaceAssassins()
        self.assertTrue(model.clock.getBoolProperty("plugin_cityPalaceLegacyDefeat"))
        self.assertIsNone(model.game_map.getObjectByName("cityPalaceGdopp7"))
        self.assertIs(old, model.clock.getObjectProperty("plugin_cityCorpse_" + old.getName()))
        self.assertEqual(before_xp, model.player.getNumericProperty("exp"))
        model.game_map.setBoolProperty("plugin_cityFlag_assassinsExposed", True)
        for suffix in ("1", "2", "3", "4", "5"):
            self.assertFalse(dialog.canQuestDucalPalaceComplete())
            revealed = model.game_map.getObjectByName("cityPalaceGdopp7" + suffix)
            self.assertEqual(3, len(revealed.getItems()) + len(revealed.getEquipped()))
            model.kill(revealed)
        self.assertTrue(dialog.questDucalPalaceComplete())
        model.clock.revealPalaceAssassins()
        self.assertFalse(dialog.canQuestDucalPalaceComplete())

    def testFiniteStockInsufficientFundsAndSharedStoreOwnership(self):
        model = CityModel()
        actor = model.actor("Merchant", sourceStore="SHOP")
        dialog = model.dialog(actor)
        model.clock.setStringProperty(
            "storeDefinitions",
            json.dumps(
                {
                    "SHOP": {
                        "flags": 1,
                        "stock": [{"item": "RING16", "flags": 1, "price": 101, "stock": 1, "quantity": 1}],
                        "sell_markup": 100,
                        "buy_markup": 50,
                    }
                }
            ),
        )
        self.assertFalse(dialog.buyStock("SHOP", 0))
        self.assertEqual(100, model.player.getGold())
        model.player.addGold(1)
        self.assertTrue(dialog.buyStock("SHOP", 0))
        self.assertEqual(0, model.player.getGold())
        self.assertFalse(dialog.buyStock("SHOP", 0))
        self.assertEqual(1, len(model.player.items))

    def testBogeymanRewardsAreOwnedByTheCorrectSpeakerAndAppliedOnce(self):
        model = CityModel()
        laerta = model.actor("Laerta", "AR0162")
        voltine = model.actor("Voltine", "AR0162")
        model.clock.initializeActor(laerta)
        model.clock.initializeActor(voltine)
        start = model.dialog(laerta)
        self.assertTrue(start.acceptBogeyman())
        model.kill(model.actor("Gervisse", "AR0162", sourceCreature="GERVIS"))
        reply = model.dialog(voltine)
        self.assertTrue(reply.questBogeymanVoltine())
        self.assertEqual(0, model.player.getNumericProperty("exp"))  # Combat XP belongs to the native resolver.
        self.assertEqual(["WAND09"], [item.getStringProperty("plugin_citySourceItem") for item in model.player.items])
        self.assertFalse(reply.questBogeymanVoltine())
        final = model.dialog(laerta)
        self.assertTrue(final.questBogeymanComplete())
        self.assertEqual(1000, model.player.getNumericProperty("exp"))
        self.assertEqual(
            {"WAND09", "SCRL78"}, {item.getStringProperty("plugin_citySourceItem") for item in model.player.items}
        )

    def testScriptSpawnPersistsActualActorAndNeverRecreatesAfterDeath(self):
        model = CityModel()
        model.resources["scriptGuard"] = {
            "class": "CCreature",
            "properties": {"sourceCreature": "NOBLPA", "sourceArea": "AR0108", "label": "Noble"},
        }
        model.game_map.setNumericProperty("plugin_cityPhase", 7)
        model.game_map.setStringProperty("plugin_cityQuest_ducalPalace", "active")
        model.clock.setStringProperty(
            "actorDefinitions",
            json.dumps(
                [
                    {
                        "id": "scriptGuard",
                        "sourceCreature": "NOBLPA",
                        "x": 1,
                        "y": 2,
                        "z": 0,
                        "phase": 7,
                        "requiresQuest": {"ducalPalace": "active"},
                    }
                ]
            ),
        )
        model.clock.spawnActors()
        actor = model.game_map.getObjectByName("scriptGuard")
        self.assertNotEqual("cityHostile", actor.getStringProperty("affiliation"))
        model.clock.spawnActors()
        self.assertIs(actor, model.game_map.getObjectByName("scriptGuard"))
        model.kill(actor)
        model.clock.spawnActors()
        self.assertIsNone(model.game_map.getObjectByName("scriptGuard"))
        self.assertIs(actor, model.clock.getObjectProperty("plugin_cityCorpse_scriptGuard"))

    def testTempleRevivesTheSameFallenCompanionWithoutCloningInventory(self):
        model = CityModel(intelligence=12)
        follower = model.actor("Tiax", sourceCreature="TIAX")
        sword = model.item("SW1H01", follower)
        follower.equipItem("rightHand", sword)
        potion = model.item("POTN08", follower)
        model.clock.initializeActor(follower)
        self.assertTrue(model.dialog(follower).recruit())
        # The city's native fixed-loot policy awards all droppable possessions before the death callback.
        follower.equipItem("rightHand", None)
        follower.removeQuestItem(lambda item: item == sword)
        model.player.addItem(sword)
        follower.removeQuestItem(lambda item: item == potion)
        model.player.addItem(potion)
        model.kill(follower)
        priest = model.actor("Priest", sourceStore="TEMPLE")
        model.clock.setStringProperty(
            "storeDefinitions", json.dumps({"TEMPLE": {"flags": 32, "cures": [{"spell": "SPPR504", "price": 100}]}})
        )
        self.assertTrue(model.dialog(priest).buyService("TEMPLE", 0))
        self.assertIs(follower, model.game_map.getObjectByName(follower.getName()))
        self.assertEqual({}, follower.getEquipped())
        self.assertNotIn(sword, follower.items)
        self.assertNotIn(potion, follower.items)
        self.assertEqual([sword, potion], model.player.items)
        self.assertEqual(1, follower.getHp())
        self.assertTrue(follower.getBoolProperty("alwaysSimulate"))
        self.assertEqual(follower.getName(), model.game_map.getStringProperty("plugin_cityCompanionNames"))
        self.assertEqual(0, model.player.getGold())

    def companionMenu(self, config, number):
        states = config[f"cityCampaignNpc{number}Dialog"]["properties"]["states"]
        options = states[0]["properties"]["options"]
        actions = {"recruit", "inspectCompanion", "dismiss", "takeCompanionItem"}
        rows = [option["properties"] for option in options if option["properties"].get("action") in actions]
        self.assertCountEqual(actions, [row["action"] for row in rows])
        return {row["action"]: row.get("condition") for row in rows}

    def testAllCompanionMenusExposeTheSameRosterConditions(self):
        config = json.loads(SCRIPT.with_name("config.json").read_text(encoding="utf-8"))
        for number in (1, 13, 15, 16, 19):
            with self.subTest(number=number):
                self.assertEqual(
                    {
                        "recruit": "canAskAboutRecruitment",
                        "inspectCompanion": "canManageCompanion",
                        "dismiss": "canManageCompanion",
                        "takeCompanionItem": "canTakeCompanionItem",
                    },
                    self.companionMenu(config, number),
                )

    def testCompanionMenuFollowsTheSameRosterOwnerAndAvailableItems(self):
        menu = self.companionMenu(json.loads(SCRIPT.with_name("config.json").read_text(encoding="utf-8")), 13)
        model = CityModel(intelligence=12)
        actor = model.actor("Quayle", sourceCreature="QUAYLE")
        model.item("POTN08", actor, plugin_cityUndroppable=True)
        dialog = model.dialog(actor)

        def visible():
            return {action for action, condition in menu.items() if not condition or getattr(dialog, condition)()}

        self.assertEqual({"recruit"}, visible())
        self.assertTrue(dialog.recruit())
        management = {"inspectCompanion", "dismiss"}
        self.assertEqual(management, visible())
        item = model.item("DART02", actor)
        self.assertEqual(management | {"takeCompanionItem"}, visible())
        item.setBoolProperty("plugin_cityUndroppable", True)
        self.assertEqual(management, visible())
        key = "plugin_cityCompanion_" + actor.getName()
        model.clock.setObjectProperty(key, model.actor("Another candidate", sourceCreature="TIAX"))
        self.assertEqual(set(), visible())
        self.assertFalse(dialog.dismiss())
        self.assertFalse(dialog.recruit())
        model.clock.setObjectProperty(key, actor)
        self.assertTrue(dialog.dismiss())
        self.assertEqual({"recruit"}, visible())
        self.assertTrue(dialog.recruit())
        self.assertEqual(management, visible())
        model.player.moveTo(20, 20, 0)
        self.assertEqual(set(), visible())

    def testAloraNeedsNightStagedTalkAndLookoutAgreement(self):
        model = CityModel(intelligence=12)
        alora = model.actor("Alora", "AR0130", sourceCreature="ALORA")
        dialog = model.dialog(alora)
        for _ in range(3):
            dialog.talk()
        self.assertFalse(dialog.recruit())
        model.game_map.setNumericProperty("plugin_cityTicks", 675)  # 21:30
        self.assertFalse(dialog.recruit())
        self.assertTrue(dialog.helpAloraLookout())
        self.assertTrue(dialog.recruit())
        self.assertTrue(alora.getBoolProperty("alwaysSimulate"))

    def testHistorySpawnsAndRecruitsActualEldothAndRemainsWriteOnce(self):
        model = CityModel(intelligence=12)
        start = model.createObject("BaldursGateStart")
        start.setStringProperty("name", "cityStart")
        model.game_map.addObject(start)
        model.resources["eldoth"] = {
            "class": "CCreature",
            "properties": {"sourceCreature": "ELDOTH", "sourceArea": "AR0800", "label": "Eldoth"},
        }
        model.clock.setStringProperty(
            "actorDefinitions",
            json.dumps(
                [
                    {
                        "id": "eldoth",
                        "sourceCreature": "ELDOTH",
                        "x": 0,
                        "y": 0,
                        "z": 0,
                        "phase": 5,
                        "phaseMax": 7,
                        "requiresFlag": "eldothJoined",
                    }
                ]
            ),
        )
        dialog = model.dialog(start)
        self.assertTrue(dialog.historyEldothJoined())
        eldoth = model.game_map.getObjectByName("eldoth")
        self.assertIs(eldoth, model.clock.getObjectProperty("plugin_cityCompanion_eldoth"))
        self.assertFalse(dialog.historyEldothAbsent())
        model.game_map.setNumericProperty("plugin_cityPhase", 7)
        model.clock.applySchedules()
        self.assertIs(eldoth, model.game_map.getObjectByName("eldoth"))

    def eldothHistoryModel(self):
        """Load real city callbacks against the source/model harness, without native acceptance."""
        model = CityModel(intelligence=12)
        start = model.createObject("BaldursGateStart")
        start.setStringProperty("name", "cityStart")
        model.game_map.addObject(start)
        model.resources["eldoth"] = {
            "class": "CCreature",
            "properties": {
                "sourceCreature": "ELDOTH",
                "sourceArea": "AR0800",
                "label": "Eldoth",
                "affiliation": "original",
                "npc": True,
                "sourceInventory": json.dumps([{"item": "SW1H01"}, {"item": "POTN08"}]),
            },
        }
        model.resources["unrelated"] = {
            "class": "CCreature",
            "properties": {"sourceCreature": "UNRELATED", "label": "Unrelated"},
        }
        model.clock.setStringProperty(
            "actorDefinitions",
            json.dumps(
                [
                    {"id": "unrelated", "sourceCreature": "UNRELATED", "x": 2, "y": 0, "z": 0, "phase": 5},
                    {
                        "id": "eldoth",
                        "sourceCreature": "ELDOTH",
                        "x": 0,
                        "y": 0,
                        "z": 0,
                        "phase": 5,
                        "phaseMax": 7,
                        "requiresFlag": "eldothJoined",
                    },
                ]
            ),
        )
        model.game_map.setStringProperty("plugin_cityHistory", 'city-json:{"tenya":"helped"}')
        model.clock.setStringProperty("plugin_citySpawnedActors", 'city-json:["retained"]')
        return model, model.dialog(start)

    def eldothHistoryState(self, model):
        return (
            model.game_map.getStringProperty("plugin_cityHistory"),
            model.clock.getStringProperty("plugin_citySpawnedActors"),
            model.clock.getStringProperty("plugin_cityRoster"),
            model.game_map.getBoolProperty("plugin_cityFlag_eldothJoined"),
            tuple(model.game_map.getObjects()),
            tuple(model.player.getItems()),
            model.player.getGold(),
        )

    def assertEldothHistoryRetry(self, model, dialog):
        self.assertTrue(dialog.historyEldothJoined())
        actor = model.game_map.getObjectByName("eldoth")
        self.assertIsNotNone(actor)
        self.assertIs(actor, model.clock.getObjectProperty("plugin_cityCompanion_eldoth"))
        self.assertEqual(["eldoth"], decodeCityData(model.clock.getStringProperty("plugin_cityRoster")))
        self.assertEqual(
            {"tenya": "helped", "eldoth": "joined"},
            decodeCityData(model.game_map.getStringProperty("plugin_cityHistory")),
        )
        self.assertTrue(model.game_map.getBoolProperty("plugin_cityFlag_eldothJoined"))
        self.assertIsNone(model.game_map.getObjectByName("unrelated"))
        before = self.eldothHistoryState(model)
        self.assertFalse(dialog.historyEldothJoined())
        self.assertFalse(dialog.historyEldothAbsent())
        self.assertEqual(before, self.eldothHistoryState(model))
        return actor

    def testEldothHistorySpawnFailurePreservesModelStateAndExactExceptionThenRetries(self):
        model, dialog = self.eldothHistoryModel()
        before = self.eldothHistoryState(model)
        failure = RuntimeError("Eldoth factory sentinel")
        create_object = model.createObject

        def failEldoth(name):
            if name == "eldoth":
                raise failure
            return create_object(name)

        with patch.object(model, "createObject", side_effect=failEldoth):
            with self.assertRaises(RuntimeError) as caught:
                dialog.historyEldothJoined()
        self.assertIs(failure, caught.exception)
        self.assertEqual(before, self.eldothHistoryState(model))
        self.assertEldothHistoryRetry(model, dialog)

    def testEldothHistoryPartialHookFailureKeepsModelRetryHooksUnique(self):
        model, dialog = self.eldothHistoryModel()
        before = self.eldothHistoryState(model)
        failure = RuntimeError("death hook factory sentinel")
        create_object = model.createObject
        sequence = []

        def createHook(name):
            sequence.append(name)
            if name == "BaldursGateDeathTrigger":
                raise failure
            result = create_object(name)
            if name == "BaldursGatePersonTrigger":
                result.setStringProperty("name", "generatedHook" + str(len(sequence)))
            return result

        with patch.object(model, "createObject", side_effect=createHook):
            with self.assertRaises(RuntimeError) as caught:
                dialog.historyEldothJoined()
        self.assertIs(failure, caught.exception)
        self.assertEqual(before, self.eldothHistoryState(model))
        self.assertEqual(1, len(model.game_map.registered_triggers))
        actor = self.assertEldothHistoryRetry(model, dialog)
        self.assertEqual(
            {"SW1H01", "POTN08"}, {item.getStringProperty("plugin_citySourceItem") for item in actor.getItems()}
        )
        hooks = [(hook.getName(), hook.getStringProperty("event")) for hook in model.game_map.registered_triggers]
        self.assertEqual([("eldoth:onEnter", "onEnter"), ("eldoth:onDestroy", "onDestroy")], hooks)
        self.assertFalse(model.game_map.getBoolProperty("plugin_cityDeath_eldoth"))

    def testEldothHistoryPartialInventoryFailureLeavesPlayerOwnershipAndRetriesFresh(self):
        model, dialog = self.eldothHistoryModel()
        before = self.eldothHistoryState(model)
        failure = RuntimeError("second source item sentinel")
        create_object = model.createObject
        discarded = []

        def failItem(name):
            if name == "cityItemPotn08":
                raise failure
            result = create_object(name)
            if name == "eldoth":
                discarded.append(result)
            return result

        with patch.object(model, "createObject", side_effect=failItem):
            with self.assertRaises(RuntimeError) as caught:
                dialog.historyEldothJoined()
        self.assertIs(failure, caught.exception)
        self.assertEqual(before, self.eldothHistoryState(model))
        self.assertEqual(1, len(discarded[0].getItems()))
        actor = self.assertEldothHistoryRetry(model, dialog)
        self.assertIsNot(discarded[0], actor)
        self.assertEqual(2, len(actor.getItems()))
        self.assertEqual(before[5:], self.eldothHistoryState(model)[5:])

    def testEldothHistoryControllerFailureRollsBackNewActorInModel(self):
        for fail_target in (False, True):
            with self.subTest(fail_target=fail_target):
                model, dialog = self.eldothHistoryModel()
                model.game_map.setBoolProperty("plugin_cityFlag_eldothJoined", True)
                before = self.eldothHistoryState(model)
                failure = RuntimeError("controller sentinel")
                create_object = model.createObject

                def failController(name):
                    if name == "CTargetController":
                        if not fail_target:
                            raise failure
                        controller = create_object(name)
                        controller.setStringProperty = Mock(side_effect=failure)
                        return controller
                    return create_object(name)

                with patch.object(model, "createObject", side_effect=failController):
                    with self.assertRaises(RuntimeError) as caught:
                        dialog.historyEldothJoined()
                self.assertIs(failure, caught.exception)
                self.assertEqual(before, self.eldothHistoryState(model))
                self.assertEldothHistoryRetry(model, dialog)
                self.assertEqual(2, len(model.game_map.registered_triggers))

    def testEldothHistoryPreexistingActorSurvivesControllerFailureInModel(self):
        model, dialog = self.eldothHistoryModel()
        actor = model.createObject("eldoth")
        old_controller = model.createObject("CController")
        actor.setController(old_controller)
        model.game_map.addObject(actor)
        item = model.item("RING16", actor)
        actor.effects.append(item)
        before_actor = dict(actor.properties), tuple(actor.items), tuple(actor.effects), actor.getGold()
        before = self.eldothHistoryState(model)
        failure = RuntimeError("existing actor controller sentinel")
        create_object = model.createObject

        def failController(name):
            if name == "CTargetController":
                raise failure
            return create_object(name)

        with patch.object(model.clock, "spawnActors", side_effect=AssertionError("Must reuse existing Eldoth")):
            with patch.object(model, "createObject", side_effect=failController):
                with self.assertRaises(RuntimeError) as caught:
                    dialog.historyEldothJoined()
            self.assertIs(failure, caught.exception)
            self.assertEqual(before, self.eldothHistoryState(model))
            self.assertEqual(
                before_actor, (dict(actor.properties), tuple(actor.items), tuple(actor.effects), actor.getGold())
            )
            self.assertIs(actor, self.assertEldothHistoryRetry(model, dialog))
        self.assertEqual([item], actor.getItems())
        self.assertEqual([item], actor.getEffects())

    def testEldothHistoryRefusalFrozenFullAndUnavailableChoicesDoNoModelWork(self):
        for blocked in ("absent", "frozen", "full", "wrongStart", "tooFar", "dead"):
            with self.subTest(blocked=blocked):
                model, dialog = self.eldothHistoryModel()
                if blocked == "absent":
                    self.assertTrue(dialog.historyEldothAbsent())
                elif blocked == "frozen":
                    self.assertTrue(dialog.finishHistoryChoices())
                elif blocked == "full":
                    model.clock.setStringProperty("plugin_cityRoster", json.dumps(["a", "b", "c", "d", "e"]))
                elif blocked == "wrongStart":
                    actor = model.actor("Other")
                    dialog = model.dialog(actor)
                elif blocked == "tooFar":
                    model.player.moveTo(9, 9, 0)
                elif blocked == "dead":
                    actor = model.createObject("eldoth")
                    actor.setHp(0)
                    model.game_map.addObject(actor)
                before = self.eldothHistoryState(model)
                with patch.object(model, "createObject", side_effect=AssertionError("No factory work expected")):
                    self.assertFalse(dialog.historyEldothJoined())
                self.assertEqual(before, self.eldothHistoryState(model))

    def testEldothHistoryMissingSpawnDefinitionPreservesModelChoiceForRetry(self):
        model, dialog = self.eldothHistoryModel()
        definitions = model.clock.getStringProperty("actorDefinitions")
        model.clock.setStringProperty("actorDefinitions", "[]")
        before = self.eldothHistoryState(model)
        self.assertFalse(dialog.historyEldothJoined())
        self.assertEqual(before, self.eldothHistoryState(model))
        model.clock.setStringProperty("actorDefinitions", definitions)
        self.assertEldothHistoryRetry(model, dialog)

    def testEldothHistoryCleanupUsesCapturedModelMapAndPreservesOriginalException(self):
        model, dialog = self.eldothHistoryModel()
        original_map = model.game_map
        before = self.eldothHistoryState(model)
        replacement = CityMap(model)
        replacement.setBoolProperty("plugin_cityFlag_eldothJoined", True)
        replacement.setStringProperty("plugin_cityHistory", "replacement history")
        failure = RuntimeError("map replacement sentinel")
        create_object = model.createObject

        def replaceMap(name):
            if name == "CTargetController":
                model.game_map = replacement
                raise failure
            return create_object(name)

        with patch.object(model, "createObject", side_effect=replaceMap):
            with self.assertRaises(RuntimeError) as caught:
                dialog.historyEldothJoined()
        self.assertIs(failure, caught.exception)
        self.assertTrue(replacement.getBoolProperty("plugin_cityFlag_eldothJoined"))
        self.assertEqual("replacement history", replacement.getStringProperty("plugin_cityHistory"))
        self.assertEqual([], replacement.getObjects())
        model.game_map = original_map
        self.assertEqual(before, self.eldothHistoryState(model))
        self.assertEldothHistoryRetry(model, dialog)

    def testEldothHistoryControllerMapReplacementReturnsFalseWithoutModelCommit(self):
        model, dialog = self.eldothHistoryModel()
        original_map = model.game_map
        before = self.eldothHistoryState(model)
        replacement = CityMap(model)
        create_object = model.createObject

        def replaceMap(name):
            result = create_object(name)
            if name == "CTargetController":
                model.game_map = replacement
            return result

        with patch.object(model, "createObject", side_effect=replaceMap):
            self.assertFalse(dialog.historyEldothJoined())
        self.assertEqual({}, replacement.properties)
        model.game_map = original_map
        self.assertEqual(before, self.eldothHistoryState(model))

    def testEldothHistoryCleanupFailureDoesNotMaskOriginalModelException(self):
        model, dialog = self.eldothHistoryModel()
        failure = RuntimeError("primary controller sentinel")
        cleanup_failure = ValueError("secondary cleanup sentinel")
        create_object = model.createObject

        def failController(name):
            if name == "CTargetController":
                raise failure
            return create_object(name)

        with patch.object(model, "createObject", side_effect=failController):
            with patch.object(model.game_map, "removeObject", side_effect=cleanup_failure):
                with self.assertRaises(RuntimeError) as caught:
                    dialog.historyEldothJoined()
        self.assertIs(failure, caught.exception)
        self.assertEqual({"tenya": "helped"}, decodeCityData(model.game_map.getStringProperty("plugin_cityHistory")))
        self.assertFalse(model.game_map.getBoolProperty("plugin_cityFlag_eldothJoined"))
        self.assertEqual("", model.clock.getStringProperty("plugin_cityRoster"))
        self.assertIsNotNone(model.game_map.getObjectByName("eldoth"))

    def testEldothHistoryReentrantFullRosterPreservesNewModelRosterWithoutJoining(self):
        model, dialog = self.eldothHistoryModel()
        before_history = model.game_map.getStringProperty("plugin_cityHistory")
        before_spawned = model.clock.getStringProperty("plugin_citySpawnedActors")
        create_object = model.createObject

        def fillRoster(name):
            result = create_object(name)
            if name == "CTargetController":
                model.clock.setStringProperty("plugin_cityRoster", json.dumps(["a", "b", "c", "d", "e"]))
            return result

        with patch.object(model, "createObject", side_effect=fillRoster):
            self.assertFalse(dialog.historyEldothJoined())
        self.assertEqual(["a", "b", "c", "d", "e"], decodeCityData(model.clock.getStringProperty("plugin_cityRoster")))
        self.assertEqual(before_history, model.game_map.getStringProperty("plugin_cityHistory"))
        self.assertEqual(before_spawned, model.clock.getStringProperty("plugin_citySpawnedActors"))
        self.assertFalse(model.game_map.getBoolProperty("plugin_cityFlag_eldothJoined"))
        self.assertIsNone(model.game_map.getObjectByName("eldoth"))

    def testEldothHistoryReentrantFreezeOrChoicePreservesModelHistory(self):
        for choice in ("freeze", "absent"):
            with self.subTest(choice=choice):
                model, dialog = self.eldothHistoryModel()
                create_object = model.createObject
                chosen_history = []

                def chooseHistory(name):
                    result = create_object(name)
                    if name == "CTargetController":
                        if choice == "freeze":
                            self.assertTrue(dialog.finishHistoryChoices())
                        else:
                            self.assertTrue(dialog.historyEldothAbsent())
                        chosen_history.append(model.game_map.getStringProperty("plugin_cityHistory"))
                    return result

                with patch.object(model, "createObject", side_effect=chooseHistory):
                    self.assertFalse(dialog.historyEldothJoined())
                self.assertEqual(chosen_history[0], model.game_map.getStringProperty("plugin_cityHistory"))
                self.assertEqual(
                    "unspecified" if choice == "freeze" else "absent", decodeCityData(chosen_history[0])["eldoth"]
                )
                self.assertEqual("", model.clock.getStringProperty("plugin_cityRoster"))
                self.assertIsNone(model.game_map.getObjectByName("eldoth"))
                self.assertFalse(model.game_map.getBoolProperty("plugin_cityFlag_eldothJoined"))

    def testEldothHistoryReentrantOtherChoiceSurvivesModelSuccessAndRepeat(self):
        model, dialog = self.eldothHistoryModel()
        model.game_map.setStringProperty("plugin_cityHistory", "{}")
        create_object = model.createObject

        def chooseTenya(name):
            result = create_object(name)
            if name == "CTargetController":
                self.assertTrue(dialog.historyTenyaKilled())
            return result

        with patch.object(model, "createObject", side_effect=chooseTenya):
            self.assertTrue(dialog.historyEldothJoined())
        self.assertEqual(
            {"tenya": "killed", "eldoth": "joined"},
            decodeCityData(model.game_map.getStringProperty("plugin_cityHistory")),
        )
        self.assertEqual(["eldoth"], decodeCityData(model.clock.getStringProperty("plugin_cityRoster")))
        state = self.eldothHistoryState(model)
        self.assertFalse(dialog.historyEldothJoined())
        self.assertEqual(state, self.eldothHistoryState(model))

    def testEldothHistoryReentrantActorRemovalDeathOrReplacementPreventsModelJoin(self):
        for mutation in ("remove", "kill", "replace"):
            with self.subTest(mutation=mutation):
                model, dialog = self.eldothHistoryModel()
                actor = model.createObject("eldoth")
                old_controller = model.createObject("CController")
                actor.setController(old_controller)
                model.game_map.addObject(actor)
                item = model.item("RING16", actor)
                before_history = model.game_map.getStringProperty("plugin_cityHistory")
                create_object = model.createObject
                replacements = []

                def changeActor(name):
                    result = create_object(name)
                    if name == "CTargetController":
                        if mutation == "kill":
                            actor.setHp(0)
                        else:
                            model.game_map.removeObject(actor)
                            if mutation == "replace":
                                replacement = create_object("eldoth")
                                replacements.append(replacement)
                                model.game_map.addObject(replacement)
                    return result

                with patch.object(model, "createObject", side_effect=changeActor):
                    self.assertFalse(dialog.historyEldothJoined())
                self.assertEqual(before_history, model.game_map.getStringProperty("plugin_cityHistory"))
                self.assertEqual("", model.clock.getStringProperty("plugin_cityRoster"))
                self.assertIs(old_controller, actor.properties["controller"])
                self.assertTrue(actor.getBoolProperty("npc"))
                self.assertFalse(actor.getBoolProperty("alwaysSimulate"))
                self.assertEqual([item], actor.getItems())
                if mutation == "kill":
                    self.assertIs(actor, model.game_map.getObjectByName("eldoth"))
                    self.assertFalse(actor.isAlive())
                elif mutation == "replace":
                    self.assertIs(replacements[0], model.game_map.getObjectByName("eldoth"))
                else:
                    self.assertIsNone(model.game_map.getObjectByName("eldoth"))

    def testEldothHistoryReentrantRosterEntryIsNotDuplicatedInModel(self):
        model, dialog = self.eldothHistoryModel()
        create_object = model.createObject
        other = model.actor("Tiax", sourceCreature="TIAX")

        def addRosterEntry(name):
            result = create_object(name)
            if name == "CTargetController":
                actor = model.game_map.getObjectByName("eldoth")
                model.clock.setObjectProperty("plugin_cityCompanion_eldoth", actor)
                model.clock.setObjectProperty("plugin_cityCompanion_" + other.getName(), other)
                model.clock.setStringProperty("plugin_cityRoster", json.dumps([other.getName(), "eldoth"]))
            return result

        with patch.object(model, "createObject", side_effect=addRosterEntry):
            self.assertTrue(dialog.historyEldothJoined())
        self.assertEqual(
            [other.getName(), "eldoth"], decodeCityData(model.clock.getStringProperty("plugin_cityRoster"))
        )
        self.assertEqual(
            {"tenya": "helped", "eldoth": "joined"},
            decodeCityData(model.game_map.getStringProperty("plugin_cityHistory")),
        )
        self.assertFalse(dialog.historyEldothJoined())
        self.assertEqual(
            [other.getName(), "eldoth"], decodeCityData(model.clock.getStringProperty("plugin_cityRoster"))
        )

    def testEldothHistoryRejectsNestedRecruitmentBeforeControllerWorkInModel(self):
        for separate_dialog in (False, True):
            for freeze in (False, True):
                for throw_after in (False, True):
                    with self.subTest(separate_dialog=separate_dialog, freeze=freeze, throw_after=throw_after):
                        model, dialog = self.eldothHistoryModel()
                        nested = (
                            model.dialog(model.game_map.getObjectByName("cityStart")) if separate_dialog else dialog
                        )
                        create_object = model.createObject
                        original_history = model.game_map.getStringProperty("plugin_cityHistory")
                        failure = RuntimeError("outer controller sentinel after nested recruitment")
                        nested_results, controller_calls = [], []

                        def reenter(name):
                            result = create_object(name)
                            if name == "CTargetController":
                                controller_calls.append(result)
                                if len(controller_calls) == 1:
                                    nested_results.append(nested.historyEldothJoined())
                                    if freeze:
                                        self.assertTrue(dialog.finishHistoryChoices())
                                    if throw_after:
                                        raise failure
                            return result

                        with patch.object(model, "createObject", side_effect=reenter):
                            if throw_after:
                                with self.assertRaises(RuntimeError) as caught:
                                    dialog.historyEldothJoined()
                                self.assertIs(failure, caught.exception)
                            else:
                                self.assertEqual(not freeze, dialog.historyEldothJoined())
                        roster = decodeCityData(model.clock.getStringProperty("plugin_cityRoster") or "[]")
                        for name in roster:
                            self.assertIs(
                                model.clock.getObjectProperty("plugin_cityCompanion_" + name),
                                model.game_map.getObjectByName(name),
                            )
                        self.assertEqual([False], nested_results)
                        self.assertEqual(1, len(controller_calls))
                        if freeze:
                            self.assertTrue(model.game_map.getBoolProperty("plugin_cityHistoryFrozen"))
                            self.assertEqual(
                                "unspecified",
                                decodeCityData(model.game_map.getStringProperty("plugin_cityHistory"))["eldoth"],
                            )
                            self.assertEqual([], roster)
                            self.assertIsNone(model.game_map.getObjectByName("eldoth"))
                            self.assertFalse(model.game_map.getBoolProperty("plugin_cityFlag_eldothJoined"))
                            self.assertFalse(dialog.historyEldothJoined())
                        elif throw_after:
                            self.assertEqual(original_history, model.game_map.getStringProperty("plugin_cityHistory"))
                            self.assertEqual([], roster)
                            self.assertFalse(model.game_map.getBoolProperty("plugin_cityFlag_eldothJoined"))
                            self.assertIsNone(model.game_map.getObjectByName("eldoth"))
                            self.assertEldothHistoryRetry(model, dialog)
                        else:
                            self.assertEqual(["eldoth"], roster)
                            self.assertTrue(model.game_map.getBoolProperty("plugin_cityFlag_eldothJoined"))
                            self.assertIsNotNone(model.game_map.getObjectByName("eldoth"))
                            self.assertEqual(
                                "joined",
                                decodeCityData(model.game_map.getStringProperty("plugin_cityHistory"))["eldoth"],
                            )
                            self.assertFalse(dialog.historyEldothJoined())

    def testEldothHistoryGuardAllowsAnotherClockInSameLoadedModelClasses(self):
        model, dialog = self.eldothHistoryModel()
        other, _other_dialog = self.eldothHistoryModel()
        previous_clock = other.clock
        other.types = model.types
        other.clock = other.createObject("BaldursGateClock")
        other.clock.properties.update(previous_clock.properties)
        other.clock.setStringProperty("name", "cityClock")
        other.game_map.removeObject(previous_clock)
        other.game_map.addObject(other.clock)
        other_dialog = other.dialog(other.game_map.getObjectByName("cityStart"))
        create_object = model.createObject
        other_results = []

        def recruitOtherClock(name):
            result = create_object(name)
            if name == "CTargetController":
                other_results.append(other_dialog.historyEldothJoined())
            return result

        with patch.object(model, "createObject", side_effect=recruitOtherClock):
            self.assertTrue(dialog.historyEldothJoined())
        self.assertEqual([True], other_results)
        for current in (model, other):
            self.assertEqual(["eldoth"], decodeCityData(current.clock.getStringProperty("plugin_cityRoster")))
            self.assertIs(
                current.game_map.getObjectByName("eldoth"),
                current.clock.getObjectProperty("plugin_cityCompanion_eldoth"),
            )
            self.assertTrue(current.game_map.getBoolProperty("plugin_cityFlag_eldothJoined"))

    def testEldothHistoryGuardReleasesAfterFinalSetterFailureInModel(self):
        model, dialog = self.eldothHistoryModel()
        failure = RuntimeError("final history setter sentinel")
        set_string = model.game_map.setStringProperty

        def failHistory(key, value):
            if key == "plugin_cityHistory":
                raise failure
            return set_string(key, value)

        with patch.object(model.game_map, "setStringProperty", side_effect=failHistory):
            with self.assertRaises(RuntimeError) as caught:
                dialog.historyEldothJoined()
        self.assertIs(failure, caught.exception)
        # Final-setter atomicity is outside the claim; this asserts the transient guard releases.
        self.assertEqual(["eldoth"], decodeCityData(model.clock.getStringProperty("plugin_cityRoster")))
        self.assertTrue(dialog.historyEldothJoined())
        self.assertEqual(["eldoth"], decodeCityData(model.clock.getStringProperty("plugin_cityRoster")))
        self.assertFalse(dialog.historyEldothJoined())

    def testEldothHistoryCompletedGuardDoesNotRetainClockOwnerInModel(self):
        model, dialog = self.eldothHistoryModel()
        self.assertTrue(dialog.historyEldothJoined())
        owner_ref = weakref.ref(model.clock)
        model.game_map.objects.pop("cityClock")
        model.clock = None
        gc.collect()
        self.assertIsNone(owner_ref())

    def testSourceDonationThresholdAndReputationCeiling(self):
        model = CityModel()
        priest = model.actor("Priest", sourceStore="TEMPLE")
        model.clock.setStringProperty(
            "storeDefinitions", json.dumps({"TEMPLE": {"flags": 16, "cures": [{"spell": "SPPR103", "price": 100}]}})
        )
        dialog = model.dialog(priest)
        model.player.addGold(199)
        self.assertFalse(dialog.donate())
        self.assertEqual(299, model.player.getGold())
        model.player.addGold(1)
        self.assertTrue(dialog.donate())
        self.assertEqual(0, model.player.getGold())
        self.assertEqual(11, model.game_map.getNumericProperty("plugin_cityReputation"))
        model.player.addGold(10000)
        model.game_map.setNumericProperty("plugin_cityReputation", 18)
        self.assertFalse(dialog.donate())
        self.assertEqual(10000, model.player.getGold())

    def testSaleAndBuybackTransferSameInstanceAtAuditedStoreMarkups(self):
        model = CityModel()
        merchant = model.actor("Merchant", sourceStore="SHOP")
        model.clock.setStringProperty(
            "storeDefinitions",
            json.dumps({"SHOP": {"flags": 3, "purchased_types": [10], "buy_markup": 50, "sell_markup": 100}}),
        )
        item = model.item("RING16", plugin_cityTradeable=True, plugin_cityValue=100, plugin_cityItemType=10)
        model.choice = item.getName()
        dialog = model.dialog(merchant)
        self.assertTrue(dialog.sell())
        self.assertNotIn(item, model.player.items)
        self.assertIn(item, merchant.items)
        self.assertEqual(150, model.player.getGold())
        self.assertTrue(dialog.buyBack())
        self.assertIn(item, model.player.items)
        self.assertNotIn(item, merchant.items)
        self.assertEqual(50, model.player.getGold())

    def templeBoss(self, model, **overrides):
        identity = "cityAr0125ScriptActorSarevo"
        config = json.loads((SCRIPT.parent / "config.json").read_bytes())
        properties = dict(config[identity]["properties"])
        properties.update(overrides)
        actor = CityCreature(model, identity, **properties)
        model.game_map.addObject(actor)
        return actor

    def testFinaleJournalTracksTheLiveAreaAndBacktrackingUntilVictory(self):
        model = CityModel()
        model.player.addQuest("citySarevokFinaleQuest")
        entry = model.player.getQuests()[0]
        for area, objective, hint in (
            ("AR0800", "Thieves' Maze", "Thieves' Guild"),
            ("AR0153", "maze", "east"),
            ("AR0146", "Undercity", "north"),
            ("AR0123", "Temple of Bhaal", "northwest"),
            ("AR0125", "Defeat Sarevok", "north"),
            ("AR0123", "Temple of Bhaal", "northwest"),
            ("AR0146", "Undercity", "north"),
            ("", "Thieves' Maze", "Thieves' Guild"),
        ):
            with self.subTest(area=area):
                model.game_map.setStringProperty("activeSimulationRegion", area)
                self.assertIn(objective, entry.getObjective())
                self.assertIn(hint, entry.getHint())
                if area in {"AR0123", "AR0125"}:
                    self.assertNotIn("maze", (entry.getHint() + entry.getObjective()).lower())
                self.assertIn("battle", entry.getReward())
                self.assertEqual(area, model.game_map.getStringProperty("activeSimulationRegion"))
                self.assertFalse(model.game_map.getBoolProperty("plugin_cityFlag_cityCompleted"))
        model.game_map.setBoolProperty("plugin_cityFlag_cityCompleted", True)
        for area in ("AR0125", "AR0146", "AR0800"):
            model.game_map.setStringProperty("activeSimulationRegion", area)
            self.assertIn("defeated", entry.getObjective())
            self.assertEqual("The city is safe from Sarevok.", entry.getHint())

    def testPetrineJournalUsesRingOwnershipUntilTheRecordedOutcome(self):
        for code in ("RING16", "OHRING16"):
            with self.subTest(code=code):
                model = CityModel()
                petrine = model.actor("Petrine", "AR0200")
                dialog = model.dialog(petrine)
                self.assertTrue(dialog.acceptPetrineRing())
                entry = model.player.getQuests()[0]
                self.assertIn("upstairs", entry.getHint())
                self.assertIn("ring", entry.getObjective())
                ring = model.item(code)
                self.assertIn("Return", entry.getObjective())
                self.assertIn("North ward", entry.getHint())
                self.assertIn(ring, model.player.items)
                before = model.player.getNumericProperty("exp")
                self.assertTrue(dialog.questPetrineRingComplete())
                self.assertTrue(model.game_map.getBoolProperty("plugin_cityOutcome_petrineRing_complete"))
                self.assertFalse(model.game_map.getBoolProperty("plugin_cityOutcome_petrineRing_catKilled"))
                self.assertNotIn(ring, model.player.items)
                self.assertEqual([entry], model.player.getCompletedQuests())
                self.assertIn("returned", entry.getObjective())
                self.assertIn("500 XP", entry.getReward())
                self.assertNotIn("upstairs", entry.getHint())
                self.assertEqual(before + 500, model.player.getNumericProperty("exp"))
                self.assertFalse(dialog.questPetrineRingComplete())

    def testPetrineJournalReadsTheExistingSaveKeysWithoutOwningTheRing(self):
        for result, text, payment in (("complete", "returned", "500 XP"), ("catKilled", "died", "standing")):
            with self.subTest(result=result):
                model = CityModel()
                model.player.addQuest("cityPetrineRingQuest")
                entry = model.player.getQuests()[0]
                model.game_map.setStringProperty("plugin_cityQuest_petrineRing", "completed")
                model.game_map.setBoolProperty("plugin_cityOutcome_petrineRing_" + result, True)
                before = dict(model.game_map.properties)
                self.assertIn(text, entry.getObjective())
                self.assertIn(payment, entry.getReward())
                self.assertEqual(before, model.game_map.properties)

    def testPetrineJournalDoesNotInferAnOutcomeFromACatDeathOrAnOldCompletion(self):
        model = CityModel()
        self.assertTrue(model.dialog(model.actor("Petrine", "AR0200")).acceptPetrineRing())
        entry = model.player.getQuests()[0]
        model.kill(model.actor("Angel", "AR0004", sourceCreature="CATP"))
        self.assertIn("upstairs", entry.getHint())
        model.kill(model.actor("Angel the Cat", "AR0005", sourceCreature="CATP", sourceActor="AR0005#actor2"))
        self.assertIn("keep looking", entry.getHint())
        self.assertFalse(entry.isCompleted())
        model.game_map.setStringProperty("plugin_cityQuest_petrineRing", "completed")
        self.assertIn("not recorded", entry.getReward())
        self.assertNotIn("returned", entry.getObjective())
        self.assertNotIn("died", entry.getObjective())

    def testFinaleRequiresSarevokDeathAndDoesNotDuplicateActiveJournal(self):
        model = CityModel()
        model.game_map.setBoolProperty("plugin_cityFlag_palaceCleared", True)
        model.player.addQuest("citySarevokFinaleQuest")
        journal = model.player.getQuests()[0]
        self.assertIn("Undercity", journal.getObjective())
        self.assertIn("Guild", journal.getHint())
        actor = self.templeBoss(model, label="The armored challenger")
        model.kill(actor)
        self.assertTrue(model.game_map.getBoolProperty("plugin_cityFlag_cityCompleted"))
        self.assertEqual(1, len(model.player.getCompletedQuests()))
        self.assertEqual(0, model.player.getNumericProperty("exp"))
        self.assertEqual([], model.player.getQuests())
        self.assertIn("defeated", journal.getObjective())
        self.assertIn("safe", journal.getHint())
        self.assertIn("battle", journal.getReward())

    def testFinaleRejectsNamesakesAndMismatchedSourceRecords(self):
        for changed in (
            {"sourceActor": "cityAr0108ScriptActorSarevo2"},
            {"sourceCreature": "SAREVO2"},
            {"sourceArea": "AR0108"},
            {"sourceSpawnFact": "AR0108.BCS#spawn0"},
        ):
            with self.subTest(changed=changed):
                model = CityModel()
                model.game_map.setBoolProperty("plugin_cityFlag_palaceCleared", True)
                model.kill(self.templeBoss(model, **changed))
                self.assertFalse(model.game_map.getBoolProperty("plugin_cityFlag_cityCompleted"))
                self.assertEqual([], model.player.getCompletedQuests())

        model = CityModel()
        model.game_map.setBoolProperty("plugin_cityFlag_palaceCleared", True)
        model.player.addQuest("citySarevokFinaleQuest")
        model.game_map.setStringProperty("plugin_cityQuest_sarevokFinale", "active")
        decoy = model.actor(
            "Sarevok",
            "AR0125",
            sourceCreature="SAREVO",
            sourceActor="cityAr0125ScriptActorSarevo",
            sourceSpawnFact="AR0125.BCS#spawn0",
        )
        model.kill(decoy)
        self.assertFalse(model.game_map.getBoolProperty("plugin_cityFlag_cityCompleted"))
        self.assertEqual("active", model.game_map.getStringProperty("plugin_cityQuest_sarevokFinale"))
        start = model.actor("cityStart")
        dialog = model.dialog(start)
        self.assertFalse(dialog.canQuestSarevokFinaleComplete())
        self.assertFalse(dialog.questSarevokFinaleComplete())
        self.assertFalse(model.game_map.getBoolProperty("plugin_cityFlag_cityCompleted"))

    def testTempleVictoryIsAutomaticOnceAndLeavesUnfinishedQuestsActive(self):
        model = CityModel()
        model.game_map.setBoolProperty("plugin_cityFlag_palaceCleared", True)
        model.player.addQuest("cityFentenShellsQuest")
        model.game_map.setStringProperty("plugin_cityQuest_fentenShells", "active")
        actor = self.templeBoss(model)
        trigger = model.createObject("BaldursGateDeathTrigger")
        trigger.trigger(actor, None)
        self.assertFalse(model.game_map.getBoolProperty("plugin_cityFlag_cityCompleted"))
        model.kill(actor)
        trigger.trigger(actor, None)
        self.assertTrue(model.game_map.getBoolProperty("plugin_cityFlag_cityCompleted"))
        self.assertEqual("completed", model.game_map.getStringProperty("plugin_cityQuest_sarevokFinale"))
        self.assertEqual(["citySarevokFinaleQuest"], [entry.getTypeId() for entry in model.player.getCompletedQuests()])
        self.assertEqual(["cityFentenShellsQuest"], [entry.getTypeId() for entry in model.player.getQuests()])
        self.assertEqual("active", model.game_map.getStringProperty("plugin_cityQuest_fentenShells"))

    def testTempleVictoryRequiresPalaceClearance(self):
        model = CityModel()
        model.kill(self.templeBoss(model))
        self.assertFalse(model.game_map.getBoolProperty("plugin_cityFlag_cityCompleted"))
        self.assertEqual([], model.player.getCompletedQuests())

    def testPalaceInternalReturnsRemainUsableWithoutCourtyardAccessOrInvitation(self):
        config = json.loads((ROOT / "res/maps/baldursGate/config.json").read_bytes())
        model = CityModel()
        model.resources.update(config)
        stairs = ("cityAr0109Portal2", "cityAr0109Portal4", "cityAr0111Portal1")
        for phase in (5, 7):
            model.game_map.setNumericProperty("plugin_cityPhase", phase)
            for name in stairs:
                with self.subTest(phase=phase, portal=name):
                    portal = model.createObject(name)
                    self.assertTrue(portal.usable())
                    portal.setBoolProperty("locked", True)
                    self.assertFalse(portal.usable())

    def testEastWardLandmarkRestoresOnlyReviewedTileArtAndPreservesTheEntrance(self):
        manifest_path = ROOT / "res/maps/baldursGate/data/landmarkArtwork.json"
        (landmark,) = json.loads(manifest_path.read_bytes())
        model = CityModel()
        portal = model.createObject("BaldursGatePortal")
        portal.setStringProperty("name", landmark["portal"])
        portal.setStringProperty("sourceRegion", "AR0800#region6")
        portal.setStringProperty("destinationArea", "AR0703")
        model.game_map.addObject(portal)
        portal.moveTo(169, 94, 0)
        model.clock.setStringProperty("areaAtlas", json.dumps({"AR0800": {"bounds": [154, 64, 0, 69, 52]}}))
        provider = Mock()
        provider.load.return_value = manifest_path.read_text(encoding="utf-8")
        model.getResourcesProvider = lambda: provider
        tiles = {}

        def tileAt(x, y, z):
            point = (x, y, z)
            if point not in tiles:
                tile = model.createObject("CTile")
                tile.setStringProperty("animation", "ordinary")
                tile.setBoolProperty("canStep", point == (169, 94, 0))
                tile.setNumericProperty("movementCost", 7)
                tiles[point] = tile
            return tiles[point]

        model.game_map.getTile = tileAt
        expected = {
            (161 + x, 87 + y, 0): landmark["folder"] + f"/r{y}c{x}"
            for y, row in enumerate(landmark["rows"])
            for x, bit in enumerate(row)
            if bit == "1"
        }
        model.clock.installEastWardLandmark()
        self.assertEqual(expected, {point: tile.getStringProperty("animation") for point, tile in tiles.items()})
        self.assertEqual(74, len(tiles))
        self.assertTrue(all(tile.getNumericProperty("movementCost") == 7 for tile in tiles.values()))
        self.assertEqual({(169, 94, 0)}, {point for point, tile in tiles.items() if tile.getBoolProperty("canStep")})
        self.assertEqual("AR0703", portal.getStringProperty("destinationArea"))
        self.assertEqual(169, portal.getCoords().x)
        model.clock.installEastWardLandmark()
        provider.load.assert_called_once_with("maps/baldursGate/data/landmarkArtwork.json")

    def testPalacePortalRequiresSwitchesThenLockAndLaterInvitation(self):
        model = CityModel(agility=12)
        portal = model.createObject("BaldursGatePortal")
        portal.setStringProperty("name", "palace")
        portal.setStringProperty("sourceRegion", "AR0200#region13")
        portal.setStringProperty("destinationArea", "AR0108")
        portal.setNumericProperty("targetX", 10)
        portal.setBoolProperty("locked", True)
        model.game_map.addObject(portal)
        self.assertFalse(portal.usable())
        for index in (1, 2):
            switch = model.createObject("BaldursGateContainer")
            switch.setStringProperty("name", "switch" + str(index))
            switch.setNumericProperty("palaceSwitch", index)
            model.game_map.addObject(switch)
            self.assertTrue(model.dialog(switch).pressPalaceSwitch(index))
        self.assertFalse(portal.usable())
        self.assertTrue(model.dialog(portal).unlock())
        self.assertTrue(portal.usable())
        model.game_map.setNumericProperty("plugin_cityPhase", 7)
        self.assertFalse(portal.usable())
        model.item("MISC78")
        self.assertTrue(portal.usable())

    def testStatueNeedsActualScrollThenVailAwardsHisClueOnlyOnce(self):
        model = CityModel()
        vail = model.actor("Statue", "AR0719", sourceCreature="VAIL")
        model.clock.initializeActor(vail)
        dialog = model.dialog(vail)
        self.assertFalse(dialog.acceptVailClue())
        dialog.talk()
        self.assertEqual("", model.game_map.getStringProperty("plugin_cityTalked"))
        self.assertFalse(dialog.restoreStatue())
        scroll = model.item("SCRLPET")
        self.assertTrue(dialog.restoreStatue())
        self.assertNotIn(scroll, model.player.items)
        self.assertFalse(dialog.restoreStatue())
        self.assertTrue(dialog.acceptVailClue())
        self.assertTrue(dialog.questVailClueHear())
        self.assertEqual(500, model.player.getNumericProperty("exp"))
        self.assertEqual(["SCRLVAIL"], [item.getStringProperty("plugin_citySourceItem") for item in model.player.items])
        self.assertFalse(dialog.questVailClueHear())

    def testAbelaRemainsAUsableSpeakerAfterRagefastDiesAndDepartsOnce(self):
        model = CityModel()
        ragefast = model.actor("Ragefast", "AR0126", sourceCreature="RAGEFA")
        abela = model.actor("Abela the Nymph", "AR0126", sourceCreature="ABELA")
        model.clock.initializeActor(abela)
        model.kill(ragefast)
        dialog = model.dialog(abela)
        self.assertTrue(dialog.acceptRagefastNymph())
        self.assertTrue(dialog.questRagefastNymphComplete())
        self.assertEqual(2000, model.player.getNumericProperty("exp"))
        self.assertEqual(["MISC51"], [item.getStringProperty("plugin_citySourceItem") for item in model.player.items])
        self.assertIsNone(model.game_map.getObjectByName(abela.getName()))
        model.clock.applySchedules()
        self.assertIsNone(model.game_map.getObjectByName(abela.getName()))
        self.assertFalse(model.game_map.getBoolProperty("plugin_cityDeath_" + abela.getName()))

    def testJalanthaAudienceCostsOnceAndSpawnsOneActualPriestess(self):
        model = CityModel()
        attendant = model.actor("Priestess of Umberlee", "AR0609", sourceCreature="PUMBERL")
        model.resources["jalantha"] = {
            "class": "CCreature",
            "properties": {"label": "Jalantha Mistmyr", "sourceCreature": "JALANT", "sourceArea": "AR0609"},
        }
        model.clock.setStringProperty(
            "actorDefinitions",
            json.dumps(
                [
                    {
                        "id": "jalantha",
                        "sourceCreature": "JALANT",
                        "x": 0,
                        "y": 0,
                        "z": 0,
                        "phase": 5,
                        "phaseMax": 7,
                        "requiresFlag": "jalanthaSummoned",
                    }
                ]
            ),
        )
        dialog = model.dialog(attendant)
        model.player.addGold(-51)
        self.assertFalse(dialog.requestJalanthaAudience())
        model.gui.notify.assert_called_once_with("The priestess asks for 50 gold before granting an audience.")
        self.assertEqual(49, model.player.getGold())
        self.assertFalse(model.game_map.getBoolProperty("plugin_cityFlag_jalanthaSummoned"))
        self.assertIsNone(model.game_map.getObjectByName("jalantha"))
        model.player.addGold(1)
        self.assertTrue(dialog.requestJalanthaAudience())
        self.assertTrue(model.game_map.getBoolProperty("plugin_cityFlag_jalanthaSummoned"))
        actual = model.game_map.getObjectByName("jalantha")
        self.assertEqual("JALANT", actual.getStringProperty("sourceCreature"))
        self.assertEqual(0, model.player.getGold())
        self.assertTrue(dialog.requestJalanthaAudience())
        self.assertIs(actual, model.game_map.getObjectByName("jalantha"))
        self.assertEqual(0, model.player.getGold())
        model.gui.notify.assert_called_once()

    def testLateGateCompanionSpawnHonorsPhaseRange(self):
        model = CityModel()
        model.game_map.setNumericProperty("plugin_cityPhase", 7)
        model.resources["quayle"] = {
            "class": "CCreature",
            "properties": {"label": "Quayle", "sourceCreature": "QUAYLE", "sourceArea": "AR0800"},
        }
        model.clock.setStringProperty(
            "actorDefinitions",
            json.dumps(
                [
                    {
                        "id": "quayle",
                        "sourceCreature": "QUAYLE",
                        "x": 0,
                        "y": 0,
                        "z": 0,
                        "phase": 5,
                        "phaseMax": 7,
                        "requiresFlag": "quayleAtGate",
                    }
                ]
            ),
        )
        model.game_map.setBoolProperty("plugin_cityFlag_quayleAtGate", True)
        model.clock.spawnActors()
        self.assertIsNotNone(model.game_map.getObjectByName("quayle"))

    def testNarlenGuildTalkCannotFalselyCompleteTheOutdoorLookout(self):
        model = CityModel(agility=12)
        narlen = model.actor("Narlen Darkwalk", "AR0153", sourceCreature="NARLEN")
        dialog = model.dialog(narlen)
        self.assertTrue(dialog.acceptNarlenLookout())
        model.game_map.setNumericProperty("plugin_cityTicks", 700)
        self.assertFalse(dialog.warnNarlen())
        self.assertFalse(dialog.canQuestNarlenLookoutComplete())
        self.assertFalse(model.game_map.getBoolProperty("plugin_cityFlag_narlenWarning"))

    def testNightLookoutOfficerDeathReturnsCanonicalNarlenBeforeGuildRewardAndDeparture(self):
        from unittest.mock import patch
        from tests import gameplay_routes_baldurs_gate as routes
        from tests.gameplay_branch_driver import GameplayBranchDriver

        for creature, area in (("WATCHM", "AR0300"), ("WATCHM", "AR0100"), ("FLAM6", "AR0300")):
            with self.subTest(creature=creature, area=area):
                model = CityModel(agility=12)
                narlen = model.canonical("NARLEN")
                ring = model.item("RING16", narlen)
                self.assertTrue(model.dialog(narlen).acceptNarlenLookout())
                model.clock.advanceTicks(700)
                officer_name = model.installLookoutOfficer()
                self.assertTrue(model.dialog(narlen).beginNarlenLookout())
                model.clock.advanceTicks(133)
                self.assertEqual(833, model.game_map.getNumericProperty("plugin_cityTicks"))
                self.assertEqual("AR0300", narlen.getStringProperty("sourceArea"))
                self.assertFalse(model.game_map.getBoolProperty("plugin_cityFlag_narlenWarning"))
                if (creature, area) == ("WATCHM", "AR0300"):
                    victim = model.game_map.getObjectByName(officer_name)
                else:
                    victim = model.actor("Unrelated guard", area, sourceCreature=creature)
                model.kill(victim)
                self.assertFalse(victim.isAlive())
                self.assertIsNone(model.game_map.getObjectByName(victim.getName()))
                if (creature, area) != ("WATCHM", "AR0300"):
                    for _ in range(17):
                        model.clock.advanceTicks(1)
                    self.assertIs(narlen, model.game_map.getObjectByName(narlen.getName()))
                    self.assertEqual("AR0300", narlen.getStringProperty("sourceArea"))
                    self.assertIn(ring, narlen.items)
                    self.assertEqual("active", model.game_map.getStringProperty("plugin_cityQuest_narlenLookout"))
                    continue
                model.player.addQuest("cityQuinnDaggerQuest")
                model.game_map.setStringProperty("plugin_cityQuest_quinnDagger", "active")
                owned_before = tuple(narlen.items)
                gold, xp = model.player.getGold(), model.player.getNumericProperty("exp")
                events, actions = [], []
                location = {"area": "AR0300", "waits": 0}
                driver = SimpleNamespace(
                    test=self,
                    player=model.player,
                    game_map=model.game_map,
                    object=lambda name, required=False: model.game_map.getObjectByName(name),
                    call=lambda owner, method, *args: getattr(owner, method)(*args),
                    number=model.game_map.getNumericProperty,
                    string=model.game_map.getStringProperty,
                    gold=model.player.getGold,
                    coords=lambda: tuple(vars(model.player.getCoords()).values()),
                    snapshot=lambda: dict(location),
                    questNames=lambda completed=False: [
                        quest.getName()
                        for quest in (model.player.getCompletedQuests() if completed else model.player.getQuests())
                    ],
                )

                def tick():
                    self.assertEqual(owned_before, tuple(narlen.items))
                    model.clock.advanceTicks(1)

                def waitTurns(limit, predicate):
                    self.assertEqual(25, limit)
                    before = model.game_map.getNumericProperty("plugin_cityTicks")
                    GameplayBranchDriver.waitTurns(driver, limit, predicate)
                    location["waits"] += model.game_map.getNumericProperty("plugin_cityTicks") - before

                def travel(actual, destination):
                    self.assertIs(driver, actual)
                    self.assertEqual("AR0153", destination)
                    location["area"] = destination
                    events.append(("travel", destination))
                    for _ in range(3):
                        tick()

                def hold(point):
                    self.assertEqual(driver.coords(), point)
                    events.append(("hold", location["area"]))

                def contact(name):
                    self.assertEqual(narlen.getName(), name)
                    self.assertEqual("AR0153", location["area"])
                    self.assertIs(narlen, model.game_map.getObjectByName(name))
                    self.assertTrue(narlen.isAlive())
                    self.assertEqual("AR0153", narlen.getStringProperty("sourceArea"))
                    events.append(("contact", name))

                def choose(dialog_id, action):
                    self.assertEqual(
                        (narlen.getName() + "Dialog", "questNarlenLookoutOfficerKilled"), (dialog_id, action)
                    )
                    self.assertEqual("AR0153", location["area"])
                    actions.append((dialog_id, action))
                    self.assertTrue(getattr(model.dialog(narlen), action)())

                driver.tick, driver.waitTurns, driver.navigateCoords, driver.choose = tick, waitTurns, hold, choose
                planner = routes.QuestRoute(driver)
                planner.contact = contact
                with patch.object(routes, "travel", side_effect=travel):
                    name, outcome = planner.settle("narlenLookout", "officerKilled")
                    self.assertEqual((narlen.getName(), "officerKilled"), (name, outcome["id"]))
                    self.assertEqual(14, location["waits"])
                    self.assertEqual(850, model.game_map.getNumericProperty("plugin_cityTicks"))
                    self.assertEqual(300, model.player.getGold() - gold)
                    self.assertEqual(xp, model.player.getNumericProperty("exp"))
                    self.assertEqual(owned_before, tuple(narlen.items))
                    self.assertTrue(narlen.isAlive(), "Authored departure must not kill Narlen")
                    self.assertIsNone(model.game_map.getObjectByName(name))
                    self.assertTrue(narlen.getBoolProperty("plugin_cityDeparted"))
                    self.assertFalse(model.game_map.getBoolProperty("plugin_cityDeath_" + name))
                    self.assertFalse(model.game_map.getBoolProperty("plugin_cityFlag_narlenWarning"))
                    self.assertEqual("completed", routes.state(driver, "narlenLookout"))
                    self.assertEqual("notStarted", routes.state(driver, "narlenRogueStone"))
                    before = routes.resources(driver), tuple(events), tuple(actions), tuple(narlen.items)
                    self.assertIsNone(planner.settle("narlenLookout", "officerKilled"))
                    self.assertEqual(
                        before, (routes.resources(driver), tuple(events), tuple(actions), tuple(narlen.items))
                    )
                self.assertEqual([("travel", "AR0153"), ("hold", "AR0153")], events[:2])
                self.assertEqual(1, len(actions))
                self.assertEqual("active", routes.state(driver, "quinnDagger"))
                self.assertIn("cityQuinnDaggerQuest", driver.questNames())
                self.assertFalse(planner.pending)
                self.assertFalse(planner.pending_outcomes)

    def testCanonicalNarlenMovesByNightAndReturnsWithSameBelongings(self):
        model = CityModel(agility=12)
        narlen = model.canonical("NARLEN")
        ring = model.item("RING16", narlen)
        dialog = model.dialog(narlen)
        self.assertTrue(dialog.acceptNarlenLookout())
        self.assertIsNone(model.game_map.getObjectByName(narlen.getName()))
        self.assertFalse(model.game_map.getBoolProperty("plugin_cityDeath_" + narlen.getName()))
        model.clock.advanceTicks(700)
        self.assertIs(narlen, model.game_map.getObjectByName(narlen.getName()))
        self.assertEqual("AR0300", narlen.getStringProperty("sourceArea"))
        self.assertIn(ring, narlen.items)
        officer_name = model.installLookoutOfficer()
        self.assertTrue(model.dialog(narlen).beginNarlenLookout())
        model.clock.advanceTicks(19)
        self.assertIsNone(model.game_map.getObjectByName(officer_name))
        self.assertFalse(model.dialog(narlen).warnNarlen())
        model.clock.advanceTicks(1)
        self.assertIsNotNone(model.game_map.getObjectByName(officer_name))
        self.assertTrue(model.dialog(narlen).warnNarlen())
        self.assertEqual("AR0153", narlen.getStringProperty("sourceArea"))
        self.assertIs(narlen, model.clock.getObjectProperty("plugin_cityRelocationActor_narlen"))
        dialog = model.dialog(narlen)
        self.assertTrue(dialog.questNarlenLookoutComplete())
        self.assertTrue(dialog.acceptNarlenRogueStone())
        self.assertEqual("AR1300", narlen.getStringProperty("sourceArea"))
        stone = model.item("MISC45")
        model.clock.applySchedules()
        self.assertEqual("AR0153", narlen.getStringProperty("sourceArea"))
        self.assertTrue(model.dialog(narlen).questNarlenRogueStoneComplete())
        self.assertIn(stone, narlen.items)
        for _ in range(3):
            model.clock.applySchedules()
        self.assertIn(ring, narlen.items)
        pearls = [item for item in model.player.items if item.getStringProperty("plugin_citySourceItem") == "MISC36"]
        self.assertEqual(1, len(pearls))
        self.assertEqual(3, pearls[0].getNumericProperty("plugin_cityQuantity"))
        self.assertEqual(200, model.player.getGold())

    def testRelocationRestoreUsesSerializedReferenceWithoutResettingInventory(self):
        model = CityModel(agility=12)
        narlen = model.canonical("NARLEN")
        item = model.item("RING16", narlen)
        narlen.addGold(77)
        model.dialog(narlen).acceptNarlenLookout()
        before = model.clock
        replacement = model.createObject("BaldursGateClock")
        replacement.setStringProperty("name", "cityClock")
        replacement.properties = dict(before.properties)  # Saved object properties retain canonical actor references.
        for key in ("plugin_cityRelocationState", "plugin_cityParkedActors", "relocationDefinitions"):
            replacement.setStringProperty(key, json.dumps(decodeCityData(before.getStringProperty(key))))
        model.game_map.removeObject(before)
        model.game_map.addObject(replacement)
        model.clock = replacement
        replacement.advanceTicks(700)
        self.assertIs(narlen, model.game_map.getObjectByName(narlen.getName()))
        self.assertIn(item, narlen.items)
        self.assertEqual(177, narlen.getGold())
        narlen.moveTo(20, 30, 0)
        replacement.applySchedules()
        self.assertEqual((20, 30), (narlen.getCoords().x, narlen.getCoords().y))
        model.kill(narlen)
        replacement.applySchedules()
        replacement.advanceTicks(1200)
        self.assertIsNone(model.game_map.getObjectByName(narlen.getName()))
        self.assertTrue(decodeCityData(replacement.getStringProperty("plugin_cityRelocationState"))["narlen"]["dead"])

    def testRelocationSuppressesNewSceneCopiesAndParksOldCopiesWithoutDeathCredit(self):
        model = CityModel()
        model.game_map.setNumericProperty("plugin_cityPhase", 7)
        model.installRelocations()
        names = ("cityAr0800ScriptActorTamoko", "formerTamokoUndercity")
        for name in names:
            model.resources[name] = {
                "class": "CCreature",
                "properties": {"label": "Tamoko", "sourceCreature": "TAMOKO", "sourceArea": "AR0800"},
            }
        model.clock.setStringProperty(
            "actorDefinitions",
            json.dumps(
                [{"id": name, "sourceCreature": "TAMOKO", "phase": 7, "x": 1, "y": 1, "z": 0} for name in names]
            ),
        )
        model.clock.spawnActors()
        self.assertIsNone(model.game_map.getObjectByName(names[1]))
        canonical = model.game_map.getObjectByName(names[0])
        old = model.createObject(names[1])
        model.clock.initializeActor(old)
        duplicate_item = model.item("RING16", old)
        model.game_map.addObject(old)
        model.clock.applySchedules()
        self.assertIs(canonical, model.game_map.getObjectByName(names[0]))
        self.assertIsNone(model.game_map.getObjectByName(names[1]))
        self.assertIn(duplicate_item, old.items)
        self.assertNotIn(duplicate_item, canonical.items)
        self.assertEqual([], model.player.items)
        self.assertEqual(0, model.player.getNumericProperty("exp"))
        self.assertFalse(model.game_map.getBoolProperty("plugin_cityDeath_" + old.getName()))

    def testCanonicalRelocationDoesNotPullARecruitedFollowerBackToAScene(self):
        model = CityModel(intelligence=12)
        actor = model.canonical("NARLEN")
        actor.setBoolProperty("plugin_cityRecruitable", True)
        self.assertTrue(model.dialog(actor).recruit())
        actor.moveTo(40, 45, 2)
        model.game_map.setStringProperty("plugin_cityQuest_narlenLookout", "active")
        model.clock.applySchedules()
        self.assertIs(actor, model.game_map.getObjectByName(actor.getName()))
        self.assertEqual((40, 45, 2), tuple(vars(actor.getCoords()).values()))
        self.assertTrue(actor.getBoolProperty("alwaysSimulate"))
        self.assertEqual("player", actor.properties["controller"].getStringProperty("target"))

    def testTamokoConversationsPreserveOneActorAndAllowEitherEltanOrder(self):
        from types import SimpleNamespace

        from tests import test_baldurs_gate_tamoko_early_meetings as early
        from tests import test_baldurs_gate_tamoko_final_meeting as final

        for rescued in (False, True):
            with self.subTest(rescued=rescued):
                fixture = early.EarlyFixture("first", rescued=int(rescued))
                tamoko = fixture.actor
                item = early.SourceObject(fixture.game, "tamokoCarriedRing", sourceItem="RING16")
                tamoko.items.append(item)
                self.assertTrue(fixture.settle(("hearInformation", "defendGorion", "askRelative"))[0])
                self.assertIs(tamoko, fixture.game_map.getObjectByName(tamoko.getName()))
                self.assertEqual("AR1100", tamoko.getStringProperty("sourceArea"))
                fixture.meeting = "second"
                fixture.game_map.setStringProperty("activeSimulationRegion", "AR1100")
                fixture.game_map.setBoolProperty("plugin_cityFlag_eltanSafe", rescued)
                self.assertTrue(
                    fixture.settle(("promise", "askHow", "askDivinity", "askLove", "trySpare", "thankForLead"))[0]
                )
                self.assertEqual(
                    "rescued" if rescued else "notRescued",
                    fixture.game_map.getStringProperty("plugin_cityTamokoEltanDiscussion"),
                )
                self.assertEqual("active", fixture.game_map.getStringProperty("plugin_cityQuest_cythandriaDiary"))
                self.assertIsNone(fixture.game_map.getObjectByName(tamoko.getName()))
                fixture.game_map.setBoolProperty("plugin_cityFlag_palaceCleared", True)
                fixture.registry.applySchedules()
                self.assertIs(tamoko, fixture.game_map.getObjectByName(tamoko.getName()))
                self.assertEqual("AR0123", tamoko.getStringProperty("sourceArea"))
                self.assertIn(item, tamoko.items)

                # Keep the same model world and canonical actor while loading the actual final callbacks.
                exec(final.callbackCode(early.SCRIPT.read_text(encoding="utf-8"), str(early.SCRIPT)), fixture.namespace)
                final_methods = (
                    "tamokoFinalBinding",
                    "tamokoFinalScore",
                    "tamokoFinalOutcome",
                    "tamokoFinalUiRequest",
                    "canDiscussTamokoFinalMeeting",
                    "commitTamokoFinalMeeting",
                    "discussTamokoFinalMeeting",
                )
                for method in final_methods:
                    setattr(type(fixture.dialog), method, fixture.namespace[method])
                fixture.namespace["write"](
                    fixture.registry,
                    "questDefinitions",
                    {"quests": [early.selectedQuest(), final.selectedQuest()], "excursions": []},
                )
                fixture.game_map.setStringProperty("activeSimulationRegion", "AR0123")
                fixture.game_map.setStringProperty("plugin_cityQuest_tamokoMercy", "active")
                fixture.player.quests.append(early.SourceObject(fixture.game, "cityTamokoMercyQuest"))
                fixture.player.getStats = lambda: SimpleNamespace(
                    getNumericProperty=lambda key: 12 if key == "intelligence" else 6
                )
                for actor in (fixture.player, fixture.source, fixture.registry):
                    actor.getMap = lambda fixture=fixture: fixture.game_map
                flow = fixture.dialog.discussTamokoFinalMeeting()
                replies, answer = iter(("refuseHarm", "philosophy")), None
                try:
                    while True:
                        try:
                            request = flow.send(answer)
                        except StopIteration as result:
                            self.assertTrue(result.value)
                            break
                        answer = next(replies) if request["operation"] == "choose" else None
                finally:
                    flow.close()
                self.assertIsNone(fixture.game_map.getObjectByName(tamoko.getName()))
                self.assertIs(tamoko, fixture.registry.getObjectProperty("plugin_cityRelocationActor_tamoko"))
                self.assertIn(item, tamoko.items)
                self.assertFalse(fixture.game_map.getBoolProperty("plugin_cityDeath_" + tamoko.getName()))

    def testStartingProfileAndHistoryFreezeAreNotOverwrittenByReentry(self):
        model = CityModel(strength=14, agility=16, intelligence=12)
        start = model.createObject("BaldursGateStart")
        start.setStringProperty("name", "cityStart")
        model.game_map.addObject(start)
        item = model.item("RING16", plugin_cityQuantity=2, plugin_cityCharges="[1,2,3]")
        start.onEnter(SimpleNamespace(getCause=lambda: model.player))
        profile = decodeCityData(model.game_map.getStringProperty("plugin_cityStartingProfile"))
        self.assertEqual((1100, 10000), (profile["gold"], profile["experience"]))
        self.assertEqual("Warrior", profile["classId"])
        self.assertEqual(16, profile["stats"]["agility"])
        self.assertEqual(item.getName(), profile["items"][0]["name"])
        dialog = model.dialog(start)
        self.assertTrue(dialog.historyAldethHelped())
        self.assertTrue(dialog.finishHistoryChoices())
        frozen = model.game_map.getStringProperty("plugin_cityStartingProfile")
        self.assertEqual(
            {"aldeth": "helped", "tenya": "unspecified", "eldoth": "unspecified"}, decodeCityData(frozen)["history"]
        )
        model.player.addGold(25)
        start.onEnter(SimpleNamespace(getCause=lambda: model.player))
        self.assertEqual(1125, model.player.getGold())
        self.assertEqual(10000, model.player.getNumericProperty("exp"))
        self.assertEqual(frozen, model.game_map.getStringProperty("plugin_cityStartingProfile"))
        self.assertFalse(dialog.historyTenyaHelped())

    def testPolygonRegionVisitsOnlyCountActualEntryAndKeepPendingEffectsUntouched(self):
        model = CityModel()
        region = model.createObject("BaldursGateRegion")
        region.setStringProperty("name", "region")
        region.setStringProperty("sourceRegion", "AR0100#region1")
        region.setBoolProperty("regionEnabled", True)
        region.setBoolProperty("trapped", True)
        model.game_map.addObject(region)
        model.clock.setStringProperty(
            "regionDefinitions", json.dumps({"regions": [{"object": "region", "cells": [[2, 2, 0], [3, 2, 0]]}]})
        )
        model.player.moveTo(2, 2, 0)
        model.clock.observeRegions()
        model.player.moveTo(3, 2, 0)
        model.clock.observeRegions()
        self.assertEqual(
            {"AR0100#region1": 1}, decodeCityData(model.game_map.getStringProperty("plugin_cityRegionVisits"))
        )
        self.assertTrue(region.getBoolProperty("trapped"))
        self.assertEqual(100, model.player.getHp())
        self.assertEqual(0, model.player.getNumericProperty("exp"))
        self.assertEqual(1, model.clock.getNumericProperty("plugin_cityRegionIndexBuilds"))
        model.player.moveTo(4, 2, 0)
        model.clock.observeRegions()
        model.player.moveTo(2, 2, 0)
        region.onEnter(SimpleNamespace(getCause=lambda: model.player))
        self.assertEqual(
            {"AR0100#region1": 2}, decodeCityData(model.game_map.getStringProperty("plugin_cityRegionVisits"))
        )

    def testPortalDestroyUnregistersOnlyItsOwnedNavigationEdge(self):
        model = CityModel()
        first, second = (model.createObject("BaldursGatePortal") for _ in range(2))
        for portal, name, x in ((first, "first", 10), (second, "second", 20)):
            portal.setStringProperty("name", name)
            portal.setStringProperty("destinationArea", "AR0101")
            portal.setNumericProperty("targetX", x)
            model.game_map.addObject(portal)
            portal.publishEdge()
        self.assertEqual(2, len(model.game_map.navigation_edges))
        first.onDestroy(None)
        self.assertEqual({"second"}, {row[2] for row in model.game_map.navigation_edges})

    def testCorpsePhaseParkingNeverCallsCreatureMethodsAndBlocksLateInteraction(self):
        model = CityModel()
        corpse = model.createObject("BaldursGateContainer")
        corpse.setStringProperty("name", "emissary")
        corpse.setBoolProperty("sourceCorpse", True)
        corpse.setNumericProperty("phaseMax", 5)
        corpse.isAlive = Mock(side_effect=AssertionError("Source corpse is a building, not a creature"))
        model.game_map.addObject(corpse)
        dialog = model.dialog(corpse)
        self.assertTrue(dialog.canInteract())
        model.game_map.setNumericProperty("plugin_cityPhase", 7)
        self.assertFalse(dialog.canInteract())
        model.clock.applySchedules()
        self.assertIsNone(model.game_map.getObjectByName("emissary"))
        self.assertFalse(model.game_map.getBoolProperty("plugin_cityDeath_emissary"))
        model.game_map.setNumericProperty("plugin_cityPhase", 5)
        model.clock.applySchedules()
        self.assertIs(corpse, model.game_map.getObjectByName("emissary"))
        corpse.isAlive.assert_not_called()

    def testNativePalaceKeyDoesNotOverwriteOrConsumeRawSourceKey(self):
        model = CityModel()
        door = model.createObject("BaldursGateContainer")
        door.setStringProperty("name", "palaceDoor")
        door.setBoolProperty("locked", True)
        door.setStringProperty("sourceKey", "")
        door.setStringProperty("lockKey", "MISC78")
        model.game_map.addObject(door)
        invitation = model.item("MISC78")
        self.assertTrue(model.dialog(door).useKey())
        self.assertFalse(door.getBoolProperty("locked"))
        self.assertEqual("", door.getStringProperty("sourceKey"))
        self.assertIn(invitation, model.player.items)

    def testFinaleCompletionIsAutomaticAndHasNoUnreachableDialogTurnIn(self):
        rows = questDialogRows(DOCUMENT, {"label": "cityStart"}, "cityStart")
        self.assertNotIn("questSarevokFinaleComplete", {row["action"] for row in rows})

    def testRelocationCompilerRejectsAmbiguousSourceArea(self):
        source = json.loads(json.dumps(RELOCATION_SOURCE))
        source["scriptedActors"][0]["areas"].append("AR9999")
        with self.assertRaisesRegex(ValueError, "one source area"):
            buildRelocations(source, usablePosition=lambda _area, point: (*point, 0))

    def testRelocationReusesCanonicalReferencesWithoutRepeatingFullMapCopySearch(self):
        model = CityModel()
        actor = model.canonical("NARLEN")
        original = model.game_map.getObjects
        model.game_map.getObjects = Mock(wraps=original)
        for _ in range(20):
            model.clock.relocateActors()
        model.game_map.getObjects.assert_not_called()
        self.assertIs(actor, model.clock.getObjectProperty("plugin_cityRelocationActor_narlen"))

    def testNarlenOfficerBranchRejectsUnrelatedGuardKillsAndUsesActualWatchman(self):
        model = CityModel(agility=12)
        narlen = model.canonical("NARLEN")
        self.assertTrue(model.dialog(narlen).acceptNarlenLookout())
        model.game_map.setNumericProperty("plugin_cityGuardKills", 10)
        model.clock.applySchedules()
        self.assertIsNone(model.game_map.getObjectByName(narlen.getName()))
        officer = model.actor("Watchman", "AR0300", sourceCreature="WATCHM", sourceSpawnFact="AR0300.BCS#spawn7")
        model.kill(officer)
        model.clock.applySchedules()
        dialog = model.dialog(narlen)
        self.assertTrue(dialog.canQuestNarlenLookoutOfficerKilled())
        self.assertTrue(dialog.questNarlenLookoutOfficerKilled())
        self.assertEqual(400, model.player.getGold())
        self.assertEqual(0, model.player.getNumericProperty("exp"))
        self.assertIsNone(model.game_map.getObjectByName(narlen.getName()))
        self.assertFalse(model.game_map.getBoolProperty("plugin_cityDeath_" + narlen.getName()))

    def testAuditedStorePriceUsesStackQuantityAndNeverWandChargeCount(self):
        source = RELOCATION_SOURCE
        prepared = prepareStores({"STOBLACK": source["stores"]["STOBLACK"]}, source["items"])
        dart = next(row for row in prepared["STOBLACK"]["stock"] if row["item"] == "DART02")
        self.assertEqual((5, 80), (dart["quantity"], dart["price"]))
        prepared = prepareStores(
            {
                "SHOP": {
                    "sell_markup": 200,
                    "stock": [{"item": "BOLT01", "charges": [20, 0, 0]}, {"item": "WAND09", "charges": [5, 4, 3]}],
                }
            },
            source["items"],
        )
        bolts, wand = prepared["SHOP"]["stock"]
        self.assertEqual((20, 1), (bolts["quantity"], bolts["price"]))
        self.assertEqual((1, 30000), (wand["quantity"], wand["price"]))
        self.assertEqual([5, 4, 3], wand["charges"])

    def pendingInventoryAction(self, action):
        model = CityModel(agility=18)
        actor = model.actor("Black Lily", sourceStore="STOBLACK")
        model.clock.setStringProperty(
            "storeDefinitions", json.dumps({"STOBLACK": RELOCATION_SOURCE["stores"]["STOBLACK"]})
        )
        if action == "takeCompanionItem":
            model.clock.setStringProperty("plugin_cityRoster", json.dumps([actor.getName()]))
            model.clock.setObjectProperty("plugin_cityCompanion_" + actor.getName(), actor)
        source, target = (model.player, actor) if action == "sell" else (actor, model.player)
        item = model.item(
            "DART02",
            source,
            plugin_citySoldToStore=action == "buyBack",
            plugin_cityTradeable=True,
            plugin_cityValue=8,
            plugin_cityItemType=24,
            plugin_cityStackSize=80,
            plugin_cityQuantity=5,
        )
        dialog = model.dialog(actor)
        flow = getattr(dialog, action + "Flow")()
        next(flow)
        return model, actor, source, target, item, flow

    def assertInventoryUnchanged(self, model, actor, source, target, item, *, sold):
        self.assertIn(item, source.items)
        self.assertNotIn(item, target.items)
        self.assertEqual(100, model.player.getGold())
        self.assertEqual(5, item.getNumericProperty("plugin_cityQuantity"))
        self.assertEqual(sold, item.getBoolProperty("plugin_citySoldToStore"))
        self.assertFalse(item.getBoolProperty("plugin_cityStolen"))
        self.assertFalse(model.game_map.getBoolProperty("plugin_cityTheft_" + actor.getName()))
        self.assertFalse(model.game_map.getBoolProperty("plugin_cityHistoryFrozen"))

    def testPendingInventoryActionsRejectStaleActorsSessionsAndPermissions(self):
        for action in ("sell", "buyBack", "pickPocket", "takeCompanionItem"):
            for mutation in ("left", "replaced", "walked", "rebound", "item", "permission"):
                with self.subTest(action=action, mutation=mutation):
                    model, actor, source, target, item, flow = self.pendingInventoryAction(action)
                    if mutation in ("left", "replaced"):
                        model.game_map.removeObject(actor)
                        if mutation == "replaced":
                            replacement = model.actor("Black Lily", sourceStore="STOBLACK")
                            model.game_map.removeObject(replacement)
                            replacement.name = actor.getName()
                            model.game_map.addObject(replacement)
                            self.assertIs(replacement, model.game_map.getObjectByName(actor.getName()))
                    elif mutation == "walked":
                        model.player.moveTo(20, 25, 0)
                    elif mutation == "rebound":
                        model.map_binding_epoch += 1
                    elif mutation == "item":
                        item.setBoolProperty("plugin_cityUndroppable", True)
                        if action == "buyBack":
                            item.setBoolProperty("plugin_citySoldToStore", False)
                    elif action == "takeCompanionItem":
                        model.clock.setStringProperty("plugin_cityRoster", "[]")
                    elif action == "pickPocket":
                        item.setBoolProperty("plugin_cityUnstealable", True)
                    else:
                        model.clock.setStringProperty("storeDefinitions", "{}")
                    with self.assertRaises(StopIteration) as finished:
                        flow.send(item.getName())
                    self.assertFalse(finished.exception.value)
                    self.assertInventoryUnchanged(
                        model, actor, source, target, item, sold=action == "buyBack" and mutation != "item"
                    )

    def testInventoryTransfersCommitOnlyAfterChangingBothBags(self):
        for action in ("sell", "buyBack", "pickPocket", "takeCompanionItem"):
            for failure in ("refuseRemoval", "refuseDelivery", "interrupt", "rebind"):
                with self.subTest(action=action, failure=failure):
                    model, actor, source, target, item, flow = self.pendingInventoryAction(action)
                    add = target.addItem

                    def deliver(value):
                        if failure == "refuseDelivery":
                            return
                        add(value)
                        if failure == "interrupt":
                            raise RuntimeError("interrupted inventory callback")
                        model.map_binding_epoch += 1

                    if failure == "refuseRemoval":
                        name = "removeItem" if action == "sell" else "removeQuestItem"
                        refusal = patch.object(source, name, return_value=None)
                    else:
                        refusal = patch.object(target, "addItem", side_effect=deliver)
                    with refusal:
                        if failure == "interrupt":
                            with self.assertRaisesRegex(RuntimeError, "interrupted inventory callback"):
                                flow.send(item.getName())
                        else:
                            with self.assertRaises(StopIteration) as finished:
                                flow.send(item.getName())
                            self.assertFalse(finished.exception.value)
                    self.assertInventoryUnchanged(model, actor, source, target, item, sold=action == "buyBack")
                    model.choice = item.getName()
                    self.assertTrue(getattr(model.dialog(actor), action)())
                    self.assertNotIn(item, source.items)
                    self.assertIn(item, target.items)
                    self.assertEqual({"sell": 120, "buyBack": 20}.get(action, 100), model.player.getGold())

    def testPendingTradeRejectsChangedStackOrPrice(self):
        for action in ("sell", "buyBack"):
            for field in ("plugin_cityQuantity", "plugin_cityValue"):
                with self.subTest(action=action, field=field):
                    model, actor, source, target, item, flow = self.pendingInventoryAction(action)
                    item.setNumericProperty(field, 3)
                    with self.assertRaises(StopIteration) as finished:
                        flow.send(item.getName())
                    self.assertFalse(finished.exception.value)
                    self.assertIn(item, source.items)
                    self.assertNotIn(item, target.items)
                    self.assertEqual(100, model.player.getGold())
                    self.assertEqual(3, item.getNumericProperty(field))
                    self.assertFalse(model.game_map.getBoolProperty("plugin_cityHistoryFrozen"))

    def testFiniteStockRefusalOrInterruptionPreservesGoldAndRetry(self):
        for failure in ("silent", "interrupt", "rebind"):
            with self.subTest(failure=failure):
                model = CityModel()
                actor = model.actor("Merchant", sourceStore="SHOP")
                dialog = model.dialog(actor)
                store = {"flags": 1, "stock": [{"item": "DART02", "stock": 1, "price": 15, "quantity": 5}]}
                model.clock.setStringProperty("storeDefinitions", json.dumps({"SHOP": store}))
                add = model.player.addItem

                def deliver(item):
                    if failure == "silent":
                        return
                    add(item)
                    if failure == "interrupt":
                        raise RuntimeError("interrupted purchase")
                    model.map_binding_epoch += 1

                with patch.object(model.player, "addItem", side_effect=deliver):
                    if failure == "interrupt":
                        with self.assertRaisesRegex(RuntimeError, "interrupted purchase"):
                            dialog.buyStock("SHOP", 0)
                    else:
                        self.assertFalse(dialog.buyStock("SHOP", 0))
                self.assertEqual([], model.player.items)
                self.assertEqual(100, model.player.getGold())
                self.assertEqual(0, model.game_map.getNumericProperty("plugin_cityStockSold_SHOP_0"))
                self.assertFalse(model.game_map.getBoolProperty("plugin_cityHistoryFrozen"))
                self.assertTrue(dialog.buyStock("SHOP", 0))
                self.assertFalse(dialog.buyStock("SHOP", 0))
                self.assertEqual(85, model.player.getGold())
                self.assertEqual(1, len(model.player.items))

    def testStackSaleAndBuybackPayForSameActualFiveDarts(self):
        model = CityModel()
        merchant = model.actor("Black Lily", sourceStore="STOBLACK")
        model.clock.setStringProperty(
            "storeDefinitions", json.dumps({"STOBLACK": RELOCATION_SOURCE["stores"]["STOBLACK"]})
        )
        darts = model.item(
            "DART02",
            plugin_cityTradeable=True,
            plugin_cityValue=8,
            plugin_cityItemType=24,
            plugin_cityStackSize=80,
            plugin_cityQuantity=5,
        )
        model.choice = darts.getName()
        dialog = model.dialog(merchant)
        self.assertTrue(dialog.sell())
        self.assertEqual(120, model.player.getGold())
        self.assertIn(darts, merchant.items)
        self.assertTrue(dialog.buyBack())
        self.assertEqual(40, model.player.getGold())
        self.assertEqual([darts], model.player.items)
        self.assertEqual(5, darts.getNumericProperty("plugin_cityQuantity"))

    def testStorePurchaseCapabilitiesTypesAndFencingRejectWithoutMutation(self):
        model = CityModel()
        merchant = model.actor("Alyth", sourceStore="TAV0705")
        dialog = model.dialog(merchant)
        sword = model.item("SW1H01", plugin_cityTradeable=True, plugin_cityValue=50, plugin_cityItemType=20)
        model.choice = sword.getName()
        source = RELOCATION_SOURCE["stores"]["TAV0705"]
        self.assertEqual((64, []), (source["flags"], source["purchased_types"]))
        for store in (source, {"flags": 2, "purchased_types": []}, {"flags": 2, "purchased_types": [10]}):
            model.clock.setStringProperty("storeDefinitions", json.dumps({"TAV0705": store}))
            self.assertFalse(dialog.sell())
            self.assertEqual(100, model.player.getGold())
            self.assertIn(sword, model.player.items)
            self.assertEqual([], merchant.items)
        sword.setBoolProperty("plugin_cityStolen", True)
        model.clock.setStringProperty(
            "storeDefinitions", json.dumps({"TAV0705": {"flags": 2, "purchased_types": [20]}})
        )
        self.assertFalse(dialog.sell())
        self.assertIn(sword, model.player.items)
        self.assertEqual(100, model.player.getGold())

    def testDeniedStoreCapabilitiesDoNotHealIdentifyTradeOrDonate(self):
        model = CityModel()
        merchant = model.actor("Merchant", sourceStore="SHOP")
        model.clock.setStringProperty(
            "storeDefinitions",
            json.dumps(
                {
                    "SHOP": {
                        "flags": 0,
                        "stock": [{"item": "RING16", "price": 1, "stock": 1}],
                        "drinks": [{"price": 1}],
                        "cures": [{"spell": "SPPR103", "price": 1}],
                        "identify_price": 1,
                        "room_flags": 0,
                    }
                }
            ),
        )
        item = model.item("RING16", plugin_cityUnidentified=True)
        model.player.setHp(50)
        dialog = model.dialog(merchant)
        for call in (
            lambda: dialog.buyStock("SHOP", 0),
            lambda: dialog.buyDrink("SHOP", 0),
            lambda: dialog.buyService("SHOP", 0),
            lambda: dialog.identify("SHOP"),
            dialog.donate,
            lambda: dialog.rest("SHOP", 0),
            dialog.buyBack,
        ):
            self.assertFalse(call())
        self.assertEqual((100, 50), (model.player.getGold(), model.player.getHp()))
        self.assertTrue(item.getBoolProperty("plugin_cityUnidentified"))
        self.assertEqual(
            [],
            storeDialogRows(
                "SHOP",
                {
                    "flags": 0,
                    "stock": [{"item": "RING16"}],
                    "cures": [{"spell": "SPPR103", "price": 1}],
                    "identify_price": 1,
                },
            ),
        )

    def testLeavingStartOrFirstTransactionFreezesNeutralUnchosenHistory(self):
        for action in ("move", "quest", "trade", "theft", "recruit"):
            with self.subTest(action=action):
                model = CityModel(agility=16, intelligence=12)
                start = model.createObject("BaldursGateStart")
                start.setStringProperty("name", "cityStart")
                model.game_map.addObject(start)
                start.onEnter(SimpleNamespace(getCause=lambda: model.player))
                if action == "move":
                    model.player.moveTo(3, 0, 0)
                    model.clock.onTurn(None)
                elif action == "quest":
                    model.dialog(model.actor("Quinn", "AR0157")).acceptQuinnDagger()
                elif action == "trade":
                    merchant = model.actor("Merchant", sourceStore="SHOP")
                    model.clock.setStringProperty(
                        "storeDefinitions",
                        json.dumps({"SHOP": {"flags": 1, "stock": [{"item": "RING16", "price": 1, "stock": 1}]}}),
                    )
                    self.assertTrue(model.dialog(merchant).buyStock("SHOP", 0))
                elif action == "theft":
                    owner = model.actor("Resident")
                    item = model.item("RING16", owner)
                    model.choice = item.getName()
                    self.assertTrue(model.dialog(owner).pickPocket())
                else:
                    self.assertTrue(model.dialog(model.actor("Tiax", sourceCreature="TIAX")).recruit())
                self.assertTrue(model.game_map.getBoolProperty("plugin_cityHistoryFrozen"))
                model.player.moveTo(0, 0, 0)
                self.assertFalse(model.dialog(start).historyAldethHelped())
                self.assertEqual(
                    {"aldeth": "unspecified", "tenya": "unspecified", "eldoth": "unspecified"},
                    decodeCityData(model.game_map.getStringProperty("plugin_cityHistory")),
                )

    def testSourceCannotCloseDoorKeepsOpenStateAndNavigationEdge(self):
        model = CityModel()
        portal = model.createObject("BaldursGatePortal")
        portal.setStringProperty("name", "door")
        portal.setStringProperty("destinationArea", "AR0101")
        portal.setNumericProperty("targetX", 10)
        portal.setBoolProperty("open", True)
        portal.setBoolProperty("forbidClosing", True)
        model.game_map.addObject(portal)
        portal.publishEdge()
        before = set(model.game_map.navigation_edges)
        self.assertFalse(model.dialog(portal).close())
        self.assertTrue(portal.getBoolProperty("open"))
        self.assertEqual(before, model.game_map.navigation_edges)

    def testAuditedContainerGemAndPotionStacksRetainEveryUnit(self):
        expected = {
            "AR0111#container1": ("MISC42", 4),
            "AR0136#container2": ("MISC20", 6),
            "AR0308#container1": ("POTN25", 2),
            "AR0700#container10": ("MISC17", 2),
        }
        for source in RELOCATION_SOURCE["stackContainers"]:
            with self.subTest(container=source["sourceId"]):
                model = CityModel()
                code, count = expected[source["sourceId"]]
                row = next(item for item in source["items"] if item["item"] == code)
                self.assertEqual(count, row["charges"][0])
                container = model.createObject("BaldursGateContainer")
                container.setStringProperty("name", "stackContainer")
                container.setStringProperty("contents", json.dumps([row]))
                model.game_map.addObject(container)
                dialog = model.dialog(container)
                self.assertTrue(dialog.openContainer())
                item = model.player.items[0]
                self.assertGreater(item.getNumericProperty("plugin_cityStackSize"), 1)
                self.assertEqual(count, item.getNumericProperty("plugin_cityQuantity"))
                self.assertEqual(row["charges"], decodeCityData(item.getStringProperty("plugin_cityCharges")))
                self.assertFalse(dialog.openContainer())
                self.assertEqual([item], model.player.items)

    def testAuditedNpcPotionStackPreservesQuantityWithoutMultiplyingWandCharges(self):
        model = CityModel()
        potion = RELOCATION_SOURCE["stackNpcPotion"]
        self.assertEqual(2, potion["charges"][0])
        actor = model.actor(
            "Archer",
            sourceInventory=json.dumps(
                [
                    potion,
                    {"item": "WAND09", "charges": [5, 0, 0]},
                    {"item": "POTN25", "charges": [9, 0, 0], "quantity": 3},
                ]
            ),
        )
        model.clock.initializeActor(actor)
        quantities = {
            item.getStringProperty("plugin_citySourceItem"): item.getNumericProperty("plugin_cityQuantity")
            for item in actor.items
        }
        self.assertEqual({"POTN08": 2, "WAND09": 1, "POTN25": 3}, quantities)
        model.clock.initializeActor(actor)
        self.assertEqual(3, len(actor.items))

    def testBuiltinCheckerAcceptsActualResourceWithHostGameAlias(self):
        missing = object()
        original = vars(builtins).get("game", missing)
        with patch.object(builtins, "game", object(), create=True):
            self.testResourceCallbacksUseOnlyNativeAllowedBuiltins()
        if original is missing:
            self.assertNotIn("game", vars(builtins))
        else:
            self.assertIs(original, vars(builtins)["game"])

    def testBuiltinCheckerRespectsParametersLocalsClosuresAndComprehensions(self):
        checker = globals().get("unsupportedPluginBuiltins")
        self.assertIsNotNone(checker, "The checker must resolve actual Python lexical bindings")
        samples = (
            "def callback(game, next, zip, id, KeyError):\n    return game, next, zip, id, KeyError\n",
            "def callback(value):\n    game = value\n    return game\n",
            "def outer(value):\n    next = value\n    def callback():\n        return next\n    return callback\n",
            "def callback(values):\n    return [next for next in values]\n",
            "from json import dumps as next\nzip = 3\ndef callback():\n    return next(zip)\n",
        )
        with patch.object(builtins, "game", object(), create=True):
            for source in samples:
                with self.subTest(source=source):
                    self.assertEqual([], checker(source, nativePluginBuiltins()))

    def testBuiltinCheckerRejectsUnboundForbiddenAndInjectedHostNames(self):
        checker = globals().get("unsupportedPluginBuiltins")
        self.assertIsNotNone(checker, "The lexical check must retain forbidden builtin rejection")
        forbidden = "def callback(values):\n    return next(values), zip(values), id(values), KeyError\n"
        self.assertEqual(["KeyError", "id", "next", "zip"], checker(forbidden, nativePluginBuiltins()))
        for name in ("game", "unexpectedHostBuiltin"):
            with self.subTest(name=name), patch.object(builtins, name, object(), create=True):
                self.assertEqual([name], checker("def callback():\n    return " + name + "\n", nativePluginBuiltins()))

    def testBuiltinCheckerDoesNotTreatClassBindingsAsMethodGlobals(self):
        checker = globals().get("unsupportedPluginBuiltins")
        self.assertIsNotNone(checker, "Class attributes do not bind unqualified names inside methods")
        source = "class Callback:\n    next = 7\n    def run(self, values):\n        return next(values)\n"
        self.assertEqual(["next"], checker(source, nativePluginBuiltins()))

    def testBuiltinCheckerKeepsTheActualAssertionConnectedToUnsupportedReferences(self):
        owner = sys.modules[__name__]
        source = SimpleNamespace(read_text=lambda encoding=None: "def callback(values):\n    return next(values)\n")
        allowed = nativePluginBuiltins()
        model = SimpleNamespace(namespace={"__builtins__": allowed})
        with patch.object(owner, "SCRIPT", source), patch.object(owner, "CityModel", return_value=model):
            with self.assertRaisesRegex(AssertionError, "next"):
                self.testResourceCallbacksUseOnlyNativeAllowedBuiltins()

    def eltanDeliveryModel(self, carry=True):
        model = CityModel()
        model.game_map.setNumericProperty("plugin_cityPhase", 7)
        config = json.loads((ROOT / "res/maps/baldursGate/config.json").read_text(encoding="utf-8"))
        names = ("cityAr0702Actor1", "cityAr0608ScriptActorDeltan2", "cityAr0608ScriptActorRashad")
        actors = []
        for name in names:
            model.resources[name] = config[name]
            actor = model.createObject(name)
            model.game_map.addObject(actor)
            model.clock.initializeActor(actor)
            actors.append(actor)
        harbor, duke, rashad = actors
        body = next(item for item in duke.items if item.getStringProperty("plugin_citySourceItem") == "MISC55")
        self.assertTrue(model.dialog(harbor).acceptRescueEltan())
        if carry:
            model.kill(rashad)
            self.assertTrue(model.dialog(duke).questRescueEltanCarry())
            self.assertIn(body, model.player.items)
            self.assertNotIn(body, duke.items)
        return model, harbor, duke, rashad

    def testEltanBodyBelongsOnlyToTheReturnVisitActor(self):
        model = CityModel(agility=18)
        config = json.loads((ROOT / "res/maps/baldursGate/config.json").read_text(encoding="utf-8"))
        model.resources.update(config)
        healthy = model.createObject("cityAr0608ScriptActorDeltan")
        model.game_map.addObject(healthy)
        model.clock.initializeActor(healthy)

        def bodies(owner):
            return [item for item in owner.getItems() if item.getStringProperty("plugin_citySourceItem") == "MISC55"]

        self.assertEqual([], bodies(healthy))
        first = config["cityAr0608ScriptActorDeltanDialog"]["properties"]
        self.assertEqual("cityEltanIronThroneQuest", first["questIds"])
        self.assertNotIn(
            "questRescueEltanCarry",
            [option["properties"].get("action") for option in first["states"][0]["properties"]["options"]],
        )
        model.game_map.setNumericProperty("plugin_cityPhase", 7)
        sick = model.createObject("cityAr0608ScriptActorDeltan2")
        model.game_map.addObject(sick)
        model.clock.initializeActor(sick)
        (body,) = bodies(sick)
        model.choice = body.getName()
        self.assertTrue(model.dialog(sick).pickPocket())
        self.assertEqual([body], bodies(model.player))
        model.clock.initializeActor(sick)
        self.assertEqual([], bodies(sick))
        self.assertEqual([], bodies(healthy))

    def useLegacyEltanSelector(self, model):
        document = json.loads(json.dumps(DOCUMENT))
        quest = next(row for row in document["quests"] if row["id"] == "rescueEltan")
        carry = next(row for row in quest["outcomes"] if row["id"] == "carry")
        carry["at"] = [{"label": "Duke Eltan", "area": "AR0608"}]
        model.clock.setStringProperty("questDefinitions", json.dumps(document))

    def testEltanOldSaveRemovesOnlyMisassignedQuestStockAndKeepsTheRealTransfer(self):
        for later, picked in ((False, False), (False, True), (True, False), (True, True)):
            with self.subTest(later=later, picked=picked):
                model, harbor, sick, rashad = self.eltanDeliveryModel(carry=False)
                healthy = model.actor("Duke Eltan", "AR0608", sourceCreature="DELTAN")
                self.useLegacyEltanSelector(model)
                body = next(item for item in sick.items if item.getStringProperty("plugin_citySourceItem") == "MISC55")
                if later:
                    model.game_map.removeObject(healthy)
                    model.clock.setObjectProperty("plugin_cityParked_" + healthy.getName(), healthy)
                    model.clock.setStringProperty("plugin_cityParkedActors", json.dumps([healthy.getName()]))
                    if picked:
                        model.kill(rashad)
                        self.assertTrue(model.dialog(sick).questRescueEltanCarry())
                else:
                    model.game_map.setNumericProperty("plugin_cityPhase", 5)
                    model.game_map.removeObject(sick)
                source = model.player if picked and not later else healthy
                spurious = model.item("MISC55", source, plugin_cityQuestRewardStock=True)
                if later and not picked:
                    # In this save the player took the erroneous copy before leaving the first visit.
                    healthy.removeQuestItem(lambda item: item is spurious)
                    model.player.addItem(spurious)
                    source = model.player
                retained = model.item("BOOK68", healthy)
                unrelated = model.item("MISC55", healthy)
                with patch.object(type(model.clock), "ensureCitySourceKillXp", return_value=True):
                    list(model.clock.resumeAfterVerifiedLoadFlow())
                    list(model.clock.resumeAfterVerifiedLoadFlow())
                self.assertNotIn(spurious, source.items)
                self.assertIn(retained, healthy.items)
                self.assertIn(unrelated, healthy.items)
                updated = decodeCityData(model.clock.getStringProperty("questDefinitions"))
                rescue = next(row for row in updated["quests"] if row["id"] == "rescueEltan")
                outcome = next(row for row in rescue["outcomes"] if row["id"] == "carry")
                self.assertEqual("DELTAN2", outcome["at"][0]["creature"])
                if later:
                    self.assertIn(body, model.player.items if picked else sick.items)
                    self.assertEqual(picked, model.game_map.getBoolProperty("plugin_cityFlag_eltanCarried"))

    def testEltanCarryRequiresTheActualTransferAndCanRetryAfterFailure(self):
        for failure in ("refusedRemoval", "refusedDelivery", "interruptedDelivery"):
            with self.subTest(failure=failure):
                model, harbor, duke, rashad = self.eltanDeliveryModel(carry=False)
                model.kill(rashad)
                dialog = model.dialog(duke)
                body = next(item for item in duke.items if item.getStringProperty("plugin_citySourceItem") == "MISC55")
                before = model.player.getGold(), model.player.getNumericProperty("exp")
                if failure == "refusedRemoval":
                    refusal = patch.object(duke, "removeQuestItem", return_value=None)
                elif failure == "refusedDelivery":
                    refusal = patch.object(model.player, "addItem", return_value=None)
                else:
                    refusal = patch.object(model.player, "addItem", side_effect=RuntimeError("delivery interrupted"))
                with refusal:
                    if failure == "interruptedDelivery":
                        with self.assertRaisesRegex(RuntimeError, "delivery interrupted"):
                            dialog.questRescueEltanCarry()
                    else:
                        self.assertFalse(dialog.questRescueEltanCarry())
                self.assertIn(body, duke.items)
                self.assertNotIn(body, model.player.items)
                self.assertFalse(model.game_map.getBoolProperty("plugin_cityFlag_eltanCarried"))
                self.assertEqual(before, (model.player.getGold(), model.player.getNumericProperty("exp")))
                self.assertTrue(dialog.canQuestRescueEltanCarry())
                self.assertTrue(dialog.questRescueEltanCarry())
                self.assertFalse(dialog.canQuestRescueEltanCarry())
                self.assertNotIn(body, duke.items)
                self.assertIn(body, model.player.items)
                self.assertTrue(model.dialog(harbor).questRescueEltanComplete())
                self.assertEqual(before[1] + 2500, model.player.getNumericProperty("exp"))

    def testEltanStolenBodyCannotBeCarriedTwiceOrBlockAnExistingDelivery(self):
        model, harbor, duke, rashad = self.eltanDeliveryModel(carry=False)
        model.kill(rashad)
        body = next(item for item in duke.items if item.getStringProperty("plugin_citySourceItem") == "MISC55")
        model.player.stats.setNumericProperty("agility", 18)
        model.choice = body.getName()
        dialog = model.dialog(duke)
        self.assertTrue(dialog.pickPocket())
        self.assertFalse(dialog.canQuestRescueEltanCarry())
        self.assertFalse(dialog.questRescueEltanCarry())
        self.assertFalse(model.game_map.getBoolProperty("plugin_cityFlag_eltanCarried"))
        self.assertTrue(model.dialog(harbor).questRescueEltanComplete())
        self.assertEqual(2500, model.player.getNumericProperty("exp"))
        self.assertNotIn(body, model.player.items)

    def testEltanDeliveryConsumesActualCarriedBodyBeforeJournalYieldAndPaysOnce(self):
        model, harbor, _duke, _rashad = self.eltanDeliveryModel()
        body = next(item for item in model.player.items if item.getStringProperty("plugin_citySourceItem") == "MISC55")
        before = model.player.getNumericProperty("exp"), model.player.getGold(), list(harbor.items)
        dialog = model.dialog(harbor)
        flow = dialog.performQuestOutcomeFlow("rescueEltan", "complete")
        self.addCleanup(flow.close)
        self.assertEqual("gui.checkQuests", next(flow)["operation"])
        self.assertNotIn(body, model.player.items)
        self.assertNotIn(body, harbor.items, "HARBOR source destroys the taken portable body")
        self.assertEqual(before[2], harbor.items)
        self.assertEqual(
            (before[0] + 2500, before[1]), (model.player.getNumericProperty("exp"), model.player.getGold())
        )
        self.assertTrue(model.game_map.getBoolProperty("plugin_cityFlag_eltanSafe"))
        self.assertFalse(dialog.questRescueEltanComplete())
        model.player.checkQuests()
        with self.assertRaises(StopIteration) as finished:
            flow.send(None)
        self.assertIs(True, finished.exception.value)
        self.assertFalse(dialog.questRescueEltanComplete())
        self.assertEqual(before[0] + 2500, model.player.getNumericProperty("exp"))
        self.assertEqual(
            1, sum(quest.getTypeId() == "cityRescueEltanQuest" for quest in model.player.getCompletedQuests())
        )

    def testEltanDeliveryRejectsAbsentOrUnremovedInputWithoutConsumingOrRewarding(self):
        model, harbor, duke, rashad = self.eltanDeliveryModel(carry=False)
        dialog = model.dialog(harbor)
        before = model.player.getNumericProperty("exp"), model.player.getGold(), list(harbor.items), list(duke.items)
        self.assertFalse(model.dialog(duke).questRescueEltanCarry())
        self.assertFalse(dialog.questRescueEltanComplete())
        self.assertEqual(
            before, (model.player.getNumericProperty("exp"), model.player.getGold(), harbor.items, duke.items)
        )
        self.assertFalse(model.game_map.getBoolProperty("plugin_cityFlag_eltanSafe"))
        model.kill(rashad)
        self.assertTrue(model.dialog(duke).questRescueEltanCarry())
        body = next(item for item in model.player.items if item.getStringProperty("plugin_citySourceItem") == "MISC55")
        dialog = model.dialog(harbor)
        before = model.player.getNumericProperty("exp"), model.player.getGold(), list(harbor.items)
        with patch.object(model.player, "removeQuestItem", return_value=None):
            self.assertFalse(dialog.questRescueEltanComplete())
        self.assertIn(body, model.player.items)
        self.assertNotIn(body, harbor.items)
        self.assertEqual(before, (model.player.getNumericProperty("exp"), model.player.getGold(), harbor.items))
        self.assertEqual("active", model.game_map.getStringProperty("plugin_cityQuest_rescueEltan"))
        self.assertFalse(model.game_map.getBoolProperty("plugin_cityFlag_eltanSafe"))
        self.assertTrue(dialog.questRescueEltanComplete())
        self.assertEqual(before[0] + 2500, model.player.getNumericProperty("exp"))

    def testEltanDeliveryValueStateRoundTripRetainsEmptyBodyBagsAndNoReplay(self):
        model, harbor, _duke, _rashad = self.eltanDeliveryModel()
        self.assertTrue(model.dialog(harbor).questRescueEltanComplete())

        def bag(owner):
            return [
                {"name": item.getName(), "typeId": item.getTypeId(), "properties": item.properties}
                for item in owner.items
            ]

        saved = json.loads(
            json.dumps(
                {
                    "bags": [bag(model.player), bag(harbor)],
                    "xp": model.player.getNumericProperty("exp"),
                    "gold": model.player.getGold(),
                    "stage": model.game_map.getStringProperty("plugin_cityQuest_rescueEltan"),
                    "safe": model.game_map.getBoolProperty("plugin_cityFlag_eltanSafe"),
                }
            )
        )
        restored, recipient, _duke, _rashad = self.eltanDeliveryModel(carry=False)
        for owner, rows in zip((restored.player, recipient), saved["bags"]):
            owner.items = []
            for row in rows:
                item = restored.createObject(row["typeId"])
                item.properties.update(row["properties"])
                item.name = row["name"]  # Restore the model value field; this is not a native codec.
                owner.addItem(item)
        restored.player.setNumericProperty("exp", saved["xp"])
        restored.player.setNumericProperty("gold", saved["gold"])
        restored.game_map.setStringProperty("plugin_cityQuest_rescueEltan", saved["stage"])
        restored.game_map.setBoolProperty("plugin_cityFlag_eltanSafe", saved["safe"])
        self.assertFalse(restored.dialog(recipient).questRescueEltanComplete())
        self.assertEqual(saved["xp"], restored.player.getNumericProperty("exp"))
        self.assertEqual(saved["bags"], [bag(restored.player), bag(recipient)])
        self.assertFalse(
            any(
                item.getStringProperty("plugin_citySourceItem") == "MISC55"
                for owner in (restored.player, recipient)
                for item in owner.items
            )
        )

    def testEltanDeliveryConsumesInputFromRetainedLegacyQuestDefinitions(self):
        model, harbor, _duke, _rashad = self.eltanDeliveryModel()
        retained = json.loads(json.dumps(DOCUMENT))
        quest = next(row for row in retained["quests"] if row["id"] == "rescueEltan")
        effect = next(row for row in quest["outcomes"] if row["id"] == "complete")["effects"]
        effect["takeItems"][0].pop("consume", None)
        model.clock.setStringProperty("questDefinitions", "city-json:" + json.dumps(retained))
        retained_text = model.clock.getStringProperty("questDefinitions")
        before = model.player.getNumericProperty("exp"), model.player.getGold(), list(harbor.items)
        self.assertTrue(model.dialog(harbor).questRescueEltanComplete())
        self.assertFalse(
            any(
                item.getStringProperty("plugin_citySourceItem") == "MISC55"
                for owner in (model.player, harbor)
                for item in owner.items
            )
        )
        self.assertEqual(before[2], harbor.items)
        self.assertEqual(
            (before[0] + 2500, before[1]), (model.player.getNumericProperty("exp"), model.player.getGold())
        )
        self.assertEqual(retained_text, model.clock.getStringProperty("questDefinitions"))
        self.assertFalse(model.dialog(harbor).questRescueEltanComplete())
        self.assertEqual(before[0] + 2500, model.player.getNumericProperty("exp"))

    def testOldCompletedEltanDeliverySnapshotIsNotRepaidOrRetroactivelyPurged(self):
        model, harbor, _duke, _rashad = self.eltanDeliveryModel()
        body = next(item for item in model.player.items if item.getStringProperty("plugin_citySourceItem") == "MISC55")
        # Model the old completed save's ownership; this is not a native codec or story-progression witness.
        model.player.removeQuestItem(lambda item: item is body)
        harbor.addItem(body)
        saved = json.loads(json.dumps({"stage": "completed", "safe": True, "xp": 2500}))
        model.game_map.setStringProperty("plugin_cityQuest_rescueEltan", saved["stage"])
        model.game_map.setBoolProperty("plugin_cityFlag_eltanSafe", saved["safe"])
        model.player.setNumericProperty("exp", saved["xp"])
        before = (
            model.player.getGold(),
            model.player.getNumericProperty("exp"),
            list(model.player.items),
            list(harbor.items),
        )
        self.assertFalse(model.dialog(harbor).questRescueEltanComplete())
        self.assertEqual(
            before, (model.player.getGold(), model.player.getNumericProperty("exp"), model.player.items, harbor.items)
        )
        self.assertIn(body, harbor.items)
        self.useLegacyEltanSelector(model)
        with patch.object(type(model.clock), "ensureCitySourceKillXp", return_value=True):
            list(model.clock.resumeAfterVerifiedLoadFlow())
        self.assertIn(body, harbor.items)
        self.assertFalse(model.dialog(harbor).questRescueEltanComplete())
        self.assertEqual(saved["xp"], model.player.getNumericProperty("exp"))

    def testConsumedEltanInputDoesNotChangeDefaultQuestItemTransfers(self):
        model = CityModel(intelligence=12)
        quinn = model.actor("Quinn", "AR0157")
        model.clock.initializeActor(quinn)
        dialog = model.dialog(quinn)
        self.assertTrue(dialog.acceptQuinnDagger())
        dagger = model.item("DAGG06")
        self.assertTrue(dialog.questQuinnDaggerComplete())
        self.assertNotIn(dagger, model.player.items)
        self.assertIn(dagger, quinn.items)
        self.assertEqual(950, model.player.getNumericProperty("exp"))

    def interludeFixture(self):
        model = CityModel()
        start = model.createObject("BaldursGateStart")
        start.setStringProperty("name", "cityStart")
        model.game_map.addObject(start)
        dialog = model.dialog(start)
        self.assertTrue(
            callable(getattr(dialog, "canCityInterlude", None)), "Departure needs its own visible-condition predicate"
        )
        self.assertTrue(
            callable(getattr(dialog, "canReturnFromInterlude", None)),
            "Return needs its own visible-condition predicate",
        )
        return model, dialog

    def interludeOptions(self):
        document = compileDialogs(
            {"cityStart": {"class": "BaldursGateStart", "properties": {"label": "City history and journeys"}}},
            DOCUMENT,
        )
        return document["cityStartDialog"]["properties"]["states"][0]["properties"]["options"]

    def testInterludeOptionsUseExistingActionEligibilityAndStableNumbers(self):
        options = self.interludeOptions()
        expected = {"cityInterlude": "canCityInterlude", "returnFromInterlude": "canReturnFromInterlude"}
        for action, condition in expected.items():
            matching = [option["properties"] for option in options if option["properties"].get("action") == action]
            self.assertEqual(1, len(matching))
            self.assertEqual(condition, matching[0].get("condition"))
            self.assertEqual("ENTRY", matching[0]["nextStateId"])
        self.assertEqual(
            [(4, "cityInterlude"), (5, "returnFromInterlude")],
            [
                (option["properties"]["number"], option["properties"]["action"])
                for option in options
                if option["properties"].get("action") in expected
            ],
        )
        history = [
            option["properties"] for option in options if option["properties"].get("action") == "finishHistoryChoices"
        ]
        self.assertEqual("canFinishHistoryChoices", history[0]["condition"])

    def testFreshInterludeOptionsAndRejectedActionsLeaveCityUnchanged(self):
        model, dialog = self.interludeFixture()
        before = dict(model.game_map.properties)
        self.assertFalse(dialog.canCityInterlude())
        self.assertFalse(dialog.canReturnFromInterlude())
        self.assertFalse(dialog.cityInterlude())
        self.assertFalse(dialog.returnFromInterlude())
        self.assertEqual(before, model.game_map.properties)
        self.assertEqual([], model.readers)
        self.assertEqual([], model.player.getQuests())

    def testInterludeReadinessAndInteractionMatchDepartureActionExactly(self):
        for interaction in (False, True):
            for ready in (False, True):
                with self.subTest(interaction=interaction, ready=ready):
                    model, dialog = self.interludeFixture()
                    dialog.canInteract = lambda: interaction
                    model.game_map.setBoolProperty("plugin_cityFlag_cityInterludeReady", ready)
                    before = dict(model.game_map.properties)
                    expected = interaction and ready
                    self.assertIs(dialog.canCityInterlude(), expected)
                    self.assertEqual(before, model.game_map.properties)
                    self.assertIs(dialog.cityInterlude(), expected)
                    self.assertEqual(5, model.game_map.getNumericProperty("plugin_cityPhase"))
                    self.assertEqual(expected, model.game_map.getBoolProperty("plugin_cityFlag_interludeOffered"))
                    self.assertEqual(1 if expected else 0, len(model.readers))
                    if not expected:
                        self.assertEqual(before, model.game_map.properties)

    def testInterludeReturnMatchesOfferInteractionAndExistingPhaseSevenBoundary(self):
        for interaction in (False, True):
            for offered in (False, True):
                for phase in (4, 5, 6, 7, 8):
                    with self.subTest(interaction=interaction, offered=offered, phase=phase):
                        model, dialog = self.interludeFixture()
                        dialog.canInteract = lambda: interaction
                        model.clock.spawnActors = Mock()
                        model.clock.applySchedules = Mock()
                        model.game_map.setBoolProperty("plugin_cityFlag_interludeOffered", offered)
                        model.game_map.setNumericProperty("plugin_cityPhase", phase)
                        before = dict(model.game_map.properties)
                        expected = interaction and offered and phase != 7
                        self.assertIs(dialog.canReturnFromInterlude(), expected)
                        self.assertEqual(before, model.game_map.properties)
                        self.assertIs(dialog.returnFromInterlude(), expected)
                        if expected:
                            self.assertEqual(7, model.game_map.getNumericProperty("plugin_cityPhase"))
                            self.assertTrue(model.game_map.getBoolProperty("plugin_cityFlag_fugitive"))
                            model.clock.spawnActors.assert_called_once_with()
                            model.clock.applySchedules.assert_called_once_with()
                        else:
                            self.assertEqual(before, model.game_map.properties)
                            model.clock.spawnActors.assert_not_called()
                            model.clock.applySchedules.assert_not_called()
                        self.assertEqual([], model.readers)

    def testInterludePredicateDoesNotInventOfferedOrPhaseRestrictions(self):
        model, dialog = self.interludeFixture()
        model.game_map.setBoolProperty("plugin_cityFlag_cityInterludeReady", True)
        model.game_map.setBoolProperty("plugin_cityFlag_interludeOffered", True)
        model.game_map.setNumericProperty("plugin_cityPhase", 7)
        before = dict(model.game_map.properties)
        self.assertTrue(dialog.canInteract())
        self.assertTrue(dialog.canCityInterlude())
        self.assertFalse(dialog.canReturnFromInterlude())
        self.assertEqual(before, model.game_map.properties)

    def testDeferringInterludeReturnPreservesCityProgressAndExplorationExit(self):
        model, dialog = self.interludeFixture()
        model.game_map.setBoolProperty("plugin_cityFlag_cityInterludeReady", True)
        model.game_map.setStringProperty("plugin_cityQuest_optionalDeferred", "active")
        self.assertTrue(dialog.finishHistoryChoices())
        self.assertTrue(dialog.cityInterlude())
        after_offer = dict(model.game_map.properties)
        for _ in range(3):
            self.assertTrue(dialog.canReturnFromInterlude())
            self.assertTrue(dialog.canCityInterlude())
        self.assertEqual(after_offer, model.game_map.properties)
        self.assertEqual(5, model.game_map.getNumericProperty("plugin_cityPhase"))
        self.assertEqual("active", model.game_map.getStringProperty("plugin_cityQuest_optionalDeferred"))
        options = [row["properties"] for row in self.interludeOptions()]
        visible = [row for row in options if not row.get("condition") or getattr(dialog, row["condition"])()]
        exit_option = visible[-1]
        self.assertEqual("Return to exploration.", exit_option["text"])
        self.assertEqual("EXIT", exit_option["nextStateId"])
        self.assertNotIn("action", exit_option)


if __name__ == "__main__":
    unittest.main()
