"""Versão 0.4.1: abrir, editar e gravar documentos do Word (.docx), lidos no leitor isolado."""

import zipfile
from pathlib import Path

import pytest
from PySide6.QtCore import QPointF, QUrl
from PySide6.QtGui import QImage, QColor, QTextCursor, QTextDocument, QTextListFormat

import docx_io
import model
from conftest import pump

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def make_docx(folder: Path) -> Path:
    """Um .docx com o que o Got It! precisa trazer: estilos, listas, tabela mesclada, imagem,
    link, marca-texto, tarefas, cabeçalho e número de página."""
    import docx
    from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_COLOR_INDEX
    from docx.oxml import OxmlElement
    from docx.shared import Cm, Pt, RGBColor
    img = QImage(120, 60, QImage.Format.Format_RGB32)
    img.fill(QColor("#2255CC"))
    png = folder / "azul.png"
    img.save(str(png))
    d = docx.Document()
    s = d.sections[0]
    s.page_width, s.page_height = Cm(21), Cm(29.7)
    s.left_margin = s.right_margin = Cm(3)
    s.top_margin = s.bottom_margin = Cm(2.5)
    d.add_heading("Petição inicial", 1)
    p = d.add_paragraph()
    r = p.add_run("Negrito ")
    r.bold = True
    r = p.add_run("itálico vermelho")
    r.italic = True
    r.font.color.rgb = RGBColor(0xC0, 0, 0)
    r = p.add_run(" marcado")
    r.font.highlight_color = WD_COLOR_INDEX.YELLOW
    r = p.add_run(" Times 14")
    r.font.name = "Times New Roman"
    r.font.size = Pt(14)
    p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    p.paragraph_format.first_line_indent = Cm(1.25)
    d.add_paragraph("primeiro item", style="List Number")
    d.add_paragraph("segundo item", style="List Number")
    d.add_paragraph("bala", style="List Bullet")
    d.add_paragraph("☑ tarefa feita")
    d.add_paragraph("☐ tarefa aberta")
    t = d.add_table(rows=3, cols=3)
    t.style = "Table Grid"
    for i in range(3):
        for j in range(3):
            t.cell(i, j).text = f"c{i}{j}"
    t.cell(0, 0).merge(t.cell(0, 1))
    d.add_paragraph().add_run().add_picture(str(png), width=Cm(4))
    # link
    from docx.opc.constants import RELATIONSHIP_TYPE as RT
    p = d.add_paragraph("Veja ")
    rid = p.part.relate_to("https://colorsoftware.com.br", RT.HYPERLINK, is_external=True)
    link = OxmlElement("w:hyperlink")
    link.set("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id", rid)
    run = OxmlElement("w:r")
    text = OxmlElement("w:t")
    text.text = "o site"
    run.append(text)
    link.append(run)
    p._p.append(link)
    d.add_paragraph("Citação final", style="Quote")
    # rodapé com o número da página (campo PAGE)
    fp = s.footer.paragraphs[0]
    fp.alignment = WD_ALIGN_PARAGRAPH.CENTER
    for kind in ("begin", None, "separate", "text", "end"):
        r = fp.add_run()
        if kind in ("begin", "separate", "end"):
            fc = OxmlElement("w:fldChar")
            fc.set(f"{W}fldCharType", kind)
            r._r.append(fc)
        elif kind is None:
            it = OxmlElement("w:instrText")
            it.text = " PAGE "
            r._r.append(it)
        else:
            r.add_text("1")
    s.header.paragraphs[0].text = "Escritório Teste"
    path = folder / "peticao.docx"
    d.save(str(path))
    return path


def _open(window, qapp, path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    shown = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: shown.append(a))
    window.open_docx(str(path))
    pump(qapp, 150)
    return window.editor, shown


def test_open_docx_as_note(window, qapp, tmp_path, monkeypatch):
    path = make_docx(tmp_path)
    ed, shown = _open(window, qapp, path, monkeypatch)
    doc = ed.doc
    assert doc["title"] == "peticao"
    assert doc["source"]["kind"] == "docx" and Path(doc["source"]["path"]) == path.resolve()
    assert abs(doc["canvas"]["size"]["width"] - 595.3) < 1 and abs(doc["canvas"]["margins"]["left"] - 85.04) < 1
    assert doc["canvas"]["header"]["text"] == "Escritório Teste"
    assert doc["canvas"]["pageNumbers"]["position"] == "footer"
    assert doc["canvas"]["pageNumbers"]["alignment"] == "center"
    qd = ed.scene.story.document()
    text = qd.toPlainText()
    for piece in ("Petição inicial", "Negrito itálico vermelho marcado Times 14", "primeiro item", "c22",
                  "Veja o site", "Citação final"):
        assert piece in text
    assert "☑" not in text and "☐" not in text            # viraram caixinhas da lista de tarefas
    blocks = {}
    b = qd.begin()
    while b.isValid():
        blocks.setdefault(b.text(), b)
        b = b.next()
    assert blocks["Petição inicial"].blockFormat().headingLevel() == 1
    n1, n2 = blocks["primeiro item"].textList(), blocks["segundo item"].textList()
    assert n1 is not None and n1.format().style() == QTextListFormat.Style.ListDecimal
    assert n1.itemNumber(blocks["segundo item"]) == 1      # a mesma lista: 1, 2
    assert blocks["bala"].textList().format().style() == QTextListFormat.Style.ListDisc
    from PySide6.QtGui import QTextBlockFormat
    assert blocks["tarefa feita"].blockFormat().marker() == QTextBlockFormat.MarkerType.Checked
    assert blocks["tarefa aberta"].blockFormat().marker() == QTextBlockFormat.MarkerType.Unchecked
    # formatação das letras
    c = QTextCursor(qd)
    c.setPosition(blocks["Negrito itálico vermelho marcado Times 14"].position() + 10)
    cf = c.charFormat()
    assert cf.fontItalic() and cf.foreground().color().name().lower() == "#c00000"
    c.setPosition(blocks["Negrito itálico vermelho marcado Times 14"].position() + 27)
    assert c.charFormat().background().color().name().lower() == "#ffff00"
    # imagem no texto: está na biblioteca, carregada no documento e conta como mídia usada
    html = ed.scene.serialize()["story"]["html"]
    hashes = docx_io.story_assets(html)
    assert len(hashes) == 1
    h = next(iter(hashes))
    assert window.store.asset_path(h) is not None
    assert h in model.asset_hashes(ed.scene.serialize())
    img = qd.resource(QTextDocument.ResourceType.ImageResource, QUrl("gotit-asset:" + h))
    assert isinstance(img, QImage) and not img.isNull()
    # link
    c.setPosition(blocks["Veja o site"].position() + 6)
    assert c.charFormat().anchorHref() == "https://colorsoftware.com.br"
    assert shown == []                                      # nada ficou de fora


def test_reopen_keeps_images(window, qapp, tmp_path, monkeypatch):
    path = make_docx(tmp_path)
    ed, _ = _open(window, qapp, path, monkeypatch)
    doc_id = ed.doc["id"]
    ed.dirty = True
    ed.save_now()
    window.new_note()
    pump(qapp, 80)
    window.open_note(doc_id)
    pump(qapp, 80)
    qd = window.editor.scene.story.document()
    h = next(iter(docx_io.story_assets(window.editor.scene.serialize()["story"]["html"])))
    img = qd.resource(QTextDocument.ResourceType.ImageResource, QUrl("gotit-asset:" + h))
    assert isinstance(img, QImage) and not img.isNull()


def test_open_same_file_again_offers_the_note(window, qapp, tmp_path, monkeypatch):
    path = make_docx(tmp_path)
    ed, _ = _open(window, qapp, path, monkeypatch)
    assert [n.id for n in window.store.notes_from_file(str(path.resolve()))] == [ed.doc["id"]]


def _xml(path: Path, name: str = "word/document.xml") -> str:
    with zipfile.ZipFile(path) as z:
        return z.read(name).decode("utf-8")


def test_export_docx_round_trip(window, qapp, tmp_path, monkeypatch):
    path = make_docx(tmp_path)
    ed, _ = _open(window, qapp, path, monkeypatch)
    sc = ed.scene
    ed.insert_sticky("#FFE066", at=QPointF(300, 500))
    ed.stop_all_editing()
    pump(qapp, 80)
    out = tmp_path / "saida.docx"
    assert ed.write_docx_to(str(out))
    xml = _xml(out)
    assert "Petição inicial" in xml and "c22" in xml
    assert xml.count("<wp:anchor") == 1                    # o post-it, preso à página
    assert xml.count("<wp:inline") == 1                    # a imagem do texto
    assert 'w:val="Heading1"' in xml
    assert "<w:numPr>" in xml and "w:gridSpan" in xml
    assert "☑" in xml and "☐" in xml
    rels = _xml(out, "word/_rels/document.xml.rels")
    assert "https://colorsoftware.com.br" in rels
    footer = "".join(_xml(out, n) for n in zipfile.ZipFile(out).namelist() if n.startswith("word/footer"))
    assert "PAGE" in footer
    header = "".join(_xml(out, n) for n in zipfile.ZipFile(out).namelist() if n.startswith("word/header"))
    assert "Escritório Teste" in header
    # numeração própria por lista: o 2º item continua o 1º
    import docx
    d = docx.Document(str(out))
    nums = [p._p.pPr.numPr.numId.val for p in d.paragraphs if p._p.pPr is not None and p._p.pPr.numPr is not None]
    assert len(nums) == 3 and nums[0] == nums[1] != nums[2]
    # e abre de novo no Got It! com o mesmo texto
    again = docx_io.read_docx(out, window.store, window.assets)
    t1 = [line for line in sc.story.document().toPlainText().split("\n") if line.strip()]
    t2 = [line for line in again.doc["story"]["text"].split("\n") if line.strip()]
    assert t1 == t2
    # o post-it volta como imagem solta, na mesma página e no mesmo lugar
    sticky = [b for b in sc.items_by_id.values() if b.kind == "sticky"][0].data_state
    imgs = [b for b in again.doc["blocks"] if b["kind"] == "image"]
    assert len(imgs) == 1
    pages = [p["id"] for p in again.doc["pages"]]
    assert pages.index(imgs[0]["pageID"]) == sc.page_index_of(sticky.get("pageID"))
    assert abs(imgs[0]["frame"]["x"] - sticky["frame"]["x"]) < 12 and abs(imgs[0]["frame"]["y"] - sticky["frame"]["y"]) < 12
    sc.clearSelection()


def test_save_back_keeps_original_copy(window, qapp, tmp_path, monkeypatch):
    path = make_docx(tmp_path)
    before = path.read_bytes()
    ed, _ = _open(window, qapp, path, monkeypatch)
    c = QTextCursor(ed.scene.story.document())
    c.movePosition(QTextCursor.MoveOperation.End)
    c.insertText(" Acrescentado no Got It.")
    ed.dirty = True
    ed.save_docx(confirm=False)
    backup = tmp_path / "peticao (original).docx"
    assert backup.read_bytes() == before
    assert "Acrescentado no Got It." in _xml(path)
    assert ed.doc["source"]["savedOnce"]
    # a 2ª vez não faz outra cópia
    ed.save_docx(confirm=False)
    assert not (tmp_path / "peticao (original 2).docx").exists()


def test_losses_are_reported(window, qapp, tmp_path, monkeypatch):
    import docx
    d = docx.Document()
    p = d.add_paragraph("Texto ")
    ins = p._p.makeelement(f"{W}ins", {f"{W}id": "1", f"{W}author": "A"})
    r = p._p.makeelement(f"{W}r", {})
    t = p._p.makeelement(f"{W}t", {})
    t.text = "inserido"
    r.append(t)
    ins.append(r)
    p._p.append(ins)
    path = tmp_path / "revisado.docx"
    d.save(str(path))
    res = docx_io.read_docx(path, window.store, window.assets)
    assert "Texto inserido" in res.doc["story"]["text"]
    assert any("controle de alterações" in x for x in res.losses)


def test_bad_file_is_refused_politely(window, qapp, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    bad = tmp_path / "quebrado.docx"
    bad.write_bytes(b"isto nao e um docx")
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warned.append(a))
    before = len(window.store.notes())
    window.open_docx(str(bad))
    assert warned and len(window.store.notes()) == before


@pytest.mark.parametrize("style", [QTextListFormat.Style.ListLowerAlpha, QTextListFormat.Style.ListUpperRoman])
def test_list_styles_survive(window, qapp, tmp_path, style):
    qd = QTextDocument()
    c = QTextCursor(qd)
    fmt = QTextListFormat()
    fmt.setStyle(style)
    c.createList(fmt)
    c.insertText("um")
    c.insertBlock()
    c.insertText("dois")
    note = model.new_document("Lista")
    note["story"] = {"html": qd.toHtml(), "text": qd.toPlainText()}
    out = tmp_path / "lista.docx"
    docx_io.write_docx(note, out, None)
    back = docx_io.read_docx(out, window.store, window.assets)
    rq = QTextDocument()
    rq.setHtml(back.doc["story"]["html"])
    assert rq.begin().textList().format().style() == style


def test_heading_keeps_its_size_after_reopening(window, qapp):
    """O Qt aumentava a letra de todo título ao reler o HTML (<h2> de 19 pt aparecia com 13,5 pt)."""
    import textfmt
    qd = QTextDocument()
    qd.setHtml('<h1><span style="font-size:14pt">Um</span></h1><h2><span style="font-size:19pt">Dois</span></h2>')
    assert textfmt.fix_heading_sizes(qd) == 2
    b = qd.begin()
    assert b.begin().fragment().charFormat().font().pointSizeF() == 14
    assert b.next().begin().fragment().charFormat().font().pointSizeF() == 19


def test_docx_is_parsed_in_the_reader_and_answers_are_checked(window, qapp, tmp_path, monkeypatch):
    """O .docx é aberto pelo leitor isolado; uma resposta fora do combinado é recusada."""
    import sandbox
    path = make_docx(tmp_path)
    calls = []
    real = sandbox.worker

    class Spy:
        def __init__(self, inner):
            self.inner = inner

        def call(self, op, *a, **k):
            calls.append(op)
            return self.inner.call(op, *a, **k)

    monkeypatch.setattr(sandbox, "worker", lambda name="batch": Spy(real(name)))
    res = docx_io.read_docx(path, window.store, window.assets)
    assert calls[0] == "docx" and calls.count("image") == 1      # a imagem também foi redesenhada lá
    assert "Petição inicial" in res.doc["story"]["text"]

    class Liar:
        def call(self, op, *a, **k):
            return {"ok": True, "model": {"body": [{"t": "p", "c": [["img", 99, 1, 1]]}]}, "images": []}, []

    monkeypatch.setattr(sandbox, "worker", lambda name="batch": Liar())
    with pytest.raises(docx_io.BadModel):
        docx_io.read_docx(path, window.store, window.assets)


def test_zip_bomb_is_refused():
    import io
    import docx_parse
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", "<a/>")
        z.writestr("big.bin", b"\0" * (docx_parse.MAX_UNZIPPED + 1))
    with pytest.raises(ValueError):
        docx_parse.parse(buf.getvalue())


def test_safehtml_keeps_only_library_images():
    import safehtml
    good = "gotit-asset:" + "a" * 64
    out = safehtml.clean(f'<p>x<img src="{good}" width="10" height="20" onerror="y"/>'
                         '<img src="file:///C:/x.png"/><img src="gotit-asset:../x"/></p>')
    assert out.count("<img") == 1 and good in out and "onerror" not in out and "file:" not in out
