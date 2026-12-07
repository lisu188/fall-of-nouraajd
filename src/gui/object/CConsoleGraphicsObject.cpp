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
#include "CConsoleGraphicsObject.h"
#include "gui/CGui.h"
#include "gui/CTextManager.h"
#include "gui/CUiTheme.h"

#include <algorithm>
#include <cstdlib>

namespace {
constexpr std::size_t MAX_CONSOLE_INPUT = 1024;
constexpr std::size_t MAX_CONSOLE_HISTORY = 64;

bool pythonConsoleEnabled() {
    const char *enabled = std::getenv("GAME_ENABLE_PYTHON_CONSOLE");
    return enabled != nullptr && std::string(enabled) == "1";
}
} // namespace

void CConsoleGraphicsObject::renderObject(std::shared_ptr<CGui> gui, std::shared_ptr<SDL_Rect> rect, int frameTime) {
    if (!inProgress)
        return;
    auto drawer = CUtil::rect(0, gui->getHeight() * 2 / 3, gui->getWidth(), gui->getHeight() / 3);
    UiTheme::fill(gui->getRenderer(), *drawer, UiTheme::Background);
    UiTheme::stroke(gui->getRenderer(), *drawer, UiTheme::Accent);
    std::string history = "Developer console · F12 / Esc: close\n";
    auto begin = consoleHistory.size() > 5 ? consoleHistory.size() - 5 : 0;
    for (std::size_t i = begin; i < consoleHistory.size(); ++i)
        history += consoleHistory[i] + "\n";
    history += "> " + consoleState + "_";
    gui->getTextManager()->drawTextStyled(history, UiTheme::inset(drawer, UiTheme::scaled(gui, 16)));
}

CConsoleGraphicsObject::CConsoleGraphicsObject() {
    registerEventCallback(
        [](std::shared_ptr<CGui> gui, std::shared_ptr<CGameGraphicsObject> self, SDL_Event *event) {
            return event->type == SDL_EVENT_KEY_DOWN;
        },
        [this](std::shared_ptr<CGui> gui, std::shared_ptr<CGameGraphicsObject> self, SDL_Event *event) {
            if (inProgress) {
                if (fn::sdl::keyCode(event->key) == SDLK_F12 || fn::sdl::keyCode(event->key) == SDLK_ESCAPE) {
                    stopInput();
                } else if (fn::sdl::keyCode(event->key) == SDLK_RETURN && consoleState.length() > 0) {
                    gui->getGame()->getScriptHandler()->call_created_function(consoleState, {"game"}, gui->getGame());
                    stopInput();
                } else if (fn::sdl::keyCode(event->key) == SDLK_BACKSPACE) {
                    consoleState = consoleState.substr(0, consoleState.length() - 1);
                } else if (fn::sdl::keyCode(event->key) == SDLK_UP) {
                    decrementHistoryIndex();
                    consoleState = consoleHistory[historyIndex];
                } else if (fn::sdl::keyCode(event->key) == SDLK_DOWN) {
                    incrementHistoryIndex();
                    consoleState = consoleHistory[historyIndex];
                }
                return true;
            } else {
                if (fn::sdl::keyCode(event->key) == SDLK_F12) {
                    if (pythonConsoleEnabled()) {
                        startInput(gui);
                        return true;
                    }
                    return false;
                }
            }
            return false;
        });
    registerEventCallback(
        [this](std::shared_ptr<CGui> gui, std::shared_ptr<CGameGraphicsObject> self, SDL_Event *event) {
            return event->type == SDL_EVENT_TEXT_INPUT && inProgress;
        },
        [this](std::shared_ptr<CGui> gui, std::shared_ptr<CGameGraphicsObject> self, SDL_Event *event) {
            if (consoleState.size() < MAX_CONSOLE_INPUT) {
                consoleState += fn::sdl::inputText(event->text);
                if (consoleState.size() > MAX_CONSOLE_INPUT) {
                    consoleState.resize(MAX_CONSOLE_INPUT);
                }
            }
            return true;
        });
}

void CConsoleGraphicsObject::incrementHistoryIndex() {
    if (consoleHistory.empty()) {
        consoleHistory.push_back("");
    }
    historyIndex++;
    historyIndex = historyIndex % consoleHistory.size();
}

void CConsoleGraphicsObject::decrementHistoryIndex() {
    if (consoleHistory.empty()) {
        consoleHistory.push_back("");
    }
    historyIndex--;
    if (historyIndex < 0) {
        historyIndex = consoleHistory.size() + historyIndex;
    }
}

void CConsoleGraphicsObject::startInput(const std::shared_ptr<CGui> &gui) {
    textInputLease = fn::sdl::TextInputLease::acquire(gui ? gui->getWindow() : nullptr);
    inProgress = true;
    setModal(true);
}

void CConsoleGraphicsObject::stopInput() {
    textInputLease.reset();
    inProgress = false;
    setModal(false);
    clearConsole();
}

void CConsoleGraphicsObject::clearConsole() {
    consoleHistory.push_back(consoleState);
    while (consoleHistory.size() > MAX_CONSOLE_HISTORY) {
        consoleHistory.erase(consoleHistory.begin());
    }
    historyIndex = std::clamp(historyIndex, 0, static_cast<int>(consoleHistory.size()) - 1);
    consoleState = "";
}

std::string CConsoleGraphicsObject::getConsoleState() { return consoleState; }

void CConsoleGraphicsObject::setConsoleState(std::string consoleState) {
    if (consoleState.size() > MAX_CONSOLE_INPUT) {
        consoleState.resize(MAX_CONSOLE_INPUT);
    }
    CConsoleGraphicsObject::consoleState = consoleState;
}

std::list<std::string> CConsoleGraphicsObject::getConsoleHistory() {
    return std::list<std::string>(consoleHistory.begin(), consoleHistory.end());
}

void CConsoleGraphicsObject::setConsoleHistory(std::list<std::string> consoleHistory) {
    this->consoleHistory = std::vector<std::string>(consoleHistory.begin(), consoleHistory.end());
    if (this->consoleHistory.empty()) {
        this->consoleHistory.push_back("");
    }
    for (auto &entry : this->consoleHistory) {
        if (entry.size() > MAX_CONSOLE_INPUT) {
            entry.resize(MAX_CONSOLE_INPUT);
        }
    }
    while (this->consoleHistory.size() > MAX_CONSOLE_HISTORY) {
        this->consoleHistory.erase(this->consoleHistory.begin());
    }
    historyIndex = std::clamp(historyIndex, 0, static_cast<int>(this->consoleHistory.size()) - 1);
}
