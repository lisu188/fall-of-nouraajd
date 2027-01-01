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

#include "core/CConcepts.h"
#include "core/CGlobal.h"
#include <expected>
#include <string_view>

namespace CJsonUtil {
struct JsonParseError {
    std::string source;
    std::string message;
    std::string preview;
    std::source_location location;
};

using JsonParseResult = std::expected<json, JsonParseError>;

inline std::shared_ptr<json> alias(const std::shared_ptr<json> &owner, json &value) {
    return std::shared_ptr<json>(owner, &value);
}

inline std::shared_ptr<const json> alias(const std::shared_ptr<const json> &owner, const json &value) {
    return std::shared_ptr<const json>(owner, &value);
}

inline std::string previewJsonView(std::string_view text, std::size_t limit = 120) {
    if (text.empty()) {
        return "<empty>";
    }
    std::string preview(text.substr(0, limit));
    for (char &ch : preview) {
        if (ch == '\n' || ch == '\r' || ch == '\t') {
            ch = ' ';
        }
    }
    if (text.size() > limit) {
        preview += "...";
    }
    return preview;
}

inline std::string preview_json(std::string text, std::size_t limit = 120) { return previewJsonView(text, limit); }

inline void log_parse_error(const JsonParseError &error) {
    vstd::logger::warning("Failed to parse json from", error.source.empty() ? "<unknown>" : error.source, ":",
                          error.message, "preview:", error.preview);
}

template <fn::JsonObjectPointer T> bool hasStringProp(T object, std::string prop) {
    return object->count(prop) && (*object)[prop].is_string();
}

template <fn::JsonObjectPointer T> bool hasObjectProp(T object, std::string prop) {
    return object->count(prop) && (*object)[prop].is_object();
}

template <fn::JsonObjectPointer T> bool isRef(T object) {
    if (object == nullptr || !object->is_object()) {
        return false;
    }
    if (object->size() == 1) {
        return hasStringProp(object, "ref");
    } else if (object->size() == 2) {
        return hasObjectProp(object, "properties") && hasStringProp(object, "ref");
    }
    return false;
}

template <fn::JsonMapPointer T> bool isType(T object) {
    if (object == nullptr || !object->is_object() || !hasStringProp(object, "class")) {
        return false;
    }
    for (const auto &[key, value] : object->items()) {
        if (key == "properties") {
            if (!value.is_object()) {
                return false;
            }
        } else if (key == "tilePalette") {
            if (!value.is_array() || object->at("class").template get<std::string>() != "CMap")
                return false;
        } else if (key != "class" && key != "effectActorId" && key != "effectActorReference" &&
                   key != "effectReferences" && key != "effectGraph") {
            return false;
        }
    }
    return true;
}

template <fn::JsonMapPointer T> bool isObject(T object) { return isRef(object) || isType(object); }

template <fn::JsonMapPointer T> bool isMap(T object) {
    if (object == nullptr || !object->is_object()) {
        return false;
    }
    for (const auto &[key, value] : object->items()) {
        (void)key; // to silence compiler
        if (!value.is_object() || !isObject(&value)) {
            return false;
        }
    }
    return true;
}

inline JsonParseResult parseExpectedView(std::string_view text, const std::string &source = std::string(),
                                         std::source_location location = std::source_location::current()) {
    try {
        return json::parse(text);
    } catch (const std::exception &exception) {
        return std::unexpected(JsonParseError{source, exception.what(), previewJsonView(text), location});
    }
}

inline JsonParseResult parse_expected(std::string text, const std::string &source = std::string(),
                                      std::source_location location = std::source_location::current()) {
    return parseExpectedView(text, source, location);
}

inline std::shared_ptr<json> fromStringView(std::string_view text, const std::string &source = std::string()) {
    auto result = parseExpectedView(text, source);
    if (!result) {
        log_parse_error(result.error());
        return nullptr;
    }
    return std::make_shared<json>(std::move(*result));
}

template <typename T = void>
std::shared_ptr<json> from_string(std::string text, const std::string &source = std::string()) {
    return fromStringView(text, source);
}

template <fn::JsonDumpPointer T> std::string to_string(T value, int indent = -1) { return value->dump(indent); }

inline std::shared_ptr<json> clone(const json &value) { return std::make_shared<json>(value); }

inline std::shared_ptr<json> clone(const std::shared_ptr<json> &value) { return std::make_shared<json>(*value); }

inline std::shared_ptr<json> clone(const std::shared_ptr<const json> &value) { return std::make_shared<json>(*value); }

inline std::shared_ptr<json> clone(const json *value) { return std::make_shared<json>(*value); }
} // namespace CJsonUtil
