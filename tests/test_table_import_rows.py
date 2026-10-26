from __future__ import annotations

import unittest

from src.bizwar_excel import ExcelBook, _row_is_table_header
from src.bizwar_web import (
    _TABLE_SINGLE_COL_DATA_START_SCRIPT,
    _is_checkbox_scalar,
    _map_row_values_to_editor_cols,
    _snap_anchor_for_single_column_import,
    _truthy_value,
    _values_look_like_checkbox_flags,
    fill_field_locator,
)


_RD_DECISION_TABLE_HTML = """
<!doctype html><html><body>
<table>
  <tr><th colspan="7">产品研发</th></tr>
  <tr>
    <td>产品</td><td>研发期数</td><td>每期研发费</td><td>快速研发费</td>
    <td>研发状态</td><td>研发决策</td><td>本期研发费</td>
  </tr>
  <tr>
    <td>普通手机</td><td>0</td><td>0.00</td><td>-</td><td>完成研发</td>
    <input type="hidden" value="1" />
    <td><span></span></td><td>0.00</td>
  </tr>
  <tr>
    <td>智能手机</td><td>1</td><td>100000</td><td>-</td><td>未研发</td>
    <input type="hidden" value="0" />
    <td><select id="s2"><option value="0" selected>不操作</option>
      <option value="1">开始研发</option></select></td><td>0.00</td>
  </tr>
  <tr>
    <td>3G手机</td><td>2</td><td>100000</td><td>400000</td><td>未研发</td>
    <input type="hidden" value="0" />
    <td><select id="s3"><option value="0" selected>不操作</option>
      <option value="1">开始研发</option>
      <option value="2">快速研发</option></select></td><td>0.00</td>
  </tr>
  <tr>
    <td>4G手机</td><td>3</td><td>100000</td><td>900000</td><td>未研发</td>
    <input type="hidden" value="0" />
    <td><select id="s4"><option value="0" selected>不操作</option>
      <option value="1">开始研发</option>
      <option value="2">快速研发</option></select></td><td>0.00</td>
  </tr>
</table>
</body></html>
"""

# Summary text input shares column 6 with checkboxes below (辞退工人 vs 配置工人).
_WORKER_CHECKBOX_TABLE_HTML = """
<!doctype html><html><body>
<table>
  <tr><th colspan="6">用工管理</th></tr>
  <tr>
    <td>上期工人</td><td>50</td><td>招聘工人</td>
    <td><input id="hire" type="text" value="25"></td>
    <td>辞退工人</td>
    <td><input id="release" type="text" value="0"></td>
  </tr>
  <tr>
    <td>可用工人</td><td>75</td><td>排班工人</td><td>35</td><td>待岗工人</td><td>40</td>
  </tr>
  <tr><th colspan="6">厂房1 自有</th></tr>
  <tr>
    <td>序号</td><td>状态</td><td>类型</td><td>上期生产</td><td>需要工人</td><td>配置工人</td>
  </tr>
  <tr>
    <td>1</td><td>自有</td><td>半自动</td><td>普通手机</td><td>10</td>
    <td><span>
      <input name="decision[machine_workers_1]" type="hidden" value="0">
      <input id="cb1" name="decision[machine_workers_1]" type="checkbox" value="1">
    </span></td>
  </tr>
  <tr>
    <td>2</td><td>自有</td><td>半自动</td><td>普通手机</td><td>10</td>
    <td><span>
      <input name="decision[machine_workers_2]" type="hidden" value="0">
      <input id="cb2" name="decision[machine_workers_2]" type="checkbox" value="1">
    </span></td>
  </tr>
  <tr>
    <td>3</td><td>自有</td><td>半自动</td><td>普通手机</td><td>10</td>
    <td><span>
      <input name="decision[machine_workers_3]" type="hidden" value="0">
      <input id="cb3" name="decision[machine_workers_3]" type="checkbox" value="1">
    </span></td>
  </tr>
  <tr>
    <td>4</td><td>自有</td><td>半自动</td><td>普通手机</td><td>10</td>
    <td><span>
      <input name="decision[machine_workers_4]" type="hidden" value="0">
      <input id="cb4" name="decision[machine_workers_4]" type="checkbox" value="1">
    </span></td>
  </tr>
  <tr>
    <td>5</td><td>自有</td><td>半自动</td><td>普通手机</td><td>10</td>
    <td><span>
      <input name="decision[machine_workers_5]" type="hidden" value="0">
      <input id="cb5" name="decision[machine_workers_5]" type="checkbox" value="1">
    </span></td>
  </tr>
  <tr><th colspan="6">厂房2 租赁</th></tr>
  <tr>
    <td>序号</td><td>状态</td><td>类型</td><td>上期生产</td><td>需要工人</td><td>配置工人</td>
  </tr>
  <tr>
    <td>6</td><td>租赁</td><td>半自动</td><td></td><td>10</td>
    <td><span>
      <input name="decision[machine_workers_6]" type="hidden" value="0">
      <input id="cb6" name="decision[machine_workers_6]" type="checkbox" value="1">
    </span></td>
  </tr>
</table>
</body></html>
"""


def _launch_chromium(p):
    """Launch Chromium even when sandbox cache points at a missing headless_shell."""
    import os
    from pathlib import Path

    candidates = []
    local = Path(os.environ.get("LOCALAPPDATA", "")) / "ms-playwright"
    for pattern in ("chromium-*/chrome-win64/chrome.exe", "chromium_headless_shell-*/chrome-headless-shell-win64/chrome-headless-shell.exe"):
        candidates.extend(sorted(local.glob(pattern), reverse=True))
    exe = next((c for c in candidates if c.exists()), None)
    if exe is not None:
        return p.chromium.launch(headless=True, executable_path=str(exe))
    return p.chromium.launch(headless=True)


class TableImportRowsTests(unittest.TestCase):
    def test_drission_convert_does_not_assign_this(self) -> None:
        from src.web_driver import _convert_playwright_arrow_js

        js = _convert_playwright_arrow_js(
            _TABLE_SINGLE_COL_DATA_START_SCRIPT,
            ({"col": 3, "fromRow": 2},),
            element_context=True,
        )
        self.assertNotIn("this =", js)
        self.assertIn("tableRoot = this", js)
        self.assertIn("tableRoot = owner", js)

    def test_row_is_table_header_detects_column_titles(self) -> None:
        self.assertTrue(_row_is_table_header(["决策"]))
        self.assertFalse(_row_is_table_header([0]))
        self.assertFalse(_row_is_table_header([11]))

    def test_row_is_table_header_skips_worker_summary_and_checkbox_headers(self) -> None:
        self.assertTrue(_row_is_table_header([50, "待岗工人", 0]))
        self.assertTrue(_row_is_table_header(["上期生产", "需要工人", "配置工人"]))
        self.assertFalse(_row_is_table_header([25, "辞退工人", None]))
        self.assertFalse(_row_is_table_header(["普通手机", 10, 1]))

    def test_read_table_skipping_blank_rows_skips_section_and_header_rows(self) -> None:
        book = ExcelBook("dataSources/2025年全新bizwar自用表格.xlsx")
        values = book.read_table_skipping_blank_rows(
            sheet="运营",
            start_cell="G97",
            max_rows=10,
            max_cols=1,
        )
        self.assertEqual(len(values), 10)
        self.assertEqual(values[0][0], 0)
        self.assertEqual(values[5][0], 11)

    def test_read_table_keeps_contiguous_excel_rows_for_strict_alignment(self) -> None:
        book = ExcelBook("dataSources/2025年全新bizwar自用表格.xlsx")
        values = book.read_table(
            sheet="运营",
            start_cell="F143",
            max_rows=6,
            max_cols=1,
        )
        self.assertEqual(len(values), 6)
        # 厂房1 配置工人: five 1s then blank before next section header.
        self.assertEqual([row[0] for row in values], [1, 1, 1, 1, 1, None])

    def test_read_table_three_columns_from_worker_start(self) -> None:
        book = ExcelBook("dataSources/2025年全新bizwar自用表格.xlsx")
        values = book.read_table(
            sheet="运营",
            start_cell="D139",
            max_rows=5,
            max_cols=3,
        )
        self.assertEqual(values[0][0], 25)
        self.assertEqual(values[3][1], "需要工人")
        self.assertEqual(values[3][2], "配置工人")
        self.assertEqual(values[4][2], 1)

    def test_read_table_keeps_trailing_blank_rows_when_max_rows_set(self) -> None:
        import os
        import tempfile
        from contextlib import suppress

        from openpyxl import Workbook

        from src.bizwar_excel import ExcelBook

        handle = tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False)
        handle.close()
        path = handle.name
        try:
            wb = Workbook()
            ws = wb.active
            ws.title = "运营"
            ws["F1"] = None
            ws["G1"] = None
            ws["H1"] = 100
            wb.save(path)
            book = ExcelBook(path)
            values = book.read_table(sheet="运营", start_cell="F1", max_rows=3, max_cols=3)
            self.assertEqual(len(values), 3)
            self.assertEqual(values[0][2], 100)
            self.assertEqual(values[1], [None, None, None])
            self.assertEqual(values[2], [None, None, None])
        finally:
            with suppress(OSError):
                os.remove(path)

    def test_map_row_values_right_aligns_to_sparse_editors(self) -> None:
        pairs = _map_row_values_to_editor_cols(["普通手机", 10, 1], [6])
        self.assertEqual(pairs, [(6, 1)])

    def test_checkbox_scalar_accepts_zero_and_one(self) -> None:
        self.assertTrue(_is_checkbox_scalar(0))
        self.assertTrue(_is_checkbox_scalar(1))
        self.assertTrue(_is_checkbox_scalar("0"))
        self.assertTrue(_is_checkbox_scalar("1"))
        self.assertFalse(_is_checkbox_scalar("普通手机"))

    def test_values_look_like_checkbox_flags(self) -> None:
        self.assertTrue(_values_look_like_checkbox_flags([[1], [0], [1]]))
        self.assertTrue(
            _values_look_like_checkbox_flags([[0], [1], ["配置工人"], [0], [None], [1]])
        )
        self.assertFalse(_values_look_like_checkbox_flags([[1], ["普通手机"], ["半自动"]]))

    def test_truthy_value_for_checkbox_and_radio(self) -> None:
        self.assertTrue(_truthy_value(1))
        self.assertTrue(_truthy_value("1"))
        self.assertTrue(_truthy_value("是"))
        self.assertTrue(_truthy_value("√"))
        self.assertFalse(_truthy_value(0))
        self.assertFalse(_truthy_value("0"))
        self.assertFalse(_truthy_value("否"))
        self.assertFalse(_truthy_value(None))
        self.assertFalse(_truthy_value(""))

    def test_rd_decision_snap_keeps_leading_empty_select_row(self) -> None:
        """Excel 0100 at first 研发决策 row: skip 完成研发, write three selects as 100."""
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = _launch_chromium(p)
            page = browser.new_page()
            page.set_content(_RD_DECISION_TABLE_HTML)
            table = page.locator("table").first
            start = table.evaluate(
                _TABLE_SINGLE_COL_DATA_START_SCRIPT, {"col": 6, "fromRow": 4}
            )
            self.assertEqual(start, {"row": 3, "col": 6})
            for anchor in ((1, 1), (3, 6), (4, 6)):
                self.assertEqual(
                    _snap_anchor_for_single_column_import(
                        table, anchor[0], anchor[1], column_count=1
                    ),
                    (3, 6),
                )
            for offset, value in enumerate([0, 1, 0, 0]):
                cell = page.locator("table tr").nth(2 + offset).locator("td, th").nth(5)
                try:
                    fill_field_locator(cell, value)
                except RuntimeError:
                    self.assertEqual(offset, 0)
            self.assertEqual(page.locator("#s2").input_value(), "1")
            self.assertEqual(page.locator("#s3").input_value(), "0")
            self.assertEqual(page.locator("#s4").input_value(), "0")
            browser.close()

    def test_worker_checkbox_snap_ignores_summary_text_in_same_column(self) -> None:
        """辞退工人 text shares col 6; 厂房1 five 1s must all check, not write release."""
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = _launch_chromium(p)
            page = browser.new_page()
            page.set_content(_WORKER_CHECKBOX_TABLE_HTML)
            table = page.locator("table").first
            for anchor in ((1, 1), (6, 6), (2, 6)):
                self.assertEqual(
                    _snap_anchor_for_single_column_import(
                        table, anchor[0], anchor[1], column_count=1
                    ),
                    (6, 6),
                    msg=f"anchor {anchor}",
                )
            # Excel factory1 block: 1×5 then blank + header then 0 for machine 6
            values = [[1], [1], [1], [1], [1], [None], ["配置工人"], [0]]
            anchor_row, anchor_col = 6, 6
            for row_offset, row_values in enumerate(values):
                value = row_values[0]
                if value is None or (isinstance(value, str) and not str(value).strip()):
                    continue
                cell = (
                    page.locator("table tr")
                    .nth(anchor_row + row_offset - 1)
                    .locator("td, th")
                    .nth(anchor_col - 1)
                )
                try:
                    fill_field_locator(cell, value)
                except RuntimeError:
                    self.assertEqual(value, "配置工人")
            self.assertEqual(page.locator("#release").input_value(), "0")
            for i in range(1, 6):
                self.assertTrue(
                    page.locator(f"#cb{i}").is_checked(), msg=f"cb{i} should be checked"
                )
            self.assertFalse(page.locator("#cb6").is_checked())
            browser.close()

    def test_schedule_two_column_snap_and_same_product_select(self) -> None:
        """生产排班: 2-col block snaps to 转产/加班; code 1 (原产) falls back to 不转产."""
        from playwright.sync_api import sync_playwright

        html = """
        <!doctype html><html><body><table>
          <tr><td colspan="7">生产排班</td></tr>
          <tr><td colspan="7">厂房1</td></tr>
          <tr>
            <td>序号</td><td>状态</td><td>类型</td><td>工人</td><td>原产</td><td>转产</td><td>加班</td>
          </tr>
          <tr>
            <td>1</td><td>自有</td><td>半</td><td></td><td>普通</td>
            <td><select id="s1"><option value="0" selected>不转产</option>
              <option value="2">智能手机</option><option value="3">3G手机</option></select></td>
            <td><span><input name="e1" type="hidden" value="0">
              <input id="c1" name="e1" type="checkbox" value="1"></span></td>
          </tr>
          <tr>
            <td>2</td><td>自有</td><td>半</td><td></td><td>普通</td>
            <td><select id="s2"><option value="0" selected>不转产</option>
              <option value="2">智能手机</option><option value="3">3G手机</option></select></td>
            <td><span><input name="e2" type="hidden" value="0">
              <input id="c2" name="e2" type="checkbox" value="1"></span></td>
          </tr>
        </table></body></html>
        """
        with sync_playwright() as p:
            browser = _launch_chromium(p)
            page = browser.new_page()
            page.set_content(html)
            table = page.locator("table").first
            self.assertEqual(
                _snap_anchor_for_single_column_import(
                    table, 1, 1, column_count=2
                ),
                (4, 6),
            )
            # Excel code 1 = 普通手机 = current 原产 → fallback to 0; overtime 1 checks box.
            fill_field_locator(page.locator("#s1"), 1)
            fill_field_locator(page.locator("#c1"), 1)
            fill_field_locator(page.locator("#s2"), 2)
            fill_field_locator(page.locator("#c2"), 0)
            self.assertEqual(page.locator("#s1").input_value(), "0")
            self.assertTrue(page.locator("#c1").is_checked())
            self.assertEqual(page.locator("#s2").input_value(), "2")
            self.assertFalse(page.locator("#c2").is_checked())
            browser.close()

    def test_write_table_data_batch_fills_select_checkbox_and_text(self) -> None:
        from playwright.sync_api import sync_playwright

        from src.bizwar_web import write_table_data

        html = """
        <!doctype html><html><body><table>
          <tr><td colspan="7">生产排班</td></tr>
          <tr><td colspan="7">厂房1</td></tr>
          <tr>
            <td>序号</td><td>状态</td><td>类型</td><td>工人</td><td>原产</td><td>转产</td><td>加班</td>
          </tr>
          <tr>
            <td>1</td><td>自有</td><td>半</td><td></td><td>普通</td>
            <td><select id="s1"><option value="0" selected>不转产</option>
              <option value="2">智能手机</option><option value="3">3G手机</option></select></td>
            <td><span><input name="e1" type="hidden" value="0">
              <input id="c1" name="e1" type="checkbox" value="1"></span></td>
          </tr>
          <tr>
            <td>2</td><td>自有</td><td>半</td><td></td><td>普通</td>
            <td><select id="s2"><option value="0" selected>不转产</option>
              <option value="2">智能手机</option><option value="3">3G手机</option></select></td>
            <td><span><input name="e2" type="hidden" value="0">
              <input id="c2" name="e2" type="checkbox" value="1"></span></td>
          </tr>
        </table></body></html>
        """
        with sync_playwright() as p:
            browser = _launch_chromium(p)
            page = browser.new_page()
            page.set_content(html)
            write_table_data(
                page,
                table_selector="table",
                anchor_row=1,
                anchor_col=1,
                values=[[1, 1], [2, 0]],
            )
            self.assertEqual(page.locator("#s1").input_value(), "0")
            self.assertTrue(page.locator("#c1").is_checked())
            self.assertEqual(page.locator("#s2").input_value(), "2")
            self.assertFalse(page.locator("#c2").is_checked())
            browser.close()

    def test_empty_excel_clears_numeric_default(self) -> None:
        """Excel blank must overwrite web defaults such as 最大接单量 2400."""
        from playwright.sync_api import sync_playwright

        from src.bizwar_web import write_table_data

        html = """
        <!doctype html><html><body><table>
          <tr><th>产品</th><th>市场</th><th>最大接单量</th></tr>
          <tr>
            <td>1</td><td>东部</td>
            <td><input id="q1" type="text" value="2400"></td>
          </tr>
          <tr>
            <td>1</td><td>南部</td>
            <td><input id="q2" type="text" value="2400"></td>
          </tr>
          <tr>
            <td>1</td><td>北部</td>
            <td><input id="q3" type="text" value="0"></td>
          </tr>
          <tr>
            <td>1</td><td>西部</td>
            <td><input id="q4" type="text" value="0"></td>
          </tr>
        </table></body></html>
        """
        with sync_playwright() as p:
            browser = _launch_chromium(p)
            page = browser.new_page()
            page.set_content(html)
            write_table_data(
                page,
                table_selector="table",
                anchor_row=1,
                anchor_col=1,
                values=[[None], [None], [0], [200]],
            )
            self.assertEqual(page.locator("#q1").input_value(), "")
            self.assertEqual(page.locator("#q2").input_value(), "")
            self.assertEqual(page.locator("#q3").input_value(), "0")
            self.assertEqual(page.locator("#q4").input_value(), "200")
            browser.close()

    def test_trailing_blank_excel_rows_still_clear_quote_defaults(self) -> None:
        """Last Excel rows with empty 报价 must still be read and overwrite web defaults."""
        from playwright.sync_api import sync_playwright

        from src.bizwar_web import write_table_data

        html = """
        <!doctype html><html><body><table>
          <tr><th>报价</th><th>广告</th><th>最大接单量</th></tr>
          <tr>
            <td><input id="p1" value="800"></td>
            <td><input id="a1" value="0"></td>
            <td><input id="q1" value="0"></td>
          </tr>
          <tr>
            <td><input id="p2" value="1200"></td>
            <td><input id="a2" value="0"></td>
            <td><input id="q2" value="0"></td>
          </tr>
          <tr>
            <td><input id="p3" value="1500"></td>
            <td><input id="a3" value="0"></td>
            <td><input id="q3" value="0"></td>
          </tr>
        </table></body></html>
        """
        with sync_playwright() as p:
            browser = _launch_chromium(p)
            page = browser.new_page()
            page.set_content(html)
            write_table_data(
                page,
                table_selector="table",
                anchor_row=1,
                anchor_col=1,
                values=[[None, None, 200], [None, None, None], [None, None, None]],
            )
            self.assertEqual(page.locator("#p1").input_value(), "")
            self.assertEqual(page.locator("#q1").input_value(), "200")
            self.assertEqual(page.locator("#p2").input_value(), "")
            self.assertEqual(page.locator("#p3").input_value(), "")
            browser.close()

    def test_expense_statement_snap_fallback_and_single_input_fill(self) -> None:
        """费用核算: Excel width may include 上期; must still fill 本期 inputs."""
        from playwright.sync_api import sync_playwright

        from src.bizwar_web import write_table_data

        html = """
        <!doctype html><html><body><table>
          <tr><th>核算项目</th><th>本期金额</th><th>上期金额</th></tr>
          <tr><td colspan="3">1.销售费用核算</td></tr>
          <tr>
            <td>广告费用</td>
            <td><input id="ad" type="text" value="0.0"></td>
            <td>6686.56</td>
          </tr>
          <tr>
            <td>经销商支持费用</td>
            <td><input id="sup" type="text" value="0.0"></td>
            <td>150000</td>
          </tr>
          <tr><td colspan="3">2.管理费用核算</td></tr>
          <tr>
            <td>行政管理费</td>
            <td><input id="oh" type="text" value="0.0"></td>
            <td>600000</td>
          </tr>
        </table></body></html>
        """
        with sync_playwright() as p:
            browser = _launch_chromium(p)
            page = browser.new_page()
            page.set_content(html)
            table = page.locator("table").first
            # Mimic inflated Excel width (本期 + 上期) that previously left snap at R1C1.
            self.assertEqual(
                _snap_anchor_for_single_column_import(table, 1, 1, column_count=2),
                (3, 2),
            )
            write_table_data(
                page,
                table_selector="table",
                anchor_row=1,
                anchor_col=1,
                # From snapped R3: 广告 / 经销商 / 管理费用 section / 行政管理费
                values=[[100], [200], [None], [300]],
            )
            self.assertEqual(page.locator("#ad").input_value(), "100")
            self.assertEqual(page.locator("#sup").input_value(), "200")
            self.assertEqual(page.locator("#oh").input_value(), "300")
            browser.close()

    def test_balance_colspan_and_tax_rowspan_visual_columns(self) -> None:
        """资产负债表 colspan / 税费 rowspan: write by visual column, not DOM cell index."""
        from playwright.sync_api import sync_playwright

        from src.bizwar_web import write_table_data

        html = """
        <!doctype html><html><body>
        <table class="bal">
          <tr>
            <th>资产</th><th>期末数</th><th>期初数</th>
            <th>负债</th><th>期末数</th><th>期初数</th>
          </tr>
          <tr><td colspan="3">流动资产</td><td colspan="3">流动负债</td></tr>
          <tr>
            <td>货币资金</td>
            <td><input id="cash" type="text" value="0"></td>
            <td>6250000</td>
            <td>短期借款</td>
            <td><input id="loan" type="text" value="0"></td>
            <td>0</td>
          </tr>
          <tr>
            <td colspan="3">固定资产</td>
            <td>非流动负债合计</td>
            <td><input id="ncl" type="text" value="0"></td>
            <td>0</td>
          </tr>
        </table>
        <table class="tax">
          <tr><th>项目</th><th>明细</th><th>本期数</th><th>上期数</th></tr>
          <tr>
            <td>所得税</td><td>无</td>
            <td><input id="it" type="text" value="0"></td><td>0</td>
          </tr>
          <tr>
            <td rowspan="2">增值税</td><td>销项税额</td>
            <td><input id="out" type="text" value="0"></td><td>1</td>
          </tr>
          <tr>
            <td>进项税额</td>
            <td><input id="inn" type="text" value="0"></td><td>2</td>
          </tr>
        </table>
        </body></html>
        """
        with sync_playwright() as p:
            browser = _launch_chromium(p)
            page = browser.new_page()
            page.set_content(html)
            # From snapped asset 期末 col: 期末,期初,负债名,负债期末
            write_table_data(
                page,
                table_selector="table.bal",
                anchor_row=1,
                anchor_col=1,
                values=[
                    [111, 6250000, "短期借款", 222],
                    [None, None, "非流动负债合计", 333],
                ],
            )
            self.assertEqual(page.locator("#cash").input_value(), "111")
            self.assertEqual(page.locator("#loan").input_value(), "222")
            self.assertEqual(page.locator("#ncl").input_value(), "333")

            write_table_data(
                page,
                table_selector="table.tax",
                anchor_row=1,
                anchor_col=1,
                values=[[10], [20], [30]],
            )
            self.assertEqual(page.locator("#it").input_value(), "10")
            self.assertEqual(page.locator("#out").input_value(), "20")
            self.assertEqual(page.locator("#inn").input_value(), "30")
            browser.close()

    def test_profit_statement_nested_table_fills_each_row(self) -> None:
        """Outer layout table wrapping 利润表 must not copy the first Excel value to every input."""
        from playwright.sync_api import sync_playwright

        from src.bizwar_web import write_table_data

        html = """
        <!doctype html><html><body>
        <script>
          function money(number) { return number.toFixed(2); }
          function sign_money(number) {
            if(number==''||number==' ')return 0.0;
            var toret = parseFloat(String(number).replace(/,/g,''));
            if(isNaN(toret))toret=0;
            return toret;
          }
          function cal_cash() {
            var val=0;
            val=sign_money(document.getElementById('decision_state___revenue').value);
            document.getElementById('decision_state___revenue').value=money(val);
            val=sign_money(document.getElementById('decision_state___direct_cost').value);
            document.getElementById('decision_state___direct_cost').value=money(val);
            val=sign_money(document.getElementById('decision_state___sale_expense').value);
            document.getElementById('decision_state___sale_expense').value=money(val);
          }
        </script>
        <form>
          <table id="layout">
            <tr>
              <td><table><tr><td>18</td><td>利润表</td></tr></table></td>
              <td>
                <table id="profit">
                  <tr><th>项目</th><th>行次</th><th>本期金额</th><th>上期金额</th></tr>
                  <tr>
                    <td>一、主营业务收入</td><td>1</td>
                    <td><input id="decision_state___revenue" type="text" value="0.0"></td>
                    <td>1,292,400.00</td>
                  </tr>
                  <tr>
                    <td>减：主营业务成本</td><td>2</td>
                    <td><input id="decision_state___direct_cost" type="text" value="0.0"></td>
                    <td>915,875.00</td>
                  </tr>
                  <tr><td>减：税金及附加</td><td>3</td><td>0.00</td><td>0.00</td></tr>
                  <tr>
                    <td>减：销售费用</td><td>4</td>
                    <td><input id="decision_state___sale_expense" type="text" value="0.0"></td>
                    <td>178,841.56</td>
                  </tr>
                </table>
              </td>
            </tr>
          </table>
        </form>
        <script>
          document.getElementById('decision_state___revenue').addEventListener('change', cal_cash);
          document.getElementById('decision_state___direct_cost').addEventListener('change', cal_cash);
          document.getElementById('decision_state___sale_expense').addEventListener('change', cal_cash);
        </script>
        </body></html>
        """
        with sync_playwright() as p:
            browser = _launch_chromium(p)
            page = browser.new_page()
            page.set_content(html)
            write_table_data(
                page,
                table_selector="#layout",
                anchor_row=1,
                anchor_col=1,
                values=[[None], [0], [None], [2000]],
            )
            self.assertEqual(page.locator("#decision_state___revenue").input_value(), "")
            self.assertIn(
                page.locator("#decision_state___direct_cost").input_value(),
                {"0", "0.0", "0.00"},
            )
            self.assertIn(
                page.locator("#decision_state___sale_expense").input_value(),
                {"2000", "2000.0", "2000.00"},
            )
            browser.close()

    def test_profit_line_21_undistributed_profit(self) -> None:
        """Excel G288 (行次21 未分配利润) must not be shifted onto 普通股股利."""
        from playwright.sync_api import sync_playwright

        from src.bizwar_web import write_table_data

        rows = [
            (1, "revenue", True),
            (2, "direct_cost", True),
            (3, None, False),
            (4, "sale_expense", True),
            (5, "supervision_expense", True),
            (6, "financial_expense", True),
            (7, "invest_income", True),
            (8, "net_loss_disposal_non_current_assets", True),
            (9, "operating_profit", True),
            (10, None, False),
            (11, "non_operating_expense", True),
            (12, "total_profit", True),
            (13, "income_tax", True),
            (14, "net_profit", True),
            (15, None, False),
            (16, "last_undistributed_profit", True),
            (17, "capital_surplus", True),
            (18, "last_accumulative_capital_surplus_cover_deficit", True),
            (19, "preferred_share_dividend", True),
            (20, "common_share_dividend", True),
            (21, "undistributed_profit", True),
        ]
        body_rows = []
        for line, key, has_input in rows:
            amount = (
                f'<td><input id="decision_state___{key}" type="text" value="0.0"></td>'
                if has_input
                else "<td></td>"
            )
            body_rows.append(
                f"<tr><td>行{line}</td><td class='text-center'>{line}</td>{amount}<td>0</td></tr>"
            )
        html = (
            "<!doctype html><html><body><table>"
            "<tr><th>项目</th><th>行次</th><th>本期金额</th><th>上期金额</th></tr>"
            + "".join(body_rows)
            + "</table></body></html>"
        )
        values = [[None] for _ in range(20)] + [[2000]]
        with sync_playwright() as p:
            browser = _launch_chromium(p)
            page = browser.new_page()
            page.set_content(html)
            write_table_data(
                page,
                table_selector="table",
                anchor_row=1,
                anchor_col=1,
                values=values,
            )
            self.assertEqual(page.locator("#decision_state___common_share_dividend").input_value(), "")
            self.assertIn(
                page.locator("#decision_state___undistributed_profit").input_value(),
                {"2000", "2000.0", "2000.00"},
            )
            browser.close()

    def test_profit_excel_read_keeps_line_21_when_web_wraps(self) -> None:
        """Excel G288 must be read as 行次21 even if the web table looks taller."""
        import os
        import tempfile
        from contextlib import suppress

        from openpyxl import Workbook
        from playwright.sync_api import sync_playwright

        from src.bizwar_excel import ExcelBook
        from src.bizwar_web import read_excel_for_table_import

        handle = tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False)
        handle.close()
        path = handle.name
        rows = [
            (1, "revenue", True),
            (2, "direct_cost", True),
            (3, None, False),
            (4, "sale_expense", True),
            (5, "supervision_expense", True),
            (6, "financial_expense", True),
            (7, "invest_income", True),
            (8, "net_loss_disposal_non_current_assets", True),
            (9, "operating_profit", True),
            (10, None, False),
            (11, "non_operating_expense", True),
            (12, "total_profit", True),
            (13, "income_tax", True),
            (14, "net_profit", True),
            (15, None, False),
            (16, "last_undistributed_profit", True),
            (17, "capital_surplus", True),
            (18, "last_accumulative_capital_surplus_cover_deficit", True),
            (19, "preferred_share_dividend", True),
            (20, "common_share_dividend", True),
            (21, "undistributed_profit", True),
        ]
        body_rows = []
        for line, key, has_input in rows:
            amount = (
                f'<td><input id="decision_state___{key}" type="text" value="0.0"></td>'
                if has_input
                else "<td></td>"
            )
            label = "加：资产处置损益（损失以“-”填列）" if line == 8 else f"行{line}"
            body_rows.append(
                f"<tr><td style='width:80px'>{label}</td>"
                f"<td class='text-center'>{line}</td>{amount}<td>0</td></tr>"
            )
        html = (
            "<!doctype html><html><body><table style='width:240px'>"
            "<tr><th>项目</th><th>行次</th><th>本期金额</th><th>上期金额</th></tr>"
            + "".join(body_rows)
            + "</table></body></html>"
        )
        try:
            wb = Workbook()
            ws = wb.active
            ws.title = "运营"
            ws["E267"] = "项目"
            ws["F267"] = "行次"
            ws["G267"] = "本期金额"
            for index in range(21):
                excel_row = 268 + index
                ws[f"E{excel_row}"] = f"行{index + 1}"
                ws[f"F{excel_row}"] = index + 1
                ws[f"G{excel_row}"] = 20 + index
            ws["E275"] = "加：资产处置损益（损失以“-”填列）"
            wb.save(path)
            book = ExcelBook(path)
            with sync_playwright() as p:
                browser = _launch_chromium(p)
                page = browser.new_page()
                page.set_content(html)
                values, _, _ = read_excel_for_table_import(
                    page,
                    book,
                    table_selector="table",
                    anchor_row=1,
                    anchor_col=1,
                    excel_sheet="运营",
                    start_cell="G268",
                )
                browser.close()
            self.assertEqual(len(values), 21)
            self.assertEqual([row[0] for row in values], list(range(20, 41)))
        finally:
            with suppress(OSError):
                os.remove(path)

    def test_profit_income_tax_line_13_is_excel_32(self) -> None:
        """Excel 行次13 对应网页「减：所得税」，不因换行或 cal_cash 错位。"""
        from playwright.sync_api import sync_playwright

        from src.bizwar_web import write_table_data

        html = """
        <!doctype html><html><body>
        <script>
          function money(n) { return Number(n).toFixed(2); }
          function sign_money(n) {
            if (n === '' || n === ' ') return 0.0;
            var v = parseFloat(String(n).replace(/,/g, ''));
            return isNaN(v) ? 0 : v;
          }
          function cal_cash() {
            var tax = document.getElementById('decision_state___income_tax');
            // Site formats empties to 0.00; must not wipe a real Excel 32.
            tax.value = money(sign_money(tax.value));
          }
        </script>
        <table>
          <tr><th>项目</th><th>行次</th><th>本期金额</th><th>上期金额</th></tr>
          <tr><td>一、主营业务收入</td><td>1</td>
            <td><input id="decision_state___revenue" type="text" value="0.0"></td><td>0</td></tr>
          <tr><td>减：主营业务成本</td><td>2</td>
            <td><input id="decision_state___direct_cost" type="text" value="0.0"></td><td>0</td></tr>
          <tr><td>减：税金及附加</td><td>3</td><td>0.00</td><td>0</td></tr>
          <tr><td>减：销售费用</td><td>4</td>
            <td><input id="decision_state___sale_expense" type="text" value="0.0"></td><td>0</td></tr>
          <tr><td>减：管理费用</td><td>5</td>
            <td><input id="decision_state___supervision_expense" type="text" value="0.0"></td><td>0</td></tr>
          <tr><td>减：财务费用</td><td>6</td>
            <td><input id="decision_state___financial_expense" type="text" value="0.0"></td><td>0</td></tr>
          <tr><td>加：投资收益</td><td>7</td>
            <td><input id="decision_state___invest_income" type="text" value="0.0"></td><td>0</td></tr>
          <tr><td>加：资产处置损益（损失以“-”填列）</td><td>8</td>
            <td><input id="decision_state___net_loss_disposal_non_current_assets" type="text" value="0.0"></td><td>0</td></tr>
          <tr><td>二、营业利润</td><td>9</td>
            <td><input id="decision_state___operating_profit" type="text" value="0.0"></td><td>0</td></tr>
          <tr><td>加：营业外收入</td><td>10</td><td>0.00</td><td>0</td></tr>
          <tr><td>减：营业外支出</td><td>11</td>
            <td><input id="decision_state___non_operating_expense" type="text" value="0.0"></td><td>0</td></tr>
          <tr><td>三、利润总额</td><td>12</td>
            <td><input id="decision_state___total_profit" type="text" value="0.0"></td><td>0</td></tr>
          <tr><td>减：所得税</td><td>13</td>
            <td><input id="decision_state___income_tax" type="text" value="0.0"></td><td>0</td></tr>
          <tr><td>四、净利润</td><td>14</td>
            <td><input id="decision_state___net_profit" type="text" value="0.0"></td><td>0</td></tr>
          <tr><td>五、利润分配</td><td>15</td><td></td><td></td></tr>
          <tr><td>加：期初未分配利润</td><td>16</td>
            <td><input id="decision_state___last_undistributed_profit" type="text" value="0.0"></td><td>0</td></tr>
          <tr><td>减：计提法定盈余公积</td><td>17</td>
            <td><input id="decision_state___capital_surplus" type="text" value="0.0"></td><td>0</td></tr>
          <tr><td>加：盈余公积弥补亏损</td><td>18</td>
            <td><input id="decision_state___last_accumulative_capital_surplus_cover_deficit" type="text" value="0.0"></td><td>0</td></tr>
          <tr><td>减：优先股股息</td><td>19</td>
            <td><input id="decision_state___preferred_share_dividend" type="text" value="0.0"></td><td>0</td></tr>
          <tr><td>减：普通股股利</td><td>20</td>
            <td><input id="decision_state___common_share_dividend" type="text" value="0.0"></td><td>0</td></tr>
          <tr><td>六、未分配利润</td><td>21</td>
            <td><input id="decision_state___undistributed_profit" type="text" value="0.0"></td><td>0</td></tr>
        </table>
        <script>
          document.querySelectorAll('input').forEach(function(el) {
            el.addEventListener('change', cal_cash);
          });
        </script>
        </body></html>
        """
        values = [[n] for n in range(20, 41)]
        with sync_playwright() as p:
            browser = _launch_chromium(p)
            page = browser.new_page()
            page.set_content(html)
            write_table_data(
                page,
                table_selector="table",
                anchor_row=1,
                anchor_col=1,
                values=values,
            )
            self.assertIn(
                page.locator("#decision_state___income_tax").input_value(),
                {"32", "32.0", "32.00"},
            )
            self.assertIn(
                page.locator("#decision_state___total_profit").input_value(),
                {"31", "31.0", "31.00"},
            )
            browser.close()

    def test_section_and_blank_web_rows_keep_excel_alignment(self) -> None:
        """分组标题、无控件行占用 Excel 行，但不把后面的金额挤走。"""
        from playwright.sync_api import sync_playwright

        from src.bizwar_web import write_table_data

        expense_html = """
        <!doctype html><html><body>
        <table>
          <tr><th>核算项目</th><th>本期金额</th><th>上期金额</th></tr>
          <tr><td colspan="3">1.销售费用核算</td></tr>
          <tr><td>广告费用</td><td><input id="ad" type="text" value="0.0"></td><td>1</td></tr>
          <tr><td>经销商支持费用</td><td><input id="sup" type="text" value="0.0"></td><td>1</td></tr>
          <tr><td>开发/撤销经销商费用</td><td><input id="vary" type="text" value="0.0"></td><td>1</td></tr>
          <tr><td>运输费（成品）</td><td><input id="tf" type="text" value="0.0"></td><td>1</td></tr>
          <tr><td> 销售费用合计</td><td><input id="sale_sum" type="text" value="0.0"></td><td>1</td></tr>
          <tr><td colspan="3">2.管理费用核算</td></tr>
          <tr><td>行政管理费</td><td><input id="oh" type="text" value="0.0"></td><td>1</td></tr>
          <tr><td>管理费用合计</td><td><input id="adm_sum" type="text" value="0.0"></td><td>1</td></tr>
          <tr><td colspan="3">3.财务费用</td></tr>
          <tr><td>抵押贷款利息</td><td><input id="mtg" type="text" value="0.0"></td><td>1</td></tr>
          <tr><td>财务费用合计</td><td><input id="fin_sum" type="text" value="0.0"></td><td>1</td></tr>
        </table>
        </body></html>
        """
        profit_html = """
        <!doctype html><html><body>
        <table>
          <tr><th>项目</th><th>行次</th><th>本期金额</th><th>上期金额</th></tr>
          <tr><td>一、主营业务收入</td><td>1</td>
            <td><input id="revenue" type="text" value="0.0"></td><td>0</td></tr>
          <tr><td>减：主营业务成本</td><td>2</td>
            <td><input id="cost" type="text" value="0.0"></td><td>0</td></tr>
          <tr><td>减：税金及附加</td><td>3</td><td>0.00</td><td>0</td></tr>
          <tr><td>减：销售费用</td><td>4</td>
            <td><input id="sale" type="text" value="0.0"></td><td>0</td></tr>
          <tr><td>加：资产处置损益（损失以“-”填列）</td><td>8</td>
            <td><input id="disp" type="text" value="0.0"></td><td>0</td></tr>
          <tr><td>减：所得税</td><td>13</td>
            <td><input id="tax" type="text" value="60.0"></td><td>0</td></tr>
          <tr><td>四、净利润</td><td>14</td>
            <td><input id="net" type="text" value="2000.0"></td><td>0</td></tr>
          <tr><td>五、利润分配</td><td>15</td><td></td><td></td></tr>
          <tr><td>六、未分配利润</td><td>21</td>
            <td><input id="undist" type="text" value="60.0"></td><td>0</td></tr>
        </table>
        </body></html>
        """
        with sync_playwright() as p:
            browser = _launch_chromium(p)
            page = browser.new_page()
            page.set_content(expense_html)
            write_table_data(
                page,
                table_selector="table",
                anchor_row=1,
                anchor_col=1,
                values=[
                    [3000],
                    [3001],
                    [3002],
                    [3003],
                    [3004],
                    [None],
                    [3005],
                    [3010],
                    [None],
                    [3011],
                    [3014],
                ],
            )
            self.assertEqual(page.locator("#ad").input_value(), "3000")
            self.assertEqual(page.locator("#sale_sum").input_value(), "3004")
            self.assertEqual(page.locator("#adm_sum").input_value(), "3010")
            self.assertEqual(page.locator("#fin_sum").input_value(), "3014")

            page.set_content(profit_html)
            write_table_data(
                page,
                table_selector="table",
                anchor_row=1,
                anchor_col=1,
                values=[[10], [11], [None], [12], [13], [32], [33], [None], [40]],
            )
            self.assertIn(page.locator("#tax").input_value(), {"32", "32.0", "32.00"})
            self.assertIn(page.locator("#undist").input_value(), {"40", "40.0", "40.00"})
            self.assertIn(page.locator("#revenue").input_value(), {"10", "10.0", "10.00"})
            browser.close()

    def test_expense_fifth_amount_fills_sale_total(self) -> None:
        """Excel 第 5 个本期金额 3004 必须落到销售费用合计，不能留在旧的 3000。"""
        from playwright.sync_api import sync_playwright

        from src.bizwar_web import write_table_data

        html = """
        <!doctype html><html><body>
        <table>
          <tr><th>核算项目</th><th>本期金额</th><th>上期金额</th></tr>
          <tr><td colspan="3">1.销售费用核算</td></tr>
          <tr><td>广告费用</td><td><input id="ad" type="text" value="3000.0"></td><td>1</td></tr>
          <tr><td>经销商支持费用</td><td><input id="sup" type="text" value="0.0"></td><td>1</td></tr>
          <tr><td>开发/撤销经销商费用</td><td><input id="vary" type="text" value="0.0"></td><td>1</td></tr>
          <tr><td>运输费（成品）</td><td><input id="tf" type="text" value="0.0"></td><td>1</td></tr>
          <tr><td> 销售费用合计</td>
            <td><input id="sale_sum" type="text" value="3000.0"></td><td>1</td></tr>
        </table>
        </body></html>
        """
        with sync_playwright() as p:
            browser = _launch_chromium(p)
            page = browser.new_page()
            page.set_content(html)
            write_table_data(
                page,
                table_selector="table",
                anchor_row=1,
                anchor_col=1,
                values=[[3000], [3001], [3002], [3003], [3004]],
            )
            self.assertIn(page.locator("#ad").input_value(), {"3000", "3000.0", "3000.00"})
            self.assertIn(page.locator("#tf").input_value(), {"3003", "3003.0", "3003.00"})
            self.assertIn(page.locator("#sale_sum").input_value(), {"3004", "3004.0", "3004.00"})
            browser.close()


if __name__ == "__main__":
    unittest.main()
