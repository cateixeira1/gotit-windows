"""
Pasta de troca cifrada (0.5.3, ponto GW-2 da auditoria de segurança de dez/2026).

O leitor isolado lê áudios e vídeos de uma pasta de troca (eles podem ter gigabytes, grandes demais para o canal)
e grava ali a cópia reconvertida. Até a 0.5.2, com o cofre ligado, a mídia ia para essa pasta decifrada, e a
resposta do leitor também ficava às claras, depois copiada para dados\\tmp antes de entrar no cofre. Os arquivos
eram apagados no fim, mas com exclusão comum: o conteúdo continuava recuperável no disco, e uma queda do app os
deixava lá até a próxima abertura.

Agora tudo o que passa pela pasta de troca está cifrado com uma chave de uso único, criada pela janela para cada
conversa com o leitor e mandada a ele pelo canal (nunca gravada em disco):

- arquivo = MAGIC (8 bytes) + marca aleatória (16 bytes) + blocos;
- bloco i (1 MiB de conteúdo, o último pode ser menor) = nonce aleatório (12) + AES-256-GCM(conteúdo), com dados
  autenticados = marca + número do bloco; cada bloco fica numa posição fixa, então dá para ler e gravar em qualquer
  ordem (o FFmpeg volta ao começo do MP4 para completar o cabeçalho). Um bloco regravado ganha nonce novo.

O que se protege aqui é o sigilo no disco. A integridade da resposta não depende disto: ela vem do leitor isolado,
que já não é confiável, e a janela confere o resultado como antes.
"""

from __future__ import annotations

import io
import os
import struct

MAGIC = b"GITROCA1"
TAG = 16
NONCE = 12
GCM_TAG = 16
CHUNK = 1024 * 1024
RECORD = NONCE + CHUNK + GCM_TAG
HEADER = len(MAGIC) + TAG


class TrocaError(Exception):
    pass


def new_key() -> bytes:
    return os.urandom(32)


def _aes(key: bytes):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    if not isinstance(key, (bytes, bytearray)) or len(key) != 32:
        raise TrocaError("chave inválida")
    return AESGCM(bytes(key))


def _aad(tag: bytes, index: int) -> bytes:
    return tag + struct.pack(">Q", index)


class Reader(io.RawIOBase):
    """Leitura (com seek) de um arquivo da troca cifrada. Serve de objeto de arquivo para o PyAV."""

    def __init__(self, path, key: bytes):
        super().__init__()
        self._aes = _aes(key)
        self._f = open(path, "rb")
        head = self._f.read(HEADER)
        if len(head) != HEADER or head[:len(MAGIC)] != MAGIC:
            self._f.close()
            raise TrocaError("não é um arquivo da troca cifrada")
        self._tag = head[len(MAGIC):]
        body = os.fstat(self._f.fileno()).st_size - HEADER
        full, rest = divmod(body, RECORD)
        if rest and rest <= NONCE + GCM_TAG:
            self._f.close()
            raise TrocaError("arquivo da troca cortado")
        self._chunks = full + (1 if rest else 0)
        self.size = full * CHUNK + (rest - NONCE - GCM_TAG if rest else 0)
        self._pos = 0
        self._cache: tuple[int, bytes] | None = None

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self._pos

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        if whence == io.SEEK_SET:
            pos = offset
        elif whence == io.SEEK_CUR:
            pos = self._pos + offset
        elif whence == io.SEEK_END:
            pos = self.size + offset
        else:
            raise ValueError(whence)
        if pos < 0:
            raise ValueError("posição negativa")
        self._pos = pos
        return pos

    def _chunk(self, i: int) -> bytes:
        if self._cache and self._cache[0] == i:
            return self._cache[1]
        from cryptography.exceptions import InvalidTag
        self._f.seek(HEADER + i * RECORD)
        rec = self._f.read(RECORD)
        if len(rec) <= NONCE + GCM_TAG:
            raise TrocaError("arquivo da troca cortado")
        try:
            data = self._aes.decrypt(rec[:NONCE], rec[NONCE:], _aad(self._tag, i))
        except InvalidTag:
            raise TrocaError("arquivo da troca alterado") from None
        self._cache = (i, data)
        return data

    def read(self, n: int = -1) -> bytes:
        if n is None or n < 0:
            n = self.size - self._pos
        out = []
        while n > 0 and self._pos < self.size:
            i, o = divmod(self._pos, CHUNK)
            piece = self._chunk(i)[o:o + n]
            if not piece:
                break
            out.append(piece)
            self._pos += len(piece)
            n -= len(piece)
        return b"".join(out)

    def readinto(self, b) -> int:
        data = self.read(len(b))
        b[:len(data)] = data
        return len(data)

    def close(self) -> None:
        if not self.closed:
            self._f.close()
            self._cache = None
        super().close()


class Writer(io.RawIOBase):
    """Gravação (com seek) de um arquivo da troca cifrada: um bloco aberto na memória, os outros no disco."""

    def __init__(self, path, key: bytes):
        super().__init__()
        self._aes = _aes(key)
        self._tag = os.urandom(TAG)
        self._f = open(path, "w+b")
        self._f.write(MAGIC + self._tag)
        self._lens: dict[int, int] = {}          # tamanho de cada bloco já gravado
        self._pos = 0
        self._cur = 0
        self._buf = bytearray()
        self._dirty = False
        self._full = 0                           # blocos do começo que já estão completos

    @property
    def size(self) -> int:
        lens = dict(self._lens)
        if self._buf or self._dirty:
            lens[self._cur] = max(lens.get(self._cur, 0), len(self._buf))
        if not lens:
            return 0
        last = max(lens)
        return last * CHUNK + lens[last]

    def writable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self._pos

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        if whence == io.SEEK_SET:
            pos = offset
        elif whence == io.SEEK_CUR:
            pos = self._pos + offset
        elif whence == io.SEEK_END:
            pos = self.size + offset
        else:
            raise ValueError(whence)
        if pos < 0:
            raise ValueError("posição negativa")
        self._pos = pos
        return pos

    def _flush_current(self) -> None:
        if not self._dirty:
            return
        nonce = os.urandom(NONCE)
        self._f.seek(HEADER + self._cur * RECORD)
        self._f.write(nonce + self._aes.encrypt(nonce, bytes(self._buf), _aad(self._tag, self._cur)))
        self._lens[self._cur] = len(self._buf)
        self._dirty = False

    def _load(self, i: int) -> None:
        if i == self._cur:
            return
        self._flush_current()
        self._cur = i
        if i in self._lens:
            self._f.seek(HEADER + i * RECORD)
            rec = self._f.read(NONCE + self._lens[i] + GCM_TAG)
            self._buf = bytearray(self._aes.decrypt(rec[:NONCE], rec[NONCE:], _aad(self._tag, i)))
        else:
            self._buf = bytearray()

    def _length(self, j: int) -> int:
        return len(self._buf) if j == self._cur else self._lens.get(j, 0)

    def _fill_below(self, i: int) -> None:
        """Todo bloco antes do bloco i fica completo (zeros num buraco), para as posições continuarem fixas."""
        while self._full < i:
            j = self._full
            if self._length(j) < CHUNK:
                self._load(j)
                self._buf.extend(b"\0" * (CHUNK - len(self._buf)))
                self._dirty = True
            self._full += 1

    def write(self, b) -> int:
        data = memoryview(bytes(b))
        total = len(data)
        while len(data):
            i, o = divmod(self._pos, CHUNK)
            self._fill_below(i)
            self._load(i)
            if len(self._buf) < o:
                self._buf.extend(b"\0" * (o - len(self._buf)))
            n = min(len(data), CHUNK - o)
            self._buf[o:o + n] = data[:n]
            self._dirty = True
            self._pos += n
            data = data[n:]
        return total

    def close(self) -> None:
        if not self.closed:
            try:
                self._flush_current()
                if self._lens:
                    last = max(self._lens)
                    self._f.truncate(HEADER + last * RECORD + NONCE + self._lens[last] + GCM_TAG)
                self._f.flush()
            finally:
                self._f.close()
                self._buf = bytearray()
        super().close()


def write_from(dest, key: bytes, source) -> int:
    """Grava `source` cifrado em `dest`. `source`: caminho, bytes ou mídia da biblioteca (com .size e
    .read_at, como vault.SealedFile e store.PlainFile). Devolve o tamanho do conteúdo."""
    with Writer(dest, key) as w:
        if isinstance(source, (bytes, bytearray, memoryview)):
            w.write(source)
        elif hasattr(source, "read_at"):
            for off in range(0, source.size, CHUNK):
                w.write(source.read_at(off, CHUNK))
        else:
            with open(source, "rb") as f:
                for piece in iter(lambda: f.read(CHUNK), b""):
                    w.write(piece)
        return w.size
