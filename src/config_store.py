from __future__ import annotations

import hashlib
import re
from dataclasses import replace
from pathlib import Path
from typing import Any

import yaml
from openpyxl import Workbook, load_workbook

from .bizwar_config import (
    SessionConfig,
    load_export_config,
    load_import_config,
    load_session,
    save_export_config,
    save_import_config,
    save_session,
)
from .config_model import FieldMapping, PageConfig, ProjectConfig, WorkbookProfile, project_from_legacy

PAGE_SHEET = "页面配置"
IMPORT_SHEET = "录入配置"
EXPORT_SHEET = "导出配置"


def load_project(session_path: str = "config/session.yaml") -> ProjectConfig:
    session = load_session(session_path)
    if session.excel_path and profile_path_for_excel(session.excel_path).exists():
        with open(profile_path_for_excel(session.excel_path), "r", encoding="utf-8") as f:
            raw = yaml.safe_load(f) or {}
        return _project_from_profile(raw, session, session.excel_path)
    import_pages = load_import_config(session.import_config_path, input_sheet=session.input_sheet)
    export_pages = load_export_config(session.export_config_path, output_sheet=session.output_sheet)
    return project_from_legacy(session, import_pages, export_pages)


def save_project(project: ProjectConfig) -> None:
    save_session(project.session)
    save_import_config(project.session.import_config_path, project.to_import_pages())
    save_export_config(project.session.export_config_path, project.to_export_pages())


def profile_path_for_excel(excel_path: str, profiles_dir: str = "config/excel_profiles") -> Path:
    path = Path(excel_path)
    stem = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff._-]+", "_", path.stem).strip("._") or "excel"
    digest = hashlib.sha1(str(path.resolve()).lower().encode("utf-8")).hexdigest()[:10]
    return Path(profiles_dir) / f"{stem}-{digest}.yaml"


def load_project_for_excel(excel_path: str, base_project: ProjectConfig | None = None) -> ProjectConfig:
    base = base_project or load_project()
    profile_path = profile_path_for_excel(excel_path)
    if not profile_path.exists():
        project = _new_project_from_excel_or_empty(excel_path, base)
        save_project_profile(project)
        return project

    with open(profile_path, "r", encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    return _project_from_profile(raw, base.session, excel_path)


def _new_project_from_excel_or_empty(excel_path: str, base: ProjectConfig) -> ProjectConfig:
    """Create a fresh per-Excel project without inheriting hard-coded pages."""
    try:
        wb = load_workbook(excel_path, data_only=True)
        pages = _read_pages(wb)
        import_fields = _read_fields(wb, IMPORT_SHEET, "import")
        export_fields = _read_fields(wb, EXPORT_SHEET, "export")
    except Exception:
        pages = []
        import_fields = []
        export_fields = []

    return ProjectConfig(
        session=replace(base.session, excel_path=excel_path),
        pages=pages,
        import_fields=import_fields,
        export_fields=export_fields,
    )


def save_project_profile(project: ProjectConfig) -> Path | None:
    """Save the current GUI project as the profile for its Excel file."""
    save_session(project.session)
    if not project.session.excel_path:
        return None

    profile_path = profile_path_for_excel(project.session.excel_path)
    profile_path.parent.mkdir(parents=True, exist_ok=True)
    with open(profile_path, "w", encoding="utf-8") as f:
        yaml.dump(_project_to_profile(project), f, allow_unicode=True, sort_keys=False)
    return profile_path


def load_project_from_excel(
    excel_path: str,
    *,
    base_project: ProjectConfig | None = None,
    session_path: str = "config/session.yaml",
) -> ProjectConfig:
    wb = load_workbook(excel_path, data_only=True)
    project = base_project or load_project(session_path)
    pages = _read_pages(wb)
    import_fields = _read_fields(wb, IMPORT_SHEET, "import")
    export_fields = _read_fields(wb, EXPORT_SHEET, "export")
    return ProjectConfig(
        session=replace(project.session, excel_path=excel_path),
        pages=pages,
        import_fields=import_fields,
        export_fields=export_fields,
    )


def export_config_template(project: ProjectConfig, out_path: str) -> None:
    wb = Workbook()
    ws_pages = wb.active
    ws_pages.title = PAGE_SHEET
    _write_rows(
        ws_pages,
        [
            [
                "order",
                "enabled",
                "name",
                "part",
                "url",
                "submit",
                "confirm_only",
                "skip_precheck",
            ],
            *[
                [
                    p.order,
                    p.enabled,
                    p.name,
                    p.part,
                    p.url,
                    p.submit,
                    p.confirm_only,
                    p.skip_precheck,
                ]
                for p in project.pages
            ],
        ],
    )

    _write_field_sheet(wb.create_sheet(IMPORT_SHEET), project.import_fields)
    _write_field_sheet(wb.create_sheet(EXPORT_SHEET), project.export_fields)
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    wb.save(out_path)


def _project_to_profile(project: ProjectConfig) -> dict[str, Any]:
    return WorkbookProfile.from_project(project).to_dict()


def _project_from_profile(raw: dict[str, Any], base_session: SessionConfig, excel_path: str) -> ProjectConfig:
    return WorkbookProfile.from_dict(raw, base_session, excel_path).to_project(base_session)


def _read_pages(wb) -> list[PageConfig]:
    if PAGE_SHEET not in wb.sheetnames:
        return []
    ws = wb[PAGE_SHEET]
    rows = _sheet_dicts(ws)
    pages: list[PageConfig] = []
    for idx, row in enumerate(rows):
        name = _str(row.get("name") or row.get("页面名称"))
        if not name:
            continue
        pages.append(
            PageConfig(
                name=name,
                part=_str(row.get("part")),
                url=_str(row.get("url")),
                submit=_str(row.get("submit") or row.get("提交按钮")),
                confirm_only=_bool(row.get("confirm_only") or row.get("确认页")),
                enabled=_bool(row.get("enabled") if row.get("enabled") is not None else True),
                order=_int(row.get("order"), idx),
                skip_precheck=_bool(row.get("skip_precheck") or row.get("跳过前序校验")),
            )
        )
    return sorted(pages, key=lambda item: item.order)


def _read_fields(wb, sheet_name: str, direction: str) -> list[FieldMapping]:
    if sheet_name not in wb.sheetnames:
        return []
    rows = _sheet_dicts(wb[sheet_name])
    fields: list[FieldMapping] = []
    for row in rows:
        page_name = _str(row.get("page_name") or row.get("页面名称"))
        web = _str(row.get("web") or row.get("网页选择器"))
        excel_sheet = _str(row.get("excel_sheet") or row.get("sheet") or row.get("Excel sheet"))
        excel_cell = _str(row.get("excel_cell") or row.get("cell") or row.get("Excel cell"))
        if not page_name and not web and not excel_cell:
            continue
        fields.append(
            FieldMapping(
                direction=direction,  # type: ignore[arg-type]
                page_name=page_name,
                web=web,
                excel_sheet=excel_sheet,
                excel_cell=excel_cell,
                cast=_none_if_blank(row.get("cast") or row.get("类型")),
                field_type=_str(row.get("field_type") or row.get("type") or "input"),
                default=_none_if_blank(row.get("default") or row.get("默认值")),
                required=_bool(row.get("required") or row.get("必填")),
                enabled=_bool(row.get("enabled") if row.get("enabled") is not None else True),
            )
        )
    return fields


def _write_field_sheet(ws, fields: list[FieldMapping]) -> None:
    _write_rows(
        ws,
        [
            [
                "enabled",
                "page_name",
                "web",
                "field_type",
                "excel_sheet",
                "excel_cell",
                "cast",
                "default",
                "required",
            ],
            *[
                [
                    f.enabled,
                    f.page_name,
                    f.web,
                    f.field_type,
                    f.excel_sheet,
                    f.excel_cell,
                    f.cast or "",
                    f.default or "",
                    f.required,
                ]
                for f in fields
            ],
        ],
    )


def _write_rows(ws, rows: list[list[Any]]) -> None:
    for row in rows:
        ws.append(row)
    for col in ws.columns:
        max_len = max(len(str(cell.value or "")) for cell in col)
        ws.column_dimensions[col[0].column_letter].width = min(max(max_len + 2, 12), 48)


def _sheet_dicts(ws) -> list[dict[str, Any]]:
    headers = [_str(cell.value) for cell in next(ws.iter_rows(min_row=1, max_row=1))]
    result: list[dict[str, Any]] = []
    for row in ws.iter_rows(min_row=2, values_only=True):
        result.append({headers[i]: row[i] for i in range(min(len(headers), len(row))) if headers[i]})
    return result


def _str(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _none_if_blank(value: Any) -> str | None:
    text = _str(value)
    return text or None


def _bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    text = _str(value).lower()
    if text in ("", "0", "false", "no", "n", "否", "不"):
        return False
    return True


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default
