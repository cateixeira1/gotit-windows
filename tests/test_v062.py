"""0.6.2: auditoria de segurança de 11/12/2026 (nuvem cifrada, mídias da nuvem/cópia, cofre adotado, Word)."""

import json
from pathlib import Path

import pytest

FAST = {"memory_kib": 8 * 1024, "iterations": 1, "lanes": 1}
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


def _note(st, title, text="", asset=None):
    import model
    doc = model.new_document(title)
    doc["story"] = {"html": f"<p>{text}</p>", "text": text}
    if asset:
        doc["blocks"] = [{"id": model.new_id(), "type": "image", "asset": asset, "x": 10, "y": 10, "w": 20, "h": 20}]
    return st.create(doc)


def _sealed_cloud(lib, tmp_path):
    import nuvem
    import vault
    v, _ = vault.Vault.create(tmp_path / "a", "senha-do-cofre-longa", params=FAST)
    a = lib("a", v)
    root = tmp_path / "OneDrive" / "Got It"
    root.parent.mkdir()
    n = _note(a, "Contrato", "cláusula sigilosa")
    nuvem.Sync(a, root).run()
    return a, root, n


def test_forged_tombstone_in_sealed_cloud_is_refused(lib, tmp_path):
    """N-1: o aviso de "apagada" também é selado; um aviso às claras numa nuvem cifrada não manda nada para a Lixeira."""
    import nuvem
    a, root, n = _sealed_cloud(lib, tmp_path)
    item = root / nuvem.NOTES / f"{n['id']}.json"
    assert "gone" not in json.loads(item.read_text())
    item.write_text(json.dumps({"format": nuvem.ITEM_FORMAT, "version": 1, "kind": "note", "id": n["id"],
                                "stamp": "9999-12-31T23:59:59Z", "gone": True}))
    r = nuvem.Sync(a, root).run()
    assert r.removed == 0 and r.rejected
    assert a.info(n["id"]).trashed_at is None


def test_real_deletion_still_reaches_other_computer(lib, tmp_path):
    import nuvem
    import shutil
    import vault
    a, root, n = _sealed_cloud(lib, tmp_path)
    b = lib("b")
    with pytest.raises(nuvem.NeedsVault) as exc:
        nuvem.Sync(b, root).run()
    bv = vault.Vault.load(exc.value.keyfile)
    assert bv.unlock_password("senha-do-cofre-longa")
    shutil.copyfile(exc.value.keyfile, vault.Vault.keyfile_in(b.data_dir))
    bv.keyfile = vault.Vault.keyfile_in(b.data_dir)
    b.attach_vault(bv)
    nuvem.Sync(b, root).run()
    a.trash(n["id"])
    a.delete_forever(n["id"])
    nuvem.Sync(a, root).run()
    item = json.loads((root / nuvem.NOTES / f"{n['id']}.json").read_text())
    assert "sealed" in item and "data" not in item
    r = nuvem.Sync(b, root).run()
    assert not r.rejected
    assert b.info(n["id"]).trashed_at


@pytest.mark.parametrize("manifest", [{"vault": None}, {"converting": True}])
def test_sealed_cloud_cannot_be_downgraded_to_plain(lib, tmp_path, manifest):
    """N-2: depois de cifrada, a nuvem não volta a aceitar itens às claras só porque o gotit-nuvem.json mudou."""
    import model
    import nuvem
    a, root, n = _sealed_cloud(lib, tmp_path)
    m = json.loads((root / nuvem.MANIFEST).read_text())
    m.update(manifest)
    (root / nuvem.MANIFEST).write_text(json.dumps(m))
    doc = model.new_document("Injetada")
    doc["story"] = {"html": "<p>texto de outra pessoa</p>", "text": "texto de outra pessoa"}
    stamp = model.now_iso()
    fake = {"kind": "note", "title": "Injetada", "created": stamp, "updated": stamp, "revision": 1,
            "folder_id": None, "trashed_at": None, "doc": doc}
    (root / nuvem.NOTES / f"{doc['id']}.json").write_text(json.dumps(
        {"format": nuvem.ITEM_FORMAT, "version": 1, "kind": "note", "id": doc["id"], "stamp": "9999-12-31T23:59:59Z",
         "data": fake}))
    with pytest.raises(nuvem.SyncError):
        nuvem.Sync(a, root).run()
    assert a.info(doc["id"]) is None


def test_downgrade_marker_is_per_cloud_folder(lib, tmp_path):
    """Outra pasta (sem cifra) continua podendo ser cifrada por este computador."""
    import nuvem
    a, root, n = _sealed_cloud(lib, tmp_path)
    other = tmp_path / "Dropbox" / "Got It"
    other.parent.mkdir()
    other.mkdir()
    (other / nuvem.MANIFEST).write_text(json.dumps({"format": nuvem.FORMAT, "version": 1, "vault": None}))
    s = nuvem.Sync(a, other)
    assert s.state() == "ok" or s.state() == "cifrar"
    r = s.run()
    assert r.sealed_now


def test_sealed_media_is_never_written_in_clear_on_restore(lib, tmp_path, monkeypatch):
    """N-3: a mídia cifrada da nuvem entra sem passar às claras por dados\\tmp."""
    import nuvem
    import shutil
    import store as store_mod
    import vault
    v, _ = vault.Vault.create(tmp_path / "a", "senha-do-cofre-longa", params=FAST)
    a = lib("a", v)
    root = tmp_path / "OneDrive" / "Got It"
    root.parent.mkdir()
    digest = a.import_bytes(PNG, ".png")
    n = _note(a, "Foto", "x", asset=digest)
    nuvem.Sync(a, root).run()
    b = lib("b")
    with pytest.raises(nuvem.NeedsVault) as exc:
        nuvem.Sync(b, root).run()
    bv = vault.Vault.load(exc.value.keyfile)
    assert bv.unlock_password("senha-do-cofre-longa")
    shutil.copyfile(exc.value.keyfile, vault.Vault.keyfile_in(b.data_dir))
    bv.keyfile = vault.Vault.keyfile_in(b.data_dir)
    b.attach_vault(bv)
    written = []
    real = store_mod.shutil.copyfile
    monkeypatch.setattr(store_mod.shutil, "copyfile", lambda s, d, *k, **kw: (written.append(Path(d)), real(s, d, *k, **kw))[1])
    real_open = vault.SealedFile.copy_to
    monkeypatch.setattr(vault.SealedFile, "copy_to", lambda self, d: (written.append(Path(d)), real_open(self, d))[1])
    r = nuvem.Sync(b, root).run()
    assert r.media_received == 1 and not r.rejected
    assert b.asset_bytes(digest) == PNG
    assert not [p for p in written if "tmp" in p.parts]


def test_tampered_sealed_media_is_refused(lib, tmp_path):
    import nuvem
    import store as store_mod
    import vault
    v, _ = vault.Vault.create(tmp_path / "a", "senha-do-cofre-longa", params=FAST)
    a = lib("a", v)
    root = tmp_path / "OneDrive" / "Got It"
    root.parent.mkdir()
    digest = a.import_bytes(PNG, ".png")
    other = a.import_bytes(PNG + b"x", ".png")
    _note(a, "Foto", "x", asset=digest)
    nuvem.Sync(a, root).run()
    # troca o arquivo cifrado da mídia pelo de outra mídia do mesmo cofre
    target = root / nuvem.MEDIA / v.asset_name(digest)[:2] / (v.asset_name(digest) + vault.EXT)
    target.write_bytes(a.asset_path(other).read_bytes())
    b = lib("b", v)
    r = nuvem.Sync(b, root).run()
    assert b.asset_path(digest) is None and any("mídia" in x for x in r.rejected)


def test_docx_path_does_not_go_to_cloud(lib, tmp_path):
    """N-5: o caminho do arquivo do Word neste computador (com o nome de usuário) não vai para a nuvem."""
    import nuvem
    a = lib("a")
    root = tmp_path / "OneDrive" / "Got It"
    root.parent.mkdir()
    n = _note(a, "Peça", "texto")
    doc = a.load(n["id"])
    doc["source"] = {"kind": "docx", "path": "C:\\\\Users\\\\fulano\\\\Documentos\\\\peca.docx", "mtime": 1, "size": 2}
    a.save(doc)
    nuvem.Sync(a, root).run()
    blob = b"".join(p.read_bytes() for p in root.rglob("*.json"))
    assert b"fulano" not in blob
    assert a.load(n["id"]).get("source")
    r = nuvem.Sync(a, root).run()
    assert (r.sent, r.received, r.conflicts) == (0, 0, 0)


def test_tombstones_from_plain_cloud_are_sealed_on_conversion(lib, tmp_path):
    import nuvem
    import vault
    a = lib("a")
    root = tmp_path / "OneDrive" / "Got It"
    root.parent.mkdir()
    n = _note(a, "Rascunho", "x")
    nuvem.Sync(a, root).run()
    a.trash(n["id"])
    a.delete_forever(n["id"])
    nuvem.Sync(a, root).run()
    assert "sealed" not in json.loads((root / nuvem.NOTES / f"{n['id']}.json").read_text())
    v, _ = vault.Vault.create(a.data_dir, "senha-do-cofre-longa", params=FAST)
    a.attach_vault(v)
    assert nuvem.Sync(a, root).run().sealed_now
    item = json.loads((root / nuvem.NOTES / f"{n['id']}.json").read_text())
    assert item["gone"] is True and "sealed" in item
    b = lib("b", v)
    assert not nuvem.Sync(b, root).run().rejected
