# -*- coding: utf-8 -*-
"""统一任务中心：记录后台任务（扫描/OCR/语义/定位）的进度与逐条详情。

- 每个任务有唯一 id、状态、进度、开始/结束时间、事件日志（环形缓冲，最多保留 N 条）
- 历史任务保留最近 50 个，供 UI「任务中心」点开查看
- 各后台模块调用 start/update/event/finish 上报；异常也记录到事件日志
"""
import threading
import time
from collections import deque

_MAX_TASKS = 50
_MAX_EVENTS = 300

_lock = threading.RLock()
_seq = 0
_tasks = {}          # id -> dict
_order = deque()     # id 顺序


def _now():
    return time.strftime("%H:%M:%S")


def start(kind: str, title: str, total: int = 0) -> int:
    """创建任务，返回任务 id。kind: scan/ocr/sem/geo/reembed。"""
    global _seq
    with _lock:
        _seq += 1
        tid = _seq
        _tasks[tid] = {
            "id": tid,
            "kind": kind,
            "title": title,
            "status": "running",       # running / done / cancelled / error
            "done": 0,
            "total": total,
            "current": "",
            "started": time.time(),
            "finished": None,
            "error": "",
            "events": deque([
                {"t": _now(), "level": "info", "msg": f"任务开始：{title}"}
            ], maxlen=_MAX_EVENTS),
        }
        _order.append(tid)
        while len(_order) > _MAX_TASKS:
            _tasks.pop(_order.popleft(), None)
        return tid


def update(tid: int, done: int = None, total: int = None, current: str = None) -> None:
    with _lock:
        t = _tasks.get(tid)
        if not t:
            return
        if done is not None:
            t["done"] = done
        if total is not None:
            t["total"] = total
        if current is not None:
            t["current"] = current


def event(tid: int, msg: str, level: str = "info") -> None:
    """追加一条详情日志。level: info / warn / error / ok。"""
    with _lock:
        t = _tasks.get(tid)
        if t:
            t["events"].append({"t": _now(), "level": level, "msg": str(msg)})


def finish(tid: int, status: str = "done", error: str = "") -> None:
    with _lock:
        t = _tasks.get(tid)
        if not t:
            return
        t["status"] = status
        t["finished"] = time.time()
        t["error"] = error
        t["current"] = ""
        level = "ok" if status == "done" else ("warn" if status == "cancelled" else "error")
        msg = "任务完成" if status == "done" else ("任务已取消" if status == "cancelled" else f"任务失败：{error}")
        t["events"].append({"t": _now(), "level": level, "msg": msg})


def _view(t: dict, detail: bool = False) -> dict:
    elapsed = (t["finished"] or time.time()) - t["started"]
    out = {
        "id": t["id"], "kind": t["kind"], "title": t["title"],
        "status": t["status"], "done": t["done"], "total": t["total"],
        "current": t["current"],
        "started": time.strftime("%H:%M:%S", time.localtime(t["started"])),
        "elapsed": round(elapsed, 1),
        "error": t["error"],
        "event_count": len(t["events"]),
    }
    if detail:
        out["events"] = list(t["events"])
    return out


def list_all(limit: int = 50) -> list:
    with _lock:
        ids = list(_order)[-limit:][::-1]  # 最新在前
        return [_view(_tasks[i]) for i in ids if i in _tasks]


def get(tid: int) -> dict | None:
    with _lock:
        t = _tasks.get(tid)
        return _view(t, detail=True) if t else None


def active() -> list:
    with _lock:
        return [_view(t) for t in _tasks.values() if t["status"] == "running"]


def clear_finished() -> None:
    """清空所有已结束任务（运行中的保留）。"""
    with _lock:
        gone = [tid for tid, t in _tasks.items() if t["status"] != "running"]
        for tid in gone:
            _tasks.pop(tid, None)
        for tid in gone:
            try:
                _order.remove(tid)
            except ValueError:
                pass


def current_ids() -> dict:
    """返回各 kind 当前运行中的任务 id，供各模块上报时关联。"""
    with _lock:
        return {t["kind"]: t["id"] for t in _tasks.values() if t["status"] == "running"}
