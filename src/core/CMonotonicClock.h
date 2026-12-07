#pragma once

#include <chrono>
#include <cstdint>

namespace game_clock {
using Tick = std::uint64_t;

inline Tick nowMilliseconds() {
    using Clock = std::chrono::steady_clock;
    static const auto origin = Clock::now();
    return static_cast<Tick>(std::chrono::duration_cast<std::chrono::milliseconds>(Clock::now() - origin).count());
}

constexpr Tick elapsedMilliseconds(Tick start, Tick now) {
    return now >= start ? now - start : 0;
}

inline Tick elapsedMilliseconds(Tick start) {
    return elapsedMilliseconds(start, nowMilliseconds());
}
} // namespace game_clock
