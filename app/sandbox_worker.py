"""
O leitor isolado (GotIt.exe --sandbox-worker): lê imagens, PDFs, áudios e vídeos a pedido do Got It!.

Roda sem Qt. Recebe os bytes do arquivo pelo canal, ou o nome de uma cópia na pasta de troca (áudio e
vídeo, que podem ter gigabytes), e responde com dados simples (sandbox_proto):
- imagem: os pixels crus, já de pé (EXIF) e em sRGB (o Got It! grava o PNG/JPEG ele mesmo);
- PDF: número e tamanho das páginas, página desenhada em pixels crus, texto;
- áudio e vídeo: duração, capa (pixels crus), uma cópia reconvertida (AAC; H.264 + AAC) e o áudio em 16 kHz
  para a transcrição.
Nada do arquivo original chega aos decodificadores da janela.
"""

from __future__ import annotations

import io
import os
import re
import sys
import tempfile
import time
from collections import OrderedDict

import sandbox_proto as proto

DOC_BUDGET = 768 * 1024 * 1024
MAX_DOCS = 4
MAX_OPEN = 2
MAX_IMAGE_PIXELS = 100_000_000           # o mesmo limite da importação (assets.MAX_IMAGE_PIXELS)
MAX_RENDER_PIXELS = 24_000_000
MAX_PDF_SIZES = 5000
MAX_PCM_SECONDS = 6 * 3600               # transcrição: até 6 horas de áudio
VIDEO_MAX_SIDE = 1920                    # vídeo reconvertido: até Full HD
EXCHANGE = "gotit-troca"
SAFE_NAME = re.compile(r"^[A-Za-z0-9_-][A-Za-z0-9_.-]{0,95}$")


class NeedDoc(Exception):
    pass


class State:
    def __init__(self, level: str):
        self.level = level
        self.docs: OrderedDict[str, bytes] = OrderedDict()
        self.open: OrderedDict[str, object] = OrderedDict()
        self.emit = lambda head: None

    def data(self, key: str | None) -> bytes:
        if not key or key not in self.docs:
            raise NeedDoc()
        self.docs.move_to_end(key)
        return self.docs[key]

    def load(self, key: str, data: bytes) -> None:
        self.drop(key)
        self.docs[key] = data
        while len(self.docs) > MAX_DOCS or (len(self.docs) > 1 and sum(map(len, self.docs.values())) > DOC_BUDGET):
            self.drop(next(iter(self.docs)))

    def drop(self, key: str) -> None:
        pdf = self.open.pop(key, None)
        if pdf is not None:
            try:
                pdf.close()
            except Exception:  # noqa: BLE001
                pass
        self.docs.pop(key, None)

    def pdf(self, key: str):
        pdf = self.open.get(key)
        if pdf is not None:
            self.open.move_to_end(key)
            return pdf
        import pypdfium2 as pdfium
        pdf = pdfium.PdfDocument(self.data(key))
        self.open[key] = pdf
        while len(self.open) > MAX_OPEN:
            k = next(iter(self.open))
            old = self.open.pop(k)
            try:
                old.close()
            except Exception:  # noqa: BLE001
                pass
        return pdf

    def cleanup(self) -> None:
        for k in list(self.docs):
            self.drop(k)


def exchange_path(name) -> str:
    """Um arquivo da pasta de troca, só pelo nome (nada de caminhos vindos de fora)."""
    if not isinstance(name, str) or not SAFE_NAME.match(name) or ".." in name:
        raise ValueError("nome de arquivo inválido")
    return os.path.join(tempfile.gettempdir(), EXCHANGE, name)


def _troca_key(a) -> bytes | None:
    """Chave de uso único da troca cifrada (0.5.3, GW-2), mandada pela janela no pedido."""
    k = a.get("key")
    if k is None:
        return None
    if not isinstance(k, str) or len(k) != 64:
        raise ValueError("chave da troca inválida")
    return bytes.fromhex(k)


def exchange_input(a):
    """O arquivo de entrada da troca: decifrado aos pedaços na memória (objeto de arquivo para o PyAV), ou o
    caminho, quando a janela não mandou chave (testes antigos)."""
    path = exchange_path(a.get("name"))
    key = _troca_key(a)
    if key is None:
        return path
    import trocacifra
    return trocacifra.Reader(path, key)


def _close(f) -> None:
    """Fecha o arquivo da troca cifrada (no Windows, um arquivo aberto não pode ser apagado pela janela)."""
    if not isinstance(f, str):
        try:
            f.close()
        except Exception:  # noqa: BLE001
            pass


def exchange_output(a):
    path = exchange_path(a.get("out"))
    key = _troca_key(a)
    if key is None:
        return path
    import trocacifra
    return trocacifra.Writer(path, key)


# --- Operações -------------------------------------------------------------------------------------

def op_ping(st, h, a, blobs):
    return {"level": st.level, "pid": os.getpid(), "platform": sys.platform}, []


def op_load(st, h, a, blobs):
    if len(blobs) != 1:
        raise ValueError("load sem documento")
    st.load(str(a["key"]), bytes(blobs[0]))
    return {}, []


def op_drop(st, h, a, blobs):
    st.drop(str(a["key"]))
    return {}, []


# imagens ---------------------------------------------------------------------------------------

def _register_heif() -> None:
    try:
        import pillow_heif
        pillow_heif.register_heif_opener()
    except Exception:  # noqa: BLE001
        pass


def _to_srgb(im):
    """Fotos com perfil de cor (iPhone, câmeras): convertidas para sRGB, para as cores não mudarem."""
    icc = im.info.get("icc_profile")
    if not icc:
        return im
    try:
        from PIL import ImageCms
        src = ImageCms.ImageCmsProfile(io.BytesIO(icc))
        dst = ImageCms.createProfile("sRGB")
        mode = "RGBA" if im.mode in ("RGBA", "LA", "PA") else "RGB"
        if im.mode not in ("RGB", "RGBA", "CMYK", "L"):
            im = im.convert(mode)
        return ImageCms.profileToProfile(im, src, dst, outputMode=mode)
    except Exception:  # noqa: BLE001
        return im


def op_image(st, h, a, blobs):
    """
    Uma imagem recebida → só os pixels (RGBA ou RGB), já de pé (EXIF) e em sRGB. O Got It! grava o PNG ou
    JPEG ele mesmo, a partir desses pixels: a janela nunca decodifica um arquivo que veio deste processo.
    """
    from PIL import Image, ImageOps
    if len(blobs) != 1:
        raise ValueError("imagem ausente")
    _register_heif()
    with Image.open(io.BytesIO(blobs[0])) as im:
        if im.width * im.height > MAX_IMAGE_PIXELS:
            raise ValueError("imagem grande demais")
        im.seek(0)                                   # GIF/WebP animado: o primeiro quadro, como o Qt mostrava
        im = ImageOps.exif_transpose(im)
        alpha = im.mode in ("RGBA", "LA", "PA") or (im.mode == "P" and "transparency" in im.info)
        im = _to_srgb(im)
        mode = "RGBA" if alpha else "RGB"
        im = im.convert(mode)
        return {"width": im.width, "height": im.height, "mode": mode}, [im.tobytes("raw", mode)]


# PDF -------------------------------------------------------------------------------------------

def op_pdf_info(st, h, a, blobs):
    pdf = st.pdf(h.get("doc"))
    n = len(pdf)
    sizes = []
    for i in range(min(n, MAX_PDF_SIZES)):
        w, hh = pdf.get_page_size(i)
        sizes.append([float(w), float(hh)])
    return {"count": n, "sizes": sizes}, []


def op_pdf_render(st, h, a, blobs):
    pdf = st.pdf(h.get("doc"))
    index = int(a["page"])
    if not 0 <= index < len(pdf):
        return {"missing": True}, []
    page = pdf[index]
    try:
        w, hh = page.get_size()
        scale = int(a["px"]) / max(1.0, w)
        scale = min(scale, (MAX_RENDER_PIXELS / max(1.0, w * hh)) ** 0.5)
        bitmap = page.render(scale=scale, draw_annots=True, rev_byteorder=True)   # RGB, não BGR
        pil = bitmap.to_pil().convert("RGB")
    finally:
        page.close()
    return {"width": pil.width, "height": pil.height}, [pil.tobytes("raw", "RGB")]


def op_pdf_text(st, h, a, blobs):
    pdf = st.pdf(h.get("doc"))
    parts = []
    for i in range(min(len(pdf), int(a.get("limit") or 50))):
        page = pdf[i]
        tp = page.get_textpage()
        parts.append(tp.get_text_range())
        tp.close()
        page.close()
    return {"text": "\n".join(parts)}, []


# áudio e vídeo -----------------------------------------------------------------------------------

def _rotation(frame) -> int:
    """Giro de exibição do vídeo (celular em pé), em graus no sentido horário: 0, 90, 180 ou 270."""
    try:
        r = int(round(getattr(frame, "rotation", 0) or 0))
    except Exception:  # noqa: BLE001
        return 0
    theta = (-r) % 360                     # como o ffmpeg (autorotate): o contrário do ângulo anti-horário
    return min((0, 90, 180, 270), key=lambda x: min(abs(theta - x), 360 - abs(theta - x)))


def _duration(container) -> float:
    if container.duration:
        return container.duration / 1_000_000
    best = 0.0
    for s in container.streams:
        if s.duration and s.time_base:
            best = max(best, float(s.duration * s.time_base))
    return best


def op_media_info(st, h, a, blobs):
    """Duração e, para vídeo, a capa (primeiro quadro, de pé, até 960 px) em pixels RGB."""
    import av
    src = exchange_input(a)
    try:
        return _media_info(av, src, a)
    finally:
        _close(src)


def _media_info(av, src, a):
    out = []
    with av.open(src) as c:
        video = next((s for s in c.streams if s.type == "video"), None)
        audio = next((s for s in c.streams if s.type == "audio"), None)
        info = {"duration": _duration(c), "video": video is not None, "audio": audio is not None}
        if video is not None and a.get("frame"):
            for frame in c.decode(video):
                im = frame.to_image()
                rot = _rotation(frame)
                if rot:
                    im = im.rotate(-rot, expand=True)
                im.thumbnail((960, 960))
                out.append(im.convert("RGB").tobytes("raw", "RGB"))
                info["width"], info["height"] = im.width, im.height
                break
    return info, out


def _even(x: float) -> int:
    return max(2, int(round(x / 2)) * 2)


def _video_graph(stream, first, rot: int, max_side: int = VIDEO_MAX_SIDE):
    import av.filter
    w, hh = first.width, first.height
    if rot in (90, 270):
        w, hh = hh, w
    scale = min(1.0, max_side / max(w, hh))
    ow, oh = _even(w * scale), _even(hh * scale)
    g = av.filter.Graph()
    src = g.add_buffer(template=stream)
    nodes = [src]
    if rot == 90:
        nodes.append(g.add("transpose", "clock"))
    elif rot == 270:
        nodes.append(g.add("transpose", "cclock"))
    elif rot == 180:
        nodes.append(g.add("hflip"))
        nodes.append(g.add("vflip"))
    nodes.append(g.add("scale", f"{ow}:{oh}"))
    nodes.append(g.add("format", "yuv420p"))
    nodes.append(g.add("buffersink"))
    for x, y in zip(nodes, nodes[1:]):
        x.link_to(y)
    g.configure()
    return g, ow, oh


def op_media_clean(st, h, a, blobs):
    """
    Uma cópia nova do áudio ou do vídeo, reconvertida do zero: vídeo H.264 (até Full HD) + AAC em MP4,
    áudio AAC em M4A. É ela que a janela toca; o original fica guardado e só sai em "Exportar".
    """
    import av
    src = exchange_input(a)
    try:
        dst = exchange_output(a)
        try:
            return _media_clean(st, av, src, dst, a)
        finally:
            _close(dst)
    finally:
        _close(src)


def _media_clean(st, av, src, dst, a):
    want_video = a.get("kind") == "video"
    # 0.6.4 ("Reduzir vídeo", como no iPhone): lado maior e qualidade pedidos, dentro de limites
    try:
        max_side = min(VIDEO_MAX_SIDE, max(320, int(a.get("max_side") or VIDEO_MAX_SIDE)))
        crf = str(min(32, max(18, int(a.get("crf") or 23))))
    except (TypeError, ValueError):
        max_side, crf = VIDEO_MAX_SIDE, "23"
    last = time.monotonic()
    with av.open(src) as inp:
        vin = next((s for s in inp.streams if s.type == "video"), None) if want_video else None
        ain = next((s for s in inp.streams if s.type == "audio"), None)
        if vin is None and ain is None:
            raise ValueError("sem áudio nem vídeo")
        total = _duration(inp) or 0.0
        streams = [s for s in (vin, ain) if s is not None]
        with av.open(dst, "w", format="mp4") as out:
            vout = aout = graph = None
            resampler = None
            if ain is not None:
                aout = out.add_stream("aac", rate=48000)
                aout.layout = "stereo"
                aout.bit_rate = 160_000
                resampler = av.AudioResampler(format="fltp", layout="stereo", rate=48000)
            done_s = 0.0
            for packet in inp.demux(*streams):
                for frame in packet.decode():
                    if packet.stream is vin:
                        if graph is None:
                            graph, ow, oh = _video_graph(vin, frame, _rotation(frame), max_side)
                            rate = vin.average_rate or vin.guessed_rate or 30
                            vout = out.add_stream("libx264", rate=rate)
                            vout.width, vout.height, vout.pix_fmt = ow, oh, "yuv420p"
                            vout.options = {"crf": crf, "preset": "veryfast"}
                            vout.codec_context.time_base = vin.time_base
                        graph.push(frame)
                        while True:
                            try:
                                f = graph.pull()
                            except (av.error.BlockingIOError, av.error.EOFError):
                                break
                            f.pict_type = av.video.frame.PictureType.NONE
                            out.mux(vout.encode(f))
                        if frame.time is not None:
                            done_s = max(done_s, float(frame.time))
                    else:
                        frame.pts = None
                        for f in resampler.resample(frame):
                            out.mux(aout.encode(f))
                        if frame.time is not None and vin is None:
                            done_s = max(done_s, float(frame.time))
                if time.monotonic() - last > 2:
                    last = time.monotonic()
                    st.emit({"progress": [int(min(done_s, total)), int(total or 1), None]})
            if graph is not None:
                graph.push(None)
                while True:
                    try:
                        f = graph.pull()
                    except (av.error.BlockingIOError, av.error.EOFError):
                        break
                    out.mux(vout.encode(f))
                out.mux(vout.encode(None))
            if aout is not None:
                for f in resampler.resample(None):
                    out.mux(aout.encode(f))
                out.mux(aout.encode(None))
    if isinstance(dst, str):
        size = os.path.getsize(dst)
    else:
        dst.close()
        size = dst.size
    return {"duration": total, "video": vout is not None, "size": size}, []


def op_audio_pcm(st, h, a, blobs):
    """O áudio em 16 kHz, mono, 16 bits (o que a transcrição usa)."""
    import av
    path = exchange_input(a)
    try:
        return _audio_pcm(st, av, path)
    finally:
        _close(path)


def _audio_pcm(st, av, path):
    chunks = []
    total = 0
    last = time.monotonic()
    with av.open(path) as c:
        stream = next(s for s in c.streams if s.type == "audio")
        resampler = av.AudioResampler(format="s16", layout="mono", rate=16000)
        for frame in c.decode(stream):
            for f in resampler.resample(frame):
                b = bytes(f.planes[0])[: f.samples * 2]
                chunks.append(b)
                total += len(b)
            if total > MAX_PCM_SECONDS * 32000:
                raise ValueError("áudio longo demais")
            if time.monotonic() - last > 2:
                last = time.monotonic()
                st.emit({"progress": [total // 32000, 0, None]})
        for f in resampler.resample(None):
            chunks.append(bytes(f.planes[0])[: f.samples * 2])
    return {"samples": sum(map(len, chunks)) // 2}, [b"".join(chunks)]


# testes ----------------------------------------------------------------------------------------

def _attempt(fn) -> str:
    try:
        fn()
        return "ok"
    except Exception as exc:  # noqa: BLE001
        return f"{type(exc).__name__}: {exc}"[:300]


def _token_info() -> dict:
    if sys.platform != "win32":
        return {}
    import ctypes
    from ctypes import wintypes
    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    adv.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    adv.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                        ctypes.POINTER(wintypes.DWORD)]
    tok = wintypes.HANDLE()
    if not adv.OpenProcessToken(k32.GetCurrentProcess(), 0x8, ctypes.byref(tok)):
        return {"token": "erro"}
    out = {}
    v = wintypes.DWORD()
    n = wintypes.DWORD()
    if adv.GetTokenInformation(tok, 29, ctypes.byref(v), 4, ctypes.byref(n)):     # TokenIsAppContainer
        out["appcontainer"] = bool(v.value)
    buf = ctypes.create_string_buffer(256)
    if adv.GetTokenInformation(tok, 25, buf, 256, ctypes.byref(n)):               # TokenIntegrityLevel
        sid = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0]
        adv.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
        adv.GetSidSubAuthority.restype = ctypes.POINTER(wintypes.DWORD)
        adv.GetSidSubAuthorityCount.argtypes = [ctypes.c_void_p]
        adv.GetSidSubAuthority.argtypes = [ctypes.c_void_p, wintypes.DWORD]
        cnt = adv.GetSidSubAuthorityCount(sid)[0]
        out["integrity"] = int(adv.GetSidSubAuthority(sid, cnt - 1)[0])
    k32.CloseHandle(tok)
    return out


def op_probe(st, h, a, blobs):
    """Só para testes e para a autoconferência: tenta o que o isolamento deve impedir."""
    import socket
    import subprocess
    out = {"read": {}, "level": st.level}
    for p in a.get("read") or []:
        out["read"][p] = _attempt(lambda p=p: open(p, "rb").read(16))
    wd = a.get("write_dir")
    if wd:
        target = os.path.join(wd, f"gotit-leitor-teste-{os.getpid()}.txt")

        def write():
            with open(target, "w") as f:
                f.write("x")
            os.remove(target)
        out["write"] = _attempt(write)
        out["list"] = _attempt(lambda: os.listdir(wd))
    out["network"] = _attempt(lambda: socket.create_connection((a.get("host") or "1.1.1.1",
                                                                int(a.get("port") or 443)), timeout=5).close())
    cmd = [os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "cmd.exe"), "/c", "exit", "0"] \
        if sys.platform == "win32" else ["/bin/true"]
    out["process"] = _attempt(lambda: subprocess.run(cmd, check=True, timeout=10,
                                                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                                     stderr=subprocess.DEVNULL))
    out["temp_write"] = _attempt(lambda: tempfile.NamedTemporaryFile(dir=os.path.join(tempfile.gettempdir(),
                                                                                         EXCHANGE)).close())
    out.update(_token_info())
    return out, []


def op_crash(st, h, a, blobs):
    """Só para testes: simula uma falha grave num decodificador (o leitor cai no meio do pedido)."""
    if a.get("hang"):
        time.sleep(3600)
    os._exit(3)


def op_alloc(st, h, a, blobs):
    """Só para testes: pede memória, para conferir o limite do Job Object."""
    block = bytearray(int(a["mb"]) * 1024 * 1024)
    block[::4096] = b"x" * len(block[::4096])
    return {"size": len(block)}, []


def op_modules(st, h, a, blobs):
    return {"modules": sorted(m for m in ("PIL", "pypdfium2", "av") if m in sys.modules)}, []


# Word ------------------------------------------------------------------------------------------

def op_docx(st, h, a, blobs):
    """
    Um .docx recebido → modelo simples em JSON (texto, formatação, tabelas, listas, página) e as imagens
    como bytes, num bloco só (os tamanhos vão em "images"). A janela confere o modelo e manda cada imagem
    de volta para a operação "image" antes de usar.
    """
    import docx_parse
    if len(blobs) != 1:
        raise ValueError("documento ausente")
    model, images = docx_parse.parse(bytes(blobs[0]))
    return {"model": model, "images": [len(i) for i in images]}, ([b"".join(images)] if images else [])


OPS = {
    "ping": op_ping, "docx": op_docx, "load": op_load, "drop": op_drop, "image": op_image, "pdf_info": op_pdf_info,
    "pdf_render": op_pdf_render, "pdf_text": op_pdf_text, "media_info": op_media_info,
    "media_clean": op_media_clean, "audio_pcm": op_audio_pcm, "probe": op_probe, "crash": op_crash,
    "alloc": op_alloc, "modules": op_modules,
}


def write_stderr(text: str) -> None:
    """Escreve no canal de erros mesmo na versão montada sem console (onde sys.stderr é None)."""
    data = text.encode("utf-8", "replace")
    if sys.platform == "win32":
        import ctypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.GetStdHandle.restype = ctypes.c_void_p
        h = k32.GetStdHandle(-12)
        if h and h != ctypes.c_void_p(-1).value:
            n = ctypes.c_ulong()
            k32.WriteFile(ctypes.c_void_p(h), data, len(data), ctypes.byref(n), None)
        return
    os.write(2, data)


class _StderrWriter:
    def write(self, text):
        write_stderr(text)
        return len(text)

    def flush(self):
        pass


def _stderr_file():
    """O canal de erros como arquivo de verdade (o faulthandler precisa de um descritor)."""
    try:
        if sys.platform == "win32":
            import ctypes
            import msvcrt
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.GetStdHandle.restype = ctypes.c_void_p
            h = k32.GetStdHandle(-12)
            if not h or h == ctypes.c_void_p(-1).value:
                return None
            fd = msvcrt.open_osfhandle(h, os.O_WRONLY)
        else:
            fd = os.dup(2)
        return open(fd, "w", encoding="utf-8", errors="replace", buffering=1)
    except Exception:  # noqa: BLE001
        return None


def _open_channels(args):
    if sys.platform == "win32":
        import msvcrt
        fd_in = msvcrt.open_osfhandle(int(args[0]), os.O_RDONLY)
        fd_out = msvcrt.open_osfhandle(int(args[1]), os.O_WRONLY)
    else:
        fd_in, fd_out = int(args[0]), int(args[1])
    return open(fd_in, "rb", buffering=0), open(fd_out, "wb", buffering=1 << 16)


def fix_private_dirs() -> None:
    """
    No Windows, o Python novo cria as pastas de tempfile.mkdtemp (os.mkdir com 0o700) com uma lista de acesso
    só para o usuário, o SYSTEM e os administradores. Dentro do AppContainer isso tranca o próprio leitor
    fora da pasta que ele acabou de criar. Aqui as pastas herdam a lista de acesso da pasta temporária do
    leitor, que já é só do usuário e deste AppContainer. (Do leitor isolado do Prumo PDF 1.18.0.)
    """
    if sys.platform != "win32":
        return
    original = os.mkdir

    def mkdir(path, mode=0o777, *, dir_fd=None):
        return original(path, 0o777 if mode == 0o700 else mode, dir_fd=dir_fd)
    os.mkdir = mkdir


def limit_images() -> None:
    """Imagens: no máximo 100 milhões de pixels; acima disso, erro (e não um aviso)."""
    import warnings
    try:
        from PIL import Image
    except Exception:  # noqa: BLE001
        return
    Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
    warnings.simplefilter("error", Image.DecompressionBombWarning)


def main(args: list[str]) -> int:
    if len(args) < 3:
        return 2
    import faulthandler
    fix_private_dirs()
    err = _stderr_file()
    if err is not None:
        sys.stderr = err
        faulthandler.enable(err)       # falha grave: o rastro vai para o canal de erros, que o Got It! guarda
    elif sys.stderr is None:
        sys.stderr = _StderrWriter()
    fin, fout = _open_channels(args)
    sys.stdout = sys.stderr            # nada pode escrever no canal de respostas por engano
    st = State(args[2])
    st.emit = lambda head: proto.send(fout, head)
    limited = False
    try:
        while True:
            try:
                head, blobs = proto.recv(fin)
            except EOFError:
                return 0
            fn = OPS.get(head.get("op"))
            args_ = head.get("args") if isinstance(head.get("args"), dict) else {}
            if fn is None:
                proto.send(fout, {"ok": False, "error": "unknown_op", "message": "operação desconhecida"})
                continue
            if not limited and fn is op_image:
                limit_images()
                limited = True
            deadline = head.get("deadline")
            if isinstance(deadline, (int, float)) and not isinstance(deadline, bool) and deadline > 2:
                faulthandler.dump_traceback_later(deadline - 1.5, exit=False)
            try:
                res, out = fn(st, head, args_, blobs)
                res["ok"] = True
            except NeedDoc:
                res, out = {"ok": False, "need_doc": True}, []
            except MemoryError:
                res, out = {"ok": False, "error": "memory", "message": "Memória insuficiente para ler o arquivo."}, []
            except Exception as exc:  # noqa: BLE001
                res, out = {"ok": False, "error": type(exc).__name__, "message": str(exc)[:2000]}, []
            faulthandler.cancel_dump_traceback_later()
            proto.send(fout, res, out)
    finally:
        st.cleanup()
