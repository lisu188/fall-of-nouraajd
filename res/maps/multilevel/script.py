def load(self, context):
    from game import resumableHook, uiRequest
    from game import CBuilding
    from game import CEvent
    from game import Coords
    from game import register

    TRANSITION_GUARD = "multilevelTransitionGuard"
    ROUTE = (
        "1,1,0;2,1,0;3,1,0;4,1,0;4,1,1;5,1,1;6,1,1;6,2,1;6,3,1;6,4,1;4,1,1;4,1,0;5,1,0;6,1,0;6,2,0;6,3,0;6,4,0;6,5,0"
    )

    @register(context)
    class LevelStairs(CBuilding):
        def target(self):
            return Coords(
                self.getNumericProperty("targetX"),
                self.getNumericProperty("targetY"),
                self.getNumericProperty("targetZ"),
            )

        def clearNavigationEdge(self):
            game_map = self.getMap()
            if game_map:
                game_map.unregisterNavigationEdgesForObject(self.getName())

        def publishNavigationEdge(self, target):
            game_map = self.getMap()
            if game_map:
                origin = self.getCoords()
                if game_map.hasNavigationEdge(origin, target, self.getName()):
                    return
                if (origin.x, origin.y) == (target.x, target.y) and abs(origin.z - target.z) == 1:
                    game_map.setVerticalRoute(self.getName(), origin, target.z, bidirectional=False)
                    return
                game_map.unregisterNavigationEdgesForObject(self.getName())
                game_map.registerNavigationEdge(origin, target, True, False, 1, self.getName())

        def publishWaypoint(self):
            game_map = self.getMap()
            target = self.target()
            if game_map and game_map.canStep(target):
                self.setBoolProperty("waypoint", True)
                self.setNumericProperty("x", target.x)
                self.setNumericProperty("y", target.y)
                self.setNumericProperty("z", target.z)
                self.publishNavigationEdge(target)
            else:
                self.setBoolProperty("waypoint", False)
                self.clearNavigationEdge()

        def onCreate(self, event):
            self.publishWaypoint()

        def onDestroy(self, event):
            self.clearNavigationEdge()

        def onTurn(self, event):
            self.publishWaypoint()

        @resumableHook
        def onEnter(self, event):
            cause = event.getCause() if event else None
            if not cause or not cause.isPlayer():
                return
            if cause.getBoolProperty(TRANSITION_GUARD):
                cause.setBoolProperty(TRANSITION_GUARD, False)
                return

            game_map = self.getMap()
            target = self.target()
            if not game_map or not game_map.canStep(target):
                self.setBoolProperty("waypoint", False)
                return

            origin = self.getCoords()
            cause.setBoolProperty(TRANSITION_GUARD, True)
            (yield uiRequest("gui.moveTo", cause, target.x, target.y, target.z))
            game_map.setStringProperty("lastLevelTransition", self.getName())
            game_map.setNumericProperty(
                "levelTransitionCount",
                game_map.getNumericProperty("levelTransitionCount") + 1,
            )
            if target.z > origin.z:
                game_map.setBoolProperty("used_stairs_up", True)
            elif target.z < origin.z:
                game_map.setBoolProperty("used_stairs_down", True)

    @register(context)
    class MultilevelStart(CEvent):
        def onCreate(self, event):
            game_map = self.getMap()
            if game_map:
                game_map.setStringProperty("deterministicRoute", ROUTE)

        def onEnter(self, event):
            cause = event.getCause() if event else None
            if cause and cause.isPlayer():
                self.getMap().setBoolProperty("visited_multilevel_start", True)

    @register(context)
    class MultilevelGoal(CEvent):
        def onEnter(self, event):
            cause = event.getCause() if event else None
            if cause and cause.isPlayer():
                level = self.getCoords().z
                game_map = self.getMap()
                game_map.setBoolProperty(f"visited_level_{level}_goal", True)
                if level in (0, 1):
                    goal_id = "upper" if level == 1 else "lower"
                    game_map.setBoolProperty(f"visited_{goal_id}_goal", True)
