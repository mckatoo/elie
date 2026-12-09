#!/usr/bin/env python3
"""Indicador do Élie na bandeja do XFCE: verde = voz ligada, vermelho = desligada.

Usa pystray + Pillow para criar o ícone do system tray diretamente via GTK,
sem depender do protocolo StatusNotifierItem (que o XFCE 4.20 não renderiza
de forma confiável).

Clique esquerdo no ícone alterna a voz. O estado é o mesmo arquivo `muted`
usado pelo daemon e pelo comando `elie-voice`.
"""

from __future__ import annotations

import logging
import os
import sys
import threading
import time
from pathlib import Path

import pystray
from PIL import Image, ImageDraw
from pystray import MenuItem as Item

BASE = Path.home() / ".local/share/opencode-elie"
MUTED = BASE / "muted"

log = logging.getLogger("elie-tray")
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    stream=sys.stderr,
)


def is_muted() -> bool:
    return MUTED.exists()


def make_image(muted: bool) -> Image.Image:
    """Desenha um círculo verde (voz ligada) ou vermelho (voz desligada).

    O fundo usa a cor do tema do painel XFCE (cinza escuro) em vez de
    transparência pura, pois o pystray/X11 nem sempre preserva o canal
    alpha corretamente, resultando em fundo preto.
    """
    size = 64
    # Cinza escuro do tema Breeze Dark / painel XFCE padrão
    bg = (54, 57, 63, 255)
    image = Image.new("RGBA", (size, size), bg)
    draw = ImageDraw.Draw(image)
    center = size // 2
    radius = int(size * 0.42)
    color = (231, 76, 60, 255) if muted else (46, 204, 113, 255)
    draw.ellipse(
        [center - radius, center - radius, center + radius, center + radius],
        fill=color,
    )
    return image


class Tray:
    """Gerencia o ícone pystray e atualiza o estado periodicamente."""

    def __init__(self) -> None:
        self._icon: pystray.Icon | None = None
        self._muted = is_muted()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    def _icon_image(self) -> Image.Image:
        return make_image(self._muted)

    def _update_state(self) -> None:
        """Sincroniza o estado do ícone com o arquivo muted."""
        new_muted = is_muted()
        if new_muted != self._muted:
            self._muted = new_muted
            if self._icon is not None:
                self._icon.icon = self._icon_image()
                self._icon.title = self._tooltip()

    def _tooltip(self) -> str:
        state = "voz desligada" if self._muted else "voz ligada"
        action = "clique para ligar" if self._muted else "clique para desligar"
        return f"Elie - {state} ({action})"

    def _toggle(self, _icon: pystray.Icon, _item: Item) -> None:
        """Alternar voz ligada/desligada ao clicar no ícone."""
        if is_muted():
            MUTED.unlink(missing_ok=True)
        else:
            MUTED.touch()
        self._muted = is_muted()
        if self._icon is not None:
            self._icon.icon = self._icon_image()
            self._icon.title = self._tooltip()
        log.info("voz %s pelo ícone", "desligada" if self._muted else "ligada")

    def _watchdog(self) -> None:
        """Atualiza o ícone quando o arquivo muted muda por outra fonte."""
        while not self._stop.is_set():
            self._update_state()
            self._stop.wait(1.0)

    def run(self) -> None:
        self._icon = pystray.Icon(
            "elie",
            icon=self._icon_image(),
            title=self._tooltip(),
            menu=pystray.Menu(
                Item("Elie - voz ligada" if not self._muted else "Elie - voz desligada", None, enabled=False),
                Item("Alternar voz", self._toggle),
                Item("Sair", lambda _i, _item: self._icon.stop()),
            ),
        )

        # Watchdog para detectar mudanças de muted vindas de outro lugar.
        self._thread = threading.Thread(target=self._watchdog, daemon=True)
        self._thread.start()

        try:
            self._icon.run()
        finally:
            self._stop.set()
            if self._thread is not None:
                self._thread.join(timeout=2)


def main() -> None:
    tray = Tray()
    tray.run()


if __name__ == "__main__":
    main()
