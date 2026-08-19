"""X视频下载器 Windows 桌面界面。"""

from __future__ import annotations

import sys
import threading
from pathlib import Path
from typing import Mapping

from PySide6.QtCore import QObject, QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSpacerItem,
    QVBoxLayout,
    QWidget,
)

from x_downloader import (
    APP_NAME,
    DownloadCancelled,
    InvalidXUrl,
    XVideoDownloader,
    friendly_error,
    get_downloads_folder,
    is_valid_x_url,
    normalize_x_url,
)


VERSION = "1.0.2"

BACKGROUND = "#F4F7FB"
CARD = "#FFFFFF"
TEXT = "#152033"
MUTED = "#6E7C91"
BORDER = "#DCE3EC"
PRIMARY = "#1769FF"
PRIMARY_HOVER = "#0D58DB"
PRIMARY_SOFT = "#EAF1FF"
SUCCESS = "#198754"
DANGER = "#C43838"


class EventBridge(QObject):
    event = Signal(str, object)


class XDownloaderWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.download_dir = get_downloads_folder()
        self.cancel_event = threading.Event()
        self.worker: threading.Thread | None = None
        self.busy = False

        self.bridge = EventBridge(self)
        self.bridge.event.connect(self._handle_event)

        self.auto_start_timer = QTimer(self)
        self.auto_start_timer.setSingleShot(True)
        self.auto_start_timer.setInterval(450)
        self.auto_start_timer.timeout.connect(self._start_download)

        self.ready_timer = QTimer(self)
        self.ready_timer.setSingleShot(True)
        self.ready_timer.setInterval(5000)
        self.ready_timer.timeout.connect(self._reset_ready_status)

        self.setWindowTitle(f"{APP_NAME}  {VERSION}")
        self.setWindowIcon(self._create_icon())
        self.resize(720, 470)
        self.setMinimumSize(680, 450)
        self._build_ui()
        self._apply_style()
        QTimer.singleShot(180, self.link_entry.setFocus)

    @staticmethod
    def _create_icon() -> QIcon:
        pixmap = QPixmap(128, 128)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#111827"))
        painter.drawRoundedRect(QRectF(4, 4, 120, 120), 29, 29)
        painter.setPen(QColor("white"))
        font = QFont("Segoe UI", 58, QFont.Weight.Bold)
        painter.setFont(font)
        painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, "X")
        painter.end()
        return QIcon(pixmap)

    def _build_ui(self) -> None:
        central = QWidget()
        central.setObjectName("central")
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(38, 26, 38, 18)
        root.setSpacing(0)

        header = QHBoxLayout()
        header.setSpacing(14)

        logo = QLabel("X")
        logo.setObjectName("logo")
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        logo.setFixedSize(48, 48)
        header.addWidget(logo)

        headings = QVBoxLayout()
        headings.setSpacing(2)
        title = QLabel("X 视频下载器")
        title.setObjectName("title")
        subtitle = QLabel("自动获取帖子中的最高画质视频")
        subtitle.setObjectName("subtitle")
        headings.addWidget(title)
        headings.addWidget(subtitle)
        header.addLayout(headings)
        header.addStretch(1)
        root.addLayout(header)
        root.addSpacing(23)

        card = QFrame()
        card.setObjectName("card")
        card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(26, 22, 26, 22)
        card_layout.setSpacing(0)

        field_label = QLabel("视频链接")
        field_label.setObjectName("fieldLabel")
        card_layout.addWidget(field_label)
        card_layout.addSpacing(9)

        input_row = QHBoxLayout()
        input_row.setSpacing(10)

        entry_shell = QFrame()
        entry_shell.setObjectName("entryShell")
        entry_layout = QHBoxLayout(entry_shell)
        entry_layout.setContentsMargins(12, 0, 4, 0)
        entry_layout.setSpacing(6)

        self.link_entry = QLineEdit()
        self.link_entry.setObjectName("linkEntry")
        self.link_entry.setPlaceholderText("在这里粘贴 X/Twitter 视频链接…")
        self.link_entry.setClearButtonEnabled(True)
        self.link_entry.textChanged.connect(self._on_link_changed)
        self.link_entry.returnPressed.connect(self._start_download)
        entry_layout.addWidget(self.link_entry, 1)

        self.paste_button = QPushButton("粘贴")
        self.paste_button.setObjectName("pasteButton")
        self.paste_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.paste_button.clicked.connect(self._paste_from_clipboard)
        entry_layout.addWidget(self.paste_button)
        input_row.addWidget(entry_shell, 1)

        self.action_button = QPushButton("下载")
        self.action_button.setObjectName("actionButton")
        self.action_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.action_button.setFixedWidth(100)
        self.action_button.setEnabled(False)
        self.action_button.clicked.connect(self._on_action)
        input_row.addWidget(self.action_button)
        card_layout.addLayout(input_row)

        hint = QLabel("支持 x.com 和 twitter.com 的公开帖子；粘贴有效链接后会自动开始。")
        hint.setObjectName("hint")
        card_layout.addSpacing(8)
        card_layout.addWidget(hint)

        card_layout.addSpacing(21)
        divider = QFrame()
        divider.setObjectName("divider")
        divider.setFrameShape(QFrame.Shape.HLine)
        divider.setFixedHeight(1)
        card_layout.addWidget(divider)
        card_layout.addSpacing(20)

        status_row = QHBoxLayout()
        status_row.setSpacing(9)
        self.status_dot = QLabel()
        self.status_dot.setObjectName("statusDot")
        self.status_dot.setFixedSize(10, 10)
        self._set_dot("#9AA6B5")
        status_row.addWidget(self.status_dot)

        self.status_label = QLabel("粘贴公开的 X/Twitter 视频链接即可自动下载")
        self.status_label.setObjectName("statusLabel")
        status_row.addWidget(self.status_label)
        status_row.addStretch(1)
        card_layout.addLayout(status_row)

        self.progress = QProgressBar()
        self.progress.setObjectName("progress")
        self.progress.setTextVisible(False)
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setFixedHeight(9)
        card_layout.addSpacing(14)
        card_layout.addWidget(self.progress)

        detail_row = QHBoxLayout()
        detail_row.setSpacing(10)
        self.detail_label = QLabel("等待链接")
        self.detail_label.setObjectName("detail")
        detail_row.addWidget(self.detail_label)
        detail_row.addStretch(1)

        open_button = QPushButton("打开下载文件夹")
        open_button.setObjectName("openFolderButton")
        open_button.setCursor(Qt.CursorShape.PointingHandCursor)
        open_button.clicked.connect(self._open_download_folder)
        detail_row.addWidget(open_button)
        card_layout.addSpacing(7)
        card_layout.addLayout(detail_row)

        card_layout.addItem(QSpacerItem(1, 10, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding))
        location = QLabel(f"保存到：{self.download_dir}")
        location.setObjectName("location")
        location.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        card_layout.addWidget(location)

        root.addWidget(card, 1)
        root.addSpacing(12)
        legal = QLabel("请仅下载你有权保存和使用的内容")
        legal.setObjectName("legal")
        legal.setAlignment(Qt.AlignmentFlag.AlignCenter)
        root.addWidget(legal)

    def _apply_style(self) -> None:
        self.setStyleSheet(
            f"""
            QMainWindow, QWidget#central {{ background: {BACKGROUND}; }}
            QLabel {{ color: {TEXT}; font-family: "Microsoft YaHei UI"; }}
            QLabel#logo {{
                background: #111827; color: white; border-radius: 24px;
                font: 700 22px "Segoe UI";
            }}
            QLabel#title {{ font: 700 21px "Microsoft YaHei UI"; }}
            QLabel#subtitle {{ color: {MUTED}; font-size: 12px; }}
            QFrame#card {{
                background: {CARD}; border: 1px solid {BORDER}; border-radius: 12px;
            }}
            QLabel#fieldLabel {{ font: 700 13px "Microsoft YaHei UI"; }}
            QFrame#entryShell {{
                background: white; border: 1px solid {BORDER}; border-radius: 8px;
            }}
            QFrame#entryShell:focus-within {{ border: 1px solid {PRIMARY}; }}
            QLineEdit#linkEntry {{
                background: transparent; border: none; color: {TEXT};
                selection-background-color: {PRIMARY}; font-size: 13px;
                min-height: 42px;
            }}
            QLineEdit#linkEntry:disabled {{ color: {MUTED}; background: #F1F4F8; }}
            QPushButton {{ font-family: "Microsoft YaHei UI"; }}
            QPushButton#pasteButton {{
                background: {PRIMARY_SOFT}; color: {PRIMARY}; border: none;
                border-radius: 6px; padding: 8px 13px; font-weight: 700;
            }}
            QPushButton#pasteButton:hover {{ background: #DCE8FF; }}
            QPushButton#pasteButton:disabled {{ color: #AEB8C6; background: #EDF0F4; }}
            QPushButton#actionButton {{
                background: {PRIMARY}; color: white; border: none; border-radius: 8px;
                padding: 12px 18px; font-weight: 700; font-size: 13px;
            }}
            QPushButton#actionButton:hover {{ background: {PRIMARY_HOVER}; }}
            QPushButton#actionButton:disabled {{ background: #DDE3EB; color: #9AA6B5; }}
            QPushButton#actionButton[cancel="true"] {{
                background: #FDECEC; color: {DANGER}; border: 1px solid #F2CACA;
            }}
            QPushButton#actionButton[cancel="true"]:hover {{ background: #F9DDDD; }}
            QLabel#hint, QLabel#detail, QLabel#location {{ color: {MUTED}; font-size: 11px; }}
            QFrame#divider {{ background: #EBEFF4; border: none; }}
            QLabel#statusLabel {{ font: 700 13px "Microsoft YaHei UI"; }}
            QProgressBar#progress {{
                border: none; border-radius: 4px; background: #E7ECF3;
            }}
            QProgressBar#progress::chunk {{ background: {PRIMARY}; border-radius: 4px; }}
            QPushButton#openFolderButton {{
                background: transparent; border: none; color: {PRIMARY};
                text-decoration: underline; font-size: 11px; padding: 2px;
            }}
            QPushButton#openFolderButton:hover {{ color: {PRIMARY_HOVER}; }}
            QLabel#legal {{ color: #8995A6; font-size: 11px; }}
            """
        )

    def _on_link_changed(self, value: str) -> None:
        if self.busy:
            return
        self.auto_start_timer.stop()
        valid = is_valid_x_url(value)
        self.action_button.setEnabled(valid)
        if valid:
            self.auto_start_timer.start()

    def _paste_from_clipboard(self) -> None:
        if self.busy:
            return
        text = QApplication.clipboard().text().strip()
        if not text:
            self._show_warning("剪贴板中没有可粘贴的文字")
            return
        self.link_entry.setText(text)
        self.link_entry.setCursorPosition(len(text))

    def _on_action(self) -> None:
        if self.busy:
            self.cancel_event.set()
            self.status_label.setText("正在取消下载…")
            self.detail_label.setText("请稍候")
            self.action_button.setEnabled(False)
        else:
            self._start_download()

    def _start_download(self) -> None:
        self.auto_start_timer.stop()
        if self.busy:
            return
        try:
            url = normalize_x_url(self.link_entry.text())
        except InvalidXUrl as exc:
            self._show_warning(str(exc))
            return

        self.busy = True
        self.ready_timer.stop()
        self.cancel_event = threading.Event()
        self.progress.setRange(0, 0)
        self._set_status("正在解析链接并寻找最高画质…", "正在连接 X", PRIMARY)
        self.link_entry.setEnabled(False)
        self.paste_button.setEnabled(False)
        self.action_button.setText("取消")
        self.action_button.setProperty("cancel", True)
        self.action_button.style().unpolish(self.action_button)
        self.action_button.style().polish(self.action_button)
        self.action_button.setEnabled(True)

        self.worker = threading.Thread(
            target=self._download_worker,
            args=(url, self.cancel_event),
            name="x-video-download",
            daemon=True,
        )
        self.worker.start()

    def _download_worker(self, url: str, cancel_event: threading.Event) -> None:
        def callback(event: str, payload: Mapping[str, object]) -> None:
            self.bridge.event.emit(event, dict(payload))

        downloader = XVideoDownloader(self.download_dir, callback, cancel_event)
        try:
            result = downloader.download(url)
        except DownloadCancelled:
            self.bridge.event.emit("cancelled", {})
        except BaseException as exc:
            self.bridge.event.emit("error", {"message": friendly_error(exc)})
        else:
            self.bridge.event.emit("success", result)

    def _handle_event(self, event: str, payload: object) -> None:
        data: Mapping[str, object] = payload if isinstance(payload, Mapping) else {}
        if event == "analyzing":
            self._set_status(
                str(data.get("message") or "正在解析链接…"), "正在连接 X", PRIMARY
            )
        elif event == "progress":
            percent = data.get("percent")
            if percent is None:
                self.progress.setRange(0, 0)
            else:
                self.progress.setRange(0, 100)
                self.progress.setValue(int(float(percent)))
            detail = (
                f"{data.get('downloaded', '--')} / {data.get('total', '--')}"
                f"   ·   {data.get('speed', '--')}"
                f"   ·   剩余 {data.get('eta', '--')}"
            )
            self._set_status("正在下载最高画质视频…", detail, PRIMARY)
        elif event == "processing":
            self.progress.setRange(0, 0)
            self._set_status(
                str(data.get("message") or "正在处理视频…"), "即将完成", PRIMARY
            )
        elif event == "success":
            self.progress.setRange(0, 100)
            self.progress.setValue(100)
            title = str(data.get("title") or "视频")
            if len(title) > 48:
                title = title[:47] + "…"
            self._set_status("下载完成，可以继续粘贴下一个链接", title, SUCCESS)
            self._finish(reset_input=True)
            self.ready_timer.start()
        elif event == "cancelled":
            self.progress.setRange(0, 100)
            self.progress.setValue(0)
            self._set_status("下载已取消", "可以重新粘贴链接", MUTED)
            self._finish(reset_input=False)
        elif event == "error":
            self.progress.setRange(0, 100)
            self.progress.setValue(0)
            message = str(data.get("message") or "下载失败，请稍后重试")
            self._set_status("下载失败", message, DANGER)
            self._finish(reset_input=False)
            QMessageBox.critical(self, "下载失败", message)

    def _finish(self, reset_input: bool) -> None:
        self.busy = False
        self.link_entry.setEnabled(True)
        self.paste_button.setEnabled(True)
        self.action_button.setText("下载")
        self.action_button.setProperty("cancel", False)
        self.action_button.style().unpolish(self.action_button)
        self.action_button.style().polish(self.action_button)
        if reset_input:
            self.link_entry.clear()
        self.action_button.setEnabled(is_valid_x_url(self.link_entry.text()))
        self.link_entry.setFocus()
        self.link_entry.selectAll()

    def _reset_ready_status(self) -> None:
        if not self.busy and not self.link_entry.text().strip():
            self.progress.setRange(0, 100)
            self.progress.setValue(0)
            self._set_status(
                "粘贴公开的 X/Twitter 视频链接即可自动下载", "等待链接", "#9AA6B5"
            )

    def _set_status(self, status: str, detail: str, color: str) -> None:
        self.status_label.setText(status)
        self.detail_label.setText(detail)
        self._set_dot(color)

    def _set_dot(self, color: str) -> None:
        self.status_dot.setStyleSheet(f"background: {color}; border-radius: 5px;")

    def _show_warning(self, message: str) -> None:
        self._set_status("链接不可用", message, DANGER)
        QMessageBox.warning(self, "链接不可用", message)
        self.link_entry.setFocus()

    def _open_download_folder(self) -> None:
        try:
            self.download_dir.mkdir(parents=True, exist_ok=True)
            opened = QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.download_dir)))
            if not opened:
                raise OSError("系统未能打开下载文件夹")
        except OSError as exc:
            QMessageBox.critical(self, "无法打开文件夹", friendly_error(exc))

    def closeEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        if self.busy:
            answer = QMessageBox.question(
                self,
                "退出程序",
                "视频仍在下载，确定要退出吗？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        self.cancel_event.set()
        event.accept()


def main() -> int:
    if len(sys.argv) == 3 and sys.argv[1] == "--network-self-test":
        downloader = XVideoDownloader(
            Path.cwd(), lambda _event, _payload: None, threading.Event()
        )
        try:
            downloader.probe(sys.argv[2])
        except BaseException:
            return 2
        return 0

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(VERSION)
    app.setStyle("Fusion")
    window = XDownloaderWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
