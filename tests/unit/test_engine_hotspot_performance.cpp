/*
fall-of-nouraajd c++ dark fantasy game
Copyright (C) 2026  Andrzej Lis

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

#include "core/CController.h"
#include "test_sdl_helpers.h"
#include "core/CNativeCombatFacts.h"
#include "seven_suns_warning_fixture.h"
#include "seven_suns_merchant_fixture.h"
#include "core/CAsync.h"
#include "core/CGameContext.h"
#include "core/CGame.h"
#include "core/CMap.h"
#include "core/CNavigation.h"
#include "core/CNavigationFlow.h"
#include "core/CProvider.h"
#include "core/CStats.h"
#include "core/CSlotConfig.h"
#include "core/CTypes.h"
#include "core/CTags.h"
#include "core/CUtil.h"
#include "handler/CFightHandler.h"
#include "handler/CEventHandler.h"
#include "object/CTrigger.h"
#include "handler/CObjectHandler.h"
#include "gui/CGui.h"
#include "gui/CTextManager.h"
#include "gui/CTextureCache.h"
#include "gui/CMovementBatch.h"
#include "gui/object/CMinimapGraphicsObject.h"
#include "gui/CStatsGraphicsUtil.h"
#include "object/CCreature.h"
#include "object/CCreatureClass.h"
#include "object/CEffect.h"
#include "object/CInteraction.h"
#include "object/CItem.h"
#include "object/CMapObject.h"
#include "object/CPlayer.h"
#include "object/CTile.h"
#include "test_harness.h"
#include "stat_composition_fixture.h"
#include "veventloop.h"

#include <pybind11/embed.h>

#include <algorithm>
#include <cmath>
#include <functional>
#include <map>
#include <memory>
#include <optional>
#include <string>
#include <set>
#include <utility>
#include <vector>

namespace performance_guard {
std::string combatInitiativeText(const std::shared_ptr<CMap> &map, const std::shared_ptr<CCreature> &attacker,
                                 const std::vector<std::shared_ptr<CCreature>> &opponents,
                                 const std::vector<std::shared_ptr<CCreature>> &allies);
}

namespace {

constexpr int SHARED_TARGET_WIDTH = 17;
constexpr int SHARED_TARGET_HEIGHT = 17;
constexpr int SHARED_TARGET_ACTORS = 40;
constexpr int SPATIAL_MARKERS = 80;
constexpr int SPATIAL_HOTSPOT_MARKERS = 6;
constexpr int MODERATE_MOVE_ACTORS = 24;
constexpr int BULK_INVENTORY_ITEM_COUNT = 96;

struct MapFixture {
    std::shared_ptr<CGame> game;
    std::shared_ptr<CMap> map;
    int width = 0;
    int height = 0;
};

class NotificationCountProbe : public CGameObject {
    V_META(NotificationCountProbe, CGameObject, V_METHOD(NotificationCountProbe, onPropertyChanged, void, std::string),
           V_METHOD(NotificationCountProbe, onPropertiesChanged, void, std::set<std::string>),
           V_METHOD(NotificationCountProbe, onInventoryChanged),
           V_METHOD(NotificationCountProbe, onObjectChanged, void, Coords))

  public:
    void onPropertyChanged(std::string property_name) {
        ++property_changed_calls;
        observed_property_names.insert(std::move(property_name));
    }

    void onPropertiesChanged(std::set<std::string> property_names) {
        ++properties_changed_calls;
        observed_property_names.insert(property_names.begin(), property_names.end());
    }

    void onInventoryChanged() { ++inventory_changed_calls; }
    void onObjectChanged(Coords coords) { changedCells.push_back(coords); }

    std::vector<Coords> changedCells;

    int property_changed_calls = 0;
    int properties_changed_calls = 0;
    int inventory_changed_calls = 0;
    std::set<std::string> observed_property_names;
};

void drain_event_loop() {
    auto loop = vstd::event_loop<>::instance();
    for (int i = 0; i < 5; ++i) {
        loop->run();
    }
}

std::shared_ptr<CTile> make_tile(const std::shared_ptr<CGame> &game, bool can_step, const std::string &tile_type) {
    auto tile = std::make_shared<CTile>();
    tile->setGame(game);
    tile->setCanStep(can_step);
    tile->setTileType(tile_type);
    return tile;
}

MapFixture make_open_map(int width, int height) {
    auto game = std::make_shared<CGame>();
    auto map = std::make_shared<CMap>();
    game->setMap(map);
    map->setGame(game);
    map->setXBounds({{0, width - 1}});
    map->setYBounds({{0, height - 1}});

    for (int y = 0; y < height; ++y) {
        for (int x = 0; x < width; ++x) {
            map->addTile(make_tile(game, true, "floor"), x, y, 0);
        }
    }

    return {game, map, width, height};
}

std::shared_ptr<CMapObject> make_object(const MapFixture &fixture, const std::string &name, Coords coords,
                                        bool can_step = true) {
    auto object = std::make_shared<CMapObject>();
    object->setGame(fixture.game);
    object->setName(name);
    object->setCanStep(can_step);
    object->setCoords(coords);
    return object;
}

std::shared_ptr<CStats> make_actor_stats() {
    auto stats = std::make_shared<CStats>();
    stats->setMainStat("stamina");
    stats->setStamina(10);
    stats->setAgility(10);
    return stats;
}

std::shared_ptr<CCreature> make_actor(const MapFixture &fixture, const std::string &name, Coords coords,
                                      const std::string &target_name) {
    auto actor = std::make_shared<CCreature>();
    actor->setGame(fixture.game);
    actor->setName(name);
    actor->setBaseStats(make_actor_stats());
    actor->setLevel(1);
    actor->setHp(100);
    actor->setNpc(true);
    actor->setCoords(coords);

    auto controller = std::make_shared<CTargetController>();
    controller->setTarget(target_name);
    actor->setController(controller);
    return actor;
}

void add_object(const MapFixture &fixture, const std::shared_ptr<CMapObject> &object) {
    fixture.map->addObject(object);
}

Coords resolve_step(const std::shared_ptr<CCreature> &actor) {
    return game_async::run(actor->getController()->controlAsync(actor), game_async::WaitMode::PostedWork);
}

bool is_cardinal_step(const std::shared_ptr<CMap> &map, Coords from, Coords to) {
    auto delta = map->getShortestDelta(from, to);
    return delta.z == 0 && std::abs(delta.x) + std::abs(delta.y) == 1;
}

bool moves_closer(const std::shared_ptr<CMap> &map, Coords from, Coords to, Coords goal) {
    return map->getDistance(to, goal) < map->getDistance(from, goal);
}

void replace_tile(const MapFixture &fixture, Coords coords, bool can_step, const std::string &tile_type) {
    fixture.map->removeTile(coords.x, coords.y, coords.z);
    fixture.map->addTile(make_tile(fixture.game, can_step, tile_type), coords.x, coords.y, coords.z);
}

void add_navigation_edge(const MapFixture &fixture, Coords source, Coords target,
                         std::optional<std::string> source_object_name = std::nullopt) {
    CNavigationEdge edge;
    edge.source = source;
    edge.target = target;
    edge.enabled = true;
    edge.sourceObjectName = std::move(source_object_name);
    fixture.map->registerNavigationEdge(std::move(edge));
}

void testSuspendedPlayerNavigationWorkIsBounded() {
    constexpr int ATTEMPTS = 128;
    auto fixture = make_open_map(9, 3);
    fixture.game->getObjectHandler()->registerType("CPlayerController",
                                                   [] { return std::make_shared<CPlayerController>(); });
    fixture.game->getObjectHandler()->registerType("CPlayerFightController",
                                                   [] { return std::make_shared<CPlayerFightController>(); });
    auto player = std::make_shared<CPlayer>();
    player->setGame(fixture.game);
    player->setBaseStats(make_actor_stats());
    player->setLevelStats(std::make_shared<CStats>());
    player->setHp(20);
    fixture.map->setPlayer(player);
    const Coords origin(0, 1, 0), goal(8, 1, 0);
    player->relocateWithoutMoveHooks(origin);
    auto controller = std::dynamic_pointer_cast<CPlayerController>(player->getController());
    expect_true(controller != nullptr, "the suspension guard requires the native player movement controller");
    if (!controller) {
        fixture.game->getContext()->shutdown();
        return;
    }
    auto navigation = fixture.map->getNavigationService();
    const auto cold_searches = navigation->searchCount();
    controller->setTarget(player, goal);
    expect_true(navigation->searchCount() == cold_searches + 1 && !controller->isCompleted(player),
                "the fixed open map must produce one real native route before suspension");
    controller->setMovementSuspended(true);
    const auto serial = controller->getRequestSerial();
    const auto overlays = controller->getOverlayLookupCount();
    const auto searches = navigation->searchCount();
    const auto used = navigation->budget()->used();
    const auto peak = navigation->budget()->peak();
    const auto flows = performance_guard::targetFlowCacheSize();
    const auto revision = fixture.map->getNavigationRevision();
    const auto objects = fixture.map->getObjects().size();
    const auto cache_entries = fixture.map->getObjectCacheEntryCountForTesting();
    const auto tiles = fixture.map->getTiles().size();
    const auto turn = fixture.map->getTurn();
    int idle_steps = 0, hidden_overlays = 0, completed_routes = 0;
    for (int attempt = 0; attempt < ATTEMPTS; ++attempt) {
        controller->setTarget(player, Coords(8, attempt % 3, 0));
        idle_steps += resolve_step(player) == origin;
        hidden_overlays += !controller->isOnPath(player, goal).first;
        controller->onStepCommitted(player, goal);
        controller->interrupt(player);
        completed_routes += controller->isCompleted(player);
    }
    fixture.map->move();
    const auto disabled_searches = navigation->searchCount() - searches;
    const auto disabled_serial_delta = controller->getRequestSerial() - serial;
    expect_true(idle_steps == ATTEMPTS && hidden_overlays == ATTEMPTS && completed_routes == ATTEMPTS &&
                    player->getCoords() == origin && fixture.map->getTurn() == turn + 1,
                "128 disabled native requests, plans and overlay probes must remain idle without suppressing turns");
    expect_true(
        controller->getRequestSerial() == serial && controller->getOverlayLookupCount() == overlays &&
            navigation->searchCount() == searches && navigation->budget()->used() == used &&
            navigation->budget()->peak() == peak && performance_guard::targetFlowCacheSize() == flows,
        "disabled movement must not churn route serials or grow path searches, live bytes, peak bytes or flows");
    expect_true(fixture.map->getNavigationRevision() == revision && fixture.map->getObjects().size() == objects &&
                    fixture.map->getObjectCacheEntryCountForTesting() == cache_entries &&
                    fixture.map->getTiles().size() == tiles,
                "disabled movement must preserve navigation revision and map/cache cardinality");
    controller->setMovementSuspended(false);
    controller->setTarget(player, goal);
    fixture.map->move();
    expect_true(navigation->searchCount() == searches + 1 && controller->getRequestSerial() == serial + 1 &&
                    player->getCoords() == Coords(1, 1, 0) && fixture.map->getTurn() == turn + 2 &&
                    fixture.map->getNavigationRevision() == revision + 1,
                "one enabled request must restore exactly one ordinary path search, committed step and turn");
    std::cout << "player suspension guard: disabledRequests=" << ATTEMPTS << " idlePlans=" << idle_steps
              << " hiddenOverlays=" << hidden_overlays << " disabledSearches=" << disabled_searches
              << " disabledRouteSerialDelta=" << disabled_serial_delta
              << " enabledSearches=" << navigation->searchCount() - searches << " enabledMoves=1\n";
    fixture.game->getContext()->shutdown();
}

void test_many_target_controllers_share_one_goal_without_mutating_navigation() {
    auto fixture = make_open_map(SHARED_TARGET_WIDTH, SHARED_TARGET_HEIGHT);
    const Coords goal_coords(SHARED_TARGET_WIDTH - 1, SHARED_TARGET_HEIGHT / 2, 0);
    add_object(fixture, make_object(fixture, "sharedGoal", goal_coords));

    std::vector<std::shared_ptr<CCreature>> actors;
    actors.reserve(SHARED_TARGET_ACTORS);
    for (int i = 0; i < SHARED_TARGET_ACTORS; ++i) {
        const Coords coords(i % 4, i / 4, 0);
        auto actor = make_actor(fixture, "sharedTargetActor" + std::to_string(i), coords, "sharedGoal");
        add_object(fixture, actor);
        actors.push_back(actor);
    }

    const auto revision_before = fixture.map->getNavigationRevision();
    const auto tile_count_before = fixture.map->getTiles().size();
    const auto object_count_before = fixture.map->getObjects().size();
    int progressing_steps = 0;

    performance_guard::clearTargetFlowCache();
    expect_true(performance_guard::targetFlowCacheSize() == 0, "shared-goal flow cache should start empty");
    const auto service = fixture.map->getNavigationService();
    const auto before = service->flowStatistics();
    performance_guard::resetMapCoordinateLookupProbe();
    std::vector<vstd::task_handle<Coords>> pending;
    for (const auto &actor : actors) {
        pending.push_back(fixture.game->getContext()->spawnTask(actor->getController()->controlAsync(actor)));
    }
    std::vector<Coords> steps;
    for (const auto &task : pending) {
        steps.push_back(game_async::wait(task, game_async::WaitMode::PostedWork));
    }
    const auto cold_probes = performance_guard::mapCoordinateLookupProbeCount();
    const auto cold = service->flowStatistics();
    performance_guard::disableMapCoordinateLookupProbe();
    for (std::size_t i = 0; i < actors.size(); ++i) {
        const auto &actor = actors[i];
        const auto start = fixture.map->normalizeCoords(actor->getCoords());
        const auto step = fixture.map->normalizeCoords(steps[i]);
        if (step != start && is_cardinal_step(fixture.map, start, step) &&
            moves_closer(fixture.map, start, step, goal_coords) && fixture.map->canStep(step)) {
            progressing_steps++;
        }
    }

    expect_true(progressing_steps == SHARED_TARGET_ACTORS,
                "all shared-goal actors should receive one valid progress step");
    expect_true(performance_guard::targetFlowCacheSize() == 1, "shared-goal actors should reuse one target flow field");
    expect_true(fixture.map->getNavigationRevision() == revision_before,
                "shared-goal controller reads should not mutate the navigation revision");
    expect_true(fixture.map->getTiles().size() == tile_count_before,
                "shared-goal controller reads should not materialize or remove tiles");
    expect_true(fixture.map->getObjects().size() == object_count_before,
                "shared-goal controller reads should not add or remove objects");

    pending.clear();
    performance_guard::resetMapCoordinateLookupProbe();
    for (const auto &actor : actors) {
        pending.push_back(fixture.game->getContext()->spawnTask(actor->getController()->controlAsync(actor)));
    }
    for (const auto &task : pending) {
        game_async::wait(task, game_async::WaitMode::PostedWork);
    }
    const auto warm_probes = performance_guard::mapCoordinateLookupProbeCount();
    const auto warm = service->flowStatistics();
    performance_guard::disableMapCoordinateLookupProbe();
    expect_true(cold.fieldsCreated == before.fieldsCreated + 1 && warm.fieldsCreated == cold.fieldsCreated &&
                    warm.expandedNodes == cold.expandedNodes,
                "scalar pursuit must build one field and perform no extra expansions on warm requests");
    expect_true(performance_guard::targetFlowCacheSize() == 1,
                "repeated shared-goal reads should keep reusing the cached target flow field");
    // Unique actor cells are inspected at most once per adjacent flood cell, plus
    // goal/step validation. Warm requests need only the goal and step checks.
    expect_true(cold_probes <= SHARED_TARGET_ACTORS * 8,
                "concurrent cold requests must keep coordinate lookup work bounded by one shared flood");
    expect_true(warm_probes <= SHARED_TARGET_ACTORS * 2,
                "concurrent warm requests must reuse the settled flood without expanding it again");
    std::cout << "Shared target flow coordinate probes: cold=" << cold_probes << "/" << SHARED_TARGET_ACTORS * 8
              << " warm=" << warm_probes << "/" << SHARED_TARGET_ACTORS * 2
              << " fields=" << warm.fieldsCreated - before.fieldsCreated
              << "/1 warmExpansions=" << warm.expandedNodes - cold.expandedNodes << "/0\n";
}

void test_relevant_object_move_invalidates_target_navigation() {
    auto fixture = make_open_map(7, 5);
    const Coords goal_coords(6, 2, 0);
    auto goal = make_object(fixture, "objectInvalidationGoal", goal_coords);
    auto blocker = make_object(fixture, "movingBlocker", Coords(3, 4, 0), false);
    auto actor = make_actor(fixture, "objectInvalidationActor", Coords(0, 2, 0), "objectInvalidationGoal");
    add_object(fixture, goal);
    add_object(fixture, blocker);
    add_object(fixture, actor);

    const auto revision_before_warm = fixture.map->getNavigationRevision();
    performance_guard::clearTargetFlowCache();
    const auto open_step = fixture.map->normalizeCoords(resolve_step(actor));
    expect_true(open_step == Coords(1, 2, 0), "open object-invalidation path should initially move east");
    expect_true(fixture.map->getNavigationRevision() == revision_before_warm,
                "warming target navigation should not bump the navigation revision");
    expect_true(performance_guard::targetFlowCacheSize() == 1,
                "object-invalidation warm path should build one target flow field");

    blocker->moveTo(open_step);
    expect_true(fixture.map->getNavigationRevision() == revision_before_warm + 1,
                "moving a blocking object into the path should bump the navigation revision exactly once");
    expect_true(!fixture.map->canStep(open_step), "moved blocking object should make the old next step impassable");

    const auto rerouted_step = fixture.map->normalizeCoords(resolve_step(actor));
    expect_true(rerouted_step != open_step, "target navigation should reroute after a relevant object move");
    expect_true(rerouted_step != actor->getCoords() && is_cardinal_step(fixture.map, actor->getCoords(), rerouted_step),
                "rerouted object-invalidation step should still be one legal movement");
    expect_true(fixture.map->canStep(rerouted_step), "rerouted object-invalidation step should be passable");
    expect_true(performance_guard::targetFlowCacheSize() == 1,
                "object navigation changes should repair the existing target field");
}

void test_relevant_tile_change_invalidates_target_navigation() {
    auto fixture = make_open_map(7, 5);
    const Coords goal_coords(6, 2, 0);
    auto goal = make_object(fixture, "tileInvalidationGoal", goal_coords);
    auto actor = make_actor(fixture, "tileInvalidationActor", Coords(0, 2, 0), "tileInvalidationGoal");
    add_object(fixture, goal);
    add_object(fixture, actor);

    const auto revision_before_warm = fixture.map->getNavigationRevision();
    performance_guard::clearTargetFlowCache();
    const auto open_step = fixture.map->normalizeCoords(resolve_step(actor));
    expect_true(open_step == Coords(1, 2, 0), "open tile-invalidation path should initially move east");
    expect_true(fixture.map->getNavigationRevision() == revision_before_warm,
                "warming tile-invalidation navigation should not bump the navigation revision");
    expect_true(performance_guard::targetFlowCacheSize() == 1,
                "tile-invalidation warm path should build one target flow field");

    replace_tile(fixture, open_step, false, "wall");
    expect_true(fixture.map->getNavigationRevision() == revision_before_warm + 2,
                "replacing one tile should bump navigation once for removal and once for insertion");
    expect_true(!fixture.map->canStep(open_step), "replacement wall tile should make the old next step impassable");

    const auto rerouted_step = fixture.map->normalizeCoords(resolve_step(actor));
    expect_true(rerouted_step != open_step, "target navigation should reroute after a relevant tile change");
    expect_true(rerouted_step != actor->getCoords() && is_cardinal_step(fixture.map, actor->getCoords(), rerouted_step),
                "rerouted tile-invalidation step should still be one legal movement");
    expect_true(fixture.map->canStep(rerouted_step), "rerouted tile-invalidation step should be passable");
    expect_true(performance_guard::targetFlowCacheSize() == 1,
                "tile navigation changes should repair the existing target field");
}

void testVerticalRouteRevisionAndEdgeCounts() {
    auto fixture = make_open_map(1, 1);
    auto map = fixture.map;
    map->setXBounds({{0, 0}, {1, 0}, {2, 0}, {3, 0}});
    map->setYBounds({{0, 0}, {1, 0}, {2, 0}, {3, 0}});
    for (int floor = 1; floor <= 3; ++floor) {
        map->addTile(make_tile(fixture.game, true, "floor"), 0, 0, floor);
    }
    const auto revision = map->getNavigationRevision();
    const auto epoch = map->getRoutingEpoch();
    int changes = 0;
    for (int repeat = 0; repeat < 128; ++repeat) {
        changes += map->setVerticalRoute("stairs", Coords(0, 0, 0), 3);
    }
    const auto edges = map->getNavigationEdges().size();
    expect_true(changes == 1 && edges == 3 && map->getNavigationRevision() == revision + 1 &&
                    map->getRoutingEpoch() == epoch + 1,
                "128 identical four-floor routes must publish three edges and invalidate once");
    changes += map->setVerticalRoute("stairs", Coords(0, 0, 0), 2);
    expect_true(changes == 2 && map->getNavigationEdges().size() == 2 && map->getNavigationRevision() == revision + 2 &&
                    map->getRoutingEpoch() == epoch + 2,
                "shortening a route must replace exactly its edges in one more revision");
    std::cout << "vertical route publications=129 changes=" << changes << " initial-edges=" << edges
              << " revision-delta=" << map->getNavigationRevision() - revision << " budget=2\n";
}

void test_navigation_edge_removal_invalidates_target_navigation() {
    auto fixture = make_open_map(5, 3);
    const Coords start_coords(0, 1, 0);
    const Coords goal_coords(4, 1, 0);
    auto goal = make_object(fixture, "edgeInvalidationGoal", goal_coords);
    auto actor = make_actor(fixture, "edgeInvalidationActor", start_coords, "edgeInvalidationGoal");

    for (int x = 1; x < 4; ++x) {
        for (int y = 0; y < fixture.height; ++y) {
            replace_tile(fixture, Coords(x, y, 0), false, "edgeInvalidationWall");
        }
    }

    add_object(fixture, goal);
    add_object(fixture, actor);
    add_navigation_edge(fixture, start_coords, goal_coords, "edgeShortcut");

    const auto revision_with_edge = fixture.map->getNavigationRevision();
    performance_guard::clearTargetFlowCache();
    const auto shortcut_step = fixture.map->normalizeCoords(resolve_step(actor));
    expect_true(shortcut_step == goal_coords, "edge-invalidation path should initially use the authored edge");
    expect_true(performance_guard::targetFlowCacheSize() == 1,
                "edge-invalidation warm path should build one target flow field");

    const auto repeated_shortcut_step = fixture.map->normalizeCoords(resolve_step(actor));
    expect_true(repeated_shortcut_step == goal_coords, "unchanged edge topology should reuse the authored edge");
    expect_true(performance_guard::targetFlowCacheSize() == 1,
                "unchanged edge topology should keep reusing the cached target flow field");

    expect_true(
        fixture.map->removeNavigationEdge(start_coords, goal_coords, std::optional<std::string>("edgeShortcut")),
        "removing the authored edge should report success");
    expect_true(fixture.map->getNavigationRevision() == revision_with_edge + 1,
                "removing the authored edge should bump navigation revision exactly once");

    const auto blocked_step = fixture.map->normalizeCoords(resolve_step(actor));
    expect_true(blocked_step == start_coords, "target navigation should stop after the only edge route is removed");
    expect_true(performance_guard::targetFlowCacheSize() == 1,
                "edge topology rebuild should replace the contents of the existing target field");
}

void test_irrelevant_metadata_activity_does_not_invalidate_navigation() {
    auto fixture = make_open_map(9, 5);
    const Coords goal_coords(8, 2, 0);
    auto goal = make_object(fixture, "metadataGoal", goal_coords);
    auto actor = make_actor(fixture, "metadataActor", Coords(0, 2, 0), "metadataGoal");
    auto marker = make_object(fixture, "metadataMarker", Coords(8, 4, 0));
    add_object(fixture, goal);
    add_object(fixture, actor);
    add_object(fixture, marker);

    performance_guard::clearTargetFlowCache();
    const auto first_step = fixture.map->normalizeCoords(resolve_step(actor));
    const auto revision_before_metadata = fixture.map->getNavigationRevision();
    expect_true(performance_guard::targetFlowCacheSize() == 1,
                "metadata activity fixture should build one target flow field");
    marker->setLabel("changed without movement");
    marker->setDescription("non-navigation metadata");
    const auto second_step = fixture.map->normalizeCoords(resolve_step(actor));

    expect_true(fixture.map->getNavigationRevision() == revision_before_metadata,
                "irrelevant object metadata changes should not invalidate navigation");
    expect_true(second_step == first_step, "irrelevant object metadata changes should keep the same target step");
    expect_true(performance_guard::targetFlowCacheSize() == 1,
                "irrelevant metadata activity should not rebuild target flow fields");
    expect_true(fixture.map->getObjectsAtCoords(marker->getCoords()).contains(marker),
                "irrelevant object metadata changes should keep the spatial cache entry intact");
}

void testRemovalVisitsOnlyTheRegisteredCoordinate() {
    auto fixture = make_open_map(32, 16);
    for (int i = 0; i < 512; ++i) {
        const Coords coords(i % 32, i / 32, 0);
        add_object(fixture, make_object(fixture, "removeMarker" + std::to_string(i), coords));
        add_object(fixture, make_object(fixture, "keepMarker" + std::to_string(i), coords));
    }
    const auto revision = fixture.map->getNavigationRevision();
    performance_guard::resetMapCoordinateLookupProbe();
    fixture.map->removeObjects([](const auto &object) { return object->getName().starts_with("removeMarker"); });
    const auto inspected = performance_guard::mapCoordinateLookupProbeCount();
    performance_guard::disableMapCoordinateLookupProbe();
    std::cout << "Coordinate entries inspected for 512 removals=" << inspected << "/1024\n";
    expect_true(inspected >= 512 && inspected <= 1024, "removal should visit only the two collocated candidates");
    expect_true(fixture.map->getObjects().size() == 512 && fixture.map->getObjectCacheEntryCountForTesting() == 512 &&
                    fixture.map->getNavigationRevision() == revision + 512,
                "removing half the objects must keep one cache entry and one revision per change");
    for (int i = 0; i < 512; ++i) {
        const auto remaining = fixture.map->getObjectsAtCoords(Coords(i % 32, i / 32, 0));
        expect_true(remaining.size() == 1 && (*remaining.begin())->getName() == "keepMarker" + std::to_string(i),
                    "a collocated survivor must stay in the coordinate cache");
    }
}

void testRemovalHandlesStalePositionAndDuplicateNotice() {
    auto fixture = make_open_map(4, 3);
    auto marker = make_object(fixture, "movedMarker", ZERO);
    auto neighbor = make_object(fixture, "survivor", EAST);
    add_object(fixture, marker);
    add_object(fixture, neighbor);
    fixture.map->objectMoved(marker, ZERO, EAST);
    fixture.map->removeObject(marker);
    expect_true(fixture.map->getObjectCacheEntryCountForTesting() == 1 &&
                    fixture.map->getObjectsAtCoords(EAST).contains(neighbor),
                "removal with a stale position must clear only the registered name");
    add_object(fixture, marker);
    fixture.map->objectMoved(marker, SOUTH, EAST);
    fixture.map->removeObject(marker);
    expect_true(fixture.map->getObjectCacheEntryCountForTesting() == 1 && fixture.map->getObjectsAtCoords(ZERO).empty(),
                "removal after an out-of-order movement notification must clear all entries for the name");
    fixture.map->setWrapX({{0, 1}});
    auto wrapped = make_object(fixture, "wrappedMarker", Coords(-3, 0, 0));
    add_object(fixture, wrapped);
    expect_true(fixture.map->getObjectsAtCoords(EAST).contains(wrapped),
                "the wrapped coordinate must share the survivor's cell");
    fixture.map->removeObject(wrapped);
    expect_true(fixture.map->getObjectCacheEntryCountForTesting() == 1 &&
                    fixture.map->getObjectsAtCoords(EAST).contains(neighbor),
                "wrapped removal must leave the neighboring object on its normalized square");
}

void test_coordinate_cache_lookup_cardinality_and_move_updates() {
    auto fixture = make_open_map(12, 12);
    const Coords hotspot(4, 4, 0);
    const Coords destination(5, 4, 0);
    std::vector<std::shared_ptr<CMapObject>> markers;
    markers.reserve(SPATIAL_MARKERS);

    for (int i = 0; i < SPATIAL_MARKERS; ++i) {
        Coords coords((i * 5) % fixture.width, (i * 7) % fixture.height, 0);
        if (i < SPATIAL_HOTSPOT_MARKERS) {
            coords = hotspot;
        } else if (coords == hotspot || coords == destination) {
            coords = Coords((coords.x + 2) % fixture.width, (coords.y + 3) % fixture.height, 0);
        }
        auto marker = make_object(fixture, "spatialMarker" + std::to_string(i), coords);
        add_object(fixture, marker);
        markers.push_back(marker);
    }

    expect_true(fixture.map->getObjects().size() == SPATIAL_MARKERS,
                "spatial map should contain the expected marker count");
    expect_true(fixture.map->getObjectCacheEntryCountForTesting() == SPATIAL_MARKERS,
                "spatial cache should contain one coordinate entry per object");
    performance_guard::resetMapCoordinateLookupProbe();
    expect_true(fixture.map->getObjectsAtCoords(hotspot).size() == SPATIAL_HOTSPOT_MARKERS,
                "hotspot lookup should return only collocated marker objects");
    expect_true(performance_guard::mapCoordinateLookupProbeCount() == SPATIAL_HOTSPOT_MARKERS,
                "hotspot lookup should inspect only the matching coordinate bucket");
    performance_guard::resetMapCoordinateLookupProbe();
    expect_true(fixture.map->getObjectsAtCoords(destination).empty(),
                "destination lookup should start empty before a cache move");
    expect_true(performance_guard::mapCoordinateLookupProbeCount() == 0,
                "empty coordinate lookup should inspect no cached object entries");

    int hotspot_visit_count = 0;
    performance_guard::resetMapCoordinateLookupProbe();
    fixture.map->forObjectsAtCoords(hotspot,
                                    [&hotspot_visit_count](std::shared_ptr<CMapObject>) { hotspot_visit_count++; });
    expect_true(hotspot_visit_count == SPATIAL_HOTSPOT_MARKERS,
                "forObjectsAtCoords should visit exactly the hotspot cardinality");
    expect_true(performance_guard::mapCoordinateLookupProbeCount() == SPATIAL_HOTSPOT_MARKERS,
                "forObjectsAtCoords should probe only the matching coordinate bucket");

    const auto oldName = markers.front()->getName();
    markers.front()->setName("renamedSpatialMarker");
    performance_guard::resetMapCoordinateLookupProbe();
    expect_true(!fixture.map->getObjectByName(oldName) &&
                    fixture.map->getObjectByName("renamedSpatialMarker") == markers.front() &&
                    fixture.map->getObjectsAtCoords(hotspot).contains(markers.front()),
                "renaming a marker must update both registry and coordinate lookup");
    expect_true(performance_guard::mapCoordinateLookupProbeCount() == SPATIAL_HOTSPOT_MARKERS &&
                    fixture.map->getObjectCacheEntryCountForTesting() == SPATIAL_MARKERS,
                "renaming must preserve the bucket size and exactly one entry per marker");

    const auto revision_before_move = fixture.map->getNavigationRevision();
    markers.front()->moveTo(destination);
    expect_true(fixture.map->getNavigationRevision() == revision_before_move + 1,
                "moving one cached marker should bump navigation exactly once");
    expect_true(fixture.map->getObjectsAtCoords(hotspot).size() == SPATIAL_HOTSPOT_MARKERS - 1,
                "moving one cached marker should remove it from the old coordinate bucket");
    expect_true(fixture.map->getObjectsAtCoords(destination).size() == 1,
                "moving one cached marker should add it to the new coordinate bucket");
    expect_true(fixture.map->getObjects().size() == SPATIAL_MARKERS,
                "moving one cached marker should not change total object count");
    expect_true(fixture.map->getObjectCacheEntryCountForTesting() == SPATIAL_MARKERS,
                "moving one cached marker should keep one coordinate entry per object");
    performance_guard::disableMapCoordinateLookupProbe();
}

void testRetainedPlayerHasOneSpatialEntryPerMap() {
    auto first = make_open_map(8, 8);
    auto second = make_open_map(8, 8);
    auto game = first.game;
    second.map->setGame(game);
    game->getObjectHandler()->registerType("CPlayerController", [] { return std::make_shared<CPlayerController>(); });
    game->getObjectHandler()->registerType("CPlayerFightController",
                                           [] { return std::make_shared<CPlayerFightController>(); });
    auto player = std::make_shared<CPlayer>();
    player->setGame(game);
    player->setBaseStats(make_actor_stats());
    player->setLevelStats(std::make_shared<CStats>());
    player->setHp(20);

    auto enter = [&](const std::shared_ptr<CMap> &map, Coords target) {
        game->setMap(map);
        game_async::run(map->attachPlayerAsync(player, target), game_async::WaitMode::PostedWork);
    };
    Coords old(4, 4, 0), next(6, 6, 0);
    enter(first.map, old);
    for (int visit = 0; visit < 8; ++visit) {
        enter(second.map, Coords(1, 1, 0));
        enter(first.map, next);
        performance_guard::resetMapCoordinateLookupProbe();
        expect_true(first.map->getObjectsAtCoords(old).empty() && first.map->getObjectsAtCoords(next).contains(player),
                    "returning to a new cell must release the old player cell");
        expect_true(performance_guard::mapCoordinateLookupProbeCount() == 1 &&
                        first.map->getObjectCacheEntryCountForTesting() == 1 &&
                        second.map->getObjectCacheEntryCountForTesting() == 1,
                    "repeated player handoffs must retain one index entry and one matching lookup per return");
        performance_guard::disableMapCoordinateLookupProbe();
        std::swap(old, next);
    }

    const Coords destination(1, 1, 0);
    for (int i = 0; i < 16; ++i)
        add_object(first, make_object(first, "stationary" + std::to_string(i), Coords(2, 2, 0)));
    enter(second.map, destination);
    expect_true(first.map->getLocationByName("player") == old && second.map->getLocationByName("player") == destination,
                "named lookups must use the player's position in the queried map");
    CTypes::register_type_metadata<NotificationCountProbe, CGameObject>();
    auto probe = std::make_shared<NotificationCountProbe>();
    first.map->connect("objectChanged", probe, "onObjectChanged");
    performance_guard::resetMapCoordinateLookupProbe();
    auto detached = first.map->detachPlayer();
    const auto inspected = performance_guard::mapCoordinateLookupProbeCount();
    performance_guard::disableMapCoordinateLookupProbe();
    vstd::event_loop<>::instance()->runReady();
    first.map->disconnect("objectChanged", probe, "onObjectChanged");
    std::cout << "Retained player removal probes=" << inspected << " budget=1\n";
    expect_true(inspected == 1, "detaching a retained player must inspect only its local coordinate bucket");
    expect_true(probe->changedCells == std::vector<Coords>{old},
                "a retained map must invalidate the cell its player occupied on that map");
    expect_true(detached == player && first.map->getObjectCacheEntryCountForTesting() == 16 &&
                    first.map->getObjectsAtCoords(old).empty() && player->getMap() == second.map &&
                    second.map->getObjectsAtCoords(destination).contains(player),
                "detaching the retained registration must leave the active player in place");
    game->getContext()->shutdown();
}

void test_moderate_actor_map_move_turn_state_and_revision_bounds() {
    auto fixture = make_open_map(16, 10);
    const Coords goal_coords(15, 5, 0);
    add_object(fixture, make_object(fixture, "turnMoveGoal", goal_coords));

    std::vector<std::shared_ptr<CCreature>> actors;
    std::map<std::string, Coords> starting_positions;
    actors.reserve(MODERATE_MOVE_ACTORS);
    for (int i = 0; i < MODERATE_MOVE_ACTORS; ++i) {
        const Coords coords(i % 4, i / 4, 0);
        auto actor = make_actor(fixture, "turnMoveActor" + std::to_string(i), coords, "turnMoveGoal");
        add_object(fixture, actor);
        starting_positions[actor->getName()] = fixture.map->normalizeCoords(coords);
        actors.push_back(actor);
    }

    const auto revision_before_move = fixture.map->getNavigationRevision();
    const auto object_count_before_move = fixture.map->getObjects().size();
    const auto turn_before_move = fixture.map->getTurn();
    const auto navigation = fixture.map->getNavigationService();
    const auto before = navigation->flowStatistics();
    const auto searches = navigation->searchCount();
    fixture.map->move();
    const auto after = navigation->flowStatistics();
    expect_true(after.batchRequests == before.batchRequests + 1 && after.fieldsCreated == before.fieldsCreated + 1 &&
                    navigation->searchCount() == searches,
                "one map turn with a shared target must use one batch, one field and no independent searches");
    std::cout << "Map turn pursuit: actors=" << actors.size()
              << " batches=" << after.batchRequests - before.batchRequests
              << "/1 fields=" << after.fieldsCreated - before.fieldsCreated
              << "/1 searches=" << navigation->searchCount() - searches << "/0\n";

    int moved_actors = 0;
    for (const auto &actor : actors) {
        const auto start = starting_positions.at(actor->getName());
        const auto current = fixture.map->normalizeCoords(actor->getCoords());
        if (current != start && is_cardinal_step(fixture.map, start, current) &&
            moves_closer(fixture.map, start, current, goal_coords)) {
            moved_actors++;
        }
        expect_true(fixture.map->getObjectByName(actor->getName()) == actor,
                    "turn-moved actor should remain registered by name");
    }

    expect_true(moved_actors == MODERATE_MOVE_ACTORS, "moderate actor turn should move every target-controlled actor");
    expect_true(fixture.map->getNavigationRevision() == revision_before_move + MODERATE_MOVE_ACTORS,
                "moderate actor turn should bump navigation once per committed actor move");
    expect_true(fixture.map->getTurn() == turn_before_move + 1, "moderate actor turn should advance map turn once");
    expect_true(!fixture.map->isMoving(), "moderate actor turn should clear the moving flag after completion");
    expect_true(fixture.map->getObjects().size() == object_count_before_move,
                "moderate actor turn should not add or remove map objects");
}

void testCommittedMapMovesReleaseActorReferences() {
    constexpr int ACTORS = 4;
    constexpr int TURNS = 4;
    std::weak_ptr<CGame> game_lifetime;
    std::weak_ptr<CMap> map_lifetime;
    {
        auto fixture = make_open_map(12, ACTORS);
        game_lifetime = fixture.game;
        map_lifetime = fixture.map;
        std::vector<std::shared_ptr<CCreature>> actors;
        std::vector<std::weak_ptr<CCreature>> actor_lifetimes;
        std::vector<std::weak_ptr<CController>> controller_lifetimes;
        std::vector<long> actor_references;
        std::vector<long> controller_references;
        for (int index = 0; index < ACTORS; ++index) {
            const auto goal_name = "actorLifetimeGoal" + std::to_string(index);
            add_object(fixture, make_object(fixture, goal_name, Coords(TURNS + 1, index, 0)));
            auto actor =
                make_actor(fixture, "actorLifetimeProbe" + std::to_string(index), Coords(0, index, 0), goal_name);
            add_object(fixture, actor);
            actor_lifetimes.push_back(actor);
            controller_lifetimes.push_back(actor->getController());
            actors.push_back(actor);
        }
        drain_event_loop();
        for (const auto &actor : actors) {
            actor_references.push_back(actor.use_count());
            controller_references.push_back(actor->getController().use_count());
        }
        const auto initial_turn = fixture.map->getTurn();
        for (int turn = 0; turn < TURNS; ++turn) {
            fixture.map->move();
            drain_event_loop();
            expect_true(fixture.map->getTurn() == initial_turn + turn + 1 && !fixture.map->isMoving(),
                        "each actor lifetime turn must finish before checking retained references");
            for (int index = 0; index < ACTORS; ++index) {
                const auto &actor = actors[index];
                expect_true(actor->getCoords() == Coords(turn + 1, index, 0),
                            "every actor lifetime probe must commit one real movement on each turn");
                expect_true(actor.use_count() == actor_references[index] &&
                                actor->getController().use_count() == controller_references[index],
                            "completed map movement must not retain actor or controller references");
            }
        }
        fixture.map->removeObjects(
            [](std::shared_ptr<CMapObject> object) { return std::dynamic_pointer_cast<CCreature>(object) != nullptr; });
        actors.clear();
        drain_event_loop();
        for (int index = 0; index < ACTORS; ++index) {
            expect_true(actor_lifetimes[index].expired() && controller_lifetimes[index].expired(),
                        "removed movement actors and their controllers must expire while their map is still alive");
        }
    }
    drain_event_loop();
    expect_true(game_lifetime.expired() && map_lifetime.expired(),
                "completed map movement must not retain its game or map after fixture destruction");
    std::cout << "actor movement lifetime guard: actors=" << ACTORS << " turns=" << TURNS
              << " commits=" << ACTORS * TURNS << " retainedReferenceGrowthBudget=0\n";
}

class StationaryTurnFrameProbe : public CMapObject {
  public:
    explicit StationaryTurnFrameProbe(int &callbacks) : callbacks(callbacks) {}

    void onTurn(std::shared_ptr<CGameEvent>) override {
        ++turns;
        ++callbacks;
    }

    int turns = 0;

  private:
    int &callbacks;
};

void testStationaryMapTurnsCompleteBeforeRendering() {
    constexpr int OBJECTS = 128;
    constexpr int TURNS = 4;
    constexpr std::size_t READY_PASS_BUDGET = 1024;
    int callbacks = 0;
    auto fixture = make_open_map(16, 8);
    auto context = fixture.game->getContext();
    std::vector<std::shared_ptr<StationaryTurnFrameProbe>> probes;
    for (int index = 0; index < OBJECTS; ++index) {
        auto object = std::make_shared<StationaryTurnFrameProbe>(callbacks);
        object->setGame(fixture.game);
        object->setName("stationaryTurnFrameProbe" + std::to_string(index));
        object->setCanStep(true);
        object->setCoords(Coords(index % 16, index / 16, 0));
        add_object(fixture, object);
        probes.push_back(object);
    }
    auto loop = vstd::event_loop<>::instance();
    loop->runUntilIdle(READY_PASS_BUDGET);
    const auto pending_before = loop->getPendingTaskCount();
    const auto conditional_before = loop->getConditionalTaskCount();
    const auto delayed_before = loop->getDelayedTaskCount();
    const auto frame_callbacks_before = loop->getFrameCallbackCount();
    const auto revision_before = fixture.map->getNavigationRevision();
    const auto initial_turn = fixture.map->getTurn();
    game_async::FramePumpBudget budget;
    budget.maxReadyPasses = READY_PASS_BUDGET;
    budget.maxReadyTime = std::nullopt;
    int frames = 0;
    int complete_frames = 0;
    for (int turn = 0; turn < TURNS; ++turn) {
        const auto callbacks_before = callbacks;
        const auto frames_before = frames;
        int callbacks_at_frame = 0;
        auto movement = context->spawnTask(fixture.map->moveAsync());
        auto frame = loop->connectFrameCallback([&](int) {
            ++frames;
            callbacks_at_frame = callbacks - callbacks_before;
            if (movement.finished() && fixture.map->getTurn() == initial_turn + turn + 1 && !fixture.map->isMoving()) {
                ++complete_frames;
            }
        });
        const bool running = game_async::runFrame(*loop, budget);
        frame.reset();
        expect_true(running && frames == frames_before + 1,
                    "one bounded pump must render exactly one frame for a stationary map turn");
        expect_true(callbacks_at_frame == OBJECTS && complete_frames == turn + 1,
                    "all 128 onTurn callbacks and the turn commit must finish before that frame renders");
        expect_true(movement.finished(), "128 stationary map objects must fit within the fixed ready-pass budget");
        // Drain a failing implementation without adding frames or leaving references to this fixture queued.
        loop->runUntilIdle(READY_PASS_BUDGET * 4);
        if (!movement.finished()) {
            context->shutdown();
            loop->runUntilIdle(READY_PASS_BUDGET * 4);
            return;
        }
        movement.get();
        expect_true(callbacks == (turn + 1) * OBJECTS && fixture.map->getTurn() == initial_turn + turn + 1 &&
                        !fixture.map->isMoving(),
                    "each stationary turn must dispatch exactly one callback per object and commit exactly once");
        expect_true(loop->getPendingTaskCount() == pending_before &&
                        loop->getConditionalTaskCount() == conditional_before &&
                        loop->getDelayedTaskCount() == delayed_before &&
                        loop->getFrameCallbackCount() == frame_callbacks_before,
                    "a stationary turn must release its continuations without growing event-loop registrations");
    }
    for (int index = 0; index < OBJECTS; ++index) {
        expect_true(probes[index]->turns == TURNS && probes[index]->getCoords() == Coords(index % 16, index / 16, 0),
                    "stationary objects must receive four callbacks without changing position");
    }
    expect_true(fixture.map->getNavigationRevision() == revision_before &&
                    fixture.map->getObjects().size() == OBJECTS &&
                    fixture.map->getObjectCacheEntryCountForTesting() == OBJECTS,
                "stationary turns must preserve navigation and object/cache cardinality");
    std::cout << "stationary map turn frame guard: objects=" << OBJECTS << " turns=" << TURNS
              << " callbacks=" << callbacks << " callbackBudget=" << OBJECTS * TURNS << " frames=" << frames
              << " frameBudget=" << TURNS << " completedBeforeFrame=" << complete_frames
              << " readyPassBudget=" << READY_PASS_BUDGET << "\n";
    context->shutdown();
    loop->runUntilIdle(READY_PASS_BUDGET);
}

void testMovementBatchInteractionSchedulingIsLinear() {
    constexpr int STEPS = 64;
    constexpr int REUSE_PASSES = 4;
    constexpr std::size_t CELLS_PER_STEP = 10;
    auto fixture = make_open_map(1, 1);
    fixture.map->setXBounds({{0, STEPS * 5}});
    fixture.map->setYBounds({{0, 8}});
    const auto tiles_before = fixture.map->getTiles().size();
    const auto revision_before = fixture.map->getNavigationRevision();
    CMovementBatch distant;
    std::size_t maximum_cells = 0;
    int distant_groups = 0;
    for (int pass = 0; pass < REUSE_PASSES; ++pass) {
        distant.clear();
        expect_true(distant.cellCount() == 0, "reusing a movement batch must release the previous interaction cells");
        int groups = 1;
        for (int step = 0; step < STEPS; ++step) {
            const Coords origin(2 + step * 5, 2, 0);
            const auto cells = CMovementBatch::interactionCells(*fixture.map, origin, origin + EAST);
            expect_true(!cells.empty() && cells.size() <= CELLS_PER_STEP,
                        "each movement footprint must contain at most ten normalized endpoint-neighbor cells");
            const auto probes_before = distant.probeCount();
            if (distant.conflicts(cells)) {
                ++groups;
                distant.clear();
            }
            expect_true(distant.probeCount() - probes_before <= CELLS_PER_STEP,
                        "conflict lookup must probe at most ten cells independently of the batch actor count");
            distant.add(cells);
            maximum_cells = std::max(maximum_cells, distant.cellCount());
        }
        expect_true(groups == 1, "64 distant moves must share one presentation group on every reuse pass");
        expect_true(distant.cellCount() <= STEPS * CELLS_PER_STEP,
                    "batch interaction storage must remain bounded by the current fixed movement workload");
        distant_groups += groups;
    }
    expect_true(distant.probeCount() <= STEPS * REUSE_PASSES * CELLS_PER_STEP &&
                    distant.insertionCount() <= STEPS * REUSE_PASSES * CELLS_PER_STEP,
                "repeated distant movement scheduling must stay within linear probe and insertion budgets");
    distant.clear();
    expect_true(distant.cellCount() == 0, "a finished movement batch must retain no active interaction cells");

    CMovementBatch contact;
    int contact_groups = 1;
    for (int step = 0; step < STEPS; ++step) {
        const Coords origin(2 + step * 2, 5, 0);
        const auto cells = CMovementBatch::interactionCells(*fixture.map, origin, origin + EAST);
        const auto probes_before = contact.probeCount();
        if (contact.conflicts(cells)) {
            ++contact_groups;
            contact.clear();
        }
        expect_true(contact.probeCount() - probes_before <= CELLS_PER_STEP,
                    "nearby interaction checks must keep the same per-step probe budget");
        contact.add(cells);
    }
    expect_true(contact_groups == STEPS, "a chain of contacting movement footprints must remain sequential");
    expect_true(contact.probeCount() <= STEPS * CELLS_PER_STEP && contact.insertionCount() <= STEPS * CELLS_PER_STEP &&
                    contact.cellCount() <= CELLS_PER_STEP,
                "sequential contact groups must release prior cells without quadratic scheduling work");
    contact.clear();
    expect_true(contact.cellCount() == 0 && fixture.map->getTiles().size() == tiles_before &&
                    fixture.map->getNavigationRevision() == revision_before,
                "presentation grouping must clean its cells without materializing or changing map terrain");
    std::cout << "movement batch interaction guard: steps=" << STEPS << " reusePasses=" << REUSE_PASSES
              << " distantGroups=" << distant_groups << " distantGroupBudget=" << REUSE_PASSES
              << " contactGroups=" << contact_groups << " probes=" << distant.probeCount()
              << " probeBudget=" << STEPS * REUSE_PASSES * CELLS_PER_STEP << " insertions=" << distant.insertionCount()
              << " maxCells=" << maximum_cells << " contactProbes=" << contact.probeCount()
              << " perStepProbeBudget=" << CELLS_PER_STEP << "\n";
    fixture.game->getContext()->shutdown();
}

class PlannedMoveWorkProbe : public CController {
  public:
    explicit PlannedMoveWorkProbe(std::vector<std::shared_ptr<CCreature>> &order) : order(order) {}

    vstd::task<Coords> controlAsync(std::shared_ptr<CCreature> creature) override {
        ++plans;
        if (beforePlan)
            beforePlan();
        order.push_back(creature);
        const auto current = creature->getCoords();
        co_return Coords((current.x + 1) % 8, current.y, current.z);
    }

    void onStepCommitted(std::shared_ptr<CCreature> creature, const Coords &) override {
        ++commits;
        if (afterCommit) {
            afterCommit(creature);
        }
    }

    void interrupt(std::shared_ptr<CCreature>) override { ++interrupts; }

    void onTurnEnded(std::shared_ptr<CCreature>) override { ++endedTurns; }

    std::function<void()> beforePlan;
    std::function<void(std::shared_ptr<CCreature>)> afterCommit;
    int plans = 0;
    int commits = 0;
    int interrupts = 0;
    int endedTurns = 0;

  private:
    std::vector<std::shared_ptr<CCreature>> &order;
};

void testMixedMapPlansShareOnePursuitBatch() {
    constexpr int ACTORS = 8;
    auto fixture = make_open_map(16, 2 * ACTORS);
    add_object(fixture, make_object(fixture, "mixedGoal", Coords(15, ACTORS, 0)));
    for (int index = 0; index < ACTORS; ++index) {
        auto actor = make_actor(fixture, "mixedActor" + std::to_string(index), Coords(0, 2 * index, 0), "mixedGoal");
        actor->setCanStep(true);
        add_object(fixture, actor);
    }
    // Interleave scalar plans with chasers in the actual traversal order, independent of registry hashing.
    std::vector<std::shared_ptr<CCreature>> actors;
    fixture.map->forObjects([&](auto object) { actors.push_back(std::static_pointer_cast<CCreature>(object)); },
                            [](auto object) { return std::dynamic_pointer_cast<CCreature>(object) != nullptr; });
    expect_true(actors.size() == ACTORS, "the mixed turn must visit all eight actors");
    if (actors.size() != ACTORS)
        return;

    std::vector<std::shared_ptr<CCreature>> order;
    auto first = std::make_shared<PlannedMoveWorkProbe>(order);
    auto stale = std::make_shared<PlannedMoveWorkProbe>(order);
    auto replacement = std::make_shared<PlannedMoveWorkProbe>(order);
    actors[1]->setController(first);
    actors[3]->setController(stale);
    first->beforePlan = [later = actors[3], replacement] {
        later->setController(replacement);
        later->relocateWithoutMoveHooks(Coords(2, later->getPosY(), 0));
    };

    const auto service = fixture.map->getNavigationService();
    const auto before = service->flowStatistics();
    const auto searches = service->searchCount();
    const auto revision = fixture.map->getNavigationRevision();
    fixture.map->move();
    const auto after = service->flowStatistics();
    expect_true(after.batchRequests == before.batchRequests + 1 && after.fieldsCreated == before.fieldsCreated + 1 &&
                    service->searchCount() == searches,
                "six interleaved chasers must share one batch and one field without per-actor path searches");
    expect_true(order.size() == 2 && order[0] == actors[1] && order[1] == actors[3] && first->plans == 1 &&
                    replacement->plans == 1 && stale->plans == 0 && first->commits == 1 && replacement->commits == 1 &&
                    actors[3]->getPosX() == 3 && fixture.map->getNavigationRevision() == revision + ACTORS + 1,
                "two inline plans must use the live controller and relocated origin with exactly eight commits");
    std::cout << "mixed map turn: chasers=" << ACTORS - 2 << " batches=" << after.batchRequests - before.batchRequests
              << "/1 fields=" << after.fieldsCreated - before.fieldsCreated << "/1 scalarPlans=" << order.size()
              << "/2 stalePlans=" << stale->plans << "/0\n";

    // The first actor already has a batch slot when the inline plan relocates it.
    const Coords relocated(10, actors[0]->getPosY(), 0);
    first->beforePlan = [chaser = actors[0], relocated] { chaser->relocateWithoutMoveHooks(relocated); };
    order.clear();
    fixture.map->move();
    expect_true(actors[0]->getCoords() == relocated && order.size() == 2 && stale->plans == 0 &&
                    service->flowStatistics().batchRequests == after.batchRequests + 1 &&
                    service->searchCount() == searches,
                "a chaser relocated during the batch must reject its stale step without restarting the shared search");
}

void testStalePlannedMapMoveWorkIsBounded() {
    constexpr int TURNS = 4;
    constexpr int ACTORS = MODERATE_MOVE_ACTORS;
    auto fixture = make_open_map(8, ACTORS);
    std::vector<std::shared_ptr<PlannedMoveWorkProbe>> probes;
    std::vector<std::shared_ptr<CCreature>> actors;
    std::vector<std::shared_ptr<CCreature>> planned_order;
    planned_order.reserve(ACTORS);
    std::shared_ptr<CCreature> stale_actor;
    int relocations = 0;
    for (int index = 0; index < ACTORS; ++index) {
        auto actor = make_actor(fixture, "plannedMoveActor" + std::to_string(100 + index), Coords(0, index, 0), "");
        auto probe = std::make_shared<PlannedMoveWorkProbe>(planned_order);
        probe->afterCommit = [&](const std::shared_ptr<CCreature> &committer) {
            if (committer != planned_order.front()) {
                return;
            }
            stale_actor = planned_order.back();
            const auto current = stale_actor->getCoords();
            stale_actor->relocateWithoutMoveHooks(Coords((current.x + 2) % 8, current.y, current.z));
            ++relocations;
        };
        actor->setController(probe);
        add_object(fixture, actor);
        actors.push_back(actor);
        probes.push_back(probe);
    }
    const auto revision = fixture.map->getNavigationRevision();
    const auto turn = fixture.map->getTurn();
    const auto objects = fixture.map->getObjects().size();
    for (int iteration = 0; iteration < TURNS; ++iteration) {
        planned_order.clear();
        fixture.map->move();
        expect_true(planned_order.size() == ACTORS && stale_actor &&
                        stale_actor->getPosX() == ((iteration + 1) * 2) % 8,
                    "the last planned actor must retain its actual relocation without a stale commit");
        expect_true(fixture.map->getTurn() == turn + iteration + 1 && !fixture.map->isMoving(),
                    "discarding one stale plan must complete exactly one turn per fixed iteration");
    }
    int plans = 0;
    int commits = 0;
    int ended_turns = 0;
    for (int index = 0; index < ACTORS; ++index) {
        const auto &probe = probes[index];
        plans += probe->plans;
        commits += probe->commits;
        ended_turns += probe->endedTurns;
        expect_true(probe->plans == TURNS && probe->endedTurns == TURNS,
                    "each registered actor must receive one plan and one end callback per turn");
        expect_true(probe->commits == (actors[index] == stale_actor ? 0 : TURNS) &&
                        probe->interrupts == (actors[index] == stale_actor ? TURNS : 0),
                    "only the relocated actor's stale plan must be interrupted, without duplicate work");
    }
    expect_true(relocations == TURNS && plans == ACTORS * TURNS && ended_turns == ACTORS * TURNS &&
                    commits == (ACTORS - 1) * TURNS,
                "24 actors over four turns must perform 96 plans/end callbacks and 92 valid commits");
    expect_true(fixture.map->getNavigationRevision() == revision + ACTORS * TURNS,
                "each valid movement or explicit relocation must invalidate navigation exactly once");
    expect_true(fixture.map->getObjects().size() == objects &&
                    fixture.map->getObjectCacheEntryCountForTesting() == objects,
                "stale-plan rejection must preserve object and coordinate-cache cardinality");
    const auto stale_probe =
        stale_actor ? std::dynamic_pointer_cast<PlannedMoveWorkProbe>(stale_actor->getController()) : nullptr;
    expect_true(stale_probe != nullptr, "the work guard must retain the actual relocated actor's controller");
    std::cout << "planned map move work guard: actors=" << ACTORS << " turns=" << TURNS << " plans=" << plans
              << " ends=" << ended_turns << " commits=" << commits << " validCommitBudget=" << (ACTORS - 1) * TURNS
              << " relocations=" << relocations << " staleCommits=" << (stale_probe ? stale_probe->commits : -1)
              << " staleBudget=0\n";
}

void test_bulk_inventory_property_notifications_are_count_bounded() {
    CTypes::register_type_metadata<NotificationCountProbe, CGameObject>();

    auto creature = std::make_shared<CCreature>();
    auto probe = std::make_shared<NotificationCountProbe>();
    creature->connect("propertyChanged", probe, "onPropertyChanged");
    creature->connect("propertiesChanged", probe, "onPropertiesChanged");
    creature->connect("inventoryChanged", probe, "onInventoryChanged");

    std::set<std::shared_ptr<CItem>> items;
    for (int i = 0; i < BULK_INVENTORY_ITEM_COUNT; ++i) {
        auto item = std::make_shared<CItem>();
        item->setName("bulkInventoryItem" + std::to_string(i));
        items.insert(item);
    }

    creature->setItems(items);
    drain_event_loop();

    expect_true(probe->property_changed_calls == 0,
                "bulk inventory replacement should not emit per-item propertyChanged signals");
    expect_true(probe->properties_changed_calls == 1,
                "bulk inventory replacement should emit one batched propertiesChanged signal");
    expect_true(probe->observed_property_names == std::set<std::string>{"items"},
                "bulk inventory property notification should report only the items property");
    expect_true(probe->inventory_changed_calls == BULK_INVENTORY_ITEM_COUNT,
                "legacy inventoryChanged remains item-level until GUI refresh migrates to property notifications");
    creature->setItems({});
    drain_event_loop();
    expect_true(probe->properties_changed_calls == 2 && probe->property_changed_calls == 0 &&
                    probe->inventory_changed_calls == BULK_INVENTORY_ITEM_COUNT + 1,
                "clearing bulk inventory must cost one property batch and one typed refresh regardless of volume");
    creature->setItems({});
    drain_event_loop();
    expect_true(probe->inventory_changed_calls == BULK_INVENTORY_ITEM_COUNT + 1,
                "clearing an already empty inventory must not repeat its typed refresh");
}

class StatCompositionProbe {
  public:
    StatCompositionProbe() { performance_guard::resetStatCompositionProbe(); }
    ~StatCompositionProbe() { performance_guard::disableStatCompositionProbe(); }
    std::size_t count() const { return performance_guard::statCompositionProbeCount(); }
};

void expectResourceSnapshot(const std::shared_ptr<CCreature> &creature) {
    const int hpMax = creature->getHpMax();
    const int hpRatio = creature->getHpRatio();
    const int manaMax = creature->getManaMax();
    const int manaRatio = creature->getManaRatio();
    StatCompositionProbe probe;
    const auto snapshot = CStatsGraphicsUtil::captureResources(creature);
    expect_true(probe.count() == 1, "one resource snapshot must compose effective stats exactly once");
    expect_true(snapshot.hp == creature->getHp() && snapshot.hpMax == hpMax && snapshot.hpRatio == hpRatio &&
                    snapshot.mana == creature->getMana() && snapshot.manaMax == manaMax &&
                    snapshot.manaRatio == manaRatio,
                "resource snapshots must retain the public maxima and exact HP/mana ratio semantics");
}

void testEffectRemovalResourceComposition() {
    auto creature = std::make_shared<CCreature>();
    creature->getBaseStats()->setMainStat("intelligence");
    creature->getBaseStats()->setStamina(8);
    creature->getBaseStats()->setIntelligence(6);
    auto effect = std::make_shared<CEffect>();
    effect->setTypeId("temporaryVitality");
    effect->getBonus()->setStamina(1);
    effect->getBonus()->setIntelligence(1);
    creature->addEffect(effect);
    creature->setHp(63);
    creature->setMana(49);
    {
        StatCompositionProbe probe;
        creature->removeEffect(effect);
        expect_true(probe.count() == 1 && creature->getHp() == 56 && creature->getMana() == 42,
                    "effect removal must clamp both resources from one composition");
    }
    effect->setBonus(std::make_shared<CStats>());
    creature->addEffect(effect);
    {
        StatCompositionProbe probe;
        creature->removeEffect(effect);
        creature->removeEffect(effect);
        expect_true(probe.count() == 0, "neutral and repeated effect removal must not compose stats");
    }
}

void testResourceSnapshotsPreserveRatiosAndFreshStatOwnership() {
    auto creature = std::make_shared<CCreature>();
    creature->getBaseStats()->setMainStat("intelligence");
    std::size_t cases = 0;
    for (const int stamina : {-2, 0, 1, 10}) {
        for (const int intelligence : {-2, 0, 1, 10}) {
            creature->getBaseStats()->setStamina(stamina);
            creature->getBaseStats()->setIntelligence(intelligence);
            for (const int hp : {-20, -1, 0, 1, 35, 100}) {
                for (const int mana : {-20, -1, 0, 1, 35, 100}) {
                    creature->setHp(hp);
                    creature->setMana(mana);
                    expectResourceSnapshot(creature);
                    ++cases;
                }
            }
        }
    }
    for (int mode = 0; mode < 7; ++mode) {
        auto fixture = stat_composition_fixture::make(mode);
        fixture.creature->setHp(9);
        fixture.creature->setMana(13);
        expectResourceSnapshot(fixture.creature);
        for (const auto &source : fixture.sources) {
            source->setStamina(source->getStamina() + 2);
            source->setIntelligence(source->getIntelligence() + 3);
            source->setStrength(source->getStrength() + 4);
        }
        expectResourceSnapshot(fixture.creature);
        auto first = fixture.creature->getStats();
        auto second = fixture.creature->getStats();
        const auto expected = second->modifier();
        first->setStamina(first->getStamina() + 100);
        expect_true(first != second && second->modifier() == expected &&
                        fixture.creature->getStats()->modifier() == expected,
                    "public stat reads must remain fresh mutable values after snapshot rendering");
    }
    StatCompositionProbe probe;
    const auto empty = CStatsGraphicsUtil::captureResources(nullptr);
    expect_true(probe.count() == 0 && empty.hp == 0 && empty.mana == 0,
                "a missing resource actor must not compose stats");
    std::cout << "resource snapshot guard: ratioCases=" << cases
              << " compositionModes=7 readsPerSnapshot=1 nestedMutationAndOwnership=preserved\n";
}

void testClassTrackSelectionWork() {
    auto creature = std::make_shared<CCreature>();
    creature->getBaseStats()->setMainStat("stamina");
    creature->getBaseStats()->setStrength(4);
    creature->getLevelStats()->setStrength(11);
    creature->setLevel(-1);

    auto typed = std::make_shared<CInteraction>();
    typed->setTypeId("strike");
    auto named = std::make_shared<CInteraction>();
    named->setName("strike");
    auto unlocked = std::make_shared<CInteraction>();
    unlocked->setTypeId("strike");
    auto single = std::make_shared<CCreatureClass>();
    single->setMainStat("intelligence");
    single->getBaseStats()->setStrength(100);
    single->setActions({typed, nullptr});
    creature->setCreatureClass(single);

    auto first = std::make_shared<CCreatureClassTrack>();
    auto later = std::make_shared<CCreatureClassTrack>();
    later->setOrder(1);
    creature->setClassTracks({nullptr, later, first});
    auto tracked = std::make_shared<CCreatureClass>();
    tracked->getBaseStats()->setStrength(2);
    tracked->getLevelStats()->setStrength(3);
    tracked->setActions({typed});
    tracked->setLevelling({{"bonus", named}, {"1", nullptr}, {"2nd", unlocked}});

    StatCompositionProbe reads;
    stat_composition_fixture::IncrementProbe increments;
    auto check = [&](const std::string &mainStat, int strength,
                     const std::set<std::shared_ptr<CInteraction>> &actions) {
        const auto stats = creature->getStats();
        expect_true(stats->getMainStat() == mainStat && stats->getStrength() == strength,
                    "tracks replace the single class even when no track names a main stat");
        expect_true(creature->getEffectiveInteractions() == actions,
                    "track levels gate unlocks and a name and a type id are distinct action keys");
    };
    check("stamina", 4, {});
    first->setCreatureClass(tracked);
    first->setLevel(-1);
    check("stamina", 6, {typed});
    first->setLevel(0);
    check("stamina", 6, {typed, named});
    first->setLevel(2);
    check("stamina", 12, {unlocked, named});
    later->setCreatureClass(single);
    check("intelligence", 112, {typed, named});
    creature->setClassTracks({nullptr});
    check("intelligence", 104, {typed});
    expect_true(reads.count() == 6 && increments.count() == 0,
                "six class selections must compose once per read with no reflective increments");
    std::cout << "class selection work: compositions=" << reads.count()
              << " reflective increments=" << increments.count() << '\n';
}

void testStatsHudComposesOncePerDraw() {
    constexpr std::size_t frames = 64;
    SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");
    auto gui = std::make_shared<CGui>();
    auto creature = std::make_shared<CCreature>();
    creature->setBaseStats(make_actor_stats());
    creature->setHp(35);
    creature->setMana(28);
    StatCompositionProbe probe;
    for (std::size_t frame = 0; frame < frames; ++frame) {
        CStatsGraphicsUtil::drawStats(gui, creature, 0, 0, 240, 120, true, false);
    }
    expect_true(probe.count() == frames,
                "numeric HP/mana HUD draws must compose once per frame, not once per maximum or ratio");
    std::cout << "stats HUD work: frames=" << frames << " compositions=" << probe.count() << " budget=" << frames
              << " legacy=320\n";
}

void testInitiativeSnapshotsComposeOncePerActiveParticipant() {
    constexpr std::size_t passes = 64;
    auto fixture = make_open_map(1, 1);
    const auto actor = [&](const std::string &name, int agility) {
        auto result = make_actor(fixture, name, ZERO, "");
        result->setLabel(name);
        result->getBaseStats()->setAgility(agility);
        add_object(fixture, result);
        return result;
    };
    auto hero = actor("Hero", 10);
    auto alpha = actor("Alpha", 10);
    auto zulu = actor("Zulu", 10);
    auto fast = actor("Fast", 20);
    auto dead = actor("Dead", 50);
    dead->setHp(0);
    auto detached = make_actor(fixture, "Detached", ZERO, "");
    const std::vector<std::shared_ptr<CCreature>> opponents{zulu, dead, nullptr, alpha, detached};
    const std::vector<std::shared_ptr<CCreature>> allies{fast};
    std::size_t reads = 0;
    {
        StatCompositionProbe probe;
        for (std::size_t pass = 0; pass < passes; ++pass) {
            const auto text = performance_guard::combatInitiativeText(fixture.map, hero, opponents, allies);
            expect_true(text == "Initiative: Fast (41) > Hero (21) > Alpha (21) > Zulu (21)",
                        "initiative snapshots must preserve scores, attacker tie priority and name tie ordering");
        }
        reads = probe.count();
    }
    expect_true(reads == passes * 4, "initiative sorting and formatting must share one score per active actor");
    zulu->getBaseStats()->setAgility(30);
    {
        StatCompositionProbe probe;
        expect_true(performance_guard::combatInitiativeText(fixture.map, hero, opponents, allies) ==
                            "Initiative: Zulu (61) > Fast (41) > Hero (21) > Alpha (21)" &&
                        probe.count() == 4,
                    "each new initiative snapshot must observe nested stat changes immediately");
    }
    fast->setHp(0);
    {
        StatCompositionProbe probe;
        expect_true(performance_guard::combatInitiativeText(fixture.map, hero, opponents, allies) ==
                            "Initiative: Zulu (61) > Hero (21) > Alpha (21)" &&
                        probe.count() == 3,
                    "new initiative snapshots must exclude participants that died since the previous pass");
    }
    std::cout << "initiative work: passes=" << passes << " activeActors=4 compositions=" << reads
              << " budget=" << passes * 4 << "\n";
    fixture.game->getContext()->shutdown();
}

void test_stat_composition_eliminates_repeated_reflective_increments() {
    using namespace stat_composition_fixture;
    constexpr std::size_t reads_per_fixture = 32;
    constexpr std::array<std::size_t, 7> contribution_counts{7, 10, 11, 9, 15, 20, 16};
    std::vector<Fixture> fixtures;
    std::vector<std::shared_ptr<CStats>> expected;
    for (int mode = 0; mode < 7; ++mode) {
        fixtures.push_back(make(mode));
    }
    std::size_t reflective_work = 0;
    {
        IncrementProbe probe;
        for (std::size_t i = 0; i < fixtures.size(); ++i) {
            for (std::size_t read = 0; read < reads_per_fixture; ++read) {
                std::size_t contributions = 0;
                auto result = reflectiveReference(fixtures[i].creature, contributions);
                expect_true(contributions == contribution_counts[i], "reference contribution workload stays fixed");
                if (read == 0) {
                    expected.push_back(result);
                }
            }
        }
        reflective_work = probe.count();
    }
    expect_true(reflective_work == 47872,
                "old public apply performs exactly 17 increments per contribution, even zeros");
    std::size_t private_work = 0;
    {
        IncrementProbe probe;
        expect_true(probe.count() == 0, "reset must start a new stat work sample at zero");
        for (std::size_t i = 0; i < fixtures.size(); ++i) {
            for (std::size_t read = 0; read < reads_per_fixture; ++read) {
                auto result = fixtures[i].creature->getStats();
                expect_true(result->modifier() == expected[i]->modifier() &&
                                result->getMainStat() == expected[i]->getMainStat(),
                            "fixed representative composed and legacy stat reads must retain the reference values");
            }
        }
        private_work = probe.count();
    }
    expect_true(private_work == 0, "private stat composition must perform zero reflective numeric increments");
    expected.front()->incProperty("strength", 0);
    expect_true(performance_guard::numericIncrementProbeCount() == private_work,
                "probe scope must disable observation without changing ordinary property writes");
    std::cout << "stat composition work: 224 reads, reflective increments " << reflective_work << " -> " << private_work
              << '\n';
}

void test_weighted_target_flow_field_is_single_build_and_materialization_bounded() {
    auto fixture = make_open_map(6, 3);
    // Make the row-0 band between the chasers and the goal expensive so the weighted flow field has
    // to route around it; this exercises movement-cost lookups during flow-field construction.
    for (int x = 1; x <= 4; ++x) {
        if (auto tile = fixture.map->getTile(Coords(x, 0, 0))) {
            tile->setMovementCost(30);
        }
    }

    const Coords goal_coords(5, 0, 0);
    add_object(fixture, make_object(fixture, "weightedGoal", goal_coords));

    std::vector<std::shared_ptr<CCreature>> chasers;
    for (int y = 0; y < 3; ++y) {
        auto chaser = make_actor(fixture, "weightedChaser" + std::to_string(y), Coords(0, y, 0), "weightedGoal");
        add_object(fixture, chaser);
        chasers.push_back(chaser);
    }

    const auto revision_before = fixture.map->getNavigationRevision();
    const auto tiles_before = fixture.map->getTiles().size();
    const auto objects_before = fixture.map->getObjects().size();

    performance_guard::clearTargetFlowCache();
    expect_true(performance_guard::targetFlowCacheSize() == 0, "weighted flow cache should start empty");
    for (const auto &chaser : chasers) {
        resolve_step(chaser);
    }

    expect_true(performance_guard::targetFlowCacheSize() == 1,
                "weighted chasers sharing one goal should reuse a single target flow field");
    expect_true(fixture.map->getNavigationRevision() == revision_before,
                "weighted flow-field reads should not mutate the navigation revision");
    expect_true(fixture.map->getTiles().size() == tiles_before,
                "weighted flow-field reads should not materialize extra tiles");
    expect_true(fixture.map->getObjects().size() == objects_before,
                "weighted flow-field reads should not add or remove objects");

    for (const auto &chaser : chasers) {
        resolve_step(chaser);
    }
    expect_true(performance_guard::targetFlowCacheSize() == 1,
                "repeated weighted reads should keep reusing the cached target flow field");
}

class CombatActionCountProbe : public CInteraction {
  public:
    int calls = 0;
    void performAction(std::shared_ptr<CCreature>, std::shared_ptr<CCreature>) override { ++calls; }
};

class HealingSelectionPotionProbe : public CPotion {
  public:
    void onUse(std::shared_ptr<CGameEvent>) override { ++calls; }

    bool isDisposable() override { return false; }

    std::size_t calls = 0;
};

class HealingSelectionProbeScope {
  public:
    HealingSelectionProbeScope() { performance_guard::resetHealingItemSelectionProbe(); }

    ~HealingSelectionProbeScope() { performance_guard::disableHealingItemSelectionProbe(); }

    HealingSelectionProbeScope(const HealingSelectionProbeScope &) = delete;
    HealingSelectionProbeScope &operator=(const HealingSelectionProbeScope &) = delete;
};

void testOpponentEffectCreditSelectionWorkIsBounded() {
    constexpr std::size_t actionCount = 32;
    constexpr std::size_t effectCount = 64;
    constexpr std::size_t turns = 64;
    class EffectCreditActionProbe : public CInteraction {
      public:
        std::size_t calls = 0;
        void performAction(std::shared_ptr<CCreature>, std::shared_ptr<CCreature>) override { ++calls; }
        bool configureEffect(std::shared_ptr<CEffect>) override { return false; }
    };
    class SelectionProbeScope {
      public:
        SelectionProbeScope() { performance_guard::resetInteractionSelectionProbe(); }
        ~SelectionProbeScope() { performance_guard::disableInteractionSelectionProbe(); }
    };
    auto fixture = make_open_map(2, 1);
    CTypes::register_type_metadata<CStats, CGameObject>();
    CTypes::register_type<CEffect, CGameObject>();
    fixture.game->getObjectHandler()->registerType("CStats", [] { return std::make_shared<CStats>(); });
    fixture.game->getObjectHandler()->registerType("CEffect", [] { return std::make_shared<CEffect>(); });
    auto actor = make_actor(fixture, "effectCreditActor", Coords(0, 0, 0), "effectCreditOpponent");
    auto opponent = make_actor(fixture, "effectCreditOpponent", Coords(1, 0, 0), "effectCreditActor");
    for (const auto &creature : {actor, opponent}) {
        auto stats = std::make_shared<CStats>();
        stats->setMainStat("intelligence");
        stats->setIntelligence(100);
        stats->setStamina(10);
        stats->setDmgMin(10);
        stats->setDmgMax(10);
        creature->setBaseStats(stats);
        creature->setHp(creature->getHpMax());
        creature->setMana(creature->getManaMax());
    }
    for (std::size_t index = 0; index < effectCount; ++index) {
        auto effect = std::make_shared<CEffect>();
        effect->setGame(fixture.game);
        effect->setTypeId("activeEffect" + std::to_string(index));
        effect->setDuration(4);
        opponent->addEffect(effect);
    }
    std::vector<std::shared_ptr<EffectCreditActionProbe>> probes;
    for (std::size_t index = 0; index < actionCount; ++index) {
        auto effect = std::make_shared<CEffect>();
        effect->setGame(fixture.game);
        effect->setTypeId((index < actionCount / 2 ? "activeEffect" : "freshEffect") + std::to_string(index));
        effect->setDuration(4);
        auto action = std::make_shared<EffectCreditActionProbe>();
        action->setGame(fixture.game);
        action->setTypeId("creditAction" + std::to_string(index));
        action->setEffect(effect);
        actor->addAction(action);
        probes.push_back(action);
    }
    const auto effects = opponent->getEffects();
    const auto actions = actor->getInteractions();
    const auto objects = fixture.map->getObjects();
    const auto mana = actor->getMana();
    auto controller = std::make_shared<CMonsterFightController>();
    performance_guard::InteractionSelectionWork legacyWork;
    {
        SelectionProbeScope probe;
        for (std::size_t turn = 0; turn < turns; ++turn)
            expect_true(controller->control(actor, opponent), "default legacy ranking must retain a usable action");
        legacyWork = performance_guard::interactionSelectionProbeCounts();
    }
    std::size_t legacyCalls = 0;
    for (const auto &action : probes) {
        legacyCalls += action->calls;
        action->calls = 0;
    }
    expect_true(legacyWork.targetSnapshots == 0 && legacyWork.targetEffectEntries == 0 &&
                    legacyWork.admissionLookups == 0 &&
                    legacyWork.weakeningEvaluations == 2 * (actionCount - 1) * turns && legacyCalls == turns,
                "default legacy ranking must preserve a zero target-admission budget and its ordinary action work");
    expect_true(opponent->getEffects() == effects && actor->getInteractions() == actions &&
                    fixture.map->getObjects() == objects && actor->getMana() == mana,
                "default policy work must preserve native effects/actions/registry and owned mana");
    controller->setBoolProperty("discountKnownTargetEffectDuration", true);
    performance_guard::InteractionSelectionWork work;
    {
        SelectionProbeScope probe;
        for (std::size_t turn = 0; turn < turns; ++turn)
            expect_true(controller->control(actor, opponent), "fixed offensive selection must retain a usable action");
        work = performance_guard::interactionSelectionProbeCounts();
    }
    std::size_t calls = 0;
    for (std::size_t index = 0; index < probes.size(); ++index) {
        calls += probes[index]->calls;
        if (index < actionCount / 2)
            expect_true(probes[index]->calls == 0, "rejected effects must not displace fresh effect credit");
    }
    expect_true(work.targetSnapshots == turns && work.targetEffectEntries == effectCount * turns &&
                    work.weakeningEvaluations == 2 * (actionCount - 1) * turns &&
                    work.admissionLookups == work.weakeningEvaluations && calls == turns,
                "offensive work must take one target snapshot, visit each effect once and rank candidates linearly");
    expect_true(opponent->getEffects() == effects && actor->getInteractions() == actions &&
                    fixture.map->getObjects() == objects && actor->getMana() == mana,
                "the counting-only selection guard must not grow effects/actions/registry or spend mana");
    actor->setActions({});
    std::vector<std::shared_ptr<EffectCreditActionProbe>> directProbes;
    for (std::size_t index = 0; index < actionCount; ++index) {
        auto action = std::make_shared<EffectCreditActionProbe>();
        action->setGame(fixture.game);
        action->setTypeId("directAction" + std::to_string(index));
        actor->addAction(action);
        directProbes.push_back(action);
    }
    auto unaffordableAction = std::make_shared<EffectCreditActionProbe>();
    unaffordableAction->setGame(fixture.game);
    unaffordableAction->setTypeId("unaffordableDirectAction");
    unaffordableAction->setManaCost(actor->getManaMax() + 1);
    actor->addAction(unaffordableAction);
    auto weaponAction = std::make_shared<EffectCreditActionProbe>();
    weaponAction->setGame(fixture.game);
    weaponAction->setTypeId("weaponAction");
    weaponAction->setBoolProperty("requiresWeapon", true);
    actor->addAction(weaponAction);
    expect_true(!actor->getWeapon(), "the offensive selection fixture must be unarmed");
    performance_guard::InteractionSelectionWork directWork;
    {
        SelectionProbeScope probe;
        for (std::size_t turn = 0; turn < turns; ++turn)
            expect_true(controller->control(actor, opponent), "pure direct actions must remain usable");
        directWork = performance_guard::interactionSelectionProbeCounts();
    }
    std::size_t directCalls = 0;
    for (const auto &action : directProbes)
        directCalls += action->calls;
    expect_true(directWork.targetSnapshots == 0 && directWork.targetEffectEntries == 0 &&
                    directWork.admissionLookups == 0 &&
                    directWork.weakeningEvaluations == 2 * (actionCount - 1) * turns && directCalls == turns,
                "pure direct actions must preserve a zero target-effect work budget");
    expect_true(unaffordableAction->calls == 0 && weaponAction->calls == 0,
                "unaffordable and weapon-gated actions must be excluded before ranking and execution");
    actor->setActions({});
    std::vector<std::shared_ptr<EffectCreditActionProbe>> anonymousProbes;
    for (std::size_t index = 0; index < actionCount; ++index) {
        auto effect = std::make_shared<CEffect>();
        effect->setGame(fixture.game);
        effect->setName("anonymousEffect" + std::to_string(index));
        effect->setDuration(4);
        auto action = std::make_shared<EffectCreditActionProbe>();
        action->setGame(fixture.game);
        action->setTypeId("anonymousAction" + std::to_string(index));
        action->setEffect(effect);
        actor->addAction(action);
        anonymousProbes.push_back(action);
    }
    performance_guard::InteractionSelectionWork anonymousWork;
    {
        SelectionProbeScope probe;
        for (std::size_t turn = 0; turn < turns; ++turn)
            expect_true(controller->control(actor, opponent), "anonymous effects must retain their duration estimate");
        anonymousWork = performance_guard::interactionSelectionProbeCounts();
    }
    std::size_t anonymousCalls = 0;
    for (const auto &action : anonymousProbes)
        anonymousCalls += action->calls;
    expect_true(anonymousWork.targetSnapshots == 0 && anonymousWork.targetEffectEntries == 0 &&
                    anonymousWork.admissionLookups == 0 &&
                    anonymousWork.weakeningEvaluations == 2 * (actionCount - 1) * turns && anonymousCalls == turns,
                "anonymous templates must not build target keys from identities replaced by actual cloning");
    actor->setActions({});
    auto selfEffect = std::make_shared<CEffect>();
    selfEffect->setGame(fixture.game);
    selfEffect->setTypeId("selfEffect");
    selfEffect->setDuration(4);
    selfEffect->addTag(CTag::Buff);
    auto selfAction = std::make_shared<EffectCreditActionProbe>();
    selfAction->setGame(fixture.game);
    selfAction->setTypeId("selfAction");
    selfAction->setEffect(selfEffect);
    actor->addAction(selfAction);
    performance_guard::InteractionSelectionWork selfWork;
    {
        SelectionProbeScope probe;
        for (std::size_t turn = 0; turn < turns; ++turn)
            expect_true(controller->control(actor, opponent), "self-only actions must preserve their first pass");
        selfWork = performance_guard::interactionSelectionProbeCounts();
    }
    expect_true(selfWork.targetSnapshots == 0 && selfWork.targetEffectEntries == 0 && selfWork.admissionLookups == 0 &&
                    selfWork.weakeningEvaluations == 0 && selfAction->calls == turns,
                "self-only action turns must never prepare opponent effect admission keys");
    const auto disabled = performance_guard::interactionSelectionProbeCounts();
    expect_true(disabled.targetSnapshots == 0 && disabled.targetEffectEntries == 0 &&
                    disabled.weakeningEvaluations == 0 && disabled.admissionLookups == 0,
                "the scoped selection probe must release all optional counting state");
    std::cout << "opponent effect credit guard: actions=" << actionCount << " effects=" << effectCount
              << " turns=" << turns << " snapshots=" << work.targetSnapshots
              << " effectVisits=" << work.targetEffectEntries << " effectBudget=" << effectCount * turns
              << " rankCalls=" << work.weakeningEvaluations << " rankBudget=" << 2 * (actionCount - 1) * turns
              << " lookups=" << work.admissionLookups << " actionCallbacks=" << calls << " callbackBudget=" << turns
              << " pureTargetSnapshots=" << directWork.targetSnapshots
              << " unaffordableActionCallbacks=" << unaffordableAction->calls
              << " anonymousTargetSnapshots=" << anonymousWork.targetSnapshots
              << " selfTargetSnapshots=" << selfWork.targetSnapshots
              << " legacyTargetSnapshots=" << legacyWork.targetSnapshots
              << " legacyTargetLookups=" << legacyWork.admissionLookups << " noEffectKeyBudget=0\n";
    opponent->setEffects({});
    expect_true(opponent->getEffects().empty() && fixture.game->getContext()->getEffectOwnerCount() == 0,
                "public cleanup must release opponent effects and their context ownership");
    fixture.game->getContext()->shutdown();
}

void testHealingItemSelectionWorkAndCallbacksAreBounded() {
    constexpr std::size_t inventoryCount = 96;
    constexpr std::size_t turns = 64;
    auto fixture = make_open_map(2, 1);
    auto actor = make_actor(fixture, "healingActor", Coords(0, 0, 0), "opponent");
    auto opponent = make_actor(fixture, "opponent", Coords(1, 0, 0), "healingActor");
    actor->setNpc(false);
    opponent->setNpc(false);
    auto actorStats = std::make_shared<CStats>();
    actorStats->setMainStat("intelligence");
    actorStats->setStamina(10);
    actor->setBaseStats(actorStats);
    actor->setHp(35);
    auto opponentStats = std::make_shared<CStats>();
    opponentStats->setMainStat("intelligence");
    opponentStats->setStamina(10);
    opponentStats->setDmgMin(16);
    opponentStats->setDmgMax(16);
    opponent->setBaseStats(opponentStats);
    opponent->setHp(70);
    auto attack = std::make_shared<CombatActionCountProbe>();
    attack->setGame(fixture.game);
    attack->setName("attack");
    attack->setTypeId("Attack");
    actor->addAction(attack);
    std::vector<std::shared_ptr<HealingSelectionPotionProbe>> itemProbes;
    std::shared_ptr<HealingSelectionPotionProbe> selected;
    for (std::size_t index = 0; index < 64; ++index) {
        auto potion = std::make_shared<HealingSelectionPotionProbe>();
        potion->setGame(fixture.game);
        potion->setName("heal" + std::to_string(index));
        potion->setPower(index < 32 ? 1 : index == 32 ? 2 : 3);
        potion->addTag(CTag::Heal);
        actor->addItem(potion);
        itemProbes.push_back(potion);
        if (index == 32) {
            selected = potion;
        }
    }
    for (std::size_t index = 0; index < 32; ++index) {
        auto item = std::make_shared<HealingSelectionPotionProbe>();
        item->setGame(fixture.game);
        item->setName("nonHealingItem" + std::to_string(index));
        actor->addItem(item);
        itemProbes.push_back(item);
    }
    const auto inventory = actor->getItems();
    const auto actions = actor->getInteractions();
    const auto effects = actor->getEffects();
    const auto objects = fixture.map->getObjects();
    const int mana = actor->getMana();
    expect_true(inventory.size() == inventoryCount && actor->getHpMax() == 70,
                "healing selection fixture must retain its fixed inventory and health scale");
    auto controller = std::make_shared<CMonsterFightController>();
    HealingSelectionProbeScope probe;
    int renderedFrames = 0;
    auto frameObserver = vstd::event_loop<>::instance()->connectFrameCallback([&](int) { ++renderedFrames; });
    for (std::size_t turn = 0; turn < turns; ++turn) {
        const auto previousCalls = selected->calls;
        expect_true(controller->control(actor, opponent), "healing selection must take one action per turn");
        expect_true(selected->calls == previousCalls + 1,
                    "each healing selection must invoke the exact least viable item once");
    }
    expect_true(renderedFrames == 0,
                "headless item boundaries must not render or pace frames between coroutine continuations");
    const auto visits = performance_guard::healingItemSelectionProbeCount();
    std::size_t itemCalls = 0;
    for (const auto &item : itemProbes) {
        itemCalls += item->calls;
        expect_true(item->calls == (item == selected ? turns : 0),
                    "outpaced weak heals, stronger viable heals, and non-healing items must remain unused");
    }
    expect_true(visits == inventoryCount * turns,
                "healing selection must inspect every fixed inventory entry exactly once per turn");
    expect_true(itemCalls == turns && attack->calls == 0,
                "healing turns must produce one item callback and no attack callbacks");
    expect_true(actor->getItems() == inventory && actor->getInteractions() == actions &&
                    actor->getEffects() == effects && fixture.map->getObjects() == objects,
                "healing selection must not accumulate inventory, actions, effects, or map objects");
    expect_true(actor->getHp() == 35 && actor->getMana() == mana && opponent->getHp() == 70,
                "the counting-only item callback must keep the repeated workload fixed");
    std::cout << "healing item selection guard: inventory=" << inventoryCount << " turns=" << turns
              << " visits=" << visits << " visit budget=" << inventoryCount * turns << " item callbacks=" << itemCalls
              << " callback budget=" << turns << " attack callbacks=" << attack->calls
              << " renderedFrames=" << renderedFrames << " frameBudget=0\n";
}

void testEqualPowerHealingTieSelectionKeepsFixedWork() {
    constexpr std::size_t inventoryCount = 96;
    constexpr std::size_t turns = 64;
    auto fixture = make_open_map(2, 1);
    auto actor = make_actor(fixture, "healingTieActor", Coords(0, 0, 0), "healingTieOpponent");
    auto opponent = make_actor(fixture, "healingTieOpponent", Coords(1, 0, 0), "healingTieActor");
    actor->setNpc(false);
    opponent->setNpc(false);
    auto actorStats = std::make_shared<CStats>();
    actorStats->setMainStat("intelligence");
    actorStats->setStamina(10);
    actor->setBaseStats(actorStats);
    actor->setHp(35);
    auto opponentStats = std::make_shared<CStats>();
    opponentStats->setMainStat("intelligence");
    opponentStats->setStamina(10);
    opponentStats->setDmgMin(16);
    opponentStats->setDmgMax(16);
    opponent->setBaseStats(opponentStats);
    opponent->setHp(70);
    auto attack = std::make_shared<CombatActionCountProbe>();
    attack->setGame(fixture.game);
    attack->setName("tieAttack");
    attack->setTypeId("Attack");
    actor->addAction(attack);
    std::vector<std::shared_ptr<HealingSelectionPotionProbe>> probes;
    std::shared_ptr<HealingSelectionPotionProbe> preferred;
    for (std::size_t index = 0; index < inventoryCount; ++index) {
        auto item = std::make_shared<HealingSelectionPotionProbe>();
        item->setGame(fixture.game);
        item->setName("healingTieItem" + std::to_string(index));
        item->setTypeId(index % 2 == 0 ? "aConfiguredHeal" : "bConfiguredHeal");
        item->setPower(2);
        if (index < 64)
            item->addTag(CTag::Heal);
        actor->addItem(item);
        probes.push_back(item);
        if (index == 0)
            preferred = item;
    }
    const auto inventory = actor->getItems();
    const auto actions = actor->getInteractions();
    const auto effects = actor->getEffects();
    const auto objects = fixture.map->getObjects();
    const auto epoch = fixture.map->getRoutingEpoch();
    const int mana = actor->getMana();
    auto controller = std::make_shared<CMonsterFightController>();
    HealingSelectionProbeScope selection;
    int renderedFrames = 0;
    auto frameObserver = vstd::event_loop<>::instance()->connectFrameCallback([&](int) { ++renderedFrames; });
    for (std::size_t turn = 0; turn < turns; ++turn) {
        expect_true(controller->control(actor, opponent), "equal-power fixed workload must take one healing turn");
        expect_true(preferred->calls == turn + 1, "each tie turn must invoke the same semantic winner once");
    }
    const auto visits = performance_guard::healingItemSelectionProbeCount();
    std::size_t callbacks = 0;
    for (const auto &item : probes) {
        callbacks += item->calls;
        expect_true(item->calls == (item == preferred ? turns : 0), "unselected equal-power items must stay unused");
    }
    expect_true(visits == inventoryCount * turns && callbacks == turns && attack->calls == 0 && renderedFrames == 0,
                "tie selection must retain one inventory scan, one callback and zero attack/render work per turn");
    expect_true(actor->getItems() == inventory && actor->getInteractions() == actions &&
                    actor->getEffects() == effects && fixture.map->getObjects() == objects &&
                    fixture.map->getRoutingEpoch() == epoch && actor->getHp() == 35 && actor->getMana() == mana &&
                    opponent->getHp() == 70,
                "fixed healing ties must not mutate ownership, actions, effects, navigation or resource workload");
    std::cout << "equal-power healing tie guard: inventory=" << inventoryCount << " turns=" << turns
              << " visits=" << visits << " visitBudget=" << inventoryCount * turns << " callbacks=" << callbacks
              << " callbackBudget=" << turns << " attackCallbacks=" << attack->calls
              << " renderedFrames=" << renderedFrames << " frameBudget=0\n";
}

struct MonsterItemWorkCounters {
    int started = 0;
    int resumed = 0;
    int destroyedFrames = 0;
    int callbacks = 0;
    int disposalChecks = 0;
    int destroyedItems = 0;
};

class MonsterItemWorkProbe : public CPotion {
  public:
    explicit MonsterItemWorkProbe(MonsterItemWorkCounters &counters) : counters(counters) {}
    ~MonsterItemWorkProbe() override { ++counters.destroyedItems; }
    void onUse(std::shared_ptr<CGameEvent>) override { ++counters.callbacks; }
    bool isDisposable() override {
        ++counters.disposalChecks;
        return true;
    }

  private:
    MonsterItemWorkCounters &counters;
};

vstd::task<bool> countedMonsterItemTurn(std::shared_ptr<CMonsterFightController> controller,
                                        std::shared_ptr<CCreature> actor, std::shared_ptr<CCreature> opponent,
                                        MonsterItemWorkCounters &counters) {
    struct FrameGuard {
        MonsterItemWorkCounters &counters;
        ~FrameGuard() { ++counters.destroyedFrames; }
    } guard{counters};
    ++counters.started;
    const auto result = co_await controller->controlAsync(std::move(actor), std::move(opponent));
    ++counters.resumed;
    co_return result;
}

void testMonsterItemTurnDispatchAndCleanupAreBounded() {
    constexpr int TURNS = 32;
    constexpr int SNAPSHOT_BUDGET = 8;
    constexpr std::size_t QUEUE_PEAK_BUDGET = 2;
    MonsterItemWorkCounters counters;
    auto fixture = make_open_map(2, 1);
    auto actor = make_actor(fixture, "itemBudgetActor", Coords(0, 0, 0), "opponent");
    auto opponent = make_actor(fixture, "itemBudgetOpponent", Coords(1, 0, 0), "itemBudgetActor");
    actor->setHp(actor->getHpMax() / 2);
    auto loop = vstd::event_loop<>::instance();
    loop->runUntilIdle();
    const auto initialPending = loop->getPendingTaskCount();
    auto context = fixture.game->getContext();
    int snapshots = 0;
    int consumptions = 0;
    int cancellations = 0;
    std::size_t queuePeak = 0;
    for (int turn = 0; turn <= TURNS; ++turn) {
        const bool cancel = turn == TURNS;
        auto item = std::make_shared<MonsterItemWorkProbe>(counters);
        item->setGame(fixture.game);
        item->setName("itemTurnBudget" + std::to_string(turn));
        item->setPower(2);
        item->addTag(CTag::Heal);
        actor->addItem(item);
        std::weak_ptr<MonsterItemWorkProbe> itemLifetime = item;
        auto controller = std::make_shared<CMonsterFightController>();
        std::weak_ptr<CMonsterFightController> controllerLifetime = controller;
        auto task = context->spawnTask(countedMonsterItemTurn(controller, actor, opponent, counters));
        controller.reset();
        expect_true(!task.finished() && counters.callbacks == turn,
                    "each item turn must suspend before its one item callback without pumping queued work");
        if (cancel) {
            task.requestStop();
        }
        for (int phase = 0; phase < SNAPSHOT_BUDGET && !task.finished(); ++phase) {
            queuePeak = std::max(queuePeak, loop->getPendingTaskCount() - initialPending);
            loop->runPostedTasks();
            ++snapshots;
        }
        expect_true(task.finished(), "one sequential item chain must finish within eight posted snapshots");
        if (!task.finished()) {
            task.requestStop();
            for (int rescue = 0; rescue < 32 && !task.finished(); ++rescue) {
                loop->runPostedTasks();
            }
        }
        if (!task.finished()) {
            context->shutdown();
            return;
        }
        try {
            const auto used = task.get();
            expect_true(!cancel && used, "an ordinary item turn must report its one completed action");
        } catch (const vstd::task_cancelled &) {
            ++cancellations;
            expect_true(cancel, "only the deliberately cancelled item turn may report cancellation");
        }
        if (cancel) {
            expect_true(actor->hasItem(item), "cancellation before onUse must preserve the unconsumed item");
            actor->removeItem(item);
        } else {
            expect_true(!actor->hasItem(item), "each completed disposable item turn must consume its exact item");
            ++consumptions;
        }
        item.reset();
        expect_true(controllerLifetime.expired() && itemLifetime.expired(),
                    "completed and cancelled native item frames must release their controller and item captures");
        expect_true(loop->getPendingTaskCount() == initialPending && counters.destroyedFrames == turn + 1 &&
                        counters.destroyedItems == turn + 1,
                    "each item turn must drain its continuations and release its frame and item before the next turn");
    }
    expect_true(counters.started == TURNS + 1 && counters.resumed == TURNS && counters.destroyedFrames == TURNS + 1 &&
                    counters.callbacks == TURNS && counters.disposalChecks == TURNS && consumptions == TURNS &&
                    cancellations == 1,
                "32 completed item turns and one cancelled turn must have exact bounded work and cleanup counts");
    // Sequential awaits need one continuation; allow one additional cancellation dispatch, independent of turn count.
    expect_true(queuePeak <= QUEUE_PEAK_BUDGET && snapshots <= (TURNS + 1) * SNAPSHOT_BUDGET,
                "item turn queue growth and continuation snapshots must remain bounded by the fixed workload");
    expect_true(actor->getItems().empty() && fixture.map->getObjects().empty(),
                "item turns must not accumulate inventory or spawn map actors");
    std::cout << "monster item coroutine guard: turns=" << TURNS << " starts=" << counters.started
              << " resumes=" << counters.resumed << " framesDestroyed=" << counters.destroyedFrames
              << " callbacks=" << counters.callbacks << " disposalChecks=" << counters.disposalChecks
              << " consumptions=" << consumptions << " cancellations=" << cancellations << " queuePeak=" << queuePeak
              << " queuePeakBudget=" << QUEUE_PEAK_BUDGET << " snapshots=" << snapshots
              << " snapshotBudget=" << (TURNS + 1) * SNAPSHOT_BUDGET << '\n';
    context->shutdown();
}

void testMonsterRoleCallbackAndStateGrowthAreBounded() {
    auto fixture = make_open_map(2, 1);
    auto actor = make_actor(fixture, "roleActor", Coords(0, 0, 0), "opponent");
    auto opponent = make_actor(fixture, "opponent", Coords(1, 0, 0), "roleActor");
    actor->setNpc(false);
    opponent->setNpc(false);
    auto role = std::make_shared<CCreatureClass>();
    role->setStringProperty("combatRole", "boundedRole");
    actor->setCreatureClass(role);
    auto signature = std::make_shared<CombatActionCountProbe>();
    signature->setGame(fixture.game);
    signature->setName("signature");
    signature->setBoolProperty("enemySignature", true);
    signature->setStringProperty("enemyRole", "boundedRole");
    signature->setStringProperty("enemyRoleTrigger", "opening");
    actor->addAction(signature);
    auto attack = std::make_shared<CombatActionCountProbe>();
    attack->setGame(fixture.game);
    attack->setName("attack");
    attack->setTypeId("Attack");
    actor->addAction(attack);
    for (int i = 0; i < 64; ++i) {
        auto excluded = std::make_shared<CombatActionCountProbe>();
        excluded->setName("excluded" + std::to_string(i));
        excluded->setBoolProperty("enemySignature", true);
        excluded->setStringProperty("enemyRole", "otherRole");
        actor->addAction(excluded);
    }
    const auto actionCount = actor->getInteractions().size();
    auto controller = std::make_shared<CMonsterFightController>();
    constexpr int turns = 200;
    for (int i = 0; i < turns; ++i) {
        expect_true(controller->control(actor, opponent),
                    "bounded role fixture should take exactly one action per turn");
    }
    expect_true(signature->calls == 1 && attack->calls == turns - 1,
                "200 role turns must produce one signature callback and 199 ordinary callbacks");
    expect_true(actor->getInteractions().size() == actionCount && actor->getEffects().empty(),
                "role selection must not accumulate actions or effects across turns");
    expect_true(fixture.map->getObjects().empty(), "combat role selection must not spawn map objects");
}

void testOctobogzPhaseCallbackAndStateGrowthAreBounded() {
    auto fixture = make_open_map(2, 1);
    auto actor = make_actor(fixture, "huntActor", Coords(0, 0, 0), "opponent");
    auto opponent = make_actor(fixture, "opponent", Coords(1, 0, 0), "huntActor");
    actor->setNpc(false);
    opponent->setNpc(false);
    actor->setStringProperty("octobogzCombatRole", "shadow");
    actor->setStringProperty("octobogzCombatPhase", "predator");
    actor->setHp(1);
    actor->setMana(5);
    auto addAction = [actor, &fixture](const std::string &id, int manaCost) {
        auto action = std::make_shared<CombatActionCountProbe>();
        action->setGame(fixture.game);
        action->setName(id);
        action->setTypeId(id);
        action->setManaCost(manaCost);
        actor->addAction(action);
        return action;
    };
    const auto attack = addAction("Attack", 0);
    const auto charge = addAction("octobogzCharge", 0);
    const auto pulse = addAction("octobogzShadowPulse", 5);
    charge->setBoolProperty("enemySignature", true);
    pulse->setBoolProperty("enemySignature", true);
    const auto actionCount = actor->getInteractions().size();
    auto controller = std::make_shared<CMonsterFightController>();
    constexpr int turns = 200;
    for (int i = 0; i < turns; ++i) {
        expect_true(controller->control(actor, opponent), "hunt phases must take one bounded action per turn");
    }
    expect_true(charge->calls == 1 && pulse->calls == 1 && attack->calls == turns - 2,
                "200 hunt turns must produce one warning, one paid pulse, and 198 attacks");
    expect_true(actor->getMana() == 0 && actor->getStringProperty("octobogzCombatPhase") == "spent",
                "bounded hunt phase must consume five mana once");
    expect_true(actor->getInteractions().size() == actionCount && actor->getEffects().empty() &&
                    fixture.map->getObjects().empty(),
                "hunt phase selection must not accumulate actions, effects, or map objects");
}

class EffectTickBudgetProbe : public CEffect {
  public:
    EffectTickBudgetProbe(int index, std::vector<int> &order) : index(index), order(order) {}

    void onEffect() override {
        ++callbacks;
        order.push_back(index);
    }

    int callbacks = 0;

  private:
    int index;
    std::vector<int> &order;
};

void testEffectTickCallbacksAndExpiryAreBounded() {
    constexpr int EFFECTS = 8;
    constexpr int TICKS = 4;
    auto fixture = make_open_map(1, 1);
    auto actor = make_actor(fixture, "unitEffectTickActor", Coords(0, 0, 0), "");
    const auto turn = fixture.map->getTurn();
    std::vector<int> order;
    order.reserve(EFFECTS * TICKS);
    std::vector<std::shared_ptr<EffectTickBudgetProbe>> probes;
    for (int index = EFFECTS - 1; index >= 0; --index) {
        auto effect = std::make_shared<EffectTickBudgetProbe>(index, order);
        effect->setGame(fixture.game);
        effect->setTypeId("unitEffectTick" + std::to_string(index));
        effect->setName("unitEffectTick" + std::to_string(index));
        effect->setDuration(TICKS);
        effect->setCaster(actor);
        effect->setVictim(actor);
        if (index % 2 == 0) {
            effect->addTag(CTag::Buff);
        }
        actor->addEffect(effect);
        probes.push_back(effect);
    }
    const std::vector<int> hurtOrder{0, 2, 4, 6, 1, 3, 5, 7};
    const std::vector<int> fullOrder{1, 3, 5, 7, 0, 2, 4, 6};
    for (int pass = 0; pass < TICKS; ++pass) {
        actor->setHp(actor->getHpMax() - (pass < 2 ? 0 : 1));
        const auto hpBefore = actor->getHp();
        const auto &expectedPass = pass < 2 ? fullOrder : hurtOrder;
        CFightHandler::applyEffects(actor);
        expect_true(order.size() == static_cast<std::size_t>((pass + 1) * EFFECTS),
                    "each effect pass must invoke each live effect exactly once");
        expect_true(order.size() == static_cast<std::size_t>((pass + 1) * EFFECTS) &&
                        std::equal(expectedPass.begin(), expectedPass.end(), order.begin() + pass * EFFECTS),
                    "each effect pass must follow its initial-health tier and canonical identity order");
        expect_true(actor->getHp() == hpBefore, "nonlethal order probes must not change actor health");
    }
    CFightHandler::applyEffects(actor);
    CFightHandler::applyEffects(actor);
    expect_true(actor->getEffects().empty() && order.size() == EFFECTS * TICKS,
                "expiry and a subsequent empty pass must not add callbacks or retain effects");
    for (const auto &effect : probes) {
        expect_true(effect->callbacks == TICKS && effect->getTimeLeft() == 0,
                    "each fixed-duration effect must receive exactly its four scheduled callbacks");
        effect->setCaster(nullptr);
        effect->setVictim(nullptr);
    }
    expect_true(fixture.map->getTurn() == turn && fixture.map->getObjects().empty(),
                "effect tick ordering must not advance map turns or accumulate map objects");
    std::cout << "effect tick guard: effects=" << EFFECTS << " ticks=" << TICKS << " callbacks=" << order.size()
              << " callbackBudget=" << EFFECTS * TICKS << "\n";
}

class DefeatOwnershipBudgetController : public CFightController {
  public:
    int starts = 0;
    int actions = 0;
    int ends = 0;
    void start(std::shared_ptr<CCreature>, std::shared_ptr<CCreature>) override { ++starts; }
    bool control(std::shared_ptr<CCreature>, std::shared_ptr<CCreature>) override {
        ++actions;
        return false;
    }
    bool isCancelled(std::shared_ptr<CCreature>, std::shared_ptr<CCreature>) override { return true; }
    void end(std::shared_ptr<CCreature>, std::shared_ptr<CCreature>) override { ++ends; }
};

void testDefeatResolutionRejectionsAndParticipantClaimsAreBounded() {
    constexpr int RECOVERIES = 4;
    constexpr int OWNED_ITEMS_PER_RECOVERY = 32;
    constexpr int DUPLICATES_PER_RECOVERY = 32;
    constexpr int OVERLAPS_PER_RECOVERY = 32;
    auto fixture = make_open_map(5, 1);
    auto context = fixture.game->getContext();
    auto loop = vstd::event_loop<>::instance();
    fixture.map->setBoolProperty("plugin_cityFixedLoot", true);
    auto winner = make_actor(fixture, "boundedDefeatWinner", Coords(0, 0, 0), "");
    auto loser = make_actor(fixture, "boundedDefeatLoser", Coords(1, 0, 0), "");
    auto opponent = make_actor(fixture, "boundedDefeatOpponent", Coords(2, 0, 0), "");
    auto independent = make_actor(fixture, "boundedIndependentActor", Coords(3, 0, 0), "");
    auto independentOpponent = make_actor(fixture, "boundedIndependentOpponent", Coords(4, 0, 0), "");
    for (const auto &actor : {winner, loser, opponent, independent, independentOpponent}) {
        fixture.map->addObject(actor);
    }
    auto blockedController = std::make_shared<DefeatOwnershipBudgetController>();
    auto independentController = std::make_shared<DefeatOwnershipBudgetController>();
    winner->setFightController(blockedController);
    opponent->setFightController(std::make_shared<DefeatOwnershipBudgetController>());
    independent->setFightController(independentController);
    independentOpponent->setFightController(std::make_shared<DefeatOwnershipBudgetController>());
    CTypes::register_type_metadata<NotificationCountProbe, CGameObject>();
    auto observer = std::make_shared<NotificationCountProbe>();
    observer->setGame(fixture.game);
    winner->connect("inventoryChanged", observer, "onInventoryChanged");
    bool released = false;
    int destructions = 0;
    fixture.map->getEventHandler()->registerTrigger(std::make_shared<CCustomTrigger>(
        loser->getName(), "onDestroy", [&released, &destructions, loop](auto, auto) -> vstd::task<void> {
            ++destructions;
            co_await vstd::until(loop, [&released] { return released; });
        }));
    const auto pump = [&](const auto &ready) {
        const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(2);
        while (!ready() && std::chrono::steady_clock::now() < deadline) {
            loop->runReady();
            game_async::waitForProgress();
        }
        return ready();
    };
    const auto turn = fixture.map->getTurn();
    int duplicateRejections = 0;
    int rejected = 0;
    for (int recovery = 0; recovery < RECOVERIES; ++recovery) {
        if (recovery != 0) {
            fixture.map->addObject(loser);
        }
        std::set<std::shared_ptr<CItem>> owned;
        for (int index = 0; index < OWNED_ITEMS_PER_RECOVERY; ++index) {
            auto item = std::make_shared<CItem>();
            item->setGame(fixture.game);
            item->setName("boundedOwnedLoot" + std::to_string(recovery) + "_" + std::to_string(index));
            loser->addItem(item);
            owned.insert(item);
        }
        loser->setHp(0);
        released = false;
        auto owner = context->spawnTask(CFightHandler::defeatedCreatureAsync(winner, loser));
        expect_true(pump([&] { return destructions == recovery + 1 || owner.finished(); }) && !owner.finished(),
                    "the bounded defeat owner must suspend in the real removal path");
        loop->runReady();
        expect_true(winner->getItems().size() == (recovery + 1) * OWNED_ITEMS_PER_RECOVERY &&
                        observer->inventory_changed_calls == (recovery + 1) * OWNED_ITEMS_PER_RECOVERY,
                    "the sole worker must grant exactly 32 identities and inventory callbacks before removal");
        for (const auto &item : owned) {
            expect_true(winner->hasInInventory(item), "bounded settlement must retain each exact owned item");
        }
        const auto experience = winner->getExp();
        const auto hp = winner->getHp();
        const auto mana = winner->getMana();
        const auto level = winner->getLevel();
        for (int duplicate = 0; duplicate < DUPLICATES_PER_RECOVERY; ++duplicate) {
            auto attempt = context->spawnTask(CFightHandler::defeatedCreatureAsync(winner, loser));
            bool rejectedDuplicate = false;
            if (attempt.finished()) {
                try {
                    attempt.get();
                } catch (const std::logic_error &) {
                    rejectedDuplicate = true;
                }
            }
            expect_true(rejectedDuplicate && !owner.finished() && !fixture.map->tryBeginSaveSnapshot(),
                        "a duplicate must reject without displacing the inline recovery or its lease");
            duplicateRejections += rejectedDuplicate;
        }
        for (int overlap = 0; overlap < OVERLAPS_PER_RECOVERY; ++overlap) {
            auto attempt = context->spawnTask(CFightHandler::fightManyResultAsync(winner, {opponent}));
            expect_true(attempt.finished() && attempt.get().outcome == CFightOutcome::Cancelled,
                        "an overlap must reject before starting any shared participant controller");
            ++rejected;
        }
        expect_true(blockedController->starts == 0 && blockedController->actions == 0 && blockedController->ends == 0,
                    "128 rejected overlaps have a deterministic zero controller-work budget");
        const auto disjoint = CFightHandler::fightManyResult(independent, {independentOpponent});
        expect_true(disjoint.outcome == CFightOutcome::Cancelled && independentController->starts == recovery + 1 &&
                        independentController->actions == recovery + 1 && independentController->ends == recovery + 1,
                    "participant ownership must allow bounded independent encounters during suspended recovery");
        expect_true(winner->getItems().size() == (recovery + 1) * OWNED_ITEMS_PER_RECOVERY &&
                        observer->inventory_changed_calls == (recovery + 1) * OWNED_ITEMS_PER_RECOVERY,
                    "rejected duplicate and overlap calls must not repeat any owned grant or callback");
        released = true;
        expect_true(pump([&] { return owner.finished(); }), "the sole owner must drain its completed recovery");
        if (owner.finished()) {
            owner.get();
        }
        expect_true(destructions == recovery + 1 && winner->getExp() == experience && winner->getHp() == hp &&
                        winner->getMana() == mana && winner->getLevel() == level && opponent->getHp() == 100 &&
                        fixture.map->getObjects().size() == 4 && fixture.map->getTurn() == turn &&
                        fixture.map->tryBeginSaveSnapshot().has_value(),
                    "duplicate admission must add no rewards, recovery callbacks, actor state, objects or turns");
    }
    const auto reopened = CFightHandler::fightManyResult(winner, {opponent});
    expect_true(duplicateRejections == RECOVERIES * DUPLICATES_PER_RECOVERY &&
                    rejected == RECOVERIES * OVERLAPS_PER_RECOVERY && reopened.outcome == CFightOutcome::Cancelled &&
                    blockedController->starts == 1 && blockedController->actions == 1 && blockedController->ends == 1,
                "the last owner must release participant admission for a later ordinary encounter");
    std::cout << "defeat ownership guard: recoveries=" << destructions << " budget=" << RECOVERIES
              << " duplicateRejections=" << duplicateRejections
              << " duplicateBudget=" << RECOVERIES * DUPLICATES_PER_RECOVERY << " overlaps=" << rejected
              << " overlapBudget=" << RECOVERIES * OVERLAPS_PER_RECOVERY
              << " ownedLootBudget=" << RECOVERIES * OWNED_ITEMS_PER_RECOVERY
              << " grantCallbackBudget=" << RECOVERIES * OWNED_ITEMS_PER_RECOVERY
              << " rejectedControllerWork=0 disjoint=" << independentController->actions
              << " disjointBudget=" << RECOVERIES << " actors=" << fixture.map->getObjects().size() << "\n";
    winner->disconnect("inventoryChanged", observer, "onInventoryChanged");
    context->shutdown();
}

class MapBindingEpochBudgetProbe : public CGameObject {
    V_META(MapBindingEpochBudgetProbe, CGameObject, V_METHOD(MapBindingEpochBudgetProbe, onBindingChanged, void))

  public:
    int callbacks = 0;
    void onBindingChanged() { ++callbacks; }
};

void testMapBindingEpochQueriesAndPublicationsAreBounded() {
    constexpr int CYCLES = 128;
    constexpr int READS_PER_CYCLE = 4;
    CTypes::register_type_metadata<MapBindingEpochBudgetProbe, CGameObject>();
    auto game = std::make_shared<CGame>();
    auto first = std::make_shared<CMap>();
    auto second = std::make_shared<CMap>();
    first->setGame(game);
    second->setGame(game);
    game->setMap(first);
    auto context = game->getContext();
    const auto generation = context->getTransitionGeneration();
    auto probe = std::make_shared<MapBindingEpochBudgetProbe>();
    probe->setGame(game);
    game->connect("mapBindingChanged", probe, "onBindingChanged");
    auto loop = vstd::event_loop<>::instance();
    const auto pending = loop->getPendingTaskCount();
    const auto delayed = loop->getDelayedTaskCount();
    const auto initial = game->getMapBindingEpoch();
    int reads = 0;
    for (int cycle = 0; cycle < CYCLES; ++cycle) {
        for (int read = 0; read < READS_PER_CYCLE; ++read) {
            expect_true(game->getMapBindingEpoch() == initial + 2 * cycle,
                        "read-only epoch queries must not publish another map");
            ++reads;
        }
        game->setMap(first);
        game->setMap(second);
        game->setMap(second);
        game->setMap(first);
    }
    expect_true(
        reads == CYCLES * READS_PER_CYCLE && probe->callbacks == 2 * CYCLES &&
            game->getMapBindingEpoch() == initial + 2 * CYCLES && game->getMap() == first &&
            context->isTransitionGenerationCurrent(generation) && loop->getPendingTaskCount() == pending &&
            loop->getDelayedTaskCount() == delayed && first->getObjects().empty() && second->getObjects().empty(),
        "fixed epoch queries and publications must retain exact callback, queue, generation and object budgets");
    std::cout << "map binding epoch guard: cycles=" << CYCLES << " reads=" << reads
              << " publications=" << game->getMapBindingEpoch() - initial << " callbacks=" << probe->callbacks
              << " budget-publications=" << 2 * CYCLES << " budget-callbacks=" << 2 * CYCLES << '\n';
    game->disconnect("mapBindingChanged", probe, "onBindingChanged");
    context->shutdown();
}

void testAssignedPlayerQueriesAreMutationAndCallbackBounded() {
    constexpr int READS_PER_PHASE = 256;
    CTypes::register_type<CPlayerController>();
    CTypes::register_type<CPlayerFightController>();
    auto fixture = make_open_map(2, 1);
    auto movement_constructions = std::make_shared<int>(0);
    auto fight_constructions = std::make_shared<int>(0);
    fixture.game->getObjectHandler()->registerType("CPlayerController", [movement_constructions] {
        ++*movement_constructions;
        return std::make_shared<CPlayerController>();
    });
    fixture.game->getObjectHandler()->registerType("CPlayerFightController", [fight_constructions] {
        ++*fight_constructions;
        return std::make_shared<CPlayerFightController>();
    });
    auto player = std::make_shared<CPlayer>();
    player->setGame(fixture.game);
    player->setName("player");
    player->setBaseStats(make_actor_stats());
    player->setLevel(1);
    player->setHp(1);
    auto movement = std::make_shared<CController>();
    auto fight = std::make_shared<CFightController>();
    player->setController(movement);
    player->setFightController(fight);
    fixture.map->addObject(player);
    auto observer = std::make_shared<NotificationCountProbe>();
    observer->setGame(fixture.game);
    fixture.map->connect("propertyChanged", observer, "onPropertyChanged");
    fixture.map->connect("propertiesChanged", observer, "onPropertiesChanged");
    auto loop = vstd::event_loop<>::instance();
    int reads = 0;
    const CMap &observed = *fixture.map;
    for (const bool assigned : {false, true}) {
        if (assigned) {
            fixture.map->attachPlayer(player, Coords(0, 0, 0));
        }
        const auto current_movement = player->getController();
        const auto current_fight = player->getFightController();
        expect_true(*movement_constructions == (assigned ? 1 : 0) && *fight_constructions == (assigned ? 1 : 0),
                    "only actual attachment must construct each session-owned player controller once");
        if (assigned) {
            expect_true(std::dynamic_pointer_cast<CPlayerController>(current_movement) != nullptr &&
                            std::dynamic_pointer_cast<CPlayerFightController>(current_fight) != nullptr,
                        "the assigned query phase requires actual native player controllers, not null fallbacks");
        }
        const auto revision = fixture.map->getNavigationRevision();
        const auto turn = fixture.map->getTurn();
        const auto objects = fixture.map->getObjects();
        const auto triggers = fixture.map->getEventHandler()->getTriggers();
        const auto pending = loop->getPendingTaskCount();
        const auto delayed = loop->getDelayedTaskCount();
        const auto callbacks = observer->property_changed_calls + observer->properties_changed_calls;
        const auto movement_constructions_before = *movement_constructions;
        const auto fight_constructions_before = *fight_constructions;
        for (int read = 0; read < READS_PER_PHASE; ++read) {
            expect_true(observed.getAssignedPlayer() == (assigned ? player : nullptr),
                        "fixed queries must expose assignment without adopting the registered actor");
            ++reads;
        }
        const auto after_objects = fixture.map->getObjects();
        const auto after_triggers = fixture.map->getEventHandler()->getTriggers();
        const auto after_revision = fixture.map->getNavigationRevision();
        const auto after_turn = fixture.map->getTurn();
        const auto after_movement = player->getController();
        const auto after_fight = player->getFightController();
        const auto after_pending = loop->getPendingTaskCount();
        const auto after_delayed = loop->getDelayedTaskCount();
        const auto after_callbacks = observer->property_changed_calls + observer->properties_changed_calls;
        std::cout << "assigned player query phase: assigned=" << assigned << " reads=" << READS_PER_PHASE
                  << " objects=" << objects.size() << '/' << after_objects.size()
                  << " same-objects=" << (after_objects == objects) << " triggers=" << triggers.size() << '/'
                  << after_triggers.size() << " same-triggers=" << (after_triggers == triggers)
                  << " revision=" << revision << '/' << after_revision << " turn=" << turn << '/' << after_turn
                  << " same-movement=" << (after_movement == current_movement)
                  << " same-fight=" << (after_fight == current_fight) << " pending=" << pending << '/' << after_pending
                  << " delayed=" << delayed << '/' << after_delayed << " callbacks=" << callbacks << '/'
                  << after_callbacks << " movement-constructions=" << movement_constructions_before << '/'
                  << *movement_constructions << " fight-constructions=" << fight_constructions_before << '/'
                  << *fight_constructions << '\n';
        expect_true(fixture.map->getObjects() == objects && fixture.map->getEventHandler()->getTriggers() == triggers &&
                        fixture.map->getNavigationRevision() == revision && fixture.map->getTurn() == turn &&
                        player->getController() == current_movement && player->getFightController() == current_fight &&
                        loop->getPendingTaskCount() == pending && loop->getDelayedTaskCount() == delayed &&
                        observer->property_changed_calls + observer->properties_changed_calls == callbacks,
                    "256 queries per phase must add zero registry/controller/hook/turn/queue/callback work");
        expect_true(*movement_constructions == movement_constructions_before &&
                        *fight_constructions == fight_constructions_before,
                    "assigned-player queries must add zero session controller constructions");
        if (!assigned) {
            expect_true(current_movement == movement && current_fight == fight,
                        "unassigned observation must preserve even non-player controller identities");
        }
    }
    expect_true(reads == 2 * READS_PER_PHASE, "the assigned-player query guard must perform exactly 512 reads");
    std::cout << "assigned player query guard: reads=" << reads << " phases=2 budget-reads=" << 2 * READS_PER_PHASE
              << " budget-registry/controller/hook/turn/queue/callback-deltas=0; observations above\n";
    fixture.map->disconnect("propertyChanged", observer, "onPropertyChanged");
    fixture.map->disconnect("propertiesChanged", observer, "onPropertiesChanged");
    fixture.game->getContext()->shutdown();
}

void testScopedTextureDecodesFollowOnlyEffectiveMapChanges() {
    constexpr int FRAMES = 128;
    SDL_SetHintWithPriority(SDL_HINT_VIDEO_DRIVER, "dummy", SDL_HINT_OVERRIDE);
    SDL_SetHintWithPriority(SDL_HINT_RENDER_DRIVER, "software", SDL_HINT_OVERRIDE);
    const auto game = std::make_shared<CGame>();
    const auto gui = std::make_shared<CGui>();
    gui->setGame(game);
    if (!isSoftwareRenderer(gui->getRenderer())) {
        expect_true(false, "texture reuse requires the isolated software renderer");
        return;
    }
    const auto provider = game->getResourcesProvider();
    const auto root = provider->getPath("images/tiles");
    const auto cache = gui->getTextureCache();
    const auto global = cache->getTexture("images/tiles/grass");
    expect_true(global && !root.empty(), "the texture guard requires the shipped grass PNG");
    int stableFrames = 0;
    for (const auto &scope : {"first", "second"}) {
        provider->addScopedRoot(scope, root);
        provider->setActiveScope(scope);
        const auto local = cache->getTexture("grass");
        for (int frame = 0; frame < FRAMES; ++frame) {
            provider->setActiveScope(scope);
            if (local && cache->getTexture("grass.png") == local && cache->getTexture("images/tiles/grass") == global) {
                ++stableFrames;
            }
        }
    }
    const auto loads = cache->getTextureLoadCountForTesting();
    std::cout << "map texture reuse frames=" << stableFrames << " decodes=" << loads << " budget=3\n";
    expect_true(stableFrames == 2 * FRAMES && loads == 3,
                "one global texture and two independent map visits must decode exactly three PNGs");
}

void testEmptyTextMetricsKeepZeroTextureWork() {
    constexpr int EMPTY_REQUESTS = 1024;
    SDL_SetHintWithPriority(SDL_HINT_VIDEO_DRIVER, "dummy", SDL_HINT_OVERRIDE);
    SDL_SetHintWithPriority(SDL_HINT_RENDER_DRIVER, "software", SDL_HINT_OVERRIDE);
    if ((SDL_WasInit(SDL_INIT_VIDEO) & SDL_INIT_VIDEO) == 0)
        expect_true(SDL_Init(SDL_INIT_VIDEO), "empty text guard must initialize isolated SDL video");
    const auto driver = SDL_GetCurrentVideoDriver();
    const bool isolated = driver && std::string(driver) == "dummy";
    expect_true(isolated, "empty text guard must use the dummy video driver");
    if (!isolated)
        return;
    auto gui = std::make_shared<CGui>();
    auto renderer = gui->getRenderer();
    const bool software = isSoftwareRenderer(renderer);
    expect_true(software, "empty text guard needs a real software renderer");
    if (!software)
        return;
    auto manager = std::make_shared<CTextManager>(gui);
    const std::string sentinel = "empty text work sentinel";
    const auto sentinelSize = manager->getTextureSize(sentinel);
    const bool fontReady = sentinelSize.first > 0 && sentinelSize.second > 0 && manager->getTextureLoadCount() == 1 &&
                           manager->getCachedFontCount() > 0;
    expect_true(fontReady, "empty text guard must first rasterize a real nonempty font texture");
    if (!fontReady)
        return;
    const auto loads = manager->getTextureLoadCount();
    const auto entries = manager->getCachedTextureCount();
    const auto fonts = manager->getCachedFontCount();
    const auto copies = gui->getRenderContext().getStats().attemptedCopies;
    const char *const roles[] = {"body", "title", "heading", "dialogue", "small"};
    int nonzeroSizes = 0;
    SDL_ClearError();
    for (int index = 0; index < EMPTY_REQUESTS; ++index) {
        if (manager->measureText("", index, roles[index % 5]) != std::make_pair(0, 0))
            ++nonzeroSizes;
    }
    const auto emptyLoads = manager->getTextureLoadCount() - loads;
    const std::string error = SDL_GetError();
    std::cout << "empty text work guard: requests=" << EMPTY_REQUESTS << " texture-loads=" << emptyLoads
              << " texture-load-budget=0 cache-before=" << entries
              << " cache-after=" << manager->getCachedTextureCount() << " font-before=" << fonts
              << " font-after=" << manager->getCachedFontCount()
              << " copy-delta=" << gui->getRenderContext().getStats().attemptedCopies - copies
              << " copy-budget=0 sdl-error=[" << error << "]\n";
    expect_true(nonzeroSizes == 0, "1024 distinct empty metric keys must all retain zero native dimensions");
    expect_true(emptyLoads == 0 && manager->getCachedTextureCount() == entries &&
                    manager->getCachedFontCount() == fonts,
                "1024 empty requests must add zero texture loads, cache entries, evictions or font entries");
    expect_true(gui->getRenderContext().getStats().attemptedCopies == copies && error.empty(),
                "1024 empty requests must add zero render copies or SDL errors");
    expect_true(manager->getTextureSize(sentinel) == sentinelSize && manager->getTextureLoadCount() == loads,
                "fixed empty workload must preserve the existing nonempty texture and its cache hit");
}

void testMinimapTerrainCacheBuildsOnlyOnRelevantChanges() {
    constexpr int CACHED_FRAMES = 32;
    SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");
    auto fixture = make_open_map(8, 8);
    auto gui = std::make_shared<CGui>();
    gui->setGame(fixture.game);
    fixture.game->setGui(gui);
    auto player = std::make_shared<CPlayer>();
    player->setGame(fixture.game);
    player->setBaseStats(make_actor_stats());
    fixture.map->setPlayer(player);
    auto minimap = std::make_shared<CMinimapGraphicsObject>();
    gui->addChild(minimap);
    const auto rect = CUtil::rect(0, 0, 128, 128);

    for (int frame = 0; frame < CACHED_FRAMES; ++frame) {
        minimap->renderObject(gui, rect, 0);
    }
    expect_true(minimap->getTerrainTextureBuildCount() == 1, "unchanged minimap frames must build one terrain texture");
    expect_true(gui->getRenderContext().getStats().successfulCopies == CACHED_FRAMES,
                "each cached minimap frame must copy its valid terrain texture");

    player->moveTo(3, 4, 0);
    minimap->renderObject(gui, rect, 0);
    expect_true(minimap->getTerrainTextureBuildCount() == 1, "moving a player marker must reuse the terrain texture");
    fixture.map->getTile(Coords(4, 4, 0))->setTileType("grass");
    minimap->renderObject(gui, rect, 0);
    expect_true(minimap->getTerrainTextureBuildCount() == 2, "changing terrain must rebuild the minimap texture once");
    const auto resized = CUtil::rect(0, 0, 129, 128);
    minimap->renderObject(gui, resized, 0);
    expect_true(minimap->getTerrainTextureBuildCount() == 3,
                "changing minimap dimensions must rebuild its texture once");
    expect_true(gui->getRenderContext().getStats().successfulCopies == CACHED_FRAMES + 3,
                "marker, terrain, and size changes must retain valid rendering");

    auto replacement = std::make_shared<CGui>();
    replacement->setGame(fixture.game);
    gui->removeChild(minimap);
    replacement->addChild(minimap);
    minimap->renderObject(replacement, resized, 0);
    expect_true(minimap->getTerrainTextureBuildCount() == 4, "changing a live GUI owner must rebuild the texture once");
    expect_true(replacement->getRenderContext().getStats().successfulCopies == 1,
                "the replacement GUI must receive its own valid terrain texture");
    std::cout << "minimap terrain cache guard: cells=64 frames=" << CACHED_FRAMES + 4
              << " builds=" << minimap->getTerrainTextureBuildCount() << " budget=4\n";
}

class EquipmentTailWorkItem : public CItem {
  public:
    int metadataCalls = 0;
    int equipCalls = 0;
    int unequipCalls = 0;
    std::shared_ptr<vstd::meta> meta() override {
        ++metadataCalls;
        return CItem::meta();
    }
    void onEquip(std::shared_ptr<CGameEvent>) override { ++equipCalls; }
    void onUnequip(std::shared_ptr<CGameEvent>) override { ++unequipCalls; }
};

void testEquipmentTailChecksKeepFixedWork() {
    constexpr int PHASES = 2;
    constexpr int PASSES = 64;
    auto fixture = make_open_map(1, 1);
    auto context = fixture.game->getContext();
    auto objects = fixture.game->getObjectHandler();
    auto slots = std::make_shared<CSlotConfig>();
    auto slot = std::make_shared<CSlot>();
    slot->setTypes({"CItem"});
    slots->setConfiguration({{"0", slot}});
    int factories = 0;
    objects->registerType("UnitBoundedEquipmentSlots", [&] {
        ++factories;
        return slots;
    });
    objects->registerConfig("slotConfiguration", std::make_shared<json>(json{{"class", "UnitBoundedEquipmentSlots"}}));
    auto actor = make_actor(fixture, "boundedEquipmentActor", Coords(0, 0, 0), "");
    auto controller = std::make_shared<CController>();
    controller->setGame(fixture.game);
    actor->setController(controller);
    add_object(fixture, actor);
    expect_true(fixture.map->getObjectByName(actor->getName()) == actor && factories == 0,
                "the cold equipment fixture must register its actor without warming the slot service");
    auto item = std::make_shared<EquipmentTailWorkItem>();
    item->setGame(fixture.game);
    item->setName("boundedEquipmentItem");
    actor->addItem(item);
    int callbacks = 0;
    fixture.map->getEventHandler()->registerTrigger(
        std::make_shared<CCustomTrigger>(item->getName(), "onEquip", [&](auto, auto) { ++callbacks; }));
    const auto turn = fixture.map->getTurn();
    const auto registry = fixture.map->getObjects();
    const auto assigned = fixture.map->getAssignedPlayer();
    const auto epoch = fixture.game->getMapBindingEpoch();
    const auto generation = context->captureTransitionGeneration();
    for (int phase = 0; phase < PHASES; ++phase) {
        const auto metadata = item->metadataCalls;
        const auto equip = item->equipCalls;
        const auto unequip = item->unequipCalls;
        const auto triggers = callbacks;
        for (int pass = 0; pass < PASSES; ++pass) {
            expect_true(fixture.game->getSlotConfiguration() == slots && slots->canFit("0", item) &&
                            slots->getFittingSlots(item) == std::set<std::string>{"0"},
                        "the fixed one-slot workload must use the actual cold-then-warm native service");
            actor->equipItem("0", item);
            actor->equipItem("0", nullptr);
        }
        expect_true(item->metadataCalls - metadata == PASSES * 3 && item->equipCalls - equip == PASSES &&
                        item->unequipCalls - unequip == PASSES && callbacks - triggers == PASSES,
                    "each pass must perform three metadata reads, one equip, one unequip and one matching trigger");
        expect_true(
            factories == 1 && actor->getItems() == std::set<std::shared_ptr<CItem>>{item} &&
                actor->getEquipped().empty() && actor->getController() == controller &&
                fixture.map->getObjects() == registry && fixture.map->getAssignedPlayer() == assigned &&
                fixture.map->getTurn() == turn && fixture.game->getMapBindingEpoch() == epoch &&
                context->isTransitionGenerationCurrent(generation),
            "cold/warm equipment work must retain exact ownership and add no registry/controller/map-turn work");
    }
    std::cout << "equipment continuation guard: phases=" << PHASES << " passes=" << PASSES
              << " metadata=" << item->metadataCalls << " budget=" << PHASES * PASSES * 3
              << " equip=" << item->equipCalls << " unequip=" << item->unequipCalls << " triggers=" << callbacks
              << " factories=" << factories << "\n";
    context->shutdown();
}
void testMapTileTraversalProbeCountsActualSnapshotsAndVisits() {
    constexpr int WIDTH = 4;
    constexpr int HEIGHT = 3;
    constexpr std::size_t TILES = WIDTH * HEIGHT;
    auto fixture = make_open_map(WIDTH, HEIGHT);
    const auto revision = fixture.map->getNavigationRevision();
    const auto turn = fixture.map->getTurn();
    const auto epoch = fixture.game->getMapBindingEpoch();
    performance_guard::resetMapTileTraversalProbe();
    performance_guard::disableMapTileTraversalProbe();
    const auto disabled_snapshot = fixture.map->getTiles();
    std::set<std::shared_ptr<CTile>> disabled_visits;
    fixture.map->forTiles([&](auto tile) { disabled_visits.insert(tile); });
    const auto disabled = performance_guard::mapTileTraversalWork();
    expect_true(disabled_snapshot.size() == TILES && disabled_visits == disabled_snapshot && disabled.snapshots == 0 &&
                    disabled.snapshotReferences == 0 && disabled.directVisits == 0,
                "disabled tile probes preserve the real snapshot and traversal without recording work");

    performance_guard::resetMapTileTraversalProbe();
    const auto snapshot = fixture.map->getTiles();
    const auto repeated = fixture.map->getTiles();
    std::set<std::shared_ptr<CTile>> visits;
    fixture.map->forTiles([&](auto tile) { visits.insert(tile); });
    int filtered_visits = 0;
    fixture.map->forTiles([&](auto) { ++filtered_visits; }, [](auto tile) { return tile->getCoords().x == 0; });
    const auto enabled = performance_guard::mapTileTraversalWork();
    performance_guard::disableMapTileTraversalProbe();
    expect_true(snapshot == disabled_snapshot && repeated == snapshot && visits == snapshot &&
                    filtered_visits == HEIGHT && enabled.snapshots == 2 && enabled.snapshotReferences == TILES * 2 &&
                    enabled.directVisits == TILES + HEIGHT,
                "enabled probes count actual snapshot references and accepted direct callback visits exactly");

    fixture.map->getTiles();
    fixture.map->forTiles([](auto) {});
    const auto stopped = performance_guard::mapTileTraversalWork();
    expect_true(stopped.snapshots == enabled.snapshots && stopped.snapshotReferences == enabled.snapshotReferences &&
                    stopped.directVisits == enabled.directVisits,
                "disabled probes stop recording subsequent real tile work");
    performance_guard::resetMapTileTraversalProbe();
    const auto reset = performance_guard::mapTileTraversalWork();
    auto empty_map = std::make_shared<CMap>();
    const auto empty_snapshot = empty_map->getTiles();
    empty_map->forTiles([](auto) {});
    const auto empty = performance_guard::mapTileTraversalWork();
    performance_guard::disableMapTileTraversalProbe();
    expect_true(reset.snapshots == 0 && reset.snapshotReferences == 0 && reset.directVisits == 0 &&
                    empty_snapshot.empty() && empty.snapshots == 1 && empty.snapshotReferences == 0 &&
                    empty.directVisits == 0,
                "reset clears previous work and even an empty snapshot counts as a real request");
    expect_true(fixture.map->getNavigationRevision() == revision && fixture.map->getTurn() == turn &&
                    fixture.game->getMapBindingEpoch() == epoch,
                "tile instrumentation adds no navigation, turn or map-binding publication");
    std::cout << "tile traversal probe guard: tiles=" << TILES << " snapshots=" << enabled.snapshots
              << " references=" << enabled.snapshotReferences << " directVisits=" << enabled.directVisits << "\n";
    fixture.game->getContext()->shutdown();
}

void testTriggerDispatchWorkIsBounded() {
    constexpr int emissions = 1024;
    constexpr int matches = 4;
    constexpr int registered = 32;
    int delivered = 0;
    int unrelated = 0;
    auto handler = std::make_shared<CEventHandler>();
    auto object = std::make_shared<CMapObject>();
    object->setName("dispatchGuard");
    const auto event = std::make_shared<CGameEvent>(CGameEvent::CType::onTurn);
    for (int i = 0; i < registered; ++i) {
        const bool selected = i < matches;
        auto trigger = std::make_shared<CCustomTrigger>(selected ? object->getName() : "other" + std::to_string(i),
                                                        event->getType(), [&, selected](auto, auto) {
                                                            if (selected) {
                                                                ++delivered;
                                                            } else {
                                                                ++unrelated;
                                                            }
                                                        });
        trigger->setName("dispatchGuardTrigger" + std::to_string(i));
        handler->registerTrigger(trigger);
    }
    for (int i = 0; i < emissions; ++i) {
        handler->gameEvent(object, event);
    }
    expect_true(handler->getTriggers().size() == registered && delivered == emissions * matches && unrelated == 0,
                "every emission must visit each matching listener exactly once without growing the trigger registry");
    std::cout << "Trigger dispatch guard emissions=" << emissions << " delivered=" << delivered
              << " unrelated=" << unrelated << '\n';
}

void testNativeCombatFactWorkRemainsIndexedAndBounded() {
    auto fixture = make_open_map(8, 8);
    auto attacker = make_actor(fixture, "unitFactAttacker", Coords(0, 0, 0), "");
    auto victim = make_actor(fixture, "unitFactVictim", Coords(1, 0, 0), "");
    add_object(fixture, attacker);
    add_object(fixture, victim);
    auto action = std::make_shared<CInteraction>();
    action->setGame(fixture.game);
    constexpr int PASSES = 128;
    constexpr int LISTENERS = 8;
    int matching = 0;
    int unrelated = 0;
    for (int i = 0; i < LISTENERS; ++i) {
        for (const auto &kind : {"onCombatAttempt", "onCombatRoll", "onCombatPacket"}) {
            auto trigger = std::make_shared<CCustomTrigger>(victim->getName(), kind, [&](auto, auto) { ++matching; });
            trigger->setName(std::string("nativeFactGuard_") + kind + "_" + std::to_string(i));
            fixture.map->getEventHandler()->registerTrigger(trigger);
        }
    }
    // Unrelated listeners cannot turn the producer into a whole-map broadcast.
    for (int i = 0; i < 1024; ++i) {
        fixture.map->getEventHandler()->registerTrigger(std::make_shared<CCustomTrigger>(
            "otherActor" + std::to_string(i), "onCombatPacket", [&](auto, auto) { ++unrelated; }));
    }
    int registered = 0;
    for (const auto &trigger : fixture.map->getEventHandler()->getTriggers()) {
        if (trigger->getObject() == victim->getName() &&
            (trigger->getEvent() == "onCombatAttempt" || trigger->getEvent() == "onCombatRoll" ||
             trigger->getEvent() == "onCombatPacket")) {
            ++registered;
        }
    }
    expect_true(registered == LISTENERS * 3, "all 24 differently named native listeners must really be registered");
    const auto generation = fixture.game->getContext()->captureTransitionGeneration();
    const auto epoch = fixture.game->getMapBindingEpoch();
    const auto revision = fixture.map->getNavigationRevision();
    const auto turn = fixture.map->getTurn();
    const auto registry = fixture.map->getObjects();
    DamageValue damage;
    damage.normal = 7;
    const auto run = [&] {
        for (int i = 0; i < PASSES; ++i) {
            CNativeCombatScope operation(fixture.game);
            CNativeCombatFacts facts(attacker, victim);
            facts.attempt(action);
            facts.roll(i % 2 == 0, 0);
            facts.packet(damage, 10, 10);
            operation.finish();
        }
    };
    run();
    expect_true(matching == 0 && unrelated == 0, "disabled maps have a zero combat callback budget");
    fixture.map->setBoolProperty("nativeCombatFacts", true);
    performance_guard::resetMapTileTraversalProbe();
    performance_guard::resetMapCoordinateLookupProbe();
    run();
    const auto tile_work = performance_guard::mapTileTraversalWork();
    const auto coordinate_work = performance_guard::mapCoordinateLookupProbeCount();
    performance_guard::disableMapTileTraversalProbe();
    performance_guard::disableMapCoordinateLookupProbe();
    expect_true(matching == PASSES * LISTENERS * 3 && unrelated == 0,
                "three facts per producer invoke only the eight indexed listeners for this victim");
    expect_true(tile_work.snapshots == 0 && tile_work.snapshotReferences == 0 && tile_work.directVisits == 0 &&
                    coordinate_work == 0,
                "fact publication performs no tile traversal or spatial scan");
    expect_true(fixture.map->getObjects() == registry && fixture.map->getNavigationRevision() == revision &&
                    fixture.map->getTurn() == turn && fixture.game->getMapBindingEpoch() == epoch &&
                    fixture.game->getContext()->isTransitionGenerationCurrent(generation),
                "observation cannot advance the map, alter ownership or invalidate navigation");
    std::cout << "native combat facts guard: passes=" << PASSES << " listeners=" << LISTENERS
              << " callbacks=" << matching << " unrelated=" << unrelated << " tiles=" << tile_work.directVisits
              << " coordinateProbes=" << coordinate_work << "\n";
    fixture.game->getContext()->shutdown();
}

// Copyright (C) 2026 Andrzej Lis
// SPDX-License-Identifier: GPL-3.0-or-later
void testSevenSunsWarningThreeEdgesAnd128ReplaysAreBounded() {
    SevenSunsWarningFixture fixture;
    const auto talked = vstd::meta::find_dynamic_property("plugin_cityTalked", fixture.map);
    const auto objectCount = fixture.map->getObjects().size();
    const auto triggerCount = fixture.map->getTriggers().size();
    const auto effectOwners = fixture.game->getContext()->getEffectOwnerCount();
    const auto experience = fixture.player->getExp();
    const auto gold = fixture.player->getGold();
    std::size_t callerChecks = 0;
    auto session = fixture.begin([&] { ++callerChecks; });
    expect_true(session != nullptr, "fixed warning workload must admit its exact native actor");
    if (!session)
        return;
    SevenSunsWarningFixture::finish(*session);
    session->close();
    session.reset();
    const auto receipt = fixture.map->getStringProperty(SevenSunsWarningFixture::StateKey);
    const auto journal = fixture.journal();
    expect_true(talked && talked == vstd::meta::find_dynamic_property("plugin_cityTalked", fixture.map) &&
                    std::any_cast<std::string>(talked->get(fixture.map)) != "city-json:{}",
                "the warning must update the existing map field through its owner");
    for (int pass = 0; pass < 128; ++pass) {
        auto replay = fixture.begin([&] { ++callerChecks; });
        expect_true(replay && replay->view().at("status").get<std::string>() == "retired",
                    "settled replay is a bounded acknowledgement, never another source action");
        if (replay)
            replay->close();
    }
    constexpr std::size_t CallerCheckBudget = 16384;
    expect_true(fixture.actorFactories == 0 && fixture.itemFactories == 0 && fixture.questFactories == 1 &&
                    fixture.destroyCalls == 0 && fixture.map->getObjects().size() + 1 == objectCount &&
                    fixture.map->getTriggers().size() == triggerCount &&
                    fixture.game->getContext()->getEffectOwnerCount() == effectOwners &&
                    fixture.player->getExp() == experience && fixture.player->getGold() == gold &&
                    fixture.journal() == journal && fixture.player->getQuests().size() == 1 && !receipt.empty() &&
                    receipt.size() <= 4096 &&
                    fixture.map->getStringProperty(SevenSunsWarningFixture::StateKey) == receipt && callerChecks > 0 &&
                    callerChecks <= CallerCheckBudget && fixture.stockAndEffectIntact() &&
                    fixture.protectedActorsIntact() && fixture.map->tryBeginSaveSnapshot().has_value(),
                "three source edges plus128 replays preserve bounded registry/trigger/receipt/owner/quest work");
    std::cout << "Seven Suns warning guard: edges=3 replays=128 actorFactories=" << fixture.actorFactories
              << " itemFactories=" << fixture.itemFactories << " questFactories=" << fixture.questFactories
              << " triggerGrowth=0 receiptBytes=" << receipt.size()
              << " receiptBudget=4096 callerChecks=" << callerChecks << " callerCheckBudget=" << CallerCheckBudget
              << '\n';
}

void testSevenSunsMerchantFourLineagesAnd128CoordinatorReplaysStayBounded() {
    SevenSunsMerchantFixture f;
    std::size_t checks = 0;
    auto flow = f.beginMerchant(0, [&] { ++checks; });
    SevenSunsMerchantFixture::finish(*flow, {1, 5, 11, 12});
    flow.reset();
    const auto objects = f.map->getObjects().size(), triggers = f.map->getEventHandler()->getTriggers().size();
    const auto xp = f.player->getExp(), gold = f.player->getGold();
    auto first = f.settle();
    f.focus(2);
    auto second = f.settle();
    std::array<std::shared_ptr<CCreature>, 4> replacements;
    for (std::size_t i = 0; i < 4; ++i)
        replacements[i] = f.replacement(i);
    const auto lineage =
        replacements[0] ? vstd::meta::find_dynamic_property("plugin_citySevenSunsLineage", replacements[0]) : nullptr;
    for (std::size_t i = 0; i < replacements.size(); ++i)
        expect_true(lineage && replacements[i] &&
                        std::any_cast<std::string>(lineage->get(replacements[i])) == SevenSunsMerchantFixture::Names[i],
                    "a cached stock descriptor must read each replacement's own lineage");
    const auto receipt = f.map->getStringProperty(SevenSunsMerchantFixture::MerchantStateKey);
    const auto effectOwners = f.game->getContext()->getEffectOwnerCount();
    std::size_t scans = first.at("checked").get<int>() + second.at("checked").get<int>();
    for (int n = 0; n < 128; ++n) {
        auto result = CSevenSunsMerchantDialogue::settle(f.game, f.clock, [&] { ++checks; });
        scans += result.at("checked").get<int>();
        expect_true(result.at("checked").get<int>() == 4 && result.at("replaced").get<int>() == 0,
                    "every coordinator replay has exactly four bounded candidates and zero additional replacements");
    }
    bool owners = true;
    for (std::size_t i = 0; i < 4; ++i)
        owners = owners && replacements[i] && f.replacement(i) == replacements[i] && f.oldOwnershipIntact(i);
    constexpr std::size_t CheckBudget = 65536, ReceiptBudget = 65536, ScanBudget = 4 * (128 + 2);
    expect_true(
        first.at("replaced").get<int>() == 2 && second.at("replaced").get<int>() == 2 && owners &&
            scans == ScanBudget && f.map->getObjects().size() == objects &&
            f.map->getEventHandler()->getTriggers().size() == triggers &&
            f.game->getContext()->getEffectOwnerCount() == effectOwners && f.merchantDestroyed == 0 &&
            f.newDestroyed == 0 && f.player->getExp() == xp && f.player->getGold() == gold &&
            f.player->getQuests().empty() &&
            f.map->getStringProperty(SevenSunsMerchantFixture::MerchantStateKey) == receipt &&
            receipt.size() <= ReceiptBudget && checks > 0 && checks <= CheckBudget &&
            f.map->tryBeginSaveSnapshot().has_value(),
        "four once-owned replacements plus128 replays cannot grow registry/triggers/effects/receipt or grant rewards");
    std::cout << "Seven Suns merchant guard: lineages=4 replacements=4 replays=128 eligibilityChecks=" << scans
              << " eligibilityBudget=" << ScanBudget << " callerChecks=" << checks << " callerBudget=" << CheckBudget
              << " receiptBytes=" << receipt.size() << " receiptBudget=" << ReceiptBudget << '\n';
}

} // namespace

void run_engine_hotspot_performance_tests() {
    std::optional<pybind11::scoped_interpreter> interpreter;
    if (!Py_IsInitialized()) {
        interpreter.emplace();
    }

    test_stat_composition_eliminates_repeated_reflective_increments();
    testClassTrackSelectionWork();
    testResourceSnapshotsPreserveRatiosAndFreshStatOwnership();
    testEffectRemovalResourceComposition();
    testStatsHudComposesOncePerDraw();
    testInitiativeSnapshotsComposeOncePerActiveParticipant();
    testSuspendedPlayerNavigationWorkIsBounded();
    test_many_target_controllers_share_one_goal_without_mutating_navigation();
    test_weighted_target_flow_field_is_single_build_and_materialization_bounded();
    test_relevant_object_move_invalidates_target_navigation();
    test_relevant_tile_change_invalidates_target_navigation();
    test_navigation_edge_removal_invalidates_target_navigation();
    testVerticalRouteRevisionAndEdgeCounts();
    test_irrelevant_metadata_activity_does_not_invalidate_navigation();
    testRemovalVisitsOnlyTheRegisteredCoordinate();
    testRemovalHandlesStalePositionAndDuplicateNotice();
    test_coordinate_cache_lookup_cardinality_and_move_updates();
    testRetainedPlayerHasOneSpatialEntryPerMap();
    test_moderate_actor_map_move_turn_state_and_revision_bounds();
    testCommittedMapMovesReleaseActorReferences();
    testEquipmentTailChecksKeepFixedWork();
    testStationaryMapTurnsCompleteBeforeRendering();
    testMovementBatchInteractionSchedulingIsLinear();
    testMixedMapPlansShareOnePursuitBatch();
    testStalePlannedMapMoveWorkIsBounded();
    test_bulk_inventory_property_notifications_are_count_bounded();
    testHealingItemSelectionWorkAndCallbacksAreBounded();
    testOpponentEffectCreditSelectionWorkIsBounded();
    testMonsterItemTurnDispatchAndCleanupAreBounded();
    testMonsterRoleCallbackAndStateGrowthAreBounded();
    testOctobogzPhaseCallbackAndStateGrowthAreBounded();
    testEffectTickCallbacksAndExpiryAreBounded();
    testDefeatResolutionRejectionsAndParticipantClaimsAreBounded();
    testMapBindingEpochQueriesAndPublicationsAreBounded();
    testAssignedPlayerQueriesAreMutationAndCallbackBounded();
    testMinimapTerrainCacheBuildsOnlyOnRelevantChanges();
    testMapTileTraversalProbeCountsActualSnapshotsAndVisits();
    testTriggerDispatchWorkIsBounded();
    testNativeCombatFactWorkRemainsIndexedAndBounded();
    testSevenSunsWarningThreeEdgesAnd128ReplaysAreBounded();
    testSevenSunsMerchantFourLineagesAnd128CoordinatorReplaysStayBounded();
    testEmptyTextMetricsKeepZeroTextureWork();
    testScopedTextureDecodesFollowOnlyEffectiveMapChanges();
    testEqualPowerHealingTieSelectionKeepsFixedWork();
}
