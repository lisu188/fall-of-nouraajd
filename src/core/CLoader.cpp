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
#include "core/CLoader.h"
#include "core/CController.h"
#include "core/CGameContext.h"
#include "core/CJsonUtil.h"
#include "core/CSaveFormat.h"
#include "core/CSceneManager.h"
#include "core/CScopeExit.h"
#include "core/CTypes.h"
#include "gui/CGui.h"
#include "gui/object/CMapGraphicsObject.h"
#include "handler/CGuiHandler.h"
#include "handler/CRngHandler.h"
#include "handler/CScriptHandler.h"
#include "object/CCreature.h"
#include "object/CCreatureRace.h"
#include "object/CPlayer.h"
#include "core/CTypeRegistration.h"
#include <pybind11/eval.h>
#include <rdg.h>
#include <vhex.h>

#include <algorithm>
#include <cctype>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <optional>
#include <utility>

std::set<std::string> getConfigPaths(const std::shared_ptr<CResourcesProvider> &resourcesProvider,
                                     const std::string &mapName);

std::string getMapPath(std::string mapName);

std::set<std::string> get_saved_map_dependencies(const std::shared_ptr<CGame> &game, const json &save,
                                                 const std::string &mapName);

bool load_map_resources(const std::shared_ptr<CGame> &game, const std::string &mapName,
                        const std::function<bool()> &isCurrent = {});

// The same registration survives a cached revisit. A failed restore releases its
// provisional registration even if snapshot construction throws before a map exists.
class CMapResourceScope {
  public:
    CMapResourceScope(const std::shared_ptr<CResourcesProvider> &provider, std::string name, const std::string &root)
        : provider(provider), name(std::move(name)) {
        provider->addScopedRoot(this->name, root);
    }

    CMapResourceScope(const CMapResourceScope &) = delete;
    CMapResourceScope &operator=(const CMapResourceScope &) = delete;

    ~CMapResourceScope() {
        if (auto owner = provider.lock()) {
            owner->releaseScopedRoot(name);
        }
    }

  private:
    std::weak_ptr<CResourcesProvider> provider;
    std::string name;
};

std::shared_ptr<CMapResourceScope> activateMapScope(const std::shared_ptr<CGame> &game, const std::string &mapName) {
    const auto provider = game->getResourcesProvider();
    const auto root = provider->getPathFromBaseSearchPath("maps/" + mapName);
    if (root.empty() || mapName.empty()) {
        return {};
    }
    auto scope = std::make_shared<CMapResourceScope>(provider, mapName, root);
    provider->setActiveScope(mapName);
    return scope;
}

class CScopedGameMap {
  public:
    explicit CScopedGameMap(std::shared_ptr<CGame> game, std::shared_ptr<CMap> replacement = nullptr,
                            std::function<bool()> canRestore = {})
        : game(std::move(game)), previous(this->game ? this->game->getMap() : nullptr), replacement(replacement),
          canRestore(std::move(canRestore)) {
        if (this->game) {
            // Resource registration needs a detached map context, but it does not commit a scene change.
            this->game->setMapForResourceLoad(std::move(replacement));
        }
    }

    ~CScopedGameMap() {
        if (game && (!canRestore || (canRestore() && game->getMap() == replacement))) {
            game->setMapForResourceLoad(previous);
        }
    }

    CScopedGameMap(const CScopedGameMap &) = delete;
    CScopedGameMap &operator=(const CScopedGameMap &) = delete;

  private:
    std::shared_ptr<CGame> game;
    std::shared_ptr<CMap> previous;
    std::shared_ptr<CMap> replacement;
    std::function<bool()> canRestore;
};

namespace {
class ScopedResourceScope {
  public:
    explicit ScopedResourceScope(std::shared_ptr<CResourcesProvider> provider, std::function<bool()> canRestore = {})
        : provider(std::move(provider)), previous(this->provider->getActiveScope()), canRestore(std::move(canRestore)) {
    }

    ~ScopedResourceScope() {
        if (!committed && (!canRestore || canRestore())) {
            provider->setActiveScope(previous);
        }
    }

    ScopedResourceScope(const ScopedResourceScope &) = delete;
    ScopedResourceScope &operator=(const ScopedResourceScope &) = delete;
    ScopedResourceScope(ScopedResourceScope &&) = delete;
    ScopedResourceScope &operator=(ScopedResourceScope &&) = delete;

    void commit() { committed = true; }

  private:
    std::shared_ptr<CResourcesProvider> provider;
    std::string previous;
    std::function<bool()> canRestore;
    bool committed = false;
};

constexpr const char *PLUGIN_MANIFEST_PATH = "plugins/manifest.json";
constexpr std::size_t MAX_TILESET_ID = 16384;
constexpr int MAX_TMX_LAYER_CELLS = 1'000'000;

struct SaveLoadResult {
    std::shared_ptr<CMap> map;
    std::string sourcePath;
    bool recoveredFromBackup = false;
};

std::optional<std::string> normalize_relative_resource_path(const std::string &path) {
    const std::filesystem::path resourcePath(path);
    if (path.empty() || resourcePath.is_absolute() || resourcePath.has_root_name()) {
        return std::nullopt;
    }

    const auto normalized = resourcePath.lexically_normal().generic_string();
    if (normalized.empty() || normalized == "." || normalized == ".." || normalized.starts_with("../") ||
        normalized.contains("/../")) {
        return std::nullopt;
    }
    return normalized;
}

bool is_allowed_python_plugin_path(const std::string &path) {
    const auto normalized = normalize_relative_resource_path(path);
    if (!normalized || !normalized->ends_with(".py")) {
        return false;
    }

    const std::filesystem::path pluginPath(*normalized);
    if (normalized->starts_with("plugins/")) {
        return true;
    }

    if (pluginPath.filename() != "script.py") {
        return false;
    }
    auto parent = pluginPath.parent_path();
    if (parent.parent_path() != "maps") {
        return false;
    }
    return CSaveFormat::isValidMapName(parent.filename().string());
}

bool is_safe_proxy_attr(const std::string &name) {
    return name != "__builtins__" && name != "__cached__" && name != "__file__" && name != "__loader__" &&
           name != "__spec__";
}

pybind11::dict build_restricted_plugin_builtins();

pybind11::module_ initialized_proxy_module(const char *name) {
    auto moduleName = pybind11::str(name);
    auto module = PyImport_GetModule(moduleName.ptr());
    if (module == nullptr) {
        if (!PyErr_Occurred()) {
            PyErr_Format(PyExc_ImportError, "Allowed Python resource plugin module is not initialized: %s", name);
        }
        throw pybind11::error_already_set();
    }
    return pybind11::reinterpret_steal<pybind11::module_>(module);
}

void clear_proxy_exception_frames(pybind11::handle exception) {
    PyException_SetTraceback(exception.ptr(), Py_None);
    PyException_SetCause(exception.ptr(), nullptr);
    PyException_SetContext(exception.ptr(), nullptr);
}

PyObject *safe_json_call(PyObject *safeDecodeError, PyObject *args, PyObject *kwargs, const char *functionName) {
    try {
        auto jsonModule = initialized_proxy_module("json");
        PyObject *result = PyObject_Call(jsonModule.attr(functionName).ptr(), args, kwargs);
        if (result != nullptr) {
            return result;
        }
        pybind11::error_already_set error;
        if (error.matches(jsonModule.attr("JSONDecodeError"))) {
            auto value = error.value();
            auto safeError = pybind11::reinterpret_borrow<pybind11::object>(safeDecodeError)(
                value.attr("msg"), value.attr("doc"), value.attr("pos"));
            PyErr_SetObject(safeDecodeError, safeError.ptr());
        } else {
            clear_proxy_exception_frames(error.value());
            PyErr_SetObject(error.type().ptr(), error.value().ptr());
        }
        return nullptr;
    } catch (pybind11::error_already_set &error) {
        clear_proxy_exception_frames(error.value());
        PyErr_SetObject(error.type().ptr(), error.value().ptr());
        return nullptr;
    }
}

PyObject *safe_json_loads(PyObject *self, PyObject *args, PyObject *kwargs) {
    return safe_json_call(self, args, kwargs, "loads");
}

PyObject *safe_json_dumps(PyObject *self, PyObject *args, PyObject *kwargs) {
    return safe_json_call(self, args, kwargs, "dumps");
}

template <typename T = pybind11::object> T takePythonReference(PyObject *reference) {
    if (!reference) {
        throw pybind11::error_already_set();
    }
    return pybind11::reinterpret_steal<T>(reference);
}

pybind11::object optionalPythonAttribute(pybind11::handle owner, const char *name) {
    // Python 3.12's PyObject_HasAttrString suppresses exceptions from descriptors.
    try {
        return pybind11::getattr(owner, name);
    } catch (const pybind11::error_already_set &error) {
        if (!error.matches(PyExc_AttributeError)) {
            throw;
        }
        return {};
    }
}

PyObject *build_safe_json_proxy_module() {
    pybind11::module_ proxy = takePythonReference<pybind11::module_>(PyModule_New("json"));
    proxy.attr("__name__") = "json";
    proxy.attr("__package__") = pybind11::none();
    proxy.attr("__builtins__") = build_restricted_plugin_builtins();
    auto jsonModule = initialized_proxy_module("json");
    constexpr auto exceptionCache = "_nouraajd_resource_decode_error";
    auto decodeError = optionalPythonAttribute(jsonModule, exceptionCache);
    if (!decodeError) {
        decodeError = takePythonReference(PyErr_NewException("json.JSONDecodeError", PyExc_ValueError, nullptr));
        decodeError.attr("__init__") = pybind11::cpp_function(
            [](pybind11::object self, pybind11::str msg, pybind11::str doc, pybind11::ssize_t pos) {
                const auto line = doc.attr("count")("\n", 0, pos).cast<pybind11::ssize_t>() + 1;
                const auto column = pos - doc.attr("rfind")("\n", 0, pos).cast<pybind11::ssize_t>();
                const auto message = msg.cast<std::string>() + ": line " + std::to_string(line) + " column " +
                                     std::to_string(column) + " (char " + std::to_string(pos) + ")";
                pybind11::reinterpret_borrow<pybind11::object>(PyExc_ValueError).attr("__init__")(self, message);
                self.attr("msg") = msg;
                self.attr("doc") = doc;
                self.attr("pos") = pos;
                self.attr("lineno") = line;
                self.attr("colno") = column;
            },
            pybind11::is_method(decodeError), pybind11::arg("msg"), pybind11::arg("doc"), pybind11::arg("pos"));
        jsonModule.attr(exceptionCache) = decodeError;
    }
    static PyMethodDef loadsMethod = {"loads", reinterpret_cast<PyCFunction>(safe_json_loads),
                                      METH_VARARGS | METH_KEYWORDS, nullptr};
    static PyMethodDef dumpsMethod = {"dumps", reinterpret_cast<PyCFunction>(safe_json_dumps),
                                      METH_VARARGS | METH_KEYWORDS, nullptr};
    proxy.attr("loads") = takePythonReference(PyCFunction_New(&loadsMethod, decodeError.ptr()));
    proxy.attr("dumps") = takePythonReference(PyCFunction_New(&dumpsMethod, decodeError.ptr()));
    proxy.attr("JSONDecodeError") = decodeError;
    return proxy.release().ptr();
}

pybind11::object wrap_helper_function(pybind11::object function, pybind11::object owner = pybind11::none());

bool is_plain_proxy_value(pybind11::handle value) {
    if (value.is_none() || PyUnicode_Check(value.ptr()) || PyLong_Check(value.ptr()) || PyFloat_Check(value.ptr()) ||
        PyBytes_Check(value.ptr())) {
        return true;
    }
    if (PyTuple_Check(value.ptr())) {
        for (const auto &item : pybind11::reinterpret_borrow<pybind11::tuple>(value)) {
            if (!is_plain_proxy_value(item)) {
                return false;
            }
        }
        return true;
    }
    return false;
}

pybind11::object clone_python_function(pybind11::handle function, pybind11::dict globals) {
    auto defaults = PyFunction_GET_DEFAULTS(function.ptr());
    auto keywordDefaults = PyFunction_GET_KW_DEFAULTS(function.ptr());
    auto annotations = PyFunction_GET_ANNOTATIONS(function.ptr());
    bool carriesObjects = defaults != nullptr && !is_plain_proxy_value(pybind11::handle(defaults));
    for (auto mapping : {keywordDefaults, annotations}) {
        if (mapping != nullptr && PyDict_Check(mapping)) {
            for (const auto &item : pybind11::reinterpret_borrow<pybind11::dict>(mapping)) {
                carriesObjects |= !is_plain_proxy_value(item.second);
            }
        }
    }
    if (PyFunction_GET_CLOSURE(function.ptr()) != nullptr || carriesObjects) {
        return wrap_helper_function(pybind11::reinterpret_borrow<pybind11::object>(function));
    }
    auto qualName = pybind11::reinterpret_borrow<pybind11::object>(function).attr("__qualname__");
    PyObject *cloned = PyFunction_NewWithQualName(PyFunction_GET_CODE(function.ptr()), globals.ptr(), qualName.ptr());
    if (cloned == nullptr) {
        throw pybind11::error_already_set();
    }
    pybind11::object clonedFunction = pybind11::reinterpret_steal<pybind11::object>(cloned);
    auto optionalValue = [](PyObject *value) { return value != nullptr ? value : Py_None; };
    if (PyFunction_SetDefaults(clonedFunction.ptr(), optionalValue(PyFunction_GET_DEFAULTS(function.ptr()))) < 0 ||
        PyFunction_SetKwDefaults(clonedFunction.ptr(), optionalValue(PyFunction_GET_KW_DEFAULTS(function.ptr()))) < 0 ||
        PyFunction_SetClosure(clonedFunction.ptr(), optionalValue(PyFunction_GET_CLOSURE(function.ptr()))) < 0 ||
        PyFunction_SetAnnotations(clonedFunction.ptr(), optionalValue(PyFunction_GET_ANNOTATIONS(function.ptr()))) <
            0) {
        throw pybind11::error_already_set();
    }
    return clonedFunction;
}

pybind11::object clone_python_class(pybind11::handle type, pybind11::dict globals) {
    pybind11::dict classDict;
    auto mapping = pybind11::reinterpret_borrow<pybind11::object>(type).attr("__dict__");
    const pybind11::dict originalDict{pybind11::object(mapping)};
    for (const auto &item : originalDict) {
        const auto attrName = pybind11::str(item.first).cast<std::string>();
        if (attrName == "__dict__" || attrName == "__weakref__") {
            continue;
        }
        if (PyFunction_Check(item.second.ptr())) {
            classDict[item.first] = clone_python_function(item.second, globals);
        } else if (!PyModule_Check(item.second.ptr())) {
            classDict[item.first] = pybind11::reinterpret_borrow<pybind11::object>(item.second);
        }
    }

    pybind11::object name = pybind11::reinterpret_borrow<pybind11::object>(type).attr("__name__");
    pybind11::object bases = pybind11::reinterpret_borrow<pybind11::object>(type).attr("__bases__");
    return takePythonReference(PyObject_CallFunctionObjArgs(reinterpret_cast<PyObject *>(&PyType_Type), name.ptr(),
                                                            bases.ptr(), classDict.ptr(), nullptr));
}

bool is_trusted_helper_type(pybind11::handle value) {
    if (!PyType_Check(value.ptr())) {
        return false;
    }
    const auto module =
        pybind11::str(pybind11::reinterpret_borrow<pybind11::object>(value).attr("__module__")).cast<std::string>();
    return module == "campaign" || module == "narrative" || module == "quest_state";
}

void protect_helper_class(pybind11::handle type);
pybind11::object protect_helper_result(pybind11::object result);

pybind11::object wrap_helper_function(pybind11::object function, pybind11::object owner) {
    const auto moduleName = pybind11::str(function.attr("__module__")).cast<std::string>();
    const auto functionName = pybind11::str(function.attr("__name__")).cast<std::string>();
    const bool craftingCall = moduleName == "game" && functionName == "craftRecipe";
    const bool needsNativeGame = owner.is_none() && (moduleName == "campaign" || craftingCall);
    auto invoke = [function, needsNativeGame, craftingCall](pybind11::args args, pybind11::kwargs kwargs) {
        try {
            if (needsNativeGame) {
                auto gameArg = args.size() ? pybind11::reinterpret_borrow<pybind11::object>(args[0])
                                           : pybind11::reinterpret_borrow<pybind11::object>(
                                                 kwargs[craftingCall ? "game_instance" : "game"]);
                auto gameType = initialized_proxy_module("_game").attr("CGame");
                if (reinterpret_cast<PyObject *>(Py_TYPE(gameArg.ptr())) != gameType.ptr()) {
                    throw pybind11::type_error("Resource helpers require the native game instance");
                }
            }
            auto result =
                pybind11::reinterpret_steal<pybind11::object>(PyObject_Call(function.ptr(), args.ptr(), kwargs.ptr()));
            if (!result) {
                throw pybind11::error_already_set();
            }
            // Helpers such as install_on also install callbacks on a caller's class.
            for (const auto &arg : args) {
                if (PyType_Check(arg.ptr())) {
                    protect_helper_class(arg);
                }
            }
            for (const auto &item : kwargs) {
                if (PyType_Check(item.second.ptr())) {
                    protect_helper_class(item.second);
                }
            }
            return protect_helper_result(std::move(result));
        } catch (pybind11::error_already_set &error) {
            clear_proxy_exception_frames(error.value());
            PyErr_SetObject(error.type().ptr(), error.value().ptr());
            throw pybind11::error_already_set();
        }
    };
    return owner.is_none() ? pybind11::cpp_function(invoke)
                           : pybind11::cpp_function(invoke, pybind11::is_method(owner));
}

bool has_trusted_function_builtins(pybind11::handle function) {
    if (!PyFunction_Check(function.ptr())) {
        return false;
    }
    auto builtins = pybind11::reinterpret_borrow<pybind11::object>(function).attr("__builtins__");
    return PyDict_Check(builtins.ptr()) && PyDict_GetItemString(builtins.ptr(), "open") != nullptr;
}

void protect_helper_class(pybind11::handle type) {
    auto klass = pybind11::reinterpret_borrow<pybind11::object>(type);
    auto mapping = klass.attr("__dict__");
    const pybind11::dict attributes{pybind11::object(mapping)};
    for (const auto &item : attributes) {
        const auto name = pybind11::str(item.first).cast<std::string>();
        if (name == "__dataclass_fields__" || name == "__dataclass_params__" || name == "__wrapped__") {
            pybind11::delattr(klass, name.c_str());
        } else if (has_trusted_function_builtins(item.second)) {
            klass.attr(name.c_str()) =
                wrap_helper_function(pybind11::reinterpret_borrow<pybind11::object>(item.second), klass);
        } else if (pybind11::isinstance(item.second,
                                        pybind11::handle(reinterpret_cast<PyObject *>(&PyStaticMethod_Type))) ||
                   pybind11::isinstance(item.second,
                                        pybind11::handle(reinterpret_cast<PyObject *>(&PyClassMethod_Type)))) {
            auto descriptor = pybind11::reinterpret_borrow<pybind11::object>(item.second);
            auto function = descriptor.attr("__func__");
            if (has_trusted_function_builtins(function)) {
                auto descriptorType = pybind11::handle(reinterpret_cast<PyObject *>(Py_TYPE(item.second.ptr())));
                klass.attr(name.c_str()) =
                    pybind11::reinterpret_borrow<pybind11::object>(descriptorType)(wrap_helper_function(function));
            }
        } else if (pybind11::isinstance(item.second,
                                        pybind11::handle(reinterpret_cast<PyObject *>(&PyProperty_Type)))) {
            auto property = pybind11::reinterpret_borrow<pybind11::object>(item.second);
            auto protectAccessor = [](pybind11::object accessor) {
                return has_trusted_function_builtins(accessor) ? wrap_helper_function(accessor) : accessor;
            };
            klass.attr(name.c_str()) = pybind11::reinterpret_borrow<pybind11::object>(reinterpret_cast<PyObject *>(
                &PyProperty_Type))(protectAccessor(property.attr("fget")), protectAccessor(property.attr("fset")),
                                   protectAccessor(property.attr("fdel")), property.attr("__doc__"));
        }
    }
}

pybind11::object protect_helper_result(pybind11::object result) {
    if (PyGen_Check(result.ptr())) {
        // Preserve yield-from without exposing the trusted generator's frame and globals.
        pybind11::dict globals;
        globals["__name__"] = "game";
        globals["__builtins__"] = build_restricted_plugin_builtins();
        pybind11::exec(R"(class ResourceFlow:
    __slots__ = ("_send", "_throw", "_close")

    def __init__(self, send, throw, close):
        self._send, self._throw, self._close = send, throw, close

    def __iter__(self):
        return self

    def __next__(self):
        return self._send(None)

    def send(self, answer):
        return self._send(answer)

    def throw(self, *args):
        return self._throw(*args)

    def close(self):
        return self._close()
)",
                       globals);
        return globals["ResourceFlow"](wrap_helper_function(result.attr("send")),
                                       wrap_helper_function(result.attr("throw")),
                                       wrap_helper_function(result.attr("close")));
    }
    if (PyFunction_Check(result.ptr()) || PyMethod_Check(result.ptr())) {
        return wrap_helper_function(std::move(result));
    }
    if (PyType_Check(result.ptr())) {
        protect_helper_class(result);
    } else if (is_trusted_helper_type(pybind11::handle(reinterpret_cast<PyObject *>(Py_TYPE(result.ptr()))))) {
        protect_helper_class(pybind11::handle(reinterpret_cast<PyObject *>(Py_TYPE(result.ptr()))));
    }
    return result;
}

bool should_clone_game_type(pybind11::handle value) {
    if (!PyType_Check(value.ptr())) {
        return false;
    }
    const auto module = optionalPythonAttribute(value, "__module__");
    return module && pybind11::str(module).cast<std::string>() == "game";
}

bool is_unsafe_proxy_value(const std::string &moduleName, const pybind11::handle &value) {
    if (PyModule_Check(value.ptr())) {
        return true;
    }
    if (moduleName == "json") {
        return true;
    }
    return false;
}

PyObject *build_safe_proxy_module(const std::string &name) {
    if (name == "json") {
        return build_safe_json_proxy_module();
    }

    auto realModule = initialized_proxy_module(name.c_str());
    pybind11::module_ proxy = takePythonReference<pybind11::module_>(PyModule_New(name.c_str()));
    pybind11::dict realDict = realModule.attr("__dict__");

    if (name == "game") {
        // These classes are also returned or stored by the public quest helpers.
        auto questModule = initialized_proxy_module("quest_state");
        pybind11::dict questDict = questModule.attr("__dict__");
        for (const auto &item : questDict) {
            if (is_trusted_helper_type(item.second)) {
                protect_helper_class(item.second);
            }
        }
    }

    const std::set<std::string> campaignExports = {"state",
                                                   "active",
                                                   "complete_scenario",
                                                   "retryPending",
                                                   "hasPendingTransition",
                                                   "prepareCompletion",
                                                   "complete_scenarioFlow",
                                                   "retryPendingFlow"};
    auto allowedAttribute = [&](const std::string &attrName) {
        return is_safe_proxy_attr(attrName) &&
               (name == "game" || (name == "campaign" && campaignExports.contains(attrName)) ||
                (name == "narrative" && !attrName.starts_with("_")));
    };

    for (const auto &item : realDict) {
        const auto attrName = pybind11::str(item.first).cast<std::string>();
        if (allowedAttribute(attrName) && !is_unsafe_proxy_value(name, item.second) &&
            !PyFunction_Check(item.second.ptr()) && !should_clone_game_type(item.second)) {
            if (is_trusted_helper_type(item.second)) {
                protect_helper_class(item.second);
            }
            proxy.attr(attrName.c_str()) = pybind11::reinterpret_borrow<pybind11::object>(item.second);
        } else if (name == "game" && PyModule_Check(item.second.ptr()) &&
                   (attrName == "json" || attrName == "campaign" || attrName == "narrative")) {
            auto moduleProxy = build_safe_proxy_module(attrName);
            if (moduleProxy == nullptr) {
                throw pybind11::error_already_set();
            }
            proxy.attr(attrName.c_str()) = pybind11::reinterpret_steal<pybind11::object>(moduleProxy);
        }
    }
    proxy.attr("__name__") = name;
    proxy.attr("__package__") = pybind11::none();
    proxy.attr("__builtins__") = build_restricted_plugin_builtins();
    pybind11::dict proxyDict = proxy.attr("__dict__");
    for (const auto &item : realDict) {
        const auto attrName = pybind11::str(item.first).cast<std::string>();
        if (!allowedAttribute(attrName)) {
            continue;
        }
        if (PyFunction_Check(item.second.ptr())) {
            auto function = pybind11::reinterpret_borrow<pybind11::object>(item.second);
            const auto functionModule = pybind11::str(function.attr("__module__")).cast<std::string>();
            // Module-owned helpers keep their imports and closures behind a native
            // callable. Local game helpers use restricted globals, including
            // callbacks they create.
            const bool needsTrustedImports = attrName == "craftRecipe" || attrName == "choose_character" ||
                                             attrName == "choose_campaign" || attrName == "new";
            proxy.attr(attrName.c_str()) = functionModule == "game" && !needsTrustedImports
                                               ? clone_python_function(item.second, proxyDict)
                                               : wrap_helper_function(std::move(function));
        } else if (should_clone_game_type(item.second)) {
            proxy.attr(attrName.c_str()) = clone_python_class(item.second, proxyDict);
        }
    }
    return proxy.release().ptr();
}

PyObject *restricted_plugin_import(PyObject *, PyObject *args, PyObject *kwargs) {
    const char *name = nullptr;
    PyObject *globals = nullptr;
    PyObject *locals = nullptr;
    PyObject *fromlist = nullptr;
    int level = 0;
    static const char *keywords[] = {"name", "globals", "locals", "fromlist", "level", nullptr};

    if (!PyArg_ParseTupleAndKeywords(args, kwargs, "s|OOOi:__import__", const_cast<char **>(keywords), &name, &globals,
                                     &locals, &fromlist, &level)) {
        return nullptr;
    }

    if (level != 0) {
        PyErr_SetString(PyExc_ImportError, "Python resource plugins may not use relative imports");
        return nullptr;
    }

    if (std::string(name) == "game" || std::string(name) == "json") {
        try {
            return build_safe_proxy_module(name);
        } catch (pybind11::error_already_set &error) {
            clear_proxy_exception_frames(error.value());
            PyErr_SetObject(error.type().ptr(), error.value().ptr());
        } catch (const std::exception &error) {
            PyErr_SetString(PyExc_RuntimeError, error.what());
        }
        return nullptr;
    }

    PyErr_SetString(PyExc_ImportError, "Python resource plugins may only import the game and json modules");
    return nullptr;
}

pybind11::dict build_restricted_plugin_builtins() {
    pybind11::dict safeBuiltins;
    PyObject *builtins = PyEval_GetBuiltins();
    if (builtins == nullptr || !PyDict_Check(builtins)) {
        vstd::logger::warning("Failed to read Python builtins for resource plugin sandbox");
        return safeBuiltins;
    }

    const std::vector<std::string> allowedNames = {
        "__build_class__", "abs",          "all",     "any",          "bool",
        "callable",        "classmethod",  "dict",    "enumerate",    "Exception",
        "float",           "frozenset",    "getattr", "hasattr",      "int",
        "isinstance",      "len",          "list",    "max",          "min",
        "print",           "property",     "range",   "RuntimeError", "set",
        "setattr",         "staticmethod", "sorted",  "str",          "sum",
        "super",           "tuple",        "type",    "TypeError",    "ValueError"};

    for (const auto &name : allowedNames) {
        PyObject *value = PyDict_GetItemString(builtins, name.c_str());
        if (value != nullptr) {
            safeBuiltins[pybind11::str(name)] = pybind11::reinterpret_borrow<pybind11::object>(value);
        }
    }
    static PyMethodDef importMethod = {"__import__", reinterpret_cast<PyCFunction>(restricted_plugin_import),
                                       METH_VARARGS | METH_KEYWORDS,
                                       "Import allow-listed modules for Python resource plugins."};
    safeBuiltins["__import__"] = takePythonReference(PyCFunction_New(&importMethod, nullptr));
    return safeBuiltins;
}

bool read_bool_property(const json &properties, const std::string &key) {
    if (!properties.count(key)) {
        return false;
    }
    const auto &value = properties[key];
    if (value.is_boolean()) {
        return value.get<bool>();
    }
    if (value.is_number_integer()) {
        return value.get<int>() != 0;
    }
    if (value.is_string()) {
        const auto text = value.get<std::string>();
        return text == "true" || text == "1";
    }
    return false;
}

bool readNativeEncounterSavePolicy(const json &properties) {
    if (!properties.contains("guardNativeEncounterSaves")) {
        return false;
    }
    const auto &policy = properties.at("guardNativeEncounterSaves");
    if (!policy.is_boolean()) {
        throw std::runtime_error("Authored map property guardNativeEncounterSaves must be a boolean");
    }
    return policy.get<bool>();
}

std::string readVerifiedLoadResumeReceiver(const json &properties) {
    if (!properties.contains("verifiedLoadResumeReceiver")) {
        return {};
    }
    const auto &value = properties.at("verifiedLoadResumeReceiver");
    if (!value.is_string()) {
        throw std::runtime_error("Authored map property verifiedLoadResumeReceiver must be a string");
    }
    const auto name = value.get<std::string>();
    if (name.size() > 256 || std::any_of(name.begin(), name.end(),
                                         [](unsigned char character) { return character < 32 || character == 127; })) {
        throw std::runtime_error("Authored map property verifiedLoadResumeReceiver contains an invalid receiver name");
    }
    return name;
}

std::string authoredVerifiedLoadResumeReceiver(const std::shared_ptr<CGame> &game, const std::shared_ptr<CMap> &map) {
    const auto authored = game->getConfigurationProvider()->getConfiguration(getMapPath(map->getMapName()));
    if (!authored) {
        return {};
    }
    const json emptyObject = json::object();
    const auto &properties = authored->contains("properties") && authored->at("properties").is_object()
                                 ? authored->at("properties")
                                 : emptyObject;
    return readVerifiedLoadResumeReceiver(properties);
}

bool verifiedLoadResumeBindingIsCurrent(const std::shared_ptr<CGame> &game,
                                        const std::shared_ptr<CGameContext> &context, const std::shared_ptr<CMap> &map,
                                        const std::shared_ptr<CMapObject> &receiver, const std::string &receiverName,
                                        CGameContext::TransitionGeneration generation) {
    const auto ownsBinding = [&] {
        return game && context && map && receiver && game->getContext() == context &&
               context->isTransitionGenerationCurrent(generation) && game->getMap() == map && map->getGame() == game &&
               receiver->getGame() == game && receiver->getMap() == map;
    };
    if (!ownsBinding()) {
        return false;
    }
    const auto configured = map->getStringProperty("verifiedLoadResumeReceiver");
    return ownsBinding() && configured == receiverName && map->getObjectByName(receiverName) == receiver;
}

vstd::task<void> resumeVerifiedLoadFlowAsync(std::weak_ptr<CGame> weakGame, std::weak_ptr<CGameContext> weakContext,
                                             std::weak_ptr<CMap> weakMap, std::weak_ptr<CMapObject> weakReceiver,
                                             std::string receiverName, CGameContext::TransitionGeneration generation) {
    co_await vstd::post(vstd::event_loop<>::instance());
    try {
        auto game = weakGame.lock();
        auto context = weakContext.lock();
        auto map = weakMap.lock();
        auto receiver = weakReceiver.lock();
        if (!verifiedLoadResumeBindingIsCurrent(game, context, map, receiver, receiverName, generation)) {
            co_return;
        }
        auto handler = context->getGuiHandler();
        auto flow = CScriptHandler::createObjectFlow(receiver, "resumeAfterVerifiedLoadFlow", {}, weakGame);
        if (!flow || !verifiedLoadResumeBindingIsCurrent(game, context, map, receiver, receiverName, generation)) {
            co_return;
        }
        game.reset();
        context.reset();
        map.reset();
        receiver.reset();
        co_await handler->runScriptFlowAsync(std::move(flow));
    } catch (const vstd::task_cancelled &) {
        co_return;
    } catch (const std::exception &error) {
        vstd::logger::warning("Verified save resume flow was not completed:", error.what());
    }
}

void queueVerifiedLoadResume(const std::shared_ptr<CGame> &game, const std::shared_ptr<CGameContext> &context,
                             const std::shared_ptr<CMap> &map, const std::shared_ptr<CMapObject> &receiver,
                             const std::string &receiverName, CGameContext::TransitionGeneration generation) {
    try {
        if (receiverName.empty()) {
            return;
        }
        if (!verifiedLoadResumeBindingIsCurrent(game, context, map, receiver, receiverName, generation)) {
            vstd::logger::warning("Verified save resume receiver is unavailable or superseded:", receiverName);
            return;
        }
        context->spawnTask(resumeVerifiedLoadFlowAsync(game, context, map, receiver, receiverName, generation));
    } catch (const vstd::task_cancelled &) {
    } catch (const std::exception &error) {
        vstd::logger::warning("Verified save resume flow was not queued:", error.what());
    }
}

std::optional<int> parse_int_text(const std::string &text) {
    if (text.empty()) {
        return std::nullopt;
    }
    try {
        size_t parsed = 0;
        int value = std::stoi(text, &parsed);
        if (parsed == text.size()) {
            return value;
        }
    } catch (...) {
    }
    return std::nullopt;
}

int read_int_value(const json &value, int fallback, const std::string &context) {
    if (value.is_number_integer()) {
        return value.get<int>();
    }
    if (value.is_string()) {
        if (auto parsed = parse_int_text(value.get<std::string>())) {
            return *parsed;
        }
    }
    vstd::logger::warning("Invalid integer value for", context, "- using", fallback);
    return fallback;
}

int read_int_property(const json &properties, const std::string &key, int fallback) {
    if (!properties.is_object() || !properties.contains(key)) {
        return fallback;
    }
    return read_int_value(properties[key], fallback, key);
}

std::string read_string_property(const json &properties, const std::string &key, const std::string &fallback = {}) {
    if (!properties.is_object() || !properties.contains(key)) {
        return fallback;
    }
    const auto &value = properties[key];
    return value.is_string() ? value.get<std::string>() : fallback;
}

int read_object_int(const json &object, const std::string &key, int fallback, const std::string &context) {
    if (!object.is_object() || !object.contains(key)) {
        return fallback;
    }
    return read_int_value(object[key], fallback, context);
}

std::string read_object_string(const json &object, const std::string &key, const std::string &fallback = {}) {
    if (!object.is_object() || !object.contains(key) || !object[key].is_string()) {
        return fallback;
    }
    return object[key].get<std::string>();
}

std::string readStaticTerrainData(const json &properties) {
    if (!properties.contains("staticTerrainData"))
        return {};
    if (!properties["staticTerrainData"].is_string())
        throw std::invalid_argument("Authored static terrain must be a descriptor string");
    return properties["staticTerrainData"].get<std::string>();
}

void apply_tile_layer_metadata(const std::shared_ptr<CMap> &map, const json &layer) {
    if (!layer.contains("properties") || !layer["properties"].is_object()) {
        vstd::logger::warning("Ignoring tile layer without object properties");
        return;
    }
    const json &layerProperties = layer["properties"];
    int level = read_int_property(layerProperties, "level", 0);

    auto default_tiles = map->getDefaultTiles();
    auto out_of_bounds_tiles = map->getOutOfBoundsTiles();
    auto x_bounds = map->getXBounds();
    auto y_bounds = map->getYBounds();
    auto wrap_x = map->getWrapX();
    auto wrap_y = map->getWrapY();

    default_tiles[level] = read_string_property(layerProperties, "default", "GrassTile");
    if (layerProperties.count("outOfBounds")) {
        out_of_bounds_tiles[level] = read_string_property(layerProperties, "outOfBounds", "MountainTile");
    }
    // Map xBound/yBound metadata is attacker-authorable; clamp the per-axis extent so downstream
    // consumers (notably minimap rendering) cannot be driven to iterate/allocate over enormous or
    // overflow-prone level dimensions. The cap mirrors the per-layer MAX_TMX_LAYER_CELLS guard.
    constexpr int MAX_LEVEL_BOUND = MAX_TMX_LAYER_CELLS - 1;
    x_bounds[level] = std::clamp(read_int_property(layerProperties, "xBound", 0), 0, MAX_LEVEL_BOUND);
    y_bounds[level] = std::clamp(read_int_property(layerProperties, "yBound", 0), 0, MAX_LEVEL_BOUND);
    wrap_x[level] = read_bool_property(layerProperties, "wrapX") ? 1 : 0;
    wrap_y[level] = read_bool_property(layerProperties, "wrapY") ? 1 : 0;

    map->setDefaultTiles(default_tiles);
    map->setOutOfBoundsTiles(out_of_bounds_tiles);
    map->setXBounds(x_bounds);
    map->setYBounds(y_bounds);
    map->setWrapX(wrap_x);
    map->setWrapY(wrap_y);
}

std::vector<std::string> build_tile_types(const json &tileset) {
    std::size_t maxTileId = 0;
    for (const auto &[tileId, tileConfig] : tileset.items()) {
        (void)tileConfig;
        const auto parsedTileId = parse_int_text(tileId);
        if (parsedTileId && *parsedTileId > 0 && static_cast<std::size_t>(*parsedTileId) <= MAX_TILESET_ID) {
            maxTileId = std::max(maxTileId, static_cast<std::size_t>(*parsedTileId));
        } else if (parsedTileId && static_cast<std::size_t>(*parsedTileId) > MAX_TILESET_ID) {
            vstd::logger::warning("Skipping sparse tile id above limit:", tileId);
        }
    }

    std::vector<std::string> tileTypes(maxTileId + 1);
    for (const auto &[tileId, tileConfig] : tileset.items()) {
        const auto parsedTileId = parse_int_text(tileId);
        if (!parsedTileId || *parsedTileId < 0 || static_cast<std::size_t>(*parsedTileId) >= tileTypes.size()) {
            continue;
        }
        if (tileConfig.is_object() && tileConfig.contains("type") && tileConfig["type"].is_string()) {
            tileTypes[*parsedTileId] = tileConfig["type"].get<std::string>();
        }
    }
    return tileTypes;
}

class LoadStageDiagnostics {
  public:
    enum class Candidate { None, Primary, Backup };
    enum class Outcome { Pending, Failure, Success, Superseded, Rejected };

    LoadStageDiagnostics() noexcept {
        const char *flag = std::getenv("GAME_LOAD_STAGE_DIAGNOSTICS");
        enabled = flag && flag[0] == '1' && flag[1] == '\0';
        if (enabled)
            started = std::chrono::steady_clock::now();
    }

    ~LoadStageDiagnostics() noexcept {
        if (outcome == Outcome::Pending)
            outcome = Outcome::Failure;
        emit("terminal", outcome == Outcome::Success);
    }

    void select(Candidate value) noexcept { candidate = value; }
    void finish(Outcome value) noexcept { outcome = value; }

    void mark(const char *stage, bool success = true) noexcept {
        if (records < MAX_RECORDS - 1)
            emit(stage, success);
    }

  private:
    static constexpr std::size_t MAX_RECORDS = 48;
    bool enabled = false;
    Candidate candidate = Candidate::None;
    Outcome outcome = Outcome::Pending;
    std::size_t records = 0;
    std::chrono::steady_clock::time_point started{};

    void emit(const char *stage, bool success) noexcept {
        if (!enabled || records >= MAX_RECORDS)
            return;
        const char *candidateLabel = candidate == Candidate::Primary  ? "primary"
                                     : candidate == Candidate::Backup ? "backup"
                                                                      : "none";
        const char *outcomeLabel = outcome == Outcome::Pending      ? "pending"
                                   : outcome == Outcome::Success    ? "success"
                                   : outcome == Outcome::Superseded ? "superseded"
                                   : outcome == Outcome::Rejected   ? "rejected"
                                                                    : "failure";
        const auto elapsed =
            std::chrono::duration_cast<std::chrono::microseconds>(std::chrono::steady_clock::now() - started).count();
        std::fprintf(stderr,
                     "{\"diagnostic\":\"load-stage\",\"candidate\":\"%s\",\"stage\":\"%s\","
                     "\"elapsedMicroseconds\":%lld,\"sequence\":%zu,\"success\":%s,\"outcome\":\"%s\"}\n",
                     candidateLabel, stage, static_cast<long long>(elapsed), ++records, success ? "true" : "false",
                     outcomeLabel);
        std::fflush(stderr);
    }
};

class SaveStageDiagnostics {
  public:
    SaveStageDiagnostics() noexcept {
        const char *flag = std::getenv("GAME_SAVE_STAGE_DIAGNOSTICS");
        enabled = flag && flag[0] == '1' && flag[1] == '\0';
        if (enabled)
            started = std::chrono::steady_clock::now();
    }

    void mark(const char *stage, std::size_t bytes = 0, bool success = true) const noexcept {
        if (!enabled)
            return;
        const auto elapsed =
            std::chrono::duration_cast<std::chrono::microseconds>(std::chrono::steady_clock::now() - started).count();
        std::fprintf(stderr,
                     "{\"diagnostic\":\"save-stage\",\"stage\":\"%s\",\"elapsedMicroseconds\":%lld,"
                     "\"objects\":%zu,\"tiles\":%zu,\"bytes\":%zu,\"success\":%s}\n",
                     stage, static_cast<long long>(elapsed), objects, tiles, bytes, success ? "true" : "false");
        std::fflush(stderr);
    }

    void graphFinished(const json &snapshot) noexcept {
        if (!enabled)
            return;
        try {
            if (snapshot.is_object() && snapshot.contains("properties")) {
                const auto &properties = snapshot.at("properties");
                if (properties.is_object()) {
                    objects = properties.contains("objects") && properties.at("objects").is_array()
                                  ? properties.at("objects").size()
                                  : 0;
                    tiles = properties.contains("tiles") && properties.at("tiles").is_array()
                                ? properties.at("tiles").size()
                                : 0;
                }
            }
        } catch (...) {
            objects = tiles = 0;
        }
        mark("graph.end");
    }

  private:
    bool enabled = false;
    std::chrono::steady_clock::time_point started{};
    std::size_t objects = 0;
    std::size_t tiles = 0;
};

std::expected<std::shared_ptr<json>, std::string> build_save_envelope(const std::shared_ptr<CMap> &map,
                                                                      SaveStageDiagnostics &diagnostics) {
    if (!map) {
        return std::unexpected("map is null");
    }

    diagnostics.mark("journal.begin");
    if (auto player = map->getPlayer()) {
        player->captureQuestJournal();
    }
    diagnostics.mark("journal.end");
    diagnostics.mark("graph.begin");
    auto snapshot = [&] {
        CSerializationProgress progress("write");
        auto result = CSerialization::serializeExpected(map, map->getMapName());
        if (result)
            progress.finished();
        return result;
    }();
    if (!snapshot) {
        diagnostics.mark("graph.error", 0, false);
        return std::unexpected(snapshot.error().message);
    }
    diagnostics.graphFinished(*snapshot);
    diagnostics.mark("envelope.begin");
    auto envelope = CSaveFormat::buildEnvelope(std::make_shared<json>(std::move(*snapshot)), map->getMapName());
    diagnostics.mark("envelope.end", 0, envelope.has_value());
    return envelope;
}
void apply_authored_map_metadata(const std::shared_ptr<CGame> &game, const std::shared_ptr<CMap> &map,
                                 const std::string &mapName) {
    if (!game || !map) {
        return;
    }
    bool nativeEncounterPolicy = false;
    std::string verifiedLoadReceiver;
    if (auto mapc = game->getConfigurationProvider()->getConfiguration(getMapPath(mapName))) {
        map->setDefaultTiles({});
        map->setOutOfBoundsTiles({});
        map->setXBounds({});
        map->setYBounds({});
        map->setWrapX({});
        map->setWrapY({});
        const json emptyObject = json::object();
        const json emptyArray = json::array();
        const json &mapProperties =
            mapc->contains("properties") && (*mapc)["properties"].is_object() ? (*mapc)["properties"] : emptyObject;
        nativeEncounterPolicy = readNativeEncounterSavePolicy(mapProperties);
        verifiedLoadReceiver = readVerifiedLoadResumeReceiver(mapProperties);
        map->setEntryX(read_int_property(mapProperties, "x", 0));
        map->setEntryY(read_int_property(mapProperties, "y", 0));
        map->setEntryZ(read_int_property(mapProperties, "z", 0));
        const json &layers = mapc->contains("layers") && (*mapc)["layers"].is_array() ? (*mapc)["layers"] : emptyArray;
        for (const auto &layer : layers) {
            if (layer.is_object() && layer.contains("type") && layer["type"].is_string() &&
                vstd::string_equals(layer["type"].get<std::string>(), "tilelayer")) {
                apply_tile_layer_metadata(map, layer);
            }
        }
    }
    const auto authored = game->getConfigurationProvider()->getConfiguration(getMapPath(mapName));
    const json emptyProperties = json::object();
    const auto &properties = authored && authored->contains("properties") && (*authored)["properties"].is_object()
                                 ? (*authored)["properties"]
                                 : emptyProperties;
    const auto terrain = readStaticTerrainData(properties);
    if (map->getStaticTerrainData() != terrain)
        throw std::invalid_argument("Saved static terrain differs from its authored descriptor");
    map->setStaticTerrainData(terrain);
    map->validateStaticTerrainBounds();
    map->setTerrainRotationVariation(read_bool_property(properties, "terrainRotationVariation"));
    map->setBoolProperty("guardNativeEncounterSaves", nativeEncounterPolicy);
    map->setStringProperty("verifiedLoadResumeReceiver", verifiedLoadReceiver);
}

class CScopedObjectConfig {
  public:
    CScopedObjectConfig(std::shared_ptr<CObjectHandler> handler, std::string name, std::shared_ptr<const json> value)
        : handler(std::move(handler)), name(std::move(name)) {
        if (this->handler) {
            previous = this->handler->getConfig(this->name);
            this->handler->registerConfig(this->name, std::move(value));
            installed = this->handler->getConfig(this->name);
        }
    }

    ~CScopedObjectConfig() {
        if (!handler || handler->getConfig(name) != installed) {
            return;
        }
        if (previous) {
            handler->registerConfig(name, previous);
        } else {
            handler->unregisterConfig(name);
        }
    }

    CScopedObjectConfig(const CScopedObjectConfig &) = delete;
    CScopedObjectConfig &operator=(const CScopedObjectConfig &) = delete;

  private:
    std::shared_ptr<CObjectHandler> handler;
    std::string name;
    std::shared_ptr<const json> previous;
    std::shared_ptr<const json> installed;
};

bool rehydrate_loaded_map(const std::shared_ptr<CGame> &game, const std::shared_ptr<CMap> &map,
                          const std::string &mapName, std::string &error) {
    if (!game || !map) {
        error = "deserialized map is null";
        return false;
    }
    if (map->getMapName() != mapName) {
        error = "deserialized mapName does not match save envelope";
        return false;
    }

    apply_authored_map_metadata(game, map, mapName);

    if (!map->restorePlayerAfterLoad(error))
        return false;
    map->restorePublishedWaypoints();
    return true;
}

std::expected<std::shared_ptr<CMap>, std::string>
restore_save_document(const std::shared_ptr<CGame> &game, const CSaveFormat::DecodedDocument &saveDocument,
                      const std::string &slotName, bool &superseded, LoadStageDiagnostics *diagnostics) {
    if (!game) {
        return std::unexpected("cannot restore save without a game");
    }

    const auto context = game->getContext();
    const auto generation = context->captureTransitionGeneration();
    const auto previousMap = game->getMap();
    const auto handler = game->getObjectHandler();
    const auto ownsScene = [&] {
        return context->isTransitionGenerationCurrent(generation) && game->getMap() == previousMap;
    };
    CObjectHandler::RegistrationTransaction registrations(handler, ownsScene);
    const auto isCurrent = [&] {
        const bool current = registrations.isCurrent() && context->isTransitionGenerationCurrent(generation);
        superseded = superseded || !current;
        return current;
    };
    const auto canRestore = [&] { return isCurrent() && ownsScene(); };
    ScopedResourceScope resourceScope(game->getResourcesProvider(), canRestore);
    std::shared_ptr<CMapResourceScope> savedResources;

    try {
        if (!isCurrent())
            return std::unexpected("saved map load was superseded");
        if (diagnostics)
            diagnostics->mark("resources.begin");
        {
            CScopedGameMap scopedMap(game, nullptr, isCurrent);
            const auto resourcesCurrent = [&] {
                const bool current = isCurrent() && !game->getMap();
                superseded = superseded || !current;
                return current;
            };
            if (!load_map_resources(game, saveDocument.mapName, resourcesCurrent))
                return std::unexpected("saved map resource load was superseded");
            for (const auto &requiredMap :
                 get_saved_map_dependencies(game, *saveDocument.snapshot, saveDocument.mapName)) {
                if (requiredMap != saveDocument.mapName && !load_map_resources(game, requiredMap, resourcesCurrent))
                    return std::unexpected("saved map dependency load was superseded");
            }
            if (!isCurrent() || game->getMap()) {
                superseded = true;
                return std::unexpected("saved map resource load changed the active scene");
            }
            // Dependency resources must not leave another map's asset scope selected.
            savedResources = activateMapScope(game, saveDocument.mapName);
        }
        if (diagnostics)
            diagnostics->mark("resources.end");
        if (!isCurrent() || !ownsScene()) {
            superseded = true;
            return std::unexpected("saved map load changed the active scene");
        }
        std::shared_ptr<CMap> map;
        if (diagnostics)
            diagnostics->mark("snapshot.construct.begin");
        {
            const auto saveConfigKey = CSaveFormat::savedMapConfigKey(slotName);
            CScopedObjectConfig scopedSaveConfig(handler, saveConfigKey, saveDocument.snapshot);
            CSerialization::StrictScope strict(saveConfigKey);
            CSerializationProgress progress("read");
            map = handler->createObject<CMap>(game, saveConfigKey, strict);
            progress.finished();
        }
        if (diagnostics)
            diagnostics->mark("snapshot.construct.end");
        if (!isCurrent() || !ownsScene()) {
            superseded = true;
            return std::unexpected("saved map construction was superseded");
        }
        std::string rehydrateError;
        if (diagnostics)
            diagnostics->mark("rehydrate.begin");
        if (!rehydrate_loaded_map(game, map, saveDocument.mapName, rehydrateError)) {
            if (diagnostics)
                diagnostics->mark("rehydrate.end", false);
            return std::unexpected(rehydrateError);
        }
        if (diagnostics)
            diagnostics->mark("rehydrate.end");
        if (!isCurrent() || !ownsScene()) {
            superseded = true;
            return std::unexpected("saved map rehydration was superseded");
        }
        if (diagnostics)
            diagnostics->mark("registrations.commit.begin");
        if (!registrations.commit() || !isCurrent() || !ownsScene()) {
            if (diagnostics)
                diagnostics->mark("registrations.commit.end", false);
            superseded = true;
            return std::unexpected("saved map registration commit was superseded");
        }
        if (diagnostics)
            diagnostics->mark("registrations.commit.end");
        map->retainResourceScope(std::move(savedResources));
        resourceScope.commit();
        return map;
    } catch (const std::exception &exception) {
        superseded = superseded || !isCurrent() || !ownsScene();
        return std::unexpected(std::string("failed to deserialize saved map: ") + exception.what());
    }
}

std::expected<std::shared_ptr<CMap>, std::string> load_save_candidate(const std::shared_ptr<CGame> &game,
                                                                      const std::string &slotName,
                                                                      const std::string &path, bool &superseded,
                                                                      LoadStageDiagnostics *diagnostics) {
    if (diagnostics)
        diagnostics->mark("readParse.begin");
    auto raw = game->getResourcesProvider()->loadJson(path);
    if (diagnostics)
        diagnostics->mark("readParse.end", static_cast<bool>(raw));
    if (!raw) {
        return std::unexpected("save file could not be read or parsed");
    }
    if (diagnostics)
        diagnostics->mark("decode.begin");
    auto decoded = CSaveFormat::decodeDocument(raw);
    if (diagnostics)
        diagnostics->mark("decode.end", decoded.has_value());
    if (!decoded) {
        return std::unexpected(decoded.error());
    }
    if (decoded->encoding == CSaveFormat::Encoding::Legacy) {
        vstd::logger::info("Migrating legacy save in memory:", slotName, path);
    }
    auto result = restore_save_document(game, *decoded, slotName, superseded, diagnostics);
    if (diagnostics && superseded)
        diagnostics->finish(LoadStageDiagnostics::Outcome::Superseded);
    return result;
}

std::optional<SaveLoadResult> try_load_saved_map(const std::shared_ptr<CGame> &game, const std::string &name,
                                                 LoadStageDiagnostics *diagnostics = nullptr) {
    if (!CSaveFormat::isValidSlotName(name)) {
        vstd::logger::warning("Rejected invalid save slot name during load:", name);
        return std::nullopt;
    }

    const auto context = game->getContext();
    const auto generation = context->captureTransitionGeneration();
    const auto previousMap = game->getMap();
    const auto ownsScene = [&] {
        return context->isTransitionGenerationCurrent(generation) && game->getMap() == previousMap;
    };
    if (!ownsScene()) {
        if (diagnostics)
            diagnostics->finish(LoadStageDiagnostics::Outcome::Superseded);
        return std::nullopt;
    }

    const auto primaryPath = CSaveFormat::primaryPath(name);
    bool superseded = false;
    if (diagnostics)
        diagnostics->select(LoadStageDiagnostics::Candidate::Primary);
    auto primary = load_save_candidate(game, name, primaryPath, superseded, diagnostics);
    if (!ownsScene()) {
        if (diagnostics)
            diagnostics->finish(LoadStageDiagnostics::Outcome::Superseded);
        return std::nullopt;
    }
    if (primary) {
        return SaveLoadResult{*primary, primaryPath, false};
    }

    vstd::logger::warning("Rejected primary save:", primaryPath, "reason:", primary.error());
    if (superseded)
        return std::nullopt;

    const auto backupPath = CSaveFormat::backupPath(name);
    if (diagnostics)
        diagnostics->select(LoadStageDiagnostics::Candidate::Backup);
    auto backup = load_save_candidate(game, name, backupPath, superseded, diagnostics);
    if (!ownsScene()) {
        if (diagnostics)
            diagnostics->finish(LoadStageDiagnostics::Outcome::Superseded);
        return std::nullopt;
    }
    if (backup) {
        vstd::logger::warning("Recovered save slot from backup:", name, backupPath);
        return SaveLoadResult{*backup, backupPath, true};
    }

    vstd::logger::warning("Rejected backup save:", backupPath, "reason:", backup.error());
    return std::nullopt;
}

void repair_recovered_backup(const std::shared_ptr<CGame> &game, const SaveLoadResult &loaded,
                             const std::string &slotName) {
    if (!loaded.recoveredFromBackup) {
        return;
    }
    auto resourcesProvider = game->getResourcesProvider();
    const auto backupBytes = resourcesProvider->load(loaded.sourcePath);
    if (backupBytes.empty()) {
        vstd::logger::warning("Recovered backup could not be read for primary repair:", slotName, loaded.sourcePath);
        return;
    }
    const auto primaryPath = CSaveFormat::primaryPath(slotName);
    std::error_code errorCode;
    const auto resolvedPrimaryPath = resourcesProvider->getPath(primaryPath);
    if (!resolvedPrimaryPath.empty()) {
        std::filesystem::remove(resolvedPrimaryPath, errorCode);
    }
    if (!resolvedPrimaryPath.empty() && errorCode) {
        vstd::logger::warning("Recovered backup primary repair could not remove rejected primary:", slotName,
                              primaryPath, "resolved:", resolvedPrimaryPath, "reason:", errorCode.message());
        return;
    }
    if (resourcesProvider->save(primaryPath, backupBytes)) {
        vstd::logger::warning("Repaired save primary from recovered backup:", slotName, primaryPath);
    } else {
        vstd::logger::warning("Failed to repair save primary from recovered backup:", slotName, primaryPath);
    }
}

std::shared_ptr<json> load_plugin_manifest(const std::shared_ptr<CResourcesProvider> &resourcesProvider) {
    if (resourcesProvider->getPath(PLUGIN_MANIFEST_PATH).empty()) {
        return nullptr;
    }
    return resourcesProvider->loadJson(PLUGIN_MANIFEST_PATH);
}

struct CPluginDescriptor {
    std::string id;
    std::string source;
    std::optional<std::string> mapScope;
};

std::optional<CPluginDescriptor> parse_plugin_descriptor(const json &entry) {
    if (!entry.is_object()) {
        vstd::logger::warning("Ignoring non-object plugin manifest entry");
        return std::nullopt;
    }

    CPluginDescriptor descriptor;
    descriptor.id = entry.value("id", std::string());
    const auto kind = entry.value("kind", std::string());
    if (kind != "python") {
        vstd::logger::warning("Ignoring unsupported plugin kind:", kind);
        return std::nullopt;
    }
    descriptor.source = entry.value("path", std::string());
    if (entry.contains("scope") && entry["scope"].is_object() && entry["scope"].contains("map") &&
        entry["scope"]["map"].is_string()) {
        descriptor.mapScope = entry["scope"]["map"].get<std::string>();
    }

    if (descriptor.id.empty() || descriptor.source.empty()) {
        vstd::logger::warning("Ignoring Python plugin manifest entry without id or path:", descriptor.id);
        return std::nullopt;
    }
    return descriptor;
}

bool load_plugin_descriptor(const std::shared_ptr<CGame> &game, const CPluginDescriptor &descriptor,
                            std::set<std::string> &loadedPluginIds, std::set<std::string> &loadedPluginPaths) {
    if (!loadedPluginIds.insert(descriptor.id).second) {
        return true;
    }
    if (!loadedPluginPaths.insert(descriptor.source).second) {
        return true;
    }
    return CPluginLoader::loadPlugin(game, descriptor.source);
}

bool load_plugin_entries(const std::shared_ptr<CGame> &game, const json &manifest,
                         const std::optional<std::string> &mapScope, std::set<std::string> &loadedPluginIds,
                         std::set<std::string> &loadedPluginPaths) {
    if (!manifest.contains("plugins")) {
        if (manifest.contains("global") || manifest.contains("maps")) {
            vstd::logger::warning("Ignoring unsupported v1 plugin manifest layout; expected a version 2 plugins array");
            return false;
        }
        return true;
    }
    const auto &entries = manifest["plugins"];
    if (!entries.is_array()) {
        vstd::logger::warning("Ignoring non-array plugin manifest section");
        return false;
    }

    bool loadedAll = true;
    for (const auto &entry : entries) {
        const auto descriptor = parse_plugin_descriptor(entry);
        if (!descriptor) {
            loadedAll = false;
            continue;
        }
        if (descriptor->mapScope != mapScope) {
            continue;
        }
        loadedAll = load_plugin_descriptor(game, *descriptor, loadedPluginIds, loadedPluginPaths) && loadedAll;
    }
    return loadedAll;
}

bool isLiveGuiSession(const std::shared_ptr<CGame> &game, const std::shared_ptr<CGameContext> &context,
                      const std::shared_ptr<CGui> &gui) {
    return game && context && context->isActive() && gui && gui->isActive() && game->getGui() == gui;
}
} // namespace

std::set<std::string> getPluginAutoDiscoveryExclusions(const json &manifest) {
    std::set<std::string> paths;
    if (!manifest.contains("plugins") || !manifest["plugins"].is_array()) {
        return paths;
    }
    for (const auto &entry : manifest["plugins"]) {
        const auto descriptor = parse_plugin_descriptor(entry);
        if (!descriptor) {
            continue;
        }
        const bool trustedPath = is_allowed_python_plugin_path(descriptor->source);
        if (trustedPath) {
            paths.insert(*normalize_relative_resource_path(descriptor->source));
        }
    }
    return paths;
}

void CMapLoader::loadFromTmx(const std::shared_ptr<CMap> &map, const std::shared_ptr<const json> &mapc) {
    if (mapc && mapc->is_object()) {
        const json emptyObject = json::object();
        const json emptyArray = json::array();
        const json &mapProperties =
            mapc->contains("properties") && (*mapc)["properties"].is_object() ? (*mapc)["properties"] : emptyObject;
        map->setTerrainRotationVariation(read_bool_property(mapProperties, "terrainRotationVariation"));
        map->setBoolProperty("guardNativeEncounterSaves", readNativeEncounterSavePolicy(mapProperties));
        map->setStringProperty("verifiedLoadResumeReceiver", readVerifiedLoadResumeReceiver(mapProperties));
        const json &mapLayers =
            mapc->contains("layers") && (*mapc)["layers"].is_array() ? (*mapc)["layers"] : emptyArray;
        map->setDefaultTiles({});
        map->setOutOfBoundsTiles({});
        map->setXBounds({});
        map->setYBounds({});
        map->setWrapX({});
        map->setWrapY({});
        map->setEntryX(read_int_property(mapProperties, "x", 0));
        map->setEntryY(read_int_property(mapProperties, "y", 0));
        map->setEntryZ(read_int_property(mapProperties, "z", 0));
        std::vector<std::string> tileTypes;
        if (mapc->contains("tilesets") && (*mapc)["tilesets"].is_array() && !(*mapc)["tilesets"].empty() &&
            (*mapc)["tilesets"][0].is_object() && (*mapc)["tilesets"][0].contains("tileproperties") &&
            (*mapc)["tilesets"][0]["tileproperties"].is_object()) {
            tileTypes = build_tile_types((*mapc)["tilesets"][0]["tileproperties"]);
        }
        for (const auto &layer : mapLayers) {
            if (layer.is_object() && layer.contains("type") && layer["type"].is_string() &&
                vstd::string_equals(layer["type"].get<std::string>(), "tilelayer")) {
                apply_tile_layer_metadata(map, layer);
                handleTileLayer(map, tileTypes, layer);
            }
        }
        map->setStaticTerrainData(readStaticTerrainData(mapProperties));
        map->validateStaticTerrainBounds();
        for (const auto &layer : mapLayers) {
            if (layer.is_object() && layer.contains("type") && layer["type"].is_string() &&
                vstd::string_equals(layer["type"].get<std::string>(), "objectgroup")) {
                handleObjectLayer(map, layer);
            }
        }
    }
}

std::set<std::string> getConfigPaths(const std::shared_ptr<CResourcesProvider> &resourcesProvider,
                                     const std::string &mapName) {
    if (!CSaveFormat::isValidMapName(mapName)) {
        vstd::logger::warning("Rejected invalid map name while loading config:", mapName);
        return {};
    }

    const auto logicalMapPath = "maps/" + mapName;
    const auto resolvedMapPath = resourcesProvider->getPath(logicalMapPath);
    std::error_code errorCode;
    if (resolvedMapPath.empty() || !std::filesystem::is_directory(resolvedMapPath, errorCode)) {
        vstd::logger::warning("Map config directory is missing:", logicalMapPath, "resolved:", resolvedMapPath);
        return {};
    }

    std::set<std::string> configPaths;
    for (const auto &entry : std::filesystem::directory_iterator(resolvedMapPath)) {
        if (!entry.is_regular_file(errorCode)) {
            continue;
        }
        const auto filename = entry.path().filename().generic_string();
        if (filename.ends_with(".json") && filename != "map.json") {
            configPaths.insert(vstd::join({logicalMapPath, "/", filename}, ""));
        }
    }
    return configPaths;
}

std::string getScriptPath(std::string mapName) {
    if (!CSaveFormat::isValidMapName(mapName)) {
        vstd::logger::warning("Rejected invalid map name while resolving script:", mapName);
        return {};
    }

    std::string path = vstd::join({"maps/", std::move(mapName)}, "");
    return vstd::join({path, "/script.py"}, "");
}

std::string getMapPath(std::string mapName) {
    if (!CSaveFormat::isValidMapName(mapName)) {
        vstd::logger::warning("Rejected invalid map name while resolving map:", mapName);
        return {};
    }

    std::string path = vstd::join({"maps/", std::move(mapName)}, "");
    return vstd::join({path, "/map.json"}, "");
}

struct CSavedQuestRefs {
    std::set<std::string> classes;
    std::set<std::string> typeIds;
};

void collect_saved_quest(const json &quest, CSavedQuestRefs &refs) {
    if (!quest.is_object()) {
        return;
    }

    if (quest.contains("class") && quest["class"].is_string()) {
        refs.classes.insert(quest["class"].get<std::string>());
    }
    if (!quest.contains("properties") || !quest["properties"].is_object()) {
        return;
    }

    const json &properties = quest["properties"];
    for (const char *key : {"typeId", "name"}) {
        if (properties.contains(key) && properties[key].is_string()) {
            refs.typeIds.insert(properties[key].get<std::string>());
        }
    }
}

void collect_saved_quest_refs(const json &root, CSavedQuestRefs &refs, const std::shared_ptr<CGame> &game) {
    // Iterative traversal with an explicit work stack instead of recursion. The save document has
    // already been structurally bounded by CSaveFormat::validateDocumentStructure (depth, node
    // count, container fan-out) before this runs, but keeping the walk non-recursive removes the
    // stack-exhaustion vector entirely and is defended again here by the same node-count ceiling.
    std::vector<const json *> pending;
    pending.push_back(&root);
    std::size_t visited = 0;
    const auto registeredClasses = game->getObjectHandler()->getAllTypes();
    const std::set<std::string> knownClasses(registeredClasses.begin(), registeredClasses.end());

    while (!pending.empty()) {
        const json *node = pending.back();
        pending.pop_back();

        if (++visited > CSaveFormat::MAX_DOCUMENT_NODES) {
            vstd::logger::warning("Aborting saved quest reference traversal: node count exceeded");
            return;
        }

        if (node->is_object()) {
            // Detached effect actors can originate in another map's script. Discover their missing classes
            // through the same authored config index used for carried quest classes, without activating that map.
            if ((node->contains("effectActorId") || node->contains("effectReferences")) && node->contains("class") &&
                (*node)["class"].is_string()) {
                const auto type = (*node)["class"].get<std::string>();
                if (!knownClasses.contains(type)) {
                    refs.classes.insert(type);
                }
            }
            if (node->contains("properties") && (*node)["properties"].is_object()) {
                const json &properties = (*node)["properties"];
                for (const char *journalProperty : {"quests", "completedQuests"}) {
                    if (!properties.contains(journalProperty) || !properties[journalProperty].is_array()) {
                        continue;
                    }
                    for (const auto &quest : properties[journalProperty]) {
                        collect_saved_quest(quest, refs);
                    }
                }
            }
            for (const auto &[key, value] : node->items()) {
                (void)key;
                pending.push_back(&value);
            }
            continue;
        }

        if (node->is_array()) {
            for (const auto &value : *node) {
                pending.push_back(&value);
            }
        }
    }
}

bool config_matches_saved_quest_refs(const json &entry, const CSavedQuestRefs &refs) {
    if (!entry.is_object()) {
        return false;
    }
    if (entry.contains("class") && entry["class"].is_string() &&
        refs.classes.contains(entry["class"].get<std::string>())) {
        return true;
    }
    if (entry.contains("properties") && entry["properties"].is_object()) {
        const json &properties = entry["properties"];
        for (const char *key : {"typeId", "name"}) {
            if (properties.contains(key) && properties[key].is_string() &&
                refs.typeIds.contains(properties[key].get<std::string>())) {
                return true;
            }
        }
    }
    return false;
}

bool map_defines_saved_quest_refs(const std::shared_ptr<CGame> &game, const std::string &mapName,
                                  const CSavedQuestRefs &refs) {
    for (const auto &configPath : getConfigPaths(game->getResourcesProvider(), mapName)) {
        auto config = game->getConfigurationProvider()->getConfiguration(configPath);
        if (!config || !config->is_object()) {
            continue;
        }
        for (const auto &[key, entry] : config->items()) {
            if (refs.typeIds.contains(key) || config_matches_saved_quest_refs(entry, refs)) {
                return true;
            }
        }
    }
    return false;
}

std::set<std::string> get_saved_map_dependencies(const std::shared_ptr<CGame> &game, const json &save,
                                                 const std::string &mapName) {
    std::set<std::string> maps = {mapName};
    CSavedQuestRefs questRefs;
    collect_saved_quest_refs(save, questRefs, game);
    if (questRefs.classes.empty() && questRefs.typeIds.empty()) {
        return maps;
    }

    for (const auto &candidate : game->getResourcesProvider()->getFiles(CResType::MAP)) {
        if (!CSaveFormat::isValidMapName(candidate)) {
            continue;
        }
        if (map_defines_saved_quest_refs(game, candidate, questRefs)) {
            maps.insert(candidate);
        }
    }
    return maps;
}

bool load_map_resources(const std::shared_ptr<CGame> &game, const std::string &mapName,
                        const std::function<bool()> &isCurrent) {
    if (isCurrent && !isCurrent())
        return false;
    const auto configuration = game->getConfigurationProvider();
    game->getObjectHandler()->registerConfig(getConfigPaths(game->getResourcesProvider(), mapName), *configuration);
    CPluginLoader::loadMapPlugins(game, mapName);
    if (isCurrent && !isCurrent())
        return false;
    game->getObjectHandler()->registerConfig(getConfigPaths(game->getResourcesProvider(), mapName), *configuration);
    return true;
}

std::shared_ptr<CMap> CMapLoader::loadNewMap(const std::shared_ptr<CGame> &game, const std::string &mapName) {
    const auto oldMap = game->getMap();
    const auto oldScope = game->getResourcesProvider()->getActiveScope();
    const auto context = game->getContext();
    const auto generation = context->captureTransitionGeneration();
    std::shared_ptr<CMap> stagedMap;
    try {
        return loadNewMapForOperation(game, mapName, stagedMap);
    } catch (...) {
        if (stagedMap && context->isTransitionGenerationCurrent(generation) && game->getMap() == stagedMap) {
            game->setMap(oldMap);
            game->getResourcesProvider()->setActiveScope(oldScope);
        }
        throw;
    }
}

std::shared_ptr<CMap> CMapLoader::loadNewMapForOperation(const std::shared_ptr<CGame> &game, const std::string &mapName,
                                                         std::shared_ptr<CMap> &stagedMap, bool *installed) {
    if (installed) {
        *installed = false;
    }
    if (auto mapc = game->getConfigurationProvider()->getConfiguration(getMapPath(mapName))) {
        auto map = game->getObjectHandler()->createObject<CMap>(game);
        stagedMap = map;
        game->setMap(map);
        if (installed) {
            *installed = true;
        }
        load_map_resources(game, mapName);
        map->retainResourceScope(activateMapScope(game, mapName));
        loadFromTmx(map, mapc);
        map->setMapName(mapName);
        return map;
    }
    return game->getObjectHandler()->createObject<CMap>(game);
}

std::shared_ptr<CMap> CMapLoader::loadSavedMap(const std::shared_ptr<CGame> &game, const std::string &name) {
    if (auto loaded = try_load_saved_map(game, name)) {
        return loaded->map;
    }
    return game->getObjectHandler()->createObject<CMap>(game);
}

std::shared_ptr<CMap> CMapLoader::loadNewMapWithPlayer(const std::shared_ptr<CGame> &game, const std::string &name,
                                                       std::string player) {
    return loadNewMapWithPlayer(game, name, std::move(player), std::string());
}

std::shared_ptr<CMap> CMapLoader::loadNewMapWithPlayer(const std::shared_ptr<CGame> &game, const std::string &name,
                                                       std::string player, const std::string &raceId) {
    // Validate the player template and (for a non-empty raceId) the race BEFORE loadNewMap replaces
    // the active map. If the race id cannot be resolved, keep the current map untouched and return it
    // so the caller's setMap re-set is a no-op instead of attaching a partial player onto a new map.
    std::shared_ptr<CPlayer> ptr = createPlayer(game, player, raceId);
    if (!ptr) {
        vstd::logger::warning("Keeping the active map unchanged; player could not be created for:", name);
        return game->getMap();
    }

    std::shared_ptr<CMap> map = loadNewMap(game, name);
    map->setPlayer(ptr);

    return map;
}

std::shared_ptr<CPlayer> CMapLoader::createPlayer(const std::shared_ptr<CGame> &game, std::string &player,
                                                  const std::string &raceId) {
    // Resolve and type-check the requested race BEFORE the caller replaces the active map. An empty
    // raceId means "no override": preserve the template's default race so the existing three-argument
    // loaders behave exactly as before. A non-empty raceId must resolve to a CCreatureRace; if it
    // does not (unknown id or an id that maps to a non-race object), we log the exact id and return
    // null so the caller can abort without switching maps or attaching a partial player.
    std::shared_ptr<CCreatureRace> race;
    if (!raceId.empty()) {
        race = game->createObject<CCreatureRace>(raceId);
        if (!race) {
            vstd::logger::warning("Rejected player creation for unresolved race id:", raceId);
            return nullptr;
        }
    }

    auto ptr = game->createObject<CPlayer>(std::move(player));
    if (ptr && race) {
        ptr->setRaceId(raceId);
        ptr->setRace(std::move(race));
    }

    return ptr;
}

std::shared_ptr<CMap> CMapLoader::loadRandomMapWithPlayer(const std::shared_ptr<CGame> &game, std::string player) {
    return loadRandomMapWithPlayer(game, std::move(player), std::string());
}

std::shared_ptr<CMap> CMapLoader::loadRandomMapWithPlayer(const std::shared_ptr<CGame> &game, std::string player,
                                                          const std::string &raceId) {
    // Validate the player template and (for a non-empty raceId) the race before generating and
    // installing the random map. On an unresolved race id, keep the current map untouched.
    std::shared_ptr<CPlayer> ptr = createPlayer(game, player, raceId);
    if (!ptr) {
        vstd::logger::warning("Keeping the active map unchanged; player could not be created for random map");
        return game->getMap();
    }

    std::shared_ptr<CMap> map = CRandomMapGenerator::loadRandomMap(game);
    map->setPlayer(ptr);
    return map;
}

vstd::task<std::shared_ptr<CMap>> CMapLoader::loadMapWithPlayerAsync(std::weak_ptr<CGame> weakGame, std::string name,
                                                                     std::string playerName, std::string raceId,
                                                                     bool randomMap) {
    auto loop = vstd::event_loop<>::instance();
    if (!loop->isMainThread()) {
        co_await vstd::post(loop);
    }
    auto game = weakGame.lock();
    if (!game || !game->getContext()->isActive()) {
        throw vstd::task_cancelled();
    }
    auto player = createPlayer(game, playerName, raceId);
    if (!player) {
        co_return game->getMap();
    }
    const auto context = game->getContext();
    const auto oldMap = game->getMap();
    const auto oldScope = game->getResourcesProvider()->getActiveScope();
    const auto generation = context->captureTransitionGeneration();
    std::shared_ptr<CMap> map;
    try {
        if (randomMap) {
            game.reset();
            map = co_await CRandomMapGenerator::loadRandomMapAsync(weakGame);
            game = weakGame.lock();
            if (!game || !context->isTransitionGenerationCurrent(generation) || game->getMap() != oldMap) {
                throw vstd::task_cancelled();
            }
        } else {
            bool installed = false;
            map = loadNewMapForOperation(game, name, map, &installed);
            if (!context->isTransitionGenerationCurrent(generation) || game->getMap() != (installed ? map : oldMap)) {
                throw vstd::task_cancelled();
            }
        }
        if (game->getMap() != map) {
            game->setMap(map);
        }
        game.reset();
        co_await map->setPlayerAsync(player);
        game = weakGame.lock();
        if (!game || !context->isTransitionGenerationCurrent(generation) || game->getMap() != map ||
            map->getPlayer() != player) {
            throw vstd::task_cancelled();
        }
        co_return map;
    } catch (...) {
        game = weakGame.lock();
        if (game && map && context->isTransitionGenerationCurrent(generation) && game->getMap() == map &&
            (!map->getPlayer() || map->getPlayer() == player)) {
            if (map->getPlayer() == player) {
                map->detachPlayer();
            }
            game->setMap(oldMap);
            game->getResourcesProvider()->setActiveScope(oldScope);
        }
        throw;
    }
}

void CMapLoader::save(const std::shared_ptr<CMap> &map, const std::string &name) { saveWithResult(map, name); }

bool CMapLoader::saveWithResult(const std::shared_ptr<CMap> &map, const std::string &name) {
    if (!CSaveFormat::isValidSlotName(name)) {
        vstd::logger::warning("Rejected invalid save slot name during save:", name);
        return false;
    }

    if (!map) {
        vstd::logger::warning("Rejected invalid save snapshot:", name, "reason:", "map is null");
        return false;
    }
    auto admission = map->tryBeginSaveSnapshot();
    if (!admission) {
        vstd::logger::warning("Rejected save while a native operation or recovery owns the session:", name);
        return false;
    }

    SaveStageDiagnostics diagnostics;
    auto envelope = build_save_envelope(map, diagnostics);
    if (!envelope) {
        vstd::logger::warning("Rejected invalid save snapshot:", name, "reason:", envelope.error());
        return false;
    }

    // Persist through the saved map's per-session resources provider; fall back to the process
    // singleton only when the map has already been detached from its game (compatibility path).
    auto game = map->getGame();
    auto resources = game ? game->getResourcesProvider() : CResourcesProvider::getInstance();
    diagnostics.mark("json.begin");
    auto encoded = CJsonUtil::to_string(*envelope, -1);
    diagnostics.mark("json.end", encoded.size());
    diagnostics.mark("write.begin", encoded.size());
    const bool saved = resources->save(CSaveFormat::primaryPath(name), encoded);
    diagnostics.mark("write.end", encoded.size(), saved);
    return saved;
}
void CMapLoader::handleTileLayer(const std::shared_ptr<CMap> &map, const std::vector<std::string> &tileTypes,
                                 const json &layer) {
    if (!layer.is_object() || !layer.contains("properties") || !layer["properties"].is_object() ||
        !layer.contains("data") || !layer["data"].is_array()) {
        vstd::logger::warning("Skipping malformed tile layer");
        return;
    }
    const json &layerProperties = layer["properties"];
    const json &layerData = layer["data"];
    const auto game = map->getGame();
    int level = read_int_property(layerProperties, "level", 0);

    int width = read_object_int(layer, "width", 0, "tile layer width");
    int height = read_object_int(layer, "height", 0, "tile layer height");
    if (width <= 0 || height <= 0 || width > MAX_TMX_LAYER_CELLS / std::max(1, height)) {
        vstd::logger::warning("Skipping tile layer with invalid dimensions:", width, height);
        return;
    }
    if (layerData.size() < static_cast<std::size_t>(width * height)) {
        vstd::logger::warning("Skipping tile layer with too little data:", layerData.size(), "expected",
                              width * height);
        return;
    }

    constexpr std::size_t batchSize = 1024;
    std::vector<CMap::LayerTile> pending;
    pending.reserve(std::min<std::size_t>(batchSize, width * height));
    int nativeId = 0;
    const auto flush = [&] {
        nativeId = 0;
        if (!pending.empty()) {
            map->appendLayerTiles(pending);
            pending.clear();
        }
    };
    for (int y = 0; y < height; ++y) {
        for (int x = 0; x < width; ++x) {
            const auto &cell = layerData[x + y * width];
            if (!cell.is_number_integer())
                flush();
            const int id = cell.get<int>();
            if (id == 0)
                continue;
            if (id < 0 || id > static_cast<int>(tileTypes.size()) || tileTypes[id - 1].empty()) {
                flush();
                vstd::logger::warning("Skipping invalid tile id", id, "at", x, y, "level", level);
                continue;
            }
            const auto &type = tileTypes[id - 1];
            // A custom constructor may inspect the map or change registrations. Publish its entire prefix first.
            if (id != nativeId && (!map->canBatchLayerTiles() || !game->getObjectHandler()->canBatchTile(type))) {
                flush();
                map->addTile(game->createObject<CTile>(type), x, y, level);
                continue;
            }
            nativeId = id;
            pending.emplace_back(Coords(x, y, level), game->createObject<CTile>(type));
            if (pending.size() == batchSize)
                flush();
        }
    }
    flush();
}

void CMapLoader::handleObjectLayer(const std::shared_ptr<CMap> &map, const json &layer) {
    if (!layer.is_object() || !layer.contains("objects") || !layer["objects"].is_array()) {
        vstd::logger::warning("Skipping malformed object layer");
        return;
    }
    int level = layer.contains("properties") && layer["properties"].is_object()
                    ? read_int_property(layer["properties"], "level", 0)
                    : 0;
    const json &objects = layer["objects"];
    for (const auto &object : objects) {
        if (!object.is_object()) {
            continue;
        }
        auto objectType = read_object_string(object, "type");
        auto objectName = read_object_string(object, "name");
        const int objectWidth = read_object_int(object, "width", 0, "map object width");
        const int objectHeight = read_object_int(object, "height", 0, "map object height");
        if (objectType.empty() || objectWidth <= 0 || objectHeight <= 0) {
            vstd::logger::warning("Skipping malformed map object:", objectName);
            continue;
        }

        int xPos = read_object_int(object, "x", 0, "map object x") / objectWidth;
        int yPos = read_object_int(object, "y", 0, "map object y") / objectHeight;
        auto mapObject = map->getGame()->createObject<CMapObject>(objectType);
        if (mapObject == nullptr) {
            vstd::logger::debug("Failed to load object:", objectType, objectName);
            continue;
        }
        if (!vstd::is_empty(objectName)) {
            mapObject->setName(objectName);
        }
        if (object.contains("properties") && object["properties"].is_object()) {
            const json &objectProperties = object["properties"];
            CGameObject::PropertyNotificationBatch notificationBatch(*mapObject);
            for (auto &[key, value] : objectProperties.items()) {
                try {
                    CSerialization::setProperty(mapObject, key, CJsonUtil::clone(value));
                } catch (const std::exception &exception) {
                    vstd::logger::warning("Skipping malformed map object property:", key, exception.what());
                }
            }
        }
        mapObject->setPosX(xPos);
        mapObject->setPosY(yPos);
        mapObject->setPosZ(level);
        map->addObject(mapObject);
        vstd::logger::debug("Loaded object:", mapObject->to_string());
    }
}

rdg::Options CRandomMapGenerator::defaultDungeonOptions() {
    rdg::Options options;
    options.n_rows = 555;
    options.n_cols = 555;
    options.corridor_layout = rdg::CorridorLayout::BENT;
    return options;
}

void CRandomMapGenerator::installTerrain(std::shared_ptr<CMap> &map, const rdg::Dungeon &dungeon) {
    const auto &stairs = dungeon.getStairs();
    if (!stairs.empty()) {
        const auto entry = vstd::any(stairs);
        map->setEntryX(entry->row);
        map->setEntryY(entry->col);
    } else {
        // A caller can disable stairs. Choose the first walkable cell without spending another RNG draw.
        const auto &cells = dungeon.getCells();
        const auto entry = std::ranges::find_if(cells, [](const auto &cell) { return cell.isOpenspace(); });
        if (entry == cells.end()) {
            throw std::invalid_argument("Generated map has no walkable entry");
        }
        const auto index = std::distance(cells.begin(), entry);
        map->setEntryX(static_cast<int>(index / dungeon.colCount()));
        map->setEntryY(static_cast<int>(index % dungeon.colCount()));
    }
    map->setEntryZ(0);
    generateTiles(map, dungeon);
}

std::shared_ptr<CMap> CRandomMapGenerator::loadRandomMap(const std::shared_ptr<CGame> &game, rdg::Options options) {
    auto map = CMapLoader::loadNewMap(game, "");
    auto dungeon = rdg::create_dungeon(options);
    installTerrain(map, dungeon);
    generateEncounters(game, map, dungeon.getRooms());
    return map;
}

vstd::task<std::shared_ptr<CMap>> CRandomMapGenerator::loadRandomMapAsync(std::weak_ptr<CGame> weakGame,
                                                                          rdg::Options options) {
    auto loop = vstd::event_loop<>::instance();
    if (!loop->isMainThread()) {
        co_await vstd::post(loop);
    }
    auto game = weakGame.lock();
    if (!game || !game->getContext()->isActive()) {
        throw vstd::task_cancelled();
    }
    auto map = CMapLoader::loadNewMap(game, "");
    auto dungeon = rdg::create_dungeon(options);
    installTerrain(map, dungeon);
    game.reset();
    co_await generateEncountersAsync(weakGame, map, dungeon.getRooms());
    co_return map;
}

vstd::task<void> CRandomMapGenerator::generateEncountersAsync(std::weak_ptr<CGame> weakGame, std::shared_ptr<CMap> map,
                                                              std::vector<rdg::Room> rooms) {
    auto game = weakGame.lock();
    if (!game || !game->getContext()->isActive()) {
        throw vstd::task_cancelled();
    }
    const auto context = game->getContext();
    const auto activeMap = game->getMap();
    const auto generation = context->captureTransitionGeneration();
    game.reset();
    auto checkCurrent = [&] {
        auto owner = weakGame.lock();
        if (!owner || !context->isTransitionGenerationCurrent(generation) || owner->getMap() != activeMap) {
            throw vstd::task_cancelled();
        }
    };
    for (const auto &room : rooms) {
        checkCurrent();
        const auto roomCoords = Coords(room.row + room.height / 2, room.col + room.width / 2, 0);
        if (roomCoords.getDist(map->getEntry()) <= 5) {
            continue;
        }
        auto game = weakGame.lock();
        if (!game || !game->getContext()->isActive()) {
            throw vstd::task_cancelled();
        }
        auto encounter = game->getRngHandler()->getRandomEncounter(5);
        game.reset();
        for (const auto &creature : encounter) {
            checkCurrent();
            co_await map->addObjectAsync(creature, roomCoords);
            checkCurrent();
        }
    }
}

void CRandomMapGenerator::generateEncounters(const std::shared_ptr<CGame> &game, std::shared_ptr<CMap> &map,
                                             const std::vector<rdg::Room> &rooms) {
    for (const auto &room : rooms) {
        auto roomCoords = Coords(room.row + room.height / 2, room.col + room.width / 2, 0);
        if (roomCoords.getDist(map->getEntry()) > 5) {
            for (const auto &creature : game->getRngHandler()->getRandomEncounter(5)) {
                map->addObject(creature, roomCoords);
            }
        }
    }
}

void CRandomMapGenerator::generateTiles(std::shared_ptr<CMap> &map, const rdg::Dungeon &dungeon) {
    const auto game = map->getGame();
    std::vector<std::shared_ptr<CTile>> tiles;
    tiles.reserve(static_cast<std::size_t>(dungeon.rowCount()) * static_cast<std::size_t>(dungeon.colCount()));
    for (int row = 0; row < dungeon.rowCount(); row++) {
        for (int col = 0; col < dungeon.colCount(); col++) {
            auto tile =
                game->createObject<CTile>(dungeon.cellAt(row, col).isOpenspace() ? "GroundTile" : "MountainTile");
            if (tile) {
                tile->setXYZ(row, col, 0);
            }
            tiles.push_back(std::move(tile));
        }
    }
    map->installTiles(tiles);
}

std::shared_ptr<CGame> CGameLoader::loadGame() {
    vstd::event_loop<>::instance()->resetQuit();
    std::shared_ptr<CGame> game = std::make_shared<CGame>();
    game->getResourcesProvider();
    game->getConfigurationProvider();
    initObjectHandler(game->getObjectHandler());
    initConfigurations(game);
    type_registration::registerGameplayTypes(game);
    initScriptHandler(game->getScriptHandler(), game);
    return game;
}

void CGameLoader::startGameWithPlayer(const std::shared_ptr<CGame> &game, const std::string &file, std::string player) {
    startGameWithPlayer(game, file, std::move(player), std::string());
}

void CGameLoader::startGameWithPlayer(const std::shared_ptr<CGame> &game, const std::string &file, std::string player,
                                      const std::string &raceId) {
    vstd::event_loop<>::instance()->resetQuit();
    game->setMap(CMapLoader::loadNewMapWithPlayer(game, file, std::move(player), raceId));
}

void CGameLoader::startRandomGameWithPlayer(const std::shared_ptr<CGame> &game, std::string player) {
    startRandomGameWithPlayer(game, std::move(player), std::string());
}

void CGameLoader::startRandomGameWithPlayer(const std::shared_ptr<CGame> &game, std::string player,
                                            const std::string &raceId) {
    vstd::event_loop<>::instance()->resetQuit();
    game->setMap(CMapLoader::loadRandomMapWithPlayer(game, std::move(player), raceId));
}

vstd::task<void> CGameLoader::startGameWithPlayerAsync(std::weak_ptr<CGame> game, std::string file, std::string player,
                                                       std::string raceId) {
    auto loop = vstd::event_loop<>::instance();
    if (!loop->isMainThread()) {
        co_await vstd::post(loop);
    }
    auto owner = game.lock();
    if (!owner || !owner->getContext()->isActive()) {
        throw vstd::task_cancelled();
    }
    owner.reset();
    vstd::event_loop<>::instance()->resetQuit();
    co_await CMapLoader::loadMapWithPlayerAsync(std::move(game), std::move(file), std::move(player), std::move(raceId));
}

vstd::task<void> CGameLoader::startRandomGameWithPlayerAsync(std::weak_ptr<CGame> game, std::string player,
                                                             std::string raceId) {
    auto loop = vstd::event_loop<>::instance();
    if (!loop->isMainThread()) {
        co_await vstd::post(loop);
    }
    auto owner = game.lock();
    if (!owner || !owner->getContext()->isActive()) {
        throw vstd::task_cancelled();
    }
    owner.reset();
    vstd::event_loop<>::instance()->resetQuit();
    co_await CMapLoader::loadMapWithPlayerAsync(std::move(game), {}, std::move(player), std::move(raceId), true);
}

void CGameLoader::loadSavedGame(const std::shared_ptr<CGame> &game, const std::string &save) {
    LoadStageDiagnostics diagnostics;
    if (!game) {
        return;
    }
    const auto context = game->getContext();
    const auto generation = context->captureTransitionGeneration();
    auto admission = context->tryBeginVerifiedRestore();
    if (!admission) {
        diagnostics.finish(LoadStageDiagnostics::Outcome::Rejected);
        vstd::logger::warning("Rejected save load while a native operation or snapshot owns the session:", save);
        return;
    }
    if (auto loaded = try_load_saved_map(game, save, &diagnostics)) {
        const auto receiverName = authoredVerifiedLoadResumeReceiver(game, loaded->map);
        const auto receiver = loaded->map->getObjectByName(receiverName);
        diagnostics.mark("install.begin");
        vstd::event_loop<>::instance()->resetQuit();
        game->setMap(loaded->map);
        repair_recovered_backup(game, *loaded, save);
        diagnostics.mark("install.end");
        diagnostics.mark("verifiedCommit.begin");
        if (!admission->commit(loaded->map)) {
            diagnostics.mark("verifiedCommit.end", false);
            diagnostics.finish(LoadStageDiagnostics::Outcome::Superseded);
            vstd::logger::warning("Verified save installation was superseded; save quarantine was retained:", save);
            return;
        }
        admission.reset();
        diagnostics.mark("verifiedCommit.end");
        diagnostics.mark("resume.queue.begin");
        queueVerifiedLoadResume(game, context, loaded->map, receiver, receiverName, generation);
        diagnostics.mark("resume.queue.end");
        diagnostics.finish(LoadStageDiagnostics::Outcome::Success);
        return;
    }
    vstd::logger::warning("Saved game was not loaded; keeping the active map unchanged:", save);
}

void CGameLoader::startGame(const std::shared_ptr<CGame> &game, const std::string &file) {
    vstd::event_loop<>::instance()->resetQuit();
    game->setMap(CMapLoader::loadNewMap(game, file));
}

void CGameLoader::changeMap(const std::shared_ptr<CGame> &game, const std::string &name) {
    if (!game) {
        vstd::logger::warning("Rejected map transition without a game:", name);
        return;
    }
    game->getSceneManager()->requestMapChange(game, name);
}

void CGameLoader::initConfigurations(const std::shared_ptr<CGame> &game) {
    const auto configuration = game->getConfigurationProvider();
    for (const std::string &path : game->getResourcesProvider()->getFiles(CResType::CONFIG)) {
        game->getObjectHandler()->registerConfig(path, *configuration);
    }
}

void CGameLoader::initObjectHandler(const std::shared_ptr<CObjectHandler> &handler) {
    for (const auto &it : *CTypes::builders()) {
        handler->registerNativeType(it.first, it.second);
    }
}

void CGameLoader::initScriptHandler(const std::shared_ptr<CScriptHandler> &, const std::shared_ptr<CGame> &game) {
    CPluginLoader::loadGlobalPlugins(game);
}

void CGameLoader::loadGui(const std::shared_ptr<CGame> &game) {
    if (!game) {
        vstd::logger::warning("Failed to load GUI without a game");
        return;
    }
    auto context = game->getContext();
    if (!context->isActive()) {
        vstd::logger::warning("Failed to load GUI after game context shutdown");
        return;
    }

    std::shared_ptr<CGui> gui = game->createObject<CGui>("gui");
    if (!gui) {
        vstd::logger::warning("Failed to create GUI");
        return;
    }

    game->setGui(gui);
    gui->loadWindowIcon();

    std::weak_ptr<CGame> weakGame = game;
    std::weak_ptr<CGameContext> weakContext = context;
    std::weak_ptr<CGui> weakGui = gui;
    vstd::event_loop<>::instance()->registerFrameCallback([weakGame, weakContext, weakGui](int time) {
        auto game = weakGame.lock();
        auto context = weakContext.lock();
        auto gui = weakGui.lock();
        if (isLiveGuiSession(game, context, gui)) {
            gui->render(time);
        }
    });
    vstd::event_loop<>::instance()->registerEventCallback([weakGame, weakContext, weakGui](SDL_Event *event) {
        auto game = weakGame.lock();
        auto context = weakContext.lock();
        auto gui = weakGui.lock();
        return isLiveGuiSession(game, context, gui) && gui->event(event);
    });
}

bool CPluginLoader::isTrustedPluginPath(const std::string &path) { return is_allowed_python_plugin_path(path); }

bool CPluginLoader::loadPlugin(const std::shared_ptr<CGame> &game, const std::string &path) {
    if (!isTrustedPluginPath(path)) {
        vstd::logger::warning("Rejected Python plugin outside trusted resource plugin paths:", path);
        return false;
    }
    try {
        std::string code = game->getResourcesProvider()->load(path);
        pybind11::dict plugin_namespace;
        plugin_namespace["__builtins__"] = build_restricted_plugin_builtins();
        plugin_namespace["__file__"] = path;
        plugin_namespace["__name__"] = vstd::join({"plugin_", vstd::to_hex_hash(path)}, "");
        pybind11::exec(code + "\n", plugin_namespace, plugin_namespace);
        plugin_namespace["load"](pybind11::none(), pybind11::cast(game));
        return true;
    } catch (const pybind11::error_already_set &exception) {
        vstd::logger::warning("Failed to load Python plugin:", path, exception.what());
    } catch (const std::exception &exception) {
        vstd::logger::warning("Failed to load Python plugin:", path, exception.what());
    } catch (...) {
        vstd::logger::warning("Failed to load Python plugin:", path);
    }
    PyErr_Clear();
    return false;
}

bool CPluginLoader::loadGlobalPlugins(const std::shared_ptr<CGame> &game) {
    bool loadedAll = true;
    std::set<std::string> loadedPluginIds;
    std::set<std::string> loadedPluginPaths;
    std::set<std::string> manifestPluginPaths;

    if (auto manifest = load_plugin_manifest(game->getResourcesProvider())) {
        // Explicit manifest entries own discovery even while their map scope is inactive.
        manifestPluginPaths = getPluginAutoDiscoveryExclusions(*manifest);
        loadedAll = load_plugin_entries(game, *manifest, std::nullopt, loadedPluginIds, loadedPluginPaths) && loadedAll;
    }

    for (const std::string &script : game->getResourcesProvider()->getFiles(CResType::PLUGIN)) {
        if (!manifestPluginPaths.contains(script)) {
            loadedAll = loadPlugin(game, script) && loadedAll;
        }
    }

    return loadedAll;
}

bool CPluginLoader::loadMapPlugins(const std::shared_ptr<CGame> &game, const std::string &mapName) {
    if (!CSaveFormat::isValidMapName(mapName)) {
        vstd::logger::warning("Rejected invalid map name while loading plugins:", mapName);
        return false;
    }

    // Mark every class registration performed while this map's script/plugins load as map-scoped, so
    // a transition destination's classes override an earlier map's identically named classes without
    // clobbering core types or explicit overrides. The guard restores the flag even if a plugin
    // throws mid-load.
    const auto handler = game->getObjectHandler();
    if (handler) {
        handler->beginMapScriptScope();
    }
    const CScopeExit endMapScriptScope([&handler] {
        if (handler) {
            handler->endMapScriptScope();
        }
    });

    bool loadedAll = true;
    std::set<std::string> loadedPluginIds;
    std::set<std::string> loadedPluginPaths;

    if (auto manifest = load_plugin_manifest(game->getResourcesProvider())) {
        loadedAll = load_plugin_entries(game, *manifest, std::optional<std::string>(mapName), loadedPluginIds,
                                        loadedPluginPaths) &&
                    loadedAll;
    }

    const auto scriptPath = getScriptPath(mapName);
    if (!loadedPluginPaths.contains(scriptPath)) {
        loadedAll = loadPlugin(game, scriptPath) && loadedAll;
    }
    return loadedAll;
}
