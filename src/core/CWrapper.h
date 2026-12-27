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

#include "core/CConcepts.h"
#include "core/CGlobal.h"
#include "object/CDialog.h"
#include "object/CObject.h"
#include <pybind11/functional.h>
#include <pybind11/stl.h>

namespace py = pybind11;

namespace wrapper_detail {
template <typename Callback, typename Fallback> auto invoke(Callback callback, Fallback fallback) {
    try {
        return callback();
    } catch (const py::error_already_set &) {
        PYTHON_LOG;
        PyErr_Clear();
        return fallback();
    }
}

template <typename Callback> void invoke(Callback callback) {
    invoke(callback, [] {});
}
} // namespace wrapper_detail

template <fn::PythonWrapperBase T> class CWrapper : public T {
    V_META_NAMED(CWrapper<T>, T, std::string("CWrapper<") + T::static_meta()->name() + ">", vstd::meta::empty())

  public:
    using T::T;

    void onEnter(std::shared_ptr<CGameEvent> event) override final {
        wrapper_detail::invoke([&] { PYBIND11_OVERRIDE(void, T, onEnter, event); });
    }

    void onTurn(std::shared_ptr<CGameEvent> event) override final {
        wrapper_detail::invoke([&] { PYBIND11_OVERRIDE(void, T, onTurn, event); });
    }

    void onCreate(std::shared_ptr<CGameEvent> event) override final {
        wrapper_detail::invoke([&] { PYBIND11_OVERRIDE(void, T, onCreate, event); });
    }

    void onDestroy(std::shared_ptr<CGameEvent> event) override final {
        wrapper_detail::invoke([&] { PYBIND11_OVERRIDE(void, T, onDestroy, event); });
    }

    void onLeave(std::shared_ptr<CGameEvent> event) override final {
        wrapper_detail::invoke([&] { PYBIND11_OVERRIDE(void, T, onLeave, event); });
    }
};

template <> class CWrapper<CInteraction> : public CInteraction {
    V_META(CWrapper<CInteraction>, CInteraction, vstd::meta::empty())

  public:
    using CInteraction::CInteraction;

    int getCommittedManaRefund(std::shared_ptr<CCreature> caster) override final {
        return wrapper_detail::invoke(
            [&]() -> int { PYBIND11_OVERRIDE(int, CInteraction, getCommittedManaRefund, caster); }, [] { return 0; });
    }

    void performAction(std::shared_ptr<CCreature> first, std::shared_ptr<CCreature> second) override final {
        wrapper_detail::invoke([&] { PYBIND11_OVERRIDE(void, CInteraction, performAction, first, second); });
    }

    bool configureEffect(std::shared_ptr<CEffect> effect) override final {
        return wrapper_detail::invoke([&]() -> bool { PYBIND11_OVERRIDE(bool, CInteraction, configureEffect, effect); },
                                      [] { return false; });
    }
};

template <> class CWrapper<CEffect> : public CEffect {
    V_META(CWrapper<CEffect>, CEffect, vstd::meta::empty())

  public:
    using CEffect::CEffect;

    void onEffect() override final {
        wrapper_detail::invoke([this] { PYBIND11_OVERRIDE(void, CEffect, onEffect); });
    }
};

template <> class CWrapper<CTile> : public CTile {
    V_META(CWrapper<CTile>, CTile, vstd::meta::empty())

  public:
    using CTile::CTile;

    void onStep(std::shared_ptr<CCreature> creature) override final {
        wrapper_detail::invoke([&] { PYBIND11_OVERRIDE(void, CTile, onStep, creature); });
    }
};

template <> class CWrapper<CPotion> : public CPotion {
    V_META(CWrapper<CPotion>, CPotion, vstd::meta::empty())

  public:
    using CPotion::CPotion;

    void onUse(std::shared_ptr<CGameEvent> event) override final {
        wrapper_detail::invoke([&] { PYBIND11_OVERRIDE(void, CPotion, onUse, event); });
    }
};

template <> class CWrapper<CScroll> : public CScroll {
    V_META(CWrapper<CScroll>, CScroll, vstd::meta::empty())

  public:
    using CScroll::CScroll;

    void onUse(std::shared_ptr<CGameEvent> event) override final {
        wrapper_detail::invoke([&] { PYBIND11_OVERRIDE(void, CScroll, onUse, event); });
    }

    bool isDisposable() override final {
        return wrapper_detail::invoke([this]() -> bool { PYBIND11_OVERRIDE(bool, CScroll, isDisposable); },
                                      [] { return false; });
    }
};

template <> class CWrapper<CTrigger> : public CTrigger {
    V_META(CWrapper<CTrigger>, CTrigger, vstd::meta::empty())

  public:
    using CTrigger::CTrigger;

    void trigger(std::shared_ptr<CGameObject> object, std::shared_ptr<CGameEvent> event) override final {
        wrapper_detail::invoke([&] { PYBIND11_OVERRIDE(void, CTrigger, trigger, object, event); });
    }
};

template <> class CWrapper<CQuest> : public CQuest {
    V_META(CWrapper<CQuest>, CQuest, vstd::meta::empty())

  public:
    using CQuest::CQuest;

    bool isCompleted() override final {
        return wrapper_detail::invoke([this]() -> bool { PYBIND11_OVERRIDE(bool, CQuest, isCompleted); },
                                      [] { return false; });
    }

    void onComplete() override final {
        wrapper_detail::invoke([this] { PYBIND11_OVERRIDE(void, CQuest, onComplete); });
    }

    void captureJournal(bool completed) override final {
        wrapper_detail::invoke([&] { PYBIND11_OVERRIDE(void, CQuest, captureJournal, completed); });
    }

    std::string getObjective() override final {
        return wrapper_detail::invoke([this]() -> std::string { PYBIND11_OVERRIDE(std::string, CQuest, getObjective); },
                                      [this] { return CQuest::getObjective(); });
    }

    std::string getReward() override final {
        return wrapper_detail::invoke([this]() -> std::string { PYBIND11_OVERRIDE(std::string, CQuest, getReward); },
                                      [this] { return CQuest::getReward(); });
    }

    std::string getHint() override final {
        return wrapper_detail::invoke([this]() -> std::string { PYBIND11_OVERRIDE(std::string, CQuest, getHint); },
                                      [this] { return CQuest::getHint(); });
    }
};

template <> class CWrapper<CDialog> : public CDialog {
    V_META(CWrapper<CDialog>, CDialog, vstd::meta::empty())

  public:
    using CDialog::CDialog;

    void invokeAction(std::string action) override final {
        wrapper_detail::invoke([&] { PYBIND11_OVERRIDE(void, CDialog, invokeAction, action); });
    }

    bool invokeCondition(std::string condition) override final {
        return wrapper_detail::invoke([&]() -> bool { PYBIND11_OVERRIDE(bool, CDialog, invokeCondition, condition); },
                                      [] { return true; });
    }
};

namespace wrapper_detail {
template <typename T>
concept EquipmentItem = std::same_as<T, CArmor> || std::same_as<T, CHelmet> || std::same_as<T, CBoots> ||
                        std::same_as<T, CGloves> || std::same_as<T, CBelt> || std::same_as<T, CShield> ||
                        std::same_as<T, CPants> || std::same_as<T, CWeapon> || std::same_as<T, CSmallWeapon>;
}

template <fn::PythonWrapperBase T>
    requires wrapper_detail::EquipmentItem<T>
class CWrapper<T> : public T {
    V_META_NAMED(CWrapper<T>, T, std::string("CWrapper<") + T::static_meta()->name() + ">", vstd::meta::empty())

  public:
    using T::T;

    void onEquip(std::shared_ptr<CGameEvent> event) override final {
        wrapper_detail::invoke([&] { PYBIND11_OVERRIDE(void, T, onEquip, event); });
    }

    void onUnequip(std::shared_ptr<CGameEvent> event) override final {
        wrapper_detail::invoke([&] { PYBIND11_OVERRIDE(void, T, onUnequip, event); });
    }

    void onUse(std::shared_ptr<CGameEvent> event) override final {
        wrapper_detail::invoke([&] { PYBIND11_OVERRIDE(void, T, onUse, event); });
    }
};
