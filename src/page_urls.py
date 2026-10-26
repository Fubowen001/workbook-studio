from __future__ import annotations

from dataclasses import replace
from urllib.parse import urlparse

from .config_model import PageConfig
from .url_params import (
    PagePickResult,
    collect_variable_updates,
    full_url_to_template,
    literal_query_from_template,
    merge_session_url_values,
    page_matches_browser_url,
    reject_local_file_url,
    resolve_page_url_from_values,
    unique_page_name,
    url_path_key,
)


def normalize_browser_url(url: str) -> str:
    parsed = urlparse(url.strip())
    if not parsed.scheme:
        return url.strip()
    path = parsed.path.rstrip("/") or "/"
    normalized = f"{parsed.scheme}://{parsed.netloc}{path}"
    if parsed.query:
        normalized += f"?{parsed.query}"
    return normalized


def suggest_page_name(title: str, url: str) -> str:
    clean_title = " ".join(title.split()).strip()
    if clean_title and clean_title.lower() not in {"about:blank", "untitled"}:
        return clean_title[:40]
    path = urlparse(url).path.strip("/")
    if path:
        return path.split("/")[-1][:40]
    return "新页面"


def page_has_route(page: PageConfig) -> bool:
    return bool(
        str(getattr(page, "part", "") or "").strip()
        or str(getattr(page, "url", "") or "").strip()
        or str(getattr(page, "url_template", "") or "").strip()
    )


def _apply_browser_url_to_page(
    page: PageConfig,
    browser_url: str,
    *,
    sibling_pages: list[PageConfig] | None = None,
    session_values: dict[str, str] | None = None,
    page_scoped_variables: set[str] | list[str] | tuple[str, ...] | None = None,
) -> PageConfig:
    template, _ = full_url_to_template(
        browser_url,
        sibling_pages=sibling_pages or [],
        session_values=session_values,
        page_scoped_variables=page_scoped_variables,
    )
    literals = literal_query_from_template(template)
    part = literals.get("part", "") or page.part
    page_key = (
        part
        or page.page_key
        or urlparse(browser_url).path.strip("/").split("/")[-1][:40]
        or "page"
    )
    return replace(
        page,
        url="",
        url_template=template,
        part=part,
        page_key=page_key,
    )


def _pick_result_for_page(
    pages: list[PageConfig],
    page: PageConfig,
    browser_url: str,
    *,
    session_values: dict[str, str] | None = None,
    page_scoped_variables: set[str] | list[str] | tuple[str, ...] | None = None,
    extracted: dict[str, str] | None = None,
) -> PagePickResult:
    updates, diffs, conflicts = collect_variable_updates(
        browser_url,
        session_values,
        extracted=extracted,
        page_scoped_variables=page_scoped_variables,
    )
    return PagePickResult(pages, page, updates, diffs, conflicts)


def find_or_create_page_from_browser(
    pages: list[PageConfig],
    page_url: str,
    page_title: str = "",
    *,
    preferred_page_name: str = "",
    session_values: dict[str, str] | None = None,
    page_scoped_variables: set[str] | list[str] | tuple[str, ...] | None = None,
) -> PagePickResult:
    normalized = normalize_browser_url(page_url)
    reject_local_file_url(normalized)

    preferred: PageConfig | None = None
    preferred_name = preferred_page_name.strip()
    if preferred_name:
        for page in pages:
            if page.name == preferred_name:
                preferred = page
                break

    if preferred and page_matches_browser_url(preferred, normalized, session_values=session_values):
        return _pick_result_for_page(
            pages,
            preferred,
            normalized,
            session_values=session_values,
            page_scoped_variables=page_scoped_variables,
        )

    matched: PageConfig | None = None
    for page in pages:
        if page_matches_browser_url(page, normalized, session_values=session_values):
            matched = page
            break

    if matched:
        if preferred and not page_has_route(preferred) and matched.name != preferred.name:
            siblings = [
                item
                for item in pages
                if item.name not in {preferred.name, matched.name}
                and url_path_key(str(getattr(item, "url_template", "") or getattr(item, "url", "")))
                == url_path_key(normalized)
            ]
            updated_preferred = _apply_browser_url_to_page(
                preferred,
                normalized,
                sibling_pages=siblings,
                session_values=session_values,
                page_scoped_variables=page_scoped_variables,
            )
            new_pages = [
                updated_preferred if item.name == preferred.name else item
                for item in pages
                if item.name != matched.name
            ]
            return _pick_result_for_page(
                new_pages,
                updated_preferred,
                normalized,
                session_values=session_values,
                page_scoped_variables=page_scoped_variables,
            )
        return _pick_result_for_page(
            pages,
            matched,
            normalized,
            session_values=session_values,
            page_scoped_variables=page_scoped_variables,
        )

    if preferred and not page_has_route(preferred):
        siblings = [
            item
            for item in pages
            if item.name != preferred.name
            and url_path_key(str(getattr(item, "url_template", "") or getattr(item, "url", "")))
            == url_path_key(normalized)
        ]
        updated_preferred = _apply_browser_url_to_page(
            preferred,
            normalized,
            sibling_pages=siblings,
            session_values=session_values,
            page_scoped_variables=page_scoped_variables,
        )
        new_pages = [
            updated_preferred if item.name == preferred.name else item for item in pages
        ]
        return _pick_result_for_page(
            new_pages,
            updated_preferred,
            normalized,
            session_values=session_values,
            page_scoped_variables=page_scoped_variables,
        )

    siblings = [
        page
        for page in pages
        if url_path_key(str(getattr(page, "url_template", "") or getattr(page, "url", "")))
        == url_path_key(normalized)
    ]
    template, extracted = full_url_to_template(
        normalized,
        sibling_pages=siblings,
        session_values=session_values,
        page_scoped_variables=page_scoped_variables,
    )
    literals = literal_query_from_template(template)
    part = literals.get("part", "")
    page_key = part or urlparse(normalized).path.strip("/").split("/")[-1][:40] or "page"
    name = unique_page_name(pages, suggest_page_name(page_title, normalized))
    new_page = PageConfig(
        name=name,
        url="",
        url_template=template,
        part=part,
        page_key=page_key,
        submit_mode="none",
        wait_mode="networkidle",
        success_mode="none",
        skip_precheck=True,
        order=len(pages),
    )
    return _pick_result_for_page(
        [*pages, new_page],
        new_page,
        normalized,
        session_values=session_values,
        page_scoped_variables=page_scoped_variables,
        extracted=extracted,
    )


def resolve_page_url(
    page: PageConfig,
    *,
    base_url: str,
    gameid: str = "",
    teamid: str = "",
    periodid: str = "",
    variables: dict[str, str] | None = None,
    input_sheet: str = "",
    output_sheet: str = "",
    excel_path: str = "",
    out_excel_path: str = "",
) -> str:
    values = merge_session_url_values(
        base_url=base_url,
        gameid=gameid,
        teamid=teamid,
        periodid=periodid,
        input_sheet=input_sheet,
        output_sheet=output_sheet,
        excel_path=excel_path,
        out_excel_path=out_excel_path,
        variables=variables,
    )
    return reject_local_file_url(resolve_page_url_from_values(page, values))
