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

#include <vector>

#include "CCombatFeedback.h"
#include "CGamePanel.h"
#include "gui/CDetailViewport.h"
#include "gui/panel/CListView.h"
#include "object/CPlayer.h"

class CGameFightPanel : public CGamePanel {
    V_META(
        CGameFightPanel, CGamePanel,
        V_METHOD(CGameFightPanel, interactionsCollection, CListView::collection_pointer, std::shared_ptr<CGui>),
        V_METHOD(CGameFightPanel, interactionsCallback, void, std::shared_ptr<CGui>, int, std::shared_ptr<CGameObject>),
        V_METHOD(CGameFightPanel, interactionsSelect, bool, std::shared_ptr<CGui>, int, std::shared_ptr<CGameObject>),
        V_METHOD(CGameFightPanel, itemsCollection, CListView::collection_pointer, std::shared_ptr<CGui>),
        V_METHOD(CGameFightPanel, itemsCallback, void, std::shared_ptr<CGui>, int, std::shared_ptr<CGameObject>),
        V_METHOD(CGameFightPanel, itemsRightClickCallback, bool, std::shared_ptr<CGui>, int,
                 std::shared_ptr<CGameObject>),
        V_METHOD(CGameFightPanel, itemsSelect, bool, std::shared_ptr<CGui>, int, std::shared_ptr<CGameObject>),
        V_METHOD(CGameFightPanel, enemiesCollection, CListView::collection_pointer, std::shared_ptr<CGui>),
        V_METHOD(CGameFightPanel, enemiesCallback, void, std::shared_ptr<CGui>, int, std::shared_ptr<CGameObject>),
        V_METHOD(CGameFightPanel, enemiesSelect, bool, std::shared_ptr<CGui>, int, std::shared_ptr<CGameObject>),
        V_METHOD(CGameFightPanel, renderCombatStatus, void, std::shared_ptr<CGui>, std::shared_ptr<SDL_Rect>, int),
        V_METHOD(CGameFightPanel, showCombatLog, void, std::shared_ptr<CGui>),
        V_METHOD(CGameFightPanel, renderSelectionDetails, void, std::shared_ptr<CGui>, std::shared_ptr<SDL_Rect>, int),
        V_METHOD(CGameFightPanel, executeSelectedAction, void, std::shared_ptr<CGui>),
        V_METHOD(CGameFightPanel, useSelectedItem, void, std::shared_ptr<CGui>),
        V_METHOD(CGameFightPanel, getEnemy, std::shared_ptr<CCreature>))

  public:
    CGameFightPanel();

    void renderObject(std::shared_ptr<CGui> gui, std::shared_ptr<SDL_Rect> rect, int frameTime) override;

    struct Choice {
        std::shared_ptr<CInteraction> action;
        std::shared_ptr<CCreature> target;
    };

    vstd::task<Choice> selectActionAsync();

    bool canCommit(const std::shared_ptr<CCreature> &actor, const Choice &choice) const;

    bool canPresent();

    vstd::task<void> presentAttackAsync(bool selfTarget);

    // Lethal hits are presented inside the defeat settlement's cancellation boundary.
    void recordHit(const std::shared_ptr<CCreature> &victim, int beforeHp);
    vstd::task<void> presentHitAsync(std::shared_ptr<CCreature> victim);

    void render(std::shared_ptr<CGui> gui, int frameTime) override;

    std::shared_ptr<CInteraction> selectInteraction();

    vstd::task<std::shared_ptr<CInteraction>> selectInteractionAsync();

    bool isCancelled() const;

    void cancel();

    void resetCancellation();

    void close() override;

    std::shared_ptr<CCreature> getEnemy();

    void setEnemy(std::shared_ptr<CCreature> en);

    void setEnemies(const std::vector<std::shared_ptr<CCreature>> &value);

    std::string getCombatStatus(std::shared_ptr<CGui> gui);
    std::string getCombatLog(std::shared_ptr<CGui> gui);
    void showCombatLog(std::shared_ptr<CGui> gui);

    void renderCombatStatus(std::shared_ptr<CGui> gui, std::shared_ptr<SDL_Rect> rect, int frameTime);

    std::string getSelectionDetails(std::shared_ptr<CGui> gui);

    void renderSelectionDetails(std::shared_ptr<CGui> gui, std::shared_ptr<SDL_Rect> rect, int frameTime);

    void executeSelectedAction(std::shared_ptr<CGui> gui);

    void useSelectedItem(std::shared_ptr<CGui> gui);

    bool mouseWheelEvent(std::shared_ptr<CGui> gui, SDL_EventType type, int x, int y, int wheelX, int wheelY) override;

    bool keyboardEvent(std::shared_ptr<CGui> gui, SDL_EventType type, SDL_Keycode key) override;

  private:
    template <typename Result> vstd::task<Result> awaitChoiceAsync();

    void updateActionAvailability(const std::shared_ptr<CGui> &gui);
    DetailViewport::ScrollView details;
    std::vector<std::shared_ptr<CCreature>> enemies;
    std::weak_ptr<CCreature> enemy;
    std::weak_ptr<CInteraction> selected;
    bool usingItem = false;
    std::weak_ptr<CItem> selectedItem;
    Choice confirmed;
    using Cue = CCombatFeedback::Cue;
    CCombatFeedback feedback;
    std::weak_ptr<CGameGraphicsObject> playerPortrait;
    std::weak_ptr<CGameGraphicsObject> enemyPortrait;
    std::weak_ptr<CCreature> lastHit;
    std::int64_t hpDelta = 0;

    static vstd::task<void> presentAsync(std::shared_ptr<CGameFightPanel> self, Cue cue, bool onPlayer,
                                         int milliseconds, std::string label = {});
    bool inputLocked() const { return confirmed.action || feedback.cue != Cue::None; }
    bool cancelled = false;
    std::string actionMessage;
    std::weak_ptr<CGamePanel> combatLogReader;
    bool mouseEvent(std::shared_ptr<CGui> sharedPtr, SDL_EventType type, int button, int x, int y) override;

    void refreshEncounterViews();

  public:
    CListView::collection_pointer interactionsCollection(std::shared_ptr<CGui> gui);

    void interactionsCallback(std::shared_ptr<CGui> gui, int index, std::shared_ptr<CGameObject> _newSelection);

    bool interactionsSelect(std::shared_ptr<CGui> gui, int index, std::shared_ptr<CGameObject> object);

    CListView::collection_pointer itemsCollection(std::shared_ptr<CGui> gui);

    void itemsCallback(std::shared_ptr<CGui> gui, int index, std::shared_ptr<CGameObject> _newSelection);

    bool itemsRightClickCallback(std::shared_ptr<CGui> gui, int index, std::shared_ptr<CGameObject> _newSelection);

    bool itemsSelect(std::shared_ptr<CGui> gui, int index, std::shared_ptr<CGameObject> object);

    CListView::collection_pointer enemiesCollection(std::shared_ptr<CGui> gui);

    void enemiesCallback(std::shared_ptr<CGui> gui, int index, std::shared_ptr<CGameObject> _newSelection);

    bool enemiesSelect(std::shared_ptr<CGui> gui, int index, std::shared_ptr<CGameObject> object);
};
