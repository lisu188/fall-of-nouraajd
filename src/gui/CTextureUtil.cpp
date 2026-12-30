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
#include "gui/CTextureUtil.h"
#include "gui/CSdlTexture.h"

#include <algorithm>
#include <cstring>

namespace {
constexpr int MAX_ALPHA_MASK_PIXELS = 4'000'000;

void textureError(const char *message) {
#if defined(GAME_NATIVE_SDL3_RENDER_CONTEXT)
    SDL_LogError(SDL_LOG_CATEGORY_RENDER, "%s: %s", message, SDL_GetError());
#else
    vstd::logger::error(message, SDL_GetError());
#endif
}

bool validSurfaceSize(const SDL_Surface *surface) {
    return surface && surface->w > 0 && surface->h > 0 && surface->w <= MAX_ALPHA_MASK_PIXELS / surface->h;
}

class SurfacePixels {
  public:
    explicit SurfacePixels(SDL_Surface *surface) : surface(surface) {
        if (!validSurfaceSize(surface))
            return;
        format = SDL_GetPixelFormatDetails(surface->format);
        palette = SDL_GetSurfacePalette(surface);
        if (!format || format->bits_per_pixel < 8 || format->bytes_per_pixel < 1 || format->bytes_per_pixel > 4)
            return;
        bytes = format->bytes_per_pixel;
        if (SDL_MUSTLOCK(surface)) {
            lock = fn::sdl::lockSurface(*surface);
            if (!lock)
                return;
        }
        ready = surface->pixels != nullptr && surface->pitch > 0 &&
                static_cast<std::size_t>(surface->pitch) >= static_cast<std::size_t>(surface->w) * bytes;
    }

    SurfacePixels(const SurfacePixels &) = delete;
    SurfacePixels &operator=(const SurfacePixels &) = delete;

    explicit operator bool() const { return ready; }
    int width() const { return surface->w; }
    int height() const { return surface->h; }

    Uint32 packed(int x, int y) const {
        if (!inBounds(x, y))
            return 0;
        const auto *p = address(x, y);
        switch (bytes) {
        case 1:
            return *p;
        case 2: {
            Uint16 value = 0;
            std::memcpy(&value, p, sizeof(value));
            return value;
        }
        case 3:
#if SDL_BYTEORDER == SDL_BIG_ENDIAN
            return (Uint32(p[0]) << 16) | (Uint32(p[1]) << 8) | p[2];
#else
            return p[0] | (Uint32(p[1]) << 8) | (Uint32(p[2]) << 16);
#endif
        case 4: {
            Uint32 value = 0;
            std::memcpy(&value, p, sizeof(value));
            return value;
        }
        default:
            return 0;
        }
    }

    CTextureUtil::Pixel rgba(int x, int y) const {
        if (!inBounds(x, y))
            return {};
        Uint8 r = 0, g = 0, b = 0, a = 0;
        SDL_GetRGBA(packed(x, y), format, palette, &r, &g, &b, &a);
        return {r, g, b, a};
    }

    void write(int x, int y, CTextureUtil::Pixel color) {
        if (!inBounds(x, y))
            return;
        auto [r, g, b, a] = color;
        const Uint32 pixel = SDL_MapRGBA(format, palette, r, g, b, a);
        auto *p = address(x, y);
        switch (bytes) {
        case 1:
            *p = static_cast<Uint8>(pixel);
            break;
        case 2: {
            const auto value = static_cast<Uint16>(pixel);
            std::memcpy(p, &value, sizeof(value));
            break;
        }
        case 3:
#if SDL_BYTEORDER == SDL_BIG_ENDIAN
            p[0] = static_cast<Uint8>(pixel >> 16);
            p[1] = static_cast<Uint8>(pixel >> 8);
            p[2] = static_cast<Uint8>(pixel);
#else
            p[0] = static_cast<Uint8>(pixel);
            p[1] = static_cast<Uint8>(pixel >> 8);
            p[2] = static_cast<Uint8>(pixel >> 16);
#endif
            break;
        case 4:
            std::memcpy(p, &pixel, sizeof(pixel));
            break;
        }
    }

  private:
    bool inBounds(int x, int y) const {
        return ready && x >= 0 && y >= 0 && x < surface->w && y < surface->h;
    }

    Uint8 *address(int x, int y) const {
        return static_cast<Uint8 *>(surface->pixels) + static_cast<std::size_t>(y) * surface->pitch +
               static_cast<std::size_t>(x) * bytes;
    }

    SDL_Surface *surface;
    const SDL_PixelFormatDetails *format = nullptr;
    const SDL_Palette *palette = nullptr;
    int bytes = 0;
    fn::sdl::SurfaceLock lock;
    bool ready = false;
};

CTextureUtil::Mask calculateTextureMask(const SurfacePixels &pixels) {
    CTextureUtil::Mask checked, remaining, result;
    if (!pixels)
        return result;
    const int w = pixels.width(), h = pixels.height();
    remaining.insert({0, 0});
    remaining.insert({0, h - 1});
    remaining.insert({w - 1, 0});
    remaining.insert({w - 1, h - 1});
    const auto mask = pixels.rgba(0, 0);
    while (!remaining.empty()) {
        const auto coords = *remaining.begin();
        remaining.erase(remaining.begin());
        if (pixels.rgba(coords.first, coords.second) == mask) {
            result.insert(coords);
            for (int i = -1; i <= 1; ++i) {
                for (int j = -1; j <= 1; ++j) {
                    const int x = coords.first + i, y = coords.second + j;
                    if (x >= 0 && x < w && y >= 0 && y < h) {
                        const std::pair<int, int> value{x, y};
                        if (!checked.contains(value) && result.size() + remaining.size() < MAX_ALPHA_MASK_PIXELS)
                            remaining.insert(value);
                    }
                }
            }
        }
        checked.insert(coords);
    }
    return result;
}

fn::sdl::SurfacePtr quarterTurnAtlas(SDL_Surface *tile) {
    const int size = tile->w;
    auto atlas = fn::sdl::createRgbaSurface(2 * size, 2 * size);
    if (!atlas)
        return nullptr;
    SurfacePixels source(tile), destination(atlas.get());
    if (!source || !destination)
        return nullptr;
    for (int y = 0; y < size; ++y) {
        for (int x = 0; x < size; ++x) {
            const auto pixel = source.rgba(x, y);
            destination.write(x, y, pixel);
            destination.write(2 * size - 1 - y, x, pixel);
            destination.write(size - 1 - x, 2 * size - 1 - y, pixel);
            destination.write(y + size, 2 * size - 1 - x, pixel);
        }
    }
    return atlas;
}

bool copyWithAlphaMask(SDL_Surface *source, SDL_Surface *target, bool &binaryAlpha) {
    SurfacePixels pixels(source), destination(target);
    if (!pixels || !destination)
        return false;
    const int w = pixels.width(), h = pixels.height();
    const auto first = pixels.packed(0, 0);
    const bool shouldAddMask =
        first == pixels.packed(0, h - 1) && first == pixels.packed(w - 1, 0) &&
        first == pixels.packed(w - 1, h - 1) && std::get<3>(pixels.rgba(0, 0)) == 255;
    const auto mask = shouldAddMask ? calculateTextureMask(pixels) : CTextureUtil::Mask{};
    binaryAlpha = true;
    for (int y = 0; y < h; ++y) {
        for (int x = 0; x < w; ++x) {
            auto [r, g, b, a] = pixels.rgba(x, y);
            if (mask.contains({x, y}))
                a = 0;
            binaryAlpha = binaryAlpha && (a == 0 || a == 255);
            destination.write(x, y, {r, g, b, a});
        }
    }
    return true;
}
} // namespace

Uint32 CTextureUtil::getPixelColor(SDL_Surface *surface, int x, int y) {
    return SurfacePixels(surface).packed(x, y);
}

CTextureUtil::Pixel CTextureUtil::getPixelRgba(SDL_Surface *surface, int x, int y) {
    return SurfacePixels(surface).rgba(x, y);
}

void CTextureUtil::setPixelColor(SDL_Surface *surface, int x, int y, Pixel color) {
    SurfacePixels(surface).write(x, y, color);
}

CTextureUtil::Mask CTextureUtil::calculateMask(SDL_Surface *surface) {
    return calculateTextureMask(SurfacePixels(surface));
}

fn::sdl::TexturePtr CTextureUtil::calculateAlpha(SDL_Renderer *renderer, fn::sdl::SurfacePtr surface, int targetWidth,
                                                 int targetHeight, bool *scaleSafe, bool packRotations) {
    if (scaleSafe)
        *scaleSafe = false;
    if (!renderer || !validSurfaceSize(surface.get())) {
        textureError("CTextureUtil::calculateAlpha: invalid renderer or surface");
        return nullptr;
    }
    auto secondSurface = fn::sdl::createRgbaSurface(surface->w, surface->h);
    if (!secondSurface) {
        textureError("CTextureUtil::calculateAlpha: cannot create surface");
        return nullptr;
    }

    bool binaryAlpha = true;
    if (!copyWithAlphaMask(surface.get(), secondSurface.get(), binaryAlpha)) {
        auto converted = fn::sdl::convertRgbaSurface(surface.get());
        if (!converted || !copyWithAlphaMask(converted.get(), secondSurface.get(), binaryAlpha)) {
            textureError("CTextureUtil::calculateAlpha: cannot read surface");
            return nullptr;
        }
    }

    if (binaryAlpha && targetWidth > 0 && targetHeight > 0 && targetWidth <= fn::sdl::maxTileTextureExtent &&
        targetHeight <= fn::sdl::maxTileTextureExtent) {
        auto scaled = fn::sdl::createRgbaSurface(targetWidth, targetHeight);
        if (scaled && fn::sdl::succeeded(SDL_SetSurfaceBlendMode(secondSurface.get(), SDL_BLENDMODE_NONE)) &&
            fn::sdl::blitNearest(secondSurface.get(), scaled.get()) &&
            fn::sdl::succeeded(SDL_SetSurfaceBlendMode(scaled.get(), SDL_BLENDMODE_BLEND))) {
            if (packRotations) {
                if (targetWidth != targetHeight || targetWidth > fn::sdl::maxTileTextureExtent / 2)
                    return nullptr;
                scaled = quarterTurnAtlas(scaled.get());
                if (!scaled || !SDL_SetSurfaceBlendMode(scaled.get(), SDL_BLENDMODE_BLEND))
                    return nullptr;
            }
            secondSurface = std::move(scaled);
            if (scaleSafe)
                *scaleSafe = true;
        } else {
            SDL_SetSurfaceBlendMode(secondSurface.get(), SDL_BLENDMODE_BLEND);
        }
    }

    auto texture = fn::sdl::createSpriteTexture(renderer, secondSurface.get());
    if (!texture) {
        if (scaleSafe)
            *scaleSafe = false;
        textureError("CTextureUtil::calculateAlpha: cannot create texture");
    }
    return texture;
}
