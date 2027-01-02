import base64
from contextlib import contextmanager
import fnmatch
import hashlib
import io
import mimetypes
import os
from pathlib import Path
import re
import tempfile
from typing import Any, BinaryIO, Iterator, Literal, NotRequired, TextIO, TypeAlias, TypedDict
from urllib.parse import quote
from .PluginUIDefinitions import Filter as FilterSetting, GridHeaderAction, List as ListSetting, UIComponent, ui_fields

class SettingBase(TypedDict):
    key: str
    label: str | None
    type: Literal['paragraph', 'notification', 'text', 'textarea', 'json', 'toggle', 'number', 'select', 'search_select', 'file', 'button', 'error']
    readonly: bool
    placeholder: str | None
class SelectOption(TypedDict):
    key: str
    label: str
    value: object | str | int | float | bool
    disabled: bool

class SelectSetting(SettingBase):
    """Used to display a select input."""
    default_value: str | list[str] | None
    select_options: list[SelectOption] | None
    multi_select: bool
    custom_search_callback: NotRequired[str]  # Search the Other input via a plugin callback.
    custom_option_label: NotRequired[str]  # Defaults to Other.
    result_limit: NotRequired[int]
    custom_value_label: NotRequired[str]  # Enable free text on a single select using this input label.

class TextSetting(SettingBase):
    """Used to display a text input."""
    default_value: str | None
    max_length: int | None
    min_length: int | None
    hidden: bool

class SearchSelectSetting(SettingBase):
    """Search choices via the owning plugin's search callback."""
    default_value: str | list[str] | None
    search_callback: str
    multi_select: bool
    result_limit: NotRequired[int]  # Default 10, maximum 50.
    allow_custom: NotRequired[bool]

class TextAreaSetting(SettingBase):
    """Used to display a textarea."""
    default_value: str | None
    rows: int | float | None
    cols: int | float | None

class JsonSetting(SettingBase):
    """JSON object text, validated and formatted on blur before saving."""
    default_value: str | None
    rows: NotRequired[int]

class NumericalSetting(SettingBase):
    """Used to display a numerical input."""
    default_value: int | float | None
    min_value: int | float | None
    max_value: int | float | None
    step: int | float | None

class ToggleSetting(SettingBase):
    """Used to display a toggle switch."""
    default_value: bool | None

class FileSetting(SettingBase):
    """Used to display a file picker; plugins receive a read-only PluginFile handle (or None)."""
    default_value: str | dict[str, Any] | None
    max_size_bytes: NotRequired[int | None]
    min_size_bytes: NotRequired[int | None]
    allowed_extensions: NotRequired[list[str] | None]
    allowed_mime_types: NotRequired[list[str] | None]
    allowed_filenames: NotRequired[list[str] | None]
    filename_patterns: NotRequired[list[str] | None]
    api_format: NotRequired[Literal['base64', 'data_url', 'object', 'multipart']]

class ButtonSetting(SettingBase):
    """Used to display a button that invokes the plugin's settings-button hook."""
    pass

class ParagraphSetting(SettingBase):
    """Used to display a paragraph of text. The label is used as the title."""
    content: str

class NotificationSetting(SettingBase):
    """Used to display a styled informational, warning, or error notification."""
    content: str
    level: Literal['info', 'warning', 'error']

class ErrorSetting(SettingBase):
    """Used to display an error message."""
    content: str

class SettingCondition(TypedDict):
    """Compare a key in the current namespace, or use default_show when unset."""
    key: str
    operator: Literal['eq', 'neq', 'gt', 'geq', 'lt', 'leq', 'in', 'not_in', 'contains', 'not_contains', 'is_set', 'is_unset']
    value: NotRequired[object]
    default_show: NotRequired[bool]

class ConditionSetting(TypedDict):
    """Show nested fields when the condition matches; hidden values are preserved."""
    key: str
    type: Literal['condition']
    condition: SettingCondition
    fields: list['SettingsElement']

SettingsField: TypeAlias = TextSetting | TextAreaSetting | SelectSetting | SearchSelectSetting | JsonSetting | NumericalSetting | ToggleSetting | FileSetting | ButtonSetting | ParagraphSetting | NotificationSetting | ErrorSetting
SettingsElement: TypeAlias = SettingsField | ConditionSetting | UIComponent
SettingField: TypeAlias = UIComponent


class FileValidationError(ValueError):
    """Raised when a selected or uploaded file violates FileSetting restrictions."""


def _sanitize_filename(name: str | None, fallback: str = "file") -> str:
    candidate = (name or "").strip()
    if not candidate:
        return fallback
    if "\x00" in candidate or "/" in candidate or "\\" in candidate or candidate in {".", ".."}:
        raise FileValidationError(f"Invalid filename: {candidate!r}")
    return candidate


def _normalize_extension(ext: str) -> str:
    cleaned = ext.strip().lower()
    if not cleaned:
        return ""
    return cleaned if cleaned.startswith(".") else f".{cleaned}"


def _normalize_mime_type(mime_type: str | None) -> str:
    if not isinstance(mime_type, str):
        return ""
    return mime_type.split(";", 1)[0].strip().lower()


def _matches_mime(actual: str, allowed: list[str]) -> bool:
    if not actual:
        return False
    for pattern in allowed:
        norm = _normalize_mime_type(pattern)
        if not norm:
            continue
        if norm == "*/*":
            return True
        if norm.endswith("/*") and actual.startswith(norm[:-1]):
            return True
        if actual == norm:
            return True
    return False


def _matches_filename_pattern(filename: str, pattern: str) -> bool:
    raw = pattern.strip()
    if not raw:
        return False
    if raw.startswith("re:"):
        try:
            return re.fullmatch(raw[3:], filename) is not None
        except re.error as exc:
            raise FileValidationError(f"Invalid filename regex pattern {raw!r}: {exc}") from exc
    return fnmatch.fnmatchcase(filename.lower(), raw.lower())


def validate_file_constraints(
    *,
    filename: str,
    size: int,
    mime_type: str | None = None,
    field: dict[str, Any] | None = None,
    min_size_bytes: int | None = None,
    max_size_bytes: int | None = None,
    allowed_extensions: list[str] | None = None,
    allowed_mime_types: list[str] | None = None,
    allowed_filenames: list[str] | None = None,
    filename_patterns: list[str] | None = None,
) -> None:
    """Validate file metadata against a FileSetting's restrictions."""
    clean_name = _sanitize_filename(filename)
    if size < 0:
        raise FileValidationError("File size must be non-negative")

    if field is not None:
        if min_size_bytes is None:
            min_size_bytes = field.get("min_size_bytes")
        if max_size_bytes is None:
            max_size_bytes = field.get("max_size_bytes")
        if allowed_extensions is None:
            allowed_extensions = field.get("allowed_extensions")
        if allowed_mime_types is None:
            allowed_mime_types = field.get("allowed_mime_types")
        if allowed_filenames is None:
            allowed_filenames = field.get("allowed_filenames")
        if filename_patterns is None:
            filename_patterns = field.get("filename_patterns")

    if isinstance(min_size_bytes, int) and min_size_bytes >= 0 and size < min_size_bytes:
        raise FileValidationError(f"File '{clean_name}' is too small ({size} bytes < minimum {min_size_bytes} bytes)")
    if isinstance(max_size_bytes, int) and max_size_bytes >= 0 and size > max_size_bytes:
        raise FileValidationError(f"File '{clean_name}' exceeds maximum size ({size} bytes > {max_size_bytes} bytes)")

    if allowed_extensions:
        norm_exts = [_normalize_extension(ext) for ext in allowed_extensions if isinstance(ext, str) and ext.strip()]
        lower_name = clean_name.lower()
        if norm_exts and not any(lower_name.endswith(ext) for ext in norm_exts):
            raise FileValidationError(
                f"File '{clean_name}' extension is not allowed (allowed: {', '.join(norm_exts)})"
            )

    if allowed_filenames:
        norm_names = {n.strip().lower() for n in allowed_filenames if isinstance(n, str) and n.strip()}
        if norm_names and clean_name.lower() not in norm_names:
            raise FileValidationError(
                f"Filename '{clean_name}' is not allowed (allowed: {', '.join(sorted(norm_names))})"
            )

    if filename_patterns:
        patterns = [p for p in filename_patterns if isinstance(p, str) and p.strip()]
        if patterns and not any(_matches_filename_pattern(clean_name, p) for p in patterns):
            raise FileValidationError(
                f"Filename '{clean_name}' does not match allowed patterns ({', '.join(patterns)})"
            )

    if allowed_mime_types:
        mimes = [m for m in allowed_mime_types if isinstance(m, str) and m.strip()]
        effective_mime = _normalize_mime_type(mime_type) or _normalize_mime_type(mimetypes.guess_type(clean_name)[0])
        if mimes and not _matches_mime(effective_mime, mimes):
            raise FileValidationError(
                f"File '{clean_name}' MIME type '{effective_mime or 'unknown'}' is not allowed "
                f"(allowed: {', '.join(mimes)})"
            )


class PluginFile:
    """Read-only file handle passed directly to plugins for `file` settings."""

    def __init__(
        self,
        *,
        name: str,
        size: int,
        mime_type: str | None = None,
        path: Path | None = None,
        data: bytes | None = None,
    ) -> None:
        if (path is None) == (data is None):
            raise ValueError("PluginFile requires exactly one of 'path' or 'data'")
        self.name = _sanitize_filename(name)
        self.size = int(size)
        guessed = mimetypes.guess_type(self.name)[0]
        self.mime_type = _normalize_mime_type(mime_type) or guessed or None
        self._path = path
        self._data = data
        self._sha256: str | None = None

    @classmethod
    def from_path(
        cls,
        path: str | os.PathLike[str],
        *,
        name: str | None = None,
        mime_type: str | None = None,
    ) -> "PluginFile":
        resolved = Path(path).expanduser()
        if not resolved.is_file():
            raise FileNotFoundError(f"Plugin file does not exist: {resolved.name}")
        stat = resolved.stat()
        display_name = _sanitize_filename(name) if name else _sanitize_filename(resolved.name)
        return cls(
            name=display_name,
            size=stat.st_size,
            mime_type=mime_type,
            path=resolved,
        )

    @classmethod
    def from_bytes(
        cls,
        data: bytes,
        *,
        name: str = "file",
        mime_type: str | None = None,
    ) -> "PluginFile":
        raw = bytes(data)
        return cls(
            name=_sanitize_filename(name),
            size=len(raw),
            mime_type=mime_type,
            data=raw,
        )

    def open(self, mode: Literal["rb", "r"] = "rb", encoding: str | None = None) -> BinaryIO | TextIO:
        if mode not in ("rb", "r"):
            raise ValueError(f"PluginFile handles are read-only (unsupported mode: {mode!r})")
        if self._path is not None:
            if mode == "r":
                return self._path.open("r", encoding=encoding or "utf-8")
            return self._path.open("rb")
        assert self._data is not None
        if mode == "r":
            return io.StringIO(self._data.decode(encoding or "utf-8"))
        return io.BytesIO(self._data)

    def read_bytes(self) -> bytes:
        if self._data is not None:
            return self._data
        assert self._path is not None
        return self._path.read_bytes()

    def read_text(self, encoding: str = "utf-8") -> str:
        return self.read_bytes().decode(encoding)

    @property
    def sha256(self) -> str:
        if self._sha256 is None:
            hasher = hashlib.sha256()
            with self.open("rb") as handle:
                while True:
                    chunk = handle.read(65_536)
                    if not chunk:
                        break
                    hasher.update(chunk)  # type: ignore[arg-type]
            self._sha256 = hasher.hexdigest()
        return self._sha256

    @contextmanager
    def as_temp_path(self) -> Iterator[Path]:
        if self._path is not None:
            yield self._path
            return
        assert self._data is not None
        suffix = Path(self.name).suffix
        if not re.fullmatch(r"\.[A-Za-z0-9._-]{1,24}", suffix):
            suffix = ""
        fd, tmp_name = tempfile.mkstemp(prefix="covas-file-", suffix=suffix)
        try:
            try:
                os.chmod(tmp_name, 0o600)
            except OSError:
                pass
            with os.fdopen(fd, "wb") as handle:
                handle.write(self._data)
            yield Path(tmp_name)
        finally:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass

    def to_base64(self) -> str:
        return base64.b64encode(self.read_bytes()).decode("ascii")

    def to_data_url(self) -> str:
        mime = self.mime_type or "application/octet-stream"
        encoded_name = quote(self.name, safe="")
        return f"data:{mime};name={encoded_name};base64,{self.to_base64()}"

    def to_inline_object(self) -> dict[str, Any]:
        return {
            "filename": self.name,
            "content_base64": self.to_base64(),
            "mime_type": self.mime_type or "application/octet-stream",
        }

    def __deepcopy__(self, memo: dict[int, Any]) -> "PluginFile":
        clone = PluginFile(
            name=self.name,
            size=self.size,
            mime_type=self.mime_type,
            path=self._path,
            data=self._data,
        )
        clone._sha256 = self._sha256
        memo[id(self)] = clone
        return clone

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, PluginFile):
            return NotImplemented
        return (
            self.name == other.name
            and self.size == other.size
            and self.mime_type == other.mime_type
            and self._path == other._path
            and self._data == other._data
        )

    def __repr__(self) -> str:
        return f"PluginFile(name={self.name!r}, size={self.size}, mime_type={self.mime_type!r})"


def load_plugin_file(value: Any, field: dict[str, Any] | None = None) -> PluginFile | None:
    """Hydrate a persisted `file` setting value into a validated PluginFile handle."""
    if value is None:
        return None
    if isinstance(value, PluginFile):
        if field is not None:
            validate_file_constraints(
                filename=value.name, size=value.size, mime_type=value.mime_type, field=field
            )
        return value
    if isinstance(value, str):
        cleaned = value.strip()
        if not cleaned:
            return None
        handle = PluginFile.from_path(cleaned)
        if field is not None:
            validate_file_constraints(
                filename=handle.name, size=handle.size, mime_type=handle.mime_type, field=field
            )
        return handle
    if isinstance(value, dict):
        raw_path = value.get("path")
        raw_b64 = value.get("data_base64") if "data_base64" in value else value.get("content_base64")
        raw_name = value.get("name") or value.get("filename")
        raw_mime = value.get("mime_type")
        if isinstance(raw_path, str) and raw_path.strip():
            handle = PluginFile.from_path(
                raw_path.strip(),
                name=str(raw_name) if isinstance(raw_name, str) and raw_name.strip() else None,
                mime_type=str(raw_mime) if isinstance(raw_mime, str) and raw_mime.strip() else None,
            )
        elif isinstance(raw_b64, str) and raw_b64.strip():
            b64_clean = "".join(raw_b64.split())
            max_bytes = field.get("max_size_bytes") if isinstance(field, dict) else None
            if isinstance(max_bytes, int) and max_bytes >= 0:
                max_b64_len = ((max_bytes + 2) // 3) * 4
                if len(b64_clean) > max_b64_len:
                    raise FileValidationError(f"Encoded file exceeds maximum size ({max_bytes} bytes)")
            try:
                decoded = base64.b64decode(b64_clean, validate=True)
            except Exception as exc:
                raise FileValidationError("Invalid base64 file content") from exc
            handle = PluginFile.from_bytes(
                decoded,
                name=str(raw_name) if isinstance(raw_name, str) and raw_name.strip() else "file",
                mime_type=str(raw_mime) if isinstance(raw_mime, str) and raw_mime.strip() else None,
            )
        else:
            return None
        if field is not None:
            validate_file_constraints(
                filename=handle.name, size=handle.size, mime_type=handle.mime_type, field=field
            )
        return handle
    raise FileValidationError(f"Unsupported file setting value type: {type(value).__name__}")


def hydrate_file_settings(
    grids: list['SettingsGrid'] | None,
    settings: dict[str, Any],
    *,
    strict: bool = True,
) -> dict[str, Any]:
    """Return a copy of settings with every `file` field hydrated into a PluginFile (or None)."""
    if not grids:
        return dict(settings)
    result = dict(settings)
    for grid in grids:
        for field in settings_fields(grid.get("fields", []) + grid.get("content", [])):
            if field.get("type") != "file":
                continue
            key = field.get("key")
            if not isinstance(key, str) or key not in result:
                continue
            raw_val = result.get(key)
            if raw_val is None or raw_val == "":
                result[key] = None
                continue
            try:
                result[key] = load_plugin_file(raw_val, dict(field))
            except Exception as exc:
                if strict:
                    raise
                try:
                    from .Logger import log
                    log("warning", f"Ignoring invalid file setting '{key}': {exc}")
                except Exception:
                    pass
                result[key] = None
    return result

class SettingsGrid(TypedDict):
    """Defines a grid of settings for a plugin."""
    key: str
    label: str
    fields: list[SettingsElement]
    content: NotRequired[list[UIComponent]]
    collapsible: NotRequired[bool]
    default_collapsed: NotRequired[bool]
    header_action: NotRequired[GridHeaderAction]

def settings_fields(elements: list[SettingsElement]) -> Iterator[UIComponent]:
    """Include hidden descendants when resolving defaults and persisted values."""
    for element in ui_fields(elements):
        if 'key' in element:
            yield element

class SettingsHeaderLink(TypedDict):
    text: str
    label: str
    url: str

def parse_plugin_provider(provider: str) -> tuple[str, str] | None:
    parts = provider.split(':', 2)
    if len(parts) != 3 or parts[0] != 'plugin':
        return None
    return parts[1], parts[2]


def resolve_voice_settings(
    grids: list[SettingsGrid], plugin_settings: dict[str, Any], character_settings: dict[str, Any],
) -> dict[str, Any]:
    """Merge voice defaults, plugin globals, and character overrides, in that order."""
    defaults = {
        field['key']: field['default_value']
        for grid in grids for field in ui_fields(grid['fields'] + grid.get('content', []))
        if 'default_value' in field
    }
    return {
        **defaults,
        **{key: value for key, value in plugin_settings.items() if value is not None},
        **{key: value for key, value in character_settings.items() if value is not None},
    }

class PluginSettings(TypedDict):
    """Used to define the settings for a plugin."""
    key: str
    label: str
    icon: str
    grids: list[SettingsGrid]
    tabs: NotRequired[list['SettingsTab']]
    header_link: NotRequired[SettingsHeaderLink]


class SettingsTab(TypedDict):
    key: str
    label: str
    grids: list[str]


class ApiKeyDetection(TypedDict, total=False):
    """Optional API-key format detection and recommended provider selections."""
    patterns: list[str]
    priority: int
    setting_key: str
    provider_selections: dict[str, str]
    # Omitted roles use application fallbacks; explicit "none" disables a role.
    settings_defaults: dict[str, Any]
    # Optional overrides of provider settings_config defaults collected by the app.


class ModelProviderDefinition(TypedDict):
    """
    Defines a model provider that a plugin can contribute.
    
    Plugins can provide LLM, VLM, STT, TTS, or Embedding model implementations
    that appear in the Advanced Settings provider dropdowns.
    """
    kind: Literal['llm', 'vlm', 'stt', 'tts', 'embedding']
    """The type of model this provider creates."""
    
    id: str
    """Unique identifier for this provider within the plugin."""
    
    label: str
    """Human-readable name shown in the UI dropdown."""
    
    settings_config: list[SettingsGrid]
    """
    Settings fields specific to this provider, rendered inline in Advanced Settings
    when this provider is selected. Values are stored in the plugin's settings namespace.
    """

    slots: NotRequired[list[Literal['llm', 'agent_llm', 'vision', 'stt', 'tts', 'embedding']]]
    """Application slots where this provider is available. Omitted preserves kind-based behavior."""

    api_key_detection: NotRequired[ApiKeyDetection]
    """Optional API-key detection metadata used by the settings UI."""

    voice_settings_config: NotRequired[list[SettingsGrid]]
    """Character voice settings use merged plugin globals with character values taking precedence.
    Use unique logical setting keys across the global and character schemas.
    """

    handles_speech_presentation: NotRequired[bool]
    """The TTS provider presents speech externally; omit host voice controls and overlay."""
