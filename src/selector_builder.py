from __future__ import annotations

from typing import Any


def css_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("'", "\\'")


def selector_from_attrs(tag: str, attrs: dict[str, str]) -> str:
    element_id = (attrs.get("id") or "").strip()
    if element_id:
        return f"#{css_escape(element_id)}"
    name = (attrs.get("name") or "").strip()
    if name:
        return f"{tag}[name='{css_escape(name)}']"
    classes = [part for part in (attrs.get("class") or "").split() if part]
    if classes:
        return f"{tag}.{'.'.join(css_escape(part) for part in classes[:2])}"
    return ""


def infer_pick_kind(tag: str, attrs: dict[str, str] | None = None) -> str | None:
    tag = tag.lower()
    attrs = attrs or {}
    if tag in {"input", "textarea", "select"}:
        input_type = (attrs.get("type") or "").lower()
        if input_type in ("hidden", "submit", "button", "reset", "file"):
            return None
        return "import"
    if tag == "table":
        return "table"
    if tag in {"span", "div", "p", "td", "th", "label", "strong"}:
        return "export"
    return "export"


def infer_field_type(tag: str, kind: str) -> str:
    tag = tag.lower()
    if kind == "import":
        if tag == "select":
            return "select"
        return "input"
    if kind == "table":
        return "table"
    return "text"


def element_label(attrs: dict[str, str], tag: str, text: str = "") -> str:
    for key in ("id", "name", "aria-label", "title", "placeholder", "value"):
        value = (attrs.get(key) or "").strip()
        if value:
            return value
    text = text.strip()
    if text:
        return text[:40] + ("…" if len(text) > 40 else "")
    return tag


def normalize_pick_payload(raw: dict[str, Any]) -> dict[str, Any]:
    pick_type = str(raw.get("type") or "element")
    page_meta = {
        "page_url": str(raw.get("page_url") or ""),
        "page_title": str(raw.get("page_title") or ""),
    }
    if pick_type == "table_anchor":
        return {
            "type": "table_anchor",
            "table_selector": str(raw.get("table_selector") or raw.get("selector") or ""),
            "anchor_row": int(raw.get("anchor_row") or 1),
            "anchor_col": int(raw.get("anchor_col") or 1),
            "label": str(raw.get("label") or "表格起点"),
            "table_index": int(raw.get("table_index") or 0),
            "tab_panel_id": str(raw.get("tab_panel_id") or ""),
            "tab_panel_label": str(raw.get("tab_panel_label") or ""),
            **page_meta,
        }
    kind = str(raw.get("kind") or infer_pick_kind(str(raw.get("tag") or ""), raw.get("attrs") or {}) or "export")
    tag = str(raw.get("tag") or "")
    return {
        "type": "element",
        "kind": kind,
        "selector": str(raw.get("selector") or ""),
        "tag": tag,
        "field_type": str(raw.get("field_type") or infer_field_type(tag, kind)),
        "label": str(raw.get("label") or tag),
        **page_meta,
    }
