/*
fall-of-nouraajd c++ dark fantasy game
Copyright (C) 2026 Andrzej Lis
SPDX-License-Identifier: GPL-3.0-or-later
*/
#pragma once

#include <algorithm>
#include <ranges>
#include <sstream>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace TextLayout {
inline std::size_t utf8PrefixSize(std::string_view text, std::size_t limit) {
    if (limit >= text.size())
        return text.size();
    while (limit > 0 && (static_cast<unsigned char>(text[limit]) & 0xc0) == 0x80)
        --limit;
    return limit;
}

struct Paragraph {
    std::string text;
    int y;
    int height;

    int bottom() const { return y + height; }
};
using Paragraphs = std::vector<Paragraph>;

// Paragraphs are laid out top to bottom. Rows touching only the edge of the viewport are hidden.
inline auto visibleParagraphs(const Paragraphs &rows, int offset, int height) {
    auto first = std::ranges::upper_bound(rows, offset, {}, &Paragraph::bottom);
    const auto end = static_cast<long long>(offset) + height;
    auto last = std::ranges::lower_bound(first, rows.end(), end, {}, &Paragraph::y);
    return std::ranges::subrange(first, last);
}

inline std::string visibleText(const Paragraphs &rows, int offset, int height) {
    std::string text;
    for (const auto &row : visibleParagraphs(rows, offset, height))
        text += row.text + "\n";
    return text;
}

inline constexpr std::size_t paragraphChunkBytes = 1024;

// Keep each texture below the text manager's byte limit without splitting a UTF-8 character.
inline void forEachChunk(const std::string &text, auto visit) {
    std::istringstream lines(text);
    std::string line;
    while (std::getline(lines, line)) {
        std::size_t offset = 0;
        do {
            const auto remaining = std::string_view(line).substr(offset);
            auto size = utf8PrefixSize(remaining, paragraphChunkBytes);
            if (size == 0)
                size = std::min(paragraphChunkBytes, remaining.size());
            visit(line.substr(offset, size));
            offset += size;
        } while (offset < line.size());
    }
}

inline void appendParagraphs(Paragraphs &paragraphs, const std::string &text, int &y, auto measure) {
    forEachChunk(text, [&](std::string chunk) {
        const int height = measure(chunk);
        paragraphs.push_back({std::move(chunk), y, height});
        y += height;
    });
}
} // namespace TextLayout
