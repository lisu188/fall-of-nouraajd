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

#include <stdexcept>
#include <shared_mutex>

#include "core/CConcepts.h"
#include "core/CGlobal.h"
#include "core/CSerialization.h"
#include "object/CObject.h"

class CTypes {
  public:
    static std::unordered_map<std::string, std::function<std::shared_ptr<CGameObject>()>> *builders();

    static std::shared_ptr<const CSerializerBase> findCodec(std::type_index type);

    static std::size_t codecCount();

    static void registerCodec(std::type_index type, std::shared_ptr<const CSerializerBase> codec);

    template <fn::JsonCodecValue T, typename Encode, typename Decode>
        requires fn::JsonEncoderFor<Encode, T> && fn::JsonDecoderFor<Decode, T>
    static void registerJsonCodec(Encode encode, Decode decode) {
        using Codec = serialization_detail::CConcreteJsonCodec<T, std::decay_t<Encode>, std::decay_t<Decode>>;
        registerCodec(typeid(T), std::make_shared<Codec>(std::move(encode), std::move(decode)));
    }

    template <fn::JsonCodecValue T, typename Encode, typename Decode>
        requires fn::JsonEncoderFor<Encode, T> && fn::JsonDecoderFor<Decode, T>
    static void registerJsonType(Encode encode, Decode decode) {
        registerJsonCodec<T>(std::move(encode), std::move(decode));
        register_custom_setter<T>();
    }

    static std::unordered_set<std::type_index> *pointer_types();

    static std::unordered_set<std::type_index> *array_types();

    static std::unordered_set<std::type_index> *map_types();

    static std::unordered_map<std::type_index, std::type_index> *primitiveTypes();

    static std::unordered_map<std::type_index,
                              std::function<void(std::shared_ptr<CGameObject>, std::string, std::any)>> *
    setters();

    static bool is_map_type(std::type_index index);

    static bool is_pointer_type(std::type_index index);

    static bool is_array_type(std::type_index index);

    static bool isPrimitiveType(std::type_index index);

    static std::optional<std::type_index> primitiveValueType(std::type_index index);

    template <typename T> static bool is_map_type() { return is_map_type(std::type_index(typeid(T))); }

    template <typename T> static bool is_pointer_type() { return is_pointer_type(std::type_index(typeid(T))); }

    template <typename T> static bool is_array_type() { return is_array_type(std::type_index(typeid(T))); }

    template <typename T> static bool isPrimitiveType() { return isPrimitiveType(std::type_index(typeid(T))); }

    template <typename T> static std::optional<std::type_index> primitiveValueType() {
        return primitiveValueType(std::type_index(typeid(T)));
    }

    template <typename T> static void register_custom_setter() {
        (*setters())[std::type_index(typeid(T))] = [](std::shared_ptr<CGameObject> object, std::string key,
                                                      std::any value) {
            object->setProperty(std::move(key), vstd::any_cast<T>(std::move(value)));
        };
    }

    // Let loading code distinguish a plain constructor from a registered callable with side effects.
    template <typename T> struct DefaultBuilder {
        std::shared_ptr<T> operator()() const { return std::make_shared<T>(); }
    };

    template <fn::OwnMetaRegisteredGameObject T>
        requires std::default_initializable<T> && std::same_as<T, fn::clean_t<T>>
    static void register_builder() {
        (*builders())[T::static_meta()->name()] = DefaultBuilder<T>{};
    }

    template <fn::GameObjectDerived T> static void register_predicate() {}

    template <fn::GameObjectDerived T> static void register_supplier() {}

    template <fn::GameObjectDerived T> static void register_consumer() {}

    template <fn::GameObjectDerived T> static void register_pointer() {}

    template <fn::GameObjectDerived T> static void register_serializer() {
        registerCodec(typeid(std::shared_ptr<T>), game_object_pointer_serializer());
        registerCodec(typeid(std::set<std::shared_ptr<T>>), game_object_set_serializer());
        registerCodec(typeid(std::map<std::string, std::shared_ptr<T>>), game_object_map_serializer());
    }

    template <fn::GameObjectDerived T, fn::GameObjectDerived U> static void register_cast() {}

    template <fn::GameObjectDerived T, fn::GameObjectDerived U> static void register_any_cast() {
        vstd::register_any_type<std::shared_ptr<T>, std::shared_ptr<U>>();
        vstd::register_any_type<std::set<std::shared_ptr<T>>, std::set<std::shared_ptr<U>>>();
        vstd::register_any_type<std::map<std::string, std::shared_ptr<T>>, std::map<std::string, std::shared_ptr<U>>>();
    }

    template <fn::GameObjectDerived T> static void register_derived_types() {
        pointer_types()->insert(std::type_index(typeid(std::shared_ptr<T>)));
        array_types()->insert(std::type_index(typeid(std::set<std::shared_ptr<T>>)));
        map_types()->insert(std::type_index(typeid(std::map<std::string, std::shared_ptr<T>>)));
    }

    template <fn::OwnMetaRegisteredGameObject T, fn::GameObjectDerived Base, fn::GameObjectDerived... Bases>
        requires std::default_initializable<T> && std::same_as<T, fn::clean_t<T>> &&
                 (std::derived_from<T, Base> && !std::same_as<T, Base>) &&
                 ((std::derived_from<T, Bases> && !std::same_as<T, Bases>) && ...)
    static void register_type() {
        register_builder<T>();
        register_type_metadata<T, Base, Bases...>();
    }

    template <fn::MetaRegisteredGameObjectHierarchy T>
        requires std::default_initializable<T> && std::same_as<T, fn::clean_t<T>>
    static void register_type() {
        register_builder<T>();
        register_type_metadata<T>();
    }

    template <fn::MetaRegisteredGameObject T, typename ValueType> static void registerPrimitiveType() {
        primitiveTypes()->insert_or_assign(std::type_index(typeid(T)), std::type_index(typeid(ValueType)));
    }

    template <fn::MetaRegisteredGameObject T, fn::GameObjectDerived Base, fn::GameObjectDerived... Bases>
        requires(std::derived_from<T, Base> && !std::same_as<T, Base>) &&
                ((std::derived_from<T, Bases> && !std::same_as<T, Bases>) && ...)
    static void register_type_metadata() {
        registerOwnTypeMetadata<T>();
        const auto registerBase = []<typename U>() {
            register_any_cast<T, U>();
            register_any_cast<U, T>();
            register_cast<U, T>();
        };
        registerBase.template operator()<Base>();
        (registerBase.template operator()<Bases>(), ...);
    }

    template <fn::MetaRegisteredGameObjectHierarchy T> static void register_type_metadata() {
        registerOwnTypeMetadata<T>();
        registerAncestorCasts<T, typename T::meta_base_type>();
    }

    static void set_custom_property(std::shared_ptr<CGameObject> object, std::string key, std::any property) {
        auto propertyType = std::type_index(property.type());
        auto setter = setters()->find(propertyType);
        if (setter == setters()->end() || !setter->second) {
            throw std::runtime_error("No custom setter registered for property '" + key + "' of type '" +
                                     std::string(propertyType.name()) + "'");
        }
        setter->second(std::move(object), std::move(key), std::move(property));
    }

  private:
    template <fn::MetaRegisteredGameObject T> static void registerOwnTypeMetadata() {
        register_serializer<T>();
        register_consumer<T>();
        register_supplier<T>();
        register_predicate<T>();
        register_derived_types<T>();
        register_any_cast<T, T>();
    }

    template <fn::GameObjectDerived T, typename Base> static void registerAncestorCasts() {
        if constexpr (!std::same_as<Base, vstd::meta::empty>) {
            register_any_cast<T, Base>();
            register_any_cast<Base, T>();
            registerAncestorCasts<T, typename Base::meta_base_type>();
        }
    }

    static std::unordered_map<std::type_index, std::shared_ptr<const CSerializerBase>> &codecs();
    static std::shared_mutex &codecMutex();
};
