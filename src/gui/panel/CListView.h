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
#pragma once

#include "gui/object/CProxyTargetGraphicsObject.h"

class CProxyGraphicsObject;

class CScript;
class CButton;
class CMap;
class CPlayer;

class CListView : public CProxyTargetGraphicsObject {
    V_META(CListView, CProxyTargetGraphicsObject,
           V_PROPERTY(CListView, std::string, collection, getCollection, setCollection),
           V_PROPERTY(CListView, std::string, select, getSelect, setSelect),
           V_PROPERTY(CListView, std::string, callback, getCallback, setCallback),
           V_PROPERTY(CListView, std::string, rightClickCallback, getRightClickCallback, setRightClickCallback),
           V_PROPERTY(CListView, std::string, dragStart, getDragStart, setDragStart),
           V_PROPERTY(CListView, std::string, dragValidate, getDragValidate, setDragValidate),
           V_PROPERTY(CListView, std::string, drop, getDrop, setDrop),
           V_PROPERTY(CListView, std::string, dragCancel, getDragCancel, setDragCancel),
           V_PROPERTY(CListView, std::shared_ptr<CScript>, refreshObject, getRefreshObject, setRefreshObject),
           V_PROPERTY(CListView, std::string, refreshEvent, getRefreshEvent, setRefreshEvent),
           V_PROPERTY(CListView, bool, refreshOnPropertyChanged, getRefreshOnPropertyChanged,
                      setRefreshOnPropertyChanged),
           V_PROPERTY(CListView, std::set<std::string>, refreshProperties, getRefreshProperties, setRefreshProperties),
           V_PROPERTY(CListView, int, xPrefferedSize, getXPrefferedSize, setXPrefferedSize),
           V_PROPERTY(CListView, int, yPrefferedSize, getYPrefferedSize, setYPrefferedSize),
           V_PROPERTY(CListView, int, tileSize, getTileSize, setTileSize),
           V_PROPERTY(CListView, bool, allowOversize, getAllowOversize, setAllowOversize),
           V_PROPERTY(CListView, bool, dragEnabled, getDragEnabled, setDragEnabled),
           V_PROPERTY(CListView, bool, showEmpty, getShowEmpty, setShowEmpty),
           V_PROPERTY(CListView, bool, grouping, getGrouping, setGrouping), V_METHOD(CListView, initialize),
           V_PROPERTY(CListView, bool, searchable, getSearchable, setSearchable),
           V_PROPERTY(CListView, bool, rows, getRows, setRows),
           V_PROPERTY(CListView, bool, itemGrid, getItemGrid, setItemGrid),
           V_METHOD(CListView, pagePrevious, void, std::shared_ptr<CGui>),
           V_METHOD(CListView, pageNext, void, std::shared_ptr<CGui>), V_METHOD(CListView, refreshFromRefreshEvent),
           V_METHOD(CListView, refreshFromPropertyChanged, void, std::string),
           V_METHOD(CListView, refreshFromPropertiesChanged, void, std::set<std::string>),
           V_METHOD(CListView, refreshFromPropertySpecificChanged))

    std::string collection;

    std::string callback;

    std::string rightClickCallback;

    std::string select;

    std::string dragStart;

    std::string dragValidate;

    std::string drop;

    std::string dragCancel;

    std::shared_ptr<CScript> refreshObject;

  public:
    typedef vstd::list<std::shared_ptr<CGameObject>> collection_type;
    typedef std::shared_ptr<collection_type> collection_pointer;

    typedef std::set<std::shared_ptr<CGameGraphicsObject>> children_type;
    typedef std::shared_ptr<children_type> children_pointer;

    std::shared_ptr<CScript> getRefreshObject();

    void setRefreshObject(std::shared_ptr<CScript> refreshObject);

    std::string getRefreshEvent();

    void setRefreshEvent(std::string refreshEvent);

    bool getRefreshOnPropertyChanged();

    void setRefreshOnPropertyChanged(bool refreshOnPropertyChanged);

    std::set<std::string> getRefreshProperties();

    void setRefreshProperties(std::set<std::string> refreshProperties);

    void initialize();

    void refresh() override;

    void refreshAll() override;

    std::size_t getIndexBuildCountForTesting() const { return indexBuildCount; }

    std::size_t getIndexedItemVisitsForTesting() const { return indexedItemVisits; }

    void refreshFromRefreshEvent();

    void refreshFromPropertyChanged(std::string propertyName);

    void refreshFromPropertiesChanged(std::set<std::string> propertyNames);

    void refreshFromPropertySpecificChanged();

  private:
    static vstd::task<void> refreshFromSubscriptionAsync(std::weak_ptr<CListView> weakSelf);

    std::string refreshEvent;

    bool refreshOnPropertyChanged = false;

    std::set<std::string> refreshProperties;

    std::weak_ptr<CGameObject> refreshSubscriptionTarget;

    std::string subscribedRefreshEvent;

    bool subscribedRefreshOnPropertyChanged = false;

    std::set<std::string> subscribedRefreshProperties;

    bool refreshFromSubscriptionQueued = false;

    bool allowOversize = true;

    // When false, this list is a pure command/interaction list: a populated item's
    // mouse-down must never start a GUI drag session, capture the pointer for drag,
    // defer the source click callback, or create a drag proxy. Defaults true so every
    // existing list (inventory/equipment/etc.) keeps its current draggable behavior.
    bool dragEnabled = true;

    bool showEmpty = true;

    bool grouping = false;

    int selectionThickness = 5;

    int shift = 0;
    int focusedIndex = -1;
    bool searchable = false;
    bool rows = false;
    bool itemGrid = false;
    int gridLimit = 0;
    std::shared_ptr<fn::sdl::TextInputLease> textInputLease;
    bool searching = false;
    std::string filterText;
    std::shared_ptr<CButton> previousPageButton;
    std::shared_ptr<CButton> nextPageButton;

    int xPrefferedSize = -1;

    int yPrefferedSize = -1;

    int tileSize = 50;

    struct CollectionIndex {
        std::unordered_multimap<int, std::shared_ptr<CGameObject>> items;
        int typeCount = 0;
        std::size_t revision = 0;
        std::weak_ptr<CGameGraphicsObject> parent;
        std::weak_ptr<CGui> gui;
        std::weak_ptr<CGame> game;
        std::weak_ptr<CMap> map;
        std::weak_ptr<CPlayer> player;
    };

    std::shared_ptr<const CollectionIndex> collectionIndex;
    std::size_t indexRevision = 0;
    std::size_t indexBuildCount = 0;
    std::size_t indexedItemVisits = 0;
    std::size_t collectionBuildDepth = 0;
    std::size_t collectionRefreshDepth = 0;
    std::size_t proxyRefreshCount = 0;

    void invalidateCollectionIndex();

    bool collectionIndexIsCurrent(const std::shared_ptr<const CollectionIndex> &index,
                                  const std::shared_ptr<CGui> &gui);

  public:
    CListView() = default;
    struct ViewState {
        int offset = 0;
        int focusedIndex = -1;
        std::string query;
    };
    ViewState getViewState() const { return {shift, focusedIndex, filterText}; }
    void restoreViewState(const ViewState &state);
    bool getSearchable() const { return searchable; }
    void setSearchable(bool value) {
        if (searchable != value) {
            searchable = value;
            invalidateCollectionIndex();
        }
    }
    bool getRows() const { return rows; }
    void setRows(bool value) { rows = value; }
    bool getItemGrid() const { return itemGrid; }
    void setItemGrid(bool value) { itemGrid = value; }
    bool isSearching() const { return searching; }
    void pagePrevious(std::shared_ptr<CGui> gui);
    void pageNext(std::shared_ptr<CGui> gui);
    int getCellSize(const std::shared_ptr<CGui> &gui) const;
    bool keyboardEvent(std::shared_ptr<CGui> gui, SDL_EventType type, SDL_Keycode key) override;
    bool textInput(std::shared_ptr<CGui> gui, const std::string &text);
    bool mouseMotionEvent(std::shared_ptr<CGui> gui, SDL_EventType type, int x, int y, int xrel, int yrel) override;
    bool mouseWheelEvent(std::shared_ptr<CGui> gui, SDL_EventType type, int x, int y, int wheelX, int wheelY) override;

    bool getAllowOversize();

    void setAllowOversize(bool _allowOversize);

    bool getDragEnabled();

    void setDragEnabled(bool _dragEnabled);

    bool getGrouping();

    void setGrouping(bool _grouping);

    bool getShowEmpty();

    void setShowEmpty(bool _showEmpty);

    int getTileSize();

    void setTileSize(int _tileSize);

    void renderObject(std::shared_ptr<CGui> gui, std::shared_ptr<SDL_Rect> loc, int frameTime) override;

    bool mouseEvent(std::shared_ptr<CGui> gui, SDL_EventType type, int button, int x, int y) override;

    std::list<std::shared_ptr<CGameGraphicsObject>> getProxiedObjects(std::shared_ptr<CGui> gui, int x, int y) override;

    int getSizeX(std::shared_ptr<CGui> gui) override;

    int getSizeY(std::shared_ptr<CGui> gui) override;

    std::string getCollection();

    void setCollection(std::string collection);

    std::string getCallback();

    void setCallback(std::string callback);

    std::string getRightClickCallback();

    void setRightClickCallback(std::string rightClickCallback);

    std::string getSelect();

    void setSelect(std::string select);

    std::string getDragStart();

    void setDragStart(std::string dragStart);

    std::string getDragValidate();

    void setDragValidate(std::string dragValidate);

    std::string getDrop();

    void setDrop(std::string drop);

    std::string getDragCancel();

    void setDragCancel(std::string dragCancel);

    int getXPrefferedSize() const;

    void setXPrefferedSize(int xPrefferedSize);

    int getYPrefferedSize() const;

    void setYPrefferedSize(int yPrefferedSize);

  private:
    SDL_Rect drawItemTray(const std::shared_ptr<CGui> &gui, SDL_Rect bounds, int itemCount);
    bool usesExternalPager() const { return rows || itemGrid; }
    void updatePaging(const std::shared_ptr<CGui> &gui, int itemCount);
    CListView::collection_pointer invokeCollection(std::shared_ptr<CGui> gui);

    void invokeCallback(std::shared_ptr<CGui> gui, int i, std::shared_ptr<CGameObject> object);

    bool invokeRightClickCallback(std::shared_ptr<CGui> gui, int i, std::shared_ptr<CGameObject> object);

    bool invokeSelect(std::shared_ptr<CGui> gui, int i, std::shared_ptr<CGameObject> object);

    bool invokeDragStart(std::shared_ptr<CGui> gui, int i, std::shared_ptr<CGameObject> object);

    bool invokeDragValidate(std::shared_ptr<CGui> gui, int i, std::shared_ptr<CGameObject> object);

    void invokeDrop(std::shared_ptr<CGui> gui, int i, std::shared_ptr<CGameObject> object);

    void invokeDragCancel(std::shared_ptr<CGui> gui, int i, std::shared_ptr<CGameObject> object);

    bool canInvokeParentCallback(const std::shared_ptr<CGui> &gui, const std::shared_ptr<CGameGraphicsObject> &parent);

    bool tryGetClickedObject(std::shared_ptr<CGui> gui, int x, int y, int &index, std::shared_ptr<CGameObject> &object,
                             bool allowEmptyCell = false);

    bool hasSourceDragCallbacks() const;

    bool hasTargetDragCallbacks() const;

    bool runDropCallbacks(std::shared_ptr<CGui> gui, int i, std::shared_ptr<CGameObject> object,
                          const std::shared_ptr<CListView> &sourceList, int sourceIndex,
                          std::shared_ptr<CGameObject> sourceObject);

    void notifySourceDragCancel(std::shared_ptr<CGui> gui, int sourceIndex, std::shared_ptr<CGameObject> sourceObject);

    std::unordered_map<std::pair<int, int>, std::shared_ptr<CProxyGraphicsObject>, vstd::pair_hash> proxyObjects;

    void doShift(const std::shared_ptr<CGui> &gui, int val);

    int shiftIndex(const std::shared_ptr<CGui> &gui, int arg, int itemTypeCount);

    int getRightArrowIndex(const std::shared_ptr<CGui> &gui);

    int getLeftArrowIndex(const std::shared_ptr<CGui> &gui);

    int getCellCount(const std::shared_ptr<CGui> &gui);

    int getVisibleItemSlots(const std::shared_ptr<CGui> &gui, int itemTypeCount);

    int getMaxShift(const std::shared_ptr<CGui> &gui, int itemTypeCount);

    bool isOversizedForCount(const std::shared_ptr<CGui> &gui, int itemTypeCount);

    void clampShift(const std::shared_ptr<CGui> &gui, int itemTypeCount);

    std::shared_ptr<const CollectionIndex> calculateIndices(const std::shared_ptr<CGui> &gui);

    std::shared_ptr<SDL_Rect> calculateIndexPosition(const std::shared_ptr<CGui> &gui,
                                                     const std::shared_ptr<SDL_Rect> &loc, int index);

    // TODO: cache method calls // note to self, seems like no performance impact,
    // even in debug
    bool isOversized(const std::shared_ptr<CGui> &gui);

    auto getArrowCallback(bool left);

    void addItemBox(const std::shared_ptr<CGui> &gui,
                    std::list<std::shared_ptr<CGameGraphicsObject>> &return_val) const;

    void addItem(const std::shared_ptr<CGui> &gui, std::list<std::shared_ptr<CGameGraphicsObject>> &return_val,
                 const std::unordered_multimap<int, std::shared_ptr<CGameObject>> &indexedCollection,
                 int itemIndex) const;

    void addSelectionBox(const std::shared_ptr<CGui> &gui,
                         std::list<std::shared_ptr<CGameGraphicsObject>> &return_val) const;

    void addCountBox(const std::shared_ptr<CGui> &gui, int count,
                     std::list<std::shared_ptr<CGameGraphicsObject>> &return_val) const;

    int getItemTypesCount(const std::shared_ptr<CGui> &gui);

  protected:
    virtual std::shared_ptr<CGameObject> resolveRefreshTarget();

  private:
    void refreshSubscriptions();

    void disconnectRefreshSubscriptions();

    void connectRefreshSubscriptions(const std::shared_ptr<CGameObject> &refreshTarget);

    void refreshFromSubscription();

    bool shouldRefreshForProperty(const std::string &propertyName) const;

    // True when a configured refreshProperty's derived "<name>Changed" channel collides
    // with a reserved typed engine signal name (must be rejected fail-closed).
    static bool isCollidingRefreshProperty(const std::string &propertyName);
};
