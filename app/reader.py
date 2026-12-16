"""
Pedidos ao leitor isolado (sandbox.py) usados pelo Got It!, com as respostas conferidas.

Tudo que volta do leitor é tratado como vindo de um processo possivelmente tomado: números conferidos,
imagens só como pixels crus (com o tamanho batendo com os bytes), arquivos só pelo nome dentro da pasta
de troca, e o áudio/vídeo reconvertido só se for MP4 de verdade. Nenhuma função daqui importa Pillow, PDFium ou PyAV.
"""

from __future__ import annotations

import os
import secrets
import threading
from pathlib import Path

import sandbox
import trocacifra
from sandbox import SandboxCrashed, SandboxError, SandboxTimeout  # noqa: F401  (usados por quem importa)

MAX_IMAGE_PIXELS = 100_000_000
MAX_RENDER_PIXELS = 24_000_000
IMAGE_TIMEOUT = 120.0
PDF_TIMEOUT = 60.0
MEDIA_INFO_TIMEOUT = 60.0
MEDIA_CLEAN_TIMEOUT = 120.0              # sem aviso de andamento por 2 minutos: o leitor travou
PCM_TIMEOUT = 120.0
BAD = sandbox.BAD_ANSWER
UNSAFE_MESSAGE = sandbox.UNSAFE_MESSAGE


def _num(v, lo=None, hi=None, kind=float):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise SandboxError(BAD, "protocol")
    v = kind(v)
    if v != v or (lo is not None and v < lo) or (hi is not None and v > hi):
        raise SandboxError(BAD, "protocol")
    return v


def unsafe_kind(exc: Exception) -> bool:
    """Queda ou demora do leitor: o arquivo é tratado como perigoso (não é tentado de novo)."""
    return isinstance(exc, (SandboxCrashed, SandboxTimeout))


# --- imagens -------------------------------------------------------------------------------------

def clean_image(data: bytes) -> tuple[int, int, bool, bytearray]:
    """Bytes de uma imagem recebida → (largura, altura, tem transparência, pixels RGBA ou RGB)."""
    head, blobs = sandbox.worker("batch").call("image", {}, [data], timeout=IMAGE_TIMEOUT)
    w = _num(head.get("width"), 1, 200_000, int)
    h = _num(head.get("height"), 1, 200_000, int)
    mode = head.get("mode")
    if w * h > MAX_IMAGE_PIXELS or mode not in ("RGBA", "RGB") or len(blobs) != 1 \
            or len(blobs[0]) != w * h * len(mode):
        raise SandboxError(BAD, "protocol")
    return w, h, mode == "RGBA", blobs[0]


# --- PDF -----------------------------------------------------------------------------------------

def pdf_info(path, name: str = "view") -> tuple[int, list[tuple[float, float]]]:
    head, _ = sandbox.worker(name).call("pdf_info", {}, timeout=PDF_TIMEOUT, doc=sandbox.as_doc(path))
    n = _num(head.get("count"), 0, 10_000_000, int)
    sizes = []
    raw = head.get("sizes")
    if not isinstance(raw, list) or len(raw) > n:
        raise SandboxError(BAD, "protocol")
    for s in raw:
        if not isinstance(s, list) or len(s) != 2:
            raise SandboxError(BAD, "protocol")
        sizes.append((_num(s[0], 0, 1e7), _num(s[1], 0, 1e7)))
    return n, sizes


def pdf_render(path, page: int, px: int, name: str = "view"):
    """(largura, altura, pixels RGB) ou None se a página não existe."""
    head, blobs = sandbox.worker(name).call("pdf_render", {"page": int(page), "px": int(px)},
                                            timeout=PDF_TIMEOUT, doc=sandbox.as_doc(path))
    if head.get("missing"):
        return None
    w = _num(head.get("width"), 1, 100_000, int)
    h = _num(head.get("height"), 1, 100_000, int)
    if w * h > MAX_RENDER_PIXELS * 1.01 or len(blobs) != 1 or len(blobs[0]) != w * h * 3:
        raise SandboxError(BAD, "protocol")
    return w, h, blobs[0]


def pdf_text(path, limit_pages: int = 50, name: str = "batch") -> str:
    head, _ = sandbox.worker(name).call("pdf_text", {"limit": int(limit_pages)}, timeout=300,
                                        doc=sandbox.as_doc(path))
    text = head.get("text")
    if not isinstance(text, str):
        raise SandboxError(BAD, "protocol")
    return text


# --- áudio e vídeo -------------------------------------------------------------------------------

class Asset:
    """Uma mídia da biblioteca como fonte para o leitor: `opener()` devolve a mídia aberta (vault.SealedFile ou
    store.PlainFile, com .size e .read_at). Com o cofre, ela vai do arquivo cifrado da biblioteca direto para a
    troca cifrada, sem passar decifrada pelo disco (0.5.3, GW-2)."""

    def __init__(self, opener):
        self.opener = opener


class _Exchange:
    """
    Uma cópia do arquivo na pasta de troca, apagada no fim (com ou sem erro). Desde a 0.5.3 (GW-2), a cópia e a
    resposta do leitor ficam cifradas com uma chave de uso único (trocacifra), que vai ao leitor pelo canal.
    """

    def __init__(self, source, worker: sandbox.Worker, ext: str | None = None):
        """`source`: caminho, ou `Asset` (mídia da biblioteca)."""
        level = worker.ensure_started()
        self.dir = sandbox.exchange_dir(level)
        tag = secrets.token_hex(8)
        if ext is None:
            ext = Path(source).suffix.lower() if isinstance(source, (str, os.PathLike)) else ""
        self.name = f"e-{tag}{ext[:8]}" if source is not None else None
        self.out = f"s-{tag}.mp4"
        self.key = trocacifra.new_key()
        try:
            if isinstance(source, Asset):
                with source.opener() as f:
                    trocacifra.write_from(self.dir / self.name, self.key, f)
            elif source is not None:
                trocacifra.write_from(self.dir / self.name, self.key, source)
        except BaseException:
            self.__exit__()
            raise

    def args(self, **extra) -> dict:
        return {"name": self.name, "key": self.key.hex(), **extra}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        for n in (self.name, self.out):
            if n:
                try:
                    (self.dir / n).unlink()
                except OSError:
                    pass


def media_info(path, frame: bool = True, ext: str | None = None) -> dict:
    """{"duration", "video", "audio", "poster": (largura, altura, pixels RGB) ou None}."""
    w = sandbox.worker("batch")
    with sandbox.serialized(w):
        with _Exchange(path, w, ext) as ex:
            head, blobs = w.call("media_info", ex.args(frame=bool(frame)), timeout=MEDIA_INFO_TIMEOUT)
    info = {"duration": _num(head.get("duration", 0), 0, 1e7), "video": bool(head.get("video")),
            "audio": bool(head.get("audio")), "poster": None}
    if blobs:
        w = _num(head.get("width"), 1, 960, int)
        h = _num(head.get("height"), 1, 960, int)
        if len(blobs) != 1 or len(blobs[0]) != w * h * 3:
            raise SandboxError(BAD, "protocol")
        info["poster"] = (w, h, blobs[0])                 # pixels RGB
    return info


def media_clean(path, kind: str, store, on_progress=None, ext: str | None = None,
                max_side: int | None = None, crf: int | None = None) -> tuple[str, float]:
    """Reconverte o áudio ou vídeo no leitor isolado e guarda a cópia nova na biblioteca (cifrada, com o cofre),
    lida direto da troca cifrada. Devolve (SHA-256 da cópia nova, duração)."""
    w = sandbox.worker("batch")
    with sandbox.serialized(w):
        with _Exchange(path, w, ext) as ex:
            extra = {k: v for k, v in (("max_side", max_side), ("crf", crf)) if v is not None}
            head, _ = w.call("media_clean", ex.args(out=ex.out, kind=kind, **extra),
                             timeout=MEDIA_CLEAN_TIMEOUT, on_progress=on_progress)
            duration = _num(head.get("duration", 0), 0, 1e7)
            produced = ex.dir / ex.out
            if not produced.is_file() or produced.is_symlink():
                raise SandboxError(BAD, "protocol")
            try:
                with trocacifra.Reader(produced, ex.key) as f:
                    if f.size != _num(head.get("size"), 12, 1 << 40, int):
                        raise SandboxError(BAD, "protocol")
                    if f.read(12)[4:8] != b"ftyp":            # MP4/M4A de verdade
                        raise SandboxError(BAD, "protocol")
                    digest = store.import_stream(f, ".mp4" if kind == "video" else ".m4a")
            except trocacifra.TrocaError:
                raise SandboxError(BAD, "protocol") from None
    return digest, duration


def audio_pcm(path, on_progress=None, ext: str | None = None):
    """O áudio em 16 kHz mono float32 (numpy), decodificado no leitor isolado."""
    import numpy as np
    w = sandbox.worker("batch")
    with sandbox.serialized(w):
        with _Exchange(path, w, ext) as ex:
            head, blobs = w.call("audio_pcm", ex.args(), timeout=PCM_TIMEOUT, on_progress=on_progress)
    n = _num(head.get("samples"), 0, 6 * 3600 * 16000, int)
    if len(blobs) != 1 or len(blobs[0]) != n * 2:
        raise SandboxError(BAD, "protocol")
    return np.frombuffer(bytes(blobs[0]), dtype="<i2").astype(np.float32) / 32768.0


def clear_exchange() -> None:
    """Restos da pasta de troca (o app fechado no meio de uma conversão)."""
    for level in ("appcontainer", "process"):
        try:
            d = sandbox.exchange_dir(level)
        except Exception:
            continue
        for p in d.glob("*"):
            try:
                if p.is_file():
                    p.unlink()
            except OSError:
                pass


_status_lock = threading.Lock()


def status() -> dict:
    with _status_lock:
        return sandbox.status()
