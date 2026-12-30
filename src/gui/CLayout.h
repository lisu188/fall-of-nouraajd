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

#include "gui/object/CGameGraphicsObject.h"
#include "object/CGameObject.h"

#include <cstddef>
#include <optional>

class CLayout : public CGameObject {
    V_META(CLayout, CGameObject, V_PROPERTY(CLayout, std::string, w, getW, setW),
           V_PROPERTY(CLayout, std::string, h, getH, setH), V_PROPERTY(CLayout, std::string, x, getX, setX),
           V_PROPERTY(CLayout, std::string, y, getY, setY),
           V_PROPERTY(CLayout, std::string, vertical, getVertical, setVertical),
           V_PROPERTY(CLayout, std::string, horizontal, getHorizontal, setHorizontal),
           V_PROPERTY(CLayout, int, minW, getMinW, setMinW), V_PROPERTY(CLayout, int, minH, getMinH, setMinH))
  public:
    virtual std::shared_ptr<SDL_Rect> getRect(std::shared_ptr<CGameGraphicsObject> object);

  private:
    enum TYPE { SIMPLE, PERCENT };

    std::pair<TYPE, double> parseValue(std::string value);

    int parseValue(std::pair<TYPE, double> value, int parentValue);

    int parseValue(const std::string &value, std::optional<std::pair<TYPE, double>> &parsedValue, int parentValue);

  protected:
    static std::shared_ptr<SDL_Rect> getParentRect(std::shared_ptr<CGameGraphicsObject> object);

  public:
    std::string getW();

    void setW(std::string _width);

    std::string getH();

    void setH(std::string _height);

    std::string getX();

    void setX(std::string _x);

    std::string getY();

    void setY(std::string _y);

    void setRect(int x, int y, int w, int h);

    void setRect(const std::shared_ptr<SDL_Rect> &rect);

    void setRuntimeX(int x);

    void setRuntimeY(int y);

    void setRuntimeW(int w);

    void setRuntimeH(int h);

    void setRuntimeRect(int x, int y, int w, int h);

    void setRuntimeRect(const std::shared_ptr<SDL_Rect> &rect);

    void clearRuntimeX();

    void clearRuntimeY();

    void clearRuntimeW();

    void clearRuntimeH();

    void clearRuntimeRect();

    int getMinW();

    void setMinW(int _minW);

    int getMinH();

    void setMinH(int _minH);

    std::string getVertical();

    void setVertical(std::string vertical);

    std::string getHorizontal();

    void setHorizontal(std::string horizontal);

    std::size_t getValueParseCountForTesting() const { return valueParseCount; }

  private:
    std::string w = "0";
    std::string h = "0";
    std::string x = "0";
    std::string y = "0";
    std::string vertical;
    std::string horizontal;
    int minW = 0;
    int minH = 0;
    std::optional<int> runtimeX;
    std::optional<int> runtimeY;
    std::optional<int> runtimeW;
    std::optional<int> runtimeH;
    std::optional<std::pair<TYPE, double>> parsedX;
    std::optional<std::pair<TYPE, double>> parsedY;
    std::optional<std::pair<TYPE, double>> parsedW;
    std::optional<std::pair<TYPE, double>> parsedH;
    std::size_t valueParseCount = 0;
};

class CCenteredLayout : public CLayout {
    V_META(CCenteredLayout, CLayout, vstd::meta::empty())
  public:
    CCenteredLayout();
};

class CParentLayout : public CLayout {
    V_META(CParentLayout, CLayout, vstd::meta::empty())
  public:
    CParentLayout();
};

// Default grid layout for proxy targets and the base for map-specific proxy positioning.
class CProxyGraphicsLayout : public CLayout {
    V_META(CProxyGraphicsLayout, CLayout, V_PROPERTY(CProxyGraphicsLayout, int, tileSize, getTileSize, setTileSize))
  public:
    std::shared_ptr<SDL_Rect> getRect(std::shared_ptr<CGameGraphicsObject> object) override;

    int getTileSize();

    void setTileSize(int _tileSize);

  private:
    int tileSize = 0;
};
