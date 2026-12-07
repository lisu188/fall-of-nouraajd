cmake_minimum_required(VERSION 3.20)
project(game_sdl3_render_context_tests LANGUAGES CXX)

find_package(SDL3 3.2 CONFIG REQUIRED)

add_executable(sdl3_render_context_tests
    test_render_context.cpp
    ../../src/gui/CRenderContext.cpp
)
target_compile_features(sdl3_render_context_tests PRIVATE cxx_std_17)
target_compile_definitions(sdl3_render_context_tests PRIVATE GAME_NATIVE_SDL3_RENDER_CONTEXT)
target_include_directories(sdl3_render_context_tests PRIVATE ../../src)
target_link_libraries(sdl3_render_context_tests PRIVATE SDL3::SDL3)

enable_testing()
add_test(NAME sdl3.render_context COMMAND sdl3_render_context_tests)
set_tests_properties(sdl3.render_context PROPERTIES ENVIRONMENT "SDL_VIDEO_DRIVER=dummy" TIMEOUT 30)

add_executable(sdl3_runtime_tests test_runtime.cpp)
target_compile_features(sdl3_runtime_tests PRIVATE cxx_std_20)
target_compile_definitions(sdl3_runtime_tests PRIVATE GAME_NATIVE_SDL3_RENDER_CONTEXT)
target_include_directories(sdl3_runtime_tests PRIVATE ../../src)
target_link_libraries(sdl3_runtime_tests PRIVATE SDL3::SDL3)
add_test(NAME sdl3.runtime COMMAND sdl3_runtime_tests)
set_tests_properties(sdl3.runtime PROPERTIES ENVIRONMENT "SDL_VIDEO_DRIVER=dummy;SDL_RENDER_DRIVER=software" TIMEOUT 30)

find_package(SDL3_image 3.2 CONFIG REQUIRED)
add_executable(sdl3_texture_tests test_texture.cpp ../../src/gui/CTextureUtil.cpp)
target_compile_features(sdl3_texture_tests PRIVATE cxx_std_20)
target_compile_definitions(sdl3_texture_tests PRIVATE GAME_NATIVE_SDL3_RENDER_CONTEXT)
target_include_directories(sdl3_texture_tests PRIVATE ../../src)
target_link_libraries(sdl3_texture_tests PRIVATE SDL3::SDL3 SDL3_image::SDL3_image)
add_test(NAME sdl3.texture COMMAND sdl3_texture_tests)
set_tests_properties(sdl3.texture PROPERTIES ENVIRONMENT "SDL_VIDEO_DRIVER=dummy;SDL_RENDER_DRIVER=software" TIMEOUT 30)

find_package(SDL3_ttf 3.2 CONFIG REQUIRED)
add_executable(sdl3_text_tests test_text.cpp ../../src/gui/CRenderContext.cpp)
target_compile_features(sdl3_text_tests PRIVATE cxx_std_20)
target_compile_definitions(sdl3_text_tests PRIVATE GAME_NATIVE_SDL3_RENDER_CONTEXT)
target_include_directories(sdl3_text_tests PRIVATE ../../src)
target_link_libraries(sdl3_text_tests PRIVATE SDL3::SDL3 SDL3_ttf::SDL3_ttf)
add_test(NAME sdl3.text COMMAND sdl3_text_tests "${CMAKE_CURRENT_SOURCE_DIR}/../../res/fonts")
set_tests_properties(sdl3.text PROPERTIES ENVIRONMENT "SDL_VIDEO_DRIVER=dummy;SDL_RENDER_DRIVER=software" TIMEOUT 30)

add_executable(sdl3_input_tests test_input.cpp)
target_compile_features(sdl3_input_tests PRIVATE cxx_std_20)
target_compile_definitions(sdl3_input_tests PRIVATE GAME_NATIVE_SDL3_RENDER_CONTEXT)
target_include_directories(sdl3_input_tests PRIVATE ../../src)
target_link_libraries(sdl3_input_tests PRIVATE SDL3::SDL3)
add_test(NAME sdl3.input COMMAND sdl3_input_tests)
set_tests_properties(sdl3.input PROPERTIES ENVIRONMENT "SDL_VIDEO_DRIVER=dummy;SDL_RENDER_DRIVER=software" TIMEOUT 30)

add_executable(game_monotonic_clock_tests test_clock.cpp)
target_compile_features(game_monotonic_clock_tests PRIVATE cxx_std_17)
target_include_directories(game_monotonic_clock_tests PRIVATE ../../src)
add_test(NAME game.monotonic_clock COMMAND game_monotonic_clock_tests)
set_tests_properties(game.monotonic_clock PROPERTIES TIMEOUT 5)
