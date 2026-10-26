from __future__ import annotations

import uuid
from dataclasses import dataclass, field, replace
from typing import Any, Literal

from .bizwar_config import ExportField, ExportPage, ImportField, ImportPage, SessionConfig
from .bizwar_excel import CellRef
from .import_flow import (
    ImportFlowStep,
    ensure_project_export_flow,
    ensure_project_import_flow,
    flow_steps_for_page,
    import_flow_step_from_dict,
    import_flow_step_to_dict,
    strip_legacy_field_metadata,
)

Direction = Literal["import", "export"]
RuleType = Literal["visibility"]
RuleEffect = Literal["execute", "skip"]
RuleCombine = Literal["and", "or"]


@dataclass
class WorkbookFingerprint:
    path: str = ""
    name: str = ""
    size_bytes: int = 0
    modified_ns: int = 0
    sha1: str = ""

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "WorkbookFingerprint":
        return cls(
            path=str(raw.get("path") or ""),
            name=str(raw.get("name") or ""),
            size_bytes=int(raw.get("size_bytes") or 0),
            modified_ns=int(raw.get("modified_ns") or 0),
            sha1=str(raw.get("sha1") or ""),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "name": self.name,
            "size_bytes": self.size_bytes,
            "modified_ns": self.modified_ns,
            "sha1": self.sha1,
        }


@dataclass
class ProfileStatus:
    state: str = "draft"
    validation_errors: list[str] = field(default_factory=list)
    updated_at: str = ""

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "ProfileStatus":
        return cls(
            state=str(raw.get("state") or "draft"),
            validation_errors=[str(item) for item in raw.get("validation_errors") or []],
            updated_at=str(raw.get("updated_at") or ""),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "validation_errors": list(self.validation_errors),
            "updated_at": self.updated_at,
        }


@dataclass
class WorkbookProfileSession:
    base_url: str = "https://www.bizwar.cn"
    gameid: str = ""
    teamid: str = ""
    periodid: str = ""
    input_sheet: str = "录入"
    output_sheet: str = "回填"
    out_excel_path: str = ""
    browser_channel: str = "chrome"
    variables: dict[str, str] = field(default_factory=dict)
    entry_url: str = ""
    variable_presets: dict[str, dict[str, str]] = field(default_factory=dict)
    page_scoped_variables: tuple[str, ...] = ()

    @classmethod
    def from_session(cls, session: SessionConfig) -> "WorkbookProfileSession":
        return cls(
            base_url=session.base_url,
            gameid=session.gameid,
            teamid=session.teamid,
            periodid=session.periodid,
            input_sheet=session.input_sheet,
            output_sheet=session.output_sheet,
            out_excel_path=session.out_excel_path,
            browser_channel=session.browser_channel or "chrome",
            variables=dict(session.variables),
            entry_url=session.entry_url,
            variable_presets={name: dict(values) for name, values in session.variable_presets.items()},
            page_scoped_variables=tuple(session.page_scoped_variables),
        )

    @classmethod
    def from_dict(cls, raw: dict[str, Any], base_session: SessionConfig) -> "WorkbookProfileSession":
        variables = dict(base_session.variables)
        variables.update(_str_dict(raw.get("variables") or {}))
        presets_raw = raw.get("variable_presets") or base_session.variable_presets or {}
        variable_presets: dict[str, dict[str, str]] = {}
        if isinstance(presets_raw, dict):
            for preset_name, preset_values in presets_raw.items():
                if isinstance(preset_values, dict):
                    variable_presets[str(preset_name)] = _str_dict(preset_values)
        page_scoped_raw = raw.get("page_scoped_variables") or base_session.page_scoped_variables or ()
        page_scoped_variables = tuple(
            str(item).strip()
            for item in page_scoped_raw
            if str(item).strip()
        )
        return cls(
            base_url=str(raw.get("base_url") or base_session.base_url),
            gameid=str(raw.get("gameid") or base_session.gameid),
            teamid=str(raw.get("teamid") or base_session.teamid),
            periodid=str(raw.get("periodid") or base_session.periodid),
            input_sheet=str(raw.get("input_sheet") or base_session.input_sheet),
            output_sheet=str(raw.get("output_sheet") or base_session.output_sheet),
            out_excel_path=str(raw.get("out_excel_path") or ""),
            browser_channel=str(raw.get("browser_channel") or base_session.browser_channel or "chrome"),
            variables=variables,
            entry_url=str(raw.get("entry_url") or base_session.entry_url or ""),
            variable_presets=variable_presets,
            page_scoped_variables=page_scoped_variables,
        )

    def to_session(self, base_session: SessionConfig, excel_path: str) -> SessionConfig:
        return replace(
            base_session,
            base_url=self.base_url,
            gameid=self.gameid,
            teamid=self.teamid,
            periodid=self.periodid,
            input_sheet=self.input_sheet,
            output_sheet=self.output_sheet,
            excel_path=excel_path,
            out_excel_path=self.out_excel_path,
            browser_channel=self.browser_channel,
            variables=dict(self.variables),
            entry_url=self.entry_url,
            variable_presets={name: dict(values) for name, values in self.variable_presets.items()},
            page_scoped_variables=tuple(self.page_scoped_variables),
        )

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "base_url": self.base_url,
            "gameid": self.gameid,
            "teamid": self.teamid,
            "periodid": self.periodid,
            "input_sheet": self.input_sheet,
            "output_sheet": self.output_sheet,
            "out_excel_path": self.out_excel_path,
            "browser_channel": self.browser_channel,
            "variables": dict(self.variables),
        }
        if self.entry_url:
            payload["entry_url"] = self.entry_url
        if self.variable_presets:
            payload["variable_presets"] = {
                name: dict(values) for name, values in self.variable_presets.items()
            }
        if self.page_scoped_variables:
            payload["page_scoped_variables"] = list(self.page_scoped_variables)
        return payload


@dataclass
class BindingConfig:
    direction: Direction
    page_name: str
    web: str
    excel_sheet: str
    excel_cell: str
    cast: str | None = "float"
    field_type: str = "input"
    default: str | None = None
    required: bool = False
    enabled: bool = True
    html_template_id: str = ""
    label: str = ""
    transform: str = ""
    id: str = ""
    confirm_selector: str = ""  # legacy: read on load, stripped on save
    step_order: int = 0  # legacy: read on load, stripped on save

    @staticmethod
    def new_id() -> str:
        return uuid.uuid4().hex[:12]


@dataclass
class FieldMapping(BindingConfig):
    """Legacy name used by the current GUI and runner adapters."""


@dataclass
class RuleConfig:
    id: str
    type: RuleType = "visibility"
    name: str = ""
    enabled: bool = True
    expression: str = ""
    target_binding_ids: list[str] = field(default_factory=list)
    effect: RuleEffect = "execute"

    @staticmethod
    def new_id() -> str:
        return uuid.uuid4().hex[:12]

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "RuleConfig":
        raw_type = str(raw.get("type") or "visibility")
        if raw_type not in ("visibility",):
            raw_type = "visibility"
        raw_effect = str(raw.get("effect") or "execute")
        if raw_effect not in ("execute", "skip"):
            raw_effect = "execute"
        targets = raw.get("target_binding_ids") or raw.get("targets") or []
        if isinstance(targets, str):
            targets = [targets] if targets else []
        return cls(
            id=str(raw.get("id") or cls.new_id()),
            type=raw_type,  # type: ignore[arg-type]
            name=str(raw.get("name") or raw.get("label") or ""),
            enabled=bool(raw.get("enabled", True)),
            expression=str(raw.get("expression") or ""),
            target_binding_ids=[str(item) for item in targets if str(item).strip()],
            effect=raw_effect,  # type: ignore[arg-type]
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "type": self.type,
            "name": self.name,
            "enabled": self.enabled,
            "expression": self.expression,
            "target_binding_ids": list(self.target_binding_ids),
            "effect": self.effect,
        }


@dataclass
class TableExportConfig:
    direction: Direction = "export"
    page_name: str = ""
    table_selector: str = ""
    anchor_row: int = 1
    anchor_col: int = 1
    excel_sheet: str = ""
    start_cell: str = "A1"
    enabled: bool = True
    row_count: int = 0
    column_count: int = 0
    table_index: int = 0
    tab_panel_id: str = ""
    html_template_id: str = ""
    label: str = ""

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "TableExportConfig":
        anchor_row = int(raw.get("anchor_row") or raw.get("region_row_start") or 1)
        anchor_col = int(raw.get("anchor_col") or raw.get("region_col_start") or 1)
        return cls(
            direction=str(raw.get("direction") or "export"),
            enabled=bool(raw.get("enabled", True)),
            page_name=str(raw.get("page_name") or ""),
            table_selector=str(raw.get("table_selector") or raw.get("selector") or ""),
            anchor_row=max(anchor_row, 1),
            anchor_col=max(anchor_col, 1),
            excel_sheet=str(raw.get("excel_sheet") or raw.get("sheet") or ""),
            start_cell=str(raw.get("start_cell") or "A1"),
            row_count=int(raw.get("row_count") or 0),
            column_count=int(raw.get("column_count") or 0),
            table_index=int(raw.get("table_index") or 0),
            tab_panel_id=str(raw.get("tab_panel_id") or ""),
            html_template_id=str(raw.get("html_template_id") or ""),
            label=str(raw.get("label") or raw.get("名称") or raw.get("配置名称") or ""),
        ).normalized()

    def to_dict(self) -> dict[str, Any]:
        return {
            "direction": self.direction,
            "enabled": self.enabled,
            "page_name": self.page_name,
            "table_selector": self.table_selector,
            "selector": self.table_selector,
            "anchor_row": self.anchor_row,
            "anchor_col": self.anchor_col,
            "excel_sheet": self.excel_sheet,
            "start_cell": self.start_cell,
            "row_count": self.row_count,
            "column_count": self.column_count,
            "table_index": self.table_index,
            "tab_panel_id": self.tab_panel_id,
            "html_template_id": self.html_template_id,
            "label": self.label,
        }

    def normalized(self) -> "TableExportConfig":
        from .bizwar_web import _normalize_table_target

        selector, index, tab_id = _normalize_table_target(
            self.table_selector,
            self.table_index,
            self.tab_panel_id,
        )
        if (
            selector == self.table_selector
            and index == self.table_index
            and tab_id == self.tab_panel_id
        ):
            return self
        return replace(
            self,
            table_selector=selector,
            table_index=index,
            tab_panel_id=tab_id,
        )


@dataclass
class PageConfig:
    name: str
    part: str = ""
    url: str = ""
    url_template: str = ""
    url_variables: dict[str, str] = field(default_factory=dict)
    use_custom_variables: bool = False
    submit: str = ""
    confirm_only: bool = False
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

    def state_key(self) -> str:
        return self.page_key or self.part or self.name

    def uses_bizwar_route(self) -> bool:
        return bool(self.part and not self.url and not self.url_template)


@dataclass
class ProfilePageConfig(PageConfig):
    """WorkbookProfile-owned page config; adapted to PageConfig for legacy callers."""


@dataclass
class ProjectConfig:
    session: SessionConfig
    pages: list[PageConfig] = field(default_factory=list)
    import_fields: list[FieldMapping] = field(default_factory=list)
    export_fields: list[FieldMapping] = field(default_factory=list)
    table_exports: list[TableExportConfig] = field(default_factory=list)
    import_flow: list[ImportFlowStep] = field(default_factory=list)
    export_flow: list[ImportFlowStep] = field(default_factory=list)
    rules: list[RuleConfig] = field(default_factory=list)
    binding_rule_combine: dict[str, str] = field(default_factory=dict)

    def normalized(self) -> ProjectConfig:
        from .url_params import derive_page_submit_from_flow, migrate_project_pages, sync_session_game_aliases

        session = sync_session_game_aliases(self.session)
        session_values = self._session_url_values(session)
        pages = migrate_project_pages(list(self.pages), session_values)
        pages = [
            derive_page_submit_from_flow(page, flow_steps_for_page(self.import_flow, page.name))
            for page in pages
        ]
        flow = ensure_project_import_flow(self.import_flow, self.import_fields, self.table_exports)
        export_flow = ensure_project_export_flow(
            self.export_flow, self.export_fields, self.table_exports
        )
        fields = strip_legacy_field_metadata(self.import_fields)
        import_fields = ensure_binding_ids(fields)
        export_fields = ensure_binding_ids(self.export_fields)
        rules = list(self.rules)
        changed = (
            session is not self.session
            or pages != self.pages
            or flow is not self.import_flow
            or export_flow is not self.export_flow
            or fields is not self.import_fields
            or import_fields is not self.import_fields
            or export_fields is not self.export_fields
        )
        if not changed:
            return ensure_pages_from_references(self)
        return ensure_pages_from_references(
            replace(
            self,
            session=session,
            pages=pages,
            import_flow=flow,
            export_flow=export_flow,
            import_fields=import_fields,
            export_fields=export_fields,
            rules=rules,
        )
        )

    def _session_url_values(self, session: SessionConfig | None = None) -> dict[str, str]:
        from .url_params import merge_session_url_values

        current = session or self.session
        return merge_session_url_values(
            base_url=current.base_url,
            gameid=current.gameid,
            teamid=current.teamid,
            periodid=current.periodid,
            input_sheet=current.input_sheet,
            output_sheet=current.output_sheet,
            excel_path=current.excel_path,
            out_excel_path=current.out_excel_path,
            variables=current.variables,
        )

    def pages_for_management(self) -> list[PageConfig]:
        active_names = set()
        active_names.update(self.import_page_names())
        active_names.update(self.export_page_names())
        return [page for page in self.pages if page.name in active_names]

    def validate(self) -> list[str]:
        errors: list[str] = []
        if not self.session.excel_path:
            errors.append("缺少 Excel 路径")

        page_names = {p.name for p in self.pages}
        import_page_names = {field.page_name for field in self.import_fields if field.enabled}
        needs_bizwar_ids = any(p.enabled and p.uses_bizwar_route() for p in self.pages)
        if needs_bizwar_ids:
            values = self._session_url_values()
            if not values.get("gameid"):
                errors.append("缺少 URL 参数 gameid")
            if not values.get("teamid"):
                errors.append("缺少 URL 参数 teamid")
            if not values.get("periodid"):
                errors.append("缺少 URL 参数 periodid")
        from .url_params import validate_project_url_templates

        active_names = self.import_page_names() | self.export_page_names()
        errors.extend(
            validate_project_url_templates(
                self.pages,
                self._session_url_values(),
                active_page_names=active_names,
            )
        )
        for p in self.pages:
            if not p.name:
                errors.append("存在未命名页面")
            if not p.part and not p.url and not p.url_template:
                errors.append(f"页面 {p.name} 缺少 part、完整 URL 或 URL 模板")
            if p.enabled and p.submit_mode not in ("text", "selector", "none"):
                errors.append(f"页面 {p.name} 的提交模式无效：{p.submit_mode}")
            if p.enabled and p.wait_mode not in ("none", "networkidle", "selector", "bizwar_notice"):
                errors.append(f"页面 {p.name} 的等待模式无效：{p.wait_mode}")
            if p.enabled and p.success_mode not in ("none", "selector", "text", "bizwar_part"):
                errors.append(f"页面 {p.name} 的成功校验模式无效：{p.success_mode}")
            needs_submit = p.name in import_page_names and not p.confirm_only
            if p.enabled and needs_submit and p.submit_mode == "selector" and not p.submit_selector:
                errors.append(f"页面 {p.name} 使用 selector 提交但缺少 submit_selector")
            if p.enabled and needs_submit and p.submit_mode == "text" and not p.submit:
                errors.append(f"页面 {p.name} 使用 text 提交但缺少提交按钮文字")
            if p.enabled and p.wait_mode == "selector" and not p.wait_selector:
                errors.append(f"页面 {p.name} 使用 selector 等待但缺少 wait_selector")
            if p.enabled and p.success_mode in ("selector", "text") and not p.success_selector:
                errors.append(f"页面 {p.name} 使用成功校验但缺少 success_selector")
        for field in [*self.import_fields, *self.export_fields]:
            if field.page_name not in page_names:
                errors.append(f"{field.direction} 字段引用了不存在的页面：{field.page_name}")
            if not field.web:
                errors.append(f"{field.page_name} 存在空网页选择器")
            if not field.excel_sheet or not field.excel_cell:
                errors.append(f"{field.page_name} 的 {field.web} 缺少 Excel sheet/cell")
        for table in self.table_exports:
            if table.page_name not in page_names:
                errors.append(f"表格配置引用了不存在的页面：{table.page_name}")
            if table.direction not in ("import", "export"):
                errors.append(f"{table.page_name} 的表格方向无效：{table.direction}")
            if not table.table_selector:
                errors.append(f"{table.page_name} 存在空表格选择器")
            if not table.excel_sheet or not table.start_cell:
                errors.append(f"{table.page_name} 的表格配置缺少 Excel sheet/start_cell")
            if table.anchor_row <= 0 or table.anchor_col <= 0:
                errors.append(f"{table.page_name} 的表格锚点必须从 1 开始")
        errors.extend(validate_rules(self))
        return errors

    def import_page_names(self) -> set[str]:
        names = {field.page_name for field in self.import_fields if field.enabled}
        names.update(
            table.page_name
            for table in self.table_exports
            if table.enabled and table.direction == "import"
        )
        names.update(
            step.page_name
            for step in self.import_flow
            if step.enabled and step.page_name
        )
        return names

    def _page_has_import_bindings(self, page_name: str) -> bool:
        if any(field.enabled and field.page_name == page_name for field in self.import_fields):
            return True
        if any(
            table.enabled and table.page_name == page_name and table.direction == "import"
            for table in self.table_exports
        ):
            return True
        if any(step.enabled and step.page_name == page_name for step in self.import_flow):
            return True
        return False

    def export_page_names(self) -> set[str]:
        names = {field.page_name for field in self.export_fields if field.enabled}
        names.update(
            table.page_name
            for table in self.table_exports
            if table.enabled and table.direction == "export"
        )
        names.update(
            step.page_name
            for step in self.export_flow
            if step.enabled and step.page_name
        )
        return names

    def to_import_pages(self) -> list[ImportPage]:
        project = self.normalized()
        active_pages = project.import_page_names()
        pages: list[ImportPage] = []
        for p in sorted(project.pages, key=lambda item: item.order):
            if not p.enabled or p.name not in active_pages:
                continue
            if not project._page_has_import_bindings(p.name):
                continue
            page_flow = flow_steps_for_page(project.import_flow, p.name)
            page_fields = [
                ImportField(
                    web=step.web,
                    excel=CellRef(step.excel_sheet, step.excel_cell),
                    cast=step.cast,
                    field_type=step.field_type,
                    default=step.default,
                    required=step.required,
                    enabled=step.enabled,
                    transform=step.transform,
                )
                for step in page_flow
                if step.step_type == "fill"
            ]
            pages.append(
                ImportPage(
                    name=p.name,
                    part=p.part,
                    submit=p.submit,
                    fields=page_fields,
                    confirm_only=p.confirm_only,
                    url=p.url,
                    url_template=p.url_template,
                    enabled=p.enabled,
                    order=p.order,
                    skip_precheck=p.skip_precheck,
                    page_key=p.page_key,
                    submit_mode=p.submit_mode,
                    submit_selector=p.submit_selector,
                    wait_mode=p.wait_mode,
                    wait_selector=p.wait_selector,
                    success_mode=p.success_mode,
                    success_selector=p.success_selector,
                    flow=tuple(page_flow),
                    url_variables=dict(p.url_variables),
                    use_custom_variables=p.use_custom_variables,
                )
            )
        return pages

    def to_export_pages(self) -> list[ExportPage]:
        fields_by_page = _group_fields(self.export_fields)
        active_pages = self.export_page_names()
        pages: list[ExportPage] = []
        for p in sorted(self.pages, key=lambda item: item.order):
            if not p.enabled or p.name not in active_pages:
                continue
            page_flow = flow_steps_for_page(self.export_flow, p.name)
            if page_flow:
                page_fields = [
                    ExportField(
                        web=step.web,
                        excel=CellRef(step.excel_sheet, step.excel_cell),
                        cast=step.cast,
                        field_type=step.field_type,
                        default=step.default,
                        required=step.required,
                        enabled=step.enabled,
                    )
                    for step in page_flow
                    if step.step_type == "fill"
                ]
            else:
                page_fields = [
                    ExportField(
                        web=f.web,
                        excel=CellRef(f.excel_sheet, f.excel_cell),
                        cast=f.cast,
                        field_type=f.field_type,
                        default=f.default,
                        required=f.required,
                        enabled=f.enabled,
                    )
                    for f in fields_by_page.get(p.name, [])
                ]
            pages.append(
                ExportPage(
                    name=p.name,
                    part=p.part,
                    fields=page_fields,
                    url=p.url,
                    url_template=p.url_template,
                    enabled=p.enabled,
                    order=p.order,
                    page_key=p.page_key,
                    wait_mode=p.wait_mode,
                    wait_selector=p.wait_selector,
                    url_variables=dict(p.url_variables),
                    use_custom_variables=p.use_custom_variables,
                )
            )
        return pages


@dataclass
class WorkbookProfile:
    version: int = 1
    excel_path: str = ""
    workbook: WorkbookFingerprint | None = None
    status: ProfileStatus = field(default_factory=ProfileStatus)
    session: WorkbookProfileSession = field(default_factory=WorkbookProfileSession)
    pages: list[ProfilePageConfig] = field(default_factory=list)
    bindings: list[BindingConfig] = field(default_factory=list)
    table_exports: list[TableExportConfig] = field(default_factory=list)
    import_flow: list[ImportFlowStep] = field(default_factory=list)
    export_flow: list[ImportFlowStep] = field(default_factory=list)
    rules: list[RuleConfig] = field(default_factory=list)
    binding_rule_combine: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_project(cls, project: ProjectConfig) -> "WorkbookProfile":
        normalized = project.normalized()
        return cls(
            excel_path=normalized.session.excel_path,
            session=WorkbookProfileSession.from_session(normalized.session),
            pages=[profile_page_from_page(page) for page in normalized.pages],
            bindings=[
                *[binding_from_field_mapping(field) for field in normalized.import_fields],
                *[binding_from_field_mapping(field) for field in normalized.export_fields],
            ],
            table_exports=list(normalized.table_exports),
            import_flow=list(normalized.import_flow),
            export_flow=list(normalized.export_flow),
            rules=list(normalized.rules),
            binding_rule_combine=dict(normalized.binding_rule_combine),
        )

    @classmethod
    def from_dict(
        cls,
        raw: dict[str, Any],
        base_session: SessionConfig,
        excel_path: str = "",
    ) -> "WorkbookProfile":
        pages = [
            profile_page_from_dict(p, idx)
            for idx, p in enumerate(raw.get("pages") or [])
        ]
        bindings = [
            binding_from_dict(item)
            for item in raw.get("bindings") or []
        ]
        if not bindings:
            bindings = [
                *[binding_from_dict(f, "import") for f in raw.get("import_fields") or []],
                *[binding_from_dict(f, "export") for f in raw.get("export_fields") or []],
            ]
        bindings = ensure_binding_ids(bindings)
        rules = [RuleConfig.from_dict(item) for item in raw.get("rules") or []]
        combine_raw = raw.get("binding_rule_combine") or {}
        binding_rule_combine = {
            str(key): str(value)
            for key, value in combine_raw.items()
            if str(value) in ("and", "or")
        }
        return cls(
            version=int(raw.get("version") or 1),
            excel_path=str(raw.get("excel_path") or excel_path),
            workbook=WorkbookFingerprint.from_dict(raw["workbook"]) if isinstance(raw.get("workbook"), dict) else None,
            status=ProfileStatus.from_dict(raw["status"]) if isinstance(raw.get("status"), dict) else ProfileStatus(),
            session=WorkbookProfileSession.from_dict(raw.get("session") or {}, base_session),
            pages=sorted(pages, key=lambda item: item.order),
            bindings=bindings,
            table_exports=[
                TableExportConfig.from_dict(item)
                for item in raw.get("table_exports") or []
            ],
            import_flow=[
                import_flow_step_from_dict(item)
                for item in raw.get("import_flow") or []
            ],
            export_flow=[
                import_flow_step_from_dict(item)
                for item in raw.get("export_flow") or []
            ],
            rules=rules,
            binding_rule_combine=binding_rule_combine,
        )

    def to_project(self, base_session: SessionConfig) -> ProjectConfig:
        project = ProjectConfig(
            session=self.session.to_session(base_session, self.excel_path),
            pages=[page_from_profile_page(page) for page in self.pages],
            import_fields=self.import_fields,
            export_fields=self.export_fields,
            table_exports=list(self.table_exports),
            import_flow=list(self.import_flow),
            export_flow=list(self.export_flow),
            rules=list(self.rules),
            binding_rule_combine=dict(self.binding_rule_combine),
        )
        return project.normalized()

    @property
    def import_fields(self) -> list[FieldMapping]:
        return [field_mapping_from_binding(binding) for binding in self.bindings if binding.direction == "import"]

    @property
    def export_fields(self) -> list[FieldMapping]:
        return [field_mapping_from_binding(binding) for binding in self.bindings if binding.direction == "export"]

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "excel_path": self.excel_path,
            **({"workbook": self.workbook.to_dict()} if self.workbook else {}),
            "status": self.status.to_dict(),
            "session": self.session.to_dict(),
            "pages": [profile_page_to_dict(page) for page in self.pages],
            "bindings": [binding_to_dict(binding) for binding in self.bindings],
            "table_exports": [table.to_dict() for table in self.table_exports],
            "import_flow": [import_flow_step_to_dict(step) for step in self.import_flow],
            "export_flow": [import_flow_step_to_dict(step) for step in self.export_flow],
            "rules": [rule.to_dict() for rule in self.rules],
            "binding_rule_combine": dict(self.binding_rule_combine),
            "import_fields": [field_mapping_to_dict(f) for f in self.import_fields],
            "export_fields": [field_mapping_to_dict(f) for f in self.export_fields],
        }


def prune_binding_conflicts(
    import_fields: list[FieldMapping],
    export_fields: list[FieldMapping],
    table_exports: list[TableExportConfig],
) -> tuple[list[FieldMapping], list[FieldMapping], list[TableExportConfig]]:
    """When a cell has a table binding, drop single-field bindings on the same cell."""
    table_cells = {
        (t.excel_sheet, t.start_cell.upper())
        for t in table_exports
        if t.enabled
    }
    if not table_cells:
        return import_fields, export_fields, table_exports
    import_fields = [
        f
        for f in import_fields
        if not (f.enabled and (f.excel_sheet, f.excel_cell.upper()) in table_cells)
    ]
    export_fields = [
        f
        for f in export_fields
        if not (f.enabled and (f.excel_sheet, f.excel_cell.upper()) in table_cells)
    ]
    return import_fields, export_fields, table_exports


def active_page_names(project: ProjectConfig) -> set[str]:
    return project.import_page_names() | project.export_page_names()


def unused_page_names(project: ProjectConfig) -> list[str]:
    active = active_page_names(project)
    return [page.name for page in project.pages if page.name and page.name not in active]


def prune_unused_pages(project: ProjectConfig) -> tuple[ProjectConfig, list[str]]:
    """Drop pages that have no import/export bindings or flow steps."""
    active = active_page_names(project)
    kept = [page for page in project.pages if page.name in active]
    removed = [page.name for page in project.pages if page.name and page.name not in active]
    if not removed:
        return project, []
    return replace(project, pages=kept), removed


def ensure_pages_from_references(project: ProjectConfig) -> ProjectConfig:
    """Add placeholder pages for bindings/flows that reference missing page configs."""
    existing = {page.name for page in project.pages if page.name}
    referenced = project.import_page_names() | project.export_page_names()
    missing = sorted(name for name in referenced if name and name not in existing)
    if not missing:
        return project
    max_order = max((page.order for page in project.pages), default=-1)
    pages = list(project.pages)
    for name in missing:
        max_order += 1
        pages.append(PageConfig(name=name, order=max_order))
    return replace(project, pages=pages)


def merge_pages_list(
    existing: list[PageConfig],
    incoming: list[PageConfig],
) -> list[PageConfig]:
    """Merge page lists without dropping routes or pages omitted from a partial editor sync."""
    existing_map = {page.name: page for page in existing if page.name}
    incoming_names = {page.name for page in incoming if page.name}
    merged: list[PageConfig] = []
    for page in incoming:
        if not page.name:
            continue
        previous = existing_map.get(page.name)
        if previous:
            page = replace(
                page,
                page_key=page.page_key or previous.page_key,
                url=page.url or previous.url,
                url_template=page.url_template or previous.url_template,
                part=page.part or previous.part,
                submit=page.submit or previous.submit,
                submit_mode=page.submit_mode or previous.submit_mode,
                submit_selector=page.submit_selector or previous.submit_selector,
                wait_mode=page.wait_mode or previous.wait_mode,
                wait_selector=page.wait_selector or previous.wait_selector,
                success_mode=page.success_mode or previous.success_mode,
                success_selector=page.success_selector or previous.success_selector,
                url_variables=page.url_variables or previous.url_variables,
                use_custom_variables=page.use_custom_variables or previous.use_custom_variables,
            )
        merged.append(page)
    for name, page in existing_map.items():
        if name not in incoming_names:
            merged.append(page)
    return sorted(merged, key=lambda item: item.order)


def page_delete_blockers(project: ProjectConfig, page_name: str) -> list[str]:
    """Return human-readable reasons why a page cannot be deleted."""
    lines: list[str] = []
    for step in flow_steps_for_page(project.import_flow, page_name):
        if step.enabled:
            lines.append(f"录入 · {step.display_title()} · {step.summary()}")
    for step in flow_steps_for_page(project.export_flow, page_name):
        if step.enabled:
            lines.append(f"导出 · {step.display_title()} · {step.summary()}")
    return lines


def project_without_binding_conflicts(project: ProjectConfig) -> ProjectConfig:
    import_fields, export_fields, table_exports = prune_binding_conflicts(
        project.import_fields,
        project.export_fields,
        project.table_exports,
    )
    if (
        import_fields is project.import_fields
        and export_fields is project.export_fields
        and table_exports is project.table_exports
    ):
        return project
    return replace(
        project,
        import_fields=import_fields,
        export_fields=export_fields,
        table_exports=table_exports,
    )


def project_from_legacy(
    session: SessionConfig,
    import_pages: list[ImportPage],
    export_pages: list[ExportPage],
) -> ProjectConfig:
    page_map: dict[str, PageConfig] = {}
    for idx, p in enumerate(import_pages):
        page_map[p.name] = PageConfig(
            name=p.name,
            part=p.part,
            url=p.url,
            url_template=getattr(p, "url_template", ""),
            submit=p.submit,
            confirm_only=p.confirm_only,
            enabled=p.enabled,
            order=p.order if p.order else idx,
            skip_precheck=p.skip_precheck,
            page_key=p.page_key,
            submit_mode=getattr(p, "submit_mode", "text"),
            submit_selector=getattr(p, "submit_selector", ""),
            wait_mode=getattr(p, "wait_mode", "bizwar_notice"),
            wait_selector=getattr(p, "wait_selector", ""),
            success_mode=getattr(p, "success_mode", "bizwar_part"),
            success_selector=getattr(p, "success_selector", ""),
        )
    for idx, p in enumerate(export_pages):
        page_map.setdefault(
            p.name,
            PageConfig(
                name=p.name,
                part=p.part,
                url=p.url,
                url_template=getattr(p, "url_template", ""),
                enabled=p.enabled,
                order=p.order if p.order else idx,
                page_key=getattr(p, "page_key", ""),
                wait_mode=getattr(p, "wait_mode", "networkidle"),
                wait_selector=getattr(p, "wait_selector", ""),
            ),
        )

    import_fields = [
        FieldMapping(
            direction="import",
            page_name=p.name,
            web=f.web,
            excel_sheet=f.excel.sheet,
            excel_cell=f.excel.cell,
            cast=f.cast,
            field_type=f.field_type,
            default=f.default,
            required=f.required,
            enabled=f.enabled,
        )
        for p in import_pages
        for f in p.fields
    ]
    export_fields = [
        FieldMapping(
            direction="export",
            page_name=p.name,
            web=f.web,
            excel_sheet=f.excel.sheet,
            excel_cell=f.excel.cell,
            cast=f.cast,
            field_type=f.field_type,
            default=f.default,
            required=f.required,
            enabled=f.enabled,
        )
        for p in export_pages
        for f in p.fields
    ]
    return ProjectConfig(
        session=session,
        pages=sorted(page_map.values(), key=lambda item: item.order),
        import_fields=import_fields,
        export_fields=export_fields,
        import_flow=[],
    ).normalized()


def _group_fields(fields: list[FieldMapping]) -> dict[str, list[FieldMapping]]:
    grouped: dict[str, list[FieldMapping]] = {}
    for field in fields:
        grouped.setdefault(field.page_name, []).append(field)
    return grouped


def _excel_cell_pos(cell: str) -> tuple[int, int]:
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


def sort_field_mappings(fields: list[FieldMapping]) -> list[FieldMapping]:
    indexed = list(enumerate(fields))

    def sort_key(item: tuple[int, FieldMapping]) -> tuple[int, int, int]:
        idx, field = item
        row, col = _excel_cell_pos(field.excel_cell)
        primary = field.step_order if field.step_order > 0 else 1_000_000 + idx
        return primary, row, col

    return [field for _, field in sorted(indexed, key=sort_key)]


def next_import_step_order(fields: list[FieldMapping]) -> int:
    orders = [field.step_order for field in fields if field.direction == "import" and field.step_order > 0]
    return max(orders, default=0) + 1


def profile_page_from_page(page: PageConfig) -> ProfilePageConfig:
    return ProfilePageConfig(
        name=page.name,
        part=page.part,
        url=page.url,
        url_template=page.url_template,
        url_variables=dict(page.url_variables),
        use_custom_variables=page.use_custom_variables,
        submit=page.submit,
        confirm_only=page.confirm_only,
        enabled=page.enabled,
        order=page.order,
        skip_precheck=page.skip_precheck,
        page_key=page.page_key,
        submit_mode=page.submit_mode,
        submit_selector=page.submit_selector,
        wait_mode=page.wait_mode,
        wait_selector=page.wait_selector,
        success_mode=page.success_mode,
        success_selector=page.success_selector,
    )


def page_from_profile_page(page: ProfilePageConfig) -> PageConfig:
    return PageConfig(
        name=page.name,
        part=page.part,
        url=page.url,
        url_template=page.url_template,
        url_variables=dict(getattr(page, "url_variables", {}) or {}),
        use_custom_variables=bool(getattr(page, "use_custom_variables", False)),
        submit=page.submit,
        confirm_only=page.confirm_only,
        enabled=page.enabled,
        order=page.order,
        skip_precheck=page.skip_precheck,
        page_key=page.page_key,
        submit_mode=page.submit_mode,
        submit_selector=page.submit_selector,
        wait_mode=page.wait_mode,
        wait_selector=page.wait_selector,
        success_mode=page.success_mode,
        success_selector=page.success_selector,
    )


def profile_page_from_dict(raw: dict[str, Any], default_order: int = 0) -> ProfilePageConfig:
    has_url = bool(str(raw.get("url") or raw.get("url_template") or "").strip())
    default_wait_mode = "networkidle" if has_url else "bizwar_notice"
    default_success_mode = "none" if has_url else "bizwar_part"
    return ProfilePageConfig(
        name=str(raw.get("name") or ""),
        part=str(raw.get("part") or ""),
        url=str(raw.get("url") or ""),
        url_template=str(raw.get("url_template") or ""),
        url_variables=_str_dict(raw.get("url_variables") or {}),
        use_custom_variables=bool(raw.get("use_custom_variables", False)),
        submit=str(raw.get("submit") or ""),
        confirm_only=bool(raw.get("confirm_only", False)),
        enabled=bool(raw.get("enabled", True)),
        order=int(raw.get("order", default_order)),
        skip_precheck=bool(raw.get("skip_precheck", False)),
        page_key=str(raw.get("page_key") or ""),
        submit_mode=str(raw.get("submit_mode") or "text"),
        submit_selector=str(raw.get("submit_selector") or ""),
        wait_mode=str(raw.get("wait_mode") or default_wait_mode),
        wait_selector=str(raw.get("wait_selector") or ""),
        success_mode=str(raw.get("success_mode") or default_success_mode),
        success_selector=str(raw.get("success_selector") or ""),
    )


def profile_page_to_dict(page: ProfilePageConfig) -> dict[str, Any]:
    payload = {
        "name": page.name,
        "part": page.part,
        "url": page.url,
        "url_template": page.url_template,
        "submit": page.submit,
        "confirm_only": page.confirm_only,
        "enabled": page.enabled,
        "order": page.order,
        "skip_precheck": page.skip_precheck,
        "page_key": page.page_key,
        "submit_mode": page.submit_mode,
        "submit_selector": page.submit_selector,
        "wait_mode": page.wait_mode,
        "wait_selector": page.wait_selector,
        "success_mode": page.success_mode,
        "success_selector": page.success_selector,
    }
    if page.url_variables:
        payload["url_variables"] = dict(page.url_variables)
    if page.use_custom_variables:
        payload["use_custom_variables"] = True
    return payload


def binding_from_field_mapping(field: FieldMapping) -> BindingConfig:
    return BindingConfig(
        id=field.id or BindingConfig.new_id(),
        direction=field.direction,
        page_name=field.page_name,
        web=field.web,
        excel_sheet=field.excel_sheet,
        excel_cell=field.excel_cell,
        cast=field.cast,
        field_type=field.field_type,
        default=field.default,
        required=field.required,
        enabled=field.enabled,
        html_template_id=field.html_template_id,
        label=field.label,
        transform=field.transform,
    )


def field_mapping_from_binding(binding: BindingConfig) -> FieldMapping:
    return FieldMapping(
        id=binding.id or BindingConfig.new_id(),
        direction=binding.direction,
        page_name=binding.page_name,
        web=binding.web,
        excel_sheet=binding.excel_sheet,
        excel_cell=binding.excel_cell,
        cast=binding.cast,
        field_type=binding.field_type,
        default=binding.default,
        required=binding.required,
        enabled=binding.enabled,
        html_template_id=binding.html_template_id,
        label=binding.label,
        transform=binding.transform,
    )


def binding_to_dict(binding: BindingConfig) -> dict[str, Any]:
    return {
        "id": binding.id or BindingConfig.new_id(),
        "direction": binding.direction,
        "enabled": binding.enabled,
        "page_name": binding.page_name,
        "web": binding.web,
        "field_type": binding.field_type,
        "excel_sheet": binding.excel_sheet,
        "excel_cell": binding.excel_cell,
        "cast": binding.cast or "",
        "default": binding.default or "",
        "required": binding.required,
        "html_template_id": binding.html_template_id,
        "label": binding.label,
        "transform": binding.transform,
    }


def field_mapping_to_dict(field: FieldMapping) -> dict[str, Any]:
    return {
        "id": field.id or BindingConfig.new_id(),
        "enabled": field.enabled,
        "page_name": field.page_name,
        "web": field.web,
        "field_type": field.field_type,
        "excel_sheet": field.excel_sheet,
        "excel_cell": field.excel_cell,
        "cast": field.cast or "",
        "default": field.default or "",
        "required": field.required,
        "html_template_id": field.html_template_id,
        "label": field.label,
        "transform": field.transform,
    }


def binding_from_dict(raw: dict[str, Any], direction: Direction | None = None) -> BindingConfig:
    raw_direction = str(raw.get("direction") or direction or "import")
    if raw_direction not in ("import", "export"):
        raw_direction = "import"
    return BindingConfig(
        id=str(raw.get("id") or ""),
        direction=raw_direction,  # type: ignore[arg-type]
        enabled=bool(raw.get("enabled", True)),
        page_name=str(raw.get("page_name") or ""),
        web=str(raw.get("web") or ""),
        field_type=str(raw.get("field_type") or "input"),
        excel_sheet=str(raw.get("excel_sheet") or ""),
        excel_cell=str(raw.get("excel_cell") or ""),
        cast=_none_if_blank(raw.get("cast")),
        default=_none_if_blank(raw.get("default")),
        required=bool(raw.get("required", False)),
        html_template_id=str(raw.get("html_template_id") or ""),
        label=str(raw.get("label") or raw.get("名称") or raw.get("配置名称") or ""),
        transform=str(raw.get("transform") or raw.get("转换公式") or raw.get("转换") or ""),
        confirm_selector=str(raw.get("confirm_selector") or raw.get("确认选择器") or ""),
        step_order=int(raw.get("step_order") or raw.get("顺序") or 0),
    )


def field_mapping_from_dict(raw: dict[str, Any], direction: Direction) -> FieldMapping:
    return field_mapping_from_binding(binding_from_dict(raw, direction))


def ensure_binding_ids(bindings: list[BindingConfig]) -> list[BindingConfig]:
    seen: set[str] = set()
    result: list[BindingConfig] = []
    for binding in bindings:
        binding_id = binding.id.strip() if binding.id else ""
        if not binding_id or binding_id in seen:
            binding_id = BindingConfig.new_id()
        seen.add(binding_id)
        if binding.id == binding_id:
            result.append(binding)
        else:
            result.append(replace(binding, id=binding_id))
    return result


def _field_binding_key(field: FieldMapping) -> tuple[str, str, str, str]:
    return (
        field.direction,
        field.page_name,
        field.excel_sheet,
        field.excel_cell.upper(),
    )


def preserve_field_metadata(
    new_field: FieldMapping,
    existing_fields: list[FieldMapping],
) -> FieldMapping:
    for field in existing_fields:
        if _field_binding_key(field) != _field_binding_key(new_field):
            continue
        binding_id = field.id or new_field.id
        if not binding_id:
            binding_id = BindingConfig.new_id()
        return replace(
            new_field,
            id=binding_id,
            label=field.label or new_field.label,
            transform=field.transform or new_field.transform,
            html_template_id=field.html_template_id or new_field.html_template_id,
        )
    if new_field.id:
        return new_field
    return replace(new_field, id=BindingConfig.new_id())


def preserve_field_id(new_field: FieldMapping, existing_fields: list[FieldMapping]) -> FieldMapping:
    return preserve_field_metadata(new_field, existing_fields)


def validate_rules(project: "ProjectConfig") -> list[str]:
    from .rule_expression import extract_referenced_binding_ids, parse_expression

    errors: list[str] = []
    import_bindings = {
        field.id: field for field in project.import_fields if field.id
    }
    for field in project.import_fields:
        if not field.id:
            errors.append(f"录入字段缺少 binding id：{field.page_name} {field.excel_sheet}!{field.excel_cell}")

    for rule in project.rules:
        if not rule.enabled:
            continue
        if rule.type != "visibility":
            errors.append(f"规则 {rule.name or rule.id} 类型无效：{rule.type}")
        if not rule.expression.strip():
            errors.append(f"规则 {rule.name or rule.id} 缺少表达式")
        else:
            try:
                parse_expression(rule.expression)
            except ValueError as exc:
                errors.append(f"规则 {rule.name or rule.id} 表达式无效：{exc}")
            for ref_id in extract_referenced_binding_ids(rule.expression, project.import_fields):
                if ref_id not in import_bindings:
                    errors.append(f"规则 {rule.name or rule.id} 引用了不存在的 binding：{ref_id}")
        if not rule.target_binding_ids:
            errors.append(f"规则 {rule.name or rule.id} 未指定目标字段")
        for target_id in rule.target_binding_ids:
            binding = import_bindings.get(target_id)
            if binding is None:
                errors.append(f"规则 {rule.name or rule.id} 的目标 binding 不存在：{target_id}")
            elif binding.direction != "import":
                errors.append(f"规则 {rule.name or rule.id} 只能控制录入字段")

    for binding_id, combine in project.binding_rule_combine.items():
        if binding_id not in import_bindings:
            errors.append(f"binding_rule_combine 引用了不存在的 binding：{binding_id}")
        if combine not in ("and", "or"):
            errors.append(f"binding {binding_id} 的组合模式无效：{combine}")
    return errors


def prune_rules_for_bindings(
    rules: list[RuleConfig],
    binding_rule_combine: dict[str, str],
    valid_binding_ids: set[str],
) -> tuple[list[RuleConfig], dict[str, str]]:
    kept_rules: list[RuleConfig] = []
    for rule in rules:
        targets = [item for item in rule.target_binding_ids if item in valid_binding_ids]
        if not targets:
            continue
        if targets == rule.target_binding_ids:
            kept_rules.append(rule)
        else:
            kept_rules.append(replace(rule, target_binding_ids=targets))
    kept_combine = {
        key: value
        for key, value in binding_rule_combine.items()
        if key in valid_binding_ids and value in ("and", "or")
    }
    return kept_rules, kept_combine


def _none_if_blank(value: Any) -> str | None:
    text = "" if value is None else str(value).strip()
    return text or None


def _str_dict(raw: dict[str, Any]) -> dict[str, str]:
    return {str(key): "" if value is None else str(value) for key, value in raw.items()}
