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
#pragma once

#include <cstddef>
#include <cstdint>
#include <atomic>
#include <array>
#include <mutex>
#include <span>
#include <unordered_map>
#include <vlazy.h>

#include "core/CGameContext.h"
#include "core/CGlobal.h"
#include "core/CMovementPresenter.h"

#include "object/CGameObject.h"
#include "core/CProvider.h"
#include "core/CUtil.h"
#include "handler/CHandler.h"

class CTile;

class CPlayer;

class CInteraction;

class CObjectHandler;

class CScriptHandler;

class CEventHandler;

class CMapObject;

class CTrigger;

class CGame;
class CNavigationService;
class CNavigationSnapshot;
struct CNavigationCell;

struct CNavigationEdge {
    Coords source;
    Coords target;
    bool enabled = true;
    bool bidirectional = false;
    int movementCost = 1;
    std::optional<std::string> sourceObjectName;

    bool operator==(const CNavigationEdge &other) const = default;
};

// A partition is narrower than a tile. Both cells stay walkable and the same immutable
// crossing rules are shared by live movement, drawing and asynchronous path searches.
struct CNavigationWalls {
    enum Side : std::uint8_t { East = 1, West = 2, South = 4, North = 8 };
    std::unordered_map<Coords, std::uint8_t> sides;

    static std::uint8_t direction(Coords from, Coords to);
    std::uint8_t at(Coords coords) const;
    bool blocks(Coords from, Coords to) const;
};

struct CMapViewArea {
    std::string label;
    int minX, minY, maxX, maxY, z;

    bool contains(Coords point) const {
        return point.z == z && point.x >= minX && point.x <= maxX && point.y >= minY && point.y <= maxY;
    }
};

class CMapResourceScope;

class CMap : public CGameObject {
    using StringMap = std::map<int, std::string>;
    using IntMap = std::map<int, int>;
    using BoundsMap = std::map<int, std::pair<int, int>>;

    friend class CMapLoader;
    friend class CGameContext;
    friend class CGameObject;
    friend class CFightHandler;
    friend class CCombatParticipantGuard;
    friend class CSceneManager;

    friend class CRandomMapGenerator;
    friend class CNavigationSnapshot;

    V_META(CMap, CGameObject, V_PROPERTY(CMap, int, turn, getTurn, setTurn),
           V_PROPERTY(CMap, std::string, mapName, getMapName, setMapName),
           V_PROPERTY(CMap, bool, permanentPlayerDeath, getPermanentPlayerDeath, setPermanentPlayerDeath),
           V_PROPERTY(CMap, std::shared_ptr<CPlayer>, defeatedPlayer, getDefeatedPlayer, setDefeatedPlayer),
           V_PROPERTY(CMap, std::string, activeSimulationRegion, getActiveSimulationRegion, setActiveSimulationRegion),
           V_PROPERTY(CMap, std::string, combatHistory, getCombatHistory, setCombatHistory),
           V_PROPERTY(CMap, std::set<std::shared_ptr<CMapObject>>, objects, getObjects, setObjects),
           V_PROPERTY(CMap, std::set<std::shared_ptr<CMapObject>>, sceneRetiredObjects, getSceneRetiredObjects,
                      setSceneRetiredObjects),
           V_PROPERTY(CMap, std::set<std::shared_ptr<CTile>>, tiles, getTiles, setTiles),
           V_PROPERTY(CMap, std::string, staticTerrainData, getStaticTerrainData, setStaticTerrainData),
           V_PROPERTY(CMap, std::set<std::shared_ptr<CTrigger>>, triggers, getTriggers, setTriggers))
  public:
    CMap();

    // Opt-in immutable native raster. Actual materialized tiles remain the mutable, serialized overlay.
    std::string getStaticTerrainData() const;
    void setStaticTerrainData(std::string data);
    void validateStaticTerrainBounds() const;

    // Native opt-in capability; intentionally absent from reflection and Python bindings.
    std::optional<CGameContext::UnsafeOperationLease> tryBeginUnsafeOperation();
    std::optional<CGameContext::SaveSnapshotLease> tryBeginSaveSnapshot();

    ~CMap() override;

    bool addTile(std::shared_ptr<CTile> tile, int x, int y, int z);

    // Installs prepositioned tiles on an empty map, retaining the first tile at each normalized coordinate.
    std::size_t installTiles(std::span<const std::shared_ptr<CTile>> newTiles);

    void removeTile(int x, int y, int z);

    void move();

    vstd::task<void> moveAsync();

    vstd::task<void> moveAsync(CMovementPresenter presenter);

    vstd::task<void> movePresentedAsync(CMovementPresentation presentation);

    std::shared_ptr<CTile> getTile(int x, int y, int z);

    std::shared_ptr<CTile> getTile(Coords coords);

    std::vector<std::shared_ptr<CTile>> getPlacedTilesInViewArea(const CMapViewArea &area) const;
    void setViewAreas(const std::vector<std::pair<std::string, std::array<int, 5>>> &areas);
    std::optional<CMapViewArea> getViewAreaAt(Coords viewer);
    bool isViewCellVisible(Coords viewer, Coords target);

    bool contains(int x, int y, int z);

    void addObject(const std::shared_ptr<CMapObject> &mapObject);

    void addObject(const std::shared_ptr<CMapObject> &mapObject, Coords coords);

    vstd::task<void> addObjectAsync(std::shared_ptr<CMapObject> mapObject, Coords coords);

    void removeObject(const std::shared_ptr<CMapObject> &mapObject);

    vstd::task<void> removeObjectAsync(std::shared_ptr<CMapObject> mapObject);

    int getEntryX();

    int getEntryY();

    int getEntryZ();

    void setEntryX(int x);

    void setEntryY(int y);

    void setEntryZ(int z);

    Coords getEntry();

    BoundsMap getBounds();

    IntMap getXBounds();

    void setXBounds(IntMap bounds);

    IntMap getYBounds();

    void setYBounds(IntMap bounds);

    StringMap getDefaultTiles();

    void setDefaultTiles(StringMap tiles);

    StringMap getOutOfBoundsTiles();

    void setOutOfBoundsTiles(StringMap tiles);

    IntMap getWrapX();

    void setWrapX(IntMap values);

    IntMap getWrapY();

    void setWrapY(IntMap values);

    void removeObjectByName(std::string name);

    std::string addObjectByName(std::string name, Coords coords);

    vstd::task<std::string> addObjectByNameAsync(std::string name, Coords coords);

    void replaceTile(std::string name, Coords coords);

    Coords getLocationByName(std::string name);

    std::shared_ptr<CPlayer> getPlayer();

    // Engine owner thread only; observes the cache without adoption or restoration.
    std::shared_ptr<CPlayer> getAssignedPlayer() const;

    void setPlayer(std::shared_ptr<CPlayer> player);

    vstd::task<void> setPlayerAsync(std::shared_ptr<CPlayer> player);

    std::shared_ptr<CPlayer> detachPlayer();

    void attachPlayer(std::shared_ptr<CPlayer> player);

    void attachPlayer(std::shared_ptr<CPlayer> player, Coords coords);

    vstd::task<void> attachPlayerAsync(std::shared_ptr<CPlayer> player);

    vstd::task<void> attachPlayerAsync(std::shared_ptr<CPlayer> player, Coords coords);

    bool restorePlayerAfterLoad(std::string &error);

    void restorePublishedWaypoints();

    void moveTile(std::shared_ptr<CTile> tile, int x, int y, int z);

    std::shared_ptr<CEventHandler> getEventHandler();

    bool canStep(int x, int y, int z);

    bool canStep(Coords coords);

    int getMovementCost(int x, int y, int z);

    int getMovementCost(Coords coords);

    int lookupMovementCost(int x, int y, int z);

    int lookupMovementCost(Coords coords);

    std::int64_t lookupNavigationStepCost(Coords from, Coords to);

    Coords normalizeCoords(Coords coords) const;

    // Returns true when the coordinate falls inside the configured map extents for its level.
    // Levels without explicit bounds are treated as in-bounds (unbounded sandbox maps).
    bool isWithinBounds(Coords coords) const;

    std::vector<Coords> getAdjacentCoords(Coords coords, bool includeSelf = false) const;

    Coords getShortestDelta(Coords from, Coords to) const;

    double getDistance(Coords from, Coords to) const;

    bool wrapsX(int z) const;

    bool wrapsY(int z) const;

    std::shared_ptr<CMapObject> getObjectByName(const std::string &name);

    bool isMoving();

    void forObjects(
        std::function<void(std::shared_ptr<CMapObject>)> func,
        std::function<bool(std::shared_ptr<CMapObject>)> predicate = [](std::shared_ptr<CMapObject>) { return true; });

    void forObjectsAtCoords(
        Coords coords, std::function<void(std::shared_ptr<CMapObject>)> func,
        std::function<bool(std::shared_ptr<CMapObject>)> predicate = [](std::shared_ptr<CMapObject>) { return true; });

    void forTiles(
        std::function<void(std::shared_ptr<CTile>)> func,
        std::function<bool(std::shared_ptr<CTile>)> predicate = [](std::shared_ptr<CTile>) { return true; });

    void removeObjects(std::function<bool(std::shared_ptr<CMapObject>)> func);

    int getTurn();

    void setTurn(int turn);

    bool getPermanentPlayerDeath() const;

    void setPermanentPlayerDeath(bool permanent);

    std::shared_ptr<CPlayer> getDefeatedPlayer() const;

    void setDefeatedPlayer(std::shared_ptr<CPlayer> defeated);

    std::string getActiveSimulationRegion() const;

    void setActiveSimulationRegion(std::string region);

    bool isSimulationActive(const std::shared_ptr<CMapObject> &object) const;

    std::uint64_t getNavigationRevision() const;

    std::uint64_t getTerrainRevision(int level) const;

    void terrainChanged(std::optional<int> level = std::nullopt);

    std::uint64_t getRoutingEpoch() const;
    std::recursive_mutex &getNavigationMutex() const;
    std::shared_ptr<CNavigationService> getNavigationService();
    void navigationCellChanged(Coords coords);
    bool hasRegisteredTile(const CTile *tile) const;

    // Borrowed storage. Hold getNavigationMutex() for the entire read if edits can overlap.
    const std::vector<CNavigationEdge> &getNavigationEdges() const;
    [[nodiscard]] std::vector<CNavigationEdge> navigationEdgesSnapshot() const;
    [[nodiscard]] bool hasEnabledNavigationEdges() const;
    [[nodiscard]] bool hasNavigationEdge(Coords source, Coords target,
                                         const std::optional<std::string> &sourceObjectName) const;

    std::vector<Coords> getNavigationNeighbors(Coords coords, bool includeSelf = false) const;

    void setNavigationWalls(const std::vector<std::array<int, 5>> &walls);
    std::uint8_t navigationWallsAt(Coords coords) const;
    bool isNavigationBlocked(Coords from, Coords to) const;

    void registerNavigationEdge(CNavigationEdge edge);

    // Replace one owner's links with a staircase through every declared floor, including both endpoints.
    bool setVerticalRoute(const std::string &owner, Coords first, int lastLevel, bool bidirectional = true,
                          int movementCost = 1);

    void addNavigationEdge(CNavigationEdge edge);

    bool removeNavigationEdge(Coords source, Coords target, std::optional<std::string> sourceObjectName = std::nullopt);

    std::size_t unregisterNavigationEdgesForObject(const std::string &sourceObjectName);

    std::size_t getObjectCacheEntryCountForTesting() const;

    // Use forObjects(visitor, predicate) for filtered traversal without retaining the full set.
    std::set<std::shared_ptr<CMapObject>> getObjects();

    std::set<std::shared_ptr<CMapObject>> getObjectsAtCoords(Coords coords);

    void setObjects(std::set<std::shared_ptr<CMapObject>> objects);

    void setObjectsChecked(std::set<std::shared_ptr<CMapObject>> objects);

    std::set<std::shared_ptr<CTile>> getTiles();

    void setTiles(std::set<std::shared_ptr<CTile>> objects);

    void dumpPaths(std::string path);

    std::set<std::shared_ptr<CTrigger>> getTriggers();

    void setTriggers(std::set<std::shared_ptr<CTrigger>> triggers);

    void setMapName(std::string mapName);

    void retainResourceScope(std::shared_ptr<CMapResourceScope> scope) { resourceScope = std::move(scope); }

    std::string getMapName();

    bool getTerrainRotationVariation() const { return terrainRotationVariation; }
    void setTerrainRotationVariation(bool enabled) { terrainRotationVariation = enabled; }

    std::string getCombatHistory();

    void setCombatHistory(std::string history);

    void objectMoved(const std::shared_ptr<CMapObject> &object, Coords _old, Coords _new);

  private:
    static vstd::task<void> moveOwnedAsync(std::shared_ptr<CMap> map, CMovementPresenter presenter,
                                           CMovementPresentation presentation = {});

    void replaceObjectsLocked(const auto &objects);
    void registerObjectLocked(const std::shared_ptr<CMapObject> &object);
    Coords indexedCoordsLocked(const std::string &name, const std::shared_ptr<CMapObject> &object) const;
    void renameObject(CGameObject &object, std::string name);
    std::unordered_map<std::string, std::shared_ptr<CMapObject>> mapObjects;
    struct ObjectSnapshot;
    struct SimulationSnapshot;
    class SimulationCursor;
    std::shared_ptr<ObjectSnapshot> objectSnapshot;
    std::shared_ptr<const SimulationSnapshot> simulationSnapshot;
    std::uint64_t simulationSelectionRevision = 0;
    std::shared_ptr<const ObjectSnapshot> getObjectSnapshot();
    std::shared_ptr<const SimulationSnapshot> getSimulationSnapshot();
    SimulationCursor simulationObjects();
    void invalidateObjectSnapshot();
    void eraseObjectCoordinate(const std::string &registeredName, Coords coords);
    void invalidateSimulationSelection();

    // Derived from mapObjects. Checked replacement rebuilds this index using normalized coordinates.
    std::unordered_multimap<Coords, std::string> mapObjectsCache;
    // Retained maps share the player instance, but each map owns its indexed position.
    Coords indexedPlayerCoords{};

    std::unordered_map<Coords, std::shared_ptr<CTile>> tiles;
    std::vector<CNavigationEdge> navigationEdges;
    std::shared_ptr<const CNavigationWalls> navigationWalls;

    struct StaticTerrainLevel {
        int width;
        int height;
        std::vector<std::string> palette;
        std::vector<std::pair<bool, int>> navigation;
        std::vector<std::uint8_t> cells;
    };
    std::string staticTerrainData;
    std::map<int, StaticTerrainLevel> staticTerrainLevels;
    std::map<std::string, std::string> staticTerrainConfigurations;
    std::uint64_t staticTerrainConfigRevision = 0;
    std::weak_ptr<CObjectHandler> staticTerrainConfigOwner;
    void validateStaticTerrainConfiguration();
    std::optional<std::pair<bool, int>> lookupStaticTerrainCell(Coords coords);
    std::optional<std::string> staticTerrainTileType(Coords coords);

    std::shared_ptr<CPlayer> player;
    StringMap defaultTiles;
    StringMap outOfBoundsTiles;
    IntMap xBounds;
    IntMap yBounds;
    IntMap wrapX;
    IntMap wrapY;
    int entryx = 0;
    int entryz = 0;
    int entryy = 0;

    vstd::lazy<CEventHandler> eventHandler;
    int turn = 0;
    bool moving = false;
    std::size_t activeCombatTransitionDeferrals = 0;
    const std::shared_ptr<CSaveAdmissionState> saveAdmissionState;
    bool playerTriggersRegistered = false;
    bool permanentPlayerDeath = false;
    std::shared_ptr<CPlayer> defeatedPlayer;
    std::string mapName;
    std::shared_ptr<CMapResourceScope> resourceScope;
    bool terrainRotationVariation = false;
    std::string activeSimulationRegion;
    std::vector<CMapViewArea> viewAreas;
    std::optional<CMapViewArea> currentViewArea;
    const CMapViewArea *cachedViewAreaAt(Coords viewer);
    std::uint64_t simulationRegionRevision = 0;
    std::string combatHistory;
    std::uint64_t navigationRevision = 0;
    std::uint64_t terrainRevision = 1;
    std::uint64_t terrainConfigurationRevision = 1;
    std::unordered_map<int, std::uint64_t> terrainLevelRevisions;
    mutable std::mutex terrainMutex;
    mutable std::recursive_mutex navigationMutex;
    mutable std::uint64_t routingEpoch = 1;
    mutable std::uint64_t routingConfigRevision = 0;
    std::shared_ptr<CNavigationService> navigationService;
    bool navigationDomainCanonical = true;
    struct NavigationTileExtent {
        int level = 0;
        std::array<int, 4> extent{};
    };
    std::array<NavigationTileExtent, 64> navigationTileExtents{};
    std::size_t navigationTileExtentCount = 0;
    bool navigationTileExtentOverflow = false;
    void includeNavigationTile(Coords coords);
    using LayerTile = std::pair<Coords, std::shared_ptr<CTile>>;
    bool canBatchLayerTiles() const;
    void appendLayerTiles(std::span<const LayerTile> batch);
    void insertLayerTile(const std::shared_ptr<CMap> &map, Coords coords, const std::shared_ptr<CTile> &tile);

    void updateCoordinateNormalization(IntMap &setting, IntMap values);

    void routingChanged(std::optional<Coords> coords = std::nullopt);
    CNavigationCell lookupNavigationCell(Coords coords, std::optional<CNavigationCell> fallback);

    bool hasBounds(int z) const;

    bool isOutOfBounds(Coords coords) const;

    std::string fallbackTileType(Coords coords) const;

    std::shared_ptr<CTile> resolveTileForLookup(Coords coords);

    std::set<std::shared_ptr<CMapObject>> getSceneRetiredObjects();
    void setSceneRetiredObjects(std::set<std::shared_ptr<CMapObject>> objects);
    std::set<std::shared_ptr<CMapObject>> sceneRetiredObjects;
    std::set<std::shared_ptr<CMapObject>> sceneRetiredLifetimeOwners;

    bool removeObjectWithoutEvents(const std::shared_ptr<CMapObject> &mapObject);

    bool addObjectWithoutEvents(const std::shared_ptr<CMapObject> &mapObject);

    vstd::task<void> addObjectWithEventsAsync(std::shared_ptr<CMapObject> mapObject,
                                              vstd::move_only_function<vstd::task<void>()> afterCreate);

    static vstd::task<void> moveCreatedObjectAsync(std::shared_ptr<CMap> map, std::shared_ptr<CMapObject> object,
                                                   Coords coords);

    static vstd::task<void> finishPlayerCreationAsync(std::shared_ptr<CMap> map, std::shared_ptr<CPlayer> player,
                                                      std::optional<Coords> target);

    int normalizeAxis(int value, int z, bool wrapAxis, const IntMap &bounds) const;

    void bumpNavigationRevision();

    void adoptRegisteredPlayer(const std::shared_ptr<CPlayer> &restoredPlayer);

    void registerPlayerTriggers();

    bool hasRetainedTerminalPlayer();

    void resetDefeatedPlayerForAssignment(const std::shared_ptr<CPlayer> &replacement);

    bool keepsDefeatedPlayerOwner(const std::shared_ptr<CMapObject> &object);
};

namespace performance_guard {
struct MapTileTraversalWork {
    std::size_t snapshots = 0;
    std::size_t snapshotReferences = 0;
    std::size_t directVisits = 0;
    std::size_t viewAreaCandidates = 0;
};
void resetMapTileTraversalProbe();
MapTileTraversalWork mapTileTraversalWork();
void disableMapTileTraversalProbe();

struct MapTurnSelectionWork {
    std::size_t objectSnapshotBuilds = 0;
    std::size_t objectSnapshotEntries = 0;
    std::size_t selectionBuilds = 0;
    std::size_t candidateVisits = 0;
    std::size_t fallbackVisits = 0;
    std::size_t simulationChecks = 0;
};

void resetMapTurnSelectionProbe();
MapTurnSelectionWork mapTurnSelectionProbeStats();
void disableMapTurnSelectionProbe();

void resetMapCoordinateLookupProbe();
std::size_t mapCoordinateLookupProbeCount();
void disableMapCoordinateLookupProbe();
} // namespace performance_guard
