#include "gui/CRenderContext.h"
#include "gui/CSdlTexture.h"
#include "gui/CTextureUtil.h"

#include <SDL3/SDL_main.h>
#include <cstdlib>
#include <filesystem>
#include <iostream>
#include <stdexcept>
#include <string>

namespace {
using Pixel = CTextureUtil::Pixel;
const Pixel background{20, 30, 40, 255}, foreground{220, 80, 40, 255};

void require(bool condition, const char *message) {
    if (!condition)
        throw std::runtime_error(std::string(message) + ": " + SDL_GetError());
}

fn::sdl::SurfacePtr pattern(bool partialAlpha);

void testQuarterTurnAtlas(SDL_Renderer *renderer) {
    CRenderContext context(renderer);
    auto asymmetric = [] {
        auto surface = pattern(false);
        CTextureUtil::setPixelColor(surface.get(), 1, 2, {5, 147, 63, 255});
        return surface;
    };
    for (int edge : {9, 10}) {
        bool scaled = false;
        auto direct = CTextureUtil::calculateAlpha(renderer, asymmetric(), edge, edge, &scaled);
        require(direct && scaled, "scale asymmetric reference");
        auto atlas = CTextureUtil::calculateAlpha(renderer, asymmetric(), edge, edge, &scaled, true);
        require(atlas && scaled, "pack masked terrain");
        const SDL_Rect left{0, 0, edge, edge}, right{14, 0, edge, edge};
        for (int turn = 0; turn < 4; ++turn) {
            const SDL_Rect region{(turn % 2) * edge, (turn / 2) * edge, edge, edge};
            require(SDL_SetRenderDrawColor(renderer, 23, 45, 99, 255) && SDL_RenderClear(renderer), "clear both views");
            require(context.copyEx(direct.get(), nullptr, left, turn * 90, nullptr, SDL_FLIP_NONE),
                    "draw reference rotation");
            require(context.copy(atlas.get(), &region, right), "draw packed rotation");
            fn::sdl::SurfacePtr pixels(SDL_RenderReadPixels(renderer, nullptr));
            require(pixels != nullptr, "read rotated tiles");
            for (int y = 0; y < edge; ++y)
                for (int x = 0; x < edge; ++x)
                    require(CTextureUtil::getPixelRgba(pixels.get(), x, y) ==
                                CTextureUtil::getPixelRgba(pixels.get(), x + 14, y),
                            "packed rotation must preserve every pixel including the transparent mask");
        }
    }
    require(context.getStats().successfulCopies == 16 && context.getStats().rotatedCopies == 8,
            "only the reference draws may use SDL rotation");
    bool scaled = true;
    require(!CTextureUtil::calculateAlpha(renderer, asymmetric(), 9, 10, &scaled, true) && !scaled,
            "a packed tile must be square");
    const int overLimit = fn::sdl::maxTileTextureExtent / 2 + 1;
    require(!CTextureUtil::calculateAlpha(renderer, asymmetric(), overLimit, overLimit, &scaled, true) && !scaled,
            "the whole atlas must fit within the tile extent limit");
    auto packed = CTextureUtil::calculateAlpha(renderer, asymmetric(), 10, 10, nullptr, true);
    float width = 0, height = 0;
    require(packed && SDL_GetTextureSize(packed.get(), &width, &height) && width == 20 && height == 20,
            "packing also works without requesting a scale flag");
    auto translucent = CTextureUtil::calculateAlpha(renderer, pattern(true), 10, 10, &scaled, true);
    require(translucent && !scaled, "partial alpha must retain the original renderer path");
}

void testFormats() {
    for (auto format : {SDL_PIXELFORMAT_RGB565, SDL_PIXELFORMAT_RGB24, SDL_PIXELFORMAT_RGBA32}) {
        fn::sdl::SurfacePtr surface(SDL_CreateSurface(5, 3, format));
        require(surface != nullptr, "create packed surface");
        CTextureUtil::setPixelColor(surface.get(), 4, 2, {255, 0, 255, 255});
        require(CTextureUtil::getPixelRgba(surface.get(), 4, 2) == Pixel{255, 0, 255, 255}, "pixel round trip");
        require(CTextureUtil::getPixelRgba(surface.get(), -1, 0) == Pixel{}, "bounds check");
    }
    fn::sdl::SurfacePtr indexed(SDL_CreateSurface(3, 3, SDL_PIXELFORMAT_INDEX8));
    require(indexed != nullptr, "indexed surface");
    auto *palette = SDL_CreateSurfacePalette(indexed.get());
    require(palette != nullptr, "indexed palette");
    const SDL_Color colors[]{{0, 0, 0, 255}, {12, 34, 56, 255}};
    require(SDL_SetPaletteColors(palette, colors, 0, 2), "set palette");
    CTextureUtil::setPixelColor(indexed.get(), 1, 1, {12, 34, 56, 255});
    require(CTextureUtil::getPixelColor(indexed.get(), 1, 1) == 1, "indexed packed value");
    require(CTextureUtil::getPixelRgba(indexed.get(), 1, 1) == Pixel{12, 34, 56, 255}, "indexed RGBA");
}

fn::sdl::SurfacePtr pattern(bool partialAlpha) {
    auto surface = fn::sdl::createRgbaSurface(5, 5);
    require(surface != nullptr, "pattern surface");
    for (int y = 0; y < 5; ++y) {
        for (int x = 0; x < 5; ++x) {
            const bool ring = x >= 1 && x <= 3 && y >= 1 && y <= 3 && (x != 2 || y != 2);
            CTextureUtil::setPixelColor(surface.get(), x, y, ring ? foreground : background);
        }
    }
    if (partialAlpha)
        CTextureUtil::setPixelColor(surface.get(), 2, 2, {100, 120, 140, 128});
    return surface;
}

void testBinaryPrescale() {
    fn::sdl::SurfacePtr empty;
    require(!fn::sdl::prescaleBinaryAlpha(empty, 4, 2), "reject missing surface");
    auto source = fn::sdl::createRgbaSurface(2, 1);
    require(source != nullptr, "create binary mask");
    const Pixel transparent{40, 50, 60, 0};
    CTextureUtil::setPixelColor(source.get(), 0, 0, transparent);
    CTextureUtil::setPixelColor(source.get(), 1, 0, foreground);
    const auto *original = source.get();
    constexpr auto oversized = fn::sdl::maxTileTextureExtent + 1;
    require(!fn::sdl::prescaleBinaryAlpha(source, 0, 1) && !fn::sdl::prescaleBinaryAlpha(source, 2, -1) &&
                !fn::sdl::prescaleBinaryAlpha(source, oversized, 1) &&
                !fn::sdl::prescaleBinaryAlpha(source, 2, oversized) && source.get() == original,
            "invalid tile dimensions keep the original mask");
    require(fn::sdl::prescaleBinaryAlpha(source, 4, 2) && source->w == 4 && source->h == 2, "prescale binary mask");
    SDL_BlendMode mode{};
    require(SDL_GetSurfaceBlendMode(source.get(), &mode) && mode == SDL_BLENDMODE_BLEND,
            "scaled mask blends when drawn");
    for (int y = 0; y < 2; ++y)
        for (int x = 0; x < 4; ++x)
            require(CTextureUtil::getPixelRgba(source.get(), x, y) == (x < 2 ? transparent : foreground),
                    "copy binary pixels without blending or filtering");
}

void testTexture() {
    const std::filesystem::path path = "sdl3_texture_fixture.png";
    struct Cleanup {
        std::filesystem::path path;
        ~Cleanup() {
            std::error_code error;
            std::filesystem::remove(path, error);
        }
    } cleanup{path};

    auto source = pattern(false);
    const auto mask = CTextureUtil::calculateMask(source.get());
    require(mask.size() == 16 && !mask.contains({2, 2}), "connected corners only");
    require(IMG_SavePNG(source.get(), path.string().c_str()), "save PNG fixture");
    auto loaded = fn::sdl::loadImage(path.string().c_str());
    require(loaded && loaded->w == 5 && loaded->h == 5, "SDL3_image PNG decode");
    require(CTextureUtil::getPixelRgba(loaded.get(), 1, 1) == foreground, "PNG pixel preserved");

    auto target = fn::sdl::createRgbaSurface(32, 32);
    require(target != nullptr, "render target");
    fn::sdl::RendererPtr renderer(SDL_CreateSoftwareRenderer(target.get()));
    require(renderer != nullptr, "software renderer");
    testQuarterTurnAtlas(renderer.get());
    bool scaled = false;
    auto direct = CTextureUtil::calculateAlpha(renderer.get(), std::move(loaded));
    auto prescaled = CTextureUtil::calculateAlpha(renderer.get(), pattern(false), 10, 10, &scaled);
    require(direct && prescaled && scaled, "binary alpha can be prescaled");
    require(fn::sdl::texturePrescaleCompatible(direct.get()), "explicit nearest sprite state");
    require(fn::sdl::canPrescaleTile(renderer.get(), SDL_Rect{0, 0, 10, 10}), "software target eligible");
    require(!fn::sdl::canPrescaleTile(renderer.get(), SDL_Rect{25, 25, 10, 10}), "out-of-bounds target");
    const SDL_Rect clip{0, 0, 5, 5};
    require(SDL_SetRenderClipRect(renderer.get(), &clip), "clip");
    require(!fn::sdl::canPrescaleTile(renderer.get(), SDL_Rect{0, 0, 10, 10}), "clipped target");
    require(SDL_SetRenderClipRect(renderer.get(), nullptr), "reset clip");

    require(SDL_SetRenderDrawColor(renderer.get(), 0, 0, 0, 255) && SDL_RenderClear(renderer.get()), "clear");
    const SDL_FRect a{0, 0, 10, 10}, b{12, 0, 10, 10};
    require(SDL_RenderTexture(renderer.get(), direct.get(), nullptr, &a), "draw direct");
    require(SDL_RenderTexture(renderer.get(), prescaled.get(), nullptr, &b), "draw prescaled");
    fn::sdl::SurfacePtr rendered(SDL_RenderReadPixels(renderer.get(), nullptr));
    require(rendered != nullptr, "readback");
    for (int y = 0; y < 10; ++y)
        for (int x = 0; x < 10; ++x)
            require(CTextureUtil::getPixelRgba(rendered.get(), x, y) ==
                        CTextureUtil::getPixelRgba(rendered.get(), x + 12, y),
                    "prescale pixel parity");
    require(CTextureUtil::getPixelRgba(rendered.get(), 0, 0) == Pixel{0, 0, 0, 255}, "transparent corner");
    require(CTextureUtil::getPixelRgba(rendered.get(), 4, 4) == background, "enclosed background retained");
    require(SDL_SetTextureAlphaModFloat(direct.get(), 0.375f) &&
                SDL_SetTextureColorModFloat(direct.get(), 0.25f, 0.5f, 0.75f),
            "set fractional modulation");
    SDL_FColor state{};
    {
        const fn::sdl::ScopedTextureTint tint(direct.get(), SDL_Color{120, 60, 200, 125});
        {
            const fn::sdl::ScopedTextureTint opacity(direct.get(), Uint8{85});
            Uint8 alpha{};
            require(SDL_GetTextureAlphaMod(direct.get(), &alpha) && alpha == 85, "temporary tray opacity");
        }
        Uint8 alpha{};
        require(SDL_GetTextureAlphaMod(direct.get(), &alpha) && alpha == 125, "nested opacity restores outer tint");
    }
    require(SDL_GetTextureAlphaModFloat(direct.get(), &state.a) &&
                SDL_GetTextureColorModFloat(direct.get(), &state.r, &state.g, &state.b) && state.a == 0.375f &&
                state.r == 0.25f && state.g == 0.5f && state.b == 0.75f,
            "the last user must restore the exact fractional texture state");
    require(SDL_SetTextureAlphaMod(direct.get(), 255) && SDL_SetTextureColorMod(direct.get(), 255, 255, 255),
            "restore sprite defaults");
    require(SDL_SetTextureScaleMode(direct.get(), SDL_SCALEMODE_LINEAR), "set linear");
    require(!fn::sdl::texturePrescaleCompatible(direct.get()), "linear texture rejected");
    auto partial = CTextureUtil::calculateAlpha(renderer.get(), pattern(true), 10, 10, &scaled);
    require(partial && !scaled, "partial alpha not prescaled");
    float width = 0, height = 0;
    require(SDL_GetTextureSize(partial.get(), &width, &height) && width == 5 && height == 5,
            "partial alpha keeps original dimensions");
    require(!CTextureUtil::calculateAlpha(renderer.get(), nullptr), "null surface rejected");

    auto withoutFlag = CTextureUtil::calculateAlpha(renderer.get(), pattern(false), 3, 7);
    require(withoutFlag && SDL_GetTextureSize(withoutFlag.get(), &width, &height) && width == 3 && height == 7,
            "prescale without a status pointer");
    SDL_BlendMode mode{};
    require(!fn::sdl::disableTextureBlending(nullptr), "reject missing texture");
    require(fn::sdl::disableTextureBlending(prescaled.get()) && SDL_GetTextureBlendMode(prescaled.get(), &mode) &&
                mode == SDL_BLENDMODE_NONE,
            "opaque terrain disables blending");
    require(!fn::sdl::texturePrescaleCompatible(prescaled.get()), "opaque texture cannot serve as a sprite");
}
} // namespace

int main(int, char **) {
    if (!SDL_Init(SDL_INIT_VIDEO))
        return EXIT_FAILURE;
    int result = EXIT_SUCCESS;
    try {
        testFormats();
        testBinaryPrescale();
        testTexture();
    } catch (const std::exception &error) {
        std::cerr << error.what() << '\n';
        result = EXIT_FAILURE;
    }
    SDL_Quit();
    return result;
}
