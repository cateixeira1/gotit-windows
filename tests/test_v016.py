"""Versão 0.1.6: cor do marca-texto no painel, nomes dos modelos, copiar/colar sem quadros
fantasmas, primeira letra fora do quadro do contorno, trecho arrastado que volta para o texto,
desfazer com contorno, barra centralizada, graus de inclinação e tracejado com traços iguais."""

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QGuiApplication, QTextCursor, QTextFrameFormat
from PySide6.QtTest import QTest

import items
import models
import theme
import wrap
from conftest import pump
from test_v015 import drag, open_new, text_point


def _beside_sticky(ed, qapp, text="Texto ao lado do post-it que continua por baixo dele. " * 8):
    sc, st, v = ed.scene, ed.scene.story, ed.view
    m = sc._text_margins
    ed.insert_sticky("#FFE066", at=QPointF(m["left"] + 10, 200))
    ed.stop_all_editing()
    sc.clearSelection()
    sk = [b for b in sc.items_by_id.values() if b.kind == "sticky"][0]
    r = sk.mapRectToScene(sk.rect())
    QTest.mouseClick(v.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     v.mapFromScene(QPointF(r.right() + 14, r.top() + 8)))
    QTest.keyClicks(v.viewport(), text)
    pump(qapp, 400)
    return sk, r


def _first_text_block(doc):
    b = doc.begin()
    while b.isValid() and not b.text().strip():
        b = b.next()
    return b


def test_panel_highlight_color_drives_right_drag(window, qapp, monkeypatch):
    ed = open_new(window, qapp)
    st = ed.scene.story
    QTextCursor(st.document()).insertText("Destacar com a cor do painel da direita.")
    ed.scene.setFocusItem(st)
    monkeypatch.setattr(ed, "text_context_menu", lambda *a, **k: None)
    color = theme.HIGHLIGHTS[3][1]
    ed.tools.hl_buttons[color].click()                   # o painel "Destacar"
    assert ed.last_highlight == color and ed.tools.hl_buttons[color].isChecked()
    assert [b.isChecked() for b in ed.tools.hl_buttons.values()].count(True) == 1
    drag(qapp, ed, text_point(st, 0), text_point(st, 8), button=Qt.MouseButton.RightButton)
    c = QTextCursor(st.document())
    c.setPosition(4)
    assert c.charFormat().background().color().name().lower() == color.lower()


def test_model_names_say_google():
    assert "da Google" in models.ASSISTANT.title and "Gemma 4 E2B" in models.ASSISTANT.title
    assert "da Google" in models.SEMANTIC.title and "EmbeddingGemma" in models.SEMANTIC.title


def test_first_letter_and_copy_paste_beside_object(window, qapp):
    ed = open_new(window, qapp)
    sc, st, v = ed.scene, ed.scene.story, ed.view
    sk, r = _beside_sticky(ed, qapp)
    doc = st.document()
    for fr in wrap.wrap_frames(doc):                     # nada escrito dentro do quadro do contorno
        c = QTextCursor(doc)
        c.setPosition(fr.firstPosition())
        c.setPosition(fr.lastPosition(), QTextCursor.MoveMode.KeepAnchor)
        assert not c.selectedText().strip()
    b = _first_text_block(doc)
    assert b.text().startswith("Texto ao lado")
    lay = b.layout()
    assert abs(lay.lineAt(0).x() - lay.lineAt(1).x()) < 1        # a primeira linha não sai torta
    # copiar tudo e colar: sem quadro flutuante novo (o espaço vazio que não saía)
    QTest.keyClick(v.viewport(), Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    QTest.keyClick(v.viewport(), Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
    assert "float" not in QGuiApplication.clipboard().mimeData().html()
    c = st.textCursor()
    c.movePosition(QTextCursor.MoveOperation.End)
    st.setTextCursor(c)
    QTest.keyClick(v.viewport(), Qt.Key.Key_Return)
    QTest.keyClick(v.viewport(), Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
    pump(qapp, 400)
    assert not wrap.loose_floats(doc) and len(wrap.wrap_frames(doc)) == 1
    assert wrap.plain_without(doc).count("Texto ao lado do post-it") == 16


def test_old_ghost_frames_are_cleaned_on_open(window, qapp):
    ed = open_new(window, qapp)
    st = ed.scene.story
    doc = st.document()
    c = QTextCursor(doc)
    c.insertText("Antes.")
    c.insertBlock()
    ff = QTextFrameFormat()
    ff.setPosition(QTextFrameFormat.Position.FloatLeft)
    ff.setWidth(300)
    ff.setHeight(200)
    c.insertFrame(ff)
    c.insertText("Q")                                    # texto que tinha caído no quadro
    assert wrap.loose_floats(doc)
    html = doc.toHtml()
    from PySide6.QtGui import QTextDocument
    fresh = QTextDocument()
    fresh.setHtml(html)
    assert wrap.loose_floats(fresh)
    wrap.clean_floats(fresh)
    assert not wrap.loose_floats(fresh) and "Q" in fresh.toPlainText() and "Antes." in fresh.toPlainText()


def test_lifted_text_goes_back_to_the_text_layer(window, qapp):
    ed = open_new(window, qapp)
    sc, st, v = ed.scene, ed.scene.story, ed.view
    sk, r = _beside_sticky(ed, qapp)
    doc = st.document()
    # tudo selecionado e solto em cima do post-it: caixa por cima, sem pedaços no texto
    QTest.keyClick(v.viewport(), Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    p0 = text_point(st, doc.toPlainText().index("Texto") + 10)
    drag(qapp, ed, p0, r.center())
    pump(qapp, 300)
    boxes = [b for b in sc.items_by_id.values() if b.kind == "text"]
    assert len(boxes) == 1 and boxes[0].data_state.get("lifted")
    assert not wrap.plain_without(doc).strip()
    assert boxes[0].text.document().toPlainText().startswith("Texto ao lado")   # sem linhas vazias antes
    # a caixa solta numa área livre da folha: volta para o texto, contornando o post-it
    b = boxes[0]
    ed.stop_all_editing()
    sc.clearSelection()
    drag(qapp, ed, b.mapToScene(b.rect().center()), QPointF(r.right() + 200, r.top() + 40))
    pump(qapp, 300)
    assert not [x for x in sc.items_by_id.values() if x.kind == "text"]
    blk = _first_text_block(doc)
    assert blk.text().startswith("Texto ao lado")
    br = doc.documentLayout().blockBoundingRect(blk)
    assert br.left() + blk.layout().lineAt(0).x() >= st.mapRectFromScene(r).right()
    assert ed.history.undo_label() == "Mover texto"
    ed.undo()                                            # um passo: a caixa volta, o texto não
    pump(qapp, 100)
    assert [x.kind for x in sc.items_by_id.values()].count("text") == 1
    assert not wrap.plain_without(doc).strip()


def test_drop_on_blank_page_area_stays_in_text(window, qapp):
    ed = open_new(window, qapp)
    sc, st = ed.scene, ed.scene.story
    QTextCursor(st.document()).insertText("Primeira frase. Segunda frase movida. Terceira.")
    doc = st.document()
    a, b = doc.toPlainText().index("Segunda"), doc.toPlainText().index(" Terceira")
    c = QTextCursor(doc)
    c.setPosition(a)
    c.setPosition(b, QTextCursor.MoveMode.KeepAnchor)
    st.setTextCursor(c)
    sc.setFocusItem(st)
    p0 = text_point(st, a + 4)
    drag(qapp, ed, p0, p0 + QPointF(30, 300))
    assert not [x for x in sc.items_by_id.values() if x.kind == "text"]
    plain = doc.toPlainText()
    assert plain.startswith("Primeira frase. Terceira.") and plain.rstrip().endswith("Segunda frase movida.")
    assert st.textCursor().selectedText() == "Segunda frase movida."
    ed.undo()
    assert doc.toPlainText() == "Primeira frase. Segunda frase movida. Terceira."


def test_bar_is_centered_over_the_page(window, qapp):
    ed = open_new(window, qapp)
    window.toggle_sidebar()
    pump(qapp, 200)
    bar = ed.bar
    row0 = [bar.undo, bar.highlight]
    left = bar.undo.mapTo(bar, bar.undo.rect().topLeft()).x()
    right = bar.highlight.mapTo(bar, bar.highlight.rect().topRight()).x()
    center = ed.bar_center()
    title_right = bar.title.mapTo(bar, bar.title.rect().topRight()).x()
    if left > title_right + 20:                          # coube centralizada (a tela do CI é estreita)
        assert abs((left + right) / 2 - center) < 30
    window.toggle_sidebar()
    pump(qapp, 100)
    assert row0[0].isVisible()


def test_dashes_fit_the_line_exactly():
    for length, width in ((97, 3), (203, 2), (512, 1.5), (640, 4)):
        d, g = items.dash_pattern("dashed", length / width)
        n = round((length / width + g) / (d + g))
        assert abs(n * d + (n - 1) * g - length / width) < 1e-6          # termina com um traço inteiro
        dot, gap = items.dash_pattern("dotted", length / width)
        steps = (length / width) / (dot + gap)
        assert abs(steps - round(steps)) < 1e-6                          # o último ponto cai na ponta
    d, g = items.dash_pattern("dashed", 500, closed=True)
    per = 500 / (d + g)
    assert abs(per - round(per)) < 1e-6                                  # a volta fecha certinho


def test_degrees_for_lines_and_objects(window, qapp, monkeypatch):
    ed = open_new(window, qapp)
    sc = ed.scene
    ed.insert_sticky("#FFE066", at=QPointF(200, 300))
    ed.stop_all_editing()
    sk = [b for b in sc.items_by_id.values() if b.kind == "sticky"][0]
    from PySide6.QtWidgets import QInputDialog
    monkeypatch.setattr(QInputDialog, "getDouble", staticmethod(lambda *a, **k: (37.0, True)))
    sc.clearSelection()
    sk.setSelected(True)
    ed.ask_angle(sk)
    assert abs(sk.rotation() - 37) < 0.01
    ed.undo()
    assert abs(sk.rotation()) < 0.01
    line = sc.add_block({"id": "l1", "kind": "line", "pageID": sc.page_id_at(0), "z": sc.next_z(),
                         "frame": {"x": 100, "y": 500, "width": 200, "height": 1}, "points": [[0, 0], [200, 0]]})
    length = (line.p2 - line.p1).manhattanLength()
    monkeypatch.setattr(QInputDialog, "getDouble", staticmethod(lambda *a, **k: (30.0, True)))
    sc.clearSelection()
    line.setSelected(True)
    ed.ask_angle(line)
    assert abs(items.line_angle(line.p1, line.p2) - 30) < 0.1
    from PySide6.QtCore import QLineF
    assert abs(QLineF(line.p1, line.p2).length() - length) < 0.5
