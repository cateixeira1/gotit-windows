"""Ajustes: ao abrir o app, fonte padrão, biblioteca e cópia de segurança, nuvem (0.6.0), inteligência local
(modelos baixados só quando pedidos) e sobre."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QFont
from PySide6.QtWidgets import (QComboBox, QDialog, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QLabel,
                               QMessageBox, QPushButton, QScrollArea, QSpinBox, QVBoxLayout, QWidget)

import core
import theme
from i18n import raw, tr, trf, trn


class SettingsDialog(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.settings = window.settings
        self.setWindowTitle("Ajustes")
        self.resize(620, 720)
        outer = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        host = QWidget()
        lay = QVBoxLayout(host)
        lay.setSpacing(12)
        scroll.setWidget(host)
        outer.addWidget(scroll)

        import i18n
        g = QGroupBox("Idioma")
        f = QFormLayout(g)
        self.language = QComboBox()
        self.language.addItem("Automático (idioma do Windows)", "auto")
        for code, name in i18n.LANGUAGES:
            self.language.addItem(raw(name), code)          # cada idioma com o próprio nome
        self.language.setCurrentIndex(max(0, self.language.findData(str(self.settings.value("uiLanguage", "auto")))))
        lang_note = QLabel("A mudança vale na próxima vez que você abrir o Got It!.")
        lang_note.setWordWrap(True)
        lang_note.setStyleSheet(f"color: {theme.MUTED};")
        lang_note.setVisible(False)

        def language_changed(_i):
            self.settings.setValue("uiLanguage", self.language.currentData())
            lang_note.setVisible(i18n.resolve(self.language.currentData()) != i18n.current())
        self.language.currentIndexChanged.connect(language_changed)
        f.addRow("Idioma do aplicativo", self.language)
        f.addRow(lang_note)
        lay.addWidget(g)

        g = QGroupBox("Ao abrir o app")
        f = QFormLayout(g)
        self.launch = QComboBox()
        for key, title in (("last", "Abrir o último documento"), ("list", "Mostrar só o menu"), ("new", "Criar um documento novo"),
                           ("simple", "Criar uma nota")):
            self.launch.addItem(title, key)
        self.launch.setCurrentIndex(max(0, self.launch.findData(self.settings.value("onLaunch", "last"))))
        self.launch.currentIndexChanged.connect(lambda: self.settings.setValue("onLaunch", self.launch.currentData()))
        f.addRow("Mostrar", self.launch)
        lay.addWidget(g)

        g = QGroupBox("Texto")
        f = QFormLayout(g)
        self.font = QComboBox()
        for fam in theme.text_families():
            self.font.addItem(fam)
            self.font.setItemData(self.font.count() - 1, QFont(fam), Qt.ItemDataRole.FontRole)
        self.font.setCurrentText(self.settings.value("defaultFont", theme.default_text_family()))
        self.font.currentTextChanged.connect(lambda t: self.settings.setValue("defaultFont", t))
        self.size = QSpinBox()
        self.size.setRange(8, 36)
        self.size.setSuffix(" pt")
        self.size.setValue(int(float(self.settings.value("defaultFontSize", 12))))
        self.size.valueChanged.connect(lambda v: self.settings.setValue("defaultFontSize", v))
        f.addRow("Fonte padrão", self.font)
        f.addRow("Tamanho padrão", self.size)
        hint = QLabel("Vale para o texto sem fonte escolhida; muda ao abrir o documento de novo.")
        hint.setStyleSheet(f"color: {theme.MUTED};")
        f.addRow(hint)
        lay.addWidget(g)

        g = QGroupBox("Vídeos")
        f = QFormLayout(g)
        import editor as editor_mod
        self.video = QComboBox()
        self.video.addItem("Original (sem reduzir)", "original")
        for key, (title, _side, _crf) in editor_mod.VIDEO_QUALITIES.items():
            self.video.addItem(title, key)
        self.video.setCurrentIndex(max(0, self.video.findData(self.settings.value(editor_mod.VIDEO_IMPORT_KEY, "original"))))
        self.video.currentIndexChanged.connect(
            lambda: self.settings.setValue(editor_mod.VIDEO_IMPORT_KEY, self.video.currentData()))
        f.addRow("Ao inserir", self.video)
        hint = QLabel("Reduzido, o vídeo ocupa bem menos espaço (na biblioteca e na nuvem), com menos qualidade. "
                      "Um vídeo já inserido pode ser reduzido depois pelo botão direito › Reduzir vídeo.")
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color: {theme.MUTED};")
        f.addRow(hint)
        lay.addWidget(g)

        g = QGroupBox("Biblioteca")
        v = QVBoxLayout(g)
        path = QLabel(str(window.store.data_dir))
        path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        path.setWordWrap(True)
        v.addWidget(QLabel("A biblioteca deste computador fica na pasta:"))
        v.addWidget(path)
        row = QHBoxLayout()
        open_btn = QPushButton("Abrir a pasta")
        open_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(window.store.data_dir))))
        backup = QPushButton("Fazer cópia de segurança…")
        backup.setProperty("primary", True)
        backup.clicked.connect(self._backup)
        restore = QPushButton("Restaurar de uma cópia…")
        restore.clicked.connect(self._restore)
        row.addWidget(open_btn)
        row.addWidget(backup)
        row.addWidget(restore)
        v.addLayout(row)
        note = QLabel("A cópia é uma pasta comum (pendrive, HD externo, OneDrive), sem senha: quem tiver a pasta "
                      "lê os documentos. Guarde-a num lugar só seu. Restaurar não duplica documentos: fica a versão mais nova "
                      "de cada um, e o que não conferir com o original é recusado.")
        note.setWordWrap(True)
        note.setStyleSheet(f"color: {theme.MUTED};")
        v.addWidget(note)
        lay.addWidget(g)

        import nuvem_ui
        lay.addWidget(nuvem_ui.settings_group(self, window))

        import applock
        lay.addWidget(applock.settings_group(self, window.lock))

        g = QGroupBox("Inteligência no computador (sem internet depois de baixar)")
        v = QVBoxLayout(g)
        self.ai_box = v
        self._ai_rows()
        lay.addWidget(g)

        g = QGroupBox("Sobre")
        v = QVBoxLayout(g)
        import html
        about = QLabel(raw(f"<b>{core.APP_NAME}</b> " + html.escape(trf("para Windows, versão {}", core.APP_VERSION)) + "<br>"
                           "Color Software · colorsoftware.com.br<br><br>" + html.escape(tr(
                               "Fontes de escrita à mão: Caveat, Patrick Hand, Kalam e Indie Flower (SIL Open Font License). "
                               "Qt for Python (LGPL), PDFium (BSD), LiteRT-LM (Apache 2.0), Gemma 4 E2B e EmbeddingGemma 2, "
                               "da Google (Apache 2.0), faster-whisper e Whisper (MIT)."))))
        about.setWordWrap(True)
        about.setTextFormat(Qt.TextFormat.RichText)
        v.addWidget(about)
        lay.addWidget(g)
        lay.addStretch(1)
        close = QPushButton("Fechar")
        close.clicked.connect(self.accept)
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(close)
        outer.addLayout(row)

    def _ai_rows(self) -> None:
        try:
            import models
        except Exception:
            self.ai_box.addWidget(QLabel("Os componentes de IA não estão neste pacote."))
            return
        for spec in models.SPECS:
            self.ai_box.addWidget(models.ModelRow(self.window, spec, self))
        import handwriting
        hw = QLabel(("✓ " if handwriting.available() else "• ") + handwriting.status_text())
        hw.setWordWrap(True)
        self.ai_box.addWidget(hw)

    def _backup(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Onde guardar a cópia de segurança", str(Path.home()))
        if not folder:
            return
        if not self.window.store.sealed:
            # 0.5.1: sem o cofre, a cópia sai em texto claro (notas, imagens, PDFs, áudios e vídeos)
            box = QMessageBox(self)
            box.setWindowTitle("Cópia de segurança")
            box.setText("Sem o cofre, a cópia sai sem cifra.")
            box.setInformativeText("Quem tiver acesso à pasta da cópia (OneDrive, pendrive, outro computador) consegue "
                                   "ler os documentos e as mídias. Com o cofre ligado (Ajustes › Segurança), a cópia sai "
                                   "cifrada e só abre com a senha.")
            box.addButton("Cancelar", QMessageBox.ButtonRole.RejectRole)
            go = box.addButton("Copiar sem cifra", QMessageBox.ButtonRole.AcceptRole)
            box.exec()
            if box.clickedButton() is not go:
                return
        self.window.editor.save_now()
        dest = self.window.store.backup_to(Path(folder))
        QMessageBox.information(self, "Cópia de segurança", f"Cópia feita em:\n{dest}")

    def _restore(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Pasta da cópia de segurança", str(Path.home()))
        if not folder:
            return
        from store import RestoreError
        import vault
        import vault_ui
        self.window.editor.save_now()
        try:
            n = self.window.store.restore_from(Path(folder), unlock=vault_ui.unlock_backup(self))
        except (FileNotFoundError, RestoreError, vault.VaultError) as e:
            QMessageBox.warning(self, "Restaurar", str(e))
            return
        self.window.sidebar.refresh()
        rejected = getattr(self.window.store, "restore_rejected", [])
        msg = trn(n, "1 documento trazido da cópia.", "{} documentos trazidos da cópia.")
        if rejected:
            msg += "\n\n" + trn(len(rejected),
                                 "1 item da cópia foi recusado por não conferir (conteúdo diferente do esperado, formato "
                                 "estranho ou tamanho fora do limite). Se a cópia foi feita por você e não foi mexida, ela "
                                 "pode ter se danificado no disco.",
                                 "{} itens da cópia foram recusados por não conferirem (conteúdo diferente do esperado, "
                                 "formato estranho ou tamanho fora do limite). Se a cópia foi feita por você e não foi "
                                 "mexida, ela pode ter se danificado no disco.")
        QMessageBox.information(self, "Restaurar", raw(msg))
