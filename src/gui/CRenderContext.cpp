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
#include "gui/CRenderContext.h"

namespace {
void logRenderError(const char *operation, const char *message, const char *detail = nullptr) {
#if defined(GAME_NATIVE_SDL3_RENDER_CONTEXT)
    SDL_LogError(SDL_LOG_CATEGORY_RENDER, "%s: %s%s%s", operation, message, detail ? ": " : "", detail ? detail : "");
#else
    if (detail) {
        vstd::logger::error(operation, message, detail);
    } else {
        vstd::logger::error(operation, message);
    }
#endif
}

bool clipEnabled(SDL_Renderer *renderer) {
#if SDL_MAJOR_VERSION >= 3
    return SDL_RenderClipEnabled(renderer);
#else
    return SDL_RenderIsClipEnabled(renderer) == SDL_TRUE;
#endif
}

bool getClipRect(SDL_Renderer *renderer, SDL_Rect *rect) {
#if SDL_MAJOR_VERSION >= 3
    return SDL_GetRenderClipRect(renderer, rect);
#else
    SDL_RenderGetClipRect(renderer, rect);
    return true;
#endif
}

bool setClipRect(SDL_Renderer *renderer, const SDL_Rect *rect) {
#if SDL_MAJOR_VERSION >= 3
    return SDL_SetRenderClipRect(renderer, rect);
#else
    return SDL_RenderSetClipRect(renderer, rect) == 0;
#endif
}

#if SDL_MAJOR_VERSION >= 3
SDL_FRect toFloatRect(const SDL_Rect &rect) {
    return {static_cast<float>(rect.x), static_cast<float>(rect.y), static_cast<float>(rect.w),
            static_cast<float>(rect.h)};
}
#endif

class RenderClipGuard {
  public:
    RenderClipGuard(SDL_Renderer *renderer, const SDL_Rect *clip) : renderer(renderer), enabled(clip != nullptr) {
        if (!renderer || !clip) {
            return;
        }
        previousClipEnabled = clipEnabled(renderer);
        if (previousClipEnabled && !getClipRect(renderer, &previousClip)) {
            ready = false;
            logRenderError("CRenderContext", "failed to get render clip", SDL_GetError());
            return;
        }
        const auto normalizedClip = CRenderContext::normalizeTargetRect(*clip);
        ready = setClipRect(renderer, &normalizedClip);
        if (!ready) {
            logRenderError("CRenderContext", "failed to set render clip", SDL_GetError());
        }
    }

    ~RenderClipGuard() {
        if (!renderer || !enabled || !ready) {
            return;
        }
        if (previousClipEnabled) {
            if (!setClipRect(renderer, &previousClip)) {
                logRenderError("CRenderContext", "failed to restore render clip", SDL_GetError());
            }
        } else if (!setClipRect(renderer, nullptr)) {
            logRenderError("CRenderContext", "failed to clear render clip", SDL_GetError());
        }
    }

    bool isReady() const { return ready; }

  private:
    SDL_Renderer *renderer = nullptr;
    bool enabled = false;
    bool ready = true;
    bool previousClipEnabled = false;
    SDL_Rect previousClip = {0, 0, 0, 0};
};
} // namespace

CRenderContext::CRenderContext(SDL_Renderer *renderer) : renderer(renderer) {}

void CRenderContext::setRenderer(SDL_Renderer *renderer) { this->renderer = renderer; }

SDL_Renderer *CRenderContext::getRenderer() const { return renderer; }

bool CRenderContext::copy(SDL_Texture *texture, const SDL_Rect *sourceRect, const SDL_Rect *targetRect,
                          const SDL_Rect *clipRect) {
    SDL_Rect normalizedTarget;
    if (!prepareCopy(texture, targetRect, normalizedTarget, "CRenderContext::copy")) {
        return false;
    }
    RenderClipGuard clipGuard(renderer, clipRect);
    if (!clipGuard.isReady()) {
        ++stats.failedCopies;
        return false;
    }
#if SDL_MAJOR_VERSION >= 3
    const auto target = toFloatRect(normalizedTarget);
    const auto source = sourceRect ? toFloatRect(*sourceRect) : SDL_FRect{};
    return finishCopy(SDL_RenderTexture(renderer, texture, sourceRect ? &source : nullptr, &target),
                      "CRenderContext::copy");
#else
    // Single sanctioned direct SDL_RenderCopy site; all call sites route texture blits through this wrapper.
    return finishCopy(SDL_RenderCopy(renderer, texture, sourceRect, &normalizedTarget) == 0, "CRenderContext::copy");
#endif
}

bool CRenderContext::copy(SDL_Texture *texture, const SDL_Rect *sourceRect, const SDL_Rect &targetRect,
                          const SDL_Rect *clipRect) {
    return copy(texture, sourceRect, &targetRect, clipRect);
}

bool CRenderContext::copyEx(SDL_Texture *texture, const SDL_Rect *sourceRect, const SDL_Rect *targetRect, double angle,
                            const SDL_Point *center, RenderFlip flip, const SDL_Rect *clipRect) {
    SDL_Rect normalizedTarget;
    if (!prepareCopy(texture, targetRect, normalizedTarget, "CRenderContext::copyEx")) {
        return false;
    }
    RenderClipGuard clipGuard(renderer, clipRect);
    if (!clipGuard.isReady()) {
        ++stats.failedCopies;
        return false;
    }
#if SDL_MAJOR_VERSION >= 3
    const auto target = toFloatRect(normalizedTarget);
    const auto source = sourceRect ? toFloatRect(*sourceRect) : SDL_FRect{};
    const auto pivot = center ? SDL_FPoint{static_cast<float>(center->x), static_cast<float>(center->y)} : SDL_FPoint{};
    return finishCopy(SDL_RenderTextureRotated(renderer, texture, sourceRect ? &source : nullptr, &target, angle,
                                                center ? &pivot : nullptr, flip),
                      "CRenderContext::copyEx");
#else
    // Single sanctioned direct SDL_RenderCopyEx site; all rotated/flipped blits route through this wrapper.
    return finishCopy(SDL_RenderCopyEx(renderer, texture, sourceRect, &normalizedTarget, angle, center, flip) == 0,
                      "CRenderContext::copyEx");
#endif
}

bool CRenderContext::copyEx(SDL_Texture *texture, const SDL_Rect *sourceRect, const SDL_Rect &targetRect, double angle,
                            const SDL_Point *center, RenderFlip flip, const SDL_Rect *clipRect) {
    return copyEx(texture, sourceRect, &targetRect, angle, center, flip, clipRect);
}

const CRenderContext::RenderStats &CRenderContext::getStats() const { return stats; }

void CRenderContext::resetStats() { stats = {}; }

SDL_Rect CRenderContext::normalizeTargetRect(const SDL_Rect &rect) {
    SDL_Rect normalized = rect;
    if (normalized.w < 0) {
        normalized.x += normalized.w;
        normalized.w = -normalized.w;
    }
    if (normalized.h < 0) {
        normalized.y += normalized.h;
        normalized.h = -normalized.h;
    }
    return normalized;
}

bool CRenderContext::prepareCopy(SDL_Texture *texture, const SDL_Rect *targetRect, SDL_Rect &normalizedTarget,
                                 const char *operation) {
    ++stats.attemptedCopies;
    if (!renderer) {
        ++stats.skippedCopies;
        logRenderError(operation, "missing renderer");
        return false;
    }
    if (!texture) {
        ++stats.skippedCopies;
        logRenderError(operation, "missing texture");
        return false;
    }
    if (!targetRect) {
        ++stats.skippedCopies;
        logRenderError(operation, "missing target rect");
        return false;
    }
    normalizedTarget = normalizeTargetRect(*targetRect);
    if (normalizedTarget.w <= 0 || normalizedTarget.h <= 0) {
        ++stats.skippedCopies;
#if defined(GAME_NATIVE_SDL3_RENDER_CONTEXT)
        SDL_LogWarn(SDL_LOG_CATEGORY_RENDER, "%s: empty target rect %d %d %d %d", operation, normalizedTarget.x,
                    normalizedTarget.y, normalizedTarget.w, normalizedTarget.h);
#else
        vstd::logger::warning(operation, "empty target rect", normalizedTarget.x, normalizedTarget.y,
                              normalizedTarget.w, normalizedTarget.h);
#endif
        return false;
    }
    return true;
}

bool CRenderContext::finishCopy(bool success, const char *operation) {
    if (!success) {
        ++stats.failedCopies;
        logRenderError(operation, "failed", SDL_GetError());
        return false;
    }
    ++stats.successfulCopies;
    return true;
}
