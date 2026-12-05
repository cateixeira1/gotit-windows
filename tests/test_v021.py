"""Versão 0.2.1: tabela colada de outro programa vira tabela do Got It! (com bordas e células) e o texto
dentro de uma tabela se seleciona arrastando, como no Word; a tabela se move pela borda de fora ou
selecionando o texto e arrastando a seleção. Eventos de mouse de verdade."""

from PySide6.QtCore import QMimeData, QPointF
from PySide6.QtGui import QGuiApplication, QTextCursor

import textfmt
from conftest import pump
from test_v015 import drag, open_new, text_point

WORD_TABLE = """<html><head><style>td { border: solid windowtext 1.0pt; padding: 0cm 5.4pt; }</style></head>
<body><table class=MsoTableGrid border=0 cellspacing=0 cellpadding=0 style='border-collapse:collapse;border:none'>
<tr><td width=200 valign=top><p class=MsoNormal>Nome</p></td><td width=200><p class=MsoNormal>Prazo</p></td></tr>
<tr><td><p class=MsoNormal>Contestação</p></td><td><p class=MsoNormal>15 dias</p></td></tr>
<tr><td><p class=MsoNormal>Apelação</p></td><td><p class=MsoNormal>15 dias</p></td></tr>
</table></body></html>"""


def paste(ed, qapp, html=None, text=None):
    md = QMimeData()
    if html:
        md.setHtml(html)
    if text:
        md.setText(text)
    QGuiApplication.clipboard().setMimeData(md)
    pump(qapp, 20)
    st = ed.scene.story
    ed.scene.setFocusItem(st)
    ed.paste_text(st)
    pump(qapp, 40)


def test_pasted_word_table_becomes_real_table(window, qapp):
    ed = open_new(window, qapp)
    paste(ed, qapp, html=WORD_TABLE, text="Nome\tPrazo\nContestação\t15 dias\nApelação\t15 dias")
    tables = textfmt.tables_in(ed.scene.story.document())
    assert len(tables) == 1
    t = tables[0]
    assert (t.rows(), t.columns()) == (3, 2)
    assert t.cellAt(1, 0).firstCursorPosition().block().text() == "Contestação"
    assert t.cellAt(2, 1).firstCursorPosition().block().text() == "15 dias"
    assert t.format().border() == 1                    # com linhas, e não texto solto


def test_pasted_spreadsheet_text_becomes_table(window, qapp):
    ed = open_new(window, qapp)
    paste(ed, qapp, text="A\tB\tC\n1\t2\t3\n")
    t = textfmt.tables_in(ed.scene.story.document())[0]
    assert (t.rows(), t.columns()) == (3 - 1, 3)
    assert t.cellAt(1, 2).firstCursorPosition().block().text() == "3"
    # texto comum com uma tabulação só numa linha continua texto
    ed2 = ed
    st = ed2.scene.story
    before = len(textfmt.tables_in(st.document()))
    paste(ed2, qapp, text="uma linha\tcom tab")
    assert len(textfmt.tables_in(st.document())) == before


def test_drag_inside_table_selects_text_then_moves_selection(window, qapp):
    ed = open_new(window, qapp)
    sc, st = ed.scene, ed.scene.story
    paste(ed, qapp, html=WORD_TABLE)
    doc = st.document()
    t = textfmt.tables_in(doc)[0]
    a = t.cellAt(0, 0).firstCursorPosition().position()
    b = t.cellAt(2, 1).lastCursorPosition().position()
    p0, p1 = text_point(st, a + 1), text_point(st, b)
    drag(qapp, ed, p0, p1)
    c = st.textCursor()
    assert c.hasSelection()                                          # selecionou, não moveu
    assert textfmt.tables_in(doc) and not [x for x in sc.items_by_id.values() if x.kind in ("table", "text")]
    # agora arrastar a seleção leva o trecho (com a tabela) para o ponto onde foi solto (0.1.6: numa área
    # livre da folha ele volta para o texto ali; sobre um objeto, vira caixa por cima)
    QTextCursor(doc).insertText("Linha antes.\n" * 1)
    top0 = doc.documentLayout().frameBoundingRect(textfmt.tables_in(doc)[0]).top()
    t = textfmt.tables_in(doc)[0]
    mid = text_point(st, t.cellAt(1, 0).firstCursorPosition().position() + 3)
    c = QTextCursor(doc)
    c.setPosition(t.cellAt(0, 0).firstCursorPosition().position())
    c.setPosition(t.cellAt(2, 1).lastCursorPosition().position(), QTextCursor.MoveMode.KeepAnchor)
    st.setTextCursor(c)
    drag(qapp, ed, mid, mid + QPointF(0, 320))
    tables = textfmt.tables_in(doc) + [x for x in sc.items_by_id.values() if x.kind in ("table", "text")]
    assert len(tables) == 1
    if textfmt.tables_in(doc):
        assert doc.documentLayout().frameBoundingRect(textfmt.tables_in(doc)[0]).top() > top0 + 100
