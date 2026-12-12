/*
fall-of-nouraajd c++ dark fantasy game
Copyright (C) 2026 Andrzej Lis
SPDX-License-Identifier: GPL-3.0-or-later
*/
#pragma once

#include <cstdlib>
#include <optional>
#include <stdexcept>
#include <string>
#include <utility>

// Use only while other threads are not reading or changing the process environment.
class ScopedEnvironmentVariable {
  public:
    ScopedEnvironmentVariable(std::string name, const std::optional<std::string> &value) : name(std::move(name)) {
        if (const char *current = std::getenv(this->name.c_str())) {
            previous = current;
        }
        set(value);
    }

    ScopedEnvironmentVariable(const ScopedEnvironmentVariable &) = delete;
    ScopedEnvironmentVariable &operator=(const ScopedEnvironmentVariable &) = delete;
    ScopedEnvironmentVariable(ScopedEnvironmentVariable &&) = delete;
    ScopedEnvironmentVariable &operator=(ScopedEnvironmentVariable &&) = delete;

    ~ScopedEnvironmentVariable() { apply(previous); }

    void set(const std::optional<std::string> &value) const {
        if (apply(value) != 0) {
            throw std::runtime_error("Cannot update test environment variable " + name);
        }
    }

  private:
    int apply(const std::optional<std::string> &value) const noexcept {
#ifdef _WIN32
        return _putenv_s(name.c_str(), value ? value->c_str() : "");
#else
        return value ? setenv(name.c_str(), value->c_str(), 1) : unsetenv(name.c_str());
#endif
    }

    std::string name;
    std::optional<std::string> previous;
};
