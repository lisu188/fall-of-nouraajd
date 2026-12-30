/*
fall-of-nouraajd c++ dark fantasy game
Copyright (C) 2026 Andrzej Lis
SPDX-License-Identifier: GPL-3.0-or-later
*/
#pragma once

#include <cstdint>
#include <memory>
#include <string>

class CGui;
struct SDL_Rect;

// Pure presentation state. Time and current portrait bounds come from the panel.
struct CCombatFeedback {
    enum class Cue { None, Windup, Flight, Impact, Defeat, Victory };
    Cue cue = Cue::None;
    bool onPlayer = false;
    std::uint64_t start = 0;
    int duration = 0;
    std::string label;

    void draw(const std::shared_ptr<CGui> &gui, const SDL_Rect &player, const SDL_Rect &opponent,
              std::uint64_t now) const;
};
