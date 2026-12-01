from __future__ import annotations

import sys

import pytest

from ascii_visualizer import ansi
from ascii_visualizer.decode import DecodeError, check_ffmpeg_available
from ascii_visualizer.keyboard import Keyboard


class _FakeMsvcrt:
    """Like the real one, kbhit() doesn't see the second half of an extended
    key once getwch() has returned the first."""

    def __init__(self, seq):
        self._items = list(seq)
        self._held_back = False

    def kbhit(self):
        return bool(self._items) and not self._held_back

    def getwch(self):
        ch = self._items.pop(0)
        self._held_back = not self._held_back and ch in ("\x00", "\xe0")
        return ch


def test_windows_msvcrt_keyboard_mapping():
    fake = _FakeMsvcrt(["\xe0", "H", "\xe0", "P", "\xe0", "I", "\xe0", "Q", "\r", "\x1b", " "])
    with Keyboard(win_msvcrt=fake) as kb:
        assert kb.read_key() == "up"
        assert kb.read_key() == "down"
        assert kb.read_key() == "pageup"
        assert kb.read_key() == "pagedown"
        assert kb.read_key() == "enter"
        assert kb.read_key() == "esc"
        assert kb.read_key() == " "
        assert kb.read_key() is None


@pytest.fixture
def press():
    """Type into this process's real console input buffer, so the real
    msvcrt reads the keys. A fake can't stand in for it: the C runtime's
    kbhit() and getwch() disagree about what is still waiting."""
    import ctypes
    from ctypes import wintypes

    class KeyEvent(ctypes.Structure):
        _fields_ = (
            ("bKeyDown", wintypes.BOOL),
            ("wRepeatCount", wintypes.WORD),
            ("wVirtualKeyCode", wintypes.WORD),
            ("wVirtualScanCode", wintypes.WORD),
            ("uChar", wintypes.WCHAR),
            ("dwControlKeyState", wintypes.DWORD),
        )

    class InputRecord(ctypes.Structure):
        _fields_ = (("EventType", wintypes.WORD), ("Event", KeyEvent))

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CreateFileW.argtypes = (
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    )
    kernel32.WriteConsoleInputW.argtypes = (
        wintypes.HANDLE, ctypes.POINTER(InputRecord), wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    )
    kernel32.FlushConsoleInputBuffer.argtypes = (wintypes.HANDLE,)
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)

    def open_console_input():
        # GENERIC_READ | GENERIC_WRITE, shared read/write, OPEN_EXISTING
        return kernel32.CreateFileW("CONIN$", 0xC0000000, 3, None, 3, 0, None)

    invalid = wintypes.HANDLE(-1).value
    handle = open_console_input()
    if handle == invalid:  # no console attached yet
        kernel32.AllocConsole()
        handle = open_console_input()
    assert handle != invalid, ctypes.WinError(ctypes.get_last_error())

    def _press(*keys):
        """Each key is (virtual key, scan code, character); extended keys
        such as the arrows have no character."""
        records = []
        for vk, scan, char in keys:
            state = 0 if char != "\x00" else 0x0100  # ENHANCED_KEY
            for down in (True, False):
                records.append(InputRecord(1, KeyEvent(down, 1, vk, scan, char, state)))
        written = wintypes.DWORD()
        array = (InputRecord * len(records))(*records)
        assert kernel32.WriteConsoleInputW(handle, array, len(records), ctypes.byref(written))
        assert written.value == len(records)

    kernel32.FlushConsoleInputBuffer(handle)
    yield _press
    kernel32.FlushConsoleInputBuffer(handle)
    kernel32.CloseHandle(handle)


@pytest.mark.skipif(sys.platform != "win32", reason="needs the Windows console and msvcrt")
def test_real_console_navigation_keys_are_decoded(press):
    import msvcrt

    keys = {
        "up": (0x26, 0x48),
        "down": (0x28, 0x50),
        "left": (0x25, 0x4B),
        "right": (0x27, 0x4D),
        "home": (0x24, 0x47),
        "end": (0x23, 0x4F),
        "pageup": (0x21, 0x49),
        "pagedown": (0x22, 0x51),
    }
    kb = Keyboard(win_msvcrt=msvcrt)
    got = {}
    for name, (vk, scan) in keys.items():
        press((vk, scan, "\x00"))  # one press at a time, nothing queued behind it
        got[name] = list(iter(kb.read_key, None))

    assert got == {name: [name] for name in keys}


@pytest.mark.skipif(sys.platform != "win32", reason="needs the Windows console and msvcrt")
def test_real_console_burst_is_returned_in_order(press):
    import msvcrt

    press((0x4E, 0x31, "n"), (0x28, 0x50, "\x00"), (0x0D, 0x1C, "\r"), (0x26, 0x48, "\x00"))

    kb = Keyboard(win_msvcrt=msvcrt)
    assert list(iter(kb.read_key, None)) == ["n", "down", "enter", "up"]


def test_enable_vt_console_safe_everywhere():
    ansi.enable_vt_console()


def test_win32_ffmpeg_hint(monkeypatch):
    import shutil

    from ascii_visualizer import decode

    monkeypatch.setattr(decode.sys, "platform", "win32")
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    with pytest.raises(DecodeError, match=r"winget install Gyan\.FFmpeg"):
        check_ffmpeg_available()
