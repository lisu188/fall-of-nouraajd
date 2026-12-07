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

#if defined(GAME_USE_SDL3) || defined(GAME_NATIVE_SDL3_RENDER_CONTEXT)
#include <SDL3/SDL.h>
#else
#include <SDL.h>
#endif

#include <cmath>
#include <limits>
#include <map>
#include <memory>

#if SDL_MAJOR_VERSION < 3
inline constexpr SDL_EventType SDL_EVENT_QUIT = SDL_QUIT;
inline constexpr SDL_EventType SDL_EVENT_KEY_DOWN = SDL_KEYDOWN;
inline constexpr SDL_EventType SDL_EVENT_KEY_UP = SDL_KEYUP;
inline constexpr SDL_EventType SDL_EVENT_TEXT_INPUT = SDL_TEXTINPUT;
inline constexpr SDL_EventType SDL_EVENT_MOUSE_MOTION = SDL_MOUSEMOTION;
inline constexpr SDL_EventType SDL_EVENT_MOUSE_BUTTON_DOWN = SDL_MOUSEBUTTONDOWN;
inline constexpr SDL_EventType SDL_EVENT_MOUSE_BUTTON_UP = SDL_MOUSEBUTTONUP;
inline constexpr SDL_EventType SDL_EVENT_MOUSE_WHEEL = SDL_MOUSEWHEEL;
inline constexpr auto SDL_KMOD_SHIFT = KMOD_SHIFT;
inline constexpr SDL_Keycode SDLK_A = SDLK_a;
inline constexpr SDL_Keycode SDLK_B = SDLK_b;
inline constexpr SDL_Keycode SDLK_C = SDLK_c;
inline constexpr SDL_Keycode SDLK_D = SDLK_d;
inline constexpr SDL_Keycode SDLK_E = SDLK_e;
inline constexpr SDL_Keycode SDLK_F = SDLK_f;
inline constexpr SDL_Keycode SDLK_G = SDLK_g;
inline constexpr SDL_Keycode SDLK_H = SDLK_h;
inline constexpr SDL_Keycode SDLK_I = SDLK_i;
inline constexpr SDL_Keycode SDLK_J = SDLK_j;
inline constexpr SDL_Keycode SDLK_K = SDLK_k;
inline constexpr SDL_Keycode SDLK_L = SDLK_l;
inline constexpr SDL_Keycode SDLK_M = SDLK_m;
inline constexpr SDL_Keycode SDLK_N = SDLK_n;
inline constexpr SDL_Keycode SDLK_O = SDLK_o;
inline constexpr SDL_Keycode SDLK_P = SDLK_p;
inline constexpr SDL_Keycode SDLK_Q = SDLK_q;
inline constexpr SDL_Keycode SDLK_R = SDLK_r;
inline constexpr SDL_Keycode SDLK_S = SDLK_s;
inline constexpr SDL_Keycode SDLK_T = SDLK_t;
inline constexpr SDL_Keycode SDLK_U = SDLK_u;
inline constexpr SDL_Keycode SDLK_V = SDLK_v;
inline constexpr SDL_Keycode SDLK_W = SDLK_w;
inline constexpr SDL_Keycode SDLK_X = SDLK_x;
inline constexpr SDL_Keycode SDLK_Y = SDLK_y;
inline constexpr SDL_Keycode SDLK_Z = SDLK_z;
#endif

namespace fn::sdl {
inline SDL_Keycode keyCode(const SDL_KeyboardEvent &event) {
#if SDL_MAJOR_VERSION >= 3
    return event.key;
#else
    return event.keysym.sym;
#endif
}

inline void setKeyCode(SDL_KeyboardEvent &event, SDL_Keycode key) {
#if SDL_MAJOR_VERSION >= 3
    event.key = key;
#else
    event.keysym.sym = key;
#endif
}

inline Uint16 keyModifiers(const SDL_KeyboardEvent &event) {
#if SDL_MAJOR_VERSION >= 3
    return static_cast<Uint16>(event.mod);
#else
    return event.keysym.mod;
#endif
}

inline const char *inputText(const SDL_TextInputEvent &event) {
#if SDL_MAJOR_VERSION >= 3
    return event.text ? event.text : "";
#else
    return event.text;
#endif
}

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

inline int motionDelta(float value) {
    return pixelCoordinate(std::trunc(value));
}

inline int motionDelta(int value) { return value; }

inline SDL_Point buttonPosition(const SDL_MouseButtonEvent &event) {
    return {pixelCoordinate(event.x), pixelCoordinate(event.y)};
}

inline SDL_Point motionPosition(const SDL_MouseMotionEvent &event) {
    return {pixelCoordinate(event.x), pixelCoordinate(event.y)};
}

inline Uint32 mouseState(SDL_Renderer *renderer, int &x, int &y) {
#if SDL_MAJOR_VERSION >= 3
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
#else
    (void)renderer;
    return SDL_GetMouseState(&x, &y);
#endif
}

inline SDL_Point wheelPosition(const SDL_MouseWheelEvent &event, SDL_Renderer *renderer = nullptr) {
#if SDL_MAJOR_VERSION >= 3
    (void)renderer;
    return {pixelCoordinate(event.mouse_x), pixelCoordinate(event.mouse_y)};
#elif SDL_VERSION_ATLEAST(2, 26, 0)
    (void)renderer;
    return {event.mouseX, event.mouseY};
#else
    SDL_Point position{};
    mouseState(renderer, position.x, position.y);
    return position;
#endif
}

inline SDL_Point wheelSteps(const SDL_MouseWheelEvent &event) {
#if SDL_VERSION_ATLEAST(3, 2, 12)
    return {event.integer_x, event.integer_y};
#elif SDL_MAJOR_VERSION >= 3
    return {motionDelta(event.x), motionDelta(event.y)};
#else
    return {event.x, event.y};
#endif
}

inline bool windowResized(const SDL_Event &event) {
#if SDL_MAJOR_VERSION >= 3
    return event.type == SDL_EVENT_WINDOW_RESIZED || event.type == SDL_EVENT_WINDOW_PIXEL_SIZE_CHANGED;
#else
    return event.type == SDL_WINDOWEVENT && event.window.event == SDL_WINDOWEVENT_SIZE_CHANGED;
#endif
}

inline bool windowMouseLeave(const SDL_Event &event) {
#if SDL_MAJOR_VERSION >= 3
    return event.type == SDL_EVENT_WINDOW_MOUSE_LEAVE;
#else
    return event.type == SDL_WINDOWEVENT && event.window.event == SDL_WINDOWEVENT_LEAVE;
#endif
}

inline Uint32 eventWindowId(const SDL_Event &event) {
    switch (event.type) {
    case SDL_EVENT_KEY_DOWN:
    case SDL_EVENT_KEY_UP:
        return event.key.windowID;
    case SDL_EVENT_TEXT_INPUT:
        return event.text.windowID;
    case SDL_EVENT_MOUSE_BUTTON_DOWN:
    case SDL_EVENT_MOUSE_BUTTON_UP:
        return event.button.windowID;
    case SDL_EVENT_MOUSE_MOTION:
        return event.motion.windowID;
    case SDL_EVENT_MOUSE_WHEEL:
        return event.wheel.windowID;
    default:
        return windowResized(event) || windowMouseLeave(event) ? event.window.windowID : 0;
    }
}

inline bool prepareWindowEvent(SDL_Window *window, SDL_Renderer *renderer, SDL_Event &event) {
    const auto id = eventWindowId(event);
    if (window && id != 0 && id != SDL_GetWindowID(window))
        return false;
#if SDL_MAJOR_VERSION >= 3
    if (window && renderer && id != 0 &&
        (event.type == SDL_EVENT_MOUSE_MOTION || event.type == SDL_EVENT_MOUSE_BUTTON_DOWN ||
         event.type == SDL_EVENT_MOUSE_BUTTON_UP || event.type == SDL_EVENT_MOUSE_WHEEL))
        return SDL_ConvertEventToRenderCoordinates(renderer, &event);
#else
    (void)renderer;
#endif
    return true;
}

inline bool textInputActive(SDL_Window *window) {
#if SDL_MAJOR_VERSION >= 3
    return window && SDL_TextInputActive(window);
#else
    (void)window;
    return SDL_IsTextInputActive() == SDL_TRUE;
#endif
}

inline bool startTextInput(SDL_Window *window) {
#if SDL_MAJOR_VERSION >= 3
    return window && SDL_StartTextInput(window);
#else
    (void)window;
    SDL_StartTextInput();
    return SDL_IsTextInputActive() == SDL_TRUE;
#endif
}

inline void stopTextInput(SDL_Window *window) {
#if SDL_MAJOR_VERSION >= 3
    if (window)
        SDL_StopTextInput(window);
#else
    (void)window;
    SDL_StopTextInput();
#endif
}

class TextInputLease {
  public:
    static std::shared_ptr<TextInputLease> acquire(SDL_Window *window) {
#if SDL_MAJOR_VERSION >= 3
        if (!window)
            return {};
        const auto id = SDL_GetWindowID(window);
        if (!id)
            return {};
#else
        const Uint32 id = 0;
#endif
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
#if SDL_MAJOR_VERSION >= 3
        stopTextInput(SDL_GetWindowFromID(windowId));
#else
        stopTextInput(nullptr);
#endif
    }

  private:
    TextInputLease(Uint32 id, SDL_Window *window) : windowId(id) {
        active = textInputActive(window);
        if (!active) {
            started = startTextInput(window);
            active = started;
        }
    }

    [[maybe_unused]] Uint32 windowId = 0;
    bool started = false;
    bool active = false;
};
} // namespace fn::sdl
