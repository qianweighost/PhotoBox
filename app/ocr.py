# -*- coding: utf-8 -*-
"""OCR 票证/文档识别（RapidOCR onnxruntime，离线）。

- 单张识别 + 后台批量任务（带进度、可取消）
- 识别结果存 photos.ocr_text，接入全局搜索
"""
import json
import os
import threading

from . import config, db, tasks

_task_id = None

_state = {
    "on": False,          # 批量任务运行中
    "total": 0,
    "done": 0,
    "cancel": False,
    "error": "",
    "available": False,   # RapidOCR 是否可加载
}
_lock = threading.Lock()
_engine = None
_engine_err = ""


def _get_engine():
    global _engine, _engine_err
    if _engine is None:
        try:
            from rapidocr_onnxruntime import RapidOCR
            _engine = RapidOCR()
            _state["available"] = True
        except Exception as e:  # 打包环境缺依赖等
            _engine_err = f"{type(e).__name__}: {e}"
            _engine = False
    return _engine or None


def status() -> dict:
    return {
        "available": _state["available"],
        "running": _state["on"],
        "total": _state["total"],
        "done": _state["done"],
        "error": _state["error"] or _engine_err,
    }


def recognize(img) -> list[dict]:
    """返回 [{"text":..,"score":..}]，按阅读顺序。"""
    import numpy as np
    eng = _get_engine()
    if not eng:
        raise RuntimeError(_engine_err or "OCR 引擎不可用")
    arr = np.asarray(img.convert("RGB"))
    result, _ = eng(arr)
    out = []
    if result:
        for box, text, score in result:
            out.append({"text": str(text), "score": round(float(score), 3)})
    return out


def start_batch() -> bool:
    """批量识别所有未 OCR 的图片（不含视频）。先加载引擎以尽早暴露可用性。"""
    global _task_id
    eng = _get_engine()
    if eng is None:
        _state["error"] = _engine_err or "OCR 引擎不可用"
        return False
    with _lock:
        if _state["on"]:
            return False
        _state["on"] = True
        _state["cancel"] = False
        _state["error"] = ""
        _task_id = tasks.start("ocr", "批量 OCR 文字识别")
        tasks.event(_task_id, "OCR 引擎已加载")
    threading.Thread(target=_batch, daemon=True).start()
    return True


def cancel_batch() -> None:
    _state["cancel"] = True


def _batch() -> None:
    conn = db._connect()
    try:
        rows = conn.execute(
            """SELECT id, path FROM photos
               WHERE is_video=0 AND (ocr_text IS NULL OR ocr_text='')"""
        ).fetchall()
        _state["total"] = len(rows)
        _state["done"] = 0
        found = 0
        tasks.update(_task_id, total=len(rows))
        tasks.event(_task_id, f"待识别 {len(rows)} 张图片")
        for r in rows:
            if _state["cancel"]:
                break
            try:
                from PIL import Image
                img = Image.open(r["path"])
                texts = recognize(img)
                txt = "\n".join(t["text"] for t in texts if t["text"].strip())
                conn.execute(
                    "UPDATE photos SET ocr_text=? WHERE id=?",
                    (txt or None, r["id"]),
                )
                if txt:
                    found += 1
                    tasks.event(_task_id, f"识别到文字：{os.path.basename(r['path'])} → {txt[:40].replace(chr(10),' ')}")
            except Exception as e:
                _state["error"] = f"{type(e).__name__}: {e}"
                tasks.event(_task_id, f"识别失败 {os.path.basename(r['path'])}：{type(e).__name__}", "error")
            _state["done"] += 1
            tasks.update(_task_id, done=_state["done"], current=os.path.basename(r["path"]))
            if _state["done"] % 5 == 0:
                conn.commit()
        conn.commit()
        tasks.event(_task_id, f"识别完成：{found} 张含文字", "ok")
        tasks.finish(_task_id, "cancelled" if _state["cancel"] else "done")
    except Exception as e:
        tasks.finish(_task_id, "error", f"{type(e).__name__}: {e}")
    finally:
        _state["on"] = False
