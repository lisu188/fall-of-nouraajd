/*
fall-of-nouraajd c++ dark fantasy game
Copyright (C) 2026 Andrzej Lis
SPDX-License-Identifier: GPL-3.0-or-later
*/
#include "gui/panel/CCombatFeedback.h"

#include "core/CMonotonicClock.h"
#include "gui/CTextManager.h"
#include "gui/CUiTheme.h"

#include <algorithm>
#include <cmath>

void CCombatFeedback::draw(const std::shared_ptr<CGui> &gui, const SDL_Rect &player, const SDL_Rect &opponent,
                           std::uint64_t now) const {
    if (cue == Cue::None || duration <= 0 || !gui || !gui->getRenderer())
        return;
    auto renderer = gui->getRenderer();
    const double t = std::min(1.0, static_cast<double>(game_clock::elapsedMilliseconds(start, now)) / duration);
    const auto &portrait = onPlayer ? player : opponent;
    const int cx = portrait.x + portrait.w / 2;
    const int cy = portrait.y + portrait.h / 2;
    const auto scale = [&](int pixels) { return UiTheme::scaled(gui, pixels); };
    constexpr SDL_Color gold{235, 169, 64, 255};
    if (cue == Cue::Flight) {
        const int fromX = player.x + player.w / 2;
        const int fromY = player.y + player.h / 2;
        const int arc = std::min(scale(60), std::min(player.h, opponent.h) / 3);
        for (int i = 8; i >= 0; --i) {
            const double p = t - i * 0.032;
            if (p < 0)
                continue;
            const int x = static_cast<int>(std::lerp(fromX, cx, p));
            const int y = static_cast<int>(std::lerp(fromY, cy, p) - 4.0 * arc * p * (1.0 - p));
            const int r = scale(10 - i);
            UiTheme::wash(renderer, {x - r, y - r, 2 * r, 2 * r}, {199, 82, 16, static_cast<Uint8>(190 - 18 * i)});
            UiTheme::fill(renderer, {x - r / 2, y - r / 2, r, r}, i == 0 ? UiTheme::Ivory : gold);
            if (i == 0) {
                UiTheme::fill(renderer, {x - 2 * r, y, 4 * r, 1}, UiTheme::Ivory);
                UiTheme::fill(renderer, {x, y - 2 * r, 1, 4 * r}, UiTheme::Ivory);
            }
        }
        return;
    }

    const bool healing = label.starts_with('+');
    const bool highlight = cue == Cue::Windup || cue == Cue::Victory;
    const auto ink = highlight ? gold : (healing ? UiTheme::Success : UiTheme::Danger);
    auto wash = cue == Cue::Defeat ? UiTheme::Text : ink;
    const double intensity = cue == Cue::Impact ? 1.0 - t : t;
    wash.a = static_cast<Uint8>((cue == Cue::Defeat ? 195 : 115) * intensity);
    UiTheme::wash(renderer, portrait, wash);
    if (cue != Cue::Defeat)
        UiTheme::stroke(renderer, portrait, ink);
    if (label.empty())
        return;
    const auto text = gui->getTextManager();
    const auto [width, height] = text->measureText(label, 0, "body");
    const int padding = scale(8);
    const int badgeWidth = width + 2 * padding;
    const int offset = cue == Cue::Impact ? static_cast<int>((1.0 - t) * std::min(scale(38), portrait.h / 4)) : 0;
    auto bounds = CUtil::rect(portrait.x + std::max(0, portrait.w - badgeWidth - padding),
                              portrait.y + padding + offset, badgeWidth, height + padding);
    UiTheme::fill(renderer, *bounds, highlight ? UiTheme::Text : ink);
    UiTheme::stroke(renderer, *bounds, gold);
    text->drawTextStyled(label, bounds, "body", UiTheme::Ivory, true);
}
