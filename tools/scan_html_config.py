from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.config_store import load_project  # noqa: E402
from src.html_config_scanner import scan_html_config  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Scan a static HTML file and print workbook config candidates.")
    parser.add_argument("html", help="Path to .html/.htm file")
    args = parser.parse_args()

    project = scan_html_config(args.html, load_project())
    page = project.pages[0] if project.pages else None
    if page:
        print(f"Page: {page.name}")
        print(f"Submit: mode={page.submit_mode} selector={page.submit_selector or '-'} text={page.submit or '-'}")
    print(f"Import candidates: {len(project.import_fields)}")
    for field in project.import_fields:
        print(f"  import {field.web} -> {field.excel_sheet}!{field.excel_cell}")
    print(f"Export candidates: {len(project.export_fields)}")
    for field in project.export_fields:
        print(f"  export {field.web} -> {field.excel_sheet}!{field.excel_cell}")
    print(f"Table candidates: {len(project.table_exports)}")
    for table in project.table_exports:
        print(f"  table {table.table_selector} -> {table.excel_sheet}!{table.start_cell}")


if __name__ == "__main__":
    main()
