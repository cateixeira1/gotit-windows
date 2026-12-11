"""
Senha para abrir o Got It! e esconder a janela em capturas de tela (0.2.0, ponto G08 da segurança).

Vem da trava do Prumo PDF para Windows 1.17.0 (app_window.py, security.py e ios_kit.LockOverlay, branch
seguranca-1.17.0 de prumo-pdf-windows), adaptada à janela do Got It!:

- a senha não é guardada, só um resumo dela (PBKDF2-SHA256, 600 mil rodadas, com valor aleatório próprio);
- o Got It! trava ao abrir, depois de um tempo sem uso, quando o Windows é bloqueado (Win+L, tampa fechada,
  troca de usuário) e ao suspender; Ctrl+Shift+L trava na hora;
- sob a trava, as telas ficam escondidas, e não só cobertas (programas que leem a janela pelas funções de
  acessibilidade do Windows não veem títulos nem texto), a nota é salva e as janelas abertas do app se fecham;
- depois de 5 senhas erradas seguidas, cada tentativa espera: 5 s, 10 s, 20 s... até 5 min, e a espera vale
  mesmo fechando e abrindo o app;
- "Esconder o Got It! em capturas de tela" (SetWindowDisplayAffinity com WDA_EXCLUDEFROMCAPTURE, Windows 10
  2004 ou mais novo): a janela sai preta em capturas, gravações e reuniões por vídeo.

Com o cofre (0.4.0, vault.py), a senha deixa de ter resumo guardado: ela destranca a chave que cifra as
notas, e travar apaga a chave da memória (a janela fecha a nota e esquece títulos, imagens e o índice de
busca). Sem o cofre, a trava continua só da tela.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import sys
import time

from PySide6.QtCore import QAbstractNativeEventFilter, QCoreApplication, QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QFormLayout, QFrame, QGroupBox, QHBoxLayout,
                               QInputDialog, QLabel, QLineEdit, QMessageBox, QPushButton, QVBoxLayout, QWidget)

import core
import theme

ITERATIONS = 600_000             # recomendação atual da OWASP para PBKDF2-HMAC-SHA256
MIN_LENGTH = 4
FREE_TRIES, FIRST_WAIT, MAX_WAIT = 5, 5, 300
IDLE_OPTIONS = [(0, "Só ao abrir o Got It!"), (1, "Depois de 1 minuto sem uso"), (5, "Depois de 5 minutos sem uso"),
                (10, "Depois de 10 minutos sem uso"), (30, "Depois de 30 minutos sem uso")]
SHORTCUT = "Ctrl+Shift+L"

# Ajustes (QSettings do Got It!: no Windows, HKCU\Software\Color Software\Got It)
K_HASH, K_IDLE, K_FAILS, K_WAIT, K_CAPTURE = ("appLockHash", "appLockIdle", "appLockFailures", "appLockWaitUntil",
                                               "hideFromCapture")


def hash_password(password: str, iterations: int = ITERATIONS) -> str:
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return "pbkdf2_sha256${}${}${}".format(iterations, base64.b64encode(salt).decode(),
                                           base64.b64encode(digest).decode())


def verify_password(password: str, stored: str | None) -> bool:
    if not stored:
        return False
    try:
        algo, iterations, salt, digest = stored.split("$")
        if algo != "pbkdf2_sha256" or not 100_000 <= int(iterations) <= 10_000_000:
            return False
        test = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), base64.b64decode(salt), int(iterations))
        return hmac.compare_digest(test, base64.b64decode(digest))
    except (ValueError, TypeError):
        return False


class _SessionWatch(QAbstractNativeEventFilter):
    """
    Avisa a janela quando o Windows bloqueia a sessão (Win+L, troca de usuário) ou entra em suspensão.

    É um filtro do aplicativo, e não um nativeEvent da janela, para poder sair antes do fim do Python: um
    nativeEvent em Python chamado durante o encerramento do interpretador derruba o processo (Prumo 1.17.0).
    """
    WM_WTSSESSION_CHANGE, WTS_SESSION_LOCK = 0x02B1, 0x7
    WM_POWERBROADCAST, PBT_APMSUSPEND = 0x0218, 0x4
    _instance = None

    def __init__(self):
        super().__init__()
        self.windows = {}  # hwnd -> weakref do AppLock

    @classmethod
    def watch(cls, lock, hwnd: int) -> None:
        import weakref
        if cls._instance is None:
            app = QCoreApplication.instance()
            if app is None:
                return
            cls._instance = cls()
            app.installNativeEventFilter(cls._instance)
            app.aboutToQuit.connect(cls.stop)
            import atexit
            atexit.register(cls.stop)
        cls._instance.windows[hwnd] = weakref.ref(lock)

    @classmethod
    def stop(cls) -> None:
        inst, cls._instance = cls._instance, None
        if inst is None:
            return
        app = QCoreApplication.instance()
        if app is not None:
            app.removeNativeEventFilter(inst)
        try:
            import ctypes
            for hwnd in inst.windows:
                ctypes.windll.wtsapi32.WTSUnRegisterSessionNotification(hwnd)
        except Exception:  # noqa: BLE001
            pass
        inst.windows.clear()

    def nativeEventFilter(self, event_type, message):  # noqa: N802 - nome do Qt
        try:
            if bytes(event_type) == b"windows_generic_MSG":
                from ctypes import wintypes
                msg = wintypes.MSG.from_address(int(message))
                if (msg.message == self.WM_WTSSESSION_CHANGE and msg.wParam == self.WTS_SESSION_LOCK) or \
                        (msg.message == self.WM_POWERBROADCAST and msg.wParam == self.PBT_APMSUSPEND):
                    ref = self.windows.get(int(msg.hWnd or 0))
                    lock = ref() if ref else None
                    if lock is not None:
                        QTimer.singleShot(0, lock.lock_now)
        except Exception:  # noqa: BLE001
            pass
        return False, 0


class LockOverlay(QWidget):
    """Tela de trava: cobre a janela inteira até a senha certa ser digitada."""

    unlocked = Signal()

    def __init__(self, window: QWidget, verify, on_forgot):
        super().__init__(window)
        self.verify = verify
        self.setAccessibleName("Got It! bloqueado")
        box = QFrame(self)
        box.setObjectName("lockBox")
        box.setFixedWidth(340)
        box.setStyleSheet(f"#lockBox {{ background: {theme.CARD}; border-radius: 18px; border: 1px solid {theme.LINE}; }}")
        lay = QVBoxLayout(box)
        lay.setContentsMargins(26, 26, 26, 22)
        lay.setSpacing(12)
        logo = QLabel()
        pm = QPixmap(str(core.asset_path("logo-rounded.png")))
        if not pm.isNull():
            logo.setPixmap(pm.scaled(72, 72, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title = QLabel("O Got It! está bloqueado")
        title.setFont(theme.ui_font(15, True))
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.field = QLineEdit()
        self.field.setEchoMode(QLineEdit.EchoMode.Password)
        self.field.setPlaceholderText("Senha do Got It!")
        self.field.setAccessibleName("Senha do Got It!")
        self.field.returnPressed.connect(self._try)
        self.error = QLabel("")
        self.error.setWordWrap(True)
        self.error.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.error.setStyleSheet(f"color: {theme.DANGER};")
        self.button = QPushButton("Desbloquear")
        self.button.setProperty("primary", True)
        self.button.clicked.connect(self._try)
        forgot = QPushButton("Esqueci a senha")
        forgot.setFlat(True)
        forgot.setStyleSheet(f"QPushButton {{ border: none; color: {theme.ACCENT}; background: transparent; }}")
        forgot.clicked.connect(on_forgot)
        for w in (logo, title, self.field, self.error, self.button, forgot):
            lay.addWidget(w)
        self.box = box
        self.credit = QLabel("Color Software", self)
        self.credit.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.credit.setStyleSheet(f"color: {theme.MUTED};")
        window.installEventFilter(self)
        self._place()

    def eventFilter(self, obj, ev):  # noqa: N802 - nome do Qt
        if ev.type() == QEvent.Type.Resize and obj is self.parentWidget():
            self.setGeometry(obj.rect())
            self._place()
        return False

    def _place(self):
        self.box.adjustSize()
        self.box.move((self.width() - self.box.width()) // 2, max(16, (self.height() - self.box.height()) // 2 - 20))
        self.credit.setGeometry(0, self.height() - 40, self.width(), 24)

    def paintEvent(self, _):  # noqa: N802 - nome do Qt
        QPainter(self).fillRect(self.rect(), QColor(theme.WINDOW))

    def mousePressEvent(self, e):  # noqa: N802 - nome do Qt
        self.field.setFocus()

    def show_lock(self):
        self.field.clear()
        self.error.setText("")
        self.setGeometry(self.parentWidget().rect())
        self._place()
        self.show()
        self.raise_()
        self.field.setFocus()

    def _try(self):
        result = self.verify(self.field.text())
        self.field.clear()
        if result is True:
            self.hide()
            self.unlocked.emit()
        else:
            self.error.setText(result if isinstance(result, str) else "Senha incorreta.")
            self.field.setFocus()


class AppLock(QObject):
    """Trava da janela principal (MainWindow): senha, tempo sem uso, bloqueio do Windows e capturas de tela."""

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.settings = window.settings
        self.overlay = LockOverlay(window, self.try_unlock, self.forgot)
        self.overlay.hide()
        self.overlay.unlocked.connect(self._after_unlock)
        self._hidden: list = []
        self._idle = QTimer(self)
        self._idle.setSingleShot(True)
        self._idle.timeout.connect(self.lock_now)
        self._input_events = {QEvent.Type.MouseButtonPress, QEvent.Type.KeyPress, QEvent.Type.Wheel,
                              QEvent.Type.TabletPress, QEvent.Type.TouchBegin}
        self._filtering = False
        QShortcut(QKeySequence(SHORTCUT), window, self.lock_now)
        self._wts_hwnd = None
        self.restart_idle()

    # ------------------------------------------------------------------ estado
    @property
    def sealed(self) -> bool:
        return bool(getattr(self.window, "store", None) is not None and self.window.store.sealed)

    @property
    def enabled(self) -> bool:
        return self.sealed or bool(self.settings.value(K_HASH, "") or "")

    @property
    def is_locked(self) -> bool:
        return self.overlay.isVisible()

    def verify(self, password: str) -> bool:
        if self.sealed:
            v = self.window.store.vault
            if v.unlocked:                        # conferência com o cofre aberto (Ajustes): numa cópia
                import vault
                test = vault.Vault.load(v.keyfile)
                ok = test.unlock_password(password)
                test.lock()
                return ok
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                return v.unlock_password(password)          # destranca a chave das notas
            finally:
                QApplication.restoreOverrideCursor()
        return verify_password(password, self.settings.value(K_HASH, "") or "")

    def set_password(self, password: str | None) -> None:
        self.settings.setValue(K_HASH, hash_password(password) if password else "")
        self.settings.sync()
        self.restart_idle()

    def idle_minutes(self) -> int:
        try:
            return int(self.settings.value(K_IDLE, 10) or 0)
        except (TypeError, ValueError):
            return 10

    def set_idle_minutes(self, minutes: int) -> None:
        self.settings.setValue(K_IDLE, int(minutes))
        self.restart_idle()

    # ------------------------------------------------------------------ travar e destravar
    def try_unlock(self, password: str):
        """True (certa), False (errada) ou o texto a mostrar quando há espera."""
        now = time.time()
        try:
            until = float(self.settings.value(K_WAIT, 0) or 0)
            fails = int(self.settings.value(K_FAILS, 0) or 0)
        except (TypeError, ValueError):
            until, fails = 0.0, FREE_TRIES
        if now < until:
            return f"Muitas tentativas. Tente de novo em {int(until - now) + 1} s."
        if self.verify(password):
            self.settings.setValue(K_FAILS, 0)
            self.settings.setValue(K_WAIT, 0)
            if self.sealed:                       # 0.5.1: senha antiga fraca? a janela sugere trocar
                import vault_ui
                vault_ui.note_password(password)
            return True
        fails += 1
        self.settings.setValue(K_FAILS, fails)
        if fails >= FREE_TRIES:
            wait = min(MAX_WAIT, FIRST_WAIT * 2 ** (fails - FREE_TRIES))
            self.settings.setValue(K_WAIT, now + wait)
            return f"Senha incorreta. Aguarde {wait} s para tentar de novo."
        return False

    def lock_now(self) -> None:
        if not self.enabled or self.is_locked:
            return
        w = self.window
        try:
            w.editor.save_now()
            w.editor.media.stop()
        except Exception:  # noqa: BLE001 - travar nunca pode falhar por causa da nota
            pass
        # janelas do app abertas por cima (Ajustes, vídeo, Lixeira...) se fecham
        for top in QApplication.topLevelWidgets():
            if isinstance(top, QDialog) and top.isVisible():
                top.reject()
        self._hidden = [c for c in w.findChildren(QWidget, options=Qt.FindChildOption.FindDirectChildrenOnly)
                        if c is not self.overlay and c.isVisible() and c.isWidgetType() and not c.isWindow()]
        if w.centralWidget() is not None and w.centralWidget() not in self._hidden:
            self._hidden.append(w.centralWidget())
        for c in self._hidden:
            c.hide()
        # atalhos da janela (Ctrl+N, Ctrl+Shift+F...) não funcionam sob a trava
        self._shortcuts = [s for s in w.findChildren(QShortcut) if s.isEnabled()]
        for s in self._shortcuts:
            s.setEnabled(False)
        self._idle.stop()
        self.overlay.show_lock()
        if self.sealed:
            self.window.vault_locked()            # a chave sai da memória, junto com o que foi decifrado

    def _after_unlock(self) -> None:
        if self.sealed:
            self.window.vault_unlocked()
        for c in self._hidden:
            c.show()
        self._hidden = []
        for s in getattr(self, "_shortcuts", []):
            s.setEnabled(True)
        self._shortcuts = []
        self.restart_idle()
        if hasattr(self.window, "open_pending_docx"):
            QTimer.singleShot(0, self.window.open_pending_docx)    # .docx pedido enquanto estava trancado

    def _update_filter(self) -> None:
        """O filtro de eventos do app inteiro (tempo sem uso, janelas novas) só existe quando é preciso: em
        Python, ele custa em cada evento."""
        want = self.enabled or (sys.platform == "win32" and self.hide_from_capture())
        app = QApplication.instance()
        if want and not self._filtering:
            app.installEventFilter(self)
        elif not want and self._filtering:
            app.removeEventFilter(self)
        self._filtering = want

    def restart_idle(self) -> None:
        self._update_filter()
        minutes = self.idle_minutes()
        if self.enabled and minutes > 0:
            self._idle.start(minutes * 60_000)
        else:
            self._idle.stop()

    def eventFilter(self, obj, ev):  # noqa: N802 - nome do Qt
        if ev.type() == QEvent.Type.Show and sys.platform == "win32" and self.hide_from_capture() \
                and isinstance(obj, QWidget) and obj.isWindow():
            QTimer.singleShot(0, self.apply_capture_protection)      # janelas novas do app também somem
        if ev.type() in self._input_events and not self.is_locked and self.enabled:
            if not self._idle.isActive() or self._idle.remainingTime() < self._idle.interval() - 2000:
                self.restart_idle()
        return False

    def forgot(self) -> None:
        if self.sealed:
            import vault_ui
            if vault_ui.recovery_unlock(self.window, self.window.store.vault):
                self.settings.setValue(K_FAILS, 0)
                self.settings.setValue(K_WAIT, 0)
                self.overlay.hide()
                self.overlay.unlocked.emit()
            return
        QMessageBox.information(
            self.window, "Esqueceu a senha do Got It?",
            "Por segurança, não há como ver a senha. Dá para desfazer o bloqueio apagando a senha dos ajustes do "
            "Got It!: o passo a passo está no LEIA-ME (seção “Esqueci a senha do Got It!”). Os documentos não são "
            "afetados.")

    # ------------------------------------------------------------------ Windows
    def window_shown(self) -> None:
        """Chamada no showEvent da janela: avisos de bloqueio do Windows e proteção contra capturas."""
        if sys.platform != "win32":
            return
        hwnd = int(self.window.winId())
        if self._wts_hwnd != hwnd:
            try:
                import ctypes
                if ctypes.windll.wtsapi32.WTSRegisterSessionNotification(hwnd, 0):   # NOTIFY_FOR_THIS_SESSION
                    self._wts_hwnd = hwnd
                    _SessionWatch.watch(self, hwnd)
            except Exception:  # noqa: BLE001
                pass
        self.apply_capture_protection()

    def hide_from_capture(self) -> bool:
        return str(self.settings.value(K_CAPTURE, "false")).lower() in ("true", "1")

    def set_hide_from_capture(self, on: bool) -> bool:
        self.settings.setValue(K_CAPTURE, "true" if on else "false")
        self._update_filter()
        return self.apply_capture_protection()

    def apply_capture_protection(self) -> bool:
        if sys.platform != "win32":
            return False
        try:
            import ctypes
            user32 = ctypes.windll.user32
            ok = True
            for w in [self.window] + [t for t in QApplication.topLevelWidgets() if t.isVisible() and t is not self.window]:
                hwnd = int(w.winId())
                if not self.hide_from_capture():
                    ok = bool(user32.SetWindowDisplayAffinity(hwnd, 0)) and ok
                else:  # WDA_EXCLUDEFROMCAPTURE (0x11); em Windows antigo, WDA_MONITOR (0x1, janela preta)
                    ok = bool(user32.SetWindowDisplayAffinity(hwnd, 0x11) or user32.SetWindowDisplayAffinity(hwnd, 0x1)) and ok
            return ok
        except Exception:  # noqa: BLE001
            return False


# ====================================================================== Ajustes
def settings_group(dialog, lock: AppLock) -> QGroupBox:
    """Grupo "Segurança" dos Ajustes."""
    g = QGroupBox("Segurança")
    v = QVBoxLayout(g)
    status = QLabel()
    status.setWordWrap(True)
    row = QHBoxLayout()
    create = QPushButton("Criar senha…")
    change = QPushButton("Mudar senha…")
    remove = QPushButton("Remover senha…")
    seal = QPushButton("Ligar o cofre…")
    recovery = QPushButton("Nova chave de recuperação…")
    for b in (seal, create, change, remove, recovery):
        row.addWidget(b)
    row.addStretch()
    # 0.5.0: envios cifrados com o Prumo PDF (exchange_ui.py)
    link_row = QHBoxLayout()
    link = QPushButton("Conectar ao Prumo PDF…")
    link_status = QLabel("")
    link_status.setWordWrap(True)
    link_status.setStyleSheet(f"color: {theme.MUTED};")
    link_row.addWidget(link)
    link_row.addWidget(link_status, 1)
    idle = QComboBox()
    for minutes, label in IDLE_OPTIONS:
        idle.addItem(label, minutes)
    idle.setCurrentIndex(max(0, idle.findData(lock.idle_minutes())))
    idle.currentIndexChanged.connect(lambda _i: lock.set_idle_minutes(idle.currentData()))
    form = QFormLayout()
    form.addRow("Pedir a senha", idle)
    hide = QCheckBox("Esconder o Got It! em capturas e compartilhamentos de tela")
    hide.setChecked(lock.hide_from_capture())
    hide.toggled.connect(lock.set_hide_from_capture)
    hide_note = QLabel("Ligado, a janela aparece preta em capturas de tela, gravações e reuniões por vídeo, inclusive "
                       "para programas que tiram fotos da tela escondidos.")
    note = QLabel("")
    for lab in (hide_note, note):
        lab.setWordWrap(True)
        lab.setStyleSheet(f"color: {theme.MUTED};")

    def refresh():
        on = lock.enabled
        sealed = lock.sealed
        if sealed:
            status.setText(f"Cofre ligado: os documentos, as notas e as mídias estão cifrados no disco. O Got It! pede a senha ao "
                           f"abrir, depois do tempo sem uso escolhido e quando o Windows é bloqueado ({SHORTCUT} "
                           "tranca na hora); trancado, a chave sai da memória.")
            note.setText("Esqueceu a senha? Na tela de senha, use “Usar a chave de recuperação”. Sem a senha e sem a "
                         "chave, os documentos não podem ser abertos por ninguém.")
        else:
            status.setText(f"Senha para abrir o Got It!: ligada. Ele pede a senha ao abrir, depois do tempo sem uso "
                           f"escolhido e quando o Windows é bloqueado ({SHORTCUT} bloqueia na hora)." if on else
                           "Senha para abrir o Got It!: desligada. Qualquer pessoa diante deste computador abre os documentos.")
            note.setText("Sem o cofre, os documentos ficam no disco sem cifra: quem tiver acesso à pasta da biblioteca (outro "
                         "programa da sua conta, ou o disco ligado em outro computador) consegue lê-los. Ligue o cofre "
                         "para cifrá-las com a senha.")
        seal.setVisible(not sealed)
        recovery.setVisible(sealed)
        link.setVisible(sealed)
        import exchange_ui
        link_status.setText((exchange_ui.status_text(lock.window) or "") if sealed else "")
        link_status.setVisible(sealed)
        create.setVisible(not on)
        change.setVisible(on)
        remove.setVisible(on and not sealed)
        idle.setEnabled(on)

    def ask_new(title: str) -> str | None:
        dlg = PasswordDialog(dialog, title)
        return dlg.password if dlg.exec() == QDialog.DialogCode.Accepted else None

    def ask_current(title: str) -> bool:
        text, ok = QInputDialog.getText(dialog, title, "Senha atual:", QLineEdit.EchoMode.Password)
        if not ok:
            return False
        result = lock.try_unlock(text)
        if result is True:
            dialog._last_password = text
            return True
        QMessageBox.warning(dialog, title, result if isinstance(result, str) else "Senha atual incorreta.")
        return False

    def do_create():
        pw = ask_new("Criar senha do Got It!")
        if pw:
            lock.set_password(pw)
            refresh()

    def do_seal():
        import vault_ui
        if lock.enabled:
            if not ask_current("Ligar o cofre"):
                return
            text = getattr(dialog, "_last_password", None)
            import passwords
            reason = passwords.problem(text) if text else None
            if reason:                            # 0.5.1: a senha da trava (mínimo 4) não basta para o cofre
                text = vault_ui.ask_new_password(dialog, "Senha do cofre",
                                                 f"A senha atual do Got It! é fraca para cifrar os documentos. {reason} "
                                                 "Crie a senha do cofre: ela passa a abrir o Got It!.")
        else:
            text = vault_ui.ask_new_password(dialog, "Senha do cofre",
                                             "Esta senha abre o Got It! e cifra os documentos. Guarde-a bem.")
        if text:
            dialog._last_password = None
            vault_ui.enable_vault(lock.window, text)
        refresh()

    def do_recovery():
        import vault_ui
        vault_ui.new_recovery(dialog, lock.window.store.vault)

    def do_change():
        if lock.sealed:
            import vault_ui
            vault_ui.change_password(dialog, lock.window.store.vault)
            return
        if ask_current("Mudar senha"):
            pw = ask_new("Nova senha do Got It!")
            if pw:
                lock.set_password(pw)
        refresh()

    def do_remove():
        if ask_current("Remover senha"):
            lock.set_password(None)
        refresh()

    def do_link():
        import exchange_ui
        exchange_ui.connect(lock.window, dialog)
        refresh()

    link.clicked.connect(do_link)
    seal.clicked.connect(do_seal)
    recovery.clicked.connect(do_recovery)
    create.clicked.connect(do_create)
    change.clicked.connect(do_change)
    remove.clicked.connect(do_remove)
    for w in (status,):
        v.addWidget(w)
    v.addLayout(row)
    v.addLayout(link_row)
    v.addLayout(form)
    v.addWidget(hide)
    v.addWidget(hide_note)
    v.addWidget(note)
    refresh()
    return g


class PasswordDialog(QDialog):
    def __init__(self, parent, title: str):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.password: str | None = None
        lay = QVBoxLayout(self)
        self.pw1, self.pw2 = QLineEdit(), QLineEdit()
        for e, ph in ((self.pw1, "Senha"), (self.pw2, "Repita a senha")):
            e.setEchoMode(QLineEdit.EchoMode.Password)
            e.setPlaceholderText(ph)
            e.setAccessibleName(ph)
            lay.addWidget(e)
        self.info = QLabel("")
        self.info.setStyleSheet(f"color: {theme.DANGER};")
        lay.addWidget(self.info)
        hint = QLabel("Guarde a senha num lugar seguro. Se esquecer, dá para desfazer o bloqueio pelos ajustes do "
                      "Windows (passo a passo no LEIA-ME); os documentos não são afetados.")
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color: {theme.MUTED};")
        lay.addWidget(hint)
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
        self.resize(380, 0)

    def _check(self):
        a, b = self.pw1.text(), self.pw2.text()
        self.info.setText(f"Use pelo menos {MIN_LENGTH} caracteres." if a and len(a) < MIN_LENGTH else
                          "As senhas não são iguais." if b and a != b else "")
        self.ok.setEnabled(len(a) >= MIN_LENGTH and a == b)

    def _accept(self):
        self.password = self.pw1.text()
        self.accept()
