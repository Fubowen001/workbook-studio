"""扫描 htmlTemplate 中的 input/select 字段，辅助编写映射配置。"""

from __future__ import annotations

import argparse
import re
from pathlib import Path


INPUT_RE = re.compile(
    r'<input[^>]+id="(decision_[^"]+)"[^>]*(?:type="([^"]*)")?[^>]*>',
    re.IGNORECASE,
)


def scan_file(path: Path) -> list[tuple[str, str]]:
    text = path.read_text(encoding="utf-8", errors="ignore")
    results: list[tuple[str, str]] = []
    for m in INPUT_RE.finditer(text):
        field_id, field_type = m.group(1), m.group(2) or "text"
        if field_type == "hidden":
            continue
        results.append((field_id, field_type))
    return results


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--template-dir",
        default="htmlTemplate",
        help="HTML 模板目录",
    )
    args = ap.parse_args()
    root = Path(args.template_dir)
    if not root.is_dir():
        raise SystemExit(f"目录不存在: {root}")

    for html in sorted(root.glob("*.html")):
        fields = scan_file(html)
        print(f"\n=== {html.name} ({len(fields)} fields) ===")
        for field_id, field_type in fields:
            print(f"  #{field_id}  type={field_type}")


if __name__ == "__main__":
    main()
