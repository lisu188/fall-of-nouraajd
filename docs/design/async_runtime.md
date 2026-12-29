# Asynchronous desktop runtime

Native engine flows return lazy, move-only `vstd::task<T>` values. Creating a
task does not execute its body. Spawn it through `CGameContext::spawnTask`
to start inline and capture the main-loop scheduler, or `co_await` it from an
existing task to inherit that task's scheduler and cancellation. Own parameters
and callable captures across suspension; a lazy task must never depend on a
temporary coroutine lambda's capture object.

`task_handle<T>` is copyable and supports multiple readers and awaiters for
`void` and copyable values. `ready()` and `get()` describe result settlement.
`finished()`, execution joins, and group completion additionally require the
coroutine body and frame destruction to finish. Cancellation can settle a
result before execution finishes; teardown must wait for execution completion.
`whenAll` retains input order and, after failure, cancels and drains remaining
children before propagating the error.

Use `vstd::post`, `work`, `sleepFor`, `until`, and `nextFrame` for suspension.
Posted work keeps queue snapshot ordering; conditions, timers, and frames retain
their established phases. Continuations resume through the captured scheduler.
Scheduler rejection is an error. One-shot owned callbacks use
`std::move_only_function<void()>`; reusable observers retain owning captures.

Synchronous Python entry points retain their existing names and return types.
Only these boundaries call `game_async::wait` or `run` and pump the main loop.
Normal modal boundaries drive frames; the synchronous map-turn boundary uses
`WaitMode::PostedWork` to avoid recursive rendering. Blocking boundary sleeps
release the GIL. Native coroutine callers await asynchronous APIs directly.

Desktop frame boundaries share `game_async::runFrame`. It drains successive
ready-work snapshots before rendering, stopping when idle, after 1,024 passes,
or after a cooperative 4 ms budget. Each snapshot still services input, ready
conditions, and due timers; one callback can exceed the time budget. Remaining
work continues on the next frame. Nested modal boundaries have independent
budgets, while `nextFrame` and movement presentation still await actual frames.

Gameplay uses `controlAsync`, `findNextStepAsync`, and `CMap::moveAsync`.
Controller plans start together, then the main thread commits in actor order
after checking origin, identity, map, and transition generation. GUI movement
uses bounded loops that await turns. Deferred signals and refreshes remain
batched, and queued work cancelled before execution skips its body.

`CMap::movePresentedAsync` also accepts ordered pre-step barriers and a final
presentation join. The GUI uses these to overlap independent movement animations
without running movement or gameplay hooks concurrently. Interaction boundaries
flush the earlier group before the next commit. The turn stays active through
the final join; cancellation or stale ownership clears every pending overlay.

Every game context owns its tasks. Shutdown marks it inactive, advances its
transition generation, rejects new work, disconnects observers, and requests
cooperative cancellation. Running work finishes or observes its stop token.
Shutdown from a task, including a task beneath a synchronous nested boundary,
defers final teardown rather than joining itself. Independent teardown state
retains GUI, maps, providers, and scripting owners until execution finishes;
Python state is released afterward. Repeated shutdown is harmless.

GUI modal methods expose `*Async` counterparts. Their coroutine frames own
panels, close them on cancellation or failure, and release text-input state.
Detached deferred widget initialization uses weak ownership. Linked widgets
always use the context task group; standalone widgets own a fallback group.
`showMessageLater` starts an owned modal task without pumping and rejects closed
contexts, including calls through retained Python wrappers. Python `CGame.post`
and `runUiFlowLater` defer owned callbacks through the session; callback flows
may return generators, and shutdown cancels queued captures before invocation.

Pause, save, defeat recovery, and prepared campaign callbacks use a `CScriptFlow` driven
by `CGuiHandler::runScriptFlowAsync`. Python generators yield owned JSON modal
requests; native code awaits each modal and sends its answer back. Ordinary
modal failures enter the generator's existing exception branches. Cancellation
and scheduler rejection propagate. Flow state holds a weak game reference and
closes the generator under the GIL. Save-status text belongs to the native GUI
handler so temporary Python wrappers do not shorten its session lifetime.

Python scripts post session work through `CGame.post(callback)` or
`runUiFlowLater(callback)`. Both defer the callback to a posted task, retain its
captures, reject a closed session, and release cancelled callbacks without
invoking them. UI callbacks return a generator that yields modal requests;
ordinary callbacks return `None`. Artifact choices use this generator path,
while the global event-loop adapter remains available to external consumers.

Native event, tile-step, item-use, pickup, and destruction paths await their
hooks. Authored Python hooks use `@resumableHook`, which retains the synchronous
name and installs a `<name>Flow` generator for native callers. Object hooks
finish before the trigger snapshot is captured; captured triggers run in order.
Context shutdown stops subsequent hook phases even when the caller owns a
separate task group. Native item subclasses that customize pickup override
`onEnterAsync`; the default native item implementation awaits destruction after
transferring the original shared item into inventory.

Flow JSON carries operation-local object tokens rather than serialized copies.
`takeObjectArgument` consumes each token once and checks its native type and
session before use. Advancing or closing a flow releases unused token owners.
Concurrent use of the same inventory item is rejected while its hook is pending;
cancellation releases that guard and closes the modal. Disposable items are
removed after successful hook completion with fresh ownership and session checks.

Quest reward generators yield `gui.questCommitted` after reward mutations and
before a receipt. Cancellation before that marker leaves the quest active;
cancellation after it settles completed membership once. Shutdown avoids new
Python journal hooks while preserving already committed membership. Map removal
similarly finalizes detached ownership on cancellation and preserves an actor
that its destruction hook has respawned.

Chapter transitions await presentation against the complete source map, then run
`commitBeforeEntry` synchronously before the destination swap. Native
`attachPlayerAsync` installs destination ownership, controllers and normalized
entry coordinates before its first suspension, then awaits tile and entry hooks
once. Source-map coordinates are not destination leave cells or combat retreat
points. Failed or cancelled entry restores the source player identity and
coordinates before reporting failure; pending campaign state stays durable
through any destination entry receipt.

Named spawns from authored flows use `addObjectByNameAsync`: check walkability,
construct, register, then await movement of that same object. Arrival hooks stop
when the captured map or session generation changes. Cancelling an already
resolved fight settles its reward once and drains mandatory destruction/respawn
cleanup before execution completes. A destruction hook may still await its own
receipt; context shutdown cancels that owned cleanup and closes the receipt.

## Authoring resumable sequences

Use `@resumableHook` on a generator when the native caller offers a flow hook.
The decorator preserves the synchronous method for scripts, console commands and
MCP. Compose generators with `yield from` inside the hook. Calling the synchronous
method from a generator would pump an additional event loop.

The `game` module provides `askPlayer(question)`, `showMessage(message)`,
`moveActor(actor, x, y, z)`, `checkObjectives(player)` and
`waitMilliseconds(state)`. A standalone timer takes the session's native
`CWaitState`. For a timed sequence that can be saved, keep its stage and timer
on a persistent map or coordinator. Use the same key on every entry.

```python
from game import ScriptSequence, askPlayer, checkObjectives, moveActor, resumableHook, showMessage

@resumableHook
def onEnter(self, event):
    sequence = ScriptSequence(self.getMap(), "arrivalStage")
    if event.getCause() is not sequence.player:
        return
    if sequence.at(""):
        if not (yield from askPlayer("Cross the courtyard?")):
            return
        if not sequence.advance("", "walking"):
            return
    if sequence.at("walking"):
        destination = self.getMap().getObjectByName("courtyardGate").getCoords()
        here = sequence.player.getCoords()
        if (here.x, here.y, here.z) != (destination.x, destination.y, destination.z):
            yield from moveActor(sequence.player, destination.x, destination.y, destination.z)
        if not sequence.advance("walking", "waiting"):
            return
    if sequence.at("waiting"):
        if not (yield from sequence.wait("waiting", "arrived", 250)):
            return
    if sequence.at("arrived"):
        yield from checkObjectives(sequence.player)
        if sequence.advance("arrived", "finished"):
            yield from showMessage("The gate is in sight.")
```

This example assumes the map owns a traversable marker named `courtyardGate`
and an entry point that can be invoked again. A save contains the named stage,
the wait marker, and the remaining duration. A resumed hook recreates the
wrapper and reuses the saved timer. Loading alone does not run the script.
A timer accepts 0 to 60,000 milliseconds. Only one waiter may own it at a time.
Put irreversible changes in one synchronous block before yielding. On retry,
verify any previously requested movement or object transfer against world state.

`FlowOwner.isCurrent()` checks the session generation, binding epoch, map and
player, and rejects a pending transition. `ScriptSequence.at` and `advance`
include this check. Candlekeep's six hand-ins reuse their existing saved stages
and grant each reward before awaiting journal processing. A stale continuation
cannot notify a different player. If a flow closes after the reward, the next
journal check can finish the completed objective without granting it again.

The inventory and encounter panels accept one item operation at a time.
Trade confirmations retain the original item instances and prices, balance,
merchant, and player until the answer arrives. Changes to the basket or its
owner require a fresh confirmation. Cancellation releases the panel guard.
