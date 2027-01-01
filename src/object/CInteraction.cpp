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
#include "CInteraction.h"
#include "core/CNativeCombatFacts.h"
#include "core/CGame.h"
#include "core/CPythonOverrides.h"
#include <algorithm>

CInteraction::CInteraction() {}

CInteraction::~CInteraction() {}

std::string_view CInteraction::getBlockReason(const std::shared_ptr<CCreature> &actor) const {
    if (!actor)
        return "Select a combatant.";
    if (requiresWeapon && !actor->getWeapon())
        return "Equip a weapon in your right hand.";
    if (preventEffectRecast && effect && effectRoutesToCaster(effect) && actor->hasEffectOfType(effect))
        return "That effect is already active.";
    if (!actor->canPayManaCost(manaCost))
        return manaCost < 0 ? "Invalid mana cost." : "Not enough mana.";
    return {};
}

void CInteraction::onAction(std::shared_ptr<CCreature> first, std::shared_ptr<CCreature> second) {
    if (!first) {
        vstd::logger::warning("Skipping interaction without actor:", this->to_string());
        return;
    }
    if (!getBlockReason(first).empty())
        return;
    const int paid_cost = getManaCost();

    vstd::logger::debug(first->to_string(), "used", this->to_string(), "against",
                        second ? second->to_string() : "<no target>");

    CNativeCombatScope combatScope(first->getGame());
    first->takeMana(paid_cost);
    if (offensive) {
        CNativeCombatFacts(first, second).attempt(ptr<CInteraction>());
    }

    this->performAction(first, second);

    if (effect) {
        std::shared_ptr<CEffect> effect = this->effect->clone<CEffect>();
        effect->setCaster(first);
        if (this->configureEffect(effect)) {
            if (effect->getAnimation().empty()) {
                effect->setAnimation(getAnimation());
            }
            if (effect->getLabel().empty()) {
                effect->setLabel(getLabel());
            }
            if (effectRoutesToCaster(effect)) {
                effect->setVictim(first);
                first->addEffect(effect);
            } else if (second) {
                effect->setVictim(second);
                second->addEffect(effect);
            } else {
                vstd::logger::warning("Skipping opponent-target effect without target:", this->to_string());
            }
        }
    }
    if (paid_cost > 0) {
        const int refund = std::clamp(getCommittedManaRefund(first), 0, paid_cost);
        if (refund > 0) {
            first->addMana(refund);
        }
    }
    combatScope.finish();
}

int CInteraction::getCommittedManaRefund(std::shared_ptr<CCreature> caster) {
    pybind11::gil_scoped_acquire gil;
    if (auto override = CPythonOverrides::find_override(this, "getCommittedManaRefund"); !override.is_none()) {
        PY_SAFE_RET_VAL(return override(caster).cast<int>();, 0)
    }
    return 0;
}

int CInteraction::getManaCost() const { return manaCost; }

void CInteraction::setManaCost(int value) { manaCost = value; }

bool CInteraction::getOffensive() const { return offensive; }

void CInteraction::setOffensive(bool value) { offensive = value; }

bool CInteraction::getSelfTarget() const { return selfTarget; }

void CInteraction::setSelfTarget(bool value) { selfTarget = value; }

bool CInteraction::effectRoutesToCaster(const std::shared_ptr<CEffect> &effect) const {
    // An explicit selfTarget always routes the effect to the caster, regardless of
    // tags. Otherwise, preserve the legacy behavior where a Buff-tagged effect is a
    // self-buff (compatibility fallback for configs authored before selfTarget); every
    // other effect routes to the opponent.
    if (selfTarget) {
        return true;
    }
    return effect && effect->hasTag(CTag::Buff);
}

std::shared_ptr<CEffect> CInteraction::getEffect() const { return effect; }

void CInteraction::setEffect(const std::shared_ptr<CEffect> value) { effect = value; }

void CInteraction::performAction(std::shared_ptr<CCreature> first, std::shared_ptr<CCreature> second) {
    pybind11::gil_scoped_acquire gil;
    if (auto override = CPythonOverrides::find_override(this, "performAction"); !override.is_none()) {
        PY_SAFE(override(first, second); return;)
    }
}

bool CInteraction::configureEffect(std::shared_ptr<CEffect> effect) {
    pybind11::gil_scoped_acquire gil;
    if (auto override = CPythonOverrides::find_override(this, "configureEffect"); !override.is_none()) {
        PY_SAFE_RET_VAL(return override(effect).cast<bool>();, true)
    }
    return true;
}
