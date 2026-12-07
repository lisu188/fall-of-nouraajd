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

#if defined(GAME_USE_SDL3) || defined(GAME_NATIVE_SDL3_RENDER_CONTEXT)
#include <SDL3/SDL.h>
#else
#include <SDL.h>
#endif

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

inline bool fillRect(SDL_Renderer *renderer, const SDL_Rect *rect) {
#if SDL_MAJOR_VERSION >= 3
    const auto converted = rect ? toFloatRect(*rect) : SDL_FRect{};
    return SDL_RenderFillRect(renderer, rect ? &converted : nullptr);
#else
    return SDL_RenderFillRect(renderer, rect) == 0;
#endif
}

inline bool drawRect(SDL_Renderer *renderer, const SDL_Rect *rect) {
#if SDL_MAJOR_VERSION >= 3
    const auto converted = rect ? toFloatRect(*rect) : SDL_FRect{};
    return SDL_RenderRect(renderer, rect ? &converted : nullptr);
#else
    return SDL_RenderDrawRect(renderer, rect) == 0;
#endif
}

inline bool clipEnabled(SDL_Renderer *renderer) {
#if SDL_MAJOR_VERSION >= 3
    return SDL_RenderClipEnabled(renderer);
#else
    return SDL_RenderIsClipEnabled(renderer) == SDL_TRUE;
#endif
}

inline bool getClipRect(SDL_Renderer *renderer, SDL_Rect *rect) {
#if SDL_MAJOR_VERSION >= 3
    return SDL_GetRenderClipRect(renderer, rect);
#else
    SDL_RenderGetClipRect(renderer, rect);
    return true;
#endif
}

inline bool setClipRect(SDL_Renderer *renderer, const SDL_Rect *rect) {
#if SDL_MAJOR_VERSION >= 3
    return SDL_SetRenderClipRect(renderer, rect);
#else
    return SDL_RenderSetClipRect(renderer, rect) == 0;
#endif
}

inline bool intersectRects(const SDL_Rect &a, const SDL_Rect &b, SDL_Rect &result) {
    SDL_Rect intersection{};
#if SDL_MAJOR_VERSION >= 3
    const bool intersects = SDL_GetRectIntersection(&a, &b, &intersection);
#else
    const bool intersects = SDL_IntersectRect(&a, &b, &intersection) == SDL_TRUE;
#endif
    result = intersects ? intersection : SDL_Rect{};
    return intersects;
}
} // namespace fn::sdl
