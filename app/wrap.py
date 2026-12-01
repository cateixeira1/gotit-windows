"""O texto da nota contorna os objetos (imagens, formas, post-its, adesivos, tabelas soltas, PDFs).

Como no Word ("quadrado"): ao lado de um objeto as linhas começam depois dele (ou terminam antes,
se ele está à direita); abaixo do objeto voltam à margem. Com pouco espaço ao lado, o texto passa
para baixo do objeto.

Por dentro: um quadro flutuante invisível do Qt (``QTextFrameFormat.FloatLeft/FloatRight``) no
começo do parágrafo que fica na altura do objeto, com a largura e a altura que o objeto ocupa. O
Qt já faz as linhas desviarem do quadro. Esses quadros não são conteúdo: não vão para o arquivo
(``html_without``), são recalculados ao abrir a nota e quando objetos ou texto mudam, e o cursor
não entra neles. As mudanças juntam-se ao último passo de desfazer (não viram passos próprios).

Objetos que não empurram o texto: tinta, linhas e setas, contas do quadriculado e caixas de texto
marcadas "sobre o texto" (o texto arrastado para fora do parágrafo fica por cima de tudo). Cada
objeto pode mudar isso no menu dele ("Texto contorna" / "Sobre o texto")."""

from __future__ import annotations

from PySide6.QtCore import QRectF
from PySide6.QtGui import QTextBlockFormat, QTextCursor, QTextFormat, QTextFrameFormat, QTextTable

WRAP_PROP = QTextFormat.Property.UserProperty + 41      # quadro de contorno
SPACER_PROP = QTextFormat.Property.UserProperty + 42    # parágrafo vazio de altura zero antes dele
GAP = 8.0             # distância entre o objeto e o texto (pt)
MIN_SIDE = 60.0       # menos que isso ao lado: o texto passa para baixo do objeto
NO_WRAP_KINDS = {"line", "connector", "ink", "cells", "group"}


def is_wrap_frame(frame) -> bool:
    return bool(frame.frameFormat().property(WRAP_PROP))


def wrap_frames(doc) -> list:
    return [f for f in doc.rootFrame().childFrames() if is_wrap_frame(f)]


def in_wrap_frame(cursor) -> bool:
    f = cursor.currentFrame()
    return f is not None and is_wrap_frame(f)


# ------------------------------------------------------------------ tirar e pôr os quadros
def leave_frame(cursor) -> bool:
    """Tira o cursor de dentro de um quadro de contorno (ele não é texto): vai para o começo do
    parágrafo que vem depois do quadro, que é onde o texto continua. Devolve True se mexeu."""
    if not in_wrap_frame(cursor):
        return False
    cursor.setPosition(cursor.currentFrame().lastPosition() + 1)
    return True


def _inner(doc, fr):
    """O que houver escrito dentro do quadro (não devia haver nada; versões até a 0.1.5 deixavam
    a primeira letra digitada cair ali)."""
    c = QTextCursor(doc)
    c.setPosition(fr.firstPosition())
    c.setPosition(fr.lastPosition(), QTextCursor.MoveMode.KeepAnchor)
    text = c.selectedText().replace("\u2029", "").strip()
    return c.selection() if text else None


def _strip_one(doc, fr) -> None:
    first, last = fr.firstPosition(), fr.lastPosition()
    inner = _inner(doc, fr)
    after = QTextCursor(doc)
    after.setPosition(min(last + 2, doc.characterCount() - 1))
    b_fmt, b_cf = after.blockFormat(), after.charFormat()
    spacer = bool(fr.frameFormat().property(SPACER_PROP))
    c = QTextCursor(doc)
    c.setPosition(first - 1)
    c.setPosition(last + 1, QTextCursor.MoveMode.KeepAnchor)
    c.removeSelectedText()
    if spacer:
        c.setBlockFormat(b_fmt)            # o parágrafo vazio e o seguinte viraram um só
    else:
        c.insertBlock(b_fmt, b_cf)         # devolve a quebra de parágrafo que o quadro ocupava
    if inner is not None:
        keep = c.position()
        c.insertText(inner.toPlainText().replace("\n", " ").strip())   # a letra volta para o parágrafo
        c.setPosition(keep)


def _unwrap_frame(doc, fr) -> None:
    """Desfaz um quadro qualquer, deixando o texto dele no lugar como parágrafos normais."""
    c = QTextCursor(doc)
    c.setPosition(fr.firstPosition())
    c.setPosition(fr.lastPosition(), QTextCursor.MoveMode.KeepAnchor)
    inner = c.selection()
    has_text = bool(c.selectedText().replace("\u2029", "").strip())
    after = QTextCursor(doc)
    after.setPosition(min(fr.lastPosition() + 2, doc.characterCount() - 1))
    b_fmt, b_cf = after.blockFormat(), after.charFormat()
    c.setPosition(fr.firstPosition() - 1)
    c.setPosition(fr.lastPosition() + 1, QTextCursor.MoveMode.KeepAnchor)
    c.removeSelectedText()
    c.insertBlock(b_fmt, b_cf)
    if has_text:
        c.movePosition(QTextCursor.MoveOperation.PreviousCharacter)
        c.insertFragment(inner)


def loose_floats(doc) -> list:
    """Quadros flutuantes que não são contornos do app: vêm de texto copiado de perto de um
    objeto (até a 0.1.5 a cópia levava o quadro junto) ou de outro programa. Nenhum serve para
    nada no Got It! e todos empurram o texto para o lado como um objeto invisível."""
    out = []

    def walk(frame):
        for f in frame.childFrames():
            if isinstance(f, QTextTable):
                continue
            if not is_wrap_frame(f) and f.frameFormat().position() != QTextFrameFormat.Position.InFlow:
                out.append(f)
            walk(f)
    walk(doc.rootFrame())
    return out


def clean_floats(doc) -> int:
    """Desfaz os quadros flutuantes soltos (ver ``loose_floats``), sem perder o texto deles."""
    n = 0
    while True:
        found = loose_floats(doc)
        if not found:
            return n
        _unwrap_frame(doc, max(found, key=lambda f: f.firstPosition()))
        n += 1


BLANK = ("\u2029", "\u2028", " ", "\t", "\ufdd0", "\ufdd1")


def clean_fragment(frag, trim: bool = False):
    """Trecho copiado sem contornos nem quadros flutuantes: é só texto (e tabelas). Com ``trim``,
    sem as linhas vazias do começo e do fim."""
    from PySide6.QtGui import QTextDocument, QTextDocumentFragment
    work = QTextDocument()
    QTextCursor(work).insertFragment(frag)
    if not trim and not wrap_frames(work) and not loose_floats(work):
        return frag
    strip(work)
    clean_floats(work)
    if trim:
        a, b = 0, work.characterCount() - 1
        while a < b and work.characterAt(a) in BLANK:
            a += 1
        while b > a and work.characterAt(b - 1) in BLANK:
            b -= 1
        c = QTextCursor(work)
        c.setPosition(a)
        c.setPosition(b, QTextCursor.MoveMode.KeepAnchor)
        return c.selection()
    return QTextDocumentFragment(work)


def strip(doc) -> int:
    """Tira todos os quadros de contorno (o texto volta a ser exatamente o que era)."""
    frames = wrap_frames(doc)
    for fr in sorted(frames, key=lambda f: f.firstPosition(), reverse=True):
        _strip_one(doc, fr)
    return len(frames)


def _frame_format(side: str, w: float, h: float) -> QTextFrameFormat:
    f = QTextFrameFormat()
    f.setPosition(QTextFrameFormat.Position.FloatLeft if side == "left" else QTextFrameFormat.Position.FloatRight)
    f.setWidth(w)
    f.setHeight(h)
    f.setBorder(0)
    f.setMargin(0)
    f.setPadding(0)
    f.setProperty(WRAP_PROP, True)
    return f


def _insert_one(doc, pos: int, side: str, w: float, h: float) -> int:
    """Quadro antes do parágrafo que começa em ``pos``. Devolve quantos caracteres entraram."""
    before = doc.characterCount()
    c = QTextCursor(doc)
    c.setPosition(pos)
    fr = c.insertFrame(_frame_format(side, w, h))
    first = fr.firstPosition()
    empty = doc.findBlock(first - 1)           # o pedaço vazio do parágrafo, antes do quadro
    prev = empty.previous()
    plain_prev = prev.isValid() and prev.position() + prev.length() == empty.position()
    if plain_prev:
        pc = QTextCursor(prev)
        plain_prev = pc.currentFrame() == doc.rootFrame() and pc.currentTable() is None
    if plain_prev:
        d = QTextCursor(doc)
        d.setPosition(empty.position() - 1)
        d.setPosition(empty.position(), QTextCursor.MoveMode.KeepAnchor)
        d.removeSelectedText()                 # junta o pedaço vazio ao parágrafo de cima
    else:
        ec = QTextCursor(empty)
        bf = QTextBlockFormat()
        bf.setLineHeight(0.01, QTextBlockFormat.LineHeightTypes.FixedHeight.value)
        bf.setTopMargin(0)
        bf.setBottomMargin(0)
        ec.setBlockFormat(bf)
        ff = fr.frameFormat()                  # (a cópia do documento perde marcas do parágrafo,
        ff.setProperty(SPACER_PROP, True)      # mas não as do quadro)
        fr.setFrameFormat(ff)
    return doc.characterCount() - before


def html_without(doc) -> str:
    """HTML do texto sem os quadros de contorno (é o que vai para o arquivo)."""
    if not wrap_frames(doc):
        return doc.toHtml()
    work = doc.clone()
    strip(work)
    return work.toHtml()


def plain_without(doc) -> str:
    if not wrap_frames(doc):
        return doc.toPlainText()
    work = doc.clone()
    strip(work)
    return work.toPlainText()


# ------------------------------------------------------------------ onde ficam os objetos
def exclusions(scene) -> list[QRectF]:
    """Retângulos (coordenadas do texto da nota) que o texto deve contornar."""
    story = scene.story
    out = []
    for it in scene.items_by_id.values():
        st = getattr(it, "data_state", None) or {}
        kind = getattr(it, "kind", st.get("kind"))
        if kind in NO_WRAP_KINDS or not it.isVisible():
            continue
        if not st.get("wrap", kind != "text"):         # caixas de texto: por padrão por cima
            continue
        try:
            r = story.mapRectFromScene(it.mapRectToScene(it.rect()))
        except (AttributeError, RuntimeError):
            continue
        if r.width() < 2 or r.height() < 2:
            continue
        out.append(r)
    return out


def _is_spacer(doc, block) -> bool:
    nxt = QTextCursor(doc)
    nxt.setPosition(min(block.position() + block.length(), doc.characterCount() - 1))
    f = nxt.currentFrame()
    return not block.text() and f is not None and is_wrap_frame(f) and bool(f.frameFormat().property(SPACER_PROP))


def _layout_copy(doc):
    work = doc.clone()
    work.setDefaultFont(doc.defaultFont())
    work.setDefaultTextOption(doc.defaultTextOption())
    work.setDocumentMargin(doc.documentMargin())
    work.setIndentWidth(doc.indentWidth())
    work.setPageSize(doc.pageSize())
    rf = work.rootFrame().frameFormat()
    of = doc.rootFrame().frameFormat()
    rf.setTopMargin(of.topMargin())
    rf.setBottomMargin(of.bottomMargin())
    rf.setLeftMargin(of.leftMargin())
    rf.setRightMargin(of.rightMargin())
    work.rootFrame().setFrameFormat(rf)
    return work


def _anchor(doc, top: float, page_h: float):
    """Parágrafo (fora de tabelas e quadros) na altura ``top``: o último que começa até ali,
    sem voltar para a página de cima."""
    layout = doc.documentLayout()
    page_top = (top // page_h) * page_h if page_h > 0 else 0
    best = None
    block = doc.firstBlock()
    while block.isValid():
        c = QTextCursor(block)
        if c.currentFrame() == doc.rootFrame() and c.currentTable() is None and not _is_spacer(doc, block):
            r = layout.blockBoundingRect(block)
            if r.top() <= top + 1:
                if r.bottom() > page_top or best is None:
                    best = block
            elif best is None or layout.blockBoundingRect(best).bottom() <= page_top:
                # nenhum parágrafo desta página começa antes do objeto: o primeiro da página
                return block if r.top() < top + 400 else None
            else:
                break
        block = block.next()
    if best is None:
        return None
    r = layout.blockBoundingRect(best)
    if r.bottom() < top - 1 and best == doc.lastBlock():
        return None                          # o texto acaba antes do objeto
    return best


def plan(doc, rects: list[QRectF], page_h: float) -> list[tuple]:
    """(posição do parágrafo no texto sem quadros, lado, largura, altura) para cada objeto."""
    work = _layout_copy(doc)
    strip(work)
    rf = work.rootFrame().frameFormat()
    width = work.pageSize().width() if work.pageSize().width() > 0 else work.textWidth()
    text_left = work.documentMargin() + rf.leftMargin()
    text_right = width - work.documentMargin() - rf.rightMargin()
    out, offset = [], 0
    for r in sorted(rects, key=lambda q: (q.top(), q.left())):
        g = r.adjusted(-GAP, -GAP / 2, GAP, GAP / 2)
        if g.right() <= text_left or g.left() >= text_right:
            continue
        left_space, right_space = g.left() - text_left, text_right - g.right()
        if max(left_space, right_space) < MIN_SIDE:
            side, w = "left", text_right - text_left
        elif right_space >= left_space:
            side, w = "left", g.right() - text_left
        else:
            side, w = "right", text_right - g.left()
        work.documentLayout().documentSize()
        block = _anchor(work, g.top(), page_h)
        if block is None:
            continue
        top = work.documentLayout().blockBoundingRect(block).top()
        h = g.bottom() - top
        if h < 4 or w < 4:
            continue
        pos = block.position()
        added = _insert_one(work, pos, side, w, h)
        out.append((pos - offset, side, round(w, 1), round(h, 1)))
        offset += added
    return out


def current(doc) -> list[tuple]:
    """O mesmo formato de ``plan``, lido dos quadros que já estão no texto."""
    out, offset = [], 0
    for fr in sorted(wrap_frames(doc), key=lambda f: f.firstPosition()):
        f = fr.frameFormat()
        prev = doc.findBlock(fr.firstPosition() - 1)
        spacer = bool(f.property(SPACER_PROP))
        added = 2 if spacer else 1
        side = "left" if f.position() == QTextFrameFormat.Position.FloatLeft else "right"
        pos = (prev.position() if spacer else fr.firstPosition()) - offset
        out.append((pos, side, round(f.width().rawValue(), 1), round(f.height().rawValue(), 1)))
        offset += added
    return out


def apply(doc, want: list[tuple]) -> bool:
    """Deixa no texto exatamente os quadros ``want``. Junta ao último passo de desfazer."""
    if current(doc) == want:
        return False
    # um passo próprio no desfazer do Qt (o histórico do app o põe junto da ação que o causou).
    # Juntar ao passo anterior (joinPreviousEditBlock) deixava esse passo aberto depois de tirar um
    # quadro, e o Qt emendava nele as edições seguintes: um desfazer voltava várias ações
    c = QTextCursor(doc)
    c.beginEditBlock()
    strip(doc)
    offset = 0
    for pos, side, w, h in want:
        offset += _insert_one(doc, pos + offset, side, w, h)
    c.endEditBlock()
    return True


def update(scene) -> bool:
    """Recalcula os contornos do texto da nota. Devolve True se mudou algo."""
    doc = scene.story.document()
    rects = exclusions(scene)
    if not rects and not wrap_frames(doc):
        return False
    return apply(doc, plan(doc, rects, scene.page_h))
