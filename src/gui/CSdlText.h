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

#if defined(GAME_USE_SDL3) || defined(GAME_NATIVE_SDL3_RENDER_CONTEXT)
#include <SDL3_ttf/SDL_ttf.h>
#else
#include <SDL_ttf.h>
#endif

#include <string>

namespace fn::sdl {
using FontDeleter = ResourceDeleter<TTF_Font, TTF_CloseFont>;
using FontPtr = std::unique_ptr<TTF_Font, FontDeleter>;

inline bool ensureFontInitialized() {
    if (TTF_WasInit() > 0)
        return true;
#if SDL_MAJOR_VERSION >= 3
    return TTF_Init();
#else
    return TTF_Init() == 0;
#endif
}

inline FontPtr openFont(const char *path, int size) {
    if (!path || !*path || size <= 0 || !ensureFontInitialized())
        return nullptr;
#if SDL_MAJOR_VERSION >= 3
    return FontPtr(TTF_OpenFont(path, static_cast<float>(size)));
#else
    return FontPtr(TTF_OpenFont(path, size));
#endif
}

inline SurfacePtr renderUtf8(TTF_Font *font, const std::string &text, SDL_Color color, int width = 0) {
    if (!font || text.empty() || text.front() == '\0' || width < 0)
        return nullptr;
#if SDL_MAJOR_VERSION >= 3
    const auto nul = text.find('\0');
    const auto length = nul == std::string::npos ? text.size() : nul;
    return SurfacePtr(width > 0 ? TTF_RenderText_Blended_Wrapped(font, text.c_str(), length, color, width)
                                : TTF_RenderText_Blended(font, text.c_str(), length, color));
#else
    return SurfacePtr(width > 0 ? TTF_RenderUTF8_Blended_Wrapped(font, text.c_str(), color, static_cast<Uint32>(width))
                                : TTF_RenderUTF8_Blended(font, text.c_str(), color));
#endif
}

inline TexturePtr createTextTexture(SDL_Renderer *renderer, TTF_Font *font, const std::string &text, SDL_Color color,
                                    int width = 0) {
    if (!renderer)
        return nullptr;
    auto surface = renderUtf8(font, text, color, width);
    if (!surface)
        return nullptr;
    TexturePtr texture(SDL_CreateTextureFromSurface(renderer, surface.get()));
#if SDL_MAJOR_VERSION >= 3
    if (texture && !SDL_SetTextureScaleMode(texture.get(), SDL_SCALEMODE_NEAREST))
        return nullptr;
#endif
    return texture;
}
} // namespace fn::sdl
