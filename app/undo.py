"""Desfazer e refazer únicos para a nota: digitação (pelo histórico de cada texto, agrupada por
pausa de 1 s e no máximo 5 s) e mudanças em objetos, tinta, páginas e ajustes (diferenças por
objeto, aplicadas no lugar, sem recriar a página)."""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QTextCursor

LIMIT = 300


@dataclass
class TextEntry:
    item: object
    count: int = 1
    first: float = field(default_factory=time.monotonic)
    last: float = field(default_factory=time.monotonic)
    label: str = "Digitação"
    steps: int = -1             # tamanho da pilha de desfazer do Qt depois desta entrada
    where: object = None        # onde a pessoa estava digitando (na cena): o desfazer mostra ali
    base: int = -1              # tamanho da pilha antes dela (desfazer volta exatamente até aqui)


@dataclass
class DeltaEntry:
    label: str
    diff: dict
    wraps: int = 0              # passos de contorno do texto causados por esta ação (ver attach_wrap)
    wrap_item: object = None


@dataclass
class CompoundEntry:
    """Vários passos que a pessoa vê como um só (ex.: texto arrastado para fora do parágrafo:
    sai do texto e vira um objeto)."""
    label: str
    entries: list
    wraps: int = 0
    wrap_item: object = None


class History(QObject):
    changed = Signal()

    def __init__(self, editor):
        super().__init__()
        self.editor = editor
        self.entries: list = []
        self.index = 0
        self.applying = False
        self._seen: dict = {}       # id do texto -> tamanho da pilha do Qt na última vez que olhamos

    def clear(self) -> None:
        self.entries.clear()
        self.index = 0
        self._seen.clear()
        self.changed.emit()

    def _truncate(self) -> None:
        del self.entries[self.index:]

    def _trim(self) -> None:
        extra = len(self.entries) - LIMIT
        if extra > 0:
            del self.entries[:extra]
            self.index -= extra

    silent = False          # mudanças automáticas (contorno de objetos) não viram passo próprio

    def text_command(self, item) -> None:
        if self.applying or self.silent:
            return
        now = time.monotonic()
        steps = item.document().availableUndoSteps()
        before = self._seen.get(id(item))
        self._seen[id(item)] = steps
        top = self.entries[self.index - 1] if self.index else None
        # edição juntada à anterior (joinPreviousEditBlock): o Qt avisa de novo, mas continua sendo
        # um passo só no texto; não conta outro (senão o desfazer voltaria passos a mais)
        where = self._where(item)
        if isinstance(top, TextEntry) and top.item is item and steps == top.steps and self.index == len(self.entries):
            top.last = now
            return
        self._truncate()
        if isinstance(top, TextEntry) and top.item is item and now - top.last < 1.0 and now - top.first < 5.0:
            top.count += 1
            top.last = now
            top.steps = steps
            top.where = where or top.where
        else:
            base = before if before is not None and before < steps else steps - 1
            self.entries.append(TextEntry(item, steps=steps, where=where, base=base))
            self.index += 1
        self._trim()
        self.changed.emit()

    @staticmethod
    def _where(item):
        try:
            block = item.textCursor().block()
            r = item.document().documentLayout().blockBoundingRect(block)
            return item.mapRectToScene(r)
        except (RuntimeError, AttributeError):
            return None

    def attach_wrap(self, item) -> None:
        """O texto da nota acabou de contornar os objetos de outro jeito (um passo no desfazer do Qt,
        feito sem avisar o histórico). O passo fica com a ação de cima: desfazê-la tira também o
        contorno que ela causou, e as contas do desfazer do texto continuam certas."""
        self._seen[id(item)] = item.document().availableUndoSteps()
        if not self.index:
            return
        top = self.entries[self.index - 1]
        if isinstance(top, TextEntry) and top.item is item:
            top.count += 1
            top.steps = item.document().availableUndoSteps()
        elif isinstance(top, TextEntry):
            return
        else:
            top.wraps += 1
            top.wrap_item = item

    def break_group(self) -> None:
        """Colar, mudar de posição ou formatar separam a digitação seguinte."""
        top = self.entries[self.index - 1] if self.index else None
        if isinstance(top, TextEntry):
            top.last = -1e9

    def push_delta(self, label: str, diff: dict) -> None:
        if self.applying or not diff:
            return
        self._truncate()
        self.entries.append(DeltaEntry(label, diff))
        self.index += 1
        self._trim()
        self.changed.emit()

    def begin_group(self) -> int:
        self.break_group()
        self._truncate()
        return self.index

    def end_group(self, start: int, label: str) -> None:
        if self.index - start < 1:
            return
        parts = self.entries[start:self.index]
        del self.entries[start:self.index]
        self.entries.insert(start, CompoundEntry(label, parts))
        self.index = start + 1
        self.changed.emit()

    def can_undo(self) -> bool:
        return self.index > 0

    def can_redo(self) -> bool:
        return self.index < len(self.entries)

    def undo_label(self) -> str:
        return self.entries[self.index - 1].label if self.can_undo() else ""

    def redo_label(self) -> str:
        return self.entries[self.index].label if self.can_redo() else ""

    def undo(self) -> None:
        if not self.can_undo():
            return
        entry = self.entries[self.index - 1]
        self.applying = True
        try:
            self._apply(entry, undo=True)
        finally:
            self.applying = False
        self.index -= 1
        self.changed.emit()
        self.editor.content_changed()

    def redo(self) -> None:
        if not self.can_redo():
            return
        entry = self.entries[self.index]
        self.applying = True
        try:
            self._apply(entry, undo=False)
        finally:
            self.applying = False
        self.index += 1
        self.changed.emit()
        self.editor.content_changed()

    def _apply(self, entry, undo: bool) -> None:
        wraps = getattr(entry, "wraps", 0)
        if wraps and undo:
            self._wrap_steps(entry, undo=True)
        self._apply_inner(entry, undo)
        if wraps and not undo:
            self._wrap_steps(entry, undo=False)

    def _wrap_steps(self, entry, undo: bool) -> None:
        try:
            doc = entry.wrap_item.document()
        except (RuntimeError, AttributeError):
            return
        for _ in range(entry.wraps):
            if undo and doc.isUndoAvailable():
                doc.undo()
            elif not undo and doc.isRedoAvailable():
                doc.redo()
        self._seen[id(entry.wrap_item)] = doc.availableUndoSteps()

    def _apply_inner(self, entry, undo: bool) -> None:
        if isinstance(entry, CompoundEntry):
            for e in (reversed(entry.entries) if undo else entry.entries):
                self._apply(e, undo)
        elif isinstance(entry, TextEntry):
            self._text(entry, undo=undo)
        else:
            self.editor.scene.apply_states({k: v[0 if undo else 1] for k, v in entry.diff.items()})

    def _text(self, entry: TextEntry, undo: bool) -> None:
        item = entry.item
        try:
            doc = item.document()
        except RuntimeError:
            return
        cursor = QTextCursor(doc)
        if entry.base >= 0:
            # pela posição na pilha do Qt (contar avisos não serve: um passo juntado a outro avisa de
            # novo, e o desfazer voltava passos a mais)
            guard = 0
            if undo:
                while doc.isUndoAvailable() and doc.availableUndoSteps() > entry.base and guard < 10000:
                    doc.undo(cursor)
                    guard += 1
            else:
                while doc.isRedoAvailable() and doc.availableUndoSteps() < entry.steps and guard < 10000:
                    doc.redo(cursor)
                    guard += 1
        else:
            for _ in range(entry.count):
                if undo and doc.isUndoAvailable():
                    doc.undo(cursor)
                elif not undo and doc.isRedoAvailable():
                    doc.redo(cursor)
        self._seen[id(item)] = doc.availableUndoSteps()
        # a tela fica onde a pessoa estava mexendo (e não salta para onde o cursor voltou)
        self.editor.focus_text(item, cursor, show=entry.where)
