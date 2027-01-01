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
#include <functional>
#include "test_sdl_helpers.h"
#include "core/CGameContext.h"
#include "core/CJsonUtil.h"
#include "core/CLoader.h"
#include "core/CMap.h"
#include "core/CPlaytestTrace.h"
#include "core/CProvider.h"
#include "core/CScopeExit.h"
#include "core/CScript.h"
#include "core/CStats.h"
#include "core/CTypeRegistration.h"
#include "core/CTypes.h"
#include "core/CUtil.h"
#include "gui/CGui.h"
#include "gui/CGuiTasks.h"
#include "gui/CLayout.h"
#include "gui/CRenderContext.h"
#include "gui/CSdlResources.h"
#include "gui/CSdlTexture.h"
#include "gui/CTextureCache.h"
#include "gui/CTextManager.h"
#include "gui/CTooltip.h"
#include "gui/object/CGameGraphicsObject.h"
#include "gui/object/CMapGraphicsObject.h"
#include "gui/object/CMinimapGraphicsObject.h"
#include "gui/object/CWidget.h"
#include "gui/panel/CGameCampaignBrowserPanel.h"
#include "gui/panel/CGameCampaignPanel.h"
#include "gui/panel/CGameCharacterPanel.h"
#include "gui/panel/CGameFightPanel.h"
#include "gui/panel/CGameInventoryPanel.h"
#include "gui/panel/CGamePanel.h"
#include "gui/panel/CGameQuestPanel.h"
#include "gui/panel/CGameQuestionPanel.h"
#include "gui/panel/CGameTextPanel.h"
#define GAME_UNIT_TESTS
#include "gui/panel/CGameDialogPanel.h"
#undef GAME_UNIT_TESTS
#include "gui/panel/CListView.h"
#include "handler/CGuiHandler.h"
#include "handler/CEventHandler.h"
#include "handler/CObjectHandler.h"
#include "object/CCreature.h"
#include "object/CDialog.h"
#include "object/CEffect.h"
#include "object/CInteraction.h"
#include "object/CItem.h"
#include "object/CMarket.h"
#include "object/CPlayer.h"
#include "object/CQuest.h"
#include "object/CTile.h"
#include "object/CTrigger.h"
#include "test_harness.h"

#include <pybind11/embed.h>

#include <atomic>
#include <chrono>
#include <filesystem>
#include <future>
#include <thread>
#include <limits>
#include <stdexcept>
#include <vector>
#include <utility>

namespace {

struct GuiReadyProbe {
    bool operator()() & { return true; }
};

struct GuiExplicitReadyProbe {
    std::optional<int> operator()() & { return 1; }
};

struct GuiInvalidReadyProbe {
    std::string operator()() & { return {}; }
};

struct GuiRvalueReadyProbe {
    bool operator()() && { return true; }
};

struct GuiReaderProbe {
    int operator()() & { return 7; }
};

struct GuiRvalueReaderProbe {
    int operator()() && { return 7; }
};

struct GuiOwnerReadyProbe {
    bool operator()(std::shared_ptr<CListView> &) & { return true; }
};

template <typename Result> struct GuiOwnerResultProbe {
    Result operator()(std::shared_ptr<CListView> &) & { return {}; }
};

struct GuiBooleanReferenceResult {
    friend bool &operator||(bool, GuiBooleanReferenceResult) {
        static bool ready = true;
        return ready;
    }
};

struct GuiNonBooleanLogicalResult {
    friend int operator||(bool, GuiNonBooleanLogicalResult) { return 1; }
};

struct GuiOwnerCallbackProbe {
    void operator()(std::shared_ptr<CListView> &) & {}
};

struct GuiRvalueOwnerCallbackProbe {
    void operator()(std::shared_ptr<CListView> &) && {}
};

struct GuiNonDefaultResult {
    explicit GuiNonDefaultResult(int) {}
};

struct GuiValueInitializedResult {
    const int value;
};

template <typename Predicate, typename Reader>
concept CanAwaitGuiReady =
    requires(Predicate ready, Reader read) { gui_async::until(std::move(ready), std::move(read)); };

template <typename T, typename Predicate, typename Callback>
concept CanScheduleGuiReady = requires(std::weak_ptr<T> owner, Predicate ready, Callback callback) {
    gui_async::whenReady(owner, std::move(ready), std::move(callback));
};

template <typename T>
concept CanRunGuiTask = requires(const std::shared_ptr<CGameGraphicsObject> &owner, vstd::task<T> task) {
    gui_async::run(owner, std::move(task));
};

static_assert(CanAwaitGuiReady<GuiReadyProbe, GuiReaderProbe>);
static_assert(!CanAwaitGuiReady<GuiExplicitReadyProbe, GuiReaderProbe>);
static_assert(!CanAwaitGuiReady<GuiInvalidReadyProbe, GuiReaderProbe>);
static_assert(!CanAwaitGuiReady<GuiRvalueReadyProbe, GuiReaderProbe>);
static_assert(!CanAwaitGuiReady<GuiReadyProbe, GuiRvalueReaderProbe>);
static_assert(CanScheduleGuiReady<CListView, GuiOwnerReadyProbe, GuiOwnerCallbackProbe>);
static_assert(CanScheduleGuiReady<CListView, GuiOwnerResultProbe<std::optional<int>>, GuiOwnerCallbackProbe>);
static_assert(CanScheduleGuiReady<CListView, GuiOwnerResultProbe<std::shared_ptr<int>>, GuiOwnerCallbackProbe>);
static_assert(CanScheduleGuiReady<CListView, GuiOwnerResultProbe<GuiBooleanReferenceResult>, GuiOwnerCallbackProbe>);
static_assert(!CanScheduleGuiReady<CListView, GuiOwnerResultProbe<std::string>, GuiOwnerCallbackProbe>);
static_assert(!CanScheduleGuiReady<CListView, GuiOwnerResultProbe<GuiNonBooleanLogicalResult>, GuiOwnerCallbackProbe>);
static_assert(!CanScheduleGuiReady<CListView, GuiReadyProbe, GuiOwnerCallbackProbe>);
static_assert(!CanScheduleGuiReady<CListView, GuiOwnerReadyProbe, GuiRvalueOwnerCallbackProbe>);
static_assert(!CanScheduleGuiReady<CGameObject, GuiOwnerReadyProbe, GuiOwnerCallbackProbe>);
static_assert(CanRunGuiTask<void>);
static_assert(CanRunGuiTask<int>);
static_assert(!std::default_initializable<GuiValueInitializedResult>);
static_assert(CanRunGuiTask<GuiValueInitializedResult>);
static_assert(!CanRunGuiTask<GuiNonDefaultResult>);

template <typename T, auto Destroy>
concept HasSdlResourceDeleter = requires { typename fn::sdl::ResourceDeleter<T, Destroy>; };

static_assert(HasSdlResourceDeleter<SDL_Surface, SDL_DestroySurface>);
static_assert(!HasSdlResourceDeleter<SDL_Surface, SDL_DestroyTexture>);
static_assert(!HasSdlResourceDeleter<SDL_Surface, SDL_LockSurface>);
static_assert(std::is_empty_v<fn::sdl::SurfaceDeleter>);
static_assert(std::is_empty_v<fn::sdl::TextureDeleter>);
static_assert(std::is_empty_v<fn::sdl::RendererDeleter>);
static_assert(std::is_empty_v<fn::sdl::WindowDeleter>);
static_assert(std::is_empty_v<fn::sdl::FontDeleter>);
static_assert(std::is_nothrow_invocable_v<fn::sdl::SurfaceDeleter, SDL_Surface *>);

struct SdlResourceProbe {
    int releases = 0;
};

struct SdlReferenceResourceDeleter {
    void operator()(SdlResourceProbe *&resource) const { ++resource->releases; }
};

struct SdlRvalueResourceDeleter {
    void operator()(SdlResourceProbe *) &&;
};

struct SdlRvaluePointerDeleter {
    void operator()(SdlResourceProbe *&&) const;
};

static_assert(HasSdlResourceDeleter<SdlResourceProbe, SdlReferenceResourceDeleter{}>);
static_assert(!HasSdlResourceDeleter<SdlResourceProbe, SdlRvalueResourceDeleter{}>);
static_assert(!HasSdlResourceDeleter<SdlResourceProbe, SdlRvaluePointerDeleter{}>);

void releaseSdlResourceProbe(SdlResourceProbe *resource) { ++resource->releases; }

void testSdlResourceDeletersPreserveOwnershipTransfers() {
    using ReferenceDeleter = fn::sdl::ResourceDeleter<SdlResourceProbe, SdlReferenceResourceDeleter{}>;
    SdlResourceProbe referenced;
    ReferenceDeleter{}(nullptr);
    ReferenceDeleter{}(&referenced);
    expect_true(referenced.releases == 1, "an SDL deleter must invoke its stored callable with a pointer lvalue");

    using ProbeDeleter = fn::sdl::ResourceDeleter<SdlResourceProbe, releaseSdlResourceProbe>;
    using ProbePtr = std::unique_ptr<SdlResourceProbe, ProbeDeleter>;
    SdlResourceProbe first, second;
    ProbeDeleter{}(nullptr);
    {
        ProbePtr original(&first);
        auto moved = std::move(original);
        expect_true(!original && moved.get() == &first && first.releases == 0,
                    "moving an SDL owner must transfer its resource without destroying it");
        moved.reset(&second);
        expect_true(first.releases == 1 && second.releases == 0,
                    "resetting an SDL owner must destroy only its previous resource");
        auto released = moved.release();
        expect_true(!moved && released == &second && second.releases == 0,
                    "releasing an SDL owner must leave destruction to its next owner");
        moved.reset(released);
    }
    expect_true(first.releases == 1 && second.releases == 1,
                "transferred SDL resources must be destroyed exactly once by their final owners");
}

template <typename Predicate> bool pumpGuiUntil(Predicate ready) {
    auto loop = vstd::event_loop<>::instance();
    const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(2);
    while (!ready() && std::chrono::steady_clock::now() < deadline) {
        loop->runReady();
        game_async::waitForProgress();
    }
    return ready();
}

struct HeadlessGuiTraceFixture {
    std::shared_ptr<CGame> game = std::make_shared<CGame>();
    std::shared_ptr<CMap> map = std::make_shared<CMap>();
    std::shared_ptr<CGuiHandler> handler;
    HeadlessGuiTraceFixture() {
        game->setMap(map);
        map->setGame(game);
        map->setMapName("unitAsyncRequests");
        handler = game->getGuiHandler();
        CPlaytestTrace::configure(true, "", 32, true);
    }
    ~HeadlessGuiTraceFixture() {
        CPlaytestTrace::configure(false);
        game->getContext()->shutdown();
    }
};

void testAsyncHeadlessRequestsPreserveOriginalMarketAndPresentationTraces() {
    HeadlessGuiTraceFixture fixture;
    auto context = fixture.game->getContext();
    auto loop = vstd::event_loop<>::instance();
    auto market = std::make_shared<CMarket>();
    market->setName("unitOriginalCallbackMarket");
    market->setSell(123);
    market->setBuy(87);
    auto first = std::make_shared<CItem>();
    auto second = std::make_shared<CItem>();
    first->setName("unitOriginalFirst");
    second->setName("unitOriginalSecond");
    market->setItems({first, second});
    std::weak_ptr<CMarket> originalMarket = market;
    auto lazy = fixture.handler->showTradeAsync(market);
    market.reset();
    expect_true(!fixture.handler->getRequestedTradeMarket() && CPlaytestTrace::records().empty(),
                "a lazy request must not publish its original market before execution");
    auto sentinels = std::make_shared<int>(0);
    loop->invoke([sentinels] { ++*sentinels; });
    auto traded = context->spawnTask(std::move(lazy));
    expect_true(traded.finished() && *sentinels == 0,
                "a headless trade must publish inline without pumping unrelated queued work");
    if (traded.finished()) {
        traded.get();
    }
    market = originalMarket.lock();
    expect_true(market && fixture.handler->getRequestedTradeMarket() == market && market->getItems().size() == 2,
                "the actual ephemeral callback market must remain owned by its request");
    if (!market) {
        return;
    }
    market->remove(first);
    expect_true(fixture.handler->getRequestedTradeMarket() == market && market->getItems().size() == 1 &&
                    market->getItems().contains(second),
                "repeated request lookup must preserve the exact depleted stock without reconstruction");

    std::string title, body, label;
    for (int index = 0; index < 200; ++index) {
        title += "\xC4\x85";
        label += "\xC5\x82";
    }
    for (int index = 0; index < 10000; ++index) {
        body += "\xC5\xBC";
    }
    auto choice = context->spawnTask(fixture.handler->showChoiceAsync(title, body, label, label));
    auto reader = context->spawnTask(fixture.handler->showCampaignScreenAsync(title, body, label));
    expect_true(choice.finished() && choice.get().empty() && *sentinels == 0,
                "a headless choice must retain its empty result without parsing invalid JSON or pumping work");
    expect_true(pumpGuiUntil([&reader] { return reader.finished(); }),
                "a delegating headless reader task must finish through bounded outer-loop pumping");
    if (reader.finished()) {
        reader.get();
    }
    expect_true(*sentinels == 1, "only outer-loop pumping may run the queued sentinel");
    std::vector<json> requests;
    for (const auto &line : CPlaytestTrace::drain()) {
        auto record = json::parse(line);
        if (record.value("event", std::string()) == "trade_requested" ||
            record.value("event", std::string()) == "choice_requested" ||
            record.value("event", std::string()) == "reader_requested") {
            requests.push_back(std::move(record));
        }
    }
    expect_true(requests.size() == 3, "each direct or delegating async request must emit exactly one native witness");
    if (requests.size() != 3) {
        return;
    }
    expect_true(requests[0].at("event").get<std::string>() == "trade_requested" &&
                    requests[0].at("sell").get<int>() == 123 && requests[0].at("buy").get<int>() == 87 &&
                    requests[0].at("items").size() == 2 &&
                    requests[0].at("market").at("name").get<std::string>() == market->getName(),
                "the trade witness must capture original identity, prices and stock before subsequent depletion");
    const auto &choices = requests[1];
    const auto &reading = requests[2];
    expect_true(choices.at("event").get<std::string>() == "choice_requested" &&
                    reading.at("event").get<std::string>() == "reader_requested" &&
                    choices.at("headless").get<bool>() && reading.at("headless").get<bool>() &&
                    choices.at("map").get<std::string>() == "unitAsyncRequests" &&
                    reading.at("map").get<std::string>() == "unitAsyncRequests",
                "headless presentation traces must retain their native map context");
    expect_true(choices.at("titleLength").get<std::size_t>() == title.size() &&
                    reading.at("titleLength").get<std::size_t>() == title.size() &&
                    choices.at("choicesJsonLength").get<std::size_t>() == body.size() &&
                    reading.at("bodyLength").get<std::size_t>() == body.size() &&
                    choices.at("title").get<std::string>().size() == 256 &&
                    choices.at("choicesJson").get<std::string>().size() == 16384 &&
                    reading.at("body").get<std::string>().size() == 4096 &&
                    choices.at("actionLabel").get<std::string>().size() == 128 &&
                    choices.at("backLabel").get<std::string>().size() == 128,
                "async presentation must preserve exact byte lengths and UTF-8-safe payload bounds");
    const auto boundaryTitle = std::string(255, 'x') + "\xF0\x9F\x8C\x99";
    auto boundary = context->spawnTask(fixture.handler->showChoiceAsync(boundaryTitle, "[]", "Go", "Back"));
    expect_true(boundary.finished(), "a headless boundary-title request must complete inline");
    auto boundaryRecords = CPlaytestTrace::drain();
    expect_true(boundaryRecords.size() == 1 &&
                    json::parse(boundaryRecords.front()).at("title").get<std::string>() == std::string(255, 'x') &&
                    json::parse(boundaryRecords.front()).at("titleLength").get<std::size_t>() == boundaryTitle.size(),
                "UTF-8 cropping must omit a multibyte character that crosses the byte limit");
    context->advanceTransitionGeneration();
    expect_true(!fixture.handler->getRequestedTradeMarket(),
                "an original callback request must expire when its transition generation changes");
    CPlaytestTrace::configure(false);
    auto disabled = context->spawnTask(fixture.handler->showTradeAsync(market));
    expect_true(disabled.finished() && !fixture.handler->getRequestedTradeMarket() && CPlaytestTrace::records().empty(),
                "disabled tracing must publish neither a market nor a trace from the direct async path");
}

void testWorkerHeadlessTradePublishesOnlyOnOwnerAndSkipsQueuedCancellation() {
    HeadlessGuiTraceFixture fixture;
    auto context = fixture.game->getContext();
    auto original = std::make_shared<CMarket>();
    original->setName("unitPreviousRequest");
    auto previous = context->spawnTask(fixture.handler->showTradeAsync(original));
    expect_true(previous.finished() && fixture.handler->getRequestedTradeMarket() == original,
                "the fixture must establish one real prior headless request");
    CPlaytestTrace::clear();
    for (const bool cancel : {true, false}) {
        auto next = std::make_shared<CMarket>();
        next->setName(cancel ? "unitCancelledRequest" : "unitWorkerRequest");
        auto outcome = std::make_shared<std::promise<vstd::task_handle<void>>>();
        auto future = outcome->get_future();
        const bool submitted = game_async::workerPool()->submit([context, handler = fixture.handler, next, outcome] {
            try {
                outcome->set_value(context->spawnTask(handler->showTradeAsync(next)));
            } catch (...) {
                outcome->set_exception(std::current_exception());
            }
        });
        std::future_status status;
        {
            pybind11::gil_scoped_release release;
            status = future.wait_for(std::chrono::seconds(2));
        }
        expect_true(submitted && status == std::future_status::ready,
                    "a worker request must start without needing an owner-loop pump");
        if (!submitted || status != std::future_status::ready) {
            return;
        }
        auto waiting = future.get();
        expect_true(!waiting.finished() && fixture.handler->getRequestedTradeMarket() == original &&
                        CPlaytestTrace::records().empty(),
                    "worker execution must not mutate the request cache or emit a trace before owner posting");
        if (cancel) {
            waiting.requestStop();
        }
        expect_true(pumpGuiUntil([&waiting] { return waiting.finished(); }),
                    "the worker request must settle through bounded outer-loop pumping");
        if (!waiting.finished()) {
            return;
        }
        bool cancelled = false;
        try {
            waiting.get();
        } catch (const vstd::task_cancelled &) {
            cancelled = true;
        }
        expect_true(cancelled == cancel, "only explicitly cancelled queued work should settle as cancelled");
        if (cancel) {
            expect_true(fixture.handler->getRequestedTradeMarket() == original && CPlaytestTrace::records().empty(),
                        "queued cancellation must preserve the prior actual request without publishing new work");
        } else {
            auto records = CPlaytestTrace::drain();
            expect_true(fixture.handler->getRequestedTradeMarket() == next && records.size() == 1 &&
                            json::parse(records.front()).at("event").get<std::string>() == "trade_requested",
                        "owner execution must replace the request with the exact worker market and one witness");
        }
    }
}

void testAsyncModalWaitsOwnLazyInputsAndNeverPumpTheLoop() {
    auto loop = vstd::event_loop<>::instance();
    auto panel = std::make_shared<CGamePanel>();
    std::weak_ptr<CGamePanel> lifetime = panel;
    auto pending = panel->awaitClosingAsync();
    panel.reset();
    expect_true(!lifetime.expired(), "a lazy modal task must retain its panel before the first resume");

    int postedCalls = 0;
    loop->invoke([&postedCalls]() { ++postedCalls; });
    vstd::task_group tasks;
    auto waiting = tasks.spawn(std::move(pending), vstd::loopScheduler(loop));
    expect_true(postedCalls == 0 && waiting.finished(),
                "an already detached panel must resolve inline without pumping unrelated posted callbacks");
    if (waiting.finished()) {
        waiting.get();
    }
    expect_true(lifetime.expired(), "finished modal frames must release their retained panel owner");

    bool ready = false;
    auto suspended = tasks.spawn(gui_async::until([&ready]() { return ready; }, []() {}), vstd::loopScheduler(loop));
    expect_true(postedCalls == 0 && !suspended.finished(),
                "an unresolved native GUI wait must suspend without pumping the event loop");
    ready = true;
    for (int iteration = 0; iteration < 8 && !suspended.finished(); ++iteration) {
        loop->runReady();
    }
    expect_true(suspended.finished() && postedCalls == 1,
                "the outer event loop must complete the pending wait and run its own queued callbacks");

    auto question = std::make_shared<CGameQuestionPanel>();
    question->clickYes(nullptr);
    auto answer = tasks.spawn(question->awaitAnswerAsync(), vstd::loopScheduler(loop));
    for (int iteration = 0; iteration < 8 && !answer.finished(); ++iteration) {
        loop->runReady();
    }
    expect_true(answer.finished() && answer.get(), "the asynchronous confirmation must retain an explicit answer");

    const auto pendingBeforeFight = loop->getPendingTaskCount();
    const auto conditionsBeforeFight = loop->getConditionalTaskCount();
    auto detachedFight = std::make_shared<CGameFightPanel>();
    auto interaction = tasks.spawn(detachedFight->selectInteractionAsync(), vstd::loopScheduler(loop));
    expect_true(interaction.finished() && !interaction.get() && detachedFight->isCancelled(),
                "a detached fight panel must cancel inline without entering a frame or condition wait");

    auto detachedChoice = std::make_shared<CGameFightPanel>();
    auto selection = tasks.spawn(detachedChoice->selectActionAsync(), vstd::loopScheduler(loop));
    expect_true(selection.finished() && detachedChoice->isCancelled(),
                "requesting the full choice must also cancel inline on a detached fight panel");
    if (selection.finished()) {
        auto choice = selection.get();
        expect_true(!choice.action && !choice.target, "a cancelled choice must clear both the action and its target");
    }
    expect_true(loop->getPendingTaskCount() == pendingBeforeFight &&
                    loop->getConditionalTaskCount() == conditionsBeforeFight,
                "neither selection API may leave a continuation or wait behind after inline cancellation");
}

void testPendingGuiInitializationDoesNotRetainDetachedWidgets() {
    auto loop = vstd::event_loop<>::instance();
    const auto conditions = loop->getConditionalTaskCount();
    auto view = std::make_shared<CListView>();
    std::weak_ptr<CListView> lifetime = view;
    view->initialize();
    expect_true(loop->getConditionalTaskCount() == conditions + 1,
                "a detached list waits for its GUI through one owned conditional task");
    view.reset();
    expect_true(lifetime.expired(), "pending initialization must not keep a detached widget alive");
    for (int iteration = 0; iteration < 8; ++iteration) {
        loop->runReady();
    }
    expect_true(loop->getConditionalTaskCount() == conditions,
                "destroying a standalone widget must cancel and remove its initialization wait");
}

void testRejectedGuiRefreshDoesNotLeaveItsBatchQueued() {
    auto loop = vstd::event_loop<>::instance();
    auto game = std::make_shared<CGame>();
    auto handler = game->getGuiHandler();
    game->getContext()->shutdown();
    bool handlerRejected = false;
    try {
        handler->showConfirm("Closed session", "No work may start after shutdown.");
    } catch (const std::runtime_error &) {
        handlerRejected = true;
    }
    expect_true(handlerRejected, "a retained headless GUI adapter must still reject a closed game context");
    bool queuedMessageRejected = false;
    try {
        handler->showMessageLater("No queued message may start after shutdown.");
    } catch (const std::runtime_error &) {
        queuedMessageRejected = true;
    }
    expect_true(queuedMessageRejected, "a queued message adapter must respect its linked context shutdown");
    auto view = std::make_shared<CListView>();
    view->setGame(game);
    bool rejected = false;
    try {
        view->refreshFromRefreshEvent();
    } catch (const std::runtime_error &) {
        rejected = true;
    }
    expect_true(rejected, "a refresh linked to a closed game context must reject new work");

    view->setGame(nullptr);
    const auto posted = loop->getPendingTaskCount();
    view->refreshFromRefreshEvent();
    expect_true(loop->getPendingTaskCount() == posted + 1,
                "a rejected refresh must clear its batching flag so a later valid owner can queue another refresh");
    for (int iteration = 0; iteration < 8; ++iteration) {
        loop->runReady();
    }
}

class ClosingRenderObject : public CGameGraphicsObject {
  public:
    void renderObject(std::shared_ptr<CGui>, std::shared_ptr<SDL_Rect>, int) override {
        if (auto parent = getParent()) {
            parent->removeChild(this->ptr<CGameGraphicsObject>());
        }
    }
};

class CountingRenderObject : public CGameGraphicsObject {
  public:
    explicit CountingRenderObject(int &render_count) : render_count(render_count) {}

    void renderObject(std::shared_ptr<CGui>, std::shared_ptr<SDL_Rect>, int) override { ++render_count; }

  private:
    int &render_count;
};

class CountingGui : public CGui {
    V_META(CountingGui, CGui, vstd::meta::empty())

  public:
    explicit CountingGui(int &render_count) : render_count(render_count) {}

    void renderObject(std::shared_ptr<CGui>, std::shared_ptr<SDL_Rect>, int) override { ++render_count; }

  private:
    int &render_count;
};

class MouseEventRecorder : public CGameGraphicsObject {
  public:
    bool mouseEvent(std::shared_ptr<CGui>, SDL_EventType type, int button, int x, int y) override {
        ++button_count;
        last_type = type;
        last_button = button;
        last_x = x;
        last_y = y;
        return true;
    }

    bool mouseMotionEvent(std::shared_ptr<CGui>, SDL_EventType type, int x, int y, int xrel, int yrel) override {
        ++motion_count;
        last_type = type;
        last_x = x;
        last_y = y;
        last_xrel = xrel;
        last_yrel = yrel;
        return true;
    }

    bool mouseWheelEvent(std::shared_ptr<CGui>, SDL_EventType type, int x, int y, int wheelX, int wheelY) override {
        ++wheel_count;
        last_type = type;
        last_x = x;
        last_y = y;
        last_wheel_x = wheelX;
        last_wheel_y = wheelY;
        return true;
    }

    bool mouseCancelEvent(std::shared_ptr<CGui>, SDL_EventType type) override {
        ++cancel_count;
        last_type = type;
        return true;
    }

    int button_count = 0;
    int motion_count = 0;
    int wheel_count = 0;
    int cancel_count = 0;
    SDL_EventType last_type = SDL_EVENT_FIRST;
    int last_button = 0;
    int last_x = 0;
    int last_y = 0;
    int last_xrel = 0;
    int last_yrel = 0;
    int last_wheel_x = 0;
    int last_wheel_y = 0;
};

class RefreshCountingListView : public CListView {
    V_META(RefreshCountingListView, CListView, vstd::meta::empty())

  public:
    int getSizeX(std::shared_ptr<CGui>) override { return 1; }

    int getSizeY(std::shared_ptr<CGui>) override { return 1; }

    std::list<std::shared_ptr<CGameGraphicsObject>> getProxiedObjects(std::shared_ptr<CGui>, int, int) override {
        ++refresh_count;
        return {};
    }

    void setResolvedRefreshTarget(std::shared_ptr<CGameObject> refresh_target) {
        resolvedRefreshTarget = std::move(refresh_target);
    }

    int refresh_count = 0;

  protected:
    std::shared_ptr<CGameObject> resolveRefreshTarget() override { return resolvedRefreshTarget; }

  private:
    std::shared_ptr<CGameObject> resolvedRefreshTarget;
};

// Counts quest-journal text rebuilds so the tests can assert the quest panel only
// rebuilds when its underlying quest data actually changed (reactive refresh), never
// per read/frame. Mirrors RefreshCountingListView: the quest source is injected so no
// full map boot is needed.
class QuestTextCountingPanel : public CGameQuestPanel {
    V_META(QuestTextCountingPanel, CGameQuestPanel, vstd::meta::empty())

  public:
    void setResolvedQuestSource(std::shared_ptr<CPlayer> player) { resolvedQuestSource = std::move(player); }

    void setResolvedQuestStateSource(std::shared_ptr<CGameObject> questState) {
        resolvedQuestStateSource = std::move(questState);
    }

    int build_count = 0;
    int paragraph_measure_count = 0;

  protected:
    std::shared_ptr<CPlayer> resolveQuestSource(const std::shared_ptr<CGui> &) override { return resolvedQuestSource; }

    std::shared_ptr<CGameObject> resolveQuestStateSource(const std::shared_ptr<CGui> &) override {
        return resolvedQuestStateSource;
    }

    std::string buildText(const std::shared_ptr<CPlayer> &player) override {
        ++build_count;
        return CGameQuestPanel::buildText(player);
    }

    int measureParagraphHeight(const std::shared_ptr<CTextManager> &textManager, const std::string &text,
                               int width) override {
        ++paragraph_measure_count;
        return CGameQuestPanel::measureParagraphHeight(textManager, text, width);
    }

  private:
    std::shared_ptr<CPlayer> resolvedQuestSource;

    std::shared_ptr<CGameObject> resolvedQuestStateSource;
};

class DragCallbackPanel : public CGamePanel {
    V_META(
        DragCallbackPanel, CGamePanel,
        V_METHOD(DragCallbackPanel, sourceCollection, CListView::collection_pointer, std::shared_ptr<CGui>),
        V_METHOD(DragCallbackPanel, targetCollection, CListView::collection_pointer, std::shared_ptr<CGui>),
        V_METHOD(DragCallbackPanel, sourceClick, void, std::shared_ptr<CGui>, int, std::shared_ptr<CGameObject>),
        V_METHOD(DragCallbackPanel, targetClick, void, std::shared_ptr<CGui>, int, std::shared_ptr<CGameObject>),
        V_METHOD(DragCallbackPanel, sourceDragStart, bool, std::shared_ptr<CGui>, int, std::shared_ptr<CGameObject>),
        V_METHOD(DragCallbackPanel, targetDragValidate, bool, std::shared_ptr<CGui>, int, std::shared_ptr<CGameObject>),
        V_METHOD(DragCallbackPanel, targetDrop, void, std::shared_ptr<CGui>, int, std::shared_ptr<CGameObject>),
        V_METHOD(DragCallbackPanel, sourceDragCancel, void, std::shared_ptr<CGui>, int, std::shared_ptr<CGameObject>),
        V_METHOD(DragCallbackPanel, throwingDecision, bool, std::shared_ptr<CGui>, int, std::shared_ptr<CGameObject>),
        V_METHOD(DragCallbackPanel, throwingAction, void, std::shared_ptr<CGui>, int, std::shared_ptr<CGameObject>))

  public:
    CListView::collection_pointer sourceCollection(std::shared_ptr<CGui>) {
        auto collection = std::make_shared<CListView::collection_type>();
        collection->insert(sourceItem);
        return collection;
    }

    std::function<void()> onTargetCollection;
    std::function<void()> onValidation;
    std::function<void()> onDrop;

    CListView::collection_pointer targetCollection(std::shared_ptr<CGui>) {
        if (onTargetCollection)
            onTargetCollection();
        auto collection = std::make_shared<CListView::collection_type>();
        collection->insert(targetItem);
        return collection;
    }

    void sourceClick(std::shared_ptr<CGui>, int index, std::shared_ptr<CGameObject> object) {
        ++source_clicks;
        last_source_click_index = index;
        last_source_click = object;
    }

    void targetClick(std::shared_ptr<CGui>, int index, std::shared_ptr<CGameObject> object) {
        ++target_clicks;
        last_target_index = index;
        last_target_object = object;
    }

    bool sourceDragStart(std::shared_ptr<CGui>, int index, std::shared_ptr<CGameObject> object) {
        ++drag_starts;
        last_source_index = index;
        last_source_object = object;
        return allow_drag_start;
    }

    bool targetDragValidate(std::shared_ptr<CGui> gui, int index, std::shared_ptr<CGameObject> object) {
        ++drag_validations;
        last_target_index = index;
        last_target_object = object;
        if (gui && gui->hasDragSession()) {
            const auto *session = gui->getDragSession();
            last_source_index = session->sourceIndex;
            last_source_object = session->payload;
        }
        if (onValidation)
            onValidation();
        return allow_drop;
    }

    void targetDrop(std::shared_ptr<CGui> gui, int index, std::shared_ptr<CGameObject> object) {
        ++drops;
        if (onDrop)
            onDrop();
        last_target_index = index;
        last_target_object = object;
        if (gui && gui->hasDragSession()) {
            const auto *session = gui->getDragSession();
            last_source_index = session->sourceIndex;
            last_source_object = session->payload;
        }
    }

    void sourceDragCancel(std::shared_ptr<CGui>, int index, std::shared_ptr<CGameObject> object) {
        ++drag_cancels;
        last_source_index = index;
        last_source_object = object;
    }

    bool throwingDecision(std::shared_ptr<CGui>, int, std::shared_ptr<CGameObject>) {
        ++decisionFailures;
        throw std::runtime_error("list decision fixture failure");
    }

    void throwingAction(std::shared_ptr<CGui>, int, std::shared_ptr<CGameObject>) {
        ++actionFailures;
        throw std::runtime_error("list action fixture failure");
    }

    std::shared_ptr<CGameObject> sourceItem = std::make_shared<CGameObject>();
    std::shared_ptr<CGameObject> targetItem = std::make_shared<CGameObject>();
    std::shared_ptr<CGameObject> last_source_object;
    std::shared_ptr<CGameObject> last_source_click;
    std::shared_ptr<CGameObject> last_target_object;
    int last_source_index = -1;
    int last_source_click_index = -1;
    int last_target_index = -1;
    int source_clicks = 0;
    int target_clicks = 0;
    int drag_starts = 0;
    int drag_validations = 0;
    int drops = 0;
    int drag_cancels = 0;
    int decisionFailures = 0;
    int actionFailures = 0;
    bool allow_drag_start = true;
    bool allow_drop = true;
};

// Parent that exposes valid reflective widget callbacks plus a private one, used
// to prove config-driven CWidget render/click dispatch fails closed on bad names.
class WidgetCallbackPanel : public CGamePanel {
    V_META(WidgetCallbackPanel, CGamePanel,
           V_METHOD(WidgetCallbackPanel, renderWidget, void, std::shared_ptr<CGui>, std::shared_ptr<SDL_Rect>, int),
           V_METHOD(WidgetCallbackPanel, clickWidget, void, std::shared_ptr<CGui>))

  public:
    void renderWidget(std::shared_ptr<CGui>, std::shared_ptr<SDL_Rect>, int) { ++renders; }

    void clickWidget(std::shared_ptr<CGui>) { ++clicks; }

    int renders = 0;
    int clicks = 0;
};

void drain_event_loop() {
    auto loop = vstd::event_loop<>::instance();
    for (int i = 0; i < 5; ++i) {
        loop->run();
    }
}

std::shared_ptr<MouseEventRecorder> attach_mouse_recorder(const std::shared_ptr<CGui> &gui) {
    auto recorder = std::make_shared<MouseEventRecorder>();
    auto layout = std::make_shared<CLayout>();
    layout->setRect(10, 20, 100, 80);
    recorder->setLayout(layout);
    gui->pushChild(recorder);
    return recorder;
}

class DropTargetRecorder : public MouseEventRecorder {
  public:
    bool mouseEvent(std::shared_ptr<CGui> gui, SDL_EventType type, int button, int x, int y) override {
        MouseEventRecorder::mouseEvent(gui, type, button, x, y);
        if (type == SDL_EVENT_MOUSE_BUTTON_UP && button == SDL_BUTTON_LEFT && gui && gui->hasDragSession()) {
            gui->acceptDragSession(this->ptr<CGameGraphicsObject>());
        }
        return true;
    }
};

std::shared_ptr<DropTargetRecorder> attach_drop_target_recorder(const std::shared_ptr<CGui> &gui) {
    auto recorder = std::make_shared<DropTargetRecorder>();
    auto layout = std::make_shared<CLayout>();
    layout->setRect(200, 20, 100, 80);
    recorder->setLayout(layout);
    gui->pushChild(recorder);
    return recorder;
}

std::shared_ptr<CGame> create_gui_game(const std::shared_ptr<CGui> &gui) {
    type_registration::registerGuiTypes();
    type_registration::registerGuiPanelTypes();
    CTypes::register_type_metadata<RefreshCountingListView, CListView, CProxyTargetGraphicsObject, CGameGraphicsObject,
                                   CGameObject>();
    CTypes::register_type_metadata<QuestTextCountingPanel, CGameQuestPanel, CGamePanel, CGameGraphicsObject,
                                   CGameObject>();
    CTypes::register_type_metadata<DragCallbackPanel, CGamePanel, CGameGraphicsObject, CGameObject>();
    CTypes::register_type_metadata<WidgetCallbackPanel, CGamePanel, CGameGraphicsObject, CGameObject>();

    auto game = std::make_shared<CGame>();
    auto map = std::make_shared<CMap>();
    game->setMap(map);
    game->setGui(gui);
    map->setGame(game);
    gui->setGame(game);
    game->getObjectHandler()->registerType(CProxyGraphicsLayout::static_meta()->name(),
                                           []() { return std::make_shared<CProxyGraphicsLayout>(); });
    return game;
}

class WindowlessModalTestGui : public CGui {
  public:
    WindowlessModalTestGui() : CGui(WithoutWindow{}) {}
};

class DialogAttachFaultGui : public WindowlessModalTestGui {
  public:
    bool failAttach = false;
    void addChild(const std::shared_ptr<CGameGraphicsObject> &child) override {
        CGui::addChild(child);
        if (failAttach) {
            throw std::runtime_error("dialog-attach-primary");
        }
    }
};

std::shared_ptr<CDialog> makeNonblockingDialog() {
    auto state = std::make_shared<CDialogState>();
    state->setStateId("ENTRY");
    auto dialog = std::make_shared<CDialog>();
    dialog->setStates({state});
    return dialog;
}

void testNonblockingDialogReturnsExactAttachedPanelWithoutPumping() {
    auto loop = vstd::event_loop<>::instance();
    auto gui = std::make_shared<WindowlessModalTestGui>();
    auto game = create_gui_game(gui);
    int factories = 0;
    game->getObjectHandler()->registerType(CGameDialogPanel::static_meta()->name(), [&factories]() {
        ++factories;
        return std::make_shared<CGameDialogPanel>();
    });
    game->getObjectHandler()->registerConfig("dialogPanel",
                                             std::make_shared<json>(json{{"class", "CGameDialogPanel"}}));
    auto dialog = makeNonblockingDialog();
    int callbacks = 0;
    loop->invoke([&callbacks]() { ++callbacks; });
    constexpr int iterations = 64;
    for (int index = 0; index < iterations; ++index) {
        auto panel = game->getGuiHandler()->openDialog(dialog);
        expect_true(panel && panel->getDialog() == dialog && panel->getParent() == gui &&
                        gui->getChildren().size() == 1 && *gui->getChildren().begin() == panel,
                    "openDialog must return the exact attached native panel with the exact dialog");
        expect_true(factories == index + 1 && callbacks == 0,
                    "each nonblocking open must perform one factory and no queued callback work");
        if (panel) {
            panel->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_ESCAPE);
        }
        expect_true(gui->getChildren().empty(), "native escape must detach each returned panel");
    }
    loop->runReady();
    expect_true(factories == iterations && callbacks == 1,
                "64 opens must leave unrelated posted work for the caller to pump exactly once");
    game->getContext()->shutdown();
}

void testDialogSetupFailureClosesItsPanelAndBlockingCancellationStillOwnsCleanup() {
    auto loop = vstd::event_loop<>::instance();
    auto gui = std::make_shared<DialogAttachFaultGui>();
    auto game = create_gui_game(gui);
    game->getObjectHandler()->registerType(CGameDialogPanel::static_meta()->name(),
                                           []() { return std::make_shared<CGameDialogPanel>(); });
    game->getObjectHandler()->registerConfig("dialogPanel",
                                             std::make_shared<json>(json{{"class", "CGameDialogPanel"}}));
    auto dialog = makeNonblockingDialog();
    gui->failAttach = true;
    bool primary = false;
    try {
        game->getGuiHandler()->openDialog(dialog);
    } catch (const std::runtime_error &error) {
        primary = std::string(error.what()) == "dialog-attach-primary";
    }
    expect_true(primary && gui->getChildren().empty(),
                "a setup failure after actual attachment must preserve its primary error and remove its panel");
    gui->failAttach = false;
    expect_true(!game->getGuiHandler()->openDialog(nullptr) && gui->getChildren().empty(),
                "a null dialog must create no panel");
    auto waiting = game->getContext()->spawnTask(game->getGuiHandler()->showDialogAsync(dialog));
    expect_true(!waiting.finished() && gui->getChildren().size() == 1,
                "the existing asynchronous dialog must still wait while its native panel is attached");
    waiting.requestStop();
    for (int iteration = 0; iteration < 16 && !waiting.finished(); ++iteration) {
        loop->runReady();
    }
    expect_true(waiting.finished() && gui->getChildren().empty() && game->getContext()->isActive(),
                "cancellation must still close the blocking dialog without shutting down its context");
    game->setGui(nullptr);
    expect_true(!game->getGuiHandler()->openDialog(dialog), "headless dialog opens must return null without waiting");
    auto headless = game->getContext()->spawnTask(game->getGuiHandler()->showDialogAsync(dialog));
    expect_true(headless.finished(), "the existing headless asynchronous dialog must still complete inline");
    game->getContext()->shutdown();
}

struct ModalThreadProbe {
    std::thread::id createdOn;
    std::thread::id destroyedOn;
    std::atomic<bool> created = false;
    std::atomic<bool> destroyed = false;
};

class ThreadCheckedQuestionPanel : public CGameQuestionPanel {
  public:
    explicit ThreadCheckedQuestionPanel(std::shared_ptr<ModalThreadProbe> probe) : probe(std::move(probe)) {
        this->probe->createdOn = std::this_thread::get_id();
        this->probe->created.store(true, std::memory_order_release);
    }
    ~ThreadCheckedQuestionPanel() override {
        probe->destroyedOn = std::this_thread::get_id();
        probe->destroyed.store(true, std::memory_order_release);
    }

  private:
    std::shared_ptr<ModalThreadProbe> probe;
};

void testWorkerStartedModalConstructsAndCleansUpOnlyOnMainThread() {
    auto loop = vstd::event_loop<>::instance();
    const auto mainThread = std::this_thread::get_id();
    auto gui = std::make_shared<WindowlessModalTestGui>();
    auto game = create_gui_game(gui);
    auto probe = std::make_shared<ModalThreadProbe>();
    game->getObjectHandler()->registerType(CGameQuestionPanel::static_meta()->name(),
                                           [probe]() { return std::make_shared<ThreadCheckedQuestionPanel>(probe); });
    game->getObjectHandler()->registerConfig("questionPanel",
                                             std::make_shared<json>(json{{"class", "CGameQuestionPanel"}}));
    auto outcome = std::make_shared<std::promise<vstd::task_handle<bool>>>();
    auto future = outcome->get_future();
    const bool submitted =
        game_async::workerPool()->submit([context = game->getContext(), handler = game->getGuiHandler(), outcome]() {
            try {
                outcome->set_value(context->spawnTask(handler->showConfirmAsync("Worker request", "Await on main.")));
            } catch (...) {
                outcome->set_exception(std::current_exception());
            }
        });
    std::future_status status;
    {
        pybind11::gil_scoped_release release;
        status = future.wait_for(std::chrono::seconds(2));
    }
    expect_true(submitted && status == std::future_status::ready, "the worker must start and suspend its modal task");
    if (!submitted || status != std::future_status::ready) {
        return;
    }
    auto waiting = future.get();
    expect_true(!probe->created.load(std::memory_order_acquire),
                "starting a modal on a worker must defer panel construction until the main loop runs");
    const auto openedDeadline = std::chrono::steady_clock::now() + std::chrono::seconds(2);
    while (!probe->created.load(std::memory_order_acquire) && !waiting.finished() &&
           std::chrono::steady_clock::now() < openedDeadline) {
        loop->runReady();
        game_async::waitForProgress();
    }
    expect_true(probe->created.load(std::memory_order_acquire) && probe->createdOn == mainThread,
                "the main thread must construct a worker-requested modal");
    {
        pybind11::gil_scoped_release release;
        std::thread cancel([waiting]() { waiting.requestStop(); });
        cancel.join();
    }
    const auto closedDeadline = std::chrono::steady_clock::now() + std::chrono::seconds(2);
    while (!waiting.finished() && std::chrono::steady_clock::now() < closedDeadline) {
        loop->runReady();
        game_async::waitForProgress();
    }
    expect_true(waiting.finished() && probe->destroyed.load(std::memory_order_acquire) &&
                    probe->destroyedOn == mainThread,
                "worker cancellation must close and destroy the modal on the main thread");
    expect_true(gui->getChildren().empty(), "worker cancellation must leave no orphan modal panel");
}

void testCancellingModalTaskClosesItsPanelWithoutShuttingDownTheSession() {
    SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");
    auto loop = vstd::event_loop<>::instance();
    auto gui = std::make_shared<CGui>();
    auto game = create_gui_game(gui);
    game->getObjectHandler()->registerType(CGameQuestionPanel::static_meta()->name(),
                                           []() { return std::make_shared<CGameQuestionPanel>(); });
    game->getObjectHandler()->registerConfig("questionPanel",
                                             std::make_shared<json>(json{{"class", "CGameQuestionPanel"}}));
    const auto children = gui->getChildren().size();
    auto pending = game->getContext()->spawnTask(game->getGuiHandler()->showConfirmAsync("Pending", "Cancel me."));
    expect_true(!pending.finished() && gui->getChildren().size() == children + 1,
                "a pending confirmation must own one attached modal panel");
    pending.requestStop();
    for (int iteration = 0; iteration < 16 && !pending.finished(); ++iteration) {
        loop->runReady();
    }
    expect_true(pending.finished() && game->getContext()->isActive(),
                "cancelling one modal task must finish it while keeping its game context active");
    expect_true(gui->getChildren().size() == children,
                "cancelling a modal task must remove its panel instead of leaving an input-blocking orphan");

    auto following = game->getContext()->spawnTask(game->getGuiHandler()->showConfirmAsync("Next", "Still usable."));
    for (const auto &child : gui->getChildren()) {
        if (auto question = vstd::cast<CGameQuestionPanel>(child)) {
            question->clickYes(gui);
        }
    }
    for (int iteration = 0; iteration < 16 && !following.finished(); ++iteration) {
        loop->runReady();
    }
    expect_true(following.finished() && following.get(),
                "the same active session must support another confirmation after a prior task is cancelled");
    expect_true(gui->getChildren().size() == children, "the subsequent completed modal must release its panel");
}

void testConcurrentTextModalsShareInputUntilTheLastLeaseAndPreserveExternalInput() {
    SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");
    auto loop = vstd::event_loop<>::instance();
    auto gui = std::make_shared<CGui>();
    auto game = create_gui_game(gui);
    game->getObjectHandler()->registerType(CGameCampaignBrowserPanel::static_meta()->name(),
                                           []() { return std::make_shared<CGameCampaignBrowserPanel>(); });
    game->getObjectHandler()->registerConfig("campaignBrowserPanel",
                                             std::make_shared<json>(json{{"class", "CGameCampaignBrowserPanel"}}));
    auto otherHandler = std::make_shared<CGuiHandler>(game);
    auto *inputWindow = gui->getWindow();
    const bool originalInput = SDL_TextInputActive(inputWindow);
    struct RestoreTextInput {
        SDL_Window *window;
        bool active;
        ~RestoreTextInput() {
            if (active) {
                SDL_StartTextInput(window);
            } else {
                SDL_StopTextInput(window);
            }
        }
    } restore{inputWindow, originalInput};
    const auto children = gui->getChildren().size();
    for (const bool externalInput : {false, true}) {
        if (externalInput) {
            SDL_StartTextInput(inputWindow);
        } else {
            SDL_StopTextInput(inputWindow);
        }
        auto first = game->getContext()->spawnTask(game->getGuiHandler()->showTextInputAsync("First", "First input"));
        auto second = game->getContext()->spawnTask(otherHandler->showTextInputAsync("Second", "Second input"));
        expect_true(!first.finished() && !second.finished() && SDL_TextInputActive(inputWindow),
                    "overlapping text modals must keep SDL input active across different GUI handlers");
        first.requestStop();
        for (int iteration = 0; iteration < 16 && !first.finished(); ++iteration) {
            loop->runReady();
        }
        expect_true(first.finished() && !second.finished() && SDL_TextInputActive(inputWindow),
                    "cancelling the first text modal must not stop input needed by the remaining modal");
        second.requestStop();
        for (int iteration = 0; iteration < 16 && !second.finished(); ++iteration) {
            loop->runReady();
        }
        expect_true(second.finished() && (SDL_TextInputActive(inputWindow)) == externalInput,
                    "the final text modal must restore input ownership without stopping externally active input");
        expect_true(gui->getChildren().size() == children, "cancelled text modals must release their panels");
    }
}

std::shared_ptr<CGame> create_loader_gui_game(const std::string &guiClass = "CGui") {
    auto game = std::make_shared<CGame>();
    for (const auto &[name, builder] : *CTypes::builders()) {
        game->getObjectHandler()->registerType(name, builder);
    }
    auto guiConfig = std::make_shared<json>();
    (*guiConfig)["class"] = guiClass;
    game->getObjectHandler()->registerConfig("gui", guiConfig);
    return game;
}

struct DragListHarness {
    std::shared_ptr<CGui> gui;
    std::shared_ptr<CGame> game;
    std::shared_ptr<DragCallbackPanel> panel;
    std::shared_ptr<CListView> source;
    std::shared_ptr<CListView> target;
};

std::shared_ptr<CLayout> fixed_layout(int x, int y, int w, int h) {
    auto layout = std::make_shared<CLayout>();
    layout->setRect(x, y, w, h);
    return layout;
}

void expect_rect(std::shared_ptr<SDL_Rect> rect, int x, int y, int w, int h, const char *message) {
    expect_true(rect && rect->x == x && rect->y == y && rect->w == w && rect->h == h, message);
}

void test_layout_runtime_overrides_preserve_serialized_percentage_layouts() {
    auto parent = std::make_shared<CGameGraphicsObject>();
    auto parentLayout = std::make_shared<CLayout>();
    parentLayout->setRect(10, 20, 200, 100);
    parent->setLayout(parentLayout);

    auto child = std::make_shared<CGameGraphicsObject>();
    auto childLayout = std::make_shared<CLayout>();
    childLayout->setX("10%");
    childLayout->setY("20%");
    childLayout->setW("50%");
    childLayout->setH("25%");
    child->setLayout(childLayout);
    parent->addChild(child);

    expect_rect(childLayout->getRect(child), 30, 40, 100, 25,
                "percentage child layout should resolve from the serialized parent rectangle");

    parentLayout->setRuntimeRect(15, 25, 400, 200);
    expect_rect(childLayout->getRect(child), 55, 65, 200, 50,
                "percentage child layout should recompute from the runtime parent rectangle");
    expect_true(parentLayout->getX() == "10" && parentLayout->getY() == "20" && parentLayout->getW() == "200" &&
                    parentLayout->getH() == "100",
                "parent runtime rectangle should not rewrite serialized layout values");

    childLayout->setRuntimeW(90);
    childLayout->setRuntimeH(40);
    expect_rect(childLayout->getRect(child), 55, 65, 90, 40,
                "partial runtime size overrides should preserve percentage position");

    childLayout->setRuntimeX(7);
    childLayout->setRuntimeY(8);
    expect_rect(childLayout->getRect(child), 22, 33, 90, 40,
                "partial runtime position overrides should move relative to the current parent rectangle");
    expect_true(childLayout->getX() == "10%" && childLayout->getY() == "20%" && childLayout->getW() == "50%" &&
                    childLayout->getH() == "25%",
                "child runtime rectangle should not rewrite serialized percentage layout values");

    childLayout->clearRuntimeRect();
    expect_rect(childLayout->getRect(child), 55, 65, 200, 50,
                "clearing child runtime overrides should restore percentage resolution against the runtime parent");

    parentLayout->clearRuntimeRect();
    expect_rect(childLayout->getRect(child), 30, 40, 100, 25,
                "clearing parent runtime overrides should restore the serialized parent rectangle");
}

void test_layout_fractional_percentages_resolve_exact_design_pixels() {
    auto parent = std::make_shared<CGameGraphicsObject>();
    auto parentLayout = std::make_shared<CLayout>();
    parentLayout->setRect(0, 0, 1920, 1080);
    parent->setLayout(parentLayout);

    auto child = std::make_shared<CGameGraphicsObject>();
    auto childLayout = std::make_shared<CCenteredLayout>();
    childLayout->setW("41.67%");
    childLayout->setH("55.56%");
    child->setLayout(childLayout);
    parent->addChild(child);

    expect_rect(childLayout->getRect(child), 560, 240, 800, 600,
                "fractional percentages should reproduce the 800x600 design rect at 1920x1080");

    parentLayout->setRuntimeRect(0, 0, 2560, 1440);
    expect_rect(childLayout->getRect(child), 747, 320, 1066, 800,
                "fractional percentages should scale panels with a larger root rectangle");

    childLayout->setW("12.5");
    expect_true(childLayout->getRect(child)->w == 0, "fractional plain pixel values should stay invalid");
    childLayout->setW("nan%");
    expect_true(childLayout->getRect(child)->w == 0, "non-finite percentages should stay invalid");
}

void test_layout_cached_values_preserve_numeric_contract() {
    auto parent = std::make_shared<CGameGraphicsObject>();
    parent->setLayout(fixed_layout(11, -7, 257, 103));
    auto child = std::make_shared<CGameGraphicsObject>();
    auto layout = std::make_shared<CLayout>();
    child->setLayout(layout);
    parent->addChild(child);

    struct NumericCase {
        const char *value;
        int horizontal;
        int vertical;
    };
    const NumericCase cases[] = {{"12", 12, 12},       {"-12", -12, -12},
                                 {" +12", 12, 12},     {"12.5%", 32, 12},
                                 {"-12.5%", -32, -12}, {".5%", 1, 0},
                                 {"1.5e2%", 385, 154}, {"", 0, 0},
                                 {"12 ", 0, 0},        {"12.5", 0, 0},
                                 {"nan%", 0, 0},       {"inf%", 0, 0},
                                 {"1e999%", 0, 0},     {"99999999999999999", 0, 0},
                                 {"%", 0, 0},          {"25%junk", 0, 0},
                                 {"1 + 2", 0, 0}};
    for (const auto &sample : cases) {
        layout->setX(sample.value);
        layout->setY(sample.value);
        layout->setW(sample.value);
        layout->setH(sample.value);
        for (int query = 0; query < 3; ++query) {
            expect_rect(layout->getRect(child), 11 + sample.horizontal, -7 + sample.vertical,
                        std::max(0, sample.horizontal), std::max(0, sample.vertical),
                        "cold and cached dimensions must retain numeric parsing and truncation semantics");
        }
    }
}

void test_layout_cached_values_follow_setters_reparenting_and_runtime_overrides() {
    auto parent = std::make_shared<CGameGraphicsObject>();
    auto parentLayout = fixed_layout(11, -7, 257, 103);
    parent->setLayout(parentLayout);
    auto child = std::make_shared<CGameGraphicsObject>();
    auto layout = std::make_shared<CLayout>();
    layout->setX("25%");
    layout->setY("-12.5%");
    layout->setW("50.5%");
    layout->setH("75%");
    child->setLayout(layout);
    parent->addChild(child);
    expect_rect(layout->getRect(child), 75, -19, 129, 77,
                "fractional percentages must resolve before warming their parsed values");

    parentLayout->setRuntimeRect(11, -7, 503, 199);
    expect_rect(layout->getRect(child), 136, -31, 254, 149,
                "cached percentages must use current parent dimensions after a resize");

    layout->setStringProperty("x", "10%");
    layout->setStringProperty("y", "20%");
    layout->setStringProperty("w", "25%");
    layout->setStringProperty("h", "50%");
    expect_rect(layout->getRect(child), 61, 32, 125, 99,
                "reflected property setters must invalidate each previously parsed dimension");

    layout->setRuntimeRect(3, 4, 5, 6);
    layout->setX("40%");
    layout->setY("30%");
    layout->setW("80%");
    layout->setH("60%");
    expect_rect(layout->getRect(child), 14, -3, 5, 6,
                "runtime overrides must retain precedence while configured dimensions change");
    layout->clearRuntimeRect();
    expect_rect(layout->getRect(child), 212, 52, 402, 119,
                "clearing runtime overrides must use configured values set during the override");

    auto secondParent = std::make_shared<CGameGraphicsObject>();
    secondParent->setLayout(fixed_layout(-20, 30, 101, 51));
    child->setParent(secondParent);
    expect_rect(layout->getRect(child), 20, 45, 80, 30,
                "reparenting must evaluate cached percentages against the new parent");

    layout->setRect(8, 9, 10, 11);
    expect_rect(layout->getRect(child), -12, 39, 10, 11,
                "setting a complete configured rectangle must invalidate all four parsed values");
    layout->setHorizontal("PARENT");
    layout->setVertical("PARENT");
    expect_rect(layout->getRect(child), -20, 30, 101, 51,
                "parent alignment must continue to bypass configured size values");
    layout->setW("22");
    layout->setH("33");
    layout->setHorizontal("RIGHT");
    layout->setVertical("DOWN");
    expect_rect(layout->getRect(child), 59, 48, 22, 33,
                "leaving parent alignment must resolve dimensions changed while they were bypassed");
}

void test_layout_minimum_size_floors_percentage_panels() {
    auto parent = std::make_shared<CGameGraphicsObject>();
    auto parentLayout = std::make_shared<CLayout>();
    parentLayout->setRect(0, 0, 1280, 720);
    parent->setLayout(parentLayout);

    auto child = std::make_shared<CGameGraphicsObject>();
    auto childLayout = std::make_shared<CCenteredLayout>();
    childLayout->setW("41.67%");
    childLayout->setH("55.56%");
    childLayout->setMinW(800);
    childLayout->setMinH(600);
    child->setLayout(childLayout);
    parent->addChild(child);

    expect_rect(childLayout->getRect(child), 240, 60, 800, 600,
                "panels below the minimum size should be floored and stay centered");

    parentLayout->setRuntimeRect(0, 0, 1920, 1080);
    expect_rect(childLayout->getRect(child), 560, 240, 800, 600,
                "the minimum floor should hand off exactly at the design resolution");

    childLayout->setRuntimeW(320);
    childLayout->setRuntimeH(200);
    expect_rect(childLayout->getRect(child), 800, 440, 320, 200,
                "runtime size overrides should bypass the minimum floor");

    childLayout->clearRuntimeRect();
    parentLayout->setRuntimeRect(0, 0, 1280, 720);
    childLayout->setMinW(-50);
    childLayout->setMinH(-50);
    expect_rect(childLayout->getRect(child), 374, 160, 533, 400, "negative minimum sizes should be ignored");
}

void test_repeated_gui_creation_preserves_live_window_and_renderer() {
    SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");

    auto survivor = std::make_shared<CGui>();
    auto window = SDL_GetRenderWindow(survivor->getRenderer());
    expect_true(window != nullptr, "surviving GUI should own a window");
    if (!window) {
        return;
    }
    const auto windowId = SDL_GetWindowID(window);
    const auto icon = CResourcesProvider::getInstance()->getPathFromBaseSearchPath("images/skull.png");
    expect_true(!icon.empty() && fn::sdl::loadImage(icon.c_str()), "the desktop icon must be a packaged SDL image");
    expect_true(!fn::sdl::setWindowIcon(nullptr, icon) && !fn::sdl::setWindowIcon(window, {}) &&
                    !fn::sdl::setWindowIcon(window, icon),
                "a dummy driver or missing window or asset must silently skip icon installation");
    // Create many GUI instances while retaining
    // a window whose renderer must remain usable after later GUI construction.
    for (int index = 0; index < 270; ++index) {
        auto transient = std::make_shared<CGui>();
        expect_true(SDL_GetWindowFromID(windowId) == window, "later GUI construction must preserve live windows");
    }
    expect_true(SDL_SetRenderDrawColor(survivor->getRenderer(), 17, 34, 51, 255),
                "the surviving renderer should still accept draw commands");
    expect_true(SDL_RenderClear(survivor->getRenderer()), "the surviving renderer should clear its surface");
    Uint32 pixel = 0;
    SDL_Rect sample{0, 0, 1, 1};
    expect_true(readTestPixels(survivor->getRenderer(), &sample, SDL_PIXELFORMAT_ARGB8888, &pixel, sizeof(pixel)),
                "the surviving renderer should support pixel readback");
    expect_true((pixel & 0x00ffffffu) == 0x00112233u, "the surviving surface should contain the rendered color");
}

void test_gui_window_is_resizable_and_guard_paths_fail_closed() {
    SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");

    auto gui = std::make_shared<CGui>();
    SDL_Window *window = SDL_GetRenderWindow(gui->getRenderer());
    expect_true(window != nullptr, "GUI renderer should expose its SDL window");
    if (window) {
        const auto flags = SDL_GetWindowFlags(window);
        expect_true((flags & SDL_WINDOW_RESIZABLE) != 0, "GUI window should be created resizable");

        int minimum_width = 0;
        int minimum_height = 0;
        SDL_GetWindowMinimumSize(window, &minimum_width, &minimum_height);
        expect_true(minimum_width == 320 && minimum_height == 240,
                    "GUI window should enforce the logical minimum size");
    }

    gui->setLayout(fixed_layout(0, 0, 1920, 1080));
    gui->setWidth(100);
    gui->setHeight(100);
    expect_true(gui->getWidth() == 320 && gui->getHeight() == 240, "GUI logical size should clamp to the minimum");
    expect_true(gui->getLayout()->getW() == "1920" && gui->getLayout()->getH() == "1080",
                "GUI runtime resize should not rewrite serialized root layout dimensions");
    gui->setWidth(9000);
    gui->setHeight(5000);
    expect_true(gui->getWidth() == 7680 && gui->getHeight() == 4320, "GUI logical size should clamp to the maximum");

    expect_true(!gui->event(nullptr), "GUI should reject null SDL events");
    expect_true(!gui->isPointerCapturedBy(nullptr), "GUI should reject null pointer capture probes");
    expect_true(gui->getDragSession() == nullptr, "new GUI should not expose a drag session");
    const std::shared_ptr<const CGui> const_gui = gui;
    expect_true(const_gui->getDragSession() == nullptr, "const drag-session accessor should fail closed");

    auto payload = std::make_shared<CGameObject>();
    auto unattached_source = std::make_shared<MouseEventRecorder>();
    gui->startDragSession(unattached_source, payload, 1, 10, 20);
    expect_true(!gui->hasDragSession(), "unattached widgets should not start GUI drag sessions");

    auto captured_source = attach_mouse_recorder(gui);
    gui->capturePointer(captured_source);
    expect_true(gui->isPointerCapturedBy(captured_source), "attached widgets should be eligible for pointer capture");
    captured_source->setParent(nullptr);

    SDL_Event captured_motion{};
    captured_motion.type = SDL_EVENT_MOUSE_MOTION;
    captured_motion.motion.x = 30;
    captured_motion.motion.y = 40;
    captured_motion.motion.xrel = 1;
    captured_motion.motion.yrel = 1;
    expect_true(!gui->event(&captured_motion), "detached pointer capture should be released without dispatch");
    expect_true(!gui->hasPointerCapture(), "stale pointer capture should be cleared");
    gui->removeChild(captured_source);

    auto source = attach_mouse_recorder(gui);
    auto target = attach_drop_target_recorder(gui);
    gui->startDragSession(source, payload, 5, 20, 30);
    expect_true(gui->hasDragSession(), "attached widgets should start GUI drag sessions");
    expect_true(const_gui->getDragSession() != nullptr, "const drag-session accessor should expose active sessions");
    gui->acceptDragSession(target);
    gui->updateDragSession(80, 90);
    gui->cancelDragSession();
    expect_true(gui->getDragSession() && gui->getDragSession()->canceled, "canceling a drag session should mark it");
    gui->clearDragSession();

    gui->startDragSession(source, payload, 6, 20, 30);
    SDL_Event release{};
    release.type = SDL_EVENT_MOUSE_BUTTON_UP;
    release.button.button = SDL_BUTTON_LEFT;
    release.button.x = 900;
    release.button.y = 900;
    gui->event(&release);
    expect_true(!gui->hasDragSession(), "button release without an accepted target should clear the drag session");

    if (window) {
        const int previous_width = gui->getWidth();
        const int previous_height = gui->getHeight();
        SDL_Event wrong_window_resize{};
        wrong_window_resize.type = SDL_EVENT_WINDOW_RESIZED;
        wrong_window_resize.window.windowID = SDL_GetWindowID(window) + 1;
        wrong_window_resize.window.data1 = 800;
        wrong_window_resize.window.data2 = 600;
        gui->event(&wrong_window_resize);
        expect_true(gui->getWidth() == previous_width && gui->getHeight() == previous_height,
                    "resize events for another SDL window should be ignored");
    }
}

DragListHarness create_drag_list_harness() {
    SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");

    DragListHarness harness;
    harness.gui = std::make_shared<CGui>();
    harness.game = create_gui_game(harness.gui);
    harness.panel = std::make_shared<DragCallbackPanel>();
    harness.source = std::make_shared<CListView>();
    harness.target = std::make_shared<CListView>();

    harness.panel->sourceItem->setGame(harness.game);
    harness.panel->sourceItem->setName("sourceItem");
    harness.panel->targetItem->setGame(harness.game);
    harness.panel->targetItem->setName("targetItem");

    harness.panel->setLayout(fixed_layout(0, 0, 200, 100));
    harness.source->setLayout(fixed_layout(0, 0, 50, 50));
    harness.source->setCollection("sourceCollection");
    harness.source->setCallback("sourceClick");
    harness.source->setTileSize(50);
    harness.source->setXPrefferedSize(1);
    harness.source->setYPrefferedSize(1);

    harness.target->setLayout(fixed_layout(100, 0, 50, 50));
    harness.target->setCollection("targetCollection");
    harness.target->setCallback("targetClick");
    harness.target->setTileSize(50);
    harness.target->setXPrefferedSize(1);
    harness.target->setYPrefferedSize(1);

    harness.panel->addChild(harness.source);
    harness.panel->addChild(harness.target);
    harness.gui->pushChild(harness.panel);
    return harness;
}

void test_widget_ignores_unarmed_non_left_clicks() {
    auto widget = std::make_shared<CWidget>();

    expect_true(!widget->mouseEvent(nullptr, SDL_EVENT_MOUSE_BUTTON_DOWN, SDL_BUTTON_RIGHT, 0, 0),
                "plain widget should ignore right clicks when no click callback is armed");
}

void test_list_view_refreshes_from_generic_property_notifications() {
    SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");

    auto gui = std::make_shared<CGui>();
    auto game = create_gui_game(gui);
    auto refresh_target = std::make_shared<CGameObject>();
    auto list = std::make_shared<RefreshCountingListView>();
    gui->pushChild(list);
    list->setResolvedRefreshTarget(refresh_target);
    list->setRefreshOnPropertyChanged(true);

    list->refresh();
    const int after_initial_refresh = list->refresh_count;

    refresh_target->setNumericProperty("threat", 1);
    drain_event_loop();

    expect_true(list->refresh_count == after_initial_refresh + 1,
                "generic propertyChanged subscription should refresh the list for any changed property");
}

void test_list_view_coalesces_property_refreshes_per_event_loop_tick() {
    SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");

    auto gui = std::make_shared<CGui>();
    auto game = create_gui_game(gui);
    auto refresh_target = std::make_shared<CGameObject>();
    auto list = std::make_shared<RefreshCountingListView>();
    gui->pushChild(list);
    list->setResolvedRefreshTarget(refresh_target);
    list->setRefreshOnPropertyChanged(true);

    list->refresh();
    const int after_initial_refresh = list->refresh_count;

    refresh_target->setNumericProperty("threat", 1);
    refresh_target->setStringProperty("label", "first");
    refresh_target->setBoolProperty("enabled", true);
    expect_true(list->refresh_count == after_initial_refresh,
                "property notifications should queue refresh work instead of refreshing synchronously");

    drain_event_loop();

    expect_true(list->refresh_count == after_initial_refresh + 1,
                "multiple property notifications in one event-loop turn should coalesce to one list refresh");
}

void test_list_view_skips_queued_property_refresh_after_detach() {
    SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");

    auto gui = std::make_shared<CGui>();
    auto game = create_gui_game(gui);
    auto refresh_target = std::make_shared<CGameObject>();
    auto list = std::make_shared<RefreshCountingListView>();
    gui->pushChild(list);
    list->setResolvedRefreshTarget(refresh_target);
    list->setRefreshOnPropertyChanged(true);

    list->refresh();
    const int after_initial_refresh = list->refresh_count;

    refresh_target->setNumericProperty("threat", 1);
    gui->removeChild(list);
    drain_event_loop();

    expect_true(list->refresh_count == after_initial_refresh, "detached list views should ignore queued refresh work");
}

void test_list_view_refresh_event_compatibility() {
    SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");

    auto gui = std::make_shared<CGui>();
    auto game = create_gui_game(gui);
    auto refresh_target = std::make_shared<CGameObject>();
    auto list = std::make_shared<RefreshCountingListView>();
    gui->pushChild(list);
    list->setResolvedRefreshTarget(refresh_target);
    list->setRefreshEvent("legacyRefresh");

    list->refresh();
    const int after_initial_refresh = list->refresh_count;

    refresh_target->signal("legacyRefresh");
    drain_event_loop();

    expect_true(list->refresh_count == after_initial_refresh + 1,
                "legacy no-argument refreshEvent subscription should still refresh the list");
}

void test_list_view_property_subscriptions_follow_resolved_target_and_null() {
    SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");

    auto gui = std::make_shared<CGui>();
    auto game = create_gui_game(gui);
    auto first_target = std::make_shared<CGameObject>();
    auto second_target = std::make_shared<CGameObject>();
    auto list = std::make_shared<RefreshCountingListView>();
    gui->pushChild(list);
    list->setResolvedRefreshTarget(first_target);
    list->setRefreshProperties({"label"});

    list->refresh();
    const int after_initial_refresh = list->refresh_count;

    first_target->setStringProperty("label", "first");
    drain_event_loop();
    expect_true(list->refresh_count == after_initial_refresh + 1,
                "property-specific subscription should refresh for the selected property");

    first_target->setNumericProperty("threat", 1);
    drain_event_loop();
    expect_true(list->refresh_count == after_initial_refresh + 1,
                "property-specific subscription should ignore unrelated property notifications");

    list->setResolvedRefreshTarget(second_target);
    list->refresh();
    expect_true(list->refresh_count == after_initial_refresh + 2,
                "subscription refresh should reconnect when the resolved refresh target changes");

    first_target->setStringProperty("label", "stale");
    drain_event_loop();
    expect_true(list->refresh_count == after_initial_refresh + 2,
                "old refresh target should be disconnected after reconnecting to a new target");

    second_target->setStringProperty("label", "second");
    drain_event_loop();
    expect_true(list->refresh_count == after_initial_refresh + 3,
                "new refresh target should drive later property-specific refreshes");

    list->setResolvedRefreshTarget(nullptr);
    list->refresh();
    expect_true(list->refresh_count == after_initial_refresh + 4,
                "subscription refresh should handle the refresh script resolving to null");

    second_target->setStringProperty("label", "after-null");
    drain_event_loop();
    expect_true(list->refresh_count == after_initial_refresh + 4,
                "previous refresh target should be disconnected when the refresh script resolves to null");
}

void test_list_view_refresh_property_collision_fails_closed() {
    SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");

    auto gui = std::make_shared<CGui>();
    auto game = create_gui_game(gui);
    auto refresh_target = std::make_shared<CGameObject>();
    auto list = std::make_shared<RefreshCountingListView>();
    gui->pushChild(list);
    list->setResolvedRefreshTarget(refresh_target);

    // "inventory" derives the "inventoryChanged" channel, which collides with the
    // typed engine signal CCreature emits. Configuring it as a refreshProperty must
    // fail closed: the list must NOT wire a property-specific reflective subscription
    // on the typed channel (no spoofing in either direction) while a valid configured
    // property ("label") still refreshes normally.
    list->setRefreshProperties({"inventory", "label"});

    list->refresh();
    const int after_initial_refresh = list->refresh_count;

    // A direct typed-engine emission on the colliding channel must NOT refresh the list
    // (the colliding property was never subscribed) and must not crash.
    refresh_target->signal("inventoryChanged");
    drain_event_loop();
    expect_true(list->refresh_count == after_initial_refresh,
                "a refreshProperty colliding with a typed engine signal must not be subscribed (fail closed)");

    // A dynamic property literally named "inventory" must not refresh the list either:
    // its per-property notification is dropped fail-closed and the name is rejected.
    refresh_target->setStringProperty("inventory", "spoofed");
    drain_event_loop();
    expect_true(list->refresh_count == after_initial_refresh,
                "a colliding dynamic property change must not drive a fail-closed refreshProperty");

    // The valid configured property still refreshes.
    refresh_target->setStringProperty("label", "ok");
    drain_event_loop();
    expect_true(list->refresh_count == after_initial_refresh + 1,
                "a non-colliding configured refreshProperty must still refresh the list");
}

void test_quest_panel_rebuilds_text_only_when_quest_data_changes() {
    SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");

    auto gui = std::make_shared<CGui>();
    auto game = create_gui_game(gui);
    auto player = std::make_shared<CPlayer>();
    auto panel = std::make_shared<QuestTextCountingPanel>();
    panel->setLayout(fixed_layout(0, 0, 200, 100));
    panel->setResolvedQuestSource(player);
    gui->pushChild(panel);

    auto active = std::make_shared<CQuest>();
    active->setName("reactiveQuest");
    active->setDescription("Recover the sunken sigil");
    player->setQuests({active});
    drain_event_loop();

    const auto initial = panel->getText(gui);
    expect_true(initial.find("[Active] Recover the sunken sigil") != std::string::npos,
                "quest panel should render the active quest description");
    expect_true(panel->build_count == 1, "the first quest journal read should build the text exactly once");

    expect_true(panel->getText(gui) == initial, "repeated reads should serve the cached quest text");
    drain_event_loop();
    expect_true(panel->getText(gui) == initial, "cached quest text should survive idle event-loop turns");
    expect_true(panel->build_count == 1, "quest text must not be rebuilt while the quest log is unchanged");

    player->setNumericProperty("threat", 7);
    drain_event_loop();
    panel->getText(gui);
    expect_true(panel->build_count == 1, "unrelated player property changes must not rebuild the quest text");

    auto completed = std::make_shared<CQuest>();
    completed->setName("finishedQuest");
    completed->setDescription("Silence the bell tower");
    player->setCompletedQuests({completed});
    drain_event_loop();
    const auto updated = panel->getText(gui);
    expect_true(updated.find("[Completed] Silence the bell tower") == std::string::npos,
                "the active tab should keep completed quests in their separate tab");
    expect_true(updated.find("[Active] Recover the sunken sigil") != std::string::npos,
                "quest panel should keep rendering still-active quests after a rebuild");
    expect_true(panel->build_count == 2, "a quest-log change should trigger exactly one coalesced rebuild");
    panel->showCompleted(gui);
    expect_true(panel->getText(gui).find("[Completed] Silence the bell tower") != std::string::npos,
                "the completed tab should expose newly completed quests");
}

void test_quest_journal_navigation_reaches_history_beyond_texture_limit() {
    SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");
    auto gui = std::make_shared<CGui>();
    auto game = create_gui_game(gui);
    auto player = std::make_shared<CPlayer>();
    auto panel = std::make_shared<QuestTextCountingPanel>();
    panel->setLayout(fixed_layout(0, 0, 800, 600));
    panel->setResolvedQuestSource(player);
    gui->pushChild(panel);

    std::set<std::shared_ptr<CQuest>> completed;
    for (int i = 0; i < 60; ++i) {
        auto quest = std::make_shared<CQuest>();
        quest->setDescription("Completed campaign chapter " + std::to_string(i) + ": recover the town's lost relic.");
        completed.insert(quest);
    }
    auto active = std::make_shared<CQuest>();
    active->setDescription("FINAL ACTIVE OBJECTIVE");
    (*completed.rbegin())->setDescription("FINAL COMPLETED OBJECTIVE");
    player->setCompletedQuests(completed);
    player->setQuests({active});
    panel->showCompleted(gui);
    expect_true(panel->getText(gui).size() > 4096, "journal fixture should exceed the whole-text texture limit");
    const auto firstPage = panel->getViewportText(gui);
    const int firstMeasures = panel->paragraph_measure_count;
    expect_true(firstMeasures > 0, "journal should measure its paragraphs on the first layout");
    for (int frame = 0; frame < 20; ++frame) {
        gui->render(frame);
    }
    expect_true(panel->paragraph_measure_count == firstMeasures && panel->build_count == 1,
                "idle journal rendering must not rebuild text or remeasure paragraphs");
    expect_true(firstPage.find("[Completed]") != std::string::npos &&
                    firstPage.find("FINAL COMPLETED OBJECTIVE") == std::string::npos,
                "the initial viewport should show history before the distant completed objective");

    SDL_Event key{};
    key.type = SDL_EVENT_KEY_DOWN;
    key.key.key = SDLK_END;
    gui->event(&key);
    expect_true(panel->getScrollOffset() > 0 && panel->getScrollOffset() == panel->getScrollMaximum(),
                "End should reach the bottom of a long journal through normal GUI input");
    expect_true(panel->getViewportText(gui).find("FINAL COMPLETED OBJECTIVE") != std::string::npos,
                "the final completed objective must remain reachable beyond 4096 bytes of history");
    const int bottom = panel->getScrollOffset();
    key.key.key = SDLK_PAGEUP;
    gui->event(&key);
    expect_true(panel->getScrollOffset() < bottom && panel->getScrollOffset() > 0,
                "Page Up should move through intermediate journal history");
    key.key.key = SDLK_PAGEDOWN;
    gui->event(&key);
    expect_true(panel->getScrollOffset() == bottom, "Page Down should return to the final page");
    key.key.key = SDLK_HOME;
    gui->event(&key);
    expect_true(panel->getViewportText(gui) == firstPage && panel->getScrollOffset() == 0,
                "Home should restore the initial viewport exactly");

    SDL_Event wheel{};
    wheel.type = SDL_EVENT_MOUSE_WHEEL;
    wheel.wheel.y = -1;
    wheel.wheel.integer_y = -1;
    gui->event(&wheel);
    expect_true(panel->getScrollOffset() > 0, "mouse-wheel scrolling should navigate the journal");
    key.key.key = SDLK_HOME;
    gui->event(&key);
    key.key.key = SDLK_DOWN;
    gui->event(&key);
    expect_true(panel->getScrollOffset() > 0, "Down should move by a line");
    key.key.key = SDLK_UP;
    gui->event(&key);
    expect_true(panel->getScrollOffset() == 0, "Up should restore the previous line");
    key.key.key = SDLK_END;
    gui->event(&key);
    expect_true(panel->paragraph_measure_count == firstMeasures, "scrolling must reuse all measured paragraph heights");
    panel->getLayout()->setRuntimeW(400);
    expect_true(panel->getViewportText(gui).size() > 0, "a resized journal should rebuild wrapping and retain content");
    expect_true(panel->build_count == 1, "scrolling and resizing must reuse the cached quest text");
    expect_true(panel->paragraph_measure_count == 2 * firstMeasures,
                "a width change should remeasure every paragraph exactly once");

    std::string unicodeDescription;
    for (int i = 0; i < 1800; ++i) {
        unicodeDescription += "\xe2\x98\x85";
    }
    unicodeDescription += " UNICODE JOURNAL END";
    active->setDescription(unicodeDescription);
    player->setCompletedQuests({});
    panel->showActive(gui);
    panel->refreshFromQuestsChanged();
    key.key.key = SDLK_HOME;
    gui->event(&key);
    auto containsCompleteStars = [](const std::string &text) {
        for (std::size_t i = 0; i < text.size(); ++i) {
            if (static_cast<unsigned char>(text[i]) >= 0x80) {
                if (text.compare(i, 3, "\xe2\x98\x85") != 0) {
                    return false;
                }
                i += 2;
            }
        }
        return true;
    };
    key.key.key = SDLK_PAGEDOWN;
    for (int page = 0; page < 100; ++page) {
        expect_true(containsCompleteStars(panel->getViewportText(gui)),
                    "journal texture chunks must never split UTF-8 codepoints");
        if (panel->getScrollOffset() == panel->getScrollMaximum()) {
            break;
        }
        gui->event(&key);
    }
    key.key.key = SDLK_END;
    gui->event(&key);
    expect_true(panel->getViewportText(gui).find("UNICODE JOURNAL END") != std::string::npos,
                "a single long Unicode paragraph must remain readable to its end");

    player->setCompletedQuests({});
    player->setQuests({});
    drain_event_loop();
    expect_true(panel->getViewportText(gui).find("No active quests.") != std::string::npos,
                "a shortened journal should clamp the viewport back to its remaining text");
    expect_true(panel->getScrollMaximum() == 0 && panel->getScrollOffset() == 0,
                "clearing quests must not leave an empty scrolled viewport");
}

void test_populated_list_releases_owning_view_and_ignores_expired_callbacks() {
    auto harness = create_drag_list_harness();
    type_registration::registerGuiAnimationTypes();
    for (const auto &[name, builder] : *CTypes::builders()) {
        harness.game->getObjectHandler()->registerType(name, builder);
    }
    harness.panel->sourceItem->setAnimation("images/item");
    harness.source->refresh();
    expect_true(!harness.source->getChildren().empty(), "lifetime fixture should populate actual list proxy children");
    std::shared_ptr<CAnimation> retainedAnimation;
    for (auto graphic : harness.source->getProxiedObjects(harness.gui, 0, 0)) {
        auto animation = vstd::cast<CAnimation>(graphic);
        if (animation && animation->getObject() == harness.panel->sourceItem) {
            retainedAnimation = animation;
        }
    }
    expect_true(retainedAnimation != nullptr, "lifetime fixture should retain an actual item callback");
    std::weak_ptr<CListView> weakList = harness.source;
    harness.panel->close();
    harness.source.reset();
    harness.target.reset();
    harness.panel.reset();
    expect_true(weakList.expired(), "item callbacks must not retain a closed populated list view");
    if (retainedAnimation) {
        expect_true(retainedAnimation->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_DOWN, SDL_BUTTON_LEFT, 0, 0),
                    "a retained item callback should safely consume input after its owner expires");
    }
    expect_true(!harness.gui->hasDragSession(), "an expired item callback must not start a drag");
}

void test_quest_panel_resubscribes_when_quest_source_changes() {
    SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");

    auto gui = std::make_shared<CGui>();
    auto game = create_gui_game(gui);
    auto first_player = std::make_shared<CPlayer>();
    auto second_player = std::make_shared<CPlayer>();
    auto panel = std::make_shared<QuestTextCountingPanel>();
    panel->setLayout(fixed_layout(0, 0, 200, 100));
    panel->setResolvedQuestSource(first_player);
    gui->pushChild(panel);

    auto first_quest = std::make_shared<CQuest>();
    first_quest->setName("firstQuest");
    first_quest->setDescription("Chart the first road");
    first_player->setQuests({first_quest});

    expect_true(panel->getText(gui).find("Chart the first road") != std::string::npos,
                "quest panel should render the first player's quest log");
    expect_true(panel->build_count == 1, "the first player's journal should build once");

    auto second_quest = std::make_shared<CQuest>();
    second_quest->setName("secondQuest");
    second_quest->setDescription("Chart the second road");
    second_player->setQuests({second_quest});
    panel->setResolvedQuestSource(second_player);

    const auto swapped = panel->getText(gui);
    expect_true(swapped.find("Chart the second road") != std::string::npos &&
                    swapped.find("Chart the first road") == std::string::npos,
                "quest panel should rebuild from the new player after the quest source changes");
    expect_true(panel->build_count == 2, "swapping the quest source should rebuild the journal once");

    first_quest->setDescription("Chart the forgotten road");
    first_player->setQuests({first_quest});
    drain_event_loop();
    panel->getText(gui);
    expect_true(panel->build_count == 2,
                "quest changes on the disconnected previous player must not rebuild the journal");

    auto second_completed = std::make_shared<CQuest>();
    second_completed->setName("secondCompletedQuest");
    second_completed->setDescription("Seal the second gate");
    second_player->setCompletedQuests({second_completed});
    drain_event_loop();
    panel->showCompleted(gui);
    expect_true(panel->getText(gui).find("[Completed] Seal the second gate") != std::string::npos,
                "quest panel should follow completed-quest changes on the new player");
    expect_true(panel->build_count == 3, "the new player's quest changes should drive rebuilds");
}

void test_quest_panel_rebuilds_when_quest_state_properties_change() {
    // Quest objective/reward/hint text is derived by map scripts from quest-state
    // properties (QuestStateStore.set_state writes "quest_state_*" on the map) and
    // from map object/turn state — the quest set membership never changes in those
    // transitions. The journal cache must invalidate through the map's propertyChanged
    // / turnPassed / objectChanged channels, not only through quest membership.
    SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");

    auto gui = std::make_shared<CGui>();
    auto game = create_gui_game(gui);
    auto player = std::make_shared<CPlayer>();
    auto quest_state = std::make_shared<CGameObject>();
    auto panel = std::make_shared<QuestTextCountingPanel>();
    panel->setLayout(fixed_layout(0, 0, 200, 100));
    panel->setResolvedQuestSource(player);
    panel->setResolvedQuestStateSource(quest_state);
    gui->pushChild(panel);

    auto quest = std::make_shared<CQuest>();
    quest->setName("victorQuest");
    quest->setDescription("Find Victor's missing daughter.");
    quest->setObjective("Find Victor's missing daughter.");
    player->setQuests({quest});
    drain_event_loop();

    const auto initial = panel->getText(gui);
    expect_true(initial.find("Objective: Find Victor's missing daughter.") != std::string::npos,
                "quest panel should render the initial state-derived objective");
    expect_true(panel->build_count == 1, "the first read should build the journal once");

    panel->getText(gui);
    drain_event_loop();
    panel->getText(gui);
    expect_true(panel->build_count == 1, "the journal must stay cached while quest state is unchanged");

    // Quest-state transition: the same quest object stays active (no membership
    // change), only a state property on the quest-state source flips and the script
    // would now derive different objective text.
    quest->setObjective("Defeat the cultists in the courtyard.");
    quest_state->setStringProperty("quest_state_victor", "encounter_active");
    drain_event_loop();
    const auto transitioned = panel->getText(gui);
    expect_true(transitioned.find("Objective: Defeat the cultists in the courtyard.") != std::string::npos &&
                    transitioned.find("Objective: Find Victor's missing daughter.") == std::string::npos,
                "a quest-state property change must refresh state-derived journal text");
    expect_true(panel->build_count == 2, "a quest-state property change should trigger exactly one rebuild");

    // Turn-driven quest text (typed no-argument map signal).
    quest->setHint("The cultists began their rite; hurry.");
    quest_state->signal("turnPassed");
    drain_event_loop();
    expect_true(panel->getText(gui).find("Hint: The cultists began their rite; hurry.") != std::string::npos,
                "a passed turn must refresh turn-derived journal text");
    expect_true(panel->build_count == 3, "turnPassed should trigger exactly one rebuild");

    // Object-driven quest text (typed map signal carrying coordinates).
    quest->setObjective("Seal every siege gate (1/4 sealed).");
    quest_state->signal("objectChanged", Coords(1, 2, 0));
    drain_event_loop();
    expect_true(panel->getText(gui).find("Objective: Seal every siege gate (1/4 sealed).") != std::string::npos,
                "a map object change must refresh object-derived journal text");
    expect_true(panel->build_count == 4, "objectChanged should trigger exactly one rebuild");
}

std::shared_ptr<CStats> player_stats() {
    auto stats = std::make_shared<CStats>();
    stats->setMainStat("stamina");
    stats->setStamina(10);
    return stats;
}

// Refresh-count coverage for every list view migrated to the reactive mechanism:
// inventory, equipped, and effects lists subscribe exactly as res/config/panels.json
// wires them (refreshEvent inventoryChanged/equippedChanged/effectsChanged with the
// refreshObject script resolving to the player creature, injected directly here like
// the other subscription tests) and real model mutations must drive exactly one
// coalesced rebuild per affected view — never a rebuild of an unaffected view, never
// a rebuild from an idle rendered frame.
void test_reactive_list_views_refresh_counts_match_model_changes_exactly() {
    SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");

    auto gui = std::make_shared<CGui>();
    auto game = create_gui_game(gui);
    for (const auto &[name, builder] : *CTypes::builders()) {
        game->getObjectHandler()->registerType(name, builder);
    }
    // equipItem validates slots through the game's slot configuration, so register the
    // same single-weapon-slot setup the drag-drop harness uses.
    game->getObjectHandler()->registerConfig("slotConfiguration", CJsonUtil::from_string(R"({
            "class": "CSlotConfig",
            "properties": {
                "configuration": {
                    "0": {"class": "CSlot", "properties": {"slotName": "RightHand", "types": ["CWeapon"]}}
                }
            }
        })",
                                                                                         "slotConfiguration"));

    auto player = std::make_shared<CPlayer>();
    player->setGame(game);
    player->setBaseStats(player_stats());
    player->setHp(player->getHpMax());
    game->getMap()->setPlayer(player);

    auto inventory_list = std::make_shared<RefreshCountingListView>();
    auto equipped_list = std::make_shared<RefreshCountingListView>();
    auto effects_list = std::make_shared<RefreshCountingListView>();
    auto attach_counting_list = [&gui, &player](const std::shared_ptr<RefreshCountingListView> &list,
                                                const std::string &refreshEvent) {
        gui->pushChild(list);
        list->setResolvedRefreshTarget(player);
        list->setRefreshEvent(refreshEvent);
        list->refresh();
    };
    attach_counting_list(inventory_list, "inventoryChanged");
    attach_counting_list(equipped_list, "equippedChanged");
    attach_counting_list(effects_list, "effectsChanged");

    auto make_weapon = [&game](const std::string &name) {
        auto weapon = std::make_shared<CWeapon>();
        weapon->setGame(game);
        weapon->setName(name);
        weapon->setTypeId(name + "Type");
        // Stat composition folds equipped item bonuses without a null guard, so every
        // equippable test item carries an (empty) bonus block like configured items do.
        weapon->setBonus(std::make_shared<CStats>());
        return weapon;
    };

    const int inventory_base = inventory_list->refresh_count;
    const int equipped_base = equipped_list->refresh_count;
    const int effects_base = effects_list->refresh_count;

    // One model change rebuilds only the affected view, exactly once, and only after
    // the queued refresh work is flushed by the event loop.
    auto sword = make_weapon("refreshCountSword");
    player->addItem(sword);
    expect_true(inventory_list->refresh_count == inventory_base,
                "an inventory change must queue the list rebuild instead of rebuilding synchronously");
    drain_event_loop();
    expect_true(inventory_list->refresh_count == inventory_base + 1,
                "one inventory change should rebuild the inventory list exactly once");
    expect_true(equipped_list->refresh_count == equipped_base && effects_list->refresh_count == effects_base,
                "an inventory change must not rebuild the equipped or effects lists");

    // Equipping moves the item between the two lists: each affected view rebuilds
    // exactly once (equippedChanged plus the removeItem-driven inventoryChanged).
    player->equipItem("0", sword);
    drain_event_loop();
    expect_true(equipped_list->refresh_count == equipped_base + 1,
                "equipping an item should rebuild the equipped list exactly once");
    expect_true(inventory_list->refresh_count == inventory_base + 2,
                "equipping an item leaves the inventory, rebuilding the inventory list exactly once");
    expect_true(effects_list->refresh_count == effects_base, "equipment changes must not rebuild the effects list");

    auto effect = std::make_shared<CEffect>();
    effect->setGame(game);
    effect->setName("refreshCountEffect");
    effect->setTypeId("refreshCountEffectType");
    player->addEffect(effect);
    drain_event_loop();
    expect_true(effects_list->refresh_count == effects_base + 1,
                "adding an effect should rebuild the effects list exactly once");
    expect_true(inventory_list->refresh_count == inventory_base + 2 &&
                    equipped_list->refresh_count == equipped_base + 1,
                "effect changes must not rebuild the inventory or equipped lists");

    // N rapid model changes in one event-loop turn coalesce into exactly one rebuild.
    auto axe = make_weapon("refreshCountAxe");
    auto dagger = make_weapon("refreshCountDagger");
    player->addItem(axe);
    player->addItem(dagger);
    player->removeItem(dagger);
    drain_event_loop();
    expect_true(inventory_list->refresh_count == inventory_base + 3,
                "three inventory changes in one event-loop turn must coalesce into exactly one rebuild");

    // Unrelated model changes rebuild nothing (no over-refresh). The names must be
    // dynamic-only properties: a name owned by a typed V_META property (e.g. "gold" on
    // CCreature) would route setProperty through the typed reflective setter, which
    // needs object-type any-cast registrations this GUI suite does not perform.
    player->setNumericProperty("threat", 42);
    player->setStringProperty("warCry", "warden");
    drain_event_loop();
    expect_true(inventory_list->refresh_count == inventory_base + 3 &&
                    equipped_list->refresh_count == equipped_base + 1 &&
                    effects_list->refresh_count == effects_base + 1,
                "unrelated player property changes must not rebuild any reactive list view");

    // Idle frames render from the cached proxy children: zero rebuilds per frame.
    for (int frame = 0; frame < 3; ++frame) {
        gui->render(0);
    }
    drain_event_loop();
    expect_true(inventory_list->refresh_count == inventory_base + 3 &&
                    equipped_list->refresh_count == equipped_base + 1 &&
                    effects_list->refresh_count == effects_base + 1,
                "rendering idle frames must not rebuild any reactive list view");

    player->setEquipped({{"0", dagger}});
    player->setItems({});
    drain_event_loop();
    expect_true(equipped_list->refresh_count == equipped_base + 2 && player->getItemAtSlot("0") == dagger,
                "replacing equipment must refresh the subscribed slot list once");
    expect_true(inventory_list->refresh_count == inventory_base + 4 && player->getItems().empty(),
                "clearing a populated inventory must refresh the subscribed list even with no additions");

    player->setEquipped({});
    player->setItems({sword, axe});
    drain_event_loop();
    expect_true(equipped_list->refresh_count == equipped_base + 3 &&
                    inventory_list->refresh_count == inventory_base + 5,
                "clearing equipment and repopulating inventory must coalesce into one refresh per view");
    player->setEquipped({});
    player->setItems({nullptr});
    drain_event_loop();
    expect_true(equipped_list->refresh_count == equipped_base + 3 &&
                    inventory_list->refresh_count == inventory_base + 6,
                "a null-only replacement clears the inventory without invalidating unchanged equipment");
    player->setItems({});
    drain_event_loop();
    expect_true(inventory_list->refresh_count == inventory_base + 6 && effects_list->refresh_count == effects_base + 1,
                "empty-to-empty replacement and unrelated views must not queue redundant refreshes");
}

// Refresh-count coverage for the migrated quest panel: rapid invalidations across
// every subscribed channel (quest membership on the player plus the map's quest-state
// property / turnPassed / objectChanged channels) coalesce into exactly one rebuild,
// each map-channel invalidation on its own counts exactly one rebuild, and reads
// without a pending invalidation always serve the cache (the render path is a read).
void test_quest_panel_refresh_count_coalesces_rapid_invalidations() {
    SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");

    auto gui = std::make_shared<CGui>();
    auto game = create_gui_game(gui);
    auto player = std::make_shared<CPlayer>();
    auto quest_state = std::make_shared<CGameObject>();
    auto panel = std::make_shared<QuestTextCountingPanel>();
    panel->setLayout(fixed_layout(0, 0, 200, 100));
    panel->setResolvedQuestSource(player);
    panel->setResolvedQuestStateSource(quest_state);
    gui->pushChild(panel);

    auto quest = std::make_shared<CQuest>();
    quest->setName("countedQuest");
    quest->setDescription("Recover the ledger of debts");
    quest->setObjective("Search the counting house.");
    player->setQuests({quest});
    drain_event_loop();

    expect_true(panel->getText(gui).find("[Active] Recover the ledger of debts") != std::string::npos,
                "quest panel should render the active quest before counting rebuilds");
    expect_true(panel->build_count == 1, "the first quest journal read should count exactly one rebuild");

    // Rapid invalidations across every subscribed channel in one event-loop turn.
    auto completed = std::make_shared<CQuest>();
    completed->setName("countedCompletedQuest");
    completed->setDescription("Bar the western gate");
    quest->setObjective("Confront the ledger keeper.");
    player->setQuests({quest});
    player->setCompletedQuests({completed});
    quest_state->setStringProperty("quest_state_ledger", "keeper_revealed");
    quest_state->signal("turnPassed");
    quest_state->signal("objectChanged", Coords(3, 4, 0));
    expect_true(panel->build_count == 1, "invalidations must mark the cache stale without rebuilding synchronously");
    drain_event_loop();
    expect_true(panel->build_count == 1, "invalidations alone must not rebuild the journal before the next read");

    const auto rebuilt = panel->getText(gui);
    expect_true(rebuilt.find("[Completed] Bar the western gate") == std::string::npos &&
                    rebuilt.find("Objective: Confront the ledger keeper.") != std::string::npos,
                "the coalesced rebuild should reflect the active tab's changes from the rapid turn");
    expect_true(panel->build_count == 2,
                "five invalidation signals in one event-loop turn must coalesce into exactly one rebuild");

    panel->getText(gui);
    drain_event_loop();
    panel->getText(gui);
    expect_true(panel->build_count == 2, "reads after the coalesced rebuild must serve the cache with zero rebuilds");

    // Each map-channel invalidation counts exactly one rebuild across repeated reads.
    quest_state->setStringProperty("quest_state_ledger", "keeper_defeated");
    drain_event_loop();
    panel->getText(gui);
    panel->getText(gui);
    expect_true(panel->build_count == 3, "a quest-state property change must count exactly one rebuild");

    quest_state->signal("turnPassed");
    drain_event_loop();
    panel->getText(gui);
    panel->getText(gui);
    expect_true(panel->build_count == 4, "turnPassed must count exactly one rebuild");

    quest_state->signal("objectChanged", Coords(5, 6, 0));
    drain_event_loop();
    panel->getText(gui);
    panel->getText(gui);
    expect_true(panel->build_count == 5, "objectChanged must count exactly one rebuild");

    // Unrelated changes on the unsubscribed channels count zero rebuilds.
    player->setNumericProperty("threat", 3);
    drain_event_loop();
    panel->getText(gui);
    expect_true(panel->build_count == 5, "unrelated player property changes must not count a quest journal rebuild");
}

struct MinimapHarness {
    std::shared_ptr<CGame> game;
    std::shared_ptr<CMap> map;
    std::shared_ptr<CGui> gui;
    std::shared_ptr<CPlayer> player;
};

MinimapHarness make_minimap_harness() {
    SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");

    MinimapHarness harness;
    harness.game = std::make_shared<CGame>();
    harness.map = std::make_shared<CMap>();
    harness.gui = std::make_shared<CGui>();
    harness.player = std::make_shared<CPlayer>();

    harness.game->setMap(harness.map);
    harness.game->setGui(harness.gui);
    harness.map->setGame(harness.game);
    harness.gui->setGame(harness.game);

    harness.player->setGame(harness.game);
    harness.player->setBaseStats(player_stats());
    harness.player->setHp(harness.player->getHpMax());
    harness.map->setPlayer(harness.player);
    return harness;
}

// Renders the minimap once and asserts the call returns (the pre-fix bug could iterate/scale over
// attacker-extreme or overflow-prone level extents). Returns elapsed milliseconds for liveness checks.
double render_minimap_once(const MinimapHarness &harness) {
    auto minimap = std::make_shared<CMinimapGraphicsObject>();
    auto rect = CUtil::rect(0, 0, 128, 128);
    const auto start = std::chrono::steady_clock::now();
    minimap->renderObject(harness.gui, rect, 0);
    const auto end = std::chrono::steady_clock::now();
    return std::chrono::duration<double, std::milli>(end - start).count();
}

// Liveness budget: a bounded/fail-closed minimap render must complete near-instantly. The unbounded
// path would iterate billions of cells, so a generous wall-clock cap reliably catches a regression
// without flaking on slow CI.
constexpr double MINIMAP_RENDER_BUDGET_MS = 2000.0;

void test_minimap_bounds_extreme_metadata_fails_closed() {
    auto harness = make_minimap_harness();
    // Attacker-extreme xBound/yBound metadata (post-loader clamp these would already be smaller, but the
    // minimap must defend independently of the loader).
    harness.map->setXBounds({{0, std::numeric_limits<int>::max()}});
    harness.map->setYBounds({{0, std::numeric_limits<int>::max()}});

    const double elapsed = render_minimap_once(harness);
    expect_true(elapsed < MINIMAP_RENDER_BUDGET_MS,
                "minimap should fail closed on extreme metadata bounds instead of iterating to INT_MAX");
}

void test_minimap_bounds_overflow_prone_extents_fail_closed() {
    auto harness = make_minimap_harness();
    // maxX = INT_MAX combined with a negative-spanning min would overflow int extent arithmetic.
    harness.map->setEntryX(-1000);
    harness.map->setEntryY(-1000);
    harness.player->moveTo(-1000, -1000, 0);
    harness.map->setXBounds({{0, std::numeric_limits<int>::max()}});
    harness.map->setYBounds({{0, std::numeric_limits<int>::max()}});

    const double elapsed = render_minimap_once(harness);
    expect_true(elapsed < MINIMAP_RENDER_BUDGET_MS,
                "minimap should fail closed on overflow-prone level extents without signed-overflow UB");
}

void test_minimap_bounds_sparse_coordinates_fail_closed() {
    auto harness = make_minimap_harness();
    // No metadata bounds -> bounds are derived from sparse coordinates. A single far-flung tile must not
    // expand iteration/scaling over the enormous empty span between the player and that tile.
    harness.map->setXBounds({});
    harness.map->setYBounds({});
    harness.map->addTile(std::make_shared<CTile>(), 50'000'000, 50'000'000, 0);

    const double elapsed = render_minimap_once(harness);
    expect_true(elapsed < MINIMAP_RENDER_BUDGET_MS,
                "minimap should fail closed on sparse far-flung coordinates instead of iterating empty space");
}

void test_minimap_bounds_negative_sparse_coordinates_render() {
    auto harness = make_minimap_harness();
    harness.map->setXBounds({});
    harness.map->setYBounds({});
    // A compact cluster including negative coordinates must still render (regression: clamping must not
    // reject legitimately small negative-origin levels).
    harness.map->addTile(std::make_shared<CTile>(), -5, -5, 0);
    harness.map->addTile(std::make_shared<CTile>(), -3, -2, 0);

    const double elapsed = render_minimap_once(harness);
    expect_true(elapsed < MINIMAP_RENDER_BUDGET_MS,
                "minimap should render a small negative-origin level without failing closed");
}

void test_minimap_bounds_normal_map_renders() {
    auto harness = make_minimap_harness();
    harness.map->setXBounds({{0, 32}});
    harness.map->setYBounds({{0, 32}});
    harness.map->setDefaultTiles({{0, "GrassTile"}});
    harness.map->addTile(std::make_shared<CTile>(), 4, 4, 0);
    harness.map->addTile(std::make_shared<CTile>(), 10, 12, 0);
    auto creature = std::make_shared<CCreature>();
    harness.map->addObject(creature, Coords(6, 6, 0));

    const double elapsed = render_minimap_once(harness);
    expect_true(elapsed < MINIMAP_RENDER_BUDGET_MS, "minimap should render a normal bounded map (regression)");
}

void testMinimapFreshTraversalPreservesTerrainUpdates() {
    auto harness = make_minimap_harness();
    auto map = harness.map;
    map->setXBounds({{0, 3}, {1, 3}});
    map->setYBounds({{0, 3}, {1, 3}});
    map->setDefaultTiles({{0, "GroundTile"}, {1, "GroundTile"}});
    auto tile = std::make_shared<CTile>();
    tile->setTileType("grass");
    map->addTile(tile, 2, 2, 0);
    auto upstairs = std::make_shared<CTile>();
    upstairs->setTileType("water");
    map->addTile(upstairs, 2, 2, 1);
    auto minimap = std::make_shared<CMinimapGraphicsObject>();
    const auto rect = CUtil::rect(0, 0, 128, 128);
    auto render_pixel = [&] {
        minimap->renderObject(harness.gui, rect, 0);
        Uint32 pixel = 0;
        const SDL_Rect sample{80, 80, 1, 1};
        expect_true(
            readTestPixels(harness.gui->getRenderer(), &sample, SDL_PIXELFORMAT_ARGB8888, &pixel, sizeof(pixel)),
            "fresh minimap regression must read an actual terrain pixel from the isolated renderer");
        return pixel & 0x00ffffffu;
    };
    expect_true(render_pixel() == 0x002d6f37u, "native minimap must initially draw the registered grass tile");
    const auto initial_builds = minimap->getTerrainTextureBuildCount();
    upstairs->setTileType("road");
    expect_true(render_pixel() == 0x002d6f37u && minimap->getTerrainTextureBuildCount() == initial_builds,
                "terrain edits on another elevation must preserve the current level's cached terrain");
    upstairs->setTileType("water");
    tile->setTileType("water");
    expect_true(render_pixel() == 0x001d5694u, "direct native tileType changes must appear on the next minimap frame");
    tile->setTileType("cityStreet");
    expect_true(render_pixel() == 0x00a38a61u, "city paving must stand out from masonry on the minimap");
    tile->setTileType("cityWall");
    expect_true(render_pixel() == 0x0033383eu, "a placed city wall must replace paving in the cached terrain");
    tile->setTileType("unrecognizedTerrain");
    expect_true(render_pixel() == 0x003e3f3au, "unknown tile types must retain the fallback color");
    tile->setTileType("");
    tile->setTypeId("RoadTile");
    expect_true(render_pixel() == 0x00766748u,
                "empty tileType must continue to use the current native typeId fallback");
    const auto stable_builds = minimap->getTerrainTextureBuildCount();
    tile->setCanStep(false);
    tile->setAnimation("images/tiles/water");
    expect_true(render_pixel() == 0x00766748u && minimap->getTerrainTextureBuildCount() == stable_builds,
                "walkability and animation changes must preserve the existing type-based minimap color contract");
    map->removeTile(2, 2, 0);
    expect_true(render_pixel() == 0x00564830u, "removed native tiles must reveal the current authored default terrain");
    auto replacement = std::make_shared<CTile>();
    replacement->setTileType("grass");
    map->addTile(replacement, 2, 2, 0);
    expect_true(render_pixel() == 0x002d6f37u, "actual replacement tiles must appear without a stale cached signature");
    map->moveTile(replacement, 3, 2, 0);
    expect_true(render_pixel() == 0x00564830u, "moving a registered native tile must clear its previous minimap cell");
    map->setDefaultTiles({{0, "cityWallTile"}, {1, "GroundTile"}});
    expect_true(render_pixel() == 0x0033383eu, "the city's default wall must match placed masonry");
    map->setDefaultTiles({{0, "cityStreetTile"}, {1, "GroundTile"}});
    expect_true(render_pixel() == 0x00a38a61u, "city paving must keep its color when resolved by resource id");
    map->setDefaultTiles({{0, "WaterTile"}, {1, "GroundTile"}});
    expect_true(render_pixel() == 0x001d5694u, "changed authored default terrain must refresh uncovered cells");
    harness.player->setPosZ(1);
    expect_true(harness.player->getCoords().z == 1 && render_pixel() == 0x001d5694u,
                "the minimap must freshly read the actual player level and only draw that level's tile");
    upstairs->setTileType("grass");
    expect_true(render_pixel() == 0x002d6f37u,
                "in-place upstairs changes must refresh after an actual level transition");
    map->setXBounds({});
    map->setYBounds({});
    expect_true(render_pixel() != 0 && minimap->getTerrainTextureBuildCount() > stable_builds,
                "removing metadata bounds must retain the existing native derived-bounds render path");
    harness.game->getContext()->shutdown();
}

void testMinimapTerrainRevisionTracksNormalizedTileMutations() {
    auto harness = make_minimap_harness();
    auto map = harness.map;
    map->setXBounds({{0, 9}, {1, 9}});
    map->setYBounds({{0, 5}, {1, 5}});
    map->setWrapX({{0, 1}, {1, 1}});
    auto make_tile = [] {
        auto tile = std::make_shared<CTile>();
        tile->setPosx(11);
        tile->setPosy(2);
        tile->setTileType("grass");
        return tile;
    };
    auto tile = make_tile();
    map->setTiles({tile});
    auto minimap = std::make_shared<CMinimapGraphicsObject>();
    const auto rect = CUtil::rect(0, 0, 128, 128);
    auto render = [&] { minimap->renderObject(harness.gui, rect, 0); };
    render();
    const auto original_revision = map->getTerrainRevision(0);
    const auto original_builds = minimap->getTerrainTextureBuildCount();
    tile->setPosx(1);
    render();
    expect_true(tile->getPosx() == 1 && map->getTerrainRevision(0) > original_revision &&
                    minimap->getTerrainTextureBuildCount() == original_builds + 1,
                "canonicalizing raw tile coordinates within one normalized cell must refresh the terrain");

    tile = make_tile();
    map->setTiles({tile});
    map->setXBounds({{0, 7}, {1, 7}});
    expect_true(!map->hasRegisteredTile(tile.get()) && map->getTiles().contains(tile),
                "the normalization fixture must retain a tile under neither its raw nor current normalized key");
    render();
    auto expect_refresh = [&](auto mutation, const char *message) {
        const auto revision = map->getTerrainRevision(0);
        const auto builds = minimap->getTerrainTextureBuildCount();
        mutation();
        render();
        expect_true(map->getTerrainRevision(0) > revision && minimap->getTerrainTextureBuildCount() == builds + 1,
                    message);
    };
    expect_refresh([&] { tile->setTileType("water"); },
                   "a retained tile's type mutation must refresh after normalization changes");
    expect_refresh(
        [&] {
            tile->setTileType("");
            tile->setTypeId("RoadTile");
        },
        "a retained tile's typeId fallback must refresh after normalization changes");
    expect_refresh([&] { tile->setPosx(12); }, "a retained tile's direct x mutation must refresh its old raster");
    expect_refresh([&] { tile->setPosy(3); }, "a retained tile's direct y mutation must refresh its old raster");
    const auto other_level = map->getTerrainRevision(1);
    expect_refresh([&] { tile->setPosz(1); }, "a retained tile's level mutation must clear its previous terrain");
    expect_true(map->getTerrainRevision(1) > other_level,
                "a retained tile's direct level mutation must also invalidate its destination elevation");

    const auto unchanged = map->getTerrainRevision(1);
    tile->setPosx(12);
    tile->setPosy(3);
    tile->setPosz(1);
    tile->setTileType("");
    tile->setTypeId("RoadTile");
    expect_true(map->getTerrainRevision(1) == unchanged,
                "unchanged native tile setters must preserve terrain revisions");
    map->setTiles({});
    const auto detached_revision = map->getTerrainRevision(1);
    tile->setGame(harness.game);
    tile->setTileType("water");
    tile->setPosx(4);
    tile->setTypeId("GroundTile");
    expect_true(map->getTerrainRevision(1) == detached_revision,
                "detached tiles must not invalidate the active map through their fallback game association");
    harness.game->getContext()->shutdown();
}

void testSharedMinimapTilesInvalidateEveryRetainingMap() {
    auto first = make_minimap_harness();
    auto second = make_minimap_harness();
    for (const auto &map : {first.map, second.map}) {
        map->setXBounds({{0, 3}, {1, 3}});
        map->setYBounds({{0, 3}, {1, 3}});
        map->setDefaultTiles({{0, "GroundTile"}, {1, "GroundTile"}});
    }
    auto tile = std::make_shared<CTile>();
    tile->setTileType("grass");
    expect_true(first.map->addTile(tile, 2, 2, 0) && second.map->addTile(tile, 2, 2, 0),
                "shared terrain fixture must retain the same tile in both map registries");
    expect_true(tile->getMap() == second.map && first.map->getTiles().contains(tile),
                "tile adoption must preserve the original registry while changing the current owner");
    auto firstView = std::make_shared<CMinimapGraphicsObject>();
    auto secondView = std::make_shared<CMinimapGraphicsObject>();
    const auto rect = CUtil::rect(0, 0, 128, 128);
    auto readPixel = [&](MinimapHarness &harness, const std::shared_ptr<CMinimapGraphicsObject> &view, int x = 80) {
        view->renderObject(harness.gui, rect, 0);
        Uint32 pixel = 0;
        const SDL_Rect sample{x, 80, 1, 1};
        expect_true(
            readTestPixels(harness.gui->getRenderer(), &sample, SDL_PIXELFORMAT_ARGB8888, &pixel, sizeof(pixel)),
            "shared terrain regression must read actual isolated-renderer pixels");
        return pixel & 0x00ffffffu;
    };
    expect_true(readPixel(first, firstView) == 0x002d6f37u && readPixel(second, secondView) == 0x002d6f37u,
                "both minimaps must initially display the shared grass tile");
    const auto firstBuilds = firstView->getTerrainTextureBuildCount();
    const auto secondBuilds = secondView->getTerrainTextureBuildCount();
    tile->setTileType("water");
    expect_true(readPixel(first, firstView) == 0x001d5694u && readPixel(second, secondView) == 0x001d5694u &&
                    firstView->getTerrainTextureBuildCount() == firstBuilds + 1 &&
                    secondView->getTerrainTextureBuildCount() == secondBuilds + 1,
                "an adopted tile's appearance change must refresh every retaining map exactly once");
    tile->setTileType("");
    tile->setTypeId("RoadTile");
    expect_true(readPixel(first, firstView) == 0x00766748u && readPixel(second, secondView) == 0x00766748u,
                "empty-type fallback changes must reach both terrain observers");
    tile->setPosx(3);
    expect_true(readPixel(first, firstView) == 0x00564830u && readPixel(second, secondView) == 0x00564830u &&
                    readPixel(first, firstView, 112) == 0x00766748u &&
                    readPixel(second, secondView, 112) == 0x00766748u,
                "moving through the current owner must clear and redraw the tile in every retaining map");
    const auto firstUpper = first.map->getTerrainRevision(1);
    const auto secondUpper = second.map->getTerrainRevision(1);
    tile->setPosz(1);
    expect_true(readPixel(first, firstView, 112) == 0x00564830u && readPixel(second, secondView, 112) == 0x00564830u &&
                    first.map->getTerrainRevision(1) > firstUpper && second.map->getTerrainRevision(1) > secondUpper,
                "a shared tile's elevation change must invalidate both its old and new visible levels");
    first.player->setPosZ(1);
    second.player->setPosZ(1);
    expect_true(readPixel(first, firstView, 112) == 0x00766748u && readPixel(second, secondView, 112) == 0x00766748u,
                "both minimaps must show the shared tile at its actual elevation despite retained old keys");
    const auto beforeRemoval = first.map->getTerrainRevision(1);
    first.map->removeTile(2, 2, 0);
    expect_true(first.map->getTerrainRevision(1) > beforeRemoval && readPixel(first, firstView, 112) == 0x00564830u,
                "removing an old registry key must invalidate the tile's current visible elevation");
    const auto removedBuilds = firstView->getTerrainTextureBuildCount();
    tile->setTileType("water");
    expect_true(readPixel(first, firstView, 112) == 0x00564830u &&
                    firstView->getTerrainTextureBuildCount() == removedBuilds &&
                    readPixel(second, secondView, 112) == 0x001d5694u,
                "removed observers must stop rebuilding while the remaining owner still receives appearance changes");
    first.game->getContext()->shutdown();
    second.game->getContext()->shutdown();
}

void testTerrainObserversTrackDuplicateKeysAndWeakMaps() {
    auto map = std::make_shared<CMap>();
    auto tile = std::make_shared<CTile>();
    expect_true(map->addTile(tile, 1, 1, 0) && map->addTile(tile, 2, 2, 0),
                "duplicate-key terrain fixture must retain the same pointer at two stored coordinates");
    const auto beforeDuplicateChange = map->getTerrainRevision(0);
    tile->setTileType("grass");
    expect_true(map->getTerrainRevision(0) == beforeDuplicateChange + 1,
                "multiple registry keys must still notify a retaining map only once per appearance change");
    map->removeTile(2, 2, 0);
    const auto retainedRevision = map->getTerrainRevision(0);
    tile->setTileType("water");
    expect_true(map->getTiles().contains(tile) && map->getTerrainRevision(0) == retainedRevision + 1,
                "removing one duplicate key must preserve terrain observation for the remaining key");
    map->removeTile(1, 1, 0);
    const auto removedRevision = map->getTerrainRevision(0);
    tile->setTileType("grass");
    tile->setPosz(1);
    expect_true(map->getTerrainRevision(0) == removedRevision && map->getTerrainRevision(1) == 1,
                "removing the last key must release observation for later appearance and position mutations");

    auto first = std::make_shared<CMap>();
    auto second = std::make_shared<CMap>();
    auto third = std::make_shared<CMap>();
    first->addTile(tile, 1, 1, 0);
    second->addTile(tile, 1, 1, 0);
    third->addTile(tile, 1, 1, 0);
    const std::weak_ptr<CMap> firstLifetime = first;
    const std::weak_ptr<CMap> thirdLifetime = third;
    first.reset();
    third.reset();
    expect_true(firstLifetime.expired() && thirdLifetime.expired(),
                "primary and additional terrain observers must not keep maps alive");
    const auto survivingRevision = second->getTerrainRevision(0);
    tile->setTileType("water");
    expect_true(second->getTerrainRevision(0) == survivingRevision + 1,
                "expired observers must be discarded without losing or duplicating the remaining map");
    const std::weak_ptr<CMap> secondLifetime = second;
    second.reset();
    expect_true(secondLifetime.expired(), "the last observed map must also expire while its tile remains alive");
    tile->setTileType("");
    tile->setTypeId("RoadTile");
    auto replacement = std::make_shared<CMap>();
    replacement->addTile(tile, 3, 3, 0);
    const auto replacementRevision = replacement->getTerrainRevision(0);
    tile->setTypeId("WaterTile");
    expect_true(replacement->getTerrainRevision(0) == replacementRevision + 1,
                "a surviving tile must accept a fresh observer after all previous maps expire");
}

void testTerrainObserversDoNotAcquireNavigationLocks() {
    auto first = std::make_shared<CMap>();
    auto second = std::make_shared<CMap>();
    auto tile = std::make_shared<CTile>();
    first->addTile(tile, 1, 1, 0);
    second->addTile(tile, 1, 1, 0);
    const auto firstRevision = first->getTerrainRevision(0);
    const auto secondRevision = second->getTerrainRevision(0);
    std::future<void> mutation;
    bool completedWhileLocked = false;
    {
        std::scoped_lock lock(first->getNavigationMutex(), second->getNavigationMutex());
        mutation = std::async(std::launch::async, [tile] { tile->setTileType("water"); });
        completedWhileLocked = mutation.wait_for(std::chrono::seconds(5)) == std::future_status::ready;
    }
    mutation.get();
    expect_true(completedWhileLocked && first->getTerrainRevision(0) == firstRevision + 1 &&
                    second->getTerrainRevision(0) == secondRevision + 1,
                "shared terrain notifications must complete without acquiring any retaining map's navigation lock");
}

void testTerrainObserversTrackFinalBulkMembership() {
    auto map = std::make_shared<CMap>();
    map->setXBounds({{0, 3}});
    map->setWrapX({{0, 1}});
    auto lower = std::make_shared<CTile>();
    auto upper = std::make_shared<CTile>();
    lower->setPosx(1);
    upper->setPosx(5);
    const std::set<std::shared_ptr<CTile>> ordered{lower, upper};
    map->setTiles(ordered);
    auto retained = *map->getTiles().begin();
    auto displaced = retained == lower ? upper : lower;
    expect_true(map->getTiles().size() == 1, "bulk replacement must collapse the fixture's normalized-key collision");
    const auto beforeDisplacedChange = map->getTerrainRevision(0);
    displaced->setTileType("water");
    expect_true(map->getTerrainRevision(0) == beforeDisplacedChange,
                "a tile displaced while building a replacement registry must never subscribe to its terrain");
    retained->setTileType("water");
    expect_true(map->getTerrainRevision(0) == beforeDisplacedChange + 1,
                "the final stored tile must receive exactly one observer registration");
    map->setTiles({});
    const auto clearedRevision = map->getTerrainRevision(0);
    retained->setTileType("grass");
    expect_true(map->getTerrainRevision(0) == clearedRevision,
                "bulk clearing must unsubscribe the previously retained tile");
    const std::vector<std::shared_ptr<CTile>> installation{lower, upper};
    expect_true(map->installTiles(installation) == 1, "bulk installation must retain only its first collision winner");
    retained = *map->getTiles().begin();
    displaced = retained == lower ? upper : lower;
    const auto installedRevision = map->getTerrainRevision(0);
    displaced->setTileType("lava");
    expect_true(map->getTerrainRevision(0) == installedRevision,
                "rejected installation entries must not receive terrain observers");
    retained->setTileType("lava");
    expect_true(map->getTerrainRevision(0) == installedRevision + 1,
                "successful bulk installation must subscribe its final tile exactly once");
}

void testSharedMinimapMarkersUseFreshElevationAndDerivedBounds() {
    for (const bool derivedBounds : {false, true}) {
        auto first = make_minimap_harness();
        auto second = make_minimap_harness();
        for (const auto &map : {first.map, second.map}) {
            map->setDefaultTiles({{0, "GroundTile"}});
            if (!derivedBounds) {
                map->setXBounds({{0, 3}});
                map->setYBounds({{0, 3}});
            } else {
                expect_true(map->addTile(std::make_shared<CTile>(), 3, 3, 0),
                            "derived marker fixture must retain an actual terrain extent");
            }
        }
        auto marker = std::make_shared<CMapObject>();
        marker->setName("sharedMinimapMarker");
        marker->setPosX(2);
        marker->setPosY(2);
        marker->setPosZ(1);
        marker->setCanStep(true);
        first.map->addObject(marker);
        second.map->addObject(marker);
        expect_true(first.map->getObjectByName(marker->getName()) == marker &&
                        second.map->getObjectByName(marker->getName()) == marker,
                    "the same actual marker must be retained in both native map registries");
        expect_true(marker->getMap() == second.map && first.map->getObjectByName(marker->getName()) == marker &&
                        second.map->getObjectByName(marker->getName()) == marker,
                    "the marker fixture must keep A's registry entry while B is its current owner");
        auto firstView = std::make_shared<CMinimapGraphicsObject>();
        auto secondView = std::make_shared<CMinimapGraphicsObject>();
        const auto rect = CUtil::rect(0, 0, 128, 128);
        auto markerPixels = [&](MinimapHarness &harness, const std::shared_ptr<CMinimapGraphicsObject> &view) {
            view->renderObject(harness.gui, rect, 0);
            std::vector<Uint32> pixels(128 * 128);
            expect_true(readTestPixels(harness.gui->getRenderer(), rect.get(), SDL_PIXELFORMAT_ARGB8888, pixels.data(),
                                       128 * sizeof(Uint32)),
                        "shared marker regression must read actual isolated-renderer pixels");
            std::size_t count = 0;
            int minX = 128;
            for (std::size_t index = 0; index < pixels.size(); ++index) {
                if ((pixels[index] & 0x00ffffffu) == 0x00ffaa00u) {
                    ++count;
                    minX = std::min(minX, static_cast<int>(index % 128));
                }
            }
            return std::pair(count, minX);
        };
        expect_true(markerPixels(first, firstView).first == 0 && markerPixels(second, secondView).first == 0,
                    "both warmed minimaps must initially exclude the shared marker on another elevation");
        const auto firstRevision = first.map->getNavigationRevision();
        const auto secondRevision = second.map->getNavigationRevision();
        const auto firstSnapshots = firstView->getObjectSnapshotBuildCount();
        const auto firstTerrain = firstView->getTerrainTextureBuildCount();
        marker->setPosZ(0);
        expect_true(first.map->getNavigationRevision() == firstRevision &&
                        second.map->getNavigationRevision() > secondRevision,
                    "the counterexample must mutate only B's revision while A still retains the actual marker");
        expect_true(markerPixels(first, firstView).first > 0 && markerPixels(second, secondView).first > 0,
                    "both minimaps must show a shared marker entering their displayed elevation");
        expect_true(firstView->getObjectSnapshotBuildCount() == firstSnapshots &&
                        firstView->getTerrainTextureBuildCount() == firstTerrain,
                    "fresh elevation filtering must neither rebuild A's registry snapshot nor unchanged terrain");
        if (derivedBounds) {
            marker->setPosX(6);
            const auto expanded = markerPixels(first, firstView);
            expect_true(expanded.first > 0 && expanded.second > 110 &&
                            firstView->getTerrainTextureBuildCount() == firstTerrain + 1,
                        "shared coordinate changes must expand derived bounds and display the actual moved marker");
            marker->setPosX(2);
            const auto contracted = markerPixels(first, firstView);
            expect_true(contracted.first > 0 && contracted.second == 78 &&
                            firstView->getTerrainTextureBuildCount() == firstTerrain + 2,
                        "returning a shared marker must contract derived bounds without stale coordinate extents");
        }
        marker->setPosZ(1);
        expect_true(markerPixels(first, firstView).first == 0 && markerPixels(second, secondView).first == 0,
                    "both minimaps must freshly exclude a shared marker leaving their displayed elevation");
        expect_true(firstView->getObjectSnapshotBuildCount() == firstSnapshots &&
                        first.map->getNavigationRevision() == firstRevision,
                    "cross-owner position changes must not require an invented invalidation of A");
        first.map->removeObject(marker);
        expect_true(!first.map->getObjectByName(marker->getName()), "the old marker must leave A's real registry");
        auto replacement = std::make_shared<CMapObject>();
        replacement->setName(marker->getName());
        replacement->setPosX(2);
        replacement->setPosY(2);
        replacement->setCanStep(true);
        first.map->addObject(replacement);
        expect_true(first.map->getObjectByName(replacement->getName()) == replacement &&
                        markerPixels(first, firstView).first > 0,
                    "a same-name replacement must enter the snapshot by actual registry identity");
        const std::weak_ptr<CMapObject> oldLifetime = marker;
        const std::weak_ptr<CMapObject> replacementLifetime = replacement;
        second.map->removeObject(marker);
        first.map->removeObject(replacement);
        expect_true(!second.map->getObjectByName(marker->getName()) &&
                        !first.map->getObjectByName(replacement->getName()),
                    "both objects must leave their actual owning registries");
        marker.reset();
        replacement.reset();
        expect_true(oldLifetime.expired() && replacementLifetime.expired(),
                    "neither minimap may retain a removed original or same-name replacement actor");
        expect_true(markerPixels(first, firstView).first == 0 && markerPixels(second, secondView).first == 0,
                    "removed shared and replacement markers must disappear from both actual renders");
        first.game->getContext()->shutdown();
        second.game->getContext()->shutdown();
    }
}

void testMinimapMarkerSnapshotTracksMembershipAndElevation() {
    auto harness = make_minimap_harness();
    auto map = harness.map;
    map->setXBounds({{0, 3}, {1, 3}});
    map->setYBounds({{0, 3}, {1, 3}});
    auto minimap = std::make_shared<CMinimapGraphicsObject>();
    const auto rect = CUtil::rect(0, 0, 128, 128);
    auto render = [&] { minimap->renderObject(harness.gui, rect, 0); };
    render();
    const auto initial_snapshots = minimap->getObjectSnapshotBuildCount();
    const auto initial_terrain = minimap->getTerrainTextureBuildCount();
    auto marker = std::make_shared<CMapObject>();
    marker->setName("minimapMarkerRevision");
    marker->setPosX(2);
    marker->setPosY(2);
    map->addObject(marker);
    render();
    expect_true(minimap->getObjectSnapshotBuildCount() == initial_snapshots + 1 &&
                    minimap->getTerrainTextureBuildCount() == initial_terrain,
                "adding a marker must refresh membership while retaining unchanged terrain");
    marker->setPosZ(1);
    render();
    expect_true(minimap->getObjectSnapshotBuildCount() == initial_snapshots + 2,
                "moving a marker to another elevation must invalidate the current level's membership");
    marker->setPosZ(0);
    render();
    expect_true(minimap->getObjectSnapshotBuildCount() == initial_snapshots + 3,
                "returning a marker to the current elevation must rebuild its registry snapshot");
    const std::weak_ptr<CMapObject> removed = marker;
    map->setObjects({harness.player});
    marker.reset();
    drain_event_loop();
    expect_true(removed.expired(), "a cached minimap marker must not retain a removed map object");
    render();
    const auto removed_snapshots = minimap->getObjectSnapshotBuildCount();
    render();
    expect_true(removed_snapshots == initial_snapshots + 4 &&
                    minimap->getObjectSnapshotBuildCount() == removed_snapshots,
                "marker removal must rebuild once and preserve the next unchanged snapshot");
    harness.game->getContext()->shutdown();
}

void testCollapsedMinimapPreservesOrderedRasterWinner() {
    auto harness = make_minimap_harness();
    auto map = harness.map;
    map->setXBounds({{0, 223}});
    map->setYBounds({{0, 191}});
    map->setDefaultTiles({{0, "GroundTile"}});
    auto grass = std::make_shared<CTile>();
    auto water = std::make_shared<CTile>();
    grass->setTileType("grass");
    water->setTileType("water");
    map->addTile(grass, 100, 100, 0);
    map->addTile(water, 101, 100, 0);
    auto visitor_last = [&] {
        std::shared_ptr<CTile> last;
        map->forTiles([&](std::shared_ptr<CTile> tile) { last = std::move(tile); });
        return last;
    };
    auto snapshot = map->getTiles();
    auto ordered_last = *snapshot.rbegin();
    if (visitor_last() == ordered_last) {
        map->removeTile(100, 100, 0);
        map->removeTile(101, 100, 0);
        map->addTile(water, 100, 100, 0);
        map->addTile(grass, 101, 100, 0);
    }
    const auto unordered_last = visitor_last();
    expect_true(unordered_last != ordered_last,
                "collapsed collision fixture must distinguish native visitor order from the ordered snapshot");
    auto minimap = std::make_shared<CMinimapGraphicsObject>();
    minimap->renderObject(harness.gui, CUtil::rect(0, 0, 128, 128), 0);
    Uint32 pixel = 0;
    const SDL_Rect shared_pixel{57, 66, 1, 1};
    expect_true(
        readTestPixels(harness.gui->getRenderer(), &shared_pixel, SDL_PIXELFORMAT_ARGB8888, &pixel, sizeof(pixel)),
        "collapsed native terrain overlap must support actual isolated-renderer pixel readback");
    const Uint32 expected = ordered_last == grass ? 0x002d6f37u : 0x001d5694u;
    const Uint32 unordered = unordered_last == grass ? 0x002d6f37u : 0x001d5694u;
    expect_true((pixel & 0x00ffffffu) == expected && (pixel & 0x00ffffffu) != unordered,
                "collapsed overlapping cells must retain the original owning-set raster order and last-cell color");
    const auto builds = minimap->getTerrainTextureBuildCount();
    minimap->renderObject(harness.gui, CUtil::rect(0, 0, 128, 128), 0);
    expect_true(minimap->getTerrainTextureBuildCount() == builds,
                "preserving the original collapsed raster must still reuse an unchanged warmed texture");
    harness.game->getContext()->shutdown();
}

void testMinimapReplacementIdentityRefreshesCollapsedRaster() {
    auto harness = make_minimap_harness();
    auto map = harness.map;
    map->setXBounds({{0, 223}});
    map->setYBounds({{0, 191}});
    map->setDefaultTiles({{0, "GroundTile"}});
    std::set<std::shared_ptr<CTile>> pointer_order{std::make_shared<CTile>(), std::make_shared<CTile>(),
                                                   std::make_shared<CTile>()};
    auto ordered = pointer_order.begin();
    auto old_grass = *ordered++;
    auto water = *ordered++;
    auto new_grass = *ordered;
    const std::less<std::shared_ptr<CTile>> less;
    expect_true(pointer_order.size() == 3 && less(old_grass, water) && less(water, new_grass),
                "replacement fixture retains three distinct tiles in the original raster's total pointer order");
    old_grass->setTileType("grass");
    new_grass->setTileType("grass");
    water->setTileType("water");
    expect_true(map->addTile(old_grass, 100, 100, 0) && map->addTile(water, 101, 100, 0),
                "replacement fixture must install the original two overlapping native terrain cells");
    auto traversal = [&] {
        std::vector<std::pair<Coords, std::string>> result;
        map->forTiles(
            [&](std::shared_ptr<CTile> tile) { result.emplace_back(tile->getCoords(), tile->getTileType()); });
        return result;
    };
    const auto original_traversal = traversal();
    expect_true(*map->getTiles().rbegin() == water,
                "the initial ordered raster must paint water after the lower-address grass instance");
    auto minimap = std::make_shared<CMinimapGraphicsObject>();
    const auto rect = CUtil::rect(0, 0, 128, 128);
    auto render_pixel = [&] {
        minimap->renderObject(harness.gui, rect, 0);
        Uint32 pixel = 0;
        const SDL_Rect shared_pixel{57, 66, 1, 1};
        expect_true(
            readTestPixels(harness.gui->getRenderer(), &shared_pixel, SDL_PIXELFORMAT_ARGB8888, &pixel, sizeof(pixel)),
            "replacement collision regression must read its actual isolated renderer pixel");
        return pixel & 0x00ffffffu;
    };
    expect_true(render_pixel() == 0x001d5694u, "the initial collapsed water winner must be visibly blue");
    const auto warm_builds = minimap->getTerrainTextureBuildCount();
    expect_true(render_pixel() == 0x001d5694u && minimap->getTerrainTextureBuildCount() == warm_builds,
                "the original unchanged collapsed terrain must reuse its warmed texture");
    map->removeTile(100, 100, 0);
    map->removeTile(101, 100, 0);
    expect_true(map->addTile(new_grass, 100, 100, 0) && map->addTile(water, 101, 100, 0),
                "replacement fixture must reinstall the same coordinate keys in the same insertion order");
    expect_true(traversal() == original_traversal,
                "same-type replacement must preserve the complete fresh coordinate and type traversal sequence");
    expect_true(*map->getTiles().rbegin() == new_grass,
                "the replacement grass instance must now paint last under the original ordered raster");
    const auto refreshed_pixel = render_pixel();
    expect_true(refreshed_pixel == 0x002d6f37u,
                "same-type tile replacement must refresh the collapsed raster's changed pointer-order winner");
    expect_true(minimap->getTerrainTextureBuildCount() == warm_builds + 1,
                "same-type instance replacement must rebuild the warmed terrain texture exactlyonce");
    const auto replacement_builds = minimap->getTerrainTextureBuildCount();
    expect_true(render_pixel() == refreshed_pixel && minimap->getTerrainTextureBuildCount() == replacement_builds,
                "repeating the unchanged replacement frame must retain its color and reuse the fresh texture");
    harness.game->getContext()->shutdown();
}

void testRetainedMinimapTextureDoesNotOutliveItsRenderer() {
    auto harness = make_minimap_harness();
    harness.map->setXBounds({{0, 3}});
    harness.map->setYBounds({{0, 3}});
    auto minimap = std::make_shared<CMinimapGraphicsObject>();
    harness.gui->addChild(minimap);
    minimap->renderObject(harness.gui, CUtil::rect(0, 0, 128, 128), 0);
    expect_true(harness.gui->getRenderContext().getStats().successfulCopies == 1,
                "retained minimap regression must populate a real renderer texture");

    harness.gui->removeChild(minimap);
    const std::weak_ptr<CGui> owner = harness.gui;
    harness.game->getContext()->shutdown();
    harness.gui.reset();
    expect_true(owner.expired(), "retaining the minimap must not retain its GUI or renderer");

    // SDL destroys renderer-owned textures here; a later widget release must not destroy them again.
    SDL_ClearError();
    minimap.reset();
    expect_true(std::string(SDL_GetError()).empty(),
                "releasing a detached minimap after its renderer must not touch an invalid SDL texture");
}

void testMinimapTextureReparentsAcrossLiveAndExpiredGuiOwners() {
    for (const bool expire_first : {false, true}) {
        auto first = make_minimap_harness();
        auto second = make_minimap_harness();
        first.map->setXBounds({{0, 3}});
        first.map->setYBounds({{0, 3}});
        second.map->setXBounds({{0, 3}});
        second.map->setYBounds({{0, 3}});
        auto minimap = std::make_shared<CMinimapGraphicsObject>();
        first.gui->addChild(minimap);
        const auto rect = CUtil::rect(0, 0, 128, 128);
        minimap->renderObject(first.gui, rect, 0);
        expect_true(first.gui->getRenderContext().getStats().successfulCopies == 1,
                    "reparent regression must populate the original renderer texture");
        first.gui->removeChild(minimap);
        const std::weak_ptr<CGui> original_owner = first.gui;
        if (expire_first) {
            first.game->getContext()->shutdown();
            first.gui.reset();
            expect_true(original_owner.expired(), "the original GUI must expire before its retained texture");
        }

        second.gui->addChild(minimap);
        SDL_ClearError();
        minimap->renderObject(second.gui, rect, 0);
        minimap->renderObject(second.gui, rect, 0);
        expect_true(minimap->getTerrainTextureBuildCount() == 2,
                    "changing GUI owners must rebuild once even when terrain and dimensions match");
        expect_true(second.gui->getRenderContext().getStats().successfulCopies == 2,
                    "a reparented minimap must render and reuse its new owner's texture");
        expect_true(std::string(SDL_GetError()).empty(),
                    "replacing a texture from a live or expired owner must not produce SDL errors");
        second.gui->removeChild(minimap);
        minimap.reset();
        expect_true(std::string(SDL_GetError()).empty(),
                    "releasing the texture while its new GUI is alive must remain valid");
    }
}

void testRetainedPopulatedTextureCachesFailClosedAfterGuiExpiry() {
    SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");
    auto gui = std::make_shared<CGui>();
    auto cache = std::make_shared<CTextureCache>(gui);
    auto manager = std::make_shared<CTextManager>(gui);
    auto retained_manager = std::make_shared<CTextManager>(gui);
    expect_true(cache->getTexture("images/panel") != nullptr,
                "retained image-cache regression must populate a real texture");
    expect_true(cache->getTileTexture("images/tiles/grass", SDL_Rect{0, 0, 32, 32}) != nullptr &&
                    cache->getTileTextureEntryCountForTesting() == 1,
                "retained tile-cache regression must populate a scaled terrain texture");
    expect_true(manager->getTextureSize("cached before GUI expiry").first > 0,
                "retained text-cache regression must populate a real texture");
    expect_true(retained_manager->getTextureSize("destroyed after GUI expiry").first > 0,
                "retained manager destruction regression must populate a real texture");
    const std::weak_ptr<CGui> owner = gui;
    gui.reset();
    expect_true(owner.expired(), "retaining populated caches must not retain their GUI or renderer");

    SDL_ClearError();
    expect_true(cache->getTexture("images/panel") == nullptr,
                "an expired image cache must not return a previously cached renderer texture");
    expect_true(cache->getTileTexture("images/tiles/grass", SDL_Rect{0, 0, 32, 32}) == nullptr &&
                    cache->getTileTextureEntryCountForTesting() == 0,
                "an expired tile cache must clear its renderer-owned variants and eligibility entries");
    expect_true(manager->getTextureSize("cached before GUI expiry") == std::make_pair(0, 0),
                "an expired text cache must not query a previously cached renderer texture");
    cache.reset();
    manager.reset();
    retained_manager.reset();
    expect_true(std::string(SDL_GetError()).empty(),
                "clearing or destroying retained populated caches must not touch freed SDL textures");
}

void testRetainedGuiReleasesSdlOwnersAtShutdownBeforeLateTextureAndWorkerCleanup() {
    auto harness = make_minimap_harness();
    harness.map->setXBounds({{0, 3}});
    harness.map->setYBounds({{0, 3}});
    auto minimap = std::make_shared<CMinimapGraphicsObject>();
    harness.gui->addChild(minimap);
    minimap->renderObject(harness.gui, CUtil::rect(0, 0, 128, 128), 0);
    auto cache = harness.gui->getTextureCache();
    auto manager = harness.gui->getTextManager();
    auto retainedManager = std::make_shared<CTextManager>(harness.gui);
    expect_true(cache->getTexture("images/panel") != nullptr &&
                    manager->getTextureSize("cached before retained GUI shutdown").first > 0 &&
                    retainedManager->getTextureSize("released after retained GUI shutdown").first > 0,
                "the retained GUI regression must populate real image, text, and widget textures");
    auto texture = fn::sdl::GuiTexturePtr(
        SDL_CreateTexture(harness.gui->getRenderer(), SDL_PIXELFORMAT_RGBA8888, SDL_TEXTUREACCESS_STATIC, 2, 2),
        fn::sdl::GuiTextureDeleter{harness.gui});
    expect_true(texture != nullptr, "a directly retained texture must belong to the GUI renderer");
    auto window = SDL_GetRenderWindow(harness.gui->getRenderer());
    expect_true(window != nullptr, "the retained GUI must initially own a real isolated SDL window");
    const auto windowId = window ? SDL_GetWindowID(window) : 0;

    harness.game->getContext()->shutdown();
    expect_true(harness.gui->getRenderer() == nullptr && harness.gui->getRenderContext().getRenderer() == nullptr,
                "session shutdown must release its renderer and clear borrowed rendering state on main");
    expect_true(windowId != 0 && SDL_GetWindowFromID(windowId) == nullptr,
                "session shutdown must destroy its SDL window while a GUI wrapper is still retained");

    SDL_ClearError();
    expect_true(cache->getTexture("images/panel") == nullptr,
                "a retained image cache must not return freed textures after its live GUI shuts down");
    expect_true(manager->getTextureSize("cached before retained GUI shutdown") == std::make_pair(0, 0),
                "a retained text cache must not query freed textures after its live GUI shuts down");
    texture.reset();
    minimap.reset();
    cache.reset();
    manager.reset();
    retainedManager.reset();
    expect_true(std::string(SDL_GetError()).empty(),
                "late texture, widget, and cache cleanup must not destroy renderer-freed SDL textures again");

    const std::weak_ptr<CGui> owner = harness.gui;
    {
        pybind11::gil_scoped_release release;
        std::thread lastHolder([gui = std::move(harness.gui)]() mutable { gui.reset(); });
        lastHolder.join();
    }
    expect_true(owner.expired(), "the final worker-held GUI wrapper must release after main-thread SDL teardown");
}

// Builds a GUI where a map-layer recorder and an overlapping minimap overlay share the same parent. The
// minimap is pushed last so it has the higher priority and is visited first by CGameGraphicsObject::event(),
// exactly like the live layer ordering. Synthetic SDL events dispatched through gui->event() then let us
// count whether the underlying map layer was reached.
struct MinimapClickHarness {
    std::shared_ptr<CGui> gui;
    std::shared_ptr<MouseEventRecorder> map;
    std::shared_ptr<CMinimapGraphicsObject> minimap;
};

MinimapClickHarness make_minimap_click_harness() {
    SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");

    MinimapClickHarness harness;
    harness.gui = std::make_shared<CGui>();

    harness.map = std::make_shared<MouseEventRecorder>();
    harness.map->setLayout(fixed_layout(0, 0, 200, 200));
    harness.gui->pushChild(harness.map); // lower priority -> underlying layer

    harness.minimap = std::make_shared<CMinimapGraphicsObject>();
    harness.minimap->setLayout(fixed_layout(10, 10, 50, 50));
    harness.gui->pushChild(harness.minimap); // higher priority -> overlay on top
    return harness;
}

void test_minimap_consumes_inside_pointer_events_and_preserves_outside_and_wheel() {
    // 1. A left button press strictly inside the minimap rectangle must be consumed by the overlay and must
    //    NOT reach the underlying map layer.
    {
        auto harness = make_minimap_click_harness();
        SDL_Event down{};
        down.type = SDL_EVENT_MOUSE_BUTTON_DOWN;
        down.button.button = SDL_BUTTON_LEFT;
        down.button.x = 30;
        down.button.y = 30;
        expect_true(harness.gui->event(&down), "left click inside the minimap should be handled by the overlay");
        expect_true(harness.map->button_count == 0,
                    "left click inside the minimap should not reach the underlying map layer");
    }

    // 2. A right button press inside the minimap must be consumed the same way.
    {
        auto harness = make_minimap_click_harness();
        SDL_Event down{};
        down.type = SDL_EVENT_MOUSE_BUTTON_DOWN;
        down.button.button = SDL_BUTTON_RIGHT;
        down.button.x = 30;
        down.button.y = 30;
        expect_true(harness.gui->event(&down), "right click inside the minimap should be handled by the overlay");
        expect_true(harness.map->button_count == 0,
                    "right click inside the minimap should not reach the underlying map layer");
    }

    // 3. Mouse motion inside the minimap must be consumed so hovering/dragging does not interact with the world.
    {
        auto harness = make_minimap_click_harness();
        SDL_Event motion{};
        motion.type = SDL_EVENT_MOUSE_MOTION;
        motion.motion.x = 30;
        motion.motion.y = 30;
        motion.motion.xrel = 2;
        motion.motion.yrel = 2;
        expect_true(harness.gui->event(&motion), "motion inside the minimap should be handled by the overlay");
        expect_true(harness.map->motion_count == 0,
                    "motion inside the minimap should not reach the underlying map layer");
    }

    // 4. A click one pixel outside the minimap rectangle must still fall through to the map. CUtil::isIn uses
    //    inclusive bounds, so the minimap rect (10,10,50,50) covers x/y in [10,60]; x = 61 is the first column
    //    outside it.
    {
        auto harness = make_minimap_click_harness();
        SDL_Event down{};
        down.type = SDL_EVENT_MOUSE_BUTTON_DOWN;
        down.button.button = SDL_BUTTON_LEFT;
        down.button.x = 61;
        down.button.y = 30;
        expect_true(harness.gui->event(&down), "click outside the minimap should be handled by the map layer");
        expect_true(harness.map->button_count == 1,
                    "click one pixel outside the minimap should still reach the underlying map layer");
    }

    // 5. Wheel decision is explicit: the minimap deliberately does NOT override mouseWheelEvent, so a wheel
    //    event over the minimap falls through to the map (map zoom keeps working under the cursor).
    {
        auto harness = make_minimap_click_harness();
        SDL_Event wheel{};
        wheel.type = SDL_EVENT_MOUSE_WHEEL;
        wheel.wheel.x = 0;
        wheel.wheel.integer_x = 0;
        wheel.wheel.y = 1;
        wheel.wheel.integer_y = 1;
        wheel.wheel.mouse_x = 30;
        wheel.wheel.mouse_y = 30;
        expect_true(harness.gui->event(&wheel), "wheel over the minimap should be handled by the map layer");
        expect_true(harness.map->wheel_count == 1,
                    "wheel over the minimap should fall through to the underlying map layer (no wheel override)");
    }

    // 6. A hidden minimap must consume nothing: a visible script that fails to resolve makes isVisible() false,
    //    so event() short-circuits before any minimap hook and the click reaches the map.
    {
        auto harness = make_minimap_click_harness();
        harness.minimap->setVisible(std::make_shared<CScript>());
        SDL_Event down{};
        down.type = SDL_EVENT_MOUSE_BUTTON_DOWN;
        down.button.button = SDL_BUTTON_LEFT;
        down.button.x = 30;
        down.button.y = 30;
        expect_true(harness.gui->event(&down), "click under a hidden minimap should be handled by the map layer");
        expect_true(harness.map->button_count == 1, "a hidden minimap should consume nothing");
    }

    // 7. A modal panel still takes precedence: a higher-priority modal recorder pushed above the minimap
    //    receives even out-of-its-bounds clicks before the minimap, so the minimap does not override modal
    //    dispatch.
    {
        auto harness = make_minimap_click_harness();
        auto modalPanel = std::make_shared<MouseEventRecorder>();
        modalPanel->setLayout(fixed_layout(120, 120, 40, 40));
        modalPanel->setModal(true);
        harness.gui->pushChild(modalPanel); // highest priority

        SDL_Event down{};
        down.type = SDL_EVENT_MOUSE_BUTTON_DOWN;
        down.button.button = SDL_BUTTON_LEFT;
        down.button.x = 30; // inside the minimap rect, outside the modal panel rect
        down.button.y = 30;
        expect_true(harness.gui->event(&down), "modal panel should consume the click");
        expect_true(modalPanel->button_count == 1, "a modal panel should take precedence over the minimap overlay");
        expect_true(harness.minimap->mouseEvent(nullptr, SDL_EVENT_MOUSE_BUTTON_DOWN, SDL_BUTTON_LEFT, 0, 0),
                    "minimap mouseEvent should still report handled for in-bounds dispatch");
        expect_true(harness.map->button_count == 0,
                    "a modal panel should also stop the click before the underlying map layer");
    }
}

void register_inventory_slots(const std::shared_ptr<CGame> &game) {
    for (const auto &[name, builder] : *CTypes::builders()) {
        game->getObjectHandler()->registerType(name, builder);
    }
    game->getObjectHandler()->registerConfig("slotConfiguration", CJsonUtil::from_string(R"({
        "class": "CSlotConfig", "properties": {"configuration": {
            "0": {"class": "CSlot", "properties": {"slotName": "RightHand", "types": ["CWeapon"]}}
        }}})",
                                                                                         "slotConfiguration"));
}

void test_inventory_repeated_select_inspects_without_using_item() {
    SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");

    auto game = std::make_shared<CGame>();
    auto map = std::make_shared<CMap>();
    auto gui = std::make_shared<CGui>();
    auto player = std::make_shared<CPlayer>();
    auto potion = std::make_shared<CPotion>();
    auto same_type_potion = std::make_shared<CPotion>();
    auto panel = std::make_shared<CGameInventoryPanel>();

    register_inventory_slots(game);
    game->setMap(map);
    game->setGui(gui);
    map->setGame(game);
    gui->setGame(game);

    player->setGame(game);
    player->setBaseStats(player_stats());
    player->setHp(player->getHpMax());
    map->setPlayer(player);

    potion->setGame(game);
    potion->setName("coveredFullHealthPotion");
    potion->setTypeId("coveredFullHealthPotionType");
    potion->addTag(CTag::Heal);
    same_type_potion->setTypeId(potion->getTypeId());
    player->addItem(potion);

    const auto inventory_size = player->getItems().size();
    panel->inventoryCallback(gui, 0, potion);
    expect_true(panel->inventorySelect(gui, 0, potion), "first inventory click should select a usable item");
    expect_true(!panel->inventorySelect(gui, 0, same_type_potion),
                "inventory selection should not select a different item instance with the same configured id");

    panel->inventoryCallback(gui, 0, potion);
    expect_true(player->getItems().size() == inventory_size, "repeated item selection must not consume the item");
    expect_true(panel->inventorySelect(gui, 0, potion), "repeated inspection should retain the selected item");
    panel->useSelected(gui);
    expect_true(player->getItems().size() == inventory_size, "explicit use must preserve the full-health potion guard");
    game->getContext()->shutdown();
}

struct InventoryRightClickHarness {
    std::shared_ptr<CGame> game;
    std::shared_ptr<CMap> map;
    std::shared_ptr<CGui> gui;
    std::shared_ptr<CPlayer> player;
    std::shared_ptr<CGameInventoryPanel> panel;

    InventoryRightClickHarness() = default;
    InventoryRightClickHarness(InventoryRightClickHarness &&) = default;
    ~InventoryRightClickHarness() {
        if (game) {
            game->getContext()->shutdown();
        }
    }
};

InventoryRightClickHarness make_inventory_right_click_harness() {
    SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");

    InventoryRightClickHarness harness;
    harness.game = std::make_shared<CGame>();
    harness.map = std::make_shared<CMap>();
    harness.gui = std::make_shared<CGui>();
    harness.player = std::make_shared<CPlayer>();
    harness.panel = std::make_shared<CGameInventoryPanel>();

    register_inventory_slots(harness.game);
    harness.game->setMap(harness.map);
    harness.game->setGui(harness.gui);
    harness.map->setGame(harness.game);
    harness.gui->setGame(harness.game);

    harness.player->setGame(harness.game);
    harness.player->setBaseStats(player_stats());
    harness.player->setHp(harness.player->getHpMax());
    harness.map->setPlayer(harness.player);
    return harness;
}

void test_native_scroll_use_opens_message_without_pumping_or_changing_inventory_or_turn() {
    auto harness = make_inventory_right_click_harness();
    type_registration::registerGuiPanelTypes();
    harness.game->getObjectHandler()->registerType(CGameTextPanel::static_meta()->name(),
                                                   []() { return std::make_shared<CGameTextPanel>(); });
    harness.game->getObjectHandler()->registerConfig("textPanel",
                                                     std::make_shared<json>(json{{"class", "CGameTextPanel"}}));
    auto scroll = std::make_shared<CScroll>();
    scroll->setGame(harness.game);
    scroll->setName("reusableScroll");
    scroll->setTypeId("reusableScrollType");
    scroll->setText("A message from a reusable scroll.");
    harness.player->addItem(scroll);
    const auto inventorySize = harness.player->getItems().size();
    const auto turn = harness.map->getTurn();
    auto loop = vstd::event_loop<>::instance();
    const auto conditions = loop->getConditionalTaskCount();
    bool unrelatedWorkRan = false;
    loop->invoke([&unrelatedWorkRan] { unrelatedWorkRan = true; });
    auto use = harness.game->getContext()->spawnTask(harness.player->useItemAsync(scroll));
    expect_true(!unrelatedWorkRan, "native scroll use must return without pumping unrelated queued work");
    expect_true(pumpGuiUntil([&] { return use.finished() && harness.gui->findChild("CGameTextPanel"); }),
                "the outer loop must complete scroll use while its separately owned message remains open");
    if (use.finished()) {
        use.get();
    }
    expect_true(!scroll->isDisposable() && harness.player->getItems().size() == inventorySize &&
                    harness.player->hasInInventory(scroll),
                "reading the reusable native scroll must preserve its inventory identity and count");
    expect_true(harness.map->getTurn() == turn, "reading a native scroll must preserve the map turn");
    std::weak_ptr<CGameTextPanel> messageLifetime;
    for (const auto &child : harness.gui->getChildren()) {
        if (auto text = vstd::cast<CGameTextPanel>(child)) {
            expect_true(text->getText() == scroll->getText(), "the modal must display the scroll's authored text");
            messageLifetime = text;
        }
    }
    expect_true(!messageLifetime.expired(), "the scroll message must remain attached after native item use finishes");
    if (auto message = messageLifetime.lock()) {
        message->close();
    }
    pumpGuiUntil([&] { return messageLifetime.expired() && loop->getConditionalTaskCount() == conditions; });
    expect_true(unrelatedWorkRan && messageLifetime.expired(),
                "the outer loop must close the message and release its completed coroutine frame");
    expect_true(loop->getConditionalTaskCount() == conditions,
                "the completed scroll modal must remove its pending condition wait");
    expect_true(harness.player->getItems().size() == inventorySize && harness.player->hasInInventory(scroll) &&
                    harness.map->getTurn() == turn,
                "closing the queued message must preserve the scroll inventory and turn behavior");
}

class AsyncUseProbeItem : public CItem {
  public:
    int uses = 0;

    void onUse(std::shared_ptr<CGameEvent>) override { ++uses; }

    bool isDisposable() override { return true; }
};

void testNativeItemClicksAwaitHooksAndReleaseCancelledUseGuards() {
    auto harness = make_inventory_right_click_harness();
    harness.game->getObjectHandler()->registerType(CGameTextPanel::static_meta()->name(),
                                                   [] { return std::make_shared<CGameTextPanel>(); });
    harness.game->getObjectHandler()->registerConfig("textPanel",
                                                     std::make_shared<json>(json{{"class", "CGameTextPanel"}}));
    auto item = std::make_shared<AsyncUseProbeItem>();
    item->setGame(harness.game);
    item->setName("unitAsyncUseItem");
    item->setTypeId("unitAsyncUseItem");
    harness.player->addItem(item);
    std::weak_ptr<CGuiHandler> weakHandler = harness.game->getGuiHandler();
    auto trigger = std::make_shared<CCustomTrigger>(item->getName(), "onUse", [weakHandler](auto, auto) {
        return weakHandler.lock()->showMessageAsync("An item-use receipt.");
    });
    trigger->setName("unitAsyncItemReceipt");
    harness.map->getEventHandler()->registerTrigger(trigger);
    auto loop = vstd::event_loop<>::instance();
    const auto conditions = loop->getConditionalTaskCount();
    const auto turn = harness.map->getTurn();
    bool queued = false;
    loop->invoke([&queued] { queued = true; });
    auto legacyDismissal = loop->connectFrameCallback([gui = harness.gui](int) {
        for (const auto &child : gui->getChildren()) {
            if (auto text = vstd::cast<CGameTextPanel>(child)) {
                text->close();
            }
        }
    });
    const auto textPanels = [&] {
        std::vector<std::shared_ptr<CGameTextPanel>> panels;
        for (const auto &child : harness.gui->getChildren()) {
            if (auto text = vstd::cast<CGameTextPanel>(child)) {
                panels.push_back(text);
            }
        }
        return panels;
    };
    harness.panel->inventoryCallback(harness.gui, 0, item);
    harness.panel->useSelected(harness.gui);
    harness.panel->useSelected(harness.gui);
    expect_true(!queued, "native inventory use must return without pumping unrelated queued work");
    expect_true(pumpGuiUntil([&] { return !textPanels().empty(); }) && item->uses == 1 && textPanels().size() == 1 &&
                    !harness.player->hasInInventory(item),
                "native inventory use must consume its committed item before suspending at the receipt");
    for (const auto &panel : textPanels()) {
        panel->close();
    }
    pumpGuiUntil([&] { return !harness.player->hasInInventory(item) && textPanels().empty(); });
    loop->runUntilIdle();
    expect_true(queued && !harness.player->hasInInventory(item) && textPanels().empty(),
                "closing an item receipt must dispose the exact item once");

    harness.player->addItem(item);
    harness.panel->inventoryCallback(harness.gui, 0, item);
    auto pending = harness.game->getContext()->spawnTask(harness.player->useItemAsync(item));
    expect_true(pumpGuiUntil([&] { return !textPanels().empty() || pending.finished(); }) && item->uses == 2 &&
                    !pending.finished() && textPanels().size() == 1,
                "a subsequent item use must enter a fresh asynchronous hook");
    pending.requestStop();
    pumpGuiUntil([&] { return pending.finished(); });
    bool cancelled = false;
    if (pending.finished()) {
        try {
            pending.get();
        } catch (const vstd::task_cancelled &) {
            cancelled = true;
        }
    }
    expect_true(cancelled && textPanels().empty() && !harness.player->hasInInventory(item),
                "cancelling a committed item receipt must close its modal without restoring the used item");
    harness.player->addItem(item);
    harness.panel->inventoryCallback(harness.gui, 0, item);
    harness.panel->useSelected(harness.gui);
    expect_true(pumpGuiUntil([&] { return !textPanels().empty(); }) && item->uses == 3 && textPanels().size() == 1,
                "cancellation must release the pending-use guard for the next native click");
    for (const auto &panel : textPanels()) {
        panel->close();
    }
    pumpGuiUntil(
        [&] { return !harness.player->hasInInventory(item) && loop->getConditionalTaskCount() == conditions; });
    expect_true(!harness.player->hasInInventory(item) && harness.map->getTurn() == turn &&
                    loop->getConditionalTaskCount() == conditions,
                "native item flows must preserve turn rules and remove all modal waits");
}

void test_inventory_right_click_inspects_then_explicit_use_consumes_once() {
    auto harness = make_inventory_right_click_harness();
    auto potion = std::make_shared<CPotion>();
    potion->setGame(harness.game);
    potion->setName("healingPotion");
    potion->setTypeId("healingPotionType");
    potion->addTag(CTag::Heal);
    harness.player->addItem(potion);

    // Wound the player so the heal potion actually has something to restore, which lets
    // CCreature::useItem() fire onUse and consume the disposable potion.
    harness.player->setHp(harness.player->getHpMax() - 1);
    const auto inventory_size = harness.player->getItems().size();

    const bool consumed = harness.panel->inventoryRightClickCallback(harness.gui, 0, potion);
    expect_true(!consumed, "right-clicking a usable item should leave the tooltip inspection path available");
    expect_true(harness.player->getItems().size() == inventory_size,
                "right-clicking a usable item must not consume it");
    harness.panel->useSelected(harness.gui);
    expect_true(pumpGuiUntil([&] { return !harness.player->hasInInventory(potion); }),
                "the outer loop must complete explicit item use");
    expect_true(harness.player->getItems().size() == inventory_size - 1,
                "explicit use should consume the selected disposable potion exactly once");
    expect_true(!harness.player->hasInInventory(potion),
                "the used disposable potion should no longer belong to the player");
}

void test_inventory_right_click_full_resource_item_not_consumed() {
    auto harness = make_inventory_right_click_harness();
    auto potion = std::make_shared<CPotion>();
    potion->setGame(harness.game);
    potion->setName("fullHealthPotion");
    potion->setTypeId("fullHealthPotionType");
    potion->addTag(CTag::Heal);
    harness.player->addItem(potion);

    // Player is already at full HP, so the engine reports no use and must not consume it.
    harness.player->setHp(harness.player->getHpMax());
    const auto inventory_size = harness.player->getItems().size();

    const bool consumed = harness.panel->inventoryRightClickCallback(harness.gui, 0, potion);
    expect_true(!consumed, "right-clicking a full-resource item should inspect it");
    harness.panel->useSelected(harness.gui);
    expect_true(harness.player->getItems().size() == inventory_size,
                "a full-health potion must not be consumed when the engine reports no use");
    expect_true(harness.player->hasInInventory(potion),
                "a full-health potion must remain in the inventory after a no-op use");
}

void test_inventory_right_click_quest_item_is_protected() {
    auto harness = make_inventory_right_click_harness();
    auto quest_item = std::make_shared<CPotion>();
    quest_item->setGame(harness.game);
    quest_item->setName("questElixir");
    quest_item->setTypeId("questElixirType");
    quest_item->addTag(CTag::Heal);
    quest_item->addTag(CTag::Quest);
    harness.player->addItem(quest_item);

    harness.player->setHp(harness.player->getHpMax() - 1);
    const auto inventory_size = harness.player->getItems().size();

    const bool consumed = harness.panel->inventoryRightClickCallback(harness.gui, 0, quest_item);
    expect_true(!consumed, "right-clicking a quest item must not be handled as a use");
    harness.panel->useSelected(harness.gui);
    expect_true(harness.player->getItems().size() == inventory_size,
                "quest items must never be consumed by a right-click use");
    expect_true(harness.player->hasInInventory(quest_item),
                "quest items must remain in the inventory after a right-click");
}

void test_inventory_right_click_invalid_and_empty_are_safe() {
    auto harness = make_inventory_right_click_harness();
    auto potion = std::make_shared<CPotion>();
    potion->setGame(harness.game);
    potion->setName("looseHealingPotion");
    potion->setTypeId("looseHealingPotionType");
    potion->addTag(CTag::Heal);
    // Intentionally NOT added to the inventory: an item the player does not own must not be used.
    harness.player->setHp(harness.player->getHpMax() - 1);

    const bool not_owned = harness.panel->inventoryRightClickCallback(harness.gui, 0, potion);
    expect_true(!not_owned, "right-clicking an item not in the inventory must not be handled as a use");
    expect_true(!harness.player->hasInInventory(potion), "an unowned item is never added or altered by a right-click");

    // A non-item payload (e.g. a bare creature) must be rejected safely.
    auto non_item = std::make_shared<CCreature>();
    const bool non_item_handled = harness.panel->inventoryRightClickCallback(harness.gui, 0, non_item);
    expect_true(!non_item_handled, "right-clicking a non-item payload must be safely ignored");

    // An empty cell (null payload) must be safe and unhandled.
    const bool empty_handled = harness.panel->inventoryRightClickCallback(harness.gui, 0, nullptr);
    expect_true(!empty_handled, "right-clicking an empty inventory cell must be safely ignored");
}

void test_inventory_left_click_drag_still_starts_for_owned_item() {
    auto harness = make_inventory_right_click_harness();
    auto potion = std::make_shared<CPotion>();
    potion->setGame(harness.game);
    potion->setName("draggableHealingPotion");
    potion->setTypeId("draggableHealingPotionType");
    potion->addTag(CTag::Heal);
    harness.player->addItem(potion);

    // The inventory list is draggable (dragEnabled defaults true, #625): a left-click on an
    // owned, non-quest item still authorizes a drag start. A quest item never does.
    expect_true(harness.panel->inventoryDragStart(harness.gui, 0, potion),
                "left-click drag on an owned non-quest inventory item should still start");

    auto quest_item = std::make_shared<CPotion>();
    quest_item->setGame(harness.game);
    quest_item->setName("questBoundPotion");
    quest_item->setTypeId("questBoundPotionType");
    quest_item->addTag(CTag::Quest);
    harness.player->addItem(quest_item);
    expect_true(!harness.panel->inventoryDragStart(harness.gui, 1, quest_item),
                "left-click drag must never start for a quest item");
}

void test_fight_panel_right_click_inspects_then_explicit_use_works() {
    auto harness = make_inventory_right_click_harness();
    auto fight_panel = std::make_shared<CGameFightPanel>();
    auto potion = std::make_shared<CPotion>();
    potion->setGame(harness.game);
    potion->setName("fightHealingPotion");
    potion->setTypeId("fightHealingPotionType");
    potion->addTag(CTag::Heal);
    harness.player->addItem(potion);

    harness.player->setHp(harness.player->getHpMax() - 1);
    const auto inventory_size = harness.player->getItems().size();

    const bool consumed = fight_panel->itemsRightClickCallback(harness.gui, 0, potion);
    expect_true(!consumed, "fight-panel right-click must leave the tooltip inspection path available");
    expect_true(harness.player->getItems().size() == inventory_size,
                "combat inspection must not consume the selected item");
    fight_panel->useSelectedItem(harness.gui);
    expect_true(pumpGuiUntil([&] { return !harness.player->hasInInventory(potion); }),
                "the outer loop must complete the selected combat item use");
    expect_true(harness.player->getItems().size() == inventory_size - 1,
                "the explicit combat Use action must consume the selected usable potion");
}

void test_fight_panel_enemy_selection_uses_exact_instance() {
    auto panel = std::make_shared<CGameFightPanel>();
    auto enemy = std::make_shared<CCreature>();
    auto same_type_enemy = std::make_shared<CCreature>();

    enemy->setName("unitSelectedEnemy");
    enemy->setTypeId("unitSelectedEnemyType");
    enemy->setHp(1);
    same_type_enemy->setName(enemy->getName());
    same_type_enemy->setTypeId(enemy->getTypeId());
    same_type_enemy->setHp(1);

    panel->setEnemy(enemy);

    expect_true(panel->enemiesSelect(nullptr, 0, enemy), "fight enemy selection should match the selected instance");
    expect_true(!panel->enemiesSelect(nullptr, 0, same_type_enemy),
                "fight enemy selection should not match a different creature with the same configured id");
}

void testListCallbacksKeepMissingAndFailurePolicies() {
    auto harness = create_drag_list_harness();
    harness.source->setDragStart("throwingDecision");
    harness.source->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_DOWN, SDL_BUTTON_LEFT, 25, 25);
    expect_true(harness.panel->decisionFailures == 1 && harness.panel->source_clicks == 1 &&
                    !harness.gui->hasDragSession(),
                "a failing drag-start must reject the drag and preserve its ordinary click fallback");

    harness.source->setDragEnabled(false);
    harness.source->setCallback("throwingAction");
    expect_true(harness.source->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_DOWN, SDL_BUTTON_LEFT, 25, 25) &&
                    harness.panel->actionFailures == 1,
                "a failing ordinary callback must be contained while its input stays consumed");
    harness.source->setCallback("");
    harness.source->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_DOWN, SDL_BUTTON_LEFT, 25, 25);
    expect_true(harness.panel->actionFailures == 1, "an absent ordinary callback must not invoke a reflected action");

    harness.source->setDragEnabled(true);
    harness.source->setCallback("sourceClick");
    harness.source->setDragStart("sourceDragStart");
    harness.source->setDragCancel("sourceDragCancel");
    harness.target->setDrop("targetDrop");
    const auto dropOnTarget = [&] {
        harness.gui->clearDragSession();
        harness.source->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_DOWN, SDL_BUTTON_LEFT, 25, 25);
        harness.gui->updateDragSession(125, 25);
        return harness.target->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_UP, SDL_BUTTON_LEFT, 25, 25);
    };
    expect_true(dropOnTarget() && harness.panel->drops == 1 && harness.panel->drag_validations == 0 &&
                    harness.panel->drag_cancels == 0,
                "an absent drop validator must permit a configured drop action");

    harness.target->setDragValidate("throwingDecision");
    expect_true(!dropOnTarget() && harness.panel->decisionFailures == 2 && harness.panel->drops == 1 &&
                    harness.panel->drag_cancels == 1,
                "a failing drop validator must reject the drop and notify the source once");

    harness.target->setDragValidate("targetDragValidate");
    harness.target->setDrop("throwingAction");
    expect_true(dropOnTarget() && harness.panel->actionFailures == 2 && harness.gui->hasDragSession() &&
                    harness.gui->getDragSession()->acceptedTarget.lock() == harness.target,
                "a contained drop-action exception must preserve the existing accepted-target policy");

    harness.gui->clearDragSession();
    harness.source->setDragCancel("throwingAction");
    harness.source->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_DOWN, SDL_BUTTON_LEFT, 25, 25);
    harness.gui->updateDragSession(180, 25);
    expect_true(harness.source->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_UP, SDL_BUTTON_LEFT, 180, 25) &&
                    harness.panel->actionFailures == 3,
                "a failing cancellation callback must be contained while the release stays consumed");
    harness.gui->clearDragSession();
}

void testListSelectionAndRightClickFailuresUseFalse() {
    auto harness = create_drag_list_harness();
    type_registration::registerGuiAnimationTypes();
    for (const auto &[name, builder] : *CTypes::builders()) {
        harness.game->getObjectHandler()->registerType(name, builder);
    }
    harness.panel->sourceItem->setAnimation("images/item");
    harness.panel->sourceItem->setLabel("");
    harness.panel->sourceItem->setDescription("");
    const auto hasSelection = [&] {
        for (const auto &graphic : harness.source->getProxiedObjects(harness.gui, 0, 0)) {
            if (vstd::cast<CSelectionBox>(graphic)) {
                return true;
            }
        }
        return false;
    };
    expect_true(!hasSelection(), "an absent selection callback must leave the item unselected");
    harness.source->setSelect("throwingDecision");
    const int decisionsBefore = harness.panel->decisionFailures;
    expect_true(!hasSelection() && harness.panel->decisionFailures == decisionsBefore + 1,
                "a failing selection callback must leave the item unselected");
    harness.source->setSelect("sourceDragStart");
    expect_true(hasSelection(), "a successful selection callback must preserve its true result");
    harness.source->setSelect("");

    std::shared_ptr<CAnimation> animation;
    for (const auto &graphic : harness.source->getProxiedObjects(harness.gui, 0, 0)) {
        auto candidate = vstd::cast<CAnimation>(graphic);
        if (candidate && candidate->getObject() == harness.panel->sourceItem) {
            animation = candidate;
        }
    }
    expect_true(animation != nullptr, "the callback fixture must expose the item's actual animation");
    if (!animation) {
        return;
    }
    expect_true(!animation->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_DOWN, SDL_BUTTON_RIGHT, 0, 0),
                "an absent right-click callback must leave unlabelled-item input unhandled");
    harness.source->setRightClickCallback("throwingDecision");
    expect_true(!animation->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_DOWN, SDL_BUTTON_RIGHT, 0, 0),
                "a failing right-click callback must leave unlabelled-item input unhandled");
    harness.source->setRightClickCallback("sourceDragStart");
    expect_true(animation->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_DOWN, SDL_BUTTON_RIGHT, 0, 0),
                "a successful right-click callback must preserve its handled result");
}

void test_list_view_drag_callbacks_validate_and_drop_without_click_fallback() {
    auto harness = create_drag_list_harness();
    harness.source->setDragStart("sourceDragStart");
    harness.source->setDragCancel("sourceDragCancel");
    harness.target->setDragValidate("targetDragValidate");
    harness.target->setDrop("targetDrop");

    expect_true(harness.source->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_DOWN, SDL_BUTTON_LEFT, 25, 25),
                "source drag start should consume the click");
    expect_true(harness.gui->hasDragSession(), "source drag start should create a GUI drag session");
    expect_true(harness.panel->drag_starts == 1, "source drag-start callback should run once");
    expect_true(harness.panel->source_clicks == 0, "drag-start should defer normal click fallback");
    expect_true(harness.panel->last_source_index == 0, "drag-start callback should receive the source index");
    expect_true(harness.panel->last_source_object == harness.panel->sourceItem,
                "drag-start callback should receive the source object");

    harness.gui->updateDragSession(125, 25);
    expect_true(harness.target->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_UP, SDL_BUTTON_LEFT, 25, 25),
                "target drop should consume the release");
    expect_true(harness.panel->drag_validations == 1, "target drag-validate callback should run once");
    expect_true(harness.panel->drops == 1, "target drop callback should run once");
    expect_true(harness.panel->target_clicks == 0, "target drop should not fall back to the click callback");
    expect_true(harness.panel->drag_cancels == 0, "accepted drop should not cancel the source drag");
    expect_true(harness.panel->last_source_index == 0, "target callbacks should receive the source index");
    expect_true(harness.panel->last_source_object == harness.panel->sourceItem,
                "target callbacks should receive the source object");
    expect_true(harness.panel->last_target_index == 0, "target callbacks should receive the target index");
    expect_true(harness.panel->last_target_object == harness.panel->targetItem,
                "target callbacks should receive the target object");
}

void test_list_view_release_respects_reentrant_drag_changes() {
    auto harness = create_drag_list_harness();
    harness.target->setDragValidate("targetDragValidate");
    harness.target->setDrop("targetDrop");
    const auto start = [&] {
        harness.gui->startDragSession(harness.source, harness.panel->sourceItem, 0, 25, 25, true);
        harness.gui->updateDragSession(125, 25);
    };
    const auto release = [&] {
        return harness.target->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_UP, SDL_BUTTON_LEFT, 25, 25);
    };

    start();
    harness.panel->onTargetCollection = start;
    expect_true(release() && harness.panel->drag_validations == 0 && harness.panel->drops == 0,
                "collection replacement with identical data must not receive the previous drag release");
    harness.panel->onTargetCollection = {};

    start();
    harness.panel->onValidation = [&] { harness.gui->clearDragSession(); };
    expect_true(release() && harness.panel->drag_validations == 1 && harness.panel->drops == 0 &&
                    !harness.gui->hasDragSession(),
                "a session cleared during validation must not dispatch the drop");
    harness.panel->onValidation = {};

    start();
    harness.panel->onDrop = start;
    SDL_Event event{};
    event.type = SDL_EVENT_MOUSE_BUTTON_UP;
    event.button.button = SDL_BUTTON_LEFT;
    event.button.x = 125;
    event.button.y = 25;
    harness.gui->event(&event);
    harness.panel->onDrop = {};
    const auto *session = harness.gui->getDragSession();
    expect_true(harness.panel->drops == 1 && session && session->acceptedTarget.expired() && !session->canceled,
                "a replacement drag started during the drop must remain independent of the old release");
    harness.gui->clearDragSession();
}

void test_list_view_drag_callbacks_cancel_and_preserve_unmoved_clicks() {
    auto harness = create_drag_list_harness();
    harness.source->setDragStart("sourceDragStart");
    harness.source->setDragCancel("sourceDragCancel");

    harness.source->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_DOWN, SDL_BUTTON_LEFT, 25, 25);
    expect_true(harness.gui->hasDragSession(), "drag-start callback should create a drag session");
    harness.source->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_UP, SDL_BUTTON_LEFT, 25, 25);
    expect_true(harness.panel->source_clicks == 1, "unmoved source release should preserve normal click behavior");
    expect_true(harness.panel->drag_cancels == 0, "unmoved click should not be reported as drag cancel");
    harness.gui->clearDragSession();

    harness.source->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_DOWN, SDL_BUTTON_LEFT, 25, 25);
    harness.gui->updateDragSession(180, 25);
    harness.source->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_UP, SDL_BUTTON_LEFT, 180, 25);
    expect_true(harness.panel->drag_cancels == 1, "moved release without a target should call drag-cancel");
    expect_true(harness.panel->source_clicks == 1, "canceled drag should not add another click callback");
    expect_true(harness.panel->last_source_index == 0, "drag-cancel should receive the source index");
    expect_true(harness.panel->last_source_object == harness.panel->sourceItem,
                "drag-cancel should receive the source object");
}

void test_list_view_captured_release_just_outside_source_cancels_instead_of_dropping() {
    auto harness = create_drag_list_harness();
    harness.source->setDragStart("sourceDragStart");
    harness.source->setDragCancel("sourceDragCancel");
    harness.source->setDragValidate("targetDragValidate");
    harness.source->setDrop("targetDrop");

    harness.source->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_DOWN, SDL_BUTTON_LEFT, 25, 25);
    expect_true(harness.gui->hasPointerCapture(), "source drag should capture the pointer");
    harness.gui->updateDragSession(-1, 25);

    SDL_Event release{};
    release.type = SDL_EVENT_MOUSE_BUTTON_UP;
    release.button.button = SDL_BUTTON_LEFT;
    release.button.x = -1;
    release.button.y = 25;
    harness.gui->event(&release);

    expect_true(harness.panel->drag_validations == 0,
                "a release just left of the source must not validate slot zero as a drop target");
    expect_true(harness.panel->drops == 0, "a release just left of the source must not drop the item into slot zero");
    expect_true(harness.panel->drag_cancels == 1, "a captured release outside the source must cancel the drag once");
    expect_true(!harness.gui->hasDragSession(), "an outside release must clear the drag session");
    expect_true(!harness.gui->hasPointerCapture(), "an outside release must clear pointer capture");
}

void test_list_view_legacy_click_callback_still_fires_without_drag_callbacks() {
    auto harness = create_drag_list_harness();

    expect_true(harness.source->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_DOWN, SDL_BUTTON_LEFT, 25, 25),
                "legacy source click should be consumed");
    expect_true(harness.panel->source_clicks == 1, "legacy source click should still call the click callback");
    expect_true(harness.panel->drag_starts == 0, "legacy source click should not call drag-start");
    expect_true(harness.gui->hasDragSession(), "legacy source click should still create the existing drag session");
    expect_true(harness.panel->last_source_click_index == 0, "legacy click should keep the clicked item index");
    expect_true(harness.panel->last_source_click == harness.panel->sourceItem,
                "legacy click should keep the clicked item object");
}

void test_list_view_non_draggable_does_click_only_press_motion_release() {
    auto harness = create_drag_list_harness();
    harness.source->setDragEnabled(false);

    // Mouse-down on a non-draggable command list must run the click callback and never
    // start a drag session or capture the pointer.
    expect_true(harness.source->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_DOWN, SDL_BUTTON_LEFT, 25, 25),
                "non-draggable list should consume the left click");
    expect_true(harness.panel->source_clicks == 1, "non-draggable list should fire the click callback once on press");
    expect_true(harness.panel->drag_starts == 0, "non-draggable list should never call drag-start");
    expect_true(!harness.gui->hasDragSession(), "non-draggable list must not create a drag session");
    expect_true(!harness.gui->hasPointerCapture(), "non-draggable list must not capture the pointer");

    // Pointer motion and release must not suppress or duplicate the click callback, and must
    // not retroactively spawn a session/proxy.
    harness.gui->updateDragSession(180, 25);
    expect_true(!harness.gui->hasDragSession(), "motion without a session must not create one");
    expect_true(harness.source->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_UP, SDL_BUTTON_LEFT, 180, 25),
                "non-draggable list should consume the release");
    expect_true(harness.panel->source_clicks == 1, "motion/release must not suppress or duplicate the click callback");
    expect_true(harness.panel->drag_cancels == 0, "non-draggable list release must not report a drag cancel");
    expect_true(!harness.gui->hasDragSession(), "non-draggable list must leave no drag session after release");
    expect_true(!harness.gui->hasPointerCapture(), "non-draggable list must leave no pointer capture after release");
}

void test_fight_repeated_action_selection_requires_explicit_execution() {
    SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");

    auto game = std::make_shared<CGame>();
    auto map = std::make_shared<CMap>();
    auto gui = std::make_shared<CGui>();
    auto player = std::make_shared<CPlayer>();
    auto interaction = std::make_shared<CInteraction>();
    auto panel = std::make_shared<CGameFightPanel>();

    game->setMap(map);
    game->setGui(gui);
    map->setGame(game);
    gui->setGame(game);

    player->setGame(game);
    player->setBaseStats(player_stats());
    player->setMana(player->getManaMax());
    map->setPlayer(player);

    interaction->setGame(game);
    interaction->setName("nonDraggableInteraction");
    interaction->setTypeId("nonDraggableInteractionType");
    interaction->setManaCost(0);
    player->addAction(interaction);

    // First combat click selects (highlights) the affordable interaction.
    panel->interactionsCallback(gui, 0, interaction);
    expect_true(panel->interactionsSelect(gui, 0, interaction),
                "first combat interaction click should select the interaction");

    // Repeated inspection retains the action; only the explicit action button commits it.
    panel->interactionsCallback(gui, 0, interaction);
    expect_true(panel->interactionsSelect(gui, 0, interaction),
                "repeated combat inspection should retain its selection without execution");
}

void test_list_view_draggable_default_still_drags_after_non_draggable_change() {
    auto harness = create_drag_list_harness();
    // Default (unset dragEnabled) preserves legacy draggable behavior: a populated item
    // still starts the generic drag session on press (inventory/equipment regression).
    expect_true(harness.source->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_DOWN, SDL_BUTTON_LEFT, 25, 25),
                "default draggable list should consume the click");
    expect_true(harness.gui->hasDragSession(), "default draggable list should still create the existing drag session");
    expect_true(harness.panel->source_clicks == 1, "default draggable list should still fire the click callback");
    harness.gui->clearDragSession();
    harness.gui->releasePointerCapture();

    // Explicitly enabling drag keeps the same behavior.
    harness.source->setDragEnabled(true);
    expect_true(harness.source->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_DOWN, SDL_BUTTON_LEFT, 25, 25),
                "explicitly draggable list should consume the click");
    expect_true(harness.gui->hasDragSession(), "explicitly draggable list should still create a drag session");
    harness.gui->clearDragSession();
    harness.gui->releasePointerCapture();
}

void test_list_view_non_draggable_panel_removal_during_input_leaves_no_session_or_capture() {
    auto harness = create_drag_list_harness();
    harness.source->setDragEnabled(false);

    // Press on the non-draggable list (no session/capture is created), then remove the
    // owning panel mid-interaction. Nothing dangling should remain.
    harness.source->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_DOWN, SDL_BUTTON_LEFT, 25, 25);
    expect_true(!harness.gui->hasDragSession(), "non-draggable press should not create a session before removal");
    expect_true(!harness.gui->hasPointerCapture(), "non-draggable press should not capture the pointer before removal");

    harness.gui->removeChild(harness.panel);
    expect_true(!harness.gui->hasDragSession(), "panel removal during input must leave no dangling drag session");
    expect_true(!harness.gui->hasPointerCapture(), "panel removal during input must leave no dangling pointer capture");
}

void test_list_view_below_threshold_motion_stays_a_click_no_proxy_no_drop() {
    // Deferred source callback path (select returns true) so the click is decided at
    // release: below-threshold motion must fire the click callback exactly once and
    // never spawn a proxy, drop, or drag-cancel.
    auto harness = create_drag_list_harness();
    harness.source->setSelect("");
    harness.source->setDragStart("sourceDragStart");
    harness.source->setDragCancel("sourceDragCancel");

    // Press starts a candidate drag session (drag-start deferred the click).
    expect_true(harness.source->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_DOWN, SDL_BUTTON_LEFT, 25, 25),
                "source press should be consumed");
    expect_true(harness.gui->hasDragSession(), "press should create a candidate drag session");
    expect_true(harness.gui->getDragSession() && !harness.gui->getDragSession()->dragActive,
                "a fresh session must be a candidate, not an active drag");
    expect_true(harness.panel->source_clicks == 0, "drag-start should defer the click until release");

    // Below-threshold motion (Chebyshev distance 4 <= threshold) keeps it a candidate.
    harness.gui->updateDragSession(29, 29);
    expect_true(harness.gui->getDragSession() && !harness.gui->getDragSession()->dragActive,
                "below-threshold motion must not promote the session to an active drag");

    // Release below threshold: this is a click. The click callback fires exactly once,
    // and no drag-cancel is reported.
    expect_true(harness.source->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_UP, SDL_BUTTON_LEFT, 29, 29),
                "below-threshold release should be consumed");
    expect_true(harness.panel->source_clicks == 1, "below-threshold release must fire the click callback exactly once");
    expect_true(harness.panel->drag_cancels == 0, "below-threshold click must not report a drag cancel");
    expect_true(harness.panel->drops == 0, "below-threshold click must not perform a drop");
}

void test_list_view_exact_boundary_is_a_click_above_boundary_is_a_drag() {
    // Exact boundary (Chebyshev distance == threshold) is a click (exclusive boundary).
    {
        auto harness = create_drag_list_harness();
        harness.source->setDragStart("sourceDragStart");
        harness.source->setDragCancel("sourceDragCancel");

        harness.source->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_DOWN, SDL_BUTTON_LEFT, 25, 25);
        harness.gui->updateDragSession(29, 29); // dx = dy = 4 (exact boundary)
        harness.source->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_UP, SDL_BUTTON_LEFT, 29, 29);
        expect_true(harness.panel->source_clicks == 1, "exact-boundary motion must stay a click and fire once");
        expect_true(harness.panel->drag_cancels == 0, "exact-boundary click must not report a drag cancel");
    }

    // One pixel past the boundary is a drag; with no target the source drag is canceled
    // and the click callback does not fire.
    {
        auto harness = create_drag_list_harness();
        harness.source->setDragStart("sourceDragStart");
        harness.source->setDragCancel("sourceDragCancel");

        harness.source->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_DOWN, SDL_BUTTON_LEFT, 25, 25);
        harness.gui->updateDragSession(30, 25); // dx = 5 (above boundary)
        expect_true(harness.gui->getDragSession() && harness.gui->getDragSession()->dragActive,
                    "above-boundary motion must promote the session to an active drag");
        harness.source->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_UP, SDL_BUTTON_LEFT, 30, 25);
        expect_true(harness.panel->drag_cancels == 1, "above-boundary release without a target must call drag-cancel");
        expect_true(harness.panel->source_clicks == 0, "an active drag must not fire the click callback");
    }
}

void test_list_view_negative_and_diagonal_motion_follow_the_rule() {
    // Negative-axis motion above threshold is a drag.
    {
        auto harness = create_drag_list_harness();
        harness.source->setDragStart("sourceDragStart");
        harness.source->setDragCancel("sourceDragCancel");
        // Start away from the edge so a negative offset stays inside the widget.
        harness.source->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_DOWN, SDL_BUTTON_LEFT, 40, 40);
        harness.gui->updateDragSession(35, 40); // dx = -5
        expect_true(harness.gui->getDragSession() && harness.gui->getDragSession()->dragActive,
                    "negative-axis motion above threshold must become a drag");
    }

    // Diagonal 4/4 stays a click; diagonal 5/5 is a drag.
    {
        auto harness = create_drag_list_harness();
        harness.source->setDragStart("sourceDragStart");
        harness.source->setDragCancel("sourceDragCancel");
        harness.source->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_DOWN, SDL_BUTTON_LEFT, 20, 20);
        harness.gui->updateDragSession(24, 24); // diagonal 4/4
        expect_true(harness.gui->getDragSession() && !harness.gui->getDragSession()->dragActive,
                    "diagonal 4/4 motion must stay a click");
        harness.gui->updateDragSession(25, 25); // diagonal 5/5
        expect_true(harness.gui->getDragSession() && harness.gui->getDragSession()->dragActive,
                    "diagonal 5/5 motion must become a drag");
    }
}

void test_list_view_above_threshold_drop_is_accepted_below_threshold_is_not() {
    // Above-threshold motion onto a valid target performs the drop.
    {
        auto harness = create_drag_list_harness();
        harness.source->setDragStart("sourceDragStart");
        harness.source->setDragCancel("sourceDragCancel");
        harness.target->setDragValidate("targetDragValidate");
        harness.target->setDrop("targetDrop");

        harness.source->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_DOWN, SDL_BUTTON_LEFT, 25, 25);
        harness.gui->updateDragSession(125, 25); // well past the threshold, over the target
        expect_true(harness.target->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_UP, SDL_BUTTON_LEFT, 25, 25),
                    "above-threshold drop should be consumed by the target");
        expect_true(harness.panel->drops == 1, "above-threshold motion onto a target must drop exactly once");
        expect_true(harness.panel->drag_cancels == 0, "an accepted drop must not cancel the source drag");
    }

    // Below-threshold motion must NOT be treated as a drop even if the release lands on
    // the target rectangle: it is a click on the source.
    {
        auto harness = create_drag_list_harness();
        harness.source->setDragStart("sourceDragStart");
        harness.source->setDragCancel("sourceDragCancel");
        harness.target->setDragValidate("targetDragValidate");
        harness.target->setDrop("targetDrop");

        harness.source->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_DOWN, SDL_BUTTON_LEFT, 25, 25);
        harness.gui->updateDragSession(27, 25); // dx = 2, below threshold
        expect_true(harness.target->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_UP, SDL_BUTTON_LEFT, 25, 25),
                    "below-threshold release should still be consumed");
        expect_true(harness.panel->drops == 0, "below-threshold motion must not perform a drop");
        expect_true(harness.panel->drag_validations == 0, "below-threshold motion must not validate a drop target");
    }
}

void test_list_view_moved_drop_without_target_callbacks_cancels_instead_of_clicking() {
    // Drop contract (#627): a moved cross-list release is only ever a drop. A list that
    // does not define target drop callbacks is not a drop target, so the gesture must
    // cancel the source drag. It must NOT fall back to the target's ordinary click
    // callback with the target-cell object (the pre-fix behavior), because that
    // re-enters selection-state click flows and can mutate a different object than the
    // dragged payload.
    auto harness = create_drag_list_harness();
    harness.source->setDragStart("sourceDragStart");
    harness.source->setDragCancel("sourceDragCancel");
    // The target list intentionally has no dragValidate/drop callbacks.

    harness.source->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_DOWN, SDL_BUTTON_LEFT, 25, 25);
    expect_true(harness.gui->hasDragSession(), "source drag start should create a GUI drag session");
    harness.gui->updateDragSession(125, 25); // above threshold, over the target list

    expect_true(harness.target->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_UP, SDL_BUTTON_LEFT, 25, 25),
                "a moved release over a drop-incapable list should still be consumed");
    expect_true(harness.panel->target_clicks == 0,
                "a moved drop must never invoke the target's ordinary click callback");
    expect_true(harness.panel->drops == 0, "a drop-incapable list must not report a drop");
    expect_true(harness.panel->drag_cancels == 1,
                "a moved drop on a drop-incapable list must cancel the source drag once");
    expect_true(harness.gui->hasDragSession() && !harness.gui->getDragSession()->acceptedTarget.lock(),
                "a drop-incapable list must never accept the drag session");
}

struct InventoryDragDropHarness {
    std::shared_ptr<CGui> gui;
    std::shared_ptr<CGame> game;
    std::shared_ptr<CMap> map;
    std::shared_ptr<CPlayer> player;
    std::shared_ptr<CGameInventoryPanel> panel;
    std::shared_ptr<CListView> inventory;
    std::shared_ptr<CListView> equipped;
};

// Builds a real CGameInventoryPanel with its two CListViews wired exactly like
// res/config/panels.json (collections, drag callbacks, grouping) plus a two-slot
// configuration: slot "0" accepts CWeapon and slot "1" accepts CHelmet only. Drag
// gestures are then driven through the same CListView::mouseEvent entry points the
// live GUI uses, so the tests exercise payload resolution, validation, and drop
// dispatch end to end.
InventoryDragDropHarness create_inventory_drag_drop_harness() {
    SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");

    InventoryDragDropHarness harness;
    harness.gui = std::make_shared<CGui>();
    harness.game = create_gui_game(harness.gui);
    harness.map = harness.game->getMap();
    for (const auto &[name, builder] : *CTypes::builders()) {
        harness.game->getObjectHandler()->registerType(name, builder);
    }
    harness.game->getObjectHandler()->registerConfig("slotConfiguration", CJsonUtil::from_string(R"({
            "class": "CSlotConfig",
            "properties": {
                "configuration": {
                    "0": {"class": "CSlot", "properties": {"slotName": "RightHand", "types": ["CWeapon"]}},
                    "1": {"class": "CSlot", "properties": {"slotName": "Head", "types": ["CHelmet"]}}
                }
            }
        })",
                                                                                                 "slotConfiguration"));

    harness.player = std::make_shared<CPlayer>();
    harness.player->setGame(harness.game);
    harness.player->setBaseStats(player_stats());
    harness.player->setHp(harness.player->getHpMax());
    harness.map->setPlayer(harness.player);

    harness.panel = std::make_shared<CGameInventoryPanel>();
    harness.panel->setLayout(fixed_layout(0, 0, 400, 100));

    harness.inventory = std::make_shared<CListView>();
    harness.inventory->setLayout(fixed_layout(0, 0, 100, 50));
    harness.inventory->setCollection("inventoryCollection");
    harness.inventory->setCallback("inventoryCallback");
    harness.inventory->setSelect("inventorySelect");
    harness.inventory->setRightClickCallback("inventoryRightClickCallback");
    harness.inventory->setDragStart("inventoryDragStart");
    harness.inventory->setDragCancel("inventoryDragCancel");
    harness.inventory->setDragValidate("inventoryDropValidate");
    harness.inventory->setDrop("inventoryDrop");
    harness.inventory->setGrouping(true);
    harness.inventory->setTileSize(50);
    harness.inventory->setXPrefferedSize(2);
    harness.inventory->setYPrefferedSize(1);

    harness.equipped = std::make_shared<CListView>();
    harness.equipped->setLayout(fixed_layout(200, 0, 100, 50));
    harness.equipped->setCollection("equippedCollection");
    harness.equipped->setCallback("equippedCallback");
    harness.equipped->setSelect("equippedSelect");
    harness.equipped->setDragStart("equippedDragStart");
    harness.equipped->setDragCancel("equippedDragCancel");
    harness.equipped->setDragValidate("equippedDropValidate");
    harness.equipped->setDrop("equippedDrop");
    harness.equipped->setTileSize(50);
    harness.equipped->setXPrefferedSize(2);
    harness.equipped->setYPrefferedSize(1);

    harness.panel->addChild(harness.inventory);
    harness.panel->addChild(harness.equipped);
    harness.gui->pushChild(harness.panel);
    return harness;
}

std::shared_ptr<CWeapon> make_inventory_weapon(const InventoryDragDropHarness &harness, const std::string &name) {
    auto weapon = std::make_shared<CWeapon>();
    weapon->setGame(harness.game);
    weapon->setName(name);
    weapon->setTypeId(name + "Type");
    // Stat composition folds equipped item bonuses without a null guard, so every
    // equippable test item carries an (empty) bonus block like configured items do.
    weapon->setBonus(std::make_shared<CStats>());
    harness.player->addItem(weapon);
    return weapon;
}

void test_inventory_drag_drop_equips_exact_dragged_item_and_unequips_it_back() {
    auto harness = create_inventory_drag_drop_harness();
    auto sword = make_inventory_weapon(harness, "identityDragSword");
    auto spare = make_inventory_weapon(harness, "identityDragSpare");

    // Press on the first inventory cell; the session payload is the exact item shown
    // in that cell (grouping order is not asserted, identity is read from the session).
    harness.inventory->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_DOWN, SDL_BUTTON_LEFT, 25, 25);
    expect_true(harness.gui->hasDragSession(), "inventory press on an owned item should start a drag session");
    auto payload = vstd::cast<CItem>(harness.gui->getDragSession() ? harness.gui->getDragSession()->payload : nullptr);
    expect_true(payload && (CGameObject::sameInstance(payload, sword) || CGameObject::sameInstance(payload, spare)),
                "the drag payload must be one of the player's exact inventory items");
    if (!payload) {
        return;
    }
    auto other = CGameObject::sameInstance(payload, sword) ? spare : sword;

    // Select the OTHER item via the ordinary click flow: the drop must equip the
    // dragged payload, never the current selection.
    harness.panel->inventoryCallback(harness.gui, 0, other);

    harness.gui->updateDragSession(225, 25); // above threshold, over equipped slot "0"
    expect_true(harness.equipped->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_UP, SDL_BUTTON_LEFT, 25, 25),
                "drop on a compatible equipment slot should be consumed");
    expect_true(CGameObject::sameInstance(harness.player->getItemAtSlot("0"), payload),
                "the exact dragged item must be the one equipped in the compatible slot");
    expect_true(!harness.player->hasInInventory(payload),
                "the equipped dragged item must leave the inventory exactly once");
    expect_true(harness.player->hasInInventory(other),
                "the selected-but-not-dragged item must stay in the inventory untouched");
    expect_true(harness.player->getItemAtSlot("1") == nullptr, "no other slot may be touched by the drop");
    expect_true(harness.gui->getDragSession() &&
                    harness.gui->getDragSession()->acceptedTarget.lock() == harness.equipped,
                "a successful drop must accept the drag session on the target list");

    // Round trip: drag the equipped item back onto the inventory list; the exact item
    // must be unequipped and returned to the inventory once.
    harness.gui->clearDragSession();
    harness.gui->releasePointerCapture();
    harness.equipped->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_DOWN, SDL_BUTTON_LEFT, 25, 25);
    expect_true(harness.gui->hasDragSession() && harness.gui->getDragSession() &&
                    CGameObject::sameInstance(harness.gui->getDragSession()->payload, payload),
                "dragging the equipped slot should carry the exact equipped item as payload");
    harness.gui->updateDragSession(25, 25); // above threshold, over the inventory list
    expect_true(harness.inventory->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_UP, SDL_BUTTON_LEFT, 25, 25),
                "drop of an equipped item on the inventory list should be consumed");
    expect_true(harness.player->getItemAtSlot("0") == nullptr,
                "dropping an equipped item on the inventory must unequip its slot");
    expect_true(harness.player->hasInInventory(payload), "the exact unequipped item must return to the inventory");
    expect_true(harness.player->hasInInventory(other), "the untouched item must survive the round trip");
}

void test_inventory_drag_drop_incompatible_slot_rejects_without_ownership_change() {
    auto harness = create_inventory_drag_drop_harness();
    auto sword = make_inventory_weapon(harness, "incompatibleDropSword");

    harness.inventory->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_DOWN, SDL_BUTTON_LEFT, 25, 25);
    expect_true(harness.gui->hasDragSession(), "inventory press should start the drag session");
    harness.gui->updateDragSession(275, 25); // above threshold, over equipped slot "1" (helmet-only)

    harness.equipped->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_UP, SDL_BUTTON_LEFT, 75, 25);
    expect_true(harness.player->hasInInventory(sword),
                "a weapon dropped on an incompatible slot must stay in the inventory");
    expect_true(harness.player->getItemAtSlot("1") == nullptr, "an incompatible slot must stay empty after the drop");
    expect_true(harness.player->getItemAtSlot("0") == nullptr,
                "an incompatible drop must not equip the item anywhere else");
    expect_true(harness.gui->getDragSession() && !harness.gui->getDragSession()->acceptedTarget.lock(),
                "an incompatible drop must not accept the drag session");
}

void test_inventory_drag_drop_quest_item_is_protected() {
    auto harness = create_inventory_drag_drop_harness();
    auto relic = make_inventory_weapon(harness, "questBoundRelicSword");
    relic->addTag(CTag::Quest);

    // A quest item never authorizes a drag start.
    harness.inventory->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_DOWN, SDL_BUTTON_LEFT, 25, 25);
    expect_true(!harness.gui->hasDragSession(), "a quest item must never start an inventory drag session");

    // Even a forced session carrying a quest payload must be rejected by the drop
    // validation, leaving ownership unchanged.
    harness.gui->startDragSession(harness.inventory, relic, 0, 25, 25, true);
    harness.gui->updateDragSession(225, 25);
    harness.equipped->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_UP, SDL_BUTTON_LEFT, 25, 25);
    expect_true(harness.player->hasInInventory(relic),
                "a quest item must stay in the inventory after any drop attempt");
    expect_true(harness.player->getItemAtSlot("0") == nullptr, "a quest item must never be equipped through a drop");
    expect_true(harness.gui->getDragSession() && !harness.gui->getDragSession()->acceptedTarget.lock(),
                "a quest-item drop must not accept the drag session");
}

void test_inventory_drag_drop_same_list_release_is_a_no_op() {
    auto harness = create_inventory_drag_drop_harness();
    auto sword = make_inventory_weapon(harness, "sameListDropSword");

    harness.inventory->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_DOWN, SDL_BUTTON_LEFT, 25, 25);
    expect_true(harness.gui->hasDragSession(), "inventory press should start the drag session");
    harness.gui->updateDragSession(75, 25); // above threshold, still over the inventory list

    harness.inventory->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_UP, SDL_BUTTON_LEFT, 75, 25);
    expect_true(harness.player->hasInInventory(sword), "a same-list drop must leave the item in the inventory");
    expect_true(harness.player->getItemAtSlot("0") == nullptr && harness.player->getItemAtSlot("1") == nullptr,
                "a same-list drop must not equip anything");
    expect_true(harness.gui->getDragSession() && !harness.gui->getDragSession()->acceptedTarget.lock(),
                "a same-list drop must not accept the drag session");
}

void test_inventory_drag_drop_cancel_outside_targets_keeps_ownership() {
    auto harness = create_inventory_drag_drop_harness();
    auto sword = make_inventory_weapon(harness, "cancelPathDragSword");

    harness.inventory->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_DOWN, SDL_BUTTON_LEFT, 25, 25);
    expect_true(harness.gui->hasDragSession(), "inventory press should start the drag session");
    harness.gui->updateDragSession(350, 75); // above threshold, outside both lists

    // Release through the full GUI pipeline so cancel, capture, and session cleanup run.
    SDL_Event release{};
    release.type = SDL_EVENT_MOUSE_BUTTON_UP;
    release.button.button = SDL_BUTTON_LEFT;
    release.button.x = 350;
    release.button.y = 75;
    harness.gui->event(&release);

    expect_true(!harness.gui->hasDragSession(), "a cancelled drag must clear the drag session");
    expect_true(!harness.gui->hasPointerCapture(), "a cancelled drag must clear pointer capture");
    expect_true(harness.player->hasInInventory(sword), "a cancelled drag must leave the item in the inventory");
    expect_true(harness.player->getItemAtSlot("0") == nullptr && harness.player->getItemAtSlot("1") == nullptr,
                "a cancelled drag must not equip anything");
    expect_true(harness.panel->inventorySelect(harness.gui, 0, sword),
                "a cancelled drag should restore the dragged item as the inventory selection");
}

void test_list_view_below_threshold_candidate_panel_removal_leaves_no_session() {
    // A candidate (below-threshold) session must be cleared correctly when the owning
    // panel is removed before the threshold is ever crossed.
    auto harness = create_drag_list_harness();
    harness.source->setDragStart("sourceDragStart");

    harness.source->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_DOWN, SDL_BUTTON_LEFT, 25, 25);
    harness.gui->updateDragSession(26, 26); // below threshold: still a candidate
    expect_true(harness.gui->hasDragSession() && !harness.gui->getDragSession()->dragActive,
                "press + jitter should leave a candidate session before removal");

    harness.gui->removeChild(harness.panel);
    expect_true(!harness.gui->hasDragSession(), "panel removal must clear a below-threshold candidate drag session");
    expect_true(!harness.gui->hasPointerCapture(), "panel removal must clear pointer capture for a candidate session");
}

void test_list_view_active_drag_panel_removal_leaves_no_session() {
    // An active (above-threshold) drag session must also be cleared on panel removal.
    auto harness = create_drag_list_harness();
    harness.source->setDragStart("sourceDragStart");

    harness.source->mouseEvent(harness.gui, SDL_EVENT_MOUSE_BUTTON_DOWN, SDL_BUTTON_LEFT, 25, 25);
    harness.gui->updateDragSession(120, 25); // above threshold: active drag
    expect_true(harness.gui->hasDragSession() && harness.gui->getDragSession()->dragActive,
                "press + threshold-crossing motion should leave an active drag session");

    harness.gui->removeChild(harness.panel);
    expect_true(!harness.gui->hasDragSession(), "panel removal must clear an active drag session");
    expect_true(!harness.gui->hasPointerCapture(), "panel removal must clear pointer capture for an active session");
}

void testModalBlocksUnhandledInputButPreservesWindowEvents() {
    SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");
    auto gui = std::make_shared<CGui>();
    auto world = std::make_shared<MouseEventRecorder>();
    auto modal = std::make_shared<CGameGraphicsObject>();
    world->setLayout(fixed_layout(0, 0, 180, 180));
    modal->setLayout(fixed_layout(90, 90, 40, 40));
    modal->setModal(true);
    gui->pushChild(world);
    gui->pushChild(modal);
    int underlying = 0;
    int delivered = 0;
    const auto input = [](auto, auto, SDL_Event *event) {
        return event->type == SDL_EVENT_KEY_DOWN || event->type == SDL_EVENT_MOUSE_BUTTON_DOWN ||
               event->type == SDL_EVENT_MOUSE_MOTION || event->type == SDL_EVENT_MOUSE_WHEEL;
    };
    world->registerEventCallback(input, [&](auto, auto, auto) {
        ++underlying;
        return true;
    });
    modal->registerEventCallback(input, [&](auto, auto, auto) {
        ++delivered;
        return false;
    });
    SDL_Event key{}, button{}, motion{}, wheel{};
    key.type = SDL_EVENT_KEY_DOWN;
    key.key.key = SDLK_M;
    button.type = SDL_EVENT_MOUSE_BUTTON_DOWN;
    button.button.button = SDL_BUTTON_LEFT;
    button.button.x = button.button.y = 25;
    motion.type = SDL_EVENT_MOUSE_MOTION;
    motion.motion.x = motion.motion.y = 25;
    wheel.type = SDL_EVENT_MOUSE_WHEEL;
    wheel.wheel.mouse_x = wheel.wheel.mouse_y = 25;
    wheel.wheel.y = 1;
    for (auto *event : {&key, &button, &motion, &wheel}) {
        expect_true(gui->event(event), "a modal must consume unhandled user input even outside its rectangle");
    }
    expect_true(delivered == 4 && underlying == 0, "input must reach the modal once and never reach the world");
    gui->capturePointer(modal);
    SDL_Event lost{};
    lost.type = SDL_EVENT_WINDOW_FOCUS_LOST;
    gui->event(&lost);
    expect_true(!gui->hasPointerCapture(), "losing focus must release capture even when a modal is open");
    SDL_Event quit{};
    quit.type = SDL_EVENT_QUIT;
    expect_true(!gui->event(&quit), "an unhandled application quit must pass through the modal");
    gui->removeChild(modal);
    expect_true(gui->event(&button) && underlying == 1, "closing the modal must restore ordinary dispatch");
}

void testOnlyActionableButtonsClaimTheMouseRelease() {
    auto gui = std::make_shared<WindowlessModalTestGui>();
    auto game = create_gui_game(gui);
    auto panel = std::make_shared<WidgetCallbackPanel>();
    panel->setLayout(fixed_layout(0, 0, 320, 220));
    panel->setCloseable(false);
    gui->pushChild(panel);
    auto button = std::make_shared<CButton>();
    button->setLayout(fixed_layout(10, 70, 160, 50));
    panel->addChild(button);

    int rowPresses = 0;
    int rowReleases = 0;
    panel->registerEventCallback(
        [](auto, auto, SDL_Event *event) {
            return event->type == SDL_EVENT_MOUSE_BUTTON_DOWN || event->type == SDL_EVENT_MOUSE_BUTTON_UP;
        },
        [&](auto, auto, SDL_Event *event) {
            if (event->type == SDL_EVENT_MOUSE_BUTTON_DOWN)
                ++rowPresses;
            else
                ++rowReleases;
            return true;
        });
    const auto send = [&](SDL_EventType type, int x = 40) {
        SDL_Event event{};
        event.type = type;
        event.button.button = SDL_BUTTON_LEFT;
        event.button.x = static_cast<float>(x);
        event.button.y = 90;
        gui->event(&event);
    };

    for (const bool decorative : {true, false}) {
        button->setClick(decorative ? "" : "clickWidget");
        button->setEnabled(decorative);
        send(SDL_EVENT_MOUSE_BUTTON_DOWN);
        expect_true(!button->getModal(), "a row background or disabled button must never claim the gesture");
        send(SDL_EVENT_MOUSE_BUTTON_UP);
    }
    expect_true(rowPresses == 2 && rowReleases == 2 && panel->clicks == 0,
                "both halves of each unclaimed click must reach the row");

    button->setEnabled(true);
    send(SDL_EVENT_MOUSE_BUTTON_DOWN);
    expect_true(button->getModal(), "an enabled action must receive its release outside the button");
    send(SDL_EVENT_MOUSE_BUTTON_UP, 220);
    expect_true(!button->getModal() && rowReleases == 2 && panel->clicks == 0,
                "an outside release must cancel the action without selecting the row");
    send(SDL_EVENT_MOUSE_BUTTON_DOWN);
    SDL_Event lost{};
    lost.type = SDL_EVENT_WINDOW_FOCUS_LOST;
    gui->event(&lost);
    expect_true(!button->getModal(), "losing focus must release the button");
    send(SDL_EVENT_MOUSE_BUTTON_UP);
    expect_true(panel->clicks == 0, "an interrupted press must never activate on a later release");
    send(SDL_EVENT_MOUSE_BUTTON_DOWN);
    send(SDL_EVENT_MOUSE_BUTTON_UP);
    expect_true(panel->clicks == 1 && !button->getModal(), "a fresh press must activate exactly once");

    button->setModal(true);
    send(SDL_EVENT_MOUSE_BUTTON_DOWN);
    send(SDL_EVENT_MOUSE_BUTTON_UP);
    expect_true(panel->clicks == 2 && button->getModal(), "a click must preserve a button's explicit modality");
}

void testWidgetSearchAndCallbackSnapshots() {
    auto gui = std::make_shared<WindowlessModalTestGui>();
    auto parent = std::make_shared<CGameGraphicsObject>();
    auto inner = std::make_shared<CGameGraphicsObject>();
    auto leaf = std::make_shared<CGameGraphicsObject>();
    parent->setName("container");
    inner->setName("container");
    leaf->setName("leaf");
    gui->pushChild(parent);
    parent->addChild(inner);
    inner->addChild(leaf);
    const auto container = [](const auto &widget) { return widget->getName() == "container"; };
    expect_true(leaf->findAncestor(container) == inner && inner->findAncestor(container) == parent &&
                    !parent->findAncestor(container),
                "ancestor search must skip self and select the nearest matching name");
    expect_true(gui->findChildIf(container) == inner && gui->findChild(leaf->getType()) == leaf &&
                    gui->findChild(parent) == parent && !leaf->findChild(leaf),
                "predicate, type and instance lookup must preserve descendant-first matching");
    parent->removeChild(inner);
    expect_true(!gui->findChild(leaf) && !inner->findAncestor(container) && leaf->findAncestor(container) == inner,
                "detached trees must stop at their own root");

    std::vector<int> calls;
    const auto always = [](auto, auto, auto) { return true; };
    parent->registerEventCallback(always, [&](auto, auto self, auto) {
        calls.push_back(1);
        if (calls.size() == 1) {
            self->registerEventCallback(always, [&](auto, auto, auto) {
                calls.push_back(3);
                return true;
            });
        }
        return false;
    });
    bool handled = false;
    parent->registerEventCallback(always, [&](auto, auto, auto) {
        calls.push_back(2);
        return handled;
    });
    SDL_Event event{};
    event.type = SDL_EVENT_USER;
    gui->event(&event);
    expect_true(calls == std::vector<int>{1, 2}, "a callback added during dispatch waits for the next event");
    gui->event(&event);
    handled = true;
    gui->event(&event);
    expect_true(calls == std::vector<int>{1, 2, 1, 2, 3, 1, 2}, "the first handled callback stops delivery");
}

void test_panel_event_callbacks_stop_after_close() {
    SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");

    auto gui = std::make_shared<CGui>();
    auto panel = std::make_shared<CGamePanel>();
    gui->pushChild(panel);

    int first_callback_count = 0;
    int second_callback_count = 0;
    auto always = [](std::shared_ptr<CGui>, std::shared_ptr<CGameGraphicsObject>, SDL_Event *) { return true; };

    panel->registerEventCallback(
        always, [&first_callback_count](std::shared_ptr<CGui>, std::shared_ptr<CGameGraphicsObject> self, SDL_Event *) {
            ++first_callback_count;
            if (auto panel = vstd::cast<CGamePanel>(self)) {
                panel->close();
            }
            return false;
        });
    panel->registerEventCallback(
        always, [&second_callback_count](std::shared_ptr<CGui>, std::shared_ptr<CGameGraphicsObject>, SDL_Event *) {
            ++second_callback_count;
            return false;
        });

    SDL_Event event{};
    event.type = SDL_EVENT_MOUSE_BUTTON_DOWN;
    event.button.button = SDL_BUTTON_LEFT;
    gui->event(&event);

    expect_true(first_callback_count == 1, "first callback should close the panel during event dispatch");
    expect_true(second_callback_count == 0, "detached panel should not receive later event callbacks");
    expect_true(!gui->findChild(panel), "closed panel should be detached from the GUI");
}

void test_loader_gui_sessions_shutdown_stale_callbacks() {
    SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");

    auto firstGame = create_loader_gui_game();
    CGameLoader::loadGui(firstGame);
    auto firstGui = firstGame->getGui();
    expect_true(firstGui && firstGame->getContext()->getGui() == firstGui,
                "GUI attachment must be visible to the owning game context");
    auto firstContext = firstGame->getContext();
    expect_true(firstGui != nullptr, "first loader GUI session should create a GUI");

    auto firstRecorder = attach_mouse_recorder(firstGui);
    int firstRenderCount = 0;
    firstGui->pushChild(std::make_shared<CountingRenderObject>(firstRenderCount));

    firstContext->shutdown();
    expect_true(!firstContext->isActive(), "first context should be inactive after explicit shutdown");
    expect_true(firstGame->getGui() == nullptr, "first shutdown should detach the game GUI");
    expect_true(!firstGame->getContext()->getGui(), "a closed context must release its GUI");
    expect_true(firstGui->getChildren().empty(), "first shutdown should clear GUI children");
    drain_event_loop();
    expect_true(firstRecorder->button_count == 0, "first shutdown should prevent stale event dispatch");
    expect_true(firstRenderCount == 0, "first shutdown should prevent stale frame rendering");

    auto secondGame = create_loader_gui_game();
    CGameLoader::loadGui(secondGame);
    auto secondGui = secondGame->getGui();
    auto secondContext = secondGame->getContext();
    expect_true(secondGui != nullptr, "second loader GUI session should create a GUI");

    auto secondRecorder = attach_mouse_recorder(secondGui);
    int secondRenderCount = 0;
    secondGui->pushChild(std::make_shared<CountingRenderObject>(secondRenderCount));

    SDL_Event event{};
    event.type = SDL_EVENT_MOUSE_BUTTON_DOWN;
    event.button.button = SDL_BUTTON_LEFT;
    event.button.x = 35;
    event.button.y = 55;
    SDL_PushEvent(&event);
    drain_event_loop();

    expect_true(firstRecorder->button_count == 0, "second session events should not reach the first GUI");
    expect_true(secondRecorder->button_count == 1, "second session should receive one event-loop dispatch");
    expect_true(secondRenderCount > 0, "second active GUI should render through its event-loop callback");

    secondContext->shutdown();
    expect_true(!secondContext->isActive(), "second context should be inactive after explicit shutdown");
    const int renderCountAfterShutdown = secondRenderCount;
    drain_event_loop();
    expect_true(secondRecorder->button_count == 1, "second shutdown should stop later event dispatch");
    expect_true(secondRenderCount == renderCountAfterShutdown, "second shutdown should stop later frame rendering");

    int directRenderCount = 0;
    int directEventCount = 0;
    CTypes::register_type_metadata<CountingGui, CGui, CGameGraphicsObject, CGameObject>();
    auto directShutdownGame = create_loader_gui_game("CountingGui");
    directShutdownGame->getObjectHandler()->registerType(
        "CountingGui", [&directRenderCount]() { return std::make_shared<CountingGui>(directRenderCount); });
    CGameLoader::loadGui(directShutdownGame);
    auto directShutdownGui = vstd::cast<CountingGui>(directShutdownGame->getGui());
    expect_true(directShutdownGui != nullptr, "direct shutdown test should load a counting GUI");
    expect_true(directShutdownGame->getContext()->isActive(),
                "direct GUI shutdown should leave the game context active before the shutdown");

    directShutdownGui->registerEventCallback(
        [](std::shared_ptr<CGui>, std::shared_ptr<CGameGraphicsObject>, SDL_Event *) { return true; },
        [&directEventCount](std::shared_ptr<CGui>, std::shared_ptr<CGameGraphicsObject>, SDL_Event *) {
            ++directEventCount;
            return true;
        });
    directShutdownGui->shutdown();
    expect_true(!directShutdownGui->isActive(), "direct GUI shutdown should mark the GUI inactive");
    expect_true(directShutdownGame->getGui() == directShutdownGui,
                "direct GUI shutdown should leave the game GUI pointer intact for stale callback coverage");

    SDL_Event staleEvent{};
    staleEvent.type = SDL_EVENT_MOUSE_BUTTON_DOWN;
    staleEvent.button.button = SDL_BUTTON_LEFT;
    staleEvent.button.x = 35;
    staleEvent.button.y = 55;
    SDL_PushEvent(&staleEvent);
    drain_event_loop();

    expect_true(directRenderCount == 0, "direct GUI shutdown should prevent stale frame rendering");
    expect_true(directEventCount == 0, "direct GUI shutdown should prevent stale root event dispatch");
}

void test_gui_routes_mouse_motion_to_target_child() {
    SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");

    auto gui = std::make_shared<CGui>();
    auto recorder = attach_mouse_recorder(gui);

    SDL_Event event{};
    event.type = SDL_EVENT_MOUSE_MOTION;
    event.motion.x = 35;
    event.motion.y = 55;
    event.motion.xrel = 4;
    event.motion.yrel = -3;

    expect_true(gui->event(&event), "mouse motion over a child should be consumed by that child");
    expect_true(recorder->motion_count == 1, "mouse motion should be routed to the child handler");
    expect_true(recorder->last_type == SDL_EVENT_MOUSE_MOTION,
                "mouse motion handler should receive the SDL event type");
    expect_true(recorder->last_x == 25 && recorder->last_y == 35,
                "mouse motion coordinates should be relative to the child layout");
    expect_true(recorder->last_xrel == 4 && recorder->last_yrel == -3,
                "mouse motion relative deltas should be preserved");
}

void testModalInterruptsBackgroundDragAndTextSearch() {
    SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");
    auto gui = std::make_shared<CGui>();
    auto source = attach_mouse_recorder(gui);
    auto search = std::make_shared<CListView>();
    search->setLayout(fixed_layout(0, 0, 100, 100));
    search->setSearchable(true);
    gui->pushChild(search);
    gui->focusWidget(search);
    expect_true(search->keyboardEvent(gui, SDL_EVENT_KEY_DOWN, SDLK_SLASH) && search->isSearching(),
                "the underlying search must be listening before the modal opens");
    gui->startDragSession(source, std::make_shared<CGameObject>(), 3, 20, 30);
    gui->capturePointer(source);
    auto modal = attach_mouse_recorder(gui);
    modal->setModal(true);

    SDL_Event text{};
    text.type = SDL_EVENT_TEXT_INPUT;
    text.text.text = "m";
    expect_true(gui->event(&text) && search->getViewState().query.empty(),
                "text must not enter the background search while a modal is visible");
    SDL_Event motion{};
    motion.type = SDL_EVENT_MOUSE_MOTION;
    motion.motion.x = 40;
    motion.motion.y = 50;
    expect_true(gui->event(&motion) && source->motion_count == 0 && modal->motion_count == 1 &&
                    !gui->hasPointerCapture() && !gui->hasDragSession(),
                "a modal must interrupt the previous drag and receive its own motion once");
    gui->capturePointer(modal);
    motion.motion.x = 300;
    expect_true(gui->event(&motion) && modal->motion_count == 2 && gui->isPointerCapturedBy(modal),
                "a modal may still capture its own pointer outside the panel");
    gui->removeChild(modal);
    expect_true(gui->event(&text) && search->getViewState().query == "m",
                "a still-focused search can accept text again after the modal closes");
}

void test_gui_routes_mouse_button_up_without_drag_to_target_child() {
    SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");

    auto gui = std::make_shared<CGui>();
    auto recorder = attach_mouse_recorder(gui);

    SDL_Event event{};
    event.type = SDL_EVENT_MOUSE_BUTTON_UP;
    event.button.button = SDL_BUTTON_LEFT;
    event.button.x = 35;
    event.button.y = 55;

    expect_true(gui->event(&event), "mouse button up without a drag should use normal hit testing");
    expect_true(recorder->button_count == 1, "mouse button up should be routed to the target child");
    expect_true(recorder->last_type == SDL_EVENT_MOUSE_BUTTON_UP,
                "mouse button handler should receive the SDL event type");
    expect_true(recorder->last_button == SDL_BUTTON_LEFT, "mouse button handler should receive the SDL button");
    expect_true(recorder->last_x == 25 && recorder->last_y == 35,
                "mouse button coordinates should be relative to the child layout");
}

void test_gui_routes_mouse_wheel_to_target_child() {
    SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");

    auto gui = std::make_shared<CGui>();
    auto recorder = attach_mouse_recorder(gui);

    SDL_Event event{};
    event.type = SDL_EVENT_MOUSE_WHEEL;
    event.wheel.x = -1;
    event.wheel.integer_x = -1;
    event.wheel.y = 2;
    event.wheel.integer_y = 2;
    event.wheel.mouse_x = 40;
    event.wheel.mouse_y = 70;

    expect_true(gui->event(&event), "mouse wheel over a child should be consumed by that child");
    expect_true(recorder->wheel_count == 1, "mouse wheel should be routed to the child handler");
    expect_true(recorder->last_type == SDL_EVENT_MOUSE_WHEEL, "mouse wheel handler should receive the SDL event type");
    expect_true(recorder->last_wheel_x == -1 && recorder->last_wheel_y == 2, "mouse wheel deltas should be preserved");
    expect_true(recorder->last_x == 30 && recorder->last_y == 50,
                "mouse wheel coordinates should be relative to the child layout");
}

void test_gui_routes_window_leave_as_mouse_cancel() {
    SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");

    auto gui = std::make_shared<CGui>();
    auto recorder = attach_mouse_recorder(gui);

    SDL_Event event{};
    event.type = SDL_EVENT_WINDOW_MOUSE_LEAVE;

    expect_true(gui->event(&event), "window leave should be consumed by a child cancel handler");
    expect_true(recorder->cancel_count == 1, "window leave should be routed as mouse cancellation");
    expect_true(recorder->last_type == SDL_EVENT_WINDOW_MOUSE_LEAVE,
                "mouse cancel handler should receive the SDL event type");
}

void test_gui_pointer_capture_routes_drag_release_and_clears_session() {
    SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");

    auto gui = std::make_shared<CGui>();
    auto source = attach_mouse_recorder(gui);
    auto target = attach_drop_target_recorder(gui);
    auto payload = std::make_shared<CGameObject>();

    gui->startDragSession(source, payload, 7, 20, 30);
    gui->capturePointer(source);

    SDL_Event motion{};
    motion.type = SDL_EVENT_MOUSE_MOTION;
    motion.motion.x = 220;
    motion.motion.y = 55;
    motion.motion.xrel = 200;
    motion.motion.yrel = 25;

    expect_true(gui->event(&motion), "captured mouse motion outside the source should be consumed");
    expect_true(source->motion_count == 1, "captured source should receive motion outside its rectangle");
    expect_true(target->motion_count == 0, "motion should not be rerouted to the hovered target during capture");
    expect_true(gui->hasDragSession(), "drag session should remain active during captured motion");
    expect_true(gui->hasPointerCapture(), "pointer capture should remain active during captured motion");

    SDL_Event button_up{};
    button_up.type = SDL_EVENT_MOUSE_BUTTON_UP;
    button_up.button.button = SDL_BUTTON_LEFT;
    button_up.button.x = 220;
    button_up.button.y = 55;

    expect_true(gui->event(&button_up), "drop over target should be consumed");
    expect_true(target->button_count == 1, "drop target should receive the release under the pointer");
    expect_true(source->button_count == 1, "captured source should also receive the release");
    expect_true(!gui->hasDragSession(), "drop should clear the drag session");
    expect_true(!gui->hasPointerCapture(), "drop should clear pointer capture");
}

void test_gui_pointer_capture_does_not_duplicate_same_source_release() {
    SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");

    auto gui = std::make_shared<CGui>();
    auto source = attach_mouse_recorder(gui);

    gui->startDragSession(source, std::make_shared<CGameObject>(), 7, 20, 30);
    gui->capturePointer(source);

    SDL_Event motion{};
    motion.type = SDL_EVENT_MOUSE_MOTION;
    motion.motion.x = 36;
    motion.motion.y = 56;
    motion.motion.xrel = 1;
    motion.motion.yrel = 1;

    expect_true(gui->event(&motion), "same-source jitter motion should be captured");

    SDL_Event button_up{};
    button_up.type = SDL_EVENT_MOUSE_BUTTON_UP;
    button_up.button.button = SDL_BUTTON_LEFT;
    button_up.button.x = 36;
    button_up.button.y = 56;

    expect_true(gui->event(&button_up), "same-source release should be handled");
    expect_true(source->button_count == 1, "same-source release should not be dispatched twice");
    expect_true(!gui->hasDragSession(), "same-source release should clear the drag session");
    expect_true(!gui->hasPointerCapture(), "same-source release should clear pointer capture");
}

void test_gui_pointer_capture_clears_when_captured_widget_is_removed() {
    SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");

    auto gui = std::make_shared<CGui>();
    auto source = attach_mouse_recorder(gui);

    gui->startDragSession(source, std::make_shared<CGameObject>(), 3, 20, 30);
    gui->capturePointer(source);
    gui->removeChild(source);

    expect_true(!gui->hasDragSession(), "removing the captured widget should clear the drag session");
    expect_true(!gui->hasPointerCapture(), "removing the captured widget should clear pointer capture");
}

void test_render_traversal_stops_after_detach() {
    SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");

    auto gui = std::make_shared<CGui>();
    auto parent = std::make_shared<ClosingRenderObject>();
    int child_render_count = 0;
    auto child = std::make_shared<CountingRenderObject>(child_render_count);

    parent->addChild(child);
    gui->pushChild(parent);
    gui->render(0);

    expect_true(!gui->findChild(parent), "rendering parent should detach itself from the GUI");
    expect_true(child_render_count == 0, "children of a detached render object should fail closed");
}

void test_texture_cache_without_gui_fails_closed() {
    auto cache = std::make_shared<CTextureCache>();
    expect_true(cache->getTexture("images/panel") == nullptr, "texture cache without GUI should return null");
}

struct NearestTileTextureFixture {
    std::shared_ptr<CGui> gui;
    std::shared_ptr<CGame> game;
    NearestTileTextureFixture() {
        SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
        SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");
        gui = std::make_shared<CGui>();
        game = create_gui_game(gui);
    }

    ~NearestTileTextureFixture() { game->getContext()->shutdown(); }
};

void clearTilePixels(const std::shared_ptr<CGui> &gui) {
    auto renderer = gui->getRenderer();
    SDL_SetRenderDrawColor(renderer, 59, 71, 83, 255);
    expect_true(SDL_RenderClear(renderer), "tile parity must clear a known nonblack background");
}

std::vector<Uint32> readTilePixels(const std::shared_ptr<CGui> &gui) {
    const SDL_Rect sample{0, 0, 96, 96};
    std::vector<Uint32> pixels(sample.w * sample.h);
    expect_true(
        readTestPixels(gui->getRenderer(), &sample, SDL_PIXELFORMAT_ARGB8888, pixels.data(), sample.w * sizeof(Uint32)),
        "tile parity must read all pixels from the isolated software renderer");
    return pixels;
}

std::vector<Uint32> renderTilePixels(const std::shared_ptr<CGui> &gui, SDL_Texture *texture, const SDL_Rect &target) {
    clearTilePixels(gui);
    expect_true(gui->getRenderContext().copy(texture, nullptr, target), "tile parity must render its texture");
    return readTilePixels(gui);
}

void testEmptyAndUnresolvedAnimationRendering() {
    NearestTileTextureFixture fixture;
    auto handler = fixture.game->getObjectHandler();
    handler->registerType("CAnimation", [] { return std::make_shared<CAnimation>(); });
    handler->registerType("CStaticAnimation", [] { return std::make_shared<CStaticAnimation>(); });
    auto object = std::make_shared<CGameObject>();
    object->setGame(fixture.game);
    auto target = CUtil::rect(12, 14, 56, 56);
    clearTilePixels(fixture.gui);
    const auto background = readTilePixels(fixture.gui);
    auto render = [&](const std::string &name) {
        clearTilePixels(fixture.gui);
        object->setAnimation(name);
        auto animation = CAnimationProvider::getAnimation(fixture.game, object);
        expect_true(animation != nullptr, "a registered animation type must be constructible");
        if (animation) {
            animation->renderObject(fixture.gui, target, 0);
        }
        return readTilePixels(fixture.gui);
    };
    expect_true(render("") == background, "intentionally invisible objects must draw nothing");
    const auto missing = render("images/no-such-animation-in-fixture");
    expect_true(missing != background, "a nonempty missing asset needs a visible fallback");
    const auto sprite = render("images/tiles/grass");
    expect_true(sprite != missing && sprite != background, "valid images must be drawn as sprites");
    expect_true(fixture.gui->getTextureCache()->getTextureLoadCountForTesting() == 1,
                "blank and missing sprites must not cause image decodes");
}

void testMapTextureScopeFollowsTheActiveMap() {
    NearestTileTextureFixture fixture;
    const auto cache = fixture.gui->getTextureCache();
    const auto provider = fixture.game->getResourcesProvider();
    const auto nonce = std::to_string(std::chrono::steady_clock::now().time_since_epoch().count());
    const auto root = std::filesystem::temp_directory_path() / ("game-textures-" + nonce);
    expect_true(std::filesystem::create_directory(root), "texture test needs an independent temporary directory");
    const CScopeExit cleanup([&] {
        std::error_code error;
        std::filesystem::remove_all(root, error);
    });
    const std::string name = "map-tile-" + nonce;
    for (const auto &[scope, tile] : {std::pair{"a", "grass"}, std::pair{"b", "swamp"}}) {
        const auto dir = root / scope;
        std::filesystem::create_directory(dir);
        std::filesystem::copy_file(provider->getPath(std::string("images/tiles/") + tile + ".png"),
                                   dir / (name + ".png"));
        provider->addScopedRoot(scope, dir.string());
    }

    const SDL_Rect target{11, 17, 50, 50};
    auto global = cache->getTexture("images/tiles/grass");
    const auto grass = renderTilePixels(fixture.gui, global, target);
    const auto swamp = renderTilePixels(fixture.gui, cache->getTexture("images/tiles/swamp"), target);
    expect_true(grass != swamp, "map-local texture fixtures must have visibly different pixels");
    const auto show = [&](const std::string &scope, const auto &expected) {
        auto map = std::make_shared<CMap>();
        map->setGame(fixture.game);
        map->setMapName(scope);
        fixture.game->setMap(map);
        auto tile = cache->getTileTexture(name, target);
        expect_true(tile && renderTilePixels(fixture.gui, tile, target) == expected,
                    "a tile must use the active map's pixels even after caching the same name elsewhere");
        auto original = cache->getTexture(name);
        expect_true(original && renderTilePixels(fixture.gui, original, target) == expected,
                    "unscaled textures must also follow active map changes");
        const auto loads = cache->getTextureLoadCountForTesting();
        const auto builds = cache->getTileTextureBuildCountForTesting();
        for (int repeat = 0; repeat < 16; ++repeat) {
            provider->setActiveScope(scope);
            expect_true(cache->getTexture(name + ".png") == original && cache->getTileTexture(name, target) == tile,
                        "selecting the same map must keep both texture variants warm");
        }
        expect_true(cache->getTexture("images/tiles/grass") == global &&
                        cache->getTextureLoadCountForTesting() == loads &&
                        cache->getTileTextureBuildCountForTesting() == builds,
                    "scope changes must preserve global assets and warm frames must do no extra decoding or scaling");
    };
    show("a", grass);
    show("b", swamp);
    show("a", grass);
    fixture.game->setMap(nullptr);
    expect_true(!cache->getTexture(name) && !cache->getTileTexture(name, target),
                "leaving a map must hide its local textures");
    show("b", swamp);
    provider->releaseScopedRoot("b");
    provider->addScopedRoot("b", (root / "a").string());
    show("b", grass);
}

void testTileTextureCacheReusesOneVariantAndRejectsUnsafeCopies() {
    NearestTileTextureFixture fixture;
    auto cache = fixture.gui->getTextureCache();
    auto renderer = fixture.gui->getRenderer();
    SDL_Rect target{11, 17, 50, 50};
    auto scaled = cache->getTileTexture("images/tiles/grass", target);
    int width = 0, height = 0;
    expect_true(scaled && fn::sdl::queryTextureSize(scaled, width, height) && width == 50 && height == 50,
                "the first eligible tile must retain only its target-size texture");
    expect_true(cache->getTextureLoadCountForTesting() == 1 && cache->getTileTextureBuildCountForTesting() == 1,
                "a scaled-only first request must decode once without loading a full-size fallback texture");
    for (int frame = 0; frame < 20; ++frame) {
        expect_true(cache->getTileTexture("images/tiles/grass.png", target) == scaled,
                    "warm tile frames and extension aliases must reuse the same scaled texture");
    }
    expect_true(cache->getTextureLoadCountForTesting() == 1, "warm tile frames must never reload their PNG");
    for (int extent : {32, 64, 50}) {
        target.w = target.h = extent;
        expect_true(cache->getTileTexture("images/tiles/grass", target) != nullptr,
                    "zooming must replace the retained tile variant");
        expect_true(cache->getTileTextureEntryCountForTesting() == 1,
                    "zoom changes must retain exactly one scaled extent per resource path");
    }
    expect_true(cache->getTileTextureBuildCountForTesting() == 4, "each changed zoom extent must rebuild exactly once");
    auto original = cache->getTexture("images/tiles/grass");
    expect_true(original && fn::sdl::queryTextureSize(original, width, height) && width == 1024,
                "fallback requests must retain the original terrain resolution");
    SDL_SetTextureScaleMode(original, SDL_SCALEMODE_LINEAR);
    expect_true(cache->getTileTexture("images/tiles/grass", target) == original,
                "an original texture's linear scale mode must bypass prescaling");
    SDL_SetTextureScaleMode(original, SDL_SCALEMODE_NEAREST);
    SDL_SetTextureColorMod(original, 128, 192, 64);
    expect_true(cache->getTileTexture("images/tiles/grass", target) == original,
                "a directly modified original texture must preserve its renderer state");
    SDL_SetTextureColorMod(original, 255, 255, 255);
    expect_true(cache->getTileTexture("images/tiles/grass", SDL_Rect{-7, -9, 50, 50}) == original,
                "partially offscreen destinations must use the original scaling and clipping path");
    const SDL_Rect clip{9, 13, 61, 53};
    SDL_SetRenderClipRect(renderer, &clip);
    expect_true(cache->getTileTexture("images/tiles/grass", target) == original,
                "a clip cutting through a tile must use the original texture");
    SDL_SetRenderClipRect(renderer, nullptr);
    SDL_SetRenderScale(renderer, 2, 2);
    expect_true(cache->getTileTexture("images/tiles/grass", target) == original,
                "renderer scaling must bypass tile prescaling");
    SDL_SetRenderScale(renderer, 1, 1);
    SDL_SetTextureScaleMode(original, SDL_SCALEMODE_LINEAR);
    expect_true(cache->getTileTexture("images/tiles/grass", target) == original,
                "non-nearest texture filtering must bypass tile prescaling");
    SDL_SetTextureScaleMode(original, SDL_SCALEMODE_NEAREST);
    for (const SDL_Rect unsafe : {SDL_Rect{0, 0, 0, 50}, SDL_Rect{0, 0, 513, 50}, SDL_Rect{0, 0, 50, -1}}) {
        expect_true(cache->getTileTexture("images/tiles/grass", unsafe) == original,
                    "invalid or oversized extents must bypass tile prescaling");
    }

    const auto beforeRejection = cache->getTextureLoadCountForTesting();
    auto partialAlpha = cache->getTileTexture("images/tiles/swamp", target);
    expect_true(partialAlpha && fn::sdl::queryTextureSize(partialAlpha, width, height) && width == 1024,
                "partial-alpha terrain must retain the original renderer blend path");
    for (int extent : {32, 50, 64, 50}) {
        expect_true(cache->getTileTexture("images/tiles/swamp", SDL_Rect{11, 17, extent, extent}) == partialAlpha,
                    "negative alpha eligibility must reuse the original across every zoom");
    }
    expect_true(cache->getTextureLoadCountForTesting() == beforeRejection + 1 &&
                    cache->getTileTextureBuildCountForTesting() == 4 &&
                    cache->getTileTextureEntryCountForTesting() == 2,
                "rejected alpha must decode once and occupy one bounded eligibility entry");

    fixture.game->getContext()->shutdown();
    SDL_ClearError();
    expect_true(cache->getTileTexture("images/tiles/grass", target) == nullptr &&
                    cache->getTileTextureEntryCountForTesting() == 0,
                "renderer shutdown must clear retained tile variants and fail closed");
    expect_true(std::string(SDL_GetError()).empty(), "expired tile variants must never destroy freed SDL textures");
}

void testTileTexturePixelsMatchOriginalAcrossZoomClippingAndCameraOffsets() {
    NearestTileTextureFixture fixture;
    auto cache = fixture.gui->getTextureCache();
    auto renderer = fixture.gui->getRenderer();
    for (const auto path : {"images/tiles/grass", "images/tiles/swamp"}) {
        auto original = cache->getTexture(path);
        expect_true(original != nullptr, "tile parity must load the shipped terrain texture");
        if (!original) {
            continue;
        }
        for (const SDL_Rect viewport : {SDL_Rect{0, 0, 96, 96}, SDL_Rect{7, 9, 88, 87}}) {
            SDL_SetRenderViewport(renderer, &viewport);
            for (int extent : {32, 50, 64}) {
                for (const SDL_Point position : {SDL_Point{11, 17}, SDL_Point{-7, -9}, SDL_Point{79, 81}}) {
                    const SDL_Rect target{position.x, position.y, extent, extent};
                    for (bool clipped : {false, true}) {
                        const SDL_Rect clip{9, 13, 61, 53};
                        SDL_SetRenderClipRect(renderer, clipped ? &clip : nullptr);
                        auto tile = cache->getTileTexture(path, target);
                        expect_true(tile != nullptr, "every tile parity case must retain a valid texture");
                        if (tile) {
                            const auto legacyPixels = renderTilePixels(fixture.gui, original, target);
                            expect_true(renderTilePixels(fixture.gui, tile, target) == legacyPixels,
                                        "tile prescaling or fallback must match every legacy pixel exactly");
                        }
                    }
                }
            }
        }
    }
    SDL_SetRenderClipRect(renderer, nullptr);
    SDL_SetRenderViewport(renderer, nullptr);
}

fn::sdl::SurfacePtr makeTileAlphaPattern(bool partialAlpha) {
    auto surface = fn::sdl::SurfacePtr(SDL_CreateSurface(257, 257, SDL_PIXELFORMAT_RGBA32));
    if (!surface) {
        return nullptr;
    }
    constexpr Uint8 alphas[] = {0, 1, 127, 128, 254, 255};
    for (int y = 0; y < surface->h; ++y) {
        for (int x = 0; x < surface->w; ++x) {
            const Uint8 alpha = partialAlpha ? alphas[(x + 3 * y) % 6] : ((x + 3 * y) % 2 ? 255 : 0);
            CTextureUtil::setPixelColor(
                surface.get(), x, y,
                {Uint8((x * 29 + y * 13) % 256), Uint8((x * 11 + y * 41) % 256), Uint8((x * 3 + y * 7) % 256), alpha});
        }
    }
    return surface;
}

void testTileTextureScalingPreservesBinaryAlphaAndRejectsPartialAlpha() {
    NearestTileTextureFixture fixture;
    for (bool partialAlpha : {false, true}) {
        auto original = CTextureUtil::calculateAlpha(fixture.gui->getRenderer(), makeTileAlphaPattern(partialAlpha));
        for (int extent : {32, 50, 64}) {
            bool scaleSafe = false;
            auto candidate = CTextureUtil::calculateAlpha(
                fixture.gui->getRenderer(), makeTileAlphaPattern(partialAlpha), extent, extent, &scaleSafe);
            expect_true(original && candidate && scaleSafe == !partialAlpha,
                        "only processed alpha values zero and 255 may use the prescaled blend path");
            if (original && candidate) {
                const SDL_Rect target{11, 17, extent, extent};
                expect_true(renderTilePixels(fixture.gui, original.get(), target) ==
                                renderTilePixels(fixture.gui, candidate.get(), target),
                            "binary alpha and rejected partial alpha must preserve exact nonblack-background pixels");
            }
        }
    }
}

void testStaticAnimationPrescalesOnlyUnmodifiedTerrain() {
    NearestTileTextureFixture fixture;
    auto cache = fixture.gui->getTextureCache();
    auto actor = std::make_shared<CCreature>();
    actor->setAnimation("images/tiles/grass");
    auto tile = std::make_shared<CTile>();
    tile->setAnimation("images/tiles/grass");
    auto animation = std::make_shared<CStaticAnimation>();
    auto target = CUtil::rect(11, 17, 50, 50);
    animation->setObject(actor);
    animation->renderObject(fixture.gui, target, 0);
    expect_true(cache->getTileTextureBuildCountForTesting() == 0,
                "ordinary actor sprites must retain their original textures");
    animation->setObject(tile);
    animation->renderObject(fixture.gui, target, 0);
    expect_true(cache->getTileTextureBuildCountForTesting() == 1,
                "an unmodified terrain tile must opt into prescaling");
    animation->setRotation(90);
    target->w = target->h = 32;
    animation->renderObject(fixture.gui, target, 0);
    animation->setRotation(0);
    auto shared = cache->getTexture("images/tiles/grass");
    SDL_SetTextureColorMod(shared, 90, 160, 120);
    SDL_SetTextureAlphaMod(shared, 157);
    const auto previous = renderTilePixels(fixture.gui, shared, *target);
    animation->setColorMod(128, 192, 64, 127);
    clearTilePixels(fixture.gui);
    animation->renderObject(fixture.gui, target, 0);
    expect_true(readTilePixels(fixture.gui) != previous, "a tinted draw must temporarily use the requested modulation");
    expect_true(renderTilePixels(fixture.gui, shared, *target) == previous,
                "a tinted draw must restore the shared texture's previous RGB and alpha");
    SDL_SetTextureColorMod(shared, 255, 255, 255);
    SDL_SetTextureAlphaMod(shared, 255);
    expect_true(cache->getTileTextureBuildCountForTesting() == 1,
                "rotated and color-modified terrain must bypass prescaling");
    animation->clearColorMod();
    animation->renderObject(fixture.gui, target, 0);
    expect_true(cache->getTileTextureBuildCountForTesting() == 2,
                "clearing tile modifiers must restore eligible target-size caching");
}

void testTerrainProxyRendersWorldCellOrientation() {
    NearestTileTextureFixture fixture;
    const auto &gui = fixture.gui;
    const auto &game = fixture.game;
    type_registration::registerGuiAnimationTypes();
    for (const auto &[name, builder] : *CTypes::builders())
        game->getObjectHandler()->registerType(name, builder);
    const auto map = game->getMap();
    map->setTerrainRotationVariation(true);
    map->setXBounds({{0, 7}});
    map->setWrapX({{0, 1}});
    for (int x = 0; x < 8; ++x) {
        auto tile = std::make_shared<CTile>();
        tile->setGame(game);
        tile->setTileType(x == 2 ? "road" : "grass");
        tile->setAnimation("images/tiles/grass");
        tile->setCanStep(true);
        map->addTile(tile, x, 0, 0);
    }
    auto player = std::make_shared<CPlayer>();
    player->setGame(game);
    player->setBaseStats(player_stats());
    map->setPlayer(player);
    auto otherMap = std::make_shared<CMap>();
    otherMap->setGame(game);
    otherMap->setTiles({map->getTile(3, 0, 0)});

    auto world = std::make_shared<CMapGraphicsObject>();
    auto target = CUtil::rect(11, 17, 50, 50);
    auto original = gui->getTextureCache()->getTexture("images/tiles/grass");
    auto &context = gui->getRenderContext();
    std::shared_ptr<CStaticAnimation> reused;
    auto checkPixels = [&](int expectedRotation) {
        clearTilePixels(gui);
        reused->renderObject(gui, target, 0);
        const auto actual = readTilePixels(gui);
        clearTilePixels(gui);
        expect_true(context.copyEx(original, nullptr, *target, expectedRotation, nullptr, SDL_FLIP_NONE),
                    "the full-size terrain reference must draw");
        expect_true(actual == readTilePixels(gui), "map proxy pixels must match the expected rotation of the source");
    };
    auto check = [&](int cameraX, int expectedRotation) {
        player->setPosX(cameraX);
        const auto objects = world->getProxiedObjects(gui, gui->getTileCountX() / 2 + 2, gui->getTileCountY() / 2 + 1);
        auto proxy = objects.empty() ? nullptr : std::dynamic_pointer_cast<CStaticAnimation>(objects.front());
        expect_true(proxy && (!reused || proxy == reused), "camera movement must rebind the same terrain proxy");
        if (!proxy)
            return;
        reused = proxy;
        checkPixels(expectedRotation);
    };
    check(2, 90); // Shared grass at x=3 belongs to a second, unrotated map.
    check(1, 0);  // Road resets the reused proxy.
    check(0, 180);
    check(3, 270);
    check(7, 0); // Raw x=8 wraps to x=0.
    const auto authored = std::dynamic_pointer_cast<CStaticAnimation>(map->getTile(4, 0, 0)->getGraphicsObject());
    expect_true(authored != nullptr, "explicit rotation control requires a static terrain sprite");
    if (authored) {
        authored->setRotation(90);
        check(3, 90);
        authored->setRotation(0);
        check(3, 270);
    }
    map->setTerrainRotationVariation(false);
    check(3, 0);
    if (!reused)
        return;
    const auto builds = gui->getTextureCache()->getTileTextureBuildCountForTesting();
    target->w = target->h = 31;
    reused->setTerrainRotation(45);
    checkPixels(45);
    expect_true(gui->getTextureCache()->getTileTextureBuildCountForTesting() == builds,
                "non-quarter turns must retain full-size texture sampling");
    player->setAnimation("images/tiles/grass");
    reused->setObject(player);
    reused->setTerrainRotation(90);
    checkPixels(0);
}

void testShippedSpriteTexturesLoadAndRenderWithinSizeLimit() {
    SDL_SetHintWithPriority(SDL_HINT_VIDEO_DRIVER, "dummy", SDL_HINT_OVERRIDE);
    SDL_SetHintWithPriority(SDL_HINT_RENDER_DRIVER, "software", SDL_HINT_OVERRIDE);
    if ((SDL_WasInit(SDL_INIT_VIDEO) & SDL_INIT_VIDEO) == 0) {
        expect_true(SDL_Init(SDL_INIT_VIDEO), "sprite texture regression must initialize isolated SDL video");
    }
    const auto driver = SDL_GetCurrentVideoDriver();
    const bool isolated = driver && std::string(driver) == "dummy";
    expect_true(isolated, "sprite texture regression must use SDL's dummy video driver");
    if (!isolated) {
        return;
    }

    auto gui = std::make_shared<CGui>();
    auto game = create_gui_game(gui);
    auto cache = gui->getTextureCache();
    auto renderer = gui->getRenderer();
    expect_true(isSoftwareRenderer(renderer), "sprite texture regression must render in software");
    const SDL_Rect target{0, 0, 64, 64};
    constexpr Uint32 background = 0x00ff00ff;
    for (const auto path : {"images/items/quest/holyRelic", "images/monsters/nightGaunt", "images/npc/elderMaren"}) {
        const std::string prefix = std::string(path) + ": ";
        auto texture = cache->getTexture(path);
        expect_true(texture != nullptr, (prefix + "shipped sprite must load through the real texture cache").c_str());
        if (!texture) {
            continue;
        }
        int width = 0, height = 0;
        expect_true(fn::sdl::queryTextureSize(texture, width, height),
                    (prefix + "loaded texture dimensions must be queryable").c_str());
        expect_true(width == 512 && height == 512, (prefix + "shipped sprite texture must be 512 by 512").c_str());
        SDL_SetRenderDrawColor(renderer, 255, 0, 255, 255);
        expect_true(SDL_RenderClear(renderer), "sprite texture regression must clear its software target");
        expect_true(gui->getRenderContext().copy(texture, nullptr, target),
                    (prefix + "shipped sprite must render successfully").c_str());
        std::vector<Uint32> pixels(target.w * target.h);
        const bool read =
            readTestPixels(renderer, &target, SDL_PIXELFORMAT_ARGB8888, pixels.data(), target.w * sizeof(Uint32));
        expect_true(read, (prefix + "rendered sprite must support pixel readback").c_str());
        if (!read) {
            continue;
        }
        bool visible_artwork = false;
        for (const auto pixel : pixels) {
            visible_artwork = visible_artwork || (pixel & 0x00ffffff) != background;
        }
        expect_true(visible_artwork, (prefix + "rendered sprite must contain visible artwork").c_str());
        expect_true((pixels.front() & 0x00ffffff) == background,
                    (prefix + "the sprite corner must preserve transparent background").c_str());
    }
    game->getContext()->shutdown();
}

void test_render_context_rejects_null_texture_and_copies_valid_texture() {
    SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");

    auto gui = std::make_shared<CGui>();
    auto &renderContext = gui->getRenderContext();
    renderContext.resetStats();

    SDL_Rect target = {2, 3, 4, 5};
    expect_true(!renderContext.copy(nullptr, nullptr, &target), "render context should reject null textures");

    const auto normalized = CRenderContext::normalizeTargetRect(SDL_Rect{10, 12, -3, -4});
    expect_true(normalized.x == 7 && normalized.y == 8 && normalized.w == 3 && normalized.h == 4,
                "render context should normalize negative target extents");

    auto surface = fn::sdl::SurfacePtr(SDL_SAFE(SDL_CreateSurface(2, 2, SDL_PIXELFORMAT_RGBA32)));
    expect_true(surface != nullptr, "render context smoke test should create an SDL surface");
    if (!surface) {
        return;
    }
    SDL_SAFE(fn::sdl::fillSurface(surface.get(), nullptr, SDL_Color{255, 0, 0, 255}));
    auto texture = fn::sdl::TexturePtr(SDL_SAFE(SDL_CreateTextureFromSurface(gui->getRenderer(), surface.get())));
    expect_true(texture != nullptr, "render context smoke test should create an SDL texture");
    if (!texture) {
        return;
    }

    SDL_Rect source = {0, 0, 2, 2};
    SDL_Rect clip = {0, 0, 8, 8};
    expect_true(renderContext.copy(texture.get(), &source, target, &clip), "render context should copy valid textures");

    const auto &stats = renderContext.getStats();
    expect_true(stats.attemptedCopies == 2, "render context should count attempted copies");
    expect_true(stats.successfulCopies == 1, "render context should count successful copies");
    expect_true(stats.skippedCopies == 1, "render context should count skipped copies");
    expect_true(stats.failedCopies == 0, "render context should not count failed copies for valid smoke path");
}

void test_render_context_copy_ex_rotates_and_tracks_stats() {
    SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");

    auto gui = std::make_shared<CGui>();
    auto &renderContext = gui->getRenderContext();
    renderContext.resetStats();

    // copyEx must fail closed on missing texture, exactly like copy().
    SDL_Rect target = {2, 3, 4, 5};
    expect_true(!renderContext.copyEx(nullptr, nullptr, &target, 90.0, nullptr, SDL_FLIP_NONE),
                "render context copyEx should reject null textures");

    auto surface = fn::sdl::SurfacePtr(SDL_SAFE(SDL_CreateSurface(2, 2, SDL_PIXELFORMAT_RGBA32)));
    expect_true(surface != nullptr, "render context copyEx smoke test should create an SDL surface");
    if (!surface) {
        return;
    }
    SDL_SAFE(fn::sdl::fillSurface(surface.get(), nullptr, SDL_Color{0, 255, 0, 255}));
    auto texture = fn::sdl::TexturePtr(SDL_SAFE(SDL_CreateTextureFromSurface(gui->getRenderer(), surface.get())));
    expect_true(texture != nullptr, "render context copyEx smoke test should create an SDL texture");
    if (!texture) {
        return;
    }

    // Negative extents must be normalized before reaching SDL, mirroring copy().
    SDL_Rect flippedTarget = {10, 12, -4, -5};
    SDL_Rect clip = {0, 0, 8, 8};
    expect_true(renderContext.copyEx(texture.get(), nullptr, &flippedTarget, 45.0, nullptr, SDL_FLIP_HORIZONTAL, &clip),
                "render context copyEx should rotate and copy valid textures");

    const auto &stats = renderContext.getStats();
    expect_true(stats.attemptedCopies == 2, "render context copyEx should count attempted copies");
    expect_true(stats.successfulCopies == 1, "render context copyEx should count successful copies");
    expect_true(stats.skippedCopies == 1, "render context copyEx should count skipped copies for null texture");
    expect_true(stats.failedCopies == 0, "render context copyEx should not count failed copies for valid smoke path");
}

void testEmptyTextMetricsDoNotLoadTexturesOrEvictValidEntries() {
    SDL_SetHintWithPriority(SDL_HINT_VIDEO_DRIVER, "dummy", SDL_HINT_OVERRIDE);
    SDL_SetHintWithPriority(SDL_HINT_RENDER_DRIVER, "software", SDL_HINT_OVERRIDE);
    if ((SDL_WasInit(SDL_INIT_VIDEO) & SDL_INIT_VIDEO) == 0)
        expect_true(SDL_Init(SDL_INIT_VIDEO), "empty text fixture must initialize isolated SDL video");
    const auto driver = SDL_GetCurrentVideoDriver();
    const bool isolated = driver && std::string(driver) == "dummy";
    expect_true(isolated, "empty text fixture must use the dummy video driver");
    if (!isolated)
        return;
    auto gui = std::make_shared<CGui>();
    auto renderer = gui->getRenderer();
    const bool software = isSoftwareRenderer(renderer);
    expect_true(software, "empty text fixture must have a real software renderer");
    if (!software)
        return;
    auto manager = std::make_shared<CTextManager>(gui);
    const std::string sentinel = "empty text nonempty sentinel";
    const auto sentinelSize = manager->getTextureSize(sentinel);
    const bool fontReady = sentinelSize.first > 0 && sentinelSize.second > 0 && manager->getTextureLoadCount() == 1 &&
                           manager->getCachedFontCount() > 0;
    expect_true(fontReady, "empty text fixture must first rasterize a real nonempty font texture");
    if (!fontReady)
        return;
    constexpr std::size_t CACHE_CAPACITY = 512;
    for (std::size_t index = 1; index < CACHE_CAPACITY; ++index)
        manager->getTextureSize("empty text cache sentinel " + std::to_string(index));
    expect_true(manager->getCachedTextureCount() == CACHE_CAPACITY,
                "empty text fixture must reach the unchanged 512-texture boundary");
    const auto loads = manager->getTextureLoadCount();
    const auto fonts = manager->getCachedFontCount();
    SDL_ClearError();
    const auto emptySize = manager->getTextureSize("");
    const std::string firstError = SDL_GetError();
    std::cout << "empty text native observation: renderer=software sentinel=" << sentinelSize.first << "x"
              << sentinelSize.second << " empty=" << emptySize.first << "x" << emptySize.second
              << " load-delta=" << manager->getTextureLoadCount() - loads << " cache-before=" << CACHE_CAPACITY
              << " cache-after=" << manager->getCachedTextureCount() << " first-error=[" << firstError << "]\n";
    expect_true(emptySize == std::make_pair(0, 0), "empty text must have zero native dimensions");
    expect_true(firstError.empty(), "empty text must not enter TTF or leave a new SDL error");
    expect_true(manager->getWrappedTextureSize("", 64) == std::make_pair(0, 0) &&
                    manager->measureText("", 80, "heading") == std::make_pair(0, 0) && manager->countLines("", 80) == 1,
                "all public empty metric paths must preserve zero-size and one-line fallback semantics");
    expect_true(manager->getTextureLoadCount() == loads && manager->getCachedFontCount() == fonts,
                "empty metrics must perform zero texture loads or font-cache work");
    expect_true(manager->getCachedTextureCount() == CACHE_CAPACITY,
                "empty metrics must not insert a null entry or evict a full valid texture cache");
    expect_true(manager->getTextureSize(sentinel) == sentinelSize && manager->getTextureLoadCount() == loads,
                "nonempty sentinel must remain cached with unchanged dimensions after empty reads");
    expect_true(std::string(SDL_GetError()).empty(), "empty wrapped and role metrics must leave SDL error clear");
    gui.reset();
    expect_true(manager->getTextureSize("") == std::make_pair(0, 0) && manager->getCachedTextureCount() == 0,
                "empty metrics after GUI expiry must retain existing renderer-owned cache cleanup");
}

void testTextMetricsCacheAndExpiredGuiFallbacks() {
    auto gui = std::make_shared<CGui>();
    auto manager = std::make_shared<CTextManager>(gui);
    const auto shortSize = manager->getTextureSize("Short");
    const auto longSize = manager->getTextureSize("A longer second line");
    const auto multilineSize = manager->getTextureSize("Short\nA longer second line");
    expect_true(shortSize.first > 0 && shortSize.second > 0, "the font must produce nonempty text metrics");
    expect_true(multilineSize.first == longSize.first && multilineSize.second == shortSize.second + longSize.second,
                "multiline metrics must use the widest line and sum line heights");
    const std::string bounded(4096, 'W');
    expect_true(manager->getWrappedTextureSize(bounded + "discarded suffix", 10000) ==
                    manager->getWrappedTextureSize(bounded, 8192),
                "oversized render requests must share the documented byte and wrap-width bounds");
    for (int index = 0; index < 513; ++index) {
        manager->getTextureSize("cache entry " + std::to_string(index));
    }
    expect_true(manager->getTextureSize("Short") == shortSize, "cache eviction must preserve recomputed metrics");

    auto viewport = std::make_shared<SDL_Rect>(SDL_Rect{0, 0, 80, 40});
    manager->drawTextScrolled("ignored", nullptr, 0);
    manager.reset();
    manager = std::make_shared<CTextManager>(gui);
    gui.reset();
    expect_true(manager->getTextureSize("uncached after shutdown") == std::make_pair(0, 0),
                "an expired GUI must not produce new text textures");
    expect_true(manager->countLines("no renderer", 80) == 1,
                "line counting without a renderer must retain the safe one-line fallback");
    manager->drawText("no renderer", 0, 0, 80);
    manager->drawTextCentered("no renderer", viewport);
    manager->drawTextScrolled("no renderer", viewport, -10);
}

void testRenderContextRestoresClipAndRejectsInvalidCopies() {
    auto gui = std::make_shared<CGui>();
    auto otherGui = std::make_shared<CGui>();
    auto &context = gui->getRenderContext();
    CRenderContext detached;
    SDL_Rect target{0, 0, 4, 4};
    expect_true(!detached.copy(nullptr, nullptr, target) && detached.getStats().skippedCopies == 1,
                "a detached render context must skip copies before calling SDL");
    auto surface = fn::sdl::SurfacePtr(SDL_CreateSurface(2, 2, SDL_PIXELFORMAT_RGBA32));
    expect_true(surface != nullptr, "copy validation needs a real source surface");
    if (!surface) {
        return;
    }
    auto texture = fn::sdl::TexturePtr(SDL_CreateTextureFromSurface(gui->getRenderer(), surface.get()));
    auto foreignTexture = fn::sdl::TexturePtr(SDL_CreateTextureFromSurface(otherGui->getRenderer(), surface.get()));
    expect_true(texture && foreignTexture, "copy validation needs textures from both renderers");
    if (!texture || !foreignTexture) {
        return;
    }
    const SDL_Rect previousClip{3, 4, 10, 11};
    const SDL_Rect temporaryClip{1, 2, 5, 6};
    SDL_SetRenderClipRect(gui->getRenderer(), &previousClip);
    expect_true(context.copyEx(texture.get(), nullptr, target, 0, nullptr, SDL_FLIP_NONE, &temporaryClip),
                "a clipped copyEx must accept its renderer's texture");
    SDL_Rect restored{};
    SDL_GetRenderClipRect(gui->getRenderer(), &restored);
    expect_true(SDL_RenderClipEnabled(gui->getRenderer()) && restored.x == previousClip.x &&
                    restored.y == previousClip.y && restored.w == previousClip.w && restored.h == previousClip.h,
                "a temporary copy clip must restore the caller's enabled clip rectangle");
    expect_true(!context.copy(texture.get(), nullptr, static_cast<const SDL_Rect *>(nullptr)),
                "missing copy destinations must be rejected");
    expect_true(!context.copy(texture.get(), nullptr, SDL_Rect{0, 0, 0, 4}),
                "zero-width copy destinations must be rejected");
    expect_true(!context.copy(foreignTexture.get(), nullptr, target),
                "a texture from another renderer must report an SDL copy failure");
    const auto stats = context.getStats();
    expect_true(stats.attemptedCopies == 4 && stats.successfulCopies == 1 && stats.skippedCopies == 2 &&
                    stats.failedCopies == 1,
                "copy statistics must distinguish invalid arguments from SDL failures");
    SDL_SetRenderClipRect(gui->getRenderer(), nullptr);
}

void testTextureMaskPreservesPixelsAcrossSurfaceFormats() {
    auto gui = std::make_shared<CGui>();
    expect_true(!CTextureUtil::calculateAlpha(gui->getRenderer(), nullptr), "missing alpha surfaces must be rejected");
    for (SDL_PixelFormat format :
         {SDL_PIXELFORMAT_INDEX8, SDL_PIXELFORMAT_RGB565, SDL_PIXELFORMAT_RGB24, SDL_PIXELFORMAT_RGBA32}) {
        auto surface = fn::sdl::SurfacePtr(SDL_CreateSurface(3, 3, format));
        expect_true(surface != nullptr, "each supported byte depth must create a real surface");
        if (!surface) {
            continue;
        }
        if (format == SDL_PIXELFORMAT_INDEX8) {
            auto *palette = SDL_CreateSurfacePalette(surface.get());
            expect_true(palette != nullptr, "indexed surface must have a palette");
            if (!palette)
                continue;
            const SDL_Color colors[] = {{0, 0, 0, 255}, {255, 255, 255, 255}, {255, 0, 0, 255}};
            expect_true(SDL_SetPaletteColors(palette, colors, 0, 3), "set indexed surface palette");
        }
        fn::sdl::fillSurface(surface.get(), nullptr, {255, 255, 255, 255});
        CTextureUtil::setPixelColor(surface.get(), 1, 1, {255, 0, 0, 255});
        auto texture = CTextureUtil::calculateAlpha(gui->getRenderer(), std::move(surface));
        expect_true(texture != nullptr, "mask conversion must preserve every supported surface format");
        if (!texture) {
            continue;
        }
        SDL_SetTextureBlendMode(texture.get(), SDL_BLENDMODE_BLEND);
        SDL_SetRenderDrawColor(gui->getRenderer(), 0, 0, 255, 255);
        SDL_RenderClear(gui->getRenderer());
        SDL_Rect target{0, 0, 3, 3};
        expect_true(gui->getRenderContext().copy(texture.get(), nullptr, target), "masked texture must render");
        Uint32 pixels[9]{};
        expect_true(readTestPixels(gui->getRenderer(), &target, SDL_PIXELFORMAT_ARGB8888, pixels, 3 * sizeof(Uint32)),
                    "masked texture must support pixel readback");
        expect_true((pixels[0] & 0x00ffffff) == 0x0000ff && (pixels[4] & 0x00ffffff) == 0xff0000,
                    "the connected corner mask must be transparent while the red center remains visible");
    }
}

void testPinnedTooltipConsumesInputAndDismissesExplicitly() {
    auto parent = std::make_shared<CGameGraphicsObject>();
    auto tooltip = std::make_shared<CTooltip>();
    tooltip->setText("inspect item");
    parent->addChild(tooltip);
    expect_true(tooltip->getText() == "inspect item", "tooltip content must remain available to the renderer");
    expect_true(tooltip->keyboardEvent(nullptr, SDL_EVENT_KEY_DOWN, SDLK_A), "tooltips must consume keyboard input");
    tooltip->renderObject(nullptr, nullptr, 0);
    tooltip->mouseEvent(nullptr, SDL_EVENT_MOUSE_BUTTON_UP, SDL_BUTTON_RIGHT, 0, 0);
    tooltip->mouseEvent(nullptr, SDL_EVENT_MOUSE_BUTTON_UP, SDL_BUTTON_LEFT, 0, 0);
    expect_true(tooltip->getParent() == parent, "the opening gesture release must leave inspection pinned");
    expect_true(tooltip->mouseEvent(nullptr, SDL_EVENT_MOUSE_BUTTON_DOWN, SDL_BUTTON_LEFT, 0, 0),
                "an explicit dismissal click must be consumed");
    expect_true(!tooltip->getParent(), "an explicit click must dismiss pinned inspection");
    tooltip->mouseEvent(nullptr, SDL_EVENT_MOUSE_BUTTON_UP, SDL_BUTTON_RIGHT, 0, 0);
    parent->addChild(tooltip);
    expect_true(tooltip->keyboardEvent(nullptr, SDL_EVENT_KEY_DOWN, SDLK_ESCAPE),
                "Escape dismissal must consume its input");
    expect_true(!tooltip->getParent(), "Escape must dismiss pinned inspection without an item action");
}

void test_widget_reflective_callbacks_fail_closed_on_bad_config() {
    SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");

    auto gui = std::make_shared<CGui>();
    auto game = create_gui_game(gui);
    auto panel = std::make_shared<WidgetCallbackPanel>();
    panel->setLayout(fixed_layout(0, 0, 200, 100));
    gui->pushChild(panel);

    auto widget = std::make_shared<CWidget>();
    widget->setLayout(fixed_layout(0, 0, 100, 80));
    panel->addChild(widget);

    auto rect = std::make_shared<SDL_Rect>(SDL_Rect{0, 0, 100, 80});

    auto left_click = [&](const std::shared_ptr<CWidget> &w) {
        w->mouseEvent(gui, SDL_EVENT_MOUSE_BUTTON_DOWN, SDL_BUTTON_LEFT, 1, 1);
        w->mouseEvent(gui, SDL_EVENT_MOUSE_BUTTON_UP, SDL_BUTTON_LEFT, 1, 1);
    };

    // Missing reflective method: render must no-op without crashing.
    widget->setRender("missingRenderCallback");
    widget->renderObject(gui, rect, 0);
    expect_true(panel->renders == 0, "missing widget render callback should no-op and fail closed");

    // Missing reflective method on a click action: must no-op without crashing.
    widget->setClick("missingClickCallback");
    left_click(widget);
    expect_true(panel->clicks == 0, "missing widget click callback should no-op and fail closed");

    // Empty names are skipped entirely before dispatch.
    widget->setRender("");
    widget->setClick("");
    widget->renderObject(gui, rect, 0);
    left_click(widget);
    expect_true(panel->renders == 0 && panel->clicks == 0, "empty widget callback names should be skipped");

    // The dispatch entry point / unregistered private names are not valid
    // reflective targets and must also fail closed rather than crash.
    widget->setRender("_privateRender");
    widget->setClick("invokeAction");
    widget->renderObject(gui, rect, 0);
    left_click(widget);
    expect_true(panel->renders == 0 && panel->clicks == 0,
                "private / meta widget callback names should fail closed and never dispatch");

    // Valid config-driven callbacks must keep working unchanged.
    widget->setRender("renderWidget");
    widget->renderObject(gui, rect, 0);
    expect_true(panel->renders == 1, "valid widget render callback should still fire");

    widget->setClick("clickWidget");
    left_click(widget);
    expect_true(panel->clicks == 1, "valid widget click callback should still fire");
}

void test_character_panel_sheet_lines_build_without_rendering_and_fail_closed() {
    auto panel = std::make_shared<CGameCharacterPanel>();
    auto player = std::make_shared<CPlayer>();
    player->setBaseStats(player_stats());
    player->setLevel(4);
    player->setGold(123);
    player->setRaceId("harpy");

    // No configured charSheet: the builder must fail closed with no rows.
    expect_true(panel->buildCharacterSheetLines(player).empty(),
                "character sheet builder should return no rows without a configured charSheet");

    auto charSheet = std::make_shared<CMapStringString>();
    charSheet->setValues({{"Gold", "getGold"},
                          {"Level", "getLevel"},
                          {"Race", "getRaceId"},
                          {"Broken", "notARealAccessor"},
                          {"Empty", ""}});
    panel->setCharSheet(charSheet);

    // The builder resolves the reflective accessors without any GUI/SDL rendering,
    // keeps the configured (map-ordered) rows, and skips bad or empty accessor
    // names fail-closed instead of throwing out of the panel.
    const auto lines = panel->buildCharacterSheetLines(player);
    expect_true(lines.size() == 3,
                "character sheet builder should keep resolvable rows and skip bad / empty accessors");
    if (lines.size() == 3) {
        expect_true(lines[0].first == "Gold" && lines[0].second == "123",
                    "character sheet builder should resolve numeric accessors without rendering");
        expect_true(lines[1].first == "Level" && lines[1].second == "4",
                    "character sheet builder should preserve the charSheet row ordering");
        expect_true(lines[2].first == "Race" && lines[2].second == "harpy",
                    "character sheet builder should fall back to string accessors for identity rows");
    }

    expect_true(panel->buildCharacterSheetLines(nullptr).empty(),
                "character sheet builder should return no rows for a missing player");
}

void test_character_panel_sheet_lines_render_race_and_class_labels() {
    auto panel = std::make_shared<CGameCharacterPanel>();
    auto charSheet = std::make_shared<CMapStringString>();
    charSheet->setValues({{"Gold", "getGold"}});
    panel->setCharSheet(charSheet);

    auto player = std::make_shared<CPlayer>();
    player->setBaseStats(player_stats());
    player->setGold(50);
    player->setTypeId("Harpy");
    player->setLabel("Harpy Windcaller");

    // The builder appends the archetype race / class identity rows after the
    // configured rows, resolving them from the human-readable *Label accessors
    // without any GUI/SDL rendering.
    const auto lines = panel->buildCharacterSheetLines(player);
    auto find_row = [&](const std::string &label) -> std::string {
        for (const auto &[key, value] : lines) {
            if (key == label) {
                return value;
            }
        }
        return "";
    };
    expect_true(lines.size() == 3, "builder should append the Race and Class rows after the configured rows");
    expect_true(!lines.empty() && lines.front().first == "Gold",
                "configured rows should still precede the appended identity rows");
    expect_true(find_row("Race") == "Harpy Windcaller",
                "character sheet builder should render the archetype race label");
    expect_true(find_row("Class") == "Harpy Windcaller",
                "character sheet builder should render the archetype class label");

    // Fail-closed: with no label / type id / name the identity labels resolve
    // empty and are skipped rather than emitting blank Race / Class rows.
    auto anonymous = std::make_shared<CPlayer>();
    anonymous->setBaseStats(player_stats());
    anonymous->setGold(0);
    const auto anonymousLines = panel->buildCharacterSheetLines(anonymous);
    bool hasIdentityRow = false;
    for (const auto &[key, value] : anonymousLines) {
        if (key == "Race" || key == "Class") {
            hasIdentityRow = true;
        }
    }
    expect_true(!hasIdentityRow, "character sheet builder should skip empty race / class labels fail-closed");
}

void test_dialog_panel_current_options_preserve_numeric_display_order() {
    auto make_option = [](int number, const std::string &text) {
        auto option = std::make_shared<CDialogOption>();
        option->setNumber(number);
        option->setText(text);
        return option;
    };

    auto state = std::make_shared<CDialogState>();
    state->setStateId("ENTRY");
    state->setOptions({
        make_option(2, "third"),
        make_option(0, "first"),
        make_option(1, "second"),
    });

    auto dialog = std::make_shared<CDialog>();
    dialog->setStates({state});

    auto panel = std::make_shared<CGameDialogPanel>();
    panel->setDialog(dialog);

    std::vector<std::string> displayedOptions;
    for (const auto &[index, option] : panel->getCurrentOptionsForTest()) {
        displayedOptions.push_back(std::to_string(index + 1) + ": " + option->getText());
    }

    expect_true(displayedOptions == std::vector<std::string>({"1: first", "2: second", "3: third"}),
                "dialog panel should display options from lowest dialog number to highest");
}

void test_dialog_option_callback_closes_and_releases_its_panel() {
    SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");
    auto gui = std::make_shared<CGui>();
    auto game = create_gui_game(gui);
    for (const auto &[name, builder] : *CTypes::builders()) {
        game->getObjectHandler()->registerType(name, builder);
    }
    auto option = std::make_shared<CDialogOption>();
    option->setNumber(0);
    option->setText("Leave");
    option->setNextStateId("EXIT");
    auto state = std::make_shared<CDialogState>();
    state->setStateId("ENTRY");
    state->setText("Welcome, traveler.");
    state->setOptions({option});
    auto dialog = std::make_shared<CDialog>();
    dialog->setStates({state});
    auto panel = std::make_shared<CGameDialogPanel>();
    panel->setGame(game);
    panel->setLayout(fixed_layout(0, 0, 800, 600));
    panel->setDialog(dialog);
    gui->pushChild(panel);
    panel->reload();
    std::string click;
    for (const auto &child : panel->getChildren()) {
        if (auto widget = vstd::cast<CWidget>(child); widget && !widget->getClick().empty()) {
            click = widget->getClick();
        }
    }
    expect_true(!click.empty(), "dialog reload should install a clickable option");
    if (!click.empty()) {
        panel->meta()->invoke_method<void, CGameGraphicsObject, std::shared_ptr<CGui>>(click, panel, gui);
    }
    expect_true(!panel->getGui(), "the installed option callback should still close its dialog");
    std::weak_ptr<CGameDialogPanel> weakPanel = panel;
    panel.reset();
    expect_true(weakPanel.expired(), "a closed dialog must expire even after installing dynamic option callbacks");
}

// Exercises the opt-in resize handle purely through geometry/state: no renderer, no real SDL input.
// A default panel must ignore the handle entirely; an opted-in panel must resize from a bottom-right
// handle drag and clamp within [min, parent] bounds without rewriting its serialized layout.
void test_panel_opt_in_resize_handle_drag_resizes_within_bounds() {
    auto parent = std::make_shared<CGameGraphicsObject>();
    parent->setLayout(fixed_layout(0, 0, 800, 600));

    auto panel = std::make_shared<CGamePanel>();
    auto layout = fixed_layout(0, 0, 200, 150);
    panel->setLayout(layout);
    parent->addChild(panel);

    // Default (not opted in): the corner is not a handle and a click there must not start a resize.
    expect_true(!panel->isResizable(), "panels should not be resizable by default (opt-in only)");
    expect_true(!panel->isInResizeHandle(195, 145),
                "a non-resizable panel must not treat its bottom-right corner as a handle");
    expect_true(!panel->beginResize(195, 145), "a non-resizable panel must not start a resize drag");
    expect_true(!panel->isResizing(), "a non-resizable panel must never enter the resizing state");
    // A left press on the corner is still consumed (modal) but changes no size.
    expect_true(panel->mouseEvent(nullptr, SDL_EVENT_MOUSE_BUTTON_DOWN, SDL_BUTTON_LEFT, 195, 145),
                "a modal panel still consumes clicks even when resizing is disabled");
    expect_rect(layout->getRect(panel), 0, 0, 200, 150,
                "a non-resizable panel must keep its size after a corner click");

    // Opt in and drive a handle drag directly (pointer coordinates are panel-local; top-left is fixed).
    panel->setResizable(true);
    expect_true(panel->isInResizeHandle(195, 145),
                "an opted-in panel's bottom-right corner should hit-test as the resize handle");
    expect_true(!panel->isInResizeHandle(10, 10), "the panel interior is not part of the resize handle");
    expect_true(panel->beginResize(195, 145), "an opted-in panel should start a resize from the handle");
    expect_true(panel->isResizing(), "beginResize should latch the resizing state");

    // Grab offset was (200-195, 150-145) = (5, 5); dragging to (255, 195) => 260x200.
    panel->updateResize(255, 195);
    expect_rect(layout->getRect(panel), 0, 0, 260, 200, "dragging the handle should grow the panel jump-free");
    expect_true(layout->getW() == "200" && layout->getH() == "150",
                "runtime resize must not rewrite the serialized layout width/height");

    // Shrinking past the minimum clamps to the floor (RESIZE_MIN_SIZE = 32).
    panel->updateResize(0, 0);
    expect_rect(layout->getRect(panel), 0, 0, 32, 32, "shrinking past the minimum should clamp to the size floor");

    // Growing past the parent clamps to the room inside the parent rectangle (800x600 from origin).
    panel->updateResize(5000, 5000);
    expect_rect(layout->getRect(panel), 0, 0, 800, 600, "growing past the parent should clamp to the parent bounds");

    panel->endResize();
    expect_true(!panel->isResizing(), "endResize should clear the resizing state");
    // After the drag ends, further motion must not keep resizing.
    panel->updateResize(100, 100);
    expect_rect(layout->getRect(panel), 0, 0, 800, 600, "motion after endResize must not change the size");

    // A configured layout minimum raises the size floor above RESIZE_MIN_SIZE.
    layout->setMinW(120);
    layout->setMinH(90);
    panel->beginResize(int(layout->getRect(panel)->w) - 1, int(layout->getRect(panel)->h) - 1);
    panel->updateResize(0, 0);
    expect_rect(layout->getRect(panel), 0, 0, 120, 90, "the layout minimum should raise the resize floor");
    panel->endResize();
}

// Drives the resize handle through real CGui event dispatch with a child covering the whole panel
// (list views consume left button-downs even on empty cells, so before the panel-level interception
// a covering child would swallow the grab). Also proves the resize state cannot go stale: a release
// over the child still ends the resize, and a resize whose pointer capture ends externally is
// dropped by the next motion instead of resizing with no button held.
void test_panel_resize_handle_press_beats_covering_child_and_release_ends_capture() {
    SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");

    auto gui = std::make_shared<CGui>();
    gui->setLayout(fixed_layout(0, 0, 800, 600));

    auto panel = std::make_shared<CGamePanel>();
    auto layout = fixed_layout(0, 0, 200, 150);
    panel->setLayout(layout);
    panel->setResizable(true);
    gui->pushChild(panel);

    auto child = std::make_shared<MouseEventRecorder>();
    child->setLayout(fixed_layout(0, 0, 200, 150)); // covers the panel, including the handle corner
    panel->pushChild(child);

    // Press on the handle must start the resize instead of being consumed by the covering child.
    SDL_Event down{};
    down.type = SDL_EVENT_MOUSE_BUTTON_DOWN;
    down.button.button = SDL_BUTTON_LEFT;
    down.button.x = 195;
    down.button.y = 145;
    expect_true(gui->event(&down), "a handle press should be handled by the panel");
    expect_true(panel->isResizing(), "a handle press must start the resize even under a covering child");
    expect_true(child->button_count == 0, "a handle press must not reach the covering child");
    expect_true(gui->isPointerCapturedBy(panel), "a handle press should capture the pointer for the panel");

    // Captured motion resizes the panel (grab offset was 5,5 so (255,195) => 260x200).
    SDL_Event motion{};
    motion.type = SDL_EVENT_MOUSE_MOTION;
    motion.motion.x = 255;
    motion.motion.y = 195;
    gui->event(&motion);
    expect_rect(layout->getRect(panel), 0, 0, 260, 200, "captured motion should resize the panel");
    expect_true(child->motion_count == 0, "captured resize motion must not reach the covering child");

    // Releasing inside the panel over the covering child must still end the resize and the capture.
    SDL_Event up{};
    up.type = SDL_EVENT_MOUSE_BUTTON_UP;
    up.button.button = SDL_BUTTON_LEFT;
    up.button.x = 100;
    up.button.y = 100;
    gui->event(&up);
    expect_true(!panel->isResizing(), "a release over a covering child must still end the resize");
    expect_true(!gui->hasPointerCapture(), "a release over a covering child must still release the capture");
    expect_rect(layout->getRect(panel), 0, 0, 260, 200, "the release must keep the resized rectangle");

    // If the capture ends without the panel seeing the release, the next motion drops the stale
    // resize instead of applying it.
    down.button.x = 255;
    down.button.y = 195;
    gui->event(&down);
    expect_true(panel->isResizing(), "a second handle press should start another resize");
    gui->releasePointerCapture();
    motion.motion.x = 230; // inside the panel, outside the covering child
    motion.motion.y = 180;
    gui->event(&motion);
    expect_true(!panel->isResizing(), "losing the pointer capture must clear the resize state");
    expect_rect(layout->getRect(panel), 0, 0, 260, 200, "a stale resize must not change the panel size");
}

// Subclass panels (inventory/fight/trade) override mouseEvent for right-click selection resets
// WITHOUT delegating to CGamePanel, so the resize interception in CGamePanel::event must reach the
// panel-level resize state machine non-virtually: a virtual call would let the override consume the
// claimed handle press doing nothing, leaving an opted-in subclass panel impossible to resize by
// real input (caught end-to-end by the xvfb panel resize suite).
void test_panel_resize_handle_press_resizes_subclass_panel_with_mouse_override() {
    SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");

    auto gui = std::make_shared<CGui>();
    gui->setLayout(fixed_layout(0, 0, 800, 600));

    auto panel = std::make_shared<CGameInventoryPanel>();
    auto layout = fixed_layout(0, 0, 200, 150);
    panel->setLayout(layout);
    panel->setResizable(true);
    gui->pushChild(panel);

    SDL_Event down{};
    down.type = SDL_EVENT_MOUSE_BUTTON_DOWN;
    down.button.button = SDL_BUTTON_LEFT;
    down.button.x = 195;
    down.button.y = 145;
    expect_true(gui->event(&down), "a handle press on a subclass panel should be handled");
    expect_true(panel->isResizing(), "a handle press must start the resize despite the subclass mouseEvent override");
    expect_true(gui->isPointerCapturedBy(panel), "a handle press should capture the pointer for the subclass panel");

    SDL_Event motion{};
    motion.type = SDL_EVENT_MOUSE_MOTION;
    motion.motion.x = 255;
    motion.motion.y = 195;
    gui->event(&motion);
    expect_rect(layout->getRect(panel), 0, 0, 260, 200, "captured motion should resize the subclass panel");

    SDL_Event up{};
    up.type = SDL_EVENT_MOUSE_BUTTON_UP;
    up.button.button = SDL_BUTTON_LEFT;
    up.button.x = 100;
    up.button.y = 100;
    gui->event(&up);
    expect_true(!panel->isResizing(), "the release must end the subclass panel resize");
    expect_true(!gui->hasPointerCapture(), "the release must free the pointer capture");
    expect_rect(layout->getRect(panel), 0, 0, 260, 200, "the release must keep the resized rectangle");
}

// A centered layout recomputes x/y from the current size, so runtime W/H alone would move the
// panel's origin (and its panel-local pointer space) on every drag update. The resize must pin the
// top-left corner for the whole drag and keep it pinned after the drag ends.
void test_panel_resize_centered_layout_keeps_origin_pinned() {
    auto parent = std::make_shared<CGameGraphicsObject>();
    parent->setLayout(fixed_layout(0, 0, 800, 600));

    auto panel = std::make_shared<CGamePanel>();
    auto layout = std::make_shared<CCenteredLayout>();
    layout->setW("200");
    layout->setH("150");
    panel->setLayout(layout);
    panel->setResizable(true);
    parent->addChild(panel);

    expect_rect(layout->getRect(panel), 300, 225, 200, 150, "the centered panel should start centered");

    expect_true(panel->beginResize(195, 145), "the centered panel should start a resize from its handle");
    panel->updateResize(255, 195);
    expect_rect(layout->getRect(panel), 300, 225, 260, 200,
                "growing a centered panel must keep its top-left corner pinned");
    panel->updateResize(155, 120);
    expect_rect(layout->getRect(panel), 300, 225, 160, 125,
                "shrinking a centered panel must keep its top-left corner pinned");
    panel->endResize();
    expect_rect(layout->getRect(panel), 300, 225, 160, 125,
                "the origin must stay pinned after the drag ends instead of re-centering");
    expect_true(layout->getW() == "200" && layout->getH() == "150",
                "pinning the origin must not rewrite the serialized centered layout");
}

// Session-only geometry persistence: finishing a resize records the panel's runtime geometry in the
// CGui session store (keyed by the panel's stable typeId), and a NEW panel instance with the same
// identity gets it re-applied when it joins the GUI. Serialized layout values stay untouched, other
// identities are unaffected, non-resizable panels never apply, and identity-less panels never record.
void test_panel_session_geometry_restores_reopened_panel_same_identity_only() {
    SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");

    auto gui = std::make_shared<CGui>();
    gui->setLayout(fixed_layout(0, 0, 800, 600));

    auto panel = std::make_shared<CGamePanel>();
    panel->setTypeId("questPanel");
    panel->setResizable(true);
    auto layout = fixed_layout(0, 0, 200, 150);
    panel->setLayout(layout);
    gui->pushChild(panel);
    expect_rect(layout->getRect(panel), 0, 0, 200, 150, "attaching with an empty store must change nothing");

    // Resize to 260x200 (grab offset 5,5) and finish the drag: endResize records the geometry.
    panel->beginResize(195, 145);
    panel->updateResize(255, 195);
    panel->endResize();
    expect_rect(layout->getRect(panel), 0, 0, 260, 200, "the drag should resize the live panel");

    // Close the panel and reopen a brand-new instance with the same identity: geometry is restored.
    panel->close();
    expect_true(gui->findChild(panel) == nullptr, "close should detach the panel from the gui");
    auto reopened = std::make_shared<CGamePanel>();
    reopened->setTypeId("questPanel");
    reopened->setResizable(true);
    auto reopenedLayout = fixed_layout(0, 0, 200, 150);
    reopened->setLayout(reopenedLayout);
    gui->pushChild(reopened);
    expect_rect(reopenedLayout->getRect(reopened), 0, 0, 260, 200,
                "a reopened panel with the same identity should restore its session geometry");
    expect_true(reopenedLayout->getX() == "0" && reopenedLayout->getY() == "0" && reopenedLayout->getW() == "200" &&
                    reopenedLayout->getH() == "150",
                "restoring session geometry must not rewrite any serialized layout value");
    reopened->close();

    // A different identity must not inherit the recorded geometry.
    auto other = std::make_shared<CGamePanel>();
    other->setTypeId("inventoryPanel");
    other->setResizable(true);
    auto otherLayout = fixed_layout(0, 0, 200, 150);
    other->setLayout(otherLayout);
    gui->pushChild(other);
    expect_rect(otherLayout->getRect(other), 0, 0, 200, 150,
                "a different panel identity must not receive another panel's geometry");
    other->close();

    // A panel without the resize opt-in must never have geometry applied, even for a known identity.
    auto locked = std::make_shared<CGamePanel>();
    locked->setTypeId("questPanel");
    auto lockedLayout = fixed_layout(0, 0, 200, 150);
    locked->setLayout(lockedLayout);
    gui->pushChild(locked);
    expect_rect(lockedLayout->getRect(locked), 0, 0, 200, 150,
                "a non-resizable panel must not have session geometry applied");
    locked->close();

    // A panel with no stable identity records nothing when resized.
    auto anonymous = std::make_shared<CGamePanel>();
    anonymous->setResizable(true);
    anonymous->setLayout(fixed_layout(0, 0, 200, 150));
    gui->pushChild(anonymous);
    anonymous->beginResize(195, 145);
    anonymous->updateResize(255, 195);
    anonymous->endResize();
    anonymous->close();
    expect_true(!gui->getSessionPanelGeometry(""), "a panel without a typeId must not record session geometry");
}

// Re-applied session geometry must clamp against the CURRENT parent bounds: if the window shrank
// (window scaling rewrites the gui layout's runtime size) between the resize and the reopen, the
// restored panel must land fully inside the new bounds instead of keeping an out-of-range rectangle.
void test_panel_session_geometry_reapply_clamps_to_new_parent_bounds() {
    SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");

    auto gui = std::make_shared<CGui>();
    gui->setLayout(fixed_layout(0, 0, 800, 600));

    // A centered panel resized once records its pinned origin (300, 225) with the new 260x200 size.
    auto panel = std::make_shared<CGamePanel>();
    panel->setTypeId("questPanel");
    panel->setResizable(true);
    auto layout = std::make_shared<CCenteredLayout>();
    layout->setW("200");
    layout->setH("150");
    panel->setLayout(layout);
    gui->pushChild(panel);
    panel->beginResize(195, 145);
    panel->updateResize(255, 195);
    panel->endResize();
    expect_rect(layout->getRect(panel), 300, 225, 260, 200, "the resized centered panel keeps its pinned origin");
    panel->close();

    // Shrink the gui (the same runtime-override mechanism window scaling uses) and reopen the panel:
    // the origin (300, 225) still fits, but the size clamps to the room left inside 400x300.
    gui->setWidth(400);
    gui->setHeight(300);
    auto reopened = std::make_shared<CGamePanel>();
    reopened->setTypeId("questPanel");
    reopened->setResizable(true);
    auto reopenedLayout = std::make_shared<CCenteredLayout>();
    reopenedLayout->setW("200");
    reopenedLayout->setH("150");
    reopened->setLayout(reopenedLayout);
    gui->pushChild(reopened);
    expect_rect(reopenedLayout->getRect(reopened), 300, 225, 100, 75,
                "restored geometry must clamp its size to the room left in the smaller parent");
    reopened->close();

    // Shrink further so even the recorded origin no longer fits: it clamps to leave the minimum
    // 32x32 of room, and the size clamps to that remaining room.
    gui->setWidth(320);
    gui->setHeight(240);
    auto cramped = std::make_shared<CGamePanel>();
    cramped->setTypeId("questPanel");
    cramped->setResizable(true);
    auto crampedLayout = std::make_shared<CCenteredLayout>();
    crampedLayout->setW("200");
    crampedLayout->setH("150");
    cramped->setLayout(crampedLayout);
    gui->pushChild(cramped);
    expect_rect(crampedLayout->getRect(cramped), 288, 208, 32, 32,
                "a restored origin outside the new parent must clamp back inside with minimum room");
    expect_true(crampedLayout->getW() == "200" && crampedLayout->getH() == "150",
                "clamped re-apply must not rewrite the serialized centered layout");
}

// The geometry store is session-only: it lives on the CGui instance (one per game session) and is
// cleared by CGui::shutdown(), the session boundary CGameContext drives when a game session ends.
// A fresh CGui starts empty, so user-adjusted geometry can never leak across sessions (and, being a
// plain non-reflective member, it can never be serialized to disk at all).
void test_panel_session_geometry_clears_at_session_shutdown() {
    SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "dummy");
    SDL_SetHint(SDL_HINT_RENDER_DRIVER, "software");

    auto gui = std::make_shared<CGui>();
    gui->setLayout(fixed_layout(0, 0, 800, 600));

    auto panel = std::make_shared<CGamePanel>();
    panel->setTypeId("questPanel");
    panel->setResizable(true);
    panel->setLayout(fixed_layout(0, 0, 200, 150));
    gui->pushChild(panel);
    panel->beginResize(195, 145);
    panel->updateResize(255, 195);
    panel->endResize();

    auto stored = gui->getSessionPanelGeometry("questPanel");
    expect_true(stored.has_value(), "finishing a resize should record geometry in the session store");
    expect_true(stored && stored->x == 0 && stored->y == 0 && stored->w == 260 && stored->h == 200,
                "the recorded geometry should match the resized rectangle");

    gui->shutdown();
    expect_true(!gui->getSessionPanelGeometry("questPanel"),
                "shutdown (the session boundary) must clear the session geometry store");

    auto nextSession = std::make_shared<CGui>();
    expect_true(!nextSession->getSessionPanelGeometry("questPanel"),
                "a new session's GUI must not inherit geometry from a previous session");
}

} // namespace

void test_campaign_panel_dismisses_via_action_and_keys_but_never_escape() {
    // [EPIC_10][STORY_04][SUBSTORY_01] The campaign presentation screen dismisses via
    // its action (button/Enter/Space) and must NOT be cancellable: Escape and other
    // keys leave it up, so campaign progression cannot be aborted from the screen.
    auto panel = std::make_shared<CGameCampaignPanel>();
    panel->setTitle("Chapter I - Hearthfall");
    panel->setBody("Ten years of exile end at the village where your name was outlawed.");
    panel->setActionLabel("BEGIN");
    expect_true(panel->getTitle() == "Chapter I - Hearthfall", "campaign panel keeps its title");
    expect_true(panel->getActionLabel() == "BEGIN", "campaign panel keeps its action label");
    expect_true(!panel->isDismissed(), "campaign panel starts undismissed");

    panel->keyboardEvent(nullptr, SDL_EVENT_KEY_DOWN, SDLK_ESCAPE);
    expect_true(!panel->isDismissed(), "escape must not dismiss the campaign screen");
    panel->keyboardEvent(nullptr, SDL_EVENT_KEY_DOWN, SDLK_A);
    expect_true(!panel->isDismissed(), "unrelated keys must not dismiss the campaign screen");
    panel->keyboardEvent(nullptr, SDL_EVENT_KEY_UP, SDLK_SPACE);
    expect_true(!panel->isDismissed(), "key releases must not dismiss the campaign screen");

    panel->keyboardEvent(nullptr, SDL_EVENT_KEY_DOWN, SDLK_SPACE);
    expect_true(panel->isDismissed(), "space dismisses the campaign screen");
    expect_true(panel->awaitDismissal(), "awaitDismissal reports the action dismissal without blocking");

    auto enterPanel = std::make_shared<CGameCampaignPanel>();
    enterPanel->keyboardEvent(nullptr, SDL_EVENT_KEY_DOWN, SDLK_RETURN);
    expect_true(enterPanel->isDismissed(), "enter dismisses the campaign screen");

    auto clickPanel = std::make_shared<CGameCampaignPanel>();
    clickPanel->clickAction(nullptr);
    expect_true(clickPanel->isDismissed(), "the action button dismisses the campaign screen");
}

void test_campaign_browser_selects_by_stable_id_and_cancels_via_escape() {
    // [EPIC_10][STORY_05][SUBSTORY_01] SELECT is inert until a campaign is highlighted,
    // confirms the highlighted STABLE id once one is, and CANCEL/Escape resolve the
    // browser to the empty id.
    auto browser = std::make_shared<CGameCampaignBrowserPanel>();
    expect_true(!browser->hasChoice(), "browser starts with no resolved choice");
    browser->clickSelect(nullptr);
    expect_true(!browser->hasChoice(), "SELECT must be inert until a campaign is highlighted");

    browser->setSelectedId("wardensRoad");
    browser->setDetailText("An exile's homecoming.\n\nChapters: 4");
    browser->clickSelect(nullptr);
    expect_true(browser->hasChoice(), "SELECT confirms the highlighted campaign");
    expect_true(browser->awaitChoice() == "wardensRoad", "the confirmed choice is the stable campaign id");

    auto cancelled = std::make_shared<CGameCampaignBrowserPanel>();
    cancelled->setSelectedId("wardensRoad");
    cancelled->clickCancel(nullptr);
    expect_true(cancelled->awaitChoice().empty(), "CANCEL resolves to the empty id even when highlighted");

    auto escaped = std::make_shared<CGameCampaignBrowserPanel>();
    escaped->keyboardEvent(nullptr, SDL_EVENT_KEY_DOWN, SDLK_A);
    expect_true(!escaped->hasChoice(), "unrelated keys leave the browser open");
    escaped->keyboardEvent(nullptr, SDL_EVENT_KEY_DOWN, SDLK_ESCAPE);
    expect_true(escaped->hasChoice() && escaped->awaitChoice().empty(), "escape cancels the browser with the empty id");
}

int main() {
    pybind11::scoped_interpreter guard{};

    testSdlResourceDeletersPreserveOwnershipTransfers();
    testAsyncModalWaitsOwnLazyInputsAndNeverPumpTheLoop();
    testPendingGuiInitializationDoesNotRetainDetachedWidgets();
    testRejectedGuiRefreshDoesNotLeaveItsBatchQueued();
    testNonblockingDialogReturnsExactAttachedPanelWithoutPumping();
    testDialogSetupFailureClosesItsPanelAndBlockingCancellationStillOwnsCleanup();
    testWorkerStartedModalConstructsAndCleansUpOnlyOnMainThread();
    testCancellingModalTaskClosesItsPanelWithoutShuttingDownTheSession();
    testConcurrentTextModalsShareInputUntilTheLastLeaseAndPreserveExternalInput();
    testAsyncHeadlessRequestsPreserveOriginalMarketAndPresentationTraces();
    testWorkerHeadlessTradePublishesOnlyOnOwnerAndSkipsQueuedCancellation();

    test_campaign_browser_selects_by_stable_id_and_cancels_via_escape();
    test_campaign_panel_dismisses_via_action_and_keys_but_never_escape();
    test_layout_runtime_overrides_preserve_serialized_percentage_layouts();
    test_layout_fractional_percentages_resolve_exact_design_pixels();
    test_layout_cached_values_preserve_numeric_contract();
    test_layout_cached_values_follow_setters_reparenting_and_runtime_overrides();
    test_layout_minimum_size_floors_percentage_panels();
    test_widget_ignores_unarmed_non_left_clicks();
    test_widget_reflective_callbacks_fail_closed_on_bad_config();
    test_character_panel_sheet_lines_build_without_rendering_and_fail_closed();
    test_character_panel_sheet_lines_render_race_and_class_labels();
    test_dialog_panel_current_options_preserve_numeric_display_order();
    test_dialog_option_callback_closes_and_releases_its_panel();
    test_populated_list_releases_owning_view_and_ignores_expired_callbacks();
    test_panel_opt_in_resize_handle_drag_resizes_within_bounds();
    test_panel_resize_handle_press_beats_covering_child_and_release_ends_capture();
    test_panel_resize_handle_press_resizes_subclass_panel_with_mouse_override();
    test_panel_resize_centered_layout_keeps_origin_pinned();
    test_panel_session_geometry_restores_reopened_panel_same_identity_only();
    test_panel_session_geometry_reapply_clamps_to_new_parent_bounds();
    test_panel_session_geometry_clears_at_session_shutdown();
    test_list_view_refreshes_from_generic_property_notifications();
    test_list_view_coalesces_property_refreshes_per_event_loop_tick();
    test_list_view_skips_queued_property_refresh_after_detach();
    test_list_view_refresh_event_compatibility();
    test_list_view_property_subscriptions_follow_resolved_target_and_null();
    test_list_view_refresh_property_collision_fails_closed();
    test_quest_panel_rebuilds_text_only_when_quest_data_changes();
    test_quest_journal_navigation_reaches_history_beyond_texture_limit();
    test_quest_panel_resubscribes_when_quest_source_changes();
    test_quest_panel_rebuilds_when_quest_state_properties_change();
    test_reactive_list_views_refresh_counts_match_model_changes_exactly();
    test_quest_panel_refresh_count_coalesces_rapid_invalidations();
    test_inventory_repeated_select_inspects_without_using_item();
    test_native_scroll_use_opens_message_without_pumping_or_changing_inventory_or_turn();
    testNativeItemClicksAwaitHooksAndReleaseCancelledUseGuards();
    test_inventory_right_click_inspects_then_explicit_use_consumes_once();
    test_inventory_right_click_full_resource_item_not_consumed();
    test_inventory_right_click_quest_item_is_protected();
    test_inventory_right_click_invalid_and_empty_are_safe();
    test_inventory_left_click_drag_still_starts_for_owned_item();
    test_fight_panel_right_click_inspects_then_explicit_use_works();
    test_fight_panel_enemy_selection_uses_exact_instance();
    test_gui_window_is_resizable_and_guard_paths_fail_closed();
    test_repeated_gui_creation_preserves_live_window_and_renderer();
    testListCallbacksKeepMissingAndFailurePolicies();
    testListSelectionAndRightClickFailuresUseFalse();
    test_list_view_drag_callbacks_validate_and_drop_without_click_fallback();
    test_list_view_release_respects_reentrant_drag_changes();
    test_list_view_drag_callbacks_cancel_and_preserve_unmoved_clicks();
    test_list_view_captured_release_just_outside_source_cancels_instead_of_dropping();
    test_list_view_legacy_click_callback_still_fires_without_drag_callbacks();
    test_list_view_non_draggable_does_click_only_press_motion_release();
    test_fight_repeated_action_selection_requires_explicit_execution();
    test_list_view_draggable_default_still_drags_after_non_draggable_change();
    test_list_view_non_draggable_panel_removal_during_input_leaves_no_session_or_capture();
    test_list_view_below_threshold_motion_stays_a_click_no_proxy_no_drop();
    test_list_view_exact_boundary_is_a_click_above_boundary_is_a_drag();
    test_list_view_negative_and_diagonal_motion_follow_the_rule();
    test_list_view_above_threshold_drop_is_accepted_below_threshold_is_not();
    test_list_view_moved_drop_without_target_callbacks_cancels_instead_of_clicking();
    test_inventory_drag_drop_equips_exact_dragged_item_and_unequips_it_back();
    test_inventory_drag_drop_incompatible_slot_rejects_without_ownership_change();
    test_inventory_drag_drop_quest_item_is_protected();
    test_inventory_drag_drop_same_list_release_is_a_no_op();
    test_inventory_drag_drop_cancel_outside_targets_keeps_ownership();
    test_list_view_below_threshold_candidate_panel_removal_leaves_no_session();
    test_list_view_active_drag_panel_removal_leaves_no_session();
    test_panel_event_callbacks_stop_after_close();
    testOnlyActionableButtonsClaimTheMouseRelease();
    testWidgetSearchAndCallbackSnapshots();
    testModalBlocksUnhandledInputButPreservesWindowEvents();
    test_gui_routes_mouse_motion_to_target_child();
    test_loader_gui_sessions_shutdown_stale_callbacks();
    test_gui_routes_mouse_button_up_without_drag_to_target_child();
    test_gui_routes_mouse_wheel_to_target_child();
    test_gui_routes_window_leave_as_mouse_cancel();
    testModalInterruptsBackgroundDragAndTextSearch();
    test_gui_pointer_capture_routes_drag_release_and_clears_session();
    test_gui_pointer_capture_does_not_duplicate_same_source_release();
    test_gui_pointer_capture_clears_when_captured_widget_is_removed();
    test_render_traversal_stops_after_detach();
    test_texture_cache_without_gui_fails_closed();
    testTileTextureCacheReusesOneVariantAndRejectsUnsafeCopies();
    testMapTextureScopeFollowsTheActiveMap();
    testEmptyAndUnresolvedAnimationRendering();
    testTileTexturePixelsMatchOriginalAcrossZoomClippingAndCameraOffsets();
    testTileTextureScalingPreservesBinaryAlphaAndRejectsPartialAlpha();
    testStaticAnimationPrescalesOnlyUnmodifiedTerrain();
    testTerrainProxyRendersWorldCellOrientation();
    testShippedSpriteTexturesLoadAndRenderWithinSizeLimit();
    test_render_context_rejects_null_texture_and_copies_valid_texture();
    test_render_context_copy_ex_rotates_and_tracks_stats();
    testTextMetricsCacheAndExpiredGuiFallbacks();
    testRenderContextRestoresClipAndRejectsInvalidCopies();
    testTextureMaskPreservesPixelsAcrossSurfaceFormats();
    testPinnedTooltipConsumesInputAndDismissesExplicitly();
    test_minimap_bounds_extreme_metadata_fails_closed();
    test_minimap_bounds_overflow_prone_extents_fail_closed();
    test_minimap_bounds_sparse_coordinates_fail_closed();
    test_minimap_bounds_negative_sparse_coordinates_render();
    test_minimap_bounds_normal_map_renders();
    testMinimapFreshTraversalPreservesTerrainUpdates();
    testMinimapTerrainRevisionTracksNormalizedTileMutations();
    testSharedMinimapTilesInvalidateEveryRetainingMap();
    testTerrainObserversTrackDuplicateKeysAndWeakMaps();
    testTerrainObserversDoNotAcquireNavigationLocks();
    testTerrainObserversTrackFinalBulkMembership();
    testSharedMinimapMarkersUseFreshElevationAndDerivedBounds();
    testMinimapMarkerSnapshotTracksMembershipAndElevation();
    testCollapsedMinimapPreservesOrderedRasterWinner();
    testMinimapReplacementIdentityRefreshesCollapsedRaster();
    testRetainedMinimapTextureDoesNotOutliveItsRenderer();
    testMinimapTextureReparentsAcrossLiveAndExpiredGuiOwners();
    testRetainedPopulatedTextureCachesFailClosedAfterGuiExpiry();
    testRetainedGuiReleasesSdlOwnersAtShutdownBeforeLateTextureAndWorkerCleanup();
    test_minimap_consumes_inside_pointer_events_and_preserves_outside_and_wheel();

    testEmptyTextMetricsDoNotLoadTexturesOrEvictValidEntries();

    return finish_tests();
}
