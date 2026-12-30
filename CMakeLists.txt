#fall-of-nouraajd c++ dark fantasy game
# Copyright (C) 2025-2026  Andrzej Lis
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.
cmake_minimum_required(VERSION 4.0.2)
if (POLICY CMP0087)
    cmake_policy(SET CMP0087 NEW)
endif ()

project(fall-of-nouraajd)

set(GAME_VSTD_SOURCE_DIR "${CMAKE_SOURCE_DIR}/vstd" CACHE PATH "Path to vstd headers")
if (NOT EXISTS "${GAME_VSTD_SOURCE_DIR}/veventloop.h")
    message(FATAL_ERROR "Initialize the vstd submodule before configuring.")
endif ()
file(STRINGS "${GAME_VSTD_SOURCE_DIR}/veventloop.h" GAME_VSTD_SDL3_SUPPORT REGEX "VSTD_USE_SDL3")
if (NOT GAME_VSTD_SDL3_SUPPORT)
    message(FATAL_ERROR "The vstd checkout must support the native SDL3 event loop.")
endif ()

include(cmake/ConfigureBuildPolicy.cmake)

set(CMAKE_CXX_STANDARD 26)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
include(cmake/RequireCxx26.cmake)

set(GAME_DEFAULT_ENABLE_UNITY_BUILD OFF)
set(GAME_DEFAULT_ENABLE_PCH OFF)
set(GAME_DEFAULT_UNITY_BATCH_SIZE "8")
if ((CMAKE_SYSTEM_NAME STREQUAL "Linux" OR WIN32) AND CMAKE_BUILD_TYPE STREQUAL "Release")
    set(GAME_DEFAULT_ENABLE_UNITY_BUILD ON)
    set(GAME_DEFAULT_ENABLE_PCH ON)
    set(GAME_DEFAULT_UNITY_BATCH_SIZE "16")
endif ()
option(GAME_ENABLE_UNITY_BUILD "Enable unity builds for large shared game targets." ${GAME_DEFAULT_ENABLE_UNITY_BUILD})
set(GAME_UNITY_BATCH_SIZE "${GAME_DEFAULT_UNITY_BATCH_SIZE}" CACHE STRING
    "Number of source files per unity build translation unit.")
option(GAME_ENABLE_PCH "Enable precompiled headers for large shared game targets." ${GAME_DEFAULT_ENABLE_PCH})
include(cmake/ConfigurePch.cmake)
include(cmake/ConfigureCompilerCache.cmake)
include(cmake/ConfigureCompilePool.cmake)
include(cmake/ConfigureTestPch.cmake)

if (WIN32)
    set(CPACK_GENERATOR "ZIP")
else ()
    set(CPACK_GENERATOR "TGZ")
endif ()

set(CMAKE_MODULE_PATH "${CMAKE_MODULE_PATH};${CMAKE_SOURCE_DIR}/cmake")

file(GLOB_RECURSE GAME_SRC CONFIGURE_DEPENDS ${CMAKE_SOURCE_DIR}/src/**.cpp ${CMAKE_SOURCE_DIR}/src/**.h)
list(APPEND GAME_SRC
    ${CMAKE_SOURCE_DIR}/src/core/CNavigation.cpp
    ${CMAKE_SOURCE_DIR}/src/core/CNavigation.h
    ${CMAKE_SOURCE_DIR}/src/core/CNavigationSearch.cpp
    ${CMAKE_SOURCE_DIR}/src/core/CNavigationSearch.h
    ${CMAKE_SOURCE_DIR}/src/core/CNavigationFlow.cpp
    ${CMAKE_SOURCE_DIR}/src/core/CNavigationFlow.h
    ${CMAKE_SOURCE_DIR}/src/core/CRuntimeBridge.cpp
    ${CMAKE_SOURCE_DIR}/src/core/CRuntimeBridge.h
    ${CMAKE_SOURCE_DIR}/src/core/CSceneManager.cpp
    ${CMAKE_SOURCE_DIR}/src/core/CSceneManager.h
)
list(REMOVE_DUPLICATES GAME_SRC)

find_package(Python3 COMPONENTS Interpreter Development REQUIRED)
find_package(pybind11 CONFIG REQUIRED)
include(cmake/ConfigureSDL.cmake)

add_library(simdjson_vendor STATIC ${CMAKE_SOURCE_DIR}/third_party/simdjson/simdjson.cpp)
target_compile_features(simdjson_vendor PUBLIC cxx_std_26)
target_include_directories(simdjson_vendor SYSTEM PUBLIC ${CMAKE_SOURCE_DIR}/third_party/simdjson)
set_target_properties(simdjson_vendor PROPERTIES POSITION_INDEPENDENT_CODE ON)

function(configure_cpp_target target_name)
    configure_profile_compile_pool(${target_name})
    target_compile_features(${target_name} PRIVATE cxx_std_26)
    set_target_properties(${target_name} PROPERTIES
        CXX_STANDARD_REQUIRED ON
        CXX_EXTENSIONS OFF
    )
    target_include_directories(${target_name} PRIVATE
        ${CMAKE_SOURCE_DIR}/src
        ${GAME_VSTD_SOURCE_DIR}
        ${CMAKE_SOURCE_DIR}/random-dungeon-generator
        ${Python3_INCLUDE_DIRS}
    )
    target_compile_definitions(${target_name} PRIVATE
        BOOST_ALLOW_DEPRECATED_HEADERS
        BOOST_BIND_GLOBAL_PLACEHOLDERS
    )
    target_compile_definitions(${target_name} PRIVATE VSTD_USE_SDL3=1 SDL_MAIN_HANDLED)
    target_link_libraries(${target_name} PRIVATE ${GAME_SDL_LIBS})
    if (CMAKE_CXX_COMPILER_FRONTEND_VARIANT STREQUAL "MSVC")
        target_compile_options(${target_name} PRIVATE /W3 /bigobj /permissive- /Zc:preprocessor /EHsc)
        if (CMAKE_CXX_COMPILER_ID STREQUAL "MSVC")
            target_compile_options(${target_name} PRIVATE /MP)
        endif ()
        target_compile_definitions(${target_name} PRIVATE
            _USE_MATH_DEFINES
            NOMINMAX
            WIN32_LEAN_AND_MEAN
        )
    else ()
        target_compile_options(${target_name} PRIVATE
            -include cmath
            -Wall
            $<$<CONFIG:Release>:-O3>
            $<$<CONFIG:Release>:-s>
            $<$<CONFIG:Debug>:-g3>
        )
        if (WIN32)
            target_compile_options(${target_name} PRIVATE
                -Wa,-mbig-obj
                $<$<CONFIG:Debug>:-O>
            )
            target_compile_definitions(${target_name} PRIVATE _hypot=hypot)
        endif ()
    endif ()
endfunction()


set(GAME_CORE_SRC ${GAME_SRC})
list(FILTER GAME_CORE_SRC EXCLUDE REGEX ".*/src/core/CModuleEntry\\.cpp$")
list(FILTER GAME_CORE_SRC EXCLUDE REGEX ".*/src/core/CModuleRuntime\\.cpp$")
list(FILTER GAME_CORE_SRC EXCLUDE REGEX ".*/src/core/CModule\\.cpp$")
list(FILTER GAME_CORE_SRC EXCLUDE REGEX ".*/src/core/bindings/.*\\.cpp$")
set(GAME_MODULE_SRC ${CMAKE_SOURCE_DIR}/src/core/CModuleEntry.cpp)

set(GAME_CORE_LINK_LIBS
    Python3::Python
    pybind11::headers
    ${GAME_SDL_LIBS}
    simdjson_vendor
    ${CMAKE_DL_LIBS}
)

set(GAME_BINDING_SRC
    src/core/CModule.cpp
    src/core/bindings/CModuleFoundation.cpp
    src/core/bindings/CModuleWorld.cpp
    src/core/bindings/CModuleGameplay.cpp
    src/core/bindings/CModuleServices.cpp
    src/core/bindings/CModuleCreatures.cpp
    src/core/bindings/CModulePanels.cpp
)
add_library(game_binding_objects OBJECT ${GAME_BINDING_SRC})
configure_cpp_target(game_binding_objects)
set_target_properties(game_binding_objects PROPERTIES POSITION_INDEPENDENT_CODE ON UNITY_BUILD OFF)
target_link_libraries(game_binding_objects PRIVATE ${GAME_CORE_LINK_LIBS})
if (WIN32)
    target_compile_definitions(game_binding_objects PRIVATE GAME_CORE_BUILD)
else ()
    target_compile_options(game_binding_objects PRIVATE -fvisibility=hidden -fvisibility-inlines-hidden)
endif ()
if (GAME_ENABLE_PCH)
    target_precompile_headers(game_binding_objects PRIVATE
        "${CMAKE_SOURCE_DIR}/src/core/bindings/CModuleBindings.h")
endif ()

set(GAME_CORE_OBJECT_SRC ${GAME_CORE_SRC})

add_library(game_core_objects OBJECT ${GAME_CORE_OBJECT_SRC})
configure_cpp_target(game_core_objects)
set_target_properties(game_core_objects PROPERTIES
    POSITION_INDEPENDENT_CODE ON
)
if (GAME_ENABLE_UNITY_BUILD)
    set_target_properties(game_core_objects PROPERTIES
        UNITY_BUILD ON
        UNITY_BUILD_BATCH_SIZE ${GAME_UNITY_BATCH_SIZE}
    )
endif ()
if (GAME_ENABLE_PCH)
    target_precompile_headers(game_core_objects PRIVATE "${CMAKE_SOURCE_DIR}/src/core/CGlobal.h")
endif ()
target_compile_definitions(game_core_objects PRIVATE
    GAME_CORE_BUILD
)
target_link_libraries(game_core_objects PRIVATE ${GAME_CORE_LINK_LIBS})

set(GAME_CORE_SHARED_SRC $<TARGET_OBJECTS:game_core_objects>)
if (WIN32)
    list(APPEND GAME_CORE_SHARED_SRC
        $<TARGET_OBJECTS:game_binding_objects>
        src/core/CModuleRuntime.cpp
    )
endif ()

add_library(game_core SHARED ${GAME_CORE_SHARED_SRC})
configure_cpp_target(game_core)
set_target_properties(game_core PROPERTIES
    OUTPUT_NAME "game_core"
)
if (WIN32)
    target_compile_definitions(game_core PRIVATE GAME_CORE_BUILD)
endif ()
target_link_libraries(game_core PRIVATE
    ${GAME_CORE_LINK_LIBS}
)

pybind11_add_module(_game NO_EXTRAS ${GAME_MODULE_SRC})
configure_cpp_target(_game)
if (NOT WIN32)
    target_sources(_game PRIVATE
        $<TARGET_OBJECTS:game_binding_objects>
        src/core/CModuleRuntime.cpp
    )
endif ()
target_link_libraries(_game PRIVATE game_core)
if (APPLE)
    set_target_properties(_game PROPERTIES
        BUILD_RPATH "@loader_path"
        INSTALL_RPATH "@loader_path"
    )
elseif (UNIX)
    set_target_properties(_game PROPERTIES
        BUILD_RPATH "$ORIGIN"
        INSTALL_RPATH "$ORIGIN"
    )
endif ()
if (CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang|AppleClang"
        AND NOT CMAKE_CXX_COMPILER_FRONTEND_VARIANT STREQUAL "MSVC")
    target_compile_options(_game PRIVATE -fvisibility=hidden -fvisibility-inlines-hidden)
endif ()

configure_file(res/config/adventure.json config/adventure.json)
configure_file(res/config/armors.json config/armors.json COPYONLY)
configure_file(res/config/classes.json config/classes.json)
configure_file(res/config/races.json config/races.json)
configure_file(res/config/creature_races.json config/creature_races.json)
configure_file(res/config/creature_classes.json config/creature_classes.json)
configure_file(res/config/creature_types.json config/creature_types.json)
configure_file(res/config/creature_templates.json config/creature_templates.json)
configure_file(res/config/panels.json config/panels.json)
configure_file(res/config/buildings.json config/buildings.json)
configure_file(res/config/crafting.json config/crafting.json COPYONLY)
configure_file(res/config/effects.json config/effects.json)
configure_file(res/config/interactions.json config/interactions.json COPYONLY)
configure_file(res/config/items.json config/items.json COPYONLY)
configure_file(res/config/misc.json config/misc.json)
configure_file(res/config/monsters.json config/monsters.json COPYONLY)
configure_file(res/config/potions.json config/potions.json COPYONLY)
configure_file(res/config/slots.json config/slots.json)
configure_file(res/config/tiles.json config/tiles.json)
configure_file(res/config/weapons.json config/weapons.json)
configure_file(res/config/artifact_sets.json config/artifact_sets.json)
configure_file(res/config/graphics.json config/graphics.json)

# Stage a map's DECLARED map-local assets (from its map.json "assets" array) into the build tree,
# alongside the explicit per-file configure_file() lines below. Most maps declare no "assets" at all,
# so this is a no-op for them today; it becomes active only when a map declares map-local assets.
# It is intentionally defensive: a missing map.json, a missing/malformed "assets" array, or an
# unreadable entry is logged via message(STATUS ...) and skipped -- never a fatal error, because a
# broken configure fails all of CI. string(JSON ...) requires CMake >= 3.19 (we require >= 3.20).
function(stage_map_declared_assets map_name)
    set(_map_dir "res/maps/${map_name}")
    set(_map_json "${CMAKE_CURRENT_SOURCE_DIR}/${_map_dir}/map.json")
    if (NOT EXISTS "${_map_json}")
        return()
    endif ()
    if (CMAKE_VERSION VERSION_LESS 3.19)
        message(STATUS "stage_map_declared_assets: CMake < 3.19 lacks string(JSON); skipping ${map_name}")
        return()
    endif ()
    file(READ "${_map_json}" _map_contents)
    string(JSON _assets_type ERROR_VARIABLE _assets_type_err TYPE "${_map_contents}" assets)
    if (_assets_type_err OR NOT _assets_type STREQUAL "ARRAY")
        # No "assets" array (the common case) or a malformed one: nothing to stage.
        return()
    endif ()
    string(JSON _assets_len ERROR_VARIABLE _assets_len_err LENGTH "${_map_contents}" assets)
    if (_assets_len_err OR _assets_len EQUAL 0)
        return()
    endif ()
    math(EXPR _assets_last "${_assets_len} - 1")
    foreach (_i RANGE ${_assets_last})
        string(JSON _asset_path ERROR_VARIABLE _path_err GET "${_map_contents}" assets ${_i} path)
        if (_path_err OR _asset_path STREQUAL "")
            message(STATUS "stage_map_declared_assets: ${map_name} assets[${_i}] has no readable 'path'; skipping")
            continue ()
        endif ()
        string(JSON _asset_kind ERROR_VARIABLE _kind_err GET "${_map_contents}" assets ${_i} kind)
        if (_kind_err)
            set(_asset_kind "")
        endif ()
        set(_src "${CMAKE_CURRENT_SOURCE_DIR}/${_map_dir}/${_asset_path}")
        set(_rel_src "${_map_dir}/${_asset_path}")
        set(_rel_dst "maps/${map_name}/${_asset_path}")
        if (_asset_kind STREQUAL "logicalId")
            # Logical handle, not a filesystem path: nothing to copy.
            continue ()
        elseif (_asset_kind STREQUAL "directory")
            if (IS_DIRECTORY "${_src}")
                get_filename_component(_dst_parent "${_rel_dst}" DIRECTORY)
                file(COPY "${_src}" DESTINATION "${CMAKE_CURRENT_BINARY_DIR}/${_dst_parent}")
            else ()
                message(STATUS "stage_map_declared_assets: ${map_name} directory asset '${_asset_path}' missing; skipping")
            endif ()
        else ()
            # file / animationRoot / unspecified: stage the concrete file if present, otherwise the
            # "<path>.png" sprite an animationRoot resolves to, otherwise the directory form.
            if (EXISTS "${_src}" AND NOT IS_DIRECTORY "${_src}")
                configure_file("${_rel_src}" "${_rel_dst}" COPYONLY)
            elseif (EXISTS "${_src}.png")
                configure_file("${_rel_src}.png" "${_rel_dst}.png" COPYONLY)
            elseif (IS_DIRECTORY "${_src}")
                get_filename_component(_dst_parent "${_rel_dst}" DIRECTORY)
                file(COPY "${_src}" DESTINATION "${CMAKE_CURRENT_BINARY_DIR}/${_dst_parent}")
            else ()
                message(STATUS "stage_map_declared_assets: ${map_name} asset '${_asset_path}' (kind '${_asset_kind}') not found; skipping")
            endif ()
        endif ()
    endforeach ()
endfunction()

configure_file(res/maps/nouraajd/config.json maps/nouraajd/config.json COPYONLY)
configure_file(res/maps/nouraajd/dialog.json maps/nouraajd/dialog.json COPYONLY)
configure_file(res/maps/nouraajd/dialog2.json maps/nouraajd/dialog2.json COPYONLY)
configure_file(res/maps/nouraajd/dialog3.json maps/nouraajd/dialog3.json COPYONLY)
configure_file(res/maps/nouraajd/dialog4.json maps/nouraajd/dialog4.json COPYONLY)
configure_file(res/maps/nouraajd/dialog5.json maps/nouraajd/dialog5.json COPYONLY)
configure_file(res/maps/nouraajd/map.json maps/nouraajd/map.json COPYONLY)
configure_file(res/maps/nouraajd/script.py maps/nouraajd/script.py COPYONLY)

configure_file(res/maps/siege/config.json maps/siege/config.json COPYONLY)
configure_file(res/maps/siege/map.json maps/siege/map.json COPYONLY)
configure_file(res/maps/siege/script.py maps/siege/script.py COPYONLY)

configure_file(res/maps/ritual/config.json maps/ritual/config.json COPYONLY)
configure_file(res/maps/ritual/map.json maps/ritual/map.json COPYONLY)
configure_file(res/maps/ritual/script.py maps/ritual/script.py COPYONLY)

configure_file(res/maps/vhulmarn/config.json maps/vhulmarn/config.json COPYONLY)
configure_file(res/maps/vhulmarn/dialog.json maps/vhulmarn/dialog.json)
configure_file(res/maps/vhulmarn/map.json maps/vhulmarn/map.json COPYONLY)
configure_file(res/maps/vhulmarn/script.py maps/vhulmarn/script.py COPYONLY)

configure_file(res/maps/kadath/config.json maps/kadath/config.json COPYONLY)
configure_file(res/maps/kadath/dialog.json maps/kadath/dialog.json)
configure_file(res/maps/kadath/map.json maps/kadath/map.json COPYONLY)
configure_file(res/maps/kadath/script.py maps/kadath/script.py COPYONLY)

configure_file(res/maps/ninemarches/config.json maps/ninemarches/config.json COPYONLY)
configure_file(res/maps/ninemarches/dialog.json maps/ninemarches/dialog.json COPYONLY)
configure_file(res/maps/ninemarches/map.json maps/ninemarches/map.json COPYONLY)
configure_file(res/maps/ninemarches/script.py maps/ninemarches/script.py COPYONLY)

configure_file(res/maps/sunderedmarch/config.json maps/sunderedmarch/config.json COPYONLY)
configure_file(res/maps/sunderedmarch/dialog.json maps/sunderedmarch/dialog.json)
configure_file(res/maps/sunderedmarch/map.json maps/sunderedmarch/map.json COPYONLY)
configure_file(res/maps/sunderedmarch/script.py maps/sunderedmarch/script.py COPYONLY)

configure_file(res/maps/gravemoor/config.json maps/gravemoor/config.json COPYONLY)
configure_file(res/maps/gravemoor/dialog.json maps/gravemoor/dialog.json)
configure_file(res/maps/gravemoor/map.json maps/gravemoor/map.json COPYONLY)
configure_file(res/maps/gravemoor/script.py maps/gravemoor/script.py COPYONLY)

configure_file(res/maps/hearthfall/config.json maps/hearthfall/config.json COPYONLY)
configure_file(res/maps/hearthfall/dialog.json maps/hearthfall/dialog.json)
configure_file(res/maps/hearthfall/map.json maps/hearthfall/map.json COPYONLY)
configure_file(res/maps/hearthfall/script.py maps/hearthfall/script.py COPYONLY)

configure_file(res/maps/usurpergate/config.json maps/usurpergate/config.json COPYONLY)
configure_file(res/maps/usurpergate/dialog.json maps/usurpergate/dialog.json)
configure_file(res/maps/usurpergate/map.json maps/usurpergate/map.json COPYONLY)
configure_file(res/maps/usurpergate/script.py maps/usurpergate/script.py COPYONLY)

configure_file(res/maps/test/config.json maps/test/config.json COPYONLY)
configure_file(res/maps/test/map.json maps/test/map.json COPYONLY)
configure_file(res/maps/test/script.py maps/test/script.py COPYONLY)

configure_file(res/maps/multilevel/config.json maps/multilevel/config.json COPYONLY)
configure_file(res/maps/multilevel/map.json maps/multilevel/map.json COPYONLY)
configure_file(res/maps/multilevel/script.py maps/multilevel/script.py COPYONLY)

configure_file(res/maps/candlekeep/config.json maps/candlekeep/config.json COPYONLY)
configure_file(res/maps/candlekeep/dialog.json maps/candlekeep/dialog.json COPYONLY)
configure_file(res/maps/candlekeep/map.json maps/candlekeep/map.json COPYONLY)
configure_file(res/maps/candlekeep/script.py maps/candlekeep/script.py COPYONLY)
configure_file(res/maps/baldursGate/config.json maps/baldursGate/config.json COPYONLY)
configure_file(res/maps/baldursGate/dialog.json maps/baldursGate/dialog.json COPYONLY)
configure_file(res/maps/baldursGate/map.json maps/baldursGate/map.json COPYONLY)
configure_file(res/maps/baldursGate/script.py maps/baldursGate/script.py COPYONLY)
configure_file(res/maps/baldursGate/data/landmarkArtwork.json maps/baldursGate/data/landmarkArtwork.json COPYONLY)
file(GLOB city_landmark_tiles CONFIGURE_DEPENDS RELATIVE "${CMAKE_CURRENT_SOURCE_DIR}/res"
        "${CMAKE_CURRENT_SOURCE_DIR}/res/maps/baldursGate/images/landmarks/sorcerousSundries/*.png")
foreach (city_landmark_tile IN LISTS city_landmark_tiles)
    configure_file("res/${city_landmark_tile}" "${city_landmark_tile}" COPYONLY)
endforeach ()

configure_file(res/maps/hearthfall/config.json maps/hearthfall/config.json COPYONLY)
configure_file(res/maps/hearthfall/dialog.json maps/hearthfall/dialog.json)
configure_file(res/maps/hearthfall/map.json maps/hearthfall/map.json COPYONLY)
configure_file(res/maps/hearthfall/script.py maps/hearthfall/script.py COPYONLY)

configure_file(res/maps/gravemoor/config.json maps/gravemoor/config.json COPYONLY)
configure_file(res/maps/gravemoor/dialog.json maps/gravemoor/dialog.json)
configure_file(res/maps/gravemoor/map.json maps/gravemoor/map.json COPYONLY)
configure_file(res/maps/gravemoor/script.py maps/gravemoor/script.py COPYONLY)

configure_file(res/maps/usurpergate/config.json maps/usurpergate/config.json COPYONLY)
configure_file(res/maps/usurpergate/dialog.json maps/usurpergate/dialog.json)
configure_file(res/maps/usurpergate/map.json maps/usurpergate/map.json COPYONLY)
configure_file(res/maps/usurpergate/script.py maps/usurpergate/script.py COPYONLY)

# Stage each map's declared assets, including city artwork and the legacy container and passage indexes.
set(GAME_STAGED_MAPS
    nouraajd siege ritual vhulmarn kadath ninemarches sunderedmarch gravemoor
    hearthfall usurpergate test multilevel candlekeep baldursGate)
foreach (_staged_map ${GAME_STAGED_MAPS})
    stage_map_declared_assets(${_staged_map})
endforeach ()

configure_file(res/plugins/effect.py plugins/effect.py)
configure_file(res/plugins/interaction.py plugins/interaction.py COPYONLY)
configure_file(res/plugins/enemy_roles.py plugins/enemy_roles.py)
configure_file(res/plugins/octobogz_hunt.py plugins/octobogz_hunt.py COPYONLY)
configure_file(res/plugins/object.py plugins/object.py COPYONLY)
configure_file(res/plugins/crafting.py plugins/crafting.py COPYONLY)
configure_file(res/plugins/artifact_sets.py plugins/artifact_sets.py)
configure_file(res/plugins/potion.py plugins/potion.py COPYONLY)
configure_file(res/plugins/tile.py plugins/tile.py COPYONLY)
configure_file(res/plugins/castle_campaign.py plugins/castle_campaign.py COPYONLY)
configure_file(res/plugins/manifest.json plugins/manifest.json)

configure_file(res/images/interactions/backstab.png images/interactions/backstab.png COPYONLY)
configure_file(res/images/interactions/deathstrike.png images/interactions/deathstrike.png COPYONLY)
configure_file(res/images/interactions/endlesspain.png images/interactions/endlesspain.png COPYONLY)
configure_file(res/images/interactions/chloroform.png images/interactions/chloroform.png COPYONLY)
configure_file(res/images/interactions/shadowbolt.png images/interactions/shadowbolt.png COPYONLY)
configure_file(res/images/interactions/strike.png images/interactions/strike.png COPYONLY)
configure_file(res/images/interactions/doubleattack.png images/interactions/doubleattack.png COPYONLY)
configure_file(res/images/interactions/attack.png images/interactions/attack.png COPYONLY)
configure_file(res/images/interactions/bloodthirst.png images/interactions/bloodthirst.png COPYONLY)
configure_file(res/images/interactions/armorofendlesswinter.png images/interactions/armorofendlesswinter.png COPYONLY)
configure_file(res/images/interactions/chaosblast.png images/interactions/chaosblast.png COPYONLY)
configure_file(res/images/interactions/sneakattack.png images/interactions/sneakattack.png COPYONLY)
configure_file(res/images/interactions/barrier.png images/interactions/barrier.png COPYONLY)
configure_file(res/images/interactions/bloodlash.png images/interactions/bloodlash.png COPYONLY)
configure_file(res/images/interactions/mutilation.png images/interactions/mutilation.png COPYONLY)
configure_file(res/images/interactions/lethalpoison.png images/interactions/lethalpoison.png COPYONLY)
configure_file(res/images/interactions/devour.png images/interactions/devour.png COPYONLY)
configure_file(res/images/interactions/frostbolt.png images/interactions/frostbolt.png COPYONLY)
configure_file(res/images/interactions/magicmissile.png images/interactions/magicmissile.png COPYONLY)
configure_file(res/images/interactions/stun.png images/interactions/stun.png COPYONLY)
configure_file(res/images/interactions/abyssalshadows.png images/interactions/abyssalshadows.png COPYONLY)

configure_file(res/images/panel.png images/panel.png COPYONLY)
configure_file(res/images/manuscript.png images/manuscript.png COPYONLY)
configure_file(res/images/arrows/left.png images/arrows/left.png COPYONLY)
configure_file(res/images/arrows/right.png images/arrows/right.png COPYONLY)
configure_file(res/images/item.png images/item.png COPYONLY)
configure_file(res/images/tooltip.png images/tooltip.png COPYONLY)
configure_file(res/images/button_on.png images/button_on.png COPYONLY)
configure_file(res/images/button_off.png images/button_off.png COPYONLY)
configure_file(res/images/footprint.png images/footprint.png COPYONLY)

configure_file(res/images/monsters/pritzmage/time.json images/monsters/pritzmage/time.json COPYONLY)
configure_file(res/images/monsters/pritzmage/2.png images/monsters/pritzmage/2.png COPYONLY)
configure_file(res/images/monsters/pritzmage/0.png images/monsters/pritzmage/0.png COPYONLY)
configure_file(res/images/monsters/pritzmage/3.png images/monsters/pritzmage/3.png COPYONLY)
configure_file(res/images/monsters/pritzmage/1.png images/monsters/pritzmage/1.png COPYONLY)
configure_file(res/images/monsters/gooby.png images/monsters/gooby.png COPYONLY)
configure_file(res/images/monsters/cult_leader.png images/monsters/cult_leader.png COPYONLY)
configure_file(res/images/monsters/cultist.png images/monsters/cultist.png COPYONLY)
configure_file(res/images/monsters/goblin_thief.png images/monsters/goblin_thief.png COPYONLY)
configure_file(res/images/monsters/barrowKnight.png images/monsters/barrowKnight.png COPYONLY)
configure_file(res/images/monsters/citadelPriest.png images/monsters/citadelPriest.png COPYONLY)
configure_file(res/images/monsters/cryptWardenEast.png images/monsters/cryptWardenEast.png COPYONLY)
configure_file(res/images/monsters/cryptWardenNorth.png images/monsters/cryptWardenNorth.png COPYONLY)
configure_file(res/images/monsters/cryptWardenWest.png images/monsters/cryptWardenWest.png COPYONLY)
configure_file(res/images/monsters/deepSpawn.png images/monsters/deepSpawn.png COPYONLY)
configure_file(res/images/monsters/drownedHybrid.png images/monsters/drownedHybrid.png COPYONLY)
configure_file(res/images/monsters/elderThing.png images/monsters/elderThing.png COPYONLY)
configure_file(res/images/monsters/fenGhoul.png images/monsters/fenGhoul.png COPYONLY)
configure_file(res/images/monsters/fieldRaider.png images/monsters/fieldRaider.png COPYONLY)
configure_file(res/images/monsters/highPriestOfLeng.png images/monsters/highPriestOfLeng.png COPYONLY)
configure_file(res/images/monsters/housecarlEast.png images/monsters/housecarlEast.png COPYONLY)
configure_file(res/images/monsters/housecarlWest.png images/monsters/housecarlWest.png COPYONLY)
configure_file(res/images/monsters/lengMan.png images/monsters/lengMan.png COPYONLY)
configure_file(res/images/monsters/lengSpider.png images/monsters/lengSpider.png COPYONLY)
configure_file(res/images/monsters/nightGaunt.png images/monsters/nightGaunt.png COPYONLY)
configure_file(res/images/monsters/occupierEast.png images/monsters/occupierEast.png COPYONLY)
configure_file(res/images/monsters/occupierGate.png images/monsters/occupierGate.png COPYONLY)
configure_file(res/images/monsters/occupierWest.png images/monsters/occupierWest.png COPYONLY)
configure_file(res/images/monsters/plagueCultist.png images/monsters/plagueCultist.png COPYONLY)
configure_file(res/images/monsters/ritualCultist.png images/monsters/ritualCultist.png COPYONLY)
configure_file(res/images/monsters/ritualLeaderTemplate.png images/monsters/ritualLeaderTemplate.png COPYONLY)
configure_file(res/images/monsters/ritualMage.png images/monsters/ritualMage.png COPYONLY)
configure_file(res/images/monsters/ritualPritz.png images/monsters/ritualPritz.png COPYONLY)
configure_file(res/images/monsters/theBarrowWarlord.png images/monsters/theBarrowWarlord.png COPYONLY)
configure_file(res/images/monsters/theCrawlingChaos.png images/monsters/theCrawlingChaos.png COPYONLY)
configure_file(res/images/monsters/theNameless.png images/monsters/theNameless.png COPYONLY)
configure_file(res/images/monsters/theNinefoldKing.png images/monsters/theNinefoldKing.png COPYONLY)
configure_file(res/images/monsters/theUsurper.png images/monsters/theUsurper.png COPYONLY)
configure_file(res/images/monsters/tideHierophant.png images/monsters/tideHierophant.png COPYONLY)
configure_file(res/images/monsters/watchCaptain.png images/monsters/watchCaptain.png COPYONLY)

configure_file(res/images/monsters/octobogz/time.json images/monsters/octobogz/time.json COPYONLY)
configure_file(res/images/monsters/octobogz/0.png images/monsters/octobogz/0.png COPYONLY)
configure_file(res/images/monsters/octobogz/1.png images/monsters/octobogz/1.png COPYONLY)

configure_file(res/images/monsters/pritz/time.json images/monsters/pritz/time.json COPYONLY)
configure_file(res/images/monsters/pritz/0.png images/monsters/pritz/0.png COPYONLY)
configure_file(res/images/monsters/pritz/1.png images/monsters/pritz/1.png COPYONLY)


configure_file(res/images/items/boots/eradicatorsboots.png images/items/boots/eradicatorsboots.png COPYONLY)

configure_file(res/images/items/potions/bless.png images/items/potions/bless.png COPYONLY)
configure_file(res/images/items/potions/poison.png images/items/potions/poison.png COPYONLY)
configure_file(res/images/items/potions/dark_beer.png images/items/potions/dark_beer.png COPYONLY)
configure_file(res/images/items/potions/life.png images/items/potions/life.png COPYONLY)
configure_file(res/images/items/potions/mana.png images/items/potions/mana.png COPYONLY)
configure_file(res/images/items/potions/spiced_beer.png images/items/potions/spiced_beer.png COPYONLY)
configure_file(res/images/items/scroll.png images/items/scroll.png COPYONLY)
configure_file(res/images/items/quest/ashRelic.png images/items/quest/ashRelic.png COPYONLY)
configure_file(res/images/items/quest/boneKey.png images/items/quest/boneKey.png COPYONLY)
configure_file(res/images/items/quest/brassKey.png images/items/quest/brassKey.png COPYONLY)
configure_file(res/images/items/quest/fenRelic.png images/items/quest/fenRelic.png COPYONLY)
configure_file(res/images/items/quest/holyRelic.png images/items/quest/holyRelic.png COPYONLY)
configure_file(res/images/items/quest/ironKey.png images/items/quest/ironKey.png COPYONLY)
configure_file(res/images/items/quest/preciousAmulet.png images/items/quest/preciousAmulet.png COPYONLY)
configure_file(res/images/items/quest/skullOfRolf.png images/items/quest/skullOfRolf.png COPYONLY)
configure_file(res/images/items/quest/warBanner.png images/items/quest/warBanner.png COPYONLY)

configure_file(res/images/items/armors/leatherarmor.png images/items/armors/leatherarmor.png COPYONLY)
configure_file(res/images/items/armors/robe.png images/items/armors/robe.png COPYONLY)
configure_file(res/images/items/armors/platearmor.png images/items/armors/platearmor.png COPYONLY)
configure_file(res/images/items/armors/chestplateofnorth.png images/items/armors/chestplateofnorth.png COPYONLY)
configure_file(res/images/items/armors/armorOfTheDamned.png images/items/armors/armorOfTheDamned.png COPYONLY)
configure_file(res/images/items/armors/dragonFatherWrath.png images/items/armors/dragonFatherWrath.png COPYONLY)

configure_file(res/images/items/gloves/glovesoftheassasin.png images/items/gloves/glovesoftheassasin.png COPYONLY)

configure_file(res/images/items/weapons/longsword.png images/items/weapons/longsword.png COPYONLY)
configure_file(res/images/items/weapons/chaossword.png images/items/weapons/chaossword.png COPYONLY)
configure_file(res/images/items/weapons/broadsword.png images/items/weapons/broadsword.png COPYONLY)
configure_file(res/images/items/weapons/staffoftheabyss.png images/items/weapons/staffoftheabyss.png COPYONLY)
configure_file(res/images/items/weapons/void.png images/items/weapons/void.png COPYONLY)
configure_file(res/images/items/weapons/bladeofdarkdreams.png images/items/weapons/bladeofdarkdreams.png COPYONLY)
configure_file(res/images/items/weapons/knife.png images/items/weapons/knife.png COPYONLY)
configure_file(res/images/items/weapons/shortsword.png images/items/weapons/shortsword.png COPYONLY)
configure_file(res/images/items/weapons/stiletto.png images/items/weapons/stiletto.png COPYONLY)
configure_file(res/images/items/weapons/shadowblade.png images/items/weapons/shadowblade.png COPYONLY)
configure_file(res/images/items/weapons/staff.png images/items/weapons/staff.png COPYONLY)
configure_file(res/images/items/weapons/daggerofvileheart.png images/items/weapons/daggerofvileheart.png COPYONLY)
configure_file(res/images/items/weapons/sword.png images/items/weapons/sword.png COPYONLY)
configure_file(res/images/items/weapons/valkyrie.png images/items/weapons/valkyrie.png COPYONLY)
configure_file(res/images/items/weapons/shortstaff.png images/items/weapons/shortstaff.png COPYONLY)
configure_file(res/images/items/weapons/wand.png images/items/weapons/wand.png COPYONLY)
configure_file(res/images/items/weapons/dagger.png images/items/weapons/dagger.png COPYONLY)

configure_file(res/images/items/helmets/crownofnightmares.png images/items/helmets/crownofnightmares.png COPYONLY)

configure_file(res/images/items/belts/undestructiblebelt.png images/items/belts/undestructiblebelt.png COPYONLY)

configure_file(res/images/buildings/cave.png images/buildings/cave.png COPYONLY)
configure_file(res/images/buildings/catacombs.png images/buildings/catacombs.png COPYONLY)
configure_file(res/images/buildings/chapel.png images/buildings/chapel.png COPYONLY)
configure_file(res/images/buildings/market.png images/buildings/market.png COPYONLY)
configure_file(res/images/buildings/teleporter.png images/buildings/teleporter.png COPYONLY)
configure_file(res/images/buildings/dungeon.png images/buildings/dungeon.png COPYONLY)
configure_file(res/images/buildings/groundhole.png images/buildings/groundhole.png COPYONLY)
configure_file(res/images/buildings/stairs_up.png images/buildings/stairs_up.png COPYONLY)
configure_file(res/images/buildings/stairs_down.png images/buildings/stairs_down.png COPYONLY)
configure_file(res/images/buildings/tavern.png images/buildings/tavern.png COPYONLY)
configure_file(res/images/buildings/town_hall.png images/buildings/town_hall.png COPYONLY)

configure_file(res/images/terrain.png images/terrain.png COPYONLY)

configure_file(res/images/players/assasin.png images/players/assasin.png COPYONLY)
configure_file(res/images/players/inquisitor.png images/players/inquisitor.png COPYONLY)
configure_file(res/images/players/sorcerer.png images/players/sorcerer.png COPYONLY)
configure_file(res/images/players/wayfarer.png images/players/wayfarer.png COPYONLY)
configure_file(res/images/players/warrior.png images/players/warrior.png COPYONLY)
configure_file(res/images/npc/oldWoman.png images/npc/oldWoman.png COPYONLY)
configure_file(res/images/npc/questGiver.png images/npc/questGiver.png COPYONLY)
configure_file(res/images/npc/banneretHild.png images/npc/banneretHild.png COPYONLY)
configure_file(res/images/npc/dreamerGuide.png images/npc/dreamerGuide.png COPYONLY)
configure_file(res/images/npc/elderMaren.png images/npc/elderMaren.png COPYONLY)
configure_file(res/images/npc/lengMerchant.png images/npc/lengMerchant.png COPYONLY)
configure_file(res/images/npc/lengPriest.png images/npc/lengPriest.png COPYONLY)
configure_file(res/images/npc/markedWidow.png images/npc/markedWidow.png COPYONLY)
configure_file(res/images/npc/oldTollman.png images/npc/oldTollman.png COPYONLY)
configure_file(res/images/npc/quartermasterVoss.png images/npc/quartermasterVoss.png COPYONLY)
configure_file(res/images/npc/ritualCaptive.png images/npc/ritualCaptive.png COPYONLY)
configure_file(res/images/npc/ritualWitness.png images/npc/ritualWitness.png COPYONLY)

configure_file(res/images/tiles/lava.png images/tiles/lava.png COPYONLY)
configure_file(res/images/tiles/beach.png images/tiles/beach.png COPYONLY)
configure_file(res/images/tiles/wasteland.png images/tiles/wasteland.png COPYONLY)
configure_file(res/images/tiles/mountain.png images/tiles/mountain.png COPYONLY)
configure_file(res/images/tiles/swamp.png images/tiles/swamp.png COPYONLY)
configure_file(res/images/tiles/water.png images/tiles/water.png COPYONLY)
configure_file(res/images/tiles/road.png images/tiles/road.png COPYONLY)
configure_file(res/images/tiles/snow.png images/tiles/snow.png COPYONLY)
configure_file(res/images/tiles/ground.png images/tiles/ground.png COPYONLY)
configure_file(res/images/tiles/grass.png images/tiles/grass.png COPYONLY)
configure_file(res/images/tiles/desert.png images/tiles/desert.png COPYONLY)

configure_file(res/images/skull.png images/skull.png COPYONLY)

configure_file(res/images/misc/open_door.png images/misc/open_door.png COPYONLY)
configure_file(res/images/misc/closed_door.png images/misc/closed_door.png COPYONLY)

configure_file(res/images/misc/signpost.png images/misc/signpost.png COPYONLY)
configure_file(res/images/misc/wall.png images/misc/wall.png COPYONLY)
configure_file(res/images/misc/chest.png images/misc/chest.png COPYONLY)
configure_file(res/images/ambient/stone_well.png images/ambient/stone_well.png COPYONLY)
configure_file(res/images/ambient/signpost.png images/ambient/signpost.png COPYONLY)
configure_file(res/images/ambient/brazier.png images/ambient/brazier.png COPYONLY)
configure_file(res/images/ambient/supply_pile.png images/ambient/supply_pile.png COPYONLY)
configure_file(res/images/ambient/broken_cart.png images/ambient/broken_cart.png COPYONLY)
configure_file(res/images/ambient/wooden_bench.png images/ambient/wooden_bench.png COPYONLY)
configure_file(res/images/ambient/notice_board.png images/ambient/notice_board.png COPYONLY)
configure_file(res/images/ambient/street_lantern.png images/ambient/street_lantern.png COPYONLY)
configure_file(res/images/ambient/hay_bales.png images/ambient/hay_bales.png COPYONLY)
configure_file(res/images/ambient/stone_shrine.png images/ambient/stone_shrine.png COPYONLY)
configure_file(res/images/ambient/market_stall.png images/ambient/market_stall.png COPYONLY)
configure_file(res/images/ambient/dead_tree.png images/ambient/dead_tree.png COPYONLY)
configure_file(res/images/ambient/broken_fence.png images/ambient/broken_fence.png COPYONLY)
configure_file(res/images/ambient/campfire_cauldron.png images/ambient/campfire_cauldron.png COPYONLY)
configure_file(res/images/ambient/gravestone_cluster.png images/ambient/gravestone_cluster.png COPYONLY)
configure_file(res/images/ambient/rubble_and_skulls.png images/ambient/rubble_and_skulls.png COPYONLY)

configure_file(res/images/castle/catherine.png images/castle/catherine.png COPYONLY)
configure_file(res/images/castle/christian.png images/castle/christian.png COPYONLY)
configure_file(res/images/castle/pikeman.png images/castle/pikeman.png COPYONLY)
configure_file(res/images/castle/marksman.png images/castle/marksman.png COPYONLY)
configure_file(res/images/castle/griffin.png images/castle/griffin.png COPYONLY)
configure_file(res/images/castle/swordsman.png images/castle/swordsman.png COPYONLY)
configure_file(res/images/castle/monk.png images/castle/monk.png COPYONLY)
configure_file(res/images/castle/cavalier.png images/castle/cavalier.png COPYONLY)
configure_file(res/images/castle/angel.png images/castle/angel.png COPYONLY)
configure_file(res/images/castle/castleTown.png images/castle/castleTown.png COPYONLY)
configure_file(res/images/castle/griffinTower.png images/castle/griffinTower.png COPYONLY)
configure_file(res/images/castle/occupiedBanner.png images/castle/occupiedBanner.png COPYONLY)
configure_file(res/images/castle/liberatedBanner.png images/castle/liberatedBanner.png COPYONLY)
configure_file(res/images/castle/troglodyte.png images/castle/troglodyte.png COPYONLY)
configure_file(res/images/castle/minotaur.png images/castle/minotaur.png COPYONLY)
configure_file(res/images/castle/demon.png images/castle/demon.png COPYONLY)
configure_file(res/images/castle/devil.png images/castle/devil.png COPYONLY)

configure_file(res/fonts/ampersand.ttf fonts/ampersand.ttf COPYONLY)
configure_file(res/fonts/SourceSans3-Regular.ttf fonts/SourceSans3-Regular.ttf COPYONLY)
configure_file(res/fonts/SourceSerif4-Semibold.ttf fonts/SourceSerif4-Semibold.ttf COPYONLY)
configure_file(res/fonts/SourceSans-LICENSE.md fonts/SourceSans-LICENSE.md COPYONLY)
configure_file(res/fonts/SourceSerif-LICENSE.md fonts/SourceSerif-LICENSE.md COPYONLY)

configure_file(res/game.py game.py COPYONLY)
configure_file(res/ui.py ui.py)
configure_file(res/campaign.py campaign.py)
configure_file(res/narrative.py narrative.py COPYONLY)

configure_file(res/campaigns/fallOfNouraajd/campaign.json campaigns/fallOfNouraajd/campaign.json COPYONLY)
configure_file(res/campaigns/wardensRoad/campaign.json campaigns/wardensRoad/campaign.json)

configure_file(res/campaigns/longLiveTheQueen/campaign.json campaigns/longLiveTheQueen/campaign.json)
configure_file(res/maps/castleHomecoming/config.json maps/castleHomecoming/config.json COPYONLY)
configure_file(res/maps/castleHomecoming/dialog.json maps/castleHomecoming/dialog.json)
configure_file(res/maps/castleHomecoming/map.json maps/castleHomecoming/map.json COPYONLY)
configure_file(res/maps/castleHomecoming/script.py maps/castleHomecoming/script.py COPYONLY)
configure_file(res/campaigns/longLiveTheQueen/sources/castleHomecoming.json campaigns/longLiveTheQueen/sources/castleHomecoming.json)
configure_file(res/maps/castleGuardianAngels/config.json maps/castleGuardianAngels/config.json COPYONLY)
configure_file(res/maps/castleGuardianAngels/dialog.json maps/castleGuardianAngels/dialog.json)
configure_file(res/maps/castleGuardianAngels/map.json maps/castleGuardianAngels/map.json COPYONLY)
configure_file(res/maps/castleGuardianAngels/script.py maps/castleGuardianAngels/script.py COPYONLY)
configure_file(res/campaigns/longLiveTheQueen/sources/castleGuardianAngels.json campaigns/longLiveTheQueen/sources/castleGuardianAngels.json)
configure_file(res/maps/castleGriffinCliff/config.json maps/castleGriffinCliff/config.json COPYONLY)
configure_file(res/maps/castleGriffinCliff/dialog.json maps/castleGriffinCliff/dialog.json)
configure_file(res/maps/castleGriffinCliff/map.json maps/castleGriffinCliff/map.json COPYONLY)
configure_file(res/maps/castleGriffinCliff/script.py maps/castleGriffinCliff/script.py COPYONLY)
configure_file(res/campaigns/longLiveTheQueen/sources/castleGriffinCliff.json campaigns/longLiveTheQueen/sources/castleGriffinCliff.json)

configure_file(test.py test.py)
configure_file(sdl_runtime.py sdl_runtime.py COPYONLY)
configure_file(play.py play.py)
configure_file(mcp.py mcp.py)
configure_file(game_diagnostics.py game_diagnostics.py)
configure_file(game_simulation.py game_simulation.py)
configure_file(quest_state.py quest_state.py)

install(TARGETS game_core _game DESTINATION fall-of-nouraajd)
install(DIRECTORY res/campaigns DESTINATION fall-of-nouraajd)
install(DIRECTORY res/config DESTINATION fall-of-nouraajd)
install(DIRECTORY res/fonts DESTINATION fall-of-nouraajd)
install(DIRECTORY res/images DESTINATION fall-of-nouraajd)
install(DIRECTORY res/maps DESTINATION fall-of-nouraajd)
install(DIRECTORY res/plugins DESTINATION fall-of-nouraajd)

install(FILES res/game.py res/ui.py res/campaign.py res/narrative.py play.py mcp.py test.py sdl_runtime.py game_diagnostics.py game_simulation.py quest_state.py DESTINATION fall-of-nouraajd)

if (WIN32)
    install(FILES play.bat DESTINATION fall-of-nouraajd)

    set(WINDOWS_RUNTIME_DEPENDENCY_CODE "")
    if (DEFINED _VCPKG_INSTALLED_DIR AND DEFINED VCPKG_TARGET_TRIPLET)
        foreach (runtime_dir
                 "${_VCPKG_INSTALLED_DIR}/${VCPKG_TARGET_TRIPLET}/bin"
                 "${_VCPKG_INSTALLED_DIR}/${VCPKG_TARGET_TRIPLET}/debug/bin")
            if (EXISTS "${runtime_dir}")
                string(APPEND WINDOWS_RUNTIME_DEPENDENCY_CODE
                       "list(APPEND runtime_search_dirs [[${runtime_dir}]])\n")
            endif ()
        endforeach ()
    endif ()

    install(CODE "
        if (CMAKE_VERSION VERSION_LESS 3.16)
            message(WARNING \"CMake 3.16 or newer is required to bundle Windows runtime DLLs automatically.\")
        else ()
            set(runtime_search_dirs \"\$ENV{PATH}\")
            ${WINDOWS_RUNTIME_DEPENDENCY_CODE}
            file(GET_RUNTIME_DEPENDENCIES
                RESOLVED_DEPENDENCIES_VAR runtime_deps
                UNRESOLVED_DEPENDENCIES_VAR unresolved_runtime_deps
                MODULES \"$<TARGET_FILE:_game>\"
                DIRECTORIES \${runtime_search_dirs}
                PRE_EXCLUDE_REGEXES
                    \"api-ms-.*\"
                    \"ext-ms-.*\"
                POST_EXCLUDE_REGEXES
                    \".*[Ww][Ii][Nn][Dd][Oo][Ww][Ss][\\\\/][Ss]ystem32.*\"
            )
            foreach (runtime_dep IN LISTS runtime_deps)
                file(INSTALL
                    DESTINATION \"\${CMAKE_INSTALL_PREFIX}/fall-of-nouraajd\"
                    TYPE SHARED_LIBRARY
                    FILES \"\${runtime_dep}\"
                )
            endforeach ()
            if (unresolved_runtime_deps)
                message(WARNING \"Unresolved Windows runtime dependencies: \${unresolved_runtime_deps}\")
            endif ()
        endif ()
    ")
endif ()


enable_testing()

set(GAME_UNIT_TEST_TARGETS)

if (WIN32)
    get_filename_component(TEST_PYTHONHOME "${Python3_EXECUTABLE}" DIRECTORY)
    set(TEST_PYTHON_RUNTIME_PATH "${TEST_PYTHONHOME}")
    foreach (python_runtime_directory IN LISTS Python3_RUNTIME_LIBRARY_DIRS)
        if (IS_DIRECTORY "${python_runtime_directory}")
            set(TEST_PYTHON_RUNTIME_PATH "${python_runtime_directory}")
            break()
        endif ()
    endforeach ()
    if (DEFINED _VCPKG_INSTALLED_DIR AND DEFINED VCPKG_TARGET_TRIPLET)
        set(TEST_RUNTIME_PATH "${_VCPKG_INSTALLED_DIR}/${VCPKG_TARGET_TRIPLET}/bin")
    endif ()
endif ()

function(add_game_unit_test target_name)
    add_executable(${target_name} ${ARGN})
    if (WIN32)
        target_sources(${target_name} PRIVATE $<TARGET_OBJECTS:game_core_objects>)
    endif ()

    configure_cpp_target(${target_name})
    target_link_libraries(${target_name} PRIVATE
        ${GAME_CORE_LINK_LIBS}
        ${GAME_SDL_EXECUTABLE_LIBS}
    )
    if (NOT WIN32)
        target_link_libraries(${target_name} PRIVATE game_core)
    endif ()

    set(test_name "for_unit_tests.${target_name}")
    if (target_name STREQUAL "monster_balance_unit_tests")
        add_test(NAME "${test_name}"
            COMMAND ${Python3_EXECUTABLE} "${CMAKE_CURRENT_SOURCE_DIR}/scripts/run_monster_balance.py"
                $<TARGET_FILE:${target_name}>
                --diagnostic-output-dir "${CMAKE_CURRENT_SOURCE_DIR}/coverage/test-output/native-role-diagnostics")
    elseif (target_name STREQUAL "map_unit_tests")
        add_test(NAME "${test_name}" COMMAND ${target_name} --without-loader-race)
    else ()
        add_test(NAME "${test_name}" COMMAND ${target_name})
    endif ()
    set_tests_properties("${test_name}" PROPERTIES
        LABELS "for_unit_tests;unit;${target_name}"
        TIMEOUT 60
    )
    if (WIN32)
        if (CMAKE_VERSION VERSION_GREATER_EQUAL 3.22)
            if (TEST_RUNTIME_PATH)
                set_tests_properties("${test_name}" PROPERTIES
                    ENVIRONMENT "PYTHONHOME=${TEST_PYTHONHOME}"
                    ENVIRONMENT_MODIFICATION "PATH=path_list_prepend:${TEST_RUNTIME_PATH}"
                )
                set_property(TEST "${test_name}" APPEND PROPERTY ENVIRONMENT_MODIFICATION
                    "PATH=path_list_prepend:${TEST_PYTHON_RUNTIME_PATH}")
            else ()
                set_tests_properties("${test_name}" PROPERTIES
                    ENVIRONMENT "PYTHONHOME=${TEST_PYTHONHOME}"
                )
            endif ()
        else ()
            if (TEST_RUNTIME_PATH)
                set_tests_properties("${test_name}" PROPERTIES
                    ENVIRONMENT "PYTHONHOME=${TEST_PYTHONHOME};PATH=${TEST_RUNTIME_PATH}"
                )
            else ()
                set_tests_properties("${test_name}" PROPERTIES
                    ENVIRONMENT "PYTHONHOME=${TEST_PYTHONHOME}"
                )
            endif ()
        endif ()
    endif ()

    set(GAME_UNIT_TEST_TARGETS ${GAME_UNIT_TEST_TARGETS} ${target_name} PARENT_SCOPE)
endfunction()

add_game_unit_test(core_unit_tests tests/unit/test_core.cpp)
add_game_unit_test(controller_unit_tests tests/unit/test_controller.cpp)
add_game_unit_test(allied_combat_unit_tests tests/unit/test_allied_combat.cpp)
add_game_unit_test(simulation_region_unit_tests
    tests/unit/simulation_region_main.cpp
    tests/unit/test_simulation_regions.cpp
)
add_game_unit_test(monster_balance_unit_tests
    tests/unit/test_monster_balance.cpp
)
foreach (target_name allied_combat_unit_tests monster_balance_unit_tests controller_unit_tests)
    target_sources(${target_name} PRIVATE
        src/core/CModuleEntry.cpp
        src/core/CModuleRuntime.cpp
        $<TARGET_OBJECTS:game_binding_objects>
    )
    if (WIN32)
        target_compile_definitions(${target_name} PRIVATE GAME_CORE_BUILD)
    endif ()
endforeach ()
target_compile_definitions(controller_unit_tests PRIVATE
    GAME_CONTROLLER_TEST_RESOURCE_ROOT="${CMAKE_CURRENT_BINARY_DIR}"
)
target_compile_definitions(allied_combat_unit_tests PRIVATE
    GAME_ALLIED_COMBAT_TEST_RESOURCE_ROOT="${CMAKE_CURRENT_BINARY_DIR}"
)
target_compile_definitions(monster_balance_unit_tests PRIVATE
    GAME_MONSTER_BALANCE_TEST_RESOURCE_ROOT="${CMAKE_CURRENT_BINARY_DIR}"
)
add_test(NAME for_unit_tests.octobogz_hunt_balance COMMAND monster_balance_unit_tests --hunt-route)
set_tests_properties(for_unit_tests.octobogz_hunt_balance PROPERTIES
    LABELS "for_unit_tests;unit;monster_balance_unit_tests"
    TIMEOUT 60
)
if (WIN32)
    get_test_property(for_unit_tests.monster_balance_unit_tests ENVIRONMENT HUNT_TEST_ENVIRONMENT)
    if (HUNT_TEST_ENVIRONMENT)
        set_tests_properties(for_unit_tests.octobogz_hunt_balance PROPERTIES ENVIRONMENT "${HUNT_TEST_ENVIRONMENT}")
    endif ()
    get_test_property(for_unit_tests.monster_balance_unit_tests ENVIRONMENT_MODIFICATION HUNT_TEST_ENVIRONMENT_MODIFICATION)
    if (HUNT_TEST_ENVIRONMENT_MODIFICATION)
        set_tests_properties(for_unit_tests.octobogz_hunt_balance PROPERTIES
            ENVIRONMENT_MODIFICATION "${HUNT_TEST_ENVIRONMENT_MODIFICATION}")
    endif ()
endif ()
add_game_unit_test(navigation_search_unit_tests tests/unit/test_navigation_search.cpp)
add_game_unit_test(navigation_flow_unit_tests tests/unit/test_navigation_flow.cpp)
add_game_unit_test(navigation_preview_unit_tests tests/unit/test_navigation_preview.cpp)
add_game_unit_test(navigation_snapshot_unit_tests tests/unit/test_navigation_snapshot.cpp)
set_tests_properties(for_unit_tests.navigation_search_unit_tests
    for_unit_tests.navigation_flow_unit_tests for_unit_tests.navigation_preview_unit_tests
    for_unit_tests.navigation_snapshot_unit_tests PROPERTIES LABELS "for_unit_tests;unit;navigation;performance")
add_game_unit_test(gui_unit_tests tests/unit/test_gui.cpp)
add_game_unit_test(ui_management_unit_tests tests/unit/test_ui_management.cpp)
add_game_unit_test(ui_navigation_unit_tests tests/unit/test_ui_navigation.cpp)
add_game_unit_test(gui_movement_unit_tests tests/unit/test_gui_movement.cpp)
add_dependencies(gui_movement_unit_tests _game)
add_game_unit_test(ui_frontend_unit_tests tests/unit/test_ui_frontend.cpp)
add_game_unit_test(ui_dialogue_unit_tests tests/unit/test_ui_dialogue.cpp)
add_game_unit_test(ui_foundations_unit_tests tests/unit/test_ui_foundations.cpp)
add_game_unit_test(gui_drag_proxy_unit_tests tests/unit/test_gui_drag_proxy.cpp)
set(GAME_HANDLER_UNIT_TEST_SRC tests/unit/test_handler.cpp)
if (NOT WIN32)
    list(APPEND GAME_HANDLER_UNIT_TEST_SRC src/handler/CScriptHandler.cpp)
endif ()
add_game_unit_test(handler_unit_tests ${GAME_HANDLER_UNIT_TEST_SRC})
target_compile_definitions(handler_unit_tests PRIVATE
    GAME_HANDLER_TEST_PYTHON_ROOT="${CMAKE_CURRENT_BINARY_DIR}")
target_compile_definitions(handler_unit_tests PRIVATE
    GAME_NATIVE_TEST_PROFILE_DIR="${CMAKE_CURRENT_SOURCE_DIR}/coverage/native-test-profiles")
add_game_unit_test(object_unit_tests tests/unit/test_object.cpp)
add_game_unit_test(gameplay_type_registration_unit_tests tests/unit/test_gameplay_type_registration.cpp)

add_executable(native_test_profile_fixture tests/unit/native_test_profile_fixture.cpp)
configure_cpp_target(native_test_profile_fixture)
list(APPEND GAME_UNIT_TEST_TARGETS native_test_profile_fixture)
add_test(NAME "for_unit_tests.native_test_profile_contracts"
    COMMAND ${Python3_EXECUTABLE} "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_native_test_profile.py"
        NativeTestProfileRuntimeTest -v)
set_tests_properties("for_unit_tests.native_test_profile_contracts" PROPERTIES
    LABELS "for_unit_tests;unit;native_test_profile_contracts"
    TIMEOUT 60
    ENVIRONMENT "GAME_NATIVE_TEST_PROFILE_FIXTURE=$<TARGET_FILE:native_test_profile_fixture>"
)

add_library(random_map_test_objects OBJECT
    tests/unit/test_random_map_optimizations.cpp
    tests/unit/test_tile_recipes.cpp
    tests/unit/test_generated_names.cpp
)
configure_cpp_target(random_map_test_objects)
target_link_libraries(random_map_test_objects PRIVATE ${GAME_CORE_LINK_LIBS} ${GAME_SDL_EXECUTABLE_LIBS})
if (NOT WIN32)
    target_link_libraries(random_map_test_objects PRIVATE game_core)
endif ()

add_executable(performance_guard_tests
    tests/unit/test_performance.cpp
    tests/unit/test_pathfinder_performance.cpp
    tests/unit/test_engine_hotspot_performance.cpp
    tests/unit/test_serialization_performance.cpp
    tests/unit/test_render_context_performance.cpp
    tests/unit/test_simulation_regions.cpp
    $<TARGET_OBJECTS:random_map_test_objects>
)
if (WIN32)
    target_sources(performance_guard_tests PRIVATE $<TARGET_OBJECTS:game_core_objects>)
endif ()
configure_cpp_target(performance_guard_tests)
target_link_libraries(performance_guard_tests PRIVATE
    ${GAME_CORE_LINK_LIBS}
    ${GAME_SDL_EXECUTABLE_LIBS}
)
if (NOT WIN32)
    target_link_libraries(performance_guard_tests PRIVATE game_core)
endif ()
add_test(NAME "performance.performance_guard_tests" COMMAND performance_guard_tests)
set_tests_properties("performance.performance_guard_tests" PROPERTIES
    LABELS "performance;performance_guard_tests"
    TIMEOUT 20
)
if (WIN32)
    if (CMAKE_VERSION VERSION_GREATER_EQUAL 3.22)
        if (TEST_RUNTIME_PATH)
            set_tests_properties("performance.performance_guard_tests" PROPERTIES
                ENVIRONMENT "PYTHONHOME=${TEST_PYTHONHOME}"
                ENVIRONMENT_MODIFICATION "PATH=path_list_prepend:${TEST_RUNTIME_PATH}"
            )
            set_property(TEST "performance.performance_guard_tests" APPEND PROPERTY ENVIRONMENT_MODIFICATION
                "PATH=path_list_prepend:${TEST_PYTHON_RUNTIME_PATH}")
        else ()
            set_tests_properties("performance.performance_guard_tests" PROPERTIES
                ENVIRONMENT "PYTHONHOME=${TEST_PYTHONHOME}"
            )
        endif ()
    else ()
        if (TEST_RUNTIME_PATH)
            set_tests_properties("performance.performance_guard_tests" PROPERTIES
                ENVIRONMENT "PYTHONHOME=${TEST_PYTHONHOME};PATH=${TEST_RUNTIME_PATH}"
            )
        else ()
            set_tests_properties("performance.performance_guard_tests" PROPERTIES
                ENVIRONMENT "PYTHONHOME=${TEST_PYTHONHOME}"
            )
        endif ()
    endif ()
endif ()
add_game_unit_test(vstd_unit_tests tests/unit/test_vstd.cpp)
add_game_unit_test(random_dungeon_unit_tests tests/unit/test_random_dungeon.cpp)
add_game_unit_test(random_map_optimization_tests
    tests/unit/random_map_optimization_main.cpp
    $<TARGET_OBJECTS:random_map_test_objects>
)
if (CMAKE_SYSTEM_NAME STREQUAL "Linux")
    add_game_unit_test(map_unit_tests tests/unit/test_map.cpp)
    add_test(NAME for_unit_tests.map_loader_race_unit_tests
        COMMAND map_unit_tests --loader-race-only)
    set_tests_properties(for_unit_tests.map_loader_race_unit_tests PROPERTIES
        LABELS "for_unit_tests;unit;map_unit_tests"
        TIMEOUT 60)
    target_compile_definitions(map_unit_tests PRIVATE
        GAME_NATIVE_TEST_PROFILE_DIR="${CMAKE_CURRENT_SOURCE_DIR}/coverage/native-test-profiles")
    add_game_unit_test(resource_unit_tests tests/unit/test_resource.cpp)
endif ()

# Isolate every registered engine test, including alternate invocations of the same executable.
get_property(game_runtime_tests DIRECTORY PROPERTY TESTS)
set_property(TEST ${game_runtime_tests} APPEND PROPERTY ENVIRONMENT
    "SDL_VIDEO_DRIVER=dummy" "SDL_AUDIO_DRIVER=dummy" "SDL_RENDER_DRIVER=software")

add_subdirectory(tests/json)
list(APPEND GAME_UNIT_TEST_TARGETS json_parse_regression)
add_dependencies(performance_guard_tests json_parse_regression)

find_package(Boost REQUIRED)
find_package(Threads REQUIRED)
foreach(template_test IN ITEMS vmeta_tests vmeta_regressions vmeta_allocations vutil_regressions vfunctional_tests)
    set(template_target "template_${template_test}")
    add_executable(${template_target} "${GAME_VSTD_SOURCE_DIR}/tests/${template_test}.cpp")
    configure_cpp_target(${template_target})
    target_link_libraries(${template_target} PRIVATE Boost::headers Threads::Threads)
    if (CMAKE_CXX_COMPILER_FRONTEND_VARIANT STREQUAL "MSVC")
        target_compile_options(${template_target} PRIVATE /UNDEBUG)
    else ()
        target_compile_options(${template_target} PRIVATE -UNDEBUG)
    endif ()
    add_test(NAME "for_unit_tests.${template_target}" COMMAND ${template_target})
    set_tests_properties("for_unit_tests.${template_target}" PROPERTIES
        LABELS "for_unit_tests;unit;templates"
        TIMEOUT 60
    )
    list(APPEND GAME_UNIT_TEST_TARGETS ${template_target})
endforeach()
set_property(TEST for_unit_tests.template_vmeta_allocations APPEND PROPERTY LABELS performance)
add_dependencies(performance_guard_tests template_vmeta_allocations)

add_custom_target(for_unit_tests DEPENDS ${GAME_UNIT_TEST_TARGETS})

if (GAME_ENABLE_PCH)
    file(GENERATE OUTPUT "${CMAKE_CURRENT_BINARY_DIR}/game_test_pch.cpp"
        CONTENT "// Generated precompiled-header anchor.\n")
    add_library(game_test_pch OBJECT "${CMAKE_CURRENT_BINARY_DIR}/game_test_pch.cpp")
    configure_cpp_target(game_test_pch)
    target_link_libraries(game_test_pch PRIVATE ${GAME_CORE_LINK_LIBS} ${GAME_SDL_EXECUTABLE_LIBS})
    if (NOT WIN32)
        target_link_libraries(game_test_pch PRIVATE game_core)
    endif ()
    target_precompile_headers(game_test_pch PRIVATE "${CMAKE_SOURCE_DIR}/src/core/CGlobal.h")
    foreach (test_target IN LISTS GAME_UNIT_TEST_TARGETS)
        configure_test_pch(${test_target} game_test_pch)
    endforeach ()
    configure_test_pch(performance_guard_tests game_test_pch)
    configure_test_pch(random_map_test_objects game_test_pch)
endif ()

if (WIN32)
    set(CPACK_STRIP_FILES _game.pyd)
else ()
    set(CPACK_STRIP_FILES _game.so)
endif ()

include(CPack)
