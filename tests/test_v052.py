"""0.5.2: a 0.4.1 (Word) junto com a 0.5.1, e os achados GW-5 e GW-6 da auditoria de dez/2026.

- GW-5: o .docx aberto com o Got It! já aberto passa pelo canal de instance.py (que confere o processo do outro
  lado); o canal próprio da 0.4.1 (main._send_to_running/_listen) saiu.
- GW-6: "Salvar no arquivo do Word" só grava em .docx comum, e a ligação com o arquivo não volta de uma cópia de
  segurança."""

from __future__ import annotations

import json
from pathlib import Path

import model
from conftest import pump
from store import Store
from test_v017 import _open, make_docx


def test_only_one_single_window_channel():
    import main
    assert not hasattr(main, "_send_to_running") and not hasattr(main, "_listen")
    src = Path(main.__file__).read_text(encoding="utf-8")
    assert "QLocalServer" not in src and "QLocalSocket" not in src
    assert "instance.hand_over" in src and "instance.start_server" in src


def test_docx_from_another_gotit_opens_through_handle_external(window, qapp, tmp_path, monkeypatch):
    path = make_docx(tmp_path)
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    window.handle_external([str(path)])
    pump(qapp, 150)
    src = window.editor.doc.get("source") or {}
    assert src.get("kind") == "docx" and Path(src["path"]) == path.resolve()


def test_docx_waits_for_the_password(window, qapp, tmp_path, monkeypatch):
    path = make_docx(tmp_path)
    monkeypatch.setattr(type(window.lock), "is_locked", property(lambda self: True))
    window.handle_external([str(path)])
    assert window._pending_docx == [str(path.resolve())]


def test_docx_target_rules(tmp_path):
    from editor import docx_target_ok
    ok = tmp_path / "a.docx"
    ok.write_bytes(b"x")
    assert docx_target_ok(str(ok))
    assert docx_target_ok(str(tmp_path / "nova.DOCX"))           # ainda não existe: pode
    assert not docx_target_ok(str(tmp_path / "a.exe"))
    assert not docx_target_ok(str(tmp_path / "a.docx.lnk"))
    assert not docx_target_ok("relativo.docx")
    assert not docx_target_ok("\\\\.\\PhysicalDrive0.docx")
    assert not docx_target_ok(str(tmp_path) + "/a\0.docx")
    assert not docx_target_ok(None) and not docx_target_ok(12)
    folder = tmp_path / "pasta.docx"
    folder.mkdir()
    assert not docx_target_ok(str(folder))
    link = tmp_path / "ligacao.docx"
    try:
        link.symlink_to(tmp_path / "alvo.txt")
    except OSError:
        return                                                     # Windows sem permissão para ligações
    assert not docx_target_ok(str(link))


def test_save_back_refuses_a_note_pointing_elsewhere(window, qapp, tmp_path, monkeypatch):
    path = make_docx(tmp_path)
    ed, _ = _open(window, qapp, path, monkeypatch)
    victim = tmp_path / "importante.txt"
    victim.write_text("não mexer", encoding="utf-8")
    ed.doc["source"]["path"] = str(victim)
    ed.doc["source"]["savedOnce"] = True
    assert ed.docx_source() is None
    ed.save_docx(confirm=False)
    assert victim.read_text(encoding="utf-8") == "não mexer"


def test_restored_notes_lose_the_word_link(tmp_path):
    src = Store(tmp_path / "a")
    doc = model.new_document("Do Word")
    doc["story"] = {"html": "", "text": "oi"}
    doc["source"] = {"kind": "docx", "path": str(tmp_path / "x.docx"), "savedOnce": True}
    src.create(doc)
    dest = src.backup_to(tmp_path / "bk")
    src.close()
    other = Store(tmp_path / "b")
    assert other.restore_from(dest) == 1
    assert "source" not in other.load(doc["id"])
    other.close()
    assert json.dumps(doc["source"])                                 # o original continua como estava
