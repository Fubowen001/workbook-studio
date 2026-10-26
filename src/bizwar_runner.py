from __future__ import annotations

import os
import re
import threading
from collections.abc import Callable
from typing import Any

from .bizwar_config import ExportPage, ImportPage, SessionConfig
from .bizwar_excel import ExcelBook, CellRef, cast_value
from .value_transform import apply_transform, transform_preview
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
    locator_for,
    prompt_user_action,
    read_field_value,
    read_table_data,
    read_excel_for_table_import,
    take_debug_artifacts,
    wait_after_action,
    write_table_data,
    is_report_tab_panel,
)
from .config_model import FieldMapping, RuleConfig, TableExportConfig
from .rule_engine import (
    RuleContext,
    build_rule_context,
    resolve_binding_id_for_step,
    should_execute_binding,
)
from .web_driver import DriverTimeoutError as PlaywrightTimeoutError, WebPage as Page
from .web_driver import BrowserSession


class TaskCancelled(Exception):
    """Raised when the user cancels the current import/export run."""


class TaskRunControl:
    """Cooperative pause/resume/cancel for a running import/export task."""

    def __init__(self) -> None:
        self._pause_requested = False
        self._cancel_requested = False
        self._gate = threading.Event()
        self._gate.set()
        self._lock = threading.Lock()
        self._on_paused: Callable[[], None] | None = None
        self._on_resumed: Callable[[], None] | None = None

    def set_hooks(
        self,
        *,
        on_paused: Callable[[], None] | None = None,
        on_resumed: Callable[[], None] | None = None,
    ) -> None:
        self._on_paused = on_paused
        self._on_resumed = on_resumed

    def request_pause(self) -> None:
        with self._lock:
            if self._cancel_requested:
                return
            self._pause_requested = True

    def request_resume(self) -> None:
        with self._lock:
            self._pause_requested = False
            self._gate.set()

    def request_cancel(self) -> None:
        with self._lock:
            self._cancel_requested = True
            self._pause_requested = False
            self._gate.set()

    def is_pause_requested(self) -> bool:
        with self._lock:
            return self._pause_requested

    def is_cancel_requested(self) -> bool:
        with self._lock:
            return self._cancel_requested

    def checkpoint(self, *, on_enter_pause: Callable[[], None] | None = None) -> None:
        """Block at a safe boundary if the user requested pause; raise if cancelled."""
        with self._lock:
            if self._cancel_requested:
                raise TaskCancelled("用户取消任务")
            should_pause = self._pause_requested
            if should_pause:
                self._gate.clear()
        if not should_pause:
            return
        if on_enter_pause:
            on_enter_pause()
        if self._on_paused:
            self._on_paused()
        self._gate.wait()
        with self._lock:
            if self._cancel_requested:
                raise TaskCancelled("用户取消任务")
        if self._on_resumed:
            self._on_resumed()


def page_url(ctx: BizwarContext, p: ImportPage | ExportPage, session: SessionConfig | None = None) -> str:
    from .url_params import merge_session_url_values, resolve_page_url_from_values

    session_values = merge_session_url_values(
        base_url=ctx.base_url,
        gameid=ctx.gameid,
        teamid=ctx.teamid,
        periodid=ctx.periodid,
        input_sheet=session.input_sheet if session else "",
        output_sheet=session.output_sheet if session else "",
        excel_path=session.excel_path if session else "",
        out_excel_path=session.out_excel_path if session else "",
        variables=session.variables if session else None,
    )
    url_template = getattr(p, "url_template", "")
    if url_template or getattr(p, "url", "") or getattr(p, "part", ""):
        return resolve_page_url_from_values(p, session_values)
    return ctx.base_url.rstrip("/") + "/"


def render_url_template(template: str, session: SessionConfig | None, ctx: BizwarContext) -> str:
    from .url_params import merge_session_url_values, render_url_template as render_template

    values = merge_session_url_values(
        base_url=ctx.base_url,
        gameid=ctx.gameid,
        teamid=ctx.teamid,
        periodid=ctx.periodid,
        input_sheet=session.input_sheet if session else "",
        output_sheet=session.output_sheet if session else "",
        excel_path=session.excel_path if session else "",
        out_excel_path=session.out_excel_path if session else "",
        variables=session.variables if session else None,
    )
    return render_template(template, values)


def page_state_key(p: ImportPage | ExportPage) -> str:
    return getattr(p, "page_key", "") or p.part or p.name


def is_generic_page(p: ImportPage | ExportPage) -> bool:
    if getattr(p, "url", "") or getattr(p, "url_template", ""):
        return True
    if getattr(p, "submit_mode", "text") != "text":
        return True
    if getattr(p, "wait_mode", "bizwar_notice") not in ("bizwar_notice", "networkidle", ""):
        return True
    if getattr(p, "success_mode", "bizwar_part") not in ("bizwar_part", ""):
        return True
    return False


_BIZWAR_PART_SUBMIT: dict[str, str] = {
    "urgent": "提交紧急借款",
    "financing": "提交筹资决策",
    "last_pay": "提交期初收付",
    "profit": "提交利润分配",
    "purchase": "提交采购决策",
    "production": "提交实施生产",
    "order": "提交交货决策",
    "material": "提交预订原材料",
    "emergency": "提交紧急采购",
    "loan": "提交紧急借款",
    "stock": "提交发行优先股",
    "investment": "提交投资决策",
    "factory": "提交厂房管理",
    "line": "提交生产线管理",
    "shift": "提交生产排班",
    "hr": "提交用工管理",
    "rd": "提交产品研发",
    "dealer": "提交经销商管理",
    "expense": "提交费用核算",
}


def _part_from_page(p: ImportPage | ExportPage) -> str:
    part = (getattr(p, "part", "") or "").strip()
    if part:
        return part
    url = (getattr(p, "url", "") or "").strip()
    match = re.search(r"[?&]part=([^&]+)", url, re.I)
    return match.group(1) if match else ""


def _resolve_import_submit(
    p: ImportPage,
    *,
    has_import_work: bool,
) -> tuple[str, str, str]:
    mode = (getattr(p, "submit_mode", "text") or "text").strip()
    text = (p.submit or "").strip()
    selector = (getattr(p, "submit_selector", "") or "").strip()
    if mode == "none":
        return "none", "", ""
    if mode == "text" and not text and not selector:
        pass
    else:
        return mode, text, selector
    if not has_import_work and p.confirm_only:
        return "none", "", ""
    url = (getattr(p, "url", "") or "").lower()
    part = _part_from_page(p)
    if "games/decision" in url or part:
        submit_text = _BIZWAR_PART_SUBMIT.get(part, "提  交")
        return "text", submit_text, ""
    return "none", "", ""


def _pause_step(page: Page, delay_ms: int) -> None:
    if delay_ms > 0:
        page.wait_for_timeout(delay_ms)


def _page_has_import_work(
    p: ImportPage,
    tables: list[TableExportConfig],
    flow: tuple | list | None = None,
) -> bool:
    if flow:
        return any(getattr(step, "enabled", True) for step in flow)
    if p.confirm_only:
        return True
    if any(field.enabled for field in p.fields):
        return True
    return len(tables) > 0


def _gate_binding(
    binding_id: str | None,
    binding_label: str,
    rule_ctx: RuleContext | None,
    log: Callable[[str], None],
    *,
    has_rules: bool = False,
) -> bool:
    if rule_ctx is None:
        return True
    if not binding_id:
        if has_rules:
            log(
                f"  警告 [{binding_label}]：未绑定字段 ID，规则无法生效，仍尝试录入"
            )
        return True
    ok, reason = should_execute_binding(binding_id, rule_ctx)
    if not ok:
        log(f"  跳过 [{binding_label}]：{reason}")
    return ok


def _enrich_table_flow_step(step, table_configs: list[TableExportConfig] | None):
    from .import_flow import ImportFlowStep, _update_table_step

    if not isinstance(step, ImportFlowStep) or step.step_type != "table":
        return step
    for table in table_configs or []:
        if (
            table.enabled
            and table.direction == "import"
            and table.page_name == step.page_name
            and table.excel_sheet == step.excel_sheet
            and table.start_cell.upper() == step.start_cell.upper()
        ):
            return _update_table_step(step, table)
    return step


def run_import_flow_step(
    page: Page,
    step,
    book: ExcelBook,
    log: Callable[[str], None],
    *,
    step_delay_ms: int = 0,
    rule_ctx: RuleContext | None = None,
    import_fields: list[FieldMapping] | None = None,
    table_configs: list[TableExportConfig] | None = None,
) -> None:
    from .import_flow import ImportFlowStep

    if not isinstance(step, ImportFlowStep):
        return
    if step.step_type == "table":
        step = _enrich_table_flow_step(step, table_configs)
    if not step.enabled:
        return
    if step.step_type == "fill":
        binding_id = None
        has_rules = bool(rule_ctx and rule_ctx.rules)
        if import_fields is not None:
            binding_id = resolve_binding_id_for_step(
                import_fields,
                page_name=step.page_name,
                excel_sheet=step.excel_sheet,
                excel_cell=step.excel_cell,
                web=step.web,
            )
        if not _gate_binding(
            binding_id,
            step.display_title(),
            rule_ctx,
            log,
            has_rules=has_rules,
        ):
            return
        raw = book.read_cell(CellRef(step.excel_sheet, step.excel_cell))
        if raw in (None, "") and step.default is not None:
            raw = step.default
        if step.required and raw in (None, ""):
            raise RuntimeError(f"必填 Excel 为空：{step.excel_sheet}!{step.excel_cell}")
        value = cast_value(raw, step.cast)
        value = apply_transform(value, step.transform)
        changed = fill_input(page, step.web, value, step_delay_ms=step_delay_ms)
        title = step.display_title()
        transform_note = transform_preview(raw, step.transform)
        suffix = f"（{transform_note}）" if step.transform.strip() else ""
        if changed:
            log(
                f"  录入 [{title}] {step.web} = {value}  ← {step.excel_sheet}!{step.excel_cell}{suffix}"
            )
        elif raw in (None, ""):
            log(f"  跳过 [{title}]（Excel 为空）")
        else:
            log(f"  跳过 [{title}]（值未变）")
    elif step.step_type == "click":
        if not step.selector:
            raise RuntimeError(f"确认步骤缺少选择器：{step.display_title()}")
        button = locator_for(page, step.selector)
        button.first.wait_for(state="visible", timeout=5000)
        button.first.click()
        log(f"  确认点击 [{step.display_title()}] {step.selector}")
        _pause_step(page, step_delay_ms)
    elif step.step_type == "table":
        values, snapped_row, snapped_col = read_excel_for_table_import(
            page,
            book,
            table_selector=step.table_selector,
            anchor_row=step.anchor_row,
            anchor_col=step.anchor_col,
            excel_sheet=step.excel_sheet,
            start_cell=step.start_cell,
            table_index=step.table_index,
            tab_panel_id=step.tab_panel_id,
            row_count=step.row_count,
            column_count=step.column_count,
        )
        preview = []
        for row in values[:8]:
            preview.append(row[0] if len(row) == 1 else row)
        more = f" …共 {len(values)} 行" if len(values) > 8 else ""
        log(
            f"  录入表格 [{step.display_title()}] {step.table_selector}"
            f" ← {step.excel_sheet}!{step.start_cell} ({len(values)} 行) 取值 {preview}{more}"
        )
        write_table_data(
            page,
            table_selector=step.table_selector,
            anchor_row=snapped_row,
            anchor_col=snapped_col,
            values=values,
            table_index=step.table_index,
            tab_panel_id=step.tab_panel_id,
            step_delay_ms=step_delay_ms,
            log=log,
        )


def run_import_fields(
    page: Page,
    p: ImportPage,
    book: ExcelBook,
    log: Callable[[str], None],
    *,
    step_delay_ms: int = 0,
    rule_ctx: RuleContext | None = None,
    import_fields: list[FieldMapping] | None = None,
) -> None:
    if not p.fields:
        if p.confirm_only:
            log(f"  确认页：{p.name}")
        return
    field_id_map: dict[tuple[str, str, str], str] = {}
    if import_fields:
        for field in import_fields:
            if field.id:
                field_id_map[(field.page_name, field.excel_sheet, field.excel_cell.upper())] = field.id
    for field in p.fields:
        if not field.enabled:
            continue
        binding_id = field_id_map.get((p.name, field.excel.sheet, field.excel.cell.upper()))
        label = field.web
        has_rules = bool(rule_ctx and rule_ctx.rules)
        if not _gate_binding(binding_id, label, rule_ctx, log, has_rules=has_rules):
            continue
        raw = book.read_cell(field.excel)
        if raw in (None, "") and field.default is not None:
            raw = field.default
        if field.required and raw in (None, ""):
            raise RuntimeError(f"必填 Excel 为空：{field.excel.sheet}!{field.excel.cell}")
        value = cast_value(raw, field.cast)
        value = apply_transform(value, getattr(field, "transform", ""))
        changed = fill_input(page, field.web, value, step_delay_ms=step_delay_ms)
        if changed:
            log(f"  录入字段 {field.web} = {value}  ← {field.excel.sheet}!{field.excel.cell}")
        elif raw in (None, ""):
            log(f"  跳过字段 {field.web}（Excel 为空）")
        else:
            log(f"  跳过字段 {field.web}（值未变）")


def _flow_ends_with_click(flow: tuple | list) -> bool:
    steps = [step for step in flow if getattr(step, "enabled", True)]
    return bool(steps) and getattr(steps[-1], "step_type", "") == "click"


def _flow_already_submitted(
    flow: tuple | list,
    *,
    submit_mode: str,
    submit_text: str,
    submit_selector: str,
) -> bool:
    """True when the import flow's last click step already performed the submit action."""
    steps = [step for step in flow if getattr(step, "enabled", True)]
    if not steps or getattr(steps[-1], "step_type", "") != "click":
        return False
    last = steps[-1]
    flow_selector = (getattr(last, "selector", "") or "").strip()
    flow_label = (getattr(last, "label", "") or "").strip()
    if submit_mode == "selector" and submit_selector:
        return flow_selector == submit_selector.strip()
    if submit_mode == "text" and submit_text:
        text = submit_text.strip()
        if flow_label and (text in flow_label or flow_label in text):
            return True
        return flow_selector in ("input[name='commit']", 'input[name="commit"]')
    return True


def _wait_after_import_page(
    page: Page,
    p: ImportPage,
    log: Callable[[str], None],
    *,
    step_delay_ms: int = 0,
    max_wait_ms: int = 5000,
) -> None:
    wait_mode = getattr(p, "wait_mode", "networkidle") or "networkidle"
    success_mode = getattr(p, "success_mode", "none") or "none"
    if wait_mode != "none":
        wait_after_action(
            page,
            mode=wait_mode,
            selector=getattr(p, "wait_selector", ""),
            max_wait_ms=max_wait_ms,
        )
    if success_mode != "none" and not check_success_by_rule(
        page,
        mode=success_mode,
        selector=getattr(p, "success_selector", ""),
        part=p.part or _part_from_page(p),
    ):
        raise RuntimeError(f"提交后未检测到完成状态：{p.name}")
    log(f"  本页流程已完成：{p.name}")
    _pause_step(page, step_delay_ms)


def run_import_submit(
    page: Page,
    p: ImportPage,
    log: Callable[[str], None],
    *,
    dry_run: bool,
    has_import_work: bool = False,
    ask_action: Callable[[str | None], UserAction] | None = None,
    pause_before_submit: bool = False,
    step_delay_ms: int = 0,
    page_flow: tuple | list | None = None,
    max_wait_ms: int = 8000,
) -> None:
    if dry_run:
        log("  dry-run：未提交")
        return
    submit_mode, submit_text, submit_selector = _resolve_import_submit(
        p,
        has_import_work=has_import_work,
    )
    flow = tuple(page_flow or getattr(p, "flow", ()) or ())
    if submit_mode == "none":
        if has_import_work:
            if flow and _flow_ends_with_click(flow):
                log(f"  本页流程已完成：{p.name}")
            else:
                _wait_after_import_page(
                    page, p, log, step_delay_ms=step_delay_ms, max_wait_ms=max_wait_ms
                )
        else:
            log("  本页无需提交")
        return
    if pause_before_submit and ask_action:
        action = ask_action(
            f"{p.name}：录入已完成，请检查页面。"
            "点「继续」提交，「跳过」不提交本页，「退出」结束任务。"
        )
        if action == "skip":
            log("  已跳过提交")
            return
        if action == "quit":
            raise TaskCancelled("用户取消任务")
    submit_label = submit_text or submit_selector or submit_mode
    already_submitted = _flow_already_submitted(
        flow,
        submit_mode=submit_mode,
        submit_text=submit_text,
        submit_selector=submit_selector,
    )
    if already_submitted:
        log(f"  提交：{submit_label}（流程已点击，等待页面响应）")
    else:
        log(f"  提交：{submit_label}")
        click_submit_by_rule(
            page,
            mode=submit_mode,
            submit_text=submit_text,
            selector=submit_selector,
        )
    wait_mode = getattr(p, "wait_mode", "bizwar_notice") or "networkidle"
    success_mode = getattr(p, "success_mode", "bizwar_part") or "none"
    if wait_mode != "none":
        wait_after_action(
            page,
            mode=wait_mode,
            selector=getattr(p, "wait_selector", ""),
            max_wait_ms=max_wait_ms,
        )
    if not check_success_by_rule(
        page,
        mode=success_mode,
        selector=getattr(p, "success_selector", ""),
        part=p.part or _part_from_page(p),
    ):
        raise RuntimeError(f"提交后未检测到完成状态：{p.name}")
    log(f"  已提交：{p.name}")
    _pause_step(page, step_delay_ms)


def run_import_page(
    page: Page,
    p: ImportPage,
    book: ExcelBook,
    *,
    dry_run: bool,
    log: Callable[[str], None],
    step_delay_ms: int = 0,
    ask_action: Callable[[str | None], UserAction] | None = None,
    pause_before_submit: bool = False,
    table_configs: list[TableExportConfig] | None = None,
    import_fields: list[FieldMapping] | None = None,
    rules: list[RuleConfig] | None = None,
    binding_rule_combine: dict[str, str] | None = None,
) -> None:
    tables = _page_tables(table_configs or [], p.name, "import")
    flow = tuple(getattr(p, "flow", ()) or ())
    has_import_work = _page_has_import_work(p, tables, flow)
    rule_ctx = None
    if import_fields is not None and rules is not None:
        rule_ctx = build_rule_context(
            import_fields,
            rules,
            binding_rule_combine or {},
            book,
        )
    if flow:
        for step in sorted(flow, key=lambda item: getattr(item, "order", 0)):
            run_import_flow_step(
                page,
                step,
                book,
                log,
                step_delay_ms=step_delay_ms,
                rule_ctx=rule_ctx,
                import_fields=import_fields,
                table_configs=table_configs,
            )
    else:
        run_import_fields(
            page,
            p,
            book,
            log,
            step_delay_ms=step_delay_ms,
            rule_ctx=rule_ctx,
            import_fields=import_fields,
        )
        run_import_tables(page, tables, book, log, step_delay_ms=step_delay_ms)
    run_import_submit(
        page,
        p,
        log,
        dry_run=dry_run,
        has_import_work=has_import_work,
        ask_action=ask_action,
        pause_before_submit=pause_before_submit,
        step_delay_ms=step_delay_ms,
        page_flow=flow,
        max_wait_ms=max(8000, step_delay_ms * 3),
    )


def run_export_page(
    page: Page,
    p: ExportPage,
    book: ExcelBook,
    log: Callable[[str], None],
    *,
    table_configs: list[TableExportConfig] | None = None,
    step_delay_ms: int = 0,
) -> None:
    table_cells = {
        (t.excel_sheet, t.start_cell.upper())
        for t in (table_configs or [])
        if t.enabled and t.page_name == p.name and t.direction == "export"
    }
    for field in p.fields:
        if not field.enabled:
            continue
        cell_key = (field.excel.sheet, field.excel.cell.upper())
        if cell_key in table_cells:
            log(f"  跳过单值导出 {field.web}（{field.excel.sheet}!{field.excel.cell} 已绑定表格）")
            continue
        raw = read_field_value(page, field.web, field.field_type)
        if raw in (None, "") and field.default is not None:
            raw = field.default
        if field.required and raw in (None, ""):
            raise RuntimeError(f"必填网页字段为空：{p.name} {field.web}")
        value = cast_value(raw, field.cast)
        book.write_cell(field.excel, value)
        log(f"  回填 {field.web} → {field.excel.sheet}!{field.excel.cell} = {value}")
        _pause_step(page, step_delay_ms)


def _page_tables(
    table_configs: list[TableExportConfig],
    page_name: str,
    direction: str,
) -> list[TableExportConfig]:
    return [
        table
        for table in table_configs
        if table.enabled and table.page_name == page_name and table.direction == direction
    ]


def run_import_tables(
    page: Page,
    tables: list[TableExportConfig],
    book: ExcelBook,
    log: Callable[[str], None],
    *,
    step_delay_ms: int = 0,
) -> None:
    for table in tables:
        table = table.normalized()
        tab_hint = f" · Tab #{table.tab_panel_id}" if table.tab_panel_id else ""
        values, snapped_row, snapped_col = read_excel_for_table_import(
            page,
            book,
            table_selector=table.table_selector,
            anchor_row=table.anchor_row,
            anchor_col=table.anchor_col,
            excel_sheet=table.excel_sheet,
            start_cell=table.start_cell,
            table_index=table.table_index,
            tab_panel_id=table.tab_panel_id,
            row_count=table.row_count,
            column_count=table.column_count,
        )
        try:
            write_table_data(
                page,
                table_selector=table.table_selector,
                anchor_row=snapped_row,
                anchor_col=snapped_col,
                values=values,
                table_index=table.table_index,
                tab_panel_id=table.tab_panel_id,
                step_delay_ms=step_delay_ms,
                log=log,
            )
        except (TimeoutError, PlaywrightTimeoutError) as exc:
            raise TimeoutError(
                f"表格录入超时：{table.excel_sheet}!{table.start_cell}{tab_hint}。"
                f"若为 BizWar 报表 Tab，请先手动打开该 Tab 并重新点选表格。"
                f" 详情：{exc}"
            ) from exc
        log(
            f"  录入表格 {table.table_selector}{tab_hint} ← {table.excel_sheet}!{table.start_cell}"
            f" ({len(values)} 行)"
        )


def run_export_tables(
    page: Page,
    tables: list[TableExportConfig],
    book: ExcelBook,
    log: Callable[[str], None],
    *,
    step_delay_ms: int = 0,
) -> None:
    for table in tables:
        table = table.normalized()
        tab_hint = ""
        if table.tab_panel_id:
            tab_hint = f" · Tab #{table.tab_panel_id}"
        elif table.table_selector:
            tab_hint = f" · {table.table_selector}"
        if is_report_tab_panel(table.tab_panel_id):
            log(f"  打开 Tab #{table.tab_panel_id.lstrip('#')}")
        try:
            values = read_table_data(
                page,
                table_selector=table.table_selector,
                anchor_row=table.anchor_row,
                anchor_col=table.anchor_col,
                table_index=table.table_index,
                tab_panel_id=table.tab_panel_id,
                row_count=table.row_count,
                column_count=table.column_count,
            )
        except (TimeoutError, PlaywrightTimeoutError) as exc:
            scope_hint = ""
            if table.tab_panel_id in {"mygames_main", "decisions"}:
                scope_hint = "（此为页面内容区，不是报表 Tab）"
            raise TimeoutError(
                f"表格导出超时：{table.excel_sheet}!{table.start_cell}{tab_hint}{scope_hint}。"
                f"请确认已打开正确页面且表格已加载。"
                f" 详情：{exc}"
            ) from exc
        book.write_table(sheet=table.excel_sheet, start_cell=table.start_cell, values=values)
        log(
            f"  导出表格 {table.table_selector}{tab_hint} → {table.excel_sheet}!{table.start_cell}"
            f" ({len(values)} 行)"
        )
        _pause_step(page, step_delay_ms)


def _operation_delay_ms(session: SessionConfig) -> int:
    return max(0, int(round(session.operation_interval_sec * 1000)))


def execute_task_loop(
    page: Page,
    ctx_browser: BrowserSession,
    session: SessionConfig,
    ctx: BizwarContext,
    state: TaskState,
    pages: list[ImportPage] | list[ExportPage],
    table_configs: list[TableExportConfig],
    *,
    dry_run: bool = False,
    skip_precheck: bool = False,
    pause_before_page: bool = False,
    pause_before_submit: bool = False,
    auto_accept_dialogs: bool = True,
    log: Callable[[str], None] | None = None,
    ask_action: Callable[[str | None], UserAction] | None = None,
    import_fields: list[FieldMapping] | None = None,
    rules: list[RuleConfig] | None = None,
    binding_rule_combine: dict[str, str] | None = None,
    end_index: int | None = None,
    run_control: TaskRunControl | None = None,
) -> TaskState:
    _log = log or print
    _ask = ask_action or prompt_user_action
    step_delay_ms = 0

    dialog_log: list[dict[str, Any]] = []
    attach_dialog_handler(
        page,
        dialog_log,
        auto_accept=auto_accept_dialogs,
        on_dialog=lambda message: _log(f"  [弹框] {message}"),
        ask_action=_ask if not auto_accept_dialogs else None,
    )

    active_pages = [p for p in pages if getattr(p, "enabled", True)]
    last_index = len(active_pages) - 1
    if end_index is not None:
        last_index = min(last_index, max(-1, int(end_index)))
    if last_index < 0:
        state.status = "done"
        state.current_index = 0
        state_path = session.import_state if state.mode == "import" else session.export_state
        save_task_state(state_path, state)
        _log("截止页早于可执行范围，任务结束。")
        return state

    generic_run = any(is_generic_page(p) for p in active_pages)
    needs_bizwar_login = "bizwar.cn" in (session.base_url or "")
    if generic_run and not needs_bizwar_login:
        _log("使用通用 URL 配置执行；如目标网站需要登录，请先在常驻 Chrome 中手动登录。")
    else:
        if generic_run and needs_bizwar_login:
            _log("BizWar 站点：检查登录状态…")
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
        warning = book.formula_cache_warning()
        if warning and state.mode == "import":
            _log(f"警告：{warning}")

    if last_index < len(active_pages) - 1:
        _log(f"截止页面：{active_pages[last_index].name}（第 {last_index + 1}/{len(active_pages)} 页）")

    idx = state.current_index
    while idx <= last_index:
        try:
            if run_control is not None:
                if run_control.is_cancel_requested():
                    raise TaskCancelled("用户取消任务")

                def _enter_pause(current_idx: int = idx) -> None:
                    state.status = "paused"
                    state.current_index = current_idx
                    save_task_state(state_path, state)
                    _log("任务已暂停（点击「继续任务」后从当前页继续）")

                run_control.checkpoint(on_enter_pause=_enter_pause)
                if state.status == "paused":
                    state.status = "running"
                    save_task_state(state_path, state)
                    _log("任务已继续")
        except TaskCancelled:
            state.status = "quit"
            state.current_index = idx
            save_task_state(state_path, state)
            _log("任务已取消")
            return state

        p = active_pages[idx]
        if state.mode == "import":
            assert isinstance(p, ImportPage)
            page_tables = _page_tables(table_configs, p.name, "import")
            page_flow = tuple(getattr(p, "flow", ()) or ())
            if not _page_has_import_work(p, page_tables, page_flow):
                _log(f"  跳过页面（无录入绑定）：{p.name}")
                idx += 1
                state.current_index = idx
                continue
        else:
            assert isinstance(p, ExportPage)
            export_tables = _page_tables(table_configs, p.name, "export")
            if not p.fields and not export_tables:
                _log(f"  跳过页面（无导出绑定）：{p.name}")
                idx += 1
                state.current_index = idx
                continue

        url = page_url(ctx, p, session)
        _log(f"\n[{idx + 1}/{len(active_pages)}] {p.name} → {url}")
        state.current_index = idx
        state.status = "running"
        save_task_state(state_path, state)

        if pause_before_page:
            action = _ask(f"即将处理：{p.name}")
            if action == "quit":
                state.status = "quit"
                save_task_state(state_path, state)
                _log("任务已取消")
                return state
            if action == "skip":
                state.skipped_parts.append(page_state_key(p))
                idx += 1
                continue

        while True:
            try:
                if run_control is not None and run_control.is_cancel_requested():
                    raise TaskCancelled("用户取消任务")
                goto_and_wait(page, url, step_delay_ms=step_delay_ms)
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
                        raise RuntimeError("录入需要 Excel 路径")
                    run_import_page(
                        page,
                        p,
                        book,
                        dry_run=dry_run,
                        log=_log,
                        step_delay_ms=step_delay_ms,
                        ask_action=_ask,
                        pause_before_submit=pause_before_submit,
                        table_configs=table_configs,
                        import_fields=import_fields,
                        rules=rules,
                        binding_rule_combine=binding_rule_combine,
                    )
                else:
                    assert isinstance(p, ExportPage)
                    if book is None:
                        raise RuntimeError("导出需要 Excel 路径")
                    run_export_page(page, p, book, _log, table_configs=table_configs, step_delay_ms=step_delay_ms)
                    run_export_tables(page, _page_tables(table_configs, p.name, "export"), book, _log, step_delay_ms=step_delay_ms)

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

            except TaskCancelled:
                state.status = "quit"
                state.current_index = idx
                save_task_state(state_path, state)
                _log("任务已取消")
                return state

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
                    state.status = "quit"
                    save_task_state(state_path, state)
                    _log("任务已取消")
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
