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

#include "gui/CSdlDraw.h"
#include "gui/CSdlNativeResources.h"

namespace fn::sdl {
inline SurfacePtr createRgbaSurface(int width, int height) {
#if SDL_MAJOR_VERSION >= 3
    return SurfacePtr(SDL_CreateSurface(width, height, SDL_PIXELFORMAT_RGBA32));
#else
    return SurfacePtr(SDL_CreateRGBSurfaceWithFormat(0, width, height, 32, SDL_PIXELFORMAT_RGBA32));
#endif
}

inline SurfacePtr createRgbSurface(int width, int height) {
#if SDL_MAJOR_VERSION >= 3
    return SurfacePtr(SDL_CreateSurface(width, height, SDL_PIXELFORMAT_XRGB8888));
#else
    return SurfacePtr(SDL_CreateRGBSurface(0, width, height, 32, 0, 0, 0, 0));
#endif
}

inline SurfacePtr convertRgbaSurface(SDL_Surface *surface) {
#if SDL_MAJOR_VERSION >= 3
    return SurfacePtr(SDL_ConvertSurface(surface, SDL_PIXELFORMAT_RGBA32));
#else
    return SurfacePtr(SDL_ConvertSurfaceFormat(surface, SDL_PIXELFORMAT_RGBA32, 0));
#endif
}

inline bool fillSurface(SDL_Surface *surface, const SDL_Rect *rect, SDL_Color color) {
    if (!surface)
        return false;
#if SDL_MAJOR_VERSION >= 3
    const auto pixel = SDL_MapSurfaceRGBA(surface, color.r, color.g, color.b, color.a);
    return SDL_FillSurfaceRect(surface, rect, pixel);
#else
    const auto pixel = SDL_MapRGBA(surface->format, color.r, color.g, color.b, color.a);
    return SDL_FillRect(surface, rect, pixel) == 0;
#endif
}
} // namespace fn::sdl
