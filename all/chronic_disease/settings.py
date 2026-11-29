"""
Django settings for chronic_disease project.
"""
import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

from .db_config import build_databases

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv():
    """读取仓库根目录的 .env（KEY=VALUE），不覆盖已有的进程环境变量。

    刻意不引入 python-dotenv 依赖；.env 只放本地开发/部署密钥，不入库。
    """
    for candidate in (BASE_DIR.parent / '.env', BASE_DIR / '.env'):
        if not candidate.exists():
            continue
        for raw in candidate.read_text(encoding='utf-8').splitlines():
            line = raw.strip()
            if not line or line.startswith('#') or '=' not in line:
                continue
            key, value = line.split('=', 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
        break


_load_dotenv()

# ------------------------------------------------------------
# 安全配置：开发环境保留默认值以便本地直接启动；
# 生产环境必须通过环境变量覆盖（DEBUG=0 时强制要求密钥）。
# 可选：项目根目录放 .env 文件（DJANGO_SECRET_KEY / DJANGO_DEBUG / ...），
# 由 manage.py / health_core 自动读取，避免把密钥写进版本库。
# ------------------------------------------------------------
_DEV_SECRET_KEY = 'django-insecure-manbing-chronic-disease-system-2024'

SECRET_KEY = os.environ.get('DJANGO_SECRET_KEY') or _DEV_SECRET_KEY

# 默认关闭 DEBUG：开发环境需在 .env 中显式设置 DJANGO_DEBUG=1，
# 避免生产部署因遗漏环境变量而误开调试页、泄露堆栈与配置。
DEBUG = os.environ.get('DJANGO_DEBUG', '0') == '1'

if not DEBUG:
    if not os.environ.get('DJANGO_SECRET_KEY'):
        raise ImproperlyConfigured(
            '生产模式必须通过环境变量 DJANGO_SECRET_KEY 配置密钥，禁止使用开发默认值'
        )
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    # 生产环境安全响应头
    SECURE_BROWSER_XSS_FILTER = True
    SECURE_CONTENT_TYPE_NOSNIFF = True
    X_FRAME_OPTIONS = 'DENY'
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')

ALLOWED_HOSTS = [
    h.strip() for h in os.environ.get(
        'DJANGO_ALLOWED_HOSTS', '127.0.0.1,localhost,testserver'
    ).split(',') if h.strip()
]

SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = 'Lax'
CSRF_COOKIE_HTTPONLY = False   # 前端 JS 需要读取 csrftoken 并放进 X-CSRFToken 头

# 文件上传大小限制：防止超大文件耗尽内存（房颤信号文件一般 < 1MB）
DATA_UPLOAD_MAX_MEMORY_SIZE = 12 * 1024 * 1024  # 12MB，与 nginx client_max_body_size 对齐
FILE_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024   # 5MB 以上写入临时文件而非内存
DATA_UPLOAD_MAX_NUMBER_FIELDS = 1000

# 日志：生产环境记录异常堆栈但不回传前端
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'verbose': {
            'format': '[{asctime}] {levelname} {name}: {message}',
            'style': '{',
        },
    },
    'handlers': {
        'console': {
            'class': 'logging.StreamHandler',
            'formatter': 'verbose',
        },
    },
    'loggers': {
        'django': {
            'handlers': ['console'],
            'level': 'INFO',
        },
        'core': {
            'handlers': ['console'],
            'level': 'INFO',
        },
    },
}

# 登录失败限流（状态存在数据库，Django 与 FastAPI 两个进程共享、重启不丢）
LOGIN_MAX_FAILURES = int(os.environ.get('LOGIN_MAX_FAILURES', 5))
LOGIN_FAILURE_WINDOW = int(os.environ.get('LOGIN_FAILURE_WINDOW', 5 * 60))
LOGIN_LOCK_SECONDS = int(os.environ.get('LOGIN_LOCK_SECONDS', 5 * 60))

# 未登录时 @login_required 应跳转到项目自带的登录页，而不是 Django 默认的 /accounts/login/
LOGIN_URL = '/login/'

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'core',
    'diagnosis',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'chronic_disease.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'core.context_processors.unread_alerts',
                'core.context_processors.org_context',
            ],
        },
    },
]

WSGI_APPLICATION = 'chronic_disease.wsgi.application'

DATABASES = build_databases(BASE_DIR)

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'password_validators.ChineseMinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

LANGUAGE_CODE = 'zh-hans'
TIME_ZONE = 'Asia/Shanghai'
USE_I18N = True
USE_TZ = True

STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'
# 本地 vendor 资源（Bootstrap / Icons / Chart.js），断外网环境可用
STATICFILES_DIRS = [
    BASE_DIR / 'static',
]

MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'

# 预警邮件：默认 console backend（开发环境打印到服务日志）；
# 生产通过环境变量切换 SMTP（DJANGO_EMAIL_BACKEND=smtp + EMAIL_HOST/PORT/USER/PASSWORD）
EMAIL_BACKEND = os.environ.get(
    'DJANGO_EMAIL_BACKEND', 'django.core.mail.backends.console.EmailBackend')
EMAIL_HOST = os.environ.get('EMAIL_HOST', 'localhost')
EMAIL_PORT = int(os.environ.get('EMAIL_PORT', '25'))
EMAIL_HOST_USER = os.environ.get('EMAIL_USER', '')
EMAIL_HOST_PASSWORD = os.environ.get('EMAIL_PASSWORD', '')
EMAIL_USE_TLS = os.environ.get('EMAIL_USE_TLS', '0') == '1'
DEFAULT_FROM_EMAIL = os.environ.get('DEFAULT_FROM_EMAIL', 'alerts@xingzhibei.local')

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# 推理设备由 core.views / health_core 按 torch.cuda.is_available() 自行判断，
# 这里不再写死 DEVICE（settings 中的同名变量不会被任何模块读取）。

# 换域名/端口时必须同步改这里，否则所有写请求 (POST/PUT/DELETE) 被 CSRF 403。
# 可用 DJANGO_CSRF_TRUSTED_ORIGINS 覆盖（逗号分隔，需带 scheme，例如 https://example.com:8443）。
CSRF_TRUSTED_ORIGINS = [
    origin.strip()
    for origin in os.environ.get(
        'DJANGO_CSRF_TRUSTED_ORIGINS', 'https://8.137.207.209:8443'
    ).split(',')
    if origin.strip()
]

# 风险中心页面调用 FastAPI 的 /api 接口：
# 生产环境留空走同源（nginx 把 /api/ 转发到 8000）；本地 Django 单独启动时
# 可设 RISK_API_BASE=http://127.0.0.1:8000 直连推理服务。
RISK_API_BASE = os.environ.get('RISK_API_BASE', '')

# --- 血糖 3 小时预测（all/glucose_forecast_core.py）-------------------------
# 全部参数都可运行期覆盖；默认值与训练工程 gfc/pipeline.DEFAULT_CONFIG 一致。
GLUCOSE_FORECAST_ENABLED = os.environ.get('GLUCOSE_FORECAST_ENABLED', '1') != '0'
GLUCOSE_FORECAST_WARN_THR = float(os.environ.get('GLUCOSE_FORECAST_WARN_THR', '70'))
GLUCOSE_FORECAST_REMIND_THR = float(os.environ.get('GLUCOSE_FORECAST_REMIND_THR', '80'))
GLUCOSE_FORECAST_CURVE_STEP_MIN = int(os.environ.get('GLUCOSE_FORECAST_CURVE_STEP_MIN', '5'))
# 参与预测的历史窗口；CGM 场景默认 12 小时（手输场景可调小到 120 分钟）
GLUCOSE_FORECAST_FEATURE_WINDOW_MIN = int(
    os.environ.get('GLUCOSE_FORECAST_FEATURE_WINDOW_MIN', '720'))
# 个人习惯画像：最少天数 / 拟合窗口天数
GLUCOSE_FORECAST_HABIT_MIN_DAYS = int(os.environ.get('GLUCOSE_FORECAST_HABIT_MIN_DAYS', '3'))
GLUCOSE_FORECAST_HABIT_WINDOW_DAYS = int(
    os.environ.get('GLUCOSE_FORECAST_HABIT_WINDOW_DAYS', '14'))
# 最新采样点超过该分钟数则判定数据过期、不预测
GLUCOSE_FORECAST_STALE_MIN = int(os.environ.get('GLUCOSE_FORECAST_STALE_MIN', '60'))
# 快照写入节流（同一用户两次落库的最小间隔，分钟）与预警冷却（秒）
GLUCOSE_FORECAST_SNAPSHOT_GAP_MIN = int(
    os.environ.get('GLUCOSE_FORECAST_SNAPSHOT_GAP_MIN', '15'))
GLUCOSE_FORECAST_ALERT_COOLDOWN_SEC = int(
    os.environ.get('GLUCOSE_FORECAST_ALERT_COOLDOWN_SEC', '1800'))
