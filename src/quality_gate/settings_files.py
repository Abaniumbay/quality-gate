"""Read tool configuration files (JSON, JSONC, TOML, YAML, INI) and list what a key path holds."""

from __future__ import annotations

import configparser
import json
import re
import tomllib
from typing import Any

import yaml

from .errors import Rejected

JSON_NAMES = (".eslintrc", ".c8rc", ".nycrc", ".babelrc")
INI_NAMES = (".coveragerc", ".flake8", "setup.cfg", "tox.ini", ".pylintrc", "pylintrc")


def kind_of(path: str) -> str | None:
    name = path.rsplit("/", 1)[-1]
    if name.endswith((".json", ".jsonc", ".json5")) or name in JSON_NAMES:
        return "json"
    if name.endswith(".toml"):
        return "toml"
    if name.endswith((".yaml", ".yml")):
        return "yaml"
    if name.endswith((".ini", ".cfg")) or name in INI_NAMES:
        return "ini"
    return None


def strip_jsonc(text: str) -> str:
    """Removes comments and trailing commas outside strings, so JSONC parses as JSON."""
    out: list[str] = []
    index, length = 0, len(text)
    while index < length:
        char = text[index]
        if char == '"':
            end = index + 1
            while end < length and text[end] != '"':
                end += 2 if text[end] == "\\" else 1
            out.append(text[index:end + 1])
            index = end + 1
        elif text.startswith("//", index):
            newline = text.find("\n", index)
            index = length if newline < 0 else newline
        elif text.startswith("/*", index):
            close = text.find("*/", index + 2)
            index = length if close < 0 else close + 2
        else:
            out.append(char)
            index += 1
    return re.sub(r",(\s*[}\]])", r"\1", "".join(out))


def _ini(text: str) -> dict[str, Any]:
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    parser.optionxform = str  # keep key case
    parser.read_string(text)
    result: dict[str, Any] = {}
    for section in parser.sections():
        result[section] = {
            key: [item.strip() for item in re.split(r"[\n,]", value) if item.strip()]
            for key, value in parser.items(section, raw=True)
        }
    return result


def load(path: str, text: str) -> Any:
    kind = kind_of(path)
    try:
        if kind == "json":
            return json.loads(strip_jsonc(text)) if text.strip() else {}
        if kind == "toml":
            return tomllib.loads(text)
        if kind == "yaml":
            return yaml.safe_load(text) or {}
        if kind == "ini":
            return _ini(text)
    except (ValueError, yaml.YAMLError, configparser.Error) as error:
        raise Rejected(f"{path} cannot be parsed: {error}") from error
    raise Rejected(f"{path}: keys can be read only from JSON, JSONC, TOML, YAML or INI files")


def at(data: Any, key: str) -> Any:
    """The value at a dotted key path, or None when it is not there.

    A segment matches a whole key first, so INI sections such as `coverage:run` and keys holding
    dots can be reached: `coverage:run.omit`, `tool.ruff.lint.per-file-ignores`.
    """
    current = data
    parts = key.split(".")
    index = 0
    while index < len(parts):
        if not isinstance(current, dict):
            return None
        for end in range(len(parts), index, -1):
            candidate = ".".join(parts[index:end])
            if candidate in current:
                current = current[candidate]
                index = end
                break
        else:
            return None
    return current


def _render(value: Any) -> str:
    return value if isinstance(value, str) else json.dumps(value, sort_keys=True)


def entries(value: Any) -> dict[str, str]:
    """What a value holds, as comparable entries: list items, or `key = value` pairs."""
    if value is None:
        return {}
    if isinstance(value, list):
        return {_render(item): _render(item) for item in value}
    if isinstance(value, dict):
        return {str(key): f"{key} = {_render(item)}" for key, item in value.items()}
    return {"": _render(value)}


def added_entries(before: Any, after: Any) -> list[str]:
    """Entries the key gained or changed between two versions of a file."""
    old, new = entries(before), entries(after)
    return [shown for key, shown in new.items() if key not in old or old[key] != shown]
