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
#include "gui/CSdlSurface.h"

#include <SDL3_image/SDL_image.h>

#include <algorithm>
#include <cstdint>

namespace fn::sdl {
inline constexpr int maxTileTextureExtent = 512;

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
    const auto *name = SDL_GetRendererName(renderer);
    int logicalWidth = 0, logicalHeight = 0;
    SDL_RendererLogicalPresentation presentation{};
    if (!name || SDL_strcmp(name, "software") != 0 ||
        !SDL_GetRenderLogicalPresentation(renderer, &logicalWidth, &logicalHeight, &presentation) ||
        presentation != SDL_LOGICAL_PRESENTATION_DISABLED ||
        !SDL_GetRenderScale(renderer, &scaleX, &scaleY) || !SDL_GetRenderViewport(renderer, &viewport) ||
        !SDL_GetRenderOutputSize(renderer, &outputWidth, &outputHeight))
        return false;
    if (SDL_GetRenderTarget(renderer) || scaleX != 1.0f || scaleY != 1.0f || viewport.x != 0 || viewport.y != 0)
        return false;
    viewport.w = std::min(viewport.w, outputWidth);
    viewport.h = std::min(viewport.h, outputHeight);
    if (!containsTextureRect(viewport, target))
        return false;
    SDL_Rect clip{};
    if (SDL_RenderClipEnabled(renderer) &&
        (!SDL_GetRenderClipRect(renderer, &clip) || !containsTextureRect(clip, target)))
        return false;
    return true;
}

inline bool texturePrescaleCompatible(SDL_Texture *texture) {
    if (!texture)
        return false;
    SDL_ScaleMode mode{};
    SDL_BlendMode blend{};
    Uint8 red = 0, green = 0, blue = 0, alpha = 0;
    constexpr auto nearest = SDL_SCALEMODE_NEAREST;
    return succeeded(SDL_GetTextureScaleMode(texture, &mode)) && mode == nearest &&
           succeeded(SDL_GetTextureColorMod(texture, &red, &green, &blue)) &&
           red == 255 && green == 255 && blue == 255 &&
           succeeded(SDL_GetTextureAlphaMod(texture, &alpha)) && alpha == 255 &&
           succeeded(SDL_GetTextureBlendMode(texture, &blend)) && blend == SDL_BLENDMODE_BLEND;
}

inline SurfacePtr loadImage(const char *path) {
    return SurfacePtr(IMG_Load(path));
}

inline bool blitNearest(SDL_Surface *source, SDL_Surface *target) {
    return SDL_BlitSurfaceScaled(source, nullptr, target, nullptr, SDL_SCALEMODE_NEAREST);
}

inline TexturePtr createSpriteTexture(SDL_Renderer *renderer, SDL_Surface *surface) {
    TexturePtr texture(SDL_CreateTextureFromSurface(renderer, surface));
    if (texture && !SDL_SetTextureScaleMode(texture.get(), SDL_SCALEMODE_NEAREST))
        return nullptr;
    return texture;
}
} // namespace fn::sdl
