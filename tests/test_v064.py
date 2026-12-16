"""0.6.4: as chaves dos envios cifrados (troca.gotit) vão pela nuvem cifrada, para todos os aparelhos com o mesmo cofre
(Windows e iPhone) usarem a mesma identidade de troca."""

import os
import shutil
import time

import pytest

from test_v062 import FAST, lib  # noqa: F401 - fixture


def _two_devices(lib, tmp_path):  # noqa: F811
    import nuvem
    import vault
    v, _ = vault.Vault.create(tmp_path / "a", "senha-do-cofre-longa", params=FAST)
    a = lib("a", v)
    b = lib("b")
    root = tmp_path / "iCloudDrive" / "Got It"
    root.parent.mkdir()
    nuvem.Sync(a, root).run()
    with pytest.raises(nuvem.NeedsVault) as exc:
        nuvem.Sync(b, root).run()
    bv = vault.Vault.load(exc.value.keyfile)
    assert bv.unlock_password("senha-do-cofre-longa")
    shutil.copyfile(exc.value.keyfile, vault.Vault.keyfile_in(b.data_dir))
    bv.keyfile = vault.Vault.keyfile_in(b.data_dir)
    b.attach_vault(bv)
    return a, b, root


def _exchange(st):
    import exchange_ui
    import exchange
    v = st.vault
    return exchange.Exchange(exchange_ui.APP, v.vault_id, st.data_dir / exchange_ui.STORE_NAME,
                             seal=lambda x: v.seal_blob(x, "troca"), unseal=lambda x: v.open_blob(x, "troca"))


def _card(app="prumo", vid="00112233445566778899aabbccddeeff"):
    import envelope
    return envelope.Identity.new().card(app, vid)


def test_exchange_keys_travel_with_the_sealed_cloud(lib, tmp_path):  # noqa: F811
    import nuvem
    a, b, root = _two_devices(lib, tmp_path)
    ea = _exchange(a)
    prumo = _card()
    ea.connect(prumo)
    r = nuvem.Sync(a, root).run()
    assert not r.exchange_changed
    cloud = root / "troca.gotit"
    assert cloud.is_file() and b"prumo" not in cloud.read_bytes()      # selado pelo cofre
    r = nuvem.Sync(b, root).run()
    assert r.exchange_changed
    eb = _exchange(b)
    assert eb.my_card() == ea.my_card()                                  # a mesma identidade
    assert eb.partner("prumo")["vault_id"] == prumo["vault_id"]
    # Desconectar em B (gravado depois) vale para A também.
    time.sleep(0.02)
    eb.disconnect(eb.partner("prumo"))
    os.utime(b.data_dir / "troca.gotit")
    nuvem.Sync(b, root).run()
    r = nuvem.Sync(a, root).run()
    assert r.exchange_changed
    assert _exchange(a).partner("prumo") is None


def test_two_identities_converge_to_the_cloud_one(lib, tmp_path):  # noqa: F811
    import nuvem
    a, b, root = _two_devices(lib, tmp_path)
    ea, eb = _exchange(a), _exchange(b)
    ea.connect(_card())
    eb.connect(_card(vid="ffeeddccbbaa99887766554433221100"))
    assert ea.my_card() != eb.my_card()
    nuvem.Sync(a, root).run()                    # a nuvem fica com as chaves de A
    r = nuvem.Sync(b, root).run()
    assert r.exchange_changed
    eb = _exchange(b)
    assert eb.my_card() == ea.my_card()
    assert {p["vault_id"] for p in eb.identity.partners} == {"00112233445566778899aabbccddeeff",
                                                             "ffeeddccbbaa99887766554433221100"}
    nuvem.Sync(a, root).run()
    assert len(_exchange(a).identity.partners) == 2


def test_merge_keeps_cloud_keys_and_latest_pairing():
    import envelope
    import nuvem
    cloud, local = envelope.Identity.new(), envelope.Identity.new()
    c = _card()
    cloud.add_partner(c)
    cloud.partners[0]["paired"] = 10
    local.add_partner(c)
    local.partners[0]["paired"] = 20
    m = nuvem.merge_identities(cloud, local)
    assert m.kx_private == cloud.kx_private and len(m.partners) == 1 and m.partners[0]["paired"] == 20


def _video(path, w=1920, h=1080, frames=12):
    import av
    import numpy as np
    with av.open(str(path), "w") as out:
        s = out.add_stream("libx264", rate=12)
        s.width, s.height, s.pix_fmt = w, h, "yuv420p"
        s.options = {"crf": "10"}
        rng = np.random.default_rng(1)
        for i in range(frames):
            img = rng.integers(0, 255, (h, w, 3), dtype=np.uint8)
            for p in s.encode(av.VideoFrame.from_ndarray(img, format="rgb24")):
                out.mux(p)
        for p in s.encode(None):
            out.mux(p)


def test_reduce_video_caps_the_side_and_quality(tmp_path):
    """Reduzir vídeo (como no iPhone): a reconversão do leitor isolado aceita lado maior e CRF, dentro de limites."""
    import av
    import sandbox_worker

    class St:
        def emit(self, _):
            pass
    src = tmp_path / "grande.mp4"
    _video(src)
    for side, want in ((1280, (1280, 720)), (99999, (1920, 1080)), (10, (320, 180))):
        dst = tmp_path / f"r{side}.mp4"
        info, _ = sandbox_worker._media_clean(St(), av, str(src), str(dst), {"kind": "video", "max_side": side, "crf": 28})
        assert info["video"]
        with av.open(str(dst)) as c:
            v = c.streams.video[0]
            assert (v.width, v.height) == want
    big = tmp_path / "r99999.mp4"
    small = tmp_path / "r1280.mp4"
    assert small.stat().st_size < big.stat().st_size


def test_imported_fonts_are_kept_and_loaded_again(qapp, tmp_path):
    import theme
    font = next(core_fonts())
    fams = theme.import_font(font, tmp_path)
    assert fams and fams[0] in theme.text_families()
    kept = list(theme.user_fonts_dir(tmp_path).iterdir())
    assert len(kept) == 1 and kept[0].suffix == ".ttf"
    theme.import_font(font, tmp_path)                       # a mesma fonte não duplica
    assert len(list(theme.user_fonts_dir(tmp_path).iterdir())) == 1
    assert theme.register_user_fonts(tmp_path)
    bad = tmp_path / "nao-e-fonte.ttf"
    bad.write_bytes(b"isto nao e uma fonte")
    with pytest.raises(ValueError):
        theme.import_font(bad, tmp_path)
    with pytest.raises(ValueError):
        theme.import_font(tmp_path / "x.txt", tmp_path)


def core_fonts():
    import core
    return iter(sorted(core.asset_path("fonts").glob("*.ttf")))


def test_search_snippet_is_quick_on_long_documents(tmp_path):
    """0.6.4: o trecho dos resultados sai só para os documentos mostrados e sem reler o documento todo (o
    snippet() do FTS5 levava ~90 ms por resultado num documento de 100 páginas)."""
    import time
    import model
    from store import Store
    st = Store(tmp_path / "d")
    words = "contrato cláusula parte locatário locador prazo multa rescisão aluguel imóvel garantia fiador".split()
    body = " ".join(words[i % len(words)] for i in range(30000)) + " Indenização por danos morais."
    doc = model.new_document("Contrato longo")
    doc["story"] = {"html": f"<p>{body}</p>", "text": body}
    doc = st.create(doc)
    other = model.new_document("Outro")
    other["story"] = {"html": "<p>Nada a ver aqui; só a indenizacao combinada.</p>", "text": "Nada a ver aqui; só a indenizacao combinada."}
    st.create(other)
    t = time.perf_counter()
    hits = st.search("indenizacao")
    took = time.perf_counter() - t
    assert {h.doc_id for h in hits} == {doc["id"], other["id"]}
    long_hit = next(h for h in hits if h.doc_id == doc["id"])
    assert "[[Indenização]]" in long_hit.snippet and long_hit.snippet.startswith("…")
    assert "[[indenizacao]]" in next(h for h in hits if h.doc_id == other["id"]).snippet
    assert took < 0.05, took
    any_hits = st.search_any("qual a indenização combinada?")
    assert any("[[" in h.snippet for h in any_hits)
    st.close()


def test_clean_copy_of_huge_photos_is_capped(qapp):
    """0.6.4: a cópia higienizada de uma foto enorme fica com no máximo 4096 pixels no lado maior."""
    from PySide6.QtGui import QImage
    import cleaner
    w, h = 6000, 3000
    data, ext = cleaner.encode_image(w, h, False, bytes(w * h * 3))
    img = QImage.fromData(data)
    assert ext == ".jpg" and (img.width(), img.height()) == (4096, 2048)
    data, ext = cleaner.encode_image(800, 600, True, bytes(800 * 600 * 4))
    assert ext == ".png" and QImage.fromData(data).width() == 800


def test_new_media_keeps_only_the_safe_copy(window, qapp, tmp_path):
    """0.6.4: imagem, áudio e vídeo novos ficam só com a cópia higienizada; o original some na limpeza."""
    from test_seguranca2 import _png, _video, wait_for
    from test_v015 import open_new
    store = window.store
    ed = open_new(window, qapp)
    shot = tmp_path / "print.png"
    shot.write_bytes(_png(40, 30))
    ed.insert_image(shot)
    img = [x for x in ed.scene.items_by_id.values() if x.kind == "image"][0]
    original_img = store.import_asset(shot)
    assert img.data_state["asset"] != original_img
    assert store.asset_path(img.data_state["asset"]).suffix == ".png"       # print de tela continua PNG

    mov = tmp_path / "audiencia.mov"
    _video(mov, frames=10)
    ed.insert_video(mov)
    vid = [x for x in ed.scene.items_by_id.values() if x.kind == "video"][0]
    original_vid = vid.data_state["asset"]
    assert wait_for(qapp, lambda: vid.data_state["asset"] != original_vid, 120)
    clean = vid.data_state["asset"]
    assert store.clean_info(original_vid) == ("ok", clean) and store.clean_info(clean)[0] == "self"
    assert store.asset_path(ed.playable_digest(vid)) == store.asset_path(clean)
    ed.history.undo()                                          # desfazer a inserção e refazer: volta a cópia
    ed.history.redo()
    vid = [x for x in ed.scene.items_by_id.values() if x.kind == "video"][0]
    assert vid.data_state["asset"] == clean
    ed.save_now()
    removed = store.collect_garbage(min_age_seconds=0)
    assert removed >= 2
    assert store.asset_path(original_img) is None and store.asset_path(original_vid) is None
    assert store.asset_path(clean) is not None and store.asset_path(img.data_state["asset"]) is not None


def test_media_cleaned_after_leaving_the_document_is_swapped_there(window, qapp, tmp_path):
    from test_seguranca2 import _video, wait_for
    from test_v015 import open_new
    store = window.store
    ed = open_new(window, qapp)
    first = ed.doc["id"]
    mov = tmp_path / "v.mov"
    _video(mov, frames=10)
    window.assets.cleaner.paused = True
    try:
        ed.insert_video(mov)
        original = [x for x in ed.scene.items_by_id.values() if x.kind == "video"][0].data_state["asset"]
        ed.save_now()
        open_new(window, qapp)                                  # outro documento aberto
        assert ed.doc["id"] != first
    finally:
        window.assets.cleaner.paused = False
    assert wait_for(qapp, lambda: store.clean_digest(original) is not None, 120)
    qapp.processEvents()
    clean = store.clean_digest(original)
    assert wait_for(qapp, lambda: [b for b in store.load(first)["blocks"] if b.get("asset") == clean], 30)
    assert not [b for b in store.load(first)["blocks"] if b.get("asset") == original]


def test_vault_refuses_argon2_memory_above_one_gib(tmp_path):
    """Auditoria de 16/12/2026: um arquivo de chaves alterado não pede mais de 1 GiB ao Argon2id (o iPhone não
    tem essa memória; o Windows também recusa, para os dois lerem o mesmo arquivo)."""
    import json
    import vault as vault_mod
    v, _ = vault_mod.Vault.create(tmp_path, "senha-de-teste-forte-9", params={"memory_kib": 8 * 1024, "iterations": 1, "lanes": 1})
    data = json.loads(v.keyfile.read_text())
    data["password"]["memory_kib"] = 2 * 1024 * 1024
    v.keyfile.write_text(json.dumps(data))
    with pytest.raises(vault_mod.VaultDamaged):
        vault_mod.Vault.load(v.keyfile).password_params()
