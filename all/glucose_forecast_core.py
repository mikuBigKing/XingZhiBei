# -*- coding: utf-8 -*-
"""血糖 3 小时预测业务层（对标 risk_core.py）。

职责：把数据库里的 GlucoseSample 喂给 all/glucose_forecast/ 推理管线，输出未来
3 小时预测曲线、风险等级与建议；需要落库时写 GlucoseForecast 快照并生成预警。

设计约束（与项目既有约定一致）：
- 所有状态都从数据库读取，服务本身无进程内可变状态（可多 worker、重启不丢）；
- 模型权重只在进程内首次调用时经 model_registry 校验后加载一次（权重不可变）；
- 本模块不 import core.views，避免连带加载房颤 DNN 权重；
- 时间统一走 Django timezone：库里 UTC、计算用本地 naive、接口输出本地 aware ISO。
"""
import logging
import os
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent          # all/
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))


def _load_dotenv():
    """让单独启动的进程也能读到仓库根 .env（与 health_core 同一实现口径）。"""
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
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'chronic_disease.settings')

import django
from django.apps import apps

if not apps.ready:
    django.setup()

import numpy as np
from django.conf import settings as dj_settings
from django.utils import timezone as dj_timezone

logger = logging.getLogger('glucose_forecast')

DISCLAIMER = ('本曲线为模型估计值，仅作趋势提示，不构成诊断或治疗建议；'
              '低血糖处置请遵循医生方案，出现意识模糊立即就医。')

ERROR_MESSAGES = {
    'no_data': '暂无连续血糖数据，请先上传 CGM 数据',
    'insufficient_history': '连续血糖数据不足 2 小时，无法预测',
    'stale_data': '最近一次连续血糖数据已过期，请先同步 CGM 数据',
    'model_unavailable': '预测模型未就绪，请检查 all/models/glucose_forecast/ 资产',
    'disabled': '血糖 3 小时预测未启用（GLUCOSE_FORECAST_ENABLED=0）',
}

# 进程级模型缓存（权重不可变；换权重需重启服务，符合发布流程）
_MODEL = None
_MODEL_PRIOR = None
_MODEL_ERROR = None
_MODEL_LOADED_AT = 0.0
_MODEL_LOCK = threading.Lock()


# ============================================================
# 配置 / 模型状态
# ============================================================
def _pipeline():
    from glucose_forecast import pipeline
    return pipeline


def get_config() -> dict:
    """默认参数（与训练端一致）叠加 Django settings / 环境变量覆盖。"""
    pipeline = _pipeline()
    cfg = dict(pipeline.DEFAULT_CONFIG)
    mapping = {
        'warn_thr': 'GLUCOSE_FORECAST_WARN_THR',
        'remind_thr': 'GLUCOSE_FORECAST_REMIND_THR',
        'curve_step_min': 'GLUCOSE_FORECAST_CURVE_STEP_MIN',
        'feature_window_min': 'GLUCOSE_FORECAST_FEATURE_WINDOW_MIN',
        'habit_window_days': 'GLUCOSE_FORECAST_HABIT_WINDOW_DAYS',
        'habit_min_days': 'GLUCOSE_FORECAST_HABIT_MIN_DAYS',
        'stale_min': 'GLUCOSE_FORECAST_STALE_MIN',
    }
    for key, setting_name in mapping.items():
        value = getattr(dj_settings, setting_name, None)
        if value is not None:
            cfg[key] = value
    cfg['enabled'] = bool(getattr(dj_settings, 'GLUCOSE_FORECAST_ENABLED', True))
    cfg['snapshot_gap_min'] = int(getattr(dj_settings, 'GLUCOSE_FORECAST_SNAPSHOT_GAP_MIN', 15))
    cfg['alert_cooldown_sec'] = int(getattr(dj_settings, 'GLUCOSE_FORECAST_ALERT_COOLDOWN_SEC', 1800))
    return cfg


def load_model(force: bool = False):
    """进程级加载线上权重；失败时抛错，由调用方转成 503/不可用。"""
    global _MODEL, _MODEL_PRIOR, _MODEL_ERROR, _MODEL_LOADED_AT
    if _MODEL is not None and not force:
        return _MODEL
    with _MODEL_LOCK:
        if _MODEL is not None and not force:
            return _MODEL
        try:
            from glucose_forecast.model import GlobalModel
            model = GlobalModel.load_from_registry()
            _MODEL_PRIOR = _pipeline().population_prior(model)
            _MODEL = model
            _MODEL_ERROR = None
            _MODEL_LOADED_AT = time.time()
            logger.info('血糖 3h 预测模型加载完成：horizons=%s', list(model.horizons))
        except Exception as exc:
            _MODEL_ERROR = f'{type(exc).__name__}: {exc}'
            logger.warning('血糖 3h 预测模型加载失败：%s', _MODEL_ERROR)
            raise
    return _MODEL


def model_status() -> dict:
    """模型与资产状态（供 /api/glucose/forecast/config 与 /health 使用）。"""
    status = {'enabled': bool(getattr(dj_settings, 'GLUCOSE_FORECAST_ENABLED', True))}
    try:
        import model_registry
        entries = [m for m in model_registry.load_manifest()['models']
                   if str(m.get('role', '')).startswith('glucose_forecast')]
        checks = []
        for item in entries:
            ok, err = model_registry.check_file(item['file'])
            checks.append({'file': item['file'], 'ok': ok, 'error': err, 'role': item['role']})
        status['assets_ok'] = bool(checks) and all(c['ok'] for c in checks)
        status['assets'] = checks
    except Exception as exc:
        status['assets_ok'] = False
        status['assets_error'] = f'{type(exc).__name__}: {exc}'
    try:
        model = load_model()
        status.update({
            'available': True,
            'version': str(model.meta.get('version', '1.0')),
            'horizons': [int(h) for h in model.horizons],
            'prior_habits': len(model.habits),
            'per_horizon': model.meta.get('per_horizon', {}),
        })
    except Exception as exc:
        status.update({'available': False, 'error': _MODEL_ERROR or str(exc)})
    return status


# ============================================================
# 时间与采样点
# ============================================================
def _local_naive(value: datetime) -> datetime:
    if dj_timezone.is_aware(value):
        return dj_timezone.localtime(value).replace(tzinfo=None)
    return value


def _aware(value: datetime) -> datetime:
    if dj_timezone.is_aware(value):
        return value
    return dj_timezone.make_aware(value, dj_timezone.get_current_timezone())


def parse_timestamp(raw):
    """接受 datetime 或 ISO 8601 字符串；无法解析返回 None。"""
    if raw is None:
        return None
    if isinstance(raw, datetime):
        value = raw
    else:
        try:
            value = datetime.fromisoformat(str(raw).replace('Z', '+00:00'))
        except (TypeError, ValueError):
            return None
    return _aware(value) if dj_timezone.is_naive(value) else value


def load_samples(user, *, now=None, days=None):
    """读取用户最近 days 天的采样点，按本地分钟去重（同一分钟保留最后一条）。

    返回按时间升序的 [(本地 naive datetime, mg/dL), ...]。
    """
    from diagnosis.models import GlucoseSample

    cfg = get_config()
    now = now or dj_timezone.now()
    days = int(days or cfg['habit_window_days'])
    since = now - timedelta(days=days)
    rows = list(
        GlucoseSample.objects.filter(user=user, created_at__gte=since, created_at__lte=now)
        .order_by('created_at', 'id')
        .values_list('created_at', 'value')
    )
    by_minute = {}
    for ts, value in rows:
        local = _local_naive(ts).replace(second=0, microsecond=0)
        by_minute[local] = float(value)
    return sorted(by_minute.items())


# ============================================================
# 习惯画像（个人历史 vs 训练期群体先验）
# ============================================================
def _habit_record(user):
    from diagnosis.glucose_forecast_models import GlucoseHabit
    return GlucoseHabit.objects.filter(user=user).first()


def _habit_defaults(habit, source: str) -> dict:
    return {
        'baseline_bins': [float(x) for x in habit.baseline_bins],
        'meal_prob_bins': [float(x) for x in habit.meal_prob_bins],
        'meal_centers_min': [int(x) for x in habit.meal_centers_min],
        'response_scale': float(habit.response_scale),
        'n_days': int(habit.n_days),
        'n_events': int(habit.n_events),
        'source': source,
    }


def resolve_habit(user, segments, cfg: dict, *, persist: bool = False):
    """返回 (HabitProfile, source)。个人历史足够则用个人画像（可落库），否则群体先验。"""
    from diagnosis.glucose_forecast_models import GlucoseHabit

    pipeline = _pipeline()
    min_days = int(cfg['habit_min_days'])
    fitted = pipeline.fit_habit(segments) if segments else None
    # 只数「有数据的日期」会被 4 天×2 小时这类稀疏数据骗过，再要求覆盖一半以上的
    # 15 分钟时段（96 桶里至少 48 个桶有样本），否则 120.0 常量插值会冒充个人画像。
    covered_bins = len({int((t.hour * 60 + t.minute) // 15)
                        for seg in (segments or []) for t in seg.ts})
    if (fitted is not None and int(fitted.n_days) >= min_days
            and covered_bins >= 48):
        if persist:
            GlucoseHabit.objects.update_or_create(user=user, defaults=_habit_defaults(fitted, 'user'))
        return fitted, 'user'
    record = _habit_record(user)
    if record is not None and int(record.n_days) >= min_days:
        return pipeline.habit_from_dict({
            'baseline_bins': record.baseline_bins,
            'meal_prob_bins': record.meal_prob_bins,
            'meal_centers_min': record.meal_centers_min,
            'response_scale': record.response_scale,
            'n_days': record.n_days,
            'n_events': record.n_events,
        }), 'user'
    prior = _MODEL_PRIOR or pipeline.population_prior(load_model())
    return prior, 'population'


# ============================================================
# 在线偏差校正（近 24 小时快照残差）
# ============================================================
def estimate_bias(user, now=None) -> float:
    """用近 24 小时 GlucoseForecast 快照与真实采样的残差中位数估计系统偏差。

    与训练工程 service.py 的在线校准口径一致：残差中位数 × 0.2，原始值限制 ±20，
    应用时再限制 ±15（见 pipeline.predict）。没有历史快照时返回 0。
    """
    from diagnosis.glucose_forecast_models import GlucoseForecast
    from diagnosis.models import GlucoseSample

    cfg = get_config()
    now = now or dj_timezone.now()
    snaps = list(
        GlucoseForecast.objects.filter(user=user, anchor_at__gte=now - timedelta(hours=24))
        .order_by('-anchor_at')[:12]
    )
    if not snaps:
        return 0.0
    since = min(s.anchor_at for s in snaps) - timedelta(minutes=5)
    sample_map = {}
    for ts, value in GlucoseSample.objects.filter(
            user=user, created_at__gte=since, created_at__lte=now).values_list('created_at', 'value'):
        sample_map[_local_naive(ts).replace(second=0, microsecond=0)] = float(value)
    now_local = _local_naive(now)
    residuals = []
    for snap in snaps:
        anchor_local = _local_naive(snap.anchor_at).replace(second=0, microsecond=0)
        for point in (snap.curve or []):
            try:
                minutes, value = int(point[0]), float(point[1])
            except (TypeError, ValueError, IndexError):
                continue
            target = anchor_local + timedelta(minutes=minutes)
            if target > now_local:
                break
            actual = sample_map.get(target)
            if actual is not None:
                residuals.append(actual - value)
    if not residuals:
        return 0.0
    raw = float(np.median(residuals)) * float(cfg['bias_gain'])
    return float(np.clip(raw, -20.0, 20.0))


# ============================================================
# 预测主入口
# ============================================================
def forecast(user, *, now=None, persist: bool = False, config=None, model=None) -> dict:
    """计算用户未来 3 小时血糖曲线。

    返回 status=success 的完整结果；不可预测时返回 status=unavailable + reason，
    HTTP 层统一 200 返回（前端按 status 渲染提示，而非报错）。
    """
    pipeline = _pipeline()
    cfg = dict(get_config())
    if config:
        cfg.update({k: v for k, v in config.items() if v is not None})
    if not cfg.get('enabled', True):
        return {'status': 'unavailable', 'reason': 'disabled',
                'message': ERROR_MESSAGES['disabled']}
    try:
        model = model or load_model()
    except Exception as exc:
        return {'status': 'unavailable', 'reason': 'model_unavailable',
                'message': ERROR_MESSAGES['model_unavailable'], 'error': str(exc)}

    now = now or dj_timezone.now()
    samples = load_samples(user, now=now, days=int(cfg['habit_window_days']))
    if not samples:
        return {'status': 'unavailable', 'reason': 'no_data',
                'message': ERROR_MESSAGES['no_data']}

    segments, _df = pipeline.segments_from_samples(samples)
    if not segments:
        return {'status': 'unavailable', 'reason': 'insufficient_history',
                'message': ERROR_MESSAGES['insufficient_history']}

    # 新鲜度必须按「真正参与预测的锚点」算：最新单点凑不成连续段时会被
    # build_grid 丢弃，旧段仍是输入；用 samples[-1] 会误报 data_age_min=0，
    # 并据旧曲线发出低血糖 Alert（P1-02）。
    series = segments[-1]
    anchor_local = series.ts[-1].to_pydatetime()
    now_local = _local_naive(now)
    age_min = max(0.0, (now_local - _local_naive(anchor_local)).total_seconds() / 60.0)
    if age_min > float(cfg['stale_min']):
        return {'status': 'unavailable', 'reason': 'stale_data',
                'message': f"最近一次连续血糖数据距今 {int(age_min)} 分钟，"
                           f"已超过 {int(cfg['stale_min'])} 分钟",
                'data_age_min': int(age_min)}
    max_steps = max(int(cfg['feature_window_min']) // 5, 60)
    if len(series) > max_steps:
        series = pipeline.CgmSeries(ts=series.ts[-max_steps:],
                                    glucose=series.glucose[-max_steps:],
                                    segment_id=series.segment_id)

    habit, habit_source = resolve_habit(user, segments, cfg, persist=persist)
    bias = estimate_bias(user, now=now)
    try:
        result = pipeline.predict(model, f'u{user.pk}', habit, series,
                                  bias=bias, config=cfg)
    except pipeline.ForecastUnavailable as exc:
        return exc.as_dict()

    result['anchor_at'] = _aware(result['anchor_at']).isoformat()
    result['habit_source'] = habit_source
    result['data_age_min'] = int(age_min)
    result['model_version'] = str(model.meta.get('version', '1.0'))
    result['config'] = {k: cfg[k] for k in (
        'warn_thr', 'remind_thr', 'curve_step_min', 'habit_min_days',
        'habit_window_days', 'snapshot_gap_min')}
    result['disclaimer'] = DISCLAIMER
    result['user'] = user.username
    if persist:
        result['snapshot'] = _persist_forecast(user, result, cfg)
    return result


def _persist_forecast(user, result: dict, cfg: dict) -> dict:
    """写快照（同一锚点去重、按 snapshot_gap_min 节流），HIGH 风险生成预警。"""
    from diagnosis.glucose_forecast_models import GlucoseForecast

    anchor = _aware(datetime.fromisoformat(result['anchor_at']))
    gap = timedelta(minutes=float(cfg['snapshot_gap_min']))
    last = GlucoseForecast.objects.filter(user=user).order_by('-anchor_at').first()
    if last is not None and abs(anchor - last.anchor_at) < gap:
        return {'id': last.id, 'created': False, 'anchor_at': last.anchor_at.isoformat(),
                'reason': 'gap_guard'}

    payload = {key: result.get(key) for key in (
        'risk_reasons', 'warning', 'reminder', 'suggestion', 'horizons',
        'slope30_mgdl_per_min', 'latency_ms', 'data_age_min', 'habit_source',
        'disclaimer', 'config')}
    snapshot, created = GlucoseForecast.objects.update_or_create(
        user=user, anchor_at=anchor,
        defaults={
            'current_value': result['current_value'],
            'curve': result['curve'],
            'pred_min': result['pred_min'],
            'pred_min_eta_min': result['pred_min_eta_min'],
            'pred_max': result['pred_max'],
            'risk_level': result['risk_level'],
            'habit_source': result['habit_source'],
            'bias': result['bias'],
            'model_version': result['model_version'],
            'payload': payload,
        },
    )
    alert = maybe_alert_forecast(user, snapshot, cfg)
    return {'id': snapshot.id, 'created': created,
            'anchor_at': snapshot.anchor_at.isoformat(),
            'alert_id': alert.id if alert is not None else None}


def maybe_alert_forecast(user, snapshot, cfg: dict):
    """HIGH 风险才落 Alert；冷却与邮件触达复用 health_core.create_alert。"""
    if snapshot.risk_level != 'HIGH':
        return None
    import time as _time

    from diagnosis.models import Alert

    last = (Alert.objects.filter(user=user, category='glucose_forecast')
            .order_by('-created_at', '-id').first())
    if last is not None and (_time.time() - last.created_at.timestamp()) < float(cfg['alert_cooldown_sec']):
        return None
    payload = snapshot.payload or {}
    warning = payload.get('warning') or ''
    suggestion = payload.get('suggestion') or ''
    # pred_min / pred_min_eta_min 允许为空（旧快照、手工数据）：None 格式化会
    # 抛 TypeError，把整条 /run 请求变成 500。
    current_value = snapshot.current_value or 0.0
    pred_min = snapshot.pred_min if snapshot.pred_min is not None else current_value
    eta = snapshot.pred_min_eta_min if snapshot.pred_min_eta_min is not None else 0
    message = (f"当前 {current_value:.0f} mg/dL，"
               f"预计 {eta} 分钟后最低 {pred_min:.0f} mg/dL。"
               f" {warning} {suggestion}").strip()
    try:
        import health_core as hc
        return hc.create_alert(user, 'glucose_forecast',
                               '血糖 3 小时预测：低血糖高风险', message)
    except Exception:
        logger.warning('血糖预测预警落库失败', exc_info=True)
        return None


# ============================================================
# 读取接口
# ============================================================
def snapshot_dict(snapshot) -> dict:
    return {
        'id': snapshot.id,
        'anchor_at': snapshot.anchor_at.isoformat(),
        'current_value': snapshot.current_value,
        'curve': snapshot.curve,
        'pred_min': snapshot.pred_min,
        'pred_min_eta_min': snapshot.pred_min_eta_min,
        'pred_max': snapshot.pred_max,
        'risk_level': snapshot.risk_level,
        'habit_source': snapshot.habit_source,
        'bias': snapshot.bias,
        'model_version': snapshot.model_version,
        'payload': snapshot.payload,
        'created_at': snapshot.created_at.isoformat(),
    }


def latest_snapshot(user):
    from diagnosis.glucose_forecast_models import GlucoseForecast
    snapshot = GlucoseForecast.objects.filter(user=user).order_by('-anchor_at').first()
    return snapshot_dict(snapshot) if snapshot is not None else None


def history(user, hours: int = 24):
    from diagnosis.glucose_forecast_models import GlucoseForecast
    hours = max(1, min(int(hours), 24 * 30))
    since = dj_timezone.now() - timedelta(hours=hours)
    return [snapshot_dict(s) for s in
            GlucoseForecast.objects.filter(user=user, anchor_at__gte=since).order_by('anchor_at')]


def habit_summary(user) -> dict:
    cfg = get_config()
    record = _habit_record(user)
    payload = None
    if record is not None:
        payload = {
            'source': record.source,
            'n_days': record.n_days,
            'n_events': record.n_events,
            'response_scale': record.response_scale,
            'meal_centers_min': record.meal_centers_min,
            'baseline_bins': record.baseline_bins,
            'updated_at': record.updated_at.isoformat(),
        }
    return {
        'status': 'success',
        'habit': payload,
        'habit_min_days': cfg['habit_min_days'],
        'habit_window_days': cfg['habit_window_days'],
        'ready': bool(record is not None and int(record.n_days) >= int(cfg['habit_min_days'])),
        'note': '个人历史不足时使用训练期群体先验，曲线仍可用但个体化程度较低',
    }


# ============================================================
# CGM 批量写入 / 定时扫描
# ============================================================
def ingest_series(user, rows, *, source: str = 'cgm', device_id: str = '', config=None) -> dict:
    """CGM 批量上传：[(ISO 时间, mg/dL), ...] → GlucoseSample。

    与单点录入（health_core.save_glucose_sample）的区别：
    - 保留设备采样时间，不受 5 分钟输入节流限制；
    - 按分钟去重（同一分钟保留最后一条），重复上传不会产生重复点；
    - 不写 GlucoseRecord（那是「一次手工录入=一条档案」的语义，批量 CGM 不适用）；
    - 时间必须落在 [now-60d, now+5min]，值必须在 20~600 mg/dL。
    """
    from diagnosis.models import GlucoseSample

    rows = list(rows or [])
    if not rows:
        return {'status': 'error', 'message': 'rows 不能为空', 'accepted': 0}

    now = dj_timezone.now()
    prepared = {}
    errors = []
    skipped = 0
    for index, item in enumerate(rows):
        try:
            raw_ts, raw_value = item
        except (TypeError, ValueError):
            errors.append({'index': index, 'error': '每行需为 (时间, 血糖值)'})
            continue
        ts = parse_timestamp(raw_ts)
        if ts is None:
            errors.append({'index': index, 'error': '时间格式不正确（需 ISO 8601）'})
            continue
        try:
            value = float(raw_value)
        except (TypeError, ValueError):
            errors.append({'index': index, 'error': '血糖值格式不正确'})
            continue
        if not (20.0 <= value <= 600.0):
            errors.append({'index': index, 'error': '血糖值需在 20-600 mg/dL'})
            continue
        if ts > now + timedelta(minutes=5) or ts < now - timedelta(days=60):
            skipped += 1
            continue
        key = _local_naive(ts).replace(second=0, microsecond=0)
        prepared[key] = (ts, value)

    if not prepared:
        return {'status': 'error', 'message': '没有可写入的有效采样点',
                'accepted': 0, 'skipped': skipped,
                'errors': errors[:20], 'error_count': len(errors)}

    keys = sorted(prepared)
    since = _aware(keys[0]).replace(second=0, microsecond=0)
    until = _aware(keys[-1]).replace(second=0, microsecond=0)
    existing = set()
    for (created_at,) in GlucoseSample.objects.filter(
            user=user, created_at__gte=since, created_at__lte=until).values_list('created_at'):
        existing.add(_local_naive(created_at).replace(second=0, microsecond=0))

    objects = [GlucoseSample(user=user, value=value, created_at=_aware(ts))
               for key, (ts, value) in sorted(prepared.items()) if key not in existing]
    if objects:
        from django.db import transaction
        with transaction.atomic():
            GlucoseSample.objects.bulk_create(objects, batch_size=500)

    return {
        'status': 'success',
        'accepted': len(objects),
        'skipped': skipped,
        'duplicates': len(prepared) - len(objects),
        'errors': errors[:20],
        'error_count': len(errors),
        'source': source,
        'device_id': device_id,
        'first_at': _aware(keys[0]).isoformat(),
        'last_at': _aware(keys[-1]).isoformat(),
        'rows': len(rows),
    }


def scan_forecasts(*, max_users: int = 200, persist: bool = True,
                   now=None, usernames=None) -> dict:
    """为最近 24 小时有 CGM 数据的用户批量出预测（systemd timer 调用）。"""
    from django.contrib.auth import get_user_model

    from diagnosis.models import GlucoseSample

    now = now or dj_timezone.now()
    # 先排除停用账号再截断，否则停用用户会占用 max_users 名额；固定排序保证可复现。
    recent = GlucoseSample.objects.filter(
        created_at__gte=now - timedelta(days=1),
        user__is_active=True,
    )
    if usernames:
        recent = recent.filter(user__username__in=list(usernames))
    user_ids = list(recent.order_by('user_id')
                    .values_list('user_id', flat=True).distinct()[:max(1, int(max_users))])

    summary = {
        'scanned_at': dj_timezone.localtime(now).isoformat(),
        'users': 0, 'success': 0, 'unavailable': 0, 'errors': 0, 'high': 0,
        'persist': persist, 'details': [],
    }
    if not user_ids:
        return summary
    users = get_user_model().objects.filter(id__in=user_ids, is_active=True).order_by('id')
    for user in users:
        summary['users'] += 1
        try:
            result = forecast(user, now=now, persist=persist)
        except Exception as exc:  # 单个用户失败不影响整批
            summary['errors'] += 1
            logger.warning('用户 %s 预测失败', user.username, exc_info=True)
            summary['details'].append({'user': user.username, 'status': 'error',
                                       'error': f'{type(exc).__name__}: {exc}'})
            continue
        if result.get('status') == 'success':
            summary['success'] += 1
            if result.get('risk_level') == 'HIGH':
                summary['high'] += 1
            if len(summary['details']) < 100:
                summary['details'].append({
                    'user': user.username,
                    'status': 'success',
                    'risk_level': result['risk_level'],
                    'pred_min': result['pred_min'],
                    'anchor_at': result['anchor_at'],
                })
        else:
            summary['unavailable'] += 1
            if len(summary['details']) < 100:
                summary['details'].append({
                    'user': user.username,
                    'status': result.get('status'),
                    'reason': result.get('reason'),
                })
    return summary


def light_status() -> dict:
    """轻量状态（不哈希权重、不加载模型），供 /health 高频调用。"""
    entries = []
    try:
        import model_registry
        entries = [m['file'] for m in model_registry.load_manifest()['models']
                   if str(m.get('role', '')).startswith('glucose_forecast')]
    except Exception:
        pass
    return {
        'enabled': bool(getattr(dj_settings, 'GLUCOSE_FORECAST_ENABLED', True)),
        'loaded': _MODEL is not None,
        'load_error': _MODEL_ERROR,
        'assets': len(entries),
        'horizons': [int(h) for h in (_MODEL.horizons if _MODEL is not None else ())],
    }
