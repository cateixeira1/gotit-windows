"""
0.6.4: numeração das páginas, cabeçalho e rodapé no PDF com o tamanho da tela.

Relato de 15/12/2026: um PDF exportado (com senha) e aberto no Prumo PDF mostrava a numeração das páginas muito
maior do que no Got It!. A causa era do Got It!: a fonte em pontos posta direto no QPainter era medida na resolução
do aparelho (QPdfWriter a 300 dpi), e o texto das notas na da tela. Numeração de 11 pt saía com ~46 pt no PDF.
"""

import io

import pdfplumber
from PySide6.QtCore import QBuffer, QIODevice, QRectF
from PySide6.QtGui import QFont, QPainter, QPdfWriter

from conftest import pump


def _sizes(data: bytes) -> dict[str, float]:
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        return {w["text"]: w["size"] for w in pdf.pages[0].extract_words(extra_attrs=["size"])}


def test_page_numbers_header_and_body_keep_screen_proportions(window, qapp):
    window.new_note()
    pump(qapp, 80)
    ed = window.editor
    with ed.scene.change("Cabeçalho"):
        ed.doc["canvas"]["header"] = {"text": "CABECALHO", "alignment": "center", "height": 30, "fontSize": 10}
        ed.doc["canvas"]["pageNumbers"] = {"position": "footer", "alignment": "center", "format": "n", "start": 1,
                                           "size": 11}
        ed.scene.apply_page_format()
    ed.scene.story.textCursor().insertText("corpo")
    pump(qapp, 50)
    sizes = _sizes(ed.export_pdf_bytes())
    body = sizes["corpo"]                       # texto de 12 pt da nota, medido como na tela
    # na tela, 11 pt e 10 pt ficam na mesma proporção do texto de 12 pt da nota
    assert abs(sizes["1"] / body - 11 / 12) < 0.08, sizes
    assert abs(sizes["CABECALHO"] / body - 10 / 12) < 0.08, sizes


def test_on_device_keeps_screen_size_on_any_resolution(qapp):
    import theme
    f = QFont("DejaVu Sans")
    f.setPointSizeF(11)
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    writer = QPdfWriter(buf)
    writer.setResolution(300)
    p = QPainter(writer)
    try:
        g = theme.on_device(f, p)
        assert abs(g.pointSizeF() - 11 * theme.screen_dpi() / 300) < 0.01
        p.setFont(g)
        p.drawText(QRectF(0, 0, 2000, 400), "x")
    finally:
        p.end()
    assert theme.on_device(f, None).pointSizeF() == 11       # sem aparelho: como está
