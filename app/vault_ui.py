"""
Telas do cofre (0.4.0): destrancar ao abrir, ligar o cofre (com a chave de recuperação), destrancar com a
chave de recuperação e a passagem da biblioteca atual para o cofre. Adaptadas do cofre do Prumo 1.19.0.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QGuiApplication, QPixmap
from PySide6.QtWidgets import (QApplication, QCheckBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
                               QMessageBox, QProgressDialog, QPushButton, QVBoxLayout)

import core
import theme
import vault

MIN_LENGTH = 6          # senha do cofre: um pouco mais que a trava antiga (4), já que agora ela cifra as notas


def _muted(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setWordWrap(True)
    lab.setTextFormat(Qt.TextFormat.PlainText)
    lab.setStyleSheet(f"color: {theme.MUTED};")
    return lab


def _busy(fn, *args):
    """Argon2id leva alguns décimos de segundo: cursor de espera enquanto isso."""
    QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
    try:
        return fn(*args)
    finally:
        QApplication.restoreOverrideCursor()


class UnlockDialog(QDialog):
    """Ao abrir o Got It! com o cofre: senha (ou chave de recuperação) antes de qualquer nota aparecer."""

    def __init__(self, v: vault.Vault, parent=None, title: str = "Got It!", message: str | None = None):
        super().__init__(parent)
        self.vault = v
        self.used_recovery = False
        self.setWindowTitle(title)
        self.setMinimumWidth(380)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(26, 22, 26, 18)
        lay.setSpacing(10)
        logo = QLabel()
        pm = QPixmap(str(core.asset_path("logo-rounded.png")))
        if not pm.isNull():
            logo.setPixmap(pm.scaled(64, 64, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        head = QLabel(message or "As notas estão no cofre")
        head.setFont(theme.ui_font(14, True))
        head.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.field = QLineEdit()
        self.field.setEchoMode(QLineEdit.EchoMode.Password)
        self.field.setPlaceholderText("Senha do Got It!")
        self.field.setAccessibleName("Senha do Got It!")
        self.field.returnPressed.connect(self._try)
        self.error = QLabel("")
        self.error.setWordWrap(True)
        self.error.setStyleSheet(f"color: {theme.DANGER};")
        ok = QPushButton("Destrancar")
        ok.setProperty("primary", True)
        ok.clicked.connect(self._try)
        rec = QPushButton("Usar a chave de recuperação")
        rec.setFlat(True)
        rec.setStyleSheet(f"QPushButton {{ border: none; color: {theme.ACCENT}; background: transparent; }}")
        rec.clicked.connect(self._recovery)
        for w in (logo, head, self.field, self.error, ok, rec):
            lay.addWidget(w)

    def _try(self):
        pw = self.field.text()
        self.field.clear()
        try:
            ok = _busy(self.vault.unlock_password, pw)
        except vault.VaultError as exc:
            self.error.setText(str(exc))
            return
        if ok:
            self.accept()
        else:
            self.error.setText("Senha incorreta.")
            self.field.setFocus()

    def _recovery(self):
        if recovery_unlock(self, self.vault):
            self.used_recovery = True
            self.accept()


def recovery_unlock(parent, v: vault.Vault) -> bool:
    """Destranca pela chave de recuperação e pede uma senha nova (a antiga foi esquecida)."""
    dlg = QDialog(parent)
    dlg.setWindowTitle("Chave de recuperação")
    lay = QVBoxLayout(dlg)
    lay.addWidget(_muted("Digite a chave de recuperação que o Got It! mostrou quando o cofre foi ligado "
                         "(9 grupos de 4 letras e números)."))
    field = QLineEdit()
    field.setPlaceholderText("XXXX-XXXX-XXXX-XXXX-XXXX-XXXX-XXXX-XXXX-XXXX")
    field.setFont(QFont("Consolas", 11))
    lay.addWidget(field)
    error = QLabel("")
    error.setStyleSheet(f"color: {theme.DANGER};")
    error.setWordWrap(True)
    lay.addWidget(error)
    row = QHBoxLayout()
    row.addStretch()
    cancel = QPushButton("Cancelar")
    go = QPushButton("Destrancar")
    go.setProperty("primary", True)
    row.addWidget(cancel)
    row.addWidget(go)
    lay.addLayout(row)
    cancel.clicked.connect(dlg.reject)

    def attempt():
        try:
            ok = v.unlock_recovery(field.text())
        except vault.VaultError as exc:
            error.setText(str(exc))
            return
        if not ok:
            error.setText("Esta chave não abre este cofre.")
            return
        dlg.accept()
    go.clicked.connect(attempt)
    field.returnPressed.connect(attempt)
    if dlg.exec() != QDialog.DialogCode.Accepted:
        return False
    pw = ask_new_password(parent, "Nova senha do Got It!",
                          "O cofre foi destrancado com a chave de recuperação. Crie uma senha nova.")
    if pw:
        _busy(v.change_password, pw)
    return True


class NewPasswordDialog(QDialog):
    def __init__(self, parent, title: str, intro: str | None = None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.password: str | None = None
        lay = QVBoxLayout(self)
        if intro:
            lay.addWidget(_muted(intro))
        self.pw1, self.pw2 = QLineEdit(), QLineEdit()
        for e, ph in ((self.pw1, "Senha"), (self.pw2, "Repita a senha")):
            e.setEchoMode(QLineEdit.EchoMode.Password)
            e.setPlaceholderText(ph)
            e.setAccessibleName(ph)
            lay.addWidget(e)
        self.info = QLabel("")
        self.info.setStyleSheet(f"color: {theme.DANGER};")
        lay.addWidget(self.info)
        row = QHBoxLayout()
        row.addStretch()
        cancel = QPushButton("Cancelar")
        cancel.clicked.connect(self.reject)
        self.ok = QPushButton("Salvar senha")
        self.ok.setProperty("primary", True)
        self.ok.setEnabled(False)
        self.ok.clicked.connect(self._accept)
        row.addWidget(cancel)
        row.addWidget(self.ok)
        lay.addLayout(row)
        self.pw1.textChanged.connect(self._check)
        self.pw2.textChanged.connect(self._check)
        self.pw2.returnPressed.connect(lambda: self.ok.isEnabled() and self._accept())
        self.resize(400, 0)

    def _check(self):
        a, b = self.pw1.text(), self.pw2.text()
        self.info.setText(f"Use pelo menos {MIN_LENGTH} caracteres." if a and len(a) < MIN_LENGTH else
                          "As senhas não são iguais." if b and a != b else "")
        self.ok.setEnabled(len(a) >= MIN_LENGTH and a == b)

    def _accept(self):
        self.password = self.pw1.text()
        self.accept()


def ask_new_password(parent, title: str, intro: str | None = None) -> str | None:
    dlg = NewPasswordDialog(parent, title, intro)
    return dlg.password if dlg.exec() == QDialog.DialogCode.Accepted else None


class RecoveryKeyDialog(QDialog):
    """Mostra a chave de recuperação uma vez; só fecha depois de a pessoa confirmar que guardou."""

    def __init__(self, parent, code: str):
        super().__init__(parent)
        self.setWindowTitle("Chave de recuperação do cofre")
        self.code = code
        lay = QVBoxLayout(self)
        lay.addWidget(_muted("Se você esquecer a senha, esta chave é o único jeito de abrir as notas. Nem a Color "
                             "Software consegue recuperá-las. Anote num papel ou salve num lugar fora deste "
                             "computador (um pendrive, o gerenciador de senhas)."))
        key = QLabel(code)
        key.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        key.setFont(QFont("Consolas", 13, QFont.Weight.Bold))
        key.setAlignment(Qt.AlignmentFlag.AlignCenter)
        key.setStyleSheet(f"background: {theme.CARD}; border: 1px solid {theme.LINE}; border-radius: 8px; padding: 12px;")
        lay.addWidget(key)
        row = QHBoxLayout()
        copy = QPushButton("Copiar")
        save = QPushButton("Salvar num arquivo…")
        row.addWidget(copy)
        row.addWidget(save)
        row.addStretch()
        lay.addLayout(row)
        self.done_box = QCheckBox("Guardei a chave de recuperação num lugar seguro")
        lay.addWidget(self.done_box)
        self.ok = QPushButton("Continuar")
        self.ok.setProperty("primary", True)
        self.ok.setEnabled(False)
        lay.addWidget(self.ok, 0, Qt.AlignmentFlag.AlignRight)
        self.done_box.toggled.connect(self.ok.setEnabled)
        self.ok.clicked.connect(self.accept)
        copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(code))
        save.clicked.connect(self._save)

    def _save(self):
        path, _ = QFileDialog.getSaveFileName(self, "Salvar a chave de recuperação",
                                              str(Path.home() / "Got It - chave de recuperação.txt"), "Texto (*.txt)")
        if path:
            Path(path).write_text("Chave de recuperação do cofre do Got It!\n\n" + self.code + "\n", encoding="utf-8")

    def reject(self):                      # fechar pelo X também exige a confirmação
        if self.done_box.isChecked():
            super().reject()


def enable_vault(window, password: str) -> bool:
    """Cria o cofre com `password`, mostra a chave de recuperação e passa a biblioteca para o cofre."""
    store = window.store
    v, code = _busy(vault.Vault.create, store.data_dir, password)
    RecoveryKeyDialog(window, code).exec()
    window.prepare_for_vault()
    prog = QProgressDialog("Passando as notas e as mídias para o cofre…", "", 0, 0, window)
    prog.setWindowTitle("Cofre do Got It!")
    prog.setCancelButton(None)
    prog.setWindowModality(Qt.WindowModality.WindowModal)
    prog.setMinimumDuration(0)
    prog.show()

    def progress(i, n):
        prog.setMaximum(n)
        prog.setValue(i)
        QApplication.processEvents()
    try:
        store.attach_vault(v, progress)
    finally:
        prog.close()
    window.settings.setValue("appLockHash", "")        # a senha agora é a do cofre
    window.settings.setValue("vaultOffered", "true")
    window.vault_ready()
    return True


class OfferDialog(QDialog):
    """Primeira abertura da 0.4.0: o cofre oferecido, já marcado (decisão 1 do plano)."""

    def __init__(self, window, has_password: bool):
        super().__init__(window)
        self.setWindowTitle("Proteger as notas")
        self.setMinimumWidth(460)
        self.has_password = has_password
        self.password: str | None = None
        lay = QVBoxLayout(self)
        title = QLabel("Cifrar as notas neste computador")
        title.setFont(theme.ui_font(14, True))
        lay.addWidget(title)
        lay.addWidget(_muted(
            "Com o cofre, as notas, os títulos, as imagens, os PDFs, os áudios e os vídeos ficam cifrados no disco. "
            "Sem a senha, ninguém consegue lê-los: nem outro programa da sua conta, nem quem levar o disco ou a "
            "cópia de segurança. O Got It! pede a senha ao abrir e depois de um tempo sem uso."))
        self.box = QCheckBox("Ligar o cofre (recomendado)")
        self.box.setChecked(True)
        lay.addWidget(self.box)
        self.pw1, self.pw2 = QLineEdit(), QLineEdit()
        if has_password:
            self.pw1.setPlaceholderText("A senha atual do Got It!")
            lay.addWidget(_muted("O cofre usa a senha que você já tem no Got It!."))
            fields = (self.pw1,)
        else:
            self.pw1.setPlaceholderText("Crie uma senha")
            self.pw2.setPlaceholderText("Repita a senha")
            fields = (self.pw1, self.pw2)
        for e in fields:
            e.setEchoMode(QLineEdit.EchoMode.Password)
            e.setAccessibleName(e.placeholderText())
            lay.addWidget(e)
        self.info = QLabel("")
        self.info.setStyleSheet(f"color: {theme.DANGER};")
        self.info.setWordWrap(True)
        lay.addWidget(self.info)
        row = QHBoxLayout()
        row.addStretch()
        later = QPushButton("Agora não")
        self.go = QPushButton("Continuar")
        self.go.setProperty("primary", True)
        row.addWidget(later)
        row.addWidget(self.go)
        lay.addLayout(row)
        later.clicked.connect(self.reject)
        self.go.clicked.connect(self._go)
        self.box.toggled.connect(lambda on: [e.setEnabled(on) for e in fields])
        self.verify = None

    def _go(self):
        if not self.box.isChecked():
            self.reject()
            return
        a, b = self.pw1.text(), self.pw2.text()
        if self.has_password:
            if not (self.verify and self.verify(a)):
                self.info.setText("Senha incorreta.")
                return
        elif len(a) < MIN_LENGTH:
            self.info.setText(f"Use pelo menos {MIN_LENGTH} caracteres.")
            return
        elif a != b:
            self.info.setText("As senhas não são iguais.")
            return
        self.password = a
        self.accept()


def offer(window) -> None:
    """Oferece o cofre uma vez (e de novo pelos Ajustes)."""
    if window.store.sealed or str(window.settings.value("vaultOffered", "false")).lower() == "true":
        return
    import applock
    has_pw = bool(window.settings.value(applock.K_HASH, "") or "")
    dlg = OfferDialog(window, has_pw)
    dlg.verify = lambda pw: applock.verify_password(pw, window.settings.value(applock.K_HASH, "") or "")
    window.settings.setValue("vaultOffered", "true")
    if dlg.exec() == QDialog.DialogCode.Accepted and dlg.password:
        enable_vault(window, dlg.password)


def unlock_backup(parent):
    """Para restaurar uma cópia cifrada: devolve a função que pede a senha do cofre daquela cópia."""
    def ask(v: vault.Vault) -> bool:
        dlg = UnlockDialog(v, parent, "Cópia cifrada", "Esta cópia está no cofre: digite a senha dela")
        return dlg.exec() == QDialog.DialogCode.Accepted
    return ask


def change_password(parent, v: vault.Vault) -> None:
    from PySide6.QtWidgets import QInputDialog
    text, ok = QInputDialog.getText(parent, "Mudar senha", "Senha atual:", QLineEdit.EchoMode.Password)
    if not ok:
        return
    test = vault.Vault.load(v.keyfile)
    if not _busy(test.unlock_password, text):
        QMessageBox.warning(parent, "Mudar senha", "Senha atual incorreta.")
        return
    test.lock()
    pw = ask_new_password(parent, "Nova senha do Got It!")
    if pw:
        _busy(v.change_password, pw)
        QMessageBox.information(parent, "Mudar senha", "Senha trocada. As notas não precisaram ser cifradas de novo.")


def new_recovery(parent, v: vault.Vault) -> None:
    if QMessageBox.question(parent, "Nova chave de recuperação",
                            "Gerar uma nova chave de recuperação? A chave anterior deixa de valer.") \
            != QMessageBox.StandardButton.Yes:
        return
    RecoveryKeyDialog(parent, v.new_recovery()).exec()
