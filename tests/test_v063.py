"""0.6.3: Exportar como PDF com senha (AES-256, revisão 6, como o "Proteger com senha" do Prumo PDF)."""

import pikepdf
import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QGuiApplication, QKeyEvent, QKeySequence
from PySide6.QtWidgets import QFileDialog, QLineEdit

from conftest import pump

GOOD = "Contrato-Ana-2026!"


def _doc_with_text(window, qapp, text):
    window.new_note()
    pump(qapp, 80)
    ed = window.editor
    ed.scene.story.textCursor().insertText(text)
    ed.save_now()
    return ed


def test_rules_need_12_characters():
    import pdfsenha
    assert pdfsenha.check("curta1") == "Use pelo menos 12 caracteres."
    assert "Gerar senha" not in (pdfsenha.check("abcdefghij1") or "")
    assert pdfsenha.check("123456789012345") is not None          # só números
    assert pdfsenha.check("abcdefgh1234!") is not None             # sequência
    assert pdfsenha.check(GOOD) is None
    with pytest.raises(pdfsenha.PdfPasswordError):
        pdfsenha.encrypt(b"%PDF-1.4", "curta")


def test_export_is_aes256_and_opens_only_with_password(window, qapp, tmp_path, monkeypatch):
    import pdfsenha
    import pdfsenha_ui
    ed = _doc_with_text(window, qapp, "Cláusula sigilosa XYZZY-42")
    dest = tmp_path / "saida.pdf"
    monkeypatch.setattr(pdfsenha_ui, "ask", lambda parent, what: GOOD)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(dest)[:-4], "PDF (*.pdf)"))
    ed.export_pdf_protected()
    assert dest.exists(), "a extensão .pdf é posta quando falta"
    raw = dest.read_bytes()
    assert b"XYZZY" not in raw
    assert pdfsenha.is_protected(dest)
    with pytest.raises(pikepdf.PasswordError):
        pikepdf.open(dest)
    with pytest.raises(pikepdf.PasswordError):
        pikepdf.open(dest, password=GOOD.lower())
    with pikepdf.open(dest, password=GOOD) as pdf:
        enc = pdf.encryption
        assert enc.R == 6 and enc.V == 5
        assert enc.bits == 256
        assert enc.stream_method == enc.string_method == pikepdf.models.EncryptionMethod.aesv3
        assert len(pdf.pages) >= 1
    assert [p for p in tmp_path.iterdir() if p.name.startswith(".gotit-")] == [], "nada temporário fica na pasta"


def test_no_plain_copy_touches_disk(window, qapp, tmp_path, monkeypatch):
    """O PDF é feito e cifrado na memória: export_pdf_to só recebe um buffer, nunca um caminho."""
    import pdfsenha_ui
    ed = _doc_with_text(window, qapp, "texto")
    seen = []
    orig = ed.export_pdf_to
    monkeypatch.setattr(ed, "export_pdf_to", lambda d: (seen.append(d), orig(d))[1])
    monkeypatch.setattr(pdfsenha_ui, "ask", lambda parent, what: GOOD)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(tmp_path / "x.pdf"), ""))
    ed.export_pdf_protected()
    assert seen and not any(isinstance(d, str) for d in seen)


def test_cancel_writes_nothing(window, qapp, tmp_path, monkeypatch):
    import pdfsenha_ui
    ed = _doc_with_text(window, qapp, "texto")
    monkeypatch.setattr(pdfsenha_ui, "ask", lambda parent, what: None)
    called = []
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: called.append(1) or ("", ""))
    ed.export_pdf_protected()
    assert not called


def test_dialog_has_no_way_to_copy_the_password(qapp):
    import pdfsenha_ui
    from PySide6.QtWidgets import QPushButton
    dlg = pdfsenha_ui.PdfPasswordDialog(None, "do documento")
    assert not [b for b in dlg.findChildren(QPushButton) if "Gerar" in b.text() or "Copiar" in b.text()]
    dlg.pw1.setText(GOOD)
    dlg.pw2.setText(GOOD)
    assert dlg.ok.isEnabled()
    dlg.show_box.setChecked(True)                  # mesmo com a senha à vista
    assert dlg.pw1.echoMode() == QLineEdit.EchoMode.Normal
    assert dlg.pw1.contextMenuPolicy() == Qt.ContextMenuPolicy.NoContextMenu
    cb = QGuiApplication.clipboard()
    cb.setText("antes")
    for field in (dlg.pw1, dlg.pw2):
        field.selectAll()
        field.copy()
        field.cut()
        for key in (QKeySequence.StandardKey.Copy, QKeySequence.StandardKey.Cut):
            seq = QKeySequence(key)[0]
            for kind in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress):
                qapp.sendEvent(field, QKeyEvent(kind, seq.key(), seq.keyboardModifiers()))
        pump(qapp, 20)
        assert field.text() == GOOD, "recortar não tira a senha do campo"
    assert cb.text() == "antes"
    dlg._accept()
    assert dlg.password == GOOD
    assert dlg.pw1.text() == "" and dlg.pw2.text() == "", "os campos são limpos ao fechar"


def test_dialog_blocks_short_or_different(qapp):
    import pdfsenha_ui
    dlg = pdfsenha_ui.PdfPasswordDialog(None, "do documento")
    dlg.pw1.setText("curta")
    assert not dlg.ok.isEnabled() and "12" in dlg.info.text()
    dlg.pw1.setText(GOOD)
    dlg.pw2.setText(GOOD + "x")
    assert not dlg.ok.isEnabled() and "iguais" in dlg.info.text()
    dlg.reject()
