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
- **房颤模型**：旧链路只在 Django 侧加载（`all/models/dnn_model_seed_{42,53,71}.pth`，3 模型集成，600 点信号，演示权重）；风险中心的心电管线 `all/ecg/signal.py` 另接外部预训练 **SiamAF（Res34SimSiam）** 单源模型（`all/models/af_siamaf_final.pt`，2400 点 / 最长 30s，可选资产），只做「规则判正常但模型概率高」的安全升级，不单独下结论。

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

前置：Python 3.12 + `pip install -r requirements.txt`。
本机实测 Python 为 `D:\python3.12\python.exe`。

> 说明：仓库只提交前端构建产物 `frontend/dist/`（由 nginx 直接托管），**不含** React 源码与 `package.json`；
> 因此 `npm install` / `npm run dev` / `npm run build` 在只有 dist 的发布包里不可用，需另行恢复 `src/`、`vite.config.*`。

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
| `RISK_API_BASE` | 空（同源） | 风险中心页面调用 p30 接口的基址：生产留空，走 nginx 同源 `/api/*`；本地跨源调试可设 `http://127.0.0.1:8000`（需 CORS 与 `credentials` 配合） |
| `DJANGO_DB_ENGINE` | `sqlite` | 设为 `postgresql` 切换生产库，另需 `DJANGO_DB_NAME`（必填）/ `DJANGO_DB_USER` / `DJANGO_DB_PASSWORD` / `DJANGO_DB_HOST` / `DJANGO_DB_PORT` / `DJANGO_DB_CONN_MAX_AGE` |

数据库默认 `all/db.sqlite3`（迁移已包含 `0005`：LoginAttempt、Alert/AlertSettings、机构端四表）。
生产切换 PostgreSQL：设置上表变量并安装 `psycopg[binary]`（见 requirements.txt 注释），迁移在各库独立执行。

**备份**：`python scripts/backup_db.py [--keep N]`——SQLite 在线备份 / PostgreSQL 调 `pg_dump`，
产物在 `backups/`（已 gitignore），自动清理超龄备份，退出码 0/1 可被定时任务直接消费。

**静态敏感字段加密**（阶段5）：`VisitRecord.content`（随访内容）经 `EncryptedTextField` 透明加密——
密钥来自 `DJANGO_FIELD_ENCRYPTION_KEY`（`python all/manage.py genfieldkey` 生成）。
`DEBUG=0` 时未配置该密钥会**拒绝启动**（避免波形/病历明文入库）；`DEBUG=1` 下明文兼容、历史明文仍可读。
加密字段不可做数据库内容检索。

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

**FastAPI（旧接口自身不带 `/api` 前缀，由 nginx `location /api/` 剥前缀转发；新增房颤接口自带 `/api` 前缀，走不剥前缀的 `location ~ ^/api/(ecg|risk|recheck|org)/`；所有写请求需 `X-Requested-With: XMLHttpRequest`）**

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
- **权重登记**：`all/models/` 是唯一权重目录，`all/models/manifest.json` 登记 16 个文件的 SHA-256、大小、口径与训练来源。服务启动前由 `all/model_registry.py` 校验；哈希不符、维度不符（17 维）或房颤 `state_dict` 键不匹配都会**拒绝加载并返回明确错误**，不再用 `strict=False` + 裸 except 静默降级。`yc/glucose_prediction_system/models/` 的三份重复副本已删除（哈希与主干完全一致且无引用）。其中 `af_siamaf_final.pt`（角色 `af_dnn_siamaf`）登记为**可选**资产：缺失只降级为纯规则筛查，不阻塞启动；`xgb_model.pkl` 属实验线，同样可选。换权重后运行 `cd all && python tests/check_models.py`：脚本逐项比对 sha256 与体积并列出需更新条目（manifest 需手工同步）。`/health` 只返回 `model_ready` 布尔值，详细错误写服务日志。

---

## 7. 安全现状

已落实：CSRF 中间件全量生效（已移除 6 个 `@csrf_exempt`，页面由 `@ensure_csrf_cookie` 下发 token）、`SameSite=Lax` + `HttpOnly` 会话 cookie、FastAPI 写请求的自定义头与 Origin 双重校验、CORS 白名单、数据库共享的登录失败限流、注册密码策略与同 IP 防刷（普通用户，不接受权限字段）、配置外置、生产模式强制密钥与收紧 `ALLOWED_HOSTS`。

上线前仍须完成：更换所有默认口令、`DEBUG=0` + HTTPS、把 `ALLOWED_HOSTS`/反向代理域名配好、改用 PostgreSQL 等生产数据库、为模型权重建立版本管理与校验。

---

## 8. 测试与构建

```bash
# 模型权重登记校验（无需启动服务；从 all/ 目录执行）
cd all
python tests/check_models.py

# 引擎与规则冒烟（不建库）
python tests/smoke_test.py

# Django 静态检查（仍在 all/ 目录内）
python manage.py check
python manage.py makemigrations --check

# 前端生产构建（仅当恢复了 frontend 源码后才可用；发布包只有 dist/）
# cd yc/glucose_prediction_system/frontend && npm run build
```

冒烟测试覆盖：服务健康、权重登记校验、跨站写防护、登录限流、单点登录会话互通、Django CSRF、录入/预测/解释的两侧一致性、用户隔离、两侧自助注册（弱口令/重复用户名/权限/会话互通）。测试用临时账号并自动清理，不污染演示数据。

> 前端源码不在本仓库的发布包内（只有 `frontend/dist/`）。如需重建 dist，先恢复源码与 `package.json`；
> Windows 下 `npm run build` 需要 `lightningcss-win32-x64-msvc` 原生绑定，若 `node_modules` 只有 linux 包，
> 用 `npm pack lightningcss-win32-x64-msvc@1.32.0` 解到 `node_modules/` 即可。

---

## 9. 已知限制 / 待办

| 项 | 现状 |
|---|---|
| ~~CDN~~ | 已本地化（阶段0）：Bootstrap / Icons / Chart.js 在 `all/static/vendor/`，断外网可用 |
| ~~SHAP~~ | `shap` 已转为必选依赖，走真 TreeExplainer 路径（阶段0） |
| ~~机构端~~ | 已上线 MVP（阶段4）：机构工作台 / 辖区居民 / 健康档案 / 随访 / 统计报表，按居民授权隔离；Django Admin 仅作运维审计 |
| 生产部署 | 前端 `dist/` 与 Django 静态资源尚无统一反向代理；未用 gunicorn/whitenoise |
| 数据 | SQLite 与演示数据不入库（已加 `.gitignore`）；权重已收敛到单一目录并做 SHA-256 校验，但尚无训练→评估→版本发布→回滚的完整流程；数据库已有 `scripts/backup_db.py`（SQLite 在线备份 / PostgreSQL pg_dump），迁移仍靠 `manage.py migrate` |
| 工程化 | 已有 unittest 用例（all/tests/，118 个，含 FastAPI TestClient 的 20 条 HTTP 用例与 8 条页面用例，运行方式见 11.9）；无 CI 流水线；前端单包 1.35 MB 未做代码分割 |
| 文档 | 30 分钟房颤预警已按实现口径补齐（第 11 节）；SHAP、机构端描述与历史文档的差异见第 10 节 |

---

## 10. 历史文档归档

- `all/README.md`（582 行）：合并前 Django 单系统说明，仍写「Django 4.x / 前后端分离 / localStorage 双重存储 / 仅 CSV·TXT」，**与现状不符**，仅作功能清单追溯。
- `yc/glucose_prediction_system/frontend/README.md`：Vite 官方模板说明，与本项目无关。
- `yc/血糖预测模型训练核心代码.md`：训练实验说明，对应 18 点 / 43 维实验线。
- `yc/1.py`：项目脚手架脚本。

如需清理，请以本文件和 `tests/smoke_test.py` 的行为为准。
---

## 11. 30 分钟房颤风险预警（v1.0，2026-11-29 新增）

### 11.1 定位与合规边界

- 以 24h CGM 作为**代谢背景信号**，预测未来 30 分钟内「心电确认房颤」的概率 p30；用户用
  手持单导联心电设备按节奏自检上传。
- 系统只做**筛查提示**：全站文案为「疑似 / 建议复核 / 建议就医」，不出现「诊断 / 确诊」；
  疑似记录必须由医生判读。所有风险接口都返回 `disclaimer` 字段，页面固定展示同一句话。

### 11.2 处理链路

```
上传波形 ──▶ 校验(采样率/量纲/时长/导联) ──▶ 质量门控(电极脱落/平线/饱和/基线漂移)
        ──▶ 50Hz 陷波 + 0.5–40Hz 带通 + 中值滤波 ──▶ R 峰 / RR / HRV
        ──▶ 节律筛查(规则) ──▶ 个人基线比对(RR 变异 + 形态模板)
        ──▶ 分类模型(SiamAF，可选，仅安全升级) ──▶ 结论(model_status 标注)
        ──▶ p30(16 维 logistic) ──▶ 三级规则 + 迟滞 ──▶ 复核任务 / 告警
```

质量门控不通过（`status=rejected`）只留档、不进推理、不写风险等级，页面提示「请重测」。

### 11.3 数据表（`all/diagnosis/risk_models.py`，迁移 `0008_risk_ecg_30min`）

| 表 | 用途 |
|---|---|
| `EcgRecord` | 心电记录：波形（zlib + Fernet，`BinaryField`，存储层统一 250Hz）、质量分、结论、心率、算法版本 |
| `EcgBaseline` | 个人基线：版本化不覆盖，保留最近 5 版，`valid_until` 90 天 |
| `RiskProfile` | 临床信息：年龄、糖尿病病程、HbA1c、CHA2DS2-VA 相关病史、OSA、BMI |
| `RiskSnapshot` | 每次 p30 评估结果（默认 15 分钟落一条，避免每 5 分钟写爆表） |
| `RiskLevelState` | 当前等级（每用户唯一行）+ 迟滞状态（`residency_until` / `pending_level` / `confirm_streak`） |
| `RecheckTask` | 复核任务：等级、间隔、到期时间、状态、通道、尝试次数 |
| `RecheckEvent` | 复核闭环留痕：上传 / 完成 / 跳过 / 提醒 / 升级 / 降级 |
| `RiskConfig` | 阈值与节奏的键值载体（默认值由数据迁移写入） |
| `DeviceToken` | 设备令牌：只存 sha256，可吊销，用于设备免交互上传 |

复用既有的 `Alert` / `AlertSettings`（免打扰）、`Organization` / `OrgMembership` /
`ResidentAuthorization`（机构授权）、`VisitRecord` / `FeedbackRecord`。

### 11.4 接口（FastAPI :8000，生产经 nginx 转发；新路径保留 `/api` 前缀，见 11.8）

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/ecg/upload` | 上传波形 + 元数据，同步质量门控，返回记录号与结论；支持 `X-Device-Token` |
| POST | `/api/ecg/{id}/analyze` | 重跑分析（仅本人） |
| GET | `/api/ecg/latest` | 最近一条心电记录（首页「最近心电」用；无记录返回 `record: null`） |
| GET | `/api/ecg/{id}` / `/api/ecg/{id}/waveform` | 记录详情 / 解密波形 |
| POST | `/api/ecg/{id}/baseline` | 把一个高质量且判正常的记录设为基线 |
| POST | `/api/risk/assess` | 提交血糖批次（或读库内样本）→ p30 + 等级 |
| GET | `/api/risk/current` / `/api/risk/history?hours=24` | 当前等级与 p30 曲线 |
| GET/PUT | `/api/risk/config` | 读 / 改阈值与复核节奏（PUT 仅 staff） |
| GET/PUT | `/api/risk/profile` | 读 / 改临床信息 |
| GET | `/api/recheck/tasks` | 待复核任务 |
| POST | `/api/recheck/{id}/done` | 标记完成并留痕 |
| GET | `/api/org/risk-board` | 机构看板（必须经 `ResidentAuthorization` 过滤，姓名脱敏） |

原有的 `/api/af/*`、血糖预测与联合风险接口保持兼容，新逻辑只走上述新路径。

### 11.5 模型状态（务必先读）

- p30 模型：`all/ecg/risk.py` + `all/models/risk30_logistic.json`，
  `MODEL_VERSION=risk30-prior-logistic-2026.11-v1`，**`trained=false` / `status=prior_uncalibrated`**。
  权重是临床先验注入（心电不规整、近期事件、血糖波动、TIR、CHA2DS2-VA 等 16 维），
  **不是真实配对标签训练出来的**，概率只能用于分层与提醒，不能对外宣称准确率。
  接入真实数据后按「训练 → AUROC/AUPRC/校准/每用户每天误报 → manifest 登记 → 灰度」替换。
- 心电筛查主体仍是规则：`all/ecg/signal.py` 的 `rhythm_screen` 是 RR 不规整规则
  （`method=rr-irregularity-v1`）。旧的 `SimpleDNNModel` 三 seed 集成权重仍是 `synthetic-v1`
  演示数据训练，新链路**不调用**它，避免把演示概率当成筛查依据。
- 新增的可选分类模型 **SiamAF**（论文 arXiv:2310.09203，上游 `chengstark/SiamAF` @`c05be9e`，MIT，
  Copyright (c) 2024 Zhicheng Guo；权重 `all/models/af_siamaf_final.pt`，10.9MB，单导联 ECG）：
  在规则结论之后以 2400 点（约 30s）输入推理，输出房颤概率，写入 `dnn` 字段。
  **升级策略是单向的**：仅当规则结论为 `normal` 且模型概率 ≥ `escalate_threshold`（默认 0.80）时
  把结论提升为 `inconclusive`（`escalated_by_dnn=true`），绝不把 `suspected_af` 降级、也绝不直接判房颤。
  `model_status` 因此有两种取值：`screening_rule_based`（权重缺失/推理失败）与
  `screening_rule_based+dnn`（已叠加模型）；算法版本升为 `ecg-pipeline-2026.12-v1`。
  该模型是院内床旁数据的外部预训练权重，**未做跨域校准**，跨设备/跨人群概率不可当真值使用，
  仅作筛查提示；替换或升级权重须同步 `manifest.json` 并在 `all/tests/test_ecg_siamaf.py` 校验。

### 11.6 分级、迟滞与复核节奏

| 级别 | 触发条件（阈值可配） | 动作 | 通道 |
|---|---|---|---|
| 高风险 | 心电疑似房颤；或红旗症状；或 p30 ≥ 0.30 且 CHA2DS2-VA ≥ 2 / 近 7 天疑似事件 | 立即上传 + 立即就医，不设间隔 | 站内强提醒 + 短信 + 机构端（可配家属），穿透免打扰 |
| 中风险 | 0.10 ≤ p30 < 0.30；或弱证据；或 CHA2DS2-VA 1–2 且糖尿病病程长 / HbA1c 高 / 血糖波动大 | 每日 3 次，最小间隔 4h | 站内 + 邮件 |
| 低风险 | p30 < 0.10 且无红旗、无近期事件、CHA2DS2-VA ≤ 1 | 默认每 7 天 1 次（可选 1/3/7/14/30 天） | 站内 + 邮件 |

防抖（`all/ecg/grading.py`）：升级需连续 2 次独立评估同向（红旗或心电阳性可直接升）；
降级需 24h 稳定且无新事件；同等级超过 14 天强制重评；每人每日告警上限 3 次。
默认值集中在 `RiskConfig`，页面/接口改动即时生效。

### 11.7 页面

| 路径 | 内容 |
|---|---|
| `/risk/` | 风险中心：等级卡、p30 + 置信区间 + 证据等级、Top-3 归因、24h 曲线、上传波形、设为基线、待复核、临床信息、参数表单 |
| `/risk/recheck/` | 复核任务与最近 50 条留痕 |
| `/risk/board/` | 机构看板：仅授权居民、姓名脱敏、按等级排序 |

导航入口已加在 `all/templates/base.html`（居民「风险中心」、机构「风险看板」）；
图表用仓库内已有的 Chart.js，无新增前端依赖。

### 11.8 运维与部署

```bash
# 1) 迁移（先备份数据库）
python manage.py migrate
# 2) 每 5 分钟扫描复核任务（新 release 生效后执行一次）
sudo systemctl enable --now manbing-recheck.timer
# 3) 手动触发一次，确认输出
python manage.py scan_recheck --json
```

- systemd 单元在 `server-config/systemd/manbing-recheck.service` / `.timer`，
  复用 `/srv/manbing/venv` 与 `/srv/manbing/shared/.env`；不引入 Celery / Redis。
- **换权重红线**：必须同步更新 `all/models/manifest.json` 的 `sha256` / `size` / `version` / `changelog`，
  否则 `model_registry.checked_path()` 拒绝加载。
- **环境变量红线**：`shared/.env` 永远不要用本地版本覆盖——`DJANGO_FIELD_ENCRYPTION_KEY` 一变，
  已加密的病历/随访/波形永久不可解。
- **nginx 改动**：`server-config/nginx/manbing-ip` 新增 `location ~ ^/api/(ecg|risk|recheck|org)/`，
  `proxy_pass http://glucose_api;` **不带尾斜杠**以保留 `/api`；旧的 `location /api/` 继续剥前缀服务旧接口，两者并存。
- **环境变量**：`RISK_API_BASE` 生产留空（同源经 nginx）；本地跨源调试才设置。
- 上线顺序：上传新 release → `migrate` → 切 `current` 软链 → 重启 `manbing-django` 与 `manbing-api`
  → `systemctl daemon-reload && systemctl enable --now manbing-recheck.timer` → `curl /api/health` 验证。
- **验证命令**：`curl -k -i https://8.137.207.209:8443/api/risk/current` 应返回 `401`（未登录）；
  若返回 `404`，说明 nginx 仍在剥 `/api` 前缀或未 reload。
- 定时单元路径必须与另两个 unit 一致（`/srv/manbing/releases/current/...`）；可用
  `systemctl start manbing-recheck.service && journalctl -u manbing-recheck -n 20` 确认扫描有输出。

### 11.9 测试

```bash
cd all
# 需要 torch（旧房颤 DNN 依赖，all/core/views.py 顶层 import）；
# 本机未安装时可用不加载 URLconf 的 settings 存根跑单元测试，存根不要入库
python manage.py test tests -v 2
# 资产登记校验（sha256 / 体积 / 版本 / changelog）
python tests/check_models.py
# 不建库的冒烟：规则与风险模型可加载
python tests/smoke_test.py
```

覆盖：波形解析与质量门控、节律筛查、三级分级与迟滞、端到端上传→基线→告警→复核、
机构看板授权隔离与姓名脱敏、配置读写。

### 11.10 已知限制

- p30 未训练、未校准（见 11.5）；真实标签到位前不应作为临床决策依据。
- 心电为 RR 规则筛查，不做房颤形态学判读；疑似一律要求医生复核。
- 短信与机构通知当前落 `Alert`（站内）+ 邮件（开发环境为 console backend），短信网关尚未接入。
- 单机 SQLite；计划书要求 PostgreSQL 18 + 波形 `bytea`，迁移待做。
- 容量：250Hz × 30s 压缩后约 15–20KB/条；1000 人每日 3 条约 45–60MB/天（年增 16–22GB），
  超过 12 个月只保留特征与结论。
- 页面渲染级验证需先安装 torch（`all/core/views.py` 顶层 import），当前仅做模板编译与纯逻辑测试。

## 12. 血糖 3 小时预测（v1.0，2026-11-29 新增）

### 12.1 定位

- 用最近 ≥2 小时的连续血糖（CGM 5 分钟网格），预测**未来 3 小时**每 5 分钟一点的血糖曲线、
  预计最低值及出现时间、三档风险与建议文案；与 §11 的房颤 p30 并列，共用同一份 CGM 序列。
- 独立模块、独立接口、独立表；§2–§10 的旧血糖接口（6 点窗口 17 维 XGB）与房颤接口语义**零改动**。
- 只做趋势提示，不做诊断；所有响应带 `disclaimer`。

### 12.2 处理链路

```
CGM 上传 ──▶ GlucoseSample(复用旧表, 分钟去重) ──▶ build_grid(5min, 段长≥2h)
        ──▶ HabitProfile(个人画像, 不足 3 天用训练期群体先验)
        ──▶ 29+6 维特征 ──▶ 6×HorizonModel(Ridge+HGBR) ──▶ 偏差校准 ──▶ 37 点曲线+区间带
        ──▶ pred_min / risk_level / 文案 ──▶ 快照(节流 15min) + HIGH 告警(冷却 30min)
```

### 12.3 数据表（迁移 `0010_glucose_forecast`）

| 表 | 关键字段 | 说明 |
| --- | --- | --- |
| `glucose_habit` | `baseline_bins`(96)、`meal_prob_bins`(96)、`meal_centers_min`、`response_scale`、`n_days`、`n_events`、`source` | 一人一条个人习惯画像 |
| `glucose_forecast` | `anchor_at`、`current_value`、`curve`(JSON 37 点)、`pred_min`、`pred_min_eta_min`、`pred_max`、`risk_level`、`habit_source`、`bias`、`model_version` | 预测快照，`unique(user, anchor_at)` |

### 12.4 模型资产

`all/models/glucose_forecast/` 下 `model_meta.json` + `model_h{30,60,90,120,150,180}.joblib`，
已全部登记进 `all/models/manifest.json`（`required=true`、`role=glucose_forecast_*`），
由 `model_registry.checked_path()` 校验 sha256/体积后加载。
**注意**：训练端 pickle 引用的包名是 `gfc.*`，已重新序列化为 `glucose_forecast.model.*`；
替换资产时不能直接用训练端原始 joblib，必须同步 manifest 的 `sha256`/`size`/`version`/`changelog`。

### 12.5 接口（经 nginx 的 `/api/` 前缀）

| 方法与路径 | 认证 | 说明 |
| --- | --- | --- |
| `GET /api/glucose/forecast` | 会话 | 现算不落库 |
| `POST /api/glucose/forecast/run` | 会话 + `X-Requested-With` | 现算并落快照，HIGH 生成 Alert |
| `GET /api/glucose/forecast/history?hours=24` | 会话 | 快照历史 |
| `GET /api/glucose/forecast/config` | 会话 | 参数 + 资产状态 + 习惯状态 |
| `GET /api/glucose/habit` | 会话 | 习惯画像摘要 |
| `POST /api/glucose/series` | 会话或 `X-Device-Token` | CGM 批量上传，`unit` 支持 mmol/L |

页面：`/glucose/forecast/`（导航「血糖预测」），只做展示与按钮，预测逻辑全在 FastAPI 侧。

### 12.6 定时任务与配置

```bash
cd /srv/manbing/releases/current/all && /srv/manbing/venv/bin/python manage.py run_glucose_forecast --json
sudo systemctl enable --now manbing-forecast.timer   # 开机 3 分钟后首次，此后每 5 分钟
```

可配项（`settings.py` 尾部，env 可覆盖）：`GLUCOSE_FORECAST_ENABLED=1`、`WARN_THR=70`、
`REMIND_THR=80`、`CURVE_STEP_MIN=5`、`FEATURE_WINDOW_MIN=720`、`HABIT_MIN_DAYS=3`、
`HABIT_WINDOW_DAYS=14`、`STALE_MIN=60`、`SNAPSHOT_GAP_MIN=15`、`ALERT_COOLDOWN_SEC=1800`。

### 12.7 测试与已知限制

```bash
cd all
python manage.py test tests -v 2          # 49 个用例（含新增 14 个）
python tests/check_models.py              # 15 条资产 sha256/体积校验
```

- 训练数据为合成/公开数据，模型只对类似人群有效，上线后需真实 CGM 前瞻验证与阈值复核。
- 区间带是训练集残差估计（80% 半带宽），不是临床置信区间。
- 存储统一 mg/dL，mmol/L 仅在接口层换算。
- 端到端演示（6 小时合成序列）：37 点曲线、单次推理约 36 ms；详见 `修改说明-血糖3小时预测适配.md`。
