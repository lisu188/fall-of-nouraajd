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
#include "core/CList.h"
#include "core/CTypeRegistration.h"
#include "core/CGameplayTypeTable.h"
#include "core/CTypes.h"
#include "core/CWrapper.h"
#include "handler/CEventHandler.h"
#include "handler/CObjectHandler.h"
#include "handler/CRngHandler.h"
#include "object/CPlayer.h"
#include "test_harness.h"

#include <pybind11/embed.h>

#include <any>
#include <map>
#include <memory>
#include <set>
#include <string>
#include <type_traits>
#include <typeinfo>

namespace {

struct RegistrationBaseOne : CGameObject {};
struct RegistrationBaseTwo : RegistrationBaseOne {};
struct RegistrationBaseThree : RegistrationBaseTwo {};

struct RegistrationLeaf : RegistrationBaseThree {
    using meta_type = RegistrationLeaf;
    using meta_base_type = RegistrationBaseThree;

    struct Metadata {
        std::string name() const { return "RegistrationLeaf"; }
    };

    inline static int metadataCalls = 0;

    static const Metadata *static_meta() {
        ++metadataCalls;
        static Metadata metadata;
        return &metadata;
    }
};

struct RegistrationNeedsArgument : CGameObject {
    V_META(RegistrationNeedsArgument, CGameObject, vstd::meta::empty())

  public:
    explicit RegistrationNeedsArgument(int) {}
};

struct RegistrationAbstract : CGameObject {
    V_META(RegistrationAbstract, CGameObject, vstd::meta::empty())

  public:
    virtual void abstractOperation() = 0;
};

struct InferredRegistrationObject : CGameObject {
    V_META(InferredRegistrationObject, CGameObject, vstd::meta::empty())
};

struct InferredRegistrationItem : InferredRegistrationObject {
    V_META(InferredRegistrationItem, InferredRegistrationObject, vstd::meta::empty())
};

struct InferredRegistrationWeapon : InferredRegistrationItem {
    V_META(InferredRegistrationWeapon, InferredRegistrationItem, vstd::meta::empty())
};

struct InferredRegistrationSmallWeapon : InferredRegistrationWeapon {
    V_META(InferredRegistrationSmallWeapon, InferredRegistrationWeapon, vstd::meta::empty())
};

struct RegistrationMissingOwnMetadata : InferredRegistrationSmallWeapon {};

struct RegistrationSelfBase : CGameObject {
    using meta_type = RegistrationSelfBase;
    using meta_base_type = RegistrationSelfBase;
};

struct RegistrationUnrelatedBase : CGameObject {
    using meta_type = RegistrationUnrelatedBase;
    using meta_base_type = CPlayer;
};

struct RegistrationEarlyRoot : CGameObject {
    using meta_type = RegistrationEarlyRoot;
    using meta_base_type = vstd::meta::empty;
};

struct RegistrationMissingIntermediate : InferredRegistrationObject {};

struct RegistrationLeafAfterMissingIntermediate : RegistrationMissingIntermediate {
    using meta_type = RegistrationLeafAfterMissingIntermediate;
    using meta_base_type = RegistrationMissingIntermediate;
};

template <typename T>
concept CanRegisterBuilder = requires { CTypes::register_builder<T>(); };

template <typename T, typename... Bases>
concept CanRegisterType = requires { CTypes::register_type<T, Bases...>(); };

template <typename T, typename... Bases>
concept CanRegisterMetadata = requires { CTypes::register_type_metadata<T, Bases...>(); };

static_assert(CanRegisterBuilder<RegistrationLeaf>);
static_assert(!CanRegisterBuilder<RegistrationNeedsArgument>);
static_assert(!CanRegisterBuilder<RegistrationAbstract>);
static_assert(!CanRegisterBuilder<const RegistrationLeaf>);
static_assert(!CanRegisterBuilder<RegistrationMissingOwnMetadata>);
static_assert(CanRegisterType<InferredRegistrationSmallWeapon>);
static_assert(!CanRegisterType<RegistrationLeaf>);
static_assert(
    CanRegisterType<RegistrationLeaf, RegistrationBaseThree, RegistrationBaseTwo, RegistrationBaseOne, CGameObject>);
static_assert(!CanRegisterType<RegistrationNeedsArgument>);
static_assert(!CanRegisterType<RegistrationAbstract, CGameObject>);
static_assert(!CanRegisterType<RegistrationLeaf, RegistrationLeaf>);
static_assert(!CanRegisterType<RegistrationLeaf, RegistrationBaseOne, CPlayer>);
static_assert(!CanRegisterType<RegistrationMissingOwnMetadata>);
static_assert(!CanRegisterType<RegistrationMissingOwnMetadata, CGameObject>);
static_assert(CanRegisterMetadata<RegistrationAbstract>);
static_assert(CanRegisterMetadata<RegistrationNeedsArgument>);
static_assert(CanRegisterMetadata<RegistrationAbstract, CGameObject>);
static_assert(CanRegisterMetadata<RegistrationNeedsArgument, CGameObject>);
static_assert(!CanRegisterMetadata<RegistrationLeaf, RegistrationLeaf>);
static_assert(!CanRegisterMetadata<RegistrationLeaf, RegistrationBaseOne, CPlayer>);
static_assert(!CanRegisterMetadata<RegistrationMissingOwnMetadata>);
static_assert(CanRegisterMetadata<RegistrationMissingOwnMetadata, CGameObject>);
static_assert(!CanRegisterMetadata<RegistrationLeaf>);
static_assert(!CanRegisterType<RegistrationSelfBase> && !CanRegisterMetadata<RegistrationSelfBase>);
static_assert(!CanRegisterType<RegistrationUnrelatedBase> && !CanRegisterMetadata<RegistrationUnrelatedBase>);
static_assert(!CanRegisterType<RegistrationEarlyRoot> && !CanRegisterMetadata<RegistrationEarlyRoot>);
static_assert(!CanRegisterType<RegistrationLeafAfterMissingIntermediate> &&
              !CanRegisterMetadata<RegistrationLeafAfterMissingIntermediate>);
static_assert(std::same_as<CWrapper<CBuilding>::meta_type, CWrapper<CBuilding>>);
static_assert(std::same_as<CWrapper<CBuilding>::meta_base_type, CBuilding>);
static_assert(std::same_as<CWrapper<CPotion>::meta_type, CWrapper<CPotion>>);
static_assert(std::same_as<CWrapper<CPotion>::meta_base_type, CPotion>);
static_assert(std::same_as<CMapStringInt::meta_type, CMapStringInt>);
static_assert(std::same_as<CMapStringInt::meta_base_type, CGameObject>);

template <typename Target> bool rejectsIncompatibleCast(const std::any &source) {
    try {
        static_cast<void>(vstd::any_cast<Target>(source));
        return false;
    } catch (const std::bad_any_cast &) {
        return true;
    }
}

template <typename Derived, typename Base> void checkInferredBaseConversions(const std::shared_ptr<Derived> &object) {
    using DerivedPointer = std::shared_ptr<Derived>;
    using BasePointer = std::shared_ptr<Base>;
    using DerivedSet = std::set<DerivedPointer>;
    using BaseSet = std::set<BasePointer>;
    using DerivedMap = std::map<std::string, DerivedPointer>;
    using BaseMap = std::map<std::string, BasePointer>;

    BasePointer base = object;
    expect_true(vstd::any_cast<BasePointer>(std::any(object)) == base,
                "inferred registration converts a pointer to every ancestor");
    expect_true(vstd::any_cast<DerivedPointer>(std::any(base)) == object,
                "inferred registration converts an ancestor pointer back to the derived object");
    expect_true(vstd::any_cast<BasePointer>(std::any(DerivedPointer{})) == nullptr &&
                    vstd::any_cast<DerivedPointer>(std::any(BasePointer{})) == nullptr,
                "inferred pointer conversions preserve null pointers in both directions");

    const DerivedSet objects{object, nullptr};
    const BaseSet expectedBaseSet{base, nullptr};
    const auto baseSet = vstd::any_cast<BaseSet>(std::any(objects));
    expect_true(baseSet == expectedBaseSet, "inferred set upcasts preserve objects and null entries");
    expect_true(vstd::any_cast<DerivedSet>(std::any(baseSet)) == objects,
                "inferred set downcasts preserve objects and null entries");
    expect_true(vstd::any_cast<BaseSet>(std::any(DerivedSet{})).empty() &&
                    vstd::any_cast<DerivedSet>(std::any(BaseSet{})).empty(),
                "inferred set conversions preserve empty collections");

    const DerivedMap objectMap{{"object", object}, {"empty", nullptr}};
    const BaseMap expectedBaseMap{{"object", base}, {"empty", nullptr}};
    const auto baseMap = vstd::any_cast<BaseMap>(std::any(objectMap));
    expect_true(baseMap == expectedBaseMap, "inferred map upcasts preserve keys, objects, and null entries");
    expect_true(vstd::any_cast<DerivedMap>(std::any(baseMap)) == objectMap,
                "inferred map downcasts preserve keys, objects, and null entries");
    expect_true(vstd::any_cast<BaseMap>(std::any(DerivedMap{})).empty() &&
                    vstd::any_cast<DerivedMap>(std::any(BaseMap{})).empty(),
                "inferred map conversions preserve empty collections");

    const auto other = std::make_shared<Base>();
    expect_true(rejectsIncompatibleCast<DerivedPointer>(other),
                "an inferred downcast rejects an object with the wrong dynamic type");
    expect_true(rejectsIncompatibleCast<DerivedSet>(BaseSet{base, other}),
                "an inferred set downcast rejects a non-null entry with the wrong dynamic type");
    expect_true(rejectsIncompatibleCast<DerivedMap>(BaseMap{{"object", base}, {"other", other}}),
                "an inferred map downcast rejects a non-null value with the wrong dynamic type");
}

void testInferredRegistrationPreservesEveryAncestor() {
    CTypes::register_type<InferredRegistrationSmallWeapon>();
    const auto object = std::make_shared<InferredRegistrationSmallWeapon>();

    checkInferredBaseConversions<InferredRegistrationSmallWeapon, InferredRegistrationWeapon>(object);
    checkInferredBaseConversions<InferredRegistrationSmallWeapon, InferredRegistrationItem>(object);
    checkInferredBaseConversions<InferredRegistrationSmallWeapon, InferredRegistrationObject>(object);
    checkInferredBaseConversions<InferredRegistrationSmallWeapon, CGameObject>(object);

    const auto &builders = *CTypes::builders();
    auto builder = builders.find("InferredRegistrationSmallWeapon");
    expect_true(builder != builders.end() &&
                    std::dynamic_pointer_cast<InferredRegistrationSmallWeapon>(builder->second()) != nullptr,
                "inferred registration installs the requested concrete builder");
    expect_true(!builders.contains("InferredRegistrationObject") && !builders.contains("InferredRegistrationItem") &&
                    !builders.contains("InferredRegistrationWeapon"),
                "inferring ancestry does not make unrequested parent classes constructible");
}

void testMetadataOnlyRegistrationDoesNotRequireConstruction() {
    CTypes::register_type_metadata<RegistrationAbstract>();
    CTypes::register_type_metadata<RegistrationNeedsArgument>();

    const auto checkMetadata = []<typename T>() {
        expect_true(CTypes::findCodec(typeid(std::shared_ptr<T>)) != nullptr &&
                        CTypes::findCodec(typeid(std::set<std::shared_ptr<T>>)) != nullptr &&
                        CTypes::findCodec(typeid(std::map<std::string, std::shared_ptr<T>>)) != nullptr,
                    "metadata-only registration installs pointer, set, and map codecs");
        expect_true(!CTypes::builders()->contains(T::static_meta()->name()),
                    "metadata-only registration never installs a builder");
    };
    checkMetadata.template operator()<RegistrationAbstract>();
    checkMetadata.template operator()<RegistrationNeedsArgument>();

    const auto object = std::make_shared<RegistrationNeedsArgument>(42);
    checkInferredBaseConversions<RegistrationNeedsArgument, CGameObject>(object);
    const std::set<std::shared_ptr<RegistrationAbstract>> abstractObjects{nullptr};
    const auto baseObjects = vstd::any_cast<std::set<std::shared_ptr<CGameObject>>>(std::any(abstractObjects));
    expect_true(baseObjects == std::set<std::shared_ptr<CGameObject>>{nullptr} &&
                    vstd::any_cast<std::set<std::shared_ptr<RegistrationAbstract>>>(std::any(baseObjects)) ==
                        abstractObjects,
                "abstract metadata registration preserves conversions without constructing the class");
}

void testRegistrationInitializesOnceAndPreservesEveryBase() {
    RegistrationLeaf::metadataCalls = 0;
    CTypes::register_type<RegistrationLeaf, RegistrationBaseThree, RegistrationBaseTwo, RegistrationBaseOne,
                          CGameObject>();
    expect_true(RegistrationLeaf::metadataCalls == 1, "a four-base registration initializes its builder only once");

    auto object = std::make_shared<RegistrationLeaf>();
    const auto checkBase = [&]<typename Base>() {
        auto base = vstd::any_cast<std::shared_ptr<Base>>(std::any(object));
        expect_true(base == object, "registration preserves conversion to each base");
        expect_true(vstd::any_cast<std::shared_ptr<RegistrationLeaf>>(std::any(base)) == object,
                    "registration preserves conversion from each base");
        std::set<std::shared_ptr<RegistrationLeaf>> objects{object};
        auto baseSet = vstd::any_cast<std::set<std::shared_ptr<Base>>>(std::any(objects));
        expect_true(baseSet.size() == 1 && *baseSet.begin() == object,
                    "registration preserves collection conversions to every base");
    };
    checkBase.template operator()<RegistrationBaseThree>();
    checkBase.template operator()<RegistrationBaseTwo>();
    checkBase.template operator()<RegistrationBaseOne>();
    checkBase.template operator()<CGameObject>();
}

void testHandlerMetadataPreservesRootBuilder() {
    auto game = std::make_shared<CGame>();
    const auto handler = game->getObjectHandler();
    const auto sentinel = std::make_shared<CGameObject>();
    handler->registerType("handlerMetadataSentinel", [sentinel] { return sentinel; });
    const auto registeredTypes = handler->getAllTypes();

    CTypes::register_type<CGameObject>();
    type_registration::registerHandlerTypes();

    const auto &builders = *CTypes::builders();
    const auto rootBuilder = builders.find("CGameObject");
    const auto root = rootBuilder != builders.end() ? rootBuilder->second() : nullptr;
    expect_true(root != nullptr && typeid(*root) == typeid(CGameObject),
                "registering handler metadata must preserve the exact CGameObject factory type");

    const auto checkHandlerMetadata = [&]<typename T>(const std::string &name) {
        using Pointer = std::shared_ptr<T>;
        using Set = std::set<Pointer>;
        using Map = std::map<std::string, Pointer>;
        expect_true(!builders.contains(name), "runtime handlers must not acquire named content builders");
        expect_true(CTypes::findCodec(typeid(Pointer)) != nullptr && CTypes::findCodec(typeid(Set)) != nullptr &&
                        CTypes::findCodec(typeid(Map)) != nullptr,
                    "runtime handlers retain pointer, set, and map serialization metadata");
        expect_true(CTypes::is_pointer_type(typeid(Pointer)) && CTypes::is_array_type(typeid(Set)) &&
                        CTypes::is_map_type(typeid(Map)),
                    "runtime handlers retain pointer, set, and map type classifications");
        const auto object = std::make_shared<T>();
        const auto base = vstd::any_cast<std::shared_ptr<CGameObject>>(std::any(object));
        expect_true(base == object && vstd::any_cast<Pointer>(std::any(base)) == object,
                    "runtime handler metadata retains both pointer conversion directions");
        expect_true(handler->getType(name) == nullptr, "handler metadata must not install per-game content factories");
    };
    checkHandlerMetadata.template operator()<CObjectHandler>("CObjectHandler");
    checkHandlerMetadata.template operator()<CEventHandler>("CEventHandler");
    checkHandlerMetadata.template operator()<CRngHandler>("CRngHandler");
    expect_true(handler->getAllTypes() == registeredTypes && handler->getType("handlerMetadataSentinel") == sentinel &&
                    handler->getType("CPlayer") == nullptr,
                "handler metadata registration leaves existing and absent per-game factories unchanged");
}

void test_types_are_not_constructible_without_factory_registration() {
    auto game = std::make_shared<CGame>();
    expect_true(game->getObjectHandler()->getType("CPlayer") == nullptr,
                "gameplay metadata alone must not register per-game object factories");
}

void test_gameplay_type_table_registration() {
    auto game = std::make_shared<CGame>();
    type_registration::registerGameplayTypes(game);

    auto handler = game->getObjectHandler();
    std::set<std::string> wrapperNames;
#define FN_CHECK_TYPE(T, ...)                                                                                          \
    expect_true(handler->getType(#T) != nullptr, #T " from the gameplay type table must be constructible");
#define FN_CHECK_WRAPPED(T, ...)                                                                                       \
    FN_CHECK_TYPE(T)                                                                                                   \
    expect_true(wrapperNames.insert(CWrapper<T>::static_meta()->name()).second,                                        \
                "CWrapper<" #T "> must have a unique reflected type name");                                            \
    expect_true(handler->getType(CWrapper<T>::static_meta()->name()) != nullptr,                                       \
                "CWrapper<" #T "> must be registered for the scripted base " #T);
    FN_GAMEPLAY_TYPES(FN_CHECK_TYPE, FN_CHECK_WRAPPED)
#undef FN_CHECK_WRAPPED
#undef FN_CHECK_TYPE

    expect_true(handler->getType("CWrapper<CItem>") == nullptr,
                "plain table rows must not grow scripting trampolines (negative control)");

    auto player = handler->getType("CPlayer");
    expect_true(player != nullptr && player->meta()->inherits("CCreature"),
                "CPlayer metadata must declare its CCreature base chain");

    auto otherGame = std::make_shared<CGame>();
    expect_true(otherGame->getObjectHandler()->getType("CPlayer") == nullptr,
                "registering gameplay factories for one game must not populate another game's handler");
    type_registration::registerGameplayTypes(otherGame);
    expect_true(otherGame->getObjectHandler()->getType("CPlayer") != nullptr,
                "each game can install its gameplay factories independently");
}

} // namespace

int main() {
    pybind11::scoped_interpreter guard{};
    test_types_are_not_constructible_without_factory_registration();
    test_gameplay_type_table_registration();
    testRegistrationInitializesOnceAndPreservesEveryBase();
    testInferredRegistrationPreservesEveryAncestor();
    testMetadataOnlyRegistrationDoesNotRequireConstruction();
    testHandlerMetadataPreservesRootBuilder();
    return finish_tests();
}
