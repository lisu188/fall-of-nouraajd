#include "gui/CRenderContext.h"

#include <SDL3/SDL_main.h>
#include <cstdlib>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <string>

namespace {
void require(bool condition, const char *message) {
    if (!condition) {
        throw std::runtime_error(std::string(message) + ": " + SDL_GetError());
    }
}

using Surface = std::unique_ptr<SDL_Surface, decltype(&SDL_DestroySurface)>;
using Renderer = std::unique_ptr<SDL_Renderer, decltype(&SDL_DestroyRenderer)>;
using Texture = std::unique_ptr<SDL_Texture, decltype(&SDL_DestroyTexture)>;

void expectPixel(SDL_Surface *surface, int x, int y, Uint8 red, Uint8 green, Uint8 blue) {
    Uint8 r = 0, g = 0, b = 0;
    require(SDL_ReadSurfacePixel(surface, x, y, &r, &g, &b, nullptr), "read pixel");
    require(r == red && g == green && b == blue, "unexpected rendered pixel");
}

void run() {
    Surface target(SDL_CreateSurface(32, 32, SDL_PIXELFORMAT_RGBA32), SDL_DestroySurface);
    require(target != nullptr, "create target surface");
    Renderer renderer(SDL_CreateSoftwareRenderer(target.get()), SDL_DestroyRenderer);
    require(renderer != nullptr, "create software renderer");
    Surface source(SDL_CreateSurface(4, 2, SDL_PIXELFORMAT_RGBA32), SDL_DestroySurface);
    require(source != nullptr, "create source surface");
    const SDL_Rect left{0, 0, 2, 2}, right{2, 0, 2, 2};
    require(SDL_FillSurfaceRect(source.get(), &left, SDL_MapSurfaceRGB(source.get(), 255, 0, 0)), "fill red");
    require(SDL_FillSurfaceRect(source.get(), &right, SDL_MapSurfaceRGB(source.get(), 0, 255, 0)), "fill green");
    Texture texture(SDL_CreateTextureFromSurface(renderer.get(), source.get()), SDL_DestroyTexture);
    require(texture != nullptr, "create texture");
    require(SDL_SetTextureScaleMode(texture.get(), SDL_SCALEMODE_NEAREST), "set nearest scaling");
    require(SDL_SetRenderDrawColor(renderer.get(), 0, 0, 0, 255), "set clear color");
    require(SDL_RenderClear(renderer.get()), "clear target");

    CRenderContext context(renderer.get());
    const SDL_Rect destination{2, 2, 8, 4}, clip{4, 2, 4, 4};
    require(context.copy(texture.get(), &left, destination, &clip), "clipped source copy");
    require(!SDL_RenderClipEnabled(renderer.get()), "restore disabled clip");

    const SDL_Rect previousClip{0, 0, 30, 30}, rotatedClip{12, 8, 8, 4};
    require(SDL_SetRenderClipRect(renderer.get(), &previousClip), "set previous clip");
    require(context.copyEx(texture.get(), nullptr, SDL_Rect{20, 12, -8, -4}, 0, nullptr, SDL_FLIP_HORIZONTAL,
                           &rotatedClip), "flipped copy with normalized target");
    SDL_Rect restored{};
    require(SDL_RenderClipEnabled(renderer.get()) && SDL_GetRenderClipRect(renderer.get(), &restored) &&
                restored.x == previousClip.x && restored.y == previousClip.y &&
                restored.w == previousClip.w && restored.h == previousClip.h, "restore enabled clip");

    const SDL_Point pivot{2, 2};
    require(context.copyEx(texture.get(), &left, SDL_Rect{20, 20, 4, 4}, 90, &pivot, SDL_FLIP_NONE),
            "rotate around explicit pivot");
    require(!context.copy(nullptr, nullptr, destination), "reject null texture");
    require(!context.copy(texture.get(), nullptr, SDL_Rect{0, 0, 0, 5}), "reject empty target");

    Surface otherTarget(SDL_CreateSurface(8, 8, SDL_PIXELFORMAT_RGBA32), SDL_DestroySurface);
    require(otherTarget != nullptr, "create secondary surface");
    Renderer otherRenderer(SDL_CreateSoftwareRenderer(otherTarget.get()), SDL_DestroyRenderer);
    require(otherRenderer != nullptr, "create secondary renderer");
    Texture foreign(SDL_CreateTextureFromSurface(otherRenderer.get(), source.get()), SDL_DestroyTexture);
    require(foreign != nullptr, "create foreign texture");
    require(!context.copy(foreign.get(), nullptr, destination, &clip), "reject texture from another renderer");
    require(SDL_GetRenderClipRect(renderer.get(), &restored) &&
                SDL_RenderClipEnabled(renderer.get()) && restored.x == previousClip.x &&
                restored.y == previousClip.y && restored.w == previousClip.w && restored.h == previousClip.h,
            "restore clip after failed draw");

    Surface rendered(SDL_RenderReadPixels(renderer.get(), nullptr), SDL_DestroySurface);
    require(rendered != nullptr, "read rendered pixels");
    expectPixel(rendered.get(), 3, 3, 0, 0, 0);
    expectPixel(rendered.get(), 4, 3, 255, 0, 0);
    expectPixel(rendered.get(), 8, 3, 0, 0, 0);
    expectPixel(rendered.get(), 13, 9, 0, 255, 0);
    expectPixel(rendered.get(), 18, 9, 255, 0, 0);
    expectPixel(rendered.get(), 21, 21, 255, 0, 0);

    const auto stats = context.getStats();
    require(stats.attemptedCopies == 6 && stats.successfulCopies == 3 && stats.skippedCopies == 2 &&
                stats.failedCopies == 1, "copy accounting");
    context.resetStats();
    require(context.getStats().attemptedCopies == 0 && context.getStats().successfulCopies == 0 &&
                context.getStats().skippedCopies == 0 && context.getStats().failedCopies == 0, "reset accounting");
}
}

int main(int, char **) {
    if (!SDL_Init(SDL_INIT_VIDEO)) {
        std::cerr << SDL_GetError() << '\n';
        return EXIT_FAILURE;
    }
    int result = EXIT_SUCCESS;
    try {
        run();
    } catch (const std::exception &error) {
        std::cerr << error.what() << '\n';
        result = EXIT_FAILURE;
    }
    SDL_Quit();
    return result;
}
