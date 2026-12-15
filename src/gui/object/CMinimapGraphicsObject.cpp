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
#include "CMinimapGraphicsObject.h"
#include "gui/CSdlDraw.h"
#include "gui/CGuiTasks.h"
#include "core/CMap.h"
#include "core/CUtil.h"
#include "gui/CGui.h"
#include "gui/CSdlResources.h"
#include "gui/CSdlSurface.h"
#include "gui/CSdlTexture.h"
#include "gui/CLayout.h"
#include "gui/CTextManager.h"
#include "gui/CUiTheme.h"
#include "gui/object/CWidget.h"
#include "gui/object/CMapGraphicsObject.h"
#include "gui/panel/CGamePanel.h"
#include "core/CController.h"
#include "handler/CGuiHandler.h"
#include "handler/CTooltipHandler.h"
#include "object/CCreature.h"
#include "object/CPlayer.h"
#include "object/CTile.h"

#include <algorithm>
#include <cstddef>
#include <cmath>
#include <functional>
#include <limits>
#include <map>
#include <optional>
#include <span>
#include <string>
#include <tuple>
#include <vector>

namespace {
constexpr SDL_Color MINIMAP_BACKGROUND{7, 9, 10, 255};
constexpr SDL_Color MINIMAP_DEFAULT{39, 44, 41, 255};
constexpr SDL_Color MINIMAP_UNKNOWN{62, 63, 58, 255};
constexpr SDL_Color MINIMAP_GRASS{45, 111, 55, 255};
constexpr SDL_Color MINIMAP_GROUND{86, 72, 48, 255};
constexpr SDL_Color MINIMAP_ROAD{118, 103, 72, 255};
constexpr SDL_Color MINIMAP_CITY_STREET{163, 138, 97, 255};
constexpr SDL_Color MINIMAP_CITY_WALL{51, 56, 62, 255};
constexpr SDL_Color MINIMAP_WATER{29, 86, 148, 255};
constexpr SDL_Color MINIMAP_MOUNTAIN{83, 86, 91, 255};
constexpr SDL_Color MINIMAP_LAVA{190, 62, 38, 255};
constexpr SDL_Color MINIMAP_BEACH{176, 163, 108, 255};
constexpr SDL_Color MINIMAP_DESERT{177, 137, 64, 255};
constexpr SDL_Color MINIMAP_SNOW{188, 204, 209, 255};
constexpr SDL_Color MINIMAP_SWAMP{45, 84, 65, 255};
constexpr SDL_Color MINIMAP_WASTELAND{96, 79, 67, 255};
constexpr SDL_Color MINIMAP_PLAYER{255, 255, 0, 255};
constexpr SDL_Color MINIMAP_CREATURE{255, 0, 0, 255};
constexpr SDL_Color MINIMAP_OBJECT{255, 170, 0, 255};
constexpr SDL_Color MINIMAP_VIEWPORT{255, 255, 255, 255};
constexpr char landmarkAction[] = "Browse landmarks";
constexpr long long MAX_MINIMAP_DEFAULT_CELLS = 100'000;
// Maximum width/height (in map cells) the minimap will honour for a single level. Map metadata
// (xBound/yBound) and sparse object/tile coordinates are attacker-controllable and may be extreme or
// overflow-prone, so any level extent beyond this is rejected (fail closed -> bounded placeholder)
// before it can drive iteration, scaling, or pixel/texture dimension math. Matches the established
// MAX_TMX_LAYER_CELLS guard convention in CLoader.cpp.
constexpr long long MAX_MINIMAP_LEVEL_EXTENT = 100'000;

struct LevelBounds {
    int minX = 0;
    int minY = 0;
    int maxX = 0;
    int maxY = 0;
};

struct MinimapScale {
    std::shared_ptr<SDL_Rect> rect;
    LevelBounds bounds;
    double scaleX = 1.0;
    double scaleY = 1.0;
};

bool z_matches(Coords coords, int z) { return coords.z == z; }

SDL_Color tile_color(const std::string &tileType) {
    if (tileType == "GrassTile" || tileType == "grass") {
        return MINIMAP_GRASS;
    }
    if (tileType == "GroundTile" || tileType == "ground") {
        return MINIMAP_GROUND;
    }
    if (tileType == "RoadTile" || tileType == "road") {
        return MINIMAP_ROAD;
    }
    if (tileType == "cityStreetTile" || tileType == "cityStreet") {
        return MINIMAP_CITY_STREET;
    }
    if (tileType == "cityWallTile" || tileType == "cityWall") {
        return MINIMAP_CITY_WALL;
    }
    if (tileType == "WaterTile" || tileType == "water") {
        return MINIMAP_WATER;
    }
    if (tileType == "MountainTile" || tileType == "mountain") {
        return MINIMAP_MOUNTAIN;
    }
    if (tileType == "LavaTile" || tileType == "lava") {
        return MINIMAP_LAVA;
    }
    if (tileType == "BeachTile" || tileType == "beach") {
        return MINIMAP_BEACH;
    }
    if (tileType == "DesertTile" || tileType == "desert") {
        return MINIMAP_DESERT;
    }
    if (tileType == "SnowTile" || tileType == "snow") {
        return MINIMAP_SNOW;
    }
    if (tileType == "SwampTile" || tileType == "swamp") {
        return MINIMAP_SWAMP;
    }
    if (tileType == "WastelandTile" || tileType == "wasteland") {
        return MINIMAP_WASTELAND;
    }
    if (tileType.empty()) {
        return MINIMAP_DEFAULT;
    }
    return MINIMAP_UNKNOWN;
}

std::string tile_type(const std::shared_ptr<CTile> &tile) {
    const auto &tileType = tile->getTileType();
    return tileType.empty() ? tile->getTypeId() : tileType;
}

void include_coords(LevelBounds &bounds, bool &hasBounds, Coords coords) {
    if (!hasBounds) {
        bounds.minX = coords.x;
        bounds.maxX = coords.x;
        bounds.minY = coords.y;
        bounds.maxY = coords.y;
        hasBounds = true;
        return;
    }
    bounds.minX = std::min(bounds.minX, coords.x);
    bounds.maxX = std::max(bounds.maxX, coords.x);
    bounds.minY = std::min(bounds.minY, coords.y);
    bounds.maxY = std::max(bounds.maxY, coords.y);
}

// Rejects level extents whose width/height overflow or exceed MAX_MINIMAP_LEVEL_EXTENT. All arithmetic
// is performed in long long so attacker-extreme int bounds (e.g. INT_MAX maxX with a negative minX)
// cannot trigger signed-overflow UB before the bound check runs.
bool bounds_within_limits(const LevelBounds &bounds) {
    if (bounds.maxX < bounds.minX || bounds.maxY < bounds.minY) {
        return false;
    }
    const long long width = static_cast<long long>(bounds.maxX) - bounds.minX + 1;
    const long long height = static_cast<long long>(bounds.maxY) - bounds.minY + 1;
    return width > 0 && height > 0 && width <= MAX_MINIMAP_LEVEL_EXTENT && height <= MAX_MINIMAP_LEVEL_EXTENT;
}

struct TerrainBounds {
    std::optional<LevelBounds> bounds;
    bool fromMetadata = false;
};

TerrainBounds get_terrain_bounds(const std::shared_ptr<CMap> &map, int z) {
    const auto xBounds = map->getXBounds();
    const auto yBounds = map->getYBounds();
    if (vstd::ctn(xBounds, z) && vstd::ctn(yBounds, z)) {
        return {LevelBounds{0, 0, xBounds.at(z), yBounds.at(z)}, true};
    }

    LevelBounds bounds;
    bool hasBounds = false;
    map->forTiles([&](std::shared_ptr<CTile> tile) {
        if (tile && z_matches(tile->getCoords(), z)) {
            include_coords(bounds, hasBounds, tile->getCoords());
        }
    });
    return {hasBounds ? std::optional<LevelBounds>(bounds) : std::nullopt, false};
}

std::optional<LevelBounds> get_level_bounds(const TerrainBounds &terrain, Coords player,
                                            std::span<const std::weak_ptr<CMapObject>> objects) {
    auto bounds = terrain.bounds.value_or(LevelBounds{});
    bool hasBounds = terrain.bounds.has_value();
    if (!terrain.fromMetadata) {
        include_coords(bounds, hasBounds, player);
        for (const auto &entry : objects) {
            const auto object = entry.lock();
            if (object && z_matches(object->getCoords(), player.z)) {
                include_coords(bounds, hasBounds, object->getCoords());
            }
        }
    }
    // Keep metadata authoritative and reject extreme sparse terrain before scaling or rasterization.
    if (!hasBounds || !bounds_within_limits(bounds)) {
        return std::nullopt;
    }
    return bounds;
}

MinimapScale make_scale(std::shared_ptr<SDL_Rect> rect, LevelBounds bounds) {
    // Compute extents in long long to avoid signed-overflow UB, then clamp to MAX_MINIMAP_LEVEL_EXTENT.
    // get_level_bounds already rejects out-of-range extents, so this is defence in depth for direct callers.
    const long long rawWidth = static_cast<long long>(bounds.maxX) - bounds.minX + 1;
    const long long rawHeight = static_cast<long long>(bounds.maxY) - bounds.minY + 1;
    const int levelWidth = static_cast<int>(std::clamp<long long>(rawWidth, 1, MAX_MINIMAP_LEVEL_EXTENT));
    const int levelHeight = static_cast<int>(std::clamp<long long>(rawHeight, 1, MAX_MINIMAP_LEVEL_EXTENT));
    const double scale =
        std::min(rect->w / static_cast<double>(levelWidth), rect->h / static_cast<double>(levelHeight));
    const int drawW = std::max(1, static_cast<int>(std::floor(levelWidth * scale)));
    const int drawH = std::max(1, static_cast<int>(std::floor(levelHeight * scale)));
    auto drawRect = CUtil::rect(rect->x + (rect->w - drawW) / 2, rect->y + (rect->h - drawH) / 2, drawW, drawH);
    return MinimapScale{drawRect, bounds, scale, scale};
}

int cell_left(const MinimapScale &scale, int x) {
    return scale.rect->x + static_cast<int>(std::floor((x - scale.bounds.minX) * scale.scaleX));
}

int cell_top(const MinimapScale &scale, int y) {
    return scale.rect->y + static_cast<int>(std::floor((y - scale.bounds.minY) * scale.scaleY));
}

int cell_right(const MinimapScale &scale, int x) {
    return scale.rect->x + static_cast<int>(std::ceil((x - scale.bounds.minX + 1) * scale.scaleX));
}

int cell_bottom(const MinimapScale &scale, int y) {
    return scale.rect->y + static_cast<int>(std::ceil((y - scale.bounds.minY + 1) * scale.scaleY));
}

std::shared_ptr<SDL_Rect> cell_rect(const MinimapScale &scale, Coords coords) {
    const int x = std::clamp(cell_left(scale, coords.x), scale.rect->x, scale.rect->x + scale.rect->w - 1);
    const int y = std::clamp(cell_top(scale, coords.y), scale.rect->y, scale.rect->y + scale.rect->h - 1);
    const int right = std::clamp(cell_right(scale, coords.x), x + 1, scale.rect->x + scale.rect->w);
    const int bottom = std::clamp(cell_bottom(scale, coords.y), y + 1, scale.rect->y + scale.rect->h);
    return CUtil::rect(x, y, right - x, bottom - y);
}

void fill_rect(SDL_Renderer *renderer, const std::shared_ptr<SDL_Rect> &rect, SDL_Color color) {
    CUtil::setRenderDrawColor(renderer, color);
    SDL_SAFE(fn::sdl::fillRect(renderer, rect.get()));
}

void fill_rect(SDL_Surface *surface, const std::shared_ptr<SDL_Rect> &rect, SDL_Color color) {
    SDL_SAFE(fn::sdl::fillSurface(surface, rect.get(), color));
}

template <typename T> void draw_cell(T *target, const MinimapScale &scale, Coords coords, SDL_Color color) {
    fill_rect(target, cell_rect(scale, coords), color);
}

template <typename T> void draw_default_terrain(T *target, const MinimapScale &scale, SDL_Color color) {
    const long long width = static_cast<long long>(scale.bounds.maxX) - scale.bounds.minX + 1;
    const long long height = static_cast<long long>(scale.bounds.maxY) - scale.bounds.minY + 1;
    if (width <= 0 || height <= 0 || width > MAX_MINIMAP_DEFAULT_CELLS / std::max(1LL, height)) {
        fill_rect(target, scale.rect, MINIMAP_BACKGROUND);
        return;
    }
    for (int y = scale.bounds.minY; y <= scale.bounds.maxY; ++y) {
        for (int x = scale.bounds.minX; x <= scale.bounds.maxX; ++x) {
            draw_cell(target, scale, Coords(x, y, 0), color);
        }
    }
}

std::string default_tile_type(const std::shared_ptr<CMap> &map, int z) {
    const auto defaultTiles = map->getDefaultTiles();
    if (vstd::ctn(defaultTiles, z)) {
        return defaultTiles.at(z);
    }
    return "";
}

SDL_Color default_tile_color(const std::shared_ptr<CMap> &map, int z) { return tile_color(default_tile_type(map, z)); }

template <typename T>
void draw_terrain(T *target, const std::shared_ptr<CMap> &map, int z, const MinimapScale &scale,
                  const std::optional<CMapViewArea> &area) {
    draw_default_terrain(target, scale, default_tile_color(map, z));
    if (area) {
        for (const auto &tile : map->getPlacedTilesInViewArea(*area))
            draw_cell(target, scale, tile->getCoords(), tile_color(tile_type(tile)));
        return;
    }
    for (const auto &tile : map->getTiles()) {
        if (!tile || !z_matches(tile->getCoords(), z)) {
            continue;
        }
        draw_cell(target, scale, tile->getCoords(), tile_color(tile_type(tile)));
    }
}

std::tuple<std::uint64_t, int, int, int, int, int, int, int>
terrain_signature(const std::shared_ptr<CMap> &map, int z, const LevelBounds &bounds, int width, int height) {
    return {map->getTerrainRevision(z), z, bounds.minX, bounds.minY, bounds.maxX, bounds.maxY, width, height};
}

fn::sdl::TexturePtr build_terrain_texture(SDL_Renderer *renderer, const std::shared_ptr<CMap> &map, int z,
                                          const std::shared_ptr<SDL_Rect> &rect, LevelBounds bounds,
                                          const std::optional<CMapViewArea> &area) {
    if (rect->w <= 0 || rect->h <= 0) {
        return nullptr;
    }
    auto surface = fn::sdl::createRgbaSurface(rect->w, rect->h);
    if (!surface) {
        return nullptr;
    }

    auto localRect = CUtil::rect(0, 0, rect->w, rect->h);
    fill_rect(surface.get(), localRect, MINIMAP_BACKGROUND);
    draw_terrain(surface.get(), map, z, make_scale(localRect, bounds), area);

    auto texture = fn::sdl::createSpriteTexture(renderer, surface.get());
    if (texture) {
        SDL_SAFE(SDL_SetTextureBlendMode(texture.get(), SDL_BLENDMODE_NONE));
    }
    return texture;
}

bool in_bounds(const LevelBounds &bounds, Coords coords) {
    return coords.x >= bounds.minX && coords.x <= bounds.maxX && coords.y >= bounds.minY && coords.y <= bounds.maxY;
}

std::shared_ptr<SDL_Rect> marker_rect(const MinimapScale &scale, Coords coords, int size) {
    const auto terrainCell = cell_rect(scale, coords);
    const int markerWidth = std::min(size, scale.rect->w);
    const int markerHeight = std::min(size, scale.rect->h);
    const int centerX = terrainCell->x + terrainCell->w / 2;
    const int centerY = terrainCell->y + terrainCell->h / 2;
    auto marker = CUtil::centeredRect(centerX, centerY, markerWidth, markerHeight);
    marker->x = std::clamp(marker->x, scale.rect->x, scale.rect->x + scale.rect->w - marker->w);
    marker->y = std::clamp(marker->y, scale.rect->y, scale.rect->y + scale.rect->h - marker->h);
    return marker;
}

void draw_marker(SDL_Renderer *renderer, const MinimapScale &scale, Coords coords, int size, SDL_Color color) {
    if (in_bounds(scale.bounds, coords)) {
        fill_rect(renderer, marker_rect(scale, coords, size), color);
    }
}

void draw_viewport(SDL_Renderer *renderer, const std::shared_ptr<CGui> &gui, const MinimapScale &scale, Coords player) {
    const int tileCountX = gui->getTileCountX();
    const int tileCountY = gui->getTileCountY();
    const int minX = std::max(scale.bounds.minX, player.x - tileCountX / 2);
    const int minY = std::max(scale.bounds.minY, player.y - tileCountY / 2);
    const int maxX = std::min(scale.bounds.maxX, player.x - tileCountX / 2 + tileCountX - 1);
    const int maxY = std::min(scale.bounds.maxY, player.y - tileCountY / 2 + tileCountY - 1);
    if (minX > maxX || minY > maxY) {
        return;
    }

    const int x = std::clamp(cell_left(scale, minX), scale.rect->x, scale.rect->x + scale.rect->w - 1);
    const int y = std::clamp(cell_top(scale, minY), scale.rect->y, scale.rect->y + scale.rect->h - 1);
    const int right = std::clamp(cell_right(scale, maxX), x + 1, scale.rect->x + scale.rect->w);
    const int bottom = std::clamp(cell_bottom(scale, maxY), y + 1, scale.rect->y + scale.rect->h);
    auto viewport = CUtil::rect(x, y, right - x, bottom - y);

    CUtil::setRenderDrawColor(renderer, MINIMAP_VIEWPORT);
    SDL_SAFE(fn::sdl::drawRect(renderer, viewport.get()));
}
} // namespace

struct CMinimapGraphicsObject::ViewCache {
    std::weak_ptr<CMap> map;
    std::vector<std::weak_ptr<CMapObject>> objects;
    std::uint64_t objectRevision = 0;
    std::uint64_t boundsTerrainRevision = 0;
    int level = 0;
    TerrainBounds terrainBounds;
    bool boundsInitialized = false;
};

CMinimapGraphicsObject::CMinimapGraphicsObject() : viewCache(std::make_unique<ViewCache>()) {}

CMinimapGraphicsObject::~CMinimapGraphicsObject() = default;

void CMinimapGraphicsObject::renderObject(std::shared_ptr<CGui> gui, std::shared_ptr<SDL_Rect> rect, int) {
    auto game = gui->getGame();
    if (!game) {
        return;
    }
    auto map = game->getMap();
    if (!map) {
        return;
    }
    auto player = map->getPlayer();
    if (!player) {
        return;
    }

    auto renderer = gui->getRenderer();
    const bool hud = !expanded && getParent() == gui && getTypeId() == "minimapGraphics";
    if (hud) {
        const int size = static_cast<int>(220 * std::max(1.0, gui->getHeight() / 1080.0));
        getLayout()->setRuntimeRect(gui->getWidth() - size, gui->getHeight() - size, size, size);
        rect = getLayout()->getRect(ptr<CGameGraphicsObject>());
        UiTheme::chart(gui, *rect);
        UiTheme::stroke(renderer, *rect, gui->isHighContrast() ? UiTheme::Ivory : UiTheme::Ink);
        rect = UiTheme::inset(rect, size / 25);
    }
    const Coords playerCoords = player->getCoords();
    const auto area = map->getViewAreaAt(playerCoords);
    if (expanded) {
        const int gap = UiTheme::scaled(gui, 12);
        if (auto panel = vstd::cast<CGamePanel>(getParent())) {
            const auto shell = panel->getLayout()->getRect(panel);
            const int top = panel->getShellHeaderHeight(gui) + gap;
            getLayout()->setRuntimeRect(gap * 2, top, std::max(1, shell->w - gap * 4),
                                        std::max(1, shell->h - top - gap * 2));
            rect = getLayout()->getRect(ptr<CGameGraphicsObject>());
        }
        const auto text = gui->getTextManager();
        const auto legend =
            "+ You   · Creatures   □ Objects   |   " +
            (area && !area->label.empty() ? area->label : "Elevation " + std::to_string(playerCoords.z));
        const auto [legendWidth, legendHeight] = text->measureText(legend, rect->w);
        const auto [labelWidth, labelHeight] = text->measureText(landmarkAction, 0);
        const int buttonWidth = std::min(rect->w, labelWidth + gap * 6);
        const int buttonHeight = labelHeight + gap * 2;
        const bool stacked = legendWidth + gap + buttonWidth > rect->w;
        const int footer = stacked ? legendHeight + gap + buttonHeight : std::max(legendHeight, buttonHeight);
        const int right = rect->w - buttonWidth;
        if (auto button = findChild("CButton"))
            button->getLayout()->setRuntimeRect(stacked ? right / 2 : right, rect->h - buttonHeight, buttonWidth,
                                                buttonHeight);
        text->drawTextStyled(legend,
                             CUtil::rect(rect->x, rect->y + rect->h - footer,
                                         stacked ? rect->w : rect->w - buttonWidth - gap,
                                         stacked ? legendHeight : footer),
                             "body", UiTheme::Text, true);
        rect = CUtil::rect(rect->x, rect->y, rect->w, std::max(1, rect->h - footer - gap));
    }
    auto &cache = *viewCache;
    const auto objectRevision = map->getNavigationRevision();
    const auto terrainRevision = map->getTerrainRevision(playerCoords.z);
    const bool levelChanged = cache.map.lock() != map || cache.level != playerCoords.z;
    if (levelChanged || cache.objectRevision != objectRevision) {
        cache.objects.clear();
        for (const auto &object : map->getObjects()) {
            if (object)
                cache.objects.emplace_back(object);
        }
        ++objectSnapshotBuildCount;
        cache.map = map;
        cache.level = playerCoords.z;
        cache.objectRevision = objectRevision;
        if (levelChanged)
            cache.boundsInitialized = false;
    }
    if (!area && (!cache.boundsInitialized || cache.boundsTerrainRevision != terrainRevision)) {
        cache.terrainBounds = get_terrain_bounds(map, playerCoords.z);
        cache.boundsTerrainRevision = terrainRevision;
        cache.boundsInitialized = true;
    }
    const auto maybeBounds = area ? std::optional(LevelBounds{area->minX, area->minY, area->maxX, area->maxY})
                                  : get_level_bounds(cache.terrainBounds, playerCoords, cache.objects);
    if (!maybeBounds || (area && !bounds_within_limits(*maybeBounds))) {
        fill_rect(renderer, rect, MINIMAP_BACKGROUND);
        return;
    }
    const auto scale = make_scale(rect, *maybeBounds);
    const auto signature = terrain_signature(map, playerCoords.z, *maybeBounds, rect->w, rect->h);
    if (!terrainTexture || terrainTexture.get_deleter().owner.lock() != gui || terrainMap.lock() != map ||
        terrainSignature != signature) {
        auto texture = build_terrain_texture(renderer, map, playerCoords.z, rect, *maybeBounds, area);
        terrainTexture = fn::sdl::GuiTexturePtr(texture.release(), fn::sdl::GuiTextureDeleter{gui});
        ++terrainTextureBuildCount;
        terrainMap = map;
        terrainSignature = signature;
    }
    if (terrainTexture && (expanded || hud)) {
        // Only copy the map itself, leaving the parchment visible in the letterbox margins.
        const SDL_Rect source{scale.rect->x - rect->x, scale.rect->y - rect->y, scale.rect->w, scale.rect->h};
        gui->getRenderContext().copy(terrainTexture.get(), &source, scale.rect.get());
    } else if (terrainTexture) {
        gui->getRenderContext().copy(terrainTexture.get(), nullptr, rect.get());
    } else {
        fill_rect(renderer, expanded || hud ? scale.rect : rect, MINIMAP_BACKGROUND);
        draw_terrain(renderer, map, playerCoords.z, scale, area);
    }

    for (const auto &entry : cache.objects) {
        const auto object = entry.lock();
        if (!object || object == player || !z_matches(object->getCoords(), playerCoords.z) ||
            (area && !area->contains(object->getCoords()))) {
            continue;
        }
        if (vstd::cast<CCreature>(object)) {
            draw_marker(renderer, scale, object->getCoords(), 3, MINIMAP_CREATURE);
        } else {
            if (in_bounds(scale.bounds, object->getCoords()))
                UiTheme::stroke(renderer, *marker_rect(scale, object->getCoords(), 5), MINIMAP_OBJECT);
        }
    }

    if (in_bounds(scale.bounds, playerCoords)) {
        const auto marker = marker_rect(scale, playerCoords, 11);
        fill_rect(renderer, CUtil::rect(marker->x + marker->w / 2, marker->y, 1, marker->h), MINIMAP_PLAYER);
        fill_rect(renderer, CUtil::rect(marker->x, marker->y + marker->h / 2, marker->w, 1), MINIMAP_PLAYER);
    }
    draw_viewport(renderer, gui, scale, playerCoords);
    if (expanded || hud) {
        const auto &mapRect = *scale.rect;
        UiTheme::stroke(renderer, {mapRect.x - 1, mapRect.y - 1, mapRect.w + 2, mapRect.h + 2}, UiTheme::Ink);
        UiTheme::stroke(renderer, {mapRect.x - 3, mapRect.y - 3, mapRect.w + 6, mapRect.h + 6},
                        gui->isHighContrast() ? UiTheme::Ivory : UiTheme::Border);
    } else {
        UiTheme::stroke(renderer, *rect, UiTheme::Accent);
    }
}

bool CMinimapGraphicsObject::mouseEvent(std::shared_ptr<CGui> gui, SDL_EventType type, int button, int, int) {
    if (!expanded && button == SDL_BUTTON_LEFT) {
        if (type == SDL_EVENT_MOUSE_BUTTON_DOWN)
            expandPressed = true;
        else if (type == SDL_EVENT_MOUSE_BUTTON_UP && expandPressed) {
            expandPressed = false;
            expandMap(gui);
        }
    }
    // Consume in-bounds pointer button events. CGameGraphicsObject::event() only calls this hook for a
    // visible minimap when the click is inside its rectangle (or it is modal), so returning true stops the
    // event from falling through to lower-priority siblings such as the map layer. Left/right (and any other)
    // button presses delivered inside the minimap are therefore swallowed and never move/interact with the
    // world.
    return true;
}

void CMinimapGraphicsObject::expandMap(std::shared_ptr<CGui> gui) {
    if (!gui || !gui->getGame() || !gui->getGame()->getMap())
        return;
    auto panel = gui->getGame()->createObject<CGamePanel>();
    panel->setTitle("Map & landmarks");
    auto shell = std::make_shared<CCenteredLayout>();
    shell->setW("94%");
    shell->setH("94%");
    panel->setLayout(shell);
    auto mapView = gui->getGame()->createObject<CMinimapGraphicsObject>();
    mapView->expanded = true;
    auto layout = std::make_shared<CLayout>();
    layout->setX("3%");
    layout->setY("16%");
    layout->setW("94%");
    layout->setH("81%");
    mapView->setLayout(layout);
    auto button = gui->getGame()->createObject<CButton>();
    button->setText(landmarkAction);
    button->setClick("browseLandmarks");
    auto action = std::make_shared<CLayout>();
    action->setX("55%");
    action->setW("43%");
    action->setH("56");
    action->setVertical("DOWN");
    button->setLayout(action);
    mapView->addChild(button);
    panel->addChild(mapView);
    gui->pushChild(panel);
}

bool CMinimapGraphicsObject::keyboardEvent(std::shared_ptr<CGui> gui, SDL_EventType type, SDL_Keycode key) {
    if (type == SDL_EVENT_KEY_DOWN && key == SDLK_M && !expanded) {
        expandMap(gui);
        return true;
    }
    return false;
}

void CMinimapGraphicsObject::browseLandmarks(std::shared_ptr<CGui> gui) {
    gui_async::spawn(this->ptr<CMinimapGraphicsObject>(), browseLandmarksAsync(std::move(gui)));
}

vstd::task<void> CMinimapGraphicsObject::browseLandmarksAsync(std::shared_ptr<CGui> gui) {
    return [](std::shared_ptr<CMinimapGraphicsObject> self, std::shared_ptr<CGui> gui) -> vstd::task<void> {
        auto map = gui->getGame()->getMap();
        auto player = map ? map->getPlayer() : nullptr;
        if (!player)
            co_return;
        auto entries = json::array();
        const auto area = map->getViewAreaAt(player->getCoords());
        std::vector<std::shared_ptr<CMapObject>> landmarks;
        for (const auto &object : map->getObjects()) {
            if (!object || object == player || object->getCoords().z != player->getCoords().z ||
                object->getLabel().empty() || (area && !area->contains(object->getCoords())))
                continue;
            auto coords = object->getCoords();
            auto id = std::to_string(landmarks.size());
            entries[entries.size()] = {{"id", id},
                                       {"label", object->getLabel()},
                                       {"detail", CTooltipHandler::buildTooltip(object) + "\nDestination: " +
                                                      std::to_string(coords.x) + ", " + std::to_string(coords.y)}};
            landmarks.push_back(object);
        }
        auto selected = co_await gui->getGame()->getGuiHandler()->showChoiceAsync("Known landmarks", entries.dump(),
                                                                                  "Travel to landmark", "Back");
        if (selected.empty() || gui->getGame()->getMap() != map)
            co_return;
        auto index = std::stoul(selected);
        if (index >= landmarks.size())
            co_return;
        if (area && (!area->contains(player->getCoords()) || !area->contains(landmarks[index]->getCoords())))
            co_return;
        auto controller = vstd::cast<CPlayerController>(player->getController());
        if (!controller)
            co_return;
        if (auto panel = vstd::cast<CGamePanel>(self->getParent()))
            panel->close();
        if (auto world = vstd::cast<CMapGraphicsObject>(gui->findChild("CMapGraphicsObject")))
            world->startTravel(gui, landmarks[index]->getCoords());
    }(this->ptr<CMinimapGraphicsObject>(), std::move(gui));
}

bool CMinimapGraphicsObject::mouseMotionEvent(std::shared_ptr<CGui>, SDL_EventType, int, int, int, int) {
    // Consume in-bounds motion the same way as button events so hovering/dragging over the minimap does not
    // reach the map underneath. Wheel events are deliberately NOT overridden: the base no-op leaves them
    // unconsumed so map zoom keeps working when the cursor is over the minimap.
    return true;
}
