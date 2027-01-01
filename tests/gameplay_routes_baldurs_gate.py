# Copyright (C) 2026-2027 Andrzej Lis
# SPDX-License-Identifier: GPL-3.0-or-later
"""City route plans. Only actual MCP movement/choice/combat receipts constitute gameplay evidence."""

from collections import Counter, defaultdict, deque
from contextlib import contextmanager
from functools import lru_cache, partial
import json
from pathlib import Path
from time import monotonic

from scripts.build_baldurs_gate_city import decodeCityData
from tests.gameplay_branch_types import RouteCase

ROOT = Path(__file__).resolve().parents[1]
MAP = "baldursGate"
CITY_EXCURSIONS = json.loads((ROOT / "tests/fixtures/baldurs_gate_city_quests.json").read_text(encoding="utf-8"))[
    "excursions"
]
EXCURSION_QUESTS = frozenset(row["quest"] for row in CITY_EXCURSIONS)
ACTOR_CLASSES = frozenset({"CCreature", "BaldursGateActor"})
SOURCES = tuple(f"res/maps/{MAP}/{name}" for name in ("map.json", "config.json", "dialog.json", "script.py"))
SOURCES += ("tests/fixtures/baldurs_gate_city_source.json", "tests/fixtures/baldurs_gate_city_quests.json")
WARDS = ("AR0800", "AR0300", "AR0200", "AR0100", "AR0600", "AR0700", "AR1100", "AR1200", "AR1300")


@lru_cache(maxsize=1)
def documents():
    def read(path):
        return json.loads((ROOT / path).read_text(encoding="utf-8"))

    return {
        "config": read(f"res/maps/{MAP}/config.json"),
        "geometry": read("tests/fixtures/baldurs_gate_city_geometry.json"),
        "source": read("tests/fixtures/baldurs_gate_city_source.json"),
        "quests": read("tests/fixtures/baldurs_gate_city_quests.json")["quests"],
    }


def upperFirst(value):
    return value[:1].upper() + value[1:]


def sourceItemId(code):
    return "cityItem" + upperFirst(code.lower())


def sourceQuantity(row):
    if "quantity" in row:
        return max(1, row["quantity"])
    metadata = documents()["source"]["items"].get(row["item"], {})
    if metadata.get("stack_size", 1) > 1 or row["item"] == "MISC07":
        return max(1, (row.get("charges") or [1])[0])
    return 1


def read(d, owner, key, default):
    return decodeCityData(d.call(owner, "getStringProperty", key) or json.dumps(default))


def resources(d):
    items = Counter()
    for item in d.call(d.player, "getItems"):
        code = d.call(item, "getStringProperty", "plugin_citySourceItem")
        if code:
            items[code] += max(1, d.call(item, "getNumericProperty", "plugin_cityQuantity"))
    return d.gold(), d.call(d.player, "getNumericProperty", "exp"), items


def state(d, key):
    return d.string("plugin_cityQuest_" + key) or "notStarted"


def currentArea(d, actor=None):
    point = d.coords(actor) if actor is not None else d.coords()
    for area_id, region in documents()["geometry"]["atlas"].items():
        x, y, z, width, height = region["bounds"]
        if point[2] == z and x <= point[0] < x + width and y <= point[1] < y + height:
            return area_id
    d.test.fail(("Player left the authored city atlas", point))


def start(d):
    d.startMap(MAP)
    if not d.flag("plugin_cityInitialized"):
        d.navigateTo("cityStart")
    d.test.assertTrue(d.flag("plugin_cityInitialized"))
    d.test.assertEqual(1000, d.number("plugin_cityStartingGoldGrant"))
    d.test.assertEqual(10000, d.number("plugin_cityStartingExpGrant"))
    d.test.assertEqual(5, d.number("plugin_cityPhase"))


def pathBetween(start_area, destination, connections, allowed):
    edges = defaultdict(list)
    for link in connections:
        if allowed(link):
            edges[link["from"]].append(link)
    pending, visited = deque([(start_area, ())]), {start_area}
    while pending:
        here, route = pending.popleft()
        if here == destination:
            return route
        for link in sorted(edges[here], key=lambda entry: entry["object"]):
            if link["to"] not in visited:
                visited.add(link["to"])
                pending.append((link["to"], route + (link,)))
    raise AssertionError(f"No currently permitted source route from {start_area} to {destination}")


MAZE_SILENT_REGIONS = {
    "AR0146#region8": "GTMM",
    "AR0146#region9": "GTMM",
    "AR0146#region10": "GTMM",
    "AR0146#region16": "GTLB",
    "AR0146#region17": "GTLB",
    "AR0146#region18": "GTLB",
    "AR0146#region19": "GTFB",
}
MAZE_ENCOUNTERS = {
    "AR0146#actor1": "JELLYGR",
    "AR0146#actor2": "JELLYGR",
    "AR0146#actor3": "JELLOC",
    "AR0146#actor4": "JELLYMU",
    "AR0146#actor5": "JELLYMU",
    "AR0146#actor6": "JELLGR",
    "AR0146#actor7": "JELLGR",
    "AR0146#actor10": "DOOMGU",
    "AR0146#actor19": "SKELWA03",
    "AR0146#actor20": "SKELWA03",
}


def blocksCityTransit(definition):
    kind = definition.get("class")
    if kind == "BaldursGateContainer":
        properties = definition.get("properties", {})
        # The exit cuts off Black Lily's counter. Walk over the adjacent container
        # and dismiss its panel with Escape in the presented turn, without taking anything.
        return not (
            properties.get("sourceContainer") == "AR0153#container9"
            and properties.get("canStep") is True
            and properties.get("locked") is False
            and properties.get("trapped") is False
            and properties.get("sourceScript") == ""
        )
    if kind == "BaldursGateRegion":
        properties = definition.get("properties", {})
        # These silent regions record entry through the normal turn hook. Do not waive
        # a prompt or assume a future implementation of the source script is safe.
        return not (
            properties.get("sourceArea") == "AR0146"
            and properties.get("sourceScript")
            and properties["sourceScript"] == MAZE_SILENT_REGIONS.get(properties.get("sourceRegion"))
            and properties.get("canStep") is True
            and properties.get("regionEnabled") is True
            and properties.get("regionEffectApproved") is False
            and not properties.get("cueText")
        )
    if kind != "CCreature":
        return kind == "BaldursGateDoor"
    properties = definition["properties"]
    # Approaching an enemy uses ordinary movement and native combat, including any interrupted step.
    if properties.get("sourceArea") == "AR0146":
        return not (
            properties.get("sourceCreature")
            and properties["sourceCreature"] == MAZE_ENCOUNTERS.get(properties.get("sourceActor"))
            and properties.get("sourceDialogue") in ("", "NONE")
            and properties.get("npc") is False
            and properties.get("canStep") is True
        )
    # Every cardinal approach to the temple crosses a passable bat. The presented turn
    # dismisses its incidental panel with Escape while still walking through the cell.
    return not (
        properties.get("sourceArea") == "AR0123"
        and properties.get("sourceCreature") == "BAT_DOOR"
        and properties.get("sourceDialogue") == "NONE"
        and properties.get("npc") is True
        and properties.get("canStep") is True
    )


@lru_cache(maxsize=2)
def cityMovementCells(avoid_interactions=False):
    document = json.loads((ROOT / "res/maps/baldursGate/map.json").read_text(encoding="utf-8"))
    definitions = json.loads((ROOT / "res/config/tiles.json").read_text(encoding="utf-8"))
    definitions.update(documents()["config"])
    walkable_ids = {
        tileset["firstgid"] + int(index)
        for tileset in document["tilesets"]
        for index, row in tileset.get("tileproperties", {}).items()
        if definitions[row["type"]]["properties"].get("canStep", False)
    }
    walkable, portals, interactions = set(), set(), set()
    for layer in document["layers"]:
        level = int(layer["properties"]["level"])
        if layer["type"] == "tilelayer":
            walkable.update(
                (index % document["width"], index // document["width"], level)
                for index, gid in enumerate(layer["data"])
                if gid in walkable_ids
            )
        elif layer["type"] == "objectgroup":
            if avoid_interactions:
                interactions.update(
                    (int(row["x"] // document["tilewidth"]), int(row["y"] // document["tileheight"]), level)
                    for row in layer["objects"]
                    if blocksCityTransit(definitions[row["name"]])
                )
            portals.update(
                (int(row["x"] // document["tilewidth"]), int(row["y"] // document["tileheight"]), level)
                for row in layer["objects"]
                if definitions[row["name"]].get("class") == "BaldursGatePortal"
            )
    return frozenset(walkable - interactions), frozenset(portals)


def cityTransitCells(d, destination=None):
    if getattr(getattr(d, "case", None), "isolated_gui", False) is not True:
        return cityMovementCells()
    walkable, portals = cityMovementCells(avoid_interactions=True)
    endpoints = {tuple(d.coords())}
    if destination is not None:
        endpoints.add(tuple(destination))
    return walkable | (endpoints & cityMovementCells()[0]), portals


@lru_cache(maxsize=1)
def cityWallCrossings(rows):
    crossings = set()
    for x, y, z, other_x, other_y in decodeCityData(rows):
        first, second = (x, y, z), (other_x, other_y, z)
        crossings.update(((first, second), (second, first)))
    return frozenset(crossings)


def cityWalls():
    maze = documents().get("config", {}).get("cityMazeWalls")
    return cityWallCrossings(maze["properties"]["plugin_cityWallCells"]) if maze else ()


def cityApproachParents(origin, bounds, walkable, portals):
    """Reach street cells and portal endpoints without continuing through a compulsory entrance."""
    origin = tuple(origin)
    x, y, z, width, height = bounds
    crossings = cityWalls()

    def permitted(point):
        return point in walkable and point[2] == z and x <= point[0] < x + width and y <= point[1] < y + height

    previous = {}
    if permitted(origin):
        pending, previous = deque([origin]), {origin: None}
        while pending:
            point = pending.popleft()
            px, py, pz = point
            for candidate in ((px - 1, py, pz), (px + 1, py, pz), (px, py - 1, pz), (px, py + 1, pz)):
                if candidate not in previous and permitted(candidate) and (point, candidate) not in crossings:
                    previous[candidate] = point
                    if candidate not in portals:
                        pending.append(candidate)
    return previous


def cityApproachPath(origin, destination, bounds, walkable, portals):
    """Plan cardinal cells within one source area; entering any other portal would force a different trip."""
    destination = tuple(destination)
    previous = cityApproachParents(origin, bounds, walkable, portals)
    if destination in previous:
        result, point = [], destination
        while previous[point] is not None:
            result.append(point)
            point = previous[point]
        return tuple(reversed(result))
    raise AssertionError(("No portal-safe city approach", origin, destination, bounds))


def cityTravelPath(
    origin,
    start_area,
    destination,
    connections,
    allowed,
    atlas,
    walkable,
    portals,
    destination_point=None,
    *,
    target=None,
):
    if target is not None:
        if destination_point is not None and tuple(destination_point) != tuple(target):
            raise ValueError("Conflicting city travel destination points")
        destination_point = target
    edges = defaultdict(list)
    for link in connections:
        if allowed(link):
            edges[link["from"]].append(link)
    pending = deque([(start_area, tuple(origin), ())])
    visited = {(start_area, tuple(origin))}
    while pending:
        area_id, point, route = pending.popleft()
        if area_id not in atlas:
            continue
        reachable = cityApproachParents(point, atlas[area_id]["bounds"], walkable, portals)
        if not reachable:
            continue
        if area_id == destination and (destination_point is None or tuple(destination_point) in reachable):
            return route
        for link in sorted(edges[area_id], key=lambda entry: entry["object"]):
            arrival = (link["to"], tuple(link["target"]))
            if tuple(link["origin"]) in reachable and arrival not in visited:
                visited.add(arrival)
                pending.append((*arrival, route + (link,)))
    raise AssertionError(f"No currently permitted source route from {start_area} at {origin} to {destination}")


def approachCityObject(d, name, *, reenter=False, movement_cells=None):
    area_id, origin = currentArea(d), d.coords()
    target_object = d.object(name)
    target = d.coords(target_object)
    walkable, portals = movement_cells or cityTransitCells(d, target)
    bounds = documents()["geometry"]["atlas"][area_id]["bounds"]
    initial_turns = d.turns
    budget = max(128, 4 * sum(abs(a - b) for a, b in zip(origin, target)) + 128)

    def advance(point, *, final=False):
        remaining = budget - (d.turns - initial_turns)
        d.test.assertGreater(remaining, 0, ("City approach turn budget exhausted", name, budget))
        if final and movement_cells and d.call(target_object, "getBoolProperty", "locked"):
            # Entering a locked doorway opens a blocking modal inside the movement call.
            # Use the actual door panel while standing beside it, before requesting the crossing.
            dialog = name + "Dialog"
            key = d.call(target_object, "getStringProperty", "lockKey")
            if key and resources(d)[2][key]:
                d.chooseUi(dialog, "useKey", immediate=True)
            else:
                action, condition = (
                    ("unlock", "canUnlock") if d.condition(dialog, "canUnlock") else ("force", "canForce")
                )
                d.test.assertTrue(d.condition(dialog, condition), ("Cannot open the authored doorway", name))
                d.chooseUi(dialog, action, immediate=True)
            d.test.assertFalse(d.call(target_object, "getBoolProperty", "locked"), ("Door is still locked", name))
        d.navigateCoords(point, limit=remaining)
        d.test.assertLessEqual(d.turns - initial_turns, budget, ("City approach turn budget exhausted", name, budget))
        if not final or point not in portals:
            d.test.assertEqual(point, d.coords(), ("City waypoint was not actually reached", name, point))
            d.test.assertEqual(area_id, currentArea(d), ("Unselected city transition during approach", name, point))

    if reenter and origin == target:
        for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            candidate = (origin[0] + dx, origin[1] + dy, origin[2])
            if (origin, candidate) in cityWalls():
                continue
            if candidate in walkable and candidate not in portals and d.canStep(candidate):
                x, y, z, width, height = bounds
                if not (candidate[2] == z and x <= candidate[0] < x + width and y <= candidate[1] < y + height):
                    continue
                advance(candidate)
                origin = candidate
                break
        else:
            d.test.fail(("No portal-safe city re-entry departure", name, target))
    path = cityApproachPath(origin, target, bounds, walkable, portals)
    if area_id == "AR0146":
        budget = max(budget, len(path) + 128)
    for point in path:
        advance(point, final=point == target)


def contactCityObject(d, name):
    """Approach through this ward's streets, then require the ordinary native contact witness."""
    actor = d.object(name)
    identity = actor["__handle__"]
    origin, target = d.coords(), d.coords(actor)
    area_id = currentArea(d)
    d.test.assertEqual(area_id, currentArea(d, actor), ("City contact target left its area", name))
    bounds = documents()["geometry"]["atlas"][area_id]["bounds"]
    walkable, portals = cityTransitCells(d, target)
    if target not in cityApproachParents(origin, bounds, walkable, portals):
        travel(d, area_id, destination_point=target)
        actor = d.object(name, required=False)
        d.test.assertIsNotNone(actor, ("City contact target disappeared during travel", name))
        d.test.assertEqual(identity, actor["__handle__"], ("City contact identity changed during travel", name))
        d.test.assertEqual(area_id, currentArea(d, actor), ("City contact target left its area during travel", name))
        origin, target = d.coords(), d.coords(actor)
    budget = max(128, 4 * sum(abs(a - b) for a, b in zip(origin, target)) + 128)
    initial_turns = d.turns

    def requireCurrent(*, pending=False):
        current = d.object(name, required=False)
        d.test.assertIsNotNone(current, ("City contact target disappeared", name))
        d.test.assertEqual(identity, current["__handle__"], ("City contact identity changed", name))
        d.test.assertEqual(area_id, currentArea(d), ("Unselected city transition during contact", name))
        d.test.assertEqual(area_id, currentArea(d, current), ("City contact target left its area", name))
        used = d.turns - initial_turns
        d.test.assertLessEqual(used, budget, ("City contact turn budget exhausted", name, budget))
        if pending:
            d.test.assertLess(used, budget, ("City contact turn budget exhausted", name, budget))

    path = cityApproachPath(origin, target, bounds, walkable, portals)
    if area_id == "AR0146":
        budget = max(budget, len(path) + 128)
    for point in path[:-1]:
        requireCurrent(pending=True)
        d.navigateCoords(point, limit=budget - (d.turns - initial_turns))
        requireCurrent()
        d.test.assertEqual(point, d.coords(), ("City contact waypoint was not actually reached", name, point))
    requireCurrent()

    def canDepart(point):
        # A reloaded overlap needs a fresh entry. Some adjacent walkable cells are compulsory stairs.
        x, y, z, width, height = bounds
        return (
            point not in portals
            and point in walkable
            and (target, point) not in cityWalls()
            and point[2] == z
            and x <= point[0] < x + width
            and y <= point[1] < y + height
        )

    d.navigateTo(name, after_tick=requireCurrent, can_depart=canDepart)
    requireCurrent()


def travel(d, destination, *, destination_point=None, target=None, movement_cells=None):
    config, geometry = documents()["config"], documents()["geometry"]
    phase = d.number("plugin_cityPhase") or 5

    def allowed(link):
        properties = config[link["object"]]["properties"]
        if not properties.get("phaseMin", 5) <= phase <= properties.get("phaseMax", 7):
            return False
        if properties.get("requiredFlag") and not d.flag("plugin_cityFlag_" + properties["requiredFlag"]):
            return False
        if properties.get("sourceRegion") == "AR0200#region13":
            if phase == 5 and not d.flag("plugin_cityFlag_palaceCourtyardOpen"):
                return False
            if phase == 7 and not resources(d)[2]["MISC78"]:
                return False
        return True

    destination_options = {"target": target} if destination_point is None else {"destination_point": destination_point}
    if destination_point is not None and target is not None:
        destination_options["target"] = target
    route = cityTravelPath(
        d.coords(),
        currentArea(d),
        destination,
        geometry["connections"],
        allowed,
        geometry["atlas"],
        *(movement_cells or cityTransitCells(d, target if target is not None else destination_point)),
        **destination_options,
    )
    traversed = []
    for link in route:
        name = link["object"]
        portal = d.object(name)
        d.test.assertEqual(tuple(link["origin"]), d.coords(portal), (name, "Actual source entrance"))
        d.test.assertEqual(
            tuple(link["target"]),
            tuple(d.call(portal, "getNumericProperty", "target" + axis) for axis in "XYZ"),
            (name, "Actual source destination"),
        )
        approachCityObject(d, name, movement_cells=movement_cells)
        if currentArea(d) != link["to"]:
            portal = d.object(name)
            if d.call(portal, "getBoolProperty", "locked"):
                dialog = name + "Dialog"
                d.choose(dialog, "useKey")
                if d.call(portal, "getBoolProperty", "locked"):
                    method = "unlock" if d.condition(dialog, "canUnlock") else "force"
                    condition = "canUnlock" if method == "unlock" else "canForce"
                    d.test.assertTrue(d.condition(dialog, condition), ("Source entrance remains locked", name))
                    d.choose(dialog, method)
            approachCityObject(d, name, reenter=True, movement_cells=movement_cells)
        d.test.assertEqual(link["to"], currentArea(d), (name, "Actual portal arrival"))
        d.test.assertEqual(tuple(link["target"]), d.coords(), (name, "Actual source arrival coordinates"))
        d.test.assertEqual(link["to"], d.string("activeSimulationRegion"))
        properties = config[name]["properties"]
        source_id = properties.get("sourceRegion")
        if not source_id:
            for index, boundary in enumerate(documents()["source"]["worldMapLinks"], 1):
                if name == "city" + boundary["source"].title() + "Boundary" + str(index):
                    source_id = "WORLDMAP.WMP#cityLink" + str(index)
                    break
        d.test.assertTrue(source_id, ("Unidentified authored source connection", name))
        traversed.append(source_id)
    d.test.assertEqual(destination, currentArea(d))
    return traversed


def visit(d, actor, action="talk"):
    QuestRoute(d).contact(actor)
    return d.choose(actor + "Dialog", action)


def cityPassageArt(d):
    start(d)
    config = documents()["config"]
    markers = {
        row["properties"]["sourceRegion"]: name
        for name, row in config.items()
        if row.get("class") == "BaldursGatePortal" and row["properties"].get("sourceRegion")
    }
    visited = {}
    for destination in ("AR0705", "AR0706", "AR0705", "AR0800", "AR0226", "AR0800"):
        for source_id in travel(d, destination):
            if source_id.startswith("WORLDMAP.WMP#"):
                continue
            name = markers[source_id]
            expected = config[name]["properties"]["animation"]
            d.test.assertEqual(expected, d.call(d.object(name), "getStringProperty", "animation"))
            visited[name] = expected
    expected_art = {
        "maps/baldursGate/images/passages/stoneThreshold",
        "maps/baldursGate/images/passages/sewerGrate",
        "images/buildings/stairs_up",
        "images/buildings/stairs_down",
    }
    d.test.assertTrue(expected_art <= set(visited.values()), visited)
    d.saveAndReload("city-passage-art")
    for name, expected in visited.items():
        d.test.assertEqual(expected, d.call(d.object(name), "getStringProperty", "animation"))
    d.check("baldursGate.travel.passageArtwork", currentArea(d) == "AR0800", portalAnimations=visited)


def cityTour(d):
    start(d)

    def checkView(area_id):
        area = documents()["geometry"]["atlas"][area_id]
        view = d.call(d.game_map, "getViewAreaAt", d.call(d.player, "getCoords"))
        d.test.assertEqual([area["label"], area["bounds"]], view, ("Current city view", area_id))

    region_document = read(d, d.object("cityClock"), "regionDefinitions", {})
    candidate = next(
        (
            row
            for row in region_document.get("regions", [])
            if row["sourceArea"] == "AR0800"
            and not row.get("trapped")
            and tuple(row["position"]) in {tuple(cell) for cell in row["cells"]}
            and documents()["config"][row["object"]]["properties"]["regionEnabled"]
        ),
        None,
    )
    d.test.assertIsNotNone(candidate, "The city tour requires an actual enabled source information region anchor")
    before = read(d, d.game_map, "plugin_cityRegionVisits", {}).get(candidate["sourceId"], 0)
    d.navigateTo(candidate["object"])
    visits = read(d, d.game_map, "plugin_cityRegionVisits", {})
    d.check(
        "baldursGate.regions.entered",
        visits.get(candidate["sourceId"], 0) > before,
        sourceId=candidate["sourceId"],
        scope="native region-entry receipt; information text and source effects remain pending",
    )
    for area_id in WARDS:
        traversed = travel(d, area_id)
        checkView(area_id)
        d.check(
            "baldursGate.travel." + area_id,
            area_id in read(d, d.game_map, "plugin_cityVisitedAreas", []),
            sourceConnections=traversed,
        )
    for area_id in ("AR0705", "AR0706", "AR0002"):
        travel(d, area_id)
        checkView(area_id)
        d.check("baldursGate.interior." + area_id, currentArea(d) == area_id)
    visited = read(d, d.game_map, "plugin_cityVisitedAreas", [])
    regions = read(d, d.game_map, "plugin_cityRegionVisits", {})
    d.saveAndReload("city-nine-wards-and-interiors")
    checkView("AR0002")
    d.test.assertEqual(visited, read(d, d.game_map, "plugin_cityVisitedAreas", []))
    d.test.assertEqual(regions, read(d, d.game_map, "plugin_cityRegionVisits", {}))
    travel(d, "AR0800")
    d.check(
        "baldursGate.travel.revisitAndReload", set(WARDS) <= set(read(d, d.game_map, "plugin_cityVisitedAreas", []))
    )


def historyDialogUi(d, action=None):
    """Inspect or select actual filtered history replies through the isolated native panel."""
    from tests.gameplay_branch_driver import readNewNativeTrace

    gui = d.enableIsolatedGui()
    d.test.assertIsNotNone(d.trace_path, "Native history choices require the actual option trace")
    d.test.assertIsNone(d.nativePanel("CGameDialogPanel", required=False), "An earlier dialog is still open")
    dialog_id = "cityStartDialog"
    dialog = d.call(d.game, "createObject", dialog_id)
    options = [
        row["properties"]
        for row in sorted(d._dialogStates(dialog_id)["ENTRY"]["options"], key=lambda row: row["properties"]["number"])
        if not row["properties"].get("condition") or d.call(dialog, "invokeCondition", row["properties"]["condition"])
    ]
    d.test.assertLessEqual(len(options), 32, "Bounded native history reply inspection")
    for method in ("canCityInterlude", "canReturnFromInterlude"):
        d.test.assertFalse(d.call(dialog, "invokeCondition", method), "An unearned interlude offer became available")
    d.test.assertFalse({"cityInterlude", "returnFromInterlude"} & {row.get("action") for row in options})
    d.assertNativeCombatOutcomes()
    after_seq = d._combat_trace_seq
    handler = d.call(d.game, "getGuiHandler")
    panel = d.call(handler, "openDialog", dialog)
    d.test.assertEqual(panel, d.nativePanel("CGameDialogPanel"))
    actual_dialog = d.call(panel, "getObjectProperty", "dialog")
    d.test.assertEqual(dialog_id, d.call(actual_dialog, "getTypeId"))
    observed = {}

    def inspectButtons():
        for child in d.call(panel, "getChildren"):
            if d.call(child, "getType") != "CButton":
                continue
            click = d.call(child, "getStringProperty", "click")
            if not click.startswith("chooseReply"):
                continue
            suffix = click.removeprefix("chooseReply")
            d.test.assertTrue(suffix.isdecimal(), ("Unexpected native reply callback", click))
            index = int(suffix)
            d.test.assertLess(index, len(options), "A native reply is absent from the filtered authored catalog")
            row = options[index]
            text = str(index + 1) + "  " + (row.get("actionLabel", "") + "\n" if row.get("actionLabel") else "")
            text += row["text"]
            d.test.assertEqual(text, d.call(child, "getStringProperty", "text"), "Native reply text/action mismatch")
            observed[index] = {"action": row.get("action", ""), "text": row["text"], "number": row["number"]}

    inspectButtons()
    if action is None:
        for _ in options:
            d.call(panel, "keyboardEvent", gui, 768, 1073741905)
            inspectButtons()
        d.test.assertEqual(set(range(len(options))), set(observed), "Native history pagination omitted a reply")
    else:
        indexes = [index for index, row in enumerate(options) if row.get("action") == action]
        d.test.assertEqual(1, len(indexes), ("Expected one available native history action", action))
        index = indexes[0]
        for _ in range(index + 1):
            d.call(panel, "keyboardEvent", gui, 768, 1073741905)
        inspectButtons()
        d.test.assertIn(index, observed, "The selected reply must be present in the actual native viewport")
        d.call(panel, "keyboardEvent", gui, 768, 13)
        d.pump()
    d.call(panel, "keyboardEvent", gui, 768, 27)
    d.pump()
    d.test.assertIsNone(d.call(panel, "getParent"), "Native history inspection left its dialog open")
    records = readNewNativeTrace(d.trace_path, {}, after_seq)
    selections = [row for row in records if row.get("event") == "dialog_option_selected"]
    if action is None:
        d.test.assertFalse(selections, "Inspecting and cancelling must not choose an authored reply")
    else:
        d.test.assertEqual(1, len(selections), "Native history choice requires exactly one input receipt")
        selection = selections[0]
        d.test.assertEqual(
            (dialog_id, "ENTRY", action, options[index]["number"]),
            (
                selection.get("dialog", {}).get("typeId"),
                selection.get("stateId"),
                selection.get("action"),
                selection.get("optionNumber"),
            ),
            "Native history receipt does not identify the selected authored reply",
        )
    witness = {
        "kind": "nativeHistoryChoice" if action else "nativeUnofferedHistoryInspection",
        "dialog": dialog_id,
        "action": action,
        "replies": [observed[index] for index in sorted(observed)],
        "nativeOptionSeq": selections[0]["seq"] if selections else None,
    }
    d.record({"nativeHistoryUi": witness}, replay=True)
    return witness


def history(d, outcome):
    start(d)
    d.navigateTo("cityStart")
    origin = d.coords()
    walkable, portals = cityMovementCells()
    neighbors = [(origin[0] + dx, origin[1] + dy, origin[2]) for dx, dy in ((1, 0), (0, 1), (-1, 0), (0, -1))]
    neighbor = next((point for point in neighbors if point in walkable - portals and d.canStep(point)), None)
    d.test.assertIsNotNone(neighbor, "The real hero needs an authored step away from the starting event")
    d.navigateCoords(neighbor, limit=8)
    d.test.assertEqual(neighbor, d.coords())
    d.navigateTo("cityStart")
    d.test.assertEqual(origin, d.coords())
    before = resources(d)
    historyDialogUi(d)
    d.test.assertEqual(before, resources(d))
    d.test.assertEqual({}, read(d, d.game_map, "plugin_cityHistory", {}))
    d.test.assertEqual(5, d.number("plugin_cityPhase"))
    historyDialogUi(d, "historyAldeth" + outcome)
    historyDialogUi(d, "historyTenya" + outcome)
    expected = {"aldeth": outcome.lower(), "tenya": outcome.lower()}
    d.test.assertEqual(expected, read(d, d.game_map, "plugin_cityHistory", {}))
    other = "Killed" if outcome == "Helped" else "Helped"
    historyDialogUi(d, "historyAldeth" + other)
    historyDialogUi(d, "historyTenya" + other)
    d.test.assertEqual(expected, read(d, d.game_map, "plugin_cityHistory", {}))
    historyDialogUi(d, "finishHistoryChoices")
    historyDialogUi(d, "historyEldothAbsent")
    expected["eldoth"] = "unspecified"
    d.test.assertTrue(d.flag("plugin_cityHistoryFrozen"))
    d.test.assertEqual(expected, read(d, d.game_map, "plugin_cityHistory", {}))
    d.test.assertEqual(expected, read(d, d.game_map, "plugin_cityStartingProfile", {})["history"])
    historyDialogUi(d)
    d.test.assertEqual(5, d.number("plugin_cityPhase"))
    d.test.assertEqual(before, resources(d))
    d.saveAndReload("city-history-" + outcome.lower())
    d.test.assertEqual(before, resources(d))
    d.test.assertFalse(d.condition("cityStartDialog", "canCityInterlude"))
    d.test.assertFalse(d.condition("cityStartDialog", "canReturnFromInterlude"))
    d.check("baldursGate.history." + outcome.lower(), expected == read(d, d.game_map, "plugin_cityHistory", {}))
    d.check(
        "baldursGate.interlude.earlyReturnRefused",
        d.number("plugin_cityPhase") == 5,
        outcome="unavailable-unoffered",
        nativeInspection=True,
    )


def openContainer(d, name, *, forced=False):
    travel(d, documents()["config"][name]["properties"]["sourceArea"])
    contactCityObject(d, name)
    owner, dialog = d.object(name), name + "Dialog"
    if d.call(owner, "getBoolProperty", "locked"):
        condition, action = ("canForce", "force") if forced else ("canUnlock", "unlock")
        d.test.assertTrue(d.condition(dialog, condition), (name, condition))
        d.choose(dialog, action)
        d.test.assertFalse(d.call(owner, "getBoolProperty", "locked"))
    if d.condition(dialog, "canDisarm"):
        d.choose(dialog, "disarm")
    before = resources(d)
    contents = read(d, owner, "contents", [])
    d.choose(dialog, "open")
    after = resources(d)
    expected_gold = sum(sourceQuantity(row) for row in contents if row["item"] == "MISC07")
    expected_items = Counter()
    for row in contents:
        if row["item"] != "MISC07":
            expected_items[row["item"]] += sourceQuantity(row)
    d.test.assertEqual(before[0] + expected_gold, after[0])
    d.test.assertEqual(before[2] + expected_items, after[2])
    d.test.assertTrue(d.call(owner, "getBoolProperty", "looted"))
    d.test.assertEqual([], read(d, owner, "contents", []))
    d.choose(dialog, "open")
    d.test.assertEqual(after, resources(d), "Repeated opening paid twice")
    return after


def ownership(d):
    start(d)
    d.test.assertTrue(d.call(d.game_map, "getBoolProperty", "plugin_cityContainerArtworkInstalled"))
    containers = {
        "cityAr0800Container1": "woodenBarrel",
        "cityAr0800Container2": "woodenBarrel",
        "cityAr0800Container12": "shippingCrate",
    }
    for name, appearance in containers.items():
        d.test.assertEqual(
            "maps/baldursGate/images/interactions/" + appearance,
            d.call(d.object(name), "getStringProperty", "animation"),
        )
        openContainer(d, name)
    before = resources(d)
    d.saveAndReload("city-source-loot")
    travel(d, "AR0700")
    travel(d, "AR0800")
    for name, appearance in containers.items():
        visit(d, name, "open")
        owner = d.object(name)
        d.test.assertEqual(
            "maps/baldursGate/images/interactions/" + appearance, d.call(owner, "getStringProperty", "animation")
        )
        d.test.assertEqual([], read(d, owner, "contents", []))
        d.test.assertTrue(d.call(owner, "getBoolProperty", "looted"))
    d.check(
        "baldursGate.ownership.exactLootAndReload",
        before == resources(d),
        sourceIds=("AR0800#container1", "AR0800#container2", "AR0800#container12"),
    )


def locks(d, *, refused=False):
    start(d)
    name = "cityAr0706Container1" if refused else "cityAr0803Container2"
    if refused:
        travel(d, "AR0706")
        d.navigateTo(name)
        owner = d.object(name)
        before = resources(d)
        d.test.assertFalse(d.condition(name + "Dialog", "canUnlock"))
        d.test.assertFalse(d.condition(name + "Dialog", "canForce"))
        for action in ("unlock", "force", "open", "useKey"):
            d.choose(name + "Dialog", action)
        d.check(
            "baldursGate.locks.refused",
            d.call(owner, "getBoolProperty", "locked") and before == resources(d),
            sourceId="AR0706#container1",
        )
    else:
        openContainer(d, name, forced=d.class_id == "Warrior")
        owner = d.object(name)
        property_name = "plugin_cityForced" if d.class_id == "Warrior" else "plugin_cityPicked"
        d.test.assertTrue(d.call(owner, "getBoolProperty", property_name))
        before = resources(d)
        d.saveAndReload("city-opened-lock")
        d.check(
            "baldursGate.locks." + ("forced" if d.class_id == "Warrior" else "picked"),
            not d.call(d.object(name), "getBoolProperty", "locked") and before == resources(d),
            sourceId="AR0803#container2",
        )


def selectorMatches(properties, selector, name):
    return (
        (not selector.get("area") or properties.get("sourceArea") == selector["area"])
        and (not selector.get("creature") or properties.get("sourceCreature") == selector["creature"])
        and (
            not selector.get("label")
            or selector["label"].casefold() in (properties.get("label", "").strip().casefold(), name.casefold())
        )
    )


def nativeVictory(d, name):
    actor = d.object(name)
    d.assertNativeCombatOutcomes()
    before_seq = d._combat_trace_seq
    travel(d, currentArea(d, actor))
    if d.object(name, required=False):
        if d.call(actor, "isNpc"):
            d.navigateTo(name)
            d.choose(name + "Dialog", "attack")
            d.revisit(name)
        if d.object(name, required=False):
            if d.coords() == d.coords(d.object(name)):
                d.revisit(name)
            else:
                d.navigateTo(name)
    d.assertNativeCombatOutcomes()
    d.test.assertIsNone(d.object(name, required=False), "The opponent must actually leave the native map")
    d.test.assertFalse(d.call(actor, "isAlive"), "Removing a living actor is not a native combat victory")
    d.test.assertIsNotNone(
        d.playerVictoryAgainst(MAP, name, after_seq=before_seq), "Missing fresh native victory receipt"
    )
    d.combats += 1


TEMPLE_BOSS = "cityAr0125ScriptActorSarevo"
TEMPLE_QUEST = "citySarevokFinaleQuest"


def cityJournalText(d, quest_id, *, completed):
    collection = "getCompletedQuests" if completed else "getQuests"
    entries = [entry for entry in d.call(d.player, collection) if d.call(entry, "getTypeId") == quest_id]
    d.test.assertEqual(1, len(entries), (quest_id, collection))
    return tuple(d.call(entries[0], method) for method in ("getObjective", "getHint", "getReward"))


def assertTempleApproachJournal(d):
    objective, hint, reward = cityJournalText(d, TEMPLE_QUEST, completed=False)
    d.test.assertIn("Defeat Sarevok", objective)
    d.test.assertIn("north", hint)
    d.test.assertNotIn("maze", (objective + hint).lower())
    d.test.assertIn("battle", reward)


def assertTempleVictory(d):
    d.test.assertEqual("completed", state(d, "sarevokFinale"))
    d.test.assertTrue(d.flag("plugin_cityFlag_cityCompleted"))
    d.test.assertNotIn(TEMPLE_QUEST, d.questNames())
    d.test.assertEqual(1, d.questNames(completed=True).count(TEMPLE_QUEST))
    objective, hint, reward = cityJournalText(d, TEMPLE_QUEST, completed=True)
    d.test.assertIn("defeated", objective)
    d.test.assertIn("safe", hint)
    d.test.assertIn("battle", reward)
    d.test.assertIsNone(d.object(TEMPLE_BOSS, required=False))
    death = read(d, d.game_map, "plugin_cityDeaths", {})[TEMPLE_BOSS]
    d.test.assertEqual(("AR0125", "SAREVO"), (death["area"], death["creature"]))
    corpse = d.call(d.object("cityClock"), "getObjectProperty", "plugin_cityCorpse_" + TEMPLE_BOSS)
    d.test.assertFalse(d.call(corpse, "isAlive"))
    d.test.assertEqual(TEMPLE_BOSS, d.call(corpse, "getName"))
    d.test.assertEqual("AR0125.BCS#spawn0", d.call(corpse, "getStringProperty", "sourceSpawnFact"))


def finishTempleBattle(d):
    from tests.gameplay_branch_driver import readNewNativeTrace

    d.test.assertTrue(d.flag("plugin_cityFlag_palaceCleared"))
    travel(d, "AR0125")
    assertTempleApproachJournal(d)
    d.saveAndReload("city-temple-before-battle")
    assertTempleApproachJournal(d)
    d.test.assertEqual("AR0125", currentArea(d))
    d.test.assertFalse(d.flag("plugin_cityFlag_cityCompleted"))
    boss = d.object(TEMPLE_BOSS)
    d.test.assertEqual(TEMPLE_BOSS, d.call(boss, "getStringProperty", "sourceActor"))
    d.test.assertEqual("SAREVO", d.call(boss, "getStringProperty", "sourceCreature"))
    d.test.assertEqual("AR0125.BCS#spawn0", d.call(boss, "getStringProperty", "sourceSpawnFact"))
    d.test.assertEqual(15000, d.call(boss, "getNumericProperty", "sourceKillXp"))
    d.assertNativeCombatOutcomes()
    after = d._combat_trace_seq
    nativeVictory(d, TEMPLE_BOSS)
    victory = d.playerVictoryAgainst(MAP, TEMPLE_BOSS, after_seq=after)
    d.test.assertIsNotNone(victory)
    events = [
        row
        for row in readNewNativeTrace(d.trace_path, {}, after)
        if row.get("map") == MAP and row.get("turn") == victory["turn"]
    ]
    d.test.assertEqual(
        [15000],
        [row["delta"] for row in events if row["event"] == "experience_changed" and row["actor"]["isPlayer"]],
    )
    d.test.assertEqual(
        [TEMPLE_QUEST],
        [row["quest"] for row in events if row["event"] == "quest_completed" and row["quest"] == TEMPLE_QUEST],
    )
    d.test.assertEqual(
        ["Sarevok has fallen"],
        [row["title"] for row in events if row["event"] == "reader_requested" and row["title"] == "Sarevok has fallen"],
    )
    assertTempleVictory(d)


def alatosOwnedItems(d, owner):
    owned = {}
    items = [*d.call(owner, "getItems"), *d.call(owner, "getEquipped").values()]
    for item in items:
        if item is None:
            continue
        name = d.call(item, "getName")
        if name in owned:
            d.test.assertEqual(owned[name]["__handle__"], item["__handle__"], "Distinct possessions share one name")
        owned[name] = item
    return owned


def captureAlatosBetrayal(d, planner, outcome):
    d.test.assertEqual([{"label": "Resar"}], outcome["effects"]["hostile"])
    name = planner.actorName(outcome["effects"]["hostile"])
    actor = d.object(name)
    d.test.assertTrue(d.call(actor, "isAlive"), "Capture Resar's actual possessions before the betrayal")
    owned = alatosOwnedItems(d, actor)
    expected = Counter()
    for row in read(d, actor, "sourceInventory", []):
        expected[row["item"]] += sourceQuantity(row)
    actual = Counter()
    profile = []
    for item_name, item in owned.items():
        d.test.assertFalse(d.call(item, "getBoolProperty", "plugin_cityUndroppable"))
        code = d.call(item, "getStringProperty", "plugin_citySourceItem")
        quantity = d.call(item, "getNumericProperty", "plugin_cityQuantity")
        actual[code] += max(1, quantity)
        profile.append((item_name, code, quantity))
    d.test.assertTrue(expected, "Resar's authored native possessions must be initialized")
    d.test.assertEqual(expected, actual, "Capture all actual inventory and equipped source possessions")
    d.test.assertTrue(set(owned).isdisjoint(alatosOwnedItems(d, d.player)))
    d.assertNativeCombatOutcomes()
    return {"name": name, "actor": actor, "items": owned, "profile": sorted(profile), "after_seq": d._combat_trace_seq}


def finishAlatosBetrayal(d, witness):
    name, actor = witness["name"], witness["actor"]
    current = d.object(name, required=False)
    if current is not None:
        d.test.assertEqual(actor["__handle__"], current["__handle__"], "Resar's captured native identity changed")
        nativeVictory(d, name)
    else:
        d.assertNativeCombatOutcomes()
        d.test.assertFalse(d.call(actor, "isAlive"), "A removed living actor is not a native victory")
        d.test.assertIsNotNone(
            d.playerVictoryAgainst(MAP, name, after_seq=witness["after_seq"]),
            "Missing fresh native Resar victory before settlement",
        )
        d.combats += 1
    d.test.assertIsNone(d.object(name, required=False), "The betrayal must finish before the reward baseline")
    d.test.assertFalse(d.call(actor, "isAlive"), "Resar must actually die in native combat")
    victory = d.playerVictoryAgainst(MAP, name, after_seq=witness["after_seq"])
    d.test.assertIsNotNone(victory, "Missing fresh native Resar victory before settlement")
    remaining, player = alatosOwnedItems(d, actor), alatosOwnedItems(d, d.player)
    for item_name, item in witness["items"].items():
        d.test.assertNotIn(item_name, remaining, "Defeated Resar retained a transferred possession")
        d.test.assertIn(item_name, player, "Resar's actual possession was not transferred")
        d.test.assertEqual(item["__handle__"], player[item_name]["__handle__"], "A new item replaced owned Resar loot")
    for item_name, code, quantity in witness["profile"]:
        d.test.assertEqual(code, d.call(player[item_name], "getStringProperty", "plugin_citySourceItem"))
        d.test.assertEqual(quantity, d.call(player[item_name], "getNumericProperty", "plugin_cityQuantity"))
    return {
        "resarOpponent": name,
        "resarNativeVictorySeq": victory["seq"],
        "resarSourcePossessions": witness["profile"],
    }


PALACE_ASSASSINS = {"cityPalaceGdopp7" + suffix: "GDOPP7" + suffix for suffix in ("", "1", "2", "3", "4", "5")}
PALACE_WITNESSES = tuple(
    "baldursGate.palace." + key
    for key in ("sixRevealed", "sixVictories", "exactRewards", "persistentCorpses", "survivingDuke")
)


def palaceCorpses(d):
    clock = d.object("cityClock")
    deaths = read(d, d.game_map, "plugin_cityDeaths", {})
    result = {}
    for name, code in PALACE_ASSASSINS.items():
        if name not in deaths:
            d.test.assertIsNotNone(d.object(name, required=False), ("No living actor or recorded death", name))
            continue
        corpse = d.call(clock, "getObjectProperty", "plugin_cityCorpse_" + name)
        d.test.assertIsNotNone(corpse)
        d.test.assertIsNone(d.object(name, required=False))
        d.test.assertFalse(d.call(corpse, "isAlive"))
        d.test.assertEqual((name, name), (d.call(corpse, "getName"), d.call(corpse, "getTypeId")))
        d.test.assertEqual(code, d.call(corpse, "getStringProperty", "sourceCreature"))
        d.test.assertEqual("AR0108", d.call(corpse, "getStringProperty", "sourceArea"))
        d.test.assertEqual(("AR0108", code), (deaths[name]["area"], deaths[name]["creature"]))
        possessions = {
            d.call(item, "getName"): d.call(item, "getStringProperty", "plugin_citySourceItem")
            for item in d.call(corpse, "getItems")
        }
        d.test.assertCountEqual(("S1-12", "MAGE04", "MAGE06"), possessions.values())
        result[name] = possessions
    return result


def palaceBattle(d):
    from tests.gameplay_branch_driver import readNewNativeTrace

    witness = PALACE_WITNESSES[0] in d.case.branches
    before = resources(d)
    d.assertNativeCombatOutcomes()
    initial_seq = last_seq = d._combat_trace_seq
    if not any(d.object(name, required=False) for name in PALACE_ASSASSINS):
        d.tick()
    if not witness:
        for name in PALACE_ASSASSINS:
            if d.object(name, required=False):
                nativeVictory(d, name)
        return
    clock = d.object("cityClock")
    for name, code in PALACE_ASSASSINS.items():
        actor = d.object(name)
        d.test.assertTrue(d.call(actor, "isAlive"))
        d.test.assertFalse(d.call(actor, "isNpc"))
        d.test.assertEqual(
            (name, code), (d.call(actor, "getTypeId"), d.call(actor, "getStringProperty", "sourceCreature"))
        )
        d.test.assertEqual(4000, d.call(actor, "getNumericProperty", "sourceKillXp"))
        original = "NOBLPA" + code.removeprefix("GDOPP7")
        d.test.assertEqual(original, d.call(actor, "getStringProperty", "sourceDisguise"))
        d.test.assertTrue(d.call(clock, "getBoolProperty", "plugin_cityPalaceTransformed_" + original))
        d.test.assertIsNone(d.object("cityAr0108ScriptActorNoblpa" + code.removeprefix("GDOPP7"), required=False))
    d.check(PALACE_WITNESSES[0], True, replacements=PALACE_ASSASSINS)
    awards, rewards = [], []
    saved = False
    for name in PALACE_ASSASSINS:
        if d.object(name, required=False):
            nativeVictory(d, name)
        records = readNewNativeTrace(d.trace_path, {}, last_seq)
        if records:
            last_seq = records[-1]["seq"]
        awards.extend(x["delta"] for x in records if x["event"] == "experience_changed" and x["actor"].get("isPlayer"))
        rewards.extend(x for x in records if x["event"] == "reward_granted" and x["recipient"].get("isPlayer"))
        corpses = palaceCorpses(d)
        if not saved and 0 < len(corpses) < len(PALACE_ASSASSINS):
            d.saveAndReload("palace-partial-battle")
            d.test.assertEqual(corpses, palaceCorpses(d))
            d.assertNativeCombatOutcomes()
            last_seq = d._combat_trace_seq
            saved = True
    for name in PALACE_ASSASSINS:
        d.test.assertIsNotNone(d.playerVictoryAgainst(MAP, name, after_seq=initial_seq), name)
    d.test.assertCountEqual(PALACE_ASSASSINS, (x["defeated"]["name"] for x in rewards))
    d.test.assertEqual([4000] * len(PALACE_ASSASSINS), awards)
    d.test.assertEqual(before[1] + sum(awards), resources(d)[1])
    d.test.assertEqual(before[0] + sum(row["ownedGold"] for row in rewards), resources(d)[0])
    d.test.assertCountEqual(PALACE_ASSASSINS, corpses)
    d.test.assertEqual(len(PALACE_ASSASSINS) * 3, len({identity for stock in corpses.values() for identity in stock}))
    d.check(PALACE_WITNESSES[1], True, defeated=[row["defeated"]["name"] for row in rewards], afterSeq=initial_seq)
    d.check(PALACE_WITNESSES[2], True, awards=awards, gold=resources(d)[0] - before[0])
    d.saveAndReload("palace-six-assassins")
    d.check(PALACE_WITNESSES[3], palaceCorpses(d) == corpses, stock=corpses, savedDuringBattle=saved)


class QuestRoute:
    """Finite dependency planner whose only mutations are normal movement and authored choices."""

    def __init__(self, driver):
        self.d = driver
        self.data = documents()
        self.quests = {row["id"]: row for row in self.data["quests"]}
        self.pending = set()
        self.pending_outcomes = set()
        self.actions = 0
        self.tamoko_refuse = False
        self.alatos_betrayal = None

    def bounded(self, goal):
        self.actions += 1
        self.d.test.assertLessEqual(self.actions, 240, ("City prerequisite budget exceeded", goal))

    def actorName(self, selectors):
        for selector in selectors:
            if selector.get("label") == "cityStart":
                return "cityStart"
            candidates = [
                name
                for name, entry in self.data["config"].items()
                if entry.get("class") in ACTOR_CLASSES
                and selectorMatches(
                    entry["properties"], {key: value for key, value in selector.items() if key != "area"}, name
                )
            ]
            for name in sorted(candidates):
                actor = self.d.object(name, required=False)
                if actor:
                    actual = {
                        key: self.d.call(actor, "getStringProperty", key)
                        for key in ("sourceArea", "sourceCreature", "label")
                    }
                    if self.d.call(actor, "getBoolProperty", "plugin_cityPetrified"):
                        actual["label"] = self.data["config"][name]["properties"].get("label", actual["label"])
                    if selectorMatches(actual, selector, name):
                        return name
        self.d.test.fail(("No living or currently placed factual actor matches any authored quest selector", selectors))

    def contact(self, name):
        actor = self.d.object(name, required=False)
        area_id = currentArea(self.d, actor) if actor else ""
        area_id = area_id or self.data["config"][name]["properties"].get("sourceArea", "AR0800")
        travel(self.d, area_id, target=self.d.coords(actor) if actor else None)
        contactCityObject(self.d, name)

    def reply(self, dialog, action, *, reader=False, quest=None):
        phase_quests = ("scarSevenSuns", "scarDoppelgangers", "scarSewers", "eltanIronThrone")
        if getattr(getattr(self.d, "case", None), "isolated_gui", False) is True and (
            quest is None or quest in phase_quests or quest in EXCURSION_QUESTS
        ):
            if reader:
                return self.d.chooseUi(dialog, action, dialogue_choices=[])
            return self.d.chooseUi(dialog, action, immediate=True)
        return self.d.choose(dialog, action)

    def ensurePhase(self, minimum):
        if self.d.number("plugin_cityPhase") >= minimum:
            return
        self.settle("eltanIronThrone", "complete")
        self.contact("cityStart")
        self.reply("cityStartDialog", "cityInterlude", reader=True)
        self.reply("cityStartDialog", "returnFromInterlude")
        self.d.test.assertEqual(7, self.d.number("plugin_cityPhase"))

    def accept(self, key):
        if state(self.d, key) != "notStarted":
            return
        row = self.quests[key]
        self.ensurePhase(row.get("phase", 5))
        if key == "cythandriaDiary":
            self.tamokoMeetings()
            self.d.test.assertEqual(
                "accept", self.d.string("plugin_cityTamokoSecondChoice"), "An earlier source refusal cannot be bypassed"
            )
            self.d.test.assertEqual("active", state(self.d, key), "Only the informed terminal may admit the diary lead")
            self.d.test.assertIn("cityCythandriaDiaryQuest", self.d.questNames())
            return
        if key == "eltanIronThrone" and (
            self.d.number("plugin_cityScarMission") == 7 or self.d.number("plugin_cityScarKilled") == 2
        ):
            pass
        else:
            self.conditions(row.get("acceptConditions", {}))
            if key == "eltanIronThrone":
                scar = "cityAr0607ScriptActorScar"
                self.contact(scar)
                self.d.choose(scar + "Dialog", "acceptScarAudience")
                self.d.test.assertEqual(7, self.d.number("plugin_cityScarMission"))
        if key == "jalanthaBook" and not self.d.flag("plugin_cityFlag_jalanthaSummoned"):
            attendant = self.actorName([{"creature": "PUMBERL", "area": "AR0609"}])
            self.contact(attendant)
            gold = self.d.gold()
            self.d.choose(attendant + "Dialog", "requestJalanthaAudience")
            self.d.test.assertTrue(self.d.flag("plugin_cityFlag_jalanthaSummoned"))
            self.d.test.assertEqual(gold - 50, self.d.gold(), "The authored audience must charge exactly once")
        name = self.actorName(row["givers"])
        self.contact(name)
        if self.d.call(self.d.object(name), "getBoolProperty", "plugin_cityPetrified"):
            self.item({"item": "SCRLPET"})
            self.contact(name)
            self.d.choose(name + "Dialog", "restoreStatue")
            self.d.test.assertFalse(self.d.call(self.d.object(name), "getBoolProperty", "plugin_cityPetrified"))
        receipt = self.reply(name + "Dialog", "accept" + upperFirst(key), quest=key)
        self.d.test.assertEqual("active", state(self.d, key), key)
        self.d.test.assertIn("city" + upperFirst(key) + "Quest", self.d.questNames())
        return receipt

    def tamokoMeetings(self):
        self.ensurePhase(7)
        if not self.d.flag("plugin_cityFlag_tamokoMove1"):
            name = self.actorName([{"creature": "TAMOKO", "area": "AR0800"}])
            self.contact(name)
            choices = (
                ("rejectSpy", "rejectFamily", "askRelative")
                if self.tamoko_refuse
                else ("hearInformation", "defendGorion", "askRelative")
            )
            tamokoEarlyNativeChoice(self.d, name, "first", choices, 7)
        if not self.d.flag("plugin_cityFlag_tamokoMove2"):
            name = self.actorName([{"creature": "TAMOKO", "area": "AR1100"}])
            self.contact(name)
            choices = (
                ("threaten",)
                if self.tamoko_refuse
                else ("promise", "askHow", "askDivinity", "askLove", "trySpare", "thankForLead")
            )
            tamokoEarlyNativeChoice(self.d, name, "second", choices, 12 if self.tamoko_refuse else 18)
        self.d.test.assertEqual(
            "refuse" if self.tamoko_refuse else "accept", self.d.string("plugin_cityTamokoSecondChoice")
        )
        self.d.test.assertTrue(self.d.flag("plugin_cityFlag_tamokoMove2"))

    def narlenLookout(self, *, warn):
        self.accept("narlenLookout")
        travel(self.d, "AR0300")
        self.d.waitTurns(1200, lambda: (8 + self.d.number("plugin_cityTicks") // 50) % 24 > 21)
        name = self.actorName([{"creature": "NARLEN", "area": "AR0300"}])
        self.contact(name)
        if not self.d.flag("plugin_cityFlag_narlenLookoutStarted"):
            self.d.test.assertTrue(self.d.condition(name + "Dialog", "canBeginNarlenLookout"))
            self.d.choose(name + "Dialog", "beginNarlenLookout")
            self.d.test.assertTrue(self.d.flag("plugin_cityFlag_narlenLookoutStarted"))
            self.d.test.assertEqual(self.d.number("plugin_cityTicks") + 20, self.d.number("plugin_cityNarlenOfficerAt"))
        self.d.waitTurns(21, lambda: self.d.flag("plugin_cityFlag_narlenOfficerDue"))
        officer = self.actorName([{"creature": "WATCHM", "area": "AR0300"}])
        self.d.test.assertTrue(self.d.call(self.d.object(officer), "isAlive"))
        self.d.test.assertIn(
            self.d.call(self.d.object(officer), "getStringProperty", "sourceSpawnFact"),
            ("AR0300.BCS#spawn5", "AR0300.BCS#spawn6", "AR0300.BCS#spawn7"),
        )
        if warn:
            self.contact(name)
            self.d.choose(name + "Dialog", "warnNarlen")
            self.d.test.assertTrue(self.d.flag("plugin_cityFlag_narlenWarning"))
        else:
            actor = self.d.object(officer)
            position = self.d.coords()
            destination = self.d.coords(actor)
            self.d.test.assertEqual(
                position[2], destination[2], "The lookout patrol must approach on its authored level"
            )
            approach = cityApproachPath(
                destination, position, self.data["geometry"]["atlas"]["AR0300"]["bounds"], *cityMovementCells()
            )

            def withinReceptionRange():
                current = self.d.object(officer)
                self.d.test.assertEqual(
                    actor["__handle__"], current["__handle__"], "The actual lookout officer changed"
                )
                self.d.test.assertEqual(position, self.d.coords(), "The hero left the authored lookout reception cell")
                point = self.d.coords(current)
                return (
                    point[2] == position[2]
                    and sum(abs(a - b) for a, b in zip(position, point)) == 2
                    and (point[0] == position[0] or point[1] == position[1])
                )

            self.d.navigateCoords(position)
            self.d.waitTurns(max(0, len(approach) - 2), withinReceptionRange)
        return officer

    def item(self, requirement):
        self.bounded(requirement)
        codes = requirement.get("anyOf", [requirement.get("item", "")])
        if sum(resources(self.d)[2][code] for code in codes) >= requirement.get("count", 1):
            return
        conversions = self.data["source"].get("editionItemConversions", {})
        codes = list(dict.fromkeys(conversions.get(code, {}).get("original", code) for code in codes))
        containers = []
        for name, entry in self.data["config"].items():
            properties = entry.get("properties", {})
            if entry.get("class") != "BaldursGateContainer" or "contents" not in properties:
                continue
            if any(row["item"] in codes for row in decodeCityData(properties["contents"])):
                containers.append((bool(properties.get("locked")), bool(properties.get("sourceOwner")), name))
        for _locked, _owned, name in sorted(containers):
            owner = self.d.object(name, required=False)
            if owner and not self.d.call(owner, "getBoolProperty", "looted"):
                openContainer(self.d, name, forced=self.d.class_id == "Warrior")
                if sum(resources(self.d)[2][code] for code in codes) >= requirement.get("count", 1):
                    return
        stores = read(self.d, self.d.object("cityClock"), "storeDefinitions", {})
        for store_id, store in sorted(stores.items()):
            owner = next(
                (
                    name
                    for name, entry in self.data["config"].items()
                    if entry.get("class") in ACTOR_CLASSES and entry["properties"].get("sourceStore") == store_id
                ),
                None,
            )
            if not owner:
                continue
            for index, stock in enumerate(store.get("stock", [])):
                if stock["item"] not in codes or stock["price"] > self.d.gold():
                    continue
                sold_key = "plugin_cityStockSold_" + store_id + "_" + str(index)
                for _ in range(requirement.get("count", 1)):
                    if not stock.get("infinite") and self.d.number(sold_key) >= stock.get("stock", 0):
                        break
                    self.contact(owner)
                    self.d.choose(owner + "Dialog", "buyStore" + upperFirst(store_id.lower()) + str(index))
                    if sum(resources(self.d)[2][code] for code in codes) >= requirement.get("count", 1):
                        return
        for excursion in decodeCityData(
            self.d.call(self.d.object("cityClock"), "getStringProperty", "questDefinitions")
        )["excursions"]:
            for choice in excursion["choices"]:
                if any(row["item"] in codes for row in choice.get("items", [])):
                    self.accept(excursion["quest"])
                    self.conditions(choice.get("conditions", {}))
                    name = self.actorName(excursion["at"])
                    self.contact(name)
                    self.d.choose(name + "Dialog", "excursion" + upperFirst(excursion["id"]) + upperFirst(choice["id"]))
                    if sum(resources(self.d)[2][code] for code in codes) >= requirement.get("count", 1):
                        return
        for key, row in self.quests.items():
            if any(item["item"] in codes for item in row.get("acceptEffects", {}).get("items", [])):
                self.accept(key)
            for outcome in row["outcomes"]:
                if key in self.pending and outcome.get("terminal", True):
                    continue
                if any(item["item"] in codes for item in outcome.get("effects", {}).get("items", [])):
                    self.settle(key, outcome["id"])
                    if sum(resources(self.d)[2][code] for code in codes) >= requirement.get("count", 1):
                        return
        for name, entry in sorted(self.data["config"].items()):
            properties = entry.get("properties", {})
            if entry.get("class") not in ACTOR_CLASSES or not any(
                row["item"] in codes for row in decodeCityData(properties.get("sourceInventory", "[]"))
            ):
                continue
            if not self.d.object(name, required=False):
                continue
            nativeVictory(self.d, name)
            if sum(resources(self.d)[2][code] for code in codes) >= requirement.get("count", 1):
                return
        self.d.test.fail(("No natural authored acquisition supplied the required source item", requirement))

    def conditions(self, condition):
        self.bounded(condition)
        for key, expected in condition.get("questStages", {}).items():
            if expected == "active":
                self.accept(key)
            else:
                self.d.test.assertEqual("completed", expected, "Unknown authored quest-stage prerequisite")
                self.settle(key)
        for flag in condition.get("flags", []):
            if self.d.flag("plugin_cityFlag_" + flag):
                continue
            found = next(
                (
                    (key, outcome["id"])
                    for key, row in self.quests.items()
                    for outcome in row["outcomes"]
                    if outcome.get("effects", {}).get("flags", {}).get(flag)
                    and (key not in self.pending or not outcome.get("terminal", True))
                ),
                None,
            )
            if found:
                self.settle(*found)
            elif flag in {"tamokoDiscussed", "tamokoMove1", "tamokoMove2"}:
                self.tamokoMeetings()
                self.d.test.assertTrue(self.d.flag("plugin_cityFlag_" + flag))
            elif flag == "narlenWarning":
                self.narlenLookout(warn=True)
            else:
                document = decodeCityData(
                    self.d.call(self.d.object("cityClock"), "getStringProperty", "questDefinitions")
                )
                found_excursion = next(
                    (
                        (excursion, choice)
                        for excursion in document["excursions"]
                        for choice in excursion["choices"]
                        if choice.get("flags", {}).get(flag)
                    ),
                    None,
                )
                self.d.test.assertIsNotNone(found_excursion, ("No authored flag-producing choice", flag))
                excursion, choice = found_excursion
                self.accept(excursion["quest"])
                name = self.actorName(excursion["at"])
                self.contact(name)
                self.d.choose(name + "Dialog", "excursion" + upperFirst(excursion["id"]) + upperFirst(choice["id"]))
        for key, value in condition.get("history", {}).items():
            self.contact("cityStart")
            self.d.choose("cityStartDialog", "history" + upperFirst(key) + upperFirst(value))
        for selector in condition.get("talked", []):
            name = self.actorName([selector])
            self.contact(name)
            if self.d.call(self.d.object(name), "getBoolProperty", "plugin_cityPetrified"):
                self.item({"item": "SCRLPET"})
                self.contact(name)
                self.d.choose(name + "Dialog", "restoreStatue")
                self.d.test.assertFalse(self.d.call(self.d.object(name), "getBoolProperty", "plugin_cityPetrified"))
            if (
                name in SEVEN_SUNS_MERCHANT_LINEAGES
                and self.d.call(self.d.object(name), "getStringProperty", "sourceCreature") == "DOPMER"
            ):
                merchantPrerequisiteTalk(self.d, name)
            else:
                self.reply(name + "Dialog", "talk", reader=True)
        for requirement in condition.get("items", []):
            self.item(requirement)
        for area_id in condition.get("visitedAreas", []):
            travel(self.d, area_id)
        for selector in condition.get("kills", []):
            deaths = read(self.d, self.d.game_map, "plugin_cityDeaths", {})
            matches = sum(
                selectorMatches(
                    {
                        "sourceArea": row.get("area"),
                        "sourceCreature": row.get("creature"),
                        "label": row.get("label", ""),
                    },
                    selector,
                    "",
                )
                for row in deaths.values()
            )
            if selector.get("creature") == "WATCHM" and selector.get("area") == "AR0300" and not matches:
                self.narlenLookout(warn=False)
            for _ in range(max(0, selector.get("minimum", 1) - matches)):
                name = self.actorName([selector])
                nativeVictory(self.d, name)
        for area_id in condition.get("clearedAreas", []):
            travel(self.d, area_id)
            if area_id in ("AR0601", "AR0602"):
                merchantRevealForFloor(self.d, area_id)
            for name, entry in sorted(self.data["config"].items()):
                if entry.get("class") not in ACTOR_CLASSES or entry["properties"].get("sourceArea") != area_id:
                    continue
                actor = self.d.object(name, required=False)
                if actor and self.d.call(actor, "isAlive") and not self.d.call(actor, "isNpc"):
                    nativeVictory(self.d, name)
        for subcondition in condition.get("all", []):
            self.conditions(subcondition)
        if condition.get("any"):
            choices = condition["any"]
            ready = next(
                (
                    row
                    for row in choices
                    if row.get("flags") and all(self.d.flag("plugin_cityFlag_" + flag) for flag in row["flags"])
                ),
                None,
            )
            flag_choice = next((row for row in choices if row.get("flags")), None)
            self.conditions(ready or flag_choice or choices[0])
        for selector in condition.get("alive", []):
            self.d.test.assertTrue(self.d.call(self.d.object(self.actorName([selector])), "isAlive"))
        social = self.d.call(
            self.d.call(self.d.player, "getStats"), "getNumericProperty", "intelligence"
        ) + self.d.number("plugin_cityStanding")
        if social < condition.get("minSocial", -1000) and condition["minSocial"] <= 7:
            for key in ("quinnDagger", "ghorakSkull"):
                if key not in self.pending:
                    self.settle(key)
            social = self.d.call(
                self.d.call(self.d.player, "getStats"), "getNumericProperty", "intelligence"
            ) + self.d.number("plugin_cityStanding")
        if condition.get("guardKills") and not self.d.number("plugin_cityGuardKills"):
            nativeVictory(self.d, self.actorName([{"creature": "FLAM6", "area": "AR0130"}]))
            self.d.test.assertGreater(self.d.number("plugin_cityGuardKills"), 0)
        if condition.get("noGuardKills"):
            self.d.test.assertEqual(0, self.d.number("plugin_cityGuardKills"))
        if condition.get("thiefInParty"):
            party = [self.d.player] + [
                self.d.object(name) for name in read(self.d, self.d.object("cityClock"), "plugin_cityRoster", [])
            ]
            self.d.test.assertTrue(
                any(
                    self.d.call(self.d.call(actor, "getStats"), "getNumericProperty", "agility") >= 12
                    for actor in party
                )
            )
        self.d.test.assertGreaterEqual(
            self.d.call(self.d.player, "getNumericProperty", "level"), condition.get("minLevel", 0)
        )
        self.d.test.assertGreaterEqual(
            social, condition.get("minSocial", -1000), "Earned social standing is insufficient"
        )
        self.d.test.assertLessEqual(
            social, condition.get("maxSocial", 1000), "This route needs the ordinary reaction class"
        )
        self.d.test.assertGreaterEqual(self.d.number("plugin_cityReputation"), condition.get("minReputation", 1))
        self.d.test.assertLessEqual(self.d.number("plugin_cityReputation"), condition.get("maxReputation", 20))

    def settle(self, key, outcome_key=None):
        if state(self.d, key) == "completed":
            return
        self.bounded(key)
        goal = (key, outcome_key or "complete")
        self.d.test.assertNotIn(goal, self.pending_outcomes, ("Cyclic authored quest prerequisite", goal))
        already_pending = key in self.pending
        self.d.test.assertTrue(not already_pending or state(self.d, key) == "active", ("Cyclic quest acceptance", key))
        self.pending.add(key)
        self.pending_outcomes.add(goal)
        try:
            self.accept(key)
            row = self.quests[key]
            outcome = next(
                (entry for entry in row["outcomes"] if entry["id"] == (outcome_key or "complete")), row["outcomes"][0]
            )
            if outcome.get("conditions", {}).get("minTalks"):
                name = self.actorName(outcome.get("at", row["givers"]))
                self.contact(name)
                for _ in range(outcome["conditions"]["minTalks"]):
                    self.d.choose(name + "Dialog", "talk")
            if key == "sarevokFinale":
                finishTempleBattle(self.d)
                return TEMPLE_BOSS, outcome
            if key == "ducalPalace" and outcome.get("conditions", {}).get("palaceAssassinsDefeated"):
                palaceBattle(self.d)
                if not any(self.d.flag("plugin_cityFlag_" + flag) for flag in ("assassinsExposed", "eltanSafe")):
                    self.item({"item": "SCRL3F"})
            else:
                self.conditions(outcome.get("conditions", {}))
            if (key, outcome["id"]) in {("narlenRogueStone", "complete"), ("narlenLookout", "officerKilled")}:
                travel(self.d, "AR0153")
                names = [
                    name
                    for name, entry in self.data["config"].items()
                    if entry.get("class") in ACTOR_CLASSES
                    and entry["properties"].get("sourceCreature") == "NARLEN"
                    and entry["properties"].get("sourceArea") == "AR0153"
                ]
                self.d.test.assertEqual(1, len(names), "The source must identify one canonical guild Narlen")

                def returnedToGuild():
                    actor = self.d.object(names[0], required=False)
                    return (
                        actor is not None
                        and self.d.call(actor, "isAlive")
                        and self.d.call(actor, "getStringProperty", "sourceCreature") == "NARLEN"
                        and self.d.call(actor, "getStringProperty", "sourceArea") == "AR0153"
                    )

                self.d.navigateCoords(self.d.coords())
                self.d.waitTurns(25, returnedToGuild)
            if (
                key == "cythandriaDiary"
                and self.d.flag("plugin_cityFlag_tamokoMove2")
                and not self.d.flag("plugin_cityFlag_palaceCleared")
            ):
                self.settle("ducalPalace", "complete")
            name = self.actorName(outcome.get("at", row["givers"]))
            self.contact(name)
            before = resources(self.d)
            standing = self.d.number("plugin_cityStanding")
            action = "quest" + upperFirst(key) + upperFirst(outcome["id"])
            delivery_before = (
                eltanBodyHoldings(self.d, name) if key == "rescueEltan" and outcome["id"] == "complete" else None
            )
            carried = (
                eltanCarryItem(self.d, name, carried=False)
                if key == "rescueEltan" and outcome["id"] == "carry"
                else None
            )

            if key == "alatosTheft" and outcome["id"] == "complete":
                self.alatos_betrayal = captureAlatosBetrayal(self.d, self, outcome)
            if key == "tamokoMercy":
                choices = ("appealChoice", "notEnemy", "philosophy") if outcome["id"] == "complete" else ("threaten",)
                tamokoFinalNativeChoice(self.d, name, choices, outcome_key=outcome["id"])
            else:
                self.reply(name + "Dialog", action, quest=key)
            if key == "ducalPalace" and PALACE_WITNESSES[4] in self.d.case.branches:
                actor = self.d.object(name)
                self.d.check(
                    PALACE_WITNESSES[4],
                    self.d.call(actor, "isAlive")
                    and self.d.flag("plugin_cityFlag_palaceCleared")
                    and state(self.d, key) == "completed",
                    duke=self.d.call(actor, "getStringProperty", "sourceCreature"),
                    proofItem=before[2]["SCRL3F"],
                    assassinsExposed=self.d.flag("plugin_cityFlag_assassinsExposed"),
                    eltanSafe=self.d.flag("plugin_cityFlag_eltanSafe"),
                )
            if carried is not None:
                self.d.test.assertEqual(carried, eltanCarryItem(self.d, name, carried=True))
            if delivery_before is not None:
                self.d.test.assertEqual(
                    (delivery_before[0] - 1, delivery_before[1]),
                    eltanBodyHoldings(self.d, name),
                    "Eltan delivery must consume one actual body without stocking it at the harbor",
                )
            effects = outcome.get("effects", {})
            self.d.test.assertEqual(before[0] + effects.get("gold", 0), self.d.gold())
            self.d.test.assertEqual(before[1] + effects.get("xp", 0), resources(self.d)[1])
            self.d.test.assertEqual(standing + effects.get("standing", 0), self.d.number("plugin_cityStanding"))
            expected_stage = "completed" if outcome.get("terminal", True) and not row.get("repeatable") else "active"
            self.d.test.assertEqual(expected_stage, state(self.d, key))
            self.d.test.assertIn(
                "city" + upperFirst(key) + "Quest", self.d.questNames(completed=expected_stage == "completed")
            )
            return name, outcome
        finally:
            self.pending_outcomes.remove(goal)
            if not already_pending:
                self.pending.remove(key)


TAMOKO_JOURNAL_ENTRIES = (
    (
        27461,
        "cityTamokoWarningJournalQuest",
        "Tamoko's warning",
        "Tamoko suspects that Eltan's healer is worsening his illness.",
        "Find Tamoko near the Flaming Fist headquarters to hear the rest.",
    ),
    (
        27462,
        "cityTamokoRefusalJournalQuest",
        "Tamoko's rejected request",
        "You would not promise to let Sarevok live.",
        "Tamoko departed after you rejected her condition.",
    ),
    (
        27463,
        "cityTamokoInformedJournalQuest",
        "Tamoko's information",
        "You promised to try to spare Sarevok. Tamoko linked him to the assassins and the Iron Throne.",
        "Look for Slythe and Krystin in the Undercellar and Cythandria at the Iron Throne; she also revealed your shared Bhaal lineage.",
    ),
)


def tamokoJournalSnapshot(d):
    gui = d.enableIsolatedGui()
    panel = d.call(d.game, "createObject", "questPanel")
    d.test.assertEqual("CGameQuestPanel", d.call(panel, "getType"))
    text = d.call(panel, "getText", gui)
    d.test.assertIs(type(text), str)
    active = d.call(d.player, "getQuests")
    completed = d.call(d.player, "getCompletedQuests")
    source_ids = read(d, d.game_map, "plugin_cityCustodyJournal", [])
    observed = []
    for number, quest_id, description, objective, hint in TAMOKO_JOURNAL_ENTRIES:
        owned = [quest for quest in active if d.call(quest, "getTypeId") == quest_id]
        d.test.assertLessEqual(len(owned), 1, "A source journal entry must not be cloned")
        d.test.assertFalse(
            [quest for quest in completed if d.call(quest, "getTypeId") == quest_id],
            "Informational source entries must not become rewarded completed quests",
        )
        d.test.assertEqual(number in source_ids, bool(owned), "The private source journal and visible entry disagree")
        if owned:
            entry = owned[0]
            d.test.assertIs(
                d.call(entry, "isCompleted"), False, "Source information must remain an unrewarded active note"
            )
            d.test.assertEqual(number, d.call(entry, "getNumericProperty", "sourceJournalId"))
            d.test.assertEqual(92, d.call(entry, "getNumericProperty", "sourceJournalRawFlags"))
            d.test.assertEqual("TAMOKO", d.call(entry, "getStringProperty", "sourceDialogue"))
            d.test.assertEqual(description, d.call(entry, "getStringProperty", "description"))
            d.test.assertEqual(objective, d.call(entry, "getObjective"))
            d.test.assertEqual("No reward.", d.call(entry, "getReward"))
            d.test.assertEqual(hint, d.call(entry, "getHint"))
            d.test.assertEqual(1, d.call(entry, "getNumericProperty", "questJournalVersion"))
            d.test.assertEqual("baldursGate", d.call(entry, "getStringProperty", "questJournalOrigin"))
            d.test.assertFalse(d.call(entry, "getBoolProperty", "questJournalCompleted"))
            for field, expected in (("Objective", objective), ("Reward", "No reward."), ("Hint", hint)):
                d.test.assertEqual(expected, d.call(entry, "getStringProperty", "questJournal" + field))
            d.test.assertIn(description, text, "The native journal panel omitted its source entry")
            d.test.assertIn(objective, text)
            d.test.assertIn(hint, text)
            observed.append((number, quest_id, description, objective))
        else:
            d.test.assertNotIn(description, text, "The native journal panel retained an erased source entry")
    return tuple(observed)


def tamokoEarlyActor(d, name):
    registry = d.object("cityClock")
    bindings = [
        row
        for row in read(d, registry, "relocationDefinitions", [])
        if row["canonicalActorId"] == name and row["sourceCreature"] == "TAMOKO"
    ]
    d.test.assertEqual(1, len(bindings), "The early meeting needs one canonical source relocation owner")
    retained = d.call(registry, "getObjectProperty", "plugin_cityRelocationActor_" + bindings[0]["id"])
    d.test.assertIsNotNone(retained, "The same source actor must remain under its native relocation owner")
    placed = d.object(name, required=False)
    if placed is not None:
        d.test.assertEqual(retained, placed, "A same-name actor replaced the canonical Tamoko")
    d.test.assertEqual(name, d.call(retained, "getName"))
    d.test.assertEqual("TAMOKO", d.call(retained, "getStringProperty", "sourceCreature"))
    objects = d.call(d.game_map, "getObjects")
    sources = d.stringProperties(objects, "sourceCreature")
    living = [
        actor for actor, source in zip(objects, sources, strict=True) if source == "TAMOKO" and d.call(actor, "isAlive")
    ]
    d.test.assertEqual([placed] if placed is not None else [], living, "Unexpected extra living source Tamoko")
    return retained, placed is not None


def tamokoEarlySnapshot(d, name):
    actor, placed = tamokoEarlyActor(d, name)

    def itemNames(owner):
        items = d.call(owner, "getItems")
        names = d.stringProperties(items, "name")
        d.test.assertTrue(all(names))
        d.test.assertEqual(len(names), len(set(names)), "Dialogue cannot clone source inventory identities")
        return tuple(sorted(names))

    return {
        "name": d.call(actor, "getName"),
        "placed": placed,
        "area": d.call(actor, "getStringProperty", "sourceArea"),
        "alive": d.call(actor, "isAlive"),
        "hp": d.call(actor, "getHp"),
        "departed": d.call(actor, "getBoolProperty", "plugin_cityDeparted"),
        "actorItems": itemNames(actor),
        "actorEquipment": tuple(
            sorted((str(slot), d.call(item, "getName")) for slot, item in d.call(actor, "getEquipped").items() if item)
        ),
        "playerItems": itemNames(d.player),
        "gold": d.gold(),
        "exp": d.call(d.player, "getNumericProperty", "exp"),
        "journal": read(d, d.game_map, "plugin_cityCustodyJournal", []),
        "globals": read(d, d.game_map, "plugin_cityCustodyGlobals", {}),
        "cursor": read(d, d.game_map, "plugin_cityTamokoEarlyDialogue", {}),
        "move": d.number("plugin_cityTamokoMove"),
        "move1": d.flag("plugin_cityFlag_tamokoMove1"),
        "move2": d.flag("plugin_cityFlag_tamokoMove2"),
        "discussed": d.flag("plugin_cityFlag_tamokoDiscussed"),
        "firstChoice": d.string("plugin_cityTamokoFirstChoice"),
        "secondChoice": d.string("plugin_cityTamokoSecondChoice"),
        "eltanDiscussion": d.string("plugin_cityTamokoEltanDiscussion"),
        "eltanCarried": d.flag("plugin_cityFlag_eltanCarried"),
        "eltanSafe": d.flag("plugin_cityFlag_eltanSafe"),
        "diaryStage": state(d, "cythandriaDiary"),
        "activeQuests": tuple(sorted(d.questNames())),
        "completedQuests": tuple(sorted(d.questNames(completed=True))),
        "visibleJournal": tamokoJournalSnapshot(d),
    }


def tamokoEarlyNativeChoice(d, name, meeting, choices, terminal_state, *, checkpoint=None):
    d.test.assertIn(meeting, ("first", "second"))
    d.test.assertIn(terminal_state, (6, 7) if meeting == "first" else (12, 18, 19))
    action = "discussTamokoFirstMeeting" if meeting == "first" else "discussTamokoSecondMeeting"
    condition = "canTamokoFirstMeeting" if meeting == "first" else "canTamokoSecondMeeting"
    d.test.assertTrue(d.condition(name + "Dialog", condition), "The natural source meeting must be available")
    before = tamokoEarlySnapshot(d, name)
    d.test.assertTrue(before["alive"] and before["placed"] and not before["departed"])
    d.test.assertEqual("AR0800" if meeting == "first" else "AR1100", before["area"])
    if checkpoint:
        d.saveAndReload(checkpoint + "-before")
        d.test.assertEqual(before, tamokoEarlySnapshot(d, name), "The active early meeting changed across save/reload")
        d.test.assertTrue(d.condition(name + "Dialog", condition))
    witness = d.chooseUi(name + "Dialog", action, dialogue_choices=list(choices))
    d.test.assertEqual(list(choices), witness["selectedIds"])
    d.test.assertIs(type(witness["nativeOptionSeq"]), int)
    d.test.assertGreater(witness["nativeOptionSeq"], 0, "The actual native entry option trace is mandatory")
    readers = [row for row in witness["panels"] if row["kind"] == "nativeReader"]
    rescued = before["globals"].get("GLOBAL:RescuedEltan", int(before["eltanCarried"] or before["eltanSafe"]))
    if meeting == "second":
        d.test.assertIs(type(rescued), int)
        d.test.assertIn(rescued, (0, 1), "Unsupported source Eltan state cannot earn an automatic transition")
    d.test.assertEqual(1 if meeting == "first" else 2 + rescued, len(readers))
    d.test.assertTrue(all(row["title"] == "Tamoko" for row in readers))
    after = tamokoEarlySnapshot(d, name)
    for key in ("name", "alive", "hp", "departed", "actorItems", "actorEquipment", "playerItems", "gold", "exp"):
        d.test.assertEqual(before[key], after[key], ("Early dialogue changed identity or death-owned resources", key))
    expected_globals = dict(before["globals"])
    expected_globals["GLOBAL:TamokoMove"] = 1 if meeting == "first" else 2
    if meeting == "second":
        expected_globals["GLOBAL:RescuedEltan"] = rescued
    d.test.assertEqual(expected_globals, after["globals"], "The dialogue changed unrelated source globals")
    journal_id = 27461 if meeting == "first" else 27462 if terminal_state == 12 else 27463
    expected_journal = list(before["journal"])
    if journal_id not in expected_journal:
        expected_journal.append(journal_id)
    d.test.assertEqual(expected_journal, after["journal"], "The terminal needs its exact source journal entry once")
    d.test.assertEqual({}, after["cursor"])
    d.test.assertEqual(1 if meeting == "first" else 2, after["move"])
    d.test.assertTrue(after["move1"])
    d.test.assertEqual(meeting == "second", after["move2"])
    d.test.assertEqual(before["discussed"] if meeting == "first" else True, after["discussed"])
    if meeting == "first":
        d.test.assertEqual("sourceState" + str(terminal_state), after["firstChoice"])
        d.test.assertEqual(before["secondChoice"], after["secondChoice"])
    else:
        d.test.assertEqual(before["firstChoice"], after["firstChoice"])
        d.test.assertEqual("refuse" if terminal_state == 12 else "accept", after["secondChoice"])
        d.test.assertEqual("rescued" if rescued else "notRescued", after["eltanDiscussion"])
    informed = meeting == "second" and terminal_state in (18, 19)
    quest_id = "cityCythandriaDiaryQuest"
    expected_active = list(before["activeQuests"])
    journal_quest = next(row[1] for row in TAMOKO_JOURNAL_ENTRIES if row[0] == journal_id)
    if journal_quest not in expected_active:
        expected_active.append(journal_quest)
    if informed and before["diaryStage"] == "notStarted":
        d.test.assertNotIn(quest_id, expected_active + list(before["completedQuests"]))
        expected_active.append(quest_id)
    d.test.assertEqual(
        "active" if informed and before["diaryStage"] == "notStarted" else before["diaryStage"], after["diaryStage"]
    )
    d.test.assertEqual(tuple(sorted(expected_active)), after["activeQuests"])
    d.test.assertEqual(before["completedQuests"], after["completedQuests"])
    d.test.assertFalse(d.condition(name + "Dialog", condition))
    d.test.assertEqual(after, tamokoEarlySnapshot(d, name), "Repeated visibility checks replayed a source terminal")
    if checkpoint:
        d.saveAndReload(checkpoint + "-after")
        d.test.assertEqual(after, tamokoEarlySnapshot(d, name), "The settled source meeting changed across save/reload")
        d.test.assertFalse(d.condition(name + "Dialog", condition))
        d.test.assertEqual(after, tamokoEarlySnapshot(d, name))
    if meeting == "first" or not checkpoint:
        # Inspecting the actual journal after reload reattaches the GUI. Resume travel on
        # a fresh game so NPC dialogs cannot block a synchronous movement turn.
        d.saveAndReload((checkpoint or "city-tamoko-" + meeting) + "-travel")
        d.test.assertIsNone(d.call(d.game, "getGui"))
        d.test.assertEqual(after["journal"], read(d, d.game_map, "plugin_cityCustodyJournal", []))
        d.test.assertEqual(after["globals"], read(d, d.game_map, "plugin_cityCustodyGlobals", {}))
    return {
        "meeting": meeting,
        "choices": list(choices),
        "terminalState": terminal_state,
        "nativeOptionSeq": witness["nativeOptionSeq"],
        "sourceActor": after["name"],
        "sourceMove": after["globals"]["GLOBAL:TamokoMove"],
        "sourceEltanState": rescued if meeting == "second" else None,
        "sourceJournalId": journal_id,
        "informedLead": informed,
        "saveReload": bool(checkpoint),
    }


def tamokoEarlyTopology(
    d, *, identity, first_choices, first_terminal, second_choices, second_terminal, rescue_before_second=False
):
    start(d)
    planner = QuestRoute(d)
    planner.ensurePhase(7)
    receipts = []
    for meeting, area, choices, terminal in (
        ("first", "AR0800", first_choices, first_terminal),
        ("second", "AR1100", second_choices, second_terminal),
    ):
        if meeting == "second":
            if rescue_before_second:
                planner.settle("rescueEltan", "carry")
                d.test.assertEqual("active", state(d, "rescueEltan"))
                d.test.assertTrue(d.flag("plugin_cityFlag_eltanCarried"))
                carried = d.call(d.player, "getItems")
                d.test.assertIn("MISC55", d.stringProperties(carried, "plugin_citySourceItem"))
            else:
                d.test.assertFalse(d.flag("plugin_cityFlag_eltanCarried"))
                d.test.assertFalse(d.flag("plugin_cityFlag_eltanSafe"))
        name = planner.actorName([{"creature": "TAMOKO", "area": area}])
        planner.contact(name)
        receipts.append(
            tamokoEarlyNativeChoice(
                d, name, meeting, choices, terminal, checkpoint="city-tamoko-early-" + identity + "-" + meeting
            )
        )
    d.test.assertEqual(int(rescue_before_second), receipts[1]["sourceEltanState"])
    d.check("baldursGate.tamoko.early." + identity, True, sourceId="TAMOKO.DLG:early", meetings=receipts)


def tamokoQuestUiIds(quests):
    needed = {"tamokoMercy", "cythandriaDiary"}

    def conditionRows(condition):
        yield condition
        for key in ("all", "any"):
            for child in condition.get(key, []):
                yield from conditionRows(child)

    for _pass in range(len(quests) + 1):
        flags = {"tamokoMove1", "tamokoMove2", "tamokoDiscussed"}
        for row in quests:
            if row["id"] in needed:
                flags.update(key for key, value in row.get("acceptEffects", {}).get("flags", {}).items() if value)
                for outcome in row["outcomes"]:
                    flags.update(key for key, value in outcome.get("effects", {}).get("flags", {}).items() if value)
        previous = set(needed)
        for row in quests:
            conditions = [row.get("acceptConditions", {})] + [
                outcome.get("conditions", {}) for outcome in row["outcomes"]
            ]
            if any(
                flags.intersection(condition.get("flags", [])) or needed.intersection(condition.get("questStages", {}))
                for root in conditions
                for condition in conditionRows(root)
            ):
                needed.add(row["id"])
        if needed == previous:
            return frozenset(needed)
    raise AssertionError("Finite quest metadata did not reach its UI dependency fixed point")


def tamokoFinalScore(d):
    return d.call(d.call(d.player, "getStats"), "getNumericProperty", "intelligence") + d.number("plugin_cityStanding")


def tamokoFinalActor(d, name):
    registry = d.object("cityClock")
    bindings = [
        row
        for row in read(d, registry, "relocationDefinitions", [])
        if row["canonicalActorId"] == name and row["sourceCreature"] == "TAMOKO"
    ]
    d.test.assertEqual(1, len(bindings), "The route needs the actual canonical Tamoko relocation owner")
    retained = d.call(registry, "getObjectProperty", "plugin_cityRelocationActor_" + bindings[0]["id"])
    d.test.assertIsNotNone(retained, "The canonical actor must survive departure under its existing native owner")
    placed = d.object(name, required=False)
    if placed is not None:
        d.test.assertEqual(retained, placed, "A same-name actor cannot replace the source actor")
    d.test.assertEqual(name, d.call(retained, "getName"))
    d.test.assertEqual("TAMOKO", d.call(retained, "getStringProperty", "sourceCreature"))
    d.test.assertEqual("AR0123", d.call(retained, "getStringProperty", "sourceArea"))
    objects = d.call(d.game_map, "getObjects")
    sources = d.stringProperties(objects, "sourceCreature")
    live = [
        actor for actor, source in zip(objects, sources, strict=True) if source == "TAMOKO" and d.call(actor, "isAlive")
    ]
    d.test.assertEqual([placed] if placed is not None else [], live, "Unexpected extra living source Tamoko")
    return retained, placed is not None


def tamokoFinalSnapshot(d, name):
    actor, placed = tamokoFinalActor(d, name)

    def itemNames(owner):
        items = d.call(owner, "getItems")
        names = d.stringProperties(items, "name")
        d.test.assertTrue(all(names))
        d.test.assertEqual(len(names), len(set(names)), "Source inventory identities must not be cloned")
        return tuple(sorted(names))

    equipment = tuple(
        sorted(
            (str(slot), d.call(item, "getName"))
            for slot, item in d.call(actor, "getEquipped").items()
            if item is not None
        )
    )
    return {
        "name": d.call(actor, "getName"),
        "placed": placed,
        "alive": d.call(actor, "isAlive"),
        "hp": d.call(actor, "getHp"),
        "npc": d.call(actor, "isNpc"),
        "departed": d.call(actor, "getBoolProperty", "plugin_cityDeparted"),
        "actorItems": itemNames(actor),
        "actorEquipment": equipment,
        "playerItems": itemNames(d.player),
        "gold": d.gold(),
        "exp": d.call(d.player, "getNumericProperty", "exp"),
        "journal": read(d, d.game_map, "plugin_cityCustodyJournal", []),
        "globals": read(d, d.game_map, "plugin_cityCustodyGlobals", {}),
        "move": d.number("plugin_cityTamokoMove"),
        "stage": state(d, "tamokoMercy"),
        "spared": d.flag("plugin_cityFlag_tamokoSpared"),
        "fought": d.flag("plugin_cityFlag_tamokoFought"),
        "peaceOutcome": d.flag("plugin_cityOutcome_tamokoMercy_complete"),
        "fightOutcome": d.flag("plugin_cityOutcome_tamokoMercy_fight"),
        "activeQuests": tuple(sorted(d.questNames())),
        "completedQuests": tuple(sorted(d.questNames(completed=True))),
        "visibleJournal": tamokoJournalSnapshot(d),
    }


def tamokoFinalNativeChoice(d, name, choices, *, outcome_key, checkpoint=None):
    d.test.assertIn(outcome_key, ("complete", "fight"))
    d.test.assertEqual("active", state(d, "tamokoMercy"))
    d.test.assertTrue(d.condition(name + "Dialog", "canDiscussTamokoFinalMeeting"))
    before = tamokoFinalSnapshot(d, name)
    d.test.assertTrue(before["placed"] and before["alive"] and before["npc"])
    if checkpoint:
        d.saveAndReload(checkpoint + "-before")
        d.test.assertEqual(before, tamokoFinalSnapshot(d, name), "The active saved actor/quest changed before choice")
    score = tamokoFinalScore(d)
    if "philosophy" in choices:
        d.test.assertGreaterEqual(score, 7, "The authored route has not earned the philosophy option")
        d.test.assertEqual("complete" if score >= 12 else "fight", outcome_key)
        if outcome_key == "fight":
            d.test.assertLess(score, 12, "The observed score must remain in the middle band after reload")
    witness = d.chooseUi(name + "Dialog", "discussTamokoFinalMeeting", dialogue_choices=list(choices))
    d.test.assertEqual(list(choices), witness["selectedIds"])
    d.test.assertIs(type(witness["nativeOptionSeq"]), int)
    d.test.assertGreater(witness["nativeOptionSeq"], 0, "The real authored entry option trace is required")
    readers = [row for row in witness["panels"] if row["kind"] == "nativeReader"]
    d.test.assertEqual(1, len(readers))
    d.test.assertEqual("Tamoko", readers[0]["title"])
    if "philosophy" in choices and score < 12:
        d.test.assertIn("reasoning", readers[0]["body"])
    after = tamokoFinalSnapshot(d, name)
    for key in ("name", "alive", "hp", "actorItems", "actorEquipment", "playerItems", "gold", "exp"):
        d.test.assertEqual(before[key], after[key], ("Dialogue changed death-owned resources or actor identity", key))
    d.test.assertEqual("completed", after["stage"])
    d.test.assertIn("cityTamokoMercyQuest", d.questNames(completed=True))
    erased_ids = {row[1] for row in TAMOKO_JOURNAL_ENTRIES} | {"cityTamokoMercyQuest"}
    d.test.assertEqual(tuple(name for name in before["activeQuests"] if name not in erased_ids), after["activeQuests"])
    d.test.assertEqual(tuple(sorted((*before["completedQuests"], "cityTamokoMercyQuest"))), after["completedQuests"])
    d.test.assertEqual([entry for entry in before["journal"] if entry not in (27461, 27462, 27463)], after["journal"])
    globals_expected = dict(before["globals"])
    peaceful = outcome_key == "complete"
    if peaceful:
        globals_expected["GLOBAL:TamokoMove"] = 4
    d.test.assertEqual(globals_expected, after["globals"], "Terminal cleanup altered unrelated source globals")
    d.test.assertEqual(4 if peaceful else before["move"], after["move"])
    d.test.assertEqual(peaceful, after["spared"])
    d.test.assertEqual(not peaceful, after["fought"])
    d.test.assertEqual(peaceful, after["peaceOutcome"])
    d.test.assertEqual(not peaceful, after["fightOutcome"])
    d.test.assertEqual(not peaceful, after["placed"])
    d.test.assertEqual(peaceful, after["departed"])
    d.test.assertEqual(peaceful, after["npc"])
    d.test.assertFalse(d.condition(name + "Dialog", "canDiscussTamokoFinalMeeting"))
    d.test.assertEqual(after, tamokoFinalSnapshot(d, name), "Repeated visibility checks changed a terminal encounter")
    if checkpoint:
        d.saveAndReload(checkpoint + "-after")
        d.test.assertEqual(after, tamokoFinalSnapshot(d, name), "Saved terminal identity/effects changed or paid twice")
        d.test.assertFalse(d.condition(name + "Dialog", "canDiscussTamokoFinalMeeting"))
        d.test.assertEqual(after, tamokoFinalSnapshot(d, name))
    return {
        "social": score,
        "choices": list(choices),
        "nativeOptionSeq": witness["nativeOptionSeq"],
        "actor": after["name"],
        "outcome": outcome_key,
        "sourceJournalIdsPresentBefore": [number for number in (27461, 27462, 27463) if number in before["journal"]],
        "saveReload": bool(checkpoint),
    }


def tamokoFinalTopology(d, *, identity, choices, outcome_key, ordinary_reaction=False):
    start(d)
    planner = QuestRoute(d)
    if ordinary_reaction:
        planner.settle("scarDoppelgangers", "jhassoDead")
        d.test.assertEqual("completed", state(d, "scarDoppelgangers"))
    planner.accept("tamokoMercy")
    row = planner.quests["tamokoMercy"]
    outcome = next(entry for entry in row["outcomes"] if entry["id"] == outcome_key)
    planner.conditions(outcome.get("conditions", {}))
    name = planner.actorName(row["givers"])
    planner.contact(name)
    if ordinary_reaction:
        score = tamokoFinalScore(d)
        d.test.assertGreaterEqual(score, 7, "The actual composed reaction must expose philosophy")
        d.test.assertLess(score, 12, "The actual composed reaction must select the middle-reaction fight")
    receipt = tamokoFinalNativeChoice(d, name, choices, outcome_key=outcome_key, checkpoint="city-tamoko-" + identity)
    if outcome_key == "fight":
        nativeVictory(d, name)
    d.check("baldursGate.tamoko.final." + identity, True, **receipt)


def eltanCarryItem(d, name, *, carried):
    duke = d.object(name)
    d.test.assertEqual("DELTAN2", d.call(duke, "getStringProperty", "sourceCreature"))
    d.test.assertEqual(carried, d.flag("plugin_cityFlag_eltanCarried"))
    d.test.assertEqual((1, 0) if carried else (0, 1), eltanBodyHoldings(d, name))
    owner = d.player if carried else duke
    (item,) = [
        item
        for item in d.call(owner, "getItems")
        if d.call(item, "getStringProperty", "plugin_citySourceItem") == "MISC55"
    ]
    identity = d.call(item, "getName")
    d.test.assertTrue(identity)
    return identity


def eltanBodyHoldings(d, actor_name):
    return tuple(
        sum(
            max(1, d.call(item, "getNumericProperty", "plugin_cityQuantity"))
            for item in d.call(owner, "getItems")
            if d.call(item, "getStringProperty", "plugin_citySourceItem") == "MISC55"
        )
        for owner in (d.player, d.object(actor_name))
    )


def questRoute(d, key, outcome_key, *, item_first=False):
    if key == "voletaMaze":
        voletaApproach(d)
        voletaConversations(d, quest_only=True)
        return
    start(d)
    if key == "fentenShells":
        d.navigateTo("cityStart")
        d.choose("cityStartDialog", "historyBringAnkhegShells")
    planner = QuestRoute(d)
    planner.tamoko_refuse = key == "tamokoMercy" and outcome_key == "fight"
    row = planner.quests[key]
    outcome = next(entry for entry in row["outcomes"] if entry["id"] == outcome_key)
    if item_first:
        for requirement in outcome.get("conditions", {}).get("items", []):
            planner.item(requirement)
        d.test.assertEqual("notStarted", state(d, key))
    if key == "bherenCat" and outcome_key == "lowStanding":
        planner.settle("petrineRing", "catKilled")
    if key == "cordyrSirines" and outcome_key == "complete":
        planner.settle("petrineRing", "catKilled")
    name, result = planner.settle(key, outcome_key)
    if key == "tamokoMercy" and outcome_key == "fight":
        nativeVictory(d, name)
    betrayal = {}
    if key == "alatosTheft" and outcome_key == "complete":
        d.test.assertIsNotNone(planner.alatos_betrayal)
        betrayal = finishAlatosBetrayal(d, planner.alatos_betrayal)
    prefix = "baldursGate.quest." + key + "." + outcome_key
    before = resources(d)
    delivery_after = eltanBodyHoldings(d, name) if key == "rescueEltan" and outcome_key == "complete" else None
    carried = eltanCarryItem(d, name, carried=True) if key == "rescueEltan" and outcome_key == "carry" else None
    if key == "petrineRing":
        journal = cityJournalText(d, "cityPetrineRingQuest", completed=True)
        objective, hint, reward = journal
        if outcome_key == "complete":
            d.test.assertIn("returned", objective)
            d.test.assertIn("500 XP", reward)
        else:
            d.test.assertEqual("catKilled", outcome_key)
            d.test.assertIn("died", objective)
            d.test.assertIn("standing", reward)
        d.test.assertNotIn("upstairs", hint)
    d.saveAndReload("city-quest-" + key + "-" + outcome_key)
    if key == "petrineRing":
        d.test.assertEqual(journal, cityJournalText(d, "cityPetrineRingQuest", completed=True))
        d.test.assertEqual(before, resources(d))
    if key == "sarevokFinale":
        assertTempleVictory(d)
        d.test.assertEqual(before, resources(d))
    if carried is not None:
        d.test.assertEqual(carried, eltanCarryItem(d, name, carried=True), "Reload replaced the carried rescue item")
        d.test.assertEqual(before, resources(d))
    if delivery_after is not None:
        d.test.assertEqual(
            delivery_after, eltanBodyHoldings(d, name), "Reload must preserve consumed Eltan body ownership"
        )

    if betrayal:
        d.test.assertIsNone(d.object(betrayal["resarOpponent"], required=False))
        owned = alatosOwnedItems(d, d.player)
        for item_name, code, quantity in betrayal["resarSourcePossessions"]:
            d.test.assertIn(item_name, owned, "Resar loot did not survive native reload")
            d.test.assertEqual(code, d.call(owned[item_name], "getStringProperty", "plugin_citySourceItem"))
            d.test.assertEqual(quantity, d.call(owned[item_name], "getNumericProperty", "plugin_cityQuantity"))
    d.check(
        prefix,
        state(d, key) == ("completed" if result.get("terminal", True) and not row.get("repeatable") else "active"),
        sourceId="quest:" + key + ":" + outcome_key,
        itemBeforeAccept=item_first,
        **({"carriedItem": carried} if carried is not None else {}),
        **betrayal,
    )
    if not outcome.get("effects", {}).get("finale") and d.object(name, required=False):
        planner.contact(name)
    if not row.get("repeatable") and not outcome.get("effects", {}).get("finale") and d.object(name, required=False):
        d.test.assertFalse(d.condition(name + "Dialog", "canQuest" + upperFirst(key) + upperFirst(outcome_key)))
        repeat_action = "showInventory" if name == "cityAr0800ScriptActorTamoko" else "talk"
        d.choose(name + "Dialog", repeat_action)
        d.test.assertEqual(before, resources(d), "Returning after a quest reward paid twice")


def unknownPossessions(d):
    items = list(d.call(d.player, "getItems"))
    items.extend(item for item in d.call(d.player, "getEquipped").values() if item)
    return {d.call(item, "getName") for item in items if d.call(item, "getBoolProperty", "plugin_cityUnidentified")}


def prepareIdentification(d, planner):
    if unknownPossessions(d):
        return
    store_id = "STOCHEAP"
    config = documents()["config"]
    seller = next(
        name
        for name, entry in config.items()
        if entry.get("class") in ACTOR_CLASSES and entry.get("properties", {}).get("sourceStore") == store_id
    )
    store = read(d, d.object("cityClock"), "storeDefinitions", {})[store_id]
    index, row = next((index, row) for index, row in enumerate(store["stock"]) if row["item"] == "STAF25")
    d.test.assertTrue(store["flags"] & 1)
    d.test.assertFalse(row.get("flags", 0) & 1)
    d.test.assertFalse(row.get("infinite"))
    sold_key = "plugin_cityStockSold_" + store_id + "_" + str(index)
    sold = d.number(sold_key)
    d.test.assertLess(sold, row["stock"])
    planner.contact(seller)
    before = resources(d)
    d.test.assertGreaterEqual(before[0], row["price"])
    d.choose(seller + "Dialog", "buyStore" + upperFirst(store_id.lower()) + str(index))
    after = resources(d)
    expected = before[2].copy()
    expected[row["item"]] += max(1, row.get("quantity", 1))
    d.test.assertEqual((before[0] - row["price"], before[1], expected), after)
    d.test.assertEqual(sold + 1, d.number(sold_key))
    d.test.assertTrue(unknownPossessions(d), "The actual source purchase must supply an unknown possession")


def storeRequests(d, store_id, actor_name):
    """Choose every concrete row, distinguishing funded purchases from unchanged refusals."""
    from scripts.build_baldurs_gate_city_dialogs import storeDialogRows

    start(d)
    planner = QuestRoute(d)
    planner.contact(actor_name)
    store = read(d, d.object("cityClock"), "storeDefinitions", {})[store_id]
    rows = storeDialogRows(store_id, store)
    rows.sort(key=lambda row: not row["action"].startswith("identifyStore"))
    if any(row["action"].startswith("identifyStore") for row in rows):
        prepareIdentification(d, planner)
    for row in rows:
        planner.contact(actor_name)
        before = resources(d)
        before_intoxication = d.number("plugin_cityIntoxication")
        before_ticks = d.number("plugin_cityTicks")
        action = row["action"]
        before_unknown = unknownPossessions(d) if action.startswith("identifyStore") else set()
        before_identifications = d.number("plugin_cityIdentifications") if before_unknown else 0
        stock_index = (
            int(action.removeprefix("buyStore" + upperFirst(store_id.lower())))
            if action.startswith("buyStore")
            else None
        )
        before_sold = (
            d.number("plugin_cityStockSold_" + store_id + "_" + str(stock_index)) if stock_index is not None else 0
        )
        d.choose(actor_name + "Dialog", row["action"])
        after = resources(d)
        if action.startswith("buyStore"):
            index = stock_index
            stock = store["stock"][index]
            sold = d.number("plugin_cityStockSold_" + store_id + "_" + str(index))
            funded = before[0] >= stock["price"] and (stock.get("infinite") or before_sold < stock.get("stock", 0))
            expected = before[2].copy()
            if funded:
                expected[stock["item"]] += max(1, stock.get("quantity", 1))
            d.test.assertEqual(before[0] - (stock["price"] if funded else 0), after[0])
            d.test.assertEqual(expected, after[2])
            d.test.assertEqual(before_sold + int(bool(funded)), sold)
        elif action.startswith("identifyStore"):
            price = store.get("identify_price", 100)
            d.test.assertTrue(before_unknown)
            d.test.assertGreaterEqual(before[0], price)
            after_unknown = unknownPossessions(d)
            d.test.assertLess(after_unknown, before_unknown)
            d.test.assertEqual(1, len(before_unknown - after_unknown))
            d.test.assertEqual(before_identifications + 1, d.number("plugin_cityIdentifications"))
            d.test.assertEqual(before[0] - price, after[0])
            d.test.assertEqual(before[1:], after[1:])
        elif action.startswith("drinkStore"):
            index = int(action.removeprefix("drinkStore" + upperFirst(store_id.lower())))
            drink = store["drinks"][index]
            funded = before[0] >= drink["price"]
            d.test.assertEqual(before[0] - (drink["price"] if funded else 0), after[0])
            d.test.assertEqual(
                before_intoxication + (drink.get("strength", 0) if funded else 0), d.number("plugin_cityIntoxication")
            )
            d.test.assertEqual(before[2], after[2])
        elif action.startswith("restStore"):
            tier = int(action.removeprefix("restStore" + upperFirst(store_id.lower())))
            price = store["room_prices"][tier]
            funded = before[0] >= price
            d.test.assertEqual(before[0] - (price if funded else 0), after[0])
            d.test.assertEqual(before_ticks + (400 if funded else 0), d.number("plugin_cityTicks"))
            d.test.assertEqual(before[2], after[2])
        else:
            index = int(action.removeprefix("serviceStore" + upperFirst(store_id.lower())))
            price = store["cures"][index]["price"]
            d.test.assertIn(before[0] - after[0], [0, price], "A selected service charged an unauthored price")
            d.test.assertEqual(before[2], after[2])
        d.check(
            "baldursGate.store." + store_id + "." + action,
            True,
            action=action,
            goldBefore=before[0],
            goldAfter=after[0],
            selectedConcreteOption=True,
        )
    before = resources(d)
    d.saveAndReload("city-store-" + store_id)
    d.test.assertEqual(before, resources(d))


@lru_cache(maxsize=1)
def sevenSunsUiQuestIds():
    rows = {row["id"]: row for row in documents()["quests"]}
    dependencies, direct = {}, set()
    producers = defaultdict(set)
    for key, row in rows.items():
        for outcome in row["outcomes"]:
            for flag in outcome.get("effects", {}).get("flags", {}):
                producers[flag].add(key)

    def conditions(key, condition):
        dependencies[key].update(condition.get("questStages", {}))
        for flag in condition.get("flags", []):
            dependencies[key].update(producers.get(flag, ()))
        if set(condition.get("clearedAreas", ())) & {"AR0601", "AR0602"}:
            direct.add(key)
        for selector in condition.get("talked", []):
            if selector.get("creature") == "DOPMER" or (
                selector.get("label", "").casefold() == "merchant" and selector.get("area") in ("AR0601", "AR0602")
            ):
                direct.add(key)
        for name in ("all", "any"):
            for child in condition.get(name, []):
                conditions(key, child)

    for key, row in rows.items():
        dependencies[key] = set()
        if row.get("phase", 5) > 5:
            dependencies[key].add("eltanIronThrone")
        conditions(key, row.get("acceptConditions", {}))
        for outcome in row["outcomes"]:
            conditions(key, outcome.get("conditions", {}))
    while True:
        expanded = direct | {key for key, required in dependencies.items() if required & direct}
        if expanded == direct:
            return frozenset(direct)
        direct = expanded


def generatedQuestCases():
    result = []
    quests = documents()["quests"]
    ui_quests = tamokoQuestUiIds(quests) | sevenSunsUiQuestIds()
    for quest in quests:
        for outcome in quest["outcomes"]:
            condition = outcome.get("conditions", {})
            hero = "Sorcerer" if condition.get("minSocial", 0) >= 12 else "Warrior"
            prefix = "baldursGate.quest." + quest["id"] + "." + outcome["id"]
            result.append(
                RouteCase(
                    "baldurs-gate-quest-" + quest["id"] + "-" + outcome["id"],
                    MAP,
                    (MAP,),
                    (prefix, *PALACE_WITNESSES) if quest["id"] == "ducalPalace" else (prefix,),
                    partial(questRoute, key=quest["id"], outcome_key=outcome["id"]),
                    classes=(hero,),
                    race=(
                        "highlanderRace" if hero == "Warrior" else "wandererRace" if hero == "Assasin" else "humanRace"
                    ),
                    sources=SOURCES,
                    duration_seconds=1200,
                    isolated_gui=quest["id"] in ui_quests,
                )
            )
    return tuple(result)


def generatedStoreCases():
    from scripts.build_baldurs_gate_city_dialogs import storeDialogRows

    data = documents()
    stores = decodeCityData(data["config"]["cityClock"]["properties"]["storeDefinitions"])
    owners = {}
    for name, entry in data["config"].items():
        properties = entry.get("properties", {})
        if entry.get("class") in ACTOR_CLASSES and properties.get("sourceStore"):
            owners.setdefault(properties["sourceStore"], name)
    return tuple(
        RouteCase(
            "baldurs-gate-store-" + store_id,
            MAP,
            (MAP,),
            tuple(
                "baldursGate.store." + store_id + "." + row["action"]
                for row in storeDialogRows(store_id, stores[store_id])
            ),
            partial(storeRequests, store_id=store_id, actor_name=actor),
            classes=("Wayfarer",),
            sources=SOURCES,
            duration_seconds=1200,
        )
        for store_id, actor in sorted(owners.items())
        if storeDialogRows(store_id, stores[store_id])
    )


def companionState(d, names):
    result = {}
    for name in names:
        actor = d.object(name)
        backpack = sorted(d.call(item, "getName") for item in d.call(actor, "getItems"))
        equipped = {slot: d.call(item, "getName") for slot, item in d.call(actor, "getEquipped").items() if item}
        result[name] = (d.call(actor, "getHp"), backpack, equipped, d.call(actor, "getStringProperty", "affiliation"))
    return result


def eldothHistorySnapshot(d):
    name = "cityCampaignNpc16"
    clock = d.object("cityClock")
    actor = d.call(d.game_map, "getObjectByName", name)
    owned = d.call(clock, "getObjectProperty", "plugin_cityCompanion_" + name)
    d.test.assertEqual(actor, owned, "The roster must own the currently registered Eldoth")
    if actor:
        d.test.assertFalse(d.call(actor, "isPlayer"))
    return {
        "history": read(d, d.game_map, "plugin_cityHistory", {}),
        "frozen": d.flag("plugin_cityHistoryFrozen"),
        "joined": d.flag("plugin_cityFlag_eldothJoined"),
        "roster": read(d, clock, "plugin_cityRoster", []),
        "spawned": read(d, clock, "plugin_citySpawnedActors", []),
        "allies": d.string("plugin_cityCompanionNames"),
        "resources": resources(d),
        "actor": companionState(d, (name,)) if actor else None,
    }


def companionsRoute(d):
    from tests.gameplay_branch_driver import readNewNativeTrace

    start(d)
    planner = QuestRoute(d)
    planner.contact("cityStart")
    d.saveAndReload("city-before-eldoth-history")
    d.choose("cityStartDialog", "historyEldothJoined")
    eldoth = d.call(d.game_map, "getObjectByName", "cityCampaignNpc16")
    d.test.assertIsNotNone(eldoth)
    before = eldothHistorySnapshot(d)
    d.test.assertEqual("joined", before["history"]["eldoth"])
    d.test.assertTrue(before["joined"])
    d.test.assertFalse(before["frozen"])
    d.choose("cityStartDialog", "historyEldothJoined")
    d.test.assertEqual(before, eldothHistorySnapshot(d))
    d.test.assertEqual(eldoth, d.call(d.game_map, "getObjectByName", "cityCampaignNpc16"))
    d.test.assertEqual(1, before["roster"].count("cityCampaignNpc16"))
    d.test.assertEqual(1, before["spawned"].count("cityCampaignNpc16"))
    d.saveAndReload("city-after-eldoth-history-repeat")
    d.test.assertEqual(before, eldothHistorySnapshot(d))
    d.check("baldursGate.history.eldothJoinedRepeat", True, sourceId="BALDUR.GAM#npc16")
    d.choose("cityStartDialog", "encounterQuayle")
    for name in ("cityCampaignNpc13", "cityCampaignNpc19"):
        planner.contact(name)
        d.choose(name + "Dialog", "recruit")
    planner.contact("cityStart")
    for _ in range(24):
        minute = (480 + d.number("plugin_cityTicks") * 6 // 5) % 1440
        if 1290 <= minute < 1440:
            break
        d.choose("cityStartDialog", "waitHour")
    else:
        d.test.fail("Authored waiting did not reach Alora's source night window")
    planner.contact("cityCampaignNpc1")
    for _ in range(3):
        d.choose("cityCampaignNpc1Dialog", "talk")
    d.choose("cityCampaignNpc1Dialog", "helpAloraLookout")
    d.choose("cityCampaignNpc1Dialog", "recruit")
    planner.contact("cityCampaignNpc15")
    d.choose("cityCampaignNpc15Dialog", "recruit")
    names = ("cityCampaignNpc16", "cityCampaignNpc13", "cityCampaignNpc19", "cityCampaignNpc1", "cityCampaignNpc15")
    roster = read(d, d.object("cityClock"), "plugin_cityRoster", [])
    d.test.assertEqual(set(names), set(roster))
    d.test.assertEqual(set(names), set(d.string("plugin_cityCompanionNames").split(",")))
    for name in names:
        actor = d.object(name)
        d.test.assertFalse(d.call(actor, "isPlayer"))
        d.test.assertFalse(d.call(actor, "isNpc"))
        d.test.assertTrue(d.call(actor, "getBoolProperty", "alwaysSimulate"))
    before = companionState(d, names)
    d.saveAndReload("city-five-actual-companions")
    d.test.assertEqual(before, companionState(d, names))
    travel(d, "AR0800")
    for name in names:
        d.test.assertEqual(d.coords()[2], d.coords(d.object(name))[2])
        d.test.assertEqual(
            d.string("activeSimulationRegion"), d.call(d.object(name), "getStringProperty", "simulationRegion")
        )
    d.check(
        "baldursGate.companions.fiveAndReload",
        True,
        sourceIds=tuple("BALDUR.GAM#npc" + name.removeprefix("cityCampaignNpc") for name in names),
    )
    planner.contact("cityCampaignNpc19")
    d.choose("cityCampaignNpc19Dialog", "dismiss")
    d.test.assertNotIn("cityCampaignNpc19", read(d, d.object("cityClock"), "plugin_cityRoster", []))
    d.choose("cityCampaignNpc19Dialog", "recruit")
    d.check(
        "baldursGate.companions.dismissAndReturn",
        "cityCampaignNpc19" in read(d, d.object("cityClock"), "plugin_cityRoster", []),
    )
    travel(d, "AR0224")
    target = next(
        (
            name
            for name, entry in sorted(documents()["config"].items())
            if entry.get("class") in ACTOR_CLASSES
            and entry["properties"].get("sourceArea") == "AR0224"
            and entry["properties"].get("affiliation") == "cityHostile"
            and d.object(name, required=False)
        ),
        None,
    )
    d.test.assertIsNotNone(target, "The native companion route requires an actual authored sewer foe")
    d.assertNativeCombatOutcomes()
    after_seq = d._combat_trace_seq
    nativeVictory(d, target)
    records = readNewNativeTrace(d.trace_path, {}, after_seq)
    actions = [
        record
        for record in records
        if record.get("event") == "combat_ally_acted" and record.get("actor", {}).get("name") in names
    ]
    d.check("baldursGate.companions.nativeCombat", bool(actions), allyActions=actions)


def skieRefusal(d):
    start(d)
    planner = QuestRoute(d)
    planner.contact("cityStart")
    d.choose("cityStartDialog", "historyEldothAbsent")
    before = eldothHistorySnapshot(d)
    d.test.assertEqual("absent", before["history"]["eldoth"])
    d.test.assertFalse(before["frozen"])
    d.test.assertFalse(before["joined"])
    d.test.assertIsNone(before["actor"])
    d.choose("cityStartDialog", "historyEldothJoined")
    d.test.assertEqual(before, eldothHistorySnapshot(d))
    d.check("baldursGate.history.eldothAbsentRefusesJoin", True, sourceId="BALDUR.GAM#npc16")
    d.choose("cityStartDialog", "finishHistoryChoices")
    d.test.assertTrue(d.flag("plugin_cityHistoryFrozen"))
    before = eldothHistorySnapshot(d)
    d.choose("cityStartDialog", "historyEldothJoined")
    d.test.assertEqual(before, eldothHistorySnapshot(d))
    d.saveAndReload("city-after-eldoth-history-refusals")
    d.test.assertEqual(before, eldothHistorySnapshot(d))
    d.check("baldursGate.history.eldothFrozenRefusesJoin", True, sourceId="BALDUR.GAM#npc16")
    planner.contact("cityCampaignNpc15")
    before_crimes = d.number("plugin_cityCrimes")
    d.choose("cityCampaignNpc15Dialog", "recruit")
    d.check(
        "baldursGate.companions.skieWithoutEldoth",
        d.call(d.object("cityCampaignNpc15"), "getBoolProperty", "plugin_cityLeftForever")
        and d.number("plugin_cityCrimes") == before_crimes + 1
        and "cityCampaignNpc15" not in read(d, d.object("cityClock"), "plugin_cityRoster", []),
    )


def excursionRoute(d, key, choice_key, *, check_shortfall=False):
    start(d)
    planner = QuestRoute(d)
    document = read(d, d.object("cityClock"), "questDefinitions", {})
    excursion = next(entry for entry in document["excursions"] if entry["id"] == key)
    d.test.assertEqual(next(row for row in CITY_EXCURSIONS if row["id"] == key), excursion)
    choice = next(entry for entry in excursion["choices"] if entry["id"] == choice_key)
    quest = excursion["quest"]
    accepted = planner.accept(quest)
    d.test.assertIsNotNone(accepted, "The quest must start through its presented offer")
    name = planner.actorName(excursion["at"])
    planner.contact(name)
    dialog = name + "Dialog"
    condition = "canExcursion" + upperFirst(key)
    d.test.assertTrue(d.condition(dialog, condition))
    agility = d.call(d.call(d.player, "getStats"), "getNumericProperty", "agility")
    d.test.assertGreaterEqual(agility, choice.get("conditions", {}).get("minAgility", 0))
    origin, ticks = d.coords(), d.number("plugin_cityTicks")
    standing, reputation = d.number("plugin_cityStanding"), d.number("plugin_cityReputation")
    gold, xp, items = resources(d)
    bag, equipment = custodyInventory(d, d.player)
    pending = choice.get("pending", False)
    delta = choice.get("crime", 0)
    expected_flags = {
        flag: d.flag("plugin_cityFlag_" + flag) for row in excursion["choices"] for flag in row.get("flags", {})
    }
    expected_flags.update(choice.get("flags", {}))
    rewards = Counter()
    for item in choice.get("items", []):
        quantity, flags = sourceQuantity(item), item.get("flags", 0)
        items[item["item"]] += quantity
        rewards[(sourceItemId(item["item"]), item["item"], quantity, flags, bool(flags & 4))] += 1

    def choose():
        return d.chooseUi(
            dialog,
            "excursion" + upperFirst(key) + upperFirst(choice_key),
            reader_title=excursion["title"],
            reader_lines=choice["text"].splitlines(),
        )

    def verify():
        d.test.assertEqual(origin, d.coords())
        d.test.assertEqual(ticks + (0 if pending else excursion["hours"] * 50), d.number("plugin_cityTicks"))
        d.test.assertEqual(standing + delta, d.number("plugin_cityStanding"))
        d.test.assertEqual(max(1, min(20, reputation + delta)), d.number("plugin_cityReputation"))
        d.test.assertEqual(not pending, d.flag("plugin_cityExcursion_" + key))
        d.test.assertEqual("" if pending else choice_key, d.string("plugin_cityExcursionChoice_" + key))
        d.test.assertEqual(pending, d.condition(dialog, condition))
        for flag, value in expected_flags.items():
            d.test.assertEqual(value, d.flag("plugin_cityFlag_" + flag), flag)
        d.test.assertEqual("active", state(d, quest), "The excursion cannot complete the city turn-in")
        journal_id = "city" + upperFirst(quest) + "Quest"
        d.test.assertEqual(1, d.questNames().count(journal_id))
        d.test.assertNotIn(journal_id, d.questNames(completed=True))
        d.test.assertEqual((gold, xp, items), resources(d))
        carried, worn = custodyInventory(d, d.player)
        d.test.assertEqual(equipment, worn)
        d.test.assertEqual(bag, {name: carried.get(name) for name in bag})
        added = sorted(carried.keys() - bag.keys())
        owned = itemInstances(d, d.player)
        actual = Counter(
            (
                *carried[item_id],
                d.call(owned[item_id], "getNumericProperty", "plugin_citySourceFlags"),
                d.call(owned[item_id], "getBoolProperty", "plugin_cityStolen"),
            )
            for item_id in added
        )
        d.test.assertEqual(rewards, actual)
        return added

    if check_shortfall:
        d.test.assertEqual(("algernon", "later"), (key, choice_key))
        steal = next(row for row in excursion["choices"] if row["id"] == "steal")
        threshold = steal["conditions"]["minAgility"]
        d.test.assertEqual(threshold - 1, agility)
        gui = d.enableIsolatedGui()
        refused = d.chooseUi(dialog, "excursionAlgernonSteal", immediate=True)
        history = json.loads(d.call(gui, "getUiHistory"))
        d.test.assertEqual("You cannot carry out that plan with your present skills.", history[-1])
        d.check(
            "baldursGate.excursion.algernon.insufficientAgility",
            verify() == [],
            nativeReply=refused,
            agility=agility,
            requiredAgility=threshold,
        )
    replies = [choose()]
    received = verify()
    d.saveAndReload("city-explicit-excursion-" + key + "-" + choice_key)
    if pending:
        d.test.assertEqual(received, verify())
        replies.append(choose())
    d.check(
        "baldursGate.excursion." + key + "." + choice_key,
        received == verify(),
        acceptance=accepted,
        nativeReaders=replies,
        received=received,
        scope="Authored outside-city narrative choice. No outside native combat claim.",
    )


def ducalCaptive(d, *, freed):
    from tests.gameplay_branch_driver import readNewNativeTrace

    start(d)
    d.navigateTo("cityStart")
    history = "historyCloakwoodWorkers" + ("Freed" if freed else "Held")
    initial = resources(d)
    d.choose("cityStartDialog", history)
    d.test.assertEqual(initial, resources(d))
    d.choose("cityStartDialog", "finishHistoryChoices")
    planner = QuestRoute(d)
    for index, word in ((1, "One"), (2, "Two")):
        switch = "cityPalaceSwitch" + str(index)
        planner.contact(switch)
        d.choose(switch + "Dialog", "pressPalaceSwitch" + word)
    travel(d, "AR0111")
    d.test.assertEqual("AR0111", currentArea(d))
    name = "cityAr0111Actor4"
    chest_name = "cityAr0111Container1"
    chest_dialog = chest_name + "Dialog"
    planner.contact(chest_name)
    chest = d.object(chest_name)
    d.test.assertEqual(100, d.call(chest, "getNumericProperty", "sourceLockDifficulty"))
    d.test.assertTrue(d.call(chest, "getBoolProperty", "forbidPicking"))
    d.test.assertTrue(d.flag("plugin_cityDucalCaptiveSettled"))
    before_chest = resources(d)
    source_contents = read(d, chest, "contents", [])
    d.test.assertEqual(9560, next(sourceQuantity(row) for row in source_contents if row["item"] == "MISC07"))
    method, stat, threshold = ("unlock", "agility", "lockAgility") if freed else ("force", "strength", "forceStrength")
    ability = d.call(d.call(d.player, "getStats"), "getNumericProperty", stat)
    d.test.assertGreaterEqual(ability, d.call(chest, "getNumericProperty", threshold))
    d.test.assertTrue(d.call(chest, "getBoolProperty", "forbidForcing"))
    d.test.assertFalse(d.condition(chest_dialog, "canUnlock" if freed else "canForce"))
    for action in (method, "open"):
        d.choose(chest_dialog, action)
    d.test.assertTrue(d.call(chest, "getBoolProperty", "locked"))
    d.test.assertEqual(before_chest, resources(d))
    d.saveAndReload("city-palace-mine-history")
    restored_chest = d.object(chest_name)
    d.test.assertEqual(before_chest, resources(d))
    d.test.assertTrue(d.call(restored_chest, "getBoolProperty", "locked"))
    d.test.assertFalse(d.call(restored_chest, "getBoolProperty", "looted"))
    d.test.assertEqual(source_contents, read(d, restored_chest, "contents", []))
    d.check(
        "baldursGate.palace.originalLockPickingRefused" if freed else "baldursGate.palace.originalLockBashingRefused",
        True,
        sourceId="AR0111#container1",
        stat=stat,
        ability=ability,
        goldDelta=0,
    )
    expected_history = "freed" if freed else "held"
    d.test.assertEqual(expected_history, read(d, d.game_map, "plugin_cityHistory", {})["cloakwoodWorkers"])
    actor = d.object(name, required=False)
    if freed:
        d.test.assertIsNone(actor)
        d.test.assertNotIn(name, read(d, d.game_map, "plugin_cityDeaths", {}))
        d.check("baldursGate.palace.captiveFreed", True, actor=name, history=expected_history)
        return
    d.test.assertIsNotNone(actor)
    planner.contact(name)
    dialog_id = name + "Dialog"
    d.test.assertTrue(d.condition(dialog_id, "canSpeakDucalCaptive"))
    d.test.assertFalse(d.condition(dialog_id, "canSpeakCharmedDucalCaptive"))
    before = resources(d), d.questNames(), d.questNames(completed=True), d.coords(actor)
    gui = d.enableIsolatedGui()
    for reply, terminal in ((0, "WORK"), (1, "FREE")):
        dialog = d.call(d.game, "createObject", dialog_id)
        handler = d.call(d.game, "getGuiHandler")
        d.assertNativeCombatOutcomes()
        after = d._combat_trace_seq
        panel = d.call(handler, "openDialog", dialog)
        d.test.assertEqual(panel, d.nativePanel("CGameDialogPanel"))
        for key in (1, reply + 1, 1):
            d.call(panel, "keyboardEvent", gui, 768, ord(str(key)))
            d.pump()
        d.test.assertIsNone(d.call(panel, "getParent"))
        choices = [
            row
            for row in readNewNativeTrace(d.trace_path, {}, after)
            if row.get("event") == "dialog_option_selected" and row.get("dialog", {}).get("typeId") == dialog_id
        ]
        d.test.assertEqual(
            [("ENTRY", 0, "FORGE"), ("FORGE", reply, terminal), (terminal, 0, "EXIT")],
            [(row["stateId"], row["optionNumber"], row["nextStateId"]) for row in choices],
        )
        d.test.assertEqual(
            before, (resources(d), d.questNames(), d.questNames(completed=True), d.coords(d.object(name)))
        )
    d.saveAndReload("city-palace-captive-both-replies")
    d.test.assertEqual(before, (resources(d), d.questNames(), d.questNames(completed=True), d.coords(d.object(name))))
    d.test.assertNotIn(name, read(d, d.game_map, "plugin_cityDeaths", {}))
    d.check("baldursGate.palace.captiveReplies", True, actor=name, states=["WORK", "FREE"], history=expected_history)


def pressPalaceSwitches(d, planner):
    for index in (1, 2):
        planner.contact("cityPalaceSwitch" + str(index))
        d.choose("cityPalaceSwitch" + str(index) + "Dialog", "pressPalaceSwitch" + ("One" if index == 1 else "Two"))
    d.test.assertTrue(d.flag("plugin_cityFlag_palaceCourtyardOpen"))


def checkDoorState(d, name, source, opened):
    door = d.object(name)
    d.test.assertEqual(source, d.call(door, "getStringProperty", "sourceDoor"))
    d.test.assertIs(opened, d.call(door, "getBoolProperty", "open"))
    animation = "maps/baldursGate/images/interactions/" + ("openDoor" if opened else "closedDoor")
    d.test.assertEqual(animation, d.call(door, "getStringProperty", "animation"))
    d.test.assertTrue(d.call(door, "getBoolProperty", "canStep"))


def cityDoorUi(d, *, basement):
    start(d)
    planner = QuestRoute(d)
    if basement:
        pressPalaceSwitches(d, planner)
    name, source = ("cityAr0111Door1", "AR0111#door1") if basement else ("cityAr0200Door12", "AR0200#door12")
    planner.contact(name)
    owner = d.object(name)
    dialog = name + "Dialog"
    d.test.assertEqual(basement, d.call(owner, "getBoolProperty", "locked"))
    d.test.assertEqual(basement, d.call(owner, "getBoolProperty", "forbidClosing"))
    checkDoorState(d, name, source, False)
    initial = resources(d)
    selected = []

    def choose(action):
        selected.append(d.chooseUi(dialog, action, dialogue_choices=(), dialogue_dialog_ids=()))

    if basement:
        choose("open")
        checkDoorState(d, name, source, False)
        d.test.assertTrue(d.call(owner, "getBoolProperty", "locked"))
        d.test.assertTrue(d.condition(dialog, "canUnlock"))
        choose("unlock")
        d.test.assertFalse(d.call(owner, "getBoolProperty", "locked"))
    choose("open")
    checkDoorState(d, name, source, True)
    d.saveAndReload("city-door-open-" + name)
    checkDoorState(d, name, source, True)
    choose("close")
    checkDoorState(d, name, source, basement)
    d.saveAndReload("city-door-close-attempt-" + name)
    checkDoorState(d, name, source, basement)
    d.test.assertFalse(d.call(d.object(name), "getBoolProperty", "locked"))
    d.test.assertEqual(initial, resources(d))
    branch = "baldursGate.doors." + ("palaceLockedOneWay" if basement else "northWardUi")
    d.check(branch, True, sourceId=source, selections=selected, openAfterClose=basement)


def palaceAndTrap(d):
    start(d)
    planner = QuestRoute(d)
    pressPalaceSwitches(d, planner)
    travel(d, "AR0108")
    d.check("baldursGate.palace.twoSwitches", currentArea(d) == "AR0108")
    captive = "cityAr0111Actor4"
    dialog = captive + "Dialog"
    d.test.assertFalse(d.condition(dialog, "canSpeakDucalCaptive"))
    planner.contact(captive)
    d.test.assertEqual("AR0111", currentArea(d))
    d.test.assertEqual((141, 52, 1), d.coords(d.object(captive)))
    d.test.assertTrue(d.condition(dialog, "canSpeakDucalCaptive"))
    d.test.assertFalse(d.condition(dialog, "canSpeakCharmedDucalCaptive"))
    d.test.assertEqual("FORGE", d.select(dialog, "ENTRY", 0)["nextStateId"])
    d.test.assertEqual("FREE", d.select(dialog, "FORGE", 1)["nextStateId"])
    d.select(dialog, "FREE", 0)
    chest_name = "cityAr0111Container1"
    planner.contact(chest_name)
    chest = d.object(chest_name)
    d.test.assertEqual((131, 63, 1), d.coords(chest))
    d.test.assertEqual(100, d.call(chest, "getNumericProperty", "sourceLockDifficulty"))
    d.check(
        "baldursGate.palace.captiveAndChest",
        d.call(chest, "getBoolProperty", "forbidPicking") and d.call(chest, "getBoolProperty", "forbidForcing"),
        dialogue="FORGE",
        reply="FREE",
    )
    door_name = "cityAr0200Door12"
    planner.contact(door_name)
    dialog = door_name + "Dialog"
    checkDoorState(d, door_name, "AR0200#door12", False)
    if d.condition(dialog, "canUnlock"):
        d.choose(dialog, "unlock")
    d.choose(dialog, "open")
    checkDoorState(d, door_name, "AR0200#door12", True)
    d.saveAndReload("city-open-north-ward-door")
    checkDoorState(d, door_name, "AR0200#door12", True)
    d.choose(dialog, "close")
    checkDoorState(d, door_name, "AR0200#door12", False)
    d.check("baldursGate.doors.openAndClose", True, sourceDoor="AR0200#door12", restoredOpenState=True)
    planner.contact("cityAr0803Container1")
    d.test.assertTrue(d.condition("cityAr0803Container1Dialog", "canDisarm"))
    hp = d.call(d.player, "getHp")
    d.choose("cityAr0803Container1Dialog", "disarm")
    openContainer(d, "cityAr0803Container1")
    d.check(
        "baldursGate.traps.disarmed",
        d.call(d.player, "getHp") == hp
        and d.call(d.object("cityAr0803Container1"), "getBoolProperty", "plugin_cityDisarmed"),
    )


def refusedQuestAndReturn(d):
    start(d)
    planner = QuestRoute(d)
    name = planner.actorName(planner.quests["petrineRing"]["givers"])
    planner.contact(name)
    states = d._dialogStates(name + "Dialog")
    option = next(
        value["properties"]
        for value in states["ENTRY"]["options"]
        if not value["properties"].get("action") and value["properties"].get("nextStateId") == "EXIT"
    )
    before = resources(d)
    d.choose(name + "Dialog", "", option_number=option["number"], state_id="ENTRY")
    d.test.assertEqual("notStarted", state(d, "petrineRing"))
    d.test.assertEqual(before, resources(d))
    travel(d, "AR0800")
    planner.settle("petrineRing", "complete")
    d.check("baldursGate.quest.petrineRing.refusalAndReturn", state(d, "petrineRing") == "completed")


AUDIENCE_PURCHASES = (
    ("cityAr0803Actor1", (0, 3, 3)),
    ("cityAr0810Actor1", (2, 2, 3, 3)),
)


def templeAudienceShortfall(d):
    start(d)
    d.enableIsolatedGui()
    planner = QuestRoute(d)
    gold, experience, items = resources(d)
    stores = read(d, d.object("cityClock"), "storeDefinitions", {})
    sales = {}
    for owner, purchases in AUDIENCE_PURCHASES:
        planner.contact(owner)
        store = d.call(d.object(owner), "getStringProperty", "sourceStore")
        for index in purchases:
            row = stores[store]["stock"][index]
            key = f"plugin_cityStockSold_{store}_{index}"
            sold = d.number(key)
            action = "buyStore" + upperFirst(store.lower()) + str(index)
            d.chooseUi(owner + "Dialog", action, immediate=True, page="stock0")
            gold -= row["price"]
            items[row["item"]] += row.get("quantity", 1)
            sales[key] = sold + 1
            d.test.assertEqual(gold, d.gold())
            d.test.assertEqual(sold + 1, d.number(key))
    d.test.assertEqual(49, gold)
    priestess = planner.actorName([{"creature": "PUMBERL", "area": "AR0609"}])
    expected = (gold, experience, items)

    def unpaid():
        d.test.assertEqual(expected, resources(d))
        d.test.assertEqual(sales, {key: d.number(key) for key in sales})
        d.test.assertFalse(d.flag("plugin_cityFlag_jalanthaSummoned"))
        d.test.assertIsNone(d.object("cityAr0609ScriptActorJalant", required=False))

    replies = []
    for attempt in range(2):
        if attempt:
            d.saveAndReload("city-temple-unpaid")
            unpaid()
        gui = d.enableIsolatedGui()
        planner.contact(priestess)
        unpaid()
        replies.append(d.chooseUi(priestess + "Dialog", "requestJalanthaAudience", immediate=True))
        history = json.loads(d.call(gui, "getUiHistory"))
        d.test.assertEqual("The priestess asks for 50 gold before granting an audience.", history[-1])
        unpaid()
    d.check("baldursGate.temple.audienceShortfall", True, gold=gold, stock=sales, nativeReplies=replies)


def templeUtilities(d):
    start(d)
    planner = QuestRoute(d)
    priestess = planner.actorName([{"creature": "PUMBERL", "area": "AR0609"}])
    planner.contact(priestess)
    before = d.gold()
    d.choose(priestess + "Dialog", "requestJalanthaAudience")
    d.test.assertEqual(before - 50, d.gold())
    d.test.assertTrue(d.flag("plugin_cityFlag_jalanthaSummoned"))
    jalantha = planner.actorName([{"label": "Jalantha Mistmyr", "area": "AR0609"}])
    d.test.assertIsNotNone(d.object(jalantha))
    d.choose(priestess + "Dialog", "requestJalanthaAudience")
    d.test.assertEqual(before - 50, d.gold(), "A repeated audience charged twice")
    d.check("baldursGate.temple.audience", True, actor=jalantha, goldPaid=50)
    owner = next(
        name
        for name, resource in documents()["config"].items()
        if resource.get("class") in ACTOR_CLASSES and resource["properties"].get("sourceStore") == "TEM0002"
    )
    planner.contact(owner)
    document = read(d, d.object("cityClock"), "questDefinitions", {})
    thresholds = document["donations"]["baseChurch"]
    funded = 0
    for _ in range(20):
        reputation, gold, standing = d.number("plugin_cityReputation"), d.gold(), d.number("plugin_cityStanding")
        cost = thresholds[reputation - 1] if 1 <= reputation <= len(thresholds) else 0
        d.choose(owner + "Dialog", "donate")
        if cost <= 0 or gold < cost:
            d.test.assertEqual(
                (gold, standing, reputation),
                (d.gold(), d.number("plugin_cityStanding"), d.number("plugin_cityReputation")),
            )
            break
        funded += 1
        d.test.assertEqual(gold - cost, d.gold())
        d.test.assertEqual(standing + 1, d.number("plugin_cityStanding"))
        d.test.assertEqual(min(20, reputation + 1), d.number("plugin_cityReputation"))
    else:
        d.test.fail("Donation route did not reach its finite source standing/funds limit")
    d.test.assertGreater(funded, 0)
    before = (resources(d), d.number("plugin_cityStanding"), d.number("plugin_cityReputation"))
    d.saveAndReload("city-temple-audience-and-donations")
    d.check(
        "baldursGate.temple.donation",
        before == (resources(d), d.number("plugin_cityStanding"), d.number("plugin_cityReputation")),
        paidDonations=funded,
    )


def itemInstances(d, owner):
    return {d.call(item, "getName"): item for item in d.call(owner, "getItems")}


def approachCitySpeakerUi(d, name, doorstep):
    actor = d.object(name)
    area = currentArea(d, actor)
    d.test.assertEqual(1, sum(abs(a - b) for a, b in zip(doorstep, d.coords(actor))))
    movement_cells = cityMovementCells(avoid_interactions=True)
    travel(d, area, target=doorstep, movement_cells=movement_cells)
    bounds = documents()["geometry"]["atlas"][area]["bounds"]
    for point in cityApproachPath(d.coords(), doorstep, bounds, *movement_cells):
        d.navigateCoords(point)
    d.test.assertEqual(doorstep, d.coords())
    d.test.assertEqual(1, sum(abs(a - b) for a, b in zip(d.coords(), d.coords(d.object(name)))))


def maltzShop(d):
    from tests.gameplay_branch_driver import readNewNativeTrace

    start(d)
    owner = "cityAr0803Actor1"
    dialog_id = owner + "Dialog"
    before = resources(d)
    sold = "plugin_cityStockSold_STO1112_0"
    d.test.assertEqual(0, d.number(sold))
    for visit in (1, 2):
        approachCitySpeakerUi(d, owner, (113, 177, 3))
        gui = d.enableIsolatedGui()
        dialog = d.call(d.game, "createObject", dialog_id)
        d.test.assertEqual("STO1112", d.call(dialog, "getStringProperty", "sourceStore"))
        sequence = merchantTraceCursor(d)["sequence"]
        panel = d.call(d.call(d.game, "getGuiHandler"), "openDialog", dialog)
        d.test.assertEqual(panel, d.nativePanel("CGameDialogPanel"))
        d.call(panel, "keyboardEvent", gui, 768, 1073741905)
        d.call(panel, "keyboardEvent", gui, 768, 13)
        d.pump()
        reader = d.nativePanel("CGameCampaignPanel")
        d.test.assertEqual("Maltz", d.call(reader, "getTitle"))
        d.test.assertEqual(d.call(dialog, "getStringProperty", "talkText"), d.call(reader, "getBody"))
        d.call(reader, "keyboardEvent", gui, 768, 13)
        d.pump()
        d.test.assertIsNone(d.call(reader, "getParent"))
        d.call(panel, "keyboardEvent", gui, 768, 1073741905)
        d.call(panel, "keyboardEvent", gui, 768, 13)
        d.pump()
        events = readNewNativeTrace(d.trace_path, {}, sequence)
        d.test.assertEqual(
            [("ENTRY", "talk", "stock0"), ("stock0", "buyStoreSto11120", "stock0")],
            [
                (event["stateId"], event["action"], event["nextStateId"])
                for event in events
                if event.get("event") == "dialog_option_selected" and event.get("dialog", {}).get("typeId") == dialog_id
            ],
        )
        d.call(panel, "keyboardEvent", gui, 768, 27)
        d.pump()
        d.test.assertIsNone(d.call(panel, "getParent"))
        expected = (before[0] - visit * 7, before[1], before[2] + Counter({"AX1H01": visit}))
        d.test.assertEqual(expected, resources(d))
        d.test.assertEqual(visit, d.number(sold))
        d.saveAndReload("maltz-weapon-purchase-" + str(visit))
        d.test.assertEqual(visit, d.number(sold))
        d.test.assertEqual(expected, resources(d))
    d.check("baldursGate.maltz.shop", True, sourceDialogue="MALTZ.DLG", store="STO1112", sales=2, goldSpent=14)


def fentenShellHistory(d):
    start(d)
    d.navigateTo("cityStart")
    initial = resources(d)
    historyDialogUi(d, "historyBringAnkhegShells")
    shells = {
        name: d.call(item, "getStringProperty", "plugin_cityStartingPossession")
        for name, item in itemInstances(d, d.player).items()
        if d.call(item, "getStringProperty", "plugin_citySourceItem") == "MISC12"
    }
    d.test.assertEqual(set(shells.values()), {"ankhegShell1", "ankhegShell2"})
    d.test.assertEqual(initial[:2], resources(d)[:2])
    historyDialogUi(d, "finishHistoryChoices")
    return shells


def fentenShellTrade(d):
    shells = fentenShellHistory(d)
    name = "cityAr0619Actor1"
    approachCitySpeakerUi(d, name, (202, 97, 3))
    actor = d.object(name)
    before = resources(d)
    initial_owner = set(itemInstances(d, actor))
    reaction = d.call(d.call(d.player, "getStats"), "getNumericProperty", "intelligence") + d.number(
        "plugin_cityStanding"
    )
    d.test.assertGreaterEqual(reaction, 7)
    d.test.assertEqual(d.class_id == "Inquisitor", reaction >= 12)
    line = (
        "Bad iron has put ankheg armor in demand. I'll buy your shells. Ask Gerde where to hunt."
        if reaction >= 12
        else "The ankhegs are swarming south of the river. Gerde could use another pair of hands."
    )
    d.chooseUi(name + "Dialog", "talk", reader_title="Fenten", reader_lines=[line])
    d.test.assertEqual("active", state(d, "fentenShells"))
    d.test.assertEqual(15752 if reaction >= 12 else 15751, d.number("plugin_cityFentenJournal"))
    d.test.assertEqual(before, resources(d))
    d.saveAndReload("city-fenten-before-sale")
    d.test.assertTrue(set(shells) <= set(itemInstances(d, d.player)))
    witness = d.chooseUi(
        name + "Dialog",
        "talk",
        reader_title="Fenten",
        reader_lines=["A good haul. Here are 250 gold pieces for the whole lot."],
    )
    after = resources(d)
    expected_items = before[2].copy()
    del expected_items["MISC12"]
    d.test.assertEqual((before[0] + 250, before[1], expected_items), after)
    d.saveAndReload("city-fenten-after-sale")
    owned = itemInstances(d, d.object(name))
    d.test.assertEqual(initial_owner | set(shells), set(owned))
    for item, origin in shells.items():
        d.test.assertEqual(origin, d.call(owned[item], "getStringProperty", "plugin_cityStartingPossession"))
    d.chooseUi(
        name + "Dialog", "talk", reader_title="Fenten", reader_lines=["Word is the ankheg swarms are thinning out."]
    )
    d.test.assertEqual(after, resources(d))
    d.test.assertEqual("active", state(d, "fentenShells"))
    d.check(
        "baldursGate.fenten.classicShellLot",
        True,
        receipt=witness,
        shells=sorted(shells),
        goldDelta=250,
        journal=d.number("plugin_cityFentenJournal"),
        reaction=reaction,
    )


def fentenDeparture(d):
    shells = fentenShellHistory(d)
    niklos = "cityAr0800Actor73"
    approachCitySpeakerUi(d, niklos, (177, 91, 0))
    owner = d.object(niklos)
    possessions = itemInstances(d, owner)
    (potion,) = [
        key
        for key, item in possessions.items()
        if d.call(item, "getStringProperty", "plugin_citySourceItem") == "POTN36"
    ]
    standing = d.number("plugin_cityStanding")
    crimes = d.number("plugin_cityCrimes")
    before = resources(d)
    d.chooseUi(niklos + "Dialog", "pickPocket", selected_id=potion)
    d.test.assertEqual(set(possessions), set(itemInstances(d, owner)))
    d.test.assertEqual(standing - 2, d.number("plugin_cityStanding"))
    d.test.assertEqual(crimes + 1, d.number("plugin_cityCrimes"))
    d.test.assertEqual(before, resources(d))

    name = "cityAr0619Actor1"
    approachCitySpeakerUi(d, name, (202, 97, 3))
    reaction = d.call(d.call(d.player, "getStats"), "getNumericProperty", "intelligence") + d.number(
        "plugin_cityStanding"
    )
    d.test.assertEqual(6, reaction)
    d.saveAndReload("city-fenten-before-departure")
    d.test.assertEqual("AR0619", currentArea(d, d.object(name)))
    witness = d.chooseUi(
        name + "Dialog",
        "talk",
        reader_title="Fenten",
        reader_lines=["You'll have to excuse me. I've had a long day and I'm heading home."],
    )

    def assertDeparted():
        d.test.assertIsNone(d.object(name, required=False))
        clock = d.object("cityClock")
        d.test.assertIn(name, read(d, clock, "plugin_cityParkedActors", []))
        retired = d.call(clock, "getObjectProperty", "plugin_cityParked_" + name)
        d.test.assertEqual(name, d.call(retired, "getName"))
        d.test.assertTrue(d.call(retired, "getBoolProperty", "plugin_cityDeparted"))
        d.test.assertEqual("notStarted", state(d, "fentenShells"))
        d.test.assertEqual(0, d.number("plugin_cityFentenJournal"))
        d.test.assertNotIn("cityFentenShellsQuest", d.questNames() + d.questNames(completed=True))
        d.test.assertEqual(before, resources(d))
        d.test.assertTrue(set(shells) <= set(itemInstances(d, d.player)))

    assertDeparted()
    d.saveAndReload("city-fenten-after-departure")
    assertDeparted()
    d.check("baldursGate.fenten.unfavorableDeparture", True, receipt=witness, shells=sorted(shells), reaction=reaction)


TICK_REPLIES = {
    "insult": (("0", "2"), "dictionary", "Warrior"),
    "challenge-directions": (("0", "3"), "grates", "Inquisitor"),
    "directions": (("1", "6"), "grates", "Wayfarer"),
    "kiddo": (("1", "7"), "kid", "Sorcerer"),
}


def tickRoute(d, outcome):
    start(d)
    name = "cityAr0200Actor49"
    approachCitySpeakerUi(d, name, (83, 41, 0))
    replies, ending, _ = TICK_REPLIES[outcome]
    before = resources(d), sorted(d.questNames()), sorted(d.questNames(completed=True))
    if outcome == "insult":
        cancelled = d.chooseUi(name + "Dialog", "talk", dialogue_choices=["0"], cancel_after_dialogue_choices=True)
        d.test.assertEqual(["2", "3"], cancelled["cancelledChoiceIds"])
        d.saveAndReload("city-tick-after-interrupted-reply")
        d.test.assertFalse(d.call(d.object(name), "getBoolProperty", "plugin_cityDeparted"))
    witness = d.chooseUi(name + "Dialog", "talk", dialogue_choices=list(replies))
    d.test.assertEqual(list(replies), witness["selectedIds"])
    readers = [row for row in witness["panels"] if row["kind"] == "nativeReader"]
    d.test.assertEqual(["Tick"] * 3, [row["title"] for row in readers])
    d.test.assertIn(ending, readers[-1]["body"].lower())

    def assertDeparted():
        d.test.assertIsNone(d.object(name, required=False))
        clock = d.object("cityClock")
        d.test.assertIn(name, read(d, clock, "plugin_cityParkedActors", []))
        actor = d.call(clock, "getObjectProperty", "plugin_cityParked_" + name)
        d.test.assertEqual(name, d.call(actor, "getName"))
        d.test.assertTrue(d.call(actor, "isAlive"))
        d.test.assertTrue(d.call(actor, "getBoolProperty", "plugin_cityDeparted"))
        d.test.assertEqual(before, (resources(d), sorted(d.questNames()), sorted(d.questNames(completed=True))))

    assertDeparted()
    d.saveAndReload("city-tick-after-" + outcome)
    assertDeparted()
    d.check("baldursGate.tick." + outcome, True, replies=list(replies), panels=witness["panels"])


def inventoryReaderLines(d, owner):
    owned = itemInstances(d, owner)
    owned.update((d.call(item, "getName"), item) for item in d.call(owner, "getEquipped").values() if item is not None)
    return [
        (d.call(item, "getStringProperty", "label") or d.call(item, "getStringProperty", "plugin_citySourceItem"))
        + " x"
        + str(max(1, d.call(item, "getNumericProperty", "plugin_cityQuantity")))
        for item in owned.values()
    ] or ["No carried belongings."]


BOOK08_PENDING_OUTCOMES = ("successfulUse", "handInBeforeUse", "useBeforeHandIn", "originalParity")


def book08StatsSnapshot(d, stats):
    values = d.properties(stats)
    fields = (
        "strength",
        "agility",
        "stamina",
        "intelligence",
        "armor",
        "block",
        "dmgMin",
        "dmgMax",
        "attack",
        "hit",
        "crit",
        "fireResist",
        "frostResist",
        "normalResist",
        "thunderResist",
        "shadowResist",
        "damage",
        "mainStat",
    )
    d.test.assertTrue(set(fields) <= set(values), "A complete native CStats snapshot is required")
    return {key: values[key] for key in fields}


def book08DisabledSnapshot(d, name):
    clock = d.object("cityClock")
    for flag in ("plugin_cityBook08NativeConversionEnabled", "plugin_cityPoisonSourceEnabled"):
        d.test.assertIs(
            d.call(clock, "getBoolProperty", flag), False, "The public route requires disabled source flags"
        )
    items = itemInstances(d, d.player)
    d.test.assertIn(name, items, "Disabled use must retain the actual carried tome")
    book = items[name]
    d.test.assertEqual("cityItemBook08", d.call(book, "getTypeId"))
    d.test.assertEqual(
        "BaldursGateUnderstandingTome", d.call(book, "getType"), "The actual registered native tome class is required"
    )
    d.test.assertEqual("BOOK08", d.call(book, "getStringProperty", "plugin_citySourceItem"))
    d.test.assertEqual(1, d.call(book, "getNumericProperty", "plugin_cityQuantity"))
    d.test.assertFalse(d.call(book, "getBoolProperty", "plugin_cityBook08Consumed"))
    d.test.assertEqual(
        1, sum(d.call(item, "getStringProperty", "plugin_citySourceItem") == "BOOK08" for item in items.values())
    )
    source_state = read(d, clock, "plugin_cityPoisonSourceState", {})
    d.test.assertNotIn("book08Use:" + name, source_state.get("receipts", {}), "Disabled use must create no use receipt")
    owner_items = itemInstances(d, d.object("cityAr0132Actor1"))
    d.test.assertNotIn(name, owner_items, "The original owner must not retain a duplicate tome")
    d.test.assertFalse(
        any(d.call(item, "getStringProperty", "plugin_citySourceItem") == "BOOK08" for item in owner_items.values())
    )
    base = d.call(d.player, "getObjectProperty", "baseStats")
    d.test.assertIsNotNone(base)
    return {
        "book": {
            "name": name,
            "type": d.call(book, "getTypeId"),
            "nativeType": d.call(book, "getType"),
            "quantity": d.call(book, "getNumericProperty", "plugin_cityQuantity"),
            "charges": read(d, book, "plugin_cityCharges", []),
            "unidentified": d.call(book, "getBoolProperty", "plugin_cityUnidentified"),
            "stolen": d.call(book, "getBoolProperty", "plugin_cityStolen"),
        },
        "baseStats": book08StatsSnapshot(d, base),
        "composedStats": book08StatsSnapshot(d, d.call(d.player, "getStats")),
        "inventory": {key: d.call(item, "getTypeId") for key, item in items.items()},
        "ownerInventory": {key: d.call(item, "getTypeId") for key, item in owner_items.items()},
        "equipment": {
            slot: d.call(item, "getName") if item else None for slot, item in d.call(d.player, "getEquipped").items()
        },
        "resources": resources(d),
        "activeQuests": sorted(d.questNames()),
        "completedQuests": sorted(d.questNames(completed=True)),
        "phase": d.number("plugin_cityPhase"),
        "standing": d.number("plugin_cityStanding"),
        "crimes": d.number("plugin_cityCrimes"),
        "history": read(d, d.game_map, "plugin_cityHistory", {}),
        "sourceState": source_state,
    }


def book08DisabledUse(d):
    """A normal-source denial witness; successful use and hand-in outcomes remain pending."""
    start(d)
    for flag in ("plugin_cityBook08NativeConversionEnabled", "plugin_cityPoisonSourceEnabled"):
        d.test.assertIs(d.call(d.object("cityClock"), "getBoolProperty", flag), False)
    name = "cityAr0132Actor1"
    QuestRoute(d).contact(name)
    owner = d.object(name)
    d.test.assertEqual("AR0132", currentArea(d))
    d.test.assertEqual("CHANTH", d.call(owner, "getStringProperty", "sourceCreature"))
    before_owner, before_player = itemInstances(d, owner), itemInstances(d, d.player)
    books = [
        item for item in before_owner.values() if d.call(item, "getStringProperty", "plugin_citySourceItem") == "BOOK08"
    ]
    d.test.assertEqual(1, len(books), "Chanthalas must own his one actual source tome")
    book = books[0]
    selected = d.call(book, "getName")
    d.test.assertTrue(selected)
    d.test.assertEqual("cityItemBook08", d.call(book, "getTypeId"))
    d.test.assertEqual(
        "BaldursGateUnderstandingTome", d.call(book, "getType"), "The actual registered native tome class is required"
    )
    d.test.assertEqual(1, d.call(book, "getNumericProperty", "plugin_cityQuantity"))
    d.test.assertNotIn(selected, before_player)
    d.test.assertFalse(
        any(d.call(item, "getStringProperty", "plugin_citySourceItem") == "BOOK08" for item in before_player.values())
    )
    d.test.assertFalse(d.call(book, "getBoolProperty", "plugin_cityUnstealable"))
    d.test.assertFalse(d.call(book, "getBoolProperty", "plugin_cityUndroppable"))
    d.test.assertFalse(d.call(owner, "getBoolProperty", "plugin_cityUnavoidableDetection"))
    d.test.assertGreaterEqual(
        d.call(d.call(d.player, "getStats"), "getNumericProperty", "agility"),
        d.call(owner, "getNumericProperty", "plugin_cityTheftAgility") or 16,
    )
    before = resources(d)
    crime, standing = d.number("plugin_cityCrimes"), d.number("plugin_cityStanding")
    theft = d.chooseUi(name + "Dialog", "pickPocket", selected_id=selected)
    after_player, after_owner = itemInstances(d, d.player), itemInstances(d, owner)
    d.test.assertEqual(set(before_player) | {selected}, set(after_player))
    d.test.assertEqual(set(before_owner) - {selected}, set(after_owner))
    d.test.assertEqual(
        book["__handle__"], after_player[selected]["__handle__"], "The chooser must transfer the exact original tome"
    )
    d.test.assertEqual(before[:2], resources(d)[:2])
    d.test.assertEqual(before[2] + Counter({"BOOK08": 1}), resources(d)[2])
    d.test.assertEqual((crime, standing), (d.number("plugin_cityCrimes"), d.number("plugin_cityStanding")))
    initial = book08DisabledSnapshot(d, selected)
    d.test.assertEqual([0, 0, 0], initial["book"]["charges"], "Retain the original source charge triple")
    for checkpoint in ("before-use", "after-use"):
        d.saveAndReload("city-book08-disabled-" + checkpoint)
        d.test.assertEqual(
            initial, book08DisabledSnapshot(d, selected), "Reload must preserve the exact disabled-use state"
        )
        d.enableIsolatedGui()
        for repeat in range(2):
            for panel in ("CGameTextPanel", "CGameDialogPanel", "CGameCampaignPanel", "CGameCampaignBrowserPanel"):
                d.test.assertIsNone(
                    d.nativePanel(panel, required=False), "A prior native modal would hide the use outcome"
                )
            carried = itemInstances(d, d.player)[selected]
            d.call(d.player, "useItem", carried)
            d.pump()
            for panel in ("CGameTextPanel", "CGameDialogPanel", "CGameCampaignPanel", "CGameCampaignBrowserPanel"):
                d.test.assertIsNone(
                    d.nativePanel(panel, required=False),
                    "Disabled tome use must not run the default native scroll text action",
                )
            d.test.assertEqual(
                initial, book08DisabledSnapshot(d, selected), "Disabled use changed tome, stats or city progress"
            )
            d.record(
                {
                    "nativeBook08DisabledUse": {
                        "item": selected,
                        "checkpoint": checkpoint,
                        "repeat": repeat + 1,
                        "outcome": "disabledUseNoMutation",
                        "successfulUse": False,
                        "noDefaultTextPanel": True,
                    }
                },
                replay=True,
            )
    d.check(
        "baldursGate.book08.disabledUseNoMutation",
        True,
        sourceActor="AR0132#actor1",
        item=selected,
        nativeTheft=theft,
        nativeUses=4,
        saveCheckpoints=2,
        sourceFlagsEnabled=False,
        pendingOutcomes=BOOK08_PENDING_OUTCOMES,
    )


def degrodelRingName(d):
    start(d)
    name = "cityAr0161Actor1"
    QuestRoute(d).contact(name)
    ring_names, readers = [], []
    for visit in range(2):
        if visit:
            d.saveAndReload("degrodel-ring-name")
        owner = d.object(name)
        d.test.assertEqual("DEGROD", d.call(owner, "getStringProperty", "sourceCreature"))
        bag = d.call(owner, "getItems")
        equipment = d.call(owner, "getEquipped").values()
        (ring,) = [
            item
            for item in (*bag, *equipment)
            if item and d.call(item, "getStringProperty", "plugin_citySourceItem") == "MAGE04"
        ]
        d.test.assertEqual("Ring", d.call(ring, "getStringProperty", "label"))
        d.test.assertTrue(d.call(ring, "getBoolProperty", "plugin_cityUnidentified"))
        d.test.assertTrue(d.call(ring, "getBoolProperty", "plugin_cityUndroppable"))
        lines = inventoryReaderLines(d, owner)
        d.test.assertIn("Ring x1", lines)
        d.test.assertNotIn("MAGE04 x1", lines)
        readers.append(d.chooseUi(name + "Dialog", "showInventory", reader_title="Degrodel", reader_lines=lines))
        ring_names.append(d.call(ring, "getName"))
    d.check("baldursGate.items.degrodelRingName", ring_names[0] == ring_names[1], item=ring_names[0], readers=readers)


def inventoryUi(d, *, failed=False):
    start(d)
    name = "cityAr0800Actor73"  # Niklos's authored backpack holds a Potion of Master Thievery.
    QuestRoute(d).contact(name)
    owner = d.object(name)
    before_items, before_owner = itemInstances(d, d.player), itemInstances(d, owner)
    candidates = [
        item
        for item in before_owner.values()
        if d.call(item, "getStringProperty", "plugin_citySourceItem") == "POTN36"
        and not d.call(item, "getBoolProperty", "plugin_cityUnstealable")
        and not d.call(item, "getBoolProperty", "plugin_cityUndroppable")
    ]
    d.test.assertEqual(1, len(candidates), "The route requires Niklos's actual source potion")
    selected = d.call(candidates[0], "getName")
    agility = d.call(d.call(d.player, "getStats"), "getNumericProperty", "agility")
    threshold = d.call(owner, "getNumericProperty", "plugin_cityTheftAgility") or 16
    if failed:
        d.test.assertLess(agility, threshold)
    else:
        d.test.assertGreaterEqual(agility, threshold)
        d.test.assertFalse(d.call(owner, "getBoolProperty", "plugin_cityUnavoidableDetection"))
    before, crimes, standing = resources(d), d.number("plugin_cityCrimes"), d.number("plugin_cityStanding")
    d.saveAndReload("city-before-native-theft")
    owner = d.object(name)
    reader = d.chooseUi(
        name + "Dialog",
        "showInventory",
        reader_title=d.call(owner, "getStringProperty", "label"),
        reader_lines=inventoryReaderLines(d, owner),
    )
    d.test.assertEqual(set(before_items), set(itemInstances(d, d.player)))
    d.test.assertEqual(set(before_owner), set(itemInstances(d, owner)))
    d.test.assertEqual(before, resources(d))
    d.check("baldursGate.inventory.nativeReader", True, nativePanel=reader, sourceActor="AR0800#actor73")
    witness = d.chooseUi(name + "Dialog", "pickPocket", selected_id=selected)
    after_items, after_owner = itemInstances(d, d.player), itemInstances(d, owner)
    if failed:
        d.test.assertEqual(set(before_items), set(after_items))
        d.test.assertEqual(set(before_owner), set(after_owner))
        d.test.assertEqual(before, resources(d))
        d.test.assertEqual(crimes + 1, d.number("plugin_cityCrimes"))
        d.test.assertEqual(standing - 2, d.number("plugin_cityStanding"))
        d.test.assertTrue(d.flag("plugin_cityFlag_guardsAlerted"))
        branch = "baldursGate.theft.nativeFailed"
    else:
        d.test.assertEqual(set(before_items) | {selected}, set(after_items))
        d.test.assertEqual(set(before_owner) - {selected}, set(after_owner))
        d.test.assertTrue(d.call(after_items[selected], "getBoolProperty", "plugin_cityStolen"))
        d.test.assertEqual(before[0:2], resources(d)[0:2])
        d.test.assertEqual(before[2] + Counter({"POTN36": 1}), resources(d)[2])
        d.test.assertEqual(crimes, d.number("plugin_cityCrimes"))
        d.test.assertEqual(standing, d.number("plugin_cityStanding"))
        branch = "baldursGate.theft.nativeSucceeded"
    after, crime_after = resources(d), d.number("plugin_cityCrimes")
    d.saveAndReload("city-after-native-theft")
    d.test.assertEqual(after, resources(d))
    d.test.assertEqual(set(after_items), set(itemInstances(d, d.player)))
    d.test.assertEqual(set(after_owner), set(itemInstances(d, d.object(name))))
    d.test.assertEqual(crime_after, d.number("plugin_cityCrimes"))
    d.check(branch, True, nativePanel=witness, item=selected, agility=agility, requiredAgility=threshold)


def tradeUi(d):
    start(d)
    d.enableIsolatedGui()
    name, store_id = "cityAr0153Actor5", "STOBLACK"
    arrival = resources(d)
    QuestRoute(d).contact(name)
    d.test.assertEqual(arrival, resources(d), "Walking past the guild container must not change the player's resources")
    owner = d.object(name)
    store = read(d, d.object("cityClock"), "storeDefinitions", {})[store_id]
    before_names = set(itemInstances(d, d.player))
    purchase = d.chooseUi(name + "Dialog", "buyStoreStoblack1", immediate=True, page="stock0")
    purchased = itemInstances(d, d.player)
    added = set(purchased) - before_names
    d.test.assertEqual(1, len(added))
    selected = added.pop()
    item = purchased[selected]
    d.test.assertEqual("DART02", d.call(item, "getStringProperty", "plugin_citySourceItem"))
    d.test.assertEqual(5, d.call(item, "getNumericProperty", "plugin_cityQuantity"))
    base = d.call(item, "getNumericProperty", "plugin_cityValue") * 5
    sale_price, buy_price = base * store["buy_markup"] // 100, max(1, base * store["sell_markup"] // 100)
    d.test.assertEqual((20, 80), (sale_price, buy_price), "The source five-dart bundle must keep its exact price")
    before, before_owner = resources(d), set(itemInstances(d, owner))
    d.test.assertEqual((arrival[0] - buy_price, arrival[1], arrival[2] + Counter({"DART02": 5})), before)
    d.saveAndReload("city-before-native-sale")
    witness = d.chooseUi(name + "Dialog", "sell", selected_id=selected)
    owner = d.object(name)
    sold = itemInstances(d, owner)
    d.test.assertEqual(set(purchased) - {selected}, set(itemInstances(d, d.player)))
    d.test.assertEqual(before_owner | {selected}, set(sold))
    d.test.assertTrue(d.call(sold[selected], "getBoolProperty", "plugin_citySoldToStore"))
    d.test.assertEqual(before[0] + sale_price, d.gold())
    d.test.assertEqual(before[1], resources(d)[1])
    d.test.assertEqual(before[2] - Counter({"DART02": 5}), resources(d)[2])
    after_sale = resources(d)
    d.saveAndReload("city-after-native-sale")
    d.test.assertEqual(after_sale, resources(d))
    d.test.assertIn(selected, itemInstances(d, d.object(name)))
    d.check(
        "baldursGate.trade.nativeSell",
        True,
        purchasePanel=purchase,
        nativePanel=witness,
        item=selected,
        goldDelta=sale_price,
    )
    witness = d.chooseUi(name + "Dialog", "buyBack", selected_id=selected)
    bought = itemInstances(d, d.player)
    d.test.assertEqual(set(purchased), set(bought))
    d.test.assertEqual(before_owner, set(itemInstances(d, d.object(name))))
    d.test.assertFalse(d.call(bought[selected], "getBoolProperty", "plugin_citySoldToStore"))
    d.test.assertEqual(after_sale[0] - buy_price, d.gold())
    d.test.assertEqual(before[1:], resources(d)[1:])
    after_buyback = resources(d)
    d.saveAndReload("city-after-native-buyback")
    d.test.assertEqual(after_buyback, resources(d))
    d.test.assertEqual(set(purchased), set(itemInstances(d, d.player)))
    d.test.assertNotIn(selected, itemInstances(d, d.object(name)))
    d.check("baldursGate.trade.nativeBuyBack", True, nativePanel=witness, item=selected, goldDelta=-buy_price)


def soleInventoryCompanion(d, name):
    clock, actor = d.object("cityClock"), d.object(name)
    d.test.assertEqual([name], read(d, clock, "plugin_cityRoster", []))
    d.test.assertEqual(actor, d.call(clock, "getObjectProperty", "plugin_cityCompanion_" + name))
    d.test.assertEqual(
        d.call(d.player, "getStringProperty", "affiliation"), d.call(actor, "getStringProperty", "affiliation")
    )
    d.test.assertFalse(d.call(actor, "isPlayer"))
    d.test.assertFalse(d.call(actor, "isNpc"))
    d.test.assertTrue(d.call(actor, "getBoolProperty", "alwaysSimulate"))
    return actor


def companionInventoryUi(d):
    start(d)
    d.enableIsolatedGui()
    planner = QuestRoute(d)
    planner.contact("cityStart")
    initial = resources(d)
    meeting = d.chooseUi(
        "cityStartDialog",
        "encounterQuayle",
        reader_title="At Wyrm's Crossing",
        reader_lines=[
            "You take a short walk to Wyrm's Crossing, where Quayle offers his company. "
            "You return to the city gate together; speak with him to decide whether he joins."
        ],
    )
    name = "cityCampaignNpc13"
    planner.contact(name)
    d.test.assertEqual([], read(d, d.object("cityClock"), "plugin_cityRoster", []))
    candidate = companionState(d, (name,))
    hero_bag, hero_slots = custodyInventory(d, d.player)
    companion_bag, companion_slots = custodyInventory(d, d.object(name))
    d.test.assertTrue(hero_bag.keys().isdisjoint(companion_bag))
    hero_hp = d.call(d.player, "getHp")

    def checkBelongings(actor):
        d.test.assertEqual((hero_bag, hero_slots), custodyInventory(d, d.player))
        d.test.assertEqual((companion_bag, companion_slots), custodyInventory(d, actor))
        d.test.assertEqual(hero_hp, d.call(d.player, "getHp"))
        d.test.assertEqual(candidate[name][0], d.call(actor, "getHp"))

    d.saveAndReload("city-before-native-recruitment")
    d.test.assertEqual(candidate, companionState(d, (name,)))
    checkBelongings(d.object(name))
    d.test.assertEqual([], read(d, d.object("cityClock"), "plugin_cityRoster", []))
    recruitment = d.chooseUi(name + "Dialog", "recruit", immediate=True)
    owner = soleInventoryCompanion(d, name)
    d.test.assertEqual(initial, resources(d))
    joined = companionState(d, (name,))
    d.test.assertEqual(candidate[name][:3], joined[name][:3], "Recruiting must preserve HP, backpack and equipment")
    checkBelongings(owner)
    choices = [
        key
        for key, item in itemInstances(d, owner).items()
        if not d.call(item, "getBoolProperty", "plugin_cityUndroppable")
    ]
    d.test.assertTrue(choices, "Quayle must retain an actual transferable source backpack item")
    selected = min(choices)
    type_id, code, quantity = companion_bag[selected]
    d.test.assertTrue(type_id and code)
    d.saveAndReload("city-before-companion-inventory")
    owner = soleInventoryCompanion(d, name)
    d.test.assertEqual(joined, companionState(d, (name,)))
    checkBelongings(owner)
    reader = d.chooseUi(
        name + "Dialog",
        "inspectCompanion",
        reader_title=d.call(owner, "getStringProperty", "label"),
        reader_lines=inventoryReaderLines(d, owner),
    )
    d.test.assertEqual(initial, resources(d))
    checkBelongings(owner)
    d.check(
        "baldursGate.companions.nativeInventory",
        True,
        nativePanel=reader,
        meetingPanel=meeting,
        recruitPanel=recruitment,
        companion=name,
    )
    witness = d.chooseUi(name + "Dialog", "takeCompanionItem", selected_id=selected)
    hero_bag[selected] = companion_bag.pop(selected)
    checkBelongings(soleInventoryCompanion(d, name))
    expected = (*initial[:2], initial[2] + Counter({code: max(1, quantity)}))
    d.test.assertEqual(expected, resources(d))
    d.saveAndReload("city-after-companion-item-transfer")
    d.test.assertEqual(expected, resources(d))
    checkBelongings(soleInventoryCompanion(d, name))
    d.check("baldursGate.companions.nativeItemTransfer", True, nativePanel=witness, companion=name, item=selected)


def custodyInventory(d, owner):
    bag = itemInstances(d, owner)
    d.test.assertEqual(len(bag), len(d.call(owner, "getItems")), "Custody ownership needs unique actual item names")
    equipped = {
        slot: d.call(item, "getName") for slot, item in d.call(owner, "getEquipped").items() if item is not None
    }
    identities = {
        name: (
            d.call(item, "getTypeId"),
            d.call(item, "getStringProperty", "plugin_citySourceItem"),
            d.call(item, "getNumericProperty", "plugin_cityQuantity"),
        )
        for name, item in bag.items()
    }
    return identities, equipped


NEB_JAIL_APPROACH = (151, 72, 3)


def custodyUi(d):
    start(d)
    planner = QuestRoute(d)
    planner.ensurePhase(7)
    travel(d, "AR0800")
    d.call(d.game_map, "move")
    d.pump()
    patrol = "cityCustodyPatrolAr0800One"
    d.test.assertIsNotNone(d.object(patrol))
    planner.contact(patrol)
    before, inventory = resources(d), custodyInventory(d, d.player)
    surrender = d.chooseUi(patrol + "Dialog", "talk", dialogue_choices=["0", "5"])
    readers = [panel["title"] for panel in surrender["panels"] if panel["kind"] == "nativeReader"]
    d.test.assertEqual(
        ["Flaming Fist patrol", "Flaming Fist patrol", "Flaming Fist escort", "Angelo Dosan", "Angelo Dosan"], readers
    )
    d.test.assertEqual("jailed", d.string("plugin_cityCustodyState"))
    d.test.assertEqual("AR0607", currentArea(d))
    custody_data = read(d, d.object("cityCustody"), "custodyDefinitions", {})
    d.test.assertEqual(tuple(custody_data["jail"]["partyPositions"][0]), d.coords())
    d.test.assertEqual(1, read(d, d.game_map, "plugin_cityCustodyGlobals", {})["GLOBAL:Captured"])
    d.test.assertEqual([11754, 6538, 6537], read(d, d.game_map, "plugin_cityCustodyJournal", []))

    def journalText():
        panel = d.call(d.game, "createObject", "questPanel")
        return d.call(panel, "getText", d.enableIsolatedGui())

    jail_notes = journalText()
    for note in ("surrendered", "sentenced", "claims his place"):
        d.test.assertIn(note, jail_notes)
    d.test.assertEqual(before, resources(d), "Arrest must not grant rewards or confiscate possessions")
    d.test.assertEqual(inventory, custodyInventory(d, d.player))
    d.test.assertIn("cityCustodyQuest", d.questNames())
    jail_trace = read(d, d.game_map, "plugin_cityCustodyTrace", [])
    d.test.assertEqual(
        [("FFHUNT", 0), ("FFHUNT", 5), ("FLAMC7", 13), ("ANGELO", 5), ("ANGELO", 15)],
        [(row["dialogue"], row["edge"]) for row in jail_trace],
    )
    d.check("baldursGate.custody.surrender", True, nativePanel=surrender, nativeCustodyTrace=jail_trace)

    def retainedAngelo():
        owner = d.call(d.object("cityCustody"), "getObjectProperty", "plugin_cityActor_cityCustodyAngelo")
        d.test.assertIsNotNone(owner, "Plot cleanup must retain the actual custody actor")
        d.test.assertTrue(d.call(owner, "isAlive"), "The peaceful jail branch must not create an execution corpse")
        d.test.assertTrue(d.call(owner, "getBoolProperty", "plugin_cityDeparted"))
        d.test.assertIsNone(d.object("cityCustodyAngelo", required=False))
        return custodyInventory(d, owner)

    angelo_inventory = retainedAngelo()
    jail_journal = read(d, d.game_map, "plugin_cityCustodyJournal", [])
    jail_position = d.coords()
    d.saveAndReload("city-custody-jailed")
    d.test.assertEqual("jailed", d.string("plugin_cityCustodyState"))
    d.test.assertEqual(jail_position, d.coords())
    d.test.assertEqual(jail_trace, read(d, d.game_map, "plugin_cityCustodyTrace", []))
    d.test.assertEqual(jail_journal, read(d, d.game_map, "plugin_cityCustodyJournal", []))
    d.test.assertEqual(jail_notes, journalText())
    d.test.assertEqual(angelo_inventory, retainedAngelo())
    d.test.assertEqual(before, resources(d))
    d.test.assertEqual(inventory, custodyInventory(d, d.player))

    neb = "cityAr0607Actor2"
    approachCitySpeakerUi(d, neb, NEB_JAIL_APPROACH)
    d.chooseUi(neb + "Dialog", "talk", dialogue_choices=["2", "5"])
    d.test.assertIn(7088, read(d, d.game_map, "plugin_cityCustodyJournal", []))
    d.test.assertIn("Neb says Duke Eltan is ill and Scar is dead.", journalText())
    for expected_talks in (2, 3):
        d.chooseUi(neb + "Dialog", "talk", dialogue_choices=[])
        d.test.assertEqual(expected_talks, d.call(d.object(neb), "getNumericProperty", "plugin_cityTalkCount"))
    escape = d.chooseUi(neb + "Dialog", "talk", dialogue_choices=["9", "15"])
    d.test.assertEqual("escaped", d.string("plugin_cityCustodyState"))
    d.test.assertEqual("AR1100", currentArea(d))
    d.test.assertEqual(tuple(custody_data["escape"]["partyPositions"][0]), d.coords())
    d.test.assertEqual([27317], read(d, d.game_map, "plugin_cityCustodyJournal", []))
    d.test.assertIsNone(d.object(neb, required=False))
    retired_neb = d.call(d.object("cityCustody"), "getObjectProperty", "plugin_cityActor_" + neb)
    d.test.assertIsNotNone(retired_neb)
    d.test.assertTrue(d.call(retired_neb, "isAlive"))
    d.test.assertTrue(d.call(retired_neb, "getBoolProperty", "plugin_cityDeparted"))
    d.test.assertEqual(before, resources(d), "Neb's escape must grant exactly zero gold, XP or source items")
    d.test.assertEqual(inventory, custodyInventory(d, d.player), "Neb's spoken key must not create an item")
    d.test.assertIn("cityCustodyQuest", d.questNames(completed=True))
    d.test.assertNotIn("cityCustodyQuest", d.questNames())
    trace = read(d, d.game_map, "plugin_cityCustodyTrace", [])
    d.test.assertEqual([2, 5, 6, 7, 8, 9, 15, 19], [row["edge"] for row in trace if row["dialogue"] == "NEB"])
    d.check(
        "baldursGate.custody.escapeNoReward",
        True,
        nativePanel=escape,
        nativeCustodyTrace=trace,
        goldDelta=resources(d)[0] - before[0],
        experienceDelta=resources(d)[1] - before[1],
    )
    escaped_position = d.coords()
    d.saveAndReload("city-custody-escaped")
    d.test.assertEqual("escaped", d.string("plugin_cityCustodyState"))
    d.test.assertEqual(escaped_position, d.coords())
    d.test.assertEqual(trace, read(d, d.game_map, "plugin_cityCustodyTrace", []))
    d.test.assertEqual([27317], read(d, d.game_map, "plugin_cityCustodyJournal", []))
    d.test.assertEqual(before, resources(d))
    d.test.assertEqual(inventory, custodyInventory(d, d.player))
    d.test.assertEqual(angelo_inventory, retainedAngelo())
    d.test.assertIsNone(d.object(neb, required=False))
    d.test.assertIn("cityCustodyQuest", d.questNames(completed=True))
    d.check("baldursGate.custody.saveReload", True, completedQuest="cityCustodyQuest", checkpoints=2)


CASES = (
    (
        RouteCase(
            "baldurs-gate-maltz-shop",
            MAP,
            (MAP,),
            ("baldursGate.maltz.shop",),
            maltzShop,
            classes=("Warrior",),
            sources=SOURCES,
            isolated_gui=True,
        ),
        RouteCase(
            "baldurs-gate-ducal-captive-held",
            MAP,
            (MAP,),
            ("baldursGate.palace.captiveReplies", "baldursGate.palace.originalLockBashingRefused"),
            partial(ducalCaptive, freed=False),
            classes=("Warrior",),
            sources=SOURCES,
            duration_seconds=600,
            isolated_gui=True,
        ),
        RouteCase(
            "baldurs-gate-ducal-captive-freed",
            MAP,
            (MAP,),
            ("baldursGate.palace.captiveFreed", "baldursGate.palace.originalLockPickingRefused"),
            partial(ducalCaptive, freed=True),
            classes=("Wayfarer",),
            sources=SOURCES,
            duration_seconds=600,
        ),
        RouteCase(
            "baldurs-gate-fenten-shells",
            MAP,
            (MAP,),
            ("baldursGate.fenten.classicShellLot",),
            fentenShellTrade,
            classes=("Warrior", "Inquisitor"),
            sources=SOURCES,
            duration_seconds=600,
            isolated_gui=True,
        ),
        RouteCase(
            "baldurs-gate-fenten-departure",
            MAP,
            (MAP,),
            ("baldursGate.fenten.unfavorableDeparture",),
            fentenDeparture,
            classes=("Warrior",),
            race="highlanderRace",
            sources=SOURCES,
            duration_seconds=600,
            isolated_gui=True,
        ),
        RouteCase(
            "baldurs-gate-passage-art",
            MAP,
            (MAP,),
            ("baldursGate.travel.passageArtwork",),
            cityPassageArt,
            classes=("Warrior",),
            sources=SOURCES,
            duration_seconds=600,
        ),
        RouteCase(
            "baldurs-gate-tour",
            MAP,
            (MAP,),
            tuple("baldursGate.travel." + area for area in WARDS)
            + tuple("baldursGate.interior." + area for area in ("AR0705", "AR0706", "AR0002"))
            + ("baldursGate.travel.revisitAndReload", "baldursGate.regions.entered"),
            cityTour,
            sources=SOURCES,
            duration_seconds=900,
        ),
        RouteCase(
            "baldurs-gate-history-helped",
            MAP,
            (MAP,),
            ("baldursGate.history.helped", "baldursGate.interlude.earlyReturnRefused"),
            partial(history, outcome="Helped"),
            classes=("Wayfarer",),
            sources=SOURCES,
            duration_seconds=90,
            isolated_gui=True,
        ),
        RouteCase(
            "baldurs-gate-history-killed",
            MAP,
            (MAP,),
            ("baldursGate.history.killed", "baldursGate.interlude.earlyReturnRefused"),
            partial(history, outcome="Killed"),
            classes=("Inquisitor",),
            sources=SOURCES,
            duration_seconds=90,
            isolated_gui=True,
        ),
        RouteCase(
            "baldurs-gate-ownership",
            MAP,
            (MAP,),
            ("baldursGate.ownership.exactLootAndReload",),
            ownership,
            classes=("Wayfarer",),
            sources=SOURCES,
            duration_seconds=180,
        ),
        RouteCase(
            "baldurs-gate-forced-lock",
            MAP,
            (MAP,),
            ("baldursGate.locks.forced",),
            locks,
            classes=("Warrior",),
            race="highlanderRace",
            sources=SOURCES,
            duration_seconds=180,
        ),
        RouteCase(
            "baldurs-gate-picked-lock",
            MAP,
            (MAP,),
            ("baldursGate.locks.picked",),
            locks,
            classes=("Assasin",),
            race="wandererRace",
            sources=SOURCES,
            duration_seconds=180,
        ),
        RouteCase(
            "baldurs-gate-lock-refusals",
            MAP,
            (MAP,),
            ("baldursGate.locks.refused",),
            partial(locks, refused=True),
            classes=("Sorcerer",),
            sources=SOURCES,
            duration_seconds=180,
        ),
    )
    + generatedQuestCases()
    + generatedStoreCases()
    + (
        RouteCase(
            "baldurs-gate-five-companions",
            MAP,
            (MAP,),
            (
                "baldursGate.companions.fiveAndReload",
                "baldursGate.history.eldothJoinedRepeat",
                "baldursGate.companions.dismissAndReturn",
                "baldursGate.companions.nativeCombat",
            ),
            companionsRoute,
            classes=("Sorcerer",),
            sources=SOURCES,
            duration_seconds=1200,
        ),
        RouteCase(
            "baldurs-gate-skie-refusal",
            MAP,
            (MAP,),
            (
                "baldursGate.companions.skieWithoutEldoth",
                "baldursGate.history.eldothAbsentRefusesJoin",
                "baldursGate.history.eldothFrozenRefusesJoin",
            ),
            skieRefusal,
            classes=("Sorcerer",),
            sources=SOURCES,
            duration_seconds=300,
        ),
        RouteCase(
            "baldurs-gate-palace-trap",
            MAP,
            (MAP,),
            (
                "baldursGate.palace.twoSwitches",
                "baldursGate.palace.captiveAndChest",
                "baldursGate.doors.openAndClose",
                "baldursGate.traps.disarmed",
            ),
            palaceAndTrap,
            classes=("Assasin",),
            race="wandererRace",
            sources=SOURCES,
            duration_seconds=900,
        ),
        RouteCase(
            "baldurs-gate-refuse-return",
            MAP,
            (MAP,),
            ("baldursGate.quest.petrineRing.refusalAndReturn",),
            refusedQuestAndReturn,
            classes=("Inquisitor",),
            sources=SOURCES,
            duration_seconds=600,
        ),
        RouteCase(
            "baldurs-gate-item-before-accept",
            MAP,
            (MAP,),
            ("baldursGate.quest.petrineRing.complete",),
            partial(questRoute, key="petrineRing", outcome_key="complete", item_first=True),
            classes=("Wayfarer",),
            sources=SOURCES,
            duration_seconds=600,
        ),
    )
    + tuple(
        RouteCase(
            "baldurs-gate-excursion-" + excursion["id"] + "-" + choice["id"],
            MAP,
            (MAP,),
            ("baldursGate.excursion." + excursion["id"] + "." + choice["id"],),
            partial(excursionRoute, key=excursion["id"], choice_key=choice["id"]),
            classes=("Assasin",) if excursion["id"] == "algernon" else ("Wayfarer",),
            race="wandererRace" if excursion["id"] == "algernon" else "humanRace",
            sources=SOURCES,
            duration_seconds=900,
            isolated_gui=True,
        )
        for excursion in CITY_EXCURSIONS
        for choice in excursion["choices"]
    )
)

CASES += (
    RouteCase(
        "baldurs-gate-palace-basement-door",
        MAP,
        (MAP,),
        ("baldursGate.doors.palaceLockedOneWay",),
        partial(cityDoorUi, basement=True),
        classes=("Assasin",),
        race="wandererRace",
        sources=SOURCES,
        duration_seconds=900,
        isolated_gui=True,
    ),
    RouteCase(
        "baldurs-gate-north-ward-door",
        MAP,
        (MAP,),
        ("baldursGate.doors.northWardUi",),
        partial(cityDoorUi, basement=False),
        classes=("Warrior",),
        sources=SOURCES,
        duration_seconds=600,
        isolated_gui=True,
    ),
    RouteCase(
        "baldurs-gate-algernon-agility-shortfall",
        MAP,
        (MAP,),
        ("baldursGate.excursion.algernon.insufficientAgility", "baldursGate.excursion.algernon.later"),
        partial(excursionRoute, key="algernon", choice_key="later", check_shortfall=True),
        classes=("Warrior",),
        sources=SOURCES,
        duration_seconds=900,
        isolated_gui=True,
    ),
    RouteCase(
        "baldurs-gate-temple-audience-shortfall",
        MAP,
        (MAP,),
        ("baldursGate.temple.audienceShortfall",),
        templeAudienceShortfall,
        classes=("Inquisitor",),
        sources=SOURCES,
        duration_seconds=900,
        isolated_gui=True,
    ),
    RouteCase(
        "baldurs-gate-temple-utilities",
        MAP,
        (MAP,),
        ("baldursGate.temple.audience", "baldursGate.temple.donation"),
        templeUtilities,
        classes=("Inquisitor",),
        sources=SOURCES,
        duration_seconds=600,
    ),
)

CASES += (
    RouteCase(
        "baldurs-gate-native-inventory",
        MAP,
        (MAP,),
        ("baldursGate.inventory.nativeReader", "baldursGate.theft.nativeSucceeded"),
        inventoryUi,
        classes=("Assasin",),
        race="wandererRace",
        sources=SOURCES,
        duration_seconds=300,
        isolated_gui=True,
    ),
    RouteCase(
        "baldurs-gate-native-failed-theft",
        MAP,
        (MAP,),
        ("baldursGate.inventory.nativeReader", "baldursGate.theft.nativeFailed"),
        partial(inventoryUi, failed=True),
        classes=("Warrior",),
        sources=SOURCES,
        duration_seconds=300,
        isolated_gui=True,
    ),
    RouteCase(
        "baldurs-gate-native-trading",
        MAP,
        (MAP,),
        ("baldursGate.trade.nativeSell", "baldursGate.trade.nativeBuyBack"),
        tradeUi,
        classes=("Wayfarer",),
        sources=SOURCES,
        duration_seconds=600,
        isolated_gui=True,
    ),
    RouteCase(
        "baldurs-gate-native-companion-inventory",
        MAP,
        (MAP,),
        ("baldursGate.companions.nativeInventory", "baldursGate.companions.nativeItemTransfer"),
        companionInventoryUi,
        classes=("Sorcerer",),
        sources=SOURCES,
        duration_seconds=300,
        isolated_gui=True,
    ),
)

CASES += (
    RouteCase(
        "baldurs-gate-native-custody",
        MAP,
        (MAP,),
        ("baldursGate.custody.surrender", "baldursGate.custody.escapeNoReward", "baldursGate.custody.saveReload"),
        custodyUi,
        classes=("Warrior",),
        race="highlanderRace",
        sources=SOURCES + ("tests/fixtures/baldurs_gate_city_prison_source.json",),
        duration_seconds=1200,
        isolated_gui=True,
    ),
)
CASES += (
    RouteCase(
        "baldurs-gate-book08-disabled-use",
        MAP,
        (MAP,),
        ("baldursGate.book08.disabledUseNoMutation",),
        book08DisabledUse,
        classes=("Assasin",),
        race="wandererRace",
        sources=SOURCES,
        duration_seconds=300,
        isolated_gui=True,
    ),
    RouteCase(
        "baldurs-gate-degrodel-ring-name",
        MAP,
        (MAP,),
        ("baldursGate.items.degrodelRingName",),
        degrodelRingName,
        classes=("Warrior",),
        sources=SOURCES,
        isolated_gui=True,
    ),
)


CASES += (
    RouteCase(
        "baldurs-gate-native-tamoko-threaten",
        MAP,
        (MAP,),
        ("baldursGate.tamoko.final.threaten",),
        partial(tamokoFinalTopology, identity="threaten", choices=("threaten",), outcome_key="fight"),
        classes=("Warrior",),
        sources=SOURCES,
        duration_seconds=1200,
        isolated_gui=True,
    ),
    RouteCase(
        "baldurs-gate-native-tamoko-removeObstacle",
        MAP,
        (MAP,),
        ("baldursGate.tamoko.final.removeObstacle",),
        partial(
            tamokoFinalTopology,
            identity="removeObstacle",
            choices=("appealChoice", "removeObstacle"),
            outcome_key="fight",
        ),
        classes=("Warrior",),
        sources=SOURCES,
        duration_seconds=1200,
        isolated_gui=True,
    ),
    RouteCase(
        "baldurs-gate-native-tamoko-unavoidableFight",
        MAP,
        (MAP,),
        ("baldursGate.tamoko.final.unavoidableFight",),
        partial(
            tamokoFinalTopology,
            identity="unavoidableFight",
            choices=("appealChoice", "unavoidableFight"),
            outcome_key="fight",
        ),
        classes=("Warrior",),
        sources=SOURCES,
        duration_seconds=1200,
        isolated_gui=True,
    ),
    RouteCase(
        "baldurs-gate-native-tamoko-forgivingFight",
        MAP,
        (MAP,),
        ("baldursGate.tamoko.final.forgivingFight",),
        partial(
            tamokoFinalTopology,
            identity="forgivingFight",
            choices=("refuseHarm", "forgivingFight"),
            outcome_key="fight",
        ),
        classes=("Warrior",),
        sources=SOURCES,
        duration_seconds=1200,
        isolated_gui=True,
    ),
    RouteCase(
        "baldurs-gate-native-tamoko-notEnemyFight",
        MAP,
        (MAP,),
        ("baldursGate.tamoko.final.notEnemyFight",),
        partial(
            tamokoFinalTopology,
            identity="notEnemyFight",
            choices=("appealChoice", "notEnemy", "forgivingFight"),
            outcome_key="fight",
        ),
        classes=("Warrior",),
        sources=SOURCES,
        duration_seconds=1200,
        isolated_gui=True,
    ),
    RouteCase(
        "baldurs-gate-native-tamoko-philosophyPeace",
        MAP,
        (MAP,),
        ("baldursGate.tamoko.final.philosophyPeace",),
        partial(
            tamokoFinalTopology,
            identity="philosophyPeace",
            choices=("refuseHarm", "philosophy"),
            outcome_key="complete",
        ),
        classes=("Sorcerer",),
        sources=SOURCES,
        duration_seconds=1200,
        isolated_gui=True,
    ),
    RouteCase(
        "baldurs-gate-native-tamoko-notEnemyPeace",
        MAP,
        (MAP,),
        ("baldursGate.tamoko.final.notEnemyPeace",),
        partial(
            tamokoFinalTopology,
            identity="notEnemyPeace",
            choices=("appealChoice", "notEnemy", "philosophy"),
            outcome_key="complete",
        ),
        classes=("Sorcerer",),
        sources=SOURCES,
        duration_seconds=1200,
        isolated_gui=True,
    ),
)

CASES += (
    RouteCase(
        "baldurs-gate-native-early-tamoko-pair1",
        MAP,
        (MAP,),
        ("baldursGate.tamoko.early.pair1",),
        partial(
            tamokoEarlyTopology,
            identity="pair1",
            first_choices=("rejectSpy", "rejectFamily", "askRelative"),
            first_terminal=7,
            second_choices=("threaten",),
            second_terminal=12,
        ),
        classes=("Warrior",),
        sources=SOURCES + ("tests/fixtures/baldurs_gate_city_tamoko_dialogue.json",),
        duration_seconds=1200,
        isolated_gui=True,
    ),
    RouteCase(
        "baldurs-gate-native-early-tamoko-pair2",
        MAP,
        (MAP,),
        ("baldursGate.tamoko.early.pair2",),
        partial(
            tamokoEarlyTopology,
            identity="pair2",
            first_choices=("rejectSpy", "defendGorion", "endRiddles"),
            first_terminal=6,
            second_choices=("questionPromise", "refuseUnknown"),
            second_terminal=12,
        ),
        classes=("Warrior",),
        sources=SOURCES + ("tests/fixtures/baldurs_gate_city_tamoko_dialogue.json",),
        duration_seconds=1200,
        isolated_gui=True,
    ),
    RouteCase(
        "baldurs-gate-native-early-tamoko-pair3",
        MAP,
        (MAP,),
        ("baldursGate.tamoko.early.pair3",),
        partial(
            tamokoEarlyTopology,
            identity="pair3",
            first_choices=("rejectSpy", "askKnowledge", "defendGorion", "askRelative"),
            first_terminal=7,
            second_choices=("questionPromise", "promise", "mustKill"),
            second_terminal=12,
        ),
        classes=("Warrior",),
        sources=SOURCES + ("tests/fixtures/baldurs_gate_city_tamoko_dialogue.json",),
        duration_seconds=1200,
        isolated_gui=True,
    ),
    RouteCase(
        "baldurs-gate-native-early-tamoko-pair4",
        MAP,
        (MAP,),
        ("baldursGate.tamoko.early.pair4",),
        partial(
            tamokoEarlyTopology,
            identity="pair4",
            first_choices=("hearInformation", "rejectFamily", "endRiddles"),
            first_terminal=6,
            second_choices=("promise", "askHow", "mustKill"),
            second_terminal=12,
        ),
        classes=("Warrior",),
        sources=SOURCES + ("tests/fixtures/baldurs_gate_city_tamoko_dialogue.json",),
        duration_seconds=1200,
        isolated_gui=True,
    ),
    RouteCase(
        "baldurs-gate-native-early-tamoko-pair5",
        MAP,
        (MAP,),
        ("baldursGate.tamoko.early.pair5",),
        partial(
            tamokoEarlyTopology,
            identity="pair5",
            first_choices=("askIdentity", "rejectRiddles", "defendGorion", "askRelative"),
            first_terminal=7,
            second_choices=("promise", "askHow", "askDivinity", "mustKill"),
            second_terminal=12,
        ),
        classes=("Warrior",),
        sources=SOURCES + ("tests/fixtures/baldurs_gate_city_tamoko_dialogue.json",),
        duration_seconds=1200,
        isolated_gui=True,
    ),
    RouteCase(
        "baldurs-gate-native-early-tamoko-pair6",
        MAP,
        (MAP,),
        ("baldursGate.tamoko.early.pair6",),
        partial(
            tamokoEarlyTopology,
            identity="pair6",
            first_choices=("askIdentity", "listen", "defendGorion", "endRiddles"),
            first_terminal=6,
            second_choices=("promise", "askHow", "askDivinity", "askLove", "rejectRedemption"),
            second_terminal=12,
        ),
        classes=("Warrior",),
        sources=SOURCES + ("tests/fixtures/baldurs_gate_city_tamoko_dialogue.json",),
        duration_seconds=1200,
        isolated_gui=True,
    ),
    RouteCase(
        "baldurs-gate-native-early-tamoko-pair7",
        MAP,
        (MAP,),
        ("baldursGate.tamoko.early.pair7",),
        partial(
            tamokoEarlyTopology,
            identity="pair7",
            first_choices=("rejectSpy", "rejectFamily", "askRelative"),
            first_terminal=7,
            second_choices=("promise", "askHow", "askDivinity", "askLove", "trySpare", "thankForLead"),
            second_terminal=18,
        ),
        classes=("Warrior",),
        sources=SOURCES + ("tests/fixtures/baldurs_gate_city_tamoko_dialogue.json",),
        duration_seconds=1200,
        isolated_gui=True,
    ),
    RouteCase(
        "baldurs-gate-native-early-tamoko-pair8",
        MAP,
        (MAP,),
        ("baldursGate.tamoko.early.pair8",),
        partial(
            tamokoEarlyTopology,
            identity="pair8",
            first_choices=("rejectSpy", "defendGorion", "endRiddles"),
            first_terminal=6,
            second_choices=("promise", "askHow", "askDivinity", "trySpare", "promiseViolence"),
            second_terminal=19,
        ),
        classes=("Warrior",),
        sources=SOURCES + ("tests/fixtures/baldurs_gate_city_tamoko_dialogue.json",),
        duration_seconds=1200,
        isolated_gui=True,
    ),
)

CASES += (
    RouteCase(
        "baldurs-gate-native-early-tamoko-rescued",
        MAP,
        (MAP,),
        ("baldursGate.tamoko.early.rescued",),
        partial(
            tamokoEarlyTopology,
            identity="rescued",
            first_choices=("hearInformation", "defendGorion", "askRelative"),
            first_terminal=7,
            second_choices=("promise", "askHow", "askDivinity", "askLove", "trySpare", "thankForLead"),
            second_terminal=18,
            rescue_before_second=True,
        ),
        classes=("Warrior",),
        sources=SOURCES + ("tests/fixtures/baldurs_gate_city_tamoko_dialogue.json",),
        duration_seconds=1200,
        isolated_gui=True,
    ),
)

CASES += (
    RouteCase(
        "baldurs-gate-native-tamoko-philosophyFight",
        MAP,
        (MAP,),
        ("baldursGate.tamoko.final.philosophyFight",),
        partial(
            tamokoFinalTopology,
            identity="philosophyFight",
            choices=("refuseHarm", "philosophy"),
            outcome_key="fight",
            ordinary_reaction=True,
        ),
        classes=("Warrior",),
        sources=SOURCES + ("tests/fixtures/baldurs_gate_city_tamoko_dialogue.json",),
        duration_seconds=1200,
        isolated_gui=True,
    ),
)

SOURCE_BRANCHES = {
    "res/maps/baldursGate/script.py:BaldursGateTamokoJournalQuest.isCompleted": (
        "baldursGate.tamoko.early.pair1",
        "baldursGate.tamoko.early.pair2",
        "baldursGate.tamoko.early.pair3",
        "baldursGate.tamoko.early.pair4",
        "baldursGate.tamoko.early.pair5",
        "baldursGate.tamoko.early.pair6",
        "baldursGate.tamoko.early.pair7",
        "baldursGate.tamoko.early.pair8",
        "baldursGate.tamoko.early.rescued",
        "baldursGate.tamoko.final.threaten",
        "baldursGate.tamoko.final.removeObstacle",
        "baldursGate.tamoko.final.unavoidableFight",
        "baldursGate.tamoko.final.forgivingFight",
        "baldursGate.tamoko.final.notEnemyFight",
        "baldursGate.tamoko.final.philosophyPeace",
        "baldursGate.tamoko.final.notEnemyPeace",
        "baldursGate.tamoko.final.philosophyFight",
    ),
    "res/maps/baldursGate/script.py:BaldursGateDialog.canTamokoFirstMeeting": (
        "baldursGate.tamoko.early.pair1",
        "baldursGate.tamoko.early.pair2",
        "baldursGate.tamoko.early.pair3",
        "baldursGate.tamoko.early.pair4",
        "baldursGate.tamoko.early.pair5",
        "baldursGate.tamoko.early.pair6",
        "baldursGate.tamoko.early.pair7",
        "baldursGate.tamoko.early.pair8",
        "baldursGate.tamoko.early.rescued",
    ),
    "res/maps/baldursGate/script.py:BaldursGateDialog.canTamokoSecondMeeting": (
        "baldursGate.tamoko.early.pair1",
        "baldursGate.tamoko.early.pair2",
        "baldursGate.tamoko.early.pair3",
        "baldursGate.tamoko.early.pair4",
        "baldursGate.tamoko.early.pair5",
        "baldursGate.tamoko.early.pair6",
        "baldursGate.tamoko.early.pair7",
        "baldursGate.tamoko.early.pair8",
        "baldursGate.tamoko.early.rescued",
    ),
    "res/maps/baldursGate/script.py:BaldursGateDialog.discussTamokoFirstMeeting": (
        "baldursGate.tamoko.early.pair1",
        "baldursGate.tamoko.early.pair2",
        "baldursGate.tamoko.early.pair3",
        "baldursGate.tamoko.early.pair4",
        "baldursGate.tamoko.early.pair5",
        "baldursGate.tamoko.early.pair6",
        "baldursGate.tamoko.early.pair7",
        "baldursGate.tamoko.early.pair8",
        "baldursGate.tamoko.early.rescued",
    ),
    "res/maps/baldursGate/script.py:BaldursGateDialog.discussTamokoSecondMeeting": (
        "baldursGate.tamoko.early.pair1",
        "baldursGate.tamoko.early.pair2",
        "baldursGate.tamoko.early.pair3",
        "baldursGate.tamoko.early.pair4",
        "baldursGate.tamoko.early.pair5",
        "baldursGate.tamoko.early.pair6",
        "baldursGate.tamoko.early.pair7",
        "baldursGate.tamoko.early.pair8",
        "baldursGate.tamoko.early.rescued",
    ),
    "res/maps/baldursGate/script.py:BaldursGateDialog.discussTamokoEarlyMeeting": (
        "baldursGate.tamoko.early.pair1",
        "baldursGate.tamoko.early.pair2",
        "baldursGate.tamoko.early.pair3",
        "baldursGate.tamoko.early.pair4",
        "baldursGate.tamoko.early.pair5",
        "baldursGate.tamoko.early.pair6",
        "baldursGate.tamoko.early.pair7",
        "baldursGate.tamoko.early.pair8",
        "baldursGate.tamoko.early.rescued",
    ),
    "res/maps/baldursGate/script.py:BaldursGateDialog.finishTamokoEarlyTerminal": (
        "baldursGate.tamoko.early.pair1",
        "baldursGate.tamoko.early.pair2",
        "baldursGate.tamoko.early.pair3",
        "baldursGate.tamoko.early.pair4",
        "baldursGate.tamoko.early.pair5",
        "baldursGate.tamoko.early.pair6",
        "baldursGate.tamoko.early.pair7",
        "baldursGate.tamoko.early.pair8",
        "baldursGate.tamoko.early.rescued",
    ),
    "res/maps/baldursGate/script.py:BaldursGateDialog.activateTamokoEarlyLead": (
        "baldursGate.tamoko.early.pair7",
        "baldursGate.tamoko.early.pair8",
        "baldursGate.tamoko.early.rescued",
    ),
    "res/maps/baldursGate/script.py:BaldursGateDialog.canDiscussTamokoFinalMeeting": (
        "baldursGate.tamoko.final.threaten",
        "baldursGate.tamoko.final.removeObstacle",
        "baldursGate.tamoko.final.unavoidableFight",
        "baldursGate.tamoko.final.forgivingFight",
        "baldursGate.tamoko.final.notEnemyFight",
        "baldursGate.tamoko.final.philosophyPeace",
        "baldursGate.tamoko.final.notEnemyPeace",
        "baldursGate.tamoko.final.philosophyFight",
    ),
    "res/maps/baldursGate/script.py:BaldursGateDialog.discussTamokoFinalMeeting": (
        "baldursGate.tamoko.final.threaten",
        "baldursGate.tamoko.final.removeObstacle",
        "baldursGate.tamoko.final.unavoidableFight",
        "baldursGate.tamoko.final.forgivingFight",
        "baldursGate.tamoko.final.notEnemyFight",
        "baldursGate.tamoko.final.philosophyPeace",
        "baldursGate.tamoko.final.notEnemyPeace",
        "baldursGate.tamoko.final.philosophyFight",
    ),
    "res/maps/baldursGate/script.py:BaldursGateDialog.commitTamokoFinalMeeting": (
        "baldursGate.tamoko.final.threaten",
        "baldursGate.tamoko.final.removeObstacle",
        "baldursGate.tamoko.final.unavoidableFight",
        "baldursGate.tamoko.final.forgivingFight",
        "baldursGate.tamoko.final.notEnemyFight",
        "baldursGate.tamoko.final.philosophyPeace",
        "baldursGate.tamoko.final.notEnemyPeace",
        "baldursGate.tamoko.final.philosophyFight",
    ),
    "res/maps/baldursGate/script.py:BaldursGateDialog.fentenConversation": (
        "baldursGate.fenten.classicShellLot",
        "baldursGate.fenten.unfavorableDeparture",
    ),
    "res/maps/baldursGate/script.py:BaldursGateDialog.fentenShellLot": ("baldursGate.fenten.classicShellLot",),
    "res/maps/baldursGate/script.py:BaldursGateDialog.historyBringAnkhegShells": (
        "baldursGate.fenten.classicShellLot",
    ),
    "res/maps/baldursGate/script.py:BaldursGateDialog.canBringAnkhegShells": ("baldursGate.fenten.classicShellLot",),
    "res/maps/baldursGate/script.py:BaldursGateDialog.canSpeakCharmedDucalCaptive": (
        "baldursGate.palace.captiveReplies",
        "baldursGate.palace.captiveAndChest",
    ),
    "res/maps/baldursGate/script.py:BaldursGateDialog.canSpeakDucalCaptive": (
        "baldursGate.palace.captiveReplies",
        "baldursGate.palace.captiveAndChest",
    ),
    "res/maps/baldursGate/script.py:BaldursGateDialog.historyCloakwoodWorkersHeld": (
        "baldursGate.palace.captiveReplies",
    ),
    "res/maps/baldursGate/script.py:BaldursGateDialog.historyCloakwoodWorkersFreed": (
        "baldursGate.palace.captiveFreed",
    ),
    "res/maps/baldursGate/script.py:BaldursGateDialog.canChooseCloakwoodWorkersHistory": (
        "baldursGate.palace.captiveReplies",
        "baldursGate.palace.captiveFreed",
    ),
    "res/maps/baldursGate/script.py:BaldursGateUnderstandingTome.onUse": ("baldursGate.book08.disabledUseNoMutation",),
    "res/maps/baldursGate/script.py:BaldursGateCustodyQuest.isCompleted": ("baldursGate.custody.escapeNoReward",),
    "res/maps/baldursGate/script.py:BaldursGateDialog.showInventory": (
        "baldursGate.inventory.nativeReader",
        "baldursGate.items.degrodelRingName",
    ),
    "res/maps/baldursGate/script.py:BaldursGateDialog.pickPocket": (
        "baldursGate.theft.nativeSucceeded",
        "baldursGate.theft.nativeFailed",
    ),
    "res/maps/baldursGate/script.py:BaldursGateDialog.sell": ("baldursGate.trade.nativeSell",),
    "res/maps/baldursGate/script.py:BaldursGateDialog.buyBack": ("baldursGate.trade.nativeBuyBack",),
    "res/maps/baldursGate/script.py:BaldursGateDialog.inspectCompanion": ("baldursGate.companions.nativeInventory",),
    "res/maps/baldursGate/script.py:BaldursGateDialog.takeCompanionItem": (
        "baldursGate.companions.nativeItemTransfer",
    ),
    "res/maps/baldursGate/script.py:BaldursGateRegion.onEnter": ("baldursGate.regions.entered",),
    "res/maps/baldursGate/script.py:BaldursGateDialog.finishHistoryChoices": ("baldursGate.history.helped",),
    "res/maps/baldursGate/script.py:BaldursGateDialog.canFinishHistoryChoices": ("baldursGate.history.helped",),
    "res/maps/baldursGate/script.py:BaldursGateDialog.restoreStatue": ("baldursGate.quest.balduranCloak.complete",),
    "res/maps/baldursGate/script.py:BaldursGateDialog.canRestoreStatue": ("baldursGate.quest.balduranCloak.complete",),
    "res/maps/baldursGate/script.py:BaldursGateDialog.requestJalanthaAudience": (
        "baldursGate.temple.audience",
        "baldursGate.temple.audienceShortfall",
    ),
    "res/maps/baldursGate/script.py:BaldursGateDialog.donate": ("baldursGate.temple.donation",),
    "res/maps/baldursGate/script.py:BaldursGateStart.onEnter": ("baldursGate.travel.AR0800",),
    "res/maps/baldursGate/script.py:BaldursGateClock.onCreate": ("baldursGate.travel.AR0700",),
    "res/maps/baldursGate/script.py:BaldursGateClock.onTurn": ("baldursGate.travel.AR0700",),
    "res/maps/baldursGate/script.py:BaldursGateClock.restorePassageArtwork": ("baldursGate.travel.passageArtwork",),
    "res/maps/baldursGate/script.py:BaldursGatePortal.onCreate": ("baldursGate.travel.AR0700",),
    "res/maps/baldursGate/script.py:BaldursGatePortal.onTurn": ("baldursGate.travel.AR0700",),
    "res/maps/baldursGate/script.py:BaldursGatePortal.onEnter": ("baldursGate.travel.AR0700",),
    "res/maps/baldursGate/script.py:BaldursGateContainer.onEnter": ("baldursGate.ownership.exactLootAndReload",),
    **{
        "res/maps/baldursGate/script.py:BaldursGateDialog." + callback: (branch,)
        for callback, branch in (
            ("historyAldethHelped", "baldursGate.history.helped"),
            ("historyAldethKilled", "baldursGate.history.killed"),
            ("historyTenyaHelped", "baldursGate.history.helped"),
            ("historyTenyaKilled", "baldursGate.history.killed"),
            ("canCityInterlude", "baldursGate.interlude.earlyReturnRefused"),
            ("canReturnFromInterlude", "baldursGate.interlude.earlyReturnRefused"),
            ("unlock", "baldursGate.locks.picked"),
            ("force", "baldursGate.locks.forced"),
            ("open", "baldursGate.ownership.exactLootAndReload"),
            ("useKey", "baldursGate.locks.refused"),
        )
    },
}

for _quest in documents()["quests"]:
    _key = upperFirst(_quest["id"])
    _branches = tuple("baldursGate.quest." + _quest["id"] + "." + outcome["id"] for outcome in _quest["outcomes"])
    for _method in ("accept" + _key, "canAccept" + _key):
        SOURCE_BRANCHES["res/maps/baldursGate/script.py:BaldursGateDialog." + _method] = _branches
    for _outcome, _branch in zip(_quest["outcomes"], _branches):
        _action = "quest" + _key + upperFirst(_outcome["id"])
        for _method in (_action, "can" + upperFirst(_action)):
            SOURCE_BRANCHES["res/maps/baldursGate/script.py:BaldursGateDialog." + _method] = (_branch,)

for _case in generatedStoreCases():
    _store_id = _case.id.removeprefix("baldurs-gate-store-")
    _token = upperFirst(_store_id.lower())
    SOURCE_BRANCHES["res/maps/baldursGate/script.py:BaldursGateDialog.canUseStore" + _token] = _case.branches
    for _branch in _case.branches:
        SOURCE_BRANCHES["res/maps/baldursGate/script.py:BaldursGateDialog." + _branch.rsplit(".", 1)[1]] = (_branch,)

SOURCE_BRANCHES.update(
    {
        "res/maps/baldursGate/script.py:BaldursGateQuest.isCompleted": ("baldursGate.quest.petrineRing.complete",),
        "res/maps/baldursGate/script.py:BaldursGateQuest.onComplete": ("baldursGate.quest.petrineRing.complete",),
        "res/maps/baldursGate/script.py:BaldursGateDeathTrigger.trigger": ("baldursGate.quest.bherenCat.complete",),
        "res/maps/baldursGate/script.py:BaldursGateDialog.talk": (
            "baldursGate.quest.petrineRing.complete",
            "baldursGate.maltz.shop",
        ),
        "res/maps/baldursGate/script.py:BaldursGateDialog.attack": ("baldursGate.quest.bherenCat.complete",),
    }
)
for _excursion in CITY_EXCURSIONS:
    _branches = tuple(
        "baldursGate.excursion." + _excursion["id"] + "." + choice["id"] for choice in _excursion["choices"]
    )
    SOURCE_BRANCHES["res/maps/baldursGate/script.py:BaldursGateDialog.canExcursion" + upperFirst(_excursion["id"])] = (
        _branches
    )
    for _choice, _branch in zip(_excursion["choices"], _branches):
        SOURCE_BRANCHES[
            "res/maps/baldursGate/script.py:BaldursGateDialog.excursion"
            + upperFirst(_excursion["id"])
            + upperFirst(_choice["id"])
        ] = (_branch,)
for _action in ("canExcursionAlgernon", "excursionAlgernonSteal"):
    SOURCE_BRANCHES["res/maps/baldursGate/script.py:BaldursGateDialog." + _action] += (
        "baldursGate.excursion.algernon.insufficientAgility",
    )
SOURCE_BRANCHES.update(
    {
        "res/maps/baldursGate/script.py:BaldursGateDialog.pressPalaceSwitchOne": ("baldursGate.palace.twoSwitches",),
        "res/maps/baldursGate/script.py:BaldursGateDialog.pressPalaceSwitchTwo": ("baldursGate.palace.twoSwitches",),
        "res/maps/baldursGate/script.py:BaldursGateDialog.close": (
            "baldursGate.doors.openAndClose",
            "baldursGate.doors.palaceLockedOneWay",
            "baldursGate.doors.northWardUi",
        ),
        "res/maps/baldursGate/script.py:BaldursGateDialog.disarm": ("baldursGate.traps.disarmed",),
        "res/maps/baldursGate/script.py:BaldursGateDialog.cityInterlude": (
            "baldursGate.quest.cythandriaDiary.complete",
        ),
        "res/maps/baldursGate/script.py:BaldursGateDialog.returnFromInterlude": (
            "baldursGate.quest.cythandriaDiary.complete",
        ),
        "res/maps/baldursGate/script.py:BaldursGateDialog.warnNarlen": ("baldursGate.quest.narlenLookout.complete",),
        "res/maps/baldursGate/script.py:BaldursGateDialog.beginNarlenLookout": (
            "baldursGate.quest.narlenLookout.complete",
            "baldursGate.quest.narlenLookout.officerKilled",
        ),
        "res/maps/baldursGate/script.py:BaldursGateDialog.canBeginNarlenLookout": (
            "baldursGate.quest.narlenLookout.complete",
            "baldursGate.quest.narlenLookout.officerKilled",
        ),
        "res/maps/baldursGate/script.py:BaldursGatePersonTrigger.trigger": (
            "baldursGate.quest.petrineRing.refusalAndReturn",
        ),
    }
)
SOURCE_BRANCHES.update(
    {
        "res/maps/baldursGate/script.py:BaldursGateDialog." + method: (branch,)
        for method, branch in (
            ("canAskAboutRecruitment", "baldursGate.companions.nativeInventory"),
            ("canManageCompanion", "baldursGate.companions.nativeInventory"),
            ("canTakeCompanionItem", "baldursGate.companions.nativeItemTransfer"),
            ("recruit", "baldursGate.companions.fiveAndReload"),
            ("dismiss", "baldursGate.companions.dismissAndReturn"),
            ("helpAloraLookout", "baldursGate.companions.fiveAndReload"),
            ("canHelpAlora", "baldursGate.companions.fiveAndReload"),
            ("historyEldothJoined", "baldursGate.companions.fiveAndReload"),
            ("historyEldothAbsent", "baldursGate.companions.skieWithoutEldoth"),
            ("encounterQuayle", "baldursGate.companions.fiveAndReload"),
            ("waitHour", "baldursGate.companions.fiveAndReload"),
        )
    }
)


SOURCE_BRANCHES["res/maps/baldursGate/script.py:BaldursGateDialog.historyEldothJoined"] += (
    "baldursGate.history.eldothJoinedRepeat",
    "baldursGate.history.eldothAbsentRefusesJoin",
    "baldursGate.history.eldothFrozenRefusesJoin",
)
SOURCE_BRANCHES["res/maps/baldursGate/script.py:BaldursGateDialog.historyEldothAbsent"] += (
    "baldursGate.history.eldothAbsentRefusesJoin",
)
SOURCE_BRANCHES["res/maps/baldursGate/script.py:BaldursGateDialog.finishHistoryChoices"] += (
    "baldursGate.history.eldothFrozenRefusesJoin",
)


# The complete source ledger remains pending even when a representative adaptation route exists.
# Registration cannot turn a missing classic source branch into a passing native witness.
DEFENSIVE_SOURCE_BRANCHES = {
    "baldursGate.eldothGuard.spawnFailure": "Controlled setup/factory/lifetime regression (spawnFailure); source/model evidence only, never a native gameplay witness.",
    "baldursGate.eldothGuard.partialHooks": "Controlled setup/factory/lifetime regression (partialHooks); source/model evidence only, never a native gameplay witness.",
    "baldursGate.eldothGuard.partialItems": "Controlled setup/factory/lifetime regression (partialItems); source/model evidence only, never a native gameplay witness.",
    "baldursGate.eldothGuard.controllerFailure": "Controlled setup/factory/lifetime regression (controllerFailure); source/model evidence only, never a native gameplay witness.",
    "baldursGate.eldothGuard.preexistingActor": "Controlled setup/factory/lifetime regression (preexistingActor); source/model evidence only, never a native gameplay witness.",
    "baldursGate.eldothGuard.invalidSetup": "Controlled setup/factory/lifetime regression (invalidSetup); source/model evidence only, never a native gameplay witness.",
    "baldursGate.eldothGuard.missingDefinition": "Controlled setup/factory/lifetime regression (missingDefinition); source/model evidence only, never a native gameplay witness.",
    "baldursGate.eldothGuard.replacedMapException": "Controlled setup/factory/lifetime regression (replacedMapException); source/model evidence only, never a native gameplay witness.",
    "baldursGate.eldothGuard.replacedMapReturn": "Controlled setup/factory/lifetime regression (replacedMapReturn); source/model evidence only, never a native gameplay witness.",
    "baldursGate.eldothGuard.cleanupFailure": "Controlled setup/factory/lifetime regression (cleanupFailure); source/model evidence only, never a native gameplay witness.",
    "baldursGate.eldothGuard.reentrantRoster": "Controlled setup/factory/lifetime regression (reentrantRoster); source/model evidence only, never a native gameplay witness.",
    "baldursGate.eldothGuard.reentrantHistory": "Controlled setup/factory/lifetime regression (reentrantHistory); source/model evidence only, never a native gameplay witness.",
    "baldursGate.eldothGuard.otherHistoryChoice": "Controlled setup/factory/lifetime regression (otherHistoryChoice); source/model evidence only, never a native gameplay witness.",
    "baldursGate.eldothGuard.replacedActor": "Controlled setup/factory/lifetime regression (replacedActor); source/model evidence only, never a native gameplay witness.",
    "baldursGate.eldothGuard.existingRosterEntry": "Controlled setup/factory/lifetime regression (existingRosterEntry); source/model evidence only, never a native gameplay witness.",
    "baldursGate.eldothGuard.nestedRecruitment": "Controlled setup/factory/lifetime regression (nestedRecruitment); source/model evidence only, never a native gameplay witness.",
    "baldursGate.eldothGuard.independentClock": "Controlled setup/factory/lifetime regression (independentClock); source/model evidence only, never a native gameplay witness.",
    "baldursGate.eldothGuard.finalSetterGuardRelease": "Controlled setup/factory/lifetime regression (finalSetterGuardRelease); source/model evidence only, never a native gameplay witness.",
    "baldursGate.eldothGuard.ownerRelease": "Controlled setup/factory/lifetime regression (ownerRelease); source/model evidence only, never a native gameplay witness.",
    "res/maps/baldursGate/script.py:BaldursGatePortal.onDestroy": "Connector teardown unregisters its owned edge; the named source/model regression gives no native gameplay credit.",
}

PENDING_GAMEPLAY_OBLIGATIONS = {
    "baldursGate.source."
    + entry["id"]: {
        "map": MAP,
        "sourceId": entry["id"],
        "ledger": "tests/fixtures/baldurs_gate_city_ledger.json",
        "implementationStatus": entry["implementation"]["status"],
        "reason": "Original-city parity and native source-outcome evidence remain pending; " + "; ".join(entry["gaps"]),
    }
    for entry in json.loads((ROOT / "tests/fixtures/baldurs_gate_city_ledger.json").read_text(encoding="utf-8"))[
        "entries"
    ]
    if entry["implementation"]["status"] != "excluded"
}

TAMOKO_COMPATIBILITY_CONTRACTS = {
    "res/maps/baldursGate/script.py:BaldursGateDialog.acceptCythandriaDiary": "Legacy saved options cannot accept the optional diary lead; the full informed sequence owns new admission.",
    "res/maps/baldursGate/script.py:BaldursGateDialog.canAcceptCythandriaDiary": "The removed generic admission option remains a denied compatibility condition, not a natural UI branch.",
}
for _compatibility in TAMOKO_COMPATIBILITY_CONTRACTS:
    del SOURCE_BRANCHES[_compatibility]
DEFENSIVE_SOURCE_BRANCHES.update(TAMOKO_COMPATIBILITY_CONTRACTS)

SEVEN_SUNS_WARNING_ACTOR = "cityAr0601Actor2"
SEVEN_SUNS_WARNING_LEAD = "citySevenSunsWarningLead"
SEVEN_SUNS_WARNING_PREFIX = "baldursGate.sevenSunsWarning."
SEVEN_SUNS_WARNING_PATHS = (
    (0, 7, 9),
    (0, 8, 16),
    (1, 3, 15),
    (1, 4, 9),
    (1, 5, 16),
    (1, 6, 16),
    (2, 3, 15),
    (2, 4, 9),
    (2, 6, 16),
)
SEVEN_SUNS_WARNING_CONTROLS = (
    "cityAr0601Actor1",
    "cityAr0601Actor3",
    "cityAr0602Actor1",
    "cityAr0602Actor2",
    "cityAr0603Actor1",
    "cityAr0603Actor2",
)
SEVEN_SUNS_WARNING_COMMON = tuple(
    SEVEN_SUNS_WARNING_PREFIX + name
    for name in (
        "exactIdentity",
        "retiredOwned",
        "journalVisible",
        "saveReload",
        "repeatRefused",
        "noCombatOrReward",
    )
)


def sevenSunsGlobals(d):
    values = read(d, d.game_map, "plugin_citySourceGlobals", {})
    d.test.assertIsInstance(values, dict)
    scope = values.get("GLOBAL", {})
    d.test.assertIsInstance(scope, dict)
    return scope


def sevenSunsGlobal(d, name):
    matches = [value for key, value in sevenSunsGlobals(d).items() if key.casefold() == name.casefold()]
    d.test.assertLessEqual(len(matches), 1, "Ambiguous source-global spelling")
    value = matches[0] if matches else 0
    d.test.assertIs(type(value), int)
    return value


def sevenSunsReceipt(d):
    receipt = read(d, d.game_map, "plugin_citySevenSunsWarningState", {})
    d.test.assertIsInstance(receipt, dict)
    d.test.assertNotEqual("pending", receipt.get("status"), "An uncertain admitted retirement is not route success")
    return receipt


def sevenSunsOwned(d, actor, *, include_handles=False):
    """Read the actual selected owner's possessions; handles are compared only before reload."""
    from tests.gameplay_branch_driver import canonicalNativeState

    bag, equipment, effects = d.call(actor, "getItems"), d.call(actor, "getEquipped"), d.call(actor, "getEffects")
    d.test.assertLessEqual(len(bag) + len(equipment) + len(effects), 256)
    items = {item["__handle__"]: item for item in [*bag, *(item for item in equipment.values() if item)]}
    records = []
    for handle, item in items.items():
        row = {
            "name": d.call(item, "getName"),
            "typeId": d.call(item, "getTypeId"),
            "properties": canonicalNativeState(d.properties(item)),
        }
        if include_handles:
            row["handle"] = handle
        records.append(row)
    effect_rows = [
        {
            "name": d.call(effect, "getName"),
            "typeId": d.call(effect, "getTypeId"),
            "properties": canonicalNativeState(d.properties(effect)),
            **({"handle": effect["__handle__"]} if include_handles else {}),
        }
        for effect in effects
    ]
    return {
        "name": d.call(actor, "getName"),
        "typeId": d.call(actor, "getTypeId"),
        "source": {
            key: d.call(actor, "getStringProperty", key)
            for key in ("sourceActor", "sourceCreature", "sourceArea", "sourceDialogue")
        },
        "hp": d.call(actor, "getHp"),
        "mana": d.call(actor, "getMana"),
        "gold": d.call(actor, "getGold"),
        "items": sorted(records, key=lambda row: (row["name"], row["typeId"])),
        "bag": sorted(d.call(item, "getName") for item in bag),
        "equipped": {slot: d.call(item, "getName") for slot, item in equipment.items() if item},
        "effects": sorted(effect_rows, key=lambda row: (row["name"], row["typeId"])),
    }


def sevenSunsControls(d):
    return {name: sevenSunsOwned(d, d.object(name)) for name in SEVEN_SUNS_WARNING_CONTROLS}


def sevenSunsNoPlotCredit(d):
    return {
        "resources": resources(d),
        "deaths": read(d, d.game_map, "plugin_cityDeaths", {}),
        "combat": {area: d.flag("plugin_cityCombatObserved_" + area) for area in ("AR0601", "AR0602", "AR0603")},
        "scarInvestigation": state(d, "scarSevenSuns"),
        "scarRescue": state(d, "scarDoppelgangers"),
        "investigatedFlag": d.flag("plugin_cityFlag_sevenSunsInvestigated"),
        "completedQuests": tuple(sorted(d.questNames(completed=True))),
    }


def sevenSunsJournal(d):
    gui = d.enableIsolatedGui()
    quests = [quest for quest in d.call(d.player, "getQuests") if d.call(quest, "getTypeId") == SEVEN_SUNS_WARNING_LEAD]
    d.test.assertEqual(1, len(quests), "The actual player must own one visible warning lead")
    note = quests[0]
    d.test.assertFalse(d.call(note, "isCompleted"))
    d.test.assertEqual(1, d.call(note, "getNumericProperty", "questJournalVersion"))
    d.test.assertEqual(MAP, d.call(note, "getStringProperty", "questJournalOrigin"))
    objective = d.call(note, "getObjective")
    d.test.assertIn("shapechangers", objective)
    d.test.assertNotIn(SEVEN_SUNS_WARNING_LEAD, d.questNames(completed=True))
    handler = d.call(d.game, "getGuiHandler")
    panel = d.call(handler, "openPanel", "questPanel")
    d.pump()
    d.test.assertEqual(panel, d.nativePanel("CGameQuestPanel"))
    text = d.call(panel, "getText", gui)
    d.test.assertIn("Seven Suns: a merchant's warning", text)
    d.test.assertIn(objective, text, "The real native journal panel must show the owned lead")
    d.call(panel, "keyboardEvent", gui, 768, 27)
    d.pump()
    d.test.assertIsNone(d.call(panel, "getParent"))
    return {"id": SEVEN_SUNS_WARNING_LEAD, "objective": objective, "nativePanelText": text}


def sevenSunsPrefixCancel(d, prefix, *, forbidden=()):
    return d.chooseUi(
        SEVEN_SUNS_WARNING_ACTOR + "Dialog",
        "talk",
        dialogue_choices=[str(edge) for edge in prefix],
        cancel_after_dialogue_choices=True,
        forbidden_choice_ids=forbidden,
    )


def sevenSunsWarningRoute(d, *, path, prepare_tour=False, cancellation_controls=False):
    """Real travel and native choices only; every source-global value is earned through this dialogue."""
    start(d)
    planner = QuestRoute(d)
    planner.contact(SEVEN_SUNS_WARNING_ACTOR)
    d.test.assertEqual("AR0601", currentArea(d))
    actor = d.object(SEVEN_SUNS_WARNING_ACTOR)
    source = {
        key: d.call(actor, "getStringProperty", key)
        for key in ("sourceActor", "sourceArea", "sourceCreature", "sourceDialogue")
    }
    d.test.assertEqual(
        {
            "sourceActor": "AR0601#actor2",
            "sourceArea": "AR0601",
            "sourceCreature": "DOPPSM",
            "sourceDialogue": "DOPPSM",
        },
        source,
    )
    d.test.assertEqual(0, sevenSunsGlobal(d, "AskedForTour"), "This case starts a fresh authored game")
    d.test.assertNotIn(SEVEN_SUNS_WARNING_LEAD, d.questNames())
    before_owned = sevenSunsOwned(d, actor)
    before_plot, controls = sevenSunsNoPlotCredit(d), sevenSunsControls(d)
    d.check(SEVEN_SUNS_WARNING_PREFIX + "exactIdentity", True, actor=source, reachedByNaturalTravel=True)

    if cancellation_controls:
        untouched = (
            sevenSunsGlobals(d),
            sevenSunsReceipt(d),
            d.call(actor, "getNumericProperty", "plugin_cityTalkCount"),
        )
        first_cancel = sevenSunsPrefixCancel(d, ())
        d.test.assertEqual(
            untouched,
            (sevenSunsGlobals(d), sevenSunsReceipt(d), d.call(actor, "getNumericProperty", "plugin_cityTalkCount")),
        )
        for prefix in ((0,), (2,)):
            witness = sevenSunsPrefixCancel(d, prefix, forbidden=("5",) if prefix == (2,) else ())
            d.test.assertEqual(list(prefix), sevenSunsReceipt(d)["edges"])
            d.test.assertEqual("active", sevenSunsReceipt(d)["status"])
            d.test.assertFalse(sevenSunsReceipt(d)["journal"])
            d.test.assertEqual(2, sevenSunsGlobal(d, "CheckedSevenSuns"))
            d.test.assertEqual(0, sevenSunsGlobal(d, "AskedForTour"))
            d.test.assertIsNotNone(d.object(SEVEN_SUNS_WARNING_ACTOR))
            d.test.assertNotIn(SEVEN_SUNS_WARNING_LEAD, d.questNames())
            d.test.assertEqual(before_owned, sevenSunsOwned(d, d.object(SEVEN_SUNS_WARNING_ACTOR)))
            d.test.assertEqual(before_plot, sevenSunsNoPlotCredit(d))
        d.check(
            SEVEN_SUNS_WARNING_PREFIX + "prefixCancel", True, firstNativeCancel=first_cancel, finalNativeCancel=witness
        )
        d.check(SEVEN_SUNS_WARNING_PREFIX + "conditionalRefused", True, nativeChoiceIds=witness["cancelledChoiceIds"])

    if prepare_tour:
        witness = sevenSunsPrefixCancel(d, (1,))
        d.test.assertEqual([1], sevenSunsReceipt(d)["edges"])
        d.test.assertEqual(1, sevenSunsGlobal(d, "AskedForTour"))
        d.test.assertEqual(2, sevenSunsGlobal(d, "CheckedSevenSuns"))
        d.test.assertFalse(sevenSunsReceipt(d)["journal"])
        d.test.assertIsNotNone(d.object(SEVEN_SUNS_WARNING_ACTOR))
        d.test.assertNotIn(SEVEN_SUNS_WARNING_LEAD, d.questNames())
        d.check(SEVEN_SUNS_WARNING_PREFIX + "tourCancelReopen", True, nativeCancel=witness, actualSourcePrefix=[1])

    prefix_receipt, source_globals = sevenSunsReceipt(d), sevenSunsGlobals(d)
    d.saveAndReload("city-seven-suns-before-warning")
    d.test.assertEqual(prefix_receipt, sevenSunsReceipt(d))
    d.test.assertEqual(source_globals, sevenSunsGlobals(d))
    d.test.assertEqual(before_owned, sevenSunsOwned(d, d.object(SEVEN_SUNS_WARNING_ACTOR)))
    d.test.assertEqual(before_plot, sevenSunsNoPlotCredit(d))
    actor = d.object(SEVEN_SUNS_WARNING_ACTOR)
    actual_handle, owned_handles = actor["__handle__"], sevenSunsOwned(d, actor, include_handles=True)
    talks = d.call(actor, "getNumericProperty", "plugin_cityTalkCount")
    turn = d.call(d.game_map, "getTurn")
    completed = d.chooseUi(
        SEVEN_SUNS_WARNING_ACTOR + "Dialog", "talk", dialogue_choices=[str(edge) for edge in path[:2]]
    )
    receipt = sevenSunsReceipt(d)
    d.test.assertEqual(list(path), receipt["edges"], "Actual native committed source transitions")
    d.test.assertEqual("retired", receipt["status"])
    d.test.assertEqual(path[-1], receipt["lastEdge"])
    d.test.assertTrue(receipt["journal"])
    expected_tour = 1 if path[0] == 1 or prepare_tour else 0
    d.test.assertEqual(expected_tour, sevenSunsGlobal(d, "AskedForTour"))
    d.test.assertEqual(2, sevenSunsGlobal(d, "CheckedSevenSuns"))
    d.test.assertEqual({"AskedForTour": expected_tour, "CheckedSevenSuns": 2}, receipt["globals"])
    expected_globals = dict(source_globals)
    global_updates = [("CheckedSevenSuns", 2)]
    if path[0] == 1:
        global_updates.insert(0, ("AskedForTour", 1))
    for name, value in global_updates:
        key = next((key for key in expected_globals if key.casefold() == name.casefold()), name)
        expected_globals[key] = value
    d.test.assertEqual(expected_globals, sevenSunsGlobals(d), "Unrelated shared globals must remain unchanged")
    d.test.assertEqual(turn, d.call(d.game_map, "getTurn"), "The warning must not manufacture a map/combat turn")
    retired = d.call(d.object("cityClock"), "getObjectProperty", "plugin_citySevenSunsWarningActor")
    d.test.assertIsNotNone(retired)
    d.test.assertEqual(actual_handle, retired["__handle__"], "Retirement must retain the selected native actor")
    d.test.assertIsNone(d.object(SEVEN_SUNS_WARNING_ACTOR, required=False))
    d.test.assertTrue(d.call(retired, "isAlive"))
    d.test.assertEqual(talks + 1, d.call(retired, "getNumericProperty", "plugin_cityTalkCount"))
    d.test.assertEqual(owned_handles, sevenSunsOwned(d, retired, include_handles=True))
    d.test.assertEqual(before_plot, sevenSunsNoPlotCredit(d))
    d.test.assertEqual(controls, sevenSunsControls(d), "Other Seven Suns lineages must remain untouched")
    journal = sevenSunsJournal(d)
    d.check(SEVEN_SUNS_WARNING_PREFIX + "retiredOwned", True, sourceActor=source, actualHandle=actual_handle)
    d.check(SEVEN_SUNS_WARNING_PREFIX + "journalVisible", True, **journal)
    d.check(SEVEN_SUNS_WARNING_PREFIX + "noCombatOrReward", True, before=before_plot, after=sevenSunsNoPlotCredit(d))
    d.check(SEVEN_SUNS_WARNING_PREFIX + "path." + "_".join(map(str, path)), True, nativeUi=completed, receipt=receipt)
    for edge in receipt["edges"]:
        d.check(SEVEN_SUNS_WARNING_PREFIX + "edge." + str(edge), True, actualCommittedEdges=receipt["edges"])

    d.test.assertFalse(d.condition(SEVEN_SUNS_WARNING_ACTOR + "Dialog", "canInteract"))
    d.saveAndReload("city-seven-suns-after-warning")
    d.test.assertEqual(receipt, sevenSunsReceipt(d))
    d.test.assertIsNone(d.object(SEVEN_SUNS_WARNING_ACTOR, required=False))
    retired = d.call(d.object("cityClock"), "getObjectProperty", "plugin_citySevenSunsWarningActor")
    d.test.assertIsNotNone(retired)
    d.test.assertTrue(d.call(retired, "isAlive"))
    d.test.assertEqual(before_owned, sevenSunsOwned(d, retired))
    d.test.assertEqual(before_plot, sevenSunsNoPlotCredit(d))
    d.test.assertEqual(controls, sevenSunsControls(d))
    d.test.assertEqual(journal, sevenSunsJournal(d))
    d.test.assertFalse(d.condition(SEVEN_SUNS_WARNING_ACTOR + "Dialog", "canInteract"))
    d.check(SEVEN_SUNS_WARNING_PREFIX + "saveReload", True, beforeAndAfterRetirement=True, actualReceipt=receipt)
    d.check(SEVEN_SUNS_WARNING_PREFIX + "repeatRefused", True, unavailableAfterReload=True, liveRetainedActor=True)


def sevenSunsWarningCases():
    from tests.gameplay_branch_types import PLAYER_CLASSES

    sources = SOURCES + ("tests/fixtures/baldurs_gate_seven_suns_warning.json",)
    cases = []
    for index, path in enumerate(SEVEN_SUNS_WARNING_PATHS):
        branches = SEVEN_SUNS_WARNING_COMMON + (SEVEN_SUNS_WARNING_PREFIX + "path." + "_".join(map(str, path)),)
        branches += tuple(SEVEN_SUNS_WARNING_PREFIX + "edge." + str(edge) for edge in path)
        cases.append(
            RouteCase(
                "baldurs-gate-seven-suns-warning-" + "-".join(map(str, path)),
                MAP,
                (MAP,),
                branches,
                partial(sevenSunsWarningRoute, path=path),
                classes=(PLAYER_CLASSES[index % len(PLAYER_CLASSES)],),
                sources=sources,
                duration_seconds=1200,
                isolated_gui=True,
            )
        )
    for suffix, path, options, extra in (
        ("tour-cancel-reopen", (2, 5, 16), {"prepare_tour": True}, ("tourCancelReopen",)),
        ("prefix-cancel", (0, 8, 16), {"cancellation_controls": True}, ("prefixCancel", "conditionalRefused")),
    ):
        branches = SEVEN_SUNS_WARNING_COMMON + (SEVEN_SUNS_WARNING_PREFIX + "path." + "_".join(map(str, path)),)
        branches += tuple(SEVEN_SUNS_WARNING_PREFIX + "edge." + str(edge) for edge in path)
        branches += tuple(SEVEN_SUNS_WARNING_PREFIX + branch for branch in extra)
        cases.append(
            RouteCase(
                "baldurs-gate-seven-suns-warning-" + suffix,
                MAP,
                (MAP,),
                branches,
                partial(sevenSunsWarningRoute, path=path, **options),
                classes=("Wayfarer",),
                sources=sources,
                duration_seconds=1200,
                isolated_gui=True,
            )
        )
    return tuple(cases)


CASES += sevenSunsWarningCases()
_warning_branches = tuple(sorted({branch for case in sevenSunsWarningCases() for branch in case.branches}))
for _callback in ("talk", "conversationSevenSunsWarning", "isSevenSunsWarningActor", "validSevenSunsWarningView"):
    _identity = "res/maps/baldursGate/script.py:BaldursGateDialog." + _callback
    SOURCE_BRANCHES[_identity] = tuple(dict.fromkeys((*SOURCE_BRANCHES.get(_identity, ()), *_warning_branches)))
SOURCE_BRANCHES["res/maps/baldursGate/script.py:BaldursGateSevenSunsWarningLeadQuest.isCompleted"] = (
    SEVEN_SUNS_WARNING_PREFIX + "journalVisible",
)
PENDING_GAMEPLAY_OBLIGATIONS.update(
    {
        SEVEN_SUNS_WARNING_PREFIX
        + "originalSourceAndExternalEntries": {
            "map": MAP,
            "sourceId": "DOPPSM.DLG:behavior",
            "ledger": "tests/fixtures/baldurs_gate_city_ledger.json",
            "implementationStatus": "partial",
            "reason": "Original-source authentication and INITDLG/external states4-6/SSUNGU evidence remain pending.",
        },
        SEVEN_SUNS_WARNING_PREFIX
        + "nativeOwnerAcceptance": {
            "map": MAP,
            "sourceId": "AR0601#actor2",
            "ledger": "tests/fixtures/baldurs_gate_city_ledger.json",
            "implementationStatus": "partial",
            "reason": "Native route evidence remains pending: current-binary natural UI/save-reload, selected CI/coverage and owner visual acceptance remain required.",
        },
    }
)


SEVEN_SUNS_MERCHANT_PREFIX = "baldursGate.sevenSunsMerchants."
SEVEN_SUNS_MERCHANT_LINEAGES = ("cityAr0601Actor1", "cityAr0601Actor3", "cityAr0602Actor1", "cityAr0602Actor2")
SEVEN_SUNS_MERCHANT_PATHS = (
    (0, (0, 3)),
    (0, (1, 4, 8)),
    (0, (1, 5, 9, 7)),
    (0, (1, 5, 10, 8)),
    (0, (1, 5, 11, 12)),
    (0, (1, 6, 7)),
    (0, (2, 7)),
    (7, (13, 16)),
    (7, (14, 17)),
    (7, (15, 17)),
    (10, (18, 21)),
    (10, (19, 22)),
    (10, (20, 23)),
)
SEVEN_SUNS_MERCHANT_COMMON = tuple(
    SEVEN_SUNS_MERCHANT_PREFIX + name
    for name in ("identity", "sourceCount", "sourceEdges", "saveReload", "coordinatorTrace")
)


def merchantState(d):
    value = read(d, d.game_map, "plugin_citySevenSunsMerchantState", {})
    d.test.assertIsInstance(value, dict)
    if value:
        d.test.assertEqual(1, value["version"])
        d.test.assertIsInstance(value["actors"], dict)
    return value


def merchantRow(d, lineage):
    row = merchantState(d).get("actors", {}).get(lineage, {})
    d.test.assertIsInstance(row, dict)
    d.test.assertNotEqual("pending", row.get("status"), "An uncertain replacement is not route success")
    return row


def merchantProtectedControls(d):
    return {
        name: sevenSunsOwned(d, d.object(name)) for name in ("cityAr0601Actor2", "cityAr0603Actor1", "cityAr0603Actor2")
    }


def merchantTraceCursor(d):
    d.assertNativeCombatOutcomes()
    return {"positions": {}, "sequence": d._combat_trace_seq}


def merchantNaturalTurn(d, trace):
    """Commit a normal neighboring move and read the actual native coordinator event."""
    from tests.gameplay_branch_driver import readNewNativeTrace

    origin, area = d.coords(), currentArea(d)
    before_turn = d.call(d.game_map, "getTurn")
    walkable, portals = cityMovementCells()
    candidates = ((origin[0] + dx, origin[1] + dy, origin[2]) for dx, dy in ((1, 0), (0, 1), (-1, 0), (0, -1)))
    destination = next(
        (point for point in candidates if point in walkable and point not in portals and d.canStep(point)), None
    )
    d.test.assertIsNotNone(destination, "The authored player needs a real neighboring move for source scheduling")
    d.navigateCoords(destination, limit=128)
    d.test.assertEqual(destination, d.coords())
    d.test.assertEqual(area, currentArea(d))
    after_turn = d.call(d.game_map, "getTurn")
    d.test.assertGreater(after_turn, before_turn)
    records = readNewNativeTrace(d.trace_path, trace["positions"], trace["sequence"])
    if records:
        trace["sequence"] = records[-1]["seq"]
    rows = [row for row in records if row.get("event") == "seven_suns_merchants_settle"]
    d.test.assertTrue(rows, "A real city coordinator turn must emit its owned native settlement trace")
    for row in rows:
        d.test.assertEqual(1, row["capabilityVersion"])
        d.test.assertIn(row["status"], ("settled", "retry"))
        d.test.assertEqual(area, row["area"])
        d.test.assertIs(type(row["checked"]), int)
        d.test.assertIs(type(row["replaced"]), int)
        d.test.assertTrue(0 <= row["checked"] <= 4 and 0 <= row["replaced"] <= 4)
        d.test.assertTrue(before_turn <= row["turn"] <= after_turn)
        d.test.assertIs(row["attackRevealSupported"], False)
    return rows


def merchantStockCertificate(d, actor, lineage):
    """Validate constructor provenance and inspect current ownership without replaying pristine state."""
    text = d.call(actor, "getStringProperty", "plugin_citySevenSunsStock")
    d.test.assertTrue(text.startswith("city-json:"))
    receipt = decodeCityData(text)
    d.test.assertEqual(
        (1, lineage, currentArea(d), "DOPPSS"),
        tuple(receipt[key] for key in ("version", "lineage", "area", "creature")),
    )
    d.test.assertIs(receipt["originalParity"], False)
    d.test.assertIs(receipt["itemAbilitiesEstablished"], False)
    d.test.assertTrue(1 <= len(receipt["rolls"]) <= 3)
    families = {"RNDTRE05": 5, "RNDMAG01": 1, "RNDMAG02": 2, "RNDSCR01": 1, "RNDSCR02": 2, "RNDSCR03": 3}
    for roll in receipt["rolls"]:
        d.test.assertIn(roll["family"], families)
        d.test.assertEqual(families[roll["family"]], roll["row"])
        d.test.assertTrue(1 <= roll["column"] <= 20)
        d.test.assertIsInstance(roll["token"], str)
    bag, equipped = d.call(actor, "getItems"), d.call(actor, "getEquipped")
    actual = {item["__handle__"]: item for item in [*bag, *(item for item in equipped.values() if item)]}
    by_name = {d.call(item, "getName"): item for item in actual.values()}
    d.test.assertEqual(len(actual), len(by_name))
    d.test.assertEqual(len(receipt["owned"]), len({row["name"] for row in receipt["owned"]}))
    d.test.assertEqual(1, sum(row["role"] == "weapon" for row in receipt["owned"]))
    for row in receipt["owned"]:
        d.test.assertIn(row["role"], ("weapon", "treasure"))
        d.test.assertIs(type(row["quantity"]), int)
        d.test.assertGreater(row["quantity"], 0)
        d.test.assertEqual(3, len(row["charges"]))
        d.test.assertTrue(all(type(value) is int and value >= 0 for value in row["charges"]))
        d.test.assertIs(type(row["undroppable"]), bool)
        d.test.assertFalse(row["sourceCode"].upper().startswith(("RNDTRE", "RNDMAG", "RNDSCR", "RNDWEP", "RNDEQU")))
        if row["role"] == "weapon":
            d.test.assertEqual(("citySevenSunsDoppssWeapon", "S1-12"), (row["resourceId"], row["sourceCode"]))
        if row["name"] in by_name:
            item = by_name[row["name"]]
            d.test.assertEqual(row["resourceId"], d.call(item, "getTypeId"))
            d.test.assertEqual(row["sourceCode"], d.call(item, "getStringProperty", "plugin_citySourceItem"))
    for item in actual.values():
        code = d.call(item, "getStringProperty", "plugin_citySourceItem")
        d.test.assertFalse(code.upper().startswith(("RNDTRE", "RNDMAG", "RNDSCR", "RNDWEP", "RNDEQU")))
        d.test.assertGreaterEqual(d.call(item, "getNumericProperty", "plugin_cityQuantity"), 0)
        charges = read(d, item, "plugin_cityCharges", [0, 0, 0])
        d.test.assertEqual(3, len(charges))
        d.test.assertTrue(all(type(value) is int and value >= 0 for value in charges))
    outcome = receipt["outcome"]
    d.test.assertIn(outcome["kind"], ("none", "gold", "item", "missing"))
    treasure = [row for row in receipt["owned"] if row["role"] == "treasure"]
    if outcome["kind"] == "item":
        d.test.assertEqual(1, len(treasure))
        d.test.assertEqual(
            (outcome["code"], outcome["quantity"], outcome["charges"]),
            tuple(treasure[0][key] for key in ("sourceCode", "quantity", "charges")),
        )
    else:
        d.test.assertEqual([], treasure)
    native = {
        "hpMax": 28,
        "initialHp": 28,
        "mana": 0,
        "killXp": 420,
        "dmgMin": 1,
        "dmgMax": 12,
        "hit": 75,
        "damage": 0,
        "crit": 0,
    }
    d.test.assertEqual(native, receipt["native"])
    return receipt


def merchantConversation(d, lineage, path):
    choices = [str(edge) for edge in path if edge not in (3, 7, 8, 12, 16, 17, 21, 22, 23)]
    old_turn = d.call(d.game_map, "getTurn")
    witness = d.chooseUi(lineage + "Dialog", "talk", dialogue_choices=choices)
    row = merchantRow(d, lineage)
    d.test.assertEqual("closed", row["status"])
    d.test.assertEqual(list(path), row["edges"])
    d.test.assertEqual(path[-1], row["lastEdge"])
    d.test.assertEqual(
        old_turn, d.call(d.game_map, "getTurn"), "Dialogue is separate from the source script scheduling turn"
    )
    return witness


def merchantAwaitReplacement(d, lineage, trace):
    records = []
    for _ in range(4):
        records.extend(merchantNaturalTurn(d, trace))
        if merchantRow(d, lineage).get("status") == "replaced":
            return records
    d.test.fail(("Four actual movement turns did not settle a reviewed eligible merchant", lineage, records))


def merchantReplacement(d, lineage, old_handle, old_owned):
    clock = d.object("cityClock")
    old = d.call(clock, "getObjectProperty", "plugin_citySevenSunsMerchantOld_" + lineage)
    new = d.call(clock, "getObjectProperty", "plugin_citySevenSunsMerchantNew_" + lineage)
    d.test.assertEqual(old_handle, old["__handle__"])
    d.test.assertIsNotNone(new)
    d.test.assertNotEqual(old["__handle__"], new["__handle__"])
    d.test.assertTrue(d.call(old, "isAlive"))
    if d.call(new, "isAlive"):
        d.test.assertEqual(new, d.object(lineage))
    else:
        d.test.assertIsNone(d.object(lineage, required=False))
        d.test.assertEqual(new, d.call(clock, "getObjectProperty", "plugin_cityCorpse_" + lineage))
    d.test.assertEqual(old_owned, sevenSunsOwned(d, old, include_handles=True))
    d.test.assertEqual("DOPMER", d.call(old, "getStringProperty", "sourceCreature"))
    d.test.assertEqual("DOPPSS", d.call(new, "getStringProperty", "sourceCreature"))
    for key in ("sourceActor", "sourceArea", "simulationRegion"):
        d.test.assertEqual(d.call(old, "getStringProperty", key), d.call(new, "getStringProperty", key))
    d.test.assertFalse(d.call(new, "isNpc"))
    d.test.assertEqual(255, d.call(new, "getNumericProperty", "sourceAllegiance"))
    row = merchantRow(d, lineage)
    d.test.assertEqual("replaced", row["status"])
    certificate = merchantStockCertificate(d, new, lineage)
    d.test.assertEqual(certificate, row["stock"])
    return old, new, certificate


def merchantNoOldCredit(d, before):
    after = sevenSunsNoPlotCredit(d)
    for key in ("scarInvestigation", "scarRescue", "investigatedFlag", "completedQuests"):
        d.test.assertEqual(before[key], after[key], "Replacement does not complete a Scar quest")
    for name, death in after["deaths"].items():
        if name in SEVEN_SUNS_MERCHANT_LINEAGES:
            d.test.assertNotEqual("DOPMER", death.get("creature"), "Quiet old retirement must not emit a death")
    d.assertNativeCombatOutcomes()
    return after


def merchantPrerequisiteTalk(d, lineage, *, reveal=False):
    if not reveal and lineage in read(d, d.game_map, "plugin_cityTalked", {}):
        return None
    actor = d.object(lineage)
    count = d.call(actor, "getNumericProperty", "plugin_cityDopmerTalkCount")
    d.test.assertTrue(0 <= count <= 2, "A natural prerequisite cannot manufacture another source conversation entry")
    path = ((1, 5, 11, 12), (14, 17), (18, 21))[count] if reveal else ((0, 3), (13, 16), (18, 21))[count]
    witness = merchantConversation(d, lineage, path)
    if not d.case.collect_combat_loot:
        # Closing the conversation leaves the GUI attached. The next synchronous map turn
        # would block inside any NPC's onEnter dialog. Resume the quest from a real checkpoint.
        row = merchantRow(d, lineage)
        talked = read(d, d.game_map, "plugin_cityTalked", {})
        d.test.assertIn(lineage, talked)
        d.saveAndReload("city-merchant-prerequisite-" + lineage)
        d.test.assertIsNone(d.call(d.game, "getGui"))
        d.test.assertEqual(row, merchantRow(d, lineage))
        d.test.assertEqual(talked, read(d, d.game_map, "plugin_cityTalked", {}))
    return witness


def merchantRevealForFloor(d, area):
    """Use actual dialogue when needed, then retain the existing real hostile-fight loop."""
    eligible = [
        name
        for name in SEVEN_SUNS_MERCHANT_LINEAGES
        if documents()["config"][name]["properties"]["sourceArea"] == area
        and d.object(name, required=False)
        and d.call(d.object(name), "getStringProperty", "sourceCreature") == "DOPMER"
    ]
    if not eligible:
        return
    if sevenSunsGlobal(d, "Doppleganger") != 1:
        QuestRoute(d).contact(eligible[0])
        merchantPrerequisiteTalk(d, eligible[0], reveal=True)
    trace = merchantTraceCursor(d)
    merchantAwaitReplacement(d, eligible[0], trace)


def merchantResultOwner(d, lineage, reveals):
    clock = d.object("cityClock")
    key = "plugin_citySevenSunsMerchantNew_" + lineage
    replacement = d.call(clock, "getObjectProperty", key) if key in d.properties(clock) else None
    d.test.assertEqual(reveals, replacement is not None, "The retained replacement must match the dialogue outcome")
    return replacement or d.object(lineage)


def sevenSunsMerchantRoute(d, *, lineage, entry, path):
    start(d)
    QuestRoute(d).contact(lineage)
    actor = d.object(lineage)
    area = d.call(actor, "getStringProperty", "sourceArea")
    d.test.assertEqual(area, currentArea(d))
    d.test.assertEqual("DOPMER", d.call(actor, "getStringProperty", "sourceCreature"))
    d.test.assertEqual(128, d.call(actor, "getNumericProperty", "sourceAllegiance"))
    protected = merchantProtectedControls(d)
    plot = sevenSunsNoPlotCredit(d)
    d.check(SEVEN_SUNS_MERCHANT_PREFIX + "identity", True, lineage=lineage, reachedByNaturalTravel=True)
    for prefix in ((0, 3), (13, 16))[: {0: 0, 7: 1, 10: 2}[entry]]:
        merchantConversation(d, lineage, prefix)
    prior = {0: 0, 7: 1, 10: 2}[entry]
    d.test.assertEqual(prior, d.call(actor, "getNumericProperty", "plugin_cityDopmerTalkCount"))
    d.saveAndReload("city-merchant-before-source-conversation")
    actor = d.object(lineage)
    d.test.assertEqual(prior, d.call(actor, "getNumericProperty", "plugin_cityDopmerTalkCount"))
    old_handle, old_owned = actor["__handle__"], sevenSunsOwned(d, actor, include_handles=True)
    before_globals = sevenSunsGlobals(d)
    conversation = merchantConversation(d, lineage, path)
    row = merchantRow(d, lineage)
    d.test.assertEqual(prior + 1, d.call(actor, "getNumericProperty", "plugin_cityDopmerTalkCount"))
    d.test.assertEqual((entry, prior + 1), (row["entry"], row["sourceTalkCount"]))
    d.test.assertEqual(actor, d.object(lineage), "Terminal global writes must not replace during the dialogue")
    d.test.assertEqual(plot, sevenSunsNoPlotCredit(d))
    d.test.assertEqual(protected, merchantProtectedControls(d))
    d.check(SEVEN_SUNS_MERCHANT_PREFIX + "sourceCount", True, sourceCount=prior + 1)
    d.check(SEVEN_SUNS_MERCHANT_PREFIX + "sourceEdges", True, nativeUi=conversation, actualEdges=row["edges"])
    d.check(SEVEN_SUNS_MERCHANT_PREFIX + "path." + "_".join(map(str, path)), True, actualEdges=row["edges"])
    for edge in row["edges"]:
        d.check(SEVEN_SUNS_MERCHANT_PREFIX + "edge." + str(edge), True, actualEdges=row["edges"])
    trace = merchantTraceCursor(d)
    reveals = path[-1] in (12, 17, 21, 22, 23)
    if reveals:
        d.test.assertEqual(1, sevenSunsGlobal(d, "Doppleganger"))
        d.test.assertEqual(1, sevenSunsGlobal(d, "Laola"))
        inactive = {
            name: sevenSunsOwned(d, d.object(name))
            for name in SEVEN_SUNS_MERCHANT_LINEAGES
            if d.call(d.object(name), "getStringProperty", "sourceArea") != area
        }
        records = merchantAwaitReplacement(d, lineage, trace)
        old, new, certificate = merchantReplacement(d, lineage, old_handle, old_owned)
        for name, snapshot in inactive.items():
            d.test.assertEqual(snapshot, sevenSunsOwned(d, d.object(name)), "No immediate other-floor transformation")
        merchantNoOldCredit(d, plot)
        d.test.assertEqual(protected, merchantProtectedControls(d))
        d.check(
            SEVEN_SUNS_MERCHANT_PREFIX + "replacementOwned",
            True,
            oldHandle=old_handle,
            newHandle=new["__handle__"],
            certificate=certificate,
        )
        d.check(SEVEN_SUNS_MERCHANT_PREFIX + "noOldCredit", True, plot=plot)
        d.check(SEVEN_SUNS_MERCHANT_PREFIX + "coordinatorTrace", True, nativeRecords=records)
    else:
        d.test.assertEqual(before_globals.get("Doppleganger", 0), sevenSunsGlobal(d, "Doppleganger"))
        records = merchantNaturalTurn(d, trace)
        d.test.assertEqual(actor, d.object(lineage))
        d.test.assertTrue(all(row["replaced"] == 0 for row in records))
        d.check(SEVEN_SUNS_MERCHANT_PREFIX + "nonReveal", True, actualEdges=row["edges"])
        d.check(SEVEN_SUNS_MERCHANT_PREFIX + "coordinatorTrace", True, nativeRecords=records)
    stable_row = merchantRow(d, lineage)
    owner = merchantResultOwner(d, lineage, reveals)
    d.test.assertEqual(new if reveals else actor, owner)
    registered = sevenSunsOwned(d, owner)
    d.saveAndReload("city-merchant-after-source-result")
    d.test.assertEqual(stable_row, merchantRow(d, lineage))
    d.test.assertEqual(registered, sevenSunsOwned(d, merchantResultOwner(d, lineage, reveals)))
    d.test.assertEqual(protected, merchantProtectedControls(d))
    d.check(SEVEN_SUNS_MERCHANT_PREFIX + "saveReload", True, actualRow=stable_row)


def merchantCounterRoute(d):
    start(d)
    lineage = SEVEN_SUNS_MERCHANT_LINEAGES[0]
    QuestRoute(d).contact(lineage)
    for count, choices, prefix in ((1, ["4", "5", "6"], [1]), (2, ["13", "14", "15"], []), (3, ["18", "19", "20"], [])):
        witness = d.chooseUi(
            lineage + "Dialog",
            "talk",
            dialogue_choices=[str(edge) for edge in prefix],
            cancel_after_dialogue_choices=True,
        )
        d.test.assertEqual(choices, witness["cancelledChoiceIds"])
        d.test.assertEqual(count, d.call(d.object(lineage), "getNumericProperty", "plugin_cityDopmerTalkCount"))
        d.test.assertEqual(prefix, merchantRow(d, lineage)["edges"])
        d.test.assertEqual(
            2, sevenSunsGlobal(d, "CheckedSevenSuns"), "Committed prefix survives cancel and a new source entry"
        )
        d.test.assertEqual(0, sevenSunsGlobal(d, "Doppleganger"))
    d.saveAndReload("city-merchant-cancel-source-count3")
    before = (
        merchantRow(d, lineage),
        sevenSunsGlobals(d),
        d.call(d.object(lineage), "getNumericProperty", "plugin_cityTalkCount"),
    )
    refusal = d.chooseUi(lineage + "Dialog", "talk", dialogue_choices=[], dialogue_dialog_ids=())
    d.test.assertEqual([], refusal["panels"])
    d.test.assertEqual(
        before,
        (
            merchantRow(d, lineage),
            sevenSunsGlobals(d),
            d.call(d.object(lineage), "getNumericProperty", "plugin_cityTalkCount"),
        ),
    )
    d.test.assertEqual(3, d.call(d.object(lineage), "getNumericProperty", "plugin_cityDopmerTalkCount"))
    d.check(
        SEVEN_SUNS_MERCHANT_PREFIX + "cancelCountsAndNoEntry",
        True,
        nativeRefusal=refusal,
        actualRow=merchantRow(d, lineage),
    )


def merchantScheduleRoute(d):
    from tests.gameplay_branch_driver import readNewNativeTrace

    start(d)
    lineage = SEVEN_SUNS_MERCHANT_LINEAGES[0]
    QuestRoute(d).contact(lineage)
    snapshots = {
        name: (d.object(name)["__handle__"], sevenSunsOwned(d, d.object(name), include_handles=True))
        for name in SEVEN_SUNS_MERCHANT_LINEAGES
    }
    protected, plot = merchantProtectedControls(d), sevenSunsNoPlotCredit(d)
    merchantConversation(d, lineage, (1, 5, 11, 12))
    trace = merchantTraceCursor(d)
    before_first_replacement = trace["sequence"]
    merchantAwaitReplacement(d, lineage, trace)
    for name in SEVEN_SUNS_MERCHANT_LINEAGES[:2]:
        merchantReplacement(d, name, *snapshots[name])
    for name in SEVEN_SUNS_MERCHANT_LINEAGES[2:]:
        d.test.assertEqual(snapshots[name][0], d.object(name)["__handle__"])
    travel(d, "AR0602")
    merchantAwaitReplacement(d, SEVEN_SUNS_MERCHANT_LINEAGES[2], merchantTraceCursor(d))
    for name in SEVEN_SUNS_MERCHANT_LINEAGES[2:]:
        merchantReplacement(d, name, *snapshots[name])
    d.test.assertEqual(protected, merchantProtectedControls(d))
    merchantNoOldCredit(d, plot)
    replacements = [
        {"area": row["area"], "turn": row["turn"], "count": row["replaced"]}
        for row in readNewNativeTrace(d.trace_path, {}, before_first_replacement)
        if row.get("event") == "seven_suns_merchants_settle" and row["replaced"]
    ]
    d.test.assertEqual(
        ["AR0601", "AR0601", "AR0602", "AR0602"],
        [row["area"] for row in replacements for _ in range(row["count"])],
    )
    d.check(
        SEVEN_SUNS_MERCHANT_PREFIX + "fourLineageScheduling",
        True,
        areas=["AR0601", "AR0602"],
        coordinatorTrace=replacements,
        actualRows=merchantState(d),
    )


def merchantSharedGlobalRoute(d):
    start(d)
    planner = QuestRoute(d)
    planner.contact(SEVEN_SUNS_WARNING_ACTOR)
    d.chooseUi(SEVEN_SUNS_WARNING_ACTOR + "Dialog", "talk", dialogue_choices=["1", "5"])
    warning = d.call(d.object("cityClock"), "getObjectProperty", "plugin_citySevenSunsWarningActor")
    warning_state, warning_owned = sevenSunsReceipt(d), sevenSunsOwned(d, warning)
    d.test.assertEqual(1, sevenSunsGlobal(d, "AskedForTour"))
    lineage = SEVEN_SUNS_MERCHANT_LINEAGES[0]
    d.test.assertEqual(currentArea(d), currentArea(d, d.object(lineage)))
    d.navigateTo(lineage, adjacent=True)
    merchantConversation(d, lineage, (0, 3))
    merchantConversation(d, lineage, (14, 17))
    d.test.assertEqual(1, sevenSunsGlobal(d, "AskedForTour"))
    d.test.assertEqual(2, sevenSunsGlobal(d, "CheckedSevenSuns"))
    d.test.assertEqual(1, sevenSunsGlobal(d, "Doppleganger"))
    d.test.assertEqual(1, sevenSunsGlobal(d, "Laola"))
    merchantAwaitReplacement(d, lineage, merchantTraceCursor(d))
    d.saveAndReload("city-merchant-shared-warning-source-globals")
    warning = d.call(d.object("cityClock"), "getObjectProperty", "plugin_citySevenSunsWarningActor")
    d.test.assertEqual(warning_state, sevenSunsReceipt(d))
    d.test.assertEqual(warning_owned, sevenSunsOwned(d, warning))
    d.test.assertEqual(1, sevenSunsGlobal(d, "AskedForTour"))
    d.check(SEVEN_SUNS_MERCHANT_PREFIX + "sharedWarningGlobals", True, actualGlobals=sevenSunsGlobals(d))


def merchantCombatPersistenceRoute(d):
    start(d)
    lineage = SEVEN_SUNS_MERCHANT_LINEAGES[0]
    QuestRoute(d).contact(lineage)
    merchantConversation(d, lineage, (1, 5, 11, 12))
    merchantAwaitReplacement(d, lineage, merchantTraceCursor(d))
    nativeVictory(d, lineage)
    corpse = d.call(d.object("cityClock"), "getObjectProperty", "plugin_cityCorpse_" + lineage)
    d.test.assertIsNotNone(corpse)
    d.test.assertFalse(d.call(corpse, "isAlive"))
    d.test.assertEqual("DOPPSS", read(d, d.game_map, "plugin_cityDeaths", {})[lineage]["creature"])
    current = sevenSunsOwned(d, corpse)
    player_resources, row = resources(d), merchantRow(d, lineage)
    certificate = d.call(corpse, "getStringProperty", "plugin_citySevenSunsStock")
    d.saveAndReload("city-merchant-actual-combat-owned-state")
    corpse = d.call(d.object("cityClock"), "getObjectProperty", "plugin_cityCorpse_" + lineage)
    d.test.assertEqual(
        current, sevenSunsOwned(d, corpse), "Persist actual post-combat ownership/health, not constructor defaults"
    )
    d.test.assertEqual(player_resources, resources(d))
    d.test.assertEqual(row, merchantRow(d, lineage))
    d.test.assertEqual(certificate, d.call(corpse, "getStringProperty", "plugin_citySevenSunsStock"))
    d.check(
        SEVEN_SUNS_MERCHANT_PREFIX + "actualCombatPersistence",
        True,
        actualCorpse=current,
        originCertificateRetained=True,
    )


def sevenSunsMerchantCases():
    from tests.gameplay_branch_types import PLAYER_CLASSES

    sources = SOURCES + ("tests/fixtures/baldurs_gate_seven_suns_merchants.json",)
    cases = []
    for index, (entry, path) in enumerate(SEVEN_SUNS_MERCHANT_PATHS):
        reveals = path[-1] in (12, 17, 21, 22, 23)
        branches = SEVEN_SUNS_MERCHANT_COMMON + (SEVEN_SUNS_MERCHANT_PREFIX + "path." + "_".join(map(str, path)),)
        branches += tuple(SEVEN_SUNS_MERCHANT_PREFIX + "edge." + str(edge) for edge in path)
        branches += tuple(
            SEVEN_SUNS_MERCHANT_PREFIX + name
            for name in (("replacementOwned", "noOldCredit") if reveals else ("nonReveal",))
        )
        cases.append(
            RouteCase(
                "baldurs-gate-seven-suns-merchant-" + "-".join(map(str, path)),
                MAP,
                (MAP,),
                branches,
                partial(
                    sevenSunsMerchantRoute, lineage=SEVEN_SUNS_MERCHANT_LINEAGES[index % 4], entry=entry, path=path
                ),
                classes=(PLAYER_CLASSES[index % len(PLAYER_CLASSES)],),
                sources=sources,
                duration_seconds=1200,
                isolated_gui=True,
                collect_combat_loot=reveals,
            )
        )
    for suffix, callback, branch in (
        ("cancel-counts", merchantCounterRoute, "cancelCountsAndNoEntry"),
        ("floor-scheduling", merchantScheduleRoute, "fourLineageScheduling"),
        ("shared-globals", merchantSharedGlobalRoute, "sharedWarningGlobals"),
        ("combat-persistence", merchantCombatPersistenceRoute, "actualCombatPersistence"),
    ):
        cases.append(
            RouteCase(
                "baldurs-gate-seven-suns-merchant-" + suffix,
                MAP,
                (MAP,),
                (SEVEN_SUNS_MERCHANT_PREFIX + branch,),
                callback,
                classes=("Wayfarer",),
                sources=sources,
                duration_seconds=1200,
                isolated_gui=True,
                collect_combat_loot=suffix in ("floor-scheduling", "shared-globals", "combat-persistence"),
            )
        )
    return tuple(cases)


CASES += sevenSunsMerchantCases()
_merchant_branches = tuple(sorted({branch for case in sevenSunsMerchantCases() for branch in case.branches}))
for _method in ("talk", "isSevenSunsMerchantActor", "validSevenSunsMerchantView", "conversationSevenSunsMerchant"):
    _identity = "res/maps/baldursGate/script.py:BaldursGateDialog." + _method
    SOURCE_BRANCHES[_identity] = tuple(dict.fromkeys((*SOURCE_BRANCHES.get(_identity, ()), *_merchant_branches)))
for _method in ("onTurn", "settleSevenSunsMerchants"):
    _identity = "res/maps/baldursGate/script.py:BaldursGateClock." + _method
    SOURCE_BRANCHES[_identity] = tuple(dict.fromkeys((*SOURCE_BRANCHES.get(_identity, ()), *_merchant_branches)))
PENDING_GAMEPLAY_OBLIGATIONS.update(
    {
        SEVEN_SUNS_MERCHANT_PREFIX
        + "attackedSourceEntry": {
            "map": MAP,
            "sourceId": "DOPPSS.BCS:behavior",
            "ledger": "tests/fixtures/baldurs_gate_city_ledger.json",
            "implementationStatus": "missing",
            "reason": "Native attack-attempt/offensive-spell witness remains pending; dialogue coverage and damage-only observation do not establish AttackedBy.",
        },
        SEVEN_SUNS_MERCHANT_PREFIX
        + "stockAbilitiesAndClassicParity": {
            "map": MAP,
            "sourceId": "DOPPSS:creature",
            "ledger": "tests/fixtures/baldurs_gate_city_ledger.json",
            "implementationStatus": "partial",
            "reason": "Runtime item abilities, basement migration and original classic parity remain pending; carried stock and once ownership do not establish them.",
        },
    }
)


SEVEN_SUNS_DEATH_PREFIX = "baldursGate.sevenSunsDeaths."
SEVEN_SUNS_DEATH_LINEAGES = SEVEN_SUNS_MERCHANT_LINEAGES + ("cityAr0603Actor2",)
SEVEN_SUNS_DEATH_BRANCHES = tuple(
    SEVEN_SUNS_DEATH_PREFIX + suffix
    for suffix in ("initialZero", "firstFloorTwo", "secondFloorFour", "basementFive", "durableNoDuplicate")
)


def sevenSunsDeathSnapshot(d, expected):
    """Validate independent serialized ownership, then compare the readonly clock counter."""
    document = read(d, d.game_map, "plugin_citySevenSunsDeaths", {"version": 1, "lineages": {}})
    d.test.assertEqual({"version", "lineages"}, set(document))
    d.test.assertIs(type(document["version"]), int)
    d.test.assertEqual(1, document["version"])
    d.test.assertEqual(set(expected), set(document["lineages"]))
    clock = d.object("cityClock")
    for name, row in document["lineages"].items():
        d.test.assertIn(name, SEVEN_SUNS_DEATH_LINEAGES)
        corpse = d.call(clock, "getObjectProperty", "plugin_cityCorpse_" + name)
        original = d.call(clock, "getObjectProperty", "plugin_citySevenSunsOriginal_" + name)
        d.test.assertIsNotNone(corpse)
        d.test.assertIsNotNone(original)
        d.test.assertIsNone(d.object(name, required=False), "A counted death must be absent from the live registry")
        d.test.assertFalse(d.call(corpse, "isAlive"), "A missing living actor is not a death witness")
        properties = documents()["config"][name]["properties"]
        role = "replacement" if name in SEVEN_SUNS_MERCHANT_LINEAGES else "original"
        d.test.assertEqual(
            {
                "sourceActor": properties["sourceActor"],
                "area": properties["sourceArea"],
                "creature": "DOPPSS",
                "role": role,
            },
            row,
        )
        d.test.assertEqual(row["sourceActor"], d.call(corpse, "getStringProperty", "sourceActor"))
        d.test.assertEqual(row["area"], d.call(corpse, "getStringProperty", "sourceArea"))
        d.test.assertEqual("DOPPSS", d.call(corpse, "getStringProperty", "sourceCreature"))
        if role == "replacement":
            d.test.assertEqual(original, d.call(clock, "getObjectProperty", "plugin_citySevenSunsMerchantOld_" + name))
            d.test.assertEqual(corpse, d.call(clock, "getObjectProperty", "plugin_citySevenSunsMerchantNew_" + name))
            d.test.assertTrue(d.call(original, "isAlive"), "Quiet old retirement must not count as a death")
            d.test.assertEqual("DOPMER", d.call(original, "getStringProperty", "sourceCreature"))
            d.test.assertEqual("replaced", merchantRow(d, name)["status"])
        else:
            d.test.assertEqual(original, corpse)
    count = d.call(clock, "sevenSunsDeathCount")
    d.test.assertIs(type(count), int)
    d.test.assertEqual(len(expected), count, "The actual clock getter must agree with independent corpse proofs")
    return document


def sevenSunsLootOwnership(d, rewards):
    def possessions(owner):
        bag, gear = d.call(owner, "getItems"), d.call(owner, "getEquipped")
        items = {item["__handle__"]: item for item in [*bag, *gear.values()] if item}
        return Counter((d.call(item, "getName"), d.call(item, "getTypeId")) for item in items.values())

    player_items = possessions(d.player)
    clock = d.object("cityClock")
    for reward in rewards:
        lineage = reward["defeated"]["name"]
        corpse = d.call(clock, "getObjectProperty", "plugin_cityCorpse_" + lineage)
        d.test.assertIsNotNone(corpse)
        d.test.assertEqual(0, d.call(corpse, "getGold"))
        corpse_items = possessions(corpse)
        dropped = Counter((item["name"], item["typeId"]) for item in reward["items"])
        for item, count in dropped.items():
            d.test.assertEqual((count, 0), (player_items[item], corpse_items[item]))
        if lineage in SEVEN_SUNS_MERCHANT_LINEAGES:
            stock = merchantRow(d, lineage)["stock"]
            d.test.assertEqual(stock["outcome"]["gold"], reward["ownedGold"])
            expected_drops = Counter()
            for item in stock["owned"]:
                identity = (item["name"], item["resourceId"])
                if item["undroppable"]:
                    d.test.assertEqual((0, 1), (player_items[identity], corpse_items[identity]))
                else:
                    expected_drops[identity] += 1
            d.test.assertEqual(expected_drops, dropped)


def sevenSunsFiveDeathRoute(d):
    from tests.gameplay_branch_driver import readNewNativeTrace

    start(d)
    d.assertNativeCombatOutcomes()
    first_combat_sequence = d._combat_trace_seq
    d.test.assertEqual(0, len(sevenSunsDeathSnapshot(d, ())["lineages"]))
    d.check(SEVEN_SUNS_DEATH_PREFIX + "initialZero", True, countedLineages=[])
    first = SEVEN_SUNS_MERCHANT_LINEAGES[0]
    QuestRoute(d).contact(first)
    merchantConversation(d, first, (1, 5, 11, 12))
    sevenSunsDeathSnapshot(d, ())
    expected = []
    all_rewards = []
    floors = (
        ("AR0601", SEVEN_SUNS_MERCHANT_LINEAGES[:2], "firstFloorTwo"),
        ("AR0602", SEVEN_SUNS_MERCHANT_LINEAGES[2:], "secondFloorFour"),
        ("AR0603", ("cityAr0603Actor2",), "basementFive"),
    )
    for area, names, branch in floors:
        before_xp = d.call(d.player, "getNumericProperty", "exp")
        before_gold = d.gold()
        before_sequence = d._combat_trace_seq
        travel(d, area)
        if area != "AR0603":
            merchantRevealForFloor(d, area)
        for name in names:
            # The normal native fight can defeat multiple opponents on the same floor.
            if d.object(name, required=False) is not None:
                nativeVictory(d, name)
        d.assertNativeCombatOutcomes()
        for name in names:
            d.test.assertIsNotNone(
                d.playerVictoryAgainst(MAP, name, after_seq=first_combat_sequence),
                "Each newly counted lineage needs its own fresh actual native victory receipt",
            )
        expected.extend(names)
        witness = sevenSunsDeathSnapshot(d, expected)
        d.test.assertEqual({"AR0601": 2, "AR0602": 4, "AR0603": 5}[area], len(witness["lineages"]))
        earned = resources(d)
        records = readNewNativeTrace(d.trace_path, {}, before_sequence)
        awards = [
            row["delta"]
            for row in records
            if row["event"] == "experience_changed" and row["actor"].get("isPlayer") is True
        ]
        rewards = [
            row for row in records if row["event"] == "reward_granted" and row["recipient"].get("isPlayer") is True
        ]
        d.test.assertCountEqual(names, [row["defeated"]["name"] for row in rewards])
        panels = [row for row in records if row["event"] == "gui_panel_opened" and row.get("panel") == "lootPanel"]
        d.test.assertEqual(len(rewards), len(panels))
        d.test.assertEqual(before_gold + sum(row["ownedGold"] for row in rewards), earned[0])
        d.test.assertEqual([420] * len(names), awards)
        d.test.assertEqual(before_xp + sum(awards), earned[1])
        sevenSunsLootOwnership(d, rewards)
        all_rewards.extend(rewards)
        d.test.assertEqual(witness, sevenSunsDeathSnapshot(d, expected))
        d.test.assertEqual(earned, resources(d), "Witness queries grant no extra rewards")
        d.check(SEVEN_SUNS_DEATH_PREFIX + branch, True, witness=witness, experienceAwards=awards, rewards=rewards)
        if len(expected) in (2, 5):
            d.saveAndReload("city-seven-suns-deaths-" + str(len(expected)))
            d.enableIsolatedGui()
            d.test.assertEqual(witness, sevenSunsDeathSnapshot(d, expected))
            d.test.assertEqual(earned, resources(d), "Reload preserves fight-earned resources without extra rewards")
            sevenSunsLootOwnership(d, all_rewards)
    final = sevenSunsDeathSnapshot(d, SEVEN_SUNS_DEATH_LINEAGES)
    earned = resources(d)
    trace = merchantTraceCursor(d)
    for _ in range(2):
        merchantNaturalTurn(d, trace)
        d.test.assertEqual(final, sevenSunsDeathSnapshot(d, SEVEN_SUNS_DEATH_LINEAGES))
        d.test.assertEqual(earned, resources(d), "Repeated ordinary turns must not duplicate death credit or rewards")
    sevenSunsLootOwnership(d, all_rewards)
    d.check(
        SEVEN_SUNS_DEATH_PREFIX + "durableNoDuplicate",
        True,
        witness=final,
        counterOnly=True,
        basementBodyStockRewardParityEstablished=False,
    )


CASES += (
    RouteCase(
        "baldurs-gate-seven-suns-five-deaths",
        MAP,
        (MAP,),
        SEVEN_SUNS_DEATH_BRANCHES,
        sevenSunsFiveDeathRoute,
        classes=("Warrior",),
        sources=SOURCES + ("tests/fixtures/baldurs_gate_seven_suns_merchants.json",),
        duration_seconds=1200,
        isolated_gui=True,
        collect_combat_loot=True,
    ),
)
CASES += tuple(
    RouteCase(
        "baldurs-gate-tick-" + outcome,
        MAP,
        (MAP,),
        ("baldursGate.tick." + outcome,),
        partial(tickRoute, outcome=outcome),
        classes=(hero,),
        duration_seconds=300,
        isolated_gui=True,
        sources=SOURCES + ("tests/fixtures/baldurs_gate_city_classic_patch.json",),
    )
    for outcome, (_, _, hero) in TICK_REPLIES.items()
)
for _method in ("talk", "tickConversation"):
    _identity = "res/maps/baldursGate/script.py:BaldursGateDialog." + _method
    SOURCE_BRANCHES[_identity] = tuple(
        dict.fromkeys(
            (*SOURCE_BRANCHES.get(_identity, ()), *("baldursGate.tick." + outcome for outcome in TICK_REPLIES))
        )
    )


for _owner, _method in (
    ("BaldursGateDeathTrigger", "trigger"),
    ("BaldursGateClock", "initializeActor"),
    ("BaldursGateClock", "sevenSunsDeathCount"),
):
    _identity = "res/maps/baldursGate/script.py:" + _owner + "." + _method
    SOURCE_BRANCHES[_identity] = tuple(dict.fromkeys((*SOURCE_BRANCHES.get(_identity, ()), *SEVEN_SUNS_DEATH_BRANCHES)))

for _method in ("canUseStoreSto1112", "buyStoreSto11120"):
    _identity = "res/maps/baldursGate/script.py:BaldursGateDialog." + _method
    SOURCE_BRANCHES[_identity] = (*SOURCE_BRANCHES.get(_identity, ()), "baldursGate.maltz.shop")


NADINE = "cityAr0715Actor1"
EURIC = "cityAr1306Actor7"
NADINE_QUEST = "cityNadineEuricQuest"
NADINE_REACTIONS = {"ordinary": "Warrior", "favorable": "Sorcerer", "refused": "Warrior", "stolen-reward": "Assasin"}
NADINE_DOORSTEPS = {NADINE: (89, 159, 3), EURIC: (198, 75, 4), "cityAr0002Actor1": (11, 9, 1)}


def nadineTalk(d, actor, *lines):
    title = "Nadine" if actor == NADINE else "Euric"
    approachCitySpeakerUi(d, actor, NADINE_DOORSTEPS[actor])
    witness = d.chooseUi(actor + "Dialog", "talk", dialogue_choices=[])
    d.test.assertEqual([{"kind": "nativeReader", "title": title, "body": line} for line in lines], witness["panels"])


def nadineItems(d, actor):
    amulets = {}
    for name, item in alatosOwnedItems(d, actor).items():
        code = d.call(item, "getStringProperty", "plugin_citySourceItem")
        if code in {"AMUL14", "AMUL01"}:
            d.test.assertNotIn(code, amulets, "Duplicate Nadine quest amulet in the same inventory")
            d.test.assertEqual(1, d.call(item, "getNumericProperty", "plugin_cityQuantity"))
            amulets[code] = (name, item["__handle__"])
    return amulets


def nadineSocial(d):
    return d.call(d.call(d.player, "getStats"), "getNumericProperty", "intelligence") + d.number("plugin_cityStanding")


def nadineRefusal(d, initial):
    # The Warrior can lose standing through failed attempts witnessed in Nadine's house.
    for _ in range(5):
        if nadineSocial(d) < 7:
            break
        previous = d.number("plugin_cityStanding")
        d.chooseUi(NADINE + "Dialog", "pickPocket", selected_id=initial["AMUL14"][0])
        d.test.assertEqual(previous - 2, d.number("plugin_cityStanding"))
        d.test.assertEqual(initial, nadineItems(d, d.object(NADINE)))
    d.test.assertLess(nadineSocial(d), 7)
    nadineTalk(d, NADINE, "I need someone I can trust to help my family. I'll look elsewhere.")
    d.test.assertTrue(d.call(d.object(NADINE), "getBoolProperty", "plugin_cityNadineRefusedHelp"))
    d.saveAndReload("nadine-refused")
    temple = "cityAr0002Actor1"
    approachCitySpeakerUi(d, temple, NADINE_DOORSTEPS[temple])
    for _ in range(5):
        if nadineSocial(d) >= 7:
            break
        previous = d.number("plugin_cityStanding")
        d.chooseUi(temple + "Dialog", "donate", dialogue_choices=[], dialogue_dialog_ids=[])
        d.test.assertEqual(previous + 1, d.number("plugin_cityStanding"))
    d.test.assertGreaterEqual(nadineSocial(d), 7)
    nadineTalk(d, NADINE, "Nadine has nothing more to ask of you.")
    d.test.assertEqual("notStarted", state(d, "nadineEuric"))
    d.test.assertNotIn(NADINE_QUEST, d.questNames())
    d.test.assertEqual(0, d.number("plugin_cityNadineJournal"))
    d.test.assertFalse(nadineItems(d, d.player))
    d.test.assertEqual(
        {k: v[0] for k, v in initial.items()}, {k: v[0] for k, v in nadineItems(d, d.object(NADINE)).items()}
    )
    d.check("baldursGate.nadine.refused", True, sourceActor="AR0715#actor1", restoredStanding=nadineSocial(d))


def nadineRoute(d, *, outcome):
    start(d)
    approachCitySpeakerUi(d, NADINE, NADINE_DOORSTEPS[NADINE])
    original = nadineItems(d, d.object(NADINE))
    d.test.assertEqual({"AMUL01", "AMUL14"}, set(original))
    d.test.assertFalse(nadineItems(d, d.player))
    if outcome == "refused":
        nadineRefusal(d, original)
        return
    stolen = outcome == "stolen-reward"
    if stolen:
        d.chooseUi(NADINE + "Dialog", "pickPocket", selected_id=original["AMUL01"][0])
        d.test.assertEqual({"AMUL01": original["AMUL01"]}, nadineItems(d, d.player))
        d.test.assertNotIn("AMUL01", nadineItems(d, d.object(NADINE)))
    social = nadineSocial(d)
    d.test.assertGreaterEqual(social, 7)
    d.test.assertEqual(outcome in {"favorable", "stolen-reward"}, social >= 12)
    nadineTalk(d, EURIC, "I haven't done anything. Leave me alone.")
    before = resources(d)
    nadineTalk(d, NADINE, "My youngest son, Euric, has run away again. Please find him and give him this amulet.")
    d.test.assertEqual("active", state(d, "nadineEuric"))
    d.test.assertIn(NADINE_QUEST, d.questNames())
    d.test.assertEqual(15780, d.number("plugin_cityNadineJournal"))
    d.test.assertEqual(original["AMUL14"], nadineItems(d, d.player)["AMUL14"])
    d.test.assertNotIn("AMUL14", nadineItems(d, d.object(NADINE)))
    d.test.assertEqual((before[0], before[1], before[2] + Counter({"AMUL14": 1})), resources(d))
    accepted = resources(d)
    nadineTalk(d, NADINE, "Have you found Euric? He still needs his amulet.")
    d.test.assertEqual(accepted, resources(d))
    d.saveAndReload("nadine-accepted")
    d.test.assertEqual(15780, d.number("plugin_cityNadineJournal"))
    restored = nadineItems(d, d.player)["AMUL14"]
    d.test.assertEqual(original["AMUL14"][0], restored[0])
    nadineTalk(
        d, EURIC, "What's that amulet? Is it for me?", "My mother sent you, didn't she? All right, I'll wear it."
    )
    d.test.assertTrue(d.flag("plugin_cityFlag_euricAmuletGiven"))
    d.test.assertEqual(restored, nadineItems(d, d.object(EURIC))["AMUL14"])
    d.test.assertNotIn("AMUL14", nadineItems(d, d.player))
    d.test.assertEqual((accepted[0], accepted[1] + 1100, accepted[2] - Counter({"AMUL14": 1})), resources(d))
    delivered = resources(d)
    nadineTalk(d, EURIC, "Tell my mother I'm doing well when you see her.")
    d.test.assertEqual(delivered, resources(d))
    approachCitySpeakerUi(d, NADINE, NADINE_DOORSTEPS[NADINE])
    reward_owner = d.player if stolen else d.object(NADINE)
    necklace = nadineItems(d, reward_owner)["AMUL01"]
    d.test.assertEqual(original["AMUL01"][0], necklace[0])
    favorable = nadineSocial(d) >= 12
    d.test.assertEqual(outcome in {"favorable", "stolen-reward"}, favorable)
    standing = d.number("plugin_cityStanding")
    nadineTalk(d, NADINE, "Thank you for finding him. He'll come home in his own time. Take this necklace.")
    d.test.assertEqual(standing + 1, d.number("plugin_cityStanding"))
    expected_items = delivered[2] if stolen else delivered[2] + Counter({"AMUL01": 1})
    d.test.assertEqual((delivered[0], delivered[1] + (400 if favorable else 300), expected_items), resources(d))
    d.test.assertEqual(necklace, nadineItems(d, d.player)["AMUL01"])
    d.test.assertEqual("completed", state(d, "nadineEuric"))
    d.test.assertIn(NADINE_QUEST, d.questNames(completed=True))
    d.test.assertNotIn(NADINE_QUEST, d.questNames())
    d.test.assertIsNone(d.object(NADINE, required=False))
    finished = resources(d)
    d.saveAndReload("nadine-completed")
    d.test.assertIsNone(d.object(NADINE, required=False))
    d.test.assertEqual(necklace[0], nadineItems(d, d.player)["AMUL01"][0])
    nadineTalk(d, EURIC, "Tell my mother I'm doing well when you see her.")
    d.test.assertEqual(restored[0], nadineItems(d, d.object(EURIC))["AMUL14"][0])
    d.test.assertEqual(finished, resources(d))
    d.check(
        "baldursGate.nadine." + outcome,
        True,
        journal=15780,
        deliveryXp=1100,
        returnXp=400 if favorable else 300,
        necklaceStolen=stolen,
    )


CASES += tuple(
    RouteCase(
        "baldurs-gate-nadine-" + outcome,
        MAP,
        (MAP,),
        ("baldursGate.nadine." + outcome,),
        partial(nadineRoute, outcome=outcome),
        classes=(hero,),
        sources=SOURCES,
        duration_seconds=900,
        isolated_gui=True,
    )
    for outcome, hero in NADINE_REACTIONS.items()
)
for _method, _outcomes in (
    ("talk", NADINE_REACTIONS),
    ("nadineConversation", NADINE_REACTIONS),
    ("euricConversation", ("ordinary", "favorable", "stolen-reward")),
    ("acceptNadineEuric", ("ordinary", "favorable", "stolen-reward")),
    ("canQuestNadineEuricDeliver", ("ordinary", "favorable", "stolen-reward")),
    ("canQuestNadineEuricComplete", ("ordinary",)),
    ("canQuestNadineEuricFavorable", ("favorable", "stolen-reward")),
):
    _source = "res/maps/baldursGate/script.py:BaldursGateDialog." + _method
    SOURCE_BRANCHES[_source] = tuple(
        dict.fromkeys((*SOURCE_BRANCHES.get(_source, ()), *("baldursGate.nadine." + outcome for outcome in _outcomes)))
    )

# Current-save reloads and the player's own AMUL14 have native routes. Older quest definitions and
# the companion's ownership path need different starting conditions and independent witnesses.
for _gap, _ledger_id, _helpers, _reason in (
    (
        "legacyCompletedSave",
        "quest:nadineEuric:complete",
        ("restoreNadineQuest",),
        "A pre-change completed city save must restore its definition and journal without repeating the reward.",
    ),
    (
        "companionAmulet",
        "quest:nadineEuric:deliver",
        ("itemShares", "releaseReward", "takeItems"),
        "Transfer AMUL14 from a recruited companion to Euric and verify that exact instance after reload.",
    ),
    (
        "unfavorableAfterDelivery",
        "NADIN.DLG:classicState3",
        ("nadineConversation", "canQuestOutcome"),
        "Return with a living Euric and reaction below seven after delivery, then recover standing and collect once.",
    ),
    (
        "euricDeadBeforeReward",
        "NADIN.DLG:classicState6",
        ("nadineConversation", "canQuestOutcome"),
        "Verify the dead-Euric reward lockout after delivery at both ordinary and favorable reactions.",
    ),
):
    PENDING_GAMEPLAY_OBLIGATIONS["baldursGate.nadine." + _gap] = {
        "map": MAP,
        "sourceId": _ledger_id,
        "ledger": "tests/fixtures/baldurs_gate_city_ledger.json",
        "implementationStatus": "partial",
        "callbacks": _helpers,
        "nativeCases": [],
        "reason": "Native outcome validation pending. " + _reason,
    }

SOURCE_BRANCHES["res/maps/baldursGate/script.py:BaldursGateClock.revealPalaceAssassins"] = PALACE_WITNESSES[:4]

VOLETA_ACTOR = "cityAr0146Actor8"
VOLETA_JOURNAL = "cityVoletaMazeQuest"
VOLETA_DOORSTEP = (109, 74, 2)
VOLETA_PREFIX = "baldursGate.voleta."
VOLETA_GRAPH = ((1, 3, 2), (4, 5), (6, 5), (6, 5), (8,), (8,), (8,), ("EXIT",), (7,))
VOLETA_EDGES = tuple(
    VOLETA_PREFIX + f"edge.{source}.{choice}.{destination}"
    for source, choices in enumerate(VOLETA_GRAPH)
    for choice, destination in enumerate(choices)
)
VOLETA_BRANCHES = VOLETA_EDGES + tuple(
    VOLETA_PREFIX + suffix for suffix in ("mazeEntry", "cancel", "archive", "repeat", "noRewards", "reload")
)


def voletaApproach(d):
    start(d)
    d.test.assertEqual(0, d.number("plugin_cityVoletaJournal"))
    planner = QuestRoute(d)
    planner.settle("ducalPalace", "complete")
    d.test.assertEqual(7, d.number("plugin_cityPhase"))
    d.test.assertTrue(d.flag("plugin_cityFlag_palaceCleared"))
    approachCitySpeakerUi(d, VOLETA_ACTOR, VOLETA_DOORSTEP)
    actor = d.object(VOLETA_ACTOR)
    d.test.assertEqual("AR0146", currentArea(d))
    d.test.assertEqual("AR0146#actor8", d.call(actor, "getStringProperty", "sourceActor"))
    d.test.assertEqual("VOLETA", d.call(actor, "getStringProperty", "sourceCreature"))
    d.test.assertEqual((110, 74, 2), d.coords(actor))
    return d.coords(actor)


def voletaRoute(d):

    def assertMazeWall():
        # Two walkable corridors near the entrance share a wall. Both have a west exit.
        for y, other_y in ((75, 76), (76, 75)):
            floor = (110, y, 2)
            d.test.assertTrue(d.canStep(floor), floor)
            neighbors = d.call(d.game_map, "getNavigationNeighbors", d._coordinateHandle(floor))
            exits = {tuple(point) for point in neighbors}
            d.test.assertIn((109, y, 2), exits)
            d.test.assertNotIn((110, other_y, 2), exits, f"Maze wall missing from {floor}")

    coords = voletaApproach(d)
    assertMazeWall()
    d.check(VOLETA_PREFIX + "mazeEntry", True, actor=VOLETA_ACTOR, coordinates=coords)
    voletaConversations(d)
    assertMazeWall()


def waitForVoletaTurn(d, turn, loop, *, opening):
    deadline = monotonic() + 30
    while monotonic() < deadline:
        finished = d.call(turn, "poll")
        if opening:
            d.test.assertFalse(finished, "Contact finished before Voleta spoke")
            panel = d.nativePanel("CGameDialogPanel", required=False)
            if panel:
                return panel
        elif finished:
            return
        d.call(loop, "run")
    if opening:
        d.test.fail("Stepping onto Voleta did not open her conversation")
    d.test.fail("The contact turn did not finish after Voleta's panel closed")


def voletaConversations(d, *, quest_only=False):
    from tests.gameplay_branch_driver import readNewNativeTrace

    dialog_id = VOLETA_ACTOR + "Dialog"
    before = resources(d)
    active = sorted(d.questNames())
    completed = sorted(d.questNames(completed=True))
    d.test.assertNotIn(VOLETA_JOURNAL, active + completed)
    d.test.assertFalse(d.flag("plugin_cityFlag_voletaWarned"))

    def archive():
        d.test.assertEqual(11735, d.number("plugin_cityVoletaJournal"))
        d.test.assertTrue(d.flag("plugin_cityFlag_voletaWarned"))
        d.test.assertEqual("completed", state(d, "voletaMaze"))
        d.test.assertEqual(active, sorted(d.questNames()))
        d.test.assertEqual(sorted(completed + [VOLETA_JOURNAL]), sorted(d.questNames(completed=True)))
        entries = [q for q in d.call(d.player, "getCompletedQuests") if d.call(q, "getTypeId") == VOLETA_JOURNAL]
        d.test.assertEqual(1, len(entries))
        text = " ".join(
            [d.call(entries[0], "getStringProperty", "description")]
            + [d.call(entries[0], field) for field in ("getObjective", "getReward", "getHint")]
        ).casefold()
        for word in ("undercity", "jellies"):
            d.test.assertIn(word, text)
        return text

    @contextmanager
    def contact():
        d.navigateCoords(VOLETA_DOORSTEP)
        gui = d.enableIsolatedGui()
        d.test.assertIsNone(d.nativePanel("CGameDialogPanel", required=False))
        target = d.object(VOLETA_ACTOR)
        controller = d.call(d.player, "getController")
        d.call(controller, "setTarget", d.player, d.call(target, "getCoords"))
        loop = d.engine("event_loop.instance")
        turn = d.call(gui, "startMapTurn")
        try:
            panel = waitForVoletaTurn(d, turn, loop, opening=True)
            dialog = d.call(panel, "getObjectProperty", "dialog")
            d.test.assertEqual(dialog_id, d.call(dialog, "getTypeId"))
            d.test.assertEqual(d.coords(target), d.coords())
            yield gui, panel
            d.test.assertIsNone(d.call(panel, "getParent"))
            waitForVoletaTurn(d, turn, loop, opening=False)
            d.turns += 1
            d.pump()
            d.test.assertEqual(d.coords(d.object(VOLETA_ACTOR)), d.coords())
        finally:
            d.harness._mcp_tool(d.session, "engine_release_handles", {"handles": [turn["__handle__"]]})

    def follow(first, second, *, cancel=False):
        visited = []
        with contact() as (gui, panel):
            source = 0
            for choice in (first, second, 0, 0, 0):
                if source == 7 and cancel:
                    d.call(panel, "keyboardEvent", gui, 768, 27)
                    d.pump()
                    d.test.assertIsNone(d.call(panel, "getParent"))
                    break
                destination = VOLETA_GRAPH[source][choice]
                start_id = "ENTRY" if source == 0 else f"STATE{source}"
                end_id = "EXIT" if destination == "EXIT" else f"STATE{destination}"
                d.assertNativeCombatOutcomes()
                after = d._combat_trace_seq
                d.call(panel, "keyboardEvent", gui, 768, ord(str(choice + 1)))
                d.pump()
                records = [
                    (row["stateId"], row["optionNumber"], row["nextStateId"])
                    for row in readNewNativeTrace(d.trace_path, {}, after)
                    if row.get("event") == "dialog_option_selected" and row.get("dialog", {}).get("typeId") == dialog_id
                ]
                d.test.assertEqual([(start_id, choice, end_id)], records)
                key = VOLETA_PREFIX + f"edge.{source}.{choice}.{destination}"
                if not quest_only and key not in d.branches:
                    d.check(key, True, selected=records[0])
                visited.append(records[0])
                source = destination
        return visited

    if quest_only:
        follow(0, 0)
        entry = archive()
        d.saveAndReload("voleta-hear")
        d.check(
            "baldursGate.quest.voletaMaze.hear", archive() == entry and before == resources(d), originalJournal=11735
        )
        return

    follow(0, 0, cancel=True)
    d.test.assertEqual(0, d.number("plugin_cityVoletaJournal"))
    d.test.assertFalse(d.flag("plugin_cityFlag_voletaWarned"))
    d.test.assertEqual(completed, sorted(d.questNames(completed=True)))
    d.test.assertEqual(before, resources(d))
    d.saveAndReload("voleta-cancel-before-archive")
    d.check(
        VOLETA_PREFIX + "cancel",
        not d.flag("plugin_cityFlag_voletaWarned") and d.number("plugin_cityVoletaJournal") == 0,
    )

    paths = []
    for first in range(3):
        for second in range(2):
            paths.append(follow(first, second))
            entry = archive()
            d.test.assertEqual(before, resources(d))
            if len(paths) == 1:
                d.check(VOLETA_PREFIX + "archive", True, originalJournal=11735, nativeText=entry)
                d.saveAndReload("voleta-first-archive")
                d.test.assertEqual(entry, archive())
    d.check(VOLETA_PREFIX + "repeat", len(paths) == 6, paths=paths)
    d.check(VOLETA_PREFIX + "noRewards", before == resources(d), gold=before[0], experience=before[1])
    d.saveAndReload("voleta-all-branches")
    d.check(VOLETA_PREFIX + "reload", entry == archive() and before == resources(d), originalJournal=11735)


CHARM_PERSON_PREFIX = "baldursGate.charmPerson."
CHARM_PERSON_BRANCHES = tuple(
    CHARM_PERSON_PREFIX + key for key in ("paid", "cancel", "resists", "charmed", "attack", "reload", "expires")
)


def castPurchasedCharm(d, target_name, *, cancel=False):
    gui = d.enableIsolatedGui()
    panel = d.call(d.call(d.game, "getGuiHandler"), "openPanel", "inventoryPanel")
    d.pump()
    children = list(d.call(panel, "getChildren"))
    view = button = None
    while children and (view is None or button is None):
        child = children.pop()
        kind = d.call(child, "getType")
        if kind == "CListView" and d.call(child, "getStringProperty", "collection") == "inventoryCollection":
            view = child
        elif kind == "CButton" and d.call(child, "getStringProperty", "click") == "useSelected":
            button = child
        children.extend(d.call(child, "getChildren"))
    d.test.assertIsNotNone(view)
    d.test.assertIsNotNone(button)
    columns, rows = d.call(view, "getRuntimeGridSize", gui)
    size = d.call(view, "getCellSize", gui)
    scroll_cell = None
    for y in range(rows):
        for x in range(columns):
            for graphic in d.call(view, "getProxiedObjects", gui, x, y):
                if "Animation" not in graphic["__type__"]:
                    continue
                item = d.call(graphic, "getObject")
                if item and d.call(item, "getTypeId") == "cityItemScrl69":
                    scroll_cell = (x * size + size // 2, y * size + size // 2)
                    break
            if scroll_cell:
                break
        if scroll_cell:
            break
    d.test.assertIsNotNone(scroll_cell, "The paid scroll must occupy a visible bag cell")
    for event in (0x401, 0x402):
        d.call(view, "mouseEvent", gui, event, 1, *scroll_cell)
    d.test.assertTrue(d.call(button, "getBoolProperty", "enabled"))
    _, _, width, height = d.call(button, "getResolvedRect")
    for event in (0x401, 0x402):
        d.call(button, "mouseEvent", gui, event, 1, width // 2, height // 2)
    d.pump()
    chooser = d.nativePanel("CGameCampaignBrowserPanel")
    if cancel:
        d._cancelUiChoice(gui, chooser, ())
    else:
        d._chooseUiRow(gui, chooser, target_name)
    d.call(panel, "keyboardEvent", gui, 768, 27)
    d.pump()


def charmPersonRoute(d):
    start(d)
    seller = "cityAr0703Actor2"
    stock = "plugin_cityStockSold_STO0703_91"
    QuestRoute(d).contact(seller)
    before = resources(d)
    d.choose(seller + "Dialog", "buyStoreSto070391")
    paid = resources(d)
    d.check(
        CHARM_PERSON_PREFIX + "paid",
        paid[0] == before[0] - 150 and paid[2]["SCRL69"] == before[2]["SCRL69"] + 1 and d.number(stock) == 1,
        paid=before[0] - paid[0],
        unitsSold=d.number(stock),
    )
    castPurchasedCharm(d, seller, cancel=True)
    d.check(CHARM_PERSON_PREFIX + "cancel", resources(d) == paid)
    slot = d._slot("charm-person-purchased")
    d.test.assertTrue(d.engine("CMapLoader.saveWithResult", d.game_map, slot))

    def charm(target):
        return [e for e in d.call(d.object(target), "getEffects") if d.call(e, "getTypeId") == "cityCharmEffect"]

    def restore(slot):
        d.game_map = d.player = None
        d.game = d.engine("CGameLoader.loadGame")
        d.engine("CGameLoader.loadSavedGame", d.game, slot)
        d.refresh()

    # Two mutually exclusive outcomes from a legitimately purchased scroll and save.
    # Reload advances no quest, restores the exact paid inventory, and leaves each new d20 roll to the engine.
    for desired, target in ((False, seller), (True, "cityAr0703Actor1")):
        for attempt in range(24):
            restore(slot)
            d.test.assertEqual(paid, resources(d))
            d.test.assertEqual(1, d.number(stock))
            if target != seller:
                QuestRoute(d).contact(target)
            d.test.assertFalse(charm(target))
            castPurchasedCharm(d, target)
            d.test.assertEqual(before[2]["SCRL69"], resources(d)[2]["SCRL69"])
            effects = charm(target)
            if bool(effects) == desired:
                break
        else:
            d.test.fail(("Native saving throw outcome did not occur within the replay budget", target, desired))
        d.check(CHARM_PERSON_PREFIX + ("charmed" if desired else "resists"), True, target=target, paidRolls=attempt + 1)
    effect = effects[0]
    deadline = d.call(effect, "getNumericProperty", "plugin_cityCharmExpiresAt")
    d.test.assertEqual(17, deadline - d.number("plugin_cityTicks"))
    d.test.assertEqual("AR0703", d.call(effect, "getStringProperty", "plugin_cityCharmArea"))
    active_slot = d._slot("charmed-ordulinian")
    d.test.assertTrue(d.engine("CMapLoader.saveWithResult", d.game_map, active_slot))
    actions = d.call(d.player, "getEffectiveInteractions")
    attack = next(action for action in actions if d.call(action, "getTypeId") == "Attack")
    d.call(d.player, "useAction", attack, d.object(target))
    d.pump()
    d.check(CHARM_PERSON_PREFIX + "attack", not charm(target), target=target)
    restore(active_slot)
    restored = charm(target)
    d.check(
        CHARM_PERSON_PREFIX + "reload",
        len(restored) == 1 and d.call(restored[0], "getNumericProperty", "plugin_cityCharmExpiresAt") == deadline,
        deadline=deadline,
    )
    travel(d, "AR0800")
    d.test.assertTrue(charm(target), "Leaving a stationary charmed target must preserve the effect until its deadline")
    d.waitTurns(17, lambda: d.number("plugin_cityTicks") >= deadline)
    d.check(CHARM_PERSON_PREFIX + "expires", not charm(target), deadline=deadline, ticks=d.number("plugin_cityTicks"))


CASES += (
    RouteCase(
        "baldurs-gate-voleta-maze-warning",
        MAP,
        (MAP,),
        VOLETA_BRANCHES,
        voletaRoute,
        classes=("Warrior",),
        sources=SOURCES,
        duration_seconds=1200,
        isolated_gui=True,
    ),
    RouteCase(
        "baldurs-gate-charm-person-scroll",
        MAP,
        (MAP,),
        CHARM_PERSON_BRANCHES,
        charmPersonRoute,
        classes=("Sorcerer",),
        sources=SOURCES + ("tests/fixtures/baldurs_gate_city_charm_person.json",),
        duration_seconds=900,
        isolated_gui=True,
    ),
)
SOURCE_BRANCHES["res/maps/baldursGate/script.py:BaldursGateCharmPersonScroll.onUse"] = CHARM_PERSON_BRANCHES
SOURCE_BRANCHES["res/maps/baldursGate/script.py:BaldursGateCharmBreakTrigger.trigger"] = (
    CHARM_PERSON_PREFIX + "attack",
)

SCAR_AUDIENCE_PREFIX = "baldursGate.scarAudience."


class ScarAudienceQuestRoute(QuestRoute):
    def contact(self, name):
        actor = self.d.object(name)
        x, y, z = self.d.coords(actor)
        walkable, portals = cityMovementCells(avoid_interactions=True)
        adjacents = ((x + 1, y, z), (x - 1, y, z), (x, y + 1, z), (x, y - 1, z))
        doorstep = next(point for point in adjacents if point in walkable and point not in portals)
        approachCitySpeakerUi(self.d, name, doorstep)


def scarAudienceRoute(d, *, origin):
    start(d)
    scar, duke = "cityAr0607ScriptActorScar", "cityAr0608ScriptActorDeltan"
    d.test.assertIsNone(d.object(duke, required=False))
    if origin in ("denied", "declined"):
        d.navigateTo("cityStart")
        historyDialogUi(d, "historyScarDenied" if origin == "denied" else "historyScarDeclined")
        historyDialogUi(d, "finishHistoryChoices")
        d.saveAndReload("scar-bridge-history-" + origin)
        d.test.assertEqual(origin, read(d, d.game_map, "plugin_cityHistory", {})["scarBridge"])
        d.test.assertEqual(8, d.number("plugin_cityScarMission"))
    elif origin == "killed":
        # Scar is a veteran officer. Recruit his opponents through normal city conversations.
        d.navigateTo("cityStart")
        historyDialogUi(d, "historyEldothJoined")
        d.chooseUi("cityStartDialog", "encounterQuayle", immediate=True)
        planner = ScarAudienceQuestRoute(d)
        for name in ("cityCampaignNpc13", "cityCampaignNpc19", "cityCampaignNpc15"):
            planner.contact(name)
            d.chooseUi(name + "Dialog", "recruit", immediate=True)
        d.test.assertEqual(4, len(read(d, d.object("cityClock"), "plugin_cityRoster", [])))
        planner.contact(scar)
        nativeVictory(d, scar)
        d.test.assertEqual(1, d.number("plugin_cityScarKilled"))
        d.saveAndReload("scar-fallen-before-audience")
        d.test.assertIsNone(d.object(duke, required=False))
        travel(d, "AR0608", movement_cells=cityMovementCells(avoid_interactions=True))
        d.test.assertEqual(2, d.number("plugin_cityScarKilled"))
    elif origin == "sewerOffer":
        approachCitySpeakerUi(d, scar, (159, 82, 3))
        d.chooseUi(scar + "Dialog", "acceptScarSevenSuns", immediate=True)
        merchant = "cityAr0601Actor1"
        ScarAudienceQuestRoute(d).contact(merchant)
        merchantPrerequisiteTalk(d, merchant)
        approachCitySpeakerUi(d, scar, (159, 82, 3))
        d.chooseUi(scar + "Dialog", "questScarSevenSunsComplete", immediate=True)
        d.chooseUi(scar + "Dialog", "acceptScarDoppelgangers", immediate=True)
        gold, exp = resources(d)[:2]
        d.chooseUi(scar + "Dialog", "talk", dialogue_choices=["failedClearance", "hearSewerJob", "declineSewers"])
        d.test.assertEqual((gold + 2000, exp), resources(d)[:2])
        d.test.assertEqual("closedUnsolved", state(d, "scarDoppelgangers"))
        d.test.assertEqual("notStarted", state(d, "scarSewers"))
        d.test.assertEqual(5, d.number("plugin_cityScarMission"))
    else:
        approachCitySpeakerUi(d, scar, (159, 82, 3))
        d.chooseUi(scar + "Dialog", "acceptScarSevenSuns", immediate=True)
        if origin == "report":
            merchant = SEVEN_SUNS_WARNING_ACTOR
            x, y, z = d.coords(d.object(merchant))
            approachCitySpeakerUi(d, merchant, (x + 1, y, z))
            d.chooseUi(merchant + "Dialog", "talk", dialogue_choices=["0", "7"])
            d.test.assertEqual([0, 7, 9], sevenSunsReceipt(d)["edges"])
            approachCitySpeakerUi(d, scar, (159, 82, 3))
        gold, exp = resources(d)[:2]
        answer = "reportAndStop" if origin == "report" else "noFindings"
        d.chooseUi(scar + "Dialog", "talk", selected_id=answer)
        if origin == "report":
            d.test.assertEqual("completed", state(d, "scarSevenSuns"))
            d.test.assertEqual((gold + 4000, exp + 5000), resources(d)[:2])
        else:
            d.test.assertEqual("closedUnsolved", state(d, "scarSevenSuns"))
            d.test.assertEqual((gold, exp), resources(d)[:2])
        d.test.assertEqual(5, d.number("plugin_cityScarMission"))
    if origin != "killed":
        approachCitySpeakerUi(d, scar, (29, 149, 0))
        if origin == "denied":
            d.chooseUi(scar + "Dialog", "talk", dialogue_choices=["refuse", "persist"])
            d.test.assertEqual(6, d.number("plugin_cityScarMission"))
            d.saveAndReload("scar-outside-after-refusal")
            d.chooseUi(scar + "Dialog", "talk", selected_id="refuseAgain")
            d.test.assertEqual(6, d.number("plugin_cityScarMission"))
        before = resources(d)[:2]
        if origin == "declined":
            d.chooseUi(scar + "Dialog", "talk", dialogue_choices=["refuse", "accept"])
        elif origin == "nothing":
            d.chooseUi(scar + "Dialog", "acceptScarAudience", immediate=True)
        else:
            d.chooseUi(scar + "Dialog", "talk", selected_id="accept")
        d.test.assertEqual(7, d.number("plugin_cityScarMission"))
        d.test.assertEqual(before, resources(d)[:2])
        d.test.assertEqual("AR0608", currentArea(d))
        d.test.assertEqual("AR0608", currentArea(d, d.object(scar)))
    d.test.assertEqual("notStarted", state(d, "scarSewers"))
    d.test.assertEqual("notStarted", state(d, "eltanIronThrone"))
    d.saveAndReload("scar-audience-admitted-" + origin)
    d.test.assertEqual("AR0608", currentArea(d))
    x, y, z = d.coords(d.object(duke))
    approachCitySpeakerUi(d, duke, (x + 1, y, z))
    d.chooseUi(duke + "Dialog", "acceptEltanIronThrone", immediate=True)
    d.test.assertEqual("active", state(d, "eltanIronThrone"))
    d.test.assertEqual("notStarted", state(d, "scarSewers"))
    d.check(
        SCAR_AUDIENCE_PREFIX + origin,
        True,
        audience=currentArea(d),
        cause=origin,
        scarMission=d.number("plugin_cityScarMission"),
        scarKilled=d.number("plugin_cityScarKilled"),
    )


for _origin in ("denied", "declined", "nothing", "report", "sewerOffer", "killed"):
    CASES += (
        RouteCase(
            "baldurs-gate-scar-audience-" + _origin,
            MAP,
            (MAP,),
            (SCAR_AUDIENCE_PREFIX + _origin,),
            partial(scarAudienceRoute, origin=_origin),
            classes=("Warrior",),
            sources=SOURCES,
            duration_seconds=900,
            isolated_gui=True,
            collect_combat_loot=True,
        ),
    )
for _method, _origins in {
    "historyScarDenied": ("denied",),
    "historyScarDeclined": ("declined",),
    "canRecordScarHistory": ("denied", "declined"),
    "canAcceptScarAudience": ("denied", "declined", "nothing"),
    "acceptScarAudience": ("nothing",),
}.items():
    SOURCE_BRANCHES["res/maps/baldursGate/script.py:BaldursGateDialog." + _method] = tuple(
        SCAR_AUDIENCE_PREFIX + origin for origin in _origins
    )
