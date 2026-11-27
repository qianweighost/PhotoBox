# -*- coding: utf-8 -*-
"""SQLite 数据层。"""
import sqlite3
import threading
import os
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
        """
    )
    conn.commit()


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
