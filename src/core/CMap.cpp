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
#include "core/CMap.h"
#include "core/CAsync.h"
#include "core/CNavigation.h"
#include <algorithm>
#include "core/CController.h"
#include "core/CGame.h"
#include "core/CGameContext.h"
#include "core/CPlaytestTrace.h"
#include "core/CSceneManager.h"
#include "core/CSerialization.h"
#include "object/CItem.h"
#include "object/CBuilding.h"
#include "object/CCreature.h"
#include "object/CTrigger.h"

#include <atomic>
#include <chrono>
#include <limits>
#include <map>
#include <ranges>
#include <stdexcept>
#include <typeinfo>

namespace {
class MovementPresentationCleanup {
  public:
    explicit MovementPresentationCleanup(std::function<void()> cancel) : cancel(std::move(cancel)) {}

    void release() { cancel = {}; }

    ~MovementPresentationCleanup() noexcept {
        try {
            if (cancel)
                cancel();
        } catch (...) {
            try {
                vstd::logger::error("Movement presentation cleanup failed");
            } catch (...) {
            }
        }
    }

  private:
    std::function<void()> cancel;
};

std::atomic_bool mapTileTraversalProbeEnabled{false};
std::atomic_size_t mapTileSnapshotCounter{0};
std::atomic_size_t mapTileSnapshotReferenceCounter{0};
std::atomic_size_t mapDirectTileVisitCounter{0};
std::atomic_size_t mapViewAreaCandidates{0};

std::atomic_bool mapCoordinateLookupProbeEnabled{false};
std::atomic_size_t mapCoordinateLookupProbeCounter{0};
thread_local std::optional<performance_guard::MapTurnSelectionWork> mapTurnSelectionWork;

void recordCoordinateLookupProbe() {
    if (mapCoordinateLookupProbeEnabled.load(std::memory_order_relaxed)) {
        mapCoordinateLookupProbeCounter.fetch_add(1, std::memory_order_relaxed);
    }
}

int normalize_wrapped_axis(int value, int max_value) {
    const auto size = static_cast<std::int64_t>(max_value) + 1;
    if (size <= 0) {
        return value;
    }
    auto normalized = static_cast<std::int64_t>(value) % size;
    if (normalized < 0) {
        normalized += size;
    }
    return static_cast<int>(normalized);
}
} // namespace

struct CMap::ObjectSnapshot {
    std::vector<std::weak_ptr<CMapObject>> objects;
    std::vector<std::shared_ptr<CMapObject>> traversalOwners;
};

struct CMap::SimulationSnapshot {
    std::shared_ptr<const ObjectSnapshot> objects;
    std::vector<std::size_t> activeIndices;
    std::uint64_t revision = 0;
};

class CMap::SimulationCursor {
  public:
    SimulationCursor(CMap &map, std::shared_ptr<const SimulationSnapshot> snapshot)
        : map(map), snapshot(std::move(snapshot)) {}

    std::size_t capacity() const { return snapshot->activeIndices.size(); }

    std::shared_ptr<CMapObject> next() {
        if (snapshot->revision != map.simulationSelectionRevision) {
            // Callbacks may activate dormant entries. Recheck only the original unvisited suffix;
            // additions belong to the next phase, while removed entries still belong to this snapshot.
            scanRemainder = true;
        }
        if (scanRemainder) {
            if (nextPosition == snapshot->objects->objects.size()) {
                return nullptr;
            }
            if (mapTurnSelectionWork) {
                ++mapTurnSelectionWork->candidateVisits;
                ++mapTurnSelectionWork->fallbackVisits;
            }
            return snapshot->objects->objects[nextPosition++].lock();
        }
        if (activeOffset == snapshot->activeIndices.size()) {
            nextPosition = snapshot->objects->objects.size();
            return nullptr;
        }
        const auto index = snapshot->activeIndices[activeOffset++];
        nextPosition = index + 1;
        if (mapTurnSelectionWork) {
            ++mapTurnSelectionWork->candidateVisits;
        }
        return snapshot->objects->objects[index].lock();
    }

  private:
    CMap &map;
    std::shared_ptr<const SimulationSnapshot> snapshot;
    std::size_t nextPosition = 0;
    std::size_t activeOffset = 0;
    bool scanRemainder = false;
};

CMap::CMap() : saveAdmissionState(CGameContext::makeSaveAdmissionState()) {}

std::optional<CGameContext::UnsafeOperationLease> CMap::tryBeginUnsafeOperation() {
    auto owner = getGame();
    return owner ? owner->getContext()->tryBeginUnsafeOperation(ptr<CMap>()) : std::nullopt;
}

std::optional<CGameContext::SaveSnapshotLease> CMap::tryBeginSaveSnapshot() {
    return CGameContext::tryBeginMapSnapshot(ptr<CMap>());
}

CMap::~CMap() {
    const auto dyingMap = weak_from_this();
    for (const auto &[name, object] : mapObjects) {
        // A carried player can remain in this map's snapshot while already owned by its destination.
        if (object && !object->owningMap.owner_before(dyingMap) && !dyingMap.owner_before(object->owningMap)) {
            if (auto creature = vstd::cast<CCreature>(object)) {
                creature->releaseEffectReferences();
            }
        }
    }
    for (const auto &object : sceneRetiredLifetimeOwners) {
        if (!object || !object->owningMap.expired() ||
            std::ranges::any_of(mapObjects, [&](const auto &entry) { return entry.second == object; }))
            continue;
        if (auto creature = vstd::cast<CCreature>(object))
            creature->releaseEffectReferences();
    }
}

namespace {
int readStaticTerrainInteger(const json &value, int minimum, int maximum) {
    if (!value.is_number_integer())
        throw std::invalid_argument("Static terrain requires an integer");
    const auto number = value.get<unsigned long long>();
    if (number < static_cast<unsigned long long>(minimum) || number > static_cast<unsigned long long>(maximum))
        throw std::invalid_argument("Static terrain integer is out of range");
    return static_cast<int>(number);
}

void checkStaticTerrainDepth(const std::string &data) {
    int depth = 0;
    bool quoted = false;
    bool escaped = false;
    for (const char value : data) {
        if (quoted) {
            if (escaped)
                escaped = false;
            else if (value == '\\')
                escaped = true;
            else if (value == '"')
                quoted = false;
        } else if (value == '"') {
            quoted = true;
        } else if (value == '[' || value == '{') {
            if (++depth > 16)
                throw std::invalid_argument("Static terrain descriptor nesting exceeds its limit");
        } else if (value == ']' || value == '}') {
            if (--depth < 0)
                throw std::invalid_argument("Unbalanced static terrain descriptor");
        }
    }
    if (depth != 0 || quoted)
        throw std::invalid_argument("Unbalanced static terrain descriptor");
}

void checkStaticTerrainPalette(const json &configuration) {
    if (!configuration.is_object() || configuration.size() != 2 || !configuration.contains("class") ||
        !configuration["class"].is_string() || configuration["class"].get<std::string>() != "CTile" ||
        !configuration.contains("properties") || !configuration["properties"].is_object())
        throw std::invalid_argument("Static terrain requires a plain native tile configuration");
    for (const auto &[key, value] : configuration["properties"].items()) {
        if (key == "canStep") {
            if (!value.is_boolean())
                throw std::invalid_argument("Static tile passability must be boolean");
        } else if (key == "movementCost") {
            static_cast<void>(readStaticTerrainInteger(value, 0, std::numeric_limits<int>::max()));
        } else if ((key == "animation" || key == "label" || key == "description" || key == "tileType") &&
                   value.is_string()) {
            continue;
        } else {
            throw std::invalid_argument("Static tile configuration has unsupported properties");
        }
    }
}
} // namespace

std::string CMap::getStaticTerrainData() const {
    std::lock_guard lock(navigationMutex);
    return staticTerrainData;
}

void CMap::validateStaticTerrainBounds() const {
    std::lock_guard lock(navigationMutex);
    for (const auto &[z, raster] : staticTerrainLevels) {
        if (!hasBounds(z) || raster.width - 1 > xBounds.at(z) || raster.height - 1 > yBounds.at(z) || wrapsX(z) ||
            wrapsY(z))
            throw std::logic_error("Static terrain requires enclosing nonwrapping authored bounds");
    }
}

void CMap::validateStaticTerrainConfiguration() {
    if (staticTerrainLevels.empty())
        return;
    auto game = getGame();
    if (!game)
        throw std::logic_error("Static terrain requires its game owner");
    auto handler = game->getObjectHandler();
    const auto revision = handler->getNavigationConfigRevision();
    if (staticTerrainConfigOwner.lock() == handler && revision == staticTerrainConfigRevision)
        return;
    for (const auto &[type, expected] : staticTerrainConfigurations) {
        auto actual = handler->getConfig(type);
        if (!actual || actual->dump() != expected || !handler->getStaticTileNavigation(type))
            throw std::logic_error("Static terrain palette configuration changed");
    }
    staticTerrainConfigRevision = revision;
    staticTerrainConfigOwner = handler;
}

void CMap::setStaticTerrainData(std::string data) {
    std::lock_guard lock(navigationMutex);
    if (data == staticTerrainData) {
        if (!data.empty()) {
            validateStaticTerrainConfiguration();
            validateStaticTerrainBounds();
        }
        return;
    }
    if (!staticTerrainData.empty())
        throw std::logic_error("Static terrain is immutable after admission");
    constexpr std::size_t MAX_STATIC_CELLS = 65536;
    constexpr std::size_t MAX_STATIC_BYTES = 131072;
    if (data.size() > MAX_STATIC_BYTES)
        throw std::invalid_argument("Static terrain descriptor exceeds its byte limit");
    checkStaticTerrainDepth(data);
    auto descriptor = json::parse(data);
    if (!descriptor.is_object() || descriptor.size() != 2 || !descriptor.contains("version") ||
        !descriptor["version"].is_number_integer() || readStaticTerrainInteger(descriptor["version"], 1, 1) != 1 ||
        !descriptor.contains("levels") || !descriptor["levels"].is_array() || descriptor["levels"].empty() ||
        descriptor["levels"].size() > 8)
        throw std::invalid_argument("Invalid static terrain descriptor");
    auto game = getGame();
    if (!game)
        throw std::logic_error("Static terrain admission requires a game owner");
    auto handler = game->getObjectHandler();
    std::map<int, StaticTerrainLevel> levels;
    std::map<std::string, std::string> configurations;
    std::size_t total = 0;
    for (const auto &level : descriptor["levels"]) {
        if (!level.is_object() || level.size() != 6 || !level.contains("level") ||
            !level["level"].is_number_integer() || !level.contains("width") || !level["width"].is_number_integer() ||
            !level.contains("height") || !level["height"].is_number_integer() || !level.contains("palette") ||
            !level["palette"].is_array() || level["palette"].empty() || level["palette"].size() > 16 ||
            !level.contains("rows") || !level["rows"].is_array() || !level.contains("area") ||
            !level["area"].is_string() || level["area"].get<std::string>().empty() ||
            level["area"].get<std::string>().size() > 64)
            throw std::invalid_argument("Invalid static terrain level");
        const int z = readStaticTerrainInteger(level["level"], 0, std::numeric_limits<int>::max());
        const int width = readStaticTerrainInteger(level["width"], 1, static_cast<int>(MAX_STATIC_CELLS));
        const int height = readStaticTerrainInteger(level["height"], 1, static_cast<int>(MAX_STATIC_CELLS));
        if (z < 0 || levels.contains(z) || width <= 0 || height <= 0 ||
            static_cast<std::size_t>(width) > MAX_STATIC_CELLS / static_cast<std::size_t>(height) ||
            level["rows"].size() != static_cast<std::size_t>(height))
            throw std::invalid_argument("Invalid or duplicate static terrain extent");
        const auto cells = static_cast<std::size_t>(width) * static_cast<std::size_t>(height);
        if (cells > MAX_STATIC_CELLS - total)
            throw std::invalid_argument("Static terrain exceeds its cell limit");
        total += cells;
        StaticTerrainLevel raster{width, height, {}, {}, {}};
        for (const auto &entry : level["palette"]) {
            if (!entry.is_object() || entry.size() != 2 || !entry.contains("type") || !entry["type"].is_string() ||
                !entry.contains("configuration") || !entry["configuration"].is_object())
                throw std::invalid_argument("Invalid static terrain palette entry");
            const auto type = entry["type"].get<std::string>();
            if (type.empty() || type.size() > 128 || std::ranges::find(raster.palette, type) != raster.palette.end())
                throw std::invalid_argument("Invalid or duplicate static terrain palette type");
            auto actual = handler->getConfig(type);
            const auto expected = entry["configuration"].dump();
            checkStaticTerrainPalette(entry["configuration"]);
            auto navigation = handler->getStaticTileNavigation(type);
            if (!actual || expected.size() > 4096 || actual->dump() != expected || !navigation)
                throw std::invalid_argument("Static terrain requires an unchanged native tile palette");
            configurations[type] = expected;
            raster.palette.push_back(type);
            raster.navigation.push_back(*navigation);
        }
        raster.cells.reserve(cells);
        for (const auto &row : level["rows"]) {
            if (!row.is_string())
                throw std::invalid_argument("Static terrain row must be a string");
            const auto text = row.get<std::string>();
            if (text.size() != static_cast<std::size_t>(width))
                throw std::invalid_argument("Static terrain row width mismatch");
            for (const unsigned char value : text) {
                const auto digit = std::string_view("0123456789abcdef").find(value);
                if (digit >= raster.palette.size())
                    throw std::invalid_argument("Static terrain cell has no palette entry");
                raster.cells.push_back(static_cast<std::uint8_t>(digit));
            }
        }
        levels.emplace(z, std::move(raster));
    }
    // Strict save construction precedes authored bounds; the loader validates the same descriptor again afterward.
    for (const auto &[z, raster] : levels) {
        if (hasBounds(z) &&
            (raster.width - 1 > xBounds.at(z) || raster.height - 1 > yBounds.at(z) || wrapsX(z) || wrapsY(z)))
            throw std::invalid_argument("Static terrain exceeds its authored nonwrapping bounds");
    }
    staticTerrainLevels = std::move(levels);
    staticTerrainConfigurations = std::move(configurations);
    staticTerrainConfigRevision = handler->getNavigationConfigRevision();
    staticTerrainConfigOwner = handler;
    staticTerrainData = std::move(data);
    routingChanged();
    recordDirectPropertyChanged("staticTerrainData");
}

std::optional<std::pair<bool, int>> CMap::lookupStaticTerrainCell(Coords coords) {
    if (staticTerrainLevels.empty())
        return std::nullopt;
    validateStaticTerrainConfiguration();
    validateStaticTerrainBounds();
    const auto level = staticTerrainLevels.find(coords.z);
    if (level == staticTerrainLevels.end())
        return std::nullopt;
    const auto &raster = level->second;
    if (isOutOfBounds(coords) || coords.x < 0 || coords.y < 0 || coords.x >= raster.width ||
        coords.y >= raster.height) {
        // Only an already validated native palette entry can replace a transient fallback tile.
        const auto type = fallbackTileType(coords);
        const auto found = std::ranges::find(raster.palette, type);
        if (found == raster.palette.end())
            return std::nullopt;
        return raster.navigation[static_cast<std::size_t>(std::distance(raster.palette.begin(), found))];
    }
    return raster.navigation[raster.cells[static_cast<std::size_t>(coords.y) * raster.width + coords.x]];
}

std::optional<std::string> CMap::staticTerrainTileType(Coords coords) {
    if (!lookupStaticTerrainCell(coords))
        return std::nullopt;
    const auto &raster = staticTerrainLevels.at(coords.z);
    if (isOutOfBounds(coords) || coords.x < 0 || coords.y < 0 || coords.x >= raster.width || coords.y >= raster.height)
        return std::nullopt;
    return raster.palette[raster.cells[static_cast<std::size_t>(coords.y) * raster.width + coords.x]];
}

std::map<int, std::pair<int, int>> CMap::getBounds() {
    std::map<int, std::pair<int, int>> bounds;
    for (const auto &[level, x_bound] : xBounds) {
        const int y_bound = vstd::ctn(yBounds, level) ? yBounds.at(level) : 0;
        bounds[level] = std::make_pair(x_bound, y_bound);
    }
    for (const auto &[level, y_bound] : yBounds) {
        if (!vstd::ctn(bounds, level)) {
            const int x_bound = vstd::ctn(xBounds, level) ? xBounds.at(level) : 0;
            bounds[level] = std::make_pair(x_bound, y_bound);
        }
    }
    return bounds;
}

std::map<int, int> CMap::getXBounds() { return xBounds; }

void CMap::setXBounds(std::map<int, int> bounds) { updateCoordinateNormalization(xBounds, std::move(bounds)); }

std::map<int, int> CMap::getYBounds() { return yBounds; }

void CMap::setYBounds(std::map<int, int> bounds) { updateCoordinateNormalization(yBounds, std::move(bounds)); }

std::map<int, std::string> CMap::getDefaultTiles() { return defaultTiles; }

void CMap::setDefaultTiles(std::map<int, std::string> tiles) {
    std::lock_guard lock(navigationMutex);
    if (defaultTiles == tiles)
        return;
    defaultTiles = std::move(tiles);
    terrainChanged();
    routingChanged();
}

std::map<int, std::string> CMap::getOutOfBoundsTiles() { return outOfBoundsTiles; }

void CMap::setOutOfBoundsTiles(std::map<int, std::string> tiles) {
    std::lock_guard lock(navigationMutex);
    if (outOfBoundsTiles == tiles)
        return;
    outOfBoundsTiles = std::move(tiles);
    routingChanged();
}

std::map<int, int> CMap::getWrapX() { return wrapX; }

void CMap::setWrapX(std::map<int, int> values) { updateCoordinateNormalization(wrapX, std::move(values)); }

std::map<int, int> CMap::getWrapY() { return wrapY; }

void CMap::setWrapY(std::map<int, int> values) { updateCoordinateNormalization(wrapY, std::move(values)); }

void CMap::updateCoordinateNormalization(IntMap &setting, IntMap values) {
    std::lock_guard lock(navigationMutex);
    if (setting == values)
        return;
    setting.swap(values);
    try {
        std::unordered_multimap<Coords, std::string> normalizedObjects;
        if (!mapObjects.empty())
            normalizedObjects.reserve(mapObjects.size());
        for (const auto &[name, object] : mapObjects)
            if (object)
                normalizedObjects.emplace(normalizeCoords(indexedCoordsLocked(name, object)), name);
        mapObjectsCache.swap(normalizedObjects);
    } catch (...) {
        setting.swap(values);
        throw;
    }
    if (navigationService && (!tiles.empty() || !mapObjects.empty() || !navigationEdges.empty()))
        navigationDomainCanonical = false;
    terrainChanged();
    routingChanged();
}

void CMap::removeObjectByName(std::string name) { this->removeObject(this->getObjectByName(name)); }

std::string CMap::addObjectByName(std::string name, Coords coords) {
    if (this->canStep(coords)) {
        std::shared_ptr<CMapObject> object = getGame()->createObject<CMapObject>(name);
        if (object) {
            addObject(object);
            object->moveTo(coords.x, coords.y, coords.z);
            return name;
        }
    }
    return "";
}

vstd::task<std::string> CMap::addObjectByNameAsync(std::string name, Coords coords) {
    return [](std::shared_ptr<CMap> map, std::string name, Coords coords) -> vstd::task<std::string> {
        auto loop = vstd::event_loop<>::instance();
        if (!loop->isMainThread()) {
            co_await vstd::post(loop);
        }
        if (map->canStep(coords)) {
            auto object = map->getGame()->createObject<CMapObject>(name);
            if (object) {
                co_await map->addObjectAsync(object, coords);
                co_return name;
            }
        }
        co_return "";
    }(this->ptr<CMap>(), std::move(name), coords);
}

void CMap::replaceTile(std::string name, Coords coords) {
    removeTile(coords.x, coords.y, coords.z);
    addTile(getGame()->createObject<CTile>(name), coords.x, coords.y, coords.z);
}

Coords CMap::getLocationByName(std::string name) {
    std::lock_guard lock(navigationMutex);
    auto registered = mapObjects.find(name);
    return registered != mapObjects.end() ? indexedCoordsLocked(name, registered->second) : ZERO;
}

std::shared_ptr<CPlayer> CMap::getAssignedPlayer() const { return player; }

std::shared_ptr<CPlayer> CMap::getPlayer() {
    if (!player && permanentPlayerDeath && defeatedPlayer) {
        std::string error;
        if (!restorePlayerAfterLoad(error)) {
            vstd::logger::warning("Cannot restore defeated player:", error);
        }
        return player;
    }
    // Full validation runs in restorePlayerAfterLoad. Legacy callers can still adopt a registered player.
    if (!player) {
        const auto candidate = std::dynamic_pointer_cast<CPlayer>(getObjectByName("player"));
        if (candidate && candidate->getName() == "player") {
            adoptRegisteredPlayer(candidate);
        }
    }
    return player;
}

void CMap::setPlayer(std::shared_ptr<CPlayer> player) {
    if (!player) {
        vstd::logger::warning("Ignoring null player assignment");
        return;
    }
    player->setOwningMap(this->ptr<CMap>());
    player->setName("player");
    player->setController(getGame()->createObject<CPlayerController>());
    player->setFightController(getGame()->createObject<CPlayerFightController>());
    resetDefeatedPlayerForAssignment(player);
    this->player = player;
    invalidateSimulationSelection();
    registerPlayerTriggers();
    addObject(player);
    player->moveTo(entryx, entryy, entryz);
}

vstd::task<void> CMap::setPlayerAsync(std::shared_ptr<CPlayer> player) {
    return [](std::shared_ptr<CMap> map, std::shared_ptr<CPlayer> player) -> vstd::task<void> {
        auto loop = vstd::event_loop<>::instance();
        if (!loop->isMainThread()) {
            co_await vstd::post(loop);
        }
        if (!player) {
            vstd::logger::warning("Ignoring null player assignment");
            co_return;
        }
        player->setOwningMap(map);
        player->setName("player");
        player->setController(map->getGame()->createObject<CPlayerController>());
        player->setFightController(map->getGame()->createObject<CPlayerFightController>());
        map->resetDefeatedPlayerForAssignment(player);
        map->player = player;
        map->invalidateSimulationSelection();
        map->registerPlayerTriggers();
        if (map->getObjectByName("player") == player) {
            co_await finishPlayerCreationAsync(map, player, map->getEntry());
        } else {
            co_await map->addObjectWithEventsAsync(
                player, [map, player] { return finishPlayerCreationAsync(map, player, map->getEntry()); });
        }
    }(this->ptr<CMap>(), std::move(player));
}

std::shared_ptr<CPlayer> CMap::detachPlayer() {
    auto detachedPlayer = player ? player : vstd::cast<CPlayer>(getObjectByName("player"));
    auto canonicalPlayer = vstd::cast<CPlayer>(getObjectByName("player"));
    if (!detachedPlayer && !canonicalPlayer && permanentPlayerDeath && defeatedPlayer) {
        std::string error;
        if (restorePlayerAfterLoad(error)) {
            detachedPlayer = player;
        }
    }
    if (!detachedPlayer && !canonicalPlayer) {
        resetDefeatedPlayerForAssignment(nullptr);
        return nullptr;
    }

    if (detachedPlayer) {
        removeObjectWithoutEvents(detachedPlayer);
    }
    if (canonicalPlayer && canonicalPlayer != detachedPlayer) {
        removeObjectWithoutEvents(canonicalPlayer);
    }
    if (detachedPlayer) {
        detachedPlayer->clearOwningMap(this->ptr<CMap>());
    }
    resetDefeatedPlayerForAssignment(nullptr);
    player.reset();
    invalidateSimulationSelection();
    return detachedPlayer ? detachedPlayer : canonicalPlayer;
}

void CMap::attachPlayer(std::shared_ptr<CPlayer> player) { attachPlayer(std::move(player), getEntry()); }

void CMap::attachPlayer(std::shared_ptr<CPlayer> player, Coords coords) {
    if (!player) {
        vstd::logger::warning("Ignoring null player attachment");
        return;
    }

    auto existingCanonicalObject = getObjectByName("player");
    if (existingCanonicalObject && existingCanonicalObject != player) {
        removeObjectWithoutEvents(existingCanonicalObject);
    }
    if (this->player && this->player != player) {
        removeObjectWithoutEvents(this->player);
    }

    auto map = this->ptr<CMap>();
    player->setOwningMap(map);
    player->setName("player");
    player->setController(getGame()->createObject<CPlayerController>());
    player->setFightController(getGame()->createObject<CPlayerFightController>());
    resetDefeatedPlayerForAssignment(player);
    this->player = player;
    invalidateSimulationSelection();
    registerPlayerTriggers();

    const auto target = normalizeCoords(coords);
    if (getObjectByName("player") == player) {
        player->moveTo(target);
        return;
    }

    addObject(player);
    player->moveTo(target);
}

vstd::task<void> CMap::attachPlayerAsync(std::shared_ptr<CPlayer> player) {
    return attachPlayerAsync(std::move(player), getEntry());
}

vstd::task<void> CMap::attachPlayerAsync(std::shared_ptr<CPlayer> player, Coords coords) {
    return [](std::shared_ptr<CMap> map, std::shared_ptr<CPlayer> player, Coords coords) -> vstd::task<void> {
        auto loop = vstd::event_loop<>::instance();
        if (!loop->isMainThread()) {
            co_await vstd::post(loop);
        }
        if (!player) {
            vstd::logger::warning("Ignoring null player attachment");
            co_return;
        }

        auto existing = map->getObjectByName("player");
        if (existing && existing != player) {
            map->removeObjectWithoutEvents(existing);
        }
        if (map->player && map->player != player) {
            map->removeObjectWithoutEvents(map->player);
        }
        player->setOwningMap(map);
        player->setName("player");
        player->setController(map->getGame()->createObject<CPlayerController>());
        player->setFightController(map->getGame()->createObject<CPlayerFightController>());
        map->resetDefeatedPlayerForAssignment(player);
        map->player = player;
        map->invalidateSimulationSelection();
        player->cancelMove();
        player->relocateWithoutMoveHooks(map->normalizeCoords(coords));
        map->registerPlayerTriggers();
        if (map->getObjectByName("player") != player) {
            co_await map->addObjectWithEventsAsync(
                player, [map, player] { return finishPlayerCreationAsync(map, player, std::nullopt); });
        } else {
            co_await finishPlayerCreationAsync(map, player, std::nullopt);
        }
    }(this->ptr<CMap>(), std::move(player), coords);
}

bool CMap::restorePlayerAfterLoad(std::string &error) {
    std::shared_ptr<CPlayer> restoredPlayer;
    int restoredPlayerCount = 0;
    for (const auto &object : getObjects()) {
        if (auto loadedPlayer = std::dynamic_pointer_cast<CPlayer>(object)) {
            restoredPlayerCount++;
            if (restoredPlayer) {
                error = "saved map contains multiple player objects";
                return false;
            }
            restoredPlayer = loadedPlayer;
        }
    }

    if (restoredPlayer && restoredPlayer->getName() != "player") {
        error = "saved player object is not named player";
        return false;
    }
    if (defeatedPlayer) {
        if (!permanentPlayerDeath) {
            error = "saved defeated player requires permanent player death";
            return false;
        }
        if (restoredPlayerCount != 0 || getObjectByName("player")) {
            error = "saved map contains both registered and defeated player objects";
            return false;
        }
        if (defeatedPlayer->getName() != "player" || defeatedPlayer->isAlive() ||
            defeatedPlayer->getGame() != getGame() || !getGame() || (player && player != defeatedPlayer)) {
            error = "saved defeated player identity is invalid";
            return false;
        }
        if (auto owner = defeatedPlayer->owningMap.lock(); owner && owner.get() != this) {
            error = "saved defeated player belongs to another map";
            return false;
        }
        defeatedPlayer->setOwningMap(this->ptr<CMap>());
        player = defeatedPlayer;
        invalidateSimulationSelection();
        registerPlayerTriggers();
        return true;
    }

    if (!restoredPlayer) {
        error = restoredPlayerCount == 0 ? "saved map does not contain a player object" : "saved player is invalid";
        return false;
    }
    if (permanentPlayerDeath && !restoredPlayer->isAlive()) {
        error = "saved permanently defeated player must be retained outside the map registry";
        return false;
    }

    adoptRegisteredPlayer(restoredPlayer);
    return true;
}

void CMap::adoptRegisteredPlayer(const std::shared_ptr<CPlayer> &restoredPlayer) {
    if (!std::dynamic_pointer_cast<CPlayerController>(restoredPlayer->getController())) {
        restoredPlayer->setController(getGame()->createObject<CPlayerController>());
    }
    if (!std::dynamic_pointer_cast<CPlayerFightController>(restoredPlayer->getFightController())) {
        restoredPlayer->setFightController(getGame()->createObject<CPlayerFightController>());
    }
    player = restoredPlayer;
    invalidateSimulationSelection();
    registerPlayerTriggers();
}

std::shared_ptr<CEventHandler> CMap::getEventHandler() {
    return eventHandler.get([this]() { return std::make_shared<CEventHandler>(); });
}

std::uint64_t CMap::getNavigationRevision() const {
    std::lock_guard lock(navigationMutex);
    return navigationRevision;
}

std::uint64_t CMap::getTerrainRevision(int level) const {
    std::lock_guard lock(terrainMutex);
    auto found = terrainLevelRevisions.find(level);
    return found == terrainLevelRevisions.end() ? terrainConfigurationRevision
                                                : std::max(terrainConfigurationRevision, found->second);
}

void CMap::terrainChanged(std::optional<int> level) {
    std::lock_guard lock(terrainMutex);
    if (level)
        terrainLevelRevisions[*level] = ++terrainRevision;
    else
        terrainConfigurationRevision = ++terrainRevision;
}

std::recursive_mutex &CMap::getNavigationMutex() const { return navigationMutex; }

std::uint64_t CMap::getRoutingEpoch() const {
    std::lock_guard lock(navigationMutex);
    auto game = lockGame();
    auto revision = game ? game->getObjectHandler()->getNavigationConfigRevision() : 0;
    if (revision != routingConfigRevision) {
        routingConfigRevision = revision;
        const_cast<CMap *>(this)->routingChanged();
    }
    return routingEpoch;
}

std::shared_ptr<CNavigationService> CMap::getNavigationService() {
    std::lock_guard lock(navigationMutex);
    if (!navigationService) {
        auto game = getGame();
        navigationService = game ? game->getNavigationService() : std::make_shared<CNavigationService>();
    }
    return navigationService;
}

void CMap::includeNavigationTile(Coords coords) {
    auto end = navigationTileExtents.begin() + navigationTileExtentCount;
    auto found =
        std::find_if(navigationTileExtents.begin(), end, [&](const auto &entry) { return entry.level == coords.z; });
    if (found == end) {
        if (navigationTileExtentCount == navigationTileExtents.size()) {
            navigationTileExtentOverflow = true;
            return;
        }
        *found = {coords.z, {coords.x, coords.x, coords.y, coords.y}};
        ++navigationTileExtentCount;
        return;
    }
    auto &extent = found->extent;
    extent[0] = std::min(extent[0], coords.x);
    extent[1] = std::max(extent[1], coords.x);
    extent[2] = std::min(extent[2], coords.y);
    extent[3] = std::max(extent[3], coords.y);
}

void CMap::routingChanged(std::optional<Coords> coords) {
    ++routingEpoch;
    if (navigationService)
        navigationService->recordChange(ptr<CMap>(), routingEpoch, coords);
}

void CMap::navigationCellChanged(Coords coords) {
    std::lock_guard lock(navigationMutex);
    routingChanged(normalizeCoords(coords));
}

bool CMap::hasRegisteredTile(const CTile *tile) const {
    std::lock_guard lock(navigationMutex);
    auto coords = normalizeCoords(Coords(tile->getPosx(), tile->getPosy(), tile->getPosz()));
    auto found = tiles.find(coords);
    return found != tiles.end() && found->second.get() == tile;
}

CNavigationCell CMap::lookupNavigationCell(Coords coords, std::optional<CNavigationCell> fallback) {
    std::unique_lock lock(navigationMutex);
    coords = normalizeCoords(coords);
    const auto epoch = getRoutingEpoch();
    CNavigationCell result;
    auto tile = tiles.find(coords);
    if (tile != tiles.end() && tile->second) {
        result = {tile->second->canStep(), tile->second->getMovementCost()};
    } else if (auto cell = lookupStaticTerrainCell(coords)) {
        result = {cell->first, cell->second};
    } else if (fallback) {
        result = *fallback;
    } else {
        // Factories may execute Python and release its GIL; never keep the map lock across them.
        lock.unlock();
        auto value = resolveTileForLookup(coords);
        lock.lock();
        if (getRoutingEpoch() != epoch)
            return {};
        auto current = tiles.find(coords);
        if (current != tiles.end() && current->second)
            value = current->second;
        if (value) {
            result = {value->canStep(), value->getMovementCost()};
        } else if (!getGame()) {
            const int x = xBounds.contains(coords.z) ? xBounds.at(coords.z) : 0;
            const int y = yBounds.contains(coords.z) ? yBounds.at(coords.z) : 0;
            result = {coords.x >= 0 && coords.y >= 0 && coords.x <= x && coords.y <= y, 1};
        }
    }
    if (result.walkable) {
        const auto range = mapObjectsCache.equal_range(coords);
        for (auto it = range.first; it != range.second; ++it) {
            recordCoordinateLookupProbe();
            auto object = mapObjects.find(it->second);
            if (object != mapObjects.end() && object->second && !object->second->getCanStep()) {
                result.walkable = false;
                break;
            }
        }
    }
    result.cost = std::max(1, result.cost);
    return result;
}

const std::vector<CNavigationEdge> &CMap::getNavigationEdges() const { return navigationEdges; }

std::vector<CNavigationEdge> CMap::navigationEdgesSnapshot() const {
    std::lock_guard lock(navigationMutex);
    return navigationEdges;
}

bool CMap::hasEnabledNavigationEdges() const {
    std::lock_guard lock(navigationMutex);
    return std::ranges::any_of(navigationEdges, &CNavigationEdge::enabled);
}

bool CMap::hasNavigationEdge(Coords source, Coords target, const std::optional<std::string> &sourceObjectName) const {
    std::lock_guard lock(navigationMutex);
    source = normalizeCoords(source);
    target = normalizeCoords(target);
    return std::ranges::any_of(navigationEdges, [&](const CNavigationEdge &edge) {
        return edge.source == source && edge.target == target && edge.sourceObjectName == sourceObjectName;
    });
}

void CMap::restorePublishedWaypoints() {
    // The save retains the last published destination, but the routing graph is transient.
    // Replaying onCreate here would publish forward references before their first turn.
    std::lock_guard lock(navigationMutex);
    std::set<std::string> registered;
    for (const auto &edge : navigationEdges) {
        if (edge.sourceObjectName)
            registered.insert(*edge.sourceObjectName);
    }

    std::vector<CNavigationEdge> restored;
    for (const auto &[name, object] : mapObjects) {
        const auto hasField = [&](const std::string &key, const std::type_info &type) {
            const auto field = vstd::meta::find_dynamic_property(key, object);
            return field && field->value_type() == type;
        };
        if (!hasField("waypoint", typeid(bool)) || !object->getBoolProperty("waypoint"))
            continue;
        auto *building = dynamic_cast<CBuilding *>(object.get());
        if (!building || !building->isEnabled() || registered.contains(name) || !hasField("x", typeid(int)) ||
            !hasField("y", typeid(int)) || !hasField("z", typeid(int)))
            continue;

        const auto target = normalizeCoords(
            Coords(object->getNumericProperty("x"), object->getNumericProperty("y"), object->getNumericProperty("z")));
        if (const auto field = vstd::meta::find_dynamic_property("exit", object)) {
            if (field->value_type() != typeid(std::string))
                continue;
            const auto exit = mapObjects.find(object->getStringProperty("exit"));
            if (exit == mapObjects.end() || normalizeCoords(exit->second->getCoords()) != target)
                continue;
        }
        restored.push_back({normalizeCoords(object->getCoords()), target, true, false, 1, name});
    }
    if (restored.empty())
        return;

    std::ranges::sort(restored, {}, &CNavigationEdge::sourceObjectName);
    navigationEdges.reserve(navigationEdges.size() + restored.size());
    for (auto &edge : restored)
        navigationEdges.push_back(std::move(edge));
    bumpNavigationRevision();
    routingChanged();
}

std::uint8_t CNavigationWalls::direction(Coords from, Coords to) {
    if (from.z != to.z)
        return 0;
    const auto dx = static_cast<std::int64_t>(to.x) - from.x;
    const auto dy = static_cast<std::int64_t>(to.y) - from.y;
    if (dy == 0)
        return dx == 1 ? East : dx == -1 ? West : 0;
    if (dx == 0)
        return dy == 1 ? South : dy == -1 ? North : 0;
    return 0;
}

std::uint8_t CNavigationWalls::at(Coords coords) const {
    const auto it = sides.find(coords);
    return it == sides.end() ? 0 : it->second;
}

bool CNavigationWalls::blocks(Coords from, Coords to) const { return (at(from) & direction(from, to)) != 0; }

void CMap::setNavigationWalls(const std::vector<std::array<int, 5>> &walls) {
    auto next = std::make_shared<CNavigationWalls>();
    std::lock_guard lock(navigationMutex);
    for (const auto &[x, y, z, otherX, otherY] : walls) {
        const Coords rawFrom(x, y, z), rawTo(otherX, otherY, z);
        const auto from = normalizeCoords(rawFrom), to = normalizeCoords(rawTo);
        const auto side = CNavigationWalls::direction(from, to);
        if (!side || side != CNavigationWalls::direction(rawFrom, rawTo))
            throw std::invalid_argument("A navigation wall must separate adjacent cardinal cells within one map copy");
        next->sides[from] |= side;
        next->sides[to] |= CNavigationWalls::direction(to, from);
    }
    if (navigationWalls ? navigationWalls->sides == next->sides : walls.empty())
        return;
    navigationWalls = walls.empty() ? nullptr : std::move(next);
    bumpNavigationRevision();
    routingChanged();
}

std::uint8_t CMap::navigationWallsAt(Coords coords) const {
    std::lock_guard lock(navigationMutex);
    return navigationWalls ? navigationWalls->at(normalizeCoords(coords)) : 0;
}

bool CMap::isNavigationBlocked(Coords from, Coords to) const {
    std::lock_guard lock(navigationMutex);
    return navigationWalls && navigationWalls->blocks(normalizeCoords(from), normalizeCoords(to));
}

std::vector<Coords> CMap::getNavigationNeighbors(Coords coords, bool includeSelf) const {
    std::lock_guard lock(navigationMutex);
    coords = normalizeCoords(coords);
    auto neighbors = getAdjacentCoords(coords, includeSelf);

    auto add_unique = [&neighbors, this, coords](Coords candidate) {
        candidate = normalizeCoords(candidate);
        if (navigationWalls && navigationWalls->blocks(coords, candidate))
            return;
        if (std::ranges::find(neighbors, candidate) == neighbors.end()) {
            neighbors.push_back(candidate);
        }
    };

    for (const auto &edge : navigationEdges) {
        if (!edge.enabled) {
            continue;
        }
        if (edge.source == coords) {
            add_unique(edge.target);
        } else if (edge.bidirectional && edge.target == coords) {
            add_unique(edge.source);
        }
    }

    return neighbors;
}

void CMap::registerNavigationEdge(CNavigationEdge edge) {
    std::lock_guard lock(navigationMutex);
    edge.source = normalizeCoords(edge.source);
    edge.target = normalizeCoords(edge.target);
    edge.movementCost = std::max(1, edge.movementCost);
    navigationEdges.push_back(std::move(edge));
    bumpNavigationRevision();
    routingChanged();
}

bool CMap::setVerticalRoute(const std::string &owner, Coords first, int lastLevel, bool bidirectional,
                            int movementCost) {
    std::lock_guard lock(navigationMutex);
    const std::int64_t delta = std::int64_t{lastLevel} - first.z;
    const auto steps = static_cast<std::size_t>(delta < 0 ? -delta : delta);
    if (owner.empty() || !steps || steps >= std::min(xBounds.size(), yBounds.size())) {
        throw std::invalid_argument("A vertical route needs an owner and at least two declared floors");
    }

    // Validate the entire column before invalidating a usable route. Normalize each floor independently.
    std::vector<CNavigationEdge> route;
    route.reserve(steps);
    Coords previous{};
    for (int level = first.z;; level += delta > 0 ? 1 : -1) {
        const auto cell = normalizeCoords(Coords(first.x, first.y, level));
        if (!hasBounds(level) || isOutOfBounds(cell)) {
            throw std::invalid_argument("A vertical route crosses a missing floor or a cell outside its bounds");
        }
        if (level != first.z) {
            route.push_back({previous, cell, true, bidirectional, std::max(1, movementCost), owner});
        }
        if (level == lastLevel) {
            break;
        }
        previous = cell;
    }

    const auto owned = [&](const CNavigationEdge &edge) { return edge.sourceObjectName == owner; };
    if (std::ranges::equal(navigationEdges | std::views::filter(owned), route)) {
        return false;
    }
    navigationEdges.reserve(navigationEdges.size() + route.size());
    std::erase_if(navigationEdges, owned);
    for (auto &edge : route) {
        navigationEdges.push_back(std::move(edge));
    }
    bumpNavigationRevision();
    routingChanged();
    return true;
}

void CMap::addNavigationEdge(CNavigationEdge edge) { registerNavigationEdge(std::move(edge)); }

bool CMap::removeNavigationEdge(Coords source, Coords target, std::optional<std::string> sourceObjectName) {
    std::lock_guard lock(navigationMutex);
    source = normalizeCoords(source);
    target = normalizeCoords(target);
    auto it = std::ranges::find_if(navigationEdges, [&](const CNavigationEdge &edge) {
        return edge.source == source && edge.target == target && edge.sourceObjectName == sourceObjectName;
    });
    if (it == navigationEdges.end()) {
        return false;
    }
    navigationEdges.erase(it);
    bumpNavigationRevision();
    routingChanged();
    return true;
}

std::size_t CMap::unregisterNavigationEdgesForObject(const std::string &sourceObjectName) {
    std::lock_guard lock(navigationMutex);
    const auto old_size = navigationEdges.size();
    navigationEdges.erase(std::remove_if(navigationEdges.begin(), navigationEdges.end(),
                                         [&](const CNavigationEdge &edge) {
                                             return edge.sourceObjectName && *edge.sourceObjectName == sourceObjectName;
                                         }),
                          navigationEdges.end());
    const auto removed = old_size - navigationEdges.size();
    if (removed > 0) {
        bumpNavigationRevision();
        routingChanged();
    }
    return removed;
}

std::size_t CMap::getObjectCacheEntryCountForTesting() const { return mapObjectsCache.size(); }

void performance_guard::resetMapTurnSelectionProbe() { mapTurnSelectionWork.emplace(); }

performance_guard::MapTurnSelectionWork performance_guard::mapTurnSelectionProbeStats() {
    return mapTurnSelectionWork.value_or(MapTurnSelectionWork{});
}

void performance_guard::disableMapTurnSelectionProbe() { mapTurnSelectionWork.reset(); }

void performance_guard::resetMapCoordinateLookupProbe() {
    mapCoordinateLookupProbeCounter.store(0, std::memory_order_relaxed);
    mapCoordinateLookupProbeEnabled.store(true, std::memory_order_relaxed);
}

std::size_t performance_guard::mapCoordinateLookupProbeCount() {
    return mapCoordinateLookupProbeCounter.load(std::memory_order_relaxed);
}

void performance_guard::disableMapCoordinateLookupProbe() {
    mapCoordinateLookupProbeEnabled.store(false, std::memory_order_relaxed);
}

void CMap::bumpNavigationRevision() {
    navigationRevision++;
    recordDirectPropertyChanged("navigationRevision");
}

void performance_guard::resetMapTileTraversalProbe() {
    mapTileSnapshotCounter.store(0, std::memory_order_relaxed);
    mapTileSnapshotReferenceCounter.store(0, std::memory_order_relaxed);
    mapDirectTileVisitCounter.store(0, std::memory_order_relaxed);
    mapViewAreaCandidates.store(0, std::memory_order_relaxed);
    mapTileTraversalProbeEnabled.store(true, std::memory_order_relaxed);
}

performance_guard::MapTileTraversalWork performance_guard::mapTileTraversalWork() {
    return {mapTileSnapshotCounter.load(std::memory_order_relaxed),
            mapTileSnapshotReferenceCounter.load(std::memory_order_relaxed),
            mapDirectTileVisitCounter.load(std::memory_order_relaxed),
            mapViewAreaCandidates.load(std::memory_order_relaxed)};
}

void performance_guard::disableMapTileTraversalProbe() {
    mapTileTraversalProbeEnabled.store(false, std::memory_order_relaxed);
}

void CMap::moveTile(std::shared_ptr<CTile> tile, int x, int y, int z) {
    std::lock_guard lock(navigationMutex);
    if (!tile) {
        return;
    }
    Coords coords = normalizeCoords(tile->getCoords());
    Coords target = normalizeCoords(Coords(x, y, z));
    auto source = tiles.find(coords);
    if (source == tiles.end() || source->second != tile) {
        return;
    }
    if (coords == target) {
        tile->setOwningMap(this->ptr<CMap>());
        tile->setXYZ(target.x, target.y, target.z);
        return;
    }
    if (!tiles.emplace(target, tile).second) {
        return;
    }

    tiles.erase(coords);
    includeNavigationTile(target);
    tile->setOwningMap(this->ptr<CMap>());
    tile->setXYZ(target.x, target.y, target.z);
    bumpNavigationRevision();
    routingChanged(coords);
    routingChanged(target);
    recordDirectPropertyChanged("tiles");
    signal("tileChanged", target);
}

bool CMap::addTile(std::shared_ptr<CTile> tile, int x, int y, int z) {
    std::lock_guard lock(navigationMutex);
    if (!tile) {
        return false;
    }
    Coords coords = normalizeCoords(Coords(x, y, z));
    if (this->contains(coords.x, coords.y, coords.z)) {
        return false;
    }
    tile->setOwningMap(this->ptr<CMap>());
    tile->setXYZ(coords.x, coords.y, coords.z);
    tiles.insert(std::make_pair(coords, tile));
    tile->addTerrainObserver(this->ptr<CMap>());
    includeNavigationTile(coords);
    terrainChanged(coords.z);
    bumpNavigationRevision();
    routingChanged(coords);
    recordDirectPropertyChanged("tiles");
    signal("tileChanged", coords);
    return true;
}

bool CMap::canBatchLayerTiles() const {
    std::lock_guard lock(navigationMutex);
    std::lock_guard listeners(connections.mutex);
    return !navigationService && connections.entries.empty() && propertyNotificationBatchDepth == 0;
}

void CMap::insertLayerTile(const std::shared_ptr<CMap> &map, Coords requested, const std::shared_ptr<CTile> &tile) {
    const auto coords = normalizeCoords(requested);
    if (!tiles.try_emplace(coords, tile).second)
        return;
    tile->setOwningMap(map);
    tile->setXYZ(coords.x, coords.y, coords.z);
    tile->addTerrainObserver(map);
    includeNavigationTile(coords);
}

void CMap::appendLayerTiles(std::span<const LayerTile> batch) {
    std::lock_guard lock(navigationMutex);
    if (!canBatchLayerTiles()) {
        for (const auto &[coords, tile] : batch)
            addTile(tile, coords.x, coords.y, coords.z);
        return;
    }
    const auto map = ptr<CMap>();
    const auto previousSize = tiles.size();
    for (const auto &[coords, tile] : batch) {
        if (tile)
            insertLayerTile(map, coords, tile);
    }
    if (tiles.size() != previousSize) {
        terrainChanged(batch.front().first.z);
        bumpNavigationRevision();
        routingChanged();
        recordDirectPropertyChanged("tiles");
    }
}

std::size_t CMap::installTiles(std::span<const std::shared_ptr<CTile>> newTiles) {
    std::lock_guard lock(navigationMutex);
    if (!tiles.empty()) {
        throw std::logic_error("Tile installation requires an empty map");
    }
    tiles.reserve(newTiles.size());
    auto map = this->ptr<CMap>();
    for (const auto &tile : newTiles) {
        if (tile)
            insertLayerTile(map, tile->getCoords(), tile);
    }
    if (!tiles.empty()) {
        terrainChanged();
        bumpNavigationRevision();
        routingChanged();
        recordDirectPropertyChanged("tiles");
    }
    return tiles.size();
}

void CMap::removeTile(int x, int y, int z) {
    std::lock_guard lock(navigationMutex);
    Coords coords = normalizeCoords(Coords(x, y, z));
    auto it = this->tiles.find(coords);
    if (it != this->tiles.end()) {
        auto tile = it->second;
        this->tiles.erase(it);
        terrainChanged(coords.z);
        if (tile) {
            if (tile->getPosz() != coords.z)
                terrainChanged(tile->getPosz());
            if (std::ranges::none_of(tiles, [&tile](const auto &entry) { return entry.second == tile; }))
                tile->removeTerrainObserver(this);
            tile->clearOwningMap(this->ptr<CMap>());
        }
    }
    bumpNavigationRevision();
    routingChanged(coords);
    recordDirectPropertyChanged("tiles");
    signal("tileChanged", coords);
}

std::shared_ptr<CTile> CMap::getTile(int x, int y, int z) {
    Coords coords;
    {
        std::lock_guard lock(navigationMutex);
        coords = normalizeCoords(Coords(x, y, z));
        auto found = tiles.find(coords);
        if (found != tiles.end())
            return found->second;
    }
    auto tile = resolveTileForLookup(coords);
    if (tile && !addTile(tile, coords.x, coords.y, coords.z)) {
        std::lock_guard lock(navigationMutex);
        auto found = tiles.find(normalizeCoords(coords));
        return found != tiles.end() ? found->second : nullptr;
    }
    return tile;
}

std::shared_ptr<CTile> CMap::getTile(Coords coords) { return getTile(coords.x, coords.y, coords.z); }

std::vector<std::shared_ptr<CTile>> CMap::getPlacedTilesInViewArea(const CMapViewArea &area) const {
    std::lock_guard lock(navigationMutex);
    std::vector<std::shared_ptr<CTile>> result;
    const auto width = static_cast<std::int64_t>(area.maxX) - area.minX + 1;
    const auto height = static_cast<std::int64_t>(area.maxY) - area.minY + 1;
    if (width <= 0 || height <= 0)
        return result;
    const bool byCoordinate = static_cast<std::uint64_t>(width) <= tiles.size() / static_cast<std::uint64_t>(height);
    std::size_t candidates = 0;
    if (byCoordinate) {
        for (std::int64_t y = area.minY; y <= area.maxY; ++y) {
            for (std::int64_t x = area.minX; x <= area.maxX; ++x) {
                ++candidates;
                const auto tile = tiles.find({static_cast<int>(x), static_cast<int>(y), area.z});
                if (tile != tiles.end())
                    result.push_back(tile->second);
            }
        }
    } else {
        for (const auto &[coords, tile] : tiles) {
            ++candidates;
            if (area.contains(coords))
                result.push_back(tile);
        }
    }
    if (mapTileTraversalProbeEnabled.load(std::memory_order_relaxed))
        mapViewAreaCandidates.fetch_add(candidates, std::memory_order_relaxed);
    return result;
}

void CMap::setViewAreas(const std::vector<std::pair<std::string, std::array<int, 5>>> &areas) {
    std::vector<CMapViewArea> parsed;
    parsed.reserve(areas.size());
    for (const auto &[label, bounds] : areas) {
        const auto [x, y, z, width, height] = bounds;
        const auto right = static_cast<std::int64_t>(x) + width - 1;
        const auto bottom = static_cast<std::int64_t>(y) + height - 1;
        if (label.empty() || width <= 0 || height <= 0 || right > std::numeric_limits<int>::max() ||
            bottom > std::numeric_limits<int>::max()) {
            throw std::invalid_argument("Invalid map view area dimensions or label");
        }
        if (std::ranges::any_of(parsed, [&](const CMapViewArea &area) {
                return z == area.z && x <= area.maxX && right >= area.minX && y <= area.maxY && bottom >= area.minY;
            }))
            throw std::invalid_argument("Overlapping map view areas");
        parsed.push_back({label, x, y, static_cast<int>(right), static_cast<int>(bottom), z});
    }
    std::lock_guard lock(navigationMutex);
    viewAreas = std::move(parsed);
    currentViewArea.reset();
}

const CMapViewArea *CMap::cachedViewAreaAt(Coords viewer) {
    if (viewAreas.empty())
        return nullptr;
    if (!currentViewArea || !currentViewArea->contains(viewer)) {
        const auto found = std::ranges::find_if(viewAreas, [&](const auto &area) { return area.contains(viewer); });
        currentViewArea =
            found != viewAreas.end() ? *found : CMapViewArea{"", viewer.x, viewer.y, viewer.x, viewer.y, viewer.z};
    }
    return &*currentViewArea;
}

std::optional<CMapViewArea> CMap::getViewAreaAt(Coords viewer) {
    std::lock_guard lock(navigationMutex);
    const auto area = cachedViewAreaAt(viewer);
    return area ? std::optional(*area) : std::nullopt;
}

bool CMap::isViewCellVisible(Coords viewer, Coords target) {
    std::lock_guard lock(navigationMutex);
    const auto area = cachedViewAreaAt(viewer);
    return !area || area->contains(target);
}

bool CMap::canStep(int x, int y, int z) { return lookupNavigationCell(Coords(x, y, z), std::nullopt).walkable; }

bool CMap::canStep(Coords coords) { return canStep(coords.x, coords.y, coords.z); }

int CMap::getMovementCost(int x, int y, int z) {
    auto tile = getTile(x, y, z);
    return tile ? std::max(1, tile->getMovementCost()) : 1;
}

int CMap::getMovementCost(Coords coords) {
    coords = normalizeCoords(coords);
    return getMovementCost(coords.x, coords.y, coords.z);
}

int CMap::lookupMovementCost(int x, int y, int z) {
    {
        std::lock_guard lock(navigationMutex);
        const auto coords = normalizeCoords(Coords(x, y, z));
        const auto stored = tiles.find(coords);
        if (stored != tiles.end() && stored->second)
            return std::max(1, stored->second->getMovementCost());
        if (auto cell = lookupStaticTerrainCell(coords))
            return std::max(1, cell->second);
    }
    auto tile = resolveTileForLookup(Coords(x, y, z));
    return tile ? std::max(1, tile->getMovementCost()) : 1;
}

int CMap::lookupMovementCost(Coords coords) { return lookupMovementCost(coords.x, coords.y, coords.z); }

std::int64_t CMap::lookupNavigationStepCost(Coords from, Coords to) {
    int fee = std::numeric_limits<int>::max();
    bool matched = false;
    {
        std::lock_guard lock(navigationMutex);
        from = normalizeCoords(from);
        to = normalizeCoords(to);
        if (!navigationEdges.empty()) {
            const auto adjacent = getAdjacentCoords(from);
            if (std::ranges::find(adjacent, to) == adjacent.end()) {
                for (const auto &edge : navigationEdges) {
                    if (edge.enabled &&
                        ((edge.source == from && normalizeCoords(edge.target) == to) ||
                         (edge.bidirectional && edge.target == from && normalizeCoords(edge.source) == to))) {
                        matched = true;
                        fee = std::min(fee, std::max(1, edge.movementCost));
                    }
                }
            }
        }
    }
    const std::int64_t terrain_cost = lookupMovementCost(to);
    return matched ? terrain_cost + fee - 1 : terrain_cost;
}

bool CMap::contains(int x, int y, int z) {
    Coords coords = normalizeCoords(Coords(x, y, z));
    auto it = tiles.find(coords);
    return it != tiles.end();
}

void CMap::addObject(const std::shared_ptr<CMapObject> &mapObject) {
    std::optional<pybind11::gil_scoped_acquire> gil;
    if (Py_IsInitialized())
        gil.emplace();
    if (!addObjectWithoutEvents(mapObject)) {
        return;
    }
    getEventHandler()->gameEvent(mapObject, std::make_shared<CGameEvent>(CGameEvent::CType::onCreate));
    signal("objectChanged", mapObject->getCoords());
}

bool CMap::addObjectWithoutEvents(const std::shared_ptr<CMapObject> &mapObject) {
    std::unique_lock lock(navigationMutex);
    if (!mapObject) {
        vstd::logger::warning("Ignoring null map object");
        return false;
    }
    if (vstd::ctn(mapObjects, mapObject->getName())) {
        vstd::logger::warning("Ignoring duplicate map object:", mapObject->getName());
        return false;
    }
    std::shared_ptr<CCreature> creature = vstd::cast<CCreature>(mapObject);
    mapObject->setOwningMap(this->ptr<CMap>());
    lock.unlock();
    if (creature.get()) {
        if (creature->getLevel() == 0) {
            creature->addExp(0);
            creature->heal(0);
            creature->addMana(0);
        }
        creature->addExp(0);
    }
    lock.lock();
    if (vstd::ctn(mapObjects, mapObject->getName())) {
        if (mapObjects.at(mapObject->getName()) != mapObject)
            mapObject->clearOwningMap(this->ptr<CMap>());
        vstd::logger::warning("Ignoring duplicate map object after initialization:", mapObject->getName());
        return false;
    }
    invalidateObjectSnapshot();
    registerObjectLocked(mapObject);
    bumpNavigationRevision();
    if (!mapObject->getCanStep())
        routingChanged(mapObject->getCoords());
    recordDirectPropertyChanged("objects");
    return true;
}

void CMap::eraseObjectCoordinate(const std::string &registeredName, Coords coords) {
    const auto matches = [&](const auto &entry) {
        recordCoordinateLookupProbe();
        return entry.second == registeredName;
    };
    if (mapObjectsCache.size() == mapObjects.size()) {
        const auto [first, last] = mapObjectsCache.equal_range(normalizeCoords(coords));
        const auto entry = std::find_if(first, last, matches);
        if (entry != last) {
            mapObjectsCache.erase(entry);
            return;
        }
    }
    // A stale position or an extra entry can arise from an out-of-order movement notification.
    // Preserve the registered name's cleanup even when the caller's coordinates no longer match.
    std::erase_if(mapObjectsCache, matches);
}

void CMap::removeObject(const std::shared_ptr<CMapObject> &mapObject) {
    if (auto game = getGame()) {
        game_async::wait(game->getContext()->spawnTask(removeObjectAsync(mapObject)),
                         game->getGui() ? game_async::WaitMode::Frames : game_async::WaitMode::PostedWork);
    } else {
        game_async::run(removeObjectAsync(mapObject), game_async::WaitMode::PostedWork);
    }
}

vstd::task<void> CMap::removeObjectAsync(std::shared_ptr<CMapObject> mapObject) {
    return [](std::shared_ptr<CMap> map, std::shared_ptr<CMapObject> object) -> vstd::task<void> {
        auto loop = vstd::event_loop<>::instance();
        if (!loop->isMainThread()) {
            co_await vstd::post(loop);
        }
        if (!object) {
            co_return;
        }
        std::optional<pybind11::gil_scoped_acquire> gil;
        if (Py_IsInitialized()) {
            gil.emplace();
        }
        std::unique_lock lock(map->navigationMutex);
        auto registered = map->mapObjects.find(object->getName());
        if (registered == map->mapObjects.end() || registered->second != object) {
            co_return;
        }
        map->invalidateObjectSnapshot();
        const auto coords = map->indexedCoordsLocked(registered->first, object);
        map->eraseObjectCoordinate(registered->first, coords);
        map->mapObjects.erase(registered);
        map->bumpNavigationRevision();
        if (!object->getCanStep()) {
            map->routingChanged(coords);
        }
        map->recordDirectPropertyChanged("objects");
        lock.unlock();
        gil.reset();
        struct RemovalOwner {
            std::shared_ptr<CMap> map;
            std::shared_ptr<CMapObject> object;
            bool finished = false;
            ~RemovalOwner() {
                if (!finished) {
                    std::unique_lock lock(map->navigationMutex);
                    if (map->keepsDefeatedPlayerOwner(object)) {
                        return;
                    }
                    for (const auto &current : map->mapObjects | std::views::values) {
                        if (current == object) {
                            return;
                        }
                    }
                    object->clearOwningMap(map);
                }
            }
            void finish() {
                if (finished) {
                    return;
                }
                std::unique_lock lock(map->navigationMutex);
                auto current = map->mapObjects.find(object->getName());
                if ((current == map->mapObjects.end() || current->second != object) &&
                    !map->keepsDefeatedPlayerOwner(object)) {
                    object->clearOwningMap(map);
                }
                finished = true;
            }
        } removalOwner{map, object};
        auto event = std::make_shared<CGameEvent>(CGameEvent::CType::onDestroy);
        std::exception_ptr failure;
        try {
            co_await map->getEventHandler()->gameEventAsync(object, std::move(event));
        } catch (...) {
            failure = std::current_exception();
        }
        removalOwner.finish();
        try {
            map->signal("objectChanged", coords);
        } catch (...) {
            if (!failure) {
                failure = std::current_exception();
            }
        }
        if (failure) {
            std::rethrow_exception(failure);
        }
    }(this->ptr<CMap>(), std::move(mapObject));
}

bool CMap::removeObjectWithoutEvents(const std::shared_ptr<CMapObject> &mapObject) {
    std::lock_guard lock(navigationMutex);
    if (!mapObject) {
        return false;
    }

    auto map_object_it = mapObjects.find(mapObject->getName());
    if (map_object_it == mapObjects.end() || map_object_it->second != mapObject)
        map_object_it = std::ranges::find_if(mapObjects, [&](const auto &entry) { return entry.second == mapObject; });
    if (map_object_it == mapObjects.end()) {
        return false;
    }

    const auto coords = indexedCoordsLocked(map_object_it->first, mapObject);
    invalidateObjectSnapshot();
    eraseObjectCoordinate(map_object_it->first, coords);
    mapObjects.erase(map_object_it);
    mapObject->clearOwningMap(this->ptr<CMap>());
    bumpNavigationRevision();
    if (!mapObject->getCanStep())
        routingChanged(coords);
    recordDirectPropertyChanged("objects");
    signal("objectChanged", coords);
    return true;
}

int CMap::getEntryX() { return entryx; }

int CMap::getEntryY() { return entryy; }

int CMap::getEntryZ() { return entryz; }

void CMap::setEntryX(int x) { entryx = x; }

void CMap::setEntryY(int y) { entryy = y; }

void CMap::setEntryZ(int z) { entryz = z; }

std::shared_ptr<CMapObject> CMap::getObjectByName(const std::string &name) {
    std::lock_guard lock(navigationMutex);
    auto it = mapObjects.find(name);
    if (it != mapObjects.end()) {
        return (*it).second;
    }
    return std::shared_ptr<CMapObject>();
}

bool CMap::isMoving() { return moving; }

void CMap::forObjects(std::function<void(std::shared_ptr<CMapObject>)> func,
                      std::function<bool(std::shared_ptr<CMapObject>)> predicate) {
    // A callback may release the caller's last reference to this registry.
    const auto mapLifetime = weak_from_this().lock();
    const auto snapshot = getObjectSnapshot();
    for (const auto &entry : snapshot->objects) {
        const auto object = entry.lock();
        if (predicate(object)) {
            func(object);
        }
    }
}

std::shared_ptr<const CMap::ObjectSnapshot> CMap::getObjectSnapshot() {
    std::lock_guard lock(navigationMutex);
    if (!objectSnapshot) {
        auto snapshot = std::make_shared<ObjectSnapshot>();
        snapshot->objects.reserve(mapObjects.size());
        for (const auto &object : mapObjects | std::views::values) {
            snapshot->objects.push_back(object);
        }
        if (mapTurnSelectionWork) {
            ++mapTurnSelectionWork->objectSnapshotBuilds;
            mapTurnSelectionWork->objectSnapshotEntries += snapshot->objects.size();
        }
        objectSnapshot = std::move(snapshot);
    }
    return objectSnapshot;
}

std::shared_ptr<const CMap::SimulationSnapshot> CMap::getSimulationSnapshot() {
    if (simulationSnapshot) {
        return simulationSnapshot;
    }
    auto snapshot = std::make_shared<SimulationSnapshot>();
    snapshot->objects = getObjectSnapshot();
    snapshot->revision = simulationSelectionRevision;
    if (mapTurnSelectionWork) {
        ++mapTurnSelectionWork->selectionBuilds;
    }
    for (std::size_t index = 0; index < snapshot->objects->objects.size(); ++index) {
        const auto object = snapshot->objects->objects[index].lock();
        const auto liveProperty = [&](const std::string &key) {
            return !vstd::meta::find_dynamic_property(key, object) && object->hasProperty(key);
        };
        const bool liveProperties = liveProperty("simulationRegion") || liveProperty("alwaysSimulate");
        // Retained foreign entries and computed getters can change without notifying this map.
        if (object->owningMap.lock().get() != this || liveProperties || isSimulationActive(object)) {
            snapshot->activeIndices.push_back(index);
        }
    }
    if (snapshot->revision == simulationSelectionRevision) {
        simulationSnapshot = snapshot;
    }
    return snapshot;
}

CMap::SimulationCursor CMap::simulationObjects() { return SimulationCursor(*this, getSimulationSnapshot()); }

void CMap::invalidateObjectSnapshot() {
    invalidateSimulationSelection();
    if (objectSnapshot && objectSnapshot.use_count() > 1) {
        // A traversal still needs its original membership after registry mutation.
        // The registry owns all entries until this point.
        objectSnapshot->traversalOwners.reserve(objectSnapshot->objects.size());
        for (const auto &entry : objectSnapshot->objects) {
            objectSnapshot->traversalOwners.push_back(entry.lock());
        }
    }
    objectSnapshot.reset();
}

void CMap::invalidateSimulationSelection() {
    ++simulationSelectionRevision;
    simulationSnapshot.reset();
}

void CMap::forTiles(std::function<void(std::shared_ptr<CTile>)> func,
                    std::function<bool(std::shared_ptr<CTile>)> predicate) {
    const bool probing = mapTileTraversalProbeEnabled.load(std::memory_order_relaxed);
    for (std::shared_ptr<CTile> tile : tiles | std::views::values | std::views::filter(predicate)) {
        if (probing)
            mapDirectTileVisitCounter.fetch_add(1, std::memory_order_relaxed);
        func(tile);
    }
}

void CMap::removeObjects(std::function<bool(std::shared_ptr<CMapObject>)> func) {
    auto clone = mapObjects;
    for (std::shared_ptr<CMapObject> object : clone | std::views::values | std::views::filter(func)) {
        removeObject(object);
    }
}

void CMap::move() {
    auto game = getGame();
    if (game) {
        auto context = game->getContext();
        game_async::wait(context->spawnTask(moveAsync()), game_async::WaitMode::PostedWork);
    } else {
        game_async::run(moveAsync(), game_async::WaitMode::PostedWork);
    }
}

vstd::task<void> CMap::moveAsync() { return moveOwnedAsync(this->ptr<CMap>(), {}); }

vstd::task<void> CMap::moveAsync(CMovementPresenter presenter) {
    return moveOwnedAsync(this->ptr<CMap>(), std::move(presenter));
}

vstd::task<void> CMap::movePresentedAsync(CMovementPresentation presentation) {
    auto presenter = std::move(presentation.presentStep);
    return moveOwnedAsync(this->ptr<CMap>(), std::move(presenter), std::move(presentation));
}

vstd::task<void> CMap::moveOwnedAsync(std::shared_ptr<CMap> map, CMovementPresenter presenter,
                                      CMovementPresentation presentation) {
    auto loop = vstd::event_loop<>::instance();
    if (!loop->isMainThread()) {
        co_await vstd::post(loop);
    }

    if (map->moving) {
        vstd::logger::fatal("Invalid move request");
    }

    auto game = map->getGame();
    // Do not begin a new movement/controller cycle once a map transition has been queued. The
    // pending transition will swap the active map, so running another turn on the old map would
    // only schedule controller tasks whose results must then be discarded as stale.
    if (auto sceneManager = game ? game->getSceneManager() : nullptr;
        sceneManager && sceneManager->isTransitionPending()) {
        co_return;
    }

    map->moving = true;
    MovementPresentationCleanup cleanup(std::move(presentation.cancel));

    try {
        const auto stop = co_await vstd::thisTaskStopToken();
        vstd::logger::debug("Turn:", map->turn);

        auto transitionContext = game ? game->getContext() : nullptr;
        const auto expectedGeneration = transitionContext ? transitionContext->captureTransitionGeneration()
                                                          : CGameContext::TransitionGeneration{0};
        const auto expectedSimulationRegionRevision = map->simulationRegionRevision;
        auto canApplyDeferredMoveWork = [map, transitionContext, expectedGeneration,
                                         expectedSimulationRegionRevision]() {
            if (map->simulationRegionRevision != expectedSimulationRegionRevision) {
                return false;
            }
            if (transitionContext && !transitionContext->isTransitionGenerationCurrent(expectedGeneration)) {
                return false;
            }
            auto game = map->getGame();
            return !game || game->getMap() == map;
        };
        auto finishInterruptedRegionTurn = [map, transitionContext, expectedGeneration,
                                            expectedSimulationRegionRevision]() {
            map->moving = false;
            auto owner = map->getGame();
            if (map->simulationRegionRevision != expectedSimulationRegionRevision &&
                (!transitionContext || transitionContext->isTransitionGenerationCurrent(expectedGeneration)) &&
                (!owner || owner->getMap() == map)) {
                ++map->turn;
                map->recordDirectPropertyChanged("turn");
                map->signal("turnPassed");
            }
        };

        game.reset();
        auto turnObjects = map->simulationObjects();
        while (auto object = turnObjects.next()) {
            if (!canApplyDeferredMoveWork()) {
                finishInterruptedRegionTurn();
                co_return;
            }
            if (!map->isSimulationActive(object)) {
                continue;
            }
            auto event = std::make_shared<CGameEvent>(CGameEvent::CType::onTurn);
            co_await map->getEventHandler()->gameEventAsync(object, std::move(event));
        }
        if (!canApplyDeferredMoveWork()) {
            finishInterruptedRegionTurn();
            co_return;
        }

        auto is_active_creature = [map](const std::shared_ptr<CCreature> &creature) {
            return creature && creature->getMap() == map && map->getObjectByName(creature->getName()) == creature &&
                   creature->isAlive() && map->isSimulationActive(creature);
        };

        auto should_interrupt_after_step = [map](const std::shared_ptr<CCreature> &creature, const Coords &target) {
            auto objects = map->getObjectsAtCoords(target);
            return std::any_of(objects.begin(), objects.end(), [&](const auto &object) {
                return object != creature && (vstd::cast<CCreature>(object) ||
                                              (vstd::cast<CVisitable>(object) && !vstd::cast<CItem>(object)));
            });
        };

        auto pred = [is_active_creature](std::shared_ptr<CMapObject> object) {
            auto creature = vstd::cast<CCreature>(object);
            return creature && vstd::castable<CMoveable>(object) && is_active_creature(creature);
        };

        struct PlannedCreature {
            std::shared_ptr<CCreature> creature;
            Coords origin;
            std::shared_ptr<CController> controller;
        };
        std::vector<PlannedCreature> plannedCreatures;
        std::vector<vstd::task_handle<Coords>> pending;
        vstd::task_group standalone_plans;
        std::shared_ptr<CNavigationBudget> batchBudget;
        std::optional<std::pmr::vector<std::shared_ptr<CTargetController::NativeBatch>>> pursuitBatches;
        auto stationary = [](Coords origin) -> vstd::task<Coords> { co_return origin; };
        auto spawnPlan = [&](vstd::task<Coords> plan) {
            return transitionContext ? transitionContext->spawnTask(std::move(plan))
                                     : standalone_plans.spawn(std::move(plan), vstd::loopScheduler(loop));
        };
        for (auto actorObjects = map->simulationObjects(); auto object = actorObjects.next();) {
            if (!canApplyDeferredMoveWork())
                break;
            if (!pred(object))
                continue;
            auto creature = vstd::cast<CCreature>(object);
            // A result is valid only from the cell observed before controller work, including
            // when an earlier actor's combat synchronously respawns this same live instance.
            auto controller = creature->getController();
            const auto origin = map->normalizeCoords(creature->getCoords());
            plannedCreatures.push_back({creature, origin, controller});
            pending.emplace_back();
            if (typeid(*controller) == typeid(CTargetController)) {
                const auto nativeController = std::static_pointer_cast<CTargetController>(controller);
                const auto target = map->getObjectByName(nativeController->getTarget());
                if (target) {
                    try {
                        if (!pursuitBatches) {
                            batchBudget = map->getNavigationService()->budget();
                            pursuitBatches.emplace(batchBudget.get());
                        }
                        auto found = std::ranges::find_if(*pursuitBatches,
                                                          [&](const auto &batch) { return batch->target == target; });
                        if (found == pursuitBatches->end()) {
                            pursuitBatches->push_back(std::allocate_shared<CTargetController::NativeBatch>(
                                CNavigationAllocator<CTargetController::NativeBatch>(batchBudget), batchBudget, map,
                                target));
                            found = pursuitBatches->end() - 1;
                        }
                        (*found)->requests.push_back(
                            {creature, nativeController, origin, origin, plannedCreatures.size() - 1});
                    } catch (const std::bad_alloc &) {
                        pending.back() = spawnPlan(stationary(origin));
                    }
                }
            }
        }
        // Start pursuit workers before a synchronous controller can enter a Python tile factory.
        if (pursuitBatches) {
            for (const auto &batch : *pursuitBatches) {
                if (batch->requests.empty())
                    continue;
                auto plan = CTargetController::controlNativeBatchAsync(batch);
                const auto completion = transitionContext
                                            ? transitionContext->spawnTask(std::move(plan))
                                            : standalone_plans.spawn(std::move(plan), vstd::loopScheduler(loop));
                for (std::size_t index = 0; index < batch->requests.size(); ++index) {
                    auto result = CTargetController::nativeBatchStepAsync(batch, index, completion);
                    pending[batch->requests[index].outputIndex] = spawnPlan(std::move(result));
                }
            }
        }

        for (std::size_t index = 0; index < plannedCreatures.size(); ++index) {
            if (pending[index])
                continue;
            auto &planned = plannedCreatures[index];
            if (!canApplyDeferredMoveWork() || !is_active_creature(planned.creature)) {
                planned.controller.reset();
                pending[index] = spawnPlan(stationary(planned.origin));
                continue;
            }
            // An earlier synchronous controller may have replaced the controller or moved this actor.
            planned.controller = planned.creature->getController();
            planned.origin = map->normalizeCoords(planned.creature->getCoords());
            pending[index] = spawnPlan(planned.controller->controlAsync(planned.creature));
        }

        game.reset();
        auto plannedCoordinates = co_await vstd::whenAll(std::move(pending));
        if (!loop->isMainThread()) {
            co_await vstd::post(loop);
        }
        if (pursuitBatches) {
            for (const auto &batch : *pursuitBatches) {
                const auto current = batch->completed && batch->isCurrent();
                for (const auto &request : batch->requests)
                    if (!current || request.creature->getController() != request.controller ||
                        request.controller->getTarget() != batch->targetName)
                        plannedCoordinates[request.outputIndex] = request.origin;
                batch->requests.clear();
            }
        }
        auto interruptPlanned = [&] {
            for (const auto &planned : plannedCreatures) {
                if (planned.controller)
                    planned.controller->interrupt(planned.creature);
            }
        };
        if (map->simulationRegionRevision != expectedSimulationRegionRevision) {
            interruptPlanned();
            finishInterruptedRegionTurn();
            co_return;
        }
        std::list<std::pair<PlannedCreature, Coords>> coordinates;
        if (canApplyDeferredMoveWork()) {
            for (std::size_t index = 0; index < plannedCoordinates.size(); ++index) {
                if (plannedCreatures[index].controller)
                    coordinates.emplace_back(plannedCreatures[index], plannedCoordinates[index]);
            }
        }

        // Avoid owning structured-binding copies across suspension; GCC 15 retains their references.
        for (const auto &coordinate : coordinates) {
            const auto &planned = coordinate.first;
            const auto coords = coordinate.second;
            if (!canApplyDeferredMoveWork()) {
                break;
            }
            auto creature = planned.creature;
            auto controller_ptr = planned.controller;
            if (creature->getController() != controller_ptr || !is_active_creature(creature)) {
                controller_ptr->interrupt(creature);
                continue;
            }

            const auto player_controller = std::dynamic_pointer_cast<CPlayerController>(controller_ptr);
            if (player_controller && player_controller->getMovementSuspended()) {
                controller_ptr->interrupt(creature);
                continue;
            }
            auto current = map->normalizeCoords(creature->getCoords());
            if (current != planned.origin) {
                controller_ptr->interrupt(creature);
                continue;
            }
            auto target = map->normalizeCoords(coords);
            if (target == current) {
                controller_ptr->interrupt(creature);
                continue;
            }
            if (map->isNavigationBlocked(current, target) || !map->canStep(target)) {
                controller_ptr->interrupt(creature);
                continue;
            }

            if (presentation.beforeStep) {
                co_await presentation.beforeStep(creature, current, target);
                if (!loop->isMainThread())
                    co_await vstd::post(loop);
                if (stop.stop_requested())
                    throw vstd::task_cancelled();
                if (loop->quitRequested()) {
                    map->moving = false;
                    co_return;
                }
                if (!canApplyDeferredMoveWork() || creature->getController() != controller_ptr ||
                    !is_active_creature(creature) || map->normalizeCoords(creature->getCoords()) != current ||
                    map->isNavigationBlocked(current, target) || !map->canStep(target) ||
                    (player_controller && player_controller->getMovementSuspended())) {
                    controller_ptr->interrupt(creature);
                    continue;
                }
            }

            const bool interrupt_after_step = should_interrupt_after_step(creature, target);
            vstd::move_only_function<bool()> commitAllowed;
            if (player_controller) {
                commitAllowed = [creature, controller_ptr, player_controller] {
                    return creature->getController() == controller_ptr && !player_controller->getMovementSuspended();
                };
            }
            co_await creature->moveToAsync(target, {}, presenter, std::move(commitAllowed));

            if (!canApplyDeferredMoveWork() || creature->getController() != controller_ptr ||
                !is_active_creature(creature) || map->normalizeCoords(creature->getCoords()) != target) {
                controller_ptr->interrupt(creature);
                continue;
            }

            controller_ptr->onStepCommitted(creature, target);
            if (interrupt_after_step) {
                controller_ptr->interrupt(creature);
            }
        }

        if (map->simulationRegionRevision != expectedSimulationRegionRevision) {
            interruptPlanned();
            finishInterruptedRegionTurn();
            co_return;
        }
        if ((presentation.beforeStep || presentation.finish) && !canApplyDeferredMoveWork()) {
            map->moving = false;
            co_return;
        }
        if (presentation.finish) {
            co_await presentation.finish();
            if (!loop->isMainThread())
                co_await vstd::post(loop);
            if (stop.stop_requested())
                throw vstd::task_cancelled();
            if (loop->quitRequested() || !canApplyDeferredMoveWork()) {
                finishInterruptedRegionTurn();
                co_return;
            }
        }

        {
            auto endingObjects = map->simulationObjects();
            while (auto object = endingObjects.next()) {
                if (map->simulationRegionRevision != expectedSimulationRegionRevision) {
                    break;
                }
                if (auto creature = vstd::cast<CCreature>(object); creature && map->isSimulationActive(object)) {
                    creature->getController()->onTurnEnded(creature);
                }
            }
        }

        if (map->simulationRegionRevision != expectedSimulationRegionRevision) {
            interruptPlanned();
            finishInterruptedRegionTurn();
            co_return;
        }

        map->moving = false;
        map->turn++;
        map->recordDirectPropertyChanged("turn");
        map->signal("turnPassed");
        cleanup.release();
    } catch (...) {
        map->moving = false;
        throw;
    }
}

int CMap::getTurn() { return turn; }

bool CMap::getPermanentPlayerDeath() const { return permanentPlayerDeath; }

void CMap::setPermanentPlayerDeath(bool permanent) {
    if (permanentPlayerDeath == permanent) {
        return;
    }
    if (!permanent && hasRetainedTerminalPlayer()) {
        throw std::logic_error("Cannot disable permanent death while the terminal player is retained.");
    }
    permanentPlayerDeath = permanent;
    recordDirectPropertyChanged("permanentPlayerDeath");
}

std::shared_ptr<CPlayer> CMap::getDefeatedPlayer() const { return defeatedPlayer; }

void CMap::setDefeatedPlayer(std::shared_ptr<CPlayer> defeated) {
    if (defeatedPlayer == defeated) {
        return;
    }
    if (hasRetainedTerminalPlayer()) {
        throw std::logic_error("Cannot replace the retained terminal player through its public property.");
    }
    defeatedPlayer = std::move(defeated);
    recordDirectPropertyChanged("defeatedPlayer");
}

bool CMap::hasRetainedTerminalPlayer() {
    return keepsDefeatedPlayerOwner(defeatedPlayer) && !getObjectByName("player");
}

void CMap::resetDefeatedPlayerForAssignment(const std::shared_ptr<CPlayer> &replacement) {
    if (!defeatedPlayer) {
        return;
    }
    if (defeatedPlayer != replacement) {
        defeatedPlayer->clearOwningMap(this->ptr<CMap>());
    }
    defeatedPlayer.reset();
    recordDirectPropertyChanged("defeatedPlayer");
}

bool CMap::keepsDefeatedPlayerOwner(const std::shared_ptr<CMapObject> &object) {
    return permanentPlayerDeath && defeatedPlayer && defeatedPlayer == object && player == defeatedPlayer &&
           !defeatedPlayer->isAlive() && defeatedPlayer->getName() == "player" && getGame() &&
           defeatedPlayer->getGame() == getGame() && defeatedPlayer->owningMap.lock().get() == this;
}

std::string CMap::getActiveSimulationRegion() const { return activeSimulationRegion; }

void CMap::setActiveSimulationRegion(std::string region) {
    if (activeSimulationRegion == region) {
        return;
    }
    activeSimulationRegion = std::move(region);
    ++simulationRegionRevision;
    invalidateSimulationSelection();
    recordDirectPropertyChanged("activeSimulationRegion");
}

bool CMap::isSimulationActive(const std::shared_ptr<CMapObject> &object) const {
    if (mapTurnSelectionWork) {
        ++mapTurnSelectionWork->simulationChecks;
    }
    if (!object) {
        return false;
    }
    if (activeSimulationRegion.empty() || object == player || object->getBoolProperty("alwaysSimulate")) {
        return true;
    }
    const auto region = object->getStringProperty("simulationRegion");
    return region.empty() || region == activeSimulationRegion;
}

void CMap::setTurn(int turn) {
    this->turn = turn;
    recordDirectPropertyChanged("turn");
}

void CMap::setTiles(std::set<std::shared_ptr<CTile>> objects) {
    std::lock_guard lock(navigationMutex);
    auto map = this->ptr<CMap>();
    for (const auto &[coords, tile] : tiles) {
        if (tile) {
            tile->removeTerrainObserver(this);
            tile->clearOwningMap(map);
        }
    }
    tiles.clear();
    navigationTileExtentCount = 0;
    navigationTileExtentOverflow = false;
    for (const auto &ob : objects) {
        if (!ob) {
            continue;
        }
        ob->setOwningMap(map);
        auto coords = normalizeCoords(ob->getCoords());
        tiles[coords] = ob;
        includeNavigationTile(coords);
    }
    for (const auto &[coords, tile] : tiles)
        tile->addTerrainObserver(map);
    terrainChanged();
    bumpNavigationRevision();
    routingChanged();
    recordDirectPropertyChanged("tiles");
}

std::set<std::shared_ptr<CTile>> CMap::getTiles() {
    std::set<std::shared_ptr<CTile>> result;
    for (const auto &[coords, tile] : tiles) {
        result.insert(tile);
    }
    if (mapTileTraversalProbeEnabled.load(std::memory_order_relaxed)) {
        mapTileSnapshotCounter.fetch_add(1, std::memory_order_relaxed);
        mapTileSnapshotReferenceCounter.fetch_add(result.size(), std::memory_order_relaxed);
    }
    return result;
}

void CMap::setObjectsChecked(std::set<std::shared_ptr<CMapObject>> objects) {
    std::lock_guard lock(navigationMutex);
    std::map<std::string, std::shared_ptr<CMapObject>> byName;
    for (const auto &object : objects) {
        if (!object)
            throw std::runtime_error("Saved map contains null object");
        if (object->getName().empty())
            throw std::runtime_error("Saved map contains object with empty name");
        if (!byName.try_emplace(object->getName(), object).second)
            throw std::runtime_error("Saved map contains duplicate object name: " + object->getName());
    }
    // The input set is ordered by address. Insert by name so allocations cannot change the turn snapshot.
    replaceObjectsLocked(byName | std::views::values);
}

void CMap::setObjects(std::set<std::shared_ptr<CMapObject>> objects) {
    std::lock_guard lock(navigationMutex);
    replaceObjectsLocked(objects);
}

void CMap::renameObject(CGameObject &object, std::string name) {
    std::lock_guard lock(navigationMutex);
    auto registered = mapObjects.find(object.name);
    if (registered == mapObjects.end() || registered->second.get() != &object) {
        object.name = std::move(name);
        return;
    }
    if (name.empty() || name == "player" || object.name == "player" || mapObjects.contains(name)) {
        vstd::logger::warning("Ignoring invalid registered object rename:", object.name, name);
        return;
    }

    const auto renamed = registered->second;
    const auto coords = normalizeCoords(renamed->getCoords());
    invalidateObjectSnapshot();
    auto entry = mapObjects.extract(registered);
    entry.key() = name;
    mapObjects.insert(std::move(entry));
    const auto [first, last] = mapObjectsCache.equal_range(coords);
    for (auto it = first; it != last; ++it) {
        if (it->second == object.name)
            it->second = name;
    }
    bool renamedEdge = false;
    for (auto &edge : navigationEdges) {
        if (edge.sourceObjectName == object.name) {
            edge.sourceObjectName = name;
            renamedEdge = true;
        }
    }
    object.name = std::move(name);
    bumpNavigationRevision();
    if (renamedEdge)
        routingChanged();
    recordDirectPropertyChanged("objects");
    renamed->recordDirectPropertyChanged("name");
}

Coords CMap::indexedCoordsLocked(const std::string &name, const std::shared_ptr<CMapObject> &object) const {
    return name == "player" ? indexedPlayerCoords : object->getCoords();
}

void CMap::registerObjectLocked(const std::shared_ptr<CMapObject> &object) {
    const auto name = object->getName();
    const auto coords = object->getCoords();
    mapObjects[name] = object;
    mapObjectsCache.emplace(normalizeCoords(coords), name);
    if (name == "player")
        indexedPlayerCoords = coords;
}

void CMap::replaceObjectsLocked(const auto &objects) {
    invalidateObjectSnapshot();
    auto map = this->ptr<CMap>();
    for (const auto &[name, object] : mapObjects) {
        if (object) {
            object->clearOwningMap(map);
        }
    }
    mapObjects.clear();
    mapObjectsCache.clear();
    for (const auto &ob : objects) {
        if (!ob) {
            vstd::logger::warning("Ignoring null map object in CMap::setObjects");
            continue;
        }
        ob->setOwningMap(map);
        registerObjectLocked(ob);
    }
    bumpNavigationRevision();
    routingChanged();
    recordDirectPropertyChanged("objects");
}

std::set<std::shared_ptr<CMapObject>> CMap::getObjects() {
    std::set<std::shared_ptr<CMapObject>> result;
    for (const auto &[name, object] : mapObjects) {
        result.insert(object);
    }
    return result;
}

void CMap::dumpPaths(std::string path) {
    auto currentPlayer = getPlayer();
    if (!currentPlayer) {
        vstd::logger::warning("Cannot dump paths without a player");
        return;
    }
    CPathFinder::saveMap(
        currentPlayer->getCoords(), [this](auto coords) { return this->canStep(coords); }, path,
        [](auto) -> std::optional<Coords> { return std::nullopt; },
        [this](auto coords) { return this->getNavigationNeighbors(coords); },
        CPathFinder::mapHeuristic(this->ptr<CMap>()),
        [this](auto from, auto to) { return this->lookupNavigationStepCost(from, to); });
}

std::set<std::shared_ptr<CTrigger>> CMap::getTriggers() {
    std::set<std::shared_ptr<CTrigger>> triggers;
    for (const auto &trigger : getEventHandler()->getTriggers()) {
        if (!dynamic_cast<CCustomTrigger *>(trigger.get())) {
            triggers.insert(trigger);
        }
    }
    return triggers;
}

void CMap::setTriggers(std::set<std::shared_ptr<CTrigger>> triggers) {
    for (auto trigger : triggers) {
        if (!trigger) {
            vstd::logger::warning("Ignoring null trigger in CMap::setTriggers");
            continue;
        }
        getEventHandler()->registerTrigger(trigger);
    }
}

void CMap::setMapName(std::string mapName) { this->mapName = mapName; }

std::string CMap::getMapName() { return mapName; }

std::string CMap::getCombatHistory() { return combatHistory; }

void CMap::setCombatHistory(std::string history) { combatHistory = std::move(history); }

void CMap::objectMoved(const std::shared_ptr<CMapObject> &object, Coords _old, Coords _new) {
    std::lock_guard lock(navigationMutex);
    if (!object) {
        return;
    }
    const auto name = object->getName();
    if (name == "player") {
        _old = indexedPlayerCoords;
        indexedPlayerCoords = _new;
    }
    _old = normalizeCoords(_old);
    _new = normalizeCoords(_new);
    if (CPlaytestTrace::enabled() && _old != _new) {
        json fields = {
            {"committed", true},
            {"from", CPlaytestTrace::coords(_old)},
            {"object", CPlaytestTrace::objectRef(object)},
            {"to", CPlaytestTrace::coords(_new)},
        };
        CPlaytestTrace::addMapContext(fields, this->ptr<CMap>());
        CPlaytestTrace::record("movement", fields);
    }
    auto range = mapObjectsCache.equal_range(_old);
    for (auto it = range.first; it != range.second;) {
        if (it->second == name)
            it = mapObjectsCache.erase(it);
        else
            ++it;
    }

    mapObjectsCache.emplace(_new, name);
    bumpNavigationRevision();
    if (!object->getCanStep() && _old != _new) {
        routingChanged(_old);
        routingChanged(_new);
    }
    recordDirectPropertyChanged("objects");

    signal("objectChanged", _old);
    if (_old != _new) {
        signal("objectChanged", _new);
    }
}

std::set<std::shared_ptr<CMapObject>> CMap::getObjectsAtCoords(Coords coords) {
    std::lock_guard lock(navigationMutex);
    coords = normalizeCoords(coords);
    std::set<std::shared_ptr<CMapObject>> ret;
    auto range = mapObjectsCache.equal_range(coords);
    for (auto it = range.first; it != range.second; it++) {
        recordCoordinateLookupProbe();
        if (auto ob = getObjectByName(it->second)) {
            ret.insert(ob);
        }
    }
    return ret;
}

void CMap::forObjectsAtCoords(Coords coords, std::function<void(std::shared_ptr<CMapObject>)> func,
                              std::function<bool(std::shared_ptr<CMapObject>)> predicate) {
    auto clone = getObjectsAtCoords(coords);
    for (auto object : clone) {
        if (predicate(object)) {
            func(object);
        }
    }
}

void CMap::addObject(const std::shared_ptr<CMapObject> &mapObject, Coords coords) {
    if (this->canStep(coords)) {
        if (mapObject) {
            addObject(mapObject);
            mapObject->moveTo(coords.x, coords.y, coords.z);
        }
    }
}

vstd::task<void> CMap::addObjectWithEventsAsync(std::shared_ptr<CMapObject> mapObject,
                                                vstd::move_only_function<vstd::task<void>()> afterCreate) {
    return [](std::shared_ptr<CMap> map, std::shared_ptr<CMapObject> object,
              vstd::move_only_function<vstd::task<void>()> afterCreate) -> vstd::task<void> {
        auto loop = vstd::event_loop<>::instance();
        if (!loop->isMainThread()) {
            co_await vstd::post(loop);
        }
        if (!object) {
            co_return;
        }
        const auto stop = co_await vstd::thisTaskStopToken();
        auto owner = map->getGame();
        auto context = owner ? owner->getContext() : nullptr;
        std::weak_ptr<CGame> weakGame = owner;
        const auto activeMap = owner ? owner->getMap() : nullptr;
        const auto generation = context ? context->captureTransitionGeneration() : 0;
        owner.reset();
        if (stop.stop_requested() || (context && !context->isActive())) {
            throw vstd::task_cancelled();
        }
        const auto origin = object->getCoords();
        const auto name = object->getName();
        {
            std::optional<pybind11::gil_scoped_acquire> gil;
            if (Py_IsInitialized()) {
                gil.emplace();
            }
            if (!map->addObjectWithoutEvents(object)) {
                co_return;
            }
        }
        std::exception_ptr failure;
        try {
            co_await map->getEventHandler()->gameEventAsync(object,
                                                            std::make_shared<CGameEvent>(CGameEvent::CType::onCreate));
        } catch (...) {
            failure = std::current_exception();
        }
        map->signal("objectChanged", object->getCoords());
        if (failure) {
            std::rethrow_exception(failure);
        }
        if (stop.stop_requested() || (context && !context->isActive())) {
            throw vstd::task_cancelled();
        }
        owner = weakGame.lock();
        if (object->getMap() != map || object->getGame() != owner || object->getName() != name ||
            object->getCoords() != origin || map->getObjectByName(name) != object ||
            (owner && owner->getMap() != activeMap) ||
            (context && !context->isTransitionGenerationCurrent(generation))) {
            co_return;
        }
        owner.reset();
        co_await afterCreate();
    }(this->ptr<CMap>(), std::move(mapObject), std::move(afterCreate));
}

vstd::task<void> CMap::moveCreatedObjectAsync(std::shared_ptr<CMap> map, std::shared_ptr<CMapObject> object,
                                              Coords coords) {
    if (map->canStep(coords)) {
        co_await object->moveToAsync(coords);
    }
}

vstd::task<void> CMap::finishPlayerCreationAsync(std::shared_ptr<CMap> map, std::shared_ptr<CPlayer> player,
                                                 std::optional<Coords> target) {
    if (map->getPlayer() != player || map->getObjectByName("player") != player) {
        co_return;
    }
    if (target) {
        co_await player->moveToAsync(*target);
    } else {
        // A transition enters a new map directly, without a destination leave or retreat cell.
        co_await player->afterMoveAsync();
    }
}

vstd::task<void> CMap::addObjectAsync(std::shared_ptr<CMapObject> mapObject, Coords coords) {
    return [](std::shared_ptr<CMap> map, std::shared_ptr<CMapObject> object, Coords coords) -> vstd::task<void> {
        auto loop = vstd::event_loop<>::instance();
        if (!loop->isMainThread()) {
            co_await vstd::post(loop);
        }
        if (object && map->canStep(coords)) {
            co_await map->addObjectWithEventsAsync(
                object, [map, object, coords] { return moveCreatedObjectAsync(map, object, coords); });
        }
    }(this->ptr<CMap>(), std::move(mapObject), coords);
}

Coords CMap::getEntry() { return Coords(getEntryX(), getEntryY(), getEntryZ()); }

bool CMap::hasBounds(int z) const { return vstd::ctn(xBounds, z) && vstd::ctn(yBounds, z); }

bool CMap::isOutOfBounds(Coords coords) const {
    return hasBounds(coords.z) &&
           (coords.x < 0 || coords.y < 0 || coords.x > xBounds.at(coords.z) || coords.y > yBounds.at(coords.z));
}

bool CMap::isWithinBounds(Coords coords) const { return !isOutOfBounds(normalizeCoords(coords)); }

std::string CMap::fallbackTileType(Coords coords) const {
    if (isOutOfBounds(coords)) {
        return vstd::ctn(outOfBoundsTiles, coords.z) && !outOfBoundsTiles.at(coords.z).empty()
                   ? outOfBoundsTiles.at(coords.z)
                   : "MountainTile";
    }
    return vstd::ctn(defaultTiles, coords.z) && !defaultTiles.at(coords.z).empty() ? defaultTiles.at(coords.z)
                                                                                   : "GrassTile";
}

std::shared_ptr<CTile> CMap::resolveTileForLookup(Coords coords) {
    std::shared_ptr<CGame> game;
    std::string type;
    {
        std::lock_guard lock(navigationMutex);
        coords = normalizeCoords(coords);
        auto found = tiles.find(coords);
        if (found != tiles.end())
            return found->second;
        game = getGame();
        const auto rasterType = staticTerrainTileType(coords);
        type = rasterType ? *rasterType : fallbackTileType(coords);
    }
    if (!game)
        return nullptr;
    std::optional<pybind11::gil_scoped_acquire> gil;
    if (Py_IsInitialized())
        gil.emplace();
    return game->createObject<CTile>(type);
}

int CMap::normalizeAxis(int value, int z, bool wrapAxis, const std::map<int, int> &bounds) const {
    if (!wrapAxis || !vstd::ctn(bounds, z)) {
        return value;
    }
    return normalize_wrapped_axis(value, bounds.at(z));
}

Coords CMap::normalizeCoords(Coords coords) const {
    coords.x = normalizeAxis(coords.x, coords.z, wrapsX(coords.z), xBounds);
    coords.y = normalizeAxis(coords.y, coords.z, wrapsY(coords.z), yBounds);
    return coords;
}

std::vector<Coords> CMap::getAdjacentCoords(Coords coords, bool includeSelf) const {
    const auto walls = navigationWallsAt(coords);
    const auto origin = walls ? normalizeCoords(coords) : coords;
    std::vector<Coords> adjacent;
    adjacent.reserve(includeSelf ? 5 : 4);
    auto add = [&](Coords candidate) {
        candidate = normalizeCoords(candidate);
        if (walls && (walls & CNavigationWalls::direction(origin, candidate)))
            return;
        if (std::ranges::find(adjacent, candidate) == adjacent.end())
            adjacent.push_back(candidate);
    };
    if (includeSelf)
        add(coords);
    for (auto delta : {EAST, WEST, SOUTH, NORTH}) {
        auto x = static_cast<std::int64_t>(coords.x) + delta.x;
        auto y = static_cast<std::int64_t>(coords.y) + delta.y;
        if (wrapsX(coords.z) && xBounds.contains(coords.z) && xBounds.at(coords.z) >= 0) {
            auto size = static_cast<std::int64_t>(xBounds.at(coords.z)) + 1;
            x = (x % size + size) % size;
        }
        if (wrapsY(coords.z) && yBounds.contains(coords.z) && yBounds.at(coords.z) >= 0) {
            auto size = static_cast<std::int64_t>(yBounds.at(coords.z)) + 1;
            y = (y % size + size) % size;
        }
        if (x >= INT_MIN && x <= INT_MAX && y >= INT_MIN && y <= INT_MAX)
            add(Coords(static_cast<int>(x), static_cast<int>(y), coords.z));
    }
    return adjacent;
}

Coords CMap::getShortestDelta(Coords from, Coords to) const {
    const auto normalized_from = normalizeCoords(from);
    const auto normalized_to = normalizeCoords(to);
    auto dx = static_cast<std::int64_t>(normalized_to.x) - normalized_from.x;
    auto dy = static_cast<std::int64_t>(normalized_to.y) - normalized_from.y;

    if (wrapsX(normalized_from.z) && xBounds.contains(normalized_from.z)) {
        const auto width = static_cast<std::int64_t>(xBounds.at(normalized_from.z)) + 1;
        if (width > 0 && std::abs(dx) > width / 2)
            dx += dx > 0 ? -width : width;
    }
    if (wrapsY(normalized_from.z) && yBounds.contains(normalized_from.z)) {
        const auto height = static_cast<std::int64_t>(yBounds.at(normalized_from.z)) + 1;
        if (height > 0 && std::abs(dy) > height / 2)
            dy += dy > 0 ? -height : height;
    }

    auto narrow = [](std::int64_t value) {
        return static_cast<int>(std::clamp<std::int64_t>(value, INT_MIN, INT_MAX));
    };
    return Coords(narrow(dx), narrow(dy), narrow(static_cast<std::int64_t>(normalized_to.z) - normalized_from.z));
}

double CMap::getDistance(Coords from, Coords to) const { return getShortestDelta(from, to).getDist(ZERO); }

bool CMap::wrapsX(int z) const { return vstd::ctn(wrapX, z) && wrapX.at(z) != 0; }

bool CMap::wrapsY(int z) const { return vstd::ctn(wrapY, z) && wrapY.at(z) != 0; }

void CMap::registerPlayerTriggers() {
    if (playerTriggersRegistered) {
        return;
    }
    playerTriggersRegistered = true;

    auto restartTrigger = std::make_shared<CCustomTrigger>("player", "onDestroy", [](auto object, auto event) {
        auto _player = vstd::cast<CPlayer>(object);
        auto map = _player->getMap();
        if (map->getPermanentPlayerDeath()) {
            if (!_player->isAlive() && _player == map->player && _player->getName() == "player" &&
                _player->getGame() == map->getGame() && _player->owningMap.lock() == map &&
                !map->getObjectByName("player")) {
                map->setDefeatedPlayer(_player);
            }
            return;
        }
        map->addObject(_player);
        _player->relocateWithoutMoveHooks(map->getEntry());
        _player->setHp(1);
    });

    auto turnTrigger =
        std::make_shared<CCustomTrigger>("player", "onTurn", [](auto object, auto event) -> vstd::task<void> {
            auto _player = vstd::cast<CPlayer>(object);
            _player->addMana(_player->getManaRegRate());
            _player->incTurn();
            co_await _player->checkQuestsAsync();
        });

    getEventHandler()->registerTrigger(restartTrigger);
    getEventHandler()->registerTrigger(turnTrigger);
}

std::set<std::shared_ptr<CMapObject>> CMap::getSceneRetiredObjects() { return sceneRetiredObjects; }

void CMap::setSceneRetiredObjects(std::set<std::shared_ptr<CMapObject>> objects) {
    objects.erase(nullptr);
    for (const auto &object : objects)
        sceneRetiredLifetimeOwners.insert(object);
    sceneRetiredObjects = std::move(objects);
    recordDirectPropertyChanged("sceneRetiredObjects");
}
