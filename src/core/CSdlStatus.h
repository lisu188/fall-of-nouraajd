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
#pragma once

#include <functional>
#include <type_traits>

namespace fn::sdl {
template <typename F, typename OnError> auto callChecked(F &&action, OnError &&onError) {
    using Result = std::invoke_result_t<F &>;
    if constexpr (std::is_void_v<Result>) {
        std::invoke(action);
    } else {
        static_assert(std::is_same_v<Result, bool> || std::is_same_v<Result, int> || std::is_pointer_v<Result>);
        auto result = std::invoke(action);
        if constexpr (std::is_same_v<Result, int>) {
            if (result == -1)
                std::invoke(onError);
        } else {
            if (!result)
                std::invoke(onError);
        }
        return result;
    }
}
} // namespace fn::sdl
