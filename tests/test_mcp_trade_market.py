# fall-of-nouraajd c++ dark fantasy game
# Copyright (C) 2026 Andrzej Lis
# SPDX-License-Identifier: GPL-3.0-or-later
"""Expose the actual opt-in headless callback market without refreshing its finite stock."""

from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import weakref

import mcp

ROOT = Path(__file__).resolve().parents[1]

CALLBACK_PROGRAM = """
import campaign
import json
import mcp
from pathlib import Path

instance = game.CGameLoader.loadGame()
try:
    campaign.start(instance, 'fallOfNouraajd', 'Warrior', 'humanRace')
    handler = instance.getGuiHandler()
    player = instance.getMap().getPlayer()
    assert instance.getGui() is None
    game.configure_playtest_trace(False)
    assert handler.getRequestedTradeMarket() is None
    dialog = instance.createObject('tavernDialog1')
    dialog.invokeAction('sell_beer')
    loop.run()
    assert handler.getRequestedTradeMarket() is None

    game.configure_playtest_trace(True, max_records=32)
    dialog.invokeAction('sell_beer')
    loop.run()
    market = handler.getRequestedTradeMarket()
    assert market is not None and market is handler.getRequestedTradeMarket()
    assert market.getTypeId() == 'tavernBeerMarket'
    requests = [json.loads(line) for line in game.get_playtest_trace_records()
                if json.loads(line).get('event') == 'trade_requested']
    assert len(requests) == 1 and requests[0]['market']['name'] == market.getName(), requests
    stock = market.getItems()
    assert sorted(item.getTypeId() for item in stock) == ['DarkBeer', 'DarkBeer', 'SpicedBeer']
    server = mcp.EngineMcpServer(Path.cwd(), Path.cwd())
    server.handles.update(handler=handler, player=player)
    def call(handle, method, *args):
        result = server._engine_handle_call({'handle': handle, 'method': method, 'args': list(args)})
        assert not result['isError'], result
        return result['structuredContent']['result']
    exposed = call('handler', 'getRequestedTradeMarket')
    assert server.handles[exposed['__handle__']] is market
    assert call('handler', 'getRequestedTradeMarket')['__handle__'] == exposed['__handle__']
    items = call(exposed['__handle__'], 'getItems')
    item = server.handles[items[0]['__handle__']]
    price = market.getSellCost(item)
    # Contract-only funding isolates market identity/depletion; this is not a gameplay receipt.
    player.addGold(price)
    gold_before = player.getGold()
    assert call(exposed['__handle__'], 'sellItem', {'__handle__': 'player'}, items[0]) is True
    assert player.getGold() == gold_before - price and item in player.getItems()
    assert market is handler.getRequestedTradeMarket() and item not in market.getItems()
    assert len(call(call('handler', 'getRequestedTradeMarket')['__handle__'], 'getItems')) == 2
    assert call(exposed['__handle__'], 'sellItem', {'__handle__': 'player'}, items[0]) is False
    assert player.getGold() == gold_before - price

    # A new authored callback is a real new request, not a getter-created replacement.
    dialog.invokeAction('sell_beer')
    loop.run()
    newer = handler.getRequestedTradeMarket()
    assert newer is not market and len(newer.getItems()) == 3 and len(market.getItems()) == 2
    game.configure_playtest_trace(False)
    assert handler.getRequestedTradeMarket() is None
    game.configure_playtest_trace(True, max_records=32)
    assert handler.getRequestedTradeMarket() is None
    dialog.invokeAction('sell_beer')
    loop.run()
    assert handler.getRequestedTradeMarket() is not None
    handler.showTrade(None)
    assert handler.getRequestedTradeMarket() is None
finally:
    game.configure_playtest_trace(False)
    instance.getContext().shutdown()
"""

LIFETIME_PROGRAM = """
from pathlib import Path
from time import monotonic
import uuid


def waitForTransition(instance, loop):
    deadline = monotonic() + 5
    scene = instance.getSceneManager()
    while True:
        loop.run()
        if not scene.isTransitionPending():
            return
        assert monotonic() < deadline, ('Trade map transition did not settle', scene.getTransitionStateName())


instance = game.CGameLoader.loadGame()
save_path = None
try:
    game.CGameLoader.startGameWithPlayer(instance, 'test', 'Warrior')
    handler = instance.getGuiHandler()
    game.configure_playtest_trace(True, max_records=32)
    first_map = instance.getMap()
    market = instance.createObject('CMarket')
    handler.showTrade(market)
    assert handler.getRequestedTradeMarket() is market
    slot = 'mcp-trade-contract-' + uuid.uuid4().hex
    assert game.CMapLoader.saveWithResult(first_map, slot)
    save_path = Path(instance.getResourcesProvider().getPath('save/' + slot + '.json'))
    assert save_path.is_file()
    game.CGameLoader.loadSavedGame(instance, slot)
    assert instance.getMap() is not first_map and handler.getRequestedTradeMarket() is None

    original = instance.getMap()
    handler.showTrade(market)
    assert handler.getRequestedTradeMarket() is market
    away = game.CMapTransitionRequest()
    away.targetMap = 'test'
    away.retainSourceMap = True
    assert instance.requestMapTransition(away)
    waitForTransition(instance, loop)
    assert instance.getMap() is not original
    back = game.CMapTransitionRequest()
    back.targetMap = 'test'
    back.reuseLoadedMap = True
    assert instance.requestMapTransition(back)
    waitForTransition(instance, loop)
    assert instance.getMap() is original
    # No getter ran while away: generation must invalidate the retained same-map instance.
    assert handler.getRequestedTradeMarket() is None
    handler.showTrade(market)
    assert handler.getRequestedTradeMarket() is market
    instance.getContext().shutdown()
    assert handler.getRequestedTradeMarket() is None
finally:
    game.configure_playtest_trace(False)
    instance.getContext().shutdown()
    if save_path is not None:
        save_path.unlink(missing_ok=True)
        save_path.with_name(save_path.name + '.bak').unlink(missing_ok=True)
"""

GUI_PROGRAM = """
import gc

instance = game.CGameLoader.loadGame()
try:
    game.configure_playtest_trace(True, max_records=16)
    handler = instance.getGuiHandler()
    market = instance.createObject('CMarket')
    assert handler.getRequestedTradeMarket() is None
    handler.showTrade(market)
    assert handler.getRequestedTradeMarket() is None, 'No active map may retain a request'
    orphan_owner = game.CGameLoader.loadGame()
    orphan = orphan_owner.getGuiHandler()
    orphan_owner.getContext().shutdown()
    del orphan_owner
    gc.collect()
    orphan.showTrade(market)
    assert orphan.getRequestedTradeMarket() is None
    game.CGameLoader.startGameWithPlayer(instance, 'test', 'Warrior')
    handler.showTrade(market)
    assert handler.getRequestedTradeMarket() is market
    game.CGameLoader.loadGui(instance)
    assert instance.getGui() is not None
    assert handler.getRequestedTradeMarket() is None, 'GUI sessions do not expose diagnostic markets'
    handler.showTrade(None)
    assert handler.getRequestedTradeMarket() is None
finally:
    game.configure_playtest_trace(False)
    instance.getContext().shutdown()
"""


class McpTradeMarketContractTest(unittest.TestCase):
    def testNonblockingDialogMcpReturnsTheSameNativePanelAndNullWithoutGeneralMutation(self):
        calls = []

        class CGameObject:
            pass

        class CDialog(CGameObject):
            pass

        class CGameGraphicsObject(CGameObject):
            pass

        class CGameDialogPanel(CGameGraphicsObject):
            pass

        class CGuiHandler(CGameObject):
            def openDialog(self, dialog):
                calls.append(dialog)
                return panel if dialog else None

        server = mcp.EngineMcpServer(ROOT, ROOT / "unused-native-build")
        panel, dialog, handler = CGameDialogPanel(), CDialog(), CGuiHandler()
        server.handles.update(handler=handler, dialog=dialog)
        for _ in range(2):
            result = server._engine_handle_call(
                {"handle": "handler", "method": "openDialog", "args": [{"__handle__": "dialog"}]}
            )
            self.assertFalse(result["isError"], result)
            handle = result["structuredContent"]["result"]["__handle__"]
            self.assertIs(panel, server.handles[handle])
        self.assertEqual([dialog, dialog], calls)
        result = server._engine_handle_call({"handle": "handler", "method": "openDialog", "args": [None]})
        self.assertFalse(result["isError"], result)
        self.assertIsNone(result["structuredContent"]["result"])
        self.assertEqual([dialog, dialog, None], calls)
        self.assertNotIn("openDialog", mcp.MCP_ALLOWED_EXPORTS)
        self.assertEqual(
            {"openDialog"},
            mcp.MCP_ALLOWED_HANDLE_METHODS["CGuiHandler"]
            & {"openDialog", "setDialog", "pushChild", "addChild", "removeChild"},
        )

    def testNonblockingDialogNativeSetupAndBindingRetainBlockingOwnership(self):
        source = (ROOT / "src/handler/CGuiHandler.cpp").read_text(encoding="utf-8")
        declaration = (ROOT / "src/handler/CGuiHandler.h").read_text(encoding="utf-8")
        binding = (ROOT / "src/core/bindings/CModuleWorld.cpp").read_text(encoding="utf-8")
        opening = "std::shared_ptr<CGameDialogPanel> CGuiHandler::openDialog(std::shared_ptr<CDialog> dialog) {"
        self.assertTrue(opening in source, "The typed nonblocking dialog API must exist")
        opener = source.split(opening, 1)[1].split("\n}\n", 1)[0]
        self.assertIn("return createDialogPanel(std::move(dialog), false);", opener)
        self.assertNotIn("runGuiTask", opener)
        self.assertNotIn("co_await", opener)
        setup = source.split("CGuiHandler::createDialogPanel(std::shared_ptr<CDialog> dialog, bool blocking) {", 1)[1]
        setup = setup.split("\n}\n", 1)[0]
        self.assertLess(setup.index("isMainThread()"), setup.index("_game.lock()"))
        for statement in ("panel->setDialog(dialog);", "gui->pushChild(panel);", "panel->reload();"):
            self.assertEqual(1, setup.count(statement))
        self.assertIn("std::current_exception()", setup)
        self.assertIn("std::rethrow_exception(primary)", setup)
        self.assertIn("panel->close();", setup)
        waiting = source.split("vstd::task<void> CGuiHandler::showDialogAsync", 1)[1].split(
            "\nvoid CGuiHandler::showLoot", 1
        )[0]
        for statement in (
            "co_await vstd::post(loop);",
            "createDialogPanel(std::move(dialog), true)",
            "ModalPanelOwner panelOwner{panel};",
            "co_await panel->awaitClosingAsync();",
        ):
            self.assertIn(statement, waiting)
        self.assertLess(waiting.index("ModalPanelOwner"), waiting.index("awaitClosingAsync"))
        self.assertNotIn("_game.lock()", waiting, "no strong game owner may survive the panel wait")
        self.assertIn("std::shared_ptr<CGameDialogPanel> openDialog(std::shared_ptr<CDialog> dialog);", declaration)
        self.assertIn('.def("openDialog", &CGuiHandler::openDialog', binding)
        native = (ROOT / "tests/unit/test_gui.cpp").read_text(encoding="utf-8")
        for name in (
            "testNonblockingDialogReturnsExactAttachedPanelWithoutPumping",
            "testDialogSetupFailureClosesItsPanelAndBlockingCancellationStillOwnsCleanup",
        ):
            self.assertEqual(1, native.count("void " + name + "()"))
            self.assertEqual(1, native.count("    " + name + "();"))
        self.assertTrue("constexpr int iterations = 64;" in native, "The fixed 64-open work guard must remain")
        self.assertTrue("factories == index + 1 && callbacks == 0" in native, "Factory and queue counts must be exact")
        self.assertTrue('"dialog-attach-primary"' in native, "The actual attachment-failure seam must remain")

    def testNativeUiReadAndKeyboardCallsCrossTheActualServerBoundary(self):
        calls = []

        class CGameObject:
            pass

        class CGameGraphicsObject(CGameObject):
            def getChildren(self):
                return []

            def getParent(self):
                return None

            def keyboardEvent(self, gui, event_type, key):
                calls.append((gui, event_type, key))
                return True

        class CGameCampaignPanel(CGameGraphicsObject):
            def getTitle(self):
                return "Actual source title"

            def getBody(self):
                return "Actual source body"

            def isDismissed(self):
                return False

        class CGameCampaignBrowserPanel(CGameGraphicsObject):
            def getSelectedId(self):
                return "source-item-instance"

            def hasChoice(self):
                return False

        server = mcp.EngineMcpServer(ROOT, ROOT / "unused-native-build")
        gui, reader, browser = CGameGraphicsObject(), CGameCampaignPanel(), CGameCampaignBrowserPanel()
        server.handles.update(gui=gui, reader=reader, browser=browser)
        expected = (
            ("gui", "getChildren", [], []),
            ("reader", "getParent", [], None),
            ("reader", "getTitle", [], "Actual source title"),
            ("reader", "getBody", [], "Actual source body"),
            ("reader", "isDismissed", [], False),
            ("browser", "getSelectedId", [], "source-item-instance"),
            ("browser", "hasChoice", [], False),
            ("browser", "keyboardEvent", [{"__handle__": "gui"}, 768, 13], True),
        )
        for handle, method, args, value in expected:
            with self.subTest(handle=handle, method=method):
                response = server._engine_handle_call({"handle": handle, "method": method, "args": args})
                self.assertFalse(response["isError"], response)
                self.assertEqual(value, response["structuredContent"]["result"])
        self.assertEqual([(gui, 768, 13)], calls)

    def testNativeUiSurfaceKeepsGeneralMutationAndWorldLookalikesDeniedBeforeGetattr(self):
        touched = []

        class CGameObject:
            def __getattribute__(self, name):
                if name in {
                    "getChildren",
                    "pushChild",
                    "addChild",
                    "removeChild",
                    "setObjectProperty",
                    "setDialog",
                    "mouseEvent",
                    "close",
                }:
                    touched.append(name)
                    raise AssertionError("Denied method must not be dereferenced")
                return object.__getattribute__(self, name)

        class CGameGraphicsObject(CGameObject):
            pass

        class CGameCampaignPanel(CGameGraphicsObject):
            pass

        server = mcp.EngineMcpServer(ROOT, ROOT / "unused-native-build")
        server.handles.update(world=CGameObject(), panel=CGameCampaignPanel())
        denied = ("pushChild", "addChild", "removeChild", "setObjectProperty", "setDialog", "mouseEvent", "close")
        for method in denied:
            with self.subTest(method=method):
                response = server._engine_handle_call({"handle": "panel", "method": method})
                self.assertTrue(response["isError"])
                self.assertIn("not exported", response["structuredContent"]["error"])
        response = server._engine_handle_call({"handle": "world", "method": "getChildren"})
        self.assertTrue(response["isError"])
        self.assertIn("not exported", response["structuredContent"]["error"])
        self.assertEqual([], touched)

    def testNativeUiAllowlistAddsOnlyTheExistingTypedInspectionAndKeyboardSurface(self):
        self.assertEqual(
            {"getChildren", "getParent", "keyboardEvent"},
            mcp.MCP_ALLOWED_HANDLE_METHODS.get("CGameGraphicsObject", set()),
        )
        self.assertEqual(
            {"getTitle", "getBody", "isDismissed"}, mcp.MCP_ALLOWED_HANDLE_METHODS.get("CGameCampaignPanel", set())
        )
        self.assertEqual(
            {"getSelectedId", "hasChoice"}, mcp.MCP_ALLOWED_HANDLE_METHODS.get("CGameCampaignBrowserPanel", set())
        )
        self.assertNotIn("getChildren", mcp.MCP_ALLOWED_HANDLE_METHODS["CGameObject"])
        for method in ("pushChild", "addChild", "removeChild", "setObjectProperty", "close"):
            self.assertFalse(any(method in methods for methods in mcp.MCP_ALLOWED_HANDLE_METHODS.values()))

    def testInventoryInputIsLimitedToListAndButtonWidgets(self):
        surface = mcp.MCP_ALLOWED_HANDLE_METHODS
        self.assertEqual(
            {"CListView", "CButton"}, {name for name, methods in surface.items() if "mouseEvent" in methods}
        )
        self.assertEqual({"getRuntimeGridSize", "getCellSize", "getProxiedObjects", "mouseEvent"}, surface["CListView"])
        self.assertEqual({"getResolvedRect", "mouseEvent"}, surface["CButton"])
        self.assertEqual({"getObject"}, surface["CAnimation"])

        class CGameGraphicsObject:
            def __init__(self, kind):
                self.kind = kind

            def getType(self):
                return self.kind

        with patch.dict(mcp.sys.modules, {"_game": SimpleNamespace(CGameGraphicsObject=CGameGraphicsObject)}):
            admitted = mcp.EngineMcpServer._allowed_handle_methods_for
            self.assertIn("mouseEvent", admitted(CGameGraphicsObject("CButton")))
            self.assertNotIn("mouseEvent", admitted(CGameGraphicsObject("CGameDialogPanel")))

    def testOnlyTheReadOnlyGetterIsAddedToTheExistingHandlerSurface(self):
        self.assertIn("getRequestedTradeMarket", mcp.MCP_ALLOWED_HANDLE_METHODS["CGuiHandler"])
        self.assertNotIn("setRequestedTradeMarket", mcp.MCP_ALLOWED_HANDLE_METHODS["CGuiHandler"])
        self.assertNotIn("getRequestedTradeMarket", mcp.MCP_ALLOWED_EXPORTS)

    def testGetterSerializesTheSameActualInstanceAndDepletedStockThroughExistingHandles(self):
        class CMarket:
            def __init__(self):
                self.items = [object(), object()]

            def getItems(self):
                return self.items

        actual = CMarket()

        class CGuiHandler:
            def getRequestedTradeMarket(self):
                return actual

        server = mcp.EngineMcpServer(ROOT, ROOT / "unused-native-build")
        server.handles["handler"] = CGuiHandler()

        def call(handle, method):
            result = server._engine_handle_call({"handle": handle, "method": method})
            self.assertFalse(result["isError"], result)
            return result["structuredContent"]["result"]

        first = call("handler", "getRequestedTradeMarket")
        second = call("handler", "getRequestedTradeMarket")
        self.assertEqual(first["__handle__"], second["__handle__"])
        self.assertIs(actual, server.handles[first["__handle__"]])
        items = call(first["__handle__"], "getItems")
        actual.items.pop(0)
        after = call(call("handler", "getRequestedTradeMarket")["__handle__"], "getItems")
        self.assertEqual(items[1]["__handle__"], after[0]["__handle__"])
        self.assertEqual(1, len(after))

    def testAbsentRequestIsNullAndDoesNotCreateAMarketHandle(self):
        class CGuiHandler:
            def getRequestedTradeMarket(self):
                return None

        server = mcp.EngineMcpServer(ROOT, ROOT / "unused-native-build")
        server.handles["handler"] = CGuiHandler()
        before = dict(server.handles)
        result = server._engine_handle_call({"handle": "handler", "method": "getRequestedTradeMarket"})
        self.assertFalse(result["isError"], result)
        self.assertIsNone(result["structuredContent"]["result"])
        self.assertEqual(before, server.handles)

    def testNativeContractProgramsHaveValidSyntaxWithoutExecutingNativeCode(self):
        for program in (CALLBACK_PROGRAM, LIFETIME_PROGRAM, GUI_PROGRAM):
            compile(program, "<native trade market contract>", "exec")

    def testRetainedTradeFixtureWaitsForIdleAfterBothTransitionRequests(self):
        import ast

        tree = ast.parse(LIFETIME_PROGRAM)
        function = next(
            (node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "waitForTransition"), None
        )
        self.assertIsNotNone(function, "The native fixture needs a bounded settled-transition wait")
        namespace = {"monotonic": lambda: 0}
        exec(compile(ast.Module(body=[function], type_ignores=[]), "<trade transition wait>", "exec"), namespace)
        steps = []
        # The destination map can already be current while entry work still holds Transitioning.
        scene = SimpleNamespace(isTransitionPending=lambda: len(steps) < 3)
        instance = SimpleNamespace(getSceneManager=lambda: scene)
        loop = SimpleNamespace(run=lambda: steps.append("pump"))
        namespace["waitForTransition"](instance, loop)
        self.assertEqual(["pump"] * 3, steps)
        waits = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "waitForTransition"
        ]
        self.assertEqual(2, len(waits), "Both outward and return transitions must settle before final assertions")
        self.assertIn("assert instance.requestMapTransition(back)", LIFETIME_PROGRAM)
        self.assertIn("assert instance.getMap() is original", LIFETIME_PROGRAM)
        self.assertIn("assert handler.getRequestedTradeMarket() is None", LIFETIME_PROGRAM)

    def testRetainedTradeFixtureStillFailsWhenTransitionNeverSettles(self):
        import ast

        tree = ast.parse(LIFETIME_PROGRAM)
        function = next(
            (node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "waitForTransition"), None
        )
        self.assertIsNotNone(function)
        times = iter((0, 6))
        namespace = {"monotonic": lambda: next(times)}
        exec(compile(ast.Module(body=[function], type_ignores=[]), "<trade transition wait>", "exec"), namespace)
        scene = SimpleNamespace(isTransitionPending=lambda: True, getTransitionStateName=lambda: "Transitioning")
        instance = SimpleNamespace(getSceneManager=lambda: scene)
        loop = SimpleNamespace(run=lambda: None)
        with self.assertRaisesRegex(AssertionError, "Trade map transition did not settle"):
            namespace["waitForTransition"](instance, loop)

    def testMissingOwnerFixtureUsesARealContextHandlerAfterOwnerRelease(self):
        owners = []
        requests_without_owner = []
        created_types = []
        trace_enabled = False

        class Handler:
            def __init__(self, owner):
                self.owner = weakref.ref(owner)
                self.market = None

            def showTrade(self, market):
                owner = self.owner()
                self.market = None
                if owner is None:
                    requests_without_owner.append(market)
                elif market is not None and owner.world is not None and owner.gui is None and trace_enabled:
                    self.market = market

            def getRequestedTradeMarket(self):
                owner = self.owner()
                if owner is None or owner.world is None or owner.gui is not None or not trace_enabled:
                    self.market = None
                return self.market

        class Instance:
            def __init__(self):
                self.world = None
                self.gui = None
                self.handler = Handler(self)
                self.active = True

            def createObject(self, type_id):
                created_types.append(type_id)
                return object() if type_id == "CMarket" else None

            def getGuiHandler(self):
                return self.handler

            def getGui(self):
                return self.gui

            def getContext(self):
                return self

            def shutdown(self):
                self.active = False
                self.world = None
                self.handler = None

        def loadGame():
            instance = Instance()
            owners.append(weakref.ref(instance))
            return instance

        def startGameWithPlayer(instance, map_name, class_id):
            self.assertEqual(("test", "Warrior"), (map_name, class_id))
            self.assertTrue(instance.active)
            instance.world = object()

        def configureTrace(enabled, **kwargs):
            nonlocal trace_enabled
            trace_enabled = enabled

        game = SimpleNamespace(
            CGameLoader=SimpleNamespace(
                loadGame=loadGame,
                startGameWithPlayer=startGameWithPlayer,
                loadGui=lambda instance: setattr(instance, "gui", object()),
            ),
            configure_playtest_trace=configureTrace,
        )
        exec(compile(GUI_PROGRAM, "<actual trade market owner fixture>", "exec"), {"game": game})
        self.assertEqual(["CMarket"], created_types)
        self.assertEqual(2, len(owners))
        self.assertTrue(all(owner() is None for owner in owners))
        self.assertEqual(1, len(requests_without_owner))
        self.assertFalse(trace_enabled)


class McpTradeMarketRuntimeTest(unittest.TestCase):
    def runChild(self, program):
        from tests.test_python_callback_lifecycle import PythonCallbackLifecycleTest

        return PythonCallbackLifecycleTest.runChild(self, program, timeout_seconds=90)

    def testActualHeadlessTavernCallbackExposesOneFiniteMarketThroughMcp(self):
        self.runChild(CALLBACK_PROGRAM)

    def testMapReloadPersistentRoundTripAndShutdownInvalidateTheRequest(self):
        self.runChild(LIFETIME_PROGRAM)

    def testMissingMapOrGameAndAnOffscreenGuiNeverExposeTheRequest(self):
        self.runChild(GUI_PROGRAM)


if __name__ == "__main__":
    unittest.main()
