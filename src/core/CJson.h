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
#pragma once

#include <concepts>
#include <cstdint>
#include <initializer_list>
#include <map>
#include <stdexcept>
#include <string>
#include <string_view>
#include <variant>
#include <vector>

namespace game::json_detail {
class Decoder;

template <typename T>
concept Number =
    std::same_as<T, int> || std::same_as<T, unsigned int> || std::same_as<T, long> || std::same_as<T, unsigned long> ||
    std::same_as<T, long long> || std::same_as<T, unsigned long long> || std::same_as<T, double>;
} // namespace game::json_detail

class json {
  public:
    using object_t = std::map<std::string, json>;
    using array_t = std::vector<json>;

    json();
    json(std::nullptr_t);
    json(const char *value);
    json(std::string value);
    json(bool value);
    json(int value);
    json(unsigned int value);
    json(long value);
    json(unsigned long value);
    json(long long value);
    json(unsigned long long value);
    json(double value);
    json(std::initializer_list<object_t::value_type> values);

    static json object();
    static json array();
    static json array(std::initializer_list<json> values);
    static json parse(const char *text);
    static json parse(const std::string &text);
    static json parse(std::string_view text);

    bool is_null() const;
    bool is_object() const;
    bool is_array() const;
    bool is_string() const;
    bool is_boolean() const;
    bool is_number() const;
    bool is_number_integer() const;
    bool is_number_unsigned() const;
    bool empty() const;
    std::size_t size() const;
    std::size_t count(const std::string &key) const;
    bool contains(const std::string &key) const;

    json &operator[](const std::string &key);
    json &operator[](const char *key);
    const json &operator[](const std::string &key) const;
    const json &operator[](const char *key) const;
    json &operator[](int index);
    const json &operator[](int index) const;
    json &operator[](unsigned int index);
    const json &operator[](unsigned int index) const;
    json &operator[](std::size_t index);
    const json &operator[](std::size_t index) const;
    json &at(const std::string &key);
    const json &at(const std::string &key) const;
    json &at(std::size_t index);
    const json &at(std::size_t index) const;
    void erase(const std::string &key);

    object_t &items();
    const object_t &items() const;
    array_t::iterator begin();
    array_t::iterator end();
    array_t::const_iterator begin() const;
    array_t::const_iterator end() const;
    array_t::const_iterator cbegin() const;
    array_t::const_iterator cend() const;

    template <typename T> T value(const std::string &key, T fallback) const {
        const auto *member = findMember(key);
        if (!member) {
            return fallback;
        }
        try {
            return member->get<T>();
        } catch (const std::exception &) {
            return fallback;
        }
    }

    template <typename T> T get() const {
        if constexpr (std::same_as<T, std::string> || std::same_as<T, bool>) {
            if (const auto *value = std::get_if<T>(&data))
                return *value;
            throw std::runtime_error(std::same_as<T, bool> ? "json value is not a boolean"
                                                           : "json value is not a string");
        } else {
            static_assert(game::json_detail::Number<T>, "unsupported json::get<T>() type");
            if (const auto *value = std::get_if<std::int64_t>(&data))
                return static_cast<T>(*value);
            if (const auto *value = std::get_if<std::uint64_t>(&data))
                return static_cast<T>(*value);
            if constexpr (std::same_as<T, double>) {
                if (const auto *value = std::get_if<double>(&data))
                    return *value;
                throw std::runtime_error("json value is not numeric");
            } else if constexpr (std::unsigned_integral<T>) {
                throw std::runtime_error("json value is not an unsigned integer");
            } else {
                throw std::runtime_error("json value is not an integer");
            }
        }
    }

    std::string dump(int indent = -1) const;

  private:
    friend class game::json_detail::Decoder;

    using storage_t =
        std::variant<std::nullptr_t, object_t, array_t, std::string, std::int64_t, std::uint64_t, double, bool>;

    storage_t data;

    template <typename Container> Container &ensureContainer();
    template <typename Container> const Container &containerOrEmpty() const;
    const json *findMember(const std::string &key) const;
    const object_t *objectPtr() const;
    const array_t *arrayPtr() const;
    static const json &nullValue();
};
