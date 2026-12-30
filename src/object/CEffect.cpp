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
#include "CEffect.h"
#include "core/CNativeCombatFacts.h"
#include "CCreature.h"
#include "core/CPythonOverrides.h"

#include <algorithm>

CEffect::CEffect() {}

CEffect::~CEffect() {}

int CEffect::getTimeLeft() { return timeLeft; }

void CEffect::setTimeLeft(int value) { timeLeft = std::clamp(value, 0, std::max(0, timeTotal)); }

int CEffect::getTimeTotal() { return timeTotal; }

std::shared_ptr<CCreature> CEffect::getCaster() { return caster; }

std::shared_ptr<CCreature> CEffect::getVictim() { return victim; }

void CEffect::apply(std::shared_ptr<CCreature> creature) {
    if (timeLeft <= 0) {
        return;
    }
    CNativeCombatScope combatScope(victim ? victim->getGame() : nullptr);
    onEffect();
    timeLeft--;
    combatScope.finish();
}

std::shared_ptr<CStats> CEffect::getBonus() { return bonus; }

void CEffect::setBonus(std::shared_ptr<CStats> value) { bonus = value; }

int CEffect::getDuration() { return duration; }

void CEffect::setDuration(int duration) {
    this->duration = duration;
    timeLeft = timeTotal = duration;
}

void CEffect::onEffect() {
    pybind11::gil_scoped_acquire gil;
    if (auto override = CPythonOverrides::find_override(this, "onEffect"); !override.is_none()) {
        PY_SAFE(override(); return;)
    }
}

void CEffect::hurtVictim(std::shared_ptr<CDamage> damage) {
    if (victim) {
        victim->hurtFromProducer(caster, std::move(damage), ptr<CEffect>());
    }
}

void CEffect::hurtVictim(int damage) {
    auto packet = std::make_shared<CDamage>();
    packet->setNormal(damage);
    hurtVictim(packet);
}

void CEffect::hurtVictim(float damage) { hurtVictim(CDamage::roundedAmount(damage)); }

void CEffect::setCaster(std::shared_ptr<CCreature> value) { caster = value; }

void CEffect::setVictim(std::shared_ptr<CCreature> value) { victim = value; }

void CEffect::setCumulative(bool value) { this->cumulative = value; }

bool CEffect::getCumulative() { return this->cumulative; }
