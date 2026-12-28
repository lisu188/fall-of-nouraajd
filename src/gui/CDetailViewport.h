/*
fall-of-nouraajd c++ dark fantasy game
Copyright (C) 2026 Andrzej Lis
SPDX-License-Identifier: GPL-3.0-or-later
*/
#pragma once

#include "gui/CTextManager.h"
#include "gui/CTextParagraphs.h"
#include "gui/CUiTheme.h"

#include <algorithm>
#include <vector>

namespace DetailViewport {
class Layout {
  public:
    using Paragraph = TextLayout::Paragraph;

    bool update(const std::shared_ptr<CGui> &gui, const std::string &text, int width) {
        auto textManager = gui->getTextManager();
        width = std::max(1, width);
        if (measuredText == text && measuredWidth == width && measuredScale == gui->getTextScale() &&
            measuredManager.lock() == textManager) {
            return false;
        }
        paragraphs.clear();
        contentHeight = 0;
        lineHeight = std::max(1, textManager->measureText("Ag", width).second);
        TextLayout::appendParagraphs(paragraphs, text, contentHeight, [&](const std::string &chunk) {
            return chunk.empty() ? lineHeight : std::max(lineHeight, textManager->measureText(chunk, width).second);
        });
        measuredText = text;
        measuredWidth = width;
        measuredScale = gui->getTextScale();
        measuredManager = textManager;
        return true;
    }

    int getContentHeight() const { return contentHeight; }
    int getLineHeight() const { return lineHeight; }
    const std::vector<Paragraph> &getParagraphs() const { return paragraphs; }

    void draw(const std::shared_ptr<CGui> &gui, const std::shared_ptr<SDL_Rect> &viewport, int offset) const {
        auto paragraph =
            std::lower_bound(paragraphs.begin(), paragraphs.end(), offset,
                             [](const Paragraph &value, int top) { return value.y + value.height <= top; });
        for (; paragraph != paragraphs.end() && paragraph->y < offset + viewport->h; ++paragraph) {
            gui->getTextManager()->drawTextScrolled(paragraph->text, viewport, paragraph->y - offset);
        }
    }

  private:
    std::vector<Paragraph> paragraphs;
    std::string measuredText;
    int measuredWidth = -1;
    double measuredScale = -1;
    std::weak_ptr<CTextManager> measuredManager;
    int contentHeight = 0;
    int lineHeight = 1;
};

inline std::shared_ptr<SDL_Rect> contentRect(const std::shared_ptr<CGui> &gui, const std::shared_ptr<SDL_Rect> &rect,
                                             int contentHeight) {
    auto content = CUtil::rect(rect->x, rect->y, rect->w, rect->h);
    if (contentHeight > rect->h) {
        const int hintHeight = gui->getTextManager()
                                   ->measureText("Scroll: wheel / PgUp / PgDn - 100%", std::max(1, rect->w), "small")
                                   .second;
        content->h = std::max(1, rect->h - hintHeight - UiTheme::scaled(gui, 4));
    }
    return content;
}

inline void drawScrollHint(const std::shared_ptr<CGui> &gui, const std::shared_ptr<SDL_Rect> &rect,
                           const std::shared_ptr<SDL_Rect> &content, int offset, int maximum) {
    if (maximum <= 0 || content->h >= rect->h)
        return;
    const int gap = UiTheme::scaled(gui, 4);
    const int top = content->y + content->h + gap;
    const auto hint = CUtil::rect(rect->x, top, rect->w, std::max(1, rect->y + rect->h - top));
    gui->getTextManager()->drawTextStyled("Scroll: wheel / PgUp / PgDn - " + std::to_string(100LL * offset / maximum) +
                                              "%",
                                          hint, "small", UiTheme::Muted);
}

// Selection details and loot receipts share the same scroll controls and viewport.
class ScrollView {
  public:
    void reset() { offset = 0; }

    int measure(const std::shared_ptr<CGui> &gui, const std::string &text, int width) {
        layout.update(gui, text, width);
        return layout.getContentHeight();
    }

    void render(const std::shared_ptr<CGui> &gui, const std::shared_ptr<SDL_Rect> &rect, const std::string &text) {
        const int height = measure(gui, text, rect->w);
        const auto content = contentRect(gui, rect, height);
        viewport = *content;
        maximum = std::max(0, height - viewport.h);
        offset = std::clamp(offset, 0, maximum);
        layout.draw(gui, content, offset);
        drawScrollHint(gui, rect, content, offset, maximum);
    }

    bool wheel(const std::shared_ptr<SDL_Rect> &origin, int x, int y, int wheelY) {
        const SDL_Point point{x + (origin ? origin->x : 0), y + (origin ? origin->y : 0)};
        if (!SDL_PointInRect(&point, &viewport))
            return false;
        scrollBy(-72LL * wheelY);
        return true;
    }

    bool page(SDL_EventType type, SDL_Keycode key) {
        if (type != SDL_EVENT_KEY_DOWN || (key != SDLK_PAGEUP && key != SDLK_PAGEDOWN))
            return false;
        const int step = std::max(1, viewport.h - 24);
        scrollBy(key == SDLK_PAGEUP ? -step : step);
        return true;
    }

  private:
    void scrollBy(long long delta) { offset = static_cast<int>(std::clamp<long long>(offset + delta, 0, maximum)); }

    Layout layout;
    SDL_Rect viewport{};
    int offset = 0;
    int maximum = 0;
};
} // namespace DetailViewport
