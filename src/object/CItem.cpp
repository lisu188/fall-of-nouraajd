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
#include "CItem.h"
#include "core/CAsync.h"
#include "core/CGame.h"
#include "core/CMap.h"
#include "core/CPythonOverrides.h"
#include "handler/CEventHandler.h"
CItem::CItem() {}

CItem::~CItem() {}

void CItem::onEnter(std::shared_ptr<CGameEvent> event) {
    auto caused = vstd::cast<CGameEventCaused>(event);
    auto map = getMap();
    if (!caused || !map) {
        return;
    }
    if (std::shared_ptr<CCreature> visitor = vstd::cast<CCreature>(caused->getCause())) {
        // ensure the item added to the inventory shares the same control block
        // as the one stored inside the map
        auto item = vstd::cast<CItem>(map->getObjectByName(getName()));
        if (!item) {
            return;
        }
        visitor->addItem(item);
        map->removeObject(item);
    }
}

void CItem::onLeave(std::shared_ptr<CGameEvent>) {}

vstd::task<void> CItem::onEnterAsync(std::shared_ptr<CGameEvent> event) {
    return [](std::shared_ptr<CItem> self, std::shared_ptr<CGameEvent> event) -> vstd::task<void> {
        auto loop = vstd::event_loop<>::instance();
        if (!loop->isMainThread()) {
            co_await vstd::post(loop);
        }
        if (Py_IsInitialized()) {
            pybind11::gil_scoped_acquire acquire;
            auto override = CPythonOverrides::find_override(self.get(), "onEnter");
            if (override.is_none()) {
                override = pybind11::get_override(self.get(), "onEnter");
            }
            if (override && !override.is_none()) {
                PY_SAFE(override(event);)
                co_return;
            }
        }
        auto caused = vstd::cast<CGameEventCaused>(event);
        auto map = self->getMap();
        auto visitor = caused ? vstd::cast<CCreature>(caused->getCause()) : nullptr;
        if (!map || !visitor) {
            co_return;
        }
        auto item = vstd::cast<CItem>(map->getObjectByName(self->getName()));
        if (!item) {
            co_return;
        }
        visitor->addItem(item);
        co_await map->removeObjectAsync(std::move(item));
    }(this->ptr<CItem>(), std::move(event));
}

void CItem::onEquip(std::shared_ptr<CGameEvent> event) {
    vstd::logger::debug(vstd::cast<CGameEventCaused>(event)->getCause()->getType(), "equipped", getType(), "\n");
}

void CItem::onUnequip(std::shared_ptr<CGameEvent> event) {
    vstd::logger::debug(vstd::cast<CGameEventCaused>(event)->getCause()->getType(), "unequipped", getType(), "\n");
}

void CItem::onUse(std::shared_ptr<CGameEvent> event) {
    pybind11::gil_scoped_acquire gil;
    if (auto override = CPythonOverrides::find_override(this, "onUse"); !override.is_none()) {
        PY_SAFE(override(event); return;)
    }
}

bool CItem::isQuestEquipmentLocked() { return hasTag(CTag::Quest) && !getBoolProperty("plugin_questEquippable"); }

int CItem::getPower() const { return power; }

void CItem::setPower(int value) { power = value; }

std::set<std::string> CItem::getCoveredSlots() const { return coveredSlots; }

void CItem::setCoveredSlots(std::set<std::string> value) { coveredSlots = std::move(value); }

CArmor::CArmor() {}

std::shared_ptr<CInteraction> CItem::getInteraction() { return interaction; }

void CItem::setInteraction(std::shared_ptr<CInteraction> interaction) {
    this->interaction = interaction;
    if (interaction) {
        interaction->setManaCost(0);
    }
}

CBelt::CBelt() {}

CBoots::CBoots() {}

CGloves::CGloves() {}

CPants::CPants() {}

CShield::CShield() {}

CHelmet::CHelmet() {}

CSmallWeapon::CSmallWeapon() {}

CWeapon::CWeapon() : CItem() {}

std::shared_ptr<CStats> CItem::getBonus() { return bonus; }

void CItem::setBonus(std::shared_ptr<CStats> stats) { bonus = stats; }

bool CItem::isDisposable() {
    pybind11::gil_scoped_acquire gil;
    if (auto override = CPythonOverrides::find_override(this, "isDisposable"); !override.is_none()) {
        PY_SAFE_RET_VAL(return override().cast<bool>();, false)
    }
    return false;
}

CPotion::CPotion() {}

bool CPotion::isDisposable() { return true; }

CScroll::CScroll() {}

std::string CScroll::getText() const { return text; }

void CScroll::setText(const std::string &value) { text = value; }

void CScroll::onUse(std::shared_ptr<CGameEvent>) { getMap()->getGame()->getGuiHandler()->showMessageLater(text); }
