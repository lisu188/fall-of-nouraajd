# fall-of-nouraajd c++ dark fantasy game
# Copyright (C) 2026 Andrzej Lis
# SPDX-License-Identifier: GPL-3.0-or-later
"""Actual plugin callbacks must complete one transfer before permitting another."""

from pathlib import Path
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from tests.hook_flow_support import installHookFlows

ROOT = Path(__file__).resolve().parents[1]


def waypointTypes(source=None):
    registered = {}
    game = ModuleType("game")
    game.CBuilding = game.CScroll = type("PluginBase", (), {})
    game.Coords = lambda x, y, z: (x, y, z)
    game.showReader = game.requirementMessage = game.randint = game.claim_once = lambda *args: None

    def register(context):
        def decorate(cls):
            registered[cls.__name__] = cls
            return cls

        return decorate

    game.register = register
    installHookFlows(game)
    namespace = {}
    path = ROOT / "res/plugins/object.py"
    exec(compile(source if source is not None else path.read_text(encoding="utf-8"), str(path), "exec"), namespace)
    with patch.dict("sys.modules", {"game": game}):
        namespace["load"](None, object())
    return registered


class WaypointTraversalTest(unittest.TestCase):
    def pair(self):
        types = waypointTypes()
        left, right = types["Teleporter"](), types["Teleporter"]()
        portals = {"left": left, "right": right}
        game_map = SimpleNamespace(getObjectByName=portals.get, canStep=lambda coords: True)
        for name, portal in portals.items():
            portal.getName = lambda name=name: name
            portal.getMap = lambda: game_map
            portal.getGame = lambda: None
            portal.getCoords = lambda name=name: SimpleNamespace(x=0 if name == "left" else 1, y=0, z=0)
            portal.getBoolProperty = lambda field: True
            portal.getStringProperty = lambda field, name=name: "right" if name == "left" else "left"

        class Creature:
            def __init__(self):
                self.coords = "left"
                self.arrivals = []
                self.origin = None

            def getCoords(self):
                return portals[self.coords].getCoords()

            def getPendingMoveOrigin(self):
                return self.origin

            def moveTo(self, x, y, z):
                if (x, y, z) not in ((0, 0, 0), (1, 0, 0)):
                    raise AssertionError("Unexpected authored movement destination")
                self.setCoords("left" if x == 0 else "right")

            def setCoords(self, coords):
                self.coords = coords
                self.arrivals.append(coords)
                if len(self.arrivals) > 4:
                    raise AssertionError("Recursive return portal did not stop")
                portals[coords].onEnter(SimpleNamespace(getCause=lambda: self))

        return left, right, Creature

    def testPairedTeleportersTransferOnceAndAllowLaterReturnVisits(self):
        left, right, Creature = self.pair()
        creature = Creature()
        event = SimpleNamespace(getCause=lambda: creature)
        left.onEnter(event)
        self.assertEqual("right", creature.coords)
        self.assertEqual(["right"], creature.arrivals)
        right.onEnter(event)
        self.assertEqual("left", creature.coords)
        self.assertEqual(["right", "left"], creature.arrivals)

    def testStandingOnAPairedPortalCanUseItsPublishedEdgeInEitherDirection(self):
        left, right, Creature = self.pair()
        creature = Creature()
        edge = left.getMap().hasNavigationEdge = Mock(return_value=True)
        for source, target in ((left, right), (right, left)):
            creature.origin = source.getCoords()
            creature.setCoords(target.getName())
            self.assertEqual(target.getName(), creature.coords)
            edge.assert_called_once_with(source.getCoords(), target.getCoords(), source.getName())
            edge.reset_mock()
        self.assertEqual(["right", "left"], creature.arrivals)

        creature.origin = None
        left.onEnter(SimpleNamespace(getCause=lambda: creature))
        self.assertEqual(["right", "left", "right"], creature.arrivals)

    def testUnrelatedOrStaleEdgeCannotSuppressOrdinaryPortalEntry(self):
        for case in ("offPortal", "disabled", "redirected", "unpublished"):
            with self.subTest(case=case):
                left, right, Creature = self.pair()
                creature = Creature()
                creature.origin = left.getCoords()
                left.getMap().hasNavigationEdge = Mock(return_value=case != "unpublished")
                if case == "offPortal":
                    creature.origin = SimpleNamespace(x=2, y=0, z=0)
                elif case == "disabled":
                    left.getBoolProperty = lambda field: False
                elif case == "redirected":
                    left.getStringProperty = lambda field: "anotherExit"
                creature.setCoords(right.getName())
                self.assertEqual(["right", "left"], creature.arrivals)

    def testTransferGuardIsReleasedAfterFailedMovement(self):
        left, _right, Creature = self.pair()
        creature = Creature()
        event = SimpleNamespace(getCause=lambda: creature)
        move = creature.setCoords
        creature.setCoords = lambda coords: (_ for _ in ()).throw(RuntimeError("movement failed"))
        with self.assertRaisesRegex(RuntimeError, "movement failed"):
            left.onEnter(event)
        creature.setCoords = move
        left.onEnter(event)
        self.assertEqual("right", creature.coords)
        self.assertEqual(["right"], creature.arrivals)

    def testTransferGuardDoesNotSuppressAnotherCreature(self):
        left, _right, Creature = self.pair()
        first, second = Creature(), Creature()
        first_move = first.setCoords

        def move(coords):
            left.onEnter(SimpleNamespace(getCause=lambda: second))
            first_move(coords)

        first.setCoords = move
        left.onEnter(SimpleNamespace(getCause=lambda: first))
        for creature in (first, second):
            self.assertEqual("right", creature.coords)
            self.assertEqual(["right"], creature.arrivals)

    def testMissingEventCauseAndBlockedExitDoNotMove(self):
        left, _right, Creature = self.pair()
        creature = Creature()
        left.onEnter(None)
        left.onEnter(SimpleNamespace(getCause=lambda: None))
        left.getMap().canStep = lambda coords: False
        left.onEnter(SimpleNamespace(getCause=lambda: creature))
        self.assertEqual("left", creature.coords)
        self.assertEqual([], creature.arrivals)
