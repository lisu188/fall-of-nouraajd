# Copyright (C) 2026 Andrzej Lis
# SPDX-License-Identifier: GPL-3.0-or-later

from copy import deepcopy
import json
from types import FunctionType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from res.plugins.octobogz_hunt import ACTOR_NAMES, REGISTRY_PREFIX, SLOT_NAMES, SPAWN_CELLS
from tests.octobogz_fixture_diagnostics import huntFixtureBoundary, huntFixtureFailure


class OctobogzFixtureDiagnosticsTest(unittest.TestCase):
    def testMissingActorExplainsSourceFixtureFailureAndKeepsInstalledHarnessIndependent(self):
        import test as harness

        record = {"name": ACTOR_NAMES[0], "status": "pending"}
        state = {"stage": "scout", "slots": {"scout": record}}
        game_map = Mock()
        game_map.getGame.return_value.getMap.return_value = game_map
        game_map.getStringProperty.return_value = REGISTRY_PREFIX + json.dumps(state)
        game_map.getObjectByName.return_value = None
        game_map.canStep.return_value = False
        game_map.getObjectsAtCoords.return_value = []
        with (
            patch.object(harness, "pump_event_loop"),
            patch.dict("sys.modules", {"game": SimpleNamespace(Coords=lambda x, y, z: (x, y, z))}),
            self.assertRaises(AssertionError) as failure,
        ):
            harness.completeOctobogzFixture(game_map)
        detail = failure.exception.args[0]
        self.assertIn("boundaries", detail)
        self.assertEqual("after-start", detail["boundaries"][0]["phase"])
        self.assertEqual(state, detail["boundaries"][0]["registry"])
        self.assertEqual("scout", detail["slot"])
        self.assertEqual(25, len(detail["placement"]))
        with (
            patch.object(harness, "pump_event_loop"),
            patch.object(harness, "SOURCE_UI_TESTS_AVAILABLE", False),
            patch.dict("sys.modules", {"tests.octobogz_fixture_diagnostics": None}),
            self.assertRaises(AssertionError) as installed_failure,
        ):
            harness.completeOctobogzFixture(game_map)
        self.assertEqual(record, installed_failure.exception.args[0])
        isolated = FunctionType(harness.completeOctobogzFixture.__code__, {"json": json, "pump_event_loop": Mock()})
        with self.assertRaises(AssertionError) as isolated_failure:
            isolated(game_map)
        self.assertEqual(record, isolated_failure.exception.args[0])
        game_map.removeObject.assert_not_called()

    def testPendingFailurePreservesRegistryAndReportsAllPlacementCellsAndActorIdentity(self):
        state = {
            "stage": "scout",
            "slots": {
                slot: {"name": name, "status": "living" if slot == "scout" else "pending"}
                for slot, name in zip(SLOT_NAMES, ACTOR_NAMES)
            },
        }
        before = deepcopy(state)
        active = [None]
        actor = SimpleNamespace(
            getName=lambda: ACTOR_NAMES[0],
            getTypeId=lambda: "OctoBogz",
            getHp=lambda: 0,
            getMap=lambda: game_map,
            getCoords=lambda: SimpleNamespace(x=165, y=21, z=0),
        )
        preferred = SPAWN_CELLS[1]
        game_map = SimpleNamespace(
            getStringProperty=lambda name: REGISTRY_PREFIX + json.dumps(state),
            getObjectByName=lambda name: actor if name == ACTOR_NAMES[0] else None,
            getGame=lambda: SimpleNamespace(getMap=lambda: active[0]),
            canStep=lambda coords: (coords.x, coords.y, coords.z) != preferred,
            getObjectsAtCoords=lambda coords: [actor] if (coords.x, coords.y, coords.z) == preferred else [],
        )
        active[0] = game_map
        observations = [huntFixtureBoundary(game_map, "after-scout-removal")]
        detail = huntFixtureFailure(
            game_map,
            "brood",
            observations,
            coords_factory=lambda x, y, z: SimpleNamespace(x=x, y=y, z=z),
        )
        self.assertEqual(before, state)
        self.assertEqual("scout", detail["boundaries"][0]["registry"]["stage"])
        self.assertTrue(detail["boundaries"][0]["activeMap"])
        self.assertEqual(0, detail["boundaries"][0]["actors"]["scout"]["hp"])
        self.assertTrue(detail["boundaries"][0]["actors"]["scout"]["attachedToMap"])
        self.assertIsNone(detail["boundaries"][0]["actors"]["brood"])
        self.assertEqual(25, len(detail["placement"]))
        self.assertEqual(
            {"coords": list(preferred), "canStep": False, "objects": [ACTOR_NAMES[0]]}, detail["placement"][0]
        )
        self.assertTrue(all(cell["canStep"] and not cell["objects"] for cell in detail["placement"][1:]))
        active[0] = object()
        self.assertFalse(huntFixtureBoundary(game_map, "inactive")["activeMap"])


if __name__ == "__main__":
    unittest.main()
