"""
Uma janela só (0.5.0). Quando o Windows abre um envio cifrado do Prumo (.gotitenv) com o Got It! já aberto, o
segundo GotIt.exe entrega o caminho ao primeiro e sai; o primeiro trata o envio (window.handle_external).

Adaptado do Prumo PDF para Windows 1.23.0 (main.py: _server_name, _send_to_running, start_instance_server):
- o nome do canal leva o SID do usuário, e o canal só aceita o mesmo usuário (UserAccessOption);
- cada lado confere o processo do outro (winsec.trusted_peer: o mesmo usuário e o mesmo GotIt.exe);
- a mensagem é JSON com até 64 KB e 500 caminhos absolutos; o resto é descartado.
"""

from __future__ import annotations

import json
import os
import sys
import time

MAX_MESSAGE = 64 * 1024
MAX_PATHS = 500
_MUTEX = None


def server_name() -> str:
    import winsec
    sid = winsec.current_user_sid()
    if sid:
        return f"GotIt-{sid}"
    import getpass
    try:
        user = getpass.getuser()
    except Exception:  # noqa: BLE001
        user = "usuario"
    return f"GotIt-{user}"


def clean_message(msg) -> list[str]:
    """Só caminhos absolutos em texto; qualquer outra coisa recebida pelo canal é descartada."""
    out: list[str] = []
    items = msg.get("open") if isinstance(msg, dict) else None
    if not isinstance(items, list):
        return out
    for p in items:
        if isinstance(p, str) and 0 < len(p) <= 32767 and "\0" not in p and os.path.isabs(p):
            out.append(p)
        if len(out) >= MAX_PATHS:
            break
    return out


def is_primary() -> bool:
    """No Windows, só o primeiro processo do usuário consegue o marcador."""
    global _MUTEX
    if sys.platform != "win32":
        return True
    try:
        import ctypes
        _MUTEX = ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\" + server_name())
        return ctypes.windll.kernel32.GetLastError() != 183   # ERROR_ALREADY_EXISTS
    except Exception:  # noqa: BLE001
        return True


def send_to_running(paths: list[str], timeout_ms: int = 400) -> bool:
    """Se o Got It! já está aberto, entrega os caminhos para ele e devolve True."""
    from PySide6.QtNetwork import QLocalSocket

    import winsec
    sock = QLocalSocket()
    sock.connectToServer(server_name())
    if not sock.waitForConnected(timeout_ms):
        return False
    if not winsec.trusted_peer(int(sock.socketDescriptor()), peer_is_server=True):
        sock.abort()                    # outro programa criou um canal com este nome: nada é entregue a ele
        return False
    sock.write(json.dumps({"open": list(paths)}).encode("utf-8") + b"\n")
    sock.flush()
    written = sock.waitForBytesWritten(2000) or sock.bytesToWrite() == 0
    reply = bytearray()
    for _ in range(8):
        if sock.waitForReadyRead(200):
            reply.extend(bytes(sock.readAll()))
            if b"\n" in reply:
                break
        elif sock.state() != QLocalSocket.LocalSocketState.ConnectedState:
            break
    sock.disconnectFromServer()
    if sock.state() != QLocalSocket.LocalSocketState.UnconnectedState:
        sock.waitForDisconnected(500)
    return reply.strip() == b"ok" or written


def hand_over(paths: list[str]) -> bool:
    """Antes de abrir a janela: True se outro Got It! já recebeu os caminhos (este processo deve sair)."""
    if send_to_running(paths):
        return True
    if not is_primary():
        for _ in range(30):              # outro Got It! acabou de abrir: espera a janela dele
            time.sleep(0.2)
            if send_to_running(paths):
                return True
    return False


def start_server(window, handler):
    """Recebe os caminhos que outro GotIt.exe entregar e chama handler(lista de caminhos)."""
    from PySide6.QtNetwork import QLocalServer

    import winsec
    server = QLocalServer(window)
    server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
    if not server.listen(server_name()) and sys.platform != "win32":
        QLocalServer.removeServer(server_name())
        server.listen(server_name())

    def on_connection():
        while server.hasPendingConnections():
            conn = server.nextPendingConnection()
            if not winsec.trusted_peer(int(conn.socketDescriptor()), peer_is_server=False):
                conn.abort()
                conn.deleteLater()
                continue
            buf = bytearray(bytes(conn.readAll()))
            end = time.monotonic() + 2.0
            while not buf.endswith(b"\n") and time.monotonic() < end and len(buf) <= MAX_MESSAGE:
                if conn.waitForReadyRead(100):
                    buf.extend(bytes(conn.readAll()))
            if len(buf) > MAX_MESSAGE:
                conn.abort()
                conn.deleteLater()
                continue
            try:
                paths = clean_message(json.loads(bytes(buf).decode("utf-8").strip() or "{}"))
            except ValueError:
                paths = []
            if buf.endswith(b"\n"):
                conn.write(b"ok\n")
                conn.flush()
                conn.waitForBytesWritten(1000)
            conn.disconnected.connect(conn.deleteLater)
            handler(paths)
    server.newConnection.connect(on_connection)
    return server
