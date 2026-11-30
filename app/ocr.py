# -*- coding: utf-8 -*-
"""OCR 票证/文档识别（RapidOCR onnxruntime，离线）。

- 单张识别 + 后台批量任务（带进度、可取消）
- 识别结果存 photos.ocr_text，接入全局搜索
"""
import json
import threading

from . import config, db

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
            except Exception as e:
                _state["error"] = f"{type(e).__name__}: {e}"
            _state["done"] += 1
            if _state["done"] % 5 == 0:
                conn.commit()
        conn.commit()
    finally:
        _state["on"] = False
