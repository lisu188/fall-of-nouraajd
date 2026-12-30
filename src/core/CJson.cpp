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
#include "core/CJson.h"
#include "core/CJsonParseDiagnostics.h"

#include <algorithm>
#include <bit>
#include <cmath>
#include <cstring>
#include <iomanip>
#include <limits>
#include <optional>
#include <sstream>
#include <utility>

#include <simdjson.h>

namespace {
constexpr std::size_t retainedInputLimit = 4 * 1024 * 1024;

#ifdef GAME_JSON_DIAGNOSTICS
thread_local game::json_detail::ParseDiagnostics diagnostics;
#define GAME_JSON_RECORD(counter) (++diagnostics.counter)
#else
#define GAME_JSON_RECORD(counter) ((void)0)
#endif

std::runtime_error simdjsonError(const std::string &context, simdjson::error_code error) {
    return std::runtime_error(context + ": " + simdjson::error_message(error));
}

void checkParseError(simdjson::error_code error) {
    if (error != simdjson::SUCCESS) {
        throw simdjsonError("failed to parse JSON", error);
    }
}

struct ParseContext {
    simdjson::dom::parser parser;
    std::vector<char> input;
    bool active = false;

    ParseContext() { GAME_JSON_RECORD(parserCreations); }

    void prepare(std::string_view text) {
        const auto capacity =
            text.size() <= retainedInputLimit ? std::bit_ceil(std::max<std::size_t>(64, text.size())) : text.size();
        if (capacity > input.max_size() - simdjson::SIMDJSON_PADDING) {
            throw simdjsonError("failed to parse JSON", simdjson::CAPACITY);
        }
        if (input.size() < capacity + simdjson::SIMDJSON_PADDING) {
            input.resize(capacity + simdjson::SIMDJSON_PADDING);
            GAME_JSON_RECORD(scratchGrowths);
        }
        if (parser.capacity() < capacity) {
            checkParseError(parser.allocate(capacity));
            GAME_JSON_RECORD(parserGrowths);
        }
        if (!text.empty()) {
            std::memcpy(input.data(), text.data(), text.size());
        }
        std::memset(input.data() + text.size(), 0, simdjson::SIMDJSON_PADDING);
    }
};

thread_local ParseContext retainedContext;

class ParseLease {
  public:
    explicit ParseLease(std::size_t size) {
        if (size <= retainedInputLimit && !retainedContext.active) {
            context = &retainedContext;
            context->active = true;
        } else {
            temporary.emplace();
            context = &*temporary;
            GAME_JSON_RECORD(temporaryContexts);
        }
    }

    ParseLease(const ParseLease &) = delete("A parser lease must release its context exactly once");
    ParseLease &operator=(const ParseLease &) = delete("A parser lease cannot take over an active context");

    ~ParseLease() {
        if (context == &retainedContext) {
            context->active = false;
        }
    }

    ParseContext &get() { return *context; }

  private:
    std::optional<ParseContext> temporary;
    ParseContext *context = nullptr;
};
} // namespace

namespace game::json_detail {
ParseDiagnostics parseDiagnostics() noexcept {
#ifdef GAME_JSON_DIAGNOSTICS
    auto result = diagnostics;
    result.retainedCapacity =
        retainedContext.input.empty() ? 0 : retainedContext.input.size() - simdjson::SIMDJSON_PADDING;
    return result;
#else
    return {};
#endif
}

void resetParseDiagnostics() noexcept {
#ifdef GAME_JSON_DIAGNOSTICS
    diagnostics = {};
#endif
}

class Decoder {
    template <typename T> static T checked(simdjson::simdjson_result<T> result) {
        T value{};
        checkParseError(std::move(result).get(value));
        return value;
    }

  public:
    static json decode(const simdjson::dom::element &element) {
        GAME_JSON_RECORD(valuesDecoded);
        using Type = simdjson::dom::element_type;
        switch (element.type()) {
        case Type::ARRAY: {
            const auto array = checked(element.get_array());
            json result = json::array();
            auto &values = std::get<json::array_t>(result.data);
            if (array.size() != 0) {
                values.reserve(array.size());
                GAME_JSON_RECORD(arrayGrowths);
            }
            for (auto child : array) {
                values.emplace_back(decode(child));
                GAME_JSON_RECORD(arrayAppends);
            }
            return result;
        }
        case Type::OBJECT: {
            const auto object = checked(element.get_object());
            json result = json::object();
            auto &fields = std::get<json::object_t>(result.data);
            for (simdjson::dom::key_value_pair field : object) {
                auto [entry, inserted] = fields.try_emplace(std::string(field.key));
                if (!inserted) {
                    throw std::runtime_error("duplicate JSON object key: " + entry->first);
                }
                GAME_JSON_RECORD(objectInsertions);
                entry->second = decode(field.value);
            }
            return result;
        }
        case Type::STRING:
        case Type::BIGINT:
            return std::string(checked(element.get_string()));
        case Type::INT64:
            return checked(element.get_int64());
        case Type::UINT64:
            return checked(element.get_uint64());
        case Type::DOUBLE:
            return checked(element.get_double());
        case Type::BOOL:
            return checked(element.get_bool());
        case Type::NULL_VALUE:
            return nullptr;
        }
        return nullptr;
    }
};
} // namespace game::json_detail

namespace {
void appendEscapedString(std::ostringstream &stream, const std::string &value) {
    stream << '"';
    std::size_t begin = 0;
    const auto writeLiteral = [&](std::size_t end) {
        if (end > begin) {
            stream.write(value.data() + begin, static_cast<std::streamsize>(end - begin));
            GAME_JSON_RECORD(literalWrites);
        }
    };
    for (std::size_t i = 0; i < value.size(); ++i) {
        const auto ch = static_cast<unsigned char>(value[i]);
        if (ch >= 0x20 && ch != '"' && ch != '\\')
            continue;
        writeLiteral(i);
        begin = i + 1;
        switch (ch) {
        case '"':
            stream << "\\\"";
            break;
        case '\\':
            stream << "\\\\";
            break;
        case '\b':
            stream << "\\b";
            break;
        case '\f':
            stream << "\\f";
            break;
        case '\n':
            stream << "\\n";
            break;
        case '\r':
            stream << "\\r";
            break;
        case '\t':
            stream << "\\t";
            break;
        default:
            stream << "\\u" << std::hex << std::setw(4) << std::setfill('0') << static_cast<int>(ch) << std::dec
                   << std::setfill(' ');
            break;
        }
    }
    writeLiteral(value.size());
    stream << '"';
}

template <typename Range>
void appendCollection(std::ostringstream &stream, const Range &entries, int indent, int depth, auto &write) {
    constexpr bool object = std::same_as<Range, json::object_t>;
    auto newline = [&](int level) {
        if (indent >= 0)
            stream << '\n' << std::setw(level * indent) << "";
    };
    stream << (object ? '{' : '[');
    bool first = true;
    for (const auto &entry : entries) {
        if (!first)
            stream << ',';
        first = false;
        newline(depth + 1);
        if constexpr (object) {
            appendEscapedString(stream, entry.first);
            stream << (indent >= 0 ? ": " : ":");
            write(entry.second, depth + 1);
        } else {
            write(entry, depth + 1);
        }
    }
    if (!entries.empty())
        newline(depth);
    stream << (object ? '}' : ']');
}
} // namespace

json::json() : data(nullptr) {}

json::json(std::nullptr_t) : data(nullptr) {}

json::json(const char *value) : data(std::string(value == nullptr ? "" : value)) {}

json::json(std::string value) : data(std::move(value)) {}

json::json(bool value) : data(value) {}

json::json(int value) : data(static_cast<std::int64_t>(value)) {}

json::json(unsigned int value) : data(static_cast<std::uint64_t>(value)) {}

json::json(long value) : data(static_cast<std::int64_t>(value)) {}

json::json(unsigned long value) : data(static_cast<std::uint64_t>(value)) {}

json::json(long long value) : data(static_cast<std::int64_t>(value)) {}

json::json(unsigned long long value) : data(static_cast<std::uint64_t>(value)) {}

json::json(double value) : data(value) {}

json::json(std::initializer_list<object_t::value_type> values) : data(object_t{}) {
    auto &object = std::get<object_t>(data);
    for (const auto &[key, value] : values) {
        object[key] = value;
    }
}

json json::object() {
    json value;
    value.data = object_t{};
    return value;
}

json json::array() { return array({}); }

json json::array(std::initializer_list<json> values) {
    json value;
    value.data.emplace<array_t>(values);
    return value;
}

json json::parse(const char *text) { return parse(std::string_view(text == nullptr ? "" : text)); }

json json::parse(const std::string &text) { return parse(std::string_view(text)); }

json json::parse(std::string_view text) {
    ParseLease lease(text.size());
    auto &context = lease.get();
    context.prepare(text);
    simdjson::dom::element element;
    checkParseError(context.parser.parse(context.input.data(), text.size(), false).get(element));
    return game::json_detail::Decoder::decode(element);
}

bool json::is_null() const { return std::holds_alternative<std::nullptr_t>(data); }

bool json::is_object() const { return std::holds_alternative<object_t>(data); }

bool json::is_array() const { return std::holds_alternative<array_t>(data); }

bool json::is_string() const { return std::holds_alternative<std::string>(data); }

bool json::is_boolean() const { return std::holds_alternative<bool>(data); }

bool json::is_number() const { return is_number_integer() || std::holds_alternative<double>(data); }

bool json::is_number_integer() const {
    return std::holds_alternative<std::int64_t>(data) || std::holds_alternative<std::uint64_t>(data);
}

bool json::is_number_unsigned() const { return std::holds_alternative<std::uint64_t>(data); }

bool json::empty() const { return size() == 0; }

std::size_t json::size() const {
    if (const auto object = objectPtr()) {
        return object->size();
    }
    if (const auto array = arrayPtr()) {
        return array->size();
    }
    if (const auto *text = std::get_if<std::string>(&data)) {
        return text->size();
    }
    return 0;
}

std::size_t json::count(const std::string &key) const { return contains(key) ? 1 : 0; }

const json *json::findMember(const std::string &key) const {
    const auto *object = objectPtr();
    if (!object)
        return nullptr;
    const auto it = object->find(key);
    return it == object->end() ? nullptr : &it->second;
}

bool json::contains(const std::string &key) const { return findMember(key) != nullptr; }

template <typename Container> Container &json::ensureContainer() {
    if (!std::holds_alternative<Container>(data))
        data = Container{};
    return std::get<Container>(data);
}

template <typename Container> const Container &json::containerOrEmpty() const {
    if (const auto *container = std::get_if<Container>(&data))
        return *container;
    static const Container empty;
    return empty;
}

json &json::operator[](const std::string &key) { return ensureContainer<object_t>()[key]; }

json &json::operator[](const char *key) { return (*this)[std::string(key == nullptr ? "" : key)]; }

const json &json::operator[](const std::string &key) const {
    const auto *member = findMember(key);
    return member ? *member : nullValue();
}

const json &json::operator[](const char *key) const { return (*this)[std::string(key == nullptr ? "" : key)]; }

json &json::operator[](int index) { return (*this)[static_cast<std::size_t>(index)]; }

const json &json::operator[](int index) const { return (*this)[static_cast<std::size_t>(index)]; }

json &json::operator[](unsigned int index) { return (*this)[static_cast<std::size_t>(index)]; }

const json &json::operator[](unsigned int index) const { return (*this)[static_cast<std::size_t>(index)]; }

json &json::operator[](std::size_t index) {
    auto &array = ensureContainer<array_t>();
    if (index >= array.size()) {
        array.resize(index + 1);
    }
    return array[index];
}

const json &json::operator[](std::size_t index) const {
    const auto array = arrayPtr();
    if (array == nullptr || index >= array->size()) {
        return nullValue();
    }
    return (*array)[index];
}

json &json::at(const std::string &key) { return ensureContainer<object_t>().at(key); }

const json &json::at(const std::string &key) const {
    const auto object = objectPtr();
    if (object == nullptr) {
        throw std::out_of_range("json value is not an object");
    }
    return object->at(key);
}

json &json::at(std::size_t index) { return ensureContainer<array_t>().at(index); }

const json &json::at(std::size_t index) const {
    const auto array = arrayPtr();
    if (array == nullptr) {
        throw std::out_of_range("json value is not an array");
    }
    return array->at(index);
}

void json::erase(const std::string &key) {
    if (auto object = std::get_if<object_t>(&data)) {
        object->erase(key);
    }
}

json::object_t &json::items() { return ensureContainer<object_t>(); }

const json::object_t &json::items() const { return containerOrEmpty<object_t>(); }

json::array_t::iterator json::begin() { return ensureContainer<array_t>().begin(); }

json::array_t::iterator json::end() { return ensureContainer<array_t>().end(); }

json::array_t::const_iterator json::begin() const { return containerOrEmpty<array_t>().begin(); }

json::array_t::const_iterator json::end() const { return containerOrEmpty<array_t>().end(); }

json::array_t::const_iterator json::cbegin() const { return begin(); }

json::array_t::const_iterator json::cend() const { return end(); }

std::string json::dump(int indent) const {
    std::ostringstream stream;
    auto write = [&](this auto &self, const json &node, int depth) -> void {
        if (const auto *object = node.objectPtr())
            appendCollection(stream, *object, indent, depth, self);
        else if (const auto *array = node.arrayPtr())
            appendCollection(stream, *array, indent, depth, self);
        else if (const auto *text = std::get_if<std::string>(&node.data))
            appendEscapedString(stream, *text);
        else if (node.is_boolean())
            stream << (node.get<bool>() ? "true" : "false");
        else if (node.is_number_unsigned())
            stream << node.get<unsigned long long>();
        else if (node.is_number_integer())
            stream << node.get<long long>();
        else if (const auto *number = std::get_if<double>(&node.data); number && std::isfinite(*number))
            stream << std::setprecision(std::numeric_limits<double>::max_digits10) << *number;
        else
            stream << "null";
    };
    write(*this, 0);
    return std::move(stream).str();
}

const json::object_t *json::objectPtr() const { return std::get_if<object_t>(&data); }

const json::array_t *json::arrayPtr() const { return std::get_if<array_t>(&data); }

const json &json::nullValue() {
    static const json value(nullptr);
    return value;
}
