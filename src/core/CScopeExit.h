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

#include <type_traits>
#include <utility>

// Owns one cleanup action. As for any destructor, the callback must not throw.
template <typename Callback> class CScopeExit {
  public:
    explicit CScopeExit(Callback callback) noexcept(std::is_nothrow_move_constructible_v<Callback>)
        : callback(std::move(callback)) {}
    CScopeExit(const CScopeExit &) = delete;
    CScopeExit &operator=(const CScopeExit &) = delete;
    CScopeExit(CScopeExit &&) = delete;
    CScopeExit &operator=(CScopeExit &&) = delete;

    ~CScopeExit() noexcept {
        if (active) {
            callback();
        }
    }

    void release() noexcept { active = false; }

  private:
    Callback callback;
    bool active = true;
};
