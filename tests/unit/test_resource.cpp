/*
fall-of-nouraajd c++ dark fantasy game
Copyright (C) 2025-2026  Andrzej Lis

This program is free software: you can redistribute it and/or modify
        it under the terms of the GNU General Public License as published by
the Free Software Foundation, either version 3 of the License, or
(at your option) any later version.

This program is distributed in the hope that it will be useful,
        but WITHOUT ANY WARRANTY; without even the implied warranty of
MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
GNU General Public License for more details.

You should have received a copy of the GNU General Public License
along with this program.  If not, see <https://www.gnu.org/licenses/>.
 */

#include "core/CProvider.h"
#include "core/CGame.h"
#include "core/CGameContext.h"
#include "core/CLoader.h"
#include "core/CSaveFormat.h"
#include "handler/CObjectHandler.h"
#include "object/CEvent.h"
#include "object/CItem.h"
#include "object/CPlayer.h"
#include "object/CTile.h"
#include "test_harness.h"

#include <pybind11/embed.h>

#include <algorithm>
#include <chrono>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <memory>
#include <string>
#include <type_traits>

std::set<std::string> getPluginAutoDiscoveryExclusions(const json &manifest);

namespace {

class ScopedCurrentPath {
  public:
    explicit ScopedCurrentPath(const std::filesystem::path &replacement)
        : originalPath(std::filesystem::current_path()) {
        std::filesystem::current_path(replacement);
    }

    ScopedCurrentPath(const ScopedCurrentPath &) = delete;
    ScopedCurrentPath &operator=(const ScopedCurrentPath &) = delete;

    ~ScopedCurrentPath() {
        if (!restored) {
            std::error_code ignored;
            std::filesystem::current_path(originalPath, ignored);
        }
    }

    void restore() {
        std::filesystem::current_path(originalPath);
        restored = true;
    }

  private:
    std::filesystem::path originalPath;
    bool restored = false;
};

std::string json_string_value(const std::shared_ptr<const json> &node, const std::string &key) {
    if (!node || !node->contains(key) || !node->at(key).is_string()) {
        return {};
    }
    return node->at(key).get<std::string>();
}

bool write_text_file(const std::filesystem::path &path, const std::string &text) {
    std::ofstream stream(path, std::ios::binary | std::ios::trunc);
    if (!stream) {
        return false;
    }
    stream << text;
    return static_cast<bool>(stream);
}

void testImmutableObjectConfigurationsKeepTheirDocumentOwner() {
    auto handler = std::make_shared<CObjectHandler>();
    auto mutable_document = std::make_shared<json>(json{{"class", "CItem"}, {"properties", {{"power", 7}}}});
    handler->registerConfig("sealedItem", mutable_document);
    auto sealed = handler->getConfig("sealedItem");
    static_assert(std::is_const_v<std::remove_reference_t<decltype(*sealed)>>);
    (*mutable_document)["properties"]["power"] = 99;
    expect_true(sealed && sealed->at("properties").at("power").get<int>() == 7,
                "mutable registration inputs are sealed so later caller writes cannot mutate cached configs");

    auto owner = std::make_shared<const json>(json{{"entry", {{"class", "CItem"}, {"properties", {{"power", 11}}}}}});
    std::weak_ptr<const json> lifetime = owner;
    handler->registerConfig("aliasedItem", CJsonUtil::alias(owner, owner->at("entry")));
    owner.reset();
    auto alias = handler->getConfig("aliasedItem");
    handler.reset();
    expect_true(!lifetime.expired() && alias && alias->at("properties").at("power").get<int>() == 11,
                "an immutable cached child keeps the whole document alive after its handler is destroyed");
    alias.reset();
    expect_true(lifetime.expired(), "the immutable document is released when its final aliased owner is released");
}

void test_manifest_scopes_control_plugin_auto_discovery() {
    const json manifest = json::parse(R"json({"plugins": [
        {"id": "global", "kind": "python", "path": "plugins/global.py"},
        {"id": "mapPython", "kind": "python", "path": "./plugins/map.py", "scope": {"map": "siege"}},
        {"id": "otherMap", "kind": "python", "path": "plugins/other.py", "scope": {"map": "test"}},
        {"id": "removedRuntime", "kind": "lua", "path": "plugins/removed.lua"},
        {"id": "wrongKind", "kind": "lua", "path": "plugins/undispatched.py"},
        {"kind": "python", "path": "plugins/missingId.py"}
    ]})json");
    const auto exclusions = getPluginAutoDiscoveryExclusions(manifest);
    expect_true(exclusions == std::set<std::string>{"plugins/global.py", "plugins/map.py", "plugins/other.py"},
                "global discovery must defer all valid manifest paths, including every inactive map scope");
    expect_true(!exclusions.contains("plugins/unlisted.py"),
                "unlisted Python plugins must remain eligible for auto-discovery");
    expect_true(!exclusions.contains("plugins/undispatched.py") && !exclusions.contains("plugins/missingId.py"),
                "removed runtime kinds and invalid declarations must not suppress Python auto-discovery");
    expect_true(!exclusions.contains("plugins/removed.lua"),
                "the removed runtime must not contribute any manifest discovery exclusions");
    expect_true(getPluginAutoDiscoveryExclusions(json::object()).empty(),
                "a manifest without declarations must preserve normal auto-discovery");
}

void test_manifest_exclusions_require_trusted_script_paths() {
    const json manifest = json::parse(R"json({"plugins": [
        null, "plugins/plain.py", 7,
        {"id": "missingSource", "kind": "python"},
        {"id": "escape", "kind": "python", "path": "../plugins/escape.py"},
        {"id": "absolute", "kind": "python", "path": "/plugins/absolute.py"},
        {"id": "wrongRoot", "kind": "python", "path": "assets/helper.py"},
        {"id": "wrongMapFile", "kind": "python", "path": "maps/test/helper.py"},
        {"id": "nestedMap", "kind": "python", "path": "maps/test/nested/script.py"},
        {"id": "cpp", "kind": "cpp", "type": "NativeMarkerPlugin"},
        {"id": "native", "kind": "native", "library": "plugins/native_marker_plugin"},
        {"id": "unknown", "kind": "unregistered", "path": "plugins/unknown.py"},
        {"id": "mapScript", "kind": "python", "path": "maps/test/script.py", "scope": {"map": "test"}},
        {"id": "normalized", "kind": "python", "path": "plugins/nested/../shared.py"},
        {"id": "duplicate", "kind": "python", "path": "./plugins/shared.py"}
    ]})json");
    expect_true(getPluginAutoDiscoveryExclusions(manifest) ==
                    std::set<std::string>{"maps/test/script.py", "plugins/shared.py"},
                "only trusted Python paths may suppress discovery, with normalized duplicates coalesced");
    expect_true(getPluginAutoDiscoveryExclusions(json::parse(R"({"plugins":{}})")).empty(),
                "malformed manifest sections must leave fallback discovery available");
}

void test_resource_provider_paths_and_config_loader() {
    auto provider = CResourcesProvider::getInstance();
    expect_true(provider->getPath("").empty(), "empty resource paths should be rejected");
    expect_true(provider->getPath("../config/items.json").empty(), "parent-relative resource paths should be rejected");
    expect_true(provider->getPath("config/../config/items.json").find("items.json") != std::string::npos,
                "normalized safe resource paths should resolve");

    const auto config_files = provider->getFiles(CResType::CONFIG);
    expect_true(std::find(config_files.begin(), config_files.end(), "config/items.json") != config_files.end(),
                "config file listing should include items.json");
    const auto plugin_files = provider->getFiles(CResType::PLUGIN);
    expect_true(std::find(plugin_files.begin(), plugin_files.end(), "plugins/effect.py") != plugin_files.end(),
                "plugin file listing should include effect.py");
    const auto map_files = provider->getFiles(CResType::MAP);
    expect_true(std::find(map_files.begin(), map_files.end(), "test") != map_files.end(),
                "map directory listing should include the test map");
    const auto save_files = provider->getFiles(CResType::SAVE);
    expect_true(save_files.empty() || !save_files.front().empty(),
                "save file listing should tolerate absent optional save directories");

    expect_true(!provider->load("config/items.json").empty(), "load should read existing resources as text");
    expect_true(provider->load("config/missing-resource.json").empty(),
                "load should return empty text for missing files");
    auto parsed_items = provider->loadJson("config/items.json");
    expect_true(parsed_items && parsed_items->is_object(), "loadJson should parse existing JSON resources");

    CConfigResourceLoader loader;
    auto item_resource = std::static_pointer_cast<CTextResource>(loader.load("config/items.json"));
    expect_true(std::filesystem::path(item_resource->getFilePath()).generic_string() == "config/items.json",
                "config loader should avoid double config prefixes");
    expect_true(!item_resource->getText().empty(), "config resources should load text through the provider");
    auto normalized_resource = std::static_pointer_cast<CTextResource>(loader.load("items"));
    expect_true(std::filesystem::path(normalized_resource->getFilePath()).generic_string() == "config/items.json",
                "config loader should append the json suffix for bare names");
    auto prefixed_resource = loader.load("config/items");
    expect_true(std::filesystem::path(prefixed_resource->getFilePath()).generic_string() == "config/items.json",
                "config loader should strip the full prefix independently of pointer size");
    auto similar_prefix_resource = loader.load("configuration.json");
    expect_true(std::filesystem::path(similar_prefix_resource->getFilePath()).generic_string() ==
                    "config/configuration.json",
                "config loader should retain names that only share part of the prefix");

    auto cached_config = CConfigurationProvider::getConfig("items.json");
    expect_true(cached_config && cached_config->is_object(), "configuration provider should parse normalized configs");
    expect_true(CConfigurationProvider::getConfig("items.json") == cached_config,
                "configuration provider should cache parsed configs by path");
}

void test_resource_provider_save_uses_provider_root_when_cwd_changes() {
    auto provider = CResourcesProvider::getInstance();
    const auto itemsPath = std::filesystem::path(provider->getPath("config/items.json"));
    expect_true(!itemsPath.empty(), "items config should resolve before provider-root save test");
    if (itemsPath.empty()) {
        return;
    }
    const auto resourceRoot = itemsPath.parent_path().parent_path();
    const std::string logicalSavePath = "save/unit_resource_provider_cwd.json";
    const auto providerSavePath = resourceRoot / logicalSavePath;
    const auto providerBackupPath = std::filesystem::path(providerSavePath.string() + CSaveFormat::BACKUP_SUFFIX);
    std::filesystem::remove(providerSavePath);
    std::filesystem::remove(providerBackupPath);

    const auto nonce = std::chrono::steady_clock::now().time_since_epoch().count();
    const auto tempRoot = std::filesystem::temp_directory_path() / ("resource-provider-cwd-" + std::to_string(nonce));
    std::filesystem::create_directories(tempRoot / "save");
    const auto cwdSavePath = tempRoot / logicalSavePath;
    const auto originalPath = std::filesystem::current_path();
    struct Interrupted {};
    try {
        const ScopedCurrentPath cwd(tempRoot);
        throw Interrupted{};
    } catch (const Interrupted &) {
        expect_true(std::filesystem::current_path() == originalPath,
                    "an interrupted fixture must restore its caller's working directory");
    }

    {
        ScopedCurrentPath cwd(tempRoot);
        expect_true(provider->save(logicalSavePath, "{\"providerRoot\":true}"),
                    "provider save should succeed from unrelated cwd");
        cwd.restore();
    }

    expect_true(std::filesystem::exists(providerSavePath), "save should be written under provider resource root");
    expect_true(!std::filesystem::exists(cwdSavePath), "save should not be written under current working directory");
    expect_true(provider->getPath(logicalSavePath) == std::filesystem::weakly_canonical(providerSavePath).string(),
                "new save should resolve through provider search roots");
    expect_true(provider->load(logicalSavePath).find("providerRoot") != std::string::npos,
                "new save should be loadable through provider");

    std::filesystem::remove(providerSavePath);
    std::filesystem::remove(providerBackupPath);
    std::filesystem::remove_all(tempRoot);
}

void test_configuration_provider_instances_do_not_share_config_cache() {
    auto resources = CResourcesProvider::getInstance();
    const auto itemsPath = std::filesystem::path(resources->getPath("config/items.json"));
    expect_true(!itemsPath.empty(), "items config should resolve before configuration provider isolation test");
    if (itemsPath.empty()) {
        return;
    }

    const auto nonce = std::chrono::steady_clock::now().time_since_epoch().count();
    const auto logicalConfigName = "unit_provider_isolation_" + std::to_string(nonce) + ".json";
    const auto tempConfigPath = itemsPath.parent_path() / logicalConfigName;
    std::filesystem::remove(tempConfigPath);

    expect_true(write_text_file(tempConfigPath, R"({"marker":"first"})"),
                "configuration provider isolation fixture should be written");
    if (!std::filesystem::exists(tempConfigPath)) {
        return;
    }

    CConfigurationProvider firstProvider(resources);
    CConfigurationProvider secondProvider(resources);

    auto firstConfig = firstProvider.getConfiguration(logicalConfigName);
    expect_true(json_string_value(firstConfig, "marker") == "first",
                "first configuration provider should load initial temp config content");

    expect_true(write_text_file(tempConfigPath, R"({"marker":"second"})"),
                "configuration provider isolation fixture should be rewritable");

    auto firstConfigAgain = firstProvider.getConfiguration(logicalConfigName);
    auto secondConfig = secondProvider.getConfiguration(logicalConfigName);
    expect_true(firstConfigAgain == firstConfig, "one provider instance should cache its own parsed config");
    expect_true(json_string_value(firstConfigAgain, "marker") == "first",
                "one provider instance should keep its cached config after the file changes");
    expect_true(json_string_value(secondConfig, "marker") == "second",
                "a separate provider instance should load fresh config content from the temp file");
    expect_true(secondConfig != firstConfig, "separate configuration providers should not share cache entries");

    std::filesystem::remove(tempConfigPath);
}

void testFileRegistrationUsesContextDocumentsAndRetainsImmutableAliases() {
    const auto resources = CResourcesProvider::getInstance();
    const auto itemsPath = std::filesystem::path(resources->getPath("config/items.json"));
    expect_true(!itemsPath.empty(), "file registration fixture must resolve the configuration directory");
    if (itemsPath.empty()) {
        return;
    }
    const auto nonce = std::to_string(std::chrono::steady_clock::now().time_since_epoch().count());
    const auto logicalPath = "unit_file_registration_" + nonce + ".json";
    const auto registeredPath = "config/" + logicalPath;
    const auto itemId = "unitFileItem" + nonce;
    const auto referenceId = "unitFileReference" + nonce;
    const auto fixturePath = itemsPath.parent_path() / logicalPath;
    struct FixtureOwner {
        std::filesystem::path path;
        ~FixtureOwner() {
            std::error_code error;
            std::filesystem::remove(path, error);
        }
    } fixture{fixturePath};
    const auto document = [&](int power) {
        return json{{itemId, {{"class", "CItem"}, {"properties", {{"power", power}}}}},
                    {referenceId, {{"ref", itemId}}}}
            .dump();
    };
    const auto sameOwner = [](const auto &left, const auto &right) {
        return !left.owner_before(right) && !right.owner_before(left);
    };
    expect_true(write_text_file(fixturePath, document(11)), "first registration document must be written");
    if (!std::filesystem::exists(fixturePath)) {
        return;
    }

    auto firstGame = CGameLoader::loadGame();
    auto firstProvider = firstGame->getConfigurationProvider();
    auto firstHandler = firstGame->getObjectHandler();
    auto firstDocument = firstProvider->getConfiguration(registeredPath);
    auto retainedEntry = firstHandler->getConfig(itemId);
    expect_true(firstDocument && retainedEntry && sameOwner(firstDocument, retainedEntry),
                "file registration must alias the immutable document owned by the game's provider");
    if (!firstDocument || !retainedEntry) {
        return;
    }
    std::weak_ptr<const json> documentLifetime = firstDocument;
    auto firstItem = firstGame->createObject<CItem>(referenceId);
    expect_true(firstItem && firstItem->getPower() == 11,
                "configured references must resolve the first session's registered document");

    expect_true(write_text_file(fixturePath, document(22)), "second registration document must replace the fixture");
    auto secondGame = CGameLoader::loadGame();
    const auto secondDocument = secondGame->getConfigurationProvider()->getConfiguration(registeredPath);
    const auto secondEntry = secondGame->getObjectHandler()->getConfig(itemId);
    expect_true(secondDocument && secondEntry && sameOwner(secondDocument, secondEntry),
                "the next session must register its own provider's immutable document");
    expect_true(secondEntry && secondEntry->at("properties").at("power").get<int>() == 22,
                "the same file path must load its rewritten value in a second game context");
    auto secondItem = secondGame->createObject<CItem>(referenceId);
    expect_true(secondItem && secondItem->getPower() == 22,
                "configured references must use the current session's object registration");
    expect_true(retainedEntry->at("properties").at("power").get<int>() == 11,
                "a later session must preserve the first immutable registration snapshot");

    expect_true(write_text_file(fixturePath, document(33)), "the compatibility-cache witness must replace the fixture");
    const auto globalDocument = CConfigurationProvider::getConfig(registeredPath);
    expect_true(globalDocument && globalDocument->at(itemId).at("properties").at("power").get<int>() == 33,
                "first-party file registration must leave the process-wide compatibility cache untouched");
    expect_true(globalDocument && !sameOwner(globalDocument, firstDocument) &&
                    !sameOwner(globalDocument, secondDocument),
                "compatibility and session providers must keep independent immutable owners");

    firstGame->getContext()->shutdown();
    firstGame.reset();
    firstHandler.reset();
    firstProvider.reset();
    firstDocument.reset();
    expect_true(!documentLifetime.expired() && retainedEntry->at("properties").at("power").get<int>() == 11,
                "retained file-registration aliases must survive shutdown of their context provider");
    retainedEntry.reset();
    expect_true(documentLifetime.expired(), "the final registration alias must release its immutable document");
}

void test_load_game_creates_context_owned_providers() {
    auto first_game = CGameLoader::loadGame();
    auto second_game = CGameLoader::loadGame();

    auto first_context = first_game->getContext();
    auto second_context = second_game->getContext();

    auto first_resources = first_context->getResourcesProvider();
    auto first_resources_from_game = first_game->getResourcesProvider();
    auto second_resources = second_game->getResourcesProvider();
    expect_true(first_resources == first_resources_from_game,
                "CGame should delegate resource provider access to CGameContext");
    expect_true(first_resources != CResourcesProvider::getInstance(),
                "context-owned resource providers should be distinct from the legacy singleton");
    expect_true(first_resources != second_resources,
                "CGameLoader::loadGame should create one resource provider instance per game context");

    auto first_configuration = first_context->getConfigurationProvider();
    auto first_configuration_from_game = first_game->getConfigurationProvider();
    auto second_configuration = second_context->getConfigurationProvider();
    expect_true(first_configuration == first_configuration_from_game,
                "CGame should delegate configuration provider access to CGameContext");
    expect_true(first_configuration != second_configuration,
                "CGameLoader::loadGame should create one configuration provider instance per game context");

    auto first_items = first_configuration->getConfiguration("items.json");
    auto second_items = second_configuration->getConfiguration("items.json");
    expect_true(first_items && second_items, "context-owned configuration providers should load config resources");
    expect_true(first_items == first_configuration->getConfiguration("items.json"),
                "context-owned configuration providers should cache configs per provider instance");
    expect_true(first_items != second_items, "separate game contexts should not share configuration provider caches");
}

void test_game_contexts_isolate_same_logical_config_id() {
    auto singletonResources = CResourcesProvider::getInstance();
    const auto itemsPath = std::filesystem::path(singletonResources->getPath("config/items.json"));
    expect_true(!itemsPath.empty(), "items config should resolve before context-owned config isolation test");
    if (itemsPath.empty()) {
        return;
    }
    const auto configRoot = itemsPath.parent_path();

    const auto nonce = std::chrono::steady_clock::now().time_since_epoch().count();
    const std::string logicalConfigId = "unit_ctx_isolation_" + std::to_string(nonce) + ".json";
    const auto configPath = configRoot / logicalConfigId;
    std::filesystem::remove(configPath);

    // Publish the same logical id with the "alpha" value and let the first game context cache it.
    expect_true(write_text_file(configPath, R"({"marker":"alpha"})"),
                "context isolation fixture should be written with the initial value");
    if (!std::filesystem::exists(configPath)) {
        return;
    }

    auto firstGame = CGameLoader::loadGame();
    auto secondGame = CGameLoader::loadGame();
    expect_true(firstGame->getConfigurationProvider() != secondGame->getConfigurationProvider(),
                "distinct game contexts must own distinct configuration providers");

    auto firstAlpha = firstGame->getConfigurationProvider()->getConfiguration(logicalConfigId);
    expect_true(json_string_value(firstAlpha, "marker") == "alpha",
                "the first game context should load the initial config value under the shared logical id");

    // Re-publish the same logical id with a different value; only a per-context cache keeps the two
    // games serving different objects for one id.
    expect_true(write_text_file(configPath, R"({"marker":"beta"})"),
                "context isolation fixture should be rewritable with a second value");

    auto secondBeta = secondGame->getConfigurationProvider()->getConfiguration(logicalConfigId);
    expect_true(json_string_value(secondBeta, "marker") == "beta",
                "a separate game context should read the current config value for the same logical id");

    // The second context's load must not be visible in, or mutate, the first context's cache.
    auto firstAlphaAgain = firstGame->getConfigurationProvider()->getConfiguration(logicalConfigId);
    expect_true(firstAlphaAgain == firstAlpha,
                "a game context should keep serving its own cached object for a given logical id");
    expect_true(json_string_value(firstAlphaAgain, "marker") == "alpha",
                "another context's load of the same id must not leak into or overwrite a context's cache");
    expect_true(firstAlpha != secondBeta,
                "two game contexts must resolve the same logical id to their own isolated objects");

    // Static compatibility behavior stays separate: neither context load primes the process-wide cache.
    auto legacyConfig = CConfigurationProvider::getConfig(logicalConfigId);
    expect_true(json_string_value(legacyConfig, "marker") == "beta",
                "context-owned loads must not populate the process-wide configuration provider cache");
    expect_true(legacyConfig != firstAlpha && legacyConfig != secondBeta,
                "the process-wide compatibility cache must stay distinct from context-owned caches");

    // Unsafe-path rejection is unchanged for context-owned resource providers.
    auto firstResources = firstGame->getResourcesProvider();
    auto secondResources = secondGame->getResourcesProvider();
    expect_true(firstResources->getPath("../config/items.json").empty(),
                "context-owned providers must keep rejecting parent-traversal resource paths");
    expect_true(secondResources->getPath("/etc/passwd").empty(),
                "context-owned providers must keep rejecting absolute resource paths");
    expect_true(!firstResources->getPath("config/items.json").empty(),
                "context-owned providers must keep resolving safe in-root resource paths");

    std::filesystem::remove(configPath);
}

void test_map_load_resolves_through_context_owned_providers() {
    auto singletonResources = CResourcesProvider::getInstance();
    const auto itemsPath = std::filesystem::path(singletonResources->getPath("config/items.json"));
    expect_true(!itemsPath.empty(), "items config should resolve before context-owned map load test");
    if (itemsPath.empty()) {
        return;
    }
    const auto resourceRoot = itemsPath.parent_path().parent_path();

    const auto nonce = std::chrono::steady_clock::now().time_since_epoch().count();
    const std::string mapName = "unit_ctx_map_" + std::to_string(nonce);
    const auto mapDir = resourceRoot / "maps" / mapName;
    std::filesystem::create_directories(mapDir);
    const auto mapConfigPath = mapDir / "map.json";
    const std::string logicalMapConfig = "maps/" + mapName + "/map.json";

    expect_true(write_text_file(mapConfigPath, R"({"marker":"first","properties":{"x":0,"y":0,"z":0},"layers":[]})"),
                "temporary map fixture should be written");
    if (!std::filesystem::exists(mapConfigPath)) {
        std::filesystem::remove_all(mapDir);
        return;
    }

    auto game = CGameLoader::loadGame();
    expect_true(game->getResourcesProvider() != singletonResources,
                "map load test should run against a context-owned resource provider");

    auto map = CMapLoader::loadNewMap(game, mapName);
    expect_true(map && map->getMapName() == mapName,
                "loadNewMap should load the authored map through the game's provider instances");

    // Rewrite the fixture: only a cache primed while loadNewMap ran keeps the original content, so
    // the assertions below can tell exactly which provider instance the load path went through.
    expect_true(write_text_file(mapConfigPath, R"({"marker":"second","properties":{"x":0,"y":0,"z":0},"layers":[]})"),
                "temporary map fixture should be rewritable");

    auto cachedConfig = game->getConfigurationProvider()->getConfiguration(logicalMapConfig);
    expect_true(json_string_value(cachedConfig, "marker") == "first",
                "loadNewMap should prime the game's own configuration provider cache");

    CConfigurationProvider explicitProvider(game->getResourcesProvider());
    auto freshConfig = explicitProvider.getConfiguration(logicalMapConfig);
    expect_true(json_string_value(freshConfig, "marker") == "second",
                "an explicitly-passed provider instance should load the map config independently");

    auto legacyConfig = CConfigurationProvider::getConfig(logicalMapConfig);
    expect_true(json_string_value(legacyConfig, "marker") == "second",
                "map load must not populate the process-wide configuration provider cache");

    std::filesystem::remove_all(mapDir);
}

void test_resource_plugin_trust_boundary_rejects_escapes() {
    auto provider = CResourcesProvider::getInstance();
    const auto itemsPath = std::filesystem::path(provider->getPath("config/items.json"));
    expect_true(!itemsPath.empty(), "items config should resolve before trust-boundary test");
    if (itemsPath.empty()) {
        return;
    }
    const auto resourceRoot = itemsPath.parent_path().parent_path();

    // Untrusted: absolute and parent-traversal resource reads must be rejected by the boundary.
    expect_true(provider->getPath("/etc/passwd").empty(), "absolute resource paths must be rejected");
    expect_true(provider->getPath("../config/items.json").empty(), "parent-traversal resource paths must be rejected");

    // Untrusted: a symlink inside the resource root that points outside it must be rejected even
    // though it lexically lives under the root, because getPath canonicalizes (follows symlinks)
    // before checking containment.
    const auto nonce = std::chrono::steady_clock::now().time_since_epoch().count();
    const auto outsideDir =
        std::filesystem::temp_directory_path() / ("trust-boundary-outside-" + std::to_string(nonce));
    std::error_code errorCode;
    std::filesystem::create_directories(outsideDir, errorCode);
    const auto outsideFile = outsideDir / "secret.json";
    expect_true(write_text_file(outsideFile, R"({"secret":true})"), "out-of-root fixture should be written");

    const std::string logicalLink = "config/trust_boundary_escape_" + std::to_string(nonce) + ".json";
    const auto linkPath = resourceRoot / logicalLink;
    std::filesystem::create_symlink(outsideFile, linkPath, errorCode);
    if (!errorCode) {
        expect_true(provider->getPath(logicalLink).empty(),
                    "symlink escaping the resource root must be rejected by getPath");
        expect_true(provider->load(logicalLink).empty(),
                    "symlink escaping the resource root must not be readable through load");
    }
    std::filesystem::remove(linkPath, errorCode);
    std::filesystem::remove_all(outsideDir, errorCode);

    // Untrusted: Python plugin/script loads outside the trusted plugin/map roots must be refused
    // before any code is executed. The trust-boundary decision (isTrustedPluginPath) is the
    // security-relevant behavior, so assert it directly -- loadPlugin executing plugin code needs
    // the _game pybind bindings, which this game_core unit-test binary does not link, so its return
    // value cannot distinguish a boundary rejection from a runtime failure here.
    auto game = CGameLoader::loadGame();
    for (const std::string &untrusted : {std::string("../evil.py"), std::string("/tmp/evil.py"),
                                         std::string("config/items.json"), std::string("plugins/../../escape.py")}) {
        expect_true(!CPluginLoader::isTrustedPluginPath(untrusted),
                    "paths outside the trusted plugin roots must not be trusted");
        expect_true(!CPluginLoader::loadPlugin(game, untrusted),
                    "untrusted plugin paths must be rejected before execution");
    }

    // Trusted: an in-root plugin path under plugins/ is accepted by the boundary. Its actual
    // execution is exercised by the gameplay suites that run with the real _game module.
    const std::string trustedPluginLogical = "plugins/trust_boundary_ok_" + std::to_string(nonce) + ".py";
    expect_true(CPluginLoader::isTrustedPluginPath(trustedPluginLogical),
                "an in-root plugin path under plugins/ must be trusted by the boundary");
}

void test_two_game_contexts_isolate_provider_cache_and_object_config() {
    // Two independent game sessions. SUBSTORY_01/02/03 moved the resources/configuration providers
    // onto CGameContext, so each game must resolve content through its OWN provider and cache rather
    // than through the process-wide compatibility singletons.
    auto firstGame = CGameLoader::loadGame();
    auto secondGame = CGameLoader::loadGame();

    auto firstResources = firstGame->getResourcesProvider();
    auto secondResources = secondGame->getResourcesProvider();
    expect_true(firstResources && secondResources, "both game contexts should expose resources providers");
    expect_true(firstResources != secondResources,
                "each game context should own a distinct resources provider instance");
    expect_true(firstResources != CResourcesProvider::getInstance(),
                "context-owned resources providers must not be the process-wide singleton");
    expect_true(secondResources != CResourcesProvider::getInstance(),
                "context-owned resources providers must not be the process-wide singleton");

    auto firstConfiguration = firstGame->getConfigurationProvider();
    auto secondConfiguration = secondGame->getConfigurationProvider();
    expect_true(firstConfiguration != secondConfiguration,
                "each game context should own a distinct configuration provider instance");

    // Register the SAME logical config id with DIFFERENT temp-file content, one value per game. The
    // fixture lives directly under config/ so getConfiguration routes it through CConfigResourceLoader.
    const auto itemsPath = std::filesystem::path(firstResources->getPath("config/items.json"));
    expect_true(!itemsPath.empty(), "items config should resolve before game-scoped provider isolation test");
    if (itemsPath.empty()) {
        return;
    }
    const auto nonce = std::chrono::steady_clock::now().time_since_epoch().count();
    const auto logicalConfigName = "unit_game_scoped_provider_" + std::to_string(nonce) + ".json";
    const auto tempConfigPath = itemsPath.parent_path() / logicalConfigName;
    std::filesystem::remove(tempConfigPath);

    expect_true(write_text_file(tempConfigPath, R"({"marker":"first"})"),
                "game-scoped provider isolation fixture should be written");
    if (!std::filesystem::exists(tempConfigPath)) {
        return;
    }

    auto firstConfig = firstConfiguration->getConfiguration(logicalConfigName);
    expect_true(json_string_value(firstConfig, "marker") == "first",
                "the first game provider should cache the initial temp config content");

    // Rewrite the fixture: only the game whose provider already cached it keeps the original value, so
    // each assertion pins down exactly which game-scoped cache served the request.
    expect_true(write_text_file(tempConfigPath, R"({"marker":"second"})"),
                "game-scoped provider isolation fixture should be rewritable");

    auto secondConfig = secondConfiguration->getConfiguration(logicalConfigName);
    auto firstConfigAgain = firstConfiguration->getConfiguration(logicalConfigName);
    expect_true(firstConfigAgain == firstConfig, "a game provider should return its own cached config entry");
    expect_true(json_string_value(firstConfigAgain, "marker") == "first",
                "the first game provider should keep its own cached value after the file changes");
    expect_true(json_string_value(secondConfig, "marker") == "second",
                "the second game provider should load its own fresh value from the temp file");
    expect_true(secondConfig != firstConfig, "separate game providers must not share configuration cache entries");

    // The process-wide compatibility singleton must not have been populated by either game session:
    // asking it now reads the current on-disk value ("second"), never the first game's cached "first".
    auto singletonConfig = CConfigurationProvider::getConfig(logicalConfigName);
    expect_true(json_string_value(singletonConfig, "marker") == "second",
                "the process-wide configuration singleton must load independently of the game caches");
    expect_true(singletonConfig != firstConfig,
                "game providers must not populate the process-wide configuration singleton");

    std::filesystem::remove(tempConfigPath);

    // Object-construction path: register the SAME logical object id in each game's own object handler
    // with a DIFFERENT value, then build it from each game and assert each resolves its own config.
    const auto objectTypeId = "unit_game_scoped_item_" + std::to_string(nonce);
    auto firstItemConfig = std::make_shared<json>();
    (*firstItemConfig)["class"] = "CItem";
    (*firstItemConfig)["properties"]["power"] = 11;
    firstGame->getObjectHandler()->registerConfig(objectTypeId, firstItemConfig);

    auto secondItemConfig = std::make_shared<json>();
    (*secondItemConfig)["class"] = "CItem";
    (*secondItemConfig)["properties"]["power"] = 22;
    secondGame->getObjectHandler()->registerConfig(objectTypeId, secondItemConfig);

    expect_true(firstGame->getObjectHandler() != secondGame->getObjectHandler(),
                "each game context should own a distinct object handler instance");
    expect_true(firstGame->getObjectHandler()->getConfig(objectTypeId)->dump() == firstItemConfig->dump(),
                "the first game object handler should return only its own registered config");
    expect_true(secondGame->getObjectHandler()->getConfig(objectTypeId)->dump() == secondItemConfig->dump(),
                "the second game object handler should return only its own registered config");

    auto firstItem = firstGame->createObject<CItem>(objectTypeId);
    auto secondItem = secondGame->createObject<CItem>(objectTypeId);
    expect_true(firstItem && secondItem, "both games should build the configured object through their own handler");
    expect_true(firstItem && firstItem->getPower() == 11,
                "the first game should build the object from its own game-scoped config");
    expect_true(secondItem && secondItem->getPower() == 22,
                "the second game should build the object from its own game-scoped config");

    // Unsafe-path rejection is unchanged for context-owned providers.
    expect_true(firstResources->getPath("").empty(), "context-owned providers must reject empty resource paths");
    expect_true(firstResources->getPath("../config/items.json").empty(),
                "context-owned providers must reject parent-traversal resource paths");
    expect_true(firstResources->getPath("/etc/passwd").empty(),
                "context-owned providers must reject absolute resource paths");
}

void test_scoped_search_roots_resolve_active_map_assets() {
    // Two maps register the SAME logical filename under DIFFERENT scoped roots; the active scope must
    // decide which physical file resolves. A bare scoped filename must never resolve through the base
    // (process-wide) search path, so nothing here can collide with the real resource tree.
    const auto nonce = std::to_string(std::chrono::steady_clock::now().time_since_epoch().count());
    const std::string assetName = "scoped_asset_" + nonce + ".txt";

    const auto tempRootA = std::filesystem::temp_directory_path() / ("scoped-root-a-" + nonce);
    const auto tempRootB = std::filesystem::temp_directory_path() / ("scoped-root-b-" + nonce);
    std::error_code errorCode;
    std::filesystem::create_directories(tempRootA, errorCode);
    std::filesystem::create_directories(tempRootB, errorCode);
    expect_true(write_text_file(tempRootA / assetName, "A"), "scoped root A fixture should be written");
    expect_true(write_text_file(tempRootB / assetName, "B"), "scoped root B fixture should be written");

    const auto canonicalRootA = std::filesystem::weakly_canonical(tempRootA, errorCode).string();
    const auto canonicalRootB = std::filesystem::weakly_canonical(tempRootB, errorCode).string();

    auto provider = std::make_shared<CResourcesProvider>();

    // Nothing is active yet, so a bare scoped filename must not resolve at the base search path.
    expect_true(provider->getPath(assetName).empty(), "scoped asset must not resolve at base search path");

    provider->addScopedRoot("mapA", tempRootA.string());
    provider->addScopedRoot("mapB", tempRootB.string());
    auto roots = provider->getScopedRoots();
    expect_true(std::find(roots.begin(), roots.end(), canonicalRootA) != roots.end(),
                "getScopedRoots should list the canonical root of mapA");
    expect_true(std::find(roots.begin(), roots.end(), canonicalRootB) != roots.end(),
                "getScopedRoots should list the canonical root of mapB");

    // Registered but inactive scopes must not change base resolution.
    expect_true(provider->getPath(assetName).empty(), "scoped asset must not resolve while no scope is active");

    provider->setActiveScope("mapA");
    const auto resolvedA = provider->getPath(assetName);
    expect_true(!resolvedA.empty(), "active scope mapA should resolve the scoped asset");
    expect_true(std::filesystem::weakly_canonical(std::filesystem::path(resolvedA).parent_path(), errorCode).string() ==
                    canonicalRootA,
                "active scope mapA should resolve the asset inside tempRootA");
    {
        std::ifstream stream(resolvedA);
        std::string contents((std::istreambuf_iterator<char>(stream)), std::istreambuf_iterator<char>());
        expect_true(contents == "A", "active scope mapA should read the tempRootA copy of the asset");
    }

    provider->setActiveScope("mapB");
    const auto resolvedB = provider->getPath(assetName);
    expect_true(!resolvedB.empty(), "active scope mapB should resolve the scoped asset");
    expect_true(std::filesystem::weakly_canonical(std::filesystem::path(resolvedB).parent_path(), errorCode).string() ==
                    canonicalRootB,
                "active scope mapB should resolve the asset inside tempRootB");
    {
        std::ifstream stream(resolvedB);
        std::string contents((std::istreambuf_iterator<char>(stream)), std::istreambuf_iterator<char>());
        expect_true(contents == "B", "active scope mapB should read the tempRootB copy of the asset");
    }

    // Security: an active scope must never relax the traversal/absolute guards.
    expect_true(provider->getPath("../escape.txt").empty(),
                "parent-traversal paths must be rejected even with an active scope");
    expect_true(provider->getPath("/etc/passwd").empty(), "absolute paths must be rejected even with an active scope");

    // Ref-counting: a second add keeps the root alive across one release.
    provider->addScopedRoot("mapA", tempRootA.string());
    provider->releaseScopedRoot("mapA");
    provider->setActiveScope("mapA");
    expect_true(!provider->getPath(assetName).empty(), "mapA should still resolve while its refcount is positive");

    provider->releaseScopedRoot("mapA");
    auto rootsAfterRelease = provider->getScopedRoots();
    expect_true(std::find(rootsAfterRelease.begin(), rootsAfterRelease.end(), canonicalRootA) ==
                    rootsAfterRelease.end(),
                "mapA root should be dropped once its refcount reaches zero");
    expect_true(provider->getActiveScope().empty(), "releasing the active scope to zero should clear the active scope");
    expect_true(provider->getPath(assetName).empty(), "mapA asset must not resolve after its scope is dropped");

    std::filesystem::remove_all(tempRootA, errorCode);
    std::filesystem::remove_all(tempRootB, errorCode);
}

void test_base_search_path_resolution_bypasses_active_map_scope() {
    const auto nonce = std::to_string(std::chrono::steady_clock::now().time_since_epoch().count());
    const auto tempRoot = std::filesystem::temp_directory_path() / ("scoped-resource-root-" + nonce);
    const auto logicalPlugin = "plugins/scoped_payload_" + nonce + ".py";
    const auto scopedPlugin = tempRoot / logicalPlugin;
    std::error_code errorCode;
    std::filesystem::create_directories(scopedPlugin.parent_path(), errorCode);
    expect_true(write_text_file(scopedPlugin, "map-local Python resource"),
                "map-local scoped resource fixture should be written");
    std::filesystem::create_directories(tempRoot / "config", errorCode);
    expect_true(write_text_file(tempRoot / "config" / "items.json", "map-local config"),
                "scoped config shadow fixture should be written");

    auto provider = std::make_shared<CResourcesProvider>();
    provider->addScopedRoot("map", tempRoot.string());
    provider->setActiveScope("map");

    expect_true(!provider->getPath(logicalPlugin).empty(),
                "ordinary scoped lookup should still resolve map-local plugin-shaped assets");
    expect_true(provider->getPathFromBaseSearchPath(logicalPlugin).empty(),
                "base resource lookup must bypass active map scopes");
    expect_true(provider->getPathFromBaseSearchPath("../" + logicalPlugin).empty(),
                "base resource lookup must reject traversal paths");
    expect_true(provider->getPathFromBaseSearchPath(scopedPlugin.string()).empty(),
                "base resource lookup must reject absolute paths");

    const auto packagedResource = provider->getPathFromBaseSearchPath("config/items.json");
    expect_true(!packagedResource.empty(), "trusted lookup must still resolve packaged resources");
    expect_true(packagedResource == provider->getPath("config/items.json"),
                "ordinary lookup must retain base-first precedence with an active scope");

    std::filesystem::remove_all(tempRoot, errorCode);
}

void test_map_load_activates_scope_for_map_local_assets() {
    // Loading a map must register and activate that map's directory as a scoped search root, so a
    // map-local asset (e.g. an animation frame declared by a bare name) resolves through the active
    // scope while global assets keep resolving through the base search path. This is what the
    // animation/texture cache relies on, since both resolve through the game's resources provider.
    auto singletonResources = CResourcesProvider::getInstance();
    const auto itemsPath = std::filesystem::path(singletonResources->getPath("config/items.json"));
    expect_true(!itemsPath.empty(), "items config should resolve before the map-local asset scope test");
    if (itemsPath.empty()) {
        return;
    }
    const auto resourceRoot = itemsPath.parent_path().parent_path();

    const auto nonce = std::chrono::steady_clock::now().time_since_epoch().count();
    const std::string mapName = "unit_scope_map_" + std::to_string(nonce);
    const auto mapDir = resourceRoot / "maps" / mapName;
    std::filesystem::create_directories(mapDir);
    const auto mapConfigPath = mapDir / "map.json";
    const std::string localAssetName = "unit_scope_sprite_" + std::to_string(nonce) + ".png";
    const auto localAssetPath = mapDir / localAssetName;

    const bool fixtureWritten =
        write_text_file(mapConfigPath, R"({"marker":"scope","properties":{"x":0,"y":0,"z":0},"layers":[]})") &&
        write_text_file(localAssetPath, "png");
    expect_true(fixtureWritten, "temporary map fixture and map-local asset should be written");
    if (!std::filesystem::exists(mapConfigPath) || !std::filesystem::exists(localAssetPath)) {
        std::filesystem::remove_all(mapDir);
        return;
    }

    auto game = CGameLoader::loadGame();
    auto provider = game->getResourcesProvider();

    // Before the map loads, the map-local asset must NOT resolve by its bare name (no active scope).
    expect_true(provider->getPath(localAssetName).empty(),
                "a map-local asset must not resolve by bare name before its map is loaded");

    auto map = CMapLoader::loadNewMap(game, mapName);
    expect_true(map && map->getMapName() == mapName, "loadNewMap should load the authored map");

    expect_true(provider->getActiveScope() == mapName, "loadNewMap should activate the loaded map's scope");

    // The map-local asset now resolves by its bare name, inside the map directory.
    const auto resolvedLocal = provider->getPath(localAssetName);
    expect_true(!resolvedLocal.empty(), "the map-local asset should resolve through the active map scope");
    std::error_code errorCode;
    expect_true(std::filesystem::weakly_canonical(std::filesystem::path(resolvedLocal).parent_path(), errorCode) ==
                    std::filesystem::weakly_canonical(mapDir, errorCode),
                "the map-local asset should resolve inside the loaded map's directory");

    // Global assets keep their precedence: a base-path asset still resolves after a scope is active.
    expect_true(!provider->getPath("config/items.json").empty(),
                "global assets must still resolve through the base search path with a map scope active");

    auto otherInstance = CMapLoader::loadNewMap(game, mapName);
    expect_true(otherInstance && otherInstance != map && provider->getScopedRoots().size() == 1,
                "two map instances must share one canonical root");
    game->setMap(map);
    otherInstance.reset();
    expect_true(provider->getPath(localAssetName) == resolvedLocal, "the retained instance still owns its scope");
    const auto sessions = game->getContext()->getMapSessionStore();
    sessions->put(map, "camp");
    game->setMap(nullptr);
    map.reset();
    expect_true(provider->getScopedRoots().size() == 1, "an inactive cached map must keep its resource root");
    game->setMap(sessions->get(mapName, "camp"));
    expect_true(provider->getPath(localAssetName) == resolvedLocal,
                "revisiting a cached instance must also reactivate its local resources");
    game->setMap(nullptr);
    expect_true(sessions->evict(mapName, "camp"), "the last session can be evicted");
    expect_true(provider->getScopedRoots().empty(), "releasing the last loaded map must unregister its root");

    std::filesystem::remove_all(mapDir);
}

void test_failed_save_restore_preserves_resource_scope() {
    auto game = CGameLoader::loadGame();
    auto provider = game->getResourcesProvider();
    const auto configPath = std::filesystem::path(provider->getPath("config/items.json"));
    expect_true(!configPath.empty(), "resource root must exist for failed-save scope regression");
    if (configPath.empty()) {
        return;
    }
    const auto resourceRoot = configPath.parent_path().parent_path();
    const auto nonce = std::to_string(std::chrono::steady_clock::now().time_since_epoch().count());
    const std::string mapA = "unit_active_scope_" + nonce;
    const std::string mapB = "unit_rejected_scope_" + nonce;
    const auto directoryA = resourceRoot / "maps" / mapA;
    const auto directoryB = resourceRoot / "maps" / mapB;
    const std::string asset = "scope_asset_" + nonce + ".txt";
    std::filesystem::create_directories(directoryA);
    std::filesystem::create_directories(directoryB);
    const auto mapConfig = R"({"properties":{"x":0,"y":0,"z":0},"layers":[]})";
    expect_true(write_text_file(directoryA / "map.json", mapConfig) &&
                    write_text_file(directoryB / "map.json", mapConfig) &&
                    write_text_file(directoryA / asset, "active") && write_text_file(directoryB / asset, "rejected"),
                "failed-save scope fixtures must be written");
    auto activeMap = CMapLoader::loadNewMap(game, mapA);
    game->setMap(activeMap);
    const std::string slot = "scope-failure-" + nonce;
    const auto rootsBeforeRestore = provider->getScopedRoots();
    auto snapshot = std::make_shared<json>(
        json{{"class", "CMap"},
             {"properties", {{"mapName", mapB}, {"objects", json::array({json{{"class", "MissingScopeActor"}}})}}}});
    auto envelope = CSaveFormat::buildEnvelope(snapshot, mapB);
    expect_true(envelope.has_value(), "failing save must pass envelope validation before deserialization");
    if (envelope) {
        expect_true(provider->save(CSaveFormat::primaryPath(slot), *envelope), "failed-save fixture must be saved");
        CGameLoader::loadSavedGame(game, slot);
        expect_true(game->getMap() == activeMap, "rejected save must preserve the active map");
        expect_true(provider->getActiveScope() == mapA, "rejected save must preserve the active asset scope");
        expect_true(provider->load(asset) == "active", "rejected save must still resolve active-map local assets");
        expect_true(provider->getScopedRoots() == rootsBeforeRestore, "a rejected save must not leak its map root");
        const auto savePath = provider->getPath(CSaveFormat::primaryPath(slot));
        if (!savePath.empty()) {
            std::filesystem::remove(savePath);
        }
    }
    std::filesystem::remove_all(directoryA);
    std::filesystem::remove_all(directoryB);
}

void testRegistrationTransactionsPreserveNestedOwnershipAndNavigationRevisions() {
    auto handler = std::make_shared<CObjectHandler>();
    const auto factory = [](const std::string &label) {
        return [label] {
            auto object = std::make_shared<CEvent>();
            object->setLabel(label);
            return object;
        };
    };
    auto original = std::make_shared<const json>(json{{"class", "StartEvent"}});
    handler->beginMapScriptScope();
    handler->registerType("StartEvent", factory("source"));
    handler->registerConfig("start", original);
    const auto revision = handler->getNavigationConfigRevision();
    {
        CObjectHandler::RegistrationTransaction outer(handler);
        handler->registerType("StartEvent", factory("outer"));
        {
            CObjectHandler::RegistrationTransaction inner(handler);
            handler->registerType("StartEvent", factory("inner"));
            handler->registerConfig("start", std::make_shared<const json>(json{{"class", "CEvent"}}));
            handler->registerType("TemporaryType", factory("temporary"));
            handler->endMapScriptScope();
        }
        expect_true(outer.isCurrent() && handler->getType("StartEvent")->getLabel() == "outer",
                    "failed nested registration restores its parent operation and factory");
        expect_true(!handler->getType("TemporaryType"),
                    "failed nested registration removes destination-only factories");
        handler->registerType("StartEvent", factory("restored scope"));
        expect_true(handler->getType("StartEvent")->getLabel() == "restored scope",
                    "rollback restores the active map-script registration flag");
    }
    expect_true(handler->getType("StartEvent")->getLabel() == "source" && handler->getConfig("start") == original,
                "failed outer registration restores the original factory and immutable config owner");
    expect_true(handler->getNavigationConfigRevision() > revision,
                "registration rollback invalidates navigation without reusing a previous revision");
    {
        CObjectHandler::RegistrationTransaction outer(handler);
        handler->registerType("StartEvent", factory("older"));
        {
            CObjectHandler::RegistrationTransaction inner(handler);
            handler->registerType("StartEvent", factory("newer"));
            handler->registerConfig("newerOnly", original);
            expect_true(inner.commit(), "current nested registration can commit");
        }
        expect_true(!outer.isCurrent() && !outer.commit(), "committed nested registration supersedes an older scope");
    }
    expect_true(handler->getType("StartEvent")->getLabel() == "newer" && handler->getConfig("newerOnly") == original,
                "superseded registration rollback cannot overwrite a newer committed owner");
    handler->endMapScriptScope();
    {
        CObjectHandler::RegistrationTransaction transaction(handler, [] { return false; });
        handler->registerConfig("externalOwner", original);
    }
    expect_true(handler->getConfig("externalOwner") == original,
                "an operation whose scene ownership changed cannot roll back another owner's registrations");

    auto tileHandler = std::make_shared<CObjectHandler>();
    tileHandler->registerType("CTile", [] { return std::make_shared<CTile>(); });
    auto tileConfig = std::make_shared<const json>(json{{"class", "CTile"}, {"properties", {{"canStep", true}}}});
    tileHandler->registerConfig("tile", tileConfig);
    expect_true(!tileHandler->getStaticTileNavigation("tile"), "an untrusted tile factory disables static navigation");
    auto nativeHandler = std::make_shared<CObjectHandler>();
    {
        CObjectHandler::RegistrationTransaction transaction(nativeHandler);
        nativeHandler->registerNativeType("CTile", [] { return std::make_shared<CTile>(); });
        nativeHandler->registerConfig("tile", tileConfig);
        expect_true(nativeHandler->getStaticTileNavigation("tile").has_value(), "native tile factory enables metadata");
    }
    nativeHandler->registerType("CTile", [] { return std::make_shared<CTile>(); });
    nativeHandler->registerConfig("tile", tileConfig);
    expect_true(!nativeHandler->getStaticTileNavigation("tile"),
                "rollback restores the native tile trust flag along with the factory tables");
}

void testFailedSavedMapRegistrationsRollBackAndBackupCommits() {
    auto game = CGameLoader::loadGame();
    auto provider = game->getResourcesProvider();
    auto handler = game->getObjectHandler();
    const auto configPath = std::filesystem::path(provider->getPath("config/items.json"));
    expect_true(!configPath.empty(), "resource root must exist for saved registration rollback regression");
    if (configPath.empty())
        return;
    const auto nonce = std::to_string(std::chrono::steady_clock::now().time_since_epoch().count());
    const std::string sourceName = "unit_registration_source_" + nonce;
    const std::string destinationName = "unit_registration_destination_" + nonce;
    const auto mapsRoot = configPath.parent_path().parent_path() / "maps";
    const auto sourceDirectory = mapsRoot / sourceName;
    const auto destinationDirectory = mapsRoot / destinationName;
    std::filesystem::create_directories(sourceDirectory);
    std::filesystem::create_directories(destinationDirectory);
    const auto mapConfig = R"({"properties":{"x":0,"y":0,"z":0},"layers":[]})";
    const std::string slot = "registration-rollback-" + nonce;
    const auto cleanup = [&] {
        for (const auto &path : {CSaveFormat::primaryPath(slot), CSaveFormat::backupPath(slot)}) {
            const auto resolved = provider->getPath(path);
            if (!resolved.empty())
                std::filesystem::remove(resolved);
        }
        for (const auto &path :
             {sourceDirectory / "map.json", destinationDirectory / "map.json", destinationDirectory / "config.json"})
            std::filesystem::remove(path);
        std::filesystem::remove(sourceDirectory);
        std::filesystem::remove(destinationDirectory);
    };
    const bool written = write_text_file(sourceDirectory / "map.json", mapConfig) &&
                         write_text_file(destinationDirectory / "map.json", mapConfig) &&
                         write_text_file(destinationDirectory / "config.json",
                                         R"({"sourceStart":{"class":"StartEvent","properties":{"label":"destination"}},
                                              "destinationOnlyConfig":{"class":"CEvent"}})");
    expect_true(written, "saved registration fixtures must be written");
    if (!written) {
        cleanup();
        return;
    }
    auto sourceMap = CMapLoader::loadNewMap(game, sourceName);
    game->setMap(sourceMap);
    auto sourcePlayer = game->createObject<CPlayer>("Warrior");
    sourceMap->attachPlayer(sourcePlayer);
    auto original =
        std::make_shared<const json>(json{{"class", "StartEvent"}, {"properties", {{"label", "source config"}}}});
    const auto sourceFactory = [] {
        auto object = std::make_shared<CEvent>();
        object->setLabel("source factory");
        return object;
    };
    handler->beginMapScriptScope();
    handler->registerType("StartEvent", sourceFactory);
    handler->endMapScriptScope();
    handler->registerConfig("sourceStart", original);
    std::weak_ptr<CObjectHandler> weakHandler = handler;
    auto reentrantLoad = std::make_shared<std::function<void()>>();
    handler->registerType("RegistrationProbe", [weakHandler, reentrantLoad] {
        auto current = weakHandler.lock();
        current->beginMapScriptScope();
        current->registerType("StartEvent", [] {
            auto object = std::make_shared<CEvent>();
            object->setLabel("destination factory");
            return object;
        });
        current->registerType("DestinationOnlyType", [] { return std::make_shared<CEvent>(); });
        current->endMapScriptScope();
        if (*reentrantLoad)
            (*reentrantLoad)();
        return std::make_shared<CEvent>();
    });
    auto makeSnapshot = [&](bool invalid) {
        auto objects = json::array({json{{"class", "RegistrationProbe"}, {"properties", {{"name", "probe"}}}},
                                    json{{"class", "CPlayer"}, {"properties", {{"name", "player"}}}}});
        if (invalid)
            objects[objects.size()] = json{{"class", "MissingRegistrationActor"}};
        return std::make_shared<json>(
            json{{"class", "CMap"}, {"properties", {{"mapName", destinationName}, {"objects", objects}}}});
    };
    auto rejected = CSaveFormat::buildEnvelope(makeSnapshot(true), destinationName);
    auto accepted = CSaveFormat::buildEnvelope(makeSnapshot(false), destinationName);
    expect_true(rejected && accepted, "both registration fixtures must pass envelope validation");
    if (!rejected || !accepted) {
        cleanup();
        return;
    }
    const auto before = handler->getNavigationConfigRevision();
    expect_true(provider->save(CSaveFormat::primaryPath(slot), *rejected),
                "invalid primary must be saved without backup");
    CGameLoader::loadSavedGame(game, slot);
    expect_true(game->getMap() == sourceMap && sourceMap->getPlayer() == sourcePlayer &&
                    provider->getActiveScope() == sourceName,
                "failed strict construction preserves the original active map, player and asset scope");
    expect_true(handler->getConfig("sourceStart") == original &&
                    handler->getType("StartEvent")->getLabel() == "source factory",
                "failed saved-map construction restores immutable config identity and the source StartEvent factory");
    expect_true(!handler->getConfig("destinationOnlyConfig") && !handler->getType("DestinationOnlyType"),
                "failed saved-map construction removes destination-only configurations and factories");
    expect_true(!handler->getConfig(CSaveFormat::savedMapConfigKey(slot)) &&
                    handler->getNavigationConfigRevision() > before,
                "failed save clears its temporary config and invalidates navigation monotonically");

    auto missingPlayer = makeSnapshot(false);
    (*missingPlayer)["properties"]["objects"] =
        json::array({json{{"class", "RegistrationProbe"}, {"properties", {{"name", "probe"}}}}});
    auto rehydrationFailure = CSaveFormat::buildEnvelope(missingPlayer, destinationName);
    expect_true(rehydrationFailure && provider->save(CSaveFormat::primaryPath(slot), *rehydrationFailure),
                "valid-shaped map without a player must reach rehydration");
    CGameLoader::loadSavedGame(game, slot);
    expect_true(game->getMap() == sourceMap && provider->getActiveScope() == sourceName &&
                    handler->getConfig("sourceStart") == original &&
                    handler->getType("StartEvent")->getLabel() == "source factory" &&
                    !handler->getConfig("destinationOnlyConfig") && !handler->getType("DestinationOnlyType"),
                "failed player rehydration rolls back the same registration tables as strict construction failure");

    expect_true(provider->save(CSaveFormat::primaryPath(slot), *accepted), "valid primary must be saved");
    CGameLoader::loadSavedGame(game, slot);
    expect_true(game->getMap() != sourceMap && game->getMap()->getMapName() == destinationName &&
                    provider->getActiveScope() == destinationName,
                "successful strict construction commits the destination map and asset scope");
    expect_true(handler->getType("StartEvent")->getLabel() == "destination factory" &&
                    handler->getConfig("sourceStart") != original && handler->getConfig("destinationOnlyConfig") &&
                    handler->getType("DestinationOnlyType") &&
                    !handler->getConfig(CSaveFormat::savedMapConfigKey(slot)),
                "successful load commits destination registrations and clears its temporary save config");

    game->setMap(sourceMap);
    handler->beginMapScriptScope();
    handler->registerType("StartEvent", sourceFactory);
    handler->endMapScriptScope();
    handler->registerConfig("sourceStart", original);
    expect_true(provider->save(CSaveFormat::primaryPath(slot), *rejected) &&
                    provider->save(CSaveFormat::backupPath(slot), *accepted),
                "invalid primary and valid backup must be saved");
    CGameLoader::loadSavedGame(game, slot);
    expect_true(game->getMap() != sourceMap && game->getMap()->getMapName() == destinationName &&
                    handler->getType("StartEvent")->getLabel() == "destination factory" &&
                    handler->getConfig("sourceStart") != original && provider->getActiveScope() == destinationName,
                "primary rollback allows backup recovery to commit its own destination registrations");
    const auto repaired = CSaveFormat::decodeDocument(provider->loadJson(CSaveFormat::primaryPath(slot)));
    expect_true(repaired && repaired->snapshot->dump() == (*accepted)->at("snapshot").dump(),
                "successful backup recovery repairs the primary using the accepted document");

    game->setMap(sourceMap);
    auto newerMap = game->createObject<CMap>();
    newerMap->setMapName(sourceName);
    auto newerConfig = std::make_shared<const json>(json{{"class", "CEvent"}});
    std::weak_ptr<CGame> weakGame = game;
    *reentrantLoad = [weakHandler, weakGame, newerMap, newerConfig] {
        auto current = weakHandler.lock();
        CObjectHandler::RegistrationTransaction newer(current);
        current->beginMapScriptScope();
        current->registerType("StartEvent", [] {
            auto object = std::make_shared<CEvent>();
            object->setLabel("newer factory");
            return object;
        });
        current->endMapScriptScope();
        current->registerConfig("sourceStart", newerConfig);
        newer.commit();
        auto owner = weakGame.lock();
        owner->setMap(newerMap);
        owner->getContext()->advanceTransitionGeneration();
    };
    expect_true(provider->save(CSaveFormat::primaryPath(slot), *rejected), "superseded primary fixture must be saved");
    CGameLoader::loadSavedGame(game, slot);
    expect_true(game->getMap() == newerMap && handler->getConfig("sourceStart") == newerConfig &&
                    handler->getType("StartEvent")->getLabel() == "newer factory" &&
                    provider->getActiveScope() == sourceName &&
                    !handler->getConfig(CSaveFormat::savedMapConfigKey(slot)),
                "a reentrant committed scene is preserved without rolling back or retrying the older load's backup");
    *reentrantLoad = {};
    cleanup();
}

} // namespace

int main() {
    pybind11::scoped_interpreter guard{};

    test_manifest_scopes_control_plugin_auto_discovery();
    test_manifest_exclusions_require_trusted_script_paths();
    test_resource_provider_paths_and_config_loader();
    testImmutableObjectConfigurationsKeepTheirDocumentOwner();
    test_resource_provider_save_uses_provider_root_when_cwd_changes();
    test_configuration_provider_instances_do_not_share_config_cache();
    testFileRegistrationUsesContextDocumentsAndRetainsImmutableAliases();
    test_load_game_creates_context_owned_providers();
    test_game_contexts_isolate_same_logical_config_id();
    test_map_load_resolves_through_context_owned_providers();
    test_two_game_contexts_isolate_provider_cache_and_object_config();
    test_resource_plugin_trust_boundary_rejects_escapes();
    test_scoped_search_roots_resolve_active_map_assets();
    test_base_search_path_resolution_bypasses_active_map_scope();
    test_map_load_activates_scope_for_map_local_assets();
    test_failed_save_restore_preserves_resource_scope();
    testRegistrationTransactionsPreserveNestedOwnershipAndNavigationRevisions();
    testFailedSavedMapRegistrationsRollBackAndBackupCommits();

    return finish_tests();
}
