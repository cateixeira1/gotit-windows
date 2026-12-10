"""0.5.1: correções da auditoria de segurança de dez/2026.

- senha do cofre com as regras do Prumo (passwords.problem), gerador e sugestão de trocar uma senha antiga fraca;
- chave de recuperação e senha gerada copiadas fora do histórico da área de transferência (Win+V) e da nuvem;
- trancar esquece as chaves dos envios cifrados (window._exchange);
- cópia de segurança sem cofre só depois do aviso."""

from __future__ import annotations

from pathlib import Path

from conftest import pump
from test_seguranca3 import _seal_window


def test_password_rules_match_prumo():
    import passwords
    for weak in ("123456", "senha1", "abcdefghijkl", "aaaaaaaaaaaa1", "123456789012", "qwertyuiop12"):
        assert passwords.problem(weak), weak
    for ok in ("casa amarela 2026", "hb7kq-3mzra-tw9pe-xc4nd", passwords.generate()):
        assert passwords.problem(ok) is None, ok


def test_new_password_dialog_refuses_weak(qapp):
    import vault_ui
    dlg = vault_ui.NewPasswordDialog(None, "Senha do cofre")
    dlg.pw1.setText("123456")
    dlg.pw2.setText("123456")
    assert not dlg.ok.isEnabled() and dlg.info.text()
    dlg._accept()
    assert dlg.password is None
    dlg.pw1.setText("casa amarela 2026")
    dlg.pw2.setText("casa amarela 2026")
    assert dlg.ok.isEnabled() and not dlg.info.text()
    dlg._generate()
    assert dlg.ok.isEnabled() and dlg.pw1.text() == dlg.pw2.text()
    dlg.close()


def test_secret_copy_stays_out_of_history(qapp):
    import passwords
    from PySide6.QtGui import QGuiApplication
    passwords.copy_secret("ABCD-EFGH")
    mime = QGuiApplication.clipboard().mimeData()
    assert mime.text() == "ABCD-EFGH"
    if hasattr(mime, "formats") and any("CanIncludeInClipboardHistory" in f for f in mime.formats()):
        assert bytes(mime.data('application/x-qt-windows-mime;value="CanIncludeInClipboardHistory"')) == b"\0\0\0\0"
    passwords._clear_clipboard()
    assert QGuiApplication.clipboard().text() != "ABCD-EFGH"


def test_recovery_key_copy_uses_secret_copy(qapp, monkeypatch):
    import passwords
    import vault_ui
    from PySide6.QtWidgets import QPushButton
    copied = []
    monkeypatch.setattr(passwords, "copy_secret", lambda text, *a, **k: copied.append(text))
    dlg = vault_ui.RecoveryKeyDialog(None, "AAAA-BBBB")
    [b for b in dlg.findChildren(QPushButton) if b.text() == "Copiar"][0].click()
    assert copied == ["AAAA-BBBB"]
    dlg.done_box.setChecked(True)
    dlg.accept()


def test_weak_password_suggests_change(window, qapp, monkeypatch):
    import vault_ui
    from PySide6.QtWidgets import QMessageBox
    v = _seal_window(window, qapp)
    shown = []
    monkeypatch.setattr(QMessageBox, "exec", lambda self: shown.append(self.text()) or 0)
    vault_ui._weak.update(reason=None, declined=False)
    vault_ui.note_password("casa amarela 2026")
    vault_ui.suggest_stronger(window, v)
    assert not shown                                  # senha boa: nada a sugerir
    vault_ui.note_password("123456")
    vault_ui.suggest_stronger(window, v)
    assert len(shown) == 1 and "fraca" in shown[0]
    vault_ui.note_password("123456")                  # "Depois": não pergunta de novo nesta abertura
    vault_ui.suggest_stronger(window, v)
    assert len(shown) == 1
    vault_ui._weak.update(reason=None, declined=False)


def test_lock_forgets_exchange_keys(window, qapp):
    import exchange_ui
    _seal_window(window, qapp)
    ex = exchange_ui.exchange_for(window)
    assert ex is not None and ex.identity is not None and window._exchange is ex
    window.lock.lock_now()
    pump(qapp, 50)
    assert window._exchange is None and exchange_ui.exchange_for(window) is None


def test_plain_backup_asks_first(window, qapp, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog, QMessageBox
    from settings_dialog import SettingsDialog
    dest = tmp_path / "copias"
    dest.mkdir()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a, **k: str(dest))
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    asked = []
    monkeypatch.setattr(QMessageBox, "exec", lambda self: asked.append(self.text()) or 0)   # Cancelar
    dlg = SettingsDialog(window)
    dlg._backup()
    assert asked and "sem cifra" in asked[0]
    assert not any(Path(dest).iterdir())
    dlg.close()
