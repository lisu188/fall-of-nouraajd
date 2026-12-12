# First-party C++ review

This inventory covers the active game, Android host, native probes and tests. The review starts from
`22b6245e` and includes the initial pass in #1760. Each file received a source scan for direct allocation,
ownership and casts, uninitialized scalar declarations, thread and guard usage, Python references, virtual
interfaces and coroutine bodies. The lists group files by the design constraints used to review the
results. Retained files needed no change for this pass. Build, runtime and analyzer results are
reported separately on the pull requests.

## Decisions and exceptions

* **R.1, R.20 and C.35.** Resource handles acquire a deleter at acquisition. Reflective and pybind11
  objects keep shared ownership. Gameplay mixins retain public access and use virtual destruction.
  Private constructors in the context and script factories restrict creation. The factory immediately
  hands the resulting pointer to a smart pointer.
* **I.11, F.16 and E.6.** JSON parsers borrow text only during a call. Diagnostics own the bounded
  preview, and legacy by-value functions forward to the implementation. Python override lookup retains
  a strong reference across calls into Python. Its process-lifetime registry avoids destruction after
  interpreter teardown. Platform-specific casts in the resource provider pass code addresses to module
  lookup APIs. CPython type and callback casts follow the C API.
* **CP.20 and CP.22.** Navigation readers use locked queries or value snapshots. Legacy users of the
  borrowed vector must hold the map mutex while concurrent edits are possible. Navigation and signal
  registries use raw addresses only for identity. Signal disconnection compares the receiver address
  so a shared pointer with an aliasing owner still identifies the same listener. A locked registry
  defers reclamation until all nested and overlapping emissions finish. Slots run outside the mutex.
  Each emission considers its original prefix and rechecks the next target before delivery. Event
  hooks finish before the handler captures matching triggers. Pursuit workers read actor positions
  under the navigation mutex. They release it for tile factories and recheck movement before returning
  a step, including when a tile callback moves the actor and reports a blocked destination.
* **C.41, ES.20 and F.53.** Reflection may default-construct GUI and dialogue objects. Initialize scalar
  state at its declaration. Keep construction-time limits and policy fields in the navigation and
  serialization constructors. GUI callbacks pin weak owners for the operation and keep renderer
  lifetimes distinct from texture lifetimes. A generation counter distinguishes a replacement
  drag session even when the widget, item and index stay the same.
* **CP.25 and Per.1.** Scope test writers and restore RNG, preferences and working directories even
  during unwinding. Some tests intentionally join a worker while the GIL is released or at a specific
  synchronization point. The standalone C++17 JSON probes override allocation functions to measure
  parser work. Native crash diagnostics and platform profile adapters keep their ABI conversions.

## Repeatable checks

The static workflow compares diagnostics from the same toolchain against the Git base. The selected
checks cover ownership, polymorphic destruction, member initialization, dangling handles, moves,
overrides and null pointers. Review the finding reports and the expected source list alongside the job
result. A failed parse or missing target cannot establish a clean baseline. The wider advisory checks,
native tests, performance budgets, coverage and isolated MCP routes supply separate evidence.
The Linux engine and unit jobs use separate non-unity target lists. Standalone JSON, SDL and
profiling targets retain their own flags. Windows profiles run only for affected inputs on a PR.
The Android APK job checks the host and toolchain probe. The Android engine jobs reuse its Gradle
compilation database and header directories. They validate the complete engine source list before
dividing the selected files among at most four workers. Each worker compares the same files at the
base and candidate revisions, using the NDK from the build.

See the [C++ Core Guidelines](https://isocpp.github.io/CppCoreGuidelines/CppCoreGuidelines).

## Reviewed analyzer findings

The Linux scan used Clang 20.1.2 with libstdc++ 15. The Android toolchain scan used NDK Clang 21.
Locations refer to the audit at `84d5b8f5`. Each expression is also present at `22b6245e`.
The CI comparison records line, column, diagnostic, check and source context for both revisions.
It still reports additional occurrences. No suppression is needed for these cases.

| Location | Check | Reason to retain |
| --- | --- | --- |
| `src/object/CGameObject.cpp:51` | `cppcoreguidelines-owning-memory` | The shared override registry outlives CPython. Destroying its Python objects after finalization is unsafe. |
| `tests/unit/test_core.cpp:1810` | `bugprone-use-after-move` | The test reads the game only in the branch that retained it. The destruction branch checks the weak owner. |
| `tests/unit/test_core.cpp:2907` | `bugprone-use-after-move` | A const rvalue must select the copying overload. Inspecting the source verifies that contract. |
| `tests/unit/test_core.cpp:2928` | `bugprone-use-after-move` | The test checks the moved-from shared pointer for validity before reusing its pointee and verifying envelope independence. |
| `tests/unit/test_core.cpp:2972` | `bugprone-use-after-move` | A rejected snapshot must retain the original pointer and contents. The assertion checks this failure guarantee. |
| `tests/unit/test_navigation_search.cpp:210` | `cppcoreguidelines-pro-type-member-init` | The Dijkstra oracle fills all distances with the maximum value immediately, then sets the start cost to zero. |
| `tests/unit/test_navigation_snapshot.cpp:538` | `cppcoreguidelines-pro-type-member-init` | The terrain loop assigns each passability flag before using it. Later queries run after the loop finishes. |
| `tests/unit/test_navigation_snapshot.cpp:567` | `cppcoreguidelines-pro-type-member-init` | Each matrix row starts with a full infinity fill and a zero diagonal before edge insertion. All rows are ready before relaxation. |
| `scripts/pursuit_profile/profile.cpp:50` | `cppcoreguidelines-pro-type-member-init` | The profiler value-initializes the data with `make_unique<Data>()` and copies the map revision before populating the snapshot. |
| `tests/json/JsonParseRegression.cpp:25` | `cppcoreguidelines-owning-memory` | The replacement allocation function must avoid recursive allocation while it exercises a nested parse. It transfers the raw block to the C++ caller. |
| `tests/json/JsonParseRegression.cpp:40-43` | `cppcoreguidelines-owning-memory` | The scalar, array, sized scalar and sized array delete functions each free the block returned by the replacement allocator. Their signatures follow the global allocation API. |
| `tests/json/JsonParseBenchmark.cpp:29` | `cppcoreguidelines-owning-memory` | The standalone benchmark counts allocations inside the replacement allocator. It hands each measured block to the caller. |
| `tests/json/JsonParseBenchmark.cpp:39-42` | `cppcoreguidelines-owning-memory` | All four delete variants pair with the benchmark's allocation function. A second allocation here would perturb the measured counts. |
| `android/tests/toolchain.cpp:83` | `bugprone-use-after-move` | The toolchain test verifies that the source callback is empty and the destination is callable after transfer. |

## File dispositions

301 files reviewed. 87 changed relative to `0a2d98ac`. The 297 files in the planning inventory
include the first two headers from #1760. Three more headers support Android and native test fixtures.
We also reviewed the 38 C++ changes in #1766, including the new `CUiTheme.cpp`. The theme helpers
borrow textures from the cache for synchronous draws. The updated main branch already handles
SDL modifier flags in the campaign browser. The shared drawing helper skips a translucent fill if
the previous renderer state cannot be read. Scoped restoration also covers interrupted draws.

### `src/core/bindings/` (8)

Python signatures, downcasts, default arguments and exception translation.

Changed (1)

- `CModuleWorld.cpp`

Retained (7)

- `CModuleBindings.h`, `CModuleCallbacks.h`, `CModuleCreatures.cpp`, `CModuleFoundation.cpp`
- `CModuleGameplay.cpp`, `CModulePanels.cpp`, `CModuleServices.cpp`

### `src/core/` (73)

Engine ownership, type registration, loading and synchronization.

Changed (14)

- `CController.cpp`, `CController.h`, `CGame.h`, `CJson.h`, `CJsonUtil.h`
- `CLoader.cpp`, `CMap.cpp`, `CMap.h`, `CNativeCombatFacts.cpp`
- `CPathFinder.cpp`, `CProvider.cpp`, `CPythonOverrides.h`, `CScopeExit.h`
- `CSerialization.h`

Retained (59)

- `CAsync.h`, `CConcepts.h`, `CCoreTypeRegistration.cpp`
- `CExport.h`, `CFuture.cpp`, `CGame.cpp`, `CGameContext.cpp`
- `CGameContext.h`, `CGameplayTypeRegistration.cpp`, `CGameplayTypeTable.h`, `CGeneratedName.h`
- `CGlobal.h`, `CJson.cpp`, `CJsonParseDiagnostics.h`, `CList.cpp`
- `CList.h`, `CLoader.h`, `CModule.cpp`, `CModuleEntry.cpp`
- `CModuleInit.h`, `CModuleRuntime.cpp`, `CMonotonicClock.h`, `CMovementPresenter.h`
- `CNativeCombatFacts.h`, `CNavigation.cpp`, `CNavigation.h`, `CNavigationFlow.cpp`
- `CNavigationFlow.h`, `CNavigationSearch.cpp`, `CNavigationSearch.h`, `CPathFinder.h`
- `CPlatformResources.cpp`, `CPlaytestTrace.cpp`, `CPlaytestTrace.h`, `CProvider.h`
- `CPythonDiagnostics.h`, `CRuntimeBridge.cpp`, `CRuntimeBridge.h`, `CSaveFormat.cpp`
- `CSaveFormat.h`, `CSceneManager.cpp`, `CSceneManager.h`, `CScript.cpp`
- `CScript.h`, `CSdlInput.h`, `CSdlStatus.h`, `CSerialization.cpp`
- `CSlotConfig.cpp`, `CSlotConfig.h`, `CStats.cpp`, `CStats.h`
- `CTags.cpp`, `CTags.h`, `CTypeRegistration.h`, `CTypes.cpp`
- `CTypes.h`, `CUtil.cpp`, `CUtil.h`, `CWrapper.h`

### `src/gui/` (84)

SDL lifetimes, view state, input callbacks and capture safety.

Changed (26)

- `CAnimation.h`, `CGui.cpp`, `CGui.h`, `CLayout.h`
- `CRenderContext.cpp`, `CSdlDraw.h`, `CSdlReadback.h`, `CSdlResources.h`
- `CSdlSurface.h`, `CTextManager.cpp`, `CTextureCache.cpp`, `CTextureCache.h`
- `CTextureUtil.cpp`, `CUiPreferences.h`, `CUiTheme.cpp`, `CUiTheme.h`
- `object/CGameGraphicsObject.cpp`, `object/CMinimapGraphicsObject.cpp`, `panel/CGameCharacterPanel.h`, `panel/CGameFightPanel.cpp`
- `panel/CGameInventoryPanel.cpp`, `panel/CGamePanel.cpp`, `panel/CGameTextPanel.h`, `panel/CGameTradePanel.cpp`
- `panel/CListView.cpp`, `panel/CListView.h`

Retained (58)

- `CAnimation.cpp`, `CAnimationTypeRegistration.cpp`, `CDetailViewport.h`, `CGuiTasks.h`
- `CGuiTypeRegistration.cpp`, `CLayout.cpp`, `CMovementAnimation.h`, `CMovementBatch.h`
- `CRenderContext.h`, `CSdlNativeResources.h`, `CSdlRuntime.h`, `CSdlText.h`
- `CSdlTexture.h`, `CSdlTextureSize.h`, `CTextManager.h`, `CTextureUtil.h`
- `CTooltip.cpp`, `CTooltip.h`, `CUiArtwork.h`, `object/CConsoleGraphicsObject.cpp`
- `object/CConsoleGraphicsObject.h`, `object/CGameGraphicsObject.h`, `object/CGuiWidgetTypeRegistration.cpp`, `object/CMapGraphicsObject.cpp`
- `object/CMapGraphicsObject.h`, `object/CMinimapGraphicsObject.h`, `object/CProxyGraphicsObject.cpp`, `object/CProxyGraphicsObject.h`
- `object/CProxyTargetGraphicsObject.cpp`, `object/CProxyTargetGraphicsObject.h`, `object/CSideBar.cpp`, `object/CSideBar.h`
- `object/CStatsGraphicsObject.cpp`, `object/CStatsGraphicsObject.h`, `object/CWidget.cpp`, `object/CWidget.h`
- `panel/CCreatureView.cpp`, `panel/CCreatureView.h`, `panel/CGameCampaignBrowserPanel.cpp`, `panel/CGameCampaignBrowserPanel.h`
- `panel/CGameCampaignPanel.cpp`, `panel/CGameCampaignPanel.h`, `panel/CGameCharacterPanel.cpp`, `panel/CGameDialogPanel.cpp`
- `panel/CGameDialogPanel.h`, `panel/CGameFightPanel.h`, `panel/CGameInventoryPanel.h`, `panel/CGameLootPanel.cpp`
- `panel/CGameLootPanel.h`, `panel/CGamePanel.h`, `panel/CGameQuestPanel.cpp`, `panel/CGameQuestPanel.h`
- `panel/CGameQuestionPanel.cpp`, `panel/CGameQuestionPanel.h`, `panel/CGameTextPanel.cpp`, `panel/CGameTradePanel.h`
- `panel/CGuiPanelTypeRegistration.cpp`, `panel/CManagementActions.h`

### `src/handler/` (25)

Trigger registration, script lifetime, combat and cancellation.

Changed (4)

- `CEventHandler.cpp`, `CEventHandler.h`, `CFightHandler.cpp`, `CGuiHandler.cpp`

Retained (21)

- `CFightHandler.h`, `CGuiHandler.h`, `CHandler.h`, `CHandlerTypeRegistration.cpp`
- `CObjectHandler.cpp`, `CObjectHandler.h`, `CQuestHandler.cpp`, `CQuestHandler.h`
- `CRngHandler.cpp`, `CRngHandler.h`, `CScriptHandler.cpp`, `CScriptHandler.h`
- `CSevenSunsDialogue.cpp`, `CSevenSunsDialogue.h`, `CSevenSunsMerchantDialogue.cpp`, `CSevenSunsMerchantDialogue.h`
- `CSevenSunsMerchantStock.cpp`, `CSevenSunsMerchantStock.h`, `CSevenSunsMerchantStockData.h`, `CTooltipHandler.cpp`
- `CTooltipHandler.h`

### `src/object/` (40)

Polymorphism, owner references and reflected object invariants.

Changed (19)

- `CBuilding.h`, `CCreature.cpp`, `CCreature.h`, `CCreatureClass.h`
- `CCreatureClassTrack.h`, `CCreatureRace.h`, `CCreatureTemplate.h`, `CDialog.h`
- `CEffect.h`, `CEvent.h`, `CGameObject.cpp`, `CGameObject.h`
- `CInteraction.h`, `CMapObject.h`, `CMarket.h`, `CPlayer.cpp`
- `CTile.h`, `CTrigger.cpp`, `CTrigger.h`

Retained (21)

- `CBuilding.cpp`, `CCreatureClass.cpp`, `CCreatureClassTrack.cpp`, `CCreatureRace.cpp`
- `CCreatureTemplate.cpp`, `CDialog.cpp`, `CEffect.cpp`, `CEvent.cpp`
- `CInteraction.cpp`, `CItem.cpp`, `CItem.h`, `CMapObject.cpp`
- `CMarket.cpp`, `CObject.h`, `CObjectTypeRegistration.cpp`, `CPlayer.h`
- `CQuest.cpp`, `CQuest.h`, `CTile.cpp`, `CWaitState.cpp`
- `CWaitState.h`

### `src/platform/` (2)

Interpreter startup, interruption and shutdown order.

Changed (2)

- `android/CAndroidMain.cpp`, `android/CAndroidPython.h`

### `scripts/` (7)

Standalone profiler resources, build assumptions and work counts.

Changed (3)

- `ui_text_profile/ProfileDisplay.h`, `ui_text_profile/choice_profile.cpp`, `ui_text_profile/profile.cpp`

Retained (4)

- `navigation_profile/callgrind.cpp`, `navigation_profile/live-client.cpp`, `navigation_profile/profile.cpp`, `pursuit_profile/profile.cpp`

### `android/` (1)

Toolchain and interpreter lifecycle assertions.

Changed (1)

- `tests/toolchain.cpp`

### `tests/json/` (4)

C++17 parser compatibility and allocator instrumentation.

Retained (4)

- `JsonParseBenchmark.cpp`, `JsonParseRegression.cpp`, `LegacyJsonParser.cpp`, `LegacyJsonParser.h`

### `tests/sdl3/` (7)

Driver isolation, texture ownership and pixel bounds.

Changed (1)

- `test_draw.cpp`

Retained (6)

- `test_clock.cpp`, `test_input.cpp`, `test_render_context.cpp`, `test_runtime.cpp`
- `test_text.cpp`, `test_texture.cpp`

### `tests/unit/` (50)

RAII fixtures, explicit thread joins and behavior guards.

Changed (16)

- `ScopedEnvironmentVariable.h`
- `ScopedRng.h`, `test_controller.cpp`, `test_core.cpp`, `test_generated_names.cpp`
- `test_gui.cpp`, `test_handler.cpp`, `test_map.cpp`, `test_object.cpp`
- `test_render_context_performance.cpp`, `test_resource.cpp`, `test_serialization_performance.cpp`, `test_ui_foundations.cpp`
- `test_engine_hotspot_performance.cpp`, `test_ui_frontend.cpp`, `test_vstd.cpp`

Retained (34)

- `core_concept_contracts.h`, `native_combat_attempt_regression.h`, `native_combat_boundary_regression.h`, `native_combat_effect_runner_regression.h`
- `native_combat_facts_regression.h`, `native_crash_diagnostics.h`, `native_test_profile.h`, `native_test_profile_fixture.cpp`
- `random_map_optimization_main.cpp`, `seven_suns_merchant_fixture.h`, `seven_suns_merchant_stock_cases.h`, `seven_suns_warning_fixture.h`
- `simulation_region_main.cpp`, `stat_composition_fixture.h`, `test_allied_combat.cpp`
- `test_gameplay_type_registration.cpp`, `test_gui_drag_proxy.cpp`, `test_gui_movement.cpp`, `test_harness.h`
- `test_monster_balance.cpp`, `test_navigation_flow.cpp`, `test_navigation_preview.cpp`, `test_navigation_search.cpp`
- `test_navigation_snapshot.cpp`, `test_pathfinder_performance.cpp`, `test_performance.cpp`, `test_random_dungeon.cpp`
- `test_random_map_optimizations.cpp`, `test_sdl_helpers.h`, `test_simulation_regions.cpp`, `test_tile_recipes.cpp`
- `test_ui_dialogue.cpp`, `test_ui_management.cpp`, `test_ui_navigation.cpp`
