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
#include "core/CStats.h"

#include <algorithm>
#include <cmath>
#include <limits>
#include <sstream>

namespace {
int resourceMaximum(int stat, int minimum) {
    constexpr int perPoint = 7;
    if (stat <= 0)
        return minimum;
    if (stat > std::numeric_limits<int>::max() / perPoint)
        return std::numeric_limits<int>::max();
    return stat * perPoint;
}
} // namespace

StatsModifier &StatsModifier::operator+=(const StatsModifier &other) {
    strength += other.strength;
    agility += other.agility;
    stamina += other.stamina;
    intelligence += other.intelligence;
    armor += other.armor;
    block += other.block;
    dmgMin += other.dmgMin;
    dmgMax += other.dmgMax;
    attack += other.attack;
    hit += other.hit;
    crit += other.crit;
    fireResist += other.fireResist;
    frostResist += other.frostResist;
    normalResist += other.normalResist;
    thunderResist += other.thunderResist;
    shadowResist += other.shadowResist;
    damage += other.damage;
    return *this;
}

StatsModifier &StatsModifier::operator-=(const StatsModifier &other) { return *this += -other; }

StatsModifier StatsModifier::operator-() const {
    return {
        .strength = -strength,
        .agility = -agility,
        .stamina = -stamina,
        .intelligence = -intelligence,
        .armor = -armor,
        .block = -block,
        .dmgMin = -dmgMin,
        .dmgMax = -dmgMax,
        .attack = -attack,
        .hit = -hit,
        .crit = -crit,
        .fireResist = -fireResist,
        .frostResist = -frostResist,
        .normalResist = -normalResist,
        .thunderResist = -thunderResist,
        .shadowResist = -shadowResist,
        .damage = -damage,
    };
}

DamageValue &DamageValue::operator+=(const DamageValue &other) {
    normal += other.normal;
    fire += other.fire;
    frost += other.frost;
    thunder += other.thunder;
    shadow += other.shadow;
    return *this;
}

DamageValue &DamageValue::operator-=(const DamageValue &other) { return *this += -other; }

DamageValue DamageValue::operator-() const {
    return {
        .normal = -normal,
        .fire = -fire,
        .frost = -frost,
        .thunder = -thunder,
        .shadow = -shadow,
    };
}

DamageValue &DamageValue::scale(double multiplier) {
    normal = static_cast<int>(std::lround(normal * multiplier));
    fire = static_cast<int>(std::lround(fire * multiplier));
    frost = static_cast<int>(std::lround(frost * multiplier));
    thunder = static_cast<int>(std::lround(thunder * multiplier));
    shadow = static_cast<int>(std::lround(shadow * multiplier));
    return *this;
}

DamageValue DamageValue::scaled(double multiplier) const {
    auto result = *this;
    return result.scale(multiplier);
}

std::string CStats::getMainStat() const { return mainStat; }

void CStats::setMainStat(const std::string &value) { mainStat = value; }

int CStats::getMainValue() { return this->getNumericProperty(mainStat); }

int CStats::getHpMax(int creatureLevel) const {
    // A level-zero template can have no HP. Equipment penalties must not kill a leveled creature.
    return resourceMaximum(getStamina(), creatureLevel > 0 ? 1 : 0);
}

int CStats::getManaMax() { return resourceMaximum(getMainValue(), 0); }

CStats &CStats::apply(const StatsModifier &value) {
    incProperty("strength", value.strength);
    incProperty("agility", value.agility);
    incProperty("stamina", value.stamina);
    incProperty("intelligence", value.intelligence);
    incProperty("armor", value.armor);
    incProperty("block", value.block);
    incProperty("dmgMin", value.dmgMin);
    incProperty("dmgMax", value.dmgMax);
    incProperty("attack", value.attack);
    incProperty("hit", value.hit);
    incProperty("crit", value.crit);
    incProperty("fireResist", value.fireResist);
    incProperty("frostResist", value.frostResist);
    incProperty("normalResist", value.normalResist);
    incProperty("thunderResist", value.thunderResist);
    incProperty("shadowResist", value.shadowResist);
    incProperty("damage", value.damage);
    return *this;
}

CStats &CStats::operator+=(const CStats &other) { return apply(other.modifier()); }

CStats &CStats::operator-=(const CStats &other) { return apply(-other.modifier()); }

void CStats::addBonus(std::shared_ptr<CStats> stats) { *this += *stats; }

void CStats::removeBonus(std::shared_ptr<CStats> stats) { *this -= *stats; }

std::string CStats::getText(int level) {
    std::ostringstream stream;
    stream << "Level: " << level << "\n";
    stream << "Strength: " << values.strength << "\n";
    stream << "Agility: " << values.agility << "\n";
    stream << "Intelligence: " << values.intelligence << "\n";
    stream << "Stamina: " << values.stamina << "\n";
    stream << "Damage: " << values.dmgMin + values.damage << "-" << values.dmgMax + values.damage << "\n";
    stream << "Hit: " << values.hit + values.attack << "%" << "\n";
    stream << "Crit: " << values.crit << "%" << "\n";
    stream << "Armor: " << std::min(95, values.armor) << "%" << "\n";
    stream << "Block: " << values.block << "%" << "\n";
    return stream.str();
}

int CDamage::roundedAmount(float amount) {
    if (!(amount > 0)) {
        return 0;
    }
    const double rounded = std::round(static_cast<double>(amount));
    return static_cast<int>(std::min(rounded, static_cast<double>(std::numeric_limits<int>::max())));
}

CDamage &CDamage::apply(const DamageValue &value) {
    incProperty("normal", value.normal);
    incProperty("fire", value.fire);
    incProperty("frost", value.frost);
    incProperty("thunder", value.thunder);
    incProperty("shadow", value.shadow);
    return *this;
}

CDamage &CDamage::operator+=(const CDamage &other) { return apply(other.value()); }
