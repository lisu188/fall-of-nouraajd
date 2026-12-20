/*
fall-of-nouraajd c++ dark fantasy game
Copyright (C) 2026 Andrzej Lis
SPDX-License-Identifier: GPL-3.0-or-later
*/
#pragma once

#include "core/CScopeExit.h"
#include "gui/CGui.h"
#include <SDL3/SDL.h>

#include <exception>
#include <filesystem>
#include <iostream>
#include <memory>
#include <string>
#include <string_view>

namespace ui_profile {
template <typename SetVariable = decltype(&SDL_setenv_unsafe)>
[[nodiscard]] bool configureDisplay(const std::filesystem::path &preferences,
                                    SetVariable setVariable = SDL_setenv_unsafe) {
    const auto path = preferences.u8string();
    const std::string utf8(path.begin(), path.end());
    return setVariable("SDL_VIDEO_DRIVER", "dummy", 1) == 0 && setVariable("SDL_AUDIO_DRIVER", "dummy", 1) == 0 &&
           setVariable("SDL_RENDER_DRIVER", "software", 1) == 0 &&
           setVariable("GAME_UI_PREFERENCES_PATH", utf8.c_str(), 1) == 0;
}

inline bool isIsolatedDisplay(SDL_Renderer *renderer) {
    const char *video = SDL_GetCurrentVideoDriver();
    const char *driver = renderer ? SDL_GetRendererName(renderer) : nullptr;
    return video && std::string_view(video) == "dummy" && driver && std::string_view(driver) == "software";
}

template <typename Profile> int runWithDisplay(Profile profile) {
    constexpr int sessionError = 7;
    const auto gui = std::make_shared<CGui>();
    int result = sessionError;
    bool shutdownFailed = false;
    {
        const CScopeExit cleanup([&]() noexcept {
            try {
                gui->shutdown();
            } catch (...) {
                shutdownFailed = true;
            }
        });
        try {
            if (isIsolatedDisplay(gui->getRenderer())) {
                result = profile(gui);
            } else {
                std::cerr << "Refusing a non-isolated or non-software renderer.\n";
                result = 4;
            }
        } catch (const std::exception &error) {
            std::cerr << "Profile failed: " << error.what() << '\n';
        } catch (...) {
            std::cerr << "Profile failed.\n";
        }
    }
    if (shutdownFailed) {
        std::cerr << "GUI shutdown failed.\n";
        if (result == 0)
            return sessionError;
    }
    return result;
}
} // namespace ui_profile
