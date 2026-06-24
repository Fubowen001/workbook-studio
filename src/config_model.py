from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Literal

from .bizwar_config import ExportField, ExportPage, ImportField, ImportPage, SessionConfig
from .bizwar_excel import CellRef

Direction = Literal["import", "export"]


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
        )

    @classmethod
    def from_dict(cls, raw: dict[str, Any], base_session: SessionConfig) -> "WorkbookProfileSession":
        return cls(
            base_url=str(raw.get("base_url") or base_session.base_url),
            gameid=str(raw.get("gameid") or base_session.gameid),
            teamid=str(raw.get("teamid") or base_session.teamid),
            periodid=str(raw.get("periodid") or base_session.periodid),
            input_sheet=str(raw.get("input_sheet") or base_session.input_sheet),
            output_sheet=str(raw.get("output_sheet") or base_session.output_sheet),
            out_excel_path=str(raw.get("out_excel_path") or ""),
            browser_channel=str(raw.get("browser_channel") or base_session.browser_channel or "chrome"),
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
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "base_url": self.base_url,
            "gameid": self.gameid,
            "teamid": self.teamid,
            "periodid": self.periodid,
            "input_sheet": self.input_sheet,
            "output_sheet": self.output_sheet,
            "out_excel_path": self.out_excel_path,
            "browser_channel": self.browser_channel,
        }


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


@dataclass
class FieldMapping(BindingConfig):
    """Legacy name used by the current GUI and runner adapters."""


@dataclass
class PageConfig:
    name: str
    part: str = ""
    url: str = ""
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
        return bool(self.part and not self.url)


@dataclass
class ProfilePageConfig(PageConfig):
    """WorkbookProfile-owned page config; adapted to PageConfig for legacy callers."""


@dataclass
class ProjectConfig:
    session: SessionConfig
    pages: list[PageConfig] = field(default_factory=list)
    import_fields: list[FieldMapping] = field(default_factory=list)
    export_fields: list[FieldMapping] = field(default_factory=list)

    def validate(self) -> list[str]:
        errors: list[str] = []
        if not self.session.excel_path:
            errors.append("缺少 Excel 路径")

        page_names = {p.name for p in self.pages}
        import_page_names = {field.page_name for field in self.import_fields if field.enabled}
        needs_bizwar_ids = any(p.enabled and p.uses_bizwar_route() for p in self.pages)
        if needs_bizwar_ids:
            if not self.session.gameid:
                errors.append("缺少 Game ID")
            if not self.session.teamid:
                errors.append("缺少 Team ID")
            if not self.session.periodid:
                errors.append("缺少 Period ID")
        for p in self.pages:
            if not p.name:
                errors.append("存在未命名页面")
            if not p.part and not p.url:
                errors.append(f"页面 {p.name} 缺少 part 或完整 URL")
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
        return errors

    def to_import_pages(self) -> list[ImportPage]:
        fields_by_page = _group_fields(self.import_fields)
        pages: list[ImportPage] = []
        for p in sorted(self.pages, key=lambda item: item.order):
            page_fields = [
                ImportField(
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
                ImportPage(
                    name=p.name,
                    part=p.part,
                    submit=p.submit,
                    fields=page_fields,
                    confirm_only=p.confirm_only,
                    url=p.url,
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
                )
            )
        return pages

    def to_export_pages(self) -> list[ExportPage]:
        fields_by_page = _group_fields(self.export_fields)
        pages: list[ExportPage] = []
        for p in sorted(self.pages, key=lambda item: item.order):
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
                    enabled=p.enabled,
                    order=p.order,
                    page_key=p.page_key,
                    wait_mode=p.wait_mode,
                    wait_selector=p.wait_selector,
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

    @classmethod
    def from_project(cls, project: ProjectConfig) -> "WorkbookProfile":
        return cls(
            excel_path=project.session.excel_path,
            session=WorkbookProfileSession.from_session(project.session),
            pages=[profile_page_from_page(page) for page in project.pages],
            bindings=[
                *[binding_from_field_mapping(field) for field in project.import_fields],
                *[binding_from_field_mapping(field) for field in project.export_fields],
            ],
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
        return cls(
            version=int(raw.get("version") or 1),
            excel_path=str(raw.get("excel_path") or excel_path),
            workbook=WorkbookFingerprint.from_dict(raw["workbook"]) if isinstance(raw.get("workbook"), dict) else None,
            status=ProfileStatus.from_dict(raw["status"]) if isinstance(raw.get("status"), dict) else ProfileStatus(),
            session=WorkbookProfileSession.from_dict(raw.get("session") or {}, base_session),
            pages=sorted(pages, key=lambda item: item.order),
            bindings=bindings,
        )

    def to_project(self, base_session: SessionConfig) -> ProjectConfig:
        return ProjectConfig(
            session=self.session.to_session(base_session, self.excel_path),
            pages=[page_from_profile_page(page) for page in self.pages],
            import_fields=self.import_fields,
            export_fields=self.export_fields,
        )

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
            "import_fields": [field_mapping_to_dict(f) for f in self.import_fields],
            "export_fields": [field_mapping_to_dict(f) for f in self.export_fields],
        }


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
    )


def _group_fields(fields: list[FieldMapping]) -> dict[str, list[FieldMapping]]:
    grouped: dict[str, list[FieldMapping]] = {}
    for field in fields:
        grouped.setdefault(field.page_name, []).append(field)
    return grouped


def profile_page_from_page(page: PageConfig) -> ProfilePageConfig:
    return ProfilePageConfig(
        name=page.name,
        part=page.part,
        url=page.url,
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
    has_url = bool(str(raw.get("url") or "").strip())
    default_wait_mode = "networkidle" if has_url else "bizwar_notice"
    default_success_mode = "none" if has_url else "bizwar_part"
    return ProfilePageConfig(
        name=str(raw.get("name") or ""),
        part=str(raw.get("part") or ""),
        url=str(raw.get("url") or ""),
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
    return {
        "name": page.name,
        "part": page.part,
        "url": page.url,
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


def binding_from_field_mapping(field: FieldMapping) -> BindingConfig:
    return BindingConfig(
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
    )


def field_mapping_from_binding(binding: BindingConfig) -> FieldMapping:
    return FieldMapping(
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
    )


def binding_to_dict(binding: BindingConfig) -> dict[str, Any]:
    return {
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
    }


def field_mapping_to_dict(field: FieldMapping) -> dict[str, Any]:
    return {
        "enabled": field.enabled,
        "page_name": field.page_name,
        "web": field.web,
        "field_type": field.field_type,
        "excel_sheet": field.excel_sheet,
        "excel_cell": field.excel_cell,
        "cast": field.cast or "",
        "default": field.default or "",
        "required": field.required,
    }


def binding_from_dict(raw: dict[str, Any], direction: Direction | None = None) -> BindingConfig:
    raw_direction = str(raw.get("direction") or direction or "import")
    if raw_direction not in ("import", "export"):
        raw_direction = "import"
    return BindingConfig(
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
    )


def field_mapping_from_dict(raw: dict[str, Any], direction: Direction) -> FieldMapping:
    return field_mapping_from_binding(binding_from_dict(raw, direction))


def _none_if_blank(value: Any) -> str | None:
    text = "" if value is None else str(value).strip()
    return text or None
