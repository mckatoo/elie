#!/usr/bin/env python3
"""Elie - assistente de voz local para o OpenCode.

Fica ouvindo o microfone, detecta "Elie <verbo> ..." (Vosk, offline),
grava o comando, transcreve com whisper.cpp e envia o texto como prompt
para a sessão ativa do OpenCode. Opcionalmente fala a resposta (Edge TTS).
"""

from __future__ import annotations

import argparse
import array
import asyncio
import fcntl
import gzip
import json
import logging
import math
import os
import re
import select
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import wave
from collections import deque
from pathlib import Path

import numpy as np

HOME = Path.home()
BASE = HOME / ".local/share/opencode-elie"
CONFIG_PATH = Path(os.environ.get("XDG_CONFIG_HOME", HOME / ".config")) / "opencode-elie/config.json"

RATE = 16000
CHUNK_MS = 40
CHUNK_BYTES = RATE * 2 * CHUNK_MS // 1000  # s16le mono

DEFAULTS = {
    "name": "Elie",
    "aliases": ["elie", "eli", "ele", "ellie"],
    "wakePrefixes": ["ei", "e", "em", "oi", "ok", "hey", "bom", "então", "agora", "escuta"],
    "requireVerb": True,
    "verbs": ["execute", "leia", "procure", "responda", "abra", "rode", "faça", "analise", "explique"],
    "targetSession": "auto",
    "wakeEngine": "vosk",
    "templateDir": str(BASE / "templates"),
    "templateThreshold": 12.0,
    "templateVotes": 2,
    "templateConfirmations": 2,
    "templateHopMs": 300,
    "speakReplies": True,
    "speakAllReplies": True,
    "ttsVoice": "pt-BR-FranciscaNeural",
    "ttsRate": "+0%",
    "ttsMaxChars": 900,
    "autoPronunciations": True,
    "autoPronunciationsFile": str(BASE / "pronunciations-auto.json.gz"),
    "pronunciations": {
        "gitignore": "guit ignore",
        "github": "guit hub",
        "stylesheet": "staileshit",
        "padding": "péding",
        "genshin": "Guenshin",
        "mckatoo": "m c cato o",
        "git": "guit",
    },
    "beep": True,
    "notify": True,
    "language": "pt",
    "whisperThreads": 6,
    "maxSeconds": 20,
    "silenceMs": 900,
    "minSpeechMs": 300,
    "ringSeconds": 8,
    "opencodeBin": str(HOME / ".opencode/bin/opencode"),
    "whisperBin": str(HOME / ".local/share/opencode-voice-dictation/whisper.cpp/whisper-bin-ubuntu-x64/whisper-cli"),
    "whisperModel": str(HOME / ".local/share/opencode-voice-dictation/whisper.cpp/ggml-small-q5_1.bin"),
    "voskModel": str(BASE / "model"),
}

log = logging.getLogger("elie")


def norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return text.lower()


PATH_KEYS = (
    "opencodeBin",
    "whisperBin",
    "whisperModel",
    "voskModel",
    "templateDir",
    "backupPath",
    "autoPronunciationsFile",
)


def expand_config_paths(cfg: dict) -> dict:
    for key in PATH_KEYS:
        value = cfg.get(key)
        if isinstance(value, str):
            cfg[key] = os.path.expanduser(os.path.expandvars(value))
    return cfg


def load_config() -> dict:
    cfg = dict(DEFAULTS)
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        # Mescla as pronúncias com os padrões: adicionar um termo no config
        # não apaga git/genshin/etc.
        if isinstance(data.get("pronunciations"), dict):
            merged = dict(DEFAULTS.get("pronunciations", {}))
            merged.update(data["pronunciations"])
            data["pronunciations"] = merged
        cfg.update(data)
        expand_config_paths(cfg)
    except FileNotFoundError:
        pass
    except Exception as exc:  # config inválida não deve derrubar o serviço
        log.warning("config inválida em %s: %s (usando padrões)", CONFIG_PATH, exc)
    return cfg


MUTED_FILE = BASE / "muted"
STATUS_FILE = BASE / "status.json"
_status_lock = threading.Lock()


def is_muted() -> bool:
    return MUTED_FILE.exists()


def set_muted(value: bool) -> None:
    if value:
        MUTED_FILE.touch()
    else:
        MUTED_FILE.unlink(missing_ok=True)


def toggle_muted() -> bool:
    state = not is_muted()
    set_muted(state)
    return state


def write_status(**fields) -> None:
    """Atualiza o status.json lido pelo dashboard (escrita atômica)."""
    try:
        with _status_lock:
            current: dict = {}
            if STATUS_FILE.exists():
                try:
                    current = json.loads(STATUS_FILE.read_text(encoding="utf-8"))
                except Exception:
                    current = {}
            current.update(fields)
            current["updated"] = time.time()
            temp = STATUS_FILE.with_suffix(".tmp")
            temp.write_text(
                json.dumps(current, ensure_ascii=False), encoding="utf-8"
            )
            temp.replace(STATUS_FILE)
    except Exception:
        pass


def rms(chunk: bytes) -> float:
    samples = array.array("h")
    samples.frombytes(chunk[: len(chunk) // 2 * 2])
    if not samples:
        return 0.0
    return math.sqrt(sum(s * s for s in samples) / len(samples))


def boost_audio(data: bytes, target_peak: float = 0.9, max_gain: float = 30.0) -> bytes:
    """Normaliza o volume da gravação antes de transcrever."""
    samples = np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768.0
    if len(samples) == 0:
        return data
    peak = float(np.abs(samples).max())
    if peak < 1e-4:
        return data
    gain = min(max_gain, target_peak / peak)
    if gain <= 1.05:
        return data
    boosted = np.clip(samples * gain, -1.0, 1.0)
    return (boosted * 32767).astype(np.int16).tobytes()


def write_wav(path: Path, data: bytes) -> None:
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(RATE)
        wf.writeframes(data)


def make_cue(path: Path) -> None:
    if path.exists():
        return
    frames = bytearray()
    total = int(RATE * 0.07)
    for i in range(total):
        value = int(9000 * math.sin(2 * math.pi * 1000 * i / RATE))
        frames += array.array("h", [value]).tobytes()
    write_wav(path, bytes(frames))


class Speaker:
    """Sintetiza e reproduz respostas; sinaliza quando está falando."""

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.pronunciations = build_pronunciations(cfg)
        self.busy = threading.Event()
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        # Uma geração por chamada de speak(): parar uma geração antiga nunca
        # afeta a mais recente. stop() incrementa a geração de parada.
        self._speak_gen = 0
        self._stop_gen = 0
        # Serializa a reprodução: no máximo um ffplay por vez.
        self._speak_lock = threading.Lock()

    @staticmethod
    def _terminate(proc: subprocess.Popen | None) -> None:
        if proc is None or proc.poll() is not None:
            return
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()

    def stop(self) -> None:
        with self._lock:
            self._stop_gen += 1
            proc = self._proc
        log.info("speaker.stop(): interrompendo leitura em curso")
        self._terminate(proc)

    async def _synth(self, text: str, path: Path) -> None:
        import edge_tts

        communicate = edge_tts.Communicate(text, self.cfg["ttsVoice"], rate=self.cfg["ttsRate"])
        await communicate.save(str(path))

    def _spawn_synth(
        self, text: str, path: Path, speak_gen: int
    ) -> tuple[threading.Event, list[Exception]]:
        """Sintetiza em segundo plano para a próxima parte já estar pronta."""
        done = threading.Event()
        errors: list[Exception] = []

        def run() -> None:
            try:
                asyncio.run(self._synth(text, path))
            except Exception as exc:
                errors.append(exc)
            finally:
                done.set()

        threading.Thread(target=run, daemon=True).start()
        return done, errors

    def speak(self, text: str) -> None:
        if is_muted():
            log.info("voz silenciada; resposta não falada")
            return
        text = clean_for_speech(text)
        text = apply_pronunciations(text, self.pronunciations)
        chunks = split_for_speech(text, int(self.cfg.get("ttsMaxChars", 600)))
        if not chunks:
            return

        # Nova geração: qualquer chamada anterior (ou stop()) fica desatualizada.
        # Um stop() anterior é desarmado: esta nova fala assume o controle.
        with self._lock:
            self._stop_gen = 0
            self._speak_gen += 1
            speak_gen = self._speak_gen
            old_proc = self._proc
        self._terminate(old_proc)

        self.busy.set()
        with self._speak_lock:
            current_path: Path | None = None
            next_path: Path | None = None
            try:
                current_path = Path(tempfile.mkstemp(prefix="elie-", suffix=".mp3", dir="/tmp")[1])
                done, errors = self._spawn_synth(chunks[0], current_path, speak_gen)
                for index in range(len(chunks)):
                    # Se outra fala assumiu ou o usuário pediu para parar, aborta.
                    if self._is_stopped(speak_gen):
                        break
                    # A primeira parte é aguardada; as seguintes já vêm sendo
                    # sintetizadas enquanto a anterior é reproduzida.
                    while not done.wait(0.2):
                        if self._is_stopped(speak_gen):
                            break
                    if self._is_stopped(speak_gen):
                        break
                    if errors:
                        raise errors[0]

                    next_path = None
                    next_done: threading.Event | None = None
                    next_errors: list[Exception] = []
                    if index + 1 < len(chunks):
                        next_path = Path(
                            tempfile.mkstemp(prefix="elie-", suffix=".mp3", dir="/tmp")[1]
                        )
                        next_done, next_errors = self._spawn_synth(
                            chunks[index + 1], next_path, speak_gen
                        )

                    with self._lock:
                        if self._speak_gen == speak_gen:
                            self._proc = subprocess.Popen(
                                ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", str(current_path)],
                                stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL,
                            )
                            proc = self._proc
                        else:
                            proc = None
                    if proc is None:
                        break
                    proc.wait()
                    with self._lock:
                        if self._speak_gen == speak_gen:
                            self._proc = None
                    current_path.unlink(missing_ok=True)

                    if self._is_stopped(speak_gen):
                        break
                    if next_path is not None and next_done is not None:
                        current_path = next_path
                        done = next_done
                        errors = next_errors
                        next_path = None
            except Exception as exc:
                log.warning("falha ao falar resposta: %s", exc)
            finally:
                with self._lock:
                    # Só libera o estado se ninguém mais novo assumiu a voz.
                    if self._speak_gen == speak_gen:
                        self._proc = None
                        self.busy.clear()
                for path in (current_path, next_path):
                    if path is not None:
                        path.unlink(missing_ok=True)

    def _is_stopped(self, speak_gen: int) -> bool:
        with self._lock:
            return self._speak_gen != speak_gen or self._stop_gen > 0


EMOJI_PATTERN = re.compile(
    "["
    "\U0001F000-\U0001FAFF"  # emoticons, pictogramas, bandeiras, tons de pele
    "\U00002600-\U000027BF"  # símbolos e dingbats (👍, ✅, ❌, ❤, ...)
    "\U0000FE00-\U0000FE0F"  # variation selectors
    "\U0000200D"             # zero-width joiner
    "\U000020E3"             # keycap
    "]+",
    flags=re.UNICODE,
)


def clean_for_speech(text: str) -> str:
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"https?://\S+", " ", text)
    text = re.sub(r"(?m)^\s{0,3}#{1,6}\s*", "", text)
    text = re.sub(r"[*_>|#~]+", " ", text)
    text = EMOJI_PATTERN.sub(" ", text)
    return re.sub(r"\s+", " ", text).strip()


def split_for_speech(text: str, max_chars: int) -> list[str]:
    """Divide o texto em trechos faláveis, sem cortar no meio de uma frase."""
    max_chars = max(80, max_chars)
    if not text:
        return []
    if len(text) <= max_chars:
        return [text]

    chunks: list[str] = []
    current = ""
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        if len(current) + len(sentence) + (1 if current else 0) <= max_chars:
            current = f"{current} {sentence}".strip()
            continue
        if current:
            chunks.append(current)
        if len(sentence) <= max_chars:
            current = sentence
            continue
        current = ""
        for word in sentence.split():
            if len(current) + len(word) + (1 if current else 0) <= max_chars:
                current = f"{current} {word}".strip()
            else:
                if current:
                    chunks.append(current)
                current = word
    if current:
        chunks.append(current)
    return chunks


class Api:
    """Conversa com o servidor do OpenCode via CLI."""

    def __init__(self, cfg: dict, speaker: Speaker):
        self.cfg = cfg
        self.speaker = speaker
        self.generation = 0
        self._spoken: set[str] = set()
        self._lock = threading.Lock()

    def _run(self, args: list[str], timeout: int = 45) -> subprocess.CompletedProcess:
        return subprocess.run(
            [self.cfg["opencodeBin"], "api", *args],
            capture_output=True,
            text=True,
            timeout=timeout,
        )

    def sessions(self) -> list[dict]:
        result = self._run(["get", "/api/session"])
        if result.returncode != 0:
            raise RuntimeError(result.stderr.strip() or "falha ao listar sessões")
        return json.loads(result.stdout).get("data", [])

    def resolve_session(self) -> str:
        target = self.cfg.get("targetSession", "auto")
        if target and target != "auto":
            return target
        sessions = [s for s in self.sessions() if not s.get("archived")]
        if not sessions:
            raise RuntimeError("nenhuma sessão do OpenCode encontrada")
        sessions.sort(key=lambda s: s.get("time", {}).get("updated", 0), reverse=True)
        return sessions[0]["id"]

    def session_idle(self, session_id: str) -> bool:
        for session in self.sessions():
            if session.get("id") == session_id:
                times = session.get("time", {})
                busy = times.get("busy") or 0
                idle = times.get("idle") or 0
                return idle >= busy
        return True

    def messages(self, session_id: str) -> list[dict]:
        result = self._run(["get", f"/api/session/{session_id}/message"])
        if result.returncode != 0:
            raise RuntimeError(result.stderr.strip() or "falha ao ler mensagens")
        return json.loads(result.stdout).get("data", [])

    def send(self, session_id: str, text: str, images: list[str] | None = None) -> None:
        body: dict = {"text": text}
        if images:
            files = []
            for image in images:
                path = Path(str(image)).expanduser()
                if not path.is_file():
                    continue
                files.append({"uri": path.resolve().as_uri(), "name": path.name})
            if files:
                body["files"] = files
        payload = json.dumps(body, ensure_ascii=False)
        result = self._run(["post", f"/api/session/{session_id}/prompt", "--data", payload], timeout=60)
        if result.returncode != 0:
            raise RuntimeError(result.stderr.strip() or "falha ao enviar prompt")

    def submit(self, text: str, images: list[str] | None = None) -> threading.Thread | None:
        session_id = self.resolve_session()
        self.generation += 1
        generation = self.generation
        # Pedido novo aposenta a leitura anterior, ainda que esteja em curso.
        self.speaker.stop()
        prompt_text = text or ("Analise a imagem." if images else "")
        self.send(session_id, prompt_text, images=images)
        shown = text or ("[imagem]" if images else "")
        log.info("prompt enviado para %s: %s", session_id, shown)
        write_status(state="working", prompt=shown, session=session_id, error="")
        notify(self.cfg, "Elie", shown)
        if self.cfg.get("speakReplies"):
            thread = threading.Thread(
                target=self._watch_reply,
                args=(session_id, generation, time.time() * 1000),
                daemon=True,
            )
            thread.start()
            return thread
        return None

    def _last_reply(self, session_id: str, after_ms: float) -> tuple[str, str] | None:
        for message in reversed(self.messages(session_id)):
            if message.get("type") != "assistant":
                continue
            completed = (message.get("time") or {}).get("completed") or 0
            if completed <= after_ms:
                continue
            texts = [
                part.get("text", "")
                for part in message.get("content", [])
                if part.get("type") == "text"
            ]
            text = "\n".join(t for t in texts if t).strip()
            if text and message.get("id") not in self._spoken:
                return message["id"], text
        return None

    def claim(self, message_id: str) -> bool:
        with self._lock:
            if message_id in self._spoken:
                return False
            self._spoken.add(message_id)
            if len(self._spoken) > 500:
                self._spoken.clear()
                self._spoken.add(message_id)
            return True

    def _watch_reply(self, session_id: str, generation: int, after_ms: float) -> None:
        deadline = time.time() + 3600
        while time.time() < deadline:
            time.sleep(1)
            if generation != self.generation:
                return
            try:
                if not self.session_idle(session_id):
                    continue
                found = self._last_reply(session_id, after_ms)
                if not found:
                    continue
                time.sleep(0.6)
                if generation != self.generation:
                    return
                confirm = self._last_reply(session_id, after_ms)
                if not confirm or confirm[0] != found[0]:
                    continue
                if not self.claim(found[0]):
                    return
                write_status(state="done", reply=found[1])
                self.speaker.speak(found[1])
                return
            except Exception as exc:
                log.warning("erro aguardando resposta: %s", exc)
                return
        # Se a sessão do OpenCode morreu no meio do pedido, o painel ficaria
        # em "Trabalhando" para sempre. Só marca erro se ainda for o pedido
        # atual; um turno longo continua válido até este limite.
        if generation == self.generation:
            log.warning("sem resposta do OpenCode em 1h; marcando erro")
            write_status(
                state="error",
                error="sem resposta do OpenCode em 1 hora",
            )

    def global_monitor(self) -> None:
        """Fala toda resposta nova da sessão ativa, mesmo as digitadas."""
        since = time.time() * 1000
        log.info("monitor global de respostas ativo")
        while True:
            time.sleep(2.0)
            try:
                if not self.cfg.get("speakAllReplies", True):
                    continue
                muted = is_muted()
                session_id = self.resolve_session()
                if not self.session_idle(session_id):
                    continue
                candidate = None
                for message in reversed(self.messages(session_id)):
                    if message.get("type") != "assistant":
                        continue
                    completed = (message.get("time") or {}).get("completed") or 0
                    if completed <= since:
                        continue
                    texts = [
                        part.get("text", "")
                        for part in message.get("content", [])
                        if part.get("type") == "text"
                    ]
                    text = "\n".join(t for t in texts if t).strip()
                    if text:
                        candidate = (message["id"], completed, text)
                        break
                if not candidate:
                    continue
                message_id, completed, text = candidate
                since = max(since, completed)
                write_status(state="done", reply=text, session=session_id)
                if muted:
                    continue
                if not self.claim(message_id):
                    continue
                log.info("monitor global: falando resposta de %s", message_id)
                self.speaker.speak(text)
            except Exception as exc:
                log.debug("monitor global: %s", exc)


def notify(cfg: dict, title: str, body: str) -> None:
    if not cfg.get("notify"):
        return
    try:
        subprocess.Popen(
            ["notify-send", "-a", "Elie", "-t", "5000", title, body[:300]],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        pass


def upload_image_to_issue(image_path: str, issue_number: int) -> bool:
    """Upload an image to a GitHub issue attachment.

    The image is added as a private attachment to the specified issue in the
    mckatoo/elie repository. Since the issue belongs to a private repository,
    the uploaded image is also private and only visible to users with repo
    access.

    Args:
        image_path: Path to the image file to upload.
        issue_number: GitHub issue number to attach the image to.

    Returns:
        True if the upload succeeded, False otherwise.
    """
    try:
        from pathlib import Path as _Path

        img_path = _Path(image_path).expanduser().resolve()
        if not img_path.exists():
            log.error("Arquivo de imagem não encontrado: %s", img_path)
            return False

        result = subprocess.run(
            ["gh", "issue", "edit", str(issue_number), "--attach", str(img_path)],
            capture_output=True,
            text=True,
        )

        if result.returncode == 0 and result.stdout.strip():
            log.info("Imagem %s anexada à issue #%d", img_path, issue_number)
            return True
        else:
            log.error("Falha ao anexar imagem à issue #%d: %s", issue_number, result.stderr.strip())
            return False
    except Exception as exc:
        log.error("Erro inesperado ao fazer upload da imagem: %s", exc)
        return False


def load_auto_pronunciations(path: Path) -> dict[str, str]:
    """Carrega o dicionário gerado por tools/build_pronunciations.py."""
    try:
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        return {}
    except Exception as exc:
        log.warning("pronúncias automáticas indisponíveis em %s: %s", path, exc)
        return {}
    if not isinstance(data, dict):
        return {}
    return {
        str(term).lower(): str(spoken)
        for term, spoken in data.items()
        if isinstance(term, str) and isinstance(spoken, str) and spoken
    }


def build_pronunciations(cfg: dict) -> dict[str, str]:
    """Mescla automático < manual (o manual sempre vence)."""
    mapping: dict[str, str] = {}
    if cfg.get("autoPronunciations", True):
        path = Path(
            cfg.get("autoPronunciationsFile") or BASE / "pronunciations-auto.json.gz"
        )
        mapping.update(load_auto_pronunciations(path))
        if mapping:
            log.info("pronúncias automáticas: %d termos", len(mapping))
    for term, spoken in (cfg.get("pronunciations") or {}).items():
        if spoken:
            mapping[str(term).lower()] = str(spoken)
    return mapping


SPOKEN_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'’-]*")


def apply_pronunciations(text: str, mapping: dict) -> str:
    if not mapping:
        return text

    def replace(match: re.Match) -> str:
        word = match.group(0)
        spoken = mapping.get(word.lower())
        return str(spoken) if spoken else word

    return SPOKEN_WORD_RE.sub(replace, text)


def confirm_send(cfg: dict, text: str) -> bool:
    """Confirmação opcional antes de enviar o pedido (confirmBeforeSend)."""
    if not cfg.get("confirmBeforeSend"):
        return True
    message = "Enviar este pedido para o OpenCode?"
    detail = text if len(text) <= 800 else text[:800] + "..."
    for command in (
        ["kdialog", "--title", "Élie", "--yesno", message + chr(10) + chr(10) + detail],
        ["zenity", "--question", "--title=Élie", "--text=" + message + chr(10) + chr(10) + detail],
    ):
        try:
            return subprocess.run(command, timeout=600).returncode == 0
        except FileNotFoundError:
            continue
        except subprocess.TimeoutExpired:
            return False
        except Exception:
            return False
    return True


class Wake:
    """Detector da palavra de ativação baseado no Vosk."""

    def __init__(self, cfg: dict):
        self.cfg = cfg
        aliases = sorted((norm(a) for a in cfg["aliases"]), key=len, reverse=True)
        prefixes = sorted((norm(p) for p in cfg["wakePrefixes"]), key=len, reverse=True)
        verbs = sorted((norm(v) for v in cfg["verbs"]), key=len, reverse=True)
        prefix = "(?:%s)" % "|".join(re.escape(p) for p in prefixes) if prefixes else None
        name = "(?:%s)" % "|".join(re.escape(a) for a in aliases)
        verb = "(?:%s)" % "|".join(re.escape(v) for v in verbs)
        head = rf"(?:{prefix}\s+)?" if prefix else ""
        if cfg.get("requireVerb", True):
            pattern = rf"{head}{name}\s+{verb}\b"
        else:
            pattern = rf"{head}{name}\s+\w"
        self.pattern = re.compile(pattern)

    def match(self, text: str) -> bool:
        value = re.sub(r"[^a-z0-9\s]", " ", norm(text))
        value = re.sub(r"\s+", " ", value).strip()
        return bool(self.pattern.match(value))


def extract_command(cfg: dict, text: str) -> str:
    tokens = text.split()
    aliases = {norm(a) for a in cfg["aliases"]}
    for index, token in enumerate(tokens[:6]):
        clean = token.strip(".,!?;:—-–\"'")
        if norm(clean) in aliases:
            return " ".join(tokens[index + 1 :]).lstrip(" ,.;:!?—-–")
    return text


def clean_transcript(text: str) -> str:
    text = re.sub(r"\[[A-ZÀ-Ú_ ]{2,}\]", " ", text)
    text = re.sub(r"\((?:risos|rindo|música|music|aplausos)\)", " ", text, flags=re.I)
    text = text.replace("♪", " ")
    return re.sub(r"\s+", " ", text).strip()


def transcribe(cfg: dict, wav_path: Path) -> str:
    out_base = wav_path.with_suffix("")
    binary = Path(cfg["whisperBin"])
    env = os.environ.copy()
    env["LD_LIBRARY_PATH"] = str(binary.parent) + (
        ":" + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else ""
    )
    command = [
        str(binary),
        "-m", cfg["whisperModel"],
        "-f", str(wav_path),
        "-l", cfg["language"],
        "-t", str(cfg["whisperThreads"]),
        "-nt",
        "-np",
        "-otxt",
        "-of", str(out_base),
    ]
    prompt = cfg.get("whisperPrompt")
    if prompt:
        command.extend(["--prompt", prompt])
    subprocess.run(command, env=env, check=True, timeout=180, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    txt = Path(str(out_base) + ".txt")
    text = txt.read_text(encoding="utf-8").strip() if txt.exists() else ""
    txt.unlink(missing_ok=True)
    return clean_transcript(text)


def start_parec() -> subprocess.Popen:
    return subprocess.Popen(
        ["parec", "--format=s16le", "--rate", str(RATE), "--channels=1", "--raw", "--latency-msec=50"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        bufsize=0,
    )


def read_chunk(pipe, timeout: float = 30.0) -> bytes:
    stream = pipe.stdout if hasattr(pipe, "stdout") else pipe
    ready, _, _ = select.select([stream], [], [], timeout)
    if not ready:
        return b""
    return os.read(stream.fileno(), CHUNK_BYTES)


def transcribe_vosk(model, data: bytes) -> str:
    from vosk import KaldiRecognizer

    recognizer = KaldiRecognizer(model, RATE)
    texts: list[str] = []
    for offset in range(0, len(data), 4000):
        chunk = data[offset : offset + 4000]
        if recognizer.AcceptWaveform(chunk):
            text = json.loads(recognizer.Result()).get("text", "")
            if text:
                texts.append(text)
    final = json.loads(recognizer.FinalResult()).get("text", "")
    if final:
        texts.append(final)
    return clean_transcript(" ".join(texts))


def read_exact(stream, size: int) -> bytes:
    data = bytearray()
    while len(data) < size:
        part = os.read(stream.fileno(), size - len(data))
        if not part:
            break
        data.extend(part)
    return bytes(data)


def control_socket_path() -> Path:
    """Socket de controle compartilhado entre o daemon e os atalhos."""
    runtime = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp"))
    return runtime / f"opencode-elie-{os.getuid()}.sock"


def send_trigger(socket_path: Path) -> None:
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(1)
            client.connect(str(socket_path))
            client.sendall(b"trigger")
    except Exception:
        pass


def send_text(socket_path: Path, text: str, images: list[str] | None = None) -> None:
    payload: dict = {"action": "text", "text": text}
    if images:
        payload["images"] = [str(item) for item in images]
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(1)
            client.connect(str(socket_path))
            client.sendall(data)
    except Exception:
        pass


def send_stop_tts(socket_path: Path) -> None:
    """Pede ao daemon para interromper a leitura de voz em curso."""
    payload = json.dumps({"action": "stop-tts"}, ensure_ascii=False).encode("utf-8")
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(1)
            client.connect(str(socket_path))
            client.sendall(payload)
    except Exception:
        pass


_text_lock = threading.Lock()


def gui_env() -> dict:
    """Ambiente gráfico para diálogos lançados pelo serviço systemd.

    O serviço pode iniciar antes do Plasma definir DISPLAY/WAYLAND_DISPLAY.
    """
    env = os.environ.copy()
    runtime = Path(f"/run/user/{os.getuid()}")
    env.setdefault("XDG_RUNTIME_DIR", str(runtime))
    session_type = env.get("XDG_SESSION_TYPE", "")
    if session_type == "wayland" or (not session_type and env.get("WAYLAND_DISPLAY")):
        wayland = env.get("WAYLAND_DISPLAY")
        if not wayland or not (runtime / wayland).exists():
            sockets = [item for item in runtime.glob("wayland-*") if item.is_socket()]
            if sockets:
                env["WAYLAND_DISPLAY"] = sorted(sockets)[0].name
    else:
        # Sessão X11 (ex.: Xfce): não herdar o WAYLAND_DISPLAY de outra sessão,
        # senão o PyQt abriria o diálogo no compositor errado.
        env.pop("WAYLAND_DISPLAY", None)
    if not env.get("DISPLAY"):
        env["DISPLAY"] = ":0"
    xauth = env.get("XAUTHORITY")
    if not xauth or not Path(xauth).exists():
        for candidate in [Path.home() / ".Xauthority", *runtime.glob("xauth_*")]:
            if candidate.exists():
                env["XAUTHORITY"] = str(candidate)
                break
    return env


def acquire_text_lock() -> int | None:
    """Trava entre processos para não abrir duas caixas de pedido."""
    lock_path = (
        Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp"))
        / f"opencode-elie-textbox-{os.getuid()}.lock"
    )
    try:
        fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    except OSError:
        return None
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return None
    return fd


def ask_text(socket_path: Path) -> None:
    """Abre uma caixa de texto (LaunchMail / Fn+F12) e envia o pedido."""
    if not _text_lock.acquire(blocking=False):
        return
    lock_fd = acquire_text_lock()
    if lock_fd is None:
        _text_lock.release()
        return
    try:
        prompt = "Digite o pedido para o OpenCode:" + chr(10) + "(F12 = voz  ·  Fn+F12 = texto)"
        result = None
        textbox = BASE / "elie-textbox.py"
        if textbox.exists():
            try:
                result = subprocess.run(
                    [sys.executable, str(textbox)],
                    capture_output=True,
                    text=True,
                    timeout=900,
                    env=gui_env(),
                )
                if result.returncode not in (0, 1):
                    log.warning(
                        "PyQt falhou (rc=%s): %s",
                        result.returncode,
                        (result.stderr or "").strip()[:300],
                    )
            except Exception as exc:
                log.warning("falha no diálogo PyQt: %s", exc)
                result = None

        if result is None or result.returncode not in (0, 1):
            try:
                result = subprocess.run(
                    [
                        "zenity",
                        "--text-info",
                        "--editable",
                        "--title=Élie — pedido",
                        "--width=760",
                        "--height=480",
                        "--font=Monospace 11",
                        "--ok-label=Enviar",
                        "--cancel-label=Cancelar",
                    ],
                    input="",
                    capture_output=True,
                    text=True,
                    timeout=900,
                    env=gui_env(),
                )
            except FileNotFoundError:
                result = None

        if result is None or result.returncode not in (0, 1):
            try:
                result = subprocess.run(
                    ["kdialog", "--title", "Élie — pedido", "--inputbox", prompt],
                    capture_output=True,
                    text=True,
                    timeout=900,
                    env=gui_env(),
                )
            except FileNotFoundError:
                result = None

        if result is None:
            log.warning("nenhum diálogo disponível (PyQt/zenity/kdialog)")
            return
        if result.returncode == 0:
            raw = result.stdout.strip()
            text = raw
            images: list[str] = []
            if raw.startswith("{"):
                try:
                    payload = json.loads(raw)
                    text = str(payload.get("text", "") or "")
                    images = [str(item) for item in payload.get("images", []) or []]
                except Exception:
                    pass
            if text or images:
                log.info(
                    "pedido por texto: %s (%d imagem(ns))",
                    text or "[imagem]",
                    len(images),
                )
                send_text(socket_path, text, images)
    except Exception as exc:
        log.warning("falha no diálogo de texto: %s", exc)
    finally:
        _text_lock.release()
        os.close(lock_fd)


async def _kglobalaccel_session(socket_path: Path) -> None:
    """Registra os atalhos no KGlobalAccel e mantém a sessão viva.

    A conexão D-Bus é sempre fechada ao sair (inclusive em erro). Sem isso,
    cada tentativa num DE sem KGlobalAccel (Xfce) vazava um descritor e
    acabava derrubando o broker D-Bus da sessão (EMFILE).
    """
    from dbus_next.aio import MessageBus

    action = ["elie", "trigger", "Elie", "Elie - ouvir"]
    text_action = ["elie", "text", "Elie", "Elie - texto"]
    mute_action = ["elie", "mute", "Elie", "Elie - voz on/off"]
    f12 = 0x0100003B
    launchmail = 0x010000A0
    f9 = 0x01000038

    bus = await MessageBus().connect()
    try:
        introspection = await bus.introspect("org.kde.kglobalaccel", "/kglobalaccel")
        proxy = bus.get_proxy_object("org.kde.kglobalaccel", "/kglobalaccel", introspection)
        iface = proxy.get_interface("org.kde.KGlobalAccel")
        await iface.call_do_register(action)
        await iface.call_set_shortcut(action, [f12], 3)
        await iface.call_do_register(text_action)
        await iface.call_set_shortcut(text_action, [launchmail], 3)
        await iface.call_do_register(mute_action)
        await iface.call_set_shortcut(mute_action, [f9], 3)
        component_path = await iface.call_get_component("elie")
        component_intro = await bus.introspect("org.kde.kglobalaccel", component_path)
        component = bus.get_proxy_object("org.kde.kglobalaccel", component_path, component_intro)
        component_iface = component.get_interface("org.kde.kglobalaccel.Component")

        def pressed(component_unique, shortcut_unique, timestamp):
            if shortcut_unique == "trigger":
                log.info("F12 pressionado")
                send_trigger(socket_path)
            elif shortcut_unique == "text":
                log.info("LaunchMail pressionado")
                threading.Thread(
                    target=ask_text, args=(socket_path,), daemon=True
                ).start()
            elif shortcut_unique == "mute":
                state = toggle_muted()
                log.info("F9 pressionado: voz %s", "desligada" if state else "ligada")
                notify(
                    {"notify": True},
                    "Élie",
                    "Voz desligada" if state else "Voz ligada",
                )

        component_iface.on_global_shortcut_pressed(pressed)
        log.info("atalhos F12 (voz), LaunchMail (texto) e F9 (voz on/off) registrados")
        while True:
            await asyncio.sleep(3)
            try:
                active = await component_iface.call_is_active()
            except Exception as exc:
                log.warning(
                    "KGlobalAccel indisponível (%s); re-registrando atalhos", exc
                )
                raise
            if not active:
                log.warning("atalhos ficaram inativos; re-registrando")
                raise RuntimeError("atalhos inativos")
    finally:
        try:
            bus.disconnect()
        except Exception:
            pass


async def _hotkey_main(socket_path: Path) -> None:
    # O serviço sobe antes da sessão gráfica e não herda XDG_CURRENT_DESKTOP.
    # Sessão desconhecida é tratada como não-KDE: no Xfce os atalhos vêm do
    # integrador (scripts/elie-xfce-session.sh) e tentar KGlobalAccel só
    # gerava reconexões inúteis a cada boot.
    desktop = " ".join(
        filter(
            None,
            (
                os.environ.get("XDG_CURRENT_DESKTOP", ""),
                os.environ.get("XDG_SESSION_DESKTOP", ""),
            ),
        )
    ).upper()
    if "KDE" not in desktop:
        log.info(
            "KGlobalAccel ignorado (sessão '%s'); atalhos via sistema",
            desktop or "desconhecida",
        )
        return

    attempt = 0
    delay = 3
    while True:
        try:
            await _kglobalaccel_session(socket_path)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            attempt += 1
            if attempt == 1 or attempt % 12 == 0:
                log.warning(
                    "atalho F12 indisponível (%s); nova tentativa em %ds", exc, delay
                )
            await asyncio.sleep(delay)
            delay = min(delay * 2, 300)
        else:
            delay = 3


def hotkey_worker(socket_path: Path) -> None:
    try:
        asyncio.run(_hotkey_main(socket_path))
    except Exception as exc:
        log.warning("atalho global F12 indisponível: %s", exc)


class Assistant:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.wake = Wake(cfg)
        self.speaker = Speaker(cfg)
        self.api = Api(cfg, self.speaker)
        self.cue = BASE / "cue.wav"
        make_cue(self.cue)

    def beep(self) -> None:
        if is_muted() or not self.cfg.get("beep"):
            return
        try:
            subprocess.Popen(
                ["paplay", str(self.cue)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            )
        except Exception:
            pass

    def handle_audio(self, data: bytes, model) -> None:
        wav_path: Path | None = None
        data = boost_audio(data)
        write_status(state="transcribing")
        try:
            if self.cfg.get("transcriber", "vosk") == "whisper":
                wav_path = Path(tempfile.mkstemp(prefix="elie-", suffix=".wav", dir="/tmp")[1])
                write_wav(wav_path, data)
                text = transcribe(self.cfg, wav_path)
            else:
                text = transcribe_vosk(model, data)

            log.info("transcrição: %s", text)
            if not text:
                notify(self.cfg, "Elie", "Não entendi o comando.")
                return

            command = extract_command(self.cfg, text).strip()
            log.info("pedido: %s", command or text)
            write_status(state="sending", prompt=command or text, error="")

            normalized = norm(command)
            if re.search(
                r"\b(fique quieto|pare de falar|desliga a voz|desligar a voz|mudo)\b",
                normalized,
            ):
                set_muted(True)
                notify(self.cfg, "Élie", "Voz desligada")
                return
            if re.search(
                r"\b(pode falar|volte a falar|volta a falar|liga a voz|ligar a voz|desmuta)\b",
                normalized,
            ):
                set_muted(False)
                notify(self.cfg, "Élie", "Voz ligada")
                return

            if not self.cfg.get("sendToSession", True):
                notify(self.cfg, "Elie ouviu", command or text)
                return

            if not command:
                notify(self.cfg, "Elie", "Não entendi o comando.")
                return

            first = norm(command.split()[0]) if command.split() else ""
            if first in {"pare", "para", "cancele", "cancelar", "silencio", "silêncio"}:
                self.speaker.stop()
                return
            if not confirm_send(self.cfg, command):
                notify(self.cfg, self.cfg.get("name", "Élie"), "Pedido cancelado.")
                return
            self.api.submit(command)
        except Exception as exc:
            log.exception("falha processando comando: %s", exc)
            write_status(state="error", error=str(exc))
            notify(self.cfg, "Elie", f"Erro: {exc}")
        finally:
            if wav_path:
                wav_path.unlink(missing_ok=True)

    def record_command(self, pipe, ring: deque[bytes], noise: float) -> bytes | None:
        recorded = bytearray(b"".join(ring))
        threshold = max(80.0, noise * 2.4)
        speech_ms = 0
        silence_ms = 0
        total_ms = 0
        while True:
            chunk = read_chunk(pipe, timeout=10)
            if not chunk:
                break
            recorded.extend(chunk)
            total_ms += CHUNK_MS
            level = rms(chunk)
            if level >= threshold:
                speech_ms += CHUNK_MS
                silence_ms = 0
            else:
                silence_ms += CHUNK_MS
            if speech_ms >= self.cfg["minSpeechMs"] and silence_ms >= self.cfg["silenceMs"]:
                break
            if total_ms >= self.cfg["maxSeconds"] * 1000:
                break
            if speech_ms == 0 and total_ms >= 3000:
                break
        log.info(
            "gravação: %.1fs (fala %.1fs, silêncio final %.1fs, limiar %.0f)",
            total_ms / 1000,
            speech_ms / 1000,
            silence_ms / 1000,
            threshold,
        )
        return bytes(recorded) if speech_ms >= self.cfg["minSpeechMs"] else None

    def run_live(self) -> None:
        from vosk import KaldiRecognizer, Model, SetLogLevel

        SetLogLevel(-1)
        need_vosk = (
            self.cfg.get("wakeEngine", "vosk") == "vosk"
            or self.cfg.get("transcriber", "vosk") == "vosk"
        )
        if need_vosk:
            log.info("carregando modelo Vosk de %s", self.cfg["voskModel"])
            model = Model(self.cfg["voskModel"])
            recognizer = KaldiRecognizer(model, RATE)
        else:
            log.info("Vosk não é necessário (wake por template + transcrição whisper)")
            model = None
            recognizer = None
        ring: deque[bytes] = deque(maxlen=int(self.cfg["ringSeconds"] * 1000 / CHUNK_MS))
        noise = 120.0
        pipe = start_parec()

        template = None
        template_buffer = None
        template_window = 0
        template_hits = 0
        template_last = 0.0
        template_until = 0.0
        if self.cfg.get("wakeEngine", "vosk") == "template":
            try:
                import numpy as np
                from template_wake import TemplateMatcher

                template = TemplateMatcher(
                    Path(self.cfg["templateDir"]), float(self.cfg["templateThreshold"])
                )
                template_window = int(
                    (max(len(item) for item in template.templates) * 160 / RATE + 0.7) * RATE
                )
                template_buffer = np.zeros(0, dtype=np.float32)
                log.info(
                    "wake por template: %d amostras (limiar %.1f, votos %d)",
                    len(template.templates),
                    float(self.cfg["templateThreshold"]),
                    int(self.cfg["templateVotes"]),
                )
            except Exception as exc:
                log.warning("wake por template indisponível (%s); usando Vosk", exc)
                from vosk import KaldiRecognizer, Model, SetLogLevel

                SetLogLevel(-1)
                model = Model(self.cfg["voskModel"])
                recognizer = KaldiRecognizer(model, RATE)

        socket_path = control_socket_path()
        socket_path.unlink(missing_ok=True)
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        server.bind(str(socket_path))
        os.chmod(socket_path, 0o600)
        server.listen(5)
        threading.Thread(target=hotkey_worker, args=(socket_path,), daemon=True).start()
        if self.cfg.get("speakAllReplies", True):
            threading.Thread(target=self.api.global_monitor, daemon=True).start()
        write_status(state="idle")

        log.info(
            "ouvindo... (digam '%s <pedido>' ou pressionem F12)", self.cfg["name"]
        )

        try:
            while True:
                if pipe.poll() is not None:
                    error = b""
                    try:
                        error = pipe.stderr.read() if pipe.stderr else b""
                    except Exception:
                        pass
                    log.warning(
                        "parec parou (%s): %s; reiniciando",
                        pipe.returncode,
                        error.decode(errors="replace").strip()[:400],
                    )
                    pipe = start_parec()
                    if recognizer is not None: recognizer.Reset()
                    ring.clear()
                    time.sleep(1)
                    continue

                ready, _, _ = select.select([pipe.stdout, server], [], [], 5)

                if server in ready:
                    connection, _ = server.accept()
                    try:
                        request = connection.recv(65536)
                    finally:
                        connection.close()

                    action = None
                    text = None
                    images: list[str] = []
                    payload = request.strip()
                    if payload.startswith(b"{"):
                        try:
                            message = json.loads(payload)
                            action = message.get("action")
                            text = message.get("text")
                            images = [str(item) for item in message.get("images", []) or []]
                        except Exception:
                            action = None
                    elif payload == b"trigger":
                        action = "trigger"

                    if action == "text" and (text or images):
                        log.info(
                            "pedido por texto: %s (%d imagem(ns))",
                            text or "[imagem]",
                            len(images),
                        )
                        self.api.submit(str(text or ""), images)
                        continue

                    if action == "trigger":
                        log.info("gatilho pelo F12")
                        self.beep()
                        if recognizer is not None: recognizer.Reset()
                        ring.clear()
                        if template is not None:
                            template_buffer = np.zeros(0, dtype=np.float32)
                            template_hits = 0
                            template_until = time.monotonic() + 1.5
                        write_status(state="listening")
                        data = self.record_command(pipe, ring, noise)
                        if recognizer is not None: recognizer.Reset()
                        ring.clear()
                        if data:
                            self.handle_audio(data, model)
                        else:
                            notify(self.cfg, "Elie", "Não ouvi nenhum comando.")
                        continue

                    if action == "stop-tts":
                        log.info("cancelar leitura por atalho/botão")
                        self.speaker.stop()
                        write_status(state="idle")
                        notify(self.cfg, "Elie", "Leitura cancelada.")
                        continue

                if pipe.stdout not in ready:
                    continue

                chunk = read_exact(pipe.stdout, CHUNK_BYTES)
                if not chunk:
                    continue

                level = rms(chunk)
                if level < 600:
                    noise = 0.98 * noise + 0.02 * level

                if self.speaker.busy.is_set():
                    # Não ouvir a própria voz durante a leitura da resposta.
                    ring.append(chunk)
                    if recognizer is not None: recognizer.Reset()
                    if template is not None:
                        template_buffer = np.zeros(0, dtype=np.float32)
                        template_hits = 0
                    continue

                ring.append(chunk)

                if template is not None:
                    audio = np.frombuffer(chunk, dtype=np.int16).astype(np.float32) / 32768.0
                    template_buffer = np.concatenate([template_buffer, audio])
                    if len(template_buffer) > template_window:
                        template_buffer = template_buffer[-template_window:]
                    now = time.monotonic()
                    if (
                        now >= template_until
                        and now - template_last >= self.cfg["templateHopMs"] / 1000
                        and level > max(40.0, noise * 2.0)
                        and len(template_buffer) >= int(0.5 * RATE)
                    ):
                        template_last = now
                        distances = template.distances(template_buffer)
                        votes = sum(
                            1
                            for value in distances
                            if value < float(self.cfg["templateThreshold"])
                        )
                        if votes >= int(self.cfg["templateVotes"]):
                            template_hits += 1
                        else:
                            template_hits = 0
                        if template_hits >= int(self.cfg["templateConfirmations"]):
                            log.info(
                                "Élie detectado (distâncias %s)",
                                [round(value, 2) for value in distances],
                            )
                            template_buffer = np.zeros(0, dtype=np.float32)
                            template_hits = 0
                            template_until = time.monotonic() + 1.5
                        else:
                            continue
                    else:
                        continue
                else:
                    if recognizer is not None and recognizer.AcceptWaveform(chunk):
                        text = json.loads(recognizer.Result()).get("text", "")
                    else:
                        text = json.loads(recognizer.PartialResult()).get("partial", "")

                    if not self.wake.match(text):
                        continue
                    log.info("palavra de ativação: %s", text)

                self.beep()
                if recognizer is not None: recognizer.Reset()
                write_status(state="listening")
                data = self.record_command(pipe, ring, noise)
                ring.clear()
                if recognizer is not None: recognizer.Reset()
                if data:
                    self.handle_audio(data, model)
                else:
                    notify(self.cfg, "Elie", "Não ouvi nenhum comando.")
        finally:
            server.close()
            socket_path.unlink(missing_ok=True)

    def run_file(self, path: Path, session: str | None, dry_run: bool, wait: bool = False) -> None:
        from vosk import KaldiRecognizer, Model, SetLogLevel

        SetLogLevel(-1)
        model = Model(self.cfg["voskModel"])
        recognizer = KaldiRecognizer(model, RATE)
        ring: deque[bytes] = deque(maxlen=int(self.cfg["ringSeconds"] * 1000 / CHUNK_MS))

        with wave.open(str(path), "rb") as wf:
            if wf.getframerate() != RATE or wf.getnchannels() != 1 or wf.getsampwidth() != 2:
                raise SystemExit("use um WAV 16 kHz, mono, 16 bits")
            data = wf.readframes(wf.getnframes())

        triggered = False
        recorded = bytearray()
        for offset in range(0, len(data), CHUNK_BYTES):
            chunk = data[offset : offset + CHUNK_BYTES]
            if len(chunk) < CHUNK_BYTES:
                chunk = chunk + b"\x00" * (CHUNK_BYTES - len(chunk))
            if triggered:
                recorded.extend(chunk)
                continue
            ring.append(chunk)
            if recognizer.AcceptWaveform(chunk):
                text = json.loads(recognizer.Result()).get("text", "")
            else:
                text = json.loads(recognizer.PartialResult()).get("partial", "")
            if self.wake.match(text):
                log.info("wake: %s", text)
                triggered = True
                recorded.extend(b"".join(ring))

        if not triggered:
            final = json.loads(recognizer.FinalResult()).get("text", "")
            if self.wake.match(final):
                log.info("wake: %s", final)
                triggered = True
                recorded.extend(b"".join(ring))

        if not triggered:
            print("wake: não detectado")
            return

        wav_path = Path(tempfile.mkstemp(prefix="elie-", suffix=".wav", dir="/tmp")[1])
        try:
            write_wav(wav_path, bytes(recorded))
            text = transcribe(self.cfg, wav_path)
            command = extract_command(self.cfg, text).strip()
            print(f"transcrição: {text}")
            print(f"comando: {command}")
            if dry_run:
                print("dry-run: nada enviado")
                return
            if session:
                self.api.cfg["targetSession"] = session
            if command:
                thread = self.api.submit(command)
                if wait and thread:
                    thread.join(timeout=180)
        finally:
            wav_path.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Elie - voz para o OpenCode")
    parser.add_argument("--config", type=Path, help="caminho do config.json")
    parser.add_argument("--wav", type=Path, help="processa um WAV em vez do microfone")
    parser.add_argument("--session", help="ID da sessão de destino")
    parser.add_argument("--dry-run", action="store_true", help="não envia prompt")
    parser.add_argument("--wait", action="store_true", help="com --wav, espera a resposta ser falada")
    parser.add_argument("--test-tts", help="fala um texto de teste e sai")
    parser.add_argument(
        "--suggest-pronunciations",
        nargs="?",
        const="-",
        metavar="TEXTO",
        help="lista as pronúncias automáticas de um texto (padrão: stdin) e sai",
    )
    parser.add_argument(
        "--trigger", action="store_true", help="dispara a escuta (equivalente ao F12)"
    )
    parser.add_argument(
        "--textbox",
        action="store_true",
        help="abre a caixa de pedido (equivalente ao Fn+F12)",
    )
    parser.add_argument(
        "--toggle-mute",
        action="store_true",
        help="liga/desliga a voz (equivalente ao F9)",
    )
    parser.add_argument(
        "--stop-tts",
        action="store_true",
        help="interrompe a leitura de voz atual (equivalente ao Ctrl+Fn+F12)",
    )
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        stream=sys.stderr,
    )

    global CONFIG_PATH
    if args.config:
        CONFIG_PATH = args.config
    cfg = load_config()
    if args.session:
        cfg["targetSession"] = args.session

    if args.suggest_pronunciations is not None:
        text = (
            sys.stdin.read()
            if args.suggest_pronunciations == "-"
            else args.suggest_pronunciations
        )
        auto_path = Path(
            cfg.get("autoPronunciationsFile") or BASE / "pronunciations-auto.json.gz"
        )
        auto = load_auto_pronunciations(auto_path)
        manual = {
            str(term).lower(): str(spoken)
            for term, spoken in (cfg.get("pronunciations") or {}).items()
            if spoken
        }
        seen = sorted(
            {word.lower() for word in SPOKEN_WORD_RE.findall(text) if len(word) >= 3}
        )
        for word in seen:
            if word in manual:
                print(f"{word} -> {manual[word]} (manual)")
            elif word in auto:
                print(f"{word} -> {auto[word]} (auto)")
        return

    # Atalhos do Xfce (e de qualquer DE) chegam por linha de comando e falam
    # com o daemon pelo socket, sem depender do KGlobalAccel do KDE.
    socket_path = control_socket_path()
    if args.trigger:
        send_trigger(socket_path)
        return
    if args.textbox:
        ask_text(socket_path)
        return
    if args.toggle_mute:
        state = toggle_muted()
        notify(cfg, "Élie", "Voz desligada" if state else "Voz ligada")
        return

    if args.stop_tts:
        socket_path = control_socket_path()
        send_stop_tts(socket_path)
        return

    assistant = Assistant(cfg)

    if args.test_tts:
        assistant.speaker.speak(args.test_tts)
        return

    if args.wav:
        assistant.run_file(args.wav, args.session, args.dry_run, args.wait)
        return

    def shutdown(signum, frame):
        log.info("encerrando")
        assistant.speaker.stop()
        sys.exit(0)

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    assistant.run_live()


if __name__ == "__main__":
    main()
