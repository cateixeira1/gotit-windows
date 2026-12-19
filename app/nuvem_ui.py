"""
Telas da nuvem (0.6.0): o grupo "Nuvem" dos Ajustes, a escolha da nuvem (como "Escolher nuvem" do Prumo PDF), a
adoção do cofre que já está na nuvem e a sincronização automática (nuvem.py) enquanto o Got It! está aberto.
"""

from __future__ import annotations

import subprocess
import time
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QDialog, QFileDialog, QFrame, QGroupBox, QHBoxLayout, QLabel, QMessageBox,
                               QPushButton, QVBoxLayout)

import nuvem
import theme
from i18n import raw, tr, trf, trn
import vault

K_ROOT = "cloudRoot"
INTERVAL_MS = 60_000          # conferência periódica (a outra máquina pode ter mudado algo)
AFTER_SAVE_MS = 8_000         # depois de gravar uma nota, sobe logo


def _muted(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setWordWrap(True)
    lab.setTextFormat(Qt.TextFormat.PlainText)
    lab.setStyleSheet(f"color: {theme.MUTED};")
    return lab


class CloudSync(QObject):
    """Sincroniza ao abrir, a cada minuto e logo depois de gravar. Trancado (cofre ou senha), espera."""
    changed = Signal()

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.sync: nuvem.Sync | None = None
        self.last: nuvem.Result | None = None
        self.error: str | None = None
        self.needs_vault: Path | None = None
        self._running = False
        self.timer = QTimer(self, interval=INTERVAL_MS, timeout=self.run)
        self.soon = QTimer(self, singleShot=True, interval=AFTER_SAVE_MS, timeout=self.run)
        root = str(window.settings.value(K_ROOT, "") or "")
        if root:
            self.sync = nuvem.Sync(window.store, Path(root))
            self.timer.start()
            QTimer.singleShot(3000, self, self.run)

    @property
    def root(self) -> Path | None:
        return self.sync.root if self.sync else None

    def connect_to(self, root: Path) -> None:
        self.window.settings.setValue(K_ROOT, str(root))
        self.sync = nuvem.Sync(self.window.store, Path(root))
        self.last, self.error, self.needs_vault = None, None, None
        self.timer.start()
        self.run()

    def disconnect(self) -> None:
        self.window.settings.setValue(K_ROOT, "")
        self.sync, self.last, self.error, self.needs_vault = None, None, None, None
        self.timer.stop()
        self.soon.stop()
        self.changed.emit()

    def note_saved(self) -> None:
        if self.sync is not None:
            self.soon.start()

    def stop(self) -> None:
        self.timer.stop()
        self.soon.stop()

    def run(self) -> nuvem.Result | None:
        w = self.window
        if self.sync is None or self._running or w.store.closed or w.store.locked or w.lock.is_locked:
            return None
        self._running = True
        try:
            w.editor.save_now()
            self.sync.store = w.store
            res = self.sync.run()
        except nuvem.NeedsVault as exc:
            self.error, self.needs_vault = str(exc), exc.keyfile
            self.changed.emit()
            return None
        except (nuvem.SyncError, OSError, vault.VaultError) as exc:
            self.error = str(exc) if isinstance(exc, (nuvem.SyncError, vault.VaultError)) else \
                f"Não consegui gravar na pasta da nuvem ({exc.strerror or exc})."
            self.needs_vault = None
            self.changed.emit()
            return None
        finally:
            self._running = False
        self.error, self.needs_vault, self.last = None, None, res
        if res.exchange_changed:
            w._exchange = None                             # as conexões chegaram de outro aparelho com o mesmo cofre
        if res.received or res.removed or res.conflicts:
            w.sidebar.refresh()
            doc = w.editor.doc
            if doc is not None and doc["id"] in res.received_ids and not w.editor.dirty:
                fresh = w.store.load(doc["id"])
                if fresh is not None:
                    w.editor.open_document(fresh)          # a versão que chegou de outro computador
            if res.conflicts:
                w.editor.toast("O mesmo documento foi editado em dois computadores: as duas versões ficaram, uma com "
                               "“(conflito …)” no nome.", 6000)
        if res.sealed_now:
            QMessageBox.information(w, "Nuvem", "Os documentos na nuvem agora estão cifrados com o cofre.\n\n"
                                    "A nuvem pode guardar por um tempo versões antigas, sem cifra, dos arquivos de "
                                    "antes (histórico de versões e lixeira da nuvem). Para não sobrar cópia sem cifra, "
                                    "esvazie a lixeira da nuvem e apague o histórico da pasta “Got It” no site dela.")
        self.changed.emit()
        return res

    def status(self) -> tuple[str, str]:
        """(texto, cor) para os Ajustes."""
        if self.sync is None:
            return ("Os documentos ficam só neste computador. Escolha uma nuvem para ter backup automático e os mesmos "
                    "documentos em outro computador com o Got It!.", theme.MUTED)
        import i18n
        cloud = nuvem.cloud_of(self.sync.root)
        where = cloud or tr("pasta escolhida")
        if self.error:
            return (f"{where}: {tr(self.error)}", theme.DANGER)
        # 0.7.0: frases inteiras (com e sem o nome da nuvem), sem montar com pedaços
        if self.window.store.locked:
            return (trf("Sincronizando com o {}. Trancado: volta ao destrancar.", cloud) if cloud else
                    tr("Sincronizando com a pasta escolhida. Trancado: volta ao destrancar."), theme.MUTED)
        if self.last is None:
            return (trf("Sincronizando com o {}…", cloud) if cloud else tr("Sincronizando com a pasta escolhida…"),
                    theme.MUTED)
        when = i18n.fmt_time(self.last.at)
        parts = [trf("Sincronizado com o {} às {}.", cloud, when) if cloud else
                 trf("Sincronizado com a pasta escolhida às {}.", when)]
        if self.window.store.sealed:
            parts.append(tr("Os documentos vão cifrados: na nuvem, só abrem com a senha do cofre."))
        else:
            parts.append(tr("Sem o cofre, os documentos vão sem cifra: quem entrar na sua conta da nuvem consegue lê-los."))
        if self.last.media_waiting:
            parts.append(trn(self.last.media_waiting, "1 mídia ainda chegando pela nuvem.",
                             "{} mídias ainda chegando pela nuvem."))
        if getattr(self.last, "waiting", 0):
            parts.append(trn(self.last.waiting, "1 item ainda baixando da nuvem: entra na próxima rodada.",
                             "{} itens ainda baixando da nuvem: entram na próxima rodada."))
        if self.last.rejected:
            parts.append(trn(len(self.last.rejected),
                             "1 item da nuvem recusado por não conferir (formato, tamanho ou cifra).",
                             "{} itens da nuvem recusados por não conferirem (formato, tamanho ou cifra)."))
        return raw(" ".join(parts)), theme.MUTED


# --- abrir o aplicativo da nuvem -----------------------------------------------------------------------

def open_cloud_signin(name: str) -> None:
    """Abre o aplicativo da nuvem (para entrar na conta) ou a página oficial para instalá-lo."""
    if name == "OneDrive":
        exe = nuvem.onedrive_exe()
        if exe is not None:
            try:
                subprocess.Popen([str(exe)], close_fds=True)
                return
            except OSError:
                pass
    info = nuvem.cloud_app(name)
    if info:
        QDesktopServices.openUrl(QUrl(info["url"]))


class ChooseDialog(QDialog):
    """Escolher a nuvem: as encontradas neste computador, entrar ou instalar as outras, ou outra pasta."""

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.choice: Path | None = None
        self.setWindowTitle("Escolher a nuvem")
        self.setMinimumWidth(560)
        self.lay = QVBoxLayout(self)
        self._fill()

    def _fill(self):
        while self.lay.count():
            item = self.lay.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
            elif item.layout():
                _clear(item.layout())
        clouds = nuvem.cloud_folders()
        found: dict[str, Path] = {}
        for name, folder in clouds:
            found.setdefault(name, folder)
        current = self.window.cloud.root
        current_name = nuvem.cloud_of(current, clouds) if current else None
        self.lay.addWidget(_muted(
            "Os documentos e as notas ficam numa pasta “Got It” dentro da nuvem escolhida: é o backup e também a sincronização. "
            "No outro computador, escolha a mesma nuvem no Got It! e os documentos, as pastas e as mídias aparecem lá."))
        self.lay.addWidget(_muted("1. Clique em “Entrar ou instalar” e entre na sua conta pelo aplicativo da nuvem.  "
                                  "2. Volte aqui e clique em “Procurar de novo”.  3. Clique em “Usar”."))
        for info in nuvem.CLOUD_APPS:
            name = info["name"]
            box = QFrame()
            box.setFrameShape(QFrame.Shape.StyledPanel)
            v = QVBoxLayout(box)
            top = QHBoxLayout()
            title = QLabel(f"<b>{name}</b>")
            top.addWidget(title, 1)
            state = QLabel("Em uso" if name == current_name else
                           "Conectado neste computador" if name in found else "Não encontrado")
            state.setStyleSheet(f"color: {theme.MUTED if name not in found else theme.ACCENT};")
            top.addWidget(state)
            v.addLayout(top)
            v.addWidget(_muted(str(found[name]) if name in found else f"Instale o {info['app']} e entre na sua conta."))
            row = QHBoxLayout()
            signin = QPushButton("Entrar ou instalar…")
            signin.clicked.connect(lambda _c=False, n=name: open_cloud_signin(n))
            row.addWidget(signin)
            if name in found and name != current_name:
                use = QPushButton(f"Usar o {name}")
                use.setProperty("primary", True)
                use.clicked.connect(lambda _c=False, p=found[name]: self._pick(p / nuvem.FOLDER_NAME))
                row.addWidget(use)
            row.addStretch(1)
            v.addLayout(row)
            self.lay.addWidget(box)
        row = QHBoxLayout()
        again = QPushButton("Procurar de novo")
        again.clicked.connect(self._fill)
        other = QPushButton("Outra pasta…")
        other.clicked.connect(self._other)
        close = QPushButton("Fechar")
        close.clicked.connect(self.reject)
        row.addWidget(again)
        row.addWidget(other)
        row.addStretch(1)
        row.addWidget(close)
        self.lay.addLayout(row)

    def _other(self):
        folder = QFileDialog.getExistingDirectory(self, "Pasta sincronizada (a pasta “Got It” fica dentro dela)",
                                                  str(Path.home()))
        if folder:
            p = Path(folder)
            self._pick(p if (p / nuvem.MANIFEST).exists() else p / nuvem.FOLDER_NAME)

    def _pick(self, root: Path):
        self.choice = root
        self.accept()


def _clear(layout):
    while layout.count():
        item = layout.takeAt(0)
        if item.widget():
            item.widget().deleteLater()
        elif item.layout():
            _clear(item.layout())


def choose(window, parent=None) -> bool:
    """Escolher a nuvem e começar a sincronizar (com as perguntas do cofre antes de mandar qualquer nota)."""
    dlg = ChooseDialog(window)
    if dlg.exec() != QDialog.DialogCode.Accepted or dlg.choice is None:
        return False
    return start(window, dlg.choice, parent or window)


def start(window, root: Path, parent) -> bool:
    if window.store.locked:
        return False
    probe = nuvem.Sync(window.store, root)
    try:
        state = probe.state() if root.parent.is_dir() else "novo"
    except nuvem.SyncError as exc:
        QMessageBox.warning(parent, "Nuvem", str(exc))
        return False
    if state == "outro_cofre":
        QMessageBox.warning(parent, "Nuvem", str(nuvem.OtherVault()))
        return False
    if state == "precisa_cofre":
        if not adopt_vault(window, probe.cloud_keyfile(), parent):
            return False
    elif not window.store.sealed:
        box = QMessageBox(parent)
        box.setWindowTitle("Nuvem")
        box.setText("Sem o cofre, os documentos vão para a nuvem sem cifra.")
        box.setInformativeText("Quem entrar na sua conta da nuvem (ou a própria empresa da nuvem) consegue ler os "
                               "documentos, as imagens, os PDFs, os áudios e os vídeos. Com o cofre, tudo vai cifrado e "
                               "só abre com a sua senha, também no outro computador.")
        box.addButton("Cancelar", QMessageBox.ButtonRole.RejectRole)
        seal = box.addButton("Ligar o cofre antes (recomendado)", QMessageBox.ButtonRole.AcceptRole)
        plain = box.addButton("Enviar sem cifra", QMessageBox.ButtonRole.DestructiveRole)
        box.setDefaultButton(seal)
        box.exec()
        if box.clickedButton() is seal:
            if not _enable_vault(window, parent):
                return False
        elif box.clickedButton() is not plain:
            return False
    elif state == "cifrar":
        QMessageBox.information(parent, "Nuvem", "Esta pasta da nuvem tem documentos sem cifra, de um computador sem o "
                                "cofre. Com o cofre ligado aqui, ela passa a ser cifrada; o computador sem cofre deixa "
                                "de sincronizar até ligar o mesmo cofre.")
    window.cloud.connect_to(root)
    return True


def _enable_vault(window, parent) -> bool:
    import vault_ui
    if window.lock.enabled:
        QMessageBox.information(parent, "Nuvem", "Ligue o cofre em Ajustes › Segurança (“Ligar o cofre…”) e depois "
                                "escolha a nuvem de novo.")
        return False
    pw = vault_ui.ask_new_password(parent, "Senha do cofre", "Esta senha abre o Got It! e cifra os documentos, aqui e na "
                                   "nuvem. Guarde-a bem: no outro computador, ela abre os mesmos documentos.")
    if not pw:
        return False
    vault_ui.enable_vault(window, pw)
    return window.store.sealed


def adopt_vault(window, keyfile: Path, parent) -> bool:
    """A nuvem já tem notas cifradas por outro computador: este passa a usar o mesmo cofre (mesma senha)."""
    import vault_ui
    if window.store.sealed:
        QMessageBox.warning(parent, "Nuvem", str(nuvem.OtherVault()))
        return False
    if QMessageBox.question(parent, "Nuvem",
                            "Os documentos desta nuvem estão no cofre de outro computador. Para sincronizar, este computador "
                            "passa a usar o mesmo cofre: os documentos daqui também ficam cifrados e o Got It! passa a "
                            "pedir a senha desse cofre ao abrir.\n\nContinuar?") != QMessageBox.StandardButton.Yes:
        return False
    try:
        if not nuvem.store_mod._plain_file(keyfile):
            raise vault.VaultDamaged()
        v = vault.Vault.load(keyfile)
        cloud_id = (nuvem.Sync(window.store, keyfile.parent).manifest() or {}).get("vault")
        if v.vault_id != cloud_id:             # 0.6.2 (N-4): o arquivo de chaves tem de ser o do cofre da pasta
            raise vault.VaultDamaged()
    except nuvem.SyncError as exc:
        QMessageBox.warning(parent, "Nuvem", str(exc))
        return False
    except vault.VaultError as exc:
        QMessageBox.warning(parent, "Nuvem", str(exc))
        return False
    dlg = vault_ui.UnlockDialog(v, parent, "Cofre da nuvem", "Digite a senha do cofre do outro computador")
    if dlg.exec() != QDialog.DialogCode.Accepted:
        return False
    # 0.6.2 (N-4): grava o arquivo de chaves que foi conferido e destrancado (o que está na memória), não uma
    # segunda leitura da pasta da nuvem, que pode ter mudado enquanto a senha era digitada.
    v.keyfile = vault.Vault.keyfile_in(window.store.data_dir)
    v._save()
    vault_ui.attach_vault(window, v)
    return True


# --- Ajustes -------------------------------------------------------------------------------------------

def settings_group(dialog, window) -> QGroupBox:
    g = QGroupBox("Nuvem")
    v = QVBoxLayout(g)
    status = QLabel()
    status.setWordWrap(True)
    v.addWidget(status)
    row = QHBoxLayout()
    pick = QPushButton("Escolher nuvem…")
    pick.setProperty("primary", True)
    now = QPushButton("Sincronizar agora")
    adopt = QPushButton("Ligar o cofre da nuvem…")
    stop = QPushButton("Parar de sincronizar")
    for b in (pick, now, adopt, stop):
        row.addWidget(b)
    row.addStretch()
    v.addLayout(row)
    v.addWidget(_muted("Funciona com o OneDrive, o Google Drive, o iCloud Drive e o Dropbox instalados neste computador, "
                       "ou com qualquer pasta sincronizada. O Got It! para iPhone e iPad ainda não lê esta pasta."))
    cloud = window.cloud

    def refresh():
        text, color = cloud.status()
        status.setText(text)
        status.setStyleSheet(f"color: {color};")
        on = cloud.sync is not None
        pick.setText("Trocar de nuvem…" if on else "Escolher nuvem…")
        now.setVisible(on)
        stop.setVisible(on)
        adopt.setVisible(on and cloud.needs_vault is not None)

    def do_now():
        cloud.run()
        refresh()

    def do_stop():
        if QMessageBox.question(dialog, "Nuvem", "Parar de sincronizar? Os documentos continuam neste computador e a pasta "
                                "“Got It” continua na nuvem (apague-a por lá, se quiser).") == QMessageBox.StandardButton.Yes:
            cloud.disconnect()

    def do_adopt():
        if cloud.needs_vault is not None and adopt_vault(window, cloud.needs_vault, dialog):
            cloud.run()
        refresh()

    pick.clicked.connect(lambda: (choose(window, dialog), refresh()))
    now.clicked.connect(do_now)
    stop.clicked.connect(do_stop)
    adopt.clicked.connect(do_adopt)
    cloud.changed.connect(refresh)
    g.destroyed.connect(lambda *_: _safe_disconnect(cloud.changed, refresh))
    refresh()
    return g


def _safe_disconnect(signal, slot) -> None:
    try:
        signal.disconnect(slot)
    except (RuntimeError, TypeError):
        pass
