"""创建示例 Excel（录入/回填两个 sheet），便于先跑通 POC。"""

from __future__ import annotations

import argparse
from pathlib import Path

from openpyxl import Workbook


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="dataSources/sample_input.xlsx")
    args = ap.parse_args()

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)

    wb = Workbook()
    ws_in = wb.active
    ws_in.title = "录入"
    ws_in["A1"] = "页面"
    ws_in["B1"] = "字段1"
    ws_in["C1"] = "字段2"
    ws_in["D1"] = "字段3"
    ws_in["E1"] = "字段4"
    ws_in["A2"] = "紧急借款"
    ws_in["B2"] = 0
    ws_in["A3"] = "筹资决策"
    ws_in["B3"] = 0
    ws_in["C3"] = 0
    ws_in["D3"] = 3.0
    ws_in["E3"] = 0
    ws_in["A4"] = "发行优先股"
    ws_in["B4"] = 3.0
    ws_in["C4"] = 0

    ws_out = wb.create_sheet("回填")
    ws_out["A1"] = "页面"
    ws_out["B1"] = "回填区（脚本写入）"

    wb.save(out)
    print(f"已创建: {out}")


if __name__ == "__main__":
    main()
