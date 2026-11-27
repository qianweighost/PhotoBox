# PhotoBox 📸

**本地优先的原生 Windows AI 相册 —— 无 Docker、无账号、无云端。**

> v0.2 · 模型内置、数据全留在本机，主打「飞牛相册式」的整理体验。

## 特性（v0.2）

| 分类 | 功能 |
|---|---|
| 照片 | 时间线（按拍摄日期分组）、最近添加、收藏、那年今日 |
| 人物 | YuNet 人脸检测 + ArcFace 聚类，一键命名（模型内置，离线可用） |
| 智能标签 | 多语言 CLIP 零样本场景分类（风景/美食/截图/夜景…标签可自定义） |
| 语义搜索 | 中文以文搜图（模型按需安装，约 2GB，一次性下载后完全离线） |
| 视频支持 | 缩略图抽帧、时长、按类型筛选、大图页内嵌播放（ffmpeg 内置） |
| 地图 | 高德瓦片足迹地图（WGS84→GCJ02 纠偏），点击落点查看照片 |
| 相册 | 手动相册 + 搜索结果一键存为智能相册 |
| 查重 | 完全相同（SHA-1）+ 相似（感知哈希）分组，合并移入回收站 |
| 回收站 | 移入照片库内回收文件夹，可还原、可彻底删除 |
| 手机备份 | 局域网上传入口（设置开启 LAN 后手机浏览器直传） |
| 媒体管理 | 文件夹 / 媒体类型聚合、手动+AI 混合标签、幻灯片播放 |

**隐私**：照片永不移动、永不上传；所有索引（SQLite）与缩略图保存在本机；卸载只清索引不动原图。

## 架构

- 后端：Python 3.13 + FastAPI/uvicorn，`127.0.0.1:8686`
- AI：onnxruntime（YuNet / ArcFace / 多语言 CLIP），模型源 `hf-mirror.com`
- 存储：SQLite（WAL）+ 缩略图缓存目录
- 打包：PyInstaller onedir → IExpress 单文件安装器（免管理员）

```
app/
  config.py    路径/版本/阈值
  db.py        SQLite（photos/faces/clusters/albums/trash）
  scanner.py   只读扫描：EXIF、缩略图、视频抽帧、人脸、语义向量
  faces.py     人脸检测/特征/聚类
  sem.py       语义模型按需安装 + 图文编码 + 场景标签
  server.py    REST API
static/index.html  单页界面（无框架，原生 JS）
installer/         打包脚本（build-setup.ps1 → PhotoBox-Setup-vx.y.exe）
```

## 使用

开发运行：

```bash
python -m app    # 浏览器自动打开 http://127.0.0.1:8686
```

安装包：双击 `PhotoBox-Setup-v0.2.exe`（免管理员，装到 `%LOCALAPPDATA%\PhotoBox`）。

## 语义模型（可选）

设置 → AI 模型 → 安装（默认源 hf-mirror.com，可配置仓库与下载源），安装后启用：
- 中文以文搜图
- 场景智能标签

卸载即删模型文件并清空向量，照片不受影响。

## Roadmap

- [ ] OCR 票证识别（参考 TrailSnap/行影集）
- [ ] 点亮的城市 / 年度报告
- [ ] AI 旅行日记（接入本地 LLM API）
- [ ] 十万张级性能优化（分块相似比对、多进程扫描）
- [ ] Live Photo 支持

## License

MIT
