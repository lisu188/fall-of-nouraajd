import ast
import builtins
import json
from pathlib import Path
import runpy
import sys
import types
import unittest
from tests.hook_flow_support import installHookFlows
from unittest.mock import patch

import quest_state
from res import campaign as campaign_driver

REPO_ROOT = Path(__file__).resolve().parents[1]
CANDLEKEEP_QUEST_KEYS = ("firebead", "phlydia", "dreppin", "hull", "fuller", "reevor")
CITY_INFORMATION_JOURNALS = {
    "cityTamokoWarningJournalQuest": 27461,
    "cityTamokoRefusalJournalQuest": 27462,
    "cityTamokoInformedJournalQuest": 27463,
}


class JournalObject:
    def __init__(self, game=None):
        self.game = game
        self.properties = {}
        self.quests = []
        self.completed = []
        self.items = []
        self.objects = {}

    def getGame(self):
        return self.game

    def getMap(self):
        return self.game.getMap()

    def getPlayer(self):
        return getattr(self, "player", None)

    def getQuests(self):
        return self.quests

    def getCompletedQuests(self):
        return self.completed

    def getStringProperty(self, name):
        return self.properties.get(name, "")

    def setStringProperty(self, name, value):
        self.properties[name] = value

    def getBoolProperty(self, name):
        return self.properties.get(name, False)

    def setBoolProperty(self, name, value):
        self.properties[name] = value

    def getNumericProperty(self, name):
        return self.properties.get(name, 0)

    def setNumericProperty(self, name, value):
        self.properties[name] = value

    def getName(self):
        return self.getStringProperty("name")

    def getTypeId(self):
        return self.getStringProperty("typeId")

    def getObjective(self):
        return self.getStringProperty("objective")

    def getReward(self):
        return self.getStringProperty("reward")

    def getHint(self):
        return self.getStringProperty("hint")

    def captureJournal(self, completed):
        pass

    def isCompleted(self):
        return False

    def getTurn(self):
        return 12

    def getItems(self):
        return list(self.items)

    def hasItem(self, predicate):
        return any(predicate(item) for item in self.items)

    def getObjectByName(self, name):
        return self.objects.get(name)

    def getObjects(self):
        return list(self.objects.values())


def loadQuestClasses(path):
    classes = {}

    def register(_context):
        def capture(cls):
            classes[cls.__name__] = cls
            return cls

        return capture

    game_stub = types.ModuleType("game")
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "game":
            for alias in node.names:
                setattr(game_stub, alias.name, type(alias.name, (JournalObject,), {}))
    for name in ("LegacyBoolFlag", "PlayerQuestRegistry", "QuestStateStore", "ensure_quest", "mapQuest"):
        if hasattr(quest_state, name):
            setattr(game_stub, name, getattr(quest_state, name))
    game_stub.register = register
    game_stub.trigger = lambda context, *_args: register(context)
    game_stub.campaign = campaign_driver
    game_stub.claim_once = lambda *_args: True
    game_stub.remove_runtime_actors = lambda *_args, **_kwargs: 0
    queued_work = []
    game_stub.event_loop = types.SimpleNamespace(instance=lambda: types.SimpleNamespace(invoke=queued_work.append))
    context = types.SimpleNamespace(getMap=lambda: None, post=queued_work.append)
    context.createWeakResolver = lambda: lambda: context
    installHookFlows(game_stub)

    def resourceImport(name, globals=None, locals=None, fromlist=(), level=0):
        if not level and name == "game":
            return game_stub
        return builtins.__import__(name, globals, locals, fromlist, level)

    resource_globals = {"__builtins__": {**vars(builtins), "__import__": resourceImport}}
    with patch.dict(sys.modules, {"game": game_stub, "campaign": campaign_driver}):
        game_stub.narrative = types.SimpleNamespace(**runpy.run_path(str(REPO_ROOT / "res/narrative.py")))
        runpy.run_path(str(path), init_globals=resource_globals)["load"](None, context)
    return classes


CITY_QUEST_KEYS = (
    "quinnDagger",
    "rinnieBook",
    "petrineRing",
    "bherenCat",
    "bogeyman",
    "pheirkasCloak",
    "degrodelHelm",
    "balduranCloak",
    "ramazithNymph",
    "ragefastNymph",
    "nymphCloak",
    "arkionCorpse",
    "nemphreAmulet",
    "ordulinianMages",
    "brevlikTelescope",
    "areanaBlackmail",
    "alatosTheft",
    "narlenLookout",
    "narlenRogueStone",
    "brielbaraBook",
    "ghorakSkull",
    "noraleeGauntlets",
    "nadarinBasilisk",
    "gaxirFortune",
    "nadineEuric",
    "fergusRing",
    "fentenShells",
    "cordyrSirines",
    "varciCasson",
    "larzeAssassin",
    "taxekBurglary",
    "forthelBallad",
    "niklosGuild",
    "scarSevenSuns",
    "scarDoppelgangers",
    "scarSewers",
    "eltanIronThrone",
    "cythandriaDiary",
    "rescueEltan",
    "ducalAssassins",
    "ducalPalace",
    "thievesMaze",
    "tamokoMercy",
    "sarevokFinale",
    "aldethLeague",
    "marekPoison",
    "lothanderGeas",
    "jalanthaBook",
    "chanthalasTome",
    "lusselynWager",
    "shadePantaloons",
    "silenceFee",
    "divinerPoison",
    "voletaMaze",
    "winskiMaze",
    "vailClue",
)


class MapQuestJournalTest(unittest.TestCase):
    def testCityJournalFixtureUsesTheLoadedRealClockAndPersistentResourceApi(self):
        path = REPO_ROOT / "res/maps/baldursGate/script.py"
        classes = loadQuestClasses(path)
        game, source, _destination, player = self.createSession("baldursGate")
        with self.assertRaisesRegex(ValueError, "already-loaded real clock class"):
            self.prepareSource("baldursGate", source, player)
        self.prepareSource("baldursGate", source, player, classes)
        clock = source.objects["cityClock"]
        self.assertIs(type(clock), classes["BaldursGateClock"])
        self.assertEqual(str(path), type(clock).poisonQuestPresentation.__code__.co_filename)
        self.assertFalse(clock.getBoolProperty("plugin_cityPoisonSourceEnabled"))
        resource_import = type(clock).poisonQuestPresentation.__globals__["__builtins__"]["__import__"]
        api = resource_import("game")
        with patch.dict(sys.modules, game=types.ModuleType("foreignGame")):
            self.assertIs(api, resource_import("game"))
            self.assertIsNone(clock.poisonQuestPresentation("marekPoison"))
        clock.setBoolProperty("plugin_cityPoisonSourceEnabled", True)
        with patch.object(clock, "poisonCapture", side_effect=RuntimeError("source branch reached")):
            with self.assertRaisesRegex(RuntimeError, "source branch reached"):
                clock.poisonQuestPresentation("marekPoison")

    def createSession(self, map_name="origin"):
        game = types.SimpleNamespace()
        game.getMap = lambda: game.map
        game.messages = []
        game.getGuiHandler = lambda: types.SimpleNamespace(showMessage=game.messages.append)
        source = JournalObject(game)
        source.mapName = map_name
        player = JournalObject(game)
        source.player = player
        destination = JournalObject(game)
        destination.mapName = "destination"
        destination.player = player
        game.map = source
        hunt_classes = loadQuestClasses(REPO_ROOT / "res/plugins/octobogz_hunt.py")
        game.createObject = lambda type_id: hunt_classes[type_id](game)
        return game, source, destination, player

    def createQuest(self, game, player):
        decorator = getattr(quest_state, "mapQuest", lambda _source: lambda cls: cls)

        @decorator("origin")
        class ProgressQuest(JournalObject):
            def isCompleted(self):
                return self.getMap().getBoolProperty("done")

            def getObjective(self):
                return "Done" if self.isCompleted() else f"Progress {self.getMap().getNumericProperty('progress')}"

            def getReward(self):
                return ""

            def getHint(self):
                if getattr(self, "fail_hint", False):
                    raise ValueError("capture failed")
                return ""

        quest = ProgressQuest(game)
        quest.properties.update(name="progressQuest", typeId="progressQuest", description="Recover the relic.")
        player.quests.append(quest)
        return quest

    def journalText(self, quest):
        return quest.getObjective(), quest.getReward(), quest.getHint()

    def test_unread_source_progress_survives_departure_without_destination_reads(self):
        game, source, destination, player = self.createSession()
        quest = self.createQuest(game, player)
        source.setNumericProperty("progress", 4)
        quest.captureJournal(False)
        destination.properties.update(done=True, progress=99)
        before_destination = destination.properties.copy()
        game.map = destination

        self.assertEqual(("Progress 4", "", ""), self.journalText(quest))
        self.assertFalse(quest.isCompleted())
        self.assertEqual(before_destination, destination.properties)
        self.assertEqual([], game.messages)
        self.assertEqual([quest], player.quests)
        self.assertEqual([], player.completed)

    def test_completed_history_is_fixed_after_source_reload_and_property_round_trip(self):
        game, source, destination, player = self.createSession()
        quest = self.createQuest(game, player)
        source.setBoolProperty("done", True)
        quest.captureJournal(True)
        player.quests.clear()
        player.completed.append(quest)
        expected = self.journalText(quest)
        game.map = destination
        self.assertEqual(expected, self.journalText(quest))
        self.assertTrue(quest.isCompleted())
        quest.properties = json.loads(json.dumps(quest.properties))
        game.map = source
        source.properties.clear()
        quest.captureJournal(True)
        self.assertEqual(("Done", "", ""), self.journalText(quest))
        self.assertTrue(quest.isCompleted())

    def testHuntPartialAndCompletedJournalUsesRealDirectorAndSurvivesDeparture(self):
        classes = loadQuestClasses(REPO_ROOT / "res/maps/nouraajd/script.py")
        game, source, destination, player = self.createSession("nouraajd")
        quest = classes["OctoBogzQuest"](game)
        quest.properties.update(name="octoBogzQuest", typeId="octoBogzQuest")
        player.quests.append(quest)
        slots = {slot: {"name": slot, "status": "living"} for slot in ("scout", "brood", "alpha")}
        slots["scout"]["status"] = "dead"
        source.setStringProperty("octobogzHuntRegistry", json.dumps({"version": 1, "stage": "brood", "slots": slots}))
        quest.captureJournal(False)
        active_text = self.journalText(quest)
        self.assertIn("1/3 threats slain", active_text[0])
        game.map = destination
        self.assertEqual(active_text, self.journalText(quest))
        game.map = source
        for slot in slots.values():
            slot["status"] = "dead"
        source.setStringProperty("octobogzHuntRegistry", json.dumps({"version": 1, "stage": "cleared", "slots": slots}))
        source.setStringProperty("quest_state_octobogz_contract", "completed")
        self.assertTrue(quest.isCompleted())
        quest.captureJournal(True)
        completed_text = self.journalText(quest)
        self.assertIn("3/3 threats slain", completed_text[0])
        restored = classes["OctoBogzQuest"](game)
        restored.properties = json.loads(json.dumps(quest.properties))
        player.quests.clear()
        player.completed.append(restored)
        game.map = destination
        self.assertTrue(restored.isCompleted())
        self.assertEqual(completed_text, self.journalText(restored))

    def test_failed_capture_keeps_last_valid_snapshot(self):
        game, source, destination, player = self.createSession()
        quest = self.createQuest(game, player)
        source.setNumericProperty("progress", 4)
        quest.captureJournal(False)
        before_snapshot = quest.properties.copy()
        source.setNumericProperty("progress", 5)
        quest.fail_hint = True
        with self.assertRaisesRegex(ValueError, "capture failed"):
            quest.captureJournal(False)
        self.assertEqual(before_snapshot, quest.properties)
        game.map = destination
        self.assertEqual(("Progress 4", "", ""), self.journalText(quest))

    def test_legacy_completed_status_uses_neutral_history_without_destination_flags(self):
        game, _source, destination, player = self.createSession()
        quest = self.createQuest(game, player)
        player.quests.clear()
        player.completed.append(quest)
        destination.properties.update(progress=99)
        before_destination = destination.properties.copy()
        game.map = destination
        self.assertTrue(quest.isCompleted())
        self.assertIn("unavailable", quest.getObjective())
        self.assertIn("older save", quest.getHint())
        self.assertNotIn("99", quest.getObjective())
        self.assertEqual(before_destination, destination.properties)

    def test_legacy_completed_status_survives_fresh_source_without_inventing_outcome(self):
        game, source, _destination, player = self.createSession()
        quest = self.createQuest(game, player)
        player.quests.clear()
        player.completed.append(quest)
        self.assertTrue(quest.isCompleted())
        self.assertIn("Completed; outcome details are unavailable", quest.getObjective())
        quest.captureJournal(True)
        source.setNumericProperty("progress", 99)
        self.assertTrue(quest.isCompleted())
        self.assertIn("unavailable", quest.getObjective())
        self.assertNotIn("99", quest.getObjective())

    def test_legacy_completed_victor_with_nonterminal_player_state_uses_neutral_history(self):
        classes = loadQuestClasses(REPO_ROOT / "res/maps/nouraajd/script.py")
        for state in ("not_started", "encounter_active", "unknown"):
            with self.subTest(state=state):
                game, _source, destination, player = self.createSession("nouraajd")
                destination.mapName = "ritual"
                destination.setStringProperty("quest_state_victor", "good_end")
                quest = classes["VictorQuest"](game)
                quest.properties.update(
                    name="victorQuest", typeId="victorQuest", description="Find Victor's missing daughter."
                )
                player.completed.append(quest)
                player.properties.update(nouraajdVictorState=state, gold=937)
                player.items.append(JournalObject())
                before_player = player.properties.copy()
                before_items = player.items.copy()
                before_destination = destination.properties.copy()
                game.map = destination
                expected = (
                    "Find Victor's missing daughter. Completed; outcome details are unavailable.",
                    "Reward details are unavailable in this older save.",
                    quest_state.QUEST_JOURNAL_UNAVAILABLE_HINT,
                )

                self.assertTrue(quest.isCompleted())
                self.assertEqual(0, quest.getNumericProperty("questJournalVersion"))
                self.assertEqual(expected, self.journalText(quest))
                quest.captureJournal(True)
                self.assertEqual(1, quest.getNumericProperty("questJournalVersion"))
                self.assertEqual(expected, self.journalText(quest))
                self.assertEqual([], player.quests)
                self.assertEqual([quest], player.completed)
                self.assertEqual(before_player, player.properties)
                self.assertEqual(before_items, player.items)
                self.assertEqual(before_destination, destination.properties)
                self.assertEqual([], game.messages)
                player.setStringProperty("nouraajdVictorState", "good_end")
                self.assertEqual(expected, self.journalText(quest))
                self.assertTrue(quest.isCompleted())

    def test_legacy_active_victor_recovers_authored_progress_before_capture(self):
        classes = loadQuestClasses(REPO_ROOT / "res/maps/nouraajd/script.py")
        game, source, destination, player = self.createSession("nouraajd")
        source.setStringProperty("quest_state_victor", "encounter_active")
        destination.mapName = "ritual"
        destination.setStringProperty("quest_state_victor", "good_end")
        quest = classes["VictorQuest"](game)
        quest.properties.update(name="victorQuest", typeId="victorQuest")
        player.quests.append(quest)
        player.properties.update(nouraajdVictorState="encounter_active", gold=937)
        expected = self.journalText(quest)
        self.assertIn("Defeat the cult leader", expected[0])
        self.assertIn("500 gold", expected[1])
        self.assertIn("75 turns", expected[2])
        before_player = player.properties.copy()
        before_destination = destination.properties.copy()
        game.map = destination

        self.assertEqual(0, quest.getNumericProperty("questJournalVersion"))
        self.assertFalse(quest.isCompleted())
        self.assertEqual(expected, self.journalText(quest))
        quest.captureJournal(False)
        self.assertEqual(1, quest.getNumericProperty("questJournalVersion"))
        self.assertEqual(expected, self.journalText(quest))
        self.assertEqual([quest], player.quests)
        self.assertEqual([], player.completed)
        self.assertEqual(before_player, player.properties)
        self.assertEqual(before_destination, destination.properties)
        self.assertEqual([], game.messages)

    def assertAuthoredQuestRoster(self, roster):
        candlekeep = {(map_name, quest_name) for map_name, quest_name in roster if map_name == "candlekeep"}
        self.assertEqual({("candlekeep", actor + "Quest") for actor in CANDLEKEEP_QUEST_KEYS}, candlekeep)
        city = {(map_name, quest_name) for map_name, quest_name in roster if map_name == "baldursGate"}
        expected_city = {("baldursGate", "city" + key[:1].upper() + key[1:] + "Quest") for key in CITY_QUEST_KEYS}
        expected_city.add(("baldursGate", "cityCustodyQuest"))
        expected_city.update(("baldursGate", name) for name in CITY_INFORMATION_JOURNALS)
        expected_city.add(("baldursGate", "citySevenSunsWarningLead"))
        self.assertEqual(expected_city, city)
        self.assertEqual(61, len(city), "All declared city journal definitions must be covered")
        self.assertEqual(27, len(roster - candlekeep - city), "The original 27 authored quests must remain covered")
        self.assertEqual(94, len(roster))

    def assertOpenWarningLeadRoundTrip(self, game, source, destination, player, quest):
        self.assertEqual("BaldursGateSevenSunsWarningLeadQuest", type(quest).__name__)
        self.assertEqual("", quest.getStringProperty("questKey"))
        before_player = player.properties.copy()
        before_items = [(item, item.properties.copy()) for item in player.items]
        before_source = source.properties.copy()
        before_destination = destination.properties.copy()
        quest.captureJournal(False)
        expected = self.journalText(quest)
        self.assertIn("shapechangers", expected[0])
        self.assertIn("no gold, experience, or possessions", expected[1])
        fresh_source = JournalObject(game)
        fresh_source.mapName = "baldursGate"
        fresh_source.player = player
        for current_map in (source, destination, fresh_source):
            with self.subTest(journalLocation=current_map.mapName):
                game.map = current_map
                before_current = current_map.properties.copy()
                restored = type(quest)(game)
                restored.properties = json.loads(json.dumps(quest.properties))
                player.quests[:] = [restored]
                restored.captureJournal(False)
                self.assertFalse(restored.isCompleted())
                self.assertFalse(restored.getBoolProperty("questJournalCompleted"))
                self.assertEqual(1, restored.getNumericProperty("questJournalVersion"))
                self.assertEqual("baldursGate", restored.getStringProperty("questJournalOrigin"))
                self.assertEqual(expected, self.journalText(restored))
                self.assertIsNone(restored.onComplete())
                self.assertEqual(before_player, player.properties)
                self.assertEqual([item for item, _properties in before_items], player.items)
                for item, properties in before_items:
                    self.assertEqual(properties, item.properties)
                self.assertEqual([restored], player.quests)
                self.assertEqual([], player.completed)
                self.assertEqual(before_current, current_map.properties)
                self.assertEqual([], game.messages)
        self.assertEqual(before_source, source.properties)
        self.assertEqual(before_destination, destination.properties)
        self.assertEqual({}, fresh_source.properties)

    def testSevenSunsWarningLeadStaysOpenAcrossRoundTripAndFreshSourceWithoutRewards(self):
        classes = loadQuestClasses(REPO_ROOT / "res/maps/baldursGate/script.py")
        config = json.loads((REPO_ROOT / "res/maps/baldursGate/config.json").read_text(encoding="utf-8"))
        entry = config["citySevenSunsWarningLead"]
        for scar_stage in ("", "active", "completed"):
            with self.subTest(scarStage=scar_stage):
                game, source, destination, player = self.createSession("baldursGate")
                self.prepareSource("baldursGate", source, player, classes)
                for key in ("scarSevenSuns", "scarDoppelgangers"):
                    source.setStringProperty("plugin_cityQuest_" + key, scar_stage)
                player.properties.update(gold=941, exp=207)
                item = JournalObject(game)
                item.properties.update(name="existingPossession", quantity=3)
                player.items.append(item)
                quest = classes[entry["class"]](game)
                quest.properties.update(entry.get("properties", {}))
                quest.properties.update(name="citySevenSunsWarningLead", typeId="citySevenSunsWarningLead")
                player.quests.append(quest)
                self.assertOpenWarningLeadRoundTrip(game, source, destination, player, quest)

    def testPetrineCapturedHintReflectsTheRingAtDeparture(self):
        classes = loadQuestClasses(REPO_ROOT / "res/maps/baldursGate/script.py")
        game, source, destination, player = self.createSession("baldursGate")
        self.prepareSource("baldursGate", source, player, classes)
        quest = classes["BaldursGateQuest"](game)
        quest.properties.update(name="cityPetrineRingQuest", typeId="cityPetrineRingQuest", questKey="petrineRing")
        player.quests.append(quest)
        self.assertIn("upstairs", quest.getHint())
        ring = JournalObject(game)
        ring.setStringProperty("plugin_citySourceItem", "RING16")
        player.items.append(ring)
        quest.captureJournal(False)
        saved = json.loads(json.dumps(quest.properties))
        expected = self.journalText(quest)
        self.assertIn("Return", expected[0])
        self.assertIn("North ward", expected[2])
        self.assertEqual([ring], player.items)

        player.items.remove(ring)
        self.assertIn("upstairs", quest.getHint())
        game.map = destination
        restored = classes["BaldursGateQuest"](game)
        restored.properties = saved
        player.quests[:] = [restored]
        with patch.object(player, "getItems", side_effect=AssertionError("Read inventory on another map")):
            self.assertEqual(expected, self.journalText(restored))
        self.assertEqual([], player.items)

    def test_authored_quest_matrix_keeps_all_33_journals_and_destination_state(self):
        roster = set()
        plugin_classes = loadQuestClasses(REPO_ROOT / "res/plugins/castle_campaign.py")
        for map_dir in sorted((REPO_ROOT / "res/maps").iterdir()):
            if not (map_dir / "script.py").is_file():
                continue
            classes = {**plugin_classes, **loadQuestClasses(map_dir / "script.py")}
            config = json.loads((map_dir / "config.json").read_text(encoding="utf-8"))
            for quest_name, entry in config.items():
                cls = classes.get(entry.get("class"))
                if cls is None or not any(base.__name__ == "CQuest" for base in cls.__mro__):
                    continue
                roster.add((map_dir.name, quest_name))
                with self.subTest(map=map_dir.name, quest=quest_name):
                    game, source, destination, player = self.createSession(map_dir.name)
                    quest = cls(game)
                    quest.properties.update(entry.get("properties", {}))
                    quest.properties.update(name=quest_name, typeId=quest_name)
                    player.quests.append(quest)
                    self.prepareSource(map_dir.name, source, player, classes)
                    quest.captureJournal(False)
                    expected = self.journalText(quest)
                    if quest_name == "defendSiegeQuest":
                        self.assertIn("2/4 sealed", expected[0])
                    if quest_name == "ninemarchesQuest":
                        self.assertIn("Ser Halda", expected[1])
                    saved = json.loads(json.dumps(quest.properties))
                    destination.properties.update(source.properties)
                    before_destination = destination.properties.copy()
                    game.map = destination
                    self.assertFalse(quest.isCompleted())
                    self.assertEqual(expected, self.journalText(quest))
                    restored = cls(game)
                    restored.properties = saved
                    player.quests[:] = [restored]
                    self.assertEqual(expected, self.journalText(restored))
                    self.assertFalse(restored.isCompleted())
                    self.assertEqual(before_destination, destination.properties)
                    self.assertEqual([], game.messages)
        self.assertAuthoredQuestRoster(roster)

    def test_all_33_completed_journals_survive_round_trip_and_fresh_source(self):
        roster = set()
        completed_roster = set()
        plugin_classes = loadQuestClasses(REPO_ROOT / "res/plugins/castle_campaign.py")
        for map_dir in sorted((REPO_ROOT / "res/maps").iterdir()):
            if not (map_dir / "script.py").is_file():
                continue
            classes = {**plugin_classes, **loadQuestClasses(map_dir / "script.py")}
            config = json.loads((map_dir / "config.json").read_text(encoding="utf-8"))
            for quest_name, entry in config.items():
                cls = classes.get(entry.get("class"))
                if cls is None or not any(base.__name__ == "CQuest" for base in cls.__mro__):
                    continue
                roster.add((map_dir.name, quest_name))
                with self.subTest(map=map_dir.name, quest=quest_name):
                    game, source, destination, player = self.createSession(map_dir.name)
                    quest = cls(game)
                    quest.properties.update(entry.get("properties", {}))
                    quest.properties.update(name=quest_name, typeId=quest_name)
                    player.quests.append(quest)
                    self.prepareSource(map_dir.name, source, player, classes)
                    if (map_dir.name, quest_name) == ("baldursGate", "citySevenSunsWarningLead"):
                        self.assertOpenWarningLeadRoundTrip(game, source, destination, player, quest)
                        continue
                    source.properties.update(
                        victory_reported=True,
                        voss_judged=True,
                        voss_spared=True,
                        loyalists_freed=3,
                        throne_taken=True,
                        boss_defeated=True,
                        crown_taken=True,
                        seer_done=True,
                        tithe_taken=True,
                        anchors_destroyed=True,
                        anchors_destroyed_count=3,
                        leader_defeated=True,
                        captive_freed=True,
                        good_ending=True,
                        halda_joined=True,
                        morrigane_joined=True,
                        corvyn_joined=True,
                        quest_state_main="gooby_slain",
                        quest_state_rolf="skull_recovered",
                        quest_state_beren_chain="purged",
                        quest_state_octobogz_contract="completed",
                        quest_state_amulet="returned",
                        quest_state_victor="good_end",
                    )
                    expected_completed = True
                    if map_dir.name == "candlekeep":
                        actor = quest.getStringProperty("questKey")
                        self.assertIn(actor, CANDLEKEEP_QUEST_KEYS)
                        source.setStringProperty("candlekeep_" + actor + "Stage", "completed")
                    if map_dir.name == "baldursGate":
                        if quest_name == "cityCustodyQuest":
                            self.assertEqual("BaldursGateCustodyQuest", cls.__name__)
                            self.assertEqual("", quest.getStringProperty("questKey"))
                            source.setStringProperty("plugin_cityCustodyState", "escaped")
                        elif quest_name in CITY_INFORMATION_JOURNALS:
                            self.assertEqual("BaldursGateTamokoJournalQuest", cls.__name__)
                            self.assertEqual(
                                CITY_INFORMATION_JOURNALS[quest_name], quest.getNumericProperty("sourceJournalId")
                            )
                            self.assertEqual("", quest.getStringProperty("questKey"))
                            self.assertEqual("No reward.", quest.getReward())
                            source.setStringProperty("plugin_cityQuest_tamokoMercy", "completed")
                            expected_completed = False
                        else:
                            key = quest.getStringProperty("questKey")
                            self.assertIn(key, CITY_QUEST_KEYS)
                            source.setStringProperty("plugin_cityQuest_" + key, "completed")
                    for gate in source.objects.values():
                        gate.setBoolProperty("destroyed", True)
                    scenario = quest.getStringProperty("campaign_scenarioId")
                    if scenario:
                        player.setBoolProperty("campaign_castleCompleted_" + scenario, True)
                    self.assertEqual(expected_completed, quest.isCompleted())
                    if expected_completed:
                        completed_roster.add((map_dir.name, quest_name))
                    quest.captureJournal(expected_completed)
                    expected = self.journalText(quest)
                    player.quests[:] = [] if expected_completed else [quest]
                    player.completed[:] = [quest] if expected_completed else []
                    game.map = destination
                    self.assertEqual(expected, self.journalText(quest))
                    self.assertEqual(expected_completed, quest.isCompleted())
                    restored = cls(game)
                    restored.properties = json.loads(json.dumps(quest.properties))
                    player.quests[:] = [] if expected_completed else [restored]
                    player.completed[:] = [restored] if expected_completed else []
                    self.assertEqual(expected, self.journalText(restored))
                    self.assertEqual(expected_completed, restored.isCompleted())
                    game.map = source
                    source.properties.clear()
                    restored.captureJournal(expected_completed)
                    self.assertEqual(expected, self.journalText(restored))
                    self.assertEqual(expected_completed, restored.isCompleted())
                    if not expected_completed:
                        self.assertEqual([restored], player.quests)
                        self.assertEqual([], player.completed)
                    self.assertEqual({}, destination.properties)
                    self.assertEqual([], game.messages)
        self.assertAuthoredQuestRoster(roster)
        self.assertEqual(
            roster - {("baldursGate", name) for name in (*CITY_INFORMATION_JOURNALS, "citySevenSunsWarningLead")},
            completed_roster,
        )
        self.assertEqual(
            90, len(completed_roster), "Every previously completable journal must retain round-trip coverage"
        )

    def testAllSixCandlekeepJournalsKeepActiveAndCompletedAuthoredTextAcrossPropertyRoundTrips(self):
        classes = loadQuestClasses(REPO_ROOT / "res/maps/candlekeep/script.py")
        config = json.loads((REPO_ROOT / "res/maps/candlekeep/config.json").read_text(encoding="utf-8"))
        for actor in CANDLEKEEP_QUEST_KEYS:
            with self.subTest(quest=actor):
                game, source, destination, player = self.createSession("candlekeep")
                definition = config[actor + "Quest"]
                quest = classes[definition["class"]](game)
                quest.properties.update(definition["properties"])
                quest.properties.update(name=actor + "Quest", typeId=actor + "Quest")
                player.quests.append(quest)
                self.prepareSource("candlekeep", source, player)
                self.assertFalse(quest.isCompleted())
                if actor == "reevor":
                    self.assertIn("2 of five rats", quest.getObjective())
                else:
                    self.assertEqual(definition["properties"]["objective"], quest.getObjective())
                quest.captureJournal(False)
                expected_active = self.journalText(quest)
                active_copy = classes[definition["class"]](game)
                active_copy.properties = json.loads(json.dumps(quest.properties))
                player.quests[:] = [active_copy]
                destination.setStringProperty("candlekeep_" + actor + "Stage", "completed")
                destination.setNumericProperty("candlekeepRatsSlain", 999)
                before_destination = destination.properties.copy()
                game.map = destination
                self.assertFalse(active_copy.isCompleted())
                self.assertEqual(expected_active, self.journalText(active_copy))
                self.assertEqual(before_destination, destination.properties)
                game.map = source
                source.setStringProperty("candlekeep_" + actor + "Stage", "completed")
                self.assertTrue(active_copy.isCompleted())
                active_copy.captureJournal(True)
                expected_completed = (
                    definition["properties"]["completedText"],
                    definition["properties"]["rewardText"],
                    definition["properties"]["hint"],
                )
                self.assertEqual(expected_completed, self.journalText(active_copy))
                completed_copy = classes[definition["class"]](game)
                completed_copy.properties = json.loads(json.dumps(active_copy.properties))
                player.quests.clear()
                player.completed[:] = [completed_copy]
                game.map = destination
                self.assertTrue(completed_copy.isCompleted())
                self.assertEqual(expected_completed, self.journalText(completed_copy))
                self.assertEqual(before_destination, destination.properties)
                game.map = source
                source.properties.clear()
                completed_copy.captureJournal(True)
                self.assertTrue(completed_copy.isCompleted())
                self.assertEqual(expected_completed, self.journalText(completed_copy))
                self.assertEqual([], game.messages)

    def prepareSource(self, map_name, source, player, classes=None):
        if map_name == "baldursGate":
            if classes is None:
                raise ValueError("The city journal fixture needs its already-loaded real clock class")
            city_clock = classes["BaldursGateClock"](source.game)
            city_clock.setStringProperty(
                "questDefinitions",
                (REPO_ROOT / "tests/fixtures/baldurs_gate_city_quests.json").read_text(encoding="utf-8"),
            )
            source.objects["cityClock"] = city_clock
            for key in CITY_QUEST_KEYS:
                source.setStringProperty("plugin_cityQuest_" + key, "active")

        source.properties.update(
            progress=2,
            loyalists_freed=2,
            anchors_destroyed_count=2,
            obelisks_read=4,
            chapter=3,
            sigils_found=2,
            halda_joined=True,
        )
        if map_name == "candlekeep":
            for actor in CANDLEKEEP_QUEST_KEYS:
                source.setStringProperty("candlekeep_" + actor + "Stage", "active")
            source.setNumericProperty("candlekeepRatsSlain", 2)
        if map_name == "nouraajd":
            source.properties.update(quest_state_amulet="active", quest_state_victor="encounter_active")
        if map_name == "siege":
            for index in range(4):
                gate = JournalObject()
                gate.setBoolProperty("destroyed", index < 2)
                source.objects[f"spawnPoint{index + 1}"] = gate
        if map_name.startswith("castle"):
            scenario = map_name.removeprefix("castle")
            scenario = scenario[0].lower() + scenario[1:]
            marker = JournalObject()
            marker.setStringProperty(
                "campaign_mission",
                json.dumps({"scenarioId": scenario, "objectiveIds": ["first", "second"], "enemyHeroIds": []}),
            )
            source.objects["castleMission"] = marker
            for name in ("first", "second"):
                objective = JournalObject()
                objective.setStringProperty("label", name.title())
                source.objects[name] = objective
            source.setBoolProperty("campaign_castleCaptured_first", True)

    def testCustodyTerminalJournalsSurviveDepartureRoundTripAndFreshSource(self):
        classes = loadQuestClasses(REPO_ROOT / "res/maps/baldursGate/script.py")
        for terminal in ("escaped", "released"):
            with self.subTest(terminal=terminal):
                game, source, destination, player = self.createSession("baldursGate")
                quest = classes["BaldursGateCustodyQuest"](game)
                quest.properties.update(
                    name="cityCustodyQuest", typeId="cityCustodyQuest", description="Answer the arrest."
                )
                self.assertEqual("", quest.getStringProperty("questKey"))
                player.quests[:] = [quest]
                for active in ("", "hearing", "jailed", "fought"):
                    source.setStringProperty("plugin_cityCustodyState", active)
                    source.setStringProperty("plugin_cityQuest_custody", "completed")
                    self.assertFalse(quest.isCompleted(), "Only the custody state can finish this standalone journal")
                source.setStringProperty("plugin_cityCustodyState", terminal)
                self.assertTrue(quest.isCompleted())
                quest.captureJournal(True)
                expected = self.journalText(quest)
                self.assertIn("escaped" if terminal == "escaped" else "released", expected[0].lower())
                self.assertIn("no gold, experience, or equipment", expected[1])
                saved = json.loads(json.dumps(quest.properties))
                player.quests.clear()
                player.completed[:] = [quest]
                destination.setStringProperty("plugin_cityCustodyState", "jailed")
                destination_before = destination.properties.copy()
                game.map = destination
                self.assertTrue(quest.isCompleted())
                self.assertEqual(expected, self.journalText(quest))
                restored = classes["BaldursGateCustodyQuest"](game)
                restored.properties = saved
                player.completed[:] = [restored]
                self.assertTrue(restored.isCompleted())
                self.assertEqual(expected, self.journalText(restored))
                game.map = source
                source.properties.clear()
                restored.captureJournal(True)
                self.assertTrue(restored.isCompleted())
                self.assertEqual(expected, self.journalText(restored))
                self.assertEqual(destination_before, destination.properties)
                self.assertEqual([], player.items)
                self.assertEqual([], game.messages)


if __name__ == "__main__":
    unittest.main()
