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

#include "core/CAsync.h"
#include "test_sdl_helpers.h"
#include "core/CController.h"
#include "core/CGame.h"
#include "core/CGameContext.h"
#include "core/CMap.h"
#include "core/CNavigation.h"
#include "core/CStats.h"
#include "core/CTypeRegistration.h"
#include "core/CTypes.h"
#include "core/CUtil.h"
#include "gui/CAnimation.h"
#include "gui/CGui.h"
#include "gui/CDetailViewport.h"
#include "gui/CLayout.h"
#include "gui/CMovementAnimation.h"
#include "gui/CRenderContext.h"
#include "gui/CSdlDraw.h"
#include "gui/CSdlResources.h"
#include "gui/CTextManager.h"
#include "gui/CTextParagraphs.h"
#include "gui/CTextScroll.h"
#include "gui/CTextureCache.h"
#include "gui/panel/CCombatFeedback.h"
#include "gui/panel/CGameCampaignBrowserPanel.h"
#include "gui/panel/CGameCharacterPanel.h"
#include "gui/panel/CGameLootPanel.h"
#include "gui/panel/CGameQuestPanel.h"
#include "gui/panel/CGameTextPanel.h"
#include "gui/object/CMapGraphicsObject.h"
#include "gui/object/CMinimapGraphicsObject.h"
#include "gui/panel/CListView.h"
#include "gui/object/CGameGraphicsObject.h"
#include "gui/object/CWidget.h"
#include "handler/CObjectHandler.h"
#include "object/CInteraction.h"
#include "object/CPlayer.h"
#include "object/CTile.h"
#include "test_harness.h"

#include <cstddef>
#include <array>
#include <memory>
#include <iostream>
#include <type_traits>
#include <functional>
#include <utility>

namespace {

constexpr int SCENE_COLUMNS = 8;
constexpr int SCENE_ROWS = 6;
constexpr int SCENE_TILE_SIZE = 16;
constexpr std::size_t SCENE_COPIES = static_cast<std::size_t>(SCENE_COLUMNS) * SCENE_ROWS;
constexpr std::size_t BULK_COPY_COUNT = 512;

// Deterministic scene object: exactly one render-context copy per rendered frame.
class TextureBlitObject : public CGameGraphicsObject {
  public:
    TextureBlitObject(SDL_Texture *texture, SDL_Rect target) : texture(texture), target(target) {}

    void renderObject(std::shared_ptr<CGui> gui, std::shared_ptr<SDL_Rect>, int) override {
        gui->getRenderContext().copy(texture, nullptr, &target);
    }

  private:
    SDL_Texture *texture;
    SDL_Rect target;
};

class CountingRenderLayout : public CLayout {
  public:
    std::size_t resolutions = 0;

    std::shared_ptr<SDL_Rect> getRect(std::shared_ptr<CGameGraphicsObject>) override {
        ++resolutions;
        return CUtil::rect(0, 0, SCENE_TILE_SIZE, SCENE_TILE_SIZE);
    }
};

std::shared_ptr<CGui> make_headless_gui() {
    SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");
    return std::make_shared<CGui>();
}

fn::sdl::TexturePtr make_solid_texture(const std::shared_ptr<CGui> &gui) {
    auto surface =
        fn::sdl::SurfacePtr(SDL_SAFE(SDL_CreateSurface(SCENE_TILE_SIZE, SCENE_TILE_SIZE, SDL_PIXELFORMAT_RGBA32)));
    if (!surface) {
        return nullptr;
    }
    SDL_SAFE(fn::sdl::fillSurface(surface.get(), nullptr, SDL_Color{32, 96, 160, 255}));
    return fn::sdl::TexturePtr(SDL_SAFE(SDL_CreateTextureFromSurface(gui->getRenderer(), surface.get())));
}

class CollectionIndexPanel : public CGameGraphicsObject {
    V_META(CollectionIndexPanel, CGameGraphicsObject,
           V_METHOD(CollectionIndexPanel, readItems, CListView::collection_pointer, std::shared_ptr<CGui>),
           V_METHOD(CollectionIndexPanel, readOtherItems, CListView::collection_pointer, std::shared_ptr<CGui>))

  public:
    CListView::collection_pointer readItems(std::shared_ptr<CGui>) {
        ++reads;
        auto result = items;
        if (onRead)
            std::exchange(onRead, {})();
        return result;
    }

    CListView::collection_pointer readOtherItems(std::shared_ptr<CGui>) {
        ++reads;
        return otherItems;
    }

    CListView::collection_pointer items = std::make_shared<CListView::collection_type>();
    CListView::collection_pointer otherItems = std::make_shared<CListView::collection_type>();
    std::function<void()> onRead;
    std::size_t reads = 0;
};

class CollectionIndexList : public CListView {
    V_META(CollectionIndexList, CListView, vstd::meta::empty())

  public:
    std::weak_ptr<CGameObject> source;

  protected:
    std::shared_ptr<CGameObject> resolveRefreshTarget() override { return source.lock(); }
};

struct CollectionIndexFixture {
    std::shared_ptr<CGui> gui;
    std::shared_ptr<CGame> game;
    std::shared_ptr<CollectionIndexPanel> panel;
    std::shared_ptr<CollectionIndexList> list;
    std::vector<std::shared_ptr<CGameObject>> items;
};

CollectionIndexFixture makeCollectionIndexFixture(int count) {
    type_registration::registerGuiTypes();
    type_registration::registerGuiPanelTypes();
    type_registration::registerGuiWidgetTypes();
    type_registration::registerGuiAnimationTypes();
    CTypes::register_type_metadata<CollectionIndexPanel, CGameGraphicsObject, CGameObject>();
    CTypes::register_type_metadata<CollectionIndexList, CListView, CProxyTargetGraphicsObject, CGameGraphicsObject,
                                   CGameObject>();
    CollectionIndexFixture fixture{make_headless_gui(),
                                   std::make_shared<CGame>(),
                                   std::make_shared<CollectionIndexPanel>(),
                                   std::make_shared<CollectionIndexList>(),
                                   {}};
    fixture.gui->setGame(fixture.game);
    fixture.game->setGui(fixture.gui);
    for (const auto &[name, builder] : *CTypes::builders())
        fixture.game->getObjectHandler()->registerType(name, builder);
    fixture.panel->setGame(fixture.game);
    fixture.list->setGame(fixture.game);
    auto layout = std::make_shared<CLayout>();
    layout->setRect(0, 0, 400, 200);
    fixture.list->setLayout(layout);
    fixture.list->setXPrefferedSize(8);
    fixture.list->setYPrefferedSize(4);
    fixture.list->setAllowOversize(false);
    fixture.list->setShowEmpty(false);
    fixture.list->setCollection("readItems");
    fixture.list->source = fixture.panel;
    fixture.panel->addChild(fixture.list);
    fixture.gui->addChild(fixture.panel);
    fixture.list->setRefreshEvent("collectionChanged");
    for (int index = 0; index < count; ++index) {
        auto item = std::make_shared<CGameObject>();
        item->setGame(fixture.game);
        item->setName("cacheItem" + std::to_string(index));
        item->setTypeId(index % 2 == 0 ? "alpha" : "beta");
        item->setLabel(index % 2 == 0 ? "Alpha" : "Beta");
        fixture.panel->items->push_back(item);
        fixture.items.push_back(item);
    }
    return fixture;
}

std::shared_ptr<CGameObject> collectionIndexItemAt(const CollectionIndexFixture &fixture, int x = 0, int y = 0) {
    for (const auto &graphic : fixture.list->getProxiedObjects(fixture.gui, x, y)) {
        auto animation = std::dynamic_pointer_cast<CAnimation>(graphic);
        auto object = animation ? animation->getObject() : nullptr;
        if (object && object->getName().starts_with("cacheItem"))
            return object;
    }
    return nullptr;
}

void testListCollectionIndexIsBuiltOncePerRefresh() {
    constexpr int items = 128;
    constexpr int frames = 64;
    auto fixture = makeCollectionIndexFixture(items);
    fixture.list->refresh();
    expect_true(fixture.panel->reads == 1 && fixture.list->getIndexBuildCountForTesting() == 1 &&
                    fixture.list->getIndexedItemVisitsForTesting() == items,
                "one 32-cell list refresh must read and index its complete collection exactly once");
    for (int frame = 0; frame < frames; ++frame)
        fixture.list->renderObject(fixture.gui, CUtil::rect(0, 0, 400, 200), frame);
    expect_true(fixture.panel->reads == 1 && fixture.list->getIndexBuildCountForTesting() == 1,
                "unchanged subscribed list frames must perform zero collection reads and index builds");
    std::shared_ptr<CProxyTargetGraphicsObject> base = fixture.list;
    base->refreshAll();
    expect_true(fixture.panel->reads == 2 && fixture.list->getIndexBuildCountForTesting() == 2 &&
                    fixture.list->getIndexedItemVisitsForTesting() == 2 * items,
                "base-pointer refreshAll must invalidate once and share one new index across all proxy cells");
    expect_true(collectionIndexItemAt(fixture, 3, 1) == fixture.items[11],
                "shared index reuse must preserve exact ungrouped item identity and row-major positions");
    std::cout << "[list index] items=" << items << " cells=32 refreshes=2 reads=" << fixture.panel->reads
              << " builds=" << fixture.list->getIndexBuildCountForTesting()
              << " item visits=" << fixture.list->getIndexedItemVisitsForTesting()
              << " budgets=2/2/256 idle frames=" << frames << " idle rebuild budget=0\n";
    fixture.game->getContext()->shutdown();
}

void testListIndexInvalidationPreservesLiveCollections() {
    auto fixture = makeCollectionIndexFixture(6);
    fixture.list->refresh();
    fixture.list->setGrouping(true);
    auto firstGroup = collectionIndexItemAt(fixture);
    auto secondGroup = collectionIndexItemAt(fixture, 1);
    expect_true(firstGroup && secondGroup && firstGroup->getTypeId() != secondGroup->getTypeId() &&
                    !collectionIndexItemAt(fixture, 2),
                "grouping changes must invalidate the index and retain one visible group per type");
    fixture.list->setGrouping(false);
    fixture.list->setSearchable(true);
    fixture.list->restoreViewState({0, -1, "aLpHa"});
    expect_true(collectionIndexItemAt(fixture) == fixture.items[0] &&
                    collectionIndexItemAt(fixture, 2) == fixture.items[4] && !collectionIndexItemAt(fixture, 3),
                "filtered snapshots must preserve case-insensitive matching and source order");
    fixture.list->restoreViewState({0, -1, ""});
    fixture.panel->otherItems->push_back(fixture.items[5]);
    fixture.list->setCollection("readOtherItems");
    expect_true(collectionIndexItemAt(fixture) == fixture.items[5],
                "changing the callback name must immediately invalidate a retained index");
    fixture.list->setCollection("readItems");
    expect_true(collectionIndexItemAt(fixture) == fixture.items[0],
                "switching back to the original callback must rebuild its original collection");
    fixture.panel->items = fixture.panel->otherItems;
    fixture.panel->signal<true>("collectionChanged");
    expect_true(collectionIndexItemAt(fixture) == fixture.items[5],
                "a model notification must invalidate stale indices before its queued proxy refresh runs");
    for (int pass = 0; pass < 8; ++pass)
        vstd::event_loop<>::instance()->runReady();
    fixture.list->setRefreshEvent("");
    fixture.panel->items = std::make_shared<CListView::collection_type>();
    fixture.panel->items->push_back(fixture.items[1]);
    const auto readsBeforeRefresh = fixture.panel->reads;
    fixture.list->refreshAll();
    expect_true(fixture.panel->reads == readsBeforeRefresh + 1,
                "unversioned callbacks must still share one index within an explicit multi-cell refresh");
    expect_true(collectionIndexItemAt(fixture) == fixture.items[1], "unversioned callbacks must read current items");
    fixture.panel->items->clear();
    fixture.panel->items->push_back(fixture.items[2]);
    expect_true(collectionIndexItemAt(fixture) == fixture.items[2],
                "unversioned callbacks must remain live without an explicit refresh notification");
    fixture.list->setRefreshProperties({"inventory"});
    const auto readsBeforeRejectedSubscription = fixture.panel->reads;
    collectionIndexItemAt(fixture);
    collectionIndexItemAt(fixture);
    expect_true(fixture.panel->reads == readsBeforeRejectedSubscription + 2,
                "rejected typed-signal subscriptions must not enable persistent collection caching");
    fixture.panel->onRead = [&fixture] {
        expect_true(!collectionIndexItemAt(fixture), "reentrant collection reads must fail closed without recursion");
    };
    expect_true(collectionIndexItemAt(fixture) == fixture.items[2],
                "a rejected reentrant read must not invalidate the outer collection result");
    fixture.panel->onRead = [&fixture] { fixture.list->setCollection("readOtherItems"); };
    expect_true(!collectionIndexItemAt(fixture),
                "a callback that invalidates its source must not publish or render its stale result");
    expect_true(collectionIndexItemAt(fixture) == fixture.items[5],
                "a subsequent read must recover using the callback selected during invalidation");
    fixture.list->setCollection("readItems");
    fixture.panel->onRead = [&fixture] { fixture.panel->removeChild(fixture.list); };
    expect_true(!collectionIndexItemAt(fixture),
                "a collection callback that detaches the list must not leak stale graphics or item identity");
    fixture.panel->addChild(fixture.list);
    expect_true(collectionIndexItemAt(fixture) == fixture.items[2],
                "reattaching a list after callback invalidation must restore live collection reads");
    fixture.panel->items.reset();
    expect_true(!collectionIndexItemAt(fixture), "null custom collections must fail closed");
    fixture.panel->items = std::make_shared<CListView::collection_type>();
    fixture.panel->items->push_back(nullptr);
    fixture.panel->items->push_back(fixture.items[3]);
    expect_true(!collectionIndexItemAt(fixture) && collectionIndexItemAt(fixture, 1) == fixture.items[3],
                "empty equipment slots must retain their indices before populated slots");
    fixture.game->getContext()->shutdown();
}

void testBackgroundFreeObjectsResolveLayoutOnlyForDrawing() {
    auto gui = make_headless_gui();
    auto object = std::make_shared<CGameGraphicsObject>();
    auto layout = std::make_shared<CountingRenderLayout>();
    object->setLayout(layout);
    gui->pushChild(object);
    constexpr std::size_t frames = 64;
    for (std::size_t frame = 0; frame < frames; ++frame)
        gui->render(static_cast<int>(frame));
    expect_true(layout->resolutions == frames,
                "background-free map objects must resolve their layout only once per rendered frame");
    const auto emptyBackgroundResolutions = layout->resolutions;
    object->setBackground("images/panel");
    gui->getRenderContext().resetStats();
    gui->render(0);
    expect_true(layout->resolutions == emptyBackgroundResolutions + 2,
                "objects with a background must still resolve both background and foreground layouts");
    expect_true(gui->getRenderContext().getStats().successfulCopies == 1,
                "a configured background must still render exactly once");
    std::cout << "[render layout] background-free frames=" << frames << " resolutions=" << emptyBackgroundResolutions
              << '\n';
}

void testUnchangedLayoutValuesAreParsedOnlyOnce() {
    auto parent = std::make_shared<CGameGraphicsObject>();
    auto parentLayout = std::make_shared<CLayout>();
    parentLayout->setRect(0, 0, 800, 600);
    parent->setLayout(parentLayout);
    auto child = std::make_shared<CGameGraphicsObject>();
    auto layout = std::make_shared<CLayout>();
    layout->setX("25%");
    layout->setY("-10");
    layout->setW("50%");
    layout->setH("33.5%");
    child->setLayout(layout);
    parent->pushChild(child);
    const auto first = layout->getRect(child);
    expect_true(first->x == 200 && first->y == -10 && first->w == 400 && first->h == 201,
                "layout cache must retain legacy percentage resolution and integer truncation");
    const auto warmed = layout->getValueParseCountForTesting();
    expect_true(warmed == 4, "warming a layout must parse at most its four authored values");
    for (int frame = 0; frame < 256; ++frame) {
        parentLayout->setRuntimeRect(frame, 2 * frame, 800 + 4 * frame, 600);
        const auto rect = layout->getRect(child);
        expect_true(rect->x == 200 + 2 * frame && rect->w == 400 + 2 * frame,
                    "cached percentages must resolve against the current parent geometry");
    }
    expect_true(layout->getValueParseCountForTesting() == warmed,
                "repeated frames and parent resizing must not reparse unchanged layout strings");
    layout->setX("25%");
    layout->getRect(child);
    expect_true(layout->getValueParseCountForTesting() == warmed,
                "setting an identical layout value must retain the parsed cache entry");
    layout->setX("40%");
    layout->getRect(child);
    expect_true(layout->getValueParseCountForTesting() == warmed + 1,
                "changing one layout value must parse exactly one new value");
    std::cout << "[layout parse cache] warm parses=" << warmed
              << " repeated-frame parses=0 changed-value parses=" << layout->getValueParseCountForTesting() - warmed
              << '\n';
}

void testTerrainTextureScalingIsReusedAndBounded() {
    auto gui = make_headless_gui();
    auto cache = gui->getTextureCache();
    const SDL_Rect target{32, 32, 32, 32};
    auto texture = cache->getTileTexture("images/tiles/grass", target);
    expect_true(texture != nullptr, "terrain scaling guard must load the shipped opaque grass texture");
    if (!texture)
        return;
    int width = 0;
    int height = 0;
    fn::sdl::queryTextureSize(texture, width, height);
    expect_true(width == target.w && height == target.h,
                "eligible software terrain must use a texture at the actual tile size");
    const auto loads = cache->getTextureLoadCountForTesting();
    const auto builds = cache->getTileTextureBuildCountForTesting();
    expect_true(builds == 1, "warming one software terrain extent must perform exactly one scale operation");
    constexpr int lookups = 4096;
    for (int lookup = 0; lookup < lookups; ++lookup)
        expect_true(cache->getTileTexture("images/tiles/grass", target) == texture,
                    "unchanged terrain extents must reuse the warmed renderer texture");
    expect_true(cache->getTextureLoadCountForTesting() == loads &&
                    cache->getTileTextureBuildCountForTesting() == builds,
                "rendering stable terrain must neither decode PNGs nor rescale surfaces on subsequent frames");
    for (const int size : {50, 64, 32})
        cache->getTileTexture("images/tiles/grass", SDL_Rect{32, 32, size, size});
    expect_true(cache->getTileTextureEntryCountForTesting() == 1,
                "tile size changes must replace the single scaled extent retained for each terrain path");
    expect_true(cache->getTileTextureBuildCountForTesting() == builds + 3,
                "each new terrain extent must scale exactly once");
    const auto initialLoads = cache->getTextureLoadCountForTesting();
    const auto original = cache->getTexture("images/tiles/grass");
    expect_true(original && cache->getTexture("images/tiles/grass.png") == original &&
                    cache->getTexture("images/tiles/grass") == original,
                "extensionless and explicit PNG paths must reuse the same original texture");
    expect_true(cache->getTextureLoadCountForTesting() == initialLoads + 1,
                "both spellings of a texture path must perform a single image load");
    std::cout << "[terrain texture cache] repeated lookups=" << lookups << " repeated loads=0 repeated scales=0"
              << " retained extents=" << cache->getTileTextureEntryCountForTesting() << " extent budget=1\n";
}

void testClippedTerrainAvoidsTextureAndCopyWork() {
    auto gui = make_headless_gui();
    auto tile = std::make_shared<CTile>();
    tile->setAnimation("images/tiles/grass");
    CStaticAnimation animation;
    animation.setObject(tile);
    auto cache = gui->getTextureCache();
    const auto initialLoads = cache->getTextureLoadCountForTesting();
    const SDL_Rect clip{64, 64, 64, 64};
    expect_true(fn::sdl::setClipRect(gui->getRenderer(), &clip), "install a terrain viewport");
    auto &context = gui->getRenderContext();
    context.resetStats();
    for (int angle : {0, 90, 180, 270}) {
        animation.setTerrainRotation(angle);
        for (const auto &square : {CUtil::rect(32, 64, 32, 32), CUtil::rect(128, 64, 32, 32),
                                   CUtil::rect(64, 32, 32, 32), CUtil::rect(64, 128, 32, 32)})
            animation.renderObject(gui, square, 0);
    }
    const auto hidden = context.getStats();
    const auto loads = cache->getTextureLoadCountForTesting() - initialLoads;
    std::cout << "[terrain clip] hidden=16 copies=" << hidden.attemptedCopies << "/0 loads=" << loads << "/0\n";
    expect_true(hidden.attemptedCopies == 0 && loads == 0, "fully clipped tiles must do no texture or copy work");
    context.resetStats();
    animation.renderObject(gui, CUtil::rect(33, 64, 32, 32), 0);
    animation.setRotation(45);
    animation.renderObject(gui, CUtil::rect(32, 64, 32, 32), 0);
    animation.setRotation(0);
    animation.renderObject(gui, CUtil::rect(64, 64, 32, 32), 0);
    animation.setTerrainRotation(0);
    animation.renderObject(gui, CUtil::rect(64, 64, 32, 32), 0);
    expect_true(context.getStats().successfulCopies == 4 && context.getStats().rotatedCopies == 2,
                "retain partial and arbitrary rotations while both visible cardinal views use plain copies");
    expect_true(fn::sdl::setClipRect(gui->getRenderer(), nullptr), "reset the viewport");
    animation.renderObject(gui, CUtil::rect(32, 64, 32, 32), 0);
    expect_true(context.getStats().successfulCopies == 5, "a removed clip must take effect on the next draw");
}

void testRotatedTerrainProxiesShareOneScaledTexture() {
    auto gui = make_headless_gui();
    auto game = std::make_shared<CGame>();
    auto map = std::make_shared<CMap>();
    gui->setGame(game);
    game->setGui(gui);
    game->setMap(map);
    map->setGame(game);
    auto handler = game->getObjectHandler();
    handler->registerType("CAnimation", [] { return std::make_shared<CAnimation>(); });
    handler->registerType("CStaticAnimation", [] { return std::make_shared<CStaticAnimation>(); });
    handler->registerType("CPlayerController", [] { return std::make_shared<CPlayerController>(); });
    handler->registerType("CPlayerFightController", [] { return std::make_shared<CPlayerFightController>(); });
    map->setXBounds({{0, 4}});
    map->setYBounds({{0, 0}});
    map->setTerrainRotationVariation(true);
    for (int x = 0; x <= 4; ++x) {
        auto tile = std::make_shared<CTile>();
        tile->setGame(game);
        tile->setTileType("grass");
        tile->setAnimation("images/tiles/grass");
        tile->setCanStep(true);
        map->addTile(tile, x, 0, 0);
    }
    auto player = std::make_shared<CPlayer>();
    player->setGame(game);
    auto stats = std::make_shared<CStats>();
    stats->setStamina(10);
    player->setBaseStats(stats);
    player->setHp(player->getHpMax());
    map->setPlayer(player);

    auto world = std::make_shared<CMapGraphicsObject>();
    world->setGame(game);
    std::vector<std::shared_ptr<CStaticAnimation>> proxies;
    for (const int x : {1, 3, 4}) {
        auto graphics = world->getProxiedObjects(gui, gui->getTileCountX() / 2 + x + 1, gui->getTileCountY() / 2 + 1);
        auto proxy = graphics.empty() ? nullptr : std::dynamic_pointer_cast<CStaticAnimation>(graphics.front());
        expect_true(proxy && proxy->getObject() == map->getTile(x, 0, 0),
                    "the guard must render the map's own proxy for each rotated grass cell");
        if (proxy)
            proxies.push_back(proxy);
    }
    auto target = CUtil::rect(32, 32, 32, 32);
    auto cache = gui->getTextureCache();
    for (const auto &proxy : proxies)
        proxy->renderObject(gui, target, 0);
    const auto loads = cache->getTextureLoadCountForTesting();
    const auto builds = cache->getTileTextureBuildCountForTesting();
    const auto entries = cache->getTileTextureEntryCountForTesting();
    expect_true(loads == 1 && builds == 1 && entries == 1,
                "all three rotated orientations must share one decoded and scaled grass texture");

    constexpr std::size_t frames = 64;
    gui->getRenderContext().resetStats();
    performance_guard::resetMapCoordinateLookupProbe();
    for (std::size_t frame = 0; frame < frames; ++frame)
        for (const auto &proxy : proxies)
            proxy->renderObject(gui, target, static_cast<int>(frame));
    const auto lookups = performance_guard::mapCoordinateLookupProbeCount();
    performance_guard::disableMapCoordinateLookupProbe();
    const auto &copies = gui->getRenderContext().getStats();
    expect_true(lookups == 0 && cache->getTextureLoadCountForTesting() == loads &&
                    cache->getTileTextureBuildCountForTesting() == builds &&
                    cache->getTileTextureEntryCountForTesting() == entries,
                "warm rotated draws must perform zero map lookups, decodes, or scales and retain one texture extent");
    expect_true(copies.attemptedCopies == frames * 3 && copies.successfulCopies == frames * 3,
                "each rotated terrain cell must perform exactly one successful native copy per frame");
    expect_true(copies.rotatedCopies == 0, "warm quarter turns must reuse pixels without another SDL rotation");
    std::cout << "[rotated terrain proxies] frames=" << frames << " copies=" << copies.successfulCopies
              << " runtime rotations=" << copies.rotatedCopies << "/0" << " copy budget=" << frames * 3
              << " texture loads=" << loads << " scales=" << builds << " retained extents=" << entries
              << " budgets=1/1/1 warm coordinate lookups=" << lookups << '\n';
    game->getContext()->shutdown();
}

// Operation-count guard (no wall-clock timing): every valid copy request must
// translate into exactly one attempted and one successful SDL copy, and every
// invalid request must be skipped before reaching SDL without ever failing.
void test_render_context_bulk_copy_accounting_is_exact() {
    auto gui = make_headless_gui();
    auto texture = make_solid_texture(gui);
    expect_true(texture != nullptr, "render context perf guard should create a scene texture");
    if (!texture) {
        return;
    }

    auto &renderContext = gui->getRenderContext();
    renderContext.resetStats();

    SDL_Rect target = {1, 2, SCENE_TILE_SIZE, SCENE_TILE_SIZE};
    for (std::size_t i = 0; i < BULK_COPY_COUNT; ++i) {
        renderContext.copy(texture.get(), nullptr, &target);
    }

    const auto bulk = renderContext.getStats();
    expect_true(bulk.attemptedCopies == BULK_COPY_COUNT, "bulk copies should attempt exactly one SDL copy each");
    expect_true(bulk.successfulCopies == BULK_COPY_COUNT, "bulk copies of a valid texture should all succeed");
    expect_true(bulk.failedCopies == 0, "bulk copies of a valid texture should never fail");
    expect_true(bulk.skippedCopies == 0, "bulk copies of a valid texture should never be skipped");

    renderContext.resetStats();
    for (std::size_t i = 0; i < BULK_COPY_COUNT; ++i) {
        renderContext.copy(nullptr, nullptr, &target);
    }

    const auto skipped = renderContext.getStats();
    expect_true(skipped.attemptedCopies == BULK_COPY_COUNT, "null-texture copies should still be counted as attempts");
    expect_true(skipped.skippedCopies == BULK_COPY_COUNT, "null-texture copies should be skipped before reaching SDL");
    expect_true(skipped.successfulCopies == 0, "null-texture copies should never succeed");
    expect_true(skipped.failedCopies == 0, "null-texture copies should be skipped, not failed");
}

// Frame-stability guard: rendering the same unchanged scene twice must produce
// identical per-frame copy counts (no per-frame growth or hidden amplification),
// with zero failed copies on the software renderer.
void test_render_context_stable_scene_frame_copies_do_not_grow() {
    auto gui = make_headless_gui();
    auto texture = make_solid_texture(gui);
    expect_true(texture != nullptr, "render context frame guard should create a scene texture");
    if (!texture) {
        return;
    }

    auto &renderContext = gui->getRenderContext();

    renderContext.resetStats();
    gui->render(0);
    const auto baseline = renderContext.getStats();
    expect_true(baseline.failedCopies == 0, "an empty gui frame should not fail any copies");

    for (int row = 0; row < SCENE_ROWS; ++row) {
        for (int column = 0; column < SCENE_COLUMNS; ++column) {
            SDL_Rect target = {column * SCENE_TILE_SIZE, row * SCENE_TILE_SIZE, SCENE_TILE_SIZE, SCENE_TILE_SIZE};
            gui->pushChild(std::make_shared<TextureBlitObject>(texture.get(), target));
        }
    }

    renderContext.resetStats();
    gui->render(0);
    const auto first = renderContext.getStats();

    renderContext.resetStats();
    gui->render(0);
    const auto second = renderContext.getStats();

    expect_true(first.attemptedCopies == baseline.attemptedCopies + SCENE_COPIES,
                "a stable scene frame should attempt exactly one copy per scene object");
    expect_true(first.successfulCopies == first.attemptedCopies - first.skippedCopies,
                "every non-skipped copy of a stable scene frame should succeed");
    expect_true(first.failedCopies == 0, "a stable scene frame should not fail any copies");
    expect_true(second.attemptedCopies == first.attemptedCopies,
                "re-rendering an unchanged scene must not grow per-frame attempted copies");
    expect_true(second.successfulCopies == first.successfulCopies,
                "re-rendering an unchanged scene must not change per-frame successful copies");
    expect_true(second.skippedCopies == first.skippedCopies,
                "re-rendering an unchanged scene must not change per-frame skipped copies");
    expect_true(second.failedCopies == 0, "re-rendering an unchanged scene must not fail any copies");
}

void test_styled_text_reuses_bounded_cache() {
    auto gui = make_headless_gui();
    auto text = gui->getTextManager();
    auto rect = CUtil::rect(0, 0, 600, 120);
    constexpr int entries = 200;
    constexpr int passes = 10;
    for (int index = 0; index < entries; ++index) {
        const auto measured = text->measureText("Inventory entry " + std::to_string(index), rect->w);
        expect_true(measured.first > 0 && measured.second > 0, "bundled fonts must load in performance guards");
    }
    const auto loads = text->getTextureLoadCount();
    gui->getRenderContext().resetStats();
    for (int pass = 0; pass < passes; ++pass) {
        for (int index = 0; index < entries; ++index) {
            text->drawTextStyled("Inventory entry " + std::to_string(index), rect);
        }
    }
    const auto copies = gui->getRenderContext().getStats();
    expect_true(text->getTextureLoadCount() == loads, "unchanged text must not rasterize again on subsequent frames");
    expect_true(text->getCachedTextureCount() == entries, "repeated text must retain exactly the warmed entries");
    expect_true(copies.successfulCopies == entries * passes && copies.failedCopies == 0,
                "cached text must issue exactly one successful copy per draw");
    for (int index = 0; index < 800; ++index)
        text->measureText("History entry " + std::to_string(index), rect->w);
    expect_true(text->getCachedTextureCount() <= 512, "long sessions must respect the text texture budget");
    expect_true(text->getCachedFontCount() <= 24, "font glyph caches must remain bounded");
    text->clearCache();
    const auto beforeInvalidation = text->getTextureLoadCount();
    text->measureText("Inventory entry 0", rect->w);
    expect_true(text->getTextureLoadCount() == beforeInvalidation + 1,
                "explicit invalidation must rebuild obsolete font textures exactly once");
    std::cout << "[text cache] warm entries=" << entries << " redraw copies=" << copies.successfulCopies
              << " redraw loads=" << text->getTextureLoadCount() - beforeInvalidation - 1
              << " texture budget=512 font budget=24\n";
}

void test_choice_layout_does_not_rasterize_hidden_rows_on_redraw() {
    auto gui = make_headless_gui();
    auto browser = std::make_shared<CGameCampaignBrowserPanel>();
    std::vector<CGameCampaignBrowserPanel::ChoiceOption> choices;
    for (int index = 0; index < 700; ++index)
        choices.push_back({std::to_string(index), "Adventure " + std::to_string(index), "Preview", true});
    browser->configureChoices("Saved adventures", choices, "Load save", "Back");
    const auto bounds = CUtil::rect(0, 0, 1800, 1000);
    auto layout = std::make_shared<CLayout>();
    layout->setRuntimeRect(bounds);
    browser->setLayout(layout);
    browser->renderObject(gui, bounds, 0);
    browser->renderObject(gui, bounds, 0);
    const auto loads = gui->getTextManager()->getTextureLoadCount();
    for (int frame = 0; frame < 4; ++frame)
        browser->renderObject(gui, bounds, 0);
    const auto redrawLoads = gui->getTextManager()->getTextureLoadCount() - loads;
    expect_true(redrawLoads == 0, "unchanged long choice lists reuse row metrics without churning the text cache");
    expect_true(browser->getChoiceViewport().h >= 400,
                "the long-list render guard measures a usable viewport with valid panel geometry");
    browser->configureChoices("Changed choices", {{"long", "A newly wrapped label for a different choice", "", true}},
                              "Choose", "Back");
    const auto changedBounds = CUtil::rect(0, 0, 600, 676);
    layout->setRuntimeRect(changedBounds);
    browser->renderObject(gui, changedBounds, 0);
    expect_true(gui->getTextManager()->getTextureLoadCount() > loads,
                "reconfigured choices and viewport changes must rebuild their text metrics");
    std::cout << "[choice layout] rows=700 redraws=4 redraw texture loads=" << redrawLoads << " budget=0\n";
}

void testCombatFeedbackReusesWarmTextAndArtwork() {
    auto gui = make_headless_gui();
    using Cue = CCombatFeedback::Cue;
    const SDL_Rect hero{20, 40, 190, 160};
    const SDL_Rect enemy{390, 40, 190, 160};
    const CCombatFeedback cues[] = {{Cue::Windup, true, 0, 100, {}},        {Cue::Flight, false, 0, 100, {}},
                                    {Cue::Impact, false, 0, 100, "-19 HP"}, {Cue::Impact, true, 0, 100, "+3 HP"},
                                    {Cue::Defeat, false, 0, 100, "Fallen"}, {Cue::Victory, true, 0, 100, "Victory"}};
    const auto text = gui->getTextManager();
    const auto art = gui->getTextureCache();
    const auto cold = text->getTextureLoadCount();
    for (const auto &cue : cues)
        cue.draw(gui, hero, enemy, 0);
    const auto warm = text->getTextureLoadCount();
    const auto textures = art->getTextureLoadCountForTesting();
    expect_true(warm > cold, "combat feedback must actually draw the impact and conclusion labels");
    for (int frame = 1; frame <= 25; ++frame)
        for (const auto &cue : cues)
            cue.draw(gui, hero, enemy, frame * 4);
    const auto newText = text->getTextureLoadCount() - warm;
    const auto newArt = art->getTextureLoadCountForTesting() - textures;
    expect_true(newText == 0 && newArt == 0, "animating combat feedback must reuse warm text and art");
    std::cout << "[combat feedback] frames=150 text loads=" << newText << " art loads=" << newArt << " budget=0\n";
}

void testCharacterPreviewReusesPortraitAndText() {
    auto gui = make_headless_gui();
    auto browser = std::make_shared<CGameCampaignBrowserPanel>();
    auto layout = std::make_shared<CLayout>();
    const auto bounds = CUtil::rect(0, 0, 752, 564);
    layout->setRuntimeRect(bounds);
    browser->setLayout(layout);
    browser->configureCharacterChoices(
        {{"warrior",
          "Warrior",
          "",
          true,
          {{"human", "Strength 14\nAgility 6\nStamina 11\nIntelligence 4\nHealth 77\nMana 98"}},
          "images/players/warrior.png"}},
        {{"human", "Human", "Balanced", true}});
    browser->renderObject(gui, bounds, 0);
    browser->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_TAB);
    browser->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_TAB);
    browser->renderObject(gui, bounds, 0);
    const auto text = gui->getTextManager();
    const auto art = gui->getTextureCache();
    const auto textLoads = text->getTextureLoadCount();
    const auto artLoads = art->getTextureLoadCountForTesting();
    expect_true(browser->getArtworkBounds().w > 0 && !browser->getVisibleDetailText().empty(),
                "the character preview guard exercises both portrait and text");
    for (int frame = 0; frame < 25; ++frame)
        browser->renderObject(gui, bounds, 0);
    const auto newText = text->getTextureLoadCount() - textLoads;
    const auto newArt = art->getTextureLoadCountForTesting() - artLoads;
    expect_true(newText == 0 && newArt == 0, "redrawing a character preview must reuse warm text and artwork");
    std::cout << "[character preview] redraws=25 text loads=" << newText << " art loads=" << newArt << " budget=0\n";
}

void testJournalReusesVisibleLinesAndScrollHint() {
    auto gui = make_headless_gui();
    auto journal = std::make_shared<CGameQuestPanel>();
    gui->applyUiPreferences(R"({"uiScale":200,"textScale":200})");
    for (int i = 0; i < 80; ++i)
        gui->notify("Entry " + std::to_string(i) + " on the long road to the ruined tower.");
    journal->showHistory(gui);
    const auto viewport = CUtil::rect(0, 0, 660, 240);
    journal->renderSelectedQuest(gui, viewport, 0);
    journal->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_END);
    journal->renderSelectedQuest(gui, viewport, 0);
    expect_true(journal->getDetailsScrollOffset() > 0, "the performance fixture must reach an overflowing page");
    const auto warm = gui->getTextManager()->getTextureLoadCount();
    gui->getRenderContext().resetStats();
    for (int frame = 0; frame < 25; ++frame)
        journal->renderSelectedQuest(gui, viewport, 0);
    const auto loads = gui->getTextManager()->getTextureLoadCount() - warm;
    const auto copies = gui->getRenderContext().getStats();
    expect_true(loads == 0, "the warm journal must reuse the visible entry and its scroll hint");
    expect_true(copies.successfulCopies >= 50 && copies.successfulCopies <= 100 && copies.failedCopies == 0,
                "each enlarged journal redraw must copy a visible entry and hint without drawing offscreen history");
    std::cout << "[journal details] redraws=25 texture loads=" << loads
              << " budget=0 copies=" << copies.successfulCopies << " budget=100\n";
}

void testParagraphMeasurementWork() {
    const std::string prefix(1023, 'x');
    TextLayout::Paragraphs paragraphs;
    int y = 7;
    int calls = 0;
    TextLayout::appendParagraphs(paragraphs, prefix + "\xe2\x80\x94\n\nend\n", y, [&](const std::string &text) {
        ++calls;
        return text.empty() ? 3 : 10;
    });
    expect_true(calls == 4 && paragraphs.size() == 4 && paragraphs[0].text == prefix &&
                    paragraphs[1].text == "\xe2\x80\x94" && paragraphs[2].text.empty() && paragraphs[3].text == "end" &&
                    paragraphs[0].y == 7 && paragraphs[3].y == 30 && y == 40,
                "measure each UTF-8 chunk and blank line once, preserving the initial inset and final height");
    expect_true(TextLayout::visibleText(paragraphs, 17, 13) == "\xe2\x80\x94\n\n" &&
                    TextLayout::visibleText(paragraphs, 29, 2) == "\nend\n" &&
                    TextLayout::visibleText(paragraphs, 40, 20).empty(),
                "include partially visible rows and exclude rows touching only the viewport edges");
}

void testTextScrollInput() {
    int offset = 12;
    const TextLayout::ScrollRange scroll{offset, 60};
    expect_true(!scroll.handleKey(SDLK_UP, 40) && !scroll.handleKey(SDLK_DOWN, 40) && offset == 12,
                "reserve arrows for selection when the reader has no line step");
    expect_true(scroll.handleKey(SDLK_UP, 40, 9) && offset == 3 && scroll.handleKey(SDLK_PAGEDOWN, 40) && offset == 43,
                "line and page keys must use the panel's own steps");
    expect_true(scroll.handleKey(SDLK_END, 40) && offset == 60 && scroll.handleKey(SDLK_HOME, 40) && offset == 0,
                "the end and home keys must span the full range");
    expect_true(scroll.wheelInside({2, 4, 8, 8}, {2, 4}, -1000000000) && offset == 60 &&
                    !scroll.wheelInside({2, 4, 8, 8}, {10, 4}, 1) && offset == 60,
                "clamp large wheel deltas and leave input beyond the viewport unhandled");
}

void test_detail_layout_draws_only_visible_cached_paragraphs() {
    auto gui = make_headless_gui();
    auto textManager = gui->getTextManager();
    std::string text;
    for (int index = 0; index < 700; ++index) {
        text += "Journal entry " + std::to_string(index) + ": a discovered clue and its reward.\n";
    }
    DetailViewport::Layout layout;
    const auto viewport = CUtil::rect(0, 0, 600, 180);
    layout.update(gui, text, viewport->w);
    expect_true(layout.getParagraphs().size() == 700, "every short journal line must occupy exactly one paragraph");
    const int bottom = std::max(0, layout.getContentHeight() - viewport->h);
    textManager->clearCache();
    const auto coldLoads = textManager->getTextureLoadCount();
    layout.draw(gui, viewport, bottom);
    const auto visibleLoads = textManager->getTextureLoadCount() - coldLoads;
    const auto visible = TextLayout::visibleParagraphs(layout.getParagraphs(), bottom, viewport->h);
    expect_true(visible.size() == visibleLoads, "each visible row must produce exactly one load on a cold frame");
    expect_true(visibleLoads > 0 && visibleLoads <= 16,
                "scrolling to a long detail ending must load only the visible paragraphs");
    const auto warmLoads = textManager->getTextureLoadCount();
    gui->getRenderContext().resetStats();
    for (int frame = 0; frame < 25; ++frame) {
        expect_true(!layout.update(gui, text, viewport->w), "warm detail frames must not remeasure hidden paragraphs");
        layout.draw(gui, viewport, bottom);
    }
    const auto redrawLoads = textManager->getTextureLoadCount() - warmLoads;
    const auto copies = gui->getRenderContext().getStats();
    expect_true(redrawLoads == 0, "warm long-detail frames must load zero text textures");
    expect_true(copies.successfulCopies == visibleLoads * 25 && copies.failedCopies == 0,
                "long details must copy only their visible paragraphs on every redraw");
    expect_true(textManager->getCachedTextureCount() <= 16,
                "drawing long-detail endings must not repopulate the cache with hidden text");
    std::cout << "[detail layout] paragraphs=700 redraws=25 visible loads=" << visibleLoads
              << " visible budget=16 redraw texture loads=" << redrawLoads << " redraw budget=0\n";
}

void test_reward_receipt_draws_only_visible_cached_rows() {
    auto gui = make_headless_gui();
    auto textManager = gui->getTextManager();
    auto rewards = std::make_shared<CGameLootPanel>();
    std::set<std::shared_ptr<CItem>> items;
    for (int index = 0; index < 700; ++index) {
        auto item = std::make_shared<CItem>();
        item->setLabel("Recovered relic " + std::to_string(1000 + index) + " from the forgotten archive");
        items.insert(item);
    }
    rewards->setItems(items);
    const auto viewport = CUtil::rect(0, 0, 600, 180);
    auto layout = std::make_shared<CountingRenderLayout>();
    rewards->setLayout(layout);
    rewards->renderRewards(gui, viewport, 0);
    expect_true(rewards->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_PAGEDOWN) &&
                    rewards->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_PAGEUP),
                "the receipt must handle both page keys");
    const auto before = layout->resolutions;
    expect_true(!rewards->mouseWheelEvent(gui, SDL_EVENT_MOUSE_WHEEL, -1, 1, 0, -1) &&
                    !rewards->mouseWheelEvent(gui, SDL_EVENT_MOUSE_WHEEL, 1, viewport->h - 1, 0, -1) &&
                    rewards->mouseWheelEvent(gui, SDL_EVENT_MOUSE_WHEEL, 1, 1, 0, -1000000),
                "only the reading area should consume the wheel, excluding the scroll hint");
    expect_true(layout->resolutions == before + 3, "each wheel event must resolve the panel origin exactly once");
    textManager->clearCache();
    const auto coldLoads = textManager->getTextureLoadCount();
    rewards->renderRewards(gui, viewport, 0);
    const auto visibleLoads = textManager->getTextureLoadCount() - coldLoads;
    expect_true(visibleLoads > 0 && visibleLoads <= 16,
                "long reward receipts must rasterize only a bounded visible set after scrolling");
    const auto warmLoads = textManager->getTextureLoadCount();
    gui->getRenderContext().resetStats();
    for (int frame = 0; frame < 25; ++frame) {
        rewards->renderRewards(gui, viewport, 0);
    }
    const auto redrawLoads = textManager->getTextureLoadCount() - warmLoads;
    const auto copies = gui->getRenderContext().getStats();
    expect_true(redrawLoads == 0, "warm long-receipt frames must load zero additional text textures");
    expect_true(copies.successfulCopies > 0 && copies.successfulCopies <= 16 * 25 && copies.failedCopies == 0,
                "long reward receipts must copy only visible rows on each warm frame");
    expect_true(textManager->getCachedTextureCount() <= 16,
                "warm receipt redraws must not repopulate the texture cache with hidden rows");
    std::cout << "[reward receipt] rows=700 redraws=25 visible loads=" << visibleLoads
              << " visible budget=16 redraw texture loads=" << redrawLoads
              << " redraw budget=0 copies=" << copies.successfulCopies << " copy budget=400\n";
}

void testCharacterAbilityDetailsReuseTexturesAndRefreshAvailability() {
    auto gui = make_headless_gui();
    auto game = std::make_shared<CGame>();
    auto map = std::make_shared<CMap>();
    game->getObjectHandler()->registerType("CPlayerController", []() { return std::make_shared<CPlayerController>(); });
    game->getObjectHandler()->registerType("CPlayerFightController",
                                           []() { return std::make_shared<CPlayerFightController>(); });
    game->setMap(map);
    game->setGui(gui);
    map->setGame(game);
    gui->setGame(game);

    auto player = std::make_shared<CPlayer>();
    player->setGame(game);
    player->setName("player");
    player->setLevel(1);
    auto stats = std::make_shared<CStats>();
    stats->setMainStat("intelligence");
    stats->setIntelligence(10);
    stats->setStamina(10);
    player->setBaseStats(stats);
    player->setHp(17);
    player->setMana(12);
    map->setObjects({player});
    expect_true(map->getPlayer() == player, "ability render guard must use the map's actual player");

    auto action = std::make_shared<CInteraction>();
    action->setGame(game);
    action->setName("guardWard");
    action->setTypeId("guardWard");
    action->setLabel("Watcher's ward");
    action->setManaCost(8);
    action->setSelfTarget(true);
    const std::string description =
        "Raise a ward around the caster, protecting them while they prepare their next move. "
        "The effect follows the selected ability's existing combat rules and ends when its protection expires. "
        "Read the mana requirement and target before choosing an action in combat.";
    action->setDescription(description);
    player->addAction(action);
    auto panel = std::make_shared<CGameCharacterPanel>();
    panel->interactionsCallback(gui, 0, action);
    const auto hp = player->getHp();
    const auto mana = player->getMana();
    const auto turn = map->getTurn();
    const auto viewport = CUtil::rect(0, 0, 320, 240);
    auto textManager = gui->getTextManager();
    expect_true(textManager->measureText(description, viewport->w).second >
                    textManager->measureText("Short description", viewport->w).second,
                "ability render guard must exercise wrapped descriptions");
    textManager->clearCache();
    const auto availableDetails = panel->getAbilityDetails(gui);
    expect_true(availableDetails.find(description) != std::string::npos,
                "selected ability details must include the authored effect description");
    const auto coldLoads = textManager->getTextureLoadCount();
    panel->renderAbilityDetails(gui, viewport, 0);
    const auto initialLoads = textManager->getTextureLoadCount() - coldLoads;
    expect_true(initialLoads > 0 && initialLoads <= 16, "ability details must use a bounded initial texture set");
    const auto warmLoads = textManager->getTextureLoadCount();
    gui->getRenderContext().resetStats();
    for (int frame = 0; frame < 25; ++frame) {
        panel->renderAbilityDetails(gui, viewport, 0);
    }
    const auto redrawLoads = textManager->getTextureLoadCount() - warmLoads;
    expect_true(redrawLoads == 0, "unchanged ability details must load zero new textures across 25 redraws");
    expect_true(player->getHp() == hp && player->getMana() == mana && map->getTurn() == turn,
                "reading available ability details must not change health, mana, or the map turn");

    player->setMana(3);
    const auto unavailableDetails = panel->getAbilityDetails(gui);
    expect_true(unavailableDetails != availableDetails &&
                    unavailableDetails.find("Unavailable: Needs 5 more mana.") != std::string::npos,
                "mana changes must invalidate the displayed ability availability");
    const auto beforeRefresh = textManager->getTextureLoadCount();
    panel->renderAbilityDetails(gui, viewport, 0);
    const auto refreshLoads = textManager->getTextureLoadCount() - beforeRefresh;
    expect_true(refreshLoads > 0 && refreshLoads <= 16, "changed availability must refresh a bounded texture set");
    const auto refreshedLoads = textManager->getTextureLoadCount();
    for (int frame = 0; frame < 25; ++frame) {
        panel->renderAbilityDetails(gui, viewport, 0);
    }
    const auto unavailableRedrawLoads = textManager->getTextureLoadCount() - refreshedLoads;
    const auto copies = gui->getRenderContext().getStats();
    expect_true(unavailableRedrawLoads == 0, "unchanged unavailable ability details must reuse refreshed textures");
    expect_true(copies.successfulCopies > 0 && copies.failedCopies == 0,
                "ability detail redraws must render successfully on the software renderer");
    expect_true(player->getHp() == hp && player->getMana() == 3 && map->getTurn() == turn,
                "reading unavailable ability details must not change health, mana, or the map turn");
    std::cout << "[character ability] redraws=25 initial loads=" << initialLoads
              << " initial budget=16 redraw loads=" << redrawLoads
              << " redraw budget=0 availability refresh loads=" << refreshLoads
              << " refresh budget=16 unavailable redraw loads=" << unavailableRedrawLoads
              << " unavailable redraw budget=0\n";
    game->getContext()->shutdown();
}

void testCharacterPagerReservationKeepsWarmLayoutWorkBounded() {
    struct CountingAbilityList : CListView {
        std::size_t refreshes = 0;
        void refresh() override {
            ++refreshes;
            CListView::refresh();
        }
    };
    auto gui = make_headless_gui();
    auto game = std::make_shared<CGame>();
    for (const auto &[name, builder] : *CTypes::builders())
        game->getObjectHandler()->registerType(name, builder);
    game->setGui(gui);
    gui->setGame(game);
    gui->setWidth(1920);
    gui->setHeight(1080);
    expect_true(gui->applyUiPreferences(R"({"uiScale":100,"textScale":100})"),
                "the character pager must use the requested 100% layout scale");
    auto map = std::make_shared<CMap>();
    game->setMap(map);
    map->setGame(game);
    auto player = std::make_shared<CPlayer>();
    player->setGame(game);
    player->setName("player");
    map->setObjects({player});
    for (int index = 0; index < 24; ++index) {
        auto action = std::make_shared<CInteraction>();
        action->setGame(game);
        action->setName("guardAbility" + std::to_string(index));
        action->setTypeId(action->getName());
        action->setLabel(action->getName());
        player->addAction(action);
    }
    auto panel = std::make_shared<CGameCharacterPanel>();
    panel->setGame(game);
    auto shell = std::make_shared<CLayout>();
    shell->setRect(58, 33, 1804, 1015);
    panel->setLayout(shell);
    auto list = std::make_shared<CountingAbilityList>();
    list->setGame(game);
    list->setCollection("interactionsCollection");
    list->setRows(true);
    list->setGrouping(false);
    list->setShowEmpty(false);
    list->setAllowOversize(true);
    list->setStringProperty("uiGroup", "2:Abilities");
    auto listLayout = std::make_shared<CLayout>();
    listLayout->setX("53%");
    listLayout->setY("23%");
    listLayout->setW("45%");
    listLayout->setH("27%");
    list->setLayout(listLayout);
    panel->addChild(list);
    auto details = std::make_shared<CWidget>();
    details->setRender("renderAbilityDetails");
    details->setStringProperty("uiGroup", "3:Ability details");
    auto detailsLayout = std::make_shared<CLayout>();
    detailsLayout->setX("53%");
    detailsLayout->setY("53%");
    detailsLayout->setW("45%");
    detailsLayout->setH("36%");
    details->setLayout(detailsLayout);
    panel->addChild(details);
    auto footer = std::make_shared<CButton>();
    footer->setText("Inspect modifiers");
    footer->setBoolProperty("uiFooter", true);
    auto footerLayout = std::make_shared<CLayout>();
    footerLayout->setRect(36, 923, 505, 60);
    footer->setLayout(footerLayout);
    panel->addChild(footer);
    gui->pushChild(panel);
    panel->renderShell(gui, shell->getRect(panel));
    list->refresh();
    panel->renderShell(gui, shell->getRect(panel));
    const auto beforeRefreshes = list->refreshes;
    const auto beforeTextures = gui->getTextManager()->getTextureLoadCount();
    const auto listBefore = *listLayout->getRect(list);
    const auto detailsBefore = *detailsLayout->getRect(details);
    for (int frame = 0; frame < 25; ++frame)
        panel->renderShell(gui, shell->getRect(panel));
    const auto refreshes = list->refreshes - beforeRefreshes;
    const auto textures = gui->getTextManager()->getTextureLoadCount() - beforeTextures;
    const auto listAfter = listLayout->getRect(list);
    const auto detailsAfter = detailsLayout->getRect(details);
    expect_true(refreshes == 0, "25 warm character layouts must perform zero additional ability proxy refreshes");
    expect_true(textures == 0, "25 warm character layouts must perform zero additional text texture loads");
    expect_true(listAfter->x == listBefore.x && listAfter->y == listBefore.y && listAfter->w == listBefore.w &&
                    listAfter->h == listBefore.h && detailsAfter->y == detailsBefore.y &&
                    detailsAfter->h == detailsBefore.h,
                "warm character layout must retain its bounded list and unchanged detail geometry");
    std::cout << "[character pager layout] frames=25 proxy refreshes=" << refreshes
              << " refresh budget=0 text loads=" << textures << " text budget=0\n";
    gui->setWidth(1920);
    gui->setHeight(600);
    expect_true(gui->applyUiPreferences(R"({"uiScale":150,"textScale":150})"),
                "the character pager must use the requested 150% layout scale");
    shell->setRect(58, 18, 1804, 564);
    list->setTileSize(64);
    list->setSearchable(true);
    panel->renderShell(gui, shell->getRect(panel));
    list->refresh();
    panel->renderShell(gui, shell->getRect(panel));
    const auto shortRefreshesBefore = list->refreshes;
    const auto shortTexturesBefore = gui->getTextManager()->getTextureLoadCount();
    const auto shortListBefore = *listLayout->getRect(list);
    const auto shortDetailsBefore = *detailsLayout->getRect(details);
    const auto shortParsesBefore = listLayout->getValueParseCountForTesting() +
                                   detailsLayout->getValueParseCountForTesting() +
                                   footerLayout->getValueParseCountForTesting();
    for (int frame = 0; frame < 25; ++frame)
        panel->renderShell(gui, shell->getRect(panel));
    const auto shortRefreshes = list->refreshes - shortRefreshesBefore;
    const auto shortTextures = gui->getTextManager()->getTextureLoadCount() - shortTexturesBefore;
    const auto shortParses = listLayout->getValueParseCountForTesting() +
                             detailsLayout->getValueParseCountForTesting() +
                             footerLayout->getValueParseCountForTesting() - shortParsesBefore;
    const auto shortListAfter = listLayout->getRect(list);
    const auto shortDetailsAfter = detailsLayout->getRect(details);
    expect_true(shortRefreshes == 0,
                "25 warm short character layouts must perform zero additional ability proxy refreshes");
    expect_true(shortTextures == 0, "25 warm short character layouts must perform zero additional text texture loads");
    expect_true(shortParses == 0, "25 warm short character layouts must perform zero additional authored-value parses");
    expect_true(list->isVisible() && !details->isVisible() && shortListAfter->h >= list->getCellSize(gui),
                "short character warm work must retain a complete row on its compact ability page");
    expect_true(shortListAfter->x == shortListBefore.x && shortListAfter->y == shortListBefore.y &&
                    shortListAfter->w == shortListBefore.w && shortListAfter->h == shortListBefore.h &&
                    shortDetailsAfter->y == shortDetailsBefore.y && shortDetailsAfter->h == shortDetailsBefore.h,
                "short character warm work must not churn the list or hidden detail geometry");
    std::cout << "[character short pager layout] frames=25 proxy refreshes=" << shortRefreshes
              << " refresh budget=0 text loads=" << shortTextures << " text budget=0 authored parses=" << shortParses
              << " parse budget=0 listHeight=" << shortListAfter->h << " rowHeight=" << list->getCellSize(gui) << '\n';
    game->getContext()->shutdown();
}

void testLoadingReaderReusesWarmTextures() {
    auto gui = make_headless_gui();
    auto reader = std::make_shared<CGameTextPanel>();
    reader->setTitle("Please wait");
    reader->setText("Loading saved adventure...");
    reader->setCloseable(false);
    reader->setLayout(std::make_shared<CLayout>());
    reader->getLayout()->setRect(40, 30, 900, 640);
    gui->pushChild(reader);
    auto text = gui->getTextManager();
    text->clearCache();
    const auto before = text->getTextureLoadCount();
    gui->render(0);
    const auto initialLoads = text->getTextureLoadCount() - before;
    expect_true(initialLoads > 0 && initialLoads <= 8, "the waiting reader uses a bounded initial texture set");
    const auto warm = text->getTextureLoadCount();
    const auto artLoads = gui->getTextureCache()->getTextureLoadCountForTesting();
    gui->getRenderContext().resetStats();
    for (int frame = 0; frame < 25; ++frame)
        gui->render(0);
    const auto redrawLoads = text->getTextureLoadCount() - warm;
    const auto copies = gui->getRenderContext().getStats();
    const auto artRedrawLoads = gui->getTextureCache()->getTextureLoadCountForTesting() - artLoads;
    expect_true(artLoads >= 3 && artRedrawLoads == 0,
                "the chart, writing paper and plate must come from the warm texture cache");
    expect_true(copies.attemptedCopies <= 25 * (2 + 9 + 3),
                "each reader frame draws two sheets, nine button slices and three text runs at most");
    expect_true(redrawLoads == 0, "an unchanged waiting footer and message load zero textures over 25 redraws");
    expect_true(copies.successfulCopies > 0 && copies.failedCopies == 0 && reader->getParent() == gui,
                "the waiting reader renders successfully and remains attached after redraws");
    std::cout << "[loading reader] redraws=25 initial loads=" << initialLoads
              << " initial budget=8 redraw loads=" << redrawLoads << " redraw budget=0 art loads=" << artRedrawLoads
              << " copies=" << copies.attemptedCopies << " budget=350\n";
    reader->close();
}

void testMovementSamplingReusesOneBoundedRecord() {
    static_assert(std::is_trivially_copyable_v<CMovementAnimation>,
                  "movement interpolation must retain scalar state without an allocated history");
    constexpr std::size_t moves = 512;
    constexpr std::size_t samplesPerMove = 16;
    constexpr int tileSize = 64;
    constexpr std::array<Coords, 4> directions = {NORTH, EAST, SOUTH, WEST};
    CMovementAnimation animation;
    std::size_t samples = 0;
    std::size_t completedMoves = 0;
    std::size_t movingActorSamples = 0;
    std::size_t movingCameraSamples = 0;
    bool offsetsBounded = true;
    bool cameraConsistent = true;
    bool reducedMotionSnaps = true;
    bool completedOffsetsClear = true;

    performance_guard::resetMapCoordinateLookupProbe();
    for (std::size_t move = 0; move < moves; ++move) {
        const Uint32 startedAt = 1000 + static_cast<Uint32>(move) * 200;
        const bool reducedMotion = move % 5 == 0;
        const bool movesCamera = move % 3 == 0;
        animation.begin(directions[move % directions.size()], startedAt, reducedMotion, movesCamera);
        for (std::size_t sample = 0; sample < samplesPerMove; ++sample) {
            animation.advance(startedAt + static_cast<Uint32>(sample) * 10);
            const auto actor = animation.actorOffset(tileSize);
            const auto camera = animation.cameraOffset(tileSize);
            offsetsBounded &= std::abs(actor.x) <= tileSize && std::abs(actor.y) <= tileSize &&
                              std::abs(camera.x) <= tileSize && std::abs(camera.y) <= tileSize;
            cameraConsistent &=
                movesCamera ? actor.x + camera.x == 0 && actor.y + camera.y == 0 : camera.x == 0 && camera.y == 0;
            reducedMotionSnaps &= !reducedMotion || (actor.x == 0 && actor.y == 0 && camera.x == 0 && camera.y == 0);
            movingActorSamples += actor.x != 0 || actor.y != 0;
            movingCameraSamples += camera.x != 0 || camera.y != 0;
            ++samples;
        }
        completedMoves += animation.isCompleted();
        animation.advance(startedAt + 10000);
        const auto actor = animation.actorOffset(tileSize);
        const auto camera = animation.cameraOffset(tileSize);
        completedOffsetsClear &=
            animation.isCompleted() && actor.x == 0 && actor.y == 0 && camera.x == 0 && camera.y == 0;
    }
    const auto coordinateLookups = performance_guard::mapCoordinateLookupProbeCount();
    performance_guard::disableMapCoordinateLookupProbe();

    expect_true(sizeof(animation) <= 64, "one movement interpolation record must fit its 64-byte state budget");
    expect_true(samples == moves * samplesPerMove && completedMoves == moves,
                "fixed movement samples must complete every reused record without a growing queue");
    expect_true(offsetsBounded && cameraConsistent && reducedMotionSnaps && completedOffsetsClear,
                "movement sampling must keep bounded offsets and clear completed or reduced-motion translations");
    expect_true(movingActorSamples > 0 && movingCameraSamples > 0,
                "the movement guard must exercise both sprite and camera interpolation");
    expect_true(coordinateLookups == 0, "pure movement frame sampling must perform zero map coordinate lookups");
    std::cout << "[movement sampling] moves=" << moves << " samples=" << samples
              << " sample budget=" << moves * samplesPerMove << " reused records=1 state bytes=" << sizeof(animation)
              << " state budget=64 coordinate lookups=" << coordinateLookups << " lookup budget=0\n";
}

struct ActiveTurnOverlayGate {
    bool entered = false;
    bool released = false;
};

vstd::task<void> waitForActiveTurnOverlay(std::shared_ptr<ActiveTurnOverlayGate> gate) {
    gate->entered = true;
    co_await vstd::until(vstd::event_loop<>::instance(), [gate] { return gate->released; });
}

void testActiveTurnOverlayReadsReuseTheCommittedPlayerRoute() {
    constexpr int routeLength = 32;
    constexpr int queries = 20'000;
    auto game = std::make_shared<CGame>();
    game->getObjectHandler()->registerType("CPlayerController", [] { return std::make_shared<CPlayerController>(); });
    game->getObjectHandler()->registerType("CPlayerFightController",
                                           [] { return std::make_shared<CPlayerFightController>(); });
    auto map = std::make_shared<CMap>();
    game->setMap(map);
    map->setGame(game);
    map->setXBounds({{0, routeLength}});
    map->setYBounds({{0, 0}});
    for (int x = 0; x <= routeLength; ++x) {
        auto tile = std::make_shared<CTile>();
        tile->setGame(game);
        tile->setCanStep(true);
        map->addTile(tile, x, 0, 0);
    }
    auto player = std::make_shared<CPlayer>();
    player->setGame(game);
    auto stats = std::make_shared<CStats>();
    stats->setMainStat("stamina");
    stats->setStamina(10);
    player->setBaseStats(stats);
    map->setPlayer(player);
    auto controller = std::dynamic_pointer_cast<CPlayerController>(player->getController());
    controller->setTarget(player, Coords(routeLength, 0, 0));
    auto gate = std::make_shared<ActiveTurnOverlayGate>();
    auto loop = vstd::event_loop<>::instance();
    const int turn = map->getTurn();
    auto movement = game->getContext()->spawnTask(
        map->moveAsync([gate](std::shared_ptr<CMapObject>, Coords, Coords) { return waitForActiveTurnOverlay(gate); }));
    loop->runUntilIdle();
    expect_true(gate->entered && !movement.finished() && map->isMoving() && player->getCoords() == Coords(1, 0, 0),
                "the route-overlay guard must hold a real turn after coordinate commitment and before cursor advance");
    const auto navigation = map->getNavigationService();
    const auto budget = navigation->budget();
    const auto retainedBefore = budget->used();
    const auto searchesBefore = navigation->searchCount();
    const auto requestBefore = controller->getRequestSerial();
    const auto probesBefore = controller->getOverlayLookupCount();
    performance_guard::resetMapCoordinateLookupProbe();
    bool allRouteCellsVisible = true;
    for (int index = 0; index < queries; ++index) {
        const auto result = controller->isOnPath(player, Coords(2 + (index * 17) % (routeLength - 1), 0, 0));
        allRouteCellsVisible &= result.first && result.second == Coords::EAST;
    }
    const auto coordinateLookups = performance_guard::mapCoordinateLookupProbeCount();
    performance_guard::disableMapCoordinateLookupProbe();
    const auto indexProbes = controller->getOverlayLookupCount() - probesBefore;
    const auto retainedAfter = budget->used();
    const auto searchesAfter = navigation->searchCount();
    const auto requestAfter = controller->getRequestSerial();
    expect_true(allRouteCellsVisible && indexProbes == queries,
                "active-turn overlay queries must each perform one indexed probe and preserve every future route cell");
    expect_true(requestAfter == requestBefore && searchesAfter == searchesBefore && retainedBefore > 0 &&
                    retainedAfter == retainedBefore,
                "active-turn rendering must neither cancel or replan the route nor change its retained allocation");
    expect_true(coordinateLookups == 0,
                "cached active-turn overlay queries must perform zero map coordinate lookups or movement validation");
    expect_true(!movement.finished() && map->isMoving() && map->getTurn() == turn &&
                    player->getCoords() == Coords(1, 0, 0),
                "twenty thousand overlay reads must not resume presentation or advance the pending map turn");
    gate->released = true;
    loop->runUntilIdle();
    expect_true(movement.finished() && !map->isMoving() && map->getTurn() == turn + 1 &&
                    player->getCoords() == Coords(1, 0, 0),
                "releasing the fixed presentation gate must finish exactly the original map turn");
    if (movement.finished()) {
        movement.get();
        expect_true(game_async::run(controller->controlAsync(player), game_async::WaitMode::PostedWork) ==
                        Coords(2, 0, 0),
                    "the real player route must continue at its next step after the measured overlay reads");
    }
    std::cout << "[active-turn route overlay] route=" << routeLength << " queries=" << queries
              << " index probes=" << indexProbes << " index budget=" << queries
              << " coordinate lookups=" << coordinateLookups
              << " coordinate budget=0 retained before=" << retainedBefore << " retained after=" << retainedAfter
              << " request changes=" << requestAfter - requestBefore
              << " additional searches=" << searchesAfter - searchesBefore << '\n';
    game->getContext()->shutdown();
}

void testMinimapTerrainRevisionAvoidsUnchangedCollectionWork() {
    constexpr std::size_t tileCount = 1024;
    constexpr std::size_t frames = 64;
    auto game = std::make_shared<CGame>();
    auto map = std::make_shared<CMap>();
    auto gui = make_headless_gui();
    auto player = std::make_shared<CPlayer>();
    game->setMap(map);
    game->setGui(gui);
    map->setGame(game);
    gui->setGame(game);
    player->setGame(game);
    auto stats = std::make_shared<CStats>();
    stats->setStamina(10);
    player->setBaseStats(stats);
    player->setHp(player->getHpMax());
    map->setPlayer(player);
    map->setXBounds({{0, 31}, {1, 31}});
    map->setYBounds({{0, 15}, {1, 15}});
    std::vector<std::shared_ptr<CTile>> tiles;
    for (int z = 0; z < 2; ++z) {
        for (int y = 0; y < 16; ++y) {
            for (int x = 0; x < 32; ++x) {
                auto tile = std::make_shared<CTile>();
                tile->setGame(game);
                tile->setTileType("ground");
                tile->setCanStep(true);
                tile->setPosx(x);
                tile->setPosy(y);
                tile->setPosz(z);
                tiles.push_back(std::move(tile));
            }
        }
    }
    expect_true(map->installTiles(tiles) == tileCount, "minimap traversal guard installs exactly1024native tiles");
    tiles.clear();
    struct ProbeCleanup {
        ~ProbeCleanup() { performance_guard::disableMapTileTraversalProbe(); }
    } cleanup;
    performance_guard::resetMapTileTraversalProbe();
    {
        auto copied = map->getTiles();
        const auto work = performance_guard::mapTileTraversalWork();
        expect_true(copied.size() == tileCount && work.snapshots == 1 && work.snapshotReferences == tileCount &&
                        work.directVisits == 0,
                    "the native snapshot probe must count an actual returned owning set before testing zero work");
    }
    performance_guard::resetMapTileTraversalProbe();
    std::size_t callbacks = 0;
    map->forTiles([&](std::shared_ptr<CTile>) { ++callbacks; });
    const auto visitor_control = performance_guard::mapTileTraversalWork();
    expect_true(callbacks == tileCount && visitor_control.snapshots == 0 && visitor_control.snapshotReferences == 0 &&
                    visitor_control.directVisits == tileCount,
                "the visitor probe must count every actual native callback without owning-set snapshots");
    performance_guard::disableMapTileTraversalProbe();
    auto minimap = std::make_shared<CMinimapGraphicsObject>();
    auto rect = CUtil::rect(0, 0, 128, 128);
    for (int warm = 0; warm < 3; ++warm)
        minimap->renderObject(gui, rect, 0);
    const auto builds = minimap->getTerrainTextureBuildCount();
    const auto object_snapshots = minimap->getObjectSnapshotBuildCount();
    const auto turn = map->getTurn();
    const auto coords = player->getCoords();
    const int hp = player->getHp();
    gui->getRenderContext().resetStats();
    performance_guard::resetMapTileTraversalProbe();
    for (std::size_t frame = 0; frame < frames; ++frame)
        minimap->renderObject(gui, rect, 0);
    const auto warm = performance_guard::mapTileTraversalWork();
    performance_guard::disableMapTileTraversalProbe();
    const auto copies = gui->getRenderContext().getStats();
    expect_true(warm.snapshots == 0 && warm.snapshotReferences == 0,
                "64warm minimap frames must allocate zero owning tile-set snapshots or copied tile references");
    expect_true(warm.directVisits == 0 && minimap->getObjectSnapshotBuildCount() == object_snapshots,
                "unchanged minimap frames must neither visit tiles nor rebuild marker snapshots");
    expect_true(minimap->getTerrainTextureBuildCount() == builds && copies.successfulCopies == frames &&
                    copies.attemptedCopies == frames && copies.failedCopies == 0,
                "unchanged minimap terrain must reuse its texture for all64actual native copies");
    map->setXBounds({});
    map->setYBounds({});
    minimap->renderObject(gui, rect, 0);
    performance_guard::resetMapTileTraversalProbe();
    minimap->renderObject(gui, rect, 0);
    const auto derived = performance_guard::mapTileTraversalWork();
    performance_guard::disableMapTileTraversalProbe();
    expect_true(derived.snapshots == 0 && derived.snapshotReferences == 0 && derived.directVisits == 0,
                "unchanged derived bounds must reuse their revision without visiting tile collections");
    auto changed = map->getTile(2, 2, 0);
    changed->setTileType("water");
    const auto before_change = minimap->getTerrainTextureBuildCount();
    performance_guard::resetMapTileTraversalProbe();
    minimap->renderObject(gui, rect, 0);
    const auto refreshed = performance_guard::mapTileTraversalWork();
    performance_guard::disableMapTileTraversalProbe();
    expect_true(refreshed.snapshots == 1 && refreshed.snapshotReferences == tileCount &&
                    refreshed.directVisits == tileCount && minimap->getTerrainTextureBuildCount() == before_change + 1,
                "in-place terrain mutation must derive bounds once and retain the ordered raster snapshot");
    auto otherMap = std::make_shared<CMap>();
    otherMap->setGame(game);
    auto sharedMarker = std::make_shared<CMapObject>();
    sharedMarker->setName("boundedSharedMinimapMarker");
    sharedMarker->setPosX(2);
    sharedMarker->setPosY(2);
    sharedMarker->setPosZ(1);
    sharedMarker->setCanStep(true);
    map->addObject(sharedMarker);
    otherMap->addObject(sharedMarker);
    expect_true(map->getObjectByName(sharedMarker->getName()) == sharedMarker &&
                    otherMap->getObjectByName(sharedMarker->getName()) == sharedMarker &&
                    sharedMarker->getMap() == otherMap,
                "the active-frame guard must retain the actual marker in A while B owns position updates");
    minimap->renderObject(gui, rect, 0);
    const auto sharedSnapshots = minimap->getObjectSnapshotBuildCount();
    const auto sharedTerrainBuilds = minimap->getTerrainTextureBuildCount();
    const auto sharedRevision = map->getNavigationRevision();
    const auto ownerRevision = otherMap->getNavigationRevision();
    performance_guard::resetMapTileTraversalProbe();
    for (std::size_t frame = 0; frame < frames; ++frame) {
        sharedMarker->setPosZ(static_cast<int>(frame % 2));
        minimap->renderObject(gui, rect, 0);
    }
    const auto shared = performance_guard::mapTileTraversalWork();
    performance_guard::disableMapTileTraversalProbe();
    expect_true(shared.snapshots == 0 && shared.snapshotReferences == 0 && shared.directVisits == 0 &&
                    minimap->getObjectSnapshotBuildCount() == sharedSnapshots &&
                    minimap->getTerrainTextureBuildCount() == sharedTerrainBuilds,
                "64 shared-marker level changes within cached extents must add zero tile or snapshot work");
    expect_true(map->getNavigationRevision() == sharedRevision &&
                    otherMap->getNavigationRevision() == ownerRevision + frames,
                "all64 actual shared-marker moves must update B alone while A keeps its registry snapshot");
    expect_true(map->getTurn() == turn && player->getCoords() == coords && player->getHp() == hp && !map->isMoving(),
                "minimap work measurement must preserve gameplay turns, player state and movement");
    map->setViewAreas({{"West room", {0, 0, 0, 2, 2}}, {"East room", {2, 0, 0, 2, 2}}});
    const auto firstArea = map->getViewAreaAt({0, 0, 0});
    expect_true(firstArea && firstArea->label == "West room" && map->getPlacedTilesInViewArea(*firstArea).size() == 4 &&
                    map->isViewCellVisible({0, 0, 0}, {1, 1, 0}) && !map->isViewCellVisible({0, 0, 0}, {2, 0, 0}) &&
                    !map->isViewCellVisible({0, 0, 0}, {0, 0, 1}),
                "a packed room includes only its own tiles and actors");
    player->relocateWithoutMoveHooks({0, 0, 0});
    const auto roomBuilds = minimap->getTerrainTextureBuildCount();
    performance_guard::resetMapTileTraversalProbe();
    minimap->renderObject(gui, rect, 0);
    minimap->renderObject(gui, rect, 0);
    player->relocateWithoutMoveHooks({2, 0, 0});
    minimap->renderObject(gui, rect, 0);
    const auto roomWork = performance_guard::mapTileTraversalWork();
    performance_guard::disableMapTileTraversalProbe();
    const auto secondArea = map->getViewAreaAt(player->getCoords());
    expect_true(secondArea && secondArea->label == "East room" && roomWork.viewAreaCandidates == 8 &&
                    roomWork.snapshots == 0 && roomWork.directVisits == 0 &&
                    minimap->getTerrainTextureBuildCount() == roomBuilds + 2,
                "two four-cell rooms must redraw once each with eight tile probes across the level transition");
    bool invalid = false;
    try {
        map->setViewAreas({{"West room", {0, 0, 0, 3, 3}}, {"Overlapping", {2, 0, 0, 2, 2}}});
    } catch (const std::invalid_argument &) {
        invalid = true;
    }
    expect_true(invalid && !map->isViewCellVisible({3, 1, 0}, {1, 1, 0}) &&
                    !map->isViewCellVisible({4, 1, 0}, {3, 1, 0}),
                "invalid atlas replacement preserves the last atlas and unassigned cells hide their neighbors");
    map->setViewAreas({});
    expect_true(!map->getViewAreaAt({2, 1, 0}) && map->isViewCellVisible({2, 1, 0}, {0, 0, 0}),
                "maps without an atlas retain full level visibility");
    std::cout << "[minimap packed rooms] areas=2 tileCandidates=" << roomWork.viewAreaCandidates
              << " fullSnapshots=" << roomWork.snapshots << "\n";
    std::cout << "[minimap terrain revision] tiles=" << tileCount << " frames=" << frames
              << " warm snapshots=" << warm.snapshots << " snapshot references=" << warm.snapshotReferences
              << " snapshot budget=0 fresh visits=" << warm.directVisits << " visit budget=0"
              << " cached copies=" << copies.successfulCopies << " builds=0 derived visits=" << derived.directVisits
              << " changed visits=" << refreshed.directVisits << " shared marker frames=" << frames
              << " shared snapshots=" << shared.snapshots << " shared visits=" << shared.directVisits << '\n';
    game->getContext()->shutdown();
}

} // namespace

void run_render_context_performance_tests() {
    testListCollectionIndexIsBuiltOncePerRefresh();
    testListIndexInvalidationPreservesLiveCollections();
    testBackgroundFreeObjectsResolveLayoutOnlyForDrawing();
    testUnchangedLayoutValuesAreParsedOnlyOnce();
    testTerrainTextureScalingIsReusedAndBounded();
    testClippedTerrainAvoidsTextureAndCopyWork();
    testRotatedTerrainProxiesShareOneScaledTexture();
    test_render_context_bulk_copy_accounting_is_exact();
    test_render_context_stable_scene_frame_copies_do_not_grow();
    test_styled_text_reuses_bounded_cache();
    test_choice_layout_does_not_rasterize_hidden_rows_on_redraw();
    testCombatFeedbackReusesWarmTextAndArtwork();
    testCharacterPreviewReusesPortraitAndText();
    testJournalReusesVisibleLinesAndScrollHint();
    testParagraphMeasurementWork();
    testTextScrollInput();
    test_detail_layout_draws_only_visible_cached_paragraphs();
    test_reward_receipt_draws_only_visible_cached_rows();
    testCharacterAbilityDetailsReuseTexturesAndRefreshAvailability();
    testCharacterPagerReservationKeepsWarmLayoutWorkBounded();
    testLoadingReaderReusesWarmTextures();
    testMovementSamplingReusesOneBoundedRecord();
    testActiveTurnOverlayReadsReuseTheCommittedPlayerRoute();
    testMinimapTerrainRevisionAvoidsUnchangedCollectionWork();
}
