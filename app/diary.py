# -*- coding: utf-8 -*-
"""AI 旅行日记：汇总照片元数据（时间/城市/标签/人物），调用 DeepSeek 生成游记。"""
import json
import urllib.request

from . import config, db

BASE = "https://api.deepseek.com"


def _key() -> str:
    return db.get_setting("deepseek_key", "") or ""


def collect_context(start: str | None, end: str | None, city: str | None, limit: int = 600) -> dict:
    """按时间范围（和可选城市）收集照片元数据摘要。"""
    conn = db._connect()
    where, args = [], []
    if start:
        where.append("COALESCE(taken_at, '') >= ?")
        args.append(start)
    if end:
        where.append("COALESCE(taken_at, '') <= ?")
        args.append(end + "\uffff")
    if city:
        where.append("city=?")
        args.append(city)
    cond = ("WHERE " + " AND ".join(where)) if where else ""
    rows = conn.execute(
        f"""SELECT taken_at, camera, tags, city, province, face_count, is_video, duration
            FROM photos p {cond}
            ORDER BY COALESCE(taken_at,'') LIMIT ?""",
        (*args, limit),
    ).fetchall()
    days: dict[str, dict] = {}
    cities: dict[str, int] = {}
    tags: dict[str, int] = {}
    people_n = videos = 0
    for r in rows:
        day = (r["taken_at"] or "")[:10] or "未知日期"
        d = days.setdefault(day, {"n": 0, "tags": set(), "cities": set()})
        d["n"] += 1
        if r["city"]:
            d["cities"].add(r["city"])
            cities[r["city"]] = cities.get(r["city"], 0) + 1
        for t in json.loads(r["tags"]) if r["tags"] else []:
            d["tags"].add(t)
            tags[t] = tags.get(t, 0) + 1
        if r["face_count"]:
            people_n += r["face_count"]
        if r["is_video"]:
            videos += 1
    day_lines = [
        f"- {day}：{v['n']} 张" + (f"，标签 {('/'.join(sorted(v['tags'])))[:40]}" if v["tags"] else "")
        + (f"，地点 {('/'.join(sorted(v['cities'])))}" if v["cities"] else "")
        for day, v in sorted(days.items())
    ]
    return {
        "total": len(rows),
        "days": day_lines[:120],
        "cities": sorted(cities.items(), key=lambda x: -x[1]),
        "tags": sorted(tags.items(), key=lambda x: -x[1])[:10],
        "people_faces": people_n,
        "videos": videos,
    }


def generate(start: str | None, end: str | None, city: str | None, style: str = "温馨") -> dict:
    key = _key()
    if not key:
        return {"error": "未配置 DeepSeek API Key（设置 → AI 旅行日记）"}
    ctx = collect_context(start, end, city)
    if not ctx["total"]:
        return {"error": "所选范围内没有照片"}
    prompt = f"""你是一位 {style}风格的游记作者。根据以下照片库元数据，写一篇 500-800 字的中文旅行日记。
要求：
1. 用第一人称，有画面感，按时间线叙述；
2. 提到出现的城市/地点，猜测可能的行程（不确定时用"也许/大概"）；
3. 结合场景标签描述当时在做什么；
4. 结尾一段总结这段旅程的感受；
5. 直接输出日记正文，第一行是标题（# 开头），不要任何解释。

照片库元数据（共 {ctx['total']} 张）：
{"城市分布：" + json.dumps(ctx['cities'], ensure_ascii=False) if ctx['cities'] else ""}
{"主要标签：" + json.dumps(ctx['tags'], ensure_ascii=False) if ctx['tags'] else ""}
出现人脸 {ctx['people_faces']} 次，视频 {ctx['videos']} 个。
逐日明细：
{chr(10).join(ctx['days'])}
"""
    body = json.dumps({
        "model": "deepseek-chat",
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 1.2,
        "stream": False,
    }).encode("utf-8")
    req = urllib.request.Request(
        f"{BASE}/chat/completions", data=body,
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            resp = json.load(r)
        content = resp["choices"][0]["message"]["content"].strip()
    except Exception as e:
        return {"error": f"调用 DeepSeek 失败：{type(e).__name__}: {e}"}
    title = "旅行日记"
    lines = content.splitlines()
    if lines and lines[0].startswith("#"):
        title = lines[0].lstrip("# ").strip() or title
        content = "\n".join(lines[1:]).strip()
    conn = db._connect()
    cur = conn.execute(
        "INSERT INTO diaries(title, content, range_start, range_end) VALUES(?,?,?,?)",
        (title, content, start or "", end or ""),
    )
    conn.commit()
    return {"ok": True, "id": cur.lastrowid, "title": title, "content": content,
            "stats": {"total": ctx["total"], "cities": ctx["cities"], "days": len(ctx["days"])}}


def list_diaries() -> list[dict]:
    rows = db._connect().execute(
        "SELECT id, title, content, range_start, range_end, created_at FROM diaries ORDER BY id DESC"
    ).fetchall()
    return [dict(r) for r in rows]


def delete_diary(did: int) -> None:
    conn = db._connect()
    conn.execute("DELETE FROM diaries WHERE id=?", (did,))
    conn.commit()
