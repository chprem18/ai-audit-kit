"""A tiny YAML-subset parser, used only when PyYAML is unavailable.

Supports what ai-audit-kit config files need: nested mappings by
indentation, lists of mappings/scalars, inline ``[a, b]`` lists,
quoted strings, ints, floats, booleans and null. It is deliberately
small; configs that need full YAML should install PyYAML.
"""

from __future__ import annotations


def _scalar(raw: str):
    raw = raw.strip()
    if raw == "" or raw in ("~", "null", "Null", "NULL"):
        return None
    if raw in ("true", "True"):
        return True
    if raw in ("false", "False"):
        return False
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in ("'", '"'):
        return raw[1:-1]
    if raw.startswith("[") and raw.endswith("]"):
        inner = raw[1:-1].strip()
        if not inner:
            return []
        return [_scalar(part) for part in inner.split(",")]
    try:
        return int(raw)
    except ValueError:
        pass
    try:
        return float(raw)
    except ValueError:
        pass
    return raw


def _lines(text: str):
    out = []
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        out.append((indent, line.strip()))
    return out


def _parse_block(lines, i, indent):
    """Parse a block starting at lines[i] with the given indent."""
    if i >= len(lines):
        return None, i
    if lines[i][1].startswith("- "):
        items = []
        while i < len(lines) and lines[i][0] == indent and lines[i][1].startswith("- "):
            first = lines[i][1][2:].strip()
            if ":" in first and not first.startswith(("'", '"')):
                # list item that opens a mapping
                item_indent = indent + 2
                sub = [(item_indent, first)]
                i += 1
                while i < len(lines) and lines[i][0] >= item_indent:
                    sub.append(lines[i])
                    i += 1
                value, _ = _parse_block(sub, 0, item_indent)
                items.append(value)
            else:
                items.append(_scalar(first))
                i += 1
                # continuation lines of a scalar item are not supported
        return items, i
    mapping = {}
    while i < len(lines) and lines[i][0] == indent and not lines[i][1].startswith("- "):
        content = lines[i][1]
        key, _, rest = content.partition(":")
        key = key.strip()
        rest = rest.strip()
        i += 1
        if rest:
            mapping[key] = _scalar(rest)
        elif i < len(lines) and lines[i][0] > indent:
            value, i = _parse_block(lines, i, lines[i][0])
            mapping[key] = value
        else:
            mapping[key] = None
    return mapping, i


def load_yaml_subset(text: str):
    lines = _lines(text)
    if not lines:
        return {}
    value, _ = _parse_block(lines, 0, lines[0][0])
    return value


def load_config_text(text: str, filename: str = ""):
    """Load JSON or YAML config text, preferring PyYAML when installed."""
    if filename.endswith(".json"):
        import json

        return json.loads(text)
    try:
        import yaml

        return yaml.safe_load(text)
    except ImportError:
        return load_yaml_subset(text)
