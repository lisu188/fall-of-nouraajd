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
#include "CStatsGraphicsObject.h"
#include "gui/CStatsGraphicsUtil.h"
#include "core/CMap.h"
#include "core/CScript.h"
#include "core/CUtil.h"
#include "gui/CGui.h"
#include "gui/CTextManager.h"
#include "object/CPlayer.h"
#include "gui/CUiTheme.h"
#include "gui/CLayout.h"

namespace {
constexpr SDL_Color health{113, 35, 38, 255};
constexpr SDL_Color mana{28, 73, 78, 255};
constexpr SDL_Color experience{98, 68, 23, 255};
constexpr SDL_Color brass{205, 159, 87, 255};
constexpr SDL_Color recess{23, 17, 15, 255};
} // namespace

CStatsGraphicsUtil::Resources CStatsGraphicsUtil::captureResources(const std::shared_ptr<CCreature> &creature) {
    if (!creature) {
        return {};
    }
    const auto stats = creature->getStats();
    Resources result;
    result.hp = creature->getHp();
    result.hpMax = stats->getHpMax(creature->getLevel());
    result.mana = creature->getMana();
    result.manaMax = stats->getManaMax();
    if (result.hp > result.hpMax) {
        result.hpRatio = 100;
    } else if (result.hpMax <= 0) {
        result.hpRatio = result.hp > 0 ? 100 : 0;
    } else if (result.hp < 0) {
        result.hpRatio = 0;
    } else {
        result.hpRatio = static_cast<float>(result.hp) / static_cast<float>(result.hpMax) * 100.0;
    }
    if (result.mana > result.manaMax || result.manaMax == 0) {
        result.manaRatio = 100;
    } else if (result.mana < 0) {
        result.manaRatio = 0;
    } else {
        result.manaRatio = static_cast<float>(result.mana) / static_cast<float>(result.manaMax) * 100.0;
    }
    return result;
}

void CStatsGraphicsUtil::drawStats(std::shared_ptr<CGui> gui, std::shared_ptr<CCreature> creature, int x, int y, int w,
                                   int h, bool showNumeric, bool showExp) {
    if (!creature) {
        return;
    }

    showExp = showExp && creature->isPlayer();
    const auto resources = captureResources(creature);
    const bool showMana = resources.manaMax > 0;
    const int barCount = 1 + (showMana ? 1 : 0) + (showExp ? 1 : 0);

    UiTheme::chart(gui, {x, y, w, h});
    drawBar(gui, resources.hpRatio, 0, barCount, health, x, y, w, h);
    if (showNumeric) {
        drawValues(gui, "HP", resources.hp, resources.hpMax, 0, barCount, x, y, w, h);
    }
    if (showMana) {
        drawBar(gui, resources.manaRatio, 1, barCount, mana, x, y, w, h);
        if (showNumeric) {
            drawValues(gui, "MP", resources.mana, resources.manaMax, 1, barCount, x, y, w, h);
        }
    }
    if (showExp) {
        const int index = showMana ? 2 : 1;
        drawBar(gui, creature->getExpRatio(), index, barCount, experience, x, y, w, h);
        if (showNumeric) {
            drawValues(gui, "XP", creature->getExp(), creature->getExpForNextLevel(), index, barCount, x, y, w, h);
        }
    }
}

void CStatsGraphicsObject::renderObject(std::shared_ptr<CGui> gui, std::shared_ptr<SDL_Rect> rect, int frameTime) {
    if (!creature) {
        return;
    }
    auto cret = creature->invoke<CCreature>(gui->getGame(), this->ptr());
    if (getParent() == gui) {
        const double scale = std::max(gui->getUiScale(), gui->getTextScale());
        if (gui->getWidth() < 1200 * scale && cret) {
            const int height = std::max(UiTheme::scaled(gui, 44),
                                        gui->getTextManager()->measureText("HP 999 / 999", 0, "small").second +
                                            UiTheme::scaled(gui, 16));
            getLayout()->setRuntimeRect(0, 0, gui->getWidth(), height);
            UiTheme::chart(gui, {0, 0, gui->getWidth(), height});
            const auto resourceStats = CStatsGraphicsUtil::captureResources(cret);
            const std::vector<std::tuple<std::string, int, int, int, SDL_Color>> resources{
                {"HP", resourceStats.hp, resourceStats.hpMax, resourceStats.hpRatio, health},
                {"MP", resourceStats.mana, resourceStats.manaMax,
                 resourceStats.manaMax > 0 ? resourceStats.manaRatio : 0, mana},
                {"XP", cret->getExp(), cret->getExpForNextLevel(), cret->getExpRatio(), experience}};
            for (size_t index = 0; index < resources.size(); ++index) {
                const auto &[label, current, maximum, ratio, color] = resources[index];
                const int x = static_cast<int>(index) * gui->getWidth() / 3;
                const int width = static_cast<int>(index + 1) * gui->getWidth() / 3 - x;
                CStatsGraphicsUtil::drawBar(gui, ratio, 0, 1, color, x, 0, width, height);
                if (label == "MP" && maximum <= 0)
                    gui->getTextManager()->drawTextStyled("MP —", CUtil::rect(x, 0, width, height), "small",
                                                          UiTheme::Ivory, true);
                else
                    CStatsGraphicsUtil::drawValues(gui, label, current, maximum, 0, 1, x, 0, width, height);
            }
            return;
        }
        getLayout()->setRuntimeRect(0, 0, static_cast<int>(312 * scale), static_cast<int>(132 * scale));
        rect = getLayout()->getRect(ptr<CGameGraphicsObject>());
    }
    CStatsGraphicsUtil::drawStats(gui, cret, rect->x, rect->y, rect->w, rect->h, true, true);
}

CStatsGraphicsObject::CStatsGraphicsObject() {}

std::shared_ptr<CScript> CStatsGraphicsObject::getCreature() { return creature; }

void CStatsGraphicsObject::setCreature(std::shared_ptr<CScript> _creature) { creature = _creature; }

void CStatsGraphicsUtil::drawBar(std::shared_ptr<CGui> gui, int ratio, int index, int barCount, SDL_Color color, int x,
                                 int y, int w, int h) {
    h /= std::max(1, barCount);
    if (w <= 0 || h <= 0)
        return;
    auto renderer = gui->getRenderer();
    const int rim = std::min(UiTheme::scaled(gui, 8), w / 12);
    const int inset = std::min(UiTheme::scaled(gui, 3), h / 12);
    const SDL_Rect well{x + rim, y + index * h + inset, w - rim * 2, h - inset * 2};
    const int fill = static_cast<int>(std::clamp(ratio, 0, 100) / 100.0 * well.w);
    UiTheme::fill(renderer, {well.x + fill, well.y, well.w - fill, well.h}, recess);
    UiTheme::fill(renderer, {well.x, well.y, fill, well.h}, color);
    const auto metal = gui->isHighContrast() ? UiTheme::Ivory : brass;
    UiTheme::stroke(renderer, well, metal);
    if (well.h > 8 && well.w > 16) {
        UiTheme::fill(renderer, {well.x + 1, well.y + 1, well.w - 2, 1}, recess);
        UiTheme::fill(renderer, {well.x + 1, well.y + well.h - 2, well.w - 2, 1}, recess);
        const int tick = std::min(UiTheme::scaled(gui, 4), well.h / 8);
        for (int quarter = 1; quarter < 4; ++quarter)
            UiTheme::fill(renderer, {well.x + quarter * well.w / 4, well.y + well.h - tick, 1, tick}, metal);
        if (fill > 1 && fill < well.w - 1)
            UiTheme::fill(renderer, {well.x + fill, well.y + 1, 1, tick}, metal);
    }
}

void CStatsGraphicsUtil::drawValues(std::shared_ptr<CGui> gui, const std::string &label, int left, int right, int index,
                                    int barCount, int x, int y, int w, int h) {
    h = h / std::max(1, barCount);
    if (label == "HP")
        left = std::max(0, left);
    gui->getTextManager()->drawTextStyled(label + " " + vstd::str(left) + " / " + vstd::str(right),
                                          CUtil::rect(x, y + index * h, w, h), "small", UiTheme::Ivory, true);
}

bool CStatsGraphicsObject::mouseEvent(std::shared_ptr<CGui> sharedPtr, SDL_EventType type, int button, int x, int y) {
    return true;
}
