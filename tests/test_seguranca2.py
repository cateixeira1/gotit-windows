"""Etapa 2 do plano de segurança (0.3.0): leitor isolado e importação higienizada (G02), marca "baixado da
internet" (G12) e limites (G11). No Windows (CI), o leitor roda de verdade no AppContainer."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from conftest import ROOT, pump
from test_v015 import open_new


def _png(w=64, h=48, alpha=False) -> bytes:
    from PIL import Image
    im = Image.new("RGBA" if alpha else "RGB", (w, h), (200, 30, 30, 120) if alpha else (30, 120, 200))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def _jpeg_rotated(w=80, h=40) -> bytes:
    """JPEG deitado com EXIF dizendo "gire 90°" (como sai do celular) e um comentário qualquer."""
    from PIL import Image
    im = Image.new("RGB", (w, h), (10, 200, 10))
    exif = Image.Exif()
    exif[0x0112] = 6                      # Orientation: girar 90° no sentido horário
    exif[0x010F] = "Fabricante-segredo"   # Make: metadado que não deve sobreviver
    buf = io.BytesIO()
    im.save(buf, "JPEG", exif=exif.tobytes(), comment=b"comentario escondido")
    return buf.getvalue()


def _pdf(path: Path, pages=2):
    import pypdfium2 as pdfium
    d = pdfium.PdfDocument.new()
    for _ in range(pages):
        d.new_page(300, 400)
    d.save(str(path))
    d.close()


def _video(path: Path, frames=30, size=(320, 180)):
    import av
    import numpy as np
    with av.open(str(path), "w") as c:
        s = c.add_stream("mpeg4", rate=25)
        s.width, s.height, s.pix_fmt = size[0], size[1], "yuv420p"
        a = c.add_stream("aac", rate=44100)
        a.layout = "mono"
        for i in range(frames):
            f = av.VideoFrame.from_ndarray(np.full((size[1], size[0], 3), (i * 7) % 255, np.uint8), format="rgb24")
            c.mux(s.encode(f))
        c.mux(s.encode(None))
        pts = 0
        for _ in range(int(44100 * frames / 25 / 1024)):
            fr = av.AudioFrame.from_ndarray(np.zeros((1, 1024), np.float32), format="fltp", layout="mono")
            fr.sample_rate, fr.pts = 44100, pts
            pts += 1024
            c.mux(a.encode(fr))
        c.mux(a.encode(None))


def wait_for(qapp, pred, timeout=60.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        qapp.processEvents()
        if pred():
            return True
        time.sleep(0.02)
    return pred()


# ---------------------------------------------------------------------- o leitor isolado
def test_reader_is_isolated(tmp_path):
    import sandbox
    secret = tmp_path / "segredo.txt"
    secret.write_text("x", encoding="utf-8")
    level = sandbox.worker("probe").ensure_started()
    r = sandbox.probe([str(secret)], str(tmp_path), name="probe")
    if sys.platform == "win32":
        # no Windows o leitor tem de estar no AppContainer, sem ler, gravar, rede nem processos
        assert level == "appcontainer", sandbox.status()
        assert r.get("appcontainer") is True
        assert all(v != "ok" for v in r["read"].values()), r
        for k in ("write", "list", "network", "process"):
            assert r[k] != "ok", (k, r)
        assert r["temp_write"] == "ok"            # só a pasta temporária dele
    else:
        assert level == "process"
    sandbox.worker("probe").stop()


def test_reader_crash_and_hang_do_not_take_the_app_down():
    import sandbox
    w = sandbox.worker("teste-queda")
    w.ensure_started()
    pid = w.pid
    with pytest.raises(sandbox.SandboxCrashed):
        w.call("crash")
    head, _ = w.call("ping")                      # outro leitor sobe sozinho no pedido seguinte
    assert head["ok"] and w.pid != pid
    with pytest.raises(sandbox.SandboxTimeout):
        w.call("crash", {"hang": True}, timeout=3)
    assert w.call("ping")[0]["ok"]
    w.stop()


def test_reader_answers_are_checked(monkeypatch):
    import reader
    import sandbox

    class Liar:
        def call(self, *a, **k):
            return {"ok": True, "width": 10, "height": 10, "mode": "RGBA"}, [bytearray(10)]   # faltam bytes
    monkeypatch.setattr(sandbox, "worker", lambda name="batch": Liar())
    with pytest.raises(sandbox.SandboxError):
        reader.clean_image(b"qualquer")


def test_exchange_names_only():
    import sandbox_worker
    for bad in ("../segredo.txt", "a/b.mp4", "..", "C:\\x.mp4", "", ".oculto", "x" * 200):
        with pytest.raises(ValueError):
            sandbox_worker.exchange_path(bad)
    assert sandbox_worker.exchange_path("e-0123abcd.mp4").endswith("e-0123abcd.mp4")


# ---------------------------------------------------------------------- importação higienizada
def test_image_is_rebuilt_from_pixels(window, qapp, tmp_path):
    ed = open_new(window, qapp)
    src = tmp_path / "foto.jpg"
    src.write_bytes(_jpeg_rotated())
    ed.insert_image(src)
    item = [x for x in ed.scene.items_by_id.values() if x.kind == "image"][0]
    store = window.store
    # 0.6.4: a nota usa a cópia refeita dos pixels; o original não é mais usado (some na limpeza)
    clean = item.data_state["asset"]
    original = store.import_asset(src)
    assert clean != original and store.clean_info(original) == ("ok", clean)
    assert store.clean_info(clean)[0] == "self"
    data = store.asset_path(clean).read_bytes()
    assert b"Fabricante-segredo" not in data and b"comentario escondido" not in data
    img = window.assets.image(original, 512)
    assert (img.width(), img.height()) == (40, 80)                         # já de pé (EXIF aplicado)


def test_transparent_image_stays_png(window, qapp, tmp_path):
    ed = open_new(window, qapp)
    src = tmp_path / "logo.png"
    src.write_bytes(_png(alpha=True))
    ed.insert_image(src)
    item = [x for x in ed.scene.items_by_id.values() if x.kind == "image"][0]
    clean = window.store.clean_path(item.data_state["asset"])
    assert clean.suffix == ".png" and window.assets.image(item.data_state["asset"]).hasAlphaChannel()


def test_image_that_crashes_reader_is_blocked(window, qapp, tmp_path, monkeypatch):
    import reader
    import sandbox
    ed = open_new(window, qapp)
    real = reader.clean_image
    monkeypatch.setattr(reader, "clean_image", lambda data: sandbox.worker("batch").call("crash"))
    src = tmp_path / "armadilha.png"
    src.write_bytes(_png(33, 33))
    ed.insert_image(src)
    assert not [x for x in ed.scene.items_by_id.values() if x.kind == "image"]
    digest = window.store.import_asset(src)
    assert window.store.clean_info(digest)[0] == "unsafe"
    assert "segurança" in ed.toast_label.text()
    # o app segue: outra imagem entra normalmente, com outro leitor
    monkeypatch.setattr(reader, "clean_image", real)
    ok = tmp_path / "boa.png"
    ok.write_bytes(_png(20, 10))
    ed.insert_image(ok)
    assert len([x for x in ed.scene.items_by_id.values() if x.kind == "image"]) == 1


def test_pdf_pages_come_from_the_reader(window, qapp, tmp_path):
    ed = open_new(window, qapp)
    src = tmp_path / "peticao.pdf"
    _pdf(src, 3)
    ed.insert_pdf(src)
    item = [x for x in ed.scene.items_by_id.values() if x.kind == "pdf"][0]
    d = item.data_state["asset"]
    assert window.assets.pdf_page_count(d) == 3
    assert window.assets.pdf_page_size(d, 1) == (300.0, 400.0)
    img = window.assets.pdf_page(d, 0, 300)
    assert img is not None and img.width() >= 256


def test_broken_pdf_is_refused(window, qapp, tmp_path):
    ed = open_new(window, qapp)
    src = tmp_path / "quebrado.pdf"
    src.write_bytes(b"%PDF-1.7\n isto nao e um PDF")
    ed.insert_pdf(src)
    assert not [x for x in ed.scene.items_by_id.values() if x.kind == "pdf"]


def test_video_gets_poster_and_clean_copy(window, qapp, tmp_path):
    import av
    ed = open_new(window, qapp)
    src = tmp_path / "audiencia.mov"
    _video(src)
    ed.insert_video(src)
    item = [x for x in ed.scene.items_by_id.values() if x.kind == "video"][0]
    d = item.data_state["asset"]
    assert wait_for(qapp, lambda: window.store.clean_info(d) is not None and item.data_state.get("poster"), 120)
    assert window.store.clean_info(d)[0] == "ok"
    assert item.data_state["duration"] > 0.5
    assert window.store.clean_info(item.data_state["poster"])[0] == "self"     # capa gravada pelo Got It!
    clean = window.store.clean_path(d)
    assert clean.suffix == ".mp4"
    with av.open(str(clean)) as c:
        codecs = {s.type: s.codec_context.name for s in c.streams}
    assert codecs == {"video": "h264", "audio": "aac"}
    assert window.store.asset_path(ed.playable_digest(item)) == clean


def test_video_not_ready_is_not_played_from_original(window, qapp, tmp_path):
    ed = open_new(window, qapp)
    src = tmp_path / "v.mp4"
    _video(src, frames=10)
    window.assets.cleaner.paused = True
    try:
        ed.insert_video(src)
        item = [x for x in ed.scene.items_by_id.values() if x.kind == "video"][0]
        assert ed.playable_digest(item) is None                         # não toca o original
        assert "Preparando" in ed.toast_label.text()
    finally:
        window.assets.cleaner.paused = False
    d = item.data_state["asset"]
    assert wait_for(qapp, lambda: window.assets.cleaner.state(d) == "ok", 120)
    assert "Pronto" in ed.toast_label.text()


def test_old_notes_are_sanitized_in_background(window, qapp, tmp_path):
    """Mídia de uma nota de antes da 0.3.0 (sem cópia higienizada): aparece depois de passar pelo leitor."""
    store = window.store
    d = store.import_bytes(_png(50, 50), ".png")
    assert store.clean_info(d) is None
    assert window.assets.image(d) is None                       # ainda não: entrou na fila
    assert wait_for(qapp, lambda: store.clean_info(d) is not None, 60)
    assert store.clean_info(d)[0] == "ok"
    img = window.assets.image(d)
    assert img is not None and img.width() == 50


def test_garbage_keeps_clean_copy_of_used_media(window, qapp, tmp_path):
    ed = open_new(window, qapp)
    src = tmp_path / "a.png"
    src.write_bytes(_png(30, 30))
    ed.insert_image(src)
    ed.save_now()
    item = [x for x in ed.scene.items_by_id.values() if x.kind == "image"][0]
    clean = window.store.clean_info(item.data_state["asset"])[1]
    window.store.collect_garbage(min_age_seconds=0)
    assert window.store.asset_path(clean) is not None


def test_transcription_audio_is_decoded_in_reader(tmp_path):
    import speech
    src = tmp_path / "fala.mov"
    _video(src, frames=25)
    pcm = speech.decode(src)
    assert pcm.dtype.name == "float32" and 14000 < len(pcm) < 18000      # ~1 s a 16 kHz


def test_window_process_does_not_load_decoders(tmp_path):
    """Num processo novo, abrir uma nota com imagem, PDF e vídeo não carrega Pillow, PDFium nem PyAV."""
    img, pdf, vid = tmp_path / "a.jpg", tmp_path / "b.pdf", tmp_path / "c.mp4"
    img.write_bytes(_jpeg_rotated())
    _pdf(pdf)
    _video(vid, frames=10)
    script = textwrap.dedent(f"""
        import sys, time, json
        sys.path.insert(0, {str(ROOT / 'app')!r})
        from pathlib import Path
        from PySide6.QtCore import QSettings
        from main import make_app
        app = make_app([sys.argv[0]])
        QSettings.setDefaultFormat(QSettings.Format.IniFormat)
        QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, {str(tmp_path / 's')!r})
        from window import MainWindow
        w = MainWindow(Path({str(tmp_path / 'data')!r}))
        w.show()
        w.new_note()
        ed = w.editor
        ed.insert_image(Path({str(img)!r}))
        ed.insert_pdf(Path({str(pdf)!r}))
        ed.insert_video(Path({str(vid)!r}))
        end = time.monotonic() + 120
        vids = [x for x in ed.scene.items_by_id.values() if x.kind == "video"]
        while time.monotonic() < end and not (vids and w.assets.cleaner.state(vids[0].data_state["asset"]) == "ok"):
            app.processEvents()
            time.sleep(0.02)
        ed.view.viewport().grab()
        out = {{"loaded": sorted(m for m in ("PIL", "pypdfium2", "av", "pillow_heif") if m in sys.modules),
               "kinds": sorted(x.kind for x in ed.scene.items_by_id.values())}}
        print("RESULT" + json.dumps(out))
        w.editor.dirty = False
        w.close()
    """)
    env = dict(os.environ)
    if sys.platform != "win32":
        env["QT_QPA_PLATFORM"] = "offscreen"
    p = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=240, env=env)
    line = [x for x in p.stdout.splitlines() if x.startswith("RESULT")]
    assert line, p.stdout[-2000:] + p.stderr[-3000:]
    out = json.loads(line[0][6:])
    assert out["kinds"] == ["image", "pdf", "video"]
    assert out["loaded"] == [], out


# ---------------------------------------------------------------------- G12 · Zone.Identifier
def test_zone_strongest():
    import winzone
    internet = "[ZoneTransfer]\nZoneId=3\nHostUrl=https://exemplo.com/a.pdf\n"
    intranet = "[ZoneTransfer]\nZoneId=1\n"
    assert winzone.strongest([None, intranet, internet]) == internet
    assert winzone.strongest([]) is None


@pytest.mark.skipif(sys.platform != "win32", reason="fluxos alternativos (NTFS) só no Windows")
def test_zone_mark_survives_import_and_export(window, qapp, tmp_path, monkeypatch):
    import winzone
    from PySide6.QtWidgets import QFileDialog
    ed = open_new(window, qapp)
    src = tmp_path / "baixado.pdf"
    _pdf(src)
    mark = "[ZoneTransfer]\nZoneId=3\nHostUrl=https://exemplo.com/baixado.pdf\n"
    assert winzone.write_zone(src, mark)
    ed.insert_pdf(src)
    item = [x for x in ed.scene.items_by_id.values() if x.kind == "pdf"][0]
    assert winzone.zone_id(window.store.zone(item.data_state["asset"])) == 3
    dest = tmp_path / "saida.pdf"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(dest), ""))
    ed.save_asset_as(item, "Salvar PDF", "PDF (*.pdf)")
    assert winzone.zone_id(winzone.read_zone(dest)) == 3
    note_pdf = tmp_path / "nota.pdf"
    ed.export_pdf_to(str(note_pdf))
    assert winzone.zone_id(winzone.read_zone(note_pdf)) == 3


def test_pasted_image_bytes_go_through_reader(window, qapp):
    from PySide6.QtCore import QMimeData
    ed = open_new(window, qapp)
    md = QMimeData()
    md.setData("image/png", _png(25, 15))
    ed.insert_mime_image(md)
    item = [x for x in ed.scene.items_by_id.values() if x.kind == "image"][0]
    d = item.data_state["asset"]
    original = window.store.import_bytes(_png(25, 15), ".png")
    assert window.store.clean_info(original) == ("ok", d) and d != original     # 0.6.4: a nota usa a cópia
    assert window.store.clean_info(d)[0] == "self"
    assert window.assets.image(d).width() == 25
