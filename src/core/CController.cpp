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
#include <algorithm>
#include <cstdint>
#include <cstdlib>
#include <mutex>
#include <set>
#include <typeinfo>
#include <utility>

#include "core/CGame.h"
#include "core/CGameContext.h"
#include "core/CMap.h"
#include "core/CNavigation.h"
#include "core/CNavigationFlow.h"
#include "core/CNavigationSearch.h"
#include "gui/panel/CGameFightPanel.h"
#include "object/CCreatureClass.h"
#include "object/CMapObject.h"
#include "object/CPlayer.h"

namespace {
struct DeferredCreatureContext {
    std::weak_ptr<CCreature> creature;
    std::weak_ptr<CMap> map;
    std::weak_ptr<CGame> game;
    std::weak_ptr<CGameContext> context;
    CGameContext::TransitionGeneration generation = 0;
    std::string creatureName;
    Coords fallback = ZERO;
    bool hadContext = false;
    bool wasRegistered = false;
};

DeferredCreatureContext capture_deferred_creature_context(const std::shared_ptr<CCreature> &creature) {
    DeferredCreatureContext result;
    result.creature = creature;
    if (!creature) {
        return result;
    }

    result.fallback = creature->getCoords();
    result.creatureName = creature->getName();
    auto map = creature->getMap();
    result.map = map;
    auto game = creature->getGame();
    result.game = game;
    if (game) {
        auto context = game->getContext();
        result.context = context;
        result.generation = context->captureTransitionGeneration();
        result.hadContext = true;
    }
    result.wasRegistered = map && !result.creatureName.empty() && map->getObjectByName(result.creatureName) == creature;
    return result;
}

bool resolve_deferred_creature_context(const DeferredCreatureContext &context, std::shared_ptr<CCreature> &creature,
                                       std::shared_ptr<CMap> &map) {
    creature = context.creature.lock();
    map = context.map.lock();
    if (!creature || !map) {
        return false;
    }

    auto transitionContext = context.context.lock();
    if (context.hadContext &&
        (!transitionContext || !transitionContext->isTransitionGenerationCurrent(context.generation))) {
        return false;
    }

    const bool stillRegistered = context.wasRegistered && !context.creatureName.empty() &&
                                 map->getObjectByName(context.creatureName) == creature;
    auto game = context.game.lock();
    const bool expectedMapActive = !game || game->getMap() == map;
    if (!expectedMapActive && !stillRegistered) {
        return false;
    }
    if (context.wasRegistered && !stillRegistered) {
        return false;
    }
    return true;
}

bool contains_navigation_neighbor(const std::shared_ptr<CMap> &map, Coords from, Coords to) {
    if (!map) {
        return false;
    }
    to = map->normalizeCoords(to);
    auto neighbors = map->getNavigationNeighbors(from);
    return std::ranges::find(neighbors, to) != neighbors.end();
}

bool creature_can_follow_step(const std::shared_ptr<CMap> &map, const std::shared_ptr<CCreature> &creature,
                              const Coords &step) {
    if (!map || !creature) {
        return false;
    }
    auto current = map->normalizeCoords(creature->getCoords());
    auto target = map->normalizeCoords(step);
    return target != current && map->canStep(target) && contains_navigation_neighbor(map, current, target);
}

Coords find_shared_target_next_step(const std::shared_ptr<CMap> &map, const std::shared_ptr<CCreature> &creature,
                                    const std::shared_ptr<CMapObject> &targetObject) {
    std::unique_lock lock(map->getNavigationMutex());
    const auto start = map->normalizeCoords(creature->getCoords());
    const auto goal = map->normalizeCoords(targetObject->getCoords());
    if (start == goal) {
        return start;
    }

    // Tile factories can run Python or relocate an actor. Only lock the position snapshots.
    lock.unlock();
    // Preserve the existing raw-axis chase leash, including on wrapped maps.
    constexpr int maxChaseDistance = 256;
    if (!map->canStep(goal) || std::abs(static_cast<std::int64_t>(start.x) - goal.x) > maxChaseDistance ||
        std::abs(static_cast<std::int64_t>(start.y) - goal.y) > maxChaseDistance) {
        lock.lock();
        return map->normalizeCoords(creature->getCoords());
    }

    const auto result = map->getNavigationService()->nextStep(map, targetObject, start, goal, map->getTurn());
    lock.lock();
    const auto moved = [&] {
        return map->normalizeCoords(creature->getCoords()) != start ||
               map->normalizeCoords(targetObject->getCoords()) != goal;
    };
    if (moved()) {
        return creature->getCoords();
    }
    if (result.status != CNavigationFlowStatus::Complete) {
        return start;
    }
    const auto step = map->normalizeCoords(result.step);
    lock.unlock();
    const bool walkable = step != start && map->canStep(step);
    lock.lock();
    if (moved()) {
        return creature->getCoords();
    }
    return walkable && contains_navigation_neighbor(map, start, step) ? step : start;
}

bool matchesBatchPosition(const CMap &map, CMapObject &object, const Coords &expected) {
    // Inline controllers can relocate an actor while the pursuit worker checks its snapshot.
    std::lock_guard lock(map.getNavigationMutex());
    return map.normalizeCoords(object.getCoords()) == expected;
}

struct NativePursuitWork {
    explicit NativePursuitWork(std::shared_ptr<CTargetController::NativeBatch> batch)
        : batch(std::move(batch)), contexts(this->batch->allocationBudget.get()),
          indices(this->batch->allocationBudget.get()), starts(this->batch->allocationBudget.get()),
          results(this->batch->allocationBudget.get()) {}

    bool current() const { return batch->isCurrent(); }

    std::shared_ptr<CTargetController::NativeBatch> batch;
    std::pmr::vector<DeferredCreatureContext> contexts;
    std::pmr::vector<std::size_t> indices;
    std::pmr::vector<Coords> starts;
    std::pmr::vector<CNavigationFlowResult> results;
};
} // namespace

std::size_t performance_guard::targetFlowCacheSize() { return CNavigationService::flowCacheSize(); }

void performance_guard::clearTargetFlowCache() { CNavigationService::clearFlows(); }

CTargetController::CTargetController() {}

CTargetController::NativeBatch::NativeBatch(std::shared_ptr<CNavigationBudget> budget, std::shared_ptr<CMap> map,
                                            std::shared_ptr<CMapObject> target)
    : allocationBudget(std::move(budget)), map(std::move(map)), target(std::move(target)),
      targetName(this->target ? this->target->getName() : std::string{}), requests(allocationBudget.get()) {}

bool CTargetController::NativeBatch::isCurrent() const {
    try {
        if (!map || !target)
            return false;
        if (hadGame) {
            const auto owner = game.lock();
            const auto session = context.lock();
            if (!owner || !session || !session->isActive() || map->getGame() != owner || owner->getMap() != map ||
                owner->getContext() != session || owner->getMapBindingEpoch() != bindingEpoch ||
                !session->isTransitionGenerationCurrent(generation))
                return false;
        }
        return map->getRoutingEpoch() == routingEpoch &&
               (targetName.empty() || map->getObjectByName(targetName) == target) &&
               matchesBatchPosition(*map, *target, goal);
    } catch (const std::exception &) {
        return false;
    }
}

vstd::task<void> CTargetController::controlNativeBatchAsync(std::shared_ptr<NativeBatch> batch) {
    if (!batch)
        co_return;
    batch->completed = false;
    for (auto &request : batch->requests)
        request.step = request.origin;
    const auto loop = vstd::event_loop<>::instance();
    if (!loop->isMainThread())
        co_await vstd::post(loop);
    const auto stop = co_await vstd::thisTaskStopToken();
    if (!batch->map || !batch->target || batch->requests.empty() || stop.stop_requested())
        co_return;
    std::shared_ptr<NativePursuitWork> work;
    try {
        batch->hadGame = false;
        batch->game.reset();
        batch->context.reset();
        if (auto game = batch->map->getGame()) {
            batch->game = game;
            batch->context = game->getContext();
            batch->hadGame = true;
            if (!game->getContext()->isActive())
                co_return;
            batch->generation = game->getContext()->captureTransitionGeneration();
            batch->bindingEpoch = game->getMapBindingEpoch();
        }
        batch->goal = batch->map->normalizeCoords(batch->target->getCoords());
        batch->routingEpoch = batch->map->getRoutingEpoch();
        batch->turn = batch->map->getTurn();
        work = std::allocate_shared<NativePursuitWork>(CNavigationAllocator<NativePursuitWork>(batch->allocationBudget),
                                                       batch);
        const auto count = batch->requests.size();
        work->contexts.reserve(count);
        work->indices.reserve(count);
        work->starts.reserve(count);
        work->results.reserve(count);
        for (const auto &request : batch->requests)
            work->contexts.push_back(capture_deferred_creature_context(request.creature));
    } catch (const std::bad_alloc &) {
        co_return;
    }
    if (!work->current())
        co_return;
    co_await vstd::work(game_async::workerPool(), [work, stop]() {
        const auto &batch = work->batch;
        if (stop.stop_requested() || !work->current())
            return;
        for (std::size_t index = 0; index < batch->requests.size(); ++index) {
            const auto &request = batch->requests[index];
            std::shared_ptr<CCreature> creature;
            std::shared_ptr<CMap> map;
            if (!request.controller || typeid(*request.controller) != typeid(CTargetController) ||
                !resolve_deferred_creature_context(work->contexts[index], creature, map) || map != batch->map ||
                !matchesBatchPosition(*map, *creature, request.origin) || request.origin == batch->goal ||
                std::abs(static_cast<std::int64_t>(request.origin.x) - batch->goal.x) > 256 ||
                std::abs(static_cast<std::int64_t>(request.origin.y) - batch->goal.y) > 256)
                continue;
            work->indices.push_back(index);
            work->starts.push_back(request.origin);
        }
        work->results.resize(work->starts.size());
        try {
            if (!stop.stop_requested() && work->current())
                batch->map->getNavigationService()->nextSteps(batch->map, batch->target, work->starts, batch->goal,
                                                              batch->turn, work->results, stop);
        } catch (const std::exception &) {
            if (!stop.stop_requested() && work->current())
                throw;
        }
    });
    if (!loop->isMainThread())
        co_await vstd::post(loop);
    if (stop.stop_requested() || !work->current())
        co_return;
    auto validRequest = [&](std::size_t index, std::shared_ptr<CCreature> &creature) {
        const auto &request = batch->requests[index];
        std::shared_ptr<CMap> map;
        return resolve_deferred_creature_context(work->contexts[index], creature, map) && map == batch->map &&
               creature == request.creature && creature->getController() == request.controller &&
               request.controller->getTarget() == batch->targetName &&
               matchesBatchPosition(*map, *creature, request.origin);
    };
    for (std::size_t index = 0; index < work->indices.size(); ++index) {
        const auto requestIndex = work->indices[index];
        std::shared_ptr<CCreature> creature;
        if (!work->current())
            break;
        if (work->results[index].status != CNavigationFlowStatus::Complete || !validRequest(requestIndex, creature))
            continue;
        const auto step = batch->map->normalizeCoords(work->results[index].step);
        if (creature_can_follow_step(batch->map, creature, step) && work->current() &&
            validRequest(requestIndex, creature))
            batch->requests[requestIndex].step = step;
    }
    batch->completed = !stop.stop_requested() && work->current();
    if (!batch->completed)
        for (auto &request : batch->requests)
            request.step = request.origin;
}

vstd::task<Coords> CTargetController::nativeBatchStepAsync(std::shared_ptr<NativeBatch> batch, std::size_t index,
                                                           vstd::task_handle<void> completion) {
    const auto stop = co_await vstd::thisTaskStopToken();
    std::stop_callback cancel(stop, [completion] { completion.requestStop(); });
    co_await completion;
    co_return batch->requests.at(index).step;
}

vstd::task<Coords> CTargetController::controlAsync(std::shared_ptr<CCreature> creature) {
    if (!creature || !creature->getMap()) {
        co_return ZERO;
    }
    auto deferredContext = capture_deferred_creature_context(creature);
    auto sourceMap = deferredContext.map.lock();
    auto target_object = sourceMap ? sourceMap->getObjectByName(target) : nullptr;
    if (!target_object) {
        co_return deferredContext.fallback;
    }
    co_return co_await vstd::work(game_async::workerPool(), [deferredContext, target_object]() {
        std::shared_ptr<CCreature> creature;
        std::shared_ptr<CMap> map;
        if (!resolve_deferred_creature_context(deferredContext, creature, map)) {
            return deferredContext.fallback;
        }
        if (!target_object->getName().empty() && map->getObjectByName(target_object->getName()) != target_object) {
            return deferredContext.fallback;
        }
        Coords step;
        try {
            step = find_shared_target_next_step(map, creature, target_object);
        } catch (const std::exception &) {
            if (!resolve_deferred_creature_context(deferredContext, creature, map))
                return deferredContext.fallback;
            throw;
        }
        if (!resolve_deferred_creature_context(deferredContext, creature, map) ||
            (!target_object->getName().empty() && map->getObjectByName(target_object->getName()) != target_object)) {
            return deferredContext.fallback;
        }
        return step;
    });
}

vstd::task<Coords> CController::controlAsync(std::shared_ptr<CCreature> c) {
    if (!c) {
        co_return ZERO;
    }
    auto deferredContext = capture_deferred_creature_context(c);
    std::shared_ptr<CCreature> creature;
    std::shared_ptr<CMap> map;
    co_return resolve_deferred_creature_context(deferredContext, creature, map) ? creature->getCoords()
                                                                                : deferredContext.fallback;
}

void CController::onStepCommitted(std::shared_ptr<CCreature>, const Coords &) {}

void CController::interrupt(std::shared_ptr<CCreature>) {}

void CController::onTurnEnded(std::shared_ptr<CCreature>) {}

std::string CTargetController::getTarget() { return target; }

void CTargetController::setTarget(std::string target) { this->target = target; }

vstd::task<Coords> CRandomController::controlAsync(std::shared_ptr<CCreature> creature) {
    if (!creature) {
        co_return ZERO;
    }
    auto deferredContext = capture_deferred_creature_context(creature);
    std::shared_ptr<CCreature> resolvedCreature;
    std::shared_ptr<CMap> map;
    if (!resolve_deferred_creature_context(deferredContext, resolvedCreature, map)) {
        co_return deferredContext.fallback;
    }
    Coords target = resolvedCreature->getCoords() + Coords(vstd::rand(-1, 1), vstd::rand(-1, 1), 0);
    co_return map->normalizeCoords(target);
}

struct CNpcRandomController::NpcRoute {
    explicit NpcRoute(const std::shared_ptr<CNavigationBudget> &budget)
        : allocationBudget(budget), steps(budget.get()) {}

    std::shared_ptr<CNavigationBudget> allocationBudget;
    std::pmr::vector<Coords> steps;
    std::weak_ptr<CCreature> creature;
    std::weak_ptr<CMap> map;
    std::weak_ptr<CGameContext> context;
    std::uint64_t generation = 0;
    bool hadContext = false;
    bool wasRegistered = false;
    bool wasInstalled = false;
    std::weak_ptr<CController> installedController;
    Coords origin;
};

vstd::task<Coords> CNpcRandomController::controlAsync(std::shared_ptr<CCreature> creature) {
    return [](std::shared_ptr<CNpcRandomController> self, std::shared_ptr<CCreature> creature) -> vstd::task<Coords> {
        const auto loop = vstd::event_loop<>::instance();
        if (!loop->isMainThread())
            co_await vstd::post(loop);
        auto &route = self->route;
        auto &currentStep = self->currentStep;
        if (!creature || !creature->getMap()) {
            self->interrupt(creature);
            co_return creature ? creature->getCoords() : ZERO;
        }
        auto deferredContext = capture_deferred_creature_context(creature);
        std::shared_ptr<CMap> map;
        if (!resolve_deferred_creature_context(deferredContext, creature, map)) {
            self->interrupt(creature);
            co_return deferredContext.fallback;
        }
        if (route) {
            if (currentStep >= route->steps.size()) {
                self->interrupt(creature);
                co_return creature->getCoords();
            }
            const auto expectedOrigin = currentStep ? route->steps[currentStep - 1] : route->origin;
            const auto context = route->context.lock();
            const bool staleContext =
                route->hadContext && (!context || !context->isTransitionGenerationCurrent(route->generation) ||
                                      !creature->getGame() || creature->getGame()->getContext() != context);
            if (staleContext || route->creature.lock() != creature || route->map.lock() != map ||
                (route->wasRegistered && map->getObjectByName(creature->getName()) != creature) ||
                creature->getCoords() != expectedOrigin ||
                (route->wasInstalled && creature->getController() != route->installedController.lock())) {
                self->interrupt(creature);
                co_return creature->getCoords();
            }
            const auto next = map->normalizeCoords(route->steps[currentStep]);
            if (creature_can_follow_step(map, creature, next))
                co_return next;
            self->interrupt(creature);
            co_return creature->getCoords();
        }

        for (int i = 0; i < 10; i++) {
            const auto dx = vstd::rand(-5, 5);
            const auto dy = vstd::rand(-5, 5);
            const auto candidate = map->normalizeCoords(creature->getCoords() + Coords(dx, dy, 0));
            if (!map->canStep(candidate))
                continue;
            const auto origin = creature->getCoords();
            const auto epoch = map->getRoutingEpoch();
            const auto bindingEpoch = creature->getGame() ? creature->getGame()->getMapBindingEpoch() : 0;
            const auto installedController = creature->getController();
            const bool wasInstalled = installedController == self;
            const auto request = ++self->requestSerial;
            if (self->pendingSearch)
                self->pendingSearch->request_stop();
            self->pendingSearch.emplace();
            auto cancellation = *self->pendingSearch;
            const auto stop = co_await vstd::thisTaskStopToken();
            std::stop_callback cancelSearch(stop, [cancellation]() mutable { cancellation.request_stop(); });
            const auto service = map->getNavigationService();
            auto result = co_await vstd::work(game_async::workerPool(),
                                              [service, map, origin, candidate, token = cancellation.get_token()] {
                                                  return service->findPathResult(map, origin, candidate, token, true);
                                              });
            if (!loop->isMainThread())
                co_await vstd::post(loop);
            if (self->requestSerial != request)
                co_return creature->getCoords();
            self->pendingSearch.reset();
            std::shared_ptr<CCreature> resolvedCreature;
            std::shared_ptr<CMap> resolvedMap;
            const auto currentGame = creature->getGame();
            if (stop.stop_requested() || cancellation.stop_requested() ||
                !resolve_deferred_creature_context(deferredContext, resolvedCreature, resolvedMap) ||
                resolvedCreature != creature || resolvedMap != map || creature->getMap() != map ||
                creature->getCoords() != origin || currentGame != deferredContext.game.lock() ||
                (wasInstalled && creature->getController() != installedController) || map->getRoutingEpoch() != epoch ||
                (currentGame && (currentGame->getMap() != map || currentGame->getMapBindingEpoch() != bindingEpoch ||
                                 currentGame->getContext() != deferredContext.context.lock()))) {
                self->interrupt(creature);
                co_return creature->getCoords();
            }
            if (result.status == CNavigationSearchStatus::Found && !result.path.empty() &&
                result.path.front() != creature->getCoords()) {
                try {
                    auto budget = result.allocationBudget;
                    route = std::allocate_shared<NpcRoute>(CNavigationAllocator<NpcRoute>(budget), budget);
                    route->steps = std::move(result.path);
                    route->creature = creature;
                    route->map = map;
                    route->context = deferredContext.context;
                    route->generation = deferredContext.generation;
                    route->hadContext = deferredContext.hadContext;
                    route->wasRegistered = deferredContext.wasRegistered;
                    const auto installedController = creature->getController();
                    route->wasInstalled = installedController == self;
                    if (route->wasInstalled)
                        route->installedController = installedController;
                    route->origin = creature->getCoords();
                    currentStep = 0;
                } catch (const std::bad_alloc &) {
                    self->interrupt(creature);
                }
            }
            break;
        }

        if (route) {
            const auto next = map->normalizeCoords(route->steps[currentStep]);
            if (creature_can_follow_step(map, creature, next))
                co_return next;
            self->interrupt(creature);
        }

        co_return creature->getCoords();
    }(ptr<CNpcRandomController>(), std::move(creature));
}

void CNpcRandomController::onStepCommitted(std::shared_ptr<CCreature> creature, const Coords &coords) {
    if (!route || currentStep >= route->steps.size() || route->steps[currentStep] != coords ||
        ++currentStep == route->steps.size())
        interrupt(creature);
}

void CNpcRandomController::interrupt(std::shared_ptr<CCreature>) {
    ++requestSerial;
    if (pendingSearch) {
        pendingSearch->request_stop();
        pendingSearch.reset();
    }
    route.reset();
    currentStep = 0;
}

std::string CGroundController::getTileType() { return _tileType; }

void CGroundController::setTileType(std::string type) { _tileType = type; }

vstd::task<Coords> CGroundController::controlAsync(std::shared_ptr<CCreature> creature) {
    auto self = this->ptr<CGroundController>();
    if (!creature || !creature->getMap()) {
        co_return creature ? creature->getCoords() : ZERO;
    }
    auto deferredContext = capture_deferred_creature_context(creature);
    std::shared_ptr<CMap> map;
    if (!resolve_deferred_creature_context(deferredContext, creature, map)) {
        co_return deferredContext.fallback;
    }
    std::vector<Coords> possible;
    for (auto c : map->getAdjacentCoords(creature->getCoords(), true)) {
        std::string type = map->getTile(c)->getTileType();
        if (type == self->getTileType() && map->canStep(c)) {
            possible.push_back(c);
        }
    }
    if (!possible.empty()) {
        co_return *vstd::random_element(possible);
    }
    co_return creature->getCoords();
}

CRangeController::CRangeController() {}

vstd::task<Coords> CRangeController::controlAsync(std::shared_ptr<CCreature> creature) {
    auto self = this->ptr<CRangeController>();
    if (!creature || !creature->getMap()) {
        co_return creature ? creature->getCoords() : ZERO;
    }
    auto deferredContext = capture_deferred_creature_context(creature);
    std::shared_ptr<CMap> map;
    if (!resolve_deferred_creature_context(deferredContext, creature, map)) {
        co_return deferredContext.fallback;
    }
    std::vector<Coords> possible;
    std::shared_ptr<CMapObject> targetObject = map->getObjectByName(self->getTarget());
    for (auto c : map->getAdjacentCoords(creature->getCoords(), true)) {
        if ((!targetObject || map->getDistance(targetObject->getCoords(), c) < self->distance) && map->canStep(c)) {
            possible.push_back(c);
        }
    }
    if (!possible.empty()) {
        co_return *vstd::random_element(possible);
    }
    co_return creature->getCoords();
}

std::string CRangeController::getTarget() { return target; }

void CRangeController::setTarget(std::string target) { this->target = target; }

void CRangeController::setDistance(int distance) { this->distance = distance; }

int CRangeController::getDistance() { return distance; }

namespace {
// Deterministic, pessimistic estimate of one landed opponent hit: the top of the
// damage range plus the flat damage bonus (CCreature::getDmg() without the
// miss/crit dice), mitigated by normal resist and armor exactly the way
// CCreature::hurt()/takeDamage() mitigate a normal-damage strike. Block is a
// dice roll and is deliberately not credited, keeping the estimate stable and
// erring toward survival.
int expected_incoming_hit(const std::shared_ptr<CCreature> &me, const std::shared_ptr<CCreature> &opponent) {
    auto attack = opponent->getStats();
    const int raw = std::max(std::max(attack->getDmgMin(), attack->getDmgMax()), 0) + std::max(attack->getDamage(), 0);
    auto defense = me->getStats();
    const int afterResist = raw * (100 - defense->getNormalResist()) / 100.0;
    const int afterArmor = afterResist * ((100 - defense->getArmor()) / 100.0);
    return std::max(afterArmor, 0);
}

thread_local std::optional<std::size_t> healingItemSelectionVisits;
thread_local std::optional<performance_guard::InteractionSelectionWork> interactionSelectionWork;

std::pair<std::string, std::string> healingItemIdentity(const std::shared_ptr<CItem> &item) {
    auto typeId = item->getTypeId();
    return {typeId.empty() ? item->getType() : std::move(typeId), item->getName()};
}

// Choose the least powerful heal that preserves the combatant. A nonviable weak
// potion must not hide a stronger net-gain heal; emergency turns retain the
// existing fallback of trying any available heal.
std::shared_ptr<CItem> selectHealingItem(const std::shared_ptr<CCreature> &me,
                                         const std::shared_ptr<CCreature> &opponent) {
    const int incoming = expected_incoming_hit(me, opponent);
    const int hpMax = me->getHpMax();
    const int missingHp = hpMax - me->getHp();
    const bool emergency = me->getHp() <= incoming;
    std::shared_ptr<CItem> selected;
    int selectedPower = 0;
    for (const auto &item : me->getItems()) {
        if (healingItemSelectionVisits) {
            ++*healingItemSelectionVisits;
        }
        if (!item || !item->hasTag(CTag::Heal)) {
            continue;
        }
        const int power = item->getPower();
        const auto restoration = std::min<std::int64_t>(static_cast<std::int64_t>(power) * hpMax / 5, missingHp);
        if (!emergency && restoration <= incoming) {
            continue;
        }
        if (!selected || power < selectedPower ||
            (power == selectedPower && healingItemIdentity(item) < healingItemIdentity(selected))) {
            selected = item;
            selectedPower = power;
        }
    }
    return selected;
}

class TargetEffectAdmission {
  public:
    TargetEffectAdmission(std::shared_ptr<CCreature> target, bool enabled) : target(target), enabled(enabled) {}

    bool rejects(const std::shared_ptr<CEffect> &effect) const {
        if (!enabled || !effect)
            return false;
        const auto typeId = effect->getTypeId();
        if (typeId.empty())
            return false;
        prepare();
        if (interactionSelectionWork)
            ++interactionSelectionWork->admissionLookups;
        return configuredIds.contains(typeId);
    }

  private:
    void prepare() const {
        if (prepared)
            return;
        prepared = true;
        if (interactionSelectionWork)
            ++interactionSelectionWork->targetSnapshots;
        for (const auto &active : target->getEffects()) {
            if (interactionSelectionWork)
                ++interactionSelectionWork->targetEffectEntries;
            if (!active)
                continue;
            auto typeId = active->getTypeId();
            if (!typeId.empty())
                configuredIds.insert(std::move(typeId));
        }
    }

    std::shared_ptr<CCreature> target;
    bool enabled;
    mutable bool prepared = false;
    mutable std::set<std::string> configuredIds;
};

// Deterministic estimate of how much a single cast weakens the opponent, used to
// rank a caster's interactions. Every castable interaction is credited with the
// caster's expected landed hit on the opponent (expected_incoming_hit in the
// attacking direction: caster's top damage plus flat bonus, mitigated by the
// opponent's normal resist and armor, with the block dice deliberately excluded
// so the estimate stays stable). An interaction that also routes a non-buff
// effect onto the opponent keeps its legacy duration credit. An opted-in controller
// omits that credit when the target already carries its configured type ID. Anonymous templates
// retain their duration estimate because casting gives their clones fresh names.
// Mana cost is intentionally
// not part of the value: the previous selector maximized mana cost, which made
// casters spend their priciest spell instead of their most weakening one.
int weakening_estimate(const std::shared_ptr<CInteraction> &interaction, const std::shared_ptr<CCreature> &me,
                       const std::shared_ptr<CCreature> &opponent, const TargetEffectAdmission &targetEffects) {
    if (interactionSelectionWork)
        ++interactionSelectionWork->weakeningEvaluations;
    const int hit = expected_incoming_hit(opponent, me);
    int value = hit;
    const auto effect = interaction->getEffect();
    if (effect && !interaction->effectRoutesToCaster(effect) && !effect->hasTag(CTag::Buff) &&
        !targetEffects.rejects(effect)) {
        // A lingering debuff/stun weakens even a caster with no melee damage, so
        // floor the per-turn value at 1 to keep such effects ranked above an
        // interaction that merely lands the same hit once.
        value += std::max(hit, 1) * std::max(effect->getDuration(), 1);
    }
    return value;
}

// Two effects denote the same buff/heal when they share a stable identity: the
// configured typeId when present, otherwise the object name. Monster AI uses this
// to recognize a self-target action whose effect the caster already carries so it
// does not recast it.
bool same_effect_identity(const std::shared_ptr<CEffect> &a, const std::shared_ptr<CEffect> &b) {
    if (!a || !b) {
        return false;
    }
    const std::string aType = a->getTypeId();
    const std::string bType = b->getTypeId();
    if (!aType.empty() || !bType.empty()) {
        return aType == bType;
    }
    return a->getName() == b->getName();
}

// True when the caster already carries an effect with the same identity as the
// one an interaction would apply, i.e. recasting it would only spam a duplicate.
bool caster_already_has_effect(const std::shared_ptr<CCreature> &me, const std::shared_ptr<CEffect> &effect) {
    for (const auto &active : me->getEffects()) {
        if (same_effect_identity(active, effect)) {
            return true;
        }
    }
    return false;
}

bool atOrBelowHalfHealth(const std::shared_ptr<CCreature> &creature) {
    return static_cast<std::int64_t>(creature->getHp()) * 2 <= creature->getHpMax();
}

std::shared_ptr<CInteraction> monsterRoleAction(const std::shared_ptr<CCreature> &me,
                                                const std::shared_ptr<CCreature> &opponent) {
    if (me->isPlayer() || me->isNpc() || !me->isAlive() || !opponent->isAlive() || me->isAffiliatedWith(opponent) ||
        me->getBoolProperty("enemyRoleUsed")) {
        return {};
    }
    const auto creatureClass = me->getCreatureClass();
    const auto role = creatureClass ? creatureClass->getStringProperty("combatRole") : std::string{};
    if (role.empty()) {
        return {};
    }
    std::shared_ptr<CInteraction> selected;
    for (const auto &action : me->getInteractions()) {
        if (!action->getBoolProperty("enemySignature") || action->getStringProperty("enemyRole") != role ||
            action->getManaCost() > me->getMana() || action->getNumericProperty("minimumMana") > me->getMana()) {
            continue;
        }
        const auto trigger = action->getStringProperty("enemyRoleTrigger");
        const int criticalHpMax = trigger == "critical" ? me->getHpMax() : 0;
        const bool criticalHealth = criticalHpMax > 0 && static_cast<std::int64_t>(me->getHp()) * 4 <= criticalHpMax;
        const bool eligible =
            trigger == "opening" || (trigger == "wounded" && atOrBelowHalfHealth(me)) ||
            (trigger == "critical" && criticalHealth) ||
            (trigger == "guarded" && (opponent->getStats()->getBlock() > 0 || atOrBelowHalfHealth(me)));
        const auto effect = action->hasProperty("roleEffect")
                                ? vstd::cast<CEffect>(action->getObjectProperty<CGameObject>("roleEffect"))
                                : action->getEffect();
        const auto recipient = action->getSelfTarget() ? me : opponent;
        if (eligible && !caster_already_has_effect(recipient, effect) &&
            (!selected || action->getName() < selected->getName())) {
            selected = action;
        }
    }
    return selected;
}
} // namespace

bool CMonsterFightController::control(std::shared_ptr<CCreature> me, std::shared_ptr<CCreature> opponent) {
    auto game = me ? me->getGame() : nullptr;
    auto task = controlAsync(std::move(me), std::move(opponent));
    return game ? game_async::wait(game->getContext()->spawnTask(std::move(task)),
                                   game->getGui() ? game_async::WaitMode::Frames : game_async::WaitMode::PostedWork)
                : game_async::run(std::move(task), game_async::WaitMode::PostedWork);
}

vstd::task<bool> CMonsterFightController::controlAsync(std::shared_ptr<CCreature> me,
                                                       std::shared_ptr<CCreature> opponent) {
    return [](std::shared_ptr<CMonsterFightController> self, std::shared_ptr<CCreature> me,
              std::shared_ptr<CCreature> opponent) -> vstd::task<bool> {
        auto loop = vstd::event_loop<>::instance();
        if (!loop->isMainThread()) {
            co_await vstd::post(loop);
        }
        if (!me || !opponent) {
            co_return false;
        }
        const auto huntRole = me->getStringProperty("octobogzCombatRole");
        const bool huntActor = (huntRole == "alpha" || huntRole == "shadow") && !me->isPlayer() && !me->isNpc() &&
                               me->isAlive() && opponent->isAlive() && !me->isAffiliatedWith(opponent);
        if (me->getHpRatio() < 75) {
            if (auto object = selectHealingItem(me, opponent)) {
                co_await me->useItemAsync(object);
                co_return true;
            }
        }
        if (me->getManaRatio() < 75) {
            auto object = self->getLeastPowerfulItemWithTag(me, CTag::Mana);
            if (object) {
                co_await me->useItemAsync(object);
                co_return true;
            }
        }
        if (auto action = self->selectInteraction(me, opponent)) {
            if (action->getTypeId() == "Attack" && huntActor) {
                auto use = [me, opponent](const std::string &typeId) {
                    for (const auto &signature : me->getInteractions()) {
                        if (signature->getTypeId() == typeId && signature->getManaCost() <= me->getMana()) {
                            me->useAction(signature, opponent);
                            return true;
                        }
                    }
                    return false;
                };
                const auto phase = me->getStringProperty("octobogzCombatPhase");
                if ((phase.empty() || phase == "predator") && (huntRole == "shadow" || atOrBelowHalfHealth(me)) &&
                    use("octobogzCharge")) {
                    me->setStringProperty("octobogzCombatPhase", "charged");
                    co_return true;
                }
                if (phase == "charged") {
                    if (!me->getBoolProperty("octobogzPulseUsed") && use("octobogzShadowPulse")) {
                        me->setStringProperty("octobogzCombatPhase", "spent");
                        me->setBoolProperty("octobogzPulseUsed", true);
                        co_return true;
                    }
                    me->setStringProperty("octobogzCombatPhase", "spent");
                }
            } else if (action->getTypeId() == "Attack") {
                if (auto signature = monsterRoleAction(me, opponent)) {
                    me->useAction(signature, opponent);
                    me->setBoolProperty("enemyRoleUsed", true);
                    co_return true;
                }
            }
            me->useAction(action, opponent);
            co_return true;
        }
        co_return false;
    }(this->ptr<CMonsterFightController>(), std::move(me), std::move(opponent));
}

std::shared_ptr<CItem> CMonsterFightController::getLeastPowerfulItemWithTag(std::shared_ptr<CCreature> cr, CTag tag) {
    auto cmp = [](const std::shared_ptr<CItem> &a, const std::shared_ptr<CItem> &b) {
        return a->getPower() < b->getPower();
    };
    auto pred = [tag](const std::shared_ptr<CItem> &it) { return it->hasTag(tag); };
    std::set<std::shared_ptr<CItem>> items = cr->getItems();
    auto rng = items | std::views::filter(pred);
    auto max = std::ranges::min_element(rng, cmp);
    if (max != std::ranges::end(rng)) {
        return *max;
    }
    return {};
}

// Before ranking offensive casts, look for a self-target defensive/heal/buff action
// worth a turn: it must be affordable, route its effect to the caster, and not merely
// duplicate an effect the caster already carries. A Heal-tagged effect only earns the
// turn while the caster is hurt (HpRatio < 75); any other self-routing effect (a buff)
// is worth casting whenever it is missing. This lets monsters shore themselves up
// without spamming duplicate buffs, and otherwise falls through to offensive selection.
std::shared_ptr<CInteraction> CMonsterFightController::selectInteraction(std::shared_ptr<CCreature> me,
                                                                         std::shared_ptr<CCreature> opponent) {
    auto selfTargetUseful = [me](const std::shared_ptr<CInteraction> &it) {
        if (it->getBoolProperty("enemySignature") || !it->getBlockReason(me).empty()) {
            return false;
        }
        const auto effect = it->getEffect();
        if (!effect || !it->effectRoutesToCaster(effect)) {
            return false;
        }
        if (caster_already_has_effect(me, effect)) {
            return false;
        }
        if (effect->hasTag(CTag::Heal)) {
            return me->getHpRatio() < 75;
        }
        return true;
    };
    // Rank useful self-target actions deterministically: a needed heal outranks a plain
    // buff, then the pricier action wins, then the lexicographically smaller name breaks
    // the tie -- mirroring the offensive selector so container order never decides.
    auto selfPred = [](const std::shared_ptr<CInteraction> &a, const std::shared_ptr<CInteraction> &b) {
        const bool ha = a->getEffect() && a->getEffect()->hasTag(CTag::Heal);
        const bool hb = b->getEffect() && b->getEffect()->hasTag(CTag::Heal);
        if (ha != hb) {
            return !ha;
        }
        if (a->getManaCost() != b->getManaCost()) {
            return a->getManaCost() < b->getManaCost();
        }
        return a->getName() > b->getName();
    };
    std::set<std::shared_ptr<CInteraction>> selfInteractions = me->getInteractions();
    auto selfRng = selfInteractions | std::views::filter(selfTargetUseful);
    auto bestSelf = std::ranges::max_element(selfRng, selfPred);
    if (bestSelf != std::ranges::end(selfRng)) {
        return *bestSelf;
    }

    auto pFunction = [](const std::shared_ptr<CInteraction> &it) {
        return !it->hasTag(CTag::Buff) && !it->getBoolProperty("enemySignature");
    };
    auto pFunction2 = [me](const std::shared_ptr<CInteraction> &it) { return it->getBlockReason(me).empty(); };
    // Exclude every self-routing interaction (a Buff-tagged effect or an explicit selfTarget) from
    // offensive selection: those are handled by the self-target pass above, so a self-heal or self-buff
    // never leaks into the offensive ranking (where, crediting only its incidental hit, it could tie a
    // pure attack and win the cheaper-cost tie-break).
    auto pFunction3 = [](const std::shared_ptr<CInteraction> &it) {
        const auto effect = it->getEffect();
        return !effect || !it->effectRoutesToCaster(effect);
    };
    // Rank affordable, non-buff interactions by how much they weaken the current
    // opponent rather than by mana cost. Ties break toward the cheaper spell, then
    // by name, so the choice is deterministic regardless of container ordering.
    // Existing encounters retain legacy duration ranking. Content may explicitly opt a controller into
    // admission-aware estimates; the property uses the existing serialized object-property mechanism.
    const TargetEffectAdmission targetEffects(opponent, getBoolProperty("discountKnownTargetEffectDuration"));
    auto pred = [me, opponent, &targetEffects](const std::shared_ptr<CInteraction> &a,
                                               const std::shared_ptr<CInteraction> &b) {
        const int wa = weakening_estimate(a, me, opponent, targetEffects);
        const int wb = weakening_estimate(b, me, opponent, targetEffects);
        if (wa != wb) {
            return wa < wb;
        }
        if (a->getManaCost() != b->getManaCost()) {
            return a->getManaCost() > b->getManaCost();
        }
        return a->getName() > b->getName();
    };
    std::set<std::shared_ptr<CInteraction>> interactions = me->getInteractions();
    auto rng =
        interactions | std::views::filter(pFunction) | std::views::filter(pFunction2) | std::views::filter(pFunction3);
    auto max = std::ranges::max_element(rng, pred);
    if (max != std::ranges::end(rng)) {
        return *max;
    }
    return {};
}

struct CPlayerController::PlayerRoute {
    explicit PlayerRoute(const std::shared_ptr<CNavigationBudget> &budget)
        : allocationBudget(budget), steps(budget.get()), nextOccurrence(budget.get()), firstRemaining(budget.get()) {}

    std::shared_ptr<CNavigationBudget> allocationBudget;
    std::pmr::vector<Coords> steps;
    std::pmr::vector<std::size_t> nextOccurrence;
    std::pmr::unordered_map<Coords, std::size_t, CNavigationCoordsHash> firstRemaining;
    std::weak_ptr<CMap> map;
    std::weak_ptr<CPlayer> player;
    std::weak_ptr<CGameContext> context;
    std::uint64_t generation = 0;
    bool hadContext = false;
    Coords origin;
};

bool CPlayerController::getMovementSuspended() const { return movementSuspended; }

void CPlayerController::setMovementSuspended(bool value) {
    if (movementSuspended == value) {
        return;
    }
    movementSuspended = value;
    if (value) {
        clearPath();
    }
    recordDirectPropertyChanged("movementSuspended");
}

vstd::task<Coords> CPlayerController::controlAsync(std::shared_ptr<CCreature> c) {
    auto player = vstd::cast<CPlayer>(c);
    if (!player) {
        co_return ZERO;
    }
    if (movementSuspended) {
        co_return player->getCoords();
    }
    if (!canContinue(player)) {
        clearPath();
        co_return player->getCoords();
    }
    co_return route->steps.at(currentStep);
}

void CPlayerController::setTarget(std::shared_ptr<CPlayer> player, Coords _target) {
    if (movementSuspended) {
        return;
    }
    clearPath();
    if (!player || !player->getMap()) {
        return;
    }
    auto map = player->getMap();
    auto normalized = map->normalizeCoords(_target);
    if (!map->isWithinBounds(normalized)) {
        return;
    }
    target = normalized;
    installPath(player, normalized, calculatePath(player));
}

vstd::task<bool> CPlayerController::setTargetAsync(std::shared_ptr<CPlayer> player, Coords destination,
                                                   std::stop_token callerStop) {
    return [](std::shared_ptr<CPlayerController> self, std::shared_ptr<CPlayer> player, Coords destination,
              std::stop_token callerStop) -> vstd::task<bool> {
        const auto loop = vstd::event_loop<>::instance();
        if (!loop->isMainThread())
            co_await vstd::post(loop);
        const auto stop = co_await vstd::thisTaskStopToken();
        if (stop.stop_requested() || callerStop.stop_requested() || self->movementSuspended)
            co_return false;
        self->clearPath();
        if (!player || !player->getMap())
            co_return false;
        const auto map = player->getMap();
        const auto normalized = map->normalizeCoords(destination);
        if (!map->isWithinBounds(normalized))
            co_return false;
        const auto deferredContext = capture_deferred_creature_context(player);
        const auto installedController = player->getController();
        const auto origin = player->getCoords();
        const auto epoch = map->getRoutingEpoch();
        const auto bindingEpoch = player->getGame() ? player->getGame()->getMapBindingEpoch() : 0;
        const auto request = self->requestSerial;
        const auto service = map->getNavigationService();
        self->pendingSearch.emplace();
        auto cancellation = *self->pendingSearch;
        std::stop_callback cancelSearch(stop, [cancellation]() mutable { cancellation.request_stop(); });
        std::stop_callback cancelCaller(callerStop, [cancellation]() mutable { cancellation.request_stop(); });
        auto result = co_await vstd::work(game_async::workerPool(),
                                          [service, map, origin, normalized, token = cancellation.get_token()] {
                                              return service->findPathResult(map, origin, normalized, token, true);
                                          });
        if (!loop->isMainThread())
            co_await vstd::post(loop);
        if (self->requestSerial != request)
            co_return false;
        self->pendingSearch.reset();
        std::shared_ptr<CCreature> resolvedPlayer;
        std::shared_ptr<CMap> resolvedMap;
        const auto currentGame = player->getGame();
        if (stop.stop_requested() || cancellation.stop_requested() || self->movementSuspended ||
            !resolve_deferred_creature_context(deferredContext, resolvedPlayer, resolvedMap) ||
            resolvedPlayer != player || resolvedMap != map || player->getMap() != map ||
            player->getCoords() != origin || currentGame != deferredContext.game.lock() ||
            player->getController() != installedController || map->getRoutingEpoch() != epoch ||
            (currentGame && (currentGame->getMap() != map || currentGame->getMapBindingEpoch() != bindingEpoch ||
                             currentGame->getContext() != deferredContext.context.lock()))) {
            self->clearPath();
            co_return false;
        }
        self->installPath(player, normalized, std::move(result));
        co_return self->route != nullptr;
    }(ptr<CPlayerController>(), std::move(player), destination, callerStop);
}

void CPlayerController::installPath(std::shared_ptr<CPlayer> player, Coords normalized,
                                    CNavigationSearchResult result) {
    const auto map = player->getMap();
    if (result.status != CNavigationSearchStatus::Found || result.path.empty() || result.path.back() != normalized ||
        result.path.front() == player->getCoords()) {
        target.reset();
        return;
    }
    try {
        target = normalized;
        auto budget = result.allocationBudget;
        route = std::allocate_shared<PlayerRoute>(CNavigationAllocator<PlayerRoute>(budget), budget);
        route->steps = std::move(result.path);
        const auto &steps = route->steps;
        route->nextOccurrence.resize(steps.size(), std::numeric_limits<std::size_t>::max());
        route->firstRemaining.reserve(steps.size());
        for (std::size_t index = steps.size(); index-- > 0;) {
            auto [entry, inserted] = route->firstRemaining.try_emplace(steps[index], index);
            if (!inserted) {
                route->nextOccurrence[index] = entry->second;
                entry->second = index;
            }
        }
        route->map = map;
        route->player = player;
        route->origin = player->getCoords();
        if (auto game = player->getGame()) {
            route->context = game->getContext();
            route->generation = game->getContext()->captureTransitionGeneration();
            route->hadContext = true;
        }
    } catch (const std::bad_alloc &) {
        clearPath();
    }
}

void CPlayerController::onStepCommitted(std::shared_ptr<CCreature>, const Coords &coords) {
    if (movementSuspended) {
        return;
    }
    if (route && currentStep < route->steps.size() && route->steps[currentStep] == coords) {
        currentStep++;
        if (currentStep == route->steps.size()) {
            clearPath();
        } else if (currentStep > 1) {
            const auto previous = currentStep - 2;
            const auto next = route->nextOccurrence[previous];
            if (next == std::numeric_limits<std::size_t>::max())
                route->firstRemaining.erase(route->steps[previous]);
            else
                route->firstRemaining[route->steps[previous]] = next;
        }
    } else {
        clearPath();
    }
}

void CPlayerController::interrupt(std::shared_ptr<CCreature>) {
    if (!movementSuspended) {
        clearPath();
    }
}

void CPlayerController::onTurnEnded(std::shared_ptr<CCreature>) {}

std::pair<bool, Coords::Direction> CPlayerController::isOnPath(std::shared_ptr<CPlayer> player, Coords coords) {
    if (movementSuspended) {
        return std::make_pair(false, Coords::Direction::ZERO);
    }
    const auto map = player ? player->getMap() : nullptr;
    // The committed position precedes the route cursor while a turn awaits presentation or arrival hooks.
    const bool current = map && map->isMoving() ? hasCurrentRoute(player) : !isCompleted(player);
    if (current) {
        ++overlayLookupCount;
        const auto found = route->firstRemaining.find(map->normalizeCoords(coords));
        if (found != route->firstRemaining.end()) {
            const auto index = found->second;
            const auto previous = index ? route->steps[index - 1] : route->origin;
            const auto direction = map->getShortestDelta(previous, route->steps[index]);
            return std::make_pair(true, CUtil::getDirection(direction));
        }
    }
    return std::make_pair(false, Coords::Direction::ZERO);
}

bool CPlayerController::isCompleted(std::shared_ptr<CPlayer> player) {
    if (movementSuspended) {
        return true;
    }
    if (hasPendingPath(player))
        return false;
    if (route || target)
        clearPath();
    return true;
}

void CPlayerController::clearPath() {
    ++requestSerial;
    if (pendingSearch) {
        pendingSearch->request_stop();
        pendingSearch.reset();
    }
    target.reset();
    route.reset();
    currentStep = 0;
}

std::uint64_t CPlayerController::getRequestSerial() const { return requestSerial; }

std::uint64_t CPlayerController::getOverlayLookupCount() const { return overlayLookupCount; }

bool CPlayerController::hasCurrentRoute(std::shared_ptr<CPlayer> player) {
    if (!target || !route || !player || !player->getMap() || currentStep >= route->steps.size()) {
        return false;
    }
    auto map = player->getMap();
    if (route->map.lock() != map || route->player.lock() != player)
        return false;
    if (route->hadContext) {
        const auto context = route->context.lock();
        if (!context || !player->getGame() || player->getGame()->getContext() != context ||
            !context->isTransitionGenerationCurrent(route->generation))
            return false;
    }
    return true;
}

bool CPlayerController::hasPendingPath(std::shared_ptr<CPlayer> player) {
    if (!hasCurrentRoute(player))
        return false;
    const auto map = player->getMap();
    const auto expectedOrigin = currentStep ? route->steps[currentStep - 1] : route->origin;
    if (player->getCoords() != expectedOrigin)
        return false;
    auto normalized_target = map->normalizeCoords(*target);
    if (player->getCoords() == normalized_target || !map->canStep(normalized_target)) {
        return false;
    }
    auto next = map->normalizeCoords(route->steps[currentStep]);
    return next != player->getCoords() && map->canStep(next) &&
           contains_navigation_neighbor(map, player->getCoords(), next);
}

bool CPlayerController::canContinue(std::shared_ptr<CPlayer> player) { return hasPendingPath(player); }

CNavigationSearchResult CPlayerController::calculatePath(std::shared_ptr<CPlayer> player) {
    auto map = player->getMap();
    return map->getNavigationService()->findPathResult(map, player->getCoords(), *target);
}

vstd::task<bool> CFightController::controlAsync(std::shared_ptr<CCreature> me, std::shared_ptr<CCreature> opponent) {
    co_return control(std::move(me), std::move(opponent));
}

bool CFightController::control(std::shared_ptr<CCreature> me, std::shared_ptr<CCreature> opponent) {
    if (!me || !opponent) {
        return false;
    }
    vstd::logger::warning("Empty fight controller used!");
    return true;
}

void CFightController::start(std::shared_ptr<CCreature> me, std::shared_ptr<CCreature> opponent) {}

void CFightController::end(std::shared_ptr<CCreature> me, std::shared_ptr<CCreature> opponent) {}

bool CFightController::isCancelled(std::shared_ptr<CCreature> me, std::shared_ptr<CCreature> opponent) { return false; }

void CFightController::setOpponents(std::shared_ptr<CCreature> me,
                                    const std::vector<std::shared_ptr<CCreature>> &opponents) {}

std::shared_ptr<CCreature> CFightController::selectOpponent(std::shared_ptr<CCreature> me,
                                                            const std::vector<std::shared_ptr<CCreature>> &opponents,
                                                            std::shared_ptr<CCreature> opponent) {
    auto current = std::find(opponents.begin(), opponents.end(), opponent);
    if (current != opponents.end()) {
        return *current;
    }
    return opponents.empty() ? std::shared_ptr<CCreature>() : opponents.front();
}

void CPlayerFightController::start(std::shared_ptr<CCreature> me, std::shared_ptr<CCreature> opponent) {
    cancelled = false;
    // Discard any stale panel through its teardown path so its children are removed
    // from CGui instead of leaking when the shared_ptr is overwritten below.
    if (fightPanel) {
        fightPanel->close();
        fightPanel = nullptr;
    }
    encounterMap.reset();
    controlledCreature.reset();
    confirmedOpponent.reset();
    encounterGeneration = 0;
    hasEncounterGeneration = false;
    if (!me || !opponent || !me->getMap() || !me->getMap()->getGame()) {
        cancelled = true;
        return;
    }
    auto map = me->getMap();
    // Refuse to bind a panel to an opponent that is not present on the encounter map.
    // Use the same runtime-identity presence semantics the engine uses for combat
    // participants (CCreature step-combat predicate / CFightHandler is_registered_on_map);
    // a strict shared_ptr/game-map equality check would reject legitimate engine-initiated
    // fights (e.g. restored instances after save-load, or combat that resolves on the
    // source map while a scene transition to a new game map is pending).
    if (!CGameObject::sameRuntimeIdentity(map->getObjectByName(opponent->getName()), opponent)) {
        cancelled = true;
        return;
    }
    auto gui = map->getGame()->getGui();
    if (!gui) {
        cancelled = true;
        return;
    }
    encounterMap = map;
    controlledCreature = me;
    auto context = map->getGame()->getContext();
    encounterGeneration = context->captureTransitionGeneration();
    encounterBinding = map->getGame()->getMapBindingEpoch();
    hasEncounterGeneration = true;
    fightPanel = me->getGame()->createObject<CGameFightPanel>("fightPanel");
    fightPanel->resetCancellation();
    fightPanel->setEnemies({opponent});
    gui->pushChild(fightPanel);
}

bool CPlayerFightController::control(std::shared_ptr<CCreature> me, std::shared_ptr<CCreature> opponent) {
    auto game = me ? me->getGame() : nullptr;
    if (game && !game->getContext()->isActive()) {
        cancelled = true;
        return false;
    }
    auto task = controlAsync(std::move(me), std::move(opponent));
    try {
        return game ? game_async::wait(game->getContext()->spawnTask(std::move(task)),
                                       game->getGui() ? game_async::WaitMode::Frames : game_async::WaitMode::PostedWork)
                    : game_async::run(std::move(task), game_async::WaitMode::PostedWork);
    } catch (const vstd::task_cancelled &) {
        cancelled = true;
        return false;
    }
}

vstd::task<bool> CPlayerFightController::controlAsync(std::shared_ptr<CCreature> me,
                                                      std::shared_ptr<CCreature> opponent) {
    if (!me || !opponent || !me->getMap() || !me->getMap()->getGame()) {
        cancelled = true;
        co_return false;
    }
    if (hasCancelledContext(me)) {
        cancelled = true;
        co_return false;
    }
    confirmedOpponent.reset();
    const auto stop = co_await vstd::thisTaskStopToken();
    auto panel = fightPanel;
    const auto installed = me->getFightController();
    auto choice = co_await panel->selectActionAsync();
    const auto canAct = [&] {
        return !stop.stop_requested() && fightPanel == panel && me->getFightController() == installed &&
               !hasCancelledContext(me) && panel->canCommit(me, choice) &&
               me->getMap()->getObjectByName(choice.target->getName()) == choice.target;
    };
    bool valid = canAct();
    const bool present = valid && panel->canPresent();
    const bool selfTarget = present && choice.action->effectRoutesToCaster(choice.action->getEffect());
    if (present) {
        co_await panel->presentAttackAsync(selfTarget);
        valid = canAct();
    }
    if (!valid) {
        if (fightPanel == panel)
            cancelled = true;
        co_return false;
    }
    auto victim = selfTarget ? me : choice.target;
    const int beforeHp = present ? victim->getHp() : 0;
    confirmedOpponent = choice.target;
    me->useAction(choice.action, choice.target);
    if (present && fightPanel == panel && !hasCancelledContext(me)) {
        panel->recordHit(victim, beforeHp);
        if (me->isAlive() && choice.target->isAlive())
            co_await panel->presentHitAsync(victim);
    }
    co_return true;
}

void CPlayerFightController::end(std::shared_ptr<CCreature> me, std::shared_ptr<CCreature> opponent) {
    // Idempotent teardown: an already-closed/absent panel is a clean no-op.
    auto panel = fightPanel;
    fightPanel = nullptr;
    if (!panel) {
        return;
    }
    // close() detaches the panel from CGui through its own parent chain (getTopParent),
    // not through me/opponent/map, so it stays safe when the player is gone, the map
    // object was removed, the GUI was destroyed, or the active map has advanced past the
    // encounter (the same staleness hasCancelledContext()/the deferred guards tolerate).
    // Clearing fightPanel before this call keeps the member null on every path, including
    // if close() throws.
    panel->close();
}

bool CPlayerFightController::isCancelled(std::shared_ptr<CCreature> me, std::shared_ptr<CCreature> opponent) {
    if (cancelled || hasCancelledContext(me)) {
        cancelled = true;
        return true;
    }
    return false;
}

void CPlayerFightController::setOpponents(std::shared_ptr<CCreature> me,
                                          const std::vector<std::shared_ptr<CCreature>> &opponents) {
    if (const auto panel = fightPanel) {
        panel->setEnemies(opponents);
        if (!panel->getEnemy())
            panel->cancel();
    }
}

std::shared_ptr<CCreature>
CPlayerFightController::selectOpponent(std::shared_ptr<CCreature> me,
                                       const std::vector<std::shared_ptr<CCreature>> &opponents,
                                       std::shared_ptr<CCreature> opponent) {
    setOpponents(me, opponents);
    if (fightPanel && fightPanel->getEnemy()) {
        return fightPanel->getEnemy();
    }
    return CFightController::selectOpponent(me, opponents, opponent);
}

bool CPlayerFightController::hasCancelledContext(std::shared_ptr<CCreature> me) {
    auto startedMap = encounterMap.lock();
    auto controlled = controlledCreature.lock();
    if (!me || !startedMap || !controlled || controlled != me || me->getMap() != startedMap ||
        startedMap->getObjectByName(me->getName()) != me) {
        return true;
    }

    auto game = me->getGame();
    if (!game || game->getMap() != startedMap || game->getMapBindingEpoch() != encounterBinding) {
        return true;
    }
    auto context = game->getContext();
    if (hasEncounterGeneration && (!context || !context->isTransitionGenerationCurrent(encounterGeneration))) {
        return true;
    }

    auto gui = game->getGui();
    return !gui || !fightPanel || fightPanel->isCancelled() || gui->findChild(fightPanel) == nullptr;
}

namespace performance_guard {
void resetHealingItemSelectionProbe() { healingItemSelectionVisits = 0; }

std::size_t healingItemSelectionProbeCount() { return healingItemSelectionVisits.value_or(0); }

void disableHealingItemSelectionProbe() { healingItemSelectionVisits.reset(); }

void resetInteractionSelectionProbe() { interactionSelectionWork.emplace(); }

InteractionSelectionWork interactionSelectionProbeCounts() {
    return interactionSelectionWork.value_or(InteractionSelectionWork{});
}

void disableInteractionSelectionProbe() { interactionSelectionWork.reset(); }
} // namespace performance_guard
