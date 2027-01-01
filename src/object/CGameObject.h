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
#include "core/CExport.h"
#include "core/CScopeExit.h"
#include "core/CTags.h"
#include "core/CGlobal.h"
#include "core/CUtil.h"

#include <exception>
#include <list>
#include <memory>
#include <mutex>
#include <set>
#include <utility>
#include <vector>
#include <vlazy.h>

namespace game_detail {
GAME_CORE_EXPORT void requireCurrentDefeatConstruction();
GAME_CORE_EXPORT void preserveDefeatCallbackFailure(std::exception_ptr primary);
} // namespace game_detail

class CGameEvent;

class CMap;

class CGame;

class CAnimation;

class CGameObject : public vstd::stringable, public std::enable_shared_from_this<CGameObject> {
    friend class CMap;
    friend class CObjectHandler;
    friend class CSceneManager;

    V_META(CGameObject, vstd::meta::empty, V_PROPERTY(CGameObject, std::string, name, getName, setName),
           V_PROPERTY(CGameObject, std::string, type, getType, setType),
           V_PROPERTY(CGameObject, std::string, typeId, getTypeId, setTypeId),
           V_PROPERTY(CGameObject, std::string, animation, getAnimation, setAnimation),
           V_PROPERTY(CGameObject, std::string, label, getLabel, setLabel),
           V_PROPERTY(CGameObject, std::string, description, getDescription, setDescription),
           V_PROPERTY(CGameObject, CTags, tags, getTags, setTags))

  public:
    static std::function<bool(std::shared_ptr<CGameObject>, std::shared_ptr<CGameObject>)> name_comparator;

    // Typed engine signals share the same flat string channel as the dynamic
    // per-property "<name>Changed" notifications emitted from setProperty. To stop
    // an arbitrary (config/runtime) property from spoofing a typed engine event,
    // a dynamic property notification whose derived signal name lands in this
    // reserved set is dropped fail-closed (the generic propertyChanged channel
    // still fires). The set lists every name emitted directly via signal(...) with
    // a hardcoded engine name across the codebase.
    static bool isReservedTypedSignalName(const std::string &signalName);

    static bool sameInstance(const std::shared_ptr<CGameObject> &a, const std::shared_ptr<CGameObject> &b);

    static bool sameRuntimeIdentity(const std::shared_ptr<CGameObject> &a, const std::shared_ptr<CGameObject> &b);

    static bool sameConfiguredType(const std::shared_ptr<CGameObject> &a, const std::shared_ptr<CGameObject> &b);

    static bool equivalentValue(const std::shared_ptr<CGameObject> &a, const std::shared_ptr<CGameObject> &b);

    class PropertyNotificationBatch {
      public:
        explicit PropertyNotificationBatch(CGameObject &object);

        ~PropertyNotificationBatch();

        PropertyNotificationBatch(const PropertyNotificationBatch &) = delete;

        PropertyNotificationBatch &operator=(const PropertyNotificationBatch &) = delete;

      private:
        CGameObject &object;
    };

    CGameObject();

    ~CGameObject() override;

    std::shared_ptr<CMap> getMap();

    // The session is a weak owner and is deliberately absent from serialized properties.
    std::shared_ptr<CGame> getGame();

    virtual void setGame(std::shared_ptr<CGame> game);

    template <fn::GameObjectDerived T = CGameObject> std::shared_ptr<T> ptr() {
        return vstd::cast<T>(shared_from_this());
    }

    template <typename T> void setProperty(std::string name, T property) {
        game_detail::requireCurrentDefeatConstruction();
        auto object = this->ptr();
        directPropertyNotificationSuppressedNames.push_back(name);
        try {
            auto metadata = this->meta();
            game_detail::requireCurrentDefeatConstruction();
            const bool registered = metadata->has_property(name, object);
            game_detail::requireCurrentDefeatConstruction();
            auto setterMetadata = this->meta();
            game_detail::requireCurrentDefeatConstruction();
            if (registered) {
                setterMetadata->set_property<CGameObject, T>(name, object, std::move(property));
            } else {
                setterMetadata->set_dynamic_property<CGameObject, T>(name, object, std::move(property));
            }
            game_detail::requireCurrentDefeatConstruction();
        } catch (...) {
            auto primary = std::current_exception();
            directPropertyNotificationSuppressedNames.pop_back();
            game_detail::preserveDefeatCallbackFailure(primary);
            std::rethrow_exception(primary);
        }
        directPropertyNotificationSuppressedNames.pop_back();
        recordPropertyChanged(name);
    }

    template <typename T> T getProperty(std::string name) {
        return this->meta()->get_property<CGameObject, T>(name, this->ptr());
    }

    bool hasProperty(std::string name);

    void setStringProperty(std::string name, std::string value);

    void setBoolProperty(std::string name, bool value);

    void setNumericProperty(std::string name, int value);

    std::string getStringProperty(std::string name);

    bool getBoolProperty(std::string name);

    int getNumericProperty(std::string name);

    template <fn::GameObjectDerived T = CGameObject>
    void setObjectProperty(std::string name, std::shared_ptr<T> object) {
        setProperty(name, object);
    }

    template <fn::GameObjectDerived T = CGameObject> std::shared_ptr<T> getObjectProperty(std::string name) {
        return getProperty<std::shared_ptr<T>>(name);
    }

    template <fn::GameObjectDerived T = CGameObject> std::shared_ptr<T> clone() { return vstd::cast<T>(_clone()); }

    void incProperty(std::string name, int value);

    bool hasTag(CTag tag);

    bool hasTag(const std::string &tag);

    void addTag(CTag tag);

    void addTag(const std::string &tag);

    void removeTag(CTag tag);

    void removeTag(const std::string &tag);

  public:
    std::string getType();

    void setType(std::string type);

    std::string getTypeId();

    void setTypeId(std::string _typeId);

    std::string getName();

    void setName(std::string name);

    std::string to_string() override;

    CTags getTags();

    void setTags(CTags tags);

    std::string getAnimation();

    void setAnimation(std::string animation);

    std::string getLabel();

    void setLabel(std::string _label);

    std::string getDescription();

    void setDescription(std::string _description);

    std::shared_ptr<CAnimation> getGraphicsObject();

    void connect(std::string signal, std::shared_ptr<CGameObject> object, std::string slot);

    void disconnect(const std::string &signal, const std::shared_ptr<CGameObject> &object, const std::string &slot);

    void notifyPropertyChanged(const std::string &name);

    void notifyPropertiesChanged(const std::set<std::string> &names);

    template <bool now = false, typename... Args> void signal(std::string signal, Args... args) {
        auto pending = connections.beginEmission();
        if (!pending.remaining) {
            return;
        }
        // A synchronous slot can release the sender's last external owner.
        const auto sender = now ? weak_from_this().lock() : nullptr;
        const CScopeExit finish{[this]() noexcept { connections.endEmission(); }};
        while (pending.remaining) {
            auto [target, slot] = connections.next(pending, signal);
            if (!target) {
                break;
            }
            auto task = [target = std::move(target), slot = std::move(slot), args...] {
                if (slot.empty()) {
                    return;
                }
                try {
                    target->meta()->invoke_method<void, CGameObject, Args...>(slot, target, args...);
                } catch (const std::exception &exception) {
                    vstd::logger::warning("Ignoring signal slot callback failure:", slot, exception.what());
                }
            };
            if constexpr (now) {
                task();
            } else {
                dispatchDeferred(std::move(task));
            }
        }
    }

  protected:
    [[nodiscard]] std::shared_ptr<CGame> lockGame() const noexcept { return game.lock(); }

    void recordDirectPropertyChanged(const std::string &name);

  private:
    void dispatchDeferred(vstd::move_only_function<void()> callback);

    struct Connection {
        std::string signal;
        std::weak_ptr<CGameObject> target;
        const CGameObject *identity; // Comparison only. A shared_ptr alias can have a different owner.
        std::string slot;
    };

    struct Connections {
        struct Emission {
            std::list<Connection>::const_iterator position;
            std::size_t remaining;
        };
        struct Listener {
            std::shared_ptr<CGameObject> target;
            std::string slot;
        };

        Connections() = default;
        Connections(const Connections &other);
        Connections &operator=(const Connections &other);

        Emission beginEmission();
        Listener next(Emission &pending, const std::string &name);
        void endEmission() noexcept;
        void pruneLocked() noexcept;

        mutable std::mutex mutex;
        std::list<Connection> entries;
        std::size_t active = 0;
        bool prunePending = false;
    };

    Connections connections;

    std::shared_ptr<CGameObject> _clone();

    void setOwningMap(std::shared_ptr<CMap> map);

    void clearOwningMap(const std::shared_ptr<CMap> &expectedMap);

    void beginPropertyNotificationBatch();

    void endPropertyNotificationBatch();

    void recordPropertyChanged(const std::string &name);

    void notifyPropertyChangedWithoutInvalidation(const std::string &name);

    void notifyPropertiesChangedWithoutInvalidation(const std::set<std::string> &names);

    void invalidateCachedPropertyState(const std::string &name);

    void invalidateCachedPropertyState(const std::set<std::string> &names);

    vstd::lazy<CAnimation> graphicsObject;

    std::string type;
    std::string typeId;
    std::string name;
    std::string animation;
    std::string label;
    std::string description;

    CTags tags;

    std::weak_ptr<CGame> game;
    std::weak_ptr<CMap> owningMap;

    int propertyNotificationBatchDepth = 0;
    std::vector<std::string> directPropertyNotificationSuppressedNames;
    std::set<std::string> batchedPropertyNotifications;
};

class CVisitable {
  public:
    virtual void onEnter(std::shared_ptr<CGameEvent>) = 0;

    virtual vstd::task<void> onEnterAsync(std::shared_ptr<CGameEvent> event) {
        onEnter(std::move(event));
        co_return;
    }

    virtual void onLeave(std::shared_ptr<CGameEvent>) = 0;

    virtual ~CVisitable() = default;
};

class CMoveable {
  public:
    virtual void beforeMove() = 0;

    virtual vstd::task<void> beforeMoveAsync() {
        beforeMove();
        co_return;
    }

    virtual void cancelMove() {}

    virtual void afterMove() = 0;

    virtual vstd::task<void> afterMoveAsync() {
        afterMove();
        co_return;
    }

    virtual ~CMoveable() = default;
};

class CWearable {
  public:
    virtual void onEquip(std::shared_ptr<CGameEvent>) = 0;

    virtual void onUnequip(std::shared_ptr<CGameEvent>) = 0;

    virtual ~CWearable() = default;
};

class CUsable {
  public:
    virtual void onUse(std::shared_ptr<CGameEvent>) = 0;

    virtual ~CUsable() = default;
};

class CTurnable {
  public:
    virtual void onTurn(std::shared_ptr<CGameEvent>) = 0;

    virtual ~CTurnable() = default;
};

class CCreatable {
  public:
    virtual void onCreate(std::shared_ptr<CGameEvent>) = 0;

    virtual void onDestroy(std::shared_ptr<CGameEvent>) = 0;

    virtual ~CCreatable() = default;
};
