import ctypes
import pytest
from unittest.mock import MagicMock, call
import os
from xml.etree.ElementTree import fromstring
import sys
from types import ModuleType
from src.lib.EDKeys import EDKeys
from src.lib import directinput

AZERTY_SYMBOL_KEYS = {
    "Key_Ampersand": ("&", 0x02, 0),
    "Key_\u00e9": ("\u00e9", 0x03, 0),
    "Key_DoubleQuote": ('"', 0x04, 0),
    "Key_Apostrophe": ("'", 0x05, 0),
    "Key_LeftParenthesis": ("(", 0x06, 0),
    "Key_Minus": ("-", 0x07, 0),
    "Key_\u00e8": ("\u00e8", 0x08, 0),
    "Key_Underline": ("_", 0x09, 0),
    "Key_\u00e7": ("\u00e7", 0x0A, 0),
    "Key_\u00e0": ("\u00e0", 0x0B, 0),
    "Key_Equals": ("=", 0x0D, 0),
    "Key_RightParenthesis": (")", 0x0C, 0),
    "Key_Dollar": ("$", 0x1B, 0),
    "Key_Asterisk": ("*", 0x2B, 0),
    "Key_\u00f9": ("\u00f9", 0x28, 0),
    "Key_Circumflex": ("^", 0x1A, 0),
    "Key_ExclamationPoint": ("!", 0x35, 0),
    "Key_SuperscriptTwo": ("\u00b2", 0x29, 0),
    "Key_\u00a8": ("\u00a8", 0x1A, 1),
    "Key_\u00a3": ("\u00a3", 0x1B, 1),
    "Key_\u00b5": ("\u00b5", 0x2B, 1),
    "Key_%": ("%", 0x28, 1),
    "Key_\u00a7": ("\u00a7", 0x35, 1),
    "Key_Slash": ("/", 0x34, 1),
    "Key_+": ("+", 0x0D, 1),
    "Key_\u00b0": ("\u00b0", 0x0C, 1),
    "Key_Comma": (",", 0x32, 0),
    "Key_SemiColon": (";", 0x33, 0),
    "Key_Colon": (":", 0x34, 0),
    "Key_LessThan": ("<", 0x56, 0),
    "Key_GreaterThan": (">", 0x56, 1),
    "Key_~": ("~", 0x03, 6),
    "Key_#": ("#", 0x04, 6),
    "Key_{": ("{", 0x05, 6),
    "Key_LeftBracket": ("[", 0x06, 6),
    "Key_|": ("|", 0x07, 6),
    "Key_Grave": ("`", 0x08, 6),
    "Key_BackSlash": ("\\", 0x09, 6),
    "Key_@": ("@", 0x0B, 6),
    "Key_RightBracket": ("]", 0x0C, 6),
    "Key_}": ("}", 0x0D, 6),
    "Key_\u20ac": ("\u20ac", 0x12, 6),
    **{f"Key_{digit}": (digit, scan, 1) for scan, digit in enumerate("1234567890", 2)},
}

@pytest.fixture(autouse=True)
def disable_bindings_watcher(monkeypatch):
    """Keep background reloads from racing with per-test layout mocks."""
    monkeypatch.setattr('src.lib.EDKeys.threading.Thread.start', lambda self: None)

# Mock for directinput module
@pytest.fixture
def mock_directinput(monkeypatch):
    """Mock DirectInput related functionality"""
    mock_press = MagicMock()
    mock_release = MagicMock()
    mock_press_mouse = MagicMock()
    mock_release_mouse = MagicMock()
    mock_scroll_mouse = MagicMock()
    
    monkeypatch.setattr('src.lib.EDKeys.PressKey', mock_press)
    monkeypatch.setattr('src.lib.EDKeys.ReleaseKey', mock_release)
    monkeypatch.setattr('src.lib.EDKeys.PressMouseButton', mock_press_mouse)
    monkeypatch.setattr('src.lib.EDKeys.ReleaseMouseButton', mock_release_mouse)
    monkeypatch.setattr('src.lib.EDKeys.ScrollMouseWheel', mock_scroll_mouse)
    
    monkeypatch.setattr('platform.system', lambda: 'Windows')
    monkeypatch.setattr('src.lib.EDKeys.load_keyboard_layout', MagicMock(return_value=0x0409))
    fixed_scancodes = {
        "Key_A": 30,
        "Key_E": 18,
        "Key_G": 34,
        "Key_Q": 16,
    }
    monkeypatch.setattr(
        "src.lib.EDKeys.resolve_layout_key_name",
        lambda key_name, layout: fixed_scancodes[key_name],
    )

    return {
        'PressKey': mock_press,
        'ReleaseKey': mock_release,
        'PressMouseButton': mock_press_mouse,
        'ReleaseMouseButton': mock_release_mouse,
        'ScrollMouseWheel': mock_scroll_mouse,
    }

@pytest.fixture
def binds_file(tmp_path):
    """Create a test binds file with sample keybindings"""
    content = """<?xml version="1.0" encoding="UTF-8" ?>
    <Root>
        <PrimaryFire>
            <Primary Device="Keyboard" Key="Key_Space"/>
		    <Secondary Device="{NoDevice}" Key="" />
        </PrimaryFire>
        <SecondaryFire>
            <Primary Device="Keyboard" Key="Key_A">
                <Modifier Device="Keyboard" Key="Key_LeftShift"/>
            </Primary>
		    <Secondary Device="{NoDevice}" Key="" />
        </SecondaryFire>
        <CycleNextTarget>
            <Primary Device="Keyboard" Key="Key_Q"/>
            <Secondary Device="Keyboard" Key="Key_E"/>
        </CycleNextTarget>
        <HumanoidPrimaryFireButton>
            <Primary Device="Mouse" Key="Mouse_1" />
            <Secondary Device="{NoDevice}" Key="" />
        </HumanoidPrimaryFireButton>
        <HumanoidItemWheelButton_YUp>
            <Primary Device="{NoDevice}" Key="" />
            <Secondary Device="Mouse" Key="Pos_Mouse_ZAxis" />
        </HumanoidItemWheelButton_YUp>
        <KeyboardPrimaryMouseSecondary>
            <Primary Device="Keyboard" Key="Key_Q" />
            <Secondary Device="Mouse" Key="Mouse_2" />
        </KeyboardPrimaryMouseSecondary>
        <MousePrimaryKeyboardSecondary>
            <Primary Device="Mouse" Key="Mouse_2" />
            <Secondary Device="Keyboard" Key="Key_G" />
        </MousePrimaryKeyboardSecondary>
        <InvalidBinding>
            <Primary Device="Keyboard" Key="Key_Invalid"/>
        </InvalidBinding>
    </Root>
    """
    binds_path = tmp_path / "Options" / "Bindings" / "TestBindings.3.0.binds"
    os.makedirs(binds_path.parent)
    binds_path.write_text(content)
    return str(tmp_path)


@pytest.fixture
def azerty_speed_bindings(tmp_path):
    bindings = [
        ("SetSpeedZero", "Key_Minus", "-", 0x36, 7),
        ("SetSpeed25", "Key_\u00e8", "\u00e8", 0x37, 8),
        ("SetSpeed50", "Key_Underline", "_", 0x38, 9),
        ("SetSpeed75", "Key_\u00e7", "\u00e7", 0x39, 10),
        ("SetSpeed100", "Key_\u00e0", "\u00e0", 0x30, 11),
    ]
    content = '<Root><KeyboardLayout>fr-FR</KeyboardLayout>'
    for action, key_name, _, _, _ in bindings:
        content += f"""
        <{action}>
            <Primary Device="Keyboard" Key="{key_name}">
                <Modifier Device="Keyboard" Key="Key_LeftShift" />
            </Primary>
            <Secondary Device="{{NoDevice}}" Key="" />
        </{action}>
        """
    content += "</Root>"
    path = tmp_path / "Options" / "Bindings" / "Custom.4.2.binds"
    path.parent.mkdir(parents=True)
    path.write_text(content, encoding="utf-8")
    return str(tmp_path), bindings


def test_azerty_speed_bindings_load_and_send_on_windows(
    mock_directinput, azerty_speed_bindings, monkeypatch
):
    appdata_path, bindings = azerty_speed_bindings
    user32 = MagicMock()
    virtual_keys = {character: vk for _, _, character, vk, _ in bindings}
    scan_codes = {vk: scan for _, _, _, vk, scan in bindings}
    user32.VkKeyScanExW.side_effect = lambda char, layout: virtual_keys[char]
    user32.MapVirtualKeyExW.side_effect = lambda vk, mode, layout: scan_codes[vk]
    monkeypatch.setattr(directinput, "_windows_user32", lambda: user32)
    monkeypatch.setattr("src.lib.EDKeys.load_keyboard_layout", lambda locale: 0x040C)
    monkeypatch.setattr(
        "src.lib.EDKeys.resolve_layout_key_name", directinput.resolve_layout_key_name
    )
    monkeypatch.setattr("src.lib.EDKeys.sleep", lambda _: None)
    emit_message = MagicMock()
    monkeypatch.setattr("src.lib.EDKeys.emit_message", emit_message)

    keys = EDKeys(appdata_path)

    assert keys.unsupported_keys == []
    assert emit_message.call_args.kwargs["unsupported"] == []
    for action, _, character, vk, scan_code in bindings:
        assert action not in keys.missing_keys
        assert keys.keys[action] == {"key": scan_code, "mods": [42]}
        mock_directinput["PressKey"].reset_mock()
        mock_directinput["ReleaseKey"].reset_mock()

        keys.send(action)

        assert mock_directinput["PressKey"].call_args_list == [call(42), call(scan_code)]
        assert mock_directinput["ReleaseKey"].call_args_list == [call(scan_code), call(42)]
        user32.VkKeyScanExW.assert_any_call(character, 0x040C)
        user32.MapVirtualKeyExW.assert_any_call(vk, 0, 0x040C)


def _mock_windows_loaded_layouts(monkeypatch, locale_id: int, loaded_layouts: list[int], active_layout: int = 0):
    user32 = MagicMock()
    kernel32 = MagicMock()
    kernel32.LocaleNameToLCID.return_value = locale_id
    user32.GetKeyboardLayout.return_value = active_layout

    def get_keyboard_layout_list(count, buffer):
        if count == 0 or buffer is None:
            return len(loaded_layouts)
        copied = min(count, len(loaded_layouts))
        for index in range(copied):
            buffer[index] = loaded_layouts[index]
        return copied

    user32.GetKeyboardLayoutList.side_effect = get_keyboard_layout_list
    monkeypatch.setattr(directinput.platform, "system", lambda: "Windows")
    monkeypatch.setattr(
        directinput.ctypes, "windll", MagicMock(user32=user32, kernel32=kernel32), raising=False
    )
    return user32, kernel32


@pytest.fixture
def native_french_keyboard_layout():
    """Ensure French AZERTY is loaded for native Windows tests, unloading it if we loaded it."""
    if os.name != "nt":
        pytest.skip("Requires native Windows keyboard layout APIs")
    user32 = directinput._windows_user32()
    loaded_before = directinput._get_loaded_keyboard_layouts(user32)
    existing = next((hkl for hkl in loaded_before if (hkl & 0xFFFF) == 0x040C), None)
    if existing is not None:
        yield existing
        return

    user32.LoadKeyboardLayoutW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint]
    user32.LoadKeyboardLayoutW.restype = ctypes.c_void_p
    user32.UnloadKeyboardLayout.argtypes = [ctypes.c_void_p]
    user32.UnloadKeyboardLayout.restype = ctypes.c_bool
    layout = user32.LoadKeyboardLayoutW("0000040c", 0)
    assert layout and (layout & 0xFFFF) == 0x040C
    try:
        yield int(layout)
    finally:
        user32.UnloadKeyboardLayout(layout)


@pytest.mark.skipif(os.name != "nt", reason="Requires native Windows keyboard layout APIs")
def test_azerty_speed_bindings_resolve_with_native_french_layout(
    mock_directinput, azerty_speed_bindings, native_french_keyboard_layout, monkeypatch
):
    appdata_path, bindings = azerty_speed_bindings
    monkeypatch.setattr("src.lib.EDKeys.load_keyboard_layout", directinput.load_keyboard_layout)
    monkeypatch.setattr(
        "src.lib.EDKeys.resolve_layout_key_name", directinput.resolve_layout_key_name
    )

    keys = EDKeys(appdata_path)

    assert keys.unsupported_keys == []
    for action, _, _, _, scan_code in bindings:
        assert keys.keys[action] == {"key": scan_code, "mods": [42]}


@pytest.mark.parametrize("system", ["Linux", "Darwin"])
def test_azerty_speed_bindings_load_on_pynput(
    mock_directinput, azerty_speed_bindings, monkeypatch, system
):
    appdata_path, bindings = azerty_speed_bindings
    monkeypatch.setattr("platform.system", lambda: system)
    load_layout = MagicMock()
    monkeypatch.setattr("src.lib.EDKeys.load_keyboard_layout", load_layout)

    keys = EDKeys(appdata_path)

    assert keys.unsupported_keys == []
    for action, _, character, _, _ in bindings:
        assert action not in keys.missing_keys
        assert keys.keys[action] == {
            "key": character,
            "mods": [keys.keymap["Key_LeftShift"]],
        }
    load_layout.assert_not_called()


@pytest.mark.parametrize("failure", ["character", "scancode"])
def test_unresolvable_localized_keys_are_reported_as_unsupported(
    mock_directinput, azerty_speed_bindings, monkeypatch, failure
):
    appdata_path, bindings = azerty_speed_bindings
    user32 = MagicMock()
    user32.VkKeyScanExW.return_value = -1 if failure == "character" else 0x37
    user32.MapVirtualKeyExW.return_value = 0
    monkeypatch.setattr(directinput, "_windows_user32", lambda: user32)
    monkeypatch.setattr(
        "src.lib.EDKeys.resolve_layout_key_name", directinput.resolve_layout_key_name
    )
    log = MagicMock()
    monkeypatch.setattr("src.lib.EDKeys.log", log)

    keys = EDKeys(appdata_path)

    assert keys.unsupported_keys == sorted(action for action, _, _, _, _ in bindings)
    assert keys.keys == {}
    assert any(
        args[0] == "error" and "SetSpeed25" in args[1] and "\u00e8" in str(args[2])
        for args, _ in log.call_args_list
    )


@pytest.mark.parametrize("explicit_shift", [False, True])
def test_azerty_symbol_bindings_preserve_physical_keys_and_modifiers(
    mock_directinput, tmp_path, monkeypatch, explicit_shift
):
    virtual_keys = {
        character: vk for vk, (character, _, _) in enumerate(AZERTY_SYMBOL_KEYS.values(), 1)
    }
    scan_codes = {
        virtual_keys[character]: scan for character, scan, _ in AZERTY_SYMBOL_KEYS.values()
    }
    shift_states = {
        character: shift for character, _, shift in AZERTY_SYMBOL_KEYS.values()
    }
    user32 = MagicMock()
    user32.VkKeyScanExW.side_effect = (
        lambda char, layout: virtual_keys[char] | (shift_states[char] << 8)
    )
    user32.MapVirtualKeyExW.side_effect = lambda vk, mode, layout: scan_codes[vk]
    monkeypatch.setattr(directinput, "_windows_user32", lambda: user32)
    monkeypatch.setattr(
        "src.lib.EDKeys.resolve_layout_key_name", directinput.resolve_layout_key_name
    )
    keys = EDKeys(str(tmp_path))
    keys.keyboard_layout = 0x040C

    for key_name, (_, scan_code, shift_state) in AZERTY_SYMBOL_KEYS.items():
        binding = fromstring('<Primary Device="Keyboard" />')
        binding.set("Key", key_name)
        if explicit_shift:
            binding.append(fromstring('<Modifier Device="Keyboard" Key="Key_LeftShift" />'))

        expected_mods = [42] if explicit_shift else []
        assert keys._prepare_binding(binding) == {
            "key": scan_code,
            "mods": expected_mods,
        }, key_name


@pytest.mark.parametrize("explicit_shift", [False, True])
def test_windows_layout_preserves_explicit_altgr(
    mock_directinput, tmp_path, monkeypatch, explicit_shift
):
    monkeypatch.setattr(
        "src.lib.EDKeys.resolve_layout_key_name",
        lambda key_name, layout: 0x0B,
    )
    keys = EDKeys(str(tmp_path))
    keys.keyboard_layout = 0x040C
    binding = fromstring(
        '<Primary Device="Keyboard" Key="Key_@">'
        '<Modifier Device="Keyboard" Key="Key_RightAlt" />'
        '</Primary>'
    )
    if explicit_shift:
        binding.append(fromstring('<Modifier Device="Keyboard" Key="Key_LeftShift" />'))

    expected_mods = [184]
    if explicit_shift:
        expected_mods.append(42)
    assert keys._prepare_binding(binding) == {"key": 0x0B, "mods": expected_mods}


@pytest.mark.skipif(os.name != "nt", reason="Requires native Windows keyboard layout APIs")
def test_azerty_symbols_resolve_with_native_french_layout(native_french_keyboard_layout):
    layout = directinput.load_keyboard_layout("fr-FR")

    for key_name, (character, scan_code, shift_state) in AZERTY_SYMBOL_KEYS.items():
        for name in (key_name, f"Key_{character}"):
            resolved = directinput.resolve_layout_key_name(name, layout)

            assert resolved == scan_code, name


@pytest.mark.parametrize("system", ["Linux", "Darwin"])
def test_azerty_symbols_load_as_characters_on_pynput(
    mock_directinput, tmp_path, monkeypatch, system
):
    monkeypatch.setattr("platform.system", lambda: system)
    keys = EDKeys(str(tmp_path))

    for key_name, (character, _, _) in AZERTY_SYMBOL_KEYS.items():
        binding = fromstring('<Primary Device="Keyboard" />')
        binding.set("Key", key_name)

        assert keys._prepare_binding(binding) == {"key": character, "mods": []}, key_name


@pytest.mark.parametrize("text", ["Wolf 397", "Wolf 597", "BD+21 55"])
def test_send_text_uses_literal_unicode_on_windows(mock_directinput, monkeypatch, text):
    keys = EDKeys.__new__(EDKeys)
    typing = MagicMock()
    monkeypatch.setattr("src.lib.EDKeys.SendUnicodeText", typing)

    keys.send_text(text)

    typing.assert_called_once_with(text)
    mock_directinput["PressKey"].assert_not_called()
    mock_directinput["ReleaseKey"].assert_not_called()


def test_send_text_surfaces_windows_input_failure(mock_directinput, monkeypatch):
    keys = EDKeys.__new__(EDKeys)
    typing = MagicMock(side_effect=RuntimeError("Input failed"))
    monkeypatch.setattr("src.lib.EDKeys.SendUnicodeText", typing)

    with pytest.raises(RuntimeError, match="Input failed"):
        keys.send_text("Wolf 397")

    mock_directinput["PressKey"].assert_not_called()


@pytest.mark.parametrize("text", ["Wolf 397", "Wolf 597", "BD+21 55", "\u00e9", "\U0001f680"])
def test_unicode_text_sends_literal_utf16_packets(mock_directinput, monkeypatch, text):
    captured = []

    def send(count, inputs, size):
        assert size == directinput.ctypes.sizeof(directinput.Input)
        for item in inputs:
            assert item.type == 1
            assert item.ii.ki.wVk == 0
            assert not item.ii.ki.dwExtraInfo
            captured.append((item.ii.ki.wScan, item.ii.ki.dwFlags))
        return count

    monkeypatch.setattr(directinput, "SendInput", send)
    pause = MagicMock()
    monkeypatch.setattr(directinput.time, "sleep", pause)

    directinput.SendUnicodeText(text, interval=0.1)

    encoded = text.encode("utf-16-le")
    units = [int.from_bytes(encoded[index:index + 2], "little") for index in range(0, len(encoded), 2)]
    assert captured == [(unit, flags) for unit in units for flags in (0x0004, 0x0006)]
    assert pause.call_args_list == [call(0.1)] * len(text)


@pytest.mark.parametrize("accepted", [0, 1])
def test_unicode_text_stops_when_windows_rejects_events(mock_directinput, monkeypatch, accepted):
    send = MagicMock(return_value=accepted)
    monkeypatch.setattr(directinput, "SendInput", send)
    pause = MagicMock()
    monkeypatch.setattr(directinput.time, "sleep", pause)

    with pytest.raises(RuntimeError, match=f"Windows accepted {accepted} of 2"):
        directinput.SendUnicodeText("Wolf 397")

    send.assert_called_once()
    pause.assert_not_called()


def test_unicode_text_validates_before_sending_any_character(mock_directinput, monkeypatch):
    send = MagicMock()
    monkeypatch.setattr(directinput, "SendInput", send)

    with pytest.raises(UnicodeEncodeError):
        directinput.SendUnicodeText("Wolf \ud800")

    send.assert_not_called()


def test_unicode_text_reports_unavailable_windows_input(mock_directinput, monkeypatch):
    monkeypatch.setattr(directinput, "SendInput", None)

    with pytest.raises(RuntimeError, match="only supported on Windows"):
        directinput.SendUnicodeText("Wolf 397")


def test_unicode_text_uses_original_typing_interval(mock_directinput, monkeypatch):
    monkeypatch.setattr(directinput, "SendInput", lambda count, inputs, size: count)
    pause = MagicMock()
    monkeypatch.setattr(directinput.time, "sleep", pause)

    directinput.SendUnicodeText("Wolf 397")

    assert pause.call_args_list == [call(0.02)] * len("Wolf 397")


@pytest.mark.parametrize("system", ["Linux", "Darwin"])
def test_send_text_preserves_non_windows_typing(mock_directinput, monkeypatch, system):
    keys = EDKeys.__new__(EDKeys)
    typing = MagicMock()
    typing_module = ModuleType("pyautogui")
    monkeypatch.setattr(typing_module, "typewrite", typing, raising=False)
    monkeypatch.setitem(sys.modules, "pyautogui", typing_module)
    unicode_typing = MagicMock()
    monkeypatch.setattr("src.lib.EDKeys.SendUnicodeText", unicode_typing)
    monkeypatch.setattr("platform.system", lambda: system)

    keys.send_text("Wolf 597")

    typing.assert_called_once_with("Wolf 597", interval=0.02)
    unicode_typing.assert_not_called()
    mock_directinput["PressKey"].assert_not_called()
    mock_directinput["ReleaseKey"].assert_not_called()


def test_get_bindings_loads_valid_keys(mock_directinput, binds_file):
    """Test that valid keybindings are loaded correctly"""
    keys = EDKeys(binds_file)
    bindings = keys.keys
    
    expected_bindings = {
        'PrimaryFire': {'key': 57, 'mods': []},
        'SecondaryFire': {'key': 30, 'mods': [42]},
        'CycleNextTarget': {'key': 18, 'mods': []},
    }

    for key_name, expectations in expected_bindings.items():
        assert key_name in bindings
        assert bindings[key_name]['key'] == expectations['key']
        assert bindings[key_name]['mods'] == expectations['mods']
        assert key_name not in keys.missing_keys
    
    assert len(keys.missing_keys) == len(keys.required_keys) - len(expected_bindings)

def test_get_bindings_skips_unrecognized(mock_directinput, binds_file):
    """Test that unrecognized keys are skipped"""
    keys = EDKeys(binds_file)
    
    assert keys.keys
    assert 'InvalidBinding' not in keys.keys

def test_send_valid_key(mock_directinput, binds_file):
    """Test sending a valid key press"""
    keys = EDKeys(binds_file)
    keys.send('PrimaryFire')
    
    mock_directinput["PressKey"].assert_called_with(57)
    mock_directinput["ReleaseKey"].assert_called_with(57)

def test_send_with_modifier(mock_directinput, binds_file):
    """Test sending a key with modifier"""
    keys = EDKeys(binds_file)
    keys.send('SecondaryFire')
    
    # Should press modifier first
    assert mock_directinput["PressKey"].call_args_list[0][0][0] == 42
    assert mock_directinput["PressKey"].call_args_list[1][0][0] == 30

def test_send_invalid_key(mock_directinput, binds_file):
    """Test sending an invalid key raises exception"""
    keys = EDKeys(binds_file)
    with pytest.raises(Exception) as exc_info:
        keys.send('NonExistentKey')
    assert "Unable to retrieve keybinding" in str(exc_info.value)

def test_empty_bindings_directory(tmp_path, monkeypatch):
    """Test handling of empty bindings directory"""
    keys = EDKeys(str(tmp_path))
    assert keys.keys == {}

def test_send_with_hold(mock_directinput, binds_file):
    """Test sending a key with hold parameter"""
    keys = EDKeys(binds_file)
    keys.send('PrimaryFire', hold=0.1)
    
    assert mock_directinput["PressKey"].called
    assert mock_directinput["ReleaseKey"].called

@pytest.mark.parametrize(
    "prefer_primary, expected_key",
    [
        (False, 18),  # Secondary binding (Key_E)
        (True, 16),   # Primary binding (Key_Q)
    ],
)
def test_cycle_next_target_binding_respects_preference(mock_directinput, binds_file, prefer_primary, expected_key):
    """CycleNextTarget should load from secondary by default and primary when configured."""
    keys = EDKeys(binds_file, prefer_primary_bindings=prefer_primary)
    binding = keys.keys['CycleNextTarget']

    assert binding['key'] == expected_key
    assert binding['mods'] == []

def test_get_bindings_loads_mouse_buttons_and_wheel(mock_directinput, binds_file):
    """Mouse buttons and wheel axes should be loaded from Elite bindings."""
    keys = EDKeys(binds_file)

    assert keys.keys['HumanoidPrimaryFireButton'] == {
        'type': 'mouse_button',
        'button': 'left',
        'mods': [],
    }
    assert keys.keys['HumanoidItemWheelButton_YUp'] == {
        'type': 'mouse_wheel',
        'clicks': 1,
        'mods': [],
    }

def test_keyboard_bindings_are_preferred_over_mouse_bindings(mock_directinput, binds_file):
    """Keyboard bindings should win when a control has both keyboard and mouse assigned."""
    keys = EDKeys(binds_file)

    assert keys.keys['KeyboardPrimaryMouseSecondary']['key'] == 16
    assert keys.keys['MousePrimaryKeyboardSecondary']['key'] == 34

def test_send_mouse_button_supports_press_and_release_state(mock_directinput, binds_file):
    """Mouse button bindings should support held press and release calls."""
    keys = EDKeys(binds_file)

    keys.send('HumanoidPrimaryFireButton', state=1)
    keys.send('HumanoidPrimaryFireButton', state=0)

    mock_directinput["PressMouseButton"].assert_called_once_with('left')
    mock_directinput["ReleaseMouseButton"].assert_called_once_with('left')

def test_send_mouse_wheel_scrolls_once(mock_directinput, binds_file):
    """Mouse wheel bindings should emit scroll events."""
    keys = EDKeys(binds_file)

    keys.send('HumanoidItemWheelButton_YUp')

    mock_directinput["ScrollMouseWheel"].assert_called_once_with(1)
def test_pynput_enter_uses_special_key(monkeypatch):
    """macOS Enter should use pynput's special Key.enter from the macOS keymap."""
    mock_press = MagicMock()

    monkeypatch.setattr('platform.system', lambda: 'Darwin')
    monkeypatch.setattr(directinput.pynput_keyboard, 'press', mock_press)

    directinput.PressKey('Key.enter')

    mock_press.assert_called_once_with(directinput.Key.enter)

def test_macos_keymap_uses_pynput_special_keys(monkeypatch, binds_file):
    monkeypatch.setattr('platform.system', lambda: 'Darwin')

    keys = EDKeys(binds_file)

    assert keys.keymap['Key_Enter'] == 'Key.enter'
    assert keys.keymap['Key_LeftShift'] == 'Key.shift_l'


def test_layout_dependent_key_names_cover_map_punctuation():
    assert directinput.KEY_CHARACTER_ALIASES == {
        "Key_Comma": ",",
        "Key_Period": ".",
        "Key_SemiColon": ";",
        "Key_Apostrophe": "'",
        "Key_Slash": "/",
        "Key_LeftBracket": "[",
        "Key_RightBracket": "]",
        "Key_BackSlash": "\\",
        "Key_Equals": "=",
        "Key_Minus": "-",
        "Key_Underline": "_",
        "Key_Ampersand": "&",
        "Key_DoubleQuote": '"',
        "Key_LeftParenthesis": "(",
        "Key_RightParenthesis": ")",
        "Key_Circumflex": "^",
        "Key_Dollar": "$",
        "Key_Asterisk": "*",
        "Key_ExclamationPoint": "!",
        "Key_SuperscriptTwo": "\u00b2",
        "Key_Colon": ":",
        "Key_LessThan": "<",
        "Key_GreaterThan": ">",
        "Key_Grave": "`",
    }


@pytest.mark.parametrize(
    "key_name, character",
    [
        ("Key_A", "a"),
        ("Key_Comma", ","),
        ("Key_Underline", "_"),
        ("Key_\u00e8", "\u00e8"),
        ("Key_\u00e7", "\u00e7"),
        ("Key_\u00e0", "\u00e0"),
        ("Key_\u00e9", "\u00e9"),
        ("Key_\u00b2", "\u00b2"),
        ("Key_)", ")"),
    ],
)
def test_layout_key_character_supports_named_and_localized_keys(key_name, character):
    assert directinput.get_layout_key_character(key_name) == character


@pytest.mark.parametrize("key_name", ["Key_Invalid", "Key_LeftShift", "Key_", "Key_\n", "\u00e8"])
def test_layout_key_character_rejects_unknown_names(key_name):
    assert directinput.get_layout_key_character(key_name) is None
    with pytest.raises(ValueError, match="not a layout-dependent key"):
        directinput.resolve_layout_key_name(key_name, 0x040C)


def test_resolve_layout_character_uses_game_layout(monkeypatch):
    class Win32Function:
        def __init__(self, callback):
            self.callback = callback

        def __call__(self, *args):
            return self.callback(*args)

    def get_keyboard_layout(thread_id):
        pytest.fail("Must use the game layout, not the current Windows layout")

    def vk_key_scan(character, layout):
        assert (character, layout) == (",", 0x040C)
        return (0 << 8) | 0xBC

    def map_virtual_key(virtual_key, mode, layout):
        assert (virtual_key, mode, layout) == (0xBC, 0, 0x040C)
        return 0x33

    class User32:
        GetKeyboardLayout = Win32Function(get_keyboard_layout)
        VkKeyScanExW = Win32Function(vk_key_scan)
        MapVirtualKeyExW = Win32Function(map_virtual_key)

    class Windll:
        user32 = User32()

    monkeypatch.setattr(directinput.platform, "system", lambda: "Windows")
    monkeypatch.setattr(directinput.ctypes, "windll", Windll(), raising=False)

    assert directinput.resolve_layout_character(",", 0x040C) == 0x33


def test_windows_layout_resolves_keyboard_punctuation(mock_directinput, binds_file, monkeypatch):
    monkeypatch.setattr(
        "src.lib.EDKeys.resolve_layout_key_name",
        lambda key_name, layout: 0x33,
    )

    keys = EDKeys(binds_file)
    binding = keys._prepare_binding(
        fromstring(
            '<Primary Device="Keyboard" Key="Key_Comma">'
            "</Primary>"
        )
    )

    assert binding == {"key": 0x33, "mods": []}


@pytest.mark.parametrize(
    ("key_name", "character"),
    [
        ("Key_A", "a"),
        ("Key_Q", "q"),
        ("Key_W", "w"),
        ("Key_Z", "z"),
    ],
)
def test_windows_layout_resolves_alphabetic_keys(
    mock_directinput, binds_file, monkeypatch, key_name, character
):
    fixed_scancodes = {
        "Key_A": 30,
        "Key_E": 18,
        "Key_G": 34,
        "Key_Q": 16,
    }

    def resolve_key(resolved_key_name, layout):
        if resolved_key_name == key_name:
            return 0x1E
        return fixed_scancodes[resolved_key_name]

    monkeypatch.setattr(
        "src.lib.EDKeys.resolve_layout_key_name",
        resolve_key,
    )

    keys = EDKeys(binds_file)
    binding = keys._prepare_binding(
        fromstring(f'<Primary Device="Keyboard" Key="{key_name}"></Primary>')
    )

    assert binding == {"key": 0x1E, "mods": []}


def test_windows_layout_does_not_inject_text_entry_modifiers(mock_directinput, binds_file, monkeypatch):
    monkeypatch.setattr(
        "src.lib.EDKeys.resolve_layout_key_name",
        lambda key_name, layout: 0x27,
    )

    keys = EDKeys(binds_file)
    binding = keys._prepare_binding(
        fromstring(
            '<Primary Device="Keyboard" Key="Key_SemiColon">'
            "</Primary>"
        )
    )

    assert binding == {"key": 0x27, "mods": []}


def test_linux_bindings_use_pynput_characters_for_active_layout(
    mock_directinput, binds_file, monkeypatch
):
    monkeypatch.setattr("platform.system", lambda: "Linux")

    keys = EDKeys(binds_file)

    assert keys.keys["PrimaryFire"] == {"key": " ", "mods": []}
    assert keys.keys["CycleNextTarget"] == {"key": "e", "mods": []}


@pytest.mark.parametrize(
    "locale_name, locale_id, loaded_layouts, active_layout, expected_layout",
    [
        ("fr-FR", 0x040C, [0x04090409, 0x040C040C], 0x04090409, 0x040C040C),
        ("de-DE", 0x0407, [0x04070407], 0x04070407, 0x04070407),
        ("en-AU", 0x0C09, [0x04090C09], 0x04090C09, 0x04090C09),
        ("fr-FR", 0x040C, [0x040C0409], 0x040C0409, 0x040C0409),
    ],
)
def test_load_game_keyboard_layout_retrieves_already_loaded_layout_without_loading(
    monkeypatch, locale_name, locale_id, loaded_layouts, active_layout, expected_layout
):
    user32, kernel32 = _mock_windows_loaded_layouts(
        monkeypatch, locale_id, loaded_layouts, active_layout=active_layout
    )
    warn_log = MagicMock()
    monkeypatch.setattr(directinput, "log", warn_log)

    assert directinput.load_keyboard_layout(locale_name) == expected_layout
    kernel32.LocaleNameToLCID.assert_called_once_with(locale_name, 0)
    user32.LoadKeyboardLayoutW.assert_not_called()
    warn_log.assert_not_called()


@pytest.mark.parametrize(
    "key_name, character, key_info, scan_code",
    [
        ("Key_1", "1", 0x0131, 0x02),
        ("Key_Comma", ",", 0xBC, 0x32),
        ("Key_A", "a", 0x41, 0x10),
        ("Key_Z", "z", 0x5A, 0x15),
        ("Key_\u00e8", "\u00e8", 0x37, 0x08),
        ("Key_Underline", "_", 0x38, 0x09),
        ("Key_\u00e7", "\u00e7", 0x39, 0x0A),
        ("Key_\u00e0", "\u00e0", 0x30, 0x0B),
    ],
)
def test_character_resolution_uses_explicit_game_layout(monkeypatch, key_name, character, key_info, scan_code):
    user32 = MagicMock()
    user32.GetKeyboardLayout.return_value = 0x0409  # Windows differs from the game.
    user32.VkKeyScanExW.return_value = key_info
    user32.MapVirtualKeyExW.return_value = scan_code
    monkeypatch.setattr(directinput, "_windows_user32", lambda: user32)

    assert directinput.resolve_layout_key_name(key_name, 0x040C) == scan_code
    user32.VkKeyScanExW.assert_called_once_with(character, 0x040C)
    user32.MapVirtualKeyExW.assert_called_once_with(key_info & 0xFF, 0, 0x040C)
    user32.GetKeyboardLayout.assert_not_called()


def test_bindings_use_and_reload_game_keyboard_layout(mock_directinput, binds_file, monkeypatch):
    layout_handles = {"fr-FR": 0x040C, "de-DE": 0x0407}
    load_layout = MagicMock(side_effect=layout_handles.__getitem__)
    resolve_key = MagicMock(side_effect=lambda key, layout: (0x10 if layout == 0x040C else 0x1E))
    monkeypatch.setattr('src.lib.EDKeys.load_keyboard_layout', load_layout)
    monkeypatch.setattr('src.lib.EDKeys.resolve_layout_key_name', resolve_key)
    path = os.path.join(binds_file, "Options", "Bindings", "TestBindings.3.0.binds")
    with open(path) as file:
        original = file.read()
    with open(path, "w") as file:
        file.write(original.replace("<Root>", "<Root><KeyboardLayout>fr-FR</KeyboardLayout>"))

    keys = EDKeys(binds_file)
    assert keys.keys['SecondaryFire'] == {'key': 0x10, 'mods': [42]}
    assert keys.keys['CycleNextTarget'] == {'key': 0x10, 'mods': []}
    resolve_key.assert_any_call("Key_A", 0x040C)

    with open(path, "w") as file:
        file.write(original.replace("<Root>", "<Root><KeyboardLayout>de-DE</KeyboardLayout>"))
    keys.keys = keys.get_bindings()
    assert keys.keys['CycleNextTarget'] == {'key': 0x1E, 'mods': []}
    resolve_key.assert_any_call("Key_E", 0x0407)
    assert [call.args[0] for call in load_layout.call_args_list] == ["fr-FR", "de-DE"]


def test_missing_game_keyboard_layout_defaults_to_us(mock_directinput, binds_file, monkeypatch):
    load_layout = MagicMock(return_value=0x0409)
    monkeypatch.setattr('src.lib.EDKeys.load_keyboard_layout', load_layout)

    EDKeys(binds_file)

    load_layout.assert_called_once_with("en-US")


def test_unavailable_game_keyboard_layout_reports_layout_dependent_keys(mock_directinput, binds_file, monkeypatch):
    monkeypatch.setattr('src.lib.EDKeys.load_keyboard_layout', MagicMock(side_effect=ValueError("Unavailable")))
    resolve_key = MagicMock()
    monkeypatch.setattr('src.lib.EDKeys.resolve_layout_key_name', resolve_key)

    keys = EDKeys(binds_file)

    assert 'SecondaryFire' not in keys.keys
    assert keys.keys['PrimaryFire'] == {'key': 57, 'mods': []}
    issue = next(issue for issue in keys.unresolved_keys if issue['action'] == 'SecondaryFire')
    assert issue['key'] == 'Key_A'
    assert issue['reason'] == 'Unavailable'
    resolve_key.assert_not_called()


@pytest.mark.parametrize(
    "modifier, scan_code",
    [
        ("Key_LeftShift", 42),
        ("Key_RightShift", 54),
        ("Key_LeftControl", 29),
        ("Key_RightControl", 157),
        ("Key_LeftAlt", 56),
        ("Key_RightAlt", 184),
    ],
)
def test_explicit_modifier_sides_are_preserved_without_adding_modifiers(mock_directinput, binds_file, monkeypatch, modifier, scan_code):
    keys = EDKeys(binds_file)
    monkeypatch.setattr(
        "src.lib.EDKeys.resolve_layout_key_name",
        lambda key, layout: 0x09,
    )
    binding = fromstring(
        f'<Primary Device="Keyboard" Key="Key_Underline">'
        f'<Modifier Device="Keyboard" Key="{modifier}" /></Primary>'
    )

    assert keys._prepare_binding(binding) == {"key": 0x09, "mods": [scan_code]}


@pytest.mark.parametrize("device, key", [("Keyboard", "Key_A"), ("Mouse", "Mouse_1")])
@pytest.mark.parametrize("modifier, character, shift_state", [("Key_è", "è", 0), ("Key_1", "1", 1)])
def test_localized_modifiers_resolve_and_send_before_main_key(mock_directinput, binds_file, monkeypatch, device, key, modifier, character, shift_state):
    keys = EDKeys(binds_file)
    user32 = MagicMock()
    user32.VkKeyScanExW.side_effect = lambda char, layout: (shift_state << 8) | 0x37 if char == character else 0x41
    user32.MapVirtualKeyExW.side_effect = lambda vk, mode, layout: 0x08 if vk == 0x37 else 0x1E
    monkeypatch.setattr(directinput, "_windows_user32", lambda: user32)
    monkeypatch.setattr("src.lib.EDKeys.resolve_layout_key_name", directinput.resolve_layout_key_name)
    monkeypatch.setattr("src.lib.EDKeys.sleep", lambda _: None)
    binding = fromstring(
        f'<Primary Device="{device}" Key="{key}">'
        f'<Modifier Device="Keyboard" Key="{modifier}" /></Primary>'
    )
    keys.keys["TestLocalizedModifier"] = keys._prepare_binding(binding)

    keys.send("TestLocalizedModifier")

    expected_mods = [0x08]
    assert keys.keys["TestLocalizedModifier"]["mods"] == expected_mods
    expected_presses = expected_mods + ([0x1E] if device == "Keyboard" else [])
    assert mock_directinput["PressKey"].call_args_list == [call(code) for code in expected_presses]
    user32.VkKeyScanExW.assert_any_call(character, keys.keyboard_layout)
    if device == "Mouse":
        mock_directinput["PressMouseButton"].assert_called_once_with("left")


def test_explicit_modifier_order_is_preserved(mock_directinput, binds_file, monkeypatch):
    keys = EDKeys(binds_file)
    monkeypatch.setattr(
        "src.lib.EDKeys.resolve_layout_key_name",
        lambda key, layout: (2 if key == "Key_1" else 30),
    )
    binding = fromstring(
        '<Primary Device="Keyboard" Key="Key_A">'
        '<Modifier Device="Keyboard" Key="Key_1" />'
        '<Modifier Device="Keyboard" Key="Key_RightShift" /></Primary>'
    )

    assert keys._prepare_binding(binding) == {"key": 30, "mods": [2, 54]}


@pytest.mark.parametrize("system", ["Linux", "Darwin"])
def test_localized_modifiers_use_pynput_characters(mock_directinput, binds_file, monkeypatch, system):
    monkeypatch.setattr("platform.system", lambda: system)
    keys = EDKeys(binds_file)
    binding = fromstring(
        '<Primary Device="Keyboard" Key="Key_A">'
        '<Modifier Device="Keyboard" Key="Key_è" /></Primary>'
    )

    assert keys._prepare_binding(binding) == {"key": keys.keymap["Key_A"], "mods": ["è"]}


@pytest.mark.parametrize("role, key_name", [("key", "Key_UnknownSymbol"), ("key", "Key_ü"), ("modifier", "Key_è")])
def test_unresolved_key_report_identifies_action_key_layout_and_role(mock_directinput, tmp_path, monkeypatch, role, key_name):
    path = tmp_path / "Options" / "Bindings" / "Custom.4.2.binds"
    path.parent.mkdir(parents=True)
    failed_key = key_name if role == "key" else "Key_A"
    modifier = f'<Modifier Device="Keyboard" Key="{key_name}" />' if role == "modifier" else ''
    path.write_text(
        f'<Root><KeyboardLayout>fr-FR</KeyboardLayout><SetSpeed25>'
        f'<Primary Device="Keyboard" Key="{failed_key}">{modifier}</Primary>'
        '</SetSpeed25></Root>', encoding="utf-8",
    )
    user32 = MagicMock()
    user32.VkKeyScanExW.return_value = -1
    monkeypatch.setattr(directinput, "_windows_user32", lambda: user32)
    monkeypatch.setattr("src.lib.EDKeys.resolve_layout_key_name", directinput.resolve_layout_key_name)
    emit_message = MagicMock()
    monkeypatch.setattr("src.lib.EDKeys.emit_message", emit_message)

    keys = EDKeys(str(tmp_path))

    assert keys.keys == {}
    assert keys.unsupported_keys == ["SetSpeed25"]
    issue, = emit_message.call_args.kwargs["unresolved_keys"]
    assert issue == {
        "action": "SetSpeed25", "binding": "Primary", "key": key_name, "role": role,
        "character": directinput.get_layout_key_character(key_name),
        "layout": "fr-FR", "platform": "Windows",
        "modifiers": [key_name] if role == "modifier" else [],
        "reason": issue["reason"],
    }
    assert key_name in issue["reason"] or issue["character"] in issue["reason"]

    path.write_text('<Root><KeyboardLayout>fr-FR</KeyboardLayout><SetSpeed25><Primary Device="Keyboard" Key="Key_Space" /></SetSpeed25></Root>')
    keys.keys = keys.get_bindings()
    keys.check_keybind_issues()
    assert keys.unsupported_keys == []
    assert emit_message.call_args.kwargs["unresolved_keys"] == []
    path.unlink()
    keys.keys = keys.get_bindings()
    keys.check_keybind_issues()
    assert emit_message.call_args.kwargs["unresolved_keys"] == []


@pytest.mark.parametrize("shift_state", [1, 2, 4, 6, 7])
@pytest.mark.parametrize("role", ["key", "modifier"])
def test_native_text_entry_modifiers_are_ignored_for_keys_and_modifiers(mock_directinput, tmp_path, monkeypatch, shift_state, role):
    path = tmp_path / "Options" / "Bindings" / "Custom.4.2.binds"
    path.parent.mkdir(parents=True)
    key = "Key_7" if role == "key" else "Key_Space"
    mods = ["Key_RightControl", "Key_RightShift", "Key_LeftShift", "Key_RightAlt"]
    if role == "modifier":
        mods.insert(1, "Key_7")
    modifier_xml = ''.join(f'<Modifier Device="Keyboard" Key="{mod}" />' for mod in mods)
    path.write_text(
        '<Root><KeyboardLayout>fr-FR</KeyboardLayout><SetSpeed25>'
        f'<Primary Device="Keyboard" Key="{key}">{modifier_xml}</Primary>'
        '</SetSpeed25></Root>', encoding="utf-8",
    )
    user32 = MagicMock()
    user32.VkKeyScanExW.return_value = (shift_state << 8) | 0x37
    user32.MapVirtualKeyExW.return_value = 0x08
    monkeypatch.setattr(directinput, "_windows_user32", lambda: user32)
    monkeypatch.setattr("src.lib.EDKeys.resolve_layout_key_name", directinput.resolve_layout_key_name)
    monkeypatch.setattr("src.lib.EDKeys.sleep", lambda _: None)
    emit_message = MagicMock()
    monkeypatch.setattr("src.lib.EDKeys.emit_message", emit_message)

    keys = EDKeys(str(tmp_path))
    expected_mods = [157, 54, 42, 184]
    if role == "modifier":
        expected_mods.insert(1, 0x08)
    expected_key = 0x08 if role == "key" else 57
    assert keys.keys["SetSpeed25"] == {"key": expected_key, "mods": expected_mods}
    assert keys.unsupported_keys == []
    assert keys.unresolved_keys == []
    assert "mapping_warnings" not in emit_message.call_args.kwargs

    keys.send("SetSpeed25")
    assert mock_directinput["PressKey"].call_args_list == [call(code) for code in expected_mods + [expected_key]]
    assert mock_directinput["ReleaseKey"].call_args_list == [call(code) for code in [expected_key] + expected_mods]


@pytest.mark.parametrize("shift_state", [1, 2, 4, 6, 7])
def test_no_explicit_modifiers_means_no_modifier_keypresses(mock_directinput, binds_file, monkeypatch, shift_state):
    keys = EDKeys(binds_file)
    monkeypatch.setattr("src.lib.EDKeys.sleep", lambda _: None)
    user32 = MagicMock()
    user32.VkKeyScanExW.return_value = (shift_state << 8) | 0x37
    user32.MapVirtualKeyExW.return_value = 0x08
    monkeypatch.setattr(directinput, "_windows_user32", lambda: user32)
    monkeypatch.setattr("src.lib.EDKeys.resolve_layout_key_name", directinput.resolve_layout_key_name)
    keys.keys["TestNoModifiers"] = keys._prepare_binding(
        fromstring('<Primary Device="Keyboard" Key="Key_7" />'),
    )

    keys.send("TestNoModifiers")

    mock_directinput["PressKey"].assert_called_once_with(0x08)
    mock_directinput["ReleaseKey"].assert_called_once_with(0x08)


@pytest.mark.parametrize("modifier, scan_code", [
    ("Key_A", 0x10),
    ("Key_LeftShift", 42),
    ("Key_LeftControl", 29),
    ("Key_RightAlt", 184),
])
def test_any_key_can_modify_a_binding_in_the_game_layout(
    mock_directinput, tmp_path, monkeypatch, modifier, scan_code
):
    path = tmp_path / "Options" / "Bindings" / "Custom.4.2.binds"
    path.parent.mkdir(parents=True)
    path.write_text(
        '<Root><KeyboardLayout>fr-FR</KeyboardLayout><PrimaryFire>'
        '<Primary Device="Keyboard" Key="Key_S">'
        f'<Modifier Device="Keyboard" Key="{modifier}" />'
        '</Primary></PrimaryFire></Root>'
    )
    load_layout = MagicMock(return_value=0x040C)
    user32 = MagicMock()
    user32.GetKeyboardLayout.return_value = 0x0409
    user32.VkKeyScanExW.side_effect = lambda character, layout: {"a": 0x41, "s": 0x53}[character]
    user32.MapVirtualKeyExW.side_effect = lambda virtual_key, mode, layout: {0x41: 0x10, 0x53: 0x1F}[virtual_key]
    monkeypatch.setattr(directinput, "_windows_user32", lambda: user32)
    monkeypatch.setattr("src.lib.EDKeys.load_keyboard_layout", load_layout)
    monkeypatch.setattr("src.lib.EDKeys.resolve_layout_key_name", directinput.resolve_layout_key_name)
    monkeypatch.setattr("src.lib.EDKeys.sleep", lambda _: None)

    keys = EDKeys(str(tmp_path))
    keys.send("PrimaryFire")

    assert keys.keys["PrimaryFire"] == {"key": 0x1F, "mods": [scan_code]}
    assert mock_directinput["PressKey"].call_args_list == [call(scan_code), call(0x1F)]
    assert mock_directinput["ReleaseKey"].call_args_list == [call(0x1F), call(scan_code)]
    load_layout.assert_called_once_with("fr-FR")
    user32.GetKeyboardLayout.assert_not_called()
    assert all(arguments.args[-1] == 0x040C for arguments in user32.VkKeyScanExW.call_args_list)
    assert all(arguments.args[-1] == 0x040C for arguments in user32.MapVirtualKeyExW.call_args_list)


@pytest.mark.parametrize("locale_id", [0, 0x040C])
def test_no_loaded_windows_layouts_raises_value_error(monkeypatch, locale_id):
    user32, _ = _mock_windows_loaded_layouts(monkeypatch, locale_id, [], active_layout=0)

    with pytest.raises(ValueError):
        directinput.load_keyboard_layout("fr-FR")

    user32.LoadKeyboardLayoutW.assert_not_called()


@pytest.mark.parametrize(
    "locale_name, locale_id, loaded_layouts, active_layout, expected_layout, expected_log_fragment",
    [
        ("en-AU", 0x0C09, [0x04090409], 0x04090409, 0x04090409, "0x00000c09"),
        ("en-AU", 0x0C09, [0x04070407, 0x04090409], 0x04070407, 0x04090409, "0x00000c09"),
        ("fr-FR", 0x040C, [0x04090409], 0x04090409, 0x04090409, "0x0000040c"),
        ("xx-UNKNOWN", 0, [0x04090409], 0x04090409, 0x04090409, "xx-UNKNOWN"),
    ],
)
def test_mismatched_or_unloaded_windows_layout_warns_and_falls_back_without_loading(
    monkeypatch,
    locale_name,
    locale_id,
    loaded_layouts,
    active_layout,
    expected_layout,
    expected_log_fragment,
):
    user32, _ = _mock_windows_loaded_layouts(
        monkeypatch, locale_id, loaded_layouts, active_layout=active_layout
    )
    warn_log = MagicMock()
    monkeypatch.setattr(directinput, "log", warn_log)

    assert directinput.load_keyboard_layout(locale_name) == expected_layout
    user32.LoadKeyboardLayoutW.assert_not_called()
    warn_log.assert_called_once()
    assert warn_log.call_args.args[0] == "warn"
    message = warn_log.call_args.args[1]
    assert locale_name in message
    assert expected_log_fragment in message
    assert f"0x{expected_layout:08x}" in message


def test_en_au_binds_resolve_when_windows_only_has_en_us_loaded(
    mock_directinput, tmp_path, monkeypatch
):
    path = tmp_path / "Options" / "Bindings" / "Custom.4.2.binds"
    path.parent.mkdir(parents=True)
    path.write_text(
        '<Root><KeyboardLayout>en-AU</KeyboardLayout>'
        '<PrimaryFire><Primary Device="Keyboard" Key="Key_A" /></PrimaryFire></Root>'
    )
    user32, _ = _mock_windows_loaded_layouts(
        monkeypatch, 0x0C09, [0x04090409], active_layout=0x04090409
    )
    user32.VkKeyScanExW.side_effect = lambda ch, layout: {"a": 0x41}[ch]
    user32.MapVirtualKeyExW.side_effect = lambda vk, mode, layout: {0x41: 0x1E}[vk]
    warn_log = MagicMock()
    monkeypatch.setattr(directinput, "log", warn_log)
    monkeypatch.setattr("src.lib.EDKeys.load_keyboard_layout", directinput.load_keyboard_layout)
    monkeypatch.setattr("src.lib.EDKeys.resolve_layout_key_name", directinput.resolve_layout_key_name)

    keys = EDKeys(str(tmp_path))

    assert keys.keyboard_layout == 0x04090409
    assert keys.keyboard_layout_error is None
    assert keys.unsupported_keys == []
    assert keys.unresolved_keys == []
    assert keys.keys["PrimaryFire"] == {"key": 0x1E, "mods": []}
    user32.LoadKeyboardLayoutW.assert_not_called()
    warn_log.assert_called_once()
    assert warn_log.call_args.args[0] == "warn"


@pytest.mark.parametrize("layout", [None, 0])
def test_resolver_requires_an_explicit_game_layout(monkeypatch, layout):
    user32 = MagicMock()
    monkeypatch.setattr(directinput, "_windows_user32", lambda: user32)

    with pytest.raises(ValueError, match="explicit game keyboard layout"):
        directinput.resolve_layout_character("a", layout)

    user32.VkKeyScanExW.assert_not_called()
    user32.MapVirtualKeyExW.assert_not_called()


def test_layout_failure_reports_letter_modifiers_and_clears_on_reload(
    mock_directinput, tmp_path, monkeypatch
):
    path = tmp_path / "Options" / "Bindings" / "Custom.4.2.binds"
    path.parent.mkdir(parents=True)
    path.write_text(
        '<Root><KeyboardLayout>fr-FR</KeyboardLayout><PrimaryFire>'
        '<Primary Device="Keyboard" Key="Key_Space">'
        '<Modifier Device="Keyboard" Key="Key_A" />'
        '</Primary></PrimaryFire></Root>'
    )
    monkeypatch.setattr(
        "src.lib.EDKeys.load_keyboard_layout", MagicMock(side_effect=ValueError("Unavailable"))
    )
    keys = EDKeys(str(tmp_path))

    assert "PrimaryFire" not in keys.keys
    issue, = keys.unresolved_keys
    assert issue["key"] == "Key_A"
    assert issue["role"] == "modifier"
    assert issue["layout"] == "fr-FR"
    assert issue["reason"] == "Unavailable"

    monkeypatch.setattr("src.lib.EDKeys.load_keyboard_layout", lambda locale: 0x040C)
    keys.keys = keys.get_bindings()

    assert keys.keyboard_layout_error is None
    assert keys.unresolved_keys == []
    assert keys.unsupported_keys == []
    assert keys.keys["PrimaryFire"] == {"key": 57, "mods": [30]}


@pytest.mark.parametrize("character", "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789")
def test_alphanumeric_keys_do_not_require_alias_entries(character):
    key_name = f"Key_{character}"

    assert key_name not in directinput.KEY_CHARACTER_ALIASES
    assert directinput.get_layout_key_character(key_name) == character.lower()
