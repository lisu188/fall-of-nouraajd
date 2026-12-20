#include "core/CMonotonicClock.h"

#include <cstdlib>
#include <iostream>
#include <limits>

using game_clock::Tick;

constexpr Tick boundary = Tick{1} << 32;
static_assert(game_clock::elapsedMilliseconds(boundary - 20, boundary + 30) == 50);
static_assert(game_clock::elapsedMilliseconds(boundary + 100, boundary + 100 + 8000) == 8000);
static_assert(game_clock::elapsedMilliseconds(boundary + 100, boundary + 100 + 7999) < 8000);
static_assert(game_clock::elapsedMilliseconds(100, 99) == 0);
static_assert(game_clock::elapsedMilliseconds(0, std::numeric_limits<Tick>::max()) ==
              std::numeric_limits<Tick>::max());

int main() {
    auto previous = game_clock::nowMilliseconds();
    for (int i = 0; i < 1000; ++i) {
        const auto current = game_clock::nowMilliseconds();
        if (current < previous) {
            std::cerr << "monotonic clock moved backwards\n";
            return EXIT_FAILURE;
        }
        previous = current;
    }
    std::cout << "monotonic clock and 64-bit timeout boundary checks passed\n";
    return EXIT_SUCCESS;
}
