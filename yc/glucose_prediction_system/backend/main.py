"""血糖预警 API（合并后的统一后端）。

架构调整（与 Django 主系统合并）：
    - 数据：不再使用模块级 glucose_history，全部读写 Django 的
      GlucoseSample / GlucoseRecord（all/db.sqlite3），按用户隔离、重启不丢。
    - 算法：不再内联特征工程与模型加载，统一引用共享主干 all/health_core.py，
      与 Django 使用同一份模型权重、同一套风险分级与干预建议。
    - 登录：签发/校验 Django 兼容的 session cookie，与 8001 的 Django 登录互通，
      在 5173 登录后打开 8001 也是同一会话。
    - 状态：输入节流与告警冷却都从数据库记录推导，服务本身无进程内可变状态，
      因此 uvicorn 重启、多 worker、换设备看到的结果一致。

运行时需能找到 all/ 目录（通过路径推导，不依赖当前工作目录）。
"""
import logging
import math
import os
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import FastAPI, Depends, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool

# ============================================================
# 挂载 Django 主系统（唯一数据源 / 业务主干）
# ============================================================
BACKEND_DIR = Path(__file__).resolve().parent
ALL_DIR = BACKEND_DIR.parents[2] / "all"   # backend -> glucose_prediction_system -> yc -> manbing
if not (ALL_DIR / "manage.py").exists():
    raise RuntimeError(f"未找到 Django 主系统目录: {ALL_DIR}")
if str(ALL_DIR) not in sys.path:
    sys.path.insert(0, str(ALL_DIR))

import health_core as hc  # noqa: E402  （内部会自行 django.setup()）

from django.contrib.auth import authenticate  # noqa: E402
from django.contrib.auth.models import User  # noqa: E402
from django.contrib.sessions.backends.db import SessionStore  # noqa: E402
from django.db import connections  # noqa: E402
from django.db import Error as DjangoDBError  # noqa: E402

# Django 会话内部键名（直接字面量，避免不同版本常量位置差异）
_SESSION_KEY = "_auth_user_id"
_BACKEND_SESSION_KEY = "_auth_user_backend"
_HASH_SESSION_KEY = "_auth_user_hash"
_AUTH_BACKEND = "django.contrib.auth.backends.ModelBackend"

logger = logging.getLogger("glucose_api")

# 所有对外响应的统一合规声明（P2-16）：只能表述为筛查提示。
DISCLAIMER = "筛查提示，不构成诊断；疑似需由医生判读"

# 单次请求的样本硬上限（契约值）：波形上传与血糖批次共用。
MAX_BATCH_SAMPLES = 200000


def _reset_db_connections():
    """每个需要 DB 的请求先丢弃本线程的 Django 连接。

    FastAPI 的同步端点跑在线程池里，Django 连接是线程本地的。
    _reset_db_connections() 只处理「已超时/不可用」的连接，服务端把空闲连接
    断开后（PostgreSQL 重启、连接池回收）它识别不到，后续 ORM 查询就会
    500（psycopg.OperationalError: the connection is closed）。
    close_all() 直接丢弃本线程全部连接，下一次查询惰性重连，代价只有一次握手。
    """
    try:
        connections.close_all()
    except Exception:  # 关闭失败不能影响主流程：后续查询仍会自行重连
        logger.warning("关闭 Django 数据库连接失败", exc_info=True)

# ============================================================
# 应用与配置
# ============================================================
# 生产（DJANGO_DEBUG=0）关闭接口文档，避免对外暴露 schema；本地开发保留。
_DEBUG = os.environ.get("DJANGO_DEBUG", "0") == "1"
app = FastAPI(
    title="溯光守律 · 血糖预警 API",
    description="与 Django 主系统共享数据库、模型与登录会话的统一预警服务",
    version="2.0-merged",
    docs_url="/docs" if _DEBUG else None,
    redoc_url="/redoc" if _DEBUG else None,
    openapi_url="/openapi.json" if _DEBUG else None,
)


def _split_origins(raw):
    """逗号分隔的 Origin 白名单：去尾部斜杠，并拒绝通配符。

    allow_credentials=True 时浏览器不接受 Access-Control-Allow-Origin: *，
    因此通配符必须丢掉，只回显白名单里的具体 Origin。
    """
    origins = []
    for item in (raw or "").split(","):
        origin = item.strip().rstrip("/")
        if not origin:
            continue
        if origin == "*":
            logger.warning("忽略通配符 Origin：allow_credentials=True 时必须回显具体来源")
            continue
        if origin not in origins:
            origins.append(origin)
    return origins


# 本地开发默认放行 5173；生产（DJANGO_DEBUG=0）不再默认带开发端口，
# 只认 GLUCOSE_ALLOWED_ORIGINS 与 Django CSRF_TRUSTED_ORIGINS 显式配置的来源。
_DEFAULT_ORIGINS = (
    "http://127.0.0.1:5173,http://localhost:5173" if _DEBUG else ""
)
ALLOWED_ORIGINS = _split_origins(
    os.environ.get("GLUCOSE_ALLOWED_ORIGINS", _DEFAULT_ORIGINS)
)

# Django 页面（8001 直连，或 nginx 8443 同源部署）也会直接调用本服务的 /api/*：
# 把 Django 的 CSRF_TRUSTED_ORIGINS 并入白名单，否则 same_origin_write_guard
# 会把页面发起的写请求判为「来源不在允许列表内」直接 403。
try:
    from django.conf import settings as _django_settings  # noqa: E402  （health_core 已完成 setup）
    for _origin in (getattr(_django_settings, "CSRF_TRUSTED_ORIGINS", []) or []):
        for _one in _split_origins(_origin):
            if _one not in ALLOWED_ORIGINS:
                ALLOWED_ORIGINS.append(_one)
except Exception:  # 配置读取失败不能阻止服务启动，退化为仅环境变量白名单
    logger.warning("合并 Django CSRF_TRUSTED_ORIGINS 到 CORS 白名单失败", exc_info=True)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    """统一安全响应头，与 Django settings 的生产安全头保持一致。"""
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault(
        "Permissions-Policy", "geolocation=(), microphone=(), camera=()"
    )
    return response


def _origin_allowed(request: Request, origin: str) -> bool:
    """Origin 校验：白名单命中，或与本次请求同源（同源部署无需额外配置）。"""
    if origin.rstrip("/") in ALLOWED_ORIGINS:
        return True
    return origin.rstrip("/") == f"{request.url.scheme}://{request.url.netloc}"


@app.middleware("http")
async def same_origin_write_guard(request: Request, call_next):
    """写接口防护：本服务用 Django session cookie 鉴权，必须挡住跨站伪造请求。

    两道检查（配合 SESSION_COOKIE_SAMESITE=Lax 与 CORS 白名单）：
      1. 自定义头 X-Requested-With —— 普通跨站表单无法携带自定义头，
         而带自定义头的跨站请求会先被 CORS 预检拦下；
      2. Origin 若存在，必须在白名单内（防止已放行的第三方站点伪造）。
    GET/HEAD/OPTIONS 放行，不影响只读接口与预检。
    """
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        if request.headers.get("x-requested-with") != "XMLHttpRequest":
            return JSONResponse(
                status_code=403,
                content={"detail": "缺少 X-Requested-With 头，拒绝跨站写请求"},
            )
        origin = request.headers.get("origin")
        if origin and not _origin_allowed(request, origin):
            return JSONResponse(
                status_code=403,
                content={"detail": "请求来源不在允许列表内"},
            )
    return await call_next(request)


# CORS 必须后添加：Starlette 中后添加的中间件位于更外层，
# 这样上面的 403 响应与 OPTIONS 预检都会带上 CORS 头。
# allow_origins 是显式列表（绝不含 *）：带 Cookie 时必须回显请求头里的 Origin，
# 浏览器才会接受 allow-credentials=True 的响应（P2-13）。
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 0 表示关闭节流，便于本地联调连续录入
INPUT_COOLDOWN = int(os.environ.get("GLUCOSE_INPUT_COOLDOWN", 5 * 60))
ALARM_COOLDOWN = int(os.environ.get("GLUCOSE_ALARM_COOLDOWN", 30 * 60))


# ============================================================
# 统一登录会话
# ============================================================
class LoginInput(BaseModel):
    # 长度上限在请求解析阶段就拒绝：超长口令会先进入 PBKDF2 哈希，
    # 未认证请求即可消耗大量 CPU（6MB 口令的 DoS 面）。
    username: str = Field(max_length=150)
    password: str = Field(max_length=128)


def _load_session_user(sid):
    """按 session key 还原用户；会话无效返回 None。"""
    store = SessionStore(session_key=sid)
    uid = store.get(_SESSION_KEY)
    backend = store.get(_BACKEND_SESSION_KEY)
    if not uid or not backend:
        return None
    user = User.objects.get(pk=uid)
    if store.get(_HASH_SESSION_KEY) != user.get_session_auth_hash():
        return None
    return user


# 数据库不可用时对外的统一文案：前端把 401 当登录态失效，503 只表示稍后重试
DB_UNAVAILABLE_MSG = "服务暂时不可用（数据库连接异常），请稍后重试"


def get_current_user(request: Request):
    """用 Django 的 session cookie 还原用户；与 8001 的登录完全互通。

    异常必须分三类，不能一律当 401：
      - 会话无效 / 用户已删除 -> None（401，前端按未登录处理）
      - 数据库故障 -> 503 统一 JSON（伪装成 401 会让用户永远登不上）
      - 其他意外 -> None（保持原有兜底语义）
    """
    sid = request.cookies.get("sessionid")
    if not sid:
        return None
    _reset_db_connections()
    try:
        return _load_session_user(sid)
    except User.DoesNotExist:
        return None
    except DjangoDBError as exc:
        # 死连接是最常见的数据库故障：丢弃本线程连接、重连一次再试，
        # 仍然失败才判定数据库真的不可用（503）。
        logger.warning("会话还原遇到数据库异常，重连后重试一次: %s", exc)
        _reset_db_connections()
        try:
            return _load_session_user(sid)
        except User.DoesNotExist:
            return None
        except DjangoDBError as exc2:
            logger.error("数据库不可用，会话校验失败: %s", exc2)
            raise HTTPException(status_code=503, detail=DB_UNAVAILABLE_MSG)
    except Exception as exc:
        logger.warning("会话还原失败，按未登录处理: %s", exc)
        return None


def require_user(request: Request):
    user = get_current_user(request)
    if user is None:
        raise HTTPException(status_code=401, detail="未登录或会话已失效，请先登录")
    return user


def public_user(user):
    return {"id": user.id, "username": user.username,
            "is_staff": user.is_staff, "is_superuser": user.is_superuser}


def _issue_session(user, response: Response):
    """签发 Django 兼容会话，登录与注册成功后共用。

    生产环境（DEBUG=False）强制 Secure，与 Django settings 的
    SESSION_COOKIE_SECURE 保持一致，避免会话 cookie 经 HTTP 明文传输。
    """
    from django.conf import settings as dj_settings
    store = SessionStore()
    store[_SESSION_KEY] = str(user.pk)
    store[_BACKEND_SESSION_KEY] = _AUTH_BACKEND
    store[_HASH_SESSION_KEY] = user.get_session_auth_hash()
    store.create()
    response.set_cookie(
        key="sessionid", value=store.session_key,
        httponly=True, samesite="lax", path="/",
        secure=not dj_settings.DEBUG,
    )


@app.post("/auth/login")
def auth_login(data: LoginInput, request: Request, response: Response):
    """签发 Django 兼容会话：在 5173 登录后，8001 的 Django 页面同样已登录。

    失败限流写进 LoginAttempt 表，与 8001 的页面登录共用同一份状态。
    """
    _reset_db_connections()
    ip = request.client.host if request.client else ""
    identifier = hc.login_identifier(data.username, ip)
    locked, wait_seconds = hc.login_throttle_status(identifier)
    if locked:
        raise HTTPException(
            status_code=429,
            detail=f"登录失败次数过多，请 {wait_seconds} 秒后再试",
        )

    user = authenticate(username=data.username, password=data.password)
    hc.record_login_attempt(data.username, ip, user is not None)
    if user is None:
        raise HTTPException(status_code=401, detail="用户名或密码错误")
    _issue_session(user, response)
    return {"status": "success", "message": "登录成功", "user": public_user(user)}


class RegisterInput(BaseModel):
    username: str = Field(max_length=150)
    password: str = Field(max_length=128)
    password_confirm: str | None = Field(default=None, max_length=128)


@app.post("/auth/register")
def auth_register(data: RegisterInput, request: Request, response: Response):
    """自助注册：与 Django /register/ 共用校验规则，成功后自动登录。

    只创建普通用户，不接受任何权限字段；同一 IP 一小时内最多 10 个账号。
    """
    _reset_db_connections()
    ip = request.client.host if request.client else ""
    if not hc.registration_allowed(ip):
        raise HTTPException(status_code=429, detail="注册过于频繁，请稍后再试")

    errors, name = hc.validate_registration(
        data.username, data.password, data.password_confirm
    )
    if errors:
        raise HTTPException(status_code=400, detail="；".join(errors))

    user = hc.create_user(name, data.password)
    hc.record_registration(ip, name)
    _issue_session(user, response)
    return {
        "status": "success",
        "message": "注册成功，已自动登录",
        "user": public_user(user),
    }


@app.post("/auth/logout")
def auth_logout(request: Request, response: Response):
    _reset_db_connections()
    sid = request.cookies.get("sessionid")
    if sid:
        SessionStore(session_key=sid).delete()
    response.delete_cookie("sessionid", path="/")
    return {"status": "success", "message": "已退出登录"}


@app.get("/auth/me")
def auth_me(user=Depends(require_user)):
    return {"status": "success", "user": public_user(user)}


# ============================================================
# 业务接口（字段与原原型保持一致，前端无需感知合并）
# ============================================================
@app.get("/")
def home():
    # 匿名可访问：只返回存活状态，不暴露服务器绝对路径与内部目录结构
    return {
        "status": "ok",
        "message": "慢病智能预警系统运行中（已与 Django 主系统合并）",
    }


@app.get("/health")
def health():
    """匿名存活探针：只返回布尔就绪态。

    模型/权重的异常明细（model_registry.describe / MODEL_LOAD_ERRORS）包含
    内部路径与哈希，匿名接口不返回，避免信息泄露（P2-08）。
    """
    return {
        "status": "ok",
        "model_ready": hc.classifier is not None and hc.regressor is not None,
    }


class GlucoseInput(BaseModel):
    glucose: float


@app.post("/input_glucose")
def input_glucose(data: GlucoseInput, user=Depends(require_user)):
    """录入：节流从最后一次采样时间推导，写入共享主干（采样点 + 记录）。"""
    _reset_db_connections()
    value, err = hc.validate_glucose_value(data.glucose)
    if err:
        return JSONResponse(status_code=400, content={"status": "error", "message": err})

    now = time.time()
    last_input = hc.get_last_input_timestamp(user)
    if INPUT_COOLDOWN > 0 and now - last_input < INPUT_COOLDOWN:
        wait_seconds = int(INPUT_COOLDOWN - (now - last_input))
        recent = hc.get_glucose_values(user, 1)
        return JSONResponse(status_code=429, content={
            "status": "error",
            "message": f"输入过快，请 {wait_seconds} 秒后再输入",
            "current": recent[0] if recent else None,
        })

    result = hc.save_glucose_sample(user, value)
    result["user"] = user.username
    return result


@app.get("/glucose_history")
def get_history(user=Depends(require_user)):
    _reset_db_connections()
    return hc.get_glucose_history(user)


@app.post("/reset")
def reset_history(user=Depends(require_user)):
    """与 Django 的 /api/glucose/clear/ 语义一致：只清采样点，记录作为档案保留。"""
    _reset_db_connections()
    deleted = hc.clear_glucose_samples(user)
    return {
        "status": "success",
        "message": "已清空输入序列；血糖记录作为历史档案保留",
        "deleted": deleted,
        "user": user.username,
    }


@app.get("/explain")
def explain(user=Depends(require_user)):
    """本次风险判定的特征归因，与 Django /api/glucose/explain/ 同源。"""
    _reset_db_connections()
    values = hc.get_glucose_values(user, hc.WINDOW_SIZE)
    return hc.explain_glucose(values)


@app.get("/predict")
def predict(user=Depends(require_user)):
    """预测 + 告警冷却；所有状态来自数据库，GET 无副作用。"""
    _reset_db_connections()
    values = hc.get_glucose_values(user, hc.WINDOW_SIZE)
    result = hc.analyze_glucose(values)
    result["count"] = len(values)
    result["user"] = user.username

    history = hc.get_glucose_history(user)
    result["history"] = history["glucose"]
    result["time"] = history["time"]

    if result.get("status") != "success":
        result["should_alarm"] = False
        return result

    last_risk, last_alarm_ts = hc.get_alarm_state(user)
    now_ts = time.time()
    risk = result["risk"]
    first_enter_high = last_risk != "HIGH" and risk == "HIGH"
    cooldown_expired = now_ts - last_alarm_ts > ALARM_COOLDOWN
    result["should_alarm"] = bool(first_enter_high or (risk == "HIGH" and cooldown_expired))
    result["alarm_cooldown"] = ALARM_COOLDOWN
    return result


# ============================================================
# 30 分钟房颤风险 / 单导联心电接口（改造新增，文档第 6 节接口清单）
#
# 设计：
#   - 业务逻辑全部在 all/risk_core.py 与 all/ecg/，本文件只做 HTTP 薄封装；
#   - 鉴权沿用上面的 Django 会话；设备直传可用 X-Device-Token（sha256 校验）；
#   - 写接口受 same_origin_write_guard 约束，前端需带 X-Requested-With；
#   - 所有输出都是「筛查提示」，不返回诊断结论。
# ============================================================
import risk_core  # noqa: E402
import glucose_forecast_core as gfc  # noqa: E402  （血糖 3 小时预测业务层）
from ecg import signal as ecg_signal  # noqa: E402
import assistant_core  # noqa: E402  （AI 助手：系统问答 + 本地知识库兜底）


def _device_or_session_user(request: Request, scope: str = "ecg:upload"):
    """设备令牌或登录会话二选一。

    scope 必须按用途显式指定：心电上传是 ecg:upload，CGM 数据上传是
    glucose:upload；用错 scope 的令牌一律 401（P2-04）。
    """
    token = request.headers.get("x-device-token")
    if token:
        user = risk_core.resolve_device_token(token, required_scope=scope)
        if user is None:
            raise HTTPException(status_code=401,
                                detail=f"设备令牌无效、已吊销、已过期或缺少 {scope} 权限")
        return user
    return require_user(request)


def _parse_sampled_at(raw):
    """解析采集时间，并限制在 [now-7 天, now+5 分钟]。

    未来时间会污染「近 7 天疑似事件」统计，过旧时间没有筛查意义，两者都按
    非法参数 400 拒绝；不带时区的输入沿用项目时区补全（P2-04）。
    """
    if not raw:
        return None
    from django.utils import timezone as dj_timezone
    try:
        value = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="sampled_at 必须是 ISO 8601 时间")
    if dj_timezone.is_naive(value):
        value = dj_timezone.make_aware(value)
    now = dj_timezone.now()
    if value > now + timedelta(minutes=5):
        raise HTTPException(
            status_code=400, detail="sampled_at 不能晚于当前时间 5 分钟以上"
        )
    if value < now - timedelta(days=7):
        raise HTTPException(status_code=400, detail="sampled_at 不能早于 7 天前")
    return value


def _parse_sample_ts(raw):
    """解析血糖样本时间戳：epoch 秒/毫秒（数值）或带时区的 ISO 8601 字符串。

    naive ISO 一律 400：下游 risk_engine 用 .timestamp() 解释，会按进程本地时区
    换算，导致整条时间轴偏移且不报错（P1-04）。数值 > 1e11 视为毫秒。
    """
    if isinstance(raw, bool):
        raise HTTPException(status_code=400, detail="samples.t 不是合法时间")
    if isinstance(raw, (int, float)):
        value = float(raw)
        if not math.isfinite(value):
            raise HTTPException(status_code=400, detail="samples.t 不是合法时间")
        return value / 1000.0 if abs(value) > 1e11 else value
    text = str(raw).strip()
    from django.utils import timezone as dj_timezone
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        raise HTTPException(
            status_code=400, detail="samples.t 必须是 epoch 秒或 ISO 8601 时间")
    if dj_timezone.is_naive(parsed):
        raise HTTPException(
            status_code=400,
            detail="samples.t 必须带时区偏移（例如 2026-11-29T08:00:00+08:00）")
    return parsed.timestamp()


# 幅值单位白名单（契约：mV / uV / V）；同时接受大小写与 µ 变体，统一成
# ecg.signal 认识的写法；未知单位直接 400，绝不静默按 mV 处理（P2-03）。
_ECG_UNIT_ALIASES = {
    "mv": "mV", "uv": "uV", "µv": "uV", "μv": "uV", "v": "V",
}
# 血糖单位白名单：只接受 mmol/L 与 mg/dL 两类，未知单位 400（P2-03）。
_GLUCOSE_UNIT_ALIASES = {
    "mmol/l": "mmol/L", "mmol": "mmol/L",
    "mg/dl": "mg/dL", "mgdl": "mg/dL",
}


def _normalize_unit(raw, aliases, label):
    key = (raw or "").strip().lower()
    unit = aliases.get(key)
    if unit is None:
        allowed = " / ".join(sorted(set(aliases.values())))
        raise HTTPException(
            status_code=400,
            detail=f"{label} unit 不支持：{raw!r}，请使用 {allowed}",
        )
    return unit


class EcgUploadInput(BaseModel):
    """统一波形契约：采样率 / 单位 / 时长 / 导联数 / 设备号 / 采集时间。"""

    samples: list[float] | str
    sample_rate: float = Field(gt=0, le=5000)
    unit: str = Field(default="mV", max_length=8)
    device_id: str = Field(default="", max_length=64)
    sampled_at: str | None = None
    duration_s: float | None = None
    lead_count: int = Field(default=1, ge=1, le=12)
    source: str = Field(default="manual", max_length=16)
    notes: str = Field(default="", max_length=200)


@app.post("/api/ecg/upload")
def ecg_upload(data: EcgUploadInput, request: Request):
    """上传单导联心电：同步质量门控 + 节律筛查 + 基线比对 + 等级更新。

    质量不合格也返回 200：记录已落库（status='rejected'），由前端按
    status/ok 提示重测；只有请求本身不合法（单位 / 时间 / 样本数）才 4xx。
    """
    user = _device_or_session_user(request)
    _reset_db_connections()
    unit = _normalize_unit(data.unit, _ECG_UNIT_ALIASES, "心电幅值")
    if isinstance(data.samples, list) and len(data.samples) > MAX_BATCH_SAMPLES:
        raise HTTPException(
            status_code=400,
            detail=f"波形样本数超过上限 {MAX_BATCH_SAMPLES}，请重测或分段上传",
        )
    try:
        samples = ecg_signal.parse_samples(data.samples)
    except ecg_signal.SignalValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if len(samples) > MAX_BATCH_SAMPLES:
        raise HTTPException(
            status_code=400,
            detail=f"波形样本数超过上限 {MAX_BATCH_SAMPLES}，请重测或分段上传",
        )
    result = risk_core.ingest_ecg(
        user, samples, data.sample_rate, unit=unit, device_id=data.device_id,
        sampled_at=_parse_sampled_at(data.sampled_at), source=data.source,
        duration_s=data.duration_s, lead_count=data.lead_count, notes=data.notes,
    )
    result.setdefault("disclaimer", DISCLAIMER)
    # 质量不合格 = 记录已落库但 status='rejected'，属于业务结果而不是请求错误，
    # 与接口文档「200 + status」一致（不再返回 422，P2-01）。
    return JSONResponse(status_code=200, content=result)


@app.post("/api/ecg/{record_id}/analyze")
def ecg_analyze(record_id: int, request: Request):
    """对已入库波形重算（算法/阈值升级、或首次质量不合格后重试）。"""
    user = require_user(request)
    _reset_db_connections()
    from diagnosis.models import EcgRecord
    record = EcgRecord.objects.filter(pk=record_id, user=user).first()
    if record is None:
        raise HTTPException(status_code=404, detail="心电记录不存在")
    result = risk_core.reanalyze_record(user, record)
    result.setdefault("disclaimer", DISCLAIMER)
    # 重算后质量仍不合格同样只是业务结果（200）；只有波形缺失才是 400。
    return JSONResponse(status_code=200 if result.get("record") else 400, content=result)


@app.get("/api/ecg/latest")
def ecg_latest(request: Request):
    """最近一条心电记录（P1-4：首页/看板不再依赖 localStorage 猜最近记录）。

    必须声明在 /api/ecg/{record_id} 之前，否则 "latest" 会被当成 record_id 解析。
    无记录时返回 record=null（200），前端按空态渲染，不用 404 当业务信号。
    """
    user = require_user(request)
    _reset_db_connections()
    record = risk_core.last_ecg_record(user)
    return {"status": "success",
            "record": (risk_core.ecg_record_dict(record, include_metrics=False)
                       if record is not None else None),
            "disclaimer": DISCLAIMER}


@app.get("/api/ecg/{record_id}")
def ecg_detail(record_id: int, request: Request):
    user = require_user(request)
    _reset_db_connections()
    from diagnosis.models import EcgRecord
    record = EcgRecord.objects.filter(pk=record_id, user=user).first()
    if record is None:
        raise HTTPException(status_code=404, detail="心电记录不存在")
    return {"status": "success",
            "record": risk_core.ecg_record_dict(record, include_metrics=True),
            "disclaimer": DISCLAIMER}


@app.get("/api/ecg/{record_id}/waveform")
def ecg_waveform(record_id: int, request: Request):
    """权限校验后解密返回波形（250 Hz / mV），供前端画图。"""
    user = require_user(request)
    _reset_db_connections()
    from diagnosis.models import EcgRecord
    record = EcgRecord.objects.filter(pk=record_id, user=user).first()
    if record is None:
        raise HTTPException(status_code=404, detail="心电记录不存在")
    payload = risk_core.waveform_payload(record)
    if not payload.get("samples"):
        raise HTTPException(status_code=404, detail="该记录没有可用的波形数据")
    return {"status": "success", "disclaimer": DISCLAIMER, **payload}


@app.post("/api/ecg/{record_id}/baseline")
def ecg_baseline(record_id: int, request: Request):
    """把一条高质量且未见异常的心电设为个人基线（版本自增，可回滚）。"""
    user = require_user(request)
    _reset_db_connections()
    from diagnosis.models import EcgRecord
    record = EcgRecord.objects.filter(pk=record_id, user=user).first()
    if record is None:
        raise HTTPException(status_code=404, detail="心电记录不存在")
    result = risk_core.set_baseline(user, record)
    result.setdefault("disclaimer", DISCLAIMER)
    return JSONResponse(status_code=200 if result.get("ok") else 400, content=result)


class RiskSample(BaseModel):
    t: float | str | None = None
    value: float


class RiskAssessInput(BaseModel):
    samples: list[RiskSample] | None = Field(default=None, max_length=MAX_BATCH_SAMPLES)
    unit: str = Field(default="mmol/L", max_length=12)
    hr_context: dict | None = None
    # 红旗 / 弱证据来自客户端，服务端只用已知代码，并限制个数与长度
    # （P2-05 只做防御性处理，是否可信需产品决策）。
    red_flags: list[str] | None = Field(default=None, max_length=20)
    weak_evidence: list[str] | None = Field(default=None, max_length=20)
    ecg_conclusion: str | None = Field(default=None, max_length=32)
    # False = 纯计算：不写快照 / 等级 / 复核任务 / 告警（契约 B7）。
    persist: bool = True


@app.post("/api/risk/assess")
def risk_assess(data: RiskAssessInput, request: Request):
    """提交血糖批次，返回 p30 + 置信区间 + 证据等级 + Top-3 归因 + 当前等级。"""
    user = require_user(request)
    _reset_db_connections()
    unit = _normalize_unit(data.unit, _GLUCOSE_UNIT_ALIASES, "血糖")
    samples = None
    # 显式空数组表示「本次没有数据」，不能退回数据库窗口（P2-05）
    if data.samples is not None:
        now_ts = time.time()
        samples = []
        step = 300.0
        for i, item in enumerate(data.samples):
            value = float(item.value)
            if not math.isfinite(value):
                raise HTTPException(
                    status_code=400, detail="samples 含非有限数值（NaN/Infinity）"
                )
            if unit == "mg/dL":
                value = value / 18.0
            ts = (now_ts - (len(data.samples) - 1 - i) * step
                  if item.t is None else _parse_sample_ts(item.t))
            samples.append((ts, value))
    # persist 必须原样透传：persist=False 时 risk_core.grade 只做纯计算（B7）。
    result = risk_core.assess_risk(
        user, samples=samples, hr_context=data.hr_context, persist=data.persist,
        red_flags=data.red_flags, weak_evidence=data.weak_evidence,
        ecg_conclusion=data.ecg_conclusion, source="api",
    )
    payload = {"status": "success", **result}
    payload.setdefault("disclaimer", DISCLAIMER)
    return payload


@app.get("/api/risk/current")
def risk_current(request: Request):
    user = require_user(request)
    _reset_db_connections()
    return {"status": "success", "state": risk_core.current_state(user),
            "disclaimer": DISCLAIMER}


@app.get("/api/risk/history")
def risk_history(request: Request, hours: int = 24):
    user = require_user(request)
    _reset_db_connections()
    hours = max(1, min(hours, 24 * 30))
    return {"status": "success", "hours": hours,
            "points": risk_core.risk_history(user, hours=hours),
            "disclaimer": DISCLAIMER}


@app.get("/api/risk/config")
def risk_config_get(request: Request):
    require_user(request)
    _reset_db_connections()
    return {"status": "success", "config": risk_core.get_config(refresh=True),
            "disclaimer": DISCLAIMER}


def _split_error_detail(exc):
    """把 ValueError("; ".join(errors)) 拆成逐条明细；detail 必须是列表（B8）。"""
    raw = exc.args[0] if exc.args else ""
    if isinstance(raw, (list, tuple)):
        parts = [str(part).strip() for part in raw]
        return [part for part in parts if part] or ["配置校验失败"]
    raw = str(raw) or "配置校验失败"
    parts = [part.strip() for part in raw.replace("；", ";").split(";")]
    return [part for part in parts if part] or [raw]


@app.put("/api/risk/config")
def risk_config_put(payload: dict, request: Request):
    """修改风险配置：仅 staff；只接受预定义键，改动留痕（updated_by）。"""
    user = require_user(request)
    if not (user.is_staff or user.is_superuser):
        raise HTTPException(status_code=403, detail="仅管理员可修改风险配置")
    _reset_db_connections()
    try:
        result = risk_core.update_config(payload, user=user)
    except ValueError as exc:
        # 契约：值域错误返回 400 + {"detail": [...]}，前端逐条展示；
        # risk_core 抛的是 ValueError("; ".join(errors))，这里拆回列表。
        raise HTTPException(status_code=400, detail=_split_error_detail(exc))
    response = {"status": "success", **result}
    response.setdefault("disclaimer", DISCLAIMER)
    return response


@app.get("/api/risk/profile")
def risk_profile_get(request: Request):
    user = require_user(request)
    _reset_db_connections()
    return {"status": "success", "profile": risk_core.profile_dict(user),
            "disclaimer": DISCLAIMER}


class RiskProfileInput(BaseModel):
    """临床资料只接受已知字段；越界值在请求解析阶段就被拒绝（P2-06）。

    age 0–120、diabetes_years 0–80、hba1c 3–20、bmi 10–60；布尔必须是真布尔；
    未知字段直接 422（extra=forbid），不再「静默丢字段」。
    """

    model_config = ConfigDict(extra="forbid")

    age: int | None = Field(default=None, ge=0, le=120)
    diabetes_years: int | None = Field(default=None, ge=0, le=80)
    hba1c: float | None = Field(default=None, ge=3, le=20)
    bmi: float | None = Field(default=None, ge=10, le=60)
    hypertension: StrictBool | None = None
    heart_failure: StrictBool | None = None
    stroke: StrictBool | None = None
    vascular_disease: StrictBool | None = None
    osa: StrictBool | None = None


@app.put("/api/risk/profile")
def risk_profile_put(data: RiskProfileInput, request: Request):
    user = require_user(request)
    _reset_db_connections()
    values = data.model_dump(exclude_none=True, exclude_unset=True)
    risk_core.update_profile(user, **values)
    return {"status": "success", "profile": risk_core.profile_dict(user),
            "disclaimer": DISCLAIMER}


@app.get("/api/recheck/tasks")
def recheck_tasks(request: Request):
    user = require_user(request)
    _reset_db_connections()
    from django.utils import timezone as dj_timezone
    now = dj_timezone.now()
    rows = []
    for task in risk_core.pending_tasks(user):
        rows.append({
            "id": task.id, "level": task.level_at_creation,
            "due_at": task.due_at.isoformat(), "attempts": task.attempts,
            "channels": task.channels, "note": task.note,
            "overdue": task.due_at <= now,
        })
    return {"status": "success", "tasks": rows, "disclaimer": DISCLAIMER}


class RecheckDoneInput(BaseModel):
    # 与 RecheckTask / RecheckEvent 的 max_length=200 对齐：超长备注入口即 422，
    # 而不是在 risk_core 里悄悄截断（P2-14）。
    note: str = Field(default="", max_length=200)


@app.post("/api/recheck/{task_id}/done")
def recheck_done(task_id: int, request: Request, data: RecheckDoneInput | None = None):
    user = require_user(request)
    _reset_db_connections()
    from diagnosis.models import RecheckTask
    task = RecheckTask.objects.filter(pk=task_id, user=user).first()
    if task is None:
        raise HTTPException(status_code=404, detail="复核任务不存在")
    note = data.note if data is not None else ""
    result = risk_core.complete_recheck(task, user=user, note=note)
    result.setdefault("disclaimer", DISCLAIMER)
    return JSONResponse(status_code=200 if result.get("ok") else 400, content=result)


@app.get("/api/org/risk-board")
def org_risk_board(request: Request):
    """机构端风险看板：只返回 ResidentAuthorization 授权范围内的居民。"""
    user = require_user(request)
    _reset_db_connections()
    try:
        board = risk_core.org_risk_board(user)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    board.setdefault("disclaimer", DISCLAIMER)
    return {"status": "success", **board}



# ============================================================
# 血糖 3 小时预测接口（改造新增，独立于旧 17 维 /predict）
#
# 设计：
#   - 业务逻辑全部在 all/glucose_forecast_core.py 与 all/glucose_forecast/，本文件只做 HTTP 薄封装；
#   - 路径不带 /api 前缀：生产 nginx 的 /api/ location 用 proxy_pass http://glucose_api/
#     会剥离前缀，因此外部实际路径是 /api/glucose/forecast；
#   - GET /glucose/forecast 无副作用（现算不落库），POST /glucose/forecast/run 才落库并生成预警；
#   - 输出永远是「模型估计值 + 趋势提示」，不含诊断结论。
# ============================================================
class GlucoseSeriesInput(BaseModel):
    """CGM 批量上传：时间用 ISO 8601；value 单位由 unit 指定（默认 mg/dL）。"""

    samples: list[dict] = Field(default_factory=list, max_length=MAX_BATCH_SAMPLES)
    unit: str = Field(default="mg/dL", max_length=12)
    source: str = Field(default="cgm", max_length=16)
    device_id: str = Field(default="", max_length=64)


@app.get("/glucose/forecast")
def glucose_forecast(request: Request):
    """现算未来 3 小时曲线（不落库、不产生预警），供页面轮询与冷启动展示。"""
    user = require_user(request)
    _reset_db_connections()
    result = gfc.forecast(user, persist=False)
    result.setdefault("disclaimer", DISCLAIMER)
    return result


@app.post("/glucose/forecast/run")
def glucose_forecast_run(request: Request):
    """现算并落库快照；HIGH 风险同时生成 Alert（冷却内不重复）。"""
    user = require_user(request)
    _reset_db_connections()
    result = gfc.forecast(user, persist=True)
    result.setdefault("disclaimer", DISCLAIMER)
    # 预测不可用（数据不足等）是业务结果，HTTP 仍 200，由前端按 status 展示
    return JSONResponse(status_code=200, content=result)


@app.get("/glucose/forecast/history")
def glucose_forecast_history(request: Request, hours: int = 24):
    user = require_user(request)
    _reset_db_connections()
    hours = max(1, min(hours, 24 * 30))
    return {"status": "success", "hours": hours,
            "points": gfc.history(user, hours=hours), "disclaimer": DISCLAIMER}


@app.get("/glucose/forecast/config")
def glucose_forecast_config(request: Request):
    """模型/资产状态与全部可配参数（管理员排障用，普通用户也能读）。"""
    user = require_user(request)
    _reset_db_connections()
    cfg = dict(gfc.get_config())
    cfg.pop("alert_cooldown_sec", None)
    return {"status": "success", "config": cfg,
            "model": gfc.model_status(), "habit": gfc.habit_summary(user),
            "disclaimer": DISCLAIMER}


@app.get("/glucose/habit")
def glucose_habit(request: Request):
    user = require_user(request)
    _reset_db_connections()
    result = gfc.habit_summary(user)
    result.setdefault("disclaimer", DISCLAIMER)
    return result


@app.post("/glucose/series")
def glucose_series(data: GlucoseSeriesInput, request: Request):
    """CGM 批量上传（5 分钟一条也算批量）；支持 X-Device-Token 免交互直传。"""
    user = _device_or_session_user(request, scope="glucose:upload")
    _reset_db_connections()
    unit = _normalize_unit(data.unit, _GLUCOSE_UNIT_ALIASES, "血糖")
    rows = []
    for index, item in enumerate(data.samples or []):
        if not isinstance(item, dict) or "value" not in item:
            raise HTTPException(status_code=400, detail=f"第 {index} 行缺少 value")
        try:
            value = float(item["value"])
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail=f"第 {index} 行 value 不是数字")
        if not math.isfinite(value):
            raise HTTPException(
                status_code=400, detail=f"第 {index} 行 value 不是有限数值")
        if unit == "mmol/L":
            value = value * 18.0        # 统一成 mg/dL 交给预测层
        rows.append((item.get("t") or item.get("time"), value))
    result = gfc.ingest_series(user, rows, source=data.source, device_id=data.device_id)
    result.setdefault("disclaimer", DISCLAIMER)
    status_code = 200 if result.get("status") == "success" else 400
    return JSONResponse(status_code=status_code, content=result)

# ============================================================
# AI 助手（系统问答）
#
# 设计：
#   - 业务逻辑在 assistant_core.py：系统知识 + 服务端用户上下文 + 流式大模型；
#   - 默认返回 SSE：data:{"type":"start"} / {"type":"delta","text":...} / {"type":"done"}，
#     大模型未配置时自动走本地知识库，仍用同一协议，前端只需一套解析；
#   - stream=false 时返回一次性 JSON，便于脚本联调与降级；
#   - 只读上下文（风险/血糖/心电摘要），不写任何健康数据。
# ============================================================
class AssistantMessage(BaseModel):
    role: str = Field(max_length=16)
    content: str = Field(max_length=2000)


class AssistantChatInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    messages: list[AssistantMessage] = Field(min_length=1, max_length=10)
    page: str = Field(default="", max_length=64)
    # false = 一次性 JSON（便于联调/降级），默认流式
    stream: bool = True


def _assistant_last_question(history):
    for item in reversed(history):
        if item.get("role") == "user" and (item.get("content") or "").strip():
            return item["content"]
    return ""


@app.get("/api/assistant/status")
def assistant_status(request: Request):
    """助手能力状态：是否已配置大模型、模型名、可提问的建议、限流阈值。"""
    require_user(request)
    _reset_db_connections()
    payload = dict(assistant_core.status())
    payload["disclaimer"] = DISCLAIMER
    return payload


@app.post("/api/assistant/chat")
def assistant_chat(data: AssistantChatInput, request: Request):
    user = require_user(request)
    _reset_db_connections()

    history = [{"role": m.role, "content": m.content} for m in data.messages]
    question = _assistant_last_question(history)
    if not question:
        raise HTTPException(status_code=400, detail="请先输入你的问题")
    if not assistant_core.consume_quota(user.id):
        raise HTTPException(status_code=429, detail="提问过于频繁，请稍后再试")

    ctx = assistant_core.user_context(user, page=data.page)
    try:
        messages = assistant_core.build_messages(ctx, history, page=data.page)
    except assistant_core.AssistantError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    configured = assistant_core.llm_configured()
    mode = "llm" if configured else "kb"

    # ── 非流式：一次性返回 ─────────────────────────────────────────
    if not data.stream:
        if not configured:
            answer = assistant_core.kb_reply(question) or assistant_core.kb_fallback()
            return {"status": "success", "mode": "kb", "answer": answer,
                    "model": "", "disclaimer": DISCLAIMER}
        try:
            answer = "".join(assistant_core.stream_reply(messages))
            return {"status": "success", "mode": "llm", "answer": answer,
                    "model": assistant_core.model_name(), "disclaimer": DISCLAIMER}
        except assistant_core.AssistantError as exc:
            # 上游失败降级到知识库，但把原因作为 notice 返回，界面需提示
            answer = assistant_core.kb_reply(question) or assistant_core.kb_fallback()
            return {"status": "success", "mode": "kb", "answer": answer, "model": "",
                    "notice": str(exc), "disclaimer": DISCLAIMER}

    # ── 流式 SSE（默认）──────────────────────────────────────────
    def _events():
        yield assistant_core.sse({"type": "start", "mode": mode,
                                  "model": assistant_core.model_name() if configured else ""})
        if not configured:
            answer = assistant_core.kb_reply(question) or assistant_core.kb_fallback()
            yield assistant_core.sse({"type": "delta", "text": answer})
            yield assistant_core.sse({"type": "done"})
            return
        emitted = False
        try:
            for chunk in assistant_core.stream_reply(messages):
                emitted = True
                yield assistant_core.sse({"type": "delta", "text": chunk})
        except assistant_core.AssistantError as exc:
            if not emitted:
                fallback = assistant_core.kb_reply(question) or assistant_core.kb_fallback()
                yield assistant_core.sse({"type": "delta", "text": fallback})
            yield assistant_core.sse({"type": "error", "message": str(exc)})
        except Exception:  # 生成器内异常必须自己收口，否则前端只会看到连接断开
            logger.exception("助手流式回答异常")
            yield assistant_core.sse({"type": "error", "message": "回答生成失败，请稍后重试"})
        yield assistant_core.sse({"type": "done"})

    return StreamingResponse(
        _events(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",   # nginx 不要缓冲，否则首字延迟到整段结束
            "Connection": "keep-alive",
        },
    )

# ============================================================
# 启动
# ============================================================
if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("PORT", 8000)))
