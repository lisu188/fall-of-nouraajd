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

void CTextureCache::invalidateChangedScope(const std::shared_ptr<CGui> &gui) {
    if (scopedPaths.empty()) {
        return;
    }
    const auto provider = scopeProvider.lock();
    const auto game = gui->getGame();
    if (provider && scopeRevision == provider->getScopeRevision() && !scopeGame.owner_before(game) &&
        !game.owner_before(scopeGame)) {
        return;
    }
    for (const auto &path : scopedPaths) {
        _textures.erase(path);
        tileTextures.erase(path);
    }
    scopedPaths.clear();
}

SDL_Texture *CTextureCache::getTexture(std::string path) {
    auto gui = _gui.lock();
    if (!gui || !gui->getRenderer()) {
        _textures.clear();
        tileTextures.clear();
        scopedPaths.clear();
        return nullptr;
    }
    invalidateChangedScope(gui);
    if (!vstd::ends_with(path, ".png")) {
        path += ".png";
    }
    if (const auto found = _textures.find(path); found != _textures.end()) {
        return found->second.get();
    }
    auto texture = loadTexture(path);
    return _textures.emplace(std::move(path), std::move(texture)).first->second.get();
}

SDL_Texture *CTextureCache::getTileTexture(std::string path, const SDL_Rect &target, TerrainFrame *frame) {
    if (frame)
        frame->source = {};
    auto gui = _gui.lock();
    if (!gui || !gui->getRenderer()) {
        _textures.clear();
        tileTextures.clear();
        scopedPaths.clear();
        return nullptr;
    }
    invalidateChangedScope(gui);
    if (!vstd::ends_with(path, ".png")) {
        path += ".png";
    }
    if (!fn::sdl::canPrescaleTile(gui->getRenderer(), target)) {
        return getTexture(std::move(path));
    }
    auto original = _textures.find(path);
    if (original != _textures.end()) {
        if (!original->second || !fn::sdl::texturePrescaleCompatible(original->second.get())) {
            return original->second.get();
        }
    }
    // Keep a single scaled extent per path. Promote it only for quarter turns, and cap the
    // entire 2x2 texture at the same maximum dimensions as a single scaled tile.
    const bool packRotations = frame && frame->rotation != 0 && frame->rotation % 90 == 0 && target.w == target.h &&
                               target.w <= fn::sdl::maxTileTextureExtent / 2;
    const auto selectFrame = [&](const TileTexture &tile) {
        if (tile.rotations) {
            if (!frame || frame->rotation % 90 != 0)
                return getTexture(path);
            const int turn = (frame->rotation / 90 % 4 + 4) % 4;
            frame->source = {turn % 2 * target.w, turn / 2 * target.h, target.w, target.h};
        }
        return tile.texture.get();
    };
    auto found = tileTextures.find(path);
    if (found != tileTextures.end()) {
        if (!found->second.scaleSafe) {
            return getTexture(std::move(path));
        }
        if (found->second.width == target.w && found->second.height == target.h &&
            (!packRotations || found->second.rotations)) {
            return selectFrame(found->second);
        }
    }

    bool scaleSafe = false;
    auto texture = loadTexture(path, target.w, target.h, &scaleSafe, packRotations);
    auto &entry = tileTextures[path];
    entry.width = target.w;
    entry.height = target.h;
    entry.scaleSafe = scaleSafe && texture != nullptr;
    entry.rotations = entry.scaleSafe && packRotations;
    if (!entry.scaleSafe) {
        entry.texture.reset();
        if (!texture) {
            return getTexture(std::move(path));
        }
        return _textures.try_emplace(std::move(path), std::move(texture)).first->second.get();
    }
    entry.texture = std::move(texture);
    ++tileTextureBuildCount;
    return selectFrame(entry);
}

fn::sdl::GuiTexturePtr CTextureCache::loadTexture(const std::string &path, int targetWidth, int targetHeight,
                                                  bool *scaleSafe, bool packRotations) {
    auto gui = _gui.lock();
    // Resolve through the owning game's per-session resources provider; fall back to the process
    // singleton only when the cache is detached from a live GUI/game (compatibility path).
    auto game = gui ? gui->getGame() : nullptr;
    auto resourcesProvider = game ? game->getResourcesProvider() : CResourcesProvider::getInstance();
    const auto [resolvedPath, fromBase] = resourcesProvider->resolvePath(path);
    // Both map-local files and cached misses depend on the active scope. Global files do not.
    if (!fromBase) {
        scopedPaths.insert(path);
        scopeProvider = resourcesProvider;
        scopeGame = game;
        scopeRevision = resourcesProvider->getScopeRevision();
    }
    if (resolvedPath.empty()) {
        _textures.try_emplace(path);
        vstd::logger::error("CTextureCache::loadTexture: cannot resolve", path, "resolved:", resolvedPath);
        return nullptr;
    }
    ++textureLoadCount;
    auto surface = fn::sdl::loadImage(resolvedPath.c_str());
    if (!surface) {
        _textures.try_emplace(path);
        vstd::logger::error("CTextureCache::loadTexture: cannot load", path, "resolved:", resolvedPath);
        return nullptr;
    }
    if (!gui) {
        return nullptr;
    }
    auto texture = CTextureUtil::calculateAlpha(gui->getRenderer(), std::move(surface), targetWidth, targetHeight,
                                                scaleSafe, packRotations);
    return fn::sdl::adoptGuiTexture(std::move(texture), _gui);
}

CTextureCache::CTextureCache(std::shared_ptr<CGui> _gui) : _gui(_gui) {}

CTextureCache::~CTextureCache() { _textures.clear(); }

CTextureCache::CTextureCache() {}
