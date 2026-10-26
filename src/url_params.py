from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qsl, quote, urlparse, urlunparse

# Query keys commonly used to distinguish pages on the same path (site-agnostic).
ROUTE_QUERY_KEY_NAMES = frozenset(
    {
        "part",
        "tab",
        "section",
        "page",
        "action",
        "view",
        "step",
        "screen",
        "module",
        "form",
        "type_id",
    }
)

STATIC_QUERY_KEY_NAMES = frozenset({"mode", "type", "format", "view_mode"})

# One-off/session query keys: keep out of templates and project variables.
EPHEMERAL_QUERY_KEY_NAMES = frozenset(
    {
        "retry",
        "timestamp",
        "ts",
        "t",
        "_",
        "rnd",
        "nonce",
        "cachebuster",
        "ref",
        "from",
    }
)

_BUILTIN_TEMPLATE_KEYS = frozenset(
    {
        "base_url",
        "input_sheet",
        "output_sheet",
        "excel_path",
        "out_excel_path",
    }
)

_PLACEHOLDER_RE = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")


def page_scoped_key_set(page_scoped_variables: set[str] | list[str] | tuple[str, ...] | None) -> set[str]:
    if not page_scoped_variables:
        return set()
    return {str(key).strip().lower() for key in page_scoped_variables if str(key).strip()}


def is_page_scoped_key(key: str, page_scoped_variables: set[str] | list[str] | tuple[str, ...] | None = None) -> bool:
    return key.strip().lower() in page_scoped_key_set(page_scoped_variables)


def strip_page_scoped_from_variables(
    variables: dict[str, str],
    page_scoped_variables: set[str] | list[str] | tuple[str, ...] | None = None,
) -> dict[str, str]:
    scoped = page_scoped_key_set(page_scoped_variables)
    if not scoped:
        return dict(variables)
    return {
        key: value
        for key, value in variables.items()
        if key.lower() not in scoped
    }


@dataclass(frozen=True)
class PagePickResult:
    pages: list[Any]
    page: Any
    variable_updates: dict[str, str]
    variable_diffs: list[str]
    variable_conflicts: dict[str, str]


def parse_query_params(url: str) -> dict[str, str]:
    parsed = urlparse(url.strip())
    return {key: value for key, value in parse_qsl(parsed.query, keep_blank_values=True)}


def normalize_url_path(url: str) -> str:
    parsed = urlparse(url.strip())
    path = parsed.path.rstrip("/") or "/"
    return f"{parsed.scheme}://{parsed.netloc}{path}"


def url_path_key(url: str) -> str:
    parsed = urlparse(url.strip())
    return (parsed.path.rstrip("/") or "/").lower()


def is_ephemeral_query_key(key: str) -> bool:
    return key.lower() in EPHEMERAL_QUERY_KEY_NAMES


def sanitize_url_template(template: str) -> str:
    if not template.strip():
        return template
    parsed = urlparse(template.strip())
    query_pairs: list[tuple[str, str]] = []
    for key, value in parse_qsl(parsed.query, keep_blank_values=True):
        if is_ephemeral_query_key(key):
            continue
        if value == f"{{{key}}}" and is_ephemeral_query_key(key):
            continue
        query_pairs.append((key, value))
    query = _encode_query_pairs(query_pairs)
    return urlunparse((parsed.scheme, parsed.netloc, parsed.path or "/", "", query, ""))


def discover_param_keys_by_frequency(
    pages: list[Any],
    *,
    active_page_names: set[str] | None = None,
) -> list[str]:
    counts: Counter[str] = Counter()
    for page in pages:
        name = getattr(page, "name", "")
        if active_page_names is not None and name not in active_page_names:
            continue
        if not getattr(page, "enabled", True):
            continue
        template = sanitize_url_template(str(getattr(page, "url_template", "") or ""))
        for key in template_placeholders(template):
            if key in _BUILTIN_TEMPLATE_KEYS or is_ephemeral_query_key(key):
                continue
            counts[key] += 1
    return [key for key, _ in sorted(counts.items(), key=lambda item: (-item[1], item[0]))]


def unified_param_display_keys(
    pages: list[Any],
    session_variables: dict[str, str],
    *,
    active_page_names: set[str] | None = None,
    page_scoped_variables: set[str] | list[str] | tuple[str, ...] | None = None,
) -> list[str]:
    scoped = page_scoped_key_set(page_scoped_variables)
    ordered = discover_param_keys_by_frequency(pages, active_page_names=active_page_names)
    seen = set(ordered)
    extras = sorted(
        key
        for key in session_variables
        if key not in seen
        and key not in _BUILTIN_TEMPLATE_KEYS
        and not is_ephemeral_query_key(key)
        and key.lower() not in scoped
    )
    global_ordered = [key for key in ordered if key.lower() not in scoped]
    return global_ordered + extras


def resolve_values_for_page(page: Any, session_values: dict[str, str]) -> dict[str, str]:
    values = dict(session_values)
    if bool(getattr(page, "use_custom_variables", False)):
        for key, value in dict(getattr(page, "url_variables", {}) or {}).items():
            text = str(value).strip()
            if text:
                values[key] = text
    return values


def discover_template_param_keys(
    pages: list[Any],
    *,
    active_page_names: set[str] | None = None,
    limit: int = 6,
) -> list[str]:
    keys = discover_param_keys_by_frequency(pages, active_page_names=active_page_names)
    return keys[:limit]


def template_placeholders(template: str) -> set[str]:
    return set(_PLACEHOLDER_RE.findall(sanitize_url_template(template) or ""))


def literal_query_from_template(template: str) -> dict[str, str]:
    if not template:
        return {}
    parsed = urlparse(sanitize_url_template(template).strip())
    literals: dict[str, str] = {}
    for key, value in parse_qsl(parsed.query, keep_blank_values=True):
        if _PLACEHOLDER_RE.search(value):
            continue
        literals[key] = value
    return literals


def page_matches_browser_url(
    page: Any,
    browser_url: str,
    *,
    session_values: dict[str, str] | None = None,
) -> bool:
    normalized = _normalize_full_url(browser_url)
    template = _effective_url_template(page, session_values)
    if not template:
        legacy_url = str(getattr(page, "url", "") or "").strip()
        if legacy_url and _normalize_full_url(legacy_url) == normalized:
            return True
        return False

    browser_path = url_path_key(normalized)
    template_path = url_path_key(template)
    if browser_path != template_path:
        return False

    literals = literal_query_from_template(template)
    browser_params = parse_query_params(normalized)
    for key, expected in literals.items():
        if browser_params.get(key) != expected:
            return False
    return True


def merge_session_url_values(
    *,
    base_url: str = "",
    gameid: str = "",
    teamid: str = "",
    periodid: str = "",
    input_sheet: str = "",
    output_sheet: str = "",
    excel_path: str = "",
    out_excel_path: str = "",
    variables: dict[str, str] | None = None,
) -> dict[str, str]:
    merged = dict(variables or {})
    builtins = {
        "base_url": base_url.rstrip("/"),
        "gameid": gameid,
        "teamid": teamid,
        "periodid": periodid,
        "input_sheet": input_sheet,
        "output_sheet": output_sheet,
        "excel_path": excel_path,
        "out_excel_path": out_excel_path,
    }
    for key, value in builtins.items():
        if value:
            merged[key] = value
        elif key not in merged:
            merged[key] = value
    if "base_url" not in merged or not merged["base_url"]:
        merged["base_url"] = base_url.rstrip("/")
    return merged


def render_url_template(template: str, values: dict[str, str]) -> str:
    if not template.strip():
        raise ValueError("URL 模板为空")
    template = sanitize_url_template(template)
    try:
        return template.format_map(values)
    except KeyError as exc:
        missing = exc.args[0]
        raise RuntimeError(f"URL 模板缺少变量：{missing}") from exc


def resolve_page_url_from_values(page: Any, values: dict[str, str]) -> str:
    merged = resolve_values_for_page(page, values)
    template = str(getattr(page, "url_template", "") or "").strip()
    if template:
        return render_url_template(template, merged)
    legacy_url = str(getattr(page, "url", "") or "").strip()
    if legacy_url:
        return legacy_url
    part = str(getattr(page, "part", "") or "").strip()
    if part:
        from .bizwar_web import BizwarContext

        ctx = BizwarContext(
            base_url=merged.get("base_url", "").rstrip("/"),
            gameid=merged.get("gameid", ""),
            teamid=merged.get("teamid", ""),
            periodid=merged.get("periodid", ""),
        )
        return ctx.decision_url(part)
    base = merged.get("base_url", "").rstrip("/")
    return f"{base}/" if base else "/"


def migrate_project_pages(pages: list[Any], session_values: dict[str, str] | None = None) -> list[Any]:
    from dataclasses import replace

    migrated: list[Any] = []
    for page in pages:
        url = str(getattr(page, "url", "") or "").strip()
        template = str(getattr(page, "url_template", "") or "").strip()
        if template:
            item = replace(page, url="") if url else page
        elif url:
            template_text, _ = full_url_to_template(
                url,
                sibling_pages=migrated,
                session_values=session_values,
            )
            part = literal_query_from_template(template_text).get("part", "")
            page_key = str(getattr(page, "page_key", "") or "").strip() or part or getattr(page, "name", "")
            item = replace(
                page,
                url="",
                url_template=template_text,
                part=str(getattr(page, "part", "") or part),
                page_key=page_key,
            )
        else:
            item = page
        template_text = sanitize_url_template(str(getattr(item, "url_template", "") or ""))
        if template_text != getattr(item, "url_template", ""):
            item = replace(item, url_template=template_text)
        migrated.append(item)
    return migrated


def full_url_to_template(
    url: str,
    *,
    sibling_pages: list[Any] | None = None,
    session_values: dict[str, str] | None = None,
    page_scoped_variables: set[str] | list[str] | tuple[str, ...] | None = None,
) -> tuple[str, dict[str, str]]:
    parsed = urlparse(url.strip())
    params = {key: value for key, value in parse_qsl(parsed.query, keep_blank_values=True)}
    literal_keys = _literal_keys_for_path(
        params,
        path=url_path_key(url),
        sibling_pages=sibling_pages or [],
        session_values=session_values,
        page_scoped_variables=page_scoped_variables,
    )
    extracted: dict[str, str] = {}
    query_pairs: list[tuple[str, str]] = []
    for key, value in params.items():
        if is_ephemeral_query_key(key):
            continue
        if key in literal_keys:
            query_pairs.append((key, value))
        else:
            extracted[key] = value
            query_pairs.append((key, f"{{{key}}}"))
    query = _encode_query_pairs(query_pairs)
    path = parsed.path or "/"
    template = urlunparse((parsed.scheme, parsed.netloc, path, "", query, ""))
    return template, extracted


def unique_page_name(pages: list[Any], name: str) -> str:
    return _unique_page_name(pages, name)


def validate_template_variables(template: str, values: dict[str, str]) -> list[str]:
    missing: list[str] = []
    for key in sorted(template_placeholders(template)):
        if key in _BUILTIN_TEMPLATE_KEYS or is_ephemeral_query_key(key):
            continue
        if not str(values.get(key, "")).strip():
            missing.append(key)
    return missing


def validate_project_url_templates(
    pages: list[Any],
    session_values: dict[str, str],
    *,
    active_page_names: set[str] | None = None,
) -> list[str]:
    errors: list[str] = []
    for page in pages:
        if not getattr(page, "enabled", True):
            continue
        name = getattr(page, "name", "?")
        if active_page_names is not None and name not in active_page_names:
            continue
        template = sanitize_url_template(str(getattr(page, "url_template", "") or "").strip())
        if not template:
            continue
        page_values = resolve_values_for_page(page, session_values)
        for key in validate_template_variables(template, page_values):
            errors.append(f"页面 {name} 的 URL 模板缺少参数：{key}")
    return errors


def sync_session_game_aliases(session: Any) -> Any:
    from dataclasses import replace

    variables = dict(getattr(session, "variables", {}) or {})
    gameid = str(getattr(session, "gameid", "") or "").strip()
    teamid = str(getattr(session, "teamid", "") or "").strip()
    periodid = str(getattr(session, "periodid", "") or "").strip()
    if gameid:
        variables.setdefault("gameid", gameid)
    elif variables.get("gameid"):
        gameid = variables["gameid"]
    if teamid:
        variables.setdefault("teamid", teamid)
    elif variables.get("teamid"):
        teamid = variables["teamid"]
    if periodid:
        variables.setdefault("periodid", periodid)
    elif variables.get("periodid"):
        periodid = variables["periodid"]
    return replace(session, gameid=gameid, teamid=teamid, periodid=periodid, variables=variables)


def apply_variable_updates(
    session: Any,
    updates: dict[str, str],
    *,
    page_scoped_variables: set[str] | list[str] | tuple[str, ...] | None = None,
) -> Any:
    from dataclasses import replace

    scoped = page_scoped_key_set(page_scoped_variables)
    filtered = {
        key: value
        for key, value in updates.items()
        if key.lower() not in scoped
    }
    if not filtered:
        return session
    variables = dict(getattr(session, "variables", {}) or {})
    gameid = str(getattr(session, "gameid", "") or "")
    teamid = str(getattr(session, "teamid", "") or "")
    periodid = str(getattr(session, "periodid", "") or "")
    for key, value in filtered.items():
        variables[key] = value
        if key == "gameid":
            gameid = value
        elif key == "teamid":
            teamid = value
        elif key == "periodid":
            periodid = value
    for key in scoped:
        variables.pop(key, None)
    return replace(session, gameid=gameid, teamid=teamid, periodid=periodid, variables=variables)


def derive_page_submit_from_flow(page: Any, flow_steps: list[Any]) -> Any:
    from dataclasses import replace

    if not flow_steps:
        return page
    click_steps = [step for step in flow_steps if getattr(step, "step_type", "") == "click" and getattr(step, "enabled", True)]
    if not click_steps:
        return page
    last = sorted(click_steps, key=lambda item: getattr(item, "order", 0))[-1]
    selector = str(getattr(last, "selector", "") or "").strip()
    label = str(getattr(last, "label", "") or "").strip()
    if selector:
        return replace(
            page,
            submit_mode="selector",
            submit_selector=selector,
            submit=label or getattr(page, "submit", ""),
        )
    if label:
        return replace(page, submit_mode="text", submit=label)
    return page


def pages_with_bindings(project: Any) -> list[Any]:
    active_names = set()
    active_names.update(project.import_page_names())
    active_names.update(project.export_page_names())
    return [page for page in project.pages if page.name in active_names]


def _literal_keys_for_path(
    params: dict[str, str],
    *,
    path: str,
    sibling_pages: list[Any],
    session_values: dict[str, str] | None,
    page_scoped_variables: set[str] | list[str] | tuple[str, ...] | None = None,
) -> set[str]:
    literal_keys: set[str] = set()
    scoped = page_scoped_key_set(page_scoped_variables)
    sibling_literals: list[dict[str, str]] = []
    for page in sibling_pages:
        template = _effective_url_template(page, session_values)
        if url_path_key(template) != path:
            continue
        sibling_literals.append(literal_query_from_template(template))

    for key in params:
        if key.lower() in scoped:
            literal_keys.add(key)
            continue
        pinned = [item.get(key) for item in sibling_literals if key in item]
        if pinned:
            literal_keys.add(key)
            continue
        values = {item.get(key) for item in sibling_literals if key in item}
        if len(values) > 1:
            literal_keys.add(key)
            continue
        if values and next(iter(values)) != params.get(key):
            literal_keys.add(key)

    if not sibling_literals:
        for key in params:
            lowered = key.lower()
            if lowered in ROUTE_QUERY_KEY_NAMES or lowered in STATIC_QUERY_KEY_NAMES:
                literal_keys.add(key)
    return literal_keys


def _effective_url_template(page: Any, session_values: dict[str, str] | None) -> str:
    template = sanitize_url_template(str(getattr(page, "url_template", "") or "").strip())
    if template:
        return template
    legacy_url = str(getattr(page, "url", "") or "").strip()
    if legacy_url:
        converted, _ = full_url_to_template(legacy_url, session_values=session_values)
        return converted
    part = str(getattr(page, "part", "") or "").strip()
    if part and session_values:
        base = session_values.get("base_url", "").rstrip("/")
        pairs = [
            ("gameid", "{gameid}"),
            ("mode", "old"),
            ("part", part),
            ("periodid", "{periodid}"),
            ("teamid", "{teamid}"),
            ("type", "raw"),
        ]
        return f"{base}/games/decision?{_encode_query_pairs(pairs)}"
    return ""


def collect_variable_updates(
    browser_url: str,
    session_values: dict[str, str] | None,
    *,
    extracted: dict[str, str] | None = None,
    page_scoped_variables: set[str] | list[str] | tuple[str, ...] | None = None,
) -> tuple[dict[str, str], list[str], dict[str, str]]:
    params = extracted or parse_query_params(browser_url)
    scoped = page_scoped_key_set(page_scoped_variables)
    current = dict(session_values or {})
    updates: dict[str, str] = {}
    conflicts: dict[str, str] = {}
    diffs: list[str] = []
    for key, value in params.items():
        if key in _BUILTIN_TEMPLATE_KEYS or is_ephemeral_query_key(key):
            continue
        if key.lower() in scoped:
            continue
        previous = current.get(key, "")
        if not previous:
            updates[key] = value
        elif previous != value:
            diffs.append(f"{key}: {previous} → {value}")
            conflicts[key] = value
    return updates, diffs, conflicts


def reject_local_file_url(url: str) -> str:
    return _reject_local_file_url(url)


def _encode_query_pairs(pairs: list[tuple[str, str]]) -> str:
    encoded: list[str] = []
    for key, value in pairs:
        if value.startswith("{") and value.endswith("}"):
            encoded.append(f"{quote(key, safe='')}={value}")
        else:
            encoded.append(f"{quote(key, safe='')}={quote(value, safe='')}")
    return "&".join(encoded)


def _normalize_full_url(url: str) -> str:
    parsed = urlparse(url.strip())
    path = parsed.path.rstrip("/") or "/"
    normalized = f"{parsed.scheme}://{parsed.netloc}{path}"
    if parsed.query:
        normalized += f"?{parsed.query}"
    return normalized


def _reject_local_file_url(url: str) -> str:
    parsed = urlparse(url.strip())
    if parsed.scheme.lower() == "file":
        raise ValueError("点选和页面打开仅支持 live 业务站 URL，不支持 file:// 本地 HTML")
    return url


def _unique_page_name(pages: list[Any], name: str) -> str:
    existing = {getattr(page, "name", "") for page in pages}
    if name not in existing:
        return name
    index = 2
    while f"{name} ({index})" in existing:
        index += 1
    return f"{name} ({index})"


def _slug_from_path(url: str) -> str:
    path = urlparse(url).path.strip("/")
    if not path:
        return "page"
    return path.split("/")[-1][:40]
