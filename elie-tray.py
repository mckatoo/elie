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
    size = 64
    yy, xx = np.mgrid[0:size, 0:size]
    center = (size - 1) / 2
    radius = size * 0.42
    mask = ((xx - center) ** 2 + (yy - center) ** 2) <= radius**2
    image = np.zeros((size, size, 4), dtype=np.uint8)
    # ARGB32, network byte order: A, R, G, B
    image[mask] = (255, 231, 76, 60) if muted else (255, 46, 204, 113)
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
        return ""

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


async def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        stream=sys.stderr,
    )
    attempt = 0
    while True:
        try:
            bus = await MessageBus().connect()
            await bus.request_name(SERVICE_NAME)
            tray = Tray()
            bus.export(OBJECT_PATH, tray)

            introspection = await bus.introspect(
                "org.kde.StatusNotifierWatcher", "/StatusNotifierWatcher"
            )
            proxy = bus.get_proxy_object(
                "org.kde.StatusNotifierWatcher", "/StatusNotifierWatcher", introspection
            )
            watcher = proxy.get_interface("org.kde.StatusNotifierWatcher")
            await watcher.call_register_status_notifier_item(SERVICE_NAME)
            log.info("indicador registrado na bandeja do KDE")

            while True:
                await asyncio.sleep(0.5)
                tray.set_state(is_muted())
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            attempt += 1
            if attempt == 1 or attempt % 12 == 0:
                log.warning(
                    "bandeja indisponível (%s); nova tentativa em 3s", exc
                )
            await asyncio.sleep(3)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        sys.exit(130)
