# Copyright (C) 2026 Andrzej Lis
# SPDX-License-Identifier: GPL-3.0-or-later
"""Deferred real-extension wait checks; source-only runs do not provide native timing evidence."""

import unittest

from tests import test_python_callback_lifecycle as callback_lifecycle


class WaitStateRuntimeTest(unittest.TestCase):
    runChild = callback_lifecycle.PythonCallbackLifecycleTest.runChild

    def testStrictSetterAndActualNativeFlowRejectInvalidWaitArguments(self):
        output = self.runChild("""
            instance = game.CGameLoader.loadGame()
            foreign = game.CGameLoader.loadGame()
            game.CGameLoader.startGameWithPlayer(instance, 'empty', 'Warrior')
            state = instance.createObject('CWaitState')
            assert isinstance(state, game.CWaitState)
            try:
                for value in (True, False, 1.5, '4', None, -1, 60001, 10 ** 100):
                    try:
                        state.setRemainingMilliseconds(value)
                    except (TypeError, ValueError, OverflowError, RuntimeError):
                        pass
                    else:
                        raise AssertionError(('invalid duration accepted', value))
                    assert state.getRemainingMilliseconds() == 0
                # The generic numeric-property bridge retains its existing integer contract.
                state.setNumericProperty('remainingMilliseconds', 60000)
                assert state.getRemainingMilliseconds() == 60000
                state.setRemainingMilliseconds(0)
                events = []
                def wait(value):
                    try:
                        result = yield {'operation': 'gui.waitMilliseconds', 'args': (value,), 'kwargs': {}}
                        events.append(result)
                    except RuntimeError as failure:
                        events.append(str(failure))
                    finally:
                        events.append('closed')
                instance.runUiFlowLater(lambda: wait(state))
                for _ in range(20):
                    loop.run()
                    if events:
                        break
                assert events == [True, 'closed'], events
                wrong = (True, 1.5, 'state', None, instance.createObject('CItem'), foreign.createObject('CWaitState'))
                for value in wrong:
                    events.clear()
                    instance.runUiFlowLater(lambda value=value: wait(value))
                    for _ in range(20):
                        loop.run()
                        if events:
                            break
                    assert len(events) == 2 and isinstance(events[0], str) and events[1] == 'closed', events
                print('strict native wait duration and token contracts passed', flush=True)
            finally:
                foreign.getContext().shutdown()
                instance.getContext().shutdown()
            """)
        self.assertIn("strict native wait duration and token contracts passed", output)

    def testImportedMapSequenceCommitsOnceThroughTheNativeJournal(self):
        output = self.runChild("""
            instance = game.CGameLoader.loadGame()
            try:
                game.CGameLoader.startGameWithPlayer(instance, 'candlekeep', 'Warrior')
                player = instance.getMap().getPlayer()
                dialog = instance.createObject('firebeadDialog')
                assert dialog.acceptQuest()
                player.addItem('candlekeepIdentifyScroll')
                assert dialog.canReturnQuest()
                before = player.getNumericProperty('exp')
                instance.runUiFlowLater(dialog.getActionFlow('returnQuest'))
                for _ in range(32):
                    loop.run()
                    if dialog.questCompleted() and player.getCompletedQuests():
                        break
                assert dialog.questCompleted()
                assert player.countItems('candlekeepIdentifyScroll') == 0
                assert 'firebeadQuest' in [q.getTypeId() for q in player.getCompletedQuests()]
                assert not dialog.returnQuest()
                assert player.getNumericProperty('exp') == before + 50
                print('native plugin hand-in completed once')
            finally:
                instance.getContext().shutdown()
            """)
        self.assertIn("native plugin hand-in completed once", output)

    def testRunningCoordinatorWaitSavesRemainingTimeAndReloadsPaused(self):
        output = self.runChild("""
            import json
            import os
            from game import ScriptSequence
            from pathlib import Path
            import time
            instance = game.CGameLoader.loadGame()
            restored = None
            completed = False
            slot = 'native-wait-countdown-' + str(os.getpid()) + '-' + str(time.time_ns())
            save_path = None
            events = []
            try:
                game.CGameLoader.startGameWithPlayer(instance, 'empty', 'Warrior')
                world = instance.getMap()
                coordinator = instance.createObject('CBuilding')
                coordinator.setStringProperty('name', 'unitWaitCoordinator')
                world.addObject(coordinator)
                sequence = ScriptSequence(coordinator, 'pending')
                assert sequence.advance('', 'countdown')
                def countdown():
                    events.append('entered')
                    try:
                        result = yield from sequence.wait('countdown', 'reward', 60000)
                        events.append(result)
                    finally:
                        events.append('closed')
                instance.runUiFlowLater(countdown)
                loop.run()
                assert events == ['entered'], events
                state = coordinator.getObjectProperty('pendingWait')
                assert isinstance(state, game.CWaitState)
                try:
                    state.setRemainingMilliseconds(0)
                except RuntimeError:
                    pass
                else:
                    raise AssertionError('a running native wait accepted mutation')
                before = state.getRemainingMilliseconds()
                assert 0 < before <= 60000
                assert game.CMapLoader.saveWithResult(world, slot)
                save_path = Path(instance.getResourcesProvider().getPath('save/' + slot + '.json'))
                document = json.loads(save_path.read_text(encoding='utf-8'))
                snapshots = []
                def visit(value):
                    if isinstance(value, dict):
                        if value.get('class') == 'CWaitState':
                            snapshots.append(value['properties']['remainingMilliseconds'])
                        for child in value.values():
                            visit(child)
                    elif isinstance(value, list):
                        for child in value:
                            visit(child)
                visit(document)
                assert len(snapshots) == 1, snapshots
                saved = snapshots[0]
                assert 0 < saved <= before and state.getRemainingMilliseconds() <= saved
                restored = game.CGameLoader.loadGame()
                game.CGameLoader.loadSavedGame(restored, slot)
                owner = restored.getMap().getObjectByName('unitWaitCoordinator')
                loaded = owner.getObjectProperty('pendingWait')
                assert isinstance(loaded, game.CWaitState) and loaded is not state
                assert loaded.getGame() is restored and loaded.getRemainingMilliseconds() == saved
                time.sleep(0.03)
                assert loaded.getRemainingMilliseconds() == saved
                resumed = ScriptSequence(owner, 'pending')
                assert resumed.at('countdown')
                loaded.setRemainingMilliseconds(0)
                rewards = []
                def finish():
                    if (yield from resumed.wait('countdown', 'reward', 60000)):
                        if resumed.advance('reward', 'finished'):
                            rewards.append('paid')
                restored.runUiFlowLater(finish)
                for _ in range(32):
                    loop.run()
                    if rewards:
                        break
                assert resumed.at('finished') and rewards == ['paid'], rewards
                restored.runUiFlowLater(finish)
                loop.run()
                assert rewards == ['paid']
                instance.getContext().shutdown()
                assert events == ['entered', 'closed'], events
                completed = True
                print('native running wait snapshot restored paused without offline catchup', flush=True)
            finally:
                if restored is not None:
                    restored.getContext().shutdown()
                instance.getContext().shutdown()
                if completed and save_path is not None:
                    save_path.unlink(missing_ok=True)
                    Path(str(save_path) + '.bak').unlink(missing_ok=True)
            """)
        self.assertIn("native running wait snapshot restored paused without offline catchup", output)
