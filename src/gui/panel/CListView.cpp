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
#include "CListView.h"
#include "core/CGame.h"
#include "core/CMap.h"
#include "core/CProvider.h"
#include "core/CScript.h"
#include "core/CSlotConfig.h"
#include "core/CUtil.h"
#include "gui/CAnimation.h"
#include "gui/CGui.h"
#include "gui/CGuiTasks.h"
#include "gui/CLayout.h"
#include "gui/CTextureCache.h"
#include "gui/CTextManager.h"
#include "gui/CUiTheme.h"
#include "gui/object/CProxyGraphicsObject.h"
#include "gui/object/CWidget.h"
#include "handler/CEventHandler.h"
#include "handler/CTooltipHandler.h"
#include "object/CQuest.h"
#include <cctype>
#include <concepts>
#include <vfunctional.h>
#include <cstdlib>
#include <exception>
#include <utility>

namespace {
class StackCount : public CTextWidget {
  public:
    void renderObject(std::shared_ptr<CGui> gui, std::shared_ptr<SDL_Rect> rect, int frameTime) override {
        UiTheme::fill(gui->getRenderer(), *rect, gui->isHighContrast() ? UiTheme::Ink : UiTheme::Panel);
        UiTheme::stroke(gui->getRenderer(), *rect, gui->isHighContrast() ? UiTheme::Ivory : UiTheme::Border);
        CTextWidget::renderObject(gui, rect, frameTime);
    }
};

class CollectionScope {
  public:
    explicit CollectionScope(std::size_t &depth) : depth(depth) { ++depth; }
    ~CollectionScope() { --depth; }
    CollectionScope(const CollectionScope &) = delete;
    CollectionScope &operator=(const CollectionScope &) = delete;

  private:
    std::size_t &depth;
};

template <typename Result>
    requires(std::same_as<Result, bool> || std::same_as<Result, void>)
Result invokeListCallback(const std::shared_ptr<CGameGraphicsObject> &parent, const std::shared_ptr<CGui> &gui,
                          int index, const std::shared_ptr<CGameObject> &object, const std::string &method,
                          const char *failureMessage, bool eligible, bool missingResult = false) {
    if (!eligible || method.empty()) {
        if constexpr (std::same_as<Result, bool>) {
            return missingResult;
        } else {
            return;
        }
    }
    try {
        return parent->meta()
            ->invoke_method<Result, CGameGraphicsObject, std::shared_ptr<CGui>, int, std::shared_ptr<CGameObject>>(
                method, vstd::cast<CGameGraphicsObject>(parent), gui, index, object);
    } catch (const std::exception &exception) {
        vstd::logger::warning(failureMessage, method, exception.what());
        if constexpr (std::same_as<Result, bool>) {
            return false;
        }
    }
}

std::string listObjectLabel(const std::shared_ptr<CGameObject> &object) {
    if (!object)
        return "Empty";
    if (auto quest = vstd::cast<CQuest>(object); quest && !quest->getDescription().empty())
        return quest->getDescription();
    auto label = object->getLabel();
    if (label.empty())
        label = object->getDescription();
    return label.empty() ? "Item" : label;
}

std::shared_ptr<CAnimation> createListItemAnimation(const std::shared_ptr<CGui> &gui,
                                                    const std::shared_ptr<CGameObject> &object) {
    auto cached = object->getGraphicsObject();
    auto animation = CAnimationProvider::getAnimation(gui->getGame(), object);
    animation->setPriority(cached->getPriority());
    animation->setLayout(std::make_shared<CParentLayout>());
    return animation;
}

// Single click-vs-drag decision for list drag handling. Delegates to the canonical
// GUI movement-threshold rule (Chebyshev distance, boundary exclusive) so a drag is
// only recognized once motion has actually crossed the threshold. Below-threshold
// jitter therefore stays a click and never triggers a drop or cancel.
bool dragMoved(const CGui::DragSession &session) { return CGui::isDragActive(session); }
} // namespace

SDL_Rect CListView::drawItemTray(const std::shared_ptr<CGui> &gui, SDL_Rect bounds, int itemCount) {
    const int cell = getCellSize(gui);
    const int columns = std::min(getSizeX(gui), bounds.w / cell);
    const int rows = std::min(getSizeY(gui), bounds.h / cell);
    if (columns <= 0 || rows <= 0)
        return bounds;
    const int occupied = std::clamp(itemCount - shift, 0, columns * rows);
    const int visibleRows = std::min(rows, std::max(4, (occupied + columns - 1) / columns));
    const int gap = cell / 32;
    const int edge = cell - 2 * gap;
    const bool contrast = gui->isHighContrast();
    bounds.w = columns * cell;
    bounds.h = visibleRows * cell;
    auto renderer = gui->getRenderer();
    UiTheme::fill(renderer, bounds, contrast ? UiTheme::Ink : UiTheme::Selection);

    // Empty recesses are part of the tray, with no item proxies, focus stops or callbacks.
    auto wood = gui->getTextureCache()->getTileTexture("images/item.png", {0, 0, edge, edge});
    Uint8 opacity = 255;
    if (wood)
        SDL_GetTextureAlphaMod(wood, &opacity);
    for (int i = 0; i < columns * visibleRows; ++i) {
        const SDL_Rect slot{bounds.x + i % columns * cell + gap, bounds.y + i / columns * cell + gap, edge, edge};
        if (wood) {
            if (i == occupied)
                SDL_SetTextureAlphaMod(wood, contrast ? 85 : 128);
            gui->getRenderContext().copy(wood, nullptr, slot);
        }
        if (contrast || !wood)
            UiTheme::stroke(renderer, slot, i < occupied ? UiTheme::Ivory : UiTheme::Border);
    }
    if (wood && occupied < columns * visibleRows)
        SDL_SetTextureAlphaMod(wood, opacity);
    UiTheme::stroke(renderer, bounds, UiTheme::Border);
    return bounds;
}

void CListView::renderObject(std::shared_ptr<CGui> gui, std::shared_ptr<SDL_Rect> loc, int frameTime) {
    const int itemCount = getItemTypesCount(gui);
    const auto surface = itemGrid ? drawItemTray(gui, *loc, itemCount) : *loc;
    if (gui->isFocused(this)) {
        const auto color = gui->isHighContrast() ? UiTheme::Ivory : UiTheme::Accent;
        UiTheme::stroke(gui->getRenderer(), surface, color);
        if (itemGrid)
            UiTheme::stroke(gui->getRenderer(), {surface.x + 1, surface.y + 1, surface.w - 2, surface.h - 2}, color);
    }
    if (searchable) {
        const int space = std::max(UiTheme::scaled(gui, 30), static_cast<int>(std::lround(30 * gui->getTextScale())));
        auto searchRect = CUtil::rect(loc->x, loc->y - space, loc->w, space);
        gui->getTextManager()->drawTextStyled(searching || !filterText.empty() ? "Search: " + filterText + "_"
                                                                               : "Search: focus here, press /",
                                              searchRect, "small", UiTheme::Muted);
    }
    updatePaging(gui, itemCount);
    if (!itemCount) {
        const std::string message = filterText.empty() ? "No items" : "No matching items";
        if (itemGrid) {
            const int padding = UiTheme::scaled(gui, 12);
            const auto [width, height] =
                gui->getTextManager()->measureText(message, std::max(1, surface.w - padding * 2), "body");
            const int w = std::min(surface.w, width + padding * 2);
            const int h = std::min(surface.h, height + padding);
            loc = CUtil::rect(surface.x + (surface.w - w) / 2, surface.y + (surface.h - h) / 2, w, h);
            UiTheme::paper(gui, *loc);
        }
        gui->getTextManager()->drawTextStyled(message, loc, "body", UiTheme::Muted, true);
    }
}

bool CListView::keyboardEvent(std::shared_ptr<CGui> gui, SDL_EventType type, SDL_Keycode key) {
    if (!gui || !gui->isFocused(this) || type != SDL_EVENT_KEY_DOWN)
        return false;
    if (searchable && key == SDLK_SLASH) {
        searching = true;
        textInputLease = fn::sdl::TextInputLease::acquire(gui->getWindow());
        return true;
    }
    if (searching && key == SDLK_ESCAPE) {
        searching = false;
        filterText.clear();
        shift = 0;
        refreshAll();
        textInputLease.reset();
        return true;
    }
    if (searching && key == SDLK_BACKSPACE) {
        if (!filterText.empty()) {
            auto size = filterText.size() - 1;
            while (size > 0 && (static_cast<unsigned char>(filterText[size]) & 0xc0) == 0x80)
                --size;
            filterText.resize(size);
            shift = 0;
            focusedIndex = -1;
            refreshAll();
        }
        return true;
    }
    const auto index = calculateIndices(gui);
    const auto &items = index->items;
    const int count = index->typeCount;
    if (!count)
        return key != SDLK_ESCAPE;
    int next = std::max(0, focusedIndex);
    if (key == SDLK_RIGHT || key == SDLK_DOWN)
        next = focusedIndex < 0 ? 0 : next + (key == SDLK_RIGHT ? 1 : getSizeX(gui));
    else if (key == SDLK_LEFT || key == SDLK_UP)
        next -= key == SDLK_LEFT ? 1 : getSizeX(gui);
    else if (key == SDLK_PAGEUP)
        next -= getVisibleItemSlots(gui, count);
    else if (key == SDLK_PAGEDOWN)
        next += getVisibleItemSlots(gui, count);
    else if (key == SDLK_HOME)
        next = 0;
    else if (key == SDLK_END)
        next = count - 1;
    else if (key != SDLK_RETURN && key != SDLK_KP_ENTER && key != SDLK_SPACE)
        return false;
    focusedIndex = std::clamp(next, 0, count - 1);
    const int stride = itemGrid ? getSizeX(gui) : 1;
    const int visible = getVisibleItemSlots(gui, count);
    if (focusedIndex < shift)
        shift = focusedIndex / stride * stride;
    if (focusedIndex >= shift + visible)
        shift = (focusedIndex / stride + 1) * stride - visible;
    clampShift(gui, count);
    updatePaging(gui, count);
    if (auto found = items.find(focusedIndex); found != items.end())
        invokeCallback(gui, focusedIndex, found->second);
    refreshAll();
    return true;
}

bool CListView::textInput(std::shared_ptr<CGui> gui, const std::string &text) {
    if (!searchable || !searching || !gui->isFocused(this))
        return false;
    if (text != "/" && filterText.size() + text.size() <= 128)
        filterText += text;
    shift = 0;
    focusedIndex = -1;
    refreshAll();
    return true;
}

bool CListView::mouseMotionEvent(std::shared_ptr<CGui> gui, SDL_EventType, int x, int y, int, int) {
    int index = -1;
    std::shared_ptr<CGameObject> object;
    if (!tryGetClickedObject(gui, x, y, index, object) || !object)
        return false;
    auto rect = getLayout()->getRect(ptr<CGameGraphicsObject>());
    gui->previewObject(ptr<CGameGraphicsObject>(), object, rect->x + x, rect->y + y);
    return true;
}

bool CListView::mouseWheelEvent(std::shared_ptr<CGui> gui, SDL_EventType type, int x, int y, int wheelX, int wheelY) {
    doShift(gui, -wheelY * getSizeX(gui));
    return true;
}

bool CListView::mouseEvent(std::shared_ptr<CGui> gui, SDL_EventType type, int button, int x, int y) {
    if (type == SDL_EVENT_MOUSE_BUTTON_UP && button == SDL_BUTTON_LEFT && gui && gui->hasDragSession()) {
        auto self = this->ptr<CListView>();
        const auto generation = gui->dragSessionGeneration;
        int index = -1;
        std::shared_ptr<CGameObject> object;
        const bool hitObject = tryGetClickedObject(gui, x, y, index, object, hasTargetDragCallbacks());
        const auto *session = gui->getDragSession();
        if (!session || generation != gui->dragSessionGeneration)
            return true;
        auto sourceList = vstd::cast<CListView>(session->sourceWidget.lock());
        if (sourceList == self) {
            if (!session->canceled && dragMoved(*session) && hitObject && hasTargetDragCallbacks()) {
                return runDropCallbacks(gui, index, object, sourceList, session->sourceIndex, session->payload);
            }
            if (session->sourceCallbackDeferred && !session->canceled && !dragMoved(*session) && hitObject) {
                invokeCallback(gui, index, object);
            } else if ((session->canceled || dragMoved(*session)) && !session->acceptedTarget.lock()) {
                invokeDragCancel(gui, session->sourceIndex, session->payload);
            }
            return true;
        }
        // Drop contract (#627): a moved cross-list release is ONLY ever a drop. It is
        // resolved exclusively through the dedicated dragValidate/drop callbacks, which
        // operate on the exact dragged payload carried by the drag session. It must
        // never fall back to the ordinary click callback with the target-cell object:
        // that re-enters selection-state click flows, which can mutate a different item
        // than the one the user actually dragged (e.g. equip the selected item instead
        // of the dragged one). A list without target drop callbacks is not a drop
        // target, so the gesture cancels and ownership stays unchanged.
        if (!session->canceled && dragMoved(*session) && hitObject && hasTargetDragCallbacks()) {
            return runDropCallbacks(gui, index, object, sourceList, session->sourceIndex, session->payload);
        }
        if (sourceList) {
            sourceList->notifySourceDragCancel(gui, session->sourceIndex, session->payload);
        }
        // This whole branch runs only while a drag session is live (see the guard above), so the
        // release terminates a gesture the drag machinery owns — consume it, exactly as the
        // sourceIsSelf branch does. A below-threshold release is a click, not a drop: it performs
        // no drop/validate (handled above) but must still be consumed rather than leak to other
        // handlers. Before the click-vs-drag threshold, sub-pixel motion counted as a drag and this
        // release was already consumed; preserve that.
        return true;
    }
    if (type != SDL_EVENT_MOUSE_BUTTON_DOWN || (button != SDL_BUTTON_LEFT && button != SDL_BUTTON_RIGHT)) {
        return true;
    }
    int index = -1;
    std::shared_ptr<CGameObject> object;
    if (!tryGetClickedObject(gui, x, y, index, object)) {
        return button != SDL_BUTTON_RIGHT;
    }
    if (gui)
        gui->focusWidget(ptr<CGameGraphicsObject>());
    focusedIndex = index;
    if (button == SDL_BUTTON_RIGHT) {
        if (invokeRightClickCallback(gui, index, object))
            return true;
        if (object && gui && gui->getGame()) {
            auto rect = getLayout()->getRect(ptr<CGameGraphicsObject>());
            gui->getGame()->getGuiHandler()->showTooltip(CTooltipHandler::buildTooltip(object), rect->x + x,
                                                         rect->y + y);
            return true;
        }
        return false;
    }
    // Command/interaction lists are non-draggable: a left mouse-down must never start a
    // drag session or capture the pointer; it only runs the normal click callback so
    // pointer motion never suppresses the click and first/second click semantics hold.
    if (!dragEnabled) {
        invokeCallback(gui, index, object);
        return true;
    }
    if (gui && !dragStart.empty()) {
        if (invokeDragStart(gui, index, object)) {
            auto rect = getLayout() ? getLayout()->getRect(this->ptr<CGameGraphicsObject>()) : CUtil::rect(0, 0, 0, 0);
            auto self = this->ptr<CListView>();
            gui->startDragSession(self, object, index, rect->x + x, rect->y + y, true);
            gui->capturePointer(self);
        } else {
            invokeCallback(gui, index, object);
        }
        return true;
    }
    if (gui) {
        auto rect = getLayout() ? getLayout()->getRect(this->ptr<CGameGraphicsObject>()) : CUtil::rect(0, 0, 0, 0);
        auto self = this->ptr<CListView>();
        gui->startDragSession(self, object, index, rect->x + x, rect->y + y);
        gui->capturePointer(self);
    }
    invokeCallback(gui, index, object);
    return true;
}

void CListView::doShift(const std::shared_ptr<CGui> &gui, int val) {
    const int itemTypeCount = getItemTypesCount(gui);
    clampShift(gui, itemTypeCount);
    shift += val;
    clampShift(gui, itemTypeCount);
    updatePaging(gui, itemTypeCount);
    refreshAll();
}

void CListView::pagePrevious(std::shared_ptr<CGui> gui) { doShift(gui, -getCellCount(gui)); }

void CListView::pageNext(std::shared_ptr<CGui> gui) { doShift(gui, getCellCount(gui)); }

void CListView::updatePaging(const std::shared_ptr<CGui> &gui, int itemCount) {
    if (!gui || !gui->getGame() || !isAttachedToGui(gui))
        return;
    const bool paging = usesExternalPager() && isOversizedForCount(gui, itemCount);
    if (paging && !previousPageButton) {
        previousPageButton = gui->getGame()->createObject<CButton>();
        nextPageButton = gui->getGame()->createObject<CButton>();
        previousPageButton->setText("Previous");
        nextPageButton->setText("Next");
        previousPageButton->setClick("pagePrevious");
        nextPageButton->setClick("pageNext");
        for (const auto &button : {previousPageButton, nextPageButton}) {
            button->setLayout(std::make_shared<CLayout>());
            button->setPriority(10);
            addChild(button);
        }
    }
    if (!previousPageButton)
        return;
    previousPageButton->setRuntimeHidden(!paging);
    nextPageButton->setRuntimeHidden(!paging);
    if (!paging)
        return;
    const auto rect = getLayout()->getRect(ptr<CGameGraphicsObject>());
    const int gap = UiTheme::scaled(gui, 8);
    const int width = std::max(1, (rect->w - gap) / 2);
    const int height =
        std::max(UiTheme::scaled(gui, 40),
                 gui->getTextManager()->measureText("Previous", 0, "body").second + UiTheme::scaled(gui, 16));
    previousPageButton->getLayout()->setRect(0, rect->h + gap / 2, width, height);
    nextPageButton->getLayout()->setRect(width + gap, rect->h + gap / 2, width, height);
    previousPageButton->setEnabled(shift > 0);
    nextPageButton->setEnabled(shift < getMaxShift(gui, itemCount));
}

int CListView::shiftIndex(const std::shared_ptr<CGui> &gui, int arg, int itemTypeCount) {
    clampShift(gui, itemTypeCount);
    if (!isOversizedForCount(gui, itemTypeCount)) {
        return arg;
    }
    if (usesExternalPager())
        return arg + shift;
    return arg > getLeftArrowIndex(gui) ? arg + shift - 1 : arg + shift;
}

int CListView::getRightArrowIndex(const std::shared_ptr<CGui> &gui) { return getSizeX(gui) * getSizeY(gui) - 1; }

int CListView::getLeftArrowIndex(const std::shared_ptr<CGui> &gui) { return getSizeX(gui) * (getSizeY(gui) - 1); }

void CListView::invalidateCollectionIndex() {
    ++indexRevision;
    collectionIndex.reset();
}

bool CListView::collectionIndexIsCurrent(const std::shared_ptr<const CollectionIndex> &index,
                                         const std::shared_ptr<CGui> &gui) {
    if (!index || !gui || index->revision != indexRevision || index->gui.lock() != gui)
        return false;
    const auto indexedParent = index->parent.lock();
    if (!canInvokeParentCallback(gui, indexedParent) || indexedParent != getParent())
        return false;
    const auto game = gui->getGame();
    const auto map = game ? game->getMap() : nullptr;
    return index->game.lock() == game && index->map.lock() == map &&
           index->player.lock() == (map ? map->getAssignedPlayer() : nullptr);
}

std::shared_ptr<const CListView::CollectionIndex> CListView::calculateIndices(const std::shared_ptr<CGui> &gui) {
    static const auto empty = std::make_shared<const CollectionIndex>();
    if (collectionBuildDepth != 0)
        return empty;
    CollectionScope collecting(collectionBuildDepth);
    if (collectionRefreshDepth == 0)
        refreshSubscriptions();
    const auto parent = getParent();
    if (!canInvokeParentCallback(gui, parent) || collection.empty()) {
        invalidateCollectionIndex();
        return empty;
    }
    const bool subscribed =
        !refreshSubscriptionTarget.expired() &&
        (!subscribedRefreshEvent.empty() || subscribedRefreshOnPropertyChanged ||
         std::any_of(subscribedRefreshProperties.begin(), subscribedRefreshProperties.end(),
                     [this](const auto &name) { return !name.empty() && shouldRefreshForProperty(name); }));
    const bool retain = collectionRefreshDepth != 0 || subscribed;
    if (retain && collectionIndexIsCurrent(collectionIndex, gui))
        return collectionIndex;
    if (!retain)
        collectionIndex.reset();

    auto index = std::make_shared<CollectionIndex>();
    index->revision = indexRevision;
    index->parent = parent;
    index->gui = gui;
    const auto game = gui->getGame();
    const auto map = game ? game->getMap() : nullptr;
    index->game = game;
    index->map = map;
    index->player = map ? map->getAssignedPlayer() : nullptr;
    const auto values = invokeCollection(gui);
    if (!values || !collectionIndexIsCurrent(index, gui))
        return empty;

    ++indexBuildCount;
    indexedItemVisits += values->size();
    index->items.reserve(values->size());
    if (grouping) {
        auto reduced = vstd::functional::map_reduce<std::string>(
            *values, [](const auto &object) { return object ? object->getTypeId() : std::string(); });
        for (const auto &[type, objects] : reduced) {
            for (const auto &object : objects)
                index->items.emplace(index->typeCount, object);
            ++index->typeCount;
        }
    } else {
        for (const auto &object : *values)
            index->items.emplace(index->typeCount++, object);
    }
    if (retain)
        collectionIndex = index;
    return index;
}

std::shared_ptr<SDL_Rect> CListView::calculateIndexPosition(const std::shared_ptr<CGui> &gui,
                                                            const std::shared_ptr<SDL_Rect> &loc, int index) {
    const int cell = getCellSize(gui);
    const int width = rows ? loc->w : cell;
    return CUtil::rect(width * (index % getSizeX(gui)) + loc->x, cell * (index / getSizeX(gui)) + loc->y, width, cell);
}

bool CListView::isOversized(const std::shared_ptr<CGui> &gui) {
    const int itemTypeCount = getItemTypesCount(gui);
    clampShift(gui, itemTypeCount);
    return isOversizedForCount(gui, itemTypeCount);
}

int CListView::getItemTypesCount(const std::shared_ptr<CGui> &gui) { return calculateIndices(gui)->typeCount; }

// TODO: sizes should be calculated dynamically based on preferences
int CListView::getSizeX(std::shared_ptr<CGui> gui) {
    if (rows)
        return 1;
    const int safeTileSize = getCellSize(gui);
    return xPrefferedSize != -1 ? std::clamp(xPrefferedSize, 1, 128)
                                : std::max(1, getLayout()->getRect(this->ptr<CListView>())->w / safeTileSize);
}

// TODO: sizes should be calculated dynamically based on preferences
int CListView::getSizeY(std::shared_ptr<CGui> gui) {
    const int safeTileSize = getCellSize(gui);
    if (rows)
        return std::max(1, getLayout()->getRect(ptr<CGameGraphicsObject>())->h / safeTileSize);
    return yPrefferedSize != -1 ? std::clamp(yPrefferedSize, 1, 128)
                                : std::max(1, getLayout()->getRect(this->ptr<CListView>())->h / safeTileSize);
}

int CListView::getCellCount(const std::shared_ptr<CGui> &gui) { return std::max(1, getSizeX(gui) * getSizeY(gui)); }

bool CListView::isOversizedForCount(const std::shared_ptr<CGui> &gui, int itemTypeCount) {
    return allowOversize && itemTypeCount > getCellCount(gui);
}

int CListView::getVisibleItemSlots(const std::shared_ptr<CGui> &gui, int itemTypeCount) {
    if (usesExternalPager() || !isOversizedForCount(gui, itemTypeCount)) {
        return getCellCount(gui);
    }
    return std::max(1, getCellCount(gui) - 2);
}

int CListView::getMaxShift(const std::shared_ptr<CGui> &gui, int itemTypeCount) {
    if (!isOversizedForCount(gui, itemTypeCount)) {
        return 0;
    }
    const int visible = getVisibleItemSlots(gui, itemTypeCount);
    if (itemGrid)
        return (itemTypeCount - 1) / visible * visible;
    return std::max(0, itemTypeCount - visible);
}

void CListView::clampShift(const std::shared_ptr<CGui> &gui, int itemTypeCount) {
    shift = std::clamp(shift, 0, getMaxShift(gui, itemTypeCount));
    if (itemGrid && shift > 0)
        shift -= shift % getSizeX(gui);
}

CListView::collection_pointer CListView::invokeCollection(std::shared_ptr<CGui> gui) {
    auto parent = getParent();
    if (!canInvokeParentCallback(gui, parent) || collection.empty()) {
        return std::make_shared<CListView::collection_type>();
    }
    try {
        auto result =
            parent->meta()->invoke_method<CListView::collection_pointer, CGameGraphicsObject, std::shared_ptr<CGui>>(
                collection, vstd::cast<CGameGraphicsObject>(parent), gui);
        if (!searchable || filterText.empty())
            return result;
        auto matches = std::make_shared<collection_type>();
        auto lower = [](std::string value) {
            std::transform(value.begin(), value.end(), value.begin(), [](unsigned char c) { return std::tolower(c); });
            return value;
        };
        auto needle = lower(filterText);
        for (const auto &item : *result) {
            if (item && lower(listObjectLabel(item) + " " + item->getDescription()).find(needle) != std::string::npos)
                matches->push_back(item);
        }
        return matches;
    } catch (const std::exception &e) {
        vstd::logger::warning("Ignoring list collection callback failure:", collection, "on", parent->getType(),
                              e.what());
        return std::make_shared<CListView::collection_type>();
    }
}

void CListView::invokeCallback(std::shared_ptr<CGui> gui, int i, std::shared_ptr<CGameObject> object) {
    auto parent = getParent();
    invokeListCallback<void>(parent, gui, i, object, callback,
                             "Ignoring list callback failure:", canInvokeParentCallback(gui, parent));
}

bool CListView::invokeRightClickCallback(std::shared_ptr<CGui> gui, int i, std::shared_ptr<CGameObject> object) {
    auto parent = getParent();
    return invokeListCallback<bool>(
        parent, gui, i, object, rightClickCallback,
        "Ignoring list right-click callback failure:", canInvokeParentCallback(gui, parent));
}

auto CListView::getArrowCallback(bool left) {
    std::weak_ptr<CListView> weakSelf = this->ptr<CListView>();
    return [weakSelf, left](std::shared_ptr<CGui> gui, SDL_EventType type, int button, int, int) {
        auto self = weakSelf.lock();
        if (self && self->isAttachedToGui(gui) && type == SDL_EVENT_MOUSE_BUTTON_DOWN && button == SDL_BUTTON_LEFT) {
            self->doShift(gui, left ? -1 : 1);
        }
        return true;
    };
}

bool CListView::invokeSelect(std::shared_ptr<CGui> gui, int i, std::shared_ptr<CGameObject> object) {
    auto parent = getParent();
    return invokeListCallback<bool>(parent, gui, i, object, select,
                                    "Ignoring list select callback failure:", canInvokeParentCallback(gui, parent));
}

bool CListView::invokeDragStart(std::shared_ptr<CGui> gui, int i, std::shared_ptr<CGameObject> object) {
    auto parent = getParent();
    return invokeListCallback<bool>(parent, gui, i, object, dragStart,
                                    "Ignoring list drag-start callback failure:", canInvokeParentCallback(gui, parent),
                                    true);
}

bool CListView::invokeDragValidate(std::shared_ptr<CGui> gui, int i, std::shared_ptr<CGameObject> object) {
    auto parent = getParent();
    return invokeListCallback<bool>(
        parent, gui, i, object, dragValidate,
        "Ignoring list drag-validate callback failure:", canInvokeParentCallback(gui, parent), true);
}

void CListView::invokeDrop(std::shared_ptr<CGui> gui, int i, std::shared_ptr<CGameObject> object) {
    auto parent = getParent();
    invokeListCallback<void>(parent, gui, i, object, drop,
                             "Ignoring list drop callback failure:", canInvokeParentCallback(gui, parent));
}

void CListView::invokeDragCancel(std::shared_ptr<CGui> gui, int i, std::shared_ptr<CGameObject> object) {
    auto parent = getParent();
    invokeListCallback<void>(parent, gui, i, object, dragCancel,
                             "Ignoring list drag-cancel callback failure:", canInvokeParentCallback(gui, parent));
}

bool CListView::canInvokeParentCallback(const std::shared_ptr<CGui> &gui,
                                        const std::shared_ptr<CGameGraphicsObject> &parent) {
    return parent && isAttachedToGui(gui) && parent->isAttachedToGui(gui);
}

bool CListView::tryGetClickedObject(std::shared_ptr<CGui> gui, int x, int y, int &index,
                                    std::shared_ptr<CGameObject> &object, bool allowEmptyCell) {
    const auto snapshot = calculateIndices(gui);
    if (!collectionIndexIsCurrent(snapshot, gui))
        return false;
    const int itemTypeCount = snapshot->typeCount;
    clampShift(gui, itemTypeCount);
    const int safeTileSize = getCellSize(gui);
    if (x < 0 || y < 0) {
        return false;
    }
    int xIndex = rows ? 0 : x / safeTileSize;
    int yIndex = y / safeTileSize;
    if (xIndex < 0 || yIndex < 0 || xIndex >= getSizeX(gui) || yIndex >= getSizeY(gui)) {
        return false;
    }
    index = shiftIndex(gui, xIndex + (yIndex * getSizeX(gui)), itemTypeCount);
    const auto &indexedCollection = snapshot->items;
    if (!vstd::ctn(indexedCollection, index)) {
        if (allowEmptyCell && (showEmpty || itemGrid) && !isOversizedForCount(gui, itemTypeCount)) {
            object = nullptr;
            return true;
        }
        return false;
    }
    object = indexedCollection.find(index)->second;
    return true;
}

bool CListView::hasSourceDragCallbacks() const { return !dragStart.empty(); }

bool CListView::hasTargetDragCallbacks() const { return !dragValidate.empty() || !drop.empty(); }

bool CListView::runDropCallbacks(std::shared_ptr<CGui> gui, int i, std::shared_ptr<CGameObject> object,
                                 const std::shared_ptr<CListView> &sourceList, int sourceIndex,
                                 std::shared_ptr<CGameObject> sourceObject) {
    const auto generation = gui->dragSessionGeneration;
    const bool allowed = invokeDragValidate(gui, i, object);
    const auto *session = gui->getDragSession();
    if (!session || generation != gui->dragSessionGeneration)
        return true;
    if (!allowed || session->canceled) {
        if (sourceList) {
            sourceList->notifySourceDragCancel(gui, sourceIndex, sourceObject);
        }
        return false;
    }
    invokeDrop(gui, i, object);
    if (const auto *current = gui->getDragSession();
        current && generation == gui->dragSessionGeneration && !current->canceled) {
        gui->acceptDragSession(this->ptr<CListView>());
    }
    return true;
}

void CListView::notifySourceDragCancel(std::shared_ptr<CGui> gui, int sourceIndex,
                                       std::shared_ptr<CGameObject> sourceObject) {
    invokeDragCancel(gui, sourceIndex, sourceObject);
}

std::list<std::shared_ptr<CGameGraphicsObject>> CListView::getProxiedObjects(std::shared_ptr<CGui> gui, int x, int y) {
    std::list<std::shared_ptr<CGameGraphicsObject>> return_val;
    if (!isAttachedToGui(gui) || !gui->getGame()) {
        return return_val;
    }
    const auto snapshot = calculateIndices(gui);
    if (!collectionIndexIsCurrent(snapshot, gui))
        return return_val;
    const auto &indexedCollection = snapshot->items;
    const int itemTypeCount = snapshot->typeCount;
    clampShift(gui, itemTypeCount);
    int i = getSizeX(gui) * y + x;
    const bool inlineArrows = !usesExternalPager() && isOversizedForCount(gui, itemTypeCount);
    if (inlineArrows && i == getLeftArrowIndex(gui)) {
        return_val.push_back(CAnimationProvider::getAnimation(gui->getGame(), "images/arrows/left")
                                 ->withCallback(getArrowCallback(true)));
    } else if (inlineArrows && i == getRightArrowIndex(gui)) {
        return_val.push_back(CAnimationProvider::getAnimation(gui->getGame(), "images/arrows/right")
                                 ->withCallback(getArrowCallback(false)));
    } else {
        int itemIndex = shiftIndex(gui, i, itemTypeCount);

        bool isItemPresent = vstd::ctn(indexedCollection, itemIndex) && indexedCollection.find(itemIndex)->second;

        if (!itemGrid && (isItemPresent || showEmpty)) {
            addItemBox(gui, return_val);
        }
        if (isItemPresent) {
            addItem(gui, return_val, indexedCollection, itemIndex);
        }
        if (invokeSelect(gui, itemIndex, isItemPresent ? indexedCollection.find(itemIndex)->second : nullptr)) {
            addSelectionBox(gui, return_val);
        }
        if (indexedCollection.count(itemIndex) > 1) {
            if (!rows)
                addCountBox(gui, indexedCollection.count(itemIndex), return_val);
        }
        if (rows && (isItemPresent || showEmpty)) {
            auto label = gui->getGame()->createObject<CTextWidget>();
            std::string text = listObjectLabel(isItemPresent ? indexedCollection.find(itemIndex)->second : nullptr);
            if (collection == "equippedCollection") {
                auto slots = gui->getGame()->getSlotConfiguration()->getConfiguration();
                auto key = std::to_string(itemIndex);
                const auto map = gui->getGame()->getMap();
                const auto player = map ? map->getPlayer() : nullptr;
                if (!isItemPresent && player) {
                    for (const auto &[slot, equipped] : player->getEquipped()) {
                        if (equipped && slot != key && equipped->getCoveredSlots().contains(key)) {
                            text = "Covered by " + equipped->getLabel();
                            break;
                        }
                    }
                }
                if (slots.count(key))
                    text = CTooltipHandler::getSlotLabel(slots.at(key)->getSlotName()) + "\n" + text;
            }
            const auto count = indexedCollection.count(itemIndex);
            if (count > 1)
                text += " ×" + std::to_string(count);
            label->setText(text);
            label->setCentered(false);
            label->setTextRole("body");
            auto layout = std::make_shared<CLayout>();
            layout->setX(std::to_string(getCellSize(gui) + 8));
            layout->setY("4");
            const auto rect = getLayout()->getRect(ptr<CGameGraphicsObject>());
            layout->setW(std::to_string(std::max(1, rect->w - getCellSize(gui) - 16)));
            layout->setH(std::to_string(getCellSize(gui) - 8));
            label->setLayout(layout);
            label->setPriority(5);
            return_val.push_back(label);
        }
    }
    return collectionIndexIsCurrent(snapshot, gui) ? return_val : std::list<std::shared_ptr<CGameGraphicsObject>>{};
}

void CListView::addCountBox(const std::shared_ptr<CGui> &gui, int count,
                            std::list<std::shared_ptr<CGameGraphicsObject>> &return_val) const {
    if (itemGrid) {
        auto badge = std::make_shared<StackCount>();
        badge->setGame(gui->getGame());
        badge->setText(vstd::str(count));
        badge->setTextRole("small");
        const auto [width, height] = gui->getTextManager()->measureText(badge->getText(), 0, "small");
        const int edge = getCellSize(gui);
        const int margin = std::min(edge / 8, UiTheme::scaled(gui, 6));
        const int available = std::max(1, edge - margin * 2);
        const int w = std::min(available, width + UiTheme::scaled(gui, 12));
        const int h = std::min(available, height + UiTheme::scaled(gui, 2));
        auto layout = std::make_shared<CLayout>();
        layout->setRect(edge - margin - w, edge - margin - h, w, h);
        badge->setLayout(layout);
        badge->setPriority(4);
        return_val.push_back(badge);
        return;
    }
    auto countBox = gui->getGame()->getObjectHandler()->createObject<CTextWidget>(gui->getGame());
    countBox->setText(vstd::str(count));
    auto layout = gui->getGame()->getObjectHandler()->createObject<CLayout>(gui->getGame());
    layout->setHorizontal("LEFT");
    layout->setVertical("UP");
    layout->setW("25%");
    layout->setH("25%");
    countBox->setLayout(layout);
    countBox->setPriority(4);
    return_val.push_back(countBox);
}

void CListView::addSelectionBox(const std::shared_ptr<CGui> &gui,
                                std::list<std::shared_ptr<CGameGraphicsObject>> &return_val) const {
    auto selectionBox = gui->getGame()->getObjectHandler()->createObject<CSelectionBox>(gui->getGame());
    if (itemGrid)
        selectionBox->setBoolProperty("gridSlot", true);
    selectionBox->setThickness(5);
    selectionBox->setPriority(3);
    return_val.push_back(selectionBox);
}

void CListView::addItem(const std::shared_ptr<CGui> &gui, std::list<std::shared_ptr<CGameGraphicsObject>> &return_val,
                        const std::unordered_multimap<int, std::shared_ptr<CGameObject>> &indexedCollection,
                        int itemIndex) {
    std::weak_ptr<CListView> weakSelf = ptr<CListView>();
    auto object = indexedCollection.find(itemIndex)->second;
    auto itemAnimation = createListItemAnimation(gui, object);
    std::weak_ptr<CGameGraphicsObject> sourceGraphic = itemAnimation;
    std::shared_ptr<CGameGraphicsObject> objectGraphic =
        itemAnimation->withCallback([weakSelf, sourceGraphic, itemIndex,
                                     object](std::shared_ptr<CGui> gui, SDL_EventType type, int button, int x, int y) {
            if (type != SDL_EVENT_MOUSE_BUTTON_DOWN) {
                return false;
            }
            auto self = weakSelf.lock();
            if (!self || !self->isAttachedToGui(gui)) {
                return true;
            }
            if (button == SDL_BUTTON_LEFT) {
                // A visible grid icon and its wooden rim share the list's current hit test and payload.
                // The icon callback can outlive a change of stack, page or panel.
                if (auto source = sourceGraphic.lock(); self->itemGrid && source && source->getParent())
                    return false;
                gui->focusWidget(self);
                self->focusedIndex = itemIndex;
                const bool deferSourceCallback = self->invokeSelect(gui, itemIndex, object);
                // Command/interaction lists are non-draggable: never start a drag session,
                // capture the pointer, or defer the source callback. The normal click
                // callback always fires so first-click-select / second-click-confirm works.
                if (!self->dragEnabled) {
                    self->invokeCallback(gui, itemIndex, object);
                    return true;
                }
                bool dragStarted = false;
                if (auto source = sourceGraphic.lock()) {
                    auto rect = source->getLayout() ? source->getLayout()->getRect(source) : CUtil::rect(0, 0, 0, 0);
                    if (self->hasSourceDragCallbacks()) {
                        if (self->invokeDragStart(gui, itemIndex, object)) {
                            gui->startDragSession(self, object, itemIndex, rect->x + x, rect->y + y, true);
                            gui->capturePointer(self);
                            dragStarted = gui->hasDragSession();
                        }
                    } else {
                        gui->startDragSession(self, object, itemIndex, rect->x + x, rect->y + y, deferSourceCallback);
                        gui->capturePointer(self);
                        dragStarted = gui->hasDragSession();
                    }
                }
                if ((!self->hasSourceDragCallbacks() && !deferSourceCallback) || !dragStarted) {
                    self->invokeCallback(gui, itemIndex, object);
                }
                return true;
            }
            if (button == SDL_BUTTON_RIGHT) {
                return self->invokeRightClickCallback(gui, itemIndex, object);
            }
            return false;
        });
    objectGraphic->setPriority(2);
    if (rows || itemGrid) {
        auto iconLayout = std::make_shared<CLayout>();
        const int cell = getCellSize(gui);
        const int inset = rows ? 6 : cell / 7;
        const int edge = std::max(1, cell - inset * 2);
        iconLayout->setRect(inset, inset, edge, edge);
        objectGraphic->setLayout(iconLayout);
    }
    return_val.push_back(objectGraphic);
}

void CListView::addItemBox(const std::shared_ptr<CGui> &gui,
                           std::list<std::shared_ptr<CGameGraphicsObject>> &return_val) const {
    if (rows) {
        auto box = gui->getGame()->createObject<CButton>();
        box->setLayout(std::make_shared<CParentLayout>());
        box->setPriority(1);
        return_val.push_back(box);
        return;
    }
    std::shared_ptr<CAnimation> itemBox =
        CAnimationProvider::getAnimation(gui->getGame(), "images/item")
            ->withCallback([](std::shared_ptr<CGui>, SDL_EventType, int, int, int) { return false; });
    itemBox->setPriority(1);
    return_val.push_back(itemBox);
}

std::string CListView::getCollection() { return collection; }

void CListView::setCollection(std::string collection) {
    if (CListView::collection != collection) {
        CListView::collection = std::move(collection);
        invalidateCollectionIndex();
    }
}

std::string CListView::getCallback() { return callback; }

void CListView::setCallback(std::string callback) { CListView::callback = callback; }

std::string CListView::getRightClickCallback() { return rightClickCallback; }

void CListView::setRightClickCallback(std::string rightClickCallback) {
    CListView::rightClickCallback = rightClickCallback;
}

std::string CListView::getSelect() { return select; }

void CListView::setSelect(std::string select) { CListView::select = select; }

std::string CListView::getDragStart() { return dragStart; }

void CListView::setDragStart(std::string dragStart) { CListView::dragStart = dragStart; }

std::string CListView::getDragValidate() { return dragValidate; }

void CListView::setDragValidate(std::string dragValidate) { CListView::dragValidate = dragValidate; }

std::string CListView::getDrop() { return drop; }

void CListView::setDrop(std::string drop) { CListView::drop = drop; }

std::string CListView::getDragCancel() { return dragCancel; }

void CListView::setDragCancel(std::string dragCancel) { CListView::dragCancel = dragCancel; }

std::shared_ptr<CScript> CListView::getRefreshObject() { return refreshObject; }

void CListView::setRefreshObject(std::shared_ptr<CScript> refreshObject) {
    CListView::refreshObject = refreshObject;
    refreshSubscriptions();
}

std::string CListView::getRefreshEvent() { return refreshEvent; }

void CListView::setRefreshEvent(std::string refreshEvent) {
    CListView::refreshEvent = refreshEvent;
    refreshSubscriptions();
}

bool CListView::getRefreshOnPropertyChanged() { return refreshOnPropertyChanged; }

void CListView::setRefreshOnPropertyChanged(bool refreshOnPropertyChanged) {
    CListView::refreshOnPropertyChanged = refreshOnPropertyChanged;
    refreshSubscriptions();
}

std::set<std::string> CListView::getRefreshProperties() { return refreshProperties; }

void CListView::setRefreshProperties(std::set<std::string> refreshProperties) {
    CListView::refreshProperties = std::move(refreshProperties);
    refreshSubscriptions();
}

void CListView::initialize() {
    auto self = this->ptr<CListView>();
    gui_async::spawn(self, gui_async::whenReady(
                               std::weak_ptr(self),
                               [](const auto &self) {
                                   return self->getGui() != nullptr && self->getGui()->getGame() != nullptr &&
                                          self->getGui()->getGame()->getMap() != nullptr;
                               },
                               [](const auto &self) {
                                   self->refreshSubscriptions();
                                   self->refresh();
                               }));
}

void CListView::refresh() {
    if (itemGrid && getLayout()) {
        const auto bounds = getLayout()->getRect(ptr<CGameGraphicsObject>());
        gridLimit = std::min(bounds->w, bounds->h);
    }
    refreshSubscriptions();
    invalidateCollectionIndex();
    CollectionScope refreshing(collectionRefreshDepth);
    const auto before = proxyRefreshCount;
    CProxyTargetGraphicsObject::refresh();
    if (proxyRefreshCount == before)
        refreshAll();
    if (auto gui = getGui())
        updatePaging(gui, getItemTypesCount(gui));
}

void CListView::refreshAll() {
    refreshSubscriptions();
    invalidateCollectionIndex();
    ++proxyRefreshCount;
    CollectionScope refreshing(collectionRefreshDepth);
    CProxyTargetGraphicsObject::refreshAll();
}

void CListView::restoreViewState(const ViewState &state) {
    shift = std::max(0, state.offset);
    focusedIndex = state.focusedIndex;
    filterText = state.query;
    if (searching) {
        textInputLease.reset();
    }
    searching = false;
    refresh();
    if (auto gui = getGui()) {
        const int count = getItemTypesCount(gui);
        clampShift(gui, count);
        focusedIndex = std::clamp(focusedIndex, -1, std::max(-1, count - 1));
    }
}

void CListView::refreshFromRefreshEvent() { refreshFromSubscription(); }

void CListView::refreshFromPropertyChanged(std::string propertyName) {
    refreshSubscriptions();
    if (shouldRefreshForProperty(propertyName)) {
        refreshFromSubscription();
    }
}

void CListView::refreshFromPropertiesChanged(std::set<std::string> propertyNames) {
    refreshSubscriptions();
    bool shouldRefresh = refreshOnPropertyChanged;
    for (const auto &propertyName : propertyNames) {
        shouldRefresh = shouldRefresh || shouldRefreshForProperty(propertyName);
    }
    if (shouldRefresh) {
        refreshFromSubscription();
    }
}

void CListView::refreshFromPropertySpecificChanged() {
    refreshSubscriptions();
    refreshFromSubscription();
}

std::shared_ptr<CGameObject> CListView::resolveRefreshTarget() {
    if (!refreshObject) {
        return nullptr;
    }
    auto gui = getGui();
    if (!gui || !gui->getGame()) {
        return nullptr;
    }
    return refreshObject->invoke(gui->getGame(), this->ptr<CListView>());
}

void CListView::refreshSubscriptions() {
    auto refreshTarget = resolveRefreshTarget();
    auto subscribedTarget = refreshSubscriptionTarget.lock();
    if (subscribedTarget == refreshTarget && subscribedRefreshEvent == refreshEvent &&
        subscribedRefreshOnPropertyChanged == refreshOnPropertyChanged &&
        subscribedRefreshProperties == refreshProperties) {
        return;
    }

    invalidateCollectionIndex();
    disconnectRefreshSubscriptions();
    refreshSubscriptionTarget = refreshTarget;
    subscribedRefreshEvent = refreshEvent;
    subscribedRefreshOnPropertyChanged = refreshOnPropertyChanged;
    subscribedRefreshProperties = refreshProperties;
    connectRefreshSubscriptions(refreshTarget);
}

void CListView::disconnectRefreshSubscriptions() {
    auto refreshTarget = refreshSubscriptionTarget.lock();
    if (!refreshTarget) {
        return;
    }

    auto self = this->ptr<CListView>();
    if (!subscribedRefreshEvent.empty()) {
        refreshTarget->disconnect(subscribedRefreshEvent, self, "refreshFromRefreshEvent");
    }
    if (subscribedRefreshOnPropertyChanged) {
        refreshTarget->disconnect("propertyChanged", self, "refreshFromPropertyChanged");
    }
    if (subscribedRefreshOnPropertyChanged || !subscribedRefreshProperties.empty()) {
        refreshTarget->disconnect("propertiesChanged", self, "refreshFromPropertiesChanged");
    }
    if (!subscribedRefreshOnPropertyChanged) {
        for (const auto &propertyName : subscribedRefreshProperties) {
            if (!propertyName.empty() && !isCollidingRefreshProperty(propertyName)) {
                refreshTarget->disconnect(propertyName + "Changed", self, "refreshFromPropertySpecificChanged");
            }
        }
    }
}

void CListView::connectRefreshSubscriptions(const std::shared_ptr<CGameObject> &refreshTarget) {
    if (!refreshTarget) {
        return;
    }

    auto self = this->ptr<CListView>();
    if (!refreshEvent.empty()) {
        refreshTarget->connect(refreshEvent, self, "refreshFromRefreshEvent");
    }
    if (refreshOnPropertyChanged) {
        refreshTarget->connect("propertyChanged", self, "refreshFromPropertyChanged");
    }
    if (refreshOnPropertyChanged || !refreshProperties.empty()) {
        refreshTarget->connect("propertiesChanged", self, "refreshFromPropertiesChanged");
    }
    if (!refreshOnPropertyChanged) {
        for (const auto &propertyName : refreshProperties) {
            if (propertyName.empty()) {
                continue;
            }
            // Fail closed: a configured property whose "<name>Changed" channel collides
            // with a typed engine signal must NOT be wired through the property-specific
            // reflective dispatch, otherwise a benign list refresh config would subscribe
            // to (and could spoof / be spoofed by) a typed engine event. Skip + log; valid
            // configured properties still subscribe and refresh normally.
            if (isCollidingRefreshProperty(propertyName)) {
                vstd::logger::warning("Ignoring list refreshProperty colliding with typed engine signal:",
                                      propertyName + "Changed");
                continue;
            }
            refreshTarget->connect(propertyName + "Changed", self, "refreshFromPropertySpecificChanged");
        }
    }
}

bool CListView::isCollidingRefreshProperty(const std::string &propertyName) {
    return CGameObject::isReservedTypedSignalName(propertyName + "Changed");
}

void CListView::refreshFromSubscription() {
    invalidateCollectionIndex();
    if (refreshFromSubscriptionQueued) {
        return;
    }

    refreshFromSubscriptionQueued = true;
    std::weak_ptr<CListView> weakSelf = this->ptr<CListView>();
    try {
        gui_async::spawn(this->ptr<CListView>(), refreshFromSubscriptionAsync(weakSelf));
    } catch (...) {
        refreshFromSubscriptionQueued = false;
        throw;
    }
}

vstd::task<void> CListView::refreshFromSubscriptionAsync(std::weak_ptr<CListView> weakSelf) {
    try {
        co_await vstd::post(vstd::event_loop<>::instance());
    } catch (...) {
        if (auto self = weakSelf.lock()) {
            self->refreshFromSubscriptionQueued = false;
        }
        throw;
    }
    auto self = weakSelf.lock();
    if (!self) {
        co_return;
    }

    self->refreshFromSubscriptionQueued = false;
    auto gui = self->getGui();
    if (!self->isAttachedToGui(gui)) {
        co_return;
    }

    self->refreshSubscriptions();
    self->refresh();
}

bool CListView::shouldRefreshForProperty(const std::string &propertyName) const {
    if (refreshOnPropertyChanged) {
        return true;
    }
    // A configured property that collides with a typed engine signal name is rejected
    // fail-closed (it is never subscribed); do not let it drive a refresh via the
    // generic propertiesChanged path either.
    return refreshProperties.contains(propertyName) && !isCollidingRefreshProperty(propertyName);
}

int CListView::getXPrefferedSize() const { return xPrefferedSize; }

void CListView::setXPrefferedSize(int xPrefferedSize) { CListView::xPrefferedSize = xPrefferedSize; }

int CListView::getYPrefferedSize() const { return yPrefferedSize; }

void CListView::setYPrefferedSize(int yPrefferedSize) { CListView::yPrefferedSize = yPrefferedSize; }

int CListView::getTileSize() { return tileSize; }

int CListView::getCellSize(const std::shared_ptr<CGui> &gui) const {
    if (rows && gui)
        return std::max(UiTheme::scaled(gui, tileSize), static_cast<int>(std::lround(76 * gui->getTextScale())));
    if (itemGrid && gui) {
        const int edge = std::max(1, static_cast<int>(std::lround(tileSize * gui->getTextScale())));
        return gridLimit > 0 ? std::min(edge, gridLimit) : edge;
    }
    return std::max(1, tileSize);
}

void CListView::setTileSize(int _tileSize) { tileSize = std::clamp(_tileSize, 1, 512); }

bool CListView::getAllowOversize() { return allowOversize; }

void CListView::setAllowOversize(bool _allowOversize) { allowOversize = _allowOversize; }

bool CListView::getDragEnabled() { return dragEnabled; }

void CListView::setDragEnabled(bool _dragEnabled) { dragEnabled = _dragEnabled; }

bool CListView::getShowEmpty() { return showEmpty; }

void CListView::setShowEmpty(bool _showEmpty) { showEmpty = _showEmpty; }

bool CListView::getGrouping() { return grouping; }

void CListView::setGrouping(bool _grouping) {
    if (grouping != _grouping) {
        grouping = _grouping;
        invalidateCollectionIndex();
    }
}
