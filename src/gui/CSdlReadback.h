/*
fall-of-nouraajd c++ dark fantasy game
Copyright (C) 2026  Andrzej Lis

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

#include "gui/CSdlSurface.h"

#include <cstddef>
#include <cstring>
#include <limits>
#include <stdexcept>
#include <string>
#include <vector>

namespace fn::sdl {
struct RgbaPixels {
    int width = 0;
    int height = 0;
    std::vector<unsigned char> bytes;
};

inline std::size_t rgbaByteCount(int width, int height) {
    if (width <= 0 || height <= 0 || width > (std::numeric_limits<int>::max)() / 4 ||
        static_cast<std::size_t>(height) > (std::numeric_limits<std::size_t>::max)() /
                                               (static_cast<std::size_t>(width) * 4))
        throw std::runtime_error("Invalid RGBA image dimensions");
    return static_cast<std::size_t>(width) * height * 4;
}

inline RgbaPixels packRgbaSurface(SDL_Surface *surface) {
    if (!surface)
        throw std::runtime_error("Missing readback surface");
    SurfacePtr converted;
#if SDL_MAJOR_VERSION >= 3
    const bool rgba = surface->format == SDL_PIXELFORMAT_RGBA32;
#else
    const bool rgba = surface->format->format == SDL_PIXELFORMAT_RGBA32;
#endif
    if (!rgba) {
        converted = convertRgbaSurface(surface);
        if (!converted)
            throw std::runtime_error(std::string("SDL surface conversion failed: ") + SDL_GetError());
        surface = converted.get();
    }
    RgbaPixels result{surface->w, surface->h, {}};
    result.bytes.resize(rgbaByteCount(result.width, result.height));
    const auto rowBytes = static_cast<std::size_t>(result.width) * 4;
    if (surface->pitch <= 0 || static_cast<std::size_t>(surface->pitch) < rowBytes)
        throw std::runtime_error("Invalid RGBA surface pitch");

    struct PixelLock {
        SDL_Surface *surface;
        bool locked = false;
        ~PixelLock() {
            if (locked)
                SDL_UnlockSurface(surface);
        }
    } lock{surface};
    if (SDL_MUSTLOCK(surface)) {
        lock.locked = succeeded(SDL_LockSurface(surface));
        if (!lock.locked)
            throw std::runtime_error(std::string("SDL surface lock failed: ") + SDL_GetError());
    }
    if (!surface->pixels)
        throw std::runtime_error("Missing RGBA surface pixels");

    const auto *pixels = static_cast<const unsigned char *>(surface->pixels);
    for (int row = 0; row < result.height; ++row)
        std::memcpy(result.bytes.data() + static_cast<std::size_t>(row) * rowBytes,
                    pixels + static_cast<std::size_t>(row) * surface->pitch, rowBytes);
    return result;
}

inline RgbaPixels readRendererRgba(SDL_Renderer *renderer, const SDL_Rect *rect = nullptr) {
    if (!renderer)
        throw std::runtime_error("Missing SDL renderer");
    if (rect)
        rgbaByteCount(rect->w, rect->h);
#if SDL_MAJOR_VERSION >= 3
    SurfacePtr pixels(SDL_RenderReadPixels(renderer, rect));
    if (!pixels)
        throw std::runtime_error(std::string("SDL_RenderReadPixels failed: ") + SDL_GetError());
    return packRgbaSurface(pixels.get());
#else
    RgbaPixels result;
    if (rect) {
        result.width = rect->w;
        result.height = rect->h;
    } else if (SDL_GetRendererOutputSize(renderer, &result.width, &result.height) != 0) {
        throw std::runtime_error(std::string("SDL_GetRendererOutputSize failed: ") + SDL_GetError());
    }
    result.bytes.resize(rgbaByteCount(result.width, result.height));
    if (SDL_RenderReadPixels(renderer, rect, SDL_PIXELFORMAT_RGBA32, result.bytes.data(), result.width * 4) != 0)
        throw std::runtime_error(std::string("SDL_RenderReadPixels failed: ") + SDL_GetError());
    return result;
#endif
}
} // namespace fn::sdl
