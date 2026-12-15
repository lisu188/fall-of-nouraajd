/*
fall-of-nouraajd c++ dark fantasy game
Copyright (C) 2026 Andrzej Lis
SPDX-License-Identifier: GPL-3.0-or-later
*/
#pragma once

#include <vutil.h>

#include <random>

class ScopedRng {
  public:
    ScopedRng() = default;
    ScopedRng(const ScopedRng &) = delete;
    ScopedRng &operator=(const ScopedRng &) = delete;
    ~ScopedRng() { vstd::rng() = previous; }

  private:
    std::mt19937_64 previous = vstd::rng();
};
