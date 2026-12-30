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

#include "core/CScopeExit.h"

#include <SDL3/SDL.h>

#include <type_traits>

namespace fn::sdl {
template <typename Result> constexpr bool succeeded(Result result) {
    if constexpr (std::is_same_v<Result, bool>)
        return result;
    else
        return result == 0;
}

inline SDL_FRect toFloatRect(const SDL_Rect &rect) {
    return {static_cast<float>(rect.x), static_cast<float>(rect.y), static_cast<float>(rect.w),
            static_cast<float>(rect.h)};
}

inline bool setDrawColor(SDL_Renderer *renderer, SDL_Color color) {
    return SDL_SetRenderDrawColor(renderer, color.r, color.g, color.b, color.a);
}

inline bool clearRenderer(SDL_Renderer *renderer) { return SDL_RenderClear(renderer); }

inline bool presentRenderer(SDL_Renderer *renderer) { return SDL_RenderPresent(renderer); }

inline bool fillRect(SDL_Renderer *renderer, const SDL_Rect *rect) {
    const auto converted = rect ? toFloatRect(*rect) : SDL_FRect{};
    return SDL_RenderFillRect(renderer, rect ? &converted : nullptr);
}

template <typename Draw> void drawBlended(SDL_Renderer *renderer, const Draw &draw) {
    SDL_BlendMode previous = SDL_BLENDMODE_NONE;
    if (!SDL_GetRenderDrawBlendMode(renderer, &previous))
        return;
    const CScopeExit restore{[renderer, previous]() noexcept { SDL_SetRenderDrawBlendMode(renderer, previous); }};
    if (SDL_SetRenderDrawBlendMode(renderer, SDL_BLENDMODE_BLEND))
        draw();
}

inline bool drawRect(SDL_Renderer *renderer, const SDL_Rect *rect) {
    const auto converted = rect ? toFloatRect(*rect) : SDL_FRect{};
    return SDL_RenderRect(renderer, rect ? &converted : nullptr);
}

inline bool clipEnabled(SDL_Renderer *renderer) { return SDL_RenderClipEnabled(renderer); }

inline bool getClipRect(SDL_Renderer *renderer, SDL_Rect *rect) { return SDL_GetRenderClipRect(renderer, rect); }

inline bool setClipRect(SDL_Renderer *renderer, const SDL_Rect *rect) { return SDL_SetRenderClipRect(renderer, rect); }

inline bool intersectRects(const SDL_Rect &a, const SDL_Rect &b, SDL_Rect &result) {
    SDL_Rect intersection{};
    const bool intersects = SDL_GetRectIntersection(&a, &b, &intersection);
    result = intersects ? intersection : SDL_Rect{};
    return intersects;
}
} // namespace fn::sdl
