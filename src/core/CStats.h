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
#include "object/CMapObject.h"

#include <compare>
#include <memory>
#include <string>
#include <utility>

struct StatsModifier {
    int strength = 0;
    int agility = 0;
    int stamina = 0;
    int intelligence = 0;
    int armor = 0;
    int block = 0;
    int dmgMin = 0;
    int dmgMax = 0;
    int attack = 0;
    int hit = 0;
    int crit = 0;
    int fireResist = 0;
    int frostResist = 0;
    int normalResist = 0;
    int thunderResist = 0;
    int shadowResist = 0;
    int damage = 0;

    auto operator<=>(const StatsModifier &) const = default;

    StatsModifier &operator+=(const StatsModifier &other);
    StatsModifier &operator-=(const StatsModifier &other);
    StatsModifier operator-() const;

    friend StatsModifier operator+(StatsModifier lhs, const StatsModifier &rhs) { return lhs += rhs; }
    friend StatsModifier operator-(StatsModifier lhs, const StatsModifier &rhs) { return lhs -= rhs; }
};

struct DamageValue {
    int normal = 0;
    int fire = 0;
    int frost = 0;
    int thunder = 0;
    int shadow = 0;

    auto operator<=>(const DamageValue &) const = default;

    DamageValue &operator+=(const DamageValue &other);
    DamageValue &operator-=(const DamageValue &other);
    DamageValue operator-() const;
    DamageValue &scale(double multiplier);
    DamageValue scaled(double multiplier) const;

    friend DamageValue operator+(DamageValue lhs, const DamageValue &rhs) { return lhs += rhs; }
    friend DamageValue operator-(DamageValue lhs, const DamageValue &rhs) { return lhs -= rhs; }
};

class CStats : public CGameObject {

    V_META(CStats, CGameObject, V_PROPERTY(CStats, int, strength, getStrength, setStrength),
           V_PROPERTY(CStats, int, agility, getAgility, setAgility),
           V_PROPERTY(CStats, int, stamina, getStamina, setStamina),
           V_PROPERTY(CStats, int, intelligence, getIntelligence, setIntelligence),
           V_PROPERTY(CStats, int, armor, getArmor, setArmor), V_PROPERTY(CStats, int, block, getBlock, setBlock),
           V_PROPERTY(CStats, int, dmgMin, getDmgMin, setDmgMin), V_PROPERTY(CStats, int, dmgMax, getDmgMax, setDmgMax),
           V_PROPERTY(CStats, int, attack, getAttack, setAttack), V_PROPERTY(CStats, int, hit, getHit, setHit),
           V_PROPERTY(CStats, int, crit, getCrit, setCrit),
           V_PROPERTY(CStats, int, fireResist, getFireResist, setFireResist),
           V_PROPERTY(CStats, int, frostResist, getFrostResist, setFrostResist),
           V_PROPERTY(CStats, int, normalResist, getNormalResist, setNormalResist),
           V_PROPERTY(CStats, int, thunderResist, getThunderResist, setThunderResist),
           V_PROPERTY(CStats, int, shadowResist, getShadowResist, setShadowResist),
           V_PROPERTY(CStats, int, damage, getDamage, setDamage),
           V_PROPERTY(CStats, std::string, mainStat, getMainStat, setMainStat))

    StatsModifier values;

  public:
    CStats() = default;
    CStats(const StatsModifier &initial, std::string statName) : values(initial), mainStat(std::move(statName)) {}

    CStats &operator+=(const CStats &other);
    CStats &operator-=(const CStats &other);

    CStats &apply(const StatsModifier &modifier);
    StatsModifier modifier() const { return values; }

    void addBonus(std::shared_ptr<CStats> stats);

    void removeBonus(std::shared_ptr<CStats> stats);

    std::string getText(int level);

    int getStrength() const { return values.strength; }
    void setStrength(int value) { values.strength = value; }

    int getAgility() const { return values.agility; }
    void setAgility(int value) { values.agility = value; }

    int getStamina() const { return values.stamina; }
    void setStamina(int value) { values.stamina = value; }

    int getIntelligence() const { return values.intelligence; }
    void setIntelligence(int value) { values.intelligence = value; }

    int getArmor() const { return values.armor; }
    void setArmor(int value) { values.armor = value; }

    int getBlock() const { return values.block; }
    void setBlock(int value) { values.block = value; }

    int getDmgMin() const { return values.dmgMin; }
    void setDmgMin(int value) { values.dmgMin = value; }

    int getDmgMax() const { return values.dmgMax; }
    void setDmgMax(int value) { values.dmgMax = value; }

    int getAttack() const { return values.attack; }
    void setAttack(int value) { values.attack = value; }

    int getHit() const { return values.hit; }
    void setHit(int value) { values.hit = value; }

    int getCrit() const { return values.crit; }
    void setCrit(int value) { values.crit = value; }

    int getFireResist() const { return values.fireResist; }
    void setFireResist(int value) { values.fireResist = value; }

    int getFrostResist() const { return values.frostResist; }
    void setFrostResist(int value) { values.frostResist = value; }

    int getNormalResist() const { return values.normalResist; }
    void setNormalResist(int value) { values.normalResist = value; }

    int getThunderResist() const { return values.thunderResist; }
    void setThunderResist(int value) { values.thunderResist = value; }

    int getShadowResist() const { return values.shadowResist; }
    void setShadowResist(int value) { values.shadowResist = value; }

    int getDamage() const { return values.damage; }
    void setDamage(int value) { values.damage = value; }

    std::string getMainStat() const;

    void setMainStat(const std::string &value);

    int getMainValue();

    int getHpMax(int creatureLevel) const;

    int getManaMax();

  private:
    std::string mainStat;
};

class CDamage : public CGameObject {

    V_META(CDamage, CGameObject, V_PROPERTY(CDamage, int, fire, getFire, setFire),
           V_PROPERTY(CDamage, int, thunder, getThunder, setThunder),
           V_PROPERTY(CDamage, int, shadow, getShadow, setShadow), V_PROPERTY(CDamage, int, frost, getFrost, setFrost),
           V_PROPERTY(CDamage, int, normal, getNormal, setNormal))

    DamageValue components;

  public:
    CDamage() = default;

    static int roundedAmount(float amount);

    CDamage &operator+=(const CDamage &other);

    CDamage &apply(const DamageValue &damage);
    DamageValue value() const { return components; }

    int getFire() const { return components.fire; }
    void setFire(int value) { components.fire = value; }

    int getThunder() const { return components.thunder; }
    void setThunder(int value) { components.thunder = value; }

    int getShadow() const { return components.shadow; }
    void setShadow(int value) { components.shadow = value; }

    int getFrost() const { return components.frost; }
    void setFrost(int value) { components.frost = value; }

    int getNormal() const { return components.normal; }
    void setNormal(int value) { components.normal = value; }
};
