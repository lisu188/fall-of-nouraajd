/*
fall-of-nouraajd c++ dark fantasy game
Copyright (C) 2025-2026  Andrzej Lis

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

#include "core/CExport.h"
#include "core/CGlobal.h"

class CGameObject;

namespace CPythonOverrides {

inline bool hasAttachedPythonThread() { return PyGILState_Check(); }

GAME_CORE_EXPORT std::unordered_map<const CGameObject *, pybind11::object> &instances();

inline void retain(const std::shared_ptr<CGameObject> &object, const pybind11::object &instance) {
    if (!hasAttachedPythonThread()) {
        return;
    }
    instances()[object.get()] = instance;
}

inline pybind11::object *find(const CGameObject *object) {
    auto it = instances().find(object);
    if (it == instances().end()) {
        return nullptr;
    }
    return &it->second;
}

inline void release(const CGameObject *object) {
    if (!hasAttachedPythonThread()) {
        return;
    }
    auto it = instances().find(object);
    if (it == instances().end()) {
        return;
    }
    instances().erase(it);
}

inline pybind11::object find_override(const CGameObject *object, const char *method_name) {
    const auto *retained = find(object);
    if (!retained) {
        return pybind11::none();
    }

    // Attribute lookup can run Python code that releases this registry entry.
    const pybind11::object instance = *retained;
    pybind11::tuple mro = pybind11::type::of(instance).attr("__mro__");
    for (pybind11::handle cls : mro) {
        const pybind11::object dict = cls.attr("__dict__");
        if (!dict.is_none() && dict.contains(method_name)) {
            const pybind11::object module = cls.attr("__module__");
            if (module.is_none() || module.cast<std::string>() == "_game") {
                return pybind11::none();
            }
            return instance.attr(method_name);
        }
    }

    return pybind11::none();
}

} // namespace CPythonOverrides
