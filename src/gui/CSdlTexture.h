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

#include "gui/CSdlNativeResources.h"

#if defined(GAME_NATIVE_SDL3_RENDER_CONTEXT)
#include <SDL3_image/SDL_image.h>
#else
#include <SDL_image.h>
#endif

#include <algorithm>
#include <cstdint>

namespace fn::sdl {
inline constexpr int maxTileTextureExtent = 512;

template <typename Result> constexpr bool succeeded(Result result) {
    if constexpr (std::same_as<Result, bool>)
        return result;
    else
        return result == 0;
}

inline bool containsTextureRect(const SDL_Rect &bounds, const SDL_Rect &target) {
    return target.x >= bounds.x && target.y >= bounds.y &&
           static_cast<std::int64_t>(target.x) + target.w <= static_cast<std::int64_t>(bounds.x) + bounds.w &&
           static_cast<std::int64_t>(target.y) + target.h <= static_cast<std::int64_t>(bounds.y) + bounds.h;
}

inline bool canPrescaleTile(SDL_Renderer *renderer, const SDL_Rect &target) {
    if (!renderer || target.w <= 0 || target.h <= 0 || target.w > maxTileTextureExtent ||
        target.h > maxTileTextureExtent)
        return false;

    float scaleX = 0, scaleY = 0;
    SDL_Rect viewport{};
    int outputWidth = 0, outputHeight = 0;
#if SDL_MAJOR_VERSION >= 3
    const auto *name = SDL_GetRendererName(renderer);
    int logicalWidth = 0, logicalHeight = 0;
    SDL_RendererLogicalPresentation presentation{};
    if (!name || SDL_strcmp(name, "software") != 0 ||
        !SDL_GetRenderLogicalPresentation(renderer, &logicalWidth, &logicalHeight, &presentation) ||
        presentation != SDL_LOGICAL_PRESENTATION_DISABLED ||
        !SDL_GetRenderScale(renderer, &scaleX, &scaleY) || !SDL_GetRenderViewport(renderer, &viewport) ||
        !SDL_GetRenderOutputSize(renderer, &outputWidth, &outputHeight))
        return false;
#else
    SDL_RendererInfo info{};
    if (SDL_GetRendererInfo(renderer, &info) != 0 || (info.flags & SDL_RENDERER_SOFTWARE) == 0)
        return false;
    const auto quality = SDL_GetHint(SDL_HINT_RENDER_SCALE_QUALITY);
    if (quality && SDL_strcmp(quality, "0") != 0 && SDL_strcasecmp(quality, "nearest") != 0)
        return false;
    SDL_RenderGetScale(renderer, &scaleX, &scaleY);
    SDL_RenderGetViewport(renderer, &viewport);
    if (SDL_GetRendererOutputSize(renderer, &outputWidth, &outputHeight) != 0)
        return false;
#endif
    if (SDL_GetRenderTarget(renderer) || scaleX != 1.0f || scaleY != 1.0f || viewport.x != 0 || viewport.y != 0)
        return false;
    viewport.w = std::min(viewport.w, outputWidth);
    viewport.h = std::min(viewport.h, outputHeight);
    if (!containsTextureRect(viewport, target))
        return false;
    SDL_Rect clip{};
#if SDL_MAJOR_VERSION >= 3
    if (SDL_RenderClipEnabled(renderer) &&
        (!SDL_GetRenderClipRect(renderer, &clip) || !containsTextureRect(clip, target)))
        return false;
#else
    if (SDL_RenderIsClipEnabled(renderer)) {
        SDL_RenderGetClipRect(renderer, &clip);
        if (!containsTextureRect(clip, target))
            return false;
    }
#endif
    return true;
}

inline bool texturePrescaleCompatible(SDL_Texture *texture) {
    if (!texture)
        return false;
    SDL_ScaleMode mode{};
    SDL_BlendMode blend{};
    Uint8 red = 0, green = 0, blue = 0, alpha = 0;
#if SDL_MAJOR_VERSION >= 3
    constexpr auto nearest = SDL_SCALEMODE_NEAREST;
#else
    constexpr auto nearest = SDL_ScaleModeNearest;
#endif
    return succeeded(SDL_GetTextureScaleMode(texture, &mode)) && mode == nearest &&
           succeeded(SDL_GetTextureColorMod(texture, &red, &green, &blue)) &&
           red == 255 && green == 255 && blue == 255 &&
           succeeded(SDL_GetTextureAlphaMod(texture, &alpha)) && alpha == 255 &&
           succeeded(SDL_GetTextureBlendMode(texture, &blend)) && blend == SDL_BLENDMODE_BLEND;
}

inline SurfacePtr loadImage(const char *path) {
    return SurfacePtr(IMG_Load(path));
}

inline SurfacePtr createRgbaSurface(int width, int height) {
#if SDL_MAJOR_VERSION >= 3
    return SurfacePtr(SDL_CreateSurface(width, height, SDL_PIXELFORMAT_RGBA32));
#else
    return SurfacePtr(SDL_CreateRGBSurfaceWithFormat(0, width, height, 32, SDL_PIXELFORMAT_RGBA32));
#endif
}

inline SurfacePtr convertRgbaSurface(SDL_Surface *surface) {
#if SDL_MAJOR_VERSION >= 3
    return SurfacePtr(SDL_ConvertSurface(surface, SDL_PIXELFORMAT_RGBA32));
#else
    return SurfacePtr(SDL_ConvertSurfaceFormat(surface, SDL_PIXELFORMAT_RGBA32, 0));
#endif
}

inline bool blitNearest(SDL_Surface *source, SDL_Surface *target) {
#if SDL_MAJOR_VERSION >= 3
    return SDL_BlitSurfaceScaled(source, nullptr, target, nullptr, SDL_SCALEMODE_NEAREST);
#else
    return SDL_BlitScaled(source, nullptr, target, nullptr) == 0;
#endif
}

inline TexturePtr createSpriteTexture(SDL_Renderer *renderer, SDL_Surface *surface) {
    TexturePtr texture(SDL_CreateTextureFromSurface(renderer, surface));
#if SDL_MAJOR_VERSION >= 3
    if (texture && !SDL_SetTextureScaleMode(texture.get(), SDL_SCALEMODE_NEAREST))
        return nullptr;
#endif
    return texture;
}
} // namespace fn::sdl
