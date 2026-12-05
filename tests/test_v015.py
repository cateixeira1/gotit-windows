"""Versão 0.1.5: cursor e posição (página nova, tabela, desfazer), texto que contorna objetos,
arrastar trecho/tabela, marca-texto com a cor escolhida, post-it que ajusta a letra, agrupar,
guia azul da régua e ícone arredondado. Eventos de mouse e teclado de verdade."""

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage, QMouseEvent, QTextCursor
from PySide6.QtTest import QTest

import textfmt
import wrap
from conftest import pump


def open_new(window, qapp):
    window.resize(1400, 950)
    window.new_note()
    pump(qapp, 80)
    return window.editor


def drag(qapp, ed, p0, p1, steps=6, button=Qt.MouseButton.LeftButton):
    v, vp = ed.view, ed.view.viewport()
    QTest.mousePress(vp, button, Qt.KeyboardModifier.NoModifier, v.mapFromScene(p0))
    for i in range(1, steps + 1):
        q = v.mapFromScene(p0 + (p1 - p0) * i / steps)
        qapp.sendEvent(vp, QMouseEvent(QEvent.Type.MouseMove, QPointF(q), QPointF(vp.mapToGlobal(q)),
                                       Qt.MouseButton.NoButton, button, Qt.KeyboardModifier.NoModifier))
    QTest.mouseRelease(vp, button, Qt.KeyboardModifier.NoModifier, v.mapFromScene(p1))
    pump(qapp, 30)


def text_point(story, pos):
    doc = story.document()
    blk = doc.findBlock(pos)
    line = blk.layout().lineForTextPosition(pos - blk.position())
    br = doc.documentLayout().blockBoundingRect(blk)
    return story.mapToScene(QPointF(br.left() + line.cursorToX(pos - blk.position())[0], br.top() + line.y() + line.height() / 2))


def test_new_page_click_stays_and_table_lands_there(window, qapp, monkeypatch):
    ed = open_new(window, qapp)
    sc, st, v = ed.scene, ed.scene.story, ed.view
    QTextCursor(st.document()).insertText("Primeiro parágrafo. " * 12)
    ed.add_page()
    ed.scroll_to_page(1)
    pump(qapp, 40)
    sb = v.verticalScrollBar()
    before = sb.value()
    QTest.mouseClick(v.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     v.mapFromScene(QPointF(200, sc.page_h + 200)))
    pump(qapp, 30)
    assert sb.value() == before and st.pending is not None           # não saltou para a página de cima
    import dialogs
    from PySide6.QtWidgets import QDialog

    class FakeDlg:
        def __init__(self, *a):
            class V:
                def __init__(self, n): self.n = n
                def value(self): return self.n
            class W:
                def setCurrentIndex(self, i): pass
                def currentData(self): return "story"
            self.rows, self.cols, self.where = V(2), V(3), W()
        def exec(self): return QDialog.DialogCode.Accepted
    monkeypatch.setattr(dialogs, "TableDialog", FakeDlg)
    ed.insert_table()
    pump(qapp, 30)
    t = st.textCursor().currentTable()
    top = st.mapToScene(st.document().documentLayout().frameBoundingRect(t).topLeft()).y()
    assert sc.page_h < top < sc.page_h * 2                            # a tabela ficou na página nova
    # clique numa célula vazia, longe da esquerda: só põe o cursor (colunas não mudam)
    lay = st.document().documentLayout()
    def width(c):
        return lay.blockBoundingRect(t.cellAt(0, c).firstCursorPosition().block()).width()
    w0 = [width(c) for c in range(3)]
    cell = st.mapRectToScene(lay.blockBoundingRect(t.cellAt(1, 2).firstCursorPosition().block()))
    QTest.mouseClick(v.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     v.mapFromScene(QPointF(cell.right() - 4, cell.center().y())))
    QTest.keyClicks(v.viewport(), "abc")
    pump(qapp, 20)
    assert t.cellAt(1, 2).firstCursorPosition().block().text() == "abc"
    assert [round(width(c)) for c in range(3)] == [round(x) for x in w0]
    # desfazer não leva a tela para a página de cima
    s = sb.value()
    ed.undo()
    pump(qapp, 20)
    assert abs(sb.value() - s) < 40


def test_text_wraps_around_objects_and_is_not_saved(window, qapp):
    ed = open_new(window, qapp)
    sc, st, v = ed.scene, ed.scene.story, ed.view
    m = sc._text_margins
    ed.insert_sticky("#FFE066", at=QPointF(m["left"] + 100, 260))
    ed.stop_all_editing()
    sc.clearSelection()
    sk = [b for b in sc.items_by_id.values() if b.kind == "sticky"][0]
    r = sk.mapRectToScene(sk.rect())
    QTest.mouseClick(v.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     v.mapFromScene(QPointF(r.right() + 14, r.top() + 8)))
    QTest.keyClicks(v.viewport(), "Texto ao lado do post-it que continua por baixo dele. " * 12)
    pump(qapp, 400)
    doc = st.document()
    block = st.textCursor().block()
    br = doc.documentLayout().blockBoundingRect(block)
    xs = [br.left() + block.layout().lineAt(i).x() for i in range(block.layout().lineCount())]
    ys = [br.top() + block.layout().lineAt(i).y() for i in range(block.layout().lineCount())]
    beside = [x for x, y in zip(xs, ys) if y < r.bottom() - 5]
    below = [x for x, y in zip(xs, ys) if y > r.bottom() + 5]
    assert beside and min(beside) >= r.right()                           # ao lado: depois do post-it
    assert below and abs(min(below) - m["left"]) < 1                     # abaixo: volta à margem
    assert block.blockFormat().leftMargin() == 0                         # seta de baixo da régua na margem
    saved = sc.serialize()["story"]
    assert "-qt-table-type: frame" not in saved["html"] and wrap.wrap_frames(doc)
    # o objeto saiu de perto: o texto volta à margem
    sk.setPos(sk.pos() + QPointF(0, 600))
    ed.content_changed()
    pump(qapp, 400)
    block = st.textCursor().block()
    doc.documentLayout().blockBoundingRect(block)          # (diagramação preguiçosa do Qt: força)
    assert not wrap.wrap_frames(doc) and block.layout().lineAt(1).x() < 1


def test_drag_selection_and_table_to_top_layer(window, qapp):
    ed = open_new(window, qapp)
    sc, st, v = ed.scene, ed.scene.story, ed.view
    QTextCursor(st.document()).insertText("Primeira frase. Segunda frase arrastada. Terceira.")
    doc = st.document()
    a, b = doc.toPlainText().index("Segunda"), doc.toPlainText().index(" Terceira")
    c = QTextCursor(doc)
    c.setPosition(a)
    c.setPosition(b, QTextCursor.MoveMode.KeepAnchor)
    st.setTextCursor(c)
    sc.setFocusItem(st)
    p0 = text_point(st, a + 4)
    # (0.1.6) solto em cima de um objeto vira caixa por cima; numa área livre volta para o texto
    ed.insert_sticky("#FFE066", at=p0 + QPointF(0, 220))
    ed.stop_all_editing()
    sc.clearSelection()
    st.setTextCursor(c)
    sc.setFocusItem(st)
    drag(qapp, ed, p0, p0 + QPointF(40, 260))
    boxes = [x for x in sc.items_by_id.values() if x.kind == "text"]
    assert doc.toPlainText() == "Primeira frase. Terceira."
    assert boxes and boxes[0].text.document().toPlainText() == "Segunda frase arrastada."
    assert boxes[0].zValue() > st.zValue() and not boxes[0].data_state.get("wrap")
    ed.undo()                                                            # um passo só
    assert "Segunda" in doc.toPlainText() and not [x for x in sc.items_by_id.values() if x.kind == "text"]
    # tabela no texto: arrastar pela borda de fora vira tabela solta; clicar edita; arrastar move
    # (0.2.1: dentro das células, arrastar seleciona o texto; ver test_v021)
    c = QTextCursor(doc)
    c.movePosition(QTextCursor.MoveOperation.End)
    c.insertBlock()
    st.setTextCursor(c)
    textfmt.insert_table(st, 2, 2)
    t = st.textCursor().currentTable()
    fr = doc.documentLayout().frameBoundingRect(t)
    p = st.mapToScene(QPointF(fr.right() - 2, fr.center().y()))
    drag(qapp, ed, p, p + QPointF(30, 300))
    tables = [x for x in sc.items_by_id.values() if x.kind == "table"]
    assert len(tables) == 1 and st.document().rootFrame().childFrames() == [] or \
        all(wrap.is_wrap_frame(f) for f in st.document().rootFrame().childFrames())
    tb = tables[0]
    cp = tb.mapToScene(QPointF(tb.w * 0.75, tb.h * 0.75))
    QTest.mouseClick(v.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, v.mapFromScene(cp))
    pump(qapp, 20)
    assert tb.editing
    x0 = tb.x()
    tt = textfmt.tables_in(tb.text.document())[0]
    er = tb.text.document().documentLayout().frameBoundingRect(tt)
    cp = tb.text.mapToScene(QPointF(er.left() + er.width() * 0.3, er.top() + 2))   # borda de fora: alça
    drag(qapp, ed, cp, cp + QPointF(90, 30))
    assert abs(tb.x() - x0 - 90) < 2


def test_chosen_highlight_color_drives_right_drag(window, qapp, monkeypatch):
    ed = open_new(window, qapp)
    st = ed.scene.story
    QTextCursor(st.document()).insertText("Destacar com a cor escolhida no menu.")
    ed.scene.setFocusItem(st)
    monkeypatch.setattr(ed, "text_context_menu", lambda *a, **k: None)
    import theme
    color = theme.HIGHLIGHTS[2][1]
    ed.pick_highlight(color)                        # escolher sem seleção não destaca nada
    c = QTextCursor(st.document())
    c.setPosition(3)
    assert c.charFormat().background().style() == Qt.BrushStyle.NoBrush
    drag(qapp, ed, text_point(st, 0), text_point(st, 8), button=Qt.MouseButton.RightButton)
    c.setPosition(4)
    assert c.charFormat().background().color().name().lower() == color.lower()
    acts = [a for a in ed.bar.highlight.menu().actions() if a.isCheckable()]
    ed.bar.highlight.menu().aboutToShow.emit()
    assert [a.isChecked() for a in acts].count(True) == 1


def test_sticky_paste_shrinks_only_when_needed(window, qapp):
    ed = open_new(window, qapp)
    sc, v = ed.scene, ed.view
    for text, should_shrink in (("Curto.", False), ("Texto longo colado no post-it. " * 9, True)):
        ed.insert_sticky("#FFE066")
        sk = [b for b in sc.items_by_id.values() if b.kind == "sticky"][-1]
        size0 = sk.text.document().defaultFont().pointSizeF()
        QGuiApplication.clipboard().setText(text)
        QTest.keyClick(v.viewport(), Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
        pump(qapp, 30)
        d = sk.text.document()
        assert d.toPlainText() == text
        assert d.size().height() <= sk.text_rect().height() + 0.5
        assert (d.defaultFont().pointSizeF() < size0) == should_shrink
        ed.stop_all_editing()


def test_group_moves_and_scales_together(window, qapp):
    ed = open_new(window, qapp)
    sc, v = ed.scene, ed.view
    ed.insert_sticky("#FFE066", at=QPointF(250, 300))
    ed.stop_all_editing()
    img = QImage(200, 150, QImage.Format.Format_RGB32)
    img.fill(QColor("steelblue"))
    ed.insert_qimage(img, at=QPointF(470, 320))
    a, b = list(sc.items_by_id.values())
    sc.clearSelection()
    a.setSelected(True)
    b.setSelected(True)
    QTest.keyClick(v.viewport(), Qt.Key.Key_G, Qt.KeyboardModifier.ControlModifier)
    sc.clearSelection()
    QTest.mouseClick(v.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     v.mapFromScene(b.mapToScene(QPointF(40, 40))))
    pump(qapp, 20)
    assert a.isSelected() and b.isSelected() and sc.group_frame.isVisible()
    ax = a.x()
    drag(qapp, ed, b.mapToScene(QPointF(50, 50)), b.mapToScene(QPointF(50, 50)) + QPointF(40, 0))
    assert abs(a.x() - ax - 40) < 1
    r, aw = sc.group_frame.r, a.w
    drag(qapp, ed, r.bottomRight(), r.bottomRight() + QPointF(r.width() / 2, 0))
    assert abs(a.w / aw - 1.5) < 0.02
    ed.undo()
    assert abs(a.w - aw) < 0.5
    ed.ungroup_selection()
    assert not a.data_state.get("group")


def test_ruler_guide_and_round_icon(window, qapp):
    ed = open_new(window, qapp)
    st = ed.scene.story
    QTextCursor(st.document()).insertText("Régua")
    ed.scene.setFocusItem(st)
    ed.bar.ruler.setChecked(True)
    pump(qapp, 250)
    ru = ed.ruler
    o = ru.geo["origin"]
    from PySide6.QtCore import QPoint
    start = QPoint(int(round(ru._px(o))), ru.height() - 4)
    QTest.mousePress(ru, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
    end = start + QPoint(60, 0)
    qapp.sendEvent(ru, QMouseEvent(QEvent.Type.MouseMove, QPointF(end), QPointF(ru.mapToGlobal(end)),
                                   Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
    guide = ru._guide
    assert guide is not None and guide.scene() is ed.scene
    line = guide.line()
    assert abs(line.x1() - line.x2()) < 0.01 and line.y2() > line.y1()
    assert abs(line.y2() % ed.scene.page_h) < 1                         # vai até o pé da página
    QTest.mouseRelease(ru, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, end)
    assert ru._guide is None
    import core
    from PIL import Image
    ico = Image.open(core.asset_path("GotIt.ico"))
    ico.size = (256, 256)
    im = ico.convert("RGBA")
    assert im.getpixel((8, 8))[3] == 0 and im.getpixel((128, 128))[3] == 255   # cantos transparentes
