#!/usr/bin/env python3
"""Caixa de pedido do Élie (Fn+F12) no estilo do composer do OpenCode.

Aceita texto multilinha, imagens (Ctrl+V/arrastar/anexar) e ditado local
com o botão Dictate. Devolve JSON no stdout com `text` e `images`.
Ctrl+Enter envia; Esc cancela.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import wave
from pathlib import Path

import numpy as np
from PyQt6.QtCore import QEvent, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QCursor, QFont, QKeySequence, QPixmap, QShortcut
from PyQt6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

BASE = Path.home() / ".local/share/opencode-elie"
CONFIG_PATH = Path.home() / ".config/opencode-elie/config.json"
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}

STYLE = """
QDialog {
    background-color: #0d0d0d;
    color: #e6e6e6;
    font-family: "Noto Sans", "DejaVu Sans";
    font-size: 13px;
}
QLabel {
    color: #e6e6e6;
    font-family: "Noto Sans", "DejaVu Sans";
}
QLabel#hint {
    color: #8a8a8a;
    font-family: "Noto Sans", "DejaVu Sans";
    font-size: 11px;
}
QFrame#composer {
    background-color: #1c1c1c;
    border: 1px solid #333333;
    border-radius: 12px;
}
QFrame#imageChip {
    background-color: #232323;
    border: 1px solid #333333;
    border-radius: 8px;
}
QLabel#chipName {
    color: #9aa0a6;
    font-size: 11px;
    font-family: "Noto Sans", "DejaVu Sans";
}
QPlainTextEdit#composerEditor {
    background: transparent;
    border: none;
    color: #e6e6e6;
    padding: 0;
    font-family: "Noto Sans", "DejaVu Sans";
    font-size: 15px;
}
QPushButton#dictateButton {
    background-color: #232323;
    border: 1px solid #333333;
    border-radius: 8px;
    padding: 5px 12px;
    color: #c0c0c0;
    font-size: 12px;
}
QPushButton#dictateButton:hover {
    background-color: #2a2a2a;
}
QPushButton#dictateButton[recording="true"] {
    border-color: #e74c3c;
    color: #ffb3b3;
}
QToolButton#plusButton {
    background: transparent;
    border: none;
    color: #9aa0a6;
    font-size: 19px;
}
QToolButton#plusButton:hover {
    color: #e6e6e6;
}
QLabel#chipThumb {
    background-color: #161616;
    border: 1px solid #333333;
    border-radius: 6px;
}
QToolButton#removeThumb {
    background-color: #333333;
    border: 1px solid #454545;
    border-radius: 9px;
    padding: 0;
    font-size: 12px;
    font-weight: 700;
    color: #b0b0b0;
}
QToolButton#removeThumb:hover {
    background-color: #454545;
    color: #ffffff;
}
QPushButton#sendButton {
    background-color: #f5f5f5;
    color: #111111;
    border: none;
    border-radius: 16px;
    font-size: 18px;
    font-weight: 700;
}
QPushButton#sendButton:hover {
    background-color: #ffffff;
}
QPushButton#sendButton:disabled {
    background-color: #555555;
    color: #999999;
}
"""


def load_config() -> dict:
    cfg: dict = {}
    try:
        cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception:
        pass
    for key in ("opencodeBin", "whisperBin", "whisperModel", "voskModel", "templateDir", "backupPath"):
        value = cfg.get(key)
        if isinstance(value, str):
            cfg[key] = os.path.expanduser(os.path.expandvars(value))
    return cfg


def clean_transcript(text: str) -> str:
    text = re.sub(r"\[[A-ZÀ-Ú_ ]{2,}\]", " ", text)
    text = text.replace("♪", " ")
    return re.sub(r"\s+", " ", text).strip()


class TextBox(QDialog):
    transcript_ready = pyqtSignal(str)
    transcription_failed = pyqtSignal(str)

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Élie — pedido")
        self.resize(820, 380)
        self.setStyleSheet(STYLE)
        # Sem WindowStaysOnTopHint: a janela em foco fica na frente. A caixa
        # ainda abre em primeiro plano por ser nova; ao focar o painel, ele
        # sobe e a caixa vai para trás.

        self.text = ""
        self.images: list[Path] = []
        self._recording = False
        self._transcribing = False
        self._record_proc: subprocess.Popen | None = None
        self._record_chunks: list[bytes] = []
        self._max_timer: QTimer | None = None
        self.transcript_ready.connect(self._insert_transcript)
        self.transcription_failed.connect(self._dictation_error)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 14)
        root.setSpacing(8)

        toolbar = QHBoxLayout()
        self.dictate_button = QPushButton("Dictate")
        self.dictate_button.setObjectName("dictateButton")
        self.dictate_button.setToolTip("Ditar pelo microfone")
        self.dictate_button.clicked.connect(self.toggle_dictation)
        toolbar.addWidget(self.dictate_button)
        toolbar.addStretch(1)
        toolbar_hint = QLabel("Ctrl+Enter envia  ·  Esc cancela")
        toolbar_hint.setObjectName("hint")
        toolbar.addWidget(toolbar_hint)
        root.addLayout(toolbar)

        self.composer = QFrame()
        self.composer.setObjectName("composer")
        composer_layout = QVBoxLayout(self.composer)
        composer_layout.setContentsMargins(14, 12, 14, 12)
        composer_layout.setSpacing(8)

        self.thumbs_container = QWidget()
        self.thumbs = QHBoxLayout(self.thumbs_container)
        self.thumbs.setContentsMargins(0, 0, 0, 0)
        self.thumbs.setSpacing(6)
        composer_layout.addWidget(self.thumbs_container)

        self.editor = QPlainTextEdit()
        self.editor.setObjectName("composerEditor")
        self.editor.setPlaceholderText(
            "Pergunte qualquer coisa…\nCtrl+Enter envia · Ctrl+V cola imagem"
        )
        editor_font = QFont("Noto Sans")
        editor_font.setPointSizeF(11.0)
        self.editor.setFont(editor_font)
        self.editor.setMinimumHeight(110)
        self.editor.document().setDocumentMargin(0)
        self.editor.setAcceptDrops(True)
        composer_layout.addWidget(self.editor, 1)

        footer = QHBoxLayout()
        self.plus_button = QToolButton()
        self.plus_button.setObjectName("plusButton")
        self.plus_button.setText("+")
        self.plus_button.setToolTip("Anexar imagem")
        self.plus_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.plus_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.plus_button.setFixedSize(28, 28)
        self.plus_button.clicked.connect(self.attach_images)
        footer.addWidget(self.plus_button)

        footer_label = QLabel("Élie · OpenCode")
        footer_label.setObjectName("hint")
        footer.addWidget(footer_label)
        footer.addStretch(1)

        self.send_button = QPushButton("↑")
        self.send_button.setObjectName("sendButton")
        self.send_button.setToolTip("Enviar (Ctrl+Enter)")
        self.send_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.send_button.setFixedSize(32, 32)
        self.send_button.setDefault(True)
        self.send_button.clicked.connect(self.accept)
        footer.addWidget(self.send_button)
        composer_layout.addLayout(footer)

        root.addWidget(self.composer, 1)

        for sequence in ("Ctrl+Return", "Ctrl+Enter"):
            shortcut = QShortcut(QKeySequence(sequence), self)
            shortcut.activated.connect(self.accept)

        self.editor.installEventFilter(self)
        self.installEventFilter(self)
        self.editor.setFocus()

    def _add_path(self, path: Path) -> bool:
        if path.suffix.lower() not in IMAGE_SUFFIXES or not path.is_file():
            return False
        self.images.append(path)
        return True

    def _add_clipboard(self) -> bool:
        clipboard = QApplication.clipboard()
        mime = clipboard.mimeData()
        added = False
        if mime.hasImage():
            image = clipboard.image()
            if not image.isNull():
                path = Path(
                    tempfile.mkstemp(prefix="elie-img-", suffix=".png", dir="/tmp")[1]
                )
                if image.save(str(path), "PNG"):
                    self.images.append(path)
                    added = True
        elif mime.hasUrls():
            for url in mime.urls():
                if url.isLocalFile() and self._add_path(Path(url.toLocalFile())):
                    added = True
        if added:
            self.update_images()
        return added

    def paste_image(self) -> bool:
        return self._add_clipboard()

    def attach_images(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "Escolher imagens",
            "",
            "Imagens (*.png *.jpg *.jpeg *.webp *.gif *.bmp)",
        )
        added = False
        for item in files:
            if self._add_path(Path(item)):
                added = True
        if added:
            self.update_images()

    def _delete_temp(self, path: Path) -> None:
        try:
            if path.name.startswith("elie-img-") and path.parent == Path("/tmp"):
                path.unlink(missing_ok=True)
        except Exception:
            pass

    def remove_image(self, index: int) -> None:
        try:
            path = self.images.pop(index)
        except IndexError:
            return
        self._delete_temp(path)
        self.update_images()

    def update_images(self) -> None:
        while self.thumbs.count():
            item = self.thumbs.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

        for index, path in enumerate(self.images):
            chip = QFrame()
            chip.setObjectName("imageChip")
            chip.setFixedWidth(142)
            chip_layout = QVBoxLayout(chip)
            chip_layout.setContentsMargins(6, 5, 6, 6)
            chip_layout.setSpacing(4)

            header = QHBoxLayout()
            header.setContentsMargins(0, 0, 0, 0)
            header.setSpacing(4)
            name = QLabel(path.name)
            name.setObjectName("chipName")
            name.setToolTip(str(path))
            name.setMaximumWidth(100)
            header.addWidget(name)
            header.addStretch(1)

            remove = QToolButton()
            remove.setObjectName("removeThumb")
            remove.setText("×")
            remove.setFixedSize(18, 18)
            remove.setToolTip("Remover imagem")
            remove.setCursor(Qt.CursorShape.PointingHandCursor)
            remove.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            remove.clicked.connect(
                lambda checked=False, idx=index: self.remove_image(idx)
            )
            header.addWidget(remove)
            chip_layout.addLayout(header)

            thumb = QLabel()
            thumb.setObjectName("chipThumb")
            thumb.setFixedSize(128, 68)
            thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
            pixmap = QPixmap(str(path))
            if pixmap.isNull():
                thumb.setText("imagem")
            else:
                thumb.setPixmap(
                    pixmap.scaled(
                        126,
                        66,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                )
            chip_layout.addWidget(thumb)

            self.thumbs.addWidget(chip)

        self.thumbs.addStretch(1)

    def _set_recording_style(self, value: bool) -> None:
        self.dictate_button.setProperty("recording", value)
        self.dictate_button.style().unpolish(self.dictate_button)
        self.dictate_button.style().polish(self.dictate_button)
        self.dictate_button.update()

    def toggle_dictation(self) -> None:
        if self._transcribing:
            return
        if self._recording:
            self.stop_dictation()
            return

        try:
            self._record_proc = subprocess.Popen(
                [
                    "parec",
                    "--format=s16le",
                    "--rate=16000",
                    "--channels=1",
                    "--raw",
                    "--latency-msec=50",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                bufsize=0,
            )
        except Exception as exc:
            self.dictate_button.setToolTip(f"Microfone indisponível: {exc}")
            return

        self._record_chunks = []
        self._recording = True
        self.dictate_button.setText("Parar")
        self.dictate_button.setToolTip("Parar gravação e transcrever")
        self._set_recording_style(True)
        threading.Thread(target=self._read_mic, daemon=True).start()

        self._max_timer = QTimer(self)
        self._max_timer.setSingleShot(True)
        self._max_timer.timeout.connect(self.stop_dictation)
        self._max_timer.start(20000)

    def _read_mic(self) -> None:
        proc = self._record_proc
        if proc is None or proc.stdout is None:
            return
        try:
            while True:
                data = proc.stdout.read(3200)
                if not data:
                    break
                self._record_chunks.append(data)
        except Exception:
            pass

    def stop_dictation(self) -> None:
        if not self._recording:
            return
        self._recording = False
        self._set_recording_style(False)
        if self._max_timer is not None:
            self._max_timer.stop()

        proc = self._record_proc
        self._record_proc = None
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

        data = b"".join(self._record_chunks)
        self._record_chunks = []
        if len(data) < 3200:
            self.dictate_button.setText("Dictate")
            self.dictate_button.setToolTip("Ditar pelo microfone")
            return

        self._transcribing = True
        self.dictate_button.setText("Transcrevendo…")
        self.dictate_button.setEnabled(False)
        threading.Thread(target=self._transcribe, args=(data,), daemon=True).start()

    def _transcribe(self, data: bytes) -> None:
        wav_path: Path | None = None
        out_base: Path | None = None
        try:
            wav_path = Path(
                tempfile.mkstemp(prefix="elie-dict-", suffix=".wav", dir="/tmp")[1]
            )
            samples = np.frombuffer(data, dtype=np.int16).astype(np.float32)
            peak = float(np.abs(samples).max()) if len(samples) else 0.0
            if peak > 0:
                gain = min(24.0, (0.9 * 32768.0) / peak)
                samples = np.clip(samples * gain, -32768, 32767)
            with wave.open(str(wav_path), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(16000)
                wf.writeframes(samples.astype(np.int16).tobytes())

            cfg = load_config()
            binary = Path(
                cfg.get(
                    "whisperBin",
                    str(
                        Path.home()
                        / ".local/share/opencode-voice-dictation/whisper.cpp/whisper-bin-ubuntu-x64/whisper-cli"
                    ),
                )
            )
            model = cfg.get(
                "whisperModel",
                str(
                    Path.home()
                    / ".local/share/opencode-voice-dictation/whisper.cpp/ggml-small-q5_1.bin"
                ),
            )
            env = os.environ.copy()
            env["LD_LIBRARY_PATH"] = str(binary.parent) + (
                ":" + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else ""
            )
            out_base = wav_path.with_suffix("")
            subprocess.run(
                [
                    str(binary),
                    "-m", str(model),
                    "-f", str(wav_path),
                    "-l", str(cfg.get("language", "pt")),
                    "-t", str(cfg.get("whisperThreads", 2)),
                    "-nt",
                    "-np",
                    "-otxt",
                    "-of", str(out_base),
                ],
                env=env,
                check=True,
                timeout=180,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            txt = Path(str(out_base) + ".txt")
            text = clean_transcript(txt.read_text(encoding="utf-8")) if txt.exists() else ""
            self.transcript_ready.emit(text)
        except Exception as exc:
            self.transcription_failed.emit(str(exc))
        finally:
            if wav_path is not None:
                wav_path.unlink(missing_ok=True)
            if out_base is not None:
                Path(str(out_base) + ".txt").unlink(missing_ok=True)

    def _insert_transcript(self, text: str) -> None:
        self._transcribing = False
        self.dictate_button.setEnabled(True)
        self.dictate_button.setText("Dictate")
        self.dictate_button.setToolTip("Ditar pelo microfone")
        if text:
            current = self.editor.toPlainText()
            prefix = " " if current and not current.endswith((" ", "\n")) else ""
            self.editor.insertPlainText(prefix + text)
            self.editor.setFocus()
        else:
            self.dictate_button.setToolTip("Não entendi o áudio")

    def _dictation_error(self, message: str) -> None:
        self._transcribing = False
        self.dictate_button.setEnabled(True)
        self.dictate_button.setText("Dictate")
        self.dictate_button.setToolTip(f"Erro no ditado: {message}")

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.KeyPress:
            if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                if event.key() == Qt.Key.Key_V:
                    if self.paste_image():
                        return True
                if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    self.accept()
                    return True
        if event.type() == QEvent.Type.Drop:
            mime = event.mimeData()
            added = False
            if mime.hasUrls():
                for url in mime.urls():
                    if url.isLocalFile() and self._add_path(Path(url.toLocalFile())):
                        added = True
            if added:
                self.update_images()
                return True
        return super().eventFilter(obj, event)

    def accept(self) -> None:
        if self._recording:
            self.stop_dictation()
            return
        if self._transcribing:
            return
        text = self.editor.toPlainText().strip()
        if not text and not self.images:
            return
        self.text = text
        super().accept()

    def reject(self) -> None:
        if self._recording:
            self.stop_dictation()
        for path in self.images:
            self._delete_temp(path)
        super().reject()


def cleanup_old_images() -> None:
    cutoff = time.time() - 86400
    for path in Path("/tmp").glob("elie-img-*.png"):
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink()
        except Exception:
            pass


def kwin_active_output() -> str:
    try:
        result = subprocess.run(
            ["qdbus6", "org.kde.KWin", "/KWin", "org.kde.KWin.activeOutputName"],
            capture_output=True,
            text=True,
            timeout=2,
        )
        if result.returncode == 0:
            return result.stdout.strip()
    except Exception:
        pass
    return ""


def main() -> int:
    cleanup_old_images()
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    output_name = kwin_active_output()
    dialog = TextBox()
    target = next(
        (item for item in app.screens() if item.name() == output_name), None
    )
    if target is None:
        target = app.screenAt(QCursor.pos()) or app.primaryScreen()
    if target is not None:
        dialog.setScreen(target)
        area = target.availableGeometry()
        dialog.move(
            area.center().x() - dialog.width() // 2,
            area.center().y() - dialog.height() // 2,
        )
    if dialog.exec() == QDialog.DialogCode.Accepted:
        payload = {
            "text": dialog.text,
            "images": [str(item) for item in dialog.images],
        }
        sys.stdout.write(json.dumps(payload, ensure_ascii=False))
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
