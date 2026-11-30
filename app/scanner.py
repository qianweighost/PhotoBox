# -*- coding: utf-8 -*-
"""照片/视频库只读扫描：EXIF、缩略图、人脸特征、语义向量、场景标签。"""
import json
import os
import re
import subprocess
import threading

import numpy as np

from . import config, db, faces, geo, sem, tasks, ocr as _ocr  # noqa: F401

_Image = None
_heif_ready = False


def _get_image():
    """延迟加载 PIL（含 HEIF 插件），缩短进程启动时间。"""
    global _Image, _heif_ready
    if _Image is None:
        from PIL import Image
        Image.MAX_IMAGE_PIXELS = 400_000_000
        _Image = Image
    if not _heif_ready:
        _heif_ready = True
        try:
            import pillow_heif
            pillow_heif.register_heif_opener()
        except Exception:
            pass
    return _Image

_state = {"scanning": False, "progress": "", "cancel": False}
_lock = threading.Lock()
_reembeding = {"on": False}
_task_id = None      # 当前扫描任务 id（任务中心）
_reembed_task_id = None


def state() -> dict:
    return dict(_state)


def is_scanning() -> bool:
    return _state["scanning"]


def start_scan(library: str) -> bool:
    global _task_id
    with _lock:
        if _state["scanning"]:
            return False
        _state["scanning"] = True
        _state["cancel"] = False
        _task_id = tasks.start("scan", f"扫描照片库：{os.path.basename(library) or library}")
        tasks.event(_task_id, f"库路径：{library}")
    t = threading.Thread(target=_scan, args=(library,), daemon=True)
    t.start()
    return True


def cancel_scan() -> None:
    _state["cancel"] = True


def start_reembed() -> bool:
    """语义模型就绪后，为缺向量的旧照片补算。"""
    global _reembed_task_id
    if _reembeding["on"] or is_scanning() or not sem.is_ready():
        return False
    _reembeding["on"] = True
    _reembed_task_id = tasks.start("reembed", "补算语义向量与场景标签")
    threading.Thread(target=_reembed, daemon=True).start()
    return True


def _reembed() -> None:
    from . import db
    try:
        conn = db._connect()
        rows = conn.execute(
            "SELECT id, path FROM photos WHERE clip_emb IS NULL OR tags IS NULL"
        ).fetchall()
        done = 0
        tasks.update(_reembed_task_id, total=len(rows))
        tasks.event(_reembed_task_id, f"待补算 {len(rows)} 张")
        for r in rows:
            try:
                img = _get_image().open(r["path"])
                _apply_sem(conn, r["id"], img)
                tasks.event(_reembed_task_id, f"已补算：{os.path.basename(r['path'])}")
            except Exception as e:
                tasks.event(_reembed_task_id, f"跳过 {os.path.basename(r['path'])}：{type(e).__name__}", "warn")
            done += 1
            tasks.update(_reembed_task_id, done=done, current=os.path.basename(r["path"]))
            if done % 10 == 0:
                conn.commit()
        conn.commit()
        tasks.finish(_reembed_task_id, "done")
    except Exception as e:
        tasks.finish(_reembed_task_id, "error", f"{type(e).__name__}: {e}")
        raise
    finally:
        _reembeding["on"] = False


def _gps_to_deg(dms, ref):
    try:
        d, m, s = dms
        v = float(d) + float(m) / 60 + float(s) / 3600
        return -v if ref in ("S", "W") else v
    except Exception:
        return None


def _exif_info(img):
    taken_at, camera, lat, lon = None, None, None, None
    try:
        exif = img.getexif()
        dt = exif.get(306)
        ifd = exif.get_ifd(0x8769)
        dt = ifd.get(36867) or dt
        if dt:
            taken_at = str(dt).replace(":", "-", 2).strip()
        make, model = exif.get(271), exif.get(272)
        if make or model:
            camera = f"{make or ''} {model or ''}".strip()
        gps = exif.get_ifd(0x8825)
        if gps:
            lat = _gps_to_deg(gps.get(2), gps.get(1))
            lon = _gps_to_deg(gps.get(4), gps.get(3))
    except Exception:
        pass
    return taken_at, camera, lat, lon


_FN_DATE = re.compile(r"((?:19|20)\d{2})[-_.]?(\d{2})[-_.]?(\d{2})[-_.T ]?(\d{2})?[-_.]?(\d{2})?[-_.]?(\d{2})?")


def _date_from_filename(path: str) -> str | None:
    """文件名形如 20241217-113252 / 2024-12-17_11.32.52 时解析拍摄时间（EXIF 缺失的兜底）。"""
    m = _FN_DATE.search(os.path.basename(path))
    if not m:
        return None
    y, mo, d, hh, mi, ss = m.groups()
    try:
        if int(mo) < 1 or int(mo) > 12 or int(d) < 1 or int(d) > 31:
            return None
        return f"{y}-{mo}-{d} {hh or '00'}:{mi or '00'}:{ss or '00'}"
    except Exception:
        return None


def _scan(library: str) -> None:
    conn = db._connect()
    try:
        files = []
        for root, dirs, names in os.walk(library):
            dirs[:] = [d for d in dirs if not d.startswith((".", "$")) and d != config.TRASH_DIR_NAME]
            for n in names:
                if os.path.splitext(n)[1].lower() in config.MEDIA_EXTS:
                    files.append(os.path.join(root, n))
        files.sort()
        total = len(files)
        done = 0
        indexed = skipped = 0
        tasks.update(_task_id, total=total)
        tasks.event(_task_id, f"发现 {total} 个媒体文件")
        for path in files:
            if _state["cancel"]:
                break
            done += 1
            _state["progress"] = f"{done}/{total}"
            tasks.update(_task_id, done=done, current=os.path.basename(path))
            try:
                st = os.stat(path)
            except OSError:
                continue
            row = conn.execute(
                "SELECT id, size, mtime FROM photos WHERE path=?", (path,)
            ).fetchone()
            if row and row["size"] == st.st_size and abs(row["mtime"] - st.st_mtime) < 1:
                continue
            try:
                _index_one(conn, path, st)
                indexed += 1
                tasks.event(_task_id, f"已索引：{os.path.basename(path)}")
            except Exception as e:
                skipped += 1
                _state["progress"] = f"{done}/{total} (跳过1张: {type(e).__name__})"
                tasks.event(_task_id, f"跳过 {os.path.basename(path)}：{type(e).__name__}", "warn")
            if done % 5 == 0:
                conn.commit()
        conn.commit()
        tasks.event(_task_id, f"索引完成：新增/更新 {indexed} 张，跳过 {skipped} 张，正在聚类人脸…")
        faces.recluster()
        # EXIF 缺失的照片：从文件名解析拍摄时间并回填（V0.3）
        for r in conn.execute(
            "SELECT id, path FROM photos WHERE taken_at IS NULL OR taken_at=''"
        ).fetchall():
            dt = _date_from_filename(r["path"])
            if dt:
                conn.execute("UPDATE photos SET taken_at=? WHERE id=?", (dt, r["id"]))
        conn.commit()
        # 清理已消失的文件（外部删除的不再占索引）
        for r in conn.execute("SELECT id, path, thumb FROM photos").fetchall():
            if not os.path.exists(r["path"]):
                conn.execute("DELETE FROM faces WHERE photo_id=?", (r["id"],))
                conn.execute("DELETE FROM album_items WHERE photo_id=?", (r["id"],))
                conn.execute("DELETE FROM photos WHERE id=?", (r["id"],))
                if r["thumb"]:
                    try:
                        os.remove(os.path.join(config.THUMB_DIR, r["thumb"]))
                    except OSError:
                        pass
        conn.commit()
        _state["progress"] = f"完成 {done} 张"
        status = "cancelled" if _state["cancel"] else "done"
        tasks.finish(_task_id, status)
    except Exception as e:
        tasks.finish(_task_id, "error", f"{type(e).__name__}: {e}")
        raise
    finally:
        _state["scanning"] = False


def _ffmpeg_meta(path: str, thumb_abs: str) -> tuple:
    """返回 (duration, ok)。同时抽 1 帧生成缩略图。"""
    ff = config.ffmpeg_path()
    dur = None
    try:
        p = subprocess.run(
            [ff, "-i", path], capture_output=True, text=True, timeout=60,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        m = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.\d+)", p.stderr or "")
        if m:
            dur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    except Exception:
        pass
    ok = False
    try:
        p = subprocess.run(
            [ff, "-y", "-ss", "1", "-i", path, "-frames:v", "1",
             "-vf", f"scale='min(512,iw)':-2", thumb_abs],
            capture_output=True, timeout=60,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        ok = os.path.exists(thumb_abs) and os.path.getsize(thumb_abs) > 0
    except Exception:
        pass
    return dur, ok


def _index_one(conn, path: str, st: os.stat_result) -> None:
    ext = os.path.splitext(path)[1].lower()
    is_video = ext in config.VIDEO_EXTS
    img = None
    w = h = None
    taken_at = camera = None
    lat = lon = None

    old = conn.execute("SELECT id, thumb FROM photos WHERE path=?", (path,)).fetchone()
    if old:
        pid, thumb_rel = old["id"], old["thumb"]
    else:
        pid = conn.execute("INSERT INTO photos(path) VALUES(?)", (path,)).lastrowid
        thumb_rel = None

    if not is_video:
        img = _get_image().open(path)
        img.load()
        w, h = img.size
        taken_at, camera, lat, lon = _exif_info(img)

    # 缩略图
    if not thumb_rel:
        thumb_rel = f"{pid}.jpg"
    thumb_abs = os.path.join(config.THUMB_DIR, thumb_rel)
    if is_video:
        dur, ok = _ffmpeg_meta(path, thumb_abs)
        if not ok:
            thumb_rel = None
    else:
        th = img.convert("RGB")
        th.thumbnail((config.THUMB_SIZE, config.THUMB_SIZE))
        th.save(thumb_abs, "JPEG", quality=88)
        dur = None

    conn.execute(
        "UPDATE photos SET size=?, mtime=?, width=?, height=?, taken_at=?, camera=?, lat=?, lon=?, thumb=?, is_video=?, duration=?, sha1=?, phash=? WHERE id=?",
        (
            st.st_size, st.st_mtime, w, h, taken_at, camera, lat, lon, thumb_rel,
            1 if is_video else 0, dur,
            _sha1(path) if not is_video else None,
            _dhash(img) if img is not None else None,
            pid,
        ),
    )

    if not is_video:
        # 人脸
        bgr = cv2_bgr(img)
        conn.execute("DELETE FROM faces WHERE photo_id=?", (pid,))
        dets = faces.detect_faces(bgr)
        for x1, y1, x2, y2, score, kps in dets:
            emb = faces.embed(bgr, kps)
            conn.execute(
                "INSERT INTO faces(photo_id,x1,y1,x2,y2,score,embedding) VALUES(?,?,?,?,?,?,?)",
                (pid, x1, y1, x2, y2, score, emb.tobytes()),
            )
        conn.execute("UPDATE photos SET face_count=? WHERE id=?", (len(dets), pid))

        # 语义向量 + 场景标签（模型就绪时）
        if sem.is_ready():
            _apply_sem(conn, pid, img)

        # 城市/省份定位（边界数据就绪且有 GPS 时）
        if lat is not None and lon is not None and geo.is_ready():
            res = geo.locate(lat, lon)
            if res:
                conn.execute(
                    "UPDATE photos SET city=?, province=? WHERE id=?",
                    (res[0], res[1], pid),
                )


def _apply_sem(conn, pid: int, img) -> None:
    from . import db
    img = img.convert("RGB")
    emb = sem.embed_image(img)
    labels = _scene_labels()
    tops = sem.classify(img, labels, top_k=3) if labels else []
    tags = [lb for lb, sc in tops if sc >= 0.12]
    conn.execute(
        "UPDATE photos SET clip_emb=?, tags=? WHERE id=?",
        (emb.tobytes(), json.dumps(tags, ensure_ascii=False) if tags else None, pid),
    )


def _scene_labels() -> list:
    import json as _json
    v = db.get_setting("scene_labels")
    if v:
        try:
            return _json.loads(v)
        except Exception:
            pass
    return config.DEFAULT_SCENE_LABELS


def cv2_bgr(img) -> np.ndarray:
    rgb = img.convert("RGB")
    arr = np.asarray(rgb)
    import cv2
    return cv2.cvtColor(arr, cv2.COLOR_RGB2BGR)


def _sha1(path: str) -> str:
    import hashlib
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _dhash(img) -> str:
    Image = _get_image()
    g = img.convert("L").resize((9, 8), Image.LANCZOS)
    a = np.asarray(g, dtype=np.int16)
    bits = (a[:, 1:] > a[:, :-1]).flatten()
    v = 0
    for b in bits:
        v = (v << 1) | int(b)
    return f"{v:016x}"
