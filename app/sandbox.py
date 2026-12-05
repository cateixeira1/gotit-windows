"""
Leitor isolado (0.3.0, etapa 2 do plano de segurança): tudo que interpreta um arquivo recebido (imagem,
PDF, áudio, vídeo) roda num processo separado. Adaptado do leitor isolado do Prumo PDF 1.18.0.

O Got It! (este processo) não abre o arquivo no Pillow, no PDFium nem no FFmpeg. Ele entrega os bytes (ou
uma cópia na pasta de troca) ao leitor isolado (sandbox_worker), que devolve só dados simples: imagens
regravadas em PNG/JPEG, páginas desenhadas (pixels crus), texto, números, áudio e vídeo reconvertidos. No
Windows o leitor roda num AppContainer sem capacidades, preso num Job Object (winsandbox): se um arquivo
montado para explorar uma falha de um decodificador tomar conta do leitor, ele fica sem acesso às notas,
aos arquivos do usuário e à rede, e não consegue criar processos.

Há dois leitores: "view" atende a janela (páginas de PDF) e "batch" o trabalho em segundo plano
(importação, conversão de vídeo, áudio da transcrição). Assim uma conversão longa não trava a tela.

Falha controlada: se o leitor cair, estourar a memória ou passar do tempo, a chamada levanta
SandboxCrashed ou SandboxTimeout, o processo é encerrado e o próximo pedido abre outro leitor.
"""

from __future__ import annotations

import hashlib
import os
import sys
import threading
import time
from pathlib import Path

import sandbox_proto as proto

GB = 1024 ** 3
MB = 1024 ** 2
MAX_DOC = 1536 * MB                   # maior arquivo entregue ao leitor
MAX_RESPONSE = 1536 * MB              # maior resposta aceita (uma página enorme desenhada)
START_TIMEOUT = 45.0                  # o .exe instalado abre o leitor em ~1 s; o primeiro, com antivírus, demora mais
# Se o AppContainer não abrir: processo separado comum, ainda no Job Object e com as mitigações, mas sem o
# isolamento de arquivos e rede. (O token de baixa integridade, previsto como plano B, não abriu o leitor
# no Windows do CI e foi retirado.)
LEVELS_WINDOWS = ("appcontainer", "process")


class SandboxError(Exception):
    """O leitor isolado recusou o pedido (arquivo inválido, senha errada etc.)."""

    def __init__(self, message: str, kind: str = "error"):
        super().__init__(message)
        self.kind = kind


class SandboxCrashed(SandboxError):
    """O leitor isolado caiu durante o pedido (falha no PDFium, memória esgotada)."""

    def __init__(self, message: str = "O leitor isolado parou durante a leitura deste arquivo."):
        super().__init__(message, "crashed")


class SandboxTimeout(SandboxError):
    """O pedido passou do tempo e o leitor isolado foi encerrado."""

    def __init__(self, message: str = "A leitura deste arquivo passou do tempo e foi interrompida."):
        super().__init__(message, "timeout")


UNSAFE_MESSAGE = "Este arquivo não pôde ser aberto com segurança."
MEMORY_MESSAGE = "Memória insuficiente para ler este arquivo."
TOO_BIG_MESSAGE = "Arquivo grande demais para abrir."
UNAVAILABLE_MESSAGE = "Não foi possível iniciar o leitor isolado."
BAD_ANSWER = "resposta inválida do leitor isolado"


def worker_argv(flag: str = "--sandbox-worker") -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, flag]
    # Desenvolvimento: o Python de verdade, não o python.exe do ambiente virtual (no Windows ele abre o
    # Python de verdade como um segundo processo, e o leitor isolado não pode criar processos).
    exe = getattr(sys, "_base_executable", None) or sys.executable
    if sys.platform == "win32":
        # pythonw.exe (sem console): um programa de console precisa do conhost.exe, um segundo processo que o
        # Job Object do leitor (um processo só) não deixa abrir. O GotIt.exe montado já é sem console.
        w = Path(exe).with_name("pythonw.exe")
        if w.is_file():
            exe = str(w)
    paths = [str(Path(__file__).resolve().parent)] + [p for p in sys.path if p and os.path.isdir(p)]
    code = f"import sys; sys.path[:0] = {paths!r}; import main; sys.exit(main.main())"
    return [exe, "-I", "-c", code, flag]


def read_dirs() -> list[str]:
    """Pastas que o leitor isolado precisa ler: o programa (e, no desenvolvimento, o Python e as bibliotecas)."""
    if getattr(sys, "frozen", False):
        return [str(Path(sys.executable).resolve().parent)]
    import site
    root = Path(__file__).resolve().parent.parent
    dirs = {str(Path(__file__).resolve().parent), sys.base_prefix, sys.prefix}
    dirs.add(str(root / "assets"))
    try:
        dirs.update(site.getsitepackages())
    except Exception:  # noqa: BLE001
        pass
    return sorted(d for d in dirs if os.path.isdir(d))


def memory_limit() -> int:
    """Memória máxima de cada leitor: um quarto da memória do computador, entre 1 GB e 4 GB."""
    total = _total_ram()
    if not total:
        return 2 * GB
    return int(min(4 * GB, max(1 * GB, total // 4)))


def _total_ram() -> int:
    try:
        if sys.platform == "win32":
            import ctypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            m = MEMORYSTATUSEX()
            m.dwLength = ctypes.sizeof(m)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return int(m.ullTotalPhys)
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except Exception:  # noqa: BLE001
        return 0


def exchange_dir(level: str | None) -> Path:
    """
    Pasta de troca: onde o Got It! põe a cópia de um áudio ou vídeo para o leitor ler (eles podem ter
    gigabytes, grandes demais para o canal) e onde o leitor grava o arquivo reconvertido. No AppContainer
    é a pasta temporária do próprio leitor, a única que ele lê e grava; o Got It! (o usuário) também
    tem acesso a ela.
    """
    if sys.platform == "win32" and level == "appcontainer":
        import winsandbox
        base = Path(winsandbox.container().temp)
    else:
        import tempfile
        base = Path(tempfile.gettempdir())
    d = base / EXCHANGE
    d.mkdir(exist_ok=True)
    return d


EXCHANGE = "gotit-troca"


class _PosixProcess:
    """Desenvolvimento fora do Windows: processo comum, só para os mesmos testes rodarem."""

    level = "process"

    def __init__(self, argv):
        import subprocess
        r1, w1 = os.pipe()
        r2, w2 = os.pipe()
        r3, w3 = os.pipe()
        self._p = subprocess.Popen(argv + [str(r1), str(w2), "process"], pass_fds=(r1, w2),
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=w3,
                                   close_fds=True)
        for fd in (r1, w2, w3):
            os.close(fd)
        self.pid = self._p.pid
        self.stdin = open(w1, "wb", buffering=1 << 16)
        self.stdout = open(r2, "rb", buffering=0)
        self.stderr = open(r3, "rb", buffering=0)

    def kill(self):
        try:
            self._p.kill()
        except Exception:  # noqa: BLE001
            pass

    def alive(self):
        return self._p.poll() is None

    def wait(self, timeout_s=None):
        try:
            return self._p.wait(timeout_s)
        except Exception:  # noqa: BLE001
            return None

    def close(self):
        self.kill()
        for f in (self.stdin, self.stdout, self.stderr):
            try:
                f.close()
            except Exception:  # noqa: BLE001
                pass
        self.wait(5)


class Worker:
    """Um leitor isolado, iniciado sob demanda e reiniciado depois de uma falha. Um pedido por vez."""

    def __init__(self, name: str, memory: int | None = None):
        self.name = name
        self.memory = memory
        self._lock = threading.RLock()
        self._proc = None
        self._levels = list(LEVELS_WINDOWS) if sys.platform == "win32" else ["process"]
        self.level: str | None = None
        self.start_errors: list[str] = []
        self.starts = 0
        self.crashes = 0
        self._stderr_tail = bytearray()
        self._killed_by_timer = False
        self.last_failure = ""

    # --- processo ---------------------------------------------------------

    def _spawn(self, level: str):
        argv = worker_argv()
        if sys.platform == "win32":
            import winsandbox
            return winsandbox.spawn(argv, self.memory or memory_limit(), level)
        return _PosixProcess(argv)

    def _drain(self, proc):
        def run():
            try:
                while True:
                    chunk = proc.stderr.read(4096)
                    if not chunk:
                        return
                    self._stderr_tail += chunk
                    del self._stderr_tail[:-16384]
            except Exception:  # noqa: BLE001
                return
        threading.Thread(target=run, name=f"sandbox-{self.name}-stderr", daemon=True).start()

    def _start(self):
        granted = False
        while self._levels:
            level = self._levels[0]
            try:
                proc = self._spawn(level)
            except Exception as exc:  # noqa: BLE001
                self.start_errors.append(f"{level}: {exc!r}")
                if level == "appcontainer" and not granted and _grant_own_folder():
                    granted = True        # tenta de novo, agora com a pasta do programa liberada para leitura
                    continue
                self._levels.pop(0)
                continue
            self._stderr_tail = bytearray()
            self._drain(proc)
            self._proc = proc
            try:
                head, _ = self._roundtrip({"op": "ping"}, [], START_TIMEOUT)
                if head.get("ok") and head.get("level") == proc.level:
                    self.level = proc.level
                    self.starts += 1
                    return
                raise SandboxError(BAD_ANSWER, "protocol")
            except Exception as exc:  # noqa: BLE001
                tail = bytes(self._stderr_tail[-600:]).decode("utf-8", "replace").strip()
                self.start_errors.append(f"{level}: {exc!r} {tail}".strip())
                self._discard()
                if level == "appcontainer" and not granted and _grant_own_folder():
                    granted = True        # tenta de novo, agora com a pasta do programa liberada para leitura
                    continue
                self._levels.pop(0)
        err = SandboxError(UNAVAILABLE_MESSAGE, "unavailable")
        err.detail = " | ".join(self.start_errors[-3:])
        raise err

    def _discard(self):
        proc, self._proc = self._proc, None
        if proc is not None:
            proc.close()

    def stop(self):
        with self._lock:
            self._discard()

    def ensure_started(self) -> str:
        with self._lock:
            if self._proc is None or not self._proc.alive():
                self._discard()
                self._start()
            return self.level

    @property
    def pid(self) -> int | None:
        return self._proc.pid if self._proc is not None else None

    # --- pedidos ----------------------------------------------------------

    def _roundtrip(self, header: dict, blobs, timeout: float, on_progress=None):
        """Envia um pedido e espera a resposta. Avisos de andamento renovam o prazo (operações longas)."""
        proc = self._proc
        self._killed_by_timer = False
        state = {"timer": None}

        def expire():
            self._killed_by_timer = True
            proc.kill()

        def arm():
            if state["timer"] is not None:
                state["timer"].cancel()
            state["timer"] = threading.Timer(timeout, expire)
            state["timer"].daemon = True
            state["timer"].start()
        arm()
        header = dict(header, deadline=timeout)
        try:
            proto.send(proc.stdin, header, blobs)
            while True:
                head, out = proto.recv(proc.stdout, MAX_RESPONSE)
                if set(head) != {"progress"}:
                    return head, out
                arm()
                p = head["progress"]
                if on_progress is not None and isinstance(p, list) and len(p) == 3 \
                        and all(isinstance(x, int) and not isinstance(x, bool) for x in p[:2]) \
                        and isinstance(p[2], (str, type(None))):
                    try:
                        if p[2] is None:
                            on_progress(p[0], p[1])
                        else:
                            on_progress(p[0], p[1], p[2])
                    except Exception:  # noqa: BLE001
                        pass
        except (OSError, EOFError, ValueError, proto.ProtocolError):
            timed_out = self._killed_by_timer
            self._discard()
            time.sleep(0.05)                  # o restante do canal de erros chega
            self.crashes += 1
            self.last_failure = (f"{header.get('op')}: " +
                                 bytes(self._stderr_tail[-3000:]).decode("utf-8", "replace").strip())
            raise SandboxTimeout() if timed_out else SandboxCrashed()
        finally:
            if state["timer"] is not None:
                state["timer"].cancel()

    def call(self, op: str, args: dict | None = None, blobs=(), timeout: float = 60.0, doc: Doc | None = None,
             on_progress=None):
        """Pede `op` ao leitor. Devolve (cabeçalho, blocos). Levanta SandboxError e derivados."""
        header = {"op": op, "args": args or {}}
        if doc is not None and doc.key in _unsafe:
            raise _unsafe[doc.key]()
        with self._lock:
            for attempt in (0, 1):
                if self._proc is None or not self._proc.alive():
                    self._discard()
                    self._start()
                if doc is not None:
                    header["doc"] = doc.key
                try:
                    head, out = self._roundtrip(header, list(blobs), timeout, on_progress)
                    if head.get("need_doc") and doc is not None and attempt == 0:
                        data = doc.data()
                        lh, _ = self._roundtrip({"op": "load", "args": {"key": doc.key}}, [data], timeout)
                except (SandboxCrashed, SandboxTimeout) as exc:
                    if doc is not None:     # o mesmo arquivo não volta a derrubar o leitor nesta sessão
                        _unsafe[doc.key] = type(exc)
                    raise
                if head.get("need_doc") and doc is not None and attempt == 0:
                    if not lh.get("ok"):
                        raise SandboxError(MEMORY_MESSAGE if lh.get("error") == "memory" else BAD_ANSWER,
                                           str(lh.get("error") or "error"))
                    continue
                if not head.get("ok"):
                    kind = str(head.get("error") or "error")
                    if kind == "memory":
                        raise SandboxError(MEMORY_MESSAGE, kind)
                    raise SandboxError(str(head.get("message") or BAD_ANSWER), kind)
                return head, out
        raise SandboxError(BAD_ANSWER, "protocol")


def _grant_own_folder() -> bool:
    """
    Programa fora de Arquivos de Programas (cópia portátil, pasta de testes): libera a pasta do Got It! para
    leitura pelo AppContainer do leitor. Em Arquivos de Programas a leitura já é liberada pelo Windows.
    Só na versão montada: no desenvolvimento, as pastas do Python são liberadas à parte (tools\\sandbox_grant.py).
    """
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return False
    try:
        import winsandbox
        for d in read_dirs():
            winsandbox.grant_read(d)
        return True
    except Exception:  # noqa: BLE001
        return False


class Doc:
    """Um documento para o leitor isolado: a chave identifica a versão; os bytes só saem quando ele pede."""

    def __init__(self, source):
        if isinstance(source, (bytes, bytearray, memoryview)):
            self._bytes = bytes(source)
            self.key = "b:" + hashlib.sha256(self._bytes).hexdigest()
            self.path = None
        else:
            p = Path(source)
            st = p.stat()
            self._bytes = None
            self.path = p
            self.key = f"f:{os.path.abspath(p)}|{st.st_size}|{st.st_mtime_ns}"

    @classmethod
    def lazy(cls, key: str, loader, size: int) -> "Doc":
        """Documento identificado por `key` cujos bytes só são lidos (por `loader`) quando o leitor pede:
        uma mídia do cofre, decifrada na memória."""
        d = cls.__new__(cls)
        d._bytes, d.path, d.key, d._loader, d._size = None, None, key, loader, size
        return d

    def data(self) -> bytes:
        if getattr(self, "_loader", None) is not None:
            if self._size > MAX_DOC:
                raise SandboxError(TOO_BIG_MESSAGE, "too_big")
            return self._loader()
        if self._bytes is not None:
            return self._bytes
        size = self.path.stat().st_size
        if size > MAX_DOC:
            raise SandboxError(TOO_BIG_MESSAGE, "too_big")
        return self.path.read_bytes()


def as_doc(source) -> Doc:
    return source if isinstance(source, Doc) else Doc(source)


_workers: dict[str, Worker] = {}
_unsafe: dict[str, type] = {}          # documentos que derrubaram o leitor ou passaram do tempo


def is_unsafe(source) -> bool:
    try:
        return as_doc(source).key in _unsafe
    except OSError:
        return False
_workers_lock = threading.Lock()


def serialized(w: Worker):
    """Segura o leitor durante vários passos (cópia na pasta de troca + pedido): ninguém o troca no meio."""
    return w._lock


def worker(name: str = "view") -> Worker:
    with _workers_lock:
        w = _workers.get(name)
        if w is None:
            w = _workers[name] = Worker(name)
        return w


def shutdown() -> None:
    with _workers_lock:
        ws = list(_workers.values())
    for w in ws:
        w.stop()


def prestart(name: str = "view") -> None:
    """Abre o leitor em segundo plano, para o primeiro PDF não esperar o processo subir."""
    def run():
        try:
            worker(name).ensure_started()
        except Exception:  # noqa: BLE001
            pass
    threading.Thread(target=run, name=f"sandbox-{name}-prestart", daemon=True).start()


def status() -> dict:
    out = {}
    for name, w in list(_workers.items()):
        out[name] = {"level": w.level, "starts": w.starts, "crashes": w.crashes, "errors": w.start_errors[-3:],
                     "last_failure": w.last_failure[-3000:]}
    return out


import atexit  # noqa: E402

atexit.register(shutdown)


def probe(paths_to_read: list[str], dir_to_write: str, host: str = "1.1.1.1", port: int = 443,
          name: str = "probe") -> dict:
    """Testes e autoconferência: o leitor tenta ler arquivos do usuário, gravar na pasta dele, usar a rede e criar um processo."""
    head, _ = worker(name).call("probe", {"read": list(paths_to_read), "write_dir": dir_to_write,
                                          "host": host, "port": int(port)}, timeout=60)
    head.pop("ok", None)
    return head


def wait_until(pred, timeout: float = 10.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.05)
    return pred()
