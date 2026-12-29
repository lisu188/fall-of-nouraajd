# fall-of-nouraajd c++ dark fantasy game
# Copyright (C) 2026 Andrzej Lis
# SPDX-License-Identifier: GPL-3.0-or-later
"""Restricted natural-play client; fixture mutations never pass through its action surface."""

from collections import Counter, OrderedDict, deque
from functools import lru_cache

from tests.gameplay_branch_journals import verifyJournals
from tests.gameplay_branch_rewards import observeMainQuestReward, requireMainQuestReward, resetMainQuestRewardSession
from tests.gameplay_routes_waypoints import captureWaypointCreation
from tests.gameplay_routes_potions import observePotionConsumptions
from tests.gameplay_routes_caves import captureAmbientCave, beforeAmbientCaveTurn, afterAmbientCaveTurn
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
FORBIDDEN_METHODS = frozenset(
    {
        "add",
        "remove",
        "takeGold",
        "takeMana",
        "addGold",
        "addItem",
        "addItems",
        "addQuest",
        "addObjectByName",
        "removeObjectByName",
        "replaceTile",
        "moveTo",
        "setCoords",
        "setNumericProperty",
        "setBoolProperty",
        "setStringProperty",
        "incProperty",
        "heal",
        "healProc",
        "hurt",
        "onAction",
        "changeMap",
        "requestMapChange",
    }
)
NATIVE_SET_PROPERTIES = frozenset(
    {
        "items",
        "quests",
        "completedQuests",
        "actions",
        "effects",
        "classTracks",
        "templates",
        "coveredSlots",
        "subtypes",
        "tags",
    }
)


def canonicalNativeState(value, property_name=None):
    """Compare reflected native sets by content without changing ordered arrays or identities."""
    if isinstance(value, dict):
        return {key: canonicalNativeState(item, key) for key, item in value.items()}
    if isinstance(value, list):
        result = [canonicalNativeState(item) for item in value]
        if property_name in NATIVE_SET_PROPERTIES:
            result.sort(key=lambda item: json.dumps(item, sort_keys=True, separators=(",", ":"), ensure_ascii=False))
        return result
    return value


CAMPAIGN_STRING_PROPERTIES = frozenset(
    {
        "campaign_id",
        "campaign_scenario",
        "campaign_history",
        "campaign_pendingTransition",
        "campaign_castlePortalArrival",
    }
)


def campaignCheckpointState(d, reflected):
    """Read persisted campaign values through the same typed native getters as campaign.py."""
    keys = CAMPAIGN_STRING_PROPERTIES | {key for key in reflected if key.startswith("campaign_var_")}
    state = {key: d.call(d.player, "getStringProperty", key) for key in sorted(keys)}
    # A cleared dynamic string and an omitted string have the same native default.
    # Retain fixed keys and every nonempty variable; unrelated reflected values stay strict.
    state = {key: value for key, value in state.items() if key in CAMPAIGN_STRING_PROPERTIES or value != ""}
    state["campaign_finished"] = d.call(d.player, "getBoolProperty", "campaign_finished")
    return state


def caseSeed(case_id, class_id):
    return int.from_bytes(hashlib.sha256(f"nouraajd:{case_id}:{class_id}".encode()).digest()[:4], "big")


@lru_cache(maxsize=16)
def mapDefinitions(map_id):
    result = {}
    for directory in (ROOT / "res/config", ROOT / "res/maps" / map_id):
        for path in sorted(directory.glob("*.json")):
            if path.name != "map.json":
                document = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(document, dict):
                    result.update(document)
    return result


@lru_cache(maxsize=16)
def authoredRoadCells(map_id):
    document = json.loads((ROOT / "res/maps" / map_id / "map.json").read_text(encoding="utf-8"))
    road_ids = {
        tileset["firstgid"] + int(local_id)
        for tileset in document["tilesets"]
        for local_id, properties in tileset.get("tileproperties", {}).items()
        if properties.get("type") == "RoadTile"
    }
    return frozenset(
        (index % document["width"], index // document["width"], int(layer["properties"]["level"]))
        for layer in document["layers"]
        if layer["type"] == "tilelayer"
        for index, tile in enumerate(layer["data"])
        if tile in road_ids
    )


def readNewNativeTrace(path, positions, after_seq=0):
    """Read new bounded native trace records with caller-owned cursors across ordinary file rotation."""
    path = Path(path)
    records = {}
    staged_positions = {}
    files_present = False
    for candidate in (Path(str(path) + ".1"), path):
        if not candidate.is_file():
            continue
        files_present = True
        with candidate.open(encoding="utf-8") as source:
            first_line = source.readline()
            if not first_line:
                continue
            old_first, old_offset = positions.get(str(candidate), (None, 0))
            source.seek(old_offset if first_line == old_first else 0)
            for line in source:
                record = json.loads(line)
                seq = record.get("seq")
                if type(seq) is not int or seq <= 0:
                    raise AssertionError(("Invalid native trace sequence", record))
                if seq > after_seq:
                    if seq in records and records[seq] != record:
                        raise AssertionError(("Conflicting native trace records", seq))
                    records[seq] = record
            staged_positions[str(candidate)] = (first_line, source.tell())
    if after_seq > 0 and not files_present:
        raise AssertionError(("Native trace files disappeared", {"path": str(path), "afterSeq": after_seq}))
    ordered = tuple(records[seq] for seq in sorted(records))
    for expected, record in enumerate(ordered, after_seq + 1):
        if record["seq"] != expected:
            raise AssertionError(
                ("Native trace evidence was lost", {"expectedSeq": expected, "observedSeq": record["seq"]})
            )
    positions.update(staged_positions)
    return ordered


def resolveDefinition(definitions, identity, seen=()):
    if identity in seen:
        raise AssertionError(f"Cyclic resource reference: {seen + (identity,)}")
    value = definitions.get(identity, {})
    parent = resolveDefinition(definitions, value["ref"], seen + (identity,)) if "ref" in value else {}
    return {**parent, **value, "properties": {**parent.get("properties", {}), **value.get("properties", {})}}


class GameplayBranchDriver:
    def __init__(self, test, harness, session, case, class_id, build_dir):
        self.test, self.harness, self.session = test, harness, session
        self.case, self.class_id, self.race_id = case, class_id, case.race
        self.build_dir = Path(build_dir)
        self.seed = caseSeed(case.id, class_id)
        self.game = self.game_map = self.player = None
        self.map_name = None
        self.recoveryEnabled = True
        self.branches = {}
        self.actions = deque(maxlen=128)
        self.steps = self.turns = self.combats = 0
        self._save_paths = []
        self._defeat_receipt = ""
        self._hunt_adapter = None
        self._refreshing = False
        self._dialog_positions = {}
        self.action_path = None
        self.trace_path = None
        self._combat_trace_positions = {}
        self._combat_trace_seq = 0
        self._combat_failure = None
        self._trade_requests = deque(maxlen=16)
        self._player_victories = OrderedDict()
        self._player_victory_history = deque(maxlen=16)
        self._player_entries = deque(maxlen=64)
        self._npc_contact = None
        self._recorded_actions = 0
        self._coordinate_point = None
        self._ephemeral_handles = set()
        self._map_scan_handles = set()
        self._coordinate_values = {}

    def record(self, action, *, replay=False):
        self.actions.append(action)
        if replay and self.action_path is not None:
            self._recorded_actions += 1
            if self._recorded_actions > 50000:
                self.test.fail("Gameplay action budget exhausted (50000); retain the recorded failing route")
            with Path(self.action_path).open("a", encoding="utf-8") as output:
                output.write(json.dumps(action, ensure_ascii=False) + "\n")

    def engine(self, name, *args):
        self.test.assertNotEqual(name, "randint", "Routes cannot manipulate randomness")
        if name == "CGameLoader.loadGui":
            self.requireIsolatedGui()
        self.record({"engine": name, "args": args}, replay=name not in {"jsonify", "event_loop.instance"})
        return self.harness._mcp_engine_call(self.session, name, list(args), timeout=90)

    def requireIsolatedGui(self):
        self.test.assertTrue(self.case.isolated_gui, "Only declared isolated GUI routes may open native panels")
        video = os.environ.get("SDL_VIDEO_DRIVER")
        if video == "x11":
            self.test.assertEqual("posix", os.name, "Xvfb routes require POSIX")
            self.test.assertEqual(
                "1", os.environ.get("GAME_XVFB_GAMEPLAY_CHILD"), "A repository Xvfb child is required"
            )
            self.test.assertTrue(shutil.which("xvfb-run") and shutil.which("xauth"), "Xvfb tools are required")
            self.test.assertTrue(os.environ.get("DISPLAY"), "The isolated Xvfb display is missing")
        else:
            self.test.assertIn(video, {"dummy", "offscreen"}, "Native GUI routes must never open a desktop display")
        self.test.assertEqual("software", os.environ.get("SDL_RENDER_DRIVER"), "Isolated routes use software rendering")
        self.test.assertEqual("dummy", os.environ.get("SDL_AUDIO_DRIVER"), "Isolated routes use dummy audio")

    def enableIsolatedGui(self):
        self.requireIsolatedGui()
        gui = self.call(self.game, "getGui")
        if gui is None:
            self.engine("CGameLoader.loadGui", self.game)
            gui = self.call(self.game, "getGui")
        self.test.assertIsNotNone(gui, "The current native binary could not create an isolated GUI")
        return gui

    def nativePanel(self, type_name, *, required=True):
        gui = self.call(self.game, "getGui")
        self.test.assertIsNotNone(gui, "A real isolated native GUI is required")
        panels = [child for child in self.call(gui, "getChildren") if self.call(child, "getType") == type_name]
        self.test.assertLessEqual(len(panels), 1, ("Ambiguous native modal panel", type_name))
        if required:
            self.test.assertTrue(panels, ("The authored callback did not open a native panel", type_name))
        return panels[0] if panels else None

    def chooseUi(
        self,
        dialog_id,
        action,
        *,
        selected_id=None,
        reader_title=None,
        reader_lines=(),
        dialogue_choices=None,
        dialogue_dialog_ids=None,
        cancel_choice=False,
        cancel_after_dialogue_choices=False,
        forbidden_choice_ids=(),
        immediate=False,
        page="ENTRY",
    ):
        """Use authored dialog keys and the real nested native reader/choice; never inject a selection result."""
        gui = self.enableIsolatedGui()
        self.test.assertIsNotNone(self.trace_path, "GUI route credit requires the actual native option trace")
        self.test.assertIsInstance(cancel_choice, bool)
        self.test.assertIsInstance(cancel_after_dialogue_choices, bool)
        if cancel_after_dialogue_choices:
            self.test.assertFalse(cancel_choice, "Choose one native cancellation mode")
            self.test.assertIsNotNone(dialogue_choices, "Prefix cancellation requires declared dialogue choices")
            self.test.assertIsInstance(forbidden_choice_ids, (tuple, list))
            self.test.assertLessEqual(len(forbidden_choice_ids), 256)
            self.test.assertTrue(all(isinstance(value, str) and value for value in forbidden_choice_ids))
        if immediate:
            self.test.assertFalse(
                cancel_choice
                or cancel_after_dialogue_choices
                or forbidden_choice_ids
                or reader_lines
                or selected_id is not None
                or reader_title is not None
                or dialogue_choices is not None,
                "An immediate reply cannot also expect a nested interaction",
            )
        elif cancel_choice:
            self.test.assertIsNone(selected_id, "Cancellation cannot confirm an inventory row")
            self.test.assertIsNone(reader_title, "Cancellation requires the actual native chooser")
            self.test.assertIsNone(dialogue_choices, "Cancellation cannot replace a dialogue sequence")
            self.test.assertFalse(reader_lines, "Cancellation cannot replace a reader")
            self.test.assertIsInstance(forbidden_choice_ids, (tuple, list))
            self.test.assertLessEqual(len(forbidden_choice_ids), 256)
            self.test.assertTrue(all(isinstance(value, str) and value for value in forbidden_choice_ids))
        elif dialogue_choices is None:
            self.test.assertFalse(forbidden_choice_ids, "Forbidden row inspection requires cancellation")
            self.test.assertEqual(selected_id is None, reader_title is not None, "Select one native presentation kind")
        else:
            self.test.assertTrue(
                cancel_after_dialogue_choices or not forbidden_choice_ids,
                "Forbidden row inspection requires explicit native dialogue cancellation",
            )
            self.test.assertIsNone(selected_id, "Dialogue sequences cannot also select an inventory row")
            self.test.assertIsNone(reader_title, "Dialogue sequences use their actual authored reader titles")
            self.test.assertFalse(reader_lines, "Dialogue sequences must not replace the authored reader body")
            self.test.assertIsInstance(dialogue_choices, (tuple, list))
            self.test.assertLessEqual(len(dialogue_choices), 32, "Native dialogue choice budget exceeded")
            self.test.assertTrue(all(isinstance(value, str) and value for value in dialogue_choices))
        if dialogue_dialog_ids is not None:
            self.test.assertIsNotNone(dialogue_choices, "A dialog dismissal plan requires dialogue_choices")
            self.test.assertIsInstance(dialogue_dialog_ids, (tuple, list))
            self.test.assertLessEqual(len(dialogue_dialog_ids), 1, "Nested native dialog budget exceeded")
            self.test.assertTrue(all(isinstance(value, str) and value for value in dialogue_dialog_ids))
        definitions = mapDefinitions(self.map_name)
        definition = resolveDefinition(definitions, dialog_id)["properties"]
        owner = self.object(definition.get("actorId", ""))
        here, there = self.coords(), self.coords(owner)
        self.test.assertEqual(here[2], there[2], "The player must reach the authored dialog actor")
        self.test.assertLessEqual(max(abs(here[0] - there[0]), abs(here[1] - there[1])), 1)
        for type_name in ("CGameDialogPanel", "CGameCampaignPanel", "CGameCampaignBrowserPanel"):
            self.test.assertIsNone(self.nativePanel(type_name, required=False), "An earlier modal is still open")
        dialog = self.call(self.game, "createObject", dialog_id)
        states = self._dialogStates(dialog_id)

        def visibleOptions(state):
            return [
                row["properties"]
                for row in sorted(states[state].get("options", []), key=lambda row: row["properties"].get("number", 0))
                if not row["properties"].get("condition")
                or self.call(dialog, "invokeCondition", row["properties"]["condition"])
            ]

        self.test.assertIn(page, states)
        if page != "ENTRY":
            self.test.assertTrue(immediate, "Page navigation requires an immediate reply")
            self.test.assertNotEqual("EXIT", page)
            links = [
                (index, row["number"])
                for index, row in enumerate(visibleOptions("ENTRY"))
                if row.get("nextStateId") == page and not row.get("action") and not row.get("afterCondition")
            ]
            self.test.assertEqual(1, len(links), ("Expected one action-free page link", dialog_id, page))
        visible = visibleOptions(page)
        matches = [index for index, row in enumerate(visible) if row.get("action") == action]
        self.test.assertEqual(1, len(matches), ("Expected one visible authored option", dialog_id, page, action))
        option = visible[matches[0]]
        self.assertNativeCombatOutcomes()
        after_seq = self._combat_trace_seq
        handler = self.call(self.game, "getGuiHandler")
        panel = self.call(handler, "openDialog", dialog)
        self.test.assertIsNotNone(panel, "The native dialog opener must return its attached panel")
        self.test.assertEqual(
            panel, self.nativePanel("CGameDialogPanel"), "The returned dialog must be the unique actual native panel"
        )

        def select(index):
            for _ in range(index + 1):
                self.call(panel, "keyboardEvent", gui, 768, 1073741905)  # Down focuses the first visible reply.
            self.call(panel, "keyboardEvent", gui, 768, 13)
            self.pump()

        witness = {"dialog": dialog_id, "action": action, "option": option["number"], "state": page}
        if page != "ENTRY":
            index, number = links[0]
            select(index)
            self.test.assertEqual(panel, self.nativePanel("CGameDialogPanel"))
            page_events = [
                row
                for row in readNewNativeTrace(self.trace_path, {}, after_seq)
                if row.get("event") == "dialog_option_selected"
            ]
            self.test.assertEqual(1, len(page_events), "Expected just the native page selection")
            event = page_events[0]
            self.test.assertEqual(dialog_id, event["dialog"]["typeId"])
            self.test.assertEqual(
                ("ENTRY", number, "", page),
                (event["stateId"], event["optionNumber"], event["action"], event["nextStateId"]),
            )
            witness.update(pageOption=number, pageOptionSeq=event["seq"])
            after_seq = event["seq"]
        select(matches[0])
        closes_on_reply = immediate and option.get("nextStateId") == "EXIT"
        if immediate:
            if closes_on_reply:
                self.test.assertIsNone(self.call(panel, "getParent"), "The selected EXIT reply must close its source")
                self.test.assertIsNone(self.nativePanel("CGameDialogPanel", required=False))
            else:
                self.test.assertEqual(panel, self.nativePanel("CGameDialogPanel"))
            for nested_type in ("CGameCampaignPanel", "CGameCampaignBrowserPanel"):
                self.test.assertIsNone(self.nativePanel(nested_type, required=False), "Unexpected nested interaction")
            witness["kind"] = "nativeImmediateReply"
        elif cancel_choice:
            nested = self.nativePanel("CGameCampaignBrowserPanel")
            witness.update(self._cancelUiChoice(gui, nested, forbidden_choice_ids))
        elif dialogue_choices is not None:
            witness.update(
                self._chooseUiDialogue(
                    gui,
                    dialogue_choices,
                    source_panel=panel,
                    dialog_ids=dialogue_dialog_ids,
                    cancel_after_choices=cancel_after_dialogue_choices,
                    forbidden_choice_ids=forbidden_choice_ids,
                )
            )
        elif selected_id is not None:
            nested = self.nativePanel("CGameCampaignBrowserPanel")
            highlighted = self._chooseUiRow(gui, nested, selected_id)
            witness.update(kind="nativeChoice", selectedId=highlighted)
        else:
            nested = self.nativePanel("CGameCampaignPanel")
            title, body = self.call(nested, "getTitle"), self.call(nested, "getBody")
            self.test.assertEqual(reader_title, title)
            self.test.assertEqual(Counter(reader_lines), Counter(body.splitlines()), "Native inventory reader contents")
            self.test.assertFalse(self.call(nested, "isDismissed"))
            self.call(nested, "keyboardEvent", gui, 768, 13)
            self.pump()
            self.test.assertTrue(self.call(nested, "isDismissed"))
            self.test.assertIsNone(self.call(nested, "getParent"))
            witness.update(kind="nativeReader", title=title, body=body)
        records = readNewNativeTrace(self.trace_path, {}, after_seq)
        if page != "ENTRY":
            self.test.assertEqual(1, sum(row.get("event") == "dialog_option_selected" for row in records))
        selected = [
            row
            for row in records
            if row.get("event") == "dialog_option_selected"
            and row.get("action") == action
            and row.get("stateId") == page
            and row.get("optionNumber") == option["number"]
            and row.get("dialog", {}).get("typeId") == dialog_id
        ]
        self.test.assertEqual(1, len(selected), "The authored native dialog callback needs one exact input receipt")
        witness["nativeOptionSeq"] = selected[0]["seq"]
        if page != "ENTRY":
            self.test.assertLess(witness["pageOptionSeq"], witness["nativeOptionSeq"])
        if not closes_on_reply:
            self.call(panel, "keyboardEvent", gui, 768, 27)
            self.pump()
        self.test.assertIsNone(self.call(panel, "getParent"), "Native interaction left its source modal open")
        for type_name in ("CGameDialogPanel", "CGameCampaignPanel", "CGameCampaignBrowserPanel"):
            self.test.assertIsNone(
                self.nativePanel(type_name, required=False), "An unexpected modal remains after source close"
            )
        self.record({"nativeUiChoice": witness}, replay=True)
        return witness

    def _rawCall(self, handle, method, *args):
        return self.harness._mcp_handle_call(self.session, handle, method, list(args), timeout=90)

    def call(self, handle, method, *args):
        self.test.assertNotIn(method, FORBIDDEN_METHODS, f"Forbidden gameplay fixture mutation: {method}")
        if method in {"useItem", "equipItem"}:
            item = args[-1]
            if item is not None:
                self.test.assertIn(
                    item["__handle__"], {entry["__handle__"] for entry in self.call(self.player, "getItems")}
                )
        if method == "capture":
            self.test.assertEqual(1, len(args))
            self.test.assertEqual(self.player["__handle__"], args[0]["__handle__"])
            self.test.assertEqual(self.game_map["__handle__"], self.call(handle, "getMap")["__handle__"])
            name = self.call(handle, "getName")
            self.test.assertEqual(handle["__handle__"], self.object(name)["__handle__"])
            self.test.assertTrue(self.call(handle, "getStringProperty", "campaign_objectiveId"))
            here, there = self.coords(handle), self.coords()
            self.test.assertEqual(here[2], there[2])
            self.test.assertLessEqual(max(abs(here[0] - there[0]), abs(here[1] - there[1])), 1)
        action = {"method": method, "handle": handle.get("__handle__"), "args": args}
        if method == "setTarget" and args and isinstance(args[-1], dict):
            coordinates = self._coordinate_values.get(args[-1].get("__handle__"))
            if coordinates is not None:
                action["targetCoordinates"] = coordinates
        self.record(
            action,
            replay=method
            in {
                "move",
                "startMapTurn",
                "setTarget",
                "useItem",
                "useAction",
                "sealBreach",
                "checkQuests",
                "equipItem",
                "setFightController",
                "invokeAction",
                "sellItem",
                "buyItem",
                "configureTown",
                "capture",
                "run",
            },
        )
        result = self._rawCall(handle, method, *args)
        if method == "getObjects" and handle == self.game_map:
            self._map_scan_handles.update(actor["__handle__"] for actor in result)
            if self.player is not None:
                self._map_scan_handles.discard(self.player["__handle__"])
        if method == "getCoords" and isinstance(result, dict) and "__handle__" in result:
            self._ephemeral_handles.add(result["__handle__"])
        consumed = {
            argument["__handle__"]
            for argument in args
            if isinstance(argument, dict) and argument.get("__handle__") in self._ephemeral_handles
        }
        if consumed:
            self.harness._mcp_tool(self.session, "engine_release_handles", {"handles": sorted(consumed)})
            self._ephemeral_handles.difference_update(consumed)
            for identity in consumed:
                self._coordinate_values.pop(identity, None)
        return result

    def properties(self, handle):
        return json.loads(self.engine("jsonify", handle))["properties"]

    def coords(self, handle=None):
        handle = handle or self.player
        return tuple(self.call(handle, "getNumericProperty", "pos" + axis) for axis in "xyz")

    def canStep(self, coords):
        point = self._coordinateHandle(tuple(coords))
        try:
            return self.call(self.game_map, "canStep", point)
        finally:
            identity = point.get("__handle__")
            if identity in self._ephemeral_handles:
                self.harness._mcp_tool(self.session, "engine_release_handles", {"handles": [identity]})
                self._ephemeral_handles.discard(identity)
                self._coordinate_values.pop(identity, None)

    def object(self, name, required=True):
        result = self.call(self.game_map, "getObjectByName", name)
        if required and result is None:
            self.test.fail(f"Missing authored object {self.map_name}/{name}: {self.snapshot()}")
        return result

    def flag(self, name):
        return self.call(self.game_map, "getBoolProperty", name)

    def number(self, name):
        return self.call(self.game_map, "getNumericProperty", name)

    def string(self, name):
        return self.call(self.game_map, "getStringProperty", name)

    def count(self, type_id):
        return self.call(self.player, "countItems", type_id)

    def gold(self):
        return self.call(self.player, "getGold")

    def questNames(self, completed=False):
        key = "completedQuests" if completed else "quests"
        return [
            entry["properties"].get("typeId") or entry["properties"].get("name")
            for entry in self.properties(self.player).get(key) or []
        ]

    def refresh(self):
        if self.game is None or self._refreshing:
            return
        self._refreshing = True
        try:
            world = self.call(self.game, "getMap")
            self.test.assertIsNotNone(world)
            player = self.call(world, "getPlayer")
            self.test.assertIsNotNone(player)
            changed = self.game_map is None or world["__handle__"] != self.game_map["__handle__"]
            if self.player is not None:
                self.test.assertEqual(self.player["__handle__"], player["__handle__"], "Transition replaced the hero")
            self.game_map, self.player = world, player
            self.map_name = self.string("mapName")
            if changed:
                self.automaticCombat()
        finally:
            self._refreshing = False

    def automaticCombat(self):
        template = self.call(self.game, "createObject", self.class_id)
        controller = self.call(template, "getFightController")
        self.call(self.player, "setFightController", controller)

    def assertSurvival(self):
        self.assertNativeCombatOutcomes()
        if self.player is not None:
            if self.call(self.player, "getHp") <= 0:
                self.test.fail(self.snapshot())
            self.test.assertEqual(
                self._defeat_receipt,
                self.call(self.player, "getStringProperty", "uiDefeatReceipt"),
                "A defeated/respawned hero cannot continue a successful route",
            )

    def assertNativeTraceOutput(self):
        if self._combat_failure is not None:
            self.test.fail(self._combat_failure)
        try:
            available = self.harness._mcp_engine_call(self.session, "playtest_trace_output_available", [], timeout=90)
        except Exception as error:
            self._combat_failure = ("Native trace output unavailable", type(error).__name__, str(error)[:1024])
            self.test.fail(self._combat_failure)
        if available is not True:
            self._combat_failure = ("Native trace output unavailable", str(self.trace_path), repr(available)[:256])
            self.test.fail(self._combat_failure)

    def assertNativeCombatOutcomes(self):
        if self._combat_failure is not None:
            self.test.fail(self._combat_failure)
        if self.trace_path is None:
            return
        GameplayBranchDriver.assertNativeTraceOutput(self)
        try:
            records = readNewNativeTrace(self.trace_path, self._combat_trace_positions, self._combat_trace_seq)
        except (AssertionError, OSError, ValueError) as error:
            self._combat_failure = ("Native combat evidence unavailable", str(error))
            self.test.fail(self._combat_failure)
        for record in records:
            if record.get("event") != "combat_finished":
                continue
            participants = [record.get("attacker"), *record.get("opponents", ())]
            if not any(isinstance(actor, dict) and actor.get("isPlayer") is True for actor in participants):
                continue
            outcome = record.get("outcome")
            # CFightOutcome resolves only AttackerVictory (1) and AttackerDefeat (2).
            if type(outcome) is not int or outcome not in (1, 2):
                self._combat_failure = ("Unresolved native player combat", record)
                self.test.fail(self._combat_failure)
        try:
            observeMainQuestReward(self, records)
        except AssertionError as error:
            self._combat_failure = ("Invalid native MainQuest reward evidence", str(error))
            self.test.fail(self._combat_failure)
        if records:
            witness = getattr(self, "_siege_mage_loot_witness", None)
            if witness is not None:
                witness.observe(records)
            self._combat_trace_seq = records[-1]["seq"]
            requests = getattr(self, "_trade_requests", None)
            if requests is None:
                # The legacy hunt also calls this validator through a minimal namespace.
                self._trade_requests = requests = deque(maxlen=16)
            requests.extend(record for record in records if record.get("event") == "trade_requested")
            if self.player is not None and any(record.get("event") == "object_entered" for record in records):
                player_name = self.call(self.player, "getName")
                entries = getattr(self, "_player_entries", None)
                if entries is None:
                    self._player_entries = entries = deque(maxlen=64)
                for record in records:
                    cause, target = record.get("cause"), record.get("target")
                    contact = record.get("targetCoords")
                    if (
                        record.get("event") == "object_entered"
                        and isinstance(cause, dict)
                        and cause.get("isPlayer") is True
                        and cause.get("name") == player_name
                        and isinstance(target, dict)
                        and target.get("name") != player_name
                        and isinstance(contact, dict)
                        and set(contact) == {"x", "y", "z"}
                        and all(type(value) is int for value in contact.values())
                        and contact == record.get("causeCoords")
                    ):
                        entries.append(record)
            if self.player is not None and any(record.get("event") == "combat_finished" for record in records):
                player_name = self.call(self.player, "getName")

                def actualPlayer(actor):
                    return (
                        isinstance(actor, dict) and actor.get("isPlayer") is True and actor.get("name") == player_name
                    )

                victories = getattr(self, "_player_victories", None)
                if victories is None:
                    self._player_victories = victories = OrderedDict()
                history = getattr(self, "_player_victory_history", None)
                if history is None:
                    self._player_victory_history = history = deque(maxlen=16)
                for record in records:
                    if record.get("event") != "combat_finished" or record.get("outcome") not in (1, 2):
                        continue
                    participants = [record.get("attacker"), *record.get("opponents", ())]
                    if not any(actualPlayer(actor) for actor in participants) or not actualPlayer(
                        record.get("survivor")
                    ):
                        continue
                    history.append(record)
                    key = (record.get("map"), player_name)
                    victories[key] = record
                    victories.move_to_end(key)
                    if len(victories) > 16:
                        victories.popitem(last=False)
            if self.player is not None and any(record.get("event") == "item_used" for record in records):
                try:
                    observePotionConsumptions(self, records, player_name=self.call(self.player, "getName"))
                except (AssertionError, ValueError) as error:
                    self._combat_failure = ("Invalid native potion evidence", str(error))
                    self.test.fail(self._combat_failure)

    def pump(self):
        loop = self.engine("event_loop.instance")
        for _ in range(3):
            self.call(loop, "run")
            self.refresh()
            self.assertSurvival()
            self.observeCampaignBroodWitness(after_pump=True)

    def startMap(self, map_id):
        self._dialog_positions.clear()
        if self.case.initial_reputation is not None:
            self.loadStartingSave(map_id=map_id)
            self.test.assertEqual(map_id, self.map_name)
            captureWaypointCreation(self)
            captureAmbientCave(self)
            return
        self.assertNativeCombatOutcomes()
        resetMainQuestRewardSession(self)
        self.game_map = self.player = None
        self.game = self.engine("CGameLoader.loadGame")
        self.engine("CGameLoader.startGameWithPlayer", self.game, map_id, self.class_id, self.race_id)
        self.refresh()
        self.test.assertIsNone(self.call(self.game, "getGui"), "Branch routes must remain offscreen")
        self.test.assertEqual(map_id, self.map_name)
        self.assertSurvival()
        self.pump()
        captureWaypointCreation(self)
        captureAmbientCave(self)

    def startCampaign(self, campaign_id):
        self.loadStartingSave(campaign_id=campaign_id)
        captureWaypointCreation(self)
        captureAmbientCave(self)

    def _slot(self, label):
        slot = "mcp-branch-" + uuid.uuid4().hex
        self._save_paths.extend(self.build_dir / "save" / (slot + suffix) for suffix in (".json", ".json.bak"))
        self.record({"checkpoint": label, "slot": slot}, replay=True)
        return slot

    def loadStartingSave(self, *, map_id=None, campaign_id=None):
        slot = self._slot("initial")
        arguments = [
            sys.executable,
            str(ROOT / "tests/gameplay_starting_save.py"),
            "--build-dir",
            str(self.build_dir),
            "--class-id",
            self.class_id,
            "--race-id",
            self.race_id,
            "--slot",
            slot,
            "--seed",
            str(self.seed),
        ]
        if campaign_id:
            arguments += ["--campaign", campaign_id]
        else:
            arguments += ["--map", map_id]
        if self.case.initial_reputation is not None:
            arguments += ["--reputation", str(self.case.initial_reputation)]
        environment = os.environ.copy()
        environment["GAME_PLAYTEST_TRACE"] = "0"
        try:
            process = subprocess.run(arguments, cwd=ROOT, env=environment, capture_output=True, text=True, timeout=90)
        except subprocess.TimeoutExpired as error:

            def tail(value):
                if isinstance(value, bytes):
                    value = value[-4096:].decode("utf-8", errors="replace")
                return (value or "")[-4096:]

            try:
                self.record(
                    {
                        "startingSaveFailure": {
                            "type": "TimeoutExpired",
                            "timeout": error.timeout,
                            "command": error.cmd,
                            "stdoutTail": tail(error.stdout),
                            "stderrTail": tail(error.stderr),
                        }
                    },
                    replay=True,
                )
            except OSError as evidence_error:
                error.add_note(
                    "Starting-save timeout diagnostics could not be saved: "
                    + type(evidence_error).__name__
                    + ": "
                    + str(evidence_error)[:512]
                )
            raise
        self.test.assertEqual(0, process.returncode, process.stdout[-4096:] + process.stderr[-4096:])
        self.test.assertTrue((self.build_dir / "save" / (slot + ".json")).is_file())
        self.record({"startingSave": json.loads(process.stdout.splitlines()[-1])}, replay=True)
        self.assertNativeCombatOutcomes()
        resetMainQuestRewardSession(self)
        self.game_map = self.player = None
        self.game = self.engine("CGameLoader.loadGame")
        self.engine("CGameLoader.loadSavedGame", self.game, slot)
        self.refresh()
        self.pump()
        if self.case.initial_reputation is not None:
            self.test.assertEqual(
                self.case.initial_reputation, self.call(self.player, "getNumericProperty", "reputation")
            )

    def snapshot(self):
        if self.player is None:
            return {"case": self.case.id, "class": self.class_id, "seed": self.seed}
        return {
            "case": self.case.id,
            "class": self.class_id,
            "seed": self.seed,
            "map": self.map_name,
            "coords": self.coords(),
            "hp": self.call(self.player, "getHp"),
            "mana": self.call(self.player, "getMana"),
            "gold": self.gold(),
            "turn": self.call(self.game_map, "getTurn"),
        }

    def recover(self):
        if not self.recoveryEnabled or self.call(self.player, "getHpRatio") >= 75:
            return
        items = self.call(self.player, "getItems")
        candidates = []
        for item in items:
            if (
                self.call(item, "hasTag", "heal")
                and not self.call(item, "hasTag", "mana")
                and self.call(item, "getBoolProperty", "singleUse")
            ):
                power = self.call(item, "getNumericProperty", "power")
                if power > 0:
                    candidates.append((power, self.call(item, "getTypeId"), self.call(item, "getName"), item))
        for _, _, _, item in sorted(candidates, key=lambda value: value[:3]):
            if self.call(self.player, "getHpRatio") >= 75:
                break
            hp = self.call(self.player, "getHp")
            owned = {entry["__handle__"] for entry in self.call(self.player, "getItems")}
            self.test.assertIn(item["__handle__"], owned)
            self.call(self.player, "useItem", item)
            self.pump()
            self.test.assertGreater(self.call(self.player, "getHp"), hp, "Owned recovery failed")
            self.test.assertEqual(
                owned - {item["__handle__"]}, {entry["__handle__"] for entry in self.call(self.player, "getItems")}
            )

    def roadRecoveryTarget(self, *, road_cells=None, visited=()):
        """Prefer the clearest adjacent native road step, excluding cells next to live hostiles."""
        self.assertSurvival()
        if road_cells is None:
            road_cells = authoredRoadCells(self.map_name)
        origin = self.coords()
        affiliation = self.call(self.player, "getStringProperty", "affiliation")
        hostiles = []
        for actor in self.call(self.game_map, "getObjects"):
            if actor["__handle__"] == self.player["__handle__"]:
                continue
            methods = {entry["name"] for entry in actor.get("pythonMethods", ())}
            if actor.get("__type__") not in {"CCreature", "CPlayer"} and "isAlive" not in methods:
                continue
            if not self.call(actor, "isAlive") or self.call(actor, "isNpc"):
                continue
            if affiliation and self.call(actor, "getStringProperty", "affiliation") == affiliation:
                continue
            coords = self.coords(actor)
            if coords[2] == origin[2]:
                hostiles.append(coords)

        def clearance(coords):
            return min((sum(abs(a - b) for a, b in zip(coords, hostile)) for hostile in hostiles), default=float("inf"))

        candidates = []
        for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            coords = (origin[0] + dx, origin[1] + dy, origin[2])
            if coords not in road_cells:
                continue
            distance = clearance(coords)
            if distance <= 1:
                continue
            tile = self.call(self.game_map, "getTile", *coords)
            if tile is None or self.call(tile, "getTypeId") != "RoadTile" or not self.canStep(coords):
                continue
            candidates.append((-distance, visited.count(coords), coords))
        return min(candidates)[2] if candidates else None

    def recoverOnAuthoredRoad(self, *, limit=128, road_cells=None):
        """Recover through bounded native road movement and ordinary map turns, or fail the route."""
        self.test.assertTrue(type(limit) is int and 0 < limit <= 128, "Road recovery permits at most 128 real turns")
        world, map_name, initial_turns = self.game_map["__handle__"], self.map_name, self.turns
        visited = [self.coords()]
        unchanged = 0
        for index in range(limit + 1):
            self.assertSurvival()
            hp, hp_max = self.call(self.player, "getHp"), self.call(self.player, "getHpMax")
            mana, mana_max = self.call(self.player, "getMana"), self.call(self.player, "getManaMax")
            if hp >= hp_max and mana >= mana_max:
                return self.turns - initial_turns
            if index == limit:
                break
            target = self.roadRecoveryTarget(road_cells=road_cells, visited=visited)
            if target is None:
                self.test.fail(("No safe adjacent authored road for recovery", self.snapshot()))
            origin = self.coords()
            controller = self.call(self.player, "getController")
            self.call(controller, "setTarget", self.player, self._coordinateHandle(target))
            self.tick()
            self.test.assertEqual(
                (world, map_name), (self.game_map["__handle__"], self.map_name), "Road recovery left its map"
            )
            arrival = self.coords()
            if arrival != origin:
                self.steps += 1
            self.test.assertIn(arrival, (origin, target), "Road recovery left its adjacent native target")
            unchanged = unchanged + 1 if arrival == origin else 0
            if unchanged >= 24:
                self.test.fail(("Native road recovery stalled", target, self.snapshot()))
            visited.append(arrival)
        self.test.fail(("Natural road recovery budget exhausted", limit, self.snapshot()))

    def _validateMovement(self, origin, arrival):
        if origin[2] == arrival[2] and sum(abs(a - b) for a, b in zip(origin, arrival)) <= 1:
            return
        sources = [
            origin,
            *(
                tuple(origin[i] + offset[i] for i in range(3))
                for offset in ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0))
            ),
        ]
        self.test.assertTrue(
            any(self._hasNavigationEdge(source, arrival) for source in sources),
            ("Unexpected unauthored relocation", origin, arrival),
        )

    def _captureCandlekeepTimeout(self):
        if self.map_name != "candlekeep" or "candlekeep.training.timedExit" not in self.case.branches:
            return None
        if (
            self.string("candlekeep_trainingStage") != "active"
            or not self.flag("candlekeepTrainingAccepted")
            or self.number("candlekeepTrainingTurns") != 119
            or self.number("candlekeepTrainingTurnLimit") != 120
            or any(
                self.flag(name)
                for name in (
                    "candlekeepTrainingTimedOut",
                    "candlekeepTrainingForcedExit",
                    "candlekeepTrainingDefeatPending",
                )
            )
        ):
            return None
        obe, entrance = (self.object(name, required=False) for name in ("obe", "trainingEntrance"))
        if not obe or not entrance or not self.call(obe, "isAlive"):
            return None
        try:
            inventory = json.loads(
                self.call(self.player, "getStringProperty", "candlekeepTrainingInventoryNames").removeprefix(
                    "candlekeep-json:"
                )
            )
            equipment = json.loads(
                self.call(self.player, "getStringProperty", "candlekeepTrainingEquipment").removeprefix(
                    "candlekeep-json:"
                )
            )
        except (TypeError, ValueError):
            return None
        return {
            "obe": obe["__handle__"],
            "entrance": entrance["__handle__"],
            "destination": self.coords(entrance),
            "inventory": inventory,
            "equipment": equipment,
            "affiliation": self.call(self.player, "getStringProperty", "candlekeepTrainingAffiliation"),
        }

    def _witnessCandlekeepTimeout(self, before, origin, arrival):
        if not before or arrival != before["destination"]:
            return False
        obe, entrance = (self.object(name, required=False) for name in ("obe", "trainingEntrance"))
        if (
            not obe
            or not entrance
            or obe["__handle__"] != before["obe"]
            or entrance["__handle__"] != before["entrance"]
            or not self.call(obe, "isAlive")
            or self.coords(entrance) != arrival
            or origin[2] != self.coords(obe)[2]
            or self.string("candlekeep_trainingStage") != "abandoned"
            or self.number("candlekeepTrainingTurns") != 120
            or self.number("candlekeepTrainingTurnLimit") != 120
            or not self.flag("candlekeepTrainingTimedOut")
            or not self.flag("candlekeepTrainingForcedExit")
            or self.flag("candlekeepTrainingDefeatPending")
            or self.call(self.player, "getStringProperty", "candlekeepPortalGuard")
            or self.call(self.player, "getStringProperty", "affiliation") != before["affiliation"]
        ):
            return False
        practice_names = ("arkanis", "canderous", "deder", "mordaine", "osprey") + tuple(
            "trainingFoe" + str(index) for index in range(1, 7)
        )
        if any(self.object(name, required=False) for name in practice_names):
            return False
        equipped = self.call(self.player, "getEquipped")
        items = [*self.call(self.player, "getItems"), *(item for item in equipped.values() if item)]
        if any(self.call(item, "getBoolProperty", "plugin_candlekeepTemporary") for item in items):
            return False
        names = {self.call(item, "getName") for item in items}
        equipment = {slot: self.call(item, "getName") for slot, item in equipped.items() if item}
        if not set(before["inventory"]).issubset(names) or equipment != before["equipment"]:
            return False
        self.record(
            {"scriptedMovement": "candlekeepTrainingTimeout", "origin": origin, "arrival": arrival}, replay=True
        )
        return True

    def _movePresentedTurn(self, gui, *, city_dialogs=False):
        self.requireIsolatedGui()
        loop = self.engine("event_loop.instance")
        turn = self.call(gui, "startMapTurn")
        try:
            for _ in range(600):
                if self.call(turn, "poll"):
                    return
                self.call(loop, "run")
                if city_dialogs:
                    panel = self.nativePanel("CGameDialogPanel", required=False)
                    if panel is not None:
                        self.test.assertTrue(self.call(panel, "keyboardEvent", gui, 768, 27))
                        self.test.assertIsNone(self.call(panel, "getParent"))
                        self.record({"nativeCityContactDismissed": True}, replay=True)
                loot = self.nativePanel("CGameLootPanel", required=False)
                if loot is not None:
                    self.test.assertEqual(self.player, self.call(loot, "getObjectProperty", "creature"))
                    self.test.assertTrue(self.call(loot, "keyboardEvent", gui, 768, 13))
                    self.test.assertIsNone(self.call(loot, "getParent"))
                    self.record({"nativeLootCollected": True}, replay=True)
            self.test.fail("Presented map turn did not finish within 600 display frames")
        finally:
            self.harness._mcp_tool(self.session, "engine_release_handles", {"handles": [turn["__handle__"]]})

    def tick(self):
        if self.turns >= 20000:
            self.test.fail(("Route turn budget exhausted", self.snapshot()))
        self.assertSurvival()
        self.recover()
        origin, map_name = self.coords(), self.map_name
        turn = self.call(self.game_map, "getTurn")
        candlekeep_timeout = self._captureCandlekeepTimeout()
        self._captureHuntMovement(origin, origin)
        adapter = self._hunt_adapter
        recovery = getattr(adapter, "recover_before_map_turn", None)
        if recovery:
            recovery()
        beforeAmbientCaveTurn(self)
        city_dialogs = self.map_name == "baldursGate" and self.case.isolated_gui
        gui = self.call(self.game, "getGui") if city_dialogs or self.case.collect_combat_loot else None
        if gui is None:
            self.call(self.game_map, "move")
        else:
            self._movePresentedTurn(gui, city_dialogs=city_dialogs)
        self.pump()
        self._captureHuntMovement(origin, self.coords())
        self.turns += 1
        if self.map_name == map_name:
            self.test.assertEqual(turn + 1, self.call(self.game_map, "getTurn"))
            arrival = self.coords()
            if not self._witnessCandlekeepTimeout(candlekeep_timeout, origin, arrival):
                self._validateMovement(origin, arrival)
        afterAmbientCaveTurn(self)
        self.assertSurvival()

    def waitTurns(self, limit, predicate):
        for _ in range(limit):
            if predicate():
                return
            self.tick()
        if not predicate():
            self.test.fail(("Turn budget exhausted", limit, self.snapshot()))

    def _captureHuntMovement(self, origin, destination):
        if self.map_name != "nouraajd":
            return
        if self._hunt_adapter is not None:
            self._hunt_adapter.game_map, self._hunt_adapter.player = self.game_map, self.player
        capture = getattr(self._hunt_adapter, "capture_before_move", None)
        if capture:
            capture(origin, destination)

    def _traversedTarget(self, origin, target, arrival):
        if origin == arrival or not self._hasNavigationEdge(target, arrival):
            return False
        # A wrapped neighbor can still be one step short of the portal entrance.
        adjacent = origin[2] == target[2] and sum(abs(a - b) for a, b in zip(origin, target)) <= 1
        return adjacent or self._hasNavigationEdge(origin, target)

    def _hasNavigationEdge(self, source, target):
        if source[2] == target[2] and sum(abs(a - b) for a, b in zip(source, target)) <= 1:
            return False
        neighbors = self.call(self.game_map, "getNavigationNeighbors", self._coordinateHandle(source))
        return tuple(target) in {tuple(coords) for coords in neighbors}

    def _coordinateHandle(self, coords):
        # This detached point is only an argument carrier; it is never inserted into the world.
        if self._coordinate_point is None:
            self._coordinate_point = self.call(self.game, "createObject", "CMapObject")
        point = self._coordinate_point
        for axis, value in zip("xyz", coords):
            self._rawCall(point, "setNumericProperty", "pos" + axis, value)
        result = self.call(point, "getCoords")
        self._coordinate_values[result["__handle__"]] = tuple(coords)
        return result

    def navigateCoords(self, coords, *, limit=None):
        target = tuple(coords)
        initial_distance = sum(abs(a - b) for a, b in zip(self.coords(), target))
        budget = limit or max(128, 4 * initial_distance + 128)
        controller = self.call(self.player, "getController")
        self.call(controller, "setTarget", self.player, self._coordinateHandle(target))
        unchanged = 0
        for _ in range(budget):
            if self.coords() == target:
                return
            before, world = self.coords(), self.map_name
            self.tick()
            arrival = self.coords()
            if arrival != before:
                self.steps += 1
            if self.map_name != world:
                return
            if arrival == target:
                return
            if self._traversedTarget(before, target, arrival):
                return
            unchanged = unchanged + 1 if arrival == before else 0
            if unchanged >= 24:
                self.test.fail(("Native navigation stalled", target, self.snapshot()))
            if unchanged:
                # Native combat restores the origin and interrupts the controller's path.
                controller = self.call(self.player, "getController")
                self.call(controller, "setTarget", self.player, self._coordinateHandle(target))
        self.test.fail(("Native route budget exhausted", target, budget, self.snapshot()))

    def navigateTo(self, name, adjacent=False, *, after_tick=None, can_depart=None, allowed_cells=None):
        if allowed_cells is not None:
            from tests.castle_walkthrough import TransitRoutes, shortestRoute

            allowed_cells = frozenset(tuple(point) for point in allowed_cells)
            self.test.assertIn(self.coords(), allowed_cells, "Authored approach starts outside its allowed cells")
        target = self.object(name)
        initial = self.coords(target)
        moving_npc = self.call(target, "getBoolProperty", "npc") is True
        entry_identity = None
        if moving_npc and not adjacent and self.trace_path is not None:
            self.assertNativeCombatOutcomes()
            entry_identity = (self._nativeObjectIdentity(target), self._nativeObjectIdentity(self.player))
        entry_seq, entry_handle = self._combat_trace_seq, target["__handle__"]
        budget = max(128, 4 * sum(abs(a - b) for a, b in zip(self.coords(), initial)) + 128)
        unchanged = 0
        committed = None
        departure_origin = departure_target = None
        overlap_hold = None
        for _ in range(budget):
            holding_overlap = False
            target = self.object(name, required=False)
            if target is None:
                return
            if moving_npc and not adjacent and target["__handle__"] != entry_handle:
                self.test.fail(("NPC identity changed during authored approach", name, self.snapshot()))
            if departure_origin is not None and self.coords() != departure_origin:
                departure_origin = departure_target = committed = None
            if overlap_hold is not None and self.coords() != overlap_hold:
                overlap_hold = None
            destination = self.coords(target)
            distance = sum(abs(a - b) for a, b in zip(self.coords(), destination))
            if distance <= int(adjacent):
                if moving_npc and not adjacent:
                    if entry_identity is not None:
                        entry = self._playerEntryForTarget(entry_identity, after_seq=entry_seq)
                        if entry is not None:
                            self._rememberNpcContact(target, entry_identity, entry)
                            return
                        if self._continuedNpcContact(target, entry_identity):
                            return
                    else:
                        self.test.fail(("NPC overlap lacks a completed player entry", name, self.snapshot()))
                    if departure_origin is None:
                        if overlap_hold != self.coords():
                            # Hold once so an NPC moving later in this turn can leave.
                            overlap_hold = self.coords()
                            controller = self.call(self.player, "getController")
                            self.call(controller, "setTarget", self.player, self._coordinateHandle(overlap_hold))
                            committed, holding_overlap = overlap_hold, True
                        else:
                            # A stationary NPC still requires native departure followed by a player entry.
                            departure_origin = self.coords()
                            committed = None
                else:
                    return
            if departure_origin is not None:
                if departure_target is None or not self.canStep(departure_target):
                    neighbors = self.call(
                        self.game_map, "getNavigationNeighbors", self._coordinateHandle(departure_origin)
                    )
                    departure_target = next(
                        (
                            tuple(coords)
                            for coords in neighbors
                            if coords[2] == departure_origin[2]
                            and sum(abs(a - b) for a, b in zip(departure_origin, coords)) == 1
                            and (allowed_cells is None or tuple(coords) in allowed_cells)
                            and (can_depart is None or can_depart(tuple(coords)))
                            and self.canStep(tuple(coords))
                        ),
                        None,
                    )
                    if departure_target is None:
                        self.test.fail(("No authored NPC re-entry departure", name, self.snapshot()))
                if committed != departure_target or unchanged:
                    controller = self.call(self.player, "getController")
                    self.call(controller, "setTarget", self.player, self._coordinateHandle(departure_target))
                    committed = departure_target
            elif not holding_overlap and (
                committed is None
                or self.coords() == committed
                or unchanged
                or (moving_npc and destination != committed)
            ):
                # Follow an actual NPC's changing cell so its onEnter trigger can run.
                # Hostile pursuits finish their committed approach unless a native step was interrupted.
                controller = self.call(self.player, "getController")
                if allowed_cells is None:
                    target_coordinates = self.call(target, "getCoords")
                    self._coordinate_values[target_coordinates["__handle__"]] = destination
                    committed = destination
                else:
                    # Send only the next safe step. A moving NPC can be standing on an excluded trigger.
                    committed = self.coords()
                    if destination in allowed_cells and destination != committed:
                        route = shortestRoute(allowed_cells, TransitRoutes(), committed, destination)
                        committed = route[0][0]
                    target_coordinates = self._coordinateHandle(committed)
                self.call(controller, "setTarget", self.player, target_coordinates)
            before, world = self.coords(), self.map_name
            self.tick()
            arrival = self.coords()
            if allowed_cells is not None:
                self.test.assertEqual(world, self.map_name, "Restricted approach changed map")
                self.test.assertIn(arrival, allowed_cells, "Native movement left the authored approach cells")
            if arrival != before:
                self.steps += 1
            if self.map_name != world:
                if departure_origin is not None or overlap_hold is not None:
                    self.test.fail(("NPC re-entry departure changed map", name, self.snapshot()))
                return
            if (
                allowed_cells is None
                and not (moving_npc and not adjacent)
                and self._traversedTarget(before, committed, arrival)
            ):
                return
            entry = (
                self._playerEntryForTarget(entry_identity, after_seq=entry_seq) if entry_identity is not None else None
            )
            if entry is not None:
                current = self.object(name, required=False)
                if current is not None and current["__handle__"] == entry_handle:
                    # The native player-caused callback completed before this NPC's
                    # later move in the same CMap turn; end-of-turn overlap is unnecessary.
                    self._rememberNpcContact(current, entry_identity, entry)
                    return
            unchanged = unchanged + 1 if arrival == before else 0
            if unchanged >= 24:
                self.test.fail(("Could not approach authored object", name, self.snapshot()))
            if after_tick is not None:
                after_tick()
        self.test.fail(("Authored route budget exhausted", name, budget, self.snapshot()))

    def _nativeObjectIdentity(self, handle):
        name = self.call(handle, "getName")
        type_id = self.call(handle, "getTypeId")
        native_type = self.call(handle, "getType")
        return {"id": type_id or name or native_type, "name": name, "typeId": type_id, "type": native_type or type_id}

    def _playerEnteredTarget(self, identities, *, after_seq):
        return self._playerEntryForTarget(identities, after_seq=after_seq) is not None

    def _playerEntryForTarget(self, identities, *, after_seq):
        target_identity, player_identity = identities
        for record in reversed(self._player_entries):
            if record["seq"] <= after_seq:
                break
            if record.get("map") != self.map_name:
                continue
            if all(record["target"].get(key) == value for key, value in target_identity.items()) and all(
                record["cause"].get(key) == value for key, value in player_identity.items()
            ):
                return record
        return None

    def _rememberNpcContact(self, target, identities, entry):
        contact = tuple(entry["targetCoords"][axis] for axis in "xyz")
        self._npc_contact = None
        if self.coords() == contact and self.coords(target) == contact:
            self._npc_contact = {
                "target": target["__handle__"],
                "player": self.player["__handle__"],
                "mapHandle": self.game_map["__handle__"],
                "map": self.map_name,
                "identities": identities,
                "coords": contact,
                "seq": entry["seq"],
                "positions": {},
            }

    def _continuedNpcContact(self, target, identities):
        contact = self._npc_contact
        if contact is None or self.trace_path is None:
            return False
        if (
            contact["target"] != target["__handle__"]
            or contact["player"] != self.player["__handle__"]
            or contact["mapHandle"] != self.game_map["__handle__"]
            or contact["map"] != self.map_name
            or contact["identities"] != identities
            or self.coords() != contact["coords"]
            or self.coords(target) != contact["coords"]
        ):
            self._npc_contact = None
            return False
        try:
            records = readNewNativeTrace(self.trace_path, contact["positions"], contact["seq"])
        except (AssertionError, OSError, ValueError) as error:
            self._combat_failure = ("Native NPC contact evidence unavailable", str(error))
            self.test.fail(self._combat_failure)
        for record in records:
            actor = record.get("object")
            if record.get("map") not in (None, contact["map"]) or (
                record.get("event") == "movement"
                and isinstance(actor, dict)
                and any(all(actor.get(key) == value for key, value in identity.items()) for identity in identities)
            ):
                self._npc_contact = None
                return False
        if records:
            contact["seq"] = records[-1]["seq"]
        return True

    def step(self, coords):
        destination = tuple(coords)
        origin = self.coords()
        self.test.assertEqual(origin[2], destination[2], "Adjacent steps must remain on the same level")
        self.test.assertEqual(1, sum(abs(a - b) for a, b in zip(origin, destination)))
        controller = self.call(self.player, "getController")
        self.call(controller, "setTarget", self.player, self._coordinateHandle(destination))
        world = self.map_name
        for attempt in range(24):
            self._captureHuntMovement(origin, destination)
            self.tick()
            arrival = self.coords()
            if arrival != origin:
                self.steps += 1
            if self.map_name != world or arrival == destination or self._traversedTarget(origin, destination, arrival):
                controller = self.call(self.player, "getController")
                self.call(controller, "setTarget", self.player, self._coordinateHandle(arrival))
                return
            self.test.assertEqual(origin, arrival, "Native adjacent step left its authored target")
            if attempt < 23:
                # A native player combat restores its origin and interrupts the path.
                controller = self.call(self.player, "getController")
                self.call(controller, "setTarget", self.player, self._coordinateHandle(destination))
        self.test.fail(("Native adjacent step stalled", destination, self.snapshot()))

    def revisit(self, name):
        target = self.object(name)
        destination = self.coords(target)
        if self.coords() == destination:
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                neighbor = (destination[0] + dx, destination[1] + dy, destination[2])
                if self.call(self.game_map, "canStep", self._coordinateHandle(neighbor)):
                    self.assertNativeCombatOutcomes()
                    world, before_seq = self.map_name, self._combat_trace_seq
                    self.navigateCoords(neighbor)
                    # The opponent can attack and die during the turn spent stepping away.
                    if (
                        self.map_name == world
                        and self.trace_path is not None
                        and self.object(name, required=False) is None
                        and self.playerVictoryAgainst(world, name, after_seq=before_seq) is not None
                        and self.call(target, "isAlive") is False
                    ):
                        return
                    break
            else:
                self.test.fail(("No authored re-entry route", name, destination))
        self.navigateTo(name)

    def fight(self, name):
        actor = self.object(name)
        self.test.assertTrue(self.call(actor, "isAlive"), name)
        exp = self.call(self.player, "getNumericProperty", "exp")
        self.navigateTo(name)
        if self.object(name, required=False) is not None:
            self.test.fail(("Enemy survived", name, self.snapshot()))
        self.test.assertFalse(self.call(actor, "isAlive"), "Despawn is not a combat victory")
        self.test.assertGreater(self.call(self.player, "getNumericProperty", "exp"), exp)
        self.combats += 1

    def condition(self, dialog_id, condition):
        dialog = self.call(self.game, "createObject", dialog_id)
        return self.call(dialog, "invokeCondition", condition)

    def _dialogStates(self, dialog_id):
        definitions = mapDefinitions(self.map_name)

        def expand(value):
            if isinstance(value, list):
                return [expand(item) for item in value]
            if not isinstance(value, dict):
                return value
            if "ref" in value:
                identity = value["ref"]
                parent = resolveDefinition(definitions, identity)
                value = {
                    **parent,
                    **value,
                    "properties": {**parent.get("properties", {}), **value.get("properties", {})},
                }
                value.pop("ref", None)
            return {key: expand(item) for key, item in value.items()}

        definition = expand(resolveDefinition(definitions, dialog_id))
        return {
            state["properties"]["stateId"]: state["properties"] for state in definition["properties"].get("states", [])
        }

    def choose(self, dialog_id, action, condition=None, *, option_number=None, state_id=None):
        dialog = self.call(self.game, "createObject", dialog_id)
        states = self._dialogStates(dialog_id)
        start = self._dialog_positions.get((self.map_name, dialog_id), "ENTRY")
        queue, visited = deque(["ENTRY" if start == "EXIT" else start]), set()
        while queue:
            current = queue.popleft()
            if current in visited or current == "EXIT":
                continue
            visited.add(current)
            state = states.get(current)
            self.test.assertIsNotNone(state, (dialog_id, current))
            for option in sorted(state.get("options", []), key=lambda value: value["properties"].get("number", 0)):
                value = option["properties"]
                gate = value.get("condition", "")
                visible = not gate or self.call(dialog, "invokeCondition", gate)
                matches = (
                    value.get("action", "") == action
                    and (condition is None or gate == condition)
                    and (option_number is None or value.get("number") == option_number)
                    and (state_id is None or current == state_id)
                )
                if matches:
                    self.test.assertTrue(visible, ("Authored option is unavailable", dialog_id, current, value))
                    if action:
                        self.call(dialog, "invokeAction", action)
                    destination = value.get("nextStateId", "EXIT")
                    if value.get("afterCondition") and self.call(dialog, "invokeCondition", value["afterCondition"]):
                        destination = value.get("afterStateId", destination)
                    self._dialog_positions[(self.map_name, dialog_id)] = destination
                    self.record(
                        {
                            "choice": dialog_id,
                            "state": current,
                            "option": value.get("number"),
                            "action": action,
                            "next": value.get("nextStateId"),
                        },
                        replay=True,
                    )
                    self.pump()
                    return value
                if visible and not value.get("action"):
                    destination = value.get("nextStateId", "EXIT")
                    after_condition = value.get("afterCondition", "")
                    if after_condition:
                        if self.call(dialog, "invokeCondition", after_condition):
                            destination = value.get("afterStateId", destination)
                    queue.append(destination)
        self.test.fail(("No reachable authored dialog option", self.map_name, dialog_id, action, condition, state_id))

    def select(self, dialog_id, state_id, option_number):
        states = self._dialogStates(dialog_id)
        options = [
            value["properties"]
            for value in states[state_id].get("options", [])
            if value["properties"].get("number") == option_number
        ]
        self.test.assertEqual(1, len(options))
        return self.choose(dialog_id, options[0].get("action", ""), option_number=option_number, state_id=state_id)

    def check(self, branch_id, condition, **evidence):
        self.test.assertIn(branch_id, self.case.branches, "Route credited an undeclared branch")
        if not condition:
            self.test.fail((branch_id, evidence, self.snapshot()))
        self.branches[branch_id] = {"state": self.snapshot(), "evidence": evidence}

    def saveAndReload(self, label):
        self.assertSurvival()
        journals = verifyJournals(self)
        initial = self.properties(self.player)
        turn, map_id = self.call(self.game_map, "getTurn"), self.map_name
        slot = self._slot(label)
        self.test.assertTrue(self.engine("CMapLoader.saveWithResult", self.game_map, slot))
        # Saving captures journals. Compare the resulting persisted state, while also
        # checking that this capture did not change the hero's resources or equipment.
        self.test.assertEqual(journals, verifyJournals(self), "Saving changed the observed journal text")
        before = self.properties(self.player)
        campaign_before = campaignCheckpointState(self, before)
        for key in ("hp", "mana", "gold", "exp", "level", "reputation", "items", "equipped"):
            self.test.assertEqual(
                canonicalNativeState(initial.get(key), key), canonicalNativeState(before.get(key), key), key
            )
        # Release the retired roster before the replacement game needs a handle, even at capacity.
        if self._map_scan_handles:
            self.harness._mcp_tool(self.session, "engine_release_handles", {"handles": sorted(self._map_scan_handles)})
            self._map_scan_handles.clear()
        self.game_map = self.player = None
        self.game = self.engine("CGameLoader.loadGame")
        self.engine("CGameLoader.loadSavedGame", self.game, slot)
        self.refresh()
        self.test.assertEqual(map_id, self.map_name)
        self.test.assertEqual(turn, self.call(self.game_map, "getTurn"))
        after = self.properties(self.player)
        self.test.assertEqual(campaign_before, campaignCheckpointState(self, after), "Native campaign checkpoint state")
        for key in ("hp", "mana", "gold", "exp", "level", "reputation", "posx", "posy", "posz", "raceId"):
            self.test.assertEqual(before.get(key), after.get(key), key)
        for key in set(before) | set(after):
            if key in CAMPAIGN_STRING_PROPERTIES or key == "campaign_finished" or key.startswith("campaign_var_"):
                continue
            if key.startswith(("campaign_", "questJournal")) or key in {
                "items",
                "equipped",
                "quests",
                "completedQuests",
            }:
                self.test.assertEqual(
                    canonicalNativeState(before.get(key), key), canonicalNativeState(after.get(key), key), key
                )
        self.pump()
        self.test.assertEqual(journals, verifyJournals(self), "Reload changed the observed journal text")

    def buyAt(self, market_object, item_type, count=1):
        self.navigateTo(market_object)
        market = self.call(self.object(market_object), "getObjectProperty", "market")
        self.test.assertIsNotNone(market)
        for _ in range(count):
            candidates = [item for item in self.call(market, "getItems") if self.call(item, "getTypeId") == item_type]
            self.test.assertTrue(candidates, ("Finite authored stock exhausted", item_type))
            item = min(candidates, key=lambda entry: self.call(entry, "getName"))
            price, gold = self.call(market, "getSellCost", item), self.gold()
            self.test.assertGreaterEqual(gold, price, "Earned funds are insufficient")
            self.test.assertTrue(self.call(market, "sellItem", self.player, item))
            self.test.assertEqual(gold - price, self.gold())
            self.test.assertIn(
                item["__handle__"], {entry["__handle__"] for entry in self.call(self.player, "getItems")}
            )

    def sellAt(self, market_object, item):
        self.navigateTo(market_object)
        self.test.assertIn(item["__handle__"], {entry["__handle__"] for entry in self.call(self.player, "getItems")})
        market = self.call(self.object(market_object), "getObjectProperty", "market")
        price, gold = self.call(market, "getBuyCost", item), self.gold()
        self.call(market, "buyItem", self.player, item)
        self.test.assertEqual(gold + price, self.gold())
        self.test.assertNotIn(item["__handle__"], {entry["__handle__"] for entry in self.call(self.player, "getItems")})

    def craft(self, station, recipe):
        self.navigateTo(station)
        result = self.engine("craftRecipe", self.game, self.object(station), recipe)
        self.pump()
        return result

    def restAtTown(self, name):
        self.navigateTo(name)
        dialog = self.call(self.game, "createObject", "CastleTownRestDialog")
        self.test.assertTrue(self.call(dialog, "configureTown", self.object(name)))
        available = self.call(dialog, "invokeCondition", "canRest")
        gold, hp = self.gold(), self.call(self.player, "getHp")
        self.call(dialog, "invokeAction", "rest")
        self.pump()
        self.test.assertEqual(gold - (10 if available else 0), self.gold())
        self.test.assertEqual(self.call(self.player, "getHpMax") if available else hp, self.call(self.player, "getHp"))
        return available

    def tradeRequests(self):
        self.test.assertIsNotNone(self.trace_path, "The actual callback trade trace is required")
        self.assertNativeCombatOutcomes()
        return list(self._trade_requests)

    def latestPlayerVictory(self, map_name):
        """Expose only the latest validated actual-player victory; consumers track its sequence once."""
        self.test.assertIsNotNone(self.trace_path, "The actual native combat trace is required")
        self.assertNativeCombatOutcomes()
        self.test.assertIsNotNone(self.player)
        return self._player_victories.get((map_name, self.call(self.player, "getName")))

    def playerVictoryAgainst(self, map_name, opponent_name, *, after_seq=0):
        """Find a recent validated actual-player victory, including incidental native encounters."""
        self.test.assertIsNotNone(self.trace_path, "The actual native combat trace is required")
        self.assertNativeCombatOutcomes()
        self.test.assertIsNotNone(self.player)
        player_name = self.call(self.player, "getName")
        for record in reversed(self._player_victory_history):
            if record.get("map") != map_name or record["seq"] <= after_seq:
                continue
            if record["survivor"]["name"] != player_name:
                continue
            participants = [record.get("attacker"), *record.get("opponents", ())]
            if any(
                isinstance(actor, dict) and actor.get("isPlayer") is False and actor.get("name") == opponent_name
                for actor in participants
            ):
                return record
        return None

    def beginCampaignBroodWitness(self):
        if self.case.id not in ("nouraajd_campaign_good", "nouraajd_campaign_bad"):
            return
        self.assertNativeCombatOutcomes()
        self.test.assertIsNotNone(self.trace_path, "Campaign source death requires the current native trace")
        self.test.assertIs(type(self._combat_trace_seq), int)
        self.test.assertGreater(self._combat_trace_seq, 0)
        state = self.campaignHuntRegistry()
        self.test.assertNotEqual(
            "dead", state["slots"]["brood"]["status"], "Brood was dead before campaign observation"
        )
        self._campaign_brood_witness = {
            "map": self.game_map["__handle__"],
            "player": self.player["__handle__"],
            "playerName": self.call(self.player, "getName"),
            "epoch": self.call(self.game, "getMapBindingEpoch"),
            "armSeq": self._combat_trace_seq,
            "armTurn": self.call(self.game_map, "getTurn"),
            "armExp": self.call(self.player, "getNumericProperty", "exp"),
            "defeat": self.call(self.player, "getStringProperty", "uiDefeatReceipt"),
            "before": state,
            "pumps": 0,
            "transition": None,
            "proof": None,
            "alphaSeq": None,
            "recovered": False,
            "closed": False,
        }
        for key in ("epoch", "armTurn", "armExp"):
            self.test.assertIs(type(self._campaign_brood_witness[key]), int)
            self.test.assertGreaterEqual(self._campaign_brood_witness[key], 0)

    def campaignHuntRegistry(self):
        self.test.assertEqual("nouraajd", self.map_name)
        raw = self.string("octobogzHuntRegistry")
        self.test.assertTrue(
            raw.startswith("octobogzHunt.v1:"), "Campaign hunt registry is missing its source envelope"
        )
        try:
            state = json.loads(raw.removeprefix("octobogzHunt.v1:"))
        except ValueError as error:
            self.test.fail(("Malformed source-owned campaign registry", str(error)))
        self.test.assertIsInstance(state, dict)
        self.test.assertIs(type(state.get("version")), int)
        self.test.assertEqual(1, state["version"])
        self.test.assertIn(state.get("stage"), ("dormant", "scout", "brood", "cleared"))
        self.test.assertIsInstance(state.get("slots"), dict)
        self.test.assertEqual({"scout", "brood", "alpha"}, set(state["slots"]))
        for slot, name in (("scout", "octobogzScout"), ("brood", "octobogzShadowBrood"), ("alpha", "octobogzAlpha")):
            record = state["slots"][slot]
            self.test.assertIsInstance(record, dict)
            self.test.assertEqual(name, record.get("name"), "Campaign hunt cohort changed")
            self.test.assertIn(record.get("status"), ("pending", "living", "dead"))
        self.test.assertEqual(
            state["stage"] == "cleared", all(record["status"] == "dead" for record in state["slots"].values())
        )
        return state

    def observeCampaignBroodWitness(self, *, after_pump=False):
        witness = getattr(self, "_campaign_brood_witness", None)
        if witness is None or witness["closed"]:
            return
        adapter = self._hunt_adapter
        if after_pump:
            witness["pumps"] += 1
            if witness["proof"] is not None or (adapter is not None and "brood" in adapter.hunt_actors):
                return
            if not any(
                record.get("map") == "nouraajd"
                and record["seq"] > witness["armSeq"]
                and any(
                    isinstance(actor, dict) and actor.get("name") == "octobogzShadowBrood"
                    for actor in [record.get("attacker"), *record.get("opponents", ())]
                )
                for record in self._player_victory_history
            ):
                return
        self.test.assertEqual(witness["map"], self.game_map["__handle__"], "Campaign hunt map binding changed")
        self.test.assertEqual(witness["player"], self.player["__handle__"], "Campaign hunt player binding changed")
        epoch = self.call(self.game, "getMapBindingEpoch")
        self.test.assertIs(type(epoch), int)
        self.test.assertEqual(witness["epoch"], epoch, "Campaign hunt epoch changed")
        self.test.assertEqual(witness["playerName"], self.call(self.player, "getName"))
        self.test.assertEqual(witness["defeat"], self.call(self.player, "getStringProperty", "uiDefeatReceipt"))
        self.test.assertTrue(
            self.call(self.player, "isAlive"), "A defeated player cannot earn a campaign death witness"
        )
        state = self.campaignHuntRegistry()
        record = state["slots"]["brood"]
        if witness["proof"] is not None:
            self.test.assertEqual(witness["transition"]["record"], record, "Confirmed source death receipt changed")
            self.test.assertIsNone(self.object(record["name"], required=False))
            return
        if record["status"] != "dead":
            witness["before"] = state
            return
        if witness["transition"] is None:
            self.test.assertGreater(witness["pumps"], 0, "Source death requires an observed native pump boundary")
            self.test.assertIn(witness["before"]["slots"]["brood"]["status"], ("pending", "living"))
            self.test.assertEqual("dead", state["slots"]["scout"]["status"])
            self.test.assertIn(state["stage"], ("brood", "cleared"))
            recovery = record.get("recovery")
            self.test.assertIsInstance(recovery, dict, "Dead source slot has no positive living snapshot")
            self.test.assertEqual(
                {
                    "hp",
                    "mana",
                    "level",
                    "exp",
                    "phase",
                    "octobogzPulseUsed",
                    "octobogzPulseEffectApplied",
                    "enemyRoleUsed",
                    "enemyRoleEffectApplied",
                },
                set(recovery),
            )
            for key, minimum in (("hp", 1), ("mana", 0), ("level", 1), ("exp", 0)):
                self.test.assertIs(type(recovery[key]), int, "Invalid source recovery " + key)
                self.test.assertGreaterEqual(recovery[key], minimum)
            self.test.assertIn(recovery["phase"], ("predator", "charged", "spent"))
            for key in ("octobogzPulseUsed", "octobogzPulseEffectApplied", "enemyRoleUsed", "enemyRoleEffectApplied"):
                self.test.assertIs(type(recovery[key]), bool, "Invalid source recovery " + key)
            self.test.assertIsNone(self.object(record["name"], required=False))
            turn = self.call(self.game_map, "getTurn")
            self.test.assertGreaterEqual(turn, witness["armTurn"])
            witness["transition"] = {
                "before": witness["before"],
                "record": record,
                "turn": turn,
                "pumps": witness["pumps"],
            }
        self.test.assertEqual(witness["transition"]["record"], record, "Observed source death receipt changed")
        victory = self.playerVictoryAgainst("nouraajd", record["name"], after_seq=witness["armSeq"])
        if victory is None:
            return
        player_name = witness["playerName"]

        def actualPlayer(actor):
            return isinstance(actor, dict) and actor.get("isPlayer") is True and actor.get("name") == player_name

        def actualBrood(actor):
            return (
                isinstance(actor, dict)
                and actor.get("isPlayer") is False
                and actor.get("name") == record["name"]
                and actor.get("typeId") == "OctoBogz"
            )

        self.test.assertIs(type(victory.get("seq")), int)
        self.test.assertGreater(victory["seq"], witness["armSeq"])
        self.test.assertEqual("combat_finished", victory.get("event"))
        self.test.assertEqual("nouraajd", victory.get("map"))
        self.test.assertTrue(actualPlayer(victory.get("survivor")))
        self.test.assertIs(type(victory.get("outcome")), int)
        self.test.assertTrue(
            (
                victory["outcome"] == 1
                and actualPlayer(victory.get("attacker"))
                and any(actualBrood(actor) for actor in victory.get("opponents", ()))
            )
            or (
                victory["outcome"] == 2
                and actualBrood(victory.get("attacker"))
                and any(actualPlayer(actor) for actor in victory.get("opponents", ()))
            ),
            "Source death requires the exact resolved native player victory",
        )
        experience = self.call(self.player, "getNumericProperty", "exp")
        self.test.assertGreater(experience, witness["armExp"], "The real campaign encounter must grant experience")
        witness["proof"] = {
            "kind": "sourceRegistryAndNativeVictory",
            "directActorHandleObserved": False,
            "slot": "brood",
            "name": record["name"],
            "mapHandle": witness["map"],
            "playerHandle": witness["player"],
            "armSeq": witness["armSeq"],
            "armTurn": witness["armTurn"],
            "transition": witness["transition"],
            "combat": victory,
            "experienceBefore": witness["armExp"],
            "experienceAfter": experience,
        }
        self.record({"campaignHuntDeathWitness": witness["proof"]}, replay=True)

    def assertCampaignBroodDefeated(self, adapter):
        self.observeCampaignBroodWitness()
        witness = getattr(self, "_campaign_brood_witness", None)
        self.test.assertIsNotNone(witness, "Campaign Brood witness was not armed before the encounter")
        self.test.assertFalse(witness["closed"], "Campaign Brood witness is already closed")
        self.test.assertIsNotNone(
            witness["proof"],
            "Missing campaign Brood proof: require same-run positive source death transition and fresh native victory",
        )
        adapter.confirmed_dead.add("brood")

    def hunt(self, method, *args):
        from tests.test_octobogz_mcp import OctobogzMcpWalkthroughTest

        if self._hunt_adapter is None:
            driver = self

            class Adapter(OctobogzMcpWalkthroughTest):
                def assertSlotDefeated(self, slot):
                    if (
                        slot == "brood"
                        and slot not in self.hunt_actors
                        and getattr(driver, "_campaign_brood_witness", None)
                    ):
                        driver.assertCampaignBroodDefeated(self)
                        return
                    return super().assertSlotDefeated(slot)

                def captureAlphaApproachRecovery(self):
                    result = super().captureAlphaApproachRecovery()
                    witness = getattr(driver, "_campaign_brood_witness", None)
                    if result is None and witness is not None and witness["proof"] is None:
                        witness["alphaSeq"] = driver._combat_trace_seq
                    return result

                def recoverIncidentalBroodBeforeMapTurn(self):
                    if getattr(self, "_alpha_approach_recovery", None) is not None:
                        return super().recoverIncidentalBroodBeforeMapTurn()
                    witness = getattr(driver, "_campaign_brood_witness", None)
                    if (
                        witness is None
                        or witness["alphaSeq"] is None
                        or witness["proof"] is None
                        or witness["recovered"]
                    ):
                        return
                    if witness["proof"]["combat"]["seq"] <= witness["alphaSeq"]:
                        return
                    driver.assertCampaignBroodDefeated(self)
                    self.recoverBeforeRoadDeparture(target_percent=100)
                    self.assertGreaterEqual(self.call(self.player, "getHp"), self.call(self.player, "getHpMax"))
                    witness["recovered"] = True
                    driver.record(
                        {"campaignIncidentalBroodOwnedRecovery": witness["proof"]["combat"]["seq"]}, replay=True
                    )

                def call(self, handle, method, *values):
                    return driver.call(handle, method, *values)

                def engine(self, name, *values):
                    return driver.engine(name, *values)

                def pump(self):
                    driver.pump()

                def nativeHuntTracePath(self):
                    driver.test.assertIsNotNone(driver.trace_path, "The hunt requires its matrix native trace")
                    return driver.trace_path

                def requireOriginalMainQuestReward(self):
                    driver.assertNativeCombatOutcomes()
                    return requireMainQuestReward(driver, driver.call(driver.player, "getName"))

                def advanceQuestEvaluationTurn(self):
                    driver.tick()

                def coords(self, handle=None):
                    return driver.coords(handle)

                def refresh(self):
                    driver.refresh()
                    self.game_map, self.player = driver.game_map, driver.player

                def action(self, dialog, action):
                    return driver.choose(driver.call(dialog, "getTypeId"), action)

                def step(self, coords):
                    driver.step(coords)
                    self.movement_steps += 1
                    return driver.coords()

                def walkCoords(self, coords):
                    driver.navigateCoords(coords)

                def walkTo(self, name, *, allow_removed=False):
                    if getattr(self, "recover_before_map_turn", None):
                        # Keep the bounded authored approach and recovery between completed turns.
                        # Each adjacent step still lets the native controller and every actor act.
                        from tests.narrative_walkthrough import authoredRegion

                        self.walkable = authoredRegion("nouraajd")[1]
                        return self.walkRoute(name, allow_removed=allow_removed)
                    if allow_removed and driver.object(name, required=False) is None:
                        return
                    driver.navigateTo(name)

            self._hunt_adapter = Adapter(methodName="runTest")
            self._hunt_adapter.movement_steps = 0
            self._hunt_adapter.hunt_actors, self._hunt_adapter.confirmed_dead = {}, set()
            self._hunt_adapter.capture_before_move = None
            self._hunt_adapter.phase_observations = []
            self._hunt_adapter.manual_phase_observations = []
            self._hunt_adapter.native_log_path = self.build_dir / "branch-native-disabled.log"
            self._hunt_adapter.harness, self._hunt_adapter.session = self.harness, self.session
            self._hunt_adapter.process = self.session["proc"]
            self._hunt_adapter.resetMcpProfile(self.class_id)
        adapter = self._hunt_adapter
        adapter.game, adapter.game_map, adapter.player = self.game, self.game_map, self.player
        adapter.build_dir = self.build_dir
        allowed = {
            "collectAuthoredRetreatScroll",
            "prepareThroughRolf",
            "prepareThroughCatacombs",
            "prepareHealingStockAtAuthoredMarket",
            "recoverOnAuthoredRoad",
            "recoverOnRoadPair",
            "enterHunt",
            "defeat",
            "retreatWithOwnedAuthoredScroll",
            "recoverBeforeRemainingBrood",
            "finishOriginalMainQuest",
            "trackLivingHuntActors",
        }
        self.test.assertIn(method, allowed)
        if method == "enterHunt":
            self.beginCampaignBroodWitness()
        result = getattr(adapter, method)(*args)
        witness = getattr(self, "_campaign_brood_witness", None)
        if method == "defeat" and args == ("brood",) and witness is not None:
            witness["closed"] = True
        return result

    def prepareNouraajd(self):
        self.hunt("prepareThroughRolf")
        self.hunt("prepareThroughCatacombs")
        self.hunt("prepareHealingStockAtAuthoredMarket")

    def finish(self):
        self.assertSurvival()
        if self.trace_path is not None and self._combat_trace_seq == 0:
            self._combat_failure = ("No observed native trace records", str(self.trace_path))
            self.test.fail(self._combat_failure)
        verifyJournals(self)
        self.test.assertEqual(set(self.case.branches), set(self.branches), "Unvisited authored branches")

    def receipt(self):
        return {
            "case": self.case.id,
            "class": self.class_id,
            "race": self.race_id,
            "seed": self.seed,
            "branches": self.branches,
            "steps": self.steps,
            "turns": self.turns,
            "combats": self.combats,
            "actions": list(self.actions),
            "initialReputation": self.case.initial_reputation,
            "isolatedGui": self.case.isolated_gui,
            "journals": getattr(self, "_journal_observations", []),
        }

    def cleanup(self):
        for path in self._save_paths:
            path.unlink(missing_ok=True)

    def _chooseUiRow(self, gui, nested, selected_id):
        self.test.assertFalse(self.call(nested, "hasChoice"), "The real choice must remain unconfirmed")
        self.call(nested, "keyboardEvent", gui, 768, 1073741898)  # Home highlights the first actual row.
        seen = set()
        for _ in range(256):
            highlighted = self.call(nested, "getSelectedId")
            if highlighted == selected_id:
                break
            self.test.assertNotIn(highlighted, seen, ("Requested item is absent from the native chooser", selected_id))
            seen.add(highlighted)
            self.call(nested, "keyboardEvent", gui, 768, 1073741905)
        else:
            self.test.fail(("Native choice row budget exhausted", selected_id))
        self.call(nested, "keyboardEvent", gui, 768, 13)
        self.pump()
        self.test.assertTrue(self.call(nested, "hasChoice"), "Native confirmation did not settle the chooser")
        self.test.assertIsNone(self.call(nested, "getParent"), "Confirmed chooser remained attached")
        return highlighted

    def _cancelUiChoice(self, gui, nested, forbidden_choice_ids):
        self.test.assertFalse(self.call(nested, "hasChoice"), "The real choice must remain unconfirmed")
        self.call(nested, "keyboardEvent", gui, 768, 1073741898)
        choices = []
        for _ in range(257):
            highlighted = self.call(nested, "getSelectedId")
            self.test.assertTrue(highlighted, "Native chooser has no navigable row")
            if highlighted in choices:
                self.test.assertIn(highlighted, (choices[0], choices[-1]), "Unexpected native chooser cycle")
                break
            self.test.assertLess(len(choices), 256, "Native chooser enumeration budget exhausted")
            self.test.assertNotIn(highlighted, forbidden_choice_ids, "Forbidden native chooser row")
            choices.append(highlighted)
            self.call(nested, "keyboardEvent", gui, 768, 1073741905)
        else:
            self.test.fail("Native chooser enumeration budget exhausted")
        self.call(nested, "keyboardEvent", gui, 768, 1073741901)
        self.test.assertEqual(choices[-1], self.call(nested, "getSelectedId"), "Native chooser end was not inspected")
        self.test.assertFalse(self.call(nested, "hasChoice"), "Inspecting rows must not confirm a choice")
        self.call(nested, "keyboardEvent", gui, 768, 27)
        self.pump()
        self.test.assertTrue(self.call(nested, "hasChoice"), "Native cancellation did not settle the chooser")
        self.test.assertIsNone(self.call(nested, "getParent"), "Cancelled chooser remained attached")
        return {"kind": "nativeChoiceCancelled", "choiceIds": choices, "selectedId": "", "cancelled": True}

    def _chooseUiDialogue(
        self, gui, choices, *, source_panel, dialog_ids=None, cancel_after_choices=False, forbidden_choice_ids=()
    ):
        """Drive a finite modal chain; dismiss only explicitly planned nested source dialogs."""
        expected, used, panels = tuple(choices), [], []
        expected_dialogs = tuple(dialog_ids or ())
        dismissed_dialogs = []
        cancelled, cancelled_ids = False, []

        def currentPanels():
            children = self.call(gui, "getChildren")
            self.test.assertIn(source_panel, children, "The retained source dialog disappeared during its callback")
            dialogs = [
                child
                for child in children
                if child != source_panel and self.call(child, "getType") == "CGameDialogPanel"
            ]
            self.test.assertLessEqual(len(dialogs), 1, "Unexpected extra nested native dialogs")
            reader = self.nativePanel("CGameCampaignPanel", required=False)
            chooser = self.nativePanel("CGameCampaignBrowserPanel", required=False)
            self.test.assertLessEqual(
                sum(value is not None for value in (reader, chooser)) + len(dialogs),
                1,
                "Ambiguous native dialogue panels",
            )
            return reader, chooser, dialogs[0] if dialogs else None

        for _ in range(128):
            reader, chooser, nested_dialog = currentPanels()
            if dialog_ids is not None and not expected and not expected_dialogs:
                self.test.assertEqual(
                    (None, None, None),
                    (reader, chooser, nested_dialog),
                    "Unexpected modal during explicitly empty dialogue",
                )
            if reader is not None:
                title, body = self.call(reader, "getTitle"), self.call(reader, "getBody")
                self.test.assertTrue(title and body, "The authored native dialogue reader must contain text")
                self.test.assertFalse(self.call(reader, "isDismissed"))
                self.call(reader, "keyboardEvent", gui, 768, 13)
                self.pump()
                self.test.assertTrue(self.call(reader, "isDismissed"))
                self.test.assertIsNone(self.call(reader, "getParent"), "Dismissed dialogue reader remained attached")
                panels.append({"kind": "nativeReader", "title": title, "body": body})
            elif chooser is not None:
                self.test.assertFalse(cancelled, "A cancelled dialogue produced another chooser")
                if cancel_after_choices and len(used) == len(expected):
                    cancellation = self._cancelUiChoice(gui, chooser, forbidden_choice_ids)
                    cancelled, cancelled_ids = True, cancellation["choiceIds"]
                    panels.append(cancellation)
                else:
                    self.test.assertLess(
                        len(used), len(expected), "Unexpected native dialogue choice after planned answers"
                    )
                    selected = self._chooseUiRow(gui, chooser, expected[len(used)])
                    used.append(selected)
                    panels.append({"kind": "nativeChoice", "selectedId": selected})
            elif nested_dialog is not None:
                self.test.assertIsNotNone(dialog_ids, "Nested native dialog needs an explicit dismissal plan")
                self.test.assertLess(
                    len(dismissed_dialogs),
                    len(expected_dialogs),
                    "Unexpected nested native dialog after planned dismissals",
                )
                dialog = self.call(nested_dialog, "getObjectProperty", "dialog")
                self.test.assertIsNotNone(dialog, "Nested native dialog has no source object")
                dialog_id = self.call(dialog, "getTypeId")
                self.test.assertEqual(expected_dialogs[len(dismissed_dialogs)], dialog_id)
                self.call(nested_dialog, "keyboardEvent", gui, 768, 27)
                self.pump()
                self.test.assertIsNone(
                    self.call(nested_dialog, "getParent"), "Dismissed nested dialog remained attached"
                )
                self.test.assertNotIn(nested_dialog, self.call(gui, "getChildren"))
                self.test.assertIn(
                    source_panel, self.call(gui, "getChildren"), "Nested dismissal also closed its source"
                )
                dismissed_dialogs.append(dialog_id)
                panels.append({"kind": "nativeDialogDismissed", "dialog": dialog_id})
            else:
                break
        else:
            self.test.assertEqual((None, None, None), currentPanels(), "Native dialogue panel budget exhausted")
        self.test.assertEqual(expected, tuple(used), "The native dialogue did not present all planned answers")
        self.test.assertEqual(
            expected_dialogs, tuple(dismissed_dialogs), "The native dialogue did not present planned dialogs"
        )
        self.test.assertEqual((None, None, None), currentPanels(), "Unexpected native dialogue remains open")
        if dialog_ids is None:
            self.test.assertTrue(panels, "The authored callback did not present a native dialogue")
        witness = {"kind": "nativeDialogue", "selectedIds": used, "panels": panels}
        if cancel_after_choices:
            self.test.assertTrue(cancelled, "The native dialogue never reached its planned cancellation chooser")
            witness.update(cancelled=True, cancelledChoiceIds=cancelled_ids)
        return witness

    def stringProperties(self, handles, property_name):
        """Read every live handle using bounded ordinary JSON-RPC requests, preserving input order."""
        self.test.assertIsInstance(handles, (tuple, list))
        self.test.assertLessEqual(len(handles), 10000, "String-property read exceeds the MCP handle budget")
        self.test.assertTrue(isinstance(property_name, str) and property_name, "Expected a nonempty string property")
        self.test.assertTrue(
            all(
                isinstance(handle, dict) and isinstance(handle.get("__handle__"), str) and handle["__handle__"]
                for handle in handles
            ),
            "Expected live MCP object handles",
        )
        identities = [handle["__handle__"] for handle in handles]
        self.test.assertEqual(len(identities), len(set(identities)), "Repeated object handles in property read")
        values = []
        for offset in range(0, len(identities), 128):
            chunk = identities[offset : offset + 128]
            first_id = self.session["next_request_id"]
            self.test.assertTrue(type(first_id) is int and first_id >= 0, "Expected a valid next RPC request ID")
            self.session["next_request_id"] += len(chunk)
            requests = []
            for index, identity in enumerate(chunk, first_id):
                self.record({"method": "getStringProperty", "handle": identity, "args": [property_name]}, replay=False)
                requests.append(
                    {
                        "jsonrpc": "2.0",
                        "id": index,
                        "method": "tools/call",
                        "params": {
                            "name": "engine_handle_call",
                            "arguments": {"handle": identity, "method": "getStringProperty", "args": [property_name]},
                        },
                    }
                )
            self.harness._send_rpc(self.session["proc"], requests)
            responses = self.harness._read_rpc(self.session["proc"], timeout=90)
            self.test.assertIsInstance(responses, list, "Expected a JSON-RPC batch response")
            self.test.assertEqual(len(chunk), len(responses), "Missing or extra string-property batch responses")
            by_id = {}
            for response in responses:
                self.test.assertIsInstance(response, dict, "Expected a JSON-RPC response object")
                self.test.assertEqual("2.0", response.get("jsonrpc"))
                response_id = response.get("id")
                self.test.assertTrue(
                    type(response_id) is int and first_id <= response_id < first_id + len(chunk),
                    "Unexpected RPC response ID",
                )
                self.test.assertNotIn(response_id, by_id, "Duplicate RPC response ID")
                self.test.assertNotIn("error", response, "String-property RPC failed")
                result = response.get("result")
                self.test.assertIsInstance(result, dict, "Missing MCP tool result")
                is_error = result.get("isError", False)
                self.test.assertIs(type(is_error), bool, "Malformed MCP tool error flag")
                self.test.assertFalse(is_error, result)
                content = result.get("structuredContent")
                self.test.assertIsInstance(content, dict, "Missing structured property result")
                value = content.get("result")
                self.test.assertIsInstance(value, str, "String-property result must be a string")
                by_id[response_id] = value
            values.extend(by_id[index] for index in range(first_id, first_id + len(chunk)))
        return values
