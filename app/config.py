# -*- coding: utf-8 -*-
"""PhotoBox - 原生 Windows AI 相册（无 Docker）。"""
import os
import sys


def is_frozen() -> bool:
    return getattr(sys, "frozen", False)


def app_root() -> str:
    """应用根目录：打包后为 exe 所在目录，开发时为本文件上级目录。"""
    if is_frozen():
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def data_dir() -> str:
    """运行时数据目录（数据库、缩略图、可选模型）。

    优先级：PHOTOBOX_DATA 环境变量 > 打包后 %LOCALAPPDATA%/PhotoBox/data
    （单文件版 exe 放哪都复用同一份用户数据）> 开发时项目内 data/。
    """
    d = os.environ.get("PHOTOBOX_DATA")
    if d:
        os.makedirs(d, exist_ok=True)
        return d
    if is_frozen():
        d = os.path.join(os.environ.get("LOCALAPPDATA", app_root()), "PhotoBox", "data")
    else:
        d = os.path.join(app_root(), "data")
    os.makedirs(d, exist_ok=True)
    return d


def models_dir() -> str:
    """内置模型目录（人脸）。"""
    if is_frozen():
        return os.path.join(sys._MEIPASS, "models")  # noqa: SLF001
    return os.path.join(app_root(), "models")


def sem_model_dir() -> str:
    """语义模型目录（可选安装，可卸载）。"""
    d = os.environ.get("PHOTOBOX_SEM_DIR") or os.path.join(data_dir(), "sem_model")
    os.makedirs(d, exist_ok=True)
    return d


def static_dir() -> str:
    if is_frozen():
        return os.path.join(sys._MEIPASS, "static")  # noqa: SLF001
    return os.path.join(app_root(), "static")


def ffmpeg_path() -> str:
    if is_frozen():
        p = os.path.join(sys._MEIPASS, "binaries", "ffmpeg.exe")  # noqa: SLF001
        if os.path.exists(p):
            return p
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return "ffmpeg"


VERSION = "0.4.0"

HOST = os.environ.get("PHOTOBOX_HOST", "127.0.0.1")
PORT = int(os.environ.get("PHOTOBOX_PORT", "8686"))
DB_PATH = os.path.join(data_dir(), "photobox.db")
THUMB_DIR = os.path.join(data_dir(), "thumbs")
YOUNET = os.path.join(models_dir(), "yunet.onnx")
ARCFACE = os.path.join(models_dir(), "arcface_w600k_r50.onnx")

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".heic", ".heif"}
VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".avi", ".mkv", ".webm", ".wmv", ".flv", ".3gp"}
MEDIA_EXTS = IMAGE_EXTS | VIDEO_EXTS
THUMB_SIZE = 512
FACE_DET_SIZE = 640
FACE_SCORE = 0.55
CLUSTER_THRESHOLD = 0.50  # arcface 余弦相似度聚类阈值

TRASH_DIR_NAME = "PhotoBox-回收站"
UPLOAD_DIR_NAME = "PhotoBox-手机上传"
SEM_SOURCE_DEFAULT = "https://hf-mirror.com"
SEM_REPO_DEFAULT = "immich-app/XLM-Roberta-Large-Vit-B-16Plus"

# 默认场景标签（可在设置中自定义）
DEFAULT_SCENE_LABELS = ["风景", "美食", "宠物", "动物", "截图", "文档", "夜景", "建筑", "植物", "自拍", "海边", "雪景", "天空", "聚会", "运动", "婴儿", "汽车", "街景"]
