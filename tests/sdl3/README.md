# Native SDL3 regression suite

The game uses SDL3 exclusively. These standalone tests build the production rendering, runtime, surface, font and input
adapters against native SDL3, SDL3_image and SDL3_ttf without linking the Python game module.

```sh
cmake -S tests/sdl3 -B cmake-build-sdl3-render -DCMAKE_BUILD_TYPE=Release
cmake --build cmake-build-sdl3-render --config Release
ctest --test-dir cmake-build-sdl3-render -C Release --output-on-failure
```

The suite uses isolated software rendering. It verifies texture copies, rotations, clipping, resource ownership,
PNG loading, font glyphs and UTF-8, mouse coordinates, keyboard events, text-input leases, timing, packed RGBA readback,
and bounds checks.

For the desktop game, use the normal CMake configuration with shared SDL3 (at least 3.2.12), SDL3_image and SDL3_ttf,
the existing C++26 toolchain, and the checked-out vstd submodule. The root vcpkg manifest contains all Windows
and Android dependencies; on Ubuntu 26.04, configure.sh installs the corresponding development packages.

```sh
git submodule update --init --recursive
./configure.sh
cmake --build cmake-build-gcc15-release --target _game for_unit_tests performance_guard_tests --parallel 2
ctest --test-dir cmake-build-gcc15-release --output-on-failure
PYTHONPATH=cmake-build-gcc15-release:res python -c "import _game; assert _game.SDL_MAJOR_VERSION == 3; import game"
```

The standard build workflow validates the entire game, including Linux, Windows, native tests, Python suites and coverage.
The Android Gradle build uses the matching SDL3 Java activity and native libraries from vcpkg.
