/*
fall-of-nouraajd c++ dark fantasy game
Copyright (C) 2026 Andrzej Lis
SPDX-License-Identifier: GPL-3.0-or-later
*/
#pragma once

#include <SDL3/SDL_keycode.h>
#include <SDL3/SDL_rect.h>
#include <algorithm>
#include <optional>

namespace TextLayout {
struct ScrollRange {
    int &offset;
    int maximum;

    void moveBy(long long delta) const { offset = static_cast<int>(std::clamp<long long>(offset + delta, 0, maximum)); }

    void scrollWheel(int wheelY, long long step) const { moveBy(-step * wheelY); }

    bool wheelInside(const SDL_Rect &viewport, SDL_Point point, int wheelY, int step = 72) const {
        if (!SDL_PointInRect(&point, &viewport))
            return false;
        scrollWheel(wheelY, step);
        return true;
    }

    // Omit the line step when the arrow keys select answers or dialog options.
    bool handleKey(SDL_Keycode key, int pageStep, std::optional<int> lineStep = {}) const {
        if (key == SDLK_PAGEUP || key == SDLK_PAGEDOWN)
            moveBy(key == SDLK_PAGEUP ? -pageStep : pageStep);
        else if (lineStep && (key == SDLK_UP || key == SDLK_DOWN))
            moveBy(key == SDLK_UP ? -*lineStep : *lineStep);
        else if (key == SDLK_HOME || key == SDLK_END)
            offset = key == SDLK_HOME ? 0 : maximum;
        else
            return false;
        return true;
    }
};
} // namespace TextLayout
