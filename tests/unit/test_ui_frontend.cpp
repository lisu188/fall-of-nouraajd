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
#include "core/CGame.h"
#include "test_sdl_helpers.h"
#include "core/CController.h"
#include "core/CGameContext.h"
#include "core/CJsonUtil.h"
#include "core/CMap.h"
#include "core/CScopeExit.h"
#include "core/CStats.h"
#include "core/CTypeRegistration.h"
#include "core/CTypes.h"
#include "gui/CGui.h"
#include "gui/CLayout.h"
#include "gui/CTextManager.h"
#include "gui/CUiArtwork.h"
#include "gui/CSdlNativeResources.h"
#include "gui/object/CWidget.h"
#include "gui/panel/CGameCampaignBrowserPanel.h"
#include "gui/panel/CGameCampaignPanel.h"
#define GAME_UNIT_TESTS
#include "gui/panel/CGameTextPanel.h"
#undef GAME_UNIT_TESTS
#include "handler/CGuiHandler.h"
#include "handler/CObjectHandler.h"
#include "object/CPlayer.h"
#include "test_harness.h"
#include <cstdio>
#include <cstdint>
#include <vector>

#include <pybind11/embed.h>

namespace {
void renderBrowser(const std::shared_ptr<CGameCampaignBrowserPanel> &browser, const std::shared_ptr<CGui> &gui,
                   const std::shared_ptr<SDL_Rect> &bounds) {
    if (!browser->getLayout())
        browser->setLayout(std::make_shared<CLayout>());
    browser->getLayout()->setRuntimeRect(bounds);
    browser->renderObject(gui, bounds, 0);
}

void testChoiceParsingPreservesOrderAndRejectsAmbiguousIds() {
    const auto choices = CGameCampaignBrowserPanel::parseChoices(R"([
        {"id":"zeta","label":"Same","detail":"First"},
        {"id":"alpha","label":"Same","detail":"Second","enabled":false}
    ])");
    expect_true(choices.size() == 2 && choices[0].id == "zeta" && choices[1].id == "alpha",
                "ordered choices must preserve caller order even when labels are equal");
    expect_true(choices[0].enabled && !choices[1].enabled, "unavailable choices must stay unavailable");
    expect_true(!choices[0].selected && !choices[1].selected, "legacy choices retain their default selection behavior");
    for (const auto *invalid :
         {R"({})", R"([{"id":"","label":"Empty"}])", R"([{"id":"same","label":"One"},{"id":"same","label":"Two"}])",
          R"([{"id":"missingLabel"}])", R"([{"id":"one","label":"One","image":42}])",
          R"([{"id":"one","label":"One","selected":"true"}])", R"([{"id":"one","label":"One","selected":1}])",
          R"([{"id":"one","label":"One","selected":null}])",
          R"([{"id":"one","label":"One","selected":true},{"id":"two","label":"Two","selected":true}])",
          R"([{"id":"one","label":"One","image":"images/../secret.png"}])"}) {
        bool rejected = false;
        try {
            CGameCampaignBrowserPanel::parseChoices(invalid);
        } catch (const std::exception &) {
            rejected = true;
        }
        expect_true(rejected, "malformed or ambiguous choices must be rejected");
    }
}

void testChoiceRestoresDisabledRecipeWithoutConfirmingIt() {
    auto browser = std::make_shared<CGameCampaignBrowserPanel>();
    const auto options = CGameCampaignBrowserPanel::parseChoices(R"([
        {"id":"healing","label":"Potion","detail":"90 gold","selected":false},
        {"id":"mana","label":"Potion","detail":"640 gold. Missing reagents. Craft failed.",
         "enabled":false,"selected":true}
    ])");
    browser->configureChoices("Alchemy", options, "Craft", "Leave station");
    expect_true(browser->getSelectedId() == "mana" && browser->getDetailText().find("640 gold") != std::string::npos &&
                    browser->getDetailText().find("Craft failed") != std::string::npos,
                "a previously crafted recipe keeps its stable selection and matching result even when now unavailable");
    expect_true(!browser->hasChoice(), "restoring a selection never commits another craft");
    browser->clickSelect(nullptr);
    expect_true(!browser->hasChoice(), "the restored recipe cannot craft again with missing ingredients");
    browser->keyboardEvent(nullptr, SDL_EVENT_KEY_DOWN, SDLK_UP);
    expect_true(browser->getSelectedId() == "healing" && browser->getDetailText().find("90 gold") != std::string::npos,
                "restoring selection preserves authored order and permits navigation to another recipe");
    browser->keyboardEvent(nullptr, SDL_EVENT_KEY_DOWN, SDLK_RETURN);
    expect_true(browser->awaitChoice() == "healing", "another available recipe still requires explicit confirmation");
}

void testRestoredChoiceRemainsVisibleAfterMeasuringLargeText() {
    auto gui = std::make_shared<CGui>();
    gui->setNumericProperty("width", 1280);
    gui->setNumericProperty("height", 720);
    gui->applyUiPreferences(R"({"uiScale":100,"textScale":200})");
    auto browser = std::make_shared<CGameCampaignBrowserPanel>();
    std::vector<CGameCampaignBrowserPanel::ChoiceOption> rows;
    for (int index = 0; index < 50; ++index)
        rows.push_back({std::to_string(index), "Recipe", "Details", true});
    rows.back().selected = true;
    browser->configureChoices("Alchemy", rows, "Craft", "Leave station");
    renderBrowser(browser, gui, std::make_shared<SDL_Rect>(SDL_Rect{0, 0, 1200, 676}));
    const auto viewport = browser->getChoiceViewport();
    const int rowHeight = std::max(44, gui->getTextManager()->measureText("> Recipe", viewport.w - 20).second + 16);
    const int visibleRows = std::max(1, viewport.h / rowHeight);
    const int x = viewport.x + viewport.w / 2;
    const int y = viewport.y + (visibleRows - 1) * rowHeight + rowHeight / 2;
    browser->mouseEvent(gui, SDL_EVENT_MOUSE_BUTTON_DOWN, SDL_BUTTON_LEFT, x, y);
    browser->mouseEvent(gui, SDL_EVENT_MOUSE_BUTTON_UP, SDL_BUTTON_LEFT, x, y);
    expect_true(browser->getSelectedId() == "49" && !browser->hasChoice(),
                "the restored final recipe remains visible and hit-testable after enlarged labels are measured");
    gui->applyUiPreferences("{}");
}

void testArtworkPreservesAspectAndReclaimsMissingImages() {
    const SDL_Rect bounds{20, 30, 900, 500};
    const auto landscape = UiArtwork::fit(1200, 600, bounds);
    const auto portrait = UiArtwork::fit(600, 1200, bounds);
    expect_true(landscape.w == 900 && landscape.h == 450 && portrait.w == 250 && portrait.h == 500,
                "authored artwork fits inside its bounds without distorting its aspect ratio");
    auto gui = std::make_shared<CGui>();
    const fn::sdl::TexturePtr texture(SDL_CreateTexture(gui->getRenderContext().getRenderer(), SDL_PIXELFORMAT_RGBA8888,
                                                        SDL_TEXTUREACCESS_STATIC, 600, 1200));
    expect_true(texture != nullptr, "offscreen artwork fixture texture is available");
    const auto wide = UiArtwork::layout(gui, texture.get(), bounds, false);
    expect_true(wide.image.w > 0 && wide.image.x + wide.image.w < wide.text.x && wide.inset == 0,
                "wide campaign artwork and readable text occupy separate columns");
    const auto compact = UiArtwork::layout(gui, texture.get(), bounds, true);
    expect_true(compact.image.h <= bounds.h / 4 && compact.inset > compact.image.h && compact.text.w == bounds.w,
                "compact artwork becomes a modest thumbnail above full-width scrolling text");
    const auto missing = UiArtwork::layout(gui, nullptr, bounds, false);
    expect_true(missing.image.w == 0 && missing.text.w == bounds.w && missing.inset == 0,
                "missing artwork returns all available space to the text");

    auto browser = std::make_shared<CGameCampaignBrowserPanel>();
    browser->configureChoices("Campaign", CGameCampaignBrowserPanel::parseChoices(R"([
        {"id":"first","label":"First","detail":"Introduction","image":"images/missing-artwork.png"},
        {"id":"second","label":"Second","detail":"Another introduction"}
    ])"),
                              "Begin", "Back");
    renderBrowser(browser, gui, std::make_shared<SDL_Rect>(SDL_Rect{0, 0, 1800, 1000}));
    expect_true(browser->getSelectedImage() == "images/missing-artwork.png" && browser->getArtworkBounds().w == 0 &&
                    browser->getTextBounds().w == browser->getDetailViewport().w,
                "selected optional artwork remains attached to its choice and missing assets reclaim the column");
    browser->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_DOWN);
    expect_true(browser->getSelectedImage().empty() && !browser->hasChoice(),
                "moving to an unillustrated choice clears the previous image without confirming anything");

    auto reader = std::make_shared<CGameCampaignPanel>();
    reader->setArtwork("images/missing-artwork.png");
    reader->setBody("A readable chapter introduction.");
    reader->renderBody(gui, std::make_shared<SDL_Rect>(bounds), 0);
    expect_true(reader->getArtworkBounds().w == 0 && reader->getTextBounds().w == bounds.w,
                "chapter readers also reclaim absent artwork space");
}

void testChoiceSelectionRequiresConfirmationAndBlocksDisabledRows() {
    auto browser = std::make_shared<CGameCampaignBrowserPanel>();
    browser->configureChoices("Inventory",
                              {{"disabled", "Same", "Not available", false}, {"available", "Same", "Ready", true}},
                              "Use", "Back");
    expect_true(!browser->hasChoice(), "previewing the initial row must not confirm a choice");
    browser->clickSelect(nullptr);
    expect_true(!browser->hasChoice(), "disabled preview rows cannot be confirmed");
    browser->keyboardEvent(nullptr, SDL_EVENT_KEY_DOWN, SDLK_DOWN);
    expect_true(browser->getSelectedId() == "available" && browser->getDetailText().find("Ready") != std::string::npos,
                "keyboard selection must update the stable id and description together");
    expect_true(!browser->hasChoice(), "moving selection must not activate it");
    browser->keyboardEvent(nullptr, SDL_EVENT_KEY_DOWN, SDLK_RETURN);
    expect_true(browser->awaitChoice() == "available", "Enter confirms the highlighted enabled stable id");
}

void testFrontispieceKeepsTheChartClearAndUsesTheDrawnActions() {
    auto gui = std::make_shared<CGui>();
    auto browser = std::make_shared<CGameCampaignBrowserPanel>();
    const auto menu = [&]() {
        browser->configureChoices("Fall of Nouraajd",
                                  {{"continue", "Continue", "No save", false},
                                   {"new", "New adventure", "Choose a campaign", true},
                                   {"quit", "Quit", "Leave the game", true}},
                                  "Open", "Quit");
    };
    menu();
    const auto bounds = std::make_shared<SDL_Rect>(SDL_Rect{0, 0, 1800, 1000});
    renderBrowser(browser, gui, bounds);
    const auto choices = browser->getChoiceViewport();
    const auto details = browser->getDetailViewport();
    const auto action = browser->getConfirmationBounds();
    expect_true(browser->getBoolProperty("uiFrontispiece") && choices.x + choices.w < bounds->w / 2 &&
                    details.x > bounds->w / 2 && details.y > bounds->h / 2,
                "the title menu leaves the upper right polar chart unobstructed");
    expect_true(action.y > details.y + details.h && action.x >= details.x &&
                    action.x + action.w <= details.x + details.w,
                "the confirmation plate belongs below the description on the same sheet");
    auto confirm = [&]() {
        for (auto type : {SDL_EVENT_MOUSE_BUTTON_DOWN, SDL_EVENT_MOUSE_BUTTON_UP})
            browser->mouseEvent(gui, type, SDL_BUTTON_LEFT, action.x + action.w / 2, action.y + action.h / 2);
    };
    confirm();
    expect_true(!browser->hasChoice(), "the unavailable Continue plate remains inert");
    browser->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_TAB);
    browser->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_TAB);
    browser->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_DOWN);
    confirm();
    expect_true(browser->hasChoice() && browser->awaitChoice() == "new", "the drawn Open plate confirms the selection");

    menu();
    gui->applyUiPreferences(R"({"uiScale":200,"textScale":200,"highContrast":true})");
    const auto compact = std::make_shared<SDL_Rect>(SDL_Rect{0, 0, 1202, 676});
    renderBrowser(browser, gui, compact);
    browser->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_TAB);
    renderBrowser(browser, gui, compact);
    const auto preview = browser->getDetailViewport();
    expect_true(browser->isCompactLayout() && browser->getActivePage() == 1 && preview.h > 0 &&
                    preview.y + preview.h < browser->getConfirmationBounds().y && !browser->hasChoice(),
                "large text exposes a separate details page clear of the actions");
    browser->configureTextInput("Save", "Name", "A test save");
    renderBrowser(browser, gui, compact);
    const SDL_Rect sample{compact->w / 2, browser->getShellHeaderHeight(gui) + 22, 1, 1};
    SDL_Color color{255, 255, 255, 255};
    expect_true(!browser->getBoolProperty("uiFrontispiece") &&
                    readTestPixels(gui->getRenderer(), &sample, SDL_PIXELFORMAT_RGBA32, &color, sizeof(color)) &&
                    color.r < 100 && color.g < 100 && color.b < 100,
                "reusing the chooser restores a dark selected name field in high contrast");
    gui->applyUiPreferences("{}");
}

void testShortMenusFitTheLongestPreviewAndRestoreTheDefaultBounds() {
    auto gui = std::make_shared<CGui>();
    gui->setLayout(std::make_shared<CLayout>());
    gui->getLayout()->setRuntimeRect(0, 0, 1920, 1080);
    auto browser = std::make_shared<CGameCampaignBrowserPanel>();
    auto layout = std::make_shared<CCenteredLayout>();
    layout->setRect(0, 0, 1804, 1015);
    browser->setLayout(layout);
    gui->pushChild(browser);
    const auto draw = [&]() {
        browser->renderShell(gui, layout->getRect(browser));
        auto bounds = layout->getRect(browser);
        browser->renderObject(gui, bounds, 0);
        return *bounds;
    };
    browser->configureChoices("New adventure",
                              {{"campaign", "Campaign", "Travel to the marches.", true},
                               {"scenario", "Scenario", "One\nTwo\nThree\nFour\nFive\nSix\nSeven", true}},
                              "Continue", "Back");
    const auto original = draw();
    const auto action = browser->getConfirmationBounds();
    browser->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_DOWN);
    const auto next = draw();
    expect_true(original.w == 1200 && original.h < 600 && original.x == 360 && original.y == 540 - original.h / 2,
                "short choice lists use a centered sheet with space left around it");
    expect_true(next.h == original.h && browser->getConfirmationBounds().y == action.y &&
                    browser->getVisibleDetailText().find("Seven") != std::string::npos && !browser->hasChoice(),
                "the longer preview fits without moving the confirmation plate or confirming a choice");
    browser->configureTextInput("Save", "Choose a name.", "Hearthfall");
    const auto name = draw();
    expect_true(name.w == 900 && name.h < 500 && browser->getInputText() == "Hearthfall",
                "save entry keeps a smaller sheet and the selected suggestion");
    const std::string preview = "Strength 14\nAgility 6\nStamina 11\nIntelligence 4\nHealth 77\nMana 98"
                                "\n\nStarting abilities\nStrike\n\nStarting equipment\nSword";
    browser->configureCharacterChoices(
        {{"warrior", "Warrior", "", true, {{"human", preview}}, "images/players/warrior.png"},
         {"scout", "Scout", "", true, {{"human", "Agility 10"}}}},
        {{"human", "Human", "Balanced", true}});
    const auto sheet = draw();
    const auto begin = browser->getConfirmationBounds();
    expect_true(sheet.w < 1804 && sheet.h < 900 && sheet.x == 960 - sheet.w / 2 && sheet.y == 540 - sheet.h / 2 &&
                    browser->getVisibleDetailText().ends_with("Begin adventure.\n"),
                "a wide character sheet leaves a margin around the parchment and fits the entire starter preview");
    browser->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_LEFT);
    browser->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_DOWN);
    const auto shorter = draw();
    expect_true(browser->getVisibleDetailText().starts_with("Scout / Human") && shorter.w == sheet.w &&
                    shorter.h == sheet.h && browser->getConfirmationBounds().y == begin.y && !browser->hasChoice(),
                "the character sheet and confirmation plate stay still while browsing different classes");
    std::vector<CGameCampaignBrowserPanel::ChoiceOption> rows;
    for (int index = 0; index < 20; ++index)
        rows.push_back({std::to_string(index), "Row", "", true});
    browser->configureChoices("Options", rows, "Open", "Back");
    const auto longList = draw();
    expect_true(longList.w == 1804 && longList.h == 1015, "a long list regains the authored full-size chooser");
    browser->close();
}

void testChoiceCancellationAndLongLists() {
    auto browser = std::make_shared<CGameCampaignBrowserPanel>();
    std::vector<CGameCampaignBrowserPanel::ChoiceOption> rows;
    for (int i = 0; i < 50; ++i)
        rows.push_back({std::to_string(i), "Row", std::to_string(i), true});
    browser->configureChoices("Long list", rows, "Choose", "Back");
    browser->keyboardEvent(nullptr, SDL_EVENT_KEY_DOWN, SDLK_END);
    expect_true(browser->getSelectedId() == "49", "End reaches entries beyond the visible first page");
    browser->keyboardEvent(nullptr, SDL_EVENT_KEY_DOWN, SDLK_HOME);
    expect_true(browser->getSelectedId() == "0", "Home returns to the first entry");
    browser->keyboardEvent(nullptr, SDL_EVENT_KEY_DOWN, SDLK_ESCAPE);
    expect_true(browser->hasChoice() && browser->awaitChoice().empty(), "Escape cancels a highlighted choice");
    browser->configureChoices("Empty", {}, "Choose", "Back");
    browser->clickSelect(nullptr);
    expect_true(!browser->hasChoice(), "empty lists cannot confirm a stale previous choice");
}

void testCharacterPreviewDoesNotStartUntilExplicitConfirmation() {
    auto browser = std::make_shared<CGameCampaignBrowserPanel>();
    browser->configureCharacterChoices(
        {{"warrior", "Warrior", "Strength 5", true, {{"river", "Strength 5\nAgility 7\nHealth 20"}}}},
        {{"human", "Human", "Balanced", true}, {"river", "River folk", "Agility +1", true}});
    browser->keyboardEvent(nullptr, SDL_EVENT_KEY_DOWN, SDLK_TAB);
    browser->keyboardEvent(nullptr, SDL_EVENT_KEY_DOWN, SDLK_DOWN);
    expect_true(browser->getDetailText().find("Agility 7") != std::string::npos &&
                    browser->getDetailText().find("Health 20") != std::string::npos,
                "the selected race must show the exact composed character preview");
    expect_true(!browser->hasChoice(), "choosing a class and race must not automatically begin the game");
    browser->clickSelect(nullptr);
    expect_true(browser->awaitCharacterChoice() == std::make_pair(std::string("warrior"), std::string("river")),
                "character confirmation returns both stable ids");
    browser->configureChoices("Reused browser", {{"first", "First", "", true}, {"second", "Second", "", true}},
                              "Choose", "Back");
    browser->keyboardEvent(nullptr, SDL_EVENT_KEY_DOWN, SDLK_DOWN);
    expect_true(browser->getSelectedId() == "second", "reusing the browser resets navigation to its active list");
}

void testNamedSaveInputEditingAndCancellation() {
    auto browser = std::make_shared<CGameCampaignBrowserPanel>();
    browser->configureTextInput("Save", "Name your adventure", "Suggested name");
    browser->appendInput("Before the gate");
    expect_true(browser->getInputText() == "Before the gate", "typing replaces the selected suggestion");
    browser->keyboardEvent(nullptr, SDL_EVENT_KEY_DOWN, SDLK_BACKSPACE);
    expect_true(browser->getInputText() == "Before the gat", "Backspace edits the current input");
    {
        const CScopeExit restoreModifiers([previous = SDL_GetModState()] noexcept { SDL_SetModState(previous); });
        SDL_SetModState(SDL_KMOD_NONE);
        browser->keyboardEvent(nullptr, SDL_EVENT_KEY_DOWN, SDLK_A);
        browser->appendInput("e");
        expect_true(browser->getInputText() == "Before the gate", "A without Ctrl keeps the existing name");
        SDL_SetModState(SDL_KMOD_LCTRL);
        browser->keyboardEvent(nullptr, SDL_EVENT_KEY_DOWN, SDLK_A);
        browser->appendInput("At the tower");
        expect_true(browser->getInputText() == "At the tower", "typing after Ctrl+A replaces the whole name");
    }
    browser->appendInput("\ninvalid");
    expect_true(browser->getInputText() == "At the tower", "control characters cannot enter a single-line name");
    browser->clickSelect(nullptr);
    expect_true(browser->awaitChoice() == "At the tower", "save name is returned only on confirmation");
    browser->configureTextInput("Save", "Name", "");
    browser->clickSelect(nullptr);
    expect_true(!browser->hasChoice(), "empty names cannot confirm");
    browser->appendInput("Discard me");
    const auto modifiers = SDL_GetModState();
    SDL_SetModState(SDL_KMOD_CTRL);
    browser->keyboardEvent(nullptr, SDL_EVENT_KEY_DOWN, SDLK_A);
    SDL_SetModState(modifiers);
    browser->appendInput("Replacement");
    expect_true(browser->getInputText() == "Replacement" && !browser->hasChoice(),
                "Ctrl+A reselects an edited save name without submitting it");
    browser->keyboardEvent(nullptr, SDL_EVENT_KEY_DOWN, SDLK_ESCAPE);
    expect_true(browser->awaitChoice().empty(), "Escape discards entered text");
}

void testManagedChoiceFocusReachesDetailsAndFooterActions() {
    auto gui = std::make_shared<CGui>();
    auto browser = std::make_shared<CGameCampaignBrowserPanel>();
    std::string longDetail;
    for (int line = 0; line < 80; ++line)
        longDetail += "Readable objective and reward details.\n";
    const std::vector<CGameCampaignBrowserPanel::ChoiceOption> options{{"first", "First", longDetail, true},
                                                                       {"second", "Second", "Another choice", true}};
    const auto bounds = std::make_shared<SDL_Rect>(SDL_Rect{0, 0, 1800, 1000});
    browser->configureChoices("Choose", options, "Accept", "Back");
    renderBrowser(browser, gui, bounds);
    auto actionPixel = [&]() {
        const auto action = browser->getConfirmationBounds();
        SDL_Rect pixel{action.x, action.y, 1, 1};
        Uint32 color = 0;
        readTestPixels(gui->getRenderer(), &pixel, SDL_PIXELFORMAT_RGBA32, &color, sizeof(color));
        return color;
    };
    const auto unfocusedAction = actionPixel();
    browser->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_TAB);
    browser->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_DOWN);
    expect_true(browser->getSelectedId() == "first" && browser->getDetailScrollOffset() > 0,
                "Tab reaches readable details and arrows scroll them without changing the choice");
    browser->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_TAB);
    renderBrowser(browser, gui, bounds);
    expect_true(unfocusedAction != actionPixel(), "the focused action has a visible focus border");
    browser->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_TAB);
    browser->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_SPACE);
    expect_true(browser->hasChoice() && browser->awaitChoice().empty(),
                "Tab reaches Back and Space cancels without confirming the preview");
    browser->configureChoices("Choose", options, "Accept", "Back");
    browser->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_SPACE);
    expect_true(browser->hasChoice() && browser->awaitChoice() == "first",
                "Space activates the initial selected choice just like Enter");
    browser->configureChoices("Locked", {{"locked", "Locked", "Missing requirement", false}}, "Accept", "Back");
    browser->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_TAB);
    browser->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_TAB);
    browser->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_SPACE);
    expect_true(!browser->hasChoice(), "a disabled action remains inert when reached by keyboard focus");
    browser->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_TAB);
    browser->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_RETURN);
    expect_true(browser->hasChoice() && browser->awaitChoice().empty(),
                "Enter on focused Back cancels a disabled choice");
}

void testManagedChoiceShiftTabUsesTheInputEventModifier() {
    auto gui = std::make_shared<CGui>();
    auto browser = std::make_shared<CGameCampaignBrowserPanel>();
    browser->configureChoices("Choose", {{"first", "First", "Details", true}}, "Accept", "Back");
    renderBrowser(browser, gui, std::make_shared<SDL_Rect>(SDL_Rect{0, 0, 1800, 1000}));
    gui->pushChild(browser);
    SDL_SetModState(SDL_KMOD_NONE);
    SDL_Event key{};
    key.type = SDL_EVENT_KEY_DOWN;
    key.key.key = SDLK_TAB;
    key.key.mod = SDL_KMOD_SHIFT;
    gui->event(&key);
    key.key.key = SDLK_RETURN;
    key.key.mod = SDL_KMOD_NONE;
    gui->event(&key);
    expect_true(browser->hasChoice() && browser->awaitChoice().empty(),
                "Shift+Tab reverses from choices to Back using the SDL event's modifier");
}

void testTextEntrySpaceAndCompactCharacterFooterFocus() {
    auto gui = std::make_shared<CGui>();
    auto browser = std::make_shared<CGameCampaignBrowserPanel>();
    browser->configureTextInput("Save", "Name", "Suggested");
    browser->appendInput("Before");
    renderBrowser(browser, gui, std::make_shared<SDL_Rect>(SDL_Rect{0, 0, 900, 676}));
    gui->pushChild(browser);
    SDL_Event input{};
    input.type = SDL_EVENT_KEY_DOWN;
    input.key.key = SDLK_SPACE;
    gui->event(&input);
    input = {};
    input.type = SDL_EVENT_TEXT_INPUT;
    input.text.text = " ";
    gui->event(&input);
    expect_true(!browser->hasChoice() && browser->getInputText() == "Before ",
                "Space remains printable text while the save-name field is focused");
    browser->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_TAB);
    gui->event(&input);
    expect_true(browser->getInputText() == "Before ",
                "text input cannot edit the name while a footer action has focus");
    browser->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_SPACE);
    expect_true(browser->hasChoice() && browser->awaitChoice() == "Before ",
                "Tab leaves the name field and Space activates the focused Save action");
    browser->configureCharacterChoices({{"warrior", "Warrior", "Health 20", true}},
                                       {{"human", "Human", "Balanced", true}});
    renderBrowser(browser, gui, std::make_shared<SDL_Rect>(SDL_Rect{0, 0, 900, 676}));
    browser->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_TAB);
    browser->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_TAB);
    expect_true(browser->getActivePage() == 2, "character focus reaches class, race and preview pages in order");
    browser->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_TAB);
    browser->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_TAB);
    browser->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_RETURN);
    expect_true(browser->hasChoice() && browser->awaitChoice().empty(),
                "compact character creation reaches both footer actions after its preview page");
}

void testCharacterBackPreservesPreviewWithoutConfirmingIt() {
    auto browser = std::make_shared<CGameCampaignBrowserPanel>();
    const std::vector<CGameCampaignBrowserPanel::ChoiceOption> classes = {{"warrior", "Warrior", "Strength", true},
                                                                          {"mage", "Mage", "Magic", true}};
    const std::vector<CGameCampaignBrowserPanel::ChoiceOption> races = {{"human", "Human", "Balanced", true},
                                                                        {"river", "River folk", "Agility", true}};
    browser->configureCharacterChoices(classes, races);
    browser->keyboardEvent(nullptr, SDL_EVENT_KEY_DOWN, SDLK_DOWN);
    browser->keyboardEvent(nullptr, SDL_EVENT_KEY_DOWN, SDLK_TAB);
    browser->keyboardEvent(nullptr, SDL_EVENT_KEY_DOWN, SDLK_DOWN);
    browser->keyboardEvent(nullptr, SDL_EVENT_KEY_DOWN, SDLK_ESCAPE);
    expect_true(browser->awaitCharacterChoice() == std::make_pair(std::string(), std::string()),
                "Back never confirms the previewed character");
    const auto previous = browser->getPreviewedCharacter();
    browser->configureCharacterChoices(classes, races, previous);
    expect_true(browser->getPreviewedCharacter() == std::make_pair(std::string("mage"), std::string("river")) &&
                    !browser->hasChoice(),
                "returning to character creation restores both selections for review");
    browser->configureCharacterChoices({classes[0]}, {races[0]}, previous);
    expect_true(browser->getPreviewedCharacter() == std::make_pair(std::string("warrior"), std::string("human")),
                "removed or no-longer-permitted options cannot be restored from remembered selections");
}

void testManagementPanelsReuseStateAndDoNotStack() {
    auto game = std::make_shared<CGame>();
    for (const auto &[name, builder] : *CTypes::builders())
        game->getObjectHandler()->registerType(name, builder);
    for (const auto &[id, type] : std::map<std::string, std::string>{{"inventoryPanel", "CGameInventoryPanel"},
                                                                     {"characterPanel", "CGameCharacterPanel"},
                                                                     {"questPanel", "CGameQuestPanel"}}) {
        game->getObjectHandler()->registerConfig(
            id, CJsonUtil::from_string("{\"class\":\"" + type + "\",\"properties\":{}}", id));
    }
    auto gui = std::make_shared<CGui>();
    expect_true(SDL_GetCurrentVideoDriver() && std::string(SDL_GetCurrentVideoDriver()) == "dummy",
                "frontend tests require isolated dummy video; never a visible fallback");
    game->setGui(gui);
    gui->setGame(game);
    game->setMap(std::make_shared<CMap>());
    auto handler = game->getGuiHandler();
    auto inventory = handler->openPanel("inventoryPanel");
    inventory->setStringProperty("frontendSelection", "kept");
    auto journal = handler->openPanel("questPanel");
    expect_true(!inventory->getGui() && journal->getGui() == gui, "opening Journal hides Inventory");
    auto reopened = handler->openPanel("inventoryPanel");
    expect_true(reopened == inventory && reopened->getStringProperty("frontendSelection") == "kept",
                "reopening a management panel preserves its inspected item and scroll state");
    expect_true(!journal->getGui(), "only one major management panel is attached");
    handler->flipPanel("characterPanel", "c");
    expect_true(!inventory->getGui(), "management hotkey switching returns immediately without nested modal waits");
    game->setMap(std::make_shared<CMap>());
    expect_true(handler->openPanel("inventoryPanel") != inventory,
                "a different map receives fresh management panels rather than stale object references");
    game->getContext()->shutdown();
}

void testNarrowFrontendKeepsChoicesAndPreviewOnKeyboardPages() {
    auto gui = std::make_shared<CGui>();
    auto browser = std::make_shared<CGameCampaignBrowserPanel>();
    browser->configureCharacterChoices(
        {{"warrior", "Warrior", "Health 20", true}},
        {{"human", "Human", "Balanced", true}, {"river", "River folk", "Agility +1", true}});
    renderBrowser(browser, gui, std::make_shared<SDL_Rect>(SDL_Rect{0, 0, 900, 676}));
    expect_true(browser->isCompactLayout() && browser->getActivePage() == 0,
                "narrow character creation presents one readable region at a time");
    browser->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_TAB);
    browser->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_DOWN);
    expect_true(browser->getActivePage() == 1 && browser->getDetailText().find("River folk") != std::string::npos,
                "Tab reaches race selection and arrows change the preview without starting");
    browser->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_TAB);
    expect_true(browser->getActivePage() == 2 && !browser->hasChoice(),
                "the character preview has its own keyboard-accessible page");
    renderBrowser(browser, gui, std::make_shared<SDL_Rect>(SDL_Rect{0, 0, 1800, 1000}));
    expect_true(!browser->isCompactLayout(), "a wide viewport restores the class, race and preview columns");
    browser->configureChoices("Choose", {{"one", "First", "Details", true}}, "Accept", "Back");
    renderBrowser(browser, gui, std::make_shared<SDL_Rect>(SDL_Rect{0, 0, 900, 676}));
    browser->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_TAB);
    expect_true(browser->getActivePage() == 1 && !browser->hasChoice(),
                "compact general choices expose details through Tab without activating the choice");
    browser->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_RETURN);
    expect_true(browser->awaitChoice() == "one", "explicit confirmation remains available from the details page");
}

void testCharacterPreviewReservesMarginsAndShowsWholeRows() {
    auto gui = std::make_shared<CGui>();
    auto browser = std::make_shared<CGameCampaignBrowserPanel>();
    const std::string stats = "Strength 14\nAgility 6\nStamina 11\nIntelligence 4\nHealth 77\nMana 98";
    browser->configureCharacterChoices(
        {{"warrior",
          "Warrior",
          "",
          true,
          {{"human", stats + "\n\nStarting abilities\nStrike\n\nStarting equipment\nSword"}},
          "images/players/warrior.png"}},
        {{"human", "Human", "Balanced", true}});
    const auto bounds = std::make_shared<SDL_Rect>(SDL_Rect{0, 0, 752, 564});
    renderBrowser(browser, gui, bounds);
    browser->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_TAB);
    browser->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_TAB);
    renderBrowser(browser, gui, bounds);
    const auto viewport = browser->getDetailViewport();
    const auto text = browser->getTextBounds();
    const auto art = browser->getArtworkBounds();
    expect_true(text.x > viewport.x && text.y > viewport.y && text.x + text.w < viewport.x + viewport.w &&
                    text.y + text.h < viewport.y + viewport.h,
                "character text stays inside the focus frame and clear of the scrollbar");
    expect_true(art.w > 0 && art.x + art.w < text.x && art.y >= text.y,
                "the 800x600 preview uses the space beside the portrait for character stats");
    expect_true(browser->getVisibleDetailText().find(stats) != std::string::npos,
                "the initial preview fits all six attributes through the Mana row");
    const auto lineHeight = gui->getTextManager()->measureText("Ag", text.w).second;
    browser->setDetailText("First\nSecond\nThird");
    browser->renderDetail(gui, std::make_shared<SDL_Rect>(SDL_Rect{0, 0, 700, 2 * lineHeight + 24}), 0);
    expect_true(browser->getVisibleDetailText() == "First\nSecond\n", "a sliver of a third line is not a readable row");
    browser->setDetailText(stats + "\n\nStarting abilities\nStrike\n\nStarting equipment\nSword");
    renderBrowser(browser, gui, bounds);
    browser->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_END);
    renderBrowser(browser, gui, bounds);
    expect_true(browser->getDetailScrollOffset() > 0 && browser->getVisibleDetailText().ends_with("Sword\n") &&
                    !browser->hasChoice(),
                "End exposes the complete final line without confirming the character");
    const auto endOffset = browser->getDetailScrollOffset();
    browser->mouseWheelEvent(gui, SDL_EVENT_MOUSE_WHEEL, viewport.x + 8, viewport.y + 8, 1, 0);
    renderBrowser(browser, gui, bounds);
    expect_true(browser->getDetailScrollOffset() == endOffset && browser->getVisibleDetailText().ends_with("Sword\n"),
                "horizontal wheel movement does not shift the final preview row out of view");
    browser->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_HOME);
    browser->setDetailText(stats + "\nA deliberately wrapped preview of the character's starting abilities and "
                                   "equipment, on a separate row between the attributes and the final instructions."
                                   "\nLast line\nLast detail\nFinal note");
    renderBrowser(browser, gui, bounds);
    const auto firstPage = browser->getVisibleDetailText();
    browser->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_PAGEDOWN);
    renderBrowser(browser, gui, bounds);
    expect_true(firstPage.find("deliberately") == std::string::npos &&
                    browser->getVisibleDetailText().find("deliberately") != std::string::npos,
                "Page Down reveals a wrapped paragraph that did not fit below the last complete stat");
    browser->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_PAGEUP);
    renderBrowser(browser, gui, bounds);
    expect_true(browser->getVisibleDetailText() == firstPage, "Page Up returns to the first complete stats");
}

void testEnlargedCharacterPreviewRetainsReadableViewport() {
    auto gui = std::make_shared<CGui>();
    gui->setNumericProperty("width", 1280);
    gui->setNumericProperty("height", 720);
    expect_true(gui->applyUiPreferences(R"({"uiScale":200,"textScale":200})"), "enlarged preferences apply");
    auto browser = std::make_shared<CGameCampaignBrowserPanel>();
    browser->configureCharacterChoices(
        {{"warrior",
          "Warrior",
          "",
          true,
          {{"human", "Strength 14\nAgility 6\nStamina 11\nIntelligence 4\nHealth 77\nMana 98\nEquipment: Sword"}}}},
        {{"human", "Human", "Balanced", true}});
    const auto bounds = std::make_shared<SDL_Rect>(SDL_Rect{0, 0, 1202, 676});
    renderBrowser(browser, gui, bounds);
    browser->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_TAB);
    browser->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_TAB);
    renderBrowser(browser, gui, bounds);
    const auto viewport = browser->getDetailViewport();
    const auto lineHeight = gui->getTextManager()->measureText("Ag", viewport.w, "body").second;
    expect_true(viewport.h >= 200 && viewport.h >= lineHeight * 4,
                "720p at 200 percent keeps at least four full character-preview lines above the actions");
    const auto visible = browser->getVisibleDetailText();
    expect_true(visible.starts_with("Warrior / Human\nStrength 14\nAgility 6\nStamina 11\n"),
                "the enlarged first page actually draws the heading and three complete attributes");
    browser->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_PAGEDOWN);
    expect_true(browser->getDetailScrollOffset() > 0 && !browser->hasChoice(),
                "keyboard readers can reach overflow details without starting the adventure");
    browser->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_HOME);
    expect_true(browser->getDetailScrollOffset() == 0, "Home returns to the start of the enlarged preview");
    std::vector<CGameCampaignBrowserPanel::ChoiceOption> rows;
    for (int index = 0; index < 20; ++index)
        rows.push_back({std::to_string(index), "Choice " + std::to_string(index), "Details", true});
    browser->configureChoices("Long list", rows, "Open", "Back");
    renderBrowser(browser, gui, bounds);
    const auto choices = browser->getChoiceViewport();
    const auto action = browser->getConfirmationBounds();
    const auto rangeLine = gui->getTextManager()->measureText("1-2 / 20", choices.w, "small").second;
    expect_true(choices.y + choices.h + rangeLine + 4 <= action.y,
                "overflow list counts retain their own line above the confirmation controls");
    gui->applyUiPreferences("{}");
}

void testContinueReadersAllowEscapeAndCloseWithoutStartingAChapter() {
    auto reader = std::make_shared<CGameCampaignPanel>();
    reader->setBody("A letter whose contents are already recorded in History.");
    reader->setActionLabel("Continue");
    expect_true(reader->getCloseable(), "Continue readers expose the shared close control");
    reader->keyboardEvent(nullptr, SDL_EVENT_KEY_DOWN, SDLK_ESCAPE);
    expect_true(reader->isDismissed() && reader->awaitDismissal(), "Escape acknowledges an already-resolved reader");

    auto gui = std::make_shared<CGui>();
    auto closeReader = std::make_shared<CGameCampaignPanel>();
    auto layout = std::make_shared<CLayout>();
    layout->setRect(40, 30, 800, 600);
    closeReader->setLayout(layout);
    closeReader->setActionLabel("Continue");
    gui->pushChild(closeReader);
    const auto rect = layout->getRect(closeReader);
    SDL_Event click{};
    click.button.button = SDL_BUTTON_LEFT;
    click.button.x = rect->x + rect->w - 20;
    click.button.y = rect->y + 20;
    click.type = SDL_EVENT_MOUSE_BUTTON_DOWN;
    gui->event(&click);
    click.type = SDL_EVENT_MOUSE_BUTTON_UP;
    gui->event(&click);
    expect_true(!closeReader->getGui(), "the shared close control dismisses the Continue reader on a paired click");

    auto briefing = std::make_shared<CGameCampaignPanel>();
    briefing->setActionLabel("Begin chapter");
    briefing->keyboardEvent(nullptr, SDL_EVENT_KEY_DOWN, SDLK_ESCAPE);
    expect_true(!briefing->getCloseable() && !briefing->isDismissed(),
                "Escape cannot bypass a chapter briefing's explicit Begin chapter action");
}

void testLoadingConsumesDismissalInputUntilExplicitlyClosed() {
    auto game = std::make_shared<CGame>();
    for (const auto &[name, builder] : *CTypes::builders())
        game->getObjectHandler()->registerType(name, builder);
    game->getObjectHandler()->registerType("CPlayerController", [] { return std::make_shared<CPlayerController>(); });
    game->getObjectHandler()->registerType("CPlayerFightController",
                                           [] { return std::make_shared<CPlayerFightController>(); });
    game->getObjectHandler()->registerConfig("infoPanel", CJsonUtil::from_string(R"({
        "class":"CGameTextPanel","properties":{"layout":{"class":"CLayout",
        "properties":{"x":"40","y":"30","w":"900","h":"640"}}}})"));
    auto map = std::make_shared<CMap>();
    auto gui = std::make_shared<CGui>();
    game->setMap(map);
    game->setGui(gui);
    map->setGame(game);
    gui->setGame(game);
    auto player = std::make_shared<CPlayer>();
    player->setGame(game);
    player->setName("player");
    player->getBaseStats()->setStamina(10);
    player->getBaseStats()->setIntelligence(10);
    player->setHp(17);
    player->setMana(12);
    map->setObjects({player});
    expect_true(map->getPlayer() == player, "loading input fixture uses the map's actual player");
    struct WorldInputProbe : CGameGraphicsObject {
        int inputs = 0;
        bool keyboardEvent(std::shared_ptr<CGui>, SDL_EventType, SDL_Keycode) override {
            ++inputs;
            return true;
        }
        bool mouseEvent(std::shared_ptr<CGui>, SDL_EventType, int, int, int) override {
            ++inputs;
            return true;
        }
    };
    auto world = std::make_shared<WorldInputProbe>();
    world->setLayout(std::make_shared<CLayout>());
    world->getLayout()->setRect(0, 0, 1920, 1080);
    gui->pushChild(world);
    const auto turn = map->getTurn();
    const auto hp = player->getHp();
    const auto mana = player->getMana();
    const auto items = player->getItems();
    auto handler = game->getGuiHandler();
    auto key = [&](SDL_Keycode value) {
        SDL_Event event{};
        event.key.key = value;
        event.type = SDL_EVENT_KEY_DOWN;
        gui->event(&event);
        event.type = SDL_EVENT_KEY_UP;
        gui->event(&event);
    };
    auto click = [&](int x, int y) {
        SDL_Event event{};
        event.button.button = SDL_BUTTON_LEFT;
        event.button.x = x;
        event.button.y = y;
        event.type = SDL_EVENT_MOUSE_BUTTON_DOWN;
        gui->event(&event);
        event.type = SDL_EVENT_MOUSE_BUTTON_UP;
        gui->event(&event);
    };
    auto loading = [&] {
        handler->showLoading("Loading saved adventure...");
        return std::dynamic_pointer_cast<CGameTextPanel>(gui->findChild("CGameTextPanel"));
    };
    for (auto value : {SDLK_RETURN, SDLK_SPACE, SDLK_ESCAPE}) {
        auto reader = loading();
        expect_true(reader && !reader->getCloseable(), "loading creates a non-closeable text reader");
        if (!reader)
            continue;
        expect_true(!reader->getContinueRectForTest(), "loading must not expose an active Continue hit region");
        key(value);
        expect_true(reader->getParent() == gui, "loading consumes Enter, Space and Escape without dismissal");
    }
    auto reader = loading();
    if (reader) {
        const auto rect = reader->getLayout()->getRect(reader);
        click(rect->x + rect->w / 2, rect->y + rect->h - 40);
        expect_true(reader->getParent() == gui, "clicking the loading footer cannot dismiss it");
        click(rect->x + rect->w - 32, rect->y + 20);
        expect_true(reader->getParent() == gui, "clicking the absent loading close control cannot dismiss it");
        if (!reader->getParent())
            gui->pushChild(reader);
        std::string progress;
        for (int index = 0; index < 40; ++index)
            progress += "Loading stage " + std::to_string(index) + ": Preparing the saved world.\n";
        reader->setText(progress);
        gui->render(0);
        const auto body = reader->getBodyRectForTest();
        auto pixels = [&] {
            std::vector<std::uint32_t> result(static_cast<std::size_t>(body->w) * body->h);
            expect_true(readTestPixels(gui->getRenderer(), body.get(), SDL_PIXELFORMAT_RGBA32, result.data(),
                                             body->w * sizeof(std::uint32_t)),
                        "loading scroll fixture can read the software-rendered body");
            return result;
        };
        const auto beginning = pixels();
        key(SDLK_PAGEDOWN);
        gui->render(0);
        expect_true(beginning != pixels() && reader->getParent() == gui,
                    "a non-closeable reader still scrolls its overflowing text without dismissal");
        handler->hideLoading();
        expect_true(!reader->getParent(), "hideLoading still closes the reader programmatically");
    }
    expect_true(world->inputs == 0 && map->getTurn() == turn && player->getHp() == hp && player->getMana() == mana &&
                    player->getItems() == items,
                "loading input and scrolling cannot reach the world or alter player resources, items, or turns");
    gui->removeChild(world);
    for (auto value : {SDLK_RETURN, SDLK_SPACE, SDLK_ESCAPE}) {
        auto normal = loading();
        normal->setCloseable(true);
        gui->render(0);
        expect_true(normal->getContinueRectForTest() != nullptr, "normal readers retain their Continue hit region");
        key(value);
        expect_true(!normal->getParent(), "normal readers still dismiss through Enter, Space and Escape");
    }
    auto normal = loading();
    normal->setCloseable(true);
    gui->render(0);
    const auto footer = normal->getContinueRectForTest();
    click(footer->x + footer->w / 2, footer->y + footer->h / 2);
    expect_true(!normal->getParent(), "normal readers still dismiss through the Continue button");
    auto disabledDuringPress = loading();
    disabledDuringPress->setCloseable(true);
    gui->render(0);
    const auto pressedFooter = disabledDuringPress->getContinueRectForTest();
    SDL_Event release{};
    release.button.button = SDL_BUTTON_LEFT;
    release.button.x = pressedFooter->x + pressedFooter->w / 2;
    release.button.y = pressedFooter->y + pressedFooter->h / 2;
    release.type = SDL_EVENT_MOUSE_BUTTON_DOWN;
    gui->event(&release);
    disabledDuringPress->setCloseable(false);
    release.type = SDL_EVENT_MOUSE_BUTTON_UP;
    gui->event(&release);
    expect_true(disabledDuringPress->getParent() == gui,
                "disabling dismissal during a Continue press prevents its matching release from closing the reader");
    disabledDuringPress->setCloseable(true);
    gui->event(&release);
    expect_true(disabledDuringPress->getParent() == gui,
                "re-enabling dismissal cannot reuse a stale Continue press after its release was consumed");
    handler->hideLoading();
    game->getContext()->shutdown();
}

void testLongReaderRetainsItsEndingBeyondTheTextCacheEntryLimit() {
    auto gui = std::make_shared<CGui>();
    auto reader = std::make_shared<CGameCampaignPanel>();
    reader->setActionLabel("Continue");
    std::string letter;
    for (int index = 0; index < 180; ++index)
        letter += "The old road still carries the names of those who left. ";
    letter += "\nFINAL LETTER MARKER - The promise is remembered.";
    reader->setBody(letter);
    auto viewport = std::make_shared<SDL_Rect>(SDL_Rect{0, 0, 600, 280});
    reader->renderBody(gui, viewport, 0);
    expect_true(letter.size() > 4096 && reader->getVisibleBodyText().find("FINAL LETTER MARKER") == std::string::npos,
                "a long reader begins at its authored opening");
    reader->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_END);
    reader->renderBody(gui, viewport, 0);
    expect_true(reader->getVisibleBodyText().find("FINAL LETTER MARKER") != std::string::npos && !reader->isDismissed(),
                "End reaches the actual ending beyond 4096 bytes without dismissing the reader");
    const auto loads = gui->getTextManager()->getTextureLoadCount();
    reader->renderBody(gui, viewport, 0);
    expect_true(gui->getTextManager()->getTextureLoadCount() == loads,
                "an unchanged reader reuses measured paragraphs");
    gui->applyUiPreferences(R"({"textScale":200})");
    reader->renderBody(gui, viewport, 0);
    reader->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_END);
    reader->renderBody(gui, viewport, 0);
    expect_true(reader->getVisibleBodyText().find("FINAL LETTER MARKER") != std::string::npos,
                "resizing text reflows the complete reader, including its ending");
    reader->setBody("A replacement letter.");
    reader->renderBody(gui, viewport, 0);
    expect_true(reader->getVisibleBodyText().find("A replacement letter.") != std::string::npos,
                "replacing reader content clears its previous scroll position and layout");
    gui->applyUiPreferences("{}");
}

void testLongChoiceDetailsRemainReadableWithoutConfirmingTheirAction() {
    auto gui = std::make_shared<CGui>();
    auto browser = std::make_shared<CGameCampaignBrowserPanel>();
    std::string detail;
    for (int index = 0; index < 180; ++index)
        detail += "The chosen road leads through remembered places and old promises. ";
    detail += "\nFINAL SCENARIO MARKER - A quiet arrival.";
    browser->configureChoices("Choose a scenario", {{"long", "The long road", detail, true}}, "Begin", "Back");
    auto bounds = std::make_shared<SDL_Rect>(SDL_Rect{0, 0, 900, 676});
    renderBrowser(browser, gui, bounds);
    browser->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_TAB);
    renderBrowser(browser, gui, bounds);
    expect_true(detail.size() > 4096 &&
                    browser->getVisibleDetailText().find("FINAL SCENARIO MARKER") == std::string::npos,
                "a long selected description begins with its opening text");
    browser->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_END);
    renderBrowser(browser, gui, bounds);
    expect_true(browser->getVisibleDetailText().find("FINAL SCENARIO MARKER") != std::string::npos &&
                    !browser->hasChoice(),
                "End reaches the real description ending without selecting the action");
    const auto loads = gui->getTextManager()->getTextureLoadCount();
    renderBrowser(browser, gui, bounds);
    expect_true(gui->getTextManager()->getTextureLoadCount() == loads,
                "unchanged choice detail reuses paragraph metrics");
    browser->setDetailText("A replacement preview.");
    renderBrowser(browser, gui, bounds);
    expect_true(browser->getVisibleDetailText().find("A replacement preview.") != std::string::npos,
                "a changed description invalidates the old paragraph layout and scroll offset");
}

void testReaderLayoutKeepsLargeTextBetweenHeaderAndAction() {
    auto gui = std::make_shared<CGui>();
    gui->setNumericProperty("width", 1280);
    gui->setNumericProperty("height", 720);
    gui->applyUiPreferences(R"({"uiScale":100,"textScale":200})");
    auto reader = std::make_shared<CGameCampaignPanel>();
    reader->setTitle("Letter from Rolf");
    reader->setActionLabel("Continue");
    reader->setLayout(std::make_shared<CLayout>());
    auto body = std::make_shared<CWidget>();
    body->setLayout(std::make_shared<CLayout>());
    body->setStringProperty("render", "renderBody");
    auto button = std::make_shared<CButton>();
    button->setLayout(std::make_shared<CLayout>());
    button->setStringProperty("click", "clickAction");
    button->setText("Continue");
    reader->pushChild(body);
    reader->pushChild(button);
    gui->pushChild(reader);
    const auto bounds = std::make_shared<SDL_Rect>(SDL_Rect{0, 0, 1200, 676});
    reader->getLayout()->setRuntimeRect(bounds);
    reader->renderObject(gui, bounds, 0);
    const auto bodyRect = body->getLayout()->getRect(body);
    const auto actionRect = button->getLayout()->getRect(button);
    const auto actionTextHeight = gui->getTextManager()->measureText("Continue", actionRect->w, "body").second;
    expect_true(bodyRect->y >= reader->getShellHeaderHeight(gui) && bodyRect->h >= 200,
                "large reader text starts below the measured title and keeps a usable viewport");
    expect_true(bodyRect->y + bodyRect->h < actionRect->y && actionRect->h >= actionTextHeight &&
                    actionRect->y + actionRect->h <= bounds->h,
                "the complete action label stays below the reader within the panel");
    gui->applyUiPreferences("{}");
}
} // namespace

int main() {
    const char *preferences = "ui-frontend-preferences.json";
    std::remove(preferences);
    SDL_setenv_unsafe("GAME_UI_PREFERENCES_PATH", preferences, 1);
    SDL_setenv_unsafe("SDL_VIDEO_DRIVER", "dummy", 1);
    SDL_setenv_unsafe("SDL_AUDIO_DRIVER", "dummy", 1);
    SDL_setenv_unsafe("SDL_RENDER_DRIVER", "software", 1);
    pybind11::scoped_interpreter guard{};
    type_registration::registerCoreTypes();
    type_registration::registerObjectTypes();
    type_registration::registerHandlerTypes();
    type_registration::registerGuiTypes();
    type_registration::registerGuiPanelTypes();
    type_registration::registerGuiWidgetTypes();
    type_registration::registerGuiAnimationTypes();
    testChoiceParsingPreservesOrderAndRejectsAmbiguousIds();
    testChoiceRestoresDisabledRecipeWithoutConfirmingIt();
    testRestoredChoiceRemainsVisibleAfterMeasuringLargeText();
    testArtworkPreservesAspectAndReclaimsMissingImages();
    testChoiceSelectionRequiresConfirmationAndBlocksDisabledRows();
    testFrontispieceKeepsTheChartClearAndUsesTheDrawnActions();
    testShortMenusFitTheLongestPreviewAndRestoreTheDefaultBounds();
    testChoiceCancellationAndLongLists();
    testCharacterPreviewDoesNotStartUntilExplicitConfirmation();
    testNamedSaveInputEditingAndCancellation();
    testManagedChoiceFocusReachesDetailsAndFooterActions();
    testManagedChoiceShiftTabUsesTheInputEventModifier();
    testTextEntrySpaceAndCompactCharacterFooterFocus();
    testCharacterBackPreservesPreviewWithoutConfirmingIt();
    testManagementPanelsReuseStateAndDoNotStack();
    testNarrowFrontendKeepsChoicesAndPreviewOnKeyboardPages();
    testCharacterPreviewReservesMarginsAndShowsWholeRows();
    testEnlargedCharacterPreviewRetainsReadableViewport();
    testContinueReadersAllowEscapeAndCloseWithoutStartingAChapter();
    testLoadingConsumesDismissalInputUntilExplicitlyClosed();
    testLongReaderRetainsItsEndingBeyondTheTextCacheEntryLimit();
    testLongChoiceDetailsRemainReadableWithoutConfirmingTheirAction();
    testReaderLayoutKeepsLargeTextBetweenHeaderAndAction();
    std::remove(preferences);
    return finish_tests();
}
