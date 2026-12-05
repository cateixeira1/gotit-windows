"""Leitura das mídias guardadas na biblioteca: imagens (reduzidas para a tela, com cache) e páginas de
PDF. O original por SHA-256 nunca muda.

Desde a 0.3.0 (etapa 2 de segurança), esta janela só decodifica arquivos que o próprio Got It! gravou: a
cópia higienizada de cada imagem (cleaner.py). Páginas de PDF são desenhadas no leitor isolado e chegam
aqui como pixels. Pillow, PDFium e FFmpeg não são carregados neste processo."""

from __future__ import annotations

import threading
from collections import OrderedDict
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QSize, Qt
from PySide6.QtGui import QImage, QImageReader

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp", ".tif", ".tiff", ".heic", ".heif", ".avif"}
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".avi", ".wmv", ".mkv", ".webm"}
AUDIO_EXT = {".m4a", ".mp3", ".wav", ".aac", ".wma", ".ogg", ".flac", ".opus"}

# Limites para arquivos recebidos (0.2.0, ponto G11): acima disso o arquivo é recusado ao entrar, em vez de
# travar o app (ou gastar toda a memória) a cada abertura da nota. Os 100 milhões de pixels são os do Prumo.
MAX_IMAGE_PIXELS = 100_000_000
MAX_RENDER_PIXELS = 24_000_000           # uma página de PDF desenhada (3072 px de largura, até ~8000 de altura)
MAX_FILE_BYTES = {"image": 256 << 20, "pdf": 1 << 30, "audio": 4 << 30, "video": 16 << 30, "text": 20 << 20}


def too_big(path, kind: str) -> bool:
    try:
        return Path(path).stat().st_size > MAX_FILE_BYTES[kind]
    except OSError:
        return False                     # arquivo que não abre: a importação avisa


class _LRU:
    def __init__(self, budget_bytes: int):
        self.budget = budget_bytes
        self.used = 0
        self.items: OrderedDict = OrderedDict()
        self.lock = threading.Lock()

    def get(self, key):
        with self.lock:
            value = self.items.get(key)
            if value is not None:
                self.items.move_to_end(key)
            return value

    def put(self, key, image: QImage):
        size = image.sizeInBytes() if hasattr(image, "sizeInBytes") else image.width() * image.height() * 4
        with self.lock:
            if key in self.items:
                return
            self.items[key] = image
            self.used += size
            while self.used > self.budget and len(self.items) > 1:
                _, old = self.items.popitem(last=False)
                self.used -= old.sizeInBytes()


class Assets:
    def __init__(self, store):
        self.store = store
        self.cache = _LRU(160 * 1024 * 1024)
        self._pdf_counts: dict[str, int] = {}
        self._pdf_sizes: dict[str, list[tuple[float, float]]] = {}
        self._pdf_failed: set[str] = set()
        import cleaner
        self.cleaner = cleaner.Cleaner(store)
        self.cleaner.cleaned.connect(self._forget)

    def path(self, digest: str | None) -> Path | None:
        return self.store.asset_path(digest) if digest else None

    def state(self, digest: str | None) -> str | None:
        """"ok", "pending" (sendo preparada), "unsafe" (bloqueada) ou "failed" (não abre)."""
        if digest and digest in self._pdf_failed:
            return "unsafe" if self.store.clean_info(digest) and self.store.clean_info(digest)[0] == "unsafe" else "failed"
        return self.cleaner.state(digest)

    def clear(self) -> None:
        """Ao trancar o cofre: nenhuma imagem decifrada fica na memória do app."""
        with self.cache.lock:
            self.cache.items.clear()
            self.cache.used = 0
        self._pdf_counts.clear()
        self._pdf_sizes.clear()
        import sandbox
        for name in ("view", "batch"):              # o leitor isolado também esquece os documentos
            try:
                sandbox.worker(name).stop()
            except Exception:  # noqa: BLE001
                pass

    def _forget(self, digest: str) -> None:
        self._pdf_counts.pop(digest, None)
        self._pdf_sizes.pop(digest, None)

    # ------------------------------------------------------------------ imagens
    def image(self, digest: str | None, max_side: int = 2048) -> QImage | None:
        if not digest:
            return None
        bucket = 256
        while bucket < max_side and bucket < 4096:
            bucket *= 2
        key = ("img", digest, bucket)
        cached = self.cache.get(key)
        if cached is not None:
            return cached
        clean = self.store.clean_digest(digest)
        if clean is None:
            if self.store.clean_info(digest) is None and not self.store.locked:
                self.cleaner.request(digest, first=True)        # nota antiga: higieniza e redesenha depois
            return None
        try:
            data = self.store.asset_bytes(clean)               # decifrada na memória, com o cofre
        except Exception:  # noqa: BLE001 - cofre trancado, arquivo sumido ou alterado
            return None
        buf = QBuffer()
        buf.setData(QByteArray(data))
        buf.open(QIODevice.OpenModeFlag.ReadOnly)
        reader = QImageReader(buf)
        reader.setAutoTransform(False)                      # a cópia higienizada já está de pé
        size = reader.size()
        if size.isValid() and size.width() * size.height() > MAX_IMAGE_PIXELS:
            return None
        if size.isValid() and max(size.width(), size.height()) > bucket:
            scale = bucket / max(size.width(), size.height())
            reader.setScaledSize(QSize(max(1, int(size.width() * scale)), max(1, int(size.height() * scale))))
        image = reader.read()
        if image.isNull():
            return None
        self.cache.put(key, image)
        return image

    def image_size(self, digest: str) -> tuple[int, int]:
        img = self.image(digest, 1024)
        return (img.width(), img.height()) if img is not None else (400, 300)

    # ------------------------------------------------------------------ PDF (no leitor isolado)
    def _pdf_call(self, digest: str, fn, *args, **kw):
        import reader
        if digest in self._pdf_failed or self.cleaner.state(digest) == "unsafe":
            return None
        path = self.path(digest)
        if not path:
            return None
        import sandbox
        doc = sandbox.Doc.lazy(f"a:{digest}", lambda: self.store.asset_bytes(digest), path.stat().st_size)
        try:
            return fn(doc, *args, **kw)
        except reader.SandboxError as exc:
            if reader.unsafe_kind(exc):
                self._pdf_failed.add(digest)
                from PySide6.QtCore import QThread
                if QThread.currentThread() == self.cleaner.thread():
                    self.store.set_clean(digest, "unsafe", detail=str(exc))
            elif exc.kind not in ("unavailable",):
                self._pdf_failed.add(digest)
            return None

    def _pdf_info(self, digest: str):
        if digest not in self._pdf_counts:
            import reader
            info = self._pdf_call(digest, reader.pdf_info)
            if info is None:
                return 0, []
            self._pdf_counts[digest], self._pdf_sizes[digest] = info
        return self._pdf_counts[digest], self._pdf_sizes[digest]

    def pdf_page_count(self, digest: str) -> int:
        return self._pdf_info(digest)[0] if digest else 0

    def pdf_page_size(self, digest: str, index: int) -> tuple[float, float]:
        n, sizes = self._pdf_info(digest)
        if 0 <= index < len(sizes) and sizes[index][0] > 0 and sizes[index][1] > 0:
            return sizes[index]
        return 595.0, 842.0

    def pdf_page(self, digest: str | None, index: int, width_px: int) -> QImage | None:
        if not digest:
            return None
        bucket = 256
        while bucket < width_px and bucket < 3072:
            bucket = int(bucket * 1.5)
        key = ("pdf", digest, index, bucket)
        cached = self.cache.get(key)
        if cached is not None:
            return cached
        import reader
        r = self._pdf_call(digest, reader.pdf_render, index, bucket)
        if r is None:
            return None
        w, h, px = r
        image = QImage(px, w, h, w * 3, QImage.Format.Format_RGB888).copy()
        self.cache.put(key, image)
        return image

    def pdf_text(self, digest: str, limit_pages: int = 50) -> str:
        import reader
        return self._pdf_call(digest, reader.pdf_text, limit_pages) or ""


def qimage_scaled(image: QImage, w: int, h: int) -> QImage:
    return image.scaled(w, h, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
