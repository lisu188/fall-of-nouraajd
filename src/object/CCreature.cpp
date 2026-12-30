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
#include "core/CAsync.h"
#include "core/CScopeExit.h"
#include "CCreature.h"
#include "core/CNativeCombatFacts.h"
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <limits>
#include <optional>
#include <stdexcept>
#include <tuple>
#include <vector>

#include "object/CCreatureClass.h"
#include "object/CCreatureClassTrack.h"
#include "object/CCreatureRace.h"
#include "object/CCreatureTemplate.h"

#include "core/CController.h"
#include "core/CGame.h"
#include "core/CGameContext.h"
#include "core/CJsonUtil.h"
#include "core/CMap.h"
#include "core/CPlaytestTrace.h"
#include "core/CSlotConfig.h"

#include <utility>

namespace {
thread_local std::optional<std::size_t> statCompositionReads;

// The last attainable threshold satisfies (level - 1) * level * xpStep <= INT_MAX.
constexpr int xpStep = 500;
constexpr int maxXp = std::numeric_limits<int>::max();
constexpr int lastXpLevel = [] {
    int current = 1;
    while (current <= maxXp / xpStep / (current + 1)) {
        ++current;
    }
    return current;
}();

int boundedCreatureValue(std::int64_t value) {
    return static_cast<int>(std::clamp<std::int64_t>(value, std::numeric_limits<int>::min(), maxXp));
}

// A nonempty track list replaces the single class, even if a track has no class yet.
// Keep one ordering for both the base and the growth pass of a stat read.
struct ClassSources {
    const std::shared_ptr<CCreatureClass> &single;
    int level;
    std::vector<std::shared_ptr<CCreatureClassTrack>> tracks;

    void forEach(const auto &visit) const {
        if (tracks.empty() && single) {
            visit(*single, level);
        }
        for (const auto &track : tracks) {
            if (auto trackClass = track->getCreatureClass()) {
                visit(*trackClass, track->getLevel());
            }
        }
    }
};

std::string actionKey(CInteraction &action) {
    auto typeId = action.getTypeId();
    return typeId.empty() ? "N:" + action.getName() : "T:" + typeId;
}

int actionUnlockLevel(const std::string &key) {
    try {
        return std::stoi(key);
    } catch (const std::logic_error &) {
        // Legacy nonnumeric and out-of-range keys unlock at level zero.
        return 0;
    }
}

std::string archetypeId(CGameObject &object) {
    auto typeId = object.getTypeId();
    return typeId.empty() ? object.getName() : typeId;
}

std::string archetypeLabel(CCreature &creature) {
    auto label = creature.getLabel();
    return label.empty() ? archetypeId(creature) : label;
}

} // namespace

bool visitablePredicate(std::shared_ptr<CMapObject> object) { return vstd::cast<CVisitable>(object).operator bool(); };

void CCreature::setActions(std::set<std::shared_ptr<CInteraction>> value) {
    actions.clear();
    for (const auto &action : value) {
        addAction(action);
    }
}

std::set<std::shared_ptr<CInteraction>> CCreature::getActions() { return actions; }

int CCreature::getExp() { return exp; }

void CCreature::setExp(int exp) {
    this->exp = exp;
    this->addExp(0);
}

CCreature::CCreature() {}

CCreature::~CCreature() {
    if (auto context = effectOwnerContext.lock()) {
        context->untrackEffectOwner(this);
    }
}

void CCreature::setGame(std::shared_ptr<CGame> game) {
    std::lock_guard lock(effectOwnershipMutex);
    updateEffectOwnerContext(game);
    CGameObject::setGame(std::move(game));
}

void CCreature::updateEffectOwnerContext(const std::shared_ptr<CGame> &game) {
    // Detached effects keep their last context responsible for breaking ownership cycles.
    if (!game && !effects.empty()) {
        return;
    }
    auto previous = effectOwnerContext.lock();
    auto context = game && !effects.empty() ? game->getContext() : nullptr;
    if (context) {
        if (!context->trackEffectOwner(this->ptr<CCreature>())) {
            throw std::runtime_error("Cannot attach creature effects after CGameContext shutdown.");
        }
        effectOwnerContext = context;
        effectOwnerIdentity = context->effectOwnerIdentity;
    } else {
        effectOwnerContext.reset();
        effectOwnerIdentity.reset();
    }
    if (previous && previous != context) {
        previous->untrackEffectOwner(this);
    }
}

void CCreature::addExpScaled(int scale) {
    constexpr int digits = std::numeric_limits<int>::digits;
    const auto gap = std::clamp<std::int64_t>(std::int64_t{scale} - level, -digits, digits);
    const double award = std::ldexp(250.0, static_cast<int>(gap));
    addExp(static_cast<int>(std::min<double>(award, maxXp)));
}

void CCreature::addExp(int exp) {
    if (!isAlive()) {
        return;
    }
    const int before = this->exp;
    this->exp = boundedCreatureValue(std::int64_t{before} + exp);
    // A saturated next-level threshold is a sentinel, never an unlock.
    while (level >= 0 && level < lastXpLevel && this->exp >= getExpForNextLevel()) {
        this->levelUp();
    }
    if (CPlaytestTrace::enabled() && this->exp != before) {
        json fields = {
            {"actor", CPlaytestTrace::objectRef(this->ptr<CCreature>())},
            {"after", this->exp},
            {"before", before},
            {"delta", std::int64_t{this->exp} - before},
        };
        CPlaytestTrace::addMapContext(fields, getMap());
        CPlaytestTrace::record("experience_changed", fields);
    }
}

int CCreature::getExpForNextLevel() { return level >= lastXpLevel ? maxXp : getExpForLevel(level + 1); }

std::shared_ptr<CInteraction> CCreature::getLevelAction() {
    std::string levelString = std::to_string(level);
    if (vstd::ctn(levelling, levelString)) {
        return getGame()->getObjectHandler()->clone<CInteraction>(levelling[levelString]);
    } else {
        return nullptr;
    }
}

std::shared_ptr<CStats> CCreature::getLevelStats() { return levelStats; }

void CCreature::setLevelStats(std::shared_ptr<CStats> _value) { levelStats = _value; }

void CCreature::addItem(std::shared_ptr<CItem> item) {
    std::set<std::shared_ptr<CItem>> list;
    list.insert(item);
    addItems(list);
}

bool CCreature::canReleaseItem(const std::shared_ptr<CItem> &item) const { return item != nullptr; }

void CCreature::removeItem(std::shared_ptr<CItem> item, bool quest) {
    if (!item || (!quest && !canReleaseItem(item))) {
        return;
    }
    auto itemIt = std::find_if(items.begin(), items.end(),
                               [item](const auto &candidate) { return CGameObject::sameInstance(candidate, item); });
    if (itemIt != items.end()) {
        items.erase(itemIt);
        if (CPlaytestTrace::enabled()) {
            json fields = {
                {"item", CPlaytestTrace::objectRef(item)},
                {"owner", CPlaytestTrace::objectRef(this->ptr<CCreature>())},
                {"questRemoval", quest},
            };
            CPlaytestTrace::addMapContext(fields, getMap());
            CPlaytestTrace::record("inventory_removed", fields);
        }
        recordDirectPropertyChanged("items");
        signal("inventoryChanged");
    }
}

void CCreature::removeItem(std::function<bool(std::shared_ptr<CItem>)> item_pred, bool quest) {
    for (auto item : items) {
        if (item_pred(item)) {
            removeItem(item, quest);
            break;
        }
    }
}

std::set<std::shared_ptr<CItem>> CCreature::getInInventory() { return items; }

std::set<std::shared_ptr<CInteraction>> CCreature::getInteractions() { return getEffectiveInteractions(); }

std::set<std::shared_ptr<CInteraction>> CCreature::getEffectiveInteractions() {
    // Merge least to most specific. Later definitions replace earlier actions with the same key.
    CInteractionMap byKey;
    auto mergeActions = [&](const auto &source) {
        for (const auto &action : source) {
            if (action) {
                byKey[actionKey(*action)] = action;
            }
        }
    };
    auto mergeUnlocks = [&](const CInteractionMap &source, int gateLevel) {
        for (const auto &[key, action] : source) {
            if (action && actionUnlockLevel(key) <= gateLevel) {
                byKey[actionKey(*action)] = action;
            }
        }
    };

    if (race) {
        mergeActions(race->getActions());
    }
    const ClassSources classes{creatureClass, level, getOrderedClassTracks()};
    classes.forEach([&](CCreatureClass &source, int classLevel) {
        mergeActions(source.getActions());
        mergeUnlocks(source.getLevelling(), classLevel);
    });
    for (const auto &overlay : getOrderedTemplates()) {
        mergeActions(overlay->getActions());
    }
    mergeUnlocks(levelling, level);
    mergeActions(actions);

    std::set<std::shared_ptr<CInteraction>> effective;
    for (const auto &[key, action] : byKey) {
        effective.insert(action);
    }
    return effective;
}

CItemMap CCreature::getEquipped() { return equipped; }

void CCreature::setEquipped(CItemMap value) {
    const bool changed = equipped != value;
    equipped = std::move(value);
    recordDirectPropertyChanged("equipped");
    if (changed) {
        signal("equippedChanged");
    }
}

void CCreature::addItems(std::set<std::shared_ptr<CItem>> items) {
    for (std::shared_ptr<CItem> it : items) {
        if (!it) {
            vstd::logger::warning("Skipping null item while adding inventory to", to_string());
            continue;
        }
        this->items.insert(it);
        if (CPlaytestTrace::enabled()) {
            json fields = {
                {"item", CPlaytestTrace::objectRef(it)},
                {"owner", CPlaytestTrace::objectRef(this->ptr<CCreature>())},
            };
            CPlaytestTrace::addMapContext(fields, getMap());
            CPlaytestTrace::record("inventory_added", fields);
        }
        recordDirectPropertyChanged("items");
        signal("inventoryChanged");
    }
}

void CCreature::addItem(std::string item) { addItem(getGame()->createObject<CItem>(item)); }

void CCreature::heal(int i) {
    vstd::fail_if(i < 0, "Tried to heal negative value!");
    auto hpMax = getHpMax();
    const int before = hp;
    if (hp > hpMax) {
        return;
    }
    if (i == 0) {
        hp = hpMax;
    } else {
        hp += i;
    }
    if (hp > hpMax) {
        hp = hpMax;
    }
    if (hp != before) {
        recordDirectPropertyChanged("hp");
    }
}

void CCreature::healProc(float i) {
    int tmp = hp;
    int amount = i / 100.0 * getHpMax();
    // A positive percentage must restore at least 1 hp: truncating to 0 would
    // accidentally invoke heal(0), whose sentinel meaning is "restore to full".
    if (i > 0 && amount == 0) {
        amount = 1;
    }
    heal(amount);
    vstd::logger::debug(to_string(), "restored", hp - tmp, "hp");
}

void CCreature::hurt(int i) {
    std::shared_ptr<CDamage> damage = std::make_shared<CDamage>();
    damage->setNormal(i);
    hurt(damage);
}

void CCreature::hurt(float i) { hurt(CDamage::roundedAmount(i)); }

int CCreature::getExpRatio() {
    if (level <= 0) {
        return 0;
    }
    const int start = getExpForLevel(level);
    const int finish = getExpForNextLevel();
    if (exp >= finish) {
        return 100;
    }
    if (exp <= start) {
        return 0;
    }
    return static_cast<int>(100LL * (exp - start) / (finish - start));
}

void CCreature::takeDamage(int rawDamage) {
    auto stats = getStats();
    if (rawDamage < 0) {
        rawDamage = 0;
    }
    // Armor remains a percentage, capped at 95% mitigation. Positive damage that reaches
    // armor retains at least one point after integer rounding; blocking can still negate it.
    const int effectiveArmor = std::min(95, stats->getArmor());
    const double scaled = rawDamage * ((100.0 - effectiveArmor) / 100.0);
    const int damageAfterArmor =
        rawDamage > 0 ? static_cast<int>(std::clamp(scaled, 1.0, double(std::numeric_limits<int>::max()))) : 0;
    int blockDice = rand() % 100;
    if (blockDice >= stats->getBlock()) {
        vstd::logger::debug(to_string(), "armor saved from", rawDamage - damageAfterArmor, "damage");
        const int before = hp;
        hp = boundedCreatureValue(std::int64_t{hp} - damageAfterArmor);
        if (hp != before) {
            recordDirectPropertyChanged("hp");
        }
    } else {
        vstd::logger::debug(getName(), "blocked", rawDamage, "damage");
    }
}

CInteractionMap CCreature::getLevelling() { return levelling; }

void CCreature::setLevelling(CInteractionMap value) { levelling = value; }

void CCreature::setItems(std::set<std::shared_ptr<CItem>> value) {
    CGameObject::PropertyNotificationBatch notificationBatch(*this);
    const bool hadItems = !items.empty();
    items.clear();
    recordDirectPropertyChanged("items");
    addItems(std::move(value));
    // Nonempty replacements already send one typed notification per accepted item.
    if (hadItems && items.empty()) {
        signal("inventoryChanged");
    }
}

std::set<std::shared_ptr<CItem>> CCreature::getItems() { return items; }

void CCreature::hurt(std::shared_ptr<CDamage> damage) {
    auto stats = getStats();
    // Keep channel order and the block roll for every channel, even zero or fully resisted damage.
    const auto applyChannel = [this](int amount, int resistance) {
        const auto scaled = std::int64_t{std::max(0, amount)} * (100LL - resistance) / 100;
        takeDamage(boundedCreatureValue(scaled));
    };
    applyChannel(damage->getNormal(), stats->getNormalResist());
    applyChannel(damage->getThunder(), stats->getThunderResist());
    applyChannel(damage->getFrost(), stats->getFrostResist());
    applyChannel(damage->getFire(), stats->getFireResist());
    applyChannel(damage->getShadow(), stats->getShadowResist());

    vstd::logger::debug(getType(), "took damage:", JSONIFY(damage));
}

int CCreature::getDmg(bool allowCrit) { return rollDamage(allowCrit).damage; }

int CCreature::getDmgFor(std::shared_ptr<CCreature> victim, bool allowCrit) {
    CNativeCombatFacts facts(ptr<CCreature>(), victim);
    const auto roll = rollDamage(allowCrit);
    facts.roll(roll.connected, roll.damage);
    return roll.damage;
}

void CCreature::hurtFrom(std::shared_ptr<CCreature> cause, int damage) {
    auto packet = std::make_shared<CDamage>();
    packet->setNormal(damage);
    hurtFrom(std::move(cause), packet);
}

void CCreature::hurtFrom(std::shared_ptr<CCreature> cause, float damage) {
    hurtFrom(std::move(cause), CDamage::roundedAmount(damage));
}

void CCreature::hurtFrom(std::shared_ptr<CCreature> cause, std::shared_ptr<CDamage> damage) {
    hurtFromProducer(std::move(cause), std::move(damage), nullptr);
}

void CCreature::hurtFromProducer(std::shared_ptr<CCreature> cause, std::shared_ptr<CDamage> damage,
                                 std::shared_ptr<CGameObject> producer) {
    CNativeCombatFacts facts(cause, ptr<CCreature>());
    if (!facts.enabled()) {
        hurt(damage);
        return;
    }
    const auto packet = damage->value();
    const int before = getHp();
    // Preserve the legacy damage path, including all five block dice, exactly once.
    hurt(damage);
    facts.packet(packet, before, getHp(), std::move(producer));
}

CCreature::AttackRoll CCreature::rollDamage(bool allowCrit) {
    auto stats = getStats();
    // critDice is rolled unconditionally so the RNG stream stays identical whether or not
    // crit is allowed; allowCrit only gates whether a rolled crit is applied.
    int critDice = rand() % 100;
    int attDice = rand() % 100;
    int dmgMin = std::min(stats->getDmgMin(), stats->getDmgMax());
    int dmgMax = std::max(stats->getDmgMin(), stats->getDmgMax());
    int dmg = rand() % (dmgMax + 1 - dmgMin) + dmgMin;
    dmg += stats->getDamage();
    attDice -= stats->getAttack();
    if (attDice < stats->getHit()) {
        if (allowCrit && critDice < stats->getCrit()) {
            dmg *= 2;
            vstd::logger::debug("Critical!");
        }
        return {dmg, true};
    } else {
        vstd::logger::debug("Missed!");
        return {0, false};
    }
}

int CCreature::getScale() {
    // Template overlays may shift the encounter/exp scale (e.g. an elite variant
    // counting as one level tougher). Every current creature has no templates, so
    // this composes exactly the legacy level + sw.
    std::int64_t scale = std::int64_t{level} + sw;
    for (const auto &overlay : getOrderedTemplates()) {
        scale += overlay->getScaleAdjustment();
    }
    return boundedCreatureValue(scale);
}

bool CCreature::isAlive() { return hp > 0; }

void CCreature::addAction(std::shared_ptr<CInteraction> action) {
    if (!action) {
        return;
    }
    const auto key = actionKey(*action);
    auto existing = std::find_if(actions.begin(), actions.end(),
                                 [&](const auto &candidate) { return candidate && actionKey(*candidate) == key; });
    if (existing != actions.end()) {
        if (CGameObject::sameInstance(*existing, action)) {
            return;
        }
        actions.erase(existing);
    }
    actions.insert(action);
    signal("interactionsChanged");
}

bool CCreature::hasEffectOfType(const std::shared_ptr<CEffect> &effect) const {
    std::lock_guard lock(effectOwnershipMutex);
    return vstd::ctn(effects, effect, CGameObject::sameConfiguredType);
}

void CCreature::addEffect(std::shared_ptr<CEffect> effect) {
    std::lock_guard lock(effectOwnershipMutex);
    if (!effect) {
        vstd::logger::warning("Skipping null effect for", to_string());
        return;
    }
    if (hasEffectOfType(effect)) {
        vstd::logger::debug(effect->to_string(), "skipping already present effect for", this->to_string());
    } else {
        vstd::logger::debug(effect->to_string(), "starts for", this->to_string());
        effects.insert(effect);
        try {
            updateEffectOwnerContext(getGame());
        } catch (...) {
            effects.erase(effect);
            throw;
        }
        recordDirectPropertyChanged("effects");
        signal("effectsChanged");
    }
}

void CCreature::releaseEffectReferences() {
    std::lock_guard lock(effectOwnershipMutex);
    if (auto context = effectOwnerContext.lock()) {
        context->untrackEffectOwner(this);
    }
    effectOwnerContext.reset();
    effectOwnerIdentity.reset();
    effects.clear();
}

void CCreature::releaseEffectReferences(const std::shared_ptr<const int> &expectedOwner) {
    std::lock_guard lock(effectOwnershipMutex);
    if (effectOwnerIdentity.lock() == expectedOwner) {
        releaseEffectReferences();
    }
}

int CCreature::getMana() { return mana; }

void CCreature::setMana(int mana) {
    this->mana = mana;
    recordDirectPropertyChanged("mana");
}

void CCreature::addMana(int i) {
    vstd::fail_if(i < 0, "Tried to add negative mana!");
    auto manaMax = getManaMax();
    const int before = mana;
    if (mana > manaMax) {
        return;
    }
    if (i == 0) {
        mana = manaMax;
    } else {
        mana += i;
    }
    if (mana > manaMax) {
        mana = manaMax;
    }
    if (mana != before) {
        recordDirectPropertyChanged("mana");
    }
}

void CCreature::addManaProc(float i) {
    int tmp = mana;
    int amount = i / 100.0 * getManaMax();
    // A positive percentage must restore at least 1 mana: truncating to 0 would
    // accidentally invoke addMana(0), whose sentinel meaning is "restore to full".
    if (i > 0 && amount == 0) {
        amount = 1;
    }
    addMana(amount);
    vstd::logger::debug(to_string(), "restored", mana - tmp, "mana");
}

void CCreature::takeMana(int i) {
    vstd::fail_if(i < 0, "Tried to take negative mana value!");
    const int before = mana;
    mana = std::max(0, mana - i);
    if (mana != before) {
        recordDirectPropertyChanged("mana");
    }
}

bool CCreature::isPlayer() {
    auto map = getMap();
    if (!map) {
        return false;
    }
    const std::shared_ptr<CPlayer> player = map->getPlayer();
    return player && CGameObject::sameInstance(player, this->ptr<CPlayer>());
}

int CCreature::getHpRatio() {
    auto hpMax = getHpMax();
    if (hp > hpMax) {
        return 100;
    }
    if (hpMax <= 0) {
        return hp > 0 ? 100 : 0;
    }
    if (hp < 0) {
        return 0;
    }
    return (float)hp / (float)hpMax * 100.0;
}

int CCreature::getManaRatio() {
    auto manaMax = getManaMax();
    if (mana > manaMax) {
        return 100;
    }
    if (manaMax == 0) {
        return 100;
    }
    if (mana < 0) {
        return 0;
    }
    return (float)mana / (float)manaMax * 100.0;
}

int CCreature::getHp() { return hp; }

int CCreature::getManaMax() { return getStats()->getManaMax(); }

int CCreature::getLevel() { return level; }

void CCreature::setWeapon(std::shared_ptr<CWeapon> weapon) { this->equipItem(std::to_string(0), weapon); }

void CCreature::setArmor(std::shared_ptr<CArmor> armor) { this->equipItem(std::to_string(3), armor); }

void CCreature::unequipItem(const std::string &slot) {
    if (getItemAtSlot(slot)) {
        equipItem(slot, nullptr);
    }
}

void CCreature::equipItem(std::string i, std::shared_ptr<CItem> newItem) {
    // An instance can occupy only one slot. Reject it before displacing anything in the target slot.
    if (newItem && hasEquipped(newItem)) {
        return;
    }
    const bool protectedItem = newItem && !canReleaseItem(newItem);
    const bool playerQuestItem =
        protectedItem && newItem->hasTag(CTag::Quest) && !newItem->isQuestEquipmentLocked() && hasInInventory(newItem);
    if (protectedItem && !playerQuestItem) {
        return;
    }

    vstd::fail_if(newItem && !getMap()->getGame()->getSlotConfiguration()->canFit(i, newItem),
                  "Tried to insert" + (newItem ? newItem->getType() : "null") + "into slot" + i);

    // Cursed items cannot leave the slot they occupy: unequipping or swapping out a
    // cursed item is refused until the curse is lifted (removeTag(CTag::Cursed)).
    if (vstd::ctn(equipped, i) && equipped.at(i)->hasTag(CTag::Cursed)) {
        return;
    }

    // Compound-artifact slot occupancy (docs/design/compound_artifacts.md): a combined
    // artifact "covers" the slots of the pieces it replaces, so those slots must stay
    // empty while it is worn. Refuse (no-op, like the cursed lock) rather than throw so
    // the GUI equip paths degrade gracefully.
    if (newItem) {
        // 1. Slot i must not already be covered by another equipped compound artifact.
        for (auto [otherSlot, otherItem] : equipped) {
            if (otherSlot == i || !otherItem) {
                continue;
            }
            if (otherItem->getCoveredSlots().contains(i)) {
                return;
            }
        }
        // 2. Every slot this item would cover must currently be free. The assembly flow
        //    empties the piece slots before equipping the combined artifact.
        for (const auto &covered : newItem->getCoveredSlots()) {
            if (covered != i && vstd::ctn(equipped, covered) && equipped.at(covered)) {
                return;
            }
        }
    }

    if (vstd::ctn(equipped, i)) {
        std::shared_ptr<CItem> oldItem = equipped.at(i);

        getMap()->getEventHandler()->gameEvent(
            oldItem, std::make_shared<CGameEventCaused>(CGameEvent::CType::onUnequip, this->ptr<CCreature>()));
        game_detail::requireCurrentDefeatConstruction();
        this->addItem(oldItem);
    }
    if (newItem) {
        getMap()->getEventHandler()->gameEvent(
            newItem, std::make_shared<CGameEventCaused>(CGameEvent::CType::onEquip, this->ptr<CCreature>()));
        game_detail::requireCurrentDefeatConstruction();
        removeItem(newItem, playerQuestItem);
        equipped[i] = newItem;
        recordDirectPropertyChanged("equipped");
        signal("equippedChanged");
    } else {
        if (equipped.erase(i)) {
            recordDirectPropertyChanged("equipped");
            signal("equippedChanged");
        }
    }

    clampResourcesToMax();
}

void CCreature::clampResourcesToMax(const std::shared_ptr<CStats> &removedBonus) {
    const auto stats = getStats();
    const int previousHp = hp;
    const int previousMana = mana;
    if (!removedBonus || removedBonus->getStamina() > 0)
        hp = std::min(hp, stats->getHpMax(level));
    if (!removedBonus || removedBonus->getNumericProperty(stats->getMainStat()) > 0)
        mana = std::min(mana, stats->getManaMax());
    if (hp != previousHp) {
        recordDirectPropertyChanged("hp");
    }
    if (mana != previousMana) {
        recordDirectPropertyChanged("mana");
    }
}

bool CCreature::hasInInventory(std::shared_ptr<CItem> item) {
    return std::any_of(items.begin(), items.end(),
                       [item](const auto &candidate) { return CGameObject::sameInstance(candidate, item); });
}

bool CCreature::hasInInventory(std::function<bool(std::shared_ptr<CItem>)> item) {
    return std::any_of(items.begin(), items.end(), item);
}

bool CCreature::hasItem(std::shared_ptr<CItem> item) { return hasInInventory(item) || hasEquipped(item); }

bool CCreature::hasItem(std::function<bool(std::shared_ptr<CItem>)> item) {
    return hasInInventory(item) || hasEquipped(item);
}

int CCreature::countItems(std::string typeId) {
    return std::count_if(items.begin(), items.end(),
                         [&typeId](const std::shared_ptr<CItem> &item) { return item && item->getTypeId() == typeId; });
}

std::shared_ptr<CWeapon> CCreature::getWeapon() { return vstd::cast<CWeapon>(getItemAtSlot("0")); }

std::shared_ptr<CArmor> CCreature::getArmor() { return vstd::cast<CArmor>(getItemAtSlot("3")); }

void CCreature::levelUp() {
    level++;
    if (usesArchetypeComposition()) {
        // Derived unlocks are queried at the new level. Only legacy saves store the action itself.
        signal("interactionsChanged");
    } else {
        addAction(getLevelAction());
    }
    heal(0);
    addMana(0);
    if (level > 1) {
        vstd::logger::debug(to_string(), "is now level:", level);
    }
}

std::set<std::shared_ptr<CItem>> CCreature::getAllItems() {
    std::set<std::shared_ptr<CItem>> allItems;
    allItems.insert(items.begin(), items.end());
    for (auto it : equipped) {
        if (it.second) {
            allItems.insert(it.second);
        }
    }
    return allItems;
}

bool CCreature::hasEquipped(std::function<bool(std::shared_ptr<CItem>)> item) {
    for (auto it : equipped) {
        if (item(it.second)) {
            return true;
        }
    }
    return false;
}

bool CCreature::hasEquipped(std::shared_ptr<CItem> item) {
    for (auto it : equipped) {
        if (CGameObject::sameInstance(it.second, item)) {
            return true;
        }
    }
    return false;
}

int CCreature::getSw() const { return sw; }

void CCreature::setSw(int _value) { sw = _value; }

std::shared_ptr<CStats> CCreature::getBaseStats() { return baseStats; }

void CCreature::setBaseStats(std::shared_ptr<CStats> _value) { baseStats = _value; }

int CCreature::getHpMax() { return getStats()->getHpMax(level); }

std::shared_ptr<CItem> CCreature::getItemAtSlot(std::string slot) {
    if (vstd::ctn(equipped, slot)) {
        return equipped.at(slot);
    }
    return nullptr;
}

std::string CCreature::getSlotWithItem(std::shared_ptr<CItem> item) {
    for (auto it = equipped.begin(); it != equipped.end(); it++) {
        if (CGameObject::sameInstance((*it).second, item)) {
            return (*it).first;
        }
    }
    return "-1";
}

void CCreature::setHp(int value) {
    hp = value;
    recordDirectPropertyChanged("hp");
}

int CCreature::getManaRegRate() { return std::max(0, getStats()->getMainValue() / 10 + 1); }

int CCreature::getGold() { return gold; }

void CCreature::setGold(int value) {
    const int before = gold;
    gold = value;
    if (CPlaytestTrace::enabled() && before != value) {
        json fields = {
            {"actor", CPlaytestTrace::objectRef(this->ptr<CCreature>())},
            {"after", value},
            {"before", before},
            {"delta", value - before},
        };
        CPlaytestTrace::addMapContext(fields, getMap());
        CPlaytestTrace::record("gold_changed", fields);
    }
    recordDirectPropertyChanged("gold");
}

void CCreature::beforeMove() {
    auto map = getMap();
    pendingMoveOrigin = map ? map->normalizeCoords(getCoords()) : getCoords();
    CScopeExit clearOnFailure([this]() { pendingMoveOrigin.reset(); });
    auto self = this->ptr<CCreature>();

    auto func = [self](std::shared_ptr<CMapObject> object) {
        self->getMap()->getEventHandler()->gameEvent(
            object, std::make_shared<CGameEventCaused>(CGameEvent::CType::onLeave, self));
    };

    getMap()->forObjectsAtCoords(getCoords(), func, visitablePredicate);
    clearOnFailure.release();
}

vstd::task<void> CCreature::beforeMoveAsync() {
    return [](std::shared_ptr<CCreature> self) -> vstd::task<void> {
        auto loop = vstd::event_loop<>::instance();
        if (!loop->isMainThread()) {
            co_await vstd::post(loop);
        }
        auto map = self->getMap();
        self->pendingMoveOrigin = map ? map->normalizeCoords(self->getCoords()) : self->getCoords();
        CScopeExit clearOnFailure([self]() { self->pendingMoveOrigin.reset(); });
        if (map) {
            const auto snapshot = map->getObjectsAtCoords(self->getCoords());
            for (const auto &object : snapshot) {
                if (visitablePredicate(object)) {
                    auto event = std::make_shared<CGameEventCaused>(CGameEvent::CType::onLeave, self);
                    co_await map->getEventHandler()->gameEventAsync(object, std::move(event));
                }
            }
        }
        clearOnFailure.release();
    }(this->ptr<CCreature>());
}

void CCreature::cancelMove() { pendingMoveOrigin.reset(); }

void CCreature::afterMove() {
    if (auto game = getGame()) {
        game_async::wait(game->getContext()->spawnTask(afterMoveAsync()),
                         game->getGui() ? game_async::WaitMode::Frames : game_async::WaitMode::PostedWork);
    } else {
        game_async::run(afterMoveAsync(), game_async::WaitMode::PostedWork);
    }
}

vstd::task<void> CCreature::afterMoveAsync() {
    return [](std::shared_ptr<CCreature> self) -> vstd::task<void> {
        auto loop = vstd::event_loop<>::instance();
        if (!loop->isMainThread()) {
            co_await vstd::post(loop);
        }
        CScopeExit clearPendingMoveOrigin([self]() { self->pendingMoveOrigin.reset(); });
        auto map = self->getMap();
        if (!map) {
            co_return;
        }
        const auto arrival = map->normalizeCoords(self->getCoords());
        auto owner = self->getGame();
        const auto context = owner ? owner->getContext() : nullptr;
        const auto generation = context ? context->captureTransitionGeneration() : 0;
        const auto activeMap = owner ? owner->getMap() : nullptr;
        const std::weak_ptr<CGame> weakGame = owner;
        owner.reset();

        auto moverStillAtArrival = [self, map, arrival, context, generation, activeMap, weakGame]() {
            if (context) {
                auto game = weakGame.lock();
                if (!game || game->getMap() != activeMap || !context->isTransitionGenerationCurrent(generation)) {
                    return false;
                }
            }
            return self->isAlive() && self->getMap() == map &&
                   CGameObject::sameRuntimeIdentity(map->getObjectByName(self->getName()), self) &&
                   map->normalizeCoords(self->getCoords()) == arrival;
        };

        auto fightPred = [self, map](std::shared_ptr<CMapObject> object) {
            auto other = vstd::cast<CCreature>(object);
            return other && !CGameObject::sameInstance(self, object) && !self->isNpc() && !other->isNpc() &&
                   !self->isAffiliatedWith(object) && self->getMap() == map &&
                   CGameObject::sameRuntimeIdentity(map->getObjectByName(self->getName()), self) &&
                   other->getMap() == map &&
                   CGameObject::sameRuntimeIdentity(map->getObjectByName(other->getName()), other);
        };

        std::vector<std::shared_ptr<CCreature>> opponents;
        auto fightAction = [&opponents](auto object) {
            if (auto creature = vstd::cast<CCreature>(object)) {
                opponents.push_back(creature);
            }
        };

        map->forObjectsAtCoords(arrival, fightAction, fightPred);
        if (!opponents.empty()) {
            CFightResult result;
            try {
                result = co_await CFightHandler::fightManyResultAsync(self, std::move(opponents));
            } catch (const vstd::task_cancelled &) {
                if (self->isPlayer() && moverStillAtArrival() && self->pendingMoveOrigin) {
                    self->relocateWithoutMoveHooks(*self->pendingMoveOrigin);
                }
                throw;
            }
            // Post-combat position policy. The fight ran because the mover stepped into a
            // hostile cell. If the attacker was defeated or otherwise removed it already left
            // the arrival square, so there is nothing more to do. For the player every
            // resolved encounter (victory, cancellation or stall) restores the pre-step origin
            // via the non-hook relocation helper, so the player never lingers inside the
            // hostile cell and onStep/onEnter never fire there. Non-player movers keep the
            // legacy behaviour: only a victory lets them stay and continue onto onStep/onEnter.
            if (!moverStillAtArrival()) {
                co_return;
            }
            if (self->isPlayer()) {
                if (self->pendingMoveOrigin.has_value()) {
                    self->relocateWithoutMoveHooks(*self->pendingMoveOrigin);
                }
                co_return;
            }
            if (result.outcome != CFightOutcome::AttackerVictory) {
                co_return;
            }
        }

        if (!moverStillAtArrival()) {
            co_return;
        }
        if (auto tile = map->getTile(arrival)) {
            co_await CEventHandler::tileStepAsync(std::move(tile), self);
        }
        if (!moverStillAtArrival()) {
            co_return;
        }
        const auto snapshot = map->getObjectsAtCoords(arrival);
        for (const auto &object : snapshot) {
            if (!moverStillAtArrival()) {
                co_return;
            }
            if (visitablePredicate(object)) {
                auto event = std::make_shared<CGameEventCaused>(CGameEvent::CType::onEnter, self);
                co_await map->getEventHandler()->gameEventAsync(object, std::move(event));
            }
        }
    }(this->ptr<CCreature>());
}

const std::optional<Coords> &CCreature::getPendingMoveOrigin() const { return pendingMoveOrigin; }

void CCreature::addGold(int gold) { this->setGold(this->getGold() + gold); }

void CCreature::takeGold(int gold) { this->setGold(this->getGold() - gold); }

std::set<std::shared_ptr<CEffect>> CCreature::getEffects() const {
    std::lock_guard lock(effectOwnershipMutex);
    return effects;
}

void CCreature::onEnter(std::shared_ptr<CGameEvent>) {}

void CCreature::onLeave(std::shared_ptr<CGameEvent>) {}

void CCreature::onDestroy(std::shared_ptr<CGameEvent>) {
    std::lock_guard lock(effectOwnershipMutex);
    if (!effects.empty()) {
        releaseEffectReferences();
        recordDirectPropertyChanged("effects");
    }
}

void CCreature::setEffects(const std::set<std::shared_ptr<CEffect>> &value) {
    std::lock_guard lock(effectOwnershipMutex);
    CGameObject::PropertyNotificationBatch notificationBatch(*this);
    releaseEffectReferences();
    recordDirectPropertyChanged("effects");
    for (const auto &effect : value) {
        addEffect(effect);
    }
}

std::shared_ptr<CController> CCreature::getController() {
    return controller ? controller : std::make_shared<CController>();
}

void CCreature::setController(std::shared_ptr<CController> controller) { this->controller = controller; }

std::string CCreature::to_string() {
    return vstd::join({CGameObject::to_string(), "(",
                       vstd::join({vstd::str(getPosX()), vstd::str(getPosY()), vstd::str(getPosZ())}, ","), ")"},
                      "");
}

std::shared_ptr<CFightController> CCreature::getFightController() { return fightController; }

void CCreature::setFightController(std::shared_ptr<CFightController> fightController) {
    CCreature::fightController = fightController;
}

bool CCreature::isNpc() { return npc; }

void CCreature::setNpc(bool value) { npc = value; }

void CCreature::useAction(std::shared_ptr<CInteraction> action, std::shared_ptr<CCreature> creature) {
    // Selectors (monster AI, fight panel) draw from the composed effective set, which
    // includes race/class-owned and level-unlocked instances that never live in the
    // concrete `actions` member — validate against the same composed set.
    auto effective = getEffectiveInteractions();
    vstd::fail_if(
        !std::any_of(effective.begin(), effective.end(),
                     [action](const auto &candidate) { return CGameObject::sameInstance(candidate, action); }),
        "Tried to use action not in effective interaction set!");
    if (!action->getBlockReason(this->ptr<CCreature>()).empty()) {
        return;
    }
    CNativeCombatScope combatScope(getGame());
    action->onAction(this->ptr<CCreature>(), creature);
    // Resolve the response after the cast. The action may have replaced the target's armor.
    if (const auto armor = creature->getArmor()) {
        if (const auto reaction = armor->getInteraction()) {
            reaction->onAction(creature, this->ptr<CCreature>());
        }
    }
    combatScope.finish();
}

void CCreature::removeEffect(std::shared_ptr<CEffect> effect) {
    std::lock_guard lock(effectOwnershipMutex);
    auto effectIt = std::find_if(effects.begin(), effects.end(), [effect](const auto &candidate) {
        return CGameObject::sameInstance(candidate, effect);
    });
    if (effectIt != effects.end()) {
        effects.erase(effectIt);
        if (effects.empty()) {
            releaseEffectReferences();
        }
        if (const auto bonus = effect->getBonus(); bonus && bonus->modifier() != StatsModifier{})
            clampResourcesToMax(bonus);
        recordDirectPropertyChanged("effects");
    }
    signal("effectsChanged");
}

void CCreature::useItem(std::shared_ptr<CItem> item) {
    if (auto game = getGame()) {
        game_async::wait(game->getContext()->spawnTask(useItemAsync(std::move(item))),
                         game->getGui() ? game_async::WaitMode::Frames : game_async::WaitMode::PostedWork);
    } else {
        game_async::run(useItemAsync(std::move(item)), game_async::WaitMode::PostedWork);
    }
}

vstd::task<void> CCreature::useItemAsync(std::shared_ptr<CItem> item) {
    return [](std::shared_ptr<CCreature> self, std::shared_ptr<CItem> item) -> vstd::task<void> {
        auto loop = vstd::event_loop<>::instance();
        if (!loop->isMainThread()) {
            co_await vstd::post(loop);
        }
        if (!item || !self->hasInInventory(item)) {
            throw std::invalid_argument("Tried to use item not in inventory!");
        }
        if (!self->pendingItemUses.insert(item.get()).second) {
            co_return;
        }
        CScopeExit clearPendingUse([self, item] { self->pendingItemUses.erase(item.get()); });
        const bool restoresHp = item->hasTag(CTag::Heal);
        const bool restoresMana = item->hasTag(CTag::Mana);
        const bool canRestoreHp = restoresHp && self->getHp() < self->getHpMax();
        const bool canRestoreMana = restoresMana && self->getMana() < self->getManaMax();
        if ((restoresHp || restoresMana) && !canRestoreHp && !canRestoreMana) {
            co_return;
        }
        auto map = self->getMap();
        if (!map) {
            co_return;
        }
        auto game = self->getGame();
        auto context = game ? game->getContext() : nullptr;
        game.reset();
        if (context && !context->isActive()) {
            throw vstd::task_cancelled();
        }
        struct DisposalPolicy {
            bool disposable = false;
            bool protectedQuestItem = false;
            std::set<std::shared_ptr<CItem>> ownedBefore;
            std::map<std::string, std::shared_ptr<CItem>> equippedBefore;
            json traceFields;
        };
        auto policy = std::make_shared<DisposalPolicy>();
        const auto stop = co_await vstd::thisTaskStopToken();
        auto prepareCommit = std::make_shared<vstd::move_only_function<void()>>(
            [self, item, context, policy, stop, restoresHp, restoresMana] {
                if (stop.stop_requested() || (context && !context->isActive())) {
                    throw vstd::task_cancelled();
                }
                policy->disposable = item->isDisposable();
                policy->protectedQuestItem = !self->canReleaseItem(item);
                if (stop.stop_requested() || (context && !context->isActive())) {
                    throw vstd::task_cancelled();
                }
                if (CPlaytestTrace::enabled() && (restoresHp || restoresMana)) {
                    policy->ownedBefore = self->items;
                    policy->equippedBefore = self->getEquipped();
                    policy->traceFields = {
                        {"actor", CPlaytestTrace::objectRef(self)},
                        {"item", CPlaytestTrace::objectRef(item)},
                        {"itemNameLength", static_cast<unsigned long long>(item->getName().size())},
                        {"power", item->getNumericProperty("power")},
                        {"disposable", policy->disposable},
                        {"restoresHp", restoresHp},
                        {"restoresMana", restoresMana},
                        {"hpBefore", self->getHp()},
                        {"hpMaxBefore", self->getHpMax()},
                        {"manaBefore", self->getMana()},
                        {"manaMaxBefore", self->getManaMax()},
                        {"ownedBefore", true},
                        {"inventoryBeforeCount", static_cast<unsigned long long>(policy->ownedBefore.size())},
                    };
                    CPlaytestTrace::addMapContext(policy->traceFields, self->getMap());
                }
            });
        auto commit = std::make_shared<vstd::move_only_function<void()>>([self, item, context, policy,
                                                                          settled = false]() mutable {
            if (std::exchange(settled, true)) {
                return;
            }
            if (policy->disposable && !policy->protectedQuestItem) {
                if (context && !context->isActive()) {
                    auto found = std::find_if(self->items.begin(), self->items.end(), [&item](const auto &candidate) {
                        return CGameObject::sameInstance(candidate, item);
                    });
                    if (found != self->items.end()) {
                        self->items.erase(found);
                    }
                } else if (self->hasInInventory(item)) {
                    self->removeItem(item);
                }
            }
            if (!policy->traceFields.is_null()) {
                std::size_t removed = 0, added = 0;
                for (const auto &owned : policy->ownedBefore) {
                    removed += !self->items.contains(owned);
                }
                for (const auto &owned : self->items) {
                    added += !policy->ownedBefore.contains(owned);
                }
                auto fields = std::move(policy->traceFields);
                fields["hpAfter"] = self->getHp();
                fields["hpMaxAfter"] = self->getHpMax();
                fields["manaAfter"] = self->getMana();
                fields["manaMaxAfter"] = self->getManaMax();
                fields["ownedAfter"] = self->hasInInventory(item);
                fields["inventoryAfterCount"] = static_cast<unsigned long long>(self->items.size());
                fields["removedCount"] = static_cast<unsigned long long>(removed);
                fields["addedCount"] = static_cast<unsigned long long>(added);
                fields["onlyUsedItemRemoved"] = removed == 1 && added == 0 && !self->hasInInventory(item);
                fields["equipmentUnchanged"] = policy->equippedBefore == self->getEquipped();
                CPlaytestTrace::record("item_used", std::move(fields));
            }
        });
        auto event = std::make_shared<CGameEventCaused>(CGameEvent::CType::onUse, self);
        co_await map->getEventHandler()->gameEventAsync(item, std::move(event), std::move(commit),
                                                        std::move(prepareCommit));
    }(this->ptr<CCreature>(), std::move(item));
}

void CCreature::setLevel(int level) { this->level = level; }

// Racial advancement is independent of class level and has no XP wiring.
int CCreature::getRacialLevel() { return racialLevel; }

void CCreature::setRacialLevel(int value) { racialLevel = value; }

int CCreature::getExpForLevel(int level) {
    if (level <= 0) {
        return 0;
    }
    return level > lastXpLevel ? maxXp : (level - 1) * level * xpStep;
}

void CCreature::removeQuestItem(std::shared_ptr<CItem> item) { removeItem(item, true); }

void CCreature::removeQuestItem(std::function<bool(std::shared_ptr<CItem>)> item) { removeItem(item, true); }

std::shared_ptr<CStats> CCreature::getStats() {
    if (statCompositionReads) {
        ++*statCompositionReads;
    }

    StatsModifier total;
    auto add = [&](const std::shared_ptr<CStats> &source, int count = 1) {
        if (source) {
            for (int i = 0; i < count; ++i) {
                total += source->modifier();
            }
        }
    };

    // Both base and growth contributions follow race, class, creature order.
    // The first class naming a main stat wins, independent of its numeric contribution.
    if (race) {
        add(race->getBaseStats());
    }
    std::string mainStat;
    const ClassSources classes{creatureClass, level, getOrderedClassTracks()};
    classes.forEach([&](CCreatureClass &source, int) {
        if (mainStat.empty()) {
            mainStat = source.getMainStat();
        }
        add(source.getBaseStats());
    });
    if (mainStat.empty()) {
        mainStat = baseStats->getMainStat();
    }
    total += baseStats->modifier();

    if (race) {
        add(race->getRacialLevelStats(), racialLevel);
    }
    classes.forEach([&](CCreatureClass &source, int classLevel) { add(source.getLevelStats(), classLevel); });
    add(levelStats, level);

    for (const auto &overlay : getOrderedTemplates()) {
        add(overlay->getStatAdjustments());
    }
    for (const auto &[slot, item] : getEquipped()) {
        if (item) {
            total += item->getBonus()->modifier();
        }
    }
    for (const auto &effect : getEffects()) {
        if (effect) {
            total += effect->getBonus()->modifier();
        }
    }
    return std::make_shared<CStats>(total, std::move(mainStat));
}

std::string CCreature::getArchetypeRaceId() { return archetypeId(*this); }

std::string CCreature::getArchetypeClassId() { return archetypeId(*this); }

std::string CCreature::getArchetypeRaceLabel() { return archetypeLabel(*this); }

std::string CCreature::getArchetypeClassLabel() { return archetypeLabel(*this); }

std::shared_ptr<CCreatureRace> CCreature::getRace() { return race; }

void CCreature::setRace(std::shared_ptr<CCreatureRace> value) { race = value; }

std::shared_ptr<CCreatureClass> CCreature::getCreatureClass() { return creatureClass; }

void CCreature::setCreatureClass(std::shared_ptr<CCreatureClass> value) { creatureClass = value; }

std::set<std::shared_ptr<CCreatureClassTrack>> CCreature::getClassTracks() { return classTracks; }

void CCreature::setClassTracks(std::set<std::shared_ptr<CCreatureClassTrack>> value) {
    value.erase(nullptr);
    classTracks = std::move(value);
}

std::vector<std::shared_ptr<CCreatureClassTrack>> CCreature::getOrderedClassTracks() {
    if (classTracks.empty()) {
        return {};
    }
    std::vector<std::shared_ptr<CCreatureClassTrack>> ordered(classTracks.begin(), classTracks.end());
    // Deterministic multiclass progression order (docs/design/creature_archetypes.md,
    // "Multiclass class-track layer"): ascending `order` key, ties broken by an
    // explicit chain that exhausts every STABLE configured field before touching
    // names -- track typeId, then referenced-class typeId, then the per-track level.
    // Config-referenced records always carry a stable typeId, so any tie between
    // distinctly configured tracks resolves on stable fields; two same-order tracks
    // that tie on the whole configured chain (same class identity, same level)
    // contribute identically to stats/actions/mainStat, so their relative order
    // cannot change the composed result. Only after that do the track/class names
    // participate: for inline anonymous records those names are engine-generated
    // (stable within a run and across save/load, but not across fresh loads of the
    // same authored config), so two same-order fully-anonymous tracks referencing
    // DIFFERENT anonymous inline classes are a documented-unsupported authoring
    // shape -- give such tracks distinct `order` keys or reference their classes
    // by id.
    auto identity = [](const std::shared_ptr<CCreatureClassTrack> &track) {
        auto trackClass = track->getCreatureClass();
        return std::make_tuple(track->getOrder(), track->getTypeId(),
                               trackClass ? trackClass->getTypeId() : std::string(), track->getLevel(),
                               track->getName(), trackClass ? trackClass->getName() : std::string());
    };
    std::sort(ordered.begin(), ordered.end(),
              [&identity](const auto &lhs, const auto &rhs) { return identity(lhs) < identity(rhs); });
    return ordered;
}

std::set<std::shared_ptr<CCreatureTemplate>> CCreature::getTemplates() { return templates; }

void CCreature::setTemplates(std::set<std::shared_ptr<CCreatureTemplate>> value) {
    value.erase(nullptr);
    templates = std::move(value);
}

std::vector<std::shared_ptr<CCreatureTemplate>> CCreature::getOrderedTemplates() {
    if (templates.empty()) {
        return {};
    }
    std::vector<std::shared_ptr<CCreatureTemplate>> ordered(templates.begin(), templates.end());
    // Deterministic application order: ascending `order` key, ties broken by the
    // configured identity (typeId, falling back to name) so equal-order templates
    // still fold in reproducibly.
    std::sort(ordered.begin(), ordered.end(), [](const auto &lhs, const auto &rhs) {
        if (lhs->getOrder() != rhs->getOrder()) {
            return lhs->getOrder() < rhs->getOrder();
        }
        return archetypeId(*lhs) < archetypeId(*rhs);
    });
    return ordered;
}

bool CCreature::usesArchetypeComposition() {
    return race != nullptr || creatureClass != nullptr || !classTracks.empty() || !templates.empty();
}

namespace performance_guard {
void resetStatCompositionProbe() { statCompositionReads = 0; }

std::size_t statCompositionProbeCount() { return statCompositionReads.value_or(0); }

void disableStatCompositionProbe() { statCompositionReads.reset(); }
} // namespace performance_guard
