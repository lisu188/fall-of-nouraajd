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
#include "CTextManager.h"
#include "core/CProvider.h"
#include "core/CUtil.h"
#include "gui/CSdlText.h"
#include "gui/CSdlTextureSize.h"

#include <algorithm>
#include <cmath>

namespace {
constexpr std::size_t MAX_TEXT_TEXTURES = 512;
constexpr std::size_t MAX_RENDER_TEXT_BYTES = 4096;
constexpr int MAX_TEXT_WRAP_WIDTH = 8192;

std::string boundedText(std::string text) {
    if (text.size() > MAX_RENDER_TEXT_BYTES) {
        auto size = MAX_RENDER_TEXT_BYTES;
        while (size > 0 && (static_cast<unsigned char>(text[size]) & 0xc0) == 0x80)
            --size;
        text.resize(size);
    }
    return text;
}

int boundedWidth(int width) { return std::clamp(width, 0, MAX_TEXT_WRAP_WIDTH); }
} // namespace

SDL_Texture *CTextManager::getTexture(const std::string &text, int width, const std::string &role, SDL_Color color) {
    auto gui = _gui.lock();
    if (!gui || !gui->getRenderer()) {
        _textures.clear();
        return nullptr;
    }
    if (text.empty())
        return nullptr;
    if (gui->isHighContrast())
        color = {255, 255, 255, 255};
    const auto normalizedRole = role == "title" || role == "heading" || role == "masthead" || role == "plate" ||
                                        role == "dialogue" || role == "small"
                                    ? role
                                    : "body";
    const int size = getFontSize(normalizedRole);
    const Uint32 packedColor = (Uint32(color.r) << 24) | (Uint32(color.g) << 16) | (Uint32(color.b) << 8) | color.a;
    auto key = std::make_tuple(boundedText(text), boundedWidth(width), normalizedRole, size, packedColor);
    auto texture = _textures.find(key);
    if (texture == _textures.end()) {
        if (_textures.size() >= MAX_TEXT_TEXTURES) {
            _textures.clear();
        }
        auto loaded = loadTexture(std::get<0>(key), std::get<1>(key), normalizedRole, size, color);
        auto [inserted, _] = _textures.emplace(std::move(key), fn::sdl::adoptGuiTexture(std::move(loaded), _gui));
        return inserted->second.get();
    }
    return texture->second.get();
}

fn::sdl::TexturePtr CTextManager::loadTexture(const std::string &text, int width, const std::string &role, int size,
                                              SDL_Color color) {
    ++textureLoads;
    auto gui = _gui.lock();
    auto font = getFont(role, size);
    // The original lettering has no typographic quotes, multiplication sign or accented glyphs.
    // Choose one face for the complete string so measurement and rendering always agree.
    if (font && (role == "title" || role == "heading" || role == "masthead" || role == "plate")) {
        const char *cursor = text.c_str();
        while (*cursor) {
            const auto codepoint = SDL_StepUTF8(&cursor, nullptr);
            if (codepoint > 32 && !TTF_FontHasGlyph(font, codepoint)) {
                font = getFont("dialogue", size);
                break;
            }
        }
    }
    if (!font || !gui || !gui->getRenderer()) {
        return nullptr;
    }
    auto texture = fn::sdl::createTextTexture(gui->getRenderer(), font, text, color, width);
    if (!texture)
        vstd::logger::error(SDL_GetError());
    return texture;
}

CTextManager::CTextManager(const std::shared_ptr<CGui> &gui) : _gui(gui) { SDL_SAFE(fn::sdl::ensureFontInitialized()); }

TTF_Font *CTextManager::getFont(const std::string &role, int size) {
    const std::string family = role == "title" || role == "heading" || role == "masthead" || role == "plate"
                                   ? "ampersand.ttf"
                               : role == "dialogue" ? "SourceSerif4-Semibold.ttf"
                                                    : "SourceSans3-Regular.ttf";
    auto key = std::make_pair(family, size);
    if (auto it = fonts.find(key); it != fonts.end())
        return it->second.get();
    // A bounded font cache also bounds native glyph caches after repeated scale changes.
    if (fonts.size() >= 24)
        fonts.clear();
    auto gui = _gui.lock();
    auto game = gui ? gui->getGame() : nullptr;
    auto resourcesProvider = game ? game->getResourcesProvider() : CResourcesProvider::getInstance();
    auto resolved = resourcesProvider->getPath("fonts/" + family);
    if (resolved.empty())
        resolved = resourcesProvider->getPath("fonts/ampersand.ttf");
    if (resolved.empty())
        return nullptr;
    auto [it, _] = fonts.emplace(key, fn::sdl::openFont(resolved.c_str(), size));
    return it->second.get();
}

int CTextManager::getFontSize(const std::string &role) const {
    const int base = role == "masthead"   ? 76
                     : role == "title"    ? 40
                     : role == "heading"  ? 32
                     : role == "dialogue" ? 25
                     : role == "plate"    ? 26
                     : role == "small"    ? 22
                                          : 24;
    auto gui = _gui.lock();
    return std::clamp(static_cast<int>(std::lround(base * (gui ? gui->getTextScale() : 1.0))), 18, 144);
}

CTextManager::~CTextManager() {
    _textures.clear();
    fonts.clear();
}

void CTextManager::clearCache() {
    _textures.clear();
    fonts.clear();
}
std::size_t CTextManager::getCachedTextureCount() const { return _textures.size(); }
std::size_t CTextManager::getCachedFontCount() const { return fonts.size(); }

std::pair<int, int> CTextManager::measureText(const std::string &text, int width, const std::string &role) {
    int w = 0, h = 0;
    if (auto texture = getTexture(text, width, role))
        fn::sdl::queryTextureSize(texture, w, h);
    return {w, h};
}

void CTextManager::drawTextStyled(const std::string &text, const std::shared_ptr<SDL_Rect> &rect,
                                  const std::string &role, SDL_Color color, bool centered, int offsetY) {
    auto gui = _gui.lock();
    if (!gui || !rect || text.empty() || rect->w <= 0 || rect->h <= 0)
        return;
    auto texture = getTexture(text, rect->w, role, color);
    if (!texture)
        return;
    SDL_Rect target{rect->x, rect->y + offsetY, 0, 0};
    if (!SDL_SAFE(fn::sdl::queryTextureSize(texture, target.w, target.h)))
        return;
    if (centered) {
        target.x += std::max(0, (rect->w - target.w) / 2);
        target.y += std::max(0, (rect->h - target.h) / 2);
    }
    gui->getRenderContext().copy(texture, nullptr, &target, rect.get());
}

int CTextManager::countLines(const std::string &text, int w) {
    SDL_Rect wrapped;
    SDL_Texture *wrappedTexture = getTexture(text, w);
    if (!wrappedTexture) {
        return 1;
    }
    if (!SDL_SAFE(fn::sdl::queryTextureSize(wrappedTexture, wrapped.w, wrapped.h)))
        return 1;
    SDL_Rect notWrapped;
    SDL_Texture *notWrappedTexture = getTexture(text);
    if (!notWrappedTexture) {
        return 1;
    }
    if (!SDL_SAFE(fn::sdl::queryTextureSize(notWrappedTexture, notWrapped.w, notWrapped.h)))
        return 1;
    if (wrapped.h <= 0 || notWrapped.h <= 0) {
        return 1;
    }
    int lines = wrapped.h / notWrapped.h;
    return lines > 0 ? lines : 1;
}

void CTextManager::drawText(const std::string &text, int x, int y, int w) {
    if (text.empty()) {
        return;
    }
    const auto gui = _gui.lock();
    auto *texture = getTexture(text, w);
    SDL_Rect actual{x, y, 0, 0};
    if (gui && texture && SDL_SAFE(fn::sdl::queryTextureSize(texture, actual.w, actual.h))) {
        gui->getRenderContext().copy(texture, nullptr, actual);
    }
}

void CTextManager::drawTextCentered(const std::string &text, int x, int y, int w, int h) {
    if (text.empty()) {
        return;
    }
    const auto gui = _gui.lock();
    auto *texture = getTexture(text, w);
    int width = 0, height = 0;
    if (gui && texture && SDL_SAFE(fn::sdl::queryTextureSize(texture, width, height))) {
        auto centered = CUtil::boxInBox(CUtil::rect(x, y, w, h), CUtil::rect(0, 0, width, height));
        const SDL_Rect clip{x, y, std::max(0, w), std::max(0, h)};
        gui->getRenderContext().copy(texture, nullptr, centered.get(), &clip);
    }
}

void CTextManager::drawTextCentered(const std::string &text, const std::shared_ptr<SDL_Rect> &rect) {
    drawTextCentered(text, rect->x, rect->y, rect->w, rect->h);
}

void CTextManager::drawText(const std::string &text, const std::shared_ptr<SDL_Rect> &rect) {
    drawTextScrolled(text, rect, 0);
}

void CTextManager::drawTextScrolled(const std::string &text, const std::shared_ptr<SDL_Rect> &rect, int offsetY) {
    const auto gui = _gui.lock();
    if (!gui || !rect || text.empty()) {
        return;
    }
    auto *texture = getTexture(text, rect->w);
    SDL_Rect actual{rect->x, rect->y + offsetY, 0, 0};
    if (texture && SDL_SAFE(fn::sdl::queryTextureSize(texture, actual.w, actual.h))) {
        const SDL_Rect clip{rect->x, rect->y, std::max(0, rect->w), std::max(0, rect->h)};
        gui->getRenderContext().copy(texture, nullptr, actual, &clip);
    }
}

std::pair<int, int> CTextManager::getWrappedTextureSize(const std::string &text, int width) {
    int w = 0, h = 0;
    if (auto texture = getTexture(text, width)) {
        SDL_SAFE(fn::sdl::queryTextureSize(texture, w, h));
    }
    return {w, h};
}

std::pair<int, int> CTextManager::getTextureSize(std::string text) {
    int w = 0, h = 0;
    if (vstd::ctn(text, '\n')) {
        for (const auto &line : vstd::split(text, '\n')) {
            auto lineSize = getTextureSize(line);
            if (lineSize.first > w) {
                w = lineSize.first;
            }
            h += lineSize.second;
        }
    } else {
        SDL_Texture *pTexture = getTexture(text);
        if (!pTexture) {
            return std::make_pair(0, 0);
        }
        SDL_SAFE(fn::sdl::queryTextureSize(pTexture, w, h));
    }
    return std::make_pair(w, h);
}
