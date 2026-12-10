"""
Cofre do Got It! (0.4.0, etapa 3 do plano de segurança, ponto G01): as notas e as mídias cifradas no disco.

Adaptado do cofre do Prumo PDF 1.19.0 (formato "Cofre Prumo v1"), com nomes próprios ("cofre-gotit"), para
um cofre de um não abrir no outro. Especificação: docs/cofre-gotit-v1.md.

- Chave-mestra: 256 bits aleatórios, guardada no arquivo de chaves (cofre.gotit, na pasta de dados)
  embrulhada duas vezes com AES-256-GCM: pela senha (Argon2id, 64 MiB, 3 passadas) e pela chave de
  recuperação (160 bits aleatórios, HKDF-SHA256).
- Do banco (gotit.sqlite) são cifrados, campo a campo, o conteúdo e o título de cada nota e o nome de
  cada pasta (AES-256-GCM, chave derivada "registros", dados autenticados = tabela/campo/id: um valor não
  pode ser trocado de nota). O índice de busca deixa de existir no disco: é refeito na memória ao destrancar.
- Cada mídia vira um arquivo cifrado em blocos de 1 MiB (chave de arquivo nova a cada gravação, embrulhada
  pela chave derivada "midias"), que pode ser lido aos pedaços (vídeo tocado direto do arquivo cifrado). O
  nome do arquivo é um HMAC do SHA-256 da mídia (chave "nomes"): o disco não revela quais arquivos estão lá.
- Miniaturas das notas: cifradas com a chave "local miniaturas".
- Ficam visíveis: datas de criação e edição, número de notas e de mídias, tamanhos e a ligação nota-pasta.
- Trancar zera a chave-mestra (um bytearray) e as chaves derivadas. O Python e a biblioteca de criptografia
  fazem cópias internas que não dá para zerar; o desenho reduz, mas não elimina, esse risco.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import struct
import threading
import time
import uuid
from pathlib import Path

FORMAT = "cofre-gotit"
VERSION = 1
KEYFILE_NAME = "cofre.gotit"
EXT = ".gotitc"
MAGIC = b"GOTITCF\x01"            # mídia cifrada; o último byte é a versão
ROW_MAGIC = b"GIR1"               # campo do banco cifrado
LOCAL_MAGIC = b"GIL1"             # dado local (miniatura)
CHUNK = 1024 * 1024
TAG = 16
ARGON2 = {"memory_kib": 65536, "iterations": 3, "lanes": 1}
RECOVERY_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"     # Base32 (RFC 4648)
MAX_META = 1024 * 1024

_HEAD = struct.Struct("<8s16s16sI12s48sI12s")      # magia, cofre, arquivo, bloco, nonce e chave embrulhada,
HEAD_SIZE = _HEAD.size                             # tamanho e nonce dos metadados cifrados


class VaultError(Exception):
    """Erro do cofre com mensagem pronta para o usuário."""


class VaultLocked(VaultError):
    def __init__(self, message: str = "O cofre do Got It! está trancado."):
        super().__init__(message)


class VaultDamaged(VaultError):
    def __init__(self, message: str = "Um arquivo do cofre está danificado ou foi alterado."):
        super().__init__(message)


class WrongVault(VaultError):
    def __init__(self, message: str = "Este arquivo é de outro cofre do Got It!."):
        super().__init__(message)


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode("ascii")


def _unb64(s) -> bytes:
    if not isinstance(s, str):
        raise VaultDamaged()
    try:
        return base64.b64decode(s, validate=True)
    except (ValueError, TypeError):
        raise VaultDamaged() from None


def _aesgcm(key):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    return AESGCM(bytes(key))


def _hkdf(key, salt: bytes, info: str, length: int = 32) -> bytes:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    return HKDF(algorithm=hashes.SHA256(), length=length, salt=salt, info=info.encode("utf-8")).derive(bytes(key))


def argon2id(password: str, salt: bytes, memory_kib: int, iterations: int, lanes: int) -> bytes:
    from cryptography.hazmat.primitives.kdf.argon2 import Argon2id
    return Argon2id(salt=salt, length=32, iterations=iterations, lanes=lanes,
                    memory_cost=memory_kib).derive(password.encode("utf-8"))


def _invalid_tag():
    from cryptography.exceptions import InvalidTag
    return InvalidTag


# --- Chave de recuperação -------------------------------------------------------------------------

def _base32(data: bytes) -> str:
    return base64.b32encode(data).decode("ascii").rstrip("=")


def recovery_code(raw: bytes) -> str:
    """20 bytes → 32 letras e números em 8 grupos de 4, mais um grupo de conferência."""
    if len(raw) != 20:
        raise ValueError("a chave de recuperação tem 20 bytes")
    body = _base32(raw)
    check = _base32(hashlib.sha256(b"cofre-gotit recuperacao" + raw).digest())[:4]
    return "-".join([body[i:i + 4] for i in range(0, 32, 4)] + [check])


def parse_recovery(code: str) -> bytes:
    """Texto digitado → 20 bytes. Aceita minúsculas, espaços e hífens; 0, 1 e 8 viram O, I e B."""
    s = "".join(ch for ch in str(code).upper() if not ch.isspace() and ch not in "-_.")
    s = s.translate(str.maketrans({"0": "O", "1": "I", "8": "B"}))
    if len(s) != 36 or any(ch not in RECOVERY_ALPHABET for ch in s):
        raise VaultError("A chave de recuperação tem 36 letras e números, em 9 grupos de 4.")
    raw = base64.b32decode(s[:32])
    if recovery_code(raw).replace("-", "")[32:] != s[32:]:
        raise VaultError("A chave de recuperação está com algum erro de digitação.")
    return raw


def _keyfile_aad(vault_id: str, label: str, extra: dict) -> bytes:
    return json.dumps({"format": FORMAT, "version": VERSION, "vault_id": vault_id, "wrap": label, **extra},
                      sort_keys=True, separators=(",", ":")).encode("utf-8")


def _chunk_nonce(index: int, last: bool) -> bytes:
    return struct.pack(">Q", index) + b"\0\0\0" + (b"\x01" if last else b"\x00")


class Vault:
    """Um cofre (o arquivo de chaves de uma biblioteca). Trancado até unlock_*()."""

    def __init__(self, keyfile: Path, data: dict):
        self.keyfile = Path(keyfile)
        self._data = data
        self.vault_id: str = data["vault_id"]
        self._id_bytes = uuid.UUID(hex=self.vault_id).bytes
        self._master: bytearray | None = None
        self._lock = threading.RLock()
        self._subkeys: dict[str, bytes] = {}
        self._aes: dict[str, object] = {}

    # --- criar e abrir ---------------------------------------------------------------------------
    @classmethod
    def create(cls, data_dir: Path, password: str, *, params: dict | None = None) -> tuple["Vault", str]:
        """Cria o cofre e grava o arquivo de chaves. Devolve (cofre aberto, chave de recuperação para mostrar)."""
        params = dict(params or ARGON2)
        recovery = os.urandom(20)
        data = {"format": FORMAT, "version": VERSION, "vault_id": uuid.uuid4().hex,
                "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        v = cls(Path(data_dir) / KEYFILE_NAME, data)
        v._master = bytearray(os.urandom(32))
        v._wrap_password(password, params=params)
        v._wrap_recovery(recovery)
        v._data["check"] = _b64(v._derive("controle")[:16])
        v._save()
        return v, recovery_code(recovery)

    @classmethod
    def load(cls, keyfile: Path) -> "Vault":
        try:
            raw = Path(keyfile).read_bytes()
        except OSError as exc:
            raise VaultError("Não foi possível ler o arquivo de chaves do cofre.") from exc
        if len(raw) > MAX_META:
            raise VaultDamaged()
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise VaultDamaged() from None
        if not isinstance(data, dict) or data.get("format") != FORMAT:
            raise VaultDamaged()
        if data.get("version") != VERSION:
            raise VaultError("Este cofre foi criado por uma versão mais nova do Got It!. Atualize o Got It!.")
        try:
            uuid.UUID(hex=str(data.get("vault_id")))
        except ValueError:
            raise VaultDamaged() from None
        for k in ("password", "recovery"):
            if not isinstance(data.get(k), dict):
                raise VaultDamaged()
        return cls(Path(keyfile), data)

    @staticmethod
    def keyfile_in(data_dir: Path) -> Path:
        return Path(data_dir) / KEYFILE_NAME

    @staticmethod
    def exists(data_dir: Path) -> bool:
        return (Path(data_dir) / KEYFILE_NAME).is_file()

    def _save(self) -> None:
        self.keyfile.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.keyfile.with_name(self.keyfile.name + ".part")
        tmp.write_text(json.dumps(self._data, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
        os.replace(tmp, self.keyfile)

    def _wrap_password(self, password: str, params: dict | None = None) -> None:
        params = dict(params or ARGON2)
        salt = os.urandom(16)
        kek = argon2id(password, salt, params["memory_kib"], params["iterations"], params["lanes"])
        info = {"kdf": "argon2id", **params, "salt": _b64(salt)}
        nonce = os.urandom(12)
        ct = _aesgcm(kek).encrypt(nonce, bytes(self._master), _keyfile_aad(self.vault_id, "password", info))
        self._data["password"] = {**info, "nonce": _b64(nonce), "wrapped": _b64(ct)}

    def _wrap_recovery(self, raw: bytes) -> None:
        salt = os.urandom(16)
        kek = _hkdf(raw, salt, "cofre-gotit v1 recuperacao")
        nonce = os.urandom(12)
        info = {"kdf": "hkdf-sha256", "salt": _b64(salt)}
        ct = _aesgcm(kek).encrypt(nonce, bytes(self._master), _keyfile_aad(self.vault_id, "recovery", info))
        self._data["recovery"] = {**info, "nonce": _b64(nonce), "wrapped": _b64(ct)}

    # --- destrancar e trancar --------------------------------------------------------------------
    @property
    def unlocked(self) -> bool:
        return self._master is not None

    def _unwrap(self, kek: bytes, label: str, info: dict) -> bool:
        entry = self._data[label]
        try:
            master = _aesgcm(kek).decrypt(_unb64(entry.get("nonce")), _unb64(entry.get("wrapped")),
                                          _keyfile_aad(self.vault_id, label, info))
        except _invalid_tag():
            return False
        if len(master) != 32:
            raise VaultDamaged()
        with self._lock:
            self._zero()
            self._master = bytearray(master)
            check = self._data.get("check")
            if check is None or not hmac.compare_digest(_unb64(check), self._derive("controle")[:16]):
                self._zero()
                raise VaultDamaged()
        return True

    def password_params(self) -> dict:
        e = self._data["password"]
        try:
            params = {k: int(e[k]) for k in ("memory_kib", "iterations", "lanes")}
        except (KeyError, TypeError, ValueError):
            raise VaultDamaged() from None
        if e.get("kdf") != "argon2id" or not (8 * 1024 <= params["memory_kib"] <= 4 * 1024 * 1024) \
                or not 1 <= params["iterations"] <= 64 or not 1 <= params["lanes"] <= 64:
            raise VaultDamaged()
        return params

    def unlock_password(self, password: str) -> bool:
        params = self.password_params()
        salt = _unb64(self._data["password"].get("salt"))
        kek = argon2id(password, salt, **params)
        return self._unwrap(kek, "password", {"kdf": "argon2id", **params, "salt": _b64(salt)})

    def unlock_recovery(self, code: str) -> bool:
        raw = parse_recovery(code)
        e = self._data["recovery"]
        if e.get("kdf") != "hkdf-sha256":
            raise VaultDamaged()
        salt = _unb64(e.get("salt"))
        kek = _hkdf(raw, salt, "cofre-gotit v1 recuperacao")
        return self._unwrap(kek, "recovery", {"kdf": "hkdf-sha256", "salt": _b64(salt)})

    def lock(self) -> None:
        with self._lock:
            self._zero()

    def _zero(self) -> None:
        if self._master is not None:
            for i in range(len(self._master)):
                self._master[i] = 0
        self._master = None
        self._subkeys.clear()
        self._aes.clear()

    def _need(self) -> bytearray:
        m = self._master
        if m is None:
            raise VaultLocked()
        return m

    def _derive(self, purpose: str) -> bytes:
        k = self._subkeys.get(purpose)
        if k is None:
            k = _hkdf(self._need(), self._id_bytes, f"cofre-gotit v1 {purpose}")
            self._subkeys[purpose] = k
        return k

    def _cipher(self, purpose: str):
        c = self._aes.get(purpose)
        if c is None:
            c = _aesgcm(self._derive(purpose))
            self._aes[purpose] = c
        return c

    def change_password(self, new_password: str) -> None:
        """Troca a senha: só reembrulha a chave-mestra. Nenhuma nota é reescrita."""
        with self._lock:
            self._need()
            self._wrap_password(new_password)
            self._save()

    def new_recovery(self) -> str:
        """Gera outra chave de recuperação (a anterior deixa de valer)."""
        with self._lock:
            self._need()
            raw = os.urandom(20)
            self._wrap_recovery(raw)
            self._save()
            return recovery_code(raw)

    # --- campos do banco -------------------------------------------------------------------------
    def seal_value(self, text: str, aad: str) -> bytes:
        nonce = os.urandom(12)
        return ROW_MAGIC + nonce + self._cipher("registros").encrypt(nonce, text.encode("utf-8"), aad.encode("utf-8"))

    def open_value(self, blob: bytes, aad: str) -> str:
        blob = bytes(blob)
        if len(blob) < 4 + 12 + TAG or blob[:4] != ROW_MAGIC:
            raise VaultDamaged()
        try:
            return self._cipher("registros").decrypt(blob[4:16], blob[16:], aad.encode("utf-8")).decode("utf-8")
        except (_invalid_tag(), UnicodeDecodeError):
            raise VaultDamaged() from None

    def seal_blob(self, data: bytes, aad: str) -> bytes:
        nonce = os.urandom(12)
        return ROW_MAGIC + nonce + self._cipher("registros").encrypt(nonce, bytes(data), aad.encode("utf-8"))

    def open_blob(self, blob: bytes, aad: str) -> bytes:
        blob = bytes(blob)
        if len(blob) < 4 + 12 + TAG or blob[:4] != ROW_MAGIC:
            raise VaultDamaged()
        try:
            return self._cipher("registros").decrypt(blob[4:16], blob[16:], aad.encode("utf-8"))
        except _invalid_tag():
            raise VaultDamaged() from None

    # --- nomes dos arquivos de mídia -------------------------------------------------------------
    def asset_name(self, digest: str) -> str:
        return hmac.new(self._derive("nomes"), digest.encode("ascii"), hashlib.sha256).hexdigest()

    # --- dados locais (miniaturas) ---------------------------------------------------------------
    def seal_local(self, data: bytes, purpose: str) -> bytes:
        nonce = os.urandom(12)
        return LOCAL_MAGIC + nonce + self._cipher("local " + purpose).encrypt(nonce, bytes(data), purpose.encode())

    def open_local(self, blob: bytes, purpose: str) -> bytes:
        blob = bytes(blob)
        if len(blob) < 4 + 12 + TAG or blob[:4] != LOCAL_MAGIC:
            raise VaultDamaged()
        try:
            return self._cipher("local " + purpose).decrypt(blob[4:16], blob[16:], purpose.encode())
        except _invalid_tag():
            raise VaultDamaged() from None

    # --- mídias: arquivo cifrado em blocos -------------------------------------------------------
    def seal_file(self, source, dest: Path, meta: dict | None = None) -> None:
        """Cifra `source` (caminho ou bytes) em `dest`, lendo e gravando aos blocos (vídeos de gigabytes)."""
        meta = dict(meta or {})
        file_key = os.urandom(32)
        file_id = os.urandom(16)
        prefix = _HEAD.pack(MAGIC, self._id_bytes, file_id, CHUNK, b"\0" * 12, b"\0" * 48, 0, b"\0" * 12)[:44]
        wrap_nonce = os.urandom(12)
        wrapped = self._cipher("midias").encrypt(wrap_nonce, file_key, prefix)
        if isinstance(source, (bytes, bytearray, memoryview)):
            size = len(source)
        elif hasattr(source, "read"):              # objeto de arquivo com .size (troca cifrada, 0.5.3)
            size = int(source.size)
        else:
            size = os.path.getsize(source)
        meta["size"] = size
        meta_json = json.dumps(meta, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        meta_nonce = os.urandom(12)
        head = _HEAD.pack(MAGIC, self._id_bytes, file_id, CHUNK, wrap_nonce, wrapped, len(meta_json) + TAG,
                          meta_nonce)
        aes = _aesgcm(file_key)
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".part")
        n = max(1, -(-size // CHUNK))
        with open(tmp, "wb") as out:
            out.write(head)
            out.write(aes.encrypt(meta_nonce, meta_json, head))
            if isinstance(source, (bytes, bytearray, memoryview)):
                view = memoryview(source)
                for i in range(n):
                    out.write(aes.encrypt(_chunk_nonce(i, i == n - 1), bytes(view[i * CHUNK:(i + 1) * CHUNK]), file_id))
            elif hasattr(source, "read"):
                for i in range(n):
                    piece = source.read(CHUNK)
                    if len(piece) != min(CHUNK, size - i * CHUNK):
                        raise VaultError("A mídia mudou enquanto era guardada no cofre.")
                    out.write(aes.encrypt(_chunk_nonce(i, i == n - 1), piece, file_id))
            else:
                with open(source, "rb") as f:
                    for i in range(n):
                        out.write(aes.encrypt(_chunk_nonce(i, i == n - 1), f.read(CHUNK), file_id))
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, dest)

    def open_file(self, path: Path) -> "SealedFile":
        return SealedFile(self, Path(path))


class SealedFile:
    """Leitura de uma mídia cifrada aos pedaços (com cache do último bloco), sem decifrar o arquivo inteiro."""

    def __init__(self, vault: Vault, path: Path):
        self.path = path
        self._f = open(path, "rb")
        try:
            head = self._f.read(HEAD_SIZE)
            if len(head) < HEAD_SIZE or head[:8] != MAGIC:
                raise VaultDamaged()
            _m, vid, self._file_id, chunk, wrap_nonce, wrapped, meta_len, meta_nonce = _HEAD.unpack(head)
            if vid != vault._id_bytes:
                raise WrongVault()
            if chunk != CHUNK or not TAG <= meta_len <= MAX_META:
                raise VaultDamaged()
            meta_ct = self._f.read(meta_len)
            try:
                key = vault._cipher("midias").decrypt(wrap_nonce, wrapped, head[:44])
                self._aes = _aesgcm(key)
                meta = json.loads(self._aes.decrypt(meta_nonce, meta_ct, head).decode("utf-8"))
            except (_invalid_tag(), UnicodeDecodeError, ValueError):
                raise VaultDamaged() from None
            self.meta = meta if isinstance(meta, dict) else {}
            self._body = HEAD_SIZE + meta_len
            body = os.fstat(self._f.fileno()).st_size - self._body
            self._chunks = max(1, -(-body // (CHUNK + TAG)))
            self.size = body - self._chunks * TAG
            if self.size < 0 or self.meta.get("size", self.size) != self.size:
                raise VaultDamaged()
        except BaseException:
            self._f.close()
            raise
        self._cache: tuple[int, bytes] | None = None
        self._lock = threading.Lock()

    def _chunk(self, i: int) -> bytes:
        if self._cache and self._cache[0] == i:
            return self._cache[1]
        self._f.seek(self._body + i * (CHUNK + TAG))
        piece = self._f.read(CHUNK + TAG)
        try:
            data = self._aes.decrypt(_chunk_nonce(i, i == self._chunks - 1), piece, self._file_id)
        except _invalid_tag():
            raise VaultDamaged() from None
        self._cache = (i, data)
        return data

    def read_at(self, offset: int, n: int) -> bytes:
        with self._lock:
            out = []
            end = min(self.size, offset + n)
            while offset < end:
                i, o = divmod(offset, CHUNK)
                data = self._chunk(i)
                piece = data[o:o + (end - offset)]
                if not piece:
                    break
                out.append(piece)
                offset += len(piece)
            return b"".join(out)

    def read_all(self) -> bytes:
        with self._lock:
            return b"".join(self._chunk(i) for i in range(self._chunks))

    def copy_to(self, dest: Path) -> None:
        with self._lock, open(dest, "wb") as out:
            for i in range(self._chunks):
                out.write(self._chunk(i))

    def close(self) -> None:
        self._f.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def is_sealed_file(path) -> bool:
    try:
        with open(path, "rb") as f:
            return f.read(8) == MAGIC
    except OSError:
        return False


def is_sealed_value(value) -> bool:
    return isinstance(value, (bytes, bytearray, memoryview)) and bytes(value[:4]) == ROW_MAGIC
