/*
fall-of-nouraajd c++ dark fantasy game
Copyright (C) 2026 Andrzej Lis
SPDX-License-Identifier: GPL-3.0-or-later
*/
#pragma once

#include "../../core/CScopeExit.h"

namespace fn::android {
// Python-owned launch locals must die before the interpreter is finalized.
template <typename Initialize, typename Launch, typename Finalize>
int runEmbeddedPython(Initialize initialize, Launch launch, Finalize finalize) {
    if (const int error = initialize(); error != 0) {
        return error;
    }
    int result = 0;
    {
        const CScopeExit shutdown([&]() noexcept {
            if (finalize() < 0 && result == 0) {
                result = 26;
            }
        });
        result = launch();
    }
    return result;
}
} // namespace fn::android
