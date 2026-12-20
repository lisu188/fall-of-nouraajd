# Copyright (C) 2026 Andrzej Lis
# SPDX-License-Identifier: GPL-3.0-or-later
"""Native SDL3 event and surface layouts for test and profiling tools."""

import ctypes
import sys


class CommonEvent(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_uint32),
        ("reserved", ctypes.c_uint32),
        ("timestamp", ctypes.c_uint64),
    ]


class KeyboardEvent(CommonEvent):
    _fields_ = [
        ("windowID", ctypes.c_uint32),
        ("which", ctypes.c_uint32),
        ("scancode", ctypes.c_int),
        ("key", ctypes.c_uint32),
        ("mod", ctypes.c_uint16),
        ("raw", ctypes.c_uint16),
        ("down", ctypes.c_bool),
        ("repeat", ctypes.c_bool),
    ]


class MouseButtonEvent(CommonEvent):
    _fields_ = [
        ("windowID", ctypes.c_uint32),
        ("which", ctypes.c_uint32),
        ("button", ctypes.c_uint8),
        ("down", ctypes.c_bool),
        ("clicks", ctypes.c_uint8),
        ("padding", ctypes.c_uint8),
        ("x", ctypes.c_float),
        ("y", ctypes.c_float),
    ]


class MouseMotionEvent(CommonEvent):
    _fields_ = [
        ("windowID", ctypes.c_uint32),
        ("which", ctypes.c_uint32),
        ("state", ctypes.c_uint32),
        ("x", ctypes.c_float),
        ("y", ctypes.c_float),
        ("xrel", ctypes.c_float),
        ("yrel", ctypes.c_float),
    ]


class WindowEvent(CommonEvent):
    _fields_ = [
        ("windowID", ctypes.c_uint32),
        ("data1", ctypes.c_int32),
        ("data2", ctypes.c_int32),
    ]


class TextInputEvent(CommonEvent):
    _fields_ = [
        ("windowID", ctypes.c_uint32),
        ("text", ctypes.c_char_p),
    ]


class Event(ctypes.Union):
    _fields_ = [
        ("type", ctypes.c_uint32),
        ("common", CommonEvent),
        ("key", KeyboardEvent),
        ("button", MouseButtonEvent),
        ("motion", MouseMotionEvent),
        ("window", WindowEvent),
        ("text", TextInputEvent),
        ("padding", ctypes.c_uint8 * 128),
    ]


class Surface(ctypes.Structure):
    _fields_ = [
        ("flags", ctypes.c_uint32),
        ("format", ctypes.c_uint32),
        ("w", ctypes.c_int),
        ("h", ctypes.c_int),
        ("pitch", ctypes.c_int),
        ("pixels", ctypes.c_void_p),
        ("refcount", ctypes.c_int),
        ("reserved", ctypes.c_void_p),
    ]


EVENT_TEXT_INPUT = 0x303
EVENT_WINDOW_RESIZED = 0x206
RGBA32 = 0x16762004 if sys.byteorder == "little" else 0x16462004
_pending_text = []


def queue_text(sdl, text, window_id=0):
    encoded = text.encode("utf-8")
    if b"\0" in encoded:
        raise ValueError("Text input cannot contain NUL")
    event = Event()
    event.text.type = EVENT_TEXT_INPUT
    event.text.windowID = window_id
    event.text.text = encoded
    sdl.SDL_PushEvent.argtypes = [ctypes.POINTER(Event)]
    sdl.SDL_PushEvent.restype = ctypes.c_bool
    if not sdl.SDL_PushEvent(ctypes.byref(event)):
        raise RuntimeError("SDL rejected text input")
    # SDL copies the event structure, not the Python-owned text allocation.
    _pending_text.append((event, encoded))


def release_consumed_text(sdl):
    sdl.SDL_HasEvent.argtypes = [ctypes.c_uint32]
    sdl.SDL_HasEvent.restype = ctypes.c_bool
    if not sdl.SDL_HasEvent(EVENT_TEXT_INPUT):
        _pending_text.clear()


def read_rgba(sdl, renderer):
    sdl.SDL_RenderReadPixels.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    sdl.SDL_RenderReadPixels.restype = ctypes.POINTER(Surface)
    sdl.SDL_ConvertSurface.argtypes = [ctypes.POINTER(Surface), ctypes.c_uint32]
    sdl.SDL_ConvertSurface.restype = ctypes.POINTER(Surface)
    sdl.SDL_DestroySurface.argtypes = [ctypes.POINTER(Surface)]
    sdl.SDL_DestroySurface.restype = None
    sdl.SDL_LockSurface.argtypes = [ctypes.POINTER(Surface)]
    sdl.SDL_LockSurface.restype = ctypes.c_bool
    sdl.SDL_UnlockSurface.argtypes = [ctypes.POINTER(Surface)]
    sdl.SDL_UnlockSurface.restype = None
    captured = sdl.SDL_RenderReadPixels(renderer, None)
    if not captured:
        raise RuntimeError("SDL renderer readback failed")
    converted = None
    try:
        converted = sdl.SDL_ConvertSurface(captured, RGBA32)
        if not converted:
            raise RuntimeError("SDL RGBA conversion failed")
        if not sdl.SDL_LockSurface(converted):
            raise RuntimeError("SDL surface lock failed")
        try:
            surface = converted.contents
            row_bytes = surface.w * 4
            if surface.w <= 0 or surface.h <= 0 or surface.pitch < row_bytes or not surface.pixels:
                raise RuntimeError("Invalid RGBA readback surface")
            data = b"".join(
                ctypes.string_at(surface.pixels + row * surface.pitch, row_bytes) for row in range(surface.h)
            )
            return data, surface.w, surface.h
        finally:
            sdl.SDL_UnlockSurface(converted)
    finally:
        if converted:
            sdl.SDL_DestroySurface(converted)
        sdl.SDL_DestroySurface(captured)
