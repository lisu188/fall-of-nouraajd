#include "gui/CRenderContext.h"
#include "gui/CSdlText.h"
#include "gui/CSdlTextureSize.h"

#include <SDL3/SDL_main.h>
#include <cstdlib>
#include <filesystem>
#include <iostream>
#include <stdexcept>
#include <string>

namespace {
void require(bool condition, const char *message) {
    if (!condition)
        throw std::runtime_error(std::string(message) + ": " + SDL_GetError());
}

void testText(const std::filesystem::path &fonts) {
    require(fn::sdl::ensureFontInitialized(), "initialize SDL_ttf");
    const int initialCount = TTF_WasInit();
    require(initialCount > 0, "font initialization count");
    for (int i = 0; i < 128; ++i)
        require(fn::sdl::ensureFontInitialized(), "repeat font initialization");
    require(TTF_WasInit() == initialCount, "font initialization must be idempotent");

    const auto bodyPath = (fonts / "SourceSans3-Regular.ttf").string();
    const auto titlePath = (fonts / "SourceSerif4-Semibold.ttf").string();
    auto body = fn::sdl::openFont(bodyPath.c_str(), 24);
    auto title = fn::sdl::openFont(titlePath.c_str(), 36);
    require(body && title, "load shipped font families");
    require(!fn::sdl::openFont(bodyPath.c_str(), 0), "reject zero font size");
    require(!fn::sdl::openFont((fonts / "missing-file.ttf").string().c_str(), 24), "reject missing font");

    const std::string polish = "Zażółć gęślą jaźń";
    const std::string paragraph = polish + " " + polish + " " + polish;
    const SDL_Color color{220, 100, 50, 255};
    require(!fn::sdl::renderUtf8(body.get(), "", color), "empty text");
    require(!fn::sdl::renderUtf8(body.get(), paragraph, color, -1), "negative width");
    require(!fn::sdl::renderUtf8(nullptr, polish, color), "missing font");
    auto unwrapped = fn::sdl::renderUtf8(body.get(), paragraph, color);
    auto wrapped = fn::sdl::renderUtf8(body.get(), paragraph, color, 160);
    auto shortText = fn::sdl::renderUtf8(body.get(), polish, color);
    auto embeddedNul = fn::sdl::renderUtf8(body.get(), polish + std::string("\0ignored", 8), color);
    auto heading = fn::sdl::renderUtf8(title.get(), polish, color);
    require(unwrapped && wrapped && shortText && embeddedNul && heading, "rasterize UTF-8");
    require(unwrapped->w > 160 && wrapped->w <= 160 && wrapped->h > unwrapped->h, "word wrapping");
    require(shortText->w == embeddedNul->w && shortText->h == embeddedNul->h, "preserve NUL-terminated text");
    require(heading->h > shortText->h, "larger font metrics");
    int ink = 0, transparent = 0;
    for (int y = 0; y < shortText->h; ++y) {
        for (int x = 0; x < shortText->w; ++x) {
            Uint8 r = 0, g = 0, b = 0, alpha = 0;
            require(SDL_ReadSurfacePixel(shortText.get(), x, y, &r, &g, &b, &alpha), "read glyph pixel");
            if (alpha > 0) {
                require(r == color.r && g == color.g && b == color.b, "preserve glyph color");
                ++ink;
            } else {
                ++transparent;
            }
        }
    }
    require(ink > 0 && transparent > 0, "glyph ink and transparent background");

    fn::sdl::SurfacePtr target(SDL_CreateSurface(512, 512, SDL_PIXELFORMAT_RGBA32));
    require(target != nullptr, "create render surface");
    fn::sdl::RendererPtr renderer(SDL_CreateSoftwareRenderer(target.get()));
    require(renderer != nullptr, "create software renderer");
    auto texture = fn::sdl::createTextTexture(renderer.get(), body.get(), paragraph, color, 160);
    require(texture != nullptr, "create wrapped text texture");
    int width = 0, height = 0;
    require(fn::sdl::queryTextureSize(texture.get(), width, height), "read texture dimensions");
    require(width == wrapped->w && height == wrapped->h, "integer layout dimensions match raster");
    require(!fn::sdl::queryTextureSize(nullptr, width, height) && width == wrapped->w && height == wrapped->h,
            "failed query preserves outputs");
    require(!fn::sdl::createTextTexture(renderer.get(), body.get(), "", color), "no empty texture");
    SDL_ScaleMode mode{};
    require(SDL_GetTextureScaleMode(texture.get(), &mode) && mode == SDL_SCALEMODE_NEAREST, "text scale mode");
    require(SDL_SetRenderDrawColor(renderer.get(), 0, 0, 0, 255) && SDL_RenderClear(renderer.get()), "clear target");
    CRenderContext context(renderer.get());
    const SDL_Rect destination{10, 10, width, height}, clip{10, 10, width / 2, height};
    require(context.copy(texture.get(), nullptr, destination, &clip), "render clipped text");
    fn::sdl::SurfacePtr pixels(SDL_RenderReadPixels(renderer.get(), nullptr));
    require(pixels != nullptr, "readback");
    int visible = 0;
    for (int y = destination.y; y < destination.y + height; ++y) {
        for (int x = destination.x; x < destination.x + width; ++x) {
            Uint8 r = 0, g = 0, b = 0;
            require(SDL_ReadSurfacePixel(pixels.get(), x, y, &r, &g, &b, nullptr), "read text pixel");
            if (x >= clip.x + clip.w)
                require(r == 0 && g == 0 && b == 0, "clip excludes glyphs");
            else if (r || g || b)
                ++visible;
        }
    }
    require(visible > 0, "clipped text is visible");
    require(context.getStats().successfulCopies == 1, "render copy accounting");
}
}

int main(int argc, char **argv) {
    if (argc != 2 || !SDL_Init(SDL_INIT_VIDEO))
        return EXIT_FAILURE;
    int result = EXIT_SUCCESS;
    try {
        testText(argv[1]);
    } catch (const std::exception &error) {
        std::cerr << error.what() << '\n';
        result = EXIT_FAILURE;
    }
    if (TTF_WasInit() > 0)
        TTF_Quit();
    SDL_Quit();
    return result;
}
