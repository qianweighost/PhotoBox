# -*- coding: utf-8 -*-
"""FastAPI 服务 v0.2：本地 Web 界面 + REST API（视频/语义/相册/回收站/上传/设置）。"""
import json
import os
import shutil
from datetime import datetime

from fastapi import FastAPI, File, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import config, db, diary, faces, geo, ocr, scanner, sem, tasks

app = FastAPI(title="PhotoBox", docs_url=None, redoc_url=None)


@app.middleware("http")
async def _no_store_html(request, call_next):
    """HTML 一律不强缓存：升级后浏览器立刻拿到新界面，不会继续显示旧 UI。"""
    resp = await call_next(request)
    if resp.headers.get("content-type", "").startswith("text/html"):
        resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        resp.headers["Pragma"] = "no-cache"
        resp.headers["Expires"] = "0"
    return resp


def _clean_photo(d: dict) -> dict:
    """去掉二进制字段（clip_emb/嵌入），避免 JSON 序列化失败。"""
    d.pop("clip_emb", None)
    d.pop("embedding", None)
    return d


def _clean_rows(rows) -> list[dict]:
    return [_clean_photo(dict(r)) for r in rows]


class LibraryIn(BaseModel):
    path: str


class ClusterIn(BaseModel):
    name: str


class FavoriteIn(BaseModel):
    favorite: bool


class MergeIn(BaseModel):
    keep_id: int
    remove_ids: list[int]
    mode: str = "move"


class AlbumIn(BaseModel):
    name: str
    rule: str | None = None


class AlbumAddIn(BaseModel):
    photo_ids: list[int]


class SettingsIn(BaseModel):
    lan_bind: bool | None = None
    sem_source: str | None = None
    sem_repo: str | None = None
    scene_labels: list[str] | None = None
    deepseek_key: str | None = None


@app.on_event("startup")
def _startup():
    db.init_db()
    os.makedirs(config.THUMB_DIR, exist_ok=True)


@app.get("/")
def index():
    return FileResponse(os.path.join(config.static_dir(), "index.html"))


# ---------------- 状态与基础 ----------------

@app.get("/api/status")
def status():
    conn = db._connect()
    photos = conn.execute("SELECT COUNT(*) c FROM photos").fetchone()["c"]
    faces_n = conn.execute("SELECT COUNT(*) c FROM faces").fetchone()["c"]
    people = conn.execute("SELECT COUNT(*) c FROM clusters").fetchone()["c"]
    albums = conn.execute("SELECT COUNT(*) c FROM albums").fetchone()["c"]
    trash = conn.execute("SELECT COUNT(*) c FROM trash").fetchone()["c"]
    sem_n = conn.execute("SELECT COUNT(*) c FROM photos WHERE clip_emb IS NOT NULL").fetchone()["c"]
    libs = db.list_libraries()
    return {
        "version": config.VERSION,
        "photos": photos,
        "faces": faces_n,
        "people": people,
        "albums": albums,
        "trash": trash,
        "sem_indexed": sem_n,
        "library": libs[0]["path"] if libs else "",
        "libraries": libs,
        "scanning": scanner.state(),
        "reembedding": scanner._reembeding["on"],
        "sem": sem.status(),
        "ocr": ocr.status(),
        "geo": geo.status(),
        "port": config.PORT,
    }


# ---------------- 任务中心 ----------------

@app.get("/api/tasks")
def task_list(limit: int = 50):
    """所有任务（最新在前），供任务中心列表。"""
    return {"tasks": tasks.list_all(limit), "active": tasks.active()}


@app.get("/api/tasks/{tid}")
def task_detail(tid: int):
    t = tasks.get(tid)
    if not t:
        return JSONResponse({"error": "任务不存在"}, status_code=404)
    return t


@app.post("/api/tasks/clear")
def task_clear():
    """清空已结束的历史任务（运行中的保留）。"""
    tasks.clear_finished()
    return {"ok": True}


# ---------------- 照片库（多文件夹，各自独立扫描/检索/移除） ----------------

@app.get("/api/libraries")
def libraries():
    return {
        "libraries": db.list_libraries(),
        "scanning": scanner.state(),
        "total": sum(L["count"] for L in db.list_libraries()),
    }


@app.get("/api/fs/roots")
def fs_roots():
    """盘符与常用目录，供「添加文件夹」浏览器起点。"""
    import string
    roots = []
    for ch in string.ascii_uppercase:
        p = f"{ch}:\\"
        if not os.path.exists(p):
            continue
        item = {"path": p, "label": f"{ch}: 盘"}
        try:
            u = shutil.disk_usage(p)
            item["free_gb"] = round(u.free / 2**30, 1)
            item["total_gb"] = round(u.total / 2**30, 1)
        except Exception:
            pass
        roots.append(item)
    home = os.path.expanduser("~")
    quick = []
    seen = set()
    for label, subs in (
        ("用户目录", ("",)),
        ("图片", ("Pictures", "图片")),
        ("桌面", ("Desktop", "桌面")),
        ("下载", ("Downloads", "下载")),
        ("文档", ("Documents", "文档")),
        ("视频", ("Videos", "视频")),
    ):
        for sub in subs:
            p = os.path.join(home, sub) if sub else home
            if os.path.isdir(p) and p.lower() not in seen:
                seen.add(p.lower())
                quick.append({"path": p, "label": label})
                break
    added = [L["path"] for L in db.list_libraries()]
    return {"roots": roots, "quick": quick, "added": added}


@app.get("/api/fs/list")
def fs_list(path: str):
    """列出某个目录下的子文件夹（只列目录，用于选择照片库文件夹）。"""
    if not path:
        return JSONResponse({"error": "缺少路径"}, status_code=400)
    p = os.path.normpath(path)
    if not os.path.isdir(p):
        return JSONResponse({"error": f"目录不存在：{p}"}, status_code=400)
    dirs = []
    try:
        with os.scandir(p) as it:
            for e in it:
                try:
                    if not e.is_dir(follow_symlinks=False):
                        continue
                    n = e.name
                    if n.startswith((".", "$")) or n == config.TRASH_DIR_NAME:
                        continue
                    try:
                        if e.stat(follow_symlinks=False).st_file_attributes & 0x2:  # 隐藏
                            continue
                    except Exception:
                        pass
                    dirs.append({"name": n, "path": os.path.join(p, n)})
                except OSError:
                    continue
    except PermissionError:
        return JSONResponse({"error": f"没有访问权限：{p}"}, status_code=403)
    except OSError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    dirs.sort(key=lambda x: x["name"].lower())
    is_drive = len(p) <= 3 and p[1:2] == ":"
    parent = "" if is_drive else (os.path.dirname(p.rstrip("\\/")) or "")
    return {
        "path": p,
        "parent": "" if parent == p else parent,
        "dirs": dirs,
        "added": [L["path"] for L in db.list_libraries()],
    }


class LibraryAddIn(BaseModel):
    path: str | None = None
    scan: bool = True


@app.post("/api/libraries")
def library_add(body: LibraryAddIn):
    lid, err = db.add_library(body.path or "")
    if err:
        return JSONResponse({"error": err}, status_code=400)
    L = db.get_library(lid)
    started = scanner.start_scan(L["path"], lid) if body.scan else False
    return {"ok": True, "id": lid, "library": L, "scanning_started": started}


@app.post("/api/libraries/{lid}/scan")
def library_scan(lid: int):
    L = db.get_library(lid)
    if not L:
        return JSONResponse({"error": "该文件夹不在库中"}, status_code=404)
    if not os.path.isdir(L["path"]):
        return JSONResponse({"error": f"目录不存在（移动硬盘未接入？）：{L['path']}"}, status_code=400)
    return {"ok": True, "scanning_started": scanner.start_scan(L["path"], lid)}


@app.post("/api/libraries/{lid}/open")
def library_open(lid: int):
    """在资源管理器中打开该文件夹。"""
    L = db.get_library(lid)
    if not L:
        return JSONResponse({"error": "该文件夹不在库中"}, status_code=404)
    if not os.path.isdir(L["path"]):
        return JSONResponse({"error": f"目录不存在：{L['path']}"}, status_code=400)
    try:
        os.startfile(L["path"])  # noqa: S606  Windows 原生打开
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)
    return {"ok": True}


@app.delete("/api/libraries/{lid}")
def library_remove(lid: int):
    """从库中移除文件夹：只删索引与缩略图，不动磁盘文件。"""
    L = db.get_library(lid)
    if not L:
        return JSONResponse({"error": "该文件夹不在库中"}, status_code=404)
    if scanner.is_scanning():
        return JSONResponse({"error": "正在扫描，请等扫描结束后再移除"}, status_code=409)
    n = db.remove_library(lid)
    return {"ok": True, "removed_photos": n, "path": L["path"]}


@app.post("/api/library")
def set_library(body: LibraryIn):
    """兼容旧接口：等价于添加一个文件夹并扫描。"""
    lid, err = db.add_library(body.path)
    if err:
        return JSONResponse({"error": err}, status_code=400)
    L = db.get_library(lid)
    return {"ok": True, "id": lid, "scanning_started": scanner.start_scan(L["path"], lid), "library": L["path"]}


@app.post("/api/scan")
def rescan(force: bool = False, library: int | None = None):
    if library:
        return library_scan(library)
    libs = db.list_libraries()
    if not libs:
        return JSONResponse({"error": "还没有添加照片库文件夹"}, status_code=400)
    if force:
        conn = db._connect()
        conn.execute("DELETE FROM faces")
        conn.execute("DELETE FROM clusters")
        conn.execute("UPDATE photos SET size=0")
        conn.commit()
    return {"ok": True, "scanning_started": scanner.start_scan_all()}


@app.post("/api/scan/stop")
def stop_scan():
    scanner.cancel_scan()
    return {"ok": True}


def _rescan_path(path: str) -> bool:
    """按路径找到所属文件夹库并只重扫这一库。"""
    for L in db.list_libraries():
        if db._under(path, L["path"]) and L["exists"]:
            return scanner.start_scan(L["path"], L["id"])
    return False


@app.post("/api/recluster")
def recluster():
    n = faces.recluster()
    return {"ok": True, "people": n}


# ---------------- 照片列表 / 过滤 ----------------

@app.get("/api/photos")
def photos(
    offset: int = 0,
    limit: int = 100,
    person: int | None = None,
    folder: str | None = None,
    type: str | None = None,
    favorite: bool | None = None,
    album: int | None = None,
    tag: str | None = None,
    city: str | None = None,
    year: str | None = None,
    video: int | None = None,
    recent: bool = False,
    library: int | None = None,
):
    conn = db._connect()
    where, args = [], []
    if library:
        where.append("p.library_id=?")
        args.append(library)
    if person:
        where.append("p.id IN (SELECT photo_id FROM faces WHERE cluster_id=?)")
        args.append(person)
    if folder:
        where.append("p.path LIKE ?")
        args.append(folder.rstrip("\\/") + "\\%")
    if type:
        where.append("lower(p.path) LIKE ?")
        args.append("%." + type.lower().lstrip("."))
    if favorite:
        where.append("p.favorite=1")
    if album:
        where.append("p.id IN (SELECT photo_id FROM album_items WHERE album_id=?)")
        args.append(album)
    if tag:
        where.append("p.tags LIKE ?")
        args.append(f'%"{tag}"%')
    if city:
        where.append("p.city=?")
        args.append(city)
    if year:
        where.append("substr(COALESCE(p.taken_at,'0000'),1,4)=?")
        args.append(year)
    if video is not None:
        where.append("p.is_video=?")
        args.append(video)
    cond = ("WHERE " + " AND ".join(where)) if where else ""
    order = "p.id DESC" if recent else "COALESCE(p.taken_at,'') DESC"
    rows = conn.execute(
        f"SELECT p.* FROM photos p {cond} ORDER BY {order} LIMIT ? OFFSET ?",
        (*args, limit, offset),
    ).fetchall()
    return _clean_rows(rows)


@app.get("/api/photo/{pid}")
def photo_detail(pid: int):
    conn = db._connect()
    p = conn.execute("SELECT * FROM photos WHERE id=?", (pid,)).fetchone()
    if not p:
        return JSONResponse({"error": "not found"}, status_code=404)
    fr = conn.execute(
        """SELECT f.id, f.x1, f.y1, f.x2, f.y2, f.cluster_id, c.name
           FROM faces f LEFT JOIN clusters c ON c.id=f.cluster_id WHERE f.photo_id=?""",
        (pid,),
    ).fetchall()
    return {"photo": _clean_photo(dict(p)), "faces": [dict(r) for r in fr]}


@app.post("/api/photos/{pid}/favorite")
def set_favorite(pid: int, body: FavoriteIn):
    conn = db._connect()
    conn.execute("UPDATE photos SET favorite=? WHERE id=?", (1 if body.favorite else 0, pid))
    conn.commit()
    return {"ok": True}


class TagsIn(BaseModel):
    tags: list[str]


@app.post("/api/photos/{pid}/tags")
def set_tags(pid: int, body: TagsIn):
    """合并手动标签（保留 AI 标签）。"""
    conn = db._connect()
    row = conn.execute("SELECT tags FROM photos WHERE id=?", (pid,)).fetchone()
    existing = json.loads(row["tags"]) if row and row["tags"] else []
    merged = list(dict.fromkeys(existing + [t.strip() for t in body.tags if t.strip()]))
    conn.execute(
        "UPDATE photos SET tags=? WHERE id=?",
        (json.dumps(merged, ensure_ascii=False) if merged else None, pid),
    )
    conn.commit()
    return {"ok": True, "tags": merged}


@app.get("/api/ontheday")
def on_the_day(limit: int = 300):
    """那年今日：往年同月同日的照片。"""
    conn = db._connect()
    today = datetime.now()
    mmdd = f"{today.month:02d}-{today.day:02d}"
    rows = conn.execute(
        """SELECT * FROM photos
           WHERE taken_at IS NOT NULL AND substr(taken_at,6,5)=?
           ORDER BY taken_at DESC LIMIT ?""",
        (mmdd, limit),
    ).fetchall()
    return _clean_rows(rows)


@app.get("/api/tags")
def tags():
    conn = db._connect()
    rows = conn.execute(
        """SELECT tags, COUNT(*) c FROM photos WHERE tags IS NOT NULL GROUP BY tags"""
    ).fetchall()
    counter = {}
    for r in rows:
        for t in json.loads(r["tags"]):
            counter[t] = counter.get(t, 0) + r["c"]
    return sorted([{"tag": k, "count": v} for k, v in counter.items()], key=lambda x: -x["count"])


def _dirname(path: str) -> str:
    i = max(path.rfind("\\"), path.rfind("/"))
    return path[:i] if i > 0 else path


@app.get("/api/folders")
def folders():
    conn = db._connect()
    rows = conn.execute("SELECT path FROM photos").fetchall()
    groups = {}
    for r in rows:
        d = _dirname(r["path"])
        g = groups.setdefault(d, {"folder": d, "count": 0})
        g["count"] += 1
    return sorted(groups.values(), key=lambda g: -g["count"])


@app.get("/api/types")
def media_types():
    conn = db._connect()
    rows = conn.execute("SELECT id, path, is_video FROM photos").fetchall()
    groups = {}
    for r in rows:
        ext = os.path.splitext(r["path"])[1].lower().lstrip(".")
        g = groups.setdefault(ext, {"type": ext, "count": 0, "is_video": r["is_video"]})
        g["count"] += 1
    return sorted(groups.values(), key=lambda g: -g["count"])


@app.get("/api/places")
def places():
    conn = db._connect()
    rows = conn.execute(
        "SELECT id, path, lat, lon FROM photos WHERE lat IS NOT NULL AND lon IS NOT NULL"
    ).fetchall()
    groups = {}
    for r in rows:
        key = (round(r["lat"], 3), round(r["lon"], 3))
        g = groups.setdefault(key, {"lat": key[0], "lon": key[1], "count": 0, "items": []})
        g["count"] += 1
        g["items"].append({"id": r["id"], "lat": r["lat"], "lon": r["lon"], "thumb": bool(r["id"])})
    return [
        {"lat": k[0], "lon": k[1], "count": g["count"],
         "points": [{"id": it["id"], "lat": it["lat"], "lon": it["lon"]} for it in g["items"]]}
        for k, g in groups.items()
    ]


# ---------------- 语义搜索 / 模型管理 ----------------

@app.get("/api/semantic")
def semantic(q: str, limit: int = 60, library: int | None = None):
    if not sem.is_ready():
        return JSONResponse({"error": "语义模型未安装", "need_install": True}, status_code=400)
    conn = db._connect()
    qvec = sem.embed_text(q)
    if library:
        rows = conn.execute(
            "SELECT id, clip_emb FROM photos WHERE clip_emb IS NOT NULL AND library_id=?",
            (library,),
        ).fetchall()
    else:
        rows = conn.execute("SELECT id, clip_emb FROM photos WHERE clip_emb IS NOT NULL").fetchall()
    if not rows:
        return []
    # 向量化：全部向量堆叠后一次矩阵乘（万张级从秒级降到毫秒级）
    import numpy as np
    mat = np.stack([np.frombuffer(r["clip_emb"], dtype=np.float32) for r in rows])
    scores = mat @ qvec
    order = np.argsort(-scores)[:limit]
    out = []
    for idx in order:
        sc = float(scores[idx])
        if sc < 0.15:
            break
        p = conn.execute("SELECT * FROM photos WHERE id=?", (rows[idx]["id"],)).fetchone()
        d = _clean_photo(dict(p))
        d["score"] = round(sc, 3)
        out.append(d)
    return out


@app.post("/api/model/sem/install")
def sem_install():
    conn = db._connect()
    ok = sem.start_install(
        source=db.get_setting("sem_source") or config.SEM_SOURCE_DEFAULT,
        repo=db.get_setting("sem_repo") or config.SEM_REPO_DEFAULT,
    )
    return {"ok": bool(ok)}


@app.post("/api/model/sem/uninstall")
def sem_uninstall():
    ok = sem.uninstall()
    conn = db._connect()
    conn.execute("UPDATE photos SET clip_emb=NULL, tags=NULL")
    conn.commit()
    return {"ok": bool(ok), "note": "已删除模型文件并清空语义向量"}


@app.post("/api/sem/reembed")
def sem_reembed():
    started = scanner.start_reembed()
    return {"ok": bool(started)}


# ---------------- 搜索（文本 + 语义混合） ----------------

@app.get("/api/search")
def search(q: str, offset: int = 0, limit: int = 100, library: int | None = None):
    conn = db._connect()
    like = f"%{q}%"
    lib_sql, lib_args = ("AND library_id=?", (library,)) if library else ("", ())
    rows = conn.execute(
        f"""SELECT * FROM photos WHERE (path LIKE ? OR camera LIKE ?
           OR (taken_at IS NOT NULL AND taken_at LIKE ?)
           OR (ocr_text IS NOT NULL AND ocr_text LIKE ?)
           OR (city IS NOT NULL AND city LIKE ?)) {lib_sql}
           ORDER BY COALESCE(taken_at,'') DESC LIMIT ? OFFSET ?""",
        (like, like, like, like, like, *lib_args, limit, offset),
    ).fetchall()
    return _clean_rows(rows)


# ---------------- 人物 ----------------

@app.get("/api/people")
def people():
    conn = db._connect()
    rows = conn.execute(
        """SELECT c.id, c.name, c.rep_face_id,
                  (SELECT COUNT(*) FROM faces f WHERE f.cluster_id=c.id) AS face_count,
                  (SELECT COUNT(DISTINCT photo_id) FROM faces f WHERE f.cluster_id=c.id) AS photo_count
           FROM clusters c ORDER BY face_count DESC"""
    ).fetchall()
    return _clean_rows(rows)


@app.post("/api/people/{cid}/rename")
def rename(cid: int, body: ClusterIn):
    conn = db._connect()
    conn.execute("UPDATE clusters SET name=? WHERE id=?", (body.name.strip() or None, cid))
    conn.commit()
    return {"ok": True}


@app.delete("/api/people/{cid}")
def delete_person(cid: int):
    conn = db._connect()
    conn.execute("DELETE FROM clusters WHERE id=?", (cid,))
    conn.execute("UPDATE faces SET cluster_id=NULL WHERE cluster_id=?", (cid,))
    conn.commit()
    return {"ok": True}


# ---------------- 相册 ----------------

@app.get("/api/albums")
def albums():
    conn = db._connect()
    rows = conn.execute(
        """SELECT a.id, a.name, a.rule,
                  (SELECT COUNT(*) FROM album_items ai WHERE ai.album_id=a.id) AS photo_count
           FROM albums a ORDER BY a.id"""
    ).fetchall()
    return _clean_rows(rows)


@app.post("/api/albums")
def album_create(body: AlbumIn):
    conn = db._connect()
    cur = conn.execute("INSERT INTO albums(name, rule) VALUES(?,?)", (body.name.strip(), body.rule))
    conn.commit()
    return {"ok": True, "id": cur.lastrowid}


@app.delete("/api/albums/{aid}")
def album_delete(aid: int):
    conn = db._connect()
    conn.execute("DELETE FROM album_items WHERE album_id=?", (aid,))
    conn.execute("DELETE FROM albums WHERE id=?", (aid,))
    conn.commit()
    return {"ok": True}


@app.post("/api/albums/{aid}/items")
def album_add(aid: int, body: AlbumAddIn):
    conn = db._connect()
    for pid in body.photo_ids:
        conn.execute(
            "INSERT OR IGNORE INTO album_items(album_id, photo_id) VALUES(?,?)", (aid, pid)
        )
    conn.commit()
    return {"ok": True}


@app.delete("/api/albums/{aid}/items/{pid}")
def album_remove(aid: int, pid: int):
    conn = db._connect()
    conn.execute("DELETE FROM album_items WHERE album_id=? AND photo_id=?", (aid, pid))
    conn.commit()
    return {"ok": True}


# ---------------- 回收站 ----------------

class TrashIn(BaseModel):
    photo_ids: list[int]


def _trash_dir_for(conn, pid: int) -> str:
    """回收站放在照片所属文件夹库下的 PhotoBox-回收站。"""
    row = conn.execute(
        "SELECT l.path lib, p.path own FROM photos p LEFT JOIN libraries l ON l.id=p.library_id"
        " WHERE p.id=?", (pid,)
    ).fetchone()
    root = (row["lib"] if row else "") or (os.path.dirname(row["own"]) if row and row["own"] else "")
    if not root:
        root = db.first_library_path()
    return os.path.join(root, config.TRASH_DIR_NAME)


@app.post("/api/photos/trash")
def trash_photos(body: TrashIn):
    """移入库内 PhotoBox-回收站（可还原，不直接删除）。"""
    conn = db._connect()
    moved = []
    for pid in body.photo_ids:
        row = conn.execute("SELECT path FROM photos WHERE id=?", (pid,)).fetchone()
        if not row:
            continue
        src = row["path"]
        dst_dir = _trash_dir_for(conn, pid)
        os.makedirs(dst_dir, exist_ok=True)
        dst = os.path.join(dst_dir, os.path.basename(src))
        i = 1
        stem, ext = os.path.splitext(dst)
        while os.path.exists(dst):
            dst = f"{stem}_{i}{ext}"
            i += 1
        try:
            shutil.move(src, dst)
        except OSError as e:
            moved.append({"id": pid, "error": str(e)})
            continue
        conn.execute(
            "INSERT INTO trash(orig_path, trash_path) VALUES(?,?)", (src, dst)
        )
        conn.execute("DELETE FROM faces WHERE photo_id=?", (pid,))
        conn.execute("DELETE FROM album_items WHERE photo_id=?", (pid,))
        conn.execute("DELETE FROM photos WHERE id=?", (pid,))
        try:
            os.remove(os.path.join(config.THUMB_DIR, f"{pid}.jpg"))
        except OSError:
            pass
        moved.append({"id": pid, "path": src, "ok": True})
    conn.commit()
    return {"ok": True, "moved": moved}


@app.get("/api/trash")
def trash_list():
    conn = db._connect()
    rows = conn.execute("SELECT * FROM trash ORDER BY trashed_at DESC").fetchall()
    return _clean_rows(rows)


@app.post("/api/trash/{tid}/restore")
def trash_restore(tid: int):
    conn = db._connect()
    row = conn.execute("SELECT * FROM trash WHERE id=?", (tid,)).fetchone()
    if not row:
        return JSONResponse({"error": "not found"}, status_code=404)
    dst_dir = os.path.dirname(row["orig_path"])
    if not os.path.isdir(dst_dir):
        return JSONResponse({"error": f"原目录已不存在: {dst_dir}"}, status_code=400)
    dst = row["orig_path"]
    i = 1
    stem, ext = os.path.splitext(dst)
    while os.path.exists(dst):
        dst = f"{stem}_restored{i}{ext}"
        i += 1
    try:
        shutil.move(row["trash_path"], dst)
    except OSError as e:
        return JSONResponse({"error": str(e)}, status_code=500)
    conn.execute("DELETE FROM trash WHERE id=?", (tid,))
    conn.commit()
    _rescan_path(dst)
    return {"ok": True, "restored_to": dst}


@app.delete("/api/trash/{tid}")
def trash_purge(tid: int):
    """彻底删除回收站中的一项（需前端二次确认）。"""
    conn = db._connect()
    row = conn.execute("SELECT * FROM trash WHERE id=?", (tid,)).fetchone()
    if not row:
        return JSONResponse({"error": "not found"}, status_code=404)
    try:
        os.remove(row["trash_path"])
    except OSError as e:
        return JSONResponse({"error": str(e)}, status_code=500)
    conn.execute("DELETE FROM trash WHERE id=?", (tid,))
    conn.commit()
    return {"ok": True}


# ---------------- 上传备份（手机/局域网） ----------------

@app.post("/api/upload")
def upload(file: UploadFile = File(...)):
    lib = db.first_library_path()
    if not lib:
        return JSONResponse({"error": "还没有添加照片库文件夹"}, status_code=400)
    dst_dir = os.path.join(lib, config.UPLOAD_DIR_NAME)
    os.makedirs(dst_dir, exist_ok=True)
    name = os.path.basename(file.filename or "upload.bin")
    dst = os.path.join(dst_dir, name)
    i = 1
    stem, ext = os.path.splitext(dst)
    while os.path.exists(dst):
        dst = f"{stem}_{i}{ext}"
        i += 1
    with open(dst, "wb") as f:
        shutil.copyfileobj(file.file, f)
    _rescan_path(dst)
    return {"ok": True, "saved": os.path.basename(dst)}


# ---------------- 查重（相同 / 相似） ----------------

def _hamming_groups(phashes: dict[int, str], threshold: int = 6) -> list[list[int]]:
    ids = list(phashes.keys())
    n = len(ids)
    if n < 2:
        return []
    import numpy as np
    B = np.stack([
        np.array([(int(v, 16) >> k) & 1 for k in range(63, -1, -1)], dtype=np.int8)
        for v in phashes.values()
    ])
    parent = list(range(n))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    CH = 512
    for s in range(0, n, CH):
        e = min(s + CH, n)
        diff = (B[s:e, None, :] != B[None, :, :]).sum(axis=2)
        for bi, bj in zip(*np.where(np.triu(diff <= threshold, k=1))):
            ri, rj = find(s + bi), find(s + bj)
            if ri != rj:
                parent[rj] = ri
    groups = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(ids[i])
    return [g for g in groups.values() if len(g) > 1]


@app.get("/api/duplicates")
def duplicates(threshold: int = 6):
    conn = db._connect()
    exact_groups = []
    rows = conn.execute(
        "SELECT sha1, COUNT(*) c FROM photos WHERE sha1 IS NOT NULL GROUP BY sha1 HAVING c>1"
    ).fetchall()
    for r in rows:
        members = [_clean_photo(dict(x)) for x in conn.execute(
            "SELECT * FROM photos WHERE sha1=? ORDER BY id", (r["sha1"],)
        ).fetchall()]
        exact_groups.append({"key": r["sha1"][:12], "items": members})

    similar_groups = []
    ph = {r["id"]: r["phash"] for r in conn.execute(
        "SELECT id, phash FROM photos WHERE phash IS NOT NULL").fetchall()}
    exact_ids = {m["id"] for g in exact_groups for m in g["items"]}
    ph = {k: v for k, v in ph.items() if k not in exact_ids}
    for g in _hamming_groups(ph, threshold):
        members = {}
        for pid in g:
            r = conn.execute("SELECT * FROM photos WHERE id=?", (pid,)).fetchone()
            if r:
                members[pid] = _clean_photo(dict(r))
        similar_groups.append({"items": sorted(members.values(), key=lambda x: x["id"])})
    return {"exact": exact_groups, "similar": similar_groups}


@app.post("/api/duplicates/merge")
def duplicates_merge(body: MergeIn):
    conn = db._connect()
    keep = conn.execute("SELECT path FROM photos WHERE id=?", (body.keep_id,)).fetchone()
    if not keep:
        return JSONResponse({"error": "keep_id 不存在"}, status_code=400)
    moved, failed = [], []
    for pid in body.remove_ids:
        if pid == body.keep_id:
            continue
        row = conn.execute("SELECT path FROM photos WHERE id=?", (pid,)).fetchone()
        if not row:
            continue
        src = row["path"]
        if body.mode == "delete":
            try:
                os.remove(src)
            except OSError as e:
                failed.append({"path": src, "error": str(e)})
                continue
        else:
            dst_dir = _trash_dir_for(conn, pid)
            os.makedirs(dst_dir, exist_ok=True)
            dst = os.path.join(dst_dir, os.path.basename(src))
            i = 1
            stem, ext = os.path.splitext(dst)
            while os.path.exists(dst):
                dst = f"{stem}_{i}{ext}"
                i += 1
            try:
                shutil.move(src, dst)
            except OSError as e:
                failed.append({"path": src, "error": str(e)})
                continue
        conn.execute("DELETE FROM faces WHERE photo_id=?", (pid,))
        conn.execute("DELETE FROM photos WHERE id=?", (pid,))
        try:
            os.remove(os.path.join(config.THUMB_DIR, f"{pid}.jpg"))
        except OSError:
            pass
        moved.append({"id": pid, "path": src})
    conn.commit()
    return {"ok": True, "kept": keep["path"], "moved": moved, "failed": failed}


# ---------------- OCR 票证识别（V0.3） ----------------

@app.post("/api/photos/{pid}/ocr")
def photo_ocr(pid: int):
    """单张识别并保存。"""
    conn = db._connect()
    row = conn.execute("SELECT path, is_video FROM photos WHERE id=?", (pid,)).fetchone()
    if not row:
        return JSONResponse({"error": "not found"}, status_code=404)
    if row["is_video"]:
        return JSONResponse({"error": "视频不支持 OCR"}, status_code=400)
    try:
        from PIL import Image
        texts = ocr.recognize(Image.open(row["path"]))
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)
    txt = "\n".join(t["text"] for t in texts if t["text"].strip())
    conn.execute("UPDATE photos SET ocr_text=? WHERE id=?", (txt or None, pid))
    conn.commit()
    return {"ok": True, "lines": texts, "text": txt}


@app.post("/api/ocr/batch")
def ocr_batch():
    return {"ok": bool(ocr.start_batch())}


@app.post("/api/ocr/batch/stop")
def ocr_batch_stop():
    ocr.cancel_batch()
    return {"ok": True}


# ---------------- 点亮的城市（V0.3） ----------------

@app.get("/api/cities")
def cities():
    conn = db._connect()
    rows = conn.execute(
        """SELECT province, city, COUNT(*) c FROM photos
           WHERE city IS NOT NULL GROUP BY province, city ORDER BY c DESC"""
    ).fetchall()
    lit = len(rows)
    overseas = conn.execute(
        "SELECT COUNT(*) c FROM photos WHERE lat IS NOT NULL AND (city IS NULL OR city='')"
    ).fetchone()["c"]
    return {"cities": [dict(r) for r in rows], "lit": lit, "overseas": overseas}


@app.post("/api/geo/install")
def geo_install():
    return {"ok": bool(geo.start_install())}


@app.post("/api/geo/assign")
def geo_assign():
    ok = geo.start_assign()
    if not ok:
        return JSONResponse({"error": "城市边界数据未就绪，请先安装"}, status_code=400)
    return {"ok": True}


# ---------------- 年度报告（V0.3） ----------------

@app.get("/api/report")
def report():
    conn = db._connect()
    q = lambda sql, args=(): conn.execute(sql, args).fetchall()
    years = q("""SELECT substr(COALESCE(taken_at,'0000'),1,4) y, COUNT(*) c,
                        SUM(is_video) v FROM photos GROUP BY y ORDER BY y DESC""")
    total = conn.execute("SELECT COUNT(*) c FROM photos").fetchone()["c"]
    videos = conn.execute("SELECT COUNT(*) c FROM photos WHERE is_video=1").fetchone()["c"]
    span = conn.execute(
        "SELECT MIN(taken_at) a, MAX(taken_at) b FROM photos WHERE taken_at IS NOT NULL"
    ).fetchone()
    cities = q("""SELECT city, province, COUNT(*) c FROM photos WHERE city IS NOT NULL
                  GROUP BY province, city ORDER BY c DESC LIMIT 10""")
    lit = conn.execute("SELECT COUNT(DISTINCT city) c FROM photos WHERE city IS NOT NULL").fetchone()["c"]
    tags = q("SELECT tags, COUNT(*) c FROM photos WHERE tags IS NOT NULL GROUP BY tags")
    counter: dict = {}
    for r in tags:
        for t in json.loads(r["tags"]):
            counter[t] = counter.get(t, 0) + r["c"]
    top_tags = sorted(counter.items(), key=lambda x: -x[1])[:8]
    people = q("""SELECT c.id, c.name,
                  (SELECT COUNT(DISTINCT photo_id) FROM faces f WHERE f.cluster_id=c.id) pc
                  FROM clusters c ORDER BY pc DESC LIMIT 5""")
    busiest = q("""SELECT substr(COALESCE(taken_at,''),1,10) d, COUNT(*) c FROM photos
                   GROUP BY d ORDER BY c DESC LIMIT 1""")
    months = [0] * 12
    for r in q("""SELECT substr(COALESCE(taken_at,'0000-00'),6,2) m, COUNT(*) c FROM photos
                  WHERE substr(COALESCE(taken_at,'0000-00'),1,4)=?
                  AND m BETWEEN '01' AND '12' GROUP BY m""",
               (years[0]["y"] if years else "0000",)):
        months[int(r["m"]) - 1] = r["c"]
    return {
        "total": total, "videos": videos,
        "span": {"start": span["a"], "end": span["b"]},
        "years": [dict(r) for r in years],
        "latest_year": years[0]["y"] if years else None,
        "months": months,
        "cities": [dict(r) for r in cities],
        "lit_cities": lit,
        "top_tags": [{"tag": t, "count": c} for t, c in top_tags],
        "top_people": [dict(r) for r in people if r["pc"]],
        "busiest_day": dict(busiest[0]) if busiest else None,
    }


# ---------------- AI 旅行日记（V0.3，DeepSeek） ----------------

class DiaryIn(BaseModel):
    start: str | None = None
    end: str | None = None
    city: str | None = None
    style: str = "温馨"


@app.post("/api/diary/generate")
def diary_generate(body: DiaryIn):
    r = diary.generate(body.start, body.end, body.city, body.style)
    if "error" in r:
        return JSONResponse(r, status_code=400)
    return r


@app.get("/api/diary")
def diary_list():
    return diary.list_diaries()


@app.delete("/api/diary/{did}")
def diary_delete(did: int):
    diary.delete_diary(did)
    return {"ok": True}


@app.get("/api/diary/context")
def diary_context(start: str | None = None, end: str | None = None, city: str | None = None):
    ctx = diary.collect_context(start, end, city)
    conn = db._connect()
    cs = conn.execute(
        "SELECT DISTINCT city FROM photos WHERE city IS NOT NULL ORDER BY city"
    ).fetchall()
    return {"ctx": ctx, "city_options": [r["city"] for r in cs],
            "has_key": bool(diary._key())}


# ---------------- 智能自动相册（V0.3） ----------------

AUTO_PREFIX = "自动 ·"


@app.post("/api/albums/generate")
def albums_generate():
    """按城市/年份/Top标签生成自动相册（幂等，同名跳过）。"""
    conn = db._connect()
    existing = {r["name"] for r in conn.execute("SELECT name FROM albums").fetchall()}
    created = 0
    def ensure(name: str, rule: str, sql: str, args=()):
        nonlocal created
        if name in existing:
            return
        cur = conn.execute("INSERT INTO albums(name, rule) VALUES(?,?)", (name, rule))
        for r in conn.execute(sql, args).fetchall():
            conn.execute(
                "INSERT OR IGNORE INTO album_items(album_id, photo_id) VALUES(?,?)",
                (cur.lastrowid, r["id"]),
            )
        created += 1

    for r in conn.execute(
        """SELECT province, city, COUNT(*) c FROM photos WHERE city IS NOT NULL
           GROUP BY province, city HAVING c>=5 ORDER BY c DESC LIMIT 20"""
    ).fetchall():
        ensure(f"{AUTO_PREFIX}城市 · {r['city']}", f"auto:city:{r['city']}",
               "SELECT id FROM photos WHERE city=?", (r["city"],))
    for r in conn.execute(
        """SELECT substr(COALESCE(taken_at,'0000'),1,4) y, COUNT(*) c FROM photos
           WHERE taken_at IS NOT NULL GROUP BY y HAVING c>=10 ORDER BY y DESC LIMIT 10"""
    ).fetchall():
        ensure(f"{AUTO_PREFIX}{r['y']} 年回忆", f"auto:year:{r['y']}",
               "SELECT id FROM photos WHERE substr(COALESCE(taken_at,'0000'),1,4)=?", (r["y"],))
    tags = conn.execute(
        "SELECT tags, COUNT(*) c FROM photos WHERE tags IS NOT NULL GROUP BY tags"
    ).fetchall()
    counter: dict = {}
    for r in tags:
        for t in json.loads(r["tags"]):
            counter[t] = counter.get(t, 0) + r["c"]
    for t, c in sorted(counter.items(), key=lambda x: -x[1])[:8]:
        if c >= 5:
            ensure(f"{AUTO_PREFIX}标签 · {t}", f"auto:tag:{t}",
                   'SELECT id FROM photos WHERE tags LIKE ?', (f'%"{t}"%',))
    conn.commit()
    return {"ok": True, "created": created}


# ---------------- 设置 ----------------

@app.get("/api/settings")
def get_settings():
    return {
        "library": db.first_library_path(),
        "libraries": db.list_libraries(),
        "lan_bind": db.get_setting("lan_bind", "0") == "1",
        "sem_source": db.get_setting("sem_source", config.SEM_SOURCE_DEFAULT),
        "sem_repo": db.get_setting("sem_repo", config.SEM_REPO_DEFAULT),
        "scene_labels": json.loads(db.get_setting("scene_labels") or "null") or config.DEFAULT_SCENE_LABELS,
        "deepseek_key": db.get_setting("deepseek_key", ""),
        "sem": sem.status(),
        "ocr": ocr.status(),
        "geo": geo.status(),
    }


@app.post("/api/settings")
def set_settings(body: SettingsIn):
    if body.lan_bind is not None:
        db.set_setting("lan_bind", "1" if body.lan_bind else "0")
    if body.sem_source:
        db.set_setting("sem_source", body.sem_source.strip().rstrip("/"))
    if body.sem_repo:
        db.set_setting("sem_repo", body.sem_repo.strip())
    if body.scene_labels:
        db.set_setting("scene_labels", json.dumps(body.scene_labels, ensure_ascii=False))
        conn = db._connect()
        conn.execute("UPDATE photos SET tags=NULL WHERE tags IS NOT NULL")
        conn.commit()
    if body.deepseek_key is not None:
        db.set_setting("deepseek_key", body.deepseek_key.strip())
    return {"ok": True, "note": "局域网开关需重启应用生效"}


# ---------------- 媒体 ----------------

@app.get("/media/thumb/{pid}")
def thumb(pid: int):
    conn = db._connect()
    row = conn.execute("SELECT thumb FROM photos WHERE id=?", (pid,)).fetchone()
    if not row or not row["thumb"]:
        return JSONResponse({"error": "no thumb"}, status_code=404)
    return FileResponse(os.path.join(config.THUMB_DIR, row["thumb"]), media_type="image/jpeg")


@app.get("/media/face/{fid}")
def face_crop(fid: int):
    conn = db._connect()
    row = conn.execute("SELECT photo_id, x1, y1, x2, y2 FROM faces WHERE id=?", (fid,)).fetchone()
    if not row:
        return JSONResponse({"error": "not found"}, status_code=404)
    p = conn.execute("SELECT path FROM photos WHERE id=?", (row["photo_id"],)).fetchone()
    from PIL import Image
    img = Image.open(p["path"]).convert("RGB")
    x1, y1, x2, y2 = int(row["x1"]), int(row["y1"]), int(row["x2"]), int(row["y2"])
    pad = int(max(x2 - x1, y2 - y1) * 0.25)
    x1, y1 = max(0, x1 - pad), max(0, y1 - pad)
    x2, y2 = min(img.width, x2 + pad), min(img.height, y2 + pad)
    img = img.crop((x1, y1, x2, y2))
    img.thumbnail((200, 200))
    import io
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=85)
    return Response(buf.getvalue(), media_type="image/jpeg")


@app.get("/media/original/{pid}")
def original(pid: int):
    conn = db._connect()
    row = conn.execute("SELECT path FROM photos WHERE id=?", (pid,)).fetchone()
    if not row:
        return JSONResponse({"error": "not found"}, status_code=404)
    return FileResponse(row["path"])


app.mount("/static", StaticFiles(directory=config.static_dir()), name="static")
