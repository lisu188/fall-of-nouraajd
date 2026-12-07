#include "core/CNavigation.h"
#include "core/CNavigationFlow.h"

#include <chrono>
#include <cstdlib>
#include <iomanip>
#include <iostream>
#include <queue>
#include <stdexcept>
#include <string>
#include <tuple>

struct ProfileEdge {
    Coords from;
    Coords to;
    int fee;
};

class CMap {
  public:
    int width = 64;
    int height = 64;
    bool persistent = true;
    bool wrap = false;
    bool active = true;
    std::uint64_t revision = 1;
    std::uint64_t topologyRevision = 1;
    std::vector<CNavigationCell> cells;
    std::vector<ProfileEdge> edges;
    std::vector<std::pair<std::uint64_t, Coords>> changes;
    mutable std::uint64_t cellProbes = 0;

    CMap() : cells(width * height, {true, 1}) {}

    int index(Coords c) const {
        return c.z == 0 && c.x >= 0 && c.x < width && c.y >= 0 && c.y < height ? c.y * width + c.x : -1;
    }

    Coords coords(int index) const { return {index % width, index / width, 0}; }

    void edit(Coords c, CNavigationCell value, bool versioned = true) {
        cells.at(index(c)) = value;
        if (versioned)
            changes.push_back({++revision, c});
    }
};

class CMapObject {};

struct CNavigationSnapshot::Data {
    std::shared_ptr<CNavigationBudget> resource;
    std::weak_ptr<CMap> map;
    std::uint64_t revision;
    std::vector<CNavigationCell> frozen;
    std::map<Coords, std::vector<Coords>> incoming;
    std::map<Coords, std::vector<Coords>> outgoing;
    std::map<std::pair<Coords, Coords>, int> fees;
};

CNavigationSnapshot::CNavigationSnapshot(std::shared_ptr<CNavigationBudget> budget, std::shared_ptr<CMap> map,
                                         std::weak_ptr<CNavigationService>)
    : data(std::make_unique<Data>()) {
    data->resource = std::move(budget);
    data->map = map;
    data->revision = map->revision;
    data->frozen = map->cells;
    for (auto edge : map->edges) {
        data->outgoing[edge.from].push_back(edge.to);
        data->incoming[edge.to].push_back(edge.from);
        auto [it, inserted] = data->fees.emplace(std::pair(edge.from, edge.to), edge.fee);
        if (!inserted)
            it->second = std::min(it->second, edge.fee);
    }
}

CNavigationSnapshot::~CNavigationSnapshot() = default;

Coords CNavigationSnapshot::normalize(Coords c) const {
    const auto map = data->map.lock();
    if (map && map->wrap) {
        c.x = (c.x % map->width + map->width) % map->width;
        c.y = (c.y % map->height + map->height) % map->height;
    }
    return c;
}

CNavigationCell CNavigationSnapshot::cell(Coords c) const {
    const auto map = data->map.lock();
    if (!map)
        return {};
    ++map->cellProbes;
    const int index = map->index(normalize(c));
    return index < 0 ? CNavigationCell{} : (map->persistent ? data->frozen[index] : map->cells[index]);
}

bool CNavigationSnapshot::canStep(Coords c) const { return cell(c).walkable; }
int CNavigationSnapshot::movementCost(Coords c) const { return cell(c).cost; }

std::int64_t CNavigationSnapshot::stepCost(Coords from, Coords to) const {
    return stepCost(from, to, movementCost(to));
}

std::int64_t CNavigationSnapshot::stepCost(Coords from, Coords to, int terrain) const {
    auto it = data->fees.find({normalize(from), normalize(to)});
    return static_cast<std::int64_t>(std::max(1, terrain)) + (it == data->fees.end() ? 0 : it->second - 1);
}

CNavigationNeighbors CNavigationSnapshot::neighbors(Coords c, bool reverse) const {
    c = normalize(c);
    CNavigationNeighbors result;
    for (auto delta : {EAST, WEST, SOUTH, NORTH}) {
        auto next = normalize(c + delta);
        if (std::find(result.cardinal.begin(), result.cardinal.begin() + result.count, next) ==
            result.cardinal.begin() + result.count)
            result.cardinal[result.count++] = next;
    }
    const auto &edges = reverse ? data->incoming : data->outgoing;
    if (auto it = edges.find(c); it != edges.end())
        result.connectors = it->second;
    return result;
}

bool CNavigationSnapshot::isCurrent() const {
    auto map = data->map.lock();
    return map && map->active && map->revision == data->revision;
}

bool CNavigationSnapshot::persistentCacheable() const {
    auto map = data->map.lock();
    return map && map->persistent;
}

std::uint64_t CNavigationSnapshot::epoch() const { return data->revision; }
std::uintptr_t CNavigationSnapshot::ownerIdentity() const {
    return reinterpret_cast<std::uintptr_t>(data->map.lock().get());
}
std::shared_ptr<CNavigationBudget> CNavigationSnapshot::budget() const { return data->resource; }

std::optional<std::pmr::vector<Coords>> CNavigationSnapshot::changesSince(std::uint64_t old) const {
    auto map = data->map.lock();
    if (!map || old < map->topologyRevision)
        return std::nullopt;
    std::pmr::vector<Coords> result(data->resource.get());
    for (auto [revision, c] : map->changes)
        if (revision > old && revision <= data->revision)
            result.push_back(c);
    return result;
}

using Cost = std::int64_t;
constexpr Cost INFINITY_COST = std::numeric_limits<Cost>::max() / 4;

struct Oracle {
    std::vector<Cost> distances;
    std::vector<std::vector<std::pair<int, Cost>>> outgoing;
};

Oracle oracle(const CMap &map, Coords goal) {
    Oracle result;
    const int count = map.width * map.height;
    result.distances.assign(count, INFINITY_COST);
    result.outgoing.resize(count);
    std::vector<std::vector<std::pair<int, Cost>>> reverse(count);
    for (int from = 0; from < count; ++from) {
        if (!map.cells[from].walkable)
            continue;
        auto c = map.coords(from);
        std::vector<Coords> targets;
        for (auto delta : {Coords(1, 0, 0), Coords(-1, 0, 0), Coords(0, 1, 0), Coords(0, -1, 0)}) {
            auto next = c + delta;
            if (map.wrap) {
                next.x = (next.x % map.width + map.width) % map.width;
                next.y = (next.y % map.height + map.height) % map.height;
            }
            targets.push_back(next);
        }
        for (const auto &edge : map.edges)
            if (edge.from == c)
                targets.push_back(edge.to);
        for (auto next : targets) {
            const int to = map.index(next);
            if (to < 0 || !map.cells[to].walkable || to == from)
                continue;
            int fee = 1;
            bool connector = false;
            for (const auto &edge : map.edges)
                if (edge.from == c && edge.to == next) {
                    fee = connector ? std::min(fee, edge.fee) : edge.fee;
                    connector = true;
                }
            const Cost weight = static_cast<Cost>(std::max(1, map.cells[to].cost)) + fee - 1;
            result.outgoing[from].push_back({to, weight});
            reverse[to].push_back({from, weight});
        }
    }
    auto index = map.index(goal);
    if (index < 0 || !map.cells[index].walkable)
        return result;
    std::priority_queue<std::pair<Cost, int>, std::vector<std::pair<Cost, int>>, std::greater<>> queue;
    result.distances[index] = 0;
    queue.push({0, index});
    while (!queue.empty()) {
        auto [cost, at] = queue.top();
        queue.pop();
        if (cost != result.distances[at])
            continue;
        for (auto [previous, weight] : reverse[at])
            if (cost + weight < result.distances[previous]) {
                result.distances[previous] = cost + weight;
                queue.push({cost + weight, previous});
            }
    }
    return result;
}

void require(bool condition, const std::string &message) {
    if (!condition)
        throw std::runtime_error(message);
}

void checkResult(const CMap &map, const Oracle &expected, Coords start, Coords goal,
                 const CNavigationFlowResult &result) {
    const int index = map.index(start);
    const Cost wanted = expected.distances.at(index);
    if (wanted == INFINITY_COST) {
        require(result.status == CNavigationFlowStatus::Unreachable && result.step == start,
                "unreachable oracle mismatch");
        return;
    }
    require(result.status == CNavigationFlowStatus::Complete && result.cost == wanted,
            "complete status or minimum cost differs from Dijkstra");
    if (start == goal) {
        require(result.step == start, "arrival step changed");
        return;
    }
    const int to = map.index(result.step);
    bool legal = false;
    for (auto [next, cost] : expected.outgoing[index])
        if (next == to && expected.distances[next] != INFINITY_COST && cost + expected.distances[next] == wanted)
            legal = true;
    require(legal, "first step is absent or not on an optimal route");
}

void query(CNavigationFlow &flow, const std::shared_ptr<CNavigationSnapshot> &snapshot,
           const std::shared_ptr<CMap> &map, const std::shared_ptr<CMapObject> &target,
           const std::vector<Coords> &starts, Coords goal, std::int64_t turn,
           std::vector<CNavigationFlowResult> &results, bool batch) {
#ifdef PURSUIT_HAS_BATCH
    if (batch) {
        flow.nextSteps(snapshot, map, target, starts, goal, turn, results);
        return;
    }
#else
    require(!batch, "batch mode unavailable for this source");
#endif
    for (std::size_t i = 0; i < starts.size(); ++i)
        results[i] = flow.nextStep(snapshot, map, target, starts[i], goal, turn);
}

std::uint64_t hashResult(std::uint64_t hash, const CNavigationFlowResult &result) {
    for (auto value : {static_cast<std::uint64_t>(result.status), static_cast<std::uint64_t>(result.cost),
                       static_cast<std::uint64_t>(result.step.x), static_cast<std::uint64_t>(result.step.y),
                       static_cast<std::uint64_t>(result.step.z)})
        hash = (hash ^ value) * 1099511628211ULL;
    return hash;
}

void run(const std::string &scenario, int chasers, bool batch) {
    auto map = std::make_shared<CMap>();
    auto target = std::make_shared<CMapObject>();
    auto budget = std::make_shared<CNavigationBudget>();
    Coords goal(map->width - 1, map->height - 1, 0);
    const bool weighted = scenario == "weighted_maze" || scenario == "directed_connectors";
    if (weighted) {
        for (int y = 0; y < map->height; ++y)
            for (int x = 0; x < map->width; ++x) {
                auto &cell = map->cells[y * map->width + x];
                cell.cost = 1 + ((x * 7 + y * 11) % 5);
                if (x % 8 == 4 && y != (x / 8 % 2 == 0 ? 2 : map->height - 3))
                    cell.walkable = false;
            }
    }
    if (scenario == "directed_connectors") {
        map->edges = {{{1, 1, 0}, {62, 62, 0}, 7}, {{62, 62, 0}, {1, 1, 0}, 100}, {{10, 4, 0}, {50, 50, 0}, 3}};
    }
    if (scenario == "dynamic_provider")
        map->persistent = false;
    std::vector<Coords> starts;
    for (int i = 0; static_cast<int>(starts.size()) < chasers && i < map->width * map->height; ++i) {
        const auto c = map->coords((i * 37) % (map->width * map->height));
        if (map->cells[map->index(c)].walkable && c != goal)
            starts.push_back(c);
    }
    require(static_cast<int>(starts.size()) == chasers, "insufficient unique starts");
    CNavigationFlow flow(budget);
    auto snapshot = std::make_shared<CNavigationSnapshot>(budget, map, std::weak_ptr<CNavigationService>{});
    std::vector<CNavigationFlowResult> results(starts.size());
    if (scenario != "cold_field") {
        query(flow, snapshot, map, target, starts, goal, -1, results, batch);
        const auto initialOracle = oracle(*map, goal);
        for (std::size_t i = 0; i < starts.size(); ++i)
            checkResult(*map, initialOracle, starts[i], goal, results[i]);
    }
    const auto before = flow.statistics();
    const auto beforeProbes = map->cellProbes;
    const int turns = scenario == "cold_field"         ? 1
                      : scenario == "warm_stationary"  ? 64
                      : scenario == "dynamic_provider" ? 3
                                                       : 12;
    double milliseconds = 0;
    std::uint64_t checksum = 1469598103934665603ULL;
    std::size_t complete = 0;
    std::size_t unreachable = 0;
    for (int turn = 0; turn < turns; ++turn) {
        if (scenario == "moving_goal" || scenario == "moving_chasers" || weighted)
            goal = {map->width - 1, map->height - 1 - turn % 2, 0};
        if (scenario == "terrain_edit") {
            map->edit({map->width / 2, map->height / 2, 0}, {turn % 2 != 0, 1});
            snapshot = std::make_shared<CNavigationSnapshot>(budget, map, std::weak_ptr<CNavigationService>{});
        }
        if (scenario == "dynamic_provider")
            map->edit({map->width / 2, map->height / 2, 0}, {true, 1 + turn % 2 * 8}, false);
        const auto expected = oracle(*map, goal);
        const auto startTime = std::chrono::steady_clock::now();
        query(flow, snapshot, map, target, starts, goal, turn, results, batch);
        milliseconds += std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - startTime).count();
        for (std::size_t i = 0; i < starts.size(); ++i) {
            checkResult(*map, expected, starts[i], goal, results[i]);
            checksum = hashResult(checksum, results[i]);
            complete += results[i].status == CNavigationFlowStatus::Complete;
            unreachable += results[i].status == CNavigationFlowStatus::Unreachable;
            if (scenario == "moving_chasers" && results[i].status == CNavigationFlowStatus::Complete)
                starts[i] = results[i].step;
        }
    }
    const auto after = flow.statistics();
    require(budget->used() <= budget->limit() && budget->peak() <= budget->limit(), "budget exceeded");
    std::cout << scenario << ',' << chasers << ',' << (batch ? "batch" : "scalar") << ',' << turns << ','
              << std::setprecision(12) << milliseconds << ',' << chasers * turns << ',' << complete << ','
              << unreachable << ',' << after.deferredRequests - before.deferredRequests << ',' << checksum << ','
              << after.expandedNodes - before.expandedNodes << ',' << after.fieldRebuilds - before.fieldRebuilds << ','
              << after.incrementalRepairs - before.incrementalRepairs << ',' << after.cacheHits - before.cacheHits
              << ',' << budget->peak() << ',' << after.dynamicCellSamples - before.dynamicCellSamples << ','
              << after.dynamicCellRevalidations - before.dynamicCellRevalidations << ','
              << map->cellProbes - beforeProbes;
#ifdef PURSUIT_HAS_BATCH
    std::cout << ',' << after.nodeLookups - before.nodeLookups << ',' << after.cellLookups - before.cellLookups << ','
              << after.heapComparisons - before.heapComparisons << ',' << after.batchRequests - before.batchRequests;
#else
    std::cout << ",unavailable,unavailable,unavailable,unavailable";
#endif
    std::cout << '\n';
}

int main(int argc, char **argv) {
    try {
        require(argc == 4, "usage: profile scenario chasers scalar|batch");
        const std::string scenario = argv[1];
        require(scenario == "cold_field" || scenario == "warm_stationary" || scenario == "moving_goal" ||
                    scenario == "moving_chasers" || scenario == "weighted_maze" || scenario == "terrain_edit" ||
                    scenario == "directed_connectors" || scenario == "dynamic_provider",
                "unknown scenario");
        const int chasers = std::stoi(argv[2]);
        require(chasers > 0 && chasers <= 512, "chasers outside 1..512");
        require(std::string(argv[3]) == "scalar" || std::string(argv[3]) == "batch", "unknown mode");
        run(scenario, chasers, std::string(argv[3]) == "batch");
        return 0;
    } catch (const std::exception &error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
