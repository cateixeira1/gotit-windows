"""1.0.0: mídias de documentos apagados saem da nuvem; telemetria do ONNX Runtime desligada."""

import base64
import json
import sys
from types import SimpleNamespace

import pytest

from test_v100 import FAST, PNG, _note, lib  # noqa: F401  (lib é a fixture)


def _media(root):
    import nuvem
    return sorted(p.name.split(".")[0] for p in (root / nuvem.MEDIA).glob("*/*"))


@pytest.mark.parametrize("sealed", [False, True])
def test_media_leave_the_cloud_with_their_document(lib, tmp_path, sealed):  # noqa: F811
    import nuvem
    import vault
    v = vault.Vault.create(tmp_path / "a", "senha-do-cofre-longa", params=FAST)[0] if sealed else None
    a, root = lib("a", v), tmp_path / "OneDrive" / "Got It"
    root.parent.mkdir()
    own, shared = a.import_bytes(PNG, ".png"), a.import_bytes(PNG + b"2", ".png")
    n, m = _note(a, "Some", asset=own), _note(a, "Fica", asset=shared)
    doc = a.load(n["id"])
    doc["blocks"].append({**doc["blocks"][0], "id": "x1", "asset": shared})
    a.save(doc)
    sync = nuvem.Sync(a, root)
    sync.run()
    assert _media(root) == sorted([a._akey(own), a._akey(shared)])
    a.trash(n["id"])
    assert sync.run().media_removed == 0 and len(_media(root)) == 2      # na Lixeira, continua inteiro
    a.delete_forever(n["id"])
    assert sync.run().media_removed == 1
    assert _media(root) == [a._akey(shared)]
    a.trash(m["id"])
    a.delete_forever(m["id"])
    assert sync.run().media_removed == 1 and _media(root) == []
    assert sync._media_gone() == set()


def test_other_computer_does_not_send_them_back_but_restoring_does(lib, tmp_path):  # noqa: F811
    import nuvem
    a, b, root = lib("a"), lib("b"), tmp_path / "Dropbox" / "Got It"
    root.parent.mkdir()
    n = _note(a, "Foto", asset=a.import_bytes(PNG, ".png"))
    sa = nuvem.Sync(a, root)
    sa.run()
    nuvem.Sync(b, root).run()
    a.trash(n["id"])
    a.delete_forever(n["id"])
    sa.run()
    nuvem.Sync(b, root).run()
    nuvem.Sync(b, root).run()                        # cada abertura começa com uma rodada completa
    assert b.info(n["id"]).trashed_at and _media(root) == []
    b.restore(n["id"])
    nuvem.Sync(b, root).run()
    assert len(_media(root)) == 1
    sa.run()
    assert a.info(n["id"]) is not None


def test_nothing_leaves_while_a_note_cannot_be_read(lib, tmp_path, monkeypatch):  # noqa: F811
    import nuvem
    a, root = lib("a"), tmp_path / "Dropbox" / "Got It"
    root.parent.mkdir()
    n, m = _note(a, "Foto", asset=a.import_bytes(PNG, ".png")), _note(a, "Outra")
    sync = nuvem.Sync(a, root)
    sync.run()
    a.trash(n["id"])
    a.delete_forever(n["id"])
    real = nuvem.Sync._read_item

    def offline(self, kind, item_id, *args):
        if item_id == m["id"]:
            raise OSError(395, "provedor de arquivos na nuvem parado")
        return real(self, kind, item_id, *args)
    monkeypatch.setattr(nuvem.Sync, "_read_item", offline)
    assert sync.run().media_removed == 0 and len(_media(root)) == 1
    monkeypatch.setattr(nuvem.Sync, "_read_item", real)
    assert nuvem.Sync(a, root).run().media_removed == 1 and _media(root) == []


def test_media_cited_by_unknown_cloud_note_or_gallery_stays(lib, tmp_path):  # noqa: F811
    """Galeria daqui e nota de outro aparelho que só cita a mídia na cópia nativa do iPhone."""
    import nuvem
    a, b, root = lib("a"), lib("b"), tmp_path / "Dropbox" / "Got It"
    root.parent.mkdir()
    d1, d2 = a.import_bytes(PNG, ".png"), a.import_bytes(PNG + b"2", ".png")
    n1, n2 = _note(a, "Um", asset=d1), _note(a, "Dois", asset=d2)
    a.add_band_image(d1, "Logo")
    doc = _note(b, "Do iPhone")
    native = json.dumps({"assets": [{"hash": d2}]}).encode()
    full = b.load(doc["id"])
    full["ios"] = {"v": 1, "check": "0" * 64, "doc": base64.b64encode(native).decode()}
    b.save(full)
    assert d2 in nuvem._media_refs(b.load(doc["id"]))
    sync = nuvem.Sync(a, root)
    sync.run()
    nuvem.Sync(b, root).run()
    for n in (n1, n2):
        a.trash(n["id"])
        a.delete_forever(n["id"])
    assert sync.run().media_removed == 0
    assert _media(root) == sorted([d1, d2])


def test_onnxruntime_telemetry_is_off_before_the_model_loads(monkeypatch):
    import models
    import speech
    calls = []
    monkeypatch.setitem(sys.modules, "onnxruntime",
                        SimpleNamespace(disable_telemetry_events=lambda: calls.append("off")))
    monkeypatch.setitem(sys.modules, "faster_whisper",
                        SimpleNamespace(WhisperModel=lambda *a, **k: calls.append("modelo") or object()))
    monkeypatch.setattr(models, "checked_path", lambda *a: "x")
    monkeypatch.setattr(speech, "_model", None)
    speech.load(SimpleNamespace(store=SimpleNamespace(data_dir=".")))
    speech.shutdown()
    assert calls == ["off", "modelo"]


def test_onnxruntime_still_has_the_switch():
    pytest.importorskip("onnxruntime").disable_telemetry_events()
