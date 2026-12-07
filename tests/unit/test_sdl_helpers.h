#pragma once

#include "gui/CSdlDraw.h"
#include "gui/CSdlReadback.h"
#include "gui/CSdlTextureSize.h"

#include <algorithm>
#include <cstring>

inline bool isSoftwareRenderer(SDL_Renderer *renderer) {
    const auto *name = renderer ? SDL_GetRendererName(renderer) : nullptr;
    return name && SDL_strcmp(name, "software") == 0;
}

inline bool readTestPixels(SDL_Renderer *renderer, const SDL_Rect *region, SDL_PixelFormat format, void *pixels,
                           int pitch) {
    if (!renderer || !region || !pixels || region->w <= 0 || region->h <= 0 || pitch <= 0)
        return false;
    SDL_Rect viewport{};
    float scaleX = 0, scaleY = 0;
    if (!SDL_GetRenderViewport(renderer, &viewport) || !SDL_GetRenderScale(renderer, &scaleX, &scaleY) ||
        scaleX != 1.0f || scaleY != 1.0f)
        return false;
    SDL_Rect intersection{};
    if (!fn::sdl::intersectRects(viewport, *region, intersection))
        return true;
    fn::sdl::SurfacePtr captured(SDL_RenderReadPixels(renderer, &intersection));
    if (!captured)
        return false;
    fn::sdl::SurfacePtr converted(SDL_ConvertSurface(captured.get(), format));
    const auto *details = SDL_GetPixelFormatDetails(format);
    if (!converted || !details || converted->w != intersection.w || converted->h != intersection.h ||
        !converted->pixels || details->bytes_per_pixel == 0)
        return false;
    const auto bytesPerPixel = details->bytes_per_pixel;
    const auto rowBytes = static_cast<std::size_t>(intersection.w) * bytesPerPixel;
    if (converted->pitch <= 0 || static_cast<std::size_t>(converted->pitch) < rowBytes ||
        static_cast<std::size_t>(pitch) < static_cast<std::size_t>(region->w) * bytesPerPixel)
        return false;
    auto *destination = static_cast<unsigned char *>(pixels) +
                        static_cast<std::size_t>(intersection.y - region->y) * pitch +
                        static_cast<std::size_t>(intersection.x - region->x) * bytesPerPixel;
    const auto *source = static_cast<const unsigned char *>(converted->pixels);
    for (int row = 0; row < intersection.h; ++row)
        std::memcpy(destination + static_cast<std::size_t>(row) * pitch,
                    source + static_cast<std::size_t>(row) * converted->pitch, rowBytes);
    return true;
}
