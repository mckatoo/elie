#!/usr/bin/env python3
"""Painel do Élie para o segundo monitor (PyQt6).

Mostra estado da voz, último pedido, última resposta e CPU/RAM.
Lê ~/.local/share/opencode-elie/status.json e o arquivo `muted`.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import socket
import sys
import time
from pathlib import Path

import psutil
from PyQt6.QtCore import QEvent, QLockFile, QSettings, QSize, Qt, QTimer
from PyQt6.QtGui import QFont, QIcon
from PyQt6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

BASE = Path.home() / ".local/share/opencode-elie"
STATUS_FILE = BASE / "status.json"
MUTED_FILE = BASE / "muted"
ZOOM_FILE = BASE / "dashboard-zoom"
GEO_FILE = BASE / "dashboard.ini"

log = logging.getLogger("elie-dashboard")
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    stream=sys.stderr,
)

STATES = {
    "idle": ("Ocioso", "#8b949e"),
    "listening": ("Ouvindo…", "#3498db"),
    "transcribing": ("Transcrevendo…", "#f1c40f"),
    "sending": ("Enviando…", "#f39c12"),
    "working": ("Trabalhando…", "#9b59b6"),
    "done": ("Concluído", "#2ecc71"),
    "error": ("Erro", "#e74c3c"),
}


def to_int(value) -> int | None:
    """Converte valores do QSettings (int ou texto) em inteiro."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def control_socket_path() -> Path:
    """Socket de controle compartilhado entre o daemon e os atalhos."""
    runtime = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp"))
    return runtime / f"opencode-elie-{os.getuid()}.sock"


def send_stop_tts() -> None:
    """Pede ao daemon para interromper a leitura de voz em curso.

    Tenta até 3 vezes: o socket pode não estar pronto logo após o boot.
    """
    payload = json.dumps({"action": "stop-tts"}, ensure_ascii=False).encode("utf-8")
    for attempt in range(3):
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                client.settimeout(1)
                client.connect(str(control_socket_path()))
                client.sendall(payload)
            log.info("stop-tts enviado ao daemon (tentativa %d)", attempt + 1)
            return
        except Exception as exc:
            log.debug("stop-tts tentativa %d falhou: %s", attempt + 1, exc)
            time.sleep(0.2)
    log.warning("stop-tts nao conseguiu entregar ao daemon apos 3 tentativas")

STYLE_TEMPLATE = """
QWidget {
    background-color: #1b1f23;
    color: #e6e6e6;
    font-family: "Noto Sans", "DejaVu Sans";
    font-size: @@BASE@@px;
}
QFrame#card {
    background-color: #23282d;
    border: 1px solid #2f353b;
    border-radius: 10px;
}
QLabel#title {
    font-size: @@TITLE@@px;
    font-weight: 700;
    letter-spacing: 2px;
}
QLabel#cardTitle {
    color: #9aa4ad;
    font-size: @@SMALL@@px;
    font-weight: 700;
    letter-spacing: 1px;
}
QLabel#hint {
    color: #6e7781;
    font-size: @@SMALL@@px;
}
QLabel#prompt {
    color: #e6e6e6;
    font-size: @@PROMPT@@px;
}
QLabel#replyProse {
    color: #e6e6e6;
    font-size: @@PROSE@@px;
}
QFrame#codeBlock {
    background-color: #141414;
    border: 1px solid #3a3a3a;
    border-radius: 8px;
}
QLabel#codeText {
    background: transparent;
    color: #b4b4b4;
    font-family: "JetBrains Mono", "Noto Sans Mono", monospace;
    font-size: @@CODE@@px;
}
QToolButton#copyCode {
    background-color: #23282d;
    border: 1px solid #3a4148;
    border-radius: 6px;
    color: #d8dee4;
    font-size: 14px;
}
QToolButton#copyCode:hover {
    background-color: #2d3339;
}
QScrollArea#replyScroll {
    background: transparent;
    border: none;
}
QWidget#replyContent {
    background: transparent;
}
QScrollArea#promptScroll {
    background: transparent;
    border: none;
}
QWidget#promptContent {
    background: transparent;
}
QPushButton {
    background-color: #2d3339;
    border: 1px solid #3a4148;
    border-radius: 7px;
    padding: 6px 12px;
}
QPushButton:hover {
    background-color: #384049;
}
QProgressBar {
    background-color: #1b2025;
    border: none;
    border-radius: 5px;
    height: 10px;
    text-align: center;
    color: #1b1f23;
    font-size: @@TINY@@px;
}
QProgressBar::chunk {
    background-color: #3498db;
    border-radius: 5px;
}
"""

BASE_WIDTH = 560
BASE_HEIGHT = 680


def stylesheet(scale: float) -> str:
    prompt = str(max(9, round(14 * scale)))
    prose = str(max(8, round(14 * scale)))
    code = str(max(8, round(13 * scale)))
    return (
        STYLE_TEMPLATE.replace("@@BASE@@", "13")
        .replace("@@TITLE@@", "24")
        .replace("@@SMALL@@", "11")
        .replace("@@PROMPT@@", prompt)
        .replace("@@PROSE@@", prose)
        .replace("@@CODE@@", code)
        .replace("@@TINY@@", "9")
    )



def split_code_blocks(text: str) -> list[tuple[str, str]]:
    """Separa prosa e blocos cercados por três crases.

    Aceita tanto o formato multi-linha quanto ```comando``` na mesma linha.
    """
    parts: list[tuple[str, str]] = []
    position = 0
    while position < len(text):
        start = text.find("```", position)
        if start < 0:
            parts.append(("text", text[position:]))
            break
        if start > position:
            parts.append(("text", text[position:start]))
        line_end = text.find("\n", start)
        if line_end < 0:
            close = text.find("```", start + 3)
            if close < 0:
                parts.append(("text", text[start:]))
                break
            parts.append(("code", text[start + 3 : close]))
            position = close + 3
            continue
        header = text[start + 3 : line_end]
        close_in_header = header.find("```")
        if close_in_header >= 0:
            parts.append(("code", header[:close_in_header]))
            position = start + 3 + close_in_header + 3
            continue
        close = text.find("```", line_end + 1)
        if close < 0:
            parts.append(("text", text[start:]))
            break
        parts.append(("code", text[line_end + 1 : close].rstrip("\n")))
        position = close + 3
    return parts


class Dashboard(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Élie — painel")
        self.zoom = self.load_zoom()
        self.settings = QSettings(str(GEO_FILE), QSettings.Format.IniFormat)
        self._geo_timer = QTimer(self)
        self._geo_timer.setSingleShot(True)
        self._geo_timer.timeout.connect(self.save_geometry)
        self._loading = True
        self._saved_frame = None
        self._pending_write = False
        self.restored = self.load_geometry()
        # No login, o layout dos monitores pode ainda estar sendo aplicado.
        # Espera a geometria salva voltar a ser válida antes de desistir dela.
        if self.restored and not self.geometry_on_screen():
            self.restored = self.wait_for_screen_layout()
        if self.restored:
            self.move_to_saved_screen()
        if not self.restored:
            self.resize(BASE_WIDTH, BASE_HEIGHT)
            # Center on primary screen
            app = QApplication.instance()
            if app and app.primaryScreen():
                screen_geom = app.primaryScreen().geometry()
                self.move(
                    (screen_geom.width() - BASE_WIDTH) // 2,
                    (screen_geom.height() - BASE_HEIGHT) // 2
                )
        self._loading = False

        self.setStyleSheet(stylesheet(self.zoom))
        self._last_status_update = 0.0
        self._last_stats = 0.0
        self._reply_text = ""
        self._working_since = None
        QApplication.instance().installEventFilter(self)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 14)
        root.setSpacing(12)

        header = QHBoxLayout()
        title = QLabel("ÉLIE")
        title.setObjectName("title")
        header.addWidget(title)
        header.addStretch(1)
        self.dot = QLabel()
        self.dot.setFixedSize(14, 14)
        self.dot.setStyleSheet("background-color: #2ecc71; border-radius: 7px;")
        header.addWidget(self.dot)
        self.state_label = QLabel("Ocioso")
        self.state_label.setStyleSheet("font-weight: 700;")
        header.addWidget(self.state_label)
        root.addLayout(header)

        voice_row = QHBoxLayout()
        self.voice_label = QLabel("Voz ligada")
        self.voice_label.setStyleSheet("color: #2ecc71; font-weight: 700;")
        voice_row.addWidget(self.voice_label)
        voice_row.addStretch(1)
        self.voice_button = QPushButton("Silenciar voz")
        self.voice_button.clicked.connect(self.toggle_voice)
        voice_row.addWidget(self.voice_button)
        self.stop_tts_button = QPushButton("⏹ Cancelar leitura")
        self.stop_tts_button.setToolTip("Interrompe a leitura de voz atual (Ctrl+Fn+F12)")
        self.stop_tts_button.clicked.connect(self.stop_tts)
        voice_row.addWidget(self.stop_tts_button)
        root.addLayout(voice_row)

        self.session_label = QLabel("Sessão: —")
        self.session_label.setObjectName("hint")
        root.addWidget(self.session_label)

        prompt_card, prompt_layout = self.card("ÚLTIMO PEDIDO")
        prompt_card.setFixedHeight(150)
        self.prompt_scroll = QScrollArea()
        self.prompt_scroll.setObjectName("promptScroll")
        self.prompt_scroll.setWidgetResizable(True)
        self.prompt_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.prompt_scroll.viewport().setStyleSheet("background: transparent;")
        self.prompt_content = QWidget()
        self.prompt_content.setObjectName("promptContent")
        self.prompt_layout = QVBoxLayout(self.prompt_content)
        self.prompt_layout.setContentsMargins(0, 0, 0, 0)
        self.prompt_layout.setSpacing(6)
        self.prompt_scroll.setWidget(self.prompt_content)
        prompt_layout.addWidget(self.prompt_scroll)
        root.addWidget(prompt_card)
        self._prompt_text = ""
        self.render_prompt("—")

        reply_card, reply_layout = self.card("ÚLTIMA RESPOSTA")
        self.reply_scroll = QScrollArea()
        self.reply_scroll.setObjectName("replyScroll")
        self.reply_scroll.setWidgetResizable(True)
        self.reply_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.reply_scroll.setMinimumHeight(220)
        self.reply_scroll.viewport().setStyleSheet("background: transparent;")
        self.reply_content = QWidget()
        self.reply_content.setObjectName("replyContent")
        self.reply_layout = QVBoxLayout(self.reply_content)
        self.reply_layout.setContentsMargins(0, 0, 0, 0)
        self.reply_layout.setSpacing(10)
        self.reply_scroll.setWidget(self.reply_content)
        reply_layout.addWidget(self.reply_scroll)
        root.addWidget(reply_card, 1)
        self._reply_text = "Aguardando o primeiro pedido…"
        self.render_reply(self._reply_text)

        stats = QHBoxLayout()
        stats.addWidget(self.stat_block("CPU", "cpu"))
        stats.addWidget(self.stat_block("RAM", "ram"))
        root.addLayout(stats)

        hint = QLabel(
            "Ctrl+Scroll: tamanho do texto  ·  Ctrl+0: 100%  ·  F9: voz  ·  F12: ouvir  ·  Fn+F12: texto"
        )
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        root.addWidget(hint)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(500)
        self.refresh()

    def load_geometry(self) -> bool:
        """Carrega posição/tamanho em pixels, migrando o formato @ByteArray."""
        values = {
            key: to_int(self.settings.value(key))
            for key in ("x", "y", "width", "height")
        }
        if (
            None not in values.values()
            and values["width"] > 0
            and values["height"] > 0
        ):
            saved = (values["x"], values["y"], values["width"], values["height"])
            if to_int(self.settings.value("version")) == 2:
                # Formato atual: os valores já incluem a moldura da janela.
                self._saved_frame = saved
                # Aproximação inicial; a moldura só é conhecida após o show.
                self.setGeometry(*saved)
            else:
                # Versão anterior gravava a área interna (sem moldura).
                self.setGeometry(*saved)
                self._pending_write = True
            return True
        # Formato antigo: QSettings gravava saveGeometry() como @ByteArray.
        old = self.settings.value("geometry")
        if old is not None and self.restoreGeometry(old):
            self._pending_write = True
            return True
        return False

    def screen_name_for_rect(self, rect) -> str:
        app = QApplication.instance()
        if app:
            center = rect.center()
            for screen in app.screens():
                if screen.geometry().contains(center):
                    return screen.name()
        return ""

    def write_geometry(self) -> None:
        # frameGeometry() inclui a moldura/título: é o que o usuário enxerga
        # e consegue conferir na tela (geometry() seria só a área interna).
        frame = self.frameGeometry()
        self.settings.setValue("version", 2)
        self.settings.setValue("screen", self.screen_name_for_rect(frame))
        self.settings.setValue("x", frame.x())
        self.settings.setValue("y", frame.y())
        self.settings.setValue("width", frame.width())
        self.settings.setValue("height", frame.height())
        self.settings.remove("geometry")
        self.settings.sync()

    def save_geometry(self) -> None:
        if self._loading:
            return
        self.write_geometry()

    def geometry_on_screen(self) -> bool:
        app = QApplication.instance()
        if not app:
            return False
        rect = self.frameGeometry()
        return any(
            screen.geometry().contains(rect) or screen.geometry().intersects(rect)
            for screen in app.screens()
        )

    def wait_for_screen_layout(self, timeout: float = 15.0) -> bool:
        """Espera o layout de monitores ficar pronto no login."""
        app = QApplication.instance()
        if not app:
            return False
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.geometry_on_screen():
                return True
            app.processEvents()
            time.sleep(0.25)
        return self.geometry_on_screen()

    def move_to_saved_screen(self) -> None:
        """Se o monitor salvo ainda existir, mantém a janela nele."""
        name = str(self.settings.value("screen") or "").strip()
        app = QApplication.instance()
        if not name or not app:
            return
        target = next(
            (s for s in app.screens() if s.name().lower() == name.lower()), None
        )
        if target is None or target.geometry().contains(self.frameGeometry().center()):
            return
        geo = target.availableGeometry()
        self.move(
            geo.center().x() - self.width() // 2,
            geo.center().y() - self.height() // 2,
        )

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._saved_frame is not None or self._pending_write:
            QTimer.singleShot(0, self._apply_frame_geometry)

    def _apply_frame_geometry(self, attempt: int = 0) -> None:
        """Ajusta a área interna para a moldura bater com os pixels salvos."""
        if self.isFullScreen():
            self._saved_frame = None
            self._pending_write = False
            return
        handle = self.windowHandle()
        margins = handle.frameMargins() if handle else None
        decorated = margins is not None and bool(
            margins.left() or margins.top() or margins.right() or margins.bottom()
        )
        # A decoração da janela pode demorar alguns milissegundos no login.
        if not decorated and attempt < 20:
            QTimer.singleShot(
                50, lambda: self._apply_frame_geometry(attempt + 1)
            )
            return
        left = margins.left() if margins else 0
        top = margins.top() if margins else 0
        right = margins.right() if margins else 0
        bottom = margins.bottom() if margins else 0
        if self._saved_frame is not None:
            x, y, width, height = self._saved_frame
            self.setGeometry(
                x + left,
                y + top,
                width - left - right,
                height - top - bottom,
            )
            self._saved_frame = None
        if self._pending_write:
            self._pending_write = False
            self.write_geometry()

    def moveEvent(self, event):
        super().moveEvent(event)
        self._geo_timer.start(500)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._geo_timer.start(500)

    def closeEvent(self, event):
        self.save_geometry()
        super().closeEvent(event)

    def load_zoom(self) -> float:
        try:
            value = float(ZOOM_FILE.read_text(encoding="utf-8").strip())
            return max(0.8, min(4.0, value))
        except Exception:
            return 1.0

    def save_zoom(self) -> None:
        try:
            ZOOM_FILE.write_text(f"{self.zoom:.2f}", encoding="utf-8")
        except Exception:
            pass

    def set_zoom(self, value: float) -> None:
        value = max(0.8, min(4.0, round(value, 2)))
        if abs(value - self.zoom) < 0.001:
            return
        self.zoom = value
        self.setStyleSheet(stylesheet(self.zoom))
        self.save_zoom()

    def change_zoom(self, delta: float) -> None:
        self.set_zoom(self.zoom + delta)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Wheel and (
            event.modifiers() & Qt.KeyboardModifier.ControlModifier
        ):
            delta = event.angleDelta().y()
            if delta:
                self.change_zoom(0.1 if delta > 0 else -0.1)
            return True
        return super().eventFilter(obj, event)

    def keyPressEvent(self, event):
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            if event.key() in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
                self.change_zoom(0.1)
                return
            if event.key() == Qt.Key.Key_Minus:
                self.change_zoom(-0.1)
                return
            if event.key() == Qt.Key.Key_0:
                self.set_zoom(1.0)
                return
        super().keyPressEvent(event)

    def clear_reply(self) -> None:
        while self.reply_layout.count():
            item = self.reply_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

    def add_prose(self, text: str, layout: QVBoxLayout | None = None, object_name: str = "replyProse") -> None:
        target = layout if layout is not None else self.reply_layout
        label = QLabel(text)
        label.setObjectName(object_name)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        target.addWidget(label)

    def add_code(self, text: str, layout: QVBoxLayout | None = None) -> None:
        target = layout if layout is not None else self.reply_layout
        frame = QFrame()
        frame.setObjectName("codeBlock")
        box = QHBoxLayout(frame)
        box.setContentsMargins(16, 8, 12, 10)
        box.setSpacing(6)

        label = QLabel(text)
        label.setObjectName("codeText")
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        box.addWidget(label, 1)

        copy_button = QToolButton(frame)
        copy_button.setObjectName("copyCode")
        copy_button.setText("⧉")
        copy_button.setToolTip("Copiar código")
        copy_button.setCursor(Qt.CursorShape.PointingHandCursor)
        copy_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        copy_button.setFixedSize(22, 22)
        icon = QIcon.fromTheme("edit-copy")
        if not icon.isNull():
            copy_button.setIcon(icon)
            copy_button.setIconSize(QSize(14, 14))
            copy_button.setText("")
        copy_button.clicked.connect(
            lambda checked=False, value=text, button=copy_button: self.copy_code(
                value, button
            )
        )
        box.addWidget(copy_button, 0, Qt.AlignmentFlag.AlignTop)
        target.addWidget(frame)

    def copy_code(self, text: str, button: QToolButton) -> None:
        QApplication.clipboard().setText(text)
        button.setToolTip("Copiado!")

        def reset() -> None:
            try:
                button.setToolTip("Copiar código")
            except RuntimeError:
                pass

        QTimer.singleShot(1500, reset)

    def render_reply(self, text: str) -> None:
        self.clear_reply()
        text = text or "Aguardando o primeiro pedido…"
        for kind, value in split_code_blocks(text):
            if kind == "code":
                if value.strip():
                    self.add_code(value)
            elif value.strip():
                self.add_prose(value.strip("\n"))
        self.reply_layout.addStretch(1)
        self.reply_scroll.verticalScrollBar().setValue(0)

    def clear_prompt(self) -> None:
        while self.prompt_layout.count():
            item = self.prompt_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

    def render_prompt(self, text: str) -> None:
        self.clear_prompt()
        text = text or "—"
        for kind, value in split_code_blocks(text):
            if kind == "code":
                if value.strip():
                    self.add_code(value, self.prompt_layout)
            elif value.strip():
                self.add_prose(value.strip("\n"), self.prompt_layout, "prompt")
        self.prompt_layout.addStretch(1)
        self.prompt_scroll.verticalScrollBar().setValue(0)

    def card(self, title_text: str):
        card = QFrame()
        card.setObjectName("card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(6)
        title = QLabel(title_text)
        title.setObjectName("cardTitle")
        layout.addWidget(title)
        return card, layout

    def stat_block(self, title_text: str, key: str) -> QFrame:
        card, layout = self.card(title_text)
        bar = QProgressBar()
        bar.setRange(0, 100)
        bar.setTextVisible(False)
        bar.setFixedHeight(10)
        layout.addWidget(bar)
        value = QLabel("—")
        value.setStyleSheet("color: #9aa4ad; font-size: 11px;")
        layout.addWidget(value)
        if key == "cpu":
            self.cpu_bar, self.cpu_value = bar, value
        else:
            self.ram_bar, self.ram_value = bar, value
        return card

    def read_status(self) -> dict:
        try:
            return json.loads(STATUS_FILE.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def toggle_voice(self) -> None:
        if MUTED_FILE.exists():
            MUTED_FILE.unlink(missing_ok=True)
        else:
            MUTED_FILE.touch()
        self.refresh()

    def stop_tts(self) -> None:
        """Interrompe a leitura de voz em curso."""
        send_stop_tts()

    def refresh(self) -> None:
        status = self.read_status()
        muted = MUTED_FILE.exists()

        state = status.get("state", "idle")
        label, color = STATES.get(state, (state or "Ocioso", "#8b949e"))
        if state == "working":
            if self._working_since is None:
                self._working_since = time.monotonic()
            minutes = int((time.monotonic() - self._working_since) // 60)
            if minutes >= 1:
                label = f"{label} · {minutes} min"
        else:
            self._working_since = None
        if muted and state not in {"error"}:
            label = f"{label} · mudo"
        self.state_label.setText(label)
        self.state_label.setStyleSheet(f"font-weight: 700; color: {color};")

        self.dot.setStyleSheet(
            f"background-color: {'#e74c3c' if muted else '#2ecc71'}; border-radius: 7px;"
        )
        self.voice_label.setText("Voz desligada" if muted else "Voz ligada")
        self.voice_label.setStyleSheet(
            f"color: {'#e74c3c' if muted else '#2ecc71'}; font-weight: 700;"
        )
        self.voice_button.setText("Ativar voz" if muted else "Silenciar voz")

        prompt = str(status.get("prompt") or "—")
        if prompt != self._prompt_text:
            self._prompt_text = prompt
            self.render_prompt(prompt)

        reply = status.get("reply") or ""
        if status.get("error") and not reply:
            reply = f"Erro: {status['error']}"
        if reply != self._reply_text:
            self._reply_text = reply
            self.render_reply(reply or "Aguardando o primeiro pedido…")

        session = status.get("session") or "—"
        self.session_label.setText(f"Sessão: {session}")

        now = time.monotonic()
        if now - self._last_stats >= 1.0:
            self._last_stats = now
            cpu = psutil.cpu_percent(interval=None)
            ram = psutil.virtual_memory().percent
            self.cpu_bar.setValue(int(cpu))
            self.ram_bar.setValue(int(ram))
            self.cpu_value.setText(f"{cpu:.0f}%")
            self.ram_value.setText(f"{ram:.0f}%")


def main() -> None:
    parser = argparse.ArgumentParser(description="Painel do Élie (PyQt6)")
    parser.add_argument("--screen", type=int, help="monitor (1 = primeiro, 2 = segundo...)")
    parser.add_argument("--fullscreen", action="store_true", help="tela cheia no monitor escolhido")
    parser.add_argument("--always-on-top", action="store_true", help="manter acima das janelas")
    parser.add_argument("--screen-name", help="nome do monitor (ex.: DP-2)")
    parser.add_argument("--screen-wait", type=float, default=15.0, help="segundos esperando o monitor aparecer")
    parser.add_argument("--screenshot", type=Path, help="salva um PNG e sai (para teste)")
    parser.add_argument("--list-screens", action="store_true", help="lista os monitores e sai")
    args = parser.parse_args()

    app = QApplication(sys.argv)
    app.setStyle("Fusion")

    lock = None
    if not args.screenshot and not args.list_screens:
        # Uma instância por sessão gráfica: permite o painel coexistir entre
        # uma sessão Xfce e uma sessão KDE abertas ao mesmo tempo.
        session = (
            os.environ.get("XDG_SESSION_ID")
            or os.environ.get("DISPLAY", "0").replace(":", "")
            or "0"
        )
        lock = QLockFile(str(BASE / f"dashboard-{session}.lock"))
        # Permite que uma instância travada (processo morto sem liberar o lock)
        # seja substituída apos 5 segundos, evitando que o painel fique
        # impossibilitado de abrir apos um encerramento abrupto.
        lock.setStaleLockTime(5000)
        if not lock.tryLock(100):
            print("Painel do Élie já está aberto.")
            return

    window = Dashboard()
    if args.always_on_top:
        window.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)

    screens = app.screens()
    if args.list_screens:
        for index, item in enumerate(screens, 1):
            geo = item.geometry()
            print(f"{index}: {item.name()} {geo.width()}x{geo.height()}")
        return

    def find_screen(items):
        if args.screen_name:
            # Aceita lista separada por vírgula: no Wayland os nomes são
            # DP-1/DP-2; no X11 (Xorg) aparecem como DisplayPort-0/1.
            wanted = [n.strip().lower() for n in args.screen_name.split(",") if n.strip()]
            for item in items:
                if item.name().lower() in wanted:
                    return item
            for item in items:
                if any(item.name().lower().startswith(w) for w in wanted):
                    return item
        if args.screen and 1 <= args.screen <= len(items):
            return items[args.screen - 1]
        return None

    explicit = bool(args.screen or args.screen_name)
    screen = None
    if explicit and not args.screenshot:
        deadline = time.monotonic() + max(0.0, args.screen_wait)
        while True:
            screen = find_screen(app.screens())
            if screen or time.monotonic() >= deadline:
                break
            app.processEvents()
            time.sleep(0.25)
    if screen is None:
        screen = app.primaryScreen()

    if args.screenshot:
        window.show()
        app.processEvents()
        window.grab().save(str(args.screenshot))
        return

    force = explicit and screen is not None
    if screen and (force or not window.restored):
        window.setScreen(screen)
        geo = screen.availableGeometry()
        window.resize(
            min(window.width(), geo.width() - 40),
            min(window.height(), geo.height() - 80),
        )

    if args.fullscreen:
        window.showFullScreen()
    else:
        window.show()
        if screen and (force or not window.restored):
            center = screen.availableGeometry().center()
            window.move(
                center.x() - window.width() // 2,
                center.y() - window.height() // 2,
            )

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
