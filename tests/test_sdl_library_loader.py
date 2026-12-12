import ctypes
import ctypes.util
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import test as game_tests
import sdl_runtime


class SdlLibraryLoaderTest(unittest.TestCase):
    def setUp(self):
        resolver = getattr(game_tests, "resolveSdlLibraryName", None)
        if resolver is not None:
            resolver.cache_clear()
            self.addCleanup(resolver.cache_clear)

    def test_repeated_loads_resolve_once_and_return_fresh_wrappers(self):
        def loadLibrary(name):
            if name == "discovered-sdl":
                return object()
            raise OSError(name)

        with patch.object(ctypes, "CDLL", side_effect=loadLibrary), patch.object(
            ctypes.util, "find_library", return_value="discovered-sdl"
        ) as discover:
            libraries = [game_tests.load_sdl_library() for _ in range(40)]
        self.assertEqual(1, discover.call_count)
        self.assertEqual(40, len({id(library) for library in libraries}))

    def test_active_build_config_precedes_system_library_and_invalidates_resolution(self):
        build_path = Path("active-build")
        release = str(build_path / "Release" / "SDL3.dll")
        debug = str(build_path / "Debug" / "SDL3.dll")

        def loadLibrary(name):
            if name in {release, debug, "system-sdl"}:
                return name
            raise OSError(name)

        with patch.object(game_tests, "build_dir", build_path), patch.object(
            ctypes, "CDLL", side_effect=loadLibrary
        ), patch.object(ctypes.util, "find_library", return_value="system-sdl") as discover:
            with patch.object(game_tests, "extension_dirs", [build_path / "Release"]):
                self.assertEqual(release, game_tests.load_sdl_library())
            with patch.object(game_tests, "extension_dirs", [build_path / "Debug"]):
                self.assertEqual(debug, game_tests.load_sdl_library())
        discover.assert_not_called()

    def test_known_linux_soname_avoids_compiler_based_discovery(self):
        def loadLibrary(name):
            if name == "libSDL3.so.0":
                return name
            raise OSError(name)

        with patch.object(ctypes, "CDLL", side_effect=loadLibrary), patch.object(
            ctypes.util, "find_library", return_value=None
        ) as discover:
            self.assertEqual("libSDL3.so.0", game_tests.load_sdl_library())
        discover.assert_not_called()

    def test_failed_resolution_can_be_retried(self):
        with patch.object(ctypes, "CDLL", side_effect=OSError), patch.object(
            ctypes.util, "find_library", return_value=None
        ):
            with self.assertRaisesRegex(AssertionError, "Could not load SDL3"):
                game_tests.load_sdl_library()
        with patch.object(ctypes, "CDLL", return_value="available"):
            self.assertEqual("available", game_tests.load_sdl_library())


class SdlEventAbiTest(unittest.TestCase):
    def test_native_event_layout(self):
        self.assertEqual(128, ctypes.sizeof(sdl_runtime.Event))
        self.assertEqual(8, sdl_runtime.CommonEvent.timestamp.offset)
        self.assertEqual(28, sdl_runtime.KeyboardEvent.key.offset)
        self.assertEqual(36, sdl_runtime.KeyboardEvent.down.offset)
        self.assertEqual(28, sdl_runtime.MouseButtonEvent.x.offset)
        self.assertEqual(28, sdl_runtime.MouseMotionEvent.x.offset)
        self.assertEqual(20, sdl_runtime.WindowEvent.data1.offset)
        expected_offset = 24 if ctypes.sizeof(ctypes.c_void_p) == 8 else 20
        self.assertEqual(expected_offset, sdl_runtime.TextInputEvent.text.offset)

    def test_text_event_buffer_retained_until_consumed(self):
        sdl = Mock()
        sdl.SDL_PushEvent.return_value = True
        sdl.SDL_HasEvent.return_value = True
        self.addCleanup(sdl_runtime._pending_text.clear)
        sdl_runtime.queue_text(sdl, "Zażółć", 42)
        event, encoded = sdl_runtime._pending_text[-1]
        self.assertEqual(0x303, event.text.type)
        self.assertEqual(42, event.text.windowID)
        self.assertEqual("Zażółć".encode("utf-8"), encoded)
        self.assertEqual(encoded, event.text.text)
        self.assertIs(ctypes.c_bool, sdl.SDL_PushEvent.restype)
        sdl_runtime.release_consumed_text(sdl)
        self.assertTrue(sdl_runtime._pending_text)
        sdl.SDL_HasEvent.return_value = False
        sdl_runtime.release_consumed_text(sdl)
        self.assertFalse(sdl_runtime._pending_text)


if __name__ == "__main__":
    unittest.main()
