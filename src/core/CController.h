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

#include <cstddef>
#include <cstdint>
#include <memory_resource>
#include <optional>
#include <stop_token>
#include <unordered_map>
#include <vector>

#include "core/CPathFinder.h"
#include "core/CTags.h"
#include "object/CObject.h"

class CGameFightPanel;
class CGame;
class CGameContext;
class CMap;
class CMapObject;
class CNavigationBudget;
struct CNavigationSearchResult;

class CController : public CGameObject {
    V_META(CController, CGameObject, vstd::meta::empty())
  public:
    virtual vstd::task<Coords> controlAsync(std::shared_ptr<CCreature> c);

    virtual void onStepCommitted(std::shared_ptr<CCreature> creature, const Coords &coords);

    virtual void interrupt(std::shared_ptr<CCreature> creature);

    virtual void onTurnEnded(std::shared_ptr<CCreature> creature);
};

class CPlayerController : public CController {
    V_META(CPlayerController, CController,
           V_PROPERTY(CPlayerController, bool, movementSuspended, getMovementSuspended, setMovementSuspended))

  public:
    bool getMovementSuspended() const;

    void setMovementSuspended(bool value);

    void setTarget(std::shared_ptr<CPlayer> player, Coords target);

    vstd::task<bool> setTargetAsync(std::shared_ptr<CPlayer> player, Coords target, std::stop_token stop = {});

    vstd::task<Coords> controlAsync(std::shared_ptr<CCreature> c) override;

    std::pair<bool, Coords::Direction> isOnPath(std::shared_ptr<CPlayer> player, Coords coords);

    bool isCompleted(std::shared_ptr<CPlayer> player);

    void onStepCommitted(std::shared_ptr<CCreature> creature, const Coords &coords) override;

    void interrupt(std::shared_ptr<CCreature> creature) override;

    void onTurnEnded(std::shared_ptr<CCreature> creature) override;

    std::uint64_t getRequestSerial() const;
    std::uint64_t getOverlayLookupCount() const;

  private:
    struct PlayerRoute;
    bool movementSuspended = false;
    std::optional<Coords> target;
    std::shared_ptr<PlayerRoute> route;
    std::size_t currentStep = 0;
    std::uint64_t requestSerial = 0;
    std::uint64_t overlayLookupCount = 0;
    std::optional<std::stop_source> pendingSearch;

    CNavigationSearchResult calculatePath(std::shared_ptr<CPlayer> ptr);

    void installPath(std::shared_ptr<CPlayer> player, Coords target, CNavigationSearchResult result);

    void clearPath();

    bool hasCurrentRoute(std::shared_ptr<CPlayer> player);

    bool hasPendingPath(std::shared_ptr<CPlayer> player);

    bool canContinue(std::shared_ptr<CPlayer> player);
};

class CFightController : public CGameObject {
    V_META(CFightController, CGameObject, vstd::meta::empty())
  public:
    virtual bool control(std::shared_ptr<CCreature> me, std::shared_ptr<CCreature> opponent);

    virtual vstd::task<bool> controlAsync(std::shared_ptr<CCreature> me, std::shared_ptr<CCreature> opponent);

    virtual void start(std::shared_ptr<CCreature> me, std::shared_ptr<CCreature> opponent);

    virtual void end(std::shared_ptr<CCreature> me, std::shared_ptr<CCreature> opponent);

    virtual bool isCancelled(std::shared_ptr<CCreature> me, std::shared_ptr<CCreature> opponent);

    virtual void setOpponents(std::shared_ptr<CCreature> me, const std::vector<std::shared_ptr<CCreature>> &opponents);

    virtual std::shared_ptr<CCreature> selectOpponent(std::shared_ptr<CCreature> me,
                                                      const std::vector<std::shared_ptr<CCreature>> &opponents,
                                                      std::shared_ptr<CCreature> opponent);
};

class CMonsterFightController : public CFightController {
    V_META(CMonsterFightController, CFightController, vstd::meta::empty())
  public:
    bool control(std::shared_ptr<CCreature> me, std::shared_ptr<CCreature> opponent) override;

    vstd::task<bool> controlAsync(std::shared_ptr<CCreature> me, std::shared_ptr<CCreature> opponent) override;

  private:
    std::shared_ptr<CInteraction> selectInteraction(std::shared_ptr<CCreature> me, std::shared_ptr<CCreature> opponent);

    std::shared_ptr<CItem> getLeastPowerfulItemWithTag(std::shared_ptr<CCreature> cr, CTag tag);
};

class CPlayerFightController : public CFightController {
    V_META(CPlayerFightController, CFightController, vstd::meta::empty())
  public:
    bool control(std::shared_ptr<CCreature> me, std::shared_ptr<CCreature> opponent) override;

    vstd::task<bool> controlAsync(std::shared_ptr<CCreature> me, std::shared_ptr<CCreature> opponent) override;

    void start(std::shared_ptr<CCreature> me, std::shared_ptr<CCreature> opponent) override;

    void end(std::shared_ptr<CCreature> me, std::shared_ptr<CCreature> opponent) override;

    bool isCancelled(std::shared_ptr<CCreature> me, std::shared_ptr<CCreature> opponent) override;

    void setOpponents(std::shared_ptr<CCreature> me, const std::vector<std::shared_ptr<CCreature>> &opponents) override;

    std::shared_ptr<CCreature> selectOpponent(std::shared_ptr<CCreature> me,
                                              const std::vector<std::shared_ptr<CCreature>> &opponents,
                                              std::shared_ptr<CCreature> opponent) override;

    std::shared_ptr<CCreature> getConfirmedOpponent() const { return confirmedOpponent.lock(); }

  private:
    std::weak_ptr<CCreature> confirmedOpponent;
    std::shared_ptr<CGameFightPanel> fightPanel;
    std::weak_ptr<CMap> encounterMap;
    std::weak_ptr<CCreature> controlledCreature;
    std::uint64_t encounterGeneration = 0;
    std::uint64_t encounterBinding = 0;
    bool hasEncounterGeneration = false;
    bool cancelled = false;

    bool hasCancelledContext(std::shared_ptr<CCreature> me);
};

// should accept script
class CTargetController : public CController {
    V_META(CTargetController, CController, V_PROPERTY(CTargetController, std::string, target, getTarget, setTarget))
  public:
    struct NativeRequest {
        std::shared_ptr<CCreature> creature;
        std::shared_ptr<CTargetController> controller;
        Coords origin;
        Coords step;
        std::size_t outputIndex = 0;
    };

    struct NativeBatch {
        NativeBatch(std::shared_ptr<CNavigationBudget> budget, std::shared_ptr<CMap> map,
                    std::shared_ptr<CMapObject> target);
        bool isCurrent() const;

        std::shared_ptr<CNavigationBudget> allocationBudget;
        std::shared_ptr<CMap> map;
        std::shared_ptr<CMapObject> target;
        std::string targetName;
        std::pmr::vector<NativeRequest> requests;
        std::weak_ptr<CGame> game;
        std::weak_ptr<CGameContext> context;
        Coords goal;
        std::uint64_t routingEpoch = 0;
        std::uint64_t generation = 0;
        std::uint64_t bindingEpoch = 0;
        std::int64_t turn = 0;
        bool hadGame = false;
        bool completed = false;
    };

    CTargetController();

    vstd::task<Coords> controlAsync(std::shared_ptr<CCreature> creature) override;

    static vstd::task<void> controlNativeBatchAsync(std::shared_ptr<NativeBatch> batch);

    static vstd::task<Coords> nativeBatchStepAsync(std::shared_ptr<NativeBatch> batch, std::size_t index,
                                                   vstd::task_handle<void> completion);

    std::string getTarget();

    void setTarget(std::string);

  private:
    std::string target;
};

class CRandomController : public CController {
    V_META(CRandomController, CController, vstd::meta::empty())
  public:
    vstd::task<Coords> controlAsync(std::shared_ptr<CCreature> creature) override;
};

class CNpcRandomController : public CController {
    V_META(CNpcRandomController, CController, vstd::meta::empty())
  public:
    vstd::task<Coords> controlAsync(std::shared_ptr<CCreature> creature) override;

    void onStepCommitted(std::shared_ptr<CCreature> creature, const Coords &coords) override;

    void interrupt(std::shared_ptr<CCreature> creature) override;

  private:
    struct NpcRoute;
    std::shared_ptr<NpcRoute> route;
    std::size_t currentStep = 0;
    std::uint64_t requestSerial = 0;
    std::optional<std::stop_source> pendingSearch;
};

class CGroundController : public CController {
    V_META(CGroundController, CController,
           V_PROPERTY(CGroundController, std::string, tileType, getTileType, setTileType))
  public:
    vstd::task<Coords> controlAsync(std::shared_ptr<CCreature> creature) override;

    std::string getTileType();

    void setTileType(std::string type);

  private:
    std::string _tileType;
};

class CRangeController : public CController {
    V_META(CRangeController, CController, V_PROPERTY(CRangeController, std::string, target, getTarget, setTarget),
           V_PROPERTY(CRangeController, int, distance, getDistance, setDistance))

  public:
    CRangeController();

    vstd::task<Coords> controlAsync(std::shared_ptr<CCreature> creature) override;

    std::string getTarget();

    void setTarget(std::string target);

    int getDistance();

    void setDistance(int distance);

  private:
    int distance = 15;
    std::string target;
};

namespace performance_guard {
struct InteractionSelectionWork {
    std::size_t targetSnapshots = 0;
    std::size_t targetEffectEntries = 0;
    std::size_t weakeningEvaluations = 0;
    std::size_t admissionLookups = 0;
};
void resetInteractionSelectionProbe();
InteractionSelectionWork interactionSelectionProbeCounts();
void disableInteractionSelectionProbe();
std::size_t targetFlowCacheSize();
void clearTargetFlowCache();
void resetHealingItemSelectionProbe();
std::size_t healingItemSelectionProbeCount();
void disableHealingItemSelectionProbe();
} // namespace performance_guard
