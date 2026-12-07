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

#include "core/CGlobal.h"
#include "gui/CSdlNativeResources.h"

class CGui;

namespace fn::sdl {
using FontDeleter = ResourceDeleter<TTF_Font, TTF_CloseFont>;

struct GuiTextureDeleter {
    std::weak_ptr<CGui> owner;

    void operator()(SDL_Texture *texture) const noexcept;
};

using GuiTexturePtr = std::unique_ptr<SDL_Texture, GuiTextureDeleter>;
using FontPtr = std::unique_ptr<TTF_Font, FontDeleter>;
} // namespace fn::sdl
