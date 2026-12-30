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

#include <memory>
#include <cstdint>
#include <atomic>
#include <functional>
#include <optional>
#include <string>

#include "core/CUtil.h"

class CGame;
class CGameContext;
class CMap;
class CMapObject;
class CSevenSunsDialogue;
class CSevenSunsMerchantDialogue;
class CSevenSunsMerchantStock;

// Opt-in description of a single map transition. The legacy CGame::changeMap(std::string) path is
// equivalent to a request with only targetMap set: the destination is reloaded from content, the
// source map is not retained, the player lands at the destination entry, and the turn carries over.
// The remaining fields opt into persistent map sessions backed by CMapSessionStore without changing
// behavior for existing map scripts.
struct CMapTransitionRequest {
    // Destination map name (a map directory under res/maps).
    std::string targetMap;
    // Explicit player placement on the destination map. When unset, a reused retained session
    // restores the coordinate where that session was left; otherwise the destination map entry is used.
    std::optional<Coords> targetCoords;
    // Reuse an already-loaded destination session from CMapSessionStore instead of reloading it
    // from content. Falls back to a fresh load when no matching session is stored.
    bool reuseLoadedMap = false;
    // Retain the source map in CMapSessionStore when leaving it, including the player's departure
    // coordinate so a later reuse does not replay entry-only initialization.
    bool retainSourceMap = false;
    // Optional session anchor: a retained source session is stored under this instance id, and a
    // reuseLoadedMap lookup prefers this instance id before falling back to the default session.
    std::string returnAnchor;
    // Copy the source map turn onto the destination (legacy behavior). Persistent sessions can keep
    // their own turn counter by disabling this.
    bool carryTurn = true;
    // Transaction hooks for callers that must prepare the carried player before destination
    // entry events. This synchronous commit runs after any awaitable preparation and directly
    // before the map swap. Loading/rejection never calls it; completion reports every exit.
    std::function<void()> beforePlayerEntry;
    std::function<void(bool)> onFinished;

    // Independent instance keys opt out of the shared anchor. An explicit target is an exact lookup,
    // including "" for the default instance. A miss loads a fresh copy instead of reusing a different one.
    std::optional<std::string> sourceInstanceId;
    std::optional<std::string> targetInstanceId;
};

namespace scene_detail {
class CTransitionCompletion {
  public:
    explicit CTransitionCompletion(std::function<void(bool)> callback);
    ~CTransitionCompletion();
    void finish(bool success) noexcept;

  private:
    std::atomic_bool settled = false;
    std::function<void(bool)> callback;
};
} // namespace scene_detail

class CSceneManager : public std::enable_shared_from_this<CSceneManager> {
    friend class CGameContext;
    friend class CSevenSunsDialogue;
    friend class CSevenSunsMerchantDialogue;
    friend class CSevenSunsMerchantStock;

  public:
    enum class TransitionState { Idle, TransitionPending, Transitioning };

    using MapTransitionRequest = CMapTransitionRequest;

    bool requestMapChange(const std::shared_ptr<CGame> &game, std::string mapName);

    bool requestMapChange(const std::shared_ptr<CGame> &game, CMapTransitionRequest request);

    bool requestMapChange(const std::shared_ptr<CGame> &game, CMapTransitionRequest request,
                          vstd::move_only_function<vstd::task<void>()> beforeEntryAsync);

    bool isTransitionPending() const;

    TransitionState getTransitionState() const;

    std::string getTransitionStateName() const;

    std::string getPendingMapName() const;

  private:
    static vstd::task<void> runTransitionAsync(std::shared_ptr<CSceneManager> manager, std::weak_ptr<CGame> game,
                                               std::weak_ptr<CGameContext> context, std::weak_ptr<CMap> expectedMap,
                                               bool hadExpectedMap, std::uint64_t generation,
                                               CMapTransitionRequest request,
                                               vstd::move_only_function<vstd::task<void>()> beforeEntryAsync,
                                               std::shared_ptr<scene_detail::CTransitionCompletion> completion);

    vstd::task<void> performMapChangeAsync(std::weak_ptr<CGame> game, std::uint64_t generation,
                                           CMapTransitionRequest request,
                                           vstd::move_only_function<vstd::task<void>()> beforeEntryAsync,
                                           std::shared_ptr<scene_detail::CTransitionCompletion> completion);

    void resetTransition();

    void retireObjectWithoutEvents(const std::shared_ptr<CGame> &game, const std::shared_ptr<CMap> &map,
                                   const std::shared_ptr<CMapObject> &object,
                                   const std::function<void()> &requireCurrent);
    bool containsSceneRetiredObject(const std::shared_ptr<CMap> &map, const std::shared_ptr<CMapObject> &object) const;
    bool isSceneObjectRetired(const std::shared_ptr<CMap> &map, const std::shared_ptr<CMapObject> &object) const;

    void retainStagedObjectLifetime(const std::shared_ptr<CGame> &game, const std::shared_ptr<CMap> &map,
                                    const std::shared_ptr<CMapObject> &candidate,
                                    const std::function<void()> &requireCurrent);
    void replaceObjectWithoutEvents(const std::shared_ptr<CGame> &game, const std::shared_ptr<CMap> &map,
                                    const std::shared_ptr<CMapObject> &oldObject,
                                    const std::shared_ptr<CMapObject> &newObject,
                                    const std::function<void()> &requireCurrent);
    std::uint64_t sceneRegionRevision(const std::shared_ptr<CMap> &map) const;
    bool isSceneObjectUnowned(const std::shared_ptr<CMapObject> &object) const;

    TransitionState transitionState = TransitionState::Idle;
    std::string pendingMapName;
    std::uint64_t pendingGeneration = 0;
};
