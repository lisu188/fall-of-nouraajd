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

#include "object/CGameObject.h"

#include <list>

class CGui;

class CLayout;

class CProxyGraphicsObject;

class CProxyTargetGraphicsObject;

class CScript;

class CGameGraphicsObject;

struct priority_comparator {
    bool operator()(const std::shared_ptr<CGameGraphicsObject> &a, const std::shared_ptr<CGameGraphicsObject> &b) const;
};

class CGameGraphicsObject : public CGameObject {

    V_META(CGameGraphicsObject, CGameObject, V_PROPERTY(CGameGraphicsObject, int, priority, getPriority, setPriority),
           V_PROPERTY(CGameGraphicsObject, std::shared_ptr<CLayout>, layout, getLayout, setLayout),
           V_PROPERTY(CGameGraphicsObject, std::set<std::shared_ptr<CGameGraphicsObject>>, children, getChildren,
                      setChildren),
           V_PROPERTY(CGameGraphicsObject, bool, modal, getModal, setModal),
           V_PROPERTY(CGameGraphicsObject, std::shared_ptr<CScript>, visible, getVisible, setVisible))

    std::list<std::pair<std::function<bool(std::shared_ptr<CGui>, std::shared_ptr<CGameGraphicsObject>, SDL_Event *)>,
                        std::function<bool(std::shared_ptr<CGui>, std::shared_ptr<CGameGraphicsObject>, SDL_Event *)>>>
        eventCallbackList;

    std::set<std::shared_ptr<CGameGraphicsObject>, priority_comparator> children;
    std::weak_ptr<CGameGraphicsObject> parent;

    std::shared_ptr<CLayout> layout;
    int priority = 0;

  public:
    int getPriority();

    void setPriority(int priority);

    std::set<std::shared_ptr<CGameGraphicsObject>> getChildren();

    void setChildren(std::set<std::shared_ptr<CGameGraphicsObject>> _children);

    virtual bool keyboardEvent(std::shared_ptr<CGui> sharedPtr, SDL_EventType type, SDL_Keycode i);

    virtual bool mouseEvent(std::shared_ptr<CGui> sharedPtr, SDL_EventType type, int button, int x, int y);

    virtual bool mouseMotionEvent(std::shared_ptr<CGui> sharedPtr, SDL_EventType type, int x, int y, int xrel,
                                  int yrel);

    virtual bool mouseWheelEvent(std::shared_ptr<CGui> sharedPtr, SDL_EventType type, int x, int y, int wheelX,
                                 int wheelY);

    virtual bool mouseCancelEvent(std::shared_ptr<CGui> sharedPtr, SDL_EventType type);

    virtual void renderObject(std::shared_ptr<CGui> reneder, std::shared_ptr<SDL_Rect> rect, int frameTime);

    void registerEventCallback(
        std::function<bool(std::shared_ptr<CGui>, std::shared_ptr<CGameGraphicsObject>, SDL_Event *)> pred,
        std::function<bool(std::shared_ptr<CGui>, std::shared_ptr<CGameGraphicsObject>, SDL_Event *)> func);

    using WidgetPredicate = std::function<bool(const std::shared_ptr<CGameGraphicsObject> &)>;

    // Both searches exclude the current object. Ancestors are visited nearest first.
    std::shared_ptr<CGameGraphicsObject> findAncestor(const WidgetPredicate &matches);

    std::shared_ptr<CGameGraphicsObject> getParent();

    std::shared_ptr<CGameGraphicsObject> getTopParent();

    void setParent(std::shared_ptr<CGameGraphicsObject> _parent);

    std::shared_ptr<CLayout> getLayout();

    std::shared_ptr<SDL_Rect> getRect();

    void setLayout(std::shared_ptr<CLayout> layout);

    // Virtual so a container can observe children joining it (CGui re-applies session-recorded
    // panel geometry on attach). Every attach path funnels through here (pushChild, setParent,
    // setChildren), so an override sees each child exactly when it becomes reachable.
    virtual void addChild(const std::shared_ptr<CGameGraphicsObject> &child);

    void pushChild(const std::shared_ptr<CGameGraphicsObject> &child);

    void removeChild(const std::shared_ptr<CGameGraphicsObject> &child);

    // Preserve findChild's descendant-before-parent traversal of each child snapshot.
    std::shared_ptr<CGameGraphicsObject> findChildIf(const WidgetPredicate &matches);

    std::shared_ptr<CGameGraphicsObject> findChild(const std::string &type);

    std::shared_ptr<CGameGraphicsObject> findChild(const std::shared_ptr<CGameGraphicsObject> &type);

    void removeParent();

    std::shared_ptr<CGui> getGui();

    bool isAttachedToGui(const std::shared_ptr<CGui> &gui);

    bool hasRenderableGui(const std::shared_ptr<CGui> &gui);

    bool getModal();

    void setModal(bool _modal);

    std::shared_ptr<CScript> getVisible();

    void setVisible(std::shared_ptr<CScript> hidden);

    bool isVisible();
    void setRuntimeHidden(bool value) { runtimeHidden = value; }

    std::string getBackground();

    void setBackground(std::string _background);

    int getTileSize(const std::shared_ptr<CGameGraphicsObject> &object);

    vstd::task_group &getGuiTaskGroup() { return guiTasks; }

  protected:
    // Let proxies test whether their membership is current without copying the ordered child set.
    bool hasSameChildren(const std::list<std::shared_ptr<CGameGraphicsObject>> &objects) const;

    // Called by the parent before this object's own mouse/keyboard hooks; the default forwards to the
    // children (highest priority first) and only then to this object. Overridable so a subclass can
    // claim an event ahead of its children (e.g. a panel's resize handle under a covering child).
    virtual bool event(std::shared_ptr<CGui> gui, SDL_Event *event);

  protected:
    virtual void render(std::shared_ptr<CGui> renderer, int frameTime);

  private:
    int getTopPriority();

    std::shared_ptr<CScript> visible;

    void renderBackground(std::shared_ptr<CGui> sharedPtr, std::shared_ptr<SDL_Rect> rect, int time);

    std::string background;

    bool modal = false;
    bool runtimeHidden = false;
    vstd::task_group guiTasks;
};
