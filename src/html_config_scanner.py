from __future__ import annotations

from dataclasses import dataclass, replace
from html.parser import HTMLParser
from pathlib import Path
from typing import Literal

from .config_model import FieldMapping, PageConfig, ProjectConfig, TableExportConfig

CandidateKind = Literal["import", "export", "table"]


@dataclass
class HtmlCandidate:
    kind: CandidateKind
    selector: str
    label: str
    tag: str
    field_type: str = "input"


@dataclass
class HtmlScanResult:
    page: PageConfig
    candidates: list[HtmlCandidate]

INPUT_TAGS = {"input", "textarea", "select"}
BUTTON_TYPES = {"submit", "button", "reset"}
BUTTON_WORDS = ("提交", "保存", "确认", "确定", "同意", "关闭", "下一步", "submit", "save", "ok", "confirm", "close")


class HtmlElement:
    def __init__(self, tag: str, attrs: dict[str, str], index: int) -> None:
        self.tag = tag
        self.attrs = attrs
        self.index = index
        self.text = ""


class HtmlConfigParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.elements: list[HtmlElement] = []
        self._stack: list[HtmlElement] = []
        self.title = ""
        self._in_title = False
        self._title_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        attr_map = {name.lower(): value or "" for name, value in attrs}
        element = HtmlElement(tag, attr_map, len(self.elements) + 1)
        self.elements.append(element)
        self._stack.append(element)
        if tag == "title":
            self._in_title = True

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag == "title":
            self._in_title = False
            self.title = " ".join("".join(self._title_parts).split())
        for idx in range(len(self._stack) - 1, -1, -1):
            if self._stack[idx].tag == tag:
                del self._stack[idx:]
                break

    def handle_data(self, data: str) -> None:
        text = " ".join(data.split())
        if not text:
            return
        if self._in_title:
            self._title_parts.append(text)
        for element in self._stack:
            element.text = f"{element.text} {text}".strip()


def parse_html_scan(html_path: str) -> HtmlScanResult:
    path = Path(html_path)
    parser = HtmlConfigParser()
    parser.feed(path.read_text(encoding="utf-8", errors="ignore"))
    page_name = _page_name(path, parser)
    page = _page_from_elements(path, parser.elements, page_name)
    return HtmlScanResult(page=page, candidates=_collect_candidates(parser.elements))


def scan_html_config(html_path: str, base_project: ProjectConfig) -> ProjectConfig:
    scan = parse_html_scan(html_path)
    import_fields = _auto_assign_import_fields(
        scan.candidates, scan.page.name, base_project.session.input_sheet
    )
    export_fields = _auto_assign_export_fields(
        scan.candidates, scan.page.name, base_project.session.output_sheet
    )
    table_exports = _auto_assign_table_exports(
        scan.candidates, scan.page.name, base_project.session.output_sheet
    )

    return ProjectConfig(
        session=replace(base_project.session),
        pages=[scan.page],
        import_fields=import_fields,
        export_fields=export_fields,
        table_exports=table_exports,
    )


def merge_html_scan(
    base_project: ProjectConfig,
    scan: HtmlScanResult,
    import_fields: list[FieldMapping],
    export_fields: list[FieldMapping],
    table_exports: list[TableExportConfig],
) -> ProjectConfig:
    pages = [page for page in base_project.pages if page.name != scan.page.name]
    pages.append(scan.page)
    return ProjectConfig(
        session=replace(base_project.session),
        pages=pages,
        import_fields=import_fields,
        export_fields=export_fields,
        table_exports=table_exports,
    )


def _page_from_elements(path: Path, elements: list[HtmlElement], page_name: str) -> PageConfig:
    page = PageConfig(
        name=page_name,
        page_key=_safe_key(path.stem),
        url_template="{base_url}",
        submit_mode="none",
        wait_mode="networkidle",
        success_mode="none",
        skip_precheck=True,
    )
    submit = _first_submit_candidate(elements)
    if submit:
        selector = _selector_for(submit)
        if selector:
            page.submit_mode = "selector"
            page.submit_selector = selector
            page.submit = _button_text(submit)
        else:
            page.submit_mode = "text"
            page.submit = _button_text(submit)
    return page


def _collect_candidates(elements: list[HtmlElement]) -> list[HtmlCandidate]:
    candidates: list[HtmlCandidate] = []
    table_index = 1
    for element in elements:
        if element.tag in INPUT_TAGS:
            input_type = element.attrs.get("type", "").lower()
            if input_type in ("hidden", "submit", "button", "reset", "file"):
                continue
            selector = _selector_for(element)
            if not selector:
                continue
            candidates.append(
                HtmlCandidate(
                    kind="import",
                    selector=selector,
                    label=_element_label(element),
                    tag=element.tag,
                    field_type="input",
                )
            )
            continue
        if element.tag == "table":
            selector = _selector_for(element) or f"table:nth-of-type({table_index})"
            candidates.append(
                HtmlCandidate(
                    kind="table",
                    selector=selector,
                    label=_element_label(element) or f"表格 {table_index}",
                    tag=element.tag,
                    field_type="table",
                )
            )
            table_index += 1
            continue
        if element.tag not in {"span", "div", "p", "td", "th", "label", "strong"}:
            continue
        if not element.text.strip():
            continue
        selector = _selector_for(element)
        if not selector:
            continue
        candidates.append(
            HtmlCandidate(
                kind="export",
                selector=selector,
                label=_element_label(element),
                tag=element.tag,
                field_type="text",
            )
        )
        if sum(1 for item in candidates if item.kind == "export") >= 30:
            break
    return candidates


def _auto_assign_import_fields(
    candidates: list[HtmlCandidate], page_name: str, sheet: str
) -> list[FieldMapping]:
    fields: list[FieldMapping] = []
    row = 2
    for candidate in candidates:
        if candidate.kind != "import":
            continue
        fields.append(_field_from_candidate(candidate, page_name, sheet, f"A{row}"))
        row += 1
    return fields


def _auto_assign_export_fields(
    candidates: list[HtmlCandidate], page_name: str, sheet: str
) -> list[FieldMapping]:
    fields: list[FieldMapping] = []
    row = 2
    for candidate in candidates:
        if candidate.kind != "export":
            continue
        fields.append(_field_from_candidate(candidate, page_name, sheet, f"A{row}"))
        row += 1
    return fields


def _auto_assign_table_exports(
    candidates: list[HtmlCandidate], page_name: str, sheet: str
) -> list[TableExportConfig]:
    tables: list[TableExportConfig] = []
    start_row = 1
    for candidate in candidates:
        if candidate.kind != "table":
            continue
        tables.append(
            TableExportConfig(
                direction="export",
                page_name=page_name,
                table_selector=candidate.selector,
                anchor_row=1,
                anchor_col=1,
                excel_sheet=sheet,
                start_cell=f"A{start_row}",
            )
        )
        start_row += 20
    return tables


def _field_from_candidate(
    candidate: HtmlCandidate, page_name: str, sheet: str, cell: str
) -> FieldMapping:
    return FieldMapping(
        direction=candidate.kind,  # type: ignore[arg-type]
        page_name=page_name,
        web=candidate.selector,
        field_type=candidate.field_type,
        excel_sheet=sheet,
        excel_cell=cell,
        cast="str",
    )


def _element_label(element: HtmlElement) -> str:
    for key in ("id", "name", "aria-label", "title", "placeholder", "value"):
        value = element.attrs.get(key, "").strip()
        if value:
            return value
    text = element.text.strip()
    if text:
        return text[:40] + ("…" if len(text) > 40 else "")
    return element.tag


def _first_submit_candidate(elements: list[HtmlElement]) -> HtmlElement | None:
    fallback: HtmlElement | None = None
    for element in elements:
        if element.tag == "input" and element.attrs.get("type", "").lower() in BUTTON_TYPES:
            text = _button_text(element).lower()
            if any(word in text for word in BUTTON_WORDS):
                return element
            fallback = fallback or element
        if element.tag == "button":
            text = _button_text(element).lower()
            if any(word in text for word in BUTTON_WORDS):
                return element
            fallback = fallback or element
    return fallback


def _selector_for(element: HtmlElement) -> str:
    element_id = element.attrs.get("id", "").strip()
    if element_id:
        return f"#{_css_escape(element_id)}"
    name = element.attrs.get("name", "").strip()
    if name:
        return f"{element.tag}[name='{name}']"
    classes = [part for part in element.attrs.get("class", "").split() if part]
    if classes:
        return f"{element.tag}.{'.'.join(_css_escape(part) for part in classes[:2])}"
    return ""


def _button_text(element: HtmlElement) -> str:
    return (
        element.attrs.get("value")
        or element.attrs.get("aria-label")
        or element.attrs.get("title")
        or element.text
        or ""
    ).strip()


def _page_name(path: Path, parser: HtmlConfigParser) -> str:
    return parser.title or path.stem


def _safe_key(value: str) -> str:
    chars = [char.lower() if char.isalnum() else "_" for char in value]
    return "_".join("".join(chars).split("_")) or "html_page"


def _css_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("'", "\\'")
