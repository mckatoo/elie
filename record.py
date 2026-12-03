#!/usr/bin/env python3
"""Grava as amostras de voz do gatilho do Elie.

Uso:
    elie-record trigger    # 3 takes de "Élie"
    elie-record example    # 1 frase completa de uso

Os arquivos ficam em ~/.local/share/opencode-elie/templates/.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
import wave
from pathlib import Path

import numpy as np

BASE = Path.home() / ".local/share/opencode-elie"
TEMPLATES = BASE / "templates"
SERVICE = "opencode-elie"
RATE = 16000
FRAME = 160  # 10 ms


def notify(title: str, body: str, timeout: str = "5000") -> None:
    try:
        subprocess.Popen(
            ["notify-send", "-a", "Elie", "-t", timeout, title, body],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        pass


def beep() -> None:
    cue = BASE / "cue.wav"
    if cue.exists():
        subprocess.run(["paplay", str(cue)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def service_active() -> bool:
    return (
        subprocess.run(
            ["systemctl", "--user", "is-active", "--quiet", SERVICE],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ).returncode
        == 0
    )


def record(seconds: float) -> bytes:
    proc = subprocess.Popen(
        ["parec", "--format=s16le", "--rate", str(RATE), "--channels=1", "--raw", "--latency-msec=50"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        bufsize=0,
    )
    chunks: list[bytes] = []
    start = time.monotonic()
    try:
        while time.monotonic() - start < seconds:
            data = proc.stdout.read(3200)
            if not data:
                break
            chunks.append(data)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
    return b"".join(chunks)


def trim_edges(data: bytes, threshold: float = 350.0, pad_ms: int = 120) -> bytes:
    samples = np.frombuffer(data, dtype=np.int16)
    count = len(samples) // FRAME
    if count == 0:
        return data
    frames = samples[: count * FRAME].reshape(count, FRAME).astype(np.float32)
    levels = np.sqrt((frames**2).mean(axis=1))
    noise = float(np.percentile(levels, 20))
    limit = max(threshold, noise * 2.5)
    voiced = np.where(levels > limit)[0]
    if len(voiced) == 0:
        return data
    pad = int(pad_ms / 10)
    start = max(0, int(voiced[0]) - pad)
    end = min(count, int(voiced[-1]) + pad + 1)
    return samples[start * FRAME : end * FRAME].tobytes()


def save_wav(path: Path, data: bytes) -> float:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(RATE)
        wf.writeframes(data)
    return len(data) / 2 / RATE


def take(label: str, seconds: float) -> bytes:
    print(label)
    notify("Elie", label)
    beep()
    time.sleep(0.25)
    return trim_edges(record(seconds))


def play(path: Path) -> None:
    subprocess.run(["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", str(path)])


def main() -> None:
    parser = argparse.ArgumentParser(description="Grava amostras de voz do Elie")
    parser.add_argument("kind", choices=["trigger", "example"], help="tipo de amostra")
    parser.add_argument("--seconds", type=float, help="duração de cada take")
    parser.add_argument("--out", type=Path, help="caminho alternativo (um take só)")
    parser.add_argument("--play", action="store_true", help="reproduzir depois de gravar")
    args = parser.parse_args()

    was_active = service_active()
    if was_active:
        subprocess.run(["systemctl", "--user", "stop", SERVICE], check=False)
        time.sleep(0.3)

    try:
        if args.kind == "example":
            seconds = args.seconds or 15.0
            data = take('Diga uma frase completa, por exemplo: "Élie, abra o arquivo de configuração".', seconds)
            output = args.out or (TEMPLATES / "example.wav")
            duration = save_wav(output, data)
            print(f"Salvo em {output} ({duration:.2f} s)")
            if args.play:
                play(output)
            return

        seconds = args.seconds or 2.6
        if args.out:
            data = take('Diga "Élie".', seconds)
            duration = save_wav(args.out, data)
            print(f"Salvo em {args.out} ({duration:.2f} s)")
            if args.play:
                play(args.out)
            return

        for index in range(1, 4):
            data = take(f'{index}/3 — diga "Élie" agora.', seconds)
            output = TEMPLATES / f"trigger-{index}.wav"
            duration = save_wav(output, data)
            print(f"Take {index}/3 salvo em {output} ({duration:.2f} s)")
            if args.play:
                play(output)
            time.sleep(0.5)
    finally:
        if was_active:
            subprocess.run(["systemctl", "--user", "start", SERVICE], check=False)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
