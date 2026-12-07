/*
fall-of-nouraajd c++ dark fantasy game
Copyright (C) 2026  Andrzej Lis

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

#include "gui/CSdlNativeResources.h"

#include <cmath>
#include <limits>

namespace fn::sdl {
inline bool queryTextureSize(SDL_Texture *texture, int &width, int &height) {
    if (!texture)
        return false;
#if SDL_MAJOR_VERSION >= 3
    float w = 0, h = 0;
    if (!SDL_GetTextureSize(texture, &w, &h) || !std::isfinite(w) || !std::isfinite(h) ||
        w <= 0 || h <= 0 || static_cast<double>(w) > (std::numeric_limits<int>::max)() ||
        static_cast<double>(h) > (std::numeric_limits<int>::max)())
        return false;
#else
    int w = 0, h = 0;
    if (SDL_QueryTexture(texture, nullptr, nullptr, &w, &h) != 0 || w <= 0 || h <= 0)
        return false;
#endif
    width = static_cast<int>(w);
    height = static_cast<int>(h);
    return true;
}
} // namespace fn::sdl
