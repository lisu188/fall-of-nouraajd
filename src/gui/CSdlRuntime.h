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

#include <stdexcept>
#include <string>
#include <utility>

namespace fn::sdl {
inline bool ensureVideoInitialized() {
    if ((SDL_WasInit(SDL_INIT_VIDEO) & SDL_INIT_VIDEO) != 0)
        return true;
#if SDL_MAJOR_VERSION >= 3
    return SDL_Init(SDL_INIT_VIDEO);
#else
    return SDL_Init(SDL_INIT_VIDEO) == 0;
#endif
}

struct WindowRenderer {
    WindowPtr window;
    RendererPtr renderer;

    WindowRenderer(WindowPtr &&window, RendererPtr &&renderer)
        : window(std::move(window)), renderer(std::move(renderer)) {}

    WindowRenderer(WindowRenderer &&) = default;
    WindowRenderer &operator=(WindowRenderer &&) = delete;
};

inline WindowRenderer createWindowRenderer(int width, int height, int minWidth, int minHeight, bool hidden = false) {
    if (width <= 0 || height <= 0 || minWidth < 0 || minHeight < 0)
        throw std::invalid_argument("Invalid SDL window dimensions");
    if (!ensureVideoInitialized())
        throw std::runtime_error(std::string("SDL video initialization failed: ") + SDL_GetError());

    SDL_Window *rawWindow = nullptr;
    SDL_Renderer *rawRenderer = nullptr;
    const auto flags = SDL_WINDOW_RESIZABLE | (hidden ? SDL_WINDOW_HIDDEN : 0);
#if SDL_MAJOR_VERSION >= 3
    const bool created = SDL_CreateWindowAndRenderer("", width, height, flags, &rawWindow, &rawRenderer);
#else
    const bool created = SDL_CreateWindowAndRenderer(width, height, flags, &rawWindow, &rawRenderer) == 0;
#endif
    WindowRenderer result{WindowPtr(rawWindow), RendererPtr(rawRenderer)};
    if (!created || !result.window || !result.renderer)
        throw std::runtime_error(std::string("SDL window/renderer creation failed: ") + SDL_GetError());

#if SDL_MAJOR_VERSION >= 3
    if (!SDL_SetWindowMinimumSize(result.window.get(), minWidth, minHeight))
        throw std::runtime_error(std::string("SDL minimum window size failed: ") + SDL_GetError());
#else
    SDL_SetWindowMinimumSize(result.window.get(), minWidth, minHeight);
#endif
    return result;
}

inline bool setDesktopFullscreen(SDL_Window *window, bool enabled) {
    if (!window)
        return false;
#if SDL_MAJOR_VERSION >= 3
    return (!enabled || SDL_SetWindowFullscreenMode(window, nullptr)) && SDL_SetWindowFullscreen(window, enabled);
#else
    return SDL_SetWindowFullscreen(window, enabled ? SDL_WINDOW_FULLSCREEN_DESKTOP : 0) == 0;
#endif
}
} // namespace fn::sdl
