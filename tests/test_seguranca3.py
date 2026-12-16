"""Etapa 3 do plano de segurança (0.4.0): o cofre (G01, G03). Notas, títulos, pastas, mídias, miniaturas e
índices cifrados no disco; a chave só existe na memória com o app destrancado."""

from __future__ import annotations

import io
import sqlite3
from pathlib import Path

import pytest

from conftest import pump

FAST = {"memory_kib": 8 * 1024, "iterations": 1, "lanes": 1}     # Argon2 leve, só nos testes
SECRET = "segredo-profissional-xyz"
TITLE = "Cliente Fulano de Tal"
FOLDER = "Processos sigilosos"
MEDIA = b"bytes-da-midia-sigilosa " * 4000      # ~96 KB: mais de um bloco não, mas vários KB


def _vault(folder: Path, pw="senha certa"):
    import vault
    return vault.Vault.create(folder, pw, params=FAST)


def _fill(store):
    import model
    f = store.create_folder(FOLDER)
    doc = store.create(model.new_document(TITLE), f.id)
    digest = store.import_bytes(MEDIA, ".mp3")
    doc["story"] = {"html": "", "text": f"texto da nota {SECRET}"}
    doc.setdefault("blocks", []).append({"id": "midia", "type": "file", "asset": digest})
    store.save(doc)
    return doc, f, digest


def _raw(folder: Path) -> bytes:
    return b"".join(p.read_bytes() for p in folder.rglob("*") if p.is_file())


def _assert_no_plaintext(folder: Path):
    for p in folder.rglob("*"):
        if not p.is_file():
            continue
        raw = p.read_bytes()
        for needle in (SECRET.encode(), TITLE.encode(), FOLDER.encode(), MEDIA[:40]):
            assert needle not in raw, (p.name, needle)
            assert needle.decode().encode("utf-16-le") not in raw, (p.name, needle)


# ---------------------------------------------------------------------------- chaves
def test_password_recovery_and_change(tmp_path):
    import vault
    v, code = _vault(tmp_path)
    assert v.unlocked and vault.Vault.exists(tmp_path)
    blob = v.seal_value("oi", "t/f/1")
    a = vault.Vault.load(vault.Vault.keyfile_in(tmp_path))
    assert not a.unlock_password("errada") and not a.unlocked
    assert a.unlock_password("senha certa") and a.open_value(blob, "t/f/1") == "oi"
    b = vault.Vault.load(vault.Vault.keyfile_in(tmp_path))
    assert b.unlock_recovery(code.lower().replace("-", " "))      # digitada de qualquer jeito
    with pytest.raises(vault.VaultError):                          # erro de digitação: dígito de controle
        vault.Vault.load(vault.Vault.keyfile_in(tmp_path)).unlock_recovery("A" * 36)
    wrong = vault.recovery_code(bytes(20))                         # bem formada, mas de outro cofre
    assert not vault.Vault.load(vault.Vault.keyfile_in(tmp_path)).unlock_recovery(wrong)
    # mudar a senha não recifra as notas: a mesma chave, outro invólucro
    v.change_password("nova senha")
    c = vault.Vault.load(vault.Vault.keyfile_in(tmp_path))
    assert not c.unlock_password("senha certa") and c.unlock_password("nova senha")
    assert c.open_value(blob, "t/f/1") == "oi"
    # chave de recuperação nova: a antiga deixa de valer
    code2 = v.new_recovery()
    assert not vault.Vault.load(vault.Vault.keyfile_in(tmp_path)).unlock_recovery(code)
    assert vault.Vault.load(vault.Vault.keyfile_in(tmp_path)).unlock_recovery(code2)
    v.lock()
    with pytest.raises(vault.VaultLocked):
        v.seal_value("x", "a")


def test_values_are_bound_to_their_place(tmp_path):
    import vault
    v, _ = _vault(tmp_path)
    blob = v.seal_value("título", "documents/title/A")
    with pytest.raises(vault.VaultDamaged):                 # trocar o título de nota (linha) não passa
        v.open_value(blob, "documents/title/B")
    bad = bytearray(blob)
    bad[-1] ^= 1
    with pytest.raises(vault.VaultDamaged):
        v.open_value(bytes(bad), "documents/title/A")


def test_sealed_file_random_access_and_tamper(tmp_path):
    import vault
    v, _ = _vault(tmp_path)
    data = bytes(range(256)) * 9000                          # ~2,3 MB: três blocos
    dest = tmp_path / "x.gotitc"
    v.seal_file(data, dest, {"ext": ".mp4"})
    assert vault.is_sealed_file(dest) and data[:64] not in dest.read_bytes()
    with v.open_file(dest) as f:
        assert f.size == len(data) and f.meta["ext"] == ".mp4"
        assert f.read_at(1_048_570, 20) == data[1_048_570:1_048_590]       # atravessa a divisa de blocos
        assert f.read_at(len(data) - 5, 100) == data[-5:]
        assert f.read_all() == data
    raw = bytearray(dest.read_bytes())
    raw[len(raw) // 2] ^= 0x40
    dest.write_bytes(bytes(raw))
    with pytest.raises(vault.VaultDamaged):
        with v.open_file(dest) as f:
            f.read_all()
    # cortar o último bloco também é percebido
    v.seal_file(data, dest, {"ext": ".mp4"})
    dest.write_bytes(dest.read_bytes()[:-(len(data) % (1 << 20)) - 16])
    with pytest.raises(vault.VaultDamaged):
        with v.open_file(dest) as f:
            f.read_all()
    # arquivo de outro cofre
    other, _ = _vault(tmp_path / "outro")
    other.seal_file(b"abc", tmp_path / "y.gotitc", {})
    with pytest.raises(vault.VaultError):
        with v.open_file(tmp_path / "y.gotitc") as f:
            f.read_all()


# ---------------------------------------------------------------------------- biblioteca
def test_new_library_in_vault_has_no_plaintext(tmp_path):
    from store import Store
    v, _ = _vault(tmp_path)
    store = Store(tmp_path, v)
    doc, f, digest = _fill(store)
    assert store.load(doc["id"])["title"] == TITLE
    assert [h.doc_id for h in store.search("segredo profissional")] == [doc["id"]]
    assert store.asset_bytes(digest) == MEDIA
    assert any(x.name == FOLDER for x in store.folders())
    store.close()
    _assert_no_plaintext(tmp_path)
    assert not list(tmp_path.glob("assets/*/*.bin"))
    db = sqlite3.connect(str(tmp_path / "gotit.sqlite"))
    assert db.execute("SELECT count(*) FROM search").fetchone()[0] == 0      # índice só na memória
    db.close()


def test_library_with_vault_needs_the_key(tmp_path):
    import vault
    from store import Store
    _vault(tmp_path)
    with pytest.raises(vault.VaultLocked):
        Store(tmp_path)


def test_existing_library_moves_into_vault(tmp_path):
    from store import Store
    store = Store(tmp_path)
    doc, f, digest = _fill(store)
    clean = store.import_bytes(b"copia-higienizada " * 50, ".png")
    store.set_clean(digest, "ok", clean)
    store.set_zone(digest, "3")
    (tmp_path / "semantic.sqlite").write_bytes(b"SQLite format 3\x00" + SECRET.encode())
    store.close()
    assert SECRET.encode() in _raw(tmp_path)

    store = Store(tmp_path)
    v, _ = _vault(tmp_path)
    steps = []
    store.attach_vault(v, lambda i, n: steps.append((i, n)))
    assert steps and steps[-1][0] == steps[-1][1]
    assert store.load(doc["id"])["story"]["text"].endswith(SECRET)
    assert [h.doc_id for h in store.search("segredo")] == [doc["id"]]
    assert store.asset_bytes(digest) == MEDIA
    assert store.clean_digest(digest) == clean and store.zone(digest) == "3"
    store.close()
    _assert_no_plaintext(tmp_path)
    assert not (tmp_path / "semantic.sqlite").exists()


def test_lock_forgets_and_unlock_restores(tmp_path):
    import vault
    from store import Store
    v, _ = _vault(tmp_path)
    store = Store(tmp_path, v)
    doc, _, digest = _fill(store)
    store.lock()
    assert store.locked and store.search("segredo") == []
    with pytest.raises(vault.VaultLocked):
        store.asset_bytes(digest)
    assert store.collect_garbage() == 0              # trancado, nada é apagado por engano
    assert v.unlock_password("senha certa")
    store.unlocked_again()
    assert [h.doc_id for h in store.search("segredo")] == [doc["id"]]
    assert store.load(doc["id"])["title"] == TITLE
    store.close()


def test_garbage_collection_in_vault(tmp_path):
    from store import Store
    v, _ = _vault(tmp_path)
    store = Store(tmp_path, v)
    doc, _, used = _fill(store)
    loose = store.import_bytes(b"ninguem usa", ".bin")
    assert store.collect_garbage(min_age_seconds=0) == 1
    assert store.asset_path(loose) is None and store.asset_bytes(used) == MEDIA
    store.close()


# ---------------------------------------------------------------------------- cópia de segurança
def test_backup_is_encrypted_and_restores(tmp_path):
    import vault
    from store import RestoreError, Store
    src = tmp_path / "a"
    v, code = _vault(src)
    store = Store(src, v)
    doc, _, digest = _fill(store)
    dest = store.backup_to(tmp_path / "copias")
    store.close()
    _assert_no_plaintext(dest)
    assert (dest / "cofre.gotit").exists()

    # biblioteca nova, sem cofre: sem a senha da cópia, nada entra
    other = Store(tmp_path / "b")
    with pytest.raises(RestoreError):
        other.restore_from(dest)
    with pytest.raises(RestoreError):
        other.restore_from(dest, unlock=lambda bv: bv.unlock_password("errada"))
    n = other.restore_from(dest, unlock=lambda bv: bv.unlock_recovery(code))
    assert n == 1 and other.load(doc["id"])["title"] == TITLE
    assert other.asset_bytes(digest) == MEDIA
    other.close()

    # biblioteca com outro cofre: as notas são recifradas com a chave dela
    w, _ = _vault(tmp_path / "c", "outra")
    third = Store(tmp_path / "c", w)
    assert third.restore_from(dest, unlock=lambda bv: bv.unlock_password("senha certa")) == 1
    assert third.asset_bytes(digest) == MEDIA
    third.close()
    _assert_no_plaintext(tmp_path / "c")


def test_backup_with_tampered_media_is_rejected(tmp_path):
    from store import Store
    v, _ = _vault(tmp_path / "a")
    store = Store(tmp_path / "a", v)
    doc, _, digest = _fill(store)
    dest = store.backup_to(tmp_path / "copias")
    store.close()
    for p in dest.rglob("*.gotitc"):
        raw = bytearray(p.read_bytes())
        raw[-3] ^= 1
        p.write_bytes(bytes(raw))
    other = Store(tmp_path / "b")
    other.restore_from(dest, unlock=lambda bv: bv.unlock_password("senha certa"))
    assert other.asset_path(digest) is None
    assert other.restore_rejected
    other.close()


# ---------------------------------------------------------------------------- janela
def _seal_window(window, qapp):
    v, _ = _vault(window.store.data_dir)
    window.prepare_for_vault()
    window.store.attach_vault(v)
    window.settings.setValue("appLockHash", "")
    window.vault_ready()
    pump(qapp, 50)
    return v


def test_window_enables_vault_and_locks(window, qapp):
    from test_v015 import open_new
    ed = open_new(window, qapp)
    doc_id = ed.doc["id"]
    ed.doc["title"] = TITLE
    ed.dirty = True
    ed.save_now()
    v = _seal_window(window, qapp)
    assert window.store.sealed and window.lock.enabled
    _assert_no_plaintext(window.store.data_dir)

    window.lock.lock_now()
    pump(qapp, 30)
    assert window.lock.is_locked and window.store.locked
    assert window.editor.doc is None
    assert window.lock.try_unlock("errada") is False
    assert window.lock.try_unlock("senha certa") is True
    window.lock.overlay.hide()
    window.lock.overlay.unlocked.emit()
    pump(qapp, 50)
    assert not window.store.locked
    assert window.editor.doc is not None and window.editor.doc["id"] == doc_id


def test_opened_copies_are_removed(window, qapp):
    _seal_window(window, qapp)
    opened = window.store.data_dir / "tmp" / "abertos"
    opened.mkdir(parents=True, exist_ok=True)
    (opened / "x.pdf").write_bytes(b"decifrado")
    window.lock.lock_now()
    pump(qapp, 30)
    assert not (opened / "x.pdf").exists()


def test_sealed_media_plays_from_memory(window, qapp, tmp_path):
    from PySide6.QtCore import QIODevice
    import media
    _seal_window(window, qapp)
    digest = window.store.import_bytes(MEDIA, ".m4a")
    assert window.store.asset_path(digest).suffix == ".gotitc"
    dev = media.AssetDevice(window.store.open_asset(digest))
    assert dev.open(QIODevice.OpenModeFlag.ReadOnly)
    assert dev.size() == len(MEDIA)
    dev.seek(1000)
    assert bytes(dev.read(50)) == MEDIA[1000:1050]
    dev.seek(len(MEDIA) - 10)
    assert bytes(dev.read(100)) == MEDIA[-10:]
    dev.close()


def test_thumbnails_are_sealed(window, qapp):
    from PySide6.QtGui import QImage
    _seal_window(window, qapp)
    img = QImage(80, 60, QImage.Format.Format_RGB32)
    img.fill(0xAA2200)
    window.thumbs.put_live("doc-x", 1, img)
    pump(qapp, 50)
    files = [p for p in window.store.data_dir.rglob("*") if p.is_file() and "thumb" in str(p).lower()]
    assert files
    assert all(b"\x89PNG" not in p.read_bytes() for p in files)
    window.thumbs.clear_memory()
    got = window.thumbs.get("doc-x", 1)
    assert got is not None and not got.isNull()


def test_sealed_media_goes_through_reader(window, qapp, tmp_path):
    """Com o cofre, o leitor isolado recebe a mídia decifrada e a cópia higienizada volta cifrada."""
    from test_seguranca2 import _jpeg_rotated, _pdf, _video, wait_for
    from test_v015 import open_new
    _seal_window(window, qapp)
    ed = open_new(window, qapp)
    store = window.store

    src = tmp_path / "foto.jpg"
    src.write_bytes(_jpeg_rotated())
    ed.insert_image(src)
    img_item = [x for x in ed.scene.items_by_id.values() if x.kind == "image"][0]
    clean = img_item.data_state["asset"]                     # 0.6.4: a nota usa a cópia higienizada
    original = store.import_asset(src)
    assert store.clean_info(original) == ("ok", clean) and clean != original
    assert store.asset_path(clean).suffix == ".gotitc"
    assert b"Fabricante-segredo" not in store.asset_bytes(clean)
    pic = window.assets.image(original, 512)
    assert (pic.width(), pic.height()) == (40, 80)

    pdf = tmp_path / "peticao.pdf"
    _pdf(pdf, 2)
    ed.insert_pdf(pdf)
    d = [x for x in ed.scene.items_by_id.values() if x.kind == "pdf"][0].data_state["asset"]
    assert window.assets.pdf_page_count(d) == 2
    page = window.assets.pdf_page(d, 0, 300)
    assert page is not None and page.width() >= 256

    mov = tmp_path / "audiencia.mov"
    _video(mov)
    ed.insert_video(mov)
    item = [x for x in ed.scene.items_by_id.values() if x.kind == "video"][0]
    v = item.data_state["asset"]
    assert wait_for(qapp, lambda: store.clean_info(v) is not None and item.data_state.get("poster"), 120)
    assert store.clean_info(v)[0] == "ok"
    playable = ed.playable_digest(item)
    assert playable and store.asset_path(playable).suffix == ".gotitc"
    ed.save_now()
    for p in store.assets_dir.rglob("*"):
        assert not p.is_file() or p.suffix == ".gotitc", p
    leftovers = [p for p in (store.data_dir / "tmp").rglob("*") if p.is_file()] \
        if (store.data_dir / "tmp").is_dir() else []
    assert not leftovers, leftovers
