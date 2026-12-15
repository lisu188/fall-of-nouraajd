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
#if defined(__ANDROID__)

#include "CAndroidPython.h"
#include "core/CProvider.h"
#include "core/CScopeExit.h"

#include <Python.h>
#include <pybind11/pytypes.h>
#include <SDL3/SDL.h>
#include <SDL3/SDL_main.h>
#include <SDL3/SDL_system.h>

#include <cstdlib>
#include <exception>
#include <filesystem>
#include <optional>
#include <string>

extern "C" PyObject *PyInit__game();

namespace {
namespace py = pybind11;

std::optional<std::filesystem::path> find_python_stdlib(const std::filesystem::path &pythonRoot) {
    const auto libraryRoot = pythonRoot / "lib";
    std::error_code errorCode;
    if (!std::filesystem::is_directory(libraryRoot, errorCode) || errorCode) {
        return std::nullopt;
    }

    std::optional<std::filesystem::path> result;
    for (std::filesystem::directory_iterator it(libraryRoot, errorCode), end; !errorCode && it != end; it.increment(errorCode)) {
        if (!it->is_directory(errorCode) || errorCode) {
            continue;
        }
        const std::string name = it->path().filename().string();
        if (name.rfind("python3.", 0) != 0) {
            continue;
        }
        if (result) {
            return std::nullopt;
        }
        result = it->path();
    }
    return errorCode ? std::nullopt : result;
}

bool configurePythonTempDirectory(const std::filesystem::path &writableRoot, bool replaceEmpty) {
    const auto tempRoot = writableRoot / "tmp";
    std::error_code errorCode;
    std::filesystem::create_directories(tempRoot, errorCode);
    if (errorCode) {
        SDL_LogError(SDL_LOG_CATEGORY_APPLICATION, "Failed to create Python temporary directory: %s",
                     tempRoot.string().c_str());
        return false;
    }
    const int status = replaceEmpty ? ::setenv("TMPDIR", tempRoot.string().c_str(), 1)
                                    : ::setenv("TMPDIR", tempRoot.string().c_str(), 0);
    if (status != 0) {
        SDL_LogError(SDL_LOG_CATEGORY_APPLICATION, "Failed to configure TMPDIR for embedded Python");
        return false;
    }
    return true;
}

bool prepend_runtime_path(const std::filesystem::path &runtimeRoot) {
    PyObject *sysPath = PySys_GetObject("path");
    if (sysPath == nullptr || !PyList_Check(sysPath)) {
        return false;
    }

    const auto runtimePath = py::reinterpret_steal<py::object>(PyUnicode_DecodeFSDefault(runtimeRoot.string().c_str()));
    return runtimePath && PyList_Insert(sysPath, 0, runtimePath.ptr()) == 0;
}

int initializePython(const std::filesystem::path &pythonRoot) {
    if (PyImport_AppendInittab("_game", &PyInit__game) == -1) {
        SDL_LogError(SDL_LOG_CATEGORY_APPLICATION, "Failed to register built-in _game Python module");
        return 20;
    }

    PyConfig config;
    PyConfig_InitPythonConfig(&config);
    const CScopeExit clearConfig([&config] { PyConfig_Clear(&config); });
    config.isolated = 1;
    config.use_environment = 0;
    config.parse_argv = 0;
    config.install_signal_handlers = 0;

    PyStatus status = PyConfig_SetBytesString(&config, &config.home, pythonRoot.string().c_str());
    if (PyStatus_Exception(status)) {
        SDL_LogError(SDL_LOG_CATEGORY_APPLICATION, "Failed to configure embedded Python: %s",
                     status.err_msg == nullptr ? "unknown error" : status.err_msg);
        return 21;
    }

    status = Py_InitializeFromConfig(&config);
    if (PyStatus_Exception(status)) {
        SDL_LogError(SDL_LOG_CATEGORY_APPLICATION, "Failed to initialize embedded Python: %s",
                     status.err_msg == nullptr ? "unknown error" : status.err_msg);
        return 22;
    }

    return 0;
}

int launchGame(const std::filesystem::path &runtimeRoot) {
    if (!prepend_runtime_path(runtimeRoot)) {
        PyErr_Print();
        SDL_LogError(SDL_LOG_CATEGORY_APPLICATION, "Failed to prepend the game runtime to sys.path");
        return 23;
    }
    const auto gameModule = py::reinterpret_steal<py::object>(PyImport_ImportModule("game"));
    if (!gameModule) {
        PyErr_Print();
        SDL_LogError(SDL_LOG_CATEGORY_APPLICATION, "Failed to import game.py");
        return 24;
    }
    const auto callResult = py::reinterpret_steal<py::object>(PyObject_CallMethod(gameModule.ptr(), "new", nullptr));
    if (!callResult) {
        PyErr_Print();
        SDL_LogError(SDL_LOG_CATEGORY_APPLICATION, "game.new() failed");
        return 25;
    }
    return 0;
}

int run_python_game(const std::filesystem::path &runtimeRoot, const std::filesystem::path &pythonRoot) {
    return fn::android::runEmbeddedPython([&] { return initializePython(pythonRoot); },
                                          [&] { return launchGame(runtimeRoot); },
                                          []() noexcept { return Py_FinalizeEx(); });
}

} // namespace

int main(int, char **) try {
    const char *internalStorage = SDL_GetAndroidInternalStoragePath();
    if (internalStorage == nullptr || *internalStorage == '\0') {
        SDL_LogError(SDL_LOG_CATEGORY_APPLICATION, "SDL did not provide Android internal storage path");
        return 10;
    }

    const std::filesystem::path filesRoot(internalStorage);
    const auto runtimeRoot = filesRoot / "runtime";
    const auto writableRoot = filesRoot / "user";
    const auto pythonRoot = filesRoot / "python";

    if (!std::filesystem::is_directory(runtimeRoot)) {
        SDL_LogError(SDL_LOG_CATEGORY_APPLICATION, "Extracted game runtime is missing: %s", runtimeRoot.string().c_str());
        return 11;
    }
    if (!std::filesystem::is_directory(pythonRoot)) {
        SDL_LogError(SDL_LOG_CATEGORY_APPLICATION, "Extracted Python runtime is missing: %s", pythonRoot.string().c_str());
        return 12;
    }
    if (!find_python_stdlib(pythonRoot)) {
        SDL_LogError(SDL_LOG_CATEGORY_APPLICATION, "Expected exactly one extracted python3.* standard-library directory");
        return 13;
    }
    if (!CResourcesProvider::configurePlatformRoots(runtimeRoot.string(), writableRoot.string())) {
        return 14;
    }
    int result = 0;
    {
        const CScopeExit clearRoots([&result]() noexcept {
            try {
                CResourcesProvider::clearPlatformRoots();
            } catch (...) {
                SDL_LogError(SDL_LOG_CATEGORY_APPLICATION, "Failed to restore Android resource roots");
                if (result == 0)
                    result = 27;
            }
        });
        result = fn::android::runWithTemporaryDirectory(
            std::getenv("TMPDIR"),
            [&](bool replaceEmpty) { return configurePythonTempDirectory(writableRoot, replaceEmpty); },
            [&] { return run_python_game(runtimeRoot, pythonRoot); },
            [](bool wasEmpty) noexcept {
                const int status = wasEmpty ? ::setenv("TMPDIR", "", 1) : ::unsetenv("TMPDIR");
                if (status != 0)
                    SDL_LogError(SDL_LOG_CATEGORY_APPLICATION, "Failed to restore TMPDIR after embedded Python");
                return status;
            });
    }
    return result;
} catch (const std::exception &error) {
    SDL_LogError(SDL_LOG_CATEGORY_APPLICATION, "Android host failed: %s", error.what());
    return 27;
} catch (...) {
    SDL_LogError(SDL_LOG_CATEGORY_APPLICATION, "Android host failed");
    return 27;
}

#endif
