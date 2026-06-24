from __future__ import annotations

import hashlib
import re
from dataclasses import replace
from datetime import datetime, timezone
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
from .config_model import (
    FieldMapping,
    PageConfig,
    ProfileStatus,
    ProjectConfig,
    WorkbookFingerprint,
    WorkbookProfile,
    project_from_legacy,
)

PAGE_SHEET = "页面配置"
IMPORT_SHEET = "录入配置"
EXPORT_SHEET = "导出配置"


def load_project(session_path: str = "config/session.yaml") -> ProjectConfig:
    session = load_session(session_path)
    if session.excel_path:
        profile = load_workbook_profile(profile_path_for_excel(session.excel_path), session, session.excel_path)
        if profile:
            return profile.to_project(session)
    import_pages = load_import_config(session.import_config_path, input_sheet=session.input_sheet)
    export_pages = load_export_config(session.export_config_path, output_sheet=session.output_sheet)
    return project_from_legacy(session, import_pages, export_pages)


def save_project(project: ProjectConfig) -> None:
    save_session(project.session)
    export_legacy_project_configs(project)
    if project.session.excel_path:
        save_workbook_profile(workbook_profile_from_project(project), profile_path_for_excel(project.session.excel_path))


def profile_path_for_excel(excel_path: str, profiles_dir: str = "config/excel_profiles") -> Path:
    path = Path(excel_path)
    stem = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff._-]+", "_", path.stem).strip("._") or "excel"
    digest = hashlib.sha1(str(path.resolve()).lower().encode("utf-8")).hexdigest()[:10]
    return Path(profiles_dir) / f"{stem}-{digest}.yaml"


def load_project_for_excel(excel_path: str, base_project: ProjectConfig | None = None) -> ProjectConfig:
    base = base_project or load_project()
    profile = load_workbook_profile_for_excel(excel_path, base_project=base)
    return profile.to_project(base.session)


def load_workbook_profile_for_excel(
    excel_path: str,
    base_project: ProjectConfig | None = None,
    profiles_dir: str = "config/excel_profiles",
) -> WorkbookProfile:
    base = base_project or load_project()
    profile_path = profile_path_for_excel(excel_path, profiles_dir=profiles_dir)
    profile = load_workbook_profile(profile_path, base.session, excel_path)
    if profile:
        return profile

    project = _new_project_from_excel_or_empty(excel_path, base)
    profile = workbook_profile_from_project(project)
    save_workbook_profile(profile, profile_path)
    return profile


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
    saved_path = save_workbook_profile(workbook_profile_from_project(project), profile_path)
    export_legacy_project_configs(project)
    return saved_path


def export_legacy_project_configs(project: ProjectConfig) -> None:
    """Write import/export YAML files for CLI and runner compatibility."""
    save_import_config(project.session.import_config_path, project.to_import_pages())
    save_export_config(project.session.export_config_path, project.to_export_pages())


def load_workbook_profile(
    profile_path: str | Path,
    base_session: SessionConfig,
    excel_path: str = "",
) -> WorkbookProfile | None:
    """Load a workbook profile YAML file, returning None when it does not exist."""
    path = Path(profile_path)
    if not path.exists():
        return None

    with open(path, "r", encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    return WorkbookProfile.from_dict(raw, base_session, excel_path)


def save_workbook_profile(profile: WorkbookProfile, profile_path: str | Path) -> Path:
    """Save a workbook profile YAML file and return the resolved output path."""
    path = Path(profile_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        yaml.dump(profile.to_dict(), f, allow_unicode=True, sort_keys=False)
    return path


def workbook_profile_from_project(project: ProjectConfig) -> WorkbookProfile:
    profile = WorkbookProfile.from_project(project)
    profile.workbook = fingerprint_workbook(project.session.excel_path)
    profile.status = profile_status_from_project(project)
    return profile


def profile_status_from_project(project: ProjectConfig) -> ProfileStatus:
    errors = project.validate()
    return ProfileStatus(
        state="invalid" if errors else "ready",
        validation_errors=errors,
        updated_at=datetime.now(timezone.utc).isoformat(),
    )


def fingerprint_workbook(excel_path: str) -> WorkbookFingerprint | None:
    path = Path(excel_path)
    if not path.is_file():
        return None

    stat = path.stat()
    digest = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return WorkbookFingerprint(
        path=str(path),
        name=path.name,
        size_bytes=stat.st_size,
        modified_ns=stat.st_mtime_ns,
        sha1=digest.hexdigest(),
    )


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
                "page_key",
                "part",
                "url",
                "submit",
                "submit_mode",
                "submit_selector",
                "wait_mode",
                "wait_selector",
                "success_mode",
                "success_selector",
                "confirm_only",
                "skip_precheck",
            ],
            *[
                [
                    p.order,
                    p.enabled,
                    p.name,
                    p.page_key,
                    p.part,
                    p.url,
                    p.submit,
                    p.submit_mode,
                    p.submit_selector,
                    p.wait_mode,
                    p.wait_selector,
                    p.success_mode,
                    p.success_selector,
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
        url = _str(row.get("url"))
        default_wait_mode = "networkidle" if url else "bizwar_notice"
        default_success_mode = "none" if url else "bizwar_part"
        pages.append(
            PageConfig(
                name=name,
                page_key=_str(row.get("page_key") or row.get("页面ID") or row.get("页面标识")),
                part=_str(row.get("part")),
                url=url,
                submit=_str(row.get("submit") or row.get("提交按钮")),
                submit_mode=_str(row.get("submit_mode") or row.get("提交模式") or "text"),
                submit_selector=_str(row.get("submit_selector") or row.get("提交选择器")),
                wait_mode=_str(row.get("wait_mode") or row.get("等待模式") or default_wait_mode),
                wait_selector=_str(row.get("wait_selector") or row.get("等待选择器")),
                success_mode=_str(row.get("success_mode") or row.get("成功校验模式") or default_success_mode),
                success_selector=_str(row.get("success_selector") or row.get("成功校验选择器")),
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
