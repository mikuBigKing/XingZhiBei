# Glucose Prediction System（已合并）

本目录原为独立的 FastAPI + Vite/React 血糖预警原型，现已与 `all/` 的 Django 主系统合并：
FastAPI 变为无状态预警 API，共用 `all/health_core.py`、`all/models/` 权重、`all/db.sqlite3`
与 Django session cookie。

**当前架构、启动命令、接口清单与已知限制请以仓库根目录 `README.md` 为准。**

- `backend/main.py`：统一预警 API（含 `/auth/*`、`/predict`、`/explain`）
- `backend/train.py`：与线上 6 点 / 17 维口径一致的主干训练入口
- `backend/text.py`、`features.py`、`config.py`、`model.py`、`alarm.py`：18 点 / 43 维实验线，线上不加载
- `frontend/`：Vite 8 / React 19 前端，`/api` 代理到 :8000
