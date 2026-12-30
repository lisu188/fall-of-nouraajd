# Copyright (C) 2026 Andrzej Lis
# SPDX-License-Identifier: GPL-3.0-or-later

import csv
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))

from tests.cpp_bindings import registrationTokens

# Ordered native cases on main e3d3c90, before adding diagnostic wrappers.
BASELINE_CASES = {
    "handler": (36, "133d76b3db645f21a09e2b55fc738f481318a97c42532b80bb67edba5354a89d"),
    "map": (49, "17f592c7f09a057f9c3249babde697470899143ffda78688662f61ab5cfbdf9e"),
}
ADDITIONAL_CASES = {
    "handler": (
        "testScriptFlowBootstrapDoesNotRequireGameplayModule",
        "testSyncGuiWaitReleasesLastGameOwner",
        "testItemBonusesAndInventoryComparisonsUseTheSameStatLabels",
        "testHeadlessLootOwnershipForPlayerAndOtherCreatures",
        "testObjectEntryTracePreservesActualCauseAndContactBeforeNpcDeparture",
        "testObjectEntryTraceRequiresOptInAndCanonicalColocatedCause",
        "testAsyncObjectEntryTraceWaitsForHooksAndPreservesContactOnResume",
        "testFightPanelUsesTheTargetAtConfirmation",
        "testEffectTickCappingAndExpiryIgnoreAllocationOrder",
        "testEffectTickLethalityTimingAndCasterIgnoreAllocationOrder",
        "testDuplicateDefeatRejectsDuringRealLootAndRemoval",
        "testConcurrentPlayerDefeatPublishesOnlyRecoveredReceipt",
        "testDefeatCancellationAndFailureDrainOwnedRecovery",
        "testRecursiveDefeatRejectsBeforeItsOwnRecovery",
        "testOverlappingEncounterCannotStartSharedControllers",
        "testDefeatAdmissionRefusalAndAbandonedOwnersPreserveBoundaries",
        "testFailedOrdinaryDefeatRequiresVerifiedRestore",
        "testDefeatCallbackShutdownKeepsContextTaskAncestry",
        "testEncounterParticipantClaimsReleaseAfterThrowAndCancel",
        "testEncounterOwnershipIgnoresSanitizedIneligibleCandidates",
        "testDefeatRecoveryCertificationRejectsReplacedOrUnfinishedOwners",
        "testInternalDefeatLeaseSurvivesParentControllerCleanup",
        "testOwnedDefeatStopsAfterCallbackPublicationBeforeFurtherRewards",
        "testOwnedDefeatLootContinuationRejectsStalePublicationAndCancellation",
        "testOwnedDefeatRemovalCannotCertifyAnAwayBackPublication",
        "testOwnedDefeatGuardsLazyRngFactoryEnumeration",
        "testOwnedDefeatStopsBeforeSecondRandomLootFactory",
        "testOwnedDefeatNestedFactoryStopsBeforeNextPropertyAndConstructor",
        "testOwnedDefeatFirstMetadataCallbackStopsBeforeSecondMetadataAndSetter",
        "testOwnedDefeatCodecBoundaryPreservesOriginalFailureAndStopsContinuation",
        "testOwnedDefeatGraphActorBindingPreservesPrimaryBeforeRootAndProperties",
        "testScopedEquipmentTailStopsAfterCallbackInvalidation",
        "testQueuedSceneTransitionWaitsForOwnedDefeatAndControllerCleanup",
        "testQueuedSceneCombatDeferralReleasesAfterThrowAndKeepsDirectReplacementCancellation",
        "testOwnedDefeatPresentationFollowsSuccessfulControllerCleanup",
        "testPublicDefeatPreservesItsIndependentPostedPresentation",
        "testAsyncCombatAwaitsLootWithoutPumpingOrGrantingRewardsEarly",
        "testWorkerStartedCombatDefersControllerAndPanelCreationToMain",
        "testOwnedLootCancellationCompensationRetainsExactItemsAndRejectsUncertainReplay",
        "testCancelledLootSettlesStartedRewardsOnceAndSkipsQueuedCombat",
        "testAsyncEventsAwaitOrderedTriggerSnapshotsAfterObjectHooks",
        "testAsyncLeaveHooksRejectStaleMovesAndCleanCancellation",
        "testArrivalHooksRejectChangedMapAndGeneration",
        "testAsyncNamedSpawnsAwaitEntryWithoutPumping",
        "testDisposableItemCommitConsumesBeforeReceiptsAndCancellation",
        "testScriptCallbackFlowUsesInitializedUiModule",
        "testItemPositionCommitOwnsConsumptionBeforeArrivalCancellation",
        "testIndividualQuestCancellationHonorsExplicitRewardCommit",
        "testAsyncRemovalAwaitsDestroyHooksAndFinalizesCancellation",
        "testAsyncEventHooksStopAfterContextShutdown",
        "testAsyncCombatTraceCapturesResourcesBeforeControllerSuspension",
        "testSaveAdmissionRejectsBeforeQuestAndGraphWork",
        "testSaveAdmissionOwnersMovesAndSnapshots",
        "testSaveAdmissionSurvivesMapAndGameOwnerChanges",
        "testSaveAdmissionQuarantineRequiresVerifiedInstall",
        "testAuthoredNativeSavePolicyIsStrictAndPrecedesObjects",
        "testVerifiedRestoreReappliesAuthoritativeNativeSavePolicy",
        "testVerifiedLoadResumePolicyIsStrictAndPrecedesObjects",
        "testVerifiedLoadResumesActualFlowOnlyAfterPostedLeaseRelease",
        "testVerifiedLoadResumeRejectsSupersededWeakBindings",
        "testUnverifiedOrRejectedLoadsNeverDispatchResume",
        "testWaitStateSnapshotsPreserveRemainingDurationWithoutRebasingLiveTime",
        "testWaitStateRejectsInvalidDurationsMutationsAndDuplicateLeases",
        "testScriptWaitForeignObjectFailureRoundTripsSynchronously",
        "testScriptWaitFlowCompletesAndRejectsInvalidObjectArguments",
        "testScriptWaitSurvivesFailedSaveResourceBindingWithoutDispatchingMapChanges",
        "testScriptWaitCancellationAndMapBindingLossFreezeRemainingTime",
        "testSyncScriptWaitReleasesTheFinalGameOwner",
        "testCommittedOffensiveInteractionRetainsActualAggressor",
        "testNativeCombatRollDistinguishesZeroHitFromMissAndPreservesDice",
        "testNativeDamagePacketAndEffectCasterDoNotInferHitsFromHp",
        "testNativeUseActionRetainsMissAndReversedArmorCause",
        "testCombatObserversRunAfterAllDamageAndProcsAndStopAfterInvalidation",
        "testCombatObserverRegistrationUsesStableSnapshotAndImmutableFactCopies",
        "testCombatBatchNestingAbandonmentAndFactCapacity",
        "testNativeEffectRunnerStopsAfterFirstPulseObserverInvalidatesReceiver",
        "testNativeEffectRunnerOptOutRetainsBothTicks",
        "testNativeEffectRunnerCancelsOpponentAndAllyActionTails",
        "testNativePublishingNestedActionsAreNonrecursiveBoundedAndRecoverable",
        "testNativeCombatScopeDepthLimitAndThrowingObserverRecovery",
        "testSevenSunsWarningRetiredActorEffectCycleEndsWithItsMapWhileGameLives",
        "testSevenSunsWarningRestoredWholeMapOwnsAndReleasesRetiredEffectCycles",
        "testSevenSunsWarningOldMapCleanupPreservesActorAdoptedByAnotherLiveMap",
        "testSevenSunsWarningDefaultMapSnapshotOmitsTheEmptyRetirementCollection",
        "testSevenSunsWarningReflectedOwnerTamperingQuarantinesAndStillCleansCycles",
        "testSevenSunsWarningSwallowedNestedBeginCannotAcknowledgeRetirement",
        "testSevenSunsWarningOtherUnsafeQuarantineCannotBecomeSuccess",
        "testSevenSunsWarningCapacityPreflightNeverPublishesAnUnreadableOwnResult",
        "testSevenSunsWarningRejectsOverflowingJsonAuthorityInsteadOfAliasingLowBits",
        "testSevenSunsWarningUiFlowDispatchOwnsTokensAndRejectsOversizedSourceEdges",
        "testSevenSunsWarningJournalMembershipLossCannotBecomeAcceptedRetirement",
        "testSevenSunsWarningSharedNamesIgnoreAsciiCaseAndRejectAmbiguousAliases",
        "testSevenSunsWarningEveryReachableDefaultGlobalPathUsesNativeCursor",
        "testSevenSunsWarningRetiresSameLivingActorAndPublishesOneJournal",
        "testSevenSunsWarningCommittedChoiceSurvivesCancellationAndRemainsSaveable",
        "testSevenSunsWarningRefusesWrongSourceAndMapAwayBackBeforeCommit",
        "testSevenSunsWarningRejectsWrongRevisionAndSourceConditionalEdge",
        "testSevenSunsWarningReplayRequiresExactRetainedOwnerAndCreatesNothing",
        "testSevenSunsWarningClassifiesPendingAndOrphanStateBeforeMissingPlayer",
        "testSevenSunsWarningPostRemovalFailureQuarantinesAndPreservesPrimaryError",
        "testSevenSunsWarningJournalFactoryFailureCannotAcknowledgeEscape",
        "testSevenSunsWarningRetainedActorEffectAliasesRoundTrip",
        "testSevenSunsWarningSessionDoesNotKeepClosedGameAlive",
        "testSevenSunsWarningUsesSharedSourceGlobalsWithoutClampingOrDroppingScopes",
        "testSevenSunsMerchantRejectsUnsignedDumpAliasingBeforeSourceAuthority",
        "testSevenSunsStockExhaustive8000FiniteOutcomesAndInputBounds",
        "testSevenSunsStockPreparedFourLineagesUseRealWeaponAndConcretePossessions",
        "testSevenSunsStockPreparedRejectsControllerActionAndInitialMetadataChanges",
        "testSevenSunsStockSettledValidationAllowsActualMutableHealthInventoryAndEquipment",
        "testSevenSunsStockMatchingActorAndClockForgeryCannotPassFiniteReplay",
        "testSevenSunsStockFailedUnpublishedSelfEffectExpiresWithMapWhileGameLives",
        "testSevenSunsStockStagedLifetimeRespectsRealForeignMapAdoption",
        "testSevenSunsStockNaturalReplacementActualDefeatAwards420ExactlyOnce",
        "testSevenSunsStockForgedDedicatedDefeatCannotFallBackToGenericXp",
        "testSevenSunsMerchantAllThirteenPathsCoverTwentyFourNativeEdges",
        "testSevenSunsMerchantInitiationCancelReopenAndLegacyRefusalAreOwned",
        "testSevenSunsMerchantCoordinatorReplacesOnlyTheActiveSourceFloorWithoutCredit",
        "testSevenSunsMerchantSharedGlobalsKeepSourceOrderCaseAndOtherScopes",
        "testSevenSunsMerchantRejectsStaleEpochRegionActorPlayerAndRevision",
        "testSevenSunsMerchantFactoryReentryOrOwnerMutationCannotAcknowledgeReplacement",
        "testSevenSunsMerchantAdmissionAndLegacyEligibilityRetryWithoutMutation",
        "testSevenSunsMerchantFailureAfterDetachQuarantinesBothRetainedOwners",
        "testSevenSunsMerchantRepeatedSettlementNeverReseedsChangedOrDefeatedStock",
        "testSevenSunsMerchantMissingAttackWitnessNeverUsesDamageAsRevealAuthority",
        "testSevenSunsMerchantIdleFlowDoesNotRetainGameOwner",
        "testSevenSunsMerchantCombatParticipantClaimRetriesBeforeQuietRemoval",
        "testSevenSunsMerchantNativeUiFlowOwnsCursorClosesAndRejectsOversizedEdges",
        "testSevenSunsMerchantRetiredOldEffectCycleEndsWithMapWhileGameLives",
        "testSevenSunsMerchantWholeMapCodecPreservesOldNewAliasesAndOnceOwnedReceipt",
        "testSevenSunsMerchantRevisionLimitRefusesWithoutUnreadableOwnOutput",
    ),
    "map": (
        "testNewSessionClearsQuitLatch",
        "testMapMoveDiscardsReplacedControllerPlan",
        "testMapMoveSnapshotsActorsBeforeInlinePlans",
        "testCancelledAsyncCombatRestoresPlayerOrigin",
        "testTerrainRotationVariationIsDeterministicAndMapScoped",
        "testStaticTerrainNativeLookupSnapshotAndCanonicalOverlay",
        "testStaticTerrainStrictAdmissionAndLegacyMapCompatibility",
        "testStaticTerrainRealSaveReloadPreservesMaterializedMutation",
        "testMapMoveRejectsPlayerPlanCapturedBeforeSynchronousRespawn",
        "testMapAssignedPlayerQueryDoesNotAdoptOrRepairRegisteredPlayer",
        "testMapAssignedPlayerQueryExposesMismatchAndTracksExplicitTransfers",
        "testMapPlayerCacheMissPreservesValidControllerIdentity",
        "testMapMoveRejectsPlayerPlanSuspendedBeforeCommit",
        "testMapMoveRejectsPlayerPlanSuspendedDuringLeaveHook",
        "testMapPausedPlayerControllerRoundTripsWithoutReset",
        "testMapPermanentPlayerDeathPreservesOptInNativeDefeat",
        "testMapPermanentPlayerDeathRoundTripsThroughNativeSerialization",
        "testDefeatedPlayerSurvivesNativeSavedMapRestorationWithoutResurrection",
        "testDefeatedPlayerRestorationRejectsInvalidAliasesWithoutChangingTheActiveMap",
        "testMapTerminalPlayerSettersPreserveInstalledSnapshot",
        "testExplicitPlayerReplacementReleasesRetainedTerminalOwnership",
        "test_scene_manager_awaits_preparation_and_rolls_back_errors",
        "testSceneCompletionOwnsSkippedLazyChildren",
        "testSceneCommitRunsAfterPreparationAndBeforeQueuedObservers",
        "testAsyncGameStartOwnsSuspendedEntryAndRollsBackCancellation",
        "testAsyncRandomEncountersStopBeforeAnotherStaleRoomOrRngDraw",
        "testAsyncObjectCreationSuspendsWithoutNestedPumpingAndRejectsStaleMovement",
    ),
}


class NativeTestProfileSourceTest(unittest.TestCase):
    def testScriptFlowFailureMessageUsesANoinlineSynchronousCatchWithoutChangingRethrows(self):
        header = (ROOT / "src/core/CAsync.h").read_text(encoding="utf-8")
        signature = re.search(r"inline\s+std::string\s+activeExceptionMessage\(\)\s*\{", header)
        self.assertIsNotNone(signature, "The synchronous exception-message helper is missing")
        helper = header[signature.end() :].split("\n}\n", 1)[0]
        self.assertEqual("try{throw;}catch(conststd::exception&error){returnerror.what();}", registrationTokens(helper))
        prefix = header[: signature.start()]
        self.assertRegex(
            prefix,
            r"#if defined\(_MSC_VER\)\s+__declspec\(noinline\)\s+"
            r"#elif defined\(__GNUC__\)\s+__attribute__\(\(noinline\)\)\s+#endif\s*$",
        )
        self.assertIn("namespace game_async {", prefix)
        gui = (ROOT / "src/handler/CGuiHandler.cpp").read_text(encoding="utf-8")
        body = gui.split("vstd::task<void> CGuiHandler::runScriptFlowAsync(", 1)[1].split(
            "bool CGuiHandler::waitMilliseconds(", 1
        )[0]
        catch = body.split("} catch (const vstd::task_cancelled &)", 1)[1].split("checkActive();", 1)[0]
        self.assertEqual(
            "{throw;}catch(constvstd::scheduler_rejected&){throw;}catch(conststd::exception&){"
            "if(ownedSevenSuns)throw;failure=game_async::activeExceptionMessage();}",
            registrationTokens(catch),
        )
        self.assertNotIn(".what()", body)
        self.assertIn("request = failure ? flow->fail(*failure) : flow->next(answer);", body)

    def testDialogActionFailureUsesTheSameSynchronousMessageWithoutChangingDisposition(self):
        source = (ROOT / "src/gui/panel/CGameDialogPanel.cpp").read_text(encoding="utf-8")
        body = source.split("vstd::task<void> CGameDialogPanel::selectOptionAsync(", 1)[1].split(
            "bool CGameDialogPanel::event(", 1
        )[0]
        catch = body.split("} catch (const vstd::task_cancelled &)", 1)[1].split("}(this->ptr<CGameDialogPanel>()", 1)[
            0
        ]
        self.assertEqual(
            "{throw;}catch(constvstd::scheduler_rejected&){throw;}catch(conststd::exception&){"
            'vstd::logger::error("Dialog action failed:",game_async::activeExceptionMessage());}',
            registrationTokens(catch),
        )
        self.assertNotIn(".what()", body)

    def testScriptWaitForeignTokenSynchronousControlPrecedesTheUnchangedCoroutineVariants(self):
        handler = (ROOT / "tests/unit/test_handler.cpp").read_text(encoding="utf-8")
        name = "testScriptWaitForeignObjectFailureRoundTripsSynchronously"
        self.assertTrue("void " + name + "() {" in handler, "The synchronous foreign-token control is missing")
        body = handler.split("void " + name + "() {", 1)[1].split("\n}\n", 1)[0]
        tokens = registrationTokens(body)
        self.assertNotIn("co_await", tokens)
        self.assertNotIn("spawnTask", tokens)
        for token in (
            "state->setGame(foreign);",
            "waitCallbackFlow(game,scope,pybind11::make_tuple(nativeFlowObject(state)))",
            "autorequest=flow->next();",
            'request->at("operation").get<std::string>()=="waitMilliseconds"',
            'flow->takeObjectArgument(request->at("args").at(0).at("__nativeObject").get<std::string>())',
            "catch(conststd::invalid_argument&error){rejected=true;failure=error.what();}",
            'failure=="A UI flow object must belong to its game session."',
            "autocompleted=flow->fail(failure);",
            '!completed&&events.size()==3&&events[0].cast<std::string>()=="entered"',
            'events[1].cast<std::string>()==failure&&events[2].cast<std::string>()=="closed"',
            "state->getGame()==foreign&&!state->isRunning()",
        ):
            self.assertIn(token, tokens)
        self.assertLess(tokens.index("flow->next()"), tokens.index("flow->takeObjectArgument("))
        self.assertLess(tokens.index("flow->takeObjectArgument("), tokens.index("flow->fail(failure)"))
        main = handler.split("int main() {", 1)[1]
        self.assertLess(main.index('run("' + name + '"'), main.index('run("testScriptWaitFlowCompletes'))
        self.assertEqual(1, main.count('run("' + name + '"'))
        self.assertIn(name, ADDITIONAL_CASES["handler"])

    def testScriptAndModuleEntrypointsReachConfiguredFixtureValidation(self):
        script = Path(__file__).resolve()
        with tempfile.TemporaryDirectory(prefix="native-profile-entrypoint-") as directory:
            unrelated = Path(directory)
            environment = dict(os.environ)
            environment.pop("PYTHONPATH", None)
            environment["PYTHONDONTWRITEBYTECODE"] = "1"
            environment["GAME_NATIVE_TEST_PROFILE_FIXTURE"] = str(unrelated / "missing-native-fixture")
            for mode in ("script", "isolatedScript", "module"):
                with self.subTest(mode=mode):
                    command = [sys.executable]
                    if mode == "isolatedScript":
                        command.append("-I")
                    command.append("-B")
                    command += ["-m", "tests.test_native_test_profile"] if mode == "module" else [str(script)]
                    command += ["NativeTestProfileRuntimeTest", "-v"]
                    result = subprocess.run(
                        command,
                        cwd=ROOT if mode == "module" else unrelated,
                        env=environment,
                        capture_output=True,
                        text=True,
                        timeout=10,
                    )
                    output = result.stdout + result.stderr
                    self.assertNotEqual(0, result.returncode, output)
                    self.assertIn("Configured native profiling fixture is unavailable:", output)
                    self.assertNotIn("ModuleNotFoundError", output)
                    self.assertIn("Ran 0 tests", output)

    def testScriptEntrypointDoesNotMaskAMissingBindingHelper(self):
        with tempfile.TemporaryDirectory(prefix="native-profile-missing-helper-") as directory:
            root = Path(directory)
            tests = root / "tests"
            tests.mkdir()
            script = tests / "test_native_test_profile.py"
            script.write_bytes(Path(__file__).read_bytes())
            (tests / "__init__.py").write_text("", encoding="utf-8")
            environment = dict(os.environ)
            environment.pop("PYTHONPATH", None)
            environment["PYTHONDONTWRITEBYTECODE"] = "1"
            result = subprocess.run(
                [sys.executable, "-I", "-B", str(script), "--help"],
                cwd=root,
                env=environment,
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertNotEqual(0, result.returncode)
            self.assertIn("ModuleNotFoundError: No module named 'tests.cpp_bindings'", result.stderr)

    def testWindowsHandlerCrashDiagnosticsAreBoundedGuardedAndPreserveFailure(self):
        helper = (ROOT / "tests/unit/native_crash_diagnostics.h").read_text()
        handler = (ROOT / "tests/unit/test_handler.cpp").read_text()
        self.assertRegex(handler, r'#if defined\(_WIN32\)\s+#include "native_crash_diagnostics.h"\s+#endif')
        main = handler.split("int main() {", 1)[1]
        self.assertRegex(
            main,
            r"^\s*#if defined\(_WIN32\)\s+native_test_diagnostics::installWindowsHandlerCrashDiagnostics\(\);\s+#endif",
        )
        self.assertLess(main.index("installWindowsHandlerCrashDiagnostics"), main.index("pybind11::scoped_interpreter"))
        body = handler.split("void testWaitStateRejectsInvalidDurationsMutationsAndDuplicateLeases() {", 1)[1].split(
            "\n}\n", 1
        )[0]
        marker = "[handler-test] BODY testWaitStateRejectsInvalidDurationsMutationsAndDuplicateLeases"
        self.assertEqual(1, handler.count(marker))
        self.assertLess(body.index(marker), body.index("auto now"))
        callback = helper.split("inline LONG CALLBACK logWindowsHandlerCrash(", 1)[1].split(
            "inline void installWindowsHandlerCrashDiagnostics", 1
        )[0]
        for token in (
            "case EXCEPTION_ACCESS_VIOLATION:",
            "InterlockedCompareExchange(&reported, 1, 0)",
            "constexpr ULONG MAX_HANDLER_CRASH_FRAMES = 32;",
            "void *frames[MAX_HANDLER_CRASH_FRAMES]{};",
            "CaptureStackBackTrace(0, MAX_HANDLER_CRASH_FRAMES, frames, nullptr)",
            "index < count && index < MAX_HANDLER_CRASH_FRAMES",
            "return EXCEPTION_CONTINUE_SEARCH;",
        ):
            self.assertIn(token, callback)
        self.assertNotIn("EXCEPTION_CONTINUE_EXECUTION", callback)
        self.assertNotIn("reported = 0;", callback.split("InterlockedCompareExchange", 1)[1])
        self.assertNotIn("throw", callback)
        frame = helper.split("inline void writeHandlerCrashFrame(", 1)[1].split(
            "inline LONG CALLBACK logWindowsHandlerCrash", 1
        )[0]
        for token in (
            "GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT",
            '"[handler-crash]',
            "rva=0x%llx",
            "char line[512]{};",
            "WriteFile(GetStdHandle(STD_ERROR_HANDLE)",
        ):
            self.assertIn(token, frame)
        installer = helper.split("inline void installWindowsHandlerCrashDiagnostics() {", 1)[1].split("\n}", 1)[0]
        self.assertIn("SEM_NOGPFAULTERRORBOX", installer)
        self.assertIn("AddVectoredExceptionHandler(1, logWindowsHandlerCrash)", installer)
        for forbidden in ("DbgHelp", "StackWalk", "SymInitialize", "LoadLibrary", "system("):
            self.assertNotIn(forbidden, helper)

    def testScriptWaitCrashPhasesAreFlushedBoundedAndPreserveOriginalTestTokens(self):
        handler = (ROOT / "tests/unit/test_handler.cpp").read_text()
        body = handler.split("void testScriptWaitFlowCompletesAndRejectsInvalidObjectArguments() {", 1)[1].split(
            "\n}\n", 1
        )[0]
        marker = "[handler-test] BODY testScriptWaitFlowCompletesAndRejectsInvalidObjectArguments"
        self.assertEqual(1, body.count(marker))
        self.assertLess(body.index(marker), body.index("ScriptFlowNativeObjectTypes types"))
        phases = re.findall(r"SCRIPT_WAIT variant=%d phase=([a-z-]+)\\n", body)
        self.assertEqual(["begin", "arguments-ready", "spawned", "settled", "cleared"], phases)
        self.assertEqual(9, body.count("std::fflush(stderr)"))
        self.assertIn("for(intvariant=0;variant<9;++variant)", registrationTokens(body))
        for before, after in (
            ("ScriptFlowNativeObjectTypes types", "setup=native-types-ready"),
            ("setup=native-types-ready", "auto game = makeWindowlessFightGame()"),
            ("auto game = makeWindowlessFightGame()", "setup=game-ready"),
            ("setup=game-ready", "auto foreign = makeWindowlessFightGame()"),
            ("auto foreign = makeWindowlessFightGame()", "setup=foreign-ready"),
            ("setup=foreign-ready", "for (int variant"),
            ("phase=begin", "auto state ="),
            ("phase=arguments-ready", "pybind11::dict scope"),
            ("waitCallbackFlow(game, scope", "phase=spawned"),
            ("phase=spawned", "expect_true(pumpHandlerUntil"),
            ("pending.get()", "phase=settled"),
            ("phase=settled", 'auto events = scope["events"]'),
            ("scope.clear()", "phase=cleared"),
        ):
            self.assertLess(body.index(before), body.index(after))
        stripped = re.sub(
            r'\s*std::fputs\("\[handler-test\] (?:BODY testScriptWaitFlow|SCRIPT_WAIT)[^"]*",\s*stderr\);\s*std::fflush\(stderr\);',
            "",
            body,
        )
        stripped = re.sub(
            r'\s*std::fprintf\(stderr,\s*"\[handler-test\] SCRIPT_WAIT[^"]*",\s*variant\);\s*std::fflush\(stderr\);',
            "",
            stripped,
        )
        self.assertEqual(
            "3b0fd05aa43fd6734a77e448cad599357f343418a4eb28ea6cc896805adbc656",
            hashlib.sha256(registrationTokens(stripped).encode()).hexdigest(),
        )

    def testWindowsHandlerAvDetailsGuardBothParametersAndKeepBoundedWrites(self):
        helper = (ROOT / "tests/unit/native_crash_diagnostics.h").read_text()
        callback = helper.split("inline LONG CALLBACK logWindowsHandlerCrash(", 1)[1].split(
            "inline void installWindowsHandlerCrashDiagnostics", 1
        )[0]
        tokens = registrationTokens(callback)
        self.assertIn("if(code==EXCEPTION_ACCESS_VIOLATION&&exception->ExceptionRecord->NumberParameters>=2)", tokens)
        self.assertIn("ExceptionInformation[0]", tokens)
        self.assertIn("ExceptionInformation[1]", tokens)
        self.assertLess(tokens.index("NumberParameters>=2"), tokens.index("ExceptionInformation[0]"))
        self.assertLess(tokens.index("NumberParameters>=2"), tokens.index("ExceptionInformation[1]"))
        for token in (
            'access==EXCEPTION_READ_FAULT?"read"',
            'access==EXCEPTION_WRITE_FAULT?"write"',
            'access==EXCEPTION_EXECUTE_FAULT?"execute"',
            ':"unknown"',
            "charline[192]{};",
            "std::snprintf(",
            '"[handler-crash] av-access=%s fault-address=0x%llx\\n"',
            "length<sizeof(line)?length:sizeof(line)-1",
            "WriteFile(GetStdHandle(STD_ERROR_HANDLE)",
            "constexprULONGMAX_HANDLER_CRASH_FRAMES=32;",
        ):
            self.assertIn(token, tokens)
        self.assertEqual(4, callback.count("return EXCEPTION_CONTINUE_SEARCH;"))
        for forbidden in ("EXCEPTION_CONTINUE_EXECUTION", "EXCEPTION_EXECUTE_HANDLER", "malloc(", "new ", "throw "):
            self.assertNotIn(forbidden, callback)

    def testPresentationBrowserObserverCountsBoundInstancesInsteadOfSubtypePrototypes(self):
        handler = (ROOT / "tests/unit/test_handler.cpp").read_text()
        self.assertIn("class ObservedDefeatBrowserPanel : public CGameCampaignBrowserPanel", handler)
        observer = handler.split("class ObservedDefeatBrowserPanel : public CGameCampaignBrowserPanel", 1)[1].split(
            "\n};", 1
        )[0]
        self.assertIn("void setGame(std::shared_ptr<CGame> game) override", observer)
        self.assertIn("CGameCampaignBrowserPanel::setGame(game);", observer)
        self.assertLess(
            observer.index("CGameCampaignBrowserPanel::setGame(game);"), observer.index("++probe->browsers;")
        )
        self.assertIn("if (!game)", observer)
        installer = handler.split("void installDefeatBrowserObserver(", 1)[1].split("\n}\n", 1)[0]
        factory = installer.split('objects->registerType("CGameCampaignBrowserPanel", [probe] {', 1)[1].split(
            "\n    });", 1
        )[0]
        self.assertNotIn("++probe->browsers", factory)
        self.assertNotIn("getMap", factory)
        self.assertNotIn("getGui", factory)
        self.assertIn("std::make_shared<ObservedDefeatBrowserPanel>(probe)", factory)
        self.assertIn('objects->getType("CGameCampaignBrowserPanel")', installer)
        self.assertIn("std::dynamic_pointer_cast<ObservedDefeatBrowserPanel>(prototype)", installer)
        self.assertIn("probe->browserFactories == 1 && probe->browsers == 0", installer)
        self.assertIn(
            "virtual void setGame(std::shared_ptr<CGame> game);", (ROOT / "src/object/CGameObject.h").read_text()
        )

    def testBindingModuleRegistersTypedMapConversionMetadataWithoutBuilders(self):
        source = (ROOT / "src/core/CModule.cpp").read_text(encoding="utf-8")
        signature = "void register_python_binding_type_metadata() {"
        self.assertEqual(1, source.count(signature))
        body = source.split(signature, 1)[1].split("\n}\n", 1)[0]
        for native_type in ("CMap", "CStats", "CDamage"):
            registration = "CTypes::register_type_metadata<" + native_type + ">();"
            self.assertEqual(
                1, body.count(registration), "the binding module needs metadata for each core pointer type"
            )
        self.assertIn('#include "core/CMap.h"', source)
        self.assertNotRegex(body, r"\bregister_type\s*<")
        self.assertNotRegex(body, r"\bregister_builder\s*<")
        self.assertIn("FN_GAMEPLAY_TYPES(FN_TYPE, FN_WRAPPED)", body)
        self.assertIn("CTypes::register_type_metadata<T>()", body)
        self.assertIn("CTypes::register_type_metadata<CWrapper<T>>()", body)
        init = source.split("void init_game_module(py::module_ &m) {", 1)[1]
        self.assertLess(init.index("register_python_binding_type_metadata();"), init.index("bindGraphicsAndWorld(m);"))

    def testMeasuredRandomLoaderCaseHasSeparateBoundedCTestInvocation(self):
        source = (ROOT / "tests/unit/test_map.cpp").read_text()
        cmake = (ROOT / "CMakeLists.txt").read_text()
        self.assertTrue(
            "int main(int argc, char **argv) {" in source, "map test entry must accept bounded case selection"
        )
        main = source.split("int main(int argc, char **argv) {", 1)[1]
        self.assertIn('argc == 2 && std::string(argv[1]) == "--loader-race-only"', main)
        self.assertIn('argc == 2 && std::string(argv[1]) == "--without-loader-race"', main)
        self.assertIn("if (argc != 1 && !loaderOnly && !withoutLoader)", main)
        self.assertIn('nativeTestProfile(loaderOnly ? "map-loader-race" : "map");', main)
        self.assertIn("if (!withoutLoader) {", main)
        selected = main.split("if (!withoutLoader) {", 1)[1].split("\n    }", 1)[0]
        self.assertEqual(1, selected.count("nativeTestProfile().run("))
        self.assertIn('"test_loader_race_overloads_preserve_default_and_attach_race"', selected)
        self.assertIn("return finish_tests();", selected)
        self.assertIn("if (loaderOnly) {", selected)
        self.assertIn("if (!loaderOnly) {", main)
        self.assertEqual(1, main.count("test_loader_race_overloads_preserve_default_and_attach_race);"))
        self.assertIn("COMMAND map_unit_tests --loader-race-only", cmake)
        self.assertIn('elseif (target_name STREQUAL "map_unit_tests")', cmake)
        self.assertIn("COMMAND ${target_name} --without-loader-race", cmake)
        entry = cmake.split("set_tests_properties(for_unit_tests.map_loader_race_unit_tests PROPERTIES", 1)[1]
        entry = entry.split(")", 1)[0]
        self.assertIn('LABELS "for_unit_tests;unit;map_unit_tests"', entry)
        self.assertIn("TIMEOUT 60", entry)

    def testDirectEncounterAdmissionUsesAnArmedTopLevelSnapshotProbe(self):
        source = (ROOT / "tests/unit/test_allied_combat.cpp").read_text(encoding="utf-8")
        self.assertIn("class EncounterAdmissionSnapshotMap : public CMap", source)
        probe = source.split("class EncounterAdmissionSnapshotMap : public CMap", 1)[1].split("struct Fixture", 1)[0]
        self.assertEqual(2, probe.count("stopArmedGraph();"))
        self.assertEqual(2, probe.count("return CMap::meta();"))
        self.assertIn("if (std::exchange(stopNextGraph, false))", probe)
        self.assertIn("++graphVisits;", probe)
        self.assertIn("intentional top-level encounter snapshot stop before resource writes", probe)
        direct = source.split("void testDirectEncounterSaveAdmissionAndLegacyDefault() {", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("auto observedMap = std::make_shared<EncounterAdmissionSnapshotMap>();", direct)
        self.assertIn("Fixture fixture(observedMap);", direct)
        self.assertEqual(2, direct.count("observedMap->meta() == observedMap->CMap::meta()"))
        self.assertIn("work.graph->visits == 0", direct)

    def testDirectEncounterAdmissionProbeIsScopedToTheRealSaveAttempt(self):
        source = (ROOT / "tests/unit/test_allied_combat.cpp").read_text(encoding="utf-8")
        self.assertIn("explicit Fixture(std::shared_ptr<CMap> providedMap = {})", source)
        fixture = source.split("struct Fixture", 1)[1].split("std::shared_ptr<ProbeController> probe(", 1)[0]
        self.assertIn("if (providedMap)", fixture)
        self.assertLess(fixture.index("game->setMap(providedMap)"), fixture.index("hero = std::make_shared<CPlayer>"))
        work = source.split("struct EncounterAdmissionWork", 1)[1].split("class EncounterAdmissionEffect", 1)[0]
        self.assertIn("    void attempt() {", work)
        attempt = work.split("    void attempt() {", 1)[1].split("\n    }\n", 1)[0]
        self.assertIn("struct SnapshotGraphStop {", attempt)
        self.assertIn("} graphStop(map, armedAttempts);", attempt)
        guard = attempt.split("struct SnapshotGraphStop {", 1)[1].split("} graphStop(map, armedAttempts);", 1)[0]
        self.assertIn("~SnapshotGraphStop()", guard)
        constructor, destructor = guard.split("~SnapshotGraphStop()", 1)
        self.assertIn("std::dynamic_pointer_cast<EncounterAdmissionSnapshotMap>(map)", constructor)
        self.assertIn("if (owner) {", constructor)
        owned_start = constructor.split("if (owner) {", 1)[1].split("}", 1)[0]
        self.assertIn("owner->stopNextGraph = true;", owned_start)
        self.assertIn("++armedAttempts;", owned_start)
        self.assertEqual(1, constructor.count("++armedAttempts;"))
        self.assertLess(owned_start.index("owner->stopNextGraph = true;"), owned_start.index("++armedAttempts;"))
        self.assertIn("if (owner) {", destructor)
        owned_end = destructor.split("if (owner) {", 1)[1].split("}", 1)[0]
        self.assertIn("owner->stopNextGraph = false;", owned_end)
        self.assertIn("CMapLoader::saveWithResult(map,", attempt)
        self.assertLess(
            attempt.index("} graphStop(map, armedAttempts);"), attempt.index("CMapLoader::saveWithResult(map,")
        )
        self.assertEqual(1, attempt.count("CMapLoader::saveWithResult(map,"))
        self.assertTrue(
            attempt.rstrip().endswith(
                '"an encounter save must reject or hit the intentional graph stop without writing");'
            )
        )

    def testDirectEncounterAdmissionKeepsFiveBoundariesAndExactWorkBudgets(self):
        source = (ROOT / "tests/unit/test_allied_combat.cpp").read_text(encoding="utf-8")
        direct = source.split("void testDirectEncounterSaveAdmissionAndLegacyDefault() {", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("for (const bool optedIn : {false, true})", direct)
        self.assertEqual(5, direct.count("work.attempt();"))
        self.assertRegex(
            direct, r"work\.quest->captures == expectedWork\s*&&\s*observedMap->graphVisits == expectedWork"
        )
        for callback in (
            "fixture.heroController->starting",
            "probe(enemy)->starting",
            "fixture.heroController->action",
            "fixture.heroController->ending",
            "probe(enemy)->ending",
        ):
            self.assertIn(callback, direct)
        for obligation in (
            "const int expectedWork = optedIn ? 0 : 5;",
            "result.outcome == CFightOutcome::Cancelled",
            "work.attempts == 5",
            "work.quest->captures == expectedWork",
            "observedMap->graphVisits == expectedWork",
            "fixture.heroController->ends == 1",
            "probe(enemy)->ends == 1",
            "fixture.map->tryBeginSaveSnapshot().has_value()",
        ):
            self.assertIn(obligation, direct)
        for diagnostic in (
            "optedIn=%d",
            "outcome=%d",
            "attempts=%d",
            "journal=%d",
            "graph=%d",
            "nestedGraph=%d",
            "starts=%d/%d",
            "actions=%d/%d",
            "ends=%d/%d",
            "expectedWork=%d",
            "armed=%d",
        ):
            self.assertIn(diagnostic, direct)

    def testVerifiedResumeFixtureUsesAnAuthoredConfiguration(self):
        handler = (ROOT / "tests/unit/test_handler.cpp").read_text(encoding="utf-8")
        resume = handler.split("struct VerifiedResumeFixture {", 1)[1].split("\nint main() {", 1)[0]
        constructor = resume.split("    VerifiedResumeFixture() {", 1)[1].split("    void cleanup(", 1)[0]
        map_name = re.findall(r'game->getMap\(\)->setMapName\("([^"]+)"\);', constructor)
        self.assertEqual(["test"], map_name)
        configuration = f"maps/{map_name[0]}/map.json"
        self.assertTrue((ROOT / "res" / configuration).is_file(), configuration)
        self.assertEqual([configuration] * 3, re.findall(r'getConfiguration\("([^"]+)"\)', resume))
        self.assertLess(constructor.index("setMapName("), constructor.index("getConfiguration("))
        self.assertLess(constructor.index("getConfiguration("), constructor.index("CMapLoader::saveWithResult("))

    def testVerifiedResumeConsumersStopWhenNativeFixtureSetupFails(self):
        handler = (ROOT / "tests/unit/test_handler.cpp").read_text(encoding="utf-8")
        resume = handler.split("struct VerifiedResumeFixture {", 1)[1].split("\nint main() {", 1)[0]
        constructor = resume.split("    VerifiedResumeFixture() {", 1)[1].split("    void cleanup(", 1)[0]
        self.assertIn("bool ready = false;", resume.split("VerifiedResumeFixture()", 1)[0])
        self.assertIn("if (!authored || !authored->is_object()) {\n            return;\n        }", constructor)
        self.assertEqual(1, constructor.count("ready = CMapLoader::saveWithResult(game->getMap(), slot);"))
        self.assertIn('expect_true(ready, "resume fixture must use an actual native save");', constructor)
        for name in (
            "testVerifiedLoadResumesActualFlowOnlyAfterPostedLeaseRelease",
            "testVerifiedLoadResumeRejectsSupersededWeakBindings",
            "testUnverifiedOrRejectedLoadsNeverDispatchResume",
        ):
            body = resume.split(f"void {name}() {{", 1)[1].split("\n}\n", 1)[0]
            self.assertRegex(
                body,
                r"VerifiedResumeFixture fixture;\s+if \(!fixture\.ready\) \{\s+"
                r"fixture\.cleanup\(false\);\s+return;\s+\}",
                name,
            )
            self.assertLess(body.index("if (!fixture.ready)"), body.index("fixture.game"), name)
        self.assertEqual(3, resume.count("if (!fixture.ready)"))

    def testVerifiedResumeFixtureKeepsAllInstallationAndRejectionCases(self):
        handler = (ROOT / "tests/unit/test_handler.cpp").read_text(encoding="utf-8")
        resume = handler.split("struct VerifiedResumeFixture {", 1)[1].split("\nint main() {", 1)[0]
        self.assertIn("constexpr int INSTALLATIONS = 8;", resume)
        self.assertIn("for (int index = 0; index < INSTALLATIONS; ++index)", resume)
        self.assertIn("const bool backup_recovery = index == INSTALLATIONS / 2;", resume)
        self.assertIn("for (int mode = 0; mode < 6; ++mode)", resume)
        self.assertIn("for (int mode = 0; mode < 7; ++mode)", resume)
        self.assertIn("seven rejected, unverified or disabled load paths have a zero authored-dispatch budget", resume)
        main = handler[handler.rindex("int main() {") :]
        for name in (
            "testVerifiedLoadResumePolicyIsStrictAndPrecedesObjects",
            "testVerifiedLoadResumesActualFlowOnlyAfterPostedLeaseRelease",
            "testVerifiedLoadResumeRejectsSupersededWeakBindings",
            "testUnverifiedOrRejectedLoadsNeverDispatchResume",
        ):
            self.assertEqual(1, len(re.findall(rf'nativeTestProfile\(\)\.run\("{name}",', main)), name)

    def testDefeatOwnershipStaysInlineAndRejectsDuplicatesBeforeEffects(self):
        source = (ROOT / "src/handler/CFightHandler.cpp").read_text(encoding="utf-8")
        self.assertIn("vstd::task<void> CFightHandler::resolveOwnedDefeatAsync(", source)
        public = source.split("vstd::task<void> CFightHandler::defeatedCreatureAsync(", 1)[1]
        public = public.split("vstd::task<void> CFightHandler::resolveOwnedDefeatAsync(", 1)[0]
        self.assertIn("return resolveOwnedDefeatAsync(std::move(a), std::move(b), {});", public)
        owned = source.split("vstd::task<void> CFightHandler::resolveOwnedDefeatAsync(", 1)[1]
        self.assertNotIn("task_group", source)
        self.assertNotIn("task_detail", source)
        self.assertIn("defeat recovery already owns a participant", owned)
        self.assertLess(owned.index("b->defeatResolutionInProgress"), owned.index("a->addExpScaled("))
        self.assertLess(owned.index("b->defeatResolutionInProgress = true;"), owned.index("a->addExpScaled("))
        self.assertIn("b->defeatResolutionInProgress = false;", owned)

    def testPrivateEncounterFinalizerRequiresBothParticipantClaims(self):
        source = (ROOT / "src/handler/CFightHandler.cpp").read_text(encoding="utf-8")
        header = (ROOT / "src/handler/CFightHandler.h").read_text(encoding="utf-8")
        self.assertIn("  private:", header)
        private = header.split("  private:", 1)[1]
        self.assertIn("resolveOwnedDefeatAsync", private)
        self.assertNotIn("encounterOwner", header.split("  private:", 1)[0])
        self.assertIn("winnerClaim != encounterOwner || loserClaim != encounterOwner", source)
        self.assertEqual(2, source.count("co_await CCombatParticipantGuard::resolveDefeat("))
        self.assertEqual(
            15,
            len(
                re.findall(
                    r"co_await (?:resolve_defeat_async|defeat_attacker_async|remove_dead_allies_async|remove_dead_opponents_async)\([^;]*?encounterOwner\)",
                    source,
                )
            ),
        )
        creature = (ROOT / "src/object/CCreature.h").read_text(encoding="utf-8")
        reflected = creature.split("V_META(CCreature,", 1)[1].split("  public:", 1)[0]
        for name in (
            "activeCombatOwner",
            "defeatResolutionInProgress",
            "defeatResolutionUncertain",
            "activeDefeatRecipientCount",
        ):
            self.assertNotIn(name, reflected)
            self.assertIn(name, creature.split("  private:", 1)[1])

    def testParticipantClaimsPrecedeStatusAndControllerCallbacks(self):
        source = (ROOT / "src/handler/CFightHandler.cpp").read_text(encoding="utf-8")
        body = source.split("vstd::task<CFightResult> resolveFightManyAsync(", 1)[1]
        body = body.split("vstd::task<CFightResult> resolveConfiguredFightAsync(", 1)[0]
        self.assertIn("CCombatParticipantGuard participantGuard(", body)
        claim = body.index("CCombatParticipantGuard participantGuard(")
        early = body.split("{", 1)[1].split("auto encounterMap =", 1)[0]
        self.assertNotIn("encounterOpponents", early)
        self.assertNotIn("encounterAllies", early)
        for boundary in (
            "clear_combat_status(encounterMap)",
            "CFightHandler::resetCombatHistory(encounterMap)",
            "attackerController->setOpponents(",
            "FightControllerEndGuard controllerEndGuard;",
        ):
            self.assertLess(claim, body.index(boundary), boundary)
        self.assertIn("participants.insert(participants.end(), allies.begin(), allies.end());", body)
        self.assertIn("participant->activeCombatOwner.lock() == identity", source)
        self.assertIn("participant->activeDefeatRecipientCount != 0", source)

    def testActualDefeatLeaseAndUncertaintyCoverEveryMapThroughRecovery(self):
        source = (ROOT / "src/handler/CFightHandler.cpp").read_text(encoding="utf-8")
        self.assertIn("vstd::task<void> CFightHandler::resolveOwnedDefeatAsync(", source)
        owned = source.split("vstd::task<void> CFightHandler::resolveOwnedDefeatAsync(", 1)[1]
        self.assertIn("auto admission = encounterMap->tryBeginUnsafeOperation();", owned)
        self.assertLess(
            owned.index("auto admission = encounterMap->tryBeginUnsafeOperation();"), owned.index("a->addExpScaled(")
        )
        self.assertNotIn('getBoolProperty("guardNativeEncounterSaves")', owned)
        self.assertIn("if (!workStarted || (recoverySettled && admission->isCurrent()))", owned)
        self.assertLess(owned.index("b->defeatResolutionUncertain = true;"), owned.index("a->addExpScaled("))
        self.assertLess(
            owned.index('b->setStringProperty("uiDefeatReceipt", receipt.dump());'),
            owned.index("recoverySettled = true;"),
        )
        self.assertLess(owned.index("recoverySettled = true;"), owned.index("b->defeatResolutionUncertain = false;"))
        loot_call = "co_await rng->addDefeatLootAsync(a, items, requireDefeatCurrent, settleCurrent, compensate);"
        self.assertIn(loot_call, owned)
        after_loot = owned.split(loot_call, 1)[1]
        self.assertLess(
            after_loot.index("requireDefeatCurrent();"), after_loot.index("encounterMap->removeObjectAsync(b)")
        )
        after_removal = after_loot.split("co_await encounterMap->removeObjectAsync(b);", 1)[1]
        self.assertIn("const auto recoveryIsComplete = [&]", after_removal)
        self.assertIn("!a->isAlive() || !is_registered_on_map(encounterMap, a)", after_removal)
        self.assertIn(
            "encounterMap->player == b && b->isAlive() && is_registered_on_map(encounterMap, b)", after_removal
        )
        self.assertIn(
            "encounterMap->getDefeatedPlayer() == b && encounterMap->hasRetainedTerminalPlayer()", after_removal
        )
        self.assertIn("std::ranges::none_of(encounterMap->getObjects()", after_removal)
        self.assertLess(after_removal.index("if (!recoveryIsComplete())"), after_removal.index("json receipt = {"))
        after_receipt = after_removal.split('b->setStringProperty("uiDefeatReceipt", receipt.dump());', 1)[1]
        self.assertLess(after_receipt.index("!recoveryIsComplete()"), after_receipt.index("if (showDefeat)"))
        self.assertIn("encounterOwner->defeatAdmission.emplace(std::move(*admission));", owned)
        settle = source.split("const auto settle_result = [&](CFightResult value) {", 1)[1].split("return value;", 1)[0]
        self.assertLess(settle.index("certifyCleanup();"), settle.index("ownedParticipants->settleDefeatAdmission();"))
        self.assertIn("std::optional<CGameContext::UnsafeOperationLease> defeatAdmission;", source)
        self.assertIn("CScopeExit release([&]", owned)

    def testDefeatRacesExerciseRealRewardRemovalAndShutdownCallbacks(self):
        source = (ROOT / "tests/unit/test_handler.cpp").read_text(encoding="utf-8")
        for name in (
            "testDuplicateDefeatRejectsDuringRealLootAndRemoval",
            "testConcurrentPlayerDefeatPublishesOnlyRecoveredReceipt",
            "testDefeatCancellationAndFailureDrainOwnedRecovery",
            "testRecursiveDefeatRejectsBeforeItsOwnRecovery",
            "testOverlappingEncounterCannotStartSharedControllers",
            "testDefeatAdmissionRefusalAndAbandonedOwnersPreserveBoundaries",
            "testFailedOrdinaryDefeatRequiresVerifiedRestore",
            "testDefeatCallbackShutdownKeepsContextTaskAncestry",
            "testEncounterParticipantClaimsReleaseAfterThrowAndCancel",
            "testEncounterOwnershipIgnoresSanitizedIneligibleCandidates",
            "testDefeatRecoveryCertificationRejectsReplacedOrUnfinishedOwners",
            "testInternalDefeatLeaseSurvivesParentControllerCleanup",
        ):
            self.assertIn(f"void {name}() {{", source)
            self.assertEqual(1, source.count(f'nativeTestProfile().run("{name}",'))
        self.assertIn("co_await nativeRestart->triggerAsync(object, event);", source)
        self.assertIn('receipt.at("hp").get<int>() == 1', source)
        self.assertIn("for (const bool optedIn : {false, true})", source)
        self.assertIn("for (const int mode : {0, 1, 2, 3})", source)
        self.assertIn("owner->end_count == 1 && rejected->start_count == 0 && rejected->end_count == 0", source)
        self.assertIn("context->shutdown();\n            callbackReturned = true;", source)
        self.assertIn("weakLoser.expired()", source)
        self.assertIn("for (int mode = 0; mode < 7; ++mode)", source)
        self.assertIn("auto nativeRestart = std::make_shared<CCustomTrigger>(*registeredRestart);", source)
        self.assertRegex(source, r"\*registeredRestart\s*=\s*CCustomTrigger\(")
        recovery = source.split("void testConcurrentPlayerDefeatPublishesOnlyRecoveredReceipt() {", 1)[1]
        recovery = recovery.split("void testDefeatCancellationAndFailureDrainOwnedRecovery()", 1)[0]
        self.assertLess(recovery.index("auto player = add_test_player(game);"), recovery.index("player->setHp(-500);"))
        self.assertNotIn("getPlayer()", recovery.split("co_await nativeRestart->triggerAsync(object, event);", 1)[1])
        self.assertIn("startSaveAllowed == !optedIn && !endSaveAllowed", source)

    def testDefeatRejectionGuardKeepsFixedDeterministicWorkBudgets(self):
        source = (ROOT / "tests/unit/test_engine_hotspot_performance.cpp").read_text(encoding="utf-8")
        self.assertIn("void testDefeatResolutionRejectionsAndParticipantClaimsAreBounded() {", source)
        body = source.split("void testDefeatResolutionRejectionsAndParticipantClaimsAreBounded() {", 1)[1]
        body = body.split("void testMinimapTerrainCacheBuildsOnlyOnRelevantChanges()", 1)[0]
        for literal in (
            "constexpr int RECOVERIES = 4;",
            "constexpr int DUPLICATES_PER_RECOVERY = 32;",
            "constexpr int OVERLAPS_PER_RECOVERY = 32;",
            "duplicateRejections += rejectedDuplicate;",
            "duplicateRejections == RECOVERIES * DUPLICATES_PER_RECOVERY",
            "blockedController->starts == 0 && blockedController->actions == 0 && blockedController->ends == 0",
            "winner->getExp() == experience && winner->getHp() == hp",
            "fixture.map->getObjects().size() == 4 && fixture.map->getTurn() == turn",
            "independentController->actions == recovery + 1",
        ):
            self.assertIn(literal, body)
        self.assertEqual(1, source.count("    testDefeatResolutionRejectionsAndParticipantClaimsAreBounded();"))

    def testConfiguredFixtureIsRequiredByNativeAndGameplayValidation(self):
        import test as runner

        names = runner.discover_unittest_test_names(["test.py", "NativeTestProfileRuntimeTest"])
        self.assertEqual(5, len(names))
        self.assertEqual([], runner.filter_test_names_by_suite(names, "fast"))
        for suite in ("gameplay", "coverage-safe", "full"):
            self.assertEqual(names, runner.filter_test_names_by_suite(names, suite))
        cmake = (ROOT / "CMakeLists.txt").read_text(encoding="utf-8")
        self.assertIn("add_executable(native_test_profile_fixture tests/unit/native_test_profile_fixture.cpp)", cmake)
        self.assertIn("configure_cpp_target(native_test_profile_fixture)", cmake)
        self.assertIn("list(APPEND GAME_UNIT_TEST_TARGETS native_test_profile_fixture)", cmake)
        self.assertIn('add_test(NAME "for_unit_tests.native_test_profile_contracts"', cmake)
        self.assertIn("NativeTestProfileRuntimeTest -v", cmake)
        self.assertIn(
            'ENVIRONMENT "GAME_NATIVE_TEST_PROFILE_FIXTURE=$<TARGET_FILE:native_test_profile_fixture>"', cmake
        )
        self.assertRegex(cmake, r'LABELS "for_unit_tests;unit;native_test_profile_contracts"\s+TIMEOUT 60')
        fixture = (ROOT / "tests/unit/native_test_profile_fixture.cpp").read_text(encoding="utf-8")
        self.assertIn("for (int attempt = 0; attempt < 256; ++attempt)", fixture)
        self.assertIn("return samples == 768 ? 0 : 5", fixture)

    def testExplicitMissingCompiledFixtureCannotSkipMandatoryContracts(self):
        class MissingFixture(NativeTestProfileRuntimeTest):
            pass

        with tempfile.TemporaryDirectory(prefix="nouraajd-profile-preflight-") as directory:
            missing = Path(directory) / "missing-fixture"
            with mock.patch.dict(os.environ, {"GAME_NATIVE_TEST_PROFILE_FIXTURE": str(missing)}):
                with self.assertRaisesRegex(AssertionError, "Configured native profiling fixture is unavailable"):
                    MissingFixture.setUpClass()

    def testNativeMapImplementsTheCombatFactTileWorkProbe(self):
        header = (ROOT / "src/core/CMap.h").read_text(encoding="utf-8")
        source = (ROOT / "src/core/CMap.cpp").read_text(encoding="utf-8")
        for field in ("snapshots", "snapshotReferences", "directVisits"):
            self.assertRegex(header, rf"std::size_t {field} = 0;")
        for declaration in (
            "void resetMapTileTraversalProbe();",
            "MapTileTraversalWork mapTileTraversalWork();",
            "void disableMapTileTraversalProbe();",
        ):
            self.assertEqual(1, header.count(declaration))
        for definition in (
            "void performance_guard::resetMapTileTraversalProbe()",
            "performance_guard::MapTileTraversalWork performance_guard::mapTileTraversalWork()",
            "void performance_guard::disableMapTileTraversalProbe()",
        ):
            self.assertEqual(1, source.count(definition))
        self.assertIn("std::atomic_bool mapTileTraversalProbeEnabled{false};", source)
        snapshot = source.split("std::set<std::shared_ptr<CTile>> CMap::getTiles() {", 1)[1].split("\n}\n", 1)[0]
        direct = source.split("void CMap::forTiles(", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("mapTileTraversalProbeEnabled.load(std::memory_order_relaxed)", snapshot)
        self.assertIn("mapTileSnapshotCounter.fetch_add(1, std::memory_order_relaxed);", snapshot)
        self.assertIn("mapTileSnapshotReferenceCounter.fetch_add(result.size(), std::memory_order_relaxed);", snapshot)
        self.assertIn("mapTileTraversalProbeEnabled.load(std::memory_order_relaxed)", direct)
        self.assertIn("mapDirectTileVisitCounter.fetch_add(1, std::memory_order_relaxed);", direct)
        self.assertLess(direct.index("mapDirectTileVisitCounter.fetch_add"), direct.index("func(tile);"))

    def testTileWorkPositiveControlPreservesTheNativeCombatFactBudget(self):
        source = (ROOT / "tests/unit/test_engine_hotspot_performance.cpp").read_text(encoding="utf-8")
        name = "testMapTileTraversalProbeCountsActualSnapshotsAndVisits"
        self.assertIn(f"void {name}() {{", source)
        self.assertEqual(1, source.count(f"    {name}();"))
        positive = source.split(f"void {name}() {{", 1)[1].split("\n}\n", 1)[0]
        positive = " ".join(positive.split())
        for assertion in (
            "disabled.snapshots == 0 && disabled.snapshotReferences == 0 && disabled.directVisits == 0",
            "enabled.snapshots == 2 && enabled.snapshotReferences == TILES * 2",
            "enabled.directVisits == TILES + HEIGHT",
            "stopped.directVisits == enabled.directVisits",
            "empty.snapshots == 1 && empty.snapshotReferences == 0",
            "fixture.map->getNavigationRevision() == revision",
        ):
            self.assertIn(assertion, positive)
        signature = "void testNativeCombatFactWorkRemainsIndexedAndBounded() {"
        combat = signature + source.split(signature, 1)[1].split("\n}\n", 1)[0] + "\n}"
        self.assertEqual(
            "517772def2561d4eb8c796b391fffe4a9d74bcbdbad38382a77dcfb3457e73ed",
            hashlib.sha256(combat.encode()).hexdigest(),
        )
        self.assertIn("constexpr int PASSES = 128;", combat)
        self.assertIn("constexpr int LISTENERS = 8;", combat)
        self.assertIn("matching == PASSES * LISTENERS * 3 && unrelated == 0", combat)
        self.assertIn(
            "tile_work.snapshots == 0 && tile_work.snapshotReferences == 0 && tile_work.directVisits == 0", combat
        )
        self.assertEqual(1, source.count("    testNativeCombatFactWorkRemainsIndexedAndBounded();"))

    def testNativeParticipantInvalidationDetachesAssignedPlayersWithoutRespawn(self):
        source = (ROOT / "tests/unit/native_combat_boundary_regression.h").read_text(encoding="utf-8")
        helper = source.split("void invalidateNativeContinuationParticipant(", 1)[1].split(
            "\nvoid runReversedEffectParticipantContinuationRegression()", 1
        )[0]
        for token in (
            "std::dynamic_pointer_cast<CPlayer>(participant)",
            "const auto assigned = map->getAssignedPlayer();",
            "const auto detached = map->detachPlayer();",
            "assigned == player && detached == player",
            "map->getAssignedPlayer() == nullptr",
            "map->getObjectByName(name) == nullptr",
            "participant->getHp() == hp",
            "participant->getMana() == mana",
        ):
            self.assertIn(token, helper)
        self.assertIn("} else {\n        map->removeObject(participant);\n    }", helper)
        self.assertNotIn("setPermanentPlayerDeath", helper)
        self.assertNotIn("advanceTransitionGeneration", helper)
        self.assertNotIn("setHp", helper)

    def testNativeParticipantFixtureVerifiesRealForeignAndReplacementOwnership(self):
        source = (ROOT / "tests/unit/native_combat_boundary_regression.h").read_text(encoding="utf-8")
        helper = source.split("void invalidateNativeContinuationParticipant(", 1)[1].split(
            "\nvoid runReversedEffectParticipantContinuationRegression()", 1
        )[0]
        for token in (
            "foreign->getMap()->attachPlayer(player, coords);",
            "foreign->getMap()->getAssignedPlayer() == player",
            "foreign->getMap()->getObjectByName(name) == participant",
            "std::static_pointer_cast<CCreature>(add_test_player(game))",
            "replacement != participant",
            "map->getObjectByName(name) == replacement",
            "map->getAssignedPlayer() == replacement",
            "map->getObjectByName(name) != participant",
        ):
            self.assertIn(token, helper)
        self.assertEqual(1, source.count("void runReversedEffectParticipantContinuationRegression()"))
        self.assertEqual(1, source.count("void runActionObserverParticipantRegistrationRegression()"))
        self.assertEqual(1, source.count("void runRegisteredLethalActionStillSettlesRegression()"))

    def testNativeCombatCasesUseTheNormalMetadataFirstProfileRegistry(self):
        expected = (
            "testCommittedOffensiveInteractionRetainsActualAggressor",
            "testNativeCombatRollDistinguishesZeroHitFromMissAndPreservesDice",
            "testNativeDamagePacketAndEffectCasterDoNotInferHitsFromHp",
            "testNativeUseActionRetainsMissAndReversedArmorCause",
            "testCombatObserversRunAfterAllDamageAndProcsAndStopAfterInvalidation",
            "testCombatObserverRegistrationUsesStableSnapshotAndImmutableFactCopies",
            "testCombatBatchNestingAbandonmentAndFactCapacity",
            "testNativeEffectRunnerStopsAfterFirstPulseObserverInvalidatesReceiver",
            "testNativeEffectRunnerOptOutRetainsBothTicks",
            "testNativeEffectRunnerCancelsOpponentAndAllyActionTails",
            "testNativePublishingNestedActionsAreNonrecursiveBoundedAndRecoverable",
            "testNativeCombatScopeDepthLimitAndThrowingObserverRecovery",
        )
        headers = (
            "native_combat_attempt_regression.h",
            "native_combat_facts_regression.h",
            "native_combat_boundary_regression.h",
            "native_combat_effect_runner_regression.h",
        )
        definitions = []
        for header in headers:
            source = (ROOT / ("tests/unit/" + header)).read_text(encoding="utf-8")
            definitions.extend(re.findall(r"^void (test\w+)\(\) \{", source, re.MULTILINE))
        self.assertEqual(12, len(definitions))
        self.assertEqual(12, len(set(definitions)))
        self.assertEqual(set(expected), set(definitions))
        handler = (ROOT / "tests/unit/test_handler.cpp").read_text(encoding="utf-8")
        main = handler[handler.rindex("int main() {") :]
        registrations = re.findall(r'nativeTestProfile\(\)\.run\("(test\w+)",\s*(test\w+)\);', main)
        registered = tuple(name for name, callback in registrations if name in definitions and name == callback)
        self.assertEqual(expected, registered)
        self.assertEqual("testGameplayMetadataIsAvailableBeforePluginLoading", registrations[0][0])
        tail = main.split("testSyncScriptWaitReleasesTheFinalGameOwner);", 1)[1]
        additions = ADDITIONAL_CASES["handler"]
        additional_tail = additions[additions.index("testSyncScriptWaitReleasesTheFinalGameOwner") + 1 :]
        expected_tail = "".join(f'nativeTestProfile().run("{name}", {name});' for name in additional_tail)
        expected_tail += "return finish_tests();}"
        self.assertEqual(re.sub(r"\s+", "", expected_tail), re.sub(r"\s+", "", tail))

    def testNativeCombatSourceChecksConserveIndependentProfileAdditions(self):
        performance_path = ROOT / "tests/unit/test_engine_hotspot_performance.cpp"
        handler_path = ROOT / "tests/unit/test_handler.cpp"
        performance = performance_path.read_text(encoding="utf-8")
        handler = handler_path.read_text(encoding="utf-8")
        extra_case = "testIndependentNativeProfileCase"
        self.assertNotIn(extra_case, handler)
        self.assertEqual(1, performance.count("\n} // namespace"))
        self.assertEqual(1, handler.count("    return finish_tests();"))
        prepared = {
            performance_path: performance.replace(
                "\n} // namespace", "\nvoid independentNativeProfileProbe() {}\n\n} // namespace", 1
            ),
            handler_path: handler.replace(
                "    return finish_tests();",
                f'    nativeTestProfile().run("{extra_case}", {extra_case});\n    return finish_tests();',
                1,
            ),
        }
        actual_read = Path.read_text

        def readPrepared(path, *args, **kwargs):
            if path in prepared:
                return prepared[path]
            return actual_read(path, *args, **kwargs)

        additional = (*ADDITIONAL_CASES["handler"], extra_case)
        with mock.patch.dict(ADDITIONAL_CASES, {"handler": additional}):
            with self.assertRaises(AssertionError):
                self.testNativeCombatCasesUseTheNormalMetadataFirstProfileRegistry()
            with mock.patch.object(Path, "read_text", readPrepared):
                self.testTileWorkPositiveControlPreservesTheNativeCombatFactBudget()
                self.testNativeCombatCasesUseTheNormalMetadataFirstProfileRegistry()
                signature = "void testNativeCombatFactWorkRemainsIndexedAndBounded() {"
                start = prepared[performance_path].index(signature)
                end = prepared[performance_path].index("\n}\n", start) + len("\n}\n")
                combat = prepared[performance_path][start:end]
                self.assertEqual(1, combat.count("constexpr int PASSES = 128;"))
                prepared[performance_path] = (
                    prepared[performance_path][:start]
                    + combat.replace("constexpr int PASSES = 128;", "constexpr int PASSES = 129;", 1)
                    + prepared[performance_path][end:]
                )
                with self.assertRaises(AssertionError):
                    self.testTileWorkPositiveControlPreservesTheNativeCombatFactBudget()

    def testEveryExistingCaseKeepsItsOrderAndMetadataComesFirst(self):
        for suite, (count, digest) in BASELINE_CASES.items():
            source = (ROOT / f"tests/unit/test_{suite}.cpp").read_text(encoding="utf-8")
            signature = "int main(int argc, char **argv) {" if suite == "map" else "int main() {"
            main = source[source.rindex(signature) :]
            calls = re.findall(
                r'nativeTestProfile\(\)\.run\("(test\w+)",\s*'
                r'(?:(test\w+)\);|\[&\] \{\s*runTimedGuiCancellationTest\("(test\w+)",\s*(test\w+)\);\s*\}\);)',
                main,
            )
            additions = ADDITIONAL_CASES.get(suite, ())
            self.assertEqual(count + len(additions), len(calls), suite)
            self.assertTrue(
                all(
                    name == callback if callback else name == timed_name == timed_callback
                    for name, callback, timed_name, timed_callback in calls
                ),
                suite,
            )
            names = [name for name, *_callbacks in calls]
            self.assertEqual(additions, tuple(name for name in names if name in additions), suite)
            baseline_names = [name for name in names if name not in additions]
            self.assertEqual(count, len(baseline_names), suite)
            self.assertEqual(digest, hashlib.sha256("\n".join(baseline_names).encode()).hexdigest(), suite)
            self.assertFalse(re.search(r"^\s+(test\w+)\(\);", main, re.MULTILINE), suite)
            self.assertIn("return finish_tests();", main)
            if suite == "handler":
                self.assertEqual("testGameplayMetadataIsAvailableBeforePluginLoading", names[0])
                self.assertEqual(3, sum(bool(timed_name) for _name, _callback, timed_name, _timed_callback in calls))

    def testProfilesGoIntoTheUploadedSourceCoverageDirectoryWithoutChangingLimits(self):
        cmake = (ROOT / "CMakeLists.txt").read_text(encoding="utf-8")
        for suite in BASELINE_CASES:
            self.assertRegex(
                cmake,
                rf"target_compile_definitions\({suite}_unit_tests PRIVATE\s+"
                r'GAME_NATIVE_TEST_PROFILE_DIR="\$\{CMAKE_CURRENT_SOURCE_DIR\}/coverage/native-test-profiles"\)',
            )
        self.assertRegex(cmake, r'LABELS "for_unit_tests;unit;\$\{target_name\}"\s+TIMEOUT 60')
        workflow = (ROOT / ".github/workflows/build.yml").read_text(encoding="utf-8")
        self.assertIn("coverage/", workflow)

    def testMeasuredHotCasesKeepTheirSamplingCountsAndExposeNestedPhases(self):
        handler = (ROOT / "tests/unit/test_handler.cpp").read_text(encoding="utf-8")
        self.assertTrue('nativeTestProfile().run("primeEncounterFixtureLevels",' in handler)
        for test_name, phases, loops in (
            (
                "test_rng_handler_encounter_candidates_stay_in_stable_power_buckets",
                ("CRngHandler::CRngHandler", "encounter samples(full-budget)", "encounter samples(tight-budget)"),
                2,
            ),
            (
                "test_rng_handler_excludes_player_templates_from_encounters",
                ("CRngHandler::CRngHandler", "encounter samples(player-exclusion)"),
                1,
            ),
        ):
            body = handler.split(f"void {test_name}() {{", 1)[1].split("\n}\n", 1)[0]
            self.assertEqual(loops, body.count("for (int attempt = 0; attempt < 256; attempt++)"))
            for phase in phases:
                self.assertTrue(f'nativeTestProfile().run("{phase}",' in body)
        map_source = (ROOT / "tests/unit/test_map.cpp").read_text(encoding="utf-8")
        race_case = map_source.split("void test_loader_race_overloads_preserve_default_and_attach_race() {", 1)[1]
        race_case = race_case.split("\n}\n", 1)[0]
        self.assertEqual(3, race_case.count('nativeTestProfile().run("CGameLoader::startGameWithPlayer",'))
        self.assertTrue('nativeTestProfile().run("CGameLoader::startRandomGameWithPlayer",' in race_case)
        self.assertEqual(1, race_case.count("CGameLoader::startRandomGameWithPlayer(random_game"))

    def sevenSunsWarningSource(self):
        path = ROOT / "src/handler/CSevenSunsDialogue.cpp"
        self.assertTrue(path.is_file(), "Finite owned Seven Suns warning dialogue is absent")
        return path.read_text(encoding="utf-8")

    def testSevenSunsWarningOwnsExactlyTheTwelveReachableSourceEdges(self):
        source = self.sevenSunsWarningSource()
        graph = source.split("constexpr std::array<Edge, 12> Edges{{", 1)[1].split("}};", 1)[0]
        rows = re.findall(
            r"\{(\d+),\s*(\d+),\s*(\d+),\s*(true|false),\s*(true|false),\s*(true|false),\s*(true|false)\}", graph
        )
        edges = {int(row[0]): (int(row[1]), int(row[2]), *(value == "true" for value in row[3:])) for row in rows}
        self.assertEqual(12, len(rows))
        self.assertEqual({0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 15, 16}, set(edges))
        self.assertEqual((0, 1, False, True, True, False), edges[1])
        self.assertEqual((1, 8, True, False, False, False), edges[5])
        self.assertEqual({9, 15, 16}, {edge for edge, row in edges.items() if row[-1]})
        paths = []

        def visit(state, asked, path):
            for edge, row in edges.items():
                origin, target, needs_asked, set_asked, _checked, escape = row
                if origin != state or needs_asked and not asked:
                    continue
                if escape:
                    paths.append(path + [edge])
                else:
                    visit(target, asked or set_asked, path + [edge])

        visit(0, False, [])
        self.assertEqual(9, len(paths))
        self.assertTrue(all(len(path) == 3 for path in paths))

    def testSevenSunsWarningKeepsAuthorityWeakAcrossUiAndChecksPublicEpoch(self):
        source = self.sevenSunsWarningSource()
        state = source.split("struct CSevenSunsDialogue::State {", 1)[1].split("std::mutex CSevenSunsDialogue", 1)[0]
        self.assertIn("std::weak_ptr<CGame> game;", state)
        self.assertNotIn("std::shared_ptr<CGame> game;", state)
        for token in (
            "getMapBindingEpoch() == epoch",
            "getAssignedPlayer() == player",
            'getObjectByName("player") == player',
            "isTransitionGenerationCurrent(generation)",
            '"AR0601#actor2"',
            '"DOPPSM"',
        ):
            self.assertIn(token, state)
        self.assertNotIn("UnsafeOperationLease", state)

    def testSevenSunsWarningSceneRetirementIsPrivateAndSkipsDestroyAndEffectCleanup(self):
        source = self.sevenSunsWarningSource()
        header = (ROOT / "src/core/CSceneManager.h").read_text(encoding="utf-8")
        primitive = (
            (ROOT / "src/core/CSceneManager.cpp")
            .read_text(encoding="utf-8")
            .split("void CSceneManager::retireObjectWithoutEvents(", 1)[1]
        )
        self.assertIn("friend class CSevenSunsDialogue;", header)
        self.assertGreater(
            header.index("void retireObjectWithoutEvents("),
            header.index("  private:", header.index("class CSceneManager :")),
        )
        self.assertIn("map->removeObjectWithoutEvents(object)", primitive)
        self.assertIn("object->owningMap.expired()", primitive)
        for forbidden in (
            "releaseEffectReferences(",
            "removeObjectAsync(",
            "onDestroy",
            "defeatedCreature(",
            "co_await",
        ):
            self.assertNotIn(forbidden, primitive)
        self.assertNotIn("releaseEffectReferences(", source)

    def testSevenSunsWarningCommitsEachEdgeUnderOnlyABoundedLease(self):
        source = self.sevenSunsWarningSource()
        method = source.split("json CSevenSunsDialogue::advance(", 1)[1].split("json CSevenSunsDialogue::close()", 1)[0]
        self.assertLess(method.index("tryBeginUnsafeOperation()"), method.index('["status"] = "pending"'))
        self.assertLess(method.index("retained.write(state->actor, check)"), method.index("retireObjectWithoutEvents("))
        self.assertLess(method.index('row["status"] = selected->escape'), method.index("lease->finish()"))
        self.assertIn("lease->quarantine();", method)
        self.assertIn("state->poisoned = true;", method)
        self.assertNotIn("co_await", method)
        close = source.split("json CSevenSunsDialogue::close()", 1)[1]
        self.assertNotIn("writeRow(", close)
        self.assertNotIn("tryBeginUnsafeOperation", close)

    def testSevenSunsWarningFirstChoiceRecordsSourceOrderAndCurrentCityBookkeeping(self):
        source = self.sevenSunsWarningSource()
        method = source.split("json CSevenSunsDialogue::advance(", 1)[1]
        self.assertLess(
            method.index('writeGlobal("AskedForTour", 1, check)'),
            method.index('writeGlobal("CheckedSevenSuns", 2, check)'),
        )
        self.assertIn("if (state->firstChoice)", method)
        for token in (
            "plugin_cityTalked",
            "plugin_cityTalkCount",
            "plugin_cityHistoryFrozen",
            "plugin_cityHistory",
            "plugin_cityStartingProfile",
        ):
            self.assertIn(token, source)
        begin = source.split("CSevenSunsDialogue::begin(", 1)[1].split("void CSevenSunsDialogue::requireCurrent", 1)[0]
        self.assertNotIn("recordFirstChoice(", begin)
        self.assertLess(begin.index("validateState(value->row)"), begin.index("value->check()"))

    def testSevenSunsWarningUsesSharedCaseInsensitiveNamesAndClassicScope(self):
        source = self.sevenSunsWarningSource()
        self.assertIn('GlobalsKey = "plugin_citySourceGlobals"', source)
        self.assertIn('sourceGlobals.at("GLOBAL")', source)
        self.assertIn("canonicalName(key) == wanted", source)
        self.assertIn("Ambiguous case aliases", source)
        self.assertIn('state->global("AskedForTour") == 1', source)
        self.assertIn("globals.write(std::move(encoded), checkCurrent)", source)
        self.assertNotIn("asked == 0 || asked == 1", source)
        self.assertNotIn("checked == 0 || checked == 2", source)
        self.assertIn('row["globals"] = globalSnapshot()', source)

    def testSevenSunsWarningJournalCallsPropagateRatherThanUseWrapperFallback(self):
        source = self.sevenSunsWarningSource()
        self.assertIn('QuestId = "citySevenSunsWarningLead"', source)
        self.assertIn("CPythonOverrides::find_override", source)
        self.assertIn("pybind11::get_override", source)
        self.assertIn("callback(false);", source)
        self.assertIn("callback().cast<std::string>()", source)
        self.assertIn("captureJournalStrict(journal)", source)
        self.assertIn('journalTextStrict(journal, "getObjective")', source)
        self.assertNotIn("journal->captureJournal(false)", source)
        self.assertIn("quest == journal && quest->getGame() == game", source)
        self.assertGreaterEqual(source.count("requireJournal();"), 5)
        for forbidden in ("addGold(", "addExp(", "giveItem(", "createObject<CCreature>", "createObject<CItem>"):
            self.assertNotIn(forbidden, source)

    def testSevenSunsWarningRejectsIntegerAliasesAndPriorAdmissionQuarantine(self):
        source = self.sevenSunsWarningSource()
        self.assertIn("std::from_chars", source)
        self.assertIn("parsed.ec == std::errc{}", source)
        self.assertNotIn(".get<int>()", source)
        self.assertIn("lease->isSaveAdmissionHealthy()", source)
        begin = source.split("CSevenSunsDialogue::begin(", 1)[1].split("void CSevenSunsDialogue::requireCurrent", 1)[0]
        self.assertLess(begin.index("found->second->poisoned = true"), begin.index("validateState(value->row)"))
        gui = (ROOT / "src/handler/CGuiHandler.cpp").read_text(encoding="utf-8")
        self.assertIn("CSevenSunsDialogue::readInteger(arguments.at(0))", gui)
        context = (ROOT / "src/core/CGameContext.cpp").read_text(encoding="utf-8")
        health = context.split("bool CGameContext::UnsafeOperationLease::isSaveAdmissionHealthy() const", 1)[1].split(
            "void CGameContext::UnsafeOperationLease::release", 1
        )[0]
        for token in ("!state->quarantined", "!local->quarantined", "SaveAdmissionLocks", "isCurrent()"):
            self.assertIn(token, health)

    def testSevenSunsWarningSceneOwnershipSurvivesReloadAndCleansOnlyUnownedActors(self):
        source = self.sevenSunsWarningSource()
        header = (ROOT / "src/core/CMap.h").read_text(encoding="utf-8")
        scene = (ROOT / "src/core/CSceneManager.cpp").read_text(encoding="utf-8")
        map_source = (ROOT / "src/core/CMap.cpp").read_text(encoding="utf-8")
        serializer = (ROOT / "src/core/CSerialization.cpp").read_text(encoding="utf-8")
        self.assertRegex(header, r"getSceneRetiredObjects,\s*setSceneRetiredObjects")
        self.assertIn("sceneRetiredLifetimeOwners", header)
        primitive = scene.split("void CSceneManager::retireObjectWithoutEvents(", 1)[1]
        self.assertLess(
            primitive.index("sceneRetiredLifetimeOwners.insert(object)"),
            primitive.index("removeObjectWithoutEvents(object)"),
        )
        self.assertIn("hasSceneLifetimeOwner(owner, map, actor, true)", source)
        cleanup = map_source.split("CMap::~CMap()", 1)[1].split("CMap::getBounds()", 1)[0]
        self.assertIn("sceneRetiredLifetimeOwners", cleanup)
        self.assertIn("!object->owningMap.expired()", cleanup)
        self.assertIn("entry.second == object", cleanup)
        self.assertNotIn('"DOPPSM"', cleanup)
        setter = map_source.split("void CMap::setSceneRetiredObjects(", 1)[1]
        self.assertIn("sceneRetiredLifetimeOwners.insert(object)", setter)
        self.assertIn("const auto name = property->name();", serializer)
        self.assertIn('if (map && name == "sceneRetiredObjects")', serializer)
        self.assertIn("std::any_cast<const Retired &>(value).empty()", serializer)

    def testSevenSunsWarningPrivateUiFlowOperationsHaveOnlyReadOnlyCapabilityBinding(self):
        self.sevenSunsWarningSource()
        gui = (ROOT / "src/handler/CGuiHandler.cpp").read_text(encoding="utf-8")
        header = (ROOT / "src/handler/CGuiHandler.h").read_text(encoding="utf-8")
        bindings = (ROOT / "src/core/bindings/CModuleWorld.cpp").read_text(encoding="utf-8")
        for operation in ("beginSevenSunsWarning", "advanceSevenSunsWarning", "endSevenSunsWarning"):
            self.assertIn('operation == "' + operation + '"', gui)
            self.assertNotIn('.def("' + operation + '"', bindings)
        self.assertIn("supportsSevenSunsWarning() const { return true; }", header)
        self.assertIn('.def("supportsSevenSunsWarning"', bindings)
        self.assertIn("sevenSuns->requireCurrent();", gui)
        self.assertIn("if (ownedSevenSuns)\n                    throw;", gui)

    def testSevenSunsWarningNativeCasesAndFixedWorkGuardAreRegistered(self):
        self.sevenSunsWarningSource()
        cases = (ROOT / "tests/unit/test_handler.cpp").read_text(encoding="utf-8")
        names = re.findall(r"void (testSevenSunsWarning\w+)\(\)", cases)
        self.assertGreaterEqual(len(names), 10)
        for name in names:
            self.assertEqual(1, cases.count('nativeTestProfile().run("' + name + '"'))
            self.assertIn(name, ADDITIONAL_CASES["handler"])
        perf = (ROOT / "tests/unit/test_engine_hotspot_performance.cpp").read_text(encoding="utf-8")
        self.assertIn("pass < 128", perf)
        self.assertIn("fixture.actorFactories == 0 && fixture.itemFactories == 0 && fixture.questFactories == 1", perf)
        self.assertEqual(1, perf.count("testSevenSunsWarningThreeEdgesAnd128ReplaysAreBounded();"))

    def testSevenSunsMerchantIncludedNativeCasesHaveOnceOnlyProfileRegistration(self):
        handler = (ROOT / "tests/unit/test_handler.cpp").read_text(encoding="utf-8")
        stock = (ROOT / "tests/unit/seven_suns_merchant_stock_cases.h").read_text(encoding="utf-8")
        self.assertEqual(1, handler.count('#include "seven_suns_merchant_stock_cases.h"'))
        merchant_names = re.findall(r"^void (testSevenSunsMerchant\w+)\(\)", handler, re.MULTILINE)
        stock_names = re.findall(r"^void (testSevenSunsStock\w+)\(\)", stock, re.MULTILINE)
        self.assertEqual(17, len(merchant_names))
        self.assertEqual(9, len(stock_names))
        defined = merchant_names + stock_names
        self.assertEqual(26, len(set(defined)))
        main = handler[handler.rindex("int main() {") :]
        calls = re.findall(r'nativeTestProfile\(\)\.run\(\s*"(test\w+)",\s*(test\w+)\);', main)
        selected = [(name, callback) for name, callback in calls if name in defined]
        self.assertEqual(26, len(selected))
        self.assertTrue(all(name == callback for name, callback in selected))
        ordered = tuple(name for name, _callback in selected)
        self.assertEqual(ordered, ADDITIONAL_CASES["handler"][-26:])
        for name in defined:
            self.assertEqual(1, ordered.count(name), name)
        self.assertEqual("testSevenSunsMerchantRejectsUnsignedDumpAliasingBeforeSourceAuthority", ordered[0])
        self.assertTrue(all(name.startswith("testSevenSunsStock") for name in ordered[1:10]))
        self.assertTrue(all(name.startswith("testSevenSunsMerchant") for name in ordered[10:]))


class NativeTestProfileRuntimeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        explicit_fixture = os.environ.get("GAME_NATIVE_TEST_PROFILE_FIXTURE")
        if explicit_fixture:
            binary = Path(explicit_fixture)
            if not binary.is_file():
                raise AssertionError("Configured native profiling fixture is unavailable: " + str(binary))
        else:
            build_root = Path(os.environ.get("GAME_BUILD_DIR", ROOT / "cmake-build-release"))
            if not build_root.is_absolute():
                build_root = ROOT / build_root
            executable_name = "native_test_profile_fixture.exe" if os.name == "nt" else "native_test_profile_fixture"
            build_config = os.environ.get("GAME_BUILD_CONFIG")
            candidates = [build_root / build_config / executable_name] if build_config else []
            if os.name == "nt" and not build_config:
                candidates.append(build_root / "Release" / executable_name)
            candidates.append(build_root / executable_name)
            binary = next((path for path in candidates if path.is_file()), None)
            if binary is None:
                raise unittest.SkipTest("Build native_test_profile_fixture through the for_unit_tests target")
        scratch_root = ROOT / "build"
        scratch_root.mkdir(exist_ok=True)
        cls.temporary = tempfile.TemporaryDirectory(prefix="native-profile-check-", dir=scratch_root)
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.scratch = Path(cls.temporary.name)
        cls.output = cls.scratch / "source coverage" / "profiles"
        cls.binary = binary.resolve()

    def runFixture(self, mode):
        return subprocess.run([str(self.binary), mode, str(self.output)], capture_output=True, text=True, timeout=5)

    def records(self):
        with (self.output / "fixture.tsv").open(encoding="utf-8", newline="") as stream:
            return list(csv.DictReader(stream, delimiter="\t"))

    def testReturnsReferencesNestedCallsAndOriginalExceptionsArePreserved(self):
        result = self.runFixture("success")
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        records = self.records()
        self.assertEqual(
            [
                ("START", "outer"),
                ("START", "setup"),
                ("DONE", "setup"),
                ("DONE", "outer"),
                ("START", "reference"),
                ("DONE", "reference"),
                ("START", "throws"),
                ("EXCEPTION", "throws"),
                ("START", "flush"),
                ("DONE", "flush"),
            ],
            [(record["event"], record["name"]) for record in records],
        )
        for record in records:
            self.assertEqual("fixture", record["suite"])
            self.assertGreaterEqual(float(record["wallMs"]), 0)
            if os.name == "nt" and record["event"] != "START":
                self.assertEqual(-1, float(record["cpuMs"]))
            else:
                self.assertGreaterEqual(float(record["cpuMs"]), 0)

    def testInterruptedActionsRetainTheirFlushedStart(self):
        result = self.runFixture("interrupt")
        self.assertEqual(23, result.returncode, result.stdout + result.stderr)
        self.assertEqual([("START", "interrupted")], [(row["event"], row["name"]) for row in self.records()])

    def testReturnCodeIsUnchanged(self):
        result = self.runFixture("return-code")
        self.assertEqual(17, result.returncode, result.stdout + result.stderr)
        self.assertEqual(["START", "DONE"], [row["event"] for row in self.records()])

    def testNestedSamplingBatchesRunEveryIterationOnce(self):
        result = self.runFixture("sampling-batches")
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertEqual(
            [
                ("START", "unchanged-sampling"),
                ("START", "full-budget"),
                ("DONE", "full-budget"),
                ("START", "tight-budget"),
                ("DONE", "tight-budget"),
                ("START", "player-exclusion"),
                ("DONE", "player-exclusion"),
                ("DONE", "unchanged-sampling"),
            ],
            [(record["event"], record["name"]) for record in self.records()],
        )

    def testUnavailableDiagnosticOutputDoesNotChangeTheAction(self):
        if self.output.exists():
            shutil.rmtree(self.output)
        self.output.parent.mkdir(parents=True, exist_ok=True)
        self.output.write_text("a file blocks the directory", encoding="utf-8")
        try:
            result = self.runFixture("unavailable")
            self.assertEqual(0, result.returncode, result.stdout + result.stderr)
            self.assertIn("profiling file is unavailable", result.stderr)
        finally:
            self.output.unlink()


if __name__ == "__main__":
    unittest.main()
