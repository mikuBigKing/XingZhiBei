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
import os
import sys
import time
from pathlib import Path

from fastapi import FastAPI, Depends, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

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


ALLOWED_ORIGINS = [
    o.strip() for o in os.environ.get(
        "GLUCOSE_ALLOWED_ORIGINS",
        "http://127.0.0.1:5173,http://localhost:5173",
    ).split(",") if o.strip()
]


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
        if origin and origin not in ALLOWED_ORIGINS:
            return JSONResponse(
                status_code=403,
                content={"detail": "请求来源不在允许列表内"},
            )
    return await call_next(request)


# CORS 必须后添加：Starlette 中后添加的中间件位于更外层，
# 这样上面的 403 响应与 OPTIONS 预检都会带上 CORS 头。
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
    import model_registry
    return {
        "status": "ok",
        "models_loaded": hc.classifier is not None and hc.regressor is not None,
        "model_integrity": model_registry.describe(),
        "model_load_errors": hc.MODEL_LOAD_ERRORS,
        "input_cooldown": INPUT_COOLDOWN,
        "alarm_cooldown": ALARM_COOLDOWN,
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
# 启动
# ============================================================
if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("PORT", 8000)))
