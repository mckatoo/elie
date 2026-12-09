#!/usr/bin/env python3
"""Gera pronunciations-auto.json.gz: pronúncia aproximada pt-BR de palavras inglesas.

Usa o CMUdict (dicionário de pronúncia do inglês) e converte o ARPAbet para
uma grafia que o Edge TTS pt-BR lê de forma parecida com o inglês. Compostos
(watchdog, gitignore, ...) são separados nas duas palavras de origem.

Palavras que também existem em português são descartadas via a lista do
LibreOffice pt_BR, para não estragar a leitura do texto normal.

Uso:
    python3 tools/build_pronunciations.py

Os arquivos baixados ficam em data/ e o resultado em
pronunciations-auto.json.gz, ambos ignorados pelo git.
"""

from __future__ import annotations

import argparse
import gzip
import json
import re
import shutil
import subprocess
import sys
import unicodedata
import urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
DATA = BASE / "data"

CMU_URL = "https://raw.githubusercontent.com/cmusphinx/cmudict/master/cmudict.dict"
PT_URL = "https://raw.githubusercontent.com/LibreOffice/dictionaries/master/pt_BR/pt_BR.dic"
PT_AFF_URL = "https://raw.githubusercontent.com/LibreOffice/dictionaries/master/pt_BR/pt_BR.aff"

VOWELS = {
    "AA": "á", "AE": "é", "AH": "â", "AO": "ó", "AW": "áu", "AY": "ái",
    "EH": "é", "ER": "ér", "EY": "êi", "IH": "i", "IY": "í", "OW": "ou",
    "OY": "ói", "UH": "u", "UW": "u",
}
CONSONANTS = {
    "B": "b", "CH": "tch", "D": "d", "DH": "d", "F": "f", "G": "g",
    "HH": "r", "JH": "dj", "K": "k", "L": "l", "M": "m", "N": "n",
    "NG": "ng", "P": "p", "R": "r", "S": "s", "SH": "ch", "T": "t",
    "TH": "f", "V": "v", "W": "u", "Y": "i", "Z": "z", "ZH": "j",
}
# "g" antes de i/e soaria /ʒ/ em português.
SOFT_G = {"IH", "IY", "EH", "EY"}
WORD_RE = re.compile(r"^[a-z][a-z'-]*$")


def download(url: str, path: Path) -> Path:
    if path.exists() and path.stat().st_size > 0:
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    print(f"baixando {url} -> {path}", file=sys.stderr)
    with urllib.request.urlopen(url, timeout=120) as response:
        path.write_bytes(response.read())
    return path


def load_cmudict(path: Path) -> dict[str, list[str]]:
    words: dict[str, list[str]] = {}
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.split("#")[0].strip()
        if not line:
            continue
        parts = line.split()
        word = parts[0].lower()
        if word in words:
            continue
        words[word] = [re.sub(r"\d", "", phone).upper() for phone in parts[1:]]
    return words


def load_portuguese(path: Path) -> set[str]:
    raw = path.read_bytes()
    for encoding in ("utf-8", "latin-1"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        return set()

    words: set[str] = set()
    for line in text.splitlines()[1:]:  # primeira linha é a contagem
        word = line.split("/")[0].strip()
        if not word or word.startswith("#"):
            continue
        word = unicodedata.normalize("NFKD", word)
        word = "".join(ch for ch in word if not unicodedata.combining(ch))
        word = word.lower()
        if WORD_RE.match(word):
            words.add(word)
    return words


def arpa_to_pt(phones: list[str]) -> str:
    out: list[str] = []
    for index, phone in enumerate(phones):
        following = phones[index + 1] if index + 1 < len(phones) else None
        if phone in VOWELS:
            out.append(VOWELS[phone])
        elif phone == "G":
            out.append("gu" if following in SOFT_G else "g")
        elif phone == "C":
            out.append("k")
        else:
            out.append(CONSONANTS.get(phone, ""))
    return re.sub(r"(.)\1{2,}", r"\1\1", "".join(out))


def split_compound(word: str, cmu: dict[str, list[str]]) -> tuple[str, str] | None:
    for index in range(3, len(word) - 2):
        first, second = word[:index], word[index:]
        if first in cmu and second in cmu:
            return first, second
    return None


def convert(word: str, cmu: dict[str, list[str]], cache: dict[str, str]) -> str | None:
    if word in cache:
        return cache[word] or None
    value: str | None = None
    if word in cmu:
        whole = arpa_to_pt(cmu[word])
        parts = split_compound(word, cmu)
        if parts:
            first, second = (arpa_to_pt(cmu[part]) for part in parts)
            # Só separa quando a pronúncia das partes coincide com a palavra
            # inteira (watchdog -> uátch dóg), preservando a prosódia.
            if first + second == whole:
                value = f"{first} {second}"
        value = value or whole
    else:
        parts = split_compound(word, cmu)
        if parts:
            value = f"{arpa_to_pt(cmu[parts[0]])} {arpa_to_pt(cmu[parts[1]])}"
    cache[word] = value or ""
    return value


def portuguese_valid(words: list[str], dic: Path) -> set[str]:
    """Palavras que o hunspell considera português válido (inclui flexões)."""
    hunspell = shutil.which("hunspell")
    if hunspell and dic.with_suffix(".aff").exists():
        try:
            result = subprocess.run(
                [hunspell, "-d", str(dic.with_suffix("")), "-l", "-i", "UTF-8"],
                input="\n".join(words),
                capture_output=True,
                text=True,
                timeout=600,
            )
            wrong = {line.strip().lower() for line in result.stdout.splitlines() if line.strip()}
            valid = {word for word in words if word not in wrong}
            print(f"hunspell: {len(valid)} palavras válidas em português", file=sys.stderr)
            return valid
        except Exception as exc:  # hunspell é só uma otimização
            print(f"hunspell indisponível ({exc}); usando lista de lemas", file=sys.stderr)
    return load_portuguese(dic)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cmudict", type=Path, default=DATA / "cmudict.dict")
    parser.add_argument("--portuguese", type=Path, default=DATA / "pt_BR.dic")
    parser.add_argument("--output", type=Path, default=BASE / "pronunciations-auto.json.gz")
    parser.add_argument("--min-length", type=int, default=3)
    parser.add_argument("--no-download", action="store_true")
    args = parser.parse_args()

    if not args.no_download:
        download(CMU_URL, args.cmudict)
        download(PT_URL, args.portuguese)
        download(PT_AFF_URL, args.portuguese.with_suffix(".aff"))
    for path in (args.cmudict, args.portuguese):
        if not path.exists():
            print(f"arquivo não encontrado: {path}", file=sys.stderr)
            return 1

    cmu = load_cmudict(args.cmudict)
    candidates = [
        word for word in cmu if len(word) >= args.min_length and WORD_RE.match(word)
    ]
    portuguese = portuguese_valid(candidates, args.portuguese)
    print(f"CMUdict: {len(cmu)} palavras; candidatas: {len(candidates)}", file=sys.stderr)

    cache: dict[str, str] = {}
    mapping: dict[str, str] = {}
    for word in cmu:
        if len(word) < args.min_length or not WORD_RE.match(word):
            continue
        if word in portuguese:
            continue
        spoken = convert(word, cmu, cache)
        if spoken and spoken != word:
            mapping[word] = spoken

    print(f"pronúncias geradas: {len(mapping)}", file=sys.stderr)
    with gzip.open(args.output, "wt", encoding="utf-8", compresslevel=9) as handle:
        json.dump(mapping, handle, ensure_ascii=False, separators=(",", ":"))
    size = args.output.stat().st_size
    print(f"gravado {args.output} ({size / 1e6:.1f} MB)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
