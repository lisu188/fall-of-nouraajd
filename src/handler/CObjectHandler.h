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

#include <exception>
#include <functional>

#include "core/CConcepts.h"
#include "core/CGlobal.h"
#include "core/CUtil.h"

#include "core/CSerialization.h"
#include "object/CGameObject.h"
#include <atomic>
#include <string_view>

class CMap;
class CTile;
class CConfigurationProvider;

class CObjectHandler : public CGameObject {
  public:
    CObjectHandler();

    // Snapshots the per-game registration tables for one synchronous load operation. A committed
    // nested operation supersedes an older snapshot; a failed nested operation restores its parent.
    class RegistrationTransaction {
      public:
        explicit RegistrationTransaction(std::shared_ptr<CObjectHandler> handler,
                                         std::function<bool()> canRollback = {});
        ~RegistrationTransaction();

        RegistrationTransaction(const RegistrationTransaction &) = delete("registration transactions own a scope");
        RegistrationTransaction &
        operator=(const RegistrationTransaction &) = delete("registration transactions own a scope");
        RegistrationTransaction(RegistrationTransaction &&) = delete("registration transactions own a scope");
        RegistrationTransaction &
        operator=(RegistrationTransaction &&) = delete("registration transactions own a scope");

        bool isCurrent() const;
        bool commit();

      private:
        struct State;
        std::unique_ptr<State> state;
    };

    template <fn::GameObjectDerived T = CGameObject>
    std::shared_ptr<T> createObject(std::shared_ptr<CGame> game, std::string type) {
        return vstd::cast<T>(_createObject(game, type));
    }

    template <fn::GameObjectDerived T = CGameObject>
    std::shared_ptr<T> createObject(std::shared_ptr<CGame> game, std::string type, CSerializationReadContext &context) {
        return vstd::cast<T>(_createObject(game, type, context));
    }

    template <fn::MetaRegisteredGameObject T = CGameObject>
    std::shared_ptr<T> createObject(std::shared_ptr<CGame> game) {
        return vstd::cast<T>(_createObject(game, T::static_meta()->name()));
    }

    // Construct one inline class or configured ref without adding a temporary id to the registry.
    std::shared_ptr<CGameObject> createObjectFromString(const std::shared_ptr<CGame> &game, std::string_view text);

    template <fn::GameObjectDerived T> std::shared_ptr<T> clone(std::shared_ptr<T> object) {
        return vstd::cast<T>(_clone(object));
    }

    std::vector<std::string> getAllTypes();

    std::vector<std::string> getAllSubTypes(const std::string &claz);

    // Provider-less file registration retains the process-wide compatibility cache.
    // Game-owned loaders pass their context provider explicitly.
    void registerConfig(const std::string &path);

    void registerConfig(const std::string &path, CConfigurationProvider &provider);

    void registerConfig(const std::string &name, std::shared_ptr<json> value);

    void registerConfig(const std::string &name, std::shared_ptr<const json> value);

    void unregisterConfig(const std::string &name);

    void registerConfig(const std::set<std::string> &paths);

    void registerConfig(const std::set<std::string> &paths, CConfigurationProvider &provider);

    void registerType(std::string name, std::function<std::shared_ptr<CGameObject>()> constructor);
    void registerNativeType(std::string name, std::function<std::shared_ptr<CGameObject>()> constructor);

    // Map-script registration scope. Class names registered while the scope is active (i.e. while a
    // map's script.py is being loaded) are treated as map-scoped: a later map-scoped registration of
    // the same name overrides an earlier map-scoped one, so a transition destination runs its own
    // class rather than a previously loaded map's identically named class. Persistent registrations
    // (core types, native/global plugins, and manual registerType calls made outside this scope) are
    // never overridden by a map script, preserving core-type protection and explicit test overrides.
    void beginMapScriptScope();

    void endMapScriptScope();

    std::shared_ptr<CGameObject> getType(const std::string &name);

    std::shared_ptr<const json> getConfig(const std::string &type);

    std::string getClass(const std::string &type);
    std::uint64_t getNavigationConfigRevision() const;
    std::optional<std::pair<bool, int>> getStaticTileNavigation(const std::string &type);

    struct TileRecipeDiagnostics {
        std::size_t compilations = 0;
        std::size_t applications = 0;
        std::size_t invalidations = 0;
        std::size_t typedWrites = 0;
    };
    TileRecipeDiagnostics getTileRecipeDiagnostics() const;

    // Used inside the regular object codec's property batch; unsupported configurations retain its scalar dispatch.
    bool applyTileRecipe(const std::shared_ptr<CGameObject> &object, const json &config);

  private:
    friend class CRngHandler;
    friend class CSevenSunsDialogue;
    friend class CSevenSunsMerchantDialogue;
    friend class CSevenSunsMerchantStock;
    friend class CSerializationConstructionGuard;
    friend class CMapLoader;
    friend void game_detail::requireCurrentDefeatConstruction();
    friend void game_detail::preserveDefeatCallbackFailure(std::exception_ptr primary);

    struct DefeatConstructionState;
    class DefeatConstructionScope {
      public:
        ~DefeatConstructionScope() noexcept;
        DefeatConstructionScope(const DefeatConstructionScope &) = delete;
        DefeatConstructionScope &operator=(const DefeatConstructionScope &) = delete;
        DefeatConstructionScope(DefeatConstructionScope &&other) noexcept;
        DefeatConstructionScope &operator=(DefeatConstructionScope &&) = delete;
        void check() const;
        void rethrowFailure() const;

      private:
        friend class CObjectHandler;
        explicit DefeatConstructionScope(std::function<void()> requireCurrent);
        std::shared_ptr<DefeatConstructionState> previous;
        std::shared_ptr<DefeatConstructionState> state;
        bool owned = true;
    };
    DefeatConstructionScope beginDefeatConstruction(std::function<void()> requireCurrent);
    static void checkDefeatConstruction();
    static void rethrowDefeatConstructionFailure();
    static void rememberDefeatConstructionFailure(std::exception_ptr primary) noexcept;
    static void preserveDefeatConstructionCallbackFailure(std::exception_ptr primary);
    static thread_local std::shared_ptr<DefeatConstructionState> defeatConstructionState;
    std::vector<std::string> getDefeatSubTypes(const std::string &claz, const std::function<void()> &requireCurrent);

    struct TileRecipe {
        struct Property {
            std::string key;
            std::function<void(CTile &)> apply;
        };
        std::shared_ptr<const json> config;
        std::vector<Property> properties;
        bool eligible = false;
    };
    void prepareTileRecipe(const std::shared_ptr<const json> &config);
    bool canBatchTile(const std::string &type);
    void refreshTileRecipes();

    void registerConfigDocument(const std::string &path, const std::shared_ptr<const json> &config);

    std::shared_ptr<CGameObject> _createObject(std::shared_ptr<CGame> map, const std::string &type);

    std::shared_ptr<CGameObject> _createObject(std::shared_ptr<CGame> map, const std::string &type,
                                               CSerializationReadContext &context);

    std::shared_ptr<CGameObject> _clone(const std::shared_ptr<CGameObject> &object);

    std::unordered_map<std::string, std::function<std::shared_ptr<CGameObject>()>> constructors;

    // Names whose current constructor was registered by a map script (see beginMapScriptScope).
    std::unordered_set<std::string> mapScopedTypes;

    bool mapScriptScopeActive = false;

    std::unordered_map<std::string, std::shared_ptr<const json>> objectConfig;
    std::atomic_uint64_t navigationConfigRevision{1};
    bool nativeTileFactory = false;
    std::unordered_map<const json *, std::shared_ptr<const TileRecipe>> tileRecipes;
    std::uint64_t tileRecipeRevision = 0;
    TileRecipeDiagnostics tileRecipeDiagnostics;
    std::uint64_t nextRegistrationEpoch = 0;
    std::uint64_t registrationEpoch = 0;
};
