# SDL3 migration: render context

This standalone test builds the production `CRenderContext.cpp` directly against native SDL3 (3.2 or newer). The main game, Python extension, SDL2 dependencies, and existing tests remain unchanged in their dependency selection. Never link the SDL2 and SDL3 variants into the same process.

With the SDL3, SDL3_image and SDL3_ttf development packages available:

```sh
cmake -S tests/sdl3 -B cmake-build-sdl3-render -DCMAKE_BUILD_TYPE=Release
cmake --build cmake-build-sdl3-render --config Release
ctest --test-dir cmake-build-sdl3-render -C Release --output-on-failure
```

Set `CMAKE_PREFIX_PATH` or `SDL3_DIR` if SDL3 is installed in a nonstandard prefix.

The test uses the software renderer and a surface, not a desktop window. It exercises texture subrects, clipping and clip restoration, rotated/flipped copies, negative destination sizes, invalid requests, failure accounting, and pixel output. The SDL3-only target uses SDL logging rather than the engine's vstd logger.

Next: migrate SDL initialization and result handling, resource ownership, texture loading and font rendering, event/coordinate mapping, timing, and platform-specific dependencies. Switch the full game to SDL3 only after native, Python, packaging and UI regression checks pass.

The runtime regression now also exercises the shared checked-call implementation, repeated video initialization,
window/renderer RAII, minimum window size, surface ownership and rejection of invalid window dimensions.

Phase 3 compiles the production CTextureUtil and image loader against SDL3_image. Tests cover PNG round trips,
packed pixel formats, connected-corner alpha masks, partial alpha, nearest sampling and prescale eligibility.
SDL3 sprite textures explicitly use nearest filtering to preserve the original SDL2 default. A render target or
logical presentation disables the prescale fast path until equivalence is established.

Phase 4 uses the actual game font files and the production text adapter to test UTF-8 (including Polish diacritics),
wrapped and unwrapped rasterization, font and surface lifetime, texture dimensions and real rendered pixels.
The existing manager retains its texture and font caches, including the 512/24 entry limits and 4096-byte text bound.
SDL_ttf initialization is process-scoped and idempotent, as is SDL video initialization. Tests explicitly quit it after
all fonts have been closed. The SDL3_ttf build is pinned to release 3.2.2's exact commit, with HarfBuzz enabled.

Phase 5 tests the production native input adapter: keyboard remapping, modifiers, UTF-8 input, fractional coordinates,
render-coordinate conversion, wheel ticks, foreign window rejection and window-scoped text-input leases. Synthetic events
with window ID zero retain their existing render-coordinate semantics. Game GUI consumers use the SDL3 event names with
SDL2 aliases during the transition. The existing vstd event pump and Python ctypes event injection are not yet ported.

Phase 6 moves notification and hover timeouts to a 64-bit monotonic clock independent of SDL's tick width. The clock
regression exercises the 2^32 millisecond boundary and the exact expiry threshold, and can also be compiled standalone
without an SDL SDK. The companion vstd SDL3 event-loop PR is https://github.com/lisu188/vstd/pull/44; the game submodule
pointer and the existing signed int frame callback ABI remain unchanged pending integration validation.

Phase 7 shares native integer-rectangle adapters for drawing and clipping, ports minimap and path-dump surfaces, and
preserves the Python screenshot tuple (RGBA bytes, width, height). SDL3 returns the actual readback surface size
(the current viewport or requested intersection), with tightly packed RGBA rows regardless of source pitch.
SDL2 retains its previous readback dimensions. Native tests exercise filled and outlined rectangles, nested clips,
padded rows, RGB-to-RGBA conversion, subregion and viewport capture, and invalid input.

## Experimental desktop build

Phase 8 adds an opt-in desktop build of the actual game and Python extension with shared SDL3 libraries. SDL2 remains
the default. Android still uses SDL2. Use a fresh build directory and install shared SDL3 (at least 3.2.12),
SDL3_image and SDL3_ttf development packages, together with the existing C++26 toolchain and Python dependencies.
Until the companion vstd change is merged, use its exact reviewed test revision in a separate checkout:

```sh
git clone https://github.com/lisu188/vstd.git /tmp/nouraajd-vstd-sdl3
git -C /tmp/nouraajd-vstd-sdl3 checkout --detach 9f1ba50388ef8b8b293ccb9e28f9bbeb92b69f19
cmake -S . -B cmake-build-sdl3-desktop -G Ninja -DCMAKE_BUILD_TYPE=Release -DGAME_USE_SDL3=ON -DGAME_VSTD_SOURCE_DIR=/tmp/nouraajd-vstd-sdl3
cmake --build cmake-build-sdl3-desktop --target _game --parallel 2
PYTHONPATH=cmake-build-sdl3-desktop:res python -c "import _game; assert _game.SDL_MAJOR_VERSION == 3; import game"
```

Set CMAKE_PREFIX_PATH for a nonstandard shared SDL3 SDK installation. On Windows, use the existing supported
clang-cl toolchain with the vcpkg CMake toolchain in a new build directory. GAME_USE_SDL3 automatically selects
cmake/vcpkg-sdl3/vcpkg.json (the existing baseline provides SDL3, PNG and HarfBuzz support). Use a dynamic
vcpkg triplet; SDL2 packaging and Android manifests remain unchanged.
The experimental desktop CI builds _game, checks dynamic linkage and imports the actual extension. Existing
native tests and Python ctypes event injection still need an SDL3 port; this build path is not a release qualification.
