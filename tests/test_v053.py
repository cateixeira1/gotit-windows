"""0.5.3: a pasta de troca do leitor isolado só guarda mídia cifrada (achado GW-2 da auditoria de segurança).

Antes, com o cofre ligado, o vídeo ou áudio ia decifrado para a pasta de troca, a resposta do leitor também ficava
às claras e era copiada para dados\\tmp antes de entrar no cofre. Agora a troca usa uma chave de uso único
(app/trocacifra.py) e a resposta vai direto da troca cifrada para a biblioteca."""

from __future__ import annotations

import io
import os
import random

import pytest

from conftest import pump


def test_troca_round_trip_and_random_access(tmp_path):
    import trocacifra as t
    key = t.new_key()
    data = os.urandom(3 * t.CHUNK + 12345)
    p = tmp_path / "x"
    with t.Writer(p, key) as w:
        w.write(data[:100])
        w.write(data[100:2 * t.CHUNK + 7])
        w.write(data[2 * t.CHUNK + 7:])
        w.seek(5)
        w.write(b"HELLO")                         # o MP4 volta ao começo para completar o cabeçalho
        w.seek(0, io.SEEK_END)
        assert w.tell() == len(data)
    want = bytearray(data)
    want[5:10] = b"HELLO"
    raw = p.read_bytes()
    assert raw[:8] == t.MAGIC and data[200:264] not in raw
    with t.Reader(p, key) as r:
        assert r.size == len(want) and r.read() == bytes(want)
        rnd = random.Random(1)
        for _ in range(100):
            o, n = rnd.randrange(len(want)), rnd.randrange(1, 2 * t.CHUNK)
            r.seek(o)
            assert r.read(n) == bytes(want[o:o + n])
    with pytest.raises(t.TrocaError):
        t.Reader(p, t.new_key()).read(10)
    bad = bytearray(raw)
    bad[t.HEADER + 40] ^= 1
    p.write_bytes(bytes(bad))
    with pytest.raises(t.TrocaError):
        t.Reader(p, key).read(10)


def test_troca_hole_is_zeros(tmp_path):
    import trocacifra as t
    key = t.new_key()
    with t.Writer(tmp_path / "x", key) as w:
        w.seek(t.CHUNK + 10)
        w.write(b"abc")
    with t.Reader(tmp_path / "x", key) as r:
        assert r.read() == b"\0" * (t.CHUNK + 10) + b"abc"


def _spy_exchange(monkeypatch):
    """Guarda, a cada pedido ao leitor, o conteúdo dos arquivos da pasta de troca (antes de serem apagados)."""
    import sandbox
    seen: list[bytes] = []
    real = sandbox.Worker.call

    def call(self, op, *a, **k):
        out = real(self, op, *a, **k)
        if op in ("media_info", "media_clean", "audio_pcm"):
            d = sandbox.exchange_dir(self.ensure_started())
            seen.extend(p.read_bytes() for p in d.glob("*") if p.is_file())
        return out
    monkeypatch.setattr(sandbox.Worker, "call", call)
    return seen


def test_sealed_video_never_plain_in_exchange(window, qapp, tmp_path, monkeypatch):
    from test_seguranca2 import _video, wait_for
    from test_seguranca3 import _seal_window
    from test_v015 import open_new
    seen = _spy_exchange(monkeypatch)
    _seal_window(window, qapp)
    ed = open_new(window, qapp)
    store = window.store
    mov = tmp_path / "audiencia.mov"
    _video(mov)
    ed.insert_video(mov)
    item = [x for x in ed.scene.items_by_id.values() if x.kind == "video"][0]
    v = item.data_state["asset"]
    assert wait_for(qapp, lambda: store.clean_info(v) is not None and item.data_state.get("poster"), 120)
    assert store.clean_info(v)[0] == "ok"
    playable = ed.playable_digest(item)
    assert playable and store.asset_path(playable).suffix == ".gotitc"
    with store.open_asset(playable) as f:
        assert f.read_at(0, 12)[4:8] == b"ftyp"
    assert seen, "o leitor não recebeu nada pela pasta de troca"
    original = mov.read_bytes()
    for blob in seen:
        assert blob[:8] == b"GITROCA1"
        assert b"ftyp" not in blob and original[32:96] not in blob
    tmp = store.data_dir / "tmp"
    assert not [p for p in tmp.rglob("*") if p.is_file()] if tmp.exists() else True
    pump(qapp, 50)


def test_transcription_input_is_encrypted(window, qapp, tmp_path, monkeypatch):
    import reader
    import speech
    from test_seguranca2 import _video
    from test_seguranca3 import _seal_window
    seen = _spy_exchange(monkeypatch)
    _seal_window(window, qapp)
    src = tmp_path / "fala.mov"
    _video(src, frames=25)
    digest = window.store.import_asset(src)
    pcm = speech.decode(reader.Asset(lambda: window.store.open_asset(digest)), ext=".mov")
    assert pcm.dtype.name == "float32" and 14000 < len(pcm) < 18000
    assert seen and all(b[:8] == b"GITROCA1" and b"ftyp" not in b for b in seen)
