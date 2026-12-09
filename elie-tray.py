#!/usr/bin/env python3
"""Indicador do Élie na bandeja do KDE: verde = voz ligada, vermelho = desligada.

Clique esquerdo no ícone alterna a voz. O estado é o mesmo arquivo `muted`
usado pelo daemon e pelo comando `elie-voice`.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
from pathlib import Path

import numpy as np
from dbus_next import PropertyAccess
from dbus_next.aio import MessageBus
from dbus_next.service import ServiceInterface, dbus_property, method, signal

BASE = Path.home() / ".local/share/opencode-elie"
MUTED = BASE / "muted"
SERVICE_NAME = "org.elie.Tray"
OBJECT_PATH = "/StatusNotifierItem"

log = logging.getLogger("elie-tray")


def is_muted() -> bool:
    return MUTED.exists()


def pixmaps(muted: bool) -> list[tuple[int, int, bytes]]:
    size = 24
    yy, xx = np.mgrid[0:size, 0:size]
    center = (size - 1) / 2
    radius = size * 0.42
    mask = ((xx - center) ** 2 + (yy - center) ** 2) <= radius**2
    # ARGB32: cada pixel são 4 bytes na ordem A, R, G, B.
    # Verde quando a voz está ligada, amarelo quando está mudo.
    r, g, b = (46, 204, 113) if not muted else (231, 76, 60)
    image = np.zeros((size, size, 4), dtype=np.uint8)
    image[..., 0] = 255  # Alpha
    image[..., 1] = r  # Red
    image[..., 2] = g  # Green
    image[..., 3] = b  # Blue
    image[mask, 0] = 255  # Alpha do círculo
    image[mask, 1] = r
    image[mask, 2] = g
    image[mask, 3] = b
    return [[size, size, image.tobytes()]]


class Tray(ServiceInterface):
    def __init__(self) -> None:
        super().__init__("org.kde.StatusNotifierItem")
        self._muted = is_muted()
        self._pixmaps = pixmaps(self._muted)

    @dbus_property(access=PropertyAccess.READ)
    def Category(self) -> "s":
        return "ApplicationStatus"

    @dbus_property(access=PropertyAccess.READ)
    def Id(self) -> "s":
        return "elie"

    @dbus_property(access=PropertyAccess.READ)
    def Title(self) -> "s":
        return "Élie"

    @dbus_property(access=PropertyAccess.READ)
    def Status(self) -> "s":
        return "Active"

    @dbus_property(access=PropertyAccess.READ)
    def IconName(self) -> "s":
        return "audio-volume-high"

    @dbus_property(access=PropertyAccess.READ)
    def IconPixmap(self) -> "a(iiay)":
        return self._pixmaps

    @dbus_property(access=PropertyAccess.READ)
    def ToolTip(self) -> "(sa(iiay)ss)":
        state = "voz desligada" if self._muted else "voz ligada"
        action = "clique para ligar" if self._muted else "clique para desligar"
        return ["", self._pixmaps, f"Élie — {state}", action]

    @dbus_property(access=PropertyAccess.READ)
    def ItemIsMenu(self) -> "b":
        return False

    @dbus_property(access=PropertyAccess.READ)
    def Menu(self) -> "o":
        return "/NO_DBUSMENU"

    @dbus_property(access=PropertyAccess.READ)
    def WindowId(self) -> "i":
        return 0

    @signal()
    def NewIcon(self):
        pass

    @signal()
    def NewToolTip(self):
        pass

    @signal()
    def NewStatus(self, status: "s"):
        pass

    @method()
    def Activate(self, x: "i", y: "i"):
        self.toggle()

    @method()
    def SecondaryActivate(self, x: "i", y: "i"):
        self.toggle()

    @method()
    def ContextMenu(self, x: "i", y: "i"):
        self.toggle()

    @method()
    def Scroll(self, delta: "i", orientation: "s"):
        pass

    def set_state(self, muted: bool) -> None:
        if muted == self._muted:
            return
        self._muted = muted
        self._pixmaps = pixmaps(muted)
        self.NewIcon()
        self.NewToolTip()
        self.emit_properties_changed({"IconPixmap": self._pixmaps})

    def toggle(self) -> None:
        if is_muted():
            MUTED.unlink(missing_ok=True)
            self.set_state(False)
        else:
            MUTED.touch()
            self.set_state(True)
        log.info("voz %s pelo ícone", "desligada" if self._muted else "ligada")


async def _tray_once() -> None:
    """Publica o ícone na bandeja e mantém o estado atualizado.

    A conexão D-Bus é fechada ao sair (inclusive em erro) para não vazar
    descritores quando a bandeja ainda não está disponível.
    """
    bus = await MessageBus().connect()
    try:
        reply = await bus.request_name(SERVICE_NAME)
        # 1 = primary owner (sucesso); qualquer outro código significa que
        # outro dono já tem o nome ou a solicitação falhou.
        if reply.value != 1:
            raise RuntimeError(
                f"não foi possível adquirir o nome D-Bus {SERVICE_NAME}: {reply}"
            )
        log.info("nome D-Bus adquirido: %s", SERVICE_NAME)

        tray = Tray()
        bus.export(OBJECT_PATH, tray)
        log.info("objeto exportado em %s", OBJECT_PATH)

        # Tenta localizar o StatusNotifierWatcher (painel KDE/Xfce systray).
        watcher_available = False
        try:
            introspection = await bus.introspect(
                "org.kde.StatusNotifierWatcher", "/StatusNotifierWatcher"
            )
            proxy = bus.get_proxy_object(
                "org.kde.StatusNotifierWatcher", "/StatusNotifierWatcher", introspection
            )
            watcher = proxy.get_interface("org.kde.StatusNotifierWatcher")
            await watcher.call_register_status_notifier_item(SERVICE_NAME)
            watcher_available = True
            log.info("indicador registrado no StatusNotifierWatcher")
        except Exception as exc:
            log.warning(
                "StatusNotifierWatcher indisponível (%s); o ícone pode não "
                "aparecer na bandeja do XFCE sem um watcher compatível", exc
            )

        while True:
            await asyncio.sleep(0.5)
            tray.set_state(is_muted())
    finally:
        try:
            bus.disconnect()
        except Exception:
            pass


class _DropNoMenuNoise(logging.Filter):
    """O painel do Xfce consulta /NO_DBUSMENU; o dbus-next loga isso como erro."""

    def filter(self, record: logging.LogRecord) -> bool:
        return "NO_DBUSMENU" not in record.getMessage()


async def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        stream=sys.stderr,
    )
    # O dbus-next registra o /NO_DBUSMENU no logger raiz via logging.error().
    noise = _DropNoMenuNoise()
    logging.getLogger().addFilter(noise)
    logging.getLogger("dbus_next.message_bus").addFilter(noise)
    attempt = 0
    delay = 3
    while True:
        try:
            await _tray_once()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            attempt += 1
            if attempt == 1 or attempt % 12 == 0:
                log.warning(
                    "bandeja indisponível (%s); nova tentativa em %ds", exc, delay
                )
            await asyncio.sleep(delay)
            delay = min(delay * 2, 300)
        else:
            delay = 3


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        sys.exit(130)
