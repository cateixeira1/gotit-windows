"""
Marca "baixado da internet" (Zone.Identifier) dos arquivos (0.3.0, ponto G12). Do Prumo PDF (winsys.py).

O Windows grava essa marca num fluxo alternativo do arquivo (arquivo:Zone.Identifier) quando ele vem de um
navegador ou de um e-mail. O Office, o leitor de PDF e o SmartScreen usam a marca para abrir o arquivo no
modo protegido. Ao entrar numa nota, o arquivo é copiado para a biblioteca, e a cópia perdia a marca; agora
o Got It! guarda a marca do original e a devolve ao arquivo que sai ("Salvar como", PDF exportado).
"""

from __future__ import annotations

import os
import re
from pathlib import Path

ZONE_STREAM = ":Zone.Identifier"


def read_zone(path) -> str | None:
    if os.name != "nt":
        return None
    try:
        with open(f"{Path(path)}{ZONE_STREAM}", "r", encoding="utf-8", errors="replace") as f:
            text = f.read(65536)
    except OSError:
        return None
    return text if "ZoneId" in text else None


def zone_id(text: str | None) -> int:
    m = re.search(r"ZoneId\s*=\s*(\d+)", text or "")
    return int(m.group(1)) if m else -1


def write_zone(path, text: str | None) -> bool:
    if os.name != "nt" or not text:
        return False
    try:
        with open(f"{Path(path)}{ZONE_STREAM}", "w", encoding="utf-8", newline="\r\n") as f:
            f.write(text)
        return True
    except OSError:
        return False


def strongest(zones) -> str | None:
    """A marca mais restritiva (internet vence intranet, por exemplo)."""
    best = None
    for z in zones or ():
        if z and zone_id(z) > zone_id(best):
            best = z
    return best
