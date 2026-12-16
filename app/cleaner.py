"""
Importação higienizada (0.3.0, ponto G02): toda mídia recebida passa pelo leitor isolado antes de a
janela mostrá-la.

- Imagem: o leitor devolve os pixels; o Got It! grava um PNG (com transparência) ou JPEG novo.
- Áudio e vídeo: o leitor grava uma cópia reconvertida (AAC; H.264 + AAC). É ela que a janela toca.
- PDF: não há cópia; as páginas são sempre desenhadas no leitor isolado (assets.py). Aqui só se confere
  que ele abre.

O original fica guardado (decisão 3 do plano), para "Salvar como" devolver o arquivo como veio. A
relação original → cópia fica no banco (Store.clean_assets). Um arquivo que derruba o leitor ou passa do
tempo vira "inseguro" e não é tentado de novo; a nota mostra "bloqueado" no lugar dele.

Mídias de notas antigas (de antes da 0.3.0) são higienizadas em segundo plano, aos poucos, na primeira
vez que aparecem na tela ou na varredura que começa um pouco depois de o app abrir.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QObject, Qt, Signal
from PySide6.QtGui import QImage

import reader
import sandbox

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp", ".tif", ".tiff", ".heic", ".heif", ".avif"}
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".avi", ".wmv", ".mkv", ".webm"}
AUDIO_EXT = {".m4a", ".mp3", ".wav", ".aac", ".wma", ".ogg", ".flac", ".opus"}
MAX_IMAGE_BYTES = 256 << 20


def kind_of(path: Path | None) -> str | None:
    if path is None:
        return None
    ext = path.suffix.lower()
    return ("image" if ext in IMAGE_EXT else "pdf" if ext == ".pdf" else "video" if ext in VIDEO_EXT
            else "audio" if ext in AUDIO_EXT else None)


CLEAN_MAX_SIDE = 4096


LOSSLESS_MAGIC = (b"\x89PNG", b"GIF8", b"BM", b"II*\x00", b"MM\x00*")


def lossless(data: bytes) -> bool:
    """O arquivo recebido é de um formato sem perda (PNG, GIF, BMP, TIFF)? Só olha os primeiros bytes."""
    return data[:4].startswith(LOSSLESS_MAGIC)


def encode_image(w: int, h: int, alpha: bool, pixels, keep_lossless: bool = False) -> tuple[bytes, str]:
    """Pixels crus → PNG (com transparência, ou quando o original era sem perda) ou JPEG, gravados pelo Qt deste
    processo. 0.6.4: a cópia passa a ser a única guardada de uma imagem nova, então um print de tela em PNG
    continua PNG (sem os borrões do JPEG nas letras)."""
    fmt = QImage.Format.Format_RGBA8888 if alpha else QImage.Format.Format_RGB888
    img = QImage(pixels, w, h, w * (4 if alpha else 3), fmt).copy()
    # 0.6.4: a cópia higienizada só serve para mostrar e exportar, que nunca pedem mais que 4096 pixels
    # (assets.image). Fotos de 48 a 200 megapixels ocupavam várias vezes isso; o original fica como estava.
    if max(w, h) > CLEAN_MAX_SIDE:
        img = img.scaled(CLEAN_MAX_SIDE, CLEAN_MAX_SIDE, Qt.AspectRatioMode.KeepAspectRatio,
                         Qt.TransformationMode.SmoothTransformation)
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    if alpha or keep_lossless:
        ok, ext = img.save(buf, "PNG"), ".png"
    else:
        ok, ext = img.save(buf, "JPG", 92), ".jpg"
    if not ok:
        raise ValueError("não foi possível gravar a imagem")
    return bytes(ba.data()), ext


class Result:
    def __init__(self, original: str, status: str, clean: str | None = None, detail: str = "", extra=None):
        self.original, self.status, self.clean, self.detail = original, status, clean, detail
        self.extra = extra or {}


class Cleaner(QObject):
    cleaned = Signal(str)                    # mídia original: a cópia higienizada ficou pronta (ou bloqueada)
    progress = Signal(str, float)            # mídia, fração (conversão de vídeo)
    _done = Signal(object)

    def __init__(self, store, parent=None):
        super().__init__(parent)
        self.store = store
        self._queue: deque = deque()
        self._queued: set[str] = set()
        self._callbacks: dict[str, list] = {}
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._stop = False
        self.paused = False
        self._done.connect(self._apply, Qt.ConnectionType.QueuedConnection)

    # ------------------------------------------------------------------ pedidos
    def state(self, digest: str | None) -> str | None:
        """"ok" (pode mostrar), "pending" (ainda não higienizada), "unsafe" ou "failed"; None sem mídia."""
        if not digest:
            return None
        info = self.store.clean_info(digest)
        if info is None:
            return "pending"
        return "ok" if info[0] in ("ok", "self") else info[0]

    def request(self, digest: str | None, then=None, first: bool = False, job: str = "clean") -> None:
        """Higieniza em segundo plano; `then(result)` roda na janela quando terminar."""
        if not digest:
            return
        key = f"{job}:{digest}"
        with self._lock:
            if then is not None:
                self._callbacks.setdefault(key, []).append(then)
            if key in self._queued:
                if first:
                    try:
                        self._queue.remove((job, digest))
                        self._queue.appendleft((job, digest))
                    except ValueError:
                        pass
                return
            self._queued.add(key)
            (self._queue.appendleft if first else self._queue.append)((job, digest))
        self._ensure_thread()
        self._wake.set()

    def info(self, digest: str, then) -> None:
        """Duração e capa de um áudio/vídeo (lidas no leitor isolado), para a nota."""
        self.request(digest, then, first=True, job="info")

    def clean_now(self, digest: str) -> Result:
        """Higieniza já, nesta linha de execução (inserir uma imagem: a nota espera alguns décimos)."""
        res = self.process("clean", digest)
        self._apply(res, emit=False)
        return res

    def sweep(self, digests) -> int:
        """Varredura das mídias antigas: as que nunca passaram pelo leitor entram na fila, no fim."""
        n = 0
        for d in digests:
            if self.store.clean_info(d) is None and self.store.asset_path(d) is not None:
                self.request(d)
                n += 1
        return n

    def shutdown(self) -> None:
        self._stop = True
        self._wake.set()

    # ------------------------------------------------------------------ trabalho
    def _ensure_thread(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            self._stop = False
            self._thread = threading.Thread(target=self._run, name="gotit-higienizar", daemon=True)
            self._thread.start()

    def _run(self) -> None:
        while not self._stop:
            with self._lock:
                item = self._queue.popleft() if self._queue and not self.paused else None
            if item is None:
                self._wake.wait(1.0)
                self._wake.clear()
                continue
            job, digest = item
            try:
                res = self.process(job, digest)
            except Exception as exc:  # noqa: BLE001  (nunca derruba a linha de execução)
                res = Result(digest, "retry", detail=repr(exc)[:300])
            with self._lock:
                self._queued.discard(f"{job}:{digest}")
            res.job = job
            self._done.emit(res)

    def process(self, job: str, digest: str) -> Result:
        import vault
        store = self.store
        if store.asset_path(digest) is None:
            return Result(digest, "missing")
        try:
            ext = store.asset_ext(digest)
            kind = kind_of(Path("x" + ext))
            # o leitor isolado recebe a mídia decifrada pelo canal (imagens, PDFs) ou, para áudio e vídeo, numa cópia
            # na pasta de troca dele, cifrada com uma chave de uso único (0.5.3, GW-2)
            source = reader.Asset(lambda: store.open_asset(digest))
            if job == "info":
                return self._info(digest, source, ext, kind)
            if kind == "image":
                return self._image(digest)
            if kind in ("video", "audio"):
                return self._media(digest, source, ext, kind)
            if kind == "pdf":
                with store.open_asset(digest) as f:
                    size = f.size
                doc = sandbox.Doc.lazy(f"a:{digest}", lambda: store.asset_bytes(digest), size)
                reader.pdf_info(doc, name="batch")
                return Result(digest, "self")
            return Result(digest, "failed", detail="tipo de arquivo desconhecido")
        except sandbox.SandboxError as exc:
            if reader.unsafe_kind(exc):
                return Result(digest, "unsafe", detail=str(exc))
            if exc.kind in ("unavailable",):
                return Result(digest, "retry", detail=getattr(exc, "detail", str(exc)))
            return Result(digest, "failed", detail=f"{exc.kind}: {exc}")
        except vault.VaultLocked:
            return Result(digest, "retry", detail="cofre trancado")
        except vault.VaultError as exc:
            return Result(digest, "failed", detail=str(exc))
        except OSError as exc:
            return Result(digest, "retry", detail=repr(exc))

    def _image(self, digest: str) -> Result:
        with self.store.open_asset(digest) as f:
            if f.size > MAX_IMAGE_BYTES:
                return Result(digest, "failed", detail="arquivo grande demais")
            data = f.read_all()
        keep = lossless(data)
        w, h, alpha, pixels = reader.clean_image(data)
        data, ext = encode_image(w, h, alpha, pixels, keep_lossless=keep)
        clean = self.store.import_bytes(data, ext)
        return Result(digest, "ok", clean, extra={"size": (w, h)})

    def _media(self, digest: str, source, ext: str, kind: str) -> Result:
        def progress(done, total, _msg=None):
            if total:
                self.progress.emit(digest, min(1.0, done / total))
        # a cópia reconvertida vai da troca cifrada direto para a biblioteca (sem dados\tmp às claras: 0.5.3, GW-2)
        clean, duration = reader.media_clean(source, kind, self.store, progress, ext=ext)
        return Result(digest, "ok", clean, extra={"duration": duration})

    def _info(self, digest: str, source, ext: str, kind: str | None) -> Result:
        info = reader.media_info(source, frame=kind == "video", ext=ext)
        extra = {"duration": info["duration"]}
        if info["poster"] is not None:
            w, h, px = info["poster"]
            data, _ = encode_image(w, h, False, px)
            extra["poster"] = self.store.import_bytes(data, ".jpg")
            extra["poster_size"] = (w, h)
        return Result(digest, "info", extra=extra)

    # ------------------------------------------------------------------ resultado (na janela)
    def _apply(self, res: Result, emit: bool = True) -> None:
        job = getattr(res, "job", "clean")
        if res.status in ("ok", "self", "unsafe", "failed"):
            try:
                self.store.set_clean(res.original, res.status, res.clean, res.detail)
            except Exception:  # noqa: BLE001
                pass
        elif res.status == "info" and res.extra.get("poster"):
            try:
                self.store.set_clean(res.extra["poster"], "self")
            except Exception:  # noqa: BLE001
                pass
        elif res.status == "retry":
            if res.detail != "cofre trancado":        # trancado: a varredura ao destrancar pega de novo
                self._retry_later(res.original, job)
        with self._lock:
            callbacks = self._callbacks.pop(f"{job}:{res.original}", [])
        for cb in callbacks:
            try:
                cb(res)
            except Exception:  # noqa: BLE001
                import traceback
                traceback.print_exc()
        if emit and res.status != "retry":
            self.cleaned.emit(res.original)

    def _retry_later(self, digest: str, job: str) -> None:
        """O leitor não abriu (ou o disco falhou): tenta de novo daqui a um minuto, sem marcar o arquivo."""
        def later():
            time.sleep(60)
            if not self._stop:
                self.request(digest, job=job)
        threading.Thread(target=later, daemon=True).start()
