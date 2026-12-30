# Copyright (C) 2026 Andrzej Lis
# SPDX-License-Identifier: GPL-3.0-or-later

import ast
import hashlib
import json
from pathlib import Path
import re
import unittest

from tests.cpp_bindings import (
    BINDING_GROUPS,
    bindingSourcePaths,
    readBindingSources,
    registrationBody,
    registrationTokens,
)

ROOT = Path(__file__).resolve().parents[1]


class BindingSourceLayoutTest(unittest.TestCase):
    def testPythonPluginLoadingRoutesThroughTheDeclaredLoaderService(self):
        foundation = (ROOT / "src/core/bindings/CModuleFoundation.cpp").read_text(encoding="utf-8")
        self.assertNotRegex(foundation, r"&CGame::loadPlugin\b")
        game_header = (ROOT / "src/core/CGame.h").read_text(encoding="utf-8")
        self.assertNotRegex(game_header, r"\bloadPlugin\s*\(")
        services = (ROOT / "src/core/bindings/CModuleServices.cpp").read_text(encoding="utf-8")
        loader_class = services.split("py::class_<CPluginLoader,", 1)[1].split("py::class_<", 1)[0]
        self.assertIn('m, "CPluginLoader"', loader_class)
        self.assertEqual(1, len(re.findall(r'\.def\(\s*"loadPlugin"\s*,\s*&CPluginLoader::loadPlugin\b', loader_class)))
        header = (ROOT / "src/core/CLoader.h").read_text(encoding="utf-8")
        self.assertRegex(
            header,
            r"class CPluginLoader\s*\{[\s\S]*?static bool loadPlugin\(const std::shared_ptr<CGame> &game, "
            r"const std::string &path\);",
        )
        implementation = (ROOT / "src/core/CLoader.cpp").read_text(encoding="utf-8")
        start = implementation.index("bool CPluginLoader::loadPlugin(")
        body = registrationBody(implementation[start:], "CPluginLoader::loadPlugin")
        self.assertIn("if (!isTrustedPluginPath(path))", body)
        self.assertIn("game->getResourcesProvider()->load(path)", body)
        self.assertIn('plugin_namespace["__builtins__"] = build_restricted_plugin_builtins();', body)
        self.assertIn('pybind11::exec(code + "\\n", plugin_namespace, plugin_namespace);', body)
        self.assertIn('plugin_namespace["load"](pybind11::none(), pybind11::cast(game));', body)
        self.assertIn("return true;", body)
        self.assertIn("PyErr_Clear();", body)
        self.assertIn("return false;", body)
        cmake = (ROOT / "CMakeLists.txt").read_text(encoding="utf-8")
        self.assertIn("src/core/bindings/CModuleFoundation.cpp", cmake)

    def testCityRunnerImportsUseExportedClassesAndMatchingFastPrefixes(self):
        runner = ast.parse((ROOT / "test.py").read_text(encoding="utf-8"))
        imports = [
            node
            for node in ast.walk(runner)
            if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("tests.test_baldurs_gate_city_")
        ]
        self.assertTrue(imports, "City source tests must remain registered in the runner")
        wrappers = {node.name: node for node in ast.walk(runner) if isinstance(node, ast.ClassDef)}
        prefixes = next(
            ast.literal_eval(node.value)
            for node in runner.body
            if isinstance(node, ast.Assign)
            and any(isinstance(target, ast.Name) and target.id == "FAST_TEST_PREFIXES" for target in node.targets)
        )
        deleted = {
            name.id
            for node in ast.walk(runner)
            if isinstance(node, ast.Delete)
            for target in node.targets
            for name in ast.walk(target)
            if isinstance(name, ast.Name)
        }
        for node in imports:
            module = ast.parse((ROOT / (node.module.replace(".", "/") + ".py")).read_text(encoding="utf-8"))
            exports = {item.name for item in module.body if isinstance(item, ast.ClassDef)}
            for imported in node.names:
                with self.subTest(module=node.module, imported=imported.name):
                    self.assertIn(imported.name, exports)
                    self.assertEqual("_" + imported.name, imported.asname)
                    self.assertIn(imported.name, wrappers)
                    self.assertEqual(
                        [imported.asname],
                        [base.id for base in wrappers[imported.name].bases if isinstance(base, ast.Name)],
                    )
                    self.assertIn(imported.name + ".", prefixes)
                    self.assertIn(imported.asname, deleted)

    def testNativeCombatBindingAdditionsPreserveEveryOriginalRegistrationToken(self):
        source = (ROOT / "src/core/bindings/CModuleCreatures.cpp").read_text(encoding="utf-8")
        tokens = registrationTokens(registrationBody(source, "bindCreatures"))
        unequip = registrationTokens(
            '.def("unequipItem", &CCreature::unequipItem, py::arg("slot"), '
            '"Return the equipped item to inventory unless the slot is empty or the item is cursed.")'
        )
        self.assertEqual(1, tokens.count(unequip))
        tokens = tokens.replace(unequip, "", 1)
        self.assertEqual(
            "ec2dfb904e4637c13ef974f053a732082fa78c16c8d1c685748a285e73132ad7",
            hashlib.sha256(tokens.encode()).hexdigest(),
            "The named unequip operation must preserve all existing creature registrations",
        )
        additions = (
            '.def("hurtVictim", py::overload_cast<int>(&CEffect::hurtVictim))',
            '.def("hurtVictim", py::overload_cast<float>(&CEffect::hurtVictim))',
            '.def("hurtVictim", py::overload_cast<std::shared_ptr<CDamage>>(&CEffect::hurtVictim))',
            '.def("getDmgFor", &CCreature::getDmgFor, py::arg("victim"), py::arg("allowCrit") = true)',
            '.def("hurtFrom", py::overload_cast<std::shared_ptr<CCreature>, int>(&CCreature::hurtFrom))',
            '.def("hurtFrom", py::overload_cast<std::shared_ptr<CCreature>, float>(&CCreature::hurtFrom))',
            '.def("hurtFrom", py::overload_cast<std::shared_ptr<CCreature>, std::shared_ptr<CDamage>>(&CCreature::hurtFrom))',
        )
        for declaration in additions:
            addition = registrationTokens(declaration)
            self.assertEqual(1, tokens.count(addition), declaration)
            tokens = tokens.replace(addition, "", 1)
        self.assertEqual(
            "65258021df8f67cc5ffb72e1131a5d59209e323b6e62aefb9016d1f113f8b1e0",
            hashlib.sha256(tokens.encode()).hexdigest(),
            "The seven reviewed additive APIs must preserve every original binding token and its order",
        )

    def testIndependentSessionKeysPreserveTheOriginalTransitionRequest(self):
        source = (ROOT / "src/core/bindings/CModuleFoundation.cpp").read_text(encoding="utf-8")
        tokens = registrationTokens(registrationBody(source, "bindFoundationAndSession"))
        keys = registrationTokens("""
        .def_readwrite("sourceInstanceId", &CMapTransitionRequest::sourceInstanceId,
            "Override the key used to retain the departing map. None uses returnAnchor.")
        .def_readwrite("targetInstanceId", &CMapTransitionRequest::targetInstanceId,
            "Reuse only this instance when set. None preserves the shared anchor and default fallback.")
            """)
        self.assertEqual(1, tokens.count(keys))
        revised = '"Optional player placement. None uses the retained return point or the map entry."'
        previous = '"Optional player placement; None places the player at the destination entry."'
        self.assertEqual(1, tokens.count(revised))
        restored = tokens.replace(keys, "", 1).replace(revised, previous, 1)
        self.assertEqual(
            "aa9053facbce9f66fd6ef24c0f5ef72e06f0b12a677eab93ffcafbd985f81ec7",
            hashlib.sha256(restored.encode()).hexdigest(),
        )

    def worldTokensBeforeNavigationWalls(self):
        source = (ROOT / "src/core/bindings/CModuleWorld.cpp").read_text(encoding="utf-8")
        tokens = registrationTokens(registrationBody(source, "bindGraphicsAndWorld"))
        setter = registrationTokens("""
            .def("setNavigationWalls", &CMap::setNavigationWalls,
                "Replace two-way walls [x, y, z, otherX, otherY] between cardinal neighbors in one map copy. "
                "Reinstall on load.")
            """)
        revision = registrationTokens("""
            .def("getNavigationRevision", &CMap::getNavigationRevision,
                "Return the revision counter for registered navigation edges and walls.")
            """)
        self.assertEqual(1, tokens.count(setter))
        self.assertEqual(1, tokens.count(revision))
        previous = revision.replace("edges and walls.", "edges.")
        return tokens.replace(setter, "", 1).replace(revision, previous, 1)

    def testNavigationWallsPreserveEveryPriorWorldBindingExceptRevisionHelp(self):
        self.assertEqual(
            "31b141044a1df7c10a8bacfb099a171189c76f29059ae3bcd0b48fd71dbdfd12",
            hashlib.sha256(self.worldTokensBeforeNavigationWalls().encode()).hexdigest(),
        )

    def testPresentedMapTurnBindingsPreserveEveryOriginalWorldRegistrationToken(self):
        tokens = self.worldTokensBeforeNavigationWalls()
        for declaration in (
            """
        .def("setVerticalRoute", &CMap::setVerticalRoute, py::arg("owner"), py::arg("first"), py::arg("lastLevel"),
            py::arg("bidirectional") = true, py::arg("movementCost") = 1,
            "Connect consecutive declared floors at a column. Replace only this owner's edges and report a change.")
            """,
            """
        .def("addRandomEncounter",
            [](CRngHandler &handler, const std::shared_ptr<CMap> &map, int x, int y, int z, int value,
                bool keepTemplateMovement) {
                using Movement = CRngHandler::EncounterMovement;
                handler.addEncounterWithMovement(map, x, y, z, value,
                                            keepTemplateMovement ? Movement::FromTemplate : Movement::Random);
            },
            py::arg("map"), py::arg("x"), py::arg("y"), py::arg("z"), py::arg("value"), py::kw_only(),
            py::arg("keepTemplateMovement"),
            "Place a party sharing one affiliation. Keep authored movement on request without changing combat AI.")
            """,
        ):
            addition = registrationTokens(declaration)
            self.assertEqual(1, tokens.count(addition), declaration)
            tokens = tokens.replace(addition, "", 1)
        self.assertEqual(
            "ecae52d866af8191e51ed72d62c9896703fc5e297ce41483fddcffac689d6443",
            hashlib.sha256(tokens.encode()).hexdigest(),
            "Removing the stair and movement APIs must restore the previous world registrations",
        )
        additions = (
            """
            py::class_<vstd::task_handle<void>>(m, "CGuiMapTurn", "A turn started through the active game GUI.")
                .def("poll", [](const vstd::task_handle<void> &turn) {
                    if (!turn.finished())
                        return false;
                    turn.get();
                    return true;
                }, "Return true on completion, propagating any error from the turn.");
            """,
            """
            .def("startMapTurn", [](CGui &gui) {
                auto game = gui.getGame();
                if (!game || game->getGui().get() != &gui || !gui.isActive() || !game->getMap())
                    throw std::logic_error("A live game GUI with an active map is required to start a turn");
                return game->getContext()->spawnTask(gui.moveMapTurnAsync());
            }, "Start one presented map turn and allow input while its panels are open.")
            """,
            """
        .def("setViewAreas", &CMap::setViewAreas, "Frame the map display by named [x, y, z, width, height] rectangles.")
        .def(
            "getViewAreaAt",
            [](CMap &map, Coords viewer) -> std::optional<std::pair<std::string, std::array<int, 5>>> {
                auto area = map.getViewAreaAt(viewer);
                if (!area || area->label.empty())
                    return std::nullopt;
                return std::pair{area->label, std::array{
                    area->minX, area->minY, area->z, area->maxX - area->minX + 1, area->maxY - area->minY + 1}};
            },
            "Return the named display rectangle containing the coordinates, if any.")
            """,
        )
        for declaration in additions:
            addition = registrationTokens(declaration)
            self.assertEqual(1, tokens.count(addition), declaration)
            tokens = tokens.replace(addition, "", 1)
        self.assertEqual(
            "1c7712af72eb5d2b09b878a822bda6c0b84b4cf70a9592b1234d4616da81886e",
            hashlib.sha256(tokens.encode()).hexdigest(),
            "Removing the presented turn and view area APIs must restore the world contract from before #1719",
        )

    def testRegistrationContractPreservesSignaturesDefaultsAliasesAndOrder(self):
        # This is a reviewed compatibility fixture, not a generated expected value from the implementation.
        # Intentional binding API changes must update the fixture alongside their runtime contract tests.
        fixture = json.loads((ROOT / "tests/fixtures/python_binding_contract.json").read_text(encoding="utf-8"))
        self.assertEqual(
            list(BINDING_GROUPS), [(Path(group["source"]).name, group["registration"]) for group in fixture["groups"]]
        )
        for group in fixture["groups"]:
            with self.subTest(source=group["source"]):
                source = (ROOT / group["source"]).read_text(encoding="utf-8")
                body = registrationBody(source, group["registration"])
                digest = hashlib.sha256(registrationTokens(body).encode()).hexdigest()
                self.assertEqual(group["registrationTokenSha256"], digest)

    def testSevenSunsWarningExposesOnlyTheReadonlyCompiledCapabilityQuery(self):
        source = (ROOT / "src/core/bindings/CModuleWorld.cpp").read_text(encoding="utf-8")
        gui_binding = source.split("py::class_<CGuiHandler,", 1)[1].split("py::class_<", 1)[0]
        capability = registrationTokens(
            '.def("supportsSevenSunsWarning", &CGuiHandler::supportsSevenSunsWarning, '
            '"Whether the compiled finite Seven Suns warning UI-flow service is available.")'
        )
        self.assertEqual(1, registrationTokens(gui_binding).count(capability))
        header = registrationTokens((ROOT / "src/handler/CGuiHandler.h").read_text(encoding="utf-8"))
        self.assertEqual(1, header.count(registrationTokens("bool supportsSevenSunsWarning() const { return true; }")))
        self.assertNotRegex(
            gui_binding,
            r'\.def(?:_static)?\(\s*"(?:begin|advance|end)SevenSunsWarning"',
        )

    def testSevenSunsMerchantsExposeOnlyTheReadonlyFixedServiceCapability(self):
        source = (ROOT / "src/core/bindings/CModuleWorld.cpp").read_text(encoding="utf-8")
        tokens = registrationTokens(source)
        self.assertEqual(1, tokens.count('.def("supportsSevenSunsMerchants",&CGuiHandler::supportsSevenSunsMerchants,'))
        self.assertNotRegex(tokens, r'\.def(?:_static)?\("(?:begin|advance|end|settle)SevenSunsMerchant')
        header = registrationTokens((ROOT / "src/handler/CGuiHandler.h").read_text(encoding="utf-8"))
        self.assertIn("boolsupportsSevenSunsMerchants()const;", header)

    def testAlliedCombatBindingsConvertAllThreeParticipantsWithoutChangingLegacyCalls(self):
        source = (ROOT / "src/core/bindings/CModuleServices.cpp").read_text(encoding="utf-8")
        for name, native_name in (
            ("fightManyWithAllies", "fightManyWithAllies"),
            ("fightManyWithAlliesOutcome", "fightManyWithAlliesOutcome"),
        ):
            match = re.search(
                r'"' + name + r'",\s*\[\]\(std::shared_ptr<CCreature> hero, '
                r"const py::iterable &opponents, const py::iterable &allies\)\s*\{(.*?)\}",
                source,
                re.DOTALL,
            )
            self.assertIsNotNone(match, name)
            self.assertIn("CFightHandler::" + native_name + "(hero, creature_iterable_to_vector(opponents),", match[1])
            self.assertIn("creature_iterable_to_vector(allies)", match[1])
        self.assertIn('"fightManyOutcome"', source)
        self.assertNotIn('"fightManyWithAlliesAsync"', source)

    def testNativeMetadataCoordinatorIncludesTheOwningTypeRegistryHeader(self):
        source = (ROOT / "src/core/CModule.cpp").read_text(encoding="utf-8")
        include = '#include "core/CTypes.h"'
        self.assertIn(include, source, "Metadata registration needs its declaring header, independently of PCH order")
        self.assertLess(source.index(include), source.index("CTypes::register_type_metadata<"))
        owner = (ROOT / "src/core/CTypes.h").read_text(encoding="utf-8")
        self.assertIn("class CTypes {", owner)
        self.assertIn("static void register_type_metadata()", owner)

    def testObjectConfigRegistrationIncludesTheCompleteConfigurationProvider(self):
        source = (ROOT / "src/handler/CObjectHandler.cpp").read_text(encoding="utf-8")
        include = '#include "core/CProvider.h"'
        self.assertIn(include, source, "Both provider calls require the complete owner declaration")
        self.assertLess(source.index(include), source.index("CConfigurationProvider::getConfig(path)"))
        self.assertLess(source.index(include), source.index("provider.getConfiguration(path)"))
        owner = (ROOT / "src/core/CProvider.h").read_text(encoding="utf-8")
        self.assertIn("class CConfigurationProvider {", owner)
        self.assertIn("static std::shared_ptr<const json> getConfig(const std::string &path);", owner)
        self.assertIn("std::shared_ptr<const json> getConfiguration(const std::string &path);", owner)

    def testCoordinatorRegistersEachGroupOnceAfterMetadataInOriginalOrder(self):
        source = (ROOT / "src/core/CModule.cpp").read_text(encoding="utf-8")
        body = registrationBody(source, "init_game_module")
        self.assertEqual([name for _, name in BINDING_GROUPS], re.findall(r"\b(bind\w+)\(m(?:,|\))", body))
        self.assertLess(body.index("register_python_binding_type_metadata();"), body.index(BINDING_GROUPS[0][1]))
        self.assertEqual(1, body.count("std::make_shared<CPythonEventCallbacks>()"))
        self.assertEqual(1, body.count('py::module_::import("atexit")'))
        self.assertIn("bindFoundationAndSession(m, pythonEventCallbacks);", body)
        self.assertIn("bindServices(m, pythonEventCallbacks);", body)
        self.assertIn("CTypes::register_type_metadata<CStats>();", source)
        self.assertIn("CTypes::register_type_metadata<CDamage>();", source)
        self.assertIn("FN_GAMEPLAY_TYPES(FN_TYPE, FN_WRAPPED)", source)
        self.assertIn("FN_GAMEPLAY_TYPES(FN_IGNORE, FN_DOWNCAST)", source)

    def testOpaqueCasterIsSharedBeforeEveryBindingAndEntryLivesOnlyInShim(self):
        header = (ROOT / "src/core/bindings/CModuleBindings.h").read_text(encoding="utf-8")
        opaque = "PYBIND11_MAKE_OPAQUE(std::vector<std::string>);"
        self.assertEqual(1, header.count(opaque))
        self.assertNotIn("PYBIND11_MAKE_OPAQUE", readBindingSources(ROOT))
        for path in bindingSourcePaths(ROOT):
            source = path.read_text(encoding="utf-8")
            includes = re.findall(r"^#include\s+([^\n]+)", source, re.MULTILINE)
            self.assertTrue(includes[0].endswith('CModuleBindings.h"'), path.name)
            self.assertNotIn("PYBIND11_MODULE", source)
        entry = (ROOT / "src/core/CModuleEntry.cpp").read_text(encoding="utf-8")
        self.assertEqual(1, entry.count("PYBIND11_MODULE(_game, m)"))
        self.assertIn("init_game_module(m);", entry)


if __name__ == "__main__":
    unittest.main()
