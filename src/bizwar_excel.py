from __future__ import annotations

import os
import re
import tempfile
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from openpyxl import load_workbook
from openpyxl.cell.cell import MergedCell
from openpyxl.utils.cell import column_index_from_string, coordinate_from_string, get_column_letter


@dataclass(frozen=True)
class CellRef:
    sheet: str
    cell: str


_XLOOKUP_RE = re.compile(
    r"^=(?:_xlfn\.)?XLOOKUP\(\s*([^,]+)\s*,\s*([^,]+)\s*,\s*([^,\)]+)\s*(?:,.*)?\)$",
    re.IGNORECASE,
)
_SHEET_RANGE_RE = re.compile(
    r"^(?:(?:'([^']+)'|([^'!]+))!)?(\$?[A-Za-z]{1,3}\$?\d+:\$?[A-Za-z]{1,3}\$?\d+)$"
)
_SHEET_CELL_RE = re.compile(
    r"^(?:(?:'([^']+)'|([^'!]+))!)?(\$?[A-Za-z]{1,3}\$?\d+)$"
)


def _pin_workbook_images(wb) -> None:
    """Keep embedded image bytes after the first save.

    openpyxl loads images as BytesIO and Image._data() closes that buffer. The export
    loop saves after every page, so the second save raises
    ``ValueError: I/O operation on closed file`` and can leave a truncated xlsx.
    """
    for ws in wb.worksheets:
        for img in getattr(ws, "_images", []) or []:
            try:
                payload = img._data()
            except Exception:
                continue
            img._data = lambda data=payload: data  # type: ignore[method-assign]


def _count_missing_formula_caches(wb, wb_values) -> int:
    missing = 0
    for sheet_name in wb.sheetnames:
        if sheet_name not in wb_values.sheetnames:
            continue
        ws = wb[sheet_name]
        wsv = wb_values[sheet_name]
        for row in ws.iter_rows(
            min_row=1,
            max_row=ws.max_row or 1,
            max_col=ws.max_column or 1,
        ):
            for cell in row:
                raw = cell.value
                if isinstance(raw, str) and raw.startswith("="):
                    if wsv[cell.coordinate].value is None:
                        missing += 1
    return missing


def _normalize_a1(token: str) -> str:
    return token.replace("$", "").strip()


def _parse_sheet_and_a1(token: str, default_sheet: str) -> tuple[str, str]:
    text = token.strip()
    match = _SHEET_CELL_RE.match(text)
    if not match:
        raise ValueError(f"无法解析单元格引用：{token}")
    sheet = match.group(1) or match.group(2) or default_sheet
    return sheet, _normalize_a1(match.group(3))


def _parse_sheet_and_range(token: str, default_sheet: str) -> tuple[str, str, str]:
    text = token.strip()
    match = _SHEET_RANGE_RE.match(text)
    if not match:
        raise ValueError(f"无法解析区域引用：{token}")
    sheet = match.group(1) or match.group(2) or default_sheet
    start, end = _normalize_a1(match.group(3)).split(":")
    return sheet, start, end


def _values_match_lookup(left: Any, right: Any) -> bool:
    if left is None or right is None:
        return False
    if left == right:
        return True
    left_text = str(left).strip()
    right_text = str(right).strip()
    if left_text == right_text:
        return True
    try:
        return float(str(left).replace(",", "")) == float(str(right).replace(",", ""))
    except (TypeError, ValueError):
        return False


def _read_literal_or_ref(
    wb,
    wb_values,
    current_sheet: str,
    token: str,
    *,
    _depth: int = 0,
) -> Any:
    text = token.strip()
    if not text:
        return None
    if (text.startswith('"') and text.endswith('"')) or (text.startswith("'") and text.endswith("'")):
        return text[1:-1]
    try:
        if "." in text:
            return float(text)
        return int(text)
    except ValueError:
        pass
    sheet, cell = _parse_sheet_and_a1(text, current_sheet)
    return _resolve_cell_value(wb, wb_values, sheet, cell, _depth=_depth + 1)


def _read_range_values(
    wb,
    wb_values,
    current_sheet: str,
    token: str,
    *,
    _depth: int = 0,
) -> list[Any]:
    sheet, start, end = _parse_sheet_and_range(token, current_sheet)
    start_row, start_col = split_cell_ref(start)
    end_row, end_col = split_cell_ref(end)
    values: list[Any] = []
    if start_col == end_col:
        for row in range(start_row, end_row + 1):
            values.append(
                _resolve_cell_value(
                    wb,
                    wb_values,
                    sheet,
                    make_cell_ref(row, start_col),
                    _depth=_depth + 1,
                )
            )
        return values
    if start_row == end_row:
        for col in range(start_col, end_col + 1):
            values.append(
                _resolve_cell_value(
                    wb,
                    wb_values,
                    sheet,
                    make_cell_ref(start_row, col),
                    _depth=_depth + 1,
                )
            )
        return values
    # Prefer first column for vertical XLOOKUP ranges that somehow span wider.
    for row in range(start_row, end_row + 1):
        values.append(
            _resolve_cell_value(
                wb,
                wb_values,
                sheet,
                make_cell_ref(row, start_col),
                _depth=_depth + 1,
            )
        )
    return values


def _try_eval_xlookup(wb, wb_values, current_sheet: str, formula: str, *, _depth: int = 0) -> Any:
    match = _XLOOKUP_RE.match(formula.strip())
    if not match:
        return None
    lookup_token, lookup_range, return_range = match.group(1), match.group(2), match.group(3)
    try:
        needle = _read_literal_or_ref(wb, wb_values, current_sheet, lookup_token, _depth=_depth)
        haystack = _read_range_values(wb, wb_values, current_sheet, lookup_range, _depth=_depth)
        results = _read_range_values(wb, wb_values, current_sheet, return_range, _depth=_depth)
    except Exception:
        return None
    if not haystack or len(haystack) != len(results):
        return None
    for key, value in zip(haystack, results):
        if _values_match_lookup(key, needle):
            return value
    return None


def _resolve_cell_value(wb, wb_values, sheet: str, cell: str, *, _depth: int = 0) -> Any:
    if _depth > 8:
        return None
    if sheet not in wb.sheetnames:
        return None
    cached = None
    if sheet in wb_values.sheetnames:
        cached = wb_values[sheet][cell].value
    if cached is not None:
        return cached
    raw = wb[sheet][cell].value
    if not isinstance(raw, str) or not raw.startswith("="):
        return raw
    evaluated = _try_eval_xlookup(wb, wb_values, sheet, raw, _depth=_depth)
    return evaluated


class ExcelBook:
    def __init__(self, path: str):
        self.path = path
        self.wb = load_workbook(path)
        _pin_workbook_images(self.wb)
        self.wb_values = load_workbook(path, data_only=True)
        self.missing_formula_cache_count = _count_missing_formula_caches(self.wb, self.wb_values)

    def formula_cache_warning(self) -> str | None:
        if self.missing_formula_cache_count <= 0:
            return None
        return (
            f"Excel 中有 {self.missing_formula_cache_count} 个公式单元格没有缓存计算结果；"
            "已尝试本地回退计算 XLOOKUP。"
            "若录入仍有空值，请用 Excel 打开该文件、重算并保存后再试。"
        )

    def _sheet(self, name: str):
        if name in self.wb.sheetnames:
            return self.wb[name]
        return self.wb.create_sheet(name)

    def _sheet_values(self, name: str):
        if name in self.wb_values.sheetnames:
            return self.wb_values[name]
        return self._sheet(name)

    def _cell_value(self, sheet: str, row: int, col: int) -> Any:
        return _resolve_cell_value(self.wb, self.wb_values, sheet, make_cell_ref(row, col))

    def read_cell(self, ref: CellRef) -> Any:
        return _resolve_cell_value(self.wb, self.wb_values, ref.sheet, ref.cell.upper())

    def write_cell(self, ref: CellRef, value: Any) -> None:
        ws = self._sheet(ref.sheet)
        row, col = split_cell_ref(ref.cell)
        _write_cell_value(ws, row, col, value)

    def read_table(
        self,
        *,
        sheet: str,
        start_cell: str,
        max_rows: int = 0,
        max_cols: int = 0,
        **_: Any,
    ) -> list[list[Any]]:
        start_row, start_col = split_cell_ref(start_cell)
        if max_cols > 0:
            end_col = start_col + max_cols - 1
        else:
            end_col = _extent_col_resolved(self, sheet, start_row, start_col)
        if max_rows > 0:
            end_row = start_row + max_rows - 1
        else:
            end_row = _extent_row_resolved(self, sheet, start_row, start_col, end_col)

        return [
            [self._cell_value(sheet, row, col) for col in range(start_col, end_col + 1)]
            for row in range(start_row, end_row + 1)
        ]

    def read_table_skipping_blank_rows(
        self,
        *,
        sheet: str,
        start_cell: str,
        max_rows: int = 0,
        max_cols: int = 0,
        skip_when_left_blank_cols: int = 0,
        **_: Any,
    ) -> list[list[Any]]:
        """Read import values while skipping blank Excel rows (e.g. section headers)."""
        start_row, start_col = split_cell_ref(start_cell)
        end_col = _extent_col_resolved(self, sheet, start_row, start_col)
        if max_cols > 0:
            end_col = min(end_col, start_col + max_cols - 1)

        values: list[list[Any]] = []
        row = start_row
        max_scan_row = self._sheet(sheet).max_row or start_row
        while row <= max_scan_row and (max_rows <= 0 or len(values) < max_rows):
            row_values = [
                self._cell_value(sheet, row, col) for col in range(start_col, end_col + 1)
            ]
            if skip_when_left_blank_cols > 0 and start_col > skip_when_left_blank_cols:
                left_values = [
                    self._cell_value(sheet, row, start_col - offset)
                    for offset in range(skip_when_left_blank_cols, 0, -1)
                ]
                if not any(_has_value(value) for value in left_values):
                    row += 1
                    continue
            if any(_has_value(value) for value in row_values) and not _row_is_table_header(row_values):
                values.append(row_values)
            row += 1
        return values

    def write_table(self, *, sheet: str, start_cell: str, values: list[list[Any]]) -> None:
        ws = self._sheet(sheet)
        start_row, start_col = split_cell_ref(start_cell)
        for row_offset, row_values in enumerate(values):
            for col_offset, value in enumerate(row_values):
                _write_cell_value(
                    ws,
                    start_row + row_offset,
                    start_col + col_offset,
                    value,
                )

    def save(self, out_path: str | None = None) -> None:
        """Save atomically so a failed write cannot truncate the original xlsx."""
        target = Path(out_path or self.path)
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            suffix=".xlsx",
            prefix=f".{target.stem}.",
            dir=str(target.parent),
        )
        os.close(fd)
        tmp_path = Path(tmp_name)
        try:
            self.wb.save(tmp_path)
            os.replace(tmp_path, target)
        except Exception:
            with suppress(OSError):
                tmp_path.unlink(missing_ok=True)
            raise
        # Re-pin in case openpyxl replaced image objects during save.
        _pin_workbook_images(self.wb)


def split_cell_ref(cell: str) -> tuple[int, int]:
    col_letters, row = coordinate_from_string(cell.upper())
    return row, column_index_from_string(col_letters)


def make_cell_ref(row: int, col: int) -> str:
    return f"{get_column_letter(col)}{row}"


def _extent_row(ws, start_row: int, start_col: int, end_col: int) -> int:
    for row in range(ws.max_row, start_row - 1, -1):
        if any(_has_value(ws.cell(row=row, column=col).value) for col in range(start_col, end_col + 1)):
            return row
    return start_row


def _extent_col(ws, start_row: int, start_col: int) -> int:
    for col in range(ws.max_column, start_col - 1, -1):
        if any(_has_value(ws.cell(row=row, column=col).value) for row in range(start_row, ws.max_row + 1)):
            return col
    return start_col


def _extent_row_resolved(book: ExcelBook, sheet: str, start_row: int, start_col: int, end_col: int) -> int:
    max_row = book._sheet(sheet).max_row or start_row
    for row in range(max_row, start_row - 1, -1):
        if any(_has_value(book._cell_value(sheet, row, col)) for col in range(start_col, end_col + 1)):
            return row
    return start_row


def _extent_col_resolved(book: ExcelBook, sheet: str, start_row: int, start_col: int) -> int:
    ws = book._sheet(sheet)
    max_col = ws.max_column or start_col
    max_row = ws.max_row or start_row
    for col in range(max_col, start_col - 1, -1):
        if any(_has_value(book._cell_value(sheet, row, col)) for row in range(start_row, max_row + 1)):
            return col
    return start_col


def _merge_anchor(ws, row: int, col: int) -> tuple[int, int]:
    cell = ws.cell(row=row, column=col)
    if not isinstance(cell, MergedCell):
        return row, col
    for merged_range in ws.merged_cells.ranges:
        if (
            merged_range.min_row <= row <= merged_range.max_row
            and merged_range.min_col <= col <= merged_range.max_col
        ):
            return merged_range.min_row, merged_range.min_col
    return row, col


def _write_cell_value(ws, row: int, col: int, value: Any) -> None:
    anchor_row, anchor_col = _merge_anchor(ws, row, col)
    ws.cell(row=anchor_row, column=anchor_col).value = value


def _has_value(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return value.strip() != ""
    return True


_TABLE_HEADER_LABELS = frozenset(
    {
        "序号",
        "决策",
        "上期状态",
        "类型",
        "原值",
        "期初净值",
        "上期生产",
        "需要工人",
        "配置工人",
        "配置工人（解读）",
        "购买（变卖）总支出",
        "租赁总支出",
        "厂房生产成本",
        "生产线生产成本",
        # Read-only summary rows mixed into import tables (e.g. 用工管理).
        "排班工人",
        "待岗工人",
        "可用工人",
    }
)


def _row_is_table_header(row_values: list[Any]) -> bool:
    for value in row_values:
        if isinstance(value, str) and value.strip() in _TABLE_HEADER_LABELS:
            return True
    return False


def _to_float(v: Any) -> float:
    if v is None:
        return 0.0
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace(",", "")
    if s == "":
        return 0.0
    return float(s)


def _to_int(v: Any) -> int:
    return int(round(_to_float(v)))


def cast_value(value: Any, cast: str | None) -> Any:
    if cast is None:
        return value
    if cast == "float":
        try:
            return _to_float(value)
        except (ValueError, TypeError):
            return value
    if cast == "int":
        try:
            return _to_int(value)
        except (ValueError, TypeError):
            return value
    if cast == "str":
        return "" if value is None else str(value)
    raise ValueError(f"Unsupported cast: {cast}")


def combine_values(values: Iterable[Any], combine: str) -> Any:
    values = list(values)
    if combine == "first":
        return values[0] if values else None
    if combine == "sum":
        return sum(_to_float(v) for v in values)
    raise ValueError(f"Unsupported combine: {combine}")
