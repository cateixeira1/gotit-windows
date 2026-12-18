"""1.0.0: nuvem entre o Windows e o iPhone/iPad (revisão antes do lançamento na Microsoft Store)."""

import json
import os
from pathlib import Path
from types import SimpleNamespace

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
        doc["blocks"] = [{"id": model.new_id(), "type": "image", "kind": "image", "asset": asset,
                          "x": 10, "y": 10, "w": 20, "h": 20}]
    return st.create(doc)


def _text(st, doc_id, text):
    doc = st.load(doc_id)
    doc["story"] = {"html": f"<p>{text}</p>", "text": text}
    st.save(doc)


def test_unreadable_cloud_file_is_not_overwritten(lib, tmp_path, monkeypatch):
    """Arquivo da nuvem que ainda não baixou (OSError) não perde para a edição daqui: espera a próxima rodada,
    e aí a regra normal (mais novo vence, cópia de conflito) vale."""
    import nuvem
    root = tmp_path / "iCloudDrive" / "Got It"
    root.parent.mkdir()
    a, b = lib("a"), lib("b")
    n = _note(a, "Nota", "v1")
    sa, sb = nuvem.Sync(a, root), nuvem.Sync(b, root)
    sa.run()
    sb.run()
    _text(b, n["id"], "editado no iPhone")
    sb.run()
    _text(a, n["id"], "editado no PC")
    real = nuvem.Sync._read_item

    def offline(self, *args):
        raise OSError(395, "provedor de arquivos na nuvem parado")
    monkeypatch.setattr(nuvem.Sync, "_read_item", offline)
    r = sa.run()
    assert r.sent == 0 and r.waiting == 1
    item = json.loads((root / nuvem.NOTES / f"{n['id']}.json").read_text(encoding="utf-8"))
    assert item["data"]["doc"]["story"]["text"] == "editado no iPhone"
    monkeypatch.setattr(nuvem.Sync, "_read_item", real)
    r = sa.run()
    assert r.conflicts == 1
    texts = {a.load(row["id"])["story"]["text"] for row in a.db.execute("SELECT id FROM documents")}
    assert {"editado no iPhone", "editado no PC"} <= texts


def test_sealing_cloud_keeps_media_of_other_device(lib, tmp_path):
    """Ligar o cofre numa nuvem às claras: as mídias que outro aparelho mandou chegam antes de sair da nuvem."""
    import nuvem
    import vault
    root = tmp_path / "iCloudDrive" / "Got It"
    root.parent.mkdir()
    b = lib("b")
    digest = b.import_bytes(PNG, ".png")
    _note(b, "Foto do iPhone", asset=digest)
    assert nuvem.Sync(b, root).run().media_sent == 1
    v, _ = vault.Vault.create(tmp_path / "a", "senha-do-cofre-longa", params=FAST)
    a = lib("a", v)
    r = nuvem.Sync(a, root).run()
    assert r.sealed_now and r.media_waiting == 0
    assert a.asset_bytes(digest) == PNG
    left = [p.name for p in (root / nuvem.MEDIA).rglob("*") if p.is_file()]
    assert left and all(name.endswith(vault.EXT) for name in left)


def test_cloud_placeholders_are_plain_files(monkeypatch, tmp_path):
    """OneDrive e iCloud para Windows: o espaço reservado da nuvem (IO_REPARSE_TAG_CLOUD*) é arquivo comum;
    junções e links simbólicos continuam recusados."""
    import store
    f = tmp_path / "nota.json"
    f.write_text("{}")
    real = os.lstat

    def fake(tag):
        def lstat(path, *a, **k):
            st = real(path, *a, **k)
            return SimpleNamespace(st_mode=st.st_mode, st_file_attributes=0x400, st_reparse_tag=tag)
        return lstat
    for tag, ok in ((0x9000001A, True), (0x9000601A, True), (0x9000F01A, True),
                    (0xA0000003, False), (0xA000000C, False)):      # CLOUD, CLOUD_6, CLOUD_F, junção, link
        monkeypatch.setattr(store.os, "lstat", fake(tag))
        assert store._not_link(f) is ok, hex(tag)


def test_empty_cloud_file_waits(lib, tmp_path):
    """Arquivo vazio na nuvem (o programa da nuvem ainda está gravando ou baixando) não perde para a edição daqui."""
    import nuvem
    root = tmp_path / "OneDrive" / "Got It"
    root.parent.mkdir()
    a = lib("a")
    n = _note(a, "Nota", "v1")
    s = nuvem.Sync(a, root)
    s.run()
    item = root / nuvem.NOTES / f"{n['id']}.json"
    item.write_bytes(b"")
    _text(a, n["id"], "v2")
    r = s.run()
    assert r.sent == 0 and r.waiting == 1 and not r.rejected
    assert item.read_bytes() == b""
