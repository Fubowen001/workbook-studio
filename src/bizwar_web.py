from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass
from typing import Any, Callable, Literal

from .web_driver import (
    BrowserSession,
    DriverTimeoutError as PlaywrightTimeoutError,
    WebPage as Page,
    run_with_browser,
)

UserAction = Literal["retry", "continue", "skip", "done", "quit"]


@dataclass(frozen=True)
class BizwarContext:
    base_url: str
    gameid: str
    teamid: str
    periodid: str
    mode: str = "old"
    type_: str = "raw"

    def decision_url(self, part: str) -> str:
        return (
            f"{self.base_url}/games/decision?"
            f"gameid={self.gameid}&mode={self.mode}&part={part}"
            f"&periodid={self.periodid}&teamid={self.teamid}&type={self.type_}"
        )


def _ensure_dir(path: str) -> None:
    os.makedirs(path, exist_ok=True)


def _now_ts() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


def attach_dialog_handler(
    page: Page,
    log: list[dict[str, Any]],
    *,
    auto_accept: bool = True,
    on_dialog: Callable[[str], None] | None = None,
    ask_action: Callable[[str | None], UserAction] | None = None,
) -> None:
    try:
        page._tab.set.auto_handle_alert(auto_accept and ask_action is None)
    except Exception:
        pass
    if on_dialog and auto_accept and ask_action is None:
        # DrissionPage auto-accepts alerts; log via callback on next interaction if needed.
        return
    if ask_action is not None:
        try:
            page._tab.set.auto_handle_alert(False)
        except Exception:
            pass


def launch_browser(*_args, **_kwargs):
    raise RuntimeError("launch_browser 已弃用，请使用 open_local_browser()")


def new_context(browser: Any, storage_state: str | None = None) -> BrowserSession:
    if hasattr(browser, "context"):
        return browser.context
    return BrowserSession("state/browser_profile")


def open_page(
    browser: Page,
    *,
    storage_state: str | None = None,
) -> tuple[BrowserSession, Page]:
    return browser.context, browser


def save_storage_state(ctx: BrowserSession, path: str) -> None:
    ctx.storage_state(path)


def is_logged_in(page: Page) -> bool:
    if page.locator("#welcome_user").count() > 0:
        return True
    if page.locator("a[href*='/games/mygames']").count() > 0:
        return True
    return False


def goto_and_wait(page: Page, url: str, *, step_delay_ms: int = 0) -> None:
    page.goto(url, wait_until="domcontentloaded")
    _wait_until_location(page, url, timeout_sec=12)
    if "bizwar.cn" in url and "part=" in url:
        _wait_for_bizwar_decision_shell(page, expected_url=url)
    pause_operation(page, step_delay_ms)


def _current_href(page: Page) -> str:
    try:
        href = page.evaluate("(unused) => String(location.href || '')", 0)
        return str(href or "")
    except Exception:
        return ""


def _url_part_matches(href: str, expected_url: str) -> bool:
    if not expected_url:
        return True
    if not href:
        return False
    expected = expected_url.strip()
    if expected and expected in href:
        return True
    match = re.search(r"[?&]part=([^&]+)", expected)
    if not match:
        return expected.split("?", 1)[0] in href
    part = match.group(1)
    return f"part={part}" in href


def _wait_until_location(page: Page, url: str, *, timeout_sec: float = 12) -> None:
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        if _url_part_matches(_current_href(page), url):
            return
        page.wait_for_timeout(120)


def _decision_shell_info(page: Page) -> dict[str, Any]:
    try:
        raw = page.evaluate(
            """(sel) => {
                const root = document.querySelector(sel);
                if (!root) return {hasRoot: false, tables: 0, editors: 0};
                return {
                    hasRoot: true,
                    tables: root.querySelectorAll("table").length,
                    editors: root.querySelectorAll(
                        "input:not([type='hidden']):not([type='submit']):not([type='button']):not([type='reset']), textarea, select"
                    ).length,
                };
            }""",
            "#decisions",
        )
        if isinstance(raw, dict):
            return raw
    except Exception:
        pass
    return {"hasRoot": False, "tables": 0, "editors": 0}


def _wait_for_bizwar_decision_shell(
    page: Page,
    *,
    timeout_sec: float = 25,
    expected_url: str = "",
) -> None:
    """Wait until bizwar decision page injects a stable #decisions shell."""
    deadline = time.time() + timeout_sec
    stable = 0
    last = {"hasRoot": False, "tables": 0, "editors": 0}
    while time.time() < deadline:
        href_ok = _url_part_matches(_current_href(page), expected_url)
        last = _decision_shell_info(page)
        if href_ok and last.get("hasRoot") and int(last.get("tables") or 0) > 0:
            stable += 1
            if stable >= 2:
                return
        else:
            stable = 0
        page.wait_for_timeout(150)
    raise TimeoutError(
        "决策页 #decisions 未加载完成。"
        f" hasRoot={last.get('hasRoot')} tables={last.get('tables')}。"
        "请确认已打开正确页面且网络正常。"
    )


def ensure_logged_in(
    page: Page,
    base_url: str,
    *,
    storage_state_path: str,
    ctx_browser: BrowserSession,
    timeout_sec: int = 600,
) -> None:
    """Open site; if not logged in, wait for manual login then save state."""
    goto_and_wait(page, base_url.rstrip("/") + "/")
    if is_logged_in(page):
        print("已检测到登录状态，继续执行。", flush=True)
        return

    print("未检测到登录，请在 Chrome 中手动登录…", flush=True)
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        if is_logged_in(page):
            save_storage_state(ctx_browser, storage_state_path)
            print(f"登录成功，登录态已保存：{storage_state_path}", flush=True)
            return
        page.wait_for_timeout(1000)

    raise TimeoutError("等待登录超时，请重试")


def wait_for_manual_login(page: Page, base_url: str, timeout_sec: int = 300) -> None:
    goto_and_wait(page, base_url.rstrip("/") + "/")
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        if is_logged_in(page):
            return
        page.wait_for_timeout(1000)
    raise TimeoutError("等待登录超时，请重试 login 命令")


def pause_operation(page: Page, delay_ms: int) -> None:
    if delay_ms > 0:
        page.wait_for_timeout(delay_ms)


def _resolve_field_locator(page: Page, css: str, field_type: str = "input"):
    if field_type == "xpath_text":
        locator = page.locator(f"xpath={css}")
    else:
        locator = page.locator(css)
    return locator.first


def _truthy_value(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    if isinstance(value, (int, float)):
        return value != 0
    text = str(value).strip().lower()
    if text in {"", "0", "false", "no", "n", "off", "否", "未选", "未选中", "×", "x", "不选", "取消"}:
        return False
    if text in {"1", "true", "yes", "y", "on", "是", "选中", "√", "✔", "✓", "勾选", "勾"}:
        return True
    return True


def _css_attr_selector(name: str, value: str) -> str:
    escaped = str(value).replace("\\", "\\\\").replace('"', '\\"')
    return f'[{name}="{escaped}"]'


def _is_checkbox_scalar(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, bool):
        return True
    if isinstance(value, (int, float)):
        return value in (0, 1, 0.0, 1.0)
    text = str(value).strip().lower()
    return text in {
        "0",
        "1",
        "true",
        "false",
        "yes",
        "no",
        "y",
        "n",
        "on",
        "off",
        "是",
        "否",
        "选中",
        "未选",
        "未选中",
        "√",
        "✔",
        "✓",
        "×",
        "x",
        "勾选",
        "勾",
        "不选",
        "取消",
    }


def _values_look_like_checkbox_flags(values: list[list[Any]]) -> bool:
    scalars = 0
    others = 0
    for row in values:
        for value in row:
            if value is None or (isinstance(value, str) and not str(value).strip()):
                continue
            if _is_checkbox_scalar(value):
                scalars += 1
            else:
                others += 1
    # Allow occasional header text (e.g. 「配置工人」) mixed into a 0/1 column.
    return scalars > 0 and scalars >= max(others, 1)


def _map_row_values_to_editor_cols(
    row_values: list[Any],
    editor_cols: list[int],
) -> list[tuple[int, Any]]:
    if not editor_cols:
        return []
    skip = max(0, len(row_values) - len(editor_cols))
    pairs: list[tuple[int, Any]] = []
    for col_offset, value in enumerate(row_values):
        editor_index = col_offset - skip
        if editor_index < 0 or editor_index >= len(editor_cols):
            continue
        pairs.append((editor_cols[editor_index], value))
    return pairs


_TABLE_RESOLVE_EDITOR_TABLE_JS = """
    const editorSel = "input:not([type='hidden']):not([type='submit']):not([type='button']):not([type='reset']), textarea, select, [contenteditable='true']";
    let tableRoot = node;
    const firstEd = tableRoot && tableRoot.querySelector(editorSel);
    if (firstEd && firstEd.closest) {
      const owner = firstEd.closest("table");
      if (owner) tableRoot = owner;
    }
"""

_TABLE_FIRST_EDITOR_SCRIPT = """(node, opts) => {
""" + _TABLE_RESOLVE_EDITOR_TABLE_JS + """
    const prefer = ((opts && opts.prefer) || "").toLowerCase();
    const editorSelector =
      "input:not([type='hidden']):not([type='submit']):not([type='button']):not([type='reset']), textarea, select, [contenteditable='true']";
    const rows = Array.from(tableRoot.rows || []);
    for (let r = 0; r < rows.length; r++) {
      const row = rows[r];
      if (!row) continue;
      for (let c = 0; c < row.cells.length; c++) {
        const cell = row.cells[c];
        if (!cell) continue;
        let editor = null;
        if (prefer === "checkbox") {
          editor = cell.querySelector("input[type='checkbox']");
        } else if (prefer === "select") {
          editor = cell.querySelector("select");
        } else if (prefer === "radio") {
          editor = cell.querySelector("input[type='radio']");
        } else {
          editor = cell.querySelector(editorSelector);
        }
        if (!editor) continue;
        const tag = editor.tagName.toLowerCase();
        const type = tag === "input" ? (editor.type || "text").toLowerCase() : tag;
        return { row: r + 1, col: c + 1, type };
      }
    }
    return null;
}"""

_TABLE_CELL_HAS_EDITOR_SCRIPT = """(node, opts) => {
    const editorSelector =
      "input:not([type='hidden']):not([type='submit']):not([type='button']):not([type='reset']), textarea, select, [contenteditable='true']";
    const row = node.rows[(opts.row || 1) - 1];
    if (!row) return false;
    const cell = row.cells[(opts.col || 1) - 1];
    return !!(cell && cell.querySelector(editorSelector));
}"""

_TABLE_CELL_EDITOR_TYPE_SCRIPT = """(node, opts) => {
    const editorSelector =
      "input:not([type='hidden']):not([type='submit']):not([type='button']):not([type='reset']), textarea, select, [contenteditable='true']";
    const row = node.rows[(opts.row || 1) - 1];
    if (!row) return "";
    const cell = row.cells[(opts.col || 1) - 1];
    if (!cell) return "";
    // Prefer checkbox when hidden+checkbox share a cell (Rails-style).
    const checkbox = cell.querySelector("input[type='checkbox']");
    if (checkbox) return "checkbox";
    const editor = cell.querySelector(editorSelector);
    if (!editor) return "";
    const tag = editor.tagName.toLowerCase();
    return tag === "input" ? (editor.type || "text").toLowerCase() : tag;
}"""

_TABLE_SINGLE_COL_DATA_START_SCRIPT = """(node, opts) => {
""" + _TABLE_RESOLVE_EDITOR_TABLE_JS + """
    const editorSelector =
      "input:not([type='hidden']):not([type='submit']):not([type='button']):not([type='reset']), textarea, select, [contenteditable='true']";
    const rows = Array.from(tableRoot.rows || []);
    const col = Math.max((opts.col || 1) - 1, 0);
    const from = Math.max((opts.fromRow || 1) - 1, 0);
    let editorRow = -1;
    // Search at/below fromRow so summary text inputs above a checkbox column
    // (e.g. 辞退工人 in 用工管理 col 6) are not treated as the column start.
    for (let r = from; r < rows.length; r++) {
      const row = rows[r];
      if (!row || col >= row.cells.length) continue;
      if (row.cells[col] && row.cells[col].querySelector(editorSelector)) {
        editorRow = r;
        break;
      }
    }
    if (editorRow < 0) return null;

    // Include leading no-control data rows in this column (e.g. 完成研发 with empty
    // 研发决策 cell) so Excel stays 1:1 with each <tr>. Stop at section titles (th /
    // colspan), column-header labels, or another editor above (do not jump into
    // unrelated summary fields in the same column index).
    let start = editorRow;
    while (start > 0) {
      const prev = rows[start - 1];
      if (!prev || col >= prev.cells.length || !prev.cells[col]) break;
      if (prev.querySelector("th")) break;
      let wideTitle = false;
      for (let c = 0; c < prev.cells.length; c++) {
        const cell = prev.cells[c];
        if (cell && cell.colSpan > 1) {
          wideTitle = true;
          break;
        }
      }
      if (wideTitle) break;
      const cell = prev.cells[col];
      if (cell.querySelector(editorSelector)) break;
      const text = (cell.innerText || cell.textContent || "").trim();
      if (text) break;
      start -= 1;
    }
    return { row: start + 1, col: col + 1 };
}"""


_TABLE_COL_FIRST_EDITOR_SCRIPT = """(node, opts) => {
""" + _TABLE_RESOLVE_EDITOR_TABLE_JS + """
    const prefer = ((opts && opts.prefer) || "").toLowerCase();
    const editorSelector =
      "input:not([type='hidden']):not([type='submit']):not([type='button']):not([type='reset']), textarea, select, [contenteditable='true']";
    const rows = Array.from(tableRoot.rows || []);
    const col = Math.max((opts.col || 1) - 1, 0);
    const from = Math.max((opts.fromRow || 1) - 1, 0);
    for (let r = from; r < rows.length; r++) {
      const row = rows[r];
      if (!row || col >= row.cells.length) continue;
      const cell = row.cells[col];
      if (!cell) continue;
      let editor = null;
      if (prefer === "checkbox") {
        editor = cell.querySelector("input[type='checkbox']");
      } else if (prefer === "select") {
        editor = cell.querySelector("select");
      } else if (prefer === "radio") {
        editor = cell.querySelector("input[type='radio']");
      } else {
        editor = cell.querySelector(editorSelector);
      }
      if (!editor) continue;
      const tag = editor.tagName.toLowerCase();
      const type = tag === "input" ? (editor.type || "text").toLowerCase() : tag;
      return { row: r + 1, col: col + 1, type };
    }
    return null;
}"""


def _table_first_editor(
    table, *, prefer: str = ""
) -> tuple[int, int, str] | None:
    result = table.evaluate(_TABLE_FIRST_EDITOR_SCRIPT, {"prefer": prefer or ""})
    if not result:
        return None
    return int(result["row"]), int(result["col"]), str(result.get("type") or "")


def _table_col_first_editor(
    table, col: int, *, from_row: int = 1, prefer: str = ""
) -> tuple[int, int, str] | None:
    result = table.evaluate(
        _TABLE_COL_FIRST_EDITOR_SCRIPT,
        {"col": max(col, 1), "fromRow": max(from_row, 1), "prefer": prefer or ""},
    )
    if not result:
        return None
    return int(result["row"]), int(result["col"]), str(result.get("type") or "")


def _table_cell_has_editor(table, row: int, col: int) -> bool:
    return bool(
        table.evaluate(
            _TABLE_CELL_HAS_EDITOR_SCRIPT,
            {"row": max(row, 1), "col": max(col, 1)},
        )
    )


def _table_cell_editor_type(table, row: int, col: int) -> str:
    return str(
        table.evaluate(
            _TABLE_CELL_EDITOR_TYPE_SCRIPT,
            {"row": max(row, 1), "col": max(col, 1)},
        )
        or ""
    )


def _snap_anchor_for_editor_column(
    table,
    anchor_row: int,
    anchor_col: int,
    *,
    log: Callable[[str], None] | None = None,
) -> tuple[int, int]:
    """Align to the first editable single column (text / checkbox / select)."""
    editor_type = _table_cell_editor_type(table, anchor_row, anchor_col)
    from_row = anchor_row
    editor_col = anchor_col

    if editor_type == "checkbox":
        pass
    elif editor_type == "select":
        pass
    elif editor_type == "radio":
        pass
    elif editor_type:
        # Text/number summary field: if this column has checkbox/select below,
        # those are the real single-column import target (配置工人 / 研发决策).
        below = (
            _table_col_first_editor(
                table, editor_col, from_row=anchor_row + 1, prefer="checkbox"
            )
            or _table_col_first_editor(
                table, editor_col, from_row=anchor_row + 1, prefer="select"
            )
            or _table_col_first_editor(
                table, editor_col, from_row=anchor_row + 1, prefer="radio"
            )
        )
        if below:
            from_row, editor_col, editor_type = below
        # else keep text field at anchor as the import start
    else:
        first = (
            _table_first_editor(table, prefer="checkbox")
            or _table_first_editor(table, prefer="select")
            or _table_first_editor(table, prefer="radio")
            or _table_first_editor(table)
        )
        if not first:
            return anchor_row, anchor_col
        from_row, editor_col, editor_type = first

    start = table.evaluate(
        _TABLE_SINGLE_COL_DATA_START_SCRIPT,
        {"col": editor_col, "fromRow": from_row},
    )
    if not start:
        return anchor_row, anchor_col
    snapped = (int(start["row"]), int(start["col"]))
    if log and snapped != (anchor_row, anchor_col):
        kind = editor_type or "可录入"
        log(
            f"  表格起点 R{anchor_row}C{anchor_col} 已自动对齐到"
            f" {kind} 列数据起点 R{snapped[0]}C{snapped[1]}"
        )
    return snapped


def _snap_anchor_for_single_column_import(
    table,
    anchor_row: int,
    anchor_col: int,
    *,
    column_count: int,
    log: Callable[[str], None] | None = None,
) -> tuple[int, int]:
    """Align import block to the first editable editor columns.

    - column_count == 1: prefer checkbox/select column data start (legacy behavior)
    - column_count >= 2: find first select/checkbox/radio cell that has enough
      editable neighbors to the right (生产排班: 转产 select + 加班 checkbox).
      If no contiguous editor block exists (single input column plus labels), fall back
      to single-column snap so Excel width does not leave the anchor at R1C1.
    """
    column_count = max(int(column_count or 1), 1)
    if column_count >= 2:
        return _snap_anchor_for_editor_block(
            table,
            anchor_row,
            anchor_col,
            column_count=column_count,
            log=log,
        )
    return _snap_anchor_for_editor_column(
        table,
        anchor_row,
        anchor_col,
        log=log,
    )


_TABLE_EDITOR_BLOCK_START_SCRIPT = """(node, opts) => {
""" + _TABLE_RESOLVE_EDITOR_TABLE_JS + """
    const width = Math.max((opts && opts.width) || 2, 1);
    const preferFirst = ((opts && opts.preferFirst) || "select").toLowerCase();
    const editorSelector =
      "input:not([type='hidden']):not([type='submit']):not([type='button']):not([type='reset']), textarea, select, [contenteditable='true']";
    const rows = Array.from(tableRoot.rows || []);
    const cellType = (cell) => {
      if (!cell) return "";
      const checkbox = cell.querySelector("input[type='checkbox']");
      if (checkbox) return "checkbox";
      const radio = cell.querySelector("input[type='radio']");
      if (radio) return "radio";
      const editor = cell.querySelector(editorSelector);
      if (!editor) return "";
      const tag = editor.tagName.toLowerCase();
      return tag === "input" ? (editor.type || "text").toLowerCase() : tag;
    };
    const isEditor = (type) => type === "select" || type === "checkbox" || type === "radio" || type === "text" || type === "number" || type === "textarea";
    for (let r = 0; r < rows.length; r++) {
      const row = rows[r];
      if (!row) continue;
      for (let c = 0; c < row.cells.length; c++) {
        const types = [];
        let ok = true;
        for (let w = 0; w < width; w++) {
          const type = cellType(row.cells[c + w]);
          if (!isEditor(type)) { ok = false; break; }
          types.push(type);
        }
        if (!ok) continue;
        if (preferFirst === "select" && types[0] !== "select") continue;
        if (preferFirst === "checkbox" && types[0] !== "checkbox") continue;
        return { row: r + 1, col: c + 1, types };
      }
    }
    // Fallback: any editable block of the requested width.
    for (let r = 0; r < rows.length; r++) {
      const row = rows[r];
      if (!row) continue;
      for (let c = 0; c < row.cells.length; c++) {
        let ok = true;
        for (let w = 0; w < width; w++) {
          if (!isEditor(cellType(row.cells[c + w]))) { ok = false; break; }
        }
        if (ok) return { row: r + 1, col: c + 1, types: [] };
      }
    }
    return null;
}"""


def _snap_anchor_for_editor_block(
    table,
    anchor_row: int,
    anchor_col: int,
    *,
    column_count: int,
    log: Callable[[str], None] | None = None,
) -> tuple[int, int]:
    types_at_anchor = [
        _table_cell_editor_type(table, anchor_row, anchor_col + offset)
        for offset in range(column_count)
    ]
    if all(
        editor_type in {"select", "checkbox", "radio", "text", "number", "textarea"}
        for editor_type in types_at_anchor
    ):
        return anchor_row, anchor_col

    start = table.evaluate(
        _TABLE_EDITOR_BLOCK_START_SCRIPT,
        {"width": column_count, "preferFirst": "select"},
    )
    if not start:
        start = table.evaluate(
            _TABLE_EDITOR_BLOCK_START_SCRIPT,
            {"width": column_count, "preferFirst": ""},
        )
    if not start:
        # Tables whose Excel width includes a trailing label column (本期 + 上期)
        # width past a single input column (本期 + 上期). Falling back keeps alignment
        # on the first editable column instead of leaving R1C1.
        if log:
            log(
                f"  未找到连续 {column_count} 列可录入控件，回退到单列对齐"
            )
        return _snap_anchor_for_editor_column(
            table,
            anchor_row,
            anchor_col,
            log=log,
        )
    snapped = (int(start["row"]), int(start["col"]))
    if log and snapped != (anchor_row, anchor_col):
        log(
            f"  表格起点 R{anchor_row}C{anchor_col} 已自动对齐到"
            f" 可录入区块 R{snapped[0]}C{snapped[1]}（{column_count} 列）"
        )
    return snapped


# Backwards-compatible aliases used by older call sites / tests.
def _table_first_checkbox(table) -> tuple[int, int] | None:
    first = _table_first_editor(table, prefer="checkbox")
    if not first:
        return None
    return first[0], first[1]


def _table_cell_has_checkbox(table, row: int, col: int) -> bool:
    return _table_cell_editor_type(table, row, col) == "checkbox"


def _snap_anchor_for_checkbox_column(
    table,
    anchor_row: int,
    anchor_col: int,
    *,
    column_count: int,
    log: Callable[[str], None] | None = None,
) -> tuple[int, int]:
    return _snap_anchor_for_single_column_import(
        table,
        anchor_row,
        anchor_col,
        column_count=column_count,
        log=log,
    )


_EDITABLE_SELECTOR = (
    "input:not([type='hidden']):not([type='submit']):not([type='button']):not([type='reset']), "
    "textarea, select, [contenteditable='true']"
)


def _resolve_editable_locator(locator):
    try:
        match_count = locator.count()
    except Exception:
        match_count = 1
    if match_count > 1:
        # Prefer checkbox when a cell/list mixes controls.
        for index in range(match_count):
            candidate = locator.nth(index)
            try:
                tag = candidate.evaluate("(node) => node.tagName.toLowerCase()")
            except Exception:
                continue
            if tag == "input":
                input_type = candidate.evaluate("(node) => (node.type || '').toLowerCase()")
                if input_type == "checkbox":
                    return candidate
        for index in range(match_count):
            candidate = locator.nth(index)
            try:
                tag = candidate.evaluate("(node) => node.tagName.toLowerCase()")
            except Exception:
                continue
            if tag == "input":
                input_type = candidate.evaluate("(node) => (node.type || '').toLowerCase()")
                if input_type not in {"hidden", "submit", "button", "reset"}:
                    return candidate
            elif tag in {"textarea", "select"}:
                return candidate
            elif candidate.evaluate("(node) => node.isContentEditable"):
                return candidate

    tag = locator.evaluate("(node) => node.tagName.toLowerCase()")
    if tag == "input":
        input_type = locator.evaluate("(node) => (node.type || '').toLowerCase()")
        if input_type not in {"hidden", "submit", "button", "reset"}:
            return locator
    elif tag in {"textarea", "select"}:
        return locator
    if locator.evaluate("(node) => node.isContentEditable"):
        return locator
    # Rails-style: hidden + checkbox share a cell — always target the checkbox.
    checkbox = locator.locator("input[type='checkbox']").first
    if checkbox.count() > 0:
        return checkbox
    nested = locator.locator(_EDITABLE_SELECTOR).first
    if nested.count() > 0:
        return nested
    return locator


_SELECT_ATTEMPT_TIMEOUT_MS = 1200
_SELECT_WAIT_ATTACHED_MS = 2500
_FIELD_WAIT_VISIBLE_MS = 3500
_CLICK_WAIT_VISIBLE_MS = 5000


def _values_equal(left: Any, right: Any) -> bool:
    if left is None and right is None:
        return True
    left_text = str(left).strip()
    right_text = str(right).strip()
    if left_text == right_text:
        return True
    try:
        return float(left_text.replace(",", "")) == float(right_text.replace(",", ""))
    except (TypeError, ValueError):
        return False


def _select_value_candidates(text: str) -> list[str]:
    candidates: list[str] = []
    seen: set[str] = set()

    def add(item: str) -> None:
        key = item.strip()
        if key and key not in seen:
            seen.add(key)
            candidates.append(key)

    add(text)
    # Full-width digits → ASCII
    add(text.translate(str.maketrans("０１２３４５６７８９", "0123456789")))
    try:
        number = float(text.replace(",", ""))
        if number == int(number):
            add(str(int(number)))
        add(f"{number:g}")
    except ValueError:
        pass
    return candidates


def _resolve_select_value(target, wanted: str) -> str | None:
    return target.evaluate(
        """(el, wanted) => {
            const wants = String(wanted ?? "").trim();
            if (!wants) return null;
            const options = Array.from(el.options || []);
            const norm = (v) => String(v ?? "").trim().replace(/\\s+/g, "");
            const wantNorm = norm(wants);
            const matchExact = (left, right) => norm(left) === norm(right);
            for (const opt of options) {
                if (matchExact(opt.value, wants) || matchExact(opt.text, wants)) {
                    return opt.value;
                }
            }
            const wantNum = Number(wants.replace(/,/g, ""));
            if (!Number.isNaN(wantNum)) {
                for (const opt of options) {
                    const valueNum = Number(String(opt.value).replace(/,/g, ""));
                    if (!Number.isNaN(valueNum) && valueNum === wantNum) return opt.value;
                    const textNum = Number(String(opt.text).replace(/,/g, ""));
                    if (!Number.isNaN(textNum) && textNum === wantNum) return opt.value;
                }
            }
            // Contains / suffix match for labels like "租赁半自动生产线"
            for (const opt of options) {
                const valueNorm = norm(opt.value);
                const textNorm = norm(opt.text);
                if (!wantNorm) continue;
                if (textNorm.includes(wantNorm) || wantNorm.includes(textNorm)) {
                    if (textNorm && wantNorm) return opt.value;
                }
                if (valueNorm && (valueNorm === wantNorm)) return opt.value;
            }
            return null;
        }""",
        wanted,
    )


def _apply_select_value_js(target, resolved: str) -> bool:
    return target.evaluate(
        """(el, v) => {
            const next = String(v);
            if (String(el.value) === next) return false;
            el.value = next;
            el.dispatchEvent(new Event('change', { bubbles: true }));
            el.dispatchEvent(new Event('input', { bubbles: true }));
            return true;
        }""",
        resolved,
    )


def _fill_select_locator(target, value: Any) -> bool:
    text = "" if value is None else str(value).strip()
    if not text:
        current = target.evaluate("(el) => String(el.value ?? '')")
        if not current:
            return False
        try:
            target.select_option(value="", timeout=_SELECT_ATTEMPT_TIMEOUT_MS)
            target.dispatch_event("change")
            return True
        except Exception as exc:
            raise RuntimeError("下拉框无法设置空值") from exc

    resolved = _resolve_select_value(target, text)
    if resolved is not None:
        if _apply_select_value_js(target, resolved):
            return True
        return False

    last_error: Exception | None = None
    for candidate in _select_value_candidates(text):
        resolved = _resolve_select_value(target, candidate)
        if resolved is not None and _apply_select_value_js(target, resolved):
            return True
        try:
            target.select_option(value=candidate, timeout=_SELECT_ATTEMPT_TIMEOUT_MS)
            target.dispatch_event("change")
            return True
        except PlaywrightTimeoutError:
            raise
        except Exception as exc:
            last_error = exc
    try:
        target.select_option(label=text, timeout=_SELECT_ATTEMPT_TIMEOUT_MS)
        target.dispatch_event("change")
        return True
    except PlaywrightTimeoutError:
        raise
    except Exception as exc:
        last_error = exc

    # BizWar 转产下拉会排除“原产”产品：Excel 码/名称若对应原产，选项里没有，应回退到「不转产」。
    same_product = target.evaluate(
        """(el, wanted) => {
            const wants = String(wanted ?? "").trim();
            if (!wants) return null;
            const options = Array.from(el.options || []);
            const hasZero = options.some(opt => String(opt.value).trim() === "0" || String(opt.text).includes("不转产"));
            if (!hasZero) return null;
            const prev = el.closest("td") && el.closest("td").previousElementSibling;
            const origin = String(prev && prev.textContent || "").replace(/\\s+/g, "");
            const wantNorm = wants.replace(/\\s+/g, "");
            const originHit = origin && wantNorm && (
              origin.includes(wantNorm) || wantNorm.includes(origin)
              || (origin.length >= 2 && wantNorm.includes(origin.slice(0, 2)))
            );
            // Numeric product code absent from options ⇒ treat as current product.
            const values = new Set(options.map(opt => String(opt.value).trim()));
            const asNum = Number(String(wants).replace(/,/g, ""));
            const missingCode = !Number.isNaN(asNum) && !values.has(String(asNum)) && !values.has(String(wants).trim());
            if (originHit || missingCode) {
              const zero = options.find(opt => String(opt.value).trim() === "0")
                || options.find(opt => String(opt.text).includes("不转产"));
              return zero ? zero.value : null;
            }
            return null;
        }""",
        text,
    )
    if same_product is not None:
        if _apply_select_value_js(target, str(same_product)):
            return True
        return False

    raise RuntimeError(f"下拉框无匹配选项：{text}") from last_error


# Nested helpers must not reuse the outer arrow params (host/payload): DrissionPage
# rewrites those identifiers globally before run_js.
_EDITOR_HELPERS_JS = r"""
  const CHECKBOX_FALSE = new Set(["", "0", "false", "no", "n", "off", "否", "未选", "未选中", "×", "x", "不选", "取消"]);
  const CHECKBOX_TRUE = new Set(["1", "true", "yes", "y", "on", "是", "选中", "√", "✔", "✓", "勾选", "勾"]);
  const CHECKBOX_SCALAR = new Set(["0", "1", "true", "false", "yes", "no", "y", "n", "on", "off", "是", "否", "选中", "未选", "未选中", "√", "✔", "✓", "×", "x", "勾选", "勾", "不选", "取消"]);
  const EDITOR_SEL = "input:not([type='hidden']):not([type='submit']):not([type='button']):not([type='reset']), textarea, select, [contenteditable='true']";
  const compact = (v) => String(v ?? "").trim().replace(/\s+/g, "");
  const asText = (v) => (v === null || v === undefined) ? "" : String(v).trim();
  let __changeQueue = null;
  let __silentFill = false;
  const fireChangeNow = (target) => {
    target.dispatchEvent(new Event("input", { bubbles: true }));
    target.dispatchEvent(new Event("change", { bubbles: true }));
  };
  const fireChange = (target) => {
    if (__silentFill) return;
    if (__changeQueue) { __changeQueue.push(target); return; }
    fireChangeNow(target);
  };
  const withDeferredChanges = (fn) => {
    __changeQueue = [];
    try { return fn(); }
    finally {
      const queued = __changeQueue || [];
      __changeQueue = null;
      const seen = new Set();
      for (const target of queued) {
        if (target && !seen.has(target)) {
          seen.add(target);
          fireChangeNow(target);
        }
      }
    }
  };
  const resolveEditorTable = (node) => {
    if (!node) return node;
    const ed = node.querySelector(EDITOR_SEL);
    if (!ed || !ed.closest) return node;
    return ed.closest("table") || node;
  };
  const isCheckboxScalar = (raw) => {
    if (raw === null || raw === undefined) return false;
    if (typeof raw === "boolean") return true;
    if (typeof raw === "number") return raw === 0 || raw === 1;
    return CHECKBOX_SCALAR.has(asText(raw).toLowerCase());
  };
  const truthyValue = (raw) => {
    if (typeof raw === "boolean") return raw;
    if (raw === null || raw === undefined) return false;
    if (typeof raw === "number") return raw !== 0;
    const text = asText(raw).toLowerCase();
    if (CHECKBOX_FALSE.has(text)) return false;
    if (CHECKBOX_TRUE.has(text)) return true;
    return true;
  };
  const valuesEqual = (left, right) => {
    const a = asText(left);
    const b = asText(right);
    if (a === b) return true;
    // Empty is not 0: Number("") === 0 would skip writing "" over "0.00".
    if (!a || !b) return false;
    const an = Number(a.replace(/,/g, ""));
    const bn = Number(b.replace(/,/g, ""));
    return !Number.isNaN(an) && !Number.isNaN(bn) && an === bn;
  };
  const findEditor = (root) => {
    if (!root || !root.tagName) return null;
    const tag = root.tagName.toLowerCase();
    if (tag === "select" || tag === "textarea") return root;
    if (tag === "input") {
      const t = String(root.type || "").toLowerCase();
      if (t === "hidden" || t === "submit" || t === "button" || t === "reset") return null;
      if (t === "file") return root;
      return root;
    }
    if (root.isContentEditable) return root;
    const ownTable = root.closest ? root.closest("table") : null;
    const belongsHere = (el) => !!(el && (!ownTable || el.closest("table") === ownTable));
    const checkbox = root.querySelector("input[type='checkbox']");
    if (belongsHere(checkbox)) return checkbox;
    const radio = root.querySelector("input[type='radio']");
    if (belongsHere(radio)) return radio;
    const editor = root.querySelector(EDITOR_SEL);
    if (belongsHere(editor)) return editor;
    return null;
  };
  const selectCandidates = (text) => {
    const out = [];
    const seen = new Set();
    const add = (item) => {
      const key = String(item ?? "").trim();
      if (key && !seen.has(key)) { seen.add(key); out.push(key); }
    };
    add(text);
    add(String(text).replace(/[０１２３４５６７８９]/g, (ch) => "0123456789"["０１２３４５６７８９".indexOf(ch)]));
    const n = Number(String(text).replace(/,/g, ""));
    if (!Number.isNaN(n)) {
      if (n === Math.trunc(n)) add(String(Math.trunc(n)));
      add(String(n));
    }
    return out;
  };
  const resolveSelectValue = (selectEl, wanted) => {
    const wants = asText(wanted);
    if (!wants) return null;
    const options = Array.from(selectEl.options || []);
    const wantNorm = compact(wants);
    for (const opt of options) {
      if (compact(opt.value) === compact(wants) || compact(opt.text) === compact(wants)) return opt.value;
    }
    const wantNum = Number(wants.replace(/,/g, ""));
    if (!Number.isNaN(wantNum)) {
      for (const opt of options) {
        const valueNum = Number(String(opt.value).replace(/,/g, ""));
        if (!Number.isNaN(valueNum) && valueNum === wantNum) return opt.value;
        const textNum = Number(String(opt.text).replace(/,/g, ""));
        if (!Number.isNaN(textNum) && textNum === wantNum) return opt.value;
      }
    }
    for (const opt of options) {
      const textNorm = compact(opt.text);
      if (!wantNorm || !textNorm) continue;
      if (textNorm.includes(wantNorm) || wantNorm.includes(textNorm)) return opt.value;
    }
    return null;
  };
  const sameProductFallback = (selectEl, wanted) => {
    const wants = asText(wanted);
    if (!wants) return null;
    const options = Array.from(selectEl.options || []);
    const hasZero = options.some((opt) => String(opt.value).trim() === "0" || String(opt.text).includes("不转产"));
    if (!hasZero) return null;
    const prev = selectEl.closest("td") && selectEl.closest("td").previousElementSibling;
    const origin = compact(prev && prev.textContent);
    const wantNorm = compact(wants);
    const originHit = origin && wantNorm && (
      origin.includes(wantNorm) || wantNorm.includes(origin)
      || (origin.length >= 2 && wantNorm.includes(origin.slice(0, 2)))
    );
    const values = new Set(options.map((opt) => String(opt.value).trim()));
    const asNum = Number(String(wants).replace(/,/g, ""));
    const missingCode = !Number.isNaN(asNum) && !values.has(String(asNum)) && !values.has(String(wants).trim());
    if (originHit || missingCode) {
      const zero = options.find((opt) => String(opt.value).trim() === "0")
        || options.find((opt) => String(opt.text).includes("不转产"));
      return zero ? zero.value : null;
    }
    return null;
  };
  const applySelect = (selectEl, resolved) => {
    const next = String(resolved);
    if (String(selectEl.value) === next) return false;
    selectEl.value = next;
    fireChange(selectEl);
    return true;
  };
  const fillSelect = (selectEl, raw) => {
    const text = asText(raw);
    if (!text) {
      if (!asText(selectEl.value)) return { changed: false, error: null };
      selectEl.value = "";
      fireChange(selectEl);
      return { changed: true, error: null };
    }
    let resolved = resolveSelectValue(selectEl, text);
    if (resolved !== null) return { changed: applySelect(selectEl, resolved), error: null };
    for (const candidate of selectCandidates(text)) {
      resolved = resolveSelectValue(selectEl, candidate);
      if (resolved !== null) return { changed: applySelect(selectEl, resolved), error: null };
    }
    const fallback = sameProductFallback(selectEl, text);
    if (fallback !== null) return { changed: applySelect(selectEl, fallback), error: null };
    return { changed: false, error: "下拉框无匹配选项：" + text };
  };
  const fillRadio = (radioEl, raw) => {
    const text = asText(raw);
    const groupName = String(radioEl.name || "").trim();
    let choice = radioEl;
    if (groupName && text) {
      const exact = document.querySelector(
        'input[type="radio"][name="' + groupName.replace(/"/g, '\\"') + '"][value="' + text.replace(/"/g, '\\"') + '"]'
      );
      if (exact) {
        choice = exact;
      } else {
        const radios = Array.from(document.querySelectorAll('input[type="radio"][name="' + groupName.replace(/"/g, '\\"') + '"]'));
        const wantNorm = compact(text);
        let hit = null;
        for (const radio of radios) {
          if (compact(radio.value) === wantNorm) { hit = radio; break; }
          const label = radio.closest("label")
            || (radio.id ? document.querySelector('label[for="' + radio.id + '"]') : null);
          const labelText = compact(label ? label.textContent : "");
          if (labelText && (labelText === wantNorm || labelText.includes(wantNorm) || wantNorm.includes(labelText))) {
            hit = radio; break;
          }
          const parentText = compact(radio.parentElement ? radio.parentElement.textContent : "");
          if (parentText && (parentText === wantNorm || parentText.includes(wantNorm))) {
            hit = radio; break;
          }
        }
        if (hit) choice = hit;
        else if (!isCheckboxScalar(text) || !truthyValue(text)) return { changed: false, error: null };
      }
    }
    if (choice.checked) return { changed: false, error: null };
    choice.checked = true;
    fireChange(choice);
    return { changed: true, error: null };
  };
  let __emptiedEditors = null;
  const fillNode = (root, raw) => {
    const target = findEditor(root);
    if (!target) return { changed: false, error: "不支持写入控件：<" + String((root && root.tagName) || "?").toLowerCase() + ">" };
    const tag = target.tagName.toLowerCase();
    if (tag === "select") return fillSelect(target, raw);
    if (tag === "input") {
      const inputType = String(target.type || "").toLowerCase();
      if (inputType === "checkbox") {
        if (raw === null || raw === undefined || asText(raw) === "") {
          if (!target.checked) return { changed: false, error: null };
          target.checked = false;
          fireChange(target);
          return { changed: true, error: null };
        }
        if (!isCheckboxScalar(raw)) return { changed: false, error: null };
        const desired = truthyValue(raw);
        if (!!target.checked === desired) return { changed: false, error: null };
        target.checked = desired;
        fireChange(target);
        return { changed: true, error: null };
      }
      if (inputType === "radio") return fillRadio(target, raw);
      if (inputType === "hidden" || inputType === "submit" || inputType === "button" || inputType === "reset") {
        return { changed: false, error: "不支持写入控件类型：input[" + inputType + "]" };
      }
      if (inputType === "file") return { changed: false, error: "不支持自动上传文件控件" };
    }
    if (tag === "input" || tag === "textarea" || target.isContentEditable) {
      const text = asText(raw);
      const current = target.isContentEditable ? asText(target.textContent) : asText(target.value);
      if (valuesEqual(current, text)) return { changed: false, error: null };
      if (target.isContentEditable) target.textContent = text;
      else target.value = text;
      if (__silentFill) return { changed: true, error: null };
      if (text) fireChange(target);
      else if (__emptiedEditors) __emptiedEditors.push(target);
      return { changed: true, error: null };
    }
    return { changed: false, error: "不支持写入控件：<" + tag + ">" };
  };
"""

_FILL_NODE_SCRIPT = "(host, payload) => {" + _EDITOR_HELPERS_JS + """
  return fillNode(host, payload);
}"""

_TABLE_WRITE_INNER = """
  const givenEl = (__TABLE_EL__ && __TABLE_EL__.rows)
    ? __TABLE_EL__
    : ((__TABLE_EL__ && __TABLE_EL__.closest) ? __TABLE_EL__.closest("table") : __TABLE_EL__);
  const rootEl = resolveEditorTable(givenEl);
  const rows = Array.from((rootEl && rootEl.rows) || []);
  const grid = [];
  for (let r = 0; r < rows.length; r++) {
    if (!grid[r]) grid[r] = [];
    const row = rows[r];
    if (!row) continue;
    let c = 0;
    for (let i = 0; i < row.cells.length; i++) {
      const cell = row.cells[i];
      while (grid[r][c]) c += 1;
      const rowSpan = Math.max(cell.rowSpan || 1, 1);
      const colSpan = Math.max(cell.colSpan || 1, 1);
      for (let dr = 0; dr < rowSpan; dr++) {
        if (!grid[r + dr]) grid[r + dr] = [];
        for (let dc = 0; dc < colSpan; dc++) {
          grid[r + dr][c + dc] = cell;
        }
      }
      c += colSpan;
    }
  }
  const writePayload = __PAYLOAD_EL__ || {};
  const values = Array.isArray(writePayload.values) ? writePayload.values : [];
  let startRow = Math.max((writePayload.anchorRow || 1) - 1, 0);
  let startCol = Math.max((writePayload.anchorCol || 1) - 1, 0);
  const cellHasOwnEditor = (cell) => {
    if (!cell || cell.closest("table") !== rootEl) return false;
    return !!findEditor(cell);
  };
  // If the caller still points at a header / layout cell, move to the first
  // real editor without consuming Excel rows.
  if (!cellHasOwnEditor(grid[startRow] && grid[startRow][startCol])) {
    let found = false;
    for (let r = startRow; r < rows.length && !found; r++) {
      const width = (grid[r] || []).length;
      const colBegin = (r === startRow) ? startCol : 0;
      for (let c = colBegin; c < width; c++) {
        if (cellHasOwnEditor(grid[r][c])) {
          startRow = r;
          startCol = c;
          found = true;
          break;
        }
      }
    }
  }
  const errors = [];
  let wrote = 0;
  let touched = 0;
  __emptiedEditors = [];
  const fillPositionalRows = () => {
    for (let rowOffset = 0; rowOffset < values.length; rowOffset++) {
      const rowValues = Array.isArray(values[rowOffset]) ? values[rowOffset] : [];
      for (let colOffset = 0; colOffset < rowValues.length; colOffset++) {
        const raw = rowValues[colOffset];
        const visualRow = startRow + rowOffset;
        const visualCol = startCol + colOffset;
        const cell = grid[visualRow] && grid[visualRow][visualCol];
        if (!cell) continue;
        if (cell.closest("table") !== rootEl) continue;
        if (!findEditor(cell)) continue;
        touched += 1;
        const result = fillNode(cell, raw);
        if (result && result.error) {
          errors.push({
            row: visualRow + 1,
            col: visualCol + 1,
            value: raw,
            message: result.error,
          });
          continue;
        }
        if (result && result.changed) wrote += 1;
      }
    }
  };
  withDeferredChanges(() => {
    fillPositionalRows();
  });
  for (const el of __emptiedEditors) {
    if (!el) continue;
    if (el.isContentEditable) el.textContent = "";
    else el.value = "";
  }
  __emptiedEditors = null;
  __silentFill = true;
  fillPositionalRows();
  __silentFill = false;
  __silentFill = false;
  return JSON.stringify({ wrote: wrote, errors: errors, touched: touched });
"""

_TABLE_WRITE_SCRIPT = (
    "(host, payload) => {"
    + _EDITOR_HELPERS_JS
    + _TABLE_WRITE_INNER.replace("__TABLE_EL__", "host").replace("__PAYLOAD_EL__", "payload")
    + "}"
)
_TABLE_WRITE_SCRIPT_RAW = (
    "return (function(payload) {"
    + _EDITOR_HELPERS_JS
    + _TABLE_WRITE_INNER.replace("__TABLE_EL__", "this").replace("__PAYLOAD_EL__", "payload")
    + "}).call(this, arguments[0]);"
)


def _table_write_script_embedded(payload: dict[str, Any]) -> str:
    blob = json.dumps(payload, ensure_ascii=False, default=str)
    return (
        _EDITOR_HELPERS_JS
        + _TABLE_WRITE_INNER.replace("__TABLE_EL__", "this").replace(
            "__PAYLOAD_EL__", f"({blob})"
        )
    )


def _is_drission_locator(locator) -> bool:
    page = getattr(locator, "_page", None) or getattr(locator, "page", None)
    return hasattr(page, "_tab")


def _coerce_table_write_result(raw: Any) -> dict[str, Any] | None:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            return None
    if isinstance(raw, dict) and "wrote" in raw:
        return {
            "wrote": int(raw.get("wrote") or 0),
            "errors": list(raw.get("errors") or []),
            "touched": int(raw.get("touched") or 0),
        }
    return None


def fill_field_locator(locator, value: Any) -> bool:
    try:
        result = locator.evaluate(_FILL_NODE_SCRIPT, value)
        if isinstance(result, dict):
            err = result.get("error")
            if err:
                raise RuntimeError(str(err))
            return bool(result.get("changed"))
    except RuntimeError:
        raise
    except Exception:
        pass
    return _fill_field_locator_legacy(locator, value)


def _fill_field_locator_legacy(locator, value: Any) -> bool:
    target = _resolve_editable_locator(locator)
    tag = target.evaluate("(node) => node.tagName.toLowerCase()")
    text = "" if value is None else str(value).strip()

    if tag == "select":
        return _fill_select_locator(target, value)

    if tag == "input":
        input_type = target.evaluate("(node) => (node.type || '').toLowerCase()")
        if input_type == "checkbox":
            if not _is_checkbox_scalar(value):
                return False
            desired = _truthy_value(value)
            if target.is_checked() == desired:
                return False
            target.set_checked(desired)
            target.dispatch_event("change")
            return True
        if input_type == "radio":
            group_name = (target.get_attribute("name") or "").strip()
            choice = target
            if group_name and text:
                matched = target.page.locator(
                    "input[type='radio']"
                    + _css_attr_selector("name", group_name)
                    + _css_attr_selector("value", text)
                )
                if matched.count() > 0:
                    choice = matched.first
                else:
                    # Match by visible label / adjacent text when Excel stores labels.
                    resolved = target.page.evaluate(
                        """(payload) => {
                            const name = payload && payload.name;
                            const wanted = payload && payload.wanted;
                            const wants = String(wanted ?? "").trim();
                            if (!name || !wants) return null;
                            const radios = Array.from(
                              document.querySelectorAll(`input[type='radio'][name="${name}"]`)
                            );
                            const norm = (v) => String(v ?? "").trim().replace(/\\s+/g, "");
                            const wantNorm = norm(wants);
                            for (const radio of radios) {
                              if (norm(radio.value) === wantNorm) return radio.value;
                              const label = radio.closest("label")
                                || (radio.id ? document.querySelector(`label[for="${radio.id}"]`) : null);
                              const labelText = norm(label ? label.textContent : "");
                              if (labelText && (labelText === wantNorm || labelText.includes(wantNorm) || wantNorm.includes(labelText))) {
                                return radio.value;
                              }
                              const parentText = norm(radio.parentElement ? radio.parentElement.textContent : "");
                              if (parentText && (parentText === wantNorm || parentText.includes(wantNorm))) {
                                return radio.value;
                              }
                            }
                            return null;
                        }""",
                        {"name": group_name, "wanted": text},
                    )
                    if resolved is not None:
                        matched = target.page.locator(
                            "input[type='radio']"
                            + _css_attr_selector("name", group_name)
                            + _css_attr_selector("value", str(resolved))
                        )
                        if matched.count() > 0:
                            choice = matched.first
                        else:
                            return False
                    else:
                        # No value/label match: only keep going for bare 0/1 style truthy flags.
                        if not _is_checkbox_scalar(text):
                            return False
                        if not _truthy_value(text):
                            return False
                        # Fall through and check the current radio target.
                        pass
            if choice.is_checked():
                return False
            choice.check()
            choice.dispatch_event("change")
            return True
        if input_type in {"hidden", "submit", "button", "reset"}:
            raise RuntimeError(f"不支持写入控件类型：input[{input_type}]")
        if input_type == "file":
            raise RuntimeError("不支持自动上传文件控件")

    if tag in {"input", "textarea"} or target.evaluate("(node) => node.isContentEditable"):
        current = target.input_value()
        if _values_equal(current, text):
            return False
        target.fill(text)
        target.dispatch_event("change")
        return True

    raise RuntimeError(f"不支持写入控件：<{tag}>")


def fill_input(page: Page, css: str, value: Any, *, step_delay_ms: int = 0) -> bool:
    if value is None or (isinstance(value, str) and not value.strip()):
        return False
    locator = _resolve_field_locator(page, css)
    try:
        if locator.count() == 0:
            locator.wait_for(state="attached", timeout=_SELECT_WAIT_ATTACHED_MS)
    except PlaywrightTimeoutError as exc:
        raise RuntimeError(f"页面字段不存在或不可访问：{css}") from exc
    if locator.count() == 0:
        raise RuntimeError(f"页面字段不存在或不可访问：{css}")
    try:
        changed = fill_field_locator(locator, value)
    except PlaywrightTimeoutError as exc:
        raise RuntimeError(f"页面字段不存在或不可访问：{css}") from exc
    if changed and step_delay_ms > 0:
        pause_operation(page, step_delay_ms)
    return changed


def read_field_value(page: Page, css: str, field_type: str = "input") -> str:
    locator = _resolve_field_locator(page, css, field_type)
    locator.wait_for(state="attached", timeout=15000)
    if field_type in ("input", "select"):
        return locator.input_value()
    if field_type in ("text", "xpath_text"):
        return locator.inner_text().strip()
    raise ValueError(f"Unsupported field_type: {field_type}")


def _panel_selector(tab_panel_id: str) -> str:
    if not tab_panel_id:
        return ""
    return tab_panel_id if tab_panel_id.startswith("#") else f"#{tab_panel_id}"


def _infer_tab_panel_id(table_selector: str) -> str:
    """Infer scope/panel id from selector. Prefer known report-tab ids over page shells.

    A bare ``#foo`` / ``table#foo`` that targets the table element itself is not a
    tab panel — only treat ``#id`` as a scope when the selector continues into
    descendants (e.g. ``#panel > table``), or when the id looks like a report tab.
    """
    text = (table_selector or "").strip()
    candidates = re.findall(r"#([A-Za-z0-9_-]+)", text)
    for candidate in candidates:
        if _looks_like_bootstrap_tab_id(candidate):
            return candidate
    for candidate in candidates:
        marker = f"#{candidate}"
        idx = text.find(marker)
        if idx < 0:
            continue
        after = text[idx + len(marker) :]
        if after and after[0] in " >.+[:#":
            return candidate
    return ""


def _looks_like_bootstrap_tab_id(panel_id: str) -> bool:
    if not panel_id:
        return False
    if panel_id in _PAGE_SHELL_IDS:
        return False
    return bool(
        re.match(r"(public_report_|private_report_)", panel_id)
        or panel_id in {"order", "public_report_finance", "public_report_series"}
    )


_PAGE_SHELL_IDS = frozenset(
    {
        "mygames_main",
        "decisions",
        "welcome_user",
    }
)


def _infer_table_index(table_selector: str) -> int:
    match = re.search(r"table:nth-of-type\((\d+)\)", table_selector or "")
    return int(match.group(1)) if match else 0


def _uses_table_index(table_selector: str, table_index: int) -> bool:
    """Only treat table_index as authoritative for generic nth-of-type selectors."""
    if table_index <= 0:
        return False
    selector = (table_selector or "").strip()
    if not selector:
        return True
    return bool(re.fullmatch(r"table:nth-of-type\(\d+\)", selector))


def is_report_tab_panel(tab_panel_id: str) -> bool:
    panel_id = (tab_panel_id or "").lstrip("#")
    return bool(panel_id) and panel_id not in _PAGE_SHELL_IDS and _looks_like_bootstrap_tab_id(panel_id)


def _relative_table_selector(table_selector: str, tab_panel_id: str) -> str:
    if not table_selector or not tab_panel_id:
        return table_selector
    panel = _panel_selector(tab_panel_id)
    for prefix in (f"{panel} > ", f"{panel}>"):
        if table_selector.startswith(prefix):
            return table_selector[len(prefix) :].lstrip()
    return table_selector


def _normalize_table_target(
    table_selector: str,
    table_index: int,
    tab_panel_id: str,
) -> tuple[str, int, str]:
    tab_panel_id = tab_panel_id or _infer_tab_panel_id(table_selector)
    if table_index <= 0:
        table_index = _infer_table_index(table_selector)
    if tab_panel_id:
        table_selector = _relative_table_selector(table_selector, tab_panel_id)
    return table_selector, table_index, tab_panel_id


def _panel_is_bootstrap_tab(page: Page, panel_selector: str) -> bool:
    panel = page.locator(panel_selector)
    if panel.count() == 0:
        return False
    return bool(
        panel.first.evaluate(
            "(node) => node.classList.contains('tab-pane') || node.getAttribute('role') === 'tabpanel'"
        )
    )


def _click_tab_for_panel(page: Page, panel_selector: str) -> bool:
    tab_link = page.locator(
        f'a[data-toggle="tab"][href="{panel_selector}"], '
        f'a[role="tab"][href="{panel_selector}"], '
        f'a[href="{panel_selector}"]'
    )
    if tab_link.count() > 0:
        tab_link.first.click()
        return True
    return bool(
        page.evaluate(
            """(selector) => {
                const link = document.querySelector(`a[href="${selector}"]`);
                if (!link) return false;
                link.click();
                return true;
            }""",
            panel_selector,
        )
    )


def _wait_for_panel_locator(
    page: Page,
    panel_selector: str,
    *,
    timeout_sec: float = 30,
):
    deadline = time.time() + timeout_sec
    locator = page.locator(panel_selector)
    while time.time() < deadline:
        if _panel_exists(page, panel_selector):
            try:
                locator.first.wait_for(state="attached", timeout=2000)
            except Exception:
                pass
            return locator
        page.wait_for_timeout(120)
    return None


def _wait_for_tab_link(page: Page, panel_selector: str, *, timeout_sec: float = 30) -> bool:
    deadline = time.time() + timeout_sec
    tab_link = page.locator(
        f'a[data-toggle="tab"][href="{panel_selector}"], '
        f'a[role="tab"][href="{panel_selector}"], '
        f'a[href="{panel_selector}"]'
    )
    while time.time() < deadline:
        if tab_link.count() > 0:
            return True
        page.wait_for_timeout(120)
    return False


def _count_tables_in_scope(page: Page, panel_selector: str) -> int:
    """Count tables under a panel; JS is more reliable than driver-specific CSS parsing."""
    try:
        return int(
            page.evaluate(
                """(sel) => {
                    const root = document.querySelector(sel);
                    if (!root) return 0;
                    return root.querySelectorAll("table").length;
                }""",
                panel_selector,
            )
            or 0
        )
    except Exception:
        return page.locator(f"{panel_selector} table").count()


def _panel_exists(page: Page, panel_selector: str) -> bool:
    try:
        return bool(
            page.evaluate(
                "(sel) => !!document.querySelector(sel)",
                panel_selector,
            )
        )
    except Exception:
        return page.locator(panel_selector).count() > 0


def _wait_for_tables_in_scope(
    page: Page,
    panel_selector: str,
    *,
    min_tables: int,
    timeout_sec: float = 30,
) -> None:
    if min_tables <= 0:
        page.wait_for_timeout(50)
        return
    deadline = time.time() + timeout_sec
    count = 0
    while time.time() < deadline:
        count = _count_tables_in_scope(page, panel_selector)
        if count >= min_tables:
            page.wait_for_timeout(50)
            return
        page.wait_for_timeout(120)
    raise TimeoutError(
        f"{panel_selector} 内表格未加载（需要至少 {min_tables} 个 table，当前 {count} 个）。"
        "请确认页面已打开且数据已显示。"
    )


def ensure_tab_panel(page: Page, tab_panel_id: str, *, min_tables: int = 0) -> None:
    if not tab_panel_id:
        return
    panel_selector = _panel_selector(tab_panel_id)
    panel_id = tab_panel_id.lstrip("#")
    expects_tab = _looks_like_bootstrap_tab_id(panel_id)

    panel = _wait_for_panel_locator(page, panel_selector, timeout_sec=8 if expects_tab else 15)
    has_tab_link = _wait_for_tab_link(page, panel_selector, timeout_sec=8 if panel is None else 0)

    if panel is None and not has_tab_link and expects_tab:
        has_tab_link = _wait_for_tab_link(page, panel_selector, timeout_sec=25)

    if panel is None and not has_tab_link:
        if panel_id in _PAGE_SHELL_IDS:
            shell = _wait_for_panel_locator(page, panel_selector, timeout_sec=20)
            if shell is None:
                raise RuntimeError(
                    f"未找到页面区域：{panel_selector}。"
                    "请确认已打开正确页面且页面加载完成。"
                )
            _wait_for_tables_in_scope(page, panel_selector, min_tables=min_tables)
            return
        raise RuntimeError(
            f"未找到页面区域：{panel_selector}。"
            "报表 Tab 可能尚未加载，请确认已登录并在浏览器中手动打开该 Tab 后重试。"
        )

    is_tab_panel = (
        _panel_is_bootstrap_tab(page, panel_selector)
        if panel is not None
        else expects_tab or has_tab_link
    )

    if is_tab_panel or has_tab_link or expects_tab:
        _click_tab_for_panel(page, panel_selector)
        try:
            page.wait_for_load_state("networkidle", timeout=12000)
        except Exception:
            pass
        panel = _wait_for_panel_locator(page, panel_selector, timeout_sec=30)
        if panel is None:
            raise RuntimeError(
                f"已尝试打开 Tab，但未加载面板：{panel_selector}。"
                "请确认该报表在当前页面可用。"
            )
        try:
            page.locator(
                f"{panel_selector}.active, {panel_selector}.tab-pane.active"
            ).first.wait_for(state="visible", timeout=10000)
        except Exception as exc:
            raise RuntimeError(
                f"Tab 面板未激活：{panel_selector}。"
                "请确认页面已加载完成，或手动打开该 Tab 后重试。"
            ) from exc
        _wait_for_tables_in_scope(page, panel_selector, min_tables=min_tables)
        return

    _wait_for_tables_in_scope(page, panel_selector, min_tables=min_tables)


def _table_scope(page: Page, tab_panel_id: str = ""):
    if tab_panel_id:
        selector = _panel_selector(tab_panel_id)
        panel_id = tab_panel_id.lstrip("#")
        deadline = time.time() + 12
        last_error = ""
        while time.time() < deadline:
            try:
                if _looks_like_bootstrap_tab_id(panel_id):
                    active = page.locator(
                        f"{selector}.active, {selector}.tab-pane.active"
                    )
                    if active.count() > 0:
                        return active.first
                    last_error = f"Tab 面板未激活：{selector}。"
                elif _panel_exists(page, selector):
                    panel = page.locator(selector)
                    try:
                        panel.first.wait_for(state="attached", timeout=1500)
                    except Exception:
                        pass
                    if panel.count() > 0:
                        return panel.first
                    last_error = f"未找到页面区域：{selector}。"
                else:
                    last_error = f"未找到页面区域：{selector}。"
            except Exception as exc:
                last_error = str(exc)
            page.wait_for_timeout(150)
        if panel_id in _PAGE_SHELL_IDS:
            raise RuntimeError(
                (last_error or f"未找到页面区域：{selector}。")
                + "请确认已打开正确页面且页面加载完成。"
            )
        if _looks_like_bootstrap_tab_id(panel_id):
            raise RuntimeError(
                (last_error or f"Tab 面板未激活：{selector}。")
                + "导出/录入前需先切换到对应报表 Tab。"
            )
        raise RuntimeError(
            (last_error or f"未找到页面区域：{selector}。")
            + "请确认绑定配置中的 Tab/区域 id 正确。"
        )
    active = page.locator(".tab-pane.active")
    if active.count() > 0:
        return active.first
    return page.locator("body")


def wait_for_scoped_table(
    page: Page,
    scope,
    *,
    table_index: int,
    table_selector: str,
    timeout_ms: int = 30000,
):
    deadline = time.time() + timeout_ms / 1000
    last_error = ""
    while time.time() < deadline:
        try:
            if _uses_table_index(table_selector, table_index):
                tables = scope.locator("table")
                if tables.count() >= table_index:
                    table = tables.nth(table_index - 1)
                    table.wait_for(state="visible", timeout=2000)
                    return table
            elif table_selector:
                table = scope.locator(table_selector).first
                if table.count() > 0:
                    table.wait_for(state="visible", timeout=2000)
                    return table
            elif table_index > 0:
                tables = scope.locator("table")
                if tables.count() >= table_index:
                    table = tables.nth(table_index - 1)
                    table.wait_for(state="visible", timeout=2000)
                    return table
            else:
                table = scope.locator("table").first
                if table.count() > 0:
                    table.wait_for(state="visible", timeout=2000)
                    return table
        except Exception as exc:
            last_error = str(exc)
        page.wait_for_timeout(120)

    hint = f"table_index={table_index}, selector={table_selector or '-'}"
    message = f"等待表格可见超时（{hint}）"
    if last_error:
        message += f"；最后错误：{last_error}"
    raise TimeoutError(message)


def _resolve_table(
    page: Page,
    table_selector: str,
    table_index: int = 0,
    tab_panel_id: str = "",
):
    table_selector, table_index, tab_panel_id = _normalize_table_target(
        table_selector,
        table_index,
        tab_panel_id,
    )
    min_tables = table_index if table_index > 0 else 1
    ensure_tab_panel(page, tab_panel_id, min_tables=min_tables if tab_panel_id else 0)
    scope = _table_scope(page, tab_panel_id)
    return wait_for_scoped_table(
        page,
        scope,
        table_index=table_index,
        table_selector=table_selector,
    )


_TABLE_READ_SCRIPT = """(node, opts) => {
    const isRowVisible = (row) => {
      if (!row) return false;
      const style = window.getComputedStyle(row);
      return style.display !== "none" && style.visibility !== "hidden";
    };
    const readCell = (cell) => {
      const input = cell.querySelector("input, textarea, select");
      if (input) {
        if (input.tagName.toLowerCase() === "select") {
          const option = input.selectedOptions?.[0];
          return (option?.textContent || input.value || "").toString().trim();
        }
        return (input.value ?? "").toString().trim();
      }
      return (cell.innerText || cell.textContent || "").trim();
    };
    const allRows = Array.from(node.rows || []);
    const startRow = Math.max((opts.anchorRow || 1) - 1, 0);
    const startCol = Math.max((opts.anchorCol || 1) - 1, 0);
    if (startRow >= allRows.length) return [];

    let endRow = allRows.length - 1;

    let endCol = startCol;
    for (let r = startRow; r <= endRow; r++) {
      const row = allRows[r];
      if (!row || !isRowVisible(row)) continue;
      if (row.cells.length > 0) {
        endCol = Math.max(endCol, row.cells.length - 1);
      }
    }

    const values = [];
    for (let r = startRow; r <= endRow; r++) {
      const row = allRows[r];
      if (!row || !isRowVisible(row)) continue;
      const rowValues = [];
      for (let c = startCol; c <= endCol; c++) {
        const cell = row.cells[c];
        rowValues.push(cell ? readCell(cell) : "");
      }
      values.push(rowValues);
    }
    return values;
}"""

_TABLE_ANCHOR_SCRIPT = """(node, anchor) => {
""" + _TABLE_RESOLVE_EDITOR_TABLE_JS + """
    const findEditor = (cell) => {
      if (!cell) return null;
      return cell.querySelector(
        "input:not([type='hidden']):not([type='submit']):not([type='button']):not([type='reset']), textarea, select, [contenteditable='true']"
      );
    };
    const rows = Array.from(tableRoot.rows || []);
    const hasEditor = (rowIndex, colIndex) => {
      const row = rows[rowIndex - 1];
      if (!row) return false;
      return !!findEditor(row.cells[colIndex - 1]);
    };
    const startRow = Math.max(anchor.anchorRow || 1, 1);
    const startCol = Math.max(anchor.anchorCol || 1, 1);
    if (hasEditor(startRow, startCol)) {
      return { anchorRow: startRow, anchorCol: startCol, adjusted: false };
    }
    for (let rowIndex = startRow; rowIndex <= rows.length; rowIndex++) {
      const colStart = rowIndex === startRow ? startCol : 1;
      const row = rows[rowIndex - 1];
      if (!row) continue;
      for (let colIndex = colStart; colIndex <= row.cells.length; colIndex++) {
        if (hasEditor(rowIndex, colIndex)) {
          return { anchorRow: rowIndex, anchorCol: colIndex, adjusted: true };
        }
      }
    }
    return null;
}"""

_TABLE_EXTENT_SCRIPT = """(node, anchor) => {
""" + _TABLE_RESOLVE_EDITOR_TABLE_JS + """
    const isRowVisible = (row) => {
      if (!row) return false;
      const style = window.getComputedStyle(row);
      return style.display !== "none" && style.visibility !== "hidden";
    };
    const rows = Array.from(tableRoot.rows || []);
    const startRow = Math.max((anchor.anchorRow || 1) - 1, 0);
    const startCol = Math.max((anchor.anchorCol || 1) - 1, 0);
    if (startRow >= rows.length) return { maxRows: 0, maxCols: 0 };
    let maxRows = 0;
    let maxCols = 0;
    for (let r = startRow; r < rows.length; r++) {
      const row = rows[r];
      if (!row || !isRowVisible(row)) continue;
      maxRows++;
      if (row.cells.length > startCol) {
        maxCols = Math.max(maxCols, row.cells.length - startCol);
      }
    }
    return { maxRows, maxCols };
}"""

_TABLE_EDITABLE_EXTENT_SCRIPT = """(node, anchor) => {
""" + _TABLE_RESOLVE_EDITOR_TABLE_JS + """
    const isRowVisible = (row) => {
      if (!row) return false;
      const style = window.getComputedStyle(row);
      return style.display !== "none" && style.visibility !== "hidden";
    };
    const findEditor = (cell) => {
      if (!cell) return null;
      return cell.querySelector(
        "input:not([type='hidden']):not([type='submit']):not([type='button']):not([type='reset']), textarea, select, [contenteditable='true']"
      );
    };
    const rows = Array.from(tableRoot.rows || []);
    const startRow = Math.max((anchor.anchorRow || 1) - 1, 0);
    const startCol = Math.max((anchor.anchorCol || 1) - 1, 0);
    if (startRow >= rows.length) return { maxRows: 0, maxCols: 0 };

    // Span to the last column that has an editor somewhere below the anchor,
    // allowing non-editable label columns between editable cells (e.g. checkbox).
    let lastEditorCol = -1;
    let maxCells = startCol;
    for (let r = startRow; r < rows.length; r++) {
      const row = rows[r];
      if (!row || !isRowVisible(row)) continue;
      maxCells = Math.max(maxCells, row.cells.length - 1);
      for (let c = startCol; c < row.cells.length; c++) {
        if (findEditor(row.cells[c])) {
          lastEditorCol = Math.max(lastEditorCol, c);
        }
      }
    }
    if (lastEditorCol < startCol) return { maxRows: 0, maxCols: 0 };
    const maxCols = lastEditorCol - startCol + 1;

    let maxRows = 0;
    for (let r = startRow; r < rows.length; r++) {
      const row = rows[r];
      if (!row || !isRowVisible(row)) continue;
      let rowHasEditor = false;
      for (let c = startCol; c < startCol + maxCols; c++) {
        if (findEditor(row.cells[c])) rowHasEditor = true;
      }
      if (!rowHasEditor) continue;
      maxRows++;
    }
    return { maxRows, maxCols };
}"""

_TABLE_EDITABLE_ROWS_SCRIPT = """(node, anchor) => {
""" + _TABLE_RESOLVE_EDITOR_TABLE_JS + """
    const isRowVisible = (row) => {
      if (!row) return false;
      const style = window.getComputedStyle(row);
      return style.display !== "none" && style.visibility !== "hidden";
    };
    const findEditor = (cell) => {
      if (!cell) return null;
      return cell.querySelector(
        "input:not([type='hidden']):not([type='submit']):not([type='button']):not([type='reset']), textarea, select, [contenteditable='true']"
      );
    };
    const rows = Array.from(tableRoot.rows || []);
    const startRow = Math.max((anchor.anchorRow || 1) - 1, 0);
    const startCol = Math.max((anchor.anchorCol || 1) - 1, 0);
    if (startRow >= rows.length) return [];

    let lastEditorCol = -1;
    for (let r = startRow; r < rows.length; r++) {
      const row = rows[r];
      if (!row || !isRowVisible(row)) continue;
      for (let c = startCol; c < row.cells.length; c++) {
        if (findEditor(row.cells[c])) {
          lastEditorCol = Math.max(lastEditorCol, c);
        }
      }
    }
    if (lastEditorCol < startCol) return [];
    const maxCols = lastEditorCol - startCol + 1;

    const editableRows = [];
    for (let r = startRow; r < rows.length; r++) {
      const row = rows[r];
      if (!row || !isRowVisible(row)) continue;
      let rowHasEditor = false;
      for (let c = startCol; c < startCol + maxCols; c++) {
        if (findEditor(row.cells[c])) rowHasEditor = true;
      }
      if (rowHasEditor) editableRows.push(r + 1);
    }
    return editableRows;
}"""

_TABLE_ROW_EDITORS_SCRIPT = """(node, opts) => {
""" + _TABLE_RESOLVE_EDITOR_TABLE_JS + """
    const findEditor = (cell) => {
      if (!cell) return null;
      return cell.querySelector(
        "input:not([type='hidden']):not([type='submit']):not([type='button']):not([type='reset']), textarea, select, [contenteditable='true']"
      );
    };
    const editorType = (el) => {
      if (!el) return "";
      const tag = el.tagName.toLowerCase();
      if (tag === "input") return (el.type || "").toLowerCase() || "text";
      return tag;
    };
    const rows = Array.from(tableRoot.rows || []);
    const row = rows[(opts.rowIndex || 1) - 1];
    if (!row) return [];
    const startCol = Math.max((opts.startCol || 1) - 1, 0);
    const endCol = Math.max(opts.endCol || row.cells.length, startCol + 1);
    const editors = [];
    for (let c = startCol; c < endCol && c < row.cells.length; c++) {
      const editor = findEditor(row.cells[c]);
      if (editor) editors.push({ col: c + 1, type: editorType(editor) });
    }
    return editors;
}"""


_TABLE_VISUAL_CELL_SCRIPT = """(node, opts) => {
""" + _TABLE_RESOLVE_EDITOR_TABLE_JS + """
    const editorSelector =
      "input:not([type='hidden']):not([type='submit']):not([type='button']):not([type='reset']), textarea, select, [contenteditable='true']";
    const rows = Array.from(tableRoot.rows || []);
    const grid = [];
    for (let r = 0; r < rows.length; r++) {
      if (!grid[r]) grid[r] = [];
      const row = rows[r];
      if (!row) continue;
      let c = 0;
      for (let i = 0; i < row.cells.length; i++) {
        const cell = row.cells[i];
        while (grid[r][c]) c += 1;
        const rowSpan = Math.max(cell.rowSpan || 1, 1);
        const colSpan = Math.max(cell.colSpan || 1, 1);
        for (let dr = 0; dr < rowSpan; dr++) {
          if (!grid[r + dr]) grid[r + dr] = [];
          for (let dc = 0; dc < colSpan; dc++) {
            grid[r + dr][c + dc] = { row: r, dom: i, cell };
          }
        }
        c += colSpan;
      }
    }
    const rowIndex = Math.max((opts.row || 1) - 1, 0);
    const visualCol = Math.max((opts.visualCol || 1) - 1, 0);
    const hit = grid[rowIndex] && grid[rowIndex][visualCol];
    if (!hit) return null;
    const cell = hit.cell;
    const hasEditor = !!(cell && cell.querySelector(editorSelector));
    return {
      domRow: hit.row + 1,
      domCol: hit.dom + 1,
      hasEditor,
    };
}"""


def table_extent_from_anchor(table, anchor_row: int, anchor_col: int) -> tuple[int, int]:
    result = table.evaluate(
        _TABLE_EXTENT_SCRIPT,
        {"anchorRow": max(anchor_row, 1), "anchorCol": max(anchor_col, 1)},
    )
    return int(result.get("maxRows") or 0), int(result.get("maxCols") or 0)


def table_editable_extent_from_anchor(table, anchor_row: int, anchor_col: int) -> tuple[int, int]:
    result = table.evaluate(
        _TABLE_EDITABLE_EXTENT_SCRIPT,
        {"anchorRow": max(anchor_row, 1), "anchorCol": max(anchor_col, 1)},
    )
    return int(result.get("maxRows") or 0), int(result.get("maxCols") or 0)


def table_editable_row_indices_from_anchor(
    table,
    anchor_row: int,
    anchor_col: int,
) -> list[int]:
    result = table.evaluate(
        _TABLE_EDITABLE_ROWS_SCRIPT,
        {"anchorRow": max(anchor_row, 1), "anchorCol": max(anchor_col, 1)},
    )
    return [int(row_index) for row_index in (result or [])]


def _table_row_editors(
    table,
    row_index: int,
    *,
    start_col: int,
    end_col: int,
) -> list[dict[str, Any]]:
    result = table.evaluate(
        _TABLE_ROW_EDITORS_SCRIPT,
        {
            "rowIndex": row_index,
            "startCol": start_col,
            "endCol": end_col,
        },
    )
    return list(result or [])


def _table_row_editor_col(
    table,
    row_index: int,
    editor_type: str,
    *,
    start_col: int,
    end_col: int,
) -> int | None:
    for item in _table_row_editors(
        table,
        row_index,
        start_col=start_col,
        end_col=end_col,
    ):
        if str(item.get("type") or "").lower() == editor_type:
            return int(item["col"])
    return None


def clip_table_extent(
    max_rows: int,
    max_cols: int,
    *,
    row_count: int = 0,
    column_count: int = 0,
) -> tuple[int, int]:
    rows = max_rows
    cols = max_cols
    if row_count > 0:
        rows = min(rows, row_count)
    if column_count > 0:
        cols = min(cols, column_count)
    return rows, cols


def _resolve_effective_table_anchor(table, anchor_row: int, anchor_col: int) -> tuple[int, int, bool]:
    result = table.evaluate(
        _TABLE_ANCHOR_SCRIPT,
        {"anchorRow": max(anchor_row, 1), "anchorCol": max(anchor_col, 1)},
    )
    if not result:
        raise RuntimeError(
            f"表格内从 R{anchor_row}C{anchor_col} 起未找到任何可录入控件。"
            "请重新点选表格起点，或确认当前页面表格已加载。"
        )
    return int(result["anchorRow"]), int(result["anchorCol"]), bool(result.get("adjusted"))


def read_table_data(
    page: Page,
    *,
    table_selector: str,
    anchor_row: int,
    anchor_col: int,
    table_index: int = 0,
    tab_panel_id: str = "",
    row_count: int = 0,
    column_count: int = 0,
    **_: Any,
) -> list[list[str]]:
    table_selector, table_index, tab_panel_id = _normalize_table_target(
        table_selector,
        table_index,
        tab_panel_id,
    )
    table = _resolve_table(page, table_selector, table_index, tab_panel_id)
    data = table.evaluate(
        _TABLE_READ_SCRIPT,
        {
            "anchorRow": anchor_row,
            "anchorCol": anchor_col,
        },
    )
    rows: list[list[str]] = list(data or [])
    result = [[str(value or "") for value in row] for row in rows]
    if row_count > 0:
        result = result[:row_count]
    if column_count > 0:
        result = [row[:column_count] for row in result]
    return result


def read_excel_for_table_import(
    page: Page,
    book,
    *,
    table_selector: str,
    anchor_row: int,
    anchor_col: int,
    excel_sheet: str,
    start_cell: str,
    table_index: int = 0,
    tab_panel_id: str = "",
    row_count: int = 0,
    column_count: int = 0,
) -> tuple[list[list[Any]], int, int]:
    """Read Excel for import; rows/cols align 1:1 with web table tr/td from anchor."""
    table_selector, table_index, tab_panel_id = _normalize_table_target(
        table_selector,
        table_index,
        tab_panel_id,
    )
    table = _resolve_table(page, table_selector, table_index, tab_panel_id)
    anchor_row = max(anchor_row, 1)
    anchor_col = max(anchor_col, 1)
    anchor_row, anchor_col = _snap_anchor_for_single_column_import(
        table,
        anchor_row,
        anchor_col,
        column_count=column_count,
    )
    max_rows, max_cols_full = table_extent_from_anchor(table, anchor_row, anchor_col)
    # Prefer editable width so trailing label columns (上期金额 / 期初数) do not inflate
    # Excel reads and later trigger a false multi-column editor-block snap on write.
    # Keep full row count so section-title <tr> stay 1:1 with Excel.
    _, max_cols_edit = table_editable_extent_from_anchor(table, anchor_row, anchor_col)
    max_cols = max_cols_edit if max_cols_edit > 0 else max_cols_full
    max_rows, max_cols = clip_table_extent(
        max_rows,
        max_cols,
        row_count=row_count,
        column_count=column_count,
    )
    if max_rows <= 0 or max_cols <= 0:
        return [], anchor_row, anchor_col
    values = book.read_table(
        sheet=excel_sheet,
        start_cell=start_cell,
        max_rows=max_rows,
        max_cols=max_cols,
    )
    return _pad_import_table_values(values, max_rows=max_rows, max_cols=max_cols), anchor_row, anchor_col


def _table_cell_locator(
    page: Page,
    *,
    table_selector: str,
    row_index: int,
    col_index: int,
    table_index: int = 0,
    tab_panel_id: str = "",
    scope=None,
    use_index: bool = False,
    rel_selector: str = "",
):
    if use_index:
        root = scope or page
        return (
            root.locator("table")
            .nth(table_index - 1)
            .locator("tr")
            .nth(row_index - 1)
            .locator("td, th")
            .nth(col_index - 1)
        )
    if tab_panel_id:
        root = scope or _table_scope(page, tab_panel_id)
        return (
            root.locator(rel_selector or table_selector)
            .locator("tr")
            .nth(row_index - 1)
            .locator("td, th")
            .nth(col_index - 1)
        )
    return (
        page.locator(f"{table_selector} tr")
        .nth(row_index - 1)
        .locator("td, th")
        .nth(col_index - 1)
    )


def _pad_import_table_values(
    values: list[list[Any]],
    *,
    max_rows: int,
    max_cols: int,
) -> list[list[Any]]:
    """Keep trailing blank Excel rows/cols so web defaults (报价 1500) can be cleared."""
    width = max(max_cols, max((len(row) for row in values), default=0))
    height = max(max_rows, len(values))
    padded: list[list[Any]] = []
    for index in range(height):
        row = list(values[index]) if index < len(values) else []
        if len(row) < width:
            row.extend([None] * (width - len(row)))
        else:
            row = row[:width]
        padded.append(row)
    return padded


def _json_safe_table_values(values: list[list[Any]]) -> list[list[Any]]:
    rows: list[list[Any]] = []
    for row in values:
        cells: list[Any] = []
        for value in row:
            if value is None:
                cells.append(None)
            elif isinstance(value, bool):
                cells.append(value)
            elif isinstance(value, (int, float)):
                cells.append(value)
            else:
                text = str(value).strip()
                cells.append(text if text else None)
        rows.append(cells)
    return rows


def _count_mapped_table_cells(values: list[list[Any]]) -> int:
    return sum(len(row) for row in values)


def _wait_for_table_editors(table, *, timeout_sec: float = 8) -> int:
    deadline = time.time() + timeout_sec
    last = 0
    while time.time() < deadline:
        try:
            last = int(
                table.evaluate(
                    """(node) => node.querySelectorAll(
                        "input:not([type='hidden']):not([type='submit']):not([type='button']):not([type='reset']), textarea, select, [contenteditable='true']"
                    ).length"""
                )
                or 0
            )
        except Exception:
            last = 0
        if last > 0:
            return last
        time.sleep(0.12)
    return last


def write_table_data(
    page: Page,
    *,
    table_selector: str,
    anchor_row: int,
    anchor_col: int,
    values: list[list[Any]],
    table_index: int = 0,
    tab_panel_id: str = "",
    step_delay_ms: int = 0,
    log: Callable[[str], None] | None = None,
) -> None:
    table_selector, table_index, tab_panel_id = _normalize_table_target(
        table_selector,
        table_index,
        tab_panel_id,
    )
    table = _resolve_table(page, table_selector, table_index, tab_panel_id)
    anchor_row = max(anchor_row, 1)
    anchor_col = max(anchor_col, 1)
    if not values:
        return
    expected = _count_mapped_table_cells(values)
    if expected > 0:
        _wait_for_table_editors(table, timeout_sec=8)
    max_value_cols = max((len(row) for row in values), default=0)
    snap_cols = max_value_cols if max_value_cols > 0 else 1
    anchor_row, anchor_col = _snap_anchor_for_single_column_import(
        table,
        anchor_row,
        anchor_col,
        column_count=snap_cols,
        log=log,
    )
    payload = {
        "anchorRow": anchor_row,
        "anchorCol": anchor_col,
        "values": _json_safe_table_values(values),
    }

    def _try_batch() -> dict[str, Any] | None:
        last_error: Exception | None = None
        if _is_drission_locator(table):
            try:
                element = table._first_element(required=True)
                raw = element.run_js(_table_write_script_embedded(payload))
                coerced = _coerce_table_write_result(raw)
                if coerced is not None:
                    return coerced
            except Exception as exc:
                last_error = exc
        try:
            coerced = _coerce_table_write_result(
                table.evaluate(_TABLE_WRITE_SCRIPT, payload)
            )
            if coerced is not None:
                return coerced
        except Exception as exc:
            last_error = exc
        if last_error and log:
            log(f"  整表一次写入未生效，将逐格补写：{last_error}")
        return None

    result = _try_batch()
    wrote_any = bool(result and int(result.get("wrote") or 0) > 0)
    errors = list((result or {}).get("errors") or [])
    touched = int((result or {}).get("touched") or 0)
    for item in errors:
        if not log:
            continue
        log(
            f"  跳过 R{item.get('row')}C{item.get('col')} 写入失败"
            f"（{item.get('value')!r}）：{item.get('message')}"
        )
    # Instant JS write already walked the editors; do not fall back to per-cell typing.
    if result is not None and (wrote_any or touched > 0 or expected == 0):
        if not wrote_any and expected == 0 and log:
            log(
                f"  表格 R{anchor_row}C{anchor_col} 起对应区域无可录入控件，已跳过"
                f"（Excel ↔ 网页仍按行列一一对齐）"
            )
        return
    if log:
        log("  整表一次写入未改到控件，改为逐格录入")

    use_index = _uses_table_index(table_selector, table_index)
    scope = _table_scope(page, tab_panel_id)
    rel_selector = table_selector
    wrote_any = False
    for row_offset, row_values in enumerate(values):
        row_index = anchor_row + row_offset
        for col_offset, value in enumerate(row_values):
            # Keep 1:1 Excel↔visual-column offset. Empty Excel still writes when the
            # web cell has an editor, so page defaults (e.g. 2400) are cleared.
            visual_col = anchor_col + col_offset
            resolved = table.evaluate(
                _TABLE_VISUAL_CELL_SCRIPT,
                {"row": row_index, "visualCol": visual_col},
            )
            if not resolved:
                continue
            if not resolved.get("hasEditor"):
                continue
            dom_row = int(resolved.get("domRow") or row_index)
            dom_col = int(resolved.get("domCol") or visual_col)
            cell = _table_cell_locator(
                page,
                table_selector=table_selector,
                row_index=dom_row,
                col_index=dom_col,
                table_index=table_index,
                tab_panel_id=tab_panel_id,
                scope=scope,
                use_index=use_index,
                rel_selector=rel_selector,
            )
            try:
                if cell.count() == 0:
                    continue
            except Exception:
                continue
            try:
                changed = fill_field_locator(cell, value)
            except RuntimeError as exc:
                # Empty / label / missing-control web cells: skip, do not shift alignment.
                if log:
                    log(
                        f"  跳过 R{row_index}C{visual_col} 写入失败（{value!r}）：{exc}"
                    )
                continue
            if changed:
                wrote_any = True
    if not wrote_any and log:
        log(
            f"  表格 R{anchor_row}C{anchor_col} 起对应区域无可录入控件，已跳过"
            f"（Excel ↔ 网页仍按行列一一对齐）"
        )


def locator_for(page: Page, selector: str):
    if selector.strip().startswith("//"):
        return page.locator(f"xpath={selector}")
    return page.locator(selector)


def _css_selector_for_js(selector: str) -> str:
    text = selector.strip()
    if text.startswith("xpath=") or text.startswith("//"):
        return ""
    return text


def _click_by_js(page: Page, selector: str) -> bool:
    css = _css_selector_for_js(selector)
    if not css:
        return False
    try:
        return bool(
            page.evaluate(
                """(sel) => {
                    const el = document.querySelector(sel);
                    if (!el) return false;
                    el.scrollIntoView({block: "center", inline: "center"});
                    el.click();
                    return true;
                }""",
                css,
            )
        )
    except Exception:
        return False


def _click_locator_relaxed(locator, *, timeout: float = 15000) -> bool:
    try:
        locator.first.wait_for(state="attached", timeout=timeout)
        locator.first.click()
        return True
    except PlaywrightTimeoutError:
        pass
    except Exception:
        pass
    try:
        locator.first.evaluate("this.scrollIntoView({block:'center'}); this.click();")
        return True
    except Exception:
        return False


def click_submit_by_text(page: Page, submit_text: str) -> None:
    if not submit_text:
        raise ValueError("submit text is empty in config")
    attempts: list[tuple[str, Any]] = [
        (f"input[type='submit'][value='{submit_text}']", page.locator(f"input[type='submit'][value='{submit_text}']")),
        (f"input[type='button'][value='{submit_text}']", page.locator(f"input[type='button'][value='{submit_text}']")),
        (f"button:has-text('{submit_text}')", page.locator(f"button:has-text('{submit_text}')")),
    ]
    if "提交" in submit_text:
        attempts.insert(2, ("input[name='commit']", page.locator("input[name='commit']")))
    last_error: Exception | None = None
    for label, button in attempts:
        try:
            if button.count() == 0:
                if _click_by_js(page, label):
                    return
                continue
            if _click_locator_relaxed(button, timeout=5000):
                return
        except PlaywrightTimeoutError as exc:
            last_error = exc
            if _click_by_js(page, label):
                return
            continue
    try:
        button = page.get_by_role("button", name=submit_text)
        if _click_locator_relaxed(button, timeout=15000):
            return
    except PlaywrightTimeoutError as exc:
        last_error = exc
    if _click_by_js(page, f"input[type='submit'][value='{submit_text}']"):
        return
    if last_error is not None:
        raise last_error
    raise PlaywrightTimeoutError(f"未找到提交按钮：{submit_text}")


def click_submit_by_rule(page: Page, *, mode: str, submit_text: str = "", selector: str = "") -> None:
    if mode == "none":
        return
    if mode == "selector":
        if not selector:
            raise ValueError("submit selector is empty in config")
        button = locator_for(page, selector)
        if _click_locator_relaxed(button, timeout=15000):
            return
        if _click_by_js(page, selector):
            return
        button.first.wait_for(state="attached", timeout=15000)
        button.first.click()
        return
    click_submit_by_text(page, submit_text)


def take_debug_artifacts(page: Page, out_dir: str, prefix: str, extra: dict[str, Any]) -> None:
    _ensure_dir(out_dir)
    ts = _now_ts()
    shot_path = os.path.join(out_dir, f"{prefix}-{ts}.png")
    json_path = os.path.join(out_dir, f"{prefix}-{ts}.json")
    try:
        page.screenshot(path=shot_path, full_page=True)
    except Exception:
        pass
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(extra, f, ensure_ascii=False, indent=2)


def wait_after_action(
    page: Page,
    *,
    mode: str,
    selector: str = "",
    max_wait_ms: int = 8000,
) -> None:
    if mode == "none":
        return
    # Submit often triggers full navigation; old DOM disappears — wait for the new page first.
    try:
        page.wait_for_load_state("domcontentloaded", timeout=min(max_wait_ms, 5000))
    except PlaywrightTimeoutError:
        pass
    if mode == "selector":
        if not selector:
            raise ValueError("wait selector is empty in config")
        locator_for(page, selector).first.wait_for(state="visible", timeout=max_wait_ms)
        return
    if mode == "networkidle":
        try:
            page.wait_for_load_state("networkidle", timeout=max_wait_ms)
        except PlaywrightTimeoutError:
            pass
        return
    try:
        page.wait_for_load_state("networkidle", timeout=min(max_wait_ms, 4000))
    except PlaywrightTimeoutError:
        pass
    try:
        page.locator("#notice").wait_for(state="visible", timeout=min(1500, max_wait_ms))
    except PlaywrightTimeoutError:
        pass


def is_part_completed(page: Page, part: str) -> bool:
    row = page.locator(f"a[href*='part={part}']").first.locator("xpath=ancestor::tr[1]")
    if row.count() == 0:
        return False
    return row.locator("img[alt='Accept']").count() > 0


def check_success_by_rule(page: Page, *, mode: str, selector: str = "", part: str = "") -> bool:
    if mode == "none":
        return True
    if mode == "selector":
        if not selector:
            raise ValueError("success selector is empty in config")
        locator = locator_for(page, selector).first
        locator.wait_for(state="visible", timeout=15000)
        return locator.count() > 0
    if mode == "text":
        if not selector:
            raise ValueError("success text is empty in config")
        locator = page.get_by_text(selector).first
        locator.wait_for(state="visible", timeout=15000)
        return locator.count() > 0
    if not part:
        return True
    return is_part_completed(page, part)


def assert_previous_parts_done(page: Page, parts: list[str], current_index: int) -> None:
    for i in range(current_index):
        part = parts[i]
        if not is_part_completed(page, part):
            raise RuntimeError(f"前序页面未完成：序号 {i} part={part}")


def prompt_user_action(error: str | None = None) -> UserAction:
    """Wait for user to inspect browser and choose next action."""
    print("\n" + "=" * 60, flush=True)
    if error:
        print(f"遇到问题：{error}", flush=True)
    print("请在浏览器中查看并处理问题，然后输入指令：", flush=True)
    print("  retry (r)  — 重试当前页面", flush=True)
    print("  continue (c) — 从当前页面继续（不重试已完成的填写）", flush=True)
    print("  done (d)   — 我已在浏览器中手动完成当前页，跳到下一页", flush=True)
    print("  skip (s)   — 跳过当前页", flush=True)
    print("  quit (q)   — 保存进度并退出", flush=True)
    print("=" * 60, flush=True)

    mapping = {
        "retry": "retry", "r": "retry",
        "continue": "continue", "c": "continue",
        "done": "done", "d": "done",
        "skip": "skip", "s": "skip",
        "quit": "quit", "q": "quit",
    }
    while True:
        try:
            raw = input(">>> ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return "quit"
        action = mapping.get(raw)
        if action:
            return action  # type: ignore[return-value]
        print("无效指令，请输入 retry / continue / done / skip / quit", flush=True)


def run_with_playwright(
    headless: bool,
    fn: Callable[[Page], Any],
    *,
    keep_open: bool = True,
    channel: str | None = "chrome",
) -> Any:
    if headless:
        raise RuntimeError("DrissionPage 模式不支持无头浏览器，请使用本机 Chrome/Edge。")

    def _run(page: Page) -> Any:
        return fn(page)

    result = run_with_browser(
        _run,
        preset=channel or "default",
        keep_open=keep_open,
    )
    if keep_open:
        try:
            input("\n任务结束，浏览器保持打开。按 Enter 后关闭…")
        except (EOFError, KeyboardInterrupt):
            pass
    return result
