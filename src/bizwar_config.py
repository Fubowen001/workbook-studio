from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import yaml

from .bizwar_excel import CellRef


@dataclass(frozen=True)
class SessionConfig:
    base_url: str
    gameid: str
    teamid: str
    periodid: str
    input_sheet: str
    output_sheet: str
    excel_path: str
    out_excel_path: str
    browser_channel: str | None
    headless: bool
    storage_state: str
    import_state: str
    export_state: str
    artifacts: str
    chrome_profile: str
    import_config_path: str
    export_config_path: str
    session_config_path: str
    operation_interval_sec: float = 0.1
    use_daily_chrome: bool = False
    variables: dict[str, str] = field(default_factory=dict)
    entry_url: str = ""
    variable_presets: dict[str, dict[str, str]] = field(default_factory=dict)
    page_scoped_variables: tuple[str, ...] = ()


@dataclass(frozen=True)
class ImportField:
    web: str
    excel: CellRef
    cast: str | None = None
    field_type: str = "input"
    default: str | None = None
    required: bool = False
    enabled: bool = True
    transform: str = ""


@dataclass(frozen=True)
class ImportPage:
    name: str
    part: str
    submit: str
    fields: list[ImportField]
    confirm_only: bool = False
    url: str = ""
    url_template: str = ""
    enabled: bool = True
    order: int = 0
    skip_precheck: bool = False
    page_key: str = ""
    submit_mode: str = "text"
    submit_selector: str = ""
    wait_mode: str = "bizwar_notice"
    wait_selector: str = ""
    success_mode: str = "bizwar_part"
    success_selector: str = ""
    flow: tuple[Any, ...] = ()
    url_variables: dict[str, str] = field(default_factory=dict)
    use_custom_variables: bool = False


@dataclass(frozen=True)
class ExportField:
    web: str
    excel: CellRef
    cast: str | None = None
    field_type: str = "input"
    default: str | None = None
    required: bool = False
    enabled: bool = True


@dataclass(frozen=True)
class ExportPage:
    name: str
    part: str
    fields: list[ExportField]
    url: str = ""
    url_template: str = ""
    enabled: bool = True
    order: int = 0
    page_key: str = ""
    wait_mode: str = "networkidle"
    wait_selector: str = ""
    url_variables: dict[str, str] = field(default_factory=dict)
    use_custom_variables: bool = False


def _load_yaml(path: str) -> dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def load_session(path: str = "config/session.yaml") -> SessionConfig:
    raw = _load_yaml(path)
    site = raw.get("site") or {}
    game = raw.get("game") or {}
    excel = raw.get("excel") or {}
    browser = raw.get("browser") or {}
    paths = raw.get("paths") or {}
    automation = raw.get("automation") or {}
    variables = raw.get("variables") or {}
    variable_presets_raw = raw.get("variable_presets") or {}
    page_scoped_raw = raw.get("page_scoped_variables") or []
    page_scoped_variables = tuple(
        str(item).strip()
        for item in page_scoped_raw
        if str(item).strip()
    )
    variable_presets: dict[str, dict[str, str]] = {}
    if isinstance(variable_presets_raw, dict):
        for preset_name, preset_values in variable_presets_raw.items():
            if isinstance(preset_values, dict):
                variable_presets[str(preset_name)] = {
                    str(k): str(v) for k, v in preset_values.items()
                }

    channel = str(browser.get("channel") or "").strip() or None

    return SessionConfig(
        base_url=str(site.get("base_url") or "https://www.bizwar.cn").rstrip("/"),
        gameid=str(game.get("gameid") or ""),
        teamid=str(game.get("teamid") or ""),
        periodid=str(game.get("periodid") or ""),
        input_sheet=str(excel.get("input_sheet") or "录入"),
        output_sheet=str(excel.get("output_sheet") or "回填"),
        excel_path=str(excel.get("path") or ""),
        out_excel_path=str(excel.get("out_path") or ""),
        browser_channel=channel,
        headless=bool(browser.get("headless", False)),
        use_daily_chrome=bool(browser.get("use_daily_chrome", False)),
        storage_state=str(paths.get("storage_state") or "state/auth.json"),
        import_state=str(paths.get("import_state") or "state/import_state.json"),
        export_state=str(paths.get("export_state") or "state/export_state.json"),
        artifacts=str(paths.get("artifacts") or "artifacts"),
        chrome_profile=str(paths.get("chrome_profile") or "state/browser_profile"),
        import_config_path=str(paths.get("import_config") or "config/import.yaml"),
        export_config_path=str(paths.get("export_config") or "config/export.yaml"),
        session_config_path=path,
        operation_interval_sec=float(automation.get("operation_interval_sec", 0.1)),
        variables={str(k): str(v) for k, v in variables.items()},
        entry_url=str(site.get("entry_url") or raw.get("entry_url") or ""),
        variable_presets=variable_presets,
        page_scoped_variables=page_scoped_variables,
    )


def load_import_config(
    path: str = "config/import.yaml",
    *,
    input_sheet: str = "录入",
) -> list[ImportPage]:
    raw = _load_yaml(path)
    pages: list[ImportPage] = []

    for p in raw.get("pages") or []:
        fields: list[ImportField] = []
        for f in p.get("fields") or []:
            sheet = str(f.get("sheet") or f.get("excel_sheet") or input_sheet)
            fields.append(
                ImportField(
                    web=str(f["web"]),
                    excel=CellRef(sheet=sheet, cell=str(f["excel"])),
                    cast=(str(f["cast"]) if f.get("cast") is not None else None),
                    field_type=str(f.get("type") or f.get("field_type") or "input"),
                    default=(str(f["default"]) if f.get("default") is not None else None),
                    required=bool(f.get("required", False)),
                    enabled=bool(f.get("enabled", True)),
                )
            )
        pages.append(
            ImportPage(
                name=str(p["name"]),
                part=str(p.get("part") or ""),
                submit=str(p.get("submit") or ""),
                fields=fields,
                confirm_only=bool(p.get("confirm_only", False)),
                url=str(p.get("url") or ""),
                url_template=str(p.get("url_template") or ""),
                enabled=bool(p.get("enabled", True)),
                order=int(p.get("order", len(pages))),
                skip_precheck=bool(p.get("skip_precheck", False)),
                page_key=str(p.get("page_key") or ""),
                submit_mode=str(p.get("submit_mode") or "text"),
                submit_selector=str(p.get("submit_selector") or ""),
                wait_mode=str(p.get("wait_mode") or "bizwar_notice"),
                wait_selector=str(p.get("wait_selector") or ""),
                success_mode=str(p.get("success_mode") or "bizwar_part"),
                success_selector=str(p.get("success_selector") or ""),
            )
        )
    return sorted(pages, key=lambda page: page.order)


def load_export_config(
    path: str = "config/export.yaml",
    *,
    output_sheet: str = "回填",
) -> list[ExportPage]:
    raw = _load_yaml(path)
    pages: list[ExportPage] = []

    for p in raw.get("pages") or []:
        fields: list[ExportField] = []
        for f in p.get("fields") or []:
            sheet = str(f.get("sheet") or f.get("excel_sheet") or output_sheet)
            fields.append(
                ExportField(
                    web=str(f["web"]),
                    excel=CellRef(sheet=sheet, cell=str(f["excel"])),
                    cast=(str(f["cast"]) if f.get("cast") is not None else None),
                    field_type=str(f.get("type") or "input"),
                    default=(str(f["default"]) if f.get("default") is not None else None),
                    required=bool(f.get("required", False)),
                    enabled=bool(f.get("enabled", True)),
                )
            )
        pages.append(
            ExportPage(
                name=str(p["name"]),
                part=str(p.get("part") or ""),
                fields=fields,
                url=str(p.get("url") or ""),
                url_template=str(p.get("url_template") or ""),
                enabled=bool(p.get("enabled", True)),
                order=int(p.get("order", len(pages))),
                page_key=str(p.get("page_key") or ""),
                wait_mode=str(p.get("wait_mode") or "networkidle"),
                wait_selector=str(p.get("wait_selector") or ""),
            )
        )
    return sorted(pages, key=lambda page: page.order)


def save_session(session: SessionConfig) -> None:
    raw = {
        "site": {
            "base_url": session.base_url,
            **({"entry_url": session.entry_url} if session.entry_url else {}),
        },
        "game": {
            "gameid": session.gameid,
            "teamid": session.teamid,
            "periodid": session.periodid,
        },
        "excel": {
            "input_sheet": session.input_sheet,
            "output_sheet": session.output_sheet,
            "path": session.excel_path,
            "out_path": session.out_excel_path,
        },
        "browser": {
            "channel": session.browser_channel or "",
            "headless": session.headless,
            "use_daily_chrome": session.use_daily_chrome,
        },
        "automation": {
            "operation_interval_sec": session.operation_interval_sec,
        },
        "paths": {
            "storage_state": session.storage_state,
            "import_state": session.import_state,
            "export_state": session.export_state,
            "artifacts": session.artifacts,
            "chrome_profile": session.chrome_profile,
            "import_config": session.import_config_path,
            "export_config": session.export_config_path,
        },
        "variables": dict(session.variables),
        **({"page_scoped_variables": list(session.page_scoped_variables)} if session.page_scoped_variables else {}),
        **({"variable_presets": dict(session.variable_presets)} if session.variable_presets else {}),
    }
    _save_yaml(session.session_config_path, raw)


def save_import_config(path: str, pages: list[ImportPage]) -> None:
    data = {
        "pages": [
            {
                "name": p.name,
                "part": p.part,
                "submit": p.submit,
                "url": p.url,
                "url_template": p.url_template,
                "enabled": p.enabled,
                "order": p.order,
                "skip_precheck": p.skip_precheck,
                "page_key": p.page_key,
                "submit_mode": p.submit_mode,
                "submit_selector": p.submit_selector,
                "wait_mode": p.wait_mode,
                "wait_selector": p.wait_selector,
                "success_mode": p.success_mode,
                "success_selector": p.success_selector,
                **({"confirm_only": True} if p.confirm_only else {}),
                "fields": [
                    {
                        "web": f.web,
                        "sheet": f.excel.sheet,
                        "excel": f.excel.cell,
                        **({"cast": f.cast} if f.cast else {}),
                        **({"type": f.field_type} if f.field_type != "input" else {}),
                        **({"default": f.default} if f.default is not None else {}),
                        **({"required": True} if f.required else {}),
                        **({"enabled": False} if not f.enabled else {}),
                    }
                    for f in p.fields
                ],
                **(
                    {
                        "flow": [
                            {
                                "step_type": step.step_type,
                                "order": step.order,
                                "enabled": step.enabled,
                                "label": step.label,
                                **(
                                    {
                                        "web": step.web,
                                        "sheet": step.excel_sheet,
                                        "excel": step.excel_cell,
                                    }
                                    if step.step_type == "fill"
                                    else {"selector": step.selector}
                                    if step.step_type == "click"
                                    else {
                                        "table_selector": step.table_selector,
                                        "sheet": step.excel_sheet,
                                        "start_cell": step.start_cell,
                                    }
                                ),
                            }
                            for step in p.flow
                        ]
                    }
                    if getattr(p, "flow", ())
                    else {}
                ),
            }
            for p in pages
        ]
    }
    _save_yaml(path, data)


def save_export_config(path: str, pages: list[ExportPage]) -> None:
    data = {
        "pages": [
            {
                "name": p.name,
                "part": p.part,
                "url": p.url,
                "url_template": p.url_template,
                "enabled": p.enabled,
                "order": p.order,
                "page_key": p.page_key,
                "wait_mode": p.wait_mode,
                "wait_selector": p.wait_selector,
                "fields": [
                    {
                        "web": f.web,
                        "sheet": f.excel.sheet,
                        "excel": f.excel.cell,
                        **({"cast": f.cast} if f.cast else {}),
                        **({"type": f.field_type} if f.field_type != "input" else {}),
                        **({"default": f.default} if f.default is not None else {}),
                        **({"required": True} if f.required else {}),
                        **({"enabled": False} if not f.enabled else {}),
                    }
                    for f in p.fields
                ],
            }
            for p in pages
        ]
    }
    _save_yaml(path, data)


def _save_yaml(path: str, data: dict[str, Any]) -> None:
    import os

    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        yaml.dump(data, f, allow_unicode=True, sort_keys=False, default_flow_style=False)
