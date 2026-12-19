"""
Janela "Exportar como PDF com senha" (0.6.3). Pede a senha duas vezes, com as regras do cofre (12 ou mais
caracteres) e o medidor de força. De propósito, não há "Gerar senha" nem nenhuma forma de copiar a senha
daqui: os campos não copiam nem recortam (teclado, menu ou arrastar), mesmo com "Mostrar a senha" ligado.
Colar nos campos continua valendo (senha vinda de um gerenciador de senhas).
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QCheckBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout

import passwords
import pdfsenha
import theme


class NoCopyLineEdit(QLineEdit):
    """Campo de senha do qual o texto não sai: sem copiar, recortar, menu de contexto nem arrastar."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setEchoMode(QLineEdit.EchoMode.Password)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        self.setDragEnabled(False)

    def keyPressEvent(self, event):
        if event.matches(QKeySequence.StandardKey.Copy) or event.matches(QKeySequence.StandardKey.Cut):
            event.accept()
            return
        super().keyPressEvent(event)

    # Também o que chega pelos atalhos que o próprio QLineEdit trata antes (ShortcutOverride).
    def event(self, e):
        from PySide6.QtCore import QEvent
        if e.type() == QEvent.Type.ShortcutOverride and (e.matches(QKeySequence.StandardKey.Copy)
                                                         or e.matches(QKeySequence.StandardKey.Cut)):
            e.accept()
            return True
        return super().event(e)

    def copy(self):          # chamado por código (ou acessibilidade): não faz nada
        return

    def cut(self):
        return


def _muted(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setWordWrap(True)
    lbl.setStyleSheet(f"color: {theme.MUTED};")
    return lbl


class PdfPasswordDialog(QDialog):
    def __init__(self, parent, simple: bool):
        super().__init__(parent)
        self.setWindowTitle("Exportar como PDF com senha")
        self.password: str | None = None
        lay = QVBoxLayout(self)
        lay.addWidget(_muted(
            "O PDF da nota só vai abrir com esta senha, em qualquer leitor de PDF (Adobe, Edge, Chrome, iPhone). Usa a "
            "criptografia padrão de PDF (AES-256). Maiúsculas e minúsculas fazem diferença." if simple else
            "O PDF do documento só vai abrir com esta senha, em qualquer leitor de PDF (Adobe, Edge, Chrome, iPhone). Usa "
            "a criptografia padrão de PDF (AES-256). Maiúsculas e minúsculas fazem diferença."))
        self.pw1, self.pw2 = NoCopyLineEdit(), NoCopyLineEdit()
        for e, ph in ((self.pw1, "Senha (12 ou mais caracteres)"), (self.pw2, "Repita a senha")):
            e.setPlaceholderText(ph)
            e.setAccessibleName(ph)
            lay.addWidget(e)
        self.show_box = QCheckBox("Mostrar a senha")
        self.show_box.toggled.connect(lambda on: [e.setEchoMode(QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password)
                                                  for e in (self.pw1, self.pw2)])
        lay.addWidget(self.show_box)
        self.strength = _muted(passwords.strength("", generator=False)[0])
        lay.addWidget(self.strength)
        self.info = QLabel("")
        self.info.setWordWrap(True)
        self.info.setStyleSheet(f"color: {theme.DANGER};")
        lay.addWidget(self.info)
        warn = QLabel("Importante: o Got It! não guarda esta senha. Se ela for esquecida, não há como abrir o PDF. "
                      "Mande a senha por um canal diferente do PDF (se o PDF vai por e-mail, a senha vai por mensagem "
                      "ou de viva voz). Evite acentos e “ç”: alguns leitores de PDF não os entendem.")
        warn.setWordWrap(True)
        warn.setStyleSheet("color: #B45309;")
        lay.addWidget(warn)
        row = QHBoxLayout()
        row.addStretch()
        cancel = QPushButton("Cancelar")
        cancel.clicked.connect(self.reject)
        self.ok = QPushButton("Exportar…")
        self.ok.setProperty("primary", True)
        self.ok.setEnabled(False)
        self.ok.clicked.connect(self._accept)
        row.addWidget(cancel)
        row.addWidget(self.ok)
        lay.addLayout(row)
        self.pw1.textChanged.connect(self._check)
        self.pw2.textChanged.connect(self._check)
        self.pw2.returnPressed.connect(lambda: self.ok.isEnabled() and self._accept())
        self.resize(440, 0)

    def _check(self):
        a, b = self.pw1.text(), self.pw2.text()
        msg = pdfsenha.check(a) if a else None
        if not msg and b and a != b:
            msg = "As senhas não são iguais."
        self.info.setText(msg or "")
        self.strength.setText(passwords.strength(a, generator=False)[0])
        self.ok.setEnabled(bool(a) and a == b and msg is None)

    def _accept(self):
        if pdfsenha.check(self.pw1.text()) or self.pw1.text() != self.pw2.text():
            return
        self.password = self.pw1.text()
        self.accept()

    def done(self, r):
        # A senha não fica nos campos depois que a janela fecha.
        for e in (self.pw1, self.pw2):
            e.clear()
        super().done(r)


def ask(parent, simple: bool = False) -> str | None:
    dlg = PdfPasswordDialog(parent, simple)
    dlg.exec()
    return dlg.password
