# -*- coding: utf-8 -*-
"""SQLite 数据层。"""
import os
import sqlite3
import threading

from . import config

_local = threading.local()


def _connect() -> sqlite3.Connection:
    conn = getattr(_local, "conn", None)
    if conn is None:
        conn = sqlite3.connect(config.DB_PATH, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        _local.conn = conn
    return conn


def init_db() -> None:
    conn = _connect()
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS photos(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            path TEXT UNIQUE NOT NULL,
            size INTEGER, mtime REAL,
            width INTEGER, height INTEGER,
            taken_at TEXT, camera TEXT,
            lat REAL, lon REAL,
            thumb TEXT, face_count INTEGER DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS idx_photos_taken ON photos(taken_at);
        CREATE TABLE IF NOT EXISTS faces(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            photo_id INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
            x1 REAL, y1 REAL, x2 REAL, y2 REAL, score REAL,
            cluster_id INTEGER,
            embedding BLOB NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_faces_photo ON faces(photo_id);
        CREATE TABLE IF NOT EXISTS clusters(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT, rep_face_id INTEGER
        );
        CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
        """
    )
    # 轻量迁移
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(photos)").fetchall()}
    if "favorite" not in cols:
        conn.execute("ALTER TABLE photos ADD COLUMN favorite INTEGER DEFAULT 0")
    if "sha1" not in cols:
        conn.execute("ALTER TABLE photos ADD COLUMN sha1 TEXT")
    if "phash" not in cols:
        conn.execute("ALTER TABLE photos ADD COLUMN phash TEXT")
    if "is_video" not in cols:
        conn.execute("ALTER TABLE photos ADD COLUMN is_video INTEGER DEFAULT 0")
    if "duration" not in cols:
        conn.execute("ALTER TABLE photos ADD COLUMN duration REAL")
    if "clip_emb" not in cols:
        conn.execute("ALTER TABLE photos ADD COLUMN clip_emb BLOB")
    if "tags" not in cols:
        conn.execute("ALTER TABLE photos ADD COLUMN tags TEXT")
    if "ocr_text" not in cols:
        conn.execute("ALTER TABLE photos ADD COLUMN ocr_text TEXT")
    if "city" not in cols:
        conn.execute("ALTER TABLE photos ADD COLUMN city TEXT")
    if "province" not in cols:
        conn.execute("ALTER TABLE photos ADD COLUMN province TEXT")
    if "library_id" not in cols:
        conn.execute("ALTER TABLE photos ADD COLUMN library_id INTEGER")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_photos_lib ON photos(library_id)")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS diaries(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT,
            content TEXT NOT NULL,
            range_start TEXT, range_end TEXT,
            created_at TEXT DEFAULT (datetime('now','localtime'))
        );
        CREATE TABLE IF NOT EXISTS albums(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            rule TEXT
        );
        CREATE TABLE IF NOT EXISTS album_items(
            album_id INTEGER NOT NULL REFERENCES albums(id) ON DELETE CASCADE,
            photo_id INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
            PRIMARY KEY(album_id, photo_id)
        );
        CREATE TABLE IF NOT EXISTS trash(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            orig_path TEXT NOT NULL,
            trash_path TEXT NOT NULL,
            trashed_at TEXT DEFAULT (datetime('now','localtime'))
        );
        CREATE TABLE IF NOT EXISTS libraries(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            path TEXT UNIQUE NOT NULL,
            name TEXT,
            added_at TEXT DEFAULT (datetime('now','localtime')),
            scanned_at TEXT
        );
        """
    )
    conn.commit()
    _migrate_libraries(conn)


def _under(path: str, root: str) -> bool:
    """path 是否在 root 目录内（含自身）。"""
    try:
        p = os.path.normcase(os.path.abspath(path))
        r = os.path.normcase(os.path.abspath(root)).rstrip("\\/")
        return p == r or p.startswith(r + os.sep)
    except Exception:
        return False


def _migrate_libraries(conn: sqlite3.Connection) -> None:
    """V0.4：单库(settings.library) → 多文件夹库；老照片按路径前缀归属。"""
    n = conn.execute("SELECT COUNT(*) c FROM libraries").fetchone()["c"]
    legacy = conn.execute("SELECT value FROM settings WHERE key='library'").fetchone()
    if n == 0 and legacy and legacy["value"] and os.path.isdir(legacy["value"]):
        p = os.path.normpath(legacy["value"])
        conn.execute(
            "INSERT OR IGNORE INTO libraries(path, name) VALUES(?,?)",
            (p, os.path.basename(p) or p),
        )
    libs = conn.execute("SELECT id, path FROM libraries ORDER BY length(path) DESC").fetchall()
    if not libs:
        return
    rows = conn.execute("SELECT id, path FROM photos WHERE library_id IS NULL").fetchall()
    for r in rows:
        for L in libs:
            if _under(r["path"], L["path"]):
                conn.execute("UPDATE photos SET library_id=? WHERE id=?", (L["id"], r["id"]))
                break
    conn.commit()


def list_libraries() -> list[dict]:
    """所有照片库文件夹（含照片数与目录是否存在）。"""
    conn = _connect()
    rows = conn.execute("SELECT * FROM libraries ORDER BY id").fetchall()
    out = []
    for r in rows:
        cnt = conn.execute(
            "SELECT COUNT(*) c FROM photos WHERE library_id=?", (r["id"],)
        ).fetchone()["c"]
        d = dict(r)
        d["count"] = cnt
        d["name"] = d.get("name") or os.path.basename(d["path"]) or d["path"]
        d["exists"] = os.path.isdir(d["path"])
        out.append(d)
    return out


def add_library(path: str) -> tuple[int | None, str | None]:
    """添加文件夹库，返回 (id, 错误信息)。"""
    path = os.path.normpath(os.path.expanduser((path or "").strip().strip('"')))
    if not path or not os.path.isdir(path):
        return None, f"目录不存在：{path or '(空)'}"
    conn = _connect()
    for r in conn.execute("SELECT id, path FROM libraries").fetchall():
        if os.path.normcase(r["path"]) == os.path.normcase(path):
            return None, "这个文件夹已经在照片库里了"
        if _under(path, r["path"]):
            return None, f"该文件夹已包含在「{r['path']}」中，无需重复添加"
        if _under(r["path"], path):
            return None, f"「{r['path']}」正在这个文件夹里，请先移除它再加父目录"
    cur = conn.execute(
        "INSERT INTO libraries(path, name) VALUES(?,?)",
        (path, os.path.basename(path) or path),
    )
    lid = cur.lastrowid
    # 已索引但未归属的照片（例如上次扫描中断）归到新库
    for pr in conn.execute("SELECT id, path FROM photos WHERE library_id IS NULL").fetchall():
        if _under(pr["path"], path):
            conn.execute("UPDATE photos SET library_id=? WHERE id=?", (lid, pr["id"]))
    conn.commit()
    return lid, None


def get_library(lid: int) -> dict | None:
    r = _connect().execute("SELECT * FROM libraries WHERE id=?", (lid,)).fetchone()
    return dict(r) if r else None


def remove_library(lid: int) -> int:
    """移除库：删除该库的索引、人脸、相册关联与缩略图（不动磁盘文件）。"""
    conn = _connect()
    rows = conn.execute("SELECT id, thumb FROM photos WHERE library_id=?", (lid,)).fetchall()
    for r in rows:
        conn.execute("DELETE FROM faces WHERE photo_id=?", (r["id"],))
        conn.execute("DELETE FROM album_items WHERE photo_id=?", (r["id"],))
        if r["thumb"]:
            try:
                os.remove(os.path.join(config.THUMB_DIR, r["thumb"]))
            except OSError:
                pass
    conn.execute("DELETE FROM photos WHERE library_id=?", (lid,))
    conn.execute("DELETE FROM libraries WHERE id=?", (lid,))
    conn.commit()
    return len(rows)


def touch_library(lid: int) -> None:
    conn = _connect()
    conn.execute(
        "UPDATE libraries SET scanned_at=datetime('now','localtime') WHERE id=?", (lid,)
    )
    conn.commit()


def first_library_path() -> str:
    """默认库路径（单库逻辑兼容：上传、回收站兜底）。"""
    r = _connect().execute("SELECT path FROM libraries ORDER BY id LIMIT 1").fetchone()
    return r["path"] if r else (get_setting("library", "") or "")


def get_setting(key: str, default=None):
    row = _connect().execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(key: str, value: str) -> None:
    conn = _connect()
    conn.execute(
        "INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value),
    )
    conn.commit()
