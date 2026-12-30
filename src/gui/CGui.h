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

#include "core/CGame.h"
#include "core/CGlobal.h"
#include "core/CMonotonicClock.h"
#include "gui/CRenderContext.h"
#include "gui/CSdlResources.h"
#include "gui/object/CGameGraphicsObject.h"
#include "object/CGameObject.h"

#include <atomic>
#include <cstdint>
#include <map>
#include <optional>
#include <string>
#include <deque>
#include <vlazy.h>

class CTextureCache;

class CTextManager;

class CGui : public CGameGraphicsObject {
    V_META(CGui, CGameGraphicsObject, V_PROPERTY(CGui, int, height, getHeight, setHeight),
           V_PROPERTY(CGui, int, width, getWidth, setWidth), V_PROPERTY(CGui, int, tileSize, getTileSize, setTileSize))
    fn::sdl::WindowPtr window;
    fn::sdl::RendererPtr renderer;
    CRenderContext renderContext;

  public:
    struct DragSession {
        std::weak_ptr<CGameGraphicsObject> sourceWidget;
        std::shared_ptr<CGameObject> payload;
        int sourceIndex = -1;
        SDL_Point start{0, 0};
        SDL_Point current{0, 0};
        std::weak_ptr<CGameGraphicsObject> acceptedTarget;
        std::shared_ptr<CGameGraphicsObject> proxyWidget;
        bool canceled = false;
        bool sourceCallbackDeferred = false;
        // Latched once pointer motion first crosses the click-vs-drag movement
        // threshold. While false the session is only a *candidate* drag: no proxy
        // widget is rendered, drops are rejected, and the release is treated as a
        // plain click. Once true it stays true for the lifetime of the session
        // (a drag never demotes back to a click), even if the pointer later drifts
        // back below the threshold. See CGui::dragThresholdCrossed for the rule.
        bool dragActive = false;
    };

    // Canonical click-versus-drag movement threshold, in pixels. This is the SINGLE
    // source of truth reused by every click-vs-drag decision (proxy lifecycle,
    // source-callback deferral, drop acceptance, and the mouse-up branch).
    //
    // Distance metric: Chebyshev (max-axis) distance, i.e. max(|dx|, |dy|).
    // Boundary: EXCLUSIVE. A session is only promoted to an active drag once the
    // Chebyshev distance is STRICTLY GREATER THAN the threshold. With a threshold of
    // 4 this means: 0..4 px of motion on both axes stays a click; the first sample
    // with |dx| >= 5 or |dy| >= 5 becomes a drag. Negative-axis motion is handled by
    // the absolute values, and diagonal motion is governed by whichever axis is
    // larger (so exactly-4/4 diagonal is still a click, 5/0 is a drag).
    static constexpr int DRAG_MOVEMENT_THRESHOLD = 4;

    // Returns true when the displacement between start and current already crosses
    // the movement threshold (Chebyshev distance > DRAG_MOVEMENT_THRESHOLD).
    static bool dragThresholdCrossed(const DragSession &session);

    // Returns true when the session has been promoted to an active drag, i.e. its
    // latched dragActive flag is set. Below-threshold candidate sessions return
    // false. This is the accessor every non-CGui call site (e.g. CListView) must use
    // to decide drag-vs-click, so the rule lives in exactly one place.
    static bool isDragActive(const DragSession &session);

    // Session-only geometry remembered for user-resized panels, keyed by the panel's stable typeId
    // (the config name CObjectHandler stamps on every created object). x/y are parent-relative (the
    // same space as CLayout's runtime X/Y overrides); w/h are pixels. Deliberately NOT a reflective
    // property: it can never be serialized into layout configs or save files, and it dies with this
    // CGui (one CGui per game session), so user-adjusted geometry persists for the session only.
    struct PanelGeometry {
        int x = 0;
        int y = 0;
        int w = 0;
        int h = 0;
    };

    void setSessionPanelGeometry(const std::string &panelType, const PanelGeometry &geometry);

    std::optional<PanelGeometry> getSessionPanelGeometry(const std::string &panelType) const;

    void clearSessionPanelGeometry();

    // Re-applies session-recorded geometry the moment a panel joins the GUI, so a panel closed and
    // reopened (or rebuilt) within the same session keeps its user-adjusted geometry.
    void addChild(const std::shared_ptr<CGameGraphicsObject> &child) override;

    using CGameGraphicsObject::event;
    using CGameGraphicsObject::render;

    SDL_Renderer *getRenderer() const;

    SDL_Window *getWindow() const { return window.get(); }
    void loadWindowIcon();

    CRenderContext &getRenderContext();

    const CRenderContext &getRenderContext() const;

    int getWidth();

    void setWidth(int width);

    int getHeight();

    void setHeight(int height);

    int getTileSize();

    void setTileSize(int tileSize);

    int getTileCountX();

    int getTileCountY();

    double getUiScale() const;
    double getTextScale() const;
    bool isHighContrast() const { return uiPreferences.value("highContrast", false); }
    std::string getUiPreferences() const;
    bool applyUiPreferences(const std::string &preferences);
    void notify(const std::string &message);
    void notifyAt(const std::shared_ptr<CMapObject> &target, const std::string &message);
    std::string getActionFeedback() const;
    std::string getUiHistory() const;
    std::string getRecentNotification() const;
    void previewObject(const std::shared_ptr<CGameGraphicsObject> &source, const std::shared_ptr<CGameObject> &object,
                       int x, int y);
    void focusWidget(const std::shared_ptr<CGameGraphicsObject> &widget);
    bool isFocused(const CGameGraphicsObject *widget) const;
    void releaseFocusFor(const std::shared_ptr<CGameGraphicsObject> &root);

  private:
    int height = 1080;
    int tileSize = 50;
    int width = 1920;

  public:
    CGui();

    ~CGui() override;

    void shutdown();

    void deactivate();

    bool isActive() const;

    void render(int i1);

    bool event(SDL_Event *event);

    vstd::task<void> moveMapTurnAsync();

    void capturePointer(std::shared_ptr<CGameGraphicsObject> widget);

    void releasePointerCapture();

    void releasePointerCaptureFor(const std::shared_ptr<CGameGraphicsObject> &root);

    bool hasPointerCapture() const;

    bool isPointerCapturedBy(const std::shared_ptr<CGameGraphicsObject> &widget) const;

    void startDragSession(std::shared_ptr<CGameGraphicsObject> sourceWidget, std::shared_ptr<CGameObject> payload,
                          int sourceIndex, int startX, int startY, bool sourceCallbackDeferred = false);

    void updateDragSession(int currentX, int currentY);

    void acceptDragSession(std::shared_ptr<CGameGraphicsObject> target);

    void cancelDragSession();

    void cancelDragSessionFor(const std::shared_ptr<CGameGraphicsObject> &root);

    void clearDragSession();

    bool hasDragSession() const;

    const DragSession *getDragSession() const;

    DragSession *getDragSession();

    std::shared_ptr<CTextureCache> getTextureCache();

    std::shared_ptr<CTextManager> getTextManager();

    vstd::lazy<CTextureCache> _textureCache;

    vstd::lazy<CTextManager> _textManager;

  protected:
    struct WithoutWindow {};
    explicit CGui(WithoutWindow);

  private:
    bool dispatchPointerCaptureEvent(SDL_Event *event);

    void handleWindowSizeChanged(const SDL_WindowEvent &windowEvent);

    void refreshLayout();

    bool isPointerInside(const std::shared_ptr<CGameGraphicsObject> &object, int x, int y);

    bool ownsGraphicsObject(const std::shared_ptr<CGameGraphicsObject> &root,
                            const std::shared_ptr<CGameGraphicsObject> &object) const;

    // A callback can start a different drag in the same optional storage.
    friend class CListView;
    std::uint64_t dragSessionGeneration = 0;
    std::optional<DragSession> dragSession;

    std::map<std::string, PanelGeometry> sessionPanelGeometry;

    std::weak_ptr<CGameGraphicsObject> pointerCapture;
    std::weak_ptr<CGameGraphicsObject> focusedWidget;
    std::set<SDL_Keycode> heldKeys;
    std::set<SDL_Keycode> suppressedKeys;
    std::vector<std::pair<std::weak_ptr<CGameGraphicsObject>, std::weak_ptr<CGameGraphicsObject>>> focusHistory;
    json uiPreferences;
    std::deque<std::string> activityHistory;
    game_clock::Tick notificationTime = 0;
    std::weak_ptr<CMapObject> feedbackTarget;
    std::weak_ptr<CMap> feedbackMap;
    std::string actionFeedback;
    std::weak_ptr<CMap> uiMap;
    std::weak_ptr<CGameGraphicsObject> hoverSource;
    std::weak_ptr<CGameObject> hoverObject;
    SDL_Point hoverPosition{};
    game_clock::Tick hoverStarted = 0;
    bool hoverSeen = false;
    void renderHoverPreview();
    void renderActionFeedback();
    std::shared_ptr<CGameGraphicsObject> inputRoot();
    bool handleFocusKey(SDL_Event *event);
    void loadUiPreferences();
    SDL_Keycode remapKey(SDL_Keycode key) const;

    std::atomic<bool> active = true;
    bool shutdownStarted = false;
};
