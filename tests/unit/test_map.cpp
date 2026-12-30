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

#include "core/CController.h"
#include "core/CAsync.h"
#include "core/CGame.h"
#include "core/CGameContext.h"
#include "core/CLoader.h"
#include "core/CMap.h"
#include "core/CNavigation.h"
#include "core/CPlaytestTrace.h"
#include "core/CProvider.h"
#include "core/CSceneManager.h"
#include "core/CSaveFormat.h"
#include "core/CSerialization.h"
#include "core/CStats.h"
#include "core/CTags.h"
#include "core/CTypes.h"
#include "handler/CEventHandler.h"
#include "handler/CObjectHandler.h"
#include "object/CCreature.h"
#include "object/CEvent.h"
#include "object/CCreatureClass.h"
#include "object/CCreatureRace.h"
#include "object/CGameObject.h"
#include "object/CItem.h"
#include "object/CMapObject.h"
#include "object/CPlayer.h"
#include "object/CTile.h"
#include "object/CTrigger.h"
#include "test_harness.h"
#include "native_test_profile.h"
#include "veventloop.h"

#include <pybind11/embed.h>
#include <future>
#include <thread>

#include <algorithm>
#include <array>
#include <filesystem>
#include <fstream>
#include <memory>
#include <limits>
#include <set>
#include <stdexcept>
#include <string>
#include <unordered_map>
#include <utility>
#include <vector>

struct CRandomMapGeneratorTestAccess {
    static vstd::task<void> generate(std::weak_ptr<CGame> game, std::shared_ptr<CMap> map,
                                     std::vector<rdg::Room> rooms) {
        return CRandomMapGenerator::generateEncountersAsync(std::move(game), std::move(map), std::move(rooms));
    }
};

namespace {

CNativeTestProfile &nativeTestProfile(const char *suite = "map") {
    static CNativeTestProfile profile(suite);
    return profile;
}

void pump_event_loop_iterations(int iterations = 32) {
    auto loop = vstd::event_loop<>::instance();
    for (int i = 0; i < iterations; ++i) {
        loop->run();
    }
}

void testNewSessionClearsQuitLatch() {
    auto closing_game = CGameLoader::loadGame();
    auto loop = vstd::event_loop<>::instance();
    SDL_Event quit{};
    quit.type = SDL_EVENT_QUIT;
    expect_true(SDL_PushEvent(&quit), "quit-latch fixture queues a real SDL quit event");
    loop->runReady();
    expect_true(loop->quitRequested(), "the closing session retains its observed SDL quit request");
    bool old_callback = false;
    auto pending = closing_game->getContext()->spawnTask(game_async::dispatch([&] { old_callback = true; }));
    bool cancelled = false;
    try {
        game_async::wait(pending);
    } catch (const vstd::task_cancelled &) {
        cancelled = true;
    }
    expect_true(cancelled && !old_callback && loop->quitRequested(),
                "a modal boundary honors the current session's quit instead of clearing it");
    closing_game->getContext()->shutdown();

    auto next_game = CGameLoader::loadGame();
    CGameLoader::startGameWithPlayer(next_game, "test", "Warrior");
    bool next_callback = false;
    game_async::wait(next_game->getContext()->spawnTask(game_async::dispatch([&] { next_callback = true; })),
                     game_async::WaitMode::PostedWork);
    expect_true(next_callback && !loop->quitRequested(),
                "an explicitly started second session clears the old quit latch");
}

Coords first_adjacent_walkable(const std::shared_ptr<CMap> &map, Coords origin) {
    for (const auto &delta : {EAST, WEST, SOUTH, NORTH}) {
        Coords target(origin.x + delta.x, origin.y + delta.y, origin.z + delta.z);
        if (map->canStep(target)) {
            return target;
        }
    }
    return origin;
}

bool contains_coords(const std::vector<Coords> &coords, Coords target) {
    return std::ranges::find(coords, target) != coords.end();
}

std::pair<int, int> read_png_dimensions(const std::filesystem::path &path) {
    std::ifstream input(path, std::ios::binary);
    std::array<unsigned char, 24> header{};
    input.read(reinterpret_cast<char *>(header.data()), static_cast<std::streamsize>(header.size()));

    auto read_big_endian = [](const unsigned char *bytes) {
        return (static_cast<int>(bytes[0]) << 24) | (static_cast<int>(bytes[1]) << 16) |
               (static_cast<int>(bytes[2]) << 8) | static_cast<int>(bytes[3]);
    };

    return {read_big_endian(&header[16]), read_big_endian(&header[20])};
}

struct TraceReset {
    ~TraceReset() { CPlaytestTrace::configure(false); }
};

std::vector<json> drain_trace_json() {
    std::vector<json> records;
    for (const auto &line : CPlaytestTrace::drain()) {
        records.push_back(json::parse(line));
    }
    return records;
}

bool has_trace_event(const std::vector<json> &records, const std::string &event) {
    for (const auto &record : records) {
        if (record.contains("event") && record["event"].get<std::string>() == event) {
            return true;
        }
    }
    return false;
}

int count_trace_event(const std::vector<json> &records, const std::string &event) {
    int count = 0;
    for (const auto &record : records) {
        if (record.contains("event") && record["event"].get<std::string>() == event) {
            ++count;
        }
    }
    return count;
}

int count_players_on_map(const std::shared_ptr<CMap> &map) {
    int count = 0;
    for (const auto &object : map->getObjects()) {
        if (std::dynamic_pointer_cast<CPlayer>(object)) {
            ++count;
        }
    }
    return count;
}

std::size_t count_player_event_triggers(const std::shared_ptr<CMap> &map) {
    std::size_t count = 0;
    for (const auto &trigger : map->getEventHandler()->getTriggers()) {
        if (trigger && trigger->getObject() == "player") {
            ++count;
        }
    }
    return count;
}

bool has_trace_event_reason(const std::vector<json> &records, const std::string &event, const std::string &reason) {
    for (const auto &record : records) {
        if (record.contains("event") && record["event"].get<std::string>() == event && record.contains("reason") &&
            record["reason"].get<std::string>() == reason) {
            return true;
        }
    }
    return false;
}

void test_scene_manager_state_duplicate_and_player_transfer() {
    auto game = nativeTestProfile().run("CGameLoader::loadGame", [] { return CGameLoader::loadGame(); });
    CGameLoader::startGameWithPlayer(game, "test", "Warrior");
    auto old_map = game->getMap();
    auto player = old_map->getPlayer();
    old_map->setTurn(17);

    auto manager = game->getSceneManager();
    expect_true(manager->getTransitionState() == CSceneManager::TransitionState::Idle,
                "scene manager should start idle");
    expect_true(!manager->isTransitionPending(), "idle scene manager should not report pending transitions");
    expect_true(manager->requestMapChange(game, "ritual"), "scene manager should accept a first transition request");
    expect_true(manager->getTransitionState() == CSceneManager::TransitionState::TransitionPending,
                "accepted scene transition should enter pending state before the event loop runs");
    expect_true(manager->isTransitionPending(), "pending scene manager should report an active transition");
    expect_true(manager->getPendingMapName() == "ritual", "scene manager should expose the queued target");
    expect_true(!manager->requestMapChange(game, "siege"),
                "scene manager should reject duplicate transition requests while pending");
    expect_true(manager->getPendingMapName() == "ritual", "duplicate request should not replace the pending target");
    expect_true(game->getMap() == old_map, "transition should not replace the active map before the event loop runs");

    pump_event_loop_iterations();

    auto new_map = game->getMap();
    expect_true(new_map != old_map, "transition should replace the active map after the event loop runs");
    expect_true(new_map->getMapName() == "ritual", "first queued transition should determine the destination map");
    expect_true(new_map->getTurn() == 17, "scene transition should preserve the old map turn");
    expect_true(new_map->getPlayer() == player, "scene transition should transfer the same player object");
    expect_true(player->getCoords() == new_map->getEntry(), "transferred player should land at the target map entry");
    expect_true(count_players_on_map(old_map) == 1,
                "scene transition should leave the source map untouched (its player reference is preserved)");
    expect_true(count_players_on_map(new_map) == 1, "new map should contain exactly one player after transfer");
    expect_true(manager->getTransitionState() == CSceneManager::TransitionState::Idle,
                "scene manager should return to idle after transition completion");
    expect_true(!manager->isTransitionPending(), "completed scene transition should clear pending state");
    expect_true(manager->getPendingMapName().empty(), "completed scene transition should clear pending map name");
}

void test_game_change_map_duplicate_requests_commit_once() {
    TraceReset reset;
    CPlaytestTrace::configure(true);

    auto game = nativeTestProfile().run("CGameLoader::loadGame", [] { return CGameLoader::loadGame(); });
    CGameLoader::startGameWithPlayer(game, "test", "Warrior");
    auto old_map = game->getMap();
    auto player = old_map->getPlayer();
    old_map->setTurn(23);
    auto manager = game->getSceneManager();

    game->changeMap("ritual");
    game->changeMap("siege");

    expect_true(manager->getPendingMapName() == "ritual",
                "CGame::changeMap duplicate request should keep the first pending target");
    expect_true(game->getMap() == old_map, "CGame::changeMap should defer the map swap until the event loop runs");

    pump_event_loop_iterations();

    auto new_map = game->getMap();
    int player_object_count = 0;
    for (const auto &object : new_map->getObjects()) {
        if (object.get() == player.get()) {
            ++player_object_count;
        }
    }

    auto records = drain_trace_json();
    expect_true(new_map != old_map, "one queued CGame::changeMap request should commit after the event loop runs");
    expect_true(new_map->getMapName() == "ritual", "first CGame::changeMap request should determine the destination");
    expect_true(new_map->getMapName() != "siege", "duplicate CGame::changeMap request should not commit later");
    expect_true(new_map->getTurn() == 23, "single committed transition should preserve the old map turn");
    expect_true(new_map->getPlayer() == player, "single committed transition should transfer the same player object");
    expect_true(player_object_count == 1, "single committed transition should attach the player exactly once");
    expect_true(manager->getTransitionState() == CSceneManager::TransitionState::Idle,
                "single committed transition should return the scene manager to idle");
    expect_true(count_trace_event(records, "map_transition_requested") == 1,
                "duplicate CGame::changeMap calls should queue exactly one transition request");
    expect_true(has_trace_event_reason(records, "map_transition_rejected", "transition_pending"),
                "duplicate CGame::changeMap call should be rejected as pending");
    expect_true(count_trace_event(records, "map_transition_completed") == 1,
                "duplicate CGame::changeMap calls should commit exactly one transition");
}

void test_scene_manager_transition_generation_start_and_commit() {
    auto game = nativeTestProfile().run("CGameLoader::loadGame", [] { return CGameLoader::loadGame(); });
    CGameLoader::startGameWithPlayer(game, "test", "Warrior");

    auto context = game->getContext();
    auto initial_generation = context->captureTransitionGeneration();
    auto manager = game->getSceneManager();

    expect_true(manager->requestMapChange(game, "ritual"), "scene manager should accept a transition request");
    auto started_generation = context->getTransitionGeneration();
    expect_true(started_generation == initial_generation + 1,
                "accepted scene transition should advance generation when it starts");
    expect_true(!context->isTransitionGenerationCurrent(initial_generation),
                "pre-transition generation should be stale after transition start");
    expect_true(context->isTransitionGenerationCurrent(started_generation),
                "transition-start generation should remain current before commit");

    pump_event_loop_iterations();

    auto committed_generation = context->getTransitionGeneration();
    expect_true(committed_generation == started_generation + 1,
                "completed scene transition should advance generation when it commits");
    expect_true(!context->isTransitionGenerationCurrent(started_generation),
                "transition-start generation should be stale after commit");
    expect_true(context->isTransitionGenerationCurrent(committed_generation),
                "committed transition generation should be current");
}

void test_scene_manager_stale_transition_generation_clears_pending_state() {
    auto game = nativeTestProfile().run("CGameLoader::loadGame", [] { return CGameLoader::loadGame(); });
    CGameLoader::startGameWithPlayer(game, "test", "Warrior");

    auto old_map = game->getMap();
    auto manager = game->getSceneManager();
    auto context = game->getContext();

    expect_true(manager->requestMapChange(game, "ritual"), "scene manager should accept a transition request");
    auto started_generation = context->captureTransitionGeneration();
    context->advanceTransitionGeneration();

    pump_event_loop_iterations();

    expect_true(game->getMap() == old_map, "stale transition generation should not replace the active map");
    expect_true(!context->isTransitionGenerationCurrent(started_generation),
                "manually advanced transition generation should make the request stale");
    expect_true(manager->getTransitionState() == CSceneManager::TransitionState::Idle,
                "stale transition callback should clear pending state");
    expect_true(!manager->isTransitionPending(), "stale transition callback should not leave a pending transition");
    expect_true(manager->getPendingMapName().empty(), "stale transition callback should clear pending map name");
}

void test_scene_manager_trace_rejections_and_completion() {
    TraceReset reset;
    CPlaytestTrace::configure(true);

    auto standalone_manager = std::make_shared<CSceneManager>();
    expect_true(!standalone_manager->requestMapChange(nullptr, "ritual"),
                "trace-enabled scene manager should reject null-game requests");

    auto first_game = nativeTestProfile().run("CGameLoader::loadGame", [] { return CGameLoader::loadGame(); });
    CGameLoader::startGameWithPlayer(first_game, "test", "Warrior");
    auto second_game = nativeTestProfile().run("CGameLoader::loadGame", [] { return CGameLoader::loadGame(); });
    CGameLoader::startGameWithPlayer(second_game, "test", "Warrior");
    auto first_manager = first_game->getSceneManager();

    expect_true(!first_manager->requestMapChange(second_game, "ritual"),
                "trace-enabled scene manager should reject mismatched game requests");
    expect_true(first_manager->requestMapChange(first_game, "ritual"),
                "trace-enabled scene manager should accept a valid transition");
    expect_true(!first_manager->requestMapChange(first_game, "siege"),
                "trace-enabled scene manager should reject duplicate pending transitions");

    pump_event_loop_iterations();

    auto records = drain_trace_json();
    expect_true(has_trace_event_reason(records, "map_transition_rejected", "missing_game"),
                "trace should record missing-game rejection");
    expect_true(has_trace_event_reason(records, "map_transition_rejected", "mismatched_scene_manager"),
                "trace should record mismatched-manager rejection");
    expect_true(has_trace_event_reason(records, "map_transition_rejected", "transition_pending"),
                "trace should record duplicate pending transition rejection");
    expect_true(has_trace_event(records, "map_transition_requested"), "trace should record accepted transitions");
    expect_true(has_trace_event(records, "map_transition_completed"), "trace should record completed transitions");
}

void test_scene_manager_repeated_transitions_and_controller_usability() {
    auto game = nativeTestProfile().run("CGameLoader::loadGame", [] { return CGameLoader::loadGame(); });
    CGameLoader::startGameWithPlayer(game, "test", "Warrior");
    auto player = game->getMap()->getPlayer();
    game->getMap()->setTurn(5);

    game->getSceneManager()->requestMapChange(game, "ritual");
    pump_event_loop_iterations();
    auto ritual_map = game->getMap();
    expect_true(ritual_map->getMapName() == "ritual", "first sequential scene transition should reach ritual");
    expect_true(ritual_map->getPlayer() == player, "first sequential scene transition should keep player identity");

    auto controller = std::dynamic_pointer_cast<CPlayerController>(player->getController());
    expect_true(controller != nullptr,
                "player controller should be reset to a usable CPlayerController after transition");
    const auto target = first_adjacent_walkable(ritual_map, player->getCoords());
    if (target != player->getCoords()) {
        controller->setTarget(player, target);
        ritual_map->move();
        expect_true(player->getCoords() == target, "player controller should move the player after transition");
    }

    const int expected_turn = ritual_map->getTurn() + 3;
    ritual_map->setTurn(expected_turn);
    game->getSceneManager()->requestMapChange(game, "test");
    pump_event_loop_iterations();

    expect_true(game->getMap()->getMapName() == "test", "second sequential scene transition should reach test map");
    expect_true(game->getMap()->getPlayer() == player,
                "second sequential scene transition should keep player identity");
    expect_true(game->getMap()->getTurn() == expected_turn,
                "second sequential scene transition should copy the updated turn");
    expect_true(game->getSceneManager()->getTransitionState() == CSceneManager::TransitionState::Idle,
                "scene manager should remain reusable after sequential transitions");
}

// EPIC_03/STORY_04/SUBSTORY_01: scene/map transitions must preserve the same composed
// player identity and archetypes. performMapChange (src/core/CSceneManager.cpp) moves the
// existing player shared_ptr from the source map into the destination via
// oldMap->getPlayer() -> getMap()->attachPlayer(player); it never reconstructs the player
// or its archetype references, so the live race/creatureClass set directly on the player
// object survives the test -> ritual -> siege transitions intact. This is a
// characterization test asserting that contract.
void test_scene_manager_transition_preserves_player_archetypes() {
    auto game = nativeTestProfile().run("CGameLoader::loadGame", [] { return CGameLoader::loadGame(); });
    CGameLoader::startGameWithPlayer(game, "test", "Warrior");
    auto player = game->getMap()->getPlayer();

    // Compose an archetype identity directly on the live player object. setRace/
    // setCreatureClass store the references on the creature (CCreature::setRace/
    // setCreatureClass) and flip usesArchetypeComposition() on.
    auto race = std::make_shared<CCreatureRace>();
    race->setCreatureType("humanoid");
    auto klass = std::make_shared<CCreatureClass>();
    klass->setMainStat("strength");
    player->setRace(race);
    player->setCreatureClass(klass);

    expect_true(player->usesArchetypeComposition(),
                "player should use archetype composition once race/creatureClass are set");
    expect_true(game->getMap()->getMapName() == "test", "archetype fixture should start on the test map");

    // test -> ritual
    game->getSceneManager()->requestMapChange(game, "ritual");
    pump_event_loop_iterations();
    auto ritual_map = game->getMap();
    expect_true(ritual_map->getMapName() == "ritual", "first transition should reach the ritual map");
    expect_true(ritual_map->getPlayer() == player, "first transition should preserve the same player instance");
    expect_true(player->getRace() == race, "first transition should preserve the player's race archetype reference");
    expect_true(player->getCreatureClass() == klass,
                "first transition should preserve the player's creatureClass archetype reference");
    expect_true(player->usesArchetypeComposition(),
                "first transition should keep the player on the composed-identity path");

    // ritual -> siege
    game->getSceneManager()->requestMapChange(game, "siege");
    pump_event_loop_iterations();
    auto siege_map = game->getMap();
    expect_true(siege_map->getMapName() == "siege", "second transition should reach the siege map");
    expect_true(siege_map->getPlayer() == player, "second transition should preserve the same player instance");
    expect_true(player->getRace() == race, "second transition should preserve the player's race archetype reference");
    expect_true(player->getCreatureClass() == klass,
                "second transition should preserve the player's creatureClass archetype reference");

    // Composed identity (the archetype labels themselves) is unchanged across both hops.
    expect_true(player->getRace()->getCreatureType() == "humanoid",
                "the preserved race archetype should keep its composed creature type");
    expect_true(player->getCreatureClass()->getMainStat() == "strength",
                "the preserved creatureClass archetype should keep its composed main stat");
    expect_true(player->usesArchetypeComposition(),
                "the player should remain on the composed-identity path after both transitions");
}

void test_scene_manager_null_and_legacy_missing_target_behavior() {
    auto standalone_manager = std::make_shared<CSceneManager>();
    expect_true(!standalone_manager->requestMapChange(nullptr, "ritual"),
                "scene manager should reject transition requests without a game");
    expect_true(standalone_manager->getTransitionState() == CSceneManager::TransitionState::Idle,
                "null-game rejection should leave scene manager idle");
    CGameLoader::changeMap(nullptr, "ritual");

    auto closed = std::make_shared<CGame>();
    closed->getContext()->shutdown();
    CMapTransitionRequest late;
    late.targetMap = "test";
    std::vector<bool> results;
    late.onFinished = [&](bool success) { results.push_back(success); };
    expect_true(!closed->requestMapTransition(late) && results == std::vector<bool>{false} &&
                    !closed->getSceneManager()->isTransitionPending() && !closed->getMap(),
                "a first scene request after shutdown must reject once without creating a map");

    auto game = nativeTestProfile().run("CGameLoader::loadGame", [] { return CGameLoader::loadGame(); });
    CGameLoader::startGameWithPlayer(game, "test", "Warrior");
    auto old_player = game->getMap()->getPlayer();
    game->getMap()->setTurn(19);

    expect_true(game->getSceneManager()->requestMapChange(game, ""),
                "scene manager should preserve loader compatibility for empty map names");
    pump_event_loop_iterations();

    expect_true(game->getMap() != nullptr, "empty-map compatibility path should still install a map object");
    expect_true(game->getMap()->getMapName().empty(), "empty-map compatibility path should keep the blank map name");
    expect_true(game->getMap()->getPlayer() == old_player,
                "empty-map compatibility path should still transfer the existing player");
    expect_true(game->getMap()->getTurn() == 19, "empty-map compatibility path should copy the old turn");
    expect_true(game->getSceneManager()->getTransitionState() == CSceneManager::TransitionState::Idle,
                "empty-map compatibility path should reset transition state");

    game->getMap()->setTurn(21);

    expect_true(game->getSceneManager()->requestMapChange(game, "missingSceneManagerMap"),
                "scene manager should preserve loader compatibility for missing map names");
    pump_event_loop_iterations();

    expect_true(game->getMap() != nullptr, "missing-map compatibility path should still install a map object");
    expect_true(game->getMap()->getMapName().empty(), "missing-map compatibility path should keep the blank map name");
    expect_true(game->getMap()->getPlayer() == old_player,
                "missing-map compatibility path should still transfer the existing player");
    expect_true(game->getMap()->getTurn() == 21, "missing-map compatibility path should copy the old turn");
    expect_true(game->getSceneManager()->getTransitionState() == CSceneManager::TransitionState::Idle,
                "missing-map compatibility path should reset transition state");
}

void test_scene_manager_rejects_cross_game_requests() {
    auto game_a = nativeTestProfile().run("CGameLoader::loadGame", [] { return CGameLoader::loadGame(); });
    CGameLoader::startGameWithPlayer(game_a, "test", "Warrior");
    auto game_b = nativeTestProfile().run("CGameLoader::loadGame", [] { return CGameLoader::loadGame(); });
    CGameLoader::startGameWithPlayer(game_b, "test", "Warrior");

    auto manager_a = game_a->getSceneManager();
    auto manager_b = game_b->getSceneManager();

    expect_true(!manager_a->requestMapChange(game_b, "ritual"),
                "scene manager should reject transition requests for another game");
    expect_true(manager_a->getTransitionState() == CSceneManager::TransitionState::Idle,
                "cross-game rejection should leave the called manager idle");
    expect_true(manager_a->getPendingMapName().empty(), "cross-game rejection should not queue a destination");
    expect_true(manager_b->getTransitionState() == CSceneManager::TransitionState::Idle,
                "cross-game rejection should not mutate the target game's manager");

    pump_event_loop_iterations();

    expect_true(game_a->getMap()->getMapName() == "test", "cross-game rejection should not transition source game");
    expect_true(game_b->getMap()->getMapName() == "test", "cross-game rejection should not transition target game");
}

class FixedStepController : public CController {
  public:
    explicit FixedStepController(Coords target, bool remove_before_return = false)
        : target(target), removeBeforeReturn(remove_before_return) {}

    vstd::task<Coords> controlAsync(std::shared_ptr<CCreature> creature) override {
        controlCount++;
        co_await vstd::post(vstd::event_loop<>::instance());
        if (removeBeforeReturn && creature && creature->getMap()) {
            creature->getMap()->removeObject(creature);
        }
        co_return target;
    }

    void interrupt(std::shared_ptr<CCreature>) override { interruptCount++; }

    void onStepCommitted(std::shared_ptr<CCreature>, const Coords &) override { committedCount++; }

    void onTurnEnded(std::shared_ptr<CCreature>) override { turnEndedCount++; }

    Coords target;
    bool removeBeforeReturn = false;
    int controlCount = 0;
    int interruptCount = 0;
    int committedCount = 0;
    int turnEndedCount = 0;
};

class TransitionDuringControlController : public CController {
  public:
    TransitionDuringControlController(std::string map_name, Coords target)
        : mapName(std::move(map_name)), target(target) {}

    vstd::task<Coords> controlAsync(std::shared_ptr<CCreature> creature) override {
        co_await vstd::post(vstd::event_loop<>::instance());
        futureRan = true;
        if (creature && creature->getGame()) {
            creature->getGame()->changeMap(mapName);
        }
        co_return target;
    }

    void onStepCommitted(std::shared_ptr<CCreature>, const Coords &) override { committedCount++; }

    void interrupt(std::shared_ptr<CCreature>) override { interruptCount++; }

    std::string mapName;
    Coords target;
    bool futureRan = false;
    int committedCount = 0;
    int interruptCount = 0;
};

class InlineMutationController : public FixedStepController {
  public:
    InlineMutationController(Coords target, std::function<void(std::shared_ptr<CCreature>)> mutation)
        : FixedStepController(target), mutation(std::move(mutation)) {}

    vstd::task<Coords> controlAsync(std::shared_ptr<CCreature> creature) override {
        ++controlCount;
        mutation(creature);
        co_return target;
    }

  private:
    std::function<void(std::shared_ptr<CCreature>)> mutation;
};

class ThrowingController : public CController {
  public:
    vstd::task<Coords> controlAsync(std::shared_ptr<CCreature>) override {
        co_return co_await vstd::work(game_async::workerPool(),
                                      []() -> Coords { throw std::runtime_error("planned movement failed"); });
    }
};

class ReplacedPlanController : public FixedStepController {
  public:
    ReplacedPlanController(Coords target, std::shared_ptr<CController> replacement)
        : FixedStepController(target), replacement(std::move(replacement)) {}

    vstd::task<Coords> controlAsync(std::shared_ptr<CCreature> creature) override {
        ++controlCount;
        co_await vstd::post(vstd::event_loop<>::instance());
        creature->setController(replacement);
        co_return target;
    }

  private:
    std::shared_ptr<CController> replacement;
};

class SuspendedFightController : public CFightController {
  public:
    vstd::task<bool> controlAsync(std::shared_ptr<CCreature>, std::shared_ptr<CCreature>) override {
        entered = true;
        co_await vstd::until(vstd::event_loop<>::instance(), [] { return false; });
        co_return false;
    }

    bool entered = false;
};

class MovementOriginProbeCreature : public CCreature {
  public:
    vstd::task<void> afterMoveAsync() override {
        observedOriginDuringAfterMove = getPendingMoveOrigin();
        co_await CCreature::afterMoveAsync();
        originClearedAfterBaseAfterMove = !getPendingMoveOrigin().has_value();
    }

    std::optional<Coords> observedOriginDuringAfterMove;
    bool originClearedAfterBaseAfterMove = false;
};

class MoveHookCounterCreature : public CCreature {
  public:
    void beforeMove() override {
        beforeMoveCalls++;
        CCreature::beforeMove();
    }

    vstd::task<void> afterMoveAsync() override {
        afterMoveCalls++;
        co_await CCreature::afterMoveAsync();
    }

    int beforeMoveCalls = 0;
    int afterMoveCalls = 0;
};

class ObjectChangedProbe : public CGameObject {
    V_META(ObjectChangedProbe, CGameObject, V_METHOD(ObjectChangedProbe, onObjectChanged, void, Coords))

  public:
    void onObjectChanged(Coords coords) {
        objectChangedCoords.push_back(coords);
        if (auto callback = std::exchange(onNextChange, {})) {
            callback();
        }
    }

    std::vector<Coords> objectChangedCoords;
    std::function<void()> onNextChange;
};

// Drives the attacker's side of a step-combat encounter to a deterministic outcome so the
// post-combat position policy in CCreature::afterMove can be exercised without real RNG.
class PostCombatKillingFightController : public CFightController {
  public:
    bool control(std::shared_ptr<CCreature>, std::shared_ptr<CCreature> opponent) override {
        if (opponent) {
            opponent->setHp(0);
        }
        return true;
    }
};

class PostCombatSelfDefeatFightController : public CFightController {
  public:
    bool control(std::shared_ptr<CCreature> actor, std::shared_ptr<CCreature>) override {
        if (actor) {
            actor->setHp(0);
        }
        return true;
    }
};

class PlannedMoveLethalFightController : public CFightController {
  public:
    bool control(std::shared_ptr<CCreature>, std::shared_ptr<CCreature> opponent) override {
        ++lethalCalls;
        opponent->setHp(0);
        return true;
    }

    int lethalCalls = 0;
};

class RecordedPlayerMoveController : public CPlayerController {
  public:
    explicit RecordedPlayerMoveController(std::vector<std::string> &order) : order(order) {}

    vstd::task<Coords> controlAsync(std::shared_ptr<CCreature> creature) override {
        order.push_back(creature->getName());
        return CPlayerController::controlAsync(creature);
    }

  private:
    std::vector<std::string> &order;
};

class RecordedEnemyMoveController : public FixedStepController {
  public:
    RecordedEnemyMoveController(Coords target, std::vector<std::string> &order)
        : FixedStepController(target), order(order) {}

    vstd::task<Coords> controlAsync(std::shared_ptr<CCreature> creature) override {
        order.push_back(creature->getName());
        return FixedStepController::controlAsync(creature);
    }

  private:
    std::vector<std::string> &order;
};

class PostCombatCancellingFightController : public CFightController {
  public:
    bool control(std::shared_ptr<CCreature>, std::shared_ptr<CCreature>) override { return false; }

    bool isCancelled(std::shared_ptr<CCreature>, std::shared_ptr<CCreature>) override { return true; }
};

// Records onEnter/onLeave hooks fired at its cell with the causing creature's name. Being a CEvent
// (CMapObject + CVisitable) and not a CCreature, it never satisfies the post-combat fight predicate,
// so it can sit on the contested cell purely as a destination-event probe.
class VisitEventProbe : public CEvent {
  public:
    void onEnter(std::shared_ptr<CGameEvent> event) override {
        auto caused = std::dynamic_pointer_cast<CGameEventCaused>(event);
        enterCauses.push_back(caused && caused->getCause() ? caused->getCause()->getName() : std::string());
    }

    void onLeave(std::shared_ptr<CGameEvent> event) override {
        auto caused = std::dynamic_pointer_cast<CGameEventCaused>(event);
        leaveCauses.push_back(caused && caused->getCause() ? caused->getCause()->getName() : std::string());
    }

    std::vector<std::string> enterCauses;
    std::vector<std::string> leaveCauses;
};

// Places a VisitEventProbe at the requested cell so destination onEnter/onLeave dispatch can be
// observed. Mirrors add_post_combat_hostile's positioning/registration sequence.
std::shared_ptr<VisitEventProbe> add_visit_event_probe(const std::shared_ptr<CGame> &game, const std::string &name,
                                                       Coords coords) {
    auto probe = std::make_shared<VisitEventProbe>();
    probe->setName(name);
    probe->setGame(game);
    probe->setPosX(coords.x);
    probe->setPosY(coords.y);
    probe->setPosZ(coords.z);
    game->getMap()->addObject(probe);
    return probe;
}

// Finds a walkable origin square that has at least one walkable orthogonal neighbour, returning
// the origin together with the single-step delta that reaches that neighbour.
bool find_walkable_step(const std::shared_ptr<CMap> &map, Coords &origin, Coords &delta) {
    for (const auto &[z, bounds] : map->getBounds()) {
        for (int y = 0; y <= bounds.second; ++y) {
            for (int x = 0; x <= bounds.first; ++x) {
                Coords candidate(x, y, z);
                if (!map->canStep(candidate)) {
                    continue;
                }
                for (const auto &step : {EAST, WEST, SOUTH, NORTH}) {
                    Coords target = map->normalizeCoords(candidate + step);
                    if (target != candidate && map->canStep(target)) {
                        origin = candidate;
                        delta = step;
                        return true;
                    }
                }
            }
        }
    }
    return false;
}

std::shared_ptr<CStats> creature_stats() {
    auto stats = std::make_shared<CStats>();
    stats->setMainStat("intelligence");
    stats->setIntelligence(10);
    stats->setStrength(10);
    stats->setAgility(10);
    stats->setStamina(10);
    return stats;
}

std::shared_ptr<CCreature> test_creature(const std::shared_ptr<CGame> &game, const std::string &name, Coords coords,
                                         const std::shared_ptr<CController> &controller) {
    auto creature = std::make_shared<CCreature>();
    creature->setBaseStats(creature_stats());
    creature->setName(name);
    creature->setGame(game);
    creature->setController(controller);
    creature->setPosX(coords.x);
    creature->setPosY(coords.y);
    creature->setPosZ(coords.z);
    creature->setHp(creature->getHpMax());
    return creature;
}

std::shared_ptr<CCreature> add_post_combat_hostile(const std::shared_ptr<CGame> &game, const std::string &name,
                                                   Coords coords) {
    auto hostile = std::make_shared<CCreature>();
    hostile->setName(name);
    hostile->setGame(game);
    hostile->setBaseStats(creature_stats());
    hostile->setLevel(1);
    hostile->setHp(hostile->getHpMax());
    hostile->setFightController(std::make_shared<CFightController>());
    hostile->setPosX(coords.x);
    hostile->setPosY(coords.y);
    hostile->setPosZ(coords.z);
    game->getMap()->addObject(hostile);
    hostile->setHp(hostile->getHpMax());
    return hostile;
}

void test_map_move_restores_moving_flag_when_controller_future_fails() {
    auto game = nativeTestProfile().run("CGameLoader::loadGame", [] { return CGameLoader::loadGame(); });
    CGameLoader::startGameWithPlayer(game, "test", "Warrior");
    auto map = game->getMap();

    auto controller = std::make_shared<ThrowingController>();
    auto creature = test_creature(game, "throwingWalker", ZERO, controller);
    map->addObject(creature);

    const int turnBefore = map->getTurn();
    bool rethrown = false;
    try {
        map->move();
    } catch (const std::runtime_error &error) {
        rethrown = std::string(error.what()) == "planned movement failed";
    }

    expect_true(rethrown, "map move should propagate controller future failures to the caller");
    expect_true(!map->isMoving(), "map move should clear the moving guard after a controller future failure");
    expect_true(map->getTurn() == turnBefore, "a failed controller round must not advance the map turn");
}

void testMapMoveDiscardsReplacedControllerPlan() {
    auto game = CGameLoader::loadGame();
    CGameLoader::startGameWithPlayer(game, "test", "Warrior");
    auto map = game->getMap();
    Coords origin = ZERO, delta = ZERO;
    const bool found = find_walkable_step(map, origin, delta);
    expect_true(found, "replacement-plan fixture has a walkable authored step");
    if (!found) {
        return;
    }
    auto replacement = std::make_shared<CController>();
    auto controller = std::make_shared<ReplacedPlanController>(map->normalizeCoords(origin + delta), replacement);
    auto creature = test_creature(game, "replacementPlanWalker", origin, controller);
    creature->setNpc(true);
    map->addObject(creature);
    map->move();
    expect_true(creature->getController() == replacement && creature->getCoords() == origin,
                "a plan cannot commit after its originating controller has been replaced");
    expect_true(controller->committedCount == 0 && controller->interruptCount == 1,
                "discarded plans interrupt their original controller without reporting a committed step");
}

void testMapMoveSnapshotsActorsBeforeInlinePlans() {
    auto game = CGameLoader::loadGame();
    CGameLoader::startGameWithPlayer(game, "test", "Warrior");
    auto map = game->getMap();
    Coords origin = ZERO, delta = ZERO;
    const bool found = find_walkable_step(map, origin, delta);
    expect_true(found, "inline-plan fixture has a walkable authored step");
    if (!found) {
        return;
    }
    const auto target = map->normalizeCoords(origin + delta);
    auto later = std::make_shared<FixedStepController>(target);
    auto walker = test_creature(game, "zzSnapshotWalker", origin, later);
    walker->setNpc(true);
    map->addObject(walker);
    auto inserted = std::make_shared<FixedStepController>(target);
    auto newcomer = test_creature(game, "zzSnapshotNew", origin, inserted);
    newcomer->setNpc(true);
    auto add_actor = std::make_shared<InlineMutationController>(
        origin, [newcomer](const auto &creature) { creature->getMap()->addObject(newcomer); });
    auto mutator = test_creature(game, "aaSnapshotMutator", origin, add_actor);
    mutator->setNpc(true);
    map->addObject(mutator);
    const auto turn = map->getTurn();
    map->move();
    expect_true(later->controlCount == 1 && later->committedCount == 1 && walker->getCoords() == target,
                "an actor later in the frozen order plans and commits exactly once");
    expect_true(map->getObjectByName(newcomer->getName()) == newcomer && inserted->controlCount == 0 &&
                    newcomer->getCoords() == origin,
                "an inline insertion waits until the next turn's planning snapshot");

    map->removeObject(newcomer);
    walker->relocateWithoutMoveHooks(origin);
    auto remove_actor = std::make_shared<InlineMutationController>(
        target, [](const auto &creature) { creature->getMap()->removeObject(creature); });
    mutator->setController(remove_actor);
    map->move();
    expect_true(!map->getObjectByName(mutator->getName()) && remove_actor->controlCount == 1 &&
                    remove_actor->committedCount == 0 && remove_actor->interruptCount == 1,
                "an inline self-removal cannot invalidate iteration or commit a stale actor plan");
    expect_true(later->controlCount == 2 && later->committedCount == 2 && walker->getCoords() == target &&
                    map->getTurn() == turn + 2,
                "the later actor and map turn still progress after inline removal");
}

void testCancelledAsyncCombatRestoresPlayerOrigin() {
    auto game = CGameLoader::loadGame();
    CGameLoader::startGameWithPlayer(game, "test", "Warrior");
    auto map = game->getMap();
    auto player = map->getPlayer();
    Coords origin = ZERO, delta = ZERO;
    const bool found = find_walkable_step(map, origin, delta);
    expect_true(found, "cancelled combat fixture has a walkable authored step");
    if (!found) {
        return;
    }
    const auto target = map->normalizeCoords(origin + delta);
    player->relocateWithoutMoveHooks(origin);
    player->getBaseStats()->setAgility(1000);
    auto controller = std::make_shared<SuspendedFightController>();
    player->setFightController(controller);
    auto opponent = test_creature(game, "suspendedCombatOpponent", target, std::make_shared<CController>());
    opponent->setAffiliation("suspendedCombatEnemy");
    opponent->setFightController(std::make_shared<CFightController>());
    map->addObject(opponent);
    auto handle = game->getContext()->spawnTask(player->moveToAsync(target));
    auto loop = vstd::event_loop<>::instance();
    loop->runUntilIdle();
    expect_true(controller->entered && !handle.finished(), "player combat suspends without nested loop polling");
    handle.requestStop();
    loop->runUntilIdle();
    expect_true(handle.finished() && player->getCoords() == origin && !player->getPendingMoveOrigin(),
                "cancelled native combat restores the player origin and clears its pending movement hook state");
}

void test_map_move_ignores_controller_future_after_transition_generation_changes() {
    auto game = nativeTestProfile().run("CGameLoader::loadGame", [] { return CGameLoader::loadGame(); });
    CGameLoader::startGameWithPlayer(game, "test", "Warrior");
    auto map = game->getMap();

    Coords origin = ZERO;
    Coords planned = ZERO;
    bool found = false;
    for (const auto &[z, bounds] : map->getBounds()) {
        for (int y = 0; y <= bounds.second && !found; ++y) {
            for (int x = 0; x <= bounds.first && !found; ++x) {
                Coords candidate(x, y, z);
                if (!map->canStep(candidate)) {
                    continue;
                }
                for (const auto &delta : {EAST, WEST, SOUTH, NORTH}) {
                    Coords step = map->normalizeCoords(candidate + delta);
                    if (step != candidate && map->canStep(step)) {
                        origin = candidate;
                        planned = step;
                        found = true;
                        break;
                    }
                }
            }
        }
        if (found) {
            break;
        }
    }
    expect_true(found, "transition-stale controller fixture should find a walkable planned step");
    if (!found) {
        return;
    }

    auto controller = std::make_shared<TransitionDuringControlController>("ritual", planned);
    auto creature = test_creature(game, "transitionStaleFutureWalker", origin, controller);
    map->addObject(creature);

    map->move();

    expect_true(controller->futureRan, "controller future should run during map movement");
    expect_true(game->getSceneManager()->isTransitionPending(),
                "controller future should queue a transition while map movement is still resolving");
    expect_true(creature->getCoords() == origin,
                "stale controller future result should not move a creature after transition generation changes");
    expect_true(controller->committedCount == 0,
                "stale controller future result should not be reported as a committed step");
    expect_true(controller->interruptCount == 0,
                "stale controller future result should be dropped before movement interruption callbacks");

    pump_event_loop_iterations();

    expect_true(game->getMap()->getMapName() == "ritual", "queued transition should still commit after movement ends");
    expect_true(game->getMap()->getObjectByName("transitionStaleFutureWalker") == nullptr,
                "non-player object from the old map should not be carried into the new map");
}

template <typename Func> void expect_runtime_error(Func func, const char *message) {
    bool threw = false;
    try {
        func();
    } catch (const std::runtime_error &) {
        threw = true;
    }
    expect_true(threw, message);
}

void test_map_tiles_bounds_wrapping_and_object_cache() {
    auto map = std::make_shared<CMap>();
    map->setMapName("coverageMap");
    map->setTurn(7);
    map->setEntryX(1);
    map->setEntryY(2);
    map->setEntryZ(3);
    expect_true(map->getMapName() == "coverageMap", "map name accessors should round-trip values");
    expect_true(map->getTurn() == 7, "map turn accessors should round-trip values");
    expect_true(map->getEntry() == Coords(1, 2, 3), "map entry accessors should expose a single coordinate");

    map->setXBounds({{0, 4}, {1, 2}});
    map->setYBounds({{0, 3}, {2, 5}});
    map->setDefaultTiles({{0, "GroundTile"}});
    map->setOutOfBoundsTiles({{0, "MountainTile"}});
    map->setWrapX({{0, 1}});
    map->setWrapY({{0, 1}});
    expect_true(map->getXBounds().at(0) == 4, "x bounds should be stored by level");
    expect_true(map->getYBounds().at(2) == 5, "y bounds should be stored by level");
    expect_true(map->getDefaultTiles().at(0) == "GroundTile", "default tile ids should be stored by level");
    expect_true(map->getOutOfBoundsTiles().at(0) == "MountainTile", "out-of-bounds tile ids should be stored by level");
    expect_true(map->getWrapX().at(0) == 1 && map->getWrapY().at(0) == 1, "wrapping flags should be stored by level");

    auto bounds = map->getBounds();
    expect_true(bounds.at(0) == std::make_pair(4, 3), "bounds should combine matching x/y levels");
    expect_true(bounds.at(1) == std::make_pair(2, 0), "bounds should include x-only levels");
    expect_true(bounds.at(2) == std::make_pair(0, 5), "bounds should include y-only levels");
    expect_true(map->wrapsX(0) && map->wrapsY(0), "configured wrapped levels should report wrapping");
    expect_true(!map->wrapsX(1) && !map->wrapsY(1), "unconfigured levels should not report wrapping");
    expect_true(map->normalizeCoords(Coords(-1, 4, 0)) == Coords(4, 0, 0),
                "wrapped coordinates should normalize across both axes");

    const auto adjacent = map->getAdjacentCoords(Coords(0, 0, 0), true);
    expect_true(adjacent.size() == 5, "wrapped adjacency should include self and four unique neighbors");
    expect_true(std::find(adjacent.begin(), adjacent.end(), Coords(4, 0, 0)) != adjacent.end(),
                "wrapped adjacency should include the west edge neighbor");
    expect_true(std::find(adjacent.begin(), adjacent.end(), Coords(0, 3, 0)) != adjacent.end(),
                "wrapped adjacency should include the north edge neighbor");
    expect_true(map->getShortestDelta(Coords(0, 0, 0), Coords(4, 3, 0)) == Coords(-1, -1, 0),
                "shortest deltas should prefer wrapped movement when shorter");
    expect_true(map->getDistance(Coords(0, 0, 0), Coords(4, 0, 0)) == 1.0,
                "distance should use wrapped shortest deltas");

    auto floor = std::make_shared<CTile>();
    floor->setTileType("floor");
    floor->setCanStep(true);
    expect_true(floor->getMovementCost() == 1, "tile movement cost should default to one");
    expect_true(!map->addTile(nullptr, 0, 0, 0), "addTile should reject null tiles");
    expect_true(map->addTile(floor, 1, 1, 0), "addTile should store a new tile");
    expect_true(floor->getCoords() == Coords(1, 1, 0), "addTile should synchronize tile coordinates");
    expect_true(!map->addTile(std::make_shared<CTile>(), 1, 1, 0), "addTile should reject duplicate coordinates");
    expect_true(map->contains(1, 1, 0), "contains should find manually added tiles");
    expect_true(map->getTile(1, 1, 0) == floor, "getTile should return existing tiles without creating defaults");
    expect_true(map->canStep(1, 1, 0), "walkable manual tiles should be passable");

    const auto revision_before_move = map->getNavigationRevision();
    map->moveTile(floor, 2, 1, 0);
    expect_true(map->getNavigationRevision() > revision_before_move, "moving a tile should bump navigation revision");
    expect_true(!map->contains(1, 1, 0) && map->contains(2, 1, 0), "moveTile should relocate the tile index");
    expect_true(map->getTile(2, 1, 0) == floor, "moved tiles should be indexed at their new coordinate");
    expect_true(map->getMovementCost(2, 1, 0) == 1, "movement cost should be available for existing tiles");
    floor->setMovementCost(4);
    expect_true(map->getMovementCost(2, 1, 0) == 4, "map movement cost should read the stored tile value");
    floor->setMovementCost(0);
    expect_true(map->getMovementCost(2, 1, 0) == 1, "map movement cost should clamp invalid tile values");

    auto wall = std::make_shared<CTile>();
    wall->setCanStep(false);
    expect_true(map->addTile(wall, 3, 1, 0), "additional manual tiles should be accepted");
    expect_true(!map->canStep(3, 1, 0), "blocking manual tiles should make coordinates impassable");
    expect_true(!map->canStep(1, 0, 2), "bounded non-wrapped levels should reject out-of-bounds coordinates");

    int visited_tiles = 0;
    map->forTiles([&visited_tiles](std::shared_ptr<CTile>) { visited_tiles++; },
                  [](std::shared_ptr<CTile>) { return true; });
    expect_true(visited_tiles == 2, "forTiles should visit stored tiles");
    map->removeTile(3, 1, 0);
    expect_true(!map->contains(3, 1, 0), "removeTile should erase indexed tiles");

    std::set<std::shared_ptr<CTile>> replacement_tiles;
    replacement_tiles.insert(nullptr);
    replacement_tiles.insert(floor);
    map->setTiles(replacement_tiles);
    expect_true(map->getTiles().size() == 1, "setTiles should ignore null tiles and keep valid tiles");

    auto blocker = std::make_shared<CMapObject>();
    blocker->setName("blockingObject");
    blocker->setCanStep(false);
    blocker->setPosX(2);
    blocker->setPosY(2);
    blocker->setPosZ(0);
    auto marker = std::make_shared<CMapObject>();
    marker->setName("markerObject");
    marker->setCanStep(true);
    marker->setPosX(4);
    marker->setPosY(2);
    marker->setPosZ(0);

    std::set<std::shared_ptr<CMapObject>> objects;
    objects.insert(nullptr);
    objects.insert(blocker);
    objects.insert(marker);
    map->setObjects(objects);
    expect_true(map->getObjects().size() == 2, "setObjects should ignore null objects and index valid objects");
    expect_true(map->getObjectByName("markerObject") == marker, "objects should be searchable by name");
    expect_true(map->getObjectByName("missingObject") == nullptr, "missing object names should return null");
    expect_true(!map->canStep(2, 2, 0), "blocking objects should make coordinates impassable");

    int visited_objects = 0;
    map->forObjects([&visited_objects](std::shared_ptr<CMapObject>) { visited_objects++; },
                    [](std::shared_ptr<CMapObject>) { return true; });
    expect_true(visited_objects == 2, "forObjects should visit indexed objects");

    int marker_visits = 0;
    map->forObjectsAtCoords(
        Coords(4, 2, 0), [&marker_visits](std::shared_ptr<CMapObject>) { marker_visits++; },
        [](std::shared_ptr<CMapObject> object) { return object->getCanStep(); });
    expect_true(marker_visits == 1, "forObjectsAtCoords should filter objects at normalized coordinates");

    const auto old_coords = marker->getCoords();
    marker->setPosX(0);
    marker->setPosY(2);
    map->objectMoved(marker, old_coords, marker->getCoords());
    expect_true(map->getObjectsAtCoords(Coords(4, 2, 0)).empty(),
                "objectMoved should remove stale object cache entries");
    expect_true(map->getObjectsAtCoords(Coords(0, 2, 0)).contains(marker),
                "objectMoved should index objects at their new coordinate");

    auto missing = std::make_shared<CMapObject>();
    missing->setName("missingObject");
    map->removeObject(nullptr);
    map->removeObject(missing);
    map->addNavigationEdge({marker->getCoords(), blocker->getCoords(), true, false, 1, "markerObject"});
    marker->setName("renamedMarker");
    for (const auto *invalid : {"blockingObject", "player", ""}) {
        marker->setName(invalid);
        expect_true(marker->getName() == "renamedMarker" && map->getObjectByName("renamedMarker") == marker &&
                        map->getObjectByName("blockingObject") == blocker,
                    "invalid renames must leave both objects registered under their current names");
    }
    expect_true(!map->getObjectByName("markerObject") && map->getObjectsAtCoords(marker->getCoords()).contains(marker),
                "renaming a registered object must update its name and coordinate indexes together");
    expect_true(map->hasNavigationEdge(marker->getCoords(), blocker->getCoords(), "renamedMarker") &&
                    map->unregisterNavigationEdgesForObject("renamedMarker") == 1,
                "navigation edges must follow their source object's new name");
    map->removeObjectByName("renamedMarker");
    expect_true(!map->getObjectByName("renamedMarker") && map->getObjectsAtCoords(marker->getCoords()).empty(),
                "removeObjectByName must erase a renamed object from both indexes");
    map->removeObjects([](std::shared_ptr<CMapObject> object) { return object->getName() == "blockingObject"; });
    expect_true(map->getObjects().empty(), "removeObjects should erase matching objects from a cloned iteration");
}

void test_tile_movement_cost_deserialization() {
    auto game = nativeTestProfile().run("CGameLoader::loadGame", [] { return CGameLoader::loadGame(); });

    auto omitted = game->createObject<CTile>("GrassTile");
    expect_true(omitted && omitted->getMovementCost() == 1,
                "configured tiles without movementCost should keep the default");

    auto weighted_config = std::make_shared<json>();
    (*weighted_config)["class"] = "CTile";
    (*weighted_config)["properties"]["canStep"] = true;
    (*weighted_config)["properties"]["movementCost"] = 6;
    (*weighted_config)["properties"]["tileType"] = "weighted";
    game->getObjectHandler()->registerConfig("WeightedTile", weighted_config);

    auto weighted = game->createObject<CTile>("WeightedTile");
    expect_true(weighted && weighted->getMovementCost() == 6, "configured movementCost should deserialize onto CTile");

    auto invalid_config = std::make_shared<json>();
    (*invalid_config)["class"] = "CTile";
    (*invalid_config)["properties"]["movementCost"] = -3;
    game->getObjectHandler()->registerConfig("InvalidCostTile", invalid_config);

    auto invalid = game->createObject<CTile>("InvalidCostTile");
    expect_true(invalid && invalid->getMovementCost() == 1,
                "invalid configured movementCost should clamp to one during deserialization");
}

json makeNativeStaticTerrainDocument(const std::shared_ptr<CGame> &game) {
    json palette = json::array();
    for (const auto &type : {"MountainTile", "GroundTile"}) {
        auto config = game->getObjectHandler()->getConfig(type);
        if (!config)
            throw std::logic_error("Static terrain test requires packaged native tile configuration");
        palette[palette.size()] = {{"type", type}, {"configuration", *config}};
    }
    json raster = {{"version", 1},
                   {"levels", json::array({{{"area", "tinyMaze"},
                                            {"level", 0},
                                            {"width", 5},
                                            {"height", 5},
                                            {"palette", palette},
                                            {"rows", json::array({"00000", "01110", "00010", "01110", "00000"})}}})}};
    auto data = json::array();
    for (int index = 0; index < 25; ++index)
        data[index] = 0;
    return {{"properties", {{"x", 1}, {"y", 1}, {"z", 0}, {"staticTerrainData", raster.dump()}}},
            {"tilesets", json::array()},
            {"layers", json::array({{{"type", "tilelayer"},
                                     {"width", 5},
                                     {"height", 5},
                                     {"properties",
                                      {{"level", 0},
                                       {"default", "MountainTile"},
                                       {"outOfBounds", "MountainTile"},
                                       {"xBound", 4},
                                       {"yBound", 4}}},
                                     {"data", data}}})}};
}

std::shared_ptr<CMap> loadNativeStaticTerrainDocument(const std::shared_ptr<CGame> &game, const json &document) {
    auto map = std::make_shared<CMap>();
    map->setGame(game);
    game->setMap(map);
    CMapLoader::loadFromTmx(map, std::make_shared<const json>(document));
    return map;
}

void testTerrainRotationVariationIsDeterministicAndMapScoped() {
    auto game = CGameLoader::loadGame();
    auto document = makeNativeStaticTerrainDocument(game);
    document["properties"].erase("staticTerrainData");
    auto &layer = document["layers"][0];
    layer["width"] = 8;
    layer["height"] = 8;
    layer["properties"]["xBound"] = 7;
    layer["properties"]["yBound"] = 7;
    layer["properties"]["default"] = "GrassTile";
    layer["data"] = json::array();
    for (int i = 0; i < 64; ++i)
        layer["data"][i] = 0;
    document["tilesets"] = json::array({{{"tileproperties", json::object()}}});
    document["tilesets"][0]["tileproperties"]["1"] = {{"type", "GroundTile"}};
    document["tilesets"][0]["tileproperties"]["2"] = {{"type", "MountainTile"}};
    layer["data"][1] = 2;
    layer["data"][2] = 3;

    const auto legacy = loadNativeStaticTerrainDocument(game, document);
    const Coords sample(3, 1, 0);
    expect_true(!legacy->getTerrainRotationVariation() &&
                    legacy->getTile(sample)->getTerrainRotation(*legacy, sample) == 0,
                "legacy maps must remain unrotated");

    document["properties"]["terrainRotationVariation"] = true;
    const auto map = loadNativeStaticTerrainDocument(game, document);
    expect_true(map->getTerrainRotationVariation(), "the authored map opt-in must enable terrain rotations");
    std::vector<std::shared_ptr<CTile>> tiles;
    for (int y = 0; y < 8; ++y)
        for (int x = 0; x < 8; ++x)
            tiles.push_back(map->getTile(x, y, 0));

    const auto revision = map->getNavigationRevision();
    const auto epoch = map->getRoutingEpoch();
    const auto rng = vstd::rng();
    std::vector<int> rotations;
    std::set<int> grassRotations;
    for (const auto &tile : tiles) {
        const auto rotation = tile->getTerrainRotation(*map, tile->getCoords());
        rotations.push_back(rotation);
        if (tile->getTileType() == "grass")
            grassRotations.insert(rotation);
    }
    expect_true(grassRotations == std::set<int>{0, 90, 180, 270},
                "implicit grass cells must use all four quarter turns");
    expect_true(tiles[1]->getTileType() == "ground" && tiles[1]->canStep() && tiles[1]->getMovementCost() == 1 &&
                    rotations[1] != 0 && tiles[2]->getTileType() == "mountain" && !tiles[2]->canStep() &&
                    rotations[2] == 0,
                "authored ground must rotate and mountain must remain unrotated without changing collision");
    expect_true(rotations[11] != 0, "the ownership regression must exercise a nonzero orientation");
    for (std::size_t i = 0; i < tiles.size(); ++i)
        expect_true(tiles[i]->getTerrainRotation(*map, tiles[i]->getCoords()) == rotations[i],
                    "repeated tile queries must not change orientation");
    expect_true(map->getNavigationRevision() == revision && map->getRoutingEpoch() == epoch && vstd::rng() == rng,
                "visual orientation must not invalidate navigation or consume gameplay RNG");

    const auto reloaded = loadNativeStaticTerrainDocument(game, document);
    for (int y = 7; y >= 0; --y)
        for (int x = 7; x >= 0; --x)
            expect_true(reloaded->getTile(x, y, 0)->getTerrainRotation(*reloaded, Coords(x, y, 0)) ==
                            rotations[y * 8 + x],
                        "reloading in a different materialization order must retain terrain orientation");
    legacy->setTiles({tiles[11]});
    expect_true(legacy->getTile(sample) == map->getTile(sample) &&
                    tiles[11]->getTerrainRotation(*legacy, sample) == 0 &&
                    tiles[11]->getTerrainRotation(*map, sample) == rotations[11],
                "one tile retained by two maps must follow the map being displayed");
    for (const auto *type : {"grass", "ground", "desert", "snow", "wasteland", "road", "beach", "mountain", "lava",
                             "water", "swamp", "custom"}) {
        const std::string kind(type);
        CTile tile;
        tile.setTileType(kind);
        const bool varies =
            kind == "grass" || kind == "ground" || kind == "desert" || kind == "snow" || kind == "wasteland";
        expect_true(tile.getTerrainRotation(*map, sample) == (varies ? rotations[11] : 0),
                    "only opted-in terrain types may rotate");
    }
    game->getContext()->shutdown();
}

void testStaticTerrainNativeLookupSnapshotAndCanonicalOverlay() {
    auto game = CGameLoader::loadGame();
    auto map = loadNativeStaticTerrainDocument(game, makeNativeStaticTerrainDocument(game));
    const auto before = map->getTiles().size();
    const auto revision = map->getNavigationRevision();
    const auto recipes = game->getObjectHandler()->getTileRecipeDiagnostics().applications;
    auto service = map->getNavigationService();
    auto snapshot = service->snapshot(map);
    for (int repeat = 0; repeat < 64; ++repeat) {
        expect_true(map->canStep(1, 1, 0) && !map->canStep(1, 2, 0) && !map->canStep(5, 1, 0),
                    "native raster cells must override homogeneous defaults without opening source walls/outside");
        expect_true(snapshot->canStep(Coords(1, 1, 0)) && !snapshot->canStep(Coords(1, 2, 0)),
                    "native snapshot fallback must preserve position-dependent static collision");
        expect_true(map->lookupMovementCost(1, 1, 0) == 1 && snapshot->movementCost(Coords(1, 1, 0)) == 1,
                    "direct and snapshot scalar costs must agree without creating tiles");
    }
    const auto scalar_tiles = map->getTiles().size();
    const auto scalar_revision = map->getNavigationRevision();
    const auto scalar_recipes = game->getObjectHandler()->getTileRecipeDiagnostics().applications;
    std::cout << "STATIC_TERRAIN_WORK "
              << json{{"repeats", 64},
                      {"tilesBefore", before},
                      {"tilesAfter", scalar_tiles},
                      {"revisionBefore", revision},
                      {"revisionAfter", scalar_revision},
                      {"recipesBefore", recipes},
                      {"recipesAfter", scalar_recipes},
                      {"tileDelta", scalar_tiles - before},
                      {"revisionDelta", scalar_revision - revision},
                      {"recipeDelta", scalar_recipes - recipes}}
                     .dump()
              << '\n';
    expect_true(before == 0 && map->getTiles().size() == before && map->getNavigationRevision() == revision &&
                    game->getObjectHandler()->getTileRecipeDiagnostics().applications == recipes,
                "fixed scalar/snapshot work must not materialize tiles, invoke tile recipes or invalidate routing");
    const auto outside_recipes = game->getObjectHandler()->getTileRecipeDiagnostics().applications;
    for (int repeat = 0; repeat < 64; ++repeat)
        expect_true(map->lookupMovementCost(5, 1, 0) == 1 && snapshot->movementCost(Coords(5, 1, 0)) == 1,
                    "bound palette fallback cost must retain the minimum-one scalar contract outside the raster");
    const auto outside_after = game->getObjectHandler()->getTileRecipeDiagnostics().applications;
    std::cout << "STATIC_TERRAIN_OUTSIDE_COST "
              << json{{"repeats", 64},
                      {"recipesBefore", outside_recipes},
                      {"recipesAfter", outside_after},
                      {"recipeDelta", outside_after - outside_recipes}}
                     .dump()
              << '\n';
    expect_true(outside_after == outside_recipes && map->getTiles().size() == before,
                "bound palette fallback cost must not construct transient or canonical tiles");
    const auto path = service->findPath(map, Coords(1, 1, 0), Coords(1, 3, 0));
    expect_true(path.size() == 6 && std::ranges::find(path, Coords(1, 2, 0)) == path.end(),
                "real native navigation must follow the six-step bend instead of crossing its masonry");
    auto floor = map->getTile(1, 1, 0);
    auto wall = map->getTile(1, 2, 0);
    expect_true(floor && wall && floor != wall && floor->getTypeId() == "GroundTile" &&
                    wall->getTypeId() == "MountainTile" && floor->getCoords() == Coords(1, 1, 0) &&
                    wall->getCoords() == Coords(1, 2, 0) && wall->getGame() == game && wall->getMap() == map,
                "getTile must materialize coordinate-specific native objects with canonical map ownership");
    for (int repeat = 0; repeat < 64; ++repeat)
        expect_true(map->getTile(1, 1, 0) == floor && map->getTile(1, 2, 0) == wall,
                    "repeated rendering/API lookups must reuse each canonical promoted tile");
    expect_true(map->getTiles().size() == before + 2, "promotion growth is bounded by distinct queried coordinates");
    auto before_mutation = service->snapshot(map);
    wall->setCanStep(true);
    wall->setMovementCost(7);
    wall->setStringProperty("staticMutationMarker", "retained");
    expect_true(!before_mutation->isCurrent() && map->canStep(1, 2, 0) && map->lookupMovementCost(1, 2, 0) == 7,
                "canonical overlay mutations must invalidate cached routing and override immutable terrain");
    auto changed = service->snapshot(map);
    expect_true(changed->canStep(Coords(1, 2, 0)) && changed->movementCost(Coords(1, 2, 0)) == 7,
                "fresh snapshots must retain canonical tile collision/cost mutations");
    wall->setMovementCost(0);
    expect_true(map->lookupMovementCost(1, 2, 0) == 1 && service->snapshot(map)->movementCost(Coords(1, 2, 0)) == 1,
                "zero overlay cost input must retain the existing native minimum-one contract");
    wall->setMovementCost(7);
    auto original_floor = game->getObjectHandler()->getConfig("GroundTile");
    auto changed_floor = std::make_shared<json>(*original_floor);
    (*changed_floor)["properties"]["canStep"] = false;
    game->getObjectHandler()->registerConfig("GroundTile", changed_floor);
    bool overlay_retained = false;
    try {
        overlay_retained = map->canStep(1, 2, 0) && map->lookupMovementCost(1, 2, 0) == 7;
    } catch (const std::exception &) {
    }
    expect_true(overlay_retained,
                "a canonical materialized override precedes static palette admission for both collision and cost");
    bool base_refused = false;
    try {
        static_cast<void>(map->lookupMovementCost(2, 1, 0));
    } catch (const std::exception &) {
        base_refused = true;
    }
    expect_true(base_refused, "unmaterialized base terrain still refuses changed palette resources");
    game->getObjectHandler()->registerConfig("GroundTile", original_floor);
    auto blocker = std::make_shared<CMapObject>();
    blocker->setGame(game);
    blocker->setName("staticRasterActorBlocker");
    blocker->setCanStep(false);
    blocker->setPosX(3);
    blocker->setPosY(2);
    blocker->setPosZ(0);
    map->addObject(blocker);
    expect_true(!map->canStep(3, 2, 0) && !service->snapshot(map)->canStep(Coords(3, 2, 0)),
                "actual map objects must still block an otherwise open immutable cell");
    auto outside_tile = map->getTile(5, 1, 0);
    expect_true(outside_tile && outside_tile->getTypeId() == "MountainTile" &&
                    outside_tile->getCoords() == Coords(5, 1, 0) && map->getTile(5, 1, 0) == outside_tile &&
                    map->getTiles().size() == before + 3,
                "outside materialization must use a canonical fallback tile without indexing outside the raster");
    auto unbound_config = std::make_shared<json>(*game->getObjectHandler()->getConfig("MountainTile"));
    game->getObjectHandler()->registerConfig("staticUnboundOutsideTile", unbound_config);
    map->setOutOfBoundsTiles({{0, "staticUnboundOutsideTile"}});
    const auto unbound_before = game->getObjectHandler()->getTileRecipeDiagnostics().applications;
    expect_true(!map->canStep(6, 1, 0) && map->lookupMovementCost(6, 1, 0) == 1,
                "a fallback id outside the validated palette must retain its native constructor path");
    expect_true(game->getObjectHandler()->getTileRecipeDiagnostics().applications == unbound_before + 2,
                "an unbound fallback must not inherit scalar admission from an equal palette configuration");
    game->getContext()->shutdown();
}

void testStaticTerrainStrictAdmissionAndLegacyMapCompatibility() {
    auto game = CGameLoader::loadGame();
    const auto original = makeNativeStaticTerrainDocument(game);
    const auto raster = json::parse(original["properties"]["staticTerrainData"].get<std::string>());
    std::vector<json> malformed;
    for (int kind = 0; kind < 8; ++kind) {
        auto changed = raster;
        auto &level = changed["levels"][0];
        if (kind == 0)
            changed["version"] = 2;
        if (kind == 1)
            level["width"] = 0;
        if (kind == 2) {
            auto duplicate = level;
            changed["levels"][changed["levels"].size()] = duplicate;
        }
        if (kind == 3)
            level["rows"][1] = "011f0";
        if (kind == 4)
            level["palette"][0]["type"] = "missingStaticTerrainTile";
        if (kind == 5)
            level["palette"][0]["configuration"]["properties"]["canStep"] = true;
        if (kind == 6) {
            level["width"] = 6;
            level["rows"] = json::array({"000000", "011100", "000100", "011100", "000000"});
        }
        if (kind == 7)
            level["height"] = 65537;
        auto document = original;
        document["properties"]["staticTerrainData"] = changed.dump();
        malformed.push_back(std::move(document));
    }
    auto wrong_kind = original;
    wrong_kind["properties"]["staticTerrainData"] = json::object();
    malformed.push_back(std::move(wrong_kind));
    for (const auto &[field, expected] : std::vector<std::pair<std::string, unsigned long long>>{
             {"version", 1}, {"level", 0}, {"width", 5}, {"height", 5}}) {
        for (const auto &literal :
             {std::to_string(4294967296ULL + expected), std::string("18446744073709551615"), std::string("2147483648"),
              std::string("-2147483649"), std::string("-9223372036854775808")}) {
            auto changed = raster;
            auto &parent = field == "version" ? changed : changed["levels"][0];
            parent[field] = "staticIntegerSentinel";
            auto text = changed.dump();
            const auto sentinel = text.find("\"staticIntegerSentinel\"");
            if (sentinel == std::string::npos)
                throw std::logic_error("Integer test sentinel missing");
            text.replace(sentinel, std::string("\"staticIntegerSentinel\"").size(), literal);
            auto document = original;
            document["properties"]["staticTerrainData"] = text;
            malformed.push_back(std::move(document));
        }
    }
    for (const auto &document : malformed) {
        bool rejected = false;
        try {
            loadNativeStaticTerrainDocument(game, document);
        } catch (const std::exception &) {
            rejected = true;
        }
        expect_true(rejected, "actual native loader must reject malformed/changed/unbounded static terrain");
    }
    auto deeply_nested = original;
    deeply_nested["properties"]["staticTerrainData"] = std::string(17, '[') + "0" + std::string(17, ']');
    bool rejected_depth = false;
    try {
        loadNativeStaticTerrainDocument(game, deeply_nested);
    } catch (const std::exception &error) {
        rejected_depth = std::string(error.what()).find("nesting") != std::string::npos;
    }
    expect_true(rejected_depth,
                "descriptor nesting must be rejected by the local preflight before recursive JSON decode");
    auto document = original;
    document["properties"].erase("staticTerrainData");
    auto legacy = loadNativeStaticTerrainDocument(game, document);
    auto serialized = CSerialization::serializeExpected(legacy);
    expect_true(!legacy->canStep(1, 1, 0) && serialized && !(*serialized)["properties"].contains("staticTerrainData"),
                "unopted legacy maps retain homogeneous defaults and their original saved property shape");
    auto legacy_tile = legacy->getTile(1, 1, 0);
    for (const int input : {0, -9}) {
        legacy_tile->setMovementCost(input);
        expect_true(legacy->lookupMovementCost(1, 1, 0) == 1 && legacy->getMovementCost(1, 1, 0) == 1,
                    "unopted stored tiles retain the native minimum-one cost contract for zero/negative input");
    }
    auto zero_config = std::make_shared<json>(*game->getObjectHandler()->getConfig("GroundTile"));
    (*zero_config)["properties"]["movementCost"] = 0;
    game->getObjectHandler()->registerConfig("staticZeroCostTile", zero_config);
    auto zero_raster = raster;
    zero_raster["levels"][0]["palette"][1] = {{"type", "staticZeroCostTile"}, {"configuration", *zero_config}};
    auto zero_document = original;
    zero_document["properties"]["staticTerrainData"] = zero_raster.dump();
    auto zero_map = loadNativeStaticTerrainDocument(game, zero_document);
    expect_true(zero_map->lookupMovementCost(1, 1, 0) == 1 &&
                    zero_map->getNavigationService()->snapshot(zero_map)->movementCost(Coords(1, 1, 0)) == 1,
                "a zero palette cost input retains the existing native static-recipe minimum-one contract");
    auto map = loadNativeStaticTerrainDocument(game, original);
    auto snapshot = map->getNavigationService()->snapshot(map);
    auto previous = game->getObjectHandler()->getConfig("GroundTile");
    auto changed_config = std::make_shared<json>(*previous);
    (*changed_config)["properties"]["canStep"] = false;
    game->getObjectHandler()->registerConfig("GroundTile", changed_config);
    bool rejected = false;
    try {
        static_cast<void>(map->canStep(1, 1, 0));
    } catch (const std::exception &) {
        rejected = true;
    }
    expect_true(rejected && !snapshot->isCurrent(),
                "changed live palette configuration must invalidate old snapshots and refuse stale scalar terrain");
    game->getObjectHandler()->registerConfig("GroundTile", previous);
    expect_true(map->canStep(1, 1, 0), "restoring the exact palette must restore scalar admission");
    auto foreign_game = CGameLoader::loadGame();
    foreign_game->getObjectHandler()->registerConfig("GroundTile", changed_config);
    const auto old_handler = game->getObjectHandler();
    const auto foreign_handler = foreign_game->getObjectHandler();
    for (int attempt = 0;
         attempt < 16 && old_handler->getNavigationConfigRevision() != foreign_handler->getNavigationConfigRevision();
         ++attempt) {
        auto lower = old_handler->getNavigationConfigRevision() < foreign_handler->getNavigationConfigRevision()
                         ? old_handler
                         : foreign_handler;
        lower->registerConfig("staticRevisionPadding" + std::to_string(attempt), previous);
    }
    expect_true(old_handler->getNavigationConfigRevision() == foreign_handler->getNavigationConfigRevision(),
                "the native foreign-handler control must use equal numeric configuration revisions");
    static_cast<void>(map->canStep(1, 1, 0));
    map->setGame(foreign_game);
    rejected = false;
    try {
        static_cast<void>(map->canStep(1, 1, 0));
    } catch (const std::exception &) {
        rejected = true;
    }
    map->setGame(game);
    expect_true(rejected, "equal revisions from a different handler must not authorize stale palette bindings");
    foreign_game->getContext()->shutdown();
    game->getContext()->shutdown();
}

void testStaticTerrainRealSaveReloadPreservesMaterializedMutation() {
    auto game = CGameLoader::loadGame();
    auto document = makeNativeStaticTerrainDocument(game);
    document["properties"]["terrainRotationVariation"] = true;
    const auto items = std::filesystem::path(game->getResourcesProvider()->getPath("config/items.json"));
    expect_true(!items.empty(), "static terrain persistence fixture needs packaged resource roots");
    if (items.empty())
        return;
    const auto nonce = std::to_string(std::chrono::steady_clock::now().time_since_epoch().count());
    const auto map_name = "unit-static-terrain-" + nonce;
    const auto directory = items.parent_path().parent_path() / "maps" / map_name;
    std::filesystem::create_directories(directory);
    const auto map_file = directory / "map.json";
    {
        std::ofstream stream(map_file);
        stream << document.dump();
    }
    CGameLoader::startGameWithPlayer(game, map_name, "Warrior");
    auto map = game->getMap();
    expect_true(map && map->getMapName() == map_name && map->canStep(1, 1, 0),
                "save regression must start the actual authored tiny raster map");
    if (!map || map->getMapName() != map_name) {
        game->getContext()->shutdown();
        return;
    }
    auto tile = map->getTile(1, 2, 0);
    tile->setCanStep(true);
    tile->setMovementCost(7);
    tile->setStringProperty("staticMutationMarker", "saved");
    map->getPlayer()->setGold(37);
    const Coords groundCell(1, 1, 0);
    const int rotation = map->getTile(groundCell)->getTerrainRotation(*map, groundCell);
    expect_true(rotation != 0, "save fixture must exercise a visible quarter turn");
    const auto count = map->getTiles().size();
    const auto slot = "native-static-terrain-" + nonce;
    const bool saved = CMapLoader::saveWithResult(map, slot);
    expect_true(saved, "the normal native save envelope must include raster and complete materialized state");
    if (!saved) {
        game->getContext()->shutdown();
        return;
    }
    auto restored_game = CGameLoader::loadGame();
    CGameLoader::startGameWithPlayer(restored_game, "empty", "Warrior");
    auto previous = restored_game->getMap();
    CGameLoader::loadSavedGame(restored_game, slot);
    auto restored = restored_game->getMap();
    const bool loaded = restored && restored != previous && restored->getMapName() == map_name;
    expect_true(loaded, "verified native restore must load the same authored raster descriptor");
    bool intact = false;
    if (loaded) {
        expect_true(restored->getTile(groundCell)->getTerrainRotation(*restored, groundCell) == rotation,
                    "a new game session must restore authored orientation from map metadata");
        auto actual = restored->getTile(1, 2, 0);
        intact = actual && actual != tile && actual->getGame() == restored_game && actual->getMap() == restored &&
                 actual->getCoords() == Coords(1, 2, 0) && actual->canStep() && actual->getMovementCost() == 7 &&
                 actual->getStringProperty("staticMutationMarker") == "saved" && restored->getTile(1, 2, 0) == actual &&
                 restored->getPlayer()->getGold() == 37 && restored->getTiles().size() == count &&
                 restored->canStep(1, 1, 0) && !restored->canStep(2, 2, 0) && !restored->canStep(5, 1, 0);
    }
    expect_true(intact, "verified restore preserves canonical tile identity, arbitrary mutation, owner and hero state");
    const auto invalid_slot = slot + "-changed-raster";
    bool rejected_change = false;
    if (loaded && intact) {
        auto altered = CSerialization::serializeExpected(map);
        if (altered) {
            auto raster = json::parse((*altered)["properties"]["staticTerrainData"].get<std::string>());
            raster["levels"][0]["rows"][1] = "00000";
            (*altered)["properties"]["staticTerrainData"] = raster.dump();
            auto envelope = CSaveFormat::buildEnvelope(std::make_shared<json>(std::move(*altered)), map_name);
            const bool written =
                envelope && game->getResourcesProvider()->save(CSaveFormat::primaryPath(invalid_slot), *envelope);
            expect_true(written, "changed descriptor control must reach real saved-map loading");
            if (written) {
                CGameLoader::loadSavedGame(restored_game, invalid_slot);
                rejected_change = restored_game->getMap() == restored && restored->getPlayer()->getGold() == 37 &&
                                  restored->getTile(1, 2, 0)->getStringProperty("staticMutationMarker") == "saved";
            }
        }
    }
    expect_true(rejected_change, "a saved raster that differs from authored resources must not replace the active map");
    if (loaded && intact && rejected_change) {
        for (const auto &owned_slot : {slot, invalid_slot}) {
            for (const auto &logical : {CSaveFormat::primaryPath(owned_slot), CSaveFormat::backupPath(owned_slot)}) {
                const auto actual = game->getResourcesProvider()->getPath(logical);
                if (!actual.empty())
                    std::filesystem::remove(actual);
            }
        }
        std::filesystem::remove(map_file);
        std::filesystem::remove(directory);
    }
    restored_game->getContext()->shutdown();
    game->getContext()->shutdown();
}

void test_map_movement_cost_default_lookup_without_materializing() {
    auto game = nativeTestProfile().run("CGameLoader::loadGame", [] { return CGameLoader::loadGame(); });
    auto map = std::make_shared<CMap>();
    game->setMap(map);
    map->setGame(game);
    map->setXBounds({{0, 3}});
    map->setYBounds({{0, 3}});

    auto default_config = std::make_shared<json>();
    (*default_config)["class"] = "CTile";
    (*default_config)["properties"]["canStep"] = true;
    (*default_config)["properties"]["movementCost"] = 7;
    (*default_config)["properties"]["tileType"] = "weightedDefault";
    game->getObjectHandler()->registerConfig("WeightedDefaultTile", default_config);

    auto edge_config = std::make_shared<json>();
    (*edge_config)["class"] = "CTile";
    (*edge_config)["properties"]["canStep"] = false;
    (*edge_config)["properties"]["movementCost"] = 9;
    (*edge_config)["properties"]["tileType"] = "weightedEdge";
    game->getObjectHandler()->registerConfig("WeightedEdgeTile", edge_config);

    map->setDefaultTiles({{0, "WeightedDefaultTile"}});
    map->setOutOfBoundsTiles({{0, "WeightedEdgeTile"}});

    const auto initial_tile_count = map->getTiles().size();
    const auto initial_navigation_revision = map->getNavigationRevision();

    expect_true(map->lookupMovementCost(1, 1, 0) == 7,
                "movement cost should read configured default tile cost without an explicit tile");
    expect_true(map->lookupMovementCost(4, 1, 0) == 9,
                "movement cost should read configured out-of-bounds tile cost without an explicit tile");
    expect_true(map->getTiles().size() == initial_tile_count,
                "movement cost lookup should not materialize default or out-of-bounds tiles");
    expect_true(!map->contains(1, 1, 0), "default cost lookup should leave the sparse coordinate empty");
    expect_true(!map->contains(4, 1, 0), "out-of-bounds cost lookup should leave the sparse coordinate empty");
    expect_true(map->getNavigationRevision() == initial_navigation_revision,
                "non-materializing movement cost lookup should not bump navigation revision");
}

void test_navigation_step_cost_preserves_terrain_and_prices_connectors() {
    auto game = std::make_shared<CGame>();
    auto map = std::make_shared<CMap>();
    map->setGame(game);
    game->setMap(map);
    map->setXBounds({{0, 8}, {1, 8}});
    map->setYBounds({{0, 2}, {1, 2}});
    map->setWrapX({{0, 1}});
    const Coords source(0, 0, 0), target(5, 0, 1);
    auto tile = std::make_shared<CTile>();
    tile->setGame(game);
    tile->setMovementCost(3);
    map->addTile(tile, target.x, target.y, target.z);
    map->registerNavigationEdge({source, target, true, true, 8});
    const auto tile_count = map->getTiles().size();
    const auto revision = map->getNavigationRevision();
    expect_true(map->lookupNavigationStepCost(source, target) == 10, "connector should add its surcharge to terrain");
    expect_true(map->lookupNavigationStepCost(target, source) == 8,
                "reverse connector should use its destination terrain");
    expect_true(map->lookupNavigationStepCost(Coords(9, 0, 0), target) == 10, "cost query should normalize endpoints");
    expect_true(map->lookupNavigationStepCost(Coords(4, 0, 1), target) == 3,
                "ordinary adjacency should keep terrain cost");
    expect_true(map->getTiles().size() == tile_count && map->getNavigationRevision() == revision,
                "cost lookup must not materialize tiles or invalidate navigation");
    map->registerNavigationEdge({source, target, false, false, 1});
    expect_true(map->lookupNavigationStepCost(source, target) == 10,
                "disabled cheap connector should not affect costs");
    map->registerNavigationEdge({source, target, true, false, 4});
    expect_true(map->lookupNavigationStepCost(source, target) == 6,
                "duplicate connectors should use their minimum cost");
    expect_true(map->lookupNavigationStepCost(target, source) == 8,
                "one-way connector must not discount reverse costs");
    map->registerNavigationEdge({Coords(4, 0, 1), target, true, false, 20});
    expect_true(map->lookupNavigationStepCost(Coords(4, 0, 1), target) == 3,
                "cardinal movement should beat an overlapping edge");
    map->registerNavigationEdge({Coords(2, 0, 0), target, true, false, -4});
    expect_true(map->getNavigationEdges().back().movementCost == 1, "registered edge costs should clamp to one");
    expect_true(map->lookupNavigationStepCost(Coords(2, 0, 0), target) == 3,
                "default connector should keep terrain pricing");
    map->registerNavigationEdge({Coords(3, 0, 0), target, true, false, std::numeric_limits<int>::max()});
    expect_true(map->lookupNavigationStepCost(Coords(3, 0, 0), target) ==
                    static_cast<std::int64_t>(std::numeric_limits<int>::max()) + 2,
                "a connector cost above the 32-bit limit must remain a positive exact price");
}

void test_map_navigation_edges_update_revision() {
    auto map = std::make_shared<CMap>();
    map->setXBounds({{0, 4}});
    map->setYBounds({{0, 4}});
    map->setWrapX({{0, 1}});

    const auto initial_revision = map->getNavigationRevision();
    CNavigationEdge bridge;
    bridge.source = Coords(-1, 2, 0);
    bridge.target = Coords(1, 2, 0);
    bridge.enabled = true;
    bridge.bidirectional = true;
    bridge.movementCost = 3;
    bridge.sourceObjectName = "ropeBridge";

    map->addNavigationEdge(bridge);
    expect_true(map->getNavigationRevision() > initial_revision,
                "adding a navigation edge should bump navigation revision");

    const auto revision_after_add = map->getNavigationRevision();
    const auto edges = map->navigationEdgesSnapshot();
    expect_true(map->hasEnabledNavigationEdges() && map->hasNavigationEdge(bridge.source, bridge.target, "ropeBridge"),
                "locked edge queries must normalize wrapped coordinates and match the source");
    expect_true(!map->hasNavigationEdge(bridge.source, bridge.target, std::nullopt),
                "an unnamed edge query must not match a named source");
    expect_true(edges.size() == 1, "added navigation edge should be stored by the map");
    expect_true(edges.front().source == Coords(4, 2, 0), "navigation edge source should be normalized");
    expect_true(edges.front().target == Coords(1, 2, 0), "navigation edge target should be normalized");
    expect_true(edges.front().enabled, "navigation edge should preserve enabled state");
    expect_true(edges.front().bidirectional, "navigation edge should preserve directionality");
    expect_true(edges.front().movementCost == 3, "navigation edge should preserve movement cost");
    expect_true(edges.front().sourceObjectName == std::optional<std::string>("ropeBridge"),
                "navigation edge should preserve source object name");

    const std::optional<std::string> bridge_name = "ropeBridge";
    expect_true(!map->removeNavigationEdge(Coords(4, 2, 0), Coords(0, 2, 0), bridge_name),
                "removing a missing navigation edge should report false");
    expect_true(map->getNavigationRevision() == revision_after_add,
                "removing a missing navigation edge should not bump navigation revision");

    expect_true(map->removeNavigationEdge(Coords(-1, 2, 0), Coords(1, 2, 0), bridge_name),
                "removing an existing navigation edge should report true");
    expect_true(map->getNavigationEdges().empty(), "removed navigation edge should leave map storage");
    expect_true(!map->hasEnabledNavigationEdges() && edges.size() == 1 && edges.front().sourceObjectName == bridge_name,
                "a snapshot must retain the old edge after live removal");
    expect_true(map->getNavigationRevision() > revision_after_add,
                "removing an existing navigation edge should bump navigation revision");

    // Coordinate a worker read with replacement, without making timing a pass condition.
    std::promise<void> reading;
    auto started = reading.get_future();
    std::uint64_t observed_revision = 0;
    std::vector<CNavigationEdge> observed;
    std::jthread reader;
    {
        std::lock_guard editing(map->getNavigationMutex());
        reader = std::jthread([&] {
            reading.set_value();
            observed_revision = map->getNavigationRevision();
            observed = map->navigationEdgesSnapshot();
        });
        started.wait();
        bridge.enabled = false;
        map->addNavigationEdge(bridge);
    }
    reader.join();
    expect_true(observed_revision == map->getNavigationRevision(),
                "the navigation revision must not be read in the middle of a locked edit");
    expect_true(observed.size() == 1 && !observed.front().enabled &&
                    map->hasNavigationEdge(bridge.source, bridge.target, bridge_name) &&
                    !map->hasEnabledNavigationEdges(),
                "a reader must see the completed edit and distinguish registered from enabled edges");
    expect_true(!contains_coords(map->getNavigationNeighbors(bridge.source), bridge.target),
                "a disabled bridge must not create a neighbor");
}

void test_map_navigation_neighbors_include_registered_edges() {
    auto map = std::make_shared<CMap>();
    const Coords origin(2, 2, 0);

    auto base_neighbors = map->getNavigationNeighbors(origin);
    expect_true(contains_coords(base_neighbors, origin + EAST), "navigation neighbors should include east cardinal");
    expect_true(contains_coords(base_neighbors, origin + WEST), "navigation neighbors should include west cardinal");
    expect_true(contains_coords(base_neighbors, origin + SOUTH), "navigation neighbors should include south cardinal");
    expect_true(contains_coords(base_neighbors, origin + NORTH), "navigation neighbors should include north cardinal");
    expect_true(!contains_coords(base_neighbors, origin),
                "navigation neighbors should not include self unless requested");
    expect_true(contains_coords(map->getNavigationNeighbors(origin, true), origin),
                "navigation neighbors should include self when requested");

    CNavigationEdge portal;
    portal.source = origin;
    portal.target = Coords(9, 9, 0);
    portal.enabled = true;
    portal.sourceObjectName = "portal";
    map->registerNavigationEdge(portal);

    CNavigationEdge closed_portal;
    closed_portal.source = origin;
    closed_portal.target = Coords(8, 8, 0);
    closed_portal.enabled = false;
    closed_portal.sourceObjectName = "portal";
    map->registerNavigationEdge(closed_portal);

    CNavigationEdge bridge;
    bridge.source = Coords(6, 2, 0);
    bridge.target = origin;
    bridge.enabled = true;
    bridge.bidirectional = true;
    bridge.sourceObjectName = "bridge";
    map->registerNavigationEdge(bridge);

    auto edge_neighbors = map->getNavigationNeighbors(origin);
    expect_true(contains_coords(edge_neighbors, portal.target),
                "navigation neighbors should include enabled edge targets");
    expect_true(!contains_coords(edge_neighbors, closed_portal.target),
                "navigation neighbors should exclude disabled edge targets");
    expect_true(contains_coords(edge_neighbors, bridge.source),
                "navigation neighbors should include reverse targets for bidirectional edges");

    const auto revision_after_edges = map->getNavigationRevision();
    expect_true(map->unregisterNavigationEdgesForObject("portal") == 2,
                "unregistering by object name should remove all matching navigation edges");
    auto remaining_neighbors = map->getNavigationNeighbors(origin);
    expect_true(!contains_coords(remaining_neighbors, portal.target),
                "unregistered navigation edges should no longer be returned");
    expect_true(contains_coords(remaining_neighbors, bridge.source),
                "unregistering one object should leave other object edges active");
    expect_true(map->getNavigationRevision() > revision_after_edges,
                "unregistering matching navigation edges should bump navigation revision");

    const auto revision_after_missing = map->getNavigationRevision();
    expect_true(map->unregisterNavigationEdgesForObject("missing") == 0,
                "unregistering a missing object name should remove no edges");
    expect_true(map->getNavigationRevision() == revision_after_missing,
                "unregistering a missing object name should not bump navigation revision");
}

void test_map_dump_paths_uses_navigation_neighbors() {
    auto game = nativeTestProfile().run("CGameLoader::loadGame", [] { return CGameLoader::loadGame(); });
    auto map = std::make_shared<CMap>();
    game->setMap(map);
    map->setGame(game);
    map->setXBounds({{0, 10}});
    map->setYBounds({{0, 0}});

    for (int x = 0; x <= 10; ++x) {
        auto blocked = std::make_shared<CTile>();
        blocked->setCanStep(false);
        expect_true(map->addTile(blocked, x, 0, 0), "blocked dump-path fixture tile should be added");
    }

    for (int x : {0, 10}) {
        map->removeTile(x, 0, 0);
        auto open = std::make_shared<CTile>();
        open->setCanStep(true);
        expect_true(map->addTile(open, x, 0, 0), "open dump-path fixture tile should be added");
    }

    CNavigationEdge edge;
    edge.source = Coords(0, 0, 0);
    edge.target = Coords(10, 0, 0);
    edge.enabled = true;
    map->registerNavigationEdge(edge);

    auto player = std::make_shared<CPlayer>();
    player->setBaseStats(creature_stats());
    map->setPlayer(player);

    const auto output_path = std::filesystem::temp_directory_path() / "navigation-neighbor-path-dump.png";
    std::filesystem::remove(output_path);
    map->dumpPaths(output_path.string());

    expect_true(std::filesystem::exists(output_path), "navigation-neighbor path dump should create a PNG");
    expect_true(std::filesystem::file_size(output_path) > 0, "navigation-neighbor path dump should be non-empty");
    auto [width, height] = read_png_dimensions(output_path);
    expect_true(width == 44 && height == 4,
                "navigation-neighbor path dump should include the authored edge target in its bounds");
    std::filesystem::remove(output_path);
}

void test_map_defensive_branches_and_strict_validation() {
    auto map = std::make_shared<CMap>();
    map->setXBounds({{0, -1}});
    map->setYBounds({{0, 0}});
    map->setWrapX({{0, 1}});
    expect_true(map->normalizeCoords(Coords(5, 0, 0)) == Coords(5, 0, 0),
                "wrapped normalization should leave invalid bounds unchanged");

    map->setXBounds({{0, 2}});
    auto bounds = map->getBounds();
    expect_true(bounds.at(0) == std::make_pair(2, 0), "getBounds should return combined bounds");
    expect_true(map->getAdjacentCoords(Coords(1, 1, 0)).size() == 4,
                "non-wrapped adjacency should return four neighbors");

    auto located = std::make_shared<CMapObject>();
    located->setName("locatedObject");
    located->setCanStep(false);
    located->setPosX(1);
    located->setPosY(0);
    located->setPosZ(0);
    map->addObject(located);
    expect_true(map->getLocationByName("locatedObject") == Coords(1, 0, 0),
                "getLocationByName should return existing object coordinates");
    expect_true(map->getLocationByName("missingObject") == ZERO,
                "getLocationByName should return ZERO for missing objects");
    expect_true(map->addObjectByName("CMapObject", Coords(1, 0, 0)).empty(),
                "addObjectByName should return an empty name for blocked coordinates");

    auto named_tile = std::make_shared<CTile>();
    named_tile->setTileType("namedTile");
    expect_true(map->addTile(named_tile, 0, 0, 0), "fixture tile should be added");
    expect_true(map->getTile(Coords(0, 0, 0)) == named_tile, "coordinate getTile overload should return stored tiles");
    expect_true(map->getTiles().size() == 1, "getTiles should return stored tile snapshots");
    expect_true(map->getObjects().size() == 1, "getObjects should return stored object snapshots");
    expect_true(map->getObjectsAtCoords(Coords(99, 99, 0)).empty(),
                "empty coordinate lookups should return an empty set");

    map->setPlayer(nullptr);

    std::string error;
    auto empty_map = std::make_shared<CMap>();
    expect_true(!empty_map->restorePlayerAfterLoad(error) && error == "saved map does not contain a player object",
                "restorePlayerAfterLoad should reject maps without a player");

    auto invalid_player_map = std::make_shared<CMap>();
    auto invalid_player = std::make_shared<CPlayer>();
    invalid_player->setBaseStats(creature_stats());
    invalid_player->setName("notPlayer");
    invalid_player_map->addObject(invalid_player);
    expect_true(!invalid_player_map->restorePlayerAfterLoad(error) &&
                    error == "saved player object is not named player",
                "restorePlayerAfterLoad should reject non-canonical player names");

    auto duplicate_player_map = std::make_shared<CMap>();
    auto first_player = std::make_shared<CPlayer>();
    first_player->setBaseStats(creature_stats());
    first_player->setName("firstPlayer");
    auto second_player = std::make_shared<CPlayer>();
    second_player->setBaseStats(creature_stats());
    second_player->setName("secondPlayer");
    duplicate_player_map->addObject(first_player);
    duplicate_player_map->addObject(second_player);
    expect_true(duplicate_player_map->getObjects().size() == 2, "both distinct player objects must be registered");
    expect_true(!duplicate_player_map->restorePlayerAfterLoad(error) &&
                    error == "saved map contains multiple player objects",
                "restorePlayerAfterLoad should reject multiple player instances");

    auto duplicate_name = std::make_shared<CMapObject>();
    duplicate_name->setName("locatedObject");
    map->addObject(nullptr);
    map->addObject(duplicate_name);
    expect_true(map->getObjects().size() == 1, "addObject should ignore null and duplicate objects");

    {
        expect_runtime_error([&]() { map->setObjectsChecked({nullptr}); },
                             "strict setObjects should reject null objects");

        auto empty_name = std::make_shared<CMapObject>();
        empty_name->setName("");
        expect_runtime_error([&]() { map->setObjectsChecked({empty_name}); },
                             "strict setObjects should reject empty object names");
    }

    map->dumpPaths("/tmp/no-player-map-paths.txt");
    map->setTriggers({nullptr});
    map->objectMoved(nullptr, ZERO, ZERO);
    expect_true(map->getTriggers().empty(), "null triggers should be ignored");

    auto normal_trigger = std::make_shared<CTrigger>();
    normal_trigger->setObject("locatedObject");
    normal_trigger->setEvent("onTurn");
    auto custom_trigger = std::make_shared<CCustomTrigger>("locatedObject", "onDestroy", [](auto, auto) {});
    map->setTriggers({normal_trigger, custom_trigger});
    auto restored_triggers = map->getTriggers();
    expect_true(restored_triggers.contains(normal_trigger) && !restored_triggers.contains(custom_trigger),
                "getTriggers should omit custom trigger callbacks from serialized trigger snapshots");
}

void test_map_move_interrupts_invalid_planned_steps() {
    auto game = nativeTestProfile().run("CGameLoader::loadGame", [] { return CGameLoader::loadGame(); });
    auto map = std::make_shared<CMap>();
    game->setMap(map);
    map->setGame(game);
    map->setXBounds({{0, 2}});
    map->setYBounds({{0, 2}});
    for (int y = 0; y <= 2; ++y) {
        for (int x = 0; x <= 2; ++x) {
            auto tile = std::make_shared<CTile>();
            tile->setCanStep(!(x == 2 && y == 1));
            map->addTile(tile, x, y, 0);
        }
    }

    auto removing_controller = std::make_shared<FixedStepController>(Coords(1, 0, 0), true);
    auto removed_creature = test_creature(game, "removedCreature", Coords(0, 0, 0), removing_controller);
    map->addObject(removed_creature);
    map->move();
    expect_true(removing_controller->interruptCount == 1,
                "move should interrupt creatures removed before their planned step is committed");
    expect_true(map->getObjectByName("removedCreature") == nullptr,
                "fixture creature should have removed itself during planning");

    auto blocked_controller = std::make_shared<FixedStepController>(Coords(2, 1, 0));
    auto blocked_creature = test_creature(game, "blockedCreature", Coords(1, 1, 0), blocked_controller);
    map->addObject(blocked_creature);
    map->move();
    expect_true(blocked_controller->interruptCount == 1,
                "move should interrupt creatures whose planned step becomes blocked");
    expect_true(blocked_controller->committedCount == 0, "blocked planned steps should not be committed");
    expect_true(blocked_creature->getCoords() == Coords(1, 1, 0), "blocked creatures should stay in place");
}

void testMapMoveRejectsPlayerPlanCapturedBeforeSynchronousRespawn() {
    TraceReset trace_reset;
    CPlaytestTrace::configure(true);
    std::vector<std::string> planned_order;
    planned_order.reserve(2);
    auto game = std::make_shared<CGame>();
    game->getObjectHandler()->registerType("CPlayerController", [&planned_order] {
        return std::make_shared<RecordedPlayerMoveController>(planned_order);
    });
    game->getObjectHandler()->registerType("CPlayerFightController",
                                           [] { return std::make_shared<CPlayerFightController>(); });
    auto map = std::make_shared<CMap>();
    game->setMap(map);
    map->setGame(game);
    map->setXBounds({{0, 2}});
    map->setYBounds({{0, 0}});
    map->setEntryX(0);
    map->setEntryY(0);
    map->setEntryZ(0);
    for (int x = 0; x < 3; ++x) {
        auto tile = std::make_shared<CTile>();
        tile->setGame(game);
        tile->setCanStep(true);
        map->addTile(tile, x, 0, 0);
    }

    auto player = std::make_shared<CPlayer>();
    player->setGame(game);
    player->setBaseStats(creature_stats());
    player->setLevel(1);
    player->setHp(player->getHpMax());
    map->setPlayer(player);
    player->setFightController(std::make_shared<CFightController>());
    player->relocateWithoutMoveHooks(Coords(1, 0, 0));
    auto player_controller = std::dynamic_pointer_cast<CPlayerController>(player->getController());
    expect_true(player_controller != nullptr, "stale-plan fixture must use the real player movement controller");

    auto item = std::make_shared<CItem>();
    item->setGame(game);
    item->setName("plannedMoveOwnedItem");
    item->setTypeId("plannedMoveOwnedItem");
    player->addItem(item);
    // Match CMap's unordered registry insertion, then verify the actual planning sequence below.
    // Arrange enemy-first commits in the current standard library without assuming name order.
    std::unordered_map<std::string, std::shared_ptr<CMapObject>> ordering_fixture;
    ordering_fixture.emplace("player", player);
    std::string enemy_name;
    for (int candidate = 0; candidate < 128; ++candidate) {
        const auto name = "plannedMoveEnemy" + std::to_string(candidate);
        ordering_fixture.emplace(name, nullptr);
        if (ordering_fixture.begin()->first == name) {
            enemy_name = name;
            break;
        }
        ordering_fixture.erase(name);
    }
    expect_true(!enemy_name.empty(), "stale-plan fixture must arrange an enemy before the canonical player");
    if (enemy_name.empty()) {
        return;
    }
    auto enemy_controller = std::make_shared<RecordedEnemyMoveController>(Coords(1, 0, 0), planned_order);
    auto enemy = test_creature(game, enemy_name, Coords(2, 0, 0), enemy_controller);
    enemy->setLevel(1);
    enemy->getBaseStats()->setAgility(100);
    auto lethal_controller = std::make_shared<PlannedMoveLethalFightController>();
    enemy->setFightController(lethal_controller);
    map->addObject(enemy);

    const auto generation = game->getContext()->captureTransitionGeneration();
    const auto turn_before = map->getTurn();
    const auto enemy_exp_before = enemy->getExp();
    drain_trace_json();
    map->move();
    const auto records = drain_trace_json();

    expect_true(planned_order == std::vector<std::string>{enemy_name, "player"},
                "the actual map turn must plan the enemy before the real player's idle movement");
    expect_true(game->getContext()->isTransitionGenerationCurrent(generation),
                "synchronous respawn must reproduce stale origin without a map-generation change");
    expect_true(game->getMap() == map && map->getPlayer() == player && map->getObjectByName("player") == player,
                "synchronous respawn must preserve the active map and registered player identity");
    expect_true(player->getCoords() == map->getEntry() && player->getHp() == 1,
                "a pre-respawn movement plan must not move the recovered player back into the enemy cell");
    expect_true(lethal_controller->lethalCalls == 1, "one enemy move must cause exactly one lethal combat action");
    expect_true(enemy->getExp() == enemy_exp_before + 250 && enemy->getLevel() == 1,
                "the single level-one defeat must award exactly 250 experience once");
    expect_true(!player->hasInInventory(item) && enemy->hasInInventory(item) && enemy->getInInventory().size() == 1,
                "the player's one owned item must transfer to the enemy exactly once");
    expect_true(!player->getUiDefeatReceipt().empty(), "real combat defeat must produce a native receipt");
    int lost_item_count = -1;
    if (!player->getUiDefeatReceipt().empty()) {
        const auto receipt = json::parse(player->getUiDefeatReceipt());
        lost_item_count = receipt["lostItemCount"].get<int>();
        expect_true(receipt["lostItemCount"].get<int>() == 1 && receipt["lostItems"].size() == 1 &&
                        receipt["lostItems"][0]["id"].get<std::string>() == item->getTypeId() &&
                        receipt["lostItems"][0]["count"].get<int>() == 1,
                    "the first defeat receipt must retain the actual transferred item instead of a second empty loss");
    }
    expect_true(
        count_trace_event(records, "combat_started") == 1 && count_trace_event(records, "combat_finished") == 1 &&
            count_trace_event(records, "reward_granted") == 1 && count_trace_event(records, "experience_changed") == 1,
        "one map turn must resolve one real encounter and one reward/experience transaction");
    expect_true(map->getTurn() == turn_before + 1 && !map->isMoving(),
                "rejecting the stale player plan must still finish exactly one map turn");
    expect_true(enemy_controller->controlCount == 1 && enemy_controller->committedCount == 1 &&
                    enemy_controller->turnEndedCount == 1,
                "the valid enemy movement plan must be requested, committed and finished once");
    std::cout << "planned player respawn guard: lethalCalls=" << lethal_controller->lethalCalls
              << " xpDelta=" << enemy->getExp() - enemy_exp_before << " lostItemCount=" << lost_item_count
              << " encounters=" << count_trace_event(records, "combat_started")
              << " rewards=" << count_trace_event(records, "reward_granted")
              << " turnDelta=" << map->getTurn() - turn_before << " lethalBudget=1 xpBudget=250 encounterBudget=1\n";
}

void test_creature_tracks_pending_move_origin_only_during_after_move() {
    auto game = std::make_shared<CGame>();
    auto map = std::make_shared<CMap>();
    game->setMap(map);
    map->setGame(game);

    auto origin_tile = std::make_shared<CTile>();
    origin_tile->setCanStep(true);
    auto destination_tile = std::make_shared<CTile>();
    destination_tile->setCanStep(true);
    map->addTile(origin_tile, 1, 1, 0);
    map->addTile(destination_tile, 2, 1, 0);

    auto creature = std::make_shared<MovementOriginProbeCreature>();
    creature->setName("movementOriginProbe");
    creature->setGame(game);
    creature->setBaseStats(creature_stats());
    creature->setLevel(1);
    creature->setHp(creature->getHpMax());
    creature->setPosX(1);
    creature->setPosY(1);
    creature->setPosZ(0);
    map->addObject(creature);

    expect_true(!creature->getPendingMoveOrigin().has_value(),
                "pending move origin should be empty before movement starts");

    creature->move(1, 0, 0);

    expect_true(creature->observedOriginDuringAfterMove.has_value(),
                "pending move origin should be populated during afterMove");
    expect_true(creature->observedOriginDuringAfterMove == Coords(1, 1, 0),
                "pending move origin should record the normalized pre-step coordinate");
    expect_true(creature->originClearedAfterBaseAfterMove, "base afterMove should clear pending move origin");
    expect_true(!creature->getPendingMoveOrigin().has_value(),
                "pending move origin should be empty after movement finishes");
}

void test_map_object_relocate_without_move_hooks_updates_spatial_state_once() {
    CTypes::register_type_metadata<ObjectChangedProbe, CGameObject>();

    auto game = std::make_shared<CGame>();
    auto map = std::make_shared<CMap>();
    game->setMap(map);
    map->setGame(game);
    map->setXBounds({{0, 4}});
    map->setYBounds({{0, 3}});
    map->setWrapX({{0, 1}});
    map->setWrapY({{0, 1}});

    auto creature = std::make_shared<MoveHookCounterCreature>();
    creature->setName("relocationProbe");
    creature->setGame(game);
    creature->setBaseStats(creature_stats());
    creature->setLevel(1);
    creature->setHp(creature->getHpMax());
    creature->setCanStep(false);
    map->addObject(creature);

    auto probe = std::make_shared<ObjectChangedProbe>();
    map->connect("objectChanged", probe, "onObjectChanged");

    const auto revision_before_relocation = map->getNavigationRevision();
    const auto cache_entries_before_relocation = map->getObjectCacheEntryCountForTesting();

    creature->relocateWithoutMoveHooks(Coords(-1, 4, 0));
    pump_event_loop_iterations();

    expect_true(creature->getCoords() == Coords(4, 0, 0),
                "relocateWithoutMoveHooks should normalize and store the destination coordinates");
    expect_true(map->getObjectsAtCoords(Coords(0, 0, 0)).empty(),
                "relocateWithoutMoveHooks should remove stale object cache entries");
    expect_true(map->getObjectsAtCoords(Coords(4, 0, 0)).contains(creature),
                "relocateWithoutMoveHooks should index the object at its normalized destination");
    expect_true(map->getObjectCacheEntryCountForTesting() == cache_entries_before_relocation,
                "relocateWithoutMoveHooks should keep one cache entry for the relocated object");
    expect_true(map->getNavigationRevision() > revision_before_relocation,
                "relocateWithoutMoveHooks should bump navigation revision through objectMoved");
    expect_true(creature->beforeMoveCalls == 0 && creature->afterMoveCalls == 0,
                "relocateWithoutMoveHooks should not invoke movement hooks");
    expect_true(!creature->getPendingMoveOrigin().has_value(),
                "relocateWithoutMoveHooks should not create pending movement origin state");
    expect_true((probe->objectChangedCoords == std::vector<Coords>{Coords(0, 0, 0), Coords(4, 0, 0)}),
                "relocateWithoutMoveHooks should emit one old-coordinate and one new-coordinate signal");

    for (const Coords destination : {Coords(4, 0, 0), Coords(-1, 4, 0)}) {
        probe->objectChangedCoords.clear();
        creature->relocateWithoutMoveHooks(destination);
        pump_event_loop_iterations();
        expect_true(probe->objectChangedCoords == std::vector<Coords>{Coords(4, 0, 0)},
                    "same-cell and wrapped-alias moves should invalidate their shared cell exactly once");
    }
    probe->objectChangedCoords.clear();
    creature->relocateWithoutMoveHooks(Coords(4, 0, 1));
    pump_event_loop_iterations();
    expect_true(probe->objectChangedCoords == std::vector<Coords>{Coords(4, 0, 0), Coords(4, 0, 1)},
                "vertical movement must invalidate both levels even when X and Y are unchanged");
    expect_true(map->getObjectsAtCoords(Coords(4, 0, 0)).empty() &&
                    map->getObjectsAtCoords(Coords(4, 0, 1)).contains(creature) &&
                    map->getObjectCacheEntryCountForTesting() == cache_entries_before_relocation,
                "moving levels must preserve one cache entry at the new location");
}

void test_map_owned_objects_and_tiles_remember_owner_when_active_map_changes() {
    auto game = std::make_shared<CGame>();
    auto old_map = std::make_shared<CMap>();
    auto new_map = std::make_shared<CMap>();
    old_map->setGame(game);
    new_map->setGame(game);
    old_map->setMapName("oldMap");
    new_map->setMapName("newMap");
    game->setMap(old_map);

    auto retained_object = std::make_shared<CMapObject>();
    retained_object->setGame(game);
    retained_object->setName("retainedObject");
    old_map->addObject(retained_object);

    auto retained_tile = std::make_shared<CTile>();
    retained_tile->setGame(game);
    expect_true(old_map->addTile(retained_tile, 1, 1, 0), "fixture tile should be added to the old map");

    auto rehomed_object = std::make_shared<CMapObject>();
    rehomed_object->setGame(game);
    rehomed_object->setName("rehomedObject");
    old_map->addObject(rehomed_object);

    auto rehomed_tile = std::make_shared<CTile>();
    rehomed_tile->setGame(game);
    expect_true(old_map->addTile(rehomed_tile, 3, 1, 0), "rehomed tile should start on the old map");

    new_map->addObject(rehomed_object);
    expect_true(new_map->addTile(rehomed_tile, 3, 1, 0), "rehomed tile should move to the new map");

    game->setMap(new_map);

    expect_true(retained_object->getMap() == old_map,
                "retained old-map objects should resolve their owning map after the active map changes");
    expect_true(retained_tile->getMap() == old_map,
                "retained old-map tiles should resolve their owning map after the active map changes");
    expect_true(rehomed_object->getMap() == new_map, "rehomed objects should resolve their new map owner");
    expect_true(rehomed_tile->getMap() == new_map, "rehomed tiles should resolve their new map owner");

    auto restored_object = std::make_shared<CMapObject>();
    restored_object->setGame(game);
    restored_object->setName("restoredObject");
    auto restored_tile = std::make_shared<CTile>();
    restored_tile->setGame(game);
    restored_tile->setPosx(2);
    restored_tile->setPosy(1);
    restored_tile->setPosz(0);

    old_map->setObjects({retained_object, restored_object});
    old_map->setTiles({retained_tile, restored_tile});

    expect_true(restored_object->getMap() == old_map,
                "objects restored through setObjects should resolve the restoring map");
    expect_true(restored_tile->getMap() == old_map, "tiles restored through setTiles should resolve the restoring map");
    expect_true(rehomed_object->getMap() == new_map,
                "setObjects should not clear objects already rehomed to another map");
    expect_true(rehomed_tile->getMap() == new_map, "setTiles should not clear tiles already rehomed to another map");

    bool destroy_callback_saw_old_map = false;
    old_map->setTriggers(
        {std::make_shared<CCustomTrigger>("retainedObject", CGameEvent::CType::onDestroy,
                                          [&](std::shared_ptr<CGameObject> object, std::shared_ptr<CGameEvent>) {
                                              destroy_callback_saw_old_map = object && object->getMap() == old_map;
                                          })});

    old_map->removeObject(retained_object);

    expect_true(destroy_callback_saw_old_map,
                "destroy callbacks should still resolve the object owner before ownership is cleared");
    expect_true(retained_object->getMap() == new_map,
                "removed objects should fall back to the active game map after destroy callbacks finish");
}

void testMapAssignedPlayerQueryDoesNotAdoptOrRepairRegisteredPlayer() {
    auto game = CGameLoader::loadGame();
    auto map = std::make_shared<CMap>();
    map->setGame(game);
    game->setMap(map);
    const CMap &observed = *map;
    expect_true(!observed.getAssignedPlayer(), "an empty assignment cache must be observable without creation");
    auto player = std::make_shared<CPlayer>();
    player->setGame(game);
    player->setName("player");
    player->setBaseStats(creature_stats());
    player->setLevel(1);
    player->setHp(1);
    auto movement = game->createObject<CController>();
    auto fight = game->createObject<CFightController>();
    player->setController(movement);
    player->setFightController(fight);
    map->addObject(player);
    const auto revision = map->getNavigationRevision();
    const auto turn = map->getTurn();
    const auto triggers = count_player_event_triggers(map);
    for (int read = 0; read < 128; ++read) {
        expect_true(!observed.getAssignedPlayer(), "a read-only query must not adopt a registered player");
    }
    expect_true(map->getObjectByName("player") == player && player->getController() == movement &&
                    player->getFightController() == fight && count_player_event_triggers(map) == triggers &&
                    map->getNavigationRevision() == revision && map->getTurn() == turn,
                "128 cache reads must not repair controllers, register hooks, move or mutate the registry");
    map->removeObject(player);
    expect_true(!observed.getAssignedPlayer() && !map->getObjectByName("player"),
                "ordinary removal of an unassigned player must not create an assignment");
    map->addObject(player);
    expect_true(map->getPlayer() == player && observed.getAssignedPlayer() == player &&
                    player->getController() != movement && player->getFightController() != fight &&
                    count_player_event_triggers(map) == 2,
                "the existing explicit lazy getter remains responsible for adoption, repair and hook registration");
    const auto restored_movement = player->getController();
    const auto restored_fight = player->getFightController();
    for (int read = 0; read < 128; ++read) {
        expect_true(map->getPlayer() == player, "repeated player access must preserve identity");
    }
    expect_true(player->getController() == restored_movement && player->getFightController() == restored_fight &&
                    count_player_event_triggers(map) == 2 && map->getTurn() == turn,
                "repeated reads must not replace controllers, duplicate hooks or advance a turn");
    game->getContext()->shutdown();
}

void testMapAssignedPlayerQueryExposesMismatchAndTracksExplicitTransfers() {
    auto game = CGameLoader::loadGame();
    auto map = std::make_shared<CMap>();
    map->setGame(game);
    game->setMap(map);
    auto make_player = [&] {
        auto player = std::make_shared<CPlayer>();
        player->setGame(game);
        player->setBaseStats(creature_stats());
        player->setLevel(1);
        player->setHp(1);
        return player;
    };
    auto canonical = make_player();
    auto assigned = make_player();
    map->setPlayer(canonical);
    map->setPlayer(assigned);
    const CMap &observed = *map;
    expect_true(map->getObjectByName("player") == canonical && observed.getAssignedPlayer() == assigned,
                "public duplicate-name assignments must expose the actual cache/registry mismatch without repair");
    const auto movement = assigned->getController();
    const auto fight = assigned->getFightController();
    const auto revision = map->getNavigationRevision();
    const auto triggers = count_player_event_triggers(map);
    for (int read = 0; read < 128; ++read) {
        expect_true(observed.getAssignedPlayer() == assigned, "the observer must return the cached identity as-is");
    }
    expect_true(map->getObjectByName("player") == canonical && assigned->getController() == movement &&
                    assigned->getFightController() == fight && map->getNavigationRevision() == revision &&
                    count_player_event_triggers(map) == triggers,
                "read-only mismatch observation must not repair either public ownership path");
    expect_true(map->detachPlayer() == assigned && !observed.getAssignedPlayer() && !map->getObjectByName("player"),
                "explicit detachment must clear the assignment and both mismatched registry candidates");
    map->attachPlayer(canonical, Coords(0, 0, 0));
    expect_true(observed.getAssignedPlayer() == canonical && map->getObjectByName("player") == canonical,
                "explicit attachment must publish the actual new assigned player");
    map->detachPlayer();
    expect_true(!observed.getAssignedPlayer(), "a detached cache must stay empty when observed");
    game->getContext()->shutdown();
}

void testMapPlayerCacheMissPreservesValidControllerIdentity() {
    auto game = CGameLoader::loadGame();
    for (int fixture = 0; fixture < 6; ++fixture) {
        auto map = std::make_shared<CMap>();
        map->setGame(game);
        game->setMap(map);
        auto player = std::make_shared<CPlayer>();
        player->setGame(game);
        player->setName("player");
        player->setBaseStats(creature_stats());
        player->setHp(1);
        const bool valid_movement = fixture == 0 || fixture == 1 || fixture == 4;
        const bool valid_fight = fixture == 0 || fixture == 1 || fixture == 5;
        std::shared_ptr<CController> movement;
        std::shared_ptr<CFightController> fight;
        if (valid_movement) {
            auto actual = game->createObject<CPlayerController>();
            actual->setMovementSuspended(fixture != 1);
            movement = actual;
        } else if (fixture != 3) {
            movement = game->createObject<CController>();
        }
        if (valid_fight) {
            fight = game->createObject<CPlayerFightController>();
        } else if (fixture != 3) {
            fight = game->createObject<CFightController>();
        }
        player->setController(movement);
        player->setFightController(fight);
        map->addObject(player);
        expect_true(map->getPlayer() == player, "cache-miss restoration must adopt the actual registered player");
        const auto actual_movement = std::dynamic_pointer_cast<CPlayerController>(player->getController());
        const auto actual_fight = std::dynamic_pointer_cast<CPlayerFightController>(player->getFightController());
        expect_true(actual_movement && actual_fight,
                    "missing or malformed movement/fight controllers must independently receive native defaults");
        expect_true((valid_movement ? player->getController() == movement : player->getController() != movement) &&
                        (valid_fight ? player->getFightController() == fight : player->getFightController() != fight),
                    "valid actual controller identities must survive even when the other controller is invalid");
        if (valid_movement && actual_movement) {
            expect_true(actual_movement->getMovementSuspended() == (fixture != 1),
                        "cache restoration must preserve the exact actual controller suspension state");
        }
        const auto triggers = count_player_event_triggers(map);
        const auto count = map->getObjects().size();
        for (int repeat = 0; repeat < 128; ++repeat) {
            expect_true(map->getPlayer() == player && player->getController() == actual_movement &&
                            player->getFightController() == actual_fight,
                        "cached player lookups must not replace either validated controller");
        }
        expect_true(triggers == 2 && count_player_event_triggers(map) == triggers && map->getObjects().size() == count,
                    "128 cached lookups must preserve the two native player hooks and registry size");
    }
    game->getContext()->shutdown();
}

class SuspendAfterPlanningPlayerController : public CPlayerController {
  public:
    vstd::task<Coords> controlAsync(std::shared_ptr<CCreature> creature) override {
        ++planned;
        auto target = co_await CPlayerController::controlAsync(creature);
        if (suspendNext) {
            suspendNext = false;
            setMovementSuspended(true);
        }
        co_return target;
    }

    void onStepCommitted(std::shared_ptr<CCreature> creature, const Coords &coords) override {
        ++committed;
        CPlayerController::onStepCommitted(std::move(creature), coords);
    }

    int planned = 0;
    int committed = 0;
    bool suspendNext = true;
};

void testMapMoveRejectsPlayerPlanSuspendedBeforeCommit() {
    auto game = CGameLoader::loadGame();
    auto map = std::make_shared<CMap>();
    map->setGame(game);
    game->setMap(map);
    map->setXBounds({{0, 2}});
    map->setYBounds({{0, 0}});
    for (int x = 0; x < 3; ++x) {
        auto tile = std::make_shared<CTile>();
        tile->setCanStep(true);
        map->addTile(tile, x, 0, 0);
    }
    auto player = std::make_shared<CPlayer>();
    player->setGame(game);
    player->setBaseStats(creature_stats());
    player->setHp(1);
    map->setPlayer(player);
    player->relocateWithoutMoveHooks(Coords(0, 0, 0));
    auto controller = std::make_shared<SuspendAfterPlanningPlayerController>();
    controller->setGame(game);
    player->setController(controller);
    controller->setTarget(player, Coords(2, 0, 0));
    const auto before_turn = map->getTurn();
    map->move();
    expect_true(controller->planned == 1 && controller->committed == 0 && controller->getMovementSuspended() &&
                    player->getCoords() == Coords(0, 0, 0) && map->getTurn() == before_turn + 1,
                "a route resolved before suspension must not commit movement after suspension");
    controller->setMovementSuspended(false);
    controller->setTarget(player, Coords(2, 0, 0));
    map->move();
    expect_true(controller->planned == 2 && controller->committed == 1 && player->getCoords() == Coords(1, 0, 0) &&
                    map->getTurn() == before_turn + 2,
                "a fresh enabled request must retain exactly one ordinary movement step and turn");
    game->getContext()->shutdown();
}

void testMapMoveRejectsPlayerPlanSuspendedDuringLeaveHook() {
    auto game = CGameLoader::loadGame();
    auto map = std::make_shared<CMap>();
    map->setGame(game);
    game->setMap(map);
    map->setXBounds({{0, 2}});
    map->setYBounds({{0, 0}});
    for (int x = 0; x < 3; ++x) {
        auto tile = std::make_shared<CTile>();
        tile->setCanStep(true);
        map->addTile(tile, x, 0, 0);
    }
    auto player = std::make_shared<CPlayer>();
    player->setGame(game);
    player->setBaseStats(creature_stats());
    player->setHp(1);
    map->setPlayer(player);
    const Coords origin(0, 0, 0), target(1, 0, 0);
    player->relocateWithoutMoveHooks(origin);
    auto controller = std::make_shared<SuspendAfterPlanningPlayerController>();
    controller->setGame(game);
    controller->suspendNext = false;
    player->setController(controller);
    auto leave = add_visit_event_probe(game, "suspendingLeaveHook", origin);
    auto arrival = add_visit_event_probe(game, "suspendingLeaveArrival", target);
    int leave_count = 0;
    bool resumed_at_origin = false;
    map->getEventHandler()->registerTrigger(std::make_shared<CCustomTrigger>(
        leave->getName(), CGameEvent::CType::onLeave,
        [controller, player, origin, &leave_count, &resumed_at_origin](auto, auto) -> vstd::task<void> {
            ++leave_count;
            co_await vstd::post(vstd::event_loop<>::instance());
            resumed_at_origin = player->getCoords() == origin;
            if (leave_count == 1) {
                controller->setMovementSuspended(true);
            }
        }));
    controller->setTarget(player, Coords(2, 0, 0));
    const auto turn = map->getTurn();
    map->move();
    expect_true(resumed_at_origin && leave_count == 1 && leave->leaveCauses.size() == 1 && controller->planned == 1 &&
                    controller->committed == 0 && controller->getMovementSuspended() && player->getCoords() == origin &&
                    !player->getPendingMoveOrigin() && arrival->enterCauses.empty() && map->getTurn() == turn + 1 &&
                    !map->isMoving(),
                "an awaited native leave hook can suspend a planned step before position and arrival commit");

    game_async::run(player->moveToAsync(target), game_async::WaitMode::PostedWork);
    expect_true(
        player->getCoords() == target && controller->getMovementSuspended() && leave_count == 2 &&
            arrival->enterCauses.size() == 1 && !player->getPendingMoveOrigin(),
        "an explicit scripted move without a controller commit guard retains its existing relocation semantics");
    player->relocateWithoutMoveHooks(origin);
    expect_true(player->getCoords() == origin && leave_count == 2 && arrival->enterCauses.size() == 1,
                "forced hook-free relocation is not blocked by the player controller suspension");
    controller->setMovementSuspended(false);
    controller->setTarget(player, Coords(2, 0, 0));
    map->move();
    expect_true(player->getCoords() == target && controller->planned == 2 && controller->committed == 1 &&
                    leave_count == 3 && arrival->enterCauses.size() == 2 && map->getTurn() == turn + 2,
                "re-enabling accepts exactly one fresh native controller step with normal leave and arrival hooks");
    game->getContext()->shutdown();
}

void testMapPausedPlayerControllerRoundTripsWithoutReset() {
    auto game = CGameLoader::loadGame();
    CGameLoader::startGameWithPlayer(game, "empty", "Warrior");
    auto map = game->getMap();
    auto player = map->getPlayer();
    auto original = std::dynamic_pointer_cast<CPlayerController>(player->getController());
    expect_true(original != nullptr, "the native loaded hero must own an actual player controller");
    if (!original) {
        game->getContext()->shutdown();
        return;
    }
    original->setName("unitOriginalPlayerController");
    auto paused = game->createObject<CPlayerController>();
    paused->setName("unitPausedPlayerController");
    paused->setMovementSuspended(true);
    player->setController(paused);
    auto owner = game->createObject<CEvent>();
    owner->setName("unitPausedSequenceOwner");
    owner->setObjectProperty<CGameObject>("plugin_cityPalaceSequenceOriginalController", original);
    owner->setStringProperty("plugin_cityPalaceSequencePauseControllerName", paused->getName());
    map->addObject(owner);
    using ObjectJson = CSerializerFunction<std::shared_ptr<json>, std::shared_ptr<CGameObject>>;
    auto document = ObjectJson::serialize(map);
    int paused_definitions = 0;
    int original_definitions = 0;
    std::vector<const json *> pending{document.get()};
    while (!pending.empty()) {
        const auto node = pending.back();
        pending.pop_back();
        if (node->is_object()) {
            if (node->contains("class") && node->at("class").is_string() &&
                node->at("class").get<std::string>() == "CPlayerController" && node->contains("properties")) {
                const auto &properties = node->at("properties");
                const auto name = properties.value("name", std::string());
                paused_definitions += name == paused->getName();
                original_definitions += name == original->getName();
            }
            for (const auto &child : node->items())
                pending.push_back(&child.second);
        } else if (node->is_array()) {
            for (const auto &child : *node)
                pending.push_back(&child);
        }
    }
    expect_true(paused_definitions == 1 && original_definitions == 1,
                "the native snapshot must contain one paused current controller and one detached original");
    auto restored = std::dynamic_pointer_cast<CMap>(ObjectJson::deserialize(game, document));
    expect_true(restored != nullptr, "the actual native paused map snapshot must deserialize");
    if (!restored) {
        game->getContext()->shutdown();
        return;
    }
    game->setMap(restored);
    std::string error;
    expect_true(restored->restorePlayerAfterLoad(error), "native saved-map player restoration must accept suspension");
    auto loaded_player = restored->getPlayer();
    auto loaded_owner = restored->getObjectByName(owner->getName());
    auto loaded_pause =
        loaded_player ? std::dynamic_pointer_cast<CPlayerController>(loaded_player->getController()) : nullptr;
    auto loaded_original =
        loaded_owner ? std::dynamic_pointer_cast<CPlayerController>(
                           loaded_owner->getObjectProperty<CGameObject>("plugin_cityPalaceSequenceOriginalController"))
                     : nullptr;
    expect_true(
        loaded_pause && loaded_original && loaded_pause != loaded_original && loaded_pause != paused &&
            loaded_original != original && loaded_pause->getGame() == game && loaded_original->getGame() == game &&
            loaded_pause->getMovementSuspended() && !loaded_original->getMovementSuspended() &&
            loaded_owner->getStringProperty("plugin_cityPalaceSequencePauseControllerName") == loaded_pause->getName(),
        "native load must preserve the sole current paused owner and distinct original by a name-only lease");
    expect_true(loaded_pause && restored->getPlayer()->getController() == loaded_pause,
                "cached native lookup must retain the loaded paused controller identity");
    game->getContext()->shutdown();
}

void test_map_player_trigger_registration_is_idempotent() {
    auto game = nativeTestProfile().run("CGameLoader::loadGame", [] { return CGameLoader::loadGame(); });
    auto map = std::make_shared<CMap>();
    game->setMap(map);
    map->setGame(game);
    map->setXBounds({{0, 2}});
    map->setYBounds({{0, 2}});

    auto first_player = std::make_shared<CPlayer>();
    first_player->setBaseStats(creature_stats());
    auto second_player = std::make_shared<CPlayer>();
    second_player->setBaseStats(creature_stats());
    map->setPlayer(first_player);
    map->setPlayer(second_player);
    expect_true(map->getPlayer() == second_player, "setPlayer should still replace the active player");
}

void testMapPermanentPlayerDeathPreservesOptInNativeDefeat() {
    auto game = nativeTestProfile().run("CGameLoader::loadGame", [] { return CGameLoader::loadGame(); });
    for (const bool permanent_death : {false, true}) {
        auto map = std::make_shared<CMap>();
        map->setGame(game);
        game->setMap(map);
        map->setXBounds({{0, 2}});
        map->setYBounds({{0, 0}});
        expect_true(!map->getPermanentPlayerDeath() && !map->getBoolProperty("permanentPlayerDeath"),
                    "ordinary maps must retain player recovery by default");

        auto player = std::make_shared<CPlayer>();
        player->setGame(game);
        player->setBaseStats(creature_stats());
        player->getBaseStats()->setAgility(30);
        player->setLevel(1);
        player->setHp(player->getHpMax());
        map->setPlayer(player);
        player->relocateWithoutMoveHooks(Coords(1, 0, 0));
        player->setFightController(std::make_shared<PostCombatSelfDefeatFightController>());
        // Read the live map policy when destruction occurs, including changes after trigger registration.
        map->setBoolProperty("permanentPlayerDeath", permanent_death);
        auto enemy = add_post_combat_hostile(game, "permanentDeathEnemy", Coords(2, 0, 0));
        int destroyed = 0;
        auto destructionObserver =
            std::make_shared<CCustomTrigger>("player", "onDestroy", [&destroyed](auto, auto) { ++destroyed; });
        destructionObserver->setName("permanentDeathDestructionObserver");
        map->getEventHandler()->registerTrigger(destructionObserver);
        expect_true(map->getEventHandler()->getTriggers().contains(destructionObserver),
                    "the distinct named destruction observer must be registered beside native recovery");

        const auto result = CFightHandler::fightManyResult(player, {enemy});
        expect_true(result.outcome == CFightOutcome::AttackerDefeat && !result.attackerSucceeded() && enemy->isAlive(),
                    "both death policies must preserve the real native attacker-defeat result");
        expect_true(destroyed == 1 && map->getPlayer() == player,
                    "player destruction must still dispatch once and retain its exact cached identity");
        if (permanent_death) {
            expect_true(!player->isAlive() && player->getHp() == 0 && !map->getObjectByName("player") &&
                            player->getCoords() == Coords(1, 0, 0) && map->getDefeatedPlayer() == player,
                        "opted-in native defeat must leave the real hero dead, removed and at the death location");
        } else {
            expect_true(player->isAlive() && player->getHp() == 1 && !map->getDefeatedPlayer() &&
                            map->getObjectByName("player") == player && player->getCoords() == map->getEntry(),
                        "the default death policy must recover the same player at its entry with one HP");
        }
    }
    game->getContext()->shutdown();
}

void testMapPermanentPlayerDeathRoundTripsThroughNativeSerialization() {
    auto game = nativeTestProfile().run("CGameLoader::loadGame", [] { return CGameLoader::loadGame(); });
    using MapJson = CSerializerFunction<std::shared_ptr<json>, std::shared_ptr<CGameObject>>;
    for (const bool permanent_death : {false, true}) {
        auto map = std::make_shared<CMap>();
        map->setGame(game);
        map->setBoolProperty("permanentPlayerDeath", permanent_death);
        auto document = MapJson::serialize(map);
        const auto &stored_policy = document->at("properties").at("permanentPlayerDeath");
        expect_true(stored_policy.is_boolean() && stored_policy.get<bool>() == permanent_death,
                    "map snapshots must persist the opt-in death policy as a typed boolean");
        auto restored = std::dynamic_pointer_cast<CMap>(MapJson::deserialize(game, document));
        expect_true(restored && restored->getPermanentPlayerDeath() == permanent_death &&
                        restored->getBoolProperty("permanentPlayerDeath") == permanent_death,
                    "loading a map snapshot must preserve either player-death policy");

        auto legacy_document = std::make_shared<json>(*document);
        legacy_document->at("properties").erase("permanentPlayerDeath");
        auto legacy = std::dynamic_pointer_cast<CMap>(MapJson::deserialize(game, legacy_document));
        expect_true(legacy && !legacy->getPermanentPlayerDeath(),
                    "older map snapshots without a death policy must keep ordinary player recovery");
    }
    game->getContext()->shutdown();
}

void testDefeatedPlayerSurvivesNativeSavedMapRestorationWithoutResurrection() {
    auto game = CGameLoader::loadGame();
    CGameLoader::startGameWithPlayer(game, "empty", "Warrior");
    auto map = game->getMap();
    auto player = map->getPlayer();
    map->setPermanentPlayerDeath(true);
    player->setItems({});
    player->setEquipped({});
    const auto make_item = [&](const std::string &name) {
        auto item = std::make_shared<CItem>();
        item->setGame(game);
        item->setName(name);
        item->setTypeId(name);
        return item;
    };
    auto carried = make_item("defeatedCarriedItem");
    carried->addTag(CTag::Quest);
    auto transferred = make_item("defeatedTransferredItem");
    auto equipped = std::make_shared<CWeapon>();
    equipped->setGame(game);
    equipped->setName("defeatedEquippedItem");
    equipped->setTypeId("defeatedEquippedItem");
    player->setItems({carried, transferred});
    player->setEquipped({{"0", equipped}});
    player->setGold(37);
    player->setNumericProperty("exp", 43);
    player->getBaseStats()->setAgility(30);
    player->relocateWithoutMoveHooks(Coords(1, 0, 0));
    player->setFightController(std::make_shared<PostCombatSelfDefeatFightController>());
    auto enemy = add_post_combat_hostile(game, "defeatedPlayerWitness", Coords(2, 0, 0));
    int destroyed = 0;
    auto destructionObserver =
        std::make_shared<CCustomTrigger>("player", "onDestroy", [&destroyed](auto, auto) { ++destroyed; });
    destructionObserver->setName("retainedDefeatDestructionObserver");
    map->getEventHandler()->registerTrigger(destructionObserver);
    expect_true(map->getEventHandler()->getTriggers().contains(destructionObserver),
                "the distinct named destruction observer must be registered beside native recovery");
    const auto defeat = CFightHandler::fightManyResult(player, {enemy});
    expect_true(defeat.outcome == CFightOutcome::AttackerDefeat && !player->isAlive() &&
                    map->getDefeatedPlayer() == player && !map->getObjectByName("player"),
                "the saved fixture must begin with the actual dead hero removed by native combat");
    expect_true(player->getItems() == std::set<std::shared_ptr<CItem>>{carried} && enemy->hasInInventory(transferred),
                "permanent death must retain protected quest possessions and preserve ordinary defeat transfer");
    auto other_map = std::make_shared<CMap>();
    other_map->setGame(game);
    const auto after_defeat_revision = map->getNavigationRevision();
    game->setMap(other_map);
    expect_true(map->getPlayer() == player && map->getDefeatedPlayer() == player && player->getMap() == map &&
                    !player->isAlive() && !map->getObjectByName("player") && destroyed == 1 &&
                    map->getNavigationRevision() == after_defeat_revision,
                "an active-map switch must preserve the exact terminal owner without recovery or repeated events");
    game->setMap(map);
    map->setObjectProperty<CGameObject>("terminalPlayerAlias", player);
    const auto slot =
        "native-defeated-player-" + std::to_string(std::chrono::steady_clock::now().time_since_epoch().count());
    const bool saved = CMapLoader::saveWithResult(map, slot);
    expect_true(saved, "the existing save envelope must accept the retained dead player graph");
    if (!saved) {
        game->getContext()->shutdown();
        return;
    }
    auto restored_game = CGameLoader::loadGame();
    CGameLoader::startGameWithPlayer(restored_game, "empty", "Warrior");
    auto previous = restored_game->getMap();
    CGameLoader::loadSavedGame(restored_game, slot);
    auto restored = restored_game->getMap();
    auto actual = restored->getPlayer();
    const bool valid_player =
        restored != previous && actual && actual != player && restored->getPermanentPlayerDeath() &&
        !actual->isAlive() && actual->getHp() == 0 && actual->getName() == "player" &&
        actual->getGame() == restored_game && actual->getMap() == restored && !restored->getObjectByName("player") &&
        restored->getDefeatedPlayer() == actual &&
        restored->getObjectProperty<CGameObject>("terminalPlayerAlias") == actual &&
        actual->getCoords() == Coords(1, 0, 0) && actual->getGold() == 37 && actual->getNumericProperty("exp") == 43;
    expect_true(valid_player, "native saved-map restoration must adopt one dead hero without insertion or recovery");
    bool valid_items = false;
    if (valid_player) {
        const auto bag = actual->getItems();
        const auto worn = actual->getEquipped();
        valid_items = bag.size() == 1 && worn.size() == 1 && worn.contains("0") && worn.at("0") &&
                      (*bag.begin())->getName() == carried->getName() &&
                      worn.at("0")->getName() == equipped->getName() && *bag.begin() != worn.at("0") &&
                      !std::dynamic_pointer_cast<CPlayerFightController>(actual->getFightController());
        const auto revision = restored->getNavigationRevision();
        const auto count = restored->getObjects().size();
        const auto trigger_count = count_player_event_triggers(restored);
        for (int repeat = 0; repeat < 128; ++repeat) {
            valid_items = valid_items && restored->getPlayer() == actual;
        }
        valid_items = valid_items && restored->getNavigationRevision() == revision &&
                      restored->getObjects().size() == count && count == 1 && actual->getGold() == 37 &&
                      actual->getNumericProperty("exp") == 43 && count_player_event_triggers(restored) == trigger_count;
    }
    expect_true(valid_items, "repeated terminal-player lookup must preserve ownership, equipment and registry counts");
    const auto resources = game->getResourcesProvider();
    using MapJson = CSerializerFunction<std::shared_ptr<json>, std::shared_ptr<CGameObject>>;
    auto snapshot = MapJson::serialize(map);
    const auto &retained = snapshot->at("properties").at("defeatedPlayer");
    expect_true(retained.is_object() &&
                    (retained.contains("effectActorId") || retained.contains("effectActorReference")),
                "the actual dead hero must be present in the existing actor graph before invalid-save checks");
    if (!retained.is_object() || (!retained.contains("effectActorId") && !retained.contains("effectActorReference"))) {
        restored_game->getContext()->shutdown();
        game->getContext()->shutdown();
        return;
    }
    const int player_id =
        retained.at(retained.contains("effectActorId") ? "effectActorId" : "effectActorReference").get<int>();
    const auto find_definition = [player_id](json &document) {
        json *found = nullptr;
        std::vector<json *> pending{&document};
        while (!pending.empty()) {
            auto node = pending.back();
            pending.pop_back();
            if (node->is_object()) {
                if (node->contains("effectActorId") && node->at("effectActorId").is_number_integer() &&
                    node->at("effectActorId").get<int>() == player_id) {
                    if (found) {
                        return static_cast<json *>(nullptr);
                    }
                    found = node;
                }
                for (auto &entry : node->items()) {
                    pending.push_back(&entry.second);
                }
            } else if (node->is_array()) {
                for (auto &entry : *node) {
                    pending.push_back(&entry);
                }
            }
        }
        return found;
    };
    bool rejected_all = valid_player;
    std::vector<std::string> owned_slots{slot};
    if (valid_player) {
        for (const std::string invalid : {"disabled", "alive", "name", "registered", "registeredOnly", "malformed"}) {
            auto document = std::make_shared<json>(*snapshot);
            auto &properties = document->at("properties");
            auto definition = find_definition(*document);
            expect_true(definition != nullptr, "the saved graph must define the exact retained player once");
            if (!definition) {
                rejected_all = false;
                continue;
            }
            const json reference{{"class", definition->at("class")}, {"effectActorReference", player_id}};
            if (invalid == "disabled") {
                properties["permanentPlayerDeath"] = false;
            } else if (invalid == "alive") {
                (*definition)["properties"]["hp"] = 1;
            } else if (invalid == "name") {
                (*definition)["properties"]["name"] = "notPlayer";
            } else if (invalid == "registered") {
                properties["objects"][properties["objects"].size()] = reference;
            } else if (invalid == "registeredOnly") {
                const auto actor_definition = *definition;
                *definition = reference;
                properties["defeatedPlayer"] = nullptr;
                properties["objects"][properties["objects"].size()] = actor_definition;
            } else {
                properties["defeatedPlayer"] = 42;
            }
            const auto invalid_slot = slot + "-" + invalid;
            owned_slots.push_back(invalid_slot);
            auto envelope = CSaveFormat::buildEnvelope(document, map->getMapName());
            const bool written = envelope && resources->save(CSaveFormat::primaryPath(invalid_slot), *envelope);
            expect_true(written, "the malformed-player regression must reach actual saved-map loading");
            if (!written) {
                rejected_all = false;
                continue;
            }
            CGameLoader::loadSavedGame(restored_game, invalid_slot);
            const bool rejected = restored_game->getMap() == restored && restored->getPlayer() == actual &&
                                  restored->getDefeatedPlayer() == actual && !actual->isAlive() &&
                                  !restored->getObjectByName("player");
            expect_true(rejected, "invalid defeated-player saves must preserve the exact active terminal map and hero");
            rejected_all = rejected_all && rejected;
        }
    }
    if (valid_player && valid_items && rejected_all) {
        for (const auto &owned_slot : owned_slots) {
            for (const auto &path : {CSaveFormat::primaryPath(owned_slot), CSaveFormat::backupPath(owned_slot)}) {
                const auto actual_path = resources->getPath(path);
                if (!actual_path.empty()) {
                    std::filesystem::remove(actual_path);
                }
            }
        }
    }
    restored_game->getContext()->shutdown();
    game->getContext()->shutdown();
}

void testDefeatedPlayerRestorationRejectsInvalidAliasesWithoutChangingTheActiveMap() {
    auto game = CGameLoader::loadGame();
    CGameLoader::startGameWithPlayer(game, "empty", "Warrior");
    auto active = game->getMap();
    auto active_player = active->getPlayer();
    auto foreign_game = CGameLoader::loadGame();
    auto foreign_map = std::make_shared<CMap>();
    foreign_map->setGame(game);
    auto owned_player = std::make_shared<CPlayer>();
    owned_player->setGame(game);
    owned_player->setBaseStats(creature_stats());
    foreign_map->setPlayer(owned_player);
    owned_player->setHp(0);
    for (const std::string invalid : {"disabled", "alive", "name", "foreignGame", "foreignMap", "registered"}) {
        auto candidate = std::make_shared<CMap>();
        candidate->setGame(game);
        candidate->setPermanentPlayerDeath(invalid != "disabled");
        auto alias = std::make_shared<CPlayer>();
        alias->setGame(invalid == "foreignGame" ? foreign_game : game);
        alias->setName(invalid == "name" ? "otherPlayer" : "player");
        alias->setBaseStats(creature_stats());
        alias->setHp(invalid == "alive" ? 1 : 0);
        if (invalid == "foreignMap") {
            alias = owned_player;
        }
        if (invalid == "registered") {
            auto conflict = std::make_shared<CPlayer>();
            conflict->setGame(game);
            conflict->setBaseStats(creature_stats());
            candidate->setPlayer(conflict);
        }
        candidate->setDefeatedPlayer(alias);
        std::string error;
        expect_true(!candidate->restorePlayerAfterLoad(error) && !error.empty() && game->getMap() == active &&
                        active->getPlayer() == active_player && !candidate->getObjectByName("otherPlayer"),
                    "invalid defeated-player aliases must fail restoration without publishing or moving a player");
        if (invalid != "registered") {
            expect_true(!candidate->detachPlayer() && !candidate->getDefeatedPlayer() && game->getMap() == active &&
                            owned_player->getMap() == foreign_map,
                        "detaching an invalid uncached alias must clear it without adopting a foreign player");
        }
    }
    auto candidate = std::make_shared<CMap>();
    candidate->setGame(game);
    candidate->setPermanentPlayerDeath(true);
    auto dead = std::make_shared<CPlayer>();
    dead->setGame(game);
    dead->setName("player");
    dead->setBaseStats(creature_stats());
    dead->setHp(0);
    candidate->setDefeatedPlayer(dead);
    using MapJson = CSerializerFunction<std::shared_ptr<json>, std::shared_ptr<CGameObject>>;
    auto decoded = std::dynamic_pointer_cast<CMap>(MapJson::deserialize(game, MapJson::serialize(candidate)));
    expect_true(decoded != nullptr, "the raw terminal map must deserialize before its uncached detach is tested");
    if (!decoded) {
        foreign_game->getContext()->shutdown();
        game->getContext()->shutdown();
        return;
    }
    auto decoded_alias = decoded->getDefeatedPlayer();
    expect_true(decoded_alias && decoded->detachPlayer() == decoded_alias && !decoded->getDefeatedPlayer() &&
                    !decoded->getPlayer() && !decoded_alias->isAlive() && decoded->getObjects().empty(),
                "detaching a raw deserialized terminal map must return and clear its uncached exact alias");
    expect_true(candidate->getPlayer() == dead && candidate->getDefeatedPlayer() == dead &&
                    dead->getMap() == candidate && !candidate->getObjectByName("player") && game->getMap() == active,
                "opt-in getPlayer must bind the retained dead identity to its actual inactive map");
    expect_true(candidate->detachPlayer() == dead && !candidate->getDefeatedPlayer(),
                "an explicit detach must release retained state without destruction or resurrection");
    auto replacement = std::make_shared<CPlayer>();
    replacement->setGame(game);
    replacement->setBaseStats(creature_stats());
    candidate->setDefeatedPlayer(dead);
    candidate->attachPlayer(replacement);
    expect_true(candidate->getPlayer() == replacement && !candidate->getDefeatedPlayer(),
                "an explicit player attachment must clear stale terminal-player state");
    foreign_game->getContext()->shutdown();
    game->getContext()->shutdown();
}

class TerminalPolicyChangeProbe : public CGameObject {
    V_META(TerminalPolicyChangeProbe, CGameObject,
           V_METHOD(TerminalPolicyChangeProbe, onPropertyChanged, void, std::string))

  public:
    void onPropertyChanged(std::string name) {
        if (name == "defeatedPlayer") {
            ++retainedNotifications;
        } else if (name == "permanentPlayerDeath") {
            ++policyNotifications;
        }
    }
    int retainedNotifications = 0;
    int policyNotifications = 0;
};

struct TerminalPlayerFixture {
    std::shared_ptr<CGame> game;
    std::shared_ptr<CMap> map;
    std::shared_ptr<CPlayer> player;
};

TerminalPlayerFixture makeTerminalPlayerFixture() {
    auto game = CGameLoader::loadGame();
    auto map = std::make_shared<CMap>();
    map->setGame(game);
    game->setMap(map);
    map->setXBounds({{0, 2}});
    map->setYBounds({{0, 0}});
    auto player = std::make_shared<CPlayer>();
    player->setGame(game);
    player->setBaseStats(creature_stats());
    player->getBaseStats()->setAgility(30);
    player->setHp(player->getHpMax());
    map->setPlayer(player);
    player->relocateWithoutMoveHooks(Coords(1, 0, 0));
    player->setFightController(std::make_shared<PostCombatSelfDefeatFightController>());
    map->setPermanentPlayerDeath(true);
    auto enemy = add_post_combat_hostile(game, "terminalPolicyEnemy", Coords(2, 0, 0));
    const auto result = CFightHandler::fightManyResult(player, {enemy});
    expect_true(result.outcome == CFightOutcome::AttackerDefeat && !player->isAlive() &&
                    map->getDefeatedPlayer() == player && !map->getObjectByName("player"),
                "terminal setter and reset checks must begin with actual bound native defeat");
    return {game, map, player};
}

bool terminalSnapshotRestores(const TerminalPlayerFixture &fixture) {
    using MapJson = CSerializerFunction<std::shared_ptr<json>, std::shared_ptr<CGameObject>>;
    auto snapshot = MapJson::serialize(fixture.map);
    const auto &policy = snapshot->at("properties").at("permanentPlayerDeath");
    auto restored = std::dynamic_pointer_cast<CMap>(MapJson::deserialize(fixture.game, snapshot));
    std::string error;
    return policy.is_boolean() && policy.get<bool>() && restored && restored->restorePlayerAfterLoad(error) &&
           restored->getPlayer() && restored->getPlayer() == restored->getDefeatedPlayer() &&
           !restored->getPlayer()->isAlive() && !restored->getObjectByName("player");
}

void testMapTerminalPlayerSettersPreserveInstalledSnapshot() {
    CTypes::register_type_metadata<TerminalPolicyChangeProbe, CGameObject>();
    auto fixture = makeTerminalPlayerFixture();
    const auto &[game, map, player] = fixture;
    auto probe = std::make_shared<TerminalPolicyChangeProbe>();
    map->connect("propertyChanged", probe, "onPropertyChanged");
    pump_event_loop_iterations();
    const auto retained_notifications = probe->retainedNotifications;
    const auto policy_notifications = probe->policyNotifications;
    const auto revision = map->getNavigationRevision();
    const auto objects = map->getObjects().size();
    auto replacement = std::make_shared<CPlayer>();
    replacement->setGame(game);
    replacement->setName("player");
    replacement->setBaseStats(creature_stats());
    replacement->setHp(0);
    for (const bool reflective : {false, true}) {
        for (const std::string mutation : {"disable", "clear", "replace"}) {
            bool rejected = false;
            try {
                if (mutation == "disable") {
                    if (reflective) {
                        map->setBoolProperty("permanentPlayerDeath", false);
                    } else {
                        map->setPermanentPlayerDeath(false);
                    }
                } else {
                    const auto value = mutation == "clear" ? std::shared_ptr<CPlayer>{} : replacement;
                    if (reflective) {
                        map->setObjectProperty<CPlayer>("defeatedPlayer", value);
                    } else {
                        map->setDefeatedPlayer(value);
                    }
                }
            } catch (const std::logic_error &) {
                rejected = true;
            }
            pump_event_loop_iterations();
            expect_true(rejected && map->getPermanentPlayerDeath() && map->getBoolProperty("permanentPlayerDeath") &&
                            map->getPlayer() == player && map->getDefeatedPlayer() == player && !player->isAlive() &&
                            !map->getObjectByName("player") && player->getMap() == map &&
                            map->getNavigationRevision() == revision && map->getObjects().size() == objects &&
                            probe->retainedNotifications == retained_notifications &&
                            probe->policyNotifications == policy_notifications && terminalSnapshotRestores(fixture),
                        "typed and reflected destructive setters must fail before changing a restorable terminal map");
        }
        if (reflective) {
            map->setBoolProperty("permanentPlayerDeath", true);
            map->setObjectProperty<CPlayer>("defeatedPlayer", player);
        } else {
            map->setPermanentPlayerDeath(true);
            map->setDefeatedPlayer(player);
        }
        pump_event_loop_iterations();
        expect_true(probe->retainedNotifications == retained_notifications + (reflective ? 1 : 0) &&
                        probe->policyNotifications == policy_notifications + (reflective ? 1 : 0) &&
                        terminalSnapshotRestores(fixture),
                    "same-value setters preserve state and the existing reflected-write notification contract");
    }
    game->getContext()->shutdown();
}

void testExplicitPlayerReplacementReleasesRetainedTerminalOwnership() {
    CTypes::register_type_metadata<TerminalPolicyChangeProbe, CGameObject>();
    for (const std::string operation : {"set", "setAsync", "attach", "attachAsync", "detach"}) {
        auto fixture = makeTerminalPlayerFixture();
        const auto &[game, map, player] = fixture;
        auto probe = std::make_shared<TerminalPolicyChangeProbe>();
        map->connect("propertyChanged", probe, "onPropertyChanged");
        pump_event_loop_iterations();
        const auto retained_notifications = probe->retainedNotifications;
        const auto policy_notifications = probe->policyNotifications;
        auto replacement = std::make_shared<CPlayer>();
        replacement->setGame(game);
        replacement->setBaseStats(creature_stats());
        replacement->setHp(replacement->getHpMax());
        if (operation == "set") {
            map->setPlayer(replacement);
        } else if (operation == "setAsync") {
            game_async::wait(game->getContext()->spawnTask(map->setPlayerAsync(replacement)),
                             game_async::WaitMode::PostedWork);
        } else if (operation == "attach") {
            map->attachPlayer(replacement, Coords(0, 0, 0));
        } else if (operation == "attachAsync") {
            game_async::wait(game->getContext()->spawnTask(map->attachPlayerAsync(replacement, Coords(0, 0, 0))),
                             game_async::WaitMode::PostedWork);
        } else {
            expect_true(map->detachPlayer() == player, "explicit detach must return the exact retained dead owner");
            map->attachPlayer(replacement, Coords(0, 0, 0));
        }
        pump_event_loop_iterations();
        auto sentinel = std::make_shared<CMap>();
        sentinel->setGame(game);
        game->setMap(sentinel);
        expect_true(player->getMap() == sentinel && !player->isAlive() && map->getPlayer() == replacement &&
                        replacement->getMap() == map && map->getObjectByName("player") == replacement &&
                        !map->getDefeatedPlayer() && map->getPermanentPlayerDeath() &&
                        probe->retainedNotifications == retained_notifications + 1 &&
                        probe->policyNotifications == policy_notifications,
                    "deliberate reset must release the old terminal owningMap and notify exactly once");
        using MapJson = CSerializerFunction<std::shared_ptr<json>, std::shared_ptr<CGameObject>>;
        auto restored = std::dynamic_pointer_cast<CMap>(MapJson::deserialize(game, MapJson::serialize(map)));
        std::string error;
        expect_true(restored && restored->restorePlayerAfterLoad(error) && restored->getPlayer() &&
                        restored->getPlayer()->isAlive() && !restored->getDefeatedPlayer() &&
                        restored->getObjectByName("player") == restored->getPlayer(),
                    "deliberate player replacement must leave a valid live-player snapshot");
        game->getContext()->shutdown();
    }
}

void test_map_player_detach_attach_transfer_api() {
    auto game = nativeTestProfile().run("CGameLoader::loadGame", [] { return CGameLoader::loadGame(); });
    CGameLoader::startGameWithPlayer(game, "test", "Warrior");
    auto old_map = game->getMap();
    auto player = old_map->getPlayer();
    player->setHp(7);
    const auto old_trigger_count = count_player_event_triggers(old_map);

    auto detached_player = old_map->detachPlayer();

    expect_true(detached_player == player, "detachPlayer should return the active player");
    expect_true(old_map->getObjectByName("player") == nullptr, "detachPlayer should remove the canonical player name");
    expect_true(count_players_on_map(old_map) == 0, "detachPlayer should leave no player object on the source map");
    expect_true(player->getHp() == 7, "detachPlayer should not run the player onDestroy restart trigger");
    expect_true(count_player_event_triggers(old_map) == old_trigger_count,
                "detachPlayer should not add duplicate source-map player triggers");

    auto new_map = std::make_shared<CMap>();
    game->setMap(new_map);
    new_map->setGame(game);
    new_map->setEntryX(2);
    new_map->setEntryY(1);
    new_map->setEntryZ(0);

    new_map->attachPlayer(player);
    const auto first_attach_trigger_count = count_player_event_triggers(new_map);

    expect_true(new_map->getPlayer() == player, "attachPlayer should set the active player pointer");
    expect_true(new_map->getObjectByName("player") == player, "attachPlayer should add the canonical player object");
    expect_true(player->getName() == "player", "attachPlayer should assign canonical player identity");
    expect_true(std::dynamic_pointer_cast<CPlayerController>(player->getController()) != nullptr,
                "attachPlayer should install a player controller");
    expect_true(std::dynamic_pointer_cast<CPlayerFightController>(player->getFightController()) != nullptr,
                "attachPlayer should install a player fight controller");
    expect_true(player->getMap() == new_map, "attachPlayer should update map ownership");
    expect_true(player->getCoords() == new_map->getEntry(), "attachPlayer should place the player at the entry");
    expect_true(count_players_on_map(new_map) == 1, "attachPlayer should leave exactly one player object");
    expect_true(new_map->getObjectCacheEntryCountForTesting() == 1,
                "attachPlayer should create exactly one spatial cache entry for the player");
    expect_true(first_attach_trigger_count >= 2, "attachPlayer should register player lifecycle triggers");

    new_map->attachPlayer(player, Coords(4, 3, 0));

    expect_true(player->getCoords() == Coords(4, 3, 0), "attachPlayer(coords) should relocate the same player");
    expect_true(count_players_on_map(new_map) == 1, "reattaching the same player should not duplicate player objects");
    expect_true(new_map->getObjectsAtCoords(new_map->getEntry()).empty(),
                "reattaching the same player should clear the old spatial cache entry");
    expect_true(new_map->getObjectsAtCoords(Coords(4, 3, 0)).contains(player),
                "reattaching the same player should index the new spatial cache entry");
    expect_true(new_map->getObjectCacheEntryCountForTesting() == 1,
                "reattaching the same player should keep exactly one spatial cache entry");
    expect_true(count_player_event_triggers(new_map) == first_attach_trigger_count,
                "reattaching the same player should not duplicate player triggers");

    auto replacement_player = game->createObject<CPlayer>("Warrior");
    new_map->attachPlayer(replacement_player, Coords(1, 1, 0));

    expect_true(new_map->getPlayer() == replacement_player, "attachPlayer should replace the active player pointer");
    expect_true(new_map->getObjectByName("player") == replacement_player,
                "attachPlayer should replace the canonical player object");
    expect_true(count_players_on_map(new_map) == 1, "replacing the player should preserve the one-player invariant");
    expect_true(!new_map->getObjects().contains(player),
                "replacing the player should remove the previous player object");
    expect_true(count_player_event_triggers(new_map) == first_attach_trigger_count,
                "replacing the player should not duplicate player triggers");
}

void test_map_keeps_tiles_and_objects_separate_by_z() {
    auto map = std::make_shared<CMap>();
    map->setXBounds({{0, 4}, {1, 4}});
    map->setYBounds({{0, 4}, {1, 4}});

    auto lower_floor = std::make_shared<CTile>();
    lower_floor->setCanStep(true);
    lower_floor->setTileType("lowerFloor");
    auto upper_wall = std::make_shared<CTile>();
    upper_wall->setCanStep(false);
    upper_wall->setTileType("upperWall");
    auto upper_floor = std::make_shared<CTile>();
    upper_floor->setCanStep(true);
    upper_floor->setTileType("upperFloor");
    auto lower_probe_floor = std::make_shared<CTile>();
    lower_probe_floor->setCanStep(true);
    lower_probe_floor->setTileType("lowerProbeFloor");

    expect_true(map->addTile(lower_floor, 1, 1, 0), "same x/y should accept a level 0 tile");
    expect_true(map->addTile(upper_wall, 1, 1, 1), "same x/y should accept a separate level 1 tile");
    expect_true(!map->addTile(std::make_shared<CTile>(), 1, 1, 0),
                "duplicate x/y/z tile coordinates should still be rejected");
    expect_true(map->addTile(lower_probe_floor, 2, 2, 0), "lower probe tile should be stored");
    expect_true(map->addTile(upper_floor, 2, 2, 1), "upper probe tile should be stored");

    expect_true(map->getTile(1, 1, 0) == lower_floor, "getTile should return the level 0 tile");
    expect_true(map->getTile(1, 1, 1) == upper_wall, "getTile should return the level 1 tile");
    expect_true(map->canStep(1, 1, 0), "walkable lower tile should be passable");
    expect_true(!map->canStep(1, 1, 1), "blocking upper tile should be impassable");
    expect_true(map->getTiles().size() == 4, "tile storage should count distinct z-level coordinates");

    auto lower_blocker = std::make_shared<CMapObject>();
    lower_blocker->setName("lowerBlocker");
    lower_blocker->setCanStep(false);
    lower_blocker->setPosX(2);
    lower_blocker->setPosY(2);
    lower_blocker->setPosZ(0);
    auto upper_marker = std::make_shared<CMapObject>();
    upper_marker->setName("upperMarker");
    upper_marker->setCanStep(true);
    upper_marker->setPosX(2);
    upper_marker->setPosY(2);
    upper_marker->setPosZ(1);

    map->setObjects({lower_blocker, upper_marker});
    auto lower_objects = map->getObjectsAtCoords(Coords(2, 2, 0));
    auto upper_objects = map->getObjectsAtCoords(Coords(2, 2, 1));
    expect_true(lower_objects.size() == 1 && lower_objects.contains(lower_blocker),
                "object lookup should return only objects on the requested lower level");
    expect_true(upper_objects.size() == 1 && upper_objects.contains(upper_marker),
                "object lookup should return only objects on the requested upper level");
    expect_true(!map->canStep(2, 2, 0), "lower blocking object should block only its own level");
    expect_true(map->canStep(2, 2, 1), "upper level should remain passable at the same x/y");

    auto old_upper_coords = upper_marker->getCoords();
    upper_marker->setPosX(3);
    map->objectMoved(upper_marker, old_upper_coords, upper_marker->getCoords());
    expect_true(map->getObjectsAtCoords(Coords(2, 2, 1)).empty(),
                "moving an upper-level object should clear its old z-specific cache entry");
    expect_true(map->getObjectsAtCoords(Coords(3, 2, 1)).contains(upper_marker),
                "moving an upper-level object should populate its new z-specific cache entry");
    expect_true(map->getObjectsAtCoords(Coords(2, 2, 0)).contains(lower_blocker),
                "moving an upper-level object should not disturb lower-level cache entries");
}

void test_can_step_checks_default_tile_passability_without_materializing() {
    auto game = nativeTestProfile().run("CGameLoader::loadGame", [] { return CGameLoader::loadGame(); });
    CGameLoader::startGameWithPlayer(game, "multilevel", "Warrior");
    auto map = game->getMap();

    const auto initial_tile_count = map->getTiles().size();
    const auto initial_navigation_revision = map->getNavigationRevision();
    expect_true(!map->contains(0, 0, 0), "sparse multilevel map should not materialize default tiles at load");
    expect_true(!map->canStep(0, 0, 0), "canStep should honor the level's blocking default tile");
    expect_true(map->getTiles().size() == initial_tile_count, "canStep should not materialize missing default tiles");
    expect_true(map->getNavigationRevision() == initial_navigation_revision,
                "canStep should not bump navigation revision for missing default tiles");
}

void test_animation_provider_uses_dynamic_animation_for_directory_resources() {
    auto game = nativeTestProfile().run("CGameLoader::loadGame", [] { return CGameLoader::loadGame(); });
    auto object = std::make_shared<CGameObject>();
    object->setAnimation("images/monsters/octobogz");

    auto animation = CAnimationProvider::getAnimation(game, object);
    expect_true(animation && animation->meta()->inherits("CDynamicAnimation"),
                "animation provider should use dynamic animations for directory resources");
}

void test_map_session_store_put_get_evict_and_ownership() {
    CMapSessionStore store;
    expect_true(store.size() == 0, "a new session store should be empty");

    auto first = std::make_shared<CMap>();
    first->setMapName("alpha");
    auto second = std::make_shared<CMap>();
    second->setMapName("alpha");
    auto beta = std::make_shared<CMap>();
    beta->setMapName("beta");

    store.put(first);                     // alpha / default instance, key derived from the map name
    store.put("alpha", "second", second); // alpha / explicit instance id
    store.put(beta, "");

    expect_true(store.size() == 3, "store should hold three distinct sessions");
    expect_true(store.get("alpha") == first, "default-instance get should return the stored map");
    expect_true(store.get("alpha", "second") == second, "instance get should return the per-instance map");
    expect_true(store.get("beta") == beta, "named get should return the stored map");
    expect_true(store.get("missing") == nullptr, "an absent session should resolve to null");
    expect_true(store.contains("alpha", "second"), "contains should report a stored instance session");
    expect_true(!store.contains("alpha", "third"), "contains should reject an unstored instance id");

    // The store owns its cached maps: dropping every external reference keeps the map alive.
    std::weak_ptr<CMap> weakBeta = beta;
    beta.reset();
    expect_true(!weakBeta.expired(), "store should retain ownership of cached maps");
    expect_true(store.get("beta") != nullptr, "a retained map should still be retrievable");

    expect_true(store.evict("alpha", "second"), "evict should report removing an existing session");
    expect_true(!store.evict("alpha", "second"), "evicting an absent session should report false");
    expect_true(store.get("alpha", "second") == nullptr, "an evicted session should no longer resolve");
    expect_true(store.get("alpha") == first, "evicting one instance should not affect the default session");

    auto replacement = std::make_shared<CMap>();
    replacement->setMapName("alpha");
    store.put(replacement);
    expect_true(store.get("alpha") == replacement, "putting the same key should replace the cached map");

    store.put(std::shared_ptr<CMap>(), "ignored");
    expect_true(!store.contains("", "ignored"), "putting a null map should be ignored");

    store.clear();
    expect_true(store.size() == 0, "clear should drop every session");
    expect_true(store.get("alpha") == nullptr, "a cleared store should resolve nothing");
}

void test_game_context_owns_a_map_session_store() {
    auto game = std::make_shared<CGame>();
    auto context = game->getContext();
    auto store = context->getMapSessionStore();
    expect_true(store != nullptr, "context should expose a map session store");
    expect_true(context->getMapSessionStore() == store, "context should return the same store instance on each call");

    auto cached = std::make_shared<CMap>();
    cached->setMapName("cached");
    store->put(cached);
    expect_true(context->getMapSessionStore()->get("cached") == cached,
                "context-owned store should retain maps across accessor calls");
}

void test_scene_manager_reload_vs_persistent_transition_requests() {
    auto game = nativeTestProfile().run("CGameLoader::loadGame", [] { return CGameLoader::loadGame(); });
    CGameLoader::startGameWithPlayer(game, "test", "Warrior");
    auto store = game->getContext()->getMapSessionStore();
    auto source_map = game->getMap();
    auto player = source_map->getPlayer();
    source_map->setTurn(9);
    source_map->setBoolProperty("session_marker", true);
    const auto departure = player->getCoords();
    const Coords return_target = first_adjacent_walkable(source_map, departure);

    // Opt-in persistent transition: retain the source session under an anchor while moving away.
    CMapTransitionRequest retain_request;
    retain_request.targetMap = "ritual";
    retain_request.retainSourceMap = true;
    retain_request.returnAnchor = "camp";
    expect_true(game->requestMapTransition(retain_request),
                "explicit transition request should be accepted while the scene manager is idle");
    pump_event_loop_iterations();

    auto ritual_map = game->getMap();
    expect_true(ritual_map != source_map, "explicit transition request should commit a map swap");
    expect_true(ritual_map->getMapName() == "ritual", "explicit request should commit to the requested destination");
    expect_true(ritual_map->getTurn() == 9, "carryTurn should default to the legacy turn transfer");
    expect_true(player->getCoords() == ritual_map->getEntry(),
                "a request without targetCoords should place the player at the destination entry");
    expect_true(store->contains("test", "camp"), "retainSourceMap should store the source session under the anchor");
    expect_true(store->get("test", "camp") == source_map, "the retained session should be the source map instance");

    // Persistent return: reuse the retained session with explicit coordinates and its own turn.
    ritual_map->setTurn(21);
    const Coords ritual_position = first_adjacent_walkable(ritual_map, player->getCoords());
    player->relocateWithoutMoveHooks(ritual_position);
    CMapTransitionRequest reuse_request;
    reuse_request.targetMap = "test";
    reuse_request.reuseLoadedMap = true;
    reuse_request.returnAnchor = "camp";
    reuse_request.retainSourceMap = true;
    reuse_request.sourceInstanceId = "inner";
    reuse_request.targetCoords = return_target;
    reuse_request.carryTurn = false;
    expect_true(game->requestMapTransition(reuse_request), "persistent return request should be accepted");
    pump_event_loop_iterations();

    expect_true(game->getMap() == source_map, "reuseLoadedMap should restore the retained map instance");
    expect_true(game->getMap()->getBoolProperty("session_marker"),
                "a persistent session should keep its runtime state across the round trip");
    expect_true(game->getMap()->getTurn() == 9, "carryTurn=false should keep the retained session's own turn");
    expect_true(game->getMap()->getPlayer() == player, "persistent transition should transfer the same player object");
    expect_true(player->getCoords() == return_target, "targetCoords should place the player explicitly");
    expect_true(!source_map->getObjectsAtCoords(departure).contains(player) &&
                    source_map->getObjectsAtCoords(return_target).contains(player),
                "the retained map must index the returning player only at the new target");
    player->setName("renamedPlayer");
    expect_true(player->getName() == "player" && source_map->getObjectByName("player") == player,
                "the registered player must keep its canonical name");
    expect_true(count_players_on_map(game->getMap()) == 1,
                "reattaching the player to a retained session should not duplicate it");
    expect_true(store->get("ritual", "inner") == ritual_map && !store->contains("ritual", "camp") &&
                    store->getReturnCoords("ritual", "inner") == ritual_position,
                "the retained source key must be independent of the destination anchor");

    CMapTransitionRequest visit;
    visit.targetMap = "ritual";
    visit.returnAnchor = "camp";
    visit.targetInstanceId = "inner";
    visit.retainSourceMap = true;
    visit.reuseLoadedMap = true;
    visit.carryTurn = false;
    expect_true(game->requestMapTransition(visit), "a second visit can select an independent destination key");
    pump_event_loop_iterations();
    expect_true(game->getMap() == ritual_map && ritual_map->getTurn() == 21 && ritual_map->getPlayer() == player &&
                    player->getCoords() == ritual_position && count_player_event_triggers(ritual_map) == 2 &&
                    count_players_on_map(ritual_map) == 1,
                "the named ritual instance must restore its own turn, player, hooks and departure location");
    reuse_request.targetCoords.reset();
    reuse_request.targetInstanceId = "camp";
    expect_true(game->requestMapTransition(reuse_request), "an exact return without a placement must be accepted");
    pump_event_loop_iterations();
    expect_true(game->getMap() == source_map && source_map->getPlayer() == player &&
                    player->getCoords() == return_target && count_player_event_triggers(source_map) == 2 &&
                    count_players_on_map(source_map) == 1 && game->getResourcesProvider()->getActiveScope() == "test",
                "returning to camp must preserve one player, one pair of hooks and current map resources");

    // Reload semantics stay the default: a plain request reloads even when a session is retained.
    CMapTransitionRequest reload_request;
    reload_request.targetMap = "ritual";
    expect_true(game->requestMapTransition(reload_request), "default reload request should be accepted");
    pump_event_loop_iterations();
    expect_true(game->getMap() != ritual_map, "a default request should reload the destination from content");
    expect_true(game->getMap()->getMapName() == "ritual", "default reload request should commit to the destination");

    CMapTransitionRequest reload_back_request;
    reload_back_request.targetMap = "test";
    expect_true(game->requestMapTransition(reload_back_request), "reload-back request should be accepted");
    pump_event_loop_iterations();
    expect_true(game->getMap() != source_map,
                "without reuseLoadedMap the destination should be reloaded even when a session is retained");
    expect_true(!game->getMap()->getBoolProperty("session_marker"),
                "a reload transition should not resurrect retained-session runtime state");
    expect_true(store->get("test", "camp") == source_map, "reload transitions should leave retained sessions intact");
    store->put(ritual_map);
    expect_true(store->evict("ritual", "inner"), "a named instance can be evicted independently");
    visit.retainSourceMap = false;
    expect_true(game->requestMapTransition(visit), "missing exact keys may fall back to a fresh load");
    pump_event_loop_iterations();
    expect_true(game->getMap() != ritual_map && game->getMap()->getMapName() == "ritual" &&
                    store->get("ritual") == ritual_map && !store->getReturnCoords("ritual", "inner") &&
                    player->getCoords() == game->getMap()->getEntry(),
                "an evicted exact destination must never resurrect the default session or a stale location");
}

class TurnCountingController : public CController {
  public:
    vstd::task<Coords> controlAsync(std::shared_ptr<CCreature> creature) override {
        controlCalls++;
        co_await vstd::post(vstd::event_loop<>::instance());
        co_return creature->getCoords();
    }

    int controlCalls = 0;
};

class PreparedPlayerEntryProbe : public CEvent {
  public:
    void onEnter(std::shared_ptr<CGameEvent> event) override {
        auto caused = std::dynamic_pointer_cast<CGameEventCaused>(event);
        auto creature = caused ? std::dynamic_pointer_cast<CCreature>(caused->getCause()) : nullptr;
        if (creature && creature->isPlayer()) {
            observedPreparation = creature->getBoolProperty("chapterPrepared");
            if (closeSessionOnEntry) {
                getGame()->getContext()->shutdown();
                return;
            }
            if (failEntry) {
                throw std::runtime_error("deliberate destination entry failure");
            }
        }
    }

    bool observedPreparation = false;
    bool closeSessionOnEntry = false;
    bool failEntry = false;
};

struct AsyncPreparationState {
    bool ready = false;
    bool fail = false;
    int started = 0;
    int finished = 0;
};

struct AtomicEntryState {
    bool ready = false;
    bool cancel = false;
    bool fail = false;
    int entered = 0;
};

struct AsyncCreateState {
    bool ready = false;
    bool fail = false;
    bool spawnReturned = false;
    int entered = 0;
    int finished = 0;
    int queued = 0;
    int frames = 0;
};

vstd::task<void> awaitAsyncCreate(std::shared_ptr<AsyncCreateState> state) {
    ++state->entered;
    co_await vstd::until(vstd::event_loop<>::instance(), [state] { return state->ready; });
    if (state->fail) {
        throw std::runtime_error("deliberate asynchronous creation failure");
    }
    ++state->finished;
}

class AsyncCreateProbe : public CMapObject {
  public:
    int created = 0;

    void onCreate(std::shared_ptr<CGameEvent>) override { ++created; }
};

class AsyncPlayerCreateProbe : public CPlayer {
  public:
    int created = 0;

    void onCreate(std::shared_ptr<CGameEvent>) override { ++created; }
};

void testAsyncObjectCreationSuspendsWithoutNestedPumpingAndRejectsStaleMovement() {
    enum class Outcome { Complete, Cancel, Fail, Superseded, Replaced, Relocated, Blocked, ObserverRelocated };
    CTypes::register_type_metadata<ObjectChangedProbe, CGameObject>();
    auto game = CGameLoader::loadGame();
    auto context = game->getContext();
    auto map = std::make_shared<CMap>();
    map->setGame(game);
    game->setMap(map);
    for (const auto coords : {Coords(2, 0, 0), Coords(4, 0, 0)}) {
        auto tile = std::make_shared<CTile>();
        tile->setCanStep(true);
        map->addTile(tile, coords.x, coords.y, coords.z);
    }
    auto loop = vstd::event_loop<>::instance();
    int identity = 0;
    for (auto outcome : {Outcome::Complete, Outcome::Cancel, Outcome::Fail, Outcome::Superseded, Outcome::Replaced,
                         Outcome::Relocated, Outcome::Blocked, Outcome::ObserverRelocated}) {
        map->getTile(2, 0, 0)->setCanStep(true);
        auto state = std::make_shared<AsyncCreateState>();
        auto object = std::make_shared<AsyncCreateProbe>();
        object->setName("asyncCreateProbe" + std::to_string(++identity));
        object->setCanStep(true);
        object->setGame(game);
        const auto origin = object->getCoords();
        auto trigger = std::make_shared<CCustomTrigger>(object->getName(), "onCreate",
                                                        [state](auto, auto) { return awaitAsyncCreate(state); });
        map->getEventHandler()->registerTrigger(trigger);
        auto frame = loop->connectFrameCallback([state](int) { ++state->frames; });
        loop->invoke([state] {
            ++state->queued;
            if (!state->spawnReturned) {
                state->ready = true;
            }
        });
        auto creation = context->spawnTask(map->addObjectAsync(object, Coords(2, 0, 0)));
        state->spawnReturned = true;
        expect_true(!creation.finished() && state->queued == 0 && state->frames == 0 && object->getCoords() == origin &&
                        map->getObjectByName(object->getName()) == object,
                    "async creation must suspend its native receipt without pumping queued work or display frames");
        for (int phase = 0; phase < 64 && !state->entered && !creation.finished(); ++phase) {
            loop->runReady();
        }
        expect_true(!creation.finished() && object->created == 1 && state->entered == 1 && state->finished == 0 &&
                        !state->ready && state->frames == 0,
                    "ordered coroutine phases must reach the creation receipt without completing its closed gate");
        std::shared_ptr<ObjectChangedProbe> observer;
        if (outcome == Outcome::Cancel) {
            creation.requestStop();
        } else if (outcome == Outcome::Fail) {
            state->fail = true;
        } else if (outcome == Outcome::Superseded) {
            context->advanceTransitionGeneration();
        } else if (outcome == Outcome::Replaced) {
            auto replacement = std::make_shared<CMapObject>();
            replacement->setName(object->getName());
            replacement->setCanStep(true);
            replacement->setGame(game);
            map->setObjects({replacement});
        } else if (outcome == Outcome::Relocated) {
            object->relocateWithoutMoveHooks(Coords(3, 0, 0));
        } else if (outcome == Outcome::Blocked) {
            map->getTile(2, 0, 0)->setCanStep(false);
        } else if (outcome == Outcome::ObserverRelocated) {
            observer = std::make_shared<ObjectChangedProbe>();
            observer->setGame(game);
            observer->onNextChange = [object] { object->relocateWithoutMoveHooks(Coords(3, 0, 0)); };
            map->connect("objectChanged", observer, "onObjectChanged");
        }
        state->ready = true;
        for (int phase = 0; phase < 64 && !creation.finished(); ++phase) {
            loop->runReady();
        }
        expect_true(creation.finished(), "creation completion or cancellation must finish within bounded ready phases");
        bool cancelled = false;
        bool failed = false;
        if (creation.finished()) {
            try {
                creation.get();
            } catch (const vstd::task_cancelled &) {
                cancelled = true;
            } catch (const std::runtime_error &error) {
                failed = std::string(error.what()) == "deliberate asynchronous creation failure";
            }
        }
        loop->runReady();
        const auto expected = outcome == Outcome::Complete                                             ? Coords(2, 0, 0)
                              : outcome == Outcome::Relocated || outcome == Outcome::ObserverRelocated ? Coords(3, 0, 0)
                                                                                                       : origin;
        expect_true(
            cancelled == (outcome == Outcome::Cancel) && failed == (outcome == Outcome::Fail) &&
                object->getCoords() == expected && object->created == 1 && state->entered == 1 &&
                state->finished == ((cancelled || failed) ? 0 : 1) && state->queued == 1 && state->frames == 0,
            "creation receipts must run once and reject cancelled, failed, stale, replaced or blocked movement");
        if (outcome != Outcome::Replaced) {
            expect_true(map->getObjectByName(object->getName()) == object &&
                            map->getObjectsAtCoords(expected).contains(object),
                        "creation and observer relocation must preserve the exact actor's spatial registration");
            auto duplicate = context->spawnTask(map->addObjectAsync(object, Coords(4, 0, 0)));
            for (int phase = 0; phase < 64 && !duplicate.finished(); ++phase) {
                loop->runReady();
            }
            expect_true(duplicate.finished() && object->getCoords() == expected && object->created == 1 &&
                            state->entered == 1 && state->frames == 0,
                        "a duplicate async insertion must not repeat creation or move the existing actor");
            if (duplicate.finished()) {
                duplicate.get();
            }
        }
    }
    auto checkEntryPath = [&](const auto &entryMap, const auto &object, auto start, bool attached) {
        auto state = std::make_shared<AsyncCreateState>();
        entryMap->getEventHandler()->registerTrigger(std::make_shared<CCustomTrigger>(
            object->getName(), "onCreate", [state](auto, auto) { return awaitAsyncCreate(state); }));
        auto frame = loop->connectFrameCallback([state](int) { ++state->frames; });
        loop->invoke([state] {
            ++state->queued;
            if (!state->spawnReturned) {
                state->ready = true;
            }
        });
        auto creation = context->spawnTask(start());
        state->spawnReturned = true;
        expect_true(!creation.finished() && state->queued == 0 && state->frames == 0,
                    "named creation and player setup/attachment must return without nested queue or frame pumping");
        for (int phase = 0; phase < 64 && !state->entered && !creation.finished(); ++phase) {
            loop->runReady();
        }
        expect_true(!creation.finished() && object->created == 1 && state->entered == 1 && !state->ready &&
                        object->getCoords() == (attached ? Coords(2, 0, 0) : ZERO) &&
                        entryMap->getObjectByName(object->getName()) == object,
                    "creation gates must preserve each entry path's committed object and coordinate ordering");
        state->ready = true;
        for (int phase = 0; phase < 64 && !creation.finished(); ++phase) {
            loop->runReady();
        }
        expect_true(creation.finished(), "every creation entry path must complete in bounded ready phases");
        if (creation.finished()) {
            (void)creation.get();
        }
        expect_true(object->created == 1 && state->entered == 1 && state->finished == 1 && state->queued == 1 &&
                        state->frames == 0 && object->getCoords() == Coords(2, 0, 0),
                    "creation entry paths must await exactly one receipt and finish at the requested destination");
    };
    auto makeEntryMap = [&] {
        auto destination = std::make_shared<CMap>();
        destination->setGame(game);
        destination->setEntryX(2);
        auto tile = std::make_shared<CTile>();
        tile->setCanStep(true);
        destination->addTile(tile, 2, 0, 0);
        game->setMap(destination);
        return destination;
    };
    {
        auto destination = makeEntryMap();
        auto object = std::make_shared<AsyncCreateProbe>();
        object->setGame(game);
        object->setName("namedAsyncCreateProbe");
        object->setCanStep(true);
        game->getObjectHandler()->registerType("nativeAsyncCreateTemplate", [object] { return object; });
        checkEntryPath(
            destination, object,
            [&] { return destination->addObjectByNameAsync("nativeAsyncCreateTemplate", Coords(2, 0, 0)); }, false);
    }
    for (bool attached : {false, true}) {
        auto destination = makeEntryMap();
        auto player = std::make_shared<AsyncPlayerCreateProbe>();
        player->setGame(game);
        player->setName("player");
        player->setLevel(1);
        checkEntryPath(
            destination, player,
            [&] {
                return attached ? destination->attachPlayerAsync(player, Coords(2, 0, 0))
                                : destination->setPlayerAsync(player);
            },
            attached);
        expect_true(destination->getPlayer() == player && !player->getPendingMoveOrigin(),
                    "player creation must preserve paired attachment identity and finish its movement origin");
    }
    context->shutdown();
}

vstd::task<void> awaitAtomicEntry(std::shared_ptr<AtomicEntryState> state) {
    ++state->entered;
    co_await vstd::until(vstd::event_loop<>::instance(), [state] { return state->ready; });
    if (state->cancel) {
        throw vstd::task_cancelled();
    }
    if (state->fail) {
        throw std::runtime_error("deliberate asynchronous entry failure");
    }
}

struct AsyncStartState {
    bool ready = false;
    int entered = 0;
};

class SuspendedStartPlayer : public CPlayer {
  public:
    explicit SuspendedStartPlayer(std::shared_ptr<AsyncStartState> state) : state(std::move(state)) {}

    vstd::task<void> afterMoveAsync() override {
        return [](std::shared_ptr<CPlayer> self, std::shared_ptr<AsyncStartState> state) -> vstd::task<void> {
            struct OriginOwner {
                std::shared_ptr<CPlayer> self;
                ~OriginOwner() { self->cancelMove(); }
            } originOwner{self};
            ++state->entered;
            co_await vstd::until(vstd::event_loop<>::instance(), [state] { return state->ready; });
            co_await self->CCreature::afterMoveAsync();
        }(this->ptr<CPlayer>(), state);
    }

  private:
    std::shared_ptr<AsyncStartState> state;
};

class AsyncStartMapFixture {
  public:
    explicit AsyncStartMapFixture(bool malformed = true) {
        const auto stamp = std::chrono::steady_clock::now().time_since_epoch().count();
        for (int attempt = 0; attempt < 32; ++attempt) {
            auto candidate = std::filesystem::temp_directory_path() /
                             ("nouraajd-async-start-" + std::to_string(stamp) + "-" + std::to_string(attempt));
            if (std::filesystem::create_directory(candidate)) {
                root = candidate;
                break;
            }
        }
        if (root.empty()) {
            throw std::runtime_error("Cannot create isolated async-start map fixture");
        }
        const auto packaged = root / "packaged";
        const auto writable = root / "writable";
        const auto mapDirectory = packaged / "maps" / "unitAsyncStartFixture";
        std::filesystem::create_directories(mapDirectory);
        std::filesystem::create_directory(writable);
        json document = {
            {"properties", {{"x", 0}, {"y", 0}, {"z", 0}}},
            {"layers", json::array({{{"type", "tilelayer"},
                                     {"properties", {{"level", 0}}},
                                     {"width", 1},
                                     {"height", 1},
                                     {"data", json::array({malformed ? json("bad-tile-id") : json(1)})}}})}};
        std::ofstream output(mapDirectory / "map.json");
        document["tilesets"] = json::array({{{"tileproperties", {{"0", {{"type", "unitReentrantStartTile"}}}}}}});
        output << document.dump();
        output.close();
        expect_true(CResourcesProvider::configurePlatformRoots(packaged.string(), writable.string()),
                    "the malformed start fixture must use isolated packaged and writable roots");
    }

    ~AsyncStartMapFixture() {
        CResourcesProvider::clearPlatformRoots();
        std::error_code error;
        std::filesystem::remove_all(root, error);
    }

  private:
    std::filesystem::path root;
};

struct AtomicPreparationState {
    bool ready = false;
    int started = 0;
    int finished = 0;
    std::function<void()> snapshotBeforeCommit;
};

vstd::task<void> prepareAtomicTransition(std::shared_ptr<AtomicPreparationState> state) {
    ++state->started;
    auto loop = vstd::event_loop<>::instance();
    co_await vstd::until(loop, [state] { return state->ready; });
    ++state->finished;
    loop->invoke(state->snapshotBeforeCommit);
}

vstd::task<void> skippedTransitionChild(std::shared_ptr<scene_detail::CTransitionCompletion> completion,
                                        bool &started) {
    started = true;
    completion->finish(true);
    co_return;
}

vstd::task<void> cancelBeforeTransitionChild(vstd::task_group &group,
                                             std::shared_ptr<scene_detail::CTransitionCompletion> completion,
                                             bool &started) {
    group.requestStop();
    co_await skippedTransitionChild(std::move(completion), started);
}

void testSceneCompletionOwnsSkippedLazyChildren() {
    std::vector<bool> results;
    auto capture = std::make_shared<int>(7);
    std::weak_ptr<int> lifetime = capture;
    auto completion = std::make_shared<scene_detail::CTransitionCompletion>([capture, &results](bool success) {
        expect_true(*capture == 7, "the completion callback retains its owned captures until settlement");
        results.push_back(success);
    });
    capture.reset();
    bool started = false;
    vstd::task_group group;
    auto handle = group.spawn(cancelBeforeTransitionChild(group, std::move(completion), started),
                              vstd::loopScheduler(vstd::event_loop<>::instance()));
    for (int phase = 0; phase < 8 && !handle.finished(); ++phase) {
        vstd::event_loop<>::instance()->runReady();
    }
    expect_true(handle.finished() && !started && results == std::vector<bool>{false} && lifetime.expired(),
                "cancellation before a lazy child starts rejects once and releases its callback captures");

    int calls = 0;
    auto throwing = std::make_shared<scene_detail::CTransitionCompletion>([&calls](bool success) {
        ++calls;
        expect_true(success, "the first completion wins even if its callback throws");
        throw std::runtime_error("deliberate completion callback failure");
    });
    throwing->finish(true);
    throwing->finish(false);
    throwing.reset();
    expect_true(calls == 1, "explicit completion and destructor cleanup cannot repeat a throwing callback");
}

vstd::task<void> prepareTransitionAsync(std::weak_ptr<CGame> weakGame, std::weak_ptr<CMap> source,
                                        std::shared_ptr<AsyncPreparationState> state, std::unique_ptr<int> owner) {
    expect_true(owner && *owner == 41, "async preparation retains its move-only callback capture");
    state->started++;
    co_await vstd::until(vstd::event_loop<>::instance(), [state] { return state->ready; });
    auto game = weakGame.lock();
    expect_true(game && game->getMap() == source.lock(), "suspended preparation resumes against the source map");
    if (state->fail) {
        throw std::runtime_error("deliberate asynchronous preparation failure");
    }
    game->getMap()->getPlayer()->setBoolProperty("chapterPrepared", true);
    state->finished++;
}

void test_scene_manager_awaits_preparation_and_rolls_back_errors() {
    auto game = nativeTestProfile().run("CGameLoader::loadGame", [] { return CGameLoader::loadGame(); });
    CGameLoader::startGameWithPlayer(game, "test", "Warrior");
    auto source = game->getMap();
    auto player = source->getPlayer();
    const auto sourceCoords = player->getCoords();
    const auto sourceScope = game->getResourcesProvider()->getActiveScope();
    auto destination = CMapLoader::loadNewMap(game, "ritual");
    auto probe = std::make_shared<PreparedPlayerEntryProbe>();
    probe->setName("asyncPreparedEntryProbe");
    probe->setGame(game);
    const auto target = first_adjacent_walkable(destination, destination->getEntry());
    probe->setPosX(target.x);
    probe->setPosY(target.y);
    probe->setPosZ(target.z);
    destination->addObject(probe);
    game->getContext()->getMapSessionStore()->put(destination);
    game->setMap(source);

    std::vector<bool> completions;
    for (const bool fail : {true, false}) {
        auto state = std::make_shared<AsyncPreparationState>();
        state->fail = fail;
        CMapTransitionRequest request;
        request.targetMap = "ritual";
        request.targetCoords = target;
        request.reuseLoadedMap = true;
        request.onFinished = [&](bool success) { completions.push_back(success); };
        auto preparation = [weakGame = std::weak_ptr<CGame>(game), weakSource = std::weak_ptr<CMap>(source), state,
                            owner = std::make_unique<int>(41)]() mutable {
            return prepareTransitionAsync(weakGame, weakSource, state, std::move(owner));
        };
        expect_true(game->getSceneManager()->requestMapChange(game, request, std::move(preparation)),
                    "a move-only asynchronous preparation is accepted");
        pump_event_loop_iterations();
        expect_true(state->started == 1 && state->finished == 0 && !probe->observedPreparation,
                    "destination entry waits for asynchronous preparation without pumping a nested loop");
        expect_true(game->getMap() == source && player->getCoords() == sourceCoords &&
                        game->getResourcesProvider()->getActiveScope() == sourceScope,
                    "the complete source stays active throughout suspended preparation");
        expect_true(completions.size() == (fail ? 0U : 1U), "suspended preparation has no premature completion");
        bool posted = false;
        vstd::event_loop<>::instance()->invoke([&] { posted = true; });
        pump_event_loop_iterations(1);
        expect_true(posted && state->finished == 0, "other main-loop work progresses while preparation is suspended");

        state->ready = true;
        pump_event_loop_iterations();
        expect_true(!game->getSceneManager()->isTransitionPending(), "preparation completion releases transition slot");
        if (fail) {
            expect_true(completions == std::vector<bool>{false} && state->finished == 0,
                        "preparation failure reports false exactly once");
            expect_true(game->getMap() == source && source->getPlayer() == player &&
                            game->getResourcesProvider()->getActiveScope() == sourceScope,
                        "preparation failure restores the source before its completion callback");
        } else {
            expect_true(completions == std::vector<bool>({false, true}) && state->finished == 1 &&
                            probe->observedPreparation && game->getMap() == destination,
                        "a retry commits only after awaited preparation and destination entry");
        }
    }

    auto state = std::make_shared<AsyncPreparationState>();
    auto context = game->getContext();
    std::weak_ptr<CGame> owner = game;
    expect_true(game->changeMapWithPreparationFlow(
                    "test",
                    [owner, weakSource = std::weak_ptr<CMap>(destination), state,
                     capture = std::make_unique<int>(41)]() mutable {
                        return prepareTransitionAsync(owner, weakSource, state, std::move(capture));
                    },
                    [&](bool success) { completions.push_back(success); }),
                "the native flow API queues a suspended preparation");
    pump_event_loop_iterations();
    expect_true(state->started == 1 && state->finished == 0, "the final flow is suspended before teardown");
    std::cout << "[map-lifetime] preparation beforeReset owners=" << game.use_count()
              << " active=" << context->isActive() << std::endl;
    game.reset();
    std::cout << "[map-lifetime] preparation afterReset owners=" << owner.use_count()
              << " active=" << context->isActive() << " completions=" << completions.size() << std::endl;
    expect_true(owner.expired() && !context->isActive(),
                "a suspended preparation cannot retain the game or block its destructor");
    expect_true(completions == std::vector<bool>({false, true, false}) && state->finished == 0,
                "teardown cancels suspended preparation and completes it exactly once");
    pump_event_loop_iterations();
    expect_true(completions.size() == 3, "cancelled transition continuations cannot repeat completion");
}

void testSceneCommitRunsAfterPreparationAndBeforeQueuedObservers() {
    enum class Result {
        RejectPreparation,
        ReplaceSourcePlayer,
        CancelEntry,
        FailEntry,
        ReplaceDestinationPlayer,
        SupersededEntry,
        Complete
    };
    auto game = nativeTestProfile().run("CGameLoader::loadGame", [] { return CGameLoader::loadGame(); });
    CGameLoader::startGameWithPlayer(game, "test", "Warrior");
    auto source = game->getMap();
    auto player = source->getPlayer();
    const auto sourceCoords = player->getCoords();
    const auto sourceController = player->getController();
    const auto sourceFightController = player->getFightController();
    const auto sourceScope = game->getResourcesProvider()->getActiveScope();
    auto destination = CMapLoader::loadNewMap(game, "ritual");
    const auto target = first_adjacent_walkable(destination, destination->getEntry());
    auto marker = std::make_shared<CEvent>();
    marker->setName("atomicEntryMarker");
    marker->setGame(game);
    marker->setPosX(target.x);
    marker->setPosY(target.y);
    marker->setPosZ(target.z);
    destination->addObject(marker);
    auto entry = std::make_shared<AtomicEntryState>();
    auto trigger = std::make_shared<CCustomTrigger>(marker->getName(), "onEnter",
                                                    [entry](auto, auto) { return awaitAtomicEntry(entry); });
    trigger->setName("atomicEntryReceipt");
    destination->getEventHandler()->registerTrigger(trigger);
    game->getContext()->getMapSessionStore()->put(destination);
    game->setMap(source);
    auto loop = vstd::event_loop<>::instance();
    auto restoreSource = [&] {
        destination->detachPlayer();
        game->setMap(source);
        auto attachment = game->getContext()->spawnTask(source->attachPlayerAsync(player, sourceCoords));
        for (int phase = 0; phase < 64 && !attachment.finished(); ++phase) {
            loop->runReady();
        }
        expect_true(attachment.finished(), "the fixture must restore its source attachment before the next request");
        if (attachment.finished()) {
            attachment.get();
        }
        player->setController(sourceController);
        player->setFightController(sourceFightController);
    };
    for (auto result : {Result::RejectPreparation, Result::ReplaceSourcePlayer, Result::CancelEntry, Result::FailEntry,
                        Result::ReplaceDestinationPlayer, Result::SupersededEntry, Result::Complete}) {
        auto state = std::make_shared<AtomicPreparationState>();
        *entry = AtomicEntryState{};
        entry->cancel = result == Result::CancelEntry;
        entry->fail = result == Result::FailEntry;
        const bool replacedSource = result == Result::ReplaceSourcePlayer;
        const bool rejected = result == Result::RejectPreparation || replacedSource;
        std::shared_ptr<CPlayer> replacement;
        vstd::task_handle<void> replacementAttachment;
        const bool success = result == Result::Complete;
        const bool superseded = result == Result::SupersededEntry;
        const bool replacedDestination = result == Result::ReplaceDestinationPlayer;
        bool observedSource = false;
        bool observedDestination = false;
        int commits = 0;
        std::vector<bool> completed;
        player->setBoolProperty("chapterPrepared", false);
        state->snapshotBeforeCommit = [&] {
            observedSource = true;
            expect_true(game->getMap() == source && !player->getBoolProperty("chapterPrepared"),
                        "a queued save after preparation completion must still observe source chapter state");
            if (replacedSource) {
                source->detachPlayer();
                replacement = game->createObject<CPlayer>("Warrior");
                replacementAttachment =
                    game->getContext()->spawnTask(source->attachPlayerAsync(replacement, sourceCoords));
            } else if (rejected) {
                game->getContext()->advanceTransitionGeneration();
            }
        };
        CMapTransitionRequest request;
        request.targetMap = "ritual";
        request.targetCoords = target;
        request.reuseLoadedMap = true;
        request.beforePlayerEntry = [&] {
            ++commits;
            expect_true(state->finished == 1 && game->getMap() == source,
                        "synchronous commit must run after preparation and against the validated source");
            player->setBoolProperty("chapterPrepared", true);
            loop->invoke([&] {
                observedDestination = true;
                expect_true(
                    game->getMap() == destination && destination->getPlayer() == player &&
                        destination->getObjectByName("player") == player &&
                        source->getObjectByName("player") == player &&
                        player->getCoords() == destination->normalizeCoords(target) &&
                        player->getBoolProperty("chapterPrepared") && !player->getPendingMoveOrigin(),
                    "work posted by commit must see paired destination identity, coordinates and chapter state");
            });
        };
        request.onFinished = [&](bool completedSuccessfully) {
            completed.push_back(completedSuccessfully);
            if (!completedSuccessfully && !superseded) {
                player->setBoolProperty("chapterPrepared", false);
            }
        };
        expect_true(game->getSceneManager()->requestMapChange(game, std::move(request),
                                                              [state] { return prepareAtomicTransition(state); }),
                    "an asynchronous preparation with a synchronous commit must be accepted");
        expect_true(state->started == 0, "requesting a transition must not pump preparation or queued observers");
        for (int phase = 0; phase < 32 && state->started == 0; ++phase) {
            loop->runReady();
        }
        expect_true(state->started == 1 && commits == 0 && !player->getBoolProperty("chapterPrepared"),
                    "suspended presentation must not apply any campaign commit");
        state->ready = true;
        for (int phase = 0; phase < 64 && (rejected ? completed.empty() : entry->entered == 0); ++phase) {
            loop->runReady();
        }
        expect_true(observedSource && state->finished == 1 && commits == (rejected ? 0 : 1),
                    "the queued source snapshot must precede a valid commit and prevent any stale commit");
        if (!rejected) {
            expect_true(
                observedDestination && entry->entered == 1 && completed.empty() && game->getMap() == destination &&
                    player->getCoords() == target,
                "destination entry must suspend after atomic attachment without completing or nesting the loop");
            if (replacedDestination) {
                replacement = game->createObject<CPlayer>("Warrior");
                replacementAttachment =
                    game->getContext()->spawnTask(destination->attachPlayerAsync(replacement, destination->getEntry()));
            } else if (superseded) {
                game->getContext()->advanceTransitionGeneration();
                player->relocateWithoutMoveHooks(destination->getEntry());
            }
            entry->ready = true;
            for (int phase = 0; phase < 64 && completed.empty(); ++phase) {
                loop->runReady();
            }
        }
        expect_true(completed == std::vector<bool>{success} && observedDestination == !rejected,
                    "preparation rejection, entry cancellation, entry failure and success must each settle once");
        if (replacedSource) {
            expect_true(
                game->getMap() == source && source->getPlayer() == replacement &&
                    source->getObjectByName("player") == replacement && replacement->getCoords() == sourceCoords,
                "preparation rejection must preserve a replacement source player instead of restoring stale identity");
            for (int phase = 0; phase < 64 && !replacementAttachment.finished(); ++phase) {
                loop->runReady();
            }
            expect_true(replacementAttachment.finished(), "the replacement source attachment must complete");
            source->detachPlayer();
            restoreSource();
        } else if (replacedDestination) {
            expect_true(game->getMap() == destination && destination->getPlayer() == replacement &&
                            destination->getObjectByName("player") == replacement &&
                            replacement->getMap() == destination,
                        "a rejected old entry must preserve a same-generation replacement destination player");
            for (int phase = 0; phase < 64 && !replacementAttachment.finished(); ++phase) {
                loop->runReady();
            }
            expect_true(replacementAttachment.finished(), "the replacement destination attachment must complete");
            restoreSource();
        } else if (superseded) {
            expect_true(game->getMap() == destination && destination->getPlayer() == player &&
                            destination->getObjectByName("player") == player && player->getMap() == destination &&
                            player->getCoords() == destination->getEntry() &&
                            player->getBoolProperty("chapterPrepared"),
                        "a stale entry task must not detach or roll back the current destination player");
            restoreSource();
        } else if (!success) {
            expect_true(
                game->getMap() == source && source->getPlayer() == player && player->getMap() == source &&
                    player->getCoords() == sourceCoords && player->getController() == sourceController &&
                    player->getFightController() == sourceFightController &&
                    game->getResourcesProvider()->getActiveScope() == sourceScope &&
                    destination->getPlayer() == nullptr && !player->getBoolProperty("chapterPrepared"),
                "failed or cancelled entry must restore the original player, controllers, coordinates and scope");
        } else {
            expect_true(game->getMap() == destination && destination->getPlayer() == player,
                        "successful entry must retain the atomically installed destination identity");
        }
    }
    game->getContext()->shutdown();
}

void testAsyncGameStartOwnsSuspendedEntryAndRollsBackCancellation() {
    enum class Finish { MalformedMap, ReentrantTile, Complete, Cancel, ReleaseGame };
    auto loop = vstd::event_loop<>::instance();
    for (auto finish :
         {Finish::MalformedMap, Finish::ReentrantTile, Finish::Complete, Finish::Cancel, Finish::ReleaseGame}) {
        auto game = nativeTestProfile().run("CGameLoader::loadGame", [] { return CGameLoader::loadGame(); });
        CGameLoader::startGameWithPlayer(game, "test", "Warrior");
        auto source = game->getMap();
        auto sourcePlayer = source->getPlayer();
        const auto sourceCoords = sourcePlayer->getCoords();
        const auto sourceScope = game->getResourcesProvider()->getActiveScope();
        auto state = std::make_shared<AsyncStartState>();
        game->getObjectHandler()->registerType("unitSuspendedStartPlayer", [state] {
            auto player = std::make_shared<SuspendedStartPlayer>(state);
            player->setBaseStats(std::make_shared<CStats>());
            player->setLevelStats(std::make_shared<CStats>());
            player->getBaseStats()->setMainStat("strength");
            player->getBaseStats()->setStamina(10);
            player->setHp(10);
            return player;
        });
        std::unique_ptr<AsyncStartMapFixture> fixture;
        if (finish == Finish::MalformedMap || finish == Finish::ReentrantTile) {
            fixture = std::make_unique<AsyncStartMapFixture>(finish == Finish::MalformedMap);
        }
        auto replacement = std::make_shared<CMap>();
        replacement->setGame(game);
        int tileCreations = 0;
        if (finish == Finish::ReentrantTile) {
            game->getObjectHandler()->registerType(
                "unitReentrantStartTile", [weakGame = std::weak_ptr<CGame>(game), replacement, &tileCreations] {
                    ++tileCreations;
                    auto owner = weakGame.lock();
                    owner->setMap(replacement);
                    owner->getContext()->advanceTransitionGeneration();
                    auto tile = std::make_shared<CTile>();
                    tile->setCanStep(true);
                    return tile;
                });
        }
        bool queued = false;
        loop->invoke([&queued] { queued = true; });
        std::weak_ptr<CGame> lifetime = game;
        auto context = game->getContext();
        auto start = context->spawnTask(CGameLoader::startGameWithPlayerAsync(
            lifetime, fixture ? "unitAsyncStartFixture" : "test", "unitSuspendedStartPlayer"));
        expect_true(!queued && !start.finished(), "native game start must return without pumping queued work");
        for (int phase = 0; phase < 64 && state->entered == 0 && !start.finished(); ++phase) {
            loop->runReady();
        }
        if (finish == Finish::ReentrantTile) {
            bool cancelled = false;
            if (start.finished()) {
                try {
                    start.get();
                } catch (const vstd::task_cancelled &) {
                    cancelled = true;
                }
            }
            expect_true(cancelled && state->entered == 0 && tileCreations > 0 && game->getMap() == replacement &&
                            replacement->getPlayer() == nullptr && source->getPlayer() == sourcePlayer,
                        "a reentrant tile constructor must cancel stale native start without attaching or overwriting "
                        "its replacement");
            std::vector<bool> completed;
            CMapTransitionRequest request;
            request.targetMap = "unitAsyncStartFixture";
            request.onFinished = [&](bool success) { completed.push_back(success); };
            expect_true(game->requestMapTransition(std::move(request)), "the reentrant scene fixture must queue");
            for (int phase = 0; phase < 64 && completed.empty(); ++phase) {
                loop->runReady();
            }
            expect_true(completed == std::vector<bool>{false} && game->getMap() == replacement &&
                            replacement->getPlayer() == nullptr,
                        "a queued scene transition must also preserve the replacement installed by a tile constructor");
            context->shutdown();
            continue;
        }
        if (finish == Finish::MalformedMap) {
            bool failed = false;
            if (start.finished()) {
                try {
                    start.get();
                } catch (const std::exception &) {
                    failed = true;
                }
            }
            expect_true(failed && state->entered == 0 && game->getMap() == source &&
                            source->getPlayer() == sourcePlayer && sourcePlayer->getCoords() == sourceCoords &&
                            game->getResourcesProvider()->getActiveScope() == sourceScope,
                        "a TMX type error after map installation must restore the complete source before entry");
            std::vector<bool> completed;
            CMapTransitionRequest request;
            request.targetMap = "unitAsyncStartFixture";
            request.onFinished = [&](bool success) { completed.push_back(success); };
            expect_true(game->requestMapTransition(std::move(request)),
                        "the malformed destination transition must be accepted for loading");
            for (int phase = 0; phase < 64 && completed.empty(); ++phase) {
                loop->runReady();
            }
            expect_true(completed == std::vector<bool>{false} && game->getMap() == source &&
                            source->getPlayer() == sourcePlayer && sourcePlayer->getCoords() == sourceCoords &&
                            game->getResourcesProvider()->getActiveScope() == sourceScope,
                        "a queued scene transition must also roll back a partially initialized malformed destination");
            context->shutdown();
            continue;
        }
        auto destination = game->getMap();
        auto player = destination->getPlayer();
        expect_true(
            state->entered == 1 && !start.finished() && destination != source && player != sourcePlayer &&
                player->getCoords() == destination->getEntry() && source->getPlayer() == sourcePlayer,
            "native start must install a fresh player then await its entry without mutating the source registry");
        if (finish == Finish::ReleaseGame) {
            std::cout << "[map-lifetime] start beforeReset owners=" << game.use_count()
                      << " active=" << context->isActive() << std::endl;
            game.reset();
            std::cout << "[map-lifetime] start afterReset owners=" << lifetime.use_count()
                      << " active=" << context->isActive() << " finished=" << start.finished() << std::endl;
            expect_true(lifetime.expired() && !context->isActive(),
                        "a suspended new-adventure task must not retain its game or prevent teardown");
        } else if (finish == Finish::Cancel) {
            start.requestStop();
        } else {
            state->ready = true;
        }
        for (int phase = 0; phase < 64 && !start.finished(); ++phase) {
            loop->runReady();
        }
        bool cancelled = false;
        if (start.finished()) {
            try {
                start.get();
            } catch (const vstd::task_cancelled &) {
                cancelled = true;
            }
        }
        expect_true(start.finished() && cancelled == (finish != Finish::Complete) && !player->getPendingMoveOrigin(),
                    "native start completion/cancellation must drain its entry frame and movement state");
        if (finish == Finish::Cancel) {
            expect_true(game->getMap() == source && source->getPlayer() == sourcePlayer &&
                            sourcePlayer->getCoords() == sourceCoords && destination->getPlayer() == nullptr &&
                            game->getResourcesProvider()->getActiveScope() == sourceScope,
                        "cancelled new-adventure entry must restore the source map, player and resource scope");
        } else if (finish == Finish::Complete) {
            expect_true(game->getMap() == destination && destination->getPlayer() == player,
                        "successful native start must retain the installed destination player");
        }
        context->shutdown();
    }
}

class RandomEncounterStepProbe : public CTile {
  public:
    int steps = 0;
    std::function<void()> hook;

    void onStep(std::shared_ptr<CCreature>) override {
        ++steps;
        if (hook) {
            hook();
        }
    }
};

void testAsyncRandomEncountersStopBeforeAnotherStaleRoomOrRngDraw() {
    struct RandomOwner {
        std::mt19937_64 saved = vstd::rng();
        ~RandomOwner() { vstd::rng() = saved; }
    } randomOwner;
    auto game = nativeTestProfile().run("CGameLoader::loadGame", [] { return CGameLoader::loadGame(); });
    CGameLoader::startGameWithPlayer(game, "test", "Warrior");
    auto activeMap = game->getMap();
    auto map = std::make_shared<CMap>();
    map->setGame(game);
    auto first = std::make_shared<RandomEncounterStepProbe>();
    first->setCanStep(true);
    map->addTile(first, 11, 11, 0);
    auto second = std::make_shared<RandomEncounterStepProbe>();
    second->setCanStep(true);
    map->addTile(second, 21, 21, 0);
    std::mt19937_64 afterFirst;
    first->hook = [&] {
        afterFirst = vstd::rng();
        game->getContext()->advanceTransitionGeneration();
    };
    rdg::Room firstRoom;
    firstRoom.row = firstRoom.col = 10;
    firstRoom.width = firstRoom.height = 2;
    rdg::Room secondRoom;
    secondRoom.row = secondRoom.col = 20;
    secondRoom.width = secondRoom.height = 2;
    vstd::rng().seed(100);
    auto generation =
        game->getContext()->spawnTask(CRandomMapGeneratorTestAccess::generate(game, map, {firstRoom, secondRoom}));
    for (int phase = 0; phase < 64 && !generation.finished(); ++phase) {
        vstd::event_loop<>::instance()->runReady();
    }
    bool cancelled = false;
    if (generation.finished()) {
        try {
            generation.get();
        } catch (const vstd::task_cancelled &) {
            cancelled = true;
        }
    }
    expect_true(
        generation.finished() && cancelled && first->steps == 1 && second->steps == 0 &&
            map->getObjectsAtCoords(Coords(21, 21, 0)).empty() && vstd::rng() == afterFirst &&
            game->getMap() == activeMap,
        "a generation change in one encounter must stop later rooms and RNG draws while retaining the active map");
    game->getContext()->shutdown();
}

void test_scene_manager_preparation_precedes_entry_and_restores_failed_attachment() {
    auto game = nativeTestProfile().run("CGameLoader::loadGame", [] { return CGameLoader::loadGame(); });
    CGameLoader::startGameWithPlayer(game, "test", "Warrior");
    auto source = game->getMap();
    auto player = source->getPlayer();
    const auto sourceCoords = player->getCoords();
    const auto sourceController = player->getController();
    const auto sourceScope = game->getResourcesProvider()->getActiveScope();
    auto destination = CMapLoader::loadNewMap(game, "ritual");
    auto probe = std::make_shared<PreparedPlayerEntryProbe>();
    probe->setName("preparedPlayerEntryProbe");
    probe->setGame(game);
    const auto target = first_adjacent_walkable(destination, destination->getEntry());
    probe->setPosX(target.x);
    probe->setPosY(target.y);
    probe->setPosZ(target.z);
    destination->addObject(probe);
    game->getContext()->getMapSessionStore()->put(destination);
    game->setMap(source);

    CMapTransitionRequest request;
    request.targetMap = "ritual";
    request.targetCoords = target;
    request.reuseLoadedMap = true;
    request.beforePlayerEntry = [&]() {
        expect_true(game->getMap() == source, "interactive preparation must see the complete source map");
        expect_true(game->getResourcesProvider()->getActiveScope() == sourceScope,
                    "interactive preparation must retain source resources");
        player->setBoolProperty("chapterPrepared", true);
    };
    std::vector<bool> completions;
    request.onFinished = [&](bool success) {
        completions.push_back(success);
        if (!success) {
            expect_true(game->getMap() == source, "failure completion must observe the restored source map");
            player->setBoolProperty("chapterPrepared", false);
        }
    };
    const auto sessions = game->getContext()->getMapSessionStore();
    const auto previous = std::make_shared<CMap>();
    previous->setMapName("test");
    sessions->put(previous, "departure");
    const Coords previousCoords(7, 8, 0);
    sessions->setReturnCoords("test", "departure", previousCoords);
    request.retainSourceMap = true;
    request.returnAnchor = "departure";
    probe->failEntry = true;
    expect_true(game->requestMapTransition(request), "prepared transition should be queued");
    pump_event_loop_iterations();
    expect_true(completions == std::vector<bool>{false}, "failed attachment must complete exactly once with false");
    expect_true(probe->observedPreparation, "destination entry must observe prepared campaign state");
    expect_true(game->getMap() == source && source->getPlayer() == player,
                "failed destination entry must restore the same source/player");
    expect_true(player->getMap() == source && player->getCoords() == sourceCoords,
                "failed destination entry must restore player ownership and coordinates");
    expect_true(player->getController() == sourceController, "failed attachment must restore the source controller");
    expect_true(destination->getPlayer() == nullptr, "failed destination must release the carried player");
    expect_true(game->getResourcesProvider()->getActiveScope() == sourceScope,
                "failed entry must restore the previous resource scope");
    expect_true(!game->getSceneManager()->isTransitionPending(), "failed attachment must release the transition slot");
    expect_true(sessions->get("test", "departure") == previous &&
                    sessions->getReturnCoords("test", "departure") == previousCoords,
                "failed entry must not replace the previous cached session or its return location");

    probe->failEntry = false;
    expect_true(game->requestMapTransition(request), "failed prepared transition must be retryable");
    pump_event_loop_iterations();
    expect_true(completions == std::vector<bool>({false, true}), "retry must complete once with true");
    expect_true(game->getMap() == destination && destination->getPlayer() == player,
                "successful retry must transfer the same prepared player");
    expect_true(sessions->get("test", "departure") == source &&
                    sessions->getReturnCoords("test", "departure") == sourceCoords,
                "a successful retry must retain the actual source and its pre-transfer location");
    expect_true(game->getResourcesProvider()->getActiveScope() == "ritual",
                "reusing a retained map must activate its scoped resources");
}

void test_scene_manager_prepared_request_rejection_failure_and_cancellation() {
    auto game = nativeTestProfile().run("CGameLoader::loadGame", [] { return CGameLoader::loadGame(); });
    CGameLoader::startGameWithPlayer(game, "test", "Warrior");
    auto source = game->getMap();
    const auto sourceScope = game->getResourcesProvider()->getActiveScope();
    int preparations = 0;
    std::vector<bool> completions;
    CMapTransitionRequest request;
    request.targetMap = "missingPreparedTransitionMap";
    request.beforePlayerEntry = [&]() { preparations++; };
    request.onFinished = [&](bool success) { completions.push_back(success); };
    expect_true(game->requestMapTransition(request), "a destination load attempt should be queued");
    expect_true(!game->requestMapTransition(request), "a duplicate prepared request must be rejected");
    expect_true(completions == std::vector<bool>{false}, "rejection must complete immediately with false");
    pump_event_loop_iterations();
    expect_true(preparations == 0, "a missing destination must not consume campaign carryover");
    expect_true(completions == std::vector<bool>({false, false}), "load failure must deliver false once");
    expect_true(game->getMap() == source, "load failure must preserve the source map");
    expect_true(game->getResourcesProvider()->getActiveScope() == sourceScope,
                "load failure must preserve source resource scope");

    request.targetMap = "ritual";
    expect_true(game->requestMapTransition(request), "retry after load failure must be accepted");
    game->getContext()->advanceTransitionGeneration();
    pump_event_loop_iterations();
    expect_true(preparations == 0, "cancelled work must not invoke preparation");
    expect_true(completions == std::vector<bool>({false, false, false}), "cancellation must deliver false once");
    expect_true(!game->getSceneManager()->isTransitionPending(), "cancelled work must release its transition slot");
}

void test_scene_manager_destination_entry_shutdown_cancels_commit() {
    for (const bool carryTurn : {true, false}) {
        auto game = nativeTestProfile().run("CGameLoader::loadGame", [] { return CGameLoader::loadGame(); });
        CGameLoader::startGameWithPlayer(game, "test", "Warrior");
        auto source = game->getMap();
        auto player = source->getPlayer();
        auto context = game->getContext();
        auto destination = CMapLoader::loadNewMap(game, "ritual");
        auto probe = std::make_shared<PreparedPlayerEntryProbe>();
        probe->setName("shutdownPlayerEntryProbe");
        probe->setGame(game);
        probe->closeSessionOnEntry = true;
        const auto target = first_adjacent_walkable(destination, destination->getEntry());
        probe->setPosX(target.x);
        probe->setPosY(target.y);
        probe->setPosZ(target.z);
        destination->addObject(probe);
        context->getMapSessionStore()->put(destination);
        game->setMap(source);

        CMapTransitionRequest request;
        request.targetMap = "ritual";
        request.targetCoords = target;
        request.reuseLoadedMap = true;
        request.carryTurn = carryTurn;
        request.beforePlayerEntry = [&]() { player->setBoolProperty("chapterPrepared", true); };
        std::vector<bool> completions;
        request.onFinished = [&](bool success) { completions.push_back(success); };
        expect_true(game->requestMapTransition(request), "shutdown-on-entry transition should be queued");
        pump_event_loop_iterations();

        expect_true(probe->observedPreparation, "shutdown must occur during the prepared destination entry");
        expect_true(completions == std::vector<bool>{false}, "entry shutdown must complete exactly once with false");
        expect_true(!context->isActive() && game->getMap() == nullptr,
                    "entry shutdown must leave the session closed without resurrecting a source map");
        expect_true(destination->getPlayer() == nullptr, "entry shutdown must detach the carried destination player");
        expect_true(!game->getSceneManager()->isTransitionPending(), "entry shutdown must release the transition slot");
    }
}

void test_map_move_blocks_new_turn_while_transition_pending() {
    auto game = nativeTestProfile().run("CGameLoader::loadGame", [] { return CGameLoader::loadGame(); });
    CGameLoader::startGameWithPlayer(game, "test", "Warrior");
    auto map = game->getMap();

    auto controller = std::make_shared<TurnCountingController>();
    auto creature = test_creature(game, "transitionPendingWalker", ZERO, controller);
    map->addObject(creature);

    expect_true(game->getSceneManager()->requestMapChange(game, "ritual"),
                "requesting a map change should be accepted while the scene manager is idle");
    expect_true(game->getSceneManager()->isTransitionPending(),
                "the scene manager should report a pending transition after the request");

    const int turn_before = map->getTurn();
    map->move();

    expect_true(controller->controlCalls == 0, "no controller cycle should start while a transition is pending");
    expect_true(map->getTurn() == turn_before, "the old map should not advance a turn while a transition is pending");
}

void test_map_add_object_fills_hp_and_mana_from_composed_stats() {
    // At spawn, heal(0) and addMana(0) use seven times the composed stamina and main stat respectively.
    auto game = std::make_shared<CGame>();
    auto map = std::make_shared<CMap>();
    game->setMap(map);
    map->setGame(game);

    auto stats = std::make_shared<CStats>();
    stats->setMainStat("intelligence");
    stats->setStamina(6);      // hpMax = 6 * 7 = 42
    stats->setIntelligence(4); // manaMax = 4 * 7 = 28

    auto creature = std::make_shared<CCreature>();
    creature->setName("composedSpawn");
    creature->setGame(game);
    creature->setBaseStats(stats);
    // Spawned with empty runtime pools; addObject should fill them from composed stats.
    creature->setHp(0);
    creature->setMana(0);

    expect_true(creature->getLevel() == 0, "fixture creature should spawn at level 0");
    expect_true(creature->getHpMax() == 42, "composed hpMax should derive from composed stamina * 7");
    expect_true(creature->getManaMax() == 28, "composed manaMax should derive from composed main-stat value * 7");

    map->addObject(creature);

    expect_true(creature->getHp() == creature->getHpMax(),
                "addObject should fill a fresh creature's HP to the composed maximum");
    expect_true(creature->getHp() == 42, "addObject HP fill should use the composed stamina-derived maximum");
    expect_true(creature->getMana() == creature->getManaMax(),
                "addObject should fill a fresh creature's mana to the composed maximum");
    expect_true(creature->getMana() == 28, "addObject mana fill should use the composed main-stat-derived maximum");
}

void test_set_base_stats_preserves_current_hp_and_mana() {
    // Assigning the composed stat source (setBaseStats) must not silently refill or
    // reduce the creature's current HP/mana outside the explicit heal/addMana paths,
    // even when the new stats change the derived maxima.
    auto game = std::make_shared<CGame>();
    auto map = std::make_shared<CMap>();
    game->setMap(map);
    map->setGame(game);

    auto stats = std::make_shared<CStats>();
    stats->setMainStat("intelligence");
    stats->setStamina(10);      // hpMax = 70
    stats->setIntelligence(10); // manaMax = 70

    auto creature = std::make_shared<CCreature>();
    creature->setName("statReassignTarget");
    creature->setGame(game);
    creature->setBaseStats(stats);
    map->addObject(creature);

    // Spend some HP/mana so current values sit below the maxima.
    creature->setHp(25);
    creature->setMana(15);
    expect_true(creature->getHp() == 25, "fixture HP should be reduced below maximum before stat reassignment");
    expect_true(creature->getMana() == 15, "fixture mana should be reduced below maximum before stat reassignment");

    // Reassigning a higher-stat block raises the maxima but must not refill current pools.
    auto higherStats = std::make_shared<CStats>();
    higherStats->setMainStat("intelligence");
    higherStats->setStamina(20);      // hpMax = 140
    higherStats->setIntelligence(20); // manaMax = 140
    creature->setBaseStats(higherStats);

    expect_true(creature->getHpMax() == 140, "setBaseStats should raise hpMax through composed stamina");
    expect_true(creature->getManaMax() == 140, "setBaseStats should raise manaMax through composed main stat");
    expect_true(creature->getHp() == 25, "setBaseStats should not refill current HP when the maximum increases");
    expect_true(creature->getMana() == 15, "setBaseStats should not refill current mana when the maximum increases");

    // Reassigning a lower-stat block shrinks the maxima below current pools, but
    // setBaseStats must not clamp current HP/mana outside heal/addMana paths.
    auto lowerStats = std::make_shared<CStats>();
    lowerStats->setMainStat("intelligence");
    lowerStats->setStamina(2);      // hpMax = 14
    lowerStats->setIntelligence(1); // manaMax = 7
    creature->setBaseStats(lowerStats);

    expect_true(creature->getHpMax() == 14, "setBaseStats should lower hpMax through composed stamina");
    expect_true(creature->getManaMax() == 7, "setBaseStats should lower manaMax through composed main stat");
    expect_true(creature->getHp() == 25, "setBaseStats should not reduce current HP when the maximum drops below it");
    expect_true(creature->getMana() == 15,
                "setBaseStats should not reduce current mana when the maximum drops below it");
}

void test_post_combat_player_victory_returns_to_origin() {
    auto game = nativeTestProfile().run("CGameLoader::loadGame", [] { return CGameLoader::loadGame(); });
    CGameLoader::startGameWithPlayer(game, "test", "Warrior");
    auto map = game->getMap();
    auto player = map->getPlayer();

    Coords origin = ZERO;
    Coords delta = ZERO;
    expect_true(find_walkable_step(map, origin, delta), "post-combat victory fixture should find a walkable step");
    const Coords hostile_cell = map->normalizeCoords(origin + delta);

    player->relocateWithoutMoveHooks(origin);
    player->setFightController(std::make_shared<PostCombatKillingFightController>());
    auto hostile = add_post_combat_hostile(game, "postCombatVictoryFoe", hostile_cell);

    player->move(delta.x, delta.y, delta.z);

    expect_true(map->normalizeCoords(player->getCoords()) == origin,
                "winning a step-into fight should return the player to the pre-step origin");
    expect_true(map->normalizeCoords(player->getCoords()) != hostile_cell,
                "victorious player should never remain inside the hostile cell");
    expect_true(!hostile->isAlive(), "the defeated opponent should be removed from the encounter");
    expect_true(!player->getPendingMoveOrigin().has_value(),
                "afterMove should clear the pending move origin once the encounter is resolved");
}

void test_post_combat_player_defeat_skips_further_movement() {
    auto game = nativeTestProfile().run("CGameLoader::loadGame", [] { return CGameLoader::loadGame(); });
    CGameLoader::startGameWithPlayer(game, "test", "Warrior");
    auto map = game->getMap();
    auto player = map->getPlayer();

    Coords origin = ZERO;
    Coords delta = ZERO;
    expect_true(find_walkable_step(map, origin, delta), "post-combat defeat fixture should find a walkable step");
    const Coords hostile_cell = map->normalizeCoords(origin + delta);

    player->relocateWithoutMoveHooks(origin);
    player->setFightController(std::make_shared<PostCombatSelfDefeatFightController>());
    add_post_combat_hostile(game, "postCombatDefeatFoe", hostile_cell);

    player->move(delta.x, delta.y, delta.z);
    pump_event_loop_iterations();

    // The defeated player is removed and then respawned at the map entry by the player
    // onDestroy trigger, so the post-combat policy must skip its own movement work.
    expect_true(map->normalizeCoords(player->getCoords()) != hostile_cell,
                "a defeated attacker must never be left standing inside the hostile cell");
    expect_true(map->normalizeCoords(player->getCoords()) == map->normalizeCoords(map->getEntry()),
                "a defeated player should respawn at the map entry rather than the hostile cell");
    expect_true(!player->getPendingMoveOrigin().has_value(),
                "afterMove should clear the pending move origin even when the attacker is defeated");
}

// Captures every numeric CStats field (src/core/CStats.h:26-40) plus the main-stat label into a
// deterministic, order-stable vector so two effective-stat snapshots can be compared element by
// element. Uses the concrete CStats getters directly so the snapshot needs no reflection plumbing.
std::vector<int> capture_player_effective_stats(const std::shared_ptr<CStats> &stats) {
    return {stats->getStrength(),    stats->getAgility(),      stats->getStamina(),       stats->getIntelligence(),
            stats->getArmor(),       stats->getBlock(),        stats->getDmgMin(),        stats->getDmgMax(),
            stats->getAttack(),      stats->getHit(),          stats->getCrit(),          stats->getFireResist(),
            stats->getFrostResist(), stats->getNormalResist(), stats->getThunderResist(), stats->getShadowResist(),
            stats->getDamage()};
}

// EPIC_03/STORY_04/SUBSTORY_02: preserve archetypes through defeat recovery.
//
// "Recovery" in this codebase is the player onDestroy restart trigger registered in
// CMap::registerPlayerTriggers (src/core/CMap.cpp:986-1008): when a defeated player is removed
// from the map (CMap::removeObject fires onDestroy, src/core/CMap.cpp:481), the trigger re-adds the
// SAME _player instance, relocates it to the entry, and sets HP to 1 -- it deliberately does not
// construct a new player or assign fallback archetypes. Because the live instance persists, its
// archetype reference fields (race/creatureClass), its serialized class/race IDs, and its
// effective stats must come back identical after the defeat->recovery cycle. This is a
// characterization test of that contract (no production change).
void test_post_combat_defeat_recovery_preserves_player_archetypes() {
    auto game = nativeTestProfile().run("CGameLoader::loadGame", [] { return CGameLoader::loadGame(); });
    CGameLoader::startGameWithPlayer(game, "test", "Warrior");
    auto map = game->getMap();
    auto player = map->getPlayer();

    // Attach concrete archetype definition references and pin identity IDs to the live player, the
    // same way the map-transition archetype test stages composition on a loaded player.
    auto race = std::make_shared<CCreatureRace>();
    race->setCreatureType("humanoid");
    auto klass = std::make_shared<CCreatureClass>();
    klass->setMainStat("strength");
    player->setRace(race);
    player->setCreatureClass(klass);
    player->setRaceId("preserve-defeat-race");
    player->setPlayerClassId("preserve-defeat-class");

    expect_true(player->usesArchetypeComposition(),
                "a player carrying race/creatureClass should use archetype composition before defeat");

    const std::string race_id_before = player->getRaceId();
    const std::string class_id_before = player->getPlayerClassId();
    const auto stats_before = capture_player_effective_stats(player->getStats());
    const int main_value_before = player->getStats()->getMainValue();
    expect_true(!stats_before.empty(), "effective stats snapshot should capture at least one numeric stat");

    Coords origin = ZERO;
    Coords delta = ZERO;
    expect_true(find_walkable_step(map, origin, delta),
                "defeat-recovery archetype fixture should find a walkable step");
    const Coords hostile_cell = map->normalizeCoords(origin + delta);

    player->relocateWithoutMoveHooks(origin);
    player->setFightController(std::make_shared<PostCombatSelfDefeatFightController>());
    add_post_combat_hostile(game, "postCombatArchetypeFoe", hostile_cell);

    // Drive the defeat, then pump the event loop so the onDestroy restart trigger recovers the player.
    player->move(delta.x, delta.y, delta.z);
    pump_event_loop_iterations();

    // Recovery must keep the exact same live player instance on the map.
    expect_true(map->getPlayer() == player,
                "defeat recovery should keep the same player instance, not construct a replacement");
    expect_true(player->isAlive(), "the recovered player should be alive again");
    expect_true(map->normalizeCoords(player->getCoords()) == map->normalizeCoords(map->getEntry()),
                "the recovered player should respawn at the map entry");

    // Archetype reference fields preserved exactly (same pointers, not fallbacks).
    expect_true(player->getRace() == race, "defeat recovery must preserve the player's race reference exactly");
    expect_true(player->getCreatureClass() == klass,
                "defeat recovery must preserve the player's creatureClass reference exactly");
    expect_true(player->usesArchetypeComposition(), "the recovered player should still use archetype composition");

    // Class/race identity IDs unchanged.
    expect_true(player->getRaceId() == race_id_before && player->getRaceId() == "preserve-defeat-race",
                "defeat recovery must preserve the player's race ID exactly");
    expect_true(player->getPlayerClassId() == class_id_before && player->getPlayerClassId() == "preserve-defeat-class",
                "defeat recovery must preserve the player's class ID exactly");

    // Effective stats unchanged across the defeat->recovery cycle.
    const auto stats_after = capture_player_effective_stats(player->getStats());
    expect_true(stats_after == stats_before, "defeat recovery must preserve every effective stat value exactly");
    expect_true(player->getStats()->getMainValue() == main_value_before,
                "defeat recovery must preserve the player's effective main stat value exactly");
}

void test_post_combat_player_cancellation_returns_to_origin() {
    auto game = nativeTestProfile().run("CGameLoader::loadGame", [] { return CGameLoader::loadGame(); });
    CGameLoader::startGameWithPlayer(game, "test", "Warrior");
    auto map = game->getMap();
    auto player = map->getPlayer();

    Coords origin = ZERO;
    Coords delta = ZERO;
    expect_true(find_walkable_step(map, origin, delta), "post-combat cancellation fixture should find a walkable step");
    const Coords hostile_cell = map->normalizeCoords(origin + delta);

    player->relocateWithoutMoveHooks(origin);
    player->setFightController(std::make_shared<PostCombatCancellingFightController>());
    auto hostile = add_post_combat_hostile(game, "postCombatCancelFoe", hostile_cell);

    player->move(delta.x, delta.y, delta.z);

    expect_true(map->normalizeCoords(player->getCoords()) == origin,
                "cancelling a step-into fight should return the player to the pre-step origin");
    expect_true(map->normalizeCoords(player->getCoords()) != hostile_cell,
                "a cancelled or stalled encounter must never leave the player inside the hostile cell");
    expect_true(player->isAlive() && hostile->isAlive(), "a cancelled encounter should leave both combatants alive");
    expect_true(!player->getPendingMoveOrigin().has_value(),
                "afterMove should clear the pending move origin after a cancelled encounter");
}

void test_post_combat_player_multi_opponent_cell_returns_to_origin() {
    auto game = nativeTestProfile().run("CGameLoader::loadGame", [] { return CGameLoader::loadGame(); });
    CGameLoader::startGameWithPlayer(game, "test", "Warrior");
    auto map = game->getMap();
    auto player = map->getPlayer();

    Coords origin = ZERO;
    Coords delta = ZERO;
    expect_true(find_walkable_step(map, origin, delta),
                "post-combat multi-opponent fixture should find a walkable step");
    const Coords hostile_cell = map->normalizeCoords(origin + delta);

    player->relocateWithoutMoveHooks(origin);
    player->setFightController(std::make_shared<PostCombatKillingFightController>());
    auto first = add_post_combat_hostile(game, "postCombatMultiFoeA", hostile_cell);
    auto second = add_post_combat_hostile(game, "postCombatMultiFoeB", hostile_cell);

    player->move(delta.x, delta.y, delta.z);

    expect_true(map->normalizeCoords(player->getCoords()) == origin,
                "clearing a multi-opponent cell should still return the player to the pre-step origin");
    expect_true(map->normalizeCoords(player->getCoords()) != hostile_cell,
                "the player must not remain in a cleared multi-opponent cell");
    expect_true(!first->isAlive() && !second->isAlive(),
                "every opponent sharing the hostile cell should be defeated before the move resolves");
    expect_true(!player->getPendingMoveOrigin().has_value(),
                "afterMove should clear the pending move origin after a multi-opponent encounter");
}

void test_post_combat_victory_keeps_object_cache_at_origin_not_hostile_cell() {
    auto game = nativeTestProfile().run("CGameLoader::loadGame", [] { return CGameLoader::loadGame(); });
    CGameLoader::startGameWithPlayer(game, "test", "Warrior");
    auto map = game->getMap();
    auto player = map->getPlayer();

    Coords origin = ZERO;
    Coords delta = ZERO;
    expect_true(find_walkable_step(map, origin, delta),
                "post-combat victory cache fixture should find a walkable step");
    const Coords hostile_cell = map->normalizeCoords(origin + delta);

    player->relocateWithoutMoveHooks(origin);
    player->setFightController(std::make_shared<PostCombatKillingFightController>());
    auto hostile = add_post_combat_hostile(game, "postCombatVictoryCacheFoe", hostile_cell);

    player->move(delta.x, delta.y, delta.z);

    // The coordinate cache must follow the committed final position atomically: the victorious
    // player is indexed back at its origin and is never left registered in the contested cell, and
    // the defeated opponent is purged from that cell.
    expect_true(map->getObjectsAtCoords(origin).contains(player),
                "the victorious player should be indexed at its origin in the coordinate cache");
    expect_true(!map->getObjectsAtCoords(hostile_cell).contains(player),
                "the victorious player must not remain indexed in the hostile cell");
    expect_true(!map->getObjectsAtCoords(hostile_cell).contains(hostile),
                "the defeated opponent should be removed from the hostile-cell cache");
    expect_true(map->getObjectByName(player->getName()) == player,
                "the player should still resolve by name after returning to its origin");
}

void test_post_combat_cancellation_keeps_object_cache_at_origin_with_foe_present() {
    auto game = nativeTestProfile().run("CGameLoader::loadGame", [] { return CGameLoader::loadGame(); });
    CGameLoader::startGameWithPlayer(game, "test", "Warrior");
    auto map = game->getMap();
    auto player = map->getPlayer();

    Coords origin = ZERO;
    Coords delta = ZERO;
    expect_true(find_walkable_step(map, origin, delta),
                "post-combat cancellation cache fixture should find a walkable step");
    const Coords hostile_cell = map->normalizeCoords(origin + delta);

    player->relocateWithoutMoveHooks(origin);
    player->setFightController(std::make_shared<PostCombatCancellingFightController>());
    auto hostile = add_post_combat_hostile(game, "postCombatCancelCacheFoe", hostile_cell);

    player->move(delta.x, delta.y, delta.z);

    // A cancelled/stalled encounter restores the origin without disturbing the survived opponent:
    // the player is indexed at its origin, never in the contested cell, and the still-living foe
    // remains indexed in that cell.
    expect_true(map->getObjectsAtCoords(origin).contains(player),
                "a cancelled-encounter player should be indexed at its origin in the coordinate cache");
    expect_true(!map->getObjectsAtCoords(hostile_cell).contains(player),
                "a cancelled-encounter player must not remain indexed in the hostile cell");
    expect_true(map->getObjectsAtCoords(hostile_cell).contains(hostile),
                "the surviving opponent should stay indexed in its cell after a cancelled encounter");
    expect_true(player->isAlive() && hostile->isAlive(),
                "a cancelled encounter should leave both combatants alive and correctly indexed");
}

// Drives a full map move cycle for a player whose CPlayerController path steps directly into a
// hostile cell. After the encounter resolves the post-combat policy returns the player to its
// pre-step origin and the commit loop must interrupt the path controller, so a subsequent move
// cycle does not automatically retarget the same enemy cell.
void test_post_combat_player_path_stops_after_encounter() {
    auto game = nativeTestProfile().run("CGameLoader::loadGame", [] { return CGameLoader::loadGame(); });
    CGameLoader::startGameWithPlayer(game, "test", "Warrior");
    auto map = game->getMap();
    auto player = map->getPlayer();

    Coords origin = ZERO;
    Coords delta = ZERO;
    expect_true(find_walkable_step(map, origin, delta), "post-combat path-stop fixture should find a walkable step");
    const Coords hostile_cell = map->normalizeCoords(origin + delta);

    player->relocateWithoutMoveHooks(origin);
    player->setFightController(std::make_shared<PostCombatKillingFightController>());
    auto hostile = add_post_combat_hostile(game, "postCombatPathStopFoe", hostile_cell);

    auto controller = std::dynamic_pointer_cast<CPlayerController>(player->getController());
    expect_true(controller != nullptr, "the loaded player should be driven by a CPlayerController");
    controller->setTarget(player, hostile_cell);
    expect_true(!controller->isCompleted(player),
                "pathing into the hostile cell should leave the controller with a pending path");

    map->move();

    expect_true(map->normalizeCoords(player->getCoords()) == origin,
                "a player path that hits combat should leave the player at the pre-step origin");
    expect_true(map->normalizeCoords(player->getCoords()) != hostile_cell,
                "a player path that hits combat must not leave the player inside the hostile cell");
    expect_true(!hostile->isAlive(), "the path-stop encounter should resolve the hostile occupant");
    expect_true(controller->isCompleted(player),
                "the encounter should interrupt the path controller so no pending path remains");

    // A second movement cycle must not automatically step the player back into the enemy cell
    // from the now-cleared path.
    map->move();

    expect_true(map->normalizeCoords(player->getCoords()) == origin,
                "an interrupted path must not auto-retry stepping into the resolved enemy cell");
    expect_true(map->normalizeCoords(player->getCoords()) != hostile_cell,
                "the player must not re-enter the hostile cell after the path is interrupted");
}

void pick_isolated_step(const std::shared_ptr<CMap> &map, Coords &origin, Coords &hostileCell) {
    origin = map->normalizeCoords(Coords(100, 100, 0));
    hostileCell = map->normalizeCoords(origin + EAST);
    expect_true(origin != hostileCell, "isolated-step fixture should resolve two distinct cells");
    expect_true(map->canStep(origin), "isolated-step origin should be walkable");
    expect_true(map->canStep(hostileCell), "isolated-step destination should be walkable");
    expect_true(map->getObjectsAtCoords(origin).empty(),
                "isolated-step origin should start free of cached map objects");
    expect_true(map->getObjectsAtCoords(hostileCell).empty(),
                "isolated-step destination should start free of cached map objects");
}

void test_post_combat_player_suppresses_destination_visit_events() {
    auto game = nativeTestProfile().run("CGameLoader::loadGame", [] { return CGameLoader::loadGame(); });
    CGameLoader::startGameWithPlayer(game, "test", "Warrior");
    auto map = game->getMap();
    auto player = map->getPlayer();

    Coords origin = ZERO;
    Coords hostile_cell = ZERO;
    pick_isolated_step(map, origin, hostile_cell);
    const Coords delta = map->getShortestDelta(origin, hostile_cell);

    player->relocateWithoutMoveHooks(origin);
    player->setFightController(std::make_shared<PostCombatKillingFightController>());

    // An onLeave probe sits on the origin square the player vacates and an onEnter probe sits on
    // the contested destination alongside the hostile that drives the fight. The isolated cells
    // guarantee these probes are the only non-creature visitables involved.
    auto originProbe = add_visit_event_probe(game, "postCombatLeaveProbe", origin);
    auto destinationProbe = add_visit_event_probe(game, "postCombatEnterProbe", hostile_cell);
    add_post_combat_hostile(game, "postCombatEventFoe", hostile_cell);

    player->move(delta.x, delta.y, delta.z);

    // The move begins, so beforeMove fires onLeave exactly once at the origin (no duplicates) with
    // the moving player as the cause.
    expect_true((originProbe->leaveCauses == std::vector<std::string>{player->getName()}),
                "beforeMove should fire onLeave exactly once at the vacated origin cell");

    // Because the player resolves the encounter by returning to the origin, the contested
    // destination's onEnter must never fire: a regression that committed the step and then ran the
    // destination visitables would record one (or duplicate) onEnter here.
    expect_true(destinationProbe->enterCauses.empty(),
                "winning a step-into fight must not fire onEnter at the contested destination");
    expect_true(destinationProbe->leaveCauses.empty(),
                "the contested destination probe should not observe a stray onLeave");

    // Returning to origin must not re-fire a destination-style onEnter on the origin probe either.
    expect_true(originProbe->enterCauses.empty(),
                "the non-hook return to origin must not dispatch a duplicate onEnter at the origin");
    expect_true(map->normalizeCoords(player->getCoords()) == origin,
                "the player should resolve the suppressed-event encounter back at the origin");
}

} // namespace

// Race-aware loader overloads ([EPIC_04][STORY_04][SUBSTORY_01]). The new four-argument loaders
// thread a raceId to the player; the legacy three-argument loaders are now thin wrappers that pass
// "no race override". Because no race content ships in the repo yet, the empty/absent-raceId path
// is the normal path and must behave identically to the legacy call and never crash.
void test_loader_race_overloads_preserve_default_and_attach_race() {
    // Legacy three-argument path: template's default race, no raceId override.
    auto legacy_game = nativeTestProfile().run("CGameLoader::loadGame", [] { return CGameLoader::loadGame(); });
    nativeTestProfile().run("CGameLoader::startGameWithPlayer",
                            [&] { CGameLoader::startGameWithPlayer(legacy_game, "test", "Warrior"); });
    auto legacy_player = legacy_game->getMap()->getPlayer();
    expect_true(legacy_player != nullptr, "legacy three-argument startGameWithPlayer should attach a player");
    const std::string default_race_id = legacy_player->getRaceId();
    expect_true(legacy_player->getRace() == nullptr,
                "legacy three-argument loader should not attach a CCreatureRace (no override)");

    // New four-argument path with an empty raceId must behave identically to the legacy path:
    // same default race id, no race object attached, no crash.
    auto empty_game = nativeTestProfile().run("CGameLoader::loadGame", [] { return CGameLoader::loadGame(); });
    nativeTestProfile().run("CGameLoader::startGameWithPlayer",
                            [&] { CGameLoader::startGameWithPlayer(empty_game, "test", "Warrior", std::string()); });
    auto empty_player = empty_game->getMap()->getPlayer();
    expect_true(empty_player != nullptr, "four-argument loader with empty raceId should attach a player");
    expect_true(empty_player->getRaceId() == default_race_id,
                "empty raceId override must preserve the template's default race id");
    expect_true(empty_player->getRace() == nullptr, "empty raceId override must not attach a CCreatureRace");

    // New four-argument path with an unknown raceId: the race is resolved and type-checked BEFORE
    // the active map is replaced. Because no such race content exists, the resolved CCreatureRace is
    // null, so the loader aborts without switching maps or attaching a partial player
    // ([EPIC_04][STORY_04][SUBSTORY_02]). Starting from a fresh game leaves no active map.
    auto race_game = nativeTestProfile().run("CGameLoader::loadGame", [] { return CGameLoader::loadGame(); });
    nativeTestProfile().run("CGameLoader::startGameWithPlayer", [&] {
        CGameLoader::startGameWithPlayer(race_game, "test", "Warrior", "nonexistent-race");
    });
    expect_true(race_game->getMap() == nullptr,
                "an unknown raceId must abort before replacing the active map (no partial player)");

    // The random-map four-argument overload with an empty raceId must also load without crashing.
    auto random_game = nativeTestProfile().run("CGameLoader::loadGame", [] { return CGameLoader::loadGame(); });
    nativeTestProfile().run("CGameLoader::startRandomGameWithPlayer",
                            [&] { CGameLoader::startRandomGameWithPlayer(random_game, "Warrior", std::string()); });
    auto random_player = random_game->getMap()->getPlayer();
    expect_true(random_player != nullptr,
                "four-argument startRandomGameWithPlayer with empty raceId should attach a player");
    expect_true(random_player->getRaceId() == default_race_id,
                "random-map empty raceId override must preserve the template's default race id");
}

// Validate race before replacing the active map ([EPIC_04][STORY_04][SUBSTORY_02]). A game is
// already running on a map; attempting to (re)start with an invalid non-empty raceId must leave the
// active map and its player completely unchanged -- no map switch, no partial player -- while a
// subsequent start with an empty raceId still succeeds.
void test_loader_invalid_race_leaves_active_map_unchanged() {
    auto game = nativeTestProfile().run("CGameLoader::loadGame", [] { return CGameLoader::loadGame(); });
    CGameLoader::startGameWithPlayer(game, "test", "Warrior");

    auto original_map = game->getMap();
    expect_true(original_map != nullptr, "the initial start should install an active map");
    auto original_player = original_map->getPlayer();
    expect_true(original_player != nullptr, "the initial start should attach a player");
    original_map->setTurn(41);

    // Attempt a start with an invalid (unknown, non-empty) raceId. The race cannot resolve to a
    // CCreatureRace, so creation must abort before the active map is replaced.
    CGameLoader::startGameWithPlayer(game, "ritual", "Warrior", "nonexistent-race");

    expect_true(game->getMap() == original_map, "an invalid raceId must not replace the active map");
    expect_true(game->getMap()->getMapName() == original_map->getMapName(),
                "the active map name must be unchanged after a rejected invalid-race start");
    expect_true(game->getMap()->getTurn() == 41,
                "the active map state (turn) must be preserved after a rejected invalid-race start");
    expect_true(original_map->getPlayer() == original_player,
                "the original player must remain attached after a rejected invalid-race start");
    expect_true(count_players_on_map(original_map) == 1,
                "no partial player may be attached after a rejected invalid-race start");

    // An empty raceId (no override) on the same running game still succeeds and switches maps.
    CGameLoader::startGameWithPlayer(game, "ritual", "Warrior", std::string());
    expect_true(game->getMap() != nullptr, "an empty raceId start should install a map");
    expect_true(game->getMap()->getMapName() == "ritual", "an empty raceId start should switch to the requested map");
    expect_true(game->getMap()->getPlayer() != nullptr, "an empty raceId start should attach a player");
}

void test_playtest_trace_objectref_distinguishes_creature_spawn_from_archetype_ids() {
    // An archetype creature: the concrete spawn/template id lives on the creature
    // itself, while the race/class ids come from the referenced archetype
    // definitions. objectRef must record all three distinctly.
    auto archetype_creature = std::make_shared<CCreature>();
    archetype_creature->setTypeId("goblinRaider");
    auto race = std::make_shared<CCreatureRace>();
    race->setTypeId("goblin");
    auto klass = std::make_shared<CCreatureClass>();
    klass->setTypeId("raider");
    archetype_creature->setRace(race);
    archetype_creature->setCreatureClass(klass);

    json archetype_ref = CPlaytestTrace::objectRef(archetype_creature);
    expect_true(archetype_ref.contains("typeId") && archetype_ref["typeId"].get<std::string>() == "goblinRaider",
                "archetype creature trace should keep the concrete spawn/template id in typeId");
    expect_true(archetype_ref.contains("id") && archetype_ref["id"].get<std::string>() == "goblinRaider",
                "archetype creature trace should keep the concrete spawn id in id");
    expect_true(archetype_ref.contains("raceId") && archetype_ref["raceId"].get<std::string>() == "goblin",
                "archetype creature trace should record the race archetype id separately");
    expect_true(archetype_ref.contains("classId") && archetype_ref["classId"].get<std::string>() == "raider",
                "archetype creature trace should record the class archetype id separately");
    expect_true(archetype_ref["raceId"].get<std::string>() != archetype_ref["typeId"].get<std::string>(),
                "archetype race id must be distinct from the concrete spawn id");
    expect_true(archetype_ref["classId"].get<std::string>() != archetype_ref["typeId"].get<std::string>(),
                "archetype class id must be distinct from the concrete spawn id");

    // A legacy (non-archetype) creature carries no race/class definition, so the
    // additive fields must stay present but empty for backward compatibility.
    auto legacy_creature = std::make_shared<CCreature>();
    legacy_creature->setTypeId("wildBoar");

    json legacy_ref = CPlaytestTrace::objectRef(legacy_creature);
    expect_true(legacy_ref.contains("typeId") && legacy_ref["typeId"].get<std::string>() == "wildBoar",
                "legacy creature trace should keep the concrete spawn/template id in typeId");
    expect_true(legacy_ref.contains("raceId") && legacy_ref["raceId"].get<std::string>().empty(),
                "legacy creature trace should leave the race id empty when no archetype is present");
    expect_true(legacy_ref.contains("classId") && legacy_ref["classId"].get<std::string>().empty(),
                "legacy creature trace should leave the class id empty when no archetype is present");
}

int main(int argc, char **argv) {
    const bool loaderOnly = argc == 2 && std::string(argv[1]) == "--loader-race-only";
    const bool withoutLoader = argc == 2 && std::string(argv[1]) == "--without-loader-race";
    if (argc != 1 && !loaderOnly && !withoutLoader) {
        std::cerr << "Expected no arguments, --loader-race-only or --without-loader-race\n";
        return 2;
    }
    pybind11::scoped_interpreter guard{};
    nativeTestProfile(loaderOnly ? "map-loader-race" : "map");

    if (!loaderOnly) {
        nativeTestProfile().run("testNewSessionClearsQuitLatch", testNewSessionClearsQuitLatch);
        nativeTestProfile().run("testMapMoveDiscardsReplacedControllerPlan", testMapMoveDiscardsReplacedControllerPlan);
        nativeTestProfile().run("testMapMoveSnapshotsActorsBeforeInlinePlans",
                                testMapMoveSnapshotsActorsBeforeInlinePlans);
        nativeTestProfile().run("testCancelledAsyncCombatRestoresPlayerOrigin",
                                testCancelledAsyncCombatRestoresPlayerOrigin);
    }
    if (!withoutLoader) {
        nativeTestProfile().run("test_loader_race_overloads_preserve_default_and_attach_race",
                                test_loader_race_overloads_preserve_default_and_attach_race);
        if (loaderOnly) {
            return finish_tests();
        }
    }
    nativeTestProfile().run("test_loader_invalid_race_leaves_active_map_unchanged",
                            test_loader_invalid_race_leaves_active_map_unchanged);
    nativeTestProfile().run("test_scene_manager_state_duplicate_and_player_transfer",
                            test_scene_manager_state_duplicate_and_player_transfer);
    nativeTestProfile().run("test_game_change_map_duplicate_requests_commit_once",
                            test_game_change_map_duplicate_requests_commit_once);
    nativeTestProfile().run("test_scene_manager_transition_generation_start_and_commit",
                            test_scene_manager_transition_generation_start_and_commit);
    nativeTestProfile().run("test_scene_manager_stale_transition_generation_clears_pending_state",
                            test_scene_manager_stale_transition_generation_clears_pending_state);
    nativeTestProfile().run("test_scene_manager_trace_rejections_and_completion",
                            test_scene_manager_trace_rejections_and_completion);
    nativeTestProfile().run("test_scene_manager_repeated_transitions_and_controller_usability",
                            test_scene_manager_repeated_transitions_and_controller_usability);
    nativeTestProfile().run("test_scene_manager_transition_preserves_player_archetypes",
                            test_scene_manager_transition_preserves_player_archetypes);
    nativeTestProfile().run("test_scene_manager_null_and_legacy_missing_target_behavior",
                            test_scene_manager_null_and_legacy_missing_target_behavior);
    nativeTestProfile().run("test_scene_manager_rejects_cross_game_requests",
                            test_scene_manager_rejects_cross_game_requests);
    nativeTestProfile().run("test_map_move_restores_moving_flag_when_controller_future_fails",
                            test_map_move_restores_moving_flag_when_controller_future_fails);
    nativeTestProfile().run("test_map_move_ignores_controller_future_after_transition_generation_changes",
                            test_map_move_ignores_controller_future_after_transition_generation_changes);
    nativeTestProfile().run("test_map_tiles_bounds_wrapping_and_object_cache",
                            test_map_tiles_bounds_wrapping_and_object_cache);
    nativeTestProfile().run("test_tile_movement_cost_deserialization", test_tile_movement_cost_deserialization);
    nativeTestProfile().run("testTerrainRotationVariationIsDeterministicAndMapScoped",
                            testTerrainRotationVariationIsDeterministicAndMapScoped);
    nativeTestProfile().run("testStaticTerrainNativeLookupSnapshotAndCanonicalOverlay",
                            testStaticTerrainNativeLookupSnapshotAndCanonicalOverlay);
    nativeTestProfile().run("testStaticTerrainStrictAdmissionAndLegacyMapCompatibility",
                            testStaticTerrainStrictAdmissionAndLegacyMapCompatibility);
    nativeTestProfile().run("testStaticTerrainRealSaveReloadPreservesMaterializedMutation",
                            testStaticTerrainRealSaveReloadPreservesMaterializedMutation);
    nativeTestProfile().run("test_map_movement_cost_default_lookup_without_materializing",
                            test_map_movement_cost_default_lookup_without_materializing);
    nativeTestProfile().run("test_map_navigation_edges_update_revision", test_map_navigation_edges_update_revision);
    nativeTestProfile().run("test_navigation_step_cost_preserves_terrain_and_prices_connectors",
                            test_navigation_step_cost_preserves_terrain_and_prices_connectors);
    nativeTestProfile().run("test_map_navigation_neighbors_include_registered_edges",
                            test_map_navigation_neighbors_include_registered_edges);
    nativeTestProfile().run("test_map_dump_paths_uses_navigation_neighbors",
                            test_map_dump_paths_uses_navigation_neighbors);
    nativeTestProfile().run("test_map_defensive_branches_and_strict_validation",
                            test_map_defensive_branches_and_strict_validation);
    nativeTestProfile().run("test_map_move_interrupts_invalid_planned_steps",
                            test_map_move_interrupts_invalid_planned_steps);
    nativeTestProfile().run("testMapMoveRejectsPlayerPlanCapturedBeforeSynchronousRespawn",
                            testMapMoveRejectsPlayerPlanCapturedBeforeSynchronousRespawn);
    nativeTestProfile().run("test_creature_tracks_pending_move_origin_only_during_after_move",
                            test_creature_tracks_pending_move_origin_only_during_after_move);
    nativeTestProfile().run("test_map_object_relocate_without_move_hooks_updates_spatial_state_once",
                            test_map_object_relocate_without_move_hooks_updates_spatial_state_once);
    nativeTestProfile().run("test_map_owned_objects_and_tiles_remember_owner_when_active_map_changes",
                            test_map_owned_objects_and_tiles_remember_owner_when_active_map_changes);
    nativeTestProfile().run("testMapAssignedPlayerQueryDoesNotAdoptOrRepairRegisteredPlayer",
                            testMapAssignedPlayerQueryDoesNotAdoptOrRepairRegisteredPlayer);
    nativeTestProfile().run("testMapAssignedPlayerQueryExposesMismatchAndTracksExplicitTransfers",
                            testMapAssignedPlayerQueryExposesMismatchAndTracksExplicitTransfers);
    nativeTestProfile().run("testMapPlayerCacheMissPreservesValidControllerIdentity",
                            testMapPlayerCacheMissPreservesValidControllerIdentity);
    nativeTestProfile().run("testMapMoveRejectsPlayerPlanSuspendedBeforeCommit",
                            testMapMoveRejectsPlayerPlanSuspendedBeforeCommit);
    nativeTestProfile().run("testMapMoveRejectsPlayerPlanSuspendedDuringLeaveHook",
                            testMapMoveRejectsPlayerPlanSuspendedDuringLeaveHook);
    nativeTestProfile().run("testMapPausedPlayerControllerRoundTripsWithoutReset",
                            testMapPausedPlayerControllerRoundTripsWithoutReset);
    nativeTestProfile().run("test_map_player_trigger_registration_is_idempotent",
                            test_map_player_trigger_registration_is_idempotent);
    nativeTestProfile().run("testMapPermanentPlayerDeathPreservesOptInNativeDefeat",
                            testMapPermanentPlayerDeathPreservesOptInNativeDefeat);
    nativeTestProfile().run("testMapPermanentPlayerDeathRoundTripsThroughNativeSerialization",
                            testMapPermanentPlayerDeathRoundTripsThroughNativeSerialization);
    nativeTestProfile().run("testDefeatedPlayerSurvivesNativeSavedMapRestorationWithoutResurrection",
                            testDefeatedPlayerSurvivesNativeSavedMapRestorationWithoutResurrection);
    nativeTestProfile().run("testDefeatedPlayerRestorationRejectsInvalidAliasesWithoutChangingTheActiveMap",
                            testDefeatedPlayerRestorationRejectsInvalidAliasesWithoutChangingTheActiveMap);
    nativeTestProfile().run("testMapTerminalPlayerSettersPreserveInstalledSnapshot",
                            testMapTerminalPlayerSettersPreserveInstalledSnapshot);
    nativeTestProfile().run("testExplicitPlayerReplacementReleasesRetainedTerminalOwnership",
                            testExplicitPlayerReplacementReleasesRetainedTerminalOwnership);
    nativeTestProfile().run("test_map_player_detach_attach_transfer_api", test_map_player_detach_attach_transfer_api);
    nativeTestProfile().run("test_map_keeps_tiles_and_objects_separate_by_z",
                            test_map_keeps_tiles_and_objects_separate_by_z);
    nativeTestProfile().run("test_can_step_checks_default_tile_passability_without_materializing",
                            test_can_step_checks_default_tile_passability_without_materializing);
    nativeTestProfile().run("test_animation_provider_uses_dynamic_animation_for_directory_resources",
                            test_animation_provider_uses_dynamic_animation_for_directory_resources);
    nativeTestProfile().run("test_map_session_store_put_get_evict_and_ownership",
                            test_map_session_store_put_get_evict_and_ownership);
    nativeTestProfile().run("test_game_context_owns_a_map_session_store", test_game_context_owns_a_map_session_store);
    nativeTestProfile().run("test_scene_manager_reload_vs_persistent_transition_requests",
                            test_scene_manager_reload_vs_persistent_transition_requests);
    nativeTestProfile().run("test_scene_manager_preparation_precedes_entry_and_restores_failed_attachment",
                            test_scene_manager_preparation_precedes_entry_and_restores_failed_attachment);
    nativeTestProfile().run("test_scene_manager_awaits_preparation_and_rolls_back_errors",
                            test_scene_manager_awaits_preparation_and_rolls_back_errors);
    nativeTestProfile().run("testSceneCompletionOwnsSkippedLazyChildren", testSceneCompletionOwnsSkippedLazyChildren);
    nativeTestProfile().run("testSceneCommitRunsAfterPreparationAndBeforeQueuedObservers",
                            testSceneCommitRunsAfterPreparationAndBeforeQueuedObservers);
    nativeTestProfile().run("testAsyncGameStartOwnsSuspendedEntryAndRollsBackCancellation",
                            testAsyncGameStartOwnsSuspendedEntryAndRollsBackCancellation);
    nativeTestProfile().run("testAsyncRandomEncountersStopBeforeAnotherStaleRoomOrRngDraw",
                            testAsyncRandomEncountersStopBeforeAnotherStaleRoomOrRngDraw);
    nativeTestProfile().run("testAsyncObjectCreationSuspendsWithoutNestedPumpingAndRejectsStaleMovement",
                            testAsyncObjectCreationSuspendsWithoutNestedPumpingAndRejectsStaleMovement);
    nativeTestProfile().run("test_scene_manager_prepared_request_rejection_failure_and_cancellation",
                            test_scene_manager_prepared_request_rejection_failure_and_cancellation);
    nativeTestProfile().run("test_scene_manager_destination_entry_shutdown_cancels_commit",
                            test_scene_manager_destination_entry_shutdown_cancels_commit);
    nativeTestProfile().run("test_map_move_blocks_new_turn_while_transition_pending",
                            test_map_move_blocks_new_turn_while_transition_pending);
    nativeTestProfile().run("test_map_add_object_fills_hp_and_mana_from_composed_stats",
                            test_map_add_object_fills_hp_and_mana_from_composed_stats);
    nativeTestProfile().run("test_set_base_stats_preserves_current_hp_and_mana",
                            test_set_base_stats_preserves_current_hp_and_mana);
    nativeTestProfile().run("test_post_combat_player_victory_returns_to_origin",
                            test_post_combat_player_victory_returns_to_origin);
    nativeTestProfile().run("test_post_combat_player_defeat_skips_further_movement",
                            test_post_combat_player_defeat_skips_further_movement);
    nativeTestProfile().run("test_post_combat_defeat_recovery_preserves_player_archetypes",
                            test_post_combat_defeat_recovery_preserves_player_archetypes);
    nativeTestProfile().run("test_post_combat_player_cancellation_returns_to_origin",
                            test_post_combat_player_cancellation_returns_to_origin);
    nativeTestProfile().run("test_post_combat_player_multi_opponent_cell_returns_to_origin",
                            test_post_combat_player_multi_opponent_cell_returns_to_origin);
    nativeTestProfile().run("test_post_combat_victory_keeps_object_cache_at_origin_not_hostile_cell",
                            test_post_combat_victory_keeps_object_cache_at_origin_not_hostile_cell);
    nativeTestProfile().run("test_post_combat_cancellation_keeps_object_cache_at_origin_with_foe_present",
                            test_post_combat_cancellation_keeps_object_cache_at_origin_with_foe_present);

    nativeTestProfile().run("test_post_combat_player_path_stops_after_encounter",
                            test_post_combat_player_path_stops_after_encounter);
    nativeTestProfile().run("test_post_combat_player_suppresses_destination_visit_events",
                            test_post_combat_player_suppresses_destination_visit_events);
    nativeTestProfile().run("test_playtest_trace_objectref_distinguishes_creature_spawn_from_archetype_ids",
                            test_playtest_trace_objectref_distinguishes_creature_spawn_from_archetype_ids);
    return finish_tests();
}
