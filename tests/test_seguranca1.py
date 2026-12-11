"""Etapa 1 da segurança (0.2.0): um teste para cada ponto do projeto de segurança do Got It! para Windows."""

import hashlib
import json
import os
import sqlite3
import sys
import time
from pathlib import Path

import pytest

import model
from store import Store

from conftest import pump


def make(store, title, text="", html=""):
    doc = model.new_document(title)
    doc["story"] = {"html": html, "text": text}
    return store.create(doc)


# ---------------------------------------------------------------------- G05 · endurecimento do processo
def test_release_ignores_test_variables_and_dev_options(monkeypatch):
    import core
    import hardening
    monkeypatch.setenv("GOTIT_DATA", "/tmp/outra-pessoa")
    monkeypatch.setenv("GOTIT_PRUMO_EXE", "C:/malicioso/PrumoPDF.exe")
    assert hardening.test_env("GOTIT_DATA") == "/tmp/outra-pessoa"        # código-fonte: vale (testes)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert hardening.is_release()
    assert hardening.test_env("GOTIT_DATA") is None
    assert hardening.test_env("GOTIT_PRUMO_EXE") is None
    assert "outra-pessoa" not in str(core.default_data_dir())
    assert set(hardening.DEV_OPTIONS) >= {"data", "demo", "screen", "shot"}
    with pytest.raises(KeyError):
        hardening.test_env("PATH")


def test_qt_gets_only_program_name(monkeypatch):
    import hardening
    monkeypatch.setattr(sys, "argv", ["GotIt.exe", "-platformpluginpath", "C:/plugins-falsos", "-style", "x"])
    assert hardening.qt_argv() == ["GotIt.exe"]


def test_qt_plugin_variables_removed():
    import hardening
    env = {"QT_QPA_PLATFORM_PLUGIN_PATH": "C:/x", "QML2_IMPORT_PATH": "C:/y", "OUTRA": "1"}
    removed = hardening.clean_qt_environment(env)
    assert set(removed) >= {"QT_QPA_PLATFORM_PLUGIN_PATH", "QML2_IMPORT_PATH"}
    assert env == {"OUTRA": "1"}


def test_self_test_report_only_in_temp(monkeypatch, tmp_path):
    import tempfile
    import hardening
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert hardening.report_path_allowed(os.path.join(tempfile.gettempdir(), "gotit_selftest.json"))
    assert not hardening.report_path_allowed(str(Path.home() / "Documents" / "x.json")) or \
        str(Path.home()).startswith(tempfile.gettempdir())


# ---------------------------------------------------------------------- G06 · HTML colado
def test_clean_removes_images_urls_and_bad_links():
    import safehtml
    dirty = ('<html><head><style>p { white-space: pre-wrap; } td { background: url(//srv/a.png) }</style></head>'
             '<body><p style="background-image: u\\72l(\\\\srv\\x.png)">texto <img src="\\\\srv\\share\\x.png">'
             '<a href="file://srv/x">a</a> <a href="https://exemplo.com">b</a> <a href="gotit://nota/'
             '12345678-1234-1234-1234-123456789abc">c</a></p><table background="//srv/t.png"><tr><td>1</td></tr></table>'
             '<link rel="stylesheet" href="//srv/s.css"><script>x()</script></body></html>')
    out = safehtml.clean(dirty)
    low = out.lower()
    assert "<img" not in low and "url(" not in low and "srv" not in low and "<script" not in low and "<link" not in low
    assert "white-space: pre-wrap" in out                     # o estilo que o Qt grava continua
    assert 'href="https://exemplo.com"' in out and "gotit://nota/" in out
    assert "texto" in out and ">1<" in out


def test_paste_html_never_loads_local_file(window, qapp, tmp_path):
    """Colar HTML com imagem e fundo apontando um arquivo do disco: o arquivo não é aberto."""
    import safehtml
    from PySide6.QtCore import QMimeData
    from PySide6.QtGui import QColor, QGuiApplication, QImage
    img = tmp_path / "segredo.png"
    q = QImage(30, 30, QImage.Format.Format_RGB32)
    q.fill(QColor("red"))
    q.save(str(img))
    url = img.as_uri()
    window.new_note()
    pump(qapp)
    ed = window.editor
    story = ed.scene.story
    md = QMimeData()
    md.setHtml(f'<p style="background-image:url({url})">colado<img src="{url}"></p>')
    md.setText("colado")
    QGuiApplication.clipboard().setMimeData(md)
    pump(qapp)
    story.setFocus()
    ed.paste_text(story)
    pump(qapp)
    doc = story.document()
    doc.size()
    assert "colado" in doc.toPlainText()
    from PySide6.QtGui import QTextDocument
    assert doc.resource(QTextDocument.ResourceType.ImageResource, url) is None
    assert "segredo.png" not in doc.toHtml()
    assert isinstance(doc, safehtml.SafeTextDocument)


def test_saved_note_with_image_html_does_not_load(window, qapp, tmp_path):
    """Nota (de uma cópia alterada) com <img> no texto: ao abrir, nada é lido do disco."""
    import safehtml
    from PySide6.QtGui import QColor, QImage
    img = tmp_path / "outro.png"
    q = QImage(20, 20, QImage.Format.Format_RGB32)
    q.fill(QColor("blue"))
    q.save(str(img))
    safehtml.SafeTextDocument.blocked.clear()
    doc = make(window.store, "Com imagem", "x", f'<p>x<img src="{img.as_uri()}"></p>')
    window.open_note(doc["id"])
    pump(qapp, 100)
    html = window.editor.scene.story.document().toHtml()
    assert "outro.png" not in html


def test_assistant_bubble_is_plain_text(qapp):
    from PySide6.QtCore import Qt
    import assistant
    b = assistant.Bubble('<img src="//srv/x.png"> oi', False)
    assert b.label.textFormat() == Qt.TextFormat.PlainText


# ---------------------------------------------------------------------- G07 · Exportar para o Prumo
def test_prumo_only_from_program_files(tmp_path, monkeypatch):
    import prumo
    import hardening
    pf = tmp_path / "Program Files"
    good = pf / "Prumo PDF" / "PrumoPDF.exe"
    good.parent.mkdir(parents=True)
    good.write_bytes(b"MZ")
    user = tmp_path / "AppData" / "Local" / "Programs" / "Prumo PDF" / "PrumoPDF.exe"
    user.parent.mkdir(parents=True)
    user.write_bytes(b"MZ")
    other = pf / "Prumo PDF" / "outro.exe"
    other.write_bytes(b"MZ")
    assert prumo.acceptable(str(good), [str(pf)])
    assert not prumo.acceptable(str(user), [str(pf)])
    assert not prumo.acceptable(str(other), [str(pf)])
    assert not prumo.acceptable("//servidor/share/PrumoPDF.exe", [str(pf)])
    # a variável só vale fora da versão montada
    monkeypatch.setenv("GOTIT_PRUMO_EXE", str(user))
    assert prumo.find() == str(user)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert hardening.test_env("GOTIT_PRUMO_EXE") is None
    assert prumo.find() != str(user)


# ---------------------------------------------------------------------- G03 · restauração conferida
def test_restore_rejects_tampered_media_and_bad_notes(tmp_path):
    src = Store(tmp_path / "a")
    data = b"imagem de verdade" * 100
    digest = src.import_bytes(data, ".png")
    doc = make(src, "Com mídia", "texto")
    doc["blocks"] = [{"id": model.new_id(), "kind": "image", "asset": digest, "frame": {}}]
    doc["story"] = {"html": '<p>oi<img src="//srv/x.png"></p>', "text": "oi"}
    src.save(doc)
    dest = src.backup_to(tmp_path / "bk")
    src.close()
    # mídia trocada: mesmo nome, outro conteúdo
    media = next((dest / "assets" / digest[:2]).glob(digest + "*"))
    media.write_bytes(b"conteudo trocado")
    # nota estranha injetada na cópia
    db = sqlite3.connect(str(dest / "gotit.sqlite"))
    db.execute("INSERT INTO documents(id, kind, title, created, updated, revision, json) VALUES(?,?,?,?,?,?,?)",
               ("../../x", "note", "t", "2026", "2026", 0, "{}"))
    db.execute("INSERT INTO documents(id, kind, title, created, updated, revision, json) VALUES(?,?,?,?,?,?,?)",
               ("abc-1", "programa", "t", "2026", "2026", 0, "{}"))
    db.commit()
    db.close()
    other = Store(tmp_path / "b")
    assert other.restore_from(dest) == 1
    assert other.asset_path(digest) is None                    # recusada: não bate com o SHA-256
    assert any("mídia" in r for r in other.restore_rejected)
    assert sum("documento" in r for r in other.restore_rejected) == 2
    restored = other.load(doc["id"])
    assert "<img" not in restored["story"]["html"]             # mesma limpeza do colar


def test_restore_accepts_good_media(tmp_path):
    src = Store(tmp_path / "a")
    digest = src.import_bytes(b"x" * 5000, ".jpg")
    doc = make(src, "Foto")
    doc["blocks"] = [{"id": model.new_id(), "kind": "image", "asset": digest, "frame": {}}]
    src.save(doc)
    dest = src.backup_to(tmp_path / "bk")
    src.close()
    other = Store(tmp_path / "b")
    assert other.restore_from(dest) == 1
    p = other.asset_path(digest)
    assert p is not None and hashlib.sha256(p.read_bytes()).hexdigest() == digest
    assert other.restore_rejected == []


def test_restore_refuses_damaged_or_foreign_database(tmp_path):
    from store import RestoreError
    bad = tmp_path / "bk"
    bad.mkdir()
    (bad / "gotit.sqlite").write_bytes(b"isto nao e um banco" * 100)
    with pytest.raises(RestoreError):
        Store(tmp_path / "b").restore_from(bad)
    other = tmp_path / "bk2"
    other.mkdir()
    db = sqlite3.connect(str(other / "gotit.sqlite"))
    db.execute("CREATE TABLE x(a)")
    db.commit()
    db.close()
    with pytest.raises(RestoreError):
        Store(tmp_path / "c").restore_from(other)


def test_restore_breaks_folder_cycles(tmp_path):
    src = Store(tmp_path / "a")
    f1 = src.create_folder("A")
    f2 = src.create_folder("B", f1.id)
    dest = src.backup_to(tmp_path / "bk")
    src.close()
    db = sqlite3.connect(str(dest / "gotit.sqlite"))
    db.execute("UPDATE folders SET parent_id=? WHERE id=?", (f2.id, f1.id))       # A dentro de B dentro de A
    db.commit()
    db.close()
    other = Store(tmp_path / "b")
    other.restore_from(dest)
    parents = {f.id: f.parent_id for f in other.folders("*")}
    seen, p = set(), f1.id
    while p is not None:
        assert p not in seen
        seen.add(p)
        p = parents.get(p)


def test_restore_opens_copy_read_only(tmp_path):
    src = Store(tmp_path / "a")
    make(src, "N")
    dest = src.backup_to(tmp_path / "bk")
    src.close()
    before = (dest / "gotit.sqlite").read_bytes()
    Store(tmp_path / "b").restore_from(dest)
    assert (dest / "gotit.sqlite").read_bytes() == before
    assert not (dest / "gotit.sqlite-wal").exists()


# ---------------------------------------------------------------------- G11 · limites
def test_huge_image_refused(tmp_path):
    # 0.3.0: o limite de pixels é aplicado no leitor isolado (a janela não lê nem o cabeçalho do original)
    import struct
    import zlib

    import pytest

    import reader
    from PySide6.QtGui import QImage
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    QImage(10, 10, QImage.Format.Format_RGB32).save(buf, "PNG")
    assert reader.clean_image(bytes(ba.data()))[:2] == (10, 10)
    # PNG com cabeçalho de 12.000 × 12.000 (144 MP)
    raw = b"\x89PNG\r\n\x1a\n"
    ihdr = struct.pack(">IIBBBBB", 12000, 12000, 8, 2, 0, 0, 0)
    raw += struct.pack(">I", len(ihdr)) + b"IHDR" + ihdr + struct.pack(">I", zlib.crc32(b"IHDR" + ihdr))
    raw += struct.pack(">I", 0) + b"IEND" + struct.pack(">I", zlib.crc32(b"IEND"))
    with pytest.raises(reader.SandboxError):
        reader.clean_image(raw)


def test_file_size_limits(tmp_path, monkeypatch):
    import assets
    f = tmp_path / "a.png"
    f.write_bytes(b"x" * 2048)
    monkeypatch.setitem(assets.MAX_FILE_BYTES, "image", 1024)
    assert assets.too_big(f, "image")
    assert not assets.too_big(tmp_path / "nao-existe.png", "image")


# ---------------------------------------------------------------------- G08 · trava de tela
def test_lock_hides_everything_and_backs_off(window, qapp):
    import applock
    lock = window.lock
    assert not lock.enabled
    lock.lock_now()
    assert not lock.is_locked                                  # sem senha, não trava
    lock.set_password("1234")
    assert lock.enabled and window.settings.value(applock.K_HASH) != "1234"
    lock.lock_now()
    pump(qapp)
    assert lock.is_locked
    assert not window.centralWidget().isVisible()             # telas escondidas, não só cobertas
    for i in range(applock.FREE_TRIES - 1):
        assert lock.try_unlock("errada") is False
    msg = lock.try_unlock("errada")
    assert isinstance(msg, str) and "Aguarde" in msg
    assert isinstance(lock.try_unlock("1234"), str)            # na espera, nem a certa entra
    window.settings.setValue(applock.K_WAIT, 0)
    lock.overlay.field.setText("1234")
    lock.overlay._try()
    pump(qapp)
    assert not lock.is_locked and window.centralWidget().isVisible()
    lock.set_password(None)
    assert not lock.enabled


def test_password_hash_format():
    import applock
    h = applock.hash_password("segredo")
    assert h.startswith("pbkdf2_sha256$600000$") and "segredo" not in h
    assert applock.verify_password("segredo", h) and not applock.verify_password("outra", h)
    assert not applock.verify_password("x", "pbkdf2_sha256$1$AAAA$AAAA")        # rodadas absurdas: recusa


# ---------------------------------------------------------------------- G10 · modelos conferidos ao carregar
def test_model_rechecked_when_changed(tmp_path, monkeypatch):
    import models
    content = b"modelo de teste" * 1000
    spec = models.ModelSpec("teste", "Modelo de teste", "",
                            (models.FileSpec("m.bin", len(content), hashlib.sha256(content).hexdigest(), "r", "v"),))
    d = models.folder(tmp_path, spec)
    (d / "m.bin").write_bytes(content)
    models.write_marker(tmp_path, spec)
    assert not models.needs_check(tmp_path, spec)
    assert models.checked_path(tmp_path, spec) == d / "m.bin"
    # um byte trocado, mesmo tamanho, data nova
    tampered = bytearray(content)
    tampered[10] ^= 0xFF
    (d / "m.bin").write_bytes(bytes(tampered))
    os.utime(d / "m.bin", ns=(time.time_ns(), time.time_ns() + 5_000_000_000))
    assert models.needs_check(tmp_path, spec)
    with pytest.raises(models.ModelChanged):
        models.checked_path(tmp_path, spec)
    assert not (d / "m.bin").exists() and not models.is_ready(tmp_path, spec)


def test_old_marker_is_rechecked(tmp_path):
    import models
    content = b"abc" * 100
    spec = models.ModelSpec("t2", "T", "", (models.FileSpec("m.bin", len(content), hashlib.sha256(content).hexdigest(),
                                                                "r", "v"),))
    d = models.folder(tmp_path, spec)
    (d / "m.bin").write_bytes(content)
    models.ready_marker(tmp_path, spec).write_text("ok", encoding="utf-8")       # marca da 0.1.6
    assert models.is_ready(tmp_path, spec) and models.needs_check(tmp_path, spec)
    models.checked_path(tmp_path, spec)
    assert not models.needs_check(tmp_path, spec)
    data = json.loads(models.ready_marker(tmp_path, spec).read_text(encoding="utf-8"))
    assert data["files"]["m.bin"]["sha256"] == spec.files[0].sha256


def test_weekly_recheck(tmp_path):
    import models
    content = b"x" * 10
    spec = models.ModelSpec("t3", "T", "", (models.FileSpec("m.bin", 10, hashlib.sha256(content).hexdigest(), "r", "v"),))
    (models.folder(tmp_path, spec) / "m.bin").write_bytes(content)
    models.write_marker(tmp_path, spec)
    assert not models.needs_check(tmp_path, spec)
    assert models.needs_check(tmp_path, spec, now=time.time() + models.RECHECK_SECONDS + 10)


# ---------------------------------------------------------------------- G13 · rastros
def test_deleted_note_text_leaves_the_database_file(tmp_path):
    s = Store(tmp_path)
    doc = make(s, "Apagar", "palavrararissimaxyz " * 50)
    s.trash(doc["id"])
    s.empty_trash()
    s.close()
    raw = b"".join(p.read_bytes() for p in tmp_path.glob("gotit.sqlite*"))
    assert b"palavrararissimaxyz" not in raw


def test_leftover_recordings_cleaned(tmp_path):
    import tempfile
    import media
    s = Store(tmp_path)
    folder = media.recordings_dir(s)
    assert folder.parent == tmp_path
    (folder / "gravacao-1.m4a").write_bytes(b"x")
    old = Path(tempfile.gettempdir()) / "gotit-gravacao-123.m4a"
    old.write_bytes(b"x")
    assert media.clean_recordings(s) >= 2
    assert not list(folder.glob("*.m4a")) and not old.exists()


def test_self_check_paste():
    import safehtml
    assert safehtml.self_check()
