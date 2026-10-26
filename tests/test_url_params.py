from __future__ import annotations

import unittest

from src.bizwar_config import load_import_config, load_session
from src.config_model import PageConfig, ProjectConfig, project_from_legacy
from src.config_store import load_project
from src.page_urls import find_or_create_page_from_browser, resolve_page_url
from src.url_params import (
    collect_variable_updates,
    full_url_to_template,
    literal_query_from_template,
    migrate_project_pages,
    page_matches_browser_url,
    render_url_template,
    resolve_values_for_page,
    sanitize_url_template,
    unified_param_display_keys,
)


class UrlParamsTests(unittest.TestCase):
    def test_retry_param_is_not_template_variable(self) -> None:
        url = (
            "https://www.bizwar.cn/games/decision?"
            "gameid=105209&mode=old&periodid=1015385&retry=1&teamid=1044110&type=raw"
        )
        template, extracted = full_url_to_template(url)
        self.assertNotIn("retry", template)
        self.assertNotIn("{retry}", template)
        self.assertNotIn("retry", extracted)

    def test_sanitize_removes_retry_placeholder(self) -> None:
        raw = (
            "https://www.bizwar.cn/games/decision?"
            "gameid={gameid}&mode=old&periodid={periodid}&retry={retry}&teamid={teamid}&type=raw"
        )
        cleaned = sanitize_url_template(raw)
        self.assertNotIn("retry", cleaned)
        self.assertNotIn("{retry}", cleaned)

    def test_full_url_to_template_keeps_route_literals(self) -> None:
        url = (
            "https://www.bizwar.cn/games/decision?"
            "gameid=105209&mode=old&part=urgent&periodid=1015385&teamid=1044110&type=raw"
        )
        template, extracted = full_url_to_template(url)
        self.assertIn("part=urgent", template)
        self.assertIn("{gameid}", template)
        self.assertIn("{periodid}", template)
        self.assertEqual(extracted["gameid"], "105209")
        self.assertEqual(extracted["periodid"], "1015385")

    def test_same_part_different_period_matches(self) -> None:
        template, _ = full_url_to_template(
            "https://www.bizwar.cn/games/decision?gameid=105209&mode=old&part=urgent&periodid=1015385&teamid=1044110&type=raw"
        )
        page = PageConfig(name="紧急借款", url_template=template, page_key="urgent", part="urgent")
        other_period = (
            "https://www.bizwar.cn/games/decision?"
            "gameid=105209&mode=old&part=urgent&periodid=1015386&teamid=1044110&type=raw"
        )
        self.assertTrue(page_matches_browser_url(page, other_period))

    def test_different_part_does_not_match(self) -> None:
        urgent_template, _ = full_url_to_template(
            "https://www.bizwar.cn/games/decision?gameid=105209&mode=old&part=urgent&periodid=1015385&teamid=1044110&type=raw"
        )
        page = PageConfig(name="紧急借款", url_template=urgent_template, part="urgent")
        financing_url = (
            "https://www.bizwar.cn/games/decision?"
            "gameid=105209&mode=old&part=financing&periodid=1015385&teamid=1044110&type=raw"
        )
        self.assertFalse(page_matches_browser_url(page, financing_url))

    def test_find_or_create_reuses_page_when_period_changes(self) -> None:
        session_values = {
            "base_url": "https://www.bizwar.cn",
            "gameid": "105209",
            "teamid": "1044110",
            "periodid": "1015385",
            "mode": "old",
            "type": "raw",
        }
        url1 = (
            "https://www.bizwar.cn/games/decision?"
            "gameid=105209&mode=old&part=urgent&periodid=1015385&teamid=1044110&type=raw"
        )
        first = find_or_create_page_from_browser([], url1, "紧急借款", session_values=session_values)
        self.assertEqual(len(first.pages), 1)
        url2 = (
            "https://www.bizwar.cn/games/decision?"
            "gameid=105209&mode=old&part=urgent&periodid=1015386&teamid=1044110&type=raw"
        )
        second = find_or_create_page_from_browser(first.pages, url2, "紧急借款", session_values=session_values)
        self.assertEqual(len(second.pages), 1)
        self.assertEqual(second.page.name, first.page.name)
        self.assertIn("periodid", second.variable_conflicts)

    def test_find_or_create_attaches_url_to_preferred_placeholder_page(self) -> None:
        session_values = {
            "base_url": "https://www.bizwar.cn",
            "gameid": "105209",
            "teamid": "1044110",
            "periodid": "1015385",
        }
        placeholder = PageConfig(name="公共报表", order=1)
        browser_url = (
            "https://www.bizwar.cn/games/public_report?"
            "gameid=105209&teamid=1044110"
        )
        result = find_or_create_page_from_browser(
            [placeholder],
            browser_url,
            "BizWar 企业经营决策模拟",
            preferred_page_name="公共报表",
            session_values=session_values,
        )
        self.assertEqual(len(result.pages), 1)
        self.assertEqual(result.page.name, "公共报表")
        self.assertIn("public_report", result.page.url_template)

    def test_find_or_create_moves_url_from_duplicate_to_preferred_page(self) -> None:
        session_values = {
            "base_url": "https://www.bizwar.cn",
            "gameid": "105209",
            "teamid": "1044110",
            "periodid": "1015385",
        }
        placeholder = PageConfig(name="公共报表", order=1)
        duplicate = PageConfig(
            name="BizWar 企业经营决策模拟",
            order=2,
            url_template=(
                "https://www.bizwar.cn/games/public_report?"
                "gameid={gameid}&teamid={teamid}"
            ),
            page_key="public_report",
        )
        browser_url = (
            "https://www.bizwar.cn/games/public_report?"
            "gameid=105209&teamid=1044110"
        )
        result = find_or_create_page_from_browser(
            [placeholder, duplicate],
            browser_url,
            "BizWar 企业经营决策模拟",
            preferred_page_name="公共报表",
            session_values=session_values,
        )
        self.assertEqual(len(result.pages), 1)
        self.assertEqual(result.page.name, "公共报表")
        self.assertIn("public_report", result.page.url_template)

    def test_migrate_legacy_import_yaml(self) -> None:
        session = load_session("config/session.yaml")
        import_pages = load_import_config("config/import.yaml", input_sheet=session.input_sheet)
        project = project_from_legacy(session, import_pages, []).normalized()
        self.assertTrue(all(not page.url for page in project.pages))
        self.assertTrue(all(page.url_template for page in project.pages))
        values = project._session_url_values()
        for page in project.pages:
            url = resolve_page_url(
                page,
                base_url=session.base_url,
                gameid=values.get("gameid", ""),
                teamid=values.get("teamid", ""),
                periodid=values.get("periodid", ""),
                variables=session.variables,
            )
            self.assertIn("bizwar.cn", url)

    def test_render_url_template(self) -> None:
        rendered = render_url_template(
            "{base_url}/games/welcome?gameid={gameid}&teamid={teamid}",
            {"base_url": "https://www.bizwar.cn", "gameid": "105015", "teamid": "1044110"},
        )
        self.assertEqual(rendered, "https://www.bizwar.cn/games/welcome?gameid=105015&teamid=1044110")

    def test_literal_query_from_template(self) -> None:
        template = (
            "https://www.bizwar.cn/games/decision?"
            "gameid={gameid}&mode=old&part=urgent&periodid={periodid}&teamid={teamid}&type=raw"
        )
        self.assertEqual(literal_query_from_template(template)["part"], "urgent")
        self.assertEqual(literal_query_from_template(template)["mode"], "old")

    def test_unified_param_display_keys_sorted_by_frequency(self) -> None:
        pages = [
            PageConfig(
                name="A",
                url_template="https://x.test/a?gameid={gameid}&teamid={teamid}&periodid={periodid}",
            ),
            PageConfig(
                name="B",
                url_template="https://x.test/b?gameid={gameid}&periodid={periodid}",
            ),
        ]
        keys = unified_param_display_keys(pages, {"mode": "old", "gameid": "1"})
        self.assertEqual(keys.index("gameid"), 0)
        self.assertEqual(keys.index("periodid"), 1)
        self.assertEqual(keys.index("teamid"), 2)
        self.assertIn("mode", keys)

    def test_page_override_takes_priority(self) -> None:
        session_values = {"gameid": "100", "teamid": "200", "periodid": "300", "base_url": "https://x.test"}
        page = PageConfig(
            name="P",
            url_template="https://x.test/p?gameid={gameid}&teamid={teamid}",
            use_custom_variables=True,
            url_variables={"teamid": "999"},
        )
        merged = resolve_values_for_page(page, session_values)
        self.assertEqual(merged["gameid"], "100")
        self.assertEqual(merged["teamid"], "999")

    def test_collect_variable_updates_splits_conflicts(self) -> None:
        updates, diffs, conflicts = collect_variable_updates(
            "https://x.test?gameid=2&teamid=3",
            {"gameid": "1", "periodid": ""},
        )
        self.assertEqual(updates, {"teamid": "3"})
        self.assertEqual(conflicts, {"gameid": "2"})
        self.assertEqual(len(diffs), 1)
        self.assertIn("gameid", diffs[0])


if __name__ == "__main__":
    unittest.main()
