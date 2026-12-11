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

#include "core/CGlobal.h"
#include "core/CUtil.h"
#include "object/CObject.h"

class CMap;

class CTrigger;

class CGameObject;

class CGameEvent : public CGameObject {
    V_META(CGameEvent, CGameObject, vstd::meta::empty())
  public:
    class CType {
      public:
        static const std::string onEnter;
        static const std::string onCombatAttempt;
        static const std::string onCombatRoll;
        static const std::string onCombatPacket;
        static const std::string onTurn;
        static const std::string onCreate;
        static const std::string onDestroy;
        static const std::string onLeave;
        static const std::string onUse;
        static const std::string onEquip;
        static const std::string onUnequip;
        static const std::string inventoryChanged;
        static const std::string equippedChanged;
    };

    CGameEvent();

    CGameEvent(std::string type);

    std::string getType() const;

  private:
    const std::string type;
};

class CGameEventCaused : public CGameEvent {
    V_META(CGameEventCaused, CGameEvent, vstd::meta::empty())
  public:
    CGameEventCaused();

    CGameEventCaused(std::string type, std::shared_ptr<CGameObject> cause);

    std::shared_ptr<CGameObject> getCause() const;

  private:
    std::shared_ptr<CGameObject> cause;
};

class CEventHandler : public CGameObject {
    typedef std::unordered_multimap<std::pair<std::string, std::string>, std::shared_ptr<CTrigger>, vstd::pair_hash>
        TriggerMap;

  public:
    void gameEvent(std::shared_ptr<CMapObject> mapObject, std::shared_ptr<CGameEvent> event) const;

    bool combatEvent(std::shared_ptr<CMapObject> object, const std::string &kind,
                     const std::function<std::shared_ptr<CGameEvent>()> &makeEvent,
                     const std::function<bool()> &current) const;

    vstd::task<void> gameEventAsync(std::shared_ptr<CMapObject> mapObject, std::shared_ptr<CGameEvent> event,
                                    std::shared_ptr<vstd::move_only_function<void()>> commit = {},
                                    std::shared_ptr<vstd::move_only_function<void()>> prepareCommit = {});

    static vstd::task<void> tileStepAsync(std::shared_ptr<CTile> tile, std::shared_ptr<CCreature> creature);

    void registerTrigger(std::shared_ptr<CTrigger> trigger);

    std::set<std::shared_ptr<CTrigger>> getTriggers();

  private:
    TriggerMap triggers;
};
