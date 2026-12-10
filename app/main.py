"""Got It! para Windows — ponto de entrada.

    GotIt.exe                       abre o app
    GotIt.exe --data PASTA          usa outra pasta de dados (testes)
    GotIt.exe --demo PASTA [--screen NOME --shot ARQUIVO.png]   biblioteca de demonstração e captura de tela
    GotIt.exe --self-test RELATORIO.json                        confere o pacote (usado pelo instalador)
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
    if sys.platform == "win32":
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


def self_test(report: str) -> int:
    """Confere se o pacote abre: Qt, fontes, PDF, banco com FTS5, mídia e IA (o que houver)."""
    result = {"version": core.APP_VERSION, "ok": False, "checks": {}}
    try:
        app = make_app([sys.argv[0], "-platform", "offscreen"] if sys.platform != "win32" else [sys.argv[0]])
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
        for name in ("litert_lm", "faster_whisper", "winrt.windows.ui.input.inking"):
            try:
                __import__(name)
                result["checks"][name] = True
            except Exception as e:
                result["checks"][name] = f"ausente: {type(e).__name__}"
        result["ok"] = bool(result["checks"]["fts5"])
        del app
    except Exception:
        result["error"] = traceback.format_exc()
    Path(report).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if result["ok"] else 1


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
    _crash_log()
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--data")
    parser.add_argument("--demo")
    parser.add_argument("--screen")
    parser.add_argument("--shot")
    parser.add_argument("--keep", action="store_true")
    parser.add_argument("--self-test")
    parser.add_argument("files", nargs="*")
    args, rest = parser.parse_known_args()
    if args.self_test:
        return self_test(args.self_test)
    _app_id()
    app = make_app([sys.argv[0]] + rest)
    data = args.data
    if args.demo:
        import demo
        data = demo.build(Path(args.demo), keep=args.keep)
    files = [str(Path(f).resolve()) for f in args.files if f.lower().endswith((".docx", ".doc"))]
    plain_run = not (args.demo or args.screen or args.data)
    if plain_run and _send_to_running(files):
        return 0                       # o Got It! já estava aberto: ele abre o arquivo
    from window import MainWindow
    win = MainWindow(Path(data) if data else None)
    if args.screen:
        import demo
        demo.show(win, args.screen, args.shot)
        return app.exec()
    win.show()
    win.start()
    if plain_run:
        _listen(win)
    from PySide6.QtCore import QTimer
    for f in files:
        QTimer.singleShot(0, lambda f=f: win.open_docx(f))
    return app.exec()


def _server_name() -> str:
    import getpass
    import hashlib
    try:
        user = getpass.getuser()
    except Exception:
        user = "user"
    return "ColorSoftware.GotIt." + hashlib.sha256(user.encode("utf-8")).hexdigest()[:12]


def _send_to_running(files: list[str]) -> bool:
    """Uma janela só: abrir um .docx com o Got It! já aberto manda o arquivo para ele."""
    from PySide6.QtNetwork import QLocalSocket
    sock = QLocalSocket()
    sock.connectToServer(_server_name())
    if not sock.waitForConnected(400):
        return False
    sock.write(json.dumps(files).encode("utf-8") + b"\n")
    sock.flush()
    sock.waitForBytesWritten(1000)
    sock.disconnectFromServer()
    return True


def _listen(win) -> None:
    from PySide6.QtNetwork import QLocalServer
    QLocalServer.removeServer(_server_name())          # sobra de um Got It! que fechou com erro
    server = QLocalServer(win)
    if not server.listen(_server_name()):
        return

    def incoming():
        sock = server.nextPendingConnection()
        if sock is None:
            return
        buf = bytearray()

        def read():
            buf.extend(bytes(sock.readAll().data()))
            if not buf.endswith(b"\n"):
                return
            try:
                files = json.loads(buf.decode("utf-8"))
            except ValueError:
                files = []
            buf.clear()
            win.showNormal() if win.isMinimized() else None
            win.raise_()
            win.activateWindow()
            for f in files if isinstance(files, list) else []:
                if isinstance(f, str):
                    win.open_docx(f)
        sock.readyRead.connect(read)
        sock.disconnected.connect(sock.deleteLater)
    server.newConnection.connect(incoming)


if __name__ == "__main__":
    sys.exit(main())
