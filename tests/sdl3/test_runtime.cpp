#include "core/CSdlStatus.h"
#include "gui/CSdlRuntime.h"

#include <SDL3/SDL_main.h>
#include <cstdlib>
#include <iostream>
#include <stdexcept>
#include <string>

namespace {
void require(bool condition, const char *message) {
    if (!condition)
        throw std::runtime_error(std::string(message) + ": " + SDL_GetError());
}

void testStatus() {
    int calls = 0, errors = 0;
    auto onError = [&] { ++errors; };
    require(fn::sdl::callChecked([&] { ++calls; return true; }, onError), "bool success");
    require(!fn::sdl::callChecked([&] { ++calls; return false; }, onError), "bool failure");
    require(fn::sdl::callChecked([&] { ++calls; return 0; }, onError) == 0, "integer success");
    require(fn::sdl::callChecked([&] { ++calls; return 1; }, onError) == 1, "positive integer");
    require(fn::sdl::callChecked([&] { ++calls; return -1; }, onError) == -1, "integer failure");
    require(fn::sdl::callChecked([&] { ++calls; return &calls; }, onError) == &calls, "pointer success");
    require(fn::sdl::callChecked([&]() -> int * { ++calls; return nullptr; }, onError) == nullptr, "pointer failure");
    fn::sdl::callChecked([&] { ++calls; }, onError);
    require(calls == 8 && errors == 3, "callbacks executed exactly once, errors only on failure");
}

void testRuntime() {
    require(fn::sdl::ensureVideoInitialized(), "initialize video");
    require(fn::sdl::ensureVideoInitialized(), "initialize video again");
    SDL_QuitSubSystem(SDL_INIT_VIDEO);
    require((SDL_WasInit(SDL_INIT_VIDEO) & SDL_INIT_VIDEO) == 0, "initialization must not increment twice");

    {
        auto first = fn::sdl::createWindowRenderer(64, 64, 32, 32, true);
        auto second = fn::sdl::createWindowRenderer(80, 80, 40, 40, true);
        require(first.window && first.renderer && second.window && second.renderer, "independent windows");
        int width = 0, height = 0;
        require(SDL_GetWindowMinimumSize(first.window.get(), &width, &height), "read minimum window size");
        require(width == 32 && height == 32, "minimum window size");
        fn::sdl::SurfacePtr surface(SDL_CreateSurface(2, 2, SDL_PIXELFORMAT_RGBA32));
        require(surface != nullptr, "surface ownership");
        fn::sdl::TexturePtr texture(SDL_CreateTextureFromSurface(first.renderer.get(), surface.get()));
        require(texture != nullptr, "texture ownership");
        texture.reset();
        surface.reset();
        second.renderer.reset();
        second.window.reset();
        require(SDL_SetRenderDrawColor(first.renderer.get(), 15, 30, 45, 255), "surviving renderer");
        require(SDL_RenderClear(first.renderer.get()), "clear surviving renderer");
    }
    require((SDL_WasInit(SDL_INIT_VIDEO) & SDL_INIT_VIDEO) != 0, "window destruction retains video");
    require(!fn::sdl::setDesktopFullscreen(nullptr, true), "null fullscreen window rejected");
    bool threw = false;
    try {
        auto invalid = fn::sdl::createWindowRenderer(0, 0, 0, 0, true);
    } catch (const std::invalid_argument &) {
        threw = true;
    }
    require(threw, "invalid dimensions rejected");
    auto recovered = fn::sdl::createWindowRenderer(64, 64, 32, 32, true);
    require(recovered.window && recovered.renderer, "recover after failed creation");
}
}

int main(int, char **) {
    int result = EXIT_SUCCESS;
    try {
        testStatus();
        testRuntime();
    } catch (const std::exception &error) {
        std::cerr << error.what() << '\n';
        result = EXIT_FAILURE;
    }
    SDL_Quit();
    return result;
}
