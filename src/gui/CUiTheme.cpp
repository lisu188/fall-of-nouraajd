/*
fall-of-nouraajd c++ dark fantasy game
Copyright (C) 2026 Andrzej Lis
SPDX-License-Identifier: GPL-3.0-or-later
*/
#include "gui/CUiTheme.h"
#include "gui/CTextureCache.h"
#include "gui/CSdlTextureSize.h"

namespace UiTheme {
namespace {
void wash(SDL_Renderer *renderer, SDL_Rect rect, SDL_Color color) {
    SDL_BlendMode previous = SDL_BLENDMODE_NONE;
    SDL_GetRenderDrawBlendMode(renderer, &previous);
    SDL_SetRenderDrawBlendMode(renderer, SDL_BLENDMODE_BLEND);
    fill(renderer, rect, color);
    SDL_SetRenderDrawBlendMode(renderer, previous);
}

// Leave the engraved corners intact even on long, narrow controls.
void slices(const std::shared_ptr<CGui> &gui, SDL_Texture *texture, SDL_Rect rect, int cutX, int cutY, int edgeX,
            int edgeY) {
    int w = 0, h = 0;
    if (!fn::sdl::queryTextureSize(texture, w, h) || w <= 2 * cutX || h <= 2 * cutY)
        return;
    edgeX = std::min(rect.w / 2, edgeX);
    edgeY = std::min(rect.h / 2, edgeY);
    const int sx[] = {0, cutX, w - cutX, w};
    const int sy[] = {0, cutY, h - cutY, h};
    const int dx[] = {0, edgeX, rect.w - edgeX, rect.w};
    const int dy[] = {0, edgeY, rect.h - edgeY, rect.h};
    for (int y = 0; y < 3; ++y) {
        for (int x = 0; x < 3; ++x) {
            SDL_Rect src{sx[x], sy[y], sx[x + 1] - sx[x], sy[y + 1] - sy[y]};
            SDL_Rect dst{rect.x + dx[x], rect.y + dy[y], dx[x + 1] - dx[x], dy[y + 1] - dy[y]};
            if (dst.w > 0 && dst.h > 0)
                gui->getRenderContext().copy(texture, &src, dst);
        }
    }
}
} // namespace

void chart(const std::shared_ptr<CGui> &gui, SDL_Rect rect) {
    if (rect.w <= 0 || rect.h <= 0)
        return;
    auto texture = gui->getTextureCache()->getTexture("images/panel.png");
    int width = 0, height = 0;
    if (!fn::sdl::queryTextureSize(texture, width, height)) {
        fill(gui->getRenderer(), rect, Ink);
        return;
    }
    const auto scale = std::min(double(width) / rect.w, double(height) / rect.h);
    const int w = std::max(1, int(rect.w * scale)), h = std::max(1, int(rect.h * scale));
    SDL_Rect src{(width - w) * 2 / 3, (height - h) / 2, w, h};
    gui->getRenderContext().copy(texture, &src, rect);
}

void paper(const std::shared_ptr<CGui> &gui, SDL_Rect rect) {
    if (rect.w <= 0 || rect.h <= 0)
        return;
    auto renderer = gui->getRenderer();
    if (gui->isHighContrast()) {
        fill(renderer, rect, {12, 10, 8, 255});
        stroke(renderer, rect, Ivory);
        return;
    }
    auto texture = gui->getTextureCache()->getTexture("images/manuscript.png");
    if (texture) {
        if (rect.h < scaled(gui, 150) || rect.w < scaled(gui, 220)) {
            // A strip cut from the quiet middle of the page, without squeezing the marginalia.
            int width = 0, height = 0;
            if (fn::sdl::queryTextureSize(texture, width, height)) {
                SDL_Rect src{width / 6, height / 3, width * 2 / 3, height / 3};
                gui->getRenderContext().copy(texture, &src, rect);
            }
        } else {
            gui->getRenderContext().copy(texture, nullptr, rect);
            // Leave a darker deckle at the edge, but soften inked corners under writing.
            const int edge = std::min({rect.w / 100, rect.h / 100, scaled(gui, 7)});
            wash(renderer, {rect.x + edge, rect.y + edge, rect.w - 2 * edge, rect.h - 2 * edge}, {255, 234, 189, 161});
        }
    } else {
        fill(renderer, rect, Panel);
    }
    stroke(renderer, rect, Accent);
}

void rule(const std::shared_ptr<CGui> &gui, SDL_Rect rect) {
    auto renderer = gui->getRenderer();
    const auto color = gui->isHighContrast() ? Ivory : Border;
    const int middle = rect.x + rect.w / 2;
    const int y = rect.y + rect.h / 2;
    const int r = scaled(gui, 4);
    fill(renderer, {rect.x, y, rect.w, 1}, color);
    for (int i = -r; i <= r; ++i) {
        const int half = r - std::abs(i);
        fill(renderer, {middle - half, y + i, 2 * half + 1, 1}, color);
    }
    for (int side : {-1, 1})
        fill(renderer, {middle + side * 3 * r - r / 2, y - r / 2, r, r}, color);
}

void plate(const std::shared_ptr<CGui> &gui, SDL_Rect rect, bool pressed, bool enabled, bool focused, bool hovered) {
    if (rect.w <= 0 || rect.h <= 0)
        return;
    auto renderer = gui->getRenderer();
    const bool contrast = gui->isHighContrast();
    if (contrast) {
        fill(renderer, rect, pressed || hovered ? SDL_Color{62, 51, 35, 255} : Ink);
        stroke(renderer, rect, enabled ? Ivory : Border);
    } else {
        auto texture = gui->getTextureCache()->getTexture(pressed ? "images/button_on.png" : "images/button_off.png");
        const int cap = std::min(scaled(gui, 44), rect.h * 5 / 12);
        if (texture) {
            slices(gui, texture, rect, 68, 51, cap, std::max(1, cap * 3 / 4));
            const int inset = std::max(1, cap / 5);
            const SDL_Rect face{rect.x + inset, rect.y + inset, rect.w - 2 * inset, rect.h - 2 * inset};
            if (!enabled)
                wash(renderer, face, {213, 196, 160, 227});
            else if (pressed || hovered)
                wash(renderer, face, {241, 223, 184, static_cast<Uint8>(pressed ? 123 : 74)});
        } else {
            fill(renderer, rect, pressed ? Selection : Background);
        }
    }
    if (focused || (hovered && enabled)) {
        const auto color = contrast ? Ivory : Ink;
        stroke(renderer, rect, color);
        if (focused) {
            const int line = scaled(gui, 3);
            fill(renderer, {rect.x + rect.w / 5, rect.y + rect.h - line * 2, rect.w * 3 / 5, line}, color);
        }
    }
}

void scroll(const std::shared_ptr<CGui> &gui, SDL_Rect rect) {
    auto texture = gui->getTextureCache()->getTexture("images/tooltip.png");
    if (gui->isHighContrast() || !texture) {
        paper(gui, rect);
        return;
    }
    const int edge = std::min(scaled(gui, 12), std::min(rect.w, rect.h) / 4);
    slices(gui, texture, rect, 109, 200, edge, edge);
    wash(gui->getRenderer(), {rect.x + edge, rect.y + edge, rect.w - 2 * edge, rect.h - 2 * edge},
         {241, 223, 184, 199});
}
} // namespace UiTheme
