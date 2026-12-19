"""Editor de uma nota ou Teia: canvas, barra de formatação, ferramentas, páginas, desfazer
único, gravação automática, inserção de mídias, exportar PDF e imprimir."""

from __future__ import annotations

import copy
import math
import json
import re
import time
from datetime import date, datetime
from pathlib import Path

from PySide6.QtCore import QMarginsF, QMimeData, QPointF, QRectF, QSizeF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (QColor, QDesktopServices, QFont, QGuiApplication, QImage, QKeySequence, QPageLayout, QPainterPath, QPainterPathStroker,
                           QPageSize, QPainter, QPdfWriter, QShortcut, QTextCharFormat, QTextCursor, QTextListFormat)
from PySide6.QtWidgets import (QApplication, QDialog, QFileDialog, QGraphicsItem, QHBoxLayout, QInputDialog, QLabel,
                               QMenu, QMessageBox, QVBoxLayout, QWidget)

import assets as assets_mod
import dialogs
import icons
import ink
import items as items_mod
import model
import shapes
import abnt
import textfmt
import theme
from canvas import CanvasScene, StoryItem
from canvas_view import INK_TOOLS, CanvasView
from editor_ui import FormatBar, PagesPanel, RoundButton, ToolsPanel, swatch_icon
from media import AudioController, RecorderDialog, VideoDialog
from textitem import EditableText
from undo import DeltaEntry, History, TextEntry
from i18n import raw, tr, trf, trn

OBJ_MIME = "application/x-gotit-objects"
IMAGE_FILTER = "Imagens (*.png *.jpg *.jpeg *.heic *.heif *.webp *.gif *.bmp *.tif *.tiff)"
VIDEO_FILTER = "Vídeos (*.mp4 *.mov *.m4v *.avi *.wmv *.mkv *.webm)"
AUDIO_FILTER = "Áudio (*.m4a *.mp3 *.wav *.aac *.wma *.ogg *.flac *.opus)"


def ink_box(points) -> tuple[float, float, float, float]:
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def ink_groups(scene, pending: list[str]) -> list[tuple[list[str], list[str]]]:
    """Grupos de traços de caneta na mesma linha e perto uns dos outros. Cada grupo começa nos
    traços novos e cresce com a tinta que já estava ao lado (uma conta escrita com pausas é lida
    inteira). Devolve (todos os traços do grupo, só os novos)."""
    strokes = {sid: st.state() for sid, st in scene.strokes_by_id.items() if (st.data_state.get("tool") or "pen") == "pen"}
    boxes = {sid: ink_box(st["points"]) for sid, st in strokes.items() if st.get("points")}
    page = {sid: st.get("pageID") for sid, st in strokes.items()}

    def near(a, b) -> bool:
        if page[a] != page[b]:
            return False
        A, B = boxes[a], boxes[b]
        ha, hb = A[3] - A[1], B[3] - B[1]
        overlap = min(A[3], B[3]) - max(A[1], B[1])
        # traços chatos ("−", "=") contam se ficarem dentro da altura do vizinho
        if overlap < 0.3 * min(ha, hb) - 1.0:
            return False
        gap = max(B[0] - A[2], A[0] - B[2], 0.0)
        limit = max(18.0, 1.1 * max(ha, hb))
        grid = scene.grid_at(scene.page_index_of(page[a]), (A[1] + A[3]) / 2)
        if grid:
            limit = max(limit, 1.3 * grid[0])     # quadriculado: um símbolo por quadrado, com folga
        return gap <= limit
    seen: set = set()
    groups = []
    for start in pending:
        if start in seen or start not in boxes:
            continue
        group, todo = [start], [start]
        seen.add(start)
        while todo:
            cur = todo.pop()
            for other in boxes:
                if other not in seen and near(cur, other):
                    seen.add(other)
                    group.append(other)
                    todo.append(other)
        groups.append((group, [g for g in group if g in pending]))
    return groups


# 0.6.4: "Reduzir vídeo" e Ajustes › Vídeos ao inserir (como no iPhone): título, lado maior, qualidade (CRF do H.264)
VIDEO_IMPORT_KEY = "videoImportReduction"
def _undo_word(label: str) -> str:
    """Nome da última ação no meio da frase ("Desfazer digitação"): traduzido e com inicial minúscula, menos em
    alemão (substantivo com maiúscula) e em chinês."""
    import i18n
    t = tr(label)
    return t if i18n.current() in ("de", "zh-CN") else t[:1].lower() + t[1:]


VIDEO_QUALITIES = {"high": ("Alta (até 1080p)", 1920, 26), "medium": ("Média (até 720p)", 1280, 28)}

class ChronologyItem(QGraphicsItem):
    """Setas discretas da cronologia da Teia (pela data de criação das notas). É derivada:
    não é gravada e mover um cartão não muda a cronologia."""

    def __init__(self, editor):
        super().__init__()
        self.editor = editor
        self.setZValue(8)
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)

    def boundingRect(self):
        sc = self.scene()
        return sc.sceneRect() if sc else QRectF()

    def paint(self, painter, option, widget=None):
        sc = self.scene()
        if sc is None or not self.editor.show_chronology:
            return
        cards = []
        for it in sc.items_by_id.values():
            if isinstance(it, items_mod.NoteRefItem):
                info = sc.resolve_note(it.data_state.get("documentID"))
                if info:
                    cards.append((info.get("createdRaw") or "", it))
        cards.sort(key=lambda c: c[0])
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = QColor(theme.MUTED)
        color.setAlpha(150)
        from PySide6.QtGui import QPen
        for (_, a), (_, b) in zip(cards, cards[1:]):
            ca = a.mapToScene(QPointF(a.w / 2, a.h / 2))
            cb = b.mapToScene(QPointF(b.w / 2, b.h / 2))
            pa = items_mod._edge_point(a, ca, cb)
            pb = items_mod._edge_point(b, cb, ca)
            painter.setPen(QPen(color, 1.4, Qt.PenStyle.DashLine))
            painter.drawLine(pa, pb)
            items_mod.draw_arrow_head(painter, pa, pb, 1.2, color)


def _whole_tables(c: QTextCursor) -> QTextCursor:
    """Seleção que toca uma tabela do texto passa a cobrir a tabela inteira (0.2.1). Antes, arrastar uma
    seleção de células copiava a tabela para o novo lugar e deixava a antiga, com as células vazias."""
    import textfmt
    doc = c.document()
    a, b = c.selectionStart(), c.selectionEnd()
    ca, cb = _at(doc, a), _at(doc, b)
    ta_, tb_ = ca.currentTable(), cb.currentTable()
    if ta_ is not None and ta_ == tb_ and ta_.cellAt(ca) == ta_.cellAt(cb):
        return c                            # trecho dentro de uma célula só: anda só o trecho
    changed = True
    while changed:
        changed = False
        for t in textfmt.tables_in(doc):
            ta, tb = max(0, t.firstPosition() - 1), min(doc.characterCount() - 1, t.lastPosition() + 1)
            if a < tb and b > ta and (a > ta or b < tb):
                a, b = min(a, ta), max(b, tb)
                changed = True
    out = QTextCursor(doc)
    out.setPosition(a)
    out.setPosition(b, QTextCursor.MoveMode.KeepAnchor)
    return out


def _at(doc, pos: int) -> QTextCursor:
    c = QTextCursor(doc)
    c.setPosition(pos)
    return c


def docx_target_ok(path) -> bool:
    """Onde "Salvar no arquivo do Word" pode gravar (0.5.2, auditoria GW-6): só um caminho absoluto comum que
    termina em .docx; nada de caminho de dispositivo (\\\\.\\, \\\\?\\) nem de atalho/ligação para outro lugar."""
    if not isinstance(path, str) or not path or len(path) > 32767 or "\0" in path:
        return False
    if path.startswith(("\\\\.\\", "\\\\?\\", "//./", "//?/")):
        return False
    p = Path(path)
    if not p.is_absolute() or p.suffix.lower() != ".docx":
        return False
    try:
        if p.is_symlink() or (p.exists() and not p.is_file()):
            return False
    except OSError:
        return False
    return True


class Editor(QWidget):
    saved = Signal(str)
    openRequested = Signal(str)
    sidebarToggle = Signal()
    assistantRequested = Signal()
    trashed = Signal(str)
    teiaRequested = Signal(list)

    def __init__(self, window):
        super().__init__()
        self.window = window
        self.store = window.store
        self.assets = window.assets
        self.settings = window.settings
        self.scene: CanvasScene | None = None
        self.doc: dict | None = None
        self.history = History(self)
        self.media = AudioController(self)
        self.active_text = None
        self.dirty = False
        self.tool = "select"
        self.last_ink = "pen"
        self.ink = {"pen": {"color": "#1F2933", "width": 2.0}, "marker": {"color": "#F1BE5D", "width": 14.0},
                    "pencil": {"color": "#374151", "width": 1.6}}
        self.eraser_whole = False
        self.eraser_radius = 9.0
        self.show_chronology = True
        self._waiting_media: set[str] = set()      # vídeos e áudios pedidos antes de a cópia segura ficar pronta
        self._adopt_media: set[str] = set()        # 0.6.4: originais inseridos agora; a cópia segura os substitui
        self._find_dialog = None
        self._last_state = None
        self._ink_pending: list = []
        self._ink_times: dict = {}
        hl = self.settings.value("lastHighlight", theme.HIGHLIGHTS[0][1])
        self.last_highlight = hl if any(hl == v for _, v in theme.HIGHLIGHTS) else theme.HIGHLIGHTS[0][1]

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.bar = FormatBar(self)
        lay.addWidget(self.bar)
        body = QHBoxLayout()
        body.setSpacing(0)
        self.pages_panel = PagesPanel(self)
        self.pages_panel.hide()
        self.view = CanvasView(self)
        self.tools = ToolsPanel(self)
        import ruler as ruler_mod
        self.ruler = ruler_mod.Ruler(self)
        center = QVBoxLayout()
        center.setContentsMargins(0, 0, 0, 0)
        center.setSpacing(0)
        center.addWidget(self.ruler)
        center.addWidget(self.view, 1)
        body.addWidget(self.pages_panel)
        body.addLayout(center, 1)
        body.addWidget(self.tools)
        lay.addLayout(body, 1)
        self.bar.flow.center_fn = self.bar_center
        self.view.zoomChanged.connect(lambda *_: QTimer.singleShot(0, self.recenter_bar))
        self.view.horizontalScrollBar().valueChanged.connect(lambda *_: self.recenter_bar())
        self.toast_label = QLabel(self.view)
        self.toast_label.setTextFormat(Qt.TextFormat.PlainText)
        self.toast_label.setStyleSheet("background: rgba(31,41,51,0.92); color: white; padding: 8px 14px; border-radius: 10px;")
        self.toast_label.hide()
        self.pen_button = RoundButton("pen", "Desenhar com a caneta (ou voltar à seleção)")
        self.pen_button.setParent(self.view)
        self.pen_button.clicked.connect(self.toggle_pen)
        self.ai_button = RoundButton("sparkle", "Assistente", theme.TEAL)
        self.ai_button.setCheckable(False)
        self.ai_button.setParent(self.view)
        self.ai_button.clicked.connect(self.assistantRequested.emit)

        self.bar.sidebar.clicked.connect(self.sidebarToggle.emit)
        self.bar.undo.clicked.connect(self.undo)
        self.bar.redo.clicked.connect(self.redo)
        self.bar.bold.clicked.connect(lambda: self.fmt("bold"))
        self.bar.italic.clicked.connect(lambda: self.fmt("italic"))
        self.bar.underline.clicked.connect(lambda: self.fmt("underline"))
        self.bar.strike.clicked.connect(lambda: self.fmt("strike"))
        self.bar.font_combo.activated.connect(lambda i: self.fmt("family", self.bar.font_combo.itemText(i)))
        self.bar.size_combo.activated.connect(lambda i: self._size_from_combo())
        self.bar.size_combo.lineEdit().returnPressed.connect(self._size_from_combo)
        self.bar.style_combo.activated.connect(lambda i: self.fmt("named", self.bar.style_combo.itemData(i)))
        self.bar.title.editingFinished.connect(self._title_edited)
        self.bar.pages.toggled.connect(self._toggle_pages)
        self.bar.tools.setChecked(True)
        self.bar.tools.toggled.connect(self._toggle_tools)
        self.bar.ruler.setChecked(self.settings.value("rulerVisible", "true") == "true")
        self.ruler.setVisible(self.bar.ruler.isChecked())
        self.bar.ruler.toggled.connect(self._toggle_ruler)
        self.view.horizontalScrollBar().valueChanged.connect(self.ruler.update)
        self.view.zoomChanged.connect(lambda *_: self.ruler.update())
        self.bar.set_fonts(theme.text_families())
        self.view.zoomChanged.connect(lambda z: self.bar.zoom.setText(f"{round(z * 100)}%"))
        self.view.visiblePageChanged.connect(self._visible_page)
        self.pages_panel.page_clicked.connect(self.scroll_to_page)
        self.history.changed.connect(self._history_changed)

        self.save_timer = QTimer(self, singleShot=True, interval=800, timeout=self.save_now)
        self.thumb_timer = QTimer(self, singleShot=True, interval=2500, timeout=self._update_thumbs)
        self.state_timer = QTimer(self, interval=180, timeout=self._refresh_state)
        self.state_timer.start()
        self.ink_timer = QTimer(self, singleShot=True, interval=1100, timeout=self._ink_pause)
        self.keep_timer = QTimer(self, singleShot=True, interval=500, timeout=self._update_keep_breaks)
        self.wrap_timer = QTimer(self, singleShot=True, interval=250, timeout=self.update_wrap)
        self._shortcuts()
        self.tools.show_ink(self.ink["pen"]["color"], self.ink["pen"]["width"])
        self.tools.whole.setChecked(False)
        self._history_changed()

    # ================================================================== abrir e gravar
    def open_document(self, doc: dict, find: str | None = None, part: str | None = None) -> None:
        self.save_now()
        self.media.stop()
        old = self.scene
        self.doc = doc
        family = self.settings.value("defaultFont", theme.default_text_family())
        size = float(self.settings.value("defaultFontSize", 12))
        self.scene = CanvasScene(doc, self.assets, editor=self, resolver=self.window.resolve_note,
                                 default_font=(family, size))
        self.scene.pagesChanged.connect(lambda: self.thumb_timer.start())
        self.scene.story.document().contentsChanged.connect(self.keep_timer.start)
        self.scene.story.document().contentsChanged.connect(self.wrap_timer.start)
        self.chrono = ChronologyItem(self)
        if doc.get("kind") == "web":
            self.scene.addItem(self.chrono)
        self.view.setScene(self.scene)
        self.history.clear()
        self.active_text = self.scene.story
        self.bar.title.setText(doc.get("title") or "")
        self.bar.title.setCursorPosition(0)
        simple = bool(doc["canvas"].get("simpleNote"))
        self.tools.setVisible(not simple and self.bar.tools.isChecked())
        self.bar.tools.setEnabled(not simple)
        self.pen_button.setVisible(not simple)
        canvas = doc["canvas"]
        for w, key in ((self.tools.recognize, "recognizeDiagrams"), (self.tools.handwriting, "handwritingToText"),
                       (self.tools.equations, "solveEquations")):
            w.blockSignals(True)
            w.setChecked(bool(canvas.get(key)))
            w.blockSignals(False)
        self.tools.hw_font.blockSignals(True)
        self.tools.hw_font.setCurrentText(canvas.get("handwritingFont") or "Caveat")
        self.tools.hw_font.blockSignals(False)
        self.set_tool("select")
        self.dirty = False
        self.view.resetTransform()
        self.bar.add_cards.setVisible(doc.get("kind") == "web")
        QTimer.singleShot(0, self._after_open(find, part))
        if old is not None:
            old.editor = None
            old.deleteLater()
        self.store.mark_opened(doc["id"])
        self._update_bar_for_kind()
        self.thumb_timer.start()

    def _update_keep_breaks(self) -> None:
        """"Manter com o parágrafo seguinte" (e títulos): o parágrafo desce para a página de baixo
        quando ficaria sozinho no pé da página. Não mexe enquanto há algo para refazer."""
        sc = self.scene
        if sc is None or self.history.applying:
            return
        doc = sc.story.document()
        if doc.isRedoAvailable():
            return
        block, any_keep = doc.firstBlock(), False
        while block.isValid():
            if textfmt.keeps_with_next(block) or textfmt.state_bits(block) & textfmt.AUTO_BREAK:
                any_keep = True
                break
            block = block.next()
        if not any_keep:
            return
        need = textfmt.keep_breaks(doc, sc.page_h)
        doc.contentsChanged.disconnect(self.keep_timer.start)
        try:
            if textfmt.apply_keep_breaks(doc, need):
                self.content_changed()
        finally:
            doc.contentsChanged.connect(self.keep_timer.start)

    def group_selection(self) -> None:
        import grouping
        blocks = self.selected_blocks()
        if len(blocks) < 2:
            self.toast("Selecione dois ou mais objetos para agrupar (Shift+clique ou arraste uma área com o Laço).")
            return
        gid = grouping.new_group_id()
        with self.scene.change("Agrupar"):
            for it in blocks:
                it.data_state["group"] = gid
        self.scene.group_frame.refresh()
        self.scene.update()
        self.content_changed()

    def ungroup_selection(self) -> None:
        import grouping
        blocks = [b for b in self.selected_blocks() if grouping.group_of(b)]
        if not blocks:
            return
        with self.scene.change("Desagrupar"):
            for it in blocks:
                it.data_state.pop("group", None)
        self.scene.group_frame.refresh()
        self.scene.update()
        self.content_changed()

    def fit_sticky(self, sticky) -> bool:
        """Texto colado num post-it: se não cabe, a letra diminui (tudo na mesma proporção) até
        caber; se já cabe, fica como foi colado. Junto com o colar no desfazer."""
        try:
            doc = sticky.text.document()
        except (RuntimeError, AttributeError):
            return False
        avail = sticky.text_rect().height()
        if doc.size().height() <= avail + 0.5:
            return False
        base = doc.defaultFont().pointSizeF() or 18.0
        sizes = []
        block = doc.firstBlock()
        while block.isValid():
            it = block.begin()
            while not it.atEnd():
                frag = it.fragment()
                sizes.append((frag.position(), frag.length(), frag.charFormat().fontPointSize() or 0.0))
                it += 1
            block = block.next()
        c = QTextCursor(doc)
        c.joinPreviousEditBlock() if doc.availableUndoSteps() else c.beginEditBlock()
        scale = 1.0
        while doc.size().height() > avail + 0.5 and base * scale > 4.5:
            scale *= 0.92
            f = doc.defaultFont()
            f.setPointSizeF(base * scale)
            doc.setDefaultFont(f)
            for pos, n, pt in sizes:
                cur = QTextCursor(doc)
                cur.setPosition(pos)
                cur.setPosition(pos + n, QTextCursor.MoveMode.KeepAnchor)
                cf = QTextCharFormat()
                cf.setFontPointSize(max(4.0, (pt or base) * scale))
                cur.mergeCharFormat(cf)
        c.endEditBlock()
        sticky.data_state["fontSize"] = round(base * scale, 1)
        self.content_changed()
        return True

    # ------------------------------------------------------------------ arrastar texto e tabelas
    def _story_text_width(self, src) -> float:
        doc = src.document()
        w = doc.textWidth() if doc.textWidth() > 0 else doc.pageSize().width()
        if src is self.scene.story:
            return self.text_width()
        return max(60.0, w - 2 * doc.documentMargin())

    def lift_start(self, src, lift: dict) -> bool:
        """Começo do arraste: o trecho selecionado (ou a tabela) segue o mouse por cima de tudo.
        Uma tabela que já é um objeto (ou está numa caixa) só anda junto com o objeto."""
        from PySide6.QtWidgets import QGraphicsTextItem
        sc = self.scene
        if sc is None:
            return False
        owner = getattr(src, "owner", None)
        if lift["kind"] == "table" and owner is not None:
            lift["owner"], lift["start_pos"] = owner, QPointF(owner.pos())
            src.clearFocus()
            sc.begin_change()
            return True
        doc = src.document()
        c = QTextCursor(src.textCursor())
        if lift["kind"] == "table":
            t = lift["table"]
            lift["rows"], lift["columns"] = t.rows(), t.columns()
            c = QTextCursor(doc)
            c.setPosition(max(0, t.firstPosition() - 1))
            c.setPosition(min(doc.characterCount() - 1, t.lastPosition() + 1), QTextCursor.MoveMode.KeepAnchor)
        if not c.hasSelection():
            return False
        if lift["kind"] == "text":
            c = _whole_tables(c)            # seleção que pega células de uma tabela leva a tabela inteira
        frag = c.selection()
        if not frag.toPlainText().strip() and lift["kind"] == "text":
            return False
        if lift["kind"] == "text":
            # sai do texto tudo o que foi selecionado, mas o bloco que anda não leva as linhas vazias
            # de antes e de depois (Selecionar tudo pega as linhas do clicar e digitar)
            t = QTextCursor(c)
            a, b = t.selectionStart(), t.selectionEnd()
            import wrap
            while a < b and (doc.characterAt(a) in wrap.BLANK or wrap.in_wrap_frame(_at(doc, a))):
                a += 1
            while b > a and doc.characterAt(b - 1) in wrap.BLANK:
                b -= 1
            t.setPosition(a)
            t.setPosition(b, QTextCursor.MoveMode.KeepAnchor)
            frag = wrap.clean_fragment(c.selection(), trim=True)
            lift["frag"] = frag
        first = t.selectionStart() if lift["kind"] == "text" else c.selectionStart()   # onde a prévia começa
        ghost = QGraphicsTextItem()
        import safehtml
        ghost.setDocument(safehtml.SafeTextDocument(ghost))
        ghost.document().setDefaultFont(doc.defaultFont())
        ghost.document().setDocumentMargin(2)
        ghost.setHtml(safehtml.clean(frag.toHtml()))
        full = self._story_text_width(src)
        ghost.setTextWidth(full)
        if lift["kind"] == "text":
            ghost.setTextWidth(min(full, ghost.document().idealWidth() + 6))
        ghost.setOpacity(0.72)
        ghost.setZValue(1e6)
        start_block = doc.findBlock(first)
        start_rect = doc.documentLayout().blockBoundingRect(start_block)
        line = start_block.layout()
        x0, y0 = start_rect.left(), start_rect.top()
        if lift["kind"] == "text" and line is not None and line.lineCount():
            ln = line.lineForTextPosition(first - start_block.position())
            if ln.isValid():
                x0 += ln.cursorToX(first - start_block.position())[0]
                y0 += ln.y()
        top_left = src.mapToScene(QPointF(x0, y0))
        ghost.setPos(top_left)
        sc.addItem(ghost)
        lift.update({"ghost": ghost, "grab": lift["scene"] - top_left, "range": c, "src": src})
        return True

    def lift_move(self, src, lift: dict, scene_pos: QPointF) -> None:
        if "owner" in lift:
            owner = lift["owner"]
            owner.setPos(lift["start_pos"] + (scene_pos - lift["scene"]))
            self.scene.item_moved(owner)
            return
        lift["ghost"].setPos(scene_pos - lift["grab"])
        self.view.ensureVisible(QRectF(scene_pos, scene_pos).adjusted(-4, -4, 4, 4), 20, 40)

    def lift_drop(self, src, lift: dict, scene_pos: QPointF) -> None:
        """Soltou: o trecho sai do texto e vira uma caixa de texto (ou tabela) ali, na camada de
        cima, por cima de qualquer objeto. Um passo só de desfazer."""
        sc = self.scene
        if "owner" in lift:
            sc.end_change("Mover tabela")
            self.content_changed()
            return
        ghost = lift.pop("ghost")
        table = lift["kind"] == "table"
        pad = items_mod.TableItem.padding if table else items_mod.TextBoxItem.padding
        drop = ghost.pos() - QPointF(pad, pad)          # o texto fica onde estava a prévia
        w = ghost.textWidth() + 2 * pad
        h = ghost.boundingRect().height() + 2 * pad
        html = ghost.document().toHtml()
        plain = ghost.document().toPlainText()
        text_at = ghost.pos() + QPointF(3, 5)           # onde começa o texto da prévia
        sc.removeItem(ghost)
        label = "Mover tabela" if table else "Mover texto"
        rng = lift["range"]
        if not table and src is sc.story and self.block_at(scene_pos) is None:
            # soltou na folha (não em cima de um objeto): o trecho volta para o texto da nota, na
            # mesma camada dos objetos, e contorna o que houver ali
            frag = lift.get("frag") or rng.selection()
            start = self.history.begin_group()
            self._remove_lifted_range(rng)
            if self._insert_into_story(frag, text_at):
                self.history.end_group(start, label)
                self.content_changed()
                return
            self.history.end_group(start, label)        # fora da folha: vira caixa por cima
            start = self.history.index - 1
        else:
            start = self.history.begin_group()
            self._remove_lifted_range(rng)
        page = sc.page_at_y(drop.y() + 4)
        state = {"id": model.new_id(), "kind": "table" if table else "text", "pageID": sc.page_id_at(page),
                 "frame": {"x": round(drop.x(), 2), "y": round(drop.y() - page * sc.page_h, 2), "width": round(w, 2),
                           "height": round(h, 2)},
                 "z": sc.next_z(), "html": html, "text": plain, "wrap": False,
                 "fontSize": src.document().defaultFont().pointSizeF() or sc.default_size}
        if not table and src is sc.story:
            state["lifted"] = True          # solto de novo na folha, volta para o texto da nota
        if table:
            state.update({"rows": lift["rows"], "columns": lift["columns"], "header": True})
        self.stop_all_editing()
        with sc.change(label):
            item = sc.add_block(state)
        self.history.end_group(start, label)
        sc.clearSelection()
        item.setSelected(True)
        self.content_changed()

    @staticmethod
    def _remove_lifted_range(rng) -> None:
        rng.beginEditBlock()
        rng.removeSelectedText()
        # sem espaço duplo onde o trecho saiu
        d = rng.document()
        p = rng.position()
        if 0 < p < d.characterCount() - 1 and d.characterAt(p - 1) == " " and d.characterAt(p) in " .,;:!?":
            rng.deleteChar() if d.characterAt(p) == " " else rng.deletePreviousChar()
        rng.endEditBlock()

    def _insert_into_story(self, frag, scene_pt: QPointF) -> bool:
        """Põe o trecho no texto da nota no ponto ``scene_pt``, como se a pessoa tivesse clicado ali
        e colado: dentro do texto entra entre as palavras; abaixo dele ou numa linha vazia, começa
        exatamente no ponto (clicar e digitar), contornando os objetos. Fica selecionado."""
        import wrap
        sc = self.scene
        story = sc.story
        if not self.page_click(scene_pt):
            return False
        doc = story.document()
        box = {}

        def put(c):
            wrap.leave_frame(c)
            text = frag.toPlainText()
            before = doc.characterAt(c.position() - 1) if c.position() > 0 else "\u2029"
            after = doc.characterAt(c.position())
            if not c.atBlockStart() and not before.isspace() and text[:1] not in (" ", ""):
                c.insertText(" ")
            box["start"] = c.position()
            c.insertFragment(frag)
            box["end"] = c.position()
            if after.isalnum() and text[-1:] not in (" ", ""):
                c.insertText(" ")

        with self.keep_scroll():
            if story.pending is not None:
                story.apply_pending(put)
            else:
                c = story.textCursor()
                c.beginEditBlock()
                put(c)
                c.endEditBlock()
            c = story.textCursor()
            c.setPosition(box["start"])
            c.setPosition(box["end"], QTextCursor.MoveMode.KeepAnchor)
            story.setTextCursor(c)
        self.update_wrap(force=True)
        return True

    def return_lifted(self, item, mouse: QPointF) -> None:
        """Uma caixa que saiu do texto da nota (arrastando um trecho) foi solta de novo na folha,
        fora de qualquer objeto: o texto volta para o texto da nota. Em cima de um objeto, fica
        como caixa por cima dele."""
        import wrap
        from PySide6.QtGui import QTextDocumentFragment
        sc = self.scene
        for it in sc.items(mouse):
            owner = it.owner if isinstance(it, EditableText) else it
            if owner is item or owner is getattr(item, "text", None):
                continue
            if isinstance(owner, items_mod.BlockItem) and not isinstance(owner, items_mod.LineItem):
                return
        prev = self.history.index - 1 if self.history.undo_label() == "Mover" else self.history.index
        text_at = item.mapToScene(QPointF(item.padding + 3, item.padding + 5))
        frag = wrap.clean_fragment(QTextDocumentFragment(item.text.document()))
        bid = item.data_state["id"]
        self.history.break_group()
        with sc.change("Mover texto"):
            sc.remove_block(bid)
        if not self._insert_into_story(frag, text_at):
            self.undo()
            return
        self.history.end_group(max(0, prev), "Mover texto")
        self.content_changed()

    def update_wrap(self, force: bool = False) -> None:
        """O texto da nota contorna os objetos (ver wrap.py). Não mexe enquanto há algo para
        refazer (mexer apagaria o refazer)."""
        import wrap
        sc = self.scene
        if sc is None or (self.history.applying and not force):
            return
        doc = sc.story.document()
        if doc.isRedoAvailable():
            return
        rects = wrap.exclusions(sc)
        if not rects and not wrap.wrap_frames(doc):
            return
        want = wrap.plan(doc, rects, sc.page_h)
        if wrap.current(doc) == want:
            return
        story = sc.story
        keep = QTextCursor(story.textCursor())          # acompanha as mudanças do texto
        doc.contentsChanged.disconnect(self.wrap_timer.start)
        self.history.silent = True
        try:
            with self.keep_scroll():
                if doc.availableUndoSteps() == 0:
                    doc.setUndoRedoEnabled(False)
                    wrap.apply(doc, want)
                    doc.setUndoRedoEnabled(True)
                else:
                    before = doc.availableUndoSteps()
                    wrap.apply(doc, want)
                    if doc.availableUndoSteps() != before:
                        self.history.attach_wrap(story)
                # o Qt guarda as linhas já diagramadas dos parágrafos depois do contorno; sem isto,
                # o texto continuaria desviando de um objeto que saiu dali
                doc.markContentsDirty(0, doc.characterCount())
                # um quadro novo antes do parágrafo do cursor engole o cursor: ele volta para o texto
                wrap.leave_frame(keep)
                story.setTextCursor(keep)
        finally:
            self.history.silent = False
            doc.contentsChanged.connect(self.wrap_timer.start)

    def after_space(self, item) -> None:
        self.history.break_group()
        if textfmt.auto_list(item):
            self.history.break_group()
            self.content_changed()

    # ------------------------------------------------------------------ revisão gramatical
    def proofread(self) -> None:
        if self.scene is None:
            return
        import models
        if not models.ensure(self.window, models.ASSISTANT.key,
                             "A revisão do texto usa o assistente que roda no seu computador (nada sai dele)."):
            return
        targets = self.target_texts()
        item = targets[0] if targets else self.scene.story
        if getattr(self, "_proof", None) is not None:
            self._proof.close()
        import proofread
        self._proof = proofread.ProofPanel(self, item)
        g = self.geometry()
        top_right = self.mapToGlobal(g.topRight())
        self._proof.move(top_right.x() - 420, top_right.y() + 60)
        self._proof.show()
        self._proof.start()

    def ensure_rect_visible(self, item, cursor: QTextCursor) -> None:
        layout = item.document().documentLayout()
        r = layout.blockBoundingRect(cursor.block())
        self.view.ensureVisible(item.mapRectToScene(r), 30, 120)

    # ------------------------------------------------------------------ citação ABNT
    def cite_abnt(self, item) -> None:
        c = item.textCursor()
        if not c.hasSelection():
            QMessageBox.information(self, "Citação ABNT", "Selecione o trecho citado e escolha Citação ABNT de novo.")
            return
        refs = self.doc["canvas"].setdefault("abntRefs", [])
        quote = c.selectedText().replace("\u2029", " ").strip()
        dlg = abnt.make_dialog(self, quote, refs, self.window)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        self.apply_abnt(item, dlg.result_source(), dlg.kind.currentData(), dlg.page.text().strip())

    def apply_abnt(self, item, src: dict, kind: str, page: str) -> None:
        sc = self.scene
        refs = self.doc["canvas"].setdefault("abntRefs", [])
        if item is sc.story:
            m = sc._text_margins
            width = sc.page_w - m["left"] - m["right"]
        else:
            width = item.document().textWidth() if item.document().textWidth() > 0 else 240.0
        self.history.break_group()
        abnt.apply_citation(item, src, kind, page, width)
        if abnt.ref_key(src) not in {abnt.ref_key(r) for r in refs}:
            refs.append(src)
        self.rebuild_refs(join=item is sc.story)
        self.history.break_group()
        self.content_changed()

    def rebuild_refs(self, join: bool = False) -> None:
        sc = self.scene
        refs = self.doc["canvas"].get("abntRefs") or []
        doc = sc.story.document()
        texts = [abnt.body_text(doc)] + [it.text.document().toPlainText() for it in sc.items_by_id.values()
                                         if getattr(it, "text", None) is not None]
        live = [r for r in refs if abnt.present(r, texts)]
        abnt.rebuild_references(doc, live, join=join, known=refs)
        self.content_changed()

    def current_keep(self) -> bool:
        t = self.target_texts()
        return bool(t) and textfmt.keeps_with_next(t[0].textCursor().block())

    def current_spacing(self) -> tuple[float, float, float]:
        t = self.target_texts()
        if not t:
            return 1.0, 0.0, 0.0
        bf = t[0].textCursor().blockFormat()
        factor = bf.lineHeight() / 100 if bf.lineHeightType() == 1 and bf.lineHeight() > 0 else 1.0
        return factor, bf.topMargin(), bf.bottomMargin()

    def custom_spacing(self) -> None:
        dlg = dialogs.LineSpacingDialog(self, *self.current_spacing())
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.fmt("spacing3", dlg.values())

    def set_keep_with_next(self, on: bool) -> None:
        for t in self.target_texts():
            textfmt.set_keep_with_next(t, on)
        self.content_changed()
        self._update_keep_breaks()

    def insert_signature(self) -> None:
        targets = self.target_texts()
        item = targets[0] if targets else (self.scene.story if self.scene else None)
        if item is None:
            return
        dlg = dialogs.SignatureDialog(self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        self.materialize_pending(item)
        name, second, place = dlg.values()
        if item is self.scene.story and self.scene.focusItem() is not item:
            self.scene.setFocusItem(item)
            item.cursor_to_end()
        self.history.break_group()
        textfmt.insert_signature(item, name, second, place)
        self.history.break_group()
        self.content_changed()
        self._refocus(item)

    def _after_open(self, find, part):
        def run():
            if self.scene is None:
                return
            self.view.fit_width()
            self.view.verticalScrollBar().setValue(self.view.verticalScrollBar().minimum())
            if find:
                if self.find_text(find, part):
                    return
            if self.doc.get("kind") != "web":
                # cursor no fim do texto, pronto para escrever
                self.scene.setFocusItem(self.scene.story)
                self.view.setFocus()
                self.scene.story.cursor_to_end()
                self.ensure_cursor_visible(self.scene.story)
        return run

    def _update_bar_for_kind(self) -> None:
        web = self.doc and self.doc.get("kind") == "web"
        self.ai_button.setVisible(bool(self.window.assistant_available()))
        self.position_floating()

    def close_document(self) -> None:
        self.save_now()
        self.media.stop()
        if self.scene is not None:
            self.scene.editor = None
        self.view.setScene(None)
        self.scene = None
        self.doc = None
        self.history.clear()

    def content_changed(self) -> None:
        if self.scene is None:
            return
        self.wrap_timer.start()
        self.dirty = True
        self.save_timer.start()
        self.thumb_timer.start()

    def save_now(self) -> None:
        if self.scene is None or not self.dirty:
            return
        doc = self.scene.serialize()
        doc["title"] = doc.get("title") or model.words(doc).g(tr("Documento sem título"), tr("Nota sem título"))
        saved = self.store.save(doc)
        doc["revision"] = saved["revision"]
        doc["updatedAt"] = saved["updatedAt"]
        self.dirty = False
        self.saved.emit(doc["id"])

    def _update_thumbs(self) -> None:
        if self.scene is None:
            return
        self.save_now()
        img = self.scene.render_page(0, 300)
        self.window.thumbs.put_live(self.doc["id"], self.doc.get("revision", 0), img)
        if self.pages_panel.isVisible():
            self.pages_panel.set_pages([self.scene.render_page(i, 104) for i in range(self.scene.page_count())])
        self.window.thumbnail_updated(self.doc["id"])

    def _toggle_pages(self, on: bool) -> None:
        self.pages_panel.setVisible(on)
        if on and self.scene is not None:
            self.pages_panel.set_pages([self.scene.render_page(i, 104) for i in range(self.scene.page_count())])
            self.pages_panel.setCurrentRow(self.view.current_page())

    def _visible_page(self, idx: int) -> None:
        if self.pages_panel.isVisible() and idx < self.pages_panel.count():
            self.pages_panel.blockSignals(True)
            self.pages_panel.setCurrentRow(idx)
            self.pages_panel.blockSignals(False)

    def scroll_to_page(self, idx: int) -> None:
        if self.scene is None:
            return
        r = self.scene.page_rect(idx)
        self.view.centerOn(r.center().x(), r.top() + self.view.viewport().height() / 2 / self.view.transform().m11() - 10)

    def _title_edited(self) -> None:
        if self.scene is None:
            return
        title = self.bar.title.text().strip() or self.doc.get("title")
        if title != self.doc.get("title"):
            with self.scene.change("Renomear"):
                self.doc["title"] = title
            self.save_now()

    def title_changed_externally(self) -> None:
        self.bar.title.setText(self.doc.get("title") or "")
        self.bar.title.setCursorPosition(0)

    # ================================================================== interface
    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.position_floating()

    def view_resized(self) -> None:
        self.position_floating()
        self.recenter_bar()

    def bar_center(self):
        """x do meio da página, nas coordenadas da barra de cima (a barra centraliza as funções ali).
        Com a página maior que a janela (zoom), o meio do que se vê."""
        from PySide6.QtCore import QPoint
        sc, vp = self.scene, self.view.viewport()
        if vp.width() <= 0:
            return None
        if sc is not None:
            x = self.view.mapFromScene(QPointF(sc.page_w / 2, 0)).x()
            x = min(max(x, 0), vp.width())
        else:
            x = vp.width() // 2
        return self.bar.mapFromGlobal(vp.mapToGlobal(QPoint(int(x), 0))).x()

    def recenter_bar(self) -> None:
        flow = getattr(self.bar, "flow", None)
        if flow is not None:
            flow.invalidate()
            self.bar.updateGeometry()

    def position_floating(self) -> None:
        vp = self.view.viewport()
        x = vp.width() - 52 - 22
        y = vp.height() - 52 - 22
        self.pen_button.move(x, y)
        self.ai_button.move(x, y - 52 - 14)
        self.pen_button.raise_()
        self.ai_button.raise_()

    def toast(self, text: str, ms: int = 3200) -> None:
        self.toast_label.setText(text)
        self.toast_label.adjustSize()
        vp = self.view.viewport()
        self.toast_label.move((vp.width() - self.toast_label.width()) // 2, vp.height() - self.toast_label.height() - 28)
        self.toast_label.show()
        self.toast_label.raise_()
        QTimer.singleShot(ms, self.toast_label.hide)

    def _history_changed(self) -> None:
        self.bar.undo.setEnabled(self.history.can_undo())
        self.bar.redo.setEnabled(self.history.can_redo())
        self.bar.undo.setToolTip(trf("Desfazer {} (Ctrl+Z)", _undo_word(self.history.undo_label()))
                                 if self.history.can_undo() else "Desfazer (Ctrl+Z)")
        self.bar.redo.setToolTip(trf("Refazer {} (Ctrl+Y)", _undo_word(self.history.redo_label()))
                                 if self.history.can_redo() else "Refazer (Ctrl+Y)")

    def _shortcuts(self) -> None:
        def sc(keys, fn):
            s = QShortcut(QKeySequence(keys), self)
            s.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            s.activated.connect(fn)
            return s
        sc("Ctrl+B", lambda: self.fmt("bold"))
        sc("Ctrl+I", lambda: self.fmt("italic"))
        sc("Ctrl+U", lambda: self.fmt("underline"))
        sc("Ctrl+K", self.insert_link)
        sc("Ctrl+G", self.group_selection)
        sc("Ctrl+Shift+G", self.ungroup_selection)
        sc("Ctrl+H", self.find_replace)
        sc("Ctrl+F", self.find_replace)
        sc("Ctrl+]", lambda: self.fmt("grow", 1))
        sc("Ctrl+[", lambda: self.fmt("grow", -1))
        sc("Ctrl+L", lambda: self.fmt("align", "left"))
        sc("Ctrl+E", lambda: self.fmt("align", "center"))
        sc("Ctrl+R", lambda: self.fmt("align", "right"))
        sc("Ctrl+J", lambda: self.fmt("align", "justify"))
        sc("Ctrl+Z", self.undo)
        sc("Ctrl+Y", self.redo)
        sc("Ctrl+Shift+Z", self.redo)
        sc("Ctrl+=", lambda: self.view.set_zoom(self.view.zoom() * 1.25))
        sc("Ctrl++", lambda: self.view.set_zoom(self.view.zoom() * 1.25))
        sc("Ctrl+-", lambda: self.view.set_zoom(self.view.zoom() * 0.8))
        sc("Ctrl+0", lambda: self.view.set_zoom(1.0))
        sc("Ctrl+P", self.print_note)
        sc("Ctrl+Shift+E", self.export_pdf)
        sc("Ctrl+S", self.save_docx)
        sc("Ctrl+D", self.duplicate_selection)
        sc("Ctrl+Alt+P", self.toggle_pen)

    # ================================================================== ferramentas
    def set_tool(self, tool: str) -> None:
        if self.scene is None:
            return
        if tool == self.tool and tool in ("connector",) or (tool.startswith("shape:") and tool == self.tool):
            tool = "select"
        self.tool = tool
        if tool in INK_TOOLS:
            self.last_ink = tool
            self.tools.show_ink(self.ink[tool]["color"], self.ink[tool]["width"])
        self.view.set_tool(tool)
        self.tools.show_tool(tool)
        self.pen_button.blockSignals(True)
        self.pen_button.setChecked(tool in INK_TOOLS or tool == "eraser")
        self.pen_button.restyle()
        self.pen_button.blockSignals(False)
        if tool != "select":
            self.stop_all_editing()

    def toggle_pen(self) -> None:
        self.set_tool("select" if self.tool in INK_TOOLS or self.tool == "eraser" else self.last_ink)

    def ink_style(self, tool: str) -> tuple[str, float]:
        s = self.ink.get(tool, self.ink["pen"])
        return s["color"], s["width"]

    def set_ink_color(self, color: str) -> None:
        tool = self.tool if self.tool in INK_TOOLS else self.last_ink
        self.ink[tool]["color"] = color
        self.tools.show_ink(color, self.ink[tool]["width"])
        if self.tool not in INK_TOOLS:
            self.set_tool(tool)

    def set_ink_width(self, width: float) -> None:
        tool = self.tool if self.tool in INK_TOOLS else self.last_ink
        self.ink[tool]["width"] = max(0.5, width)
        if self.tool == "eraser":
            self.eraser_radius = max(3.0, width * 2)

    def set_eraser_whole(self, on: bool) -> None:
        self.eraser_whole = on

    def _canvas_flag(self, key: str, value) -> None:
        if self.scene is None or self.doc["canvas"].get(key) == value:
            return
        with self.scene.change(model.words(self.doc).g("Ajustes do documento", "Ajustes da nota")):
            self.doc["canvas"][key] = value

    def set_recognize(self, on: bool) -> None:
        self._canvas_flag("recognizeDiagrams", on)

    def set_handwriting(self, on: bool) -> None:
        if on and not self.window.handwriting_available():
            self.tools.handwriting.blockSignals(True)
            self.tools.handwriting.setChecked(False)
            self.tools.handwriting.blockSignals(False)
            self.window.explain_handwriting()
            return
        self._canvas_flag("handwritingToText", on)

    def set_handwriting_font(self, family: str) -> None:
        self._canvas_flag("handwritingFont", family)

    def set_solve_equations(self, on: bool) -> None:
        self._canvas_flag("solveEquations", on)

    # ================================================================== tinta
    def finish_stroke(self, page: int, tool: str, scene_points: list) -> None:
        """Traço novo vira tinta na hora. Formas grandes e soltas viram forma perfeita logo; o
        resto espera uma pausa na escrita (assim o "=" e o "−" de uma conta não viram linhas)."""
        sc = self.scene
        top = page * sc.page_h
        pts = ink.simplify([(x, y - top, p) for x, y, p in scene_points])
        color, width = self.ink_style(tool)
        page_id = sc.page_id_at(page)
        canvas = self.doc["canvas"]
        state = ink.new_stroke_state(page_id, tool, color, width, pts)
        with sc.change("Desenho"):
            item = sc.add_stroke(state)
        if self.view.tool == "lasso":
            item.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, True)
        if tool != "pen":
            return
        now = time.monotonic()
        box = ink_box(state["points"])
        if canvas.get("recognizeDiagrams") and len(pts) >= 6 and max(box[2] - box[0], box[3] - box[1]) >= 60 \
                and not self._near_recent(page_id, box, now):
            found = shapes.recognize([(p[0], p[1]) for p in pts])
            if found is not None:
                self._replace_with_shape(state["id"], found, page, color, width)
                return
        self._ink_times[state["id"]] = now
        self._ink_pending.append(state["id"])
        self.ink_timer.start()

    def _near_recent(self, page_id: str, box, now: float) -> bool:
        for sid, t in self._ink_times.items():
            st = self.scene.strokes_by_id.get(sid)
            if st is None or now - t > 2.5 or st.data_state.get("pageID") != page_id:
                continue
            b = ink_box(st.data_state["points"])
            if not (b[2] + 40 < box[0] or box[2] + 40 < b[0] or b[3] + 40 < box[1] or box[3] + 40 < b[1]):
                return True
        return False

    def _replace_with_shape(self, stroke_id: str, found, page: int, color: str, width: float) -> None:
        sc = self.scene
        with sc.change("Forma"):
            sc.remove_stroke(stroke_id)
            self._insert_recognized(found, page, color, width, wrap=False)

    def _insert_recognized(self, found: shapes.Recognized, page: int, color: str, width: float, wrap: bool = True) -> None:
        sc = self.scene
        page_id = sc.page_id_at(page)
        x, y, w, h = found.frame
        if found.kind in ("line", "arrow"):
            (x1, y1), (x2, y2) = found.points
            # linha ligando duas formas vira conexão (acompanha as formas)
            a = self.block_at(QPointF(x1, y1 + page * sc.page_h), shapes_only=True)
            b = self.block_at(QPointF(x2, y2 + page * sc.page_h), shapes_only=True)
            if a is not None and b is not None and a is not b:
                self.connect_blocks(a, b, color=color, width=max(1.5, width), arrow=found.kind == "arrow",
                                    from_ink=True, wrap=wrap)
                return
            x0, y0 = min(x1, x2), min(y1, y2)
            state = {"id": model.new_id(), "kind": "line", "shape": found.kind, "pageID": page_id,
                     "frame": {"x": x0, "y": y0, "width": max(1, abs(x2 - x1)), "height": max(1, abs(y2 - y1))},
                     "points": [[x1 - x0, y1 - y0], [x2 - x0, y2 - y0]], "stroke": color,
                     "lineWidth": max(1.5, width), "z": sc.next_z(), "fromInk": True}
        else:
            state = {"id": model.new_id(), "kind": "shape", "shape": found.kind, "pageID": page_id,
                     "frame": {"x": x, "y": y, "width": max(20, w), "height": max(20, h)}, "rotation": found.rotation,
                     "stroke": color, "fill": None, "lineWidth": max(1.5, width), "z": sc.next_z(), "text": "", "html": "",
                     "fromInk": True}
            if found.vertices:
                state["vertices"] = found.vertices
        if wrap:
            with sc.change("Forma"):
                sc.add_block(state)
        else:
            sc.add_block(state)

    def erase_at(self, pos: QPointF) -> None:
        """Borracha: apaga a tinta só onde passa (ou o traço inteiro, se escolhido), as formas,
        linhas e conexões que vieram de desenho reconhecido, e as respostas das contas."""
        sc = self.scene
        r = self.eraser_radius / max(0.3, self.view.transform().m11())
        box = QRectF(pos.x() - r, pos.y() - r, 2 * r, 2 * r)
        renamed: dict[str, list[str]] = {}
        for sid, st in list(sc.strokes_by_id.items()):
            if not st.sceneBoundingRect().intersects(box):
                continue
            state = st.state()
            top = sc.page_index_of(state.get("pageID")) * sc.page_h
            result = ink.erase(state, pos.x(), pos.y() - top, r, self.eraser_whole)
            if result is None:
                continue
            sc.remove_stroke(sid)
            renamed[sid] = [piece["id"] for piece in result]
            for piece in result:
                sc.add_stroke(piece)
        circle = QPainterPath()
        circle.addEllipse(pos, r, r)
        for bid, it in list(sc.items_by_id.items()):
            st = it.data_state
            if not it.sceneBoundingRect().intersects(box):
                continue
            if st.get("equationOf") and not getattr(it, "editing", False):
                sc.remove_block(bid)
                continue
            if isinstance(it, items_mod.CellsItem) and not it.editing:
                # conta digitada nos quadrados: some o caractere do quadrado tocado
                col = it.column_at(pos)
                text = st.get("text") or ""
                if col < len(text):
                    new = (text[:col] + " " + text[col + 1:]).rstrip()
                    if new.strip():
                        it.set_text(new)
                    else:
                        sc.remove_block(bid)
                continue
            if not st.get("fromInk"):
                continue
            if isinstance(it, items_mod.LineItem):
                path = QPainterPath(it.p1)
                path.lineTo(it.p2)
            elif isinstance(it, items_mod.ShapeItem):
                path = it.outline()
            else:
                continue
            stroker = QPainterPathStroker()
            stroker.setWidth(float(st.get("lineWidth") or 2) + 2)
            if not it.mapToScene(stroker.createStroke(path)).intersects(circle):
                continue
            if self.eraser_whole:
                sc.remove_block(bid)
            elif isinstance(it, items_mod.LineItem):
                self._cut_line(it, pos, r)
            elif (st.get("text") or "").strip() or st.get("fill"):
                sc.remove_block(bid)             # forma com texto ou cor: sai inteira
            else:
                self._shape_to_ink(it, pos, r)
        for rid, conn in list(sc.connectors.items()):
            if conn.data_state.get("fromInk") and conn.sceneBoundingRect().intersects(box) and conn.shape().intersects(circle):
                sc.remove_connector(rid)
        # respostas acompanham os traços da conta; conta toda apagada leva a resposta junto
        for bid, it in list(sc.items_by_id.items()):
            eq = it.data_state.get("equationOf")
            if not eq:
                continue
            if renamed and set(eq) & set(renamed):
                it.data_state["equationOf"] = sorted({n for i in eq for n in renamed.get(i, [i])})
                eq = it.data_state["equationOf"]
            if not any(i in sc.strokes_by_id for i in eq):
                sc.remove_block(bid)

    def _cut_line(self, it, pos: QPointF, r: float) -> None:
        sc = self.scene
        st = it.state()
        top = sc.page_index_of(st.get("pageID")) * sc.page_h
        a, b = it.mapToScene(it.p1), it.mapToScene(it.p2)
        pieces = ink.cut_polyline([[a.x(), a.y() - top], [b.x(), b.y() - top]], pos.x(), pos.y() - top,
                                  r + float(st.get("lineWidth") or 2) / 2)
        sc.remove_block(st["id"])
        for piece in pieces:
            (x1, y1), (x2, y2) = piece[0][:2], piece[-1][:2]
            x0, y0 = min(x1, x2), min(y1, y2)
            new = copy.deepcopy(st)
            new["id"] = model.new_id()
            new["frame"] = {"x": x0, "y": y0, "width": max(1, abs(x2 - x1)), "height": max(1, abs(y2 - y1))}
            new["points"] = [[x1 - x0, y1 - y0], [x2 - x0, y2 - y0]]
            if new.get("shape") == "arrow" and math.hypot(x2 - (b.x()), y2 + top - b.y()) > 0.5:
                new["shape"] = "line"            # só o pedaço com a ponta continua seta
            sc.add_block(new)

    def _shape_to_ink(self, it, pos: QPointF, r: float) -> None:
        """Forma desenhada (sem texto) apagada em parte: o contorno volta a ser tinta e perde só
        o trecho onde a borracha passou."""
        sc = self.scene
        st = it.state()
        top = sc.page_index_of(st.get("pageID")) * sc.page_h
        poly = it.mapToScene(it.outline()).toSubpathPolygons()
        sc.remove_block(st["id"])
        width = float(st.get("lineWidth") or 2)
        for pg in poly:
            pts = [[p.x(), p.y() - top, 0.5] for p in pg]
            if len(pts) < 2:
                continue
            base = ink.new_stroke_state(st.get("pageID"), "pen", st.get("stroke") or "#1F2933", width, pts)
            for piece in ink.erase(base, pos.x(), pos.y() - top, r, False) or [base]:
                sc.add_stroke(piece)

    # ------------------------------------------------------------------ escrita e contas
    def _ink_pause(self) -> None:
        """Pausa na escrita: separa o que foi escrito em grupos (por linha) e, em cada um,
        reconhece forma (traço solto), resolve conta ou troca a escrita por texto."""
        pending, self._ink_pending = self._ink_pending, []
        sc = self.scene
        if sc is None:
            return
        cutoff = time.monotonic() - 600
        self._ink_times = {k: v for k, v in self._ink_times.items() if v > cutoff and k in sc.strokes_by_id}
        pending = [sid for sid in pending if sid in sc.strokes_by_id]
        if not pending:
            return
        canvas = self.doc["canvas"]
        for grown, mine in ink_groups(sc, pending):
            if len(grown) == 1 and canvas.get("recognizeDiagrams"):
                st = sc.strokes_by_id[grown[0]].state()
                if len(st["points"]) >= 6:
                    found = shapes.recognize([(p[0], p[1]) for p in st["points"]])
                    b = ink_box(st["points"])
                    side = max(b[2] - b[0], b[3] - b[1])
                    # traço pequeno e reto é escrita (o "1", o "−"), não linha
                    if found is not None and side >= (60 if found.kind in ("line", "arrow") else 24):
                        self._replace_with_shape(st["id"], found, sc.page_index_of(st.get("pageID")),
                                                 st.get("color") or "#1F2933", float(st.get("width") or 2))
                        continue
            if canvas.get("solveEquations") or canvas.get("handwritingToText"):
                self.window.recognize_handwriting(self, grown, mine)

    # ================================================================== objetos: criar
    def _occupied(self, page: int) -> list[tuple]:
        sc = self.scene
        top = page * sc.page_h
        rects = []
        for it in sc.items_by_id.values():
            r = it.sceneBoundingRect() if abs(it.rotation()) > 0.1 else QRectF(it.pos(), QSizeF(it.w, it.h))
            if sc.page_at_y(r.center().y()) == page:
                rects.append((r.x(), r.y() - top, r.width(), r.height()))
        # o texto já escrito também ocupa lugar (texto vazio não)
        doc = sc.story.document()
        lay = doc.documentLayout()
        block = doc.begin()
        m = sc._text_margins
        while block.isValid():
            if block.text().strip():
                layout = block.layout()
                br = lay.blockBoundingRect(block)
                for i in range(layout.lineCount()):
                    line = layout.lineAt(i)
                    y = br.y() + line.y()
                    if int(y // sc.page_h) == page:
                        rects.append((m["left"], y - top, sc.page_w - m["left"] - m["right"], line.height()))
            block = block.next()
        for st in sc.strokes_by_id.values():
            r = st.sceneBoundingRect()
            if sc.page_at_y(r.center().y()) == page:
                rects.append((r.x(), r.y() - top, r.width(), r.height()))
        return rects

    def _place(self, w: float, h: float, at: QPointF | None = None, page: int | None = None) -> tuple[str, float, float, int]:
        sc = self.scene
        if at is not None:
            page = sc.page_at_y(at.y())
            return sc.page_id_at(page), at.x() - w / 2, at.y() - page * sc.page_h - h / 2, page
        page = self.view.current_page() if page is None else page
        x, y = model.first_free_spot({**self.doc, "blocks": []}, sc.page_id_at(page), w, h, self._occupied(page))
        return sc.page_id_at(page), x, y, page

    def _add(self, kind: str, w: float, h: float, label: str, at=None, page=None, select=True, **fields):
        sc = self.scene
        page_id, x, y, _ = self._place(w, h, at, page)
        state = {"id": model.new_id(), "kind": kind, "pageID": page_id,
                 "frame": {"x": round(x, 2), "y": round(y, 2), "width": w, "height": h}, "z": sc.next_z(), **fields}
        self.stop_all_editing()
        with sc.change(label):
            item = sc.add_block(state)
        if select:
            sc.clearSelection()
            item.setSelected(True)
            self.view.ensureVisible(item, 40, 60)
        return item

    def text_width(self) -> float:
        m = self.scene._text_margins
        return self.scene.page_w - m["left"] - m["right"]

    def insert_text_box(self, at=None) -> None:
        item = self._add("text", 240, 40, "Caixa de texto", at=at, text="", html="", fontSize=self.scene.default_size)
        item.start_editing()

    def insert_sticky(self, color: str, at=None) -> None:
        item = self._add("sticky", model.STICKY_SIDE, model.STICKY_SIDE, "Post-it", at=at, fill=color, text="", html="",
                         foreground="#2B2B2B")
        item.start_editing()

    def insert_calendar(self, at=None) -> None:
        w, h = model.CALENDAR_SIZE
        self._add("calendar", w, h, "Calendário", at=at, date=date.today().isoformat())

    def insert_table(self) -> None:
        dlg = dialogs.TableDialog(self)
        if self.active_text is None or self.active_text is not self.scene.story:
            dlg.where.setCurrentIndex(1)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        rows, cols = dlg.rows.value(), dlg.cols.value()
        if dlg.where.currentData() == "story":
            story = self.scene.story
            self.scene.setFocusItem(story)
            self.materialize_pending(story)
            textfmt.insert_table(story, rows, cols)
            self.content_changed()
            return
        w = min(self.text_width(), 120 * cols)
        self._add("table", w, rows * 30 + 4, "Tabela", rows=rows, columns=cols, header=True, text="", html="",
                  fontSize=max(10.0, self.scene.default_size - 1))

    def finish_shape_drag(self, kind: str, a: QPointF, b: QPointF) -> None:
        sc = self.scene
        r = QRectF(a, b).normalized()
        if kind in ("line", "arrow", "dashed"):
            if (b - a).manhattanLength() < 8:
                b = a + QPointF(140, 0)
            page = sc.page_at_y(a.y())
            top = page * sc.page_h
            x0, y0 = min(a.x(), b.x()), min(a.y(), b.y())
            state = {"id": model.new_id(), "kind": "line", "shape": "line" if kind == "dashed" else kind,
                     "pageID": sc.page_id_at(page),
                     "frame": {"x": x0, "y": y0 - top, "width": max(1, abs(b.x() - a.x())), "height": max(1, abs(b.y() - a.y()))},
                     "points": [[a.x() - x0, a.y() - y0], [b.x() - x0, b.y() - y0]], "stroke": "#1F2933", "lineWidth": 2,
                     "z": sc.next_z()}
            if kind == "dashed":
                state["lineDash"] = "dashed"
            with sc.change(model.SHAPE_TITLES[kind]):
                item = sc.add_block(state)
        else:
            if r.width() < 8 or r.height() < 8:
                r = QRectF(a.x() - 70, a.y() - 45, 140, 90)
            page = sc.page_at_y(r.center().y())
            top = page * sc.page_h
            state = {"id": model.new_id(), "kind": "shape", "shape": kind, "pageID": sc.page_id_at(page),
                     "frame": {"x": r.x(), "y": r.y() - top, "width": r.width(), "height": r.height()},
                     "stroke": "#1F2933", "fill": None, "lineWidth": 2, "z": sc.next_z(), "text": "", "html": ""}
            with sc.change(model.SHAPE_TITLES[kind]):
                item = sc.add_block(state)
        self.set_tool("select")
        sc.clearSelection()
        item.setSelected(True)

    def connect_blocks(self, a, b, color="#334155", width=2.0, arrow=True, from_ink=False, wrap=True) -> None:
        state = {"id": model.new_id(), "sourceID": a.block_id, "targetID": b.block_id, "kind": "connector",
                 "style": {"color": color, "width": width, "arrowAtEnd": arrow, "routing": "straight"}}
        if from_ink:
            state["fromInk"] = True
        if wrap:
            with self.scene.change("Conexão"):
                self.scene.add_connector(state)
        else:
            self.scene.add_connector(state)
        if self.tool == "connector":
            self.set_tool("select")

    def block_at(self, pos: QPointF, shapes_only: bool = False):
        for it in self.scene.items(pos):
            if isinstance(it, items_mod.BlockItem) and not isinstance(it, items_mod.LineItem):
                if shapes_only and not isinstance(it, (items_mod.ShapeItem, items_mod.StickyItem, items_mod.NoteRefItem,
                                                       items_mod.TextBoxItem, items_mod.ImageItem)):
                    continue
                return it
            if isinstance(it, EditableText) and it.owner is not None:
                return it.owner
        return None

    # ------------------------------------------------------------------ mídias
    def _import_original(self, path: Path, ext: str | None = None) -> str:
        """Copia o arquivo recebido para a biblioteca, guardando a marca "baixado da internet" (G12)."""
        import winzone
        digest = self.store.import_asset(path, ext)
        zone = winzone.read_zone(path)
        if zone:
            self.store.set_zone(digest, zone)
            if not self.store.sealed:
                # a cópia aberta da biblioteca também leva a marca: "Abrir no leitor de PDF do Windows" abre no
                # modo protegido (com o cofre, o PDF aberto fora é uma cópia temporária, que recebe a marca lá)
                winzone.write_zone(self.store.asset_path(digest), zone)
        return digest

    def _unsafe_toast(self, name: str, state: str | None, failed: str | None = None) -> None:
        """Aviso de arquivo recusado pelo leitor isolado. `failed` é a frase inteira para a falha de leitura
        (0.7.0: frase pronta, sem montar com pedaços, para poder ser traduzida)."""
        import sandbox
        if state == "unsafe":
            self.toast(trf("{}: {} O arquivo foi bloqueado.", raw(name), tr(sandbox.UNSAFE_MESSAGE)), 5000)
        elif state == "retry":
            self.toast(f"{raw(name)}: {tr(sandbox.UNAVAILABLE_MESSAGE)}", 5000)
        else:
            self.toast(failed or trf("Não foi possível ler {}.", raw(name)), 4500)

    def _import_image(self, path: Path) -> str | None:
        """
        Imagem recebida: o original vai para a biblioteca e o leitor isolado faz a cópia que a nota mostra
        (0.3.0). Se o leitor cair, o arquivo fica bloqueado e não entra na nota.
        """
        if assets_mod.too_big(path, "image"):
            self.toast(model.words(self.doc).g(trf("{}: arquivo grande demais para entrar num documento.", raw(path.name)),
                                               trf("{}: arquivo grande demais para entrar numa nota.", raw(path.name))), 4500)
            return None
        digest = self._import_original(path)
        state = self.assets.cleaner.state(digest)
        if state == "pending":
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                res = self.assets.cleaner.clean_now(digest)
            finally:
                QApplication.restoreOverrideCursor()
            state = "ok" if res.status in ("ok", "self") else res.status
        if state != "ok":
            self._unsafe_toast(path.name, state, trf("Não foi possível ler a imagem {}.", raw(path.name)))
            return None
        return self.store.adopt_clean(digest) or digest      # 0.6.4: fica só a cópia segura

    def choose_images(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Inserir imagens", self._last_dir(), IMAGE_FILTER)
        if paths:
            self._remember_dir(paths[0])
            self.insert_files(paths)

    def choose_pdf(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Inserir PDF", self._last_dir(), "PDF (*.pdf)")
        if path:
            self._remember_dir(path)
            self.insert_pdf(Path(path))

    def choose_pdf_annotate(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "PDF para anotar", self._last_dir(), "PDF (*.pdf)")
        if path:
            self._remember_dir(path)
            self.annotate_pdf(self._import_original(Path(path)), Path(path).stem)

    def choose_video(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Inserir vídeo", self._last_dir(), VIDEO_FILTER)
        if path:
            self._remember_dir(path)
            self.insert_video(Path(path))

    def choose_audio(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Inserir áudio", self._last_dir(), AUDIO_FILTER)
        if path:
            self._remember_dir(path)
            self.insert_audio(Path(path))

    def _last_dir(self) -> str:
        return self.settings.value("lastDir", str(Path.home()))

    def _remember_dir(self, path: str) -> None:
        self.settings.setValue("lastDir", str(Path(path).parent))

    def insert_files(self, paths: list[str], at: QPointF | None = None) -> None:
        for i, p in enumerate(paths):
            path = Path(p)
            ext = path.suffix.lower()
            pos = at + QPointF(i * 24, i * 24) if at is not None else None
            kind = ("image" if ext in assets_mod.IMAGE_EXT else "pdf" if ext == ".pdf" else
                    "video" if ext in assets_mod.VIDEO_EXT else "audio" if ext in assets_mod.AUDIO_EXT else
                    "text" if ext in (".txt", ".md", ".csv") else None)
            if kind and assets_mod.too_big(path, kind):
                self.toast(model.words(self.doc).g(trf("{}: arquivo grande demais para entrar num documento.", raw(path.name)),
                                               trf("{}: arquivo grande demais para entrar numa nota.", raw(path.name))), 4500)
                continue
            if ext in assets_mod.IMAGE_EXT:
                self.insert_image(path, at=pos)
            elif ext == ".pdf":
                self.insert_pdf(path, at=pos)
            elif ext in assets_mod.VIDEO_EXT:
                self.insert_video(path, at=pos)
            elif ext in assets_mod.AUDIO_EXT:
                self.insert_audio(path, at=pos)
            elif ext == ".docx":
                self.window.open_docx(str(path))
            elif ext in (".txt", ".md", ".csv"):
                try:
                    text = path.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                c = self.scene.story.textCursor()
                c.insertText(text)

    def _fit(self, w: float, h: float, max_w: float | None = None, max_h: float = 420) -> tuple[float, float]:
        max_w = max_w or min(self.text_width(), 380)
        scale = min(1.0, max_w / max(1, w), max_h / max(1, h))
        return max(24, w * scale), max(24, h * scale)

    def insert_image(self, path: Path, at=None, sticker: bool = False) -> None:
        digest = self._import_image(path)
        if not digest:
            return
        iw, ih = self.assets.image_size(digest)
        if sticker:
            w, h = self._fit(iw, ih, 140, 140)
            self._add("sticker", w, h, "Sticker", at=at, asset=digest)
            return
        w, h = self._fit(iw / 1.33, ih / 1.33)
        self._add("image", w, h, "Imagem", at=at, asset=digest, caption=path.stem)

    def insert_qimage(self, image: QImage, at=None) -> None:
        if image is None or image.isNull():
            return
        if image.width() * image.height() > assets_mod.MAX_IMAGE_PIXELS:
            self.toast(model.words(self.doc).g(
                "Esta imagem é grande demais (mais de 100 milhões de pixels) para entrar num documento.",
                "Esta imagem é grande demais (mais de 100 milhões de pixels) para entrar numa nota."), 4500)
            return
        from PySide6.QtCore import QBuffer, QByteArray, QIODevice
        ba = QByteArray()
        buf = QBuffer(ba)
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        image.save(buf, "PNG")
        digest = self.store.import_own_bytes(bytes(ba.data()), ".png")      # gravado aqui: já é seguro
        w, h = self._fit(image.width() / 1.33, image.height() / 1.33)
        self._add("image", w, h, "Imagem", at=at, asset=digest, caption="Imagem colada")

    IMAGE_MIMES = (("image/png", ".png"), ("image/jpeg", ".jpg"), ("image/gif", ".gif"), ("image/webp", ".webp"),
                   ("image/bmp", ".bmp"), ("image/tiff", ".tif"), ("image/heic", ".heic"), ("image/avif", ".avif"))

    def insert_mime_image(self, md, at=None) -> None:
        """
        Imagem colada ou arrastada de outro programa (0.3.0): quando ela vem como arquivo (PNG, JPEG...), os
        bytes vão para o leitor isolado, como uma imagem inserida. Só o bitmap cru do Windows (sem formato de
        arquivo) é lido aqui pelo Qt.
        """
        for mime, ext in self.IMAGE_MIMES:
            if md.hasFormat(mime):
                data = bytes(md.data(mime))
                if not data:
                    continue
                if len(data) > assets_mod.MAX_FILE_BYTES["image"]:
                    self.toast(model.words(self.doc).g("Esta imagem é grande demais para entrar num documento.",
                                                       "Esta imagem é grande demais para entrar numa nota."), 4500)
                    return
                digest = self.store.import_bytes(data, ext)
                state = self.assets.cleaner.state(digest)
                if state == "pending":
                    QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
                    try:
                        res = self.assets.cleaner.clean_now(digest)
                    finally:
                        QApplication.restoreOverrideCursor()
                    state = "ok" if res.status in ("ok", "self") else res.status
                if state != "ok":
                    self._unsafe_toast(tr("A imagem colada"), state, tr("Não foi possível ler a imagem colada."))
                    return
                digest = self.store.adopt_clean(digest) or digest
                iw, ih = self.assets.image_size(digest)
                w, h = self._fit(iw / 1.33, ih / 1.33)
                self._add("image", w, h, "Imagem", at=at, asset=digest, caption="Imagem colada")
                return
        self.insert_qimage(md.imageData(), at=at)

    def insert_pdf(self, path: Path, at=None) -> None:
        self._insert_pdf_digest(self._import_original(path), path.name, path.stem, at)

    def insert_pdf_bytes(self, data: bytes, caption: str, zone: str | None = None, at=None) -> bool:
        """PDF que chegou na memória (0.5.0: envio cifrado do Prumo): entra na biblioteca sem passar pelo disco
        às claras (com o cofre, a mídia é gravada cifrada)."""
        digest = self.store.import_bytes(data, ".pdf")
        if zone:
            self.store.set_zone(digest, zone)
        return self._insert_pdf_digest(digest, f"{caption}.pdf", caption, at)

    def _insert_pdf_digest(self, digest: str, name: str, caption: str, at=None) -> bool:
        if not self.assets.pdf_page_count(digest):        # aberto no leitor isolado
            self._unsafe_toast(name, self.assets.state(digest), trf("Não foi possível ler o PDF {}.", raw(name)))
            return False
        pw, ph = self.assets.pdf_page_size(digest, 0)
        w = 190.0
        self._add("pdf", w, w * ph / pw, "PDF", at=at, asset=digest, caption=caption, page=0)
        return True

    def annotate_pdf(self, digest: str, name: str) -> None:
        """Cada página do PDF vira uma página da nota, com o PDF por baixo, para escrever,
        desenhar e digitar por cima (até 100 por vez; um só desfazer)."""
        sc = self.scene
        n = self.assets.pdf_page_count(digest)
        if not n:
            self.toast("Não foi possível abrir este PDF.")
            return
        n = min(n, 100)
        with sc.change("PDF para anotar"):
            pages = sc.doc["pages"]
            start = len(pages)
            first_blank = (len(pages) == 1 and not sc.story.document().toPlainText().strip()
                           and not sc.items_by_id and not sc.strokes_by_id and not pages[0].get("background"))
            for i in range(n):
                bg = {"asset": digest, "page": i, "name": name}
                if i == 0 and first_blank:
                    pages[0]["background"] = bg
                    pages[0].pop("auto", None)
                    start = 0
                    continue
                page = model.new_page()
                page["background"] = bg
                pages.append(page)
            sc.update_pages()
        self.scroll_to_page(start)
        if n < self.assets.pdf_page_count(digest):
            self.toast(trf("Entraram as primeiras {} páginas.", n))

    def insert_video(self, path: Path, at=None) -> None:
        digest = self._import_original(path)
        digest = self._adopt_later(digest)
        item = self._add("video", 320, 180, "Vídeo", at=at, asset=digest, caption=path.stem)
        self._media_metadata(item, digest)
        quality = self.settings.value(VIDEO_IMPORT_KEY, "original")
        if quality in VIDEO_QUALITIES:                 # Ajustes › Vídeos ao inserir (0.6.4)
            self.reduce_video(item, quality, automatic=True)

    def video_menu(self, item, m: QMenu) -> None:
        sub = m.addMenu("Reduzir vídeo")
        for key, (title, _side, _crf) in VIDEO_QUALITIES.items():
            sub.addAction(title).triggered.connect(lambda _=False, k=key: self.reduce_video(item, k))

    def reduce_video(self, item, quality: str, automatic: bool = False) -> None:
        """0.6.4, como no iPhone: uma cópia menor do vídeo (H.264 até 1080p ou 720p) passa a ser o vídeo do documento.
        O original deixa de ser usado (some na limpeza de mídias sem uso; desfazer o traz de volta enquanto o histórico
        o tiver). Se a cópia não economizar ao menos 10 %, nada muda."""
        import threading
        import reader
        from PySide6.QtWidgets import QProgressDialog
        digest = item.data_state.get("asset")
        if not digest or self.store.asset_path(digest) is None:
            return
        _title, side, crf = VIDEO_QUALITIES[quality]
        try:
            with self.store.open_asset(digest) as f:
                before = f.size
        except Exception:  # noqa: BLE001
            return
        box = QProgressDialog("Reduzindo o vídeo…", "", 0, 100, self)
        box.setCancelButton(None)
        box.setWindowTitle("Reduzir vídeo")
        box.setMinimumDuration(300)
        state = {"progress": 0.0, "result": None, "error": None}

        def work():
            try:
                def progress(done, total, _msg=None):
                    if total:
                        state["progress"] = done / total
                source = reader.Asset(lambda: self.store.open_asset(digest))
                state["result"] = reader.media_clean(source, "video", self.store, progress, ext=self.store.asset_ext(digest),
                                                     max_side=side, crf=crf)
            except Exception as exc:  # noqa: BLE001
                state["error"] = exc
        t = threading.Thread(target=work, daemon=True)
        t.start()
        while t.is_alive():
            box.setValue(int(state["progress"] * 100))
            QApplication.processEvents()
            t.join(0.05)
        box.close()
        if state["error"] is not None or state["result"] is None:
            if not automatic:
                QMessageBox.warning(self, "Reduzir vídeo", f"Não foi possível reduzir o vídeo ({state['error']}).")
            return
        new, _duration = state["result"]
        with self.store.open_asset(new) as f:
            after = f.size
        if after >= before * 0.9:
            if not automatic:
                self.toast("O vídeo já é pequeno: a cópia reduzida não economizaria espaço.")
            return
        self.store.set_clean(new, "self")
        self.set_block_field([item], "Reduzir vídeo", asset=new)
        self.toast(f"Vídeo reduzido de {before / 1e6:.1f} MB para {after / 1e6:.1f} MB.")

    def insert_audio(self, path: Path, at=None, caption: str | None = None, own: bool = False) -> None:
        """`own`: gravação feita pelo próprio Got It! (não precisa ser reconvertida)."""
        digest = self._import_original(path, path.suffix or ".m4a")
        if own:
            self.store.set_clean(digest, "self")
        else:
            digest = self._adopt_later(digest)
        item = self._add("audio", 300, model.AUDIO_HEIGHT, "Áudio", at=at, asset=digest, caption=caption or path.stem)
        self._media_metadata(item, digest)

    def _media_metadata(self, item, digest: str) -> None:
        """
        Duração e capa lidas no leitor isolado (0.3.0); a cópia reconvertida, que a nota toca, é feita em
        segundo plano logo depois.
        """
        def done(res, item=item):
            if res.status != "info":
                if res.status == "unsafe":
                    self._unsafe_toast(raw(item.data_state.get("caption")) or tr("Arquivo"), "unsafe")
                return
            fields = {}
            if res.extra.get("duration"):
                fields["duration"] = round(res.extra["duration"], 2)
            if res.extra.get("poster"):
                fields["poster"] = res.extra["poster"]
                pw, ph = res.extra["poster_size"]
                fields["frame_h"] = 320 * ph / max(1, pw)
            if fields:
                self._patch_block(item, fields)
        self.assets.cleaner.info(digest, done)
        self.assets.cleaner.request(digest, first=False)

    def _patch_block(self, item, fields: dict) -> None:
        """Metadados descobertos depois de inserir (capa, duração): valem também no desfazer."""
        if item.scene() is None:
            return
        frame_h = fields.pop("frame_h", None)
        item.data_state.update(fields)
        if frame_h:
            item.resize_to(item.w, frame_h)
        key = "b:" + item.block_id
        for entry in self.history.entries:
            diff = getattr(entry, "diff", None)
            if diff and key in diff:
                before, after = diff[key]
                if after is not None:
                    after.update(fields)
                    if frame_h:
                        after["frame"]["height"] = frame_h
                if before is not None:
                    before.update(fields)
        item.update()
        self.content_changed()

    def record_audio(self) -> None:
        dlg = RecorderDialog(self)
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.path and Path(dlg.path).exists():
            import i18n
            self.insert_audio(Path(dlg.path), caption=trf("Gravação {}", f"{i18n.fmt_date()} {i18n.fmt_time()}"), own=True)
            try:
                Path(dlg.path).unlink()
            except OSError:
                pass

    def choose_sticker(self) -> None:
        dlg = dialogs.StickerDialog(self)
        if dlg.exec() != QDialog.DialogCode.Accepted or not dlg.choice:
            return
        kind, value = dlg.choice
        if kind == "emoji":
            self._add("sticker", 96, 96, "Sticker", emoji=value)
        elif kind == "sticky":
            self.insert_sticky(model.STICKY_COLORS[0][1])
        elif kind == "calendar":
            self.insert_calendar()
        elif kind == "image":
            path, _ = QFileDialog.getOpenFileName(self, "Imagem do sticker", self._last_dir(), IMAGE_FILTER)
            if path:
                self.insert_image(Path(path), sticker=True)

    # ================================================================== objetos: editar
    def selected_blocks(self) -> list:
        if self.scene is None:
            return []
        return [it for it in self.scene.selectedItems() if isinstance(it, items_mod.BlockItem)]

    def selected_strokes(self) -> list:
        return [it for it in self.scene.selectedItems() if isinstance(it, ink.StrokeItem)] if self.scene else []

    def delete_selection(self) -> None:
        sc = self.scene
        blocks, strokes = self.selected_blocks(), self.selected_strokes()
        conns = [c for c in sc.selectedItems() if isinstance(c, items_mod.ConnectorItem)]
        if not (blocks or strokes or conns):
            return
        with sc.change("Apagar"):
            for it in blocks:
                sc.remove_block(it.block_id)
            for st in strokes:
                sc.remove_stroke(st.stroke_id)
            for c in conns:
                sc.remove_connector(c.rel_id)

    def block_removed(self, item) -> None:
        if self.media.item is item:
            self.media.stop()
        if self.active_text is getattr(item, "text", None):
            self.active_text = self.scene.story if self.scene else None

    def copy_selection(self, cut: bool = False) -> bool:
        blocks, strokes = self.selected_blocks(), self.selected_strokes()
        if not blocks and not strokes:
            return False
        payload = {"blocks": [b.state() for b in blocks], "strokes": [s.state() for s in strokes]}
        md = QMimeData()
        md.setData(OBJ_MIME, json.dumps(payload).encode())
        md.setText("\n".join(b.search_text() for b in blocks if b.search_text()))
        QGuiApplication.clipboard().setMimeData(md)
        if cut:
            self.delete_selection()
        return True

    def paste_objects(self) -> bool:
        md = QGuiApplication.clipboard().mimeData()
        if md.hasFormat(OBJ_MIME):
            payload = json.loads(bytes(md.data(OBJ_MIME)).decode())
            self._paste_payload(payload, offset=16)
            return True
        if md.hasImage():
            self.insert_mime_image(md)
            return True
        if md.hasUrls() and any(u.isLocalFile() for u in md.urls()):
            self.insert_files([u.toLocalFile() for u in md.urls() if u.isLocalFile()])
            return True
        return False

    def _paste_payload(self, payload: dict, offset: float) -> None:
        sc = self.scene
        page = self.view.current_page()
        page_id = sc.page_id_at(page)
        ids = {}
        sc.clearSelection()
        new_items = []
        with sc.change("Colar"):
            z = sc.next_z()
            for st in payload.get("blocks", []):
                st = copy.deepcopy(st)
                ids[st["id"]] = model.new_id()
                st["id"] = ids[st["id"]]
                st["frame"]["x"] += offset
                st["frame"]["y"] += offset
                st["z"] = z
                z += 1
                new_items.append(sc.add_block(st))
            for st in payload.get("strokes", []):
                st = copy.deepcopy(st)
                st["id"] = model.new_id()
                st["points"] = [[p[0] + offset, p[1] + offset, p[2]] for p in st["points"]]
                new_items.append(sc.add_stroke(st))
        for it in new_items:
            it.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, True)
            it.setSelected(True)

    def duplicate_selection(self) -> None:
        blocks, strokes = self.selected_blocks(), self.selected_strokes()
        if blocks or strokes:
            self._paste_payload({"blocks": [b.state() for b in blocks], "strokes": [s.state() for s in strokes]}, 18)

    def bring_to_front(self, front: bool = True) -> None:
        sc = self.scene
        blocks = self.selected_blocks()
        if not blocks:
            return
        with sc.change("Trazer para a frente" if front else "Enviar para trás"):
            zs = [int(it.zValue() - 10) for it in sc.items_by_id.values()]
            if front:
                z = max(zs) + 1
                for it in sorted(blocks, key=lambda i: i.zValue()):
                    it.setZValue(10 + z)
                    z += 1
            else:
                z = min(zs) - len(blocks)
                for it in sorted(blocks, key=lambda i: i.zValue()):
                    it.setZValue(10 + z)
                    z += 1
            sc.refresh_connectors()

    def rotate_selection(self, degrees: float) -> None:
        blocks = [b for b in self.selected_blocks() if b.rotatable]
        if not blocks:
            return
        with self.scene.change("Girar"):
            for b in blocks:
                b.setRotation((b.rotation() + degrees) % 360)
            self.scene.refresh_connectors()

    def ask_angle(self, item) -> None:
        """Graus exatos: objetos giram em volta do meio (0° = reto); linhas e setas ficam com essa
        inclinação (0° deitada, 90° em pé)."""
        is_line = isinstance(item, items_mod.LineItem)
        now = items_mod.line_angle(item.p1, item.p2) if is_line else item.rotation()
        now = round(now, 1) % 360
        hint = "0° = deitada, 90° = em pé, 45° = subindo para a direita" if is_line else "0° = reto; gira no sentido do relógio"
        value, ok = QInputDialog.getDouble(self, "Inclinação", f"Graus ({hint}):", now, -360.0, 360.0, 1)
        if not ok:
            return
        targets = [item] + [b for b in self.selected_blocks() if b is not item and
                            (isinstance(b, items_mod.LineItem) if is_line else b.rotatable)]
        with self.scene.change("Inclinação"):
            for b in targets:
                if isinstance(b, items_mod.LineItem):
                    b.set_angle(value % 180)
                else:
                    b.setRotation(value % 360)
            self.scene.refresh_connectors()
        self.content_changed()

    def set_block_field(self, items, label: str, **fields) -> None:
        with self.scene.change(label):
            for it in items:
                st = it.state()
                st.update(fields)
                it.set_state(st)

    def pick_calendar_date(self, item) -> None:
        dlg = dialogs.CalendarDialog(item.day(), self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.set_block_field([item], "Data do calendário", date=dlg.value())

    def toggle_fold(self, item) -> None:
        """Recolhe a transcrição a um quadrado (o texto fica oculto, não é apagado) ou abre."""
        with self.scene.change("Recolher" if not item.folded else "Abrir"):
            st = item.state()
            if item.folded:
                fold = st.pop("folded")
                exp, small = fold["expanded"], fold["folded"]
                dx, dy = st["frame"]["x"] - small["x"], st["frame"]["y"] - small["y"]
                st["frame"] = {"x": exp["x"] + dx, "y": exp["y"] + dy, "width": exp["width"], "height": exp["height"]}
            else:
                side = model.AUDIO_HEIGHT + 8
                f = st["frame"]
                square = {"x": f["x"], "y": f["y"], "width": side, "height": side}
                st["folded"] = {"expanded": dict(f), "folded": dict(square)}
                st["frame"] = square
            item.set_state(st)
            item.min_w = item.min_h = 24.0

    def open_pdf(self, item) -> None:
        digest = item.data_state.get("asset")
        path = self.store.asset_path(digest)
        if not path:
            self.toast("O arquivo deste PDF não foi encontrado.")
            return
        dlg = dialogs.PdfViewer(self.assets, digest, item.data_state.get("caption") or "PDF",
                                lambda: self.open_externally(digest, item.data_state.get("caption") or "PDF"), self)
        dlg.annotate.connect(lambda: self.annotate_pdf(digest, item.data_state.get("caption") or "PDF"))
        dlg.exec()

    def open_externally(self, digest: str, caption: str) -> None:
        """
        Abre a mídia no programa do Windows. Sem o cofre, o próprio arquivo da biblioteca. Com o cofre, uma
        cópia decifrada (com a marca de origem) em dados\tmp\abertos, apagada ao trancar e ao abrir o app:
        o programa de fora não lê o cofre.
        """
        from PySide6.QtGui import QDesktopServices
        path = self.store.asset_path(digest)
        if path is None:
            return
        if self.store.sealed:
            import winzone
            folder = self.store.data_dir / "tmp" / "abertos"
            folder.mkdir(parents=True, exist_ok=True)
            name = re.sub(r'[\\/:*?"<>|]+', "-", caption).strip() or "arquivo"
            path = folder / (name + self.store.asset_ext(digest))
            try:
                self.store.export_asset(digest, path)
            except OSError:
                self.toast("Este arquivo já está aberto em outro programa.")
                return
            winzone.write_zone(path, self.store.zone(digest))
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def playable_digest(self, item, what: str = "video") -> str | None:
        """A cópia reconvertida pelo leitor isolado (0.3.0). Enquanto ela não fica pronta, avisa e pede.
        `what`: "video" ou "audio" (cada aviso é uma frase inteira, para a tradução)."""
        video = what == "video"
        digest = item.data_state.get("asset")
        if not self.store.asset_path(digest):
            self.toast("O arquivo deste vídeo não foi encontrado." if video else "O arquivo deste áudio não foi encontrado.")
            return None
        state = self.assets.cleaner.state(digest)
        if state == "ok":
            return self.store.clean_digest(digest)
        if state == "pending":
            self.assets.cleaner.request(digest, first=True)
            self._waiting_media.add(digest)
            self.toast("Preparando este vídeo para tocar com segurança… Ele toca assim que ficar pronto." if video else
                       "Preparando este áudio para tocar com segurança… Ele toca assim que ficar pronto.", 4500)
        else:
            self._unsafe_toast(tr("Este vídeo") if video else tr("Este áudio"), state,
                               tr("Não foi possível ler este vídeo.") if video else tr("Não foi possível ler este áudio."))
        return None

    def _adopt_later(self, digest: str) -> str:
        """0.6.4: áudio ou vídeo inserido agora fica só com a cópia reconvertida. Se ela já existe (o mesmo arquivo
        entrou antes), já entra no lugar; senão, entra quando o leitor isolado terminar (media_cleaned)."""
        adopted = self.store.adopt_clean(digest)
        if adopted:
            return adopted
        self._adopt_media.add(digest)
        return digest

    def _adopt_cleaned(self, digest: str) -> None:
        if self.assets.cleaner.state(digest) in ("unsafe", "failed"):
            self._adopt_media.discard(digest)
            return
        clean = self.store.adopt_clean(digest)
        if not clean:
            return                                   # ainda não (o aviso pode ser só da capa e da duração)
        self._adopt_media.discard(digest)
        for item in list(self.scene.items_by_id.values()):
            if item.data_state.get("asset") == digest:
                self._patch_block(item, {"asset": clean})        # vale também no desfazer
        self._waiting_media.discard(digest)
        self.store.replace_media(digest, clean, skip=(self.doc or {}).get("id"))

    def media_cleaned(self, digest: str) -> None:
        if digest in self._adopt_media:
            waiting = digest in self._waiting_media
            self._adopt_cleaned(digest)
            if digest in self._adopt_media:
                return                                   # só a capa e a duração ficaram prontas
            if waiting and self.assets.cleaner.state(digest) == "ok":
                self.toast("Pronto: já dá para tocar.", 3000)
                return
        if digest in self._waiting_media:
            self._waiting_media.discard(digest)
            state = self.assets.cleaner.state(digest)
            if state == "ok":
                self.toast("Pronto: já dá para tocar.", 3000)
            else:
                self._unsafe_toast(tr("Este arquivo"), state, tr("Não foi possível ler este arquivo."))

    def open_video(self, item) -> None:
        digest = self.playable_digest(item, "video")
        if not digest:
            return
        self.media.stop()
        VideoDialog(self.store, digest, item.data_state.get("caption") or "Vídeo", self).exec()

    def open_note(self, doc_id: str) -> None:
        self.save_now()
        self.openRequested.emit(doc_id)

    def save_asset_as(self, item, title: str, filt: str) -> None:
        path = self.store.asset_path(item.data_state.get("asset"))
        if not path:
            return
        name = (item.data_state.get("caption") or "arquivo") + self.store.asset_ext(item.data_state.get("asset"))
        dest, _ = QFileDialog.getSaveFileName(self, title, str(Path(self._last_dir()) / name), filt)
        if dest:
            import winzone
            self.store.export_asset(item.data_state.get("asset"), Path(dest))      # decifrado, com o cofre
            winzone.write_zone(dest, self.store.zone(item.data_state.get("asset")))    # G12

    # ================================================================== menus
    def object_menu(self, item, screen_pos) -> None:
        m = QMenu(self)
        blocks = self.selected_blocks() or [item]
        if isinstance(item, items_mod.TextBlock):
            m.addAction(icons.icon("textbox"), "Editar o texto").triggered.connect(lambda: item.start_editing())
        item.menu_actions(m, self)
        if isinstance(item, items_mod.CalendarItem):
            m.addAction(icons.icon("calendar"), "Escolher a data…").triggered.connect(lambda: self.pick_calendar_date(item))
        if isinstance(item, items_mod.PdfItem):
            m.addAction(icons.icon("eye"), "Abrir o PDF").triggered.connect(lambda: self.open_pdf(item))
            m.addAction(icons.icon("pdf-annotate"), model.words(self.doc).g("Anotar este PDF no documento", "Anotar este PDF na nota")).triggered.connect(
                lambda: self.annotate_pdf(item.data_state["asset"], item.data_state.get("caption") or "PDF"))
            m.addAction(icons.icon("download"), "Salvar o PDF como…").triggered.connect(lambda: self.save_asset_as(item, "Salvar PDF", "PDF (*.pdf)"))
        if isinstance(item, items_mod.VideoItem):
            m.addAction(icons.icon("play"), "Abrir o vídeo").triggered.connect(lambda: self.open_video(item))
            m.addAction(icons.icon("download"), "Salvar o vídeo como…").triggered.connect(lambda: self.save_asset_as(item, "Salvar vídeo", VIDEO_FILTER))
        if isinstance(item, items_mod.TranscriptItem):
            m.addAction(icons.icon("transcript"), "Abrir" if item.folded else "Recolher").triggered.connect(lambda: self.toggle_fold(item))
        if isinstance(item, items_mod.NoteRefItem):
            m.addAction(icons.icon("note"), "Abrir o documento").triggered.connect(lambda: item.activate())
        if isinstance(item, items_mod.TableItem):
            self._table_menu(m, item.text, item)
        if isinstance(item, (items_mod.ShapeItem, items_mod.TextBoxItem, items_mod.LineItem, items_mod.StickyItem)):
            self._style_menus(m, blocks)
        if isinstance(item, items_mod.ShapeItem):
            sub = m.addMenu(icons.icon("shapes"), "Trocar a forma")
            for kind in ("rectangle", "ellipse", "diamond", "triangle"):
                sub.addAction(icons.icon(kind), model.SHAPE_TITLES[kind]).triggered.connect(
                    lambda _=False, k=kind: self.set_block_field(blocks, "Trocar a forma", shape=k, vertices=None))
        m.addSeparator()
        if not isinstance(item, items_mod.LineItem):
            m.addAction(icons.icon("connector"), "Conectar a outro objeto").triggered.connect(lambda: self.set_tool("connector"))
        import grouping
        if len(blocks) >= 2 and grouping.selected_group(self.scene) is None:
            m.addAction(icons.icon("shapes"), "Agrupar (Ctrl+G)").triggered.connect(self.group_selection)
        if grouping.group_of(item):
            m.addAction("Desagrupar (Ctrl+Shift+G)").triggered.connect(self.ungroup_selection)
        m.addAction(icons.icon("bring-front"), "Trazer para a frente").triggered.connect(lambda: self.bring_to_front(True))
        m.addAction(icons.icon("send-back"), "Enviar para trás").triggered.connect(lambda: self.bring_to_front(False))
        if not isinstance(item, items_mod.LineItem):
            import wrap
            kind = item.data_state.get("kind")
            wraps = item.data_state.get("wrap", kind != "text") and kind not in wrap.NO_WRAP_KINDS
            a = m.addAction(tr(model.words(self.doc).g("O texto do documento contorna", "O texto da nota contorna"))
                            + ("" if not wraps else " ✓"))
            a.setToolTip("Desligado: o objeto fica por cima do texto")
            a.triggered.connect(lambda: self.set_block_field(blocks, "Contorno do texto", wrap=not wraps))
        if item.rotatable:
            m.addAction(icons.icon("rotate"), "Girar 90°").triggered.connect(lambda: self.rotate_selection(90))
        if item.rotatable or isinstance(item, items_mod.LineItem):
            now = items_mod.line_angle(item.p1, item.p2) if isinstance(item, items_mod.LineItem) else item.rotation()
            m.addAction(f"Inclinação ({round(now) % 360}°)…").triggered.connect(lambda: self.ask_angle(item))
        m.addSeparator()
        m.addAction("Recortar").triggered.connect(lambda: self.copy_selection(cut=True))
        m.addAction(icons.icon("copy"), "Copiar").triggered.connect(lambda: self.copy_selection())
        m.addAction("Duplicar (Ctrl+D)").triggered.connect(self.duplicate_selection)
        a = m.addAction(icons.icon("trash", theme.DANGER), "Apagar")
        a.triggered.connect(self.delete_selection)
        m.exec(screen_pos)

    def _style_menus(self, m: QMenu, blocks: list) -> None:
        sticky = [b for b in blocks if isinstance(b, items_mod.StickyItem)]
        others = [b for b in blocks if not isinstance(b, items_mod.StickyItem)]
        if sticky:
            sub = m.addMenu(icons.icon("sticky"), "Cor do post-it")
            for title, value in model.STICKY_COLORS:
                sub.addAction(swatch_icon(value), title).triggered.connect(
                    lambda _=False, v=value: self.set_block_field(sticky, "Cor do post-it", fill=v))
        if not others:
            return
        if any(not isinstance(b, items_mod.LineItem) for b in others):
            sub = m.addMenu("Preenchimento")
            for value in theme.SHAPE_FILLS:
                sub.addAction(swatch_icon(value), "Sem preenchimento" if value is None else value).triggered.connect(
                    lambda _=False, v=value: self.set_block_field(others, "Preenchimento", fill=v))
        sub = m.addMenu("Cor do contorno")
        none = sub.addAction(swatch_icon(None), "Sem contorno")
        none.triggered.connect(lambda: self.set_block_field(others, "Contorno", stroke=None if any(isinstance(b, items_mod.TextBoxItem) for b in others) else "#00000000", lineWidth=0))
        for value in theme.INK_COLORS:
            sub.addAction(swatch_icon(value), value).triggered.connect(
                lambda _=False, v=value: self.set_block_field(others, "Contorno", stroke=v,
                                                              lineWidth=max(1.0, float(others[0].data_state.get("lineWidth") or 2))))
        sub = m.addMenu("Espessura")
        for w in (1, 2, 3, 4, 6, 8):
            sub.addAction(f"{w} pt").triggered.connect(lambda _=False, v=w: self.set_block_field(others, "Espessura", lineWidth=v))
        sub = m.addMenu(icons.icon("dashed"), "Tipo de linha")
        current = others[0].data_state.get("lineDash")
        for title, value in (("Contínua", None), ("Tracejada", "dashed"), ("Pontilhada", "dotted")):
            a = sub.addAction(title)
            a.setCheckable(True)
            a.setChecked(current == value)
            a.triggered.connect(lambda _=False, v=value: self.set_block_field(
                others, "Tipo de linha", lineDash=v,
                **({"stroke": "#1F2933", "lineWidth": 1.5} if any(isinstance(b, items_mod.TextBoxItem) and not b.data_state.get("stroke")
                                                                  for b in others) and v else {})))
        if any(isinstance(b, items_mod.LineItem) for b in others):
            lines = [b for b in others if isinstance(b, items_mod.LineItem)]
            m.addAction(icons.icon("arrow"), "Seta na ponta").triggered.connect(
                lambda: self.set_block_field(lines, "Seta", shape="line" if lines[0].data_state.get("shape") == "arrow" else "arrow"))

    def image_menu(self, item, m: QMenu) -> None:
        m.addAction(icons.icon("crop"), "Recortar…").triggered.connect(lambda: self.crop_image(item))
        if item.data_state.get("crop"):
            m.addAction("Desfazer o recorte").triggered.connect(lambda: self.set_block_field([item], "Recorte", crop=None))
        sub = m.addMenu(icons.icon("ellipse"), "Formato da imagem")
        for kind, title in ((None, "Retangular"), ("ellipse", "Elipse"), ("rectangle", "Cantos arredondados"),
                            ("diamond", "Losango"), ("triangle", "Triângulo")):
            sub.addAction(title).triggered.connect(lambda _=False, k=kind: self.set_block_field([item], "Formato da imagem", mask=k))
        m.addAction(icons.icon("cutout"), "Remover o fundo…").triggered.connect(lambda: self.window.remove_background(self, item))
        m.addAction("Legenda…").triggered.connect(lambda: self._caption(item))
        m.addAction(icons.icon("download"), "Salvar a imagem como…").triggered.connect(lambda: self.save_asset_as(item, "Salvar imagem", IMAGE_FILTER))
        m.addAction("Copiar a imagem").triggered.connect(lambda: QGuiApplication.clipboard().setImage(
            self.assets.image(item.data_state.get("asset"), 4096) or QImage()))

    def audio_menu(self, item, m: QMenu) -> None:
        m.addAction(icons.icon("play"), "Tocar ou pausar").triggered.connect(lambda: self.media.toggle(item))
        t = m.addAction(icons.icon("transcript"), "Transcrever…")
        t.triggered.connect(lambda: self.window.transcribe(self, item))
        m.addAction("Renomear…").triggered.connect(lambda: self._caption(item, "Nome do áudio"))
        m.addAction(icons.icon("download"), "Salvar o áudio como…").triggered.connect(lambda: self.save_asset_as(item, "Salvar áudio", AUDIO_FILTER))

    def _caption(self, item, title: str = "Legenda") -> None:
        text, ok = QInputDialog.getText(self, title, tr(title) + ":", text=item.data_state.get("caption") or "")
        if ok:
            # legenda escrita pela pessoa aparece embaixo da imagem (o nome do arquivo, não)
            self.set_block_field([item], title, caption=text.strip(), showCaption=bool(text.strip()))

    def crop_image(self, item) -> None:
        crop = item.data_state.get("crop") or {"x": 0, "y": 0, "width": 1, "height": 1}
        dlg = QDialog(self)
        dlg.setWindowTitle("Recortar a imagem (%)")
        from PySide6.QtWidgets import QFormLayout, QSpinBox
        form = QFormLayout(dlg)
        spins = {}
        for key, title, value in (("left", "Cortar à esquerda", crop["x"]), ("top", "Cortar em cima", crop["y"]),
                                  ("right", "Cortar à direita", 1 - crop["x"] - crop["width"]),
                                  ("bottom", "Cortar embaixo", 1 - crop["y"] - crop["height"])):
            s = QSpinBox()
            s.setRange(0, 95)
            s.setSuffix(" %")
            s.setValue(int(round(value * 100)))
            spins[key] = s
            form.addRow(title, s)
        form.addRow(dialogs.buttons(dlg, "Recortar"))
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        l, t, r, b = (spins[k].value() / 100 for k in ("left", "top", "right", "bottom"))
        if l + r >= 0.95 or t + b >= 0.95:
            return
        new = {"x": l, "y": t, "width": 1 - l - r, "height": 1 - t - b}
        # o que fica visível não muda de escala: a moldura acompanha o recorte
        ow, oh = item.w / crop["width"], item.h / crop["height"]
        st = item.state()
        st["crop"] = new
        st["frame"]["x"] += (new["x"] - crop["x"]) * ow
        st["frame"]["y"] += (new["y"] - crop["y"]) * oh
        st["frame"]["width"] = ow * new["width"]
        st["frame"]["height"] = oh * new["height"]
        with self.scene.change("Recortar"):
            item.set_state(st)

    def connector_menu(self, conn, screen_pos) -> None:
        m = QMenu(self)
        sub = m.addMenu("Cor da conexão")
        for value in theme.INK_COLORS[:7]:
            sub.addAction(swatch_icon(value), value).triggered.connect(lambda _=False, v=value: self._conn_style(conn, color=v))
        sub = m.addMenu("Espessura")
        for w in (1, 2, 3, 4, 6):
            sub.addAction(f"{w} pt").triggered.connect(lambda _=False, v=w: self._conn_style(conn, width=v))
        style = conn.data_state.get("style") or {}
        sub = m.addMenu(icons.icon("dashed"), "Tipo de linha")
        for title, value in (("Contínua", None), ("Tracejada", "dashed"), ("Pontilhada", "dotted")):
            a = sub.addAction(title)
            a.setCheckable(True)
            a.setChecked(style.get("lineDash") == value)
            a.triggered.connect(lambda _=False, v=value: self._conn_style(conn, lineDash=v))
        m.addAction("Seta na ponta").triggered.connect(lambda: self._conn_style(conn, arrowAtEnd=not style.get("arrowAtEnd", True)))
        m.addAction("Linha em ângulo reto" if style.get("routing") != "orthogonal" else "Linha reta").triggered.connect(
            lambda: self._conn_style(conn, routing="straight" if style.get("routing") == "orthogonal" else "orthogonal"))
        m.addSeparator()
        m.addAction(icons.icon("trash", theme.DANGER), "Apagar a conexão").triggered.connect(lambda: self._del_conn(conn))
        m.exec(screen_pos)

    def _conn_style(self, conn, **kw) -> None:
        with self.scene.change("Conexão"):
            st = conn.state()
            st.setdefault("style", {}).update(kw)
            conn.set_state(st)

    def _del_conn(self, conn) -> None:
        with self.scene.change("Apagar conexão"):
            self.scene.remove_connector(conn.rel_id)

    def text_context_menu(self, item, screen_pos, anchor: str = "") -> None:
        m = QMenu(self)
        c = item.textCursor()
        has_sel = c.hasSelection()
        m.addAction("Recortar").triggered.connect(lambda: self._text_action(item, "cut"))
        m.actions()[-1].setEnabled(has_sel)
        m.addAction(icons.icon("copy"), "Copiar").triggered.connect(lambda: self._text_action(item, "copy"))
        m.actions()[-1].setEnabled(has_sel)
        m.addAction("Colar").triggered.connect(lambda: self._text_action(item, "paste"))
        m.addAction("Colar sem formatação").triggered.connect(lambda: self._text_action(item, "paste_plain"))
        m.addSeparator()
        if anchor:
            title = anchor
            mm = re.match(r"gotit://nota/([0-9a-fA-F-]{36})", anchor)
            if mm:
                info = self.window.resolve_note(mm.group(1))
                title = info["title"] if info else "documento"
            m.addAction(icons.icon("link"), f"Abrir “{title}”").triggered.connect(lambda: self.open_link(anchor))
            m.addAction("Remover o link").triggered.connect(lambda: (textfmt.remove_link(item), self.content_changed()))
        m.addAction(icons.icon("link"), "Inserir link…").triggered.connect(self.insert_link)
        m.addAction(icons.icon("note"), "Ligar a outro documento…").triggered.connect(self.link_to_note)
        if c.currentTable() is not None:
            self._table_menu(m, item, None)
        elif item is self.scene.story:
            m.addAction(icons.icon("table"), "Inserir tabela…").triggered.connect(self.insert_table)
        m.addSeparator()
        sub = m.addMenu(icons.icon("highlight"), "Destacar")
        for title, value in theme.HIGHLIGHTS:
            a = sub.addAction(swatch_icon(value), title)
            a.setCheckable(True)
            a.setChecked(value == self.last_highlight)          # a cor do botão direito fica marcada
            a.triggered.connect(lambda _=False, v=value: self.pick_highlight(v))
        sub.addAction(swatch_icon(None), "Tirar destaque").triggered.connect(lambda: self.fmt("highlight", None))
        m.addSeparator()
        cite = m.addAction(icons.icon("quote"), "Citação ABNT…")
        cite.setEnabled(has_sel)
        cite.triggered.connect(lambda: self.cite_abnt(item))
        if self.doc["canvas"].get("abntRefs"):
            m.addAction("Atualizar as referências (ABNT)").triggered.connect(lambda: self.rebuild_refs(join=False))
        if has_sel:
            m.addAction(icons.icon("sparkle"), "Perguntar ao assistente sobre o trecho").triggered.connect(
                lambda: self.window.ask_assistant_about(c.selectedText().replace("\u2029", "\n")))
        m.addAction("Selecionar tudo").triggered.connect(lambda: self._text_action(item, "all"))
        m.exec(screen_pos)

    def _text_action(self, item, action: str) -> None:
        c = item.textCursor()
        if action in ("cut", "copy") and c.hasSelection():
            self.copy_text(item, cut=action == "cut")
            return
        if action == "paste":
            md = QGuiApplication.clipboard().mimeData()
            if md.hasImage() and not md.hasText() and not md.hasHtml():
                self.insert_mime_image(md)
                return
            self.paste_text(item)
            return
        if action == "paste_plain":
            self.paste_text(item, plain=True)
            return
        if action == "all":
            c.select(QTextCursor.SelectionType.Document)
        item.setTextCursor(c)
        self.history.break_group()

    def copy_text(self, item, cut: bool = False) -> None:
        """Copia só o texto: os quadros invisíveis que fazem o texto contornar objetos ficam (antes
        iam junto e, colados, viravam um espaço vazio que nunca saía)."""
        import wrap
        c = item.textCursor()
        frag = wrap.clean_fragment(c.selection())
        md = QMimeData()
        md.setHtml(frag.toHtml())
        md.setText(frag.toPlainText())
        QGuiApplication.clipboard().setMimeData(md)
        if cut:
            self.history.break_group()
            c.removeSelectedText()
            item.setTextCursor(c)
            self.history.break_group()
            self.content_changed()

    def paste_text(self, item, plain: bool = False) -> None:
        """Cola texto. Quadros flutuantes de onde ele veio (outro programa ou uma nota antiga) não
        entram; o texto se ajusta aos objetos da página onde foi colado."""
        import wrap
        from PySide6.QtGui import QTextDocumentFragment
        md = QGuiApplication.clipboard().mimeData()
        c = item.textCursor()
        if wrap.in_wrap_frame(c):
            wrap.leave_frame(c)
        self.history.break_group()
        if not plain and md.hasHtml():
            import safehtml
            work = safehtml.SafeTextDocument()
            work.setHtml(safehtml.clean(md.html()))     # sem imagens nem caminhos de rede (G06)
            wrap.strip(work)
            wrap.clean_floats(work)
            textfmt.normalize_pasted_tables(work)      # tabela de outro programa: com bordas e células
            c.insertFragment(QTextDocumentFragment(work))
        elif md.hasText():
            cells = None if plain else textfmt.tsv_table(md.text())
            if cells and c.currentTable() is None:
                c.beginEditBlock()
                textfmt.insert_cells(c, cells)        # planilha copiada como texto: vira tabela
                c.endEditBlock()
            else:
                c.insertText(md.text())
        item.setTextCursor(c)
        owner = getattr(item, "owner", None)
        if isinstance(owner, items_mod.StickyItem):
            QTimer.singleShot(0, lambda o=owner: self.fit_sticky(o))
        self.content_changed()

    def _table_menu(self, m: QMenu, text_item, block) -> None:
        sub = m.addMenu(icons.icon("table"), "Tabela")
        for title, act in (("Nova linha abaixo", "row_below"), ("Nova linha acima", "row_above"),
                           ("Nova coluna à direita", "col_right"), ("Nova coluna à esquerda", "col_left"), (None, None),
                           ("Duplicar a linha", "dup_row"), ("Apagar a linha", "del_row"), ("Apagar a coluna", "del_col"),
                           (None, None), ("Linha de cabeçalho", "header")):
            if title is None:
                sub.addSeparator()
                continue
            sub.addAction(title).triggered.connect(lambda _=False, a=act: self.table_action(text_item, a))
        colors = sub.addMenu("Cor da célula")
        for value in [None, "#EEF2F6", "#FFF27A", "#C6EBA1", "#A9DDF7", "#FFB8D2", "#FFC98A"]:
            colors.addAction(swatch_icon(value), "Sem cor" if value is None else value).triggered.connect(
                lambda _=False, v=value: self.table_action(text_item, "cell_color", v))
        border = sub.addMenu("Espessura da borda")
        for w in (0, 1, 2, 3):
            border.addAction(f"{w} pt").triggered.connect(lambda _=False, v=w: self.table_action(text_item, "border", v))

    def table_action(self, text_item, action: str, value=None) -> None:
        c = text_item.textCursor()
        table = c.currentTable()
        if table is None:
            if isinstance(getattr(text_item, "owner", None), items_mod.TableItem):
                table = text_item.owner.table()
                if table is None:
                    return
                c = table.cellAt(0, 0).firstCursorPosition()
            else:
                return
        cell = table.cellAt(c)
        row, col = (cell.row(), cell.column()) if cell.isValid() else (0, 0)
        c.beginEditBlock()
        if action == "row_below":
            table.insertRows(row + 1, 1)
        elif action == "row_above":
            table.insertRows(row, 1)
        elif action == "col_right":
            table.insertColumns(col + 1, 1)
        elif action == "col_left":
            table.insertColumns(col, 1)
        elif action == "dup_row":
            table.insertRows(row + 1, 1)
            for j in range(table.columns()):
                src = table.cellAt(row, j)
                cur = src.firstCursorPosition()
                cur.setPosition(src.lastCursorPosition().position(), QTextCursor.MoveMode.KeepAnchor)
                frag = cur.selection()
                table.cellAt(row + 1, j).firstCursorPosition().insertFragment(frag)
        elif action == "del_row" and table.rows() > 1:
            table.removeRows(row, 1)
        elif action == "del_col" and table.columns() > 1:
            table.removeColumns(col, 1)
        elif action == "header":
            first = table.cellAt(0, 0).format().background().color()
            on = first.alpha() == 0 or first.name().lower() != "#eef2f6"
            for j in range(table.columns()):
                cl = table.cellAt(0, j)
                f = cl.format()
                f.setBackground(QColor("#EEF2F6") if on else QColor(0, 0, 0, 0))
                f.setFontWeight(700 if on else 400)
                cl.setFormat(f)
        elif action == "cell_color":
            f = cell.format()
            f.setBackground(QColor(value) if value else QColor(0, 0, 0, 0))
            cell.setFormat(f)
        elif action == "border":
            fmt = table.format()
            fmt.setBorder(float(value))
            table.setFormat(fmt)
        c.endEditBlock()
        self.content_changed()

    # ================================================================== texto
    def set_active_text(self, item) -> None:
        self.active_text = item
        self.history.break_group()

    def text_focus_lost(self, item) -> None:
        def check():
            owner = getattr(item, "owner", None)
            if owner is None or not owner.scene():
                return
            fw = QApplication.focusWidget()
            if fw is not None and (self.bar.isAncestorOf(fw) or self.tools.isAncestorOf(fw)):
                return
            if self.scene is not None and self.scene.focusItem() is item:
                return
            if QApplication.activePopupWidget() is not None:
                return
            owner.stop_editing()
        QTimer.singleShot(0, check)

    def stop_all_editing(self) -> None:
        if self.scene is None:
            return
        for it in list(self.scene.items_by_id.values()):
            if getattr(it, "editing", False) and hasattr(it, "stop_editing"):
                it.stop_editing()

    from contextlib import contextmanager

    @contextmanager
    def keep_scroll(self):
        """A página fica parada: pôr o cursor do texto num lugar novo (clicar e digitar, clique numa
        página nova) faz o Qt rolar até o cursor antigo, lá em cima."""
        h, v = self.view.horizontalScrollBar(), self.view.verticalScrollBar()
        hv, vv = h.value(), v.value()
        try:
            yield
        finally:
            h.setValue(hv)
            v.setValue(vv)

    def materialize_pending(self, item=None) -> None:
        """Antes de inserir ou formatar: se o cursor da nota está num ponto clicado (clicar e digitar),
        as linhas até lá entram agora, para o que vier cair ali e não no fim do texto lá em cima."""
        sc = self.scene
        if sc is None:
            return
        story = sc.story
        if (item is None or item is story) and story.pending is not None:
            with self.keep_scroll():
                story.apply_pending()

    def top_clickable(self, pos: QPointF):
        for it in self.scene.items(pos):
            if it.isVisible() and it.acceptedMouseButtons() & Qt.MouseButton.LeftButton:
                return it
        return None

    def page_click(self, pos: QPointF) -> bool:
        """Clique com Selecionar num lugar vazio da folha (fora do texto e dos objetos): o texto da
        nota começa exatamente ali, como o "clicar e digitar" do Word. Fora das margens, vai para o
        ponto mais próximo dentro delas. No papel quadriculado, abre a conta nos quadrados."""
        sc = self.scene
        if sc is None or self.tool != "select" or self.doc.get("kind") == "web":
            return False
        page = sc.page_at_y(pos.y())
        top = page * sc.page_h
        if not (-20 <= pos.x() <= sc.page_w + 20 and top <= pos.y() <= top + sc.page_h):
            return False
        sc.clearSelection()
        self.stop_all_editing()
        grid = sc.grid_at(page, pos.y() - top)
        if grid and self.doc["canvas"].get("gridTyping", True) and 0 <= pos.x() <= sc.page_w:
            cell, oy = grid
            col = int(pos.x() // cell)
            row = int((pos.y() - top - oy) // cell)
            sc.begin_change()
            state = {"id": model.new_id(), "kind": "cells", "pageID": sc.page_id_at(page),
                     "frame": {"x": col * cell, "y": oy + row * cell, "width": cell, "height": cell},
                     "z": sc.next_z(), "cell": cell, "text": "", "answer": ""}
            item = sc.add_block(state)
            item.start_editing(0)
            return True
        m = sc._text_margins
        x = max(m["left"], min(pos.x(), sc.page_w - m["right"] - 4))
        y = max(top + m["top"], min(pos.y(), top + sc.page_h - m["bottom"] - 4))
        story = sc.story
        story.clear_pending()
        doc = story.document()
        layout = doc.documentLayout()
        last = layout.blockBoundingRect(doc.lastBlock())
        local = story.mapFromScene(QPointF(x, y))
        with self.keep_scroll():
            sc.setFocusItem(story)
            story.setFocus(Qt.FocusReason.MouseFocusReason)
            if local.y() <= last.bottom():
                hit = layout.hitTest(local, Qt.HitTestAccuracy.FuzzyHit)
                c = story.textCursor()
                c.setPosition(max(0, hit))
                story.setTextCursor(c)
                # numa célula de tabela o clique só põe o cursor (nada de recuo até o ponto)
                if not c.block().text() and c.block().textList() is None and c.currentTable() is None \
                        and local.x() - m["left"] > 12:
                    story.set_pending(local, reuse_block=True)
                return True
            story.set_pending(local)
        return True

    def start_cells(self, item, column: int) -> None:
        """Clique numa conta do papel quadriculado: volta a digitar nela a partir do quadrado."""
        sc = self.scene
        for it in list(sc.items_by_id.values()):
            if it is not item and getattr(it, "editing", False):
                it.stop_editing()
        sc.clearSelection()
        sc.begin_change()
        item.start_editing(column)

    def cells_done(self, item) -> None:
        sc = self.scene
        if sc is None:
            return
        if not (item.data_state.get("text") or "").strip() and not item.data_state.get("answer"):
            sc.remove_block(item.block_id)
        sc.end_change("Conta nos quadrados")

    def drop_empty_box(self, block_id: str) -> None:
        """Caixa aberta por um clique e deixada vazia: some, junto com o passo de desfazer dela."""
        sc = self.scene
        it = sc.items_by_id.get(block_id) if sc is not None else None
        if it is None or it.editing or it.text.document().toPlainText().strip():
            return
        h = self.history
        del h.entries[h.index:]
        while h.index and isinstance(h.entries[h.index - 1], TextEntry) and h.entries[h.index - 1].item is it.text:
            h.entries.pop()
            h.index -= 1
        top = h.entries[h.index - 1] if h.index else None
        key = f"b:{block_id}"
        if isinstance(top, DeltaEntry) and set(top.diff) == {key} and top.diff[key][0] is None:
            h.entries.pop()
            h.index -= 1
            sc.remove_block(block_id)
            h.changed.emit()
            self.content_changed()
        else:
            with sc.change("Apagar caixa vazia"):
                sc.remove_block(block_id)

    def story_pressed(self) -> None:
        if self.tool != "select":
            self.set_tool("select")
        self.stop_all_editing()

    def after_canvas_press(self, pos: QPointF) -> None:
        """Clique fora do texto e dos objetos: o cursor vai para o texto da nota."""
        sc = self.scene
        if sc is None or self.doc.get("kind") == "web":
            return
        if sc.focusItem() is None and not sc.selectedItems() and not sc.items(pos, Qt.ItemSelectionMode.IntersectsItemShape)[:1]:
            sc.setFocusItem(sc.story)

    def focus_text(self, item, cursor: QTextCursor, show=None) -> None:
        owner = getattr(item, "owner", None)
        if owner is not None:
            owner.start_editing()
        if show is not None:
            with self.keep_scroll():
                self.scene.setFocusItem(item)
                item.setTextCursor(cursor)
            self.view.ensureVisible(show, 30, 80)
            return
        self.scene.setFocusItem(item)
        item.setTextCursor(cursor)
        self.ensure_cursor_visible(item)

    def ensure_cursor_visible(self, item) -> None:
        r = item.document().documentLayout().blockBoundingRect(item.textCursor().block())
        line_rect = item.mapRectToScene(r)
        self.view.ensureVisible(line_rect, 30, 80)

    def target_texts(self) -> list:
        if self.scene is None:
            return []
        focus = self.scene.focusItem()
        if isinstance(focus, EditableText):
            return [focus]
        blocks = [b.text for b in self.selected_blocks() if isinstance(b, items_mod.TextBlock)]
        if blocks:
            return blocks
        if self.active_text is not None and self.active_text.scene() is self.scene:
            return [self.active_text]
        return [self.scene.story]

    def fmt(self, action: str, value=None) -> None:
        targets = self.target_texts()
        if not targets:
            return
        self.history.break_group()
        for t in targets:
            self.materialize_pending(t)
        for t in targets:
            if action == "bold":
                textfmt.toggle_bold(t)
            elif action == "italic":
                textfmt.toggle_italic(t)
            elif action == "underline":
                textfmt.toggle_underline(t)
            elif action == "strike":
                textfmt.toggle_strike(t)
            elif action == "family":
                textfmt.set_family(t, value)
            elif action == "size":
                textfmt.set_size(t, value)
            elif action == "grow":
                textfmt.grow(t, value)
            elif action == "color":
                textfmt.set_color(t, value)
            elif action == "highlight":
                textfmt.set_highlight(t, value)
            elif action == "align":
                textfmt.set_alignment(t, {"left": Qt.AlignmentFlag.AlignLeft, "center": Qt.AlignmentFlag.AlignHCenter,
                                          "right": Qt.AlignmentFlag.AlignRight, "justify": Qt.AlignmentFlag.AlignJustify}[value])
            elif action == "bullets":
                textfmt.toggle_list(t, QTextListFormat.Style.ListDisc)
            elif action == "checklist":
                textfmt.toggle_checklist(t)
            elif action == "valign":
                textfmt.set_valign(t, value)
            elif action == "clear":
                textfmt.clear_format(t)
            elif action == "numbers":
                textfmt.toggle_list(t, QTextListFormat.Style.ListDecimal)
            elif action == "nolist":
                textfmt.remove_list(t)
            elif action == "indent":
                textfmt.indent(t, value)
            elif action == "spacing":
                textfmt.set_line_spacing(t, value)
            elif action == "after":
                textfmt.set_paragraph_spacing(t, value)
            elif action == "spacing3":
                textfmt.set_spacing(t, *value)
            elif action == "named":
                textfmt.apply_named_style(t, value, self.scene.default_size)
        self.history.break_group()
        self.content_changed()
        self._refocus(targets[0])

    def pick_highlight(self, color: str) -> None:
        """Escolher a cor do marca-texto: aplica no trecho e passa a ser a cor do clique no botão e
        do arrastar com o botão direito do mouse."""
        self.last_highlight = color
        self.settings.setValue("lastHighlight", color)
        self.bar.show_colors()
        self.tools.show_highlight(color)
        targets = self.target_texts()
        if targets and targets[0].textCursor().hasSelection():
            self.fmt("highlight", color)
        else:
            self.toast("Cor do marca-texto escolhida: arraste com o botão direito sobre o texto para destacar.", 3000)

    def highlight_drag(self, item) -> None:
        """Arrastou com o botão direito sobre o texto: destaca com a cor escolhida."""
        self.history.break_group()
        textfmt.set_highlight(item, self.last_highlight)
        self.history.break_group()
        c = item.textCursor()
        c.clearSelection()
        item.setTextCursor(c)
        self.content_changed()

    def cite_current(self) -> None:
        targets = self.target_texts()
        if targets:
            self.cite_abnt(targets[0])

    def _toggle_tools(self, on: bool) -> None:
        getattr(self.window, "_auto_hidden", set()).discard("tools")
        simple = bool(self.doc and self.doc["canvas"].get("simpleNote"))
        self.tools.setVisible(on and not simple)

    def _toggle_ruler(self, on: bool) -> None:
        self.settings.setValue("rulerVisible", "true" if on else "false")
        self.ruler.setVisible(on)
        if on:
            self.ruler.refresh(self.target_texts()[0] if self.target_texts() else None)

    def _refocus(self, item) -> None:
        if self.scene is None:
            return
        owner = getattr(item, "owner", None)
        if owner is None or owner.editing:
            self.view.setFocus()
            self.scene.setFocusItem(item)

    def _size_from_combo(self) -> None:
        try:
            size = float(self.bar.size_combo.currentText().replace(",", "."))
        except ValueError:
            return
        if 4 <= size <= 400:
            self.fmt("size", size)

    def _refresh_state(self) -> None:
        if self.scene is None or not self.isVisible():
            return
        targets = self.target_texts()
        state = None
        if targets:
            t = targets[0]
            try:
                fmt = textfmt.current(t)
            except RuntimeError:
                return
            fam = fmt.fontFamilies() if hasattr(fmt, "fontFamilies") else None
            family = (fam[0] if isinstance(fam, list) and fam else None) or t.document().defaultFont().family()
            size = fmt.fontPointSize() or t.document().defaultFont().pointSizeF()
            align = t.textCursor().blockFormat().alignment()
            va = fmt.verticalAlignment()
            state = {"bold": fmt.fontWeight() >= 600, "italic": fmt.fontItalic(), "underline": fmt.fontUnderline(),
                     "strike": fmt.fontStrikeOut(), "family": family, "size": round(size, 1),
                     "align": "center" if align & Qt.AlignmentFlag.AlignHCenter else "right" if align & Qt.AlignmentFlag.AlignRight
                     else "justify" if align & Qt.AlignmentFlag.AlignJustify else "left",
                     "list": textfmt.list_kind(t), "named": textfmt.named_style(t),
                     "super": va == QTextCharFormat.VerticalAlignment.AlignSuperScript,
                     "sub": va == QTextCharFormat.VerticalAlignment.AlignSubScript,
                     "keep": textfmt.keeps_with_next(t.textCursor().block())}
        if state != self._last_state:
            self._last_state = state
            self.bar.show_state(state)
        if self.ruler.isVisible():
            self.ruler.refresh(targets[0] if targets else None)

    def handle_text_key(self, item, event) -> bool:
        key, mods = event.key(), event.modifiers()
        if key == Qt.Key.Key_Escape:
            if getattr(item, "owner", None) is not None:
                owner = item.owner
                owner.stop_editing()
                self.scene.setFocusItem(None)
                owner.setSelected(True)
                return True
            return False
        c = item.textCursor()
        if key == Qt.Key.Key_Tab and c.currentList() is not None:
            textfmt.indent(item, 1)
            return True
        if key == Qt.Key.Key_Backtab and c.currentList() is not None:
            textfmt.indent(item, -1)
            return True
        if key == Qt.Key.Key_Tab and c.currentTable() is not None:
            table = c.currentTable()
            cell = table.cellAt(c)
            r, col = cell.row(), cell.column() + 1
            if col >= table.columns():
                r, col = r + 1, 0
            if r >= table.rows():
                table.appendRows(1)
            item.setTextCursor(table.cellAt(r, col).firstCursorPosition())
            return True
        if event.matches(QKeySequence.StandardKey.Copy) or event.matches(QKeySequence.StandardKey.Cut):
            if c.hasSelection():
                self.copy_text(item, cut=event.matches(QKeySequence.StandardKey.Cut))
                return True
            return False
        if event.matches(QKeySequence.StandardKey.Paste):
            md = QGuiApplication.clipboard().mimeData()
            if md.hasFormat(OBJ_MIME) or (md.hasImage() and not md.hasText()):
                self.paste_objects()
                return True
            self.paste_text(item)
            return True
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and c.currentList() is not None and not c.block().text():
            textfmt.remove_list(item)
            return True
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and textfmt.is_check_item(c.block()) and not c.hasSelection():
            # item novo da lista de tarefas começa desmarcado
            bf = c.blockFormat()
            bf.setMarker(textfmt.UNCHECKED)
            c.insertBlock(bf, c.charFormat())
            item.setTextCursor(c)
            return True
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not mods & Qt.KeyboardModifier.ShiftModifier \
                and textfmt.body_after_heading(item):
            self.history.break_group()
            return True
        if key == Qt.Key.Key_Backspace and not mods and textfmt.leave_list_item(item):
            self.history.break_group()
            return True
        return False

    def handle_view_key(self, event) -> bool:
        sc = self.scene
        if sc is None:
            return False
        focus = sc.focusItem()
        if isinstance(focus, EditableText) or (isinstance(focus, items_mod.CellsItem) and focus.editing):
            return False
        key = event.key()
        selected = self.selected_blocks() + self.selected_strokes()
        if key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace) and (selected or sc.selectedItems()):
            self.delete_selection()
            return True
        if key == Qt.Key.Key_Escape:
            if self.tool != "select":
                self.set_tool("select")
            else:
                sc.clearSelection()
            return True
        if event.matches(QKeySequence.StandardKey.Copy) and selected:
            return self.copy_selection()
        if event.matches(QKeySequence.StandardKey.Cut) and selected:
            return self.copy_selection(cut=True)
        if event.matches(QKeySequence.StandardKey.Paste):
            return self.paste_objects()
        if event.matches(QKeySequence.StandardKey.SelectAll):
            for it in list(sc.items_by_id.values()):
                it.setSelected(True)
            return True
        if key in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down) and selected:
            step = 10 if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1
            d = {Qt.Key.Key_Left: QPointF(-step, 0), Qt.Key.Key_Right: QPointF(step, 0),
                 Qt.Key.Key_Up: QPointF(0, -step), Qt.Key.Key_Down: QPointF(0, step)}[key]
            with sc.change("Mover"):
                for it in selected:
                    it.setPos(it.pos() + d)
            return True
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_F2) and len(self.selected_blocks()) == 1:
            self.selected_blocks()[0].activate()
            return True
        return False

    def undo(self) -> None:
        self.history.undo()

    def redo(self) -> None:
        self.history.redo()

    # ------------------------------------------------------------------ links
    def open_link(self, href: str) -> None:
        mm = re.match(r"gotit://nota/([0-9a-fA-F-]{36})", href)
        if mm:
            self.open_note(mm.group(1))
            return
        if textfmt.is_allowed_link(href):
            QDesktopServices.openUrl(QUrl(href))

    def insert_link(self) -> None:
        targets = self.target_texts()
        if not targets:
            return
        t = targets[0]
        dlg = dialogs.LinkDialog(self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        self.materialize_pending(t)
        url, text = dlg.value()
        if not url:
            return
        if not textfmt.insert_link(t, url, text or None):
            QMessageBox.information(self, "Link", "Só endereços da web (http, https) e de e-mail (mailto) viram link.")
            return
        self.content_changed()

    def link_to_note(self) -> None:
        targets = self.target_texts()
        if not targets or self.doc is None:
            return
        t = targets[0]
        notes = [n for n in self.store.notes() if n.id != self.doc["id"]]
        if not notes:
            self.toast("Ainda não há outros documentos para ligar.")
            return
        dlg = dialogs.NotePicker(notes, "Ligar a outro documento", previews=self.window.thumbs.small, parent=self)
        if dlg.exec() != QDialog.DialogCode.Accepted or not dlg.chosen():
            return
        target = dlg.chosen()[0]
        info = self.store.info(target)
        self.materialize_pending(t)
        textfmt.insert_link(t, f"gotit://nota/{target}", info.title if info else "documento")
        self.content_changed()

    def find_replace(self) -> None:
        if self._find_dialog is None:
            self._find_dialog = dialogs.FindReplaceDialog(self)
            self._find_dialog.find_next.connect(self._find_next)
            self._find_dialog.replace_one.connect(self._replace_one)
            self._find_dialog.replace_all.connect(self._replace_all)
        t = self.target_texts()
        if t and t[0].textCursor().hasSelection():
            self._find_dialog.needle.setText(t[0].textCursor().selectedText())
        self._find_dialog.show()
        self._find_dialog.raise_()
        self._find_dialog.needle.setFocus()
        self._find_dialog.needle.selectAll()

    def _all_texts(self) -> list:
        sc = self.scene
        out = [sc.story]
        for it in sorted(sc.items_by_id.values(), key=lambda i: (i.pos().y(), i.pos().x())):
            if isinstance(it, items_mod.TextBlock):
                out.append(it.text)
        return out

    def _find_next(self, needle: str, case: bool, whole: bool, back: bool) -> None:
        if not needle or self.scene is None:
            return
        texts = self._all_texts()
        hits = []
        for t in texts:
            for c in textfmt.find_all(t.document(), needle, case, whole):
                hits.append((t, c))
        self._find_dialog.info.setText(trn(len(hits), "1 ocorrência", "{} ocorrências") if hits else "Nada encontrado.")
        if not hits:
            return
        cur_item = self.scene.focusItem()
        cur_pos = cur_item.textCursor().selectionEnd() if isinstance(cur_item, EditableText) else -1
        order = [(texts.index(t), c.selectionStart()) for t, c in hits]
        here = (texts.index(cur_item), cur_pos) if cur_item in texts else (-1, -1)
        if back:
            here = (here[0], cur_item.textCursor().selectionStart() if cur_item in texts else 10 ** 9)
            cands = [i for i, o in enumerate(order) if o < here]
            idx = cands[-1] if cands else len(hits) - 1
        else:
            cands = [i for i, o in enumerate(order) if o >= here]
            idx = cands[0] if cands else 0
        t, c = hits[idx]
        self.focus_text(t, c)

    def _replace_one(self, needle, repl, case, whole) -> None:
        focus = self.scene.focusItem() if self.scene else None
        if isinstance(focus, EditableText):
            c = focus.textCursor()
            sel = c.selectedText()
            if sel and (sel == needle or (not case and sel.lower() == needle.lower())):
                c.insertText(repl)
        self._find_next(needle, case, whole, False)

    def _replace_all(self, needle, repl, case, whole) -> None:
        total = 0
        for t in self._all_texts():
            hits = textfmt.find_all(t.document(), needle, case, whole)
            if not hits:
                continue
            first = t.textCursor()
            first.beginEditBlock()
            for c in reversed(hits):
                c.insertText(repl)
            first.endEditBlock()
            total += len(hits)
        self._find_dialog.info.setText(trn(total, "1 substituição.", "{} substituições."))
        self.content_changed()

    def find_text(self, query: str, part: str | None = None) -> bool:
        """Abre a nota no trecho achado pela busca, com a palavra selecionada."""
        words = [w for w in re.findall(r"\w+", query, flags=re.UNICODE)]
        if not words:
            return False
        texts = self._all_texts()
        if part and part != "story" and part in self.scene.items_by_id:
            it = self.scene.items_by_id[part]
            if isinstance(it, items_mod.TextBlock):
                texts = [it.text] + [t for t in texts if t is not it.text]
            else:
                self.scene.clearSelection()
                it.setSelected(True)
                self.view.ensureVisible(it, 40, 80)
                return True
        import unicodedata

        def fold(s):
            return "".join(ch for ch in unicodedata.normalize("NFD", s.lower()) if unicodedata.category(ch) != "Mn")
        w = fold(words[0])
        for t in texts:
            plain = t.document().toPlainText()
            folded = fold(plain)
            m = re.search(r"\b" + re.escape(w), folded)
            if m:
                # índices iguais: o texto sem acentos tem o mesmo número de caracteres
                c = QTextCursor(t.document())
                start = len(fold(plain[:0])) + m.start()
                c.setPosition(start)
                end = start
                while end < len(plain) and (plain[end].isalnum() or plain[end] == "_"):
                    end += 1
                c.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
                self.focus_text(t, c)
                return True
        return False

    # ================================================================== páginas
    def add_page(self, after: int | None = None) -> None:
        if self.scene is None:
            return
        with self.scene.change("Nova página"):
            idx = self.scene.add_page(after)
        self.scroll_to_page(idx)
        self.thumb_timer.start()

    def delete_page(self, index: int) -> None:
        if self.scene is None or self.scene.page_count() <= 1:
            return
        ask = model.words(self.doc).g(
            "Apagar a página {} com os objetos e desenhos dela? O texto do documento continua (ele passa de uma página para a outra).",
            "Apagar a página {} com os objetos e desenhos dela? O texto da nota continua (ele passa de uma página para a outra).")
        if QMessageBox.question(self, "Apagar página", trf(ask, index + 1)) != QMessageBox.StandardButton.Yes:
            return
        with self.scene.change("Apagar página"):
            self.scene.delete_page(index)
        self.thumb_timer.start()

    def page_setup(self) -> None:
        dlg = dialogs.PageSetupDialog(self.doc["canvas"], self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            with self.scene.change("Tamanho da página"):
                self.doc["canvas"] = dlg.result_canvas(self.doc["canvas"])
                self.scene.apply_page_format()
                self.scene.relayout_objects()
            self.view.fit_width()

    def _pick_band_image(self):
        path, _ = QFileDialog.getOpenFileName(self, "Imagem ou PDF do cabeçalho", self._last_dir(),
                                              "Imagens ou PDF (*.png *.jpg *.jpeg *.heic *.webp *.bmp *.pdf)")
        if not path:
            return None
        p = Path(path)
        if p.suffix.lower() == ".pdf":
            digest = self._import_original(p)
            return ("pdf", digest) if self.assets.pdf_page_count(digest) else None
        digest = self._import_image(p)
        if digest:
            self.store.add_band_image(digest, p.stem)      # fica guardada para os próximos documentos
        return ("image", digest) if digest else None

    def _pick_gallery_image(self) -> str | None:
        path, _ = QFileDialog.getOpenFileName(self, "Guardar imagem para cabeçalho e rodapé", self._last_dir(),
                                              "Imagens (*.png *.jpg *.jpeg *.heic *.webp *.bmp)")
        if not path:
            return None
        p = Path(path)
        digest = self._import_image(p)
        if digest:
            self.store.add_band_image(digest, p.stem)
        return digest

    def header_footer(self, tab: int = 0) -> None:
        gallery = BandGallery(self.store, self.assets, self._pick_gallery_image)
        defaults = self.store.bands()
        dlg = dialogs.HeaderFooterDialog(self.doc["canvas"], self._pick_band_image, tab, self, gallery=gallery,
                                         defaults=defaults)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            with self.scene.change("Cabeçalho e rodapé"):
                self.doc["canvas"] = dlg.result_canvas(self.doc["canvas"])
                self.scene.apply_page_format()
            new = dlg.result_defaults()
            if new is not None:
                data = self.store.bands()
                data["header"], data["footer"] = new["header"], new["footer"]
                self.store.save_bands(data)
                self.toast(_defaults_text(new) if new["header"] or new["footer"]
                           else "Documentos novos voltam a abrir sem cabeçalho e rodapé.", 3500)
            self.scene.update()
            self.scene.update()

    def paper(self, page: int | None = None) -> None:
        idx = self.view.current_page() if page is None else page
        current = (self.doc["pages"][idx].get("paper") if idx < len(self.doc["pages"]) else None) or self.doc["canvas"].get("paper")
        dlg = dialogs.PaperDialog(current, self, self.doc["canvas"].get("gridTyping", True),
                                   model.words(self.doc).simple)
        if page is not None:
            dlg.scope.setCurrentIndex(1)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        paper, scope = dlg.value()
        with self.scene.change("Papel"):
            self.doc["canvas"]["gridTyping"] = dlg.grid_typing.isChecked()
            if scope == "note":
                self.doc["canvas"]["paper"] = paper
                for p in self.doc["pages"]:
                    p.pop("paper", None)
            else:
                pg = self.doc["pages"][idx]
                if paper is None:
                    pg["paper"] = {"kind": "plain"} if self.doc["canvas"].get("paper") else None
                    if pg["paper"] is None:
                        pg.pop("paper")
                else:
                    pg["paper"] = paper
            self.scene.apply_page_format()

    # ================================================================== nota
    def build_note_menu(self, parent) -> QMenu:
        m = QMenu(parent)
        m.aboutToShow.connect(lambda: self._fill_note_menu(m))
        return m

    def _fill_note_menu(self, m: QMenu) -> None:
        m.clear()
        if self.doc is None:
            return
        web = self.doc.get("kind") == "web"
        if web:
            m.addAction(icons.icon("plus"), "Adicionar documentos à Teia…").triggered.connect(self.add_notes_to_teia)
            a = m.addAction("Mostrar a cronologia (setas pela data de criação)")
            a.setCheckable(True)
            a.setChecked(self.show_chronology)
            a.triggered.connect(self._toggle_chrono)
            m.addSeparator()
        m.addAction(icons.icon("export"), "Exportar como PDF… (Ctrl+Shift+E)").triggered.connect(self.export_pdf)
        m.addAction(icons.icon("export"), "Exportar como PDF com senha…").triggered.connect(self.export_pdf_protected)
        m.addAction(icons.icon("pdf"), "Exportar para o Prumo PDF").triggered.connect(self.export_to_prumo)
        if not web:
            src = self.docx_source()
            if src:
                m.addAction(icons.icon("word"), f"Salvar no arquivo do Word ({Path(src['path']).name}) (Ctrl+S)").triggered.connect(self.save_docx)
            m.addAction(icons.icon("word"), "Exportar como Word (.docx)…").triggered.connect(self.export_docx)
        m.addAction(icons.icon("print"), "Imprimir… (Ctrl+P)").triggered.connect(self.print_note)
        m.addAction(icons.icon("export"), ("Exportar traços desta nota…" if model.words(self.doc).simple else "Exportar traços deste documento…")).triggered.connect(self.export_ink)
        m.addSeparator()
        m.addAction(icons.icon("link"), model.words(self.doc).g("Citado em…", "Citada em…")).triggered.connect(self.cited_by)
        if not web:
            m.addAction(icons.icon("teia"), model.words(self.doc).g("Criar Teia com este documento", "Criar Teia com esta nota")).triggered.connect(lambda: self.teiaRequested.emit([self.doc["id"]]))
        move = m.addMenu(icons.icon("folder"), "Mover para")
        self.window.fill_move_menu(move, [self.doc["id"]])
        m.addAction(icons.icon("copy"), model.words(self.doc).g("Duplicar o documento", "Duplicar a nota")).triggered.connect(self.duplicate_note)
        m.addSeparator()
        m.addAction(icons.icon("page-size"), "Tamanho da página e margens…").triggered.connect(self.page_setup)
        m.addSeparator()
        m.addAction(icons.icon("trash", theme.DANGER), "Apagar (vai para a Lixeira)").triggered.connect(self.trash_note)

    def _toggle_chrono(self, on: bool) -> None:
        self.show_chronology = on
        if self.scene:
            self.scene.update()

    def add_notes_to_teia(self) -> None:
        present = {it.data_state.get("documentID") for it in self.scene.items_by_id.values() if isinstance(it, items_mod.NoteRefItem)}
        notes = [n for n in self.store.notes(kind="note") if n.id not in present]
        if not notes:
            self.toast("Todos os documentos já estão nesta Teia.")
            return
        dlg = dialogs.NotePicker(notes, "Adicionar documentos à Teia", multi=True, previews=self.window.thumbs.small, parent=self,
                                 ok_text="Adicionar")
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.chosen():
            self.add_note_cards(dlg.chosen())

    def add_note_cards(self, ids: list[str]) -> None:
        sc = self.scene
        w, h = 190.0, 240.0
        with sc.change("Adicionar documentos"):
            for doc_id in ids:
                page_id, x, y, _ = self._place(w, h, page=0)
                state = {"id": model.new_id(), "kind": "noteRef", "documentID": doc_id, "pageID": page_id,
                         "frame": {"x": x, "y": y, "width": w, "height": h}, "z": sc.next_z()}
                sc.add_block(state)
        sc.update()

    def cited_by(self) -> None:
        self.save_now()
        notes = self.store.cited_by(self.doc["id"])
        if not notes:
            QMessageBox.information(self, model.words(self.doc).g("Citado em", "Citada em"), model.words(self.doc).g("Nenhum documento, nota ou Teia aponta para este documento.",
                                                                                                   "Nenhum documento, nota ou Teia aponta para esta nota."))
            return
        dlg = dialogs.NotePicker(notes, model.words(self.doc).g("Citado em", "Citada em"), previews=self.window.thumbs.small, parent=self, ok_text="Abrir")
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.chosen():
            self.open_note(dlg.chosen()[0])

    def duplicate_note(self) -> None:
        self.save_now()
        doc = copy.deepcopy(self.scene.serialize())
        new_id = model.new_id()
        old_first = doc["pages"][0]["id"]
        doc["id"] = new_id
        doc["pages"][0]["id"] = new_id
        for b in doc["blocks"]:
            if b.get("pageID") in (None, old_first):
                b["pageID"] = new_id
        for s in doc["strokes"]:
            if s.get("pageID") in (None, old_first):
                s["pageID"] = new_id
        doc["title"] = f"{doc['title']} (cópia)"
        doc["createdAt"] = doc["updatedAt"] = model.now_iso()
        doc["revision"] = 0
        info = self.store.info(self.doc["id"])
        self.store.create(doc, folder_id=info.folder_id if info else None)
        self.window.refresh()
        self.openRequested.emit(new_id)

    def export_ink(self) -> None:
        """0.6.4, como no iPhone: os traços desenhados (pontos de cada traço, por página) num JSON, no mesmo formato
        do Got It! para iPhone e iPad ("Exportar traços"). Serve para conferir o reconhecimento de formas e de escrita.
        O Windows não guarda o tempo de cada ponto: vai 0."""
        import json
        import platform
        from PySide6.QtWidgets import QFileDialog, QMessageBox
        self.save_now()
        doc = self.scene.serialize()
        pages = {p["id"]: i + 1 for i, p in enumerate(doc.get("pages") or [])}
        strokes = []
        for s in doc.get("strokes") or []:
            pts = [[round(float(p[0]), 1), round(float(p[1]), 1), 0] for p in s.get("points") or [] if len(p) >= 2]
            if pts:
                strokes.append({"kind": "marca-texto" if s.get("tool") == "highlighter" else "tinta",
                                "page": pages.get(s.get("pageID"), 1), "points": pts})
        if not strokes:
            QMessageBox.information(self, "Exportar traços", model.words(self.doc).g("Este documento não tem traços desenhados.", "Esta nota não tem traços desenhados."))
            return
        name = "".join(c if c.isalnum() else "-" for c in self.doc.get("title") or "documento").strip("-") or "documento"
        path, _ = QFileDialog.getSaveFileName(self, "Exportar traços", str(Path.home() / f"GotIt-tracos-{name}.json"), "JSON (*.json)")
        if not path:
            return
        import core
        out = {"app": f"{core.APP_NAME} {core.APP_VERSION}", "device": f"{platform.machine()}, Windows {platform.version()}",
               "exportedAt": model.now_iso(), "strokes": strokes}
        Path(path).write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
        self.toast(f"Traços exportados ({len(strokes)}).")

    def trash_note(self) -> None:
        doc_id = self.doc["id"]
        self.save_now()
        self.close_document()
        self.store.trash(doc_id)
        self.trashed.emit(doc_id)

    # ------------------------------------------------------------------ exportar
    def _paint_pages(self, painter: QPainter, page_rect_px: QRectF, new_page) -> None:
        sc = self.scene
        selected = sc.selectedItems()
        for it in selected:
            it.setSelected(False)
        focus = sc.focusItem()
        sc.setFocusItem(None)
        sc.exporting = True
        try:
            for i in range(sc.page_count()):
                if i:
                    new_page()
                sc.render(painter, page_rect_px, sc.page_rect(i))
        finally:
            sc.exporting = False
            for it in selected:
                it.setSelected(True)
            if focus is not None:
                sc.setFocusItem(focus)

    def export_pdf(self) -> None:
        if self.scene is None:
            return
        name = re.sub(r'[\\/:*?"<>|]', "-", self.doc.get("title") or model.words(self.doc).Noun) + ".pdf"
        dest, _ = QFileDialog.getSaveFileName(self, "Exportar como PDF", str(Path(self._last_dir()) / name), "PDF (*.pdf)")
        if not dest:
            return
        self.export_pdf_to(dest)
        self.toast("PDF exportado.")

    def export_pdf_protected(self) -> None:
        """0.6.3: o PDF sai cifrado (AES-256, o padrão de PDF, como o "Proteger com senha" do Prumo PDF) com
        uma senha que a pessoa escolhe e combina com quem recebe. O PDF é feito e cifrado na memória: nenhuma
        cópia sem senha passa pelo disco. O Got It! não guarda a senha nem oferece copiá-la."""
        if self.scene is None:
            return
        import pdfsenha
        import pdfsenha_ui
        w = model.words(self.doc)
        password = pdfsenha_ui.ask(self, w.simple)
        if not password:
            return
        title = self.doc.get("title") or w.Noun
        name = trf("{} (com senha).pdf", re.sub(r'[\\/:*?"<>|]', "-", title))
        dest, _ = QFileDialog.getSaveFileName(self, "Exportar como PDF com senha", str(Path(self._last_dir()) / name),
                                              "PDF (*.pdf)")
        if not dest:
            return
        if not dest.lower().endswith(".pdf"):
            dest += ".pdf"
        try:
            pdfsenha.write(dest, self.export_pdf_bytes(), password)
        except Exception as exc:  # noqa: BLE001 - mostra o erro em vez de fechar o app
            QMessageBox.warning(self, "PDF com senha", f"Não foi possível exportar o PDF com senha: {exc}")
            return
        self._write_zone(dest)
        self._remember_dir(dest)
        self.toast("PDF com senha exportado. Mande a senha por outro canal, não junto com o PDF.", 5000)

    def export_to_prumo(self) -> None:
        """A nota em PDF, aberta no Prumo PDF para trabalhar lá. Sem o Prumo instalado, a página
        dele na Microsoft Store.

        0.5.0: com o cofre ligado e o Prumo conectado (Ajustes › Segurança › Conectar ao Prumo PDF), o PDF é
        feito na memória e sai cifrado para o cofre do Prumo (exchange_ui.send_pdf); o Windows abre o envio
        pelo tipo de arquivo, o que serve também para o Prumo da Microsoft Store. Com o cofre e sem a conexão,
        o Got It! pergunta antes de deixar um PDF às claras em Documentos."""
        if self.scene is None:
            return
        import exchange_ui
        if self.store.sealed:
            if exchange_ui.partner(self.window) is None:
                box = QMessageBox(self)
                box.setWindowTitle("Exportar para o Prumo PDF")
                w = model.words(self.doc)
                box.setText(w.g("O cofre do Got It! ainda não está conectado ao do Prumo PDF. Conectados, o documento vai "
                                "cifrado; sem a conexão, o PDF fica em Documentos como um arquivo comum, sem proteção.",
                                "O cofre do Got It! ainda não está conectado ao do Prumo PDF. Conectados, a nota vai "
                                "cifrada; sem a conexão, o PDF fica em Documentos como um arquivo comum, sem proteção."))
                box.addButton("Cancelar", QMessageBox.ButtonRole.RejectRole)
                plain = box.addButton("Exportar sem cifra", QMessageBox.ButtonRole.DestructiveRole)
                link = box.addButton("Conectar ao Prumo PDF…", QMessageBox.ButtonRole.AcceptRole)
                box.setDefaultButton(link)
                box.exec()
                if box.clickedButton() is link:
                    if not exchange_ui.connect(self.window, self):
                        return
                elif box.clickedButton() is not plain:      # Cancelar ou fechar
                    return
            if exchange_ui.partner(self.window) is not None:
                self.save_now()
                title = self.doc.get("title") or model.words(self.doc).Noun
                try:
                    exchange_ui.send_pdf(self.window, self.export_pdf_bytes(), f"{title}.pdf")
                except Exception as exc:  # noqa: BLE001 - mostra o erro em vez de fechar o app
                    QMessageBox.warning(self, "Prumo PDF", model.words(self.doc).g(trf("Não foi possível mandar o documento ao Prumo PDF: {}", tr(str(exc))),
                                                                                trf("Não foi possível mandar a nota ao Prumo PDF: {}", tr(str(exc)))))
                    return
                self.toast(model.words(self.doc).g("Documento mandado ao Prumo PDF, cifrado para o cofre dele.",
                                                   "Nota mandada ao Prumo PDF, cifrada para o cofre dele."), 4500)
                return
        import prumo
        exe = prumo.find()
        if exe is None:
            self.toast("O Prumo PDF não está instalado neste computador: abrindo a página dele na Microsoft Store.", 4500)
            prumo.open_store()
            return
        self.save_now()
        dest = prumo.pdf_path(self.doc.get("title") or model.words(self.doc).Noun)
        self.export_pdf_to(str(dest))
        if prumo.open_pdf(exe, str(dest)):
            self.toast(f"Abrindo no Prumo PDF… O PDF ficou em Documentos › {dest.parent.name}, como um arquivo "
                       "comum, sem a proteção do Got It!.", 6000)
        else:
            QMessageBox.warning(self, "Prumo PDF", f"Não consegui abrir o Prumo PDF. O PDF foi salvo em:\n{dest}")

    def export_pdf_bytes(self) -> bytes:
        """A nota em PDF, só na memória (0.5.0: para o envio cifrado ao Prumo)."""
        from PySide6.QtCore import QBuffer, QIODevice
        buf = QBuffer()
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        self.export_pdf_to(buf)
        buf.close()
        return bytes(buf.data())

    def export_pdf_to(self, dest) -> None:
        """`dest`: caminho do arquivo ou um QIODevice aberto para gravar."""
        sc = self.scene
        writer = QPdfWriter(dest)
        writer.setResolution(300)
        writer.setTitle(self.doc.get("title") or model.words(self.doc).Noun)
        writer.setCreator("Got It! para Windows")
        size = QPageSize(QSizeF(sc.page_w, sc.page_h), QPageSize.Unit.Point, "", QPageSize.SizeMatchPolicy.ExactMatch)
        writer.setPageLayout(QPageLayout(size, QPageLayout.Orientation.Portrait, QMarginsF(0, 0, 0, 0)))
        painter = QPainter(writer)
        rect = QRectF(0, 0, writer.width(), writer.height())
        self._paint_pages(painter, rect, writer.newPage)
        painter.end()
        if isinstance(dest, (str, Path)):
            self._write_zone(dest)

    def _write_zone(self, dest) -> None:
        """A marca "baixado da internet" mais forte das mídias do documento vai para o PDF exportado."""
        import winzone
        sc = self.scene
        used = set(model.asset_hashes(self.doc))           # o documento salvo e o que está na tela agora
        used |= {it.data_state.get(k) for it in sc.items_by_id.values() for k in ("asset", "poster", "original")}
        winzone.write_zone(dest, winzone.strongest(self.store.zone(d) for d in used if d))

    # ------------------------------------------------------------------ Word (.docx)
    def docx_source(self) -> dict | None:
        src = (self.doc or {}).get("source") or {}
        return src if src.get("kind") == "docx" and docx_target_ok(src.get("path")) else None

    def export_docx(self) -> None:
        if self.scene is None or self.doc.get("kind") == "web":
            return
        src = self.docx_source()
        base = Path(src["path"]).parent if src else Path(self._last_dir())
        name = re.sub(r'[\\/:*?"<>|]', "-", self.doc.get("title") or model.words(self.doc).Noun) + ".docx"
        dest, _ = QFileDialog.getSaveFileName(self, "Exportar como Word", str(base / name), "Documento do Word (*.docx)")
        if not dest:
            return
        if not dest.lower().endswith(".docx"):
            dest += ".docx"
        if self.write_docx_to(dest):
            self._remember_dir(dest)
            self.toast("Documento do Word exportado.")

    def save_docx(self, confirm: bool = True) -> None:
        """Grava a nota de volta no .docx de onde ela veio. Antes da 1ª vez, guarda uma cópia do
        original ("nome (original).docx") e avisa o que o Got It! não traz do Word."""
        src = self.docx_source()
        if self.scene is None or not src:
            return
        path = Path(src["path"])
        if not path.parent.exists():
            QMessageBox.information(self, "Word", "A pasta do arquivo do Word não existe mais. Use Exportar como Word.")
            self.export_docx()
            return
        if not src.get("savedOnce") and confirm:
            import docx_io
            lost = [docx_io.LOSS_TEXT[k] for k in src.get("losses") or [] if k in docx_io.LOSS_TEXT]
            text = model.words(self.doc).g(
                trf("O documento vai substituir o conteúdo de “{}”, em:\n{}\n\nAntes, guardo uma cópia do arquivo como “{} (original).docx”, na mesma pasta.",
                    raw(path.name), raw(str(path)), raw(path.stem)),
                trf("A nota vai substituir o conteúdo de “{}”, em:\n{}\n\nAntes, guardo uma cópia do arquivo como “{} (original).docx”, na mesma pasta.",
                    raw(path.name), raw(str(path)), raw(path.stem)))
            if lost:
                text += "\n\n" + tr("O arquivo tinha coisas que o Got It! não traz do Word e que não vão voltar:") + "\n• " + "\n• ".join(tr(x) for x in lost)
            box = QMessageBox(QMessageBox.Icon.Question, "Salvar no arquivo do Word", text, parent=self)
            ok = box.addButton("Salvar", QMessageBox.ButtonRole.AcceptRole)
            other = box.addButton("Salvar como…", QMessageBox.ButtonRole.ActionRole)
            box.addButton("Cancelar", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() is other:
                self.export_docx()
                return
            if box.clickedButton() is not ok:
                return
        elif path.exists() and confirm:
            st = path.stat()
            if abs(st.st_mtime - float(src.get("mtime") or 0)) > 1 or st.st_size != src.get("size"):
                answer = QMessageBox.question(
                    self, "Salvar no arquivo do Word",
                    model.words(self.doc).g(
                        trf("“{}” foi mudado fora do Got It! depois que o documento foi salvo nele. Substituir mesmo assim?", raw(path.name)),
                        trf("“{}” foi mudado fora do Got It! depois que a nota foi salva nele. Substituir mesmo assim?", raw(path.name))))
                if answer != QMessageBox.StandardButton.Yes:
                    return
        if not docx_target_ok(str(path)):              # mudou desde a abertura (virou pasta ou ligação)
            QMessageBox.information(self, "Word", "Não posso gravar neste arquivo. Use Exportar como Word.")
            return
        if path.exists() and not src.get("savedOnce"):
            backup = path.with_name(f"{path.stem} (original).docx")
            n = 2
            while backup.exists():
                backup = path.with_name(f"{path.stem} (original {n}).docx")
                n += 1
            try:
                import shutil
                shutil.copy2(path, backup)
            except OSError as e:
                QMessageBox.warning(self, "Word", f"Não consegui guardar a cópia do original ({e}). Nada foi mudado.")
                return
        if not self.write_docx_to(str(path)):
            return
        st = path.stat()
        src.update({"savedOnce": True, "mtime": st.st_mtime, "size": st.st_size})
        self.doc["source"] = src
        self.dirty = True
        self.save_now()
        self.toast(f"Salvo em {path.name}.")

    def write_docx_to(self, dest: str) -> bool:
        import docx_io
        self.save_now()
        try:
            objects = self.docx_objects()
            family = self.settings.value("defaultFont", theme.default_text_family())
            size = float(self.settings.value("defaultFontSize", 12))
            note = copy.deepcopy(self.scene.serialize())
            docx_io.write_docx(note, dest, self.assets, objects, default_font=(family, size))
            import winzone
            used = set(model.asset_hashes(note))
            winzone.write_zone(dest, winzone.strongest(self.store.zone(d) for d in used if d))   # G12
        except PermissionError:
            QMessageBox.warning(self, "Word", f"Não consegui gravar “{Path(dest).name}”: o arquivo está aberto em "
                                              "outro programa (feche-o no Word) ou a pasta não permite gravar.")
            return False
        except Exception as e:  # noqa: BLE001 — o erro vai para o registro e a pessoa é avisada
            import traceback
            traceback.print_exc()
            QMessageBox.warning(self, "Word", f"Não consegui gravar o documento do Word: {e}")
            return False
        return True

    def docx_objects(self) -> list:
        """Objetos soltos (e a tinta de cada página) como imagens presas à página, para o Word."""
        import docx_io
        import grouping
        import wrap
        sc = self.scene
        tops = [it for it in sc.items() if it.parentItem() is None]
        selected = sc.selectedItems()
        for it in selected:
            it.setSelected(False)
        focus = sc.focusItem()
        sc.setFocusItem(None)
        visible = {it: it.isVisible() for it in tops}
        out = []

        def area(it) -> QRectF:
            # o retângulo do objeto (o boundingRect inclui folga para alças e sombra)
            try:
                r = it.mapRectToScene(it.rect()) if callable(getattr(it, "rect", None)) else it.mapRectToScene(it.shape().boundingRect())
            except Exception:
                r = it.sceneBoundingRect()
            return r.adjusted(-3, -3, 3, 3)

        def shot(targets, rect: QRectF, name: str, wraps: bool) -> None:
            page = max(0, min(sc.page_count() - 1, sc.page_at_y(rect.center().y())))
            pr = sc.page_rect(page)
            rect = rect.intersected(QRectF(pr.left() - pr.width(), pr.top(), pr.width() * 3, pr.height())) or rect
            if rect.width() < 1 or rect.height() < 1:
                return
            scale = min(3.0, 3000 / max(rect.width(), rect.height()))
            img = QImage(max(1, int(rect.width() * scale)), max(1, int(rect.height() * scale)),
                         QImage.Format.Format_ARGB32_Premultiplied)
            img.fill(Qt.GlobalColor.transparent)
            for it in tops:
                it.setVisible(it in targets)
            p = QPainter(img)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            sc.render(p, QRectF(0, 0, img.width(), img.height()), rect)
            p.end()
            out.append(docx_io.FloatingObject(page, rect.left() - pr.left(), rect.top() - pr.top(), rect.width(),
                                              rect.height(), docx_io._png(img), wraps, name))

        sc.exporting = True
        brush = sc.backgroundBrush()
        sc.setBackgroundBrush(Qt.BrushStyle.NoBrush)        # fundo transparente (sem a cor da mesa)
        try:
            groups: dict[str, list] = {}
            for it in sorted(sc.items_by_id.values(), key=lambda i: i.zValue()):
                if it.parentItem() is not None:
                    continue
                gid = grouping.group_of(it)
                if gid:
                    groups.setdefault(gid, []).append(it)
                    continue
                st = it.data_state
                kind = st.get("kind")
                wraps = st.get("wrap", kind != "text") and kind not in wrap.NO_WRAP_KINDS
                shot({it}, area(it), {"image": "Imagem", "sticky": "Post-it", "text": "Caixa de texto"}.get(kind, "Objeto"), wraps)
            for members in groups.values():
                rect = QRectF()
                for it in members:
                    rect = rect.united(area(it))
                shot(set(members), rect, "Grupo", False)
            # tinta e conexões: uma imagem por página
            loose = [st for st in sc.strokes_by_id.values() if st.parentItem() is None]
            loose += [c for c in sc.connectors.values() if c.parentItem() is None]
            by_page: dict[int, list] = {}
            for it in loose:
                by_page.setdefault(sc.page_at_y(it.sceneBoundingRect().center().y()), []).append(it)
            for page, members in by_page.items():
                rect = QRectF()
                for it in members:
                    rect = rect.united(area(it))
                shot(set(members), rect, "Desenho", False)
        finally:
            for it, vis in visible.items():
                it.setVisible(vis)
            sc.setBackgroundBrush(brush)
            sc.exporting = False
            for it in selected:
                it.setSelected(True)
            if focus is not None:
                sc.setFocusItem(focus)
        return out

    def print_note(self) -> None:
        if self.scene is None:
            return
        try:
            from PySide6.QtPrintSupport import QPrintDialog, QPrinter
        except ImportError:
            self.toast("A impressão não está disponível neste computador.")
            return
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        printer.setDocName(self.doc.get("title") or model.words(self.doc).Noun)
        sc = self.scene
        printer.setPageSize(QPageSize(QSizeF(sc.page_w, sc.page_h), QPageSize.Unit.Point))
        dlg = QPrintDialog(printer, self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        painter = QPainter(printer)
        rect = QRectF(printer.pageRect(QPrinter.Unit.DevicePixel))
        rect.moveTo(0, 0)
        self._paint_pages(painter, rect, printer.newPage)
        painter.end()

    # ------------------------------------------------------------------ assistente
    def insert_plain_text(self, text: str, title: str | None = None) -> None:
        """Insere texto (resposta do assistente, transcrição) no fim do texto da nota."""
        story = self.scene.story
        c = QTextCursor(story.document())
        c.movePosition(QTextCursor.MoveOperation.End)
        c.beginEditBlock()
        if story.document().toPlainText().strip():
            c.insertBlock()
        if title:
            bold = QTextCharFormat()
            bold.setFontWeight(QFont.Weight.Bold)
            c.insertText(title, bold)
            c.insertBlock()
            c.setCharFormat(QTextCharFormat())
        c.insertText(text)
        c.endEditBlock()
        self.focus_text(story, c)
        self.content_changed()

    def insert_transcript(self, audio_item, text: str) -> None:
        """Transcrição num bloco próprio ao lado do áudio: direita, esquerda, abaixo ou acima."""
        sc = self.scene
        w, h = 300.0, 180.0
        a = QRectF(audio_item.pos(), QSizeF(audio_item.w, audio_item.h))
        page = sc.page_at_y(a.center().y())
        top = page * sc.page_h
        candidates = [QPointF(a.right() + 12, a.top()), QPointF(a.left() - 12 - w, a.top()),
                      QPointF(a.left(), a.bottom() + 12), QPointF(a.left(), a.top() - 12 - h)]
        occupied = [QRectF(x, y + top, ww, hh) for x, y, ww, hh in self._occupied(page)]
        spot = None
        for p in candidates:
            r = QRectF(p, QSizeF(w, h))
            if r.left() >= 0 and r.right() <= sc.page_w and r.top() >= top and r.bottom() <= top + sc.page_h \
                    and not any(r.intersects(o) for o in occupied if o != a):
                spot = p
                break
        spot = spot or candidates[2]
        state = {"id": model.new_id(), "kind": "transcript", "pageID": sc.page_id_at(page),
                 "frame": {"x": spot.x(), "y": spot.y() - top, "width": w, "height": h}, "z": sc.next_z(),
                 "text": text, "html": "", "fontSize": 11.0, "foreground": "#1F2933"}
        with sc.change("Transcrição"):
            item = sc.add_block(state)
        need = item.text.document().size().height() + item.header + 14
        if need > h:
            item.resize_to(w, min(need, 600))
        self.content_changed()


def _defaults_text(d: dict) -> str:
    if d.get("header") and d.get("footer"):
        return "Todo documento novo já abre com este cabeçalho e este rodapé."
    return "Todo documento novo já abre com este cabeçalho." if d.get("header") else "Todo documento novo já abre com este rodapé."


class BandGallery:
    """A galeria de cabeçalhos e rodapés vista pela janela (guardada no banco, cifrada com o cofre)."""

    def __init__(self, store, assets, pick_file):
        self.store, self.assets, self.pick_file = store, assets, pick_file

    def items(self) -> list[dict]:
        return self.store.bands()["gallery"]

    def name_of(self, digest: str | None) -> str | None:
        return next((g["name"] for g in self.items() if g["digest"] == digest), None)

    def thumb(self, digest: str | None):
        return self.assets.image(digest, 360) if digest else None

    def add_file(self) -> str | None:
        return self.pick_file()

    def rename(self, item_id: str, name: str) -> None:
        data = self.store.bands()
        for g in data["gallery"]:
            if g["id"] == item_id:
                g["name"] = name[:80]
        self.store.save_bands(data)

    def remove(self, item_id: str) -> None:
        data = self.store.bands()
        data["gallery"] = [g for g in data["gallery"] if g["id"] != item_id]
        self.store.save_bands(data)
