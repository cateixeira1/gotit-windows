"""Got It! para Windows — ponto de entrada.

    GotIt.exe                       abre o app
    GotIt.exe --self-test RELATORIO.json                        confere o pacote (usado pelo instalador);
                                                                o relatório só pode ir para a pasta temporária
    GotIt.exe --sandbox-worker ...                              uso interno: o leitor isolado (sandbox_worker.py)

Só no código-fonte (python app\\main.py), nunca na versão montada (ver hardening.py):
    --data PASTA                    usa outra pasta de dados (testes)
    --demo PASTA [--screen NOME --shot ARQUIVO.png]             biblioteca de demonstração e captura de tela
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import traceback
from pathlib import Path

if getattr(sys, "frozen", False):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import core


def _app_id() -> None:
    # 1.0.0: no pacote da Microsoft Store o Windows já dá ao processo a identidade do pacote (família!GotIt);
    # trocar por outra quebra o fixar na barra de tarefas e no Iniciar (como no Prumo PDF).
    if sys.platform == "win32" and not core.is_packaged():
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(core.APP_USER_MODEL_ID)
        except Exception:
            pass


def make_app(argv):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QGuiApplication, QIcon
    from PySide6.QtWidgets import QApplication
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(argv)
    app.setApplicationName(core.APP_NAME)
    app.setOrganizationName(core.ORG_NAME)
    app.setApplicationVersion(core.APP_VERSION)
    app.setWindowIcon(QIcon(str(core.asset_path("GotIt.ico"))))
    import theme
    theme.apply(app)
    theme.register_fonts()
    return app


def setup_language(app, forced: str | None = None) -> str:
    """Idioma da interface (0.7.0): o escolhido em Ajustes ou, em "Automático", o do Windows. Vem antes de
    qualquer janela (a senha do cofre já aparece no idioma)."""
    from PySide6.QtCore import QSettings
    import i18n
    setting = forced or str(QSettings(core.ORG_NAME, core.SETTINGS_APP).value("uiLanguage", "auto"))
    lang = i18n.set_language(setting)
    i18n.install_hooks()
    i18n.install_qt_translator(app)
    return lang


def self_test(report: str) -> int:
    """Confere se o pacote abre: Qt, fontes, PDF, banco com FTS5, mídia e IA (o que houver)."""
    result = {"version": core.APP_VERSION, "ok": False, "checks": {}}
    try:
        import hardening
        result["checks"]["hardening"] = hardening.status()
        result["checks"]["data_dir"] = str(core.default_data_dir())
        result["checks"]["packaged"] = core.is_packaged()
        app = make_app([sys.argv[0], "-platform", "offscreen"] if sys.platform != "win32" else hardening.qt_argv())
        import tempfile
        import theme
        result["checks"]["fonts"] = theme.register_fonts()
        from store import Store
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp))
            import model
            doc = store.create(model.new_document("Teste"))
            doc["story"] = {"html": "", "text": "indenização"}
            store.save(doc)
            result["checks"]["fts5"] = len(store.search("indenizacao")) == 1
            store.close()
        result["checks"]["vault"] = vault_check()
        import i18n                      # 0.7.0: os catálogos de idioma e as traduções do Qt vieram no pacote
        i18n.set_language("de")
        result["checks"]["qt_translations"] = i18n.install_qt_translator(app)
        result["checks"]["locales"] = {c: len(i18n.load_catalog(c)) for c in i18n.CODES[1:]}
        i18n.set_language("pt")
        import pypdfium2
        result["checks"]["pdfium"] = pypdfium2.version.PDFIUM_INFO.build if hasattr(pypdfium2, "version") else True
        try:
            from PySide6 import QtMultimedia  # noqa: F401
            result["checks"]["multimedia"] = True
        except Exception as e:
            result["checks"]["multimedia"] = f"ausente: {e}"
        try:
            import io
            import docx
            d = docx.Document()
            d.add_paragraph("Got It!")
            buf = io.BytesIO()
            d.save(buf)
            result["checks"]["docx"] = buf.tell() > 1000
        except Exception as e:
            result["checks"]["docx"] = f"erro: {type(e).__name__}"
        import mathink
        import mathsolve
        line = [[(10.0, 0.0), (12.0, 40.0)],                          # 1
                [(30.0, 20.0), (50.0, 20.0)], [(40.0, 10.0), (40.0, 30.0)],   # +
                [(65.0, 1.0), (64.0, 41.0)],                          # 1
                [(80.0, 15.0), (100.0, 15.0)], [(80.0, 25.0), (100.0, 25.0)]]  # =
        result["checks"]["mathink"] = mathink.read(line)[:1]
        result["checks"]["mathsolve"] = mathsolve.answer_text("12+7=") == "19"
        try:
            import handwriting
            result["checks"]["windows_handwriting"] = handwriting.recognizers() or handwriting._state.get("error") or []
        except Exception as e:
            result["checks"]["windows_handwriting"] = f"erro: {type(e).__name__}"
        native = ("litert_lm", "faster_whisper", "av", "winrt.windows.ui.input.inking")
        for name in native:
            try:
                __import__(name)
                result["checks"][name] = True
            except Exception as e:
                result["checks"][name] = f"ausente: {type(e).__name__}"
        try:                             # telemetria do ONNX Runtime (detector de fala da transcrição) desligada
            import speech
            speech.quiet_onnxruntime()
            result["checks"]["onnx_telemetry_off"] = True
        except Exception as e:
            result["checks"]["onnx_telemetry_off"] = f"erro: {type(e).__name__}"
        result["checks"]["sandbox"] = sandbox_check()
        import nuvem                     # 0.7.0: nuvens que Ajustes › Nuvem enxerga (o CI do MSIX compara com e sem pacote)
        result["checks"]["clouds"] = [[name, str(path)] for name, path in nuvem.cloud_folders()]
        result["checks"]["packaged"] = core.is_packaged()
        import safehtml
        result["checks"]["paste_blocks_files"] = safehtml.self_check()
        # As bibliotecas nativas têm que abrir com a busca de DLLs restrita (sem o PATH): se uma delas
        # dependia do PATH, a conferência falha aqui, e não no computador de quem usa.
        hard = result["checks"]["hardening"]
        hard_ok = (not hard.get("release") or sys.platform != "win32"
                   or (hard.get("dll_search_restricted") is True and hard.get("image_load_policy") is True))
        result["ok"] = bool(result["checks"]["fts5"] and hard_ok and result["checks"]["vault"] is True and result["checks"]["paste_blocks_files"]
                            and result["checks"]["sandbox"].get("ok")
                            and all(result["checks"][n] is True for n in native)
                            and result["checks"]["onnx_telemetry_off"] is True
                            and result["checks"]["qt_translations"] is True
                            and all(n > 500 for n in result["checks"]["locales"].values()))
        del app
    except Exception:
        result["error"] = traceback.format_exc()
    Path(report).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if result["ok"] else 1


def vault_check():
    """O cofre (0.4.0): cria, cifra uma nota e uma mídia, tranca, destranca pela senha e pela chave de
    recuperação e confere que o texto não aparece no disco."""
    import tempfile
    import model
    import vault
    from store import Store
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        v, code = vault.Vault.create(folder, "senha de teste")
        store = Store(folder, v)
        doc = store.create(model.new_document("Sigilo"))
        doc["story"] = {"html": "", "text": "segredo profissional"}
        store.save(doc)
        digest = store.import_bytes(b"conteudo da midia " * 100, ".txt")
        ok = len(store.search("segredo")) == 1 and store.asset_bytes(digest).startswith(b"conteudo")
        store.close()
        raw = b"".join(p.read_bytes() for p in folder.rglob("*") if p.is_file())
        if b"segredo" in raw or b"Sigilo" in raw or b"conteudo da midia" in raw:
            return "texto às claras no disco"
        again = vault.Vault.load(vault.Vault.keyfile_in(folder))
        if again.unlock_password("errada") or not again.unlock_password("senha de teste"):
            return "senha"
        third = vault.Vault.load(vault.Vault.keyfile_in(folder))
        if not third.unlock_recovery(code):
            return "chave de recuperação"
        store = Store(folder, third)
        ok = ok and store.load(doc["id"])["title"] == "Sigilo" and len(store.search("segredo")) == 1
        store.close()
        return True if ok else "leitura"


def sandbox_check() -> dict:
    """
    Autoconferência do leitor isolado (0.3.0): abre o leitor, higieniza uma imagem e uma página de PDF e
    confere que, lá dentro, não dá para ler um arquivo do usuário, gravar na pasta dele, usar a rede nem
    criar um processo. No Windows, a versão montada exige o AppContainer.
    """
    import io
    import tempfile

    import sandbox
    import reader
    out: dict = {}
    try:
        out["level"] = sandbox.worker("batch").ensure_started()
        from PySide6.QtCore import QBuffer, QByteArray, QIODevice
        from PySide6.QtGui import QImage
        ba = QByteArray()
        buf = QBuffer(ba)
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        QImage(40, 30, QImage.Format.Format_RGB32).save(buf, "JPG")
        out["image"] = list(reader.clean_image(bytes(ba.data()))[:2])
        import docx                         # .docx de teste, aberto no leitor (0.4.1)
        d = docx.Document()
        d.add_paragraph("Got It!")
        word = io.BytesIO()
        d.save(word)
        head, _ = sandbox.worker("batch").call("docx", {}, [word.getvalue()], timeout=60)
        body = (head.get("model") or {}).get("body") or []
        out["docx"] = bool(body) and body[0].get("c", [[None, ""]])[0][1] == "Got It!"
        import pypdfium2 as pdfium          # só para montar o PDF de teste (o leitor é quem abre)
        doc = pdfium.PdfDocument.new()
        doc.new_page(200, 300)
        pdf = io.BytesIO()
        doc.save(pdf)
        doc.close()
        folder = Path(tempfile.mkdtemp(prefix="gotit-conferencia-"))
        (folder / "teste.pdf").write_bytes(pdf.getvalue())
        r = reader.pdf_render(folder / "teste.pdf", 0, 100, name="batch")
        out["pdf"] = list(r[:2]) if r else None
        secret = folder / "segredo.txt"
        secret.write_text("conferência do isolamento", encoding="utf-8")
        probe = sandbox.probe([str(secret)], str(Path.home()), name="batch")
        out["probe"] = probe
        for p in folder.iterdir():
            p.unlink()
        folder.rmdir()
        blocked = all(v != "ok" for v in probe["read"].values()) and all(
            probe.get(k) != "ok" for k in ("write", "list", "network", "process"))
        required = sys.platform == "win32" and getattr(sys, "frozen", False)
        out["isolated"] = bool(blocked and probe.get("appcontainer") is True)
        out["ok"] = bool(out["image"] == [40, 30] and out["pdf"] and out["docx"] and (out["isolated"] or not required))
    except Exception as exc:
        out["ok"] = False
        out["error"] = repr(exc)
    out["status"] = sandbox.status()
    return out


def _crash_log() -> None:
    """Erros vão para um arquivo (sem console, o Windows não mostra nada e o app podia fechar):
    %LOCALAPPDATA%\\Color Software\\Got It\\logs\\gotit.log. Um erro numa função não fecha o app."""
    import faulthandler
    import threading
    import traceback
    try:
        import core
        folder = core.default_data_dir() / "logs"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "gotit.log"
        if path.exists() and path.stat().st_size > 2_000_000:
            path.replace(folder / "gotit.old.log")
        log = open(path, "a", encoding="utf-8", buffering=1)
    except OSError:
        return
    if sys.stderr is None or getattr(sys, "frozen", False):
        sys.stderr = log
    if sys.stdout is None:
        sys.stdout = log
    faulthandler.enable(log)

    def hook(kind, value, tb):
        import datetime
        log.write(f"\n--- {datetime.datetime.now():%Y-%m-%d %H:%M:%S} ---\n")
        log.write("".join(traceback.format_exception(kind, value, tb)))
        log.flush()
    sys.excepthook = hook
    threading.excepthook = lambda a: hook(a.exc_type, a.exc_value, a.exc_traceback)


def main() -> int:
    import hardening
    hardening.harden_process()          # antes de importar o Qt
    if sys.argv[1:2] == ["--sandbox-worker"]:
        try:
            import sandbox_worker       # leitor isolado: sem Qt, sem a pasta de dados, só o que o Got It! pede
            return sandbox_worker.main(sys.argv[2:])
        except BaseException:
            # Sem janela de erro (ela deixaria o processo parado): o motivo vai para o canal de erros e o
            # processo termina; o Got It! vê a queda e registra o motivo.
            try:
                import sandbox_worker
                sandbox_worker.write_stderr(traceback.format_exc())
            except BaseException:
                pass
            os._exit(70)
    _crash_log()
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--data")
    parser.add_argument("--demo")
    parser.add_argument("--screen")
    parser.add_argument("--shot")
    parser.add_argument("--keep", action="store_true")
    parser.add_argument("--lang")
    parser.add_argument("--self-test")
    parser.add_argument("files", nargs="*")
    args, _unknown = parser.parse_known_args()     # o que não for do Got It! é ignorado (não vai para o Qt)
    if hardening.is_release():
        for opt in hardening.DEV_OPTIONS:
            setattr(args, opt, None)
    if args.self_test:
        if not hardening.report_path_allowed(args.self_test):
            return 2
        return self_test(args.self_test)
    _app_id()
    app = make_app(hardening.qt_argv())
    setup_language(app, args.lang)
    # 0.5.0: envio cifrado do Prumo (e, na 0.5.2, .docx) aberto pelo Windows: com o Got It! já aberto, vai para a
    # janela dele, pelo canal de instance.py (que confere o processo do outro lado)
    files = [os.path.abspath(f) for f in args.files if not f.startswith("-")]
    if not args.demo and not args.screen:
        import instance
        if instance.hand_over(files):
            return 0
    data = args.data
    if args.demo:
        import demo
        data = demo.build(Path(args.demo), keep=args.keep)
    v = None
    import vault
    folder = Path(data) if data else core.default_data_dir()
    if vault.Vault.exists(folder):
        # 0.4.0: com o cofre, nada da biblioteca é lido antes da senha
        try:
            v = vault.Vault.load(vault.Vault.keyfile_in(folder))
        except vault.VaultError as exc:
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.critical(None, core.APP_NAME, str(exc))
            return 1
        import vault_ui
        if vault_ui.UnlockDialog(v).exec() != vault_ui.QDialog.DialogCode.Accepted:
            return 0
    from window import MainWindow
    win = MainWindow(Path(data) if data else None, v)
    if args.screen:
        import demo
        demo.show(win, args.screen, args.shot)
        return app.exec()
    win.show()
    win.start()
    import instance
    from PySide6.QtCore import QTimer
    win._instance_server = instance.start_server(win, lambda paths: QTimer.singleShot(0, lambda: win.handle_external(paths)))
    if files:
        QTimer.singleShot(300, lambda: win.handle_external(files))
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
