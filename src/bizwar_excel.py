from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

from openpyxl import load_workbook


@dataclass(frozen=True)
class CellRef:
    sheet: str
    cell: str


class ExcelBook:
    def __init__(self, path: str):
        self.path = path
        self.wb = load_workbook(path)

    def _sheet(self, name: str):
        if name in self.wb.sheetnames:
            return self.wb[name]
        return self.wb.create_sheet(name)

    def read_cell(self, ref: CellRef) -> Any:
        ws = self._sheet(ref.sheet)
        return ws[ref.cell].value

    def write_cell(self, ref: CellRef, value: Any) -> None:
        ws = self._sheet(ref.sheet)
        ws[ref.cell].value = value

    def save(self, out_path: str | None = None) -> None:
        self.wb.save(out_path or self.path)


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
        return _to_float(value)
    if cast == "int":
        return _to_int(value)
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
