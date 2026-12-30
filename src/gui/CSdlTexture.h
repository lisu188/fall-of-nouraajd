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
#include <string>
#include <utility>

namespace fn::sdl {
inline constexpr int maxTileTextureExtent = 512;

// Cached textures are shared between draws. Restore the exact previous modulation,
// including fractional channel values that cannot be represented by an 8-bit tint.
class ScopedTextureTint {
  public:
    ScopedTextureTint(SDL_Texture *texture, SDL_Color tint) {
        if (!texture || !SDL_GetTextureColorModFloat(texture, &previous.r, &previous.g, &previous.b) ||
            !SDL_GetTextureAlphaModFloat(texture, &previous.a)) {
            return;
        }
        target = texture;
        SDL_SetTextureColorMod(target, tint.r, tint.g, tint.b);
        SDL_SetTextureAlphaMod(target, tint.a);
    }

    ScopedTextureTint(SDL_Texture *texture, Uint8 opacity) {
        if (texture && SDL_GetTextureAlphaModFloat(texture, &previous.a)) {
            target = texture;
            alphaOnly = true;
            SDL_SetTextureAlphaMod(target, opacity);
        }
    }

    ScopedTextureTint(const ScopedTextureTint &) = delete;
    ScopedTextureTint &operator=(const ScopedTextureTint &) = delete;

    ~ScopedTextureTint() {
        if (target) {
            if (!alphaOnly) {
                SDL_SetTextureColorModFloat(target, previous.r, previous.g, previous.b);
            }
            SDL_SetTextureAlphaModFloat(target, previous.a);
        }
    }

  private:
    SDL_Texture *target = nullptr;
    SDL_FColor previous{};
    bool alphaOnly = false;
};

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
        presentation != SDL_LOGICAL_PRESENTATION_DISABLED || !SDL_GetRenderScale(renderer, &scaleX, &scaleY) ||
        !SDL_GetRenderViewport(renderer, &viewport) || !SDL_GetRenderOutputSize(renderer, &outputWidth, &outputHeight))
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
           succeeded(SDL_GetTextureColorMod(texture, &red, &green, &blue)) && red == 255 && green == 255 &&
           blue == 255 && succeeded(SDL_GetTextureAlphaMod(texture, &alpha)) && alpha == 255 &&
           succeeded(SDL_GetTextureBlendMode(texture, &blend)) && blend == SDL_BLENDMODE_BLEND;
}

inline SurfacePtr loadImage(const char *path) { return SurfacePtr(IMG_Load(path)); }

inline bool setWindowIcon(SDL_Window *window, const std::string &path) {
    if (!window || path.empty()) {
        return false;
    }
    const auto *driver = SDL_GetCurrentVideoDriver();
    if (!driver || SDL_strcmp(driver, "dummy") == 0 || SDL_strcmp(driver, "offscreen") == 0) {
        return false;
    }
    auto icon = loadImage(path.c_str());
    return icon && SDL_SetWindowIcon(window, icon.get());
}

inline bool prescaleBinaryAlpha(SurfacePtr &source, int width, int height) {
    if (!source || width <= 0 || height <= 0 || width > maxTileTextureExtent || height > maxTileTextureExtent)
        return false;

    auto scaled = createRgbaSurface(width, height);
    if (!scaled || !SDL_SetSurfaceBlendMode(source.get(), SDL_BLENDMODE_NONE))
        return false;
    if (!SDL_BlitSurfaceScaled(source.get(), nullptr, scaled.get(), nullptr, SDL_SCALEMODE_NEAREST) ||
        !SDL_SetSurfaceBlendMode(scaled.get(), SDL_BLENDMODE_BLEND)) {
        SDL_SetSurfaceBlendMode(source.get(), SDL_BLENDMODE_BLEND);
        return false;
    }
    source = std::move(scaled);
    return true;
}

inline bool disableTextureBlending(SDL_Texture *texture) {
    return texture && SDL_SetTextureBlendMode(texture, SDL_BLENDMODE_NONE);
}

inline TexturePtr createSpriteTexture(SDL_Renderer *renderer, SDL_Surface *surface) {
    TexturePtr texture(SDL_CreateTextureFromSurface(renderer, surface));
    if (texture && !SDL_SetTextureScaleMode(texture.get(), SDL_SCALEMODE_NEAREST))
        return nullptr;
    return texture;
}
} // namespace fn::sdl
