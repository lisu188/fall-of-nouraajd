# fall-of-nouraajd c++ dark fantasy game
# Copyright (C) 2026 Andrzej Lis
# SPDX-License-Identifier: GPL-3.0-or-later
"""Pure contract regressions for the natural-play MCP driver."""

from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import json
import tempfile
import unittest
from unittest.mock import Mock, patch

from tests.castle_walkthrough import TransitRoutes, shortestRoute
from tests.gameplay_branch_driver import (
    ROOT as MCP_SOURCE_ROOT,
    FORBIDDEN_METHODS,
    GameplayBranchDriver,
    authoredRoadCells,
    canonicalNativeState,
    campaignCheckpointState,
    readNewNativeTrace,
)
from tests.gameplay_branch_types import RouteCase
import subprocess


class GameplayBranchDriverTest(unittest.TestCase):
    def testRestrictedNpcPursuitWaitsForAnExcludedDestinationAndRequiresActualPlayerEntry(self):
        with tempfile.TemporaryDirectory() as directory:
            driver, state, _actor, _identities = self.nativeNpcEntryDriver(directory)
            forbidden = (1, 0, 0)
            allowed = {(x, y, 0) for x in range(4) for y in range(4)} - {forbidden}
            visited = []
            original_advance = driver.tick.side_effect

            def advance():
                original_advance()
                visited.append(driver.coords())

            driver.tick.side_effect = advance
            driver.navigateTo("ritualWitness", allowed_cells=allowed)
            self.assertEqual((0, 0, 0), state["targets"][0][2], "Wait through a native turn while the NPC is excluded")
            self.assertNotIn(forbidden, visited)
            self.assertIn((1, 1, 0), visited, "The approach must actually detour around the anchor cell")
            self.assertEqual(1, len(driver._player_entries))
            self.assertEqual({"x": 2, "y": 0, "z": 0}, driver._player_entries[0]["causeCoords"])
            self.assertTrue(driver._player_entries[0]["cause"]["isPlayer"])
            self.assertTrue(all(target in allowed for _, _, target in state["targets"]))
            driver.step.assert_not_called()

    def testRestrictedStaticApproachUsesAdjacentNativeTargetsAroundExcludedCells(self):
        driver, state, actor = self.perimeterPursuitDriver(False)
        target = (3, 0, 0)
        driver.coords = lambda handle=None: target if handle == actor else state["position"]
        driver._coordinateHandle = lambda coords: {"__handle__": "point", "coords": tuple(coords)}
        allowed = {(x, y, 0) for x in range(4) for y in range(4)} - {(1, 0, 0), (2, 0, 0)}
        driver.navigateTo("chapelRecords", allowed_cells=allowed)
        self.assertEqual(target, driver.coords())
        self.assertEqual(5, state["turns"])
        self.assertTrue(all(destination in allowed for _, _, destination in state["targets"]))
        self.assertTrue(
            all(
                sum(abs(a - b) for a, b in zip(origin, destination)) == 1 for _, origin, destination in state["targets"]
            )
        )
        driver.step.assert_not_called()

    def testRestrictedNpcReentryDepartureCannotUseAnExcludedNeighbor(self):
        with tempfile.TemporaryDirectory() as directory:
            driver, state, _actor, _identities = self.npcOverlapDriver(directory)
            allowed = {(x, y, 0) for x in range(4) for y in range(4)} - {(2, 0, 0)}
            driver.navigateTo("ritualWitness", allowed_cells=allowed)
            self.assertEqual([(1, 0, 0), (0, 0, 0), (1, 0, 0)], [target for _, _, target in state["targets"]])
            self.assertEqual(1, len(driver._player_entries))
            self.assertEqual(3, state["turns"])

    def testRestrictedApproachCannotLeaveTheAllowedRegionOrWaitWithoutABound(self):
        with tempfile.TemporaryDirectory() as directory:
            driver, state, _actor, _identities = self.nativeNpcEntryDriver(directory)
            with self.assertRaisesRegex(AssertionError, "Could not approach authored object"):
                driver.navigateTo("ritualWitness", allowed_cells={(0, 0, 0)})
            self.assertEqual(24, state["turns"])
            self.assertEqual(0, driver.steps)
            self.assertEqual(0, len(driver._player_entries))
            self.assertTrue(all(target == (0, 0, 0) for _, _, target in state["targets"]))
            driver.tick.reset_mock()
            with self.assertRaisesRegex(AssertionError, "starts outside its allowed cells"):
                driver.navigateTo("ritualWitness", allowed_cells={(1, 0, 0)})
            driver.tick.assert_not_called()

    def testRevisitAcceptsOnlyAConfirmedNativeVictoryOnTheDepartureStep(self):
        for victory, alive, target_present in (
            (True, False, False),
            (False, False, False),
            (True, True, False),
            (True, False, True),
            (False, True, True),
        ):
            with self.subTest(victory=victory, alive=alive, target_present=target_present):
                driver = Mock(spec=GameplayBranchDriver)
                target = object()
                driver.test, driver.map_name, driver.game_map = self, "baldursGate", object()
                driver.trace_path, driver._combat_trace_seq = Path("native.trace.jsonl"), 12
                driver.assertNativeCombatOutcomes.side_effect = lambda: setattr(driver, "_combat_trace_seq", 18)
                driver.object.side_effect = [target, target if target_present else None]
                driver.coords.return_value = (1, 2, 0)
                driver.call.side_effect = lambda _, method, *args: True if method == "canStep" else alive
                driver.playerVictoryAgainst.return_value = {"seq": 25} if victory else None
                GameplayBranchDriver.revisit(driver, "opponent")
                driver.navigateCoords.assert_called_once_with((2, 2, 0))
                if target_present:
                    driver.playerVictoryAgainst.assert_not_called()
                if not target_present and victory and not alive:
                    driver.playerVictoryAgainst.assert_called_once_with("baldursGate", "opponent", after_seq=18)
                    driver.navigateTo.assert_not_called()
                else:
                    driver.navigateTo.assert_called_once_with("opponent")

    def testPresentedCityMovementClosesTheOuterContactDialogWithEscape(self):
        driver = self.driver()
        driver.requireIsolatedGui = Mock()
        driver.engine = Mock(return_value="loop")
        driver.nativePanel = Mock(side_effect=["dialog", None, None, "loot"])
        turn = {"__handle__": "turn"}
        driver.call = Mock(side_effect=[turn, False, None, True, None, False, None, driver.player, True, None, True])

        driver._movePresentedTurn("gui", city_dialogs=True)

        self.assertIn(unittest.mock.call("dialog", "keyboardEvent", "gui", 768, 27), driver.call.call_args_list)
        self.assertIn(unittest.mock.call("loot", "keyboardEvent", "gui", 768, 13), driver.call.call_args_list)
        self.assertIn({"nativeLootCollected": True}, driver.actions)
        self.assertIn({"nativeCityContactDismissed": True}, driver.actions)
        driver.harness._mcp_tool.assert_called_once_with(None, "engine_release_handles", {"handles": ["turn"]})

    def testPresentedCombatTurnCollectsOnlyThePlayersActualLootAndReleasesItsHandle(self):
        import mcp

        self.assertIn("startMapTurn", mcp.MCP_ALLOWED_HANDLE_METHODS["CGui"])
        self.assertEqual({"poll"}, mcp.MCP_ALLOWED_HANDLE_METHODS["CGuiMapTurn"])
        for owner in ("player", "other"):
            with self.subTest(owner=owner):
                driver = self.driver()
                driver.requireIsolatedGui = Mock()
                driver.engine = Mock(return_value="loop")
                driver.nativePanel = Mock(return_value="loot")
                turn = {"__handle__": "turn"}
                completed = False

                def call(handle, method, *args):
                    nonlocal completed
                    if (handle, method) == ("gui", "startMapTurn"):
                        return turn
                    if (handle, method) == (turn, "poll"):
                        return completed
                    if (handle, method) == ("loop", "run"):
                        return
                    if (handle, method, args) == ("loot", "getObjectProperty", ("creature",)):
                        return {"__handle__": owner}
                    if (handle, method, args) == ("loot", "keyboardEvent", ("gui", 768, 13)):
                        completed = True
                        return True
                    if (handle, method) == ("loot", "getParent") and completed:
                        return None
                    self.fail((handle, method, args))

                driver.call = call
                if owner == "player":
                    driver._movePresentedTurn("gui")
                    self.assertIn({"nativeLootCollected": True}, driver.actions)
                else:
                    with self.assertRaises(AssertionError):
                        driver._movePresentedTurn("gui")
                    self.assertFalse(completed)
                driver.harness._mcp_tool.assert_called_once_with(None, "engine_release_handles", {"handles": ["turn"]})
                driver.nativePanel.assert_called_once_with("CGameLootPanel", required=False)

    def testNativeGuiRequiresAnExplicitCaseAndAnIsolatedSoftwareDisplay(self):
        driver = self.driver()
        isolated = {"SDL_VIDEO_DRIVER": "dummy", "SDL_RENDER_DRIVER": "software", "SDL_AUDIO_DRIVER": "dummy"}
        with patch.dict("os.environ", isolated):
            with self.assertRaisesRegex(AssertionError, "Only declared isolated GUI"):
                driver.engine("CGameLoader.loadGui", driver.game)
            driver.case = replace(driver.case, isolated_gui=True)
            driver.engine("CGameLoader.loadGui", driver.game)
            for key, value in (
                ("SDL_VIDEO_DRIVER", "windows"),
                ("SDL_VIDEO_DRIVER", "wayland"),
                ("SDL_RENDER_DRIVER", "opengl"),
                ("SDL_AUDIO_DRIVER", "default"),
            ):
                with self.subTest(key=key, value=value), patch.dict("os.environ", {key: value}):
                    with self.assertRaises(AssertionError):
                        driver.engine("CGameLoader.loadGui", driver.game)
        with patch.dict("os.environ", {**isolated, "SDL_VIDEO_DRIVER": "x11", "GAME_XVFB_GAMEPLAY_CHILD": ""}):
            with self.assertRaises(AssertionError):
                driver.engine("CGameLoader.loadGui", driver.game)
        with self.assertRaisesRegex(AssertionError, "manipulate randomness"):
            driver.engine("randint", 0, 1)

    def guiDriver(self, *, reader=False, missing=False, wrong_receipt=False, wrong_body=False, stock_page=False):
        driver = self.driver()
        driver.case = replace(driver.case, isolated_gui=True)
        driver.trace_path = Path("source-model-only.trace.jsonl")
        driver.assertNativeCombatOutcomes = Mock()
        driver.pump = Mock()
        driver.coords = lambda owner=None: (1, 2, 0)
        driver.object = lambda name: {"__handle__": name}
        handles = {key: {"__handle__": key} for key in ("gui", "dialog", "panel", "nested", "handler")}
        action = "showInventory" if reader else "sell"
        if stock_page:
            action = "buyStoreStoblack1"
        options = [
            {"properties": {"number": number, "text": str(number), "action": "other"}} for number in range(11)
        ] + [{"properties": {"number": 11, "action": action}}]
        driver._dialogStates = Mock(return_value={"ENTRY": {"options": options}})
        if stock_page:
            driver._dialogStates.return_value = {
                "ENTRY": {
                    "options": [
                        {"properties": {"number": 0, "action": "talk"}},
                        {"properties": {"number": 1, "nextStateId": "stock0"}},
                    ]
                },
                "stock0": {"options": options},
            }
        self.enterContext(
            patch(
                "tests.gameplay_branch_driver.mapDefinitions",
                return_value={"nativeDialog": {"class": "CDialog", "properties": {"actorId": "npc"}}},
            )
        )
        self.enterContext(
            patch.dict(
                "os.environ",
                SDL_VIDEO_DRIVER="dummy",
                SDL_RENDER_DRIVER="software",
                SDL_AUDIO_DRIVER="dummy",
            )
        )
        state = {"children": [], "focus": -1, "index": 0, "confirmed": False, "dismissed": False, "calls": []}
        receipt = {
            "seq": 1,
            "event": "dialog_option_selected",
            "action": "other" if wrong_receipt else action,
            "stateId": "ENTRY",
            "optionNumber": 11,
            "dialog": {"typeId": "nativeDialog"},
        }
        self.enterContext(patch("tests.gameplay_branch_driver.readNewNativeTrace", return_value=(receipt,)))

        def rawCall(owner, method, *args):
            state["calls"].append((owner["__handle__"], method, args))
            if method == "getGui":
                return handles["gui"]
            if method == "getGuiHandler":
                return handles["handler"]
            if method == "openDialog":
                self.assertEqual(handles["handler"], owner)
                self.assertEqual((handles["dialog"],), args)
                state["children"].append(handles["panel"])
                return handles["panel"]
            if method == "getChildren":
                return list(state["children"])
            if method == "createObject":
                return handles["panel" if args[0] == "dialogPanel" else "dialog"]
            if method == "getType":
                return (
                    "CGameDialogPanel"
                    if owner == handles["panel"]
                    else ("CGameCampaignPanel" if reader else "CGameCampaignBrowserPanel")
                )
            if method in {"setObjectProperty", "pushChild", "addChild", "removeChild", "setDialog"}:
                raise AssertionError("The driver must use the typed native dialog opener")
            if method == "getParent":
                return handles["gui"] if owner in state["children"] else None
            if method == "getSelectedId":
                return ("first", "exact-source-item")[state["index"]]
            if method == "hasChoice":
                return state["confirmed"]
            if method == "getTitle":
                return "Niklos"
            if method == "getBody":
                return "Wrong item x1" if wrong_body else "Potion x1"
            if method == "isDismissed":
                return state["dismissed"]
            if method == "keyboardEvent":
                _, event, key = args
                self.assertEqual(768, event)
                if owner == handles["panel"]:
                    if key == 1073741905:
                        state["focus"] += 1
                    elif key == 13:
                        if stock_page and not state.get("browsed"):
                            self.assertEqual(1, state["focus"])
                            state.update(focus=-1, browsed=True)
                            return True
                        self.assertEqual(11, state["focus"])
                        if not missing:
                            state["children"].append(handles["nested"])
                    elif key == 27:
                        state["children"].remove(owner)
                else:
                    if key == 1073741898:
                        state["index"] = 0
                    elif key == 1073741905:
                        state["index"] = min(1, state["index"] + 1)
                    elif key == 1073741901:
                        state["index"] = 1
                    elif key in (13, 27):
                        state["confirmed"] = state["dismissed"] = True
                        state["children"].remove(owner)
                return True
            raise AssertionError(("Unexpected GUI route call", method, args))

        driver._rawCall.side_effect = rawCall
        return driver, state, action

    def testUiRouteSendsRealNativeKeysWithoutInvokingOrAnsweringTheCallbackDirectly(self):
        driver, state, action = self.guiDriver()
        witness = driver.chooseUi("nativeDialog", action, selected_id="exact-source-item")
        self.assertEqual("exact-source-item", witness["selectedId"])
        self.assertEqual("nativeChoice", witness["kind"])
        self.assertEqual(1, witness["nativeOptionSeq"])
        self.assertEqual([], state["children"])
        self.assertEqual(11, state["focus"], "Options after the first nine must use actual arrow navigation")
        methods = [row[1] for row in state["calls"]]
        self.assertNotIn("invokeAction", methods)
        self.assertNotIn("setStringProperty", methods)
        self.assertNotIn("setNumericProperty", methods)
        self.assertEqual(1, methods.count("openDialog"))
        for forbidden in ("setObjectProperty", "pushChild", "addChild", "removeChild", "setDialog"):
            self.assertNotIn(forbidden, methods)
        self.assertTrue(driver.receipt()["isolatedGui"])
        driver.case = replace(driver.case, isolated_gui=False)
        self.assertFalse(driver.receipt()["isolatedGui"])

    def testUiRouteRejectsANullDifferentDetachedOrAmbiguousNativeOpenedPanel(self):
        for mode in ("null", "different", "detached", "ambiguous"):
            with self.subTest(mode=mode):
                driver, state, action = self.guiDriver()
                original = driver._rawCall.side_effect

                def rawCall(owner, method, *args):
                    if method == "keyboardEvent":
                        state["calls"].append((owner["__handle__"], method, args))
                        self.fail("An invalid opened panel must be rejected before any native input")
                    if method == "openDialog":
                        opened = original(owner, method, *args)
                        if mode == "null":
                            return None
                        if mode == "different":
                            return {"__handle__": "other-returned-panel"}
                        if mode == "detached":
                            state["children"].clear()
                        else:
                            state["children"].append({"__handle__": "second-panel"})
                        return opened
                    if method == "getType" and owner["__handle__"] == "second-panel":
                        return "CGameDialogPanel"
                    return original(owner, method, *args)

                driver._rawCall.side_effect = rawCall
                with self.assertRaises(AssertionError):
                    driver.chooseUi("nativeDialog", action, selected_id="exact-source-item")
                self.assertEqual(1, sum(method == "openDialog" for _, method, _ in state["calls"]))
                self.assertFalse(any(method == "keyboardEvent" for _, method, _ in state["calls"]))

    def testUiReaderRequiresActualContentsAndDismissal(self):
        driver, state, action = self.guiDriver(reader=True)
        witness = driver.chooseUi("nativeDialog", action, reader_title="Niklos", reader_lines=["Potion x1"])
        self.assertEqual(("nativeReader", "Potion x1"), (witness["kind"], witness["body"]))
        self.assertTrue(state["dismissed"])
        self.assertEqual([], state["children"])
        driver, _, action = self.guiDriver(reader=True, wrong_body=True)
        with self.assertRaisesRegex(AssertionError, "Native inventory reader contents"):
            driver.chooseUi("nativeDialog", action, reader_title="Niklos", reader_lines=["Potion x1"])

    def testStockPurchaseNeedsAnActionFreePageAndTwoOrderedNativeSelections(self):
        browse = {
            "seq": 7,
            "event": "dialog_option_selected",
            "dialog": {"typeId": "nativeDialog"},
            "stateId": "ENTRY",
            "optionNumber": 1,
            "action": "",
            "nextStateId": "stock0",
        }
        purchase = {**browse, "seq": 8, "stateId": "stock0", "optionNumber": 11, "action": "buyStoreStoblack1"}
        for fault in (None, "noBrowse", "wrongPage", "extraReply", "reordered", "sideEffect", "ambiguous"):
            with self.subTest(fault=fault):
                driver, state, action = self.guiDriver(missing=True, stock_page=True)
                options = driver._dialogStates.return_value["ENTRY"]["options"]
                events = [browse, purchase]
                if fault == "sideEffect":
                    options[1]["properties"]["action"] = "talk"
                elif fault == "ambiguous":
                    options.append({"properties": {"number": 2, "nextStateId": "stock0"}})
                elif fault == "noBrowse":
                    events.pop(0)
                elif fault == "wrongPage":
                    events[0] = {**browse, "nextStateId": "services0"}
                elif fault == "extraReply":
                    events.append({**browse, "seq": 9})
                elif fault == "reordered":
                    events[0] = {**browse, "seq": 9}
                with patch("tests.gameplay_branch_driver.readNewNativeTrace", side_effect=[events[:1], events[1:]]):
                    if fault:
                        with self.assertRaises(AssertionError):
                            driver.chooseUi("nativeDialog", action, immediate=True, page="stock0")
                        if fault in ("sideEffect", "ambiguous"):
                            self.assertNotIn("browsed", state)
                    else:
                        witness = driver.chooseUi("nativeDialog", action, immediate=True, page="stock0")
                        self.assertTrue(state["browsed"])
                        self.assertEqual(
                            ("stock0", 7, 8), (witness["state"], witness["pageOptionSeq"], witness["nativeOptionSeq"])
                        )
                        self.assertEqual([], state["children"])

    def testImmediateReplyRequiresRecordedSelectionAndNoNestedInteraction(self):
        driver, state, action = self.guiDriver(missing=True)
        witness = driver.chooseUi("nativeDialog", action, immediate=True)
        self.assertEqual(("nativeImmediateReply", 1), (witness["kind"], witness["nativeOptionSeq"]))
        self.assertEqual([], state["children"])
        driver, _, action = self.guiDriver()
        with self.assertRaisesRegex(AssertionError, "Unexpected nested interaction"):
            driver.chooseUi("nativeDialog", action, immediate=True)
        driver, _, action = self.guiDriver(missing=True, wrong_receipt=True)
        with self.assertRaisesRegex(AssertionError, "exact input receipt"):
            driver.chooseUi("nativeDialog", action, immediate=True)

    def testUiRouteRejectsHeadlessCancellationMissingNativeReceiptAndAbsentSelection(self):
        for mutation in ({"missing": True}, {"wrong_receipt": True}, {}):
            with self.subTest(mutation=mutation):
                driver, _, action = self.guiDriver(**mutation)
                with self.assertRaises(AssertionError):
                    driver.chooseUi(
                        "nativeDialog",
                        action,
                        selected_id="absent-source-item" if not mutation else "exact-source-item",
                    )

    def testNativeSetComparisonsIgnoreAllocationOrderAndPreserveFullIdentity(self):
        first = {
            "items": [
                {"properties": {"name": "sword", "typeId": "Sword", "power": 2, "tags": ["owned", "sharp"]}},
                {"properties": {"name": "potion", "typeId": "LifePotion", "power": 1}},
            ],
            "quests": [{"properties": {"name": "questA"}}, {"properties": {"name": "questB"}}],
            "completedQuests": [{"properties": {"name": "oldA"}}, {"properties": {"name": "oldB"}}],
            "equipped": {"weapon": {"properties": {"name": "sword", "coveredSlots": ["weapon", "offhand"]}}},
            "campaign_history": "first:won,second:left",
            "orderedRoute": ["north", "south"],
        }
        reordered = deepcopy(first)
        for key in ("items", "quests", "completedQuests"):
            reordered[key].reverse()
        reordered["items"][1]["properties"]["tags"].reverse()
        reordered["equipped"]["weapon"]["properties"]["coveredSlots"].reverse()
        self.assertEqual(canonicalNativeState(first), canonicalNativeState(reordered))
        self.assertEqual(["north", "south"], canonicalNativeState(first)["orderedRoute"])
        self.assertEqual("first:won,second:left", canonicalNativeState(first)["campaign_history"])
        self.assertEqual("sword", canonicalNativeState(first)["equipped"]["weapon"]["properties"]["name"])
        for difference in ("missing", "changed", "extra", "duplicate", "differentIdentity", "ordered", "slot"):
            changed = deepcopy(reordered)
            if difference == "missing":
                changed["items"].pop()
            elif difference == "changed":
                changed["items"][0]["properties"]["power"] += 1
            elif difference == "extra":
                changed["quests"].append({"properties": {"name": "extra"}})
            elif difference == "duplicate":
                changed["items"].append(deepcopy(changed["items"][0]))
            elif difference == "differentIdentity":
                changed["items"][0]["properties"]["name"] = "other-instance"
            elif difference == "ordered":
                changed["orderedRoute"].reverse()
            elif difference == "slot":
                changed["equipped"]["offhand"] = changed["equipped"].pop("weapon")
            with self.subTest(difference=difference):
                self.assertNotEqual(canonicalNativeState(first), canonicalNativeState(changed))
        self.assertEqual(["owned", "sharp"], first["items"][0]["properties"]["tags"])

    def testCampaignCheckpointUsesNativeDefaultsWithoutDroppingNonemptyProgress(self):
        driver = self.driver()
        native = {"campaign_id": "wardensRoad", "campaign_history": "hearthfall:mercy"}
        driver.call = Mock(
            side_effect=lambda actor, method, key: native.get(key, False if method == "getBoolProperty" else "")
        )
        before = {**native, "campaign_pendingTransition": "", "campaign_var_cleared": ""}
        expected = campaignCheckpointState(driver, before)
        self.assertEqual(expected, campaignCheckpointState(driver, native))
        self.assertEqual("", expected["campaign_pendingTransition"])
        self.assertFalse(expected["campaign_finished"])
        for key, value in (
            ("campaign_pendingTransition", "{pending}"),
            ("campaign_var_choice", "wrath"),
            ("campaign_history", "hearthfall:wrath"),
            ("campaign_finished", True),
        ):
            with self.subTest(key=key):
                changed = {**native, key: value}
                driver.call.side_effect = lambda actor, method, name, values=changed: values.get(
                    name, False if method == "getBoolProperty" else ""
                )
                self.assertNotEqual(expected, campaignCheckpointState(driver, changed))
        self.assertNotEqual(canonicalNativeState({"other": ""}), canonicalNativeState({}))
        self.assertNotEqual(canonicalNativeState({"campaign_unrecognized": ""}), canonicalNativeState({}))

    def testReloadRetiresCityRosterHandlesWithoutReleasingTheCurrentPlayerOrUnrelatedHandles(self):
        import mcp

        server = mcp.EngineMcpServer(Path.cwd(), Path("cmake-build-release"))
        self.addCleanup(server.close)
        driver = self.driver()
        driver.assertSurvival = Mock()
        driver.properties = Mock(return_value={})
        driver.pump = Mock()
        persistent = server._serialize_result(object())
        roster = []

        def refresh():
            # Four natural checkpoint loads scan more than one session's allowance of city actors.
            roster[:] = [object() for _ in range(2774)]
            driver.player = server._serialize_result(roster[0])
            driver.game_map = server._serialize_result(object())

        def rawCall(owner, method, *args):
            if method == "getObjects":
                self.assertEqual(driver.game_map, owner)
                return server._serialize_result(roster, include_handle_methods=False)
            return {"getTurn": 5, "getStringProperty": "", "getBoolProperty": False}[method]

        def release(session, name, arguments):
            self.assertEqual("engine_release_handles", name)
            self.assertNotIn(first[0]["__handle__"], arguments["handles"])
            request = {"name": name, "arguments": arguments}
            return server._call_tool(request, transport="stdio", session_id=None)["structuredContent"]

        driver.refresh = refresh
        driver._rawCall = rawCall
        driver.harness._mcp_tool.side_effect = release

        def engine(method, *args):
            if method == "CGameLoader.loadGame":
                return server._serialize_result(object())
            return True

        driver.engine = engine
        refresh()
        with patch("tests.gameplay_branch_driver.verifyJournals", return_value={}):
            for checkpoint in range(4):
                first = driver.call(driver.game_map, "getObjects")
                self.assertEqual(first[0], driver.player)
                roster.pop()
                self.assertEqual(first[:-1], driver.call(driver.game_map, "getObjects"))
                self.assertIn(first[-1]["__handle__"], server.handles)
                if checkpoint == 3:
                    # Even at capacity the replacement game must be able to acquire its first handle.
                    remaining = mcp.MAX_MCP_HANDLES_PER_SESSION - len(server.handles)
                    server._serialize_result([object() for _ in range(remaining)], include_handle_methods=False)
                    self.assertEqual(len(server.handles), mcp.MAX_MCP_HANDLES_PER_SESSION)
                driver.saveAndReload(str(checkpoint))
        self.assertEqual(4, driver.harness._mcp_tool.call_count)
        self.assertIn(persistent["__handle__"], server.handles)
        self.assertNotIn(first[-1]["__handle__"], server.handles)

    def testFailedSavePreservesCurrentRosterHandles(self):
        driver = self.driver()
        driver._rawCall.return_value = [driver.player, {"__handle__": "actor"}]
        driver.call(driver.game_map, "getObjects")
        driver.assertSurvival = Mock()
        driver.properties = Mock(return_value={})
        driver.engine = Mock(return_value=False)
        with patch("tests.gameplay_branch_driver.verifyJournals", return_value={}):
            with self.assertRaises(AssertionError):
                driver.saveAndReload("failed")
        driver.harness._mcp_tool.assert_not_called()

    def castleCheckpointDriver(self, before, after, *, after_map="castleHomecoming", after_turn=41):
        driver = self.driver()
        driver.game = {"__handle__": "oldGame"}
        driver.game_map = {"__handle__": "oldMap"}
        driver.player = {"__handle__": "oldPlayer"}
        driver._map_scan_handles = set()
        driver.map_name = "castleHomecoming"
        driver.assertSurvival = Mock()
        driver.pump = Mock()
        driver._slot = Mock(return_value="unit-castle-checkpoint")
        state = {"loaded": False, "calls": []}
        driver.properties = Mock(side_effect=[deepcopy(before), deepcopy(before), deepcopy(after)])

        def call(owner, method, *args):
            state["calls"].append(("call", owner, method, args))
            if method == "getTurn":
                self.assertEqual(driver.game_map, owner)
                return after_turn if state["loaded"] else 41
            self.assertEqual(driver.player, owner)
            values = after if state["loaded"] else before
            if method == "getStringProperty":
                return values.get(args[0], "")
            if method == "getBoolProperty":
                return values.get(args[0], False)
            raise AssertionError(("Unexpected checkpoint getter", method))

        def engine(method, *args):
            state["calls"].append(("engine", method, args))
            if method == "CMapLoader.saveWithResult":
                self.assertEqual((driver.game_map, "unit-castle-checkpoint"), args)
                return True
            if method == "CGameLoader.loadGame":
                self.assertIsNone(driver.game_map)
                self.assertIsNone(driver.player)
                return {"__handle__": "newGame"}
            if method == "CGameLoader.loadSavedGame":
                self.assertEqual((driver.game, "unit-castle-checkpoint"), args)
                state["loaded"] = True
                return None
            raise AssertionError(("Unexpected checkpoint engine call", method))

        def refresh():
            self.assertTrue(state["loaded"])
            driver.game_map = {"__handle__": "newMap"}
            driver.player = {"__handle__": "newPlayer"}
            driver.map_name = after_map

        driver.call, driver.engine, driver.refresh = call, engine, refresh
        return driver, state

    def testCheckpointReleasesAllScannedMapObjectsOnceBeforeLoadingAnotherWorld(self):
        driver, state = self.castleCheckpointDriver({}, {})
        driver.harness, driver.session = Mock(), object()
        driver._ephemeral_handles = set()
        driver.record = Mock()
        handles = [{"__handle__": f"actor{i}"} for i in range(2500)]
        driver._rawCall = Mock(side_effect=[handles, handles[1:] + [driver.player]])
        for _ in range(2):
            GameplayBranchDriver.call(driver, driver.game_map, "getObjects")
        driver.harness._mcp_tool.assert_not_called()
        driver.harness._mcp_tool.side_effect = lambda *args: self.assertFalse(state["loaded"])
        with patch("tests.gameplay_branch_driver.verifyJournals", return_value={}):
            driver.saveAndReload("after-city-inspection")
        expected = sorted(obj["__handle__"] for obj in handles)
        driver.harness._mcp_tool.assert_called_once_with(
            driver.session, "engine_release_handles", {"handles": expected}
        )
        self.assertFalse(driver._map_scan_handles)
        self.assertTrue(state["loaded"])

    def testCastlePortalCheckpointUsesNativeClearedStringWithoutLosingArrivalTokens(self):
        for initial, restored in (("", None), (None, ""), (None, None), ("3,7,0", "3,7,0")):
            with self.subTest(initial=initial, restored=restored):
                before = {} if initial is None else {"campaign_castlePortalArrival": initial}
                after = {} if restored is None else {"campaign_castlePortalArrival": restored}
                driver, state = self.castleCheckpointDriver(before, after)
                with patch("tests.gameplay_branch_driver.verifyJournals", return_value={"active": "retained"}):
                    driver.saveAndReload("before-final-capture")
                self.assertTrue(state["loaded"])
                self.assertEqual(3, driver.properties.call_count)
                self.assertEqual(1, driver.pump.call_count)
                reads = [entry for entry in state["calls"] if entry[0] == "call" and entry[2] == "getStringProperty"]
                self.assertEqual(
                    ["oldPlayer", "newPlayer"],
                    [entry[1]["__handle__"] for entry in reads if entry[3] == ("campaign_castlePortalArrival",)],
                )

    def testCastlePortalCheckpointRejectsChangedMissingAndNewNonemptyArrivalTokens(self):
        for initial, restored in (("3,7,0", "3,8,0"), ("3,7,0", None), (None, "3,7,0"), (" ", None)):
            with self.subTest(initial=initial, restored=restored):
                before = {} if initial is None else {"campaign_castlePortalArrival": initial}
                after = {} if restored is None else {"campaign_castlePortalArrival": restored}
                driver, _ = self.castleCheckpointDriver(before, after)
                with patch("tests.gameplay_branch_driver.verifyJournals", return_value={}):
                    with self.assertRaises(AssertionError):
                        driver.saveAndReload("before-final-capture")
                driver.pump.assert_not_called()

    def testCastlePortalCheckpointPreservesOtherResourcesJournalsCoordinatesAndCampaignFields(self):
        before = {
            "campaign_castlePortalArrival": "",
            "campaign_unrecognized": "",
            "campaign_var_route": "mercy",
            "campaign_finished": False,
            "questJournalActive": "active text",
            "items": [{"properties": {"name": "owned-instance"}}],
            "equipped": {"weapon": {"properties": {"name": "equipped-instance"}}},
            "quests": [{"properties": {"name": "active-quest"}}],
            "completedQuests": [{"properties": {"name": "completed-quest"}}],
            **{key: 7 for key in ("hp", "mana", "gold", "exp", "level", "reputation", "posx", "posy", "posz")},
            "raceId": "human",
        }
        changes = {key: 8 for key in ("hp", "mana", "gold", "exp", "level", "reputation", "posx", "posy", "posz")}
        changes.update(
            raceId="elf",
            campaign_var_route="wrath",
            campaign_finished=True,
            questJournalActive="different text",
            items=[],
            equipped={},
            quests=[],
            completedQuests=[],
        )
        for key, value in changes.items():
            with self.subTest(key=key):
                after = {**deepcopy(before), key: value}
                after.pop("campaign_castlePortalArrival")
                driver, _ = self.castleCheckpointDriver(before, after)
                with patch("tests.gameplay_branch_driver.verifyJournals", return_value={}):
                    with self.assertRaises(AssertionError):
                        driver.saveAndReload("before-final-capture")
        after = deepcopy(before)
        after.pop("campaign_castlePortalArrival")
        after.pop("campaign_unrecognized")
        driver, _ = self.castleCheckpointDriver(before, after)
        with patch("tests.gameplay_branch_driver.verifyJournals", return_value={}):
            with self.assertRaises(AssertionError):
                driver.saveAndReload("before-final-capture")
        for values in ({"after_map": "castleOther"}, {"after_turn": 42}):
            with self.subTest(values=values):
                driver, _ = self.castleCheckpointDriver(before, before, **values)
                with patch("tests.gameplay_branch_driver.verifyJournals", return_value={}):
                    with self.assertRaises(AssertionError):
                        driver.saveAndReload("before-final-capture")
        driver, _ = self.castleCheckpointDriver(before, before)
        with patch("tests.gameplay_branch_driver.verifyJournals", side_effect=["same", "same", "changed"]):
            with self.assertRaisesRegex(AssertionError, "Reload changed the observed journal text"):
                driver.saveAndReload("before-final-capture")

    def driver(self):
        case = RouteCase("unit", "unit", ("test",), ("unit.branch",), lambda driver: None)
        driver = GameplayBranchDriver(self, Mock(), None, case, "Warrior", Path("."))
        driver.game = {"__handle__": "game"}
        driver.game_map = {"__handle__": "map"}
        driver.player = {"__handle__": "player"}
        driver.map_name = "test"
        driver._rawCall = Mock()
        driver.harness._mcp_engine_call.return_value = True
        return driver

    def roadDriver(self, *, roads, origin=(0, 0, 0), hp=2, hp_max=5, mana=1, mana_max=3, actors=()):
        driver = self.driver()
        controller, loop = ({"__handle__": name} for name in ("controller", "loop"))
        state = {
            "coords": tuple(origin),
            "hp": hp,
            "hpMax": hp_max,
            "mana": mana,
            "manaMax": mana_max,
            "turn": 0,
            "roads": set(roads),
            "blocked": set(),
            "actors": {actor["name"]: dict(actor) for actor in actors},
            "objects": {},
            "targets": [],
            "defeatReceipt": "",
            "onMove": None,
        }
        source_roads = patch(
            "tests.gameplay_branch_driver.authoredRoadCells", side_effect=lambda map_id: state["roads"]
        )
        source_roads.start()
        self.addCleanup(source_roads.stop)

        def coords(handle=None):
            if handle is None or handle == driver.player:
                return state["coords"]
            return handle.get("coords") or state["actors"][handle["__handle__"]]["coords"]

        def rawCall(handle, method, *args):
            if method in {"getHp", "getHpMax", "getMana", "getManaMax"}:
                return state[method[3:4].lower() + method[4:]]
            if method == "getHpRatio":
                return int(100 * state["hp"] / state["hpMax"])
            if method == "getItems":
                return []
            if method == "getBoolProperty":
                return handle.get(args[0], False)
            if method == "getGold":
                return 50
            if method == "getName" and handle == driver.player:
                return "actual-hero"
            if method == "getStringProperty":
                if handle == driver.player:
                    return state["defeatReceipt"] if args[0] == "uiDefeatReceipt" else "heroes"
                return state["actors"][handle["__handle__"]].get("affiliation", "")
            if method == "getObjects":
                return [
                    {"__handle__": name, "__type__": actor.get("type", "CCreature")}
                    for name, actor in state["actors"].items()
                ]
            if method in {"isAlive", "isNpc"}:
                return state["actors"][handle["__handle__"]].get(
                    "alive" if method == "isAlive" else "npc", method == "isAlive"
                )
            if method == "getTile":
                return {"__handle__": "tile", "coords": tuple(args)}
            if method == "getTypeId":
                return "RoadTile" if handle["coords"] in state["roads"] else "GrassTile"
            if method == "canStep":
                return args[0]["coords"] not in state["blocked"]
            if method == "getController":
                return controller
            if method == "setTarget":
                self.assertEqual(driver.player, args[0])
                state["target"] = args[1]["coords"]
                state["targets"].append(state["target"])
                return
            if method == "getTurn":
                return state["turn"]
            if method == "move":
                state["turn"] += 1
                if not state.get("stall"):
                    origin, target = state["coords"], state["target"]
                    axis = next((index for index in (0, 1) if origin[index] != target[index]), None)
                    if axis is not None:
                        arrival = list(origin)
                        arrival[axis] += 1 if target[axis] > origin[axis] else -1
                        state["coords"] = tuple(arrival)
                    if state["coords"] in state["roads"]:
                        state["hp"] = min(state["hpMax"], state["hp"] + 1)
                state["mana"] = min(state["manaMax"], state["mana"] + 1)
                if state["onMove"]:
                    state["onMove"]()
                return
            if method == "run":
                return
            if method == "getObjectByName":
                return state["objects"].get(args[0])
            if method == "getCoords":
                return {"__handle__": "target-coords", "coords": coords(handle)}
            if method == "getNavigationNeighbors":
                return []
            self.fail(("Unexpected fake native call", handle, method, args))

        driver.coords = coords
        driver._coordinateHandle = lambda value: {"__handle__": "point", "coords": tuple(value)}
        driver._rawCall.side_effect = rawCall
        driver.engine = Mock(return_value=loop)
        driver.refresh = Mock()
        return driver, state

    def testRoadRecoveryUsesNativeControllerAndRealTurnsToRestoreObservedResources(self):
        driver, state = self.roadDriver(roads={(x, 0, 0) for x in range(7)})
        self.assertEqual(3, driver.recoverOnAuthoredRoad())
        self.assertEqual((3, 0, 0), state["coords"])
        self.assertEqual((5, 3), (state["hp"], state["mana"]))
        self.assertEqual((3, 3, 3), (state["turn"], driver.turns, driver.steps))
        methods = [call.args[1] for call in driver._rawCall.call_args_list]
        self.assertEqual(3, methods.count("setTarget"))
        self.assertEqual(3, methods.count("move"))
        self.assertEqual(9, methods.count("run"))
        self.assertFalse(set(methods) & (FORBIDDEN_METHODS | {"moveTo", "useItem", "equipItem"}))

    def testNavigationAndRoadRecoveryCountOnlyArrivalsAfterCombatRestoresOrigin(self):
        for movement in ("coordinates", "object", "road"):
            with self.subTest(movement=movement):
                driver, state = self.roadDriver(roads={(0, 0, 0), (1, 0, 0)}, hp=3, mana=3)
                state["objects"]["goal"] = {"__handle__": "goal", "coords": (2, 0, 0)}

                def nativeCombatRestoresOrigin():
                    if state["turn"] == 1:
                        state["coords"] = state["target"] = (0, 0, 0)
                        state["hp"] = 3

                state["onMove"] = nativeCombatRestoresOrigin
                if movement == "coordinates":
                    driver.navigateCoords((2, 0, 0))
                elif movement == "object":
                    driver.navigateTo("goal")
                else:
                    driver.recoverOnAuthoredRoad()
                self.assertEqual((3, 3, 2), (state["turn"], driver.turns, driver.steps))
                self.assertEqual(3, sum(call.args[1] == "move" for call in driver._rawCall.call_args_list))

    def testUnresolvedNativePlayerCombatsFailBeforeAnotherMovementAndRemainLatched(self):
        for outcome in (0, 3, 4, None, 99, True):
            for role in ("attacker", "opponent"):
                with self.subTest(outcome=outcome, role=role), tempfile.TemporaryDirectory() as directory:
                    driver, state = self.roadDriver(roads={(x, 0, 0) for x in range(4)})
                    driver.trace_path = Path(directory) / "native.trace.jsonl"
                    state["objects"]["goal"] = {"__handle__": "goal", "coords": (2, 0, 0)}
                    player, enemy = {"name": "hero", "isPlayer": True}, {"name": "enemy", "isPlayer": False}
                    record = {
                        "seq": 1,
                        "event": "combat_finished",
                        "map": "test",
                        "outcome": outcome,
                        "attacker": player if role == "attacker" else enemy,
                        "opponents": [enemy if role == "attacker" else player],
                        "survivor": player,
                    }
                    state["onMove"] = lambda: driver.trace_path.write_text(json.dumps(record) + "\n", encoding="utf-8")
                    with self.assertRaisesRegex(AssertionError, "Unresolved native player combat"):
                        driver.navigateTo("goal")
                    self.assertEqual(1, state["turn"], "The unresolved encounter must not be retried")
                    record.update(seq=2, outcome=1)
                    driver.trace_path.write_text(json.dumps(record) + "\n", encoding="utf-8")
                    with self.assertRaisesRegex(AssertionError, "Unresolved native player combat"):
                        driver.assertSurvival()

    def testResolvedNativePlayerWinsAndUnrelatedUnresolvedCombatsDoNotFailSurvival(self):
        with tempfile.TemporaryDirectory() as directory:
            driver, state = self.roadDriver(roads={(0, 0, 0)})
            driver.trace_path = Path(directory) / "native.trace.jsonl"
            player, enemy = {"isPlayer": True}, {"isPlayer": False}
            records = [
                {"seq": 1, "event": "combat_finished", "outcome": 1, "attacker": player, "opponents": [enemy]},
                {"seq": 2, "event": "combat_finished", "outcome": 2, "attacker": enemy, "opponents": [player]},
                {"seq": 3, "event": "combat_finished", "outcome": 3, "attacker": enemy, "opponents": [enemy]},
                {"seq": 4, "event": "movement", "outcome": 0, "attacker": player},
            ]
            driver.trace_path.write_text("".join(json.dumps(record) + "\n" for record in records), encoding="utf-8")
            driver.assertSurvival()
            driver.assertSurvival()
            self.assertEqual(0, state["turn"])

    def testNativeCombatGuardInspectsRotatedFailureBeforeLaterResolvedEncounter(self):
        with tempfile.TemporaryDirectory() as directory:
            driver, _ = self.roadDriver(roads={(0, 0, 0)})
            driver.trace_path = Path(directory) / "native.trace.jsonl"
            record = {"seq": 1, "event": "movement"}
            driver.trace_path.write_text(json.dumps(record) + "\n", encoding="utf-8")
            driver.assertSurvival()
            record.update(seq=2, event="combat_finished", outcome=4, attacker={"isPlayer": True}, opponents=[])
            with driver.trace_path.open("a", encoding="utf-8") as output:
                output.write(json.dumps(record) + "\n")
            driver.trace_path.replace(Path(str(driver.trace_path) + ".1"))
            record.update(seq=3, outcome=1)
            driver.trace_path.write_text(json.dumps(record) + "\n", encoding="utf-8")
            with self.assertRaisesRegex(AssertionError, "Unresolved native player combat"):
                driver.assertSurvival()

    def testNativeTraceReaderKeepsIndependentIncrementalCursorsAcrossRotation(self):
        with tempfile.TemporaryDirectory() as directory:
            path, positions = Path(directory) / "native.trace.jsonl", {}
            path.write_text(json.dumps({"seq": 1, "event": "movement"}) + "\n", encoding="utf-8")
            self.assertEqual([1], [record["seq"] for record in readNewNativeTrace(path, positions)])
            self.assertEqual((), readNewNativeTrace(path, positions, after_seq=1))
            path.replace(Path(str(path) + ".1"))
            path.write_text(json.dumps({"seq": 2, "event": "combat_finished"}) + "\n", encoding="utf-8")
            self.assertEqual([2], [record["seq"] for record in readNewNativeTrace(path, positions, after_seq=1)])
            with path.open("a", encoding="utf-8") as output:
                output.write(json.dumps({"seq": 3, "event": "movement"}) + "\n")
            self.assertEqual([3], [record["seq"] for record in readNewNativeTrace(path, positions, after_seq=2)])
            self.assertEqual([1, 2, 3], [record["seq"] for record in readNewNativeTrace(path, {})])

    def testPotionObservationCommitsCursorBeforeChecksAndLatchesInvalidEvidence(self):
        for invalid in (False, True):
            with self.subTest(invalid=invalid), tempfile.TemporaryDirectory() as directory:
                driver = self.driver()
                driver.trace_path = Path(directory) / "native.trace.jsonl"
                driver.trace_path.write_text(json.dumps({"seq": 1, "event": "item_used"}) + "\n", encoding="utf-8")

                def observe(observed_driver, records, **kwargs):
                    self.assertEqual(1, observed_driver._combat_trace_seq)
                    self.assertEqual([1], [record["seq"] for record in records])
                    if invalid:
                        raise AssertionError("A malformed consumed identity cannot be discarded")
                    observed_driver.assertNativeCombatOutcomes()

                with patch("tests.gameplay_branch_driver.observePotionConsumptions", side_effect=observe) as observer:
                    if invalid:
                        with self.assertRaisesRegex(AssertionError, "Invalid native potion evidence"):
                            driver.assertNativeCombatOutcomes()
                        with self.assertRaisesRegex(AssertionError, "Invalid native potion evidence"):
                            driver.assertNativeCombatOutcomes()
                    else:
                        driver.assertNativeCombatOutcomes()
                    observer.assert_called_once()

    def testCallbackMarketRequestSurvivesRotationBeforeItsActualGetterIsRead(self):
        from tests.gameplay_routes_callback_markets import requestedMarket

        with tempfile.TemporaryDirectory() as directory:
            driver = self.driver()
            driver.map_name = "nouraajd"
            driver.trace_path = Path(directory) / "native.trace.jsonl"
            request = {
                "seq": 1,
                "event": "trade_requested",
                "map": "nouraajd",
                "market": {"name": "actual-victor-market", "typeId": "victorMarket"},
            }
            Path(str(driver.trace_path) + ".1").write_text(json.dumps(request) + "\n", encoding="utf-8")
            driver.trace_path.write_text(
                json.dumps({"seq": 2, "event": "combat_finished", "outcome": 1, "attacker": {"isPlayer": True}}) + "\n",
                encoding="utf-8",
            )
            handler, market = ({"__handle__": name} for name in ("handler", "market"))
            active_market = market

            def call(handle, method, *args):
                if method == "getGuiHandler":
                    self.assertEqual(driver.game, handle)
                    return handler
                if method == "getRequestedTradeMarket":
                    self.assertEqual(handler, handle)
                    return active_market
                if method == "getName" and handle == driver.player:
                    return "actual-hero"
                if method in {"getTypeId", "getName"}:
                    self.assertEqual(market, handle)
                    return "victorMarket" if method == "getTypeId" else "actual-victor-market"
                self.fail((handle, method, args))

            driver.call = call
            self.assertEqual((handler, market), requestedMarket(driver, "victorMarket"))
            self.assertEqual([request], driver.tradeRequests())
            self.assertEqual(2, driver._combat_trace_seq)
            # A reload/transition invalidates the native getter even while its old receipt is retained.
            active_market = None
            with self.assertRaisesRegex(AssertionError, "actual finite market"):
                requestedMarket(driver, "victorMarket")

    def testValidatedCallbackRequestRemainsAvailableAfterBothTraceFilesRotate(self):
        with tempfile.TemporaryDirectory() as directory:
            driver = self.driver()
            driver.trace_path = Path(directory) / "native.trace.jsonl"
            request = {"seq": 1, "event": "trade_requested", "market": {"name": "actual-market"}}
            driver.trace_path.write_text(json.dumps(request) + "\n", encoding="utf-8")
            driver.assertNativeCombatOutcomes()
            backup = Path(str(driver.trace_path) + ".1")
            for seq in (2, 3):
                if backup.exists():
                    backup.unlink()
                driver.trace_path.replace(backup)
                driver.trace_path.write_text(json.dumps({"seq": seq, "event": "movement"}) + "\n", encoding="utf-8")
                driver.assertNativeCombatOutcomes()
            self.assertNotIn("trade_requested", driver.trace_path.read_text(encoding="utf-8"))
            self.assertNotIn("trade_requested", backup.read_text(encoding="utf-8"))
            self.assertEqual([request], driver.tradeRequests())

    def testNineRecoveryWitnessSurvivesRotationsAlreadyValidatedDuringRecoveryTicks(self):
        from tests.gameplay_routes_ninemarches import newCombatWitness

        with tempfile.TemporaryDirectory() as directory:
            driver = self.driver()
            driver.map_name = "ninemarches"
            driver.call = Mock(return_value="actual-hero")
            driver.trace_path = Path(directory) / "native.trace.jsonl"
            hero, enemy = {"name": "actual-hero", "isPlayer": True}, {"name": "raider", "isPlayer": False}
            victory = {
                "seq": 1,
                "event": "combat_finished",
                "map": "ninemarches",
                "outcome": 2,
                "attacker": enemy,
                "opponents": [hero],
                "survivor": hero,
            }
            driver.trace_path.write_text(json.dumps(victory) + "\n", encoding="utf-8")
            driver.assertNativeCombatOutcomes()
            backup = Path(str(driver.trace_path) + ".1")
            for seq in range(2, 6):
                if backup.exists():
                    backup.unlink()
                driver.trace_path.replace(backup)
                driver.trace_path.write_text(json.dumps({"seq": seq, "event": "movement"}) + "\n", encoding="utf-8")
                driver.assertNativeCombatOutcomes()
            self.assertEqual(5, driver._combat_trace_seq)
            self.assertTrue(newCombatWitness(driver))
            self.assertEqual(1, driver._marches_combat_seq, "Recovery cites the actual victory, not a later movement")
            self.assertFalse(newCombatWitness(driver), "A consumed victory cannot request recovery again")

    def testPlayerVictoryCacheRequiresActualParticipationAndSurvival(self):
        with tempfile.TemporaryDirectory() as directory:
            driver = self.driver()
            driver.call = Mock(return_value="actual-hero")
            driver.trace_path = Path(directory) / "native.trace.jsonl"
            hero = {"name": "actual-hero", "isPlayer": True}
            npc = {"name": "raider", "isPlayer": False}
            records = []
            for attacker, opponents, survivor in (
                (npc, [npc], hero),
                (npc, [{"name": "other-player", "isPlayer": True}], hero),
                (npc, [{"name": "actual-hero", "isPlayer": False}], hero),
                (hero, [npc], npc),
            ):
                records.append(
                    {
                        "seq": len(records) + 1,
                        "event": "combat_finished",
                        "map": "ninemarches",
                        "outcome": 2,
                        "attacker": attacker,
                        "opponents": opponents,
                        "survivor": survivor,
                    }
                )
            driver.trace_path.write_text("".join(json.dumps(record) + "\n" for record in records), encoding="utf-8")
            self.assertIsNone(driver.latestPlayerVictory("ninemarches"))
            with driver.trace_path.open("a", encoding="utf-8") as output:
                output.write(
                    json.dumps({**records[-1], "seq": 5, "attacker": npc, "opponents": [hero], "survivor": hero}) + "\n"
                )
            self.assertEqual(5, driver.latestPlayerVictory("ninemarches")["seq"])
            driver.call.return_value = "different-current-hero"
            self.assertIsNone(
                driver.latestPlayerVictory("ninemarches"), "A retained victory belongs to its actual player"
            )

    def testPlayerVictoryCacheRetainsLatestPerMapWithinItsBound(self):
        with tempfile.TemporaryDirectory() as directory:
            driver = self.driver()
            driver.call = Mock(return_value="actual-hero")
            driver.trace_path = Path(directory) / "native.trace.jsonl"
            hero = {"name": "actual-hero", "isPlayer": True}
            records = [
                {
                    "seq": seq,
                    "event": "combat_finished",
                    "map": f"map-{seq}",
                    "outcome": 1,
                    "attacker": hero,
                    "opponents": [{"name": "raider", "isPlayer": False}],
                    "survivor": hero,
                }
                for seq in range(1, 18)
            ]
            records.append({**records[-1], "seq": 18, "map": "map-2"})
            driver.trace_path.write_text("".join(json.dumps(record) + "\n" for record in records), encoding="utf-8")
            self.assertEqual(18, driver.latestPlayerVictory("map-2")["seq"])
            self.assertEqual(16, len(driver._player_victories))
            self.assertIsNone(driver.latestPlayerVictory("map-1"))
            self.assertEqual(17, driver.latestPlayerVictory("map-17")["seq"])

    def testNamedPlayerVictoryRetainsIncidentalOpponentsAfterLaterFightsWithinItsBound(self):
        with tempfile.TemporaryDirectory() as directory:
            driver = self.driver()
            driver.call = Mock(return_value="actual-hero")
            driver.trace_path = Path(directory) / "native.trace.jsonl"
            hero = {"name": "actual-hero", "isPlayer": True}
            records = [
                {
                    "seq": seq,
                    "event": "combat_finished",
                    "map": "nouraajd",
                    "outcome": 2,
                    "attacker": {"name": name, "isPlayer": False},
                    "opponents": [hero],
                    "survivor": hero,
                }
                for seq, name in enumerate(["cultLeaderQuest", *[f"cultist-{i}" for i in range(1, 17)]], 1)
            ]
            driver.trace_path.write_text("".join(json.dumps(record) + "\n" for record in records[:2]), encoding="utf-8")
            self.assertEqual(1, driver.playerVictoryAgainst("nouraajd", "cultLeaderQuest")["seq"])
            self.assertEqual(2, driver.latestPlayerVictory("nouraajd")["seq"])
            self.assertIsNone(driver.playerVictoryAgainst("nouraajd", "cultLeaderQuest", after_seq=1))
            self.assertIsNone(driver.playerVictoryAgainst("siege", "cultLeaderQuest"))
            self.assertIsNone(driver.playerVictoryAgainst("nouraajd", "absent"))
            driver.call.return_value = "different-current-hero"
            self.assertIsNone(driver.playerVictoryAgainst("nouraajd", "cultLeaderQuest"))
            driver.call.return_value = "actual-hero"
            with driver.trace_path.open("a", encoding="utf-8") as output:
                output.write("".join(json.dumps(record) + "\n" for record in records[2:]))
            self.assertIsNone(driver.playerVictoryAgainst("nouraajd", "cultLeaderQuest"))
            self.assertEqual(16, len(driver._player_victory_history))
            self.assertEqual(17, driver.playerVictoryAgainst("nouraajd", "cultist-16")["seq"])
            with driver.trace_path.open("a", encoding="utf-8") as output:
                output.write(json.dumps({"seq": 19, "event": "movement"}) + "\n")
            with self.assertRaisesRegex(AssertionError, "Native combat evidence unavailable"):
                driver.playerVictoryAgainst("nouraajd", "cultist-16")

    def testRetainedPlayerVictoryCannotHideLaterLostTraceEvidence(self):
        with tempfile.TemporaryDirectory() as directory:
            driver = self.driver()
            driver.call = Mock(return_value="actual-hero")
            driver.trace_path = Path(directory) / "native.trace.jsonl"
            hero = {"name": "actual-hero", "isPlayer": True}
            victory = {
                "seq": 1,
                "event": "combat_finished",
                "map": "ninemarches",
                "outcome": 1,
                "attacker": hero,
                "opponents": [{"name": "raider", "isPlayer": False}],
                "survivor": hero,
            }
            driver.trace_path.write_text(json.dumps(victory) + "\n", encoding="utf-8")
            self.assertEqual(victory, driver.latestPlayerVictory("ninemarches"))
            with driver.trace_path.open("a", encoding="utf-8") as output:
                output.write(json.dumps({"seq": 3, "event": "movement"}) + "\n")
            with self.assertRaisesRegex(AssertionError, "Native combat evidence unavailable"):
                driver.latestPlayerVictory("ninemarches")
            driver.trace_path.write_text(json.dumps(victory) + "\n", encoding="utf-8")
            with self.assertRaisesRegex(AssertionError, "Native combat evidence unavailable"):
                driver.latestPlayerVictory("ninemarches")

    def testRetainedCallbackRequestsAreBoundedAndIncremental(self):
        with tempfile.TemporaryDirectory() as directory:
            driver = self.driver()
            driver.trace_path = Path(directory) / "native.trace.jsonl"
            requests = [{"seq": seq, "event": "trade_requested", "market": {"name": str(seq)}} for seq in range(1, 21)]
            driver.trace_path.write_text("".join(json.dumps(request) + "\n" for request in requests), encoding="utf-8")
            self.assertEqual(requests[-16:], driver.tradeRequests())
            self.assertEqual(requests[-16:], driver.tradeRequests(), "Rereading cannot duplicate cached requests")

    def testRetainedTradeReceiptCannotHideInvalidOrMissingLaterNativeEvidence(self):
        for failure in ("gap", "conflict", "malformed", "unresolved-combat", "missing"):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as directory:
                driver = self.driver()
                driver.trace_path = Path(directory) / "native.trace.jsonl"
                request = {"seq": 1, "event": "trade_requested", "market": {"name": "actual-market"}}
                driver.trace_path.write_text(json.dumps(request) + "\n", encoding="utf-8")
                self.assertEqual([request], driver.tradeRequests())
                backup = Path(str(driver.trace_path) + ".1")
                driver.trace_path.replace(backup)
                if failure == "missing":
                    backup.unlink()
                elif failure == "malformed":
                    driver.trace_path.write_text("{bad-json\n", encoding="utf-8")
                else:
                    records = [{"seq": 3 if failure == "gap" else 2, "event": "movement"}]
                    if failure == "conflict":
                        records.append({"seq": 2, "event": "different-event"})
                    elif failure == "unresolved-combat":
                        records[0].update(event="combat_finished", outcome=3, attacker={"isPlayer": True})
                    driver.trace_path.write_text(
                        "".join(json.dumps(record) + "\n" for record in records), encoding="utf-8"
                    )
                with self.assertRaises(AssertionError):
                    driver.tradeRequests()
                # Repaired files cannot clear the same permanent evidence failure.
                driver.trace_path.write_text(json.dumps({"seq": 2, "event": "movement"}) + "\n", encoding="utf-8")
                with self.assertRaises(AssertionError):
                    driver.tradeRequests()

    def testUnboundLegacyCombatValidatorCanRetainCallbackEvidence(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "native.trace.jsonl"
            request = {"seq": 1, "event": "trade_requested", "market": {"name": "actual-market"}}
            path.write_text(json.dumps(request) + "\n", encoding="utf-8")
            validator = SimpleNamespace(
                test=self,
                trace_path=path,
                _combat_trace_positions={},
                _combat_trace_seq=0,
                _combat_failure=None,
                player=None,
                harness=Mock(_mcp_engine_call=Mock(return_value=True)),
                session=None,
            )
            GameplayBranchDriver.assertNativeCombatOutcomes(validator)
            self.assertEqual([request], list(validator._trade_requests))

    def testNativeTraceReaderDeduplicatesIdenticalRotatedRecordsAndRejectsConflicts(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "native.trace.jsonl"
            record = {"seq": 1, "event": "combat_finished", "outcome": 3}
            for candidate in (path, Path(str(path) + ".1")):
                candidate.write_text(json.dumps(record) + "\n", encoding="utf-8")
            self.assertEqual((record,), readNewNativeTrace(path, {}))
            record["outcome"] = 1
            path.write_text(json.dumps(record) + "\n", encoding="utf-8")
            with self.assertRaisesRegex(AssertionError, "Conflicting native trace records"):
                readNewNativeTrace(path, {})

    def testNativeTraceReaderCommitsCursorsOnlyAfterCompleteValidation(self):
        for failure in ("gap", "malformed-current", "conflict"):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "native.trace.jsonl"
                backup = Path(str(path) + ".1")
                backup.write_text(json.dumps({"seq": 1, "event": "movement"}) + "\n", encoding="utf-8")
                if failure == "gap":
                    contents = json.dumps({"seq": 3, "event": "movement"}) + "\n"
                elif failure == "malformed-current":
                    contents = "{bad-json\n"
                else:
                    contents = json.dumps({"seq": 1, "event": "different-event"}) + "\n"
                path.write_text(contents, encoding="utf-8")
                positions = {}
                for _attempt in range(2):
                    with self.assertRaises((AssertionError, ValueError)):
                        readNewNativeTrace(path, positions)
                    self.assertEqual({}, positions, "Rejected evidence must not advance either file cursor")

    def testNativeTraceDisappearanceAfterObservedRecordsFailsAndRemainsLatched(self):
        with tempfile.TemporaryDirectory() as directory:
            driver, _ = self.roadDriver(roads={(0, 0, 0)})
            driver.trace_path = Path(directory) / "native.trace.jsonl"
            driver.assertSurvival()  # Before the first native event the trace need not exist yet.
            driver.trace_path.write_text(json.dumps({"seq": 1, "event": "movement"}) + "\n", encoding="utf-8")
            driver.assertSurvival()
            driver.trace_path.unlink()
            with self.assertRaisesRegex(AssertionError, "Native trace files disappeared"):
                driver.assertSurvival()
            driver.trace_path.write_text(json.dumps({"seq": 2, "event": "movement"}) + "\n", encoding="utf-8")
            with self.assertRaisesRegex(AssertionError, "Native trace files disappeared"):
                driver.assertSurvival()

    def testFinishedRouteRequiresObservedNativeTraceRecordsAndLatchesMissingEvidence(self):
        for missing in (True, False):
            with self.subTest(missing=missing), tempfile.TemporaryDirectory() as directory:
                driver, _ = self.roadDriver(roads={(0, 0, 0)})
                driver.trace_path = Path(directory) / "native.trace.jsonl"
                if not missing:
                    driver.trace_path.write_text("", encoding="utf-8")
                driver.branches = {"unit.branch": {}}
                driver.assertSurvival()  # Empty pre-event startup reads remain valid.
                with patch("tests.gameplay_branch_driver.verifyJournals"):
                    with self.assertRaisesRegex(AssertionError, "No observed native trace records"):
                        driver.finish()
                driver.trace_path.write_text(json.dumps({"seq": 1, "event": "movement"}) + "\n", encoding="utf-8")
                with self.assertRaisesRegex(AssertionError, "No observed native trace records"):
                    driver.assertSurvival()

    def testFinishedRouteAcceptsObservedNativeTraceRecords(self):
        with tempfile.TemporaryDirectory() as directory:
            driver, _ = self.roadDriver(roads={(0, 0, 0)})
            driver.trace_path = Path(directory) / "native.trace.jsonl"
            driver.trace_path.write_text(json.dumps({"seq": 1, "event": "movement"}) + "\n", encoding="utf-8")
            driver.branches = {"unit.branch": {}}
            with patch("tests.gameplay_branch_driver.verifyJournals"):
                driver.finish()
            self.assertEqual(1, driver._combat_trace_seq)

    def testNativeTraceGapsAndUnreadableRecordsFailSurvivalAndCannotBeClearedByLaterSuccess(self):
        for failure in ("initial-gap", "later-gap", "malformed"):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as directory:
                driver, _ = self.roadDriver(roads={(0, 0, 0)})
                driver.trace_path = Path(directory) / "native.trace.jsonl"
                if failure == "later-gap":
                    driver.trace_path.write_text(json.dumps({"seq": 1, "event": "movement"}) + "\n", encoding="utf-8")
                    driver.assertSurvival()
                contents = (
                    "{bad-json\n"
                    if failure == "malformed"
                    else json.dumps(
                        {"seq": 3, "event": "combat_finished", "outcome": 1, "attacker": {"isPlayer": True}}
                    )
                    + "\n"
                )
                driver.trace_path.write_text(contents, encoding="utf-8")
                message = (
                    "Native combat evidence unavailable" if failure == "malformed" else "Native trace evidence was lost"
                )
                with self.assertRaisesRegex(AssertionError, message):
                    driver.assertSurvival()
                driver.trace_path.write_text(json.dumps({"seq": 1, "event": "movement"}) + "\n", encoding="utf-8")
                with self.assertRaisesRegex(AssertionError, message):
                    driver.assertSurvival()

    def testRoadRecoveryRereadsHostilesAndMovesAwayWithoutEnteringTheirCells(self):
        driver, state = self.roadDriver(
            roads={(x, 0, 0) for x in range(-4, 5)},
            hp=3,
            actors=({"name": "pursuer", "coords": (2, 0, 0)},),
        )
        state["onMove"] = lambda: state["actors"]["pursuer"].update(coords=(-3, 0, 0))
        self.assertEqual(2, driver.recoverOnAuthoredRoad())
        self.assertEqual([(-1, 0, 0), (0, 0, 0)], state["targets"])

    def testRoadRecoveryExcludesDeadNpcAffiliatedAndOtherLevelActorsFromThreats(self):
        driver, state = self.roadDriver(
            roads={(0, 0, 0), (1, 0, 0)},
            hp=4,
            mana=3,
            actors=(
                {"name": "dead", "coords": (1, 0, 0), "alive": False},
                {"name": "npc", "coords": (1, 0, 0), "npc": True},
                {"name": "ally", "coords": (1, 0, 0), "affiliation": "heroes"},
                {"name": "other-level", "coords": (1, 0, 1)},
                {"name": "event", "coords": (1, 0, 0), "type": "CEvent"},
            ),
        )
        self.assertEqual(1, driver.recoverOnAuthoredRoad())
        self.assertEqual([(1, 0, 0)], state["targets"])

    def testRoadRecoveryRejectsBlockedNonroadHostileAdjacentAndExcludedTargetsBeforeMovement(self):
        for violation in ("blocked", "nonroad", "hostile", "adjacent", "corridor"):
            with self.subTest(violation=violation):
                driver, state = self.roadDriver(roads={(0, 0, 0), (1, 0, 0)})
                options = {}
                if violation == "blocked":
                    state["blocked"].add((1, 0, 0))
                elif violation == "nonroad":
                    state["roads"].remove((1, 0, 0))
                elif violation in {"hostile", "adjacent"}:
                    state["actors"]["enemy"] = {"coords": (1 if violation == "hostile" else 2, 0, 0)}
                else:
                    options["road_cells"] = {(0, 0, 0)}
                self.assertIsNone(driver.roadRecoveryTarget(**options))
                with self.assertRaisesRegex(AssertionError, "No safe adjacent authored road"):
                    driver.recoverOnAuthoredRoad(**options)
                self.assertEqual(0, state["turn"])
                self.assertFalse(state["targets"])

    def testRoadRecoveryCanReturnAlongAClearRoadAtItsEndWithoutInventingAScroll(self):
        driver, state = self.roadDriver(
            roads={(0, 0, 0), (1, 0, 0)},
            hp=1,
            actors=({"name": "distant-hostile", "coords": (4, 0, 0)},),
        )
        self.assertEqual(4, driver.recoverOnAuthoredRoad())
        self.assertEqual([(1, 0, 0), (0, 0, 0), (1, 0, 0), (0, 0, 0)], state["targets"])
        self.assertEqual((5, 3), (state["hp"], state["mana"]))
        self.assertEqual((4, 4, 4), (state["turn"], driver.turns, driver.steps))
        self.assertNotIn("useItem", [call.args[1] for call in driver._rawCall.call_args_list])

    def testRoadRecoveryReturnsImmediatelyWhenBothResourcesAreAlreadyFull(self):
        driver, state = self.roadDriver(roads=set(), hp=5, mana=3)
        self.assertEqual(0, driver.recoverOnAuthoredRoad())
        self.assertEqual(0, state["turn"])
        self.assertFalse(state["targets"])

    def testRoadRecoveryKeepsItsFiniteTurnAndUnchangedNativeStallLimits(self):
        for stalled in (False, True):
            with self.subTest(stalled=stalled):
                driver, state = self.roadDriver(roads={(x, 0, 0) for x in range(6)}, hp=1)
                state["stall"] = stalled
                limit, message = (128, "Native road recovery stalled") if stalled else (2, "recovery budget exhausted")
                with self.assertRaisesRegex(AssertionError, message):
                    driver.recoverOnAuthoredRoad(limit=limit)
                self.assertEqual(24 if stalled else 2, state["turn"])
                self.assertEqual(state["turn"], driver.turns)
        for invalid in (0, -1, True, 129):
            driver, state = self.roadDriver(roads={(0, 0, 0), (1, 0, 0)})
            with self.subTest(limit=invalid), self.assertRaisesRegex(AssertionError, "at most 128 real turns"):
                driver.recoverOnAuthoredRoad(limit=invalid)
            self.assertEqual(0, state["turn"])

    def testRoadRecoveryPreservesGlobalTurnAndActionBudgets(self):
        driver, state = self.roadDriver(roads={(x, 0, 0) for x in range(6)}, hp=1)
        driver.turns = 19999
        with self.assertRaisesRegex(AssertionError, "Route turn budget exhausted"):
            driver.recoverOnAuthoredRoad()
        self.assertEqual((20000, 1), (driver.turns, state["turn"]))
        driver, state = self.roadDriver(roads={(0, 0, 0), (1, 0, 0)})
        with tempfile.TemporaryDirectory() as directory:
            driver.action_path = Path(directory) / "actions.jsonl"
            driver._recorded_actions = 50000
            with self.assertRaisesRegex(AssertionError, "Gameplay action budget exhausted"):
                driver.recoverOnAuthoredRoad()
        self.assertEqual(0, state["turn"])
        self.assertFalse(state["targets"])

    def testRoadRecoveryRejectsDefeatAndUnexpectedMapTransitions(self):
        for violation in ("defeat", "map"):
            with self.subTest(violation=violation):
                driver, state = self.roadDriver(roads={(x, 0, 0) for x in range(6)})

                def intervene():
                    if violation == "defeat":
                        state.update(hp=1, defeatReceipt="native defeat receipt")
                    else:
                        driver.map_name = "other-map"

                state["onMove"] = intervene
                with self.assertRaisesRegex(AssertionError, "defeated/respawned|Road recovery left its map"):
                    driver.recoverOnAuthoredRoad()
                self.assertEqual(1, state["turn"])

    def testNavigationAfterTickHookObservesCompletedNativeTurnAndDefaultRouteIsUnchanged(self):
        for observed in (False, True):
            with self.subTest(observed=observed):
                driver, state = self.roadDriver(roads={(x, 0, 0) for x in range(4)})
                state["objects"]["goal"] = {"__handle__": "goal", "coords": (2, 0, 0)}
                observations = []

                def afterTick():
                    driver.assertSurvival()
                    observations.append((driver.turns, driver.steps, state["coords"]))

                driver.navigateTo("goal", after_tick=afterTick if observed else None)
                self.assertEqual([(2, 0, 0)], state["targets"])
                self.assertEqual((2, 0, 0), state["coords"])
                self.assertEqual([(1, 1, (1, 0, 0)), (2, 2, (2, 0, 0))] if observed else [], observations)

    def testNavigationAfterTickHookDoesNotRunAfterNativeDefeat(self):
        driver, state = self.roadDriver(roads={(x, 0, 0) for x in range(4)})
        state["objects"]["goal"] = {"__handle__": "goal", "coords": (2, 0, 0)}
        state["onMove"] = lambda: state.update(hp=1, defeatReceipt="native defeat receipt")
        callback = Mock()
        with self.assertRaisesRegex(AssertionError, "defeated/respawned"):
            driver.navigateTo("goal", after_tick=callback)
        callback.assert_not_called()

    def testAuthoredRoadPrefilterReadsExplicitTileIdentityAndLevels(self):
        document = {
            "width": 2,
            "tilesets": [
                {"firstgid": 1, "tileproperties": {"0": {"type": "GrassTile"}, "1": {"type": "RoadTile"}}},
                {"firstgid": 20, "tileproperties": {"3": {"type": "RoadTile"}}},
            ],
            "layers": [
                {"type": "tilelayer", "properties": {"level": "0"}, "data": [0, 2, 1, 2]},
                {"type": "tilelayer", "properties": {"level": "1"}, "data": [23, 0, 0, 0]},
                {"type": "objectgroup", "properties": {"level": "0"}, "objects": []},
            ],
        }
        with tempfile.TemporaryDirectory() as directory, patch("tests.gameplay_branch_driver.ROOT", Path(directory)):
            path = Path(directory) / "res/maps/prefilter/map.json"
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps(document), encoding="utf-8")
            authoredRoadCells.cache_clear()
            self.addCleanup(authoredRoadCells.cache_clear)
            self.assertEqual(frozenset({(1, 0, 0), (1, 1, 0), (0, 0, 1)}), authoredRoadCells("prefilter"))

    def testRoadRecoveryDoesNotMaterializeTerrainOutsideAuthoredRoadMembership(self):
        driver, state = self.roadDriver(roads={(0, 0, 0), (1, 0, 0)})
        self.assertEqual((1, 0, 0), driver.roadRecoveryTarget())
        tiles = [call.args[2:] for call in driver._rawCall.call_args_list if call.args[1] == "getTile"]
        self.assertEqual([(1, 0, 0)], tiles)

    def testProgressAndResourceActionsAreIncludedInTheDurableActionSequence(self):
        driver = self.driver()
        driver.record = Mock()
        for method in ("useAction", "sealBreach", "checkQuests"):
            with self.subTest(method=method):
                driver.call(driver.player, method)
                self.assertTrue(driver.record.call_args.kwargs["replay"])
                self.assertEqual(method, driver.record.call_args.args[0]["method"])

    def testDurableNavigationTargetRetainsCoordinatesAfterHandleReleaseWithoutExtraReads(self):
        driver = self.driver()
        point, coordinates, controller = ({"__handle__": name} for name in ("point", "coords", "controller"))
        driver._rawCall.side_effect = lambda handle, method, *args: {
            "createObject": point,
            "setNumericProperty": None,
            "getCoords": coordinates,
            "setTarget": None,
        }[method]
        with tempfile.TemporaryDirectory() as directory:
            driver.action_path = Path(directory) / "actions.jsonl"
            driver.call(controller, "setTarget", driver.player, driver._coordinateHandle((12, 7, 1)))
            actions = [json.loads(line) for line in driver.action_path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(1, len(actions))
        self.assertEqual("setTarget", actions[0]["method"])
        self.assertEqual([12, 7, 1], actions[0]["targetCoordinates"])
        self.assertEqual(6, driver._rawCall.call_count)
        self.assertFalse(driver._ephemeral_handles)
        self.assertFalse(driver._coordinate_values)
        driver.harness._mcp_tool.assert_called_once_with(None, "engine_release_handles", {"handles": ["coords"]})

    def testCastleDefenderSelectionUsesCurrentAuthoredDistanceAndRetainsUnreachableObligations(self):
        from tests.castle_walkthrough import TransitRoutes
        from tests.gameplay_routes_campaigns import castleNearestDefender

        objects = {
            "west": {"coords": (0, 0, 0)},
            "east": {"coords": (4, 0, 0)},
            "disconnected": {"coords": (9, 9, 0)},
        }
        remaining = set(objects)
        walkable = {(x, 0, 0) for x in range(5)} | {(9, 9, 0)}
        portals = TransitRoutes()
        reserved = (20, 20, 0)
        self.assertEqual("west", castleNearestDefender(remaining, objects, walkable, portals, (1, 0, 0), reserved))
        self.assertEqual("east", castleNearestDefender(remaining, objects, walkable, portals, (3, 0, 0), reserved))
        visited = []
        origin = (1, 0, 0)
        while selected := castleNearestDefender(remaining, objects, walkable, portals, origin, reserved):
            visited.append(selected)
            remaining.remove(selected)
            origin = objects[selected]["coords"]
        self.assertEqual(["west", "east"], visited)
        self.assertEqual({"disconnected"}, remaining)

    def testCastleDefenderSelectionUsesWalkableConnectorsAndReservedObjective(self):
        from tests.castle_walkthrough import TransitRoutes
        from tests.gameplay_routes_campaigns import castleNearestDefender

        objects = {"near": {"coords": (2, 0, 0)}, "portal": {"coords": (9, 0, 1)}}
        walkable = {(0, 0, 0), (1, 0, 0), (2, 0, 0), (9, 0, 1)}
        portals = TransitRoutes()
        portals.passages[(0, 0, 0)] = {(9, 0, 1)}
        self.assertEqual("portal", castleNearestDefender(objects, objects, walkable, portals, (0, 0, 0), (20, 0, 0)))
        self.assertEqual("near", castleNearestDefender(objects, objects, walkable, portals, (0, 0, 0), (9, 0, 1)))

    def testFixtureMutationsAreRejectedBeforeDispatch(self):
        driver = self.driver()
        for method in sorted(FORBIDDEN_METHODS):
            with self.subTest(method=method), self.assertRaises(AssertionError):
                driver.call(driver.player, method)
        driver._rawCall.assert_not_called()

    def testStockAndResourceEditsCannotManufactureMarketOrPotionPrerequisites(self):
        for method in ("add", "remove", "takeGold", "takeMana"):
            with self.subTest(method=method):
                driver = self.driver()
                with self.assertRaisesRegex(AssertionError, "Forbidden gameplay fixture mutation"):
                    driver.call({"__handle__": "market"} if method in {"add", "remove"} else driver.player, method)
                driver._rawCall.assert_not_called()

    def testManualMovementIsRejectedEvenForAnAdjacentActualPlayer(self):
        driver = self.driver()
        driver.coords = Mock(return_value=(2, 3, 0))
        for target, destination in (
            (driver.player, (3, 3, 0)),
            (driver.player, (4, 3, 0)),
            ({"__handle__": "npc"}, (3, 3, 0)),
        ):
            with self.subTest(target=target, destination=destination), self.assertRaises(AssertionError):
                driver.call(target, "moveTo", *destination)
        driver._rawCall.assert_not_called()

    def testConsumablesAndEquipmentMustBeOwned(self):
        for method, prefix in (("useItem", ()), ("equipItem", ("weapon",))):
            with self.subTest(method=method):
                driver = self.driver()
                owned, borrowed = {"__handle__": "owned"}, {"__handle__": "shop-stock"}
                driver._rawCall.side_effect = lambda handle, action, *args: [owned] if action == "getItems" else True
                with self.assertRaises(AssertionError):
                    driver.call(driver.player, method, *prefix, borrowed)
                self.assertEqual(["getItems"], [call.args[1] for call in driver._rawCall.call_args_list])
                driver.call(driver.player, method, *prefix, owned)
                driver._rawCall.assert_called_with(driver.player, method, *prefix, owned)

    def testCastleCaptureRejectsRemoteOrNoncanonicalInteractions(self):
        for violation in ("remote", "otherLevel", "otherMap", "detached", "otherPlayer", "notObjective"):
            with self.subTest(violation=violation):
                driver = self.driver()
                marker = {"__handle__": "marker"}
                marker_coords = (
                    (5, 5, 1) if violation == "otherLevel" else (7, 5, 0) if violation == "remote" else (6, 5, 0)
                )
                driver.coords = lambda handle=None: marker_coords if handle == marker else (5, 5, 0)

                def rawCall(handle, method, *args):
                    if method == "getMap":
                        return {"__handle__": "old-map"} if violation == "otherMap" else driver.game_map
                    if method == "getName":
                        return "objective"
                    if method == "getObjectByName":
                        return {"__handle__": "canonical-marker"} if violation == "detached" else marker
                    if method == "getStringProperty":
                        return "" if violation == "notObjective" else "objective"
                    raise AssertionError(("Rejected capture reached native dispatch", method))

                driver._rawCall.side_effect = rawCall
                player = {"__handle__": "npc"} if violation == "otherPlayer" else driver.player
                with self.assertRaises(AssertionError):
                    driver.call(marker, "capture", player)
                self.assertFalse(any(call.args[1] == "capture" for call in driver._rawCall.call_args_list))

    def testCastleCaptureAllowsCanonicalAdjacentPlayerInteraction(self):
        driver = self.driver()
        marker = {"__handle__": "marker"}
        driver.coords = lambda handle=None: (6, 6, 0) if handle == marker else (5, 5, 0)
        values = {
            "getMap": driver.game_map,
            "getName": "objective",
            "getObjectByName": marker,
            "getStringProperty": "objective",
            "capture": False,
        }
        driver._rawCall.side_effect = lambda handle, method, *args: values[method]
        self.assertFalse(driver.call(marker, "capture", driver.player))
        driver._rawCall.assert_called_with(marker, "capture", driver.player)

    def testCastleCaptureAllowlistIsNarrow(self):
        import mcp

        self.assertEqual({"capture"}, mcp.MCP_ALLOWED_HANDLE_METHODS["CastleObjective"])
        self.assertNotIn("capture", mcp.MCP_ALLOWED_HANDLE_METHODS.get("CMapObject", set()))
        self.assertNotIn("capture", mcp.MCP_ALLOWED_HANDLE_METHODS.get("CBuilding", set()))

    def testSuccessfulHotAssertionsDoNotSerializeSnapshots(self):
        driver = self.driver()
        actor = {"__handle__": "enemy"}
        driver._rawCall.side_effect = lambda handle, method, *args: {
            "getObjectByName": actor,
            "getHp": 10,
            "getStringProperty": "",
        }[method]
        driver.snapshot = Mock(side_effect=AssertionError("Unexpected eager snapshot"))
        self.assertEqual(actor, driver.object("enemy"))
        driver.assertSurvival()
        driver.snapshot.assert_not_called()

    def testSuccessfulCombatDoesNotSerializeFailureSnapshot(self):
        driver = self.driver()
        actor = {"__handle__": "enemy"}
        state = {"alive": True, "exp": 0}
        driver.object = Mock(side_effect=lambda name, required=True: actor if state["alive"] else None)
        driver._rawCall.side_effect = lambda handle, method, *args: (
            state["alive"] if method == "isAlive" else state["exp"]
        )

        def defeat(name):
            state.update(alive=False, exp=10)

        driver.navigateTo = defeat
        driver.snapshot = Mock(side_effect=AssertionError("Unexpected eager snapshot"))
        driver.fight("enemy")
        self.assertEqual(1, driver.combats)
        driver.snapshot.assert_not_called()

    def testOrdinaryAdjacentCellIsNotAPortalArrival(self):
        driver = self.driver()
        for arrival in ((4, 5, 0), (5, 5, 0), (6, 5, 0)):
            self.assertFalse(driver._traversedTarget((5, 4, 0), (5, 5, 0), arrival))
        driver._rawCall.assert_not_called()

    def testPortalArrivalRequiresAuthoredNavigationEdge(self):
        driver = self.driver()
        driver._coordinateHandle = Mock(return_value={"__handle__": "point"})
        driver._rawCall.return_value = [(5, 5, 1), (20, 8, 0)]
        self.assertTrue(driver._traversedTarget((5, 4, 0), (5, 5, 0), (5, 5, 1)))
        self.assertTrue(driver._traversedTarget((5, 4, 0), (5, 5, 0), (20, 8, 0)))
        driver._rawCall.return_value = []
        self.assertFalse(driver._traversedTarget((5, 4, 0), (5, 5, 0), (20, 8, 0)))

    def testPositiveMovementCostDoesNotProveAuthoredRelocation(self):
        driver = self.driver()
        driver._coordinateHandle = lambda coords: {"__handle__": "point", "coords": tuple(coords)}
        driver._rawCall.side_effect = lambda handle, method, *args: (7 if method == "lookupNavigationStepCost" else [])
        self.assertFalse(driver._traversedTarget((5, 4, 0), (5, 5, 0), (20, 8, 0)))
        with self.assertRaisesRegex(AssertionError, "Unexpected unauthored relocation"):
            driver._validateMovement((5, 5, 0), (20, 8, 0))
        with self.assertRaisesRegex(AssertionError, "Unexpected unauthored relocation"):
            driver._validateMovement((5, 5, 0), (5, 5, 1))

    def testCandlekeepCompletedQuestRepeatUsesTheVisibleCompletedOption(self):
        from tests.gameplay_routes_candlekeep import complete

        driver = self.driver()
        driver.map_name = "candlekeep"
        driver.case = RouteCase(
            "candlekeep-repeat",
            "candlekeep",
            ("candlekeep",),
            ("candlekeep.quest.firebead.complete", "candlekeep.quest.firebead.repeat"),
            lambda driver: None,
        )
        state = {"completed": False, "exp": 0}
        driver.navigateTo = Mock()
        driver.pump = Mock()
        driver.snapshot = Mock(return_value={})
        driver.gold = Mock(return_value=50)
        driver.number = Mock(return_value=0)
        driver.questNames = lambda completed=False: ["firebeadQuest"] if completed == state["completed"] else []

        def call(handle, method, *args):
            if method == "createObject":
                return {"__handle__": args[0]}
            if method == "getStats":
                return {"__handle__": "stats"}
            if method == "getItems":
                return []
            if method == "getNumericProperty":
                return state["exp"] if args[0] == "exp" else 5
            if method == "invokeCondition":
                return {
                    "canAcceptQuest": False,
                    "canReturnQuest": not state["completed"],
                    "questActive": not state["completed"],
                    "questCompleted": state["completed"],
                }[args[0]]
            if method == "invokeAction":
                if args[0] == "returnQuest":
                    state.update(completed=True, exp=50)
                return
            self.fail((handle, method, args))

        driver.call = call
        complete(driver, "firebead")
        self.assertEqual(4, driver.actions[-1]["option"])
        self.assertEqual("talk", driver.actions[-1]["action"])
        self.assertEqual(set(driver.case.branches), set(driver.branches))

    def candlekeepTimeoutDriver(self, *, before=None, after=None):
        driver = self.driver()
        driver.map_name = "candlekeep"
        driver.case = RouteCase(
            "candlekeep-timeout",
            "candlekeep",
            ("candlekeep",),
            ("candlekeep.training.timedExit",),
            lambda driver: None,
        )
        objects = {name: {"__handle__": name} for name in ("obe", "trainingEntrance")}
        state = {
            "coords": (27, 44, 1),
            "turn": 1000,
            "alive": True,
            "candlekeep_trainingStage": "active",
            "candlekeepTrainingAccepted": True,
            "candlekeepTrainingTurns": 119,
            "candlekeepTrainingTurnLimit": 120,
            "candlekeepTrainingTimedOut": False,
            "candlekeepTrainingForcedExit": False,
            "candlekeepTrainingDefeatPending": False,
            "candlekeepPortalGuard": "",
            "candlekeepTrainingInventoryNames": '["sword"]',
            "candlekeepTrainingEquipment": '{"0":"sword"}',
            "candlekeepTrainingAffiliation": "heroes",
            "affiliation": "candlekeepTraining",
            "items": [{"__handle__": "sword", "name": "sword"}],
            "equipped": {"0": {"__handle__": "sword", "name": "sword"}},
        }
        state.update(before or {})
        driver.assertSurvival = Mock()
        driver.recover = Mock()
        driver.pump = Mock()
        driver.snapshot = Mock(return_value={})
        driver._hasNavigationEdge = Mock(return_value=False)
        driver.coords = lambda actor=None: (
            state["coords"]
            if actor is None or actor == driver.player
            else (38, 44, 0) if actor == objects["trainingEntrance"] else (27, 44, 1)
        )

        def call(handle, method, *args):
            if method == "getObjectByName":
                return objects.get(args[0])
            if method == "isAlive":
                return state["alive"]
            if method == "getName":
                return handle["name"]
            if method == "getItems":
                return state["items"]
            if method == "getEquipped":
                return state["equipped"]
            if method == "getBoolProperty" and handle != driver.game_map:
                return handle.get(args[0], False)
            if method in {"getBoolProperty", "getNumericProperty", "getStringProperty"}:
                return state.get(args[0], False if method == "getBoolProperty" else 0)
            if method == "getTurn":
                return state["turn"]
            if method == "move":
                state.update(
                    coords=(38, 44, 0),
                    turn=1001,
                    candlekeep_trainingStage="abandoned",
                    candlekeepTrainingTurns=120,
                    candlekeepTrainingTimedOut=True,
                    candlekeepTrainingForcedExit=True,
                    candlekeepPortalGuard="",
                    affiliation="heroes",
                )
                state.update(after or {})
                return
            self.fail((handle, method, args))

        driver.call = call
        return driver, state, objects

    def testCandlekeepTimeoutRelocationRequiresTheObservedTimerAndCleanupTransition(self):
        driver, state, _objects = self.candlekeepTimeoutDriver()
        driver.tick()
        self.assertEqual((38, 44, 0), state["coords"])
        self.assertEqual(1, driver.turns)
        self.assertEqual("candlekeepTrainingTimeout", driver.actions[-1]["scriptedMovement"])

    def testCandlekeepTimeoutWitnessCannotPermitAnUnrelatedOrIncompleteRelocation(self):
        mutations = (
            ({"candlekeep_trainingStage": "idle"}, {}),
            ({"candlekeepTrainingTurns": 118}, {}),
            ({"candlekeepTrainingTurnLimit": 121}, {}),
            ({"candlekeepTrainingTimedOut": True}, {}),
            ({"candlekeepTrainingForcedExit": True}, {}),
            ({"candlekeepTrainingAccepted": False}, {}),
            ({"candlekeepTrainingDefeatPending": True}, {}),
            ({"alive": False}, {}),
            ({}, {"candlekeepTrainingTurns": 121}),
            ({}, {"candlekeep_trainingStage": "active"}),
            ({}, {"candlekeepTrainingTimedOut": False}),
            ({}, {"candlekeepTrainingForcedExit": False}),
            ({}, {"candlekeepTrainingDefeatPending": True}),
            ({}, {"candlekeepPortalGuard": "otherPortal"}),
            ({}, {"coords": (39, 44, 0)}),
            ({}, {"affiliation": "candlekeepTraining"}),
            ({}, {"items": [], "equipped": {}}),
            ({}, {"equipped": {}}),
            ({}, {"items": [{"__handle__": "loan", "plugin_candlekeepTemporary": True}]}),
            ({}, {"equipped": {"0": {"__handle__": "loan", "plugin_candlekeepTemporary": True}}}),
        )
        for before, after in mutations:
            with self.subTest(before=before, after=after):
                driver, _state, _objects = self.candlekeepTimeoutDriver(before=before, after=after)
                with self.assertRaisesRegex(AssertionError, "Unexpected unauthored relocation"):
                    driver.tick()
        for missing in ("obe", "trainingEntrance"):
            with self.subTest(missing=missing):
                driver, _state, objects = self.candlekeepTimeoutDriver()
                del objects[missing]
                with self.assertRaisesRegex(AssertionError, "Unexpected unauthored relocation"):
                    driver.tick()
        driver, _state, _objects = self.candlekeepTimeoutDriver()
        driver.case = RouteCase("other", "other", ("candlekeep",), ("other.branch",), lambda driver: None)
        with self.assertRaisesRegex(AssertionError, "Unexpected unauthored relocation"):
            driver.tick()
        for remaining in ("arkanis", "trainingFoe1"):
            with self.subTest(remaining=remaining):
                driver, _state, objects = self.candlekeepTimeoutDriver()
                objects[remaining] = {"__handle__": remaining}
                with self.assertRaisesRegex(AssertionError, "Unexpected unauthored relocation"):
                    driver.tick()

    def testMovementValidationAllowsCardinalStepAndRequiresEnabledDirectionalNeighborsForTransit(self):
        driver = self.driver()
        driver._coordinateHandle = lambda coords: {"__handle__": "point", "coords": tuple(coords)}
        origin, entrance, arrival = (5, 5, 0), (6, 5, 0), (20, 8, 1)
        for adjacent in (origin, entrance, (4, 5, 0), (5, 4, 0), (5, 6, 0)):
            driver._validateMovement(origin, adjacent)
        driver._rawCall.assert_not_called()
        driver._rawCall.side_effect = lambda handle, method, *args: ([arrival] if args[0]["coords"] == entrance else [])
        driver._validateMovement(origin, arrival)
        self.assertTrue(driver._traversedTarget(origin, entrance, arrival))
        self.assertFalse(driver._traversedTarget((20, 7, 1), arrival, entrance))
        driver._rawCall.side_effect = lambda handle, method, *args: [
            (args[0]["coords"][0] + 1, args[0]["coords"][1], args[0]["coords"][2])
        ]
        with self.assertRaisesRegex(AssertionError, "Unexpected unauthored relocation"):
            driver._validateMovement(origin, (7, 5, 0))

    def testMcpQuestPanelTextUsesReadonlyNativeShapedDispatchOnly(self):
        import mcp

        denied = (
            "setText",
            "setTrackedQuest",
            "showActive",
            "showCompleted",
            "showHistory",
            "trackSelectedQuest",
            "refreshFromQuestsChanged",
            "questCallback",
            "_privateText",
        )
        denied_reads = []

        class CGameObject:
            pass

        class CGameGraphicsObject(CGameObject):
            pass

        class CGamePanel(CGameGraphicsObject):
            @property
            def getText(self):
                denied_reads.append("basePanel.getText")
                raise AssertionError("Base panels must not gain the quest text getter")

        class CGameQuestPanel(CGamePanel):
            def __init__(self):
                self.text = "first owned journal"
                self.gui_reads = []

            def __getattribute__(self, name):
                if name in denied:
                    denied_reads.append(name)
                    raise AssertionError("Denied panel method was accessed: " + name)
                return object.__getattribute__(self, name)

            def getText(self, gui):
                self.gui_reads.append(gui)
                return self.text

        class DerivedQuestPanel(CGameQuestPanel):
            pass

        class CQuest(CGameObject):
            @property
            def getText(self):
                denied_reads.append("quest.getText")
                raise AssertionError("Quest values must not gain a panel getter")

        panel, derived, gui = CGameQuestPanel(), DerivedQuestPanel(), object()
        server = mcp.EngineMcpServer(Path("."), Path("unused-native-build"))
        server.handles.update(panel=panel, derived=derived, gui=gui, base=CGamePanel(), quest=CQuest())
        try:
            for text in ("first owned journal", "updated owned journal"):
                panel.text = text
                response = server._engine_handle_call(
                    {"handle": "panel", "method": "getText", "args": [{"__handle__": "gui"}]}
                )
                self.assertFalse(response["isError"], response)
                self.assertEqual(text, response["structuredContent"]["result"])
            response = server._engine_handle_call(
                {"handle": "derived", "method": "getText", "args": [{"__handle__": "gui"}]}
            )
            self.assertFalse(response["isError"], response)
            self.assertEqual("first owned journal", response["structuredContent"]["result"])
            self.assertEqual([gui, gui], panel.gui_reads)
            self.assertEqual([gui], derived.gui_reads)
            for handle, method in [("panel", name) for name in denied] + [("base", "getText"), ("quest", "getText")]:
                with self.subTest(handle=handle, method=method):
                    response = server._engine_handle_call(
                        {"handle": handle, "method": method, "args": [{"__handle__": "gui"}]}
                    )
                    self.assertTrue(response["isError"], response)
                    self.assertIn("not exported", response["structuredContent"]["error"])
            self.assertEqual([], denied_reads)
            self.assertEqual([gui, gui], panel.gui_reads)
            self.assertEqual({"getText"}, mcp.MCP_ALLOWED_HANDLE_METHODS["CGameQuestPanel"])
        finally:
            server.close()

    def testMcpMapBindingEpochUsesReadonlyGameDispatchWithoutExposingMutation(self):
        import mcp

        denied = ("setMapBindingEpoch", "setMap", "post", "runUiFlowLater", "_privateEpoch")
        denied_reads = []

        class CGame:
            def __init__(self):
                self.epoch = 7
                self.reads = 0

            def __getattribute__(self, name):
                if name in denied:
                    denied_reads.append(name)
                    raise AssertionError("Denied game method was accessed: " + name)
                return object.__getattribute__(self, name)

            def getMapBindingEpoch(self):
                self.reads += 1
                return self.epoch

        class CMap:
            def getMapBindingEpoch(self):
                raise AssertionError("The epoch getter must remain specific to game handles")

        game = CGame()
        server = mcp.EngineMcpServer(Path("."), Path("unused-native-build"))
        server.handles.update(game=game, other=CMap())
        try:
            for epoch in (7, 8):
                game.epoch = epoch
                response = server._engine_handle_call({"handle": "game", "method": "getMapBindingEpoch"})
                self.assertFalse(response["isError"], response)
                self.assertEqual(epoch, response["structuredContent"]["result"])
            self.assertEqual(2, game.reads)
            for method in denied:
                with self.subTest(method=method):
                    response = server._engine_handle_call({"handle": "game", "method": method})
                    self.assertTrue(response["isError"], response)
                    self.assertIn("not exported", response["structuredContent"]["error"])
            response = server._engine_handle_call({"handle": "other", "method": "getMapBindingEpoch"})
            self.assertTrue(response["isError"], response)
            self.assertIn("not exported", response["structuredContent"]["error"])
            self.assertEqual([], denied_reads)
            self.assertEqual(2, game.reads)
        finally:
            server.close()

    def testMcpNavigationNeighborsExposeOnlyCoordinateValuesWithoutLeakingHandles(self):
        import mcp

        neighbors = [SimpleNamespace(x=6, y=5, z=0), SimpleNamespace(x=20, y=8, z=1)]
        native_map = type("CMap", (), {"getNavigationNeighbors": lambda self, coords: neighbors})()
        server = mcp.EngineMcpServer(Path("."), Path("."))
        map_handle = server._serialize_result(native_map)
        source_handle = server._serialize_result(SimpleNamespace(x=5, y=5, z=0))
        baseline = len(server.handles)
        result = server._engine_handle_call(
            {"handle": map_handle["__handle__"], "method": "getNavigationNeighbors", "args": [source_handle]}
        )
        self.assertFalse(result["isError"])
        self.assertEqual([[6, 5, 0], [20, 8, 1]], result["structuredContent"]["result"])
        self.assertEqual(baseline, len(server.handles))
        self.assertIn("getNavigationNeighbors", mcp.MCP_ALLOWED_HANDLE_METHODS["CMap"])
        for mutation in ("registerNavigationEdge", "unregisterNavigationEdgesForObject"):
            self.assertNotIn(mutation, mcp.MCP_ALLOWED_HANDLE_METHODS["CMap"])
        neighbors.append(SimpleNamespace(x="bad", y=8, z=1))
        result = server._engine_handle_call(
            {"handle": map_handle["__handle__"], "method": "getNavigationNeighbors", "args": [source_handle]}
        )
        self.assertTrue(result["isError"])
        self.assertEqual(baseline, len(server.handles))

    def testCanStepReleasesItsTemporaryCoordinatesOnSuccessAndFailure(self):
        for failure in (False, True):
            with self.subTest(failure=failure):
                driver = self.driver()
                point = {"__handle__": "coords"}
                driver._coordinateHandle = Mock(return_value=point)
                driver._ephemeral_handles.add("coords")
                driver._rawCall.side_effect = RuntimeError("native failed") if failure else None
                driver._rawCall.return_value = True
                if failure:
                    with self.assertRaisesRegex(RuntimeError, "native failed"):
                        driver.canStep((5, 6, 0))
                else:
                    self.assertTrue(driver.canStep((5, 6, 0)))
                driver._coordinateHandle.assert_called_once_with((5, 6, 0))
                driver._rawCall.assert_called_once_with(driver.game_map, "canStep", point)
                driver.harness._mcp_tool.assert_called_once_with(
                    None, "engine_release_handles", {"handles": ["coords"]}
                )
                self.assertFalse(driver._ephemeral_handles)

    def testNavigateCoordsReachesTargetRatherThanStoppingAdjacent(self):
        driver = self.driver()
        position = [0, 0, 0]
        driver.coords = lambda handle=None: tuple(position)
        driver._coordinateHandle = Mock(return_value={"__handle__": "point"})
        controller = {"__handle__": "controller"}
        driver._rawCall.side_effect = lambda handle, method, *args: (
            controller if method == "getController" else [] if method == "getNavigationNeighbors" else 0
        )

        def advance():
            position[0] += 1

        driver.tick = Mock(side_effect=advance)
        driver.step = Mock(side_effect=AssertionError("Ordinary navigation switched to legacy adjacent steps"))
        driver.snapshot = Mock(side_effect=AssertionError("Unexpected eager snapshot"))
        driver.navigateCoords((3, 0, 0))
        self.assertEqual((3, 0, 0), driver.coords())
        self.assertEqual(3, driver.tick.call_count)
        driver.snapshot.assert_not_called()
        driver.step.assert_not_called()
        self.assertEqual(1, sum(call.args[1] == "setTarget" for call in driver._rawCall.call_args_list))

    def testNavigateCoordsAcceptsOnlyATargetReachedWithinTheExactNativeTickLimit(self):
        for distance, budget, reached in ((1, 1, True), (3, 3, True), (2, 1, False)):
            with self.subTest(distance=distance, budget=budget, reached=reached):
                driver = self.driver()
                position = [0, 0, 0]
                target = (distance, 0, 0)
                controller = {"__handle__": "controller"}
                driver.coords = lambda handle=None: tuple(position)
                driver._coordinateHandle = lambda coords: {"__handle__": "point", "coords": tuple(coords)}

                def rawCall(owner, method, *args):
                    if method == "getController":
                        self.assertEqual(driver.player, owner)
                        return controller
                    if method == "setTarget":
                        self.assertEqual(controller, owner)
                        self.assertEqual(driver.player, args[0])
                        self.assertEqual(target, args[1]["coords"])
                        return None
                    if method == "getNavigationNeighbors":
                        self.assertEqual(driver.game_map, owner)
                        return []
                    self.fail(("Unexpected coordinate navigation API", owner, method, args))

                def advance():
                    position[0] += 1

                driver._rawCall.side_effect = rawCall
                driver.tick = Mock(side_effect=advance)
                driver.snapshot = Mock(side_effect=lambda: {"coords": tuple(position)})
                if reached:
                    driver.navigateCoords(target, limit=budget)
                    self.assertEqual(target, driver.coords())
                    driver.snapshot.assert_not_called()
                else:
                    with self.assertRaisesRegex(AssertionError, "Native route budget exhausted"):
                        driver.navigateCoords(target, limit=budget)
                    self.assertNotEqual(target, driver.coords())
                    driver.snapshot.assert_called_once()
                self.assertEqual(budget, driver.tick.call_count, "The exact tick limit must not be extended")
                self.assertEqual(budget, driver.steps)
                self.assertEqual(1, sum(call.args[1] == "setTarget" for call in driver._rawCall.call_args_list))

    def testApproachingAWrappedBorderIsNotAPortalCrossing(self):
        target, border, start = (0, 0, 0), (0, 25, 0), (0, 24, 0)
        landing = (16, 3, 0)
        for navigation in ("coordinates", "object"):
            for destination in (target, landing):
                with self.subTest(navigation=navigation, destination=destination):
                    driver = self.driver()
                    actor, controller = ({"__handle__": name} for name in ("target", "controller"))
                    steps = iter((border, destination))
                    position = list(start)
                    driver.object = Mock(return_value=actor)
                    driver.coords = lambda handle=None: target if handle == actor else tuple(position)
                    driver._coordinateHandle = lambda coords: {"__handle__": "point", "coords": tuple(coords)}
                    neighbors = {start: [border], border: [start, target], target: [border, landing]}

                    def rawCall(owner, method, *args):
                        if method == "getNavigationNeighbors":
                            return neighbors[args[0]["coords"]]
                        if method == "getCoords":
                            return {"__handle__": "targetCoords", "coords": target}
                        if method == "getBoolProperty":
                            return False
                        if method == "getController":
                            return controller
                        if method == "setTarget":
                            self.assertEqual(target, args[-1]["coords"])
                            return None
                        self.fail((owner, method, args))

                    def advance():
                        position[:] = next(steps)

                    driver._rawCall.side_effect = rawCall
                    driver.tick = Mock(side_effect=advance)
                    if navigation == "coordinates":
                        driver.navigateCoords(target, limit=2)
                    else:
                        driver.navigateTo("target")
                    self.assertEqual(destination, driver.coords())
                    self.assertEqual(2, driver.steps)

    def testNavigateCoordsKeepsFinalTickMapAndAuthoredPortalTransitions(self):
        for map_changed in (False, True):
            with self.subTest(map_changed=map_changed):
                driver = self.driver()
                position = [0, 0, 0]
                driver.coords = lambda handle=None: tuple(position)
                driver._coordinateHandle = lambda coords: {"__handle__": "point", "coords": tuple(coords)}
                controller = {"__handle__": "controller"}
                driver._rawCall.side_effect = lambda owner, method, *args: (
                    controller if method == "getController" else None
                )

                def advance():
                    position[:] = [10, 0, 1]
                    if map_changed:
                        driver.map_name = "destination"

                driver.tick = Mock(side_effect=advance)
                driver._traversedTarget = Mock(return_value=True)
                driver.snapshot = Mock()
                driver.navigateCoords((1, 0, 0), limit=1)
                self.assertEqual(1, driver.tick.call_count)
                self.assertEqual(1, driver.steps)
                driver.snapshot.assert_not_called()
                if map_changed:
                    driver._traversedTarget.assert_not_called()
                else:
                    driver._traversedTarget.assert_called_once_with((0, 0, 0), (1, 0, 0), (10, 0, 1))

    def testDiagonalConnectorCombatRestorationCannotCountAsActualTraversal(self):
        from tests.castle_walkthrough import authoredMap

        objects = authoredMap("castleHomecoming")[1]
        destination = objects["castleHomecomingPortal27A"]["coords"]
        origin = objects["castleHomecomingPortal27B"]["coords"]
        self.assertEqual(destination, objects["castleHomecomingEncounter963"]["coords"])
        self.assertEqual("diagonalPassage", objects["castleHomecomingPortal27A"]["properties"]["campaign_portalKind"])
        for navigation in ("coordinates", "object"):
            with self.subTest(navigation=navigation):
                driver = self.driver()
                position = list(origin)
                state = {"path": False, "enemyAlive": True}
                actor, controller = ({"__handle__": name} for name in ("portal", "controller"))
                driver.object = Mock(return_value=actor)
                driver.coords = lambda handle=None: destination if handle == actor else tuple(position)
                driver._coordinateHandle = lambda coords: {"__handle__": "point", "coords": tuple(coords)}

                def rawCall(handle, method, *args):
                    if method == "getBoolProperty":
                        return False
                    if method == "getController":
                        return controller
                    if method == "getCoords":
                        return {"__handle__": "target", "coords": destination}
                    if method == "getNavigationNeighbors":
                        return [origin]  # The reverse diagonal edge is real, but no movement occurred.
                    if method == "setTarget":
                        self.assertEqual(destination, args[-1]["coords"])
                        state["path"] = True
                        return
                    raise AssertionError((method, args))

                def advance():
                    self.assertTrue(state["path"])
                    if state["enemyAlive"]:
                        # Native victory restores the pre-combat origin and interrupts the path.
                        state.update(enemyAlive=False, path=False)
                    else:
                        position[:] = destination

                driver._rawCall.side_effect = rawCall
                driver.tick = Mock(side_effect=advance)
                driver.step = Mock(side_effect=AssertionError("Navigation bypassed the native controller"))
                driver.snapshot = Mock(return_value={"coords": origin})
                if navigation == "coordinates":
                    driver.navigateCoords(destination)
                else:
                    driver.navigateTo("castleHomecomingPortal27A")
                self.assertEqual(destination, driver.coords())
                self.assertEqual(2, driver.tick.call_count)
                self.assertEqual(2, sum(call.args[1] == "setTarget" for call in driver._rawCall.call_args_list))
                driver.step.assert_not_called()
                driver.snapshot.assert_not_called()

    def perimeterPursuitDriver(self, npc):
        driver = self.driver()
        actor, controller = ({"__handle__": name} for name in ("moving-actor", "controller"))
        cycle = (
            [(x, 0, 0) for x in range(4)]
            + [(3, y, 0) for y in range(1, 4)]
            + [(x, 3, 0) for x in range(2, -1, -1)]
            + [(0, y, 0) for y in range(2, 0, -1)]
        )
        walkable = {(x, y, 0) for x in range(4) for y in range(4)}
        state = {"position": (0, 0, 0), "actorIndex": 2, "path": [], "targets": [], "turns": 0}
        driver.object = Mock(return_value=actor)
        driver.coords = lambda handle=None: cycle[state["actorIndex"]] if handle == actor else state["position"]
        driver.snapshot = lambda: {"coords": state["position"], "turn": state["turns"]}
        driver._traversedTarget = Mock(return_value=False)

        def rawCall(handle, method, *args):
            if method == "getBoolProperty":
                self.assertEqual((actor, ("npc",)), (handle, args))
                return npc
            if method == "getController":
                return controller
            if method == "getCoords":
                return {"__handle__": "actor-coords", "coords": driver.coords(actor)}
            if method == "setTarget":
                destination = args[-1]["coords"]
                state["targets"].append((state["turns"], state["position"], destination))
                state["path"] = [
                    arrival for _, arrival in shortestRoute(walkable, TransitRoutes(), state["position"], destination)
                ]
                return
            self.fail(("Unexpected pursuit call", handle, method, args))

        def advance():
            state["turns"] += 1
            state["actorIndex"] = (state["actorIndex"] + 1) % len(cycle)
            if state["path"]:
                state["position"] = state["path"].pop(0)

        driver._rawCall.side_effect = rawCall
        driver.tick = Mock(side_effect=advance)
        driver.step = Mock(side_effect=AssertionError("Pursuit bypassed the native controller"))
        return driver, state, actor

    def testMovingNpcRetargetsChangedDestinationAndReachesActualSameCell(self):
        with tempfile.TemporaryDirectory() as directory:
            driver, state, actor, identities = self.nativeNpcEntryDriver(directory)
            perimeter, perimeter_state, perimeter_actor = self.perimeterPursuitDriver(True)
            driver.coords = lambda handle=None: perimeter.coords(perimeter_actor if handle == actor else handle)
            original_advance = perimeter.tick.side_effect

            def advance():
                before = driver.coords()
                original_advance()
                state.update(perimeter_state)
                records = []
                if driver.coords() == driver.coords(actor) and driver.coords() != before:
                    contact = dict(zip("xyz", driver.coords()))
                    records.append(
                        {
                            "event": "object_entered",
                            "map": driver.map_name,
                            "target": {**identities["moving-actor"], "isPlayer": False},
                            "cause": {**identities["player"], "isPlayer": True},
                            "targetCoords": contact,
                            "causeCoords": contact,
                        }
                    )
                self.appendNpcRecords(driver, state, records or [{"event": "movement"}])

            original_call = driver._rawCall.side_effect

            def rawCall(handle, method, *args):
                if method == "setTarget":
                    return perimeter._rawCall(perimeter_actor, method, *args)
                if method == "getCoords":
                    return {"__handle__": "actor-coords", "coords": driver.coords(actor)}
                return original_call(handle, method, *args)

            driver._rawCall.side_effect = rawCall
            driver.tick = Mock(side_effect=advance)
            driver.navigateTo("ritualWitness")
            self.assertEqual(driver.coords(actor), driver.coords())
            self.assertEqual((8, 8), (state["turns"], driver.steps))
            self.assertTrue(
                any(
                    turn > 0 and position != state["targets"][index - 1][2]
                    for index, (turn, position, _) in enumerate(state["targets"])
                    if index
                )
            )
            driver.step.assert_not_called()

    def nativeNpcEntryDriver(self, directory, *, player_first=True, change=None):
        driver, state, actor = self.perimeterPursuitDriver(True)
        cycle = ((1, 0, 0), (2, 0, 0))
        state.update(actorIndex=0, seq=0, visits=[], blocked=set())
        driver.coords = lambda handle=None: cycle[state["actorIndex"]] if handle == actor else state["position"]
        driver._coordinateHandle = lambda coords: {"__handle__": "unit-coordinate", "coords": tuple(coords)}
        driver.trace_path = Path(directory) / "native.trace.jsonl"
        driver.trace_path.write_text("", encoding="utf-8")
        original_call = driver._rawCall.side_effect
        identities = {
            actor["__handle__"]: {
                "id": "ritualWitness",
                "name": "ritualWitness",
                "typeId": "ritualWitness",
                "type": "CCreature",
            },
            driver.player["__handle__"]: {"id": "Wayfarer", "name": "player", "typeId": "Wayfarer", "type": "CPlayer"},
        }

        def rawCall(handle, method, *args):
            if method == "getNavigationNeighbors":
                x, y, z = args[-1]["coords"]
                return [(x + dx, y + dy, z) for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))]
            if method == "canStep":
                coords = args[-1]["coords"]
                return coords in {(x, y, 0) for x in range(4) for y in range(4)} and coords not in state["blocked"]
            if method in {"getName", "getTypeId", "getType"}:
                return identities[handle["__handle__"]][
                    {"getName": "name", "getTypeId": "typeId", "getType": "type"}[method]
                ]
            return original_call(handle, method, *args)

        def advance():
            before = state["position"]
            state["turns"] += 1
            if not player_first:
                state["actorIndex"] = (state["actorIndex"] + 1) % len(cycle)
            if state["path"]:
                state["position"] = state["path"].pop(0)
            state["seq"] += 1
            record = {"seq": state["seq"], "event": "movement"}
            if state["position"] != before and state["position"] == cycle[state["actorIndex"]]:
                state["visits"].append(state["turns"])
                contact = dict(zip("xyz", state["position"]))
                record.update(
                    event="object_entered",
                    map=driver.map_name,
                    target={**identities[actor["__handle__"]], "isPlayer": False},
                    cause={**identities[driver.player["__handle__"]], "isPlayer": True},
                    targetCoords=contact,
                    causeCoords=dict(contact),
                )
                if change:
                    change(record)
            if player_first:
                state["actorIndex"] = (state["actorIndex"] + 1) % len(cycle)
            with driver.trace_path.open("a", encoding="utf-8") as output:
                output.write(json.dumps(record) + "\n")
            driver.assertNativeCombatOutcomes()

        driver._rawCall.side_effect = rawCall
        driver.tick = Mock(side_effect=advance)
        return driver, state, actor, identities

    def appendNpcRecords(self, driver, state, records):
        with driver.trace_path.open("a", encoding="utf-8") as output:
            for record in records:
                state["seq"] += 1
                output.write(json.dumps({"seq": state["seq"], **record}) + "\n")
        driver.assertNativeCombatOutcomes()

    def completedNpcContactDriver(self, directory):
        driver, state, actor, identities = self.nativeNpcEntryDriver(directory)

        def advance():
            before = state["position"]
            state["turns"] += 1
            if state["path"]:
                state["position"] = state["path"].pop(0)
            contact = dict(zip("xyz", state["position"]))
            records = [
                {
                    "event": "movement",
                    "map": driver.map_name,
                    "object": {**identities["player"], "isPlayer": True},
                    "from": dict(zip("xyz", before)),
                    "to": contact,
                }
            ]
            if state["position"] != before and driver.coords(actor) == state["position"]:
                records.append(
                    {
                        "event": "object_entered",
                        "map": driver.map_name,
                        "target": {**identities["moving-actor"], "isPlayer": False},
                        "cause": {**identities["player"], "isPlayer": True},
                        "targetCoords": contact,
                        "causeCoords": contact,
                    }
                )
            self.appendNpcRecords(
                driver,
                state,
                records,
            )

        driver.tick = Mock(side_effect=advance)
        return driver, state, actor, identities

    def npcOverlapDriver(self, directory, *, initial=True):
        driver, state, actor, identities = self.nativeNpcEntryDriver(directory)
        state.update(position=(1 if initial else 0, 0, 0), npcPosition=(1 if initial else 2, 0, 0))
        driver.coords = lambda handle=None: state["npcPosition"] if handle == actor else state["position"]
        contact = {"x": 1, "y": 0, "z": 0}
        npc_entry = {
            "event": "object_entered",
            "map": driver.map_name,
            "target": {**identities["player"], "isPlayer": True},
            "cause": {**identities["moving-actor"], "isPlayer": False},
            "targetCoords": contact,
            "causeCoords": contact,
        }
        if initial:
            self.appendNpcRecords(driver, state, [npc_entry])

        def advance():
            state["turns"] += 1
            if not initial and state["turns"] == 1:
                before = state["position"]
                if state["path"]:
                    state["position"] = state["path"].pop(0)
                self.assertEqual((1, 0, 0), state["position"])
                state["npcPosition"] = (1, 0, 0)
                self.appendNpcRecords(
                    driver,
                    state,
                    [
                        {
                            "event": "movement",
                            "map": driver.map_name,
                            "object": {**identities["player"], "isPlayer": True},
                            "from": dict(zip("xyz", before)),
                            "to": contact,
                        },
                        {
                            "event": "movement",
                            "map": driver.map_name,
                            "object": {**identities["moving-actor"], "isPlayer": False},
                            "from": {"x": 2, "y": 0, "z": 0},
                            "to": contact,
                        },
                        npc_entry,
                    ],
                )
                return
            before = state["position"]
            if state["path"]:
                state["position"] = state["path"].pop(0)
            records = [
                {
                    "event": "movement",
                    "map": driver.map_name,
                    "object": {**identities["player"], "isPlayer": True},
                    "from": dict(zip("xyz", before)),
                    "to": dict(zip("xyz", state["position"])),
                }
            ]
            if state["position"] != before and state["position"] == state["npcPosition"]:
                records.append(
                    {
                        "event": "object_entered",
                        "map": driver.map_name,
                        "target": {**identities["moving-actor"], "isPlayer": False},
                        "cause": {**identities["player"], "isPlayer": True},
                        "targetCoords": dict(zip("xyz", state["position"])),
                        "causeCoords": dict(zip("xyz", state["position"])),
                    }
                )
            self.appendNpcRecords(driver, state, records)

        driver.tick = Mock(side_effect=advance)
        return driver, state, actor, identities

    def testNpcCausedOverlapRequiresRealNativeDepartureAndNewPlayerEntry(self):
        for initial in (True, False):
            with self.subTest(initial=initial), tempfile.TemporaryDirectory() as directory:
                driver, state, actor, _ = self.npcOverlapDriver(directory, initial=initial)
                after_tick = Mock()
                driver.navigateTo("ritualWitness", after_tick=after_tick)
                self.assertEqual(3 + int(not initial), state["turns"])
                self.assertEqual(2 + int(not initial), driver.steps)
                self.assertEqual((1, 0, 0), driver.coords())
                self.assertEqual(driver.coords(actor), driver.coords())
                self.assertEqual([(2, 0, 0), (1, 0, 0)], [target for _turn, _origin, target in state["targets"][-2:]])
                self.assertEqual(
                    1, len(driver._player_entries), "NPC-caused overlap cannot become player-entry evidence"
                )
                self.assertTrue(driver._player_entries[0]["cause"]["isPlayer"])
                self.assertEqual(2 + int(not initial), after_tick.call_count)
                driver.step.assert_not_called()

    def testNpcReentryFiltersWalkablePortalsBeforeRequestingNativeMovement(self):
        for safe_neighbor in ((0, 0, 0), None):
            with self.subTest(safe_neighbor=safe_neighbor), tempfile.TemporaryDirectory() as directory:
                driver, state, _actor, _ = self.npcOverlapDriver(directory)
                if safe_neighbor:
                    driver.navigateTo("ritualWitness", can_depart=lambda point: point == safe_neighbor)
                    self.assertEqual([(1, 0, 0), safe_neighbor, (1, 0, 0)], [point for _, _, point in state["targets"]])
                    self.assertEqual((2, 1), (driver.steps, len(driver._player_entries)))
                else:
                    with self.assertRaisesRegex(AssertionError, "No authored NPC re-entry departure"):
                        driver.navigateTo("ritualWitness", can_depart=lambda point: False)
                    self.assertEqual((0, 0), (driver.steps, len(driver._player_entries)))

    def testNpcDepartureReplansARealBlockedTargetWithoutCountingTheStationaryAttempt(self):
        with tempfile.TemporaryDirectory() as directory:
            driver, state, _actor, _ = self.npcOverlapDriver(directory)
            advance = driver.tick.side_effect

            def blockFirstTarget():
                if state["path"] and not state["blocked"]:
                    state["turns"] += 1
                    state["blocked"].add(state["path"][0])
                    state["path"].clear()
                    return
                advance()

            driver.tick.side_effect = blockFirstTarget
            driver.navigateTo("ritualWitness")
            self.assertEqual((4, 2), (state["turns"], driver.steps))
            self.assertEqual(
                [(1, 0, 0), (2, 0, 0), (0, 0, 0), (1, 0, 0)], [target for _turn, _origin, target in state["targets"]]
            )
            self.assertEqual(1, len(driver._player_entries))
            driver.step.assert_not_called()

    def testNpcDepartureCannotPassWithBlockedNeighborsOrTwentyFourStationaryTurns(self):
        for blocked in (True, False):
            with self.subTest(blocked=blocked), tempfile.TemporaryDirectory() as directory:
                driver, state, _actor, _ = self.npcOverlapDriver(directory)
                if blocked:
                    state["blocked"].update(((2, 0, 0), (0, 0, 0), (1, 1, 0)))
                driver.tick.side_effect = lambda: state.__setitem__("turns", state["turns"] + 1)
                message = "No authored NPC re-entry departure" if blocked else "Could not approach authored object"
                with self.assertRaisesRegex(AssertionError, message):
                    driver.navigateTo("ritualWitness")
                self.assertEqual(1 if blocked else 24, state["turns"])
                self.assertEqual(0, driver.steps)
                self.assertEqual([], list(driver._player_entries))
                driver.step.assert_not_called()

    def testNpcFollowingPlayerOntoEveryDepartureCellNeverCountsAsPlayerEntry(self):
        with tempfile.TemporaryDirectory() as directory:
            driver, state, _actor, identities = self.npcOverlapDriver(directory)

            def followPlayer():
                before, npc_before = state["position"], state["npcPosition"]
                state["turns"] += 1
                if state["path"]:
                    state["position"] = state["path"].pop(0)
                state["npcPosition"] = state["position"]
                contact = dict(zip("xyz", state["position"]))
                self.appendNpcRecords(
                    driver,
                    state,
                    [
                        {
                            "event": "movement",
                            "map": driver.map_name,
                            "object": {**identities["player"], "isPlayer": True},
                            "from": dict(zip("xyz", before)),
                            "to": contact,
                        },
                        {
                            "event": "movement",
                            "map": driver.map_name,
                            "object": {**identities["moving-actor"], "isPlayer": False},
                            "from": dict(zip("xyz", npc_before)),
                            "to": contact,
                        },
                        {
                            "event": "object_entered",
                            "map": driver.map_name,
                            "target": {**identities["player"], "isPlayer": True},
                            "cause": {**identities["moving-actor"], "isPlayer": False},
                            "targetCoords": contact,
                            "causeCoords": contact,
                        },
                    ],
                )

            driver.tick.side_effect = followPlayer
            after_tick = Mock()
            with self.assertRaisesRegex(AssertionError, "Authored route budget exhausted"):
                driver.navigateTo("ritualWitness", after_tick=after_tick)
            self.assertEqual((128, 64, 128), (state["turns"], driver.steps, after_tick.call_count))
            self.assertEqual([], list(driver._player_entries))
            driver.step.assert_not_called()

    def testNpcDeparturePortalOrMapTransitionCannotSatisfyTheVisit(self):
        for changed_map in (False, True):
            with self.subTest(changed_map=changed_map), tempfile.TemporaryDirectory() as directory:
                driver, state, _actor, _ = self.npcOverlapDriver(directory)
                raw_call = driver._rawCall.side_effect

                def rawCall(handle, method, *args):
                    if method == "setTarget":
                        state["targets"].append((state["turns"], state["position"], args[-1]["coords"]))
                        return
                    return raw_call(handle, method, *args)

                def traversePortal():
                    state["turns"] += 1
                    if state["turns"] > 1:
                        self.fail("A new player entry is still required after portal traversal")
                    state["position"] = (10, 10, 0)
                    if changed_map:
                        driver.map_name = "another-map"

                driver._rawCall.side_effect = rawCall
                driver.tick.side_effect = traversePortal
                driver._traversedTarget.return_value = True
                message = "NPC re-entry departure changed map" if changed_map else "new player entry is still required"
                with self.assertRaisesRegex(AssertionError, message):
                    driver.navigateTo("ritualWitness")
                self.assertEqual(1, driver.steps)
                self.assertEqual([], list(driver._player_entries))

    def testNpcDepartureCannotRecoverFromLostNativeTraceEvidence(self):
        with tempfile.TemporaryDirectory() as directory:
            driver, state, _actor, _ = self.npcOverlapDriver(directory)

            def loseSequence():
                state["turns"] += 1
                state["seq"] += 1
                self.appendNpcRecords(driver, state, [{"event": "movement"}])

            driver.tick.side_effect = loseSequence
            for _ in range(2):
                with self.assertRaisesRegex(AssertionError, "Native combat evidence unavailable"):
                    driver.navigateTo("ritualWitness")
            self.assertIsNotNone(driver._combat_failure)
            self.assertEqual((1, 0), (state["turns"], driver.steps))
            self.assertEqual([], list(driver._player_entries))

    def testNpcDepartureRejectsTheOriginalLiveTargetBeingReplacedDuringThisApproach(self):
        with tempfile.TemporaryDirectory() as directory:
            driver, state, _actor, _ = self.npcOverlapDriver(directory)
            advance = driver.tick.side_effect

            def replaceTargetAfterDeparture():
                advance()
                driver.object = Mock(return_value={"__handle__": "replacement-npc"})

            driver.tick.side_effect = replaceTargetAfterDeparture
            with self.assertRaisesRegex(AssertionError, "NPC identity changed during authored approach"):
                driver.navigateTo("ritualWitness")
            self.assertEqual((1, 0), (state["turns"], driver.steps))
            self.assertEqual([], list(driver._player_entries))

    def testCompletedNpcContactCanContinueWithoutAnotherPlayerMovement(self):
        with tempfile.TemporaryDirectory() as directory:
            driver, state, actor, _ = self.completedNpcContactDriver(directory)
            driver.navigateTo("ritualWitness")
            self.assertEqual(driver.coords(actor), driver.coords())
            self.appendNpcRecords(driver, state, [{"event": "reader_requested", "map": driver.map_name}])
            driver.navigateTo("ritualWitness")
            self.assertEqual((1, 1, 1), (state["turns"], driver.steps, driver.tick.call_count))
            self.assertEqual(3, driver._npc_contact["seq"])

    def testNpcContactContinuationRequiresNewPlayerEntryAfterEitherParticipantLeavesAndReturns(self):
        for participant in ("player", "moving-actor", "unrelated"):
            with self.subTest(participant=participant), tempfile.TemporaryDirectory() as directory:
                driver, state, actor, identities = self.completedNpcContactDriver(directory)
                driver.navigateTo("ritualWitness")
                identity = identities.get(participant, {**identities["moving-actor"], "name": "otherNpc"})
                contact, away = {"x": 1, "y": 0, "z": 0}, {"x": 2, "y": 0, "z": 0}
                self.appendNpcRecords(
                    driver,
                    state,
                    [
                        {"event": "movement", "map": driver.map_name, "object": identity, "from": contact, "to": away},
                        {"event": "movement", "map": driver.map_name, "object": identity, "from": away, "to": contact},
                    ],
                )
                self.assertEqual(driver.coords(actor), driver.coords(), "Returned coordinates cannot hide departure")
                if participant == "unrelated":
                    driver.navigateTo("ritualWitness")
                    self.assertEqual(1, driver.tick.call_count)
                else:
                    before_seq = driver._combat_trace_seq
                    driver.navigateTo("ritualWitness")
                    self.assertEqual((4, 3), (driver.tick.call_count, driver.steps))
                    self.assertGreater(driver._npc_contact["seq"], before_seq)
                    self.assertGreater(driver._player_entries[-1]["seq"], before_seq)

    def testNpcContactRequiresFreshPlayerEntryWhenCachedHandleContextChanges(self):
        for changed in ("unvalidated", "previous-npc", "target", "player", "mapHandle", "map", "trace"):
            with self.subTest(changed=changed), tempfile.TemporaryDirectory() as directory:
                driver, state, actor, _ = self.completedNpcContactDriver(directory)
                driver.navigateTo("ritualWitness")
                if changed == "unvalidated":
                    driver._npc_contact = None
                elif changed == "previous-npc":
                    driver._npc_contact["target"] = "previous-npc"
                elif changed == "trace":
                    driver.trace_path = None
                elif changed in ("map", "mapHandle"):
                    if changed == "map":
                        driver.map_name = "other-map"
                    else:
                        driver.game_map = {"__handle__": "replacement-map"}
                else:
                    old = actor if changed == "target" else driver.player
                    replacement = {"__handle__": "replacement-" + changed}
                    original_call, coords = driver._rawCall.side_effect, driver.coords
                    driver._rawCall.side_effect = lambda handle, method, *args: original_call(
                        old if handle == replacement else handle, method, *args
                    )
                    driver.coords = lambda handle=None: coords(old if handle == replacement else handle)
                    if changed == "target":
                        driver.object = Mock(return_value=replacement)
                    else:
                        driver.player = replacement
                if changed != "trace":
                    before_seq = driver._combat_trace_seq
                    driver.navigateTo("ritualWitness")
                    self.assertEqual(4, driver.tick.call_count)
                    self.assertGreater(driver._player_entries[-1]["seq"], before_seq)
                    self.assertGreater(driver._npc_contact["seq"], before_seq)
                else:
                    with self.assertRaisesRegex(AssertionError, "NPC overlap lacks a completed player entry"):
                        driver.navigateTo("ritualWitness")
                    self.assertEqual(1, driver.tick.call_count)

    def testNpcContactCursorSurvivesRotationAndLatchesLostContinuityEvidence(self):
        with tempfile.TemporaryDirectory() as directory:
            driver, state, _, _ = self.completedNpcContactDriver(directory)
            driver.navigateTo("ritualWitness")
            rotated = Path(str(driver.trace_path) + ".1")
            driver.trace_path.replace(rotated)
            driver.trace_path.write_text("", encoding="utf-8")
            self.appendNpcRecords(driver, state, [{"event": "reader_requested", "map": driver.map_name}])
            driver.navigateTo("ritualWitness")
            self.assertEqual(3, driver._npc_contact["seq"])
            self.appendNpcRecords(driver, state, [{"event": "reader_requested", "map": driver.map_name}])
            self.assertEqual(4, driver._combat_trace_seq)
            self.assertEqual(3, driver._npc_contact["seq"])
            # The central reader already saw record4, but the independent contact
            # reader must reject its loss rather than assume nobody moved in it.
            rotated.unlink()
            driver.trace_path.write_text("", encoding="utf-8")
            self.appendNpcRecords(driver, state, [{"event": "reader_requested", "map": driver.map_name}])
            with self.assertRaisesRegex(AssertionError, "Native NPC contact evidence unavailable"):
                driver.navigateTo("ritualWitness")
            with self.assertRaisesRegex(AssertionError, "Native NPC contact evidence unavailable"):
                driver.navigateTo("ritualWitness")
            self.assertEqual(1, driver.tick.call_count)

    def testMovingNpcVisitAcceptsCompletedPlayerEntryBeforeSameTurnDeparture(self):
        with tempfile.TemporaryDirectory() as directory:
            driver, state, actor, _ = self.nativeNpcEntryDriver(directory)
            after_tick = Mock()
            driver.navigateTo("ritualWitness", after_tick=after_tick)
            self.assertEqual([1], state["visits"])
            self.assertEqual((1, 1), (state["turns"], driver.steps))
            self.assertNotEqual(driver.coords(), driver.coords(actor))
            self.assertEqual(1, driver._player_entries[-1]["seq"])
            after_tick.assert_not_called()
            driver.step.assert_not_called()

    def testMovingNpcVisitRejectsUnobservedStaleWrongActorMapAndIdentity(self):
        mutations = {
            "npc-first-no-player-entry": None,
            "npc-cause": lambda record: record["cause"].update(isPlayer=False),
            "other-player": lambda record: record["cause"].update(name="otherPlayer"),
            "wrong-player-type": lambda record: record["cause"].update(typeId="Warrior"),
            "wrong-map": lambda record: record.update(map="nouraajd"),
            "wrong-target": lambda record: record["target"].update(name="otherWitness"),
            "wrong-target-type": lambda record: record["target"].update(typeId="otherWitness"),
            "remote-cause": lambda record: record["causeCoords"].update(x=9),
        }
        for label, change in mutations.items():
            with self.subTest(label=label), tempfile.TemporaryDirectory() as directory:
                driver, state, _, _ = self.nativeNpcEntryDriver(
                    directory, player_first=label != "npc-first-no-player-entry", change=change
                )
                with self.assertRaisesRegex(AssertionError, "Authored route budget exhausted"):
                    driver.navigateTo("ritualWitness")
                self.assertEqual(132, state["turns"], "A rejected witness must preserve the original route budget")
                driver.step.assert_not_called()

        with tempfile.TemporaryDirectory() as directory:
            driver, state, _, identities = self.nativeNpcEntryDriver(directory, player_first=False)
            contact = {"x": 1, "y": 0, "z": 0}
            record = {
                "seq": 1,
                "event": "object_entered",
                "map": driver.map_name,
                "target": identities["moving-actor"],
                "cause": {**identities["player"], "isPlayer": True},
                "targetCoords": contact,
                "causeCoords": contact,
            }
            driver.trace_path.write_text(json.dumps(record) + "\n", encoding="utf-8")
            state["seq"] = 1
            with self.assertRaisesRegex(AssertionError, "Authored route budget exhausted"):
                driver.navigateTo("ritualWitness")
            self.assertEqual(132, state["turns"], "A visit before this approach cannot satisfy a fresh visit")

    def testNativeEntryCacheIsBoundedAndSurvivesTraceRotationWithoutChangingIdentity(self):
        with tempfile.TemporaryDirectory() as directory:
            driver, _, _, identities = self.nativeNpcEntryDriver(directory)
            contact = {"x": 1, "y": 0, "z": 0}
            records = [
                {
                    "seq": seq,
                    "event": "object_entered",
                    "map": driver.map_name,
                    "target": {**identities["moving-actor"], "name": f"witness{seq}"},
                    "cause": {**identities["player"], "isPlayer": True},
                    "targetCoords": contact,
                    "causeCoords": contact,
                }
                for seq in range(1, 201)
            ]
            driver.trace_path.write_text("".join(json.dumps(record) + "\n" for record in records), encoding="utf-8")
            driver.assertNativeCombatOutcomes()
            self.assertEqual(64, len(driver._player_entries))
            self.assertEqual((137, 200), (driver._player_entries[0]["seq"], driver._player_entries[-1]["seq"]))
            driver.trace_path.replace(Path(str(driver.trace_path) + ".1"))
            driver.trace_path.write_text(json.dumps({"seq": 201, "event": "movement"}) + "\n", encoding="utf-8")
            driver.assertNativeCombatOutcomes()
            target = {**identities["moving-actor"], "name": "witness200"}
            self.assertTrue(driver._playerEnteredTarget((target, identities["player"]), after_seq=199))
            self.assertFalse(driver._playerEnteredTarget((target, identities["player"]), after_seq=200))
            target["type"] = "CEvent"
            self.assertFalse(driver._playerEnteredTarget((target, identities["player"]), after_seq=199))

    def testEntryWitnessCannotAcceptAReplacedNpcOrRelaxHostilePursuit(self):
        for replaced in (True, False):
            with self.subTest(replaced=replaced), tempfile.TemporaryDirectory() as directory:
                driver, state, actor, _ = self.nativeNpcEntryDriver(directory)
                if replaced:
                    replacement = {"__handle__": "replacement-actor"}
                    coords = driver.coords
                    driver.coords = lambda handle=None: coords(actor if handle == replacement else handle)
                    driver.object = Mock(side_effect=lambda *_args, **_kwargs: replacement if state["turns"] else actor)
                else:
                    original = driver._rawCall.side_effect
                    driver._rawCall.side_effect = lambda handle, method, *args: (
                        False if method == "getBoolProperty" else original(handle, method, *args)
                    )
                expected_error = (
                    "NPC identity changed during authored approach" if replaced else "Authored route budget exhausted"
                )
                with self.assertRaisesRegex(AssertionError, expected_error):
                    driver.navigateTo("ritualWitness")
                self.assertEqual(1 if replaced else 132, state["turns"])
                self.assertTrue(state["visits"], "Only actual contact evidence is offered to the negative guard")
                driver.step.assert_not_called()

    def testNonNpcPursuitRetainsCommittedTargetsAndRejectsUnreachedActorAtOriginalBudget(self):
        for npc in (False, None, 1, "true"):
            with self.subTest(npc=npc):
                driver, state, actor = self.perimeterPursuitDriver(npc)
                with self.assertRaisesRegex(AssertionError, "Authored route budget exhausted"):
                    driver.navigateTo("hostile")
                self.assertEqual(136, state["turns"])
                self.assertNotEqual(driver.coords(actor), driver.coords())
                for previous, current in zip(state["targets"], state["targets"][1:]):
                    self.assertEqual(previous[2], current[1], "Hostile paths must finish before retargeting")
                driver.step.assert_not_called()

    def testPursuitCommitsApproachAcrossAlternatingHostileCoordinates(self):
        # The b920 CI trace showed this exact parallel two-cell oscillation at Victor's courtyard.
        driver = self.driver()
        position, enemy = [46, 99, 0], [47, 100, 0]
        actor, controller = {"__handle__": "leader"}, {"__handle__": "controller"}
        state = {"alive": True, "path": [], "targets": [], "turns": 0}
        driver.object = Mock(side_effect=lambda name, required=True: actor if state["alive"] else None)
        driver.coords = lambda handle=None: tuple(enemy if handle == actor else position)
        driver.snapshot = Mock(return_value={"coords": position})
        driver._traversedTarget = Mock(return_value=False)

        def rawCall(handle, method, *args):
            if method == "getBoolProperty":
                self.assertEqual(("npc",), args)
                return False
            if method == "getController":
                return controller
            if method == "getCoords":
                return {"__handle__": "coords", "coords": tuple(enemy)}
            if method == "setTarget":
                target = args[-1]["coords"]
                state["targets"].append(target)
                path, cursor = [], list(position)
                for axis in (0, 1):
                    while cursor[axis] != target[axis]:
                        cursor[axis] += 1 if cursor[axis] < target[axis] else -1
                        path.append(tuple(cursor))
                state["path"] = path
                return
            raise AssertionError(method)

        def advance():
            state["turns"] += 1
            enemy[0] = 46 if enemy[0] == 47 else 47
            if state["path"]:
                arrival = state["path"].pop(0)
                if arrival == tuple(enemy):
                    state["alive"] = False
                    state["path"].clear()  # Native combat restores the player's pre-step origin.
                else:
                    position[:] = arrival

        driver._rawCall.side_effect = rawCall
        driver.tick = Mock(side_effect=advance)
        driver.step = Mock(side_effect=AssertionError("Pursuit bypassed the native controller"))
        driver.navigateTo("cultLeaderQuest")
        self.assertFalse(state["alive"])
        self.assertEqual(2, state["turns"])
        self.assertEqual([(47, 100, 0)], state["targets"])
        driver.step.assert_not_called()

    def testCoordinateNavigationRetargetsAfterCombatInterruptsTheNativePath(self):
        driver = self.driver()
        position = [18, 53, 0]
        state = {"path": False, "enemyAlive": True}
        controller = {"__handle__": "controller"}
        driver.coords = lambda handle=None: tuple(position)
        driver._coordinateHandle = lambda coords: {"__handle__": "point", "coords": tuple(coords)}

        def rawCall(handle, method, *args):
            if method == "getController":
                return controller
            if method == "setTarget":
                self.assertEqual((19, 53, 0), args[-1]["coords"])
                state["path"] = True

        def advance():
            if not state["path"]:
                return
            if state["enemyAlive"]:
                # CCreature::afterMove restores the origin; CMap::move interrupts the controller.
                state.update(enemyAlive=False, path=False)
            else:
                position[0] += 1

        driver._rawCall.side_effect = rawCall
        driver.tick = Mock(side_effect=advance)
        driver.step = Mock(side_effect=AssertionError("Navigation bypassed the native controller"))
        driver.snapshot = Mock(return_value={"coords": [18, 53, 0]})
        driver.navigateCoords((19, 53, 0))
        self.assertFalse(state["enemyAlive"])
        self.assertEqual((19, 53, 0), driver.coords())
        self.assertEqual(2, driver.tick.call_count)
        self.assertEqual(2, sum(call.args[1] == "setTarget" for call in driver._rawCall.call_args_list))
        driver.step.assert_not_called()
        driver.snapshot.assert_not_called()

    def testBlockedCoordinateNavigationKeepsItsFiniteStallBudget(self):
        driver = self.driver()
        controller = {"__handle__": "controller"}
        driver.coords = lambda handle=None: (18, 53, 0)
        driver._coordinateHandle = Mock(return_value={"__handle__": "point"})
        driver._rawCall.side_effect = lambda handle, method, *args: controller if method == "getController" else None
        driver.tick = Mock()
        driver.snapshot = Mock(return_value={"map": "test"})
        with self.assertRaisesRegex(AssertionError, "Native navigation stalled"):
            driver.navigateCoords((19, 53, 0))
        self.assertEqual(24, driver.tick.call_count)
        self.assertEqual(24, sum(call.args[1] == "setTarget" for call in driver._rawCall.call_args_list))

    def testNavigateToRecognizesPortalAfterEnteringTarget(self):
        driver = self.driver()
        portal, controller, target = ({"__handle__": identity} for identity in ("portal", "controller", "target"))
        position = [0, 0, 0]
        driver.object = Mock(return_value=portal)
        driver._coordinateHandle = Mock(return_value=target)
        driver.coords = lambda handle=None: (1, 0, 0) if handle == portal else tuple(position)
        driver._rawCall.side_effect = lambda handle, method, *args: {
            "getBoolProperty": False,
            "getController": controller,
            "getCoords": target,
            "setTarget": None,
            "getNavigationNeighbors": [(9, 0, 1)],
        }[method]

        def enterPortal():
            position[:] = (9, 0, 1)

        driver.tick = Mock(side_effect=enterPortal)
        driver.snapshot = Mock(side_effect=AssertionError("Unexpected eager snapshot"))
        driver.navigateTo("portal")
        self.assertEqual((9, 0, 1), driver.coords())
        driver.tick.assert_called_once()
        driver.snapshot.assert_not_called()
        targets = [action for action in driver.actions if action.get("method") == "setTarget"]
        self.assertEqual([(1, 0, 0)], [action["targetCoordinates"] for action in targets])
        self.assertFalse(driver._coordinate_values)

    def testStepUsesNativeTurnAndClearsTargetOnlyAfterActualArrival(self):
        for arrival in ((1, 0, 0), (9, 0, 1)):
            with self.subTest(arrival=arrival):
                driver, state = self.roadDriver(roads=(), hp=5, mana=3)
                native_call = driver._rawCall.side_effect

                def rawCall(handle, method, *args):
                    if method == "getNavigationNeighbors":
                        return [arrival] if args[0]["coords"] == (1, 0, 0) else []
                    return native_call(handle, method, *args)

                def actualTurnArrival():
                    self.assertEqual([(1, 0, 0)], state["targets"])
                    self.assertEqual((1, 0, 0), state["coords"], "The controller enters the adjacent cell first")
                    state["coords"] = arrival

                state["onMove"] = actualTurnArrival
                driver._rawCall.side_effect = rawCall
                driver._captureHuntMovement = Mock()
                driver.step((1, 0, 0))
                self.assertEqual(arrival, state["coords"])
                self.assertEqual([(1, 0, 0), arrival], state["targets"])
                self.assertEqual((1, 1, 1), (state["turn"], driver.turns, driver.steps))
                driver._captureHuntMovement.assert_any_call((0, 0, 0), (1, 0, 0))
                self.assertNotIn("moveTo", [call.args[1] for call in driver._rawCall.call_args_list])

    def testAdjacentCombatRunsInsideNativeTurnAndRequiresLaterActualEntry(self):
        driver, state = self.roadDriver(roads=(), hp=5, mana=3)
        events = []
        driver._hunt_adapter = SimpleNamespace(recover_before_map_turn=lambda: events.append("boundaryRecovery"))
        native_call = driver._rawCall.side_effect

        def rawCall(handle, method, *args):
            if method == "run":
                events.append("pump")
            elif method == "move":
                events.append("mapMove")
            return native_call(handle, method, *args)

        def nativeCombatOrEntry():
            self.assertEqual((1, 0, 0), state["coords"])
            if state["turn"] == 1:
                events.append("nativeCombat")
                # CCreature.afterMove restores the attacking player; CMap interrupts its path.
                state["coords"] = state["target"] = (0, 0, 0)
            else:
                events.append("nativeEntry")

        state["onMove"] = nativeCombatOrEntry
        driver._rawCall.side_effect = rawCall
        driver.step((1, 0, 0))
        substantive = [event for event in events if event != "pump"]
        self.assertEqual(
            ["boundaryRecovery", "mapMove", "nativeCombat", "boundaryRecovery", "mapMove", "nativeEntry"], substantive
        )
        self.assertLess(events.index("nativeCombat"), events.index("pump"))
        self.assertEqual((1, 0, 0), state["coords"])
        self.assertEqual([(1, 0, 0)] * 3, state["targets"])
        self.assertEqual((2, 2, 1), (state["turn"], driver.turns, driver.steps))
        self.assertNotIn("moveTo", [call.args[1] for call in driver._rawCall.call_args_list])

    def testNativeStepRetainsTwentyFourStationaryTurnLimitWithoutCreditingArrival(self):
        driver, state = self.roadDriver(roads=(), hp=5, mana=3)
        state["stall"] = True
        driver.snapshot = Mock(return_value={})
        with self.assertRaisesRegex(AssertionError, "Native adjacent step stalled"):
            driver.step((1, 0, 0))
        self.assertEqual((0, 0, 0), state["coords"])
        self.assertEqual((24, 24, 0), (state["turn"], driver.turns, driver.steps))
        self.assertEqual(24, len(state["targets"]))

    def testNativeStepRejectsNoncardinalRequestsBeforeControllerOrMapWork(self):
        for destination in ((0, 0, 0), (2, 0, 0), (1, 1, 0), (0, 0, 1)):
            with self.subTest(destination=destination):
                driver, state = self.roadDriver(roads=(), hp=5, mana=3)
                with self.assertRaises(AssertionError):
                    driver.step(destination)
                driver._rawCall.assert_not_called()
                self.assertEqual(0, state["turn"])

    def testNativeStepDoesNotCreditUnexpectedOrUnchangedPortalArrival(self):
        for arrival in ((0, 0, 0), (8, 0, 1)):
            with self.subTest(arrival=arrival):
                driver, state = self.roadDriver(roads=(), hp=5, mana=3)
                state["onMove"] = lambda: state.update(coords=arrival)
                driver._validateMovement = Mock()
                driver.snapshot = Mock(return_value={})
                with self.assertRaises(AssertionError):
                    driver.step((1, 0, 0))
                self.assertEqual(24 if arrival == (0, 0, 0) else 1, state["turn"])

    def testNativeStepFailsDefeatOrUnresolvedCombatBeforeAnotherTurn(self):
        for failure in ("defeat", "unresolved"):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as directory:
                driver, state = self.roadDriver(roads=(), hp=5, mana=3)
                driver.trace_path = Path(directory) / "native.trace.jsonl"

                def failedNativeCombat():
                    state["coords"] = (0, 0, 0)
                    if failure == "defeat":
                        state["defeatReceipt"] = "native defeat receipt"
                    else:
                        record = {
                            "seq": 1,
                            "event": "combat_finished",
                            "outcome": 3,
                            "attacker": {"isPlayer": True, "name": "actual-hero"},
                            "opponents": [{"isPlayer": False, "name": "enemy"}],
                        }
                        driver.trace_path.write_text(json.dumps(record) + "\n", encoding="utf-8")

                state["onMove"] = failedNativeCombat
                with self.assertRaisesRegex(AssertionError, "defeated/respawned|Unresolved native player combat"):
                    driver.step((1, 0, 0))
                self.assertEqual(1, state["turn"], "A failed encounter cannot be retried to manufacture entry")
                with self.assertRaises(AssertionError):
                    driver.step((1, 0, 0))
                self.assertEqual(1, state["turn"])

    def testNativeStepClearsRefreshedControllerAfterAnActualEntryChangesMap(self):
        driver, state = self.roadDriver(roads=(), hp=5, mana=3)

        def actualEntryChangesMap():
            self.assertEqual((1, 0, 0), state["coords"])
            driver.map_name = "destination-map"
            driver.game_map = {"__handle__": "destination-map"}
            state["coords"] = (9, 5, 0)

        state["onMove"] = actualEntryChangesMap
        driver.step((1, 0, 0))
        self.assertEqual([(1, 0, 0), (9, 5, 0)], state["targets"])
        self.assertEqual((1, 1, 1), (state["turn"], driver.turns, driver.steps))

    def testHuntAdapterUsesLegacyAdjacentRouteOnlyForAnActiveCombatBoundary(self):
        from tests.test_octobogz_mcp import OctobogzMcpWalkthroughTest

        driver = self.driver()
        driver.session = {"proc": object()}
        driver.navigateTo = Mock()
        driver.object = Mock(return_value={"__handle__": "alpha"})
        with patch.object(
            OctobogzMcpWalkthroughTest,
            "defeat",
            lambda instance, name: instance.walkTo(name, allow_removed=True),
        ), patch.object(OctobogzMcpWalkthroughTest, "walkRoute", return_value="adjacent-route") as adjacent, patch(
            "tests.narrative_walkthrough.authoredRegion", return_value=({}, {(0, 0, 0), (1, 0, 0)})
        ):
            driver.hunt("defeat", "alpha")
            driver.navigateTo.assert_called_once_with("alpha")
            adjacent.assert_not_called()
            driver._hunt_adapter.recover_before_map_turn = Mock()
            self.assertEqual("adjacent-route", driver.hunt("defeat", "alpha"))
            adjacent.assert_called_once_with("alpha", allow_removed=True)
            driver.navigateTo.assert_called_once_with("alpha")

    def testHuntAdapterUsesTheMatrixTracePathWithABareProcessForFreshBroodRecovery(self):
        from tests.test_octobogz_mcp import OctobogzDiagnosticTest, OctobogzMcpWalkthroughTest

        driver = self.driver()
        driver.session = {"proc": object()}
        with tempfile.TemporaryDirectory() as directory, patch.object(
            OctobogzMcpWalkthroughTest, "trackLivingHuntActors", return_value=None
        ):
            trace = Path(directory) / "native.jsonl"
            fixture = OctobogzDiagnosticTest("runTest").incidentalBroodFixture(trace)
            walker, handles, _, uses, properties, _, turn, events, _, _ = fixture
            driver.trace_path = trace
            driver.player, driver.game_map = walker.player, walker.game_map
            driver.call, driver.engine, driver.coords = walker.call, walker.engine, walker.coords
            driver.hunt("trackLivingHuntActors")
            adapter = driver._hunt_adapter
            for name in ("hunt_actors", "state", "confirmed_dead", "snapshot", "observeActors", "questNames"):
                setattr(adapter, name, getattr(walker, name))
            self.assertFalse(hasattr(adapter.process, "_playtest_trace_path"))
            adapter._alpha_approach_recovery = adapter.captureAlphaApproachRecovery()
            self.assertIsNotNone(adapter._alpha_approach_recovery, "The matrix cannot silently disable recovery")
            self.assertEqual(trace, adapter._alpha_approach_recovery["path"])
            walker.call(walker.player, "moveTo", 158, 25, 0)
            adapter.recoverIncidentalBroodBeforeMapTurn()
            adapter.recoverIncidentalBroodBeforeMapTurn()
            self.assertEqual([handles["strong"]], uses)
            self.assertEqual(91, properties["hp"])
            self.assertEqual({"brood"}, adapter.confirmed_dead)
            self.assertEqual(1139, turn[0])
            self.assertNotIn("map.move", events)
            driver.trace_path = None
            with self.assertRaisesRegex(AssertionError, "matrix native trace"):
                adapter.captureAlphaApproachRecovery()

    def testLongNavigationReusesDetachedPointAndReleasesConsumedCoordinates(self):
        driver = self.driver()
        point, controller = {"__handle__": "point"}, {"__handle__": "controller"}
        live_coordinates = set()
        state = {"created": 0, "coordinates": 0, "released": 0, "maximumLive": 0}

        def rawCall(handle, method, *args):
            if method == "createObject":
                self.assertEqual(("CMapObject",), args)
                state["created"] += 1
                return point
            if method == "setNumericProperty":
                self.assertEqual(point, handle)
            elif method == "getCoords":
                state["coordinates"] += 1
                identity = "coords-" + str(state["coordinates"])
                live_coordinates.add(identity)
                state["maximumLive"] = max(state["maximumLive"], len(live_coordinates))
                return {"__handle__": identity}
            elif method in {"setTarget", "canStep"}:
                self.assertIn(args[-1]["__handle__"], live_coordinates)
                return True

        def release(session, method, arguments):
            self.assertEqual("engine_release_handles", method)
            live_coordinates.difference_update(arguments["handles"])
            state["released"] += len(arguments["handles"])

        driver._rawCall = rawCall
        driver.harness._mcp_tool = release
        for index in range(10002):
            coordinates = driver._coordinateHandle((index, 1, 0))
            if index % 2:
                driver.call(controller, "setTarget", driver.player, coordinates)
            else:
                driver.call(driver.game_map, "canStep", coordinates)
            self.assertFalse(driver._ephemeral_handles)
            self.assertFalse(driver._coordinate_values)
        self.assertEqual(1, state["created"])
        self.assertEqual(10002, state["released"])
        self.assertEqual(1, state["maximumLive"])
        self.assertFalse(live_coordinates)

    def testActualDialogResolvesNestedInheritedOptions(self):
        driver = self.driver()
        driver.map_name = "nouraajd"
        states = driver._dialogStates("tavernDialog1")
        options = [entry["properties"] for entry in states["INKEEPER_ABOUT_CULTISTS"]["options"]]
        beer = next(option for option in options if option.get("action") == "sell_beer")
        self.assertEqual("EXIT", beer["nextStateId"])
        self.assertTrue(any(option.get("action") == "asked_about_girl" for option in options))
        self.assertNotIn("ref", beer)

    def testActualNestedDialogActionIsReachableAndExecutedOnce(self):
        driver = self.driver()
        driver.map_name = "nouraajd"
        dialog = {"__handle__": "dialog"}
        driver._rawCall.return_value = dialog
        driver.pump = Mock()
        selected = driver.choose("tavernDialog1", "sell_beer")
        self.assertEqual("sell_beer", selected["action"])
        actions = [call.args for call in driver._rawCall.call_args_list if call.args[1] == "invokeAction"]
        self.assertEqual([(dialog, "invokeAction", "sell_beer")], actions)
        self.assertEqual("EXIT", driver._dialog_positions[("nouraajd", "tavernDialog1")])

    def testActualDialogChecksVisibilityBeforeAction(self):
        driver = self.driver()
        driver.map_name = "ninemarches"
        dialog = {"__handle__": "dialog"}
        driver._rawCall.side_effect = lambda handle, method, *args: dialog if method == "createObject" else False
        driver.pump = Mock()
        with self.assertRaisesRegex(AssertionError, "Authored option is unavailable"):
            driver.choose("knightDialog", "banter", condition="is_joined")
        self.assertFalse(any(call.args[1] == "invokeAction" for call in driver._rawCall.call_args_list))
        driver.pump.assert_not_called()

    def testActualDialogAfterConditionSelectsPostActionState(self):
        for leaves in (False, True):
            with self.subTest(leaves=leaves):
                driver = self.driver()
                driver.map_name = "ninemarches"
                dialog = {"__handle__": "dialog"}
                state = {"acted": False}

                def rawCall(handle, method, *args):
                    if method == "createObject":
                        return dialog
                    if method == "invokeCondition":
                        return args[0] == "is_joined" or (args[0] == "has_left" and state["acted"] and leaves)
                    if method == "invokeAction":
                        state["acted"] = True

                driver._rawCall.side_effect = rawCall
                driver.pump = Mock()
                driver.choose("knightDialog", "banter", condition="is_joined")
                self.assertTrue(state["acted"])
                self.assertEqual(
                    "GONE" if leaves else "LOYAL", driver._dialog_positions[("ninemarches", "knightDialog")]
                )
                methods = [call.args[1:] for call in driver._rawCall.call_args_list]
                self.assertLess(
                    methods.index(("invokeAction", "banter")), methods.index(("invokeCondition", "has_left"))
                )

    def testStartingSaveTimeoutRetainsBoundedChildStreamsAndOriginalFailure(self):
        for stdout, stderr in (
            (b"discarded-prefix" + b"x" * 5000 + b"startup output", b"native failure \xff"),
            ("discarded-prefix" + "y" * 5000 + "startup output", "native failure text"),
            (None, None),
        ):
            with self.subTest(stream_type=type(stdout).__name__), tempfile.TemporaryDirectory() as directory:
                driver = self.driver()
                driver.build_dir = Path(directory)
                driver.action_path = Path(directory) / "starting-save.actions.jsonl"
                failure = subprocess.TimeoutExpired(["starting-fixture"], 90, output=stdout, stderr=stderr)
                with patch("tests.gameplay_branch_driver.subprocess.run", side_effect=failure) as child:
                    with self.assertRaises(subprocess.TimeoutExpired) as caught:
                        driver.loadStartingSave(map_id="ninemarches")
                self.assertIs(failure, caught.exception)
                self.assertEqual((stdout, stderr), (failure.stdout, failure.stderr))
                self.assertEqual(90, child.call_args.kwargs["timeout"])
                self.assertTrue(child.call_args.kwargs["capture_output"])
                self.assertTrue(child.call_args.kwargs["text"])
                diagnostic = driver.actions[-1]["startingSaveFailure"]
                self.assertEqual("TimeoutExpired", diagnostic["type"])
                self.assertEqual(90, diagnostic["timeout"])
                self.assertEqual(failure.cmd, diagnostic["command"])
                expected = []
                for value in (stdout, stderr):
                    if isinstance(value, bytes):
                        value = value.decode("utf-8", errors="replace")
                    expected.append((value or "")[-4096:])
                self.assertEqual(expected, [diagnostic["stdoutTail"], diagnostic["stderrTail"]])
                self.assertTrue(all(len(diagnostic[key]) <= 4096 for key in ("stdoutTail", "stderrTail")))
                saved = [json.loads(line) for line in driver.action_path.read_text(encoding="utf-8").splitlines()]
                self.assertEqual(diagnostic, saved[-1]["startingSaveFailure"])
                self.assertNotIn("discarded-prefix", json.dumps(diagnostic))
                driver.harness._mcp_engine_call.assert_not_called()

    def testStartingSaveTimeoutSurvivesUnavailableEvidenceWriter(self):
        driver = self.driver()
        driver._slot = Mock(return_value="mcp-branch-" + "b" * 32)
        driver.record = Mock(side_effect=OSError("disk full " + "x" * 5000))
        failure = subprocess.TimeoutExpired(
            ["starting-fixture"], 90, output=b"startup output", stderr=b"native failure"
        )
        with patch("tests.gameplay_branch_driver.subprocess.run", side_effect=failure) as child:
            with self.assertRaises(subprocess.TimeoutExpired) as caught:
                driver.loadStartingSave(map_id="ninemarches")
        self.assertIs(failure, caught.exception)
        self.assertEqual((b"startup output", b"native failure"), (failure.stdout, failure.stderr))
        self.assertEqual(90, child.call_args.kwargs["timeout"])
        driver.record.assert_called_once()
        self.assertEqual(1, len(failure.__notes__))
        self.assertIn("timeout diagnostics could not be saved", failure.__notes__[0])
        self.assertIn("OSError: disk full", failure.__notes__[0])
        self.assertLessEqual(len(failure.__notes__[0]), 640)
        driver.harness._mcp_engine_call.assert_not_called()

    def dialogueUiDriver(self, presentations):
        driver, state, action = self.guiDriver()
        original = driver._rawCall.side_effect
        nested = {"__handle__": "nested"}
        modals = [{"__handle__": "sequence" + str(i)} for i in range(len(presentations))]
        index, highlighted, settled = {"step": 0}, {}, set()

        def rawCall(owner, method, *args):
            if owner in modals:
                position = modals.index(owner)
                entry = presentations[position]
                if method == "getType":
                    return {
                        "reader": "CGameCampaignPanel",
                        "choice": "CGameCampaignBrowserPanel",
                        "dialog": "CGameDialogPanel",
                    }[entry[0]]
                if method == "getObjectProperty":
                    self.assertEqual(("dialog",), args)
                    return {"__handle__": "dialogSource" + str(position)}
                if method in ("getTitle", "getBody"):
                    return "Authored speaker" if method == "getTitle" else "Authored dialogue state " + str(position)
                if method in ("isDismissed", "hasChoice"):
                    return position in settled
                if method == "getParent":
                    return None if position in settled else {"__handle__": "gui"}
                if method == "getSelectedId":
                    return entry[1][highlighted.get(position, 0)]
                if method == "keyboardEvent":
                    key = args[-1]
                    state["calls"].append((owner["__handle__"], method, args))
                    if key == 1073741898:
                        highlighted[position] = 0
                    elif key == 1073741905:
                        highlighted[position] = min(len(entry[1]) - 1, highlighted.get(position, 0) + 1)
                    elif key == (27 if entry[0] == "dialog" else 13):
                        settled.add(position)
                        state["children"].remove(owner)
                        index["step"] += 1
                        if index["step"] < len(modals):
                            state["children"].append(modals[index["step"]])
                    return True
                raise AssertionError((owner, method, args))
            if owner["__handle__"].startswith("dialogSource") and method == "getTypeId":
                return presentations[int(owner["__handle__"].removeprefix("dialogSource"))][1]
            result = original(owner, method, *args)
            if method == "keyboardEvent" and owner["__handle__"] == "panel" and args[-1] == 13:
                state["children"].remove(nested)
                if modals:
                    state["children"].append(modals[0])
            return result

        driver._rawCall.side_effect = rawCall
        return driver, state, action

    def propertyBatchDriver(self, *, mutation=None):
        driver = self.driver()
        driver.session = {"proc": object(), "next_request_id": 41}
        driver.record = Mock()
        batches = []

        def send(proc, requests):
            self.assertIs(driver.session["proc"], proc)
            self.assertIsInstance(requests, list)
            self.assertTrue(1 <= len(requests) <= 128)
            for request in requests:
                self.assertEqual({"jsonrpc", "id", "method", "params"}, set(request))
                self.assertEqual("2.0", request["jsonrpc"])
                self.assertEqual("tools/call", request["method"])
                self.assertEqual("engine_handle_call", request["params"]["name"])
                self.assertEqual({"handle", "method", "args"}, set(request["params"]["arguments"]))
                self.assertEqual("getStringProperty", request["params"]["arguments"]["method"])
                self.assertEqual(["sourceCreature"], request["params"]["arguments"]["args"])
            batches.append(deepcopy(requests))

        def receive(proc, *, timeout):
            self.assertIs(driver.session["proc"], proc)
            self.assertEqual(90, timeout)
            responses = [
                {
                    "jsonrpc": "2.0",
                    "id": request["id"],
                    "result": {
                        "isError": False,
                        "structuredContent": {"result": "source-" + request["params"]["arguments"]["handle"]},
                    },
                }
                for request in reversed(batches[-1])
            ]
            return mutation(responses) if mutation else responses

        driver.harness._send_rpc.side_effect = send
        driver.harness._read_rpc.side_effect = receive
        return driver, batches

    def testNativeChooserCancellationEnumeratesActualRowsAndSendsOnlyEscape(self):
        driver, state, action = self.guiDriver()
        witness = driver.chooseUi(
            "nativeDialog", action, cancel_choice=True, forbidden_choice_ids=("internal-source-item",)
        )
        self.assertEqual("nativeChoiceCancelled", witness["kind"])
        self.assertEqual(["first", "exact-source-item"], witness["choiceIds"])
        self.assertEqual("", witness["selectedId"])
        self.assertTrue(witness["cancelled"])
        self.assertEqual(1, witness["nativeOptionSeq"])
        self.assertEqual([], state["children"])
        keys = [args[2] for owner, method, args in state["calls"] if owner == "nested" and method == "keyboardEvent"]
        self.assertNotIn(13, keys)
        self.assertEqual(27, keys[-1])
        for forbidden in ("invokeAction", "setStringProperty", "setNumericProperty"):
            self.assertNotIn(forbidden, [row[1] for row in state["calls"]])

    def testNativeChooserCancellationRejectsForbiddenRowsAndUnsettledEscape(self):
        driver, state, action = self.guiDriver()
        with self.assertRaisesRegex(AssertionError, "Forbidden native chooser row"):
            driver.chooseUi("nativeDialog", action, cancel_choice=True, forbidden_choice_ids=("exact-source-item",))
        self.assertFalse(state["confirmed"])
        driver, state, action = self.guiDriver()
        original = driver._rawCall.side_effect

        def ignoreEscape(owner, method, *args):
            if owner["__handle__"] == "nested" and method == "keyboardEvent" and args[-1] == 27:
                return True
            return original(owner, method, *args)

        driver._rawCall.side_effect = ignoreEscape
        with self.assertRaisesRegex(AssertionError, "Native cancellation did not settle"):
            driver.chooseUi("nativeDialog", action, cancel_choice=True)

    def testNativeChooserCancellationInspectsAll256RowsAndRequiresTheActualEnd(self):
        for wrong_end in (False, True):
            with self.subTest(wrong_end=wrong_end):
                driver, state, action = self.guiDriver()
                original = driver._rawCall.side_effect

                def rows(owner, method, *args):
                    if owner["__handle__"] == "nested":
                        if method == "getSelectedId":
                            return "row" + str(state["index"])
                        if method == "keyboardEvent" and args[-1] == 1073741905:
                            state["index"] = min(255, state["index"] + 1)
                            return True
                        if method == "keyboardEvent" and args[-1] == 1073741901:
                            state["index"] = 256 if wrong_end else 255
                            return True
                    return original(owner, method, *args)

                driver._rawCall.side_effect = rows
                if wrong_end:
                    with self.assertRaisesRegex(AssertionError, "Native chooser end was not inspected"):
                        driver.chooseUi("nativeDialog", action, cancel_choice=True)
                    self.assertFalse(state["confirmed"])
                else:
                    witness = driver.chooseUi("nativeDialog", action, cancel_choice=True)
                    self.assertEqual(["row" + str(index) for index in range(256)], witness["choiceIds"])
                    self.assertTrue(witness["cancelled"])

    def testNativeChooserCancellationRejectsMixedModesAndUnboundedRows(self):
        for kwargs in (
            {"selected_id": "first"},
            {"reader_title": "Title"},
            {"reader_lines": ["replacement"]},
            {"dialogue_choices": []},
        ):
            with self.subTest(kwargs=kwargs):
                driver, _, action = self.guiDriver()
                with self.assertRaises(AssertionError):
                    driver.chooseUi("nativeDialog", action, cancel_choice=True, **kwargs)
        driver, _, action = self.guiDriver()
        with self.assertRaises(AssertionError):
            driver.chooseUi("nativeDialog", action, selected_id="first", forbidden_choice_ids=("hidden",))
        driver, state, action = self.guiDriver()
        original = driver._rawCall.side_effect

        def uniqueRows(owner, method, *args):
            if owner["__handle__"] == "nested":
                if method == "getSelectedId":
                    return "row" + str(state["index"])
                if method == "keyboardEvent" and args[-1] == 1073741905:
                    state["index"] += 1
                    return True
            return original(owner, method, *args)

        driver._rawCall.side_effect = uniqueRows
        with self.assertRaisesRegex(AssertionError, "Native chooser enumeration budget exhausted"):
            driver.chooseUi("nativeDialog", action, cancel_choice=True)
        self.assertFalse(state["confirmed"])

    def testUiDialogueSequenceDrivesSuccessiveNativeReadersAndVisibleChoiceIds(self):
        presentations = [
            ("reader",),
            ("choice", ["other", "0"]),
            ("reader",),
            ("reader",),
            ("choice", ["5", "6"]),
            ("reader",),
        ]
        driver, state, action = self.dialogueUiDriver(presentations)
        receipt = driver.chooseUi("nativeDialog", action, dialogue_choices=["0", "5"])
        self.assertEqual("nativeDialogue", receipt["kind"])
        self.assertEqual(["0", "5"], receipt["selectedIds"])
        self.assertEqual(6, len(receipt["panels"]))
        self.assertEqual(1, receipt["nativeOptionSeq"])
        self.assertEqual([], state["children"])
        methods = [row[1] for row in state["calls"]]
        self.assertNotIn("invokeAction", methods)
        self.assertNotIn("setStringProperty", methods)
        self.assertNotIn("setNumericProperty", methods)
        self.assertEqual(1, methods.count("openDialog"))
        for forbidden in ("setObjectProperty", "pushChild", "addChild", "removeChild", "setDialog"):
            self.assertNotIn(forbidden, methods)

    def testUiDialogueSequenceSupportsReaderOnlyRepeatConversation(self):
        driver, state, action = self.dialogueUiDriver([("reader",), ("reader",)])
        receipt = driver.chooseUi("nativeDialog", action, dialogue_choices=[])
        self.assertEqual([], receipt["selectedIds"])
        self.assertEqual(["nativeReader", "nativeReader"], [row["kind"] for row in receipt["panels"]])
        self.assertEqual([], state["children"])

    def testUiDialogueSequenceRejectsUnusedMissingAndUnexpectedChoiceIds(self):
        for presentations, choices in [
            ([("reader",)], ["0"]),
            ([("choice", ["0"])], []),
            ([("choice", ["0"])], ["missing"]),
            ([], []),
        ]:
            with self.subTest(presentations=presentations, choices=choices):
                driver, _, action = self.dialogueUiDriver(presentations)
                with self.assertRaises(AssertionError):
                    driver.chooseUi("nativeDialog", action, dialogue_choices=choices)

    def testUiDialogueSequenceRejectsMixedModesAndBoundsModalWork(self):
        for kwargs in ({"selected_id": "0"}, {"reader_title": "Title"}, {"reader_lines": ["replacement"]}):
            driver, _, action = self.dialogueUiDriver([("reader",)])
            with self.subTest(kwargs=kwargs), self.assertRaises(AssertionError):
                driver.chooseUi("nativeDialog", action, dialogue_choices=[], **kwargs)
        driver, _, action = self.dialogueUiDriver([("reader",)] * 128)
        receipt = driver.chooseUi("nativeDialog", action, dialogue_choices=[])
        self.assertEqual(128, len(receipt["panels"]))
        driver, _, action = self.dialogueUiDriver([("reader",)] * 129)
        with self.assertRaisesRegex(AssertionError, "panel budget"):
            driver.chooseUi("nativeDialog", action, dialogue_choices=[])
        driver, _, action = self.dialogueUiDriver([("reader",)])
        with self.assertRaisesRegex(AssertionError, "choice budget"):
            driver.chooseUi("nativeDialog", action, dialogue_choices=["0"] * 33)

    def testUiDialogueDismissesOnlyThePlannedSourceDialogBeforeItsOuterPanel(self):
        driver, state, action = self.dialogueUiDriver(
            [("choice", ["offer25", "pay50"]), ("dialog", "cityAr0609ScriptActorJalantDialog")]
        )
        receipt = driver.chooseUi(
            "nativeDialog",
            action,
            dialogue_choices=["pay50"],
            dialogue_dialog_ids=["cityAr0609ScriptActorJalantDialog"],
        )
        self.assertEqual(["pay50"], receipt["selectedIds"])
        self.assertEqual("cityAr0609ScriptActorJalantDialog", receipt["panels"][-1]["dialog"])
        self.assertEqual(1, receipt["nativeOptionSeq"])
        keys = [(owner, args[-1]) for owner, method, args in state["calls"] if method == "keyboardEvent"]
        self.assertLess(keys.index(("sequence1", 27)), keys.index(("panel", 27)))
        self.assertNotIn(("sequence1", 13), keys)
        self.assertEqual([], state["children"])
        for forbidden in ("invokeAction", "setStringProperty", "setNumericProperty"):
            self.assertNotIn(forbidden, [row[1] for row in state["calls"]])

    def testUiDialogueExplicitEmptyRepeatStillRequiresTheExactNativeOptionReceipt(self):
        driver, state, action = self.dialogueUiDriver([])
        receipt = driver.chooseUi("nativeDialog", action, dialogue_choices=[], dialogue_dialog_ids=[])
        self.assertEqual([], receipt["panels"])
        self.assertEqual(1, receipt["nativeOptionSeq"])
        self.assertEqual([], state["children"])
        driver, _, action = self.dialogueUiDriver([])
        with patch("tests.gameplay_branch_driver.readNewNativeTrace", return_value=()):
            with self.assertRaisesRegex(AssertionError, "exact input receipt"):
                driver.chooseUi("nativeDialog", action, dialogue_choices=[], dialogue_dialog_ids=[])
        driver, _, action = self.dialogueUiDriver([])
        with self.assertRaisesRegex(AssertionError, "did not present a native dialogue"):
            driver.chooseUi("nativeDialog", action, dialogue_choices=[])
        driver, _, action = self.dialogueUiDriver([("reader",)])
        with self.assertRaisesRegex(AssertionError, "explicitly empty"):
            driver.chooseUi("nativeDialog", action, dialogue_choices=[], dialogue_dialog_ids=[])

    def testUiDialogueRejectsUnexpectedWrongMissingAndUnboundedDialogPlans(self):
        for presentations, plan in (
            ([("dialog", "wrongDialog")], ["expectedDialog"]),
            ([("dialog", "expectedDialog")], []),
            ([("dialog", "expectedDialog")], None),
            ([], ["expectedDialog"]),
            ([("dialog", "expectedDialog")], ["expectedDialog", "extraDialog"]),
        ):
            with self.subTest(presentations=presentations, plan=plan):
                driver, _, action = self.dialogueUiDriver(presentations)
                with self.assertRaises(AssertionError):
                    driver.chooseUi("nativeDialog", action, dialogue_choices=[], dialogue_dialog_ids=plan)
        for plan in ("dialog", [""], [None]):
            driver, _, action = self.dialogueUiDriver([])
            with self.subTest(plan=plan), self.assertRaises(AssertionError):
                driver.chooseUi("nativeDialog", action, dialogue_choices=[], dialogue_dialog_ids=plan)
        driver, _, action = self.guiDriver()
        with self.assertRaisesRegex(AssertionError, "requires dialogue_choices"):
            driver.chooseUi("nativeDialog", action, selected_id="first", dialogue_dialog_ids=[])

    def testUiDialogueRejectsUnsettledNestedEscapeAndSourceDisappearance(self):
        for mutation in ("ignoreEscape", "removeSource"):
            driver, state, action = self.dialogueUiDriver([("dialog", "expectedDialog")])
            original = driver._rawCall.side_effect

            def alterEscape(owner, method, *args):
                if owner["__handle__"] == "sequence0" and method == "keyboardEvent" and args[-1] == 27:
                    if mutation == "ignoreEscape":
                        return True
                    result = original(owner, method, *args)
                    state["children"].remove({"__handle__": "panel"})
                    return result
                return original(owner, method, *args)

            driver._rawCall.side_effect = alterEscape
            with self.subTest(mutation=mutation), self.assertRaises(AssertionError):
                driver.chooseUi("nativeDialog", action, dialogue_choices=[], dialogue_dialog_ids=["expectedDialog"])

    def testUiDialogueRejectsStrayDialogsDuringAnExplicitEmptyRepeat(self):
        for extra in ("dialog", "reader"):
            driver, state, action = self.dialogueUiDriver([("dialog", "expectedDialog")])
            original = driver._rawCall.side_effect
            extra_handle = {"__handle__": "extra"}

            def extraPanel(owner, method, *args):
                if owner == extra_handle and method == "getType":
                    return "CGameDialogPanel" if extra == "dialog" else "CGameCampaignPanel"
                result = original(owner, method, *args)
                if owner["__handle__"] == "panel" and method == "keyboardEvent" and args[-1] == 13:
                    state["children"].append(extra_handle)
                return result

            driver._rawCall.side_effect = extraPanel
            with self.subTest(extra=extra), self.assertRaisesRegex(AssertionError, "extra|Ambiguous"):
                driver.chooseUi("nativeDialog", action, dialogue_choices=[], dialogue_dialog_ids=[])

    def testUiDialogueDefaultPlanRejectsAnUnplannedNestedDialogBeforeClosingItsSource(self):
        driver, state, action = self.dialogueUiDriver(
            [("choice", ["pay50"]), ("dialog", "cityAr0609ScriptActorJalantDialog")]
        )
        with self.assertRaisesRegex(AssertionError, "explicit dismissal plan"):
            driver.chooseUi("nativeDialog", action, dialogue_choices=["pay50"])
        self.assertIn({"__handle__": "panel"}, state["children"])
        self.assertIn({"__handle__": "sequence1"}, state["children"])

    def testStringPropertiesBatchUses128ReadsReordersResponsesAndTracesEveryLiveHandle(self):
        driver, batches = self.propertyBatchDriver()
        handles = [{"__handle__": "actor" + str(index)} for index in range(1025)]
        self.assertEqual(
            ["source-" + handle["__handle__"] for handle in handles], driver.stringProperties(handles, "sourceCreature")
        )
        self.assertEqual([128] * 8 + [1], [len(batch) for batch in batches])
        self.assertEqual(list(range(41, 1066)), [request["id"] for batch in batches for request in batch])
        self.assertEqual(1066, driver.session["next_request_id"])
        self.assertEqual(1025, driver.record.call_count)
        self.assertEqual(
            [
                ({"method": "getStringProperty", "handle": handle["__handle__"], "args": ["sourceCreature"]},)
                for handle in handles
            ],
            [call.args for call in driver.record.call_args_list],
        )
        self.assertTrue(all(call.kwargs == {"replay": False} for call in driver.record.call_args_list))
        driver._rawCall.assert_not_called()
        driver.harness._mcp_engine_call.assert_not_called()

    def testStringPropertiesBatchRejectsMissingDuplicateUnexpectedAndMalformedResponseIds(self):
        mutations = {
            "missing": lambda rows: rows[:-1],
            "extra": lambda rows: rows + [deepcopy(rows[0])],
            "duplicate": lambda rows: [rows[0], deepcopy(rows[0])],
            "unexpected": lambda rows: [dict(rows[0], id=999), rows[1]],
            "boolId": lambda rows: [dict(rows[0], id=True), rows[1]],
            "stringId": lambda rows: [dict(rows[0], id="42"), rows[1]],
        }
        for name, mutation in mutations.items():
            driver, _ = self.propertyBatchDriver(mutation=mutation)
            with self.subTest(name=name), self.assertRaises(AssertionError):
                driver.stringProperties([{"__handle__": "first"}, {"__handle__": "second"}], "sourceCreature")
            self.assertEqual(43, driver.session["next_request_id"])

    def testStringPropertiesBatchRejectsRpcToolAndResultErrors(self):
        mutations = {
            "notBatch": lambda rows: {},
            "notObject": lambda rows: [None],
            "version": lambda rows: [dict(rows[0], jsonrpc="1.0")],
            "rpcError": lambda rows: [dict(rows[0], error={"code": -32603, "message": "failed"})],
            "missingTool": lambda rows: [dict(rows[0], result=None)],
            "toolError": lambda rows: [dict(rows[0], result={"isError": True})],
            "badErrorFlag": lambda rows: [dict(rows[0], result={"isError": "false"})],
            "missingStructured": lambda rows: [dict(rows[0], result={})],
            "missingValue": lambda rows: [dict(rows[0], result={"structuredContent": {}})],
            "numberValue": lambda rows: [dict(rows[0], result={"structuredContent": {"result": 1}})],
            "nullValue": lambda rows: [dict(rows[0], result={"structuredContent": {"result": None}})],
        }
        for name, mutation in mutations.items():
            driver, _ = self.propertyBatchDriver(mutation=mutation)
            with self.subTest(name=name), self.assertRaises(AssertionError):
                driver.stringProperties([{"__handle__": "first"}], "sourceCreature")

    def testStringPropertiesBatchKeepsEmptyReadsFreeAndRejectsUnsafeInputBeforeTransport(self):
        driver, batches = self.propertyBatchDriver()
        self.assertEqual([], driver.stringProperties([], "sourceCreature"))
        self.assertEqual([], batches)
        self.assertEqual(41, driver.session["next_request_id"])
        invalid = (
            ("actor", "sourceCreature"),
            ([{}], "sourceCreature"),
            ([{"__handle__": ""}], "sourceCreature"),
            ([{"__handle__": 7}], "sourceCreature"),
            ([{"__handle__": "same"}] * 2, "sourceCreature"),
            ([{"__handle__": str(index)} for index in range(10001)], "sourceCreature"),
            ([{"__handle__": "actor"}], ""),
            ([{"__handle__": "actor"}], None),
        )
        for handles, key in invalid:
            with self.subTest(handles=len(handles), key=key), self.assertRaises(AssertionError):
                driver.stringProperties(handles, key)
        self.assertEqual([], batches)
        self.assertEqual(41, driver.session["next_request_id"])
        driver.record.assert_not_called()

    def testStringPropertiesBatchUsesActualStdioSendReadAndServerArrayHandler(self):
        import ast
        import io

        client_tree = ast.parse((MCP_SOURCE_ROOT / "test.py").read_text(encoding="utf-8"))
        server_tree = ast.parse((MCP_SOURCE_ROOT / "mcp.py").read_text(encoding="utf-8"))
        client_names = {"_send_rpc", "_read_rpc"}
        server_names = {"_handle_stdio_payload", "_is_jsonrpc_response", "_is_notification"}
        selected = [
            deepcopy(node)
            for tree, names in ((client_tree, client_names), (server_tree, server_names))
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef) and node.name in names
        ]
        self.assertEqual(client_names | server_names, {node.name for node in selected})
        self.assertEqual(5, len(selected))
        for node in selected:
            node.decorator_list = []
        selected.insert(
            0,
            next(node for node in server_tree.body if isinstance(node, ast.ClassDef) and node.name == "ProtocolError"),
        )
        selected.insert(0, ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0))
        namespace = {"json": json, "logger": Mock(), "time": SimpleNamespace(monotonic=lambda: 0)}
        exec(
            compile(
                ast.fix_missing_locations(ast.Module(body=selected, type_ignores=[])),
                "actual_stdio_transport_fragments",
                "exec",
            ),
            namespace,
        )
        source_values = {"first": "JALANT", "second": ""}
        server_calls, sent = [], []

        def handleMessage(request, *, transport, session_id):
            self.assertEqual(("stdio", None), (transport, session_id))
            self.assertEqual("tools/call", request["method"])
            self.assertEqual("engine_handle_call", request["params"]["name"])
            arguments = request["params"]["arguments"]
            self.assertEqual(("getStringProperty", ["sourceCreature"]), (arguments["method"], arguments["args"]))
            server_calls.append(arguments["handle"])
            return SimpleNamespace(
                response={
                    "jsonrpc": "2.0",
                    "id": request["id"],
                    "result": {"isError": False, "structuredContent": {"result": source_values[arguments["handle"]]}},
                }
            )

        server = SimpleNamespace(
            handle_message=handleMessage,
            _is_jsonrpc_response=namespace["_is_jsonrpc_response"],
            _is_notification=namespace["_is_notification"],
        )
        server._handle_stdio_payload = namespace["_handle_stdio_payload"].__get__(server)
        proc = SimpleNamespace(stdout=None)

        def write(data):
            sent.append(data)
            requests = json.loads(data)
            self.assertIsInstance(requests, list)
            responses = server._handle_stdio_payload(requests)
            self.assertIsInstance(responses, list)
            notice = {"jsonrpc": "2.0", "method": "notifications/message", "params": {"message": "model-only"}}
            proc.stdout = io.BytesIO((json.dumps(notice) + "\n" + json.dumps(responses) + "\n").encode("utf-8"))
            return len(data)

        proc.stdin = SimpleNamespace(write=write, flush=lambda: None)
        harness = SimpleNamespace(
            fail=self.fail,
            _record_mcp_request=Mock(),
            _readline=lambda source, deadline, **kwargs: source.stdout.readline(),
        )
        harness._send_rpc = namespace["_send_rpc"].__get__(harness)
        harness._read_rpc = namespace["_read_rpc"].__get__(harness)
        driver = self.driver()
        driver.harness, driver.session = harness, {"proc": proc, "next_request_id": 41}
        self.assertEqual(
            ["JALANT", ""],
            driver.stringProperties([{"__handle__": "first"}, {"__handle__": "second"}], "sourceCreature"),
        )
        self.assertEqual(["first", "second"], server_calls)
        self.assertEqual(1, len(sent))
        self.assertEqual(43, driver.session["next_request_id"])
        harness._record_mcp_request.assert_called_once()

    def playerFirstNpcOverlapDriver(self, directory, *, change=None):
        driver, state, actor, identities = self.nativeNpcEntryDriver(directory)
        state.update(position=(1, 0, 0), actorIndex=0, playerPositions=[], npcPositions=[])
        cycle = ((1, 0, 0), (2, 0, 0))
        contact = {"x": 1, "y": 0, "z": 0}
        self.appendNpcRecords(
            driver,
            state,
            [
                {
                    "event": "object_entered",
                    "map": driver.map_name,
                    "target": {**identities["player"], "isPlayer": True},
                    "cause": {**identities["moving-actor"], "isPlayer": False},
                    "targetCoords": contact,
                    "causeCoords": contact,
                }
            ],
        )

        def advance():
            before, npc_before = state["position"], cycle[state["actorIndex"]]
            state["turns"] += 1
            if state["path"]:
                state["position"] = state["path"].pop(0)
            point = dict(zip("xyz", state["position"]))
            records = [
                {
                    "event": "movement",
                    "map": driver.map_name,
                    "object": {**identities["player"], "isPlayer": True},
                    "from": dict(zip("xyz", before)),
                    "to": point,
                }
            ]
            if state["position"] != before and state["position"] == npc_before:
                state["visits"].append(state["turns"])
                entry = {
                    "event": "object_entered",
                    "map": driver.map_name,
                    "target": {**identities["moving-actor"], "isPlayer": False},
                    "cause": {**identities["player"], "isPlayer": True},
                    "targetCoords": point,
                    "causeCoords": point,
                }
                if change:
                    change(entry)
                records.append(entry)
            state["actorIndex"] = 1 - state["actorIndex"]
            npc_point = dict(zip("xyz", cycle[state["actorIndex"]]))
            records.append(
                {
                    "event": "movement",
                    "map": driver.map_name,
                    "object": {**identities["moving-actor"], "isPlayer": False},
                    "from": dict(zip("xyz", npc_before)),
                    "to": npc_point,
                }
            )
            if cycle[state["actorIndex"]] == state["position"]:
                records.append(
                    {
                        "event": "object_entered",
                        "map": driver.map_name,
                        "target": {**identities["player"], "isPlayer": True},
                        "cause": {**identities["moving-actor"], "isPlayer": False},
                        "targetCoords": point,
                        "causeCoords": point,
                    }
                )
            state["playerPositions"].append(state["position"])
            state["npcPositions"].append(cycle[state["actorIndex"]])
            self.appendNpcRecords(driver, state, records)

        driver.tick = Mock(side_effect=advance)
        return driver, state, actor, identities

    def testNpcCausedOverlapHoldsOnceBeforePlayerFirstWandererDeparture(self):
        with tempfile.TemporaryDirectory() as directory:
            driver, state, actor, _ = self.playerFirstNpcOverlapDriver(directory)
            after_tick, failure = Mock(), None
            try:
                driver.navigateTo("ritualWitness", after_tick=after_tick)
            except AssertionError as error:
                failure = error
            self.assertIsNone(failure, "Player-first wandering must permit a real entry within the unchanged budget")
            self.assertEqual((2, 1, 1), (state["turns"], driver.steps, after_tick.call_count))
            self.assertEqual([2], state["visits"])
            self.assertEqual([(1, 0, 0), (2, 0, 0)], state["playerPositions"])
            self.assertEqual([(2, 0, 0), (1, 0, 0)], state["npcPositions"])
            self.assertNotEqual(driver.coords(), driver.coords(actor))
            self.assertEqual([(1, 0, 0), (2, 0, 0)], [target for _turn, _origin, target in state["targets"]])
            self.assertEqual(1, len(driver._player_entries))
            driver.step.assert_not_called()

    def testNpcOverlapHoldUsesOrdinaryCurrentCellTargetOnceBeforeStaticFallback(self):
        with tempfile.TemporaryDirectory() as directory:
            driver, state, _actor, _ = self.npcOverlapDriver(directory)
            driver.navigateTo("ritualWitness")
            self.assertEqual([(1, 0, 0), (2, 0, 0), (1, 0, 0)], [target for _turn, _origin, target in state["targets"]])
            self.assertEqual((3, 2), (state["turns"], driver.steps))
            self.assertEqual(1, len(driver._player_entries))
            self.assertTrue(driver._player_entries[0]["cause"]["isPlayer"])

    def testNpcOverlapHoldStillRejectsForgedEntryAtUnchangedBudget(self):
        for changed in ("cause", "identity", "map", "coordinates"):
            with self.subTest(changed=changed), tempfile.TemporaryDirectory() as directory:

                def change(record):
                    if changed == "cause":
                        record["cause"]["isPlayer"] = False
                    elif changed == "identity":
                        record["target"]["typeId"] = "anotherWitness"
                    elif changed == "map":
                        record["map"] = "anotherMap"
                    else:
                        record["causeCoords"] = {"x": 99, "y": 0, "z": 0}

                driver, state, _actor, _ = self.playerFirstNpcOverlapDriver(directory, change=change)
                with self.assertRaisesRegex(AssertionError, "Authored route budget exhausted"):
                    driver.navigateTo("ritualWitness")
                self.assertEqual(128, state["turns"])
                self.assertEqual(
                    (1, 0, 0), state["targets"][0][2], "Rejected evidence must still use the ordinary initial hold"
                )
                driver.step.assert_not_called()

    def testNpcOverlapHoldRequiresNativeTraceAcknowledgmentAndNeverRunsForAdjacentVisit(self):
        with tempfile.TemporaryDirectory() as directory:
            driver, state, _actor, _ = self.playerFirstNpcOverlapDriver(directory)
            driver.harness._mcp_engine_call.return_value = False
            with self.assertRaisesRegex(AssertionError, "Native trace output unavailable"):
                driver.navigateTo("ritualWitness")
            self.assertEqual(0, state["turns"])
            self.assertEqual([], state["targets"])
        with tempfile.TemporaryDirectory() as directory:
            driver, state, _actor, _ = self.playerFirstNpcOverlapDriver(directory)
            driver.navigateTo("ritualWitness", adjacent=True)
            self.assertEqual(0, state["turns"])
            self.assertEqual([], state["targets"])
        with tempfile.TemporaryDirectory() as directory:
            driver, state, _actor, _ = self.npcOverlapDriver(directory)
            state["path"] = [(0, 0, 0)]
            observed = []
            driver.navigateTo("ritualWitness", after_tick=lambda: observed.append(driver.coords()))
            self.assertEqual((1, 0, 0), observed[0], "Ordinary current-cell target must clear a previously queued path")
            self.assertEqual((3, 2), (state["turns"], driver.steps))

    def campaignBroodDriver(self):
        driver = self.driver()
        driver.case = replace(driver.case, id="nouraajd_campaign_good")
        driver.map_name = "nouraajd"
        driver.session = {"proc": object()}
        driver._combat_trace_seq = 10
        driver.trace_path = Path("source-model-only.trace.jsonl")
        driver.assertNativeCombatOutcomes = Mock()
        state = {
            "version": 1,
            "stage": "scout",
            "slots": {
                slot: {"name": name, "status": "living" if slot == "scout" else "pending"}
                for slot, name in (
                    ("scout", "octobogzScout"),
                    ("brood", "octobogzShadowBrood"),
                    ("alpha", "octobogzAlpha"),
                )
            },
        }
        values = {
            "turn": 20,
            "epoch": 3,
            "exp": 4750,
            "hp": 98,
            "mana": 112,
            "receipt": "",
            "object": None,
            "victory": None,
        }
        calls = []

        def call(handle, method, *args):
            calls.append((handle, method, args))
            if method == "getStringProperty":
                return (
                    "octobogzHunt.v1:" + json.dumps(state) if args[0] == "octobogzHuntRegistry" else values["receipt"]
                )
            return {
                "getName": "actual-player",
                "getTurn": values["turn"],
                "getNumericProperty": values["exp"],
                "isAlive": values["hp"] > 0,
                "getHp": values["hp"],
                "getHpMax": 98,
                "getMapBindingEpoch": values["epoch"],
                "getMana": values["mana"],
                "getObjectByName": values["object"],
            }[method]

        driver.call = call
        driver.playerVictoryAgainst = lambda *args, **kwargs: values["victory"]
        return driver, state, values, calls

    @staticmethod
    def finishCampaignBrood(driver, state, values):
        state["stage"] = "brood"
        state["slots"]["scout"]["status"] = "dead"
        state["slots"]["brood"].update(
            status="dead",
            recovery={
                "hp": 70,
                "mana": 105,
                "level": 1,
                "exp": 0,
                "phase": "predator",
                "octobogzPulseUsed": False,
                "octobogzPulseEffectApplied": False,
                "enemyRoleUsed": False,
                "enemyRoleEffectApplied": False,
            },
        )
        values.update(
            turn=21,
            exp=5250,
            victory={
                "seq": 12,
                "event": "combat_finished",
                "map": "nouraajd",
                "outcome": 2,
                "attacker": {"name": "octobogzShadowBrood", "typeId": "OctoBogz", "isPlayer": False},
                "opponents": [{"name": "actual-player", "isPlayer": True}],
                "survivor": {"name": "actual-player", "isPlayer": True},
            },
        )
        driver._player_victory_history.append(values["victory"])

    def testCampaignBroodSourceTransitionRequiresAndRetainsFreshNativeVictoryWithoutHandle(self):
        driver, state, values, calls = self.campaignBroodDriver()
        driver.beginCampaignBroodWitness()
        before_victory_calls = len(calls)
        for _ in range(1000):
            driver.observeCampaignBroodWitness(after_pump=True)
        self.assertEqual(before_victory_calls, len(calls), "No Brood victory must add no polling RPCs")
        self.finishCampaignBrood(driver, state, values)
        driver.observeCampaignBroodWitness(after_pump=True)
        adapter = SimpleNamespace(confirmed_dead=set())
        driver.assertCampaignBroodDefeated(adapter)
        self.assertEqual({"brood"}, adapter.confirmed_dead)
        proof = driver._campaign_brood_witness["proof"]
        self.assertFalse(proof["directActorHandleObserved"])
        self.assertEqual(
            (10, 12, 70, 105),
            (
                proof["armSeq"],
                proof["combat"]["seq"],
                proof["transition"]["record"]["recovery"]["hp"],
                proof["transition"]["record"]["recovery"]["mana"],
            ),
        )
        values["victory"] = None
        driver.assertCampaignBroodDefeated(adapter)
        self.assertEqual(1, sum("campaignHuntDeathWitness" in action for action in driver.actions))
        calls_before = len(calls)
        for _ in range(1000):
            driver.observeCampaignBroodWitness(after_pump=True)
        self.assertEqual(calls_before, len(calls), "A certified death must add no road-recovery RPCs")
        self.assertTrue(all(not method.startswith(("set", "add", "remove", "hurt", "heal")) for _, method, _ in calls))

    def testCampaignBroodPendingToIncidentalDeathAcrossExistingPumpPassesRealAdapterGuard(self):
        from tests import test_octobogz_mcp as octobogz

        driver, state, values, _ = self.campaignBroodDriver()
        driver.engine = Mock(return_value={"__handle__": "loop"})
        driver.refresh = Mock()
        driver.assertSurvival = Mock()
        original_call = driver.call
        pumped = False

        def call(handle, method, *args):
            nonlocal pumped
            if method == "run":
                if not pumped:
                    pumped = True
                    self.finishCampaignBrood(driver, state, values)
                return None
            return original_call(handle, method, *args)

        driver.call = call
        with patch.object(octobogz.OctobogzMcpWalkthroughTest, "enterHunt", lambda adapter: adapter.pump()):
            driver.hunt("enterHunt")
        self.assertNotIn("brood", driver._hunt_adapter.hunt_actors)
        driver.hunt("recoverBeforeRemainingBrood", "Inquisitor")
        driver.hunt("defeat", "brood")
        self.assertEqual({"brood"}, driver._hunt_adapter.confirmed_dead)

    def testCampaignBroodRejectsDeadAtArmOrWithoutMovementAndNativeVictory(self):
        for failure in (
            "deadAtArm",
            "noPump",
            "noVictory",
            "staleVictory",
            "wrongWinner",
            "wrongType",
            "wrongMap",
            "wrongOutcome",
            "wrongEvent",
            "boolOutcome",
        ):
            with self.subTest(failure=failure):
                driver, state, values, _ = self.campaignBroodDriver()
                if failure == "deadAtArm":
                    self.finishCampaignBrood(driver, state, values)
                try:
                    driver.beginCampaignBroodWitness()
                    self.finishCampaignBrood(driver, state, values)
                    if failure == "noVictory":
                        values["victory"] = None
                    elif failure == "staleVictory":
                        values["victory"]["seq"] = 10
                    elif failure == "wrongWinner":
                        values["victory"]["survivor"]["name"] = "other-player"
                    elif failure == "wrongType":
                        values["victory"]["attacker"]["typeId"] = "other-creature"
                    elif failure == "wrongMap":
                        values["victory"]["map"] = "other-map"
                    elif failure == "wrongOutcome":
                        values["victory"]["outcome"] = 3
                    elif failure == "wrongEvent":
                        values["victory"]["event"] = "combat_started"
                    elif failure == "boolOutcome":
                        values["victory"]["outcome"] = True
                    driver.observeCampaignBroodWitness(after_pump=failure != "noPump")
                    driver.assertCampaignBroodDefeated(SimpleNamespace(confirmed_dead=set()))
                except AssertionError:
                    continue
                self.fail("An incomplete/forged campaign witness was accepted: " + failure)

    def testCampaignBroodRejectsMalformedRecoveryCohortBindingAndResourceState(self):
        for failure in (
            "missingRecovery",
            "deadSnapshot",
            "boolHp",
            "floatMana",
            "negativeMana",
            "zeroLevel",
            "negativeExp",
            "phase",
            "flag",
            "extraField",
            "name",
            "cohort",
            "mapBinding",
            "playerBinding",
            "defeat",
            "playerDead",
            "epoch",
            "stillRegistered",
            "noExperience",
            "backwardTurn",
            "version",
            "missingEnvelope",
        ):
            with self.subTest(failure=failure):
                driver, state, values, _ = self.campaignBroodDriver()
                driver.beginCampaignBroodWitness()
                self.finishCampaignBrood(driver, state, values)
                recovery = state["slots"]["brood"]["recovery"]
                if failure == "missingRecovery":
                    del state["slots"]["brood"]["recovery"]
                elif failure in {
                    "deadSnapshot",
                    "boolHp",
                    "floatMana",
                    "negativeMana",
                    "zeroLevel",
                    "negativeExp",
                    "phase",
                    "flag",
                    "extraField",
                }:
                    key, value = {
                        "deadSnapshot": ("hp", 0),
                        "boolHp": ("hp", True),
                        "floatMana": ("mana", 1.0),
                        "negativeMana": ("mana", -1),
                        "zeroLevel": ("level", 0),
                        "negativeExp": ("exp", -1),
                        "phase": ("phase", ""),
                        "flag": ("enemyRoleUsed", 1),
                        "extraField": ("invented", 1),
                    }[failure]
                    recovery[key] = value
                elif failure == "name":
                    state["slots"]["brood"]["name"] = "other-brood"
                elif failure == "cohort":
                    state["slots"]["alpha"]["name"] = "other-alpha"
                elif failure == "mapBinding":
                    driver.game_map = {"__handle__": "other-map"}
                elif failure == "playerBinding":
                    driver.player = {"__handle__": "other-player"}
                elif failure == "epoch":
                    values["epoch"] += 1
                elif failure == "defeat":
                    values["receipt"] = "native defeat"
                elif failure == "playerDead":
                    values["hp"] = 0
                elif failure == "stillRegistered":
                    values["object"] = {"__handle__": "registered-brood"}
                elif failure == "noExperience":
                    values["exp"] = 4750
                elif failure == "backwardTurn":
                    values["turn"] = 19
                elif failure == "version":
                    state["version"] = True
                elif failure == "missingEnvelope":
                    driver.string = lambda name: json.dumps(state)
                with self.assertRaises(AssertionError):
                    driver.observeCampaignBroodWitness(after_pump=True)

    def testCampaignBroodAdapterFallbackIsScopedAndKeepsCapturedPointerPathStrict(self):
        from tests import test_octobogz_mcp as octobogz

        driver, state, values, _ = self.campaignBroodDriver()
        driver.beginCampaignBroodWitness()
        self.finishCampaignBrood(driver, state, values)
        driver.observeCampaignBroodWitness(after_pump=True)
        with patch.object(octobogz.OctobogzMcpWalkthroughTest, "trackLivingHuntActors", return_value=None):
            driver.hunt("trackLivingHuntActors")
        adapter = driver._hunt_adapter
        adapter.assertSlotDefeated("brood")
        self.assertEqual({"brood"}, adapter.confirmed_dead)
        with patch.object(
            octobogz.OctobogzMcpWalkthroughTest,
            "assertSlotDefeated",
            side_effect=AssertionError("strict actual pointer"),
        ):
            adapter.hunt_actors["brood"] = {"__handle__": "actual-brood"}
            with self.assertRaisesRegex(AssertionError, "strict actual pointer"):
                adapter.assertSlotDefeated("brood")
            adapter.hunt_actors.clear()
            with self.assertRaisesRegex(AssertionError, "strict actual pointer"):
                adapter.assertSlotDefeated("alpha")
        driver.case = replace(driver.case, id="nouraajd_contract_early")
        del driver._campaign_brood_witness
        driver.beginCampaignBroodWitness()
        self.assertFalse(hasattr(driver, "_campaign_brood_witness"))
        with self.assertRaisesRegex(AssertionError, "actual living actor"):
            adapter.assertSlotDefeated("brood")

    def testCampaignBroodFallbackHealsOnceBeforeNextAlphaMovementUsingOwnedRecovery(self):
        from tests import test_octobogz_mcp as octobogz

        driver, state, values, _ = self.campaignBroodDriver()
        driver.beginCampaignBroodWitness()
        with patch.object(octobogz.OctobogzMcpWalkthroughTest, "trackLivingHuntActors", return_value=None):
            driver.hunt("trackLivingHuntActors")
        adapter = driver._hunt_adapter
        adapter._alpha_approach_recovery = None
        with patch.object(octobogz.OctobogzMcpWalkthroughTest, "captureAlphaApproachRecovery", return_value=None):
            adapter.captureAlphaApproachRecovery()
        self.finishCampaignBrood(driver, state, values)
        driver.observeCampaignBroodWitness(after_pump=True)
        values["hp"] = 79
        events = []

        def ownedRecovery(*, target_percent):
            self.assertEqual(100, target_percent)
            events.append("owned actual healing")
            values["hp"] = 98

        adapter.recoverBeforeRoadDeparture = ownedRecovery
        adapter.recoverIncidentalBroodBeforeMapTurn()
        adapter.recoverIncidentalBroodBeforeMapTurn()
        self.assertEqual(["owned actual healing"], events)
        self.assertEqual(21, values["turn"], "Witness/recovery must not issue another native map turn")
        self.assertEqual({"brood"}, adapter.confirmed_dead)

    def testCampaignBroodWitnessWaitsForQueuedVictoryRejectsChangedReceiptAndClosesAtHuntEnd(self):
        from tests import test_octobogz_mcp as octobogz

        driver, state, values, _ = self.campaignBroodDriver()
        driver.beginCampaignBroodWitness()
        self.finishCampaignBrood(driver, state, values)
        victory, values["victory"] = values["victory"], None
        driver.observeCampaignBroodWitness(after_pump=True)
        self.assertIsNotNone(driver._campaign_brood_witness["transition"])
        self.assertIsNone(driver._campaign_brood_witness["proof"])
        state["slots"]["brood"]["recovery"]["hp"] = 69
        values["victory"] = victory
        with self.assertRaisesRegex(AssertionError, "receipt changed"):
            driver.observeCampaignBroodWitness(after_pump=True)
        state["slots"]["brood"]["recovery"]["hp"] = 70
        driver.observeCampaignBroodWitness(after_pump=True)
        with patch.object(octobogz.OctobogzMcpWalkthroughTest, "defeat", return_value=None):
            driver.hunt("defeat", "brood")
        self.assertTrue(driver._campaign_brood_witness["closed"])
        driver.game_map = {"__handle__": "next-map"}
        driver.map_name = "ritual"
        values["epoch"] += 1
        driver.observeCampaignBroodWitness(after_pump=True)

    def testScopedSiegeObserverReceivesEveryFreshNativeBatchOnceAcrossRotation(self):
        with tempfile.TemporaryDirectory() as directory:
            driver, _ = self.roadDriver(roads={(0, 0, 0)})
            driver.trace_path = Path(directory) / "native.trace.jsonl"
            observer = Mock()
            driver._siege_mage_loot_witness = observer
            first = {"schema": "playtest_trace.v1", "seq": 1, "event": "movement", "map": "siege"}
            driver.trace_path.write_text(json.dumps(first) + "\n", encoding="utf-8")
            driver.assertSurvival()
            driver.assertSurvival()
            observer.observe.assert_called_once_with((first,))
            driver.trace_path.replace(Path(str(driver.trace_path) + ".1"))
            second = dict(first, seq=2)
            driver.trace_path.write_text(json.dumps(second) + "\n", encoding="utf-8")
            driver.assertSurvival()
            self.assertEqual([(first,), (second,)], [args[0] for args, _kwargs in observer.observe.call_args_list])
            del driver._siege_mage_loot_witness
            third = dict(first, seq=3)
            with driver.trace_path.open("a", encoding="utf-8") as output:
                output.write(json.dumps(third) + "\n")
            driver.assertSurvival()
            self.assertEqual(2, observer.observe.call_count)


if __name__ == "__main__":
    unittest.main()
