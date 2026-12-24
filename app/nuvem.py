"""
Nuvem do Got It! (0.6.0): backup e sincronização das notas pela nuvem que a pessoa já usa (OneDrive,
Google Drive, iCloud Drive ou Dropbox), como o Prumo PDF faz com os PDFs. Especificação: docs/nuvem-gotit-v1.md.

O banco (gotit.sqlite) continua fora da nuvem, na pasta de dados: um SQLite aberto, copiado arquivo a arquivo
por um programa de sincronização, pode se corromper (https://sqlite.org/howtocorrupt.html, seção 1.2) e dois
computadores gravando o mesmo arquivo gerariam cópias de conflito do banco inteiro. Na nuvem fica uma pasta
"Got It" com um arquivo por nota e por pasta e as mídias (mesmos nomes da biblioteca):

    Got It/gotit-nuvem.json     formato, versão e o cofre (vault_id) que cifra a pasta
    Got It/cofre.gotit          arquivo de chaves, quando cifrada (a senha é a mesma do cofre)
    Got It/notas/<id>.json      uma nota (ou o aviso de que foi apagada)
    Got It/pastas/<id>.json     uma pasta
    Got It/midias/<xx>/<nome>   imagens, PDFs, áudios e vídeos

Com o cofre, o conteúdo de cada nota e pasta vai cifrado (AES-256-GCM, chave "registros" do cofre, dados
autenticados = item/id/carimbo) e as mídias vão como já estão no disco (cifradas, nome em HMAC). Uma pasta da
nuvem cifrada nunca recebe nada às claras. Tudo o que vem da nuvem passa pelas mesmas conferências da restauração
de cópia (formato, limites, safehtml, SHA-256 de cada mídia): outra pessoa com acesso à conta pode ter mexido.

Regras de cada nota ou pasta: mudou só de um lado, vale esse lado; mudou dos dois, vale o carimbo mais novo e,
se o conteúdo das duas era diferente, a outra versão vira uma nota nova "(conflito …)": nada se perde. Apagada
em outro computador vai para a Lixeira daqui (não some de vez sem passar por ela).
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

import model
import store as store_mod
import vault as vault_mod

FOLDER_NAME = "Got It"
FORMAT = "gotit-nuvem"
ITEM_FORMAT = "gotit-nuvem-item"
VERSION = 1
MANIFEST = "gotit-nuvem.json"
NOTES, FOLDERS, MEDIA = "notas", "pastas", "midias"
MAX_ITEM = store_mod.RESTORE_LIMITS["json_bytes"] * 3 // 2      # nota no limite, em Base64
MAX_ITEMS = store_mod.RESTORE_LIMITS["notes"]
MEDIA_PER_RUN = 2 << 30                                         # cópia de mídias por rodada (o resto vai na próxima)


# --- Nuvens instaladas (o mesmo que o Prumo PDF faz em app/backup.py) ---------------------------------

def _dropbox_paths() -> list[Path]:
    out = []
    for base in (os.environ.get("LOCALAPPDATA"), os.environ.get("APPDATA")):
        if not base:
            continue
        info = Path(base) / "Dropbox" / "info.json"
        try:
            data = json.loads(info.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict):
            for acc in data.values():
                if isinstance(acc, dict) and isinstance(acc.get("path"), str):
                    out.append(Path(acc["path"]))
    home = Path(os.environ.get("USERPROFILE") or Path.home())
    out.append(home / "Dropbox")
    return out


def _google_drive_paths() -> list[Path]:
    home = Path(os.environ.get("USERPROFILE") or Path.home())
    out = [home / "Google Drive", home / "Meu Drive", home / "My Drive"]
    if os.name == "nt":
        for letter in "GHIJKLMNOPQRSTUVWXYZ":
            for name in ("Meu Drive", "My Drive"):
                out.append(Path(f"{letter}:/{name}"))
    return out


def cloud_folders() -> list[tuple[str, Path]]:
    """Nuvens encontradas neste computador: [(nome, pasta)]."""
    home = Path(os.environ.get("USERPROFILE") or Path.home())
    cands: list[tuple[str, Path]] = []
    for var in ("OneDriveConsumer", "OneDrive", "OneDriveCommercial"):
        v = os.environ.get(var)
        if v:
            cands.append(("OneDrive", Path(v)))
    cands += [("Google Drive", p) for p in _google_drive_paths()]
    cands.append(("iCloud Drive", home / "iCloudDrive"))
    cands += [("Dropbox", p) for p in _dropbox_paths()]
    out, seen = [], set()
    for name, p in cands:
        try:
            if p.is_dir():
                key = str(p.resolve()).lower()
                if key not in seen:
                    seen.add(key)
                    out.append((name, p))
        except OSError:
            continue
    return out


# Onde instalar o aplicativo de cada nuvem e entrar na conta: os mesmos endereços oficiais do Prumo PDF
# (páginas de ajuda do Google, Apple, Microsoft e Dropbox, conferidas em 28/10/2026).
CLOUD_APPS = [
    {"name": "OneDrive", "app": "OneDrive (já vem no Windows 11)",
     "url": "https://www.microsoft.com/microsoft-365/onedrive/download"},
    {"name": "Google Drive", "app": "Google Drive para computador",
     "url": "https://support.google.com/drive/answer/10838124"},
    {"name": "iCloud Drive", "app": "iCloud para Windows",
     "url": "https://www.microsoft.com/store/apps/9PKTQ5699M62"},
    {"name": "Dropbox", "app": "Dropbox para computador",
     "url": "https://www.dropbox.com/install"},
]


def cloud_app(name: str) -> dict | None:
    return next((c for c in CLOUD_APPS if c["name"] == name), None)


def onedrive_exe() -> Path | None:
    """O OneDrive instalado (abrir o programa mostra a tela de entrar na conta)."""
    for base in (os.environ.get("LOCALAPPDATA"), os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
        if not base:
            continue
        for sub in (("Microsoft", "OneDrive", "OneDrive.exe"), ("Microsoft OneDrive", "OneDrive.exe")):
            p = Path(base).joinpath(*sub)
            if p.is_file():
                return p
    return None


def cloud_of(path: Path, clouds: list[tuple[str, Path]] | None = None) -> str | None:
    """Nome da nuvem que sincroniza esta pasta (ou None, se for só deste computador)."""
    try:
        target = Path(path).resolve()
    except OSError:
        return None
    for name, p in (clouds if clouds is not None else cloud_folders()):
        try:
            base = p.resolve()
        except OSError:
            continue
        if target == base or base in target.parents:
            return name
    return None


# --- Sincronização ------------------------------------------------------------------------------------

class SyncError(Exception):
    """Erro com mensagem pronta para o usuário."""


class NeedsVault(SyncError):
    """A pasta da nuvem está num cofre e este computador ainda não tem cofre: adotar o da nuvem (nuvem_ui)."""

    def __init__(self, keyfile: Path):
        super().__init__("Os documentos desta nuvem estão no cofre de outro computador. Para sincronizar, ligue aqui "
                         "o mesmo cofre (com a mesma senha).")
        self.keyfile = keyfile


class OtherVault(SyncError):
    def __init__(self):
        super().__init__("Os documentos desta nuvem estão num cofre diferente do cofre deste computador. Escolha outra "
                         "pasta na nuvem ou use o Got It! com o mesmo cofre nos dois computadores.")


class Downgraded(SyncError):
    """0.6.2 (auditoria N-2): a pasta já estava cifrada com o cofre deste computador e o gotit-nuvem.json passou a
    dizer que não está (ou que está sendo cifrada de novo). Nenhum computador do Got It! faz isso: alguém mexeu na
    pasta para que itens às claras fossem aceitos. Nada é lido nem gravado."""

    def __init__(self):
        super().__init__("A pasta da nuvem foi alterada: ela estava cifrada com o seu cofre e agora diz que não está. "
                         "Por segurança, o Got It! parou de sincronizar com ela. Confira quem tem acesso à sua conta "
                         "da nuvem e escolha uma pasta nova em Ajustes › Nuvem.")


SEALED_KEY = "sync_sealed"          # meta: {"root": pasta da nuvem, "vault": cofre} depois de uma rodada cifrada
MEDIA_GONE_KEY = "sync_media_gone"  # mídias de notas apagadas para sempre, a tirar da nuvem
TOMBSTONE = {"gone": True}          # conteúdo selado do aviso de "apagada" (0.6.2, N-1)


@dataclass
class Result:
    sent: int = 0
    received: int = 0
    conflicts: int = 0
    removed: int = 0
    media_sent: int = 0
    media_received: int = 0
    media_waiting: int = 0
    media_removed: int = 0               # mídias de documentos apagados que saíram da nuvem
    sealed_now: bool = False
    rejected: list = field(default_factory=list)
    received_ids: set = field(default_factory=set)
    exchange_changed: bool = False
    waiting: int = 0                     # 1.0.0: itens da nuvem que não deu para ler nesta rodada (ainda baixando)
    at: float = 0.0


_MEDIA_REF = re.compile(r"(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])")


def _media_refs(doc) -> set[str]:
    """Todo SHA-256 citado numa nota da nuvem, inclusive na cópia nativa que o iPhone guarda em doc["ios"]. De
    propósito é mais largo que model.asset_hashes: serve para nunca tirar da nuvem uma mídia ainda citada."""
    refs = set(_MEDIA_REF.findall(json.dumps(doc, ensure_ascii=False)))
    native = doc.get("ios") if isinstance(doc, dict) else None
    if isinstance(native, dict) and isinstance(native.get("doc"), str):
        refs.update(_MEDIA_REF.findall(base64.b64decode(native["doc"], validate=True).decode("utf-8")))
    return refs


def _sig(*parts) -> str:
    return hashlib.sha256("\x1f".join("" if p is None else str(p) for p in parts).encode("utf-8")).hexdigest()[:32]


def _file_sig(st: os.stat_result) -> str:
    return f"{st.st_mtime_ns}:{st.st_size}"


def _write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _copy_atomic(src: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f".{dest.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        shutil.copyfile(src, tmp)
        os.replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)


class Sync:
    """Sincroniza a biblioteca (Store) com a pasta ``root`` ("…/OneDrive/Got It"). Roda na linha da janela, em
    rodadas curtas: só lê de novo os arquivos da nuvem que mudaram (data e tamanho) desde a última vez."""

    def __init__(self, store: "store_mod.Store", root: Path):
        self.store = store
        self.root = Path(root)
        self.full_done = False                 # a primeira rodada confere todas as mídias
        self.missing: set[str] = set()         # mídias que as notas usam e a nuvem ainda não trouxe

    # ------------------------------------------------------------------ pasta da nuvem
    def manifest(self) -> dict | None:
        p = self.root / MANIFEST
        if not p.exists():
            return None
        if not store_mod._plain_file(p) or p.stat().st_size > 64 * 1024:
            raise SyncError("A pasta da nuvem tem um gotit-nuvem.json estranho (não é um arquivo comum).")
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeDecodeError):
            raise SyncError("O arquivo gotit-nuvem.json da nuvem está danificado.") from None
        if not isinstance(data, dict) or data.get("format") != FORMAT:
            raise SyncError("A pasta escolhida não é uma pasta de nuvem do Got It!.")
        if data.get("version") != VERSION:
            raise SyncError("A pasta da nuvem foi criada por uma versão mais nova do Got It!. Atualize o Got It!.")
        vid = data.get("vault")
        if vid is not None and not (isinstance(vid, str) and len(vid) == 32 and all(c in "0123456789abcdef" for c in vid)):
            raise SyncError("O arquivo gotit-nuvem.json da nuvem está danificado.")
        return data

    def _write_manifest(self, vault_id: str | None, converting: bool = False) -> None:
        data = {"format": FORMAT, "version": VERSION, "vault": vault_id}
        if converting:
            data["converting"] = True
        _write_atomic(self.root / MANIFEST, json.dumps(data, indent=1).encode("utf-8"))

    def state(self) -> str:
        """"novo" (pasta ainda sem Got It!), "ok", "cifrar" (nuvem às claras e cofre ligado aqui: vai ser cifrada),
        "precisa_cofre" ou "outro_cofre"."""
        m = self.manifest()
        if m is None:
            return "novo"
        local = self.store.vault.vault_id if self.store.sealed else None
        cloud = m.get("vault")
        if local is not None and (cloud is None or (cloud == local and m.get("converting"))) and self._was_sealed(local):
            raise Downgraded()
        if cloud is None:
            return "cifrar" if local else "ok"
        if local is None:
            return "precisa_cofre"
        if local != cloud:
            return "outro_cofre"
        return "cifrar" if m.get("converting") else "ok"

    def _root_key(self) -> str:
        return str(self.root.resolve())

    def _was_sealed(self, vault_id: str) -> bool:
        """Esta pasta da nuvem já terminou uma rodada cifrada com este cofre, aqui?"""
        row = self.store.db.execute("SELECT value FROM meta WHERE key=?", (SEALED_KEY,)).fetchone()
        try:
            data = json.loads(row["value"]) if row and row["value"] else None
        except (TypeError, ValueError):
            return False
        return isinstance(data, dict) and data.get("root") == self._root_key() and data.get("vault") == vault_id

    def _mark_sealed(self) -> None:
        value = json.dumps({"root": self._root_key(), "vault": self.store.vault.vault_id})
        with self.store._tx():
            self.store.db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)", (SEALED_KEY, value))

    def cloud_keyfile(self) -> Path:
        return self.root / vault_mod.KEYFILE_NAME

    def _check_dirs(self) -> None:
        for p in (self.root, self.root / NOTES, self.root / FOLDERS, self.root / MEDIA):
            if p.exists() and not store_mod._plain_dir(p):
                raise SyncError(f"“{p.name}” na pasta da nuvem não é uma pasta comum (atalho ou ponto de montagem).")
            p.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------ rodada
    def run(self) -> Result:
        """Uma rodada completa. Trancado, não faz nada (devolve um resultado vazio)."""
        res = Result(at=time.time())
        st = self.store
        if st.closed or st.locked:
            return res
        if not self.root.parent.is_dir():
            raise SyncError("A pasta da nuvem não está mais neste computador (a nuvem foi desconectada?).")
        self._check_dirs()
        self._same_root()
        state = self.state()
        if state == "precisa_cofre":
            raise NeedsVault(self.cloud_keyfile())
        if state == "outro_cofre":
            raise OtherVault()
        if state == "novo":
            if st.sealed:
                _copy_atomic(st.vault.keyfile, self.cloud_keyfile())
            self._write_manifest(st.vault.vault_id if st.sealed else None)
            state = "ok"
        allow_plain = state == "cifrar" or not st.sealed
        if state == "cifrar":
            self._write_manifest(st.vault.vault_id, converting=True)   # computadores sem cofre param aqui
            _copy_atomic(st.vault.keyfile, self.cloud_keyfile())
        st.restore_rejected = []
        self._push_gone(res, allow_plain)
        self._pass("folder", res, allow_plain)
        self._pass("note", res, allow_plain)
        if res.conflicts:
            self._pass("note", res, allow_plain)      # as cópias de conflito já vão nesta rodada
        if state == "cifrar":
            self._seal_cloud(res)
            self._write_manifest(st.vault.vault_id)
            res.sealed_now = True
        self._media(res)
        self._drop_media(res, allow_plain)
        if st.sealed:
            self._push_keyfile()
            res.exchange_changed = self._sync_exchange()
            self._mark_sealed()                       # daqui em diante, esta pasta não volta a aceitar nada às claras
        res.rejected = list(st.restore_rejected)
        self.full_done = True
        return res

    def _same_root(self) -> None:
        """Outra pasta de nuvem (trocou de nuvem): o que foi combinado com a anterior não vale para esta."""
        db, key = self.store.db, str(self.root.resolve())
        row = db.execute("SELECT value FROM meta WHERE key='sync_root'").fetchone()
        if row is None or row["value"] != key:
            with self.store._tx():
                db.execute("DELETE FROM sync_items")
                db.execute("DELETE FROM sync_gone")
                db.execute("DELETE FROM meta WHERE key IN (?, ?)", (SEALED_KEY, MEDIA_GONE_KEY))
                db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('sync_root', ?)", (key,))
            self.full_done = False
            self.missing.clear()

    # ------------------------------------------------------------------ leitura do estado local
    def _known(self, kind: str) -> dict[str, dict]:
        return {r["id"]: dict(r) for r in self.store.db.execute(
            "SELECT id, local_sig, stamp, cloud_sig FROM sync_items WHERE kind=?", (kind,))}

    def _remember(self, kind: str, item_id: str, local_sig, stamp, cloud_sig) -> None:
        self.store.db.execute("INSERT OR REPLACE INTO sync_items(kind, id, local_sig, stamp, cloud_sig) VALUES(?,?,?,?,?)",
                              (kind, item_id, local_sig, stamp, cloud_sig))

    def _local(self, kind: str) -> dict[str, tuple[str, dict]]:
        db, out = self.store.db, {}
        if kind == "note":
            for r in db.execute("SELECT id, kind, created, updated, revision, folder_id, trashed_at FROM documents"):
                out[r["id"]] = (_sig(r["kind"], r["updated"], r["revision"], r["folder_id"], r["trashed_at"]), dict(r))
        else:
            for r in db.execute("SELECT id, parent_id, pt(name,'folders','name',id) AS name, created FROM folders"):
                out[r["id"]] = (_sig(r["parent_id"], r["name"]), dict(r))
        return out

    def _local_sig(self, kind: str, item_id: str) -> str | None:
        db = self.store.db
        if kind == "note":
            r = db.execute("SELECT kind, updated, revision, folder_id, trashed_at FROM documents WHERE id=?", (item_id,)).fetchone()
            return _sig(r["kind"], r["updated"], r["revision"], r["folder_id"], r["trashed_at"]) if r else None
        r = db.execute("SELECT parent_id, pt(name,'folders','name',id) AS name FROM folders WHERE id=?", (item_id,)).fetchone()
        return _sig(r["parent_id"], r["name"]) if r else None

    def _cloud(self, kind: str) -> dict[str, tuple[Path, str]]:
        folder = self.root / (NOTES if kind == "note" else FOLDERS)
        out = {}
        with os.scandir(folder) as it:
            for entry in it:
                name = entry.name
                if not name.endswith(".json") or not store_mod._valid_id(name[:-5]):
                    continue            # cópias de conflito do programa da nuvem, temporários, lixo
                try:
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    out[name[:-5]] = (Path(entry.path), _file_sig(entry.stat(follow_symlinks=False)))
                except OSError:
                    continue
                if len(out) > MAX_ITEMS:
                    raise SyncError("A pasta da nuvem tem itens demais para ser do Got It!.")
        return out

    def _path(self, kind: str, item_id: str) -> Path:
        return self.root / (NOTES if kind == "note" else FOLDERS) / f"{item_id}.json"

    # ------------------------------------------------------------------ arquivos de item
    def _aad(self, kind: str, item_id: str, stamp: str) -> str:
        return f"{FORMAT}/{kind}/{item_id}/{stamp}"

    def _write_item(self, kind: str, item_id: str, stamp: str, data: dict | None) -> str:
        item = {"format": ITEM_FORMAT, "version": VERSION, "kind": kind, "id": item_id, "stamp": stamp}
        if data is None:
            item["gone"] = True
            if self.store.sealed:                     # 0.6.2 (N-1): o aviso de "apagada" também vai selado
                blob = self.store.vault.seal_value(json.dumps(TOMBSTONE), self._aad(kind, item_id, stamp))
                item["sealed"] = base64.b64encode(blob).decode("ascii")
        elif self.store.sealed:
            blob = self.store.vault.seal_value(json.dumps(data, ensure_ascii=False), self._aad(kind, item_id, stamp))
            item["sealed"] = base64.b64encode(blob).decode("ascii")
        else:
            item["data"] = data
        path = self._path(kind, item_id)
        _write_atomic(path, json.dumps(item, ensure_ascii=False).encode("utf-8"))
        return _file_sig(os.stat(path))

    def _read_item(self, kind: str, item_id: str, path: Path, allow_plain: bool) -> tuple[str, dict | None]:
        """(carimbo, dados ou None se apagado). ValueError se não conferir."""
        if not store_mod._plain_file(path) or path.stat().st_size > MAX_ITEM:
            raise ValueError("arquivo estranho ou grande demais")
        if path.stat().st_size == 0:
            raise OSError("empty")   # 1.0.0: arquivo vazio, ainda sendo gravado ou baixado: fica para a próxima rodada
        item = json.loads(path.read_bytes().decode("utf-8"))
        if not (isinstance(item, dict) and item.get("format") == ITEM_FORMAT and item.get("version") == VERSION
                and item.get("kind") == kind and item.get("id") == item_id):
            raise ValueError("formato")
        stamp = item.get("stamp")
        if not (isinstance(stamp, str) and 0 < len(stamp) <= 40):
            raise ValueError("carimbo")
        gone = item.get("gone") is True
        if gone and "sealed" not in item:
            if not allow_plain:
                # 0.6.2 (N-1): numa nuvem cifrada, um aviso de "apagada" sem selo pode ter sido escrito por qualquer
                # pessoa com acesso à conta (os nomes dos arquivos mostram os ids): não manda nada para a Lixeira.
                raise ValueError("aviso de apagada sem selo numa nuvem cifrada")
            return stamp, None
        if "sealed" in item:
            if not self.store.sealed or not isinstance(item["sealed"], str):
                raise ValueError("cifrado sem cofre")
            try:
                blob = base64.b64decode(item["sealed"], validate=True)
                data = json.loads(self.store.vault.open_value(blob, self._aad(kind, item_id, stamp)))
            except (ValueError, vault_mod.VaultError) as exc:
                raise ValueError("não confere com o cofre") from exc
        else:
            if not allow_plain:
                raise ValueError("às claras numa nuvem cifrada")
            data = item.get("data")
        if data == TOMBSTONE or gone:
            if not (gone and data == TOMBSTONE):
                raise ValueError("aviso de apagada que não confere")
            return stamp, None
        if not isinstance(data, dict):
            raise ValueError("dados")
        return stamp, data

    # ------------------------------------------------------------------ dados de cada item
    def _note_data(self, item_id: str) -> dict:
        st = self.store
        r = st.db.execute("SELECT id, kind, created, updated, revision, folder_id, trashed_at, json FROM documents "
                          "WHERE id=?", (item_id,)).fetchone()
        doc = st._doc_json(r)
        doc.pop("source", None)      # 0.6.2 (N-5): o caminho do .docx neste computador não vai para a nuvem
        return {"kind": r["kind"], "title": doc.get("title") or "", "created": r["created"], "updated": r["updated"],
                "revision": r["revision"], "folder_id": r["folder_id"], "trashed_at": r["trashed_at"], "doc": doc}

    def _folder_data(self, item_id: str) -> dict:
        f = self.store.folder(item_id)
        return {"name": f.name, "parent_id": f.parent_id, "created": f.created}

    def _upload(self, kind: str, item_id: str, stamp: str, res: Result) -> None:
        data = self._note_data(item_id) if kind == "note" else self._folder_data(item_id)
        csig = self._write_item(kind, item_id, stamp, data)
        self._remember(kind, item_id, self._local_sig(kind, item_id), stamp, csig)
        res.sent += 1
        if kind == "note":
            for digest in model.asset_hashes(data["doc"]):
                self._send_media(digest, res)

    def _apply_note(self, item_id: str, data: dict, res: Result) -> bool:
        st = self.store
        r = {"id": item_id, "kind": data.get("kind"), "title": data.get("title"), "created": data.get("created"),
             "updated": data.get("updated"), "json": json.dumps(data.get("doc"), ensure_ascii=False)}
        doc = store_mod._restored_document(r, st.restore_rejected)
        if doc is None:
            return False
        import safehtml
        doc = safehtml.clean_document(doc)
        old = st.db.execute("SELECT id, json FROM documents WHERE id=?", (item_id,)).fetchone()
        if old is not None:              # a ligação com o .docx é deste computador: continua valendo (0.6.2)
            src = st._doc_json(old).get("source")
            if src:
                doc["source"] = src
        folder_id = data.get("folder_id")
        if not (store_mod._valid_id(folder_id) and st.folder(folder_id)):
            folder_id = None
        trashed = data.get("trashed_at") if isinstance(data.get("trashed_at"), str) else None
        try:
            revision = int(data.get("revision") or 0)
        except (TypeError, ValueError):
            revision = 0
        title = st._enc(doc["title"], "documents", "title", item_id)
        payload = st._enc(json.dumps(doc, ensure_ascii=False), "documents", "json", item_id)
        with st._tx():
            cur = st.db.execute("UPDATE documents SET kind=?, title=?, created=?, updated=?, revision=?, json=?, "
                                "folder_id=?, trashed_at=? WHERE id=?",
                                (doc["kind"], title, r["created"], r["updated"], revision, payload, folder_id, trashed,
                                 item_id))
            if cur.rowcount == 0:
                st.db.execute("INSERT INTO documents(id, kind, title, created, updated, revision, json, folder_id, "
                              "trashed_at) VALUES(?,?,?,?,?,?,?,?,?)",
                              (item_id, doc["kind"], title, r["created"], r["updated"], revision, payload, folder_id,
                               trashed))
            st._index(model.normalize(doc))
            st.db.execute("DELETE FROM sync_gone WHERE kind='note' AND id=?", (item_id,))
        for digest in model.asset_hashes(doc):
            if isinstance(digest, str) and store_mod.ASSET_DIGEST.match(digest) and not st.asset_path(digest):
                self.missing.add(digest)
        res.received_ids.add(item_id)
        return True

    def _apply_folder(self, item_id: str, data: dict, parents: dict) -> bool:
        st = self.store
        name, created = data.get("name"), data.get("created")
        if not (isinstance(name, str) and name.strip() and isinstance(created, str)):
            st.restore_rejected.append(f"pasta {item_id[:40]!r}")
            return False
        enc = st._enc(name.strip()[:200], "folders", "name", item_id)
        if st.db.execute("UPDATE folders SET name=? WHERE id=?", (enc, item_id)).rowcount == 0:
            st.db.execute("INSERT INTO folders(id, parent_id, name, created) VALUES(?,?,?,?)",
                          (item_id, None, enc, created[:40]))
        parent = data.get("parent_id")
        parents[item_id] = parent if store_mod._valid_id(parent) else None
        st.db.execute("DELETE FROM sync_gone WHERE kind='folder' AND id=?", (item_id,))
        return True

    def _set_parents(self, parents: dict) -> None:
        st = self.store
        for fid, parent in parents.items():
            if parent is not None and (parent == fid or not st.folder(parent)
                                       or any(f.id == fid for f in st.folder_path(parent))):
                parent = None          # pasta que não existe aqui ou que faria uma volta: fica na raiz
            st.db.execute("UPDATE folders SET parent_id=? WHERE id=?", (parent, fid))

    def _remove_local(self, kind: str, item_id: str, res: Result) -> None:
        """Apagada em outro computador: nota vai para a Lixeira; pasta some e o conteúdo sobe (como delete_folder)."""
        st = self.store
        if kind == "note":
            info = st.info(item_id)
            if info and not info.trashed_at:
                st.trash(item_id)
                res.removed += 1
            return
        f = st.folder(item_id)
        if f:
            with st._tx():
                st.db.execute("UPDATE documents SET folder_id=? WHERE folder_id=?", (f.parent_id, item_id))
                st.db.execute("UPDATE folders SET parent_id=? WHERE parent_id=?", (f.parent_id, item_id))
                st.db.execute("DELETE FROM folders WHERE id=?", (item_id,))
            res.removed += 1

    def _conflict_copy(self, data: dict, res: Result) -> None:
        """A versão que perdeu (editada dos dois lados) vira uma nota nova, na mesma pasta."""
        st = self.store
        doc = data.get("doc")
        r = {"id": doc.get("id") if isinstance(doc, dict) else None, "kind": data.get("kind"),
             "title": data.get("title"), "created": data.get("created"), "updated": data.get("updated"),
             "json": json.dumps(doc, ensure_ascii=False)}
        doc = store_mod._restored_document(r, st.restore_rejected)
        if doc is None:
            return
        import safehtml
        doc = safehtml.clean_document(doc)
        doc["id"] = model.new_id()
        import i18n
        doc["title"] = i18n.trf("{} (conflito {})", doc.get('title') or model.words(doc).Noun,
                                f"{i18n.fmt_date()} {i18n.fmt_time()}")[:200]
        folder = data.get("folder_id") if store_mod._valid_id(data.get("folder_id")) and st.folder(data.get("folder_id")) else None
        st.create(doc, folder)
        res.conflicts += 1

    # ------------------------------------------------------------------ passada por tipo
    def _push_gone(self, res: Result, allow_plain: bool) -> None:
        st = self.store
        for g in st.db.execute("SELECT kind, id, at FROM sync_gone").fetchall():
            kind, item_id = g["kind"], g["id"]
            k = st.db.execute("SELECT cloud_sig FROM sync_items WHERE kind=? AND id=?", (kind, item_id)).fetchone()
            path = self._path(kind, item_id)
            try:
                now_sig = _file_sig(os.stat(path)) if path.exists() else None
            except OSError:
                now_sig = None
            if k is not None and now_sig is not None and now_sig != k["cloud_sig"]:
                # mudou na nuvem depois que foi apagada aqui: a versão da nuvem volta na passada normal
                st.db.execute("DELETE FROM sync_gone WHERE kind=? AND id=?", (kind, item_id))
                continue
            if kind == "note" and now_sig is not None:
                try:
                    data = self._read_item(kind, item_id, path, allow_plain)[1]
                    refs = _media_refs(data.get("doc")) if data is not None else set()
                except OSError:
                    res.waiting += 1                   # só na nuvem, sem internet: o aviso vai quando der para ler
                    continue
                except ValueError:
                    refs = set()                       # arquivo estranho: vai só o aviso, nenhuma mídia é tirada
                if refs:                               # antes do aviso: se a rodada parar no meio, nada se perde
                    self._set_media_gone(self._media_gone() | {st._akey(d) for d in refs})
            stamp = max(g["at"], model.now_iso())
            csig = self._write_item(kind, item_id, stamp, None)
            self._remember(kind, item_id, "gone", stamp, csig)
            st.db.execute("DELETE FROM sync_gone WHERE kind=? AND id=?", (kind, item_id))
            res.sent += 1

    def _pass(self, kind: str, res: Result, allow_plain: bool) -> None:
        st = self.store
        known, local, cloud = self._known(kind), self._local(kind), self._cloud(kind)
        parents: dict = {}
        for item_id in sorted(set(local) | set(cloud)):
            k = known.get(item_id)
            lsig, lrow = local.get(item_id, (None, None))
            path, csig = cloud.get(item_id, (None, None))
            local_changed = lsig is not None and (k is None or k["local_sig"] != lsig)
            cloud_changed = csig is not None and (k is None or k["cloud_sig"] != csig)
            stamp, data = None, None
            if cloud_changed:
                try:
                    stamp, data = self._read_item(kind, item_id, path, allow_plain)
                except OSError:
                    # 1.0.0: arquivo que o programa da nuvem ainda não baixou (só na nuvem, sem internet) ou que está
                    # em uso. Antes caía em "mudou só aqui" e a versão daqui sobrescrevia a do outro aparelho sem
                    # cópia de conflito. Agora o item fica para a próxima rodada, sem combinar nada.
                    res.waiting += 1
                    continue
                except (ValueError, UnicodeDecodeError):
                    st.restore_rejected.append(f"{'documento' if kind == 'note' else 'pasta'} {item_id[:40]!r} da nuvem")
                    cloud_changed = False
                    stamp = None
                if stamp is not None and k is not None and stamp == k["stamp"]:
                    cloud_changed = False                     # o mesmo conteúdo, só a data do arquivo mudou
                    self._remember(kind, item_id, k["local_sig"], k["stamp"], csig)
            if not local_changed and not cloud_changed:
                continue
            if local_changed and not cloud_changed:
                self._upload(kind, item_id, self._local_stamp(kind, lrow, k), res)
                continue
            # a nuvem mudou
            if not local_changed or lsig is None:
                self._take_cloud(kind, item_id, stamp, data, csig, res, parents)
                continue
            # mudou dos dois lados (ou existe dos dois lados e nunca foi sincronizada)
            mine = self._local_stamp(kind, lrow, k)
            if kind == "note" and data is not None and k is None and self._same_note(item_id, data):
                self._remember(kind, item_id, lsig, stamp, csig)
                continue
            if stamp > mine:
                if kind == "note" and data is not None and self._content_differs(item_id, data):
                    self._conflict_copy(self._note_data(item_id), res)
                self._take_cloud(kind, item_id, stamp, data, csig, res, parents)
            else:
                if kind == "note" and data is not None and self._content_differs(item_id, data):
                    self._conflict_copy(data, res)
                self._upload(kind, item_id, max(mine, self._after(stamp)), res)
        if kind == "folder":
            self._set_parents(parents)
            for fid in parents:
                k = st.db.execute("SELECT stamp, cloud_sig FROM sync_items WHERE kind='folder' AND id=?", (fid,)).fetchone()
                if k is not None:
                    self._remember("folder", fid, self._local_sig("folder", fid), k["stamp"], k["cloud_sig"])

    @staticmethod
    def _after(stamp: str) -> str:
        now = model.now_iso()
        return now if now > stamp else stamp + "+"

    @staticmethod
    def _local_stamp(kind: str, row: dict | None, k: dict | None) -> str:
        """Quando mudou aqui: a data de edição ou da Lixeira, se for depois da última sincronização; senão,
        agora (mudança de pasta ou de nome de pasta, que não têm data própria)."""
        last = (k or {}).get("stamp") or ""
        if kind == "note" and row:
            t = max(row.get("updated") or "", row.get("trashed_at") or "")
            if t > last:
                return t
        return Sync._after(last) if last else model.now_iso()

    def _take_cloud(self, kind, item_id, stamp, data, csig, res, parents) -> None:
        if data is None:
            self._remove_local(kind, item_id, res)
            self._remember(kind, item_id, self._local_sig(kind, item_id) or "gone", stamp, csig)
            return
        ok = self._apply_note(item_id, data, res) if kind == "note" else self._apply_folder(item_id, data, parents)
        if ok:
            res.received += 1
            self._remember(kind, item_id, self._local_sig(kind, item_id), stamp, csig)

    def _same_note(self, item_id: str, data: dict) -> bool:
        mine = self._note_data(item_id)
        return all(mine.get(k) == data.get(k) for k in ("updated", "revision", "folder_id", "trashed_at"))

    def _content_differs(self, item_id: str, data: dict) -> bool:
        info = self.store.info(item_id)
        if info is None:
            return False
        mine = self._note_data(item_id)
        theirs = data.get("doc")
        if isinstance(theirs, dict) and "source" in theirs:     # nuvem gravada pela 0.6.0/0.6.1
            theirs = {k: v for k, v in theirs.items() if k != "source"}
        return json.dumps(mine.get("doc"), sort_keys=True) != json.dumps(theirs, sort_keys=True)

    # ------------------------------------------------------------------ cofre na nuvem
    def _seal_cloud(self, res: Result) -> None:
        """A nuvem estava às claras e este computador tem o cofre: tudo é regravado cifrado e as mídias às claras
        saem da pasta (a nuvem pode guardar versões antigas: o aviso fica em nuvem_ui)."""
        st = self.store
        for kind in ("folder", "note"):
            known = self._known(kind)
            for item_id in self._local(kind):
                k = known.get(item_id) or {}
                stamp = k.get("stamp") or model.now_iso()
                csig = self._write_item(kind, item_id, stamp, self._note_data(item_id) if kind == "note"
                                        else self._folder_data(item_id))
                self._remember(kind, item_id, self._local_sig(kind, item_id), stamp, csig)
            for item_id, (path, _) in self._cloud(kind).items():
                try:
                    item = json.loads(path.read_bytes().decode("utf-8"))
                except (OSError, ValueError, UnicodeDecodeError):
                    continue
                if isinstance(item, dict) and "data" in item:
                    path.unlink(missing_ok=True)       # às claras e sem a nota aqui (recusada): não fica na nuvem
                elif isinstance(item, dict) and item.get("gone") is True and "sealed" not in item \
                        and isinstance(item.get("stamp"), str) and 0 < len(item["stamp"]) <= 40:
                    self._write_item(kind, item_id, item["stamp"], None)    # aviso de apagada: selado (0.6.2)
        # 1.0.0: antes de tirar as mídias às claras, recebe as que ainda faltam aqui (fotos de outro aparelho sem
        # cofre, que ainda não chegaram). Antes elas eram apagadas da nuvem sem chegar a lugar nenhum.
        self._media(res)
        self.full_done = False                         # _media manda as mídias cifradas logo em seguida
        used = self._used_media()
        media = self.root / MEDIA
        for p in media.glob("*/*"):
            m = store_mod.ASSET_NAME.match(p.name)
            if m and store_mod._plain_file(p) and (st.asset_path(m.group(1)) or m.group(1) not in used):
                p.unlink(missing_ok=True)

    def _push_keyfile(self) -> None:
        """Senha ou chave de recuperação trocada aqui: a nuvem leva o arquivo de chaves novo (mesmo cofre)."""
        local, cloud = self.store.vault.keyfile, self.cloud_keyfile()
        try:
            if cloud.exists() and local.read_bytes() == cloud.read_bytes():
                return
            if cloud.exists() and os.stat(cloud).st_mtime > os.stat(local).st_mtime:
                return                                 # trocada em outro computador depois: fica a de lá
            if cloud.exists() and vault_mod.Vault.load(cloud).vault_id != self.store.vault.vault_id:
                return
            _copy_atomic(local, cloud)
        except (OSError, vault_mod.VaultError):
            pass

    # ------------------------------------------------------------------ conexões dos envios cifrados
    EXCHANGE_NAME = "troca.gotit"

    def _sync_exchange(self) -> bool:
        """0.6.4: as chaves de troca (envios cifrados com o Prumo PDF) vão pela nuvem, seladas pelo cofre, como o
        arquivo de chaves. Os computadores e iPhones com o mesmo cofre usam a mesma identidade: o Prumo guarda um
        parceiro por cofre, e duas identidades no mesmo cofre se derrubariam. Ficam as chaves da nuvem (todas
        convergem para ela) e os dois registros se juntam (envelope.Identity.merge). Desde a 0.6.5 (auditoria
        A-6) não vale mais "a cópia gravada por último": cada desconexão fica no registro e vence o pareamento
        mais antigo, então uma cópia antiga reposta na nuvem não reconecta um Prumo desconectado. Devolve True
        se a cópia deste computador mudou."""
        import envelope
        v = self.store.vault
        local, cloud = self.store.data_dir / self.EXCHANGE_NAME, self.root / self.EXCHANGE_NAME
        try:
            lb = local.read_bytes() if local.is_file() else None
            cb = cloud.read_bytes() if cloud.is_file() else None
            if lb == cb:
                return False
            if cb is None:
                _write_atomic(cloud, lb)
                return False
            mine = envelope.Identity.from_bytes(v.open_blob(lb, "troca")) if lb is not None else None
            theirs = envelope.Identity.from_bytes(v.open_blob(cb, "troca"))
        except Exception:  # noqa: BLE001 - registro danificado ou de outro cofre: fica como está
            return False
        merged = merge_identities(theirs, mine)
        changed_cloud = merged.to_bytes() != theirs.to_bytes()
        changed_local = mine is None or merged.to_bytes() != mine.to_bytes()
        try:
            if changed_cloud:
                _write_atomic(cloud, v.seal_blob(merged.to_bytes(), "troca"))
            if changed_local:
                _write_atomic(local, v.seal_blob(merged.to_bytes(), "troca") if changed_cloud else cb)
        except OSError:
            return False
        return changed_local

    # ------------------------------------------------------------------ mídias
    def _media_dest(self, local: Path) -> Path:
        return self.root / MEDIA / local.parent.name / local.name

    def _send_media(self, digest: str, res: Result) -> None:
        if not isinstance(digest, str) or not store_mod.ASSET_DIGEST.match(digest):
            return
        if getattr(self, "_media_budget", 0) <= 0:
            self.full_done = False                     # o resto vai na próxima rodada
            return
        local = self.store.asset_path(digest)
        if local is None or not store_mod._plain_file(local):
            return
        if self.store.sealed and local.suffix != vault_mod.EXT:
            return                                     # mídia ainda às claras (cofre sendo ligado): nunca vai assim
        dest = self._media_dest(local)
        if dest.exists():
            return
        try:
            _copy_atomic(local, dest)
            self._media_budget -= local.stat().st_size
            res.media_sent += 1
        except OSError:
            self.full_done = False

    def _media(self, res: Result) -> None:
        st = self.store
        self._media_budget = MEDIA_PER_RUN
        if not self.full_done:
            used = self._used_media()
            for digest in sorted(used):
                self._send_media(digest, res)
            self.missing |= {d for d in used if isinstance(d, str) and store_mod.ASSET_DIGEST.match(d)
                             and not st.asset_path(d)}
        self.missing = {d for d in self.missing if not st.asset_path(d)}
        if self.missing:
            st._restore_vault = st.vault if st.sealed else None
            before = set(self.missing)
            st._restore_assets(self.root / MEDIA, before)
            self.missing = {d for d in before if not st.asset_path(d)}
            res.media_received += len(before) - len(self.missing)
        res.media_waiting = len(self.missing)

    def _cloud_gone(self, item_id: str) -> bool:
        """A nuvem já diz que esta nota foi apagada para sempre em outro aparelho?"""
        try:
            item = json.loads(self._path("note", item_id).read_bytes().decode("utf-8"))
        except (OSError, ValueError):
            return False
        return isinstance(item, dict) and item.get("gone") is True

    def _used_media(self) -> set[str]:
        """As mídias que este computador mantém na nuvem: as das notas e as da galeria, menos as das notas que só
        estão na Lixeira daqui porque foram apagadas para sempre em outro aparelho (senão a primeira rodada de cada
        abertura as mandaria de volta). Se a nota for restaurada, ela sobe de novo com as mídias."""
        st = self.store
        used = set(st.band_assets())
        for r in st.db.execute("SELECT id, json, trashed_at FROM documents").fetchall():
            if not (r["trashed_at"] and self._cloud_gone(r["id"])):
                used |= model.asset_hashes(st._doc_json(r))
        return used

    def _media_gone(self) -> set[str]:
        """Mídias de notas apagadas para sempre, a conferir (nome na nuvem: SHA-256, ou HMAC com o cofre)."""
        row = self.store.db.execute("SELECT value FROM meta WHERE key=?", (MEDIA_GONE_KEY,)).fetchone()
        try:
            data = json.loads(row["value"]) if row and row["value"] else []
        except (TypeError, ValueError):
            return set()
        return {k for k in data if isinstance(k, str) and store_mod.ASSET_DIGEST.match(k)} if isinstance(data, list) else set()

    def _set_media_gone(self, keys: set[str]) -> None:
        db = self.store.db
        if keys:
            db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)", (MEDIA_GONE_KEY, json.dumps(sorted(keys))))
        else:
            db.execute("DELETE FROM meta WHERE key=?", (MEDIA_GONE_KEY,))

    def _drop_media(self, res: Result, allow_plain: bool) -> None:
        """Tira da nuvem as mídias das notas apagadas para sempre que nenhuma outra nota usa. Só apaga depois de ler
        todas as notas da nuvem: se uma não puder ser lida agora, nada sai e a conferência fica para depois. Mídias
        que não eram de uma nota apagada (da galeria de outro computador, por exemplo) nunca são tocadas."""
        st, files = self.store, {}
        gone = self._media_gone()
        if not gone:
            return
        for key in gone:
            folder = self.root / MEDIA / key[:2]
            if store_mod._plain_dir(folder):
                found = [p for p in folder.iterdir() if p.name.split(".")[0] == key and store_mod._plain_file(p)]
                if found:
                    files[key] = found
        if files:
            used = {st._akey(d) for d in self._used_media()}
            try:
                for item_id, (path, _) in self._cloud("note").items():
                    data = self._read_item("note", item_id, path, allow_plain)[1]
                    if data is not None:
                        used |= {st._akey(d) for d in _media_refs(data.get("doc"))}
            except (OSError, ValueError):
                return
        left = set()
        for key, found in files.items():
            if key in used:
                continue                               # se a outra nota for apagada, a mídia volta para a lista
            for p in found:
                try:
                    p.unlink()
                    res.media_removed += 1
                except OSError:
                    left.add(key)                      # em uso pelo programa da nuvem: tenta na próxima rodada
        self._set_media_gone(left)


def merge_identities(cloud, local):
    """As chaves da nuvem; parceiros e desconexões dos dois lados (envelope.Identity.merge)."""
    import envelope
    return envelope.Identity.merge(cloud, local)
