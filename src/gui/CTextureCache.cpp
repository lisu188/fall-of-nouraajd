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
#include "CTextureCache.h"
#include "core/CProvider.h"
#include "core/CUtil.h"
#include "gui/CSdlTexture.h"


SDL_Texture *CTextureCache::getTexture(std::string path) {
    auto gui = _gui.lock();
    if (!gui || !gui->getRenderer()) {
        _textures.clear();
        tileTextures.clear();
        return nullptr;
    }
    if (vstd::ends_with(path, ".png")) {
        auto anim = _textures.find(path);
        if (anim == _textures.end()) {
            auto texture = loadTexture(path);
            auto [inserted, _] =
                _textures.emplace(path, fn::sdl::GuiTexturePtr(texture.release(), fn::sdl::GuiTextureDeleter{_gui}));
            return inserted->second.get();
        }
        return anim->second.get();
    }
    return getTexture(path + ".png");
}

SDL_Texture *CTextureCache::getTileTexture(std::string path, const SDL_Rect &target) {
    auto gui = _gui.lock();
    if (!gui || !gui->getRenderer()) {
        _textures.clear();
        tileTextures.clear();
        return nullptr;
    }
    if (!vstd::ends_with(path, ".png")) {
        path += ".png";
    }
    if (!fn::sdl::canPrescaleTile(gui->getRenderer(), target)) {
        return getTexture(std::move(path));
    }
    auto original = _textures.find(path);
    if (original != _textures.end() && original->second) {
        if (!fn::sdl::texturePrescaleCompatible(original->second.get())) {
            return original->second.get();
        }
    }
    auto found = tileTextures.find(path);
    if (found != tileTextures.end()) {
        if (!found->second.scaleSafe) {
            return getTexture(std::move(path));
        }
        if (found->second.width == target.w && found->second.height == target.h) {
            return found->second.texture.get();
        }
    }

    bool scaleSafe = false;
    auto texture = loadTexture(path, target.w, target.h, &scaleSafe);
    auto &entry = tileTextures[path];
    entry.width = target.w;
    entry.height = target.h;
    entry.scaleSafe = scaleSafe && texture != nullptr;
    if (!entry.scaleSafe) {
        entry.texture.reset();
        if (!texture) {
            return getTexture(std::move(path));
        }
        auto [original, inserted] = _textures.try_emplace(path, nullptr, fn::sdl::GuiTextureDeleter{_gui});
        if (inserted) {
            original->second.reset(texture.release());
        }
        return original->second.get();
    }
    entry.texture = fn::sdl::GuiTexturePtr(texture.release(), fn::sdl::GuiTextureDeleter{_gui});
    ++tileTextureBuildCount;
    return entry.texture.get();
}

fn::sdl::TexturePtr CTextureCache::loadTexture(std::string path, int targetWidth, int targetHeight, bool *scaleSafe) {
    auto gui = _gui.lock();
    // Resolve through the owning game's per-session resources provider; fall back to the process
    // singleton only when the cache is detached from a live GUI/game (compatibility path).
    auto game = gui ? gui->getGame() : nullptr;
    auto resourcesProvider = game ? game->getResourcesProvider() : CResourcesProvider::getInstance();
    const auto resolvedPath = resourcesProvider->getPath(path);
    if (resolvedPath.empty()) {
        vstd::logger::error("CTextureCache::loadTexture: cannot resolve", path, "resolved:", resolvedPath);
        return nullptr;
    }
    ++textureLoadCount;
    auto surface = fn::sdl::loadImage(resolvedPath.c_str());
    if (!surface) {
        vstd::logger::error("CTextureCache::loadTexture: cannot load", path, "resolved:", resolvedPath);
        return nullptr;
    }
    return gui ? CTextureUtil::calculateAlpha(gui->getRenderer(), std::move(surface), targetWidth, targetHeight,
                                              scaleSafe)
               : nullptr;
}

CTextureCache::CTextureCache(std::shared_ptr<CGui> _gui) : _gui(_gui) {}

CTextureCache::~CTextureCache() { _textures.clear(); }

CTextureCache::CTextureCache() {}
