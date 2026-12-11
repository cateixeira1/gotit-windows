"""0.6.0: nuvem (OneDrive, Google Drive, iCloud Drive, Dropbox) para backup e sincronização entre computadores."""

import json
import shutil
from pathlib import Path

import pytest

FAST = {"memory_kib": 8 * 1024, "iterations": 1, "lanes": 1}     # Argon2 leve, só nos testes
PNG = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082")


@pytest.fixture
def lib(qapp, tmp_path):
    import store
    made = []

    def make(name, v=None):
        s = store.Store(tmp_path / name, v)
        made.append(s)
        return s
    yield make
    for s in made:
        if not s.closed:
            s.close()


def _note(st, title, text="", folder=None, asset=None):
    import model
    doc = model.new_document(title)
    doc["story"] = {"html": f"<p>{text}</p>", "text": text}
    if asset:
        doc["blocks"] = [{"id": model.new_id(), "type": "image", "asset": asset, "x": 10, "y": 10, "w": 20, "h": 20}]
    return st.create(doc, folder)


def _edit(st, doc_id, title):
    doc = st.load(doc_id)
    doc["title"] = title
    st.save(doc)


def _cloud_bytes(root: Path) -> bytes:
    return b"".join(p.read_bytes() for p in root.rglob("*") if p.is_file())


def test_two_computers_share_notes_folders_and_media(lib, tmp_path):
    import nuvem
    a, b = lib("a"), lib("b")
    root = tmp_path / "OneDrive" / "Got It"
    root.parent.mkdir()
    folder = a.create_folder("Trabalho")
    digest = a.import_bytes(PNG, ".png")
    n = _note(a, "Reunião", "pauta", folder.id, digest)
    r = nuvem.Sync(a, root).run()
    assert r.sent == 2 and r.media_sent == 1
    assert json.loads((root / nuvem.MANIFEST).read_text())["vault"] is None
    sb = nuvem.Sync(b, root)
    r = sb.run()
    assert r.received == 2 and r.media_received == 1 and not r.rejected
    assert b.info(n["id"]).title == "Reunião" and b.info(n["id"]).folder_id == folder.id
    assert b.folder(folder.id).name == "Trabalho"
    assert b.asset_bytes(digest) == PNG
    assert [h.doc_id for h in b.search("pauta")] == [n["id"]]
    # nada mudou: rodada vazia
    r = sb.run()
    assert (r.sent, r.received) == (0, 0)
    # B edita e move; A recebe
    _edit(b, n["id"], "Reunião de segunda")
    b.rename_folder(folder.id, "Trabalho 2026")
    sb.run()
    r = nuvem.Sync(a, root).run()
    assert r.received == 2
    assert a.info(n["id"]).title == "Reunião de segunda"
    assert a.folder(folder.id).name == "Trabalho 2026"


def test_edit_on_both_sides_keeps_both_versions(lib, tmp_path):
    import nuvem
    a, b = lib("a"), lib("b")
    root = tmp_path / "Dropbox" / "Got It"
    root.parent.mkdir()
    sa, sb = nuvem.Sync(a, root), nuvem.Sync(b, root)
    n = _note(a, "Lista")
    sa.run()
    sb.run()
    _edit(a, n["id"], "Lista do A")
    _edit(b, n["id"], "Lista do B")          # mais nova
    sa.run()
    r = sb.run()
    assert r.conflicts == 1
    titles = sorted(i.title for i in b.notes())
    assert titles[0] == "Lista do A (conflito" + titles[0][len("Lista do A (conflito"):]
    assert "Lista do B" in titles
    sa.run()
    assert sorted(i.title for i in a.notes()) == titles


def test_deleted_elsewhere_goes_to_trash(lib, tmp_path):
    import nuvem
    a, b = lib("a"), lib("b")
    root = tmp_path / "nuvem" / "Got It"
    root.parent.mkdir()
    sa, sb = nuvem.Sync(a, root), nuvem.Sync(b, root)
    n = _note(a, "Rascunho")
    f = a.create_folder("Velha")
    sa.run()
    sb.run()
    a.trash(n["id"])
    a.delete_forever(n["id"])
    a.delete_folder(f.id)
    sa.run()
    r = sb.run()
    assert r.removed == 2
    assert b.info(n["id"]).trashed_at is not None          # na Lixeira de B, não apagada de vez
    assert b.folder(f.id) is None
    assert (sa.run().sent, sb.run().sent) == (0, 0)        # sem vai e volta


def test_vault_keeps_cloud_encrypted_and_other_computer_adopts_it(lib, tmp_path):
    import nuvem
    import vault
    v, _ = vault.Vault.create(tmp_path / "a", "senha-do-cofre-longa", params=FAST)
    a = lib("a", v)
    b = lib("b")
    root = tmp_path / "iCloudDrive" / "Got It"
    root.parent.mkdir()
    digest = a.import_bytes(PNG, ".png")
    n = _note(a, "Segredo industrial", "fórmula secreta", asset=digest)
    nuvem.Sync(a, root).run()
    blob = _cloud_bytes(root)
    assert b"Segredo" not in blob and "fórmula".encode() not in blob and PNG not in blob
    assert json.loads((root / nuvem.MANIFEST).read_text())["vault"] == v.vault_id
    assert (root / vault.KEYFILE_NAME).exists()
    with pytest.raises(nuvem.NeedsVault) as exc:
        nuvem.Sync(b, root).run()
    # B adota o cofre da nuvem (o que nuvem_ui.adopt_vault faz depois de pedir a senha)
    cloud_v = vault.Vault.load(exc.value.keyfile)
    assert cloud_v.unlock_password("senha-do-cofre-longa")
    shutil.copyfile(exc.value.keyfile, vault.Vault.keyfile_in(b.data_dir))
    cloud_v.keyfile = vault.Vault.keyfile_in(b.data_dir)
    b.attach_vault(cloud_v)
    r = nuvem.Sync(b, root).run()
    assert r.received == 1 and r.media_received == 1 and not r.rejected
    assert b.info(n["id"]).title == "Segredo industrial"
    assert b.asset_bytes(digest) == PNG
    # outro cofre: recusado
    w, _ = vault.Vault.create(tmp_path / "c", "outra-senha-bem-longa", params=FAST)
    c = lib("c", w)
    with pytest.raises(nuvem.OtherVault):
        nuvem.Sync(c, root).run()


def test_plain_cloud_is_sealed_when_vault_is_turned_on(lib, tmp_path):
    import nuvem
    import vault
    a = lib("a")
    root = tmp_path / "OneDrive" / "Got It"
    root.parent.mkdir()
    digest = a.import_bytes(PNG, ".png")
    n = _note(a, "Diário", "querido diário", asset=digest)
    nuvem.Sync(a, root).run()
    assert b"Di\xc3\xa1rio" in _cloud_bytes(root)
    v, _ = vault.Vault.create(a.data_dir, "senha-do-cofre-longa", params=FAST)
    a.attach_vault(v)
    s = nuvem.Sync(a, root)
    assert s.state() == "cifrar"
    r = s.run()
    assert r.sealed_now
    blob = _cloud_bytes(root)
    assert b"Di\xc3\xa1rio" not in blob and b"querido" not in blob and PNG not in blob
    assert s.state() == "ok" and a.info(n["id"]).title == "Diário"


def test_cloud_tampering_is_refused(lib, tmp_path):
    import nuvem
    import vault
    v, _ = vault.Vault.create(tmp_path / "a", "senha-do-cofre-longa", params=FAST)
    a = lib("a", v)
    root = tmp_path / "OneDrive" / "Got It"
    root.parent.mkdir()
    n = _note(a, "Contrato")
    sa = nuvem.Sync(a, root)
    sa.run()
    path = root / nuvem.NOTES / f"{n['id']}.json"
    # nota às claras posta por outra pessoa numa nuvem cifrada
    bad = {"format": nuvem.ITEM_FORMAT, "version": 1, "kind": "note", "id": n["id"], "stamp": "2099-01-01T00:00:00.000Z",
           "data": {"kind": "note", "title": "Trocada", "created": "x", "updated": "2099", "doc": {}}}
    path.write_text(json.dumps(bad))
    r = sa.run()
    assert r.rejected and a.info(n["id"]).title == "Contrato"
    # carimbo trocado num item cifrado (os dados autenticados não conferem)
    sa2 = nuvem.Sync(a, root)
    _edit(a, n["id"], "Contrato v2")
    sa2.run()
    item = json.loads(path.read_text())
    item["stamp"] = "2099-01-01T00:00:00.000Z"
    path.write_text(json.dumps(item))
    r = sa2.run()
    assert r.rejected and a.info(n["id"]).title == "Contrato v2"


def test_plain_cloud_media_must_match_its_hash(lib, tmp_path):
    import nuvem
    a, b = lib("a"), lib("b")
    root = tmp_path / "OneDrive" / "Got It"
    root.parent.mkdir()
    digest = a.import_bytes(PNG, ".png")
    _note(a, "Foto", asset=digest)
    nuvem.Sync(a, root).run()
    media = root / nuvem.MEDIA / digest[:2] / (digest + ".png")
    media.write_bytes(b"outra coisa")
    r = nuvem.Sync(b, root).run()
    assert b.asset_path(digest) is None and r.media_waiting == 1
    assert any("mídia" in x for x in r.rejected)


def test_window_settings_show_cloud_group(window):
    import settings_dialog
    dlg = settings_dialog.SettingsDialog(window)
    titles = [g.title() for g in dlg.findChildren(__import__("PySide6.QtWidgets", fromlist=["QGroupBox"]).QGroupBox)]
    assert "Nuvem" in titles
    dlg.close()


def test_window_syncs_and_reloads_open_note(window, tmp_path):
    import nuvem
    import store
    root = tmp_path / "OneDrive" / "Got It"
    root.parent.mkdir()
    window.new_note()
    doc_id = window.editor.doc["id"]
    window.cloud.connect_to(root)
    assert (root / nuvem.NOTES / f"{doc_id}.json").exists()
    assert window.cloud.error is None and window.cloud.last.sent >= 1
    # outro computador edita a nota que está aberta aqui
    other = store.Store(tmp_path / "outro")
    nuvem.Sync(other, root).run()
    doc = other.load(doc_id)
    doc["title"] = "Editada no notebook"
    other.save(doc)
    nuvem.Sync(other, root).run()
    other.close()
    window.cloud.run()
    assert window.editor.doc["title"] == "Editada no notebook"
    text, _ = window.cloud.status()
    assert "Sincronizado" in text and "sem cifra" in text
    window.cloud.disconnect()
    assert window.settings.value("cloudRoot", "") == ""


def test_switching_cloud_sends_everything_again(lib, tmp_path):
    import nuvem
    a = lib("a")
    one, two = tmp_path / "OneDrive" / "Got It", tmp_path / "Dropbox" / "Got It"
    one.parent.mkdir()
    two.parent.mkdir()
    n = _note(a, "Notas da aula")
    nuvem.Sync(a, one).run()
    r = nuvem.Sync(a, two).run()
    assert r.sent == 1 and (two / nuvem.NOTES / f"{n['id']}.json").exists()
