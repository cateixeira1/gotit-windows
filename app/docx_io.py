"""Word (.docx): abrir um arquivo do Word como nota e gravar a nota em .docx.

Abrir (``read_docx``), em três passos, como pede o plano de segurança (G02):

1. o leitor isolado (``sandbox_worker``, operação "docx", código em ``docx_parse``) abre o ZIP e o XML
   e devolve um modelo simples em JSON, com a formatação já resolvida, e as imagens como bytes;
2. cada imagem volta ao leitor isolado como qualquer imagem recebida (``reader.clean_image``) e só os
   pixels são gravados pela janela (PNG/JPEG), na biblioteca de mídias (cifrada, com o cofre);
3. a janela confere o modelo (tipos, tamanhos, limites) e monta o texto da nota com a API do Qt
   (nenhum HTML vindo do arquivo é lido).

Vem do Word: letras (fonte, tamanho, negrito, itálico, sublinhado, tachado, cor, marca-texto,
sobrescrito/subscrito), links da web e de e-mail, parágrafos (alinhamento, recuos, espaços, entre
linhas, tabulações, quebra de página), Título, Subtítulo, Título 1 e 2, Citação, listas (marcadores,
números, letras, romanos) e de tarefas (☐ ☑), tabelas (mescladas, larguras, fundo), imagens no texto
(andam com ele) e soltas (viram imagens soltas da nota, no mesmo lugar), página, cabeçalho, rodapé e
número de página. Notas de rodapé vão para o fim, em "Notas". O resto é avisado (``LOSS_TEXT``).

Gravar (``write_docx``) faz o caminho de volta com o python-docx; os objetos soltos da nota (formas,
post-its, caixas, imagens soltas, tinta) vão como imagens presas à página, no mesmo lugar.

As imagens do texto ficam na biblioteca e são citadas no HTML do Qt como ``gotit-asset:<sha256>``
(``attach_images`` as carrega no documento ao abrir a nota; ``safehtml.clean`` só deixa passar essas).
"""

from __future__ import annotations

import copy
import io
import re
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QUrl, Qt
from PySide6.QtGui import (QBrush, QColor, QFont, QImage, QTextBlockFormat, QTextCharFormat, QTextCursor,
                           QTextDocument, QTextFormat, QTextFrameFormat, QTextImageFormat, QTextLength,
                           QTextListFormat, QTextOption, QTextTableFormat)

import model

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
WP = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"

ASSET_SCHEME = "gotit-asset:"
ASSET_RE = re.compile(r"gotit-asset:([0-9a-f]{64})")
EMU_PER_PT = 12700
CHECK_OFF, CHECK_ON = "☐", "☑"
DOCX_TIMEOUT = 120.0

# cores do marca-texto do Word (w:highlight)
HIGHLIGHTS = {
    "yellow": "#FFFF00", "green": "#00FF00", "cyan": "#00FFFF", "magenta": "#FF00FF", "blue": "#0000FF",
    "red": "#FF0000", "darkBlue": "#000080", "darkCyan": "#008080", "darkGreen": "#008000",
    "darkMagenta": "#800080", "darkRed": "#800000", "darkYellow": "#808000", "darkGray": "#808080",
    "lightGray": "#C0C0C0", "black": "#000000", "white": "#FFFFFF",
}
HEADING_LEVEL = {"title": 1, "subtitle": 2, "heading1": 1, "heading2": 2}
EXPORT_STYLES = {"title": "Title", "subtitle": "Subtitle", "heading1": "Heading 1", "heading2": "Heading 2",
                 "quote": "Quote"}
LIST_STYLES = {
    "decimal": QTextListFormat.Style.ListDecimal, "decimalZero": QTextListFormat.Style.ListDecimal,
    "lowerLetter": QTextListFormat.Style.ListLowerAlpha, "upperLetter": QTextListFormat.Style.ListUpperAlpha,
    "lowerRoman": QTextListFormat.Style.ListLowerRoman, "upperRoman": QTextListFormat.Style.ListUpperRoman,
}
LOSS_TEXT = {
    "comments": "comentários",
    "revisions": "controle de alterações (as alterações aparecem já aceitas)",
    "math": "equações (ficaram como texto)",
    "textboxes": "caixas de texto e formas do Word (o texto delas ficou no parágrafo)",
    "charts": "gráficos e SmartArt",
    "objects": "objetos incorporados (planilhas, arquivos)",
    "floating": "posição de algumas imagens soltas (ficaram no meio do texto)",
    "footnotes": "notas de rodapé (foram para o fim, em “Notas”)",
    "sections": "seções com tamanho de página diferente (o documento usa o da última)",
    "columns": "colunas de texto",
    "images": "imagens em formatos que o Got It! não lê (EMF, WMF, SVG) ou que o leitor recusou",
}


def w(tag: str) -> str:
    return f"{{{W}}}{tag}"


# ====================================================================== abrir
class BadModel(ValueError):
    """O leitor isolado devolveu algo fora do combinado."""


@dataclass
class ImportResult:
    doc: dict
    losses: list[str] = field(default_factory=list)


def _s(v, limit: int = 1_000_000) -> str:
    if not isinstance(v, str) or len(v) > limit:
        raise BadModel("texto")
    return v


def _n(v, lo: float, hi: float) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v:
        raise BadModel("número")
    return float(max(lo, min(hi, v)))


def _color(v) -> QColor | None:
    if v is None:
        return None
    if not isinstance(v, str) or not re.fullmatch(r"#[0-9A-Fa-f]{6}", v):
        raise BadModel("cor")
    return QColor(v)


def _parse_in_sandbox(data: bytes) -> tuple[dict, list[bytes]]:
    """O .docx é aberto no leitor isolado; aqui só chega o modelo (JSON) e as imagens (bytes)."""
    import sandbox
    head, blobs = sandbox.worker("batch").call("docx", {}, [data], timeout=DOCX_TIMEOUT)
    mdl = head.get("model")
    sizes = head.get("images")
    if not isinstance(mdl, dict) or not isinstance(sizes, list) or len(blobs) > 1:
        raise BadModel("resposta")
    blob = bytes(blobs[0]) if blobs else b""
    images, at = [], 0
    for size in sizes:
        size = int(_n(size, 0, len(blob)))
        if at + size > len(blob):
            raise BadModel("imagens")
        images.append(blob[at:at + size])
        at += size
    return mdl, images


def _clean_images(images: list[bytes], store) -> list[str | None]:
    """Cada imagem do Word volta ao leitor isolado; a janela grava só os pixels (PNG/JPEG)."""
    import cleaner
    import reader
    out: list[str | None] = []
    for data in images:
        try:
            w_, h_, alpha, pixels = reader.clean_image(data)
            png, ext = cleaner.encode_image(w_, h_, alpha, pixels)
            out.append(store.import_own_bytes(png, ext))
        except Exception:  # noqa: BLE001 — imagem recusada: fica de fora e é avisada
            out.append(None)
    return out


class _Builder:
    """Monta o texto da nota (QTextDocument) a partir do modelo conferido."""

    def __init__(self, mdl: dict, digests: list[str | None], images: dict, default_font: tuple[str, float]):
        self.mdl = mdl
        self.digests = digests
        self.images = images                 # sha256 → QImage (já carregadas para o documento)
        self.losses: set[str] = set()
        self.qdoc = QTextDocument()
        f = QFont(default_font[0])
        f.setPointSizeF(default_font[1])
        self.qdoc.setDefaultFont(f)
        self.qdoc.setDocumentMargin(0)
        self.cursor = QTextCursor(self.qdoc)
        self.fresh = True
        self.lists: dict[tuple, object] = {}
        self.item_blocks: dict[int, int] = {}   # item do corpo → nº do 1º parágrafo dele
        self.count = 0

    def build(self) -> QTextDocument:
        body = self.mdl.get("body")
        if not isinstance(body, list):
            raise BadModel("corpo")
        self.items(body, top=True, depth=0)
        return self.qdoc

    def items(self, items: list, top: bool, depth: int) -> None:
        if depth > 10:
            raise BadModel("profundidade")
        for i, it in enumerate(items):
            self.count += 1
            if self.count > 500_000 or not isinstance(it, dict):
                raise BadModel("itens")
            if top:
                self.item_blocks[i] = self.cursor.block().blockNumber() + (0 if self.fresh else 1)
            kind = it.get("t")
            if kind == "p":
                self.paragraph(it)
            elif kind == "tbl":
                self.table(it, depth)
            else:
                raise BadModel("item")

    # ------------------------------------------------------------------ parágrafo
    def _begin(self, bf: QTextBlockFormat, cf: QTextCharFormat) -> None:
        if self.fresh:
            self.cursor.setBlockFormat(bf)
            self.cursor.setBlockCharFormat(cf)
            self.cursor.setCharFormat(cf)
            self.fresh = False
        else:
            self.cursor.insertBlock(bf, cf)

    def paragraph(self, it: dict) -> None:
        b = it.get("b") or {}
        if not isinstance(b, dict):
            raise BadModel("parágrafo")
        style = it.get("style")
        if style is not None and style not in ("title", "subtitle", "heading1", "heading2", "quote"):
            raise BadModel("estilo")
        bf = self._block_format(b, style)
        self._begin(bf, self._char(it.get("base") or {}))
        lst = it.get("list")
        if lst is not None:
            self._list(lst)
        elif it.get("check") in (0, 1):
            self._check(bool(it["check"]))
        content = it.get("c") or []
        if not isinstance(content, list):
            raise BadModel("conteúdo")
        for piece in content:
            if not isinstance(piece, list) or not piece:
                raise BadModel("trecho")
            if piece[0] == "t" and len(piece) == 4:
                self._text(_s(piece[1]), piece[2], piece[3])
            elif piece[0] == "img" and len(piece) == 4:
                self._image(piece[1], piece[2], piece[3])
            elif piece[0] == "page":
                nb = QTextBlockFormat(self.cursor.blockFormat())
                nb.setPageBreakPolicy(QTextFormat.PageBreakFlag.PageBreak_AlwaysBefore)
                self.cursor.insertBlock(nb, self.cursor.charFormat())
                lst_now = self.cursor.block().textList()
                if lst_now is not None:
                    lst_now.remove(self.cursor.block())
            else:
                raise BadModel("trecho")

    def _block_format(self, b: dict, style: str | None) -> QTextBlockFormat:
        bf = QTextBlockFormat()
        align = b.get("align", "left")
        bf.setAlignment({"center": Qt.AlignmentFlag.AlignHCenter, "right": Qt.AlignmentFlag.AlignRight,
                         "justify": Qt.AlignmentFlag.AlignJustify}.get(align, Qt.AlignmentFlag.AlignLeft)
                        | Qt.AlignmentFlag.AlignAbsolute)
        # Qt: margem esquerda + recuo da 1ª linha (negativo = recuo deslocado, como no Word)
        bf.setLeftMargin(_n(b.get("left", 0.0), 0, 2000))
        bf.setTextIndent(_n(b.get("first", 0.0), -2000, 2000))
        bf.setRightMargin(_n(b.get("right", 0.0), 0, 2000))
        bf.setTopMargin(_n(b.get("before", 0.0), 0, 1000))
        bf.setBottomMargin(_n(b.get("after", 0.0), 0, 1000))
        line = b.get("line")
        if line is not None:
            if not isinstance(line, list) or len(line) != 2:
                raise BadModel("entrelinhas")
            value, rule = _n(line[0], 1, 20000), _s(line[1], 20)
            if rule == "auto":
                if abs(value - 240) > 1:
                    bf.setLineHeight(value / 240 * 100, 1)            # ProportionalHeight
            elif rule == "exact":
                bf.setLineHeight(value / 20, 2)                       # FixedHeight
            else:
                bf.setLineHeight(value / 20, 3)                       # MinimumHeight
        if b.get("pb") is True:
            bf.setPageBreakPolicy(QTextFormat.PageBreakFlag.PageBreak_AlwaysBefore)
        tabs = b.get("tabs")
        if tabs:
            if not isinstance(tabs, list) or len(tabs) > 64:
                raise BadModel("tabulações")
            out = []
            for pos, kind in tabs:
                t = QTextOption.Tab()
                t.position = _n(pos, 0, 5000)
                t.type = {"right": QTextOption.TabType.RightTab, "end": QTextOption.TabType.RightTab,
                          "center": QTextOption.TabType.CenterTab,
                          "decimal": QTextOption.TabType.DelimiterTab}.get(_s(kind, 20), QTextOption.TabType.LeftTab)
                if t.type == QTextOption.TabType.DelimiterTab:
                    t.delimiter = ","
                out.append(t)
            bf.setTabPositions(out)
        shade = _color(b.get("shade"))
        if shade is not None:
            bf.setBackground(shade)
        if style:
            from textfmt import NAMED_STYLE_PROP
            bf.setProperty(NAMED_STYLE_PROP, style)
            if HEADING_LEVEL.get(style):
                bf.setHeadingLevel(HEADING_LEVEL[style])
        return bf

    def _char(self, f: dict) -> QTextCharFormat:
        if not isinstance(f, dict):
            raise BadModel("letra")
        cf = QTextCharFormat()
        if f.get("font") is not None:
            cf.setFontFamilies([_s(f["font"], 64)])
        cf.setFontPointSize(_n(f.get("size", 11.0), 1, 1638))
        cf.setFontWeight(QFont.Weight.Bold if f.get("bold") is True else QFont.Weight.Normal)
        cf.setFontItalic(f.get("italic") is True)
        cf.setFontUnderline(f.get("underline") is True)
        cf.setFontStrikeOut(f.get("strike") is True)
        if f.get("caps") is True:
            cf.setFontCapitalization(QFont.Capitalization.AllUppercase)
        cf.setForeground(QBrush(_color(f.get("color")) or QColor("#000000")))
        hl = _color(f.get("hl"))
        if hl is not None:
            cf.setBackground(QBrush(hl))
        if f.get("va") == "superscript":
            cf.setVerticalAlignment(QTextCharFormat.VerticalAlignment.AlignSuperScript)
        elif f.get("va") == "subscript":
            cf.setVerticalAlignment(QTextCharFormat.VerticalAlignment.AlignSubScript)
        return cf

    def _text(self, text: str, f, href) -> None:
        cf = self._char(f)
        if href is not None:
            href = _s(href, 2048)
            if re.match(r"^(https?://|mailto:)", href, re.I):
                cf.setAnchor(True)
                cf.setAnchorHref(href)
                if f.get("color") is None:
                    cf.setForeground(QBrush(QColor("#2563EB")))
                cf.setFontUnderline(True)
        self.cursor.insertText(text.replace("\r", "").replace("\n", " "), cf)

    def _image(self, index, w_pt, h_pt) -> None:
        if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(self.digests):
            raise BadModel("imagem")
        digest = self.digests[index]
        if digest is None:
            self.losses.add("images")
            return
        img = self.images.get(digest)
        w_pt, h_pt = _n(w_pt, 0, 5000), _n(h_pt, 0, 5000)
        if (w_pt <= 0 or h_pt <= 0) and img is not None:
            w_pt, h_pt = img.width() * 0.75, img.height() * 0.75
        fmt = QTextImageFormat()
        fmt.setName(ASSET_SCHEME + digest)
        fmt.setWidth(max(1.0, w_pt))
        fmt.setHeight(max(1.0, h_pt))
        self.cursor.insertImage(fmt)

    def _list(self, lst) -> None:
        if not isinstance(lst, dict):
            raise BadModel("lista")
        nid = _s(lst.get("id"), 20)
        level = int(_n(lst.get("lvl", 0), 0, 8))
        fmt_name = _s(lst.get("fmt", "decimal"), 20)
        text = _s(lst.get("text", ""), 20)
        for key in [k for k in self.lists if k[0] == nid and k[1] > level]:
            del self.lists[key]
        key = (nid, level)
        if key in self.lists:
            self.lists[key].add(self.cursor.block())
            return
        fmt = QTextListFormat()
        if fmt_name == "bullet":
            fmt.setStyle(QTextListFormat.Style.ListCircle if text in ("o", "◦") else
                         QTextListFormat.Style.ListSquare if text in ("§", "", "▪", "■") else
                         QTextListFormat.Style.ListDisc)
        else:
            fmt.setStyle(LIST_STYLES.get(fmt_name, QTextListFormat.Style.ListDecimal))
            fmt.setStart(int(_n(lst.get("start", 1), 0, 100000)))
            m = re.fullmatch(r"(.*?)%\d(.*)", text or "%1.")
            if m:
                fmt.setNumberPrefix(m.group(1))
                fmt.setNumberSuffix(m.group(2))
        fmt.setIndent(level + 1)
        self.lists[key] = self.cursor.createList(fmt)

    def _check(self, checked: bool) -> None:
        block = self.cursor.block()
        prev = block.previous()
        if prev.isValid() and prev.textList() is not None and \
                prev.blockFormat().marker() != QTextBlockFormat.MarkerType.NoMarker:
            prev.textList().add(block)
        else:
            fmt = QTextListFormat()
            fmt.setStyle(QTextListFormat.Style.ListDisc)
            fmt.setIndent(1)
            self.cursor.createList(fmt)
        bf = self.cursor.blockFormat()
        bf.setLeftMargin(0)
        bf.setTextIndent(0)
        bf.setMarker(QTextBlockFormat.MarkerType.Checked if checked else QTextBlockFormat.MarkerType.Unchecked)
        self.cursor.setBlockFormat(bf)

    # ------------------------------------------------------------------ tabelas
    def table(self, it: dict, depth: int) -> None:
        rows = int(_n(it.get("rows"), 1, 5000))
        ncols = int(_n(it.get("n"), 1, 63))
        cols = it.get("cols") or []
        cells = it.get("cells")
        if not isinstance(cols, list) or not isinstance(cells, list):
            raise BadModel("tabela")
        self.fresh = False
        fmt = QTextTableFormat()
        fmt.setBorder(1)
        fmt.setBorderBrush(QBrush(QColor("#000000")))
        fmt.setBorderStyle(QTextFrameFormat.BorderStyle.BorderStyle_Solid)
        fmt.setBorderCollapse(True)
        fmt.setCellPadding(4)
        fmt.setCellSpacing(0)
        widths = [_n(c, 0, 5000) for c in cols]
        if len(widths) == ncols and sum(widths) > 0:
            fmt.setColumnWidthConstraints([QTextLength(QTextLength.Type.FixedLength, g) for g in widths])
        else:
            fmt.setWidth(QTextLength(QTextLength.Type.PercentageLength, 100))
            fmt.setColumnWidthConstraints([QTextLength(QTextLength.Type.PercentageLength, 100 / ncols)] * ncols)
        align = it.get("align")
        if align == "center":
            fmt.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        elif align in ("right", "end"):
            fmt.setAlignment(Qt.AlignmentFlag.AlignRight)
        table = self.cursor.insertTable(rows, ncols, fmt)
        outer_lists = self.lists
        merges = []
        for cell_m in cells:
            if not isinstance(cell_m, dict):
                raise BadModel("célula")
            r = int(_n(cell_m.get("r"), 0, rows - 1))
            c = int(_n(cell_m.get("c"), 0, ncols - 1))
            rs = int(_n(cell_m.get("rs", 1), 1, rows - r))
            cs = int(_n(cell_m.get("cs", 1), 1, ncols - c))
            cell = table.cellAt(r, c)
            bg = _color(cell_m.get("bg"))
            va = cell_m.get("va")
            if bg is not None or va in ("center", "bottom"):
                cf = cell.format().toTableCellFormat()
                if bg is not None:
                    cf.setBackground(bg)
                if va in ("center", "bottom"):
                    cf.setVerticalAlignment(QTextCharFormat.VerticalAlignment.AlignMiddle if va == "center"
                                            else QTextCharFormat.VerticalAlignment.AlignBottom)
                cell.setFormat(cf)
            body = cell_m.get("body") or []
            if not isinstance(body, list):
                raise BadModel("célula")
            self.cursor = cell.firstCursorPosition()
            self.fresh = True
            self.lists = {}
            self.items(body, top=False, depth=depth + 1)
            if rs > 1 or cs > 1:
                merges.append((r, c, rs, cs))
        self.lists = outer_lists
        for r, c, rs, cs in merges:
            table.mergeCells(r, c, rs, cs)
        self.cursor = table.lastCursorPosition()
        self.cursor.movePosition(QTextCursor.MoveOperation.NextBlock)
        self.fresh = True


def _band(band, digests: list) -> dict | None:
    if band is None:
        return None
    if not isinstance(band, dict):
        raise BadModel("cabeçalho")
    image = band.get("image")
    digest = None
    if image is not None:
        if isinstance(image, bool) or not isinstance(image, int) or not 0 <= image < len(digests):
            raise BadModel("cabeçalho")
        digest = digests[image]
    text = _s(band.get("text", ""), 500)
    if not text and digest is None:
        return None
    align = band.get("alignment")
    return {"text": text, "alignment": align if align in ("leading", "center", "trailing") else "center",
            "height": 36.0, "fontSize": _n(band.get("fontSize", 10), 6, 72), "image": digest, "pdf": None}


def _numbers(n) -> dict | None:
    if n is None:
        return None
    if not isinstance(n, dict):
        raise BadModel("números")
    fmt = n.get("format")
    return {"position": "header" if n.get("position") == "header" else "footer",
            "alignment": n.get("alignment") if n.get("alignment") in ("leading", "center", "trailing") else "center",
            "format": fmt if fmt in ("n", "page", "page_of", "dash", "slash") else "n",
            "start": int(_n(n.get("start", 1), 0, 9999)), "skipFirst": n.get("skipFirst") is True,
            "size": int(_n(n.get("size", 11), 8, 48))}


def build_note(title: str, mdl: dict, digests: list[str | None], assets,
               default_font=("Calibri", 11.0)) -> tuple[dict, QTextDocument, list[str]]:
    """Modelo conferido → (nota nova, texto montado, o que ficou de fora)."""
    if not isinstance(mdl, dict):
        raise BadModel("modelo")
    images = {}
    for d in digests:
        if d and d not in images and assets is not None:
            img = assets.image(d, 2048)
            if img is not None:
                images[d] = img
    b = _Builder(mdl, digests, images, default_font)
    qdoc = b.build()
    for d, img in images.items():
        qdoc.addResource(QTextDocument.ResourceType.ImageResource, QUrl(ASSET_SCHEME + d), img)
    doc = model.new_document(title)
    canvas = doc["canvas"]
    page = mdl.get("page") or {}
    if not isinstance(page, dict):
        raise BadModel("página")
    size = page.get("size")
    if isinstance(size, list) and len(size) == 2:
        canvas["size"] = {"width": _n(size[0], 72, 14400), "height": _n(size[1], 72, 14400)}
    margins = page.get("margins")
    if isinstance(margins, dict):
        canvas["margins"] = {k: _n(margins.get(k, 72), 0, 2000) for k in ("top", "bottom", "left", "right")}
    canvas["header"] = _band(mdl.get("header"), digests)
    canvas["footer"] = _band(mdl.get("footer"), digests)
    canvas["pageNumbers"] = _numbers(mdl.get("numbers"))
    floating = mdl.get("floating") or []
    if not isinstance(floating, list):
        raise BadModel("imagens soltas")
    if floating:
        _place_floating(doc, qdoc, floating, digests, b.item_blocks)
    losses = mdl.get("losses") or []
    if not isinstance(losses, list):
        raise BadModel("avisos")
    keys = {x for x in losses if isinstance(x, str) and x in LOSS_TEXT} | b.losses
    return doc, qdoc, sorted(keys)


def _place_floating(doc: dict, qdoc: QTextDocument, floating: list, digests: list, item_blocks: dict) -> None:
    """Põe as imagens soltas do Word na página certa (diagramando o texto como a nota faz)."""
    from PySide6.QtCore import QSizeF
    pw, ph = model.page_size(doc)
    margins = doc["canvas"].get("margins") or model.WORD_MARGINS
    tm = model.text_margins(doc)
    probe = qdoc.clone()
    probe.setPageSize(QSizeF(pw, ph))
    fmt = probe.rootFrame().frameFormat()
    fmt.setTopMargin(tm["top"])
    fmt.setBottomMargin(tm["bottom"])
    fmt.setLeftMargin(tm["left"])
    fmt.setRightMargin(tm["right"])
    probe.rootFrame().setFrameFormat(fmt)
    layout = probe.documentLayout()
    text_w = pw - margins["left"] - margins["right"]
    text_h = ph - margins["top"] - margins["bottom"]
    for i, f in enumerate(floating[:400]):
        if not isinstance(f, dict):
            raise BadModel("imagem solta")
        index = f.get("img")
        if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(digests):
            raise BadModel("imagem solta")
        digest = digests[index]
        if digest is None:
            continue
        item = f.get("item")
        block_no = item_blocks.get(item, 0) if isinstance(item, int) else 0
        block = probe.findBlockByNumber(block_no)
        top = layout.blockBoundingRect(block).top() if block.isValid() else 0.0
        page = int(max(0.0, top) // ph)
        para_y = top - page * ph
        pos = f.get("pos")
        if not isinstance(pos, dict) or not isinstance(pos.get("H"), list) or not isinstance(pos.get("V"), list):
            raise BadModel("imagem solta")
        (hrel, hoff, halign), (vrel, voff, valign) = pos["H"][:3], pos["V"][:3]
        w_, h_ = _n(f.get("w"), 1, 5000), _n(f.get("h"), 1, 5000)
        hoff = None if hoff is None else _n(hoff, -20000, 20000)
        voff = None if voff is None else _n(voff, -20000, 20000)
        x0, span = (0.0, pw) if hrel == "page" else (margins["left"], text_w)
        x = x0 + (hoff or 0.0)
        if hoff is None and halign:
            x = {"center": x0 + (span - w_) / 2, "right": x0 + span - w_, "outside": x0 + span - w_}.get(halign, x0)
        if vrel == "page":
            y0, vspan = 0.0, ph
        elif vrel in ("paragraph", "line"):
            y0, vspan = para_y, text_h
        else:
            y0, vspan = margins["top"], text_h
        y = y0 + (voff or 0.0)
        if voff is None and valign:
            y = {"center": y0 + (vspan - h_) / 2, "bottom": y0 + vspan - h_}.get(valign, y0)
        while len(doc["pages"]) <= page:
            doc["pages"].append(model.new_page(auto=True))
        doc["blocks"].append({
            "id": model.new_id(), "kind": "image", "pageID": doc["pages"][page]["id"],
            "frame": {"x": round(max(-w_ + 10, min(pw - 10, x)), 2), "y": round(max(0.0, min(ph - 10, y)), 2),
                      "width": w_, "height": h_},
            "z": i + 1, "asset": digest, "caption": "", "wrap": f.get("wrap") is True})


def read_docx(path: str | Path, store, assets, default_font=("Calibri", 11.0), parse=None) -> ImportResult:
    """Abre o .docx e devolve uma nota nova (ainda não gravada) e o que ficou de fora.

    ``parse(bytes) -> (modelo, imagens)``: o leitor isolado (padrão) ou, nos testes, ``docx_parse.parse``."""
    path = Path(path)
    data = path.read_bytes()
    import docx_parse
    if len(data) > docx_parse.MAX_FILE:
        raise BadModel("arquivo grande demais")
    mdl, images = (parse or _parse_in_sandbox)(data)
    digests = _clean_images(images, store) if parse is None else [
        store.import_own_bytes(_reencode(b), ".png") if _reencode(b) else None for b in images]
    doc, qdoc, losses = build_note(path.stem, mdl, digests, assets, default_font)
    text = qdoc.toPlainText()
    doc["story"] = {"html": qdoc.toHtml() if text.strip() or qdoc.rootFrame().childFrames() or "￼" in text else "",
                    "text": text}
    st = path.stat()
    doc["source"] = {"kind": "docx", "path": str(path), "mtime": st.st_mtime, "size": st.st_size, "losses": losses}
    return ImportResult(doc, [LOSS_TEXT[k] for k in losses])


def _reencode(data: bytes) -> bytes | None:
    """Só nos testes (sem leitor isolado): a imagem regravada em PNG pelo Qt."""
    img = QImage.fromData(data)
    return None if img.isNull() else _png(img)


def attach_images(qdoc: QTextDocument, assets) -> int:
    """Carrega no documento as imagens do texto (``gotit-asset:<sha256>``). Devolve quantas."""
    names = set()
    block = qdoc.begin()
    while block.isValid():
        it = block.begin()
        while not it.atEnd():
            frag = it.fragment()
            if frag.isValid() and frag.charFormat().isImageFormat():
                name = frag.charFormat().toImageFormat().name()
                if ASSET_RE.fullmatch(name):
                    names.add(name)
            it += 1
        block = block.next()
    count = 0
    for name in names:
        img = assets.image(name[len(ASSET_SCHEME):], 2048)
        if img is not None:
            qdoc.addResource(QTextDocument.ResourceType.ImageResource, QUrl(name), img)
            count += 1
    if count:
        qdoc.markContentsDirty(0, qdoc.characterCount())
    return count


def story_assets(html: str) -> set[str]:
    return set(ASSET_RE.findall(html or ""))


# ====================================================================== gravar
@dataclass
class FloatingObject:
    page: int
    x: float          # pt, a partir do canto da página
    y: float
    width: float
    height: float
    png: bytes
    wrap: bool        # o texto contorna (quadrado) ou o objeto fica por cima do texto
    name: str = "Objeto"


def _cf_props(cf: QTextCharFormat, default_family: str, default_size: float) -> dict:
    families = cf.fontFamilies() or []
    fam = families[0] if families else (cf.fontFamily() if hasattr(cf, "fontFamily") else "") or default_family
    size = cf.fontPointSize() or default_size
    fg = cf.foreground()
    color = fg.color().name().upper() if fg.style() != Qt.BrushStyle.NoBrush else None
    bg = cf.background()
    back = bg.color().name().upper() if bg.style() != Qt.BrushStyle.NoBrush and bg.color().alpha() > 0 else None
    return {
        "font": fam, "size": size, "bold": _weight(cf) >= 600,
        "italic": cf.fontItalic(), "underline": cf.fontUnderline() and not cf.isAnchor(),
        "strike": cf.fontStrikeOut(), "color": color, "back": back,
        "valign": cf.verticalAlignment(), "caps": cf.fontCapitalization() == QFont.Capitalization.AllUppercase,
    }


def _weight(cf: QTextCharFormat) -> int:
    v = cf.fontWeight()
    return int(getattr(v, "value", v) or 400)


def _nearest_highlight(hexcolor: str) -> str | None:
    """Nome do marca-texto do Word quando a cor é uma das dele (senão vai como sombreamento)."""
    for name, value in HIGHLIGHTS.items():
        if value == hexcolor.upper():
            return name
    return None


class _Writer:
    def __init__(self, note: dict, qdoc: QTextDocument, assets, objects: list[FloatingObject],
                 page_of_block: dict[int, int] | None):
        import docx
        self.docx = docx
        self.note = note
        self.qdoc = qdoc
        self.assets = assets
        self.objects = objects
        self.page_of_block = page_of_block or {}
        self.d = docx.Document()
        self.default_family = qdoc.defaultFont().family()
        self.default_size = qdoc.defaultFont().pointSizeF() or 12
        self.lists: dict[int, int] = {}          # id(QTextList) → numId
        self.next_num = 1000
        self.drawing_id = 1
        self.page_first_par: dict[int, object] = {}
        self.last_par = None

    # ------------------------------------------------------------------ tudo
    def write(self, dest: Path) -> None:
        from docx.shared import Pt
        d = self.d
        normal = d.styles["Normal"]
        normal.font.name = self.default_family
        normal.font.size = Pt(self.default_size)
        normal.paragraph_format.space_after = Pt(0)
        normal.paragraph_format.space_before = Pt(0)
        normal.paragraph_format.line_spacing = 1.0
        _set_east_asia(normal.element, self.default_family)
        body = d.element.body
        for p in list(body.findall(w("p"))):
            body.remove(p)
        self._page()
        self.frame(self.qdoc.rootFrame(), d)
        self._objects()
        d.core_properties.title = self.note.get("title") or ""
        d.core_properties.author = ""
        d.core_properties.comments = "Got It! para Windows"
        dest = Path(dest)
        tmp = dest.with_name(dest.name + ".tmp")
        d.save(str(tmp))
        import os
        os.replace(tmp, dest)

    # ------------------------------------------------------------------ página
    def _page(self) -> None:
        from docx.shared import Pt
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        canvas = self.note["canvas"]
        sect = self.d.sections[0]
        w_pt, h_pt = model.page_size(self.note)
        sect.page_width, sect.page_height = Pt(w_pt), Pt(h_pt)
        if w_pt > h_pt:
            from docx.enum.section import WD_ORIENT
            sect.orientation = WD_ORIENT.LANDSCAPE
        m = canvas.get("margins") or model.WORD_MARGINS
        sect.top_margin, sect.bottom_margin = Pt(m["top"]), Pt(m["bottom"])
        sect.left_margin, sect.right_margin = Pt(m["left"]), Pt(m["right"])
        sect.header_distance = sect.footer_distance = Pt(0.45 * model.CM + 8)
        numbers = canvas.get("pageNumbers")
        aligns = {"leading": WD_ALIGN_PARAGRAPH.LEFT, "trailing": WD_ALIGN_PARAGRAPH.RIGHT,
                  "center": WD_ALIGN_PARAGRAPH.CENTER}
        if numbers and numbers.get("skipFirst"):
            sect.different_first_page_header_footer = True
        for key, hf in (("header", sect.header), ("footer", sect.footer)):
            band = canvas.get(key)
            if model.header_has_content(band):
                p = hf.paragraphs[0]
                p.alignment = aligns.get(band.get("alignment") or "center")
                if band.get("image"):
                    data = self._asset_image(band["image"])
                    if data:
                        try:
                            h = float(band.get("height") or 36)
                            p.add_run().add_picture(io.BytesIO(data), height=Pt(h * 0.9))
                            if band.get("text"):
                                p.add_run("  ")
                        except Exception:  # noqa: BLE001
                            pass
                if band.get("text"):
                    run = p.add_run(band["text"])
                    run.font.size = Pt(float(band.get("fontSize") or 10))
                    run.font.color.rgb = self.docx.shared.RGBColor(0x4B, 0x55, 0x63)
            if numbers and (numbers.get("position") or "footer") == key:
                p = hf.paragraphs[0] if not hf.paragraphs[0].text and not model.header_has_content(band) else hf.add_paragraph()
                p.alignment = aligns.get(numbers.get("alignment") or "center")
                size = Pt(float(numbers.get("size") or 11))
                fmt = numbers.get("format") or "n"
                # 0.7.0: "Página N de M" no idioma da interface, como na tela (model.page_number_text)
                import i18n
                one = i18n.tr("Página {}").split("{}")
                two = i18n.tr("Página {} de {}").split("{}")
                parts = {"n": ["PAGE"], "page": [one[0], "PAGE", one[1]],
                         "page_of": [two[0], "PAGE", two[1], "NUMPAGES", two[2]],
                         "dash": ["– ", "PAGE", " –"], "slash": ["PAGE", "/", "NUMPAGES"]}.get(fmt, ["PAGE"])
                parts = [x for x in parts if x]
                for piece in parts:
                    if piece in ("PAGE", "NUMPAGES"):
                        _add_field(p, piece, size)
                    else:
                        r = p.add_run(piece)
                        r.font.size = size
                start = int(numbers.get("start") or 1)
                if start != 1:
                    from docx.oxml import OxmlElement
                    pg = OxmlElement("w:pgNumType")
                    pg.set(w("start"), str(start))
                    _insert_ordered(sect._sectPr, pg)

    # ------------------------------------------------------------------ texto
    def frame(self, frame, container) -> None:
        from PySide6.QtGui import QTextTable
        it = frame.begin()
        after_table = False
        while not it.atEnd():
            child = it.currentFrame()
            block = it.currentBlock()
            if child is not None:
                if isinstance(child, QTextTable):
                    self.table(child, container)
                    after_table = True
                    it += 1
                    continue
                self.frame(child, container)
            elif block.isValid():
                # o Qt põe um parágrafo vazio depois de toda tabela ao reler o HTML: não vai para o Word
                if not (after_table and not block.text() and block.textList() is None
                        and block.next().isValid() and block.next().position() > block.position()):
                    self.paragraph(block, container)
            after_table = False
            it += 1

    def paragraph(self, block, container) -> None:
        from docx.shared import Pt
        from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING
        bf = block.blockFormat()
        p = container.add_paragraph()
        if container is self.d:
            page = self.page_of_block.get(block.blockNumber())
            if page is not None and page not in self.page_first_par:
                self.page_first_par[page] = p
            self.last_par = p
        from textfmt import NAMED_STYLE_PROP
        named = bf.property(NAMED_STYLE_PROP)
        if not isinstance(named, str) or named not in EXPORT_STYLES:
            named = {1: "heading1", 2: "heading2"}.get(bf.headingLevel())
        if named in EXPORT_STYLES:
            try:
                p.style = self.d.styles[EXPORT_STYLES[named]]
            except KeyError:
                pass
        pf = p.paragraph_format
        al = bf.alignment()
        pf.alignment = (WD_ALIGN_PARAGRAPH.JUSTIFY if al & Qt.AlignmentFlag.AlignJustify else
                        WD_ALIGN_PARAGRAPH.CENTER if al & Qt.AlignmentFlag.AlignHCenter else
                        WD_ALIGN_PARAGRAPH.RIGHT if al & Qt.AlignmentFlag.AlignRight else WD_ALIGN_PARAGRAPH.LEFT)
        left = bf.leftMargin() + bf.indent() * self.qdoc.indentWidth()
        lst = block.textList()
        check = bf.marker() != QTextBlockFormat.MarkerType.NoMarker
        if lst is not None and not check:
            self._numbering(p, lst)
        else:
            if lst is not None:
                left += lst.format().indent() * self.qdoc.indentWidth()
            if left:
                pf.left_indent = Pt(left)
            if bf.textIndent():
                pf.first_line_indent = Pt(bf.textIndent())
        if bf.rightMargin():
            pf.right_indent = Pt(bf.rightMargin())
        pf.space_before = Pt(max(0.0, bf.topMargin()))
        pf.space_after = Pt(max(0.0, bf.bottomMargin()))
        kind = bf.lineHeightType()
        if kind == 1 and bf.lineHeight() > 0:
            pf.line_spacing = bf.lineHeight() / 100.0
        elif kind == 2 and bf.lineHeight() > 0:
            pf.line_spacing_rule = WD_LINE_SPACING.EXACTLY
            pf.line_spacing = Pt(bf.lineHeight())
        elif kind == 3 and bf.lineHeight() > 0:
            pf.line_spacing_rule = WD_LINE_SPACING.AT_LEAST
            pf.line_spacing = Pt(bf.lineHeight())
        if bf.pageBreakPolicy() & QTextFormat.PageBreakFlag.PageBreak_AlwaysBefore:
            pf.page_break_before = True
        if named in ("title", "subtitle", "heading1", "heading2"):
            pf.keep_with_next = True
        from textfmt import KEEP, state_bits
        if state_bits(block) & KEEP:
            pf.keep_with_next = True
        for tab in bf.tabPositions():
            from docx.enum.text import WD_TAB_ALIGNMENT
            kind_t = {QTextOption.TabType.RightTab: WD_TAB_ALIGNMENT.RIGHT, QTextOption.TabType.CenterTab: WD_TAB_ALIGNMENT.CENTER,
                      QTextOption.TabType.DelimiterTab: WD_TAB_ALIGNMENT.DECIMAL}.get(tab.type, WD_TAB_ALIGNMENT.LEFT)
            pf.tab_stops.add_tab_stop(Pt(tab.position), kind_t)
        bg = bf.background()
        if bg.style() != Qt.BrushStyle.NoBrush:
            _shade(p._p.get_or_add_pPr(), bg.color().name().upper())
        if check:
            mark = CHECK_ON if bf.marker() == QTextBlockFormat.MarkerType.Checked else CHECK_OFF
            self._run(p, mark + " ", block.charFormat())
        it = block.begin()
        while not it.atEnd():
            frag = it.fragment()
            if frag.isValid():
                cf = frag.charFormat()
                if cf.isImageFormat():
                    self._picture(p, cf.toImageFormat(), frag.length())
                else:
                    text = frag.text()
                    href = cf.anchorHref() if cf.isAnchor() else ""
                    if href and re.match(r"^(https?://|mailto:)", href, re.I):
                        self._hyperlink(p, text, cf, href)
                    else:
                        self._run(p, text, cf)
            it += 1

    def _run(self, p, text: str, cf: QTextCharFormat, parent=None):
        from docx.shared import Pt, RGBColor
        from docx.enum.text import WD_BREAK
        props = _cf_props(cf, self.default_family, self.default_size)
        pieces = re.split(r"( |\t|￼)", text.replace(" ", ""))
        run = p.add_run()
        for piece in pieces:
            if piece == " ":
                run.add_break(WD_BREAK.LINE)
            elif piece == "\t":
                run.add_tab()
            elif piece == "￼" or not piece:
                continue
            else:
                run.add_text(piece)
        f = run.font
        f.name = props["font"]
        _set_east_asia(run._r, props["font"])
        f.size = Pt(props["size"])
        f.bold = bool(props["bold"])
        f.italic = bool(props["italic"])
        f.underline = bool(props["underline"])
        f.strike = bool(props["strike"])
        if props["caps"]:
            f.all_caps = True
        if props["color"] and props["color"] not in ("#000000",):
            f.color.rgb = RGBColor.from_string(props["color"][1:])
        if props["back"]:
            name = _nearest_highlight(props["back"])
            if name:
                from docx.enum.text import WD_COLOR_INDEX
                f.highlight_color = getattr(WD_COLOR_INDEX, _HL_ENUM.get(name, "YELLOW"))
            else:
                _shade(run._r.get_or_add_rPr(), props["back"])
        va = props["valign"]
        if va == QTextCharFormat.VerticalAlignment.AlignSuperScript:
            f.superscript = True
        elif va == QTextCharFormat.VerticalAlignment.AlignSubScript:
            f.subscript = True
        if parent is not None:
            parent.append(run._r)
        return run

    def _hyperlink(self, p, text: str, cf: QTextCharFormat, href: str) -> None:
        from docx.oxml import OxmlElement
        from docx.opc.constants import RELATIONSHIP_TYPE as RT
        rid = p.part.relate_to(href, RT.HYPERLINK, is_external=True)
        link = OxmlElement("w:hyperlink")
        link.set(f"{{{R}}}id", rid)
        p._p.append(link)
        run = self._run(p, text, cf, parent=link)
        run.font.underline = True
        if not cf.foreground().style() or cf.foreground().color().name().upper() in ("#000000",):
            from docx.shared import RGBColor
            run.font.color.rgb = RGBColor(0x25, 0x63, 0xEB)

    def _picture(self, p, fmt: QTextImageFormat, count: int) -> None:
        from docx.shared import Pt
        name = fmt.name()
        data = None
        if ASSET_RE.fullmatch(name):
            data = self._asset_image(name[len(ASSET_SCHEME):])
        if data is None:
            img = self.qdoc.resource(QTextDocument.ResourceType.ImageResource, QUrl(name))
            if isinstance(img, QImage) and not img.isNull():
                data = _png(img)
        if data is None:
            return
        for _ in range(max(1, count)):
            run = p.add_run()
            kw = {}
            if fmt.width() > 0:
                kw["width"] = Pt(fmt.width())
            if fmt.height() > 0:
                kw["height"] = Pt(fmt.height())
            try:
                run.add_picture(io.BytesIO(data), **kw)
            except Exception:
                pass

    def _asset_image(self, digest: str) -> bytes | None:
        """A imagem da biblioteca (a cópia higienizada, decifrada na memória) em PNG ou JPEG."""
        if self.assets is None:
            return None
        img = self.assets.image(digest, 4096)
        if img is None or img.isNull():
            return None
        return _png(img) if img.hasAlphaChannel() else _jpeg(img)

    # ------------------------------------------------------------------ listas
    def _numbering(self, p, lst) -> None:
        key = lst.objectIndex()
        fmt = lst.format()
        level = max(0, fmt.indent() - 1)
        if key not in self.lists:
            self.lists[key] = self._new_num(fmt)
        numpr = p._p.get_or_add_pPr().get_or_add_numPr()
        numpr.get_or_add_ilvl().val = min(level, 8)
        numpr.get_or_add_numId().val = self.lists[key]

    def _new_num(self, fmt: QTextListFormat) -> int:
        from docx.oxml import parse_xml
        numbering = self.d.part.numbering_part.element
        style = fmt.style()
        bullet = {QTextListFormat.Style.ListDisc: "•", QTextListFormat.Style.ListCircle: "◦",
                  QTextListFormat.Style.ListSquare: "▪"}.get(style)
        num_fmt = {QTextListFormat.Style.ListDecimal: "decimal", QTextListFormat.Style.ListLowerAlpha: "lowerLetter",
                   QTextListFormat.Style.ListUpperAlpha: "upperLetter", QTextListFormat.Style.ListLowerRoman: "lowerRoman",
                   QTextListFormat.Style.ListUpperRoman: "upperRoman"}.get(style, "decimal")
        aid = self.next_num
        nid = self.next_num
        self.next_num += 1
        prefix = _xml_escape(fmt.numberPrefix() or "")
        suffix = _xml_escape(fmt.numberSuffix() if fmt.numberSuffix() else ".")
        levels = []
        for i in range(9):
            if bullet:
                lvl_fmt, text = "bullet", bullet
            else:
                lvl_fmt, text = num_fmt, f"{prefix}%{i + 1}{suffix}"
            start = max(0, fmt.start()) if i == fmt.indent() - 1 and not bullet else 1
            levels.append(
                f'<w:lvl w:ilvl="{i}"><w:start w:val="{start}"/><w:numFmt w:val="{lvl_fmt}"/>'
                f'<w:lvlText w:val="{text}"/><w:lvlJc w:val="left"/>'
                f'<w:pPr><w:ind w:left="{360 * (i + 2)}" w:hanging="360"/></w:pPr></w:lvl>')
        abstract = parse_xml(f'<w:abstractNum xmlns:w="{W}" w:abstractNumId="{aid}">'
                             f'<w:multiLevelType w:val="multilevel"/>{"".join(levels)}</w:abstractNum>')
        first_num = numbering.find(w("num"))
        if first_num is not None:
            first_num.addprevious(abstract)
        else:
            numbering.append(abstract)
        numbering.append(parse_xml(f'<w:num xmlns:w="{W}" w:numId="{nid}"><w:abstractNumId w:val="{aid}"/></w:num>'))
        return nid

    # ------------------------------------------------------------------ tabelas
    def table(self, table, container) -> None:
        from docx.shared import Pt
        rows, cols = table.rows(), table.columns()
        t = container.add_table(rows=rows, cols=cols)
        try:
            t.style = self.d.styles["Table Grid"]
        except KeyError:
            pass
        fmt = table.format()
        widths = fmt.columnWidthConstraints()
        avail = model.page_size(self.note)[0] - (self.note["canvas"].get("margins") or model.WORD_MARGINS)["left"] \
            - (self.note["canvas"].get("margins") or model.WORD_MARGINS)["right"]
        col_w = []
        for i in range(cols):
            if i < len(widths):
                L = widths[i]
                if L.type() == QTextLength.Type.FixedLength:
                    col_w.append(L.rawValue())
                elif L.type() == QTextLength.Type.PercentageLength:
                    col_w.append(avail * L.rawValue() / 100)
                else:
                    col_w.append(avail / cols)
            else:
                col_w.append(avail / cols)
        t.autofit = False
        for i, cw in enumerate(col_w):
            t.columns[i].width = Pt(cw)
        done = set()
        for r in range(rows):
            for c in range(cols):
                cell = table.cellAt(r, c)
                if (cell.row(), cell.column()) in done or cell.row() != r or cell.column() != c:
                    continue
                done.add((r, c))
                target = t.cell(r, c)
                rs, cs = cell.rowSpan(), cell.columnSpan()
                if rs > 1 or cs > 1:
                    target = target.merge(t.cell(r + rs - 1, c + cs - 1))
                target.width = Pt(sum(col_w[c:c + cs]))
                cf = cell.format().toTableCellFormat()
                if cf.background().style() != Qt.BrushStyle.NoBrush:
                    _shade(target._tc.get_or_add_tcPr(), cf.background().color().name().upper())
                for p in list(target.paragraphs):
                    p._p.getparent().remove(p._p)
                it = cell.begin()
                while not it.atEnd():
                    child = it.currentFrame()
                    block = it.currentBlock()
                    if child is not None:
                        from PySide6.QtGui import QTextTable
                        if isinstance(child, QTextTable):
                            self.table(child, target)
                    elif block.isValid():
                        self.paragraph(block, target)
                    it += 1
                if not target.paragraphs:
                    target.add_paragraph()
        # o Word exige um parágrafo depois de uma tabela no fim da célula/documento
        if container is not self.d and container._tc[-1].tag == w("tbl"):
            container.add_paragraph()

    # ------------------------------------------------------------------ objetos soltos
    def _objects(self) -> None:
        if not self.objects:
            return
        from docx.shared import Pt
        from docx.enum.text import WD_BREAK
        last_page = max(self.page_first_par) if self.page_first_par else 0
        need = max(o.page for o in self.objects)
        # páginas só com objetos (depois do fim do texto): parágrafos vazios em páginas novas
        while last_page < need:
            p = self.d.add_paragraph()
            p.paragraph_format.page_break_before = True
            last_page += 1
            self.page_first_par[last_page] = p
        for z, obj in enumerate(self.objects, 1):
            p = self.page_first_par.get(obj.page)
            if p is None:
                earlier = [k for k in self.page_first_par if k <= obj.page]
                p = self.page_first_par[max(earlier)] if earlier else (self.last_par or self.d.add_paragraph())
            run = p.add_run()
            run.add_picture(io.BytesIO(obj.png), width=Pt(obj.width), height=Pt(obj.height))
            _to_anchor(run, obj, z, self.drawing_id)
            self.drawing_id += 1


_HL_ENUM = {"yellow": "YELLOW", "green": "BRIGHT_GREEN", "cyan": "TURQUOISE", "magenta": "PINK", "blue": "BLUE",
            "red": "RED", "darkBlue": "DARK_BLUE", "darkCyan": "TEAL", "darkGreen": "GREEN", "darkMagenta": "VIOLET",
            "darkRed": "DARK_RED", "darkYellow": "DARK_YELLOW", "darkGray": "GRAY_50", "lightGray": "GRAY_25",
            "black": "BLACK", "white": "WHITE"}


def _xml_escape(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def _set_east_asia(el, family: str) -> None:
    """Fonte também para "eastAsia" e "cs" (o Word usa essas em alguns caracteres)."""
    from docx.oxml import OxmlElement
    rpr = el.find(w("rPr"))
    if rpr is None:
        if el.tag == w("r"):
            rpr = el.get_or_add_rPr()
        else:
            rpr = el.get_or_add_rPr() if hasattr(el, "get_or_add_rPr") else None
        if rpr is None:
            return
    fonts = rpr.find(w("rFonts"))
    if fonts is None:
        fonts = OxmlElement("w:rFonts")
        rpr.insert(0, fonts)
    for key in ("ascii", "hAnsi", "eastAsia", "cs"):
        fonts.set(w(key), family)


# ordem dos elementos que o Word exige (ele recusa o arquivo se vierem fora de ordem)
_ORDER = {
    "pPr": ["pStyle", "keepNext", "keepLines", "pageBreakBefore", "framePr", "widowControl", "numPr",
            "suppressLineNumbers", "pBdr", "shd", "tabs", "suppressAutoHyphens", "kinsoku", "wordWrap",
            "overflowPunct", "topLinePunct", "autoSpaceDE", "autoSpaceDN", "bidi", "adjustRightInd", "snapToGrid",
            "spacing", "ind", "contextualSpacing", "mirrorIndents", "suppressOverlap", "jc", "textDirection",
            "textAlignment", "textboxTightWrap", "outlineLvl", "divId", "cnfStyle", "rPr", "sectPr", "pPrChange"],
    "rPr": ["rStyle", "rFonts", "b", "bCs", "i", "iCs", "caps", "smallCaps", "strike", "dstrike", "outline",
            "shadow", "emboss", "imprint", "noProof", "snapToGrid", "vanish", "webHidden", "color", "spacing", "w",
            "kern", "position", "sz", "szCs", "highlight", "u", "effect", "bdr", "shd", "fitText", "vertAlign",
            "rtl", "cs", "em", "lang", "eastAsianLayout", "specVanish", "oMath"],
    "tcPr": ["cnfStyle", "tcW", "gridSpan", "hMerge", "vMerge", "tcBorders", "shd", "noWrap", "tcMar",
             "textDirection", "tcFitText", "vAlign", "hideMark"],
    "sectPr": ["headerReference", "footerReference", "footnotePr", "endnotePr", "type", "pgSz", "pgMar",
               "paperSrc", "pgBorders", "lnNumType", "pgNumType", "cols", "formProt", "vAlign", "noEndnote",
               "titlePg", "textDirection", "bidi", "rtlGutter", "docGrid", "printerSettings", "sectPrChange"],
}


def _insert_ordered(parent, child) -> None:
    """Põe ``child`` em ``parent`` no lugar que o esquema do Word manda."""
    local = parent.tag.split("}")[1]
    order = _ORDER.get(local)
    name = child.tag.split("}")[1]
    old = parent.find(child.tag)
    if old is not None:
        parent.replace(old, child)
        return
    if order and name in order:
        later = set(order[order.index(name) + 1:])
        for i, el in enumerate(parent):
            if el.tag.split("}")[-1] in later:
                parent.insert(i, child)
                return
    parent.append(child)


def _shade(parent, hexcolor: str) -> None:
    from docx.oxml import OxmlElement
    shd = OxmlElement("w:shd")
    shd.set(w("val"), "clear")
    shd.set(w("color"), "auto")
    shd.set(w("fill"), hexcolor.lstrip("#"))
    _insert_ordered(parent, shd)


def _add_field(p, instr: str, size) -> None:
    from docx.oxml import OxmlElement
    for kind in ("begin", None, "separate", "text", "end"):
        run = p.add_run()
        run.font.size = size
        if kind in ("begin", "separate", "end"):
            fc = OxmlElement("w:fldChar")
            fc.set(w("fldCharType"), kind)
            run._r.append(fc)
        elif kind is None:
            it = OxmlElement("w:instrText")
            it.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
            it.text = f" {instr} "
            run._r.append(it)
        else:
            run.add_text("1")


def _to_anchor(run, obj: FloatingObject, z: int, did: int) -> None:
    """Troca a imagem "no texto" (wp:inline) por uma presa à página (wp:anchor)."""
    from docx.oxml import parse_xml
    drawing = run._r.find(w("drawing"))
    inline = drawing.find(f"{{{WP}}}inline")
    extent = inline.find(f"{{{WP}}}extent")
    graphic = inline.find(f"{{{A}}}graphic")
    cx, cy = extent.get("cx"), extent.get("cy")
    x = int(round(obj.x * EMU_PER_PT))
    y = int(round(obj.y * EMU_PER_PT))
    wrap = '<wp:wrapSquare wrapText="bothSides"/>' if obj.wrap else "<wp:wrapNone/>"
    name = _xml_escape(obj.name)
    anchor = parse_xml(
        f'<wp:anchor xmlns:wp="{WP}" xmlns:a="{A}" distT="0" distB="0" distL="101600" distR="101600" simplePos="0" '
        f'relativeHeight="{251658240 + z}" behindDoc="0" locked="0" layoutInCell="1" allowOverlap="1">'
        f'<wp:simplePos x="0" y="0"/>'
        f'<wp:positionH relativeFrom="page"><wp:posOffset>{x}</wp:posOffset></wp:positionH>'
        f'<wp:positionV relativeFrom="page"><wp:posOffset>{y}</wp:posOffset></wp:positionV>'
        f'<wp:extent cx="{cx}" cy="{cy}"/><wp:effectExtent l="0" t="0" r="0" b="0"/>{wrap}'
        f'<wp:docPr id="{10000 + did}" name="{name} {did}"/><wp:cNvGraphicFramePr/></wp:anchor>')
    anchor.append(copy.deepcopy(graphic))
    drawing.remove(inline)
    drawing.append(anchor)


def _png(img: QImage) -> bytes:
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    buf.close()
    return bytes(ba.data())


def _jpeg(img: QImage) -> bytes:
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "JPG", 92)
    buf.close()
    return bytes(ba.data())


def story_document(note: dict, assets, default_font=("Calibri", 12.0)) -> QTextDocument:
    """O texto da nota num QTextDocument próprio (com as imagens e a página da nota)."""
    from PySide6.QtCore import QSizeF
    qd = QTextDocument()
    f = QFont(default_font[0])
    f.setPointSizeF(default_font[1])
    qd.setDefaultFont(f)
    qd.setDocumentMargin(0)
    story = note.get("story") or {}
    if story.get("html"):
        qd.setHtml(story["html"])
        import textfmt
        textfmt.fix_heading_sizes(qd)
    else:
        qd.setPlainText(story.get("text") or "")
    if assets is not None:
        attach_images(qd, assets)
    w_pt, h_pt = model.page_size(note)
    qd.setPageSize(QSizeF(w_pt, h_pt))
    m = model.text_margins(note)
    fmt = qd.rootFrame().frameFormat()
    fmt.setTopMargin(m["top"])
    fmt.setBottomMargin(m["bottom"])
    fmt.setLeftMargin(m["left"])
    fmt.setRightMargin(m["right"])
    qd.rootFrame().setFrameFormat(fmt)
    return qd


def block_pages(qd: QTextDocument, page_h: float) -> dict[int, int]:
    """Página de cada parágrafo de fora das tabelas (pela diagramação do Qt)."""
    out = {}
    layout = qd.documentLayout()
    block = qd.begin()
    while block.isValid():
        rect = layout.blockBoundingRect(block)
        out[block.blockNumber()] = int(max(0.0, rect.top()) // page_h) if page_h > 0 else 0
        block = block.next()
    return out


def write_docx(note: dict, dest: str | Path, assets, objects: list[FloatingObject] | None = None,
               qdoc: QTextDocument | None = None, default_font=("Calibri", 12.0)) -> None:
    """Grava a nota em .docx. ``qdoc``: o texto da nota já montado (senão, montado do HTML)."""
    qd = qdoc or story_document(note, assets, default_font)
    pages = block_pages(qd, model.page_size(note)[1])
    _Writer(note, qd, assets, list(objects or []), pages).write(Path(dest))
