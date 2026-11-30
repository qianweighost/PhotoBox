# -*- coding: utf-8 -*-
"""人脸检测（YuNet）+ 特征提取（ArcFace w600k_r50）+ 聚类。"""
import numpy as np

from . import config

_det = None
_rec = None
_cv2 = None


def _get_cv2():
    global _cv2
    if _cv2 is None:
        import cv2
        _cv2 = cv2
    return _cv2

# ArcFace 112x112 标准 5 点模板（双眼、鼻、双嘴角）
DST_5PT = np.array(
    [
        [38.2946, 51.6963],
        [73.5318, 51.5014],
        [56.0252, 71.7366],
        [41.5493, 92.3655],
        [70.7299, 92.2041],
    ],
    dtype=np.float32,
)


def load_models() -> None:
    global _det, _rec
    cv2 = _get_cv2()
    if _det is None:
        _det = cv2.FaceDetectorYN.create(
            config.YOUNET, "", (config.FACE_DET_SIZE, config.FACE_DET_SIZE),
            score_threshold=config.FACE_SCORE,
        )
    if _rec is None:
        _rec = cv2.dnn.readNetFromONNX(config.ARCFACE)


def detect_faces(bgr: np.ndarray):
    """返回 [(x1,y1,x2,y2,score,kps5x2), ...]，坐标为原图尺度。"""
    load_models()
    h, w = bgr.shape[:2]
    scale = min(1.0, config.FACE_DET_SIZE / max(h, w))
    if scale < 1.0:
        cv2 = _get_cv2()
        small = cv2.resize(bgr, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
    else:
        small = bgr
    sh, sw = small.shape[:2]
    _det.setInputSize((sw, sh))
    _, faces = _det.detect(small)
    out = []
    if faces is None:
        return out
    for f in faces:
        x1, y1, fw, fh = f[0], f[1], f[2], f[3]
        score = float(f[14])
        kps = f[4:14].reshape(5, 2)
        # 还原到原图坐标
        inv = 1.0 / scale
        out.append(
            (
                float(x1 * inv), float(y1 * inv), float((x1 + fw) * inv), float((y1 + fh) * inv),
                score, kps * inv,
            )
        )
    return out


def align_face(bgr: np.ndarray, kps: np.ndarray) -> np.ndarray:
    """5 点相似变换对齐为 112x112，返回 ArcFace 输入张量 (1,3,112,112)。"""
    M = _similarity_transform(kps.astype(np.float32), DST_5PT)
    cv2 = _get_cv2()
    aligned = cv2.warpAffine(bgr, M, (112, 112), flags=cv2.INTER_LINEAR, borderValue=0)
    blob = aligned.astype(np.float32)
    blob = (blob - 127.5) / 127.5
    blob = blob.transpose(2, 0, 1)[None]  # (1,3,112,112)
    return blob


def _similarity_transform(src: np.ndarray, dst: np.ndarray) -> np.ndarray:
    """5 点相似变换（旋转+均匀缩放+平移），返回 2x3 仿射矩阵（warpAffine 约定）。"""
    s = src.reshape(-1, 1, 2).astype(np.float64)
    d = dst.reshape(-1, 1, 2).astype(np.float64)
    cv2 = _get_cv2()
    M, _ = cv2.estimateAffinePartial2D(s, d, method=cv2.LMEDS)
    if M is None:
        raise RuntimeError("相似变换估计失败")
    return M.astype(np.float32)


def embed(bgr: np.ndarray, kps: np.ndarray) -> np.ndarray:
    """返回 L2 归一化的 512 维人脸特征。"""
    load_models()
    blob = align_face(bgr, kps)
    _rec.setInput(blob)
    vec = _rec.forward().flatten()
    n = np.linalg.norm(vec)
    return (vec / (n + 1e-9)).astype(np.float32)


def recluster(threshold: float = None) -> int:
    """全量重聚类：贪心按簇心分配。返回人数。"""
    import pickle
    from . import db

    conn = db._connect()
    rows = conn.execute("SELECT id, embedding FROM faces").fetchall()
    if not rows:
        return 0
    th = threshold if threshold is not None else config.CLUSTER_THRESHOLD
    conn.execute("DELETE FROM clusters")
    conn.execute("UPDATE faces SET cluster_id=NULL")

    centers = []  # (sum_vec, count, cluster_id)
    counts = {}
    for r in rows:
        vec = np.frombuffer(r["embedding"], dtype=np.float32)
        best, best_sim = None, -1.0
        for i, (csum, cnt, cid) in enumerate(centers):
            sim = float(vec @ (csum / cnt))
            if sim > best_sim:
                best, best_sim = i, sim
        if best is not None and best_sim >= th:
            csum, cnt, cid = centers[best]
            centers[best] = (csum + vec, cnt + 1, cid)
            counts[cid] += 1
        else:
            cur = conn.execute("INSERT INTO clusters(name,rep_face_id) VALUES(NULL,NULL)").lastrowid
            centers.append((vec, 1, cur))
            counts[cur] = 1
        conn.execute("UPDATE faces SET cluster_id=? WHERE id=?", (centers[best][2] if best is not None else centers[-1][2], r["id"]))
    # 每簇选一个代表脸（面积最大）
    for csum, cnt, cid in centers:
        rep = conn.execute(
            "SELECT id FROM faces WHERE cluster_id=? ORDER BY (x2-x1)*(y2-y1) DESC LIMIT 1",
            (cid,),
        ).fetchone()
        if rep:
            conn.execute("UPDATE clusters SET rep_face_id=? WHERE id=?", (rep["id"], cid))
    conn.commit()
    return len(centers)
