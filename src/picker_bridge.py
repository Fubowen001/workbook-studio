from __future__ import annotations

import json
import threading
import time
from dataclasses import asdict, dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from PySide6.QtCore import QObject, Signal


@dataclass
class PickTarget:
    excel_sheet: str = ""
    excel_cell: str = ""
    page_name: str = ""
    direction: str = "import"
    pick_role: str = "field"

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


class PickerBridge(QObject):
    """Local HTTP bridge for Tampermonkey / page picker scripts."""

    pick_received = Signal(dict)
    active_tab_changed = Signal(dict)
    status_changed = Signal(str)

    def __init__(self, port: int = 18765) -> None:
        super().__init__()
        self.port = port
        self._mode = "idle"
        self._target = PickTarget()
        self._active_tab: dict[str, str | float] = {}
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    @property
    def mode(self) -> str:
        with self._lock:
            return self._mode

    @property
    def target(self) -> PickTarget:
        with self._lock:
            return PickTarget(
                excel_sheet=self._target.excel_sheet,
                excel_cell=self._target.excel_cell,
                page_name=self._target.page_name,
                direction=self._target.direction,
                pick_role=self._target.pick_role,
            )

    def set_target(self, target: PickTarget | None) -> None:
        with self._lock:
            self._target = target or PickTarget()

    def set_mode(self, mode: str, *, target: PickTarget | None = None) -> None:
        with self._lock:
            self._mode = mode
            if target is not None:
                self._target = target
        labels = {
            "element": "点选元素",
            "table_anchor": "选择表格起点",
            "idle": "空闲",
        }
        role_labels = {
            "field": "录入项",
            "confirm": "确认按钮",
        }
        current = self.target
        if mode != "idle" and current.pick_role == "confirm":
            page = current.page_name or "浏览器当前页"
            self.status_changed.emit(
                f"拾取模式：{labels.get(mode, mode)}（确认按钮）→ {page}，请在浏览器中右键点选"
            )
        elif mode != "idle" and current.excel_cell:
            role = role_labels.get(current.pick_role, current.pick_role)
            self.status_changed.emit(
                f"拾取模式：{labels.get(mode, mode)}（{role}）→ {current.excel_sheet}!{current.excel_cell}"
            )
        else:
            self.status_changed.emit(f"拾取模式：{labels.get(mode, mode)}")

    def stop_picking(self) -> None:
        self.set_mode("idle")

    def active_browser_tab(self) -> dict[str, str]:
        with self._lock:
            return {
                "page_url": str(self._active_tab.get("page_url") or ""),
                "page_title": str(self._active_tab.get("page_title") or ""),
            }

    def _set_active_tab(self, page_url: str, page_title: str = "") -> None:
        url = page_url.strip()
        if not url:
            return
        changed = False
        with self._lock:
            prev_url = str(self._active_tab.get("page_url") or "")
            if prev_url != url:
                changed = True
            self._active_tab = {
                "page_url": url,
                "page_title": page_title.strip(),
                "updated_at": time.time(),
            }
        if changed:
            self.active_tab_changed.emit(self.active_browser_tab())

    def start(self) -> None:
        if self._server is not None:
            return

        bridge = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args) -> None:  # noqa: A003
                return

            def _cors(self) -> None:
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")

            def do_OPTIONS(self) -> None:  # noqa: N802
                self.send_response(204)
                self._cors()
                self.end_headers()

            def do_GET(self) -> None:  # noqa: N802
                path = urlparse(self.path).path
                if path == "/api/session":
                    payload = {
                        "port": bridge.port,
                        "mode": bridge.mode,
                        "active": bridge.mode != "idle",
                        "target": bridge.target.to_dict(),
                        "active_tab": bridge.active_browser_tab(),
                    }
                    body = json.dumps(payload).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self._cors()
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if path == "/api/health":
                    self.send_response(200)
                    self._cors()
                    self.end_headers()
                    self.wfile.write(b'{"ok":true}')
                    return
                self.send_response(404)
                self.end_headers()

            def do_POST(self) -> None:  # noqa: N802
                path = urlparse(self.path).path
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b"{}"
                try:
                    payload = json.loads(raw.decode("utf-8"))
                except json.JSONDecodeError:
                    self.send_response(400)
                    self.end_headers()
                    return
                if path == "/api/heartbeat":
                    bridge._set_active_tab(
                        str(payload.get("page_url") or ""),
                        str(payload.get("page_title") or ""),
                    )
                    body = json.dumps({"ok": True}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self._cors()
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if path != "/api/pick":
                    self.send_response(404)
                    self.end_headers()
                    return
                bridge.pick_received.emit(payload)
                body = json.dumps({"ok": True}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self._cors()
                self.end_headers()
                self.wfile.write(body)

        self._server = ThreadingHTTPServer(("127.0.0.1", self.port), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        self.status_changed.emit(f"拾取桥接已启动：127.0.0.1:{self.port}")

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        self._thread = None
        self.set_target(None)
        self.set_mode("idle")
