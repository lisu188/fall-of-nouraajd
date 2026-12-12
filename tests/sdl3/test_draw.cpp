#include "gui/CSdlDraw.h"
#include "gui/CSdlReadback.h"

#include <SDL3/SDL_main.h>
#include <array>
#include <cstdlib>
#include <iostream>
#include <stdexcept>
#include <string>
#include <utility>

namespace {
void require(bool condition, const char *message) {
    if (!condition)
        throw std::runtime_error(std::string(message) + ": " + SDL_GetError());
}

using Pixel = std::array<unsigned char, 4>;

Pixel pixel(const fn::sdl::RgbaPixels &image, int x, int y) {
    require(x >= 0 && x < image.width && y >= 0 && y < image.height, "pixel bounds");
    const auto offset = (static_cast<std::size_t>(y) * image.width + x) * 4;
    return {image.bytes.at(offset), image.bytes.at(offset + 1), image.bytes.at(offset + 2),
            image.bytes.at(offset + 3)};
}

void testSurfaceLockOwnership() {
    auto surface = fn::sdl::createRgbaSurface(2, 2);
    require(surface != nullptr, "create lock target");
    {
        auto lock = fn::sdl::lockSurface(*surface);
        require(lock && (surface->flags & SDL_SURFACE_LOCKED), "lock owns the surface lock");
        auto moved = std::move(lock);
        require(!lock && moved && (surface->flags & SDL_SURFACE_LOCKED), "moving transfers the lock");
    }
    require(!(surface->flags & SDL_SURFACE_LOCKED), "leaving scope unlocks the surface");
}

void testSurfacePacking() {
    std::array<unsigned char, 32> padded{};
    padded.fill(0xDD);
    fn::sdl::SurfacePtr surface(SDL_CreateSurfaceFrom(3, 2, SDL_PIXELFORMAT_RGBA32, padded.data(), 16));
    require(surface != nullptr, "create padded surface");
    require(fn::sdl::fillSurface(surface.get(), nullptr, {12, 34, 56, 78}), "fill RGBA surface");
    auto packed = fn::sdl::packRgbaSurface(surface.get());
    require(packed.width == 3 && packed.height == 2 && packed.bytes.size() == 24, "packed dimensions");
    for (int y = 0; y < 2; ++y)
        for (int x = 0; x < 3; ++x)
            require(pixel(packed, x, y) == Pixel{12, 34, 56, 78}, "RGBA pitch and channel order");

    auto rgb = fn::sdl::createRgbSurface(3, 2);
    require(rgb != nullptr, "create opaque RGB surface");
    require(fn::sdl::fillSurface(rgb.get(), nullptr, {19, 37, 71, 0}), "fill RGB");
    require(pixel(fn::sdl::packRgbaSurface(rgb.get()), 2, 1) == Pixel{19, 37, 71, 255},
            "RGB converted to opaque RGBA");
}

void testBlendedDrawing(SDL_Renderer *renderer) {
    bool drew = false;
    fn::sdl::drawBlended(nullptr, [&] { drew = true; });
    require(!drew, "a failed blend-mode query must skip the draw");

    require(SDL_SetRenderDrawBlendMode(renderer, SDL_BLENDMODE_ADD), "set original blend mode");
    struct Interrupted {};
    SDL_BlendMode mode = SDL_BLENDMODE_NONE;
    try {
        fn::sdl::drawBlended(renderer, [&] {
            require(SDL_GetRenderDrawBlendMode(renderer, &mode) && mode == SDL_BLENDMODE_BLEND, "blend during draw");
            throw Interrupted{};
        });
    } catch (const Interrupted &) {
        drew = true;
    }
    require(drew && SDL_GetRenderDrawBlendMode(renderer, &mode) && mode == SDL_BLENDMODE_ADD,
            "an interrupted draw must restore the original blend mode");
}

void testDrawAndReadback() {
    auto surface = fn::sdl::createRgbaSurface(32, 24);
    require(surface != nullptr, "create drawing target");
    fn::sdl::RendererPtr renderer(SDL_CreateSoftwareRenderer(surface.get()));
    require(renderer != nullptr, "create software renderer");
    auto *r = renderer.get();
    require(SDL_SetRenderDrawColor(r, 0, 0, 0, 255) && SDL_RenderClear(r), "clear target");
    const SDL_Rect filled{2, 3, 7, 5};
    require(SDL_SetRenderDrawColor(r, 255, 0, 0, 255) && fn::sdl::fillRect(r, &filled), "draw filled rect");
    const SDL_Rect outlined{12, 3, 6, 6};
    require(SDL_SetRenderDrawColor(r, 0, 255, 0, 255) && fn::sdl::drawRect(r, &outlined), "draw outline");

    const SDL_Rect outer{20, 2, 8, 8};
    SDL_Rect inner{24, 5, 6, 8};
    require(fn::sdl::setClipRect(r, &outer), "set outer clip");
    require(fn::sdl::intersectRects(outer, inner, inner), "intersect clips in place");
    require(inner.x == 24 && inner.y == 5 && inner.w == 4 && inner.h == 5, "clip intersection dimensions");
    require(fn::sdl::setClipRect(r, &inner), "set inner clip");
    require(SDL_SetRenderDrawColor(r, 0, 0, 255, 255) && fn::sdl::fillRect(r, nullptr), "fill clipped area");
    require(fn::sdl::setClipRect(r, &outer), "restore outer clip");
    SDL_Rect restored{};
    require(fn::sdl::clipEnabled(r) && fn::sdl::getClipRect(r, &restored) &&
                restored.x == outer.x && restored.y == outer.y && restored.w == outer.w && restored.h == outer.h,
            "restored clip");
    require(fn::sdl::setClipRect(r, nullptr) && !fn::sdl::clipEnabled(r), "disable clipping");

    auto image = fn::sdl::readRendererRgba(r);
    const Pixel black{0, 0, 0, 255};
    require(image.width == 32 && image.height == 24 && image.bytes.size() == 32 * 24 * 4, "readback dimensions");
    require(pixel(image, 2, 3) == Pixel{255, 0, 0, 255} &&
                pixel(image, 8, 7) == Pixel{255, 0, 0, 255} && pixel(image, 9, 7) == black,
            "filled rectangle pixel bounds");
    require(pixel(image, 12, 3) == Pixel{0, 255, 0, 255} &&
                pixel(image, 17, 8) == Pixel{0, 255, 0, 255} && pixel(image, 13, 4) == black,
            "one-pixel outline");
    require(pixel(image, 24, 5) == Pixel{0, 0, 255, 255} &&
                pixel(image, 27, 9) == Pixel{0, 0, 255, 255} && pixel(image, 28, 9) == black &&
                pixel(image, 23, 5) == black, "clip intersection pixel bounds");
    SDL_Rect empty{};
    require(!fn::sdl::intersectRects(filled, outer, empty) && empty.w == 0 && empty.h == 0,
            "empty intersection");

    const SDL_Rect region{2, 3, 3, 2};
    auto cropped = fn::sdl::readRendererRgba(r, &region);
    require(cropped.width == 3 && cropped.height == 2 && pixel(cropped, 2, 1) == Pixel{255, 0, 0, 255},
            "region readback");
    require(SDL_SetRenderViewport(r, &region), "set readback viewport");
    auto viewport = fn::sdl::readRendererRgba(r);
    require(viewport.width == 3 && viewport.height == 2 && viewport.bytes.size() == 24, "actual viewport readback");
    testBlendedDrawing(r);
}

void testInvalidDimensions() {
    bool rejected = false;
    try {
        fn::sdl::rgbaByteCount((std::numeric_limits<int>::max)(), 1);
    } catch (const std::runtime_error &) {
        rejected = true;
    }
    require(rejected, "reject overflowing row width");
    rejected = false;
    try {
        fn::sdl::readRendererRgba(nullptr);
    } catch (const std::runtime_error &) {
        rejected = true;
    }
    require(rejected, "reject missing renderer");
}
} // namespace

int main(int, char **) {
    if (!SDL_Init(SDL_INIT_VIDEO))
        return EXIT_FAILURE;
    int result = EXIT_SUCCESS;
    try {
        testSurfaceLockOwnership();
        testSurfacePacking();
        testDrawAndReadback();
        testInvalidDimensions();
        std::cout << "Drawing, clipping and RGBA readback checks passed\n";
    } catch (const std::exception &error) {
        std::cerr << error.what() << '\n';
        result = EXIT_FAILURE;
    }
    SDL_Quit();
    return result;
}
