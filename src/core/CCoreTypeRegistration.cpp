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
#include "core/CTypeRegistration.h"
#include "core/CGame.h"
#include "core/CList.h"
#include "core/CMap.h"
#include "core/CSerialization.h"
#include "core/CSlotConfig.h"
#include "core/CScript.h"
#include "core/CStats.h"
#include "core/CTags.h"
#include "core/CTypes.h"
#include "core/CWrapper.h"

#include <concepts>
#include <functional>
#include <ranges>

namespace {
template <typename T>
concept PrimitiveJsonScalar = std::same_as<T, int> || std::same_as<T, std::string>;

template <typename Values, typename Project = std::identity>
json toJsonArray(const Values &values, Project project = {}) {
    auto array = json::array();
    for (const auto &value : values)
        array[array.size()] = project(value);
    return array;
}

template <PrimitiveJsonScalar Value> void registerSetValueCodec() {
    CTypes::registerJsonType<std::set<Value>>(
        [](const std::set<Value> &values) { return toJsonArray(values); },
        [](const std::shared_ptr<CGame> &, const json &array) {
            return array | std::views::transform([](const json &value) { return value.get<Value>(); }) |
                   std::ranges::to<std::set<Value>>();
        });
}

template <PrimitiveJsonScalar Key, PrimitiveJsonScalar Value> void registerMapValueCodec() {
    using Map = std::map<Key, Value>;
    CTypes::registerJsonType<Map>(
        [](const Map &values) {
            json object; // Empty maps have historically serialized as null.
            for (const auto &[key, value] : values) {
                if constexpr (std::same_as<Key, int>)
                    object[vstd::str(key)] = value;
                else
                    object[key] = value;
            }
            return object;
        },
        [](const std::shared_ptr<CGame> &, const json &object) {
            Map values;
            for (const auto &[key, value] : object.items()) {
                if constexpr (std::same_as<Key, std::string>) {
                    values.emplace(key, value.get<Value>());
                } else if (key.empty()) {
                    vstd::logger::warning("Skipping empty integer map key");
                } else if (const auto [number, valid] = vstd::to_int(key); valid) {
                    values.emplace(number, value.get<Value>());
                } else {
                    vstd::logger::warning("Skipping invalid integer map key:", key);
                }
            }
            return values;
        });
}

const auto &builtinTagCodec() {
    static const auto codec = std::make_shared<CTypedJsonCodec<CTags>>(
        [](const CTags &tags) { return toJsonArray(tags, [](CTag tag) { return std::string(CTags::toString(tag)); }); },
        [](const std::shared_ptr<CGame> &, const json &array) {
            CTags tags;
            for (const auto &value : array)
                tags.insert(CTags::fromString(value.get<std::string>()));
            return tags;
        });
    return codec;
}

void registerCustomValueTypes() {
    auto readStringList = [](const std::shared_ptr<CGame> &, const json &object,
                             CSerializationReadContext &context) -> CSerializationResult<std::list<std::string>> {
        if (!object.is_array()) {
            return std::unexpected(CSerializationError{CSerializationErrorCode::TypeMismatch, context.source(),
                                                       context.path(), context.objectType(),
                                                       "Expected an array for an ordered string list"});
        }
        std::list<std::string> values;
        std::size_t index = 0;
        for (const auto &value : object) {
            CSerializationReadContext::PropertyScope entryScope(context, "[" + std::to_string(index++) + "]", {}, true);
            if (!value.is_string()) {
                return std::unexpected(CSerializationError{CSerializationErrorCode::TypeMismatch, context.source(),
                                                           context.path(), context.objectType(),
                                                           "Expected a string in an ordered string list"});
            }
            values.push_back(value.get<std::string>());
        }
        return values;
    };

    registerSetValueCodec<std::string>();
    CTypes::registerJsonType<std::list<std::string>>(
        [](const std::list<std::string> &values) { return toJsonArray(values); }, readStringList);
    CTypes::registerCodec(typeid(CTags), builtinTagCodec());
    CTypes::register_custom_setter<CTags>();
    registerSetValueCodec<int>();
    registerMapValueCodec<std::string, std::string>();
    registerMapValueCodec<std::string, int>();
    registerMapValueCodec<int, std::string>();
    registerMapValueCodec<int, int>();
}
} // namespace

namespace type_registration {
bool usesBuiltinTagCodec() { return CTypes::findCodec(typeid(CTags)) == builtinTagCodec(); }

void registerCoreTypes() {
    CTypes::register_type<CGameObject>();
    CTypes::register_type<CGame>();
    CTypes::register_type<CMap>();

    CTypes::register_type<CStats>();
    CTypes::register_type<CDamage>();

    registerCustomValueTypes();

    CTypes::register_type<CListInt>();
    CTypes::registerPrimitiveType<CListInt, std::set<int>>();
    CTypes::register_type<CListString>();
    CTypes::registerPrimitiveType<CListString, std::set<std::string>>();
    CTypes::register_type<CMapStringString>();
    CTypes::registerPrimitiveType<CMapStringString, std::map<std::string, std::string>>();
    CTypes::register_type<CMapStringInt>();
    CTypes::registerPrimitiveType<CMapStringInt, std::map<std::string, int>>();
    CTypes::register_type<CMapIntString>();
    CTypes::registerPrimitiveType<CMapIntString, std::map<int, std::string>>();
    CTypes::register_type<CMapIntInt>();
    CTypes::registerPrimitiveType<CMapIntInt, std::map<int, int>>();

    CTypes::register_type<CSlotConfig>();
    CTypes::register_type<CSlot>();
    CTypes::register_type<CScript>();
}
} // namespace type_registration
