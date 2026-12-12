# direct inputs
# source to this solution and code:
# http://stackoverflow.com/questions/14489013/simulate-python-keypresses-for-controlling-a-game
# http://www.gamespp.com/directx/directInputKeyboardScanCodes.html

import ctypes
import json
import time
import platform
from typing import final

from pynput.keyboard import Controller, Key, KeyCode  # pyright: ignore[reportMissingModuleSource]
from pynput.mouse import Button, Controller as MouseController  # pyright: ignore[reportMissingModuleSource]

from .Config import get_asset_path
from .Logger import log

SendInput = ctypes.windll.user32.SendInput if 'windll' in dir(ctypes) else None
pynput_keyboard = Controller()
pynput_mouse = MouseController()

MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_XDOWN = 0x0080
MOUSEEVENTF_XUP = 0x0100
MOUSEEVENTF_WHEEL = 0x0800
XBUTTON1 = 0x0001
XBUTTON2 = 0x0002
WHEEL_DELTA = 120


with open(get_asset_path("keymap_character_aliases.json"), encoding="utf-8") as file:
    KEY_CHARACTER_ALIASES: dict[str, str] = json.load(file)["characters"]


def _windows_user32():
    if platform.system() != "Windows" or not hasattr(ctypes, "windll"):
        raise RuntimeError("Layout-aware keyboard input is only supported on Windows.")
    return ctypes.windll.user32


def _format_hkl(layout: int) -> str:
    return f"0x{layout & 0xFFFFFFFF:08x}"


def _get_loaded_keyboard_layouts(user32) -> list[int]:
    """Return keyboard layout handles already loaded in the user's Windows session."""
    user32.GetKeyboardLayout.argtypes = [ctypes.c_uint]
    user32.GetKeyboardLayout.restype = ctypes.c_void_p
    user32.GetKeyboardLayoutList.argtypes = [
        ctypes.c_int,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    user32.GetKeyboardLayoutList.restype = ctypes.c_int

    layouts: list[int] = []
    active_layout = user32.GetKeyboardLayout(0)
    if active_layout:
        layouts.append(int(active_layout))

    count = user32.GetKeyboardLayoutList(0, None)
    if count > 0:
        buffer = (ctypes.c_void_p * count)()
        actual_count = user32.GetKeyboardLayoutList(count, buffer)
        if actual_count > 0:
            for layout in buffer[:actual_count]:
                if layout:
                    layout_int = int(layout)
                    if layout_int not in layouts:
                        layouts.append(layout_int)

    return layouts


def load_keyboard_layout(locale_name: str) -> int:
    """Retrieve an already-loaded Windows keyboard layout for the .binds locale."""
    user32 = _windows_user32()
    locale_name_to_lcid = ctypes.windll.kernel32.LocaleNameToLCID
    locale_name_to_lcid.argtypes = [ctypes.c_wchar_p, ctypes.c_uint]
    locale_name_to_lcid.restype = ctypes.c_uint
    locale_id = locale_name_to_lcid(locale_name, 0)

    loaded_layouts = _get_loaded_keyboard_layouts(user32)
    if not loaded_layouts:
        if not locale_id:
            raise ValueError(f"Unknown keyboard layout locale {locale_name!r}.")
        raise ValueError(f"Unable to retrieve a loaded keyboard layout for {locale_name!r}.")

    if locale_id:
        expected_lang_id = locale_id & 0xFFFF

        for layout in loaded_layouts:
            if (layout & 0xFFFF) == expected_lang_id:
                return layout

        for layout in loaded_layouts:
            if ((layout >> 16) & 0xFFFF) == expected_lang_id:
                return layout

        expected_primary_lang = expected_lang_id & 0x03FF
        for layout in loaded_layouts:
            if (layout & 0x03FF) == expected_primary_lang:
                log(
                    "warn",
                    f"Game keyboard layout {locale_name!r} (LCID 0x{locale_id:08x}) is not loaded; "
                    f"using loaded layout {_format_hkl(layout)} "
                    f"(loaded: {', '.join(_format_hkl(h) for h in loaded_layouts)}).",
                )
                return layout

    fallback_layout = loaded_layouts[0]
    if not locale_id:
        log(
            "warn",
            f"Unknown keyboard layout locale {locale_name!r}; "
            f"falling back to loaded layout {_format_hkl(fallback_layout)} "
            f"(loaded: {', '.join(_format_hkl(h) for h in loaded_layouts)}).",
        )
    else:
        log(
            "warn",
            f"Game keyboard layout {locale_name!r} (LCID 0x{locale_id:08x}) is not loaded; "
            f"falling back to loaded layout {_format_hkl(fallback_layout)} "
            f"(loaded: {', '.join(_format_hkl(h) for h in loaded_layouts)}). "
            "Some layout-dependent keybindings may map to different physical keys.",
        )
    return fallback_layout


def resolve_layout_character(character: str, layout: int) -> int:
    """Resolve a physical scancode in the game's layout, without text-entry modifiers."""
    if len(character) != 1:
        raise ValueError("character must contain exactly one character")
    if not layout:
        raise ValueError("An explicit game keyboard layout is required.")

    user32 = _windows_user32()
    user32.VkKeyScanExW.argtypes = [ctypes.c_wchar, ctypes.c_void_p]
    user32.VkKeyScanExW.restype = ctypes.c_short
    user32.MapVirtualKeyExW.argtypes = [
        ctypes.c_uint,
        ctypes.c_uint,
        ctypes.c_void_p,
    ]
    user32.MapVirtualKeyExW.restype = ctypes.c_uint

    key_info = user32.VkKeyScanExW(character, layout)
    if key_info == -1:
        raise KeyError(f"Unable to resolve character {character!r} for the game layout.")

    virtual_key = key_info & 0xFF
    scan_code = user32.MapVirtualKeyExW(virtual_key, 0, layout)
    if scan_code == 0:
        raise KeyError(
            f"Unable to resolve a scancode for character {character!r} "
            "for the game layout."
        )

    return scan_code


def get_layout_key_character(key_name: str) -> str | None:
    """Decode named keys and literal characters such as Elite's localized Key_* names."""
    character = KEY_CHARACTER_ALIASES.get(key_name)
    if character is not None:
        return character
    if key_name.startswith("Key_"):
        character = key_name.removeprefix("Key_")
        if len(character) == 1 and character.isprintable():
            return character.lower() if "A" <= character <= "Z" else character
    return None


def resolve_layout_key_name(key_name: str, layout: int) -> int:
    """Resolve a supported Elite Dangerous key name using the game's Windows layout."""
    character = get_layout_key_character(key_name)
    if character is None:
        raise ValueError(f"{key_name} is not a layout-dependent key.")
    return resolve_layout_character(character, layout)

WINDOWS_MOUSE_BUTTONS = {
    "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP, 0),
    "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP, 0),
    "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP, 0),
    "x1": (MOUSEEVENTF_XDOWN, MOUSEEVENTF_XUP, XBUTTON1),
    "x2": (MOUSEEVENTF_XDOWN, MOUSEEVENTF_XUP, XBUTTON2),
}

def _to_pynput_key(keyCode: int | str):
    if isinstance(keyCode, int):
        return KeyCode.from_vk(keyCode)
    if keyCode.startswith("Key."):
        return getattr(Key, keyCode.removeprefix("Key."))
    return KeyCode.from_char(keyCode)

# C struct redefinitions

PUL = ctypes.POINTER(ctypes.c_ulong)


@final
class KeyBdInput(ctypes.Structure):
    _fields_ = [("wVk", ctypes.c_ushort),
                ("wScan", ctypes.c_ushort),
                ("dwFlags", ctypes.c_ulong),
                ("time", ctypes.c_ulong),
                ("dwExtraInfo", PUL)]


@final
class HardwareInput(ctypes.Structure):
    _fields_ = [("uMsg", ctypes.c_ulong),
                ("wParamL", ctypes.c_short),
                ("wParamH", ctypes.c_ushort)]


@final
class MouseInput(ctypes.Structure):
    _fields_ = [("dx", ctypes.c_long),
                ("dy", ctypes.c_long),
                ("mouseData", ctypes.c_ulong),
                ("dwFlags", ctypes.c_ulong),
                ("time",ctypes.c_ulong),
                ("dwExtraInfo", PUL)]


@final
class Input_I(ctypes.Union):
    _fields_ = [("ki", KeyBdInput),
                 ("mi", MouseInput),
                 ("hi", HardwareInput)]


@final
class Input(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ulong),
                ("ii", Input_I)]


# Actual Functions

def _send_mouse_input(flags: int, mouse_data: int = 0):
    assert SendInput is not None
    extra = ctypes.c_ulong(0)
    ii_ = Input_I()
    ii_.mi = MouseInput(0, 0, mouse_data, flags, 0, ctypes.pointer(extra))
    x = Input(ctypes.c_ulong(0), ii_)
    SendInput(1, ctypes.pointer(x), ctypes.sizeof(x))

def _get_pynput_mouse_button(button: str):
    pynput_button = getattr(Button, button, None)
    if pynput_button is None:
        raise KeyError(f"Unsupported mouse button {button} on this platform.")
    return pynput_button

def SendUnicodeText(text: str, interval: float = 0.02) -> None:
    if platform.system() != "Windows" or SendInput is None:
        raise RuntimeError("Unicode text input is only supported on Windows.")

    encoded_characters = [character.encode("utf-16-le") for character in text]
    for encoded in encoded_characters:
        units = [int.from_bytes(encoded[index:index + 2], "little") for index in range(0, len(encoded), 2)]
        inputs = (Input * (len(units) * 2))()
        for index, unit in enumerate(units):
            for offset, flags in enumerate((0x0004, 0x0006)):  # KEYEVENTF_UNICODE, with optional KEYEVENTF_KEYUP
                inputs[index * 2 + offset].type = 1
                inputs[index * 2 + offset].ii.ki = KeyBdInput(0, unit, flags, 0, None)

        sent = SendInput(len(inputs), inputs, ctypes.sizeof(Input))
        if sent != len(inputs):
            raise RuntimeError(f"Unable to type text: Windows accepted {sent} of {len(inputs)} Unicode input events.")
        time.sleep(interval)

def PressKey(keyCode: int | str):
    if platform.system() == 'Windows':
        assert SendInput is not None
        assert isinstance(keyCode, int)
        extra = ctypes.c_ulong(0)
        ii_ = Input_I()
        flags = 0x0008  # KEYEVENTF_SCANCODE
        
        # Only apply KEYEVENTF_EXTENDEDKEY to extended keys
        if keyCode > 127:
            flags |= 0x0001  # KEYEVENTF_EXTENDEDKEY
            
        ii_.ki = KeyBdInput(0, keyCode, flags, 0, ctypes.pointer(extra))
        x = Input(ctypes.c_ulong(1), ii_)
        SendInput(1, ctypes.pointer(x), ctypes.sizeof(x))
    else:
        pynput_keyboard.press(_to_pynput_key(keyCode))


def ReleaseKey(keyCode: int | str):
    if platform.system() == 'Windows':
        assert SendInput is not None
        assert isinstance(keyCode, int)
        extra = ctypes.c_ulong(0)
        ii_ = Input_I()
        flags = 0x0008 | 0x0002  # KEYEVENTF_SCANCODE | KEYEVENTF_KEYUP
        
        # Only apply KEYEVENTF_EXTENDEDKEY to extended keys
        if keyCode > 127:
            flags |= 0x0001  # KEYEVENTF_EXTENDEDKEY
            
        ii_.ki = KeyBdInput(0, keyCode, flags, 0, ctypes.pointer(extra))
        x = Input(ctypes.c_ulong(1), ii_)
        SendInput(1, ctypes.pointer(x), ctypes.sizeof(x))
    else:
        pynput_keyboard.release(_to_pynput_key(keyCode))

def PressMouseButton(button: str):
    if platform.system() == 'Windows':
        down_flag, _, mouse_data = WINDOWS_MOUSE_BUTTONS[button]
        _send_mouse_input(down_flag, mouse_data)
    else:
        pynput_mouse.press(_get_pynput_mouse_button(button))

def ReleaseMouseButton(button: str):
    if platform.system() == 'Windows':
        _, up_flag, mouse_data = WINDOWS_MOUSE_BUTTONS[button]
        _send_mouse_input(up_flag, mouse_data)
    else:
        pynput_mouse.release(_get_pynput_mouse_button(button))

def ScrollMouseWheel(clicks: int):
    if platform.system() == 'Windows':
        _send_mouse_input(MOUSEEVENTF_WHEEL, clicks * WHEEL_DELTA)
    else:
        pynput_mouse.scroll(0, clicks)

def PressAndReleaseKey(hexKeyCode: int | str):
    PressKey(hexKeyCode)
    time.sleep(0.1)
    ReleaseKey(hexKeyCode)
    time.sleep(0.5)
