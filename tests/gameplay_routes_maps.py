# fall-of-nouraajd c++ dark fantasy game
# Copyright (C) 2026  Andrzej Lis
# SPDX-License-Identifier: GPL-3.0-or-later
"""Authored standalone routes, using only ordinary movement, combat and inventory actions."""

import json
from functools import partial
from pathlib import Path

from tests.gameplay_branch_types import RouteCase
from tests.gameplay_routes_waypoints import verifyWaypointPublication
from tests.gameplay_branch_journals import verifyJournals
from tests.gameplay_routes_services import collectedScrollRetreat, marketAttempt, ownedIdentities, readSignpost
from tests.gameplay_routes_potions import consumePotionsAtDeficits, preparePotionStock, requirePotionConsumptions

ROOT = Path(__file__).resolve().parents[1]


def mapObjects(map_name):
    document = json.loads((ROOT / "res/maps" / map_name / "map.json").read_text(encoding="utf-8"))
    return {
        item["name"]: (int(item["x"] // 32), int(item["y"] // 32), int(layer["properties"]["level"]))
        for layer in document["layers"]
        if layer["type"] == "objectgroup"
        for item in layer["objects"]
        if item.get("name")
    }


def startMap(d, map_name, start_name):
    d.startMap(map_name)
    start = d.object(start_name, required=False)
    if start:
        if d.coords() == d.coords(start):
            d.revisit(start_name)
        else:
            d.navigateTo(start_name)


def hostiles(d):
    result = []
    for actor in d.call(d.game_map, "getObjects"):
        properties = d.properties(actor)
        if "baseStats" not in properties:
            continue
        if not d.call(actor, "isPlayer") and not d.call(actor, "isNpc"):
            result.append(d.call(actor, "getName"))
    return sorted(result)


def clearHostiles(d, limit=256):
    for _ in range(limit):
        names = hostiles(d)
        if not names:
            return
        d.fight(names[0])
    d.test.fail({"reason": "Authored encounter did not finish", "map": d.map_name, "remaining": hostiles(d)})


def visitCaves(d, names, prefix, *, after_first=None):
    for index, name in enumerate(names):
        cave = d.object(name, required=False)
        if cave:
            initial = d.call(cave, "getNumericProperty", "monsters")
            if initial > 0:
                d.waitTurns(512, lambda: d.call(cave, "getNumericProperty", "monsters") < initial)
                d.test.assertLess(d.call(cave, "getNumericProperty", "monsters"), initial)
            d.navigateTo(name)
        clearHostiles(d)
        d.check(prefix + ".cave." + name, d.object(name, required=False) is None, cave=name)
        if index == 0 and after_first is not None:
            after_first()


def tradeSupplies(d, market_name, branch, earned_items=()):
    return marketAttempt(d, market_name, branch, purchased=True, earned_items=earned_items)


def vhulmarn(d, informed):
    startMap(d, "vhulmarn", "vhulmarnStart")
    initial_items = ownedIdentities(d)
    d.check("vhulmarn.arrival", "drownedTitheQuest" in d.questNames())
    verifyJournals(d)
    if informed:
        readSignpost(d, "vhulmarnSign")
        collectedScrollRetreat(d, "vhulmarn.scroll.retreat")
        marketAttempt(d, "tarnBarter", "vhulmarn.market.insufficientGold", purchased=False)
        d.navigateTo("oldTollman")
        d.test.assertFalse(d.condition("tollmanDialog", "has_heard_tithe"))
        d.choose("tollmanDialog", "hear_the_tithe")
        d.check("vhulmarn.tollman.learned", d.flag("tithe_heard") and d.condition("tollmanDialog", "has_heard_tithe"))
        d.navigateTo("markedWidow")
        before = (d.gold(), d.count("tiaraOfTheDrownedTithe"))
        d.select("widowDialog", "ENTRY", 0)
        d.check("vhulmarn.widow.warning", before == (d.gold(), d.count("tiaraOfTheDrownedTithe")))
        visitCaves(
            d,
            ("caveTarnMouth", "caveSunkenWharf", "caveHybridWarren"),
            "vhulmarn",
            after_first=lambda: preparePotionStock(d, "tarnBarter", ownedIdentities(d) - initial_items),
        )
        tradeSupplies(d, "tarnBarter", "vhulmarn.market.purchased", ownedIdentities(d) - initial_items)
    d.navigateTo("tideBell")
    d.check("vhulmarn.bell.tolled", d.flag("bell_tolled"))
    clearHostiles(d)
    d.revisit("tideBell")
    d.check("vhulmarn.bell.repeat", d.flag("bell_tolled"))
    if not informed:
        d.check("vhulmarn.tollman.bypassed", not d.flag("tithe_heard"))
    count_before = d.count("tiaraOfTheDrownedTithe")
    d.navigateTo("altarThreshold")
    d.check(
        "vhulmarn.altar.pickup",
        d.flag("tithe_taken") and d.flag("boss_woken") and d.count("tiaraOfTheDrownedTithe") == count_before + 1,
    )
    d.test.assertNotIn("drownedTitheQuest", d.questNames(completed=True))
    d.saveAndReload("vhulmarn-altar")
    d.fight("theNamelessBoss")
    d.check("vhulmarn.boss.defeated", d.flag("boss_defeated"))
    d.check("vhulmarn.quest.complete", "drownedTitheQuest" in d.questNames(completed=True))
    verifyJournals(d)
    d.revisit("altarThreshold")
    d.check(
        "vhulmarn.altar.repeat",
        d.count("tiaraOfTheDrownedTithe") == count_before + 1 and d.object("theNamelessBoss", required=False) is None,
    )
    requirePotionConsumptions(d)


def kadath(d, informed):
    startMap(d, "kadath", "kadathStart")
    initial_items = ownedIdentities(d)
    d.check("kadath.arrival", "kadathAscentQuest" in d.questNames())
    verifyJournals(d)
    if informed:
        readSignpost(d, "kadathSign")
        collectedScrollRetreat(d, "kadath.scroll.retreat")
        marketAttempt(d, "campBarter", "kadath.market.insufficientGold", purchased=False)
        d.navigateTo("dreamerGuide")
        d.test.assertFalse(d.condition("dreamerDialog", "has_heard_ascent"))
        d.choose("dreamerDialog", "hear_the_ascent")
        d.check("kadath.guide.learned", d.flag("ascent_heard") and d.condition("dreamerDialog", "has_heard_ascent"))
        d.navigateTo("lengPriest")
        before = (d.gold(), d.count("onyxSignetOfNyarlathotep"))
        d.select("lengPriestDialog", "ENTRY", 0)
        d.check("kadath.priest.refuse", before == (d.gold(), d.count("onyxSignetOfNyarlathotep")))
        visitCaves(
            d,
            ("roostNightGaunt", "warrenLeng", "vaultElder", "roostNorth", "nestLengSpider"),
            "kadath",
            after_first=lambda: preparePotionStock(d, "campBarter", ownedIdentities(d) - initial_items),
        )
        tradeSupplies(d, "campBarter", "kadath.market.purchased", ownedIdentities(d) - initial_items)
        d.navigateTo("dreamGate")
        d.check("kadath.gate.opened", d.flag("gate_opened"))
        clearHostiles(d)
        d.revisit("dreamGate")
        d.check("kadath.gate.repeat", d.flag("gate_opened"))
    else:
        # The second basalt-road lane is authored and bypasses the standing stones.
        for y in range(64, 55, -1):
            d.navigateCoords((101, y, 0))
        d.check("kadath.guide.bypassed", not d.flag("ascent_heard"))
        d.check("kadath.gate.bypassed", not d.flag("gate_opened"))
    count_before = d.count("onyxSignetOfNyarlathotep")
    d.navigateTo("onyxThrone")
    d.check(
        "kadath.throne.pickup",
        d.flag("throne_taken") and d.flag("boss_woken") and d.count("onyxSignetOfNyarlathotep") == count_before + 1,
    )
    d.test.assertNotIn("kadathAscentQuest", d.questNames(completed=True))
    d.saveAndReload("kadath-throne")
    d.fight("theCrawlingChaosBoss")
    d.check("kadath.boss.defeated", d.flag("boss_defeated"))
    d.check("kadath.quest.complete", "kadathAscentQuest" in d.questNames(completed=True))
    verifyJournals(d)
    d.revisit("onyxThrone")
    d.check(
        "kadath.throne.repeat",
        d.count("onyxSignetOfNyarlathotep") == count_before + 1
        and d.object("theCrawlingChaosBoss", required=False) is None,
    )
    requirePotionConsumptions(d)


def sunderedmarch(d, banner_first):
    startMap(d, "sunderedmarch", "marchStart")
    verifyWaypointPublication(d)
    initial_items = ownedIdentities(d)
    readSignpost(d, "marchSign")
    collectedScrollRetreat(d, "sunderedmarch.scroll.retreat")
    marketAttempt(d, "valeBarter", "sunderedmarch.market.insufficientGold", purchased=False)
    d.check("sunderedmarch.arrival", "sunderedMarchQuest" in d.questNames())
    verifyJournals(d)
    d.navigateTo("gateThreshold")
    d.check("sunderedmarch.gate.locked", not d.flag("gate_open") and d.object("borderGate", required=False) is not None)
    d.navigateTo("keymasterCache")
    d.check("sunderedmarch.key.pickup", d.count("ironKey") == 1)
    d.revisit("keymasterCache")
    d.check("sunderedmarch.key.repeat", d.count("ironKey") == 1)
    d.navigateTo("gateThreshold")
    d.check("sunderedmarch.gate.open", d.flag("gate_open") and d.object("borderGate", required=False) is None)
    d.revisit("gateThreshold")
    d.check("sunderedmarch.gate.repeat", d.flag("gate_open") and d.count("ironKey") == 1)
    d.navigateTo("digSite")
    d.check("sunderedmarch.dig.locked0", not d.flag("crown_taken") and d.number("sigils_found") == 0)
    if banner_first:
        d.navigateTo("bannerCache")
    d.navigateTo("seerHut")
    d.test.assertTrue(d.condition("seerDialog", "not_yet_started"))
    d.choose("seerDialog", "start_seer_hunt")
    d.check(
        "sunderedmarch.seer.bannerFirst" if banner_first else "sunderedmarch.seer.questFirst", d.flag("seer_started")
    )
    d.select("seerDialog", "ACCEPTED", 0)
    if not banner_first:
        d.select("seerDialog", "ENTRY", 2)
        d.check("sunderedmarch.seer.reminder", d.condition("seerDialog", "questInProgress"))
        d.select("seerDialog", "REMINDER", 0)
        d.navigateTo("bannerCache")
    d.check("sunderedmarch.banner.pickup", d.count("warBanner") == 1)
    d.revisit("bannerCache")
    d.check("sunderedmarch.banner.repeat", d.count("warBanner") == 1)
    d.navigateTo("seerHut")
    gold_before, potions_before = d.gold(), d.count("GreaterLifePotion")
    d.choose("seerDialog", "finish_seer_hunt", "can_return_banner")
    d.check(
        "sunderedmarch.seer.reward",
        d.flag("seer_done") and d.gold() == gold_before + 300 and d.count("GreaterLifePotion") == potions_before + 1,
    )
    d.check("sunderedmarch.seer.bannerRetained", d.count("warBanner") == 1)
    d.test.assertFalse(d.condition("seerDialog", "can_return_banner"))
    d.call(d.player, "checkQuests")
    d.check("sunderedmarch.seer.complete", "seerHuntQuest" in d.questNames(completed=True))
    verifyJournals(d)
    d.navigateTo("learningStone", adjacent=True)
    gold_before = d.gold()
    d.navigateTo("learningStone")
    d.check("sunderedmarch.learningStone.first", d.flag("shrine_used") and d.gold() == gold_before + 100)
    gold_before = d.gold()
    d.revisit("learningStone")
    d.check("sunderedmarch.learningStone.repeat", d.flag("shrine_used") and d.gold() == gold_before)
    for index, name in enumerate(("obeliskVale", "obeliskBarrow", "obeliskPyre"), 1):
        d.navigateTo(name)
        d.check("sunderedmarch.obelisk." + name, d.number("sigils_found") == index)
        d.revisit(name)
        d.test.assertEqual(index, d.number("sigils_found"))
        if index < 3:
            d.navigateTo("digSite")
            d.check("sunderedmarch.dig.locked" + str(index), not d.flag("crown_taken"))
    d.navigateTo("artifactCache")
    d.check("sunderedmarch.artifact.pickup", d.count("reaverBlade") == 1)
    d.revisit("artifactCache")
    d.check("sunderedmarch.artifact.repeat", d.count("reaverBlade") == 1)
    for name, target in (("monolithVale", "monolithPyre"), ("monolithPyre", "monolithVale")):
        d.navigateTo(name)
        d.check("sunderedmarch.portal." + name, d.coords() == d.coords(d.object(target)))
    preparePotionStock(d, "valeBarter", ownedIdentities(d) - initial_items)
    visitCaves(d, ("valeGuard", "gateGuard", "barrowGuard", "fenGuard", "pyreGuard"), "sunderedmarch")
    for name in ("valeChest", "fenChest", "pyreChest", "barrowChest"):
        d.navigateTo(name)
        chest = d.object(name)
        d.test.assertTrue(d.call(chest, "getBoolProperty", "looted"))
        gold_before = d.gold()
        d.revisit(name)
        d.check("sunderedmarch.chest." + name, d.gold() == gold_before)
    tradeSupplies(d, "valeBarter", "sunderedmarch.market.purchased", ownedIdentities(d) - initial_items)
    d.navigateTo("digSite")
    d.check("sunderedmarch.dig.crown", d.flag("crown_taken") and d.flag("boss_woken") and d.count("barrowCrown") == 1)
    d.test.assertNotIn("sunderedMarchQuest", d.questNames(completed=True))
    d.saveAndReload("sunderedmarch-crown")
    d.fight("theBarrowWarlordBoss")
    d.check("sunderedmarch.boss.defeated", d.flag("boss_defeated"))
    d.check("sunderedmarch.quest.complete", "sunderedMarchQuest" in d.questNames(completed=True))
    verifyJournals(d)
    d.revisit("digSite")
    d.check(
        "sunderedmarch.dig.repeat",
        d.count("barrowCrown") == 1 and d.object("theBarrowWarlordBoss", required=False) is None,
    )
    requirePotionConsumptions(d)


def multilevelAllFloors(d):
    """Visit the fifteen authored goals through real stairs, preserving the summit checkpoint."""
    startMap(d, "multilevel", "multilevelStart")
    d.test.assertTrue(d.flag("visited_multilevel_start"))
    d.test.assertEqual(0, d.number("levelTransitionCount"))

    def walk(name, destination_level, *, stairs=False):
        target = d.object(name)
        origin = d.coords(target)
        destination = (
            tuple(d.call(target, "getNumericProperty", "target" + axis) for axis in "XYZ") if stairs else origin
        )
        d.test.assertEqual(destination_level, destination[2])
        if stairs:
            d.test.assertTrue(d.call(target, "getBoolProperty", "waypoint"))
            d.test.assertTrue(d._hasNavigationEdge(origin, destination), (name, "Unpublished authored stair"))
        started = d.turns

        def requireBudget():
            d.test.assertLessEqual(d.turns - started, 32, (name, "Authored Multilevel approach exceeded 32 turns"))

        d.navigateTo(name, after_tick=requireBudget)
        requireBudget()
        d.test.assertEqual(destination, d.coords(), (name, "Actual authored landing or goal"))

    def goal(level):
        return ("multilevelLowerGoal", "multilevelUpperGoal")[level] if level < 2 else f"multilevelGoalLevel{level}"

    def up(level):
        return "stairsUp" if level == 0 else f"stairsUpLevel{level}"

    def down(level):
        return "stairsDown" if level == 1 else f"stairsDownLevel{level}"

    for level in range(1, 15):
        walk(up(level - 1), level, stairs=True)
        d.check(f"multilevel.all.stairs.up.{level}", d.number("levelTransitionCount") == level, level=level)
        walk(goal(level), level)
        d.check(f"multilevel.all.goal.{level}", d.flag(f"visited_level_{level}_goal"), level=level)
        d.test.assertFalse(d.flag("visited_lower_goal"), "Deep goals must not credit the floor-zero goal")
    d.test.assertTrue(d.flag("visited_upper_goal"))
    summit, turn = d.coords(), d.call(d.game_map, "getTurn")
    signature = tuple(d.call(d.player, method) for method in ("getName", "getTypeId"))
    d.saveAndReload("multilevel-all-floors-summit")
    d.test.assertEqual(signature, tuple(d.call(d.player, method) for method in ("getName", "getTypeId")))
    d.check(
        "multilevel.all.summit.reloaded",
        d.coords() == summit
        and summit[2] == 14
        and d.call(d.game_map, "getTurn") == turn
        and d.number("levelTransitionCount") == 14
        and all(d.flag(f"visited_level_{level}_goal") for level in range(1, 15))
        and not d.flag("visited_lower_goal"),
        summit=summit,
    )
    for level in range(14, 0, -1):
        walk(goal(level), level)
        walk(down(level), level - 1, stairs=True)
        d.check(
            f"multilevel.all.stairs.down.{level}",
            d.number("levelTransitionCount") == 29 - level,
            level=level,
        )
    walk(goal(0), 0)
    d.check("multilevel.all.goal.0", d.flag("visited_level_0_goal"), level=0)
    d.check(
        "multilevel.all.return",
        d.coords()[2] == 0
        and d.number("levelTransitionCount") == 28
        and all(d.flag(f"visited_level_{level}_goal") for level in range(15))
        and d.flag("visited_upper_goal")
        and d.flag("visited_lower_goal")
        and d.flag("used_stairs_up")
        and d.flag("used_stairs_down"),
    )


MULTILEVEL_ALL_GOALS = tuple(f"multilevel.all.goal.{level}" for level in range(15))
MULTILEVEL_ALL_STAIRS = tuple(f"multilevel.all.stairs.up.{level}" for level in range(1, 15)) + tuple(
    f"multilevel.all.stairs.down.{level}" for level in range(14, 0, -1)
)
MULTILEVEL_ALL_BRANCHES = (
    MULTILEVEL_ALL_GOALS
    + MULTILEVEL_ALL_STAIRS
    + (
        "multilevel.all.summit.reloaded",
        "multilevel.all.return",
    )
)


def multilevel(d):
    startMap(d, "multilevel", "multilevelStart")
    d.check("multilevel.arrival", d.flag("visited_multilevel_start"))
    d.navigateTo("stairsUp")
    d.check("multilevel.stairs.up", d.coords()[2] == 1 and d.flag("used_stairs_up"))
    d.navigateTo("multilevelUpperGoal")
    d.check("multilevel.goal.upper", d.flag("visited_upper_goal"))
    d.navigateTo("stairsDown")
    d.check("multilevel.stairs.down", d.coords()[2] == 0 and d.flag("used_stairs_down"))
    d.navigateTo("multilevelLowerGoal")
    d.check("multilevel.goal.lower", d.flag("visited_lower_goal"))
    before = d.number("levelTransitionCount")
    d.saveAndReload("multilevel-both-goals")
    d.navigateTo("stairsUp")
    d.navigateTo("multilevelUpperGoal")
    d.navigateTo("stairsDown")
    d.check("multilevel.stairs.repeat", d.number("levelTransitionCount") == before + 2 and d.coords()[2] == 0)


def testMarket(d, purchased, earned_items=()):
    d.navigateTo("market1")
    market = d.call(d.object("market1"), "getObjectProperty", "market")
    stock = d.call(market, "getItems")
    d.test.assertTrue(stock)
    item = min(stock, key=lambda value: (d.call(market, "getSellCost", value), value["__handle__"]))
    price = d.call(market, "getSellCost", item)
    if purchased:
        while d.gold() < price:
            loot = [value for value in d.call(d.player, "getItems") if value["__handle__"] in earned_items]
            sale = [(d.call(market, "getBuyCost", value), value["__handle__"], value) for value in loot]
            sale = [value for value in sale if value[0] > 0]
            d.test.assertTrue(sale, "Actual collected Chaos Sword or earned encounter loot must fund the purchase")
            d.sellAt("market1", max(sale, key=lambda value: value[:2])[2])
        d.test.assertGreaterEqual(d.gold(), price)
    else:
        d.test.assertLess(d.gold(), price)
    gold_before = d.gold()
    stock_before = {value["__handle__"] for value in d.call(market, "getItems")}
    owned_before = ownedIdentities(d)
    accepted = d.call(market, "sellItem", d.player, item)
    stock_after = {value["__handle__"] for value in d.call(market, "getItems")}
    owned_after = ownedIdentities(d)
    d.check(
        "test.market.purchased" if purchased else "test.market.insufficientGold",
        accepted == purchased
        and d.gold() == gold_before - (price if purchased else 0)
        and stock_after == stock_before - ({item["__handle__"]} if purchased else set())
        and owned_after == owned_before | ({item["__handle__"]} if purchased else set()),
        item=item["__handle__"],
        price=price,
        goldBefore=gold_before,
        goldAfter=d.gold(),
    )


def fightTestEncounter(d):
    names = hostiles(d)
    healthy = d.call(d.player, "getHp") == d.call(d.player, "getHpMax")
    armor = None
    # Winning a lone duel can heal the player on level-up. Start it unarmored
    # at full health so a potion still requires a genuine combat injury.
    if healthy and len(names) == 1 and "test.potion.life.used" not in d.branches:
        armor = d.call(d.player, "getEquipped").get("3")
        if armor:
            d.call(d.player, "equipItem", "3", None)
            d.test.assertEqual(d.call(d.player, "getHpMax"), d.call(d.player, "getHp"))

    # Approach a northern scout from inland to fight it before the heavier patrol
    # reaches us via the map edge. A scout to the south needs the direct route.
    names.sort(key=lambda actor: d.call(d.object(actor), "getHpMax"))
    if len(names) > 1 and d.coords(d.object(names[0]))[1] < d.coords()[1]:
        d.navigateTo("initializationProbe")
    for name in names:
        if d.object(name, required=False):
            d.fight(name)
            consumePotionsAtDeficits(d, categories=("life",))
    d.test.assertFalse(hostiles(d), "The test-map encounter must be over before collecting the chest")
    requirePotionConsumptions(d, categories=("life",))
    if armor:
        d.call(d.player, "equipItem", "3", armor)
        d.test.assertEqual(armor["__handle__"], d.call(d.player, "getEquipped")["3"]["__handle__"])


def testMap(d):
    d.startMap("test")
    d.tick()
    verifyWaypointPublication(d)
    d.check("test.firstTurn.encounter", d.call(d.game_map, "getTurn") > 0 and bool(hostiles(d)))
    from tests.castle_walkthrough import TransitRoutes, shortestRoute
    from tests.narrative_walkthrough import authoredRegion

    positions, walkable = authoredRegion("test")
    transfers = {positions[name] for name in ("groundHole", "teleporter1", "teleporter2", "teleporter3")}
    surface = walkable - transfers
    market_road = surface - {positions["chest"]}
    for _, arrival in shortestRoute(market_road, TransitRoutes(), d.coords(), positions["market1"]):
        d.navigateCoords(arrival)
        d.test.assertFalse(d.call(d.object("chest"), "getBoolProperty", "looted"))
    testMarket(d, False)
    owned_before_loot = ownedIdentities(d)
    d.navigateTo("chaosSword")
    d.check("test.item.pickup", d.count("ChaosSword") >= 1)
    earned_items = ownedIdentities(d) - owned_before_loot
    # Retrace the market road to buy supplies before meeting the northern patrol.
    outbound = shortestRoute(market_road, TransitRoutes(), positions["market1"], d.coords())
    for _, arrival in reversed(outbound[:-1]):
        d.navigateCoords(arrival)
    testMarket(d, True, earned_items)
    fightTestEncounter(d)
    # A direct approach from the last fight can take the one-way drop before the chest.
    for _, arrival in shortestRoute(surface, TransitRoutes(), d.coords(), positions["chest"]):
        d.navigateCoords(arrival)
    d.check("test.chest.first", d.call(d.object("chest"), "getBoolProperty", "looted"))
    gold_before = d.gold()
    d.revisit("chest")
    d.check("test.chest.repeat", d.gold() == gold_before)
    target = mapObjects("test")["teleporter2"]
    d.navigateTo("teleporter1")
    d.check("test.teleporter.first", d.coords() == target)
    d.revisit("teleporter2")
    d.check("test.teleporter.disabled", d.coords() == target)
    d.navigateTo("teleporter3")
    d.check("test.teleporter.third", d.coords() == target)
    probe = d.object("initializationProbe")
    coordinates = d.coords(probe)
    d.check(
        "test.initialization.properties",
        d.call(probe, "getStringProperty", "observedMarker") == d.call(probe, "getStringProperty", "marker")
        and tuple(d.call(probe, "getNumericProperty", "observed" + axis) for axis in "XYZ") == coordinates,
    )
    d.navigateTo("changeMap")
    d.check("test.changeMap.inert", d.map_name == "test")
    d.navigateTo("groundHole")
    d.check("test.groundHole", d.coords() == (12, 7, -1))


VHULMARN_COMMON = (
    "vhulmarn.arrival",
    "vhulmarn.bell.tolled",
    "vhulmarn.bell.repeat",
    "vhulmarn.altar.pickup",
    "vhulmarn.boss.defeated",
    "vhulmarn.quest.complete",
    "vhulmarn.altar.repeat",
)
KADATH_COMMON = (
    "kadath.arrival",
    "kadath.throne.pickup",
    "kadath.boss.defeated",
    "kadath.quest.complete",
    "kadath.throne.repeat",
)
SUNDERED_COMMON = (
    "sunderedmarch.waypoint.published",
    "sunderedmarch.arrival",
    "sunderedmarch.gate.locked",
    "sunderedmarch.key.pickup",
    "sunderedmarch.key.repeat",
    "sunderedmarch.gate.open",
    "sunderedmarch.gate.repeat",
    "sunderedmarch.dig.locked0",
    "sunderedmarch.banner.pickup",
    "sunderedmarch.banner.repeat",
    "sunderedmarch.seer.reward",
    "sunderedmarch.seer.bannerRetained",
    "sunderedmarch.seer.complete",
    "sunderedmarch.learningStone.first",
    "sunderedmarch.learningStone.repeat",
    "sunderedmarch.obelisk.obeliskVale",
    "sunderedmarch.obelisk.obeliskBarrow",
    "sunderedmarch.obelisk.obeliskPyre",
    "sunderedmarch.dig.locked1",
    "sunderedmarch.dig.locked2",
    "sunderedmarch.artifact.pickup",
    "sunderedmarch.artifact.repeat",
    "sunderedmarch.portal.monolithVale",
    "sunderedmarch.portal.monolithPyre",
    "sunderedmarch.market.insufficientGold",
    "sunderedmarch.market.purchased",
    "sunderedmarch.signpost.read",
    "sunderedmarch.signpost.repeat",
    "sunderedmarch.scroll.retreat",
    "sunderedmarch.cave.valeGuard",
    "sunderedmarch.cave.gateGuard",
    "sunderedmarch.cave.barrowGuard",
    "sunderedmarch.cave.fenGuard",
    "sunderedmarch.cave.pyreGuard",
    "sunderedmarch.chest.valeChest",
    "sunderedmarch.chest.fenChest",
    "sunderedmarch.chest.pyreChest",
    "sunderedmarch.chest.barrowChest",
    "sunderedmarch.dig.crown",
    "sunderedmarch.boss.defeated",
    "sunderedmarch.quest.complete",
    "sunderedmarch.dig.repeat",
)


def sources(map_name):
    return tuple("res/maps/" + map_name + "/" + name for name in ("script.py", "config.json", "map.json")) + (
        "res/plugins/object.py",
    )


CASES = (
    RouteCase(
        id="vhulmarn-informed",
        group="standalone",
        maps=("vhulmarn",),
        run=partial(vhulmarn, informed=True),
        branches=VHULMARN_COMMON
        + (
            "vhulmarn.tollman.learned",
            "vhulmarn.widow.warning",
            "vhulmarn.market.insufficientGold",
            "vhulmarn.market.purchased",
            "vhulmarn.signpost.read",
            "vhulmarn.signpost.repeat",
            "vhulmarn.scroll.retreat",
            "vhulmarn.cave.timedSpawn",
            "vhulmarn.cave.exhausted",
            "vhulmarn.potion.life.used",
            "vhulmarn.potion.mana.used",
            "vhulmarn.cave.caveTarnMouth",
            "vhulmarn.cave.caveSunkenWharf",
            "vhulmarn.cave.caveHybridWarren",
        ),
        sources=sources("vhulmarn"),
    ),
    RouteCase(
        id="vhulmarn-uninformed",
        group="standalone",
        maps=("vhulmarn",),
        run=partial(vhulmarn, informed=False),
        branches=VHULMARN_COMMON + ("vhulmarn.tollman.bypassed",),
        sources=sources("vhulmarn"),
    ),
    RouteCase(
        id="kadath-informed",
        group="standalone",
        maps=("kadath",),
        run=partial(kadath, informed=True),
        branches=KADATH_COMMON
        + (
            "kadath.guide.learned",
            "kadath.priest.refuse",
            "kadath.market.insufficientGold",
            "kadath.market.purchased",
            "kadath.signpost.read",
            "kadath.signpost.repeat",
            "kadath.scroll.retreat",
            "kadath.cave.timedSpawn",
            "kadath.cave.exhausted",
            "kadath.potion.life.used",
            "kadath.potion.mana.used",
            "kadath.gate.opened",
            "kadath.gate.repeat",
            "kadath.cave.roostNightGaunt",
            "kadath.cave.warrenLeng",
            "kadath.cave.vaultElder",
            "kadath.cave.roostNorth",
            "kadath.cave.nestLengSpider",
        ),
        sources=sources("kadath"),
    ),
    RouteCase(
        id="kadath-gate-bypassed",
        group="standalone",
        maps=("kadath",),
        run=partial(kadath, informed=False),
        branches=KADATH_COMMON + ("kadath.guide.bypassed", "kadath.gate.bypassed"),
        sources=sources("kadath"),
    ),
    RouteCase(
        id="sunderedmarch-quest-first",
        group="standalone",
        maps=("sunderedmarch",),
        run=partial(sunderedmarch, banner_first=False),
        branches=SUNDERED_COMMON
        + (
            "sunderedmarch.seer.questFirst",
            "sunderedmarch.seer.reminder",
            "sunderedmarch.cave.timedSpawn",
            "sunderedmarch.cave.exhausted",
            "sunderedmarch.potion.life.used",
            "sunderedmarch.potion.mana.used",
        ),
        sources=sources("sunderedmarch"),
    ),
    RouteCase(
        id="sunderedmarch-banner-first",
        group="standalone",
        maps=("sunderedmarch",),
        run=partial(sunderedmarch, banner_first=True),
        branches=SUNDERED_COMMON + ("sunderedmarch.seer.bannerFirst",),
        sources=sources("sunderedmarch"),
    ),
    RouteCase(
        id="multilevel-all-floors",
        group="navigation",
        maps=("multilevel",),
        run=multilevelAllFloors,
        branches=MULTILEVEL_ALL_BRANCHES,
        sources=sources("multilevel"),
    ),
    RouteCase(
        id="multilevel-return",
        group="navigation",
        maps=("multilevel",),
        run=multilevel,
        branches=(
            "multilevel.arrival",
            "multilevel.stairs.up",
            "multilevel.goal.upper",
            "multilevel.stairs.down",
            "multilevel.goal.lower",
            "multilevel.stairs.repeat",
        ),
        sources=sources("multilevel"),
    ),
    RouteCase(
        id="test-authored-objects",
        group="navigation",
        maps=("test",),
        run=testMap,
        branches=(
            "test.waypoint.published",
            "test.firstTurn.encounter",
            "test.chest.first",
            "test.chest.repeat",
            "test.item.pickup",
            "test.market.insufficientGold",
            "test.market.purchased",
            "test.potion.life.used",
            "test.teleporter.first",
            "test.teleporter.disabled",
            "test.teleporter.third",
            "test.initialization.properties",
            "test.changeMap.inert",
            "test.groundHole",
        ),
        sources=sources("test") + ("res/plugins/object.py", "src/object/CMarket.cpp"),
    ),
)


DEFENSIVE_BRANCHES = {
    "vhulmarn.bell.bypassedFinale": "The bell is a cut vertex of the authored walkable causeway; no altar route avoids it.",
    "standalone.bossBeforePickup": "Each finale creates its unique boss only after granting the quest item.",
    "multilevel.blockedLanding": "The shipped stair destinations are walkable; requires a modified map fixture.",
}


SOURCE_BRANCHES = {
    "res/plugins/object.py:Market.onEnter": ("test.market.insufficientGold", "test.market.purchased"),
    "res/maps/vhulmarn/script.py:StartEvent.onEnter": ("vhulmarn.arrival",),
    "res/maps/vhulmarn/script.py:TideBell.onEnter": ("vhulmarn.bell.tolled", "vhulmarn.bell.repeat"),
    "res/maps/vhulmarn/script.py:AltarThreshold.onEnter": ("vhulmarn.altar.pickup", "vhulmarn.altar.repeat"),
    "res/maps/vhulmarn/script.py:DrownedTitheQuest.isCompleted": ("vhulmarn.quest.complete",),
    "res/maps/vhulmarn/script.py:DrownedTitheQuest.onComplete": ("vhulmarn.quest.complete",),
    "res/maps/vhulmarn/script.py:TollmanDialog.has_heard_tithe": (
        "vhulmarn.tollman.learned",
        "vhulmarn.tollman.bypassed",
    ),
    "res/maps/vhulmarn/script.py:TollmanDialog.hear_the_tithe": ("vhulmarn.tollman.learned",),
    "res/maps/vhulmarn/script.py:TollmanTrigger.trigger": ("vhulmarn.tollman.learned",),
    "res/maps/vhulmarn/script.py:WidowTrigger.trigger": ("vhulmarn.widow.warning",),
    "res/maps/vhulmarn/script.py:TarnMouthTrigger.trigger": ("vhulmarn.cave.caveTarnMouth",),
    "res/maps/vhulmarn/script.py:SunkenWharfTrigger.trigger": ("vhulmarn.cave.caveSunkenWharf",),
    "res/maps/vhulmarn/script.py:HybridWarrenTrigger.trigger": ("vhulmarn.cave.caveHybridWarren",),
    "res/maps/vhulmarn/script.py:NamelessTrigger.trigger": ("vhulmarn.boss.defeated",),
    "res/maps/kadath/script.py:StartEvent.onEnter": ("kadath.arrival",),
    "res/maps/kadath/script.py:DreamGate.onEnter": ("kadath.gate.opened", "kadath.gate.repeat"),
    "res/maps/kadath/script.py:OnyxThrone.onEnter": ("kadath.throne.pickup", "kadath.throne.repeat"),
    "res/maps/kadath/script.py:KadathAscentQuest.isCompleted": ("kadath.quest.complete",),
    "res/maps/kadath/script.py:KadathAscentQuest.onComplete": ("kadath.quest.complete",),
    "res/maps/kadath/script.py:DreamerDialog.has_heard_ascent": ("kadath.guide.learned", "kadath.guide.bypassed"),
    "res/maps/kadath/script.py:DreamerDialog.hear_the_ascent": ("kadath.guide.learned",),
    "res/maps/kadath/script.py:DreamerTrigger.trigger": ("kadath.guide.learned",),
    "res/maps/kadath/script.py:LengPriestTrigger.trigger": ("kadath.priest.refuse",),
    "res/maps/kadath/script.py:RoostNightGauntTrigger.trigger": ("kadath.cave.roostNightGaunt",),
    "res/maps/kadath/script.py:WarrenLengTrigger.trigger": ("kadath.cave.warrenLeng",),
    "res/maps/kadath/script.py:VaultElderTrigger.trigger": ("kadath.cave.vaultElder",),
    "res/maps/kadath/script.py:CrawlingChaosTrigger.trigger": ("kadath.boss.defeated",),
    "res/maps/sunderedmarch/script.py:StartEvent.onEnter": ("sunderedmarch.arrival",),
    "res/maps/sunderedmarch/script.py:LearningStone.onEnter": (
        "sunderedmarch.learningStone.first",
        "sunderedmarch.learningStone.repeat",
    ),
    "res/maps/sunderedmarch/script.py:Obelisk.onEnter": tuple(
        "sunderedmarch.obelisk." + name for name in ("obeliskVale", "obeliskBarrow", "obeliskPyre")
    ),
    "res/maps/sunderedmarch/script.py:KeymasterCache.onEnter": ("sunderedmarch.key.pickup", "sunderedmarch.key.repeat"),
    "res/maps/sunderedmarch/script.py:GateThreshold.onEnter": (
        "sunderedmarch.gate.locked",
        "sunderedmarch.gate.open",
        "sunderedmarch.gate.repeat",
    ),
    "res/maps/sunderedmarch/script.py:BannerCache.onEnter": (
        "sunderedmarch.banner.pickup",
        "sunderedmarch.banner.repeat",
    ),
    "res/maps/sunderedmarch/script.py:ArtifactCache.onEnter": (
        "sunderedmarch.artifact.pickup",
        "sunderedmarch.artifact.repeat",
    ),
    "res/maps/sunderedmarch/script.py:DigSite.onEnter": (
        "sunderedmarch.dig.locked0",
        "sunderedmarch.dig.locked1",
        "sunderedmarch.dig.locked2",
        "sunderedmarch.dig.crown",
        "sunderedmarch.dig.repeat",
    ),
    "res/maps/sunderedmarch/script.py:SunderedMarchQuest.isCompleted": ("sunderedmarch.quest.complete",),
    "res/maps/sunderedmarch/script.py:SunderedMarchQuest.onComplete": ("sunderedmarch.quest.complete",),
    "res/maps/sunderedmarch/script.py:SeerHuntQuest.isCompleted": ("sunderedmarch.seer.complete",),
    "res/maps/sunderedmarch/script.py:SeerDialog.can_return_banner": ("sunderedmarch.seer.reward",),
    "res/maps/sunderedmarch/script.py:SeerDialog.not_yet_started": (
        "sunderedmarch.seer.questFirst",
        "sunderedmarch.seer.bannerFirst",
    ),
    "res/maps/sunderedmarch/script.py:SeerDialog.questInProgress": ("sunderedmarch.seer.reminder",),
    "res/maps/sunderedmarch/script.py:SeerDialog.start_seer_hunt": (
        "sunderedmarch.seer.questFirst",
        "sunderedmarch.seer.bannerFirst",
    ),
    "res/maps/sunderedmarch/script.py:SeerDialog.finish_seer_hunt": ("sunderedmarch.seer.reward",),
    "res/maps/sunderedmarch/script.py:SeerTrigger.trigger": (
        "sunderedmarch.seer.questFirst",
        "sunderedmarch.seer.bannerFirst",
    ),
    "res/maps/sunderedmarch/script.py:ValeGuardTrigger.trigger": ("sunderedmarch.cave.valeGuard",),
    "res/maps/sunderedmarch/script.py:FenGuardTrigger.trigger": ("sunderedmarch.cave.fenGuard",),
    "res/maps/sunderedmarch/script.py:PyreGuardTrigger.trigger": ("sunderedmarch.cave.pyreGuard",),
    "res/maps/sunderedmarch/script.py:BarrowGuardTrigger.trigger": ("sunderedmarch.cave.barrowGuard",),
    "res/maps/sunderedmarch/script.py:BarrowWarlordTrigger.trigger": ("sunderedmarch.boss.defeated",),
    "res/maps/multilevel/script.py:LevelStairs.onCreate": ("multilevel.stairs.up", "multilevel.stairs.down"),
    "res/maps/multilevel/script.py:LevelStairs.onTurn": ("multilevel.stairs.repeat",),
    "res/maps/multilevel/script.py:LevelStairs.onEnter": (
        "multilevel.stairs.up",
        "multilevel.stairs.down",
        "multilevel.stairs.repeat",
    )
    + MULTILEVEL_ALL_STAIRS,
    "res/maps/multilevel/script.py:MultilevelStart.onCreate": ("multilevel.arrival",),
    "res/maps/multilevel/script.py:MultilevelStart.onEnter": ("multilevel.arrival",),
    "res/maps/multilevel/script.py:MultilevelGoal.onEnter": ("multilevel.goal.upper", "multilevel.goal.lower")
    + MULTILEVEL_ALL_GOALS,
    "res/maps/test/script.py:InitializationProbe.onCreate": ("test.initialization.properties",),
    "res/maps/test/script.py:TurnTrigger.trigger": ("test.firstTurn.encounter",),
}

DEFENSIVE_SOURCE_BRANCHES = {
    "res/maps/multilevel/script.py:LevelStairs.onDestroy": "The authored route traverses intact stairs; destruction is a teardown contract.",
}
