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
#include "core/CJsonUtil.h"

#include <chrono>
#include <cstdint>
#include <expected>
#include <functional>
#include <memory>
#include <optional>
#include <stdexcept>
#include <type_traits>
#include <unordered_map>
#include <utility>
#include <utility>
#include <variant>
#include <vector>

class CGame;

class CGameObject;

class CSerializerBase;
class CCreature;

enum class CSerializationErrorCode { MissingCodec, InvalidInput, TypeMismatch, MalformedGraph, CodecFailure };

struct CSerializationError {
    CSerializationErrorCode code;
    std::string source;
    std::string propertyPath;
    std::string objectType;
    std::string message;
};

template <typename T> using CSerializationResult = std::expected<T, CSerializationError>;

enum class CSerializationVisit { Object, Property, ArrayEntry, MapEntry, GraphNode, Initialization };

struct CSerializationProgressCounters {
    std::uint64_t visits = 0;
    std::uint64_t objects = 0;
    std::uint64_t properties = 0;
    std::uint64_t arrayEntries = 0;
    std::uint64_t mapEntries = 0;
    std::uint64_t graphNodes = 0;
    std::uint64_t initializations = 0;
    std::size_t records = 0;
    std::size_t bytes = 0;
};

class CSerializationProgress {
  public:
    explicit CSerializationProgress(const char *direction = nullptr) noexcept {
        if (direction)
            begin(direction);
    }
    ~CSerializationProgress() { end(); }
    CSerializationProgress(const CSerializationProgress &) = delete;
    CSerializationProgress &operator=(const CSerializationProgress &) = delete;
    void begin(const char *direction) noexcept;
    void join() noexcept;
    void end() noexcept;
    void visit(CSerializationVisit kind) noexcept;
    void finished() noexcept;
    const CSerializationProgressCounters &counters() const noexcept;

  private:
    void mark(const char *stage) noexcept;
    CSerializationProgressCounters counts;
    CSerializationProgress *session = nullptr;
    bool enabled = false;
    bool complete = false;
    const char *direction = nullptr;
    const char *lastVisit = "none";
    std::uint64_t identity = 0;
    std::uint64_t nextVisit = 1;
    int exceptions = 0;
    std::chrono::steady_clock::time_point started{};
};

class CSerializationWriteContext {
  public:
    class State;
    class PropertyScope {
      public:
        PropertyScope(CSerializationWriteContext &context, std::string property, std::string type = {});
        ~PropertyScope();
        PropertyScope(const PropertyScope &) = delete("Only one scope can restore the property path");
        PropertyScope &operator=(const PropertyScope &) = delete("Only one scope can restore the property path");

      private:
        CSerializationWriteContext &context;
        std::string previousPath;
        std::string previousType;
    };
    explicit CSerializationWriteContext(std::string source = {}, bool includeDetached = true);
    ~CSerializationWriteContext();
    CSerializationWriteContext(const CSerializationWriteContext &) = delete;
    CSerializationWriteContext &operator=(const CSerializationWriteContext &) = delete;
    CSerializationWriteContext(CSerializationWriteContext &&) = delete;
    CSerializationWriteContext &operator=(CSerializationWriteContext &&) = delete;
    bool begin();
    void end() noexcept;
    void finish(json &document);
    bool isRootOperation() const noexcept { return depth == 1; }
    State &state();
    void visit(CSerializationVisit kind) noexcept { progress.visit(kind); }
    const CSerializationProgressCounters &progressCounters() const noexcept { return progress.counters(); }
    const std::string &source() const noexcept { return sourceName; }
    const std::string &path() const noexcept { return propertyPath; }
    const std::string &objectType() const noexcept { return typeName; }
    std::unordered_map<int, std::shared_ptr<CCreature>> externalActors();

  private:
    std::string sourceName;
    std::string propertyPath;
    std::string typeName;
    bool includeDetached;
    std::size_t depth = 0;
    CSerializationProgress progress;
    std::unique_ptr<State> operationState;
};

class CSerializationReadContext {
  public:
    class State;
    class PropertyScope {
      public:
        PropertyScope(CSerializationReadContext &context, std::string property, std::string type = {},
                      bool index = false);
        ~PropertyScope();
        PropertyScope(const PropertyScope &) = delete("Only one scope can restore the property path");
        PropertyScope &operator=(const PropertyScope &) = delete("Only one scope can restore the property path");

      private:
        CSerializationReadContext &context;
        std::string previousPath;
        std::string previousProperty;
        std::string previousType;
    };

    explicit CSerializationReadContext(bool strict = false, std::string source = {},
                                       std::unordered_map<int, std::shared_ptr<CCreature>> external = {});
    ~CSerializationReadContext();
    CSerializationReadContext(const CSerializationReadContext &) = delete;
    CSerializationReadContext &operator=(const CSerializationReadContext &) = delete;
    CSerializationReadContext(CSerializationReadContext &&) = delete;
    CSerializationReadContext &operator=(CSerializationReadContext &&) = delete;
    bool begin();
    void end() noexcept;
    void finish(const std::shared_ptr<CGame> &game);
    const json &prepare(const std::shared_ptr<CGame> &game, const json &document);
    bool isRootOperation() const noexcept { return depth == 1; }
    State &state();
    void visit(CSerializationVisit kind) noexcept { progress.visit(kind); }
    const CSerializationProgressCounters &progressCounters() const noexcept { return progress.counters(); }
    void keepDocument(std::shared_ptr<const json> document);
    bool isStrict() const noexcept { return strictPolicy; }
    const std::string &source() const noexcept { return sourceName; }
    const std::string &path() const noexcept { return propertyPath; }
    const std::string &property() const noexcept { return propertyName; }
    const std::string &objectType() const noexcept { return typeName; }

  private:
    bool strictPolicy;
    std::string sourceName;
    std::string propertyPath;
    std::string propertyName;
    std::string typeName;
    std::size_t depth = 0;
    CSerializationProgress progress;
    std::unordered_map<int, std::shared_ptr<CCreature>> external;
    std::unique_ptr<State> operationState;
    std::vector<std::shared_ptr<const json>> documents;
};

namespace fn {
template <typename T>
concept JsonCodecValue = std::same_as<T, clean_t<T>> && std::copy_constructible<T>;

template <typename F, typename Result, typename Context, typename... Args>
concept JsonCallback = std::copy_constructible<F> &&
                       (std::is_invocable_r_v<CSerializationResult<Result>, F &, const Args &..., Context &> ||
                        (!std::invocable<F &, const Args &..., Context &> &&
                         std::is_invocable_r_v<CSerializationResult<Result>, F &, const Args &...>));

template <typename F, typename T>
concept JsonEncoderFor = JsonCallback<F, json, CSerializationWriteContext, T>;

template <typename F, typename T>
concept JsonDecoderFor = JsonCallback<F, T, CSerializationReadContext, std::shared_ptr<CGame>, json>;

template <typename T>
concept GameObjectPointer = SharedPtr<T> && std::convertible_to<clean_t<T>, std::shared_ptr<CGameObject>>;

template <typename T>
concept GameObjectSet = SetLike<T> && GameObjectPointer<typename clean_t<T>::value_type>;

template <typename T>
concept GameObjectMap = MapLike<T> && std::same_as<typename clean_t<T>::key_type, std::string> &&
                        GameObjectPointer<typename clean_t<T>::mapped_type>;

template <typename T>
concept GameObjectReadPointer = SharedPtr<T> && requires(std::shared_ptr<CGameObject> object) {
    dynamic_cast<typename clean_t<T>::element_type *>(object.get());
    { std::dynamic_pointer_cast<typename clean_t<T>::element_type>(object) } -> std::convertible_to<T>;
};

template <typename T>
concept GameObjectReadSet = SetLike<T> && GameObjectReadPointer<typename clean_t<T>::value_type>;

template <typename T>
concept GameObjectReadMap = MapLike<T> && std::same_as<typename clean_t<T>::key_type, std::string> &&
                            GameObjectReadPointer<typename clean_t<T>::mapped_type>;

template <typename T>
concept GameObjectInput = GameObjectReadPointer<T> || GameObjectReadSet<T> || GameObjectReadMap<T>;

template <typename T>
concept JsonRepresentation = std::same_as<T, json> || std::same_as<T, std::shared_ptr<json>>;

template <typename T>
concept JsonInput = std::same_as<T, json> || requires(T &value) {
    bool(!value);
    { *value } -> std::convertible_to<const json &>;
};
} // namespace fn

template <typename Context> class CSerializationOperation {
  public:
    explicit CSerializationOperation(Context &context) : context(context), root(context.begin()) {}
    ~CSerializationOperation() { context.end(); }
    CSerializationOperation(const CSerializationOperation &) = delete("Each operation must end exactly once");
    CSerializationOperation &
    operator=(const CSerializationOperation &) = delete("Each operation must end exactly once");
    bool isRoot() const noexcept { return root; }

  private:
    Context &context;
    bool root;
};

class CSerializationException : public std::runtime_error {
  public:
    explicit CSerializationException(CSerializationError error)
        : std::runtime_error(error.message), error(std::move(error)) {}
    const CSerializationError &getError() const noexcept { return error; }

  private:
    CSerializationError error;
};

class CSerializerBase {
    friend class CSerialization;

  public:
    virtual ~CSerializerBase() = default;

    CSerializationResult<json> serialize(const std::any &object) const;
    CSerializationResult<std::any> deserialize(const std::shared_ptr<CGame> &game, const json &object) const;

    virtual CSerializationResult<json> serialize(const std::any &object, CSerializationWriteContext &context) const = 0;
    virtual CSerializationResult<std::any> deserialize(const std::shared_ptr<CGame> &game, const json &object,
                                                       CSerializationReadContext &context) const = 0;
};

template <typename F> auto serializationResult(F &&operation) -> CSerializationResult<std::invoke_result_t<F>> {
    try {
        if constexpr (std::is_void_v<std::invoke_result_t<F>>) {
            std::invoke(std::forward<F>(operation));
            return {};
        } else {
            return std::invoke(std::forward<F>(operation));
        }
    } catch (const CSerializationException &exception) {
        return std::unexpected(exception.getError());
    } catch (const std::bad_any_cast &exception) {
        return std::unexpected(
            CSerializationError{CSerializationErrorCode::TypeMismatch, {}, {}, {}, exception.what()});
    } catch (const std::exception &exception) {
        return std::unexpected(
            CSerializationError{CSerializationErrorCode::CodecFailure, {}, {}, {}, exception.what()});
    }
}

template <typename T> T serializationValueOrThrow(CSerializationResult<T> result) {
    if (!result) {
        throw CSerializationException(std::move(result.error()));
    }
    if constexpr (!std::is_void_v<T>) {
        return std::move(*result);
    }
}

inline CSerializationResult<json> CSerializerBase::serialize(const std::any &object) const {
    return serializationResult([&]() -> json {
        CSerializationWriteContext context;
        CSerializationOperation scope(context);
        auto document = serializationValueOrThrow(serialize(object, context));
        context.finish(document);
        return document;
    });
}

inline CSerializationResult<std::any> CSerializerBase::deserialize(const std::shared_ptr<CGame> &game,
                                                                   const json &object) const {
    return serializationResult([&]() -> std::any {
        CSerializationReadContext context;
        CSerializationOperation scope(context);
        const auto &payload = context.prepare(game, object);
        auto value = serializationValueOrThrow(deserialize(game, payload, context));
        context.finish(game);
        return value;
    });
}

namespace serialization_detail {
using ObjectPtr = std::shared_ptr<CGameObject>;
using ObjectSet = std::set<ObjectPtr>;
using ObjectMap = std::map<std::string, ObjectPtr>;

template <typename T>
concept ObjectValue = std::same_as<T, ObjectPtr> || std::same_as<T, ObjectSet> || std::same_as<T, ObjectMap>;

// A codec can return a diagnostic or throw one. Both paths use the same result.
template <typename F> auto codecResult(F &&operation) {
    return serializationResult(std::forward<F>(operation)).and_then(std::identity{});
}

template <typename Result, typename F, typename Context, typename... Args>
CSerializationResult<Result> invokeCodec(F &callback, Context &context, const Args &...args) {
    if constexpr (std::invocable<F &, const Args &..., Context &>) {
        return std::invoke(callback, args..., context);
    } else {
        return std::invoke(callback, args...);
    }
}

template <typename T>
using Encoder = std::function<CSerializationResult<json>(const T &, CSerializationWriteContext &)>;
template <typename T>
using Decoder =
    std::function<CSerializationResult<T>(const std::shared_ptr<CGame> &, const json &, CSerializationReadContext &)>;

template <fn::JsonCodecValue T, fn::JsonEncoderFor<T> Encode = Encoder<T>, fn::JsonDecoderFor<T> Decode = Decoder<T>>
class CConcreteJsonCodec : public CSerializerBase {
  public:
    CConcreteJsonCodec(Encode encode, Decode decode) : encoder(std::move(encode)), decoder(std::move(decode)) {}

    using CSerializerBase::deserialize;
    using CSerializerBase::serialize;

    CSerializationResult<json> serialize(const std::any &object, CSerializationWriteContext &context) const final {
        return codecResult([&] { return invokeCodec<json>(encoder, context, std::any_cast<const T &>(object)); });
    }

    CSerializationResult<std::any> deserialize(const std::shared_ptr<CGame> &game, const json &object,
                                               CSerializationReadContext &context) const final {
        return codecResult([&] { return invokeCodec<T>(decoder, context, game, object); }).transform([](T &&value) {
            return std::any(std::move(value));
        });
    }

  private:
    mutable Encode encoder;
    mutable Decode decoder;
};
} // namespace serialization_detail

// Direct users can name the codec by value type alone. The registry stores the concrete callbacks instead.
template <fn::JsonCodecValue T> class CTypedJsonCodec final : public serialization_detail::CConcreteJsonCodec<T> {
  public:
    using Encoder = serialization_detail::Encoder<T>;
    using Decoder = serialization_detail::Decoder<T>;

    template <fn::JsonEncoderFor<T> Encode, fn::JsonDecoderFor<T> Decode>
    CTypedJsonCodec(Encode encode, Decode decode)
        : serialization_detail::CConcreteJsonCodec<T>(
              [encode = std::move(encode)](const T &value, CSerializationWriteContext &context) mutable {
                  return serialization_detail::invokeCodec<json>(encode, context, value);
              },
              [decode = std::move(decode)](const std::shared_ptr<CGame> &game, const json &object,
                                           CSerializationReadContext &context) mutable {
                  return serialization_detail::invokeCodec<T>(decode, context, game, object);
              }) {}
};

template <typename Serialized, typename Deserialized> class CSerializerFunction {
    using Object = serialization_detail::ObjectPtr;
    template <typename T>
    using Collection =
        std::conditional_t<fn::SetLike<T>, serialization_detail::ObjectSet, serialization_detail::ObjectMap>;

  public:
    template <typename T = Serialized, typename V = Deserialized>
        requires std::same_as<T, std::shared_ptr<json>> &&
                 (fn::GameObjectPointer<V> || fn::GameObjectSet<V> || fn::GameObjectMap<V>)
    static T serialize(V value) {
        if constexpr (fn::GameObjectPointer<V>) {
            return CSerializerFunction<T, Object>::serialize(value);
        } else {
            return CSerializerFunction<T, Collection<V>>::serialize(vstd::cast<Collection<V>>(value));
        }
    }

    template <typename T = Serialized, fn::GameObjectInput V = Deserialized>
        requires std::same_as<T, std::shared_ptr<json>>
    static V deserialize(std::shared_ptr<CGame> game, T document) {
        CSerializationReadContext context;
        return deserialize<T, V>(std::move(game), std::move(document), context);
    }

    template <typename T = Serialized, fn::GameObjectInput V = Deserialized>
        requires std::same_as<T, std::shared_ptr<json>>
    static V deserialize(std::shared_ptr<CGame> game, T document, CSerializationReadContext &context) {
        if constexpr (fn::GameObjectReadPointer<V>) {
            return std::dynamic_pointer_cast<typename V::element_type>(
                CSerializerFunction<T, Object>::deserialize(game, document, context));
        } else {
            return vstd::cast<V>(CSerializerFunction<T, Collection<V>>::deserialize(game, document, context));
        }
    }
};

extern std::set<std::shared_ptr<CGameObject>> array_deserialize(const std::shared_ptr<CGame> &map,
                                                                const std::shared_ptr<json> &object);

extern std::shared_ptr<json> array_serialize(const std::set<std::shared_ptr<CGameObject>> &set);

extern std::map<std::string, std::shared_ptr<CGameObject>> map_deserialize(const std::shared_ptr<CGame> &map,
                                                                           const std::shared_ptr<json> &object);

extern std::shared_ptr<json> map_serialize(const std::map<std::string, std::shared_ptr<CGameObject>> &object);

extern std::shared_ptr<CGameObject> object_deserialize(const std::shared_ptr<CGame> &game,
                                                       const std::shared_ptr<json> &config);

extern std::shared_ptr<CGameObject> object_deserialize(const std::shared_ptr<CGame> &game,
                                                       const std::shared_ptr<json> &config,
                                                       CSerializationReadContext &context);

extern std::shared_ptr<json> object_serialize(const std::shared_ptr<CGameObject> &object);

extern std::set<std::string> array_string_deserialize(std::shared_ptr<CGame> map, std::shared_ptr<json> object);

extern std::shared_ptr<json> array_string_serialize(std::set<std::string> set);

extern void add_member(const std::shared_ptr<json> &object, const std::string &key, const std::string &value);

extern void add_member(const std::shared_ptr<json> &object, const std::string &key, const std::shared_ptr<json> &value);

extern void add_member(const std::shared_ptr<json> &object, const std::string &key, bool value);

extern void add_member(const std::shared_ptr<json> &object, const std::string &key, int value);

extern void add_arr_member(const std::shared_ptr<json> &object, const std::string &value);

extern void add_arr_member(const std::shared_ptr<json> &object, const std::shared_ptr<json> &value);

extern void add_arr_member(const std::shared_ptr<json> &object, bool value);

extern void add_arr_member(const std::shared_ptr<json> &object, int value);

extern std::shared_ptr<CSerializerBase> game_object_pointer_serializer();

extern std::shared_ptr<CSerializerBase> game_object_set_serializer();

extern std::shared_ptr<CSerializerBase> game_object_map_serializer();

template <serialization_detail::ObjectValue T> class CSerializerFunction<std::shared_ptr<json>, T> {
  public:
    static std::shared_ptr<json> serialize(const T &value);

    static T deserialize(const std::shared_ptr<CGame> &game, const std::shared_ptr<json> &document) {
        CSerializationReadContext context;
        return deserialize(game, document, context);
    }

    static T deserialize(const std::shared_ptr<CGame> &game, const std::shared_ptr<json> &document,
                         CSerializationReadContext &context);
};

class CSerialization {
    static std::shared_ptr<const CSerializerBase> serializer(std::type_index type);

    template <typename Context>
    static void completeError(CSerializationError &error, const Context &context, const std::string &fallbackType) {
        if (error.source.empty()) {
            error.source = context.source();
        }
        const auto &path = context.path();
        if (!path.empty() && error.propertyPath != path && !error.propertyPath.starts_with(path + ".") &&
            !error.propertyPath.starts_with(path + "[")) {
            error.propertyPath = path + (error.propertyPath.empty() || error.propertyPath.front() == '[' ? "" : ".") +
                                 error.propertyPath;
        }
        if (error.objectType.empty()) {
            error.objectType = context.objectType().empty() ? fallbackType : context.objectType();
        }
    }

    template <typename Result, typename Context>
    static CSerializationResult<Result> withCodec(std::type_index type, Context &context, auto operation) {
        auto codec = serializer(type);
        if (!codec) {
            CSerializationError error{
                CSerializationErrorCode::MissingCodec, {}, {}, {}, "No JSON codec registered for type"};
            completeError(error, context, type.name());
            return std::unexpected(std::move(error));
        }
        CSerializationOperation scope(context);
        auto result = serialization_detail::codecResult([&] { return operation(*codec, scope.isRoot()); });
        if (!result)
            completeError(result.error(), context, type.name());
        return result;
    }

  public:
    template <typename T>
    static CSerializationResult<json> serializeExpected(const T &object, const std::string &source = {}) {
        CSerializationWriteContext context(source);
        return serializeExpected(object, context);
    }

    template <typename T>
    static CSerializationResult<json> serializeExpected(const T &object, CSerializationWriteContext &context) {
        return withCodec<json>(typeid(T), context, [&](const CSerializerBase &codec, bool root) {
            auto encoded = codec.serialize(std::any(object), context);
            if (encoded && root)
                context.finish(*encoded);
            return encoded;
        });
    }

    template <typename T>
    static CSerializationResult<T> deserializeExpected(const std::shared_ptr<CGame> &game, const json &document,
                                                       const std::string &source = {}) {
        CSerializationReadContext context(false, source);
        return deserializeExpected<T>(game, document, context);
    }

    template <typename T>
    static CSerializationResult<T> deserializeExpected(const std::shared_ptr<CGame> &game, const json &document,
                                                       CSerializationReadContext &context) {
        return withCodec<T>(typeid(T), context, [&](const CSerializerBase &codec, bool root) {
            const auto &payload = context.prepare(game, document);
            return codec.deserialize(game, payload, context).transform([&](std::any &&value) -> T {
                if (root)
                    context.finish(game);
                return vstd::any_cast<T>(std::move(value));
            });
        });
    }

    class StrictScope : public CSerializationReadContext {
      public:
        explicit StrictScope(std::string source = {}) : CSerializationReadContext(true, std::move(source)) {}
    };

    template <fn::JsonRepresentation Serialized, typename Deserialized>
    static Serialized serialize(Deserialized deserialized) {
        auto result = serializationValueOrThrow(serializeExpected(deserialized));
        if constexpr (std::same_as<Serialized, json>) {
            return result;
        } else {
            return std::make_shared<json>(std::move(result));
        }
    }

    template <fn::JsonInput Serialized, typename Deserialized>
    static Deserialized deserialize(std::shared_ptr<CGame> map, Serialized serialized) {
        if constexpr (std::same_as<Serialized, json>) {
            return serializationValueOrThrow(deserializeExpected<Deserialized>(map, serialized));
        } else {
            if (!serialized) {
                throw CSerializationException(
                    {CSerializationErrorCode::InvalidInput, {}, {}, {}, "Missing JSON input"});
            }
            return serializationValueOrThrow(deserializeExpected<Deserialized>(map, *serialized));
        }
    }

    static void setProperty(const std::shared_ptr<CGameObject> &object, const std::string &key,
                            const std::shared_ptr<json> &value);

    static void setProperty(const std::shared_ptr<CGameObject> &object, const std::string &key, const json &value,
                            CSerializationReadContext &context);

    static void setProperty(const std::shared_ptr<json> &conf, const std::string &propertyName,
                            const std::any &propertyValue);

    static void setProperty(const std::shared_ptr<json> &conf, const std::string &propertyName,
                            const std::any &propertyValue, CSerializationWriteContext &context);

    using CoercedStringProperty = std::variant<std::monostate, std::string, int, bool, std::shared_ptr<json>>;

    static CoercedStringProperty coerceStringProperty(std::type_index property, const std::string &value) {
        if (property == std::type_index(typeid(std::string))) {
            return value;
        }
        if (vstd::trim(value).empty()) {
            return std::monostate();
        }

        auto val = vstd::to_int(value);
        if (val.second) {
            return val.first;
        }
        if (value == "true") {
            return true;
        }
        if (value == "false") {
            return false;
        }

        auto parsed = CJsonUtil::parseExpectedView(value);
        if (!parsed) {
            // For an undeclared property, JSON is only a possible interpretation of the text.
            if (property != typeid(void))
                CJsonUtil::log_parse_error(parsed.error());
            return value;
        }
        if (parsed->is_string() || (parsed->is_number() && vstd::str(parsed->get<double>()) != value)) {
            return value;
        }
        return std::make_shared<json>(std::move(*parsed));
    }

    static std::string generateName(const std::shared_ptr<CGameObject> &object);

    // Clone contained actors while retaining effect references to actors outside the cloned object.
    static std::shared_ptr<CGameObject> cloneObject(const std::shared_ptr<CGameObject> &object);

    static std::string generateName(const std::shared_ptr<CGameObject> &object,
                                    const std::function<bool(const std::string &)> &isNameTaken);

    // For isolated, serial native fixtures on the loop owner, with no concurrent name generation.
    // Nested scopes restore all name-generator state, including startup guards.
    // Runtime RNGs are deliberately independent; callers save and restore them separately.
    class NameFixtureScopeForTests {
      public:
        explicit NameFixtureScopeForTests(std::optional<std::uint32_t> seed = std::nullopt);
        ~NameFixtureScopeForTests();
        NameFixtureScopeForTests(const NameFixtureScopeForTests &) = delete;
        NameFixtureScopeForTests &operator=(const NameFixtureScopeForTests &) = delete;
        NameFixtureScopeForTests(NameFixtureScopeForTests &&) = delete;
        NameFixtureScopeForTests &operator=(NameFixtureScopeForTests &&) = delete;

      private:
        class State;
        std::unique_ptr<State> previous;
    };

  private:
    friend class CGame;
    friend class CRuntimeBridge;
    static void seedGeneratedNamesForTests(std::uint32_t seed);
    static void markGameSessionStarted();

    static std::type_index getProperty(const std::shared_ptr<CGameObject> &object, const std::string &name);

    static std::type_index getGenericPropertyType(const json *object);

    static void setPropertyValue(const std::shared_ptr<CGameObject> &object, const std::string &key, const json &value,
                                 CSerializationReadContext &context);

    static void setOtherProperty(std::type_index deserializedId, const std::shared_ptr<CGameObject> &object,
                                 const std::string &key, const json &value, CSerializationReadContext &context);
};
