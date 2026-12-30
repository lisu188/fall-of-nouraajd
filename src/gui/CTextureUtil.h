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

#if defined(GAME_NATIVE_SDL3_RENDER_CONTEXT)
#include "gui/CSdlNativeResources.h"
#include <cstddef>
#include <functional>
#else
#include "gui/CSdlResources.h"
#endif

#include <tuple>
#include <unordered_set>
#include <utility>

class CTextureUtil {
  public:
    using Pixel = std::tuple<Uint8, Uint8, Uint8, Uint8>;
#if defined(GAME_NATIVE_SDL3_RENDER_CONTEXT)
    struct PixelHash {
        std::size_t operator()(const std::pair<int, int> &p) const noexcept {
            return std::hash<int>{}(p.first) ^ (std::hash<int>{}(p.second) << 1);
        }
    };
#else
    using PixelHash = vstd::pair_hash;
#endif
    using Mask = std::unordered_set<std::pair<int, int>, PixelHash>;

    static fn::sdl::TexturePtr calculateAlpha(SDL_Renderer *renderer, fn::sdl::SurfacePtr surface, int targetWidth = 0,
                                              int targetHeight = 0, bool *scaleSafe = nullptr,
                                              bool packRotations = false);
    static Pixel getPixelRgba(SDL_Surface *surface, int x, int y);
    static Uint32 getPixelColor(SDL_Surface *surface, int x, int y);
    static void setPixelColor(SDL_Surface *surface, int x, int y, Pixel color);
    static Mask calculateMask(SDL_Surface *surface);
};
