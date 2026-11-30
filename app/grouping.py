"""Agrupar objetos, como no Canva: o grupo se seleciona, move e muda de tamanho como um objeto só.

- Agrupar (Ctrl+G) com dois ou mais objetos selecionados; Desagrupar (Ctrl+Shift+G).
- Clicar num objeto do grupo seleciona o grupo inteiro; arrastar move todos.
- Uma moldura com 8 alças envolve o grupo: os cantos aumentam e diminuem sem deformar (com
  Shift, livres) e os lados esticam. Cada objeto acompanha na mesma proporção.
- Os objetos guardam ``group`` (o mesmo identificador) no estado; a moldura não é gravada."""

from __future__ import annotations

import uuid

from PySide6.QtCore import QLineF, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainterPath, QPen
from PySide6.QtWidgets import QGraphicsItem

import theme

HANDLE = 6.0
ACCENT = QColor(theme.ACCENT)


def new_group_id() -> str:
    return str(uuid.uuid4())


def group_of(item) -> str | None:
    st = getattr(item, "data_state", None) or {}
    return st.get("group") or None


def members(scene, gid: str) -> list:
    return [it for it in scene.items_by_id.values() if group_of(it) == gid]


def selected_group(scene) -> str | None:
    """O grupo, se a seleção é exatamente um grupo inteiro."""
    sel = [it for it in scene.selectedItems() if hasattr(it, "block_id")]
    if len(sel) < 2:
        return None
    gids = {group_of(it) for it in sel}
    if len(gids) != 1:
        return None
    gid = gids.pop()
    if gid is None or len(members(scene, gid)) != len(sel):
        return None
    return gid


class GroupFrame(QGraphicsItem):
    """Moldura do grupo selecionado, com as alças."""

    def __init__(self, scene):
        super().__init__()
        self.canvas = scene
        self.gid = None
        self.r = QRectF()
        self._drag = None
        self.setZValue(5e5)
        self.setAcceptedMouseButtons(Qt.MouseButton.LeftButton)
        self.hide()

    # ------------------------------------------------------------------ geometria
    def _scale(self) -> float:
        views = self.scene().views() if self.scene() else []
        z = views[0].transform().m11() if views else 1.0
        return 1.0 / max(0.05, z)

    def refresh(self) -> None:
        gid = selected_group(self.canvas)
        self.gid = gid
        if gid is None:
            self.hide()
            return
        r = QRectF()
        for it in members(self.canvas, gid):
            r = r.united(it.mapRectToScene(it.rect()))
        self.prepareGeometryChange()
        self.r = r
        self.show()
        self.update()

    def handle_points(self) -> list[QPointF]:
        r = self.r
        return [r.topLeft(), r.topRight(), r.bottomRight(), r.bottomLeft(),
                QPointF(r.center().x(), r.top()), QPointF(r.right(), r.center().y()),
                QPointF(r.center().x(), r.bottom()), QPointF(r.left(), r.center().y())]

    def boundingRect(self) -> QRectF:
        m = 30 * self._scale()
        return self.r.adjusted(-m, -m, m, m)

    def shape(self) -> QPainterPath:
        # só as alças recebem o clique; o resto passa para os objetos (arrastar move o grupo)
        path = QPainterPath()
        path.setFillRule(Qt.FillRule.WindingFill)
        s = self._scale()
        for p in self.handle_points():
            path.addEllipse(p, (HANDLE + 3) * s, (HANDLE + 3) * s)
        return path

    def paint(self, painter, option, widget=None):
        if getattr(self.canvas, "exporting", False):
            return
        s = self._scale()
        painter.setRenderHint(painter.RenderHint.Antialiasing)
        painter.setPen(QPen(ACCENT, 1.4 * s, Qt.PenStyle.DashLine))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(self.r)
        painter.setBrush(QColor("white"))
        painter.setPen(QPen(ACCENT, 1.4 * s))
        for i, p in enumerate(self.handle_points()):
            if i < 4:
                painter.drawEllipse(p, HANDLE * s, HANDLE * s)
            else:
                long, short = HANDLE * 1.7 * s, HANDLE * 0.62 * s
                w, h = (long, short) if i in (4, 6) else (short, long)
                painter.drawRoundedRect(QRectF(p.x() - w, p.y() - h, 2 * w, 2 * h), short, short)

    # ------------------------------------------------------------------ mouse
    def _hit(self, pos: QPointF):
        s = self._scale()
        for i, p in enumerate(self.handle_points()):
            if QLineF(pos, p).length() <= (HANDLE + 3) * s:
                return i
        return None

    def mousePressEvent(self, event):
        h = self._hit(event.scenePos())
        if h is None or self.gid is None:
            event.ignore()
            return
        items = members(self.canvas, self.gid)
        self._drag = {"handle": h, "rect": QRectF(self.r),
                      "frames": {it.block_id: it.mapRectToScene(it.rect()) for it in items}}
        self.canvas.begin_change()
        event.accept()

    def mouseMoveEvent(self, event):
        d = self._drag
        if d is None:
            return
        r0, h, p = d["rect"], d["handle"], event.scenePos()
        left, top, right, bottom = r0.left(), r0.top(), r0.right(), r0.bottom()
        hx = {0: "l", 1: "r", 2: "r", 3: "l", 4: None, 5: "r", 6: None, 7: "l"}[h]
        vy = {0: "t", 1: "t", 2: "b", 3: "b", 4: "t", 5: None, 6: "b", 7: None}[h]
        if hx == "l":
            left = min(p.x(), right - 20)
        elif hx == "r":
            right = max(p.x(), left + 20)
        if vy == "t":
            top = min(p.y(), bottom - 20)
        elif vy == "b":
            bottom = max(p.y(), top + 20)
        new = QRectF(QPointF(left, top), QPointF(right, bottom))
        corner = hx and vy
        if corner and not (event.modifiers() & Qt.KeyboardModifier.ShiftModifier) and r0.height() > 0:
            k = max(new.width() / max(1e-6, r0.width()), new.height() / max(1e-6, r0.height()))   # o eixo que mais mudou manda
            new.setWidth(r0.width() * k)
            new.setHeight(r0.height() * k)
            if hx == "l":
                new.moveRight(r0.right())
            if vy == "t":
                new.moveBottom(r0.bottom())
        sx, sy = new.width() / max(1e-6, r0.width()), new.height() / max(1e-6, r0.height())
        for it in members(self.canvas, self.gid):
            f = d["frames"].get(it.block_id)
            if f is None:
                continue
            nx = new.left() + (f.left() - r0.left()) * sx
            ny = new.top() + (f.top() - r0.top()) * sy
            it.resize_to(f.width() * sx, f.height() * sy)
            it.setPos(it.pos() + QPointF(nx, ny) - it.mapRectToScene(it.rect()).topLeft())
            self.canvas.item_moved(it)
        self.refresh()
        event.accept()

    def mouseReleaseEvent(self, event):
        if self._drag is not None:
            self._drag = None
            self.canvas.end_change("Redimensionar grupo")
            ed = self.canvas.editor
            if ed is not None:
                ed.content_changed()
        event.accept()
