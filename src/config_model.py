from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Literal

from .bizwar_config import ExportField, ExportPage, ImportField, ImportPage, SessionConfig
from .bizwar_excel import CellRef

Direction = Literal["import", "export"]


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
class FieldMapping:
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
class PageConfig:
    name: str
    part: str = ""
    url: str = ""
    submit: str = ""
    confirm_only: bool = False
    enabled: bool = True
    order: int = 0
    skip_precheck: bool = False


@dataclass
class ProjectConfig:
    session: SessionConfig
    pages: list[PageConfig] = field(default_factory=list)
    import_fields: list[FieldMapping] = field(default_factory=list)
    export_fields: list[FieldMapping] = field(default_factory=list)

    def validate(self) -> list[str]:
        errors: list[str] = []
        if not self.session.gameid:
            errors.append("缺少 Game ID")
        if not self.session.teamid:
            errors.append("缺少 Team ID")
        if not self.session.periodid:
            errors.append("缺少 Period ID")
        if not self.session.excel_path:
            errors.append("缺少 Excel 路径")

        page_names = {p.name for p in self.pages}
        for p in self.pages:
            if not p.name:
                errors.append("存在未命名页面")
            if not p.part and not p.url:
                errors.append(f"页面 {p.name} 缺少 part 或完整 URL")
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
                )
            )
        return pages


@dataclass
class WorkbookProfile:
    version: int = 1
    excel_path: str = ""
    session: WorkbookProfileSession = field(default_factory=WorkbookProfileSession)
    pages: list[PageConfig] = field(default_factory=list)
    import_fields: list[FieldMapping] = field(default_factory=list)
    export_fields: list[FieldMapping] = field(default_factory=list)

    @classmethod
    def from_project(cls, project: ProjectConfig) -> "WorkbookProfile":
        return cls(
            excel_path=project.session.excel_path,
            session=WorkbookProfileSession.from_session(project.session),
            pages=list(project.pages),
            import_fields=list(project.import_fields),
            export_fields=list(project.export_fields),
        )

    @classmethod
    def from_dict(
        cls,
        raw: dict[str, Any],
        base_session: SessionConfig,
        excel_path: str = "",
    ) -> "WorkbookProfile":
        pages = [
            PageConfig(
                name=str(p.get("name") or ""),
                part=str(p.get("part") or ""),
                url=str(p.get("url") or ""),
                submit=str(p.get("submit") or ""),
                confirm_only=bool(p.get("confirm_only", False)),
                enabled=bool(p.get("enabled", True)),
                order=int(p.get("order", idx)),
                skip_precheck=bool(p.get("skip_precheck", False)),
            )
            for idx, p in enumerate(raw.get("pages") or [])
        ]
        return cls(
            version=int(raw.get("version") or 1),
            excel_path=str(raw.get("excel_path") or excel_path),
            session=WorkbookProfileSession.from_dict(raw.get("session") or {}, base_session),
            pages=sorted(pages, key=lambda item: item.order),
            import_fields=[field_mapping_from_dict(f, "import") for f in raw.get("import_fields") or []],
            export_fields=[field_mapping_from_dict(f, "export") for f in raw.get("export_fields") or []],
        )

    def to_project(self, base_session: SessionConfig) -> ProjectConfig:
        return ProjectConfig(
            session=self.session.to_session(base_session, self.excel_path),
            pages=list(self.pages),
            import_fields=list(self.import_fields),
            export_fields=list(self.export_fields),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "excel_path": self.excel_path,
            "session": self.session.to_dict(),
            "pages": [
                {
                    "name": p.name,
                    "part": p.part,
                    "url": p.url,
                    "submit": p.submit,
                    "confirm_only": p.confirm_only,
                    "enabled": p.enabled,
                    "order": p.order,
                    "skip_precheck": p.skip_precheck,
                }
                for p in self.pages
            ],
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


def field_mapping_from_dict(raw: dict[str, Any], direction: Direction) -> FieldMapping:
    return FieldMapping(
        direction=direction,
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


def _none_if_blank(value: Any) -> str | None:
    text = "" if value is None else str(value).strip()
    return text or None
