from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QComboBox, QPushButton, QLabel, QWidget

from .system_browser import list_browser_choices, open_url

USERSCRIPT_PATH = Path(__file__).resolve().parents[1] / "userscripts" / "workbook-studio-picker.user.js"


class BrowserPickerPanel(QWidget):
    """Browser controls for live-site picking via Tampermonkey + local bridge."""

    start_pick_requested = Signal(str)
    stop_pick_requested = Signal()
    open_page_requested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._bridge_port = 18765
        self._browser_custom_path = ""
        self.browser_combo = QComboBox()
        for key, label in list_browser_choices():
            self.browser_combo.addItem(label, key)
        self.open_page_btn = QPushButton("打开页面 URL")
        self.open_page_btn.clicked.connect(self.open_page_requested.emit)
        self.status_label = QLabel("在业务站打开页面后，油猴脚本会自动上报当前标签页。")
        self.status_label.setWordWrap(True)
        self.status_label.setProperty("role", "muted")

        self.pick_element_btn = QPushButton()
        self.pick_table_btn = QPushButton()
        self.stop_btn = QPushButton()
        for btn in (self.pick_element_btn, self.pick_table_btn, self.stop_btn):
            btn.hide()
        self.hide()

    def set_bridge_port(self, port: int) -> None:
        self._bridge_port = port

    def set_browser(self, preset: str, custom_path: str = "") -> None:
        self._browser_custom_path = custom_path or ""
        idx = self.browser_combo.findData(preset or "default")
        if idx >= 0:
            self.browser_combo.setCurrentIndex(idx)

    def browser_settings(self) -> tuple[str, str]:
        preset = self.browser_combo.currentData() or "default"
        if preset == "custom":
            return preset, self._browser_custom_path
        return preset, ""

    def set_target_text(self, text: str) -> None:
        return

    def set_status(self, text: str) -> None:
        self.status_label.setText(text)

    def open_url(self, url: str) -> str:
        preset, custom = self.browser_settings()
        return open_url(url, preset, custom)

    def help_summary(self) -> str:
        return (
            f"油猴脚本：{USERSCRIPT_PATH.name} · 桥接 127.0.0.1:{self._bridge_port} · "
            "右键点选 · 蓝=录入 绿=导出 黄=双向 橙=表格"
        )

    def browse_executable(self) -> None:
        from PySide6.QtWidgets import QFileDialog

        path, _ = QFileDialog.getOpenFileName(self, "选择浏览器程序", "", "Executable (*.exe);;All (*.*)")
        if not path:
            return
        self._browser_custom_path = path
        idx = self.browser_combo.findData("custom")
        if idx >= 0:
            self.browser_combo.setCurrentIndex(idx)
