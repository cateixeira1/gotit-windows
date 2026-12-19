"""Biblioteca do Got It!: notas e Teias (JSON no SQLite), pastas, Lixeira, busca (FTS5, sem
acentos nem maiúsculas), ligações entre notas e mídias guardadas por SHA-256.

Com o cofre (0.4.0, vault.py), o conteúdo e o título das notas, o nome das pastas e as mídias ficam cifrados
no disco; o índice de busca e as ligações entre notas passam a existir só na memória (tabelas temporárias
do SQLite, que têm prioridade sobre as do arquivo) e são refeitos ao destrancar. As consultas leem títulos e
nomes pela função pt(), que decifra (e devolve o texto como está quando não há cofre)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

import model
import vault as vault_mod

SCHEMA_VERSION = 3
SEARCH_INDEX_VERSION = 1


@dataclass
class NoteInfo:
    id: str
    kind: str
    title: str
    created: str
    updated: str
    revision: int
    folder_id: str | None
    trashed_at: str | None = None

    @property
    def is_web(self) -> bool:
        return self.kind == "web"


@dataclass
class Folder:
    id: str
    parent_id: str | None
    name: str
    created: str


@dataclass
class SearchHit:
    doc_id: str
    title: str
    kind: str
    part: str
    snippet: str
    count: int
    folder_id: str | None


def _row_id(doc_id: str, part: str) -> int:
    """Número fixo de cada trecho no índice (FNV-1a de 63 bits), para trocar ou apagar sem
    varrer o índice inteiro."""
    h = 0xcbf29ce484222325
    for byte in f"{doc_id}/{part}".encode():
        h ^= byte
        h = (h * 0x100000001b3) & 0xFFFFFFFFFFFFFFFF
    return h & 0x7FFFFFFFFFFFFFFF or 1


BANDS_KEY = "bands"
BANDS_GALLERY_MAX = 200


def clean_bands(data) -> dict:
    """Galeria e padrões de cabeçalho e rodapé conferidos (vêm do banco ou de uma cópia de segurança)."""
    out = {"gallery": [], "header": None, "footer": None}
    if not isinstance(data, dict):
        return out
    seen: set[str] = set()
    for item in data.get("gallery") or []:
        if not isinstance(item, dict) or len(out["gallery"]) >= BANDS_GALLERY_MAX:
            continue
        digest = item.get("digest")
        if not isinstance(digest, str) or not ASSET_DIGEST.match(digest) or digest in seen:
            continue
        seen.add(digest)
        name = item.get("name") if isinstance(item.get("name"), str) else ""
        out["gallery"].append({"id": item["id"] if _valid_id(item.get("id")) else digest[:32], "digest": digest,
                               "name": name.strip()[:80] or "Imagem"})
    out["header"] = model.clean_band(data.get("header"))
    out["footer"] = model.clean_band(data.get("footer"))
    return out


class RestoreError(Exception):
    """Cópia de segurança recusada (danificada, de outro formato ou fora dos limites)."""


# Limites da restauração (G11): bem acima do que uma biblioteca real tem, abaixo do que trava o app.
RESTORE_LIMITS = {
    "db_bytes": 4 << 30,               # gotit.sqlite da cópia
    "notes": 100_000,
    "folders": 10_000,
    "json_bytes": 64 << 20,            # uma nota
    "asset_bytes": 16 << 30,           # uma mídia (vídeo longo)
    "assets_total_bytes": 512 << 30,
}
ASSET_DIGEST = re.compile(r"^[0-9a-f]{64}$")
ASSET_NAME = re.compile(r"^([0-9a-f]{64})(\.[A-Za-z0-9]{1,5})?$")
ASSET_EXTENSIONS = {"", ".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp", ".tif", ".tiff", ".heic", ".heif", ".avif",
                    ".pdf", ".mp4", ".mov", ".m4v", ".avi", ".wmv", ".mkv", ".webm",
                    ".m4a", ".mp3", ".wav", ".aac", ".wma", ".ogg", ".flac", ".opus"}
_ID = re.compile(r"^[0-9A-Za-z][0-9A-Za-z_-]{0,63}$")
_REPARSE_POINT = 0x400                 # FILE_ATTRIBUTE_REPARSE_POINT (atalhos de pasta, links)
_CLOUD_TAG, _CLOUD_TAG_MASK = 0x9000001A, 0xFFFF0FFF   # IO_REPARSE_TAG_CLOUD..CLOUD_F (OneDrive, iCloud)


def _valid_id(value) -> bool:
    return isinstance(value, str) and bool(_ID.match(value))


def _not_link(path: Path) -> bool:
    try:
        st = os.lstat(path)
    except OSError:
        return False
    import stat as _stat
    if _stat.S_ISLNK(st.st_mode):
        return False
    if getattr(st, "st_file_attributes", 0) & _REPARSE_POINT:
        # 1.0.0: OneDrive e iCloud para Windows guardam os arquivos e pastas como "espaços reservados" da API de
        # arquivos na nuvem do Windows, que são pontos de nova análise com a marca IO_REPARSE_TAG_CLOUD(_1.._F).
        # Não são atalhos nem pontos de montagem: são aceitos. Os outros (links, junções) continuam recusados.
        return (getattr(st, "st_reparse_tag", 0) & _CLOUD_TAG_MASK) == _CLOUD_TAG
    return True


def _plain_file(path: Path) -> bool:
    return _not_link(path) and path.is_file()


def _plain_dir(path: Path) -> bool:
    return _not_link(path) and path.is_dir()


def _restored_document(r, rejected: list) -> dict | None:
    """Nota da cópia, conferida; None (e o motivo em ``rejected``) se não tiver o formato do Got It!."""
    label = f"documento {str(r['id'])[:40]!r}"
    raw = r["json"]
    if not (_valid_id(r["id"]) and r["kind"] in ("note", "web") and isinstance(raw, str)
            and isinstance(r["created"], str) and isinstance(r["updated"], str) and isinstance(r["title"], str)):
        rejected.append(label)
        return None
    if len(raw) > RESTORE_LIMITS["json_bytes"]:
        rejected.append(label + " (grande demais)")
        return None
    try:
        doc = json.loads(raw)
    except ValueError:
        rejected.append(label)
        return None
    if not isinstance(doc, dict) or doc.get("id") != r["id"] or doc.get("kind", "note") != r["kind"]:
        rejected.append(label)
        return None
    for key, kind in (("blocks", list), ("strokes", list), ("pages", list), ("canvas", dict), ("story", dict)):
        if key in doc and not isinstance(doc[key], kind):
            rejected.append(label)
            return None
    doc["title"] = r["title"][:500]
    doc.pop("source", None)       # 0.5.2: a ligação com um .docx não volta da cópia (ela poderia apontar para outro arquivo)
    return doc


class _SealedStream:
    """Um vault.SealedFile lido como arquivo (read/seek/size), para cifrar de novo sem cópia às claras no disco
    (0.6.2, auditoria N-3: mídias da nuvem e de cópias cifradas)."""

    def __init__(self, f):
        self.f, self.size, self.pos = f, f.size, 0

    def read(self, n: int = -1) -> bytes:
        n = self.size - self.pos if n is None or n < 0 else n
        data = self.f.read_at(self.pos, n)
        self.pos += len(data)
        return data

    def seek(self, pos: int) -> None:
        self.pos = pos


class PlainFile:
    """Mídia sem cofre, com a mesma interface de vault.SealedFile (leitura aos pedaços)."""

    def __init__(self, path: Path):
        self.path = path
        self._f = open(path, "rb")
        self.size = os.fstat(self._f.fileno()).st_size
        self.meta = {"ext": path.suffix.lower()}

    def read_at(self, offset: int, n: int) -> bytes:
        self._f.seek(offset)
        return self._f.read(max(0, min(n, self.size - offset)))

    def read_all(self) -> bytes:
        self._f.seek(0)
        return self._f.read()

    def copy_to(self, dest: Path) -> None:
        self._f.seek(0)
        with open(dest, "wb") as out:
            shutil.copyfileobj(self._f, out, 1 << 20)

    def close(self) -> None:
        self._f.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class Store:
    def __init__(self, data_dir: Path, vault: "vault_mod.Vault | None" = None):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.assets_dir = self.data_dir / "assets"
        self.assets_dir.mkdir(exist_ok=True)
        self.db_path = self.data_dir / "gotit.sqlite"
        self.db = sqlite3.connect(str(self.db_path), isolation_level=None, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("PRAGMA busy_timeout=5000")
        # o que é apagado é sobrescrito com zeros no arquivo (notas apagadas para sempre não ficam no banco)
        self.db.execute("PRAGMA secure_delete=ON")
        self.vault = None
        self._pt_cache: dict[bytes, str] = {}
        self.db.create_function("pt", 4, self._pt_sql, deterministic=True)
        self._migrate()
        if vault is not None:
            self.attach_vault(vault)
        elif vault_mod.Vault.exists(self.data_dir):
            self.db.close()
            raise vault_mod.VaultLocked()

    # ------------------------------------------------------------------ cofre
    @property
    def sealed(self) -> bool:
        return self.vault is not None

    @property
    def locked(self) -> bool:
        return self.vault is not None and not self.vault.unlocked

    def _enc(self, text: str, table: str, field: str, row_id: str):
        if self.vault is None:
            return text
        return self.vault.seal_value(text, f"{table}/{field}/{row_id}")

    def _dec(self, value, table: str, field: str, row_id: str) -> str:
        if not isinstance(value, (bytes, bytearray, memoryview)):
            return value
        key = bytes(value)
        hit = self._pt_cache.get(key)
        if hit is not None:
            return hit
        if self.vault is None:
            raise vault_mod.VaultLocked()
        text = self.vault.open_value(key, f"{table}/{field}/{row_id}")
        if len(self._pt_cache) > 50_000:
            self._pt_cache.clear()
        self._pt_cache[key] = text
        return text

    def _pt_sql(self, value, table, field, row_id):
        try:
            return self._dec(value, table, field, row_id)
        except vault_mod.VaultError:
            return ""

    def _temp_index(self) -> None:
        """Índice de busca e ligações só na memória (o cofre não deixa texto das notas no disco)."""
        self.db.execute("PRAGMA temp_store=MEMORY")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS temp.note_links(source TEXT NOT NULL, target TEXT NOT NULL,
                PRIMARY KEY(source, target));
            CREATE INDEX IF NOT EXISTS temp.mem_note_links_target ON note_links(target);
            CREATE TABLE IF NOT EXISTS temp.search_rows(doc_id TEXT NOT NULL, row INTEGER NOT NULL PRIMARY KEY);
            CREATE INDEX IF NOT EXISTS temp.mem_search_rows_doc ON search_rows(doc_id);
            CREATE VIRTUAL TABLE IF NOT EXISTS temp.search USING fts5(
                doc_id UNINDEXED, part UNINDEXED, title, body, tokenize="unicode61 remove_diacritics 2");
        """)

    def attach_vault(self, v: "vault_mod.Vault", progress=None) -> None:
        """Liga o cofre (já destrancado): cifra o que ainda estiver aberto e refaz o índice na memória."""
        if not v.unlocked:
            raise vault_mod.VaultLocked()
        self.vault = v
        self._temp_index()
        self.seal_everything(progress)
        self.rebuild_index()

    def lock(self) -> None:
        """Tranca: a chave some da memória, junto com os títulos decifrados e o índice de busca."""
        if self.vault is None:
            return
        self.vault.lock()
        self._pt_cache.clear()
        for t in ("search", "search_rows", "note_links"):
            try:
                self.db.execute(f"DELETE FROM temp.{t}")
            except sqlite3.Error:
                pass

    def unlocked_again(self) -> None:
        """Depois de destrancar (a mesma chave voltou): refaz o índice na memória."""
        self.rebuild_index()

    def seal_everything(self, progress=None) -> dict:
        """
        Passa a biblioteca para o cofre: mídias, conteúdo e título das notas, nomes das pastas, cópias
        higienizadas e marcas de origem. Pode ser interrompido e retomado: só o que ainda está aberto é
        cifrado. No fim, o banco é reescrito (VACUUM) para não sobrar texto das notas no espaço livre.
        """
        v = self.vault
        stats = {"assets": 0, "notes": 0}
        plain = [p for p in self.assets_dir.glob("*/*") if p.is_file() and ASSET_NAME.match(p.name)]
        for i, p in enumerate(plain):
            digest = ASSET_NAME.match(p.name).group(1)
            dest = self._sealed_asset_file(digest)
            if not dest.exists():
                v.seal_file(p, dest, {"ext": p.suffix.lower()})
            p.unlink()
            stats["assets"] += 1
            if progress:
                progress(i + 1, len(plain))
        changed = False
        with self._tx():
            for r in self.db.execute("SELECT id, title, json FROM documents WHERE typeof(json)='text' "
                                     "OR typeof(title)='text'").fetchall():
                self.db.execute("UPDATE documents SET title=?, json=? WHERE id=?",
                                (self._enc(self._dec(r["title"], "documents", "title", r["id"]), "documents", "title", r["id"]),
                                 self._enc(self._dec(r["json"], "documents", "json", r["id"]), "documents", "json", r["id"]),
                                 r["id"]))
                stats["notes"] += 1
                changed = True
            for r in self.db.execute("SELECT id, name FROM folders WHERE typeof(name)='text'").fetchall():
                self.db.execute("UPDATE folders SET name=? WHERE id=?", (self._enc(r["name"], "folders", "name", r["id"]), r["id"]))
                changed = True
            for r in self.db.execute("SELECT * FROM clean_assets WHERE typeof(clean)='text' OR clean IS NULL "
                                     "AND original GLOB '[0-9a-f]*'").fetchall():
                if self._akey(r["original"]) == r["original"]:
                    continue
                self.db.execute("DELETE FROM clean_assets WHERE original=?", (r["original"],))
                key = self._akey(r["original"])
                clean = self._enc(r["clean"], "clean_assets", "clean", key) if r["clean"] else None
                self.db.execute("INSERT OR REPLACE INTO clean_assets(original, clean, status, detail, at) VALUES(?,?,?,?,?)",
                                (key, clean, r["status"], "", r["at"]))
                changed = True
            for r in self.db.execute("SELECT digest, zone FROM asset_zone WHERE typeof(zone)='text'").fetchall():
                self.db.execute("DELETE FROM asset_zone WHERE digest=?", (r["digest"],))
                key = self._akey(r["digest"])
                self.db.execute("INSERT OR REPLACE INTO asset_zone(digest, zone) VALUES(?,?)",
                                (key, self._enc(r["zone"], "asset_zone", "zone", key)))
                changed = True
            for t in ("search", "search_rows", "note_links"):
                if self.db.execute(f"SELECT 1 FROM main.{t} LIMIT 1").fetchone():
                    self.db.execute(f"DELETE FROM main.{t}")
                    changed = True
            r = self.db.execute("SELECT value FROM meta WHERE key=? AND typeof(value)='text'", (BANDS_KEY,)).fetchone()
            if r is not None:
                self.db.execute("UPDATE meta SET value=? WHERE key=?",
                                (self._enc(r["value"], "meta", "value", BANDS_KEY), BANDS_KEY))
                changed = True
            self.db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('vault', ?)", (v.vault_id,))
        if changed:
            self.compact()
        for name in ("semantic.sqlite", "semantic.sqlite-wal", "semantic.sqlite-shm"):
            try:
                (self.data_dir / name).unlink()           # o índice da busca por sentido é refeito, cifrado
            except OSError:
                pass
        return stats

    # ------------------------------------------------------------------ esquema
    def _migrate(self) -> None:
        version = self.db.execute("PRAGMA user_version").fetchone()[0]
        if version >= SCHEMA_VERSION:
            return
        # executescript faz o próprio COMMIT: a transação vai dentro do script
        self.db.executescript(f"""
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS folders(
                    id TEXT PRIMARY KEY, parent_id TEXT REFERENCES folders(id) ON DELETE SET NULL,
                    name TEXT NOT NULL, created TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS documents(
                    id TEXT PRIMARY KEY, kind TEXT NOT NULL, title TEXT NOT NULL,
                    created TEXT NOT NULL, updated TEXT NOT NULL, revision INTEGER NOT NULL,
                    json TEXT NOT NULL, folder_id TEXT REFERENCES folders(id) ON DELETE SET NULL,
                    trashed_at TEXT, opened_at TEXT);
                CREATE INDEX IF NOT EXISTS documents_folder ON documents(folder_id);
                CREATE TABLE IF NOT EXISTS note_links(
                    source TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
                    target TEXT NOT NULL, PRIMARY KEY(source, target));
                CREATE INDEX IF NOT EXISTS note_links_target ON note_links(target);
                CREATE TABLE IF NOT EXISTS search_rows(
                    doc_id TEXT NOT NULL, row INTEGER NOT NULL PRIMARY KEY);
                CREATE INDEX IF NOT EXISTS search_rows_doc ON search_rows(doc_id);
                CREATE VIRTUAL TABLE IF NOT EXISTS search USING fts5(
                    doc_id UNINDEXED, part UNINDEXED, title, body,
                    tokenize="unicode61 remove_diacritics 2");
                CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
                -- 0.3.0 (etapa 2): a cópia higienizada de cada mídia recebida (o que a janela de fato lê) e a
                -- situação dela; e a marca "baixado da internet" (Zone.Identifier) do arquivo original
                CREATE TABLE IF NOT EXISTS clean_assets(
                    original TEXT PRIMARY KEY, clean TEXT, status TEXT NOT NULL, detail TEXT, at REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS asset_zone(digest TEXT PRIMARY KEY, zone TEXT NOT NULL);
                -- 0.6.0 (nuvem.py): o que cada nota e pasta era na última sincronização (assinatura local, carimbo
                -- combinado e assinatura do arquivo da nuvem) e as apagadas para sempre que a nuvem ainda tem
                CREATE TABLE IF NOT EXISTS sync_items(
                    kind TEXT NOT NULL, id TEXT NOT NULL, local_sig TEXT, stamp TEXT, cloud_sig TEXT,
                    PRIMARY KEY(kind, id));
                CREATE TABLE IF NOT EXISTS sync_gone(kind TEXT NOT NULL, id TEXT NOT NULL, at TEXT NOT NULL,
                    PRIMARY KEY(kind, id));
                PRAGMA user_version={SCHEMA_VERSION};
                COMMIT;
            """)

    class _Tx:
        def __init__(self, db):
            self.db = db

        def __enter__(self):
            self.db.execute("BEGIN IMMEDIATE")

        def __exit__(self, exc_type, *_):
            self.db.execute("ROLLBACK" if exc_type else "COMMIT")
            return False

    def _tx(self):
        return Store._Tx(self.db)

    closed = False

    def close(self) -> None:
        self.closed = True
        try:
            self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.Error:
            pass
        self.db.close()

    # ------------------------------------------------------------------ notas
    def create(self, doc: dict, folder_id: str | None = None) -> dict:
        doc = model.normalize(doc)
        with self._tx():
            self.db.execute(
                "INSERT INTO documents(id, kind, title, created, updated, revision, json, folder_id) VALUES(?,?,?,?,?,?,?,?)",
                (doc["id"], doc["kind"], self._enc(doc["title"], "documents", "title", doc["id"]), doc["createdAt"],
                 doc["updatedAt"], doc["revision"],
                 self._enc(json.dumps(doc, ensure_ascii=False), "documents", "json", doc["id"]), folder_id))
            self._index(doc)
        return doc

    def load(self, doc_id: str) -> dict | None:
        row = self.db.execute("SELECT json FROM documents WHERE id=?", (doc_id,)).fetchone()
        return model.normalize(json.loads(self._dec(row["json"], "documents", "json", doc_id))) if row else None

    def _doc_json(self, row) -> dict:
        return json.loads(self._dec(row["json"], "documents", "json", row["id"]))

    def save(self, doc: dict, touch: bool = True) -> dict:
        """Grava a nota inteira e atualiza busca e ligações na mesma transação."""
        doc = dict(doc)
        if touch:
            doc["updatedAt"] = model.now_iso()
        doc["revision"] = int(doc.get("revision", 0)) + 1
        payload = self._enc(json.dumps(doc, ensure_ascii=False), "documents", "json", doc["id"])
        title = self._enc(doc["title"], "documents", "title", doc["id"])
        with self._tx():
            cur = self.db.execute(
                "UPDATE documents SET kind=?, title=?, updated=?, revision=?, json=? WHERE id=?",
                (doc["kind"], title, doc["updatedAt"], doc["revision"], payload, doc["id"]))
            if cur.rowcount == 0:
                self.db.execute(
                    "INSERT INTO documents(id, kind, title, created, updated, revision, json) VALUES(?,?,?,?,?,?,?)",
                    (doc["id"], doc["kind"], title, doc["createdAt"], doc["updatedAt"], doc["revision"], payload))
            self._index(doc)
        return doc

    def rename(self, doc_id: str, title: str) -> None:
        doc = self.load(doc_id)
        if doc:
            doc["title"] = title
            self.save(doc)

    def mark_opened(self, doc_id: str) -> None:
        self.db.execute("UPDATE documents SET opened_at=? WHERE id=?", (model.now_iso(), doc_id))

    def notes_from_file(self, path: str) -> list[NoteInfo]:
        """Notas (fora da Lixeira) abertas a partir deste arquivo do Word."""
        want = str(path).casefold()
        out = []
        for r in self.db.execute("SELECT id, json FROM documents WHERE trashed_at IS NULL").fetchall():
            try:
                src = self._doc_json(r).get("source") or {}      # decifrada, com o cofre
            except Exception:  # noqa: BLE001
                continue
            if str(src.get("path") or "").casefold() == want:
                info = self.info(r["id"])
                if info:
                    out.append(info)
        return out

    def info(self, doc_id: str) -> NoteInfo | None:
        row = self.db.execute(
            "SELECT id, kind, pt(title,'documents','title',id) AS title, created, updated, revision, folder_id, trashed_at FROM documents WHERE id=?",
            (doc_id,)).fetchone()
        return NoteInfo(**dict(row)) if row else None

    def notes(self, kind: str | None = None, folder_id: str | None = "*", trashed: bool = False,
              limit: int | None = None) -> list[NoteInfo]:
        """Mais recentes primeiro (criação ou edição). ``folder_id="*"``: todas as pastas."""
        sql = "SELECT id, kind, pt(title,'documents','title',id) AS title, created, updated, revision, folder_id, trashed_at FROM documents WHERE "
        sql += "trashed_at IS NOT NULL" if trashed else "trashed_at IS NULL"
        args: list = []
        if kind:
            sql += " AND kind=?"
            args.append(kind)
        if folder_id != "*":
            if folder_id is None:
                sql += " AND folder_id IS NULL"
            else:
                sql += " AND folder_id=?"
                args.append(folder_id)
        sql += " ORDER BY trashed_at DESC, max(updated, created) DESC, rowid DESC" if trashed else \
            " ORDER BY max(updated, created) DESC, rowid DESC"
        if limit:
            sql += f" LIMIT {int(limit)}"
        return [NoteInfo(**dict(r)) for r in self.db.execute(sql, args)]

    def last_opened(self) -> str | None:
        row = self.db.execute(
            "SELECT id FROM documents WHERE trashed_at IS NULL AND opened_at IS NOT NULL ORDER BY opened_at DESC LIMIT 1").fetchone()
        return row["id"] if row else None

    # ------------------------------------------------------------------ Lixeira
    def trash(self, doc_id: str) -> None:
        stamp = model.now_iso()
        # dois apagados no mesmo milissegundo não trocam de ordem
        while self.db.execute("SELECT 1 FROM documents WHERE trashed_at=?", (stamp,)).fetchone():
            time.sleep(0.002)
            stamp = model.now_iso()
        self.db.execute("UPDATE documents SET trashed_at=? WHERE id=?", (stamp, doc_id))

    def restore(self, doc_id: str) -> None:
        folder = self.db.execute("SELECT folder_id FROM documents WHERE id=?", (doc_id,)).fetchone()
        exists = folder and folder["folder_id"] and self.folder(folder["folder_id"])
        self.db.execute("UPDATE documents SET trashed_at=NULL, folder_id=? WHERE id=?",
                        (folder["folder_id"] if exists else None, doc_id))

    def delete_forever(self, doc_id: str) -> None:
        with self._tx():
            self._unindex(doc_id)
            self.db.execute("DELETE FROM documents WHERE id=?", (doc_id,))
            self._gone("note", doc_id)

    def _gone(self, kind: str, item_id: str) -> None:
        """Apagada aqui: a sincronização (nuvem.py) avisa a nuvem, se ela já tinha a nota ou a pasta."""
        if self.db.execute("SELECT 1 FROM sync_items WHERE kind=? AND id=?", (kind, item_id)).fetchone():
            self.db.execute("INSERT OR REPLACE INTO sync_gone(kind, id, at) VALUES(?,?,?)", (kind, item_id, model.now_iso()))

    def empty_trash(self) -> int:
        ids = [r["id"] for r in self.db.execute("SELECT id FROM documents WHERE trashed_at IS NOT NULL")]
        for doc_id in ids:
            self.delete_forever(doc_id)
        if ids:
            self.compact()
        return len(ids)

    def compact(self) -> None:
        """Reescreve o banco sem as páginas livres e esvazia o registro de alterações (WAL): trechos de
        notas apagadas não ficam nem no espaço livre do arquivo. Em SSD, o disco pode guardar cópias
        antigas por conta própria; só a cifra (etapa 3) resolve isso."""
        try:
            self.db.execute("INSERT INTO search(search) VALUES('optimize')")
            self.db.execute("VACUUM")
            self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.Error:
            pass

    # ------------------------------------------------------------------ pastas
    def folders(self, parent_id: str | None = "*") -> list[Folder]:
        if parent_id == "*":
            rows = self.db.execute("SELECT id, parent_id, pt(name,'folders','name',id) AS name, created FROM folders ORDER BY 3 COLLATE NOCASE")
        elif parent_id is None:
            rows = self.db.execute("SELECT id, parent_id, pt(name,'folders','name',id) AS name, created FROM folders WHERE parent_id IS NULL ORDER BY 3 COLLATE NOCASE")
        else:
            rows = self.db.execute("SELECT id, parent_id, pt(name,'folders','name',id) AS name, created FROM folders WHERE parent_id=? ORDER BY 3 COLLATE NOCASE", (parent_id,))
        return [Folder(**dict(r)) for r in rows]

    def folder(self, folder_id: str | None) -> Folder | None:
        if not folder_id:
            return None
        row = self.db.execute("SELECT id, parent_id, pt(name,'folders','name',id) AS name, created FROM folders WHERE id=?", (folder_id,)).fetchone()
        return Folder(**dict(row)) if row else None

    def folder_path(self, folder_id: str | None) -> list[Folder]:
        path, seen = [], set()
        while folder_id and folder_id not in seen:
            seen.add(folder_id)
            f = self.folder(folder_id)
            if not f:
                break
            path.insert(0, f)
            folder_id = f.parent_id
        return path

    def folder_count(self, folder_id: str) -> int:
        notes = self.db.execute("SELECT count(*) FROM documents WHERE folder_id=? AND trashed_at IS NULL", (folder_id,)).fetchone()[0]
        subs = self.db.execute("SELECT count(*) FROM folders WHERE parent_id=?", (folder_id,)).fetchone()[0]
        return notes + subs

    def generic_folder_name(self) -> str:
        return model.generic_folder_name([f.name for f in self.folders("*")])

    def create_folder(self, name: str, parent_id: str | None = None, containing: list[str] | None = None) -> Folder:
        """Cria a pasta e, se pedido, já move as notas para dentro, numa transação só: ou a pasta
        existe com elas dentro, ou nada mudou."""
        folder = Folder(model.new_id(), parent_id, name.strip() or self.generic_folder_name(), model.now_iso())
        with self._tx():
            self.db.execute("INSERT INTO folders(id, parent_id, name, created) VALUES(?,?,?,?)",
                            (folder.id, folder.parent_id, self._enc(folder.name, "folders", "name", folder.id), folder.created))
            for doc_id in containing or []:
                self.db.execute("UPDATE documents SET folder_id=? WHERE id=?", (folder.id, doc_id))
        return folder

    def rename_folder(self, folder_id: str, name: str) -> None:
        if name.strip():
            self.db.execute("UPDATE folders SET name=? WHERE id=?",
                            (self._enc(name.strip(), "folders", "name", folder_id), folder_id))

    def delete_folder(self, folder_id: str) -> None:
        """Nunca apaga notas: o conteúdo sobe para a pasta de cima."""
        f = self.folder(folder_id)
        if not f:
            return
        with self._tx():
            self.db.execute("UPDATE documents SET folder_id=? WHERE folder_id=?", (f.parent_id, folder_id))
            self.db.execute("UPDATE folders SET parent_id=? WHERE parent_id=?", (f.parent_id, folder_id))
            self.db.execute("DELETE FROM folders WHERE id=?", (folder_id,))
            self._gone("folder", folder_id)

    def move_note(self, doc_id: str, folder_id: str | None) -> None:
        self.db.execute("UPDATE documents SET folder_id=? WHERE id=?", (folder_id, doc_id))

    def move_folder(self, folder_id: str, parent_id: str | None) -> bool:
        """Uma pasta não vai para dentro dela mesma nem de uma subpasta."""
        if parent_id and (parent_id == folder_id or any(f.id == folder_id for f in self.folder_path(parent_id))):
            return False
        self.db.execute("UPDATE folders SET parent_id=? WHERE id=?", (parent_id, folder_id))
        return True

    # ------------------------------------------------------------------ busca
    def _unindex(self, doc_id: str) -> None:
        rows = [r["row"] for r in self.db.execute("SELECT row FROM search_rows WHERE doc_id=?", (doc_id,))]
        for row in rows:
            self.db.execute("DELETE FROM search WHERE rowid=?", (row,))
        self.db.execute("DELETE FROM search_rows WHERE doc_id=?", (doc_id,))
        self.db.execute("DELETE FROM note_links WHERE source=?", (doc_id,))

    def _index(self, doc: dict) -> None:
        self._unindex(doc["id"])
        parts = model.collect_text(doc) or [("story", "")]
        title = doc.get("title") or ""
        for i, (part, text) in enumerate(parts):
            row = _row_id(doc["id"], part if part != "story" else "story")
            if self.db.execute("SELECT 1 FROM search_rows WHERE row=?", (row,)).fetchone():
                row = _row_id(doc["id"], f"{part}#{i}")
            self.db.execute("INSERT INTO search(rowid, doc_id, part, title, body) VALUES(?,?,?,?,?)",
                            (row, doc["id"], part, title, text))
            self.db.execute("INSERT INTO search_rows(doc_id, row) VALUES(?,?)", (doc["id"], row))
        for target in model.linked_note_ids(doc):
            self.db.execute("INSERT OR IGNORE INTO note_links(source, target) VALUES(?,?)", (doc["id"], target))

    def rebuild_index(self) -> None:
        with self._tx():
            self.db.execute("DELETE FROM search")
            self.db.execute("DELETE FROM search_rows")
            self.db.execute("DELETE FROM note_links")
            for r in self.db.execute("SELECT id, json FROM documents").fetchall():
                self._index(model.normalize(self._doc_json(r)))
            self.db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('search_index', ?)", (str(SEARCH_INDEX_VERSION),))

    @staticmethod
    def fts_query(text: str) -> str:
        """Cada palavra precisa aparecer e pode ser o começo de uma palavra maior."""
        words = re.findall(r"\w+", text, flags=re.UNICODE)
        return " AND ".join(f'"{w}"*' for w in words)

    def search(self, text: str, limit: int = 60) -> list[SearchHit]:
        query = self.fts_query(text)
        if not query:
            return []
        # 0.6.4: o trecho de cada resultado sai depois, só para os documentos mostrados. O snippet() do FTS5 relê
        # a coluna inteira de cada linha encontrada: num documento de 100 páginas levava ~90 ms por linha.
        rows = self.db.execute(
            """SELECT s.rowid AS row, s.doc_id, s.part, pt(d.title,'documents','title',d.id) AS title, d.kind, d.folder_id
               FROM search s JOIN documents d ON d.id = s.doc_id
               WHERE search MATCH ? AND d.trashed_at IS NULL ORDER BY rank LIMIT ?""",
            (query, limit * 4)).fetchall()
        hits: dict[str, SearchHit] = {}
        first_row: dict[str, int] = {}
        for r in rows:
            hit = hits.get(r["doc_id"])
            if hit:
                hit.count += 1
                continue
            if len(hits) >= limit:
                continue
            hits[r["doc_id"]] = SearchHit(r["doc_id"], r["title"], r["kind"], r["part"], "", 1, r["folder_id"])
            first_row[r["doc_id"]] = r["row"]
        words = re.findall(r"\w+", text, flags=re.UNICODE)
        for doc_id, hit in hits.items():
            hit.snippet = self._snippet(first_row[doc_id], words)
        return list(hits.values())

    STOPWORDS = set("""a o as os um uma uns umas de do da dos das em no na nos nas por para pra com sem que qual quais
        quando onde como e ou mas se meu minha meus minhas seu sua seus suas é foi ser estar tem ter há isso isto
        esse essa este esta aquele aquela preciso precisa fazer faz sobre até ao aos à às the and of to in is""".split())

    def search_any(self, text: str, limit: int = 20) -> list[SearchHit]:
        """Qualquer palavra serve (para o assistente achar trechos de uma pergunta em linguagem natural)."""
        words = [w for w in re.findall(r"\w{3,}", text.lower(), flags=re.UNICODE) if w not in self.STOPWORDS]
        if not words:
            return []
        query = " OR ".join(f'"{w}"*' for w in words)
        rows = self.db.execute(
            """SELECT s.rowid AS row, s.doc_id, s.part, pt(d.title,'documents','title',d.id) AS title, d.kind, d.folder_id
               FROM search s JOIN documents d ON d.id = s.doc_id
               WHERE search MATCH ? AND d.trashed_at IS NULL ORDER BY rank LIMIT ?""", (query, limit)).fetchall()
        return [SearchHit(r["doc_id"], r["title"], r["kind"], r["part"], self._snippet(r["row"], words), 1, r["folder_id"])
                for r in rows]

    # Letras com e sem acento, para achar "indenizacao" em "indenização" (o índice ignora acentos).
    _FOLD = {"a": "aáàâãäå", "e": "eéèêë", "i": "iíìîï", "o": "oóòôõö", "u": "uúùûü", "c": "cç", "n": "nñ", "y": "yýÿ"}

    @classmethod
    def _word_pattern(cls, word: str) -> str:
        import unicodedata
        plain = "".join(ch for ch in unicodedata.normalize("NFD", word.casefold()) if not unicodedata.combining(ch))
        return "".join(f"[{cls._FOLD[ch]}]" if ch in cls._FOLD else re.escape(ch) for ch in plain)

    def _snippet(self, row: int, words: list[str], tokens: int = 14) -> str:
        """Como o snippet(..., '[[', ']]', '…', 14) do FTS5: umas 14 palavras em volta da primeira palavra
        procurada, com as encontradas entre [[ ]]. Procura no título e no texto daquela linha do índice."""
        r = self.db.execute("SELECT title, body FROM search WHERE rowid=?", (row,)).fetchone()
        if r is None or not words:
            return ""
        pats = [self._word_pattern(w) for w in words if w]
        find = re.compile(r"(?<!\w)(?:" + "|".join(pats) + r")\w*", re.IGNORECASE | re.UNICODE)
        for text in (r["body"] or "", r["title"] or ""):
            m = find.search(text)
            if not m:
                continue
            # A janela: algumas palavras antes da primeira encontrada, o resto depois.
            spans = [(w.start(), w.end()) for w in re.finditer(r"\w+", text[max(0, m.start() - 400):m.start() + 1200])]
            base = max(0, m.start() - 400)
            spans = [(a + base, b + base) for a, b in spans]
            at = next((i for i, (a, _b) in enumerate(spans) if a >= m.start()), 0)
            lo = max(0, at - 3)
            hi = min(len(spans), lo + tokens)
            start, end = spans[lo][0], spans[hi - 1][1]
            piece = text[start:end]
            piece = find.sub(lambda x: "[[" + x.group(0) + "]]", piece)
            piece = " ".join(piece.split())
            return ("…" if start > 0 else "") + piece + ("…" if end < len(text) else "")
        text = " ".join((r["body"] or r["title"] or "").split()[:tokens])
        return text

    def cited_by(self, doc_id: str) -> list[NoteInfo]:
        rows = self.db.execute(
            """SELECT d.id, d.kind, pt(d.title,'documents','title',d.id) AS title, d.created, d.updated, d.revision, d.folder_id, d.trashed_at
               FROM note_links l JOIN documents d ON d.id = l.source
               WHERE l.target=? AND d.trashed_at IS NULL ORDER BY d.updated DESC""", (doc_id.lower(),))
        return [NoteInfo(**dict(r)) for r in rows]

    # ------------------------------------------------------------------ mídias
    def _akey(self, digest: str) -> str:
        """Chave de uma mídia nas tabelas e no disco: o SHA-256 sem cofre, um HMAC dele com o cofre."""
        return self.vault.asset_name(digest) if self.vault is not None else digest

    def _sealed_asset_file(self, digest: str) -> Path:
        name = self.vault.asset_name(digest)
        return self.assets_dir / name[:2] / (name + vault_mod.EXT)

    def asset_path(self, digest: str | None) -> Path | None:
        """O arquivo da mídia no disco (cifrado, com o cofre) ou None se ela não está na biblioteca. Para ler o
        conteúdo, use asset_bytes, open_asset ou export_asset."""
        if not digest or not ASSET_DIGEST.match(str(digest)):
            return None
        if self.vault is not None and self.vault.unlocked:
            p = self._sealed_asset_file(digest)
            if p.is_file():
                return p
        folder = self.assets_dir / digest[:2]
        if not folder.is_dir():
            return None
        for p in folder.glob(digest + "*"):
            if ASSET_NAME.match(p.name):
                return p
        return None

    def open_asset(self, digest: str):
        """Leitura aos pedaços (vault.SealedFile ou PlainFile), com .size, .read_at(), .read_all(), .copy_to()."""
        if self.locked:
            raise vault_mod.VaultLocked()
        path = self.asset_path(digest)
        if path is None:
            raise FileNotFoundError(digest)
        if path.suffix == vault_mod.EXT:
            if self.vault is None:
                raise vault_mod.VaultLocked()
            return self.vault.open_file(path)
        return PlainFile(path)

    def asset_bytes(self, digest: str) -> bytes:
        with self.open_asset(digest) as f:
            return f.read_all()

    def asset_ext(self, digest: str | None) -> str:
        """Extensão original da mídia (".png", ".mp4"...)."""
        path = self.asset_path(digest)
        if path is None:
            return ""
        if path.suffix != vault_mod.EXT:
            return path.suffix.lower()
        with self.open_asset(digest) as f:
            ext = f.meta.get("ext")
        return ext.lower() if isinstance(ext, str) and len(ext) <= 8 else ""

    def export_asset(self, digest: str, dest: Path) -> None:
        """Grava o conteúdo da mídia (decifrado) em `dest`."""
        dest = Path(dest)
        tmp = dest.with_name(dest.name + ".part")
        with self.open_asset(digest) as f:
            f.copy_to(tmp)
        os.replace(tmp, dest)

    def _write_asset(self, digest: str, source, ext: str) -> None:
        if self.vault is not None:
            self.vault.seal_file(source, self._sealed_asset_file(digest), {"ext": ext})
            return
        dest = self.assets_dir / digest[:2] / (digest + ext)
        dest.parent.mkdir(exist_ok=True)
        tmp = dest.with_suffix(dest.suffix + ".tmp")
        if isinstance(source, (bytes, bytearray, memoryview)):
            tmp.write_bytes(source)
        elif hasattr(source, "read"):
            with open(tmp, "wb") as out:
                shutil.copyfileobj(source, out, 1 << 20)
        else:
            shutil.copyfile(source, tmp)
        os.replace(tmp, dest)

    def import_asset(self, source: Path | str, ext: str | None = None) -> str:
        """Copia o arquivo para a biblioteca (cifrado, com o cofre), lendo em blocos de 1 MB (vídeos grandes
        não vão inteiros para a memória). Devolve o SHA-256."""
        source = Path(source)
        h = hashlib.sha256()
        with open(source, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        digest = h.hexdigest()
        if self.asset_path(digest):
            return digest
        self._write_asset(digest, source, (ext or source.suffix or "").lower())
        return digest

    def import_stream(self, f, ext: str) -> str:
        """Como import_asset, mas de um objeto de arquivo com seek e .size (a resposta do leitor isolado, lida da
        troca cifrada: 0.5.3, GW-2). Com o cofre, o conteúdo vai direto para o arquivo cifrado, sem cópia às
        claras no disco. Devolve o SHA-256."""
        h = hashlib.sha256()
        f.seek(0)
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
        digest = h.hexdigest()
        if self.asset_path(digest):
            return digest
        f.seek(0)
        self._write_asset(digest, f, ext.lower())
        return digest

    def import_bytes(self, data: bytes, ext: str) -> str:
        digest = hashlib.sha256(data).hexdigest()
        if self.asset_path(digest):
            return digest
        self._write_asset(digest, data, ext.lower())
        return digest

    # ------------------------------------------------------------------ cópias higienizadas (0.3.0)
    CLEAN_STATES = ("ok", "self", "unsafe", "failed")

    def clean_info(self, digest: str | None) -> tuple[str, str | None] | None:
        """(situação, mídia higienizada) de uma mídia: "ok" (cópia feita pelo leitor isolado), "self" (o
        próprio Got It! gravou o arquivo), "unsafe" (derrubou o leitor), "failed" (não deu para ler)."""
        if not digest:
            return None
        key = self._akey(digest)
        r = self.db.execute("SELECT status, clean FROM clean_assets WHERE original=?", (key,)).fetchone()
        if not r:
            return None
        clean = self._dec(r["clean"], "clean_assets", "clean", key) if r["clean"] is not None else None
        return r["status"], clean

    def set_clean(self, original: str, status: str, clean: str | None = None, detail: str = "") -> None:
        if status not in self.CLEAN_STATES or not ASSET_DIGEST.match(original or ""):
            raise ValueError(status)
        if status == "self":
            clean = original
        key = self._akey(original)
        self.db.execute("INSERT OR REPLACE INTO clean_assets(original, clean, status, detail, at) VALUES(?,?,?,?,?)",
                        (key, self._enc(clean, "clean_assets", "clean", key) if clean else None, status,
                         "" if self.vault is not None else detail[:500], time.time()))

    def forget_clean(self, original: str) -> None:
        self.db.execute("DELETE FROM clean_assets WHERE original=?", (self._akey(original),))

    def clean_digest(self, digest: str | None) -> str | None:
        """A mídia que a janela pode decodificar no lugar desta (a cópia higienizada), ou None se ainda não há."""
        info = self.clean_info(digest)
        if not info or info[0] not in ("ok", "self") or not info[1] or not self.asset_path(info[1]):
            return None
        return info[1]

    def adopt_clean(self, original: str | None) -> str | None:
        """0.6.4: mídia nova fica só com a cópia higienizada. A cópia passa a ser a própria mídia ("self") e o
        original, sem uso, some na limpeza de mídias. None se ainda não há cópia pronta."""
        clean = self.clean_digest(original)
        if clean is None or clean == original:
            return None
        if (self.clean_info(clean) or ("",))[0] not in ("ok", "self"):
            self.set_clean(clean, "self")
        return clean

    def replace_media(self, old: str, new: str, skip: str | None = None) -> int:
        """Troca a mídia de blocos (áudio, vídeo, imagem) em todos os documentos, menos `skip` (o que está aberto
        no editor, que troca na própria tela). Devolve quantos documentos mudaram."""
        changed = 0
        for r in self.db.execute("SELECT id, json FROM documents").fetchall():
            if r["id"] == skip:
                continue
            try:
                doc = self._doc_json(r)
            except Exception:  # noqa: BLE001
                continue
            hit = False
            for b in doc.get("blocks", []):
                if b.get("asset") == old:
                    b["asset"] = new
                    hit = True
            if hit:
                self.save(doc, touch=False)
                changed += 1
        return changed

    def clean_path(self, digest: str | None) -> Path | None:
        """O arquivo no disco da cópia higienizada (cifrado, com o cofre)."""
        d = self.clean_digest(digest)
        return self.asset_path(d) if d else None

    def set_zone(self, digest: str, zone: str | None) -> None:
        if zone:
            key = self._akey(digest)
            self.db.execute("INSERT OR REPLACE INTO asset_zone(digest, zone) VALUES(?,?)",
                            (key, self._enc(zone[:4000], "asset_zone", "zone", key)))

    def zone(self, digest: str | None) -> str | None:
        if not digest:
            return None
        key = self._akey(digest)
        r = self.db.execute("SELECT zone FROM asset_zone WHERE digest=?", (key,)).fetchone()
        return self._dec(r["zone"], "asset_zone", "zone", key) if r else None

    def used_assets(self) -> set[str]:
        """Mídias usadas por alguma nota (inclusive as da Lixeira) e as guardadas na galeria de cabeçalhos
        e rodapés."""
        used: set[str] = set()
        for r in self.db.execute("SELECT id, json FROM documents").fetchall():
            used |= model.asset_hashes(self._doc_json(r))
        used |= self.band_assets()
        return used

    # ------------------------------------------------------------------ galeria de cabeçalhos e rodapés
    def bands(self) -> dict:
        """Imagens guardadas para cabeçalho e rodapé (``gallery``: id, digest, nome) e o cabeçalho e o rodapé
        padrão de todo documento novo. Fica na tabela meta, cifrado com o cofre ligado."""
        empty = {"gallery": [], "header": None, "footer": None}
        r = self.db.execute("SELECT value FROM meta WHERE key=?", (BANDS_KEY,)).fetchone()
        if r is None or r["value"] is None:
            return empty
        try:
            data = json.loads(self._dec(r["value"], "meta", "value", BANDS_KEY))
        except (vault_mod.VaultError, ValueError, TypeError):
            return empty
        return clean_bands(data)

    def save_bands(self, data: dict) -> dict:
        data = clean_bands(data)
        text = json.dumps(data, ensure_ascii=False)
        self.db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)",
                        (BANDS_KEY, self._enc(text, "meta", "value", BANDS_KEY)))
        return data

    def add_band_image(self, digest: str, name: str) -> dict:
        """Guarda a imagem na galeria (a mesma imagem não entra duas vezes)."""
        data = self.bands()
        for item in data["gallery"]:
            if item["digest"] == digest:
                return item
        item = {"id": model.new_id(), "digest": digest, "name": (name or "Imagem").strip()[:80] or "Imagem"}
        data["gallery"].insert(0, item)
        self.save_bands(data)
        return item

    def band_assets(self) -> set[str]:
        if self.locked:
            return set()
        data = self.bands()
        used = {g["digest"] for g in data["gallery"]}
        for key in ("header", "footer"):
            band = data.get(key) or {}
            used |= {band[k] for k in ("image", "pdf") if band.get(k)}
        return used

    def import_own_bytes(self, data: bytes, ext: str) -> str:
        """Um arquivo que o próprio Got It! gravou (PNG de imagem colada, capa, recorte): já é seguro."""
        digest = self.import_bytes(data, ext)
        if (self.clean_info(digest) or ("",))[0] not in ("ok", "self"):
            self.set_clean(digest, "self")
        return digest

    def collect_garbage(self, min_age_seconds: float = 24 * 3600) -> int:
        """Apaga mídias que nenhuma nota (nem as da Lixeira) usa e que têm mais de um dia."""
        if self.locked:
            return 0
        used = self.used_assets()
        by_key = {self._akey(d): d for d in used}
        for r in self.db.execute("SELECT original, clean FROM clean_assets").fetchall():
            if r["original"] in by_key:
                if r["clean"] is not None:       # a cópia higienizada vale enquanto o original estiver em uso
                    used.add(self._dec(r["clean"], "clean_assets", "clean", r["original"]))
            elif not self._key_exists(r["original"]):
                self.db.execute("DELETE FROM clean_assets WHERE original=?", (r["original"],))
                self.db.execute("DELETE FROM asset_zone WHERE digest=?", (r["original"],))
        keep = {self._akey(d) for d in used} | set(used)
        removed = 0
        now = time.time()
        for path in self.assets_dir.glob("*/*"):
            name = path.name.split(".")[0]
            if name in keep or path.suffix in (".tmp", ".part") and now - path.stat().st_mtime < 3600:
                continue
            age = max(0.0, now - path.stat().st_mtime)      # relógio do disco pode estar uns ms à frente
            if age >= min_age_seconds:
                try:
                    path.unlink()
                    removed += 1
                except OSError:
                    pass
        return removed

    def _key_exists(self, key: str) -> bool:
        """Ainda há arquivo para esta chave de mídia (SHA-256 sem cofre, HMAC com cofre)?"""
        sub = self.assets_dir / key[:2]
        return sub.is_dir() and any(sub.glob(key + "*"))

    # ------------------------------------------------------------------ cópia de segurança
    def backup_to(self, folder: Path) -> Path:
        """Cópia completa (banco pela API de backup do SQLite + mídias) numa pasta comum."""
        stamp = time.strftime("%Y-%m-%d %H-%M")
        dest = Path(folder) / f"Got It - cópia {stamp}"
        dest.mkdir(parents=True, exist_ok=True)
        target = sqlite3.connect(str(dest / "gotit.sqlite"))
        with target:
            self.db.backup(target)
        target.close()
        shutil.copytree(self.assets_dir, dest / "assets", dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("*.part", "*.tmp"))
        if self.vault is not None:          # cópia cifrada: leva o arquivo de chaves (a senha continua valendo)
            shutil.copyfile(self.vault.keyfile, dest / vault_mod.KEYFILE_NAME)
        return dest

    def restore_from(self, folder: Path, unlock=None) -> int:
        """Traz as notas de uma cópia de segurança sem duplicar: notas que já existem ficam com a
        versão mais nova.

        A pasta da cópia pode ter sido alterada por outra pessoa (OneDrive, pendrive), então nada dela é
        aceito sem conferir (0.2.0, pontos G03 e G11): o banco da cópia é aberto só para leitura e precisa
        passar na conferência do SQLite; cada nota precisa ter o formato do Got It!, dentro dos limites, e o
        texto passa pelas mesmas limpezas do colar (safehtml); cada mídia só entra se o conteúdo bater com o
        SHA-256 do nome, com extensão conhecida, sem atalhos nem pontos de montagem. O que for recusado fica
        em ``self.restore_rejected`` (para o aviso na tela).

        Cópia cifrada (feita com o cofre): ``unlock(cofre_da_copia)`` pede a senha ou a chave de recuperação
        daquele cofre e devolve True se destrancou. Sem isso, a cópia é recusada."""
        import safehtml
        folder = Path(folder)
        self.restore_rejected: list[str] = []
        src_db = folder / "gotit.sqlite"
        if not src_db.exists():
            raise FileNotFoundError("Esta pasta não tem uma cópia do Got It!")
        src_vault = None
        keyfile = folder / vault_mod.KEYFILE_NAME
        if keyfile.exists():
            if not _plain_file(keyfile):
                raise RestoreError("O arquivo de chaves da cópia não é um arquivo comum.")
            try:
                src_vault = vault_mod.Vault.load(keyfile)
            except vault_mod.VaultError as exc:
                raise RestoreError(str(exc)) from exc
            if self.vault is not None and self.vault.unlocked and src_vault.vault_id == self.vault.vault_id:
                src_vault = self.vault                     # cópia deste mesmo cofre: a chave já está aberta
            elif unlock is None or not unlock(src_vault):
                raise RestoreError("Esta cópia está cifrada e não foi destrancada.")
        self._restore_vault = src_vault

        def sdec(value, table, field, row_id):
            if isinstance(value, (bytes, bytearray)):
                if src_vault is None:
                    raise vault_mod.VaultDamaged()
                return src_vault.open_value(bytes(value), f"{table}/{field}/{row_id}")
            return value
        if not _plain_file(src_db) or src_db.stat().st_size > RESTORE_LIMITS["db_bytes"]:
            raise RestoreError("O arquivo da cópia (gotit.sqlite) não é um arquivo comum ou é grande demais.")
        try:
            src = sqlite3.connect(src_db.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
        except sqlite3.Error as exc:
            raise RestoreError(f"Não consegui abrir a cópia ({exc}).") from exc
        src.row_factory = sqlite3.Row
        try:
            try:
                check = src.execute("PRAGMA quick_check").fetchone()[0]
                folders_src = src.execute("SELECT id, parent_id, name, created FROM folders").fetchmany(
                    RESTORE_LIMITS["folders"] + 1)
                n_docs = src.execute("SELECT count(*) FROM documents").fetchone()[0]
            except sqlite3.Error as exc:
                raise RestoreError(f"A cópia não tem o formato do Got It! ({exc}).") from exc
            if check != "ok":
                raise RestoreError("A cópia está danificada (o SQLite recusou o arquivo).")
            if len(folders_src) > RESTORE_LIMITS["folders"] or n_docs > RESTORE_LIMITS["notes"]:
                raise RestoreError("A cópia tem pastas ou documentos demais para ser de um Got It!.")
            try:
                folders_src = [{"id": f["id"], "parent_id": f["parent_id"], "created": f["created"],
                                "name": sdec(f["name"], "folders", "name", f["id"])} for f in folders_src]
            except vault_mod.VaultError:
                raise RestoreError("A cópia está danificada (nomes de pastas não conferem com o cofre).") from None
            folders = self._restore_folders(folders_src)
            count = 0
            wanted_assets: set[str] = set()
            rows = src.execute("SELECT id, kind, title, created, updated, revision, json, folder_id, trashed_at "
                               "FROM documents")
            for r in rows:
                try:
                    r = dict(r)
                    r["title"] = sdec(r["title"], "documents", "title", r["id"])
                    r["json"] = sdec(r["json"], "documents", "json", r["id"])
                except (vault_mod.VaultError, TypeError):
                    self.restore_rejected.append(f"documento {str(r['id'])[:40]!r}")
                    continue
                doc = _restored_document(r, self.restore_rejected)
                if doc is None:
                    continue
                wanted_assets |= {h for h in model.asset_hashes(doc) if isinstance(h, str)}
                mine = self.info(doc["id"])
                if mine and mine.updated >= r["updated"]:
                    continue
                doc = safehtml.clean_document(doc)
                folder_id = r["folder_id"] if r["folder_id"] in folders else None
                trashed = r["trashed_at"] if isinstance(r["trashed_at"], str) else None
                with self._tx():
                    self.db.execute("DELETE FROM documents WHERE id=?", (doc["id"],))
                    self.db.execute(
                        "INSERT INTO documents(id, kind, title, created, updated, revision, json, folder_id, trashed_at) VALUES(?,?,?,?,?,?,?,?,?)",
                        (doc["id"], doc["kind"], self._enc(doc["title"], "documents", "title", doc["id"]), r["created"],
                         r["updated"], int(r["revision"] or 0),
                         self._enc(json.dumps(doc, ensure_ascii=False), "documents", "json", doc["id"]), folder_id, trashed))
                    self._index(model.normalize(doc))
                count += 1
            wanted_assets |= self._restore_bands(src, sdec)
        finally:
            src.close()
        self._restore_assets(folder / "assets", wanted_assets)
        return count

    def _restore_bands(self, src, sdec) -> set[str]:
        """Junta a galeria de cabeçalhos e rodapés da cópia à desta biblioteca; os padrões da cópia só entram
        onde aqui não há padrão."""
        try:
            r = src.execute("SELECT value FROM meta WHERE key=?", (BANDS_KEY,)).fetchone()
            theirs = clean_bands(json.loads(sdec(r["value"], "meta", "value", BANDS_KEY))) if r and r["value"] else None
        except (sqlite3.Error, vault_mod.VaultError, ValueError, TypeError):
            self.restore_rejected.append("galeria de cabeçalhos e rodapés")
            return set()
        if not theirs:
            return set()
        mine = self.bands()
        have = {g["digest"] for g in mine["gallery"]}
        mine["gallery"] += [g for g in theirs["gallery"] if g["digest"] not in have]
        for key in ("header", "footer"):
            mine[key] = mine[key] or theirs[key]
        self.save_bands(mine)
        wanted = {g["digest"] for g in theirs["gallery"]}
        for key in ("header", "footer"):
            band = theirs[key] or {}
            wanted |= {band[k] for k in ("image", "pdf") if band.get(k)}
        return wanted

    def _restore_folders(self, rows) -> set[str]:
        """Pastas da cópia (nome e ligação conferidos, sem voltas: uma pasta dentro dela mesma travaria o menu)."""
        valid = {}
        for f in rows:
            if not (_valid_id(f["id"]) and isinstance(f["name"], str) and isinstance(f["created"], str)):
                self.restore_rejected.append(f"pasta {str(f['id'])[:40]!r}")
                continue
            valid[f["id"]] = (f["parent_id"] if _valid_id(f["parent_id"]) else None, f["name"][:200], f["created"][:40])
        mine = {f.id for f in self.folders("*")}
        for fid, (_, name, created) in valid.items():
            if fid not in mine:
                self.db.execute("INSERT INTO folders(id, parent_id, name, created) VALUES(?,?,?,?)",
                                (fid, None, self._enc(name, "folders", "name", fid), created))
        known = mine | set(valid)
        for fid, (parent, _, _) in valid.items():
            if parent not in known:
                parent = None
            # sobe pela cadeia de pastas; se voltar à mesma, fica na raiz
            seen, p = {fid}, parent
            while p is not None:
                if p in seen:
                    parent = None
                    break
                seen.add(p)
                row = self.db.execute("SELECT parent_id FROM folders WHERE id=?", (p,)).fetchone()
                p = valid[p][0] if p in valid else (row["parent_id"] if row else None)
            self.db.execute("UPDATE folders SET parent_id=? WHERE id=?", (parent, fid))
        return known

    def _restore_assets(self, src_dir: Path, wanted: set[str]) -> None:
        if not src_dir.is_dir() or not _plain_dir(src_dir):
            return
        src_vault = getattr(self, "_restore_vault", None)
        total = 0
        for digest in sorted(wanted):
            if not ASSET_DIGEST.match(digest) or self.asset_path(digest):
                continue
            found, ext = self._backup_asset(src_dir, digest, src_vault)
            if found is None:
                continue
            size = found.stat().st_size if _plain_file(found) else -1
            if ext not in ASSET_EXTENSIONS or size < 0 or size > RESTORE_LIMITS["asset_bytes"] \
                    or total + size > RESTORE_LIMITS["assets_total_bytes"]:
                self.restore_rejected.append(f"mídia {found.name}")
                continue
            tmp = self.data_dir / "tmp" / f"restaurar-{digest[:16]}.part"
            tmp.parent.mkdir(exist_ok=True)
            h = hashlib.sha256()
            try:
                if found.suffix == vault_mod.EXT:
                    # 0.6.2 (N-3): a mídia cifrada é conferida e cifrada de novo aos blocos, na memória; antes ela
                    # era decifrada inteira em dados\tmp (e ficava lá se o app fechasse no meio).
                    with src_vault.open_file(found) as fin:
                        stream = _SealedStream(fin)
                        for chunk in iter(lambda: stream.read(1 << 20), b""):
                            h.update(chunk)
                        if h.hexdigest() != digest:
                            raise ValueError("conteúdo diferente do nome")
                        stream.seek(0)
                        self._write_asset(digest, stream, ext)
                    total += size
                    continue
                shutil.copyfile(found, tmp)
                with open(tmp, "rb") as f:
                    for chunk in iter(lambda: f.read(1 << 20), b""):
                        h.update(chunk)
                if h.hexdigest() != digest:
                    raise ValueError("conteúdo diferente do nome")
                self._write_asset(digest, tmp, ext)
                total += size
            except (OSError, ValueError, vault_mod.VaultError):
                self.restore_rejected.append(f"mídia {found.name}")
            finally:
                tmp.unlink(missing_ok=True)

    @staticmethod
    def _backup_asset(src_dir: Path, digest: str, src_vault) -> tuple[Path | None, str]:
        """O arquivo de uma mídia na pasta da cópia: pelo SHA-256 (cópia aberta) ou pelo nome no cofre."""
        if src_vault is not None:
            name = src_vault.asset_name(digest)
            p = src_dir / name[:2] / (name + vault_mod.EXT)
            if _plain_file(p):
                try:
                    with src_vault.open_file(p) as f:
                        ext = f.meta.get("ext")
                except vault_mod.VaultError:
                    return p, "?"
                return p, ext.lower() if isinstance(ext, str) else "?"
        sub = src_dir / digest[:2]
        if not sub.is_dir() or not _plain_dir(sub):
            return None, ""
        with os.scandir(sub) as it:
            for entry in it:
                m = ASSET_NAME.match(entry.name)
                if m and m.group(1) == digest:
                    return Path(entry.path), (m.group(2) or "").lower()
        return None, ""

    def ensure_index(self) -> None:
        row = self.db.execute("SELECT value FROM meta WHERE key='search_index'").fetchone()
        if not row or row["value"] != str(SEARCH_INDEX_VERSION):
            self.rebuild_index()
