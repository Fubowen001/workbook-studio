from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any, Literal

Mode = Literal["import", "export"]
Status = Literal["running", "paused", "done", "quit"]


@dataclass
class TaskState:
    mode: Mode
    current_index: int = 0
    completed_parts: list[str] = field(default_factory=list)
    skipped_parts: list[str] = field(default_factory=list)
    status: Status = "running"
    last_error: str | None = None
    excel_path: str = ""
    out_excel_path: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "current_index": self.current_index,
            "completed_parts": self.completed_parts,
            "skipped_parts": self.skipped_parts,
            "status": self.status,
            "last_error": self.last_error,
            "excel_path": self.excel_path,
            "out_excel_path": self.out_excel_path,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> TaskState:
        return cls(
            mode=d["mode"],
            current_index=int(d.get("current_index", 0)),
            completed_parts=list(d.get("completed_parts") or []),
            skipped_parts=list(d.get("skipped_parts") or []),
            status=d.get("status") or "running",
            last_error=d.get("last_error"),
            excel_path=str(d.get("excel_path") or ""),
            out_excel_path=str(d.get("out_excel_path") or ""),
        )


def load_task_state(path: str) -> TaskState | None:
    if not os.path.isfile(path):
        return None
    with open(path, "r", encoding="utf-8") as f:
        return TaskState.from_dict(json.load(f))


def save_task_state(path: str, state: TaskState) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(state.to_dict(), f, ensure_ascii=False, indent=2)
