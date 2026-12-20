/*
fall-of-nouraajd c++ dark fantasy game
Copyright (C) 2026 Andrzej Lis
SPDX-License-Identifier: GPL-3.0-or-later
*/
#pragma once
#include "core/CUtil.h"
#include "gui/CSdlDraw.h"

#include "gui/CGui.h"
#include <algorithm>
#include <cmath>

namespace UiTheme {
inline constexpr SDL_Color Background{234, 212, 165, 255};
inline constexpr SDL_Color Panel{241, 223, 184, 255};
inline constexpr SDL_Color Selection{220, 190, 135, 255};
inline constexpr SDL_Color Text{39, 25, 15, 255};
inline constexpr SDL_Color Ink = Text;
inline constexpr SDL_Color Ivory{255, 242, 208, 255};
inline constexpr SDL_Color Muted{84, 58, 38, 255};
inline constexpr SDL_Color Accent{104, 49, 16, 255};
inline constexpr SDL_Color Danger{119, 30, 28, 255};
inline constexpr SDL_Color Border{144, 98, 53, 255};
inline constexpr SDL_Color Success{40, 64, 33, 255};

void wash(SDL_Renderer *renderer, SDL_Rect rect, SDL_Color color);
void chart(const std::shared_ptr<CGui> &gui, SDL_Rect rect);
void paper(const std::shared_ptr<CGui> &gui, SDL_Rect rect);
void scroll(const std::shared_ptr<CGui> &gui, SDL_Rect rect);
void rule(const std::shared_ptr<CGui> &gui, SDL_Rect rect);
void plate(const std::shared_ptr<CGui> &gui, SDL_Rect rect, bool pressed, bool enabled, bool focused,
           bool hovered = false);

inline int scaled(const std::shared_ptr<CGui> &gui, int value) {
    return std::max(1, static_cast<int>(std::lround(value * (gui ? gui->getUiScale() : 1.0))));
}

inline std::shared_ptr<SDL_Rect> inset(const std::shared_ptr<SDL_Rect> &rect, int padding) {
    return CUtil::rect(rect->x + padding, rect->y + padding, std::max(0, rect->w - 2 * padding),
                       std::max(0, rect->h - 2 * padding));
}

inline void fill(SDL_Renderer *renderer, const SDL_Rect &rect, SDL_Color color) {
    if (!renderer || rect.w <= 0 || rect.h <= 0)
        return;
    SDL_SetRenderDrawColor(renderer, color.r, color.g, color.b, color.a);
    fn::sdl::fillRect(renderer, &rect);
}

inline void stroke(SDL_Renderer *renderer, const SDL_Rect &rect, SDL_Color color) {
    if (!renderer || rect.w <= 0 || rect.h <= 0)
        return;
    SDL_SetRenderDrawColor(renderer, color.r, color.g, color.b, color.a);
    fn::sdl::drawRect(renderer, &rect);
}
} // namespace UiTheme
