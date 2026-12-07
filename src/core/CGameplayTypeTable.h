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

// The single source of truth for content-constructible gameplay types.
//
// Every consumer expands this table instead of maintaining its own list:
//   - type_registration::registerGameplayTypes (src/core/CGameplayTypeRegistration.cpp): builders + factories
//   - register_python_binding_type_metadata (src/core/CModule.cpp): serializer/cast metadata
//   - cast_registered_python_object (src/core/CModule.cpp): Python downcast dispatch
//   - scripts/validate_content.py: parses the rows textually to cross-check config class refs
//
// Row format (one row per line, parsed by scripts/validate_content.py — do not wrap or inline):
//   FN_TYPE(T)    content-constructible gameplay type; ancestry comes from V_META
//   FN_WRAPPED(T) also registers the CWrapper<T> factory and Python downcast dispatch
//
// Order invariant: no FN_WRAPPED type derives from another FN_WRAPPED type, so downcast dispatch
// generated from this table is order-independent. Types intentionally NOT constructible from
// content are listed in type_registration_exclusions.json instead of here.
//
// This header defines macros only; consumers must include the object headers themselves.

// clang-format off
#define FN_GAMEPLAY_TYPES(FN_TYPE, FN_WRAPPED)                                                     \
    FN_WRAPPED(CEffect)                                                                         \
    FN_WRAPPED(CInteraction)                                                                    \
    FN_TYPE(CWaitState)                                                                         \
    FN_TYPE(CItem)                                                                              \
    FN_TYPE(CWeapon)                                                                            \
    FN_TYPE(CSmallWeapon)                                                                       \
    FN_TYPE(CArmor)                                                                             \
    FN_WRAPPED(CPotion)                                                                         \
    FN_TYPE(CHelmet)                                                                            \
    FN_TYPE(CBoots)                                                                             \
    FN_TYPE(CBelt)                                                                              \
    FN_TYPE(CGloves)                                                                            \
    FN_TYPE(CPants)                                                                             \
    FN_TYPE(CShield)                                                                            \
    FN_WRAPPED(CScroll)                                                                         \
    FN_WRAPPED(CTile)                                                                           \
    FN_TYPE(CMapObject)                                                                         \
    FN_WRAPPED(CBuilding)                                                                       \
    FN_WRAPPED(CEvent)                                                                          \
    FN_TYPE(CMarket)                                                                            \
    FN_WRAPPED(CDialog)                                                                         \
    FN_TYPE(CDialogOption)                                                                      \
    FN_TYPE(CDialogState)                                                                       \
    FN_WRAPPED(CTrigger)                                                                        \
    FN_WRAPPED(CQuest)                                                                          \
    FN_TYPE(CFightController)                                                                   \
    FN_TYPE(CPlayerFightController)                                                             \
    FN_TYPE(CMonsterFightController)                                                            \
    FN_TYPE(CController)                                                                        \
    FN_TYPE(CTargetController)                                                                  \
    FN_TYPE(CRandomController)                                                                  \
    FN_TYPE(CGroundController)                                                                  \
    FN_TYPE(CRangeController)                                                                   \
    FN_TYPE(CNpcRandomController)                                                               \
    FN_TYPE(CPlayerController)                                                                  \
    /* CCreatureRace/CCreatureClass/CCreatureClassTrack/CCreatureTemplate are CGameObject-derived archetype        */  \
    /* definitions, not CCreature subtypes, so configured IDs stay constructible while the     */  \
    /* classes stay out of random-encounter / getAllSubTypes("CCreature") enumeration.         */  \
    /* CCreatureTemplate is the elite/undead/... overlay referenced via CCreature.templates.   */  \
    FN_TYPE(CCreatureRace)                                                                      \
    FN_TYPE(CCreatureClass)                                                                     \
    FN_TYPE(CCreatureClassTrack)                                                                \
    FN_TYPE(CCreatureTemplate)                                                                  \
    FN_TYPE(CCreature)                                                                          \
    FN_TYPE(CPlayer)
// clang-format on
