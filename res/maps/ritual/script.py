def load(self, context):
    from game import resumableHook, uiRequest, flowGame, removeObjectsFlow
    from game import showRewardReceiptFlow
    from game import rewardSnapshot, spawnObjectsFlow
    from game import CDialog
    from game import CEvent
    from game import CQuest
    from game import mapQuest
    from game import CTrigger
    from game import register
    from game import trigger

    # The plugin sandbox only allows importing the game and json modules;
    # game re-exports the campaign driver (res/campaign.py) as an attribute.
    from game import campaign, narrative

    # Scenario outcomes this map reports through campaign.complete_scenario;
    # campaign manifests route them (see docs/design/multilevel_campaign.md).
    # Both outcomes require the anchors, leader, and an authored captive resolution.
    CAMPAIGN_OUTCOMES = ("good_ending", "bad_ending")

    def ensure_quest(player, quest_name):
        for quest in player.getQuests():
            if quest.getName() == quest_name:
                return
        player.addQuest(quest_name)

    def start_ritual(game_map):
        if game_map.getBoolProperty("ritual_active"):
            return
        game_map.setBoolProperty("ritual_active", True)
        game_map.setBoolProperty("ritual_started", True)
        game_map.setNumericProperty("ritual_last_wave_turn", game_map.getTurn())
        game_map.setNumericProperty("ritual_last_tick_turn", game_map.getTurn())
        game_map.getGame().getGuiHandler().notify("The sanctum erupts. The soul-binding ritual has begun.")

    def spawnWaveFlow(game_map):
        spawn_points = ["waveSpawnNorth", "waveSpawnWest", "waveSpawnEast"]
        countdown = game_map.getNumericProperty("ritual_countdown")
        if countdown <= 4:
            wave = ["ritualMage", "ritualPritz", "ritualCultist"]
        elif countdown <= 8:
            wave = ["ritualPritz", "ritualCultist"]
        else:
            wave = ["ritualCultist"]

        placements = []
        for i, unit in enumerate(wave):
            marker = game_map.getObjectByName(spawn_points[i % len(spawn_points)])
            if marker:
                coords = marker.getCoords()
                placements.append((unit, coords.x, coords.y, coords.z))
        yield from spawnObjectsFlow(game_map, game_map, "pendingRitualWave", placements)

    def trySpawnLeaderFlow(game_map):
        if game_map.getBoolProperty("leader_spawned") or game_map.getBoolProperty("leader_defeated"):
            return
        spawn_marker = game_map.getObjectByName("bossSpawn")
        if not spawn_marker:
            return
        leader = game_map.getObjectByName("ritualLeader")
        registered = leader is not None
        if not registered:
            leader = game_map.getGame().createObject("ritualLeaderTemplate")
        if leader:
            if not registered:
                leader.setStringProperty("name", "ritualLeader")
                game_map.addObject(leader)
            target = spawn_marker.getCoords()
            placed = leader.getCoords() if registered else None
            if placed is None or (placed.x, placed.y, placed.z) != (target.x, target.y, target.z):
                yield uiRequest("gui.moveTo", leader, target.x, target.y, target.z)
            game_map.setBoolProperty("leader_spawned", True)
            game_map.getGame().getGuiHandler().notify("The Ritual Leader descends into the sanctum!")

    def setBadOutcomeFlow(game_map, message, reward_before=None):
        if game_map.getBoolProperty("good_ending") or game_map.getBoolProperty("bad_ending"):
            if reward_before is not None:
                (
                    yield from showRewardReceiptFlow(
                        flowGame(game_map.getGame()), "The broken ritual", reward_before, message
                    )
                )
            return
        game_map.setBoolProperty("bad_ending", True)
        game_map.setBoolProperty("ritual_active", False)
        game_map.setBoolProperty("ritual_finished", True)
        if reward_before is not None:
            (
                yield from showRewardReceiptFlow(
                    flowGame(game_map.getGame()), "The ritual is lost", reward_before, message
                )
            )
        else:
            (yield uiRequest("showReader", flowGame(game_map.getGame()), "The ritual is lost", message))

    def updateAnchorProgressFlow(game_map):
        if game_map.getNumericProperty("anchors_destroyed_count") >= 3 and not game_map.getBoolProperty(
            "anchors_destroyed"
        ):
            game_map.setBoolProperty("anchors_destroyed", True)
            game_map.getGame().getGuiHandler().notify("All anchors are down. The leader is exposed.")
            (yield from trySpawnLeaderFlow(game_map))

    @register(context)
    class StartEvent(CEvent):
        @resumableHook
        def onEnter(self, event):
            if event.getCause().getName() != "player":
                return
            game_map = self.getMap()
            if game_map.getBoolProperty("ritual_initialized"):
                yield from removeObjectsFlow(game_map, lambda obj: obj.getName() == self.getName())
                return

            game_map.setBoolProperty("ritual_initialized", True)
            game_map.setBoolProperty("ritual_started", False)
            game_map.setBoolProperty("ritual_active", False)
            game_map.setBoolProperty("ritual_finished", False)
            game_map.setBoolProperty("anchors_destroyed", False)
            game_map.setBoolProperty("anchor_north_destroyed", False)
            game_map.setBoolProperty("anchor_crypt_destroyed", False)
            game_map.setBoolProperty("anchor_sanctum_destroyed", False)
            game_map.setBoolProperty("leader_spawned", False)
            game_map.setBoolProperty("leader_defeated", False)
            game_map.setBoolProperty("captive_lost", False)
            game_map.setBoolProperty("captive_freed", False)
            game_map.setBoolProperty("good_ending", False)
            game_map.setBoolProperty("bad_ending", False)
            game_map.setBoolProperty("reward_claimed", False)
            game_map.setBoolProperty("ritual_resolution_chosen", False)
            game_map.setNumericProperty("anchors_destroyed_count", 0)
            game_map.setNumericProperty("ritual_countdown", 14)
            game_map.setNumericProperty("ritual_last_wave_turn", 0)
            game_map.setNumericProperty("ritual_last_tick_turn", 0)
            player = event.getCause()
            ensure_quest(player, "ritualQuest")
            ensure_quest(player, "destroyAnchorsQuest")
            ensure_quest(player, "rescueCaptiveQuest")
            ensure_quest(player, "finalResolutionQuest")
            (
                yield uiRequest(
                    "showReader", flowGame(game_map.getGame()), "The chapel ritual", self.getStringProperty("text")
                )
            )

            (yield from removeObjectsFlow(game_map, lambda ob: ob.getName() == self.getName()))

    @register(context)
    @mapQuest("ritual")
    class RitualQuest(CQuest):
        def isCompleted(self):
            game_map = self.getGame().getMap()
            return game_map.getBoolProperty("anchors_destroyed") and game_map.getBoolProperty("leader_defeated")

        def getObjective(self):
            game_map = self.getGame().getMap()
            if not game_map.getBoolProperty("anchors_destroyed"):
                return "Break all three ritual anchors before the final chant finishes."
            if not game_map.getBoolProperty("leader_defeated"):
                return "Defeat the ritual leader now that the anchors are broken."
            return "Reach the captive and decide the chapel's fate."

        def getReward(self):
            return "Opens the road to the siege after you resolve the captive's fate."

        def getHint(self):
            return "The witness and chapel records describe where the anchors stand."

        def onComplete(self):
            pass

    @register(context)
    @mapQuest("ritual")
    class DestroyAnchorsQuest(CQuest):
        def isCompleted(self):
            return self.getGame().getMap().getBoolProperty("anchors_destroyed")

        def getObjective(self):
            count = self.getGame().getMap().getNumericProperty("anchors_destroyed_count")
            return f"Destroy the north, crypt, and sanctum anchors ({count}/3 destroyed)."

        def getReward(self):
            return "Summons the exposed ritual leader."

        def getHint(self):
            return "One anchor is in the chapel, one in the crypt, and one near the sanctum glass."

        def onComplete(self):
            pass

    @register(context)
    @mapQuest("ritual")
    class RescueCaptiveQuest(CQuest):
        def isCompleted(self):
            game_map = self.getGame().getMap()
            return game_map.getBoolProperty("captive_freed") or game_map.getBoolProperty("captive_lost")

        def getObjective(self):
            if self.getGame().getMap().getBoolProperty("captive_lost"):
                return "The captive was lost to the rite."
            return "Free the captive after the leader falls."

        def getReward(self):
            if self.getGame().getMap().getBoolProperty("captive_lost"):
                return "100 gold when you bring the broken ritual's warning to the gatehouse."
            return "300 gold and a Life Potion if the captive survives."

        def getHint(self):
            return "The stained-glass prison opens only after the anchors and leader are gone."

        def onComplete(self):
            pass

    @register(context)
    @mapQuest("ritual")
    class FinalResolutionQuest(CQuest):
        def isCompleted(self):
            game_map = self.getGame().getMap()
            return (
                game_map.getBoolProperty("anchors_destroyed")
                and game_map.getBoolProperty("leader_defeated")
                and (game_map.getBoolProperty("good_ending") or game_map.getBoolProperty("ritual_resolution_chosen"))
            )

        def getObjective(self):
            return "Resolve whether the chapel becomes a rescue or a warning."

        def getReward(self):
            return "Continues to the siege with a rescued captive or a warning about their loss."

        def getHint(self):
            return "Return to the captive once the sanctum is quiet."

        def onComplete(self):
            pass

    @register(context)
    class ChapelWarningDialog(CDialog):
        pass

    @register(context)
    class RecordsDialog(CDialog):
        pass

    @register(context)
    class CapturedSoulDialog(CDialog):
        def canContinueAfterLoss(self):
            game_map = self.getGame().getMap()
            if not (
                game_map.getBoolProperty("captive_lost")
                and game_map.getBoolProperty("anchors_destroyed")
                and game_map.getBoolProperty("leader_defeated")
            ):
                return False
            if game_map.getBoolProperty("ritual_resolution_chosen") and not campaign.hasPendingTransition(
                self.getGame()
            ):
                return False
            captive = game_map.getObjectByName("ritualCaptive")
            player = game_map.getPlayer()
            if not captive or not player:
                return False
            here, destination = player.getCoords(), captive.getCoords()
            return (here.x, here.y, here.z) == (destination.x, destination.y, destination.z)

        @resumableHook
        def continueAfterLoss(self):
            if not self.canContinueAfterLoss():
                return
            game_map = self.getGame().getMap()
            player = game_map.getPlayer()
            if game_map.getBoolProperty("ritual_resolution_chosen"):
                (yield from campaign.retryPendingFlow(self.getGame()))
                return
            game_map.setBoolProperty("ritual_resolution_chosen", True)
            narrative.recordRitualOutcome(self.getGame(), "bad")
            reward_before = rewardSnapshot(player)
            if not game_map.getBoolProperty("reward_claimed"):
                game_map.setBoolProperty("reward_claimed", True)
                player.addGold(100)
            campaign.prepareCompletion(self.getGame(), "bad_ending", fallback_map="siege")
            (
                yield from showRewardReceiptFlow(
                    flowGame(self.getGame()),
                    "The chapel's warning",
                    reward_before,
                    narrative.ritualSummary(self.getGame()),
                )
            )
            (yield uiRequest("gui.checkQuests", player))
            (yield from campaign.complete_scenarioFlow(self.getGame(), "bad_ending", fallback_map="siege"))

        def can_free_captive(self):
            game_map = self.getGame().getMap()
            return (
                game_map.getBoolProperty("anchors_destroyed")
                and game_map.getBoolProperty("leader_defeated")
                and not game_map.getBoolProperty("captive_lost")
                and not game_map.getBoolProperty("captive_freed")
            )

        def is_captive_lost(self):
            return self.getGame().getMap().getBoolProperty("captive_lost")

        def is_captive_freed(self):
            return self.getGame().getMap().getBoolProperty("captive_freed")

        def need_more_work(self):
            game_map = self.getGame().getMap()
            return (
                not self.can_free_captive()
                and not game_map.getBoolProperty("captive_lost")
                and not self.is_captive_freed()
            )

        @resumableHook
        def free_captive(self):
            game_map = self.getGame().getMap()
            if not self.can_free_captive():
                return

            player = game_map.getPlayer()
            game_map.setBoolProperty("captive_freed", True)
            game_map.setBoolProperty("good_ending", True)
            game_map.setBoolProperty("ritual_finished", True)
            game_map.setBoolProperty("ritual_resolution_chosen", True)
            narrative.recordRitualOutcome(self.getGame(), "good")

            if not game_map.getBoolProperty("reward_claimed"):
                reward_before = rewardSnapshot(player)
                game_map.setBoolProperty("reward_claimed", True)
                player.addGold(300)
                player.addItem("LifePotion")
                campaign.prepareCompletion(self.getGame(), "good_ending", fallback_map="siege")
                (
                    yield from showRewardReceiptFlow(
                        flowGame(self.getGame()),
                        "The captive is free",
                        reward_before,
                        "You earn 300 gold and a Life Potion. The rescued captive points toward a siege beyond the marsh.",
                    )
                )
            campaign.prepareCompletion(self.getGame(), "good_ending", fallback_map="siege")
            (yield uiRequest("gui.checkQuests", player))
            (yield from campaign.complete_scenarioFlow(self.getGame(), "good_ending", fallback_map="siege"))

    @trigger(context, "onTurn", "ritualTurnAnchor")
    class RitualTurnTrigger(CTrigger):
        @resumableHook
        def trigger(self, object, event):
            game_map = object.getMap()
            if not game_map.getBoolProperty("ritual_active") or game_map.getBoolProperty("ritual_finished"):
                return

            current_turn = game_map.getTurn()
            if game_map.getStringProperty("pendingRitualWave"):
                yield from spawnWaveFlow(game_map)
                game_map.setNumericProperty("ritual_last_wave_turn", current_turn)
                yield from updateAnchorProgressFlow(game_map)
            last_tick = game_map.getNumericProperty("ritual_last_tick_turn")
            if current_turn - last_tick >= 5:
                countdown = game_map.getNumericProperty("ritual_countdown") - 1
                game_map.setNumericProperty("ritual_countdown", countdown)
                game_map.setNumericProperty("ritual_last_tick_turn", current_turn)

                if countdown == 8:
                    game_map.getGame().getGuiHandler().notify("The chant quickens. The stained glass darkens.")
                if countdown == 4:
                    game_map.getGame().getGuiHandler().notify("The chapel trembles. The captive is almost lost.")
                if countdown <= 0:
                    game_map.setBoolProperty("captive_lost", True)
                    (
                        yield from setBadOutcomeFlow(
                            game_map, "The final verse completes. The captive soul is bound forever."
                        )
                    )
                    return

            last_wave = game_map.getNumericProperty("ritual_last_wave_turn")
            if current_turn - last_wave >= 4 and not game_map.getBoolProperty("anchors_destroyed"):
                yield from spawnWaveFlow(game_map)
                game_map.setNumericProperty("ritual_last_wave_turn", current_turn)

            if game_map.getBoolProperty("anchors_destroyed") and not game_map.getBoolProperty("leader_spawned"):
                (yield from trySpawnLeaderFlow(game_map))

    @trigger(context, "onEnter", "ritualWitness")
    class WitnessTrigger(CTrigger):
        @resumableHook
        def trigger(self, object, event):
            if event.getCause().isPlayer():
                game = flowGame(object.getGame())
                dialog = game.createObject("chapelWarningDialog")
                narrative.appendDialogContext(dialog, "ENTRY", narrative.townRecap(game))
                (yield uiRequest("gui.showDialog", dialog))

    @trigger(context, "onEnter", "chapelRecords")
    class RecordsTrigger(CTrigger):
        @resumableHook
        def trigger(self, object, event):
            if event.getCause().isPlayer():
                (yield uiRequest("gui.showDialog", object.getGame().createObject("recordsDialog")))

    @trigger(context, "onEnter", "sanctumThreshold")
    class SanctumTrigger(CTrigger):
        def trigger(self, object, event):
            if event.getCause().isPlayer():
                start_ritual(object.getMap())

    @trigger(context, "onDestroy", "anchorNorth")
    class AnchorNorthTrigger(CTrigger):
        @resumableHook
        def trigger(self, object, event):
            game_map = object.getMap()
            if game_map.getBoolProperty("anchor_north_destroyed"):
                return
            game_map.setBoolProperty("anchor_north_destroyed", True)
            game_map.incProperty("anchors_destroyed_count", 1)
            start_ritual(game_map)
            game_map.getGame().getGuiHandler().notify(object.getStringProperty("message"))
            yield from spawnWaveFlow(game_map)
            (yield from updateAnchorProgressFlow(game_map))

    @trigger(context, "onDestroy", "anchorCrypt")
    class AnchorCryptTrigger(CTrigger):
        @resumableHook
        def trigger(self, object, event):
            game_map = object.getMap()
            if game_map.getBoolProperty("anchor_crypt_destroyed"):
                return
            game_map.setBoolProperty("anchor_crypt_destroyed", True)
            game_map.incProperty("anchors_destroyed_count", 1)
            start_ritual(game_map)
            game_map.getGame().getGuiHandler().notify(object.getStringProperty("message"))
            yield from spawnWaveFlow(game_map)
            (yield from updateAnchorProgressFlow(game_map))

    @trigger(context, "onDestroy", "anchorSanctum")
    class AnchorSanctumTrigger(CTrigger):
        @resumableHook
        def trigger(self, object, event):
            game_map = object.getMap()
            if game_map.getBoolProperty("anchor_sanctum_destroyed"):
                return
            game_map.setBoolProperty("anchor_sanctum_destroyed", True)
            game_map.incProperty("anchors_destroyed_count", 1)
            start_ritual(game_map)
            game_map.getGame().getGuiHandler().notify(object.getStringProperty("message"))
            yield from spawnWaveFlow(game_map)
            (yield from updateAnchorProgressFlow(game_map))

    @trigger(context, "onDestroy", "ritualLeader")
    class RitualLeaderTrigger(CTrigger):
        @resumableHook
        def trigger(self, object, event):
            game_map = object.getMap()
            game_map.setBoolProperty("leader_defeated", True)
            game_map.setBoolProperty("ritual_active", False)

            if game_map.getBoolProperty("captive_lost"):
                (yield from setBadOutcomeFlow(game_map, "The leader falls, but the soul-binding is already complete."))
                game_map.getGame().getGuiHandler().notify(
                    "The rite is broken. Return to the stained glass prison and carry its warning to the gatehouse."
                )
                return

            game_map.getGame().getGuiHandler().notify(
                "The leader is dead. Reach the stained glass prison and free the captive."
            )

    @trigger(context, "onEnter", "ritualCaptive")
    class CaptiveTrigger(CTrigger):
        @resumableHook
        def trigger(self, object, event):
            if event.getCause().isPlayer():
                (yield uiRequest("gui.showDialog", object.getGame().createObject("capturedSoulDialog")))

    @trigger(context, "onEnter", "hazardNorth")
    class HazardNorthTrigger(CTrigger):
        @resumableHook
        def trigger(self, object, event):
            if event.getCause().isPlayer() and object.getMap().getBoolProperty("ritual_active"):
                object.getGame().getGuiHandler().notify("Soulfire erupts from the floor. Move quickly.")
                coords = object.getMap().getObjectByName("waveSpawnNorth").getCoords()
                yield uiRequest("gui.addObjectByName", object.getMap(), "ritualCultist", coords.x, coords.y, coords.z)

    @trigger(context, "onEnter", "hazardCenter")
    class HazardCenterTrigger(CTrigger):
        def trigger(self, object, event):
            if event.getCause().isPlayer() and object.getMap().getBoolProperty("ritual_active"):
                object.getGame().getGuiHandler().notify("The glass hums and drains your strength.")

    @trigger(context, "onEnter", "hazardSouth")
    class HazardSouthTrigger(CTrigger):
        @resumableHook
        def trigger(self, object, event):
            if event.getCause().isPlayer() and object.getMap().getBoolProperty("ritual_active"):
                object.getGame().getGuiHandler().notify("Crypt vents exhale poison. More defenders gather.")
                coords = object.getMap().getObjectByName("waveSpawnWest").getCoords()
                yield uiRequest("gui.addObjectByName", object.getMap(), "ritualPritz", coords.x, coords.y, coords.z)

    @trigger(context, "onEnter", "entryCourtyard")
    class EntryCourtyardTrigger(CTrigger):
        def trigger(self, object, event):
            if event.getCause().isPlayer() and not object.getMap().getBoolProperty("seen_entry_courtyard"):
                object.getMap().setBoolProperty("seen_entry_courtyard", True)
                object.getGame().getGuiHandler().notify(
                    "You step into the chapel courtyard, where rain masks whispered chants."
                )

    @trigger(context, "onEnter", "outerChapel")
    class OuterChapelTrigger(CTrigger):
        def trigger(self, object, event):
            if event.getCause().isPlayer() and not object.getMap().getBoolProperty("seen_outer_chapel"):
                object.getMap().setBoolProperty("seen_outer_chapel", True)
                object.getGame().getGuiHandler().notify("The outer chapel reeks of incense and blood.")

    @trigger(context, "onEnter", "sideCrypt")
    class SideCryptTrigger(CTrigger):
        def trigger(self, object, event):
            if event.getCause().isPlayer() and not object.getMap().getBoolProperty("seen_side_crypt"):
                object.getMap().setBoolProperty("seen_side_crypt", True)
                object.getGame().getGuiHandler().notify("The side crypt is lined with fresh ritual carvings.")

    @trigger(context, "onEnter", "ritualSanctum")
    class SanctumAreaTrigger(CTrigger):
        def trigger(self, object, event):
            if event.getCause().isPlayer() and not object.getMap().getBoolProperty("seen_ritual_sanctum"):
                object.getMap().setBoolProperty("seen_ritual_sanctum", True)
                object.getGame().getGuiHandler().notify("The ritual sanctum burns with violet fire around the prison.")
