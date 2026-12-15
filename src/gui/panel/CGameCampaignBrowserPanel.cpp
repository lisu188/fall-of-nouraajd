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
#include "CGameCampaignBrowserPanel.h"
#include "gui/CGui.h"
#include "gui/CGuiTasks.h"
#include "gui/CLayout.h"
#include "gui/CTextManager.h"
#include "gui/CUiTheme.h"
#include "gui/CUiArtwork.h"

#include <algorithm>
#include <cstdlib>
#include <sstream>
#include <stdexcept>

namespace {
constexpr int CONFIRM_TARGET = 2'000'000;
constexpr int BACK_TARGET = 2'000'001;
constexpr int RACE_TARGET = 1'000'000;
constexpr int PAGE_TARGET = 3'000'000;
constexpr int INPUT_TARGET = 4'000'000;
constexpr int DETAIL_TARGET = 4'000'001;

bool containsPoint(const SDL_Rect &rect, int x, int y) {
    return x >= rect.x && y >= rect.y && x < rect.x + rect.w && y < rect.y + rect.h;
}
} // namespace

std::vector<CGameCampaignBrowserPanel::ChoiceOption>
CGameCampaignBrowserPanel::parseChoices(const std::string &choicesJson) {
    auto document = json::parse(choicesJson);
    if (!document.is_array()) {
        throw std::invalid_argument("Choice options must be an ordered array.");
    }
    std::set<std::string> ids;
    std::vector<ChoiceOption> result;
    bool hasSelection = false;
    for (const auto &entry : document) {
        if (!entry.is_object() || !entry.contains("id") || !entry["id"].is_string() || !entry.contains("label") ||
            !entry["label"].is_string() || (entry.contains("detail") && !entry["detail"].is_string()) ||
            (entry.contains("enabled") && !entry["enabled"].is_boolean()) ||
            (entry.contains("selected") && !entry["selected"].is_boolean()) ||
            (entry.contains("image") && !entry["image"].is_string())) {
            throw std::invalid_argument("Every choice requires a string id and label.");
        }
        ChoiceOption option{entry["id"].get<std::string>(), entry["label"].get<std::string>(),
                            entry.value("detail", std::string()), entry.value("enabled", true)};
        if (option.id.empty() || !ids.insert(option.id).second) {
            throw std::invalid_argument("Choice ids must be nonempty and unique.");
        }
        option.selected = entry.value("selected", false);
        if (option.selected && hasSelection) {
            throw std::invalid_argument("Only one choice may be initially selected.");
        }
        hasSelection = hasSelection || option.selected;
        option.image = entry.value("image", std::string());
        if (!option.image.empty() && !UiArtwork::validPath(option.image))
            throw std::invalid_argument("Choice artwork must name an image resource.");
        if (entry.contains("previews") && entry["previews"].is_object()) {
            for (const auto &[id, preview] : entry["previews"].items()) {
                if (preview.is_string())
                    option.previews[id] = preview.get<std::string>();
            }
        }
        result.push_back(std::move(option));
    }
    return result;
}

void CGameCampaignBrowserPanel::configureChoices(std::string titleValue, std::vector<ChoiceOption> values,
                                                 std::string action, std::string back) {
    title = std::move(titleValue);
    setTitle(title);
    options = std::move(values);
    frontispiece = title == "Fall of Nouraajd" && !options.empty() && options.front().id == "continue" &&
                   options.back().id == "quit";
    setBoolProperty("uiFrontispiece", frontispiece);
    if (auto centered = vstd::cast<CCenteredLayout>(getLayout())) {
        centered->clearRuntimeW();
        centered->clearRuntimeH();
    }
    actionLabel = std::move(action);
    backLabel = std::move(back);
    managedChoices = true;
    characterChoices = false;
    textInputMode = false;
    choice.reset();
    selectedIndex = -1;
    selectedRaceIndex = -1;
    activeColumn = 0;
    activePage = 0;
    focusRegion = FocusRegion::Choices;
    pressedTarget = hoveredTarget = -1;
    selectedId.clear();
    detailImage.clear();
    races.clear();
    listOffset = raceOffset = detailOffset = 0;
    measuredLabelWidth = 0;
    detailMeasuredWidth = 0;
    setChildren({});
    if (!options.empty()) {
        const auto previous =
            std::find_if(options.begin(), options.end(), [](const auto &option) { return option.selected; });
        selectIndex(previous == options.end() ? 0 : static_cast<int>(previous - options.begin()), 0);
    } else {
        detailText = "No choices are available. Use Back to return.";
    }
}

void CGameCampaignBrowserPanel::configureTextInput(std::string titleValue, std::string prompt,
                                                   std::string initialValue) {
    configureChoices(std::move(titleValue), {}, "Save", "Back");
    textInputMode = true;
    inputText = std::move(initialValue);
    inputPrompt = std::move(prompt);
    inputSelectAll = true;
}

std::string CGameCampaignBrowserPanel::getInputText() const { return inputText; }

bool CGameCampaignBrowserPanel::isCompactLayout() const { return compactLayout; }

int CGameCampaignBrowserPanel::getActivePage() const { return activePage; }

void CGameCampaignBrowserPanel::selectPage(int page) {
    activePage = std::clamp(page, 0, characterChoices ? 2 : 1);
    if (activePage < (characterChoices ? 2 : 1)) {
        activeColumn = activePage;
        focusRegion = activeColumn == 0 ? FocusRegion::Choices : FocusRegion::Race;
    } else {
        focusRegion = FocusRegion::Details;
    }
}

void CGameCampaignBrowserPanel::setFocusRegion(FocusRegion region) {
    focusRegion = region;
    if (region == FocusRegion::Choices || region == FocusRegion::Race) {
        activeColumn = region == FocusRegion::Race ? 1 : 0;
        if (compactLayout)
            activePage = activeColumn;
    } else if (region == FocusRegion::Details && compactLayout) {
        activePage = characterChoices ? 2 : 1;
    }
}

void CGameCampaignBrowserPanel::moveFocus(bool backward) {
    std::vector<FocusRegion> regions{FocusRegion::Choices};
    if (!textInputMode) {
        if (characterChoices)
            regions.push_back(FocusRegion::Race);
        regions.push_back(FocusRegion::Details);
    }
    regions.push_back(FocusRegion::Confirm);
    regions.push_back(FocusRegion::Back);
    const auto position = std::find(regions.begin(), regions.end(), focusRegion);
    const int count = static_cast<int>(regions.size());
    const int index = position == regions.end() ? 0 : static_cast<int>(position - regions.begin());
    setFocusRegion(regions[(index + (backward ? count - 1 : 1)) % count]);
}

void CGameCampaignBrowserPanel::appendInput(const std::string &text) {
    if (!textInputMode || text.empty() || (inputSelectAll ? 0 : inputText.size()) + text.size() > 80 ||
        std::any_of(text.begin(), text.end(), [](unsigned char value) { return value < 32 || value == 127; })) {
        return;
    }
    if (inputSelectAll) {
        inputText.clear();
        inputSelectAll = false;
    }
    inputText += text;
}

bool CGameCampaignBrowserPanel::event(std::shared_ptr<CGui> gui, SDL_Event *inputEvent) {
    if (managedChoices && inputEvent && inputEvent->type == SDL_EVENT_KEY_DOWN && fn::sdl::keyCode(inputEvent->key) == SDLK_TAB &&
        isAttachedToGui(gui) && isVisible()) {
        moveFocus((fn::sdl::keyModifiers(inputEvent->key) & SDL_KMOD_SHIFT) != 0);
        return true;
    }
    if (textInputMode && inputEvent && inputEvent->type == SDL_EVENT_TEXT_INPUT && isAttachedToGui(gui) && isVisible()) {
        if (focusRegion == FocusRegion::Choices)
            appendInput(fn::sdl::inputText(inputEvent->text));
        return true;
    }
    return CGamePanel::event(gui, inputEvent);
}

void CGameCampaignBrowserPanel::configureCharacterChoices(std::vector<ChoiceOption> classes,
                                                          std::vector<ChoiceOption> raceValues,
                                                          std::pair<std::string, std::string> previous) {
    configureChoices("Create your character", std::move(classes), "Begin adventure", "Back");
    characterChoices = true;
    races = std::move(raceValues);
    activeColumn = 0;
    if (!races.empty()) {
        selectIndex(0, 1);
    }
    for (int index = 0; index < static_cast<int>(options.size()); ++index)
        if (options[index].id == previous.first)
            selectIndex(index, 0);
    for (int index = 0; index < static_cast<int>(races.size()); ++index)
        if (races[index].id == previous.second)
            selectIndex(index, 1);
    updateDetail();
}

std::pair<std::string, std::string> CGameCampaignBrowserPanel::getPreviewedCharacter() const {
    return {selectedId, selectedRaceIndex >= 0 ? races[selectedRaceIndex].id : ""};
}

std::pair<std::string, std::string> CGameCampaignBrowserPanel::awaitCharacterChoice() {
    return gui_async::run(this->ptr<CGameCampaignBrowserPanel>(), awaitCharacterChoiceAsync());
}

vstd::task<std::pair<std::string, std::string>> CGameCampaignBrowserPanel::awaitCharacterChoiceAsync() {
    return [](std::shared_ptr<CGameCampaignBrowserPanel> self) -> vstd::task<std::pair<std::string, std::string>> {
        const auto selected = co_await self->awaitChoiceAsync();
        if (selected.empty() || self->selectedRaceIndex < 0) {
            co_return std::pair<std::string, std::string>{"", ""};
        }
        co_return std::pair<std::string, std::string>{selected, self->races[self->selectedRaceIndex].id};
    }(this->ptr<CGameCampaignBrowserPanel>());
}

bool CGameCampaignBrowserPanel::canConfirm() const {
    if (textInputMode) {
        return !inputText.empty();
    }
    if (!managedChoices) {
        return !selectedId.empty();
    }
    return selectedIndex >= 0 && options[selectedIndex].enabled &&
           (!characterChoices || (selectedRaceIndex >= 0 && races[selectedRaceIndex].enabled));
}

void CGameCampaignBrowserPanel::selectIndex(int index, int column) {
    auto &values = column == 1 ? races : options;
    if (index < 0 || index >= static_cast<int>(values.size())) {
        return;
    }
    (column == 1 ? selectedRaceIndex : selectedIndex) = index;
    auto &offset = column == 1 ? raceOffset : listOffset;
    const int rows = std::max(1, listRect(column).h / rowHeight);
    if (index < offset) {
        offset = index;
    } else if (index >= offset + rows) {
        offset = index - rows + 1;
    }
    if (column == 0) {
        selectedId = values[index].id;
    }
    detailOffset = 0;
    updateDetail();
}

void CGameCampaignBrowserPanel::moveSelection(int delta) {
    const auto &values = activeColumn == 1 ? races : options;
    if (values.empty()) {
        return;
    }
    const int index = activeColumn == 1 ? selectedRaceIndex : selectedIndex;
    selectIndex(std::clamp(index + delta, 0, static_cast<int>(values.size()) - 1), activeColumn);
}

void CGameCampaignBrowserPanel::updateDetail() {
    detailMeasuredWidth = 0;
    if (selectedIndex < 0) {
        return;
    }
    const auto &selected = options[selectedIndex];
    detailImage = selected.image;
    detailText = selected.label + "\n\n" + selected.detail;
    if (!selected.enabled) {
        detailText += "\n\nUnavailable";
    }
    if (characterChoices && selectedRaceIndex >= 0) {
        const auto &race = races[selectedRaceIndex];
        if (selected.previews.contains(race.id)) {
            detailText = selected.label + " / " + race.label + "\n\n" + selected.previews.at(race.id);
        } else {
            detailText += "\n\n" + race.label + "\n" + race.detail;
        }
        detailText += "\n\nReview your class and race, then choose Begin adventure.";
    }
}

SDL_Rect CGameCampaignBrowserPanel::listRect(int column) const {
    const int margin = std::max(16, panelWidth / 40);
    const int top = headerHeight;
    const int bottom = frontispiece && !compactLayout ? margin : footerHeight;
    int available = std::max(rowHeight, panelHeight - top - bottom);
    const auto &values = column == 1 ? races : options;
    if (static_cast<int>(values.size()) > std::max(1, available / rowHeight))
        available = std::max(rowHeight, available - hintHeight - 8);
    if (compactLayout)
        return {margin, top, panelWidth - margin * 2, available};
    if (frontispiece)
        return {panelWidth / 20, top, panelWidth * 34 / 100, available};
    const int width = characterChoices ? panelWidth * 22 / 100 : panelWidth * 38 / 100;
    return {margin + column * (width + margin / 2), top, width, available};
}

SDL_Rect CGameCampaignBrowserPanel::detailRect() const {
    if (frontispiece && !compactLayout) {
        const int bottom = panelHeight - footerHeight;
        const int height =
            std::min(std::max(rowHeight, bottom - headerHeight), std::max(panelHeight / 6, 5 * measuredLabelLine + 16));
        return {panelWidth * 55 / 100, bottom - height, panelWidth * 40 / 100, height};
    }
    auto list = listRect(characterChoices ? 1 : 0);
    list.h = std::max(rowHeight, panelHeight - headerHeight - footerHeight);
    if (compactLayout)
        return list;
    const int margin = std::max(16, panelWidth / 40);
    const int left = list.x + list.w + margin;
    return {left, list.y, std::max(1, panelWidth - left - margin), list.h};
}

SDL_Rect CGameCampaignBrowserPanel::getDetailViewport() const { return detailRect(); }

SDL_Rect CGameCampaignBrowserPanel::getChoiceViewport(int column) const { return listRect(column); }

SDL_Rect CGameCampaignBrowserPanel::getConfirmationBounds() const { return actionRect(); }

int CGameCampaignBrowserPanel::getDetailScrollOffset() const { return detailOffset; }

SDL_Rect CGameCampaignBrowserPanel::actionRect() const {
    if (frontispiece && !compactLayout) {
        const auto detail = detailRect();
        return {detail.x + detail.w / 2 + 8, detail.y + detail.h + 16, detail.w / 2 - 8, buttonHeight};
    }
    return {panelWidth * 59 / 100, panelHeight - buttonHeight - hintHeight - 24, panelWidth * 37 / 100, buttonHeight};
}

SDL_Rect CGameCampaignBrowserPanel::backRect() const {
    if (frontispiece && !compactLayout) {
        const auto detail = detailRect();
        return {detail.x, detail.y + detail.h + 16, detail.w / 2 - 8, buttonHeight};
    }
    return {panelWidth * 4 / 100, panelHeight - buttonHeight - hintHeight - 24, panelWidth * 25 / 100, buttonHeight};
}

SDL_Rect CGameCampaignBrowserPanel::inputRect() const {
    return {panelWidth / 25, headerHeight, panelWidth * 23 / 25, buttonHeight + 16};
}

SDL_Rect CGameCampaignBrowserPanel::pageRect(int page) const {
    const int margin = std::max(16, panelWidth / 40);
    const int count = characterChoices ? 3 : 2;
    const int width = (panelWidth - margin * 2) / count;
    return {margin + page * width, headerHeight - hintHeight - 16, width - 8, hintHeight + 8};
}

SDL_Rect CGameCampaignBrowserPanel::hintRect() const {
    if (frontispiece && !compactLayout) {
        const auto detail = detailRect();
        return {detail.x, panelHeight - hintHeight - 10, detail.w, hintHeight};
    }
    return {20, panelHeight - hintHeight - 10, panelWidth - 40, hintHeight};
}

void CGameCampaignBrowserPanel::renderFrontispiece(const std::shared_ptr<CGui> &gui, const SDL_Rect &bounds,
                                                   int titleHeight, const std::string &titleRole) {
    UiTheme::chart(gui, {0, 0, gui->getWidth(), gui->getHeight()});
    const int closeWidth = getCloseable() ? getShellCloseWidth(gui) + UiTheme::scaled(gui, 24) : 0;
    if (getCloseable()) {
        const auto close =
            CUtil::rect(bounds.x + bounds.w - closeWidth, bounds.y, closeWidth, getShellHeaderHeight(gui));
        UiTheme::plate(gui, *close, false, true, false);
        gui->getTextManager()->drawTextStyled("Close  ×", close, "body", UiTheme::Ink, true);
    }

    const auto list = listRect(0);
    const int width = compactLayout ? bounds.w - closeWidth : bounds.w * 43 / 100;
    const int left = compactLayout ? 0 : list.x + (list.w - width) / 2;
    const int top = compactLayout ? 0 : list.y - titleHeight - bounds.h / 24;
    auto label = CUtil::rect(bounds.x + left, bounds.y + top, width, titleHeight);
    if (gui->isHighContrast()) {
        UiTheme::fill(gui->getRenderer(), *label, UiTheme::Ink);
    } else {
        const int edge = std::max(2, bounds.h / 480);
        for (const int dx : {-edge, edge})
            for (const int dy : {-edge, edge})
                gui->getTextManager()->drawTextStyled(title,
                                                      CUtil::rect(label->x + dx, label->y + dy, width, titleHeight),
                                                      titleRole, UiTheme::Ink, true);
    }
    gui->getTextManager()->drawTextStyled(title, label, titleRole, UiTheme::Ivory, true);

    const auto detail = detailRect();
    const int pad = std::max(12, bounds.w / 80);
    if (!compactLayout) {
        UiTheme::paper(gui, {bounds.x + detail.x - pad, bounds.y + detail.y - pad, detail.w + pad * 2,
                             bounds.h - detail.y + pad * 2});
    } else {
        const auto hint = hintRect();
        UiTheme::paper(gui, {bounds.x, bounds.y + hint.y - 6, bounds.w, hint.h + 12});
        if (activePage == 1)
            UiTheme::paper(gui,
                           {bounds.x + detail.x - pad, bounds.y + detail.y - 6, detail.w + pad * 2, detail.h + 12});
    }
}

int CGameCampaignBrowserPanel::hitTarget(int x, int y) const {
    if (textInputMode && containsPoint(inputRect(), x, y))
        return INPUT_TARGET;
    if (compactLayout) {
        for (int page = 0; page <= (characterChoices ? 2 : 1); ++page)
            if (containsPoint(pageRect(page), x, y))
                return PAGE_TARGET + page;
    }
    if (containsPoint(actionRect(), x, y)) {
        return CONFIRM_TARGET;
    }
    if (containsPoint(backRect(), x, y)) {
        return BACK_TARGET;
    }
    if (!textInputMode && (!compactLayout || activePage == (characterChoices ? 2 : 1)) &&
        containsPoint(detailRect(), x, y))
        return DETAIL_TARGET;
    for (int column = 0; !textInputMode && column <= (characterChoices ? 1 : 0); ++column) {
        if (compactLayout && activePage != column)
            continue;
        const auto rect = listRect(column);
        if (containsPoint(rect, x, y)) {
            const int row = (y - rect.y) / rowHeight;
            if (row >= std::max(1, rect.h / rowHeight) || (y - rect.y) % rowHeight >= rowHeight - 6) {
                return -1;
            }
            const int index = (column == 1 ? raceOffset : listOffset) + row;
            const auto &values = column == 1 ? races : options;
            if (index < static_cast<int>(values.size())) {
                return index + (column == 1 ? RACE_TARGET : 0);
            }
        }
    }
    return -1;
}

void CGameCampaignBrowserPanel::scrollDetail(int delta) {
    if (delta == 0)
        return;
    const int limit = std::max(0, detailHeight - detailRect().h);
    int next = std::clamp(detailOffset + delta, 0, limit);
    if (characterChoices && std::abs(delta) < detailHeight) {
        // A page must not jump over a wrapped row that did not fit on the previous page.
        const int height = textBounds.h;
        for (const auto &row : detailParagraphs) {
            if (row.height > height)
                continue;
            const int bottom = row.y + row.height;
            if (row.y < next && next < bottom)
                next = delta > 0 && row.y <= detailOffset ? std::min(limit, bottom) : row.y;
            if (delta > 0 && bottom > detailOffset + height) {
                next = std::min(next, row.y);
                break;
            }
            if (delta < 0 && row.y < detailOffset && bottom > next + height)
                next = bottom - height;
        }
    }
    detailOffset = next;
}

void CGameCampaignBrowserPanel::fitContent(const std::shared_ptr<CGui> &gui) {
    if (!managedChoices || frontispiece || options.size() > 8)
        return;
    const auto layout = getLayout();
    layout->clearRuntimeW();
    layout->clearRuntimeH();
    const double scale = gui->getTextScale();
    const int available = gui->getWidth() * 94 / 100;
    if (available < static_cast<int>(1200 * scale) ||
        std::any_of(
            options.begin(), options.end(),
            [](const auto &row) {
                return row.detail.size() > 1024 || std::count(row.detail.begin(), row.detail.end(), '\n') > 20;
            }))
        return;
    const bool illustrated = characterChoices || std::any_of(options.begin(), options.end(),
                                                             [](const auto &row) { return !row.image.empty(); });
    const int width = std::min(available, static_cast<int>((textInputMode ? 900 : illustrated ? 1520 : 1200) * scale));
    layout->setRuntimeW(width);
    const auto text = gui->getTextManager();
    const int line = text->measureText("Ag", width).second;
    int content = 0;
    if (characterChoices) {
        // Reserve one sheet for the heading, six stats, both starter lists and a wrapped confirmation prompt.
        // Longer kits scroll without moving the plates when the selected class or race changes.
        content = 17 * line;
    } else if (textInputMode) {
        const int prompt = text->measureText(inputPrompt, width * 23 / 25).second;
        content = line + 64 + prompt;
    } else {
        // The largest preview sets the page size so the controls stay still while browsing.
        const int listWidth = width * 38 / 100;
        const int previewWidth = width - listWidth - 3 * (width / 40);
        const int artGap = std::max(16, gui->getHeight() * 16 / 1080);
        int tallest = line;
        content = illustrated ? static_cast<int>(300 * scale) : line * 5;
        for (const auto &row : options) {
            const int column = row.image.empty() ? previewWidth : previewWidth - previewWidth / 3 - artGap;
            const int heading = text->measureText(row.label, column, "heading").second;
            const int description = text->measureText(row.detail, column).second;
            content = std::max(content, heading + (row.enabled ? 1 : 3) * line + description);
            tallest = std::max(tallest, text->measureText("> " + row.label, listWidth - 20).second);
        }
        content = std::max(content, static_cast<int>(options.size()) * std::max(44, tallest + 16));
    }
    const int height = getShellHeaderHeight(gui) + content + static_cast<int>(176 * scale);
    layout->setRuntimeH(std::min(gui->getHeight() * 94 / 100, height));
}

void CGameCampaignBrowserPanel::renderObject(std::shared_ptr<CGui> gui, std::shared_ptr<SDL_Rect> rect, int frameTime) {
    CGamePanel::renderObject(gui, rect, frameTime);
    if (!managedChoices) {
        return;
    }
    panelWidth = rect->w;
    panelHeight = rect->h;
    compactLayout = !textInputMode && panelWidth < static_cast<int>(1200 * gui->getTextScale());
    const bool wideMenu = frontispiece && !compactLayout;
    std::string navigationHint = textInputMode ? "Tab / Shift+Tab: focus  |  Enter: activate  |  Esc: back"
                                               : "Tab / Shift+Tab: focus  |  Enter / Space: activate  |  Esc: back";
    const int bodyLine = gui->getTextManager()->measureText("Ag", panelWidth, "body").second;
    hintHeight = gui->getTextManager()->measureText(navigationHint, std::max(1, hintRect().w), "small").second + 4;
    const int actionTextHeight = gui->getTextManager()->measureText(actionLabel, actionRect().w - 24, "plate").second;
    const int backTextHeight = gui->getTextManager()->measureText(backLabel, backRect().w - 24, "plate").second;
    buttonHeight = std::max(48, std::max(actionTextHeight, backTextHeight) + 24);
    setFocusRegion(focusRegion);
    headerHeight = getShellHeaderHeight(gui) + (characterChoices && !compactLayout ? hintHeight : 0) + 16;
    footerHeight = buttonHeight + hintHeight + 40;
    const int labelWidth = listRect(0).w;
    const std::string labelRole = wideMenu ? "heading" : "body";
    if (measuredLabelWidth != labelWidth || measuredLabelLine != bodyLine) {
        int labelHeight = bodyLine;
        for (const auto *values : {&options, &races})
            for (const auto &option : *values) {
                const auto label = frontispiece ? option.label : "> " + option.label;
                const auto measured = gui->getTextManager()->measureText(label, labelWidth - 20, labelRole);
                labelHeight = std::max(labelHeight, measured.second);
            }
        rowHeight = wideMenu ? labelHeight + 32 : std::max(44, labelHeight + 16);
        measuredLabelWidth = labelWidth;
        measuredLabelLine = bodyLine;
    }
    if (compactLayout)
        headerHeight += hintHeight + 12;
    if (frontispiece) {
        const int close = getCloseable() ? getShellCloseWidth(gui) + UiTheme::scaled(gui, 24) : 0;
        const int titleWidth = wideMenu ? panelWidth * 43 / 100 : panelWidth - close;
        const auto masthead = gui->getTextManager()->measureText(title, 0, "masthead");
        const std::string role =
            masthead.first + 12 <= titleWidth && masthead.second <= panelHeight / 5 ? "masthead" : "title";
        const int height = gui->getTextManager()->measureText(title, std::max(1, titleWidth), role).second;
        if (wideMenu) {
            const int gap = panelHeight / 24;
            const int rows = std::min(static_cast<int>(options.size()), panelHeight / rowHeight);
            headerHeight = std::max(height + gap + 8, (panelHeight + height + gap - rows * rowHeight) / 2);
        } else {
            headerHeight = std::max(headerHeight, height + hintHeight + 24);
        }
        renderFrontispiece(gui, *rect, height, role);
    }
    auto absolute = [&](SDL_Rect value) {
        value.x += rect->x;
        value.y += rect->y;
        return std::make_shared<SDL_Rect>(value);
    };
    const auto focusInk = gui->isHighContrast() ? UiTheme::Ivory : UiTheme::Accent;
    if (compactLayout) {
        for (int page = 0; page <= (characterChoices ? 2 : 1); ++page) {
            auto target = pageRect(page);
            UiTheme::plate(gui, *absolute(target), pressedTarget == PAGE_TARGET + page, true, page == activePage,
                           hoveredTarget == PAGE_TARGET + page);
            const auto label = characterChoices ? (page == 0   ? "Class"
                                                   : page == 1 ? "Race"
                                                               : "Preview")
                                                : (page == 0 ? "Choices" : "Details");
            gui->getTextManager()->drawTextStyled(label, absolute(target), "small", UiTheme::Text, true);
        }
    }
    for (int column = 0; !textInputMode && column <= (characterChoices ? 1 : 0); ++column) {
        if (compactLayout && activePage != column)
            continue;
        const auto bounds = listRect(column);
        const auto &values = column == 1 ? races : options;
        auto &offset = column == 1 ? raceOffset : listOffset;
        const int selected = column == 1 ? selectedRaceIndex : selectedIndex;
        const int visibleRows = std::max(1, bounds.h / rowHeight);
        if (selected >= 0)
            offset = std::clamp(offset, std::max(0, selected - visibleRows + 1), selected);
        offset = std::clamp(offset, 0, std::max(0, static_cast<int>(values.size()) - visibleRows));
        if (characterChoices && !compactLayout) {
            gui->getTextManager()->drawTextStyled(column == 0 ? "Class" : "Race",
                                                  absolute({bounds.x, bounds.y - hintHeight - 4, bounds.w, hintHeight}),
                                                  "small", activeColumn == column ? UiTheme::Accent : UiTheme::Muted);
        }
        for (int row = 0; row < visibleRows && offset + row < static_cast<int>(values.size()); ++row) {
            const int index = offset + row;
            const auto &option = values[index];
            SDL_Rect rowRect{bounds.x, bounds.y + row * rowHeight, bounds.w, rowHeight - 6};
            const int target = index + (column == 1 ? RACE_TARGET : 0);
            const bool focused = focusRegion == (column == 0 ? FocusRegion::Choices : FocusRegion::Race);
            const bool current = index == selected;
            if (frontispiece || characterChoices || current || target == hoveredTarget || target == pressedTarget) {
                UiTheme::plate(gui, *absolute(rowRect), target == pressedTarget, option.enabled, current && focused,
                               target == hoveredTarget || current);
            } else {
                UiTheme::fill(gui->getRenderer(), *absolute({rowRect.x, rowRect.y + rowRect.h, rowRect.w, 1}),
                              UiTheme::Border);
            }
            const auto ink = option.enabled ? UiTheme::Text : UiTheme::Muted;
            if (frontispiece) {
                if (current) {
                    const int textWidth = gui->getTextManager()->measureText(option.label, 0, labelRole).first;
                    const int space = (rowRect.w - textWidth) / 2;
                    const int width = space - rowRect.h;
                    if (width > rowRect.h / 2) {
                        const int middle = rowRect.y + rowRect.h / 2;
                        for (const int x : {rowRect.x + rowRect.h / 2, rowRect.x + rowRect.w - space + rowRect.h / 2})
                            UiTheme::rule(gui, *absolute({x, middle, width, 1}));
                    }
                }
                gui->getTextManager()->drawTextStyled(option.label,
                                                      absolute({rowRect.x + 10, rowRect.y, rowRect.w - 20, rowRect.h}),
                                                      labelRole, ink, true);
            } else {
                const std::string marker = current ? "> " : "  ";
                gui->getTextManager()->drawTextStyled(
                    marker + option.label, absolute({rowRect.x + 10, rowRect.y + 5, rowRect.w - 20, rowRect.h - 10}),
                    labelRole, ink);
            }
        }
        if (static_cast<int>(values.size()) > visibleRows) {
            const auto range = std::to_string(offset + 1) + "-" +
                               std::to_string(std::min(offset + visibleRows, static_cast<int>(values.size()))) + " / " +
                               std::to_string(values.size());
            const auto count = absolute({bounds.x, bounds.y + bounds.h + 4, bounds.w, hintHeight});
            if (frontispiece)
                UiTheme::paper(gui, *count);
            gui->getTextManager()->drawTextStyled(range, count, "small", UiTheme::Muted, frontispiece);
        }
    }
    if (textInputMode) {
        const auto inputRect = this->inputRect();
        const auto field = absolute(inputRect);
        const auto selected = gui->isHighContrast() ? SDL_Color{62, 51, 35, 255} : UiTheme::Selection;
        const auto background = gui->isHighContrast() ? UiTheme::Ink : UiTheme::Background;
        UiTheme::fill(gui->getRenderer(), *field, inputSelectAll ? selected : background);
        UiTheme::stroke(gui->getRenderer(), *field, focusRegion == FocusRegion::Choices ? focusInk : UiTheme::Border);
        std::string visibleInput = inputText + (focusRegion == FocusRegion::Choices ? "|" : "");
        while (visibleInput.size() > 1 &&
               gui->getTextManager()->measureText(visibleInput, 0, "body").first > inputRect.w - 32) {
            visibleInput.erase(0, 1);
            while (!visibleInput.empty() && (static_cast<unsigned char>(visibleInput[0]) & 0xc0) == 0x80) {
                visibleInput.erase(0, 1);
            }
        }
        gui->getTextManager()->drawTextStyled(
            visibleInput, absolute({inputRect.x + 16, inputRect.y + 16, inputRect.w - 32, inputRect.h - 32}), "body",
            UiTheme::Text);
        gui->getTextManager()->drawTextStyled(
            inputPrompt,
            absolute({inputRect.x, inputRect.y + inputRect.h + 24, inputRect.w,
                      std::max(1, panelHeight - footerHeight - inputRect.y - inputRect.h - 24)}),
            "body", UiTheme::Muted);
    } else if (!compactLayout || activePage == (characterChoices ? 2 : 1)) {
        const auto detail = absolute(detailRect());
        renderDetail(gui, detail, frameTime);
        if (focusRegion == FocusRegion::Details)
            UiTheme::stroke(gui->getRenderer(), *detail, focusInk);
        if (detailHeight > detail->h) {
            if (characterChoices && focusRegion == FocusRegion::Details)
                navigationHint = "PgUp/PgDn: scroll | Tab: focus | Enter: begin | Esc: back";
            SDL_Rect track{detail->x + detail->w - 4, detail->y, 4, detail->h};
            UiTheme::fill(gui->getRenderer(), track, UiTheme::Border);
            const int thumbHeight = std::max(16, detail->h * detail->h / detailHeight);
            track.y += detailOffset * (detail->h - thumbHeight) / std::max(1, detailHeight - detail->h);
            track.h = thumbHeight;
            UiTheme::fill(gui->getRenderer(), track, focusInk);
        }
    }
    UiTheme::plate(gui, *absolute(backRect()), pressedTarget == BACK_TARGET, true, focusRegion == FocusRegion::Back,
                   hoveredTarget == BACK_TARGET);
    UiTheme::plate(gui, *absolute(actionRect()), pressedTarget == CONFIRM_TARGET, canConfirm(),
                   focusRegion == FocusRegion::Confirm, hoveredTarget == CONFIRM_TARGET);
    gui->getTextManager()->drawTextStyled(backLabel, absolute(backRect()), "plate", UiTheme::Text, true);
    gui->getTextManager()->drawTextStyled(actionLabel, absolute(actionRect()), "plate",
                                          canConfirm() ? UiTheme::Text : UiTheme::Muted, true);
    gui->getTextManager()->drawTextStyled(navigationHint, absolute(hintRect()), "small", UiTheme::Muted, true);
}

std::string CGameCampaignBrowserPanel::awaitChoice() {
    return gui_async::run(this->ptr<CGameCampaignBrowserPanel>(), awaitChoiceAsync());
}

vstd::task<std::string> CGameCampaignBrowserPanel::awaitChoiceAsync() {
    auto self = this->ptr<CGameCampaignBrowserPanel>();
    return gui_async::until([self]() { return self->choice != nullptr || !self->getGui(); },
                            [self]() { return self->choice ? *self->choice : ""; });
}

bool CGameCampaignBrowserPanel::hasChoice() { return choice != nullptr; }

std::string CGameCampaignBrowserPanel::getSelectedId() { return selectedId; }

void CGameCampaignBrowserPanel::setSelectedId(std::string value) { selectedId = value; }

std::string CGameCampaignBrowserPanel::getDetailText() { return detailText; }

bool CGameCampaignBrowserPanel::showsParagraph(const DetailParagraph &paragraph) const {
    const int top = paragraph.y - detailOffset;
    const int bottom = top + paragraph.height;
    // A description taller than the viewport must still be readable by scrolling within it.
    if (characterChoices && paragraph.height <= textBounds.h)
        return top >= 0 && bottom <= textBounds.h;
    return bottom > 0 && top < textBounds.h;
}

std::string CGameCampaignBrowserPanel::getVisibleDetailText() const {
    std::string visible;
    for (const auto &paragraph : detailParagraphs)
        if (showsParagraph(paragraph))
            visible += paragraph.text + "\n";
    return visible;
}

void CGameCampaignBrowserPanel::setDetailText(std::string value) {
    detailText = std::move(value);
    detailMeasuredWidth = 0;
    detailOffset = 0;
}

void CGameCampaignBrowserPanel::renderDetail(std::shared_ptr<CGui> gui, std::shared_ptr<SDL_Rect> rect, int frameTime) {
    if (!gui || !rect || rect->w <= 0 || rect->h <= 0)
        return;
    auto image = UiArtwork::texture(gui, detailImage);
    const int pad = characterChoices ? std::min({UiTheme::scaled(gui, 12), rect->w / 12, rect->h / 8}) : 0;
    const bool tight = characterChoices && rect->h < 8 * measuredLabelLine;
    const int verticalPad = tight ? std::min(pad, 4) : pad;
    const int sectionGap = characterChoices && !tight ? measuredLabelLine / 2 : 0;
    const SDL_Rect inner{rect->x + pad, rect->y + verticalPad, rect->w - 2 * pad, rect->h - 2 * verticalPad};
    // On the preview tab the entire parchment is available, even when the choice lists need separate tabs.
    const bool stacked = compactLayout && (!characterChoices || inner.w < 480 * gui->getTextScale());
    const auto artwork = UiArtwork::layout(gui, image, inner, stacked);
    artworkBounds = artwork.image;
    textBounds = artwork.text;
    auto textRect = std::make_shared<SDL_Rect>(textBounds);
    if (detailMeasuredWidth != textRect->w || detailMeasuredTextScale != gui->getTextScale() ||
        detailMeasuredInset != artwork.inset || detailMeasuredGap != sectionGap) {
        detailParagraphs.clear();
        int y = artwork.inset;
        const int lineHeight = gui->getTextManager()->measureText("Ag", textRect->w, "body").second;
        std::istringstream lines(detailText);
        std::string line;
        while (std::getline(lines, line)) {
            if ((compactLayout || characterChoices) && line.empty()) {
                y += sectionGap;
                continue;
            }
            std::size_t offset = 0;
            do {
                auto end = std::min(offset + 1024, line.size());
                while (end < line.size() && end > offset && (static_cast<unsigned char>(line[end]) & 0xc0) == 0x80)
                    --end;
                const auto part = line.substr(offset, end - offset);
                const bool heading =
                    selectedIndex >= 0 && detailParagraphs.empty() && part.starts_with(options[selectedIndex].label);
                const auto role = heading ? "heading" : "body";
                const int height =
                    std::max(lineHeight, gui->getTextManager()->measureText(part, textRect->w, role).second);
                detailParagraphs.push_back({part, y, height, heading});
                y += height;
                offset = end;
            } while (offset < line.size());
        }
        detailMeasuredWidth = textRect->w;
        detailMeasuredTextScale = gui->getTextScale();
        detailMeasuredInset = artwork.inset;
        detailMeasuredGap = sectionGap;
    }
    detailHeight =
        detailParagraphs.empty() ? artwork.inset : detailParagraphs.back().y + detailParagraphs.back().height;
    detailHeight += 2 * verticalPad;
    detailOffset = std::clamp(detailOffset, 0, std::max(0, detailHeight - rect->h));
    if (!stacked && artworkBounds.w > 0)
        artworkBounds.y = inner.y;
    UiArtwork::draw(gui, image, artworkBounds, inner, stacked ? detailOffset : 0);
    for (const auto &paragraph : detailParagraphs)
        if (showsParagraph(paragraph))
            gui->getTextManager()->drawTextStyled(paragraph.text, textRect, paragraph.heading ? "heading" : "body",
                                                  paragraph.heading ? UiTheme::Accent : UiTheme::Text, false,
                                                  paragraph.y - detailOffset);
}

void CGameCampaignBrowserPanel::clickSelect(std::shared_ptr<CGui> gui) {
    // Selection begins only after SELECT confirms a highlighted campaign; the
    // button is inert until one is picked from the title column.
    if (!canConfirm()) {
        return;
    }
    choice = std::make_shared<std::string>(textInputMode ? inputText : selectedId);
    close();
}

void CGameCampaignBrowserPanel::clickCancel(std::shared_ptr<CGui> gui) {
    choice = std::make_shared<std::string>("");
    close();
}

bool CGameCampaignBrowserPanel::keyboardEvent(std::shared_ptr<CGui> gui, SDL_EventType type, SDL_Keycode key) {
    if (type == SDL_EVENT_KEY_DOWN && key == SDLK_ESCAPE) {
        // Escape is a cancel path: it resolves the browser to an empty stable id.
        clickCancel(gui);
    } else if (managedChoices && type == SDL_EVENT_KEY_DOWN) {
        if (key == SDLK_TAB) {
            moveFocus((SDL_GetModState() & SDL_KMOD_SHIFT) != 0);
        } else if (key == SDLK_RETURN || key == SDLK_KP_ENTER ||
                   (key == SDLK_SPACE && (!textInputMode || focusRegion != FocusRegion::Choices))) {
            focusRegion == FocusRegion::Back ? clickCancel(gui) : clickSelect(gui);
        } else if (textInputMode && focusRegion == FocusRegion::Choices) {
            if (key == SDLK_BACKSPACE) {
                if (inputSelectAll) {
                    inputText.clear();
                } else if (!inputText.empty()) {
                    do {
                        const auto last = static_cast<unsigned char>(inputText.back());
                        inputText.pop_back();
                        if ((last & 0xc0) != 0x80)
                            break;
                    } while (!inputText.empty());
                }
                inputSelectAll = false;
            } else if (key == SDLK_A && (SDL_GetModState() & SDL_KMOD_CTRL)) {
                inputSelectAll = true;
            } else if (key == SDLK_DELETE && inputSelectAll) {
                inputText.clear();
                inputSelectAll = false;
            }
        } else if (focusRegion == FocusRegion::Confirm || focusRegion == FocusRegion::Back) {
            if (key == SDLK_LEFT || key == SDLK_RIGHT)
                setFocusRegion(key == SDLK_LEFT ? FocusRegion::Back : FocusRegion::Confirm);
        } else if (!textInputMode && compactLayout && (key == SDLK_LEFT || key == SDLK_RIGHT)) {
            const int count = characterChoices ? 3 : 2;
            const bool previous = key == SDLK_LEFT;
            selectPage((activePage + (previous ? count - 1 : 1)) % count);
        } else if (focusRegion == FocusRegion::Details && (key == SDLK_UP || key == SDLK_DOWN)) {
            scrollDetail((key == SDLK_UP ? -1 : 1) * hintHeight);
        } else if (key == SDLK_UP || key == SDLK_DOWN) {
            moveSelection(key == SDLK_UP ? -1 : 1);
        } else if ((key == SDLK_LEFT || key == SDLK_RIGHT) && characterChoices) {
            setFocusRegion(key == SDLK_LEFT ? FocusRegion::Choices : FocusRegion::Race);
        } else if (key == SDLK_PAGEUP || key == SDLK_PAGEDOWN) {
            scrollDetail((key == SDLK_PAGEUP ? -1 : 1) * std::max(40, detailRect().h - 40));
        } else if (focusRegion == FocusRegion::Details && (key == SDLK_HOME || key == SDLK_END)) {
            scrollDetail(key == SDLK_HOME ? -detailHeight : detailHeight);
        } else if (key == SDLK_HOME) {
            selectIndex(0, activeColumn);
        } else if (key == SDLK_END) {
            const auto &values = activeColumn == 1 ? races : options;
            selectIndex(static_cast<int>(values.size()) - 1, activeColumn);
        }
    }
    return true;
}

bool CGameCampaignBrowserPanel::mouseEvent(std::shared_ptr<CGui> gui, SDL_EventType type, int button, int x, int y) {
    if (!managedChoices) {
        return CGamePanel::mouseEvent(gui, type, button, x, y);
    }
    if (button == SDL_BUTTON_LEFT) {
        const int target = hitTarget(x, y);
        if (type == SDL_EVENT_MOUSE_BUTTON_DOWN) {
            pressedTarget = target;
        } else if (type == SDL_EVENT_MOUSE_BUTTON_UP) {
            const bool activate = target >= 0 && target == pressedTarget;
            pressedTarget = -1;
            if (activate) {
                if (target == CONFIRM_TARGET) {
                    setFocusRegion(FocusRegion::Confirm);
                    clickSelect(gui);
                } else if (target == BACK_TARGET) {
                    setFocusRegion(FocusRegion::Back);
                    clickCancel(gui);
                } else if (target == INPUT_TARGET) {
                    setFocusRegion(FocusRegion::Choices);
                } else if (target == DETAIL_TARGET) {
                    setFocusRegion(FocusRegion::Details);
                } else if (target >= PAGE_TARGET) {
                    selectPage(target - PAGE_TARGET);
                } else {
                    activeColumn = target >= RACE_TARGET ? 1 : 0;
                    setFocusRegion(activeColumn == 0 ? FocusRegion::Choices : FocusRegion::Race);
                    selectIndex(target - (activeColumn == 1 ? RACE_TARGET : 0), activeColumn);
                }
            }
        }
    }
    return true;
}

bool CGameCampaignBrowserPanel::mouseMotionEvent(std::shared_ptr<CGui> gui, SDL_EventType type, int x, int y, int xrel,
                                                 int yrel) {
    if (managedChoices) {
        hoveredTarget = hitTarget(x, y);
        return true;
    }
    return CGamePanel::mouseMotionEvent(gui, type, x, y, xrel, yrel);
}

bool CGameCampaignBrowserPanel::mouseWheelEvent(std::shared_ptr<CGui> gui, SDL_EventType type, int x, int y, int wheelX,
                                                int wheelY) {
    if (managedChoices) {
        if (textInputMode)
            return true;
        if ((!compactLayout || activePage == (characterChoices ? 2 : 1)) && containsPoint(detailRect(), x, y)) {
            setFocusRegion(FocusRegion::Details);
            scrollDetail(-wheelY * 48);
        } else {
            if (!compactLayout)
                activeColumn = characterChoices && containsPoint(listRect(1), x, y) ? 1 : 0;
            setFocusRegion(activeColumn == 0 ? FocusRegion::Choices : FocusRegion::Race);
            moveSelection(-wheelY);
        }
    }
    return true;
}

bool CGameCampaignBrowserPanel::mouseCancelEvent(std::shared_ptr<CGui> gui, SDL_EventType type) {
    hoveredTarget = -1;
    pressedTarget = -1;
    return managedChoices || CGamePanel::mouseCancelEvent(gui, type);
}
