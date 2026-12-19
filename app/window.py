"""Janela principal: menu à esquerda e a nota aberta à direita."""

from __future__ import annotations

import copy
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtGui import QAction, QGuiApplication, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QFileDialog, QHBoxLayout, QLabel, QMainWindow, QMenu, QMessageBox, QPushButton, QStackedWidget,
                               QVBoxLayout, QWidget)

import core
import icons
import model
import theme
from assets import Assets
from editor import Editor
from sidebar import Sidebar
from store import Store
from thumbs import Thumbs
from i18n import raw, tr, trf, trn


class EmptyState(QWidget):
    def __init__(self, window):
        super().__init__()
        self.setObjectName("empty")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        lay = QVBoxLayout(self)
        lay.addStretch(2)
        logo = QLabel()
        from PySide6.QtGui import QPixmap
        pm = QPixmap(str(core.asset_path("logo-rounded.png")))
        if not pm.isNull():
            logo.setPixmap(pm.scaled(120, 120, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title = QLabel("Got It!")
        title.setFont(theme.ui_font(22, True))
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sub = QLabel("Escreva, desenhe, grave e junte tudo num documento.")
        sub.setStyleSheet(f"color: {theme.MUTED};")
        sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row = QHBoxLayout()
        row.addStretch()
        for icon, text, fn in (("plus", "Novo documento", window.new_note), ("simple", "Nova nota", window.new_simple_note),
                               ("teia", "Nova Teia", lambda: window.new_teia([])),
                               ("word", "Abrir do Word", window.open_docx_dialog)):
            b = QPushButton(icons.icon(icon), text)
            if text == "Novo documento":
                b.setProperty("primary", True)
                b.setIcon(icons.icon(icon, "#FFFFFF"))
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch()
        for w in (logo, title, sub):
            lay.addWidget(w)
        lay.addSpacing(12)
        lay.addLayout(row)
        lay.addStretch(3)
        self.setStyleSheet(f"#empty {{ background: {theme.DESK}; }}")


class MainWindow(QMainWindow):
    def __init__(self, data_dir=None, vault=None):
        super().__init__()
        self.settings = QSettings(core.ORG_NAME, core.SETTINGS_APP)
        self.store = Store(data_dir or core.default_data_dir(), vault)     # com o cofre, já destrancado (main.py)
        self._clear_opened()
        self.store.ensure_index()
        import media
        media.clean_recordings(self.store)         # gravações que sobraram de uma queda do app (G13)
        self.assets = Assets(self.store)
        # 0.3.0: mídias de notas antigas passam pelo leitor isolado aos poucos; a tela se redesenha quando
        # cada cópia higienizada fica pronta
        self.assets.cleaner.cleaned.connect(self._media_cleaned)
        import reader
        reader.clear_exchange()
        self._sweep_timer = QTimer(self, singleShot=True, interval=20_000, timeout=self._sweep_media)
        self._sweep_timer.start()
        self.thumbs = Thumbs(self)
        import intelligence
        self.ai = intelligence.Intelligence(self)
        self.setWindowTitle(core.APP_NAME)
        self.setWindowIcon(QIcon(str(core.asset_path("GotIt.ico"))))
        self.place_on_screen()
        central = QWidget()
        # a janela pode ficar estreita (até ~480 px): os painéis laterais se recolhem sozinhos e a
        # barra de cima quebra em mais linhas, em vez de travar a largura mínima
        central.setMinimumSize(420, 360)
        self.setCentralWidget(central)
        lay = QHBoxLayout(central)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.sidebar = Sidebar(self)
        self.stack = QStackedWidget()
        self.empty = EmptyState(self)
        import theme
        theme.register_user_fonts(self.store.data_dir)   # 0.6.4: fontes importadas (Importar fonte…)
        self.editor = Editor(self)
        self.stack.addWidget(self.empty)
        self.stack.addWidget(self.editor)
        lay.addWidget(self.sidebar)
        lay.addWidget(self.stack, 1)
        self.editor.saved.connect(self._saved)
        self.editor.openRequested.connect(self.open_note)
        self.editor.sidebarToggle.connect(self.toggle_sidebar)
        self.editor.trashed.connect(self._after_trash)
        self.editor.teiaRequested.connect(self.new_teia)
        self.editor.assistantRequested.connect(lambda: self.ai.open_assistant())
        QShortcut(QKeySequence("Ctrl+\\"), self, self.toggle_sidebar)
        QShortcut(QKeySequence("Ctrl+N"), self, self.new_note)
        QShortcut(QKeySequence("Ctrl+Shift+N"), self, self.new_simple_note)
        QShortcut(QKeySequence("Ctrl+O"), self, self.open_docx_dialog)
        self.setAcceptDrops(True)
        QShortcut(QKeySequence("Ctrl+Shift+F"), self, lambda: (self.sidebar.show(), self.sidebar.search.setFocus()))
        self._sidebar_refresh = QTimer(self, singleShot=True, interval=400, timeout=self.sidebar.refresh)
        self.gc_timer = QTimer(self, interval=5 * 60 * 1000, timeout=lambda: self.store.collect_garbage())
        self.gc_timer.start()
        if self.settings.value("sidebarHidden", "false") == "true":
            self.sidebar.hide()
        import applock
        self.lock = applock.AppLock(self)          # senha para abrir e esconder em capturas (G08)
        if self.lock.enabled and not self.store.sealed:     # com o cofre, a senha já foi pedida em main.py
            self.lock.lock_now()
        import nuvem_ui
        self.cloud = nuvem_ui.CloudSync(self)      # 0.6.0: backup e sincronização pela nuvem

    def showEvent(self, e):
        super().showEvent(e)
        self.lock.window_shown()

    # ------------------------------------------------------------------ cofre (0.4.0)
    def _clear_opened(self) -> None:
        """Cópias decifradas abertas em programas de fora ("Abrir no leitor do Windows")."""
        folder = self.store.data_dir / "tmp" / "abertos"
        for p in folder.glob("*") if folder.is_dir() else ():
            try:
                p.unlink()
            except OSError:
                pass

    def _forget_decrypted(self) -> None:
        self.editor.close_document()
        self.assets.clear()
        self.thumbs.clear_memory()
        import semantic
        semantic.lock()
        self.sidebar.active_id = None
        self.stack.setCurrentWidget(self.empty)
        self.setWindowTitle(core.APP_NAME)

    def prepare_for_vault(self) -> None:
        """Antes de passar a biblioteca para o cofre: nada aberto, nada sendo higienizado ou indexado."""
        self._forget_decrypted()
        self.assets.cleaner.paused = True
        import semantic
        semantic.shutdown()
        self.thumbs.wipe()

    def vault_ready(self) -> None:
        self.assets.cleaner.paused = False
        self.assets.clear()
        self.lock.restart_idle()
        self.sidebar.refresh()
        self.start()

    def vault_locked(self) -> None:
        """Trancado: a nota fecha, a memória esquece o que foi decifrado e a chave é zerada."""
        self.assets.cleaner.paused = True
        self._forget_decrypted()
        self._clear_opened()
        self._exchange = None                 # 0.5.1: as chaves de troca (decifradas) também saem da memória
        self.store.lock()

    def vault_unlocked(self) -> None:
        self.store.unlocked_again()
        self.assets.cleaner.paused = False
        self.sidebar.refresh()
        import vault_ui
        QTimer.singleShot(600, self, lambda: vault_ui.suggest_stronger(self, self.store.vault))   # some com a janela
        last = self.store.last_opened()
        if last:
            self.open_note(last)
        QTimer.singleShot(5000, self._sweep_media)
        pending, self._pending_external = getattr(self, "_pending_external", []), []
        if pending:
            QTimer.singleShot(300, lambda: self.handle_external(pending))

    # ------------------------------------------------------------------ envios cifrados do Prumo (0.5.0)
    def handle_external(self, paths) -> None:
        """Arquivos abertos pelo Windows (linha de comando ou outro GotIt.exe): envios cifrados do Prumo
        (.gotitenv) e, desde a 0.5.2, documentos do Word (.docx; o .doc só recebe o aviso). Trancado, eles
        esperam a senha. Os caminhos chegam por instance.py, que já conferiu o processo do outro lado."""
        import exchange_ui
        words = [p for p in paths if isinstance(p, str) and Path(p).suffix.lower() in (".docx", ".doc")][:20]
        if words:
            if self.isMinimized():
                self.showNormal()
            self.raise_()
            self.activateWindow()
            for p in words:
                self.open_docx(p)               # trancado, open_docx guarda para depois da senha
        envelopes = [p for p in paths if exchange_ui.is_envelope(p)]
        if not envelopes:
            return
        if self.lock.is_locked:
            self._pending_external = list(getattr(self, "_pending_external", [])) + envelopes
            self.showNormal()
            self.raise_()
            self.activateWindow()
            return
        self.showNormal()
        self.raise_()
        self.activateWindow()
        made = exchange_ui.receive(self, envelopes)
        if made:
            self.sidebar.refresh()
            self.open_note(made[-1])
            self.editor.toast("PDF recebido do Prumo PDF, guardado no cofre." if len(made) == 1 else
                              f"{len(made)} PDFs recebidos do Prumo PDF, cada um num documento novo.", 4500)

    def note_from_pdf(self, data: bytes, title: str, zone: str | None = None) -> str | None:
        """Uma nota nova com o PDF recebido (a mídia entra cifrada, com o cofre, e passa pelo leitor isolado)."""
        doc = model.new_document(title[:200] or "PDF")
        self.store.create(doc, self.sidebar.folder_id)
        self.sidebar.browsing = None
        self.open_note(doc["id"])
        if self.editor.insert_pdf_bytes(data, title, zone):
            self.editor.save_now()
            return doc["id"]
        return doc["id"]

    def _media_cleaned(self, digest: str) -> None:
        try:
            self.editor.scene.update()
        except (AttributeError, RuntimeError):
            pass
        self.editor.media_cleaned(digest)

    def _sweep_media(self) -> None:
        if not self.store.closed:
            self.assets.cleaner.sweep(sorted(self.store.used_assets()))

    # ------------------------------------------------------------------ início
    def start(self) -> None:
        if self.store.sealed:                 # 0.5.1: destrancado agora com uma senha fraca? sugere trocar
            import vault_ui
            QTimer.singleShot(800, self, lambda: vault_ui.suggest_stronger(self, self.store.vault))
        if not self.store.sealed and str(self.settings.value("vaultOffered", "false")).lower() != "true":
            import vault_ui
            QTimer.singleShot(400, lambda: vault_ui.offer(self))        # 0.4.0: o cofre oferecido uma vez
        mode = self.settings.value("onLaunch", "last")
        if mode == "new":
            self.new_note()
        elif mode == "simple":
            self.new_simple_note()
        elif mode == "last":
            last = self.store.last_opened()
            if last:
                self.open_note(last)

    # ------------------------------------------------------------------ notas
    def _count(self, kind: str) -> int:
        return len(self.store.notes(kind=kind)) + len([n for n in self.store.notes(trashed=True) if n.kind == kind])

    def new_note(self) -> None:
        doc = model.new_document(trf("Documento {}", len(self.store.notes(kind='note')) + 1))
        model.apply_default_bands(doc, self.store.bands())     # cabeçalho e rodapé padrão
        self.store.create(doc, self.sidebar.folder_id)
        self.sidebar.browsing = None
        self.open_note(doc["id"])

    # ------------------------------------------------------------------ Word (.docx)
    def open_docx_dialog(self) -> None:
        start = self.settings.value("lastDir", str(Path.home()))
        path, _ = QFileDialog.getOpenFileName(self, "Abrir arquivo do Word", start, "Documento do Word (*.docx)")
        if path:
            self.settings.setValue("lastDir", str(Path(path).parent))
            self.open_docx(path)

    def open_pending_docx(self) -> None:
        pending, self._pending_docx = getattr(self, "_pending_docx", []), []
        for path in pending:
            self.open_docx(path)

    def open_docx(self, path: str) -> None:
        """Abre o .docx como uma nota nova (ligada ao arquivo: Salvar no arquivo do Word grava nele)."""
        path = str(Path(path).resolve())
        if self.lock.is_locked or self.store.locked:
            # trancado: abre depois da senha
            self._pending_docx = getattr(self, "_pending_docx", []) + [path]
            return
        if not Path(path).is_file():
            QMessageBox.information(self, "Word", f"O arquivo “{Path(path).name}” não foi encontrado.")
            return
        if Path(path).suffix.lower() == ".doc":
            QMessageBox.information(self, "Word", "Este é um arquivo do Word antigo (.doc). Abra-o no Word e use "
                                                  "Salvar como › Documento do Word (.docx); depois abra o .docx aqui.")
            return
        same = self.store.notes_from_file(path)
        if same:
            box = QMessageBox(QMessageBox.Icon.Question, "Word",
                              f"“{Path(path).name}” já foi aberto como o documento “{same[0].title}”.", parent=self)
            go = box.addButton("Abrir o documento", QMessageBox.ButtonRole.AcceptRole)
            again = box.addButton("Abrir o arquivo de novo", QMessageBox.ButtonRole.ActionRole)
            box.addButton("Cancelar", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() is go:
                self.open_note(same[0].id)
                return
            if box.clickedButton() is not again:
                return
        import docx_io
        family = self.settings.value("defaultFont", theme.default_text_family())
        size = float(self.settings.value("defaultFontSize", 12))
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            result = docx_io.read_docx(path, self.store, self.assets, (family, size))
        except Exception as e:  # noqa: BLE001 — arquivo quebrado, com senha ou que não é .docx
            QApplication.restoreOverrideCursor()
            import traceback
            traceback.print_exc()
            QMessageBox.warning(self, "Word", f"Não consegui abrir “{Path(path).name}”. O arquivo pode estar "
                                              f"protegido por senha, corrompido ou não ser um .docx.\n\n({type(e).__name__})")
            return
        QApplication.restoreOverrideCursor()
        doc = result.doc
        import winzone
        zone = winzone.read_zone(path)                  # "baixado da internet" passa para as imagens (G12)
        if zone:
            for digest in model.asset_hashes(doc):
                self.store.set_zone(digest, zone)
        self.store.create(doc, self.sidebar.folder_id)
        self.sidebar.browsing = None
        self.open_note(doc["id"])
        if result.losses:
            QMessageBox.information(self, "Aberto do Word",
                                    "O documento foi criado a partir do arquivo. Ficou de fora o que o Got It! ainda não tem:\n• "
                                    + "\n• ".join(result.losses)
                                    + "\n\nO arquivo original não foi mudado.")
        else:
            self.editor.toast("Aberto do Word. Menu do documento › Salvar no arquivo do Word (Ctrl+S) grava de volta.", 5000)

    def dragEnterEvent(self, event) -> None:
        if any(u.toLocalFile().lower().endswith(".docx") for u in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        for u in event.mimeData().urls():
            if u.toLocalFile().lower().endswith(".docx"):
                self.open_docx(u.toLocalFile())
        event.acceptProposedAction()

    def new_simple_note(self) -> None:
        doc = model.new_document(trf("Nota {}", len(self.store.notes(kind='note')) + 1), simple=True)
        self.store.create(doc, self.sidebar.folder_id)
        self.open_note(doc["id"])

    def new_teia(self, note_ids: list) -> None:
        doc = model.new_document(trf("Teia {}", len(self.store.notes(kind='web')) + 1), kind="web")
        self.store.create(doc, self.sidebar.folder_id)
        self.open_note(doc["id"])
        if note_ids:
            self.editor.add_note_cards(note_ids)
        else:
            QTimer.singleShot(50, self.editor.add_notes_to_teia)

    def open_note(self, doc_id: str, find: str | None = None, part: str | None = None) -> None:
        if self.editor.doc is not None and self.editor.doc["id"] == doc_id and not find:
            return
        doc = self.store.load(doc_id)
        if doc is None:
            QMessageBox.information(self, "Documento", "Este documento não existe mais.")
            return
        info = self.store.info(doc_id)
        if info and info.trashed_at:
            self.store.restore(doc_id)
        self.stack.setCurrentWidget(self.editor)
        self.editor.open_document(doc, find, part)
        self.fit_panels()                  # abrir a nota mostra as Ferramentas de novo: confere a largura
        self.setWindowTitle(f"{doc['title']} — {core.APP_NAME}")
        self.sidebar.set_active(doc_id)
        import assistant                   # painel do assistente aberto: os botões dizem "documento" ou "nota"
        if assistant._panel is not None and assistant._panel.isVisible():
            assistant._panel.refresh_state()

    def open_hit(self, hit, query: str) -> None:
        self.open_note(hit.doc_id, find=query, part=hit.part)

    def rename_note(self, doc_id: str, title: str) -> None:
        if self.editor.doc is not None and self.editor.doc["id"] == doc_id:
            self.editor.bar.title.setText(title)
            self.editor._title_edited()
        else:
            self.store.rename(doc_id, title)
        self.sidebar.refresh()

    def trash_note(self, doc_id: str) -> None:
        if self.editor.doc is not None and self.editor.doc["id"] == doc_id:
            self.editor.trash_note()
            return
        self.store.trash(doc_id)
        self._after_trash(doc_id)

    def _after_trash(self, doc_id: str) -> None:
        if self.editor.doc is None:
            self.stack.setCurrentWidget(self.empty)
            self.setWindowTitle(core.APP_NAME)
            self.sidebar.active_id = None
        self.sidebar.refresh()

    def _saved(self, doc_id: str) -> None:
        self.ai.note_saved(doc_id)
        self.cloud.note_saved()
        if self.editor.doc is not None:
            self.setWindowTitle(f"{self.editor.doc['title']} — {core.APP_NAME}")
        self._sidebar_refresh.start()

    def thumbnail_updated(self, doc_id: str) -> None:
        self._sidebar_refresh.start()

    def refresh(self) -> None:
        self.sidebar.refresh()

    def toggle_sidebar(self) -> None:
        self.sidebar.setVisible(not self.sidebar.isVisible())
        self.settings.setValue("sidebarHidden", "false" if self.sidebar.isVisible() else "true")

    def resolve_note(self, doc_id: str | None):
        if not doc_id:
            return None
        info = self.store.info(doc_id)
        if info is None or info.trashed_at:
            return None
        created = model.parse_iso(info.created).astimezone()
        return {"title": info.title, "created": created.strftime("%d/%m/%Y"), "createdRaw": info.created,
                "preview": self.thumbs.get(info.id, info.revision) if info.kind == "note" else None}

    def fill_move_menu(self, menu: QMenu, doc_ids: list) -> None:
        def move(folder_id):
            if self.editor.doc is not None:
                self.editor.save_now()
            for d in doc_ids:
                self.store.move_note(d, folder_id)
            self.sidebar.refresh()
        menu.addAction(icons.icon("back"), "Início").triggered.connect(lambda: move(None))

        def add(parent, depth):
            for f in self.store.folders(parent):
                menu.addAction(icons.icon("folder"), "    " * depth + f.name).triggered.connect(lambda _=False, fid=f.id: move(fid))
                add(f.id, depth + 1)
        add(None, 0)

    def fill_folder_move_menu(self, menu: QMenu, folder_id: str) -> None:
        def move(parent):
            if not self.store.move_folder(folder_id, parent):
                QMessageBox.information(self, "Mover pasta", "Uma pasta não vai para dentro dela mesma nem de uma subpasta.")
            self.sidebar.refresh()
        menu.addAction(icons.icon("back"), "Início").triggered.connect(lambda: move(None))

        def add(parent, depth):
            for f in self.store.folders(parent):
                if f.id == folder_id:
                    continue
                menu.addAction(icons.icon("folder"), "    " * depth + f.name).triggered.connect(lambda _=False, fid=f.id: move(fid))
                add(f.id, depth + 1)
        add(None, 0)

    # ------------------------------------------------------------------ janelas
    def open_trash(self) -> None:
        import dialogs
        self.editor.save_now()
        dlg = dialogs.TrashDialog(self.store, self)
        dlg.exec()
        if dlg.changed:
            self.sidebar.refresh()

    def open_settings(self) -> None:
        import settings_dialog
        self.editor.save_now()
        dlg = settings_dialog.SettingsDialog(self)
        dlg.exec()
        self.sidebar.refresh()

    # ------------------------------------------------------------------ inteligência local
    def assistant_available(self) -> bool:
        return self.ai.assistant_visible()

    def handwriting_available(self) -> bool:
        return self.ai.handwriting_available()

    def explain_handwriting(self) -> None:
        self.ai.explain_handwriting()

    def recognize_handwriting(self, editor, stroke_ids, new_ids=None) -> None:
        self.ai.recognize_handwriting(editor, stroke_ids, new_ids)

    def transcribe(self, editor, item) -> None:
        self.ai.transcribe(editor, item)

    def remove_background(self, editor, item) -> None:
        self.ai.remove_background(editor, item)

    def ask_assistant_about(self, text: str) -> None:
        self.ai.open_assistant(prefill=text)

    def search_by_meaning(self, query: str, exclude: set) -> list:
        return self.ai.search_by_meaning(query, exclude)

    def place_on_screen(self) -> None:
        """Abre numa janela menor que a tela, centralizada, com margem dos quatro lados."""
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            self.resize(1280, 800)
            return
        area = screen.availableGeometry()
        w = min(1440, int(area.width() * 0.84))
        h = min(940, int(area.height() * 0.86))
        self.resize(max(900, w), max(600, h))
        frame = self.frameGeometry()
        frame.moveCenter(area.center())
        self.move(frame.topLeft())

    # ------------------------------------------------------------------ largura
    CANVAS_MIN = 480           # largura mínima da página antes de recolher um painel

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.fit_panels()

    def fit_panels(self) -> None:
        """Janela estreita: recolhe primeiro as Ferramentas, depois as páginas e por último o menu;
        ao alargar, volta o que tinha sido recolhido sozinho (o que a pessoa fechou fica fechado)."""
        ed = self.editor
        auto = getattr(self, "_auto_hidden", set())
        self._auto_hidden = auto
        w = self.centralWidget().width()
        simple = bool(ed.doc and ed.doc["canvas"].get("simpleNote"))
        panels = [("tools", ed.tools, 300, lambda: ed.bar.tools.isChecked() and not simple),
                  ("pages", ed.pages_panel, 150, lambda: ed.bar.pages.isChecked()),
                  ("sidebar", self.sidebar, self.sidebar.width() or 330,
                   lambda: self.settings.value("sidebarHidden", "false") != "true")]

        def used():
            return sum(pw for _, wid, pw, _ in panels if wid.isVisible())
        # recolher
        for key, wid, pw, wanted in panels:
            if w - used() >= self.CANVAS_MIN:
                break
            if wid.isVisible():
                wid.hide()
                auto.add(key)
        # devolver, do mais importante (menu) para o menos (Ferramentas); um que não cabe segura os outros
        for key, wid, pw, wanted in reversed(panels):
            if key not in auto or wid.isVisible():
                continue
            if not wanted():
                auto.discard(key)
                continue
            if w - used() - pw < self.CANVAS_MIN:
                break
            wid.show()
            auto.discard(key)

    # ------------------------------------------------------------------ fechar
    def closeEvent(self, e):
        self.editor.save_now()
        self.cloud.stop()
        self.cloud.run()                     # o que mudou por último vai para a nuvem antes de fechar
        for t in (self._sidebar_refresh, self.sidebar.search_timer, self.gc_timer, self.editor.save_timer,
                  self.editor.thumb_timer, self.editor.state_timer, self.editor.ink_timer):
            t.stop()
        self.editor.media.stop()
        self.editor.close_document()
        self.ai.shutdown()
        self._sweep_timer.stop()
        self.assets.cleaner.shutdown()
        self._clear_opened()
        import sandbox
        sandbox.shutdown()
        self.store.close()
        super().closeEvent(e)
