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
#include "core/CSerialization.h"
#include "core/CGeneratedName.h"
#include "core/CSaveFormat.h"
#include "core/CGame.h"
#include "core/CJsonUtil.h"
#include "core/CList.h"
#include "core/CMap.h"
#include "core/CScript.h"
#include "core/CTypes.h"
#include "core/CTypeRegistration.h"
#include "core/CWrapper.h"
#include "handler/CObjectHandler.h"
#include "object/CCreature.h"
#include "object/CEffect.h"
#include "object/CTile.h"

#include <algorithm>
#include <atomic>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <exception>
#include <limits>
#include <map>
#include <mutex>
#include <stdexcept>
#include <tuple>
#include <type_traits>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>
#include <vhex.h>

std::shared_ptr<const CSerializerBase> CSerialization::serializer(std::type_index type) {
    return CTypes::findCodec(type);
}

std::shared_ptr<json> object_serialize(const std::shared_ptr<CGameObject> &, CSerializationWriteContext &);
std::shared_ptr<CGameObject> object_deserialize(const std::shared_ptr<CGame> &, const json *,
                                                CSerializationReadContext &);
std::set<std::shared_ptr<CGameObject>> array_deserialize(const std::shared_ptr<CGame> &, const json *,
                                                         CSerializationReadContext &);
std::map<std::string, std::shared_ptr<CGameObject>> map_deserialize(const std::shared_ptr<CGame> &, const json *,
                                                                    CSerializationReadContext &);

class CSerializationConstructionGuard {
  public:
    static void check() { CObjectHandler::checkDefeatConstruction(); }
    static void rethrowFailure() { CObjectHandler::rethrowDefeatConstructionFailure(); }
    static void preserveCallbackFailure(std::exception_ptr primary) {
        CObjectHandler::preserveDefeatConstructionCallbackFailure(std::move(primary));
    }

    template <typename Callback> static void initialize(Callback &&callback) {
        check();
        try {
            callback();
        } catch (...) {
            CObjectHandler::rememberDefeatConstructionFailure(std::current_exception());
            rethrowFailure();
            throw;
        }
        check();
    }

    template <typename Callback> static void callback(Callback &&callback) {
        check();
        try {
            callback();
        } catch (...) {
            CObjectHandler::preserveDefeatConstructionCallbackFailure(std::current_exception());
            throw;
        }
        check();
    }

    static std::shared_ptr<vstd::meta> metadata(const std::shared_ptr<CGameObject> &object) {
        std::shared_ptr<vstd::meta> result;
        callback([&] { result = object->meta(); });
        return result;
    }

    static std::string typeName(const std::shared_ptr<CGameObject> &object) { return metadata(object)->name(); }

    static bool hasDynamicProperties(const std::shared_ptr<CGameObject> &object) {
        bool dynamic = false;
        object->meta()->for_properties(object, [&](const auto &property) {
            dynamic = vstd::meta::find_dynamic_property(property->name(), object) != nullptr;
            return dynamic;
        });
        return dynamic;
    }

    // Called only for a placement whose prototype and coordinates have passed the save format checks.
    static bool restoreTile(const CObjectHandler &handler, const std::shared_ptr<CGameObject> &object,
                            const json &properties) {
        if (!handler.nativeTileFactory || CObjectHandler::defeatConstructionState || typeid(*object) != typeid(CTile) ||
            !type_registration::usesBuiltinTagCodec())
            return false;
        if (hasDynamicProperties(object))
            return false;
        auto &tile = static_cast<CTile &>(*object);
        tile.setAnimation(properties.at("animation").get<std::string>());
        tile.setCanStep(properties.at("canStep").get<bool>());
        tile.setDescription(properties.at("description").get<std::string>());
        tile.setLabel(properties.at("label").get<std::string>());
        tile.setMovementCost(properties.at("movementCost").get<int>());
        tile.setName(properties.at("name").get<std::string>());
        tile.setPosx(properties.at("posx").get<int>());
        tile.setPosy(properties.at("posy").get<int>());
        tile.setPosz(properties.at("posz").get<int>());
        tile.setTags({});
        tile.setTileType(properties.at("tileType").get<std::string>());
        tile.setTypeId(properties.at("typeId").get<std::string>());
        for (const auto &[key, value] : properties.items())
            tile.recordDirectPropertyChanged(key);
        return true;
    }
};

namespace {

struct NameGenerationState {
    std::optional<std::uint32_t> fixtureSeed;
    std::uint64_t fixtureSequence = 0;
    bool startupSeeded = false;
    bool sessionStarted = false;
};

NameGenerationState &nameGenerationState() {
    static NameGenerationState state;
    return state;
}

std::mutex &nameGenerationMutex() {
    static std::mutex mutex;
    return mutex;
}

std::atomic<bool> &fixtureNamesEnabled() {
    static std::atomic<bool> enabled{false};
    return enabled;
}

std::atomic<std::uint64_t> &productionNameSequence() {
    static std::atomic<std::uint64_t> sequence{0};
    return sequence;
}

constexpr const char *graphEnvelopeKey = "$gameGraphEnvelope";

// Only effect actor links are references. Other reflected properties retain the existing tree encoding.
class EffectWriteContext {
  public:
    explicit EffectWriteContext(bool includeDetached = true) : includeDetached(includeDetached) {}

    int actorId(const std::shared_ptr<CCreature> &actor) {
        if (!actor) {
            return 0;
        }
        auto found = actorIds.find(actor.get());
        if (found != actorIds.end()) {
            return found->second;
        }
        if (actors.size() >= static_cast<std::size_t>(std::numeric_limits<int>::max())) {
            throw std::runtime_error("Too many effect actors to serialize");
        }
        const int id = static_cast<int>(actors.size()) + 1;
        actorIds.emplace(actor.get(), id);
        actors.push_back({actor, false, false});
        return id;
    }

    bool writeRecord(const std::shared_ptr<CGameObject> &object, const std::shared_ptr<json> &config) {
        if (auto actor = std::dynamic_pointer_cast<CCreature>(object)) {
            const int id = actorId(actor);
            auto &entry = actors[id - 1];
            if (entry.defined) {
                if (!entry.completed) {
                    throw std::runtime_error("Cannot serialize cyclic creature ownership through ordinary properties");
                }
                (*config)["effectActorReference"] = id;
                return false;
            }
            entry.defined = true;
            (*config)["effectActorId"] = id;
        }
        if (auto effect = std::dynamic_pointer_cast<CEffect>(object)) {
            const int caster = actorId(effect->getCaster());
            const int victim = actorId(effect->getVictim());
            if (caster || victim) {
                (*config)["effectReferences"] = {
                    {"caster", caster ? json(caster) : json(nullptr)},
                    {"victim", victim ? json(victim) : json(nullptr)},
                };
            }
        }
        return true;
    }

    void complete(const std::shared_ptr<CGameObject> &object) {
        if (auto actor = std::dynamic_pointer_cast<CCreature>(object)) {
            actors[actorIds.at(actor.get()) - 1].completed = true;
        }
    }

    void finish(json &root, CSerializationWriteContext &context) {
        auto detached = json::array();
        if (includeDetached) {
            // Serializing a detached actor can discover further actors; the growing queue visits each once.
            for (std::size_t index = 0; index < actors.size(); ++index) {
                if (!actors[index].defined) {
                    auto actor = actors[index].actor;
                    detached[detached.size()] = std::move(*object_serialize(actor, context));
                }
            }
        }
        if (!actors.empty()) {
            json graph = json::object();
            graph["version"] = 1;
            graph["actors"] = std::move(detached);
            if (root.is_object()) {
                if (root.contains("effectGraph")) {
                    throw CSerializationException({CSerializationErrorCode::InvalidInput, context.source(),
                                                   context.path(), context.objectType(),
                                                   "Custom codec output collides with the reserved effectGraph field"});
                }
                root["effectGraph"] = std::move(graph);
            } else {
                json envelope = json::object();
                envelope["version"] = 1;
                envelope["value"] = std::move(root);
                root = json::object();
                root[graphEnvelopeKey] = std::move(envelope);
                root["effectGraph"] = std::move(graph);
                if (auto error = CSaveFormat::validateDocumentStructure(root)) {
                    throw CSerializationException({CSerializationErrorCode::InvalidInput, context.source(),
                                                   context.path(), context.objectType(), *error});
                }
            }
        }
    }

    std::unordered_map<int, std::shared_ptr<CCreature>> externalActors() const {
        std::unordered_map<int, std::shared_ptr<CCreature>> result;
        for (std::size_t index = 0; index < actors.size(); ++index) {
            if (!actors[index].defined) {
                result.emplace(static_cast<int>(index) + 1, actors[index].actor);
            }
        }
        return result;
    }

  private:
    struct Actor {
        std::shared_ptr<CCreature> actor;
        bool defined;
        bool completed;
    };
    bool includeDetached;
    std::unordered_map<const CCreature *, int> actorIds;
    std::vector<Actor> actors;
};

class EffectReadContext {
  public:
    explicit EffectReadContext(CSerializationReadContext &context,
                               std::unordered_map<int, std::shared_ptr<CCreature>> external = {})
        : context(context), actors(std::move(external)) {}

    [[noreturn]] void fail(const std::string &message) {
        if (!failure)
            failure = CSerializationError{CSerializationErrorCode::MalformedGraph, context.source(), context.path(),
                                          context.objectType(), "Invalid effect graph: " + message};
        throw CSerializationException(*failure);
    }

    int readId(const json &value) {
        if (!value.is_number_integer()) {
            fail("actor id must be a positive integer");
        }
        const auto id = value.get<unsigned long long>();
        if (id == 0 || id > static_cast<unsigned long long>(std::numeric_limits<int>::max())) {
            fail("actor id must be a positive integer");
        }
        return static_cast<int>(id);
    }

    bool hasGraph() const noexcept { return graph != nullptr; }

    void prepare(const std::shared_ptr<CGame> &game, const json *config) {
        if (!config || !config->is_object() || !config->contains("effectGraph")) {
            return;
        }
        if (graph) {
            if (graphRoot != config) {
                fail("nested effect graph");
            }
            return;
        }
        auto &value = (*config)["effectGraph"];
        if (!value.is_object() || !value.contains("version") || !value["version"].is_number_integer() ||
            value["version"].get<unsigned long long>() != 1 || !value.contains("actors") ||
            !value["actors"].is_array()) {
            fail("unsupported graph version or missing actor table");
        }
        graphRoot = config;
        graph = &value;

        // Allocate actor identities before setting properties: a forward alias can precede its definition in JSON.
        std::vector<const json *> pending{config};
        while (!pending.empty()) {
            auto *node = pending.back();
            pending.pop_back();
            context.visit(CSerializationVisit::GraphNode);
            if (node->is_object()) {
                needsFixup = needsFixup || node->contains("effectReferences");
                if (node->contains("effectActorId") && (node->contains("class") || node->contains("ref"))) {
                    const int id = readId((*node)["effectActorId"]);
                    if (actors.contains(id) || node->contains("effectActorReference")) {
                        fail("duplicate actor definition");
                    }
                    if (!node->contains("class") || !(*node)["class"].is_string()) {
                        fail("actor definition must name a class");
                    }
                    const auto type = (*node)["class"].get<std::string>();
                    auto actor = std::dynamic_pointer_cast<CCreature>(game->getObjectHandler()->getType(type));
                    if (!actor) {
                        fail("actor definition does not construct a creature: " + type);
                    }
                    CSerializationConstructionGuard::initialize([&] { actor->setGame(game); });
                    actors.emplace(id, std::move(actor));
                    definitions.emplace(id, node);
                }
                for (auto &child : node->items()) {
                    pending.push_back(&child.second);
                }
            } else if (node->is_array()) {
                for (auto &child : *node) {
                    pending.push_back(&child);
                }
            }
        }
    }

    std::shared_ptr<CCreature> definition(const json *config) {
        if (!config->contains("effectActorId")) {
            return nullptr;
        }
        const int id = readId((*config)["effectActorId"]);
        if (!graph || !definitions.contains(id) || definitions.at(id) != config) {
            fail("actor definition is outside its snapshot graph");
        }
        loadedDefinitions.insert(id);
        return actors.at(id);
    }

    bool alreadyLoading(const json *config) {
        return config->contains("effectActorId") && loadedDefinitions.contains(readId((*config)["effectActorId"]));
    }

    std::shared_ptr<CCreature> reference(const std::shared_ptr<CGame> &game, const json *config,
                                         CSerializationReadContext &context) {
        const int id = readId((*config)["effectActorReference"]);
        if (!graph || !actors.contains(id) || config->size() != 2 || !config->contains("class") ||
            !(*config)["class"].is_string()) {
            fail("dangling or malformed actor alias");
        }
        if (definitions.contains(id) && !loadedDefinitions.contains(id)) {
            // CMap indexes actors as soon as its objects setter runs; populate a forward alias before returning it.
            object_deserialize(game, definitions.at(id), context);
        }
        if (definitions.contains(id) && !completedDefinitions.contains(id)) {
            fail("cyclic creature ownership through ordinary properties");
        }
        const auto actor = actors.at(id);
        const auto type =
            actor->getType().empty() ? CSerializationConstructionGuard::typeName(actor) : actor->getType();
        if ((*config)["class"].get<std::string>() != type) {
            fail("actor alias class does not match its definition");
        }
        return actors.at(id);
    }

    void readRecord(const std::shared_ptr<CGameObject> &object, const json *config) {
        if (!config->contains("effectReferences")) {
            return;
        }
        const auto effect = std::dynamic_pointer_cast<CEffect>(object);
        const auto &links = (*config)["effectReferences"];
        if (!graph || !effect || !links.is_object() || !links.contains("caster") || !links.contains("victim")) {
            fail("effect references require an effect and a snapshot graph");
        }
        effects.push_back({effect, links["caster"].is_null() ? 0 : readId(links["caster"]),
                           links["victim"].is_null() ? 0 : readId(links["victim"])});
    }

    void initialize(const std::shared_ptr<CGameObject> &object) {
        CSerializationConstructionGuard::check();
        if (!object) {
            return;
        }
        auto metadata = CSerializationConstructionGuard::metadata(object);
        const bool hasInitialize = metadata->has_method("initialize", object);
        CSerializationConstructionGuard::check();
        if (!hasInitialize) {
            return;
        }
        if (graph && needsFixup) {
            if (initializationSet.insert(object.get()).second) {
                initializations.push_back(object);
            }
        } else {
            metadata = CSerializationConstructionGuard::metadata(object);
            context.visit(CSerializationVisit::Initialization);
            CSerializationConstructionGuard::initialize([&] { metadata->invoke_method<void>("initialize", object); });
        }
    }

    void complete(const json *config) {
        if (config->contains("effectActorId")) {
            completedDefinitions.insert(readId((*config)["effectActorId"]));
        }
    }

    void finish(const std::shared_ptr<CGame> &game, CSerializationReadContext &context) {
        CSerializationConstructionGuard::check();
        if (failure)
            throw CSerializationException(*failure);
        if (graph) {
            for (auto &record : (*graph)["actors"]) {
                if (!record.is_object() || !record.contains("effectActorId")) {
                    fail("detached actor table contains a non-definition");
                }
                if (!object_deserialize(game, &record, context)) {
                    fail("detached actor could not be loaded");
                }
            }
        }
        if (failure) {
            throw CSerializationException(*failure);
        }
        if (completedDefinitions.size() != definitions.size()) {
            fail("actor definition was not loaded");
        }
        for (const auto &entry : effects) {
            if ((entry.caster && !actors.contains(entry.caster)) || (entry.victim && !actors.contains(entry.victim))) {
                fail("dangling effect actor reference");
            }
        }
        // Validate all links before creating the existing strong actor/effect ownership relationships.
        CSerializationConstructionGuard::check();
        for (const auto &entry : effects) {
            CSerializationConstructionGuard::check();
            entry.effect->setCaster(entry.caster ? actors.at(entry.caster) : nullptr);
            entry.effect->setVictim(entry.victim ? actors.at(entry.victim) : nullptr);
        }
        for (std::size_t index = 0; index < initializations.size(); ++index) {
            auto object = initializations[index];
            auto metadata = CSerializationConstructionGuard::metadata(object);
            context.visit(CSerializationVisit::Initialization);
            CSerializationConstructionGuard::initialize([&] { metadata->invoke_method<void>("initialize", object); });
        }
    }

  private:
    struct EffectLinks {
        std::shared_ptr<CEffect> effect;
        int caster;
        int victim;
    };
    CSerializationReadContext &context;
    const json *graphRoot = nullptr;
    const json *graph = nullptr;
    bool needsFixup = false;
    std::optional<CSerializationError> failure;
    std::unordered_map<int, std::shared_ptr<CCreature>> actors;
    std::unordered_map<int, const json *> definitions;
    std::unordered_set<int> loadedDefinitions;
    std::unordered_set<int> completedDefinitions;
    std::vector<EffectLinks> effects;
    std::vector<std::shared_ptr<CGameObject>> initializations;
    std::unordered_set<const CGameObject *> initializationSet;
};

} // namespace

namespace {
thread_local CSerializationProgress *activeSerializationProgress = nullptr;
std::atomic<std::uint64_t> serializationProgressIdentity{0};
constexpr std::size_t serializationProgressRecordLimit = 32;
constexpr std::size_t serializationProgressRecordBytes = 512;
} // namespace

void CSerializationProgress::begin(const char *operationDirection) noexcept {
    counts = {};
    complete = false;
    nextVisit = 1;
    lastVisit = "none";
    if (activeSerializationProgress) {
        session = activeSerializationProgress;
        return;
    }
    const char *flag = std::getenv("GAME_SAVE_STAGE_DIAGNOSTICS");
    enabled = flag && flag[0] == '1' && flag[1] == '\0';
    if (!enabled) {
        session = nullptr;
        return;
    }
    direction = operationDirection;
    session = this;
    activeSerializationProgress = this;
    if (enabled) {
        identity = ++serializationProgressIdentity;
        exceptions = std::uncaught_exceptions();
        started = std::chrono::steady_clock::now();
        mark("begin");
    }
}

void CSerializationProgress::join() noexcept {
    counts = {};
    session = activeSerializationProgress;
}

void CSerializationProgress::end() noexcept {
    if (!session)
        return;
    if (session == this) {
        if (enabled)
            mark("end");
        activeSerializationProgress = nullptr;
    } else {
        counts = session->counts;
    }
    session = nullptr;
}

void CSerializationProgress::finished() noexcept {
    if (session == this)
        complete = true;
}

const CSerializationProgressCounters &CSerializationProgress::counters() const noexcept {
    return session ? session->counts : counts;
}

void CSerializationProgress::visit(CSerializationVisit kind) noexcept {
    if (!session || !session->enabled)
        return;
    auto &owner = *session;
    auto increment = [](std::uint64_t &value) {
        if (value != std::numeric_limits<std::uint64_t>::max())
            ++value;
    };
    increment(owner.counts.visits);
    switch (kind) {
    case CSerializationVisit::Object:
        increment(owner.counts.objects);
        owner.lastVisit = "object";
        break;
    case CSerializationVisit::Property:
        increment(owner.counts.properties);
        owner.lastVisit = "property";
        break;
    case CSerializationVisit::ArrayEntry:
        increment(owner.counts.arrayEntries);
        owner.lastVisit = "arrayEntry";
        break;
    case CSerializationVisit::MapEntry:
        increment(owner.counts.mapEntries);
        owner.lastVisit = "mapEntry";
        break;
    case CSerializationVisit::GraphNode:
        increment(owner.counts.graphNodes);
        owner.lastVisit = "graphNode";
        break;
    case CSerializationVisit::Initialization:
        increment(owner.counts.initializations);
        owner.lastVisit = "initialization";
        break;
    }
    if (owner.counts.visits >= owner.nextVisit && owner.counts.records + 1 < serializationProgressRecordLimit) {
        owner.mark("progress");
        owner.nextVisit = owner.nextVisit <= std::numeric_limits<std::uint64_t>::max() / 4
                              ? owner.nextVisit * 4
                              : std::numeric_limits<std::uint64_t>::max();
    }
}

void CSerializationProgress::mark(const char *stage) noexcept {
    if (!enabled || counts.records >= serializationProgressRecordLimit)
        return;
    const auto elapsed =
        std::chrono::duration_cast<std::chrono::microseconds>(std::chrono::steady_clock::now() - started).count();
    char record[serializationProgressRecordBytes];
    const int length = std::snprintf(
        record, sizeof(record),
        "{\"diagnostic\":\"serialization-progress\",\"direction\":\"%s\",\"session\":%llu,\"stage\":\"%s\","
        "\"elapsedMicroseconds\":%lld,"
        "\"visits\":%llu,\"objects\":%llu,\"properties\":%llu,\"arrayEntries\":%llu,\"mapEntries\":%llu,"
        "\"graphNodes\":%llu,\"initializations\":%llu,\"visit\":\"%s\",\"finished\":%s,\"unwinding\":%s}\n",
        direction, static_cast<unsigned long long>(identity), stage, static_cast<long long>(elapsed),
        static_cast<unsigned long long>(counts.visits), static_cast<unsigned long long>(counts.objects),
        static_cast<unsigned long long>(counts.properties), static_cast<unsigned long long>(counts.arrayEntries),
        static_cast<unsigned long long>(counts.mapEntries), static_cast<unsigned long long>(counts.graphNodes),
        static_cast<unsigned long long>(counts.initializations), lastVisit, complete ? "true" : "false",
        std::uncaught_exceptions() > exceptions ? "true" : "false");
    if (length <= 0)
        return;
    const auto bytes = std::min(static_cast<std::size_t>(length), sizeof(record) - 1);
    ++counts.records;
    counts.bytes += bytes;
    std::fwrite(record, 1, bytes, stderr);
    std::fflush(stderr);
}

class CSerializationWriteContext::State {
  public:
    explicit State(bool includeDetached) : effects(includeDetached) {}
    EffectWriteContext effects;
    std::size_t objectDepth = 0;
    json tilePalette;
};

class CSerializationReadContext::State {
  public:
    State(CSerializationReadContext &context, const std::unordered_map<int, std::shared_ptr<CCreature>> &external)
        : effects(context, external) {}
    EffectReadContext effects;
    std::size_t objectDepth = 0;
    const json *tileRows = nullptr;
    json tilePalette;
};

CSerializationWriteContext::CSerializationWriteContext(std::string source, bool includeDetached)
    : sourceName(std::move(source)), includeDetached(includeDetached) {}
CSerializationWriteContext::~CSerializationWriteContext() = default;
bool CSerializationWriteContext::begin() {
    if (depth == 0) {
        operationState.reset();
        progress.join();
    }
    return depth++ == 0;
}
void CSerializationWriteContext::end() noexcept {
    if (--depth == 0)
        progress.end();
}
CSerializationWriteContext::State &CSerializationWriteContext::state() {
    if (!operationState)
        operationState = std::make_unique<State>(includeDetached);
    return *operationState;
}
void CSerializationWriteContext::finish(json &document) {
    if (document.is_object()) {
        for (const auto *key : {graphEnvelopeKey, "effectGraph"}) {
            if (document.contains(key)) {
                throw CSerializationException(
                    {CSerializationErrorCode::InvalidInput, sourceName, propertyPath, typeName,
                     "Custom codec output uses the reserved graph metadata field '" + std::string(key) + "'"});
            }
        }
    }
    if (operationState)
        operationState->effects.finish(document, *this);
    progress.finished();
}
std::unordered_map<int, std::shared_ptr<CCreature>> CSerializationWriteContext::externalActors() {
    return state().effects.externalActors();
}

CSerializationWriteContext::PropertyScope::PropertyScope(CSerializationWriteContext &context, std::string property,
                                                         std::string type)
    : context(context), previousPath(context.propertyPath), previousType(context.typeName) {
    if (!property.empty())
        context.propertyPath += (context.propertyPath.empty() ? "" : ".") + property;
    if (!type.empty())
        context.typeName = std::move(type);
}
CSerializationWriteContext::PropertyScope::~PropertyScope() {
    context.propertyPath = std::move(previousPath);
    context.typeName = std::move(previousType);
}

CSerializationReadContext::CSerializationReadContext(bool strict, std::string source,
                                                     std::unordered_map<int, std::shared_ptr<CCreature>> external)
    : strictPolicy(strict), sourceName(std::move(source)), external(std::move(external)) {}
CSerializationReadContext::~CSerializationReadContext() = default;
bool CSerializationReadContext::begin() {
    if (depth == 0) {
        operationState.reset();
        documents.clear();
        progress.join();
    }
    return depth++ == 0;
}
void CSerializationReadContext::end() noexcept {
    if (--depth == 0)
        progress.end();
}
CSerializationReadContext::State &CSerializationReadContext::state() {
    if (!operationState)
        operationState = std::make_unique<State>(*this, external);
    return *operationState;
}
const json &CSerializationReadContext::prepare(const std::shared_ptr<CGame> &game, const json &document) {
    const json *payload = &document;
    if (isRootOperation() && document.is_object() && document.contains("tilePalette") &&
        document["class"].is_string() && document["class"].get<std::string>() == "CMap") {
        if (auto error = CSaveFormat::validateDocumentStructure(document))
            throw CSerializationException(
                {CSerializationErrorCode::InvalidInput, sourceName, propertyPath, typeName, *error});
        state().tileRows = &document["properties"]["tiles"];
        state().tilePalette = document["tilePalette"];
    }
    if (document.is_object() && document.contains(graphEnvelopeKey)) {
        const auto &envelope = document.at(graphEnvelopeKey);
        if (document.size() != 2 || !document.contains("effectGraph") || !envelope.is_object() ||
            envelope.size() != 2 || !envelope.contains("version") || !envelope.at("version").is_number_integer() ||
            envelope.at("version").get<unsigned long long>() != 1 || !envelope.contains("value") ||
            envelope.at("value").is_object()) {
            state().effects.fail("malformed or unsupported non-object graph envelope");
        }
        if (auto error = CSaveFormat::validateDocumentStructure(document)) {
            state().effects.fail(*error);
        }
        payload = &envelope.at("value");
    }
    if (document.is_object() && document.contains("effectGraph")) {
        if (!game)
            throw CSerializationException({CSerializationErrorCode::InvalidInput, sourceName, propertyPath, typeName,
                                           "An effect graph requires a game"});
        state().effects.prepare(game, &document);
    }
    return *payload;
}
void CSerializationReadContext::finish(const std::shared_ptr<CGame> &game) {
    if (operationState)
        operationState->effects.finish(game, *this);
    progress.finished();
}
void CSerializationReadContext::keepDocument(std::shared_ptr<const json> document) {
    if (document)
        documents.push_back(std::move(document));
}

CSerializationReadContext::PropertyScope::PropertyScope(CSerializationReadContext &context, std::string property,
                                                        std::string type, bool index)
    : context(context), previousPath(context.propertyPath), previousProperty(context.propertyName),
      previousType(context.typeName) {
    context.propertyPath += (context.propertyPath.empty() || index ? "" : ".") + property;
    if (!index)
        context.propertyName = std::move(property);
    if (!type.empty())
        context.typeName = std::move(type);
}
CSerializationReadContext::PropertyScope::~PropertyScope() {
    context.propertyPath = std::move(previousPath);
    context.propertyName = std::move(previousProperty);
    context.typeName = std::move(previousType);
}

namespace {
class ObjectDepthScope {
  public:
    explicit ObjectDepthScope(std::size_t &depth) : depth(depth) { ++depth; }
    ~ObjectDepthScope() { --depth; }

  private:
    std::size_t &depth;
};

bool shouldSkipInvalidArrayEntryInStrictMode(const CSerializationReadContext &context) {
    return context.property() == "quests" || context.property() == "completedQuests";
}

// Only a registered wrapper for this exact pointer type can consume the property.
template <typename... Wrappers> struct PrimitiveWrappers {
    template <typename Visit> static auto lookup(std::type_index property, Visit visit) {
        using Result = std::invoke_result_t<Visit, std::type_identity<Wrappers...[0]>>;
        Result result{};
        auto match = [&]<typename T>(std::type_identity<T> tag) {
            if (property != typeid(std::shared_ptr<T>) || !CTypes::isPrimitiveType<T>())
                return false;
            result = visit(tag);
            return true;
        };
        static_cast<void>((match(std::type_identity<Wrappers>{}) || ...));
        return result;
    }
};

using CollectionWrappers =
    PrimitiveWrappers<CListString, CListInt, CMapStringString, CMapStringInt, CMapIntString, CMapIntInt>;

template <typename T> bool isCompatiblePrimitiveObjectConfig(const std::shared_ptr<CGame> &game, const json *value) {
    std::string class_name;
    if (CJsonUtil::isRef(value)) {
        if (!game || !game->getObjectHandler()) {
            return false;
        }
        class_name = game->getObjectHandler()->getClass((*value)["ref"].get<std::string>());
    } else if (CJsonUtil::isType(value)) {
        class_name = (*value)["class"].get<std::string>();
    }
    if (class_name.empty()) {
        return false;
    }
    auto type = game && game->getObjectHandler() ? game->getObjectHandler()->getType(class_name) : nullptr;
    return type && CSerializationConstructionGuard::metadata(type)->inherits(T::static_meta()->name());
}

std::shared_ptr<json> primitiveObjectConfig(const std::shared_ptr<CGame> &game, std::type_index property,
                                            const json *value) {
    return CollectionWrappers::lookup(property, [&]<typename T>(std::type_identity<T>) -> std::shared_ptr<json> {
        // In a flattened map "ref" and "class" can be ordinary keys. Only preserve genuine object configs.
        using Values = decltype(std::declval<T &>().getValues());
        if (CJsonUtil::isObject(value) && (!fn::MapLike<Values> || value->contains("properties") ||
                                           isCompatiblePrimitiveObjectConfig<T>(game, value)))
            return nullptr;

        auto config = std::make_shared<json>();
        (*config)["class"] = T::static_meta()->name();
        (*config)["properties"]["values"] = *value;
        return config;
    });
}

bool isPrimitiveCollectionPointer(std::type_index property) {
    return CollectionWrappers::lookup(property, []<typename T>(std::type_identity<T>) {
        const auto value = CTypes::primitiveValueType<T>();
        return value && *value != typeid(int) && *value != typeid(std::string) && *value != typeid(bool);
    });
}

// A malformed shorthand must not overwrite an existing reflected object.
bool rejectInvalidScalar(std::type_index property, const std::string &key, CSerializationReadContext &context) {
    const bool script = property == typeid(std::shared_ptr<CScript>);
    if (!script && !isPrimitiveCollectionPointer(property)) {
        return false;
    }
    const std::string message =
        "Cannot deserialize scalar value for property '" + key +
        (script ? "' which expects a script object or a self accessor"
                : "' which expects a primitive collection wrapper (a JSON array or object is required)");
    if (context.isStrict()) {
        throw CSerializationException(
            {CSerializationErrorCode::InvalidInput, context.source(), context.path(), context.objectType(), message});
    }
    vstd::logger::warning(message);
    return true;
}

using serialization_detail::ObjectMap;
using serialization_detail::ObjectPtr;
using serialization_detail::ObjectSet;

// Only the built-in scalar shape is reusable. Reflect each new combination once, so an added
// property or a different codec produces a full entry instead of losing state.
class SavedTileWriter {
  public:
    json encode(const ObjectPtr &entry, CSerializationWriteContext &context) {
        const auto full = [&] { return std::move(*object_serialize(entry, context)); };
        if (!entry || (typeid(*entry) != typeid(CTile) && typeid(*entry) != typeid(CWrapper<CTile>)) ||
            CSerializationConstructionGuard::hasDynamicProperties(entry) || !entry->getTags().empty() ||
            !type_registration::usesBuiltinTagCodec())
            return full();
        auto &tile = static_cast<CTile &>(*entry);
        auto type = tile.getType();
        if (type.empty())
            type = tile.meta()->name();
        auto key = std::make_tuple(std::move(type), tile.getAnimation(), tile.canStep(), tile.getDescription(),
                                   tile.getLabel(), tile.getMovementCost(), tile.getTileType(), tile.getTypeId());
        auto found = indices.find(key);
        if (found == indices.end()) {
            auto &palette = context.state().tilePalette;
            auto prototype = full();
            if (palette.size() >= CSaveFormat::MAX_TILE_PROTOTYPES || !prototype.contains("properties"))
                return prototype;
            auto &properties = prototype.at("properties");
            if (properties.size() != 12 || !properties.contains("name") || !properties.contains("posx") ||
                !properties.contains("posy") || !properties.contains("posz"))
                return prototype;
            for (const auto *name : {"name", "posx", "posy", "posz"})
                properties.erase(name);
            if (!CSaveFormat::isTilePrototype(prototype)) {
                properties["name"] = tile.getName();
                properties["posx"] = tile.getPosx();
                properties["posy"] = tile.getPosy();
                properties["posz"] = tile.getPosz();
                return prototype;
            }
            const auto index = palette.size();
            palette[index] = std::move(prototype);
            found = indices.emplace(std::move(key), index).first;
        }
        return json::array({found->second, tile.getName(), tile.getPosx(), tile.getPosy(), tile.getPosz()});
    }

  private:
    using Key = std::tuple<std::string, std::string, bool, std::string, std::string, int, std::string, std::string>;
    std::map<Key, std::size_t> indices;
};

template <typename Entries>
std::shared_ptr<json> writeCollection(const Entries &objects, CSerializationWriteContext &context) {
    auto result = std::make_shared<json>();
    const bool independent = context.isRootOperation() && context.state().objectDepth == 0;
    auto encode = [&](const ObjectPtr &entry) {
        auto document = independent ? object_serialize(entry) : object_serialize(entry, context);
        return std::move(*document);
    };
    if constexpr (fn::MapLike<Entries>) {
        for (const auto &[key, object] : objects) {
            context.visit(CSerializationVisit::MapEntry);
            (*result)[key] = encode(object);
        }
    } else {
        std::optional<SavedTileWriter> tiles;
        if (context.usesSaveTilePalette() && context.state().objectDepth == 1 && context.objectType() == "CMap" &&
            context.path() == "tiles")
            tiles.emplace();
        for (const auto &object : objects) {
            context.visit(CSerializationVisit::ArrayEntry);
            (*result)[result->size()] = tiles ? tiles->encode(object, context) : encode(object);
        }
    }
    return result;
}

template <typename Entries> std::shared_ptr<json> writeCollectionDocument(const Entries &objects) {
    CSerializationWriteContext context;
    CSerializationOperation scope(context);
    auto result = writeCollection(objects, context);
    context.finish(*result);
    return result;
}

template <typename T> using ObjectReader = T(const std::shared_ptr<CGame> &, const json *, CSerializationReadContext &);
template <typename T> using ObjectWriter = std::shared_ptr<json>(const T &, CSerializationWriteContext &);

template <typename T, ObjectWriter<T> *write, ObjectReader<T> *read>
class CGameObjectSerializer final : public CSerializerBase {
  public:
    CSerializationResult<json> serialize(const std::any &object, CSerializationWriteContext &context) const override {
        return serializationResult([&]() -> json {
            auto encoded = write(vstd::any_cast<T>(object), context);
            return std::move(*encoded);
        });
    }

    CSerializationResult<std::any> deserialize(const std::shared_ptr<CGame> &game, const json &object,
                                               CSerializationReadContext &context) const override {
        return serializationResult([&]() -> std::any { return read(game, &object, context); });
    }
};

// Only the outer read owns graph preparation and finalization. Nested reads share its context.
template <typename T>
T readDocument(const std::shared_ptr<CGame> &game, const std::shared_ptr<json> &document,
               CSerializationReadContext &context, ObjectReader<T> *read) {
    CSerializationOperation scope(context);
    const auto *payload = scope.isRoot() && document ? &context.prepare(game, *document) : document.get();
    auto result = read(game, payload, context);
    if (scope.isRoot())
        context.finish(game);
    return result;
}
} // namespace

std::shared_ptr<CSerializerBase> game_object_pointer_serializer() {
    static auto codec = std::make_shared<CGameObjectSerializer<ObjectPtr, object_serialize, object_deserialize>>();
    return codec;
}

std::shared_ptr<CSerializerBase> game_object_set_serializer() {
    static auto codec = std::make_shared<CGameObjectSerializer<ObjectSet, writeCollection, array_deserialize>>();
    return codec;
}

std::shared_ptr<CSerializerBase> game_object_map_serializer() {
    static auto codec = std::make_shared<CGameObjectSerializer<ObjectMap, writeCollection, map_deserialize>>();
    return codec;
}

void CSerialization::setProperty(const std::shared_ptr<CGameObject> &object, const std::string &key,
                                 const std::shared_ptr<json> &value) {
    if (!object || !value)
        return;
    CSerializationReadContext context;
    setProperty(object, key, *value, context);
}

void CSerialization::setProperty(const std::shared_ptr<CGameObject> &object, const std::string &key,
                                 const json &document, CSerializationReadContext &context) {
    if (!object)
        return;
    CSerializationConstructionGuard::check();
    CSerializationOperation operation(context);
    context.visit(CSerializationVisit::Property);
    const auto &value = operation.isRoot() ? context.prepare(object->getGame(), document) : document;
    CSerializationReadContext::PropertyScope propertyScope(context, key,
                                                           CSerializationConstructionGuard::typeName(object));
    try {
        setPropertyValue(object, key, value, context);
    } catch (const std::bad_any_cast &error) {
        CSerializationConstructionGuard::rethrowFailure();
        CSerializationConstructionGuard::check();
        throw CSerializationException({CSerializationErrorCode::TypeMismatch, context.source(), context.path(),
                                       context.objectType(), error.what()});
    }
    if (operation.isRoot())
        context.finish(object->getGame());
    CSerializationConstructionGuard::check();
}

std::type_index CSerialization::getProperty(const std::shared_ptr<CGameObject> &object, const std::string &name) {
    auto metadata = CSerializationConstructionGuard::metadata(object);
    auto type = std::type_index(typeid(void));
    CSerializationConstructionGuard::callback([&] { type = metadata->get_property_type(object, name); });
    return type;
}

void CSerialization::setPropertyValue(const std::shared_ptr<CGameObject> &object, const std::string &key,
                                      const json &value, CSerializationReadContext &context) {
    auto setScalar = [&]<typename T>(T scalar) {
        const auto property = getProperty(object, key);
        if (property == typeid(std::string)) {
            CSerializationConstructionGuard::callback([&] { object->setStringProperty(key, vstd::str(scalar)); });
        } else if (!rejectInvalidScalar(property, key, context)) {
            CSerializationConstructionGuard::callback([&] {
                if constexpr (std::same_as<T, bool>)
                    object->setBoolProperty(key, scalar);
                else
                    object->setNumericProperty(key, scalar);
            });
        }
    };

    if (value.is_boolean()) {
        setScalar(value.get<bool>());
    } else if (value.is_number()) {
        setScalar(value.get<int>());
    } else if (value.is_string()) {
        const auto property = getProperty(object, key);
        const auto textValue = value.get<std::string>();
        if (property == typeid(std::shared_ptr<CScript>)) {
            std::shared_ptr<json> config;
            if (textValue.empty() || CScript::isSafeAccessorExpression(textValue)) {
                config = std::make_shared<json>();
                (*config)["class"] = "CScript";
                (*config)["properties"]["script"] = textValue;
            } else if (auto parsed = CJsonUtil::parseExpectedView(textValue); parsed && CJsonUtil::isObject(&*parsed)) {
                config = std::make_shared<json>(std::move(*parsed));
            } else {
                rejectInvalidScalar(property, key, context);
                return;
            }
            context.keepDocument(config);
            setOtherProperty(property, object, key, *config, context);
            return;
        }
        auto coerced = coerceStringProperty(property, textValue);
        if (auto *text = std::get_if<std::string>(&coerced)) {
            if (!rejectInvalidScalar(property, key, context))
                CSerializationConstructionGuard::callback([&] { object->setStringProperty(key, *text); });
        } else if (auto *number = std::get_if<int>(&coerced)) {
            setScalar(*number);
        } else if (auto *flag = std::get_if<bool>(&coerced)) {
            setScalar(*flag);
        } else if (auto *document = std::get_if<std::shared_ptr<json>>(&coerced)) {
            context.keepDocument(*document);
            setPropertyValue(object, key, **document, context);
        }
    } else if (value.is_array() || value.is_object()) {
        auto property = getProperty(object, key);
        if (auto config = primitiveObjectConfig(object->getGame(), property, &value)) {
            context.keepDocument(config);
            setOtherProperty(property, object, key, *config, context);
            return;
        }
        if (property == V_VOID)
            property = value.is_array() ? std::type_index(typeid(ObjectSet)) : getGenericPropertyType(&value);
        setOtherProperty(property, object, key, value, context);
    }
}

void CSerialization::setOtherProperty(std::type_index deserializedId, const std::shared_ptr<CGameObject> &object,
                                      const std::string &key, const json &value, CSerializationReadContext &context) {
    auto codec = CTypes::findCodec(deserializedId);
    if (!codec) {
        throw CSerializationException({CSerializationErrorCode::MissingCodec, context.source(), context.path(),
                                       CSerializationConstructionGuard::typeName(object),
                                       "No JSON codec registered for property '" + key + "'"});
    }
    std::any result;
    try {
        const auto &payload = context.prepare(object->getGame(), value);
        CSerializationConstructionGuard::check();
        result = serializationValueOrThrow(codec->deserialize(object->getGame(), payload, context));
        CSerializationConstructionGuard::check();
    } catch (const CSerializationException &exception) {
        CSerializationConstructionGuard::preserveCallbackFailure(std::current_exception());
        CSerializationConstructionGuard::rethrowFailure();
        CSerializationConstructionGuard::check();
        auto error = exception.getError();
        completeError(error, context, CSerializationConstructionGuard::typeName(object));
        throw CSerializationException(std::move(error));
    } catch (const std::exception &exception) {
        CSerializationConstructionGuard::preserveCallbackFailure(std::current_exception());
        CSerializationConstructionGuard::rethrowFailure();
        CSerializationConstructionGuard::check();
        throw CSerializationException({CSerializationErrorCode::CodecFailure, context.source(), context.path(),
                                       CSerializationConstructionGuard::typeName(object), exception.what()});
    }
    CSerializationConstructionGuard::callback([&] {
        const auto resultType = std::type_index(result.type());
        if (CTypes::is_pointer_type(resultType)) {
            object->setProperty(key, vstd::any_cast<std::shared_ptr<CGameObject>>(std::move(result)));
        } else if (CTypes::is_array_type(resultType)) {
            if (context.isStrict() && key == "objects") {
                if (auto map = std::dynamic_pointer_cast<CMap>(object)) {
                    map->setObjectsChecked(vstd::any_cast<std::set<std::shared_ptr<CMapObject>>>(std::move(result)));
                    return;
                }
            }
            object->setProperty(key, vstd::any_cast<std::set<std::shared_ptr<CGameObject>>>(std::move(result)));
        } else if (CTypes::is_map_type(resultType)) {
            object->setProperty(key,
                                vstd::any_cast<std::map<std::string, std::shared_ptr<CGameObject>>>(std::move(result)));
        } else {
            CTypes::set_custom_property(object, key, std::move(result));
        }
    });
}

void CSerialization::setProperty(const std::shared_ptr<json> &conf, const std::string &propertyName,
                                 const std::any &propertyValue) {
    CSerializationWriteContext context;
    setProperty(conf, propertyName, propertyValue, context);
}

void CSerialization::setProperty(const std::shared_ptr<json> &conf, const std::string &propertyName,
                                 const std::any &propertyValue, CSerializationWriteContext &context) {
    CSerializationOperation scope(context);
    context.visit(CSerializationVisit::Property);
    CSerializationWriteContext::PropertyScope propertyScope(context, propertyName);
    (*conf)[propertyName] = encodeProperty(propertyValue, context);
    if (scope.isRoot())
        context.finish(*conf);
}

json CSerialization::encodeProperty(const std::any &value, CSerializationWriteContext &context) {
    if (auto number = std::any_cast<int>(&value))
        return *number;
    if (auto text = std::any_cast<std::string>(&value))
        return *text;
    if (auto flag = std::any_cast<bool>(&value))
        return *flag;

    const std::type_index type = value.type();
    if (CTypes::is_pointer_type(type)) {
        auto object = vstd::any_cast<ObjectPtr>(value);
        if (object && CTypes::isPrimitiveType(typeid(*object))) {
            if (const auto property = object->meta()->find_property("values", object)) {
                auto wrapper = std::make_shared<json>();
                setProperty(wrapper, "values", property->get(object), context);
                return std::move(wrapper->at("values"));
            }
        }
    }

    auto codec = serializer(type);
    if (!codec)
        throw CSerializationException({CSerializationErrorCode::MissingCodec, context.source(), context.path(),
                                       context.objectType().empty() ? type.name() : context.objectType(),
                                       "No JSON codec registered for reflected property"});
    auto result = codec->serialize(value, context);
    if (!result)
        completeError(result.error(), context, type.name());
    return serializationValueOrThrow(std::move(result));
}

std::shared_ptr<json> object_serialize(const std::shared_ptr<CGameObject> &object) {
    return std::make_shared<json>(serializationValueOrThrow(CSerialization::serializeExpected(object)));
}

std::shared_ptr<json> object_serialize(const std::shared_ptr<CGameObject> &object,
                                       CSerializationWriteContext &context) {
    context.visit(CSerializationVisit::Object);
    auto &state = context.state();
    ObjectDepthScope depth(state.objectDepth);
    auto config = std::make_shared<json>();
    if (object) {
        const auto metadata = object->meta();
        CSerializationWriteContext::PropertyScope objectScope(context, {}, metadata->name());
        const auto type = object->getType();
        (*config)["class"] = type.empty() ? metadata->name() : type;
        if (!state.effects.writeRecord(object, config))
            return config;
        auto properties = std::make_shared<json>();
        const auto map = std::dynamic_pointer_cast<CMap>(object);
        const bool omitEmptyStaticTerrain = map && map->getStaticTerrainData().empty();
        metadata->for_all_properties(object, [&](const auto &property) {
            const auto name = property->name();
            if (name == "type" || (omitEmptyStaticTerrain && name == "staticTerrainData"))
                return;
            const auto value = property->get(object);
            if (map && name == "sceneRetiredObjects") {
                using Retired = std::set<std::shared_ptr<CMapObject>>;
                if (value.type() == typeid(Retired) && std::any_cast<const Retired &>(value).empty())
                    return;
            }
            CSerialization::setProperty(properties, name, value, context);
        });
        (*config)["properties"] = std::move(*properties);
        if (map && state.objectDepth == 1 && !state.tilePalette.empty())
            (*config)["tilePalette"] = std::move(state.tilePalette);
        state.effects.complete(object);
    }
    return config;
}

std::shared_ptr<CGameObject> object_deserialize(const std::shared_ptr<CGame> &game,
                                                const std::shared_ptr<json> &config) {
    CSerializationReadContext context;
    return object_deserialize(game, config, context);
}

std::shared_ptr<CGameObject> object_deserialize(const std::shared_ptr<CGame> &game, const std::shared_ptr<json> &config,
                                                CSerializationReadContext &context) {
    return readDocument<ObjectPtr>(game, config, context, object_deserialize);
}

static std::shared_ptr<CGameObject> readGameObject(const std::shared_ptr<CGame> &game, const json *config,
                                                   CSerializationReadContext &context, bool savedPlacement) {
    context.visit(CSerializationVisit::Object);
    CSerializationConstructionGuard::check();
    if (!game || !config || !config->is_object()) {
        if (context.isStrict())
            throw CSerializationException({CSerializationErrorCode::InvalidInput, context.source(), context.path(),
                                           context.objectType(),
                                           "Cannot deserialize a missing or non-object game object"});
        return nullptr;
    }
    auto &state = context.state();
    ObjectDepthScope depth(state.objectDepth);
    auto &effects = state.effects;
    effects.prepare(game, config);
    CSerializationConstructionGuard::check();
    if (config->contains("effectActorReference"))
        return effects.reference(game, config, context);
    if (effects.alreadyLoading(config))
        return effects.definition(config);
    std::shared_ptr<CGameObject> object;
    if (CJsonUtil::isRef(config)) {
        object = game->getObjectHandler()->createObject(game, (*config)["ref"].get<std::string>(), context);
    } else if (CJsonUtil::isType(config)) {
        object = effects.definition(config);
        if (!object)
            object = game->getObjectHandler()->getType((*config)["class"].get<std::string>());
        if (object) {
            CSerializationConstructionGuard::initialize([&] { object->setGame(game); });
            if (object->getName().empty()) {
                const auto name = CSerialization::generateName(object);
                CSerializationConstructionGuard::check();
                CSerializationConstructionGuard::callback([&] { object->setName(name); });
            }
            CSerializationConstructionGuard::callback([&] { object->setType((*config)["class"].get<std::string>()); });
        }
    }
    effects.readRecord(object, config);
    if (!object && context.isStrict()) {
        std::string type = "<unknown>";
        if (config->contains("ref") && (*config)["ref"].is_string())
            type = (*config)["ref"].get<std::string>();
        else if (config->contains("class") && (*config)["class"].is_string())
            type = (*config)["class"].get<std::string>();
        throw CSerializationException({CSerializationErrorCode::InvalidInput, context.source(), context.path(), type,
                                       "Cannot deserialize unresolved game object: " + type});
    }
    if (object && config->contains("properties")) {
        CGameObject::PropertyNotificationBatch notificationBatch(*object);
        auto handler = game->getObjectHandler();
        const bool restored =
            savedPlacement && CSerializationConstructionGuard::restoreTile(*handler, object, config->at("properties"));
        if (!restored && !handler->applyTileRecipe(object, *config)) {
            for (const auto &[key, value] : (*config)["properties"].items()) {
                CSerializationConstructionGuard::check();
                try {
                    CSerialization::setProperty(object, key, value, context);
                    CSerializationConstructionGuard::check();
                } catch (const std::exception &exception) {
                    CSerializationConstructionGuard::rethrowFailure();
                    CSerializationConstructionGuard::check();
                    if (context.isStrict())
                        throw;
                    vstd::logger::warning("Skipping malformed property:", key, exception.what());
                }
            }
        }
    }
    CSerializationConstructionGuard::check();
    effects.initialize(object);
    CSerializationConstructionGuard::check();
    effects.complete(config);
    return object;
}

std::shared_ptr<CGameObject> object_deserialize(const std::shared_ptr<CGame> &game, const json *config,
                                                CSerializationReadContext &context) {
    return readGameObject(game, config, context, false);
}

std::shared_ptr<CGameObject> CSerialization::cloneObject(const std::shared_ptr<CGameObject> &object) {
    if (!object)
        return nullptr;
    CSerializationWriteContext writing({}, false);
    auto document = serializationValueOrThrow(serializeExpected(object, writing));
    CSerializationReadContext reading(false, {}, writing.externalActors());
    return serializationValueOrThrow(
        deserializeExpected<std::shared_ptr<CGameObject>>(object->getGame(), document, reading));
}

std::string CSerialization::generateName(const std::shared_ptr<CGameObject> &object) {
    return generateName(object, [&object](const std::string &candidate) {
        auto game = object ? object->getGame() : nullptr;
        auto map = game ? game->getMap() : nullptr;
        return map && map->getObjectByName(candidate) != nullptr;
    });
}

class CSerialization::NameFixtureScopeForTests::State {
  public:
    NameGenerationState names;
    std::uint64_t productionSequence = 0;
};

CSerialization::NameFixtureScopeForTests::NameFixtureScopeForTests(std::optional<std::uint32_t> seed)
    : previous(std::make_unique<State>()) {
    if (!vstd::event_loop<>::instance()->isMainThread()) {
        throw std::logic_error("Native name fixtures require the engine owner thread and serial use.");
    }
    std::lock_guard lock(nameGenerationMutex());
    previous->names = nameGenerationState();
    previous->productionSequence = productionNameSequence().load();
    nameGenerationState() = {};
    nameGenerationState().fixtureSeed = seed;
    productionNameSequence().store(0);
    fixtureNamesEnabled().store(seed.has_value(), std::memory_order_release);
}

CSerialization::NameFixtureScopeForTests::~NameFixtureScopeForTests() {
    std::lock_guard lock(nameGenerationMutex());
    nameGenerationState() = previous->names;
    productionNameSequence().store(previous->productionSequence);
    fixtureNamesEnabled().store(previous->names.fixtureSeed.has_value(), std::memory_order_release);
}

void CSerialization::seedGeneratedNamesForTests(std::uint32_t seed) {
    std::lock_guard lock(nameGenerationMutex());
    auto &state = nameGenerationState();
    if (state.sessionStarted || state.startupSeeded) {
        throw std::logic_error("Test random seeding must run once before the first game session is created.");
    }
    state.fixtureSeed = seed;
    state.fixtureSequence = 0;
    state.startupSeeded = true;
    fixtureNamesEnabled().store(true, std::memory_order_release);
}

void CSerialization::markGameSessionStarted() {
    std::lock_guard lock(nameGenerationMutex());
    nameGenerationState().sessionStarted = true;
}

std::string CSerialization::generateName(const std::shared_ptr<CGameObject> &object,
                                         const std::function<bool(const std::string &)> &isNameTaken) {
    // A colliding generated name silently drops the newcomer from name-keyed registries such as
    // CMap::mapObjects, so candidates are re-rolled until free. The sequence counter keeps hash
    // inputs distinct even when the allocator reuses an object address and the RNG repeats.
    constexpr int maxAttempts = 256;
    for (int attempt = 0; attempt < maxAttempts; attempt++) {
        auto candidate = [&]() {
            if (fixtureNamesEnabled().load(std::memory_order_acquire)) {
                std::lock_guard lock(nameGenerationMutex());
                auto &state = nameGenerationState();
                if (state.fixtureSeed) {
                    // Names do not consume a different gameplay stream in seeded fixtures.
                    static_cast<void>(vstd::rand());
                    return "fixture-" + std::to_string(*state.fixtureSeed) + "-" +
                           std::to_string(state.fixtureSequence++);
                }
            }
            return generatedNameDetail::formatProductionName(vstd::to_hex(object), vstd::rand(),
                                                             productionNameSequence().fetch_add(1));
        }();
        if (!isNameTaken || !isNameTaken(candidate)) {
            return candidate;
        }
    }
    throw std::runtime_error("Failed to generate a unique object name after " + std::to_string(maxAttempts) +
                             " attempts");
}

namespace {
// Standalone collection members own their effect graphs. Nested members share the enclosing graph.
ObjectPtr readEntry(const std::shared_ptr<CGame> &game, const json &entry, CSerializationReadContext &context,
                    bool independent) {
    if (!independent)
        return object_deserialize(game, &entry, context);
    CSerializationReadContext local(context.isStrict(), context.source());
    CSerializationOperation scope(local);
    local.prepare(game, entry);
    auto object = object_deserialize(game, &entry, local);
    local.finish(game);
    return object;
}
} // namespace

std::shared_ptr<json> map_serialize(const ObjectMap &objects) { return writeCollectionDocument(objects); }

std::map<std::string, std::shared_ptr<CGameObject>> map_deserialize(const std::shared_ptr<CGame> &game,
                                                                    const std::shared_ptr<json> &document) {
    CSerializationReadContext context;
    return readDocument<ObjectMap>(game, document, context, map_deserialize);
}

std::map<std::string, std::shared_ptr<CGameObject>>
map_deserialize(const std::shared_ptr<CGame> &game, const json *document, CSerializationReadContext &context) {
    std::map<std::string, std::shared_ptr<CGameObject>> result;
    if (!document || !document->is_object())
        return result;
    const bool independentEntries =
        context.isRootOperation() && context.state().objectDepth == 0 && !context.state().effects.hasGraph();
    for (const auto &[key, value] : document->items()) {
        context.visit(CSerializationVisit::MapEntry);
        CSerializationReadContext::PropertyScope path(context, key);
        auto object = readEntry(game, value, context, independentEntries);
        if (object)
            result.emplace(key, std::move(object));
        else if (context.isStrict())
            throw CSerializationException({CSerializationErrorCode::InvalidInput, context.source(), context.path(),
                                           context.objectType(),
                                           "Failed to deserialize object in map property '" + key + "'"});
    }
    return result;
}

std::shared_ptr<json> array_serialize(const ObjectSet &objects) { return writeCollectionDocument(objects); }

std::set<std::shared_ptr<CGameObject>> array_deserialize(const std::shared_ptr<CGame> &game,
                                                         const std::shared_ptr<json> &document) {
    CSerializationReadContext context;
    return readDocument<ObjectSet>(game, document, context, array_deserialize);
}

std::set<std::shared_ptr<CGameObject>> array_deserialize(const std::shared_ptr<CGame> &game, const json *document,
                                                         CSerializationReadContext &context) {
    std::set<std::shared_ptr<CGameObject>> result;
    if (!document || !document->is_array())
        return result;
    const bool independentEntries =
        context.isRootOperation() && context.state().objectDepth == 0 && !context.state().effects.hasGraph();
    for (std::size_t index = 0; index < document->size(); ++index) {
        context.visit(CSerializationVisit::ArrayEntry);
        CSerializationReadContext::PropertyScope path(context, "[" + std::to_string(index) + "]", {}, true);
        const auto &row = (*document)[index];
        const json *expanded = &row;
        if (document == context.state().tileRows && row.is_array()) {
            // Reuse one private copy per prototype. readGameObject constructs a fresh object with the
            // usual factory, generated name, hooks and strict property checks for every placement.
            auto &prototype = context.state().tilePalette.at(row[0].get<std::size_t>());
            auto &props = prototype.at("properties");
            props["name"] = row[1];
            props["posx"] = row[2];
            props["posy"] = row[3];
            props["posz"] = row[4];
            expanded = &prototype;
        }
        const auto &entry = *expanded;
        if (!entry.is_object()) {
            if (context.isStrict() && !shouldSkipInvalidArrayEntryInStrictMode(context))
                throw CSerializationException({CSerializationErrorCode::InvalidInput, context.source(), context.path(),
                                               context.objectType(),
                                               "Cannot deserialize a missing or non-object game object"});
            vstd::logger::warning("Failed to deserialize object in array", context.path(),
                                  "- skipping non-object entry");
            continue;
        }
        auto object = expanded != &row ? readGameObject(game, expanded, context, true)
                                       : readEntry(game, entry, context, independentEntries);
        if (expanded != &row && !std::dynamic_pointer_cast<CTile>(object))
            throw CSerializationException({CSerializationErrorCode::InvalidInput, context.source(), context.path(),
                                           context.objectType(), "Saved tile prototype did not create a tile"});
        if (!object) {
            if (context.isStrict())
                throw CSerializationException(
                    {CSerializationErrorCode::InvalidInput, context.source(), context.path(), context.objectType(),
                     "Failed to deserialize object in array at index " + std::to_string(index)});
            vstd::logger::warning("Failed to deserialize object in array", context.path(), "- skipping null entry");
        } else {
            result.insert(std::move(object));
        }
    }
    return result;
}

std::type_index CSerialization::getGenericPropertyType(const json *document) {
    if (CJsonUtil::isObject(document))
        return typeid(ObjectPtr);
    if (CJsonUtil::isMap(document))
        return typeid(ObjectMap);
    vstd::logger::warning("Unable to determine JSON property type; treating as object pointer");
    return typeid(ObjectPtr);
}

template <serialization_detail::ObjectValue T>
std::shared_ptr<json> CSerializerFunction<std::shared_ptr<json>, T>::serialize(const T &value) {
    if constexpr (fn::SetLike<T>)
        return array_serialize(value);
    else if constexpr (fn::MapLike<T>)
        return map_serialize(value);
    else
        return object_serialize(value);
}

template <serialization_detail::ObjectValue T>
T CSerializerFunction<std::shared_ptr<json>, T>::deserialize(const std::shared_ptr<CGame> &game,
                                                             const std::shared_ptr<json> &document,
                                                             CSerializationReadContext &context) {
    if constexpr (fn::SetLike<T>)
        return readDocument<T>(game, document, context, array_deserialize);
    else if constexpr (fn::MapLike<T>)
        return readDocument<T>(game, document, context, map_deserialize);
    else
        return object_deserialize(game, document, context);
}

template class CSerializerFunction<std::shared_ptr<json>, ObjectPtr>;
template class CSerializerFunction<std::shared_ptr<json>, ObjectSet>;
template class CSerializerFunction<std::shared_ptr<json>, ObjectMap>;
