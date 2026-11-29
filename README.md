# 溯光守律 · 慢病早期预警与基层数字健康辅助系统（合并后代码库）

> **本文件是当前代码库唯一权威说明。** `all/README.md`、`yc/glucose_prediction_system/frontend/README.md`
> 等为合并前 / 脚手架生成的历史文档，其中的架构、版本与存储描述已过时，见第 10 节。

---

## 1. 当前架构

原来两套系统（Django 主系统 + FastAPI/React 血糖预警原型）已合并为**一套数据、一套业务规则、一套登录会话**：

```
                    ┌──────────────────────────────┐
   浏览器 ──5173──▶ │ Vite 8 / React 19 (ECharts)  │  血糖预警可视化
                    └──────────────┬───────────────┘
                                   │ /api 代理
                    ┌──────────────▼───────────────┐
                    │ FastAPI :8000（无状态预警 API）│
                    └──────────────┬───────────────┘
   浏览器 ──8001──▶ ┌──────────────▼───────────────┐
                    │ Django 5.2 主系统（页面/登录）│  房颤检测 / 血糖监测 / 记录 / Admin
                    └──────────────┬───────────────┘
                                   │
              ┌────────────────────┼────────────────────┐
              ▼                    ▼                    ▼
     all/health_core.py     all/models/*.pkl      all/db.sqlite3
     共享业务主干            血糖双模型权重        4 张业务/审计表
```

- **共享主干** `all/health_core.py`：特征工程、风险分级、干预建议、落库、告警冷却、登录限流、可解释性。Django 与 FastAPI 都只调用它，不再各自实现一套。
- **共享数据**：`GlucoseSample`（输入序列）/ `GlucoseRecord`（血糖档案）/ `DiagnosisRecord`（房颤档案）/ `LoginAttempt`（登录审计）。所有状态来自数据库，服务重启、多进程、换设备结果一致。
- **共享会话**：FastAPI 签发 Django 兼容的 `sessionid` cookie，在 5173 登录后打开 8001 也是同一用户。
- **房颤模型**只在 Django 侧加载（`all/models/dnn_model_seed_{42,53,71}.pth`，3 模型集成，600 点信号）。

---

## 2. 目录

| 路径 | 作用 |
|---|---|
| `all/` | Django 主系统：`core/views.py`（页面 + API）、`diagnosis/`（模型/后台/迁移）、`templates/core/`、`health_core.py`、`models/`（权重）、`db.sqlite3` |
| `yc/glucose_prediction_system/backend/` | FastAPI `main.py`（统一预警 API）、`train.py`（主干训练）、`text.py`（实验线，已废弃口径） |
| `yc/glucose_prediction_system/frontend/` | Vite / React 前端，`src/App.jsx`，`vite.config.js` 配置 `/api` 代理 |
| `yc/archive/` | OhioT1DM 风格 XML 训练数据 |
| `tests/smoke_test.py` | 端到端冒烟测试 |
| `requirements.txt` / `.env.example` / `start_all.bat` | 依赖、配置模板、一键启动 |

---

## 3. 快速启动

前置：Python 3.12 + `pip install -r requirements.txt`；Node 18+ 且前端已 `npm install`。
本机实测 Python 为 `D:\python3.12\python.exe`。

**一键（Windows）**：双击 `start_all.bat`，会分别打开三个窗口（8001 / 8000 / 5173）。
脚本内置 `GLUCOSE_INPUT_COOLDOWN=0`（关闭 5 分钟录入节流，便于联调）与 `GLUCOSE_ALARM_COOLDOWN=60`。

**手动**：

```bash
# 1) Django 主系统 :8001
cd all
PYTHONPATH=<all 的绝对路径> python manage.py runserver 127.0.0.1:8001 --noreload

# 2) FastAPI 预警服务 :8000
cd yc/glucose_prediction_system/backend
GLUCOSE_INPUT_COOLDOWN=0 GLUCOSE_ALARM_COOLDOWN=60 \
  python -m uvicorn main:app --app-dir <backend 绝对路径> --host 127.0.0.1 --port 8000

# 3) React 前端 :5173
cd yc/glucose_prediction_system/frontend
npm run dev
```

访问：

| 入口 | 地址 | 说明 |
|---|---|---|
| React 血糖预警 | http://127.0.0.1:5173 | 登录后可录入、预测、查看判定依据与告警 |
| Django 主系统 | http://127.0.0.1:8001/ | 首页统计、房颤检测、血糖监测、我的记录、预警中心 |
| 机构端 | http://127.0.0.1:8001/org/ | 机构工作台、辖区居民、居民健康档案、随访记录、统计报表（仅机构账号） |
| Django 后台 | http://127.0.0.1:8001/admin/ | 四张表的检索/审计视图 |
| FastAPI 文档 | http://127.0.0.1:8000/docs | OpenAPI |

**用自己的账号登录**：React 登录页点「没有账号？立即注册」，或打开 http://127.0.0.1:8001/register/ 。
两处注册共用同一套校验与同一个用户表，注册成功后自动登录，且只创建普通用户（不能提权）。
密码需至少 8 位、非纯数字、非常见密码、不与用户名过于相似；同一 IP 一小时最多注册 10 个账号。

演示账号 `sn / 123456`、`gly / 123456`（**仅 `DEBUG=1` 时登录页才提示**，生产必须删除或改密）。

停止：关闭三个窗口，或对 8000/8001/5173 端口对应的进程执行 `taskkill /PID <pid> /F`。

---

## 4. 配置

复制 `.env.example` 为 `.env`（已被 `.gitignore` 排除），按需修改；进程环境变量优先级更高。
Django `settings.py` 与共享主干 `health_core.py` 都会读取它。

| 变量 | 默认 | 说明 |
|---|---|---|
| `DJANGO_SECRET_KEY` | 开发默认值 | **`DJANGO_DEBUG=0` 时未设置会拒绝启动** |
| `DJANGO_DEBUG` | `1` | 设为 `0` 时强制 HTTPS cookie、隐藏演示口令 |
| `DJANGO_ALLOWED_HOSTS` | `127.0.0.1,localhost,testserver` | 已不再默认 `*` |
| `LOGIN_MAX_FAILURES` / `LOGIN_FAILURE_WINDOW` / `LOGIN_LOCK_SECONDS` | `5` / `300` / `300` | 登录失败限流，状态存 `LoginAttempt` 表 |
| `GLUCOSE_INPUT_COOLDOWN` | `300` | 录入节流（秒），`0` 关闭 |
| `GLUCOSE_ALARM_COOLDOWN` | `1800` | HIGH 告警时间冷却（秒） |
| `GLUCOSE_ALLOWED_ORIGINS` | `http://127.0.0.1:5173,http://localhost:5173` | CORS 与写请求 Origin 白名单 |
| `DJANGO_DB_ENGINE` | `sqlite` | 设为 `postgresql` 切换生产库，另需 `DJANGO_DB_NAME`（必填）/ `DJANGO_DB_USER` / `DJANGO_DB_PASSWORD` / `DJANGO_DB_HOST` / `DJANGO_DB_PORT` / `DJANGO_DB_CONN_MAX_AGE` |

数据库默认 `all/db.sqlite3`（迁移已包含 `0005`：LoginAttempt、Alert/AlertSettings、机构端四表）。
生产切换 PostgreSQL：设置上表变量并安装 `psycopg[binary]`（见 requirements.txt 注释），迁移在各库独立执行。

**备份**：`python scripts/backup_db.py [--keep N]`——SQLite 在线备份 / PostgreSQL 调 `pg_dump`，
产物在 `backups/`（已 gitignore），自动清理超龄备份，退出码 0/1 可被定时任务直接消费。

**静态敏感字段加密**（阶段5）：`VisitRecord.content`（随访内容）经 `EncryptedTextField` 透明加密——
密钥来自 `DJANGO_FIELD_ENCRYPTION_KEY`（`python all/manage.py genfieldkey` 生成），未配置时明文兼容、
历史明文读取不受影响；加密字段不可做数据库内容检索。

---

## 5. 接口清单

**Django（页面 + JSON，均需登录；写接口需 CSRF token）**

| 路径 | 方法 | 作用 |
|---|---|---|
| `/`、`/login/`、`/register/`、`/logout/`、`/af/`、`/glucose/`、`/records/` | GET / POST | 页面；`/register/` 自助注册并自动登录 |
| `/api/af/predict/`、`/api/af/upload/` | POST | 房颤推理（手动输入 / CSV·TXT·NPY 上传），**自动落库**并返回 `record_id` |
| `/api/af/save/`、`/api/glucose/save/` | POST | 旧前端兼容端点，幂等 `noop`，不重复插入 |
| `/api/glucose/input/` | POST | 录入一个采样点并生成一条 `GlucoseRecord` |
| `/api/glucose/predict/`、`/api/glucose/explain/` | GET | 预测 / 特征归因 |
| `/api/glucose/history/`、`/api/glucose/clear/` | GET / POST | 采样序列 / 只清采样点（记录作为档案保留） |
| `/alerts/` | GET | 预警中心页面（列表、全部已读、触达设置） |
| `/api/alerts/list/`、`/api/alerts/read/`、`/api/alerts/settings/` | GET / POST | 预警列表 / 标记已读 / 免打扰与邮件开关 |
| `/org/`、`/org/residents/`、`/org/stats/` | GET | 机构工作台 / 辖区居民（搜索+风险筛选）/ 统计报表（仅机构账号） |
| `/org/residents/<id>/`、`/org/residents/<id>/visit/` | GET / POST | 居民健康档案 / 新增随访（需居民有效授权） |

**FastAPI（`/api` 前缀由 Vite 代理剥离；所有写请求需 `X-Requested-With: XMLHttpRequest`）**

| 路径 | 方法 | 作用 |
|---|---|---|
| `/auth/login`、`/auth/register`、`/auth/logout`、`/auth/me` | POST / POST / POST / GET | Django 兼容会话、自助注册、失败限流与注册防刷 |
| `/input_glucose`、`/reset` | POST | 录入 / 清空采样序列 |
| `/glucose_history`、`/predict`、`/explain` | GET | 序列 / 预测+`should_alarm` / 特征归因 |
| `/`、`/health` | GET | 服务信息 / 模型与数据库状态 |

---

## 6. 数据与算法口径

- **一次录入 = 1 个 `GlucoseSample` + 1 条 `GlucoseRecord`**。采样点保留最近 200 条；满 6 条时用双模型回填 `predicted_min / probability / risk_level / suggestion`，不足则标 `PENDING`。
- **风险**：当前值 <70 直接 HIGH；否则按「预测最低值 <70 + 斜率 < -1.5 + 概率 >0.75」判定 HIGH，其余分级见 `health_core.get_risk_level`。
- **告警冷却**：`get_alarm_state` 从 `GlucoseRecord` 推导「是否首次进入 HIGH」与「上次 HIGH 时间」，替代原型的进程内全局变量。
- **血糖模型口径**：6 点窗口 / 17 维特征 / XGBClassifier + XGBRegressor，权重为 `all/models/classifier.pkl` + `regressor.pkl`。重训用 `backend/train.py`（产物默认写回 `all/models/`）。
- **实验线**：`backend/text.py` + `features.py` 是 18 点窗口 / 43 维的单模型实验，产物 `xgb_model_experimental.pkl` **不会被线上加载**；`config.py` / `model.py` / `alarm.py` 同属实验线，请勿在服务进程中导入。
- **可解释性**：`explain_glucose` 装了 `shap` 时用 TreeExplainer 输出 SHAP 值；未安装时降级为局部扰动敏感度（**不是严格 SHAP，数值不可跨特征相加**）。响应中的 `method` / `method_note` 明确标注口径。`shap` 已列入必选依赖，正常环境均走真 SHAP 路径。
- **权重登记**：`all/models/` 是唯一权重目录，`all/models/manifest.json` 登记 6 个文件的 SHA-256、大小、口径与训练来源。服务启动前由 `all/model_registry.py` 校验；哈希不符、维度不符（17 维）或房颤 `state_dict` 键不匹配都会**拒绝加载并返回明确错误**，不再用 `strict=False` + 裸 except 静默降级。`yc/glucose_prediction_system/models/` 的三份重复副本已删除（哈希与主干完全一致且无引用）。换权重后运行 `python tests/check_models.py --refresh`。`/health` 会暴露 `model_integrity` 与 `model_load_errors`。

---

## 7. 安全现状

已落实：CSRF 中间件全量生效（已移除 6 个 `@csrf_exempt`，页面由 `@ensure_csrf_cookie` 下发 token）、`SameSite=Lax` + `HttpOnly` 会话 cookie、FastAPI 写请求的自定义头与 Origin 双重校验、CORS 白名单、数据库共享的登录失败限流、注册密码策略与同 IP 防刷（普通用户，不接受权限字段）、配置外置、生产模式强制密钥与收紧 `ALLOWED_HOSTS`。

上线前仍须完成：更换所有默认口令、`DEBUG=0` + HTTPS、把 `ALLOWED_HOSTS`/反向代理域名配好、改用 PostgreSQL 等生产数据库、为模型权重建立版本管理与校验。

---

## 8. 测试与构建

```bash
# 模型权重登记校验（无需启动服务）
python tests/check_models.py
python tests/check_models.py --refresh   # 更换权重后同步 sha256 / size

# 端到端冒烟测试（需三个服务已启动），27 项断言
python tests/smoke_test.py

# Django 静态检查
python all/manage.py check
python all/manage.py makemigrations --check

# 前端生产构建（产物 frontend/dist/）
cd yc/glucose_prediction_system/frontend && npm run build
```

冒烟测试覆盖：服务健康、权重登记校验、跨站写防护、登录限流、单点登录会话互通、Django CSRF、录入/预测/解释的两侧一致性、用户隔离、两侧自助注册（弱口令/重复用户名/权限/会话互通）。测试用临时账号并自动清理，不污染演示数据。

Windows 下 `npm run build` 需要 `lightningcss-win32-x64-msvc` 原生绑定；若 `node_modules` 只有 linux 包，用 `npm pack lightningcss-win32-x64-msvc@1.32.0` 解到 `node_modules/` 即可（本机已处理）。

---

## 9. 已知限制 / 待办

| 项 | 现状 |
|---|---|
| ~~CDN~~ | 已本地化（阶段0）：Bootstrap / Icons / Chart.js 在 `all/static/vendor/`，断外网可用 |
| ~~SHAP~~ | `shap` 已转为必选依赖，走真 TreeExplainer 路径（阶段0） |
| ~~机构端~~ | 已上线 MVP（阶段4）：机构工作台 / 辖区居民 / 健康档案 / 随访 / 统计报表，按居民授权隔离；Django Admin 仅作运维审计 |
| 生产部署 | 前端 `dist/` 与 Django 静态资源尚无统一反向代理；未用 gunicorn/whitenoise |
| 数据 | SQLite 与演示数据不入库（已加 `.gitignore`）；权重已收敛到单一目录并做 SHA-256 校验，但尚无训练→评估→版本发布→回滚的完整流程，也无数据库备份/迁移脚本 |
| 工程化 | 无单元测试框架与 CI 流水线；前端单包 1.35 MB 未做代码分割 |
| 文档 | 计划书中的 30 分钟预测、SHAP、机构端等描述与代码口径不完全一致，见第 10 节 |

---

## 10. 历史文档归档

- `all/README.md`（582 行）：合并前 Django 单系统说明，仍写「Django 4.x / 前后端分离 / localStorage 双重存储 / 仅 CSV·TXT」，**与现状不符**，仅作功能清单追溯。
- `yc/glucose_prediction_system/frontend/README.md`：Vite 官方模板说明，与本项目无关。
- `yc/血糖预测模型训练核心代码.md`：训练实验说明，对应 18 点 / 43 维实验线。
- `yc/1.py`：项目脚手架脚本。

如需清理，请以本文件和 `tests/smoke_test.py` 的行为为准。
