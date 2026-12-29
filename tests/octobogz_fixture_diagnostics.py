# Copyright (C) 2026 Andrzej Lis
# SPDX-License-Identifier: GPL-3.0-or-later
"""Capture quest fixture state without moving, spawning or replacing actors."""

from res.plugins.octobogz_hunt import SLOT_NAMES, SPAWN_CELLS, huntState


def huntFixtureBoundary(game_map, phase):
    state = huntState(game_map)
    actors = {}
    for slot, record in state["slots"].items():
        actor = game_map.getObjectByName(record["name"])
        if actor is None:
            actors[slot] = None
        else:
            coords = actor.getCoords()
            actors[slot] = {
                "name": actor.getName(),
                "typeId": actor.getTypeId(),
                "hp": actor.getHp(),
                "attachedToMap": actor.getMap() == game_map,
                "coords": [coords.x, coords.y, coords.z],
            }
    return {
        "phase": phase,
        "activeMap": game_map.getGame().getMap() == game_map,
        "registry": state,
        "actors": actors,
    }


def huntFixtureFailure(game_map, slot, observations, *, coords_factory=None):
    if coords_factory is None:
        from game import Coords

        coords_factory = Coords
    preferred = SPAWN_CELLS[SLOT_NAMES.index(slot)]
    placement = []
    for radius in range(4):
        cells = sorted(
            (preferred[0] + dx, preferred[1] + dy, preferred[2])
            for dx in range(-radius, radius + 1)
            for dy in range(-radius, radius + 1)
            if abs(dx) + abs(dy) == radius
        )
        for x, y, z in cells:
            coords = coords_factory(x, y, z)
            placement.append(
                {
                    "coords": [x, y, z],
                    "canStep": game_map.canStep(coords),
                    "objects": sorted(obj.getName() for obj in game_map.getObjectsAtCoords(coords)),
                }
            )
    return {"slot": slot, "boundaries": observations, "placement": placement}
