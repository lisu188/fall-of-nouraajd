/*
fall-of-nouraajd c++ dark fantasy game
Copyright (C) 2026 Andrzej Lis
SPDX-License-Identifier: GPL-3.0-or-later
*/
#pragma once

#include "../../core/CScopeExit.h"

namespace fn::android {
template <typename Launch, typename Cleanup> int runWithCleanup(Launch &launch, Cleanup &&cleanup, int cleanupError) {
    int result = 0;
    {
        const CScopeExit shutdown([&]() noexcept {
            if (cleanup() < 0 && result == 0) {
                result = cleanupError;
            }
        });
        result = launch();
    }
    return result;
}

// Python-owned launch locals must die before the interpreter is finalized.
template <typename Initialize, typename Launch, typename Finalize>
int runEmbeddedPython(Initialize initialize, Launch launch, Finalize finalize) {
    if (const int error = initialize(); error != 0) {
        return error;
    }
    return runWithCleanup(launch, finalize, 26);
}

template <typename Configure, typename Launch, typename Restore>
int runWithTemporaryDirectory(const char *existing, Configure configure, Launch launch, Restore restore) {
    if (existing && *existing) {
        return launch();
    }
    // A write can invalidate the address returned by getenv. Only the prior presence matters.
    const bool wasEmpty = existing != nullptr;
    if (!configure(wasEmpty)) {
        return 15;
    }
    return runWithCleanup(launch, [&]() noexcept { return restore(wasEmpty); }, 27);
}
} // namespace fn::android
