# Copyright (C) 2026 Andrzej Lis
# SPDX-License-Identifier: GPL-3.0-or-later
"""Real staged city construction/fallback regression; no model or original-parity credit."""

import ast
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import textwrap
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tests.test_python_callback_lifecycle import ROOT, PythonCallbackLifecycleTest


@contextmanager
def book08RuntimeFixture(root):
    """Enable the component only in a bounded private copy of the active staged runtime."""
    root = Path(root).resolve(strict=True)
    tree = ast.parse((root / "play.py").read_text(encoding="utf8"))
    functions = [
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name in {"_default_build_name", "_find_build_dir"}
    ]
    if len(functions) != 2:
        raise AssertionError("The pure play build-discovery helpers must be available")
    namespace = {"Path": Path, "os": os}
    exec(compile(ast.Module(body=functions, type_ignores=[]), "<actual-play-build-discovery>", "exec"), namespace)
    build = namespace["_find_build_dir"](root)
    if build is None or not Path(build).is_dir():
        raise unittest.SkipTest("The compiled _game build is unavailable")
    build = Path(build).resolve(strict=True)
    configurations = ("Release", "Debug", "RelWithDebInfo", "MinSizeRel")
    selected_config = os.environ.get("GAME_BUILD_CONFIG")
    candidates = (
        [build / selected_config, build] if selected_config else [build / name for name in configurations] + [build]
    )
    native = None
    for directory in candidates:
        extensions = list(directory.glob("_game*.so")) + list(directory.glob("_game*.pyd"))
        if len(extensions) > 1:
            raise AssertionError("The active native module is ambiguous")
        if extensions:
            native = directory
            break
    if native is None:
        raise unittest.SkipTest("The compiled _game module is unavailable in the active build")
    resource_candidates = [build]
    if build.name in configurations:
        resource_candidates.append(build.parent)
    resources = next(
        (
            directory
            for directory in resource_candidates
            if all((directory / name).is_dir() for name in ("config", "maps", "plugins"))
        ),
        None,
    )
    if resources is None:
        raise AssertionError("The active build must contain staged config, maps and plugins")
    files = {}
    # The child loads and saves game state without creating a renderer. Keep the
    # private copy budget for data, scripts and the instrumented native libraries.
    for name in ("config", "maps", "plugins", "campaigns"):
        folder = resources / name
        if folder.is_dir():
            for path in sorted(folder.rglob("*")):
                if path.is_file():
                    if path.is_symlink() or not path.resolve().is_relative_to(resources):
                        raise AssertionError("Staged resource links cannot escape the fixture input")
                    relative = path.relative_to(resources)
                    if name == "maps" and len(relative.parts) >= 4 and relative.parts[2] == "images":
                        continue
                    files[relative] = path
    for path in resources.glob("*.py"):
        files[Path(path.name)] = path
    for directory in dict.fromkeys((resources, native)):
        for path in sorted(directory.iterdir()):
            if path.is_file() and (path.suffix in {".dll", ".pyd", ".dylib"} or ".so" in path.suffixes):
                files[Path(path.name)] = path
    if len(files) > 2000:
        raise AssertionError(f"The staged BOOK08 fixture exceeds its 2000-file copy bound ({len(files)} files)")
    total_bytes = sum(path.stat().st_size for path in files.values())
    if total_bytes > 512 * 1024 * 1024:
        raise AssertionError(
            f"The staged BOOK08 fixture exceeds its 512-MiB copy bound ({len(files)} files, {total_bytes} bytes)"
        )
    config_name = Path("maps/baldursGate/config.json")
    original = json.loads(files[config_name].read_text(encoding="utf8"))
    config = json.loads(json.dumps(original))
    properties = config["cityClock"]["properties"]
    if (
        properties["plugin_cityPoisonSourceEnabled"] is not False
        or properties.get("plugin_cityBook08NativeConversionEnabled", False) is not False
    ):
        raise AssertionError("BOOK08 component tests require the disabled shipping defaults")
    properties["plugin_cityPoisonSourceEnabled"] = True
    properties["plugin_cityBook08NativeConversionEnabled"] = True
    private = Path(tempfile.mkdtemp(prefix="book08-native-fixture-", dir=resources))

    def requireOwnedPrivate():
        if (
            private.parent != resources
            or not private.name.startswith("book08-native-fixture-")
            or private.is_symlink()
            or not private.is_dir()
            or private.resolve(strict=True) != private
        ):
            raise AssertionError("BOOK08 fixture retention and cleanup require the original owned directory")

    requireOwnedPrivate()
    try:
        for relative, source in files.items():
            target = private / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        for name in ("config", "maps", "plugins", "save"):
            (private / name).mkdir(exist_ok=True)
        (private / config_name).write_text(
            json.dumps(config, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf8"
        )
        with patch.dict(os.environ, GAME_BUILD_DIR=str(private), GAME_BUILD_CONFIG=""):
            yield private
    except BaseException:
        requireOwnedPrivate()
        print(f"Retained failed BOOK08 native fixture: {private}", file=sys.stderr, flush=True)
        raise
    else:
        requireOwnedPrivate()
        shutil.rmtree(private)


class CityNativeLoadingRuntimeTest(unittest.TestCase):
    runChild = PythonCallbackLifecycleTest.runChild

    def runBook08Child(self, code, *, return_stderr=False, expected_marker=None):
        with book08RuntimeFixture(ROOT):
            result = self.runChild(code, return_stderr=return_stderr)
            if expected_marker is not None:
                self.assertTrue(return_stderr, "BOOK08 parent acceptance requires diagnostic stderr")
                output, errors = result
                self.assertIn(expected_marker, output)
                self.assertNotIn("Traceback", errors)
                self.assertNotIn("PoisonBindingChanged", errors)
                self.assertNotIn("Python callback failed", errors)
                self.assertNotIn("IndexError", errors)
                for line in output.splitlines():
                    if line.startswith("book08-native-"):
                        self.assertLess(len(line), 8192)
                        print(line, flush=True)
            return result

    def testCityQuestHintNativeDispatchReadsNonvirtualBackingTextOnce(self):
        output, errors = self.runChild(
            """

        import json
        import os
        from pathlib import Path
        import sys
        import types
        instance = game.CGameLoader.loadGame()
        try:
            game.CGameLoader.startGameWithPlayer(instance, 'baldursGate', 'Warrior')
            loop.run()
            world = instance.getMap()
            player = world.getPlayer()
            candidate = instance.createObject('cityQuinnDaggerQuest')
            assert isinstance(candidate, game.CQuest)
            assert candidate.getGame() is instance
            assert candidate.getStringProperty('questKey') == 'quinnDagger'
            logical_script = 'maps/baldursGate/script.py'
            module_dir = Path(game.__file__).resolve().parent
            roots = ([Path(os.environ['GAME_BUILD_DIR'])] if os.environ.get('GAME_BUILD_DIR') else [])
            roots += [module_dir, module_dir.parent]
            source_path = next((root / logical_script for root in roots if (root / logical_script).is_file()), None)
            if source_path is None:
                raise AssertionError('staged city script is required for profiler source identity')
            source_text = source_path.read_text(encoding='utf8')
            def codes(value):
                result = [value]
                for child in value.co_consts:
                    if isinstance(child, types.CodeType):
                        result.extend(codes(child))
                return result
            # pybind exec can prepend an encoding cookie. Bind its framing to the live plugin entry point.
            hint_name = 'load.<locals>.BaldursGateQuest.getHint'
            framed = {}
            for prefix in ('', '# -*- coding: utf-8 -*-\\n'):
                module = compile(prefix + source_text + '\\n', '<string>', 'exec', dont_inherit=True)
                loader, = (c for c in module.co_consts if isinstance(c, types.CodeType) and c.co_qualname == 'load')
                hint, = (c for c in codes(loader) if c.co_qualname == hint_name)
                framed[loader.co_firstlineno] = (loader, hint)
            native_identity = game.CGameObject.ptr(candidate)
            candidate_name = game.CGameObject.getName(candidate)
            candidate_type = game.CGameObject.getTypeId(candidate)
            if not candidate_name or game.CGameObject.ptr(candidate) is not native_identity:
                raise AssertionError('candidate canonical native identity is unstable')
            def snapshot():
                return (world.getTurn(), tuple(player.getNumericProperty(key) for key in ('hp', 'mana', 'gold', 'exp')),
                        sorted(item.getName() for item in player.getItems()),
                        sorted((slot, item.getName() if item else None) for slot, item in player.getEquipped().items()),
                        sorted(quest.getName() for quest in player.getQuests()),
                        sorted(quest.getName() for quest in player.getCompletedQuests()))
            before = snapshot()
            for custom, expected_hint in (
                ('', 'Follow the named people, source items and city journal.'),
                ('Ask the named contact about the keepsake.', 'Ask the named contact about the keepsake.'),
            ):
                if custom:
                    candidate.setStringProperty('hintText', custom)
                calls, observed_codes, mismatches = [], [], []
                previous = sys.getprofile()
                def count(frame, event, argument):
                    code = frame.f_code
                    if event != 'call' or code.co_qualname != hint_name:
                        return
                    actual_loader = getattr(frame.f_globals.get('load'), '__code__', None)
                    expected = framed.get(getattr(actual_loader, 'co_firstlineno', None))
                    if (expected is None or actual_loader != expected[0] or code.co_filename != expected[1].co_filename
                            or code != expected[1] or frame.f_globals.get('__file__') != logical_script):
                        if len(mismatches) < 8:
                            mismatches.append('source code identity')
                        return
                    owner = frame.f_locals.get('self')
                    if owner is None or game.CGameObject.ptr(owner) is not native_identity:
                        return
                    if (game.CGameObject.getName(owner) != candidate_name
                            or game.CGameObject.getTypeId(owner) != candidate_type
                            or game.CGameObject.getGame(owner) is not instance):
                        if len(mismatches) < 8:
                            mismatches.append('native quest ownership')
                        return
                    if observed_codes and code is not observed_codes[0]:
                        if len(mismatches) < 8:
                            mismatches.append('multiple actual code objects')
                        return
                    if not observed_codes:
                        observed_codes.append(code)
                    calls.append(1)
                game.set_logger_sink('stderr')
                try:
                    sys.setprofile(count)
                    try:
                        actual = game.CQuest.getHint(candidate)
                    finally:
                        sys.setprofile(previous)
                finally:
                    game.set_logger_sink('disabled')
                assert sys.getprofile() is previous, 'quest hint probe must restore the prior profiler'
                print('native city quest hint override calls=' + str(len(calls)), flush=True)
                print('native city quest hint identity=' + json.dumps(dict(
                    filename=observed_codes[0].co_filename if observed_codes else None, qualname=hint_name,
                    firstLine=observed_codes[0].co_firstlineno if observed_codes else None, pluginFile=logical_script,
                    nativeName=candidate_name, nativeType=candidate_type,
                    codeObjects=len(observed_codes), mismatches=mismatches)), flush=True)
                if not calls or mismatches:
                    raise AssertionError(('actual authored profiler target was not uniquely bound', len(calls), mismatches))
                if len(calls) != 1:
                    raise AssertionError(('native CQuest.getHint must call the authored override once', len(calls)))
                assert actual == expected_hint, (actual, expected_hint)
                assert snapshot() == before, 'reading a hint must preserve native progress, resources and ownership'
            print('native city quest hint fallback and authored text passed', flush=True)
        finally:
            instance.getContext().shutdown()
                """,
            return_stderr=True,
        )
        self.assertEqual(2, output.count("native city quest hint override calls=1"))
        self.assertIn("native city quest hint fallback and authored text passed", output)
        self.assertNotIn("RecursionError", errors)

    def testOptionalCityReferencesRespectActualNativeMissingPropertyContract(self):
        output = self.runChild("""
            import json
            instance = game.CGameLoader.loadGame()
            try:
                game.CGameLoader.startGameWithPlayer(instance, 'baldursGate', 'Warrior')
                loop.run()
                world = instance.getMap()
                assert world.getStringProperty('mapName') == 'baldursGate'
                clock = world.getObjectByName('cityClock')
                assert clock is not None
                probe = instance.createObject('CGameObject')
                assert not hasattr(probe, 'optionalNativeReference')
                try:
                    game.CGameObject.getObjectProperty(probe, 'optionalNativeReference')
                except IndexError as error:
                    assert 'property not found' in str(error)
                    print('actual native absent object getter throws IndexError', flush=True)
                else:
                    raise AssertionError('native absent object getter contract changed')
                probe.setObjectProperty('optionalNativeReference', None)
                assert hasattr(probe, 'optionalNativeReference')
                assert game.CGameObject.getObjectProperty(probe, 'optionalNativeReference') is None
                probe.setNumericProperty('wrongNativeReference', 17)
                assert hasattr(probe, 'wrongNativeReference')
                try:
                    game.CGameObject.getObjectProperty(probe, 'wrongNativeReference')
                except RuntimeError:
                    pass
                else:
                    raise AssertionError('present wrong native type was hidden')
                # A fresh optional row is absent in both phases even if initialization cached Narlen.
                original_definitions = clock.getStringProperty('relocationDefinitions')
                rows = json.loads(original_definitions.removeprefix('city-json:'))
                probe_id = 'optionalNativeProbe'
                probe_cache = 'plugin_cityRelocationActor_' + probe_id
                assert all(row['id'] != probe_id for row in rows)
                assert not hasattr(clock, probe_cache)
                rows.append(dict(id=probe_id, canonicalActorId='optionalNativeMissingActor', sourceCreature='NARLEN', scenes=[]))
                clock.setStringProperty('relocationDefinitions', 'city-json:' + json.dumps(rows))
                try:
                    # Genuine registered city clock and actual production method; no replacement owner or map.
                    clock.relocateActors()
                    assert not hasattr(clock, probe_cache)
                    row = next(row for row in rows if row['id'] == 'narlen')
                    narlen = clock.getObjectProperty('plugin_cityRelocationActor_narlen')
                    assert isinstance(narlen, game.CCreature)
                    assert narlen.getName() == row['canonicalActorId']
                    assert narlen.getGame() is instance
                    assert narlen.getBoolProperty('plugin_cityRelocationManaged')
                    clock.relocateActors()
                    assert clock.getObjectProperty('plugin_cityRelocationActor_narlen') is narlen
                finally:
                    clock.setStringProperty('relocationDefinitions', original_definitions)
                print('actual city clock relocation/native property cases passed', flush=True)
            finally:
                instance.getContext().shutdown()
            """)
        self.assertIn("actual native absent object getter throws IndexError", output)
        self.assertIn("actual city clock relocation/native property cases passed", output)

    def testCityLoadsNativePlacedAndDeferredActorsWithBlockedLayerFallback(self):
        output = self.runChild("""
            import time
            from collections import Counter
            import json
            def decodeCityData(encoded):
                return json.loads(encoded.removeprefix('city-json:'))
            started = time.perf_counter()
            instance = game.CGameLoader.loadGame()
            try:
                game.CGameLoader.startGameWithPlayer(instance, 'baldursGate', 'Warrior')
                loop.run()
                world = instance.getMap()
                assert world.getStringProperty('mapName') == 'baldursGate'
                assert world.getPlayer() is not None
                assert sum(isinstance(actor, game.CPlayer) for actor in world.getObjects()) == 1
                marek = world.getObjectByName('cityAr0300Actor29')
                assert isinstance(marek, game.CCreature)
                assert marek.getType() == 'CCreature', marek.getType()
                assert marek.getTypeId() == 'cityAr0300Actor29'
                assert marek.getStringProperty('sourceCreature') == 'MAREK'
                assert marek.getStringProperty('sourceArea') == 'AR0300'
                assert marek.getStringProperty('sourceInventory')
                inventory = decodeCityData(marek.getStringProperty('sourceInventory'))
                assert inventory and isinstance(inventory, list)
                assert len(decodeCityData(marek.getStringProperty('sourceItemSlots'))) == 40
                assert marek.getBoolProperty('plugin_cityInventoryInitialized')
                owned = {id(item): item for item in (*marek.getItems(), *marek.getEquipped().values()) if item}
                assert Counter(item.getStringProperty('plugin_citySourceItem') for item in owned.values()) == Counter(
                    row['item'] for row in inventory if row['item'] != 'MISC07'
                )
                clock = world.getObjectByName('cityClock')
                assert decodeCityData(clock.getStringProperty('questDefinitions'))['quests']
                assert 'AR0800' in decodeCityData(clock.getStringProperty('areaAtlas'))
                assert decodeCityData(clock.getStringProperty('actorDefinitions'))
                assert isinstance(decodeCityData(clock.getStringProperty('regionDefinitions')), dict)
                assert world.getStringProperty('plugin_cityStartingProfile').startswith('city-json:')
                clone = marek.clone()
                assert clone.getStringProperty('sourceInventory') == marek.getStringProperty('sourceInventory')
                assert clone.getStringProperty('sourceItemSlots') == marek.getStringProperty('sourceItemSlots')
                assert clone.getBoolProperty('plugin_cityInventoryInitialized')
                for suffix in ('Noblpa', 'Noblpa1', 'Noblpa2', 'Noblpa3', 'Noblpa4', 'Noblpa5'):
                    name = 'cityAr0108ScriptActor' + suffix
                    actor = instance.createObject(name)
                    assert isinstance(actor, game.CCreature)
                    assert actor.getType() == 'CCreature', actor.getType()
                    assert actor.getTypeId() == name
                    assert actor.getStringProperty('sourceCreature') == suffix.upper()
                    assert actor.getStringProperty('sourceArea') == 'AR0108'
                    assert isinstance(actor.getFightController(), game.CFightController)
                    assert actor.getFightController().getType() == 'CMonsterFightController'
                for level in range(5):
                    for x, y in ((223, 191), (-1, 0), (224, 192)):
                        tile = world.getTile(x, y, level)
                        point = tuple(tile.getNumericProperty(key) for key in ('posx', 'posy', 'posz'))
                        assert point == (x, y, level), point
                        assert tile.getTypeId() == 'cityWallTile', tile.getTypeId()
                        assert not world.canStep(game.Coords(x, y, level)), (x, y, level)
                print(
                    'native city construction and five-level blocked fallback verified',
                    time.perf_counter() - started,
                    flush=True,
                )
            finally:
                instance.getContext().shutdown()
            """)
        self.assertIn("native city construction and five-level blocked fallback verified", output)

    def testCityStructuredMetadataAndOwnedItemsSurviveSaveReload(self):
        output = self.runChild(
            """
            import os
            from pathlib import Path
            import time
            import json
            def decodeCityData(encoded):
                return json.loads(encoded.removeprefix('city-json:'))
            os.environ['GAME_SAVE_STAGE_DIAGNOSTICS'] = '1'
            os.environ['GAME_LOAD_STAGE_DIAGNOSTICS'] = '1'
            slot = 'city-metadata-' + str(os.getpid()) + '-' + str(time.time_ns())
            started = time.monotonic()
            def phase(name):
                print(
                    'city-metadata-phase', name,
                    'elapsedSeconds=' + format(time.monotonic() - started, '.3f'),
                    flush=True,
                )
            phase('loadGame')
            instance = game.CGameLoader.loadGame()
            phase('gameLoaded')
            restored = None
            completed = False
            try:
                phase('startMap')
                game.CGameLoader.startGameWithPlayer(instance, 'baldursGate', 'Warrior')
                loop.run()
                phase('mapReady')
                world = instance.getMap()
                marek = world.getObjectByName('cityAr0300Actor29')
                clock = world.getObjectByName('cityClock')
                def verifyViewAreas(world, clock):
                    atlas = decodeCityData(clock.getStringProperty('areaAtlas'))
                    assert len(atlas) == 212
                    for code, entry in atlas.items():
                        x, y, z, width, height = entry['bounds']
                        label = entry['label']
                        if label == code:
                            label = entry['classification'].capitalize() + ' ' + code
                        expected = (label, entry['bounds'])
                        for point in ((x, y, z), (x + width - 1, y + height - 1, z)):
                            assert world.getViewAreaAt(game.Coords(*point)) == expected, (code, point)
                verifyViewAreas(world, clock)
                def snapshot(actor):
                    owned = {id(item): item for item in (*actor.getItems(), *actor.getEquipped().values()) if item}
                    return sorted(
                        (item.getStringProperty('plugin_citySourceItem'), item.getNumericProperty('plugin_cityQuantity'))
                        for item in owned.values()
                    )
                before = snapshot(marek)
                assert before and marek.getBoolProperty('plugin_cityInventoryInitialized')
                inventory = marek.getStringProperty('sourceInventory')
                definitions = clock.getStringProperty('questDefinitions')
                profile = world.getStringProperty('plugin_cityStartingProfile')
                assert all(value.startswith('city-json:') for value in (inventory, definitions, profile))
                phase('save')
                assert game.CMapLoader.saveWithResult(world, slot)
                phase('saved')
                phase('restoreGame')
                restored = game.CGameLoader.loadGame()
                phase('loadSavedGame')
                game.CGameLoader.loadSavedGame(restored, slot)
                loop.run()
                phase('savedMapLoaded')
                saved_world = restored.getMap()
                assert saved_world.getStringProperty('mapName') == 'baldursGate'
                saved_actor = saved_world.getObjectByName('cityAr0300Actor29')
                saved_clock = saved_world.getObjectByName('cityClock')
                verifyViewAreas(saved_world, saved_clock)
                assert saved_actor.getStringProperty('sourceInventory') == inventory
                assert saved_clock.getStringProperty('questDefinitions') == definitions
                assert saved_world.getStringProperty('plugin_cityStartingProfile') == profile
                assert decodeCityData(saved_actor.getStringProperty('sourceInventory'))
                assert decodeCityData(saved_clock.getStringProperty('questDefinitions'))['quests']
                assert saved_actor.getBoolProperty('plugin_cityInventoryInitialized')
                assert snapshot(saved_actor) == before
                phase('verified')
                completed = True
                print('native city metadata and item ownership survived save reload', flush=True)
            finally:
                if restored is not None:
                    phase('restoredShutdown')
                    restored.getContext().shutdown()
                phase('primaryShutdown')
                instance.getContext().shutdown()
                if completed:
                    for suffix in ('.json', '.json.bak'):
                        (Path('save') / (slot + suffix)).unlink(missing_ok=True)
                phase('finished')
            """,
            timeout_seconds=30,
            timeout_observation_seconds=30,
        )
        self.assertIn("native city metadata and item ownership survived save reload", output)

    def testSavedCityItemsKeepTheirOwnersAndIdentificationWhenOldLabelsAreRestored(self):
        output = self.runChild(
            """
            from pathlib import Path
            import uuid

            slot = 'city-old-item-labels-' + uuid.uuid4().hex
            instance = game.CGameLoader.loadGame()
            restored = None
            try:
                game.CGameLoader.startGameWithPlayer(instance, 'baldursGate', 'Warrior')
                loop.run()
                world = instance.getMap()
                player = world.getPlayer()
                clock = world.getObjectByName('cityClock')
                assert clock.getBoolProperty('plugin_cityItemNamesCurrent')
                clock.setBoolProperty('plugin_cityItemNamesCurrent', False)
                owner_name = 'cityAr0132Actor1'
                owner = world.getObjectByName(owner_name)
                items = {}
                for code, label, unknown in (
                    ('MAGE04', 'Ring', True), ('MAGE06', 'Ring', False), ('REGHP2', 'Ring', False),
                    ('SW1H11', 'Flame Blade', True), ('GHOUL1', 'Ghoul Touch', False),
                ):
                    item = instance.createObject('cityItem' + code.capitalize())
                    assert item.getStringProperty('label') == label
                    item.setStringProperty('label', code)
                    item.setBoolProperty('plugin_cityUnidentified', unknown)
                    item.setStringProperty('plugin_cityCharges', 'city-json:[2,0,0]')
                    items[code] = (item.getName(), label, unknown)
                    if code == 'REGHP2':
                        world.addObject(item)
                    elif code == 'SW1H11':
                        player.addItem(item)
                        player.equipItem('0', item)
                        assert player.getItemAtSlot('0') is item
                    elif code == 'GHOUL1':
                        owner.addItem(item)
                    else:
                        player.addItem(item)

                assert game.CMapLoader.saveWithResult(world, slot)
                restored = game.CGameLoader.loadGame()
                game.CGameLoader.loadSavedGame(restored, slot)
                loop.run()
                loaded = restored.getMap()
                hero = loaded.getPlayer()
                assert loaded.getObjectByName('cityClock').getBoolProperty('plugin_cityItemNamesCurrent')
                for code, (name, label, unknown) in items.items():
                    if code == 'REGHP2':
                        item = loaded.getObjectByName(name)
                    elif code == 'SW1H11':
                        item = hero.getItemAtSlot('0')
                    else:
                        holder = loaded.getObjectByName(owner_name) if code == 'GHOUL1' else hero
                        item, = [candidate for candidate in holder.getItems() if candidate.getName() == name]
                    assert item.getName() == name and item.getStringProperty('plugin_citySourceItem') == code
                    assert item.getStringProperty('label') == label, (code, item.getStringProperty('label'))
                    assert item.getBoolProperty('plugin_cityUnidentified') == unknown
                    assert item.getStringProperty('plugin_cityCharges') == 'city-json:[2,0,0]'
                print('five city labels restored across native save and reload', flush=True)
            finally:
                if restored is not None:
                    restored.getContext().shutdown()
                instance.getContext().shutdown()
                for suffix in ('.json', '.json.bak'):
                    (Path('save') / (slot + suffix)).unlink(missing_ok=True)
            """,
            timeout_seconds=60,
        )
        self.assertIn("five city labels restored across native save and reload", output)

    def testNativeSaveDiagnosticsAreSilentByDefaultAndPreserveTheSavedDocument(self):
        import json

        output, errors = self.runChild(
            """
            import json
            import os
            from pathlib import Path
            import time
            os.environ.pop('GAME_SAVE_STAGE_DIAGNOSTICS', None)
            prefix = 'save-stage-' + str(os.getpid()) + '-' + str(time.time_ns())
            slots = (prefix + '-disabled', prefix + '-enabled')
            instance = game.CGameLoader.loadGame()
            completed = False
            try:
                game.CGameLoader.startGameWithPlayer(instance, 'multilevel', 'Warrior')
                loop.run()
                world = instance.getMap()
                assert game.CMapLoader.saveWithResult(world, slots[0])
                os.environ['GAME_SAVE_STAGE_DIAGNOSTICS'] = '1'
                assert game.CMapLoader.saveWithResult(world, slots[1])
                documents = [json.loads((Path('save') / (slot + '.json')).read_text(encoding='utf-8')) for slot in slots]
                assert documents[0] == documents[1], 'Diagnostics must preserve the actual saved document'
                completed = True
                print('native save diagnostics preserve default silence and saved document', flush=True)
            finally:
                instance.getContext().shutdown()
                if completed:
                    for slot in slots:
                        for suffix in ('.json', '.json.bak'):
                            (Path('save') / (slot + suffix)).unlink(missing_ok=True)
            """,
            return_stderr=True,
        )
        self.assertIn("native save diagnostics preserve default silence and saved document", output)
        records = [json.loads(line) for line in errors.splitlines() if line.startswith('{"diagnostic":"save-stage"')]
        stages = [row["stage"] for row in records]
        self.assertEqual(
            [
                "journal.begin",
                "journal.end",
                "graph.begin",
                "graph.end",
                "envelope.begin",
                "envelope.end",
                "json.begin",
                "json.end",
                "write.begin",
                "write.end",
            ],
            stages,
            errors,
        )
        elapsed = [row["elapsedMicroseconds"] for row in records]
        self.assertTrue(all(type(value) is int and value >= 0 for value in elapsed), records)
        self.assertEqual(sorted(elapsed), elapsed)
        self.assertTrue(all(row["success"] is True for row in records), records)
        graph = records[stages.index("graph.end")]
        self.assertGreater(graph["objects"], 0)
        self.assertGreater(graph["tiles"], 0)
        self.assertTrue(
            all((row["objects"], row["tiles"]) == (graph["objects"], graph["tiles"]) for row in records[3:])
        )
        encoded = records[stages.index("json.end")]["bytes"]
        self.assertGreater(encoded, 0)
        self.assertEqual([encoded, encoded], [row["bytes"] for row in records[-2:]])
        self.assertLessEqual(len(records), 10, "The default-disabled first save must emit no diagnostic records")
        self.assertTrue(
            all(
                set(row) == {"diagnostic", "stage", "elapsedMicroseconds", "objects", "tiles", "bytes", "success"}
                for row in records
            )
        )

        progress = [
            (line, json.loads(line))
            for line in errors.splitlines()
            if line.startswith('{"diagnostic":"serialization-progress"')
        ]
        self.assertTrue(progress, "The enabled second save must expose real traversal progress")
        self.assertLessEqual(len(progress), 32)
        self.assertLessEqual(sum(len(line.encode()) + 1 for line, _row in progress), 32 * 512)
        rows = [row for _line, row in progress]
        self.assertEqual({"write"}, {row["direction"] for row in rows})
        self.assertEqual(1, len({row["session"] for row in rows}))
        self.assertEqual(("begin", "end"), (rows[0]["stage"], rows[-1]["stage"]))
        self.assertTrue(rows[-1]["finished"])
        self.assertTrue(all(row["unwinding"] is False for row in rows))
        self.assertGreater(rows[-1]["objects"], 0)
        self.assertGreater(rows[-1]["properties"], 0)
        self.assertGreater(rows[-1]["arrayEntries"], 0)
        counters = ("objects", "properties", "arrayEntries", "mapEntries", "graphNodes", "initializations")
        self.assertEqual(rows[-1]["visits"], sum(rows[-1][key] for key in counters))
        for key in ("elapsedMicroseconds", "visits", *counters):
            values = [row[key] for row in rows]
            self.assertTrue(all(type(value) is int and value >= 0 for value in values), key)
            self.assertEqual(sorted(values), values, key)

    def testBook08NativeUseChangesOwnedBaseAndFreshCompositionOnce(self):
        self.runBook08Child(
            """
            import json
            import os
            from pathlib import Path

            if not __debug__:
                raise AssertionError('Native BOOK08 assertions require an unoptimized child')
            def decode(value):
                return json.loads(value.removeprefix('city-json:'))
            def numeric(value, key):
                return game.CGameObject.getNumericProperty(value, key)
            def objectProperty(value, key):
                return game.CGameObject.getObjectProperty(value, key)
            def inventory(owner):
                return {item.getName(): item for item in owner.getItems()}
            def equipment(owner):
                return {slot: item for slot, item in owner.getEquipped().items() if item is not None}
            def sameObjects(actual, expected):
                return actual.keys() == expected.keys() and all(actual[key] is expected[key] for key in actual)
            stat_keys = ('strength', 'agility', 'stamina', 'intelligence', 'armor', 'block', 'dmgMin', 'dmgMax',
                'attack', 'hit', 'crit', 'fireResist', 'frostResist', 'normalResist', 'thunderResist',
                'shadowResist', 'damage')
            def stats(value):
                return {key: numeric(value, key) for key in stat_keys}
            def resources(owner):
                active_map = game.CMapObject.getMap(owner)
                return tuple(numeric(owner, key) for key in ('hp', 'mana', 'gold', 'exp')) + tuple(
                    numeric(active_map, key) for key in ('plugin_cityStanding', 'plugin_cityReputation'))
            def use(owner, item):
                game.set_logger_sink('stderr')
                try:
                    owner.useItem(item)
                    for unused in range(3):
                        loop.run()
                finally:
                    game.set_logger_sink('disabled')

            fixture_root = Path(os.environ['GAME_BUILD_DIR']).resolve(strict=True)
            config_path = Path(game.CResourcesProvider.getInstance().getPath('maps/baldursGate/config.json'))
            assert config_path.resolve(strict=True) == (fixture_root / 'maps/baldursGate/config.json').resolve(strict=True), (
                'BOOK08 must use the explicit, fresh private initial-config fixture', str(config_path))
            initial = json.loads(config_path.read_text(encoding='utf8'))['cityClock']['properties']
            assert initial['plugin_cityPoisonSourceEnabled'] is True, 'Source poison must be enabled before map creation'
            assert initial['plugin_cityBook08NativeConversionEnabled'] is True, 'BOOK08 must be enabled before map creation'
            instance = game.CGameLoader.loadGame()
            try:
                game.CGameLoader.startGameWithPlayer(instance, 'baldursGate', 'Warrior', 'wandererRace')
                loop.run()
                world = instance.getMap()
                player = world.getPlayer()
                clock = world.getObjectByName('cityClock')
                assert player.isAlive() and player.getGame() is instance
                assert clock.getBoolProperty('plugin_cityPoisonSourceEnabled')
                assert clock.getBoolProperty('plugin_cityBook08NativeConversionEnabled')
                clock.poisonInitializeSource()
                state = decode(clock.getStringProperty('plugin_cityPoisonSourceState'))
                assert state['sourceVersion'] == 1 and state['receipts']['sourceInitialization']['status'] == 'complete'
                definitions = decode(clock.getStringProperty('poisonSourceDefinitions'))
                rows = [row for row in definitions['initialActors'] if row['resource'] == 'CHANTH']
                assert len(rows) == 1
                donor = world.getObjectByName(rows[0]['id'])
                assert donor is not None and donor.getGame() is instance and donor.isAlive()
                donor_before = inventory(donor)
                books = [item for item in donor_before.values() if item.getStringProperty('plugin_citySourceItem') == 'BOOK08']
                assert len(books) == 1, 'The actual initialized CHANTH must own exactly one original BOOK08'
                book = books[0]
                book_name = book.getName()
                assert book.getTypeId() == 'cityItemBook08' and book.getGame() is instance
                assert numeric(book, 'plugin_cityQuantity') == 1 and numeric(book, 'plugin_citySourceFlags') == 0
                assert decode(book.getStringProperty('plugin_cityCharges')) == [0, 0, 0]
                assert book.getBoolProperty('plugin_cityUnidentified')
                assert book.getBoolProperty('plugin_cityAbilitiesPending')
                assert not book.getBoolProperty('plugin_cityBook08Consumed')
                donor.removeQuestItem(lambda candidate: candidate is book)
                player.addItem(book)
                assert inventory(player)[book_name] is book
                assert sameObjects(inventory(donor), {key: value for key, value in donor_before.items() if value is not book})
                race = objectProperty(player, 'race')
                assert player.getRaceId() == 'wandererRace'
                assert game.CGameObject.getTypeId(race) == 'wandererRace'
                assert numeric(objectProperty(race, 'baseStats'), 'intelligence') == 1
                assert player.getItemAtSlot('2') is None
                without_helmet = numeric(player.getStats(), 'intelligence')
                helmet = instance.createObject('CHelmet')
                assert isinstance(helmet, game.CHelmet) and helmet.getGame() is instance
                game.CGameObject.setStringProperty(helmet, 'name', 'book08-native-helmet-' + str(os.getpid()))
                numeric_bonus = objectProperty(helmet, 'bonus')
                game.CGameObject.setNumericProperty(numeric_bonus, 'intelligence', 4)
                player.addItem(helmet)
                player.equipItem('2', helmet)
                assert player.getItemAtSlot('2') is helmet
                assert numeric(player.getStats(), 'intelligence') == without_helmet + 4
                player.setHp(player.getHpMax())
                player.setMana(player.getManaMax())
                assert player.getHp() == player.getHpMax() and player.getMana() == player.getManaMax()
                base = objectProperty(player, 'baseStats')
                base_before = stats(base)
                base_main_stat = base.getStringProperty('mainStat')
                cached = player.getStats()
                composed_before = stats(cached)
                composed_main_stat = cached.getStringProperty('mainStat')
                resources_before = resources(player)
                inventory_before = inventory(player)
                equipped_before = equipment(player)
                state_before = decode(clock.getStringProperty('plugin_cityPoisonSourceState'))
                assert not any(key.startswith('book08Use:') for key in state_before['receipts'])
                print('book08-native-admitted ' + json.dumps({
                    'item': book_name, 'itemType': book.getType(), 'sourceActor': rows[0]['id'],
                    'sourceVersion': state_before['sourceVersion'], 'raceIntelligence': 1, 'equipmentIntelligence': 4,
                    'storedCharges': [0, 0, 0], 'baseIntelligence': base_before['intelligence'],
                    'composedIntelligence': composed_before['intelligence'],
                    'hp': player.getHp(), 'hpMax': player.getHpMax(), 'mana': player.getMana(),
                    'manaMax': player.getManaMax()}, sort_keys=True), flush=True)
                book.setBoolProperty('plugin_cityUnidentified', False)
                clock.setBoolProperty('plugin_cityBook08NativeConversionEnabled', False)
                use(player, book)
                assert stats(base) == base_before and stats(player.getStats()) == composed_before
                assert sameObjects(inventory(player), inventory_before) and sameObjects(equipment(player), equipped_before)
                assert resources(player) == resources_before
                assert not book.getBoolProperty('plugin_cityBook08Consumed')
                assert decode(book.getStringProperty('plugin_cityCharges')) == [0, 0, 0]
                assert decode(clock.getStringProperty('plugin_cityPoisonSourceState')) == state_before
                book.setBoolProperty('plugin_cityUnidentified', True)
                clock.setBoolProperty('plugin_cityBook08NativeConversionEnabled', True)
                use(player, book)
                assert stats(base) == base_before, 'An unidentified BOOK08 must not alter base stats'
                assert sameObjects(inventory(player), inventory_before) and resources(player) == resources_before
                assert decode(clock.getStringProperty('plugin_cityPoisonSourceState')) == state_before
                assert decode(book.getStringProperty('plugin_cityCharges')) == [0, 0, 0]
                book.setBoolProperty('plugin_cityUnidentified', False)
                use(player, book)
                print('book08-native-effect ' + json.dumps({
                    'baseBefore': base_before['intelligence'], 'baseAfter': numeric(base, 'intelligence'),
                    'composedBefore': composed_before['intelligence'],
                    'composedAfter': numeric(player.getStats(), 'intelligence'),
                    'ownedAfter': any(item is book for item in player.getItems()),
                    'consumedAfter': book.getBoolProperty('plugin_cityBook08Consumed')}, sort_keys=True), flush=True)
                assert numeric(base, 'intelligence') == base_before['intelligence'] + 1, (
                    'BOOK08 native use must increment owned base Intelligence exactly once')
                expected_base = dict(base_before, intelligence=base_before['intelligence'] + 1)
                expected_composed = dict(composed_before, intelligence=composed_before['intelligence'] + 1)
                assert objectProperty(player, 'baseStats') is base and stats(base) == expected_base
                assert base.getStringProperty('mainStat') == base_main_stat
                assert stats(cached) == composed_before and stats(player.getStats()) == expected_composed
                assert player.getStats().getStringProperty('mainStat') == composed_main_stat
                assert resources(player) == resources_before
                assert sameObjects(inventory(player), {key: value for key, value in inventory_before.items() if value is not book})
                assert sameObjects(equipment(player), equipped_before)
                assert book.getBoolProperty('plugin_cityBook08Consumed')
                assert decode(book.getStringProperty('plugin_cityCharges')) == [0, 0, 0]
                assert book.getBoolProperty('plugin_cityAbilitiesPending')
                state_after = decode(clock.getStringProperty('plugin_cityPoisonSourceState'))
                receipt_key = 'book08Use:' + book_name
                receipt = state_after['receipts'][receipt_key]
                assert receipt == {
                    'status': 'complete', 'item': book_name, 'owner': player.getName(), 'chargeBefore': 1,
                    'storedChargesBefore': [0, 0, 0], 'chargePolicy': 'ordinaryBook08SingleUse',
                    'sourceEffect': 'BOOK08.ITM:effect0', 'conversion': 'ownedBaseIntelligencePlusOne',
                    'baseBefore': base_before['intelligence'], 'composedBefore': composed_before['intelligence'],
                    'steps': ['singleEffectiveChargeReserved', 'permanentOwnedBaseIntelligence', 'actualUsedInstanceRemoved']}
                expected_state = json.loads(json.dumps(state_before))
                expected_state['receipts'][receipt_key] = receipt
                assert state_after == expected_state, 'BOOK08 must not grant unrelated quest progress or rewards'
                player.equipItem('2', None)
                assert numeric(player.getStats(), 'intelligence') == composed_before['intelligence'] - 4 + 1
                player.equipItem('2', helmet)
                assert player.getItemAtSlot('2') is helmet and stats(player.getStats()) == expected_composed
                for unused in range(3):
                    loop.run()
                assert instance.getMap() is world and stats(player.getStats()) == expected_composed
                # Reintroduce only the same spent instance as an explicit adversarial unit fixture.
                player.addItem(book)
                for clear_spent_marker in (False, True):
                    if clear_spent_marker:
                        book.setBoolProperty('plugin_cityBook08Consumed', False)
                    use(player, book)
                    assert stats(base) == expected_base and stats(player.getStats()) == expected_composed
                    assert inventory(player)[book_name] is book and resources(player) == resources_before
                    assert decode(book.getStringProperty('plugin_cityCharges')) == [0, 0, 0]
                    assert decode(clock.getStringProperty('plugin_cityPoisonSourceState')) == state_after
                assert sameObjects(equipment(player), equipped_before)
                print('book08-native-use-once passed', flush=True)
            finally:
                instance.getContext().shutdown()
            """,
            return_stderr=True,
            expected_marker="book08-native-use-once passed",
        )

    def testBook08SpentStateSurvivesNativeSaveReload(self):
        self.runBook08Child(
            """
            import json
            import os
            from pathlib import Path

            if not __debug__:
                raise AssertionError('Native BOOK08 assertions require an unoptimized child')
            def decode(value):
                return json.loads(value.removeprefix('city-json:'))
            def numeric(value, key):
                return game.CGameObject.getNumericProperty(value, key)
            def objectProperty(value, key):
                return game.CGameObject.getObjectProperty(value, key)
            def inventory(owner):
                return {item.getName(): item for item in owner.getItems()}
            def equipment(owner):
                return {slot: item for slot, item in owner.getEquipped().items() if item is not None}
            def sameObjects(actual, expected):
                return actual.keys() == expected.keys() and all(actual[key] is expected[key] for key in actual)
            stat_keys = ('strength', 'agility', 'stamina', 'intelligence', 'armor', 'block', 'dmgMin', 'dmgMax',
                'attack', 'hit', 'crit', 'fireResist', 'frostResist', 'normalResist', 'thunderResist',
                'shadowResist', 'damage')
            def stats(value):
                return {key: numeric(value, key) for key in stat_keys}
            def resources(owner):
                active_map = game.CMapObject.getMap(owner)
                return tuple(numeric(owner, key) for key in ('hp', 'mana', 'gold', 'exp')) + tuple(
                    numeric(active_map, key) for key in ('plugin_cityStanding', 'plugin_cityReputation'))
            def use(owner, item):
                game.set_logger_sink('stderr')
                try:
                    owner.useItem(item)
                    for unused in range(3):
                        loop.run()
                finally:
                    game.set_logger_sink('disabled')

            fixture_root = Path(os.environ['GAME_BUILD_DIR']).resolve(strict=True)
            config_path = Path(game.CResourcesProvider.getInstance().getPath('maps/baldursGate/config.json'))
            assert config_path.resolve(strict=True) == (fixture_root / 'maps/baldursGate/config.json').resolve(strict=True), (
                'BOOK08 must use the explicit, fresh private initial-config fixture', str(config_path))
            initial = json.loads(config_path.read_text(encoding='utf8'))['cityClock']['properties']
            assert initial['plugin_cityPoisonSourceEnabled'] is True, 'Source poison must be enabled before map creation'
            assert initial['plugin_cityBook08NativeConversionEnabled'] is True, 'BOOK08 must be enabled before map creation'

            import time
            slot = 'city-book08-spent-' + str(os.getpid()) + '-' + str(time.time_ns())
            restored = None
            completed = False
            instance = game.CGameLoader.loadGame()
            try:
                game.CGameLoader.startGameWithPlayer(instance, 'baldursGate', 'Warrior', 'wandererRace')
                loop.run()
                world = instance.getMap()
                player = world.getPlayer()
                clock = world.getObjectByName('cityClock')
                assert player.isAlive() and player.getGame() is instance
                assert clock.getBoolProperty('plugin_cityPoisonSourceEnabled')
                assert clock.getBoolProperty('plugin_cityBook08NativeConversionEnabled')
                clock.poisonInitializeSource()
                state = decode(clock.getStringProperty('plugin_cityPoisonSourceState'))
                assert state['sourceVersion'] == 1 and state['receipts']['sourceInitialization']['status'] == 'complete'
                definitions = decode(clock.getStringProperty('poisonSourceDefinitions'))
                rows = [row for row in definitions['initialActors'] if row['resource'] == 'CHANTH']
                assert len(rows) == 1
                donor = world.getObjectByName(rows[0]['id'])
                assert donor is not None and donor.getGame() is instance and donor.isAlive()
                donor_before = inventory(donor)
                books = [item for item in donor_before.values() if item.getStringProperty('plugin_citySourceItem') == 'BOOK08']
                assert len(books) == 1, 'The actual initialized CHANTH must own exactly one original BOOK08'
                book = books[0]
                book_name = book.getName()
                assert book.getTypeId() == 'cityItemBook08' and book.getGame() is instance
                assert numeric(book, 'plugin_cityQuantity') == 1 and numeric(book, 'plugin_citySourceFlags') == 0
                assert decode(book.getStringProperty('plugin_cityCharges')) == [0, 0, 0]
                assert book.getBoolProperty('plugin_cityUnidentified')
                assert book.getBoolProperty('plugin_cityAbilitiesPending')
                assert not book.getBoolProperty('plugin_cityBook08Consumed')
                donor.removeQuestItem(lambda candidate: candidate is book)
                player.addItem(book)
                assert inventory(player)[book_name] is book
                assert sameObjects(inventory(donor), {key: value for key, value in donor_before.items() if value is not book})
                race = objectProperty(player, 'race')
                assert player.getRaceId() == 'wandererRace'
                assert game.CGameObject.getTypeId(race) == 'wandererRace'
                assert numeric(objectProperty(race, 'baseStats'), 'intelligence') == 1
                assert player.getItemAtSlot('2') is None
                without_helmet = numeric(player.getStats(), 'intelligence')
                helmet = instance.createObject('CHelmet')
                assert isinstance(helmet, game.CHelmet) and helmet.getGame() is instance
                game.CGameObject.setStringProperty(helmet, 'name', 'book08-native-helmet-' + str(os.getpid()))
                numeric_bonus = objectProperty(helmet, 'bonus')
                game.CGameObject.setNumericProperty(numeric_bonus, 'intelligence', 4)
                player.addItem(helmet)
                player.equipItem('2', helmet)
                assert player.getItemAtSlot('2') is helmet
                assert numeric(player.getStats(), 'intelligence') == without_helmet + 4
                player.setHp(player.getHpMax())
                player.setMana(player.getManaMax())
                assert player.getHp() == player.getHpMax() and player.getMana() == player.getManaMax()
                base = objectProperty(player, 'baseStats')
                base_before = stats(base)
                base_main_stat = base.getStringProperty('mainStat')
                cached = player.getStats()
                composed_before = stats(cached)
                composed_main_stat = cached.getStringProperty('mainStat')
                resources_before = resources(player)
                inventory_before = inventory(player)
                equipped_before = equipment(player)
                state_before = decode(clock.getStringProperty('plugin_cityPoisonSourceState'))
                assert not any(key.startswith('book08Use:') for key in state_before['receipts'])
                print('book08-native-admitted ' + json.dumps({
                    'item': book_name, 'itemType': book.getType(), 'sourceActor': rows[0]['id'],
                    'sourceVersion': state_before['sourceVersion'], 'raceIntelligence': 1, 'equipmentIntelligence': 4,
                    'storedCharges': [0, 0, 0], 'baseIntelligence': base_before['intelligence'],
                    'composedIntelligence': composed_before['intelligence'],
                    'hp': player.getHp(), 'hpMax': player.getHpMax(), 'mana': player.getMana(),
                    'manaMax': player.getManaMax()}, sort_keys=True), flush=True)
                book.setBoolProperty('plugin_cityUnidentified', False)
                clock.setBoolProperty('plugin_cityBook08NativeConversionEnabled', False)
                use(player, book)
                assert stats(base) == base_before and stats(player.getStats()) == composed_before
                assert sameObjects(inventory(player), inventory_before) and sameObjects(equipment(player), equipped_before)
                assert resources(player) == resources_before
                assert not book.getBoolProperty('plugin_cityBook08Consumed')
                assert decode(book.getStringProperty('plugin_cityCharges')) == [0, 0, 0]
                assert decode(clock.getStringProperty('plugin_cityPoisonSourceState')) == state_before
                book.setBoolProperty('plugin_cityUnidentified', True)
                clock.setBoolProperty('plugin_cityBook08NativeConversionEnabled', True)
                use(player, book)
                assert stats(base) == base_before, 'An unidentified BOOK08 must not alter base stats'
                assert sameObjects(inventory(player), inventory_before) and resources(player) == resources_before
                assert decode(clock.getStringProperty('plugin_cityPoisonSourceState')) == state_before
                assert decode(book.getStringProperty('plugin_cityCharges')) == [0, 0, 0]
                book.setBoolProperty('plugin_cityUnidentified', False)
                use(player, book)
                print('book08-native-effect ' + json.dumps({
                    'baseBefore': base_before['intelligence'], 'baseAfter': numeric(base, 'intelligence'),
                    'composedBefore': composed_before['intelligence'],
                    'composedAfter': numeric(player.getStats(), 'intelligence'),
                    'ownedAfter': any(item is book for item in player.getItems()),
                    'consumedAfter': book.getBoolProperty('plugin_cityBook08Consumed')}, sort_keys=True), flush=True)
                assert numeric(base, 'intelligence') == base_before['intelligence'] + 1, (
                    'BOOK08 native use must increment owned base Intelligence exactly once')
                expected_base = dict(base_before, intelligence=base_before['intelligence'] + 1)
                expected_composed = dict(composed_before, intelligence=composed_before['intelligence'] + 1)
                assert objectProperty(player, 'baseStats') is base and stats(base) == expected_base
                assert base.getStringProperty('mainStat') == base_main_stat
                assert stats(cached) == composed_before and stats(player.getStats()) == expected_composed
                assert player.getStats().getStringProperty('mainStat') == composed_main_stat
                assert resources(player) == resources_before
                assert sameObjects(inventory(player), {key: value for key, value in inventory_before.items() if value is not book})
                assert sameObjects(equipment(player), equipped_before)
                assert book.getBoolProperty('plugin_cityBook08Consumed')
                assert decode(book.getStringProperty('plugin_cityCharges')) == [0, 0, 0]
                assert book.getBoolProperty('plugin_cityAbilitiesPending')
                state_after = decode(clock.getStringProperty('plugin_cityPoisonSourceState'))
                receipt_key = 'book08Use:' + book_name
                receipt = state_after['receipts'][receipt_key]
                assert receipt == {
                    'status': 'complete', 'item': book_name, 'owner': player.getName(), 'chargeBefore': 1,
                    'storedChargesBefore': [0, 0, 0], 'chargePolicy': 'ordinaryBook08SingleUse',
                    'sourceEffect': 'BOOK08.ITM:effect0', 'conversion': 'ownedBaseIntelligencePlusOne',
                    'baseBefore': base_before['intelligence'], 'composedBefore': composed_before['intelligence'],
                    'steps': ['singleEffectiveChargeReserved', 'permanentOwnedBaseIntelligence', 'actualUsedInstanceRemoved']}
                expected_state = json.loads(json.dumps(state_before))
                expected_state['receipts'][receipt_key] = receipt
                assert state_after == expected_state, 'BOOK08 must not grant unrelated quest progress or rewards'
                player.equipItem('2', None)
                assert numeric(player.getStats(), 'intelligence') == composed_before['intelligence'] - 4 + 1
                player.equipItem('2', helmet)
                assert player.getItemAtSlot('2') is helmet and stats(player.getStats()) == expected_composed
                for unused in range(3):
                    loop.run()
                assert instance.getMap() is world and stats(player.getStats()) == expected_composed

                assert game.CMapLoader.saveWithResult(world, slot), 'Actual native BOOK08 save must succeed'
                restored = game.CGameLoader.loadGame()
                game.CGameLoader.loadSavedGame(restored, slot)
                loop.run()
                saved_world = restored.getMap()
                saved_player = saved_world.getPlayer()
                saved_clock = saved_world.getObjectByName('cityClock')
                saved_donor = saved_world.getObjectByName(rows[0]['id'])
                assert saved_world.getStringProperty('mapName') == 'baldursGate'
                assert saved_player.getGame() is restored and saved_player.isAlive()
                assert saved_clock.getBoolProperty('plugin_cityPoisonSourceEnabled')
                assert saved_clock.getBoolProperty('plugin_cityBook08NativeConversionEnabled')
                assert saved_player.getRaceId() == 'wandererRace'
                assert game.CGameObject.getTypeId(objectProperty(saved_player, 'race')) == 'wandererRace'
                assert numeric(objectProperty(objectProperty(saved_player, 'race'), 'baseStats'), 'intelligence') == 1
                assert saved_player.getItemAtSlot('2').getName() == helmet.getName()
                assert numeric(objectProperty(saved_player.getItemAtSlot('2'), 'bonus'), 'intelligence') == 4
                assert saved_donor is not None and saved_donor.getGame() is restored
                assert sorted(inventory(saved_donor)) == sorted(key for key, value in donor_before.items() if value is not book)
                assert not any(item.getStringProperty('plugin_citySourceItem') == 'BOOK08' for item in saved_donor.getItems())

                assert stats(objectProperty(saved_player, 'baseStats')) == expected_base
                assert stats(saved_player.getStats()) == expected_composed
                assert objectProperty(saved_player, 'baseStats').getStringProperty('mainStat') == base_main_stat
                assert resources(saved_player) == resources_before
                assert sorted(inventory(saved_player)) == sorted(key for key, value in inventory_before.items() if value is not book)
                assert sorted((slot_id, item.getName()) for slot_id, item in equipment(saved_player).items()) == sorted(
                    (slot_id, item.getName()) for slot_id, item in equipped_before.items())
                assert not any(item.getStringProperty('plugin_citySourceItem') == 'BOOK08' for item in saved_player.getItems())
                assert decode(saved_clock.getStringProperty('plugin_cityPoisonSourceState')) == state_after
                # The retained spent original is the sole replay fixture; no new tome or charge is minted.
                assert book.getGame() is instance and book.getBoolProperty('plugin_cityBook08Consumed')
                assert decode(book.getStringProperty('plugin_cityCharges')) == [0, 0, 0]
                print('book08-native-spent-reload ' + json.dumps({
                    'baseIntelligence': numeric(objectProperty(saved_player, 'baseStats'), 'intelligence'),
                    'composedIntelligence': numeric(saved_player.getStats(), 'intelligence'),
                    'bookOwned': False, 'receipt': decode(saved_clock.getStringProperty('plugin_cityPoisonSourceState'))[
                        'receipts'][receipt_key]}, sort_keys=True), flush=True)
                completed = True
                print('book08-native-spent-save-reload passed', flush=True)

            finally:
                if restored is not None:
                    restored.getContext().shutdown()
                instance.getContext().shutdown()
            """,
            return_stderr=True,
            expected_marker="book08-native-spent-save-reload passed",
        )

    def testBook08UnspentSubclassSurvivesNativeSaveReloadThenUses(self):
        self.runBook08Child(
            """
            import json
            import os
            from pathlib import Path

            if not __debug__:
                raise AssertionError('Native BOOK08 assertions require an unoptimized child')
            def decode(value):
                return json.loads(value.removeprefix('city-json:'))
            def numeric(value, key):
                return game.CGameObject.getNumericProperty(value, key)
            def objectProperty(value, key):
                return game.CGameObject.getObjectProperty(value, key)
            def inventory(owner):
                return {item.getName(): item for item in owner.getItems()}
            def equipment(owner):
                return {slot: item for slot, item in owner.getEquipped().items() if item is not None}
            def sameObjects(actual, expected):
                return actual.keys() == expected.keys() and all(actual[key] is expected[key] for key in actual)
            stat_keys = ('strength', 'agility', 'stamina', 'intelligence', 'armor', 'block', 'dmgMin', 'dmgMax',
                'attack', 'hit', 'crit', 'fireResist', 'frostResist', 'normalResist', 'thunderResist',
                'shadowResist', 'damage')
            def stats(value):
                return {key: numeric(value, key) for key in stat_keys}
            def resources(owner):
                active_map = game.CMapObject.getMap(owner)
                return tuple(numeric(owner, key) for key in ('hp', 'mana', 'gold', 'exp')) + tuple(
                    numeric(active_map, key) for key in ('plugin_cityStanding', 'plugin_cityReputation'))
            def use(owner, item):
                game.set_logger_sink('stderr')
                try:
                    owner.useItem(item)
                    for unused in range(3):
                        loop.run()
                finally:
                    game.set_logger_sink('disabled')

            fixture_root = Path(os.environ['GAME_BUILD_DIR']).resolve(strict=True)
            config_path = Path(game.CResourcesProvider.getInstance().getPath('maps/baldursGate/config.json'))
            assert config_path.resolve(strict=True) == (fixture_root / 'maps/baldursGate/config.json').resolve(strict=True), (
                'BOOK08 must use the explicit, fresh private initial-config fixture', str(config_path))
            initial = json.loads(config_path.read_text(encoding='utf8'))['cityClock']['properties']
            assert initial['plugin_cityPoisonSourceEnabled'] is True, 'Source poison must be enabled before map creation'
            assert initial['plugin_cityBook08NativeConversionEnabled'] is True, 'BOOK08 must be enabled before map creation'

            import time
            slot = 'city-book08-unspent-' + str(os.getpid()) + '-' + str(time.time_ns())
            restored = None
            completed = False
            instance = game.CGameLoader.loadGame()
            try:
                game.CGameLoader.startGameWithPlayer(instance, 'baldursGate', 'Warrior', 'wandererRace')
                loop.run()
                world = instance.getMap()
                player = world.getPlayer()
                clock = world.getObjectByName('cityClock')
                assert player.isAlive() and player.getGame() is instance
                assert clock.getBoolProperty('plugin_cityPoisonSourceEnabled')
                assert clock.getBoolProperty('plugin_cityBook08NativeConversionEnabled')
                clock.poisonInitializeSource()
                state = decode(clock.getStringProperty('plugin_cityPoisonSourceState'))
                assert state['sourceVersion'] == 1 and state['receipts']['sourceInitialization']['status'] == 'complete'
                definitions = decode(clock.getStringProperty('poisonSourceDefinitions'))
                rows = [row for row in definitions['initialActors'] if row['resource'] == 'CHANTH']
                assert len(rows) == 1
                donor = world.getObjectByName(rows[0]['id'])
                assert donor is not None and donor.getGame() is instance and donor.isAlive()
                donor_before = inventory(donor)
                books = [item for item in donor_before.values() if item.getStringProperty('plugin_citySourceItem') == 'BOOK08']
                assert len(books) == 1, 'The actual initialized CHANTH must own exactly one original BOOK08'
                book = books[0]
                book_name = book.getName()
                assert book.getTypeId() == 'cityItemBook08' and book.getGame() is instance
                assert numeric(book, 'plugin_cityQuantity') == 1 and numeric(book, 'plugin_citySourceFlags') == 0
                assert decode(book.getStringProperty('plugin_cityCharges')) == [0, 0, 0]
                assert book.getBoolProperty('plugin_cityUnidentified')
                assert book.getBoolProperty('plugin_cityAbilitiesPending')
                assert not book.getBoolProperty('plugin_cityBook08Consumed')
                donor.removeQuestItem(lambda candidate: candidate is book)
                player.addItem(book)
                assert inventory(player)[book_name] is book
                assert sameObjects(inventory(donor), {key: value for key, value in donor_before.items() if value is not book})
                race = objectProperty(player, 'race')
                assert player.getRaceId() == 'wandererRace'
                assert game.CGameObject.getTypeId(race) == 'wandererRace'
                assert numeric(objectProperty(race, 'baseStats'), 'intelligence') == 1
                assert player.getItemAtSlot('2') is None
                without_helmet = numeric(player.getStats(), 'intelligence')
                helmet = instance.createObject('CHelmet')
                assert isinstance(helmet, game.CHelmet) and helmet.getGame() is instance
                game.CGameObject.setStringProperty(helmet, 'name', 'book08-native-helmet-' + str(os.getpid()))
                numeric_bonus = objectProperty(helmet, 'bonus')
                game.CGameObject.setNumericProperty(numeric_bonus, 'intelligence', 4)
                player.addItem(helmet)
                player.equipItem('2', helmet)
                assert player.getItemAtSlot('2') is helmet
                assert numeric(player.getStats(), 'intelligence') == without_helmet + 4
                player.setHp(player.getHpMax())
                player.setMana(player.getManaMax())
                assert player.getHp() == player.getHpMax() and player.getMana() == player.getManaMax()
                base = objectProperty(player, 'baseStats')
                base_before = stats(base)
                base_main_stat = base.getStringProperty('mainStat')
                cached = player.getStats()
                composed_before = stats(cached)
                composed_main_stat = cached.getStringProperty('mainStat')
                resources_before = resources(player)
                inventory_before = inventory(player)
                equipped_before = equipment(player)
                state_before = decode(clock.getStringProperty('plugin_cityPoisonSourceState'))
                assert not any(key.startswith('book08Use:') for key in state_before['receipts'])
                print('book08-native-admitted ' + json.dumps({
                    'item': book_name, 'itemType': book.getType(), 'sourceActor': rows[0]['id'],
                    'sourceVersion': state_before['sourceVersion'], 'raceIntelligence': 1, 'equipmentIntelligence': 4,
                    'storedCharges': [0, 0, 0], 'baseIntelligence': base_before['intelligence'],
                    'composedIntelligence': composed_before['intelligence'],
                    'hp': player.getHp(), 'hpMax': player.getHpMax(), 'mana': player.getMana(),
                    'manaMax': player.getManaMax()}, sort_keys=True), flush=True)

                expected_class = type(book).__name__
                assert expected_class == 'BaldursGateUnderstandingTome', 'Fresh AFTER tome must be the actual registered subclass'
                unspent_name = book.getName()
                unspent_source_fields = (
                    book.getStringProperty('plugin_citySourceItem'), numeric(book, 'plugin_cityQuantity'),
                    numeric(book, 'plugin_citySourceFlags'), book.getBoolProperty('plugin_cityUnidentified'),
                    book.getBoolProperty('plugin_cityAbilitiesPending'))

                assert game.CMapLoader.saveWithResult(world, slot), 'Actual native BOOK08 save must succeed'
                restored = game.CGameLoader.loadGame()
                game.CGameLoader.loadSavedGame(restored, slot)
                loop.run()
                saved_world = restored.getMap()
                saved_player = saved_world.getPlayer()
                saved_clock = saved_world.getObjectByName('cityClock')
                saved_donor = saved_world.getObjectByName(rows[0]['id'])
                assert saved_world.getStringProperty('mapName') == 'baldursGate'
                assert saved_player.getGame() is restored and saved_player.isAlive()
                assert saved_clock.getBoolProperty('plugin_cityPoisonSourceEnabled')
                assert saved_clock.getBoolProperty('plugin_cityBook08NativeConversionEnabled')
                assert saved_player.getRaceId() == 'wandererRace'
                assert game.CGameObject.getTypeId(objectProperty(saved_player, 'race')) == 'wandererRace'
                assert numeric(objectProperty(objectProperty(saved_player, 'race'), 'baseStats'), 'intelligence') == 1
                assert saved_player.getItemAtSlot('2').getName() == helmet.getName()
                assert numeric(objectProperty(saved_player.getItemAtSlot('2'), 'bonus'), 'intelligence') == 4
                assert saved_donor is not None and saved_donor.getGame() is restored
                assert sorted(inventory(saved_donor)) == sorted(key for key, value in donor_before.items() if value is not book)
                assert not any(item.getStringProperty('plugin_citySourceItem') == 'BOOK08' for item in saved_donor.getItems())

                assert stats(objectProperty(saved_player, 'baseStats')) == base_before
                assert stats(saved_player.getStats()) == composed_before and resources(saved_player) == resources_before
                assert decode(saved_clock.getStringProperty('plugin_cityPoisonSourceState')) == state_before
                assert sorted(inventory(saved_player)) == sorted(inventory_before)
                restored_books = [item for item in saved_player.getItems() if item.getName() == unspent_name]
                assert len(restored_books) == 1
                saved_book = restored_books[0]
                assert saved_book is not book and saved_book.getGame() is restored
                assert type(saved_book).__name__ == expected_class and saved_book.getTypeId() == 'cityItemBook08'
                assert decode(saved_book.getStringProperty('plugin_cityCharges')) == [0, 0, 0]
                assert not saved_book.getBoolProperty('plugin_cityBook08Consumed')
                assert (saved_book.getStringProperty('plugin_citySourceItem'), numeric(saved_book, 'plugin_cityQuantity'),
                        numeric(saved_book, 'plugin_citySourceFlags'), saved_book.getBoolProperty('plugin_cityUnidentified'),
                        saved_book.getBoolProperty('plugin_cityAbilitiesPending')) == unspent_source_fields
                world, player, clock, book = saved_world, saved_player, saved_clock, saved_book
                helmet = player.getItemAtSlot('2')
                base = objectProperty(player, 'baseStats')
                cached = player.getStats()
                inventory_before = inventory(player)
                equipped_before = equipment(player)
                book.setBoolProperty('plugin_cityUnidentified', False)
                clock.setBoolProperty('plugin_cityBook08NativeConversionEnabled', False)
                use(player, book)
                assert stats(base) == base_before and stats(player.getStats()) == composed_before
                assert sameObjects(inventory(player), inventory_before) and sameObjects(equipment(player), equipped_before)
                assert resources(player) == resources_before
                assert not book.getBoolProperty('plugin_cityBook08Consumed')
                assert decode(book.getStringProperty('plugin_cityCharges')) == [0, 0, 0]
                assert decode(clock.getStringProperty('plugin_cityPoisonSourceState')) == state_before
                book.setBoolProperty('plugin_cityUnidentified', True)
                clock.setBoolProperty('plugin_cityBook08NativeConversionEnabled', True)
                use(player, book)
                assert stats(base) == base_before and sameObjects(inventory(player), inventory_before)
                assert decode(clock.getStringProperty('plugin_cityPoisonSourceState')) == state_before
                book.setBoolProperty('plugin_cityUnidentified', False)
                use(player, book)
                print('book08-native-effect ' + json.dumps({
                    'baseBefore': base_before['intelligence'], 'baseAfter': numeric(base, 'intelligence'),
                    'composedBefore': composed_before['intelligence'],
                    'composedAfter': numeric(player.getStats(), 'intelligence'),
                    'ownedAfter': any(item is book for item in player.getItems()),
                    'consumedAfter': book.getBoolProperty('plugin_cityBook08Consumed')}, sort_keys=True), flush=True)
                assert numeric(base, 'intelligence') == base_before['intelligence'] + 1, (
                    'BOOK08 native use must increment owned base Intelligence exactly once')
                expected_base = dict(base_before, intelligence=base_before['intelligence'] + 1)
                expected_composed = dict(composed_before, intelligence=composed_before['intelligence'] + 1)
                assert objectProperty(player, 'baseStats') is base and stats(base) == expected_base
                assert base.getStringProperty('mainStat') == base_main_stat
                assert stats(cached) == composed_before and stats(player.getStats()) == expected_composed
                assert player.getStats().getStringProperty('mainStat') == composed_main_stat
                assert resources(player) == resources_before
                assert sameObjects(inventory(player), {key: value for key, value in inventory_before.items() if value is not book})
                assert sameObjects(equipment(player), equipped_before)
                assert book.getBoolProperty('plugin_cityBook08Consumed')
                assert decode(book.getStringProperty('plugin_cityCharges')) == [0, 0, 0]
                assert book.getBoolProperty('plugin_cityAbilitiesPending')
                state_after = decode(clock.getStringProperty('plugin_cityPoisonSourceState'))
                receipt_key = 'book08Use:' + book_name
                receipt = state_after['receipts'][receipt_key]
                assert receipt == {
                    'status': 'complete', 'item': book_name, 'owner': player.getName(), 'chargeBefore': 1,
                    'storedChargesBefore': [0, 0, 0], 'chargePolicy': 'ordinaryBook08SingleUse',
                    'sourceEffect': 'BOOK08.ITM:effect0', 'conversion': 'ownedBaseIntelligencePlusOne',
                    'baseBefore': base_before['intelligence'], 'composedBefore': composed_before['intelligence'],
                    'steps': ['singleEffectiveChargeReserved', 'permanentOwnedBaseIntelligence', 'actualUsedInstanceRemoved']}
                expected_state = json.loads(json.dumps(state_before))
                expected_state['receipts'][receipt_key] = receipt
                assert state_after == expected_state, 'BOOK08 must not grant unrelated quest progress or rewards'
                player.equipItem('2', None)
                assert numeric(player.getStats(), 'intelligence') == composed_before['intelligence'] - 4 + 1
                player.equipItem('2', helmet)
                assert player.getItemAtSlot('2') is helmet and stats(player.getStats()) == expected_composed
                for unused in range(3):
                    loop.run()
                assert restored.getMap() is world and stats(player.getStats()) == expected_composed

                completed = True
                print('book08-native-unspent-save-reload-use passed', flush=True)

            finally:
                if restored is not None:
                    restored.getContext().shutdown()
                instance.getContext().shutdown()
            """,
            return_stderr=True,
            expected_marker="book08-native-unspent-save-reload-use passed",
        )

    def runBook08HandInOrder(self, order):
        """Native components in the existing private initial-config fixture; no public source activation."""
        code = "order = " + repr(order) + "\n" + textwrap.dedent(r"""
            import json
            import os
            from pathlib import Path
            import time

            if not __debug__:
                raise AssertionError('Native BOOK08 order assertions require an unoptimized child')
            assert order in ('useBeforeHandIn', 'handInBeforeUse')


            def decode(value):
                return json.loads(value.removeprefix('city-json:'))


            def numeric(value, key):
                return game.CGameObject.getNumericProperty(value, key)


            def inventory(owner):
                return {item.getName(): item for item in owner.getItems()}


            def sourceItems(owner, code):
                return [item for item in owner.getItems() if item.getStringProperty('plugin_citySourceItem') == code]


            def sameObjects(actual, expected):
                return actual.keys() == expected.keys() and all(actual[key] is expected[key] for key in actual)


            def stats(value):
                fields = ('strength', 'agility', 'stamina', 'intelligence', 'armor', 'block', 'dmgMin', 'dmgMax',
                            'attack', 'hit', 'crit', 'fireResist', 'frostResist', 'normalResist', 'thunderResist',
                            'shadowResist', 'damage')
                return {key: numeric(value, key) for key in fields} | {'mainStat': value.getStringProperty('mainStat')}


            def resources(owner):
                active_map = game.CMapObject.getMap(owner)
                return tuple(numeric(owner, key) for key in ('hp', 'mana', 'gold', 'exp')) + tuple(
                    numeric(active_map, key) for key in ('plugin_cityPhase', 'plugin_cityStanding', 'plugin_cityCrimes'))


            def use(owner, item):
                game.set_logger_sink('stderr')
                try:
                    owner.useItem(item)
                    for unused in range(3):
                        loop.run()
                finally:
                    game.set_logger_sink('disabled')


            def notOwnedUseMustFail(owner, item):
                try:
                    use(owner, item)
                except (ValueError, RuntimeError) as error:
                    assert 'not in inventory' in str(error), str(error)
                else:
                    raise AssertionError('Native use must reject the tome transferred to Jalantha')


            def noHandInEntry(clock, priest):
                session = clock.poisonBeginDialogue(priest)
                if session is not None:
                    cursor = decode(clock.getStringProperty('plugin_cityPoisonSourceState'))['cursors'][session]
                    assert cursor['state'] != 7, 'Jalantha cannot offer the PartyHasItem BOOK08 entry without the actual party book'


            fixture_root = Path(os.environ['GAME_BUILD_DIR']).resolve(strict=True)
            config_path = Path(game.CResourcesProvider.getInstance().getPath('maps/baldursGate/config.json'))
            assert config_path.resolve(strict=True) == (fixture_root / 'maps/baldursGate/config.json').resolve(strict=True)
            initial = json.loads(config_path.read_text(encoding='utf8'))['cityClock']['properties']
            assert initial['plugin_cityPoisonSourceEnabled'] is True
            assert initial['plugin_cityBook08NativeConversionEnabled'] is True
            slot = 'city-book08-order-' + order + '-' + str(os.getpid()) + '-' + str(time.time_ns())
            instances = []
            completed = False
            instance = game.CGameLoader.loadGame()
            instances.append(instance)
            try:
                game.CGameLoader.startGameWithPlayer(instance, 'baldursGate', 'Warrior', 'wandererRace')
                loop.run()
                world, player = instance.getMap(), instance.getMap().getPlayer()
                clock = world.getObjectByName('cityClock')
                assert player.isAlive() and clock.getBoolProperty('plugin_cityBook08NativeConversionEnabled')
                assert clock.getBoolProperty('plugin_cityPoisonSourceEnabled')
                clock.poisonInitializeSource()
                binding = clock.poisonCapture()
                state = clock.poisonRead(binding)
                assert state['sourceVersion'] == 1
                # Explicit component prerequisite; this is not played outside-city history or a natural MCP route.
                state['globals']['HelpJalantha'] = 1
                clock.poisonWrite(binding, state)
                definitions = decode(clock.getStringProperty('poisonSourceDefinitions'))
                donor_rows = [row for row in definitions['initialActors'] if row['resource'] == 'CHANTH']
                assert len(donor_rows) == 1
                donor = world.getObjectByName(donor_rows[0]['id'])
                donor_before, hero_before = inventory(donor), inventory(player)
                books = sourceItems(donor, 'BOOK08')
                assert len(books) == 1 and not sourceItems(player, 'BOOK08')
                book = books[0]
                book_name = book.getName()
                assert book.getType() == 'BaldursGateUnderstandingTome' and book.getTypeId() == 'cityItemBook08'
                assert type(book).__name__ == 'BaldursGateUnderstandingTome'
                assert decode(book.getStringProperty('plugin_cityCharges')) == [0, 0, 0]
                assert book.getBoolProperty('plugin_cityUnidentified') and not book.getBoolProperty('plugin_cityBook08Consumed')
                acquisition_before = resources(player)
                session = clock.poisonBeginDialogue(donor)
                for edge in (2, 4, 9):
                    assert clock.poisonChooseEdge(session, edge)
                assert inventory(player)[book_name] is book and book.getGame() is instance
                assert sameObjects(inventory(donor), {key: value for key, value in donor_before.items() if value is not book})
                assert sameObjects(inventory(player), dict(hero_before, **{book_name: book}))
                assert resources(player) == acquisition_before[:2] + (acquisition_before[2] - 500,) + acquisition_before[3:]
                assert decode(clock.getStringProperty('plugin_cityPoisonSourceState'))['globals']['TalkedToUlbright'] == 1
                binding = clock.poisonCapture()
                state = clock.poisonRead(binding)
                priest_name = clock.poisonCreateSourceActor(binding, state, 'JALANT', 'book08NativeOrderJalantha', 'AR0609', [216, 677])
                clock.poisonWrite(binding, state)
                priest = world.getObjectByName(priest_name)
                assert priest is not None and priest.getGame() is instance and priest.isAlive()
                priest_before = inventory(priest)
                scrolls = sourceItems(priest, 'SCRLJALA')
                assert len(scrolls) == 1 and not sourceItems(player, 'SCRLJALA') and not sourceItems(priest, 'BOOK08')
                scroll, scroll_name = scrolls[0], scrolls[0].getName()
                base = game.CGameObject.getObjectProperty(player, 'baseStats')
                base_before, composed_before, resources_before = stats(base), stats(player.getStats()), resources(player)
                equipment_before = {slot: item for slot, item in player.getEquipped().items() if item is not None}
                player_before = inventory(player)
                receipt_key = 'book08Use:' + book_name
                state_before = decode(clock.getStringProperty('plugin_cityPoisonSourceState'))
                assert receipt_key not in state_before['receipts']
                if order == 'useBeforeHandIn':
                    book.setBoolProperty('plugin_cityUnidentified', False)
                    use(player, book)
                    expected_base = dict(base_before, intelligence=base_before['intelligence'] + 1)
                    expected_composed = dict(composed_before, intelligence=composed_before['intelligence'] + 1)
                    assert stats(base) == expected_base and stats(player.getStats()) == expected_composed
                    assert game.CGameObject.getObjectProperty(player, 'baseStats') is base
                    assert sameObjects(inventory(player), {key: value for key, value in player_before.items() if value is not book})
                    assert sameObjects(inventory(priest), priest_before)
                    assert book.getBoolProperty('plugin_cityBook08Consumed')
                    assert book.getBoolProperty('plugin_cityAbilitiesPending')
                    assert not sourceItems(player, 'BOOK08') and not sourceItems(priest, 'BOOK08')
                    state_used = decode(clock.getStringProperty('plugin_cityPoisonSourceState'))
                    receipt = state_used['receipts'][receipt_key]
                    assert receipt['status'] == 'complete' and receipt['item'] == book_name and receipt['owner'] == player.getName()
                    assert receipt['storedChargesBefore'] == [0, 0, 0] and receipt['conversion'] == 'ownedBaseIntelligencePlusOne'
                    expected_state = json.loads(json.dumps(state_before))
                    expected_state['receipts'][receipt_key] = receipt
                    assert state_used == expected_state
                    noHandInEntry(clock, priest)
                    assert not sourceItems(player, 'SCRLJALA') and sourceItems(priest, 'SCRLJALA') == [scroll]
                    assert decode(clock.getStringProperty('plugin_cityPoisonSourceState'))['globals'].get('ReturnedBook', 0) == 0
                else:
                    session = clock.poisonBeginDialogue(priest)
                    assert decode(clock.getStringProperty('plugin_cityPoisonSourceState'))['cursors'][session]['state'] == 7
                    for edge in (14, 19):
                        assert clock.poisonChooseEdge(session, edge)
                    assert inventory(priest)[book_name] is book and inventory(player)[scroll_name] is scroll
                    assert sameObjects(inventory(priest), {key: value for key, value in priest_before.items() if value is not scroll} | {book_name: book})
                    assert sameObjects(inventory(player), {key: value for key, value in player_before.items() if value is not book} | {scroll_name: scroll})
                    assert stats(base) == base_before and stats(player.getStats()) == composed_before
                    assert book.getBoolProperty('plugin_cityUnidentified') and not book.getBoolProperty('plugin_cityBook08Consumed')
                    assert decode(book.getStringProperty('plugin_cityCharges')) == [0, 0, 0]
                    assert decode(clock.getStringProperty('plugin_cityPoisonSourceState'))['globals']['ReturnedBook'] == 1
                    notOwnedUseMustFail(player, book)
                    assert stats(base) == base_before and stats(player.getStats()) == composed_before
                    assert inventory(priest)[book_name] is book and not sourceItems(player, 'BOOK08')
                    assert receipt_key not in decode(clock.getStringProperty('plugin_cityPoisonSourceState'))['receipts']
                    expected_base, expected_composed = base_before, composed_before
                    noHandInEntry(clock, priest)
                assert resources(player) == resources_before
                assert sameObjects({slot: item for slot, item in player.getEquipped().items() if item is not None}, equipment_before)
                before_save_state = decode(clock.getStringProperty('plugin_cityPoisonSourceState'))
                expected_player = {key: item.getTypeId() for key, item in inventory(player).items()}
                expected_priest = {key: item.getTypeId() for key, item in inventory(priest).items()}
                assert game.CMapLoader.saveWithResult(world, slot)
                restored = game.CGameLoader.loadGame()
                instances.append(restored)
                game.CGameLoader.loadSavedGame(restored, slot)
                loop.run()
                saved_world, saved_player = restored.getMap(), restored.getMap().getPlayer()
                saved_clock, saved_priest = saved_world.getObjectByName('cityClock'), saved_world.getObjectByName(priest_name)
                assert saved_player is not player and saved_player.getGame() is restored and saved_player.isAlive()
                assert saved_priest is not priest and saved_priest.getGame() is restored
                assert saved_clock.getBoolProperty('plugin_cityPoisonSourceEnabled') and saved_clock.getBoolProperty('plugin_cityBook08NativeConversionEnabled')
                assert stats(game.CGameObject.getObjectProperty(saved_player, 'baseStats')) == expected_base
                assert stats(saved_player.getStats()) == expected_composed and resources(saved_player) == resources_before
                assert {key: item.getTypeId() for key, item in inventory(saved_player).items()} == expected_player
                assert {key: item.getTypeId() for key, item in inventory(saved_priest).items()} == expected_priest
                assert decode(saved_clock.getStringProperty('plugin_cityPoisonSourceState')) == before_save_state
                assert not sourceItems(saved_player, 'BOOK08')
                if order == 'useBeforeHandIn':
                    assert not sourceItems(saved_priest, 'BOOK08')
                    assert len(sourceItems(saved_priest, 'SCRLJALA')) == 1 and not sourceItems(saved_player, 'SCRLJALA')
                    assert decode(saved_clock.getStringProperty('plugin_cityPoisonSourceState'))['receipts'][receipt_key] == receipt
                else:
                    saved_book = inventory(saved_priest)[book_name]
                    assert saved_book is not book and saved_book.getGame() is restored
                    assert type(saved_book).__name__ == 'BaldursGateUnderstandingTome' and saved_book.getTypeId() == 'cityItemBook08'
                    assert decode(saved_book.getStringProperty('plugin_cityCharges')) == [0, 0, 0]
                    assert saved_book.getBoolProperty('plugin_cityUnidentified') and not saved_book.getBoolProperty('plugin_cityBook08Consumed')
                    assert len(sourceItems(saved_player, 'SCRLJALA')) == 1 and sourceItems(saved_player, 'SCRLJALA')[0].getName() == scroll_name
                    notOwnedUseMustFail(saved_player, saved_book)
                    assert stats(saved_player.getStats()) == expected_composed
                    assert receipt_key not in decode(saved_clock.getStringProperty('plugin_cityPoisonSourceState'))['receipts']
                noHandInEntry(saved_clock, saved_priest)
                assert {key: item.getTypeId() for key, item in inventory(saved_player).items()} == expected_player
                assert {key: item.getTypeId() for key, item in inventory(saved_priest).items()} == expected_priest
                assert resources(saved_player) == resources_before
                print('book08-native-order ' + json.dumps({'order': order, 'book': book_name, 'scroll': scroll_name,
                        'baseBefore': base_before['intelligence'], 'baseAfter': expected_base['intelligence'],
                        'actualSaveReload': True, 'nativeOwnershipOnly': True, 'publicMcp': False, 'originalParity': False}, sort_keys=True), flush=True)
                completed = True
                print('book08-native-' + order + ' passed', flush=True)
            finally:
                for current in reversed(instances):
                    current.getContext().shutdown()
            """)
        self.runBook08Child(code, return_stderr=True, expected_marker="book08-native-" + order + " passed")

    def testBook08NativeUseBeforeHandInBlocksBookEntryAfterSave(self):
        self.runBook08HandInOrder("useBeforeHandIn")

    def testBook08NativeHandInBeforeUsePreservesBookAndRewardAfterSave(self):
        self.runBook08HandInOrder("handInBeforeUse")

    def testNativeLoadDiagnosticsAreExactOptInAndPreserveOwnedItems(self):
        import json

        output, errors = self.runChild(
            """
            import os
            from pathlib import Path
            import time
            os.environ.pop('GAME_LOAD_STAGE_DIAGNOSTICS', None)
            os.environ.pop('GAME_SAVE_STAGE_DIAGNOSTICS', None)
            slot = 'load-stage-' + str(os.getpid()) + '-' + str(time.time_ns())
            instance = game.CGameLoader.loadGame()
            completed = False
            try:
                game.CGameLoader.startGameWithPlayer(instance, 'multilevel', 'Warrior')
                loop.run()
                player = instance.getMap().getPlayer()
                owned = instance.createObject('Dagger')
                owned.setStringProperty('name', 'loadDiagnosticOwnedDagger')
                player.addItem(owned)
                point = tuple(player.getNumericProperty(k) for k in ('posx', 'posy', 'posz'))
                turn = instance.getMap().getTurn()
                assert game.CMapLoader.saveWithResult(instance.getMap(), slot)
                for value in (None, '', '0', 'true', '01', '1'):
                    if value is None:
                        os.environ.pop('GAME_LOAD_STAGE_DIAGNOSTICS', None)
                    else:
                        os.environ['GAME_LOAD_STAGE_DIAGNOSTICS'] = value
                    previous = instance.getMap()
                    game.CGameLoader.loadSavedGame(instance, slot)
                    world = instance.getMap()
                    assert world is not previous, value
                    restored = world.getPlayer()
                    assert restored.getMap() is world
                    assert tuple(restored.getNumericProperty(k) for k in ('posx', 'posy', 'posz')) == point
                    assert world.getTurn() == turn
                    copies = [item for item in restored.getItems() if item.getName() == 'loadDiagnosticOwnedDagger']
                    assert len(copies) == 1 and copies[0].getTypeId() == 'Dagger'
                    assert copies[0].getGame() is instance
                    assert not any(item.getName() == 'loadDiagnosticOwnedDagger' for actor in world.getObjects()
                                    if isinstance(actor, game.CCreature) and actor is not restored
                                    for item in (*actor.getItems(), *actor.getEquipped().values()) if item)
                    loop.run()
                completed = True
                print('native load diagnostics preserve silence and actual ownership', flush=True)
            finally:
                instance.getContext().shutdown()
                if completed:
                    for suffix in ('.json', '.json.bak'):
                        (Path('save') / (slot + suffix)).unlink(missing_ok=True)
            """,
            return_stderr=True,
        )
        self.assertIn("native load diagnostics preserve silence and actual ownership", output)
        records = [json.loads(line) for line in errors.splitlines() if line.startswith('{"diagnostic":"load-stage"')]
        expected = [
            stage + phase
            for stage in (
                "readParse",
                "decode",
                "resources",
                "snapshot.construct",
                "rehydrate",
                "registrations.commit",
                "install",
                "verifiedCommit",
                "resume.queue",
            )
            for phase in (".begin", ".end")
        ] + ["terminal"]
        self.assertEqual(expected, [row["stage"] for row in records], errors)
        self.assertEqual(list(range(1, 20)), [row["sequence"] for row in records])
        self.assertTrue(all(row["candidate"] == "primary" and row["success"] is True for row in records))
        self.assertEqual("success", records[-1]["outcome"])
        self.assertEqual(
            sorted(row["elapsedMicroseconds"] for row in records), [row["elapsedMicroseconds"] for row in records]
        )
        self.assertTrue(
            all(type(row["elapsedMicroseconds"]) is int and row["elapsedMicroseconds"] >= 0 for row in records)
        )
        self.assertTrue(
            all(
                set(row)
                == {"diagnostic", "candidate", "stage", "elapsedMicroseconds", "sequence", "success", "outcome"}
                for row in records
            )
        )
        self.assertLessEqual(len(records), 48)

    def testNativeLoadDiagnosticsIdentifyBackupAndMalformedFailureWithoutChangingTheMap(self):
        import json

        output, errors = self.runChild(
            """
            import os
            from pathlib import Path
            import time
            os.environ['GAME_LOAD_STAGE_DIAGNOSTICS'] = '1'
            os.environ.pop('GAME_SAVE_STAGE_DIAGNOSTICS', None)
            slot = 'load-fallback-stage-' + str(os.getpid()) + '-' + str(time.time_ns())
            instance = game.CGameLoader.loadGame()
            completed = False
            try:
                game.CGameLoader.startGameWithPlayer(instance, 'multilevel', 'Warrior')
                loop.run()
                original = instance.getMap()
                assert game.CMapLoader.saveWithResult(original, slot)
                assert game.CMapLoader.saveWithResult(original, slot)
                primary = Path('save') / (slot + '.json')
                backup = Path('save') / (slot + '.json.bak')
                retained = backup.read_bytes()
                primary.write_text('{ invalid', encoding='utf-8')
                game.CGameLoader.loadSavedGame(instance, slot)
                restored = instance.getMap()
                assert restored is not original and restored.getPlayer() is not None
                assert restored.getPlayer().getMap() is restored
                assert primary.read_bytes() == retained and backup.read_bytes() == retained
                loop.run()
                primary.write_text('{ invalid', encoding='utf-8')
                backup.write_text('{ invalid', encoding='utf-8')
                game.CGameLoader.loadSavedGame(instance, slot)
                assert instance.getMap() is restored
                loop.run()
                completed = True
                print('native load diagnostics preserve backup recovery and malformed rejection', flush=True)
            finally:
                instance.getContext().shutdown()
                if completed:
                    for suffix in ('.json', '.json.bak'):
                        (Path('save') / (slot + suffix)).unlink(missing_ok=True)
            """,
            return_stderr=True,
        )
        self.assertIn("native load diagnostics preserve backup recovery and malformed rejection", output)
        records = [json.loads(line) for line in errors.splitlines() if line.startswith('{"diagnostic":"load-stage"')]
        groups = []
        for row in records:
            if row["sequence"] == 1:
                groups.append([])
            self.assertTrue(groups, errors)
            groups[-1].append(row)
        self.assertEqual(2, len(groups), errors)
        recovered, failed = groups
        self.assertEqual(["readParse.begin", "readParse.end"], [row["stage"] for row in recovered[:2]])
        self.assertTrue(all(row["candidate"] == "primary" for row in recovered[:2]))
        self.assertFalse(recovered[1]["success"])
        self.assertTrue(all(row["candidate"] == "backup" for row in recovered[2:]))
        self.assertEqual(
            [
                "install.begin",
                "install.end",
                "verifiedCommit.begin",
                "verifiedCommit.end",
                "resume.queue.begin",
                "resume.queue.end",
                "terminal",
            ],
            [row["stage"] for row in recovered[-7:]],
        )
        self.assertEqual("success", recovered[-1]["outcome"])
        self.assertEqual(
            ["readParse.begin", "readParse.end", "readParse.begin", "readParse.end", "terminal"],
            [row["stage"] for row in failed],
        )
        self.assertEqual(["primary", "primary", "backup", "backup", "backup"], [row["candidate"] for row in failed])
        self.assertEqual("failure", failed[-1]["outcome"])
        self.assertFalse(failed[-1]["success"])
        for group in groups:
            self.assertEqual(list(range(1, len(group) + 1)), [row["sequence"] for row in group])
            self.assertLessEqual(len(group), 48)


class CityNativeLoadingSourceTest(unittest.TestCase):
    def book08ParentAcceptanceFixture(self, method_name, marker, mode):
        from contextlib import redirect_stderr, redirect_stdout
        import io

        play_source = (Path(__file__).resolve().parents[1] / "play.py").read_bytes()
        with tempfile.TemporaryDirectory(prefix="nouraajd-book08-parent-source-") as temporary:
            root = Path(temporary).resolve(strict=True)
            build = root / "cmake-build-release"
            for name in ("config", "maps/baldursGate", "plugins"):
                (build / name).mkdir(parents=True, exist_ok=True)
            (root / "play.py").write_bytes(play_source)
            config = {
                "cityClock": {
                    "properties": {
                        "plugin_cityPoisonSourceEnabled": False,
                        "plugin_cityBook08NativeConversionEnabled": False,
                    }
                }
            }
            (build / "maps/baldursGate/config.json").write_bytes(json.dumps(config).encode())
            (build / "_game.cpython-fixture.so").write_bytes(b"synthetic module; never import")
            original = {path.relative_to(root): path.read_bytes() for path in root.rglob("*") if path.is_file()}
            case = CityNativeLoadingRuntimeTest(method_name)
            observed = {}

            def child(code, **kwargs):
                self.assertEqual({"return_stderr": True}, kwargs, "Keep the shared30-second native child contract")
                observed["private"] = private = Path(os.environ["GAME_BUILD_DIR"])
                observed["save"] = private / "save/parent-evidence.json"
                observed["backup"] = private / "save/parent-evidence.json.bak"
                observed["save"].write_bytes(b"unique zero-exit parent-rejected save")
                observed["backup"].write_bytes(b"unique zero-exit parent-rejected backup")
                output = marker + "\n"
                errors = "Python callback failed" if mode == "callback" else ""
                if mode == "missing-marker":
                    output = "child exited without the required completion marker\n"
                elif mode == "long-line":
                    output += "book08-native-" + "x" * 8192 + "\n"
                return output, errors

            diagnostics = io.StringIO()
            with patch.dict(globals(), {"ROOT": root}), patch.dict(
                os.environ, GAME_BUILD_DIR=str(build), GAME_BUILD_CONFIG=""
            ), patch.object(case, "runChild", side_effect=child) as runner, redirect_stderr(
                diagnostics
            ), redirect_stdout(
                io.StringIO()
            ):
                environment = {key: os.environ[key] for key in ("GAME_BUILD_DIR", "GAME_BUILD_CONFIG")}
                if mode == "accepted":
                    getattr(case, method_name)()
                else:
                    with self.assertRaises(AssertionError):
                        getattr(case, method_name)()
                self.assertEqual(environment, {key: os.environ[key] for key in environment})
            runner.assert_called_once()
            private = observed["private"]
            self.assertEqual(build.resolve(strict=True), private.parent)
            if mode == "accepted":
                self.assertFalse(private.exists(), "Only parent-accepted components may clean their fixture")
                self.assertEqual("", diagnostics.getvalue())
            else:
                self.assertTrue(private.is_dir(), "Parent-rejected zero-exit child must retain its owned fixture")
                self.assertEqual(b"unique zero-exit parent-rejected save", observed["save"].read_bytes())
                self.assertEqual(b"unique zero-exit parent-rejected backup", observed["backup"].read_bytes())
                self.assertIn(f"Retained failed BOOK08 native fixture: {private}\n", diagnostics.getvalue())
            self.assertEqual(
                original,
                {
                    path.relative_to(root): path.read_bytes()
                    for path in root.rglob("*")
                    if path.is_file() and not path.is_relative_to(private)
                },
            )

    def testBook08AllFiveParentCallbackRejectionsRetainOwnedFixtureAndSave(self):
        for method, marker in (
            ("testBook08NativeUseChangesOwnedBaseAndFreshCompositionOnce", "book08-native-use-once passed"),
            ("testBook08SpentStateSurvivesNativeSaveReload", "book08-native-spent-save-reload passed"),
            (
                "testBook08UnspentSubclassSurvivesNativeSaveReloadThenUses",
                "book08-native-unspent-save-reload-use passed",
            ),
            ("testBook08NativeUseBeforeHandInBlocksBookEntryAfterSave", "book08-native-useBeforeHandIn passed"),
            ("testBook08NativeHandInBeforeUsePreservesBookAndRewardAfterSave", "book08-native-handInBeforeUse passed"),
        ):
            with self.subTest(method=method):
                self.book08ParentAcceptanceFixture(method, marker, "callback")

    def testBook08ParentMarkerAndLineFailuresRetainButAcceptedResultCleans(self):
        for mode in ("missing-marker", "long-line", "accepted"):
            with self.subTest(mode=mode):
                self.book08ParentAcceptanceFixture(
                    "testBook08NativeUseBeforeHandInBlocksBookEntryAfterSave",
                    "book08-native-useBeforeHandIn passed",
                    mode,
                )

    def testBook08AllFiveCapturedProgramsKeepSavesUntilParentAcceptance(self):
        import io
        from contextlib import redirect_stdout

        for method, marker in (
            ("testBook08NativeUseChangesOwnedBaseAndFreshCompositionOnce", "book08-native-use-once passed"),
            ("testBook08SpentStateSurvivesNativeSaveReload", "book08-native-spent-save-reload passed"),
            (
                "testBook08UnspentSubclassSurvivesNativeSaveReloadThenUses",
                "book08-native-unspent-save-reload-use passed",
            ),
            ("testBook08NativeUseBeforeHandInBlocksBookEntryAfterSave", "book08-native-useBeforeHandIn passed"),
            ("testBook08NativeHandInBeforeUsePreservesBookAndRewardAfterSave", "book08-native-handInBeforeUse passed"),
        ):
            with self.subTest(method=method):
                case = CityNativeLoadingRuntimeTest(method)
                programs = []

                def capture(program, **kwargs):
                    programs.append((program, kwargs))
                    return marker, ""

                with patch.object(case, "runBook08Child", side_effect=capture), redirect_stdout(io.StringIO()):
                    getattr(case, method)()
                self.assertEqual(1, len(programs))
                program, kwargs = programs[0]
                tree = ast.parse(textwrap.dedent(program))
                calls = [ast.unparse(node.func) for node in ast.walk(tree) if isinstance(node, ast.Call)]
                self.assertTrue(any(call.endswith(".shutdown") for call in calls), "Retain native context shutdown")
                self.assertFalse(
                    any(call.endswith((".unlink", ".rmdir", ".rmtree")) for call in calls),
                    "Child saves must survive until parent acceptance and owned fixture cleanup",
                )
                self.assertEqual({"return_stderr": True, "expected_marker": marker}, kwargs)

    def testBook08RuntimeFixtureRetainsActualFailedSaveAndReportsOwnedPath(self):
        from contextlib import redirect_stderr
        import io
        import subprocess

        play_source = (Path(__file__).resolve().parents[1] / "play.py").read_text(encoding="utf8")
        for failure in (AssertionError("native child failed"), subprocess.TimeoutExpired(["synthetic-child"], 30)):
            with self.subTest(failure=type(failure).__name__), tempfile.TemporaryDirectory(
                prefix="nouraajd-book08-failed-source-"
            ) as temporary:
                root = Path(temporary).resolve(strict=True)
                build = root / "cmake-build-release"
                for directory in ("config", "maps/baldursGate", "plugins"):
                    (build / directory).mkdir(parents=True, exist_ok=True)
                (root / "play.py").write_text(
                    "raise AssertionError('discovery must never import play')\n" + play_source, encoding="utf8"
                )
                config = {
                    "cityClock": {
                        "properties": {
                            "plugin_cityPoisonSourceEnabled": False,
                            "plugin_cityBook08NativeConversionEnabled": False,
                        }
                    }
                }
                (build / "maps/baldursGate/config.json").write_text(json.dumps(config), encoding="utf8")
                (build / "_game.cpython-fixture.so").write_bytes(b"synthetic extension; never load")
                source_before = {
                    path.relative_to(root): path.read_bytes() for path in root.rglob("*") if path.is_file()
                }
                with patch.dict(os.environ, GAME_BUILD_DIR=str(build), GAME_BUILD_CONFIG=""):
                    environment_before = {key: os.environ.get(key) for key in ("GAME_BUILD_DIR", "GAME_BUILD_CONFIG")}
                    diagnostics = io.StringIO()
                    with redirect_stderr(diagnostics), self.assertRaises(type(failure)) as caught:
                        with book08RuntimeFixture(root) as private:
                            failed_save = private / "save/failed-book-order.json"
                            failed_backup = private / "save/failed-book-order.json.bak"
                            failed_save.write_bytes(b'{"failedState":"unique-native-save"}')
                            failed_backup.write_bytes(b"unique-before-save-backup")
                            raise failure
                    self.assertIs(failure, caught.exception)
                    self.assertEqual(environment_before, {key: os.environ.get(key) for key in environment_before})
                self.assertEqual(build.resolve(strict=True), private.parent)
                self.assertTrue(private.is_dir(), "A failed native child must retain its unique fixture and save")
                self.assertFalse(private.is_symlink())
                self.assertEqual(private.resolve(strict=True), private)
                self.assertEqual(b'{"failedState":"unique-native-save"}', failed_save.read_bytes())
                self.assertEqual(b"unique-before-save-backup", failed_backup.read_bytes())
                self.assertIn(f"Retained failed BOOK08 native fixture: {private}\n", diagnostics.getvalue())
                self.assertEqual(
                    source_before,
                    {
                        path.relative_to(root): path.read_bytes()
                        for path in root.rglob("*")
                        if path.is_file() and not path.is_relative_to(private)
                    },
                )

    def testBook08RuntimeFixtureRejectsAnUnownedDirectoryBeforeCopyOrCleanup(self):
        play_source = (Path(__file__).resolve().parents[1] / "play.py").read_text(encoding="utf8")
        with tempfile.TemporaryDirectory(prefix="nouraajd-book08-owned-source-") as temporary:
            root = Path(temporary).resolve(strict=True)
            build = root / "cmake-build-release"
            for directory in ("config", "maps/baldursGate", "plugins"):
                (build / directory).mkdir(parents=True, exist_ok=True)
            (root / "play.py").write_text(play_source, encoding="utf8")
            config = {
                "cityClock": {
                    "properties": {
                        "plugin_cityPoisonSourceEnabled": False,
                        "plugin_cityBook08NativeConversionEnabled": False,
                    }
                }
            }
            (build / "maps/baldursGate/config.json").write_text(json.dumps(config), encoding="utf8")
            (build / "_game.cpython-fixture.so").write_bytes(b"synthetic extension; never load")
            unrelated = root / "unrelated-owned-test-fixture"
            unrelated.mkdir()
            marker = unrelated / "preserve.txt"
            marker.write_bytes(b"unrelated disposable test marker")
            before = {path.relative_to(root): path.read_bytes() for path in root.rglob("*") if path.is_file()}
            with patch.dict(os.environ, GAME_BUILD_DIR=str(build), GAME_BUILD_CONFIG=""), patch.object(
                tempfile, "mkdtemp", return_value=str(unrelated)
            ):
                with self.assertRaisesRegex(AssertionError, "original owned directory"):
                    with book08RuntimeFixture(root):
                        pass
            self.assertEqual(
                before, {path.relative_to(root): path.read_bytes() for path in root.rglob("*") if path.is_file()}
            )

    def book08NativeOrderProgram(self, method_name, order):
        self.assertTrue(hasattr(CityNativeLoadingRuntimeTest, method_name), "Native order coverage must be registered")
        case = CityNativeLoadingRuntimeTest(method_name)
        programs = []

        def capture(program, **kwargs):
            programs.append((program, kwargs))
            return "book08-native-" + order + " passed", ""

        with patch.object(case, "runBook08Child", side_effect=capture), patch("builtins.print"):
            getattr(case, method_name)()
        self.assertEqual(1, len(programs), "Each component case retains one bounded native child")
        program, kwargs = programs[0]
        self.assertEqual(
            {"return_stderr": True, "expected_marker": "book08-native-" + order + " passed"},
            kwargs,
            "Preserve the shared30-second child deadline and validate inside the fixture",
        )
        tree = ast.parse(program)
        self.assertIsInstance(tree.body[0], ast.Assign)
        self.assertEqual(order, ast.literal_eval(tree.body[0].value))
        return program, tree

    def testBook08NativeHandInOrdersKeepActualNativeUseTransfersAndSaveBoundaries(self):
        for method, order in (
            ("testBook08NativeUseBeforeHandInBlocksBookEntryAfterSave", "useBeforeHandIn"),
            ("testBook08NativeHandInBeforeUsePreservesBookAndRewardAfterSave", "handInBeforeUse"),
        ):
            with self.subTest(order=order):
                program, tree = self.book08NativeOrderProgram(method, order)
                calls = {ast.unparse(node.func) for node in ast.walk(tree) if isinstance(node, ast.Call)}
                self.assertTrue(
                    {
                        "owner.useItem",
                        "clock.poisonChooseEdge",
                        "clock.poisonBeginDialogue",
                        "clock.poisonCreateSourceActor",
                        "game.CMapLoader.saveWithResult",
                        "game.CGameLoader.loadSavedGame",
                    }
                    <= calls
                )
                self.assertIn("for edge in (2, 4, 9)", program)
                self.assertIn("for edge in (14, 19)", program)
                self.assertIn("assert inventory(player)[book_name] is book", program)
                self.assertIn("assert inventory(priest)[book_name] is book", program)
                self.assertIn("assert saved_book is not book", program)
                self.assertIn("notOwnedUseMustFail(saved_player, saved_book)", program)
                self.assertNotIn("book.onUse(", program, "Use the actual native event dispatcher")

    def testBook08NativeHandInOrdersKeepPrivateEnablementAndPositiveMcpParityHolds(self):
        for method, order in (
            ("testBook08NativeUseBeforeHandInBlocksBookEntryAfterSave", "useBeforeHandIn"),
            ("testBook08NativeHandInBeforeUsePreservesBookAndRewardAfterSave", "handInBeforeUse"),
        ):
            with self.subTest(order=order):
                program, tree = self.book08NativeOrderProgram(method, order)
                self.assertIn("if not __debug__", program)
                self.assertIn("config_path.resolve(strict=True)", program)
                self.assertIn("'publicMcp': False", program)
                self.assertIn("'originalParity': False", program)
                self.assertIn("receipt_key not in", program)
                self.assertIn("assert resources(player) == resources_before", program)
                self.assertIn("noHandInEntry(saved_clock, saved_priest)", program)
                for node in ast.walk(tree):
                    if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                        continue
                    if node.func.attr == "setBoolProperty" and node.args and isinstance(node.args[0], ast.Constant):
                        self.assertNotIn(
                            node.args[0].value,
                            {"plugin_cityPoisonSourceEnabled", "plugin_cityBook08NativeConversionEnabled"},
                        )

    def program(self, method_name, marker):
        case = CityNativeLoadingRuntimeTest(method_name)
        programs = []
        with patch.object(
            case, "runChild", side_effect=lambda program, **kwargs: programs.append((program, kwargs)) or marker
        ):
            getattr(case, method_name)()
        self.assertEqual(1, len(programs))
        program, kwargs = programs[0]
        ast.parse(textwrap.dedent(program))
        expected = (
            {"timeout_seconds": 30, "timeout_observation_seconds": 30}
            if method_name == ("testCityStructuredMetadataAndOwnedItemsSurviveSaveReload")
            else {}
        )
        self.assertEqual(expected, kwargs, "Keep acceptance 30 seconds; observation must remain diagnostic only")
        return program

    def testCityQuestHintFallbackNeverReadsItsReflectedVirtualProperty(self):
        from pathlib import Path

        source = (Path(__file__).resolve().parents[1] / "res/maps/baldursGate/script.py").read_text(encoding="utf8")
        load = next(
            node for node in ast.parse(source).body if isinstance(node, ast.FunctionDef) and node.name == "load"
        )
        quest = next(node for node in load.body if isinstance(node, ast.ClassDef) and node.name == "BaldursGateQuest")
        hint = next(node for node in quest.body if isinstance(node, ast.FunctionDef) and node.name == "getHint")
        finale = next(node for node in load.body if isinstance(node, ast.FunctionDef) and node.name == "finaleJournal")
        state = {}
        lookups = []

        def presentation(key):
            lookups.append(key)
            return state.get("source")

        namespace = {"clock": lambda _quest: SimpleNamespace(poisonQuestPresentation=presentation)}
        exec(compile(ast.Module(body=[finale, hint], type_ignores=[]), "<actual-city-quest-hint>", "exec"), namespace)

        class ReflectedQuest:
            def __init__(self, values):
                self.values, self.reads = values, []

            def getStringProperty(self, name):
                self.reads.append(name)
                if name == "hint":
                    raise AssertionError("CQuest.hint reflects virtual getHint and must not be its backing field")
                return self.values.get(name, "")

        for source_row, custom, expected in (
            (None, "", "Follow the named people, source items and city journal."),
            (None, "Authored contact.", "Authored contact."),
            ({"hint": "Heard clue."}, "Other text.", "Heard clue."),
            ({"hint": ""}, "Authored contact.", "Authored contact."),
        ):
            with self.subTest(source_row=source_row, custom=custom):
                lookups.clear()
                state["source"] = source_row
                candidate = ReflectedQuest({"questKey": "quinnDagger", "hintText": custom})
                self.assertEqual(expected, namespace["getHint"](candidate))
                self.assertEqual(
                    ["questKey"] + ([] if source_row and source_row.get("hint") else ["hintText"]), candidate.reads
                )
                self.assertEqual(["quinnDagger"], lookups)

        def completed(flag):
            self.assertEqual("plugin_cityFlag_cityCompleted", flag)
            return state["completed"]

        def region(key):
            self.assertEqual("activeSimulationRegion", key)
            self.assertFalse(state["completed"])
            return state["area"]

        namespace["world"] = lambda _quest: SimpleNamespace(getBoolProperty=completed, getStringProperty=region)
        for finished, area, expected in (
            (False, "AR0800", "The Thieves' Guild has a passage into the maze."),
            (False, "AR0125", "Look for Sarevok in the northern part of the temple."),
            (True, "AR0125", "The city is safe from Sarevok."),
        ):
            with self.subTest(finished=finished, area=area):
                lookups.clear()
                state["area"] = area
                state["completed"] = finished
                candidate = ReflectedQuest({"questKey": "sarevokFinale", "hintText": "Stale hint."})
                self.assertEqual(expected, namespace["getHint"](candidate))
                self.assertEqual(["questKey"], candidate.reads)
                self.assertEqual([], lookups)

    def testChildCanReturnDiagnosticStderrWithoutChangingItsDefaultResultOrDeadline(self):
        import subprocess

        case = CityNativeLoadingRuntimeTest("testCityStructuredMetadataAndOwnedItemsSurviveSaveReload")
        completed = subprocess.CompletedProcess(["python", "-c", "pass"], 0, "child stdout", "child diagnostics")
        with patch("tests.test_python_callback_lifecycle.subprocess.run", return_value=completed) as run:
            self.assertEqual("child stdout", case.runChild("pass"))
            self.assertEqual(("child stdout", "child diagnostics"), case.runChild("pass", return_stderr=True))
        self.assertEqual([30, 30], [call.kwargs["timeout"] for call in run.call_args_list])
        self.assertTrue(all(call.kwargs["capture_output"] for call in run.call_args_list))

    def testSaveDiagnosticsAreOptInAndBracketExistingSaveStagesWithoutExtraGraphWork(self):
        from pathlib import Path

        source = (Path(__file__).resolve().parents[1] / "src/core/CLoader.cpp").read_text(encoding="utf-8")
        self.assertIn("class SaveStageDiagnostics", source)
        helper = source.split("class SaveStageDiagnostics", 1)[1].split("build_save_envelope", 1)[0]
        self.assertIn('std::getenv("GAME_SAVE_STAGE_DIAGNOSTICS")', helper)
        self.assertIn("if (!enabled)", helper)
        self.assertIn("noexcept", helper)
        self.assertIn("std::fprintf(stderr", helper)
        self.assertIn("std::fflush(stderr)", helper)
        for forbidden in ("getTiles(", "getObjects(", "serializeExpected(", "to_string(", "map->", "slot"):
            self.assertNotIn(forbidden, helper)
        build = source.split("build_save_envelope(", 1)[1].split("void apply_authored_map_metadata", 1)[0]
        self.assertEqual(1, build.count("CSerialization::serializeExpected("))
        for before, operation, after in (
            ('mark("journal.begin")', "player->captureQuestJournal()", 'mark("journal.end")'),
            ('mark("graph.begin")', "CSerialization::serializeExpected(", "diagnostics.graphFinished(*snapshot)"),
            ('mark("envelope.begin")', "CSaveFormat::buildEnvelope(", 'mark("envelope.end"'),
        ):
            self.assertLess(build.index(before), build.index(operation))
            self.assertLess(build.index(operation), build.index(after))
        save = source.split("bool CMapLoader::saveWithResult(", 1)[1].split("void CMapLoader::handleTileLayer", 1)[0]
        self.assertEqual(1, save.count("CJsonUtil::to_string("))
        self.assertEqual(1, save.count("resources->save("))
        self.assertLess(save.index('mark("json.begin")'), save.index("CJsonUtil::to_string("))
        self.assertLess(save.index("CJsonUtil::to_string("), save.index('mark("json.end"'))
        self.assertLess(save.index('mark("write.begin"'), save.index("resources->save("))
        self.assertLess(save.index("resources->save("), save.index('mark("write.end"'))
        program = self.program(
            "testCityStructuredMetadataAndOwnedItemsSurviveSaveReload",
            "native city metadata and item ownership survived save reload",
        )
        self.assertIn("os.environ['GAME_SAVE_STAGE_DIAGNOSTICS'] = '1'", program)

    def testScopedSaveConfigBorrowsThePrivateParsedSnapshotAndRetainsRollbackGuards(self):
        from pathlib import Path

        root = Path(__file__).resolve().parents[1]
        loader = (root / "src/core/CLoader.cpp").read_text(encoding="utf-8")
        scoped = loader.split("class CScopedObjectConfig {", 1)[1].split("bool rehydrate_loaded_map(", 1)[0]
        constructor = scoped.split("~CScopedObjectConfig()", 1)[0]
        self.assertIn("std::shared_ptr<const json> value)", constructor)
        self.assertIn("this->handler->registerConfig(this->name, std::move(value));", constructor)
        for forbidden in ("make_shared", "const_pointer_cast", "shared_ptr<json> value"):
            self.assertNotIn(forbidden, constructor)
        self.assertIn("handler->getConfig(name) != installed", scoped)
        self.assertIn("handler->registerConfig(name, previous);", scoped)
        self.assertIn("handler->unregisterConfig(name);", scoped)
        self.assertIn("CScopedObjectConfig scopedSaveConfig(handler, saveConfigKey, saveDocument.snapshot);", loader)
        handler = (root / "src/handler/CObjectHandler.cpp").read_text(encoding="utf-8")
        mutable = handler.split(
            "void CObjectHandler::registerConfig(const std::string &name, std::shared_ptr<json> value)", 1
        )
        self.assertEqual(2, len(mutable))
        self.assertIn("std::make_shared<const json>(*value)", mutable[1].split("\n}", 1)[0])
        immutable = handler.split(
            "void CObjectHandler::registerConfig(const std::string &name, std::shared_ptr<const json> value)", 1
        )[1].split("\n}", 1)[0]
        self.assertIn("objectConfig.insert_or_assign(name, std::move(value));", immutable)
        self.assertNotIn("make_shared", immutable)
        codec = (root / "src/core/CSaveFormat.cpp").read_text(encoding="utf-8")
        self.assertIn('CJsonUtil::alias(document, (*document)["snapshot"])', codec)
        legacy = codec.split("migrateLegacySchema(", 1)[1].split("\n}", 1)[0]
        self.assertIn("std::make_shared<json>(*source.snapshot)", legacy)

    def testDeferredDiagnosticProbeUsesRealSavesAndKeepsTheExistingChildDeadline(self):
        from pathlib import Path

        tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
        method = next(
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef)
            and node.name == "testNativeSaveDiagnosticsAreSilentByDefaultAndPreserveTheSavedDocument"
        )
        call = next(
            node
            for node in ast.walk(method)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "runChild"
        )
        self.assertEqual(
            {"return_stderr": True}, {keyword.arg: ast.literal_eval(keyword.value) for keyword in call.keywords}
        )
        program = ast.literal_eval(call.args[0])
        child = ast.parse(textwrap.dedent(program))
        operations = [ast.unparse(node.func) for node in ast.walk(child) if isinstance(node, ast.Call)]
        self.assertEqual(2, operations.count("game.CMapLoader.saveWithResult"))
        self.assertIn("os.environ.pop('GAME_SAVE_STAGE_DIAGNOSTICS', None)", program)
        self.assertIn("os.environ['GAME_SAVE_STAGE_DIAGNOSTICS'] = '1'", program)
        self.assertIn("assert documents[0] == documents[1]", program)
        self.assertIn("if completed:", program)

    def testConstructionProbeChecksActualInitializedItemsAndTextMetadata(self):
        program = self.program(
            "testCityLoadsNativePlacedAndDeferredActorsWithBlockedLayerFallback",
            "native city construction and five-level blocked fallback verified",
        )
        self.assertIn("assert marek.getStringProperty('sourceInventory')", program)
        self.assertIn("marek.getBoolProperty('plugin_cityInventoryInitialized')", program)
        self.assertIn("*marek.getItems(), *marek.getEquipped().values()", program)
        self.assertIn("clock.getStringProperty('questDefinitions')", program)
        self.assertIn("clone = marek.clone()", program)

    def testFallbackCoordinatesUseTheExposedNativeTileProperties(self):
        program = self.program(
            "testCityLoadsNativePlacedAndDeferredActorsWithBlockedLayerFallback",
            "native city construction and five-level blocked fallback verified",
        )
        fallback = next(
            node
            for node in ast.walk(ast.parse(textwrap.dedent(program)))
            if isinstance(node, ast.For) and isinstance(node.target, ast.Name) and node.target.id == "level"
        )
        compiled = compile(ast.Module(body=[fallback], type_ignores=[]), "<actual-city-fallback-probe>", "exec")

        class NativeTile:
            __slots__ = ("properties",)

            def __init__(self, coords, corrupt):
                x, y, z = coords
                self.properties = dict(posx=x, posy=y, posz=z + int(corrupt))

            def getNumericProperty(self, name):
                return self.properties[name]

            def getTypeId(self):
                return "cityWallTile"

        class NativeWorld:
            def __init__(self, corrupt):
                self.corrupt = corrupt
                self.checked = []

            def getTile(self, x, y, z):
                return NativeTile((x, y, z), self.corrupt)

            def canStep(self, coords):
                self.checked.append(coords)
                return False

        namespace = {"game": SimpleNamespace(Coords=lambda x, y, z: (x, y, z))}
        world = NativeWorld(False)
        exec(compiled, {**namespace, "world": world})
        self.assertEqual(
            [(x, y, level) for level in range(5) for x, y in ((223, 191), (-1, 0), (224, 192))], world.checked
        )
        with self.assertRaises(AssertionError):
            exec(compiled, {**namespace, "world": NativeWorld(True)})

    def testChildTimeoutPreservesTheSameExceptionAndBoundedPartialOutput(self):
        import subprocess

        case = CityNativeLoadingRuntimeTest("testCityStructuredMetadataAndOwnedItemsSurviveSaveReload")
        for output, errors, expected in (
            (b"discarded-prefix" + b"x" * 9000 + b"city-metadata-phase saved", b"y" * 9000 + b"stderr-latest", "saved"),
            ("city-metadata-phase restore", "stderr-text", "restore"),
            (None, None, "unavailable"),
        ):
            timeout = subprocess.TimeoutExpired(["python", "-c", "native-child"], 30, output=output, stderr=errors)
            with self.subTest(output_type=type(output).__name__):
                with patch("tests.test_python_callback_lifecycle.subprocess.run", side_effect=timeout) as run:
                    with self.assertRaises(subprocess.TimeoutExpired) as caught:
                        case.runChild("pass")
                self.assertIs(timeout, caught.exception)
                self.assertEqual(30, run.call_args.kwargs["timeout"])
                notes = "\n".join(getattr(timeout, "__notes__", ()))
                self.assertIn("stdout tail", notes)
                self.assertIn("stderr tail", notes)
                self.assertIn(expected, notes)
                if errors is not None:
                    decoded_errors = errors.decode("utf-8", errors="replace") if isinstance(errors, bytes) else errors
                    self.assertIn(decoded_errors[-4096:], notes)
                self.assertNotIn("discarded-prefix", notes)
                self.assertLessEqual(len(notes), 8400)
                self.assertIs(output, timeout.stdout)
                self.assertIs(errors, timeout.stderr)

    def testPostDeadlineObservationNeverAcceptsALateSuccessfulChild(self):
        import subprocess
        from unittest.mock import Mock

        deadline = subprocess.TimeoutExpired(["native-child"], 30, output=b"deadline stdout", stderr=b"deadline stderr")
        process = Mock(returncode=None)

        def communicate(**kwargs):
            if process.communicate.call_count == 1:
                raise deadline
            process.returncode = 0
            return "city-metadata-phase finished", "observed stderr"

        process.communicate.side_effect = communicate
        process.poll.side_effect = lambda: process.returncode
        case = CityNativeLoadingRuntimeTest("testCityStructuredMetadataAndOwnedItemsSurviveSaveReload")
        with patch("tests.test_python_callback_lifecycle.subprocess.Popen", return_value=process) as start:
            with self.assertRaises(subprocess.TimeoutExpired) as caught:
                case.runChild("pass", timeout_seconds=30, timeout_observation_seconds=30)
        self.assertIs(deadline, caught.exception)
        self.assertEqual(
            [{"timeout": 30}, {"timeout": 30}], [call.kwargs for call in process.communicate.call_args_list]
        )
        process.kill.assert_not_called()
        notes = "\n".join(deadline.__notes__)
        self.assertIn("completed returncode=0", notes)
        self.assertIn("city-metadata-phase finished", notes)
        self.assertEqual(b"deadline stdout", deadline.stdout)
        self.assertEqual(b"deadline stderr", deadline.stderr)
        self.assertEqual("dummy", start.call_args.kwargs["env"]["SDL_VIDEO_DRIVER"])
        self.assertEqual("software", start.call_args.kwargs["env"]["SDL_RENDER_DRIVER"])

    def testObservationBeforeDeadlineKeepsSuccessAndMissingNativeBehavior(self):
        from unittest.mock import Mock

        for returncode in (0, 77, 1):
            with self.subTest(returncode=returncode):
                process = Mock(returncode=returncode)
                process.communicate.return_value = ("stdout", "stderr")
                process.poll.return_value = returncode
                case = CityNativeLoadingRuntimeTest("testCityStructuredMetadataAndOwnedItemsSurviveSaveReload")
                with patch("tests.test_python_callback_lifecycle.subprocess.Popen", return_value=process):
                    if returncode == 0:
                        self.assertEqual(
                            ("stdout", "stderr"),
                            case.runChild("pass", return_stderr=True, timeout_observation_seconds=30),
                        )
                    else:
                        with self.assertRaises(unittest.SkipTest if returncode == 77 else AssertionError):
                            case.runChild("pass", timeout_observation_seconds=30)
                process.communicate.assert_called_once_with(timeout=30)
                process.kill.assert_not_called()

    def testObservationDeadlineOrFailureKillsDrainsAndKeepsOriginalTimeout(self):
        import subprocess
        from unittest.mock import Mock

        for observation_error in (subprocess.TimeoutExpired(["native-child"], 30), OSError("observer failed")):
            with self.subTest(error=type(observation_error).__name__):
                deadline = subprocess.TimeoutExpired(["native-child"], 30, output=b"original", stderr=b"original-error")
                process = Mock(returncode=None)
                process.communicate.side_effect = [
                    deadline,
                    observation_error,
                    ("x" * 9000 + "drained stdout", "y" * 9000 + "drained stderr"),
                ]
                process.poll.side_effect = lambda: process.returncode
                process.kill.side_effect = lambda: setattr(process, "returncode", -9)
                case = CityNativeLoadingRuntimeTest("testCityStructuredMetadataAndOwnedItemsSurviveSaveReload")
                with patch("tests.test_python_callback_lifecycle.subprocess.Popen", return_value=process):
                    with self.assertRaises(subprocess.TimeoutExpired) as caught:
                        case.runChild("pass", timeout_observation_seconds=30)
                self.assertIs(deadline, caught.exception)
                process.kill.assert_called_once_with()
                self.assertEqual(
                    [{"timeout": 30}, {"timeout": 30}, {"timeout": 5}],
                    [call.kwargs for call in process.communicate.call_args_list],
                )
                notes = "\n".join(deadline.__notes__)
                self.assertIn("drained stdout", notes)
                self.assertIn("drained stderr", notes)
                self.assertLess(len(notes), 17000)
                self.assertEqual(b"original", deadline.stdout)
                self.assertEqual(b"original-error", deadline.stderr)

    def testObservationStalledDrainDefersReaderPipesAndKeepsAcceptanceTimeout(self):
        import subprocess
        from unittest.mock import Mock

        for drain_error in (subprocess.TimeoutExpired(["child"], 5, output=b"latest stdout"), OSError("drain failed")):
            with self.subTest(error=type(drain_error).__name__):
                deadline = subprocess.TimeoutExpired(["child"], 30, output=b"original", stderr=b"original stderr")
                process = Mock(returncode=None)
                process.communicate.side_effect = [deadline, subprocess.TimeoutExpired(["child"], 30), drain_error]
                process.poll.return_value = None
                pipes = [SimpleNamespace(buffer=SimpleNamespace(raw=Mock()), close=Mock()) for _ in range(2)]
                process.stdout, process.stderr = pipes
                case = CityNativeLoadingRuntimeTest("testCityStructuredMetadataAndOwnedItemsSurviveSaveReload")
                with patch("tests.test_python_callback_lifecycle.subprocess.Popen", return_value=process):
                    with self.assertRaises(subprocess.TimeoutExpired) as caught:
                        case.runChild("pass", timeout_observation_seconds=30)
                self.assertIs(deadline, caught.exception)
                self.assertEqual(30, deadline.timeout)
                self.assertEqual(b"original", deadline.stdout)
                self.assertEqual(
                    [{"timeout": 30}, {"timeout": 30}, {"timeout": 5}],
                    [call.kwargs for call in process.communicate.call_args_list],
                )
                process.kill.assert_called_once_with()
                for pipe in pipes:
                    pipe.buffer.raw.close.assert_not_called()
                    pipe.close.assert_not_called()
                notes = "\n".join(deadline.__notes__)
                self.assertIn("max 5 seconds", notes)
                self.assertIn("cleanupIncomplete pipesPending=reader-owned", notes)
                self.assertIn(
                    (
                        "drainDeadlineExceeded"
                        if isinstance(drain_error, subprocess.TimeoutExpired)
                        else "drainError=OSError"
                    ),
                    notes,
                )

    def testObservationKillPollAndPipeOwnershipErrorsCannotMaskOriginalTimeout(self):
        import subprocess
        from unittest.mock import Mock

        for scenario in ("kill-error", "already-exited-race", "poll-error", "pipe-owner-poison"):
            with self.subTest(scenario=scenario):
                deadline = subprocess.TimeoutExpired(["child"], 30, output=b"original", stderr=b"original stderr")
                process = Mock(returncode=None)
                process.poll.side_effect = OSError("poll failed") if scenario == "poll-error" else lambda: None
                process.kill.side_effect = (
                    ProcessLookupError("already exited")
                    if scenario == "already-exited-race"
                    else PermissionError("kill failed") if scenario == "kill-error" else None
                )
                drain = ("late stdout", "late stderr") if scenario == "already-exited-race" else OSError("drain failed")
                process.communicate.side_effect = [deadline, subprocess.TimeoutExpired(["child"], 30), drain]
                pipes = [
                    SimpleNamespace(
                        close=Mock(side_effect=OSError("close failed") if scenario == "pipe-owner-poison" else None)
                    )
                    for _ in range(2)
                ]
                process.stdout, process.stderr = pipes
                case = CityNativeLoadingRuntimeTest("testCityStructuredMetadataAndOwnedItemsSurviveSaveReload")
                with patch("tests.test_python_callback_lifecycle.subprocess.Popen", return_value=process):
                    with self.assertRaises(subprocess.TimeoutExpired) as caught:
                        case.runChild("pass", timeout_observation_seconds=30)
                self.assertIs(deadline, caught.exception)
                self.assertEqual(
                    [{"timeout": 30}, {"timeout": 30}, {"timeout": 5}],
                    [call.kwargs for call in process.communicate.call_args_list],
                )
                process.kill.assert_called_once_with()
                notes = "\n".join(deadline.__notes__)
                expected = {
                    "kill-error": "killError=PermissionError",
                    "already-exited-race": "killError=ProcessLookupError",
                    "poll-error": "pollError=OSError",
                    "pipe-owner-poison": "cleanupIncomplete pipesPending=reader-owned",
                }[scenario]
                self.assertIn(expected, notes)
                if scenario != "already-exited-race":
                    for pipe in pipes:
                        pipe.close.assert_not_called()

    def testObservationFailedDrainNeverAccessesThrowingOrBlockingPipeClose(self):
        import subprocess
        from unittest.mock import Mock

        for failure_kind in ("throwing-close", "blocking-close"):
            with self.subTest(failure_kind=failure_kind):
                accesses = []

                class ReaderOwnedRaw:
                    @property
                    def close(self):
                        accesses.append(failure_kind)
                        raise AssertionError("A live reader close must not be accessed")

                raw = ReaderOwnedRaw()
                pipes = [SimpleNamespace(buffer=SimpleNamespace(raw=raw), close=Mock()) for _ in range(2)]
                deadline = subprocess.TimeoutExpired(["child"], 30, output=b"original")
                process = Mock(returncode=None)
                process.stdout, process.stderr = pipes
                process.poll.return_value = None
                process.communicate.side_effect = [
                    deadline,
                    subprocess.TimeoutExpired(["child"], 30),
                    subprocess.TimeoutExpired(["child"], 5),
                ]
                case = CityNativeLoadingRuntimeTest("testCityStructuredMetadataAndOwnedItemsSurviveSaveReload")
                with patch("tests.test_python_callback_lifecycle.subprocess.Popen", return_value=process):
                    with self.assertRaises(subprocess.TimeoutExpired) as caught:
                        case.runChild("pass", timeout_observation_seconds=30)
                self.assertIs(deadline, caught.exception)
                self.assertEqual([], accesses)
                for pipe in pipes:
                    pipe.close.assert_not_called()
                self.assertIn("cleanupIncomplete pipesPending=reader-owned", "\n".join(deadline.__notes__))

    def testObservationFirstCommunicationErrorAlsoUsesOneBoundedCleanup(self):
        from unittest.mock import Mock

        original = OSError("initial communication failed")
        process = Mock(returncode=None)
        process.poll.return_value = None
        process.kill.side_effect = PermissionError("kill failed")
        process.communicate.side_effect = [original, OSError("drain failed")]
        process.stdout, process.stderr = SimpleNamespace(close=Mock()), SimpleNamespace(close=Mock())
        case = CityNativeLoadingRuntimeTest("testCityStructuredMetadataAndOwnedItemsSurviveSaveReload")
        with patch("tests.test_python_callback_lifecycle.subprocess.Popen", return_value=process):
            with self.assertRaises(OSError) as caught:
                case.runChild("pass", timeout_observation_seconds=30)
        self.assertIs(original, caught.exception)
        self.assertEqual(
            [{"timeout": 30}, {"timeout": 5}], [call.kwargs for call in process.communicate.call_args_list]
        )
        process.kill.assert_called_once_with()
        process.stdout.close.assert_not_called()
        process.stderr.close.assert_not_called()

    def testObservationIsBoundedAndOnlyTheMetadataProbeOptsIn(self):
        from pathlib import Path
        import subprocess
        from unittest.mock import Mock

        case = CityNativeLoadingRuntimeTest("testCityStructuredMetadataAndOwnedItemsSurviveSaveReload")
        for value in (True, 30.0, -1, 31, 60):
            with self.subTest(value=value):
                with patch("tests.test_python_callback_lifecycle.subprocess.Popen") as start:
                    with self.assertRaises(ValueError):
                        case.runChild("pass", timeout_observation_seconds=value)
                start.assert_not_called()
        with self.assertRaises(ValueError):
            case.runChild("pass", timeout_seconds=60, timeout_observation_seconds=30)
        tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
        opted = []
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name == "CityNativeLoadingRuntimeTest":
                for method in node.body:
                    for call in ast.walk(method):
                        if (
                            isinstance(call, ast.Call)
                            and isinstance(call.func, ast.Attribute)
                            and call.func.attr == "runChild"
                        ):
                            self.assertTrue(all(keyword.arg is not None for keyword in call.keywords))
                            keywords = {
                                keyword.arg: ast.literal_eval(keyword.value)
                                for keyword in call.keywords
                                if keyword.arg in {"timeout_seconds", "timeout_observation_seconds"}
                            }
                            if "timeout_observation_seconds" in keywords:
                                opted.append((method.name, keywords))
        self.assertEqual(
            [
                (
                    "testCityStructuredMetadataAndOwnedItemsSurviveSaveReload",
                    {"timeout_seconds": 30, "timeout_observation_seconds": 30},
                )
            ],
            opted,
        )

    def testSaveProbeHasFlushedElapsedBreadcrumbsAroundNativePersistence(self):
        from unittest.mock import Mock

        program = self.program(
            "testCityStructuredMetadataAndOwnedItemsSurviveSaveReload",
            "native city metadata and item ownership survived save reload",
        )
        tree = ast.parse(textwrap.dedent(program))
        phase = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "phase")
        output = Mock()
        namespace = {"print": output, "started": 100.0, "time": SimpleNamespace(monotonic=lambda: 100.125)}
        exec(compile(ast.Module(body=[phase], type_ignores=[]), "<actual-city-phase-breadcrumb>", "exec"), namespace)
        namespace["phase"]("save")
        output.assert_called_once_with("city-metadata-phase", "save", "elapsedSeconds=0.125", flush=True)
        for before, operation, after in (
            ("startMap", "game.CGameLoader.startGameWithPlayer", "mapReady"),
            ("save", "assert game.CMapLoader.saveWithResult(world, slot)", "saved"),
            ("loadSavedGame", "game.CGameLoader.loadSavedGame(restored, slot)", "savedMapLoaded"),
            ("savedMapLoaded", "saved_world = restored.getMap()", "verified"),
        ):
            with self.subTest(phase=before):
                self.assertLess(program.index("phase('" + before + "')"), program.index(operation))
                self.assertLess(program.index(operation), program.index("phase('" + after + "')"))

    def testSaveProbeUsesNativePersistenceAndPreservesFailedDiagnostics(self):
        program = self.program(
            "testCityStructuredMetadataAndOwnedItemsSurviveSaveReload",
            "native city metadata and item ownership survived save reload",
        )
        self.assertIn("assert game.CMapLoader.saveWithResult(world, slot)", program)
        self.assertIn("game.CGameLoader.loadSavedGame(restored, slot)", program)
        self.assertIn("assert snapshot(saved_actor) == before", program)
        self.assertIn("if completed:", program)

    def testBook08RuntimeFixtureIsPrivateForLinuxAndWindowsResourceLayouts(self):
        import json
        import os
        from pathlib import Path
        import tempfile

        helper = globals().get("book08RuntimeFixture")
        self.assertTrue(callable(helper), "A self-contained native BOOK08 fixture helper is required")
        play_source = (Path(__file__).resolve().parents[1] / "play.py").read_text(encoding="utf8")
        for layout in ("linux", "windows-release", "windows-native-root"):
            with self.subTest(layout=layout), tempfile.TemporaryDirectory(
                prefix="nouraajd-book08-source-"
            ) as temporary:
                root = Path(temporary)
                build = root / "cmake-build-release"
                native = build / "Release" if layout != "linux" else build
                native.mkdir(parents=True)
                for directory in ("config", "maps/baldursGate", "plugins"):
                    (build / directory).mkdir(parents=True, exist_ok=True)
                # This source must be parsed, never imported or bootstrapped in a source test.
                (root / "play.py").write_text(
                    "raise AssertionError('play must not execute during fixture discovery')\n" + play_source,
                    encoding="utf8",
                )
                source_config = {
                    "cityClock": {
                        "class": "Clock",
                        "properties": {
                            "plugin_cityPoisonSourceEnabled": False,
                            "unrelated": {"sourceIds": ["CHANTH", "BOOK08"], "value": 17},
                        },
                    },
                    "other": {"class": "CItem", "properties": {"nested": [0, False, "preserve"]}},
                }
                if layout == "linux":
                    source_config["cityClock"]["properties"]["plugin_cityBook08NativeConversionEnabled"] = False
                config_path = build / "maps/baldursGate/config.json"
                config_path.write_text(json.dumps(source_config, indent=2), encoding="utf8")
                (build / "config/native-fixture.json").write_text('{"keep": 7}', encoding="utf8")
                (build / "maps/baldursGate/script.py").write_text(
                    "raise AssertionError('not executed')\n", encoding="utf8"
                )
                (build / "plugins/native_fixture.py").write_text(
                    "raise AssertionError('not executed')\n", encoding="utf8"
                )
                (build / "game.py").write_text("raise AssertionError('game must not be imported')\n", encoding="utf8")
                graphics = ("images/panel.png", "fonts/layout.ttf", "maps/baldursGate/images/tiles/road.png")
                for name in graphics:
                    (build / name).parent.mkdir(parents=True, exist_ok=True)
                    (build / name).write_bytes(b"unused by the headless child")
                extension = "_game.cp312-win_amd64.pyd" if layout != "linux" else "_game.cpython-test.so"
                shared_core = "game_core.dll" if layout != "linux" else "libgame_core.so"
                shared_dependency = "SDL3.dll" if layout != "linux" else "libSDL3.so"
                (native / extension).write_bytes(b"synthetic extension; never load")
                (native / shared_core).write_bytes(b"synthetic core; never load")
                (build / shared_dependency).write_bytes(b"synthetic dependency; never load")
                before = {
                    path.relative_to(root).as_posix(): path.read_bytes() for path in root.rglob("*") if path.is_file()
                }
                before_paths = sorted(path.relative_to(root).as_posix() for path in root.rglob("*"))
                configuration = "Release" if layout == "windows-release" else ""
                with patch.dict(os.environ, {"GAME_BUILD_CONFIG": configuration}, clear=False):
                    # Exercise the actual play fallback search on Linux, and its explicit override on Windows.
                    if layout == "linux":
                        os.environ.pop("GAME_BUILD_DIR", None)
                    else:
                        os.environ["GAME_BUILD_DIR"] = str(native if layout == "windows-native-root" else build)
                    previous = {key: os.environ.get(key) for key in ("GAME_BUILD_DIR", "GAME_BUILD_CONFIG")}
                    with helper(root) as private:
                        self.assertIsInstance(private, Path)
                        private = private.resolve()
                        self.assertNotEqual(build.resolve(), private)
                        self.assertTrue(private.is_relative_to(build.resolve()))
                        self.assertEqual(str(private), os.environ["GAME_BUILD_DIR"])
                        self.assertEqual("", os.environ["GAME_BUILD_CONFIG"])
                        self.assertEqual(b"synthetic extension; never load", (private / extension).read_bytes())
                        self.assertEqual(b"synthetic core; never load", (private / shared_core).read_bytes())
                        self.assertEqual(
                            b"synthetic dependency; never load", (private / shared_dependency).read_bytes()
                        )
                        self.assertTrue((private / "save").is_dir())
                        self.assertEqual([], list((private / "save").iterdir()))
                        self.assertEqual((build / "game.py").read_bytes(), (private / "game.py").read_bytes())
                        for name in graphics:
                            self.assertFalse((private / name).exists(), name)
                        self.assertEqual(
                            (build / "config/native-fixture.json").read_bytes(),
                            (private / "config/native-fixture.json").read_bytes(),
                        )
                        self.assertEqual(
                            (build / "maps/baldursGate/script.py").read_bytes(),
                            (private / "maps/baldursGate/script.py").read_bytes(),
                        )
                        self.assertEqual(
                            (build / "plugins/native_fixture.py").read_bytes(),
                            (private / "plugins/native_fixture.py").read_bytes(),
                        )
                        changed = json.loads((private / "maps/baldursGate/config.json").read_text(encoding="utf8"))
                        self.assertIs(True, changed["cityClock"]["properties"]["plugin_cityPoisonSourceEnabled"])
                        self.assertIs(
                            True, changed["cityClock"]["properties"]["plugin_cityBook08NativeConversionEnabled"]
                        )
                        changed["cityClock"]["properties"]["plugin_cityPoisonSourceEnabled"] = False
                        if "plugin_cityBook08NativeConversionEnabled" in source_config["cityClock"]["properties"]:
                            changed["cityClock"]["properties"]["plugin_cityBook08NativeConversionEnabled"] = False
                        else:
                            del changed["cityClock"]["properties"]["plugin_cityBook08NativeConversionEnabled"]
                        self.assertEqual(source_config, changed, "Only the two declared initial flags may change")
                    self.assertFalse(private.exists(), "Only the owned temporary fixture must be cleaned")
                    self.assertEqual(previous, {key: os.environ.get(key) for key in previous})
                self.assertEqual(before_paths, sorted(path.relative_to(root).as_posix() for path in root.rglob("*")))
                self.assertEqual(
                    before,
                    {
                        path.relative_to(root).as_posix(): path.read_bytes()
                        for path in root.rglob("*")
                        if path.is_file()
                    },
                )

    def testBook08FixtureSizeGuardCountsEveryStagedRuntimeInput(self):
        with tempfile.TemporaryDirectory(prefix="nouraajd-book08-size-") as directory:
            root = Path(directory).resolve()
            (root / "play.py").write_bytes((ROOT / "play.py").read_bytes())
            build = root / "cmake-build-release"
            for name in ("config", "maps/baldursGate", "plugins"):
                (build / name).mkdir(parents=True)
            (build / "maps/baldursGate/config.json").write_bytes(b"{}")
            extension = build / "_game.test.so"
            extension.write_bytes(b"synthetic module")
            original_stat = Path.stat

            def statWithLargeLibrary(path, *args, **kwargs):
                info = original_stat(path, *args, **kwargs)
                if path == extension:
                    return os.stat_result((*info[:6], 512 * 1024 * 1024 - 1, *info[7:]))
                return info

            with patch.dict(os.environ, GAME_BUILD_DIR=str(build), GAME_BUILD_CONFIG=""), patch.object(
                Path, "stat", statWithLargeLibrary
            ), patch.object(shutil, "copyfile") as copy:
                with self.assertRaisesRegex(AssertionError, "2 files, 536870913 bytes"):
                    with book08RuntimeFixture(root):
                        self.fail("Combined size must be checked before copying the runtime")
                copy.assert_not_called()
            self.assertEqual([], list(build.glob("book08-native-fixture-*")))

    def testBook08RuntimeFixtureSkipsOnlyUnavailableNativeBuild(self):
        import os
        from pathlib import Path
        import tempfile

        helper = globals().get("book08RuntimeFixture")
        self.assertTrue(callable(helper), "A self-contained native BOOK08 fixture helper is required")
        play_source = (Path(__file__).resolve().parents[1] / "play.py").read_text(encoding="utf8")
        with tempfile.TemporaryDirectory(prefix="nouraajd-book08-no-native-") as temporary:
            root = Path(temporary)
            (root / "play.py").write_text(play_source, encoding="utf8")
            missing = root / "absent-build"
            with patch.dict(os.environ, {"GAME_BUILD_DIR": str(missing)}, clear=False):
                with self.assertRaises(unittest.SkipTest):
                    with helper(root):
                        self.fail("A missing compiled extension must not create a runnable fixture")
            self.assertFalse(missing.exists())
            self.assertEqual(["play.py"], sorted(path.relative_to(root).as_posix() for path in root.rglob("*")))

    def testBook08ChildUsesOneSharedChildWithItsOriginalDeadline(self):
        from contextlib import contextmanager
        from pathlib import Path

        method = getattr(CityNativeLoadingRuntimeTest, "runBook08Child", None)
        self.assertTrue(callable(method), "Native BOOK08 methods must use the self-contained fixture wrapper")
        calls = []

        @contextmanager
        def fixture(root):
            calls.append(("enter", root))
            try:
                yield Path("private-unused-fixture")
            finally:
                calls.append(("exit", root))

        case = CityNativeLoadingRuntimeTest("testCityLoadsNativePlacedAndDeferredActorsWithBlockedLayerFallback")
        with patch.dict(globals(), {"book08RuntimeFixture": fixture}), patch.object(
            case, "runChild", return_value=("book08-output", "book08-errors")
        ) as child:
            self.assertEqual(
                ("book08-output", "book08-errors"), case.runBook08Child("native child body", return_stderr=True)
            )
        child.assert_called_once_with("native child body", return_stderr=True)
        expected_root = Path(__file__).resolve().parents[1]
        self.assertEqual([("enter", expected_root), ("exit", expected_root)], calls)

    def testBook08RuntimeFixtureRejectsAmbiguousNativeAndRespectsRequestedConfig(self):
        import json
        import os
        from pathlib import Path
        import tempfile

        helper = globals().get("book08RuntimeFixture")
        self.assertTrue(callable(helper), "A self-contained native BOOK08 fixture helper is required")
        play_source = (Path(__file__).resolve().parents[1] / "play.py").read_text(encoding="utf8")
        with tempfile.TemporaryDirectory(prefix="nouraajd-book08-config-") as temporary:
            root = Path(temporary)
            build = root / "cmake-build-release"
            for name in ("config", "maps/baldursGate", "plugins", "Debug", "Release"):
                (build / name).mkdir(parents=True, exist_ok=True)
            (root / "play.py").write_text(play_source, encoding="utf8")
            initial = {
                "cityClock": {
                    "properties": {
                        "plugin_cityPoisonSourceEnabled": False,
                        "plugin_cityBook08NativeConversionEnabled": False,
                    }
                }
            }
            config = build / "maps/baldursGate/config.json"
            config.write_text(json.dumps(initial), encoding="utf8")
            extension = "_game.cp312-win_amd64.pyd"
            (build / "Debug" / extension).write_bytes(b"foreign debug")
            with patch.dict(os.environ, {"GAME_BUILD_DIR": str(build), "GAME_BUILD_CONFIG": "Release"}):
                with self.assertRaises(unittest.SkipTest):
                    with helper(root):
                        pass
                self.assertFalse(any(path.name.startswith("book08-native-fixture-") for path in build.iterdir()))
                (build / extension).write_bytes(b"root fallback")
                (build / "Release" / extension).write_bytes(b"selected release")
                with helper(root) as private:
                    self.assertEqual(b"selected release", (private / extension).read_bytes())
                    self.assertEqual([extension], sorted(path.name for path in private.glob("_game*")))
                (build / "Release" / "_game.other.pyd").write_bytes(b"ambiguous active native")
                with self.assertRaises(AssertionError):
                    with helper(root):
                        pass
            self.assertEqual(initial, json.loads(config.read_text(encoding="utf8")))

    def testEmbeddedLoadProgramsSatisfyTheRepositoryIndentationGate(self):
        import json
        from pathlib import Path

        root = Path(__file__).resolve().parents[1]
        module = ast.parse((root / "test.py").read_text(encoding="utf-8"))
        owner = next(node for node in module.body if isinstance(node, ast.ClassDef) and node.name == "GameTest")
        gate = next(
            node for node in owner.body if isinstance(node, ast.FunctionDef) and node.name == "test_indentation"
        )
        gate.decorator_list = []
        namespace = {
            "REPO_ROOT": root,
            "git_tracked_files": lambda pattern: ("tests/test_city_native_loading.py",),
            "json": json,
        }
        exec(compile(ast.Module(body=[gate], type_ignores=[]), "test.py", "exec"), namespace)
        success, offenders = namespace["test_indentation"](self)
        self.assertTrue(success, offenders)

    def testLoadDiagnosticsAreOptInAndDoNotInspectTheGraph(self):
        from pathlib import Path

        source = (Path(__file__).resolve().parents[1] / "src/core/CLoader.cpp").read_text(encoding="utf-8")
        self.assertTrue("class LoadStageDiagnostics {" in source, "Native load-stage diagnostics are absent")
        helper = source.split("class LoadStageDiagnostics {", 1)[1].split("class SaveStageDiagnostics {", 1)[0]
        self.assertIn('std::getenv("GAME_LOAD_STAGE_DIAGNOSTICS")', helper)
        self.assertIn("flag[0] == '1' && flag[1] == '\\0'", helper)
        self.assertIn("enum class Candidate { None, Primary, Backup }", helper)
        self.assertIn("MAX_RECORDS = 48", helper)
        self.assertIn("records < MAX_RECORDS - 1", helper)
        self.assertIn("!enabled || records >= MAX_RECORDS", helper)
        self.assertIn("~LoadStageDiagnostics() noexcept", helper)
        self.assertIn('emit("terminal", outcome == Outcome::Success)', helper)
        for forbidden in ("getTiles(", "getObjects(", "serialize", "getStats", "map->", "slot", "path", "std::string"):
            self.assertNotIn(forbidden, helper)

    def testLoadMarkersBracketExistingOperationsAndKeepCandidateOnlyLoadsUninstrumented(self):
        from pathlib import Path

        source = (Path(__file__).resolve().parents[1] / "src/core/CLoader.cpp").read_text(encoding="utf-8")
        self.assertTrue("class LoadStageDiagnostics {" in source, "Native load-stage diagnostics are absent")
        candidate = source.split("load_save_candidate(", 1)[1].split("try_load_saved_map(", 1)[0]
        for stage, operation in (("readParse", "loadJson(path)"), ("decode", "CSaveFormat::decodeDocument(raw)")):
            self.assertLess(candidate.index('mark("' + stage + '.begin")'), candidate.index(operation))
            self.assertLess(candidate.index(operation), candidate.index('mark("' + stage + '.end"'))
        restore = source.split("restore_save_document(", 1)[1].split("load_save_candidate(", 1)[0]
        for stage, operation in (
            ("resources", "load_map_resources(game, saveDocument.mapName, resourcesCurrent)"),
            ("snapshot.construct", "handler->createObject<CMap>(game, saveConfigKey, strict)"),
            ("rehydrate", "rehydrate_loaded_map(game, map, saveDocument.mapName, rehydrateError)"),
            ("registrations.commit", "registrations.commit()"),
        ):
            self.assertLess(restore.index('mark("' + stage + '.begin")'), restore.index(operation))
            self.assertLess(restore.index(operation), restore.index('mark("' + stage + '.end"'))
        install = source.split("void CGameLoader::loadSavedGame(", 1)[1].split("void CGameLoader::startGame(", 1)[0]
        for stage, operation in (
            ("install", "game->setMap(loaded->map)"),
            ("verifiedCommit", "admission->commit(loaded->map)"),
            ("resume.queue", "queueVerifiedLoadResume("),
        ):
            self.assertLess(install.index('mark("' + stage + '.begin")'), install.index(operation))
            self.assertLess(install.index(operation), install.index('mark("' + stage + '.end"'))
        self.assertIn("LoadStageDiagnostics::Outcome::Superseded", install)
        self.assertIn("LoadStageDiagnostics::Outcome::Rejected", install)
        self.assertLess(install.index("admission.reset()"), install.index('mark("resume.queue.begin")'))
        self.assertEqual(1, source.count("try_load_saved_map(game, save, &diagnostics)"))

    def testMapSerializationPreservesBothEmptyOptionalCollectionOmissions(self):
        from pathlib import Path

        from tests.test_defeat_continuation_source import cppBlock

        source = (Path(__file__).resolve().parents[1] / "src/core/CSerialization.cpp").read_text(encoding="utf-8")
        body = cppBlock(source, "std::shared_ptr<json> object_serialize(const std::shared_ptr<CGameObject> &object,\n")
        text = " ".join(body.split())
        self.assertIn('if (map && property->name() == "sceneRetiredObjects")', text)
        self.assertIn("std::any_cast<const Retired &>(value).empty()) return;", text)
        self.assertIn("const bool omitEmptyStaticTerrain = map && map->getStaticTerrainData().empty();", text)
        self.assertIn(
            'property->name() != "type" && !(omitEmptyStaticTerrain && property->name() == "staticTerrainData")',
            text,
        )

    def testSerializationProgressCountsExistingVisitsWithoutNewGraphWork(self):
        from pathlib import Path
        import re

        root = Path(__file__).resolve().parents[1]
        source = (root / "src/core/CSerialization.cpp").read_text(encoding="utf-8")
        header = (root / "src/core/CSerialization.h").read_text(encoding="utf-8")
        self.assertTrue("void CSerializationProgress::begin(" in source)
        helper = source[
            source.index("void CSerializationProgress::begin(") : source.index(
                "class CSerializationWriteContext::State"
            )
        ]
        self.assertEqual(1, helper.count('std::getenv("GAME_SAVE_STAGE_DIAGNOSTICS")'))
        self.assertTrue("if (activeSerializationProgress)" in helper)
        self.assertEqual(2, helper.count("session = activeSerializationProgress;"))
        self.assertTrue("if (!enabled)" in helper)
        disabled_guard = helper.index("if (!enabled)")
        admission = helper.index("activeSerializationProgress = this;")
        self.assertLess(disabled_guard, admission)
        self.assertIn("session = nullptr;", helper[disabled_guard:admission])
        self.assertIn("return;", helper[disabled_guard:admission])
        self.assertIn("#include <algorithm>", source)
        self.assertTrue("activeSerializationProgress = nullptr;" in helper)
        self.assertNotRegex(helper, "(?:meta|getType|getProperty|getTiles|getTile|dump)\\s*\\(")
        self.assertNotRegex(helper, "\\b(?:for|while)\\s*\\(")
        self.assertTrue("if (!session || !session->enabled)" in helper)
        self.assertTrue("if (session == this)" in helper)
        self.assertEqual(2, source.count("context.visit(CSerializationVisit::Object);"))
        self.assertEqual(2, source.count("context.visit(CSerializationVisit::Property);"))
        self.assertEqual(2, source.count("context.visit(CSerializationVisit::ArrayEntry);"))
        self.assertEqual(2, source.count("context.visit(CSerializationVisit::MapEntry);"))
        self.assertEqual(1, source.count("context.visit(CSerializationVisit::GraphNode);"))
        self.assertEqual(2, source.count("context.visit(CSerializationVisit::Initialization);"))
        self.assertRegex(source, "pending\\.pop_back\\(\\);\\s*context\\.visit\\(CSerializationVisit::GraphNode\\);")
        self.assertEqual(2, header.count("const CSerializationProgressCounters &progressCounters() const noexcept"))
        self.assertEqual(2, source.count("progress.join();"))
        join = helper[
            helper.index("void CSerializationProgress::join()") : helper.index("void CSerializationProgress::end()")
        ]
        self.assertNotIn("getenv", join)
        self.assertNotIn("mark(", join)
        self.assertNotIn("activeSerializationProgress =", join)
        loader = (root / "src/core/CLoader.cpp").read_text(encoding="utf-8")
        self.assertEqual(1, loader.count('CSerializationProgress progress("write");'))
        self.assertEqual(1, loader.count('CSerializationProgress progress("read");'))
        self.assertRegex(
            loader, r'CSerializationProgress progress\("write"\);\s*auto result = CSerialization::serializeExpected'
        )
        self.assertRegex(
            loader,
            r'CSerialization::StrictScope strict\(saveConfigKey\);\s*CSerializationProgress progress\("read"\);\s*map = handler->createObject<CMap>',
        )
        self.assertEqual(2, source.count("progress.end();"))
        self.assertEqual(2, source.count("progress.finished();"))

    def testSerializationProgressHasFixedRecordBytesAndDeterministicNativeBudget(self):
        from pathlib import Path
        import json
        import re

        root = Path(__file__).resolve().parents[1]
        source = (root / "src/core/CSerialization.cpp").read_text(encoding="utf-8")
        self.assertTrue("serializationProgressRecordLimit = 32;" in source)
        self.assertTrue("serializationProgressRecordBytes = 512;" in source)
        self.assertTrue("owner.counts.records + 1 < serializationProgressRecordLimit" in source)
        self.assertTrue("owner.nextVisit * 4" in source)
        self.assertTrue("void CSerializationProgress::mark(" in source)
        mark = source[
            source.index("void CSerializationProgress::mark(") : source.index("class CSerializationWriteContext::State")
        ]
        format_begin = mark.index('"{\\"diagnostic')
        format_end = mark.index("direction, static_cast", format_begin)
        packet = "".join(
            (ast.literal_eval(value) for value in re.findall('"(?:[^"\\\\]|\\\\.)*"', mark[format_begin:format_end]))
        )
        fields = re.findall("%llu|%lld|%s", packet)
        arguments = iter(
            (
                "write",
                str(2**64 - 1),
                "progress",
                str(2**63 - 1),
                *[str(2**64 - 1)] * 7,
                "initialization",
                "false",
                "false",
            )
        )
        record = re.sub("%llu|%lld|%s", lambda _match: next(arguments), packet)
        self.assertEqual(14, len(fields))
        self.assertLess(len(record.encode()), 512)
        self.assertEqual("serialization-progress", json.loads(record)["diagnostic"])
        self.assertTrue("std::min(static_cast<std::size_t>(length), sizeof(record) - 1)" in mark)
        self.assertNotIn("json", mark)
        native = (root / "tests/unit/test_serialization_performance.cpp").read_text(encoding="utf-8")
        self.assertTrue("void testSerializationProgressRecordBudget()" in native)
        self.assertEqual(1, native.count("    testSerializationProgressRecordBudget();"))
        self.assertTrue("constexpr std::size_t visits = 65536;" in native)
        thresholds = []
        threshold = 1
        while threshold <= 65536:
            thresholds.append(threshold)
            threshold *= 4
        self.assertEqual(11, 2 + len(thresholds))
        self.assertTrue("counts.records == 11" in native)
        self.assertTrue("counts.bytes <= counts.records * 512" in native)
        self.assertTrue("progress.counters().visits == 0" in native)
        self.assertIn("constexpr int independentRoots = 512;", native)
        self.assertIn("unadmitted-construction-root", native)
        self.assertIn("context.progressCounters().records == 0", native)
        self.assertIn(
            "unadmitted-tile-shaped-operation", (root / "tests/unit/test_core.cpp").read_text(encoding="utf-8")
        )
        core = (root / "tests/unit/test_core.cpp").read_text(encoding="utf-8")
        self.assertTrue("written.visits == 4" in core)
        self.assertTrue("read.visits == 4" in core)
        self.assertTrue("encoded->dump() == unchanged->dump()" in core)
        self.assertTrue("error.getError().code == CSerializationErrorCode::MissingCodec" in core)
        self.assertTrue("failed.progressCounters().records == 2" in core)
        self.assertRegex(
            core,
            r'try \{\s*CSerializationProgress error_admission\("write"\);\s*CSerializationOperation scope\(failed\);',
        )
        self.assertNotIn("error_admission.end();", core)

    def testOnlyObservedMcpSaveAndReloadChildrenOptIntoSerializationProgress(self):
        from pathlib import Path
        import os
        import sys
        import tempfile

        source = (Path(__file__).resolve().parents[1] / "test.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        owner = next((node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "McpServerTest"))
        methods = {node.name: node for node in owner.body if isinstance(node, ast.FunctionDef)}
        start = methods["_start_stdio_mcp_process"]
        self.assertIn("save_stage_diagnostics", {argument.arg for argument in start.args.kwonlyargs})
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {}, clear=True):
            root = Path(directory)
            (root / "mcp.py").write_text("", encoding="utf-8")
            scope = {
                "REPO_ROOT": root,
                "TEST_OUTPUT_DIR": root,
                "CITY_WALKTHROUGH_CASES": {},
                "os": os,
                "sys": sys,
                "Path": Path,
                "build_dir": root,
                "build_config": None,
                "traceback": __import__("traceback"),
            }
            exec(
                compile(
                    ast.Module(body=[start, methods["_run_mcp_walkthrough"]], type_ignores=[]), "mcp-child", "exec"
                ),
                scope,
            )
            emitted = []
            case = unittest.TestCase()
            case._start_stdio_process = lambda command, **kwargs: emitted.append((command, kwargs)) or SimpleNamespace()
            invoke = lambda **kwargs: scope["_start_stdio_mcp_process"](case, **kwargs)
            invoke()
            self.assertIsNone(emitted[-1][1]["env"])
            invoke(save_stage_diagnostics=True)
            self.assertEqual({"GAME_SAVE_STAGE_DIAGNOSTICS": "1"}, emitted[-1][1]["env"])
            invoke(map_name="candlekeep")
            self.assertIsNone(emitted[-1][1]["env"])
            selected = []

            def stopAfterOptions(map_name, **options):
                selected.append((map_name, options))
                raise RuntimeError("source-only child admission stop")

            case._start_stdio_mcp_process = stopAfterOptions
            case._write_mcp_walkthrough_log = lambda *_args: None
            for map_name in ("baldursGate", "candlekeep", "test"):
                scope["_run_mcp_walkthrough"](case, map_name)
            self.assertEqual(
                [("baldursGate", {"save_stage_diagnostics": True}), ("candlekeep", {}), ("test", {})], selected
            )
        random_case = methods["testStdioRandomSaveReloadAndSecondSessionControllerMovement"]
        calls = [
            node
            for node in ast.walk(random_case)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and (node.func.attr == "_start_stdio_mcp_process")
        ]
        self.assertEqual(1, len(calls))
        self.assertEqual(
            {"save_stage_diagnostics": True}, {entry.arg: ast.literal_eval(entry.value) for entry in calls[0].keywords}
        )


if __name__ == "__main__":
    unittest.main()
