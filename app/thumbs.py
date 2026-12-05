"""Miniaturas das notas por revisão: só a nota que mudou desde a última miniatura é aberta e
desenhada; a nota aberta é desenhada da memória."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

import core

WIDTH = 300


class Thumbs:
    def __init__(self, window):
        self.window = window
        self.dir = core.cache_dir(window.store.data_dir) / "thumbs"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.memory: dict[str, tuple[int, QImage]] = {}
        self._rendering: set[str] = set()

    def _path(self, doc_id: str, rev: int) -> Path:
        return self.dir / f"{doc_id}-{rev}.png"

    def _drop_old(self, doc_id: str, keep: int) -> None:
        for p in self.dir.glob(f"{doc_id}-*.png"):
            if p.name != f"{doc_id}-{keep}.png":
                try:
                    p.unlink()
                except OSError:
                    pass

    def put_live(self, doc_id: str, rev: int, image: QImage) -> None:
        """Guarda a miniatura (cifrada com a chave "local miniaturas", com o cofre)."""
        self.memory[doc_id] = (rev, image)
        try:
            from PySide6.QtCore import QBuffer, QByteArray, QIODevice
            ba = QByteArray()
            buf = QBuffer(ba)
            buf.open(QIODevice.OpenModeFlag.WriteOnly)
            image.save(buf, "PNG")
            data = bytes(ba.data())
            v = self.window.store.vault
            if v is not None:
                data = v.seal_local(data, "miniaturas")
            path = self._path(doc_id, rev)
            tmp = path.with_name(path.name + ".part")
            tmp.write_bytes(data)
            tmp.replace(path)
            self._drop_old(doc_id, rev)
        except Exception:
            pass

    def clear_memory(self) -> None:
        self.memory.clear()

    def wipe(self) -> None:
        """Apaga todas as miniaturas do disco (ao ligar o cofre: as antigas eram abertas)."""
        self.memory.clear()
        for p in self.dir.glob("*"):
            try:
                p.unlink()
            except OSError:
                pass

    def get(self, doc_id: str, rev: int) -> QImage | None:
        hit = self.memory.get(doc_id)
        if hit and hit[0] == rev:
            return hit[1]
        path = self._path(doc_id, rev)
        if path.exists():
            img = QImage()
            try:
                data = path.read_bytes()
                v = self.window.store.vault
                if v is not None:
                    data = v.open_local(data, "miniaturas")
                elif data[:8] != b"\x89PNG\r\n\x1a\n":
                    data = b""
                img.loadFromData(data, "PNG")
            except Exception:  # noqa: BLE001 - cofre trancado ou miniatura de outro cofre: desenha de novo
                img = QImage()
            if not img.isNull():
                self.memory[doc_id] = (rev, img)
                return img
        if doc_id in self._rendering:
            return hit[1] if hit else None
        return self.render(doc_id, rev)

    def render(self, doc_id: str, rev: int) -> QImage | None:
        from canvas import CanvasScene
        doc = self.window.store.load(doc_id)
        if doc is None:
            return None
        self._rendering.add(doc_id)
        try:
            family = self.window.settings.value("defaultFont", None)
            size = float(self.window.settings.value("defaultFontSize", 12))
            import theme
            scene = CanvasScene(doc, self.window.assets, editor=None, resolver=self.window.resolve_note,
                                default_font=(family or theme.default_text_family(), size))
            img = scene.render_page(0, WIDTH)
            scene.deleteLater()
        except Exception:
            img = None
        finally:
            self._rendering.discard(doc_id)
        if img is not None:
            self.put_live(doc_id, doc.get("revision", rev), img)
        return img

    def small(self, info) -> QImage | None:
        img = self.get(info.id, info.revision)
        return img.scaledToWidth(88, Qt.TransformationMode.SmoothTransformation) if img is not None else None

    def forget(self, doc_id: str) -> None:
        self.memory.pop(doc_id, None)
        for p in self.dir.glob(f"{doc_id}-*.png"):
            try:
                p.unlink()
            except OSError:
                pass
