from __future__ import annotations

import re
from typing import Any

_TRANSFORM_PRESETS: dict[str, str] = {
    "percent": "*100",
    "ratio": "/100",
    "万_to_元": "*10000",
    "元_to_万": "/10000",
}

_BINARY_OPS = (
    (re.compile(r"^\*\s*([+-]?\d+(?:\.\d+)?(?:e[+-]?\d+)?)$", re.I), lambda value, factor: _as_number(value) * factor),
    (re.compile(r"^/\s*([+-]?\d+(?:\.\d+)?(?:e[+-]?\d+)?)$", re.I), lambda value, factor: _as_number(value) / factor),
    (re.compile(r"^\+\s*([+-]?\d+(?:\.\d+)?(?:e[+-]?\d+)?)$", re.I), lambda value, factor: _as_number(value) + factor),
    (re.compile(r"^-\s*([+-]?\d+(?:\.\d+)?(?:e[+-]?\d+)?)$", re.I), lambda value, factor: _as_number(value) - factor),
)


def normalize_transform(expr: str | None) -> str:
    text = "" if expr is None else str(expr).strip()
    if not text:
        return ""
    return _TRANSFORM_PRESETS.get(text, text)


def apply_transform(value: Any, transform: str | None) -> Any:
    expr = normalize_transform(transform)
    if not expr:
        return value
    if value in (None, ""):
        return value
    for pattern, operator in _BINARY_OPS:
        match = pattern.match(expr)
        if not match:
            continue
        return operator(value, float(match.group(1)))
    raise ValueError(f"不支持的转换公式：{expr}（可用 *100、/100、percent、ratio 等）")


def transform_preview(raw: Any, transform: str | None) -> str:
    expr = normalize_transform(transform)
    if not expr:
        return "" if raw in (None, "") else str(raw)
    try:
        result = apply_transform(raw, expr)
    except ValueError as exc:
        return str(exc)
    return f"{raw} → {result} ({expr})"


def _as_number(value: Any) -> float:
    if isinstance(value, bool):
        return float(int(value))
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", "")
    if not text:
        raise ValueError("empty value")
    if text.endswith("%"):
        return float(text[:-1].strip())
    return float(text)
