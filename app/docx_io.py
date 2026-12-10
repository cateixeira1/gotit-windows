"""Word (.docx): abrir um arquivo do Word como nota e gravar a nota em .docx.

Abrir (``read_docx``) monta o texto da nota (o ``QTextDocument`` do texto principal) direto do
XML do Word, com a formatação já resolvida (padrões do documento → estilo do parágrafo → estilo
do caractere → formatação direta):

- letras: fonte, tamanho, negrito, itálico, sublinhado, tachado, cor, marca-texto/sombreamento,
  sobrescrito e subscrito; links da web e de e-mail;
- parágrafos: alinhamento, recuos (esquerdo, direito, 1ª linha, deslocado), espaço antes/depois,
  entre linhas, tabulações, manter com o seguinte, quebra de página; Título, Subtítulo, Título 1
  e 2, Citação; listas com marcadores, numeradas (números, letras, romanos) e de tarefas (☐ ☑);
- tabelas (células mescladas, largura das colunas, cor de fundo), inclusive dentro de tabelas;
- imagens no meio do texto (ficam no texto da nota e andam com ele);
- página: tamanho, margens, cabeçalho e rodapé (texto, imagem e número de página);
- notas de rodapé: o número fica no texto e as notas vão para o fim, em "Notas".

O que a nota não tem fica de fora e é avisado (``losses``): comentários, controle de alterações
(as alterações aparecem já aceitas), equações (ficam como texto), caixas de texto e formas do Word
(o texto delas fica no parágrafo), gráficos e SmartArt, objetos incorporados.

Gravar (``write_docx``) faz o caminho de volta com o python-docx. Os objetos soltos na página
(formas, post-its, caixas, imagens soltas, tinta) vão como imagens presas à página, no mesmo
lugar, com o texto em volta quando o objeto empurra o texto na nota.

As imagens do texto ficam na biblioteca de mídias e são citadas no HTML do Qt como
``gotit-asset:<sha256>`` (``attach_images`` as carrega no documento ao abrir a nota).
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
                           QTextListFormat, QTextOption, QTextTableCellFormat, QTextTableFormat)

import model

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
WP = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
PIC = "http://schemas.openxmlformats.org/drawingml/2006/picture"
V = "urn:schemas-microsoft-com:vml"
MC = "http://schemas.openxmlformats.org/markup-compatibility/2006"
M = "http://schemas.openxmlformats.org/officeDocument/2006/math"
WPS = "http://schemas.microsoft.com/office/word/2010/wordprocessingShape"

ASSET_SCHEME = "gotit-asset:"
ASSET_RE = re.compile(r"gotit-asset:([0-9a-f]{64})")
EMU_PER_PT = 12700
CHECK_OFF, CHECK_ON = "☐", "☑"

# cores do marca-texto do Word (w:highlight)
HIGHLIGHTS = {
    "yellow": "#FFFF00", "green": "#00FF00", "cyan": "#00FFFF", "magenta": "#FF00FF", "blue": "#0000FF",
    "red": "#FF0000", "darkBlue": "#000080", "darkCyan": "#008080", "darkGreen": "#008000",
    "darkMagenta": "#800080", "darkRed": "#800000", "darkYellow": "#808000", "darkGray": "#808080",
    "lightGray": "#C0C0C0", "black": "#000000", "white": "#FFFFFF",
}

# estilos do Word (nome em inglês, como fica no arquivo em qualquer idioma) → estilo do Got It!
WORD_STYLES = {"title": "title", "subtitle": "subtitle", "heading 1": "heading1", "heading 2": "heading2",
               "heading 3": "heading2", "heading 4": "heading2", "quote": "quote", "intense quote": "quote"}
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
    "floating": "posição das imagens soltas (ficaram no meio do texto)",
    "footnotes": "notas de rodapé (foram para o fim, em “Notas”)",
    "sections": "seções com tamanho de página diferente (a nota usa o da última)",
    "columns": "colunas de texto",
}


def w(tag: str) -> str:
    return f"{{{W}}}{tag}"


def _val(el, attr: str = "val", ns: str = W):
    return None if el is None else el.get(f"{{{ns}}}{attr}")


def _on(el) -> bool | None:
    """Liga/desliga do Word (<w:b/>, <w:b w:val="0"/>)."""
    if el is None:
        return None
    v = _val(el)
    return v is None or v.lower() not in ("0", "false", "off", "none")


def _twips(v) -> float:
    try:
        return float(v) / 20.0
    except (TypeError, ValueError):
        return 0.0


def _hex(v: str | None) -> str | None:
    if not v or v.lower() == "auto" or not re.fullmatch(r"[0-9A-Fa-f]{6}", v):
        return None
    return "#" + v.upper()


# ====================================================================== abrir
@dataclass
class ImportResult:
    doc: dict
    losses: list[str] = field(default_factory=list)


class _Styles:
    """Estilos, padrões e numeração do arquivo: devolve a formatação já resolvida."""

    def __init__(self, document):
        self.by_id: dict[str, object] = {}
        self.default_para = None
        self.default_char = None
        self.rpr_default = None
        self.ppr_default = None
        part = document.part
        try:
            styles_el = part.styles.element
        except Exception:
            styles_el = None
        if styles_el is not None:
            for st in styles_el.findall(w("style")):
                sid = st.get(w("styleId"))
                self.by_id[sid] = st
                if st.get(w("default")) in ("1", "true"):
                    if st.get(w("type")) == "paragraph":
                        self.default_para = sid
                    elif st.get(w("type")) == "character":
                        self.default_char = sid
            dd = styles_el.find(w("docDefaults"))
            if dd is not None:
                self.rpr_default = dd.find(f"{w('rPrDefault')}/{w('rPr')}")
                self.ppr_default = dd.find(f"{w('pPrDefault')}/{w('pPr')}")
        self.theme_fonts = _theme_fonts(part)
        self.numbering = _Numbering(part)

    def chain(self, sid: str | None) -> list:
        """Estilo e os estilos em que ele se baseia, do mais básico ao próprio."""
        out, seen = [], set()
        while sid and sid in self.by_id and sid not in seen:
            seen.add(sid)
            st = self.by_id[sid]
            out.append(st)
            sid = _val(st.find(w("basedOn")))
        return list(reversed(out))

    def name(self, sid: str | None) -> str:
        st = self.by_id.get(sid or "")
        return (_val(st.find(w("name"))) or "").lower() if st is not None else ""

    def named_style(self, sid: str | None) -> str | None:
        """Estilo do Got It! do parágrafo (pelo nome do estilo ou de um em que ele se baseia)."""
        for st in reversed(self.chain(sid)):
            name = (_val(st.find(w("name"))) or "").lower()
            if name in WORD_STYLES:
                return WORD_STYLES[name]
        return None

    table_style: str | None = None          # estilo da tabela em que o parágrafo está

    def para_props(self, ppr, sid: str | None) -> dict:
        props: dict = {}
        _read_ppr(self.ppr_default, props)
        for st in self.chain(self.table_style):
            _read_ppr(st.find(w("pPr")), props)
        for st in self.chain(sid or self.default_para):
            _read_ppr(st.find(w("pPr")), props)
        _read_ppr(ppr, props)
        return props

    def run_props(self, rpr, para_sid: str | None) -> dict:
        props: dict = {}
        _read_rpr(self.rpr_default, props, self)
        for st in self.chain(self.table_style):
            _read_rpr(st.find(w("rPr")), props, self)
        for st in self.chain(para_sid or self.default_para):
            _read_rpr(st.find(w("rPr")), props, self)
        rstyle = _val(rpr.find(w("rStyle"))) if rpr is not None else None
        for st in self.chain(rstyle):
            _read_rpr(st.find(w("rPr")), props, self)
        _read_rpr(rpr, props, self)
        return props


def _theme_fonts(part) -> dict:
    fonts = {}
    try:
        from docx.opc.constants import RELATIONSHIP_TYPE as RT
        for rel in part.rels.values():
            if rel.reltype == RT.THEME:
                from lxml import etree
                root = etree.fromstring(rel.target_part.blob)
                for kind in ("major", "minor"):
                    latin = root.find(f".//{{{A}}}{kind}Font/{{{A}}}latin")
                    if latin is not None and latin.get("typeface"):
                        fonts[kind] = latin.get("typeface")
    except Exception:
        pass
    return fonts


class _Numbering:
    def __init__(self, part):
        self.nums: dict[str, tuple[str, dict]] = {}
        self.abstract: dict[str, dict] = {}
        try:
            el = part.numbering_part.element
        except Exception:
            return
        for an in el.findall(w("abstractNum")):
            levels = {}
            for lvl in an.findall(w("lvl")):
                levels[lvl.get(w("ilvl"))] = {
                    "fmt": _val(lvl.find(w("numFmt"))) or "decimal",
                    "text": _val(lvl.find(w("lvlText"))) or "",
                    "start": int(_val(lvl.find(w("start"))) or 1),
                }
            link = _val(an.find(w("numStyleLink")))
            self.abstract[an.get(w("abstractNumId"))] = {"levels": levels, "link": link}
        for num in el.findall(w("num")):
            overrides = {}
            for ov in num.findall(w("lvlOverride")):
                so = ov.find(w("startOverride"))
                if so is not None:
                    overrides[ov.get(w("ilvl"))] = int(_val(so) or 1)
            self.nums[num.get(w("numId"))] = (_val(num.find(w("abstractNumId"))), overrides)

    def level(self, num_id: str, ilvl: str) -> dict | None:
        if num_id not in self.nums:
            return None
        aid, overrides = self.nums[num_id]
        an = self.abstract.get(aid)
        if an is None:
            return None
        lvl = an["levels"].get(ilvl) or an["levels"].get("0")
        if lvl is None:
            return None
        lvl = dict(lvl)
        if ilvl in overrides:
            lvl["start"] = overrides[ilvl]
        return lvl


def _read_ppr(ppr, props: dict) -> None:
    if ppr is None:
        return
    jc = _val(ppr.find(w("jc")))
    if jc:
        props["align"] = {"left": "left", "start": "left", "center": "center", "right": "right", "end": "right",
                          "both": "justify", "distribute": "justify"}.get(jc, "left")
    ind = ppr.find(w("ind"))
    if ind is not None:
        for key, names in (("left", ("left", "start")), ("right", ("right", "end"))):
            for n in names:
                if ind.get(w(n)) is not None:
                    props[key] = _twips(ind.get(w(n)))
        if ind.get(w("hanging")) is not None:
            props["first"] = -_twips(ind.get(w("hanging")))
        elif ind.get(w("firstLine")) is not None:
            props["first"] = _twips(ind.get(w("firstLine")))
    sp = ppr.find(w("spacing"))
    if sp is not None:
        if sp.get(w("before")) is not None:
            props["before"] = _twips(sp.get(w("before")))
        if sp.get(w("after")) is not None:
            props["after"] = _twips(sp.get(w("after")))
        if sp.get(w("line")) is not None:
            props["line"] = (float(sp.get(w("line"))), sp.get(w("lineRule")) or "auto")
    for key in ("keepNext", "pageBreakBefore", "contextualSpacing"):
        on = _on(ppr.find(w(key)))
        if on is not None:
            props[key] = on
    tabs = ppr.find(w("tabs"))
    if tabs is not None:
        stops = [t for t in tabs.findall(w("tab")) if _val(t) != "clear"]
        props["tabs"] = [(_twips(t.get(w("pos"))), _val(t)) for t in stops]
    num = ppr.find(w("numPr"))
    if num is not None:
        nid = _val(num.find(w("numId")))
        props["num"] = (nid, _val(num.find(w("ilvl"))) or "0") if nid and nid != "0" else None
    shd = ppr.find(w("shd"))
    if shd is not None:
        props["shade"] = _hex(shd.get(w("fill")))


def _read_rpr(rpr, props: dict, styles: _Styles) -> None:
    if rpr is None:
        return
    fonts = rpr.find(w("rFonts"))
    if fonts is not None:
        name = fonts.get(w("ascii")) or fonts.get(w("hAnsi"))
        theme = fonts.get(w("asciiTheme")) or fonts.get(w("hAnsiTheme"))
        if theme and not name:
            name = styles.theme_fonts.get("major" if theme.startswith("major") else "minor")
        if name:
            props["font"] = name
    for key, tag in (("bold", "b"), ("italic", "i"), ("strike", "strike"), ("dstrike", "dstrike"),
                     ("caps", "caps"), ("hidden", "vanish")):
        on = _on(rpr.find(w(tag)))
        if on is not None:
            props[key] = on
    u = rpr.find(w("u"))
    if u is not None:
        props["underline"] = (_val(u) or "single") != "none"
    sz = _val(rpr.find(w("sz")))
    if sz:
        try:
            props["size"] = float(sz) / 2.0
        except ValueError:
            pass
    color = rpr.find(w("color"))
    if color is not None:
        props["color"] = _hex(_val(color))
    hl = _val(rpr.find(w("highlight")))
    if hl:
        props["highlight"] = HIGHLIGHTS.get(hl) if hl != "none" else None
    shd = rpr.find(w("shd"))
    if shd is not None and _hex(shd.get(w("fill"))):
        props.setdefault("highlight", _hex(shd.get(w("fill"))))
    va = _val(rpr.find(w("vertAlign")))
    if va:
        props["valign"] = va


class _Reader:
    def __init__(self, path: Path, assets_import, default_font: tuple[str, float]):
        import docx
        self.path = Path(path)
        self.document = docx.Document(str(path))
        self.part = self.document.part
        self.styles = _Styles(self.document)
        self.import_asset = assets_import
        self.losses: set[str] = set()
        self.qdoc = QTextDocument()
        f = QFont(default_font[0])
        f.setPointSizeF(default_font[1])
        self.qdoc.setDefaultFont(f)
        self.qdoc.setDocumentMargin(0)
        self.images: dict[str, QImage] = {}
        self.lists: dict[tuple, object] = {}     # (numId, ilvl) → QTextList em andamento
        self.footnotes: list[list] = []          # parágrafos das notas de rodapé, na ordem
        self.floating: list[dict] = []           # imagens soltas do Word (viram objetos da nota)
        self._footnote_xml = self._load_notes()
        self.cursor = QTextCursor(self.qdoc)
        self.fresh = True                        # o parágrafo atual ainda está vazio e sem formato

    # ------------------------------------------------------------------ partes
    def _load_notes(self) -> dict:
        from docx.opc.constants import RELATIONSHIP_TYPE as RT
        from lxml import etree
        notes = {}
        for rel in self.part.rels.values():
            if rel.reltype == RT.FOOTNOTES or rel.reltype == RT.ENDNOTES:
                try:
                    root = etree.fromstring(rel.target_part.blob)
                except Exception:
                    continue
                kind = "footnote" if rel.reltype == RT.FOOTNOTES else "endnote"
                for fn in root.findall(w(kind)):
                    if fn.get(w("type")) in (None, "normal"):
                        notes[(kind, fn.get(w("id")))] = fn
            elif rel.reltype == RT.COMMENTS:
                self.losses.add("comments")
        return notes

    # ------------------------------------------------------------------ tudo
    def read(self) -> QTextDocument:
        body = self.document.element.body
        self.block_items(body)
        if self.footnotes:
            self._write_footnotes()
        self._sections(body)
        return self.qdoc

    def block_items(self, parent) -> None:
        for el in parent:
            tag = el.tag
            if tag == w("p"):
                self.paragraph(el)
            elif tag == w("tbl"):
                self.table(el)
            elif tag == w("sdt"):
                content = el.find(w("sdtContent"))
                if content is not None:
                    self.block_items(content)
            elif tag in (w("ins"), w("moveTo")):
                self.losses.add("revisions")
                self.block_items(el)
            elif tag in (w("del"), w("moveFrom")):
                self.losses.add("revisions")
            elif tag == f"{{{MC}}}AlternateContent":
                fb = el.find(f"{{{MC}}}Fallback")
                if fb is not None:
                    self.block_items(fb)
            elif tag == f"{{{M}}}oMathPara":
                self.losses.add("math")
                self._begin_block(QTextBlockFormat(), self._char_format({}))
                self.cursor.insertText(_math_text(el))

    # ------------------------------------------------------------------ parágrafo
    def _begin_block(self, bf: QTextBlockFormat, cf: QTextCharFormat) -> None:
        if self.fresh:
            self.cursor.setBlockFormat(bf)
            self.cursor.setBlockCharFormat(cf)
            self.cursor.setCharFormat(cf)
            self.fresh = False
        else:
            self.cursor.insertBlock(bf, cf)

    def paragraph(self, p, extra_after: list | None = None) -> None:
        ppr = p.find(w("pPr"))
        sid = _val(ppr.find(w("pStyle"))) if ppr is not None else None
        props = self.styles.para_props(ppr, sid)
        named = self.styles.named_style(sid)
        bf = self._block_format(props, named)
        # "não adicionar espaço entre parágrafos do mesmo estilo" (listas do Word usam isso)
        same = getattr(self, "_prev_style", None) == (sid, self.cursor.currentFrame().firstPosition()) and not self.fresh
        if props.get("contextualSpacing") and same:
            bf.setTopMargin(0)
            prev = self.cursor.block()
            pbf = prev.blockFormat()
            pbf.setBottomMargin(0)
            QTextCursor(prev).setBlockFormat(pbf)
        self._prev_style = (sid, None)
        base_run = self.styles.run_props(ppr.find(w("rPr")) if ppr is not None else None, sid)
        self._begin_block(bf, self._char_format(base_run))
        self._list(props, bf)
        self.pending: list = []
        self.first_run = True
        self.inline(p, sid, None)
        self._prev_style = (sid, self.cursor.currentFrame().firstPosition())
        # caixas de texto: o texto delas vem logo depois do parágrafo
        for inner in self.pending:
            for child in inner:
                if child.tag == w("p"):
                    self.paragraph(child)
                elif child.tag == w("tbl"):
                    self.table(child)

    def _block_format(self, props: dict, named: str | None) -> QTextBlockFormat:
        bf = QTextBlockFormat()
        align = props.get("align", "left")
        bf.setAlignment({"center": Qt.AlignmentFlag.AlignHCenter, "right": Qt.AlignmentFlag.AlignRight,
                         "justify": Qt.AlignmentFlag.AlignJustify}.get(align, Qt.AlignmentFlag.AlignLeft)
                        | Qt.AlignmentFlag.AlignAbsolute)
        if not props.get("num"):
            # Qt: margem esquerda + recuo da 1ª linha (negativo = recuo deslocado, como no Word)
            bf.setLeftMargin(max(0.0, props.get("left", 0.0)))
            bf.setTextIndent(props.get("first", 0.0))
        bf.setRightMargin(max(0.0, props.get("right", 0.0)))
        bf.setTopMargin(props.get("before", 0.0))
        bf.setBottomMargin(props.get("after", 0.0))
        line = props.get("line")
        if line:
            value, rule = line
            if rule == "auto":
                if abs(value - 240) > 1:
                    bf.setLineHeight(value / 240 * 100, 1)            # ProportionalHeight
            elif rule == "exact":
                bf.setLineHeight(value / 20, 2)                       # FixedHeight
            else:
                bf.setLineHeight(value / 20, 3)                       # MinimumHeight
        if props.get("pageBreakBefore"):
            bf.setPageBreakPolicy(QTextFormat.PageBreakFlag.PageBreak_AlwaysBefore)
        if props.get("tabs"):
            tabs = []
            for pos, kind in props["tabs"]:
                t = QTextOption.Tab()
                t.position = pos
                t.type = {"right": QTextOption.TabType.RightTab, "end": QTextOption.TabType.RightTab,
                          "center": QTextOption.TabType.CenterTab,
                          "decimal": QTextOption.TabType.DelimiterTab}.get(kind, QTextOption.TabType.LeftTab)
                if t.type == QTextOption.TabType.DelimiterTab:
                    t.delimiter = ","
                tabs.append(t)
            bf.setTabPositions(tabs)
        if props.get("shade"):
            bf.setBackground(QColor(props["shade"]))
        if named:
            from textfmt import NAMED_STYLE_PROP
            bf.setProperty(NAMED_STYLE_PROP, named)
            if HEADING_LEVEL.get(named):
                bf.setHeadingLevel(HEADING_LEVEL[named])
        return bf

    def _list(self, props: dict, bf: QTextBlockFormat) -> None:
        num = props.get("num")
        if not num:
            return
        nid, ilvl = num
        lvl = self.styles.numbering.level(nid, ilvl)
        if lvl is None or lvl["fmt"] == "none":
            return
        level = int(ilvl) if ilvl.isdigit() else 0
        # um item de nível de cima recomeça a contagem dos níveis de baixo (como no Word)
        for key in [k for k in self.lists if k[0] == nid and k[1] > level]:
            del self.lists[key]
        key = (nid, level)
        if key in self.lists:
            self.lists[key].add(self.cursor.block())
            return
        fmt = QTextListFormat()
        if lvl["fmt"] == "bullet":
            text = lvl["text"]
            fmt.setStyle(QTextListFormat.Style.ListCircle if text in ("o", "◦") else
                         QTextListFormat.Style.ListSquare if text in ("§", "", "▪", "■") else
                         QTextListFormat.Style.ListDisc)
        else:
            fmt.setStyle(LIST_STYLES.get(lvl["fmt"], QTextListFormat.Style.ListDecimal))
            fmt.setStart(lvl["start"])
            # "1)", "a)" etc.: o que vem depois do número
            m = re.fullmatch(r"(.*?)%\d(.*)", lvl["text"] or "%1.")
            if m:
                fmt.setNumberPrefix(m.group(1))
                fmt.setNumberSuffix(m.group(2))
        fmt.setIndent(level + 1)
        self.lists[key] = self.cursor.createList(fmt)

    def _char_format(self, props: dict) -> QTextCharFormat:
        cf = QTextCharFormat()
        if props.get("font"):
            cf.setFontFamilies([props["font"]])
        cf.setFontPointSize(props.get("size") or 11.0)
        cf.setFontWeight(QFont.Weight.Bold if props.get("bold") else QFont.Weight.Normal)
        cf.setFontItalic(bool(props.get("italic")))
        cf.setFontUnderline(bool(props.get("underline")))
        cf.setFontStrikeOut(bool(props.get("strike") or props.get("dstrike")))
        if props.get("caps"):
            cf.setFontCapitalization(QFont.Capitalization.AllUppercase)
        cf.setForeground(QBrush(QColor(props.get("color") or "#000000")))
        if props.get("highlight"):
            cf.setBackground(QBrush(QColor(props["highlight"])))
        va = props.get("valign")
        if va == "superscript":
            cf.setVerticalAlignment(QTextCharFormat.VerticalAlignment.AlignSuperScript)
        elif va == "subscript":
            cf.setVerticalAlignment(QTextCharFormat.VerticalAlignment.AlignSubScript)
        return cf

    # ------------------------------------------------------------------ o que há no parágrafo
    def inline(self, parent, sid: str | None, href: str | None) -> None:
        for el in parent:
            tag = el.tag
            if tag == w("r"):
                self.run(el, sid, href)
            elif tag == w("hyperlink"):
                link = None
                rid = el.get(f"{{{R}}}id")
                if rid and rid in self.part.rels:
                    rel = self.part.rels[rid]
                    link = rel.target_ref if rel.is_external else None
                self.inline(el, sid, link if link and re.match(r"^(https?://|mailto:)", link, re.I) else None)
            elif tag in (w("ins"), w("moveTo")):
                self.losses.add("revisions")
                self.inline(el, sid, href)
            elif tag in (w("del"), w("moveFrom")):
                self.losses.add("revisions")
            elif tag in (w("smartTag"), w("customXml"), w("fldSimple"), w("dir"), w("bdo")):
                self.inline(el, sid, href)
            elif tag == w("sdt"):
                content = el.find(w("sdtContent"))
                if content is not None:
                    self.inline(content, sid, href)
            elif tag in (f"{{{M}}}oMath", f"{{{M}}}oMathPara"):
                self.losses.add("math")
                self._text(_math_text(el), self.styles.run_props(None, sid), href)
            elif tag == f"{{{MC}}}AlternateContent":
                choice = el.find(f"{{{MC}}}Choice")
                fb = el.find(f"{{{MC}}}Fallback")
                self.inline(choice if choice is not None else fb if fb is not None else [], sid, href)
            elif tag == w("commentRangeStart"):
                self.losses.add("comments")

    def run(self, r, sid: str | None, href: str | None) -> None:
        rpr = r.find(w("rPr"))
        props = self.styles.run_props(rpr, sid)
        if props.get("hidden"):
            return
        for el in r:
            tag = el.tag
            if tag in (w("t"), w("delText")):
                if tag == w("delText"):
                    continue
                self._text(el.text or "", props, href)
            elif tag == w("tab"):
                self._text("\t", props, href)
            elif tag in (w("br"), w("cr")):
                kind = _val(el, "type")
                if kind == "page":
                    bf = QTextBlockFormat(self.cursor.blockFormat())
                    bf.setPageBreakPolicy(QTextFormat.PageBreakFlag.PageBreak_AlwaysBefore)
                    self.cursor.insertBlock(bf, self._char_format(props))
                    lst = self.cursor.block().textList()
                    if lst is not None:
                        lst.remove(self.cursor.block())
                elif kind != "column":
                    self._text(" ", props, href)
            elif tag == w("noBreakHyphen"):
                self._text("‑", props, href)
            elif tag == w("sym"):
                try:
                    code = int(el.get(w("char")), 16)
                    if code >= 0xF000:
                        code -= 0xF000
                    self._text(chr(code), props, href)
                except (TypeError, ValueError):
                    pass
            elif tag == w("drawing"):
                self.drawing(el, props)
            elif tag == w("pict"):
                self.pict(el, props)
            elif tag == w("object"):
                self.losses.add("objects")
                self.pict(el, props)
            elif tag in (w("footnoteReference"), w("endnoteReference")):
                kind = "footnote" if tag == w("footnoteReference") else "endnote"
                note = self._footnote_xml.get((kind, el.get(w("id"))))
                if note is not None:
                    self.losses.add("footnotes")
                    self.footnotes.append(note)
                    sup = dict(props)
                    sup["valign"] = "superscript"
                    self._text(str(len(self.footnotes)), sup, None)
            elif tag == f"{{{MC}}}AlternateContent":
                choice = el.find(f"{{{MC}}}Choice")
                fb = el.find(f"{{{MC}}}Fallback")
                for part in (choice, fb):
                    if part is None:
                        continue
                    before = len(self.pending)
                    for child in part:
                        if child.tag == w("drawing"):
                            self.drawing(child, props)
                        elif child.tag == w("pict"):
                            self.pict(child, props)
                    if len(self.pending) >= before:
                        break

    def _text(self, text: str, props: dict, href: str | None) -> None:
        if not text:
            return
        cf = self._char_format(props)
        if href:
            cf.setAnchor(True)
            cf.setAnchorHref(href)
            cf.setForeground(QBrush(QColor(props.get("color") or "#2563EB")))
            cf.setFontUnderline(True)
        # ☐ / ☑ no começo do parágrafo: lista de tarefas do Got It!
        if self.first_run and text[:1] in (CHECK_OFF, CHECK_ON, "☒") and not self.cursor.block().text():
            self._make_check(text[0] != CHECK_OFF)
            text = text[1:].lstrip("  \t")
            if not text:
                self.first_run = False
                return
        self.first_run = False
        self.cursor.insertText(text, cf)

    def _make_check(self, checked: bool) -> None:
        block = self.cursor.block()
        lst = block.textList()
        if lst is None:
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

    # ------------------------------------------------------------------ imagens
    def drawing(self, el, props: dict) -> None:
        holder = el[0] if len(el) else None
        if holder is None:
            return
        floating = holder.tag == f"{{{WP}}}anchor"
        txbx = holder.findall(f".//{{{WPS}}}txbx/{{{W}}}txbxContent")
        if txbx:
            self.losses.add("textboxes")
            self.pending.extend(txbx)
        if holder.find(f".//{{{A}}}graphicData[@uri='http://schemas.openxmlformats.org/drawingml/2006/chart']") is not None \
                or holder.find(".//{http://schemas.openxmlformats.org/drawingml/2006/diagram}relIds") is not None:
            self.losses.add("charts")
        blip = holder.find(f".//{{{A}}}blip")
        extent = holder.find(f"{{{WP}}}extent")
        if blip is None:
            if not txbx and holder.find(f".//{{{WPS}}}wsp") is not None:
                self.losses.add("textboxes")
            return
        rid = blip.get(f"{{{R}}}embed")
        w_pt = h_pt = 0.0
        if extent is not None:
            w_pt = int(extent.get("cx", "0")) / EMU_PER_PT
            h_pt = int(extent.get("cy", "0")) / EMU_PER_PT
        if floating and self._floating(holder, rid, w_pt, h_pt):
            return
        if floating:
            self.losses.add("floating")
        self._image(rid, w_pt, h_pt, props)

    def _floating(self, anchor, rid: str | None, w_pt: float, h_pt: float) -> bool:
        """Imagem solta do Word (presa à página, à margem ou ao parágrafo) → imagem solta na nota,
        no mesmo lugar. A página certa só se sabe depois de diagramar o texto (``place_floating``)."""
        if not rid or rid not in self.part.rels or self.part.rels[rid].is_external or w_pt <= 0 or h_pt <= 0:
            return False
        pos = {}
        for axis in ("H", "V"):
            el = anchor.find(f"{{{WP}}}position{axis}")
            if el is None:
                return False
            off = el.find(f"{{{WP}}}posOffset")
            align = el.find(f"{{{WP}}}align")
            pos[axis] = (el.get("relativeFrom") or "page",
                         int(off.text) / EMU_PER_PT if off is not None and off.text else None,
                         align.text if align is not None else None)
        blob = self.part.rels[rid].target_part.blob
        if QImage.fromData(blob).isNull():
            return False
        ext = Path(str(self.part.rels[rid].target_part.partname)).suffix.lower() or ".png"
        digest = self.import_asset(blob, ext)
        wraps = anchor.find(f"{{{WP}}}wrapNone") is None and anchor.get("behindDoc") not in ("1", "true")
        self.floating.append({"block": self.cursor.block().blockNumber(), "pos": pos, "w": w_pt, "h": h_pt,
                              "asset": digest, "wrap": wraps})
        return True

    def pict(self, el, props: dict) -> None:
        box = el.findall(f".//{{{V}}}textbox/{{{W}}}txbxContent")
        if box:
            self.losses.add("textboxes")
            self.pending.extend(box)
        data = el.find(f".//{{{V}}}imagedata")
        if data is None:
            return
        rid = data.get(f"{{{R}}}id")
        shape = el.find(f".//{{{V}}}shape")
        w_pt = h_pt = 0.0
        if shape is not None:
            style = shape.get("style") or ""
            mw = re.search(r"width:\s*([\d.]+)pt", style)
            mh = re.search(r"height:\s*([\d.]+)pt", style)
            w_pt = float(mw.group(1)) if mw else 0.0
            h_pt = float(mh.group(1)) if mh else 0.0
        self._image(rid, w_pt, h_pt, props)

    def _image(self, rid: str | None, w_pt: float, h_pt: float, props: dict) -> None:
        if not rid or rid not in self.part.rels:
            return
        rel = self.part.rels[rid]
        if rel.is_external:
            return
        blob = rel.target_part.blob
        img = QImage.fromData(blob)
        if img.isNull():
            return                                  # EMF/WMF e outros formatos que o Qt não lê
        ext = Path(str(rel.target_part.partname)).suffix.lower() or ".png"
        digest = self.import_asset(blob, ext)
        name = ASSET_SCHEME + digest
        self.qdoc.addResource(QTextDocument.ResourceType.ImageResource, QUrl(name), img)
        self.images[digest] = img
        if w_pt <= 0 or h_pt <= 0:
            w_pt, h_pt = img.width() * 0.75, img.height() * 0.75
        fmt = QTextImageFormat()
        fmt.setName(name)
        fmt.setWidth(w_pt)
        fmt.setHeight(h_pt)
        self.first_run = False
        self.cursor.insertImage(fmt)

    # ------------------------------------------------------------------ tabelas
    def table(self, tbl) -> None:
        grid = [_twips(g.get(w("w"))) for g in tbl.findall(f"{w('tblGrid')}/{w('gridCol')}")]
        rows = tbl.findall(w("tr"))
        if not rows:
            return
        # mapa das células: (linha, coluna) → (tc, colspan); vMerge="continue" estende a de cima
        layout: list[list] = []
        ncols = len(grid)
        for tr in rows:
            col = 0
            row = []
            for tc in tr.findall(w("tc")):
                tcpr = tc.find(w("tcPr"))
                span = int(_val(tcpr.find(w("gridSpan"))) or 1) if tcpr is not None else 1
                vm = tcpr.find(w("vMerge")) if tcpr is not None else None
                cont = vm is not None and (_val(vm) or "continue") == "continue"
                row.append((col, span, tc, cont))
                col += span
            ncols = max(ncols, col)
            layout.append(row)
        if ncols == 0:
            return
        if self.fresh:
            self.fresh = False
        fmt = QTextTableFormat()
        fmt.setBorder(1)
        fmt.setBorderBrush(QBrush(QColor("#000000")))
        fmt.setBorderStyle(QTextFrameFormat.BorderStyle.BorderStyle_Solid)
        fmt.setBorderCollapse(True)
        fmt.setCellPadding(4)
        fmt.setCellSpacing(0)
        if len(grid) == ncols and sum(grid) > 0:
            fmt.setColumnWidthConstraints([QTextLength(QTextLength.Type.FixedLength, g) for g in grid])
        else:
            fmt.setWidth(QTextLength(QTextLength.Type.PercentageLength, 100))
            fmt.setColumnWidthConstraints([QTextLength(QTextLength.Type.PercentageLength, 100 / ncols)] * ncols)
        jc = _val(tbl.find(f"{w('tblPr')}/{w('jc')}"))
        if jc == "center":
            fmt.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        elif jc in ("right", "end"):
            fmt.setAlignment(Qt.AlignmentFlag.AlignRight)
        table = self.cursor.insertTable(len(rows), ncols, fmt)
        outer_lists = self.lists
        outer_style = self.styles.table_style
        self.styles.table_style = _val(tbl.find(f"{w('tblPr')}/{w('tblStyle')}"))
        merges = []
        for r, row in enumerate(layout):
            for col, span, tc, cont in row:
                if col >= ncols:
                    continue
                if cont:
                    # mesclada com a de cima: aumenta a altura da célula de origem
                    for m in merges:
                        if m[1] == col and m[0] + m[2] == r:
                            m[2] += 1
                            break
                    continue
                merges.append([r, col, 1, min(span, ncols - col)])
                cell = table.cellAt(r, col)
                tcpr = tc.find(w("tcPr"))
                shd = tcpr.find(w("shd")) if tcpr is not None else None
                if shd is not None and _hex(shd.get(w("fill"))):
                    cf = cell.format().toTableCellFormat()
                    cf.setBackground(QColor(_hex(shd.get(w("fill")))))
                    cell.setFormat(cf)
                va = _val(tcpr.find(w("vAlign"))) if tcpr is not None else None
                if va in ("center", "bottom"):
                    cf = cell.format().toTableCellFormat()
                    cf.setVerticalAlignment(QTextCharFormat.VerticalAlignment.AlignMiddle if va == "center"
                                           else QTextCharFormat.VerticalAlignment.AlignBottom)
                    cell.setFormat(cf)
                self.cursor = cell.firstCursorPosition()
                self.fresh = True
                self.lists = {}
                self.block_items(tc)
        self.lists = outer_lists
        self.styles.table_style = outer_style
        self._prev_style = None
        for r, c, rs, cs in merges:
            if rs > 1 or cs > 1:
                table.mergeCells(r, c, rs, cs)
        self.cursor = table.lastCursorPosition()
        self.cursor.movePosition(QTextCursor.MoveOperation.NextBlock)
        self.fresh = True

    # ------------------------------------------------------------------ notas de rodapé
    def _write_footnotes(self) -> None:
        self.lists = {}
        bf = QTextBlockFormat()
        bf.setTopMargin(18)
        bf.setBottomMargin(6)
        cf = self._char_format({"bold": True, "size": 12})
        self._begin_block(bf, cf)
        self.cursor.insertText("Notas", cf)
        for i, note in enumerate(self.footnotes, 1):
            first = True
            for p in note.findall(w("p")):
                self.paragraph(p)
                if first:
                    c = QTextCursor(self.cursor.block())
                    c.insertText(f"{i}. ", self._char_format({"size": 10}))
                    first = False

    # ------------------------------------------------------------------ página, cabeçalho e rodapé
    def _sections(self, body) -> None:
        sects = body.findall(f".//{w('sectPr')}")
        sizes = {(s.find(w("pgSz")).get(w("w")), s.find(w("pgSz")).get(w("h"))) for s in sects if s.find(w("pgSz")) is not None}
        if len(sizes) > 1:
            self.losses.add("sections")
        cols = body.find(f"{w('sectPr')}/{w('cols')}")
        if cols is not None and int(cols.get(w("num")) or 1) > 1:
            self.losses.add("columns")

    def page_setup(self) -> dict:
        sect = self.document.sections[-1]
        out: dict = {}
        if sect.page_width and sect.page_height:
            out["size"] = {"width": sect.page_width.pt, "height": sect.page_height.pt}
        margins = {}
        for key, val in (("top", sect.top_margin), ("bottom", sect.bottom_margin), ("left", sect.left_margin),
                         ("right", sect.right_margin)):
            if val is not None:
                margins[key] = abs(val.pt)
        if len(margins) == 4:
            out["margins"] = margins
        numbers = None
        for key, hf in (("header", sect.header), ("footer", sect.footer)):
            band, has_page = self._band(hf)
            if has_page and numbers is None:
                numbers = {"position": key, "alignment": has_page["alignment"], "format": has_page["format"],
                           "start": 1, "skipFirst": bool(sect.different_first_page_header_footer), "size": has_page["size"]}
                pgnum = sect._sectPr.find(w("pgNumType"))
                if pgnum is not None and pgnum.get(w("start")):
                    numbers["start"] = int(pgnum.get(w("start")))
            out[key] = band
        out["pageNumbers"] = numbers
        return out

    def _band(self, hf):
        """Cabeçalho/rodapé do Word → faixa do Got It! (texto numa linha, imagem, número)."""
        try:
            if hf.is_linked_to_previous and not hf._has_definition:
                return None, None
            el = hf._element
        except Exception:
            return None, None
        texts, align, size, image, page = [], "center", None, None, None
        part = hf.part
        for p in el.iter(w("p")):
            buf = []
            instr_page = False
            numpages = False
            for node in p.iter():
                if node.tag == w("t") and node.text:
                    buf.append(node.text)
                    if size is None:
                        rpr = node.getparent().find(w("rPr"))
                        sz = _val(rpr.find(w("sz"))) if rpr is not None else None
                        size = float(sz) / 2 if sz else None
                elif node.tag in (w("tab"), w("ptab")):
                    buf.append("   ")
                elif node.tag == w("instrText") and node.text:
                    if re.search(r"\bNUMPAGES\b", node.text):
                        numpages = True
                    elif re.search(r"\bPAGE\b", node.text):
                        instr_page = True
                elif node.tag == w("fldSimple"):
                    instr = node.get(w("instr")) or ""
                    if re.search(r"\bNUMPAGES\b", instr):
                        numpages = True
                    elif re.search(r"\bPAGE\b", instr):
                        instr_page = True
                elif node.tag == f"{{{A}}}blip" and image is None:
                    rid = node.get(f"{{{R}}}embed")
                    if rid and rid in part.rels and not part.rels[rid].is_external:
                        blob = part.rels[rid].target_part.blob
                        if not QImage.fromData(blob).isNull():
                            ext = Path(str(part.rels[rid].target_part.partname)).suffix.lower() or ".png"
                            image = self.import_asset(blob, ext)
            jc = _val(p.find(f"{w('pPr')}/{w('jc')}"))
            p_align = {"right": "trailing", "end": "trailing", "left": "leading", "start": "leading",
                       "both": "leading"}.get(jc or "", "center" if jc == "center" else "leading")
            line = re.sub(r" {4,}", "   ", "".join(buf)).strip()
            if instr_page:
                # o texto que o Word guardou para o campo é o número de uma página: tira os dígitos
                rest = re.sub(r"\d+", "", line).strip(" -–/")
                fmt = "page_of" if numpages and "de" in rest.lower() else "slash" if numpages else \
                    "page" if rest.lower().startswith("pág") else "dash" if "–" in line or "-" in line else "n"
                page = {"alignment": p_align, "format": fmt, "size": int(size or 11)}
                continue
            if line:
                texts.append(line)
                align = p_align
        if not texts and image is None:
            return None, page
        band = {"text": "  ".join(texts), "alignment": align, "height": 36.0, "fontSize": float(size or 10),
                "image": image, "pdf": None}
        return band, page


def _math_text(el) -> str:
    return "".join(t.text or "" for t in el.iter(f"{{{M}}}t"))


def read_docx(path: str | Path, import_asset, default_font=("Calibri", 11.0)) -> ImportResult:
    """Abre o .docx e devolve uma nota nova (ainda não gravada) e o que ficou de fora.

    ``import_asset(bytes, ext) -> sha256`` grava as imagens na biblioteca de mídias."""
    path = Path(path)
    reader = _Reader(path, import_asset, default_font)
    qdoc = reader.read()
    title = path.stem
    doc = model.new_document(title)
    setup = reader.page_setup()
    canvas = doc["canvas"]
    if setup.get("size"):
        canvas["size"] = setup["size"]
    if setup.get("margins"):
        canvas["margins"] = setup["margins"]
    canvas["header"] = setup.get("header")
    canvas["footer"] = setup.get("footer")
    canvas["pageNumbers"] = setup.get("pageNumbers")
    if reader.floating:
        _place_floating(doc, qdoc, reader.floating)
    text = qdoc.toPlainText()
    doc["story"] = {"html": qdoc.toHtml() if text.strip() or reader.images or qdoc.rootFrame().childFrames() else "",
                    "text": text}
    stat = path.stat()
    doc["source"] = {"kind": "docx", "path": str(path), "mtime": stat.st_mtime, "size": stat.st_size,
                     "losses": sorted(reader.losses)}
    losses = [LOSS_TEXT[k] for k in sorted(reader.losses) if k in LOSS_TEXT]
    return ImportResult(doc, losses)


def _place_floating(doc: dict, qdoc: QTextDocument, floating: list[dict]) -> None:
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
    for i, f in enumerate(floating):
        block = probe.findBlockByNumber(f["block"])
        top = layout.blockBoundingRect(block).top() if block.isValid() else 0.0
        page = int(max(0.0, top) // ph)
        para_y = top - page * ph
        (hrel, hoff, halign), (vrel, voff, valign) = f["pos"]["H"], f["pos"]["V"]
        w_, h_ = f["w"], f["h"]
        if hrel == "page":
            x0, span = 0.0, pw
        else:
            x0, span = margins["left"], text_w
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
            "z": i + 1, "asset": f["asset"], "caption": "", "wrap": bool(f["wrap"])})


def attach_images(qdoc: QTextDocument, assets) -> int:
    """Carrega no documento as imagens do texto (``gotit-asset:<sha256>``). Devolve quantas."""
    html_names = set()
    block = qdoc.begin()
    while block.isValid():
        it = block.begin()
        while not it.atEnd():
            frag = it.fragment()
            if frag.isValid() and frag.charFormat().isImageFormat():
                name = frag.charFormat().toImageFormat().name()
                if name.startswith(ASSET_SCHEME):
                    html_names.add(name)
            it += 1
        block = block.next()
    count = 0
    for name in html_names:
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
                    path = self.assets.path(band["image"]) if self.assets else None
                    if path and path.exists():
                        try:
                            h = float(band.get("height") or 36)
                            p.add_run().add_picture(str(path), height=Pt(h * 0.9))
                            if band.get("text"):
                                p.add_run("  ")
                        except Exception:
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
                parts = {"n": ["PAGE"], "page": ["Página ", "PAGE"], "page_of": ["Página ", "PAGE", " de ", "NUMPAGES"],
                         "dash": ["– ", "PAGE", " –"], "slash": ["PAGE", "/", "NUMPAGES"]}.get(fmt, ["PAGE"])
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
        if name.startswith(ASSET_SCHEME) and self.assets is not None:
            path = self.assets.path(name[len(ASSET_SCHEME):])
            if path and path.exists():
                data = path.read_bytes()
                if path.suffix.lower() not in (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff"):
                    data = None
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
