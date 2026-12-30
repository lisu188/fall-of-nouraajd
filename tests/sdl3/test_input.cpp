#include "core/CSdlInput.h"
#include "gui/CSdlRuntime.h"

#include <SDL3/SDL_main.h>
#include <cstdlib>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>

namespace {
void require(bool condition, const char *message) {
    if (!condition)
        throw std::runtime_error(std::string(message) + ": " + SDL_GetError());
}

void testKeyboard() {
    SDL_Event event{};
    event.type = SDL_EVENT_KEY_DOWN;
    event.key.mod = SDL_KMOD_SHIFT;
    event.key.repeat = true;
    fn::sdl::setKeyCode(event.key, SDLK_A);
    require(fn::sdl::keyCode(event.key) == SDLK_A, "key code");
    require((fn::sdl::keyModifiers(event.key) & SDL_KMOD_SHIFT) != 0, "shift modifier");
    fn::sdl::setKeyCode(event.key, SDLK_RIGHT);
    require(fn::sdl::keyCode(event.key) == SDLK_RIGHT && event.key.repeat, "remap preserves repeat");
    event = {};
    event.type = SDL_EVENT_TEXT_INPUT;
    require(std::string(fn::sdl::inputText(event.text)).empty(), "null text input");
    event.text.text = "Zażółć";
    require(std::string(fn::sdl::inputText(event.text)) == "Zażółć", "UTF-8 input");
}

void testCoordinates() {
    require(fn::sdl::pixelCoordinate(12.75f) == 12 && fn::sdl::pixelCoordinate(-0.25f) == -1, "pixel rounding");
    require(fn::sdl::motionDelta(-0.75f) == 0 && fn::sdl::motionDelta(-1.75f) == -1, "relative deltas");
    require(fn::sdl::pixelCoordinate(std::numeric_limits<float>::quiet_NaN()) == 0, "non-finite coordinate");
    auto first = fn::sdl::createWindowRenderer(200, 200, 20, 20, true);
    auto second = fn::sdl::createWindowRenderer(200, 200, 20, 20, true);
    const auto id = SDL_GetWindowID(first.window.get());
    const auto otherId = SDL_GetWindowID(second.window.get());
    require(id != 0 && otherId != 0 && id != otherId, "distinct window IDs");
    require(SDL_SetRenderLogicalPresentation(first.renderer.get(), 100, 100, SDL_LOGICAL_PRESENTATION_STRETCH),
            "configure logical render coordinates");
    SDL_Event event{};
    event.type = SDL_EVENT_MOUSE_BUTTON_DOWN;
    event.button.windowID = id;
    event.button.x = 51.5f;
    event.button.y = 70.0f;
    require(fn::sdl::prepareWindowEvent(first.window.get(), first.renderer.get(), event), "convert button");
    auto point = fn::sdl::buttonPosition(event.button);
    require(point.x == 25 && point.y == 35, "logical button position");
    event.button.windowID = otherId;
    require(!fn::sdl::prepareWindowEvent(first.window.get(), first.renderer.get(), event), "reject foreign input");

    event = {};
    event.type = SDL_EVENT_MOUSE_MOTION;
    event.motion.windowID = id;
    event.motion.x = 80.0f;
    event.motion.y = 60.0f;
    event.motion.xrel = 10.0f;
    event.motion.yrel = -6.0f;
    require(fn::sdl::prepareWindowEvent(first.window.get(), first.renderer.get(), event), "convert motion");
    point = fn::sdl::motionPosition(event.motion);
    require(point.x == 40 && point.y == 30, "logical motion position");
    require(fn::sdl::motionDelta(event.motion.xrel) == 5 && fn::sdl::motionDelta(event.motion.yrel) == -3,
            "logical relative motion");

    event = {};
    event.type = SDL_EVENT_MOUSE_WHEEL;
    event.wheel.windowID = id;
    event.wheel.mouse_x = 40.0f;
    event.wheel.mouse_y = 30.0f;
    event.wheel.x = 0.25f;
    event.wheel.y = -1.5f;
    event.wheel.integer_x = 0;
    event.wheel.integer_y = -1;
    require(fn::sdl::prepareWindowEvent(first.window.get(), first.renderer.get(), event), "convert wheel");
    point = fn::sdl::wheelPosition(event.wheel);
    const auto steps = fn::sdl::wheelSteps(event.wheel);
    require(point.x == 20 && point.y == 15 && steps.x == 0 && steps.y == -1, "wheel location and ticks");

    event = {};
    event.type = SDL_EVENT_WINDOW_RESIZED;
    event.window.windowID = id;
    require(fn::sdl::windowResized(event) && fn::sdl::eventWindowId(event) == id, "window resize");
    event.type = SDL_EVENT_WINDOW_PIXEL_SIZE_CHANGED;
    require(fn::sdl::windowResized(event), "pixel resize");
    event.type = SDL_EVENT_WINDOW_MOUSE_LEAVE;
    require(fn::sdl::windowMouseLeave(event), "mouse leave");
    event.window.windowID = otherId;
    require(!fn::sdl::prepareWindowEvent(first.window.get(), first.renderer.get(), event), "foreign mouse leave");
    event.type = SDL_EVENT_WINDOW_FOCUS_LOST;
    require(!fn::sdl::prepareWindowEvent(first.window.get(), first.renderer.get(), event), "foreign focus loss");
    event.window.windowID = id;
    require(fn::sdl::prepareWindowEvent(first.window.get(), first.renderer.get(), event), "own focus loss");
    event = {};
    event.type = SDL_EVENT_TEXT_EDITING;
    event.edit.windowID = otherId;
    require(!fn::sdl::prepareWindowEvent(first.window.get(), first.renderer.get(), event), "foreign composition");
    event.edit.windowID = id;
    require(fn::sdl::prepareWindowEvent(first.window.get(), first.renderer.get(), event), "own composition");
    event = {};
    event.type = SDL_EVENT_MOUSE_BUTTON_UP;
    event.button.x = 44.0f;
    event.button.y = 66.0f;
    require(fn::sdl::prepareWindowEvent(first.window.get(), first.renderer.get(), event), "windowless fixture");
    point = fn::sdl::buttonPosition(event.button);
    require(point.x == 44 && point.y == 66, "synthetic coordinates remain unchanged");
}

void testTextLeases() {
    auto first = fn::sdl::createWindowRenderer(64, 64, 20, 20, true);
    auto second = fn::sdl::createWindowRenderer(64, 64, 20, 20, true);
    auto *one = first.window.get();
    auto *two = second.window.get();
    fn::sdl::stopTextInput(one);
    fn::sdl::stopTextInput(two);
    require(!fn::sdl::TextInputLease::acquire(nullptr), "reject null window");
    auto a = fn::sdl::TextInputLease::acquire(one);
    auto b = fn::sdl::TextInputLease::acquire(one);
    auto c = fn::sdl::TextInputLease::acquire(two);
    require(a && b && c && a == b && a != c, "share leases only within a window");
    require(fn::sdl::textInputActive(one) && fn::sdl::textInputActive(two), "text input enabled");
    a.reset();
    require(fn::sdl::textInputActive(one), "remaining lease retains input");
    b.reset();
    require(!fn::sdl::textInputActive(one) && fn::sdl::textInputActive(two), "independent windows");
    c.reset();
    require(!fn::sdl::textInputActive(two), "last lease stops owned input");
    require(fn::sdl::startTextInput(one), "external text input");
    a = fn::sdl::TextInputLease::acquire(one);
    require(a != nullptr, "borrow external input");
    a.reset();
    require(fn::sdl::textInputActive(one), "external input remains active");
    fn::sdl::stopTextInput(one);
    a = fn::sdl::TextInputLease::acquire(one);
    require(a != nullptr, "lease before destruction");
    first.renderer.reset();
    first.window.reset();
    a.reset();
}
} // namespace

int main(int, char **) {
    if (!SDL_Init(SDL_INIT_VIDEO))
        return EXIT_FAILURE;
    int result = EXIT_SUCCESS;
    try {
        testKeyboard();
        testCoordinates();
        testTextLeases();
    } catch (const std::exception &error) {
        std::cerr << error.what() << '\n';
        result = EXIT_FAILURE;
    }
    SDL_Quit();
    return result;
}
