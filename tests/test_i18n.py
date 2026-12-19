"""
Idiomas (0.7.0): nenhum texto em português pode aparecer quando o Got It! está em outro idioma.

1. Catálogos: todo texto da interface (lido do código por tools/i18n_strings.py) tem tradução em inglês,
   espanhol, alemão e chinês, com as mesmas partes variáveis ({}), e a tradução não é traduzida de novo.
2. Telas de verdade: monta a biblioteca de demonstração em cada idioma, abre a janela, os documentos, as
   barras, os menus (do documento, dos objetos, do texto, da lista), os diálogos e os avisos (sem esperar
   clique) e confere todo texto visível ou pintado: nenhum pode ser um texto em português do catálogo nem ter
   palavras típicas do português.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import i18n  # noqa: E402
import i18n_strings  # noqa: E402

LANGS = [c for c in i18n.CODES if c != "pt"]
CATALOGS = {c: json.loads((ROOT / "app" / "locales" / f"{c}.json").read_text(encoding="utf-8")) for c in LANGS}

# Palavras que só o português usa (em espanhol, "nota", "documento", "página" e "ajustes" também existem).
_PT = {"não", "você", "pasta", "pastas", "senha", "nenhum", "nenhuma", "também", "então", "está", "já", "até",
       "depois", "ainda", "arquivo", "arquivos", "cofre", "nuvem", "teia", "teias", "cópia", "lixeira", "apagar",
       "desfazer", "refazer", "gravar", "gravação", "áudio", "vídeo", "vídeos", "imagem", "imagens", "inserir",
       "salvar", "abrir", "fechar", "trancar", "destrancar", "desenhar", "caneta", "borracha", "cabeçalho",
       "rodapé", "biblioteca", "ajustes", "página", "páginas", "nota", "notas", "documento", "documentos",
       "assistente", "configurações", "botão", "você", "agora", "aqui", "isso", "este", "esta", "isto",
       "sem", "com", "para", "uma", "num", "numa", "pelo", "pela", "das", "dos", "nos", "nas"}
_PT_ES_SHARED = {"página", "páginas", "biblioteca", "está", "ajustes", "nota", "notas", "documento",
                 "documentos", "sin", "con", "para", "una", "este", "esta", "imagen", "abrir", "las", "los",
                 "nos", "dos", "das", "pasta", "sem", "num"}
_PT_DE_SHARED = {"die", "das", "sem", "num"}
# Nomes próprios e termos que aparecem iguais em todo idioma (marcas, títulos da norma ABNT)
_ALLOWED = {"REFERÊNCIAS", "Notas", "não paginado", "gotit-nuvem.json", "Got It - ", "colorsoftware.com.br"}


def portuguese_words(text: str, lang: str) -> list[str]:
    for a in _ALLOWED:
        text = text.replace(a, "")
    words = re.findall(r"[^\W\d_]+", text.casefold())
    shared = _PT_ES_SHARED if lang == "es" else _PT_DE_SHARED if lang == "de" else set()
    out = []
    for w in words:
        if w in shared:
            continue
        if w in _PT or w.endswith(("ção", "ções", "ões", "ãos")):
            out.append(w)
    return out


# ------------------------------------------------------------------ catálogos
def test_every_interface_text_is_translated():
    strings = i18n_strings.extract()
    assert len(strings) > 900
    for code, cat in CATALOGS.items():
        missing = sorted(s for s in strings if s not in cat)
        assert missing[:15] == [], f"{code}: {len(missing)} textos sem tradução, por exemplo"
        unused = sorted(k for k in cat if k not in strings)
        assert unused[:15] == [], f"{code}: {len(unused)} traduções sem uso, por exemplo"


def test_placeholders_lines_and_markup_match():
    for code, cat in CATALOGS.items():
        for pt, tr in cat.items():
            assert tr.strip(), f"{code}: vazio para {pt!r}"
            for mark in ("{}", "\n", "<b>", "</b>", "<br>", "%"):
                assert pt.count(mark) == tr.count(mark), f"{code}: {mark!r} em {pt!r} → {tr!r}"
            assert pt.endswith("…") == tr.endswith("…"), f"{code}: reticências em {pt!r} → {tr!r}"


def test_no_portuguese_left_in_translations():
    # Exemplos da norma ABNT e nomes de tribunais ficam em português de propósito (entram no documento assim)
    keep = re.compile(r"\(ex\.: .*\)|\(e\.g\.: .*\)|\(ej\.: .*\)|\(z\. B\.: .*\)|（例：.*）|“s\. n\.”|"
                      r"„s\. n\.“|“não paginado”|„não paginado“|Esqueci a senha do Got It!|\(Lei, Decreto.*\)")
    bad = []
    for code, cat in CATALOGS.items():
        for pt, tr in cat.items():
            words = portuguese_words(keep.sub("", tr), code)
            if words:
                bad.append(f"{code}: {pt!r} → {tr!r} {words}")
    assert bad == []


def test_translation_is_not_translated_again():
    # O texto já traduzido passa de novo pelos ganchos do Qt: não pode virar outra coisa.
    try:
        bad = []
        for code, cat in CATALOGS.items():
            i18n.set_language(code)
            for pt, tr in cat.items():
                sample = tr.replace("{}", "7")
                if i18n.tr(sample) != sample:
                    bad.append(f"{code}: {pt!r} → {tr!r} → {i18n.tr(sample)!r}")
        assert bad == []
    finally:
        i18n.set_language("pt")


def test_helpers():
    import model
    try:
        i18n.set_language("en")
        assert i18n.trn(1, "1 item", "{} itens") == "1 item"
        assert i18n.trn(3, "1 item", "{} itens") == "3 items"
        assert i18n.tr("Pasta 3") == "Folder 3"                       # f-string vira modelo
        assert i18n.tr(i18n.raw("Nota")) == "Nota"                     # nome dado pelo usuário
        assert model.page_number_text("page_of", 2, 5) == "Page 2 of 5"
        w = model.words({"canvas": {"simpleNote": True}})
        assert i18n.tr(w.g("Duplicar o documento", "Duplicar a nota")) == "Duplicate the note"
        i18n.set_language("de")
        from datetime import date
        assert i18n.fmt_long_date(date(2026, 3, 9)) == "9. März 2026"
        assert i18n.tr("Documento 4") == "Dokument 4"
        i18n.set_language("zh-CN")
        assert i18n.fmt_long_date(date(2026, 3, 9)) == "2026年3月9日"
        assert i18n.resolve("zh-CN") == "zh-CN" and i18n.resolve("xx") == "en"
    finally:
        i18n.set_language("pt")


# ------------------------------------------------------------------ telas
class Collector:
    """Junta todo texto que aparece: widgets, menus, alertas, diálogos, avisos e o que é pintado."""

    def __init__(self):
        self.active = False
        self.texts: list[tuple[str, str]] = []
        self.where = ""
        self.trigger_dialog_actions = True
        self.skip: set[str] = set()

    def add(self, text, kind="widget"):
        if self.active and isinstance(text, str) and text.strip():
            self.texts.append((f"{self.where} [{kind}]", str(text)))

    def widget(self, w):
        from PySide6.QtWidgets import (QAbstractButton, QComboBox, QGroupBox, QLabel, QLineEdit, QListWidget,
                                       QPlainTextEdit, QTabWidget, QTextEdit, QWidget)
        if not self.active:
            return
        try:
            w.grab()                       # pinta: o que é desenhado passa por drawText
        except Exception:  # noqa: BLE001
            pass
        self.add(w.windowTitle(), "título")
        for x in [w] + w.findChildren(QWidget):
            if x is not w and not x.isVisibleTo(w):
                continue
            self.add(x.toolTip(), "dica")
            if isinstance(x, QLabel):
                self.add(x.text(), "rótulo")
            elif isinstance(x, QAbstractButton):
                self.add(x.text(), "botão")
            elif isinstance(x, QLineEdit):
                self.add(x.placeholderText(), "campo")
            elif isinstance(x, (QTextEdit, QPlainTextEdit)):
                self.add(x.placeholderText(), "campo")
            elif isinstance(x, QGroupBox):
                self.add(x.title(), "grupo")
            elif isinstance(x, QComboBox):
                for i in range(x.count()):
                    self.add(x.itemText(i), "lista")
            elif isinstance(x, QListWidget):
                for i in range(x.count()):
                    self.add(x.item(i).text(), "lista")
                    self.add(x.item(i).toolTip(), "lista")
            elif isinstance(x, QTabWidget):
                for i in range(x.count()):
                    self.add(x.tabText(i), "aba")
            for a in x.actions():
                self.add(a.text(), "ação")
                self.add(a.toolTip(), "ação")

    def menu(self, m, depth=0):
        if not self.active:
            return
        self.add(m.title(), "menu")
        for a in m.actions():
            self.add(a.text(), "menu")
            self.add(a.toolTip(), "menu")
            if a.menu() is not None:
                self.menu(a.menu(), depth + 1)

    def after_menu(self, m):
        """Depois de anotar o menu: o que abre janela (termina em "…") é aberto também, uma vez, e o menu fecha."""
        try:
            if self.trigger_dialog_actions:
                self.trigger_dialog_actions = False
                try:
                    stack = [m]
                    while stack:
                        menu = stack.pop()
                        for a in list(menu.actions()):
                            if a.menu() is not None:
                                stack.append(a.menu())
                            elif a.isEnabled() and a.text().endswith("…") and a.text() not in self.skip:
                                a.trigger()
                finally:
                    self.trigger_dialog_actions = True
        finally:
            m.close()


COL = Collector()
_patched = False


def _install_collectors(qapp):
    """Todo menu e toda janela que aparece (até os alertas que o Qt monta sozinho) é anotado e fechado na hora:
    nada fica esperando clique. O texto pintado é anotado antes dos ganchos do i18n, já traduzido."""
    global _patched
    if _patched:
        return
    _patched = True
    from PySide6.QtCore import QEvent, QObject, QTimer
    from PySide6.QtGui import QPainter
    from PySide6.QtWidgets import QDialog, QInputDialog, QMenu, QMessageBox

    class Closer(QObject):
        def eventFilter(self, obj, ev):
            if COL.active and ev.type() == QEvent.Type.Show:
                if isinstance(obj, QMenu):
                    COL.menu(obj)
                    QTimer.singleShot(0, lambda o=obj: COL.after_menu(o))
                elif isinstance(obj, QDialog) and obj.isWindow():
                    where = COL.where
                    if isinstance(obj, QMessageBox):
                        COL.add(obj.text(), "alerta")
                        COL.add(obj.informativeText(), "alerta")
                    if isinstance(obj, QInputDialog):
                        COL.add(obj.labelText(), "pergunta")
                    COL.widget(obj)
                    COL.where = where
                    QTimer.singleShot(0, obj.reject)
            return False
    qapp._i18n_closer = Closer()
    qapp.installEventFilter(qapp._i18n_closer)

    orig_draw = QPainter.drawText

    def draw(self, *a, **k):
        for x in a:
            if isinstance(x, str):
                COL.add(x, "pintado")
        return orig_draw(self, *a, **k)
    QPainter.drawText = draw
    i18n.install_hooks()


def _pump(qapp, ms=60):
    import time
    end = time.monotonic() + ms / 1000
    while time.monotonic() < end:
        qapp.processEvents()


def _visit(qapp, lang, tmp_path, monkeypatch):
    from PySide6.QtCore import QPoint, QSettings
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import QApplication
    import demo
    import items as items_mod
    from PySide6.QtGui import QDesktopServices
    import types
    import nuvem_ui
    # nada de abrir a loja, o navegador, arquivos ou programas de verdade (no Windows isso trava o teste)
    monkeypatch.setattr(QDesktopServices, "openUrl", staticmethod(lambda *a, **k: True))
    monkeypatch.setattr(nuvem_ui, "subprocess", types.SimpleNamespace(Popen=lambda *a, **k: None))
    _install_collectors(qapp)
    i18n.set_language(lang)
    i18n.install_qt_translator(qapp)
    data = demo.build(tmp_path / "data")
    monkeypatch.setenv("GOTIT_DATA", str(data))
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path / "settings"))
    from window import MainWindow
    COL.active = True
    COL.texts.clear()
    win = MainWindow(data)
    win.resize(1400, 900)
    win.show()

    def look(where, widget=None):
        COL.where = f"{lang}: {where}"
        _pump(qapp, 80)
        COL.widget(widget or win)
        for top in QApplication.topLevelWidgets():
            if top is not win and top.isVisible() and top.isWindow():
                COL.widget(top)
                top.close()
                top.hide()

    try:
        win.start()
        look("início")
        for mode in ("note", "simple", "teia", "trash"):
            try:
                win.sidebar.browse(mode)
            except Exception:  # noqa: BLE001
                continue
            look(f"lista {mode}")
        win.sidebar.search.setText("reuniao")
        win.sidebar.refresh()
        look("busca")
        win.sidebar.search.setText("")
        win.sidebar.refresh()
        notes = list(win.store.notes())
        assert len(notes) >= 4
        for n in notes:
            COL.where = f"{lang}: menu da lista {n.title}"
            win.sidebar._note_menu(n.id, QPoint(10, 10))
        for f in win.store.folders():
            COL.where = f"{lang}: menu da pasta"
            win.sidebar._folder_menu(f.id, QPoint(10, 10))
        first = True
        for n in notes:
            win.open_note(n.id)
            ed = win.editor
            look(f"documento {n.title}")
            COL.where = f"{lang}: menu do documento {n.title}"
            ed.build_note_menu(win).exec()
            for item in list(ed.scene.items_by_id.values()):
                COL.where = f"{lang}: objeto {type(item).__name__}"
                ed.scene.clearSelection()
                item.setSelected(True)
                ed.object_menu(item, QPoint(10, 10))
                if isinstance(item, items_mod.TextBlock):
                    ed.text_context_menu(item.text, QPoint(10, 10))
            for conn in list(getattr(ed.scene, "connectors", {}).values()) if isinstance(
                    getattr(ed.scene, "connectors", None), dict) else []:
                ed.connector_menu(conn, QPoint(10, 10))
            COL.where = f"{lang}: menu do texto {n.title}"
            ed.text_context_menu(ed.scene.story, QPoint(10, 10))
            if first:
                first = False
                # barras: cada ação (as que abrem janela abrem uma vez; nada espera clique)
                for a in ed.findChildren(QAction):
                    t = a.text().replace("&", "")
                    if not t or not a.isEnabled():
                        continue
                    COL.where = f"{lang}: barra › {t}"
                    a.trigger()
                    _pump(qapp, 20)
                    look(f"barra › {t}")
                    if win.editor.doc is None or win.editor.doc.get("id") != n.id:
                        win.open_note(n.id)
                for name in ("page_setup", "header_footer", "find_replace", "insert_link", "insert_table",
                             "insert_signature", "export_pdf_protected", "cited_by", "export_ink", "proofread",
                             "cite_current", "choose_sticker", "export_docx", "export_to_prumo"):
                    COL.where = f"{lang}: {name}"
                    getattr(ed, name)()
                    look(name)
        # janelas do app
        import assistant
        import dialogs
        import settings_dialog
        COL.where = f"{lang}: ajustes"
        d = settings_dialog.SettingsDialog(win)
        d.show()
        look("ajustes", d)
        for i in range(d.findChildren(__import__("PySide6.QtWidgets").QtWidgets.QTabWidget)[0].count()
                       if d.findChildren(__import__("PySide6.QtWidgets").QtWidgets.QTabWidget) else 0):
            d.findChildren(__import__("PySide6.QtWidgets").QtWidgets.QTabWidget)[0].setCurrentIndex(i)
            look(f"ajustes aba {i}", d)
        d.close()
        COL.where = f"{lang}: lixeira"
        t = dialogs.TrashDialog(win.store, win)
        t.show()
        look("lixeira", t)
        t.close()
        COL.where = f"{lang}: assistente"
        assistant.open_panel(win)
        look("assistente", assistant._panel)
        win.open_trash()
        look("abrir lixeira")
        win.explain_handwriting()
        look("escrita à mão")
        import vault_ui
        COL.where = f"{lang}: cofre"
        vault_ui.offer(win)
        look("cofre")
        _more_windows(win, look)
    finally:
        COL.active = False
        import assistant
        if assistant._panel is not None:          # o painel é um só por processo: não pode ficar preso a esta janela
            assistant._panel.hide()
            assistant._panel.deleteLater()
            assistant._panel = None
        win.editor.dirty = False
        win.close()
        _pump(qapp, 50)
        i18n.set_language("pt")


def _more_windows(win, look):
    """Janelas que a varredura pelos menus não abre sozinha (pedem cofre, modelo baixado ou seleção)."""
    from datetime import date
    from PySide6.QtGui import QImage
    import abnt
    import applock
    import cutout
    import dialogs
    import items as items_mod
    import media
    import models
    import nuvem_ui
    import pdfsenha_ui
    import proofread
    import speech
    import vault
    import vault_ui
    ed = win.editor
    audio = next((it for it in ed.scene.items_by_id.values() if isinstance(it, items_mod.AudioItem)), None)
    text_item = next((it for it in ed.scene.items_by_id.values() if isinstance(it, items_mod.TextBlock)), None)
    tmpv = Path(win.store.data_dir) / "cofre-teste"
    tmpv.mkdir(exist_ok=True)
    try:
        v = vault.Vault.create(tmpv, "senha-de-teste-123", params={"memory_kib": 8192, "iterations": 1, "lanes": 1})[0]
    except Exception:  # noqa: BLE001
        v = None
    makers = [
        ("oferta do cofre", lambda: vault_ui.OfferDialog(win, False)),
        ("oferta do cofre com senha", lambda: vault_ui.OfferDialog(win, True)),
        ("nova senha", lambda: vault_ui.NewPasswordDialog(win, "Senha do cofre", "Crie uma senha")),
        ("chave de recuperação", lambda: vault_ui.RecoveryKeyDialog(win, "ABCD-EFGH-IJKL-MNOP-QRST-UVWX-YZ12-3456-7890")),
        ("destrancar", lambda: vault_ui.UnlockDialog(v, win) if v else None),
        ("senha do app", lambda: applock.PasswordDialog(win, "Criar senha do Got It!")),
        ("tela trancada", lambda: applock.LockOverlay(win, lambda p: False, lambda: None)),
        ("nuvem", lambda: nuvem_ui.ChooseDialog(win)),
        ("pdf com senha", lambda: pdfsenha_ui.PdfPasswordDialog(win, False)),
        ("pdf com senha (nota)", lambda: pdfsenha_ui.PdfPasswordDialog(win, True)),
        ("abnt", lambda: abnt.make_dialog(ed, "Trecho citado de exemplo", [], window=win)),
        ("gravador", lambda: media.RecorderDialog(win)),
        ("recorte do fundo", lambda: cutout.CutoutDialog(QImage(120, 80, QImage.Format.Format_ARGB32), win)),
        ("baixar assistente", lambda: models.DownloadDialog(win, models.ASSISTANT, "Assistente")),
        ("baixar transcrição", lambda: models.DownloadDialog(win, models.SPEECH, "Transcrição")),
        ("transcrever", lambda: speech.TranscribeDialog(win, audio) if audio else None),
        ("revisão", lambda: proofread.ProofPanel(ed, ed.scene.story)),
        ("galeria", lambda: dialogs.BandGalleryDialog(__import__("editor").BandGallery(win.store, ed.assets, ed._pick_gallery_image), win)),
        ("papel", lambda: dialogs.PaperDialog(None, win)),
        ("papel nota", lambda: dialogs.PaperDialog(None, win, simple=True)),
        ("assinatura", lambda: dialogs.SignatureDialog(win)),
        ("espaçamento", lambda: dialogs.LineSpacingDialog(win)),
        ("calendário", lambda: dialogs.CalendarDialog(date(2026, 3, 9), win)),
        ("stickers", lambda: dialogs.StickerDialog(win)),
        ("escolher documentos", lambda: dialogs.NotePicker(list(win.store.notes()), "Escolher os documentos onde procurar",
                                                           multi=True, parent=win, ok_text="Usar estes")),
    ]
    for name, make in makers:
        try:
            d = make()
        except Exception as exc:  # noqa: BLE001
            print(f"[i18n] não abriu {name}: {type(exc).__name__}: {exc}")
            continue
        if d is None:
            continue
        d.show()
        look(name, d)
        d.close()
        d.hide()
        d.deleteLater()


def _leaks(lang):
    cat = CATALOGS[lang]
    leaks = []
    native = {name for _code, name in i18n.LANGUAGES}       # o seletor de idioma mostra o nome de cada um nele mesmo
    for where, text in COL.texts:
        if text in native:
            continue
        parts = [text] + [p for p in re.split(r"\n| · |: |<br>", text) if p.strip()]
        for p in parts:
            p = p.strip()
            if p in cat and cat[p] != p:
                leaks.append(f"{where}: {text!r} (texto do catálogo sem tradução)")
                break
        else:
            found = portuguese_words(re.sub(r"<[^>]+>", " ", text), lang)
            if found:
                leaks.append(f"{where}: {text!r} (palavras {found})")
    return sorted(set(leaks))


@pytest.mark.parametrize("lang", LANGS)
def test_screens_in_every_language(qapp, lang, tmp_path, monkeypatch):
    _visit(qapp, lang, tmp_path, monkeypatch)
    assert len(COL.texts) > 600, "a coleta de textos não funcionou"
    leaks = _leaks(lang)
    import os
    if os.environ.get("GOTIT_I18N_DUMP"):
        Path(os.environ["GOTIT_I18N_DUMP"] + f".{lang}.txt").write_text(
            "\n".join(f"{w}\t{t!r}" for w, t in COL.texts), encoding="utf-8")
    if leaks:
        print("\n".join(leaks))
    assert leaks[:30] == [], f"{lang}: {len(leaks)} textos em português"
