# -*- coding: utf-8 -*-
"""语义模型（多语言 CLIP）：按需安装/卸载、图像向量、中文搜索、场景标签。"""
import json
import os
import threading

import numpy as np

from . import config, tasks

_dl_task_id = None

_state = {
    "downloading": False,
    "progress": 0.0,       # 0-1
    "current": "",
    "error": "",
}

_tok = None
_vis = None
_txt = None
_pre_cfg = None
_label_cache = {}  # labels tuple -> matrix


def status() -> dict:
    d = config.sem_model_dir()
    installed = os.path.exists(os.path.join(d, "visual", "model.onnx")) and os.path.exists(
        os.path.join(d, "textual", "model.onnx")
    )
    size = 0
    if installed:
        for base, _, names in os.walk(d):
            for n in names:
                size += os.path.getsize(os.path.join(base, n))
    return {
        "installed": installed,
        "size_mb": round(size / 1048576, 1),
        "dir": d,
        "downloading": _state["downloading"],
        "progress": round(_state["progress"], 3),
        "current": _state["current"],
        "error": _state["error"],
    }


# ---------------- 安装 / 卸载 ----------------

def uninstall() -> bool:
    import shutil
    if _state["downloading"]:
        return False
    d = config.sem_model_dir()
    if os.path.exists(d):
        shutil.rmtree(d, ignore_errors=True)
    os.makedirs(d, exist_ok=True)
    global _tok, _vis, _txt, _label_cache
    _tok = _vis = _txt = None
    _label_cache = {}
    return True


def start_install(source: str = None, repo: str = None) -> bool:
    global _dl_task_id
    if _state["downloading"]:
        return False
    if status()["installed"]:
        return True
    _state["downloading"] = True
    _state["progress"] = 0.0
    _state["error"] = ""
    _dl_task_id = tasks.start("sem", "下载语义模型（约 2GB）")
    tasks.event(_dl_task_id, f"下载源：{source or config.SEM_SOURCE_DEFAULT}")
    threading.Thread(
        target=_download, args=(source or config.SEM_SOURCE_DEFAULT, repo or config.SEM_REPO_DEFAULT), daemon=True
    ).start()
    return True


def _get(url: str, dest: str, base_bytes: int, total: int):
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": "PhotoBox"})
    with urllib.request.urlopen(req, timeout=60) as r, open(dest, "wb") as f:
        got = 0
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
            got += len(chunk)
            _state["progress"] = min(0.999, (base_bytes + got) / max(1, total))
            _state["current"] = os.path.basename(dest)
            tasks.update(_dl_task_id, current=os.path.basename(dest))


def _remote_total(source: str, repo: str):
    import urllib.request
    url = f"{source}/api/models/{repo}/tree/main?recursive=true"
    req = urllib.request.Request(url, headers={"User-Agent": "PhotoBox"})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = json.load(r)
    files = [
        f for f in data
        if f.get("type") == "file" and "rknpu" not in f["path"]
        and f["path"].startswith(("textual/", "visual/")) or f["path"] == "config.json"
    ]
    return [(f["path"], f.get("size", 0)) for f in files]


def _download(source: str, repo: str) -> None:
    import os
    try:
        dest = config.sem_model_dir()
        files = _remote_total(source, repo)
        total = sum(s for _, s in files) or 1
        done = 0
        tasks.update(_dl_task_id, total=total)
        tasks.event(_dl_task_id, f"共 {len(files)} 个文件，约 {total/1048576:.0f} MB")
        for path, size in files:
            out = os.path.join(dest, path.replace("/", os.sep))
            os.makedirs(os.path.dirname(out), exist_ok=True)
            if os.path.exists(out) and abs(os.path.getsize(out) - size) < 2:
                done += size
                _state["progress"] = min(0.999, done / total)
                tasks.update(_dl_task_id, done=done)
                continue
            tasks.event(_dl_task_id, f"下载：{path} ({size/1048576:.1f} MB)")
            _get(f"{source}/{repo}/resolve/main/{path}", out, done, total)
            done += size
            tasks.update(_dl_task_id, done=done)
        _state["progress"] = 1.0
        _state["current"] = "完成"
        tasks.finish(_dl_task_id, "done")
        global _tok, _vis, _txt, _label_cache
        _tok = _vis = _txt = None
        _label_cache = {}
    except Exception as e:
        _state["error"] = f"{type(e).__name__}: {e}"
        tasks.finish(_dl_task_id, "error", f"{type(e).__name__}: {e}")
    finally:
        _state["downloading"] = False


# ---------------- 推理 ----------------

def _load():
    global _tok, _vis, _txt, _pre_cfg
    d = config.sem_model_dir()
    if not status()["installed"]:
        raise RuntimeError("语义模型未安装")
    if _tok is None:
        from tokenizers import Tokenizer
        _tok = Tokenizer.from_file(os.path.join(d, "textual", "tokenizer.json"))
        import onnxruntime as ort
        so = ort.SessionOptions()
        so.intra_op_num_threads = 4
        _vis = ort.InferenceSession(os.path.join(d, "visual", "model.onnx"), so, providers=["CPUExecutionProvider"])
        _txt = ort.InferenceSession(os.path.join(d, "textual", "model.onnx"), so, providers=["CPUExecutionProvider"])
        try:
            with open(os.path.join(d, "visual", "preprocess_cfg.json"), encoding="utf-8") as f:
                _pre_cfg = json.load(f)
        except Exception:
            _pre_cfg = {"mean": [0.48145466, 0.4578275, 0.40821073], "std": [0.26862954, 0.26130258, 0.27577711], "interpolation": "bicubic", "resize_mode": "squash"}
    return _tok, _vis, _txt


def embed_image(img) -> np.ndarray:
    """PIL Image -> L2 归一化图像向量。"""
    tok, vis, _ = _load()
    import cv2
    size = vis.get_inputs()[0].shape  # e.g. [1,3,240,240]
    side = int(size[2]) if isinstance(size[2], int) else 240
    rgb = img.convert("RGB")
    arr = np.asarray(rgb).astype(np.uint8)
    h, w = arr.shape[:2]
    mode = (_pre_cfg or {}).get("resize_mode", "shortest")
    if mode == "squash":
        small = cv2.resize(arr, (side, side), interpolation=cv2.INTER_AREA if max(h, w) > side else cv2.INTER_CUBIC)
    else:  # shortest：短边缩放 + 中心裁剪
        scale = side / min(h, w)
        nh, nw = max(1, int(h * scale + 0.5)), max(1, int(w * scale + 0.5))
        small = cv2.resize(arr, (nw, nh), interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC)
        top, left = max(0, (nh - side) // 2), max(0, (nw - side) // 2)
        small = small[top:top + side, left:left + side]
    f = small.astype(np.float32) / 255.0
    mean = np.array((_pre_cfg or {}).get("mean", [0.48145466, 0.4578275, 0.40821073]), dtype=np.float32)
    std = np.array((_pre_cfg or {}).get("std", [0.26862954, 0.26130258, 0.27577711]), dtype=np.float32)
    f = (f - mean) / std  # RGB
    blob = f.transpose(2, 0, 1)[None].astype(np.float32)
    out = vis.run(None, {vis.get_inputs()[0].name: blob})[0].flatten()
    n = np.linalg.norm(out)
    return (out / (n + 1e-9)).astype(np.float32)


def embed_text(text: str) -> np.ndarray:
    tok, _, txt = _load()
    enc = tok.encode(text)
    ids = list(enc.ids)[:77]
    mask = list(getattr(enc, "attention_mask", [1] * len(ids)))[:77]
    # 固定输入长度（CLIP 上下文长度，模型声明优先）
    fixed = 77
    for i in txt.get_inputs():
        shp = i.shape
        if len(shp) > 1 and isinstance(shp[1], int):
            fixed = shp[1]
            break
    pad_id = tok.token_to_id("<pad>") if tok.token_to_id("<pad>") is not None else 1
    ids = ids + [pad_id] * (fixed - len(ids))
    mask = mask + [0] * (fixed - len(mask))
    inp = {}
    for i in txt.get_inputs():
        dt = np.int32 if "int32" in i.type else np.int64
        if "mask" in i.name:
            inp[i.name] = np.array([mask], dtype=dt)
        elif "id" in i.name or "input" in i.name:
            inp[i.name] = np.array([ids], dtype=dt)
        elif "type" in i.name:
            inp[i.name] = np.zeros((1, fixed), dtype=dt)
    out = txt.run(None, inp)[0].flatten()
    n = np.linalg.norm(out)
    return (out / (n + 1e-9)).astype(np.float32)


def classify(img, labels: list, top_k: int = 3) -> list:
    """零样本场景分类：返回 [(label, score), ...]。"""
    vec = embed_image(img)
    scores = []
    for lb in labels:
        if lb not in _label_cache:
            _label_cache[lb] = embed_text(lb)
        sim = float(vec @ _label_cache[lb])
        scores.append((lb, round(sim, 4)))
    scores.sort(key=lambda x: -x[1])
    return scores[:top_k]


def is_ready() -> bool:
    return status()["installed"] and not _state["downloading"]
