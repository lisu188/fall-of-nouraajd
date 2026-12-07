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

#include <concepts>
#include <functional>
#include <memory>

namespace fn::sdl {
template <typename T, auto Destroy>
    requires requires(T *resource) {
        { std::invoke(Destroy, resource) } -> std::same_as<void>;
    }
struct ResourceDeleter {
    void operator()(T *resource) const noexcept {
        if (resource) {
            std::invoke(Destroy, resource);
        }
    }
};

#if SDL_MAJOR_VERSION >= 3
using SurfaceDeleter = ResourceDeleter<SDL_Surface, SDL_DestroySurface>;
#else
using SurfaceDeleter = ResourceDeleter<SDL_Surface, SDL_FreeSurface>;
#endif
using TextureDeleter = ResourceDeleter<SDL_Texture, SDL_DestroyTexture>;
using RendererDeleter = ResourceDeleter<SDL_Renderer, SDL_DestroyRenderer>;
using WindowDeleter = ResourceDeleter<SDL_Window, SDL_DestroyWindow>;

using SurfacePtr = std::unique_ptr<SDL_Surface, SurfaceDeleter>;
using TexturePtr = std::unique_ptr<SDL_Texture, TextureDeleter>;
using RendererPtr = std::unique_ptr<SDL_Renderer, RendererDeleter>;
using WindowPtr = std::unique_ptr<SDL_Window, WindowDeleter>;
} // namespace fn::sdl
