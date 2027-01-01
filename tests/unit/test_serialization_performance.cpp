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

#include "core/CGame.h"
#include "core/CGameContext.h"
#include "core/CList.h"
#include "core/CMap.h"
#include "core/CProvider.h"
#include "core/CSaveFormat.h"
#include "core/CSerialization.h"
#include "core/CController.h"
#include "core/CLoader.h"
#include "core/CTypes.h"
#include "object/CBuilding.h"
#include "object/CCreature.h"
#include "object/CEffect.h"
#include "object/CTile.h"
#include "object/CMapObject.h"
#include "object/CPlayer.h"
#include "object/CQuest.h"
#include "object/CWaitState.h"
#include "handler/CFightHandler.h"
#include "handler/CEventHandler.h"
#include "object/CTrigger.h"
#include "ScopedEnvironmentVariable.h"
#include "test_harness.h"
#include "veventloop.h"

#include <algorithm>
#include <array>
#include <chrono>
#include <cstddef>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <map>
#include <memory>
#include <optional>
#include <set>
#include <sstream>
#include <stdexcept>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace {

constexpr int MAP_LOAD_OBJECT_COUNT = 32;
constexpr int MAP_LOAD_PROPERTY_COUNT = 8;
constexpr int EFFECT_GRAPH_ACTOR_COUNT = 8;
constexpr std::size_t EFFECT_GRAPH_BYTES_PER_ACTOR = 8192;

struct CopyTrackedValue {
    int number = 0;
    std::shared_ptr<std::size_t> copies;

    CopyTrackedValue(int number = 0, std::shared_ptr<std::size_t> copies = {})
        : number(number), copies(std::move(copies)) {}
    CopyTrackedValue(const CopyTrackedValue &other) : number(other.number), copies(other.copies) {
        if (copies)
            ++*copies;
    }
    CopyTrackedValue(CopyTrackedValue &&) noexcept = default;
    CopyTrackedValue &operator=(const CopyTrackedValue &other) {
        number = other.number;
        copies = other.copies;
        if (copies)
            ++*copies;
        return *this;
    }
    CopyTrackedValue &operator=(CopyTrackedValue &&) noexcept = default;
    bool operator<(const CopyTrackedValue &other) const { return number < other.number; }
};

using CopyTrackedSet = std::set<CopyTrackedValue>;

class OwnedCollectionProbe : public collection_detail::CSetValues<CopyTrackedValue> {
    V_META(OwnedCollectionProbe, CGameObject,
           V_PROPERTY(OwnedCollectionProbe, CopyTrackedSet, values, getValues, setValues))
};

struct CopyTrackedJson : json {
    std::size_t &copies;
    CopyTrackedJson(json value, std::size_t &copies) : json(std::move(value)), copies(copies) {}
    CopyTrackedJson(const CopyTrackedJson &other) : json(other), copies(other.copies) { ++copies; }
    CopyTrackedJson(CopyTrackedJson &&) noexcept = default;
};

struct TrackedJsonMap {
    std::map<std::string, CopyTrackedJson> values;
    bool is_object() const { return true; }
    std::size_t size() const { return values.size(); }
    std::size_t count(const std::string &key) const { return values.count(key); }
    const CopyTrackedJson &operator[](const std::string &key) const { return values.at(key); }
    const auto &items() const { return values; }
};

void testJsonTextInputsAreBorrowed() {
    using Parse = CJsonUtil::JsonParseResult (*)(std::string, const std::string &, std::source_location);
    using Preview = std::string (*)(std::string, std::size_t);
    using Load = std::shared_ptr<json> (*)(std::string, const std::string &);
    static_assert(std::is_same_v<decltype(&CJsonUtil::parse_expected), Parse>);
    static_assert(std::is_same_v<decltype(&CJsonUtil::preview_json), Preview>);
    static_assert(std::is_same_v<decltype(&CJsonUtil::from_string<>), Load>);

    struct TrackedText {
        const std::string &text;
        int copies = 0;
        operator std::string_view() const { return text; }
        operator std::string() {
            ++copies;
            return text;
        }
    };
    const std::string document = std::string(8190, ' ') + "{}";
    TrackedText input{document};
    expect_true(CJsonUtil::parseExpectedView(input).has_value(), "JSON parsing must accept borrowed input");
    expect_true(CJsonUtil::fromStringView(input) != nullptr, "the shared JSON wrapper must accept borrowed input");
    expect_true(CJsonUtil::previewJsonView(input, 3) == "   ...", "diagnostics must use the requested prefix");
    std::cout << "[performance] JSON input bytes=" << document.size() << " copies=" << input.copies
              << " copyBudget=0\n";
    expect_true(input.copies == 0, "JSON text helpers must accept the view without copying the input");
}

void testDynamicLabelWarningBudget() {
    struct Capture {
        std::ostringstream stream;
        std::streambuf *previous = std::cerr.rdbuf(stream.rdbuf());

        Capture() { vstd::logger::set_sink(vstd::logger::sink::stderr_sink); }
        ~Capture() {
            vstd::logger::set_sink(vstd::logger::sink::disabled);
            std::cerr.rdbuf(previous);
        }
    };
    constexpr std::array labels{"Nouraajd Innkeeper",
                                "Browse drinks",
                                "victorQuest",
                                "  critical  ",
                                "false alarm",
                                "true north",
                                "nullification",
                                "Mayor Irvin",
                                "200 gold from relieved townsfolk.",
                                "1000 gold and the Shadow Blade."};
    std::size_t preserved = 0;
    std::size_t diagnostics = 0;
    bool reportedInvalidInteger = false;
    bool reportedInvalidDocument = false;
    {
        Capture capture;
        for (const auto *text : labels) {
            const auto value = CSerialization::coerceStringProperty(typeid(void), text);
            if (const auto *str = std::get_if<std::string>(&value); str && *str == text)
                ++preserved;
        }
        diagnostics = capture.stream.str().size();
        const auto invalid = CSerialization::coerceStringProperty(typeid(int), "invalid-integer-label");
        const auto *raw = std::get_if<std::string>(&invalid);
        reportedInvalidInteger = raw && *raw == "invalid-integer-label" &&
                                 capture.stream.str().find("invalid-integer-label") != std::string::npos;
        const auto malformed = CJsonUtil::fromStringView("{", "malformed.json");
        reportedInvalidDocument = !malformed && capture.stream.str().find("malformed.json") != std::string::npos;
    }
    expect_true(reportedInvalidInteger, "invalid declared properties must still be diagnosed");
    expect_true(reportedInvalidDocument, "malformed JSON documents must still be diagnosed");
    std::cout << "[performance] dynamic labels=" << labels.size() << " preserved=" << preserved
              << " diagnosticBytes=" << diagnostics << " budget=0\n";
    expect_true(preserved == labels.size() && diagnostics == 0,
                "ordinary dynamic labels must round-trip without JSON warnings");
    for (const auto *literal : {" true ", " false ", " null ", "-2", " [] ", " {} "}) {
        const auto value = CSerialization::coerceStringProperty(typeid(void), literal);
        const auto *parsed = std::get_if<std::shared_ptr<json>>(&value);
        expect_true(parsed && *parsed && (*parsed)->dump() == vstd::trim(literal),
                    "JSON property literals must keep their original interpretation");
    }
}

void testJsonMapClassificationHasZeroEntryCopies() {
    constexpr int entries = 32;
    constexpr int samples = 8;
    std::size_t copies = 0;
    TrackedJsonMap object;
    for (int index = 0; index < entries; ++index) {
        object.values.emplace(
            std::to_string(index),
            CopyTrackedJson(json{{"class", "CGameObject"}, {"properties", {{"values", json::array({1, 2, 3})}}}},
                            copies));
    }
    for (int sample = 0; sample < samples; ++sample) {
        expect_true(CJsonUtil::isMap(&object), "the classification budget must visit every valid object entry");
    }
    expect_true(copies == 0, "JSON map classification must borrow entries with a zero payload-copy budget");
    std::cout << "[performance] JSON map classification entries=" << entries << " samples=" << samples
              << " copies=" << copies << " copyBudget=0\n";
}

template <typename Base> class MetadataCountingObject : public Base {
  public:
    mutable std::size_t metadataCalls = 0;

    std::shared_ptr<vstd::meta> meta() override {
        ++metadataCalls;
        return Base::meta();
    }
    std::shared_ptr<const vstd::meta> meta() const override {
        ++metadataCalls;
        return Base::meta();
    }
};

using ScalarMetadataTile = MetadataCountingObject<CTile>;

class SaveAdmissionBudgetMap : public CMap {
  public:
    std::shared_ptr<vstd::meta> meta() override {
        if (observeGraph) {
            ++graphVisits;
            throw std::runtime_error("intentional save admission graph stop before resource writes");
        }
        return CMap::meta();
    }
    std::shared_ptr<const vstd::meta> meta() const override {
        if (observeGraph) {
            ++graphVisits;
            throw std::runtime_error("intentional save admission graph stop before resource writes");
        }
        return CMap::meta();
    }
    bool observeGraph = false;
    mutable std::size_t graphVisits = 0;
};

class SaveAdmissionBudgetQuest : public CQuest {
  public:
    void captureJournal(bool) override { ++captures; }
    std::size_t captures = 0;
};

void testRejectedSaveAdmissionHasZeroSnapshotWork() {
    constexpr int ATTEMPTS = 256;
    CTypes::register_type<CMap, CGameObject>();
    auto game = std::make_shared<CGame>();
    game->getObjectHandler()->registerType("CPlayerController", [] { return std::make_shared<CPlayerController>(); });
    game->getObjectHandler()->registerType("CPlayerFightController",
                                           [] { return std::make_shared<CPlayerFightController>(); });
    auto map = std::make_shared<SaveAdmissionBudgetMap>();
    map->setGame(game);
    map->setMapName("empty");
    game->setMap(map);
    auto player = std::make_shared<CPlayer>();
    player->setGame(game);
    player->setName("player");
    player->setController(std::make_shared<CPlayerController>());
    player->setFightController(std::make_shared<CPlayerFightController>());
    auto quest = std::make_shared<SaveAdmissionBudgetQuest>();
    quest->setGame(game);
    player->setQuests({quest});
    map->setObjects({player});
    expect_true(map->getPlayer() == player, "the rejection budget must include an actual journal owner");
    const auto resources = game->getResourcesProvider();
    const auto slot =
        "performance-save-admission-" + std::to_string(std::chrono::steady_clock::now().time_since_epoch().count());
    auto operation = map->tryBeginUnsafeOperation();
    expect_true(operation.has_value(), "the zero-work budget must hold real unsafe admission");
    if (!operation) {
        game->getContext()->shutdown();
        return;
    }
    map->observeGraph = true;
    int rejected = 0;
    for (int index = 0; index < ATTEMPTS; ++index) {
        rejected += !CMapLoader::saveWithResult(map, slot);
    }
    const auto captures = quest->captures;
    const auto graphVisits = map->graphVisits;
    const int providerOutputs = !resources->getPath(CSaveFormat::primaryPath(slot)).empty() +
                                !resources->getPath(CSaveFormat::backupPath(slot)).empty();
    expect_true(rejected == ATTEMPTS && captures == 0 && graphVisits == 0 && providerOutputs == 0,
                "each rejected save must have zero journal/graph work and create no primary or backup output");
    operation->finish();
    expect_true(!CMapLoader::saveWithResult(map, slot) && quest->captures == 1 && map->graphVisits == 1,
                "the released positive control must reach journal capture and the intentional graph stop once");
    map->observeGraph = false;
    std::cout << "[performance] rejected save admission: attempts=" << ATTEMPTS << " rejected=" << rejected
              << " journal=" << captures << " graph=" << graphVisits << " providerOutputs=" << providerOutputs
              << " workBudget=0 controlJournal=" << quest->captures << " controlGraph=" << map->graphVisits << '\n';
    game->getContext()->shutdown();
}
class RejectedEncounterController : public CFightController {
  public:
    int starts = 0;
    int actions = 0;
    int ends = 0;
    void start(std::shared_ptr<CCreature>, std::shared_ptr<CCreature>) override { ++starts; }
    bool control(std::shared_ptr<CCreature>, std::shared_ptr<CCreature>) override {
        ++actions;
        return true;
    }
    bool isCancelled(std::shared_ptr<CCreature>, std::shared_ptr<CCreature>) override { return true; }
    void end(std::shared_ptr<CCreature>, std::shared_ptr<CCreature>) override { ++ends; }
};

void testSnapshotAdmissionRejectsEncountersBeforeMutation() {
    constexpr int ATTEMPTS = 64;
    auto game = std::make_shared<CGame>();
    auto map = std::make_shared<CMap>();
    map->setGame(game);
    game->setMap(map);
    map->setBoolProperty("guardNativeEncounterSaves", true);
    auto attacker = std::make_shared<CCreature>();
    auto enemy = std::make_shared<CCreature>();
    auto attackerController = std::make_shared<RejectedEncounterController>();
    auto enemyController = std::make_shared<RejectedEncounterController>();
    for (const auto &actor : {attacker, enemy}) {
        actor->setGame(game);
        actor->setBaseStats(std::make_shared<CStats>());
        actor->setLevelStats(std::make_shared<CStats>());
        actor->getBaseStats()->setMainStat("strength");
        actor->getBaseStats()->setStamina(10);
        actor->getBaseStats()->setAgility(10);
        actor->setLevel(1);
        actor->setHp(10);
    }
    attacker->setName("rejectedEncounterAttacker");
    enemy->setName("rejectedEncounterEnemy");
    attacker->setAffiliation("admissionSideA");
    enemy->setAffiliation("admissionSideB");
    attacker->setFightController(attackerController);
    enemy->setFightController(enemyController);
    map->setObjects({attacker, enemy});
    map->setStringProperty("combatHistory", "bounded admission sentinel");
    auto snapshot = map->tryBeginSaveSnapshot();
    expect_true(snapshot.has_value(), "the rejection work budget must own real snapshot admission");
    int rejected = 0;
    for (int index = 0; index < ATTEMPTS; ++index) {
        rejected += CFightHandler::fightManyResult(attacker, {enemy}).outcome == CFightOutcome::Invalid;
    }
    const int starts = attackerController->starts + enemyController->starts;
    const int actions = attackerController->actions + enemyController->actions;
    const int ends = attackerController->ends + enemyController->ends;
    expect_true(rejected == ATTEMPTS && starts == 0 && actions == 0 && ends == 0 &&
                    map->getStringProperty("combatHistory") == "bounded admission sentinel",
                "rejected encounters must perform zero controller callbacks and no combat-history writes");
    std::cout << "[performance] snapshot-rejected encounters: attempts=" << ATTEMPTS << " rejected=" << rejected
              << " starts=" << starts << " actions=" << actions << " ends=" << ends << " callbackBudget=0\n";
    snapshot.reset();
    game->getContext()->shutdown();
}
void testScalarPropertyMetadataWorkIsBounded() {
    constexpr std::size_t tileCount = 32;
    constexpr std::size_t propertyCount = 5;
    std::size_t directCalls = 0;
    std::size_t decodedCalls = 0;
    CSerializationReadContext context(true, "performance.scalarMetadata");
    for (std::size_t index = 0; index < tileCount; ++index) {
        auto direct = std::make_shared<ScalarMetadataTile>();
        auto decoded = std::make_shared<ScalarMetadataTile>();
        direct->metadataCalls = decoded->metadataCalls = 0;
        direct->setStringProperty("animation", "images/tiles/ground");
        direct->setStringProperty("label", "Ground");
        direct->setStringProperty("tileType", "ground");
        direct->setBoolProperty("canStep", true);
        direct->setNumericProperty("movementCost", 2);
        CSerialization::setProperty(decoded, "animation", json("images/tiles/ground"), context);
        CSerialization::setProperty(decoded, "label", json("Ground"), context);
        CSerialization::setProperty(decoded, "tileType", json("ground"), context);
        CSerialization::setProperty(decoded, "canStep", json(true), context);
        CSerialization::setProperty(decoded, "movementCost", json(2), context);
        directCalls += direct->metadataCalls;
        decodedCalls += decoded->metadataCalls;
        expect_true(decoded->getAnimation() == direct->getAnimation() &&
                        decoded->getStringProperty("label") == direct->getStringProperty("label") &&
                        decoded->getTileType() == direct->getTileType() && decoded->canStep() == direct->canStep() &&
                        decoded->getMovementCost() == direct->getMovementCost(),
                    "bounded scalar metadata work must preserve the initialized tile properties");
    }
    // Each public decode scopes the property's type name and resolves its scalar type once.
    const auto budget = directCalls + 2 * tileCount * propertyCount;
    std::cout << "[performance] scalar metadata calls=" << decodedCalls << " direct=" << directCalls
              << " budget=" << budget << '\n';
    expect_true(decodedCalls <= budget, "scalar decoding must not repeat the reflected property type lookup");
}

void testSerializationUsesEnumeratedProperties() {
    CTypes::register_type<CGameObject>();
    CTypes::register_type<CTile>();
    auto tile = std::make_shared<ScalarMetadataTile>();
    tile->setTileType("ground");
    tile->setMovementCost(2);
    tile->metadataCalls = 0;
    const auto baseline = object_serialize(tile);
    const auto baselineCalls = tile->metadataCalls;

    constexpr std::size_t extraProperties = 64;
    auto expected = *baseline;
    for (std::size_t index = 0; index < extraProperties; ++index) {
        const auto key = "field" + std::to_string(index);
        tile->setNumericProperty(key, static_cast<int>(index));
        expected["properties"][key] = static_cast<int>(index);
    }
    tile->metadataCalls = 0;
    const auto encoded = object_serialize(tile);
    const auto populatedCalls = tile->metadataCalls;
    std::cout << "[performance] serialization metadata calls=" << populatedCalls << " baseline=" << baselineCalls
              << " addedProperties=" << extraProperties << '\n';
    expect_true(encoded->dump() == expected.dump(),
                "writing through enumerated descriptors must preserve every reflected value");
    expect_true(populatedCalls <= baselineCalls,
                "serializing extra dynamic properties must not repeat metadata lookups for each property");
}

void testPrimitiveCollectionReusesValuesDescriptor() {
    using List = MetadataCountingObject<CListInt>;
    CTypes::registerPrimitiveType<List, std::set<int>>();
    auto list = std::make_shared<List>();
    list->setValues({8, 2, 5});
    auto document = std::make_shared<json>();
    list->metadataCalls = 0;
    CSerialization::setProperty(document, "numbers", std::static_pointer_cast<CGameObject>(list));
    std::cout << "[performance] primitive collection metadata calls=" << list->metadataCalls << " budget=1\n";
    expect_true(document->dump() == R"({"numbers":[2,5,8]})",
                "a reflected primitive collection must serialize as the original flat array");
    expect_true(list->metadataCalls <= 1, "writing a primitive collection must reuse its values descriptor");
}

void testSerializationProgressRecordBudget() {
    ScopedEnvironmentVariable environment("GAME_SAVE_STAGE_DIAGNOSTICS", "1");
    constexpr std::size_t visits = 65536;
    constexpr int independentRoots = 512;
    for (int index = 0; index < independentRoots; ++index) {
        auto document = std::make_shared<json>();
        CSerializationWriteContext context("unadmitted-construction-root");
        CSerialization::setProperty(document, "index", std::any(index), context);
        expect_true(document->at("index").get<int>() == index && context.progressCounters().visits == 0 &&
                        context.progressCounters().records == 0 && context.progressCounters().bytes == 0,
                    "sequential unadmitted construction roots must never multiply the diagnostic record budget");
    }
    CSerializationProgress progress;
    progress.begin("write");
    for (std::size_t index = 0; index < visits; ++index)
        progress.visit(CSerializationVisit::Property);
    progress.finished();
    progress.end();
    const auto counts = progress.counters();
    expect_true(counts.visits == visits && counts.properties == visits && counts.objects == 0 &&
                    counts.mapEntries == 0 && counts.arrayEntries == 0 && counts.records == 11 &&
                    counts.records <= 32 && counts.bytes <= counts.records * 512,
                "fixed serialization visits must emit only begin, nine power-of-four progress records, and end");
    environment.set("0");
    progress.begin("read");
    for (std::size_t index = 0; index < visits; ++index)
        progress.visit(CSerializationVisit::Property);
    progress.end();
    expect_true(progress.counters().visits == 0 && progress.counters().records == 0 && progress.counters().bytes == 0,
                "disabled serialization diagnostics must do no counter or output work for the same workload");
    std::cout << "[performance] serialization-progress visits=" << visits << " records=" << counts.records
              << " bytes=" << counts.bytes << " recordBudget=32 recordBytesBudget=512 disabledWork=0"
              << " unadmittedRoots=" << independentRoots << " unadmittedRecords=0\n";
}

void testTypedCodecWorkIsBoundedPerOperation() {
    struct Work {
        std::size_t encodes = 0;
        std::size_t decodes = 0;
    };
    constexpr int operation_count = 512;
    auto work = std::make_shared<Work>();
    auto copies = std::make_shared<std::size_t>(0);
    auto encode = [work](const CopyTrackedValue &value) -> CSerializationResult<json> {
        ++work->encodes;
        return json(value.number);
    };
    auto decode = [work, copies](const std::shared_ptr<CGame> &,
                                 const json &document) -> CSerializationResult<CopyTrackedValue> {
        ++work->decodes;
        return CopyTrackedValue{document.get<int>(), copies};
    };
    CTypes::registerJsonCodec<CopyTrackedValue>(encode, decode);
    CTypedJsonCodec<CopyTrackedValue> direct(encode, decode);
    auto unpack = [](std::any &&value) { return std::any_cast<CopyTrackedValue>(std::move(value)); };
    const auto registered = CTypes::codecCount();
    for (bool useDirect : {false, true}) {
        *work = {};
        std::size_t decodeCopies = 0;
        for (int index = 0; index < operation_count; ++index) {
            const CopyTrackedValue input{index, copies};
            auto encoded = useDirect ? direct.serialize(input) : CSerialization::serializeExpected(input);
            expect_true(encoded.has_value(), "bounded typed codec workload must serialize");
            if (!encoded)
                continue;
            const auto beforeDecode = *copies;
            auto decoded = useDirect ? direct.deserialize(nullptr, *encoded).transform(unpack)
                                     : CSerialization::deserializeExpected<CopyTrackedValue>(nullptr, *encoded);
            decodeCopies += *copies - beforeDecode;
            expect_true(decoded && decoded->number == index, "bounded typed codec workload must round-trip");
        }
        std::cout << "Typed JSON codec work: operations=" << operation_count << " encodes=" << work->encodes
                  << " decodes=" << work->decodes << " registry=" << CTypes::codecCount()
                  << " decodeCopies=" << decodeCopies << " decodeCopyBudget=0 direct=" << useDirect << '\n';
        expect_true(work->encodes == operation_count && work->decodes == operation_count,
                    "one codec invocation is permitted per encode/decode operation");
        expect_true(CTypes::codecCount() == registered, "codec execution must never mutate registry entries");
        expect_true(decodeCopies == 0, "owned decoded values must reach the caller without payload copies");
    }
}

void testOwnedPropertyAndCollectionValuesHaveZeroCopies() {
    constexpr int entries = 32;
    auto copies = std::make_shared<std::size_t>(0);
    auto decodes = std::make_shared<std::size_t>(0);
    struct Payload {
        std::uintptr_t address = 0;
        std::size_t encodes = 0;
    };
    auto payload = std::make_shared<Payload>();
    CTypes::registerJsonType<CopyTrackedValue>(
        [payload](const CopyTrackedValue &value) {
            json document{{"number", value.number}};
            payload->address = reinterpret_cast<std::uintptr_t>(&document.at("number"));
            ++payload->encodes;
            return document;
        },
        [copies, decodes](const std::shared_ptr<CGame> &, const json &document) {
            ++*decodes;
            return CopyTrackedValue{document.at("number").get<int>(), copies};
        });
    auto object = std::make_shared<CGameObject>();
    object->setProperty("tracked", CopyTrackedValue{0, copies});
    CSerializationReadContext context;
    for (int index = 0; index < entries; ++index) {
        CSerialization::setProperty(object, "tracked", json{{"number", index}}, context);
    }
    const auto propertyCopies = *copies;
    expect_true(propertyCopies == 0 && *decodes == entries,
                "decoded custom properties must be stored with one codec call and zero payload copies");
    expect_true(object->getProperty<CopyTrackedValue>("tracked").number == entries - 1,
                "the owned custom setter chain must preserve the final decoded value");

    std::size_t transfers = 0;
    auto checkPayload = [&](const json &entry) {
        const auto &number = entry.at("properties").at("tracked").at("number");
        expect_true(number.get<int>() == entries - 1, "each writer must preserve the tracked value");
        transfers += reinterpret_cast<std::uintptr_t>(&number) == payload->address;
    };
    checkPayload(*object_serialize(object));
    checkPayload(array_serialize({object})->at(0));
    checkPayload(map_serialize({{"probe", object}})->at("probe"));
    std::cout << "[performance] reflected JSON encodes=" << payload->encodes << " transfers=" << transfers
              << " expected=3 copyBudget=0\n";
    expect_true(payload->encodes == 3 && transfers == 3,
                "object, array and map writers must retain the nodes produced by the property codec");

    CTypes::register_type_metadata<OwnedCollectionProbe, CGameObject>();
    auto list = std::make_shared<OwnedCollectionProbe>();
    CopyTrackedSet values;
    for (int index = 0; index < entries; ++index)
        values.emplace(index, copies);
    *copies = 0;
    list->setProperty("values", std::move(values));
    const auto setCopies = *copies;
    expect_true(setCopies == 0, "owned reflected collections must reach list storage without copying elements");
    auto snapshot = list->getValues();
    expect_true(snapshot.size() == entries && *copies == entries,
                "collection getters must retain independently owned snapshots");
    *copies = 0;
    list->setValues(snapshot);
    const auto borrowedCopies = *copies;
    expect_true(snapshot.size() == entries && borrowedCopies == entries,
                "borrowed collection setters must copy the input once without consuming it");
    snapshot.clear();
    *copies = 0;
    list->addValue(CopyTrackedValue{entries, copies});
    const auto addCopies = *copies;
    expect_true(addCopies == 0 && list->getValues().size() == entries + 1,
                "adding an owned value must transfer it while preserving independently cleared snapshots");

    collection_detail::CValues<std::map<int, CopyTrackedValue>> map;
    std::map<int, CopyTrackedValue> namedValues;
    for (int index = 0; index < entries; ++index)
        namedValues.emplace(index, CopyTrackedValue{index, copies});
    *copies = 0;
    map.setValues(std::move(namedValues));
    const auto mapCopies = *copies;
    auto mapSnapshot = map.getValues();
    expect_true(mapCopies == 0 && mapSnapshot.size() == entries && mapSnapshot.at(entries - 1).number == entries - 1,
                "owned map setters must transfer their entries and preserve snapshot values");

    struct CopyOnlyValue {
        int number;
        explicit CopyOnlyValue(int number) : number(number) {}
        CopyOnlyValue(const CopyOnlyValue &) = default;
        CopyOnlyValue(CopyOnlyValue &&) = delete;
        bool operator<(const CopyOnlyValue &other) const { return number < other.number; }
    };
    collection_detail::CSetValues<CopyOnlyValue> copyOnlyList;
    const CopyOnlyValue copyOnly{7};
    copyOnlyList.addValue(copyOnly);
    const auto copyOnlySnapshot = copyOnlyList.getValues();
    expect_true(copyOnlySnapshot.size() == 1 && copyOnlySnapshot.begin()->number == 7 && copyOnly.number == 7,
                "collection insertion must retain support for borrowed copy-only elements");

    std::cout << "[performance] owned serialization entries=" << entries << " propertyCopies=" << propertyCopies
              << " setCopies=" << setCopies << " mapCopies=" << mapCopies << " addCopies=" << addCopies
              << " ownedCopyBudget=0 borrowedCopies=" << borrowedCopies << " borrowedCopyBudget=" << entries << '\n';
}

class EffectSerializationProbe : public CCreature {
    V_META(EffectSerializationProbe, CCreature,
           V_PROPERTY(EffectSerializationProbe, int, serializationVisit, getSerializationVisit, setSerializationVisit))

  public:
    int getSerializationVisit() {
        ++serializationVisits;
        return 1;
    }

    void setSerializationVisit(int) {}

    static inline std::size_t serializationVisits = 0;
};

class MapLoadNotificationProbe : public CMapObject {
    V_META(MapLoadNotificationProbe, CMapObject,
           V_METHOD(MapLoadNotificationProbe, onPropertyChanged, void, std::string),
           V_METHOD(MapLoadNotificationProbe, onPropertiesChanged, void, std::set<std::string>))

  public:
    void onPropertyChanged(std::string) { ++property_changed_calls; }

    void onPropertiesChanged(std::set<std::string> property_names) {
        ++properties_changed_calls;
        changed_property_batches.push_back(std::move(property_names));
    }

    int property_changed_calls = 0;
    int properties_changed_calls = 0;
    std::vector<std::set<std::string>> changed_property_batches;
};

void drain_event_loop() {
    auto loop = vstd::event_loop<>::instance();
    for (int i = 0; i < 5; ++i) {
        loop->run();
    }
}

void connect_notifications(const std::shared_ptr<MapLoadNotificationProbe> &object) {
    object->connect("propertyChanged", object, "onPropertyChanged");
    object->connect("propertiesChanged", object, "onPropertiesChanged");
}

json make_observed_object_json(int index) {
    json object = json::object();
    object["type"] = "MapLoadNotificationProbe";
    object["name"] = "observedObject" + std::to_string(index);
    object["width"] = 16;
    object["height"] = 16;
    object["x"] = 16 * (index % 8);
    object["y"] = 16 * (index / 8);

    auto &properties = object["properties"];
    properties["label"] = "observed";
    properties["description"] = "bulk-loaded";
    properties["threat"] = index;
    properties["rank"] = index % 4;
    properties["active"] = true;
    properties["phase"] = "load";
    properties["score"] = index * 3;
    properties["visible"] = false;
    return object;
}

std::shared_ptr<json> make_map_json() {
    auto map_config = std::make_shared<json>(json::object());
    json layer = json::object();
    layer["type"] = "objectgroup";
    layer["properties"]["level"] = 0;
    layer["objects"] = json::array();
    for (int i = 0; i < MAP_LOAD_OBJECT_COUNT; ++i) {
        layer["objects"][layer["objects"].size()] = make_observed_object_json(i);
    }
    (*map_config)["layers"] = json::array({layer});
    return map_config;
}

void testPublishedWaypointsRestoreInOneBatch() {
    constexpr int count = 64;
    auto map = std::make_shared<CMap>();
    map->setXBounds({{0, count - 1}});
    map->setWrapX({{0, 1}});
    std::set<std::shared_ptr<CMapObject>> objects;
    auto waypoint = [&](const std::string &name, int x) {
        auto building = std::make_shared<CBuilding>();
        building->setName(name);
        building->setCoords(Coords(x + count, 3, 0));
        building->setBoolProperty("waypoint", true);
        building->setNumericProperty("x", x - count);
        building->setNumericProperty("y", 7);
        building->setNumericProperty("z", 0);
        objects.insert(building);
        return building;
    };
    for (int i = 0; i < count; ++i)
        waypoint("gate" + std::to_string(i), i);
    waypoint("unpublished", 0)->setBoolProperty("waypoint", false);
    waypoint("disabled", 1)->setEnabled(false);
    waypoint("missingExit", 2)->setStringProperty("exit", "missing");
    waypoint("movedExit", 3)->setStringProperty("exit", "gate3");
    waypoint("wrongExitType", 4)->setNumericProperty("exit", 4);
    auto incomplete = std::make_shared<CBuilding>();
    incomplete->setName("incomplete");
    incomplete->setBoolProperty("waypoint", true);
    incomplete->setStringProperty("x", "0");
    objects.insert(incomplete);
    map->setObjectsChecked(std::move(objects));
    const CNavigationEdge existing{Coords(0, 0, 0), Coords(0, 5, 0), true, true, 8, "bridge"};
    map->registerNavigationEdge(existing);
    const auto revision = map->getNavigationRevision();
    const auto epoch = map->getRoutingEpoch();

    map->restorePublishedWaypoints();
    const auto edges = map->navigationEdgesSnapshot();
    expect_true(edges.size() == count + 1 && edges.front() == existing,
                "load must retain existing links and only restore complete published destinations");
    for (int i = 0; i < count; ++i) {
        const CNavigationEdge expected{Coords(i, 3, 0), Coords(i, 7, 0), true, false, 1, "gate" + std::to_string(i)};
        expect_true(std::ranges::count(edges, expected) == 1,
                    "every directed waypoint must be normalized exactly once");
    }
    map->restorePublishedWaypoints();
    const auto revisions = map->getNavigationRevision() - revision;
    const auto invalidations = map->getRoutingEpoch() - epoch;
    std::cout << "[performance] published waypoints=" << count << " revisions=" << revisions
              << " routingInvalidations=" << invalidations << " budget=1\n";
    expect_true(map->navigationEdgesSnapshot() == edges && revisions == 1 && invalidations == 1,
                "restoring a batch twice must invalidate routing once without appending duplicate edges");
}

void test_map_load_property_notifications_are_bounded_per_object() {
    CTypes::register_type_metadata<MapLoadNotificationProbe, CMapObject, CGameObject>();

    auto game = std::make_shared<CGame>();
    auto map = std::make_shared<CMap>();
    map->setGame(game);
    game->setMap(map);

    std::vector<std::shared_ptr<MapLoadNotificationProbe>> objects;
    objects.reserve(MAP_LOAD_OBJECT_COUNT);
    for (int i = 0; i < MAP_LOAD_OBJECT_COUNT; ++i) {
        auto object = std::make_shared<MapLoadNotificationProbe>();
        connect_notifications(object);
        objects.push_back(object);
    }

    std::size_t next_object = 0;
    game->getObjectHandler()->registerType("MapLoadNotificationProbe", [&objects, &next_object]() {
        if (next_object >= objects.size()) {
            return std::make_shared<MapLoadNotificationProbe>();
        }
        return objects[next_object++];
    });

    CMapLoader::loadFromTmx(map, make_map_json());
    drain_event_loop();

    int property_changed_calls = 0;
    int properties_changed_calls = 0;
    int changed_property_names = 0;
    for (const auto &object : objects) {
        property_changed_calls += object->property_changed_calls;
        properties_changed_calls += object->properties_changed_calls;
        for (const auto &batch : object->changed_property_batches) {
            changed_property_names += static_cast<int>(batch.size());
        }
    }

    expect_true(next_object == objects.size(), "map load should instantiate every observed object");
    expect_true(map->getObjects().size() == static_cast<std::size_t>(MAP_LOAD_OBJECT_COUNT),
                "map load should add every observed object to the map");
    expect_true(property_changed_calls == 0,
                "bulk map object property load should suppress per-property notifications");
    expect_true(properties_changed_calls == MAP_LOAD_OBJECT_COUNT,
                "bulk map object property load should emit one batch notification per object");
    expect_true(changed_property_names == MAP_LOAD_OBJECT_COUNT * MAP_LOAD_PROPERTY_COUNT,
                "bulk map object property load should preserve every changed property name in batches");
}

std::size_t countSerializedCreatures(const json &value) {
    std::size_t count = 0;
    if (value.is_object() && value.value("class", std::string()) == "EffectSerializationProbe" &&
        value.contains("properties")) {
        ++count;
    }
    if (value.is_object()) {
        for (const auto &[key, child] : value.items()) {
            count += countSerializedCreatures(child);
        }
    } else if (value.is_array()) {
        for (const auto &child : value) {
            count += countSerializedCreatures(child);
        }
    }
    return count;
}

void testMutualEffectGraphSerializationHasBoundedActorDefinitions() {
    CTypes::register_type<CGameObject>();
    CTypes::register_type<CMapObject, CGameObject>();
    CTypes::register_type<CMap, CGameObject>();
    CTypes::register_type<CCreature, CMapObject, CGameObject>();
    CTypes::register_type<EffectSerializationProbe, CCreature, CMapObject, CGameObject>();
    CTypes::register_type<CEffect, CGameObject>();
    CTypes::register_type<CStats, CGameObject>();
    CTypes::register_type<CController, CGameObject>();
    auto game = std::make_shared<CGame>();
    for (const auto &[name, builder] : *CTypes::builders()) {
        game->getObjectHandler()->registerType(name, builder);
    }
    auto map = std::make_shared<CMap>();
    map->setGame(game);
    game->setMap(map);
    std::vector<std::shared_ptr<CCreature>> actors;
    for (int index = 0; index <= EFFECT_GRAPH_ACTOR_COUNT; ++index) {
        auto actor = std::make_shared<EffectSerializationProbe>();
        actor->setGame(game);
        actor->setName("effectActor" + std::to_string(index));
        actor->setLevel(1);
        actor->setHp(10);
        actors.push_back(actor);
    }
    std::set<std::shared_ptr<CMapObject>> map_actors(actors.begin(), actors.end() - 1);
    map->setObjects(map_actors);
    for (int index = 0; index < EFFECT_GRAPH_ACTOR_COUNT; ++index) {
        for (int kind = 0; kind < 2; ++kind) {
            auto effect = std::make_shared<CEffect>();
            effect->setGame(game);
            effect->setName(kind == 0 ? "mutualWard" : "detachedWard");
            effect->setDuration(6);
            effect->getBonus()->setArmor(3);
            effect->setCaster(kind == 0 ? actors[(index + 1) % EFFECT_GRAPH_ACTOR_COUNT] : actors.back());
            effect->setVictim(actors[index]);
            effect->apply(actors[index]);
            actors[index]->addEffect(effect);
        }
    }

    using ObjectJson = CSerializerFunction<std::shared_ptr<json>, std::shared_ptr<CGameObject>>;
    EffectSerializationProbe::serializationVisits = 0;
    auto serialized = ObjectJson::serialize(map);
    const auto definitions = countSerializedCreatures(*serialized);
    const auto visits = EffectSerializationProbe::serializationVisits;
    const auto bytes = serialized->dump().size();
    const auto max_bytes = EFFECT_GRAPH_BYTES_PER_ACTOR * actors.size();
    std::cout << "effect graph: actors=" << actors.size() << " definitions=" << definitions << " visits=" << visits
              << " bytes=" << bytes << " byteBudget=" << max_bytes << "\n";
    expect_true(definitions == actors.size(),
                "cyclic effects and repeated caster references must serialize exactly one definition per actor");
    expect_true(bytes <= max_bytes, "the fixed mutual-effect workload must remain within its serialized size budget");
    expect_true(visits == actors.size(),
                "each referenced actor's properties must be visited exactly once per snapshot");

    CSerialization::StrictScope strict;
    auto restored = std::dynamic_pointer_cast<CMap>(ObjectJson::deserialize(game, serialized, strict));
    expect_true(restored && restored->getObjects().size() == EFFECT_GRAPH_ACTOR_COUNT,
                "loading the effect graph must not add the detached caster to the map");
    std::shared_ptr<CCreature> detached;
    if (restored) {
        for (int index = 0; index < EFFECT_GRAPH_ACTOR_COUNT; ++index) {
            auto actor = std::dynamic_pointer_cast<CCreature>(restored->getObjectByName(actors[index]->getName()));
            auto next = restored->getObjectByName(actors[(index + 1) % EFFECT_GRAPH_ACTOR_COUNT]->getName());
            expect_true(actor && actor->getEffects().size() == 2, "every actor must retain both effects after loading");
            if (!actor) {
                continue;
            }
            for (const auto &effect : actor->getEffects()) {
                expect_true(effect->getVictim() == actor, "each restored effect must resolve its actual owning victim");
                expect_true(effect->getTimeLeft() == 5 && effect->getBonus()->getArmor() == 3,
                            "bounded serialization must retain active effect state");
                if (effect->getName() == "mutualWard") {
                    expect_true(effect->getCaster() == next, "mutual actor references must resolve without duplicates");
                } else {
                    if (!detached) {
                        detached = effect->getCaster();
                    }
                    expect_true(detached && effect->getCaster() == detached,
                                "all external effects must share the one restored detached caster");
                }
            }
        }
        for (const auto &object : restored->getObjects()) {
            if (auto actor = std::dynamic_pointer_cast<CCreature>(object)) {
                actor->setEffects({});
            }
        }
    }
    for (const auto &actor : actors) {
        actor->setEffects({});
    }
}

class TerminalSerializationProbe : public CPlayer {
    V_META(TerminalSerializationProbe, CPlayer,
           V_PROPERTY(TerminalSerializationProbe, int, serializationVisit, getSerializationVisit,
                      setSerializationVisit))

  public:
    int getSerializationVisit() {
        ++serializationVisits;
        return 1;
    }
    void setSerializationVisit(int) {}
    static inline std::size_t serializationVisits = 0;
};

std::size_t countTerminalActorDefinitions(const json &value) {
    std::size_t count = 0;
    if (value.is_object() && value.value("class", std::string()) == "TerminalSerializationProbe" &&
        value.contains("properties")) {
        ++count;
    }
    if (value.is_object()) {
        for (const auto &[key, child] : value.items()) {
            count += countTerminalActorDefinitions(child);
        }
    } else if (value.is_array()) {
        for (const auto &child : value) {
            count += countTerminalActorDefinitions(child);
        }
    }
    return count;
}

std::size_t countTerminalPlayerTriggers(const std::shared_ptr<CMap> &map) {
    std::size_t count = 0;
    for (const auto &trigger : map->getEventHandler()->getTriggers()) {
        if (trigger && trigger->getObject() == "player") {
            ++count;
        }
    }
    return count;
}

void testRetainedTerminalPlayerWorkIsBounded() {
    constexpr int LOOKUPS = 128;
    constexpr int SNAPSHOTS = 4;
    constexpr std::size_t ACTOR_DEFINITIONS = 1;
    // Reuse the existing per-owner graph budget for one map and one retained player.
    constexpr std::size_t BYTE_BUDGET = EFFECT_GRAPH_BYTES_PER_ACTOR * 2;
    CTypes::register_type<CGameObject>();
    CTypes::register_type<CMapObject, CGameObject>();
    CTypes::register_type<CMap, CGameObject>();
    CTypes::register_type<CCreature, CMapObject, CGameObject>();
    CTypes::register_type<CPlayer, CCreature, CMapObject, CGameObject>();
    CTypes::register_type<TerminalSerializationProbe, CPlayer, CCreature, CMapObject, CGameObject>();
    CTypes::register_type<CStats, CGameObject>();
    CTypes::register_type<CController, CGameObject>();
    CTypes::register_type<CPlayerController, CController, CGameObject>();
    CTypes::register_type<CFightController, CGameObject>();
    CTypes::register_type<CPlayerFightController, CFightController, CGameObject>();
    auto game = std::make_shared<CGame>();
    for (const auto &[name, builder] : *CTypes::builders()) {
        game->getObjectHandler()->registerType(name, builder);
    }
    auto map = std::make_shared<CMap>();
    map->setGame(game);
    game->setMap(map);
    map->setPermanentPlayerDeath(true);
    auto player = std::make_shared<TerminalSerializationProbe>();
    player->setGame(game);
    player->setName("player");
    player->setLevel(1);
    player->setHp(0);
    map->setDefeatedPlayer(player);
    map->setObjectProperty<CGameObject>("terminalPlayerAlias", player);
    std::string error;
    expect_true(map->restorePlayerAfterLoad(error),
                "the terminal budget must begin with one valid retained dead player");
    const auto revision = map->getNavigationRevision();
    const auto objects = map->getObjects().size();
    const auto triggers = countTerminalPlayerTriggers(map);
    TerminalSerializationProbe::serializationVisits = 0;
    for (int repeat = 0; repeat < LOOKUPS; ++repeat) {
        expect_true(map->getPlayer() == player, "terminal lookups must reuse the exact retained identity");
    }
    expect_true(!player->isAlive() && !map->getObjectByName("player") && objects == 0 &&
                    map->getObjects().size() == objects && map->getNavigationRevision() == revision &&
                    countTerminalPlayerTriggers(map) == triggers &&
                    TerminalSerializationProbe::serializationVisits == 0,
                "128 cached terminal lookups must add no registry, navigation, trigger or serialization work");
    using ObjectJson = CSerializerFunction<std::shared_ptr<json>, std::shared_ptr<CGameObject>>;
    std::size_t max_bytes = 0;
    for (int snapshot = 0; snapshot < SNAPSHOTS; ++snapshot) {
        const auto visits_before = TerminalSerializationProbe::serializationVisits;
        auto document = ObjectJson::serialize(map);
        const auto definitions = countTerminalActorDefinitions(*document);
        const auto bytes = document->dump().size();
        max_bytes = std::max(max_bytes, bytes);
        expect_true(definitions == ACTOR_DEFINITIONS &&
                        TerminalSerializationProbe::serializationVisits == visits_before + ACTOR_DEFINITIONS &&
                        bytes <= BYTE_BUDGET,
                    "each terminal snapshot must visit and define one retained actor within the fixed graph budget");
        CSerialization::StrictScope strict;
        auto restored = std::dynamic_pointer_cast<CMap>(ObjectJson::deserialize(game, document, strict));
        std::string restore_error;
        const bool valid = restored && restored->restorePlayerAfterLoad(restore_error);
        expect_true(valid, "every bounded terminal snapshot must restore without resurrection");
        if (!valid) {
            continue;
        }
        auto actual = restored->getPlayer();
        const auto restored_revision = restored->getNavigationRevision();
        const auto restored_triggers = countTerminalPlayerTriggers(restored);
        for (int repeat = 0; repeat < LOOKUPS; ++repeat) {
            expect_true(restored->getPlayer() == actual,
                        "restored terminal lookups must reuse their captured identity");
        }
        expect_true(actual && !actual->isAlive() && restored->getDefeatedPlayer() == actual &&
                        restored->getObjectProperty<CGameObject>("terminalPlayerAlias") == actual &&
                        !restored->getObjectByName("player") && restored->getObjects().empty() &&
                        restored->getNavigationRevision() == restored_revision &&
                        countTerminalPlayerTriggers(restored) == restored_triggers,
                    "restored terminal lookup must preserve alias, empty registry, navigation and trigger counts");
    }
    expect_true(TerminalSerializationProbe::serializationVisits == SNAPSHOTS * ACTOR_DEFINITIONS,
                "the four snapshots must perform exactly four retained-player property visits");
    std::cout << "[performance] terminal player: lookups=" << LOOKUPS << " snapshots=" << SNAPSHOTS
              << " restoredLookups=" << LOOKUPS * SNAPSHOTS << " actorDefinitions=" << ACTOR_DEFINITIONS
              << " visits=" << TerminalSerializationProbe::serializationVisits << " maxBytes=" << max_bytes
              << " byteBudget=" << BYTE_BUDGET << " objects=" << objects << " triggers=" << triggers << '\n';
    game->getContext()->shutdown();
}

std::size_t countSavedWaitDefinitions(const json &value) {
    std::size_t count = 0;
    if (value.is_object()) {
        if (value.contains("class") && value.at("class").is_string() &&
            value.at("class").get<std::string>() == "CWaitState" && value.contains("properties")) {
            ++count;
        }
        for (const auto &[key, child] : value.items()) {
            count += countSavedWaitDefinitions(child);
        }
    } else if (value.is_array()) {
        for (const auto &child : value) {
            count += countSavedWaitDefinitions(child);
        }
    }
    return count;
}

void testSavedWaitSnapshotsHaveBoundedClockWorkAndOneAliasDefinition() {
    constexpr std::size_t snapshotCount = 64;
    auto now = CWaitState::Clock::time_point();
    std::size_t clockReads = 0;
    const auto timeSource = [&] {
        ++clockReads;
        return now;
    };
    CTypes::register_type<CGameObject>();
    CTypes::register_type<EffectSerializationProbe, CCreature, CMapObject, CGameObject>();
    CTypes::register_type<CWaitState, CGameObject>();
    auto game = std::make_shared<CGame>();
    game->getObjectHandler()->registerType("CWaitState", [&] { return std::make_shared<CWaitState>(timeSource); });
    for (const auto &[name, builder] : *CTypes::builders()) {
        game->getObjectHandler()->registerType(name, builder);
    }
    game->getObjectHandler()->registerType("CGameObject", [] { return std::make_shared<CGameObject>(); });
    auto state = game->createObject<CWaitState>("CWaitState");
    auto owner = game->createObject<CGameObject>("CGameObject");
    auto coordinator = game->createObject<EffectSerializationProbe>("EffectSerializationProbe");
    owner->setName("savedWaitBudgetOwner");
    coordinator->setName("savedWaitBudgetCoordinator");
    coordinator->setLevel(1);
    coordinator->setHp(10);
    state->setName("savedWaitBudgetState");
    coordinator->setObjectProperty("pendingWait", state);
    owner->setObjectProperty("pendingWaitOwner", coordinator);
    owner->setObjectProperty("waitOwnerAlias", coordinator);
    state->setRemainingMilliseconds(4000);
    const auto lease = state->tryStart();
    expect_true(clockReads == 1, "the fixed workload must construct its native wait with the injected clock");
    expect_true(lease.has_value(), "the bounded snapshot workload must acquire a real native wait lease");
    if (!lease) {
        game->getContext()->shutdown();
        return;
    }
    now += std::chrono::microseconds(1500001);
    const auto initialClockReads = clockReads;
    EffectSerializationProbe::serializationVisits = 0;
    std::optional<json> firstSnapshot;
    std::size_t definitions = 0;
    std::size_t firstBytes = 0;
    for (std::size_t index = 0; index < snapshotCount; ++index) {
        const auto before = clockReads;
        auto snapshot = CSerialization::serializeExpected(owner);
        expect_true(snapshot.has_value(), "every fixed wait snapshot must use real reflected serialization");
        if (!snapshot) {
            break;
        }
        const auto count = countSavedWaitDefinitions(*snapshot);
        definitions += count;
        expect_true(count == 1 && countSerializedCreatures(*snapshot) == 1 && clockReads == before + 1,
                    "two supported actor-owner aliases must serialize one child wait and sample its clock once");
        const auto bytes = snapshot->dump().size();
        if (!firstSnapshot) {
            firstSnapshot = *snapshot;
            firstBytes = bytes;
        }
        expect_true(bytes == firstBytes, "repeated fixed snapshots must not grow object identities or transient state");
    }
    expect_true(definitions == snapshotCount && clockReads == initialClockReads + snapshotCount &&
                    EffectSerializationProbe::serializationVisits == snapshotCount,
                "the finite snapshot count must require exactly one native clock sample per serialized definition");
    now += std::chrono::milliseconds(1000);
    expect_true(state->isRunning() && state->getRemainingMilliseconds() == 1500,
                "snapshot getters must not pause or rebase the live deadline");
    if (firstSnapshot) {
        now += std::chrono::hours(48);
        const auto beforeRestore = clockReads;
        auto decoded = CSerialization::deserializeExpected<std::shared_ptr<CGameObject>>(game, *firstSnapshot);
        expect_true(decoded.has_value(), "the first bounded snapshot must restore through the real native codec");
        if (decoded) {
            auto restoredOwner =
                std::dynamic_pointer_cast<EffectSerializationProbe>((*decoded)->getObjectProperty("pendingWaitOwner"));
            auto ownerAlias = (*decoded)->getObjectProperty("waitOwnerAlias");
            auto loaded = restoredOwner
                              ? std::dynamic_pointer_cast<CWaitState>(restoredOwner->getObjectProperty("pendingWait"))
                              : nullptr;
            expect_true(restoredOwner && restoredOwner == ownerAlias && loaded && loaded != state &&
                            !loaded->isRunning() && loaded->getRemainingMilliseconds() == 2500 &&
                            clockReads == beforeRestore,
                        "a restored alias must share one paused wait and ignore time spent offline without clock work");
            if (loaded) {
                now += std::chrono::hours(24);
                expect_true(loaded->getRemainingMilliseconds() == 2500 && clockReads == beforeRestore,
                            "reading a paused restored wait must neither catch up nor sample a deadline");
                const auto resumed = loaded->tryStart();
                now += std::chrono::milliseconds(2499);
                expect_true(resumed && loaded->getRemainingMilliseconds() == 1 && !loaded->complete(*resumed),
                            "the saved duration must not finish one millisecond early");
                now += std::chrono::milliseconds(1);
                expect_true(resumed && loaded->complete(*resumed) && !loaded->isRunning(),
                            "the actual saved remainder must complete at its resumed deadline");
            }
        }
    }
    state->pause(*lease);
    std::cout << "[performance] saved-wait snapshots=" << snapshotCount << " definitions=" << definitions
              << " clockBudget=" << snapshotCount << " ownerVisits=" << EffectSerializationProbe::serializationVisits
              << " fixedBytes=" << firstBytes << '\n';
    game->getContext()->shutdown();
}

void testSavedObjectOrderDoesNotDependOnAddresses() {
    constexpr std::size_t count = 64;
    const auto restore = [](bool reverse) {
        auto map = std::make_shared<CMap>();
        std::set<std::shared_ptr<CMapObject>> objects;
        for (std::size_t i = 0; i < count; ++i)
            objects.insert(std::make_shared<CMapObject>());

        // Assign the same identities in opposite pointer orders, independently of the allocator.
        std::size_t index = 0;
        for (const auto &object : objects) {
            object->setName("actor" + std::to_string(reverse ? count - 1 - index : index));
            ++index;
        }

        performance_guard::resetMapTurnSelectionProbe();
        map->setObjectsChecked(std::move(objects));
        const auto visit = [&] {
            std::vector<std::string> names;
            map->forObjects([&](const auto &object) { names.push_back(object->getName()); });
            return names;
        };
        auto first = visit();
        const auto second = visit();
        const auto work = performance_guard::mapTurnSelectionProbeStats();
        performance_guard::disableMapTurnSelectionProbe();
        expect_true(first.size() == count && first == second, "both traversals must see the same saved actors");
        expect_true(work.objectSnapshotBuilds == 1 && work.objectSnapshotEntries == count,
                    "restored actors must share one snapshot across traversals");
        std::cout << "[performance] restored actors=" << count << " snapshotBuilds=" << work.objectSnapshotBuilds
                  << " entries=" << work.objectSnapshotEntries << " reverse=" << reverse << "\n";
        return first;
    };
    const auto forward = restore(false);
    const auto reverse = restore(true);
    expect_true(forward == reverse, "the same saved actors must have the same turn order regardless of pointer order");
}

void testSaveTilePaletteBoundsWorkAndRestoresInstances() {
    CTypes::register_type<CGameObject>();
    CTypes::register_type<CMap, CGameObject>();
    CTypes::register_type<CTile, CGameObject>();
    auto game = std::make_shared<CGame>();
    for (const auto &[name, builder] : *CTypes::builders())
        game->getObjectHandler()->registerNativeType(name, builder);
    auto map = std::make_shared<CMap>();
    map->setGame(game);
    map->setMapName("test");
    game->setMap(map);
    constexpr int count = 1024;
    for (int i = 0; i < count; ++i) {
        auto tile = std::make_shared<CTile>();
        tile->setGame(game);
        tile->setType("CTile");
        tile->setTypeId("GroundTile");
        tile->setName("ground" + std::to_string(i));
        tile->setTileType("ground");
        tile->setDescription("a tiled path");
        tile->setAnimation("images/tiles/ground");
        tile->setCanStep(true);
        if (i == 0)
            tile->setMovementCost(7);
        if (i == 1)
            tile->setLabel("renamed");
        if (i == 2)
            tile->setStringProperty("customSurface", "ice");
        if (i == 3)
            tile->setTags({CTag::Quest});
        if (i == 4)
            tile->setDescription(std::string(600, 'x'));
        expect_true(map->addTile(tile, i % 32, i / 32, -1), "each fixture tile needs its own square");
    }

    const auto full = serializationValueOrThrow(CSerialization::serializeExpected(map));
    expect_true(!full.contains("tilePalette") && full["properties"]["tiles"].size() == count,
                "ordinary map inspection must retain full tile objects");
    ScopedEnvironmentVariable diagnostics("GAME_SAVE_STAGE_DIAGNOSTICS", "1");
    CSerializationProgress progress("write");
    CSerializationWriteContext writer("test");
    writer.enableSaveTilePalette();
    auto snapshot = std::make_shared<json>(serializationValueOrThrow(CSerialization::serializeExpected(map, writer)));
    progress.finished();
    progress.end();
    const auto work = progress.counters();
    const auto bytes = snapshot->dump().size();
    const auto previous = full.dump().size();
    std::cout << "[performance] tiles=" << count << " reflected objects=" << work.objects << "/16 bytes=" << bytes
              << "/" << previous << '\n';
    expect_true(work.objects >= 7 && work.objects <= 16 && work.arrayEntries >= count && bytes * 4 < previous,
                "reflect only the map, distinct prototypes and full fallback records");
    expect_true(snapshot->contains("tilePalette") && snapshot->at("tilePalette").size() == 3,
                "a cost change and a label change must create distinct prototypes");
    if (!snapshot->contains("tilePalette"))
        return;
    const auto &palette = snapshot->at("tilePalette");
    const auto &rows = snapshot->at("properties").at("tiles");
    std::size_t fallback = 0;
    for (std::size_t i = 0; i < rows.size(); ++i) {
        const auto &row = rows[i];
        auto expanded = row.is_object() ? row : palette.at(row[0].get<std::size_t>());
        if (row.is_object()) {
            ++fallback;
        } else {
            auto &properties = expanded.at("properties");
            properties["name"] = row[1];
            properties["posx"] = row[2];
            properties["posy"] = row[3];
            properties["posz"] = row[4];
        }
        expect_true(expanded.dump() == full["properties"]["tiles"][i].dump(),
                    "each placement must expand to the original tile bytes at the same index");
    }
    expect_true(rows.size() == count && fallback == 3, "dynamic, tagged and oversized tiles need full records");
    auto envelope = CSaveFormat::buildEnvelope(snapshot, "test");
    expect_true(envelope.has_value(), "the compact snapshot must fit in a save envelope");
    if (!envelope)
        return;
    auto decoded = CSaveFormat::decodeDocument(std::make_shared<json>(json::parse((*envelope)->dump())));
    expect_true(decoded.has_value(), "serialized compact terrain must pass document validation");
    if (!decoded)
        return;
    CSerializationProgress reading("read");
    CSerialization::StrictScope reader("test");
    const auto restored = serializationValueOrThrow(
        CSerialization::deserializeExpected<std::shared_ptr<CMap>>(game, *decoded->snapshot, reader));
    reading.finished();
    reading.end();
    const auto reads = reading.counters();
    std::cout << "[performance] restored tiles=" << count << " reflected property reads=" << reads.properties << "/"
              << 2 * count << '\n';
    expect_true(reads.objects >= count && reads.properties <= 2 * count,
                "restore compact scalar values without reflective dispatch per field");
    expect_true(restored && restored->getTiles().size() == count, "restore a separate instance per placement");
    for (const auto &tile : map->getTiles()) {
        auto copy = restored->getTile(tile->getCoords());
        expect_true(copy && copy != tile && object_serialize(copy)->dump() == object_serialize(tile)->dump(),
                    "the strict reader must preserve every reflected property at its authored square");
    }
    restored->getTile(5, 0, -1)->setLabel("changed");
    expect_true(restored->getTile(6, 0, -1)->getLabel().empty(), "sharing a prototype must never alias tile state");
    expect_true(decoded->snapshot->dump() == snapshot->dump(), "a reader must leave the saved palette unchanged");

    auto other = std::make_shared<CGame>();
    auto otherHandler = other->getObjectHandler();
    int calls = 0;
    otherHandler->registerType("CTile", [&calls] {
        ++calls;
        auto tile = std::make_shared<CTile>();
        tile->setStringProperty("factory", "custom");
        return tile;
    });
    for (const auto &[name, builder] : *CTypes::builders())
        otherHandler->registerType(name, builder);
    CSerializationProgress fallbackReading("read");
    const auto custom = serializationValueOrThrow(
        CSerialization::deserializeExpected<std::shared_ptr<CMap>>(other, *decoded->snapshot, reader));
    fallbackReading.finished();
    fallbackReading.end();
    expect_true(custom && calls == count && fallbackReading.counters().properties >= 12 * count &&
                    custom->getTile(5, 0, -1)->getStringProperty("factory") == "custom",
                "custom factories must retain the ordinary property codec on every placement");

    const auto tags = CTypes::findCodec(typeid(CTags));
    auto encoded = std::make_shared<int>(0);
    auto read = std::make_shared<int>(0);
    CTypes::registerJsonCodec<CTags>(
        [tags, encoded](const CTags &value, CSerializationWriteContext &context) {
            ++*encoded;
            return serializationValueOrThrow(tags->serialize(std::any(value), context));
        },
        [tags, read](const std::shared_ptr<CGame> &owner, const json &value, CSerializationReadContext &context) {
            ++*read;
            return std::any_cast<CTags>(serializationValueOrThrow(tags->deserialize(owner, value, context)));
        });
    const auto extended = CSerialization::serializeExpected(map, writer);
    const auto reloaded = CSerialization::deserializeExpected<std::shared_ptr<CMap>>(game, *decoded->snapshot, reader);
    CTypes::registerCodec(typeid(CTags), tags);
    expect_true(extended && !extended->contains("tilePalette") && *encoded >= count && reloaded && *read >= count,
                "custom tag codecs must see every tile when saving or reading previous placements");
}

void testOwnedSaveEnvelopesHaveZeroNestedGraphCopies() {
    constexpr int records = 1024;
    constexpr int samples = 8;
    std::size_t transferred = 0;
    std::size_t copied = 0;
    for (int sample = 0; sample < samples; ++sample) {
        auto snapshot = std::make_shared<json>();
        (*snapshot)["class"] = "CMap";
        (*snapshot)["properties"]["mapName"] = "test";
        auto &tiles = (*snapshot)["properties"]["tiles"];
        tiles = json::array();
        for (int index = 0; index < records; ++index) {
            tiles[index] = json{{"name", "tile-" + std::to_string(index)}, {"x", index}, {"sample", sample}};
        }
        std::vector<const json *> original;
        for (const auto &tile : tiles) {
            original.push_back(&tile);
        }
        auto envelope = CSaveFormat::buildEnvelope(std::move(snapshot), "test");
        expect_true(envelope.has_value(), "the fixed owned-envelope workload must be valid");
        if (!envelope) {
            continue;
        }
        const auto &retained = (*envelope)->at("snapshot").at("properties").at("tiles");
        expect_true(retained.size() == records, "moving an envelope must retain every fixed-workload record");
        for (std::size_t index = 0; index < original.size(); ++index) {
            transferred += &retained.at(index) == original[index];
            copied += &retained.at(index) != original[index];
        }
        snapshot.reset();
        bool valuesPreserved = true;
        for (std::size_t index = 0; index < original.size(); ++index) {
            valuesPreserved = valuesPreserved && retained.at(index).at("x").get<int>() == static_cast<int>(index) &&
                              retained.at(index).at("sample").get<int>() == sample &&
                              retained.at(index).at("name").get<std::string>() == "tile-" + std::to_string(index);
        }
        expect_true(valuesPreserved, "owned-envelope storage must remain intact after the original owner resets");
    }
    expect_true(transferred == records * samples && copied == 0,
                "owned save envelopes must transfer every nested record with a zero graph-copy budget");
    std::cout << "[performance] owned-save-envelope records=" << records << " samples=" << samples
              << " transferred=" << transferred << " copied=" << copied << " copyBudget=0\n";
}

} // namespace

void run_serialization_performance_tests() {
    testJsonTextInputsAreBorrowed();
    testDynamicLabelWarningBudget();
    testJsonMapClassificationHasZeroEntryCopies();
    testSerializationProgressRecordBudget();
    testTypedCodecWorkIsBoundedPerOperation();
    testOwnedPropertyAndCollectionValuesHaveZeroCopies();
    test_map_load_property_notifications_are_bounded_per_object();
    testPublishedWaypointsRestoreInOneBatch();
    testMutualEffectGraphSerializationHasBoundedActorDefinitions();
    testScalarPropertyMetadataWorkIsBounded();
    testSerializationUsesEnumeratedProperties();
    testPrimitiveCollectionReusesValuesDescriptor();
    testRejectedSaveAdmissionHasZeroSnapshotWork();
    testSnapshotAdmissionRejectsEncountersBeforeMutation();
    testRetainedTerminalPlayerWorkIsBounded();
    testSavedWaitSnapshotsHaveBoundedClockWorkAndOneAliasDefinition();
    testSavedObjectOrderDoesNotDependOnAddresses();
    testOwnedSaveEnvelopesHaveZeroNestedGraphCopies();
    testSaveTilePaletteBoundsWorkAndRestoresInstances();
}
