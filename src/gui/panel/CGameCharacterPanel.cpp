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
#include "CGameCharacterPanel.h"
#include "core/CJsonUtil.h"
#include "core/CMap.h"
#include "gui/CDetailViewport.h"
#include "gui/CTextManager.h"
#include "gui/CUiArtwork.h"
#include "gui/CUiTheme.h"
#include "gui/CLayout.h"
#include "object/CPlayer.h"
#include "object/CInteraction.h"
#include "handler/CTooltipHandler.h"
#include "gui/panel/CGameTextPanel.h"
#include "object/CCreatureClass.h"
#include "object/CCreatureClassTrack.h"
#include "object/CCreatureRace.h"
#include "object/CCreatureTemplate.h"
#include "object/CEffect.h"

#include <exception>
#include <algorithm>

std::vector<std::pair<std::string, std::string>>
CGameCharacterPanel::buildCharacterSheetLines(const std::shared_ptr<CPlayer> &player) {
    std::vector<std::pair<std::string, std::string>> lines;
    if (!charSheet) {
        return lines;
    }
    for (auto [key, value] : charSheet->getValues()) {
        if (value.empty() || !player) {
            continue;
        }
        // Config-driven reflective accessor: fail closed so a missing / mistyped
        // char-sheet method name can never crash the render loop. Numeric accessors are
        // shown directly; string accessors (e.g. class / race identity) fall back to a
        // string invocation so they render as their text value rather than being skipped.
        try {
            lines.emplace_back(key, vstd::str(player->meta()->invoke_method<int>(value, player)));
        } catch (const std::exception &) {
            try {
                lines.emplace_back(key, player->meta()->invoke_method<std::string>(value, player));
            } catch (const std::exception &exception) {
                vstd::logger::warning("Ignoring character sheet value callback failure:", value, exception.what());
            }
        }
    }
    // Identity rows: the player's race and class rendered as human-readable
    // labels after the configured numeric / string rows. These come from the
    // archetype *Label accessors and fail closed exactly like the rows above -
    // an empty or throwing label is skipped so it can never escape the render
    // loop or emit a blank row.
    if (player) {
        try {
            std::string race = player->getArchetypeRaceLabel();
            if (!race.empty()) {
                auto existing =
                    std::find_if(lines.begin(), lines.end(), [](const auto &line) { return line.first == "Race"; });
                if (existing == lines.end()) {
                    lines.emplace_back("Race", race);
                } else if (player->getRace()) {
                    existing->second = race;
                }
            }
        } catch (const std::exception &exception) {
            vstd::logger::warning("Ignoring character sheet race label failure:", exception.what());
        }
        try {
            std::string creatureClass = player->getArchetypeClassLabel();
            if (!creatureClass.empty()) {
                auto existing =
                    std::find_if(lines.begin(), lines.end(), [](const auto &line) { return line.first == "Class"; });
                if (existing == lines.end()) {
                    lines.emplace_back("Class", creatureClass);
                } else if (player->getCreatureClass()) {
                    existing->second = creatureClass;
                }
            }
        } catch (const std::exception &exception) {
            vstd::logger::warning("Ignoring character sheet class label failure:", exception.what());
        }
    }
    return lines;
}

std::string CGameCharacterPanel::buildModifierSources(const std::shared_ptr<CPlayer> &player) {
    if (!player) {
        return "No active hero.";
    }
    std::string text = "These are the current contributions to your attributes and combat statistics.";
    auto append = [&text](const std::string &name, const std::shared_ptr<CStats> &stats, int count = 1) {
        if (!stats || count <= 0) {
            return;
        }
        std::string values;
        stats->meta()->for_all_properties(stats, [&](auto property) {
            if (property->value_type() != std::type_index(typeid(int))) {
                return;
            }
            const auto value = static_cast<long long>(stats->getNumericProperty(property->name())) * count;
            if (value != 0) {
                values += "\n" + CTooltipHandler::getStatLabel(property->name()) + ": " + (value > 0 ? "+" : "") +
                          std::to_string(value);
            }
        });
        if (!values.empty()) {
            text += "\n\n" + name + values;
        }
    };
    const auto race = player->getRace();
    const auto creatureClass = player->getCreatureClass();
    const auto tracks = player->getOrderedClassTracks();
    if (race) {
        append("Race: " + race->getLabel(), race->getBaseStats());
    }
    if (!tracks.empty()) {
        for (const auto &track : tracks) {
            if (const auto trackClass = track->getCreatureClass()) {
                append("Class: " + trackClass->getLabel(), trackClass->getBaseStats());
            }
        }
    } else if (creatureClass) {
        append("Class: " + creatureClass->getLabel(), creatureClass->getBaseStats());
    }
    append("Hero base", player->getBaseStats());
    if (race) {
        append("Race growth: " + race->getLabel() + " (" + std::to_string(player->getRacialLevel()) + " levels)",
               race->getRacialLevelStats(), player->getRacialLevel());
    }
    if (!tracks.empty()) {
        for (const auto &track : tracks) {
            if (const auto trackClass = track->getCreatureClass()) {
                append("Class growth: " + trackClass->getLabel() + " (" + std::to_string(track->getLevel()) +
                           " levels)",
                       trackClass->getLevelStats(), track->getLevel());
            }
        }
    } else if (creatureClass) {
        append("Class growth: " + creatureClass->getLabel() + " (" + std::to_string(player->getLevel()) + " levels)",
               creatureClass->getLevelStats(), player->getLevel());
    }
    append("Hero growth (" + std::to_string(player->getLevel()) + " levels)", player->getLevelStats(),
           player->getLevel());
    for (const auto &overlay : player->getOrderedTemplates()) {
        append("Trait: " + overlay->getLabel(), overlay->getStatAdjustments());
    }
    for (const auto &[slot, item] : player->getEquipped()) {
        if (item) {
            append("Equipment: " + item->getLabel(), item->getBonus());
        }
    }
    for (const auto &effect : player->getEffects()) {
        if (effect) {
            append("Effect: " + effect->getLabel() + " (" + std::to_string(effect->getTimeLeft()) + " turns remaining)",
                   effect->getBonus());
        }
    }
    append("Current totals", player->getStats());
    return text;
}

void CGameCharacterPanel::inspectModifiers(std::shared_ptr<CGui> gui) {
    if (!gui || !gui->getGame() || !gui->getGame()->getMap()) {
        return;
    }
    auto reader = gui->getGame()->createObject<CGameTextPanel>("textPanel");
    reader->setTitle("Stat modifiers");
    reader->setText(buildModifierSources(gui->getGame()->getMap()->getPlayer()));
    gui->pushChild(reader);
}

void CGameCharacterPanel::renderObject(std::shared_ptr<CGui> gui, std::shared_ptr<SDL_Rect> rect, int i) {
    CGamePanel::renderObject(gui, rect, i);
}

CGameCharacterPanel::~CGameCharacterPanel() {}

std::shared_ptr<CMapStringString> CGameCharacterPanel::getCharSheet() { return charSheet; }

void CGameCharacterPanel::setCharSheet(std::shared_ptr<CMapStringString> charSheet) {
    CGameCharacterPanel::charSheet = charSheet;
}

CListView::collection_pointer CGameCharacterPanel::interactionsCollection(std::shared_ptr<CGui> gui) {
    if (!gui || !gui->getGame() || !gui->getGame()->getMap() || !gui->getGame()->getMap()->getPlayer()) {
        return std::make_shared<CListView::collection_type>();
    }
    return std::make_shared<CListView::collection_type>(
        vstd::cast<CListView::collection_type>(gui->getGame()->getMap()->getPlayer()->getEffectiveInteractions()));
}

void CGameCharacterPanel::interactionsCallback(std::shared_ptr<CGui> gui, int index,
                                               std::shared_ptr<CGameObject> object) {
    selectedAbility = object;
    abilityOffset = 0;
    refreshViews();
}

bool CGameCharacterPanel::interactionsSelect(std::shared_ptr<CGui> gui, int index,
                                             std::shared_ptr<CGameObject> object) {
    return object && CGameObject::sameInstance(selectedAbility.lock(), object);
}

void CGameCharacterPanel::renderCharacterSheet(std::shared_ptr<CGui> gui, std::shared_ptr<SDL_Rect> rect,
                                               int frameTime) {
    auto player = gui && gui->getGame() && gui->getGame()->getMap() ? gui->getGame()->getMap()->getPlayer() : nullptr;
    if (!player || !rect) {
        return;
    }
    const auto lines = buildCharacterSheetLines(player);
    auto value = [&lines](const std::string &key) {
        auto found = std::find_if(lines.begin(), lines.end(), [&key](const auto &line) { return line.first == key; });
        return found == lines.end() ? std::string("Unknown") : found->second;
    };
    sheetViewport = *rect;
    const auto manager = gui->getTextManager();
    const int side = std::min(rect->w / 3, UiTheme::scaled(gui, 184));
    const int gap = UiTheme::scaled(gui, 20);
    const auto [longestLabel, rowHeight] = manager->measureText("Mana regeneration", 0);
    const int minimumValueWidth = manager->measureText("9999 / 99999", 0).first;
    if (side > gap && !player->getAnimation().empty() && rect->w - side - gap * 2 >= longestLabel + minimumValueWidth) {
        if (auto portrait = gui->getTextureCache()->getTexture(player->getAnimation())) {
            const SDL_Rect frame{rect->x + rect->w - side, rect->y, side, std::min(side, rect->h)};
            UiTheme::chart(gui, frame);
            const SDL_Rect inner{frame.x + gap / 2, frame.y + gap / 2, frame.w - gap, frame.h - gap};
            UiTheme::paper(gui, inner);
            int w = 0, h = 0;
            if (fn::sdl::queryTextureSize(portrait, w, h))
                UiArtwork::draw(gui, portrait, UiArtwork::fit(w, h, inner), inner, 0);
            rect = CUtil::rect(rect->x, rect->y, rect->w - side - gap, rect->h);
        }
    }
    const int labelWidth = std::min(std::max(longestLabel, rect->w * 2 / 5), std::max(1, rect->w / 2));
    const int valueWidth = std::max(1, rect->w - labelWidth - gap);
    const int headingHeight = manager->measureText("Attributes", rect->w, "heading").second + gap / 4;
    struct Row {
        const char *label;
        std::string text;
        int top;
        int height;
    };
    std::vector<Row> rows;
    rows.reserve(19);
    int total = 0;
    auto heading = [&](const char *name) {
        if (total)
            total += gap / 2;
        rows.push_back({nullptr, name, total, headingHeight});
        total += headingHeight;
    };
    auto field = [&](const char *label, std::string text, bool freeText = false) {
        // Most values are short numbers. Only variable-length or cramped cells need individual metrics.
        int height = rowHeight;
        if (labelWidth < longestLabel)
            height = std::max(height, manager->measureText(label, labelWidth).second);
        if (freeText || text.size() > 12 || valueWidth < minimumValueWidth)
            height = std::max(height, manager->measureText(text, valueWidth).second);
        rows.push_back({label, std::move(text), total, height});
        total += height;
    };
    auto ratio = [](int current, int maximum) { return std::to_string(current) + " / " + std::to_string(maximum); };
    heading("Identity");
    field("Race", value("Race"), true);
    field("Class", value("Class"), true);
    field("Level", std::to_string(player->getLevel()));
    field("Experience", ratio(player->getExp(), player->getExpForNextLevel()));
    field("Gold", std::to_string(player->getGold()));
    heading("Resources");
    field("Health", ratio(player->getHp(), player->getHpMax()));
    field("Mana", ratio(player->getMana(), player->getManaMax()));
    field("Mana regeneration", std::to_string(player->getManaRegRate()) + " per turn");
    if (auto stats = player->getStats()) {
        heading("Attributes");
        field("Strength", std::to_string(stats->getStrength()));
        field("Agility", std::to_string(stats->getAgility()));
        field("Stamina", std::to_string(stats->getStamina()));
        field("Intelligence", std::to_string(stats->getIntelligence()));
        heading("Combat");
        field("Attack", std::to_string(stats->getAttack()));
        field("Armor", std::to_string(std::min(95, stats->getArmor())) + "%");
        field("Damage", std::to_string(stats->getDmgMin()) + " - " + std::to_string(stats->getDmgMax()));
    }

    const auto content = DetailViewport::contentRect(gui, rect, total);
    sheetMaximum = std::max(0, total - content->h);
    sheetOffset = std::clamp(sheetOffset, 0, sheetMaximum);
    const auto labels = CUtil::rect(content->x, content->y, labelWidth, content->h);
    const auto values = CUtil::rect(content->x + labelWidth + gap, content->y, valueWidth, content->h);
    for (const auto &row : rows) {
        const int y = row.top - sheetOffset;
        if (y + row.height <= 0 || y >= content->h)
            continue;
        if (row.label) {
            manager->drawTextStyled(row.label, labels, "body", UiTheme::Muted, false, y);
            manager->drawTextStyled(row.text, values, "body", UiTheme::Ink, false, y);
        } else {
            manager->drawTextStyled(row.text, content, "heading", UiTheme::Accent, false, y);
            if (y >= 0 && y + row.height <= content->h && values->w > gap * 2)
                UiTheme::rule(gui, {values->x, content->y + y, values->w, row.height});
        }
    }
    DetailViewport::drawScrollHint(gui, rect, content, sheetOffset, sheetMaximum);
}

std::string CGameCharacterPanel::getAbilityDetails(std::shared_ptr<CGui> gui) {
    auto ability = vstd::cast<CInteraction>(selectedAbility.lock());
    auto game = gui ? gui->getGame() : nullptr;
    auto map = game ? game->getMap() : nullptr;
    return ability ? CTooltipHandler::buildAbilityDetails(ability, map ? map->getPlayer() : nullptr)
                   : "Select an ability to read its effects and cost.";
}

void CGameCharacterPanel::renderAbilityDetails(std::shared_ptr<CGui> gui, std::shared_ptr<SDL_Rect> rect,
                                               int frameTime) {
    if (!gui || !rect) {
        return;
    }
    const auto text = getAbilityDetails(gui);
    abilityViewport = *rect;
    abilityMaximum =
        std::max(0, gui->getTextManager()->getWrappedTextureSize(text, std::max(1, rect->w)).second - rect->h);
    abilityOffset = std::clamp(abilityOffset, 0, abilityMaximum);
    gui->getTextManager()->drawTextScrolled(text, rect, -abilityOffset);
}

bool CGameCharacterPanel::mouseWheelEvent(std::shared_ptr<CGui> gui, SDL_EventType type, int x, int y, int wheelX,
                                          int wheelY) {
    auto origin = getLayout() ? getLayout()->getRect(this->ptr<CGameGraphicsObject>()) : nullptr;
    SDL_Point point{x + (origin ? origin->x : 0), y + (origin ? origin->y : 0)};
    if (SDL_PointInRect(&point, &sheetViewport)) {
        sheetOffset =
            static_cast<int>(std::clamp(static_cast<long long>(sheetOffset) - static_cast<long long>(wheelY) * 72, 0LL,
                                        static_cast<long long>(sheetMaximum)));
        return true;
    }
    if (SDL_PointInRect(&point, &abilityViewport)) {
        abilityOffset =
            static_cast<int>(std::clamp(static_cast<long long>(abilityOffset) - static_cast<long long>(wheelY) * 72,
                                        0LL, static_cast<long long>(abilityMaximum)));
        return true;
    }
    return false;
}

bool CGameCharacterPanel::keyboardEvent(std::shared_ptr<CGui> gui, SDL_EventType type, SDL_Keycode key) {
    if (type == SDL_EVENT_KEY_DOWN && (key == SDLK_PAGEUP || key == SDLK_PAGEDOWN)) {
        sheetOffset = std::clamp(sheetOffset + (key == SDLK_PAGEUP ? -1 : 1) * std::max(1, sheetViewport.h - 24), 0,
                                 sheetMaximum);
        abilityOffset = std::clamp(abilityOffset + (key == SDLK_PAGEUP ? -1 : 1) * std::max(1, abilityViewport.h - 24),
                                   0, abilityMaximum);
        return true;
    }
    return CGamePanel::keyboardEvent(gui, type, key);
}
