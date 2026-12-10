cmake_minimum_required(VERSION 3.30)

project(fall_of_nouraajd_android LANGUAGES C CXX)

if (NOT ANDROID)
    message(FATAL_ERROR "android/CMakeLists.txt is only for Android NDK builds")
endif ()

get_filename_component(GAME_REPOSITORY_ROOT "${CMAKE_CURRENT_LIST_DIR}/.." ABSOLUTE)
set(CMAKE_MODULE_PATH "${CMAKE_MODULE_PATH};${GAME_REPOSITORY_ROOT}/cmake")

set(GAME_ANDROID_PYTHON_INCLUDE_DIR "" CACHE PATH "Android CPython include directory")
set(GAME_ANDROID_PYTHON_LIBRARY "" CACHE FILEPATH "Android libpython shared library")
set(GAME_ANDROID_DEPENDENCY_PREFIX "" CACHE PATH "Android target dependency installation prefix")
if (NOT IS_DIRECTORY "${GAME_ANDROID_PYTHON_INCLUDE_DIR}")
    message(FATAL_ERROR "GAME_ANDROID_PYTHON_INCLUDE_DIR must point to prefix/include/python3.*")
endif ()
if (NOT EXISTS "${GAME_ANDROID_PYTHON_LIBRARY}")
    message(FATAL_ERROR "GAME_ANDROID_PYTHON_LIBRARY must point to libpython3.*.so")
endif ()
if (NOT IS_DIRECTORY "${GAME_ANDROID_DEPENDENCY_PREFIX}")
    message(FATAL_ERROR "GAME_ANDROID_DEPENDENCY_PREFIX must point to the Android dependency installation")
endif ()

# The NDK restricts package discovery to target roots, including explicit prefixes.
list(PREPEND CMAKE_PREFIX_PATH "${GAME_ANDROID_DEPENDENCY_PREFIX}")
list(APPEND CMAKE_FIND_ROOT_PATH "${GAME_ANDROID_DEPENDENCY_PREFIX}")

set(CMAKE_MAP_IMPORTED_CONFIG_DEBUG Release)
set(CMAKE_MAP_IMPORTED_CONFIG_RELWITHDEBINFO Release)
set(CMAKE_MAP_IMPORTED_CONFIG_MINSIZEREL Release)

set(PYBIND11_NOPYTHON ON)
find_package(pybind11 CONFIG REQUIRED)
find_package(SDL3 3.2.12 CONFIG REQUIRED COMPONENTS SDL3-shared)
find_package(SDL3_image 3.2 CONFIG REQUIRED COMPONENTS SDL3_image-shared)
find_package(SDL3_ttf 3.2 CONFIG REQUIRED COMPONENTS SDL3_ttf-shared)

add_library(game_android_python SHARED IMPORTED GLOBAL)
set_target_properties(game_android_python PROPERTIES
    IMPORTED_LOCATION "${GAME_ANDROID_PYTHON_LIBRARY}"
    IMPORTED_CONFIGURATIONS RELEASE
    IMPORTED_LOCATION_RELEASE "${GAME_ANDROID_PYTHON_LIBRARY}"
    INTERFACE_INCLUDE_DIRECTORIES "${GAME_ANDROID_PYTHON_INCLUDE_DIR}"
)

add_library(simdjson_android STATIC
    "${GAME_REPOSITORY_ROOT}/third_party/simdjson/simdjson.cpp"
)
target_compile_features(simdjson_android PUBLIC cxx_std_23)
target_include_directories(simdjson_android SYSTEM PUBLIC
    "${GAME_REPOSITORY_ROOT}/third_party/simdjson"
)
set_target_properties(simdjson_android PROPERTIES POSITION_INDEPENDENT_CODE ON)

file(GLOB_RECURSE GAME_ANDROID_SRC CONFIGURE_DEPENDS
    "${GAME_REPOSITORY_ROOT}/src/*.cpp"
    "${GAME_REPOSITORY_ROOT}/src/*.h"
)

set(SDL3_ANDROID_LIBS SDL3::SDL3-shared SDL3_image::SDL3_image-shared SDL3_ttf::SDL3_ttf-shared)

add_library(main SHARED ${GAME_ANDROID_SRC})
target_compile_features(main PRIVATE cxx_std_26)
set_target_properties(main PROPERTIES
    CXX_STANDARD_REQUIRED ON
    CXX_EXTENSIONS OFF
)
target_include_directories(main PRIVATE
    "${GAME_REPOSITORY_ROOT}/src"
    "${GAME_REPOSITORY_ROOT}/vstd"
    "${GAME_REPOSITORY_ROOT}/random-dungeon-generator"
    "${GAME_ANDROID_PYTHON_INCLUDE_DIR}"
)
target_compile_definitions(main PRIVATE
    GAME_CORE_BUILD
    VSTD_USE_SDL3=1
    BOOST_ALLOW_DEPRECATED_HEADERS
    BOOST_BIND_GLOBAL_PLACEHOLDERS
)
target_compile_options(main PRIVATE
    -include cmath
    -Wall
    $<$<CONFIG:Release>:-O3>
    $<$<CONFIG:Debug>:-g3>
)
target_link_libraries(main PRIVATE
    game_android_python
    pybind11::headers
    ${SDL3_ANDROID_LIBS}
    simdjson_android
    ${CMAKE_DL_LIBS}
)
