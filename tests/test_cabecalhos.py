"""Galeria de imagens de cabeçalho e rodapé e cabeçalho/rodapé padrão em todo documento novo.

O Caio pediu (11/12/2026): guardar PNGs no app para escolher como cabeçalho ou rodapé (como no Word) e marcar um
cabeçalho e/ou um rodapé como padrão, para o documento novo já abrir com eles. Com o cofre ligado, a galeria e os
padrões ficam cifrados no banco (a imagem é uma mídia da biblioteca, cifrada como as outras)."""

from __future__ import annotations

import hashlib
import json

import pytest

from conftest import pump

PNG_DIGEST = "a" * 64


def _png(tmp_path, name="logo.png", color=(200, 30, 30)):
    from PIL import Image
    p = tmp_path / name
    Image.new("RGB", (240, 60), color).save(p)
    return p


def test_clean_band_limits():
    import model
    assert model.clean_band(None) is None
    assert model.clean_band({"text": "   "}) is None
    b = model.clean_band({"text": "x" * 900, "alignment": "nope", "height": 9999, "fontSize": 1,
                          "image": "../../etc", "pdf": PNG_DIGEST, "extra": 1})
    assert len(b["text"]) == 500 and b["alignment"] == "center" and b["fontSize"] == 6
    assert b["height"] == pytest.approx(6 * model.CM) and b["image"] is None and b["pdf"] == PNG_DIGEST
    assert "extra" not in b
    assert model.same_band({"text": "A", "height": 36}, {"text": "A", "height": 36.001, "fontSize": 10})
    assert not model.same_band({"text": "A"}, {"text": "B"})
    assert model.same_band(None, None) and not model.same_band(None, {"text": "A"})


def test_default_bands_only_on_documents():
    import model
    defaults = {"header": {"text": "Escritório", "image": PNG_DIGEST}, "footer": None}
    doc = model.apply_default_bands(model.new_document("D"), defaults)
    assert doc["canvas"]["header"]["text"] == "Escritório" and doc["canvas"]["footer"] is None
    simple = model.apply_default_bands(model.new_document("S", simple=True), defaults)
    web = model.apply_default_bands(model.new_document("T", kind="web"), defaults)
    assert simple["canvas"]["header"] is None and web["canvas"]["header"] is None
    # mexer no documento não muda o padrão
    doc["canvas"]["header"]["text"] = "outro"
    assert defaults["header"]["text"] == "Escritório"


def test_band_pdf_counts_as_used():
    import model
    doc = model.new_document("D")
    doc["canvas"]["footer"] = {"text": "", "pdf": "b" * 64, "image": None}
    assert "b" * 64 in model.asset_hashes(doc)


def test_store_gallery_and_defaults(tmp_path):
    import store as store_mod
    s = store_mod.Store(tmp_path / "d")
    assert s.bands() == {"gallery": [], "header": None, "footer": None}
    d1 = s.import_bytes(b"\x89PNG one", ".png")
    d2 = s.import_bytes(b"\x89PNG two", ".png")
    s.add_band_image(d1, "Logo")
    s.add_band_image(d2, "Assinatura")
    s.add_band_image(d1, "Logo de novo")               # a mesma imagem não entra duas vezes
    data = s.bands()
    assert [g["name"] for g in data["gallery"]] == ["Assinatura", "Logo"]
    data["footer"] = {"text": "Rua X, 10", "image": d2}
    s.save_bands(data)
    assert s.bands()["footer"]["image"] == d2
    assert {d1, d2} <= s.used_assets()
    # a galeria segura as imagens na limpeza de mídias sem uso
    assert s.collect_garbage(min_age_seconds=0) == 0
    assert s.asset_path(d1) and s.asset_path(d2)
    # conteúdo estranho no banco é descartado na leitura
    s.db.execute("UPDATE meta SET value=? WHERE key='bands'", (json.dumps(
        {"gallery": [{"digest": "x"}, {"digest": d1, "name": 5}], "header": {"text": 3}}),))
    assert s.bands() == {"gallery": [{"id": d1[:32], "digest": d1, "name": "Imagem"}],
                         "header": None, "footer": None}
    s.close()


def test_gallery_sealed_with_vault(tmp_path):
    import store as store_mod
    import vault as vault_mod
    data_dir = tmp_path / "d"
    s = store_mod.Store(data_dir)
    d1 = s.import_bytes(b"\x89PNG logo do escritorio", ".png")
    s.add_band_image(d1, "Logo Escritório Segredo")
    s.save_bands({**s.bands(), "header": {"text": "Escritório Segredo Advogados", "image": d1}})
    v, _code = vault_mod.Vault.create(data_dir, "senha-forte-de-teste-123")
    s.attach_vault(v)
    raw = s.db.execute("SELECT value FROM meta WHERE key='bands'").fetchone()[0]
    assert isinstance(raw, bytes) and b"Segredo" not in raw
    assert s.bands()["header"]["text"] == "Escritório Segredo Advogados"
    # gravado já com o cofre: também cifrado
    s.add_band_image(s.import_bytes(b"\x89PNG outra", ".png"), "Rodapé Segredo")
    raw = s.db.execute("SELECT value FROM meta WHERE key='bands'").fetchone()[0]
    assert isinstance(raw, bytes) and b"Segredo" not in raw
    s.close()
    for f in data_dir.rglob("*"):
        if f.is_file():
            assert b"Segredo" not in f.read_bytes(), f
    # trancado: a galeria some (não há como ler) e nada quebra
    v = vault_mod.Vault.load(vault_mod.Vault.keyfile_in(data_dir))
    assert v.unlock_password("senha-forte-de-teste-123")
    s = store_mod.Store(data_dir, v)
    assert s.bands()["header"]["text"] == "Escritório Segredo Advogados"
    s.lock()
    assert s.bands()["gallery"] == [] and s.band_assets() == set()
    s.close()


def test_backup_restore_brings_gallery(tmp_path):
    import store as store_mod
    a = store_mod.Store(tmp_path / "a")
    data = b"\x89PNG imagem da galeria"
    d1 = a.import_bytes(data, ".png")
    a.add_band_image(d1, "Logo")
    a.save_bands({**a.bands(), "footer": {"text": "Rodapé padrão"}})
    backup = a.backup_to(tmp_path / "copias")
    a.close()
    b = store_mod.Store(tmp_path / "b")
    b.save_bands({"gallery": [], "header": None, "footer": {"text": "Meu rodapé"}})
    b.restore_from(backup)
    got = b.bands()
    assert [g["digest"] for g in got["gallery"]] == [d1]
    assert got["footer"]["text"] == "Meu rodapé"           # o padrão daqui fica
    assert b.asset_path(d1) and hashlib.sha256(b.asset_bytes(d1)).hexdigest() == d1
    b.close()


def test_window_new_document_uses_defaults(window, qapp, tmp_path):
    import model
    st = window.store
    digest = st.import_own_bytes(_png(tmp_path).read_bytes(), ".png")
    st.add_band_image(digest, "Logo")
    st.save_bands({**st.bands(), "header": {"text": "Escritório", "image": digest, "alignment": "leading"},
                   "footer": {"text": "Rodapé"}})
    window.new_note()
    pump(qapp)
    doc = window.editor.doc
    assert doc["canvas"]["header"]["image"] == digest and doc["canvas"]["footer"]["text"] == "Rodapé"
    # o texto já começa abaixo do cabeçalho padrão
    assert model.text_margins(doc)["top"] > doc["canvas"]["margins"]["top"] - 0.01
    window.new_simple_note()
    pump(qapp)
    assert window.editor.doc["canvas"]["header"] is None


def test_dialog_default_checkbox(window, qapp, tmp_path):
    import dialogs
    import editor as editor_mod
    st = window.store
    digest = st.import_own_bytes(_png(tmp_path).read_bytes(), ".png")
    st.add_band_image(digest, "Logo do escritório")
    window.new_note()
    pump(qapp)
    ed = window.editor
    gallery = editor_mod.BandGallery(st, window.assets, lambda: None)
    assert gallery.name_of(digest) == "Logo do escritório"
    dlg = dialogs.HeaderFooterDialog(ed.doc["canvas"], lambda: None, 0, ed, gallery=gallery, defaults=st.bands())
    assert not dlg.header.default.isChecked()
    # escolhe da galeria e marca como padrão
    dlg.header.image = digest
    dlg.header._show_image()
    assert "galeria" in dlg.header.image_label.text()
    dlg.header.default.setChecked(True)
    new = dlg.result_defaults()
    assert new["header"]["image"] == digest and new["footer"] is None
    st.save_bands({**st.bands(), **new})
    # aberto de novo num documento com o padrão: já vem marcado; desmarcar tira o padrão
    ed.doc["canvas"] = dlg.result_canvas(ed.doc["canvas"])
    dlg2 = dialogs.HeaderFooterDialog(ed.doc["canvas"], lambda: None, 0, ed, gallery=gallery, defaults=st.bands())
    assert dlg2.header.default.isChecked() and not dlg2.footer.default.isChecked()
    assert dlg2.result_defaults() is None
    dlg2.header.default.setChecked(False)
    assert dlg2.result_defaults() == {"header": None, "footer": None}
    # galeria: renomear e tirar
    item = gallery.items()[0]
    gallery.rename(item["id"], "Logo novo")
    assert gallery.name_of(digest) == "Logo novo"
    g = dialogs.BandGalleryDialog(gallery, ed)
    assert g.list.count() == 1 and g.chosen() == digest
    gallery.remove(item["id"])
    assert gallery.items() == []
