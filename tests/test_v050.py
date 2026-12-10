"""0.5.0: envios cifrados entre o Got It! e o Prumo PDF (Envelope Color v1).

O formato e a pasta de troca têm testes próprios (tests/test_envelope.py, o mesmo arquivo do Prumo). Aqui: o Got It!
conectado a um Prumo (simulado pelo mesmo exchange.py), mandando a nota cifrada sem PDF às claras no disco e
recebendo um PDF do Prumo numa nota nova, dentro do cofre."""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest

from conftest import pump
from test_seguranca3 import _seal_window

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def linked(window, qapp, tmp_path, monkeypatch):
    import exchange
    import exchange_ui
    from PySide6.QtGui import QDesktopServices
    from PySide6.QtWidgets import QMessageBox
    folder = tmp_path / "Envios cifrados"
    monkeypatch.setattr(exchange, "default_folder", lambda: folder)
    said = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: said.append(a[2]))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: said.append(a[2]))
    asked = []
    monkeypatch.setattr(exchange_ui, "_ask", lambda parent, title, text, buttons: asked.append(text) or 1)
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(Path(url.toLocalFile())) or True)
    _seal_window(window, qapp)
    prumo = exchange.Exchange("prumo", uuid.uuid4().hex, tmp_path / "prumo" / "troca.prumo", bytes, bytes, folder)
    return {"win": window, "prumo": prumo, "folder": folder, "said": said, "asked": asked, "opened": opened,
            "ui": exchange_ui}


def _pair(t):
    ui, prumo, win = t["ui"], t["prumo"], t["win"]
    assert ui.connect(win) is False                     # sem o cartão do Prumo: explica o caminho
    assert (t["folder"] / "cartao-gotit.json").is_file()
    prumo.publish_card()
    assert ui.connect(win) is True
    card = prumo.published_card("gotit")
    assert any(prumo.code_with(card) in a for a in t["asked"])
    prumo.connect(card)
    store = win.store.data_dir / "troca.gotit"
    assert store.read_bytes()[:4] == b"GIR1" and b"prumo" not in store.read_bytes()
    assert ui.status_text(win)


def _pdf_files(folder: Path) -> list[str]:
    return [str(p) for p in folder.rglob("*") if p.is_file() and b"%PDF-" in p.read_bytes()]


def test_note_goes_to_prumo_encrypted(linked, qapp, tmp_path, monkeypatch):
    from test_v015 import open_new
    import prumo as prumo_mod
    t = linked
    _pair(t)
    monkeypatch.setattr(prumo_mod, "export_folder", lambda: tmp_path / "Documentos" / "Got It — PDFs")
    ed = open_new(t["win"], qapp)
    ed.doc["title"] = "Ata sigilosa"
    ed.dirty = True
    ed.save_now()
    ed.export_to_prumo()
    pump(qapp, 30)
    assert len(t["opened"]) == 1 and t["opened"][0].suffix == ".prumoenv"
    got = t["prumo"].receive(t["opened"][0])
    assert got.data[:5] == b"%PDF-" and got.meta["name"] == "Ata sigilosa.pdf" and got.meta["from_app"] == "gotit"
    assert not (tmp_path / "Documentos").exists()                # nada às claras em Documentos
    assert _pdf_files(t["folder"]) == [] and _pdf_files(t["win"].store.data_dir) == []


def test_pdf_from_prumo_becomes_a_note(linked, qapp):
    from test_v015 import open_new
    t = linked
    _pair(t)
    win = t["win"]
    ed = open_new(win, qapp)
    pdf = ed.export_pdf_bytes()
    sent = t["prumo"].send(pdf, "Contrato assinado.pdf", t["prumo"].partner("gotit"))
    assert sent.suffix == ".gotitenv"
    before = {n.id for n in win.store.notes(kind="note")}
    win.handle_external([str(sent)])
    pump(qapp, 100)
    new = [n for n in win.store.notes(kind="note") if n.id not in before]
    assert len(new) == 1 and not sent.exists()
    doc = win.store.load(new[0].id)
    assert doc["title"] == "Contrato assinado"
    import model
    assert win.editor.doc["id"] == new[0].id and len(model.asset_hashes(doc)) == 1
    assert _pdf_files(win.store.data_dir) == []                  # a mídia ficou cifrada


def test_envelope_waits_while_locked(linked, qapp):
    t = linked
    _pair(t)
    win = t["win"]
    sent = t["prumo"].send(b"%PDF-1.7\n%%EOF", "x.pdf", t["prumo"].partner("gotit"))
    win.lock.lock_now()
    pump(qapp, 30)
    win.handle_external([str(sent)])
    assert sent.exists() and win._pending_external == [str(sent)]


def test_unknown_vault_is_refused(linked, qapp, tmp_path, monkeypatch):
    import exchange
    t = linked
    me = t["ui"].exchange_for(t["win"])
    other = exchange.Exchange("prumo", uuid.uuid4().hex, tmp_path / "outro", bytes, bytes, t["folder"])
    other.connect(me.my_card())
    sent = other.send(b"%PDF-1.7 x", "x.pdf", other.partner("gotit"))
    monkeypatch.setattr(t["ui"], "connect", lambda *a, **k: False)
    assert t["ui"].receive(t["win"], [sent]) == [] and sent.exists()
    assert any("não está conectado" in a for a in t["asked"])


def test_without_the_vault_the_old_export_stays(window, qapp, monkeypatch):
    import exchange_ui
    assert exchange_ui.exchange_for(window) is None and exchange_ui.partner(window) is None


def test_instance_message_is_filtered():
    import instance
    assert instance.clean_message({"open": ["relativo.txt", 3, "C:\\a\0b", str(ROOT)]}) == [str(ROOT)]
    assert instance.clean_message("lixo") == [] and instance.clean_message({"open": "x"}) == []


def test_version_and_file_type():
    import core
    assert core.APP_VERSION >= "0.5.0"
    assert ".gotitenv" in (ROOT / "build" / "GotIt.iss").read_text(encoding="utf-8")


def test_sealed_but_not_linked_asks_before_a_plain_pdf(linked, qapp, tmp_path, monkeypatch):
    from test_v015 import open_new
    from PySide6.QtWidgets import QMessageBox
    import prumo as prumo_mod
    t = linked
    monkeypatch.setattr(prumo_mod, "export_folder", lambda: tmp_path / "Documentos" / "Got It — PDFs")
    monkeypatch.setattr(QMessageBox, "exec", lambda self: 0)       # fechou a pergunta sem escolher
    ed = open_new(t["win"], qapp)
    ed.export_to_prumo()
    assert t["opened"] == [] and not (tmp_path / "Documentos").exists()
