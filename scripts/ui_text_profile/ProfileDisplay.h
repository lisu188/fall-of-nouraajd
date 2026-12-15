/*
fall-of-nouraajd c++ dark fantasy game
Copyright (C) 2026 Andrzej Lis
SPDX-License-Identifier: GPL-3.0-or-later
*/
#pragma once

#include <SDL3/SDL.h>

#include <filesystem>
#include <string_view>

namespace ui_profile {
inline void configureDisplay(const std::filesystem::path &preferences) {
    SDL_setenv_unsafe("SDL_VIDEO_DRIVER", "dummy", 1);
    SDL_setenv_unsafe("SDL_AUDIO_DRIVER", "dummy", 1);
    SDL_setenv_unsafe("SDL_RENDER_DRIVER", "software", 1);
    SDL_setenv_unsafe("GAME_UI_PREFERENCES_PATH", preferences.string().c_str(), 1);
}

inline bool isIsolatedDisplay(SDL_Renderer *renderer) {
    const char *video = SDL_GetCurrentVideoDriver();
    const char *driver = renderer ? SDL_GetRendererName(renderer) : nullptr;
    return video && std::string_view(video) == "dummy" && driver && std::string_view(driver) == "software";
}
} // namespace ui_profile
