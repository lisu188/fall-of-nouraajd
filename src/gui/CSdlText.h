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

#include "gui/CSdlNativeResources.h"

#include <SDL3_ttf/SDL_ttf.h>

#include <string>

namespace fn::sdl {
using FontDeleter = ResourceDeleter<TTF_Font, TTF_CloseFont>;
using FontPtr = std::unique_ptr<TTF_Font, FontDeleter>;

inline bool ensureFontInitialized() {
    if (TTF_WasInit() > 0)
        return true;
    return TTF_Init();
}

inline FontPtr openFont(const char *path, int size) {
    if (!path || !*path || size <= 0 || !ensureFontInitialized())
        return nullptr;
    return FontPtr(TTF_OpenFont(path, static_cast<float>(size)));
}

inline SurfacePtr renderUtf8(TTF_Font *font, const std::string &text, SDL_Color color, int width = 0) {
    if (!font || text.empty() || text.front() == '\0' || width < 0)
        return nullptr;
    const auto nul = text.find('\0');
    const auto length = nul == std::string::npos ? text.size() : nul;
    return SurfacePtr(width > 0 ? TTF_RenderText_Blended_Wrapped(font, text.c_str(), length, color, width)
                                : TTF_RenderText_Blended(font, text.c_str(), length, color));
}

inline TexturePtr createTextTexture(SDL_Renderer *renderer, TTF_Font *font, const std::string &text, SDL_Color color,
                                    int width = 0) {
    if (!renderer)
        return nullptr;
    auto surface = renderUtf8(font, text, color, width);
    if (!surface)
        return nullptr;
    TexturePtr texture(SDL_CreateTextureFromSurface(renderer, surface.get()));
    if (texture && !SDL_SetTextureScaleMode(texture.get(), SDL_SCALEMODE_NEAREST))
        return nullptr;
    return texture;
}
} // namespace fn::sdl
