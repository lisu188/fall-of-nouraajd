# fall-of-nouraajd c++ dark fantasy game
# Copyright (C) 2026 Andrzej Lis
# SPDX-License-Identifier: GPL-3.0-or-later
"""Pure source-callback regressions for authored campaign route expectations."""

import ast
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import ANY, Mock, patch

from tests.castle_walkthrough import MAP_NAMES, TransitRoutes, authoredMap
from tests import gameplay_routes_campaigns as campaigns
from tests.gameplay_routes_campaigns import AUTHORED_UNREACHABLE, CASES, castleTownRest, ritualCountdownAfterTurn
from tests.gameplay_routes_maps import testMarket as authoredTestMarket
from tests.test_gameplay_route_dialogs import authoredFunction
from tests.hook_flow_support import installHookFlows


class GameplayCampaignRouteTest(unittest.TestCase):
    def ritualPrerequisiteDriver(self, *, started=False, destroyed=0):
        positions, _walkable = campaigns.authoredRegion("ritual")
        checks = {}

        def check(branch, condition, **evidence):
            self.assertTrue(condition, (branch, evidence))
            checks[branch] = evidence

        def navigate(name, **kwargs):
            if name == "anchorNorth":
                raise StopIteration("authored activation")

        driver = SimpleNamespace(
            test=self,
            map_name="ritual",
            flag=lambda name: started if name == "ritual_started" else name == "ritual_initialized",
            number=lambda name: destroyed,
            questNames=lambda: campaigns.RITUAL_QUESTS,
            check=check,
            navigateTo=Mock(side_effect=navigate),
            select=Mock(),
            object=Mock(return_value=object()),
            condition=lambda dialog, condition: condition == "need_more_work",
            coords=lambda: positions["chapelRecords"],
            navigateCoords=Mock(side_effect=StopIteration("authored activation")),
        )
        return driver, checks, positions

    def testRitualPrerequisitesAvoidAnchorsAndThresholdBeforeBothActivationBranches(self):
        for activation in ("threshold", "anchor"):
            with self.subTest(activation=activation):
                driver, checks, positions = self.ritualPrerequisiteDriver()
                with (
                    patch.object(campaigns, "atStart"),
                    patch.object(campaigns, "verifyJournals"),
                    patch.object(campaigns, "verifyInactiveRitualCaves"),
                    self.assertRaisesRegex(StopIteration, "authored activation"),
                ):
                    campaigns.finishRitualAndSiege(driver, "bad", activation)
                approaches = driver.navigateTo.call_args_list[:2]
                self.assertEqual([("ritualWitness",), ("chapelRecords",)], [call.args for call in approaches])
                for call in approaches:
                    cells = call.kwargs["allowed_cells"]
                    for name in ("anchorNorth", "anchorCrypt", "anchorSanctum", "sanctumThreshold"):
                        self.assertNotIn(positions[name], cells)
                    self.assertIn(positions["chapelRecords"], cells)
                driver.select.assert_called_once_with("chapelWarningDialog", "ENTRY", 0)
                self.assertEqual({"ritualStarted": False, "anchorsDestroyed": 0}, checks["ritual.captive.locked"])

    def testRitualPrerequisitesCannotCreditAnAlreadyStartedOrDestroyedAnchor(self):
        for state in ({"started": True}, {"destroyed": 1}):
            with self.subTest(state=state):
                driver, _checks, _positions = self.ritualPrerequisiteDriver(**state)
                with (
                    patch.object(campaigns, "atStart"),
                    patch.object(campaigns, "verifyJournals"),
                    patch.object(campaigns, "verifyInactiveRitualCaves"),
                    self.assertRaisesRegex(AssertionError, "ritual.captive.locked"),
                ):
                    campaigns.finishRitualAndSiege(driver, "bad", "threshold")
                driver.navigateCoords.assert_not_called()

    def testCastlePortalTourCoversEveryDirectionWithoutCrossingTheFinalObjective(self):
        # The old ID order cost 3,652 commands just to visit portals, exhausting the campaign action budget.
        steps = 0
        for map_name in MAP_NAMES:
            _, objects, walkable, portals, mission = authoredMap(map_name)
            reserved = objects[mission["objectiveIds"][-1]]["coords"]
            supplies = sorted(name for name, value in objects.items() if value.get("class") == "CastleSupply")
            origin = objects[supplies[-1]]["coords"]
            expected = {name for name, value in objects.items() if value.get("class") == "CastlePortal"}
            tour = list(campaigns.castlePortalRoute(objects, walkable, portals, origin, reserved))
            self.assertCountEqual(expected, [name for name, _, _ in tour])
            for name, approach, target in tour:
                source = objects[name]["coords"]
                leg = campaigns.shortestRoute(walkable - {reserved}, portals, origin, approach)
                self.assertNotIn(reserved, (arrival for _, arrival in leg))
                self.assertNotIn(reserved, (source, target))
                if objects[name]["properties"]["campaign_portalKind"] == "diagonalPassage":
                    self.assertEqual(source, approach)
                    self.assertIn(target, portals.passages[source])
                else:
                    self.assertEqual(1, sum(abs(a - b) for a, b in zip(source, approach)))
                    self.assertEqual(target, portals[source])
                steps += len(leg) + 1
                origin = target
        self.assertLessEqual(steps, 2200)

    def testCastleSupplyRepeatSnapshotsAfterCrossingAnUnclaimedAdjacentSupply(self):
        authored = authoredMap("castleHomecoming")[1]
        target_name = "castleHomecomingAlly1426"
        source = authored[target_name]["coords"]
        for adjacent_name in ("castleHomecomingAlly1430", "castleHomecomingSupportPikeman"):
            with self.subTest(adjacent=adjacent_name):
                neighbor = authored[adjacent_name]["coords"]
                self.assertEqual(1, sum(abs(a - b) for a, b in zip(source, neighbor)))
                state = {"gold": 0, "flags": set(), "position": source, "items": [], "entries": []}
                player = SimpleNamespace(
                    healProc=Mock(),
                    addItem=state["items"].append,
                    addGold=lambda amount: state.update(gold=state["gold"] + amount),
                )
                game_map, game = object(), object()

                def claim_once(owner, key):
                    if key in state["flags"]:
                        return False
                    state["flags"].add(key)
                    return True

                town_services = Mock()

                def showTownServicesFlow(*args):
                    town_services(*args)
                    yield from ()

                on_enter = authoredFunction(
                    "res/plugins/castle_campaign.py",
                    "onEnter",
                    class_id="CastleSupply",
                    canInteract=lambda actor, cause: cause is player,
                    claim_once=claim_once,
                    rewardSnapshot=Mock(return_value={}),
                    showRewardReceipt=Mock(),
                    showTownServices=town_services,
                    showTownServicesFlow=showTownServicesFlow,
                )
                actors = {
                    name: SimpleNamespace(
                        getMap=lambda: game_map,
                        getGame=lambda: game,
                        getName=lambda name=name: name,
                        getNumericProperty=lambda key, name=name: int(authored[name]["properties"][key]),
                        getStringProperty=lambda key: "",
                    )
                    for name in (target_name, adjacent_name)
                }

                def enter(coords):
                    state["position"] = coords
                    for name in (target_name, adjacent_name):
                        if authored[name]["coords"] == coords:
                            state["entries"].append(name)
                            on_enter(actors[name], SimpleNamespace(getCause=lambda: player))

                def step(coords):
                    self.assertEqual(1, sum(abs(a - b) for a, b in zip(state["position"], coords)))
                    enter(coords)

                def revisit(name):
                    enter(neighbor)
                    enter(source)

                driver = SimpleNamespace(
                    test=self,
                    map_name="castleHomecoming",
                    gold=lambda: state["gold"],
                    flag=lambda key: key in state["flags"],
                    coords=lambda: state["position"],
                    step=step,
                    revisit=revisit,
                    check=lambda branch, condition, **evidence: self.assertTrue(condition, branch),
                )
                with patch.object(campaigns, "castleNavigate", side_effect=lambda d, coords, *args: enter(coords)):
                    campaigns.castleSupply(
                        driver, target_name, authored, {source, neighbor}, TransitRoutes(), (100, 100, 0)
                    )
                self.assertEqual([target_name, adjacent_name, target_name], state["entries"])
                self.assertEqual(
                    sum(int(authored[name]["properties"]["campaign_rewardGold"]) for name in actors), state["gold"]
                )
                self.assertEqual(["LifePotion", "LifePotion"], state["items"])

    def testPrematureThroneEntryPreservesRewardsQuestsAndCampaign(self):
        path = Path(__file__).resolve().parents[1] / "res/maps/usurpergate/script.py"
        tree = ast.parse(path.read_text(encoding="utf-8"))
        loader = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "load")
        callback = next(
            node for node in loader.body if isinstance(node, ast.ClassDef) and node.name == "ObsidianThrone"
        )
        callback.decorator_list = []
        defaults = next(
            node
            for node in loader.body
            if isinstance(node, ast.FunctionDef) and node.name == "usurpergate_flags_default"
        )
        namespace = {
            "CEvent": object,
            "requirementMessage": Mock(),
            "claim_once": Mock(),
            "campaign": SimpleNamespace(complete_scenario=Mock()),
            "rewardSnapshot": Mock(),
            "showRewardReceipt": Mock(),
            "THRONE_GOLD_REWARD": 500,
        }
        installHookFlows(namespace)
        exec(compile(ast.Module(body=[defaults, callback], type_ignores=[]), str(path), "exec"), namespace)
        for mercy in (False, True):
            with self.subTest(mercy=mercy):
                namespace["requirementMessage"].reset_mock()
                flags = {
                    "usurpergate_intro": True,
                    "usurper_defeated": False,
                    "throne_taken": False,
                    "throne_reward_claimed": False,
                    "mercy_route_applied": mercy,
                }
                initial = dict(flags)
                player = SimpleNamespace(isPlayer=lambda: True, addGold=Mock(), checkQuests=Mock())
                game = object()
                game_map = SimpleNamespace(
                    getBoolProperty=lambda name: flags.get(name, False),
                    setBoolProperty=lambda name, value: flags.update({name: value}),
                    getGame=lambda: game,
                    getPlayer=Mock(return_value=player),
                )
                throne = namespace["ObsidianThrone"]()
                throne.getMap = lambda: game_map
                throne.getGame = Mock(return_value=game)
                namespace["runUiFlow"](None, throne.onEnterFlow(SimpleNamespace(getCause=lambda: player)))
                self.assertEqual(initial, flags)
                namespace["requirementMessage"].assert_called_once_with(game, throne, ANY)
                player.addGold.assert_not_called()
                player.checkQuests.assert_not_called()
                game_map.getPlayer.assert_not_called()
                throne.getGame.assert_not_called()
                namespace["claim_once"].assert_not_called()
                namespace["rewardSnapshot"].assert_not_called()
                namespace["showRewardReceipt"].assert_not_called()
                namespace["campaign"].complete_scenario.assert_not_called()

    def testMapMarketRequiresBothAffordabilityOutcomesAndExactIdentityTransfer(self):
        player, market, shop, item, loot = (
            {"__handle__": name} for name in ("player", "market", "shop", "item", "loot")
        )
        state = {"gold": 0, "stock": [item], "owned": []}
        checks, sales = [], []

        def call(handle, method, *args):
            if method == "getObjectProperty":
                return market
            if method == "getItems":
                return list(state["owned"] if handle == player else state["stock"])
            if method == "getSellCost":
                return 10
            if method == "getBuyCost":
                return 25
            if method == "sellItem":
                if state["gold"] < 10:
                    return False
                self.assertIn(args[1], state["stock"])
                state["gold"] -= 10
                state["stock"].remove(args[1])
                state["owned"].append(args[1])
                return True
            self.fail(method)

        def sell(name, actual_item):
            self.assertEqual("market1", name)
            self.assertEqual(loot, actual_item)
            self.assertIn(loot, state["owned"])
            state["owned"].remove(loot)
            state["stock"].append(loot)
            state["gold"] += 25
            sales.append(actual_item)

        def check(branch, condition, **evidence):
            self.assertTrue(condition, branch)
            checks.append(branch)

        driver = SimpleNamespace(
            test=self,
            player=player,
            navigateTo=Mock(),
            object=lambda name: shop,
            call=call,
            gold=lambda: state["gold"],
            sellAt=sell,
            check=check,
        )
        authoredTestMarket(driver, False)
        self.assertEqual({"gold": 0, "stock": [item], "owned": []}, state)
        state["owned"].append(loot)
        authoredTestMarket(driver, True, {"loot"})
        self.assertEqual(["test.market.insufficientGold", "test.market.purchased"], checks)
        self.assertEqual([loot], sales)
        self.assertEqual({"gold": 15, "stock": [loot], "owned": [item]}, state)

    def testFinalCastleCapturePaysExactlyCaptureAndVictoryRewardsOnce(self):
        path = Path(__file__).resolve().parents[1] / "res/plugins/castle_campaign.py"
        tree = ast.parse(path.read_text(encoding="utf-8"))
        callbacks = [
            node
            for node in tree.body
            if isinstance(node, ast.FunctionDef)
            and node.name in ("captureObjective", "finishMission", "captureObjectiveFlow", "finishMissionFlow")
        ]
        for map_name in MAP_NAMES:
            with self.subTest(map=map_name):
                _, objects, _, _, mission = authoredMap(map_name)
                target = mission["objectiveIds"][-1]
                target_properties = objects[target]["properties"]
                flags = {"captured:" + name: name != target for name in mission["objectiveIds"]}
                flags.update({"defeated:" + name: True for name in mission["defenderIds"]})
                state = {"gold": 137}
                campaign = SimpleNamespace(state=lambda game: None, complete_scenario=Mock())
                game_map = SimpleNamespace(
                    getBoolProperty=lambda name: flags.get(name, False),
                    setBoolProperty=lambda name, value: flags.update({name: value}),
                )
                game = SimpleNamespace(getMap=lambda: game_map)
                player = SimpleNamespace(
                    isAlive=lambda: True,
                    getGold=lambda: state["gold"],
                    addGold=lambda value: state.update(gold=state["gold"] + value),
                    setBoolProperty=Mock(),
                    addQuest=Mock(),
                    checkQuests=Mock(),
                )
                game_map.getPlayer, game_map.getGame = lambda: player, lambda: game
                marker = SimpleNamespace(
                    getMap=lambda: game_map,
                    getGame=lambda: game,
                    setStringProperty=Mock(),
                    getNumericProperty=lambda name: target_properties[name],
                    getStringProperty=lambda name: (
                        target if name == "campaign_objectiveId" else target_properties.get(name, "")
                    ),
                )
                namespace = {
                    "missionData": lambda game_map: mission,
                    "canInteract": lambda marker, player: True,
                    "objectiveFlag": lambda name: "captured:" + name,
                    "defeatedFlag": lambda name: "defeated:" + name,
                }
                game_module = SimpleNamespace(
                    campaign=campaign,
                    requirementMessage=Mock(),
                    rewardSnapshot=lambda player: {"gold": player.getGold()},
                    showRewardReceipt=Mock(),
                )
                installHookFlows(game_module)
                exec(compile(ast.Module(body=callbacks, type_ignores=[]), str(path), "exec"), namespace)
                with patch.dict(sys.modules, {"game": game_module}):
                    self.assertTrue(namespace["captureObjective"](marker, player))
                    self.assertEqual(
                        137 + target_properties["campaign_rewardGold"] + mission["victoryGold"], state["gold"]
                    )
                    self.assertFalse(namespace["captureObjective"](marker, player))
                    self.assertEqual(
                        137 + target_properties["campaign_rewardGold"] + mission["victoryGold"], state["gold"]
                    )
                campaign.complete_scenario.assert_called_once()
                player.checkQuests.assert_called_once()

    def testTownRestUsesAnEarlierNaturalInjuryAndRetainsBlockedDefenders(self):
        positions = {"town": (0, 0, 0), "ally": (1, 0, 0), "harmless": (2, 0, 0), "optional": (9, 0, 0)}
        positions.update({"injures" + str(index): (index + 3, 0, 0) for index in range(6)})
        objects = {name: {"coords": coords, "properties": {}} for name, coords in positions.items()}
        for name in ("town", "ally", "optional"):
            objects[name]["class"] = "CastleSupply"
        objects["town"]["properties"] = {"campaign_loyalTown": True, "campaign_isTown": True}
        state = {"coords": (0, 0, 0), "hp": 20, "gold": 0, "townVisits": 0}
        claimed = set()
        checks, visits, fights = [], [], []
        defeated = set()
        driver = SimpleNamespace(
            test=self,
            player={"__handle__": "player"},
            class_id="Warrior",
            recoveryEnabled=True,
            coords=lambda: state["coords"],
            gold=lambda: state["gold"],
            flag=lambda name: name in claimed,
            object=lambda name, required=False: None if name in defeated else {"__handle__": name},
            call=lambda handle, method: state["hp"] if method == "getHp" else 20,
        )

        def navigate(driver, coords, walkable, portals, reserved):
            state["coords"] = coords
            visits.append(coords)
            if len(visits) > 1:
                self.assertNotIn(positions["optional"], walkable)
            if coords == positions["town"]:
                state["townVisits"] += 1
                if state["townVisits"] == 1:
                    state.update(hp=20, gold=25)
                    claimed.add("campaign_castleSupply_town")
            elif coords == positions["ally"]:
                state.update(hp=20, gold=state["gold"] + 25)
                claimed.add("campaign_castleSupply_ally")
            elif coords in {positions["injures" + str(index)] for index in range(6)}:
                state["hp"] = 12

        def rest(name):
            self.assertEqual("town", name)
            self.assertEqual(positions["town"], state["coords"])
            self.assertFalse(driver.recoveryEnabled)
            if state["hp"] == 20 or state["gold"] < 10:
                return False
            self.assertGreaterEqual(state["gold"], 10)
            state.update(hp=20, gold=state["gold"] - 10)
            return True

        def check(branch, condition, **evidence):
            self.assertTrue(condition, branch)
            checks.append(branch)

        def fight(name):
            self.assertFalse(driver.recoveryEnabled)
            self.assertEqual(1, sum(abs(a - b) for a, b in zip(state["coords"], positions[name])))
            self.assertNotIn(name, defeated)
            defeated.add(name)
            fights.append(name)
            if name != "harmless":
                state["hp"] = 12

        def navigate_coords(coords):
            state["coords"] = coords
            visits.append(coords)

        driver.fight, driver.navigateCoords = fight, navigate_coords
        driver.restAtTown, driver.check = rest, check
        with patch("tests.gameplay_routes_campaigns.castleNavigate", side_effect=navigate):
            castleTownRest(
                driver,
                objects,
                set(positions.values()),
                TransitRoutes(),
                (10, 0, 0),
                {"defenderIds": ["harmless", *("injures" + str(index) for index in range(6))]},
            )
        self.assertEqual(["castle.town.rest", "castle.town.fullHealth"] * 5 + ["castle.town.insufficientGold"], checks)
        self.assertEqual(0, state["gold"])
        self.assertEqual(12, state["hp"])
        self.assertTrue(driver.recoveryEnabled)
        self.assertEqual([positions["town"], positions["ally"]], visits[:2])
        self.assertEqual(["harmless", *("injures" + str(index) for index in range(6))], fights)
        self.assertEqual(positions["town"], visits[-1])
        self.assertNotIn(positions["optional"], visits)
        castle = next(case for case in CASES if case.id == "castle-all-authored-content")
        for name, blocker in AUTHORED_UNREACHABLE.items():
            self.assertIn("castle." + blocker["map"] + ".defender." + name, castle.branches)

    def siegeRefusalFixture(self, *, mage_loot=False, disable_on_arrival=False, mutate_refusal=False):
        state = {"wand": 1, "position": (12, 12, 0), "gold": 0, "sealed": [], "checks": []}
        flags = {
            name: {"enabled": False, "destroyed": False, "pendingSeal": False, "canStep": True}
            for name in campaigns.GATES
        }
        state["gates"] = flags
        positions = {name: (index, 0, 0) for index, name in enumerate(campaigns.GATES, 1)}
        positions["siegeStart"] = (12, 12, 0)
        player = {"__handle__": "player"}
        point = lambda: SimpleNamespace(x=state["position"][0], y=state["position"][1], z=0)
        native_player = SimpleNamespace(
            getCoords=point,
            hasItem=lambda predicate: state["wand"] > 0,
            removeQuestItem=lambda predicate: state.update(wand=state["wand"] - 1),
            checkQuests=Mock(),
        )
        native_game = SimpleNamespace()
        native_map = SimpleNamespace(getPlayer=lambda: native_player, getGame=lambda: native_game)
        native_game.getMap = lambda: native_map
        script = "res/maps/siege/script.py"
        set_gate_open = authoredFunction(script, "setGateOpen")
        seal = authoredFunction(
            script,
            "sealBreach",
            class_id="SpawnPoint",
            CTag=SimpleNamespace(WAND="wand"),
            setGateOpen=set_gate_open,
        )
        actors = {}
        for name in campaigns.GATES:
            actors[name] = SimpleNamespace(
                getMap=lambda: native_map,
                getCoords=lambda name=name: SimpleNamespace(x=positions[name][0], y=0, z=0),
                getBoolProperty=lambda key, name=name: flags[name][key],
                setBoolProperty=flags[name].__setitem__,
                setStringProperty=flags[name].__setitem__,
                completePendingSeal=Mock(),
            )

        def call(handle, method, *args):
            if handle == player and method == "getItems":
                return [{"__handle__": "wand" + str(index)} for index in range(state["wand"])]
            name = handle["__handle__"]
            if method == "getBoolProperty":
                return flags[name][args[0]]
            if method == "sealBreach":
                result = seal(actors[name])
                if result:
                    state["sealed"].append(name)
                elif mutate_refusal:
                    state["gold"] += 1
                return result
            self.fail((name, method, args))

        def navigate(name):
            state["position"] = positions[name]
            if name == "siegeStart":
                for gate in flags.values():
                    gate["pendingSeal"] = False
            elif disable_on_arrival and state["wand"] == 0:
                flags[name]["enabled"] = False
            elif mage_loot and state["wand"] == 0:
                state["wand"] += 1

        def tick():
            for name, gate in flags.items():
                if not gate["destroyed"]:
                    set_gate_open(actors[name], True)

        def check(branch, condition, **evidence):
            self.assertTrue(condition, evidence)
            state["checks"].append((branch, evidence))

        driver = SimpleNamespace(
            test=self,
            player=player,
            map_name="siege",
            startMap=Mock(),
            object=lambda name, required=True: {"__handle__": name},
            coords=lambda handle=None: state["position"] if handle is None else positions[handle["__handle__"]],
            flag=lambda name: name == "siege_initialized",
            count=lambda name: state["wand"],
            questNames=lambda completed=False: [] if completed else ["defendSiegeQuest"],
            call=call,
            navigateTo=navigate,
            revisit=Mock(),
            tick=tick,
            pump=Mock(),
            waitTurns=lambda budget, predicate: self.assertTrue(predicate()),
            gold=lambda: state["gold"],
            check=check,
            saveAndReload=Mock(),
            snapshot=lambda: dict(state),
        )
        return driver, state

    def testMissingWandUsesAFreshActualSealAndTheAuthoredRefusal(self):
        driver, state = self.siegeRefusalFixture()
        campaigns.siegeMissingWand(driver)
        self.assertEqual(["spawnPoint4"], state["sealed"])
        self.assertFalse(state["gates"]["spawnPoint4"]["enabled"])
        self.assertEqual("images/misc/closed_door", state["gates"]["spawnPoint4"]["animation"])
        self.assertEqual("images/misc/open_door", state["gates"]["spawnPoint3"]["animation"])
        self.assertEqual(0, state["wand"])
        self.assertEqual(1, len(state["checks"]))
        branch, evidence = state["checks"][0]
        self.assertEqual("siege.wand.missing", branch)
        self.assertEqual("spawnPoint3", evidence["gate"])
        self.assertEqual([], evidence["prerequisite"]["items"])
        self.assertTrue(evidence["prerequisite"]["gate"]["enabled"])
        driver.saveAndReload.assert_called_once_with("siege-missing-wand")
        cases = [case for case in campaigns.CASES if "siege.wand.missing" in case.branches]
        self.assertEqual(["siege-missing-wand"], [case.id for case in cases])
        self.assertEqual(("Warrior", "Sorcerer", "Assasin", "Inquisitor", "Wayfarer"), cases[0].classes)
        self.assertNotIn("siege.wand.missing", campaigns.SIEGE_BRANCHES)

    def testMissingWandCannotCreditDisabledGateOrMutatingRefusal(self):
        for kwargs in ({"disable_on_arrival": True}, {"mutate_refusal": True}):
            with self.subTest(kwargs=kwargs):
                driver, state = self.siegeRefusalFixture(**kwargs)
                with self.assertRaises(AssertionError):
                    campaigns.siegeMissingWand(driver)
                self.assertEqual([], state["checks"])
                driver.saveAndReload.assert_not_called()

    def testMissingWandCannotCreditALootedWandOrRetryTheFreshRun(self):
        driver, state = self.siegeRefusalFixture(mage_loot=True)
        with self.assertRaisesRegex(AssertionError, "No enabled breach was reached without a wand"):
            campaigns.siegeMissingWand(driver)
        self.assertEqual(list(reversed(campaigns.GATES)), state["sealed"])
        self.assertEqual([], state["checks"])
        driver.startMap.assert_called_once_with("siege")
        driver.saveAndReload.assert_not_called()

    def testRitualCountdownUsesTurnBeforeNativeIncrement(self):
        path = Path(__file__).resolve().parents[1] / "res/maps/ritual/script.py"
        tree = ast.parse(path.read_text(encoding="utf-8"))
        loader = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "load")
        trigger = next(
            node for node in loader.body if isinstance(node, ast.ClassDef) and node.name == "RitualTurnTrigger"
        )
        trigger.decorator_list = []
        namespace = {"CTrigger": object, "spawn_wave": Mock()}

        def spawnWaveFlow(game_map):
            namespace["spawn_wave"](game_map)
            yield from ()

        installHookFlows(namespace)
        namespace["spawnWaveFlow"] = spawnWaveFlow
        exec(compile(ast.Module(body=[trigger], type_ignores=[]), str(path), "exec"), namespace)
        properties = {"ritual_countdown": 14, "ritual_last_tick_turn": 0, "ritual_last_wave_turn": 0}
        current = {"turn": 0}
        game_map = SimpleNamespace(
            getBoolProperty=lambda name: name == "ritual_active",
            getStringProperty=lambda name: "",
            getNumericProperty=lambda name: properties[name],
            setNumericProperty=lambda name, value: properties.update({name: value}),
            getTurn=lambda: current["turn"],
        )
        actor = SimpleNamespace(getMap=lambda: game_map)
        for turn in range(7):
            current["turn"] = turn
            before, last_tick = properties["ritual_countdown"], properties["ritual_last_tick_turn"]
            namespace["runUiFlow"](None, namespace["RitualTurnTrigger"]().triggerFlow(actor, None))
            self.assertEqual(ritualCountdownAfterTurn(turn, before, last_tick), properties["ritual_countdown"])
        self.assertEqual(14, ritualCountdownAfterTurn(4, 14, 0))
        self.assertEqual(13, ritualCountdownAfterTurn(5, 14, 0))
        self.assertEqual(5, properties["ritual_last_tick_turn"])

    def siegeMageNativeRecords(self, *, defender=False):
        player = {"id": "Warrior", "name": "player", "typeId": "Warrior", "type": "CPlayer", "isPlayer": True}
        mage = {
            "id": "siegePritzMage",
            "name": "native-mage-1",
            "typeId": "siegePritzMage",
            "type": "CCreature",
            "isPlayer": False,
        }
        wand = {"id": "magicWand", "name": "native-wand-1", "typeId": "magicWand", "type": "CItem"}
        common = {"schema": "playtest_trace.v1", "map": "siege", "turn": 20}
        return player, [
            dict(
                common,
                seq=11,
                event="reward_granted",
                defeated=mage,
                recipient=player,
                rewardSource="combat",
                items=[wand],
            ),
            dict(common, seq=12, event="inventory_added", owner=player, item=wand),
            dict(
                common,
                seq=13,
                event="combat_finished",
                attacker=mage if defender else player,
                opponents=[player] if defender else [mage],
                survivor=player,
                outcome=2 if defender else 1,
            ),
        ]

    def siegeMageWitness(self, player, after_seq=10):
        witness_type = getattr(campaigns, "SiegeMageLootWitness", None)
        self.assertTrue(callable(witness_type), "Missing exact native siege mage loot witness")
        return witness_type(player, after_seq)

    def testSiegeMageLootRequiresOrderedSameItemRewardTransferAndEitherResolvedPlayerVictory(self):
        for defender in (False, True):
            with self.subTest(defender=defender):
                player, records = self.siegeMageNativeRecords(defender=defender)
                witness = self.siegeMageWitness(player)
                witness.observe(records[:1])
                self.assertIsNone(witness.proof)
                witness.observe(records[1:2])
                self.assertIsNone(witness.proof)
                witness.observe(records[2:])
                self.assertEqual(records[0], witness.proof["reward"])
                self.assertEqual(records[1], witness.proof["inventoryAdded"])
                self.assertEqual(records[2], witness.proof["combat"])

    def testSiegeMageLootCannotCreditFakePartialWrongActorItemMapDirectionOrTurnReceipts(self):
        from copy import deepcopy

        changes = {
            "no reward": lambda rows: rows[0].update(event="inventory_added"),
            "not combat loot": lambda rows: rows[0].update(rewardSource="quest"),
            "grunt": lambda rows: rows[0]["defeated"].update(id="siegePritz", typeId="siegePritz"),
            "generic mage": lambda rows: rows[0]["defeated"].update(id="PritzMage", typeId="PritzMage"),
            "fake recipient": lambda rows: rows[0].update(recipient=dict(rows[0]["recipient"], name="other")),
            "fake owner": lambda rows: rows[1].update(owner=dict(rows[1]["owner"], name="other")),
            "another wand": lambda rows: rows[1].update(item=dict(rows[1]["item"], name="other-wand")),
            "not a wand": lambda rows: rows[0].update(items=[]),
            "unresolved": lambda rows: rows[2].update(outcome=4),
            "boolean outcome": lambda rows: rows[2].update(outcome=True),
            "player defeat": lambda rows: rows[2].update(outcome=2, survivor=rows[0]["defeated"]),
            "wrong direction": lambda rows: rows[2].update(outcome=2),
            "different opponent": lambda rows: rows[2].update(opponents=[]),
            "different survivor": lambda rows: rows[2].update(survivor=dict(rows[2]["survivor"], name="other")),
            "reward other map": lambda rows: rows[0].update(map="ritual"),
            "transfer other map": lambda rows: rows[1].update(map="ritual"),
            "combat other map": lambda rows: rows[2].update(map="ritual"),
            "different turn": lambda rows: rows[2].update(turn=21),
            "boolean reward turn": lambda rows: rows[0].update(turn=True),
            "boolean transfer turn": lambda rows: rows[1].update(turn=True),
        }
        player, original = self.siegeMageNativeRecords()
        for label, change in changes.items():
            with self.subTest(label=label):
                rows = deepcopy(original)
                change(rows)
                witness = self.siegeMageWitness(player)
                witness.observe(rows)
                self.assertIsNone(witness.proof)
        for stop in (0, 1, 2):
            witness = self.siegeMageWitness(player)
            witness.observe(original[:stop])
            self.assertIsNone(witness.proof)

    def testSiegeMageLootRejectsStaleDuplicateGappedOrNonNativeEvidenceAndNeverCreditsTwice(self):
        from copy import deepcopy

        player, records = self.siegeMageNativeRecords()
        for after_seq, rows in (
            (13, records),
            (9, records),
            (10, [dict(records[0], seq=True)]),
            (10, [dict(records[0], schema="python_note")]),
        ):
            with self.subTest(after_seq=after_seq, rows=rows):
                witness = self.siegeMageWitness(player, after_seq)
                with self.assertRaises(AssertionError):
                    witness.observe(rows)
                self.assertIsNone(witness.proof)
        witness = self.siegeMageWitness(player)
        witness.observe(records)
        proof = witness.proof
        duplicate = deepcopy(records)
        for row in duplicate:
            row["seq"] += 3
        witness.observe(duplicate)
        self.assertIs(proof, witness.proof)
        with self.assertRaisesRegex(AssertionError, "duplicate"):
            witness.observe(duplicate)
        self.assertIs(proof, witness.proof)

    def siegeMageRouteFixture(self, *, native_proof=True, epoch_change=False):
        state = {
            "wands": 1,
            "gold": 0,
            "sealed": [],
            "position": (12, 12, 0),
            "seq": 10,
            "pending": [],
            "checks": [],
            "epoch": 7,
        }
        flags = {
            name: {"enabled": True, "destroyed": False, "pendingSeal": False, "canStep": True}
            for name in campaigns.GATES
        }
        positions = {name: (index, 0, 0) for index, name in enumerate(campaigns.GATES, 1)}
        positions["siegeStart"] = (12, 12, 0)
        player_ref, _ = self.siegeMageNativeRecords()
        d = SimpleNamespace(
            test=self,
            map_name="siege",
            game={"__handle__": "game"},
            game_map={"__handle__": "map"},
            player={"__handle__": "player"},
            trace_path=Path("model-native-trace"),
            _combat_trace_seq=10,
        )

        def flush():
            if state["pending"]:
                records, state["pending"] = state["pending"], []
                witness = getattr(d, "_siege_mage_loot_witness", None)
                if witness is not None:
                    witness.observe(records)
                d._combat_trace_seq = records[-1]["seq"]

        def navigate(name):
            state["position"] = positions[name]
            if name in flags and not state["wands"]:
                state["wands"] += 1
                _player, records = self.siegeMageNativeRecords(defender=len(state["sealed"]) % 2 == 1)
                for row in records:
                    row["seq"] += state["seq"] - 10
                if not native_proof:
                    records[0]["rewardSource"] = "quest"
                state["seq"] = records[-1]["seq"]
                state["pending"].extend(records)
            if epoch_change and name in flags:
                state["epoch"] = 8

        def call(handle, method, *args):
            if method == "getMapBindingEpoch":
                return state["epoch"]
            if method == "isPlayer":
                return True
            if handle == d.player and method == "getStringProperty":
                return "cooperative"
            if method == "checkQuests":
                return None
            name = handle["__handle__"]
            if method == "getBoolProperty":
                return flags[name][args[0]]
            if method == "sealBreach":
                if flags[name]["destroyed"]:
                    return False
                self.assertGreater(state["wands"], 0)
                state["wands"] -= 1
                flags[name].update(destroyed=True, enabled=False, pendingSeal=True, canStep=False)
                state["sealed"].append(name)
                if len(state["sealed"]) == 4:
                    state["gold"] += 500
                return True
            self.fail((handle, method, args))

        def wait(_budget, predicate):
            for gate in flags.values():
                gate["pendingSeal"] = False
            self.assertTrue(predicate())

        def check(branch, condition, **evidence):
            self.assertTrue(condition, (branch, evidence))
            state["checks"].append((branch, evidence))

        d._nativeObjectIdentity = lambda _handle: {k: v for k, v in player_ref.items() if k != "isPlayer"}
        d.assertSurvival = flush
        d.assertNativeCombatOutcomes = flush
        d.object = lambda name, required=True: {"__handle__": name}
        d.coords = lambda handle=None: state["position"] if handle is None else positions[handle["__handle__"]]
        d.count = lambda _name: state["wands"]
        d.flag = lambda name: name == "siege_initialized" or len(state["sealed"]) == 4
        d.questNames = lambda completed=False: ["defendSiegeQuest"] if completed == (len(state["sealed"]) == 4) else []
        d.call, d.navigateTo, d.revisit, d.pump, d.tick = call, navigate, navigate, flush, flush
        d.waitTurns, d.check, d.gold, d.saveAndReload = wait, check, lambda: state["gold"], Mock()
        return d, state

    def testFinishSiegeCreditsMageKilledBetweenRosterSnapshotsOnlyWithExactNativeLootProof(self):
        d, state = self.siegeMageRouteFixture()
        with patch.object(campaigns, "creatureTypes", return_value={"siegePritz"}), patch.object(
            campaigns, "verifyJournals"
        ):
            campaigns.finishSiege(d)
        evidence = dict(state["checks"])["siege.spawn.mageAndLoot"]
        self.assertEqual(["siegePritz"], evidence["observedTypes"])
        self.assertEqual(3, evidence["acquiredWands"])
        self.assertIsNotNone(evidence["mageLoot"])
        self.assertIsNone(d._siege_mage_loot_witness)
        d.saveAndReload.assert_called_once_with("siege-completed")

    def testFinishSiegeKeepsLiveMageAlternativeButCannotUseFakeLootOrChangedMapEpoch(self):
        for native_proof, epoch_change in ((False, False), (True, True)):
            d, _state = self.siegeMageRouteFixture(native_proof=native_proof, epoch_change=epoch_change)
            with patch.object(campaigns, "creatureTypes", return_value={"siegePritz"}), patch.object(
                campaigns, "verifyJournals"
            ), self.assertRaises(AssertionError):
                campaigns.finishSiege(d)
            self.assertIsNone(getattr(d, "_siege_mage_loot_witness", None))
            d.saveAndReload.assert_not_called()
        d, state = self.siegeMageRouteFixture(native_proof=False)
        with patch.object(campaigns, "creatureTypes", return_value={"siegePritz", "siegePritzMage"}), patch.object(
            campaigns, "verifyJournals"
        ):
            campaigns.finishSiege(d)
        self.assertEqual(3, dict(state["checks"])["siege.spawn.mageAndLoot"]["acquiredWands"])


if __name__ == "__main__":
    unittest.main()
