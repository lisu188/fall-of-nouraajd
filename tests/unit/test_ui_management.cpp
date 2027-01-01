/*
fall-of-nouraajd c++ dark fantasy game
Copyright (C) 2026 Andrzej Lis
SPDX-License-Identifier: GPL-3.0-or-later
*/
#include "core/CController.h"
#include "core/CGame.h"
#include "test_sdl_helpers.h"
#include "core/CGameContext.h"
#include "core/CJsonUtil.h"
#include "core/CMap.h"
#include "core/CStats.h"
#include "core/CTypeRegistration.h"
#include "core/CTypes.h"
#include "gui/CAnimation.h"
#include "gui/CGui.h"
#include "gui/CLayout.h"
#include "gui/CStatsGraphicsUtil.h"
#include "gui/CTextManager.h"
#include "gui/CTextureCache.h"
#include "gui/CUiTheme.h"
#include "gui/CDetailViewport.h"
#include "gui/object/CProxyGraphicsObject.h"
#include "gui/object/CWidget.h"
#include "gui/object/CStatsGraphicsObject.h"
#include "gui/panel/CGameCharacterPanel.h"
#include "gui/panel/CGameFightPanel.h"
#include "gui/panel/CGameInventoryPanel.h"
#include "gui/panel/CGameLootPanel.h"
#include "gui/panel/CGameQuestPanel.h"
#include "gui/panel/CGameQuestionPanel.h"
#include "gui/panel/CGameTradePanel.h"
#include "gui/panel/CGameTextPanel.h"
#include "gui/panel/CCreatureView.h"
#include "handler/CFightHandler.h"
#include "handler/CTooltipHandler.h"
#include "handler/CObjectHandler.h"
#include "object/CInteraction.h"
#include "object/CItem.h"
#include "object/CMarket.h"
#include "object/CPlayer.h"
#include "object/CQuest.h"
#include "object/CEffect.h"
#include "object/CCreatureClass.h"
#include "object/CCreatureClassTrack.h"
#include "object/CCreatureRace.h"
#include "object/CCreatureTemplate.h"
#include "test_harness.h"

#include <algorithm>
#include <cstdio>
#include <pybind11/embed.h>

namespace {
struct ManagementHarness {
    std::shared_ptr<CGame> game = std::make_shared<CGame>();
    std::shared_ptr<CMap> map = std::make_shared<CMap>();
    std::shared_ptr<CGui> gui = std::make_shared<CGui>();
    std::shared_ptr<CPlayer> player = std::make_shared<CPlayer>();

    ManagementHarness() {
        for (const auto &[name, builder] : *CTypes::builders()) {
            game->getObjectHandler()->registerType(name, builder);
        }
        game->getObjectHandler()->registerConfig("slotConfiguration", CJsonUtil::from_string(R"({
            "class": "CSlotConfig", "properties": {"configuration": {
                "0": {"class": "CSlot", "properties": {"slotName": "RightHand", "types": ["CWeapon"]}},
                "1": {"class": "CSlot", "properties": {"slotName": "Head", "types": ["CHelmet"]}}
            }}})",
                                                                                             "slotConfiguration"));
        game->getObjectHandler()->registerConfig(
            "mapObjectPriorities", CJsonUtil::from_string(R"({"class":"CMapStringInt","properties":{"values":{}}})"));
        game->setMap(map);
        game->setGui(gui);
        map->setGame(game);
        gui->setGame(game);
        player->setGame(game);
        auto stats = std::make_shared<CStats>();
        stats->setMainStat("stamina");
        stats->setStamina(10);
        player->setBaseStats(stats);
        map->setPlayer(player);
        player->setHp(player->getHpMax() - 1);
        player->setMana(player->getManaMax());
    }

    ~ManagementHarness() { game->getContext()->shutdown(); }

    std::shared_ptr<CPotion> potion(const std::string &name) {
        auto item = std::make_shared<CPotion>();
        item->setGame(game);
        item->setName(name);
        item->setTypeId("uiHealingPotion");
        item->setLabel("Healing potion");
        item->addTag(CTag::Heal);
        player->addItem(item);
        return item;
    }
};

void testInventoryInspectionNeverConsumesAnItem() {
    ManagementHarness h;
    auto panel = std::make_shared<CGameInventoryPanel>();
    auto potion = h.potion("inspectPotion");
    panel->inventoryCallback(h.gui, 0, potion);
    panel->inventoryCallback(h.gui, 0, potion);
    expect_true(h.player->hasInInventory(potion), "repeated item inspection must not use a potion");
    expect_true(!panel->inventoryRightClickCallback(h.gui, 0, potion), "right click must allow tooltip inspection");
    expect_true(h.player->hasInInventory(potion), "right click inspection must not consume a potion");
    expect_true(panel->getSelectionDetails(h.gui).find("Healing potion") != std::string::npos,
                "selection must expose a persistent item name");
    panel->useSelected(h.gui);
    vstd::event_loop<>::instance()->runUntilIdle();
    expect_true(!h.player->hasInInventory(potion), "the explicit Use action must use the selected potion");
    const auto count = h.player->getItems().size();
    panel->useSelected(h.gui);
    expect_true(h.player->getItems().size() == count, "repeating Use after consumption must not consume another item");

    auto fullPotion = h.potion("fullPotion");
    h.player->setHp(h.player->getHpMax());
    panel->inventoryCallback(h.gui, 0, fullPotion);
    panel->useSelected(h.gui);
    expect_true(h.player->hasInInventory(fullPotion), "explicit use must retain the full-health potion guard");
    expect_true(panel->getSelectionDetails(h.gui).find("Health is full") != std::string::npos,
                "full-resource restrictions must be visible");
    fullPotion->addTag(CTag::Quest);
    h.player->setHp(h.player->getHpMax() - 1);
    panel->useSelected(h.gui);
    expect_true(h.player->hasInInventory(fullPotion), "quest items must remain inspectable without being usable");
}

void testEquipmentRequiresAnExplicitActionAndKeepsCurses() {
    ManagementHarness h;
    auto panel = std::make_shared<CGameInventoryPanel>();
    auto weapon = std::make_shared<CWeapon>();
    weapon->setGame(h.game);
    weapon->setName("uiWeapon");
    weapon->setLabel("Cursed blade");
    weapon->getBonus()->setStrength(5);
    h.player->addItem(weapon);
    panel->inventoryCallback(h.gui, 0, weapon);
    panel->equippedCallback(h.gui, 0, nullptr);
    expect_true(!h.player->getItemAtSlot("0"), "selecting an equipment slot must not equip an item");
    panel->equipSelected(h.gui);
    expect_true(h.player->getItemAtSlot("0") == weapon, "Equip must move the selected weapon into its fitting slot");
    weapon->addTag(CTag::Cursed);
    panel->equippedCallback(h.gui, 0, weapon);
    panel->unequipSelected(h.gui);
    expect_true(h.player->getItemAtSlot("0") == weapon, "cursed equipment must stay locked");
    expect_true(panel->getSelectionDetails(h.gui).find("Cursed") != std::string::npos,
                "the equipment inspector must explain its curse");
    auto alternative = std::make_shared<CWeapon>();
    alternative->setGame(h.game);
    alternative->setName("uiAlternativeWeapon");
    alternative->getBonus()->setStrength(2);
    h.player->addItem(alternative);
    panel->inventoryCallback(h.gui, 0, alternative);
    expect_true(panel->getSelectionDetails(h.gui).find("Strength: -3") != std::string::npos,
                "equipment comparison must show the signed difference against the actual equipped bonus");
    weapon->removeTag(CTag::Cursed);
    panel->equippedCallback(h.gui, 0, weapon);
    panel->unequipSelected(h.gui);
    expect_true(h.player->hasInInventory(weapon), "Unequip must work after the curse is lifted");
    weapon->setCoveredSlots({"1"});
    panel->inventoryCallback(h.gui, 0, weapon);
    panel->equipSelected(h.gui);
    panel->equippedCallback(h.gui, 1, nullptr);
    expect_true(panel->getSelectionDetails(h.gui).find("Occupied by Cursed blade") != std::string::npos,
                "an empty-looking slot covered by a compound artifact must explain its actual occupant");
    panel->setGame(h.game);
    auto panelLayout = std::make_shared<CLayout>();
    panelLayout->setRect(0, 0, 900, 700);
    panel->setLayout(panelLayout);
    h.gui->pushChild(panel);
    auto slots = std::make_shared<CListView>();
    slots->setGame(h.game);
    slots->setRows(true);
    slots->setShowEmpty(true);
    slots->setCollection("equippedCollection");
    auto slotLayout = std::make_shared<CLayout>();
    slotLayout->setRect(0, 0, 400, 350);
    slots->setLayout(slotLayout);
    panel->addChild(slots);
    bool coveredLabel = false;
    for (const auto &graphic : slots->getProxiedObjects(h.gui, 0, 1)) {
        if (auto label = vstd::cast<CTextWidget>(graphic))
            coveredLabel = coveredLabel || label->getText().find("Covered by Cursed blade") != std::string::npos;
    }
    expect_true(coveredLabel, "compound-covered equipment rows must identify their occupying artifact");
}

void testOverkillUsesTheEmptyHealthBarWithoutChangingDamage() {
    ManagementHarness h;
    const SDL_Rect region{0, 0, 300, 112};
    auto capture = [&](int hp) {
        h.player->setHp(hp);
        auto renderer = h.gui->getRenderer();
        SDL_SetRenderDrawColor(renderer, 0, 0, 0, 255);
        SDL_RenderClear(renderer);
        CStatsGraphicsUtil::drawStats(h.gui, h.player, 0, 0, region.w, region.h, true, false);
        std::vector<Uint32> pixels(region.w * region.h);
        expect_true(readTestPixels(renderer, &region, SDL_PIXELFORMAT_RGBA32, pixels.data(), region.w * sizeof(Uint32)),
                    "the combat health bar must be readable on the dummy renderer");
        return pixels;
    };
    const auto empty = capture(0);
    expect_true(empty != capture(1), "health-bar comparison must exercise a visible difference");
    expect_true(empty == capture(-31) && h.player->getHp() == -31,
                "a lethal hit must show zero remaining HP while preserving the original overkill damage");
}

void testCombatInspectionAndUnavailableActionFeedback() {
    ManagementHarness h;
    auto panel = std::make_shared<CGameFightPanel>();
    auto potion = h.potion("combatPotion");
    panel->itemsCallback(h.gui, 0, potion);
    panel->itemsCallback(h.gui, 0, potion);
    expect_true(!panel->itemsRightClickCallback(h.gui, 0, potion), "combat right click must inspect");
    expect_true(h.player->hasInInventory(potion), "combat inspection must not consume items");
    panel->useSelectedItem(h.gui);
    vstd::event_loop<>::instance()->runUntilIdle();
    expect_true(!h.player->hasInInventory(potion), "combat explicit Use must preserve item behavior");

    auto action = std::make_shared<CInteraction>();
    action->setLabel("Frost bolt");
    action->setManaCost(h.player->getMana() + 4);
    h.player->addAction(action);
    panel->interactionsCallback(h.gui, 0, action);
    panel->interactionsCallback(h.gui, 0, action);
    expect_true(panel->interactionsSelect(h.gui, 0, action), "an unaffordable action must remain inspectable");
    expect_true(panel->getSelectionDetails(h.gui).find("Needs 4 more mana") != std::string::npos,
                "the action inspector must explain the exact mana shortage");
    const auto details = panel->getSelectionDetails(h.gui);
    const auto costPosition = details.find("Mana cost:");
    expect_true(costPosition != std::string::npos && details.find("Mana cost:", costPosition + 1) == std::string::npos,
                "the action inspector must show its authoritative mana cost exactly once");
    action->setManaCost(-1);
    const auto invalid = panel->getSelectionDetails(h.gui);
    expect_true(invalid.find("Invalid mana cost") != std::string::npos &&
                    invalid.find("Available in combat") == std::string::npos,
                "the inspector must not present a rejected negative-cost action as playable");
    panel->cancel();
    panel->executeSelectedAction(h.gui);
    expect_true(panel->isCancelled(), "an explicit action must not revive a cancelled encounter");
}

enum class PendingStrikeChange {
    None,
    ReplaceOpponent,
    LoseAction,
    LoseMana,
    ClosePanel,
    ChangeRoster,
    ReplaceController
};
void testCombatCommitsTheConfirmedTarget(PendingStrikeChange change) {
    struct Strike : CInteraction {
        int uses = 0;
        std::weak_ptr<CCreature> hit;
        void performAction(std::shared_ptr<CCreature>, std::shared_ptr<CCreature> target) override {
            ++uses;
            hit = target;
        }
    };
    ManagementHarness h;
    h.game->getObjectHandler()->registerConfig("fightPanel", CJsonUtil::from_string(R"({"class":"CGameFightPanel"})"));
    auto enemy = [&](const std::string &name) {
        auto creature = std::make_shared<CCreature>();
        creature->setGame(h.game);
        creature->setName(name);
        creature->setBaseStats(h.player->getBaseStats());
        creature->setHp(creature->getHpMax());
        h.map->addObject(creature);
        return creature;
    };
    auto first = enemy("firstTarget");
    auto second = enemy("secondTarget");
    auto controller = std::make_shared<CPlayerFightController>();
    h.player->setFightController(controller);
    auto action = std::make_shared<Strike>();
    action->setGame(h.game);
    action->setName("confirmedStrike");
    h.player->addAction(action);
    controller->start(h.player, first);
    controller->setOpponents(h.player, {first, second});
    auto panel = vstd::cast<CGameFightPanel>(h.gui->findChild("CGameFightPanel"));
    expect_true(panel != nullptr, "a registered encounter must open its selection panel");
    if (!panel)
        return;

    auto task = h.game->getContext()->spawnTask(controller->controlAsync(h.player, first));
    auto loop = vstd::event_loop<>::instance();
    loop->runReady();
    expect_true(!task.finished(), "combat must wait for an explicit action");
    panel->enemiesCallback(h.gui, 1, second);
    panel->interactionsCallback(h.gui, 0, action);
    panel->executeSelectedAction(h.gui);
    panel->enemiesCallback(h.gui, 0, first);
    panel->executeSelectedAction(h.gui);
    if (change == PendingStrikeChange::ReplaceOpponent) {
        h.map->removeObject(second);
        enemy("secondTarget");
    } else if (change == PendingStrikeChange::LoseAction) {
        h.player->setActions({});
    } else if (change == PendingStrikeChange::LoseMana) {
        action->setManaCost(h.player->getMana() + 1);
    } else if (change == PendingStrikeChange::ClosePanel) {
        panel->close();
    } else if (change == PendingStrikeChange::ChangeRoster) {
        controller->setOpponents(h.player, {first});
    } else if (change == PendingStrikeChange::ReplaceController) {
        h.player->setFightController(std::make_shared<CPlayerFightController>());
    }

    for (int i = 0; i < 32 && !task.finished(); ++i)
        loop->runReady();
    expect_true(task.finished(), "headless execution must finish without waiting for animation frames");
    if (task.finished()) {
        try {
            const bool used = task.get();
            if (change == PendingStrikeChange::None)
                expect_true(used && action->uses == 1 && action->hit.lock() == second,
                            "execute must bind the action and current enemy together exactly once");
            else
                expect_true(!used && action->uses == 0, "a stale action or opponent must never commit a strike");
        } catch (const std::exception &error) {
            expect_true(false, error.what());
        }
    }
    controller->end(h.player, first);
}

void testAbilityInspectionExplainsTargetingAndCurrentAvailabilityWithoutExecuting() {
    expect_true(CTooltipHandler::buildAbilityDetails(nullptr, nullptr).empty(),
                "missing ability inspection must fail closed without an actor");
    struct CountingInteraction : CInteraction {
        int executions = 0;
        void performAction(std::shared_ptr<CCreature>, std::shared_ptr<CCreature>) override { ++executions; }
    };
    const struct {
        bool selfTarget;
        bool legacyBuff;
        const char *targeting;
        const char *combatTarget;
    } cases[] = {{true, false, "Targeting: Yourself", "Target: Yourself"},
                 {false, true, "Targeting: Yourself", "Target: Yourself"},
                 {false, false, "Targeting: One enemy", "Target: Ash sentinel"}};
    for (const auto &testCase : cases) {
        ManagementHarness h;
        auto weapon = std::make_shared<CWeapon>();
        weapon->setGame(h.game);
        weapon->setName("abilityInspectionWeapon");
        weapon->getBonus()->setStrength(2);
        h.player->addItem(weapon);
        h.player->equipItem("0", weapon);
        h.potion("abilityInspectionPotion");
        auto action = std::make_shared<CountingInteraction>();
        action->setGame(h.game);
        action->setName("inspectedWard");
        action->setLabel("Inspected ward");
        action->setDescription("Creates a protective barrier for three turns.");
        action->setManaCost(17);
        action->setSelfTarget(testCase.selfTarget);
        if (testCase.legacyBuff) {
            auto effect = std::make_shared<CEffect>();
            effect->addTag(CTag::Buff);
            action->setEffect(effect);
        }
        h.player->setActions({action});
        h.player->setMana(17);
        auto character = std::make_shared<CGameCharacterPanel>();
        character->interactionsCallback(h.gui, 0, action);
        auto combat = std::make_shared<CGameFightPanel>();
        auto enemy = std::make_shared<CCreature>();
        enemy->setGame(h.game);
        enemy->setName("abilityInspectionEnemy");
        enemy->setLabel("Ash sentinel");
        enemy->getBaseStats()->setStamina(10);
        enemy->setHp(enemy->getHpMax());
        combat->setEnemy(enemy);
        combat->interactionsCallback(h.gui, 0, action);
        const auto hpBefore = h.player->getHp();
        const auto enemyHpBefore = enemy->getHp();
        const auto statsBefore = h.player->getStats()->modifier();
        const auto equipmentBefore = h.player->getEquipped();
        const auto inventoryBefore = h.player->getItems();
        const auto turnBefore = h.map->getTurn();
        auto expectReadOnly = [&](int mana) {
            expect_true(action->executions == 0 && h.player->getHp() == hpBefore && h.player->getMana() == mana &&
                            enemy->getHp() == enemyHpBefore && h.player->getStats()->modifier() == statsBefore &&
                            h.player->getEquipped() == equipmentBefore && h.player->getItems() == inventoryBefore &&
                            h.map->getTurn() == turnBefore,
                        "ability inspection must not execute, advance turns, or alter resources, stats, or equipment");
            expect_true(combat->getEnemy() == enemy && combat->interactionsSelect(h.gui, 0, action),
                        "reading an ability must retain the selected combat action and actual enemy");
        };
        auto expectOnce = [](const std::string &text, const std::string &value, const char *message) {
            const auto position = text.find(value);
            expect_true(position != std::string::npos && text.find(value, position + value.size()) == std::string::npos,
                        message);
        };
        for (const auto &text : {CTooltipHandler::buildTooltip(action), character->getAbilityDetails(h.gui),
                                 combat->getSelectionDetails(h.gui)}) {
            expectOnce(text, action->getDescription(), "every ability inspector must retain its authored effect once");
            expectOnce(text, "Mana cost: 17", "every ability inspector must show authoritative mana cost exactly once");
            expectOnce(text, testCase.targeting,
                       "ability inspectors must explain explicit, legacy-buff, and opponent targeting consistently");
        }
        const auto ready = character->getAbilityDetails(h.gui);
        expect_true(CTooltipHandler::buildAbilityDetails(action, nullptr) == CTooltipHandler::buildTooltip(action),
                    "an ability without an actor must show only metadata without guessing availability");
        expect_true(ready.find("Available in combat") != std::string::npos && ready.find("Needs ") == std::string::npos,
                    "an owned ability at its exact mana cost must be described as available in combat");
        expect_true(combat->getSelectionDetails(h.gui).find(testCase.combatTarget) != std::string::npos,
                    "the combat preview must retain its actual target alongside the shared targeting explanation");
        expectReadOnly(17);

        h.player->setMana(14);
        for (int reading = 0; reading < 3; ++reading) {
            for (const auto &text : {character->getAbilityDetails(h.gui), combat->getSelectionDetails(h.gui)}) {
                expectOnce(text, "Needs 3 more mana",
                           "both ability views must show the current exact mana shortage once");
                expect_true(text.find("Available in combat") == std::string::npos,
                            "an unaffordable ability must not retain stale ready wording");
            }
        }
        expectReadOnly(14);

        h.player->setMana(17);
        expect_true(character->getAbilityDetails(h.gui).find("Available in combat") != std::string::npos,
                    "replenishing mana must update availability without reselecting the ability");
        h.player->setHp(0);
        expect_true(character->getAbilityDetails(h.gui).find("Unavailable: You are defeated.") != std::string::npos,
                    "a defeated hero must not retain ready wording even with sufficient mana");
        h.player->setMana(0);
        expect_true(character->getAbilityDetails(h.gui).find("Unavailable: You are defeated.") != std::string::npos,
                    "defeat must take precedence over a mana shortage");
        h.player->setMana(17);
        h.player->setHp(hpBefore);
        h.player->setActions({});
        expect_true(h.player->getEffectiveInteractions().empty(),
                    "the removed-ability fixture must have no owned actions");
        for (const auto &text : {character->getAbilityDetails(h.gui), combat->getSelectionDetails(h.gui)}) {
            expect_true(text.find("no longer available") != std::string::npos &&
                            text.find("Available in combat") == std::string::npos,
                        "a removed ability must remain inspectable while clearly reporting its current unavailability");
        }
        expectReadOnly(17);
        h.player->setMana(0);
        for (const auto &text : {character->getAbilityDetails(h.gui), combat->getSelectionDetails(h.gui)}) {
            expect_true(text.find("no longer available") != std::string::npos &&
                            text.find("Needs ") == std::string::npos,
                        "a removed ability must explain lost ownership before an irrelevant mana shortage");
        }
        expectReadOnly(0);
    }
}

void testCombatLogIsBoundedOrderedAndReadOnly() {
    ManagementHarness h;
    h.game->getObjectHandler()->registerConfig("infoPanel", CJsonUtil::from_string(R"({
        "class":"CGameTextPanel","properties":{"layout":{"class":"CLayout",
        "properties":{"x":"20","y":"20","w":"860","h":"620"}}}})"));
    for (int index = 0; index < 70; ++index)
        CFightHandler::recordCombatStatus(h.map, "Event " + std::to_string(index) + ": " + std::string(100, 'x'));
    const auto history = CFightHandler::getCombatHistory(h.map);
    expect_true(history.size() == CFightHandler::CombatHistoryLimit && history.front().starts_with("Event 6:") &&
                    history.back().starts_with("Event 69:"),
                "combat history must retain the newest 64 exact events in chronological order");
    h.map->setNumericProperty("combatRound", 21);
    auto panel = std::make_shared<CGameFightPanel>();
    panel->setGame(h.game);
    panel->setTypeId("fightPanel");
    panel->setCloseable(false);
    auto layout = std::make_shared<CLayout>();
    layout->setRect(0, 0, 900, 700);
    panel->setLayout(layout);
    auto button = std::make_shared<CButton>();
    button->setGame(h.game);
    button->setText("Combat log [L]");
    button->setClick("showCombatLog");
    auto buttonLayout = std::make_shared<CLayout>();
    buttonLayout->setRect(24, 600, 270, 60);
    button->setLayout(buttonLayout);
    panel->addChild(button);
    h.gui->pushChild(panel);
    auto item = h.potion("logInspectedItem");
    panel->itemsCallback(h.gui, 0, item);
    h.gui->focusWidget(button);
    const auto turn = h.map->getTurn();
    const auto mana = h.player->getMana();
    const auto hp = h.player->getHp();
    const auto status = panel->getCombatStatus(h.gui);
    expect_true(status.starts_with("Round 21\nEvent 69:"), "the current status must retain the authoritative round");
    for (int frame = 0; frame < 4; ++frame) {
        panel->renderCombatStatus(h.gui, CUtil::rect(0, 0, 700, 100), 0);
        panel->getCombatLog(h.gui);
    }
    expect_true(CFightHandler::getCombatHistory(h.map) == history,
                "redrawing and reading combat history must never append duplicate events");

    auto key = [&](SDL_Keycode code, bool repeat = false) {
        SDL_Event event{};
        event.type = SDL_EVENT_KEY_DOWN;
        event.key.key = code;
        event.key.repeat = repeat;
        h.gui->event(&event);
        if (!repeat) {
            event.type = SDL_EVENT_KEY_UP;
            h.gui->event(&event);
        }
    };
    SDL_Event enter{};
    enter.type = SDL_EVENT_KEY_DOWN;
    enter.key.key = SDLK_RETURN;
    h.gui->event(&enter);
    auto reader = vstd::cast<CGameTextPanel>(h.gui->findChild("CGameTextPanel"));
    expect_true(reader && reader->getTitle() == "Combat log", "keyboard activation must open the shared log reader");
    if (!reader)
        return;
    expect_true(reader->getText().size() > 4096 && reader->getText().find("Event 69:") != std::string::npos,
                "the scrollable combat reader must receive complete history beyond 4096 bytes");
    enter.key.repeat = 1;
    h.gui->event(&enter);
    expect_true(reader->isAttachedToGui(h.gui), "the opening activation cannot also dismiss the combat reader");
    enter.type = SDL_EVENT_KEY_UP;
    h.gui->event(&enter);
    panel->showCombatLog(h.gui);
    expect_true(h.gui->getChildren().size() == 2, "repeated log opening must not stack duplicate readers");
    std::static_pointer_cast<CGamePanel>(reader)->renderObject(h.gui, reader->getLayout()->getRect(reader), 0);
    key(SDLK_PAGEDOWN);
    key(SDLK_ESCAPE);
    expect_true(!reader->isAttachedToGui(h.gui) && h.gui->isFocused(button.get()) && !panel->isCancelled(),
                "closing the log must restore combat focus without cancelling the encounter");
    expect_true(h.map->getTurn() == turn && h.player->getMana() == mana && h.player->getHp() == hp &&
                    h.player->hasInInventory(item) && panel->itemsSelect(h.gui, 0, item) &&
                    CFightHandler::getCombatHistory(h.map) == history && panel->getCombatStatus(h.gui) == status,
                "reading and cancelling combat history must preserve turns, resources, selection and status");

    SDL_Event click{};
    click.type = SDL_EVENT_MOUSE_BUTTON_DOWN;
    click.button.button = SDL_BUTTON_LEFT;
    click.button.x = 60;
    click.button.y = 620;
    h.gui->event(&click);
    click.type = SDL_EVENT_MOUSE_BUTTON_UP;
    h.gui->event(&click);
    reader = vstd::cast<CGameTextPanel>(h.gui->findChild("CGameTextPanel"));
    expect_true(reader != nullptr, "the visible Combat log control must also work with the mouse");
    key(SDLK_ESCAPE);
    auto search = std::make_shared<CListView>();
    search->setGame(h.game);
    search->setRows(true);
    search->setSearchable(true);
    search->setCollection("itemsCollection");
    auto searchLayout = std::make_shared<CLayout>();
    searchLayout->setRect(24, 180, 400, 250);
    search->setLayout(searchLayout);
    panel->addChild(search);
    h.gui->focusWidget(search);
    key(SDLK_SLASH);
    key(SDLK_L);
    SDL_Event textInput{};
    textInput.type = SDL_EVENT_TEXT_INPUT;
    textInput.text.text = "l";
    h.gui->event(&textInput);
    expect_true(search->isSearching() && search->getViewState().query == "l" && !h.gui->findChild("CGameTextPanel"),
                "typing l into combat search must not trigger the log shortcut");
    key(SDLK_ESCAPE);
    h.gui->focusWidget(button);
    key(SDLK_L);
    reader = vstd::cast<CGameTextPanel>(h.gui->findChild("CGameTextPanel"));
    expect_true(reader != nullptr, "the L shortcut must open the combat log");
    auto nextMap = std::make_shared<CMap>();
    nextMap->setGame(h.game);
    h.game->setMap(nextMap);
    expect_true(!panel->isAttachedToGui(h.gui) && (!reader || !reader->isAttachedToGui(h.gui)) &&
                    CFightHandler::getCombatHistory(nextMap).empty(),
                "scene transitions must dismiss the old combat reader and show no previous-map history");
    expect_true(CFightHandler::getCombatHistory(h.map) == history && h.map->getNumericProperty("combatRound") == 21,
                "panel teardown must not erase encounter history or its authoritative round");
    CFightHandler::resetCombatHistory(h.map);
    expect_true(CFightHandler::getCombatHistory(h.map).empty() && h.map->getNumericProperty("combatRound") == 0,
                "starting another encounter must reset the retained history and round");
}

void testTradeInspectionAndExactQuantities() {
    ManagementHarness h;
    auto panel = std::make_shared<CGameTradePanel>();
    auto market = std::make_shared<CMarket>();
    market->setBuy(50);
    market->setSell(100);
    panel->setMarket(market);
    expect_true(!panel->inventorySelect(h.gui, 0, nullptr) && !panel->marketSelect(h.gui, 0, nullptr),
                "empty trade rows must never be highlighted as inspected items");
    auto first = h.potion("tradePotionOne");
    auto second = h.potion("tradePotionTwo");
    panel->inventoryCallback(h.gui, 0, first);
    panel->inventoryCallback(h.gui, 0, first);
    expect_true(panel->getTotalSellCost() == 0, "trade inspection must not add a whole stack to sale");
    panel->addSelectedForSale(h.gui);
    expect_true(panel->getTotalSellCost() == market->getBuyCost(first), "Add to sale must add exactly one copy");
    expect_true(panel->getTradeSummary(h.gui).find("(1 item)") != std::string::npos,
                "a single-item transaction must use singular item wording");
    panel->addSelectedForSale(h.gui);
    expect_true(panel->getTotalSellCost() == market->getBuyCost(first) + market->getBuyCost(second),
                "a second Add action must add the second exact copy");
    expect_true(panel->getTradeSummary(h.gui).find("(2 items)") != std::string::npos,
                "multiple-item transactions must retain plural wording");
    expect_true(panel->getTradeSummary(h.gui).find("Sale total: " + std::to_string(panel->getTotalSellCost())) !=
                        std::string::npos &&
                    panel->getTradeSummary(h.gui).find(
                        "Gold after sale: " + std::to_string(h.player->getGold() + panel->getTotalSellCost())) !=
                        std::string::npos,
                "the pending sale must show the exact total and resulting balance before confirmation");
    panel->addSelectedForSale(h.gui);
    expect_true(panel->getTradeSummary(h.gui).find("No more sellable copies") != std::string::npos,
                "exhausted stacks must explain why another copy cannot be added");
    panel->clearSelection(h.gui);
    expect_true(panel->getTotalSellCost() == 0, "Clear must reset the pending transaction without selling");
    expect_true(h.player->hasInInventory(first) && h.player->hasInInventory(second),
                "selection changes must preserve ownership");
    auto stock = std::make_shared<CWeapon>();
    stock->setName("merchantWeapon");
    stock->setTypeId("merchantWeapon");
    stock->setLabel("Iron blade");
    stock->setDescription(std::string(800, 'x'));
    market->add(stock);
    panel->marketCallback(h.gui, 0, stock);
    expect_true(panel->getTotalBuyCost() == 0, "merchant inspection must not add a purchase");
    panel->addSelectedForPurchase(h.gui);
    expect_true(panel->getTotalBuyCost() == market->getSellCost(stock),
                "Add to purchase must show the authoritative price");
    expect_true(panel->getTradeSummary(h.gui).find("more gold") != std::string::npos,
                "an unaffordable basket must expose its shortage before purchase");
    const auto summary = panel->getTradeSummary(h.gui);
    expect_true(summary.find("Buy price:") < summary.find(stock->getDescription()) &&
                    summary.find("Purchase total:") < summary.find(stock->getDescription()) &&
                    summary.find("more gold") < summary.find(stock->getDescription()),
                "prices, totals and requirements must appear before long item prose");
    market->remove(stock);
    panel->finalizeBuy(h.gui);
    expect_true(panel->getTradeSummary(h.gui).find("selected items changed") != std::string::npos,
                "removed merchant stock must reject a stale basket before opening confirmation");
    panel->clearSelection(h.gui);
    panel->inventoryCallback(h.gui, 0, first);
    panel->addSelectedForSale(h.gui);
    first->addTag(CTag::Quest);
    second->addTag(CTag::Quest);
    panel->finalizeSell(h.gui);
    expect_true(panel->getTradeSummary(h.gui).find("selected items changed") != std::string::npos,
                "items that become protected must reject stale sale selections");
    expect_true(h.player->hasInInventory(first) && !market->getItems().count(first),
                "a rejected sale must preserve item ownership");
}

template <class Panel> void testItemUseDoesNotReenterAnotherSelection() {
    struct ReentrantPotion : CPotion {
        std::function<void()> use;
        void onUse(std::shared_ptr<CGameEvent>) override { use(); }
    };
    ManagementHarness h;
    auto panel = std::make_shared<Panel>();
    panel->setGame(h.game);
    h.gui->pushChild(panel);
    auto first = std::make_shared<ReentrantPotion>();
    first->setGame(h.game);
    first->setName("firstPotion");
    h.player->addItem(first);
    auto second = h.potion("secondPotion");
    auto selectAndUse = [&](int index, const auto &item) {
        if constexpr (std::same_as<Panel, CGameFightPanel>) {
            panel->itemsCallback(h.gui, index, item);
            panel->useSelectedItem(h.gui);
        } else {
            panel->inventoryCallback(h.gui, index, item);
            panel->useSelected(h.gui);
        }
    };
    first->use = [&] { selectAndUse(1, second); };
    selectAndUse(0, first);
    vstd::event_loop<>::instance()->runUntilIdle();
    expect_true(!h.player->hasInInventory(first) && h.player->hasInInventory(second),
                "a suspended use must not consume a replacement selection during its own callback");
    if constexpr (std::same_as<Panel, CGameFightPanel>)
        panel->useSelectedItem(h.gui);
    else
        panel->useSelected(h.gui);
    vstd::event_loop<>::instance()->runUntilIdle();
    expect_true(!h.player->hasInInventory(second), "a new use must be accepted after the previous use finishes");
}

enum class QuoteChange { SubstituteItem, ClosePanel, ChangeGeneration, ChangeGold, ChangePrice, CancelThenRetry };

void testTradeConfirmationOwnsItsQuote(bool sale, QuoteChange change) {
    ManagementHarness h;
    h.game->getObjectHandler()->registerConfig("questionPanel",
                                               std::make_shared<json>(json{{"class", "CGameQuestionPanel"}}));
    h.player->setGold(10000);
    auto panel = std::make_shared<CGameTradePanel>();
    panel->setGame(h.game);
    h.gui->pushChild(panel);
    auto market = std::make_shared<CMarket>();
    market->setBuy(50);
    market->setSell(100);
    panel->setMarket(market);
    auto makeItem = [&](const std::string &name) {
        auto item = std::make_shared<CWeapon>();
        item->setGame(h.game);
        item->setName(name);
        item->setTypeId(name);
        item->setLabel(name);
        if (sale)
            h.player->addItem(item);
        else
            market->add(item);
        return item;
    };
    auto first = makeItem("firstBlade");
    auto second = makeItem("secondBlade");
    auto select = [&](const std::shared_ptr<CItem> &item) {
        panel->clearSelection(h.gui);
        if (sale) {
            panel->inventoryCallback(h.gui, 0, item);
            panel->addSelectedForSale(h.gui);
        } else {
            panel->marketCallback(h.gui, 0, item);
            panel->addSelectedForPurchase(h.gui);
        }
    };
    auto start = [&] {
        return h.game->getContext()->spawnTask(sale ? panel->finalizeSellAsync(h.gui) : panel->finalizeBuyAsync(h.gui));
    };
    auto accept = [&] {
        int questions = 0;
        for (const auto &child : h.gui->getChildren()) {
            if (auto question = vstd::cast<CGameQuestionPanel>(child)) {
                ++questions;
                question->clickYes(h.gui);
            }
        }
        expect_true(questions == 1, "only one confirmation can own a trade panel");
    };
    auto settle = [](const vstd::task_handle<void> &task) {
        for (int i = 0; i < 32 && !task.finished(); ++i)
            vstd::event_loop<>::instance()->runReady();
        expect_true(task.finished(), "confirmation and its cleanup must finish within a bounded number of snapshots");
        if (task.finished())
            task.get();
    };
    auto unchanged = [&] {
        expect_true(h.player->getGold() == (change == QuoteChange::ChangeGold ? 10001 : 10000) &&
                        h.player->hasInInventory(first) == sale && h.player->hasInInventory(second) == sale &&
                        market->getItems().contains(first) != sale && market->getItems().contains(second) != sale,
                    "an expired quote must preserve exact stock, player items and gold");
    };

    if (change != QuoteChange::CancelThenRetry) {
        select(first);
        auto pending = start();
        if (change == QuoteChange::SubstituteItem)
            select(second);
        else if (change == QuoteChange::ClosePanel)
            panel->close();
        else if (change == QuoteChange::ChangeGeneration)
            h.game->getContext()->advanceTransitionGeneration();
        else if (change == QuoteChange::ChangeGold)
            h.player->addGold(1);
        else if (sale)
            market->setBuy(0);
        else
            market->setSell(0);
        accept();
        settle(pending);
        unchanged();
        return;
    }

    select(first);
    auto cancelled = start();
    cancelled.requestStop();
    for (int i = 0; i < 32 && !cancelled.finished(); ++i)
        vstd::event_loop<>::instance()->runReady();
    expect_true(cancelled.finished() && h.gui->getChildren().size() == 1,
                "cancelling a trade must release both its modal and its guard");
    unchanged();

    select(first);
    auto approved = start();
    auto duplicate = start();
    accept();
    settle(approved);
    settle(duplicate);
    const int delta = sale ? market->getBuyCost(first) : -market->getSellCost(first);
    expect_true(h.player->getGold() == 10000 + delta && h.player->hasInInventory(first) != sale &&
                    h.player->hasInInventory(second) == sale && market->getItems().contains(first) == sale,
                "a retry commits only the confirmed instance and charges the approved amount once");
}

void testCharacterIdentityAndSignedItemDetails() {
    ManagementHarness h;
    auto panel = std::make_shared<CGameCharacterPanel>();
    auto sheet = std::make_shared<CMapStringString>();
    sheet->setValues({{"Race", "getRaceId"}, {"Class", "getPlayerClassId"}});
    panel->setCharSheet(sheet);
    h.player->setTypeId("Warrior");
    h.player->setLabel("Warrior");
    auto lines = panel->buildCharacterSheetLines(h.player);
    expect_true(std::count_if(lines.begin(), lines.end(), [](const auto &row) { return row.first == "Race"; }) == 1,
                "character identity must contain exactly one race row");
    expect_true(std::count_if(lines.begin(), lines.end(), [](const auto &row) { return row.first == "Class"; }) == 1,
                "character identity must contain exactly one class row");
    auto item = std::make_shared<CItem>();
    item->setLabel("Burdened relic");
    item->getBonus()->setStrength(-3);
    item->getBonus()->setArmor(2);
    item->setCoveredSlots({"1", "2"});
    auto tooltip = CTooltipHandler::buildTooltip(item);
    expect_true(tooltip.find("-3") != std::string::npos && tooltip.find("+2") != std::string::npos,
                "item inspection must show penalties and bonuses with their signs");
    expect_true(tooltip.find("3 equipment slots") != std::string::npos,
                "combined artifact occupancy must be explained");
    expect_true(CTooltipHandler::buildTooltip(nullptr).empty(), "an expired inspector target must fail closed");
}

void testItemAndCharacterStatLabelsStayConsistentWithoutChangingStats() {
    ManagementHarness h;
    expect_true(CTooltipHandler::getStatLabel("agility") == "Agility" &&
                    CTooltipHandler::getStatLabel("futureBonus") == vstd::camel("futureBonus"),
                "other stat names must keep the existing readable fallback");
    const struct {
        const char *key;
        const char *label;
        int equipped;
        int candidate;
    } stats[] = {{"dmgMin", "Minimum damage", 3, 7},
                 {"dmgMax", "Maximum damage", 9, 4},
                 {"crit", "Critical chance", -2, 3},
                 {"hit", "Hit chance", 6, -1},
                 {"fireResist", "Fire resistance", -4, 2},
                 {"frostResist", "Frost resistance", 5, -3},
                 {"normalResist", "Physical resistance", 7, -2},
                 {"thunderResist", "Thunder resistance", -6, 4},
                 {"shadowResist", "Shadow resistance", 8, -4}};
    auto equipped = std::make_shared<CWeapon>();
    equipped->setGame(h.game);
    equipped->setName("readableEquippedBlade");
    equipped->setLabel("Proven blade");
    auto candidate = std::make_shared<CWeapon>();
    candidate->setGame(h.game);
    candidate->setName("readableCandidateBlade");
    candidate->setLabel("Unfamiliar blade");
    for (const auto &stat : stats) {
        equipped->getBonus()->setNumericProperty(stat.key, stat.equipped);
        candidate->getBonus()->setNumericProperty(stat.key, stat.candidate);
    }
    h.player->addItem(equipped);
    h.player->equipItem("0", equipped);
    h.player->addItem(candidate);
    const auto equippedBefore = equipped->getBonus()->modifier();
    const auto candidateBefore = candidate->getBonus()->modifier();
    const auto playerBefore = h.player->getStats()->modifier();
    const auto inventoryBefore = h.player->getItems();

    auto inventory = std::make_shared<CGameInventoryPanel>();
    inventory->inventoryCallback(h.gui, 0, candidate);
    const auto details = inventory->getSelectionDetails(h.gui);
    const auto tooltip = CTooltipHandler::buildTooltip(candidate);
    auto character = std::make_shared<CGameCharacterPanel>();
    const auto modifiers = character->buildModifierSources(h.player);
    expect_true(details.find("Item bonus changes versus Proven blade:") != std::string::npos,
                "comparison must identify the actual equipped item");
    const auto equipmentStart = modifiers.find("Equipment: Proven blade\n");
    expect_true(equipmentStart != std::string::npos, "modifier inspection must identify the equipped source");
    const auto equipmentText =
        equipmentStart == std::string::npos
            ? std::string()
            : modifiers.substr(equipmentStart, modifiers.find("\n\n", equipmentStart) - equipmentStart);
    auto signedValue = [](int value) { return (value > 0 ? "+" : "") + std::to_string(value); };
    for (const auto &stat : stats) {
        const std::string label = stat.label;
        expect_true(tooltip.find(label + ": " + signedValue(stat.candidate)) != std::string::npos,
                    ("item tooltip must show the readable label and signed bonus for " + label).c_str());
        expect_true(details.find(label + ": " + signedValue(stat.candidate - stat.equipped)) != std::string::npos,
                    ("equipment comparison must show the readable label and signed difference for " + label).c_str());
        expect_true(
            equipmentText.find(label + ": " + signedValue(stat.equipped)) != std::string::npos,
            ("character modifier source must use the same readable label and signed bonus for " + label).c_str());
    }
    expect_true(equipped->getBonus()->modifier() == equippedBefore &&
                    candidate->getBonus()->modifier() == candidateBefore &&
                    h.player->getStats()->modifier() == playerBefore,
                "readable stat inspection must not change item bonuses or composed numeric stats");
    expect_true(h.player->getItems() == inventoryBefore && h.player->getItemAtSlot("0") == equipped &&
                    h.player->hasInInventory(candidate),
                "inspecting comparison and modifier details must not equip or remove either weapon");
}

void testJournalTabsTrackingAndRewardAcknowledgement() {
    ManagementHarness h;
    auto active = std::make_shared<CQuest>();
    active->setName("uiActiveQuest");
    active->setDescription("Find the sealed gate.");
    auto completed = std::make_shared<CQuest>();
    completed->setName("uiCompletedQuest");
    completed->setDescription("Reach the village.");
    h.player->setQuests({active});
    h.player->setCompletedQuests({completed});
    auto journal = std::make_shared<CGameQuestPanel>();
    expect_true(journal->getText(h.gui).find("Find the sealed gate") != std::string::npos,
                "the journal must open on active quests");
    expect_true(journal->getText(h.gui).find("Reach the village") == std::string::npos,
                "completed quests must not crowd the active tab");
    expect_true(journal->questCollection(h.gui)->size() == 1,
                "the journal's left list must contain only the selected tab's quests");
    journal->questCallback(h.gui, 0, active);
    expect_true(journal->getSelectedQuestText(h.gui).find("Find the sealed gate") != std::string::npos,
                "the journal's right detail must inspect the selected quest");
    journal->trackSelectedQuest(h.gui);
    expect_true(h.player->getStringProperty("uiTrackedQuestId") == "uiActiveQuest",
                "the Track action must operate on the selected active quest");
    expect_true(journal->setTrackedQuest(h.gui, "uiActiveQuest"), "an active quest can be tracked");
    expect_true(!journal->setTrackedQuest(h.gui, "uiCompletedQuest"),
                "a completed quest cannot become the tracked objective");
    expect_true(h.player->getStringProperty("uiTrackedQuestId") == "uiActiveQuest",
                "tracking must persist through a save-compatible player property");
    journal->showCompleted(h.gui);
    expect_true(journal->getText(h.gui).find("Reach the village") != std::string::npos,
                "the completed tab must expose completed objectives");
    h.player->setStringProperty("uiDialogueHistory", R"([{"speaker":"Warden","text":"The gate is sealed."}])");
    journal->showHistory(h.gui);
    expect_true(journal->getText(h.gui).find("The gate is sealed") != std::string::npos,
                "history must display recorded dialogue without replaying actions");
    auto rewards = std::make_shared<CGameLootPanel>();
    expect_true(rewards->getRewardsText().find("No items") != std::string::npos, "empty loot must be explicit");
    auto reward = std::make_shared<CItem>();
    reward->setLabel("Ancient seal");
    rewards->setItems({reward});
    expect_true(rewards->getRewardsText().find("Ancient seal") != std::string::npos,
                "rewards must have readable names");
    std::set<std::shared_ptr<CItem>> groupedRewards{reward};
    for (int i = 0; i < 3; ++i) {
        auto scroll = std::make_shared<CItem>();
        scroll->setLabel("Scroll");
        groupedRewards.insert(scroll);
    }
    rewards->setItems(groupedRewards);
    expect_true(rewards->getRewardsText() ==
                    "These rewards will be added to your inventory.\n\n1 x Ancient seal\n3 x Scroll\n",
                "reward receipts must render each distinct label once with its actual quantity");
    rewards->collectRewards(h.gui);
    expect_true(!h.player->hasInInventory(reward),
                "the reward panel must leave granting to the original caller after dismissal");
}

void testDefeatReceiptRecordsActualLossesAfterRecovery(const std::string &mapLabel) {
    ManagementHarness h;
    h.map->setMapName("nouraajd");
    h.map->setLabel(mapLabel);
    auto lost = h.potion("lostPotion");
    auto questItem = h.potion("retainedQuestPotion");
    questItem->addTag(CTag::Quest);
    auto winner = std::make_shared<CCreature>();
    winner->setGame(h.game);
    winner->setName("uiEncounterWinner");
    auto stats = std::make_shared<CStats>();
    stats->setMainStat("stamina");
    stats->setStamina(10);
    winner->setBaseStats(stats);
    winner->setHp(winner->getHpMax());
    h.map->addObject(winner);
    h.player->setHp(0);
    CFightHandler::defeatedCreature(winner, h.player);
    expect_true(h.player->getHp() == 1 && h.player->getCoords() == h.map->getEntry(),
                "defeat receipt must preserve original one-HP entrance recovery");
    expect_true(winner->hasInInventory(lost) && h.player->hasInInventory(questItem),
                "defeat receipt must preserve winner loot and quest-item retention");
    const auto receipt = json::parse(h.player->getStringProperty("uiDefeatReceipt"));
    expect_true(receipt["map"].get<std::string>() == (mapLabel.empty() ? "nouraajd" : mapLabel),
                "the receipt names the actual recovery map while preserving an authored display label");
    expect_true(receipt["lostItemCount"].get<int>() == 1 && receipt["hp"].get<int>() == 1,
                "the receipt must record exact losses and the resolved recovery HP");
    expect_true(receipt["lostItems"].size() == 1 &&
                    receipt["lostItems"][0]["label"].get<std::string>() == lost->getLabel(),
                "the receipt must not invent losses from generated winner loot or retained quest items");
}

void testLongRewardReceiptRendersItsFinalItemWithoutGrantingIt() {
    ManagementHarness h;
    auto rewards = std::make_shared<CGameLootPanel>();
    std::set<std::shared_ptr<CItem>> items;
    for (int i = 0; i < 240; ++i) {
        auto item = std::make_shared<CItem>();
        item->setLabel("Recovered relic " + std::to_string(1000 + i) + " from the forgotten archive");
        items.insert(item);
    }
    auto finalItem = std::make_shared<CItem>();
    finalItem->setLabel("ZZZ Final receipt reward A");
    items.insert(finalItem);
    rewards->setItems(items);
    const auto text = rewards->getRewardsText();
    expect_true(text.size() > 4096 && text.ends_with("1 x ZZZ Final receipt reward A\n"),
                "the long receipt fixture must put its final item beyond the text texture byte limit");
    const auto bounds = CUtil::rect(20, 20, 600, 180);
    rewards->renderRewards(h.gui, bounds, 0);
    const auto turn = h.map->getTurn();
    const auto inventory = h.player->getItems();
    rewards->mouseWheelEvent(h.gui, SDL_EVENT_MOUSE_WHEEL, bounds->x + 1, bounds->y + 1, 0, -1000000);
    auto captureEnding = [&] {
        SDL_SetRenderDrawColor(h.gui->getRenderer(), 0, 0, 0, 255);
        SDL_RenderClear(h.gui->getRenderer());
        rewards->renderRewards(h.gui, bounds, 0);
        std::vector<Uint32> pixels(bounds->w * bounds->h);
        expect_true(readTestPixels(h.gui->getRenderer(), bounds.get(), SDL_PIXELFORMAT_RGBA32, pixels.data(),
                                   bounds->w * sizeof(Uint32)),
                    "the offscreen receipt viewport must be readable for pixel comparison");
        return pixels;
    };
    const auto firstEnding = captureEnding();
    finalItem->setLabel("ZZZ Final receipt reward B");
    const auto changedEnding = captureEnding();
    expect_true(firstEnding != changedEnding,
                "scrolling to the receipt ending must render the actual final item beyond 4096 bytes");
    expect_true(h.map->getTurn() == turn && h.player->getItems() == inventory && rewards->getItems() == items,
                "reading and scrolling a long receipt must neither spend turns nor grant or discard items");
    rewards->collectRewards(h.gui);
    rewards->collectRewards(h.gui);
    expect_true(h.player->getItems() == inventory,
                "repeated receipt acknowledgements must leave the existing caller in charge of granting rewards");
}

void testRewardReceiptKeepsMeasuredHeaderAndContinueVisible() {
    ManagementHarness h;
    const auto originalPreferences = h.gui->getUiPreferences();
    h.gui->setWidth(1280);
    h.gui->setHeight(720);
    h.gui->applyUiPreferences(R"({"uiScale":200,"textScale":200})");
    auto rewards = std::make_shared<CGameLootPanel>();
    rewards->setGame(h.game);
    rewards->setTitle("Rewards");
    auto layout = std::make_shared<CLayout>();
    layout->setRect(180, 94, 920, 532);
    rewards->setLayout(layout);
    h.gui->pushChild(rewards);
    auto receipt = std::make_shared<CWidget>();
    receipt->setStringProperty("render", "renderRewards");
    auto receiptLayout = std::make_shared<CLayout>();
    receiptLayout->setRect(37, 90, 846, 351);
    receipt->setLayout(receiptLayout);
    rewards->addChild(receipt);
    auto proceed = std::make_shared<CButton>();
    proceed->setText("Continue");
    proceed->setStringProperty("click", "collectRewards");
    auto buttonLayout = std::make_shared<CLayout>();
    buttonLayout->setRect(589, 473, 294, 43);
    proceed->setLayout(buttonLayout);
    rewards->addChild(proceed);
    const auto bounds = layout->getRect(rewards);
    rewards->renderObject(h.gui, bounds, 0);
    const auto body = receiptLayout->getRect(receipt);
    const auto action = buttonLayout->getRect(proceed);
    const int labelHeight = h.gui->getTextManager()->measureText("Continue", action->w, "body").second;
    expect_true(body->y > bounds->y + rewards->getShellHeaderHeight(h.gui),
                "enlarged receipt text must start below the measured title and close control");
    expect_true(body->h >= labelHeight && body->y + body->h < action->y,
                "a compact receipt must preserve a scrollable body above its Continue action");
    expect_true(action->h >= labelHeight + UiTheme::scaled(h.gui, 16) && action->y + action->h <= bounds->y + bounds->h,
                "Continue must fit its enlarged label and remain inside the compact reward panel");
    h.gui->applyUiPreferences(originalPreferences);
}

void testCreatureStatusNamesAndDurationsAreInspectable() {
    auto creature = std::make_shared<CCreature>();
    expect_true(CCreatureView::getStatusText(creature) == "No active effects", "empty effects must be explicit");
    auto effect = std::make_shared<CEffect>();
    effect->setLabel("Poisoned");
    effect->setDuration(4);
    effect->setTimeLeft(2);
    creature->setEffects({effect});
    expect_true(CCreatureView::getStatusText(creature).find("Poisoned (2 turns)") != std::string::npos,
                "creature cards must show effect name and remaining duration");
    expect_true(CTooltipHandler::buildTooltip(effect).find("Remaining: 2 turns") != std::string::npos,
                "effect inspection must expose duration independently of the portrait layout");
    auto view = std::make_shared<CCreatureView>();
    expect_true(!view->getCreature(), "detached creature cards must safely handle missing scripts and GUI");
}

void testManagementButtonsExposeAuthoritativeAvailability() {
    ManagementHarness h;
    auto inventory = std::make_shared<CGameInventoryPanel>();
    auto button = [](const std::shared_ptr<CGamePanel> &panel, const std::string &action) {
        auto widget = std::make_shared<CButton>();
        widget->setClick(action);
        panel->addChild(widget);
        return widget;
    };
    auto use = button(inventory, "useSelected");
    auto equip = button(inventory, "equipSelected");
    auto unequip = button(inventory, "unequipSelected");
    const auto rect = CUtil::rect(0, 0, 1200, 900);
    inventory->renderObject(h.gui, rect, 0);
    expect_true(!use->getEnabled() && !equip->getEnabled() && !unequip->getEnabled(),
                "empty inventory selection must disable all three item actions");
    auto potion = h.potion("availabilityPotion");
    inventory->inventoryCallback(h.gui, 0, potion);
    expect_true(use->getEnabled(), "selection must update button availability before the next rendered frame");
    inventory->renderObject(h.gui, rect, 0);
    expect_true(use->getEnabled() && !equip->getEnabled(), "an injured player's potion must enable only Use");
    h.player->setHp(h.player->getHpMax());
    inventory->renderObject(h.gui, rect, 0);
    expect_true(!use->getEnabled() && inventory->getSelectionDetails(h.gui).find("Health is full") != std::string::npos,
                "full health must disable potion use and explain its restriction");
    h.player->setHp(h.player->getHpMax() - 1);
    potion->addTag(CTag::Quest);
    inventory->renderObject(h.gui, rect, 0);
    expect_true(!use->getEnabled(), "quest protection must disable use even when the resource is depleted");
    potion->setBoolProperty("plugin_questUsable", true);
    inventory->renderObject(h.gui, rect, 0);
    expect_true(use->getEnabled() && !equip->getEnabled() && !inventory->inventoryDragStart(h.gui, 0, potion),
                "a usable quest item must opt in only to Use");
    expect_true(inventory->getSelectionDetails(h.gui).find("delivery") != std::string::npos,
                "using a delivery item should explain the trade-off");

    auto weapon = std::make_shared<CWeapon>();
    weapon->setGame(h.game);
    weapon->setName("availabilityBlade");
    h.player->addItem(weapon);
    inventory->inventoryCallback(h.gui, 0, weapon);
    inventory->renderObject(h.gui, rect, 0);
    expect_true(equip->getEnabled(), "compatible bag equipment must enable Equip");
    weapon->addTag(CTag::Quest);
    inventory->renderObject(h.gui, rect, 0);
    expect_true(!equip->getEnabled() && !inventory->inventoryDragStart(h.gui, 0, weapon),
                "ordinary quest equipment must remain protected");
    weapon->setBoolProperty("plugin_questEquippable", true);
    inventory->renderObject(h.gui, rect, 0);
    expect_true(equip->getEnabled() && !use->getEnabled() && inventory->inventoryDragStart(h.gui, 0, weapon),
                "wearable quest rewards should allow equipping without enabling Use");
    inventory->equipSelected(h.gui);
    inventory->renderObject(h.gui, rect, 0);
    expect_true(h.player->hasEquipped(weapon) && unequip->getEnabled(),
                "uncursed wearable quest rewards should be removable");
    weapon->addTag(CTag::Cursed);
    inventory->renderObject(h.gui, rect, 0);
    expect_true(!unequip->getEnabled(), "cursed equipment must visibly disable Unequip");

    auto fight = std::make_shared<CGameFightPanel>();
    auto execute = button(fight, "executeSelectedAction");
    auto useCombat = button(fight, "useSelectedItem");
    fight->renderObject(h.gui, rect, 0);
    expect_true(!execute->getEnabled() && !useCombat->getEnabled(), "unselected combat actions must be disabled");
    auto action = std::make_shared<CInteraction>();
    action->setManaCost(h.player->getMana() + 1);
    fight->interactionsCallback(h.gui, 0, action);
    fight->renderObject(h.gui, rect, 0);
    expect_true(!execute->getEnabled(), "unaffordable combat actions must remain disabled");

    auto enemy = std::make_shared<CCreature>();
    enemy->setGame(h.game);
    enemy->setHp(10);
    fight->setEnemy(enemy);
    action->setGame(h.game);
    action->setTypeId("unitConditionalAction");
    action->setManaCost(0);
    action->setBoolProperty("requiresWeapon", true);
    h.player->addAction(action);
    fight->interactionsCallback(h.gui, 0, action);
    fight->renderObject(h.gui, rect, 0);
    expect_true(execute->getEnabled(), "a weapon must enable its attack");
    weapon->removeTag(CTag::Cursed);
    h.player->equipItem("0", nullptr);
    fight->renderObject(h.gui, rect, 0);
    expect_true(!execute->getEnabled() && fight->getSelectionDetails(h.gui).find("Equip a weapon") != std::string::npos,
                "disarming must disable Strike and explain the missing weapon");

    auto buff = std::make_shared<CEffect>();
    buff->setTypeId("unitBarrier");
    action->setBoolProperty("requiresWeapon", false);
    action->setBoolProperty("preventEffectRecast", true);
    action->setSelfTarget(true);
    action->setEffect(buff);
    auto active = std::make_shared<CEffect>();
    active->setTypeId("unitBarrier");
    h.player->addEffect(active);
    fight->renderObject(h.gui, rect, 0);
    expect_true(!execute->getEnabled() && fight->getSelectionDetails(h.gui).find("already active") != std::string::npos,
                "the panel must explain why a matching active effect prevents recasting");
    h.player->removeEffect(active);
    fight->renderObject(h.gui, rect, 0);
    expect_true(execute->getEnabled(), "expiry must re-enable casting without another selection");

    auto trade = std::make_shared<CGameTradePanel>();
    auto addSale = button(trade, "addSelectedForSale");
    auto reviewSale = button(trade, "finalizeSell");
    auto reviewPurchase = button(trade, "finalizeBuy");
    trade->renderObject(h.gui, rect, 0);
    expect_true(!addSale->getEnabled() && !reviewSale->getEnabled() && !reviewPurchase->getEnabled(),
                "empty transaction selections must disable add and review controls");
    auto market = std::make_shared<CMarket>();
    market->setBuy(50);
    market->setSell(100);
    trade->setMarket(market);
    auto sale = h.potion("availabilitySale");
    trade->inventoryCallback(h.gui, 0, sale);
    expect_true(addSale->getEnabled(), "selecting stock must enable Add before another input event arrives");
    trade->renderObject(h.gui, rect, 0);
    expect_true(addSale->getEnabled() && !reviewSale->getEnabled(),
                "inspection must enable Add without enabling Review");
    trade->addSelectedForSale(h.gui);
    trade->renderObject(h.gui, rect, 0);
    expect_true(!addSale->getEnabled() && reviewSale->getEnabled(),
                "the final copy must disable Add and enable Review");

    trade->clearSelection(h.gui);
    auto addPurchase = button(trade, "addSelectedForPurchase");
    for (const auto *name : {"merchantCopyA", "merchantCopyB"}) {
        auto stock = std::make_shared<CWeapon>();
        stock->setName(name);
        stock->setTypeId("merchantBlade");
        market->add(stock);
    }
    const auto stock = market->getItems();
    const auto &first = *stock.begin();
    const auto &second = *stock.rbegin();
    first->setPower(1);
    second->setPower(3);
    trade->marketCallback(h.gui, 1, second);
    expect_true(addPurchase->getEnabled(), "the selected merchant copy should be available");
    trade->addSelectedForPurchase(h.gui);
    expect_true(trade->getTotalBuyCost() == market->getSellCost(second) && !addPurchase->getEnabled(),
                "the basket must contain the inspected copy at its own price, exactly once");
    trade->addSelectedForPurchase(h.gui);
    expect_true(trade->getTotalBuyCost() == market->getSellCost(second),
                "repeating Add must not substitute a different copy");
    trade->marketCallback(h.gui, 0, first);
    expect_true(addPurchase->getEnabled(), "another merchant row should remain selectable");
    trade->clearSelection(h.gui);
    first->setPower(-2000);
    trade->marketCallback(h.gui, 0, first);
    trade->addSelectedForPurchase(h.gui);
    expect_true(!addPurchase->getEnabled() && trade->getTotalBuyCost() == 0,
                "a valid sibling must not enable an unpriced merchant row");
    trade->marketCallback(h.gui, 1, second);
    market->remove(second);
    first->setPower(1);
    trade->addSelectedForPurchase(h.gui);
    expect_true(trade->getTotalBuyCost() == 0, "stale selections must never add a sibling in their place");

    expect_true(CTooltipHandler::getSlotLabel("RightHand") == "Right hand" &&
                    CTooltipHandler::getSlotLabel("LeftHand") == "Left hand",
                "equipment presentation must replace internal hand slot names with readable labels");
}

void testCompactCombatantCardsReserveReadableResourceBars() {
    ManagementHarness h;
    const auto originalPreferences = h.gui->getUiPreferences();
    expect_true(h.gui->applyUiPreferences(R"({"uiScale":200,"textScale":200})"),
                "compact combatant fixture must apply enlarged text");
    auto card = std::make_shared<CGameGraphicsObject>();
    auto layout = std::make_shared<CLayout>();
    layout->setRect(24, 208, 1152, 350);
    card->setLayout(layout);
    h.gui->addChild(card);
    auto portrait = std::make_shared<CCreatureView>();
    auto stats = std::make_shared<CStatsGraphicsObject>();
    portrait->setLayout(std::make_shared<CLayout>());
    stats->setLayout(std::make_shared<CLayout>());
    card->addChild(portrait);
    card->addChild(stats);
    CCreatureView::layoutCombatantCard(h.gui, card, h.player);
    const auto portraitRect = portrait->getLayout()->getRect(portrait);
    const auto statsRect = stats->getLayout()->getRect(stats);
    const auto cardRect = card->getLayout()->getRect(card);
    const int lineHeight = h.gui->getTextManager()->measureText("HP 999 / 999", 0, "small").second;
    expect_true(statsRect->h / 3 >= lineHeight && lineHeight > 0,
                "each HP, mana and XP bar must fit the current rendered text height at 200 percent");
    expect_true(portraitRect->x + portraitRect->w <= statsRect->x && portraitRect->h == cardRect->h,
                "a short wide card must place its portrait beside resource bars");
    expect_true(statsRect->y >= cardRect->y && statsRect->y + statsRect->h <= cardRect->y + cardRect->h,
                "compact resource bars must stay inside the available card height");
    expect_true(h.gui->applyUiPreferences(originalPreferences), "compact combatant test must restore preferences");
}

void testLegacyJournalReflowsWhenOnlyTextScaleChanges() {
    ManagementHarness h;
    const auto original = h.gui->getUiPreferences();
    h.gui->applyUiPreferences(R"({"uiScale":100,"textScale":100})");
    auto quest = std::make_shared<CQuest>();
    quest->setName("longJournalQuest");
    std::string description;
    for (int i = 0; i < 15; ++i) {
        description += "Read the discovered clues and recover the lost amulet.\n";
    }
    quest->setDescription(description + "Final discovered clue.");
    h.player->setQuests({quest});
    auto journal = std::make_shared<CGameQuestPanel>();
    auto layout = std::make_shared<CLayout>();
    layout->setRect(0, 0, 800, 600);
    journal->setLayout(layout);
    journal->getViewportText(h.gui);
    const auto originalMaximum = journal->getScrollMaximum();
    expect_true(originalMaximum > 0, "the journal regression fixture must overflow before scaling");
    h.gui->applyUiPreferences(R"({"uiScale":100,"textScale":200})");
    journal->getViewportText(h.gui);
    expect_true(journal->getScrollMaximum() > originalMaximum,
                "changing only text scale must invalidate journal paragraph heights");
    journal->keyboardEvent(h.gui, SDL_EVENT_KEY_DOWN, SDLK_END);
    expect_true(journal->getViewportText(h.gui).find("Final discovered clue") != std::string::npos,
                "the reflowed journal must allow reading its final paragraph");
    const int endOffset = journal->getScrollOffset();
    journal->showCompleted(h.gui);
    journal->getViewportText(h.gui);
    journal->showActive(h.gui);
    journal->getViewportText(h.gui);
    expect_true(journal->getScrollOffset() == endOffset,
                "the legacy journal must retain each tab's reading position when switching tabs");
    h.gui->applyUiPreferences(original);
}

void testJournalHistoryNavigationUsesTheVisibleDetailPane() {
    ManagementHarness h;
    auto journal = std::make_shared<CGameQuestPanel>();
    journal->setGame(h.game);
    auto layout = std::make_shared<CLayout>();
    layout->setRect(0, 0, 1000, 700);
    journal->setLayout(layout);
    for (int i = 0; i < 80; ++i) {
        h.gui->notify("History entry " + std::to_string(i) + ": " +
                      "A discovered road leads onward through the ruined valley. " +
                      "The next clue remains in the journal for later reading.");
    }
    journal->showHistory(h.gui);
    expect_true(journal->getSelectedQuestText(h.gui).size() > 4096,
                "the history fixture must exercise content beyond a single text texture");
    journal->renderSelectedQuest(h.gui, CUtil::rect(450, 100, 440, 180), 0);
    const auto turn = h.map->getTurn();
    journal->keyboardEvent(h.gui, SDL_EVENT_KEY_DOWN, SDLK_PAGEDOWN);
    const int pageOffset = journal->getDetailsScrollOffset();
    expect_true(pageOffset > 0, "Page Down must scroll the visible history pane");
    journal->keyboardEvent(h.gui, SDL_EVENT_KEY_DOWN, SDLK_END);
    const int endOffset = journal->getDetailsScrollOffset();
    expect_true(endOffset > pageOffset, "End must reach the end of the visible history pane");
    journal->keyboardEvent(h.gui, SDL_EVENT_KEY_DOWN, SDLK_DOWN);
    expect_true(journal->getDetailsScrollOffset() == endOffset, "Down must stop at the history's end");
    journal->keyboardEvent(h.gui, SDL_EVENT_KEY_DOWN, SDLK_UP);
    expect_true(journal->getDetailsScrollOffset() > 0 && journal->getDetailsScrollOffset() < endOffset,
                "Up must scroll the visible history pane toward earlier entries");
    journal->keyboardEvent(h.gui, SDL_EVENT_KEY_DOWN, SDLK_HOME);
    expect_true(journal->getDetailsScrollOffset() == 0, "Home must restore the first history viewport");
    journal->keyboardEvent(h.gui, SDL_EVENT_KEY_DOWN, SDLK_UP);
    expect_true(journal->getDetailsScrollOffset() == 0, "Up must stop at the history's beginning");
    journal->keyboardEvent(h.gui, SDL_EVENT_KEY_DOWN, SDLK_DOWN);
    const int lineOffset = journal->getDetailsScrollOffset();
    expect_true(lineOffset > 0 && lineOffset < pageOffset, "Down must move the visible history by a small step");
    journal->keyboardEvent(h.gui, SDL_EVENT_KEY_UP, SDLK_END);
    expect_true(journal->getDetailsScrollOffset() == lineOffset, "key releases must not scroll the history again");
    expect_true(journal->getScrollOffset() == 0 && h.map->getTurn() == turn,
                "detail navigation must leave the legacy viewport and game turn unchanged");
}

void testEnlargedJournalScrollsByWholeLines() {
    ManagementHarness h;
    h.gui->applyUiPreferences(R"({"uiScale":200,"textScale":200})");
    auto journal = std::make_shared<CGameQuestPanel>();
    journal->setGame(h.game);
    auto quest = std::make_shared<CQuest>();
    quest->setGame(h.game);
    quest->setName("journalRoute");
    quest->setDescription("The lost road");
    quest->setObjective("Follow the old road past the tower and read the writing above the northern gate. "
                        "Look for the carved steps and return to the village before nightfall.");
    h.player->setQuests({quest});
    journal->questCallback(h.gui, 0, quest);
    const auto text = h.gui->getTextManager();
    const int width = 660;
    const int line = text->measureText("Ag", width).second;
    const int hint = text->measureText("Scroll: wheel / PgUp / PgDn - 100%", width, "small").second;
    const auto rect = CUtil::rect(30, 40, width, 2 * line + line / 2 + hint + UiTheme::scaled(h.gui, 4));
    const SDL_Rect strip{rect->x, rect->y + 2 * line, rect->w, line / 2};
    auto readStrip = [&] {
        std::vector<Uint32> pixels(strip.w * strip.h);
        expect_true(readTestPixels(h.gui->getRenderer(), &strip, SDL_PIXELFORMAT_RGBA32, pixels.data(),
                                   strip.w * sizeof(Uint32)),
                    "the gap above the journal controls must be readable");
        return pixels;
    };
    SDL_SetRenderDrawColor(h.gui->getRenderer(), 255, 255, 255, 255);
    SDL_RenderClear(h.gui->getRenderer());
    const auto paper = readStrip();
    journal->renderSelectedQuest(h.gui, rect, 0);
    expect_true(readStrip() == paper, "the next wrapped objective line must not peek through above the scroll hint");
    journal->keyboardEvent(h.gui, SDL_EVENT_KEY_DOWN, SDLK_PAGEDOWN);
    expect_true(journal->getDetailsScrollOffset() == line, "two visible lines page by one complete line");
    journal->renderSelectedQuest(h.gui, rect, 0);
    expect_true(readStrip() == paper, "a later page must keep the same gap above the scroll hint");
    journal->keyboardEvent(h.gui, SDL_EVENT_KEY_DOWN, SDLK_PAGEUP);
    expect_true(journal->getDetailsScrollOffset() == 0, "Page Up returns to the first journal line");
    journal->mouseWheelEvent(h.gui, SDL_EVENT_MOUSE_WHEEL, rect->x + 5, rect->y + 5, 0, -1);
    expect_true(journal->getDetailsScrollOffset() == line, "the wheel advances to a complete enlarged line");
    journal->keyboardEvent(h.gui, SDL_EVENT_KEY_DOWN, SDLK_END);
    const auto end = journal->getDetailsScrollOffset();
    expect_true(end > line && end % line == 0, "the final objective page also begins on a line boundary");
    journal->keyboardEvent(h.gui, SDL_EVENT_KEY_DOWN, SDLK_UP);
    expect_true(journal->getDetailsScrollOffset() == end - line, "Up moves back one complete enlarged line");
}

void testJournalTabsPreserveTheirOwnSelectionSearchAndScroll() {
    ManagementHarness h;
    auto journal = std::make_shared<CGameQuestPanel>();
    journal->setGame(h.game);
    auto layout = std::make_shared<CLayout>();
    layout->setRect(0, 0, 1000, 700);
    journal->setLayout(layout);
    h.gui->pushChild(journal);
    auto list = std::make_shared<CListView>();
    list->setGame(h.game);
    list->setCollection("questCollection");
    list->setCallback("questCallback");
    list->setRows(true);
    list->setSearchable(true);
    list->setShowEmpty(false);
    list->setAllowOversize(true);
    auto listLayout = std::make_shared<CLayout>();
    listLayout->setRect(0, 0, 440, 180);
    list->setLayout(listLayout);
    journal->addChild(list);
    std::set<std::shared_ptr<CQuest>> active;
    std::set<std::shared_ptr<CQuest>> completed;
    for (int i = 0; i < 12; ++i) {
        auto quest = std::make_shared<CQuest>();
        quest->setGame(h.game);
        quest->setName("retainedQuest" + std::to_string(i));
        quest->setDescription("Active quest " + std::to_string(i));
        quest->setObjective(std::string(500, 'x'));
        active.insert(quest);
        auto done = std::make_shared<CQuest>();
        done->setGame(h.game);
        done->setName("retainedDone" + std::to_string(i));
        done->setDescription("Completed quest " + std::to_string(i));
        done->setObjective(std::string(500, 'y'));
        completed.insert(done);
    }
    h.player->setQuests(active);
    h.player->setCompletedQuests(completed);
    list->refresh();
    h.gui->focusWidget(list);
    list->keyboardEvent(h.gui, SDL_EVENT_KEY_DOWN, SDLK_SLASH);
    list->textInput(h.gui, "Active");
    list->pageNext(h.gui);
    const auto activeList = list->getViewState();
    expect_true(activeList.offset > 0, "the active journal fixture must have a later list page");
    auto selectedActive = *active.rbegin();
    journal->questCallback(h.gui, 0, selectedActive);
    const auto detailsRect = CUtil::rect(450, 100, 440, 180);
    journal->renderSelectedQuest(h.gui, detailsRect, 0);
    journal->keyboardEvent(h.gui, SDL_EVENT_KEY_DOWN, SDLK_PAGEDOWN);
    const int activeDetails = journal->getDetailsScrollOffset();
    expect_true(activeDetails > 0, "the active quest fixture must scroll its detail text");
    journal->showCompleted(h.gui);
    expect_true(list->getViewState().query.empty(), "a newly opened completed tab must have its own empty query");
    h.gui->focusWidget(list);
    list->keyboardEvent(h.gui, SDL_EVENT_KEY_DOWN, SDLK_SLASH);
    list->textInput(h.gui, "Completed");
    list->pageNext(h.gui);
    list->pageNext(h.gui);
    const auto completedList = list->getViewState();
    auto selectedCompleted = *completed.rbegin();
    journal->questCallback(h.gui, 0, selectedCompleted);
    journal->renderSelectedQuest(h.gui, detailsRect, 0);
    journal->keyboardEvent(h.gui, SDL_EVENT_KEY_DOWN, SDLK_PAGEDOWN);
    const auto completedDetails = journal->getDetailsScrollOffset();
    journal->showHistory(h.gui);
    journal->showActive(h.gui);
    journal->renderSelectedQuest(h.gui, detailsRect, 0);
    expect_true(journal->questSelect(h.gui, 0, selectedActive) && journal->getDetailsScrollOffset() == activeDetails,
                "returning to Active must restore the selected quest and detail reading position");
    expect_true(list->getViewState().query == activeList.query && list->getViewState().offset == activeList.offset,
                "returning to Active must restore its search query and list page");
    journal->showCompleted(h.gui);
    journal->renderSelectedQuest(h.gui, detailsRect, 0);
    expect_true(journal->questSelect(h.gui, 0, selectedCompleted) &&
                    journal->getDetailsScrollOffset() == completedDetails,
                "Completed must retain its independent selected quest and reading position");
    expect_true(list->getViewState().query == completedList.query &&
                    list->getViewState().offset == completedList.offset,
                "Completed must retain its independent search query and list page");
}

void testCharacterModifierInspectionUsesTheActualCompositionSources() {
    ManagementHarness h;
    auto race = std::make_shared<CCreatureRace>();
    race->setLabel("Human");
    race->getBaseStats()->setStrength(2);
    race->getRacialLevelStats()->setStrength(1);
    h.player->setRace(race);
    h.player->setRacialLevel(2);
    auto creatureClass = std::make_shared<CCreatureClass>();
    creatureClass->setLabel("Warrior");
    creatureClass->getBaseStats()->setStrength(3);
    creatureClass->getLevelStats()->setStrength(2);
    h.player->setCreatureClass(creatureClass);
    h.player->setLevel(3);
    h.player->getBaseStats()->setStrength(4);
    h.player->getLevelStats()->setStrength(1);
    auto overlay = std::make_shared<CCreatureTemplate>();
    overlay->setLabel("Veteran");
    overlay->getStatAdjustments()->setStrength(5);
    h.player->setTemplates({overlay});
    auto weapon = std::make_shared<CWeapon>();
    weapon->setGame(h.game);
    weapon->setLabel("Old sword");
    weapon->getBonus()->setStrength(6);
    h.player->addItem(weapon);
    h.player->equipItem("0", weapon);
    auto effect = std::make_shared<CEffect>();
    effect->setLabel("Weakened");
    effect->setDuration(2);
    effect->setTimeLeft(2);
    effect->getBonus()->setStrength(-7);
    h.player->setEffects({effect});
    auto panel = std::make_shared<CGameCharacterPanel>();
    const auto text = panel->buildModifierSources(h.player);
    for (const auto &source : {"Race: Human", "Class: Warrior", "Hero base", "Race growth: Human (2 levels)",
                               "Class growth: Warrior (3 levels)", "Hero growth (3 levels)", "Trait: Veteran",
                               "Equipment: Old sword", "Effect: Weakened (2 turns remaining)"}) {
        expect_true(text.find(source) != std::string::npos,
                    (std::string("the inspector must name every actual stat source: ") + source).c_str());
    }
    expect_true(text.find("Strength: -7") != std::string::npos && h.player->getStats()->getStrength() == 24,
                "source inspection must preserve signed penalties and authoritative composition totals");
    expect_true(text.substr(text.find("Current totals")).find("Strength: +24") != std::string::npos,
                "the inspector total must come from the actual composed stats");
    auto trackClass = std::make_shared<CCreatureClass>();
    trackClass->setLabel("Ranger");
    trackClass->getBaseStats()->setStrength(10);
    trackClass->getLevelStats()->setStrength(4);
    auto track = std::make_shared<CCreatureClassTrack>();
    track->setCreatureClass(trackClass);
    track->setLevel(2);
    h.player->setClassTracks({track});
    const auto trackText = panel->buildModifierSources(h.player);
    expect_true(trackText.find("Warrior") == std::string::npos &&
                    trackText.find("Class growth: Ranger (2 levels)\nStrength: +8") != std::string::npos,
                "class tracks must replace the single class and use their own levels in inspection");
    expect_true(h.player->getStats()->getStrength() == 33,
                "read-only inspection must not mutate any source or compose class bonuses twice");
    h.game->getObjectHandler()->registerConfig("textPanel", CJsonUtil::from_string(R"({"class":"CGameTextPanel"})"));
    panel->inspectModifiers(h.gui);
    const auto children = h.gui->getChildren();
    auto reader = children.empty() ? nullptr : vstd::cast<CGameTextPanel>(*children.rbegin());
    expect_true(reader && reader->getTitle() == "Stat modifiers" && reader->getText() == trackText,
                "the inspection action must open a titled, read-only reader containing the actual sources");
}

void testWideInventoryPagingStaysAboveTheActionFooter() {
    for (const int scale : {1, 2}) {
        ManagementHarness h;
        h.gui->setWidth(1920 * scale);
        h.gui->setHeight(1080 * scale);
        h.gui->applyUiPreferences(R"({"uiScale":100,"textScale":100})");
        auto panel = std::make_shared<CGameInventoryPanel>();
        panel->setGame(h.game);
        auto shell = std::make_shared<CLayout>();
        shell->setRect(58 * scale, 33 * scale, 1804 * scale, 1015 * scale);
        panel->setLayout(shell);
        auto list = std::make_shared<CListView>();
        list->setGame(h.game);
        list->setCollection("inventoryCollection");
        list->setItemGrid(true);
        list->setTileSize(96);
        list->setSearchable(true);
        list->setGrouping(false);
        list->setShowEmpty(false);
        list->setAllowOversize(true);
        list->setStringProperty("uiGroup", "1:Bag");
        auto listLayout = std::make_shared<CLayout>();
        listLayout->setRect(505 * scale, 223 * scale, 702 * scale, 660 * scale);
        list->setLayout(listLayout);
        panel->addChild(list);
        auto action = std::make_shared<CButton>();
        action->setText("Use");
        action->setBoolProperty("uiFooter", true);
        auto actionLayout = std::make_shared<CLayout>();
        actionLayout->setRect(883 * scale, 923 * scale, 270 * scale, 60 * scale);
        action->setLayout(actionLayout);
        panel->addChild(action);
        h.gui->pushChild(panel);
        for (int index = 0; index < 45; ++index)
            h.potion("pagedPotion" + std::to_string(index));
        panel->renderShell(h.gui, shell->getRect(panel));
        list->refresh();
        const auto footer = actionLayout->getRect(action);
        const int edge = 96 * scale;
        const auto bounds = listLayout->getRect(list);
        const int columns = bounds->w / edge;
        const int rows = bounds->h / edge;
        const int capacity = columns * rows;
        expect_true(list->getCellSize(h.gui) == edge && list->getSizeX(h.gui) == columns &&
                        list->getSizeY(h.gui) == rows && columns > 1 && rows > 1,
                    "the bag must scale square cells with the display while preserving a multi-column grid");
        int pageControls = 0;
        int icons = 0;
        for (const auto &child : list->getChildren()) {
            if (auto proxy = vstd::cast<CProxyGraphicsObject>(child)) {
                const auto cell = proxy->getLayout()->getRect(proxy);
                expect_true(cell->x == bounds->x + edge * proxy->getX() &&
                                cell->y == bounds->y + edge * proxy->getY() && cell->w == edge && cell->h == edge,
                            "every inventory proxy must use the same scaled cell as pointer hit testing");
                for (const auto &graphic : proxy->getChildren()) {
                    auto icon = vstd::cast<CAnimation>(graphic);
                    if (!icon || !vstd::cast<CItem>(icon->getObject()))
                        continue;
                    ++icons;
                    const auto image = icon->getLayout()->getRect(icon);
                    expect_true(image->x > cell->x && image->y > cell->y && image->x + image->w < cell->x + edge &&
                                    image->y + image->h < cell->y + edge,
                                "item icons must leave the slot frame visible on all four sides");
                }
            }
            auto button = vstd::cast<CButton>(child);
            if (!button || !button->isVisible())
                continue;
            ++pageControls;
            const auto buttonRect = button->getLayout()->getRect(button);
            expect_true(buttonRect->y >= bounds->y + rows * edge, "the pager must not consume any item slots");
            expect_true(buttonRect->y + buttonRect->h < footer->y,
                        "visible paging controls must remain fully above the action footer at 1080p and 4K");
        }
        expect_true(pageControls == 2 && icons == capacity, "overflow must leave all cells available for items");
        list->pageNext(h.gui);
        expect_true(list->getViewState().offset == capacity, "the final page must start after the last visible cell");
        list->pagePrevious(h.gui);
        h.gui->focusWidget(list);
        list->keyboardEvent(h.gui, SDL_EVENT_KEY_DOWN, SDLK_HOME);
        list->keyboardEvent(h.gui, SDL_EVENT_KEY_DOWN, SDLK_RIGHT);
        list->keyboardEvent(h.gui, SDL_EVENT_KEY_DOWN, SDLK_DOWN);
        expect_true(list->getViewState().focusedIndex == columns + 1,
                    "keyboard navigation must follow the rendered grid stride");
        list->keyboardEvent(h.gui, SDL_EVENT_KEY_DOWN, SDLK_END);
        const auto end = list->getViewState();
        expect_true(end.focusedIndex == 44 && end.offset % columns == 0 && end.offset + capacity > end.focusedIndex,
                    "keyboard scrolling must keep the last item visible without changing its column");
        list->keyboardEvent(h.gui, SDL_EVENT_KEY_DOWN, SDLK_SLASH);
        list->textInput(h.gui, "no such potion");
        expect_true(list->getProxiedObjects(h.gui, 0, 0).empty(), "filtering must remove hidden item proxies");
        list->keyboardEvent(h.gui, SDL_EVENT_KEY_DOWN, SDLK_ESCAPE);
        list->setGrouping(true);
        list->refresh();
        bool foundCount = false;
        for (const auto &graphic : list->getProxiedObjects(h.gui, 0, 0)) {
            auto label = vstd::cast<CTextWidget>(graphic);
            if (!label || label->getText() != "45")
                continue;
            const auto badge = label->getLayout()->getRect(label);
            foundCount = badge->w > 0 && badge->h > 0 && badge->x > 0 && badge->y > 0 && badge->x + badge->w < edge &&
                         badge->y + badge->h < edge;
        }
        expect_true(foundCount, "the complete grouped stack count must fit inside the item frame");
        expect_true(list->getProxiedObjects(h.gui, 1, 0).empty(), "a spare wooden slot must not be a UI object");
        const auto beforeClick = list->getViewState();
        list->mouseEvent(h.gui, SDL_EVENT_MOUSE_BUTTON_DOWN, SDL_BUTTON_LEFT, edge + edge / 2, edge / 2);
        expect_true(!h.gui->hasDragSession() && beforeClick.focusedIndex == list->getViewState().focusedIndex,
                    "an empty slot must not select an item or capture a drag");
        list->renderObject(h.gui, bounds, 0);
        const auto cache = h.gui->getTextureCache();
        const auto loads = cache->getTextureLoadCountForTesting();
        const auto builds = cache->getTileTextureBuildCountForTesting();
        h.gui->getRenderContext().resetStats();
        for (int pass = 0; pass < 3; ++pass)
            list->renderObject(h.gui, bounds, 0);
        const auto copies = h.gui->getRenderContext().getStats();
        const auto trayCopies = static_cast<std::size_t>(3 * columns * std::min(rows, 4));
        expect_true(copies.successfulCopies >= trayCopies && copies.successfulCopies <= trayCopies + 3 &&
                        copies.failedCopies == 0,
                    "a sparse tray must draw four rows of slots and at most one search prompt per frame");
        expect_true(cache->getTextureLoadCountForTesting() == loads &&
                        cache->getTileTextureBuildCountForTesting() == builds,
                    "warm trays must reuse the original slot artwork across every cell and redraw");
    }
}

void testCharacterAbilityPagingStaysAboveTheUnchangedDetails() {
    for (const bool listFirst : {true, false}) {
        for (const int scale : {1, 2}) {
            ManagementHarness h;
            h.gui->setWidth(1920 * scale);
            h.gui->setHeight(1080 * scale);
            h.gui->applyUiPreferences(R"({"uiScale":100,"textScale":100})");
            auto panel = std::make_shared<CGameCharacterPanel>();
            panel->setGame(h.game);
            auto shell = std::make_shared<CLayout>();
            shell->setRect(58 * scale, 33 * scale, 1804 * scale, 1015 * scale);
            panel->setLayout(shell);
            auto list = std::make_shared<CListView>();
            list->setGame(h.game);
            list->setPriority(listFirst ? 0 : 1);
            list->setCollection("interactionsCollection");
            list->setRows(true);
            list->setGrouping(false);
            list->setShowEmpty(false);
            list->setAllowOversize(true);
            list->setStringProperty("uiGroup", "2:Abilities");
            auto listLayout = std::make_shared<CLayout>();
            listLayout->setX("53%");
            listLayout->setY("23%");
            listLayout->setW("45%");
            listLayout->setH("27%");
            list->setLayout(listLayout);
            panel->addChild(list);
            auto details = std::make_shared<CWidget>();
            details->setGame(h.game);
            details->setPriority(listFirst ? 1 : 0);
            details->setRender("renderAbilityDetails");
            details->setStringProperty("uiGroup", "3:Ability details");
            auto detailsLayout = std::make_shared<CLayout>();
            detailsLayout->setX("53%");
            detailsLayout->setY("53%");
            detailsLayout->setW("45%");
            detailsLayout->setH("36%");
            details->setLayout(detailsLayout);
            panel->addChild(details);
            auto footer = std::make_shared<CButton>();
            footer->setText("Inspect modifiers");
            footer->setBoolProperty("uiFooter", true);
            auto footerLayout = std::make_shared<CLayout>();
            footerLayout->setX("2%");
            footerLayout->setY("91%");
            footerLayout->setW("28%");
            footerLayout->setH("6%");
            footer->setLayout(footerLayout);
            panel->addChild(footer);
            h.gui->pushChild(panel);
            for (int index = 0; index < 24; ++index) {
                auto action = std::make_shared<CInteraction>();
                action->setGame(h.game);
                action->setName("pagedAbility" + std::to_string(index));
                action->setTypeId(action->getName());
                action->setLabel(action->getName());
                h.player->addAction(action);
            }
            const auto authoredDetails = *detailsLayout->getRect(details);
            panel->renderShell(h.gui, shell->getRect(panel));
            list->refresh();
            const auto actualDetails = detailsLayout->getRect(details);
            expect_true(actualDetails->x == authoredDetails.x && actualDetails->y == authoredDetails.y &&
                            actualDetails->w == authoredDetails.w && actualDetails->h == authoredDetails.h,
                        "reserving the ability pager must not move or shrink the authored details viewport");
            int visibleControls = 0;
            for (const auto &child : list->getChildren()) {
                auto button = vstd::cast<CButton>(child);
                if (!button || !button->isVisible())
                    continue;
                ++visibleControls;
                const auto buttonRect = button->getLayout()->getRect(button);
                expect_true(
                    buttonRect->y + buttonRect->h < actualDetails->y,
                    "actual character paging controls must not cover ability instruction/detail text at 1080p or 4K");
            }
            expect_true(visibleControls == 2, "the overflow fixture must create both real native paging controls");
            list->pageNext(h.gui);
            expect_true(list->getViewState().offset > 0,
                        "every later ability must remain reachable through native paging");
            expect_true(panel->getAbilityDetails(h.gui) == "Select an ability to read its effects and cost.",
                        "paging without selecting an ability must keep the native instruction text");
            const auto warmedHeight = listLayout->getRect(list)->h;
            for (int frame = 0; frame < 5; ++frame)
                panel->renderShell(h.gui, shell->getRect(panel));
            expect_true(listLayout->getRect(list)->h == warmedHeight,
                        "repeated shell layouts must not progressively consume the list or detail viewport");
            h.gui->setWidth(800);
            h.gui->setHeight(600);
            shell->setRect(24, 18, 752, 564);
            panel->renderShell(h.gui, shell->getRect(panel));
            expect_true(list->isVisible() && !details->isVisible(),
                        "compact character pages must retain their existing separate ability/detail groups");
            for (const bool compactDetails : {false, true}) {
                if (compactDetails) {
                    SDL_Event nextGroup{};
                    nextGroup.type = SDL_EVENT_KEY_DOWN;
                    nextGroup.key.key = SDLK_RIGHTBRACKET;
                    expect_true(h.gui->event(&nextGroup), "the native compact group key must select ability details");
                    panel->renderShell(h.gui, shell->getRect(panel));
                    expect_true(!list->isVisible() && details->isVisible(),
                                "the native compact details page must be selected before its wide transition");
                }
                h.gui->setWidth(1920 * scale);
                h.gui->setHeight(1080 * scale);
                shell->setRect(58 * scale, 33 * scale, 1804 * scale, 1015 * scale);
                panel->renderShell(h.gui, shell->getRect(panel));
                list->refresh();
                const auto firstWideDetails = detailsLayout->getRect(details);
                expect_true(firstWideDetails->x == authoredDetails.x && firstWideDetails->y == authoredDetails.y &&
                                firstWideDetails->w == authoredDetails.w && firstWideDetails->h == authoredDetails.h,
                            "the first wide pass must restore the authored details without shrinking them");
                int firstWideControls = 0;
                for (const auto &child : list->getChildren()) {
                    auto button = vstd::cast<CButton>(child);
                    if (!button || !button->isVisible())
                        continue;
                    ++firstWideControls;
                    const auto buttonRect = button->getLayout()->getRect(button);
                    expect_true(
                        buttonRect->y + buttonRect->h < firstWideDetails->y,
                        "the FIRST wide pass must reserve the pager independently of sibling order or compact page");
                }
                expect_true(firstWideControls == 2, "both native paging controls must survive the first wide layout");
                h.gui->setWidth(800);
                h.gui->setHeight(600);
                shell->setRect(24, 18, 752, 564);
                panel->renderShell(h.gui, shell->getRect(panel));
            }
        }
    }
}

void testCharacterAbilityPagingFitsAWholeRowAtShortHeights() {
    int completedCases = 0;
    for (const bool listFirst : {true, false}) {
        ManagementHarness h;
        auto panel = std::make_shared<CGameCharacterPanel>();
        panel->setGame(h.game);
        auto shell = std::make_shared<CLayout>();
        panel->setLayout(shell);
        auto sheet = std::make_shared<CWidget>();
        sheet->setStringProperty("uiGroup", "1:Character");
        sheet->setLayout(std::make_shared<CLayout>());
        sheet->getLayout()->setRect(36, 79, 847, 423);
        panel->addChild(sheet);
        auto list = std::make_shared<CListView>();
        list->setGame(h.game);
        list->setPriority(listFirst ? 0 : 1);
        list->setCollection("interactionsCollection");
        list->setRows(true);
        list->setTileSize(64);
        list->setSearchable(true);
        list->setGrouping(false);
        list->setShowEmpty(false);
        list->setStringProperty("uiGroup", "2:Abilities");
        auto listLayout = std::make_shared<CLayout>();
        listLayout->setX("53%");
        listLayout->setY("23%");
        listLayout->setW("45%");
        listLayout->setH("27%");
        list->setLayout(listLayout);
        auto details = std::make_shared<CWidget>();
        details->setRender("renderAbilityDetails");
        details->setStringProperty("uiGroup", "3:Ability details");
        details->setPriority(listFirst ? 1 : 0);
        auto detailsLayout = std::make_shared<CLayout>();
        detailsLayout->setX("53%");
        detailsLayout->setY("53%");
        detailsLayout->setW("45%");
        detailsLayout->setH("36%");
        details->setLayout(detailsLayout);
        if (listFirst) {
            panel->addChild(list);
            panel->addChild(details);
        } else {
            panel->addChild(details);
            panel->addChild(list);
        }
        auto footer = std::make_shared<CButton>();
        footer->setText("Inspect modifiers");
        footer->setBoolProperty("uiFooter", true);
        footer->setStringProperty("uiFooterGroup", "1:Character");
        auto footerLayout = std::make_shared<CLayout>();
        footerLayout->setX("2%");
        footerLayout->setY("91%");
        footerLayout->setW("28%");
        footerLayout->setH("6%");
        footer->setLayout(footerLayout);
        panel->addChild(footer);
        h.gui->pushChild(panel);
        for (int index = 0; index < 24; ++index) {
            auto action = std::make_shared<CInteraction>();
            action->setGame(h.game);
            action->setName("shortAbility" + std::to_string(index));
            action->setTypeId(action->getName());
            action->setLabel(action->getName());
            h.player->addAction(action);
        }
        auto nextGroup = [&]() {
            SDL_Event event{};
            event.type = SDL_EVENT_KEY_DOWN;
            event.key.key = SDLK_RIGHTBRACKET;
            expect_true(h.gui->event(&event), "short-height fixture must use the public native group input");
            panel->renderShell(h.gui, shell->getRect(panel));
        };
        auto checkPage = [&](bool compact) {
            ++completedCases;
            panel->renderShell(h.gui, shell->getRect(panel));
            for (int page = 0; page < 3 && !list->isVisible(); ++page)
                nextGroup();
            list->refresh();
            expect_true(list->isVisible(), "short-height fixture must expose its actual ability list");
            expect_true(details->isVisible() != compact,
                        "short character layout must select compact only when a whole ability row cannot fit");
            const auto listRect = listLayout->getRect(list);
            expect_true(listRect->h >= list->getCellSize(h.gui),
                        "short character ability viewport must contain at least one complete native row");
            const int rowsBottom = listRect->y + list->getSizeY(h.gui) * list->getCellSize(h.gui);
            int controls = 0;
            for (const auto &child : list->getChildren()) {
                auto button = vstd::cast<CButton>(child);
                if (!button || !button->isVisible())
                    continue;
                ++controls;
                const auto buttonRect = button->getLayout()->getRect(button);
                expect_true(buttonRect->y >= rowsBottom,
                            "short character ability rows must not overlap the actual native paging controls");
                if (details->isVisible())
                    expect_true(buttonRect->y + buttonRect->h < detailsLayout->getRect(details)->y,
                                "short character wide pager must remain above the authored details");
                if (footer->isVisible())
                    expect_true(buttonRect->y + buttonRect->h < footerLayout->getRect(footer)->y,
                                "short character pager must remain above every visible action footer");
            }
            expect_true(controls == 2, "short-height overflow must retain both real paging controls");
            list->pagePrevious(h.gui);
            const auto beforePage = list->getViewState().offset;
            list->pageNext(h.gui);
            expect_true(list->getViewState().offset > beforePage,
                        "short-height native paging must keep later abilities reachable");
        };
        auto viewport = [&](int width, int height, int panelWidth, int panelHeight, int textScale) {
            h.gui->setWidth(width);
            h.gui->setHeight(height);
            const int uiScale = std::min(150, textScale);
            expect_true(h.gui->applyUiPreferences("{\"uiScale\":" + std::to_string(uiScale) +
                                                  ",\"textScale\":" + std::to_string(textScale) + "}"),
                        "short-height fixture must apply valid native preference steps");
            const double displayScale = std::max(1.0, h.gui->getHeight() / 1080.0);
            expect_true(h.gui->getUiScale() == displayScale * uiScale / 100.0 &&
                            h.gui->getTextScale() == displayScale * std::max(uiScale, textScale) / 100.0,
                        "short-height fixture must observe the requested effective native scales");
            shell->setRect(58, 18, panelWidth, panelHeight);
        };
        viewport(1920, 600, 1804, 564, 150);
        checkPage(true);
        if (!details->isVisible()) {
            const auto panelRect = shell->getRect(panel);
            const int groupHeight = std::max(
                48,
                h.gui->getTextManager()->measureText("Previous / Next region", panelRect->w - 48, "body").second + 8);
            SDL_Event headerClick{};
            headerClick.type = SDL_EVENT_MOUSE_BUTTON_DOWN;
            headerClick.button.button = SDL_BUTTON_LEFT;
            headerClick.button.x = panelRect->x + panelRect->w * 3 / 4;
            headerClick.button.y = panelRect->y + panel->getShellHeaderHeight(h.gui) + 8 + groupHeight / 2;
            expect_true(h.gui->event(&headerClick), "short-height compact header must accept native mouse-down");
            panel->renderShell(h.gui, shell->getRect(panel));
            headerClick.type = SDL_EVENT_MOUSE_BUTTON_UP;
            expect_true(h.gui->event(&headerClick), "short-height compact header must accept native mouse-up");
            panel->renderShell(h.gui, shell->getRect(panel));
            expect_true(details->isVisible() && !list->isVisible(),
                        "short-height compact header press must survive a render before release");
        }
        viewport(1920, 1080, 1804, 1015, 150);
        checkPage(false);
        const auto wideDetails = detailsLayout->getRect(details);
        expect_true(wideDetails->y == 18 + 1015 * 53 / 100 && wideDetails->h == 1015 * 36 / 100,
                    "first tall character layout must restore the authored details after compact paging");
        viewport(1920, 1080, 1804, 564, 150);
        checkPage(true);
        viewport(1920, 600, 1804, 564, 150);
        listLayout->clearRuntimeRect();
        const int row = list->getCellSize(h.gui);
        const int pager =
            std::max(UiTheme::scaled(h.gui, 40),
                     h.gui->getTextManager()->measureText("Previous", 0, "body").second + UiTheme::scaled(h.gui, 16));
        const int authoredTop = listLayout->getRect(list)->y - shell->getRect(panel)->y;
        for (const int delta : {-1, 0, 1}) {
            detailsLayout->setY(std::to_string(authoredTop + 8 + pager + UiTheme::scaled(h.gui, 4) + row + delta));
            checkPage(delta < 0);
        }
        detailsLayout->setY("53%");
        viewport(1920, 1080, 1800, 1015, 150);
        checkPage(false);
        viewport(1920, 1080, 1799, 1015, 150);
        checkPage(true);
        viewport(1920, 1080, 1804, 1015, 175);
        checkPage(true);
        viewport(1920, 1080, 1804, 1015, 125);
        checkPage(false);
    }
    std::cout << "[character short height] completed cases=" << completedCases << " variants=2\n";
}

void testDetailOverflowKeepsAVisibleCueAndFrontLoadsRestrictions() {
    ManagementHarness h;
    h.gui->applyUiPreferences(R"({"uiScale":200,"textScale":200})");
    auto rect = CUtil::rect(40, 200, 1100, 320);
    const auto shortContent = DetailViewport::contentRect(h.gui, rect, 100);
    expect_true(shortContent->h == rect->h, "short detail text must keep its full reading area");
    const auto longContent = DetailViewport::contentRect(h.gui, rect, 1600);
    const int hintHeight =
        h.gui->getTextManager()->measureText("Scroll: wheel / PgUp / PgDn - 100%", rect->w, "small").second;
    expect_true(longContent->h >= 200 && longContent->h + hintHeight < rect->h,
                "overflow details must reserve readable scroll guidance without covering body text");
    DetailViewport::drawScrollHint(h.gui, rect, longContent, 0, 1600 - longContent->h);
    DetailViewport::drawScrollHint(h.gui, rect, longContent, 1600 - longContent->h, 1600 - longContent->h);
    auto panel = std::make_shared<CGameInventoryPanel>();
    auto item = h.potion("longQuestItem");
    item->setDescription(std::string(800, 'x'));
    item->addTag(CTag::Quest);
    panel->inventoryCallback(h.gui, 0, item);
    const auto details = panel->getSelectionDetails(h.gui);
    expect_true(details.starts_with(item->getLabel()) &&
                    details.find("Quest item - kept for your journey.") < details.find(item->getDescription()),
                "inventory ownership and restrictions must precede long item prose");
}

void testDetailLayoutPreservesLongUtf8TextAndReusesWarmRendering() {
    ManagementHarness h;
    h.gui->applyUiPreferences(R"({"uiScale":100,"textScale":100})");
    std::string text(1023, 'x');
    text += "\xe2\x80\x94";
    for (int index = 0; index < 180; ++index) {
        text += " An account of the relic's history and its former keeper.";
    }
    const std::string suffix = "Final modifier: strength +37";
    text += suffix;
    auto textManager = h.gui->getTextManager();
    const int cappedHeight = textManager->getWrappedTextureSize(text, 440).second;
    DetailViewport::Layout layout;
    expect_true(layout.update(h.gui, text, 440), "the initial full detail text must build a scroll layout");
    expect_true(layout.getContentHeight() > cappedHeight,
                "detail scrolling must extend beyond the renderer's 4096-byte texture limit");
    std::string reconstructed;
    for (const auto &paragraph : layout.getParagraphs()) {
        reconstructed += paragraph.text;
        expect_true(paragraph.text.size() <= 1024 &&
                        (paragraph.text.empty() || (static_cast<unsigned char>(paragraph.text.front()) & 0xc0) != 0x80),
                    "detail chunks must stay bounded without splitting a UTF-8 character");
    }
    expect_true(reconstructed == text && layout.getParagraphs().back().text.ends_with(suffix),
                "the complete detail text and its final modifier must survive chunking");
    const auto viewport = CUtil::rect(0, 0, 440, 120);
    const int bottom = layout.getContentHeight() - viewport->h;
    textManager->clearCache();
    const auto beforeBottomDraw = textManager->getTextureLoadCount();
    layout.draw(h.gui, viewport, bottom);
    expect_true(textManager->getTextureLoadCount() > beforeBottomDraw &&
                    textManager->getTextureLoadCount() <= beforeBottomDraw + 2,
                "jumping to the ending must render only the visible paragraphs");
    const auto warmLoads = textManager->getTextureLoadCount();
    for (int frame = 0; frame < 25; ++frame) {
        expect_true(!layout.update(h.gui, text, 440), "unchanged detail text must retain its measured layout");
        layout.draw(h.gui, viewport, bottom);
    }
    expect_true(textManager->getTextureLoadCount() == warmLoads,
                "warm detail redraws must load zero additional textures");
    expect_true(layout.update(h.gui, text, 320), "changing detail width must invalidate paragraph geometry");
    h.gui->applyUiPreferences(R"({"uiScale":100,"textScale":200})");
    expect_true(layout.update(h.gui, text, 320), "changing text scale must invalidate paragraph geometry");
    expect_true(layout.update(h.gui, "Updated objective\n\nReward received", 320) &&
                    layout.getParagraphs().size() == 3 && layout.getParagraphs()[1].text.empty(),
                "changed details must replace the cached text and retain blank paragraph spacing");
}
} // namespace

int main() {
    SDL_setenv_unsafe("SDL_VIDEO_DRIVER", "dummy", 1);
    SDL_setenv_unsafe("SDL_AUDIO_DRIVER", "dummy", 1);
    SDL_setenv_unsafe("SDL_RENDER_DRIVER", "software", 1);
    const char *preferencesPath = "ui-management-test-preferences.json";
    std::remove(preferencesPath);
    SDL_setenv_unsafe("GAME_UI_PREFERENCES_PATH", preferencesPath, 1);
    pybind11::scoped_interpreter guard{};
    type_registration::registerCoreTypes();
    type_registration::registerObjectTypes();
    type_registration::registerHandlerTypes();
    type_registration::registerGuiTypes();
    type_registration::registerGuiPanelTypes();
    type_registration::registerGuiWidgetTypes();
    type_registration::registerGuiAnimationTypes();
    testInventoryInspectionNeverConsumesAnItem();
    testEquipmentRequiresAnExplicitActionAndKeepsCurses();
    testOverkillUsesTheEmptyHealthBarWithoutChangingDamage();
    testCombatInspectionAndUnavailableActionFeedback();
    for (auto change : {PendingStrikeChange::None, PendingStrikeChange::ReplaceOpponent,
                        PendingStrikeChange::LoseAction, PendingStrikeChange::LoseMana, PendingStrikeChange::ClosePanel,
                        PendingStrikeChange::ChangeRoster, PendingStrikeChange::ReplaceController})
        testCombatCommitsTheConfirmedTarget(change);
    testAbilityInspectionExplainsTargetingAndCurrentAvailabilityWithoutExecuting();
    testCombatLogIsBoundedOrderedAndReadOnly();
    testTradeInspectionAndExactQuantities();
    for (auto change : {QuoteChange::SubstituteItem, QuoteChange::ClosePanel, QuoteChange::ChangeGeneration,
                        QuoteChange::ChangeGold, QuoteChange::ChangePrice, QuoteChange::CancelThenRetry}) {
        testTradeConfirmationOwnsItsQuote(true, change);
        testTradeConfirmationOwnsItsQuote(false, change);
    }
    testItemUseDoesNotReenterAnotherSelection<CGameInventoryPanel>();
    testItemUseDoesNotReenterAnotherSelection<CGameFightPanel>();
    testCharacterIdentityAndSignedItemDetails();
    testItemAndCharacterStatLabelsStayConsistentWithoutChangingStats();
    testJournalTabsTrackingAndRewardAcknowledgement();
    testDefeatReceiptRecordsActualLossesAfterRecovery("");
    testDefeatReceiptRecordsActualLossesAfterRecovery("The village of Nouraajd");
    testLongRewardReceiptRendersItsFinalItemWithoutGrantingIt();
    testRewardReceiptKeepsMeasuredHeaderAndContinueVisible();
    testCreatureStatusNamesAndDurationsAreInspectable();
    testManagementButtonsExposeAuthoritativeAvailability();
    testCompactCombatantCardsReserveReadableResourceBars();
    testLegacyJournalReflowsWhenOnlyTextScaleChanges();
    testJournalHistoryNavigationUsesTheVisibleDetailPane();
    testEnlargedJournalScrollsByWholeLines();
    testJournalTabsPreserveTheirOwnSelectionSearchAndScroll();
    testCharacterModifierInspectionUsesTheActualCompositionSources();
    testWideInventoryPagingStaysAboveTheActionFooter();
    testCharacterAbilityPagingStaysAboveTheUnchangedDetails();
    testCharacterAbilityPagingFitsAWholeRowAtShortHeights();
    testDetailOverflowKeepsAVisibleCueAndFrontLoadsRestrictions();
    testDetailLayoutPreservesLongUtf8TextAndReusesWarmRendering();
    std::remove(preferencesPath);
    return finish_tests();
}
