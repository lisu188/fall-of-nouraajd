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

#include <SDL3/SDL.h>

#include <cmath>
#include <limits>
#include <map>
#include <memory>

namespace fn::sdl {
inline SDL_Keycode keyCode(const SDL_KeyboardEvent &event) { return event.key; }

inline void setKeyCode(SDL_KeyboardEvent &event, SDL_Keycode key) { event.key = key; }

inline Uint16 keyModifiers(const SDL_KeyboardEvent &event) { return static_cast<Uint16>(event.mod); }

inline const char *inputText(const SDL_TextInputEvent &event) { return event.text ? event.text : ""; }

inline int pixelCoordinate(int value) { return value; }

inline int pixelCoordinate(float value) {
    if (!std::isfinite(value))
        return 0;
    const auto pixel = std::floor(static_cast<double>(value));
    if (pixel <= (std::numeric_limits<int>::min)())
        return (std::numeric_limits<int>::min)();
    if (pixel >= (std::numeric_limits<int>::max)())
        return (std::numeric_limits<int>::max)();
    return static_cast<int>(pixel);
}

inline int motionDelta(float value) { return pixelCoordinate(std::trunc(value)); }

inline int motionDelta(int value) { return value; }

inline SDL_Point buttonPosition(const SDL_MouseButtonEvent &event) {
    return {pixelCoordinate(event.x), pixelCoordinate(event.y)};
}

inline SDL_Point motionPosition(const SDL_MouseMotionEvent &event) {
    return {pixelCoordinate(event.x), pixelCoordinate(event.y)};
}

inline Uint32 mouseState(SDL_Renderer *renderer, int &x, int &y) {
    float windowX = 0, windowY = 0;
    const auto buttons = SDL_GetMouseState(&windowX, &windowY);
    float renderX = windowX, renderY = windowY;
    if (renderer && !SDL_RenderCoordinatesFromWindow(renderer, windowX, windowY, &renderX, &renderY)) {
        renderX = windowX;
        renderY = windowY;
    }
    x = pixelCoordinate(renderX);
    y = pixelCoordinate(renderY);
    return buttons;
}

inline SDL_Point wheelPosition(const SDL_MouseWheelEvent &event, SDL_Renderer *renderer = nullptr) {
    (void)renderer;
    return {pixelCoordinate(event.mouse_x), pixelCoordinate(event.mouse_y)};
}

inline SDL_Point wheelSteps(const SDL_MouseWheelEvent &event) { return {event.integer_x, event.integer_y}; }

inline bool windowResized(const SDL_Event &event) {
    return event.type == SDL_EVENT_WINDOW_RESIZED || event.type == SDL_EVENT_WINDOW_PIXEL_SIZE_CHANGED;
}

inline bool windowMouseLeave(const SDL_Event &event) { return event.type == SDL_EVENT_WINDOW_MOUSE_LEAVE; }

inline bool windowCancelsPointer(const SDL_Event &event) {
    return windowMouseLeave(event) || event.type == SDL_EVENT_WINDOW_FOCUS_LOST;
}

inline bool isModalInput(Uint32 type) {
    switch (type) {
    case SDL_EVENT_KEY_DOWN:
    case SDL_EVENT_KEY_UP:
    case SDL_EVENT_TEXT_INPUT:
    case SDL_EVENT_TEXT_EDITING:
    case SDL_EVENT_MOUSE_BUTTON_DOWN:
    case SDL_EVENT_MOUSE_BUTTON_UP:
    case SDL_EVENT_MOUSE_MOTION:
    case SDL_EVENT_MOUSE_WHEEL:
        return true;
    default:
        return false;
    }
}

inline Uint32 eventWindowId(const SDL_Event &event) {
    switch (event.type) {
    case SDL_EVENT_KEY_DOWN:
    case SDL_EVENT_KEY_UP:
        return event.key.windowID;
    case SDL_EVENT_TEXT_INPUT:
        return event.text.windowID;
    case SDL_EVENT_TEXT_EDITING:
        return event.edit.windowID;
    case SDL_EVENT_MOUSE_BUTTON_DOWN:
    case SDL_EVENT_MOUSE_BUTTON_UP:
        return event.button.windowID;
    case SDL_EVENT_MOUSE_MOTION:
        return event.motion.windowID;
    case SDL_EVENT_MOUSE_WHEEL:
        return event.wheel.windowID;
    default:
        return windowResized(event) || windowCancelsPointer(event) ? event.window.windowID : 0;
    }
}

inline bool prepareWindowEvent(SDL_Window *window, SDL_Renderer *renderer, SDL_Event &event) {
    const auto id = eventWindowId(event);
    if (window && id != 0 && id != SDL_GetWindowID(window))
        return false;
    if (window && renderer && id != 0 &&
        (event.type == SDL_EVENT_MOUSE_MOTION || event.type == SDL_EVENT_MOUSE_BUTTON_DOWN ||
         event.type == SDL_EVENT_MOUSE_BUTTON_UP || event.type == SDL_EVENT_MOUSE_WHEEL))
        return SDL_ConvertEventToRenderCoordinates(renderer, &event);
    return true;
}

inline bool textInputActive(SDL_Window *window) { return window && SDL_TextInputActive(window); }

inline bool startTextInput(SDL_Window *window) { return window && SDL_StartTextInput(window); }

inline void stopTextInput(SDL_Window *window) {
    if (window)
        SDL_StopTextInput(window);
}

class TextInputLease {
  public:
    static std::shared_ptr<TextInputLease> acquire(SDL_Window *window) {
        if (!window)
            return {};
        const auto id = SDL_GetWindowID(window);
        if (!id)
            return {};
        static std::map<Uint32, std::weak_ptr<TextInputLease>> leases;
        for (auto it = leases.begin(); it != leases.end();) {
            if (it->second.expired())
                it = leases.erase(it);
            else
                ++it;
        }
        if (auto active = leases[id].lock())
            return active;
        auto lease = std::shared_ptr<TextInputLease>(new TextInputLease(id, window));
        if (!lease->active)
            return {};
        leases[id] = lease;
        return lease;
    }

    TextInputLease(const TextInputLease &) = delete;
    TextInputLease &operator=(const TextInputLease &) = delete;

    ~TextInputLease() {
        if (!started)
            return;
        stopTextInput(SDL_GetWindowFromID(windowId));
    }

  private:
    TextInputLease(Uint32 id, SDL_Window *window) : windowId(id) {
        active = textInputActive(window);
        if (!active) {
            started = startTextInput(window);
            active = started;
        }
    }

    Uint32 windowId = 0;
    bool started = false;
    bool active = false;
};
} // namespace fn::sdl
