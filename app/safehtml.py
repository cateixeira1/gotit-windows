"""
Texto com formatação (HTML do Qt) sem nada que busque arquivos fora da nota (0.2.0, ponto G06).

O QTextDocument do Qt, ao receber HTML, abre sozinho os arquivos que o HTML aponta: <img src="...">
quando desenha o texto e estilos com url(...) (background-image) já ao ler o HTML. No Windows, um caminho
como \\\\servidor\\x.png ou file://servidor/x.png faz o sistema tentar abrir o arquivo na rede e se
identificar ao servidor de outra pessoa (com um resumo da senha da conta). Um trecho copiado de uma página
ou documento preparado bastava para isso ao colar, e uma nota restaurada de uma cópia alterada, ao abrir.

O Got It! só usa, dentro do texto, imagens da própria biblioteca (as que vêm de um .docx, citadas como
``gotit-asset:<sha256>`` e postas no documento pelo app), então:

- ``clean(html)`` tira do HTML toda outra imagem, todo url(...) e todo link que não seja http, https, mailto
  ou gotit://nota, antes de o Qt ler;
- ``SafeTextDocument`` é o documento de todo texto editável do app (textitem.EditableText): ele recusa
  qualquer recurso de fora, mesmo que algum HTML escape da limpeza (arrastar texto de outro programa,
  por exemplo, passa direto pelo Qt).
"""

from __future__ import annotations

import re

from PySide6.QtGui import QTextDocument

ALLOWED_HREF = re.compile(r"^\s*(https?://|mailto:|gotit://nota/)", re.IGNORECASE)

_IMG = re.compile(r"<\s*img\b[^>]*>", re.IGNORECASE | re.DOTALL)
_DROP_BLOCKS = re.compile(r"<\s*(script|object|embed|iframe|link|meta|base)\b[^>]*?(/\s*>|>.*?<\s*/\s*\1\s*>|>)",
                          re.IGNORECASE | re.DOTALL)
# <style> fica (o próprio Qt grava um com white-space: pre-wrap em toda nota), mas sem url(...) e @import
_STYLE = re.compile(r"(<\s*style\b[^>]*>)(.*?)(<\s*/\s*style\s*>)", re.IGNORECASE | re.DOTALL)
_IMPORT = re.compile(r"@import[^;]*;?", re.IGNORECASE)
_URL = re.compile(r"url\s*\(([^)]*)\)", re.IGNORECASE)
_CSS_ESCAPE = re.compile(r"\\[0-9a-fA-F]{1,6}\s?|\\.", re.DOTALL)
_ATTR = re.compile(r"""\s(src|background|href|srcset|lowsrc|dynsrc|poster|data)\s*=\s*("[^"]*"|'[^']*'|[^\s>]+)""",
                   re.IGNORECASE)
_TAG = re.compile(r"<[a-zA-Z][^>]*>", re.DOTALL)


_ASSET_IMG = re.compile(r"^gotit-asset:[0-9a-f]{64}$")


def _clean_attrs(tag: str) -> str:
    is_img = bool(re.match(r"<\s*img\b", tag, re.IGNORECASE))

    def attr(m: re.Match) -> str:
        name = m.group(1).lower()
        value = m.group(2).strip("\"'")
        if name == "src" and is_img and _ASSET_IMG.match(value):
            return f' src="{value}"'                # imagem da própria biblioteca do Got It! (0.4.1)
        if name == "href":
            import html as _html
            return m.group(0) if ALLOWED_HREF.match(_html.unescape(value)) else ""
        return ""                                  # src, background etc.: o Got It! nunca usa
    return _no_urls(_ATTR.sub(attr, tag))


def _no_urls(css: str) -> str:
    """Troca url(...) por none, também quando escrito com escapes do CSS (u\\72l), que o Qt entende."""
    if _URL.search(css):
        return _URL.sub("none", css)
    plain = _CSS_ESCAPE.sub(lambda e: _unescape_css(e.group(0)), css)
    if _URL.search(plain) or "@import" in plain.lower():
        return _IMPORT.sub("", _URL.sub("none", plain))
    return css


def _unescape_css(esc: str) -> str:
    body = esc[1:].strip()
    if re.fullmatch(r"[0-9a-fA-F]{1,6}", body):
        try:
            return chr(int(body, 16))
        except (ValueError, OverflowError):
            return ""
    return body


def _asset_img_only(m: re.Match) -> str:
    """Fica só a imagem que aponta para a biblioteca do Got It! (gotit-asset:<sha256>), vinda do Word; o
    Qt não abre nada para ela (a imagem é posta no documento pelo próprio app, ``docx_io.attach_images``)."""
    tag = m.group(0)
    src = re.search(r"""\ssrc\s*=\s*("([^"]*)"|'([^']*)'|([^\s>]+))""", tag, re.IGNORECASE)
    value = (src.group(2) or src.group(3) or src.group(4) or "") if src else ""
    if not _ASSET_IMG.match(value):
        return ""
    size = ""
    for dim in ("width", "height"):
        d = re.search(rf"""\s{dim}\s*=\s*["']?([0-9]{{1,5}}(?:\.[0-9]{{1,4}})?)["']?""", tag, re.IGNORECASE)
        if d:
            size += f' {dim}="{d.group(1)}"'
    return f'<img src="{value}"{size} />'


def clean(html: str | None) -> str:
    """HTML sem imagens, sem url(...), sem scripts/estilos externos e só com links permitidos."""
    if not html:
        return html or ""
    out = _DROP_BLOCKS.sub("", html)
    out = _STYLE.sub(lambda m: m.group(1) + _IMPORT.sub("", _no_urls(m.group(2))) + m.group(3), out)
    out = _IMG.sub(_asset_img_only, out)
    out = _TAG.sub(lambda m: _clean_attrs(m.group(0)), out)
    return out


def clean_document(value):
    """Limpa, no JSON de uma nota (restaurada de uma cópia), todo texto guardado como HTML."""
    if isinstance(value, dict):
        return {k: (clean(v) if k == "html" and isinstance(v, str) else clean_document(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [clean_document(v) for v in value]
    return value


class SafeTextDocument(QTextDocument):
    """Documento de texto que não abre nenhum arquivo nem endereço: imagens e fundos de fora ficam vazios."""

    blocked: list = []          # últimos recursos recusados (para os testes)

    def loadResource(self, kind, url):              # noqa: N802 - nome do Qt
        SafeTextDocument.blocked.append(url.toString())
        del SafeTextDocument.blocked[:-20]
        return None


def self_check() -> bool:
    """Para o --self-test: um HTML com imagem e fundo num arquivo local não chega a abrir o arquivo."""
    SafeTextDocument.blocked.clear()
    doc = SafeTextDocument()
    doc.setHtml('<p style="background-image:url(C:/gotit-x.png)">a<img src="file:///C:/gotit-x.png"></p>')
    doc.size()
    refused = any("gotit-x.png" in u for u in SafeTextDocument.blocked)
    stripped = clean('<p style="background-image:url(C:/x.png)">a<img src="C:/x.png"></p>')
    return refused and "url(" not in stripped and "<img" not in stripped.lower()
