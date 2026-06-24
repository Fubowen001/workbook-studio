from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any

from .bizwar_config import ExportPage, ImportPage, SessionConfig
from .bizwar_excel import ExcelBook, cast_value
from .bizwar_state import TaskState, save_task_state
from .bizwar_web import (
    BizwarContext,
    UserAction,
    assert_previous_parts_done,
    attach_dialog_handler,
    check_success_by_rule,
    click_submit_by_rule,
    ensure_logged_in,
    fill_input,
    goto_and_wait,
    prompt_user_action,
    read_field_value,
    take_debug_artifacts,
    wait_after_action,
)
from playwright.sync_api import BrowserContext, Page


def page_url(ctx: BizwarContext, p: ImportPage | ExportPage) -> str:
    configured_url = getattr(p, "url", "")
    if configured_url:
        return configured_url
    return ctx.decision_url(p.part)


def page_state_key(p: ImportPage | ExportPage) -> str:
    return getattr(p, "page_key", "") or p.part or p.name


def is_generic_page(p: ImportPage | ExportPage) -> bool:
    if getattr(p, "url", ""):
        return True
    if getattr(p, "submit_mode", "text") != "text":
        return True
    if getattr(p, "wait_mode", "bizwar_notice") not in ("bizwar_notice", "networkidle", ""):
        return True
    if getattr(p, "success_mode", "bizwar_part") not in ("bizwar_part", ""):
        return True
    return False


def run_import_page(
    page: Page,
    p: ImportPage,
    book: ExcelBook,
    *,
    dry_run: bool,
    log: Callable[[str], None],
) -> None:
    if p.confirm_only or not p.fields:
        log(f"  确认页（无需填写）：{p.name}")
    else:
        for field in p.fields:
            if not field.enabled:
                continue
            raw = book.read_cell(field.excel)
            if raw in (None, "") and field.default is not None:
                raw = field.default
            if field.required and raw in (None, ""):
                raise RuntimeError(f"必填 Excel 为空：{field.excel.sheet}!{field.excel.cell}")
            value = cast_value(raw, field.cast)
            fill_input(page, field.web, value)
            log(f"  写入 {field.web} = {value}  ← {field.excel.sheet}!{field.excel.cell}")

    if dry_run:
        log("  dry-run：未提交")
        return

    click_submit_by_rule(
        page,
        mode=getattr(p, "submit_mode", "text"),
        submit_text=p.submit,
        selector=getattr(p, "submit_selector", ""),
    )
    wait_after_action(
        page,
        mode=getattr(p, "wait_mode", "bizwar_notice"),
        selector=getattr(p, "wait_selector", ""),
    )
    if not check_success_by_rule(
        page,
        mode=getattr(p, "success_mode", "bizwar_part"),
        selector=getattr(p, "success_selector", ""),
        part=p.part,
    ):
        raise RuntimeError(f"提交后未检测到完成状态：{p.name}")


def run_export_page(
    page: Page,
    p: ExportPage,
    book: ExcelBook,
    log: Callable[[str], None],
) -> None:
    for field in p.fields:
        if not field.enabled:
            continue
        raw = read_field_value(page, field.web, field.field_type)
        if raw in (None, "") and field.default is not None:
            raw = field.default
        if field.required and raw in (None, ""):
            raise RuntimeError(f"必填网页字段为空：{p.name} {field.web}")
        value = cast_value(raw, field.cast)
        book.write_cell(field.excel, value)
        log(f"  回填 {field.web} → {field.excel.sheet}!{field.excel.cell} = {value}")


def execute_task_loop(
    page: Page,
    ctx_browser: BrowserContext,
    session: SessionConfig,
    ctx: BizwarContext,
    state: TaskState,
    pages: list[ImportPage] | list[ExportPage],
    *,
    dry_run: bool = False,
    skip_precheck: bool = False,
    pause_before_page: bool = False,
    log: Callable[[str], None] | None = None,
    ask_action: Callable[[str | None], UserAction] | None = None,
) -> TaskState:
    _log = log or print
    _ask = ask_action or prompt_user_action

    dialog_log: list[dict[str, Any]] = []
    attach_dialog_handler(page, dialog_log, auto_accept=True)

    active_pages = [p for p in pages if getattr(p, "enabled", True)]
    generic_run = any(is_generic_page(p) for p in active_pages)
    if generic_run:
        _log("使用通用 URL 配置执行；如目标网站需要登录，请先在常驻 Chrome 中手动登录。")
    else:
        ensure_logged_in(
            page,
            ctx.base_url,
            storage_state_path=session.storage_state,
            ctx_browser=ctx_browser,
        )
    all_parts = [p.part for p in active_pages if p.part]
    artifacts_dir = os.path.abspath(session.artifacts)
    state_path = session.import_state if state.mode == "import" else session.export_state

    book: ExcelBook | None = None
    if state.excel_path:
        book = ExcelBook(state.excel_path)

    idx = state.current_index
    while idx < len(active_pages):
        p = active_pages[idx]
        url = page_url(ctx, p)
        _log(f"\n[{idx + 1}/{len(active_pages)}] {p.name} → {url}")
        state.current_index = idx
        state.status = "running"
        save_task_state(state_path, state)

        if pause_before_page:
            action = _ask(f"即将处理：{p.name}")
            if action == "quit":
                state.status = "paused"
                save_task_state(state_path, state)
                return state
            if action == "skip":
                state.skipped_parts.append(page_state_key(p))
                idx += 1
                continue

        while True:
            try:
                goto_and_wait(page, url)
                page_skip_precheck = bool(getattr(p, "skip_precheck", False))
                if (
                    state.mode == "import"
                    and not generic_run
                    and not skip_precheck
                    and not page_skip_precheck
                ):
                    assert_previous_parts_done(page, all_parts, idx)

                if state.mode == "import":
                    assert isinstance(p, ImportPage)
                    if book is None:
                        raise RuntimeError("导入需要 Excel 路径")
                    run_import_page(page, p, book, dry_run=dry_run, log=_log)
                else:
                    assert isinstance(p, ExportPage)
                    if book is None:
                        raise RuntimeError("导出需要 Excel 路径")
                    run_export_page(page, p, book, _log)

                key = page_state_key(p)
                if key not in state.completed_parts:
                    state.completed_parts.append(key)
                state.last_error = None
                if book and state.mode == "export":
                    book.save(state.out_excel_path or None)
                _log(f"  [完成] {p.name}")
                idx += 1
                state.current_index = idx
                break

            except Exception as e:
                state.last_error = repr(e)
                state.status = "paused"
                save_task_state(state_path, state)
                take_debug_artifacts(
                    page,
                    out_dir=artifacts_dir,
                    prefix=f"{state.mode}{idx:02d}-{p.name}",
                    extra={
                        "error": repr(e),
                        "url": url,
                        "dialogs": dialog_log[-20:],
                        "completed_parts": state.completed_parts,
                    },
                )
                _log(f"  [失败] {e}（截图已保存到 {artifacts_dir}）")

                action = _ask(str(e))
                if action == "quit":
                    return state
                if action == "skip":
                    state.skipped_parts.append(page_state_key(p))
                    idx += 1
                    break
                if action == "done":
                    key = page_state_key(p)
                    if key not in state.completed_parts:
                        state.completed_parts.append(key)
                    if book and state.mode == "export":
                        book.save(state.out_excel_path or None)
                    idx += 1
                    break

    state.status = "done"
    state.current_index = idx
    save_task_state(state_path, state)
    return state
