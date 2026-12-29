from typing import Any, List, Literal, Optional

from lib.Logger import ModelUsageStats
from lib.Models import OpenAILLMModel


def text_field(
    key: str,
    label: str,
    default_value: str,
    *,
    hidden: bool = False,
) -> dict[str, Any]:
    return {
        "key": key,
        "label": label,
        "type": "text",
        "readonly": False,
        "placeholder": None,
        "default_value": default_value,
        "max_length": None,
        "min_length": None,
        "hidden": hidden,
    }


def textarea_field(key: str, label: str, default_value: str, rows: int = 4) -> dict[str, Any]:
    return {
        "key": key,
        "label": label,
        "type": "textarea",
        "readonly": False,
        "placeholder": None,
        "default_value": default_value,
        "rows": rows,
        "cols": None,
    }


def number_field(
    key: str,
    label: str,
    default_value: float,
    minimum: float,
    maximum: float,
    step: float,
) -> dict[str, Any]:
    return {
        "key": key,
        "label": label,
        "type": "number",
        "readonly": False,
        "placeholder": None,
        "default_value": default_value,
        "min_value": minimum,
        "max_value": maximum,
        "step": step,
    }


def toggle_field(key: str, label: str, default_value: bool) -> dict[str, Any]:
    return {
        "key": key,
        "label": label,
        "type": "toggle",
        "readonly": False,
        "placeholder": None,
        "default_value": default_value,
    }


def file_field(
    key: str,
    label: str,
    *,
    default_value: str | dict[str, Any] | None = None,
    placeholder: str | None = None,
    max_size_bytes: int | None = None,
    min_size_bytes: int | None = None,
    allowed_extensions: list[str] | None = None,
    allowed_mime_types: list[str] | None = None,
    allowed_filenames: list[str] | None = None,
    filename_patterns: list[str] | None = None,
) -> dict[str, Any]:
    field: dict[str, Any] = {
        "key": key,
        "label": label,
        "type": "file",
        "readonly": False,
        "placeholder": placeholder,
        "default_value": default_value,
    }
    if max_size_bytes is not None:
        field["max_size_bytes"] = max_size_bytes
    if min_size_bytes is not None:
        field["min_size_bytes"] = min_size_bytes
    if allowed_extensions is not None:
        field["allowed_extensions"] = list(allowed_extensions)
    if allowed_mime_types is not None:
        field["allowed_mime_types"] = list(allowed_mime_types)
    if allowed_filenames is not None:
        field["allowed_filenames"] = list(allowed_filenames)
    if filename_patterns is not None:
        field["filename_patterns"] = list(filename_patterns)
    return field


def select_field(
    key: str,
    label: str,
    default_value: str,
    options: list[str],
) -> dict[str, Any]:
    return {
        "key": key,
        "label": label,
        "type": "select",
        "readonly": False,
        "placeholder": None,
        "default_value": default_value,
        "select_options": [
            {"key": option, "label": option.replace("_", " ").title(), "value": option, "disabled": False}
            for option in options
        ],
        "multi_select": False,
    }


def paragraph(content: str) -> dict[str, Any]:
    return {
        "key": "info",
        "label": None,
        "type": "paragraph",
        "readonly": True,
        "placeholder": None,
        "content": content,
    }


def notification(
    content: str,
    key: str,
    *,
    level: Literal["info", "warning", "error"] = "info",
    label: str | None = None,
) -> dict[str, Any]:
    return {
        "key": key,
        "label": label,
        "type": "notification",
        "readonly": True,
        "placeholder": None,
        "content": content,
        "level": level,
    }


def api_key(settings: dict[str, Any], prefix: str, shared_key: str = "api_key") -> str:
    return str(settings.get(shared_key) or settings.get(f"{prefix}_api_key") or "-")


def string_setting(settings: dict[str, Any], key: str, default: str) -> str:
    return str(settings.get(key) or default)


def float_setting(settings: dict[str, Any], key: str, default: float) -> float:
    try:
        value = settings.get(key, default)
        return default if value is None or value == "" else float(value)
    except (TypeError, ValueError):
        return default


def bool_setting(settings: dict[str, Any], key: str, default: bool) -> bool:
    value = settings.get(key, default)
    return value if isinstance(value, bool) else default


class ToolToggleOpenAILLMModel(OpenAILLMModel):
    def __init__(self, *args: Any, tools_enabled: bool = True, **kwargs: Any):
        super().__init__(*args, **kwargs)
        self.tools_enabled = tools_enabled

    def generate(
        self,
        messages: List[dict],
        tools: Optional[List[dict]] = None,
        tool_choice: Optional[Any] = None,
    ) -> tuple[str | None, List[Any] | None, ModelUsageStats]:
        return super().generate(
            messages,
            tools if self.tools_enabled else None,
            tool_choice if self.tools_enabled else None,
        )


def search_options(options: list[dict[str, Any]], query: str, limit: int) -> list[dict[str, Any]]:
    """Rank exact, prefix, substring, and fuzzy word matches without external I/O."""
    from difflib import SequenceMatcher
    import re

    query = query.casefold().strip()
    if not query:
        return options[:limit]
    ranked = []
    for index, option in enumerate(options):
        value = str(option['value']).casefold()
        label = option['label'].casefold()
        text = f'{value} {label}'
        if query == value:
            score = (0, 0)
        elif value.startswith(query):
            score = (1, len(value))
        elif query in text:
            score = (2, text.index(query))
        else:
            words = re.findall(r'\w+', text)
            tokens = query.split()
            similarities = [max((1.0 if token in word else SequenceMatcher(None, token, word).ratio()
                                 for word in words), default=0.0) for token in tokens]
            # Abbreviations also match characters in order, e.g. "gpt4m".
            compact = ''.join(re.findall(r'\w+', value))
            position = 0
            for character in ''.join(re.findall(r'\w+', query)):
                position = compact.find(character, position)
                if position < 0:
                    break
                position += 1
            if similarities and min(similarities) >= 0.65:
                score = (3, -sum(similarities))
            elif position > 0:
                score = (4, len(compact))
            else:
                continue
        ranked.append((score, index, option))
    return [option for _, _, option in sorted(ranked, key=lambda item: (item[0], item[1]))[:limit]]
