# Android MVP build

The Android port keeps the existing C++/SDL engine, Python map/quest scripts,
JSON content, and `_game` pybind11 bindings. The Android host builds them into
`libmain.so`, embeds CPython, extracts packaged content into app-private storage,
and calls `game.new()`.

## Current target

- ABI: `arm64-v8a`
- minimum Android API: 28
- orientation: landscape
- Android Gradle Plugin: 9.5.1
- Java: 17
- Android NDK: 29.0.14206865, shared by dependency bootstrap and the Gradle native build
- CMake: 3.31.5, explicitly selected by Gradle (C++26 features require 3.30 or newer)
- game native code: C++26

API 28 matches the API floor used by vcpkg's current tested `arm64-android` triplet. Lower Android versions are not claimed by this MVP until the dependency triplet is explicitly rebuilt/tested for a lower API level.

The Gradle wrapper is not committed yet. AGP 9.5 requires Gradle 9.6.0 or newer.

## Preferred dependency bootstrap

With Android NDK 29.0.14206865 installed, set `ANDROID_NDK_HOME` to that version's directory and run:

```text
bash bootstrap-deps.sh
```

NDK 29 provides the standard C++ stop-token and `std::jthread` support used by the engine thread pool.
The bootstrap checks the selected NDK revision before downloading or building dependencies, and Gradle pins the same
revision for the game build. The engine uses `vstd::move_only_function`, which retains
`std::move_only_function` on supporting standard libraries and supplies a move-only callback implementation
on the NDK libc++ toolchain.

The script pins the Android runtime inputs used by this branch:

- Python 3.14.7 official aarch64 Android embeddable package, verified against Python.org's published SHA-256;
- the exact vcpkg registry commit from the manifest's `builtin-baseline`, with release `2026.05.25` as the fallback
  for manifests without a baseline; `GAME_ANDROID_VCPKG_REF` explicitly overrides the checkout;
- project triplet `triplets/arm64-android-dynamic.cmake`, which keeps API 28 but builds shared libraries so stock SDLActivity can load `libSDL3.so` before `libmain.so`;
- SDL Android Java sources taken directly from the exact SDL3 source tree built by that vcpkg invocation.

The script writes the resulting absolute paths to ignored `android/gradle.properties`.

## Manual external inputs

The build can also be configured manually through Gradle properties or the equivalent environment variables. Copy `gradle.properties.example` to a local `gradle.properties` or export the environment variables.

| Gradle property | Environment variable | Required layout |
| --- | --- | --- |
| `gameAndroidPythonPrefix` | `GAME_ANDROID_PYTHON_PREFIX` | CPython Android release/build `prefix` directory containing `include/python3.*`, `lib/libpython3.*.so`, and `lib/python3.*` |
| `gameAndroidDependencyPrefix` | `GAME_ANDROID_DEPENDENCY_PREFIX` | Dynamic ARM64 Android dependency prefix containing CMake packages and shared libraries for the repository's existing `pybind11`, SDL3, SDL3_image, and SDL3_ttf dependencies |
| `gameAndroidSdlJavaDir` | `GAME_ANDROID_SDL_JAVA_DIR` | SDL3 Android Java source root containing `org/libsdl/app/SDLActivity.java` |

Use SDL Java sources from the same SDL3 version as the native SDL3 library in the dependency prefix. Stock SDLActivity loads `SDL3` and then `main`, so a static-only SDL3 dependency prefix is not compatible with this host configuration.

Official CPython Android distributions are supported by the layout above. The application copies the Python standard library into `files/python/lib/pythonX.Y`. CMake/AGP packages the linked CPython interpreter, SDL3 libraries and NDK shared C++ runtime; Gradle stages only supplemental Python support libraries and other runtime dependencies. Android links the release configuration of imported vcpkg packages for every app variant, so the linked SDL libraries match their staged dependency libraries. The Gradle asset ignore pattern is disabled so underscore-prefixed Python modules and directories are not dropped from the APK.

## Build

Set up the dependencies above, then from `android/` run:

```text
gradle :app:assembleDebug
```

The Gradle build:

1. stages `res/` at `assets/runtime/`;
2. adds root `quest_state.py` to the runtime payload;
3. stages the CPython standard library under `assets/python/lib/pythonX.Y`;
4. stages supplemental CPython JNI libraries and ARM64 shared dependencies, excluding the libraries packaged automatically by CMake/AGP;
5. invokes `android/CMakeLists.txt` to produce `libmain.so`.

At first launch `RuntimeAssets` extracts the packaged Python and game payloads into app-private storage. A marker containing the package version and Android's last package update time avoids repeating extraction for an unchanged installation. Replacing the APK refreshes both payloads even when debug builds share the same version code. The `files/user` directory is intentionally not deleted during upgrades and is the writable resource/save root.

## Native startup

`src/platform/android/CAndroidMain.cpp` performs the Android-specific startup:

1. obtains SDL's app-private internal storage path;
2. configures `CResourcesProvider` with `files/runtime` and `files/user`;
3. supplies `TMPDIR` under private writable storage when Android has not provided one;
4. registers the existing `_game` module as a built-in CPython module;
5. sets an isolated CPython configuration with `files/python` as Python home and lets CPython derive its standard-library and native-module paths from that prefix;
6. prepends only the extracted game runtime to `sys.path`;
7. imports `game` and calls `game.new()`.

Gameplay object factories are registered directly from C++ code in `libmain.so` during game startup. The same in-engine registration is used by desktop builds; there are no separately packaged native plugin libraries.

## First device acceptance gate

Before touch-layout work starts, verify on a physical ARM64 device running Android 9 / API 28 or newer:

- APK installs and launches without linker errors;
- SDLActivity loads the packaged SDL3 and main shared libraries without a Java/native SDL version mismatch;
- runtime extraction completes once and survives restart;
- `_game` imports successfully;
- `game.new()` reaches the existing start menu;
- the built-in C++ gameplay factories are registered;
- Nouraajd loads and renders;
- a tap reaches the existing SDL mouse-event path and moves the player;
- a save is written beneath `files/user/save` and remains loadable after force-stop/relaunch.

Android CI runs the runtime extraction and APK verifier regressions, builds the ARM64 debug APK, checks all packaged native objects for ARM64 ELF headers and resolvable `DT_NEEDED` entries (using the NDK API 28 system-library metadata), rejects duplicate or legacy SDL libraries, verifies the APK signature, and uploads it as an artifact only if verification succeeds. The release workflow enforces the same gate. To run it locally after assembly: `python3 android/verify-apk.py android/app/build/outputs/apk/debug/app-debug.apk` with `ANDROID_NDK_HOME` set. The extraction regression executes the production Java installer against host-side Android API fixtures; it does not boot Android or verify rendering on a device.

Touch thresholds, long-press/right-click mapping, mobile panel geometry, and pause/resume handling are later slices and are not claimed complete by this MVP bootstrap.
