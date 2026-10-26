from __future__ import annotations

import uuid
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from .config_model import FieldMapping, TableExportConfig

StepType = Literal["fill", "click", "table"]


@dataclass(frozen=True)
class ImportFlowStep:
    id: str
    page_name: str
    step_type: StepType
    order: int
    enabled: bool = True
    label: str = ""
    web: str = ""
    excel_sheet: str = ""
    excel_cell: str = ""
    field_type: str = "input"
    cast: str | None = None
    default: str | None = None
    required: bool = False
    transform: str = ""
    selector: str = ""
    table_selector: str = ""
    anchor_row: int = 1
    anchor_col: int = 1
    start_cell: str = ""
    row_count: int = 0
    column_count: int = 0
    table_index: int = 0
    tab_panel_id: str = ""

    @staticmethod
    def new_id() -> str:
        return uuid.uuid4().hex[:12]

    def fill_key(self) -> tuple[str, str, str, str] | None:
        if self.step_type != "fill":
            return None
        return ("fill", self.page_name, self.excel_sheet, self.excel_cell.upper())

    def table_key(self) -> tuple[str, str, str, str] | None:
        if self.step_type != "table":
            return None
        cell = self.start_cell or self.excel_cell
        return ("table", self.page_name, self.excel_sheet, cell.upper())

    def summary(self) -> str:
        if self.step_type == "fill":
            return f"{self.excel_sheet}!{self.excel_cell} → {self.web or '?'}"
        if self.step_type == "click":
            return self.selector or "?"
        cell = self.start_cell or self.excel_cell
        return f"{self.excel_sheet}!{cell} → {self.table_selector or '?'}"

    def icon(self) -> str:
        return {"fill": "录入", "click": "确认", "table": "表格"}[self.step_type]

    def display_title(self) -> str:
        return self.label.strip() if self.label.strip() else self.icon()


def fill_step_from_field(field: FieldMapping, *, order: int) -> ImportFlowStep:
    return ImportFlowStep(
        id=ImportFlowStep.new_id(),
        page_name=field.page_name,
        step_type="fill",
        order=order,
        enabled=field.enabled,
        label=field.label,
        web=field.web,
        excel_sheet=field.excel_sheet,
        excel_cell=field.excel_cell,
        field_type=field.field_type,
        cast=field.cast,
        default=field.default,
        required=field.required,
        transform=field.transform,
    )


def table_step_from_binding(table: TableExportConfig, *, order: int) -> ImportFlowStep:
    table = table.normalized()
    return ImportFlowStep(
        id=ImportFlowStep.new_id(),
        page_name=table.page_name,
        step_type="table",
        order=order,
        enabled=table.enabled,
        label=table.label,
        table_selector=table.table_selector,
        anchor_row=table.anchor_row,
        anchor_col=table.anchor_col,
        excel_sheet=table.excel_sheet,
        start_cell=table.start_cell,
        row_count=table.row_count,
        column_count=table.column_count,
        table_index=table.table_index,
        tab_panel_id=table.tab_panel_id,
    )


def click_step(page_name: str, selector: str, *, order: int, label: str = "") -> ImportFlowStep:
    return ImportFlowStep(
        id=ImportFlowStep.new_id(),
        page_name=page_name,
        step_type="click",
        order=order,
        selector=selector,
        label=label or "确认",
    )


def _field_fill_key(field: FieldMapping) -> tuple[str, str, str, str]:
    return ("fill", field.page_name, field.excel_sheet, field.excel_cell.upper())


def _table_key(table: TableExportConfig) -> tuple[str, str, str, str]:
    return ("table", table.page_name, table.excel_sheet, table.start_cell.upper())


def _update_fill_step(step: ImportFlowStep, field: FieldMapping) -> ImportFlowStep:
    return replace(
        step,
        enabled=field.enabled,
        label=field.label.strip() or step.label,
        web=field.web,
        excel_sheet=field.excel_sheet,
        excel_cell=field.excel_cell,
        field_type=field.field_type,
        cast=field.cast,
        default=field.default,
        required=field.required,
        transform=field.transform.strip() or step.transform,
    )


def _update_table_step(step: ImportFlowStep, table: TableExportConfig) -> ImportFlowStep:
    table = table.normalized()
    return replace(
        step,
        enabled=table.enabled,
        label=table.label.strip() or step.label,
        table_selector=table.table_selector,
        anchor_row=table.anchor_row,
        anchor_col=table.anchor_col,
        excel_sheet=table.excel_sheet,
        start_cell=table.start_cell,
        row_count=table.row_count,
        column_count=table.column_count,
        table_index=table.table_index,
        tab_panel_id=table.tab_panel_id,
    )


def renumber_flow_by_page(flow: list[ImportFlowStep]) -> list[ImportFlowStep]:
    grouped: dict[str, list[ImportFlowStep]] = {}
    for step in flow:
        grouped.setdefault(step.page_name, []).append(step)
    result: list[ImportFlowStep] = []
    for page_name in grouped:
        for idx, step in enumerate(sorted(grouped[page_name], key=lambda item: item.order)):
            result.append(replace(step, order=idx))
    return result


def flow_steps_for_page(flow: list[ImportFlowStep], page_name: str) -> list[ImportFlowStep]:
    return sorted(
        [step for step in flow if step.page_name == page_name and step.enabled],
        key=lambda item: item.order,
    )


def sync_flow_from_bindings(
    flow: list[ImportFlowStep],
    import_fields: list[FieldMapping],
    table_exports: list[TableExportConfig],
) -> list[ImportFlowStep]:
    field_map = {_field_fill_key(field): field for field in import_fields if field.enabled}
    table_map = {
        _table_key(table): table
        for table in table_exports
        if table.enabled and table.direction == "import"
    }
    # Guard: empty bindings must not wipe an existing fill/table flow (e.g. UI not loaded yet).
    if not field_map and not table_map:
        if any(step.step_type in {"fill", "table"} for step in flow):
            return renumber_flow_by_page(list(flow))

    kept: list[ImportFlowStep] = []
    seen_fill: set[tuple[str, str, str, str]] = set()
    seen_table: set[tuple[str, str, str, str]] = set()

    for step in sorted(flow, key=lambda item: (item.page_name, item.order)):
        if step.step_type == "click":
            kept.append(step)
            continue
        if step.step_type == "fill":
            key = step.fill_key()
            if key and key in field_map:
                kept.append(_update_fill_step(step, field_map[key]))
                seen_fill.add(key)
            continue
        if step.step_type == "table":
            key = step.table_key()
            if key and key in table_map:
                kept.append(_update_table_step(step, table_map[key]))
                seen_table.add(key)

    page_next: dict[str, int] = {}
    for step in kept:
        page_next[step.page_name] = max(page_next.get(step.page_name, 0), step.order + 1)

    for key, field in field_map.items():
        if key in seen_fill:
            continue
        order = page_next.get(field.page_name, 0)
        kept.append(fill_step_from_field(field, order=order))
        page_next[field.page_name] = order + 1

    for key, table in table_map.items():
        if key in seen_table:
            continue
        order = page_next.get(table.page_name, 0)
        kept.append(table_step_from_binding(table, order=order))
        page_next[table.page_name] = order + 1

    return renumber_flow_by_page(kept)


def migrate_legacy_import_flow(
    import_fields: list[FieldMapping],
    table_exports: list[TableExportConfig],
) -> list[ImportFlowStep]:
    has_legacy = any(
        getattr(field, "confirm_selector", "") or getattr(field, "step_order", 0)
        for field in import_fields
    )
    if not has_legacy:
        return sync_flow_from_bindings([], import_fields, table_exports)

    indexed = list(enumerate(import_fields))
    indexed.sort(
        key=lambda item: (
            item[1].step_order if getattr(item[1], "step_order", 0) > 0 else 1_000_000 + item[0],
            _excel_row_col(item[1].excel_cell)[0],
            _excel_row_col(item[1].excel_cell)[1],
        )
    )

    steps: list[ImportFlowStep] = []
    page_next: dict[str, int] = {}
    seen_fill: set[tuple[str, str, str, str]] = set()

    for _idx, field in indexed:
        if not field.enabled:
            continue
        key = _field_fill_key(field)
        if key in seen_fill:
            continue
        seen_fill.add(key)
        order = page_next.get(field.page_name, 0)
        steps.append(fill_step_from_field(field, order=order))
        page_next[field.page_name] = order + 1
        confirm = getattr(field, "confirm_selector", "") or ""
        if confirm:
            order = page_next[field.page_name]
            steps.append(
                click_step(field.page_name, confirm, order=order, label="确认")
            )
            page_next[field.page_name] = order + 1

    for table in table_exports:
        if not table.enabled or table.direction != "import":
            continue
        key = _table_key(table)
        if key in {_table_key_from_step(step) for step in steps if step.step_type == "table"}:
            continue
        order = page_next.get(table.page_name, 0)
        steps.append(table_step_from_binding(table, order=order))
        page_next[table.page_name] = order + 1

    return renumber_flow_by_page(steps)


def _table_key_from_step(step: ImportFlowStep) -> tuple[str, str, str, str] | None:
    return step.table_key()


def _excel_row_col(cell: str) -> tuple[int, int]:
    col_letters = ""
    row_digits = ""
    for char in cell.upper():
        if char.isalpha():
            col_letters += char
        elif char.isdigit():
            row_digits += char
    col = 0
    for char in col_letters:
        col = col * 26 + (ord(char) - ord("A") + 1)
    row = int(row_digits or "1")
    return row, col


def ensure_project_import_flow(
    import_flow: list[ImportFlowStep],
    import_fields: list[FieldMapping],
    table_exports: list[TableExportConfig],
) -> list[ImportFlowStep]:
    if import_flow:
        return sync_flow_from_bindings(import_flow, import_fields, table_exports)
    return migrate_legacy_import_flow(import_fields, table_exports)


def sync_export_flow_from_bindings(
    flow: list[ImportFlowStep],
    export_fields: list[FieldMapping],
    table_exports: list[TableExportConfig],
) -> list[ImportFlowStep]:
    field_map = {_field_fill_key(field): field for field in export_fields if field.enabled}
    table_map = {
        _table_key(table): table
        for table in table_exports
        if table.enabled and table.direction == "export"
    }

    kept: list[ImportFlowStep] = []
    seen_fill: set[tuple[str, str, str, str]] = set()
    seen_table: set[tuple[str, str, str, str]] = set()

    for step in sorted(flow, key=lambda item: (item.page_name, item.order)):
        if step.step_type == "click":
            continue
        if step.step_type == "fill":
            key = step.fill_key()
            if key and key in field_map:
                kept.append(_update_fill_step(step, field_map[key]))
                seen_fill.add(key)
            continue
        if step.step_type == "table":
            key = step.table_key()
            if key and key in table_map:
                kept.append(_update_table_step(step, table_map[key]))
                seen_table.add(key)

    page_next: dict[str, int] = {}
    for step in kept:
        page_next[step.page_name] = max(page_next.get(step.page_name, 0), step.order + 1)

    for key, field in field_map.items():
        if key in seen_fill:
            continue
        order = page_next.get(field.page_name, 0)
        kept.append(fill_step_from_field(field, order=order))
        page_next[field.page_name] = order + 1

    for key, table in table_map.items():
        if key in seen_table:
            continue
        order = page_next.get(table.page_name, 0)
        kept.append(table_step_from_binding(table, order=order))
        page_next[table.page_name] = order + 1

    return renumber_flow_by_page(kept)


def ensure_project_export_flow(
    export_flow: list[ImportFlowStep],
    export_fields: list[FieldMapping],
    table_exports: list[TableExportConfig],
) -> list[ImportFlowStep]:
    return sync_export_flow_from_bindings(export_flow, export_fields, table_exports)


def strip_legacy_field_metadata(fields: list[FieldMapping]) -> list[FieldMapping]:
    cleaned: list[FieldMapping] = []
    for field in fields:
        if getattr(field, "confirm_selector", "") or getattr(field, "step_order", 0):
            cleaned.append(
                replace(field, confirm_selector="", step_order=0)
            )
        else:
            cleaned.append(field)
    return cleaned


def import_flow_step_to_dict(step: ImportFlowStep) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": step.id,
        "page_name": step.page_name,
        "step_type": step.step_type,
        "order": step.order,
        "enabled": step.enabled,
        "label": step.label,
    }
    if step.step_type == "fill":
        data.update(
            {
                "web": step.web,
                "excel_sheet": step.excel_sheet,
                "excel_cell": step.excel_cell,
                "field_type": step.field_type,
                "cast": step.cast or "",
                "default": step.default or "",
                "required": step.required,
                "transform": step.transform or "",
            }
        )
    elif step.step_type == "click":
        data["selector"] = step.selector
    else:
        data.update(
            {
                "table_selector": step.table_selector,
                "anchor_row": step.anchor_row,
                "anchor_col": step.anchor_col,
                "excel_sheet": step.excel_sheet,
                "start_cell": step.start_cell,
                "row_count": step.row_count,
                "column_count": step.column_count,
                "table_index": step.table_index,
                "tab_panel_id": step.tab_panel_id,
            }
        )
    return data


def import_flow_step_from_dict(raw: dict[str, Any]) -> ImportFlowStep:
    step_type = str(raw.get("step_type") or raw.get("type") or "fill")
    if step_type not in ("fill", "click", "table"):
        step_type = "fill"
    return ImportFlowStep(
        id=str(raw.get("id") or ImportFlowStep.new_id()),
        page_name=str(raw.get("page_name") or raw.get("页面名称") or ""),
        step_type=step_type,  # type: ignore[arg-type]
        order=int(raw.get("order") or raw.get("顺序") or 0),
        enabled=bool(raw.get("enabled", True)),
        label=str(raw.get("label") or raw.get("名称") or raw.get("备注") or ""),
        web=str(raw.get("web") or raw.get("网页选择器") or ""),
        excel_sheet=str(raw.get("excel_sheet") or raw.get("sheet") or ""),
        excel_cell=str(raw.get("excel_cell") or raw.get("cell") or ""),
        field_type=str(raw.get("field_type") or "input"),
        cast=_none_if_blank(raw.get("cast")),
        default=_none_if_blank(raw.get("default")),
        required=bool(raw.get("required", False)),
        transform=str(raw.get("transform") or raw.get("转换公式") or raw.get("转换") or ""),
        selector=str(raw.get("selector") or raw.get("确认选择器") or ""),
        table_selector=str(raw.get("table_selector") or raw.get("selector") or ""),
        anchor_row=int(raw.get("anchor_row") or 1),
        anchor_col=int(raw.get("anchor_col") or 1),
        start_cell=str(raw.get("start_cell") or raw.get("excel_cell") or "A1"),
        row_count=int(raw.get("row_count") or 0),
        column_count=int(raw.get("column_count") or 0),
        table_index=int(raw.get("table_index") or 0),
        tab_panel_id=str(raw.get("tab_panel_id") or ""),
    )


def _none_if_blank(value: Any) -> str | None:
    text = "" if value is None else str(value).strip()
    return text or None


def rename_page_references(
    *,
    pages: list,
    import_fields: list,
    export_fields: list,
    table_exports: list,
    import_flow: list[ImportFlowStep],
    export_flow: list[ImportFlowStep] | None = None,
    old_name: str,
    new_name: str,
) -> tuple[list, list, list, list, list[ImportFlowStep], list[ImportFlowStep]]:
    old_name = old_name.strip()
    new_name = new_name.strip()
    export_flow = list(export_flow or [])
    if not old_name or not new_name or old_name == new_name:
        return pages, import_fields, export_fields, table_exports, import_flow, export_flow

    updated_pages = [
        replace(page, name=new_name) if page.name == old_name else page
        for page in pages
    ]
    updated_import_fields = [
        replace(field, page_name=new_name) if field.page_name == old_name else field
        for field in import_fields
    ]
    updated_export_fields = [
        replace(field, page_name=new_name) if field.page_name == old_name else field
        for field in export_fields
    ]
    updated_tables = [
        replace(table, page_name=new_name) if table.page_name == old_name else table
        for table in table_exports
    ]
    updated_import_flow = [
        replace(step, page_name=new_name) if step.page_name == old_name else step
        for step in import_flow
    ]
    updated_export_flow = [
        replace(step, page_name=new_name) if step.page_name == old_name else step
        for step in export_flow
    ]
    return (
        updated_pages,
        updated_import_fields,
        updated_export_fields,
        updated_tables,
        updated_import_flow,
        updated_export_flow,
    )


def remove_import_steps(
    flow: list[ImportFlowStep],
    import_fields: list[FieldMapping],
    table_exports: list[TableExportConfig],
    step_ids: set[str],
) -> tuple[list[ImportFlowStep], list[FieldMapping], list[TableExportConfig]]:
    """Remove flow steps and their backing fill/table bindings."""
    return _remove_flow_steps(
        flow,
        import_fields,
        table_exports,
        step_ids,
        field_direction=None,
        table_direction="import",
    )


def remove_export_steps(
    flow: list[ImportFlowStep],
    export_fields: list[FieldMapping],
    table_exports: list[TableExportConfig],
    step_ids: set[str],
) -> tuple[list[ImportFlowStep], list[FieldMapping], list[TableExportConfig]]:
    """Remove export flow steps and their backing fill/table bindings."""
    return _remove_flow_steps(
        flow,
        export_fields,
        table_exports,
        step_ids,
        field_direction="export",
        table_direction="export",
    )


def _remove_flow_steps(
    flow: list[ImportFlowStep],
    fields: list[FieldMapping],
    table_exports: list[TableExportConfig],
    step_ids: set[str],
    *,
    field_direction: str | None,
    table_direction: str,
) -> tuple[list[ImportFlowStep], list[FieldMapping], list[TableExportConfig]]:
    if not step_ids:
        return flow, fields, table_exports

    remove_fill_keys: set[tuple[str, str, str, str]] = set()
    remove_table_keys: set[tuple[str, str, str, str]] = set()
    for step in flow:
        if step.id not in step_ids:
            continue
        if step.step_type == "fill":
            key = step.fill_key()
            if key:
                remove_fill_keys.add(key)
        elif step.step_type == "table":
            key = step.table_key()
            if key:
                remove_table_keys.add(key)

    updated_fields = [
        field
        for field in fields
        if _field_fill_key(field) not in remove_fill_keys
        and (field_direction is None or field.direction == field_direction)
    ]
    updated_tables = [
        table
        for table in table_exports
        if not (table.direction == table_direction and _table_key(table) in remove_table_keys)
    ]
    updated_flow = renumber_flow_by_page([step for step in flow if step.id not in step_ids])
    return updated_flow, updated_fields, updated_tables
