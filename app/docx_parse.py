"""Leitura de um .docx sem o Qt: roda no leitor isolado (sandbox_worker, operação "docx").

O arquivo do Word é um arquivo recebido como qualquer outro (G02 do plano de segurança): quem
interpreta o ZIP e o XML (python-docx e lxml) é o leitor isolado, preso no AppContainer. Daqui sai só
um modelo simples (dicionários, listas, textos e números, em JSON) e as imagens como bytes, que a
janela ainda manda ao leitor de imagens antes de usar (``docx_io.read_docx``).

Formatação já resolvida como no Word: padrões do documento → estilo da tabela → estilo do parágrafo →
estilo do caractere → formatação direta.

Modelo (``parse`` devolve ``(modelo, imagens)``):

- ``body``: lista de itens. Parágrafo: ``{"t": "p", "b": {...}, "style": "heading1"|None,
  "list": {"id", "lvl", "fmt", "text", "start"}|None, "check": None|0|1, "c": [...]}``; conteúdo:
  ``["t", texto, {letra}, link|None]``, ``["img", índice, largura, altura]``, ``["page"]``.
  Tabela: ``{"t": "tbl", "cols": [...], "n": colunas, "rows": linhas, "align", "cells": [{"r", "c",
  "rs", "cs", "bg", "va", "body": [...]}]}``.
- ``page`` (tamanho e margens), ``header``/``footer`` (texto, alinhamento, tamanho, imagem),
  ``numbers`` (número de página), ``floating`` (imagens soltas: item do corpo, posição, tamanho),
  ``losses`` (o que não vem).
"""

from __future__ import annotations

import io
import re
import zipfile

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
WP = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
V = "urn:schemas-microsoft-com:vml"
MC = "http://schemas.openxmlformats.org/markup-compatibility/2006"
M = "http://schemas.openxmlformats.org/officeDocument/2006/math"
WPS = "http://schemas.microsoft.com/office/word/2010/wordprocessingShape"
EMU_PER_PT = 12700
CHECK_OFF, CHECK_ON = "☐", "☑"

# limites (um arquivo montado para travar o leitor esbarra neles antes)
MAX_FILE = 200 * 1024 * 1024
MAX_UNZIPPED = 600 * 1024 * 1024
MAX_ENTRIES = 10_000
MAX_IMAGES = 400
MAX_IMAGE_BYTES = 40 * 1024 * 1024
MAX_DEPTH = 8                       # tabelas dentro de tabelas

HIGHLIGHTS = {
    "yellow": "#FFFF00", "green": "#00FF00", "cyan": "#00FFFF", "magenta": "#FF00FF", "blue": "#0000FF",
    "red": "#FF0000", "darkBlue": "#000080", "darkCyan": "#008080", "darkGreen": "#008000",
    "darkMagenta": "#800080", "darkRed": "#800000", "darkYellow": "#808000", "darkGray": "#808080",
    "lightGray": "#C0C0C0", "black": "#000000", "white": "#FFFFFF",
}
WORD_STYLES = {"title": "title", "subtitle": "subtitle", "heading 1": "heading1", "heading 2": "heading2",
               "heading 3": "heading2", "heading 4": "heading2", "quote": "quote", "intense quote": "quote"}


def w(tag: str) -> str:
    return f"{{{W}}}{tag}"


def _val(el, attr: str = "val", ns: str = W):
    return None if el is None else el.get(f"{{{ns}}}{attr}")


def _on(el) -> bool | None:
    if el is None:
        return None
    v = _val(el)
    return v is None or v.lower() not in ("0", "false", "off", "none")


def _twips(v) -> float:
    try:
        return max(-50000.0, min(50000.0, float(v) / 20.0))
    except (TypeError, ValueError):
        return 0.0


def _hex(v: str | None) -> str | None:
    if not v or v.lower() == "auto" or not re.fullmatch(r"[0-9A-Fa-f]{6}", v):
        return None
    return "#" + v.upper()


def check_zip(data: bytes) -> None:
    """Recusa arquivos grandes demais ou "bombas" de compressão antes de abrir o XML."""
    if len(data) > MAX_FILE:
        raise ValueError("arquivo grande demais")
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        infos = z.infolist()
        if len(infos) > MAX_ENTRIES:
            raise ValueError("arquivo com partes demais")
        if sum(i.file_size for i in infos) > MAX_UNZIPPED:
            raise ValueError("arquivo descompactado grande demais")
        if "word/document.xml" not in {i.filename for i in infos} and \
                not any(i.filename.lower().endswith("document.xml") for i in infos):
            raise ValueError("não é um documento do Word")


# ---------------------------------------------------------------------- estilos
class _Styles:
    def __init__(self, document):
        self.by_id: dict[str, object] = {}
        self.default_para = None
        self.rpr_default = None
        self.ppr_default = None
        self.table_style: str | None = None
        part = document.part
        try:
            styles_el = part.styles.element
        except Exception:  # noqa: BLE001
            styles_el = None
        if styles_el is not None:
            for st in styles_el.findall(w("style")):
                sid = st.get(w("styleId"))
                self.by_id[sid] = st
                if st.get(w("default")) in ("1", "true") and st.get(w("type")) == "paragraph":
                    self.default_para = sid
            dd = styles_el.find(w("docDefaults"))
            if dd is not None:
                self.rpr_default = dd.find(f"{w('rPrDefault')}/{w('rPr')}")
                self.ppr_default = dd.find(f"{w('pPrDefault')}/{w('pPr')}")
        self.theme_fonts = _theme_fonts(part)
        self.numbering = _Numbering(part)

    def chain(self, sid: str | None) -> list:
        out, seen = [], set()
        while sid and sid in self.by_id and sid not in seen and len(seen) < 50:
            seen.add(sid)
            st = self.by_id[sid]
            out.append(st)
            sid = _val(st.find(w("basedOn")))
        return list(reversed(out))

    def named_style(self, sid: str | None) -> str | None:
        for st in reversed(self.chain(sid)):
            name = (_val(st.find(w("name"))) or "").lower()
            if name in WORD_STYLES:
                return WORD_STYLES[name]
        return None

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
        from lxml import etree
        for rel in part.rels.values():
            if rel.reltype == RT.THEME:
                root = etree.fromstring(rel.target_part.blob, etree.XMLParser(resolve_entities=False, no_network=True))
                for kind in ("major", "minor"):
                    latin = root.find(f".//{{{A}}}{kind}Font/{{{A}}}latin")
                    if latin is not None and latin.get("typeface"):
                        fonts[kind] = latin.get("typeface")[:64]
    except Exception:  # noqa: BLE001
        pass
    return fonts


class _Numbering:
    def __init__(self, part):
        self.nums: dict[str, tuple[str, dict]] = {}
        self.abstract: dict[str, dict] = {}
        try:
            el = part.numbering_part.element
        except Exception:  # noqa: BLE001
            return
        for an in el.findall(w("abstractNum")):
            levels = {}
            for lvl in an.findall(w("lvl")):
                try:
                    start = int(_val(lvl.find(w("start"))) or 1)
                except ValueError:
                    start = 1
                levels[lvl.get(w("ilvl"))] = {"fmt": _val(lvl.find(w("numFmt"))) or "decimal",
                                              "text": (_val(lvl.find(w("lvlText"))) or "")[:20], "start": start}
            self.abstract[an.get(w("abstractNumId"))] = levels
        for num in el.findall(w("num")):
            overrides = {}
            for ov in num.findall(w("lvlOverride")):
                so = ov.find(w("startOverride"))
                if so is not None:
                    try:
                        overrides[ov.get(w("ilvl"))] = int(_val(so) or 1)
                    except ValueError:
                        pass
            self.nums[num.get(w("numId"))] = (_val(num.find(w("abstractNumId"))), overrides)

    def level(self, num_id: str, ilvl: str) -> dict | None:
        if num_id not in self.nums:
            return None
        aid, overrides = self.nums[num_id]
        levels = self.abstract.get(aid)
        if not levels:
            return None
        lvl = levels.get(ilvl) or levels.get("0")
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
            props["before"] = max(0.0, _twips(sp.get(w("before"))))
        if sp.get(w("after")) is not None:
            props["after"] = max(0.0, _twips(sp.get(w("after"))))
        if sp.get(w("line")) is not None:
            try:
                props["line"] = [max(1.0, min(20000.0, float(sp.get(w("line"))))), sp.get(w("lineRule")) or "auto"]
            except ValueError:
                pass
    for key in ("keepNext", "pageBreakBefore", "contextualSpacing"):
        on = _on(ppr.find(w(key)))
        if on is not None:
            props[key] = on
    tabs = ppr.find(w("tabs"))
    if tabs is not None:
        props["tabs"] = [[_twips(t.get(w("pos"))), _val(t) or "left"] for t in tabs.findall(w("tab"))
                         if _val(t) != "clear"][:40]
    num = ppr.find(w("numPr"))
    if num is not None:
        nid = _val(num.find(w("numId")))
        props["num"] = [nid, _val(num.find(w("ilvl"))) or "0"] if nid and nid != "0" else None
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
            props["font"] = name[:64]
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
            props["size"] = max(1.0, min(1638.0, float(sz) / 2.0))
        except ValueError:
            pass
    color = rpr.find(w("color"))
    if color is not None:
        props["color"] = _hex(_val(color))
    hl = _val(rpr.find(w("highlight")))
    if hl:
        props["hl"] = HIGHLIGHTS.get(hl) if hl != "none" else None
    shd = rpr.find(w("shd"))
    if shd is not None and _hex(shd.get(w("fill"))):
        props.setdefault("hl", _hex(shd.get(w("fill"))))
    va = _val(rpr.find(w("vertAlign")))
    if va in ("superscript", "subscript", "baseline"):
        props["va"] = va


def _letters(props: dict) -> dict:
    """Só o que a nota usa da letra (o resto do Word fica de fora)."""
    out = {}
    for k in ("font", "size", "bold", "italic", "underline", "caps", "color", "hl", "va"):
        if props.get(k) not in (None, False):
            out[k] = props[k]
    if props.get("strike") or props.get("dstrike"):
        out["strike"] = True
    return out


def _block(props: dict) -> dict:
    out = {}
    for k in ("align", "left", "right", "first", "before", "after", "line", "tabs", "shade"):
        if props.get(k) not in (None, [], ""):
            out[k] = props[k]
    if props.get("pageBreakBefore"):
        out["pb"] = True
    if props.get("keepNext"):
        out["keep"] = True
    return out


def _math_text(el) -> str:
    return "".join(t.text or "" for t in el.iter(f"{{{M}}}t"))


# ---------------------------------------------------------------------- leitura
class _Parser:
    def __init__(self, data: bytes):
        import docx
        check_zip(data)
        self.document = docx.Document(io.BytesIO(data))
        self.part = self.document.part
        self.styles = _Styles(self.document)
        self.losses: set[str] = set()
        self.images: list[bytes] = []
        self._image_index: dict[int, int] = {}
        self.floating: list[dict] = []
        self.footnotes: list = []
        self._notes = self._load_notes()
        self.depth = 0
        self.top_index = 0                   # item do corpo em que estamos (para as imagens soltas)

    def _load_notes(self) -> dict:
        from docx.opc.constants import RELATIONSHIP_TYPE as RT
        from lxml import etree
        notes = {}
        for rel in self.part.rels.values():
            if rel.reltype in (RT.FOOTNOTES, RT.ENDNOTES):
                try:
                    root = etree.fromstring(rel.target_part.blob,
                                            etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False))
                except Exception:  # noqa: BLE001
                    continue
                kind = "footnote" if rel.reltype == RT.FOOTNOTES else "endnote"
                for fn in root.findall(w(kind)):
                    if fn.get(w("type")) in (None, "normal"):
                        notes[(kind, fn.get(w("id")))] = fn
            elif rel.reltype == RT.COMMENTS:
                self.losses.add("comments")
        return notes

    def parse(self) -> dict:
        body = self.document.element.body
        items: list = []
        self.block_items(body, items, top=True)
        if self.footnotes:
            items.extend(self._footnote_items())
        model = {"body": items, "floating": self.floating}
        model.update(self._page())
        model["losses"] = sorted(self.losses)
        return model

    def block_items(self, parent, out: list, top: bool = False) -> None:
        for el in parent:
            if top:
                self.top_index = len(out)
            tag = el.tag
            if tag == w("p"):
                self.paragraph(el, out)
            elif tag == w("tbl"):
                self.table(el, out)
            elif tag == w("sdt"):
                content = el.find(w("sdtContent"))
                if content is not None:
                    self.block_items(content, out, top)
            elif tag in (w("ins"), w("moveTo")):
                self.losses.add("revisions")
                self.block_items(el, out, top)
            elif tag in (w("del"), w("moveFrom")):
                self.losses.add("revisions")
            elif tag == f"{{{MC}}}AlternateContent":
                fb = el.find(f"{{{MC}}}Fallback")
                if fb is not None:
                    self.block_items(fb, out, top)
            elif tag == f"{{{M}}}oMathPara":
                self.losses.add("math")
                out.append({"t": "p", "b": {}, "c": [["t", _math_text(el), _letters(self.styles.run_props(None, None)), None]]})

    # ------------------------------------------------------------------ parágrafo
    def paragraph(self, p, out: list) -> None:
        ppr = p.find(w("pPr"))
        sid = _val(ppr.find(w("pStyle"))) if ppr is not None else None
        props = self.styles.para_props(ppr, sid)
        item = {"t": "p", "b": _block(props), "style": self.styles.named_style(sid), "c": [], "check": None}
        item["base"] = _letters(self.styles.run_props(ppr.find(w("rPr")) if ppr is not None else None, sid))
        num = props.get("num")
        if num:
            lvl = self.styles.numbering.level(num[0], num[1])
            if lvl and lvl["fmt"] != "none":
                level = int(num[1]) if str(num[1]).isdigit() else 0
                item["list"] = {"id": str(num[0])[:20], "lvl": max(0, min(8, level)), "fmt": lvl["fmt"][:20],
                                "text": lvl["text"], "start": max(0, min(100000, lvl["start"]))}
                for k in ("left", "first"):
                    item["b"].pop(k, None)
        # "não adicionar espaço entre parágrafos do mesmo estilo"
        prev = out[-1] if out else None
        if props.get("contextualSpacing") and prev is not None and prev.get("t") == "p" and prev.get("_sid") == sid:
            item["b"]["before"] = 0.0
            prev["b"]["after"] = 0.0
        item["_sid"] = sid
        self.pending: list = []
        self.current = item
        self.inline(p, sid, None)
        out.append(item)
        for inner in self.pending:
            self.block_items(inner, out)

    def inline(self, parent, sid, href) -> None:
        for el in parent:
            tag = el.tag
            if tag == w("r"):
                self.run(el, sid, href)
            elif tag == w("hyperlink"):
                link = None
                rid = el.get(f"{{{R}}}id")
                if rid and rid in self.part.rels and self.part.rels[rid].is_external:
                    link = self.part.rels[rid].target_ref
                ok = link if link and re.match(r"^(https?://|mailto:)", link, re.I) and len(link) < 2048 else None
                self.inline(el, sid, ok)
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

    def run(self, r, sid, href) -> None:
        props = self.styles.run_props(r.find(w("rPr")), sid)
        if props.get("hidden"):
            return
        for el in r:
            tag = el.tag
            if tag == w("t"):
                self._text(el.text or "", props, href)
            elif tag == w("tab"):
                self._text("\t", props, href)
            elif tag in (w("br"), w("cr")):
                kind = _val(el, "type")
                if kind == "page":
                    self.current["c"].append(["page"])
                elif kind != "column":
                    self._text(" ", props, href)
            elif tag == w("noBreakHyphen"):
                self._text("‑", props, href)
            elif tag == w("sym"):
                try:
                    code = int(el.get(w("char")), 16)
                    if code >= 0xF000:
                        code -= 0xF000
                    if 0x20 <= code < 0x110000:
                        self._text(chr(code), props, href)
                except (TypeError, ValueError):
                    pass
            elif tag == w("drawing"):
                self.drawing(el)
            elif tag in (w("pict"), w("object")):
                if tag == w("object"):
                    self.losses.add("objects")
                self.pict(el)
            elif tag in (w("footnoteReference"), w("endnoteReference")):
                kind = "footnote" if tag == w("footnoteReference") else "endnote"
                note = self._notes.get((kind, el.get(w("id"))))
                if note is not None:
                    self.losses.add("footnotes")
                    self.footnotes.append(note)
                    sup = dict(props)
                    sup["va"] = "superscript"
                    self._text(str(len(self.footnotes)), sup, None)
            elif tag == f"{{{MC}}}AlternateContent":
                for part in (el.find(f"{{{MC}}}Choice"), el.find(f"{{{MC}}}Fallback")):
                    if part is None:
                        continue
                    found = False
                    for child in part:
                        if child.tag == w("drawing"):
                            self.drawing(child)
                            found = True
                        elif child.tag == w("pict"):
                            self.pict(child)
                            found = True
                    if found:
                        break

    def _text(self, text: str, props: dict, href) -> None:
        if not text:
            return
        c = self.current["c"]
        if not any(x[0] in ("t", "img") for x in c) and text[:1] in (CHECK_OFF, CHECK_ON, "☒") \
                and self.current["check"] is None and not self.current.get("list"):
            self.current["check"] = 0 if text[0] == CHECK_OFF else 1
            text = text[1:].lstrip("  \t")
            if not text:
                return
        letters = _letters(props)
        if c and c[-1][0] == "t" and c[-1][2] == letters and c[-1][3] == href:
            c[-1][1] += text
        else:
            c.append(["t", text, letters, href])

    # ------------------------------------------------------------------ imagens
    def _blob(self, rid) -> int | None:
        if not rid or rid not in self.part.rels or self.part.rels[rid].is_external:
            return None
        part = self.part.rels[rid].target_part
        key = id(part)
        if key in self._image_index:
            return self._image_index[key]
        blob = part.blob
        ext = str(part.partname).rsplit(".", 1)[-1].lower()
        if ext in ("emf", "wmf", "svg") or len(blob) > MAX_IMAGE_BYTES or len(self.images) >= MAX_IMAGES:
            self.losses.add("images")
            return None
        self.images.append(bytes(blob))
        self._image_index[key] = len(self.images) - 1
        return len(self.images) - 1

    def drawing(self, el) -> None:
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
        if blip is None:
            if not txbx and holder.find(f".//{{{WPS}}}wsp") is not None:
                self.losses.add("textboxes")
            return
        extent = holder.find(f"{{{WP}}}extent")
        w_pt = h_pt = 0.0
        if extent is not None:
            try:
                w_pt = int(extent.get("cx", "0")) / EMU_PER_PT
                h_pt = int(extent.get("cy", "0")) / EMU_PER_PT
            except ValueError:
                pass
        index = self._blob(blip.get(f"{{{R}}}embed"))
        if index is None:
            return
        if floating and self.depth == 0 and w_pt > 0 and h_pt > 0:
            pos = {}
            for axis in ("H", "V"):
                p = holder.find(f"{{{WP}}}position{axis}")
                if p is None:
                    break
                off = p.find(f"{{{WP}}}posOffset")
                align = p.find(f"{{{WP}}}align")
                try:
                    value = int(off.text) / EMU_PER_PT if off is not None and off.text else None
                except ValueError:
                    value = None
                pos[axis] = [(p.get("relativeFrom") or "page")[:20], value, (align.text or "")[:20] if align is not None else None]
            if len(pos) == 2:
                wraps = holder.find(f"{{{WP}}}wrapNone") is None and holder.get("behindDoc") not in ("1", "true")
                self.floating.append({"item": self.top_index, "pos": pos, "w": w_pt, "h": h_pt, "img": index,
                                      "wrap": wraps})
                return
        if floating:
            self.losses.add("floating")
        self.current["c"].append(["img", index, w_pt, h_pt])

    def pict(self, el) -> None:
        box = el.findall(f".//{{{V}}}textbox/{{{W}}}txbxContent")
        if box:
            self.losses.add("textboxes")
            self.pending.extend(box)
        data = el.find(f".//{{{V}}}imagedata")
        if data is None:
            return
        index = self._blob(data.get(f"{{{R}}}id"))
        if index is None:
            return
        shape = el.find(f".//{{{V}}}shape")
        w_pt = h_pt = 0.0
        if shape is not None:
            style = shape.get("style") or ""
            mw = re.search(r"width:\s*([\d.]+)pt", style)
            mh = re.search(r"height:\s*([\d.]+)pt", style)
            w_pt = float(mw.group(1)) if mw else 0.0
            h_pt = float(mh.group(1)) if mh else 0.0
        self.current["c"].append(["img", index, w_pt, h_pt])

    # ------------------------------------------------------------------ tabelas
    def table(self, tbl, out: list) -> None:
        if self.depth >= MAX_DEPTH:
            return
        grid = [_twips(g.get(w("w"))) for g in tbl.findall(f"{w('tblGrid')}/{w('gridCol')}")][:63]
        rows = tbl.findall(w("tr"))[:5000]
        if not rows:
            return
        layout = []
        ncols = len(grid)
        for tr in rows:
            col, row = 0, []
            for tc in tr.findall(w("tc")):
                tcpr = tc.find(w("tcPr"))
                try:
                    span = max(1, min(63, int(_val(tcpr.find(w("gridSpan"))) or 1))) if tcpr is not None else 1
                except ValueError:
                    span = 1
                vm = tcpr.find(w("vMerge")) if tcpr is not None else None
                cont = vm is not None and (_val(vm) or "continue") == "continue"
                row.append((col, span, tc, cont))
                col += span
            ncols = max(ncols, col)
            layout.append(row)
        ncols = min(ncols, 63)
        if ncols == 0:
            return
        item = {"t": "tbl", "cols": grid if len(grid) == ncols else [], "n": ncols, "rows": len(rows),
                "align": _val(tbl.find(f"{w('tblPr')}/{w('jc')}")), "cells": []}
        outer = self.styles.table_style
        self.styles.table_style = _val(tbl.find(f"{w('tblPr')}/{w('tblStyle')}"))
        self.depth += 1
        cells = {}
        for r, row in enumerate(layout):
            for col, span, tc, cont in row:
                if col >= ncols:
                    continue
                if cont:
                    for cell in item["cells"]:
                        if cell["c"] == col and cell["r"] + cell["rs"] == r:
                            cell["rs"] += 1
                            break
                    continue
                tcpr = tc.find(w("tcPr"))
                shd = tcpr.find(w("shd")) if tcpr is not None else None
                body: list = []
                saved = (getattr(self, "current", None), getattr(self, "pending", []))
                self.block_items(tc, body)
                self.current, self.pending = saved
                cell = {"r": r, "c": col, "rs": 1, "cs": min(span, ncols - col), "body": body,
                        "bg": _hex(shd.get(w("fill"))) if shd is not None else None,
                        "va": _val(tcpr.find(w("vAlign"))) if tcpr is not None else None}
                cells[(r, col)] = cell
                item["cells"].append(cell)
        self.depth -= 1
        self.styles.table_style = outer
        out.append(item)

    # ------------------------------------------------------------------ notas de rodapé
    def _footnote_items(self) -> list:
        items: list = [{"t": "p", "b": {"before": 18.0, "after": 6.0}, "c": [["t", "Notas", {"bold": True, "size": 12.0}, None]]}]
        for i, note in enumerate(self.footnotes, 1):
            body: list = []
            self.block_items(note, body)
            first = next((x for x in body if x.get("t") == "p"), None)
            if first is not None:
                first["c"].insert(0, ["t", f"{i}. ", {"size": 10.0}, None])
                for x in first["c"][1:]:
                    if x[0] == "t":
                        x[1] = x[1].lstrip()
                        break
            items.extend(body)
        return items

    # ------------------------------------------------------------------ página, cabeçalho e rodapé
    def _page(self) -> dict:
        body = self.document.element.body
        sects = body.findall(f".//{w('sectPr')}")
        sizes = {(s.find(w("pgSz")).get(w("w")), s.find(w("pgSz")).get(w("h"))) for s in sects if s.find(w("pgSz")) is not None}
        if len(sizes) > 1:
            self.losses.add("sections")
        cols = body.find(f"{w('sectPr')}/{w('cols')}")
        try:
            if cols is not None and int(cols.get(w("num")) or 1) > 1:
                self.losses.add("columns")
        except ValueError:
            pass
        out: dict = {"page": {}, "header": None, "footer": None, "numbers": None}
        if not self.document.sections:
            return out
        sect = self.document.sections[-1]
        if sect.page_width and sect.page_height:
            out["page"]["size"] = [sect.page_width.pt, sect.page_height.pt]
        margins = {}
        for key, val in (("top", sect.top_margin), ("bottom", sect.bottom_margin), ("left", sect.left_margin),
                         ("right", sect.right_margin)):
            if val is not None:
                margins[key] = abs(val.pt)
        if len(margins) == 4:
            out["page"]["margins"] = margins
        for key, hf in (("header", sect.header), ("footer", sect.footer)):
            band, page = self._band(hf)
            if page and out["numbers"] is None:
                page["position"] = key
                page["skipFirst"] = bool(sect.different_first_page_header_footer)
                pg = sect._sectPr.find(w("pgNumType"))
                try:
                    page["start"] = int(pg.get(w("start"))) if pg is not None and pg.get(w("start")) else 1
                except ValueError:
                    page["start"] = 1
                out["numbers"] = page
            out[key] = band
        return out

    def _band(self, hf):
        try:
            if hf.is_linked_to_previous and not hf._has_definition:
                return None, None
            el = hf._element
        except Exception:  # noqa: BLE001
            return None, None
        texts, align, size, image, page = [], "center", None, None, None
        part = hf.part
        for p in el.iter(w("p")):
            buf, instr_page, numpages = [], False, False
            for node in p.iter():
                if node.tag == w("t") and node.text:
                    buf.append(node.text)
                    if size is None:
                        rpr = node.getparent().find(w("rPr"))
                        sz = _val(rpr.find(w("sz"))) if rpr is not None else None
                        try:
                            size = float(sz) / 2 if sz else None
                        except ValueError:
                            size = None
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
                        if len(blob) <= MAX_IMAGE_BYTES and len(self.images) < MAX_IMAGES:
                            self.images.append(bytes(blob))
                            image = len(self.images) - 1
            jc = _val(p.find(f"{w('pPr')}/{w('jc')}"))
            p_align = {"right": "trailing", "end": "trailing", "center": "center"}.get(jc or "", "leading")
            line = re.sub(r" {4,}", "   ", "".join(buf)).strip()
            if instr_page:
                rest = re.sub(r"\d+", "", line).strip(" -–/")
                fmt = "page_of" if numpages and "de" in rest.lower() else "slash" if numpages else \
                    "page" if rest.lower().startswith("pág") else "dash" if "–" in line or "-" in line else "n"
                page = {"alignment": p_align, "format": fmt, "size": int(max(6, min(72, size or 11)))}
                continue
            if line:
                texts.append(line)
                align = p_align
        if not texts and image is None:
            return None, page
        band = {"text": "  ".join(texts)[:500], "alignment": align, "fontSize": float(max(6, min(72, size or 10))),
                "image": image}
        return band, page


def _strip(items: list) -> None:
    for it in items:
        it.pop("_sid", None)
        if it.get("t") == "tbl":
            for cell in it["cells"]:
                _strip(cell["body"])


def parse(data: bytes) -> tuple[dict, list[bytes]]:
    p = _Parser(bytes(data))
    model = p.parse()
    _strip(model["body"])
    return model, p.images
