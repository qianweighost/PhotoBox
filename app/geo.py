# -*- coding: utf-8 -*-
"""点亮的城市：离线中国城市边界定位（DataV GeoAtlas，GCJ02 坐标系）。

数据存 data/geo/cities.json（可由打包内置 models/geo 预置，或按需下载）。
照片 GPS（WGS84）→ GCJ02 纠偏 → 射线法落点 → photos.city / photos.province。
"""
import json
import os
import threading

from . import config, db, tasks

_state = {"on": False, "progress": "", "error": ""}
_lock = threading.Lock()
_task_id = None

GEO_DIR = os.path.join(config.data_dir(), "geo")
CITIES_JSON = os.path.join(GEO_DIR, "cities.json")
# 打包内置预置数据（构建时放 dist 旁 models/geo/cities.json）
BUNDLED = os.path.join(config.models_dir(), "geo", "cities.json")

MUNI = {"110000": "北京市", "120000": "天津市", "310000": "上海市", "500000": "重庆市"}
AREA_V3 = "https://geo.datav.aliyun.com/areas_v3/bound"

_cities = None  # 缓存 [{city, province, bbox:[minx,miny,maxx,maxy], rings:[[[x,y],...]]}]


def status() -> dict:
    return {"installed": is_ready(), "running": _state["on"], "progress": _state["progress"],
            "error": _state["error"], "cities": len(_cities or [])}


def is_ready() -> bool:
    """运行时数据或打包内置数据任一存在即可用（_load 会自动复制内置数据）。"""
    return os.path.exists(CITIES_JSON) or os.path.exists(BUNDLED)


def _wgs2gcj(lat, lon):
    if not (72.004 <= lon <= 137.8347 and 0.8293 <= lat <= 55.8271):
        return lat, lon
    a, ee = 6378245.0, 0.00669342162296594323
    import math
    radlat = lat / 180 * math.pi
    magic = math.sin(radlat)
    dLat = 20 * math.sin(18 * math.pi * lon) / 3 * math.sqrt(0.2 + 20 * (1 - magic * magic)) / 3 * 2 * math.pi / 180
    dLon = 20 * math.sin(9 * math.pi * lon) / 3 * math.sqrt(0.2 + 20 * (1 - magic * magic)) / 3 * 2 * math.pi / 180
    dLat += 20 * math.sin(6 * math.pi * lon) / 3 * 2 * math.pi / 180
    dLon += 20 * math.cos(6 * math.pi * lat + math.pi / 180) / 3 * 2 * math.pi / 180
    dLat += 20 * math.sin(2 * math.pi * lat) / 3 * 2 * math.pi / 180
    dLon += 20 * math.cos(2 * math.pi * lon) / 3 * 2 * math.pi / 180
    radlon = lon / 180 * math.pi
    sq = math.sqrt(1 - ee * magic * magic)
    dLat2 = (dLat * 180) / (a * (1 - ee) / (sq * sq) * math.cos(radlon) * math.pi)
    dLon2 = (dLon * 180) / (a / sq * math.cos(radlon) * math.pi)
    return lat + dLat2, lon + dLon2


def _in_ring(x, y, ring) -> bool:
    inside = False
    n = len(ring)
    j = n - 1
    for i in range(n):
        xi, yi = ring[i]
        xj, yj = ring[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def _load() -> list:
    global _cities
    if _cities is not None:
        return _cities
    src = CITIES_JSON if is_ready() else (BUNDLED if os.path.exists(BUNDLED) else None)
    if src is None:
        return []
    if src is not CITIES_JSON:
        os.makedirs(GEO_DIR, exist_ok=True)
        import shutil
        shutil.copyfile(src, CITIES_JSON)
    with open(CITIES_JSON, encoding="utf-8") as f:
        _cities = json.load(f)
    return _cities


def locate(lat: float, lon: float) -> tuple[str, str] | None:
    """返回 (城市, 省份) 或 None。"""
    cities = _load()
    if not cities:
        return None
    glat, glon = _wgs2gcj(lat, lon)
    for c in cities:
        bx = c["bbox"]
        if not (bx[0] <= glon <= bx[2] and bx[1] <= glat <= bx[3]):
            continue
        for ring in c["rings"]:
            if _in_ring(glon, glat, ring):
                return c["city"], c["province"]
    return None


def _rings_from_geom(geom) -> list:
    """MultiPolygon/Polygon → 外环列表（忽略内洞，误差可接受）。"""
    rings = []
    if not geom:
        return rings
    if geom.get("type") == "Polygon":
        rings.append(geom["coordinates"][0])
    elif geom.get("type") == "MultiPolygon":
        for poly in geom["coordinates"]:
            rings.append(poly[0])
    return rings


def _bbox(rings) -> list:
    xs = [p[0] for r in rings for p in r]
    ys = [p[1] for r in rings for p in r]
    return [min(xs), min(ys), max(xs), max(ys)]


def _download_blocking() -> None:
    import urllib.request
    os.makedirs(GEO_DIR, exist_ok=True)
    out = []
    _state["progress"] = "获取省级行政区…"
    tasks.event(_task_id, "获取省级行政区列表…")
    with urllib.request.urlopen(f"{AREA_V3}/100000_full.json", timeout=30) as r:
        prov = json.load(r)
    feats = [f for f in prov["features"] if str(f["properties"].get("adcode", "")).isdigit()]
    total = len(feats)
    tasks.update(_task_id, total=total)
    for i, f in enumerate(feats):
        ad = str(f["properties"]["adcode"])
        name = f["properties"]["name"]
        _state["progress"] = f"下载城市边界 {i + 1}/{total}（{name}）"
        tasks.update(_task_id, done=i + 1, current=name)
        if ad in MUNI:  # 直辖市：省级边界即城市
            rings = _rings_from_geom(f.get("geometry"))
            if rings:
                out.append({"city": MUNI[ad], "province": MUNI[ad], "rings": rings,
                            "bbox": _bbox(rings)})
            continue
        try:
            with urllib.request.urlopen(f"{AREA_V3}/{ad}_full.json", timeout=30) as r:
                sub = json.load(r)
            for cf in sub["features"]:
                cname = cf["properties"].get("name")
                rings = _rings_from_geom(cf.get("geometry"))
                if cname and rings:
                    out.append({"city": cname, "province": name, "rings": rings,
                                "bbox": _bbox(rings)})
        except Exception:
            pass  # 单省失败不阻断
    with open(CITIES_JSON, "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, separators=(",", ":"))
    global _cities
    _cities = None  # 失效缓存
    _state["progress"] = f"完成（{len(out)} 个城市）"
    tasks.event(_task_id, f"完成，共 {len(out)} 个城市", "ok")


def start_install() -> bool:
    global _task_id
    with _lock:
        if _state["on"]:
            return False
        _state["on"] = True
        _state["error"] = ""
        _task_id = tasks.start("geo", "下载城市边界数据")
    def _run():
        try:
            _download_blocking()
            tasks.finish(_task_id, "done")
        except Exception as e:
            _state["error"] = f"{type(e).__name__}: {e}"
            tasks.finish(_task_id, "error", f"{type(e).__name__}: {e}")
        finally:
            _state["on"] = False
    threading.Thread(target=_run, daemon=True).start()
    return True


def start_assign() -> bool:
    """为所有带 GPS 的照片重新定位城市（后台）。"""
    global _task_id
    if not is_ready():
        return False
    if _state["on"]:
        return False
    _state["on"] = True
    _state["error"] = ""
    _task_id = tasks.start("geo", "按 GPS 定位城市")
    def _run():
        conn = db._connect()
        try:
            rows = conn.execute(
                "SELECT id, lat, lon FROM photos WHERE lat IS NOT NULL AND lon IS NOT NULL"
            ).fetchall()
            _state["progress"] = f"定位 0/{len(rows)}"
            tasks.update(_task_id, total=len(rows))
            tasks.event(_task_id, f"待定位 {len(rows)} 张带 GPS 照片")
            n = 0
            for r in rows:
                res = locate(r["lat"], r["lon"])
                city, prov = (res if res else (None, None))
                conn.execute(
                    "UPDATE photos SET city=?, province=? WHERE id=?",
                    (city, prov, r["id"]),
                )
                n += 1
                tasks.update(_task_id, done=n)
                if n % 20 == 0:
                    _state["progress"] = f"定位 {n}/{len(rows)}"
                    if city:
                        tasks.event(_task_id, f"已定位 {n}/{len(rows)}：{city}")
                    conn.commit()
            conn.commit()
            _state["progress"] = f"完成（{len(rows)} 张）"
            tasks.finish(_task_id, "done")
        except Exception as e:
            _state["error"] = f"{type(e).__name__}: {e}"
            tasks.finish(_task_id, "error", f"{type(e).__name__}: {e}")
        finally:
            _state["on"] = False
    threading.Thread(target=_run, daemon=True).start()
    return True
