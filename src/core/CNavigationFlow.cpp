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
#include "core/CNavigationFlow.h"
#include "core/CNavigation.h"
#include "core/CNavigationSearch.h"

#include <algorithm>
#include <array>
#include <atomic>
#include <limits>
#include <memory_resource>
#include <mutex>
#include <optional>
#include <stdexcept>
#include <utility>
#include <unordered_map>
#include <vector>

namespace {
constexpr std::size_t MAX_FIELDS = 32;
constexpr std::size_t MAX_CELLS = 1'000'000;
constexpr std::size_t MAX_WORK_PER_START = 25'000;
constexpr std::size_t POINT_EXPANSIONS = 4096;
constexpr std::size_t POINT_RECORDS = 4 * POINT_EXPANSIONS + 2;
constexpr std::size_t MAX_REVALIDATIONS_PER_START = MAX_CELLS;
constexpr std::uint32_t MAX_ROUTE_LENGTH = 100'000;
constexpr std::size_t NOT_QUEUED = std::numeric_limits<std::size_t>::max();
constexpr std::int64_t FLOW_INFINITE_COST = std::numeric_limits<std::int64_t>::max() / 4;

struct CellLimit {};
struct FlowStopped {};

struct FlowWork {
    std::size_t allowance;
    std::size_t consumed = 0;
    std::size_t revalidationAllowance;
    std::size_t revalidations = 0;
    std::stop_token stop;
};

struct Distance {
    std::int64_t cost = FLOW_INFINITE_COST;
    std::uint32_t hops = std::numeric_limits<std::uint32_t>::max();

    auto operator<=>(const Distance &) const = default;

    Distance preceding(std::int64_t movementCost) const {
        if (cost == FLOW_INFINITE_COST || cost > FLOW_INFINITE_COST - std::max<std::int64_t>(1, movementCost)) {
            return {};
        }
        return {cost + std::max<std::int64_t>(1, movementCost), hops + 1};
    }
};

struct FlowNode {
    Distance g;
    Distance rhs;
    Coords next;
    std::size_t heapIndex = NOT_QUEUED;
};

struct Counters {
    std::atomic<std::uint64_t> fieldsCreated = 0;
    std::atomic<std::uint64_t> fieldRebuilds = 0;
    std::atomic<std::uint64_t> incrementalRepairs = 0;
    std::atomic<std::uint64_t> expandedNodes = 0;
    std::atomic<std::uint64_t> cacheHits = 0;
    std::atomic<std::uint64_t> deferredRequests = 0;
    std::atomic<std::uint64_t> resourceLimits = 0;
    std::atomic<std::uint64_t> dynamicCellSamples = 0;
    std::atomic<std::uint64_t> dynamicCellRevalidations = 0;
    std::atomic<std::uint64_t> nodeLookups = 0;
    std::atomic<std::uint64_t> cellLookups = 0;
    std::atomic<std::uint64_t> heapComparisons = 0;
    std::atomic<std::uint64_t> batchRequests = 0;
    std::atomic<std::uint64_t> chunkHits = 0;
    std::atomic<std::uint64_t> pointRequests = 0;
    std::atomic<std::uint64_t> pointExpansions = 0;
    std::atomic<std::uint64_t> pointFallbacks = 0;
};

bool preferPointSearch(const CNavigationSnapshot &snapshot, std::span<const Coords> starts, Coords goal) {
    if (!snapshot.isFinite())
        return false;
    // At radius 112 an open diamond exceeds one start's entire reverse-search allowance.
    // Choose once for the group: splitting out the far actor can starve the remaining field.
    double longest = 0;
    double total = 0;
    for (auto start : starts) {
        if (!snapshot.isFiniteFor(start, goal))
            return false;
        const auto distance = snapshot.heuristic(start, goal);
        longest = std::max(longest, distance);
        total += distance;
        if (total > MAX_WORK_PER_START)
            return false;
    }
    return 2 * longest * (longest + 1) + 1 > MAX_WORK_PER_START && longest <= POINT_EXPANSIONS;
}

std::optional<CNavigationFlowResult> tryPointSearch(const std::shared_ptr<CNavigationSnapshot> &snapshot,
                                                    CNavigationSearchWorkspace &workspace, Coords start, Coords goal,
                                                    FlowWork &work, Counters &counters) {
    CNavigationSearchLimits limits;
    limits.maxExpansions = std::min(work.allowance, POINT_EXPANSIONS);
    limits.maxRecords = POINT_RECORDS;
    limits.maxPathLength = MAX_ROUTE_LENGTH;
    limits.stopToken = work.stop;
    limits.matchFlowOrder = true;
    const auto result = CNavigationSearch::findNextStep(snapshot, start, goal, &workspace, limits);
    work.consumed += result.statistics.expansions;
    ++counters.pointRequests;
    counters.pointExpansions += result.statistics.expansions;
    counters.expandedNodes += result.statistics.expansions;
    switch (result.status) {
    case CNavigationSearchStatus::Found:
        return CNavigationFlowResult{CNavigationFlowStatus::Complete, result.firstStep, result.cost};
    case CNavigationSearchStatus::Unreachable:
        return CNavigationFlowResult{CNavigationFlowStatus::Unreachable, start, 0};
    case CNavigationSearchStatus::Cancelled:
        throw FlowStopped{};
    default:
        ++counters.pointFallbacks;
        return std::nullopt;
    }
}

template <typename Callback>
void forEachNeighbor(const CNavigationSnapshot &snapshot, Coords coords, bool reverse, Callback &&callback) {
    const auto neighbors = snapshot.neighbors(coords, reverse);
    for (std::size_t i = 0; i < neighbors.count; ++i) {
        if (neighbors.cardinal[i] != coords) {
            callback(neighbors.cardinal[i]);
        }
    }
    for (auto neighbor : neighbors.connectors) {
        if (neighbor != coords) {
            callback(neighbor);
        }
    }
}

struct FlowField {
    std::weak_ptr<CMap> map;
    std::weak_ptr<CMapObject> target;
    std::uint64_t lastUse = 0;
    std::mutex mutex;
    std::shared_ptr<CNavigationSnapshot> snapshot;
    std::optional<CNavigationSnapshot::Reader> reader;
    Coords goal;
    bool initialized = false;
    using Nodes = std::pmr::unordered_map<Coords, FlowNode, CNavigationCoordsHash>;
    using NodeHandle = Nodes::value_type *;
    Nodes nodes;
    std::pmr::vector<NodeHandle> heap;
    std::pmr::unordered_map<Coords, CNavigationCell, CNavigationCoordsHash> dynamicCells;
    struct PointAnswer {
        Coords start;
        CNavigationFlowResult result;
    };
    std::pmr::vector<PointAnswer> pointAnswers;
    Coords pointGoal{0, 0, 0};
    std::uint64_t pointEpoch = 0;
    std::size_t nextAnswer = 0;
    Counters &counters;
    std::uint64_t nodeLookups = 0;
    std::uint64_t cellLookups = 0;
    std::uint64_t heapComparisons = 0;

    FlowField(std::pmr::memory_resource *resource, Counters &counters)
        : nodes(resource), heap(resource), dynamicCells(resource), pointAnswers(resource), counters(counters) {}

    void beginPoints(std::uint64_t epoch, Coords destination) {
        if (pointEpoch != epoch || pointGoal != destination) {
            pointAnswers.clear();
            nextAnswer = 0;
            pointEpoch = epoch;
            pointGoal = destination;
        }
    }

    void rememberPoint(Coords start, const CNavigationFlowResult &result) {
        constexpr std::size_t capacity = 64;
        if (pointAnswers.size() < capacity) {
            try {
                pointAnswers.push_back({start, result});
            } catch (const std::bad_alloc &) {
                // A completed route remains usable even if no space is left to remember it.
            }
        } else {
            pointAnswers[nextAnswer] = {start, result};
            nextAnswer = (nextAnswer + 1) % capacity;
        }
    }

    void releaseReader() {
        if (reader) {
            counters.chunkHits.fetch_add(reader->cacheHits(), std::memory_order_relaxed);
            reader.reset();
        }
    }

    void publishCounters() {
        releaseReader();
        if (nodeLookups)
            counters.nodeLookups.fetch_add(std::exchange(nodeLookups, 0), std::memory_order_relaxed);
        if (cellLookups)
            counters.cellLookups.fetch_add(std::exchange(cellLookups, 0), std::memory_order_relaxed);
        if (heapComparisons)
            counters.heapComparisons.fetch_add(std::exchange(heapComparisons, 0), std::memory_order_relaxed);
    }

    bool expired() const { return map.expired() || target.expired(); }

    void resetSearch() noexcept {
        // Allocation failure can interrupt propagation. Discard the entire search,
        // while the session ledger retains work already spent on this request.
        // clear() cannot allocate, unlike constructing an empty MSVC unordered_map.
        heap.clear();
        nodes.clear();
        dynamicCells.clear();
        pointAnswers.clear();
        nextAnswer = 0;
        releaseReader();
        snapshot.reset();
        initialized = false;
    }

    CNavigationCell cell(Coords coords) {
        ++cellLookups;
        if (snapshot->persistentCacheable()) {
            if (!reader)
                reader.emplace(*snapshot);
            return reader->cell(coords);
        }
        auto found = dynamicCells.find(coords);
        if (found != dynamicCells.end())
            return found->second;
        if (dynamicCells.size() >= MAX_CELLS)
            throw CellLimit{};
        const auto value = snapshot->cell(coords);
        dynamicCells.emplace(coords, value);
        ++counters.dynamicCellSamples;
        return value;
    }

    bool canStep(Coords coords) { return cell(coords).walkable; }

    bool revalidate(const std::shared_ptr<CNavigationSnapshot> &current, FlowWork &work) {
        if (dynamicCells.size() > work.revalidationAllowance - work.revalidations)
            return false;
        for (const auto &[coords, old] : dynamicCells) {
            if (work.revalidations % 256 == 0 && (work.stop.stop_requested() || !current->isCurrent()))
                return true;
            ++work.revalidations;
            ++counters.dynamicCellRevalidations;
            const auto value = current->cell(coords);
            if (value.walkable != old.walkable || value.cost != old.cost) {
                resetSearch();
                break;
            }
        }
        return true;
    }

    NodeHandle findNode(Coords coords) {
        ++nodeLookups;
        const auto found = nodes.find(coords);
        return found == nodes.end() ? nullptr : std::addressof(*found);
    }

    NodeHandle addNode(Coords coords) {
        if (nodes.size() >= MAX_CELLS) {
            throw CellLimit{};
        }
        ++nodeLookups;
        return std::addressof(*nodes.try_emplace(coords).first);
    }

    NodeHandle nodeAt(Coords coords) {
        const auto found = findNode(coords);
        return found ? found : addNode(coords);
    }

    static Distance key(NodeHandle entry) { return std::min(entry->second.g, entry->second.rhs); }

    bool before(NodeHandle left, NodeHandle right) {
        ++heapComparisons;
        const auto leftKey = key(left);
        const auto rightKey = key(right);
        return leftKey < rightKey || (leftKey == rightKey && left->first < right->first);
    }

    void swapHeap(std::size_t left, std::size_t right) {
        std::swap(heap[left], heap[right]);
        heap[left]->second.heapIndex = left;
        heap[right]->second.heapIndex = right;
    }

    void fixHeap(std::size_t index) {
        while (index > 0 && before(heap[index], heap[(index - 1) / 2])) {
            const auto parent = (index - 1) / 2;
            swapHeap(index, parent);
            index = parent;
        }
        while (index * 2 + 1 < heap.size()) {
            auto child = index * 2 + 1;
            if (child + 1 < heap.size() && before(heap[child + 1], heap[child])) {
                ++child;
            }
            if (!before(heap[child], heap[index])) {
                break;
            }
            swapHeap(index, child);
            index = child;
        }
    }

    void removeQueued(NodeHandle entry) {
        auto &node = entry->second;
        const auto index = node.heapIndex;
        if (index == NOT_QUEUED) {
            return;
        }
        swapHeap(index, heap.size() - 1);
        heap.pop_back();
        node.heapIndex = NOT_QUEUED;
        if (index < heap.size()) {
            fixHeap(index);
        }
    }

    void refreshQueue(NodeHandle entry) {
        auto &node = entry->second;
        if (node.g == node.rhs) {
            removeQueued(entry);
        } else if (node.heapIndex == NOT_QUEUED) {
            heap.push_back(entry);
            node.heapIndex = heap.size() - 1;
            fixHeap(node.heapIndex);
        } else {
            fixHeap(node.heapIndex);
        }
    }

    void updateVertex(Coords coords) {
        const bool passable = canStep(coords);
        auto entry = findNode(coords);
        if (!passable && !entry) {
            return;
        }
        if (!entry)
            entry = addNode(coords);
        auto &node = entry->second;
        node.rhs = {};
        node.next = coords;
        if (passable && coords == goal) {
            node.rhs = {0, 0};
        } else if (passable) {
            forEachNeighbor(*snapshot, coords, false, [&](Coords successor) {
                const auto found = findNode(successor);
                if (!found) {
                    return;
                }
                const auto destination = cell(successor);
                if (!destination.walkable)
                    return;
                const auto candidate =
                    found->second.g.preceding(snapshot->stepCost(coords, successor, destination.cost));
                if (candidate < node.rhs) {
                    node.rhs = candidate;
                    node.next = successor;
                }
            });
        }
        refreshQueue(entry);
    }

    void updatePredecessors(Coords coords) {
        forEachNeighbor(*snapshot, coords, true, [&](Coords predecessor) { updateVertex(predecessor); });
    }

    void synchronize(const std::shared_ptr<CNavigationSnapshot> &current, Coords newGoal, Counters &counters,
                     std::stop_token stop) {
        if (!initialized) {
            snapshot = current;
            goal = newGoal;
            initialized = true;
            ++counters.fieldRebuilds;
            updateVertex(goal);
            return;
        }
        const auto oldGoal = goal;
        const auto oldEpoch = snapshot->epoch();
        if (oldEpoch != current->epoch()) {
            auto changes = current->changesSince(oldEpoch);
            if (!changes || changes->size() > MAX_WORK_PER_START) {
                resetSearch();
                synchronize(current, newGoal, counters, stop);
                return;
            }
            snapshot = current;
            goal = newGoal;
            ++counters.incrementalRepairs;
            std::size_t changedCount = 0;
            for (auto changed : *changes) {
                if (changedCount++ % 256 == 0 && (stop.stop_requested() || !current->isCurrent()))
                    throw FlowStopped{};
                changed = current->normalize(changed);
                updateVertex(changed);
                // Costs belong to the destination of each original edge.
                updatePredecessors(changed);
            }
        } else {
            snapshot = current;
            goal = newGoal;
        }
        if (oldGoal != goal) {
            ++counters.incrementalRepairs;
            updateVertex(oldGoal);
            updateVertex(goal);
        }
    }

    CNavigationFlowResult solve(const std::shared_ptr<CNavigationSnapshot> &current, Coords start, Coords newGoal,
                                FlowWork &work, Counters &counters, bool &prepared) {
        if (work.stop.stop_requested() || !current->isCurrent()) {
            return {CNavigationFlowStatus::Cancelled, start, 0};
        }
        if (!prepared) {
            if (!current->persistentCacheable()) {
                if (snapshot && snapshot->persistentCacheable()) {
                    resetSearch();
                } else if (snapshot && snapshot->epoch() != current->epoch()) {
                    const auto changes = current->changesSince(snapshot->epoch());
                    if (!changes || changes->size() > MAX_WORK_PER_START)
                        resetSearch();
                }
                if (!revalidate(current, work)) {
                    if (work.stop.stop_requested() || !current->isCurrent()) {
                        resetSearch();
                        return {CNavigationFlowStatus::Cancelled, start, 0};
                    }
                    ++counters.deferredRequests;
                    return {CNavigationFlowStatus::Deferred, start, 0};
                }
                if (work.stop.stop_requested() || !current->isCurrent()) {
                    resetSearch();
                    return {CNavigationFlowStatus::Cancelled, start, 0};
                }
            } else if (!dynamicCells.empty()) {
                resetSearch();
            }
            synchronize(current, newGoal, counters, work.stop);
            prepared = current->persistentCacheable();
        }
        if (!current->persistentCacheable() && (!canStep(start) || !canStep(newGoal))) {
            if (work.stop.stop_requested() || !current->isCurrent()) {
                resetSearch();
                return {CNavigationFlowStatus::Cancelled, start, 0};
            }
            return {CNavigationFlowStatus::Unreachable, start, 0};
        }
        const auto startEntry = nodeAt(start);
        auto &startNode = startEntry->second;
        while (!heap.empty() && (key(heap.front()) < key(startEntry) || startNode.g != startNode.rhs)) {
            if (work.consumed >= work.allowance) {
                if (work.stop.stop_requested() || !current->isCurrent()) {
                    resetSearch();
                    return {CNavigationFlowStatus::Cancelled, start, 0};
                }
                ++counters.deferredRequests;
                return {CNavigationFlowStatus::Deferred, start, 0};
            }
            if ((work.consumed % 256 == 0) && (work.stop.stop_requested() || !current->isCurrent())) {
                resetSearch();
                return {CNavigationFlowStatus::Cancelled, start, 0};
            }
            ++work.consumed;
            ++counters.expandedNodes;
            const auto entry = heap.front();
            const auto coords = entry->first;
            removeQueued(entry);
            auto &node = entry->second;
            if (node.g > node.rhs) {
                node.g = node.rhs;
                updatePredecessors(coords);
            } else {
                node.g = {};
                updateVertex(coords);
                updatePredecessors(coords);
            }
        }
        if (work.stop.stop_requested() || !current->isCurrent()) {
            resetSearch();
            return {CNavigationFlowStatus::Cancelled, start, 0};
        }
        if (startNode.g != startNode.rhs) {
            // A consistent queue cannot be empty while its start is inconsistent.
            // Never turn an unfinished state into a movement command.
            ++counters.deferredRequests;
            return {CNavigationFlowStatus::Deferred, start, 0};
        }
        if (startNode.g.cost == FLOW_INFINITE_COST) {
            return {CNavigationFlowStatus::Unreachable, start, 0};
        }
        if (startNode.g.hops > MAX_ROUTE_LENGTH) {
            ++counters.resourceLimits;
            return {CNavigationFlowStatus::ResourceLimit, start, 0};
        }
        return {CNavigationFlowStatus::Complete, startNode.next, startNode.g.cost};
    }
};
} // namespace

struct CNavigationFlow::Impl {
    struct WorkKey {
        const CMapObject *target = nullptr;
        Coords start;
        bool operator==(const WorkKey &) const = default;
    };
    struct WorkHash {
        std::size_t operator()(const WorkKey &key) const noexcept {
            return CNavigationCoordsHash{}(key.start) ^ (std::hash<const CMapObject *>{}(key.target) << 1);
        }
    };
    struct WorkCounter {
        std::weak_ptr<CMapObject> target;
        std::size_t charged = 0;
        std::size_t revalidations = 0;
        explicit WorkCounter(const std::shared_ptr<CMapObject> &target) : target(target) {}
    };
    struct MapWork {
        std::weak_ptr<CMap> map;
        std::int64_t turn;
        std::pmr::unordered_map<WorkKey, std::shared_ptr<WorkCounter>, WorkHash> starts;
        MapWork(std::pmr::memory_resource *resource, const std::shared_ptr<CMap> &map, std::int64_t turn)
            : map(map), turn(turn), starts(resource) {}
    };
    struct WorkTicket {
        Impl *owner;
        std::shared_ptr<WorkCounter> counter;
        FlowWork work;
        WorkTicket(Impl *owner, std::shared_ptr<WorkCounter> counter, std::size_t allowance,
                   std::size_t revalidationAllowance)
            : owner(owner), counter(std::move(counter)), work{allowance, 0, revalidationAllowance} {}
        WorkTicket(const WorkTicket &) = delete;
        WorkTicket &operator=(const WorkTicket &) = delete;
        ~WorkTicket() {
            std::lock_guard lock(owner->ledgerMutex);
            counter->charged -= work.allowance - work.consumed;
            counter->revalidations -= work.revalidationAllowance - work.revalidations;
        }
    };

    Impl(std::shared_ptr<CNavigationBudget> resource, std::size_t maxCellRevalidations)
        : budget(std::move(resource)), workLedger(std::in_place, budget.get()),
          maxCellRevalidations(std::min(MAX_REVALIDATIONS_PER_START, maxCellRevalidations)) {}

    std::shared_ptr<CNavigationBudget> budget;
    mutable std::mutex mutex;
    std::mutex ledgerMutex;
    std::array<std::shared_ptr<FlowField>, MAX_FIELDS> fields;
    std::optional<std::pmr::unordered_map<const CMap *, MapWork>> workLedger;
    std::atomic_bool stopped = false;
    std::size_t ledgerEntries = 0;
    std::uint64_t clock = 0;
    Counters counters;
    const std::size_t maxCellRevalidations;

    WorkTicket grantWork(const std::shared_ptr<CMap> &map, const std::shared_ptr<CMapObject> &target, Coords start,
                         std::int64_t turn) {
        std::lock_guard lock(ledgerMutex);
        if (stopped.load(std::memory_order_acquire))
            throw FlowStopped{};
        auto &ledger = *workLedger;
        auto found = ledger.find(map.get());
        if (found != ledger.end() && (found->second.map.lock() != map || found->second.turn != turn)) {
            ledgerEntries -= found->second.starts.size();
            ledger.erase(found);
            found = ledger.end();
        }
        if (found == ledger.end()) {
            for (auto it = ledger.begin(); it != ledger.end();) {
                if (it->second.map.expired()) {
                    ledgerEntries -= it->second.starts.size();
                    it = ledger.erase(it);
                } else {
                    ++it;
                }
            }
            found = ledger.try_emplace(map.get(), budget.get(), map, turn).first;
        }
        auto &starts = found->second.starts;
        const WorkKey key{target.get(), start};
        auto entry = starts.find(key);
        if (entry != starts.end() && entry->second->target.lock() != target) {
            starts.erase(entry);
            --ledgerEntries;
            entry = starts.end();
        }
        if (entry == starts.end()) {
            if (ledgerEntries >= MAX_CELLS) {
                throw CellLimit{};
            }
            auto counter = std::allocate_shared<WorkCounter>(CNavigationAllocator<WorkCounter>(budget), target);
            entry = starts.emplace(key, std::move(counter)).first;
            ++ledgerEntries;
        }
        auto counter = entry->second;
        const auto allowance = MAX_WORK_PER_START - counter->charged;
        const auto revalidationAllowance = maxCellRevalidations - counter->revalidations;
        // Reserve before releasing the short ledger lock. Even cache clearing
        // during an active request cannot grant another field the same work.
        counter->charged += allowance;
        counter->revalidations += revalidationAllowance;
        return WorkTicket(this, std::move(counter), allowance, revalidationAllowance);
    }

    std::shared_ptr<FlowField> findField(const std::shared_ptr<CMap> &map, const std::shared_ptr<CMapObject> &target) {
        std::lock_guard lock(mutex);
        if (stopped.load(std::memory_order_acquire))
            return {};
        std::shared_ptr<FlowField> *slot = nullptr;
        for (auto &field : fields) {
            if (field && field->expired()) {
                field.reset();
            }
            if (field && field->map.lock() == map && field->target.lock() == target) {
                field->lastUse = ++clock;
                ++counters.cacheHits;
                return field;
            }
            if (!field) {
                slot = &field;
            }
        }
        if (!slot) {
            for (auto &field : fields) {
                if (field.use_count() == 1 && (!slot || field->lastUse < (*slot)->lastUse)) {
                    slot = &field;
                }
            }
        }
        if (!slot) {
            return {};
        }
        slot->reset();
        auto field = std::allocate_shared<FlowField>(CNavigationAllocator<FlowField>(budget), budget.get(), counters);
        field->map = map;
        field->target = target;
        field->lastUse = ++clock;
        *slot = field;
        ++counters.fieldsCreated;
        return field;
    }

    void evictUnpinned(const FlowField *keep = nullptr) {
        std::lock_guard lock(mutex);
        for (auto &field : fields) {
            if (field && field.get() != keep && field.use_count() == 1) {
                field.reset();
            }
        }
    }

    bool evictOldestUnused() {
        std::lock_guard lock(mutex);
        std::shared_ptr<FlowField> *oldest = nullptr;
        for (auto &field : fields) {
            if (field && field.use_count() == 1 && (!oldest || field->lastUse < (*oldest)->lastUse)) {
                oldest = &field;
            }
        }
        if (!oldest) {
            return false;
        }
        oldest->reset();
        return true;
    }
};

CNavigationFlow::CNavigationFlow(std::shared_ptr<CNavigationBudget> budget, std::size_t maxCellRevalidations)
    : allocationBudget(std::move(budget)) {
    impl = std::allocate_shared<Impl>(CNavigationAllocator<Impl>(allocationBudget), allocationBudget,
                                      maxCellRevalidations);
}

CNavigationFlow::~CNavigationFlow() = default;

CNavigationFlowResult CNavigationFlow::nextStep(const std::shared_ptr<CNavigationSnapshot> &snapshot,
                                                const std::shared_ptr<CMap> &map,
                                                const std::shared_ptr<CMapObject> &target, Coords start, Coords goal,
                                                std::int64_t turn) {
    CNavigationFlowResult result;
    nextSteps(snapshot, map, target, std::span<const Coords>(&start, 1), goal, turn,
              std::span<CNavigationFlowResult>(&result, 1));
    return result;
}

void CNavigationFlow::nextSteps(const std::shared_ptr<CNavigationSnapshot> &snapshot, const std::shared_ptr<CMap> &map,
                                const std::shared_ptr<CMapObject> &target, std::span<const Coords> starts, Coords goal,
                                std::int64_t turn, std::span<CNavigationFlowResult> results, std::stop_token stop) {
    if (starts.size() != results.size())
        throw std::invalid_argument("Navigation start and result counts must match");
    for (std::size_t i = 0; i < starts.size(); ++i)
        results[i] = {CNavigationFlowStatus::Deferred, starts[i], 0};
    if (starts.empty())
        return;
    bool normalizable = false;
    const auto cancelAll = [&]() {
        for (std::size_t i = 0; i < starts.size(); ++i)
            results[i] = {CNavigationFlowStatus::Cancelled, normalizable ? snapshot->normalize(starts[i]) : starts[i],
                          0};
    };
    if (impl->stopped.load(std::memory_order_acquire) || stop.stop_requested() || !snapshot || !map || !target ||
        snapshot->budget() != allocationBudget ||
        snapshot->ownerIdentity() != reinterpret_cast<std::uintptr_t>(map.get()) || !snapshot->isCurrent()) {
        cancelAll();
        return;
    }
    normalizable = true;
    goal = snapshot->normalize(goal);
    const auto cancelled = [&]() {
        return stop.stop_requested() || impl->stopped.load(std::memory_order_acquire) || !snapshot->isCurrent();
    };
    std::shared_ptr<FlowField> field;
    std::unique_lock<std::mutex> fieldLock;
    struct Publish {
        std::shared_ptr<FlowField> &field;
        std::unique_lock<std::mutex> &lock;
        ~Publish() {
            if (field && lock.owns_lock())
                field->publishCounters();
        }
    } publish{field, fieldLock};
    bool attemptedField = false;
    bool prepared = false;
    std::optional<CNavigationSearchWorkspace> pointWorkspace;
    auto unavailable = CNavigationFlowStatus::Deferred;
    std::optional<bool> goalPassable;
    for (std::size_t i = 0; i < starts.size(); ++i) {
        if (cancelled()) {
            cancelAll();
            return;
        }
        const auto start = snapshot->normalize(starts[i]);
        results[i].step = start;
        if (start == goal) {
            results[i] = {CNavigationFlowStatus::Complete, start, 0};
            continue;
        }
        bool solving = false;
        try {
            if (snapshot->persistentCacheable()) {
                if (!snapshot->canStep(start)) {
                    results[i] = {CNavigationFlowStatus::Unreachable, start, 0};
                    continue;
                }
                if (!goalPassable)
                    goalPassable = snapshot->canStep(goal);
                if (!*goalPassable) {
                    results[i] = {CNavigationFlowStatus::Unreachable, start, 0};
                    continue;
                }
            }
            if (!attemptedField) {
                attemptedField = true;
                field = impl->findField(map, target);
                if (field) {
                    fieldLock = std::unique_lock(field->mutex);
                    ++impl->counters.batchRequests;
                    if ((!field->initialized || field->goal != goal) && preferPointSearch(*snapshot, starts, goal)) {
                        field->beginPoints(snapshot->epoch(), goal);
                        pointWorkspace.emplace();
                    }
                }
            }
            if (!field) {
                results[i] = {unavailable, start, 0};
                if (unavailable == CNavigationFlowStatus::Deferred)
                    ++impl->counters.deferredRequests;
                else
                    ++impl->counters.resourceLimits;
                continue;
            }
            solving = true;
            if (pointWorkspace) {
                const auto prior = std::ranges::find(field->pointAnswers, start, &FlowField::PointAnswer::start);
                if (prior != field->pointAnswers.end()) {
                    results[i] = prior->result;
                    continue;
                }
            }
            auto work = impl->grantWork(map, target, start, turn);
            work.work.stop = stop;
            if (pointWorkspace && work.work.allowance) {
                if (auto step = tryPointSearch(snapshot, *pointWorkspace, start, goal, work.work, impl->counters)) {
                    field->rememberPoint(start, *step);
                    results[i] = *step;
                    continue;
                }
                // Release scratch before resuming the persistent field with the remaining allowance.
                pointWorkspace.reset();
            }
            results[i] = field->solve(snapshot, start, goal, work.work, impl->counters, prepared);
        } catch (const std::bad_alloc &) {
            if (solving && fieldLock.owns_lock()) {
                field->resetSearch();
                prepared = false;
            }
            if (cancelled()) {
                cancelAll();
                return;
            }
            impl->evictUnpinned(field.get());
            unavailable = CNavigationFlowStatus::ResourceLimit;
            ++impl->counters.resourceLimits;
            results[i] = {CNavigationFlowStatus::ResourceLimit, start, 0};
        } catch (const CellLimit &) {
            if (fieldLock.owns_lock())
                field->resetSearch();
            prepared = false;
            ++impl->counters.resourceLimits;
            results[i] = {CNavigationFlowStatus::ResourceLimit, start, 0};
        } catch (const FlowStopped &) {
            if (fieldLock.owns_lock())
                field->resetSearch();
            cancelAll();
            return;
        } catch (const std::exception &) {
            if (cancelled()) {
                if (fieldLock.owns_lock())
                    field->resetSearch();
                cancelAll();
                return;
            }
            throw;
        }
    }
    if (cancelled())
        cancelAll();
}

void CNavigationFlow::clear() {
    std::lock_guard lock(impl->mutex);
    for (auto &field : impl->fields) {
        field.reset();
    }
}

void CNavigationFlow::shutdown() {
    impl->stopped.store(true, std::memory_order_release);
    clear();
    std::lock_guard lock(impl->ledgerMutex);
    impl->workLedger.reset();
    impl->ledgerEntries = 0;
}

bool CNavigationFlow::evictUnused() { return impl->evictOldestUnused(); }

std::size_t CNavigationFlow::cacheSize() const {
    std::lock_guard lock(impl->mutex);
    return static_cast<std::size_t>(std::count_if(impl->fields.begin(), impl->fields.end(),
                                                  [](const auto &field) { return field && !field->expired(); }));
}

CNavigationFlowStatistics CNavigationFlow::statistics() const {
    const auto &counters = impl->counters;
    return {
        counters.fieldsCreated.load(),   counters.fieldRebuilds.load(),      counters.incrementalRepairs.load(),
        counters.expandedNodes.load(),   counters.cacheHits.load(),          counters.deferredRequests.load(),
        counters.resourceLimits.load(),  counters.dynamicCellSamples.load(), counters.dynamicCellRevalidations.load(),
        counters.nodeLookups.load(),     counters.cellLookups.load(),        counters.heapComparisons.load(),
        counters.batchRequests.load(),   counters.chunkHits.load(),          counters.pointRequests.load(),
        counters.pointExpansions.load(), counters.pointFallbacks.load()};
}
