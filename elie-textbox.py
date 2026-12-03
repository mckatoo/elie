#!/usr/bin/env python3
"""Caixa de texto multilinha do Élie (Fn+F12).

Aceita texto com quebra de linha e imagens coladas (Ctrl+V), arrastadas ou
anexadas. Devolve um JSON no stdout com `text` e `images`.
Ctrl+Enter envia; Esc cancela.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtGui import QCursor, QFont, QKeySequence, QPixmap, QShortcut
from PyQt6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}

STYLE = """
QDialog {
    background-color: #1b1f23;
    color: #e6e6e6;
    font-family: "Noto Sans", "DejaVu Sans";
    font-size: 13px;
}
QLabel {
    color: #e6e6e6;
}
QLabel#hint {
    color: #8b949e;
    font-size: 11px;
}
QPlainTextEdit {
    background-color: #23282d;
    color: #e6e6e6;
    border: 1px solid #3a4148;
    border-radius: 8px;
    padding: 8px;
    font-family: "JetBrains Mono", "Noto Sans Mono", monospace;
    font-size: 13px;
}
QPushButton {
    background-color: #2d3339;
    border: 1px solid #3a4148;
    border-radius: 7px;
    padding: 7px 16px;
}
QPushButton:hover {
    background-color: #384049;
}
QPushButton:default {
    background-color: #2f6f4f;
    border-color: #3f8f66;
}
QPushButton#removeThumb {
    background-color: #3a2020;
    border: 1px solid #6e2b2b;
    border-radius: 4px;
    padding: 0;
    font-size: 14px;
    font-weight: 700;
    color: #ffb3b3;
}
QPushButton#removeThumb:hover {
    background-color: #5a2a2a;
}
"""


class TextBox(QDialog):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Élie — pedido")
        self.resize(780, 560)
        self.setStyleSheet(STYLE)
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self.text = ""
        self.images: list[Path] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(8)

        title = QLabel("Digite o pedido para o OpenCode:")
        layout.addWidget(title)

        self.editor = QPlainTextEdit()
        self.editor.setPlaceholderText(
            "Ex.: analise esta imagem e explique o erro...\n\n"
            "Enter quebra linha. Ctrl+Enter envia. Ctrl+V cola imagem."
        )
        font = QFont("JetBrains Mono")
        font.setPointSizeF(11.0)
        self.editor.setFont(font)
        self.editor.setAcceptDrops(True)
        layout.addWidget(self.editor)

        image_bar = QHBoxLayout()
        self.images_label = QLabel("Imagens: nenhuma")
        self.images_label.setObjectName("hint")
        image_bar.addWidget(self.images_label)
        image_bar.addStretch(1)
        paste_button = QPushButton("Colar imagem")
        paste_button.clicked.connect(self.paste_image)
        image_bar.addWidget(paste_button)
        attach_button = QPushButton("Anexar imagem")
        attach_button.clicked.connect(self.attach_images)
        image_bar.addWidget(attach_button)
        self.clear_button = QPushButton("Limpar imagens")
        self.clear_button.clicked.connect(self.clear_images)
        self.clear_button.setVisible(False)
        image_bar.addWidget(self.clear_button)
        layout.addLayout(image_bar)

        self.thumbs_container = QWidget()
        self.thumbs = QHBoxLayout(self.thumbs_container)
        self.thumbs.setContentsMargins(0, 0, 0, 0)
        self.thumbs.setSpacing(6)
        layout.addWidget(self.thumbs_container)

        hint = QLabel(
            "Enter quebra linha  ·  Ctrl+Enter envia  ·  Ctrl+V cola imagem  ·  Esc cancela"
        )
        hint.setObjectName("hint")
        layout.addWidget(hint)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton("Cancelar")
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        send = QPushButton("Enviar")
        send.setDefault(True)
        send.clicked.connect(self.accept)
        buttons.addWidget(send)
        layout.addLayout(buttons)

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

    def clear_images(self) -> None:
        for path in self.images:
            self._delete_temp(path)
        self.images.clear()
        self.update_images()

    def update_images(self) -> None:
        while self.thumbs.count():
            item = self.thumbs.takeAt(0)
            widget = item.widget()
            if widget:
                widget.deleteLater()
        for index, path in enumerate(self.images):
            pixmap = QPixmap(str(path))
            card = QWidget()
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(0, 0, 0, 0)
            card_layout.setSpacing(2)

            thumb = QLabel()
            if pixmap.isNull():
                thumb.setText(path.name)
            else:
                thumb.setPixmap(
                    pixmap.scaled(
                        72,
                        54,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                )
            thumb.setToolTip(str(path))
            thumb.setStyleSheet("border: 1px solid #3a4148; border-radius: 4px;")
            card_layout.addWidget(thumb, alignment=Qt.AlignmentFlag.AlignHCenter)

            remove = QPushButton("×")
            remove.setObjectName("removeThumb")
            remove.setFixedSize(22, 22)
            remove.setToolTip("Remover esta imagem")
            remove.clicked.connect(
                lambda checked=False, idx=index: self.remove_image(idx)
            )
            card_layout.addWidget(remove, alignment=Qt.AlignmentFlag.AlignHCenter)

            self.thumbs.addWidget(card)
        self.thumbs.addStretch(1)
        count = len(self.images)
        self.images_label.setText(
            f"Imagens: {count}" if count else "Imagens: nenhuma"
        )
        self.clear_button.setVisible(count > 0)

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
        text = self.editor.toPlainText().strip()
        if not text and not self.images:
            return
        self.text = text
        super().accept()

    def reject(self) -> None:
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
