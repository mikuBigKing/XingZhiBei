# -*- coding: utf-8 -*-
"""30 分钟房颤风险业务主干（Django 侧共享层）。

职责边界：
    - 纯算法在 all/ecg/（signal / risk / grading），本模块只做「数据库 + 事务 +
      告警 + 复核任务」的编排，供 Django 页面（core/risk_views.py）与
      FastAPI 推理服务（yc/glucose_prediction_system/backend/main.py）共用。
    - 状态全部落库：等级、复核任务、配置、快照都在数据库里，进程重启/多 worker
      结果一致（沿用 health_core 的架构约束）。
    - 合规：只输出「筛查提示 / 疑似 / 建议复核或就医」，不输出诊断结论。

事务与并发约定（本次修复）：
    - ingest_ecg 全程单事务；告警邮件的实际发送挂在 transaction.on_commit，
      避免回滚后仍外发通知（C1）。
    - grade 对 RiskLevelState 使用 select_for_update；快照先查后插、告警日上限、
      复核任务的取消/新建都在持锁事务内完成。
    - scan_recheck 每轮推进 next_recheck_at，错过只记一次事件，不会每 5 分钟
      重复补建同一到期时刻的任务（C2）。

单位约定：
    - 血糖在库内是 mg/dL（与 GlucoseSample / health_core 一致），进入风险模型前
      统一除以 18 换算成 mmol/L。
    - 波形幅值统一 mV，入库前重采样到 250 Hz。
"""
from __future__ import annotations

import hashlib
import json
import logging
import secrets
import zlib
from datetime import timedelta
from pathlib import Path

from django.db import IntegrityError, transaction
from django.db.models import Count, OuterRef, Q, Subquery
from django.utils import timezone

import health_core as hc
import model_registry
from diagnosis.encrypted_fields import decrypt_bytes, encrypt_bytes
from diagnosis.models import (
    Alert, DeviceToken, EcgBaseline, EcgRecord, GlucoseSample, RecheckEvent,
    RecheckTask, RiskConfig, RiskLevelState, RiskProfile, RiskSnapshot,
    authorized_residents,
)
from ecg import grading
from ecg import risk as risk_engine
from ecg import signal as ecg_signal

logger = logging.getLogger('diagnosis.risk')

BASE_DIR = Path(__file__).resolve().parent
MODELS_DIR = BASE_DIR / 'models'
MAX_WAVEFORM_SAMPLES = 120 * 1000      # 120 s × 1000 Hz 的硬上限，先于解析拒绝
SNAPSHOT_MIN_GAP = timedelta(minutes=15)   # 文档建议：5 分钟滚动、15 分钟落库
BASELINE_KEEP_VERSIONS = 5
BASELINE_VALID_DAYS = 90
MG_PER_MMOL = 18.0
CONFIG_CACHE_TTL = 60                  # 秒；多 worker 下最多 60s 收敛到最新配置
DEVICE_TOKEN_TTL_DAYS = 90             # 设备令牌默认有效期


# --------------------------------------------------------------------------
# 配置：RiskConfig 是唯一载体，缺省值来自 ecg.grading.DEFAULT_CONFIG
# --------------------------------------------------------------------------
def get_config(refresh=False):
    """取合并后的配置；进程内缓存 CONFIG_CACHE_TTL 秒，避免多 worker 永久漂移。"""
    import time as _time
    if not refresh:
        cached = getattr(get_config, '_cache', None)
        fetched = getattr(get_config, '_fetched_at', 0.0)
        if cached is not None and (_time.monotonic() - fetched) < CONFIG_CACHE_TTL:
            return cached
    return _load_config()


def _load_config():
    overrides = {}
    try:
        for row in RiskConfig.objects.filter(scope='global'):
            overrides[row.key] = row.value
    except Exception:      # 迁移未执行时也要能用默认值启动
        overrides = {}
    config = grading.merge_config(overrides)
    import time as _time
    get_config._cache = config
    get_config._fetched_at = _time.monotonic()
    return config


def _validate_config(config):
    """调用 grading.validate_config 做值域校验（契约由 ecg 代理提供）。"""
    validator = getattr(grading, 'validate_config', None)
    if validator is None:
        logger.warning('ecg.grading.validate_config 尚未提供，跳过配置值域校验（联调窗口）')
        return []
    try:
        return list(validator(config) or [])
    except Exception as exc:       # 校验器自身异常按非法处理，绝不静默放行
        logger.exception('配置校验器执行失败')
        return [str(exc)]


def _raw_value_error(key, value):
    """写入前的严格类型检查，避免 merge_config 静默回退默认值（值写错却返回 200）。"""
    import math
    default = grading.DEFAULT_CONFIG.get(key)
    if isinstance(default, bool):
        if not isinstance(value, bool):
            return f'{key} 必须是布尔值 true/false'
        return None
    if isinstance(default, (int, float)):
        if isinstance(value, bool):
            return f'{key} 必须是数值，不能传 true/false'
        try:
            number = float(value)
        except (TypeError, ValueError):
            return f'{key} 必须是数值'
        if not math.isfinite(number):
            return f'{key} 必须是有限数值（不接受 NaN / Infinity）'
        if isinstance(default, int) and not number.is_integer():
            return f'{key} 必须是整数'
        return None
    if isinstance(default, list):
        if not isinstance(value, (list, tuple)) or not value:
            return f'{key} 必须是非空列表'
        for item in value:
            if isinstance(item, bool) or not isinstance(item, (int, float)):
                return f'{key} 的元素必须是数值'
            if not math.isfinite(float(item)):
                return f'{key} 的元素必须是有限数值'
        return None
    return None


def update_config(values, user=None):
    """写入风险配置（只接受 DEFAULT_CONFIG 里存在的键），返回合并后的完整配置。"""
    if not isinstance(values, dict):
        raise ValueError('配置必须是键值对象')
    applied, rejected, raw_errors = {}, [], []
    for key, value in values.items():
        if key not in grading.DEFAULT_CONFIG:
            rejected.append(key)
            continue
        problem = _raw_value_error(key, value)
        if problem:
            raw_errors.append(problem)
            continue
        applied[key] = value
    if raw_errors:
        raise ValueError('; '.join(raw_errors))
    if applied:
        # 先合并出完整候选配置再校验，避免「写一半才发现非法」
        candidate = dict(get_config(refresh=True))
        candidate.update(applied)
        errors = _validate_config(candidate)
        if errors:
            raise ValueError('; '.join(errors))
        with transaction.atomic():
            for key, value in applied.items():
                RiskConfig.objects.update_or_create(
                    key=key, defaults={'value': value, 'scope': 'global', 'updated_by': user},
                )
    config = _load_config()
    return {'applied': applied, 'rejected': rejected, 'config': config}


# --------------------------------------------------------------------------
# 模型权重：唯一入口是 model_registry（sha256 + size 校验），失败 fail closed
# --------------------------------------------------------------------------
def risk_model():
    path = model_registry.checked_path('risk30_logistic.json')
    return risk_engine.load_model(path)


def ecg_rules():
    path = model_registry.checked_path('ecg_quality_rules.json')
    return ecg_signal.load_rules(path)


# --------------------------------------------------------------------------
# 用户画像
# --------------------------------------------------------------------------
def get_profile(user):
    profile, _ = RiskProfile.objects.get_or_create(user=user)
    return profile


def profile_dict(user):
    profile = get_profile(user)
    years = profile.diabetes_years or 0
    return {
        'age': profile.age,
        'diabetes_years': profile.diabetes_years,
        'hba1c': profile.hba1c,
        'hypertension': profile.hypertension,
        'heart_failure': profile.heart_failure,
        'stroke': profile.stroke,
        'vascular_disease': profile.vascular_disease,
        'osa': profile.osa,
        'bmi': profile.bmi,
        'diabetes': years > 0,
        'long_diabetes': years >= 10,
        'poor_glycemia': (profile.hba1c or 0) >= 8.0,
    }


def update_profile(user, **values):
    allowed = {'age', 'diabetes_years', 'hba1c', 'hypertension', 'heart_failure',
               'stroke', 'vascular_disease', 'osa', 'bmi'}
    profile = get_profile(user)
    for key, value in values.items():
        if key in allowed and value is not None:
            setattr(profile, key, value)
    profile.save()
    return profile


# --------------------------------------------------------------------------
# 血糖窗口 / 心电事件
# --------------------------------------------------------------------------
def glucose_window(user, hours=24):
    since = timezone.now() - timedelta(hours=hours)
    rows = (GlucoseSample.objects.filter(user=user, created_at__gte=since)
            .order_by('created_at').values_list('created_at', 'value'))
    return [(ts, value / MG_PER_MMOL) for ts, value in rows]


def last_ecg_record(user):
    return EcgRecord.objects.filter(user=user).order_by('-sampled_at', '-id').first()


def recent_ecg_events(user, days=7):
    since = timezone.now() - timedelta(days=days)
    return EcgRecord.objects.filter(
        user=user, sampled_at__gte=since, conclusion='suspected_af').count()


# --------------------------------------------------------------------------
# 波形打包 / 解密
# --------------------------------------------------------------------------
def pack_waveform(payload):
    """dict -> 压缩 + 加密后的 bytes（zlib 先把 30 KB 压到 15–20 KB）。"""
    raw = json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode()
    return encrypt_bytes(zlib.compress(raw, 6))


def unpack_waveform(blob):
    if not blob:
        return {}
    try:
        return json.loads(zlib.decompress(decrypt_bytes(bytes(blob))).decode())
    except (zlib.error, ValueError, UnicodeDecodeError) as exc:
        # 解密/解压失败必须留痕：否则密钥轮换后表现为「波形静默消失」
        logger.error('波形解密/解压失败（记录可能不可恢复）：%s', exc)
        return {}


# --------------------------------------------------------------------------
# 个人基线
# --------------------------------------------------------------------------
def current_baseline(user, device_id=None):
    """当前有效基线；device_id 不为空时只认同一设备的基线（跨设备不可比）。"""
    qs = EcgBaseline.objects.filter(user=user, is_current=True)
    if device_id:
        row = qs.filter(device_id=device_id).order_by('-version').first()
    else:
        row = qs.order_by('-version').first()
    if row is None:
        return None
    if row.valid_until and row.valid_until < timezone.localdate():
        return None      # 超过 90 天需重测，视为没有可用基线
    payload = unpack_waveform(row.template)
    return {
        'version': row.version,
        'created_at': row.created_at,
        'valid_until': row.valid_until,
        'device_id': row.device_id,
        'mean_hr': row.mean_hr,
        'rr_cv': row.rr_cv,
        'rmssd_ms': row.rmssd_ms,
        'morphology': payload.get('morphology') or [],
    }


def set_baseline(user, record):
    """用一条「质量合格 + 判未见异常」的记录建立新基线（版本自增，保留 5 版）。

    并发约定（R2-02）：先 select_for_update 锁 User 行，把同一用户的「算版本 +
    切换 is_current + 插入」串行化；万一仍有绕过锁的并发插入撞唯一约束
    （uniq_ecg_baseline_version / uniq_ecg_baseline_current），回退重试一次，
    而不是把 IntegrityError 抛给接口层。
    """
    if record.user_id != user.id:
        raise PermissionError('只能使用本人的心电记录建立基线')
    if record.is_demo:
        return {'ok': False, 'message': '演示数据不能作为个人基线'}
    if record.status != 'analyzed' or record.conclusion != 'normal' or record.quality_score < 60:
        return {'ok': False, 'message': '仅质量合格且未见明显节律异常的记录可设为基线'}

    from django.contrib.auth import get_user_model

    hrv = (record.metrics or {}).get('hrv') or {}
    morphology = (record.metrics or {}).get('morphology') or []
    baseline = None
    for attempt in (1, 2):
        try:
            with transaction.atomic():
                # 锁序：User -> EcgBaseline（本模块内唯一同时持这两把锁的路径）
                get_user_model().objects.select_for_update().get(pk=user.pk)
                last = (EcgBaseline.objects.select_for_update()
                        .filter(user=user).order_by('-version').first())
                version = (last.version + 1) if last else 1
                EcgBaseline.objects.filter(user=user, is_current=True).update(is_current=False)
                baseline = EcgBaseline.objects.create(
                    user=user, version=version, source_record=record,
                    template=pack_waveform({'morphology': morphology, 'hrv': hrv}),
                    mean_hr=hrv.get('mean_hr'), rr_cv=hrv.get('rr_cv'),
                    rmssd_ms=hrv.get('rmssd_ms'), device_id=record.device_id,
                    is_current=True, replaced_version=last.version if last else None,
                    valid_until=timezone.localdate() + timedelta(days=BASELINE_VALID_DAYS),
                    note='由心电记录 #%s 建立' % record.id,
                )
                extra = list(EcgBaseline.objects.filter(user=user)
                             .order_by('-version').values_list('id', flat=True)[BASELINE_KEEP_VERSIONS:])
                if extra:
                    EcgBaseline.objects.filter(id__in=extra).delete()
            break
        except IntegrityError:
            if attempt == 2:
                logger.exception('基线版本冲突（已重试仍失败）user=%s record=%s',
                                 user.pk, record.pk)
                return {'ok': False, 'message': '基线版本冲突，请稍后重试'}
            logger.warning('基线版本冲突，重试一次 user=%s record=%s', user.pk, record.pk)
    return {'ok': True, 'baseline': {'version': baseline.version,
                                     'rr_cv': baseline.rr_cv,
                                     'mean_hr': baseline.mean_hr,
                                     'valid_until': baseline.valid_until.isoformat()}}


# --------------------------------------------------------------------------
# 风险快照
# --------------------------------------------------------------------------
def _should_persist(user, now, source='auto'):
    """落库节流：对所有来源生效（自动滚动、接口轮询、心电、手动都一样）。

    原实现只对 source='auto' 生效，而唯一真实调用方 main.py 传 'api'，
    导致「5 分钟滚动、15 分钟落库」在真实路径上完全失效。
    """
    last = RiskSnapshot.objects.filter(user=user).order_by('-assessed_at', '-id').first()
    return last is None or (now - last.assessed_at) >= SNAPSHOT_MIN_GAP


def _lock_state(user):
    """取（必要时创建）并锁定用户的等级状态行；返回持久化实例。"""
    state = RiskLevelState.objects.select_for_update().filter(user=user).first()
    if state is not None:
        return state
    try:
        with transaction.atomic():
            RiskLevelState.objects.create(user=user)
    except IntegrityError:
        pass       # 并发创建：另一个事务已插入，回读即可
    return RiskLevelState.objects.select_for_update().get(user=user)


def assess_risk(user, samples=None, hr_context=None, source='auto', persist=True,
                red_flags=None, weak_evidence=None, ecg_conclusion=None):
    """计算 p30、落库快照并推进等级状态；返回给接口/页面用的字典。"""
    now = timezone.now()
    config = get_config()
    profile = profile_dict(user)
    if samples is None:
        samples = glucose_window(user)
    glucose = risk_engine.glucose_features(samples, now=now.timestamp())
    baseline = current_baseline(user)
    recent = recent_ecg_events(user) > 0
    last_ecg = last_ecg_record(user)
    features = risk_engine.build_features(
        glucose, profile, hr_context or {}, baseline,
        recent_event=recent,
        ecg_irregularity=(last_ecg.af_probability if last_ecg
                          and last_ecg.conclusion == 'suspected_af' else None),
        now=now.timestamp(),
    )
    model, model_source = risk_model()
    computed = risk_engine.compute_p30(features, model)
    # 血糖变异大也算「血糖控制差」，供中风险规则使用
    if (glucose.get('cv') or 0) >= 0.36:
        profile['high_variability'] = True

    snapshot = None
    with transaction.atomic():
        if persist:
            _lock_state(user)          # 同用户串行化：快照节流判断与插入不再先查后插
        if persist and _should_persist(user, now, source):
            snapshot = RiskSnapshot.objects.create(
                user=user, assessed_at=now, window_minutes=computed['window_minutes'],
                p30=computed['p30'], ci_low=computed['ci_low'], ci_high=computed['ci_high'],
                evidence_level=computed['evidence_level'],
                data_completeness=computed['data_completeness'],
                feature_attributions=computed['top_attributions'],
                features={k: v for k, v in features.items() if v is not None},
                model_version=computed['model_version'], model_status=computed['model_status'],
                source=source,
            )
        state = grade(user, computed, red_flags=red_flags, weak_evidence=weak_evidence,
                      ecg_conclusion=ecg_conclusion, source=source, profile=profile,
                      config=config, recent_event=recent, persist=persist)
    return {
        'p30': computed['p30'],
        'ci': [computed['ci_low'], computed['ci_high']],
        'evidence_level': computed['evidence_level'],
        'data_completeness': computed['data_completeness'],
        'attributions': computed['top_attributions'],
        'features': {k: v for k, v in features.items() if v is not None},
        'model': {'version': computed['model_version'],
                  'status': computed['model_status'], 'source': model_source},
        'glucose': {k: glucose.get(k) for k in
                    ('available', 'count', 'mean_30', 'mean_60', 'mean_180',
                     'slope_30', 'cv', 'tir', 'hypo_count', 'night_flag', 'completeness')},
        'snapshot_id': snapshot.id if snapshot else None,
        'state': state,
        'config': {k: config[k] for k in ('p30_high', 'p30_medium', 'low_interval_days',
                                          'max_same_level_days', 'daily_alert_cap')},
        'disclaimer': '筛查提示，不构成诊断；疑似需由医生判读',
    }


# --------------------------------------------------------------------------
# 分级 + 迟滞 + 告警 + 复核任务
# --------------------------------------------------------------------------
def _today_alert_count(user):
    return Alert.objects.filter(
        user=user, category='af_risk', created_at__date=timezone.localdate()).count()


def _dispatch_alert_email(alert_id, title, message, settings, skip_reason='', force=False):
    """transaction.on_commit 回调：提交后才真正发邮件，回滚则不外发。

    force=True（高风险且达到 pierce_dnd_level）时由 health_core 穿透免打扰，
    但仍受 email_enabled / EMAIL_BACKEND 约束。
    """
    def _send():
        alert = Alert.objects.filter(pk=alert_id).first()
        if alert is None:
            return
        if skip_reason:
            Alert.objects.filter(pk=alert_id).update(email_sent=False, email_note=skip_reason)
            return
        try:
            sent, note = hc._send_alert_email(alert.user, title, message, settings,
                                              force=force)
        except Exception:
            logger.exception('风险告警邮件发送失败 alert=%s', alert_id)
            sent, note = False, 'failed'
        Alert.objects.filter(pk=alert_id).update(email_sent=sent, email_note=note)
    return _send


def _create_risk_alert(user, level, title, message, force=False, config=None):
    """创建风险告警；force=True 表示允许穿透免打扰（P1）。

    站内 Alert 一定落库（DND 不影响站内），邮件是否发送交给 health_core 决定。
    """
    config = config or get_config()
    # 日上限计数与插入在同一持锁事务内完成（调用方已持 RiskLevelState 行锁）
    if not grading.alert_allowed(_today_alert_count(user), config, level):
        return None
    settings = hc.get_alert_settings(user)
    alert = Alert.objects.create(
        user=user, category='af_risk',
        level='HIGH' if level == grading.LEVEL_HIGH else ('MEDIUM' if level == grading.LEVEL_MEDIUM else 'LOW'),
        title=title, message=message, email_sent=False, email_note='pending',
    )
    transaction.on_commit(_dispatch_alert_email(alert.id, title, message, settings,
                                               force=force))
    return alert


def _medium_quota_left(user, config, day=None):
    """当日中风险复核任务额度（medium_per_day，默认 3 次/天）。"""
    day = day or timezone.localdate()
    used = RecheckTask.objects.filter(
        user=user, level_at_creation=grading.LEVEL_MEDIUM, created_at__date=day).count()
    return used < int(config.get('medium_per_day', 3) or 3)


def _ensure_recheck_task(user, level, due_at, channels, config):
    """取消旧待办并新建；必须在持锁事务内调用（避免双 pending）。

    R2-03 锁序：调用方必须先锁 RiskLevelState，再进入这里写 RecheckTask。
    medium_per_day：中风险每天最多补建 medium_per_day 条复核任务，超额返回
    None；调用方据此不要推进 next_recheck_at（当天不再反复补建）。
    """
    if level == grading.LEVEL_MEDIUM:
        day = timezone.localdate(due_at) if due_at else None
        if not _medium_quota_left(user, config, day):
            logger.info('中风险复核任务达到当日上限 user=%s medium_per_day=%s',
                        user.pk, config.get('medium_per_day'))
            return None
    RecheckTask.objects.filter(user=user, status='pending').update(status='cancelled')
    if level == grading.LEVEL_HIGH:
        interval = None
    elif level == grading.LEVEL_MEDIUM:
        interval = int(round((config['medium_min_interval_hours'] * 60)))
    else:
        interval = int(config['low_interval_days'] * 24 * 60)
    return RecheckTask.objects.create(
        user=user, level_at_creation=level, interval_minutes=interval,
        due_at=due_at, channels=channels,
        note='高风险：立即上传并就医' if level == grading.LEVEL_HIGH else '',
    )


def _grace_delta(config):
    return timedelta(hours=float(config.get('medium_min_interval_hours', 4)))


def _advance_next_recheck(state, now, config, last_check=None):
    """按当前等级推进下一次检查时间；高风险/中风险 next_check_at 返回 now 时
    以最小间隔兜底，避免 scan_recheck 每轮重复补建同一到期时间。"""
    base = grading.next_check_at(state.level, now, config, last_check=last_check)
    if base is None or base <= now:
        base = now + _grace_delta(config)
    state.next_recheck_at = base
    state.save(update_fields=['next_recheck_at'])
    return base


def _transition_decision(state, proposed_level, now, config, source,
                         ecg_positive=False, red_flag=False):
    """调用 grading.transition；兼容尚未升级到新契约的旧签名（只缺 pending_level）。"""
    stable_since = getattr(state, 'stable_since', None) if state is not None else None
    kwargs = dict(
        current=None if state is None else {
            'level': state.level, 'set_at': state.set_at,
            'residency_until': state.residency_until,
        },
        proposed=proposed_level, now=now, config=config, source=source,
        ecg_positive=ecg_positive, red_flag=red_flag,
        stable_since=stable_since,
        confirm_streak=(state.confirm_streak if state is not None else 0),
        pending_level=((state.pending_level or None) if state is not None else None),
    )
    try:
        return grading.transition(**kwargs)
    except TypeError:
        kwargs.pop('pending_level', None)
        return grading.transition(**kwargs)


def _decision_extra(decision, state, proposed_level, now):
    """把 transition 的迟滞回写值规整成状态字段（兼容旧版返回值）。"""
    streak = decision.get('confirm_streak')
    if streak is None:
        needs = bool(decision.get('needs_confirmation'))
        streak = ((state.confirm_streak if state is not None else 0) + 1) if needs else 0
    pending = decision.get('pending_level')
    if pending is None:
        needs = bool(decision.get('needs_confirmation'))
        pending = proposed_level if needs else ''
    if 'stable_since' in decision:
        stable = decision.get('stable_since')
    else:
        stable = getattr(state, 'stable_since', None) if state is not None else None
        if (stable is None and decision.get('needs_confirmation')
                and state is not None
                and grading.LEVEL_ORDER.get(proposed_level, 0) < grading.LEVEL_ORDER.get(state.level, 0)):
            stable = now
    return int(streak or 0), (pending or ''), stable


def grade(user, computed, red_flags=None, weak_evidence=None, ecg_conclusion=None,
          source='model', profile=None, config=None, recent_event=False,
          persist=True, state=None):
    """按文档规则定级并落库（含迟滞、告警上限、复核任务）。

    persist=False 时是纯计算：不写 RiskLevelState / RecheckTask / RecheckEvent /
    Alert，也不发邮件，只返回与持久化路径同结构的结果（B7）。
    """
    now = timezone.now()
    config = config or get_config()
    profile = profile or profile_dict(user)

    with transaction.atomic():
        if state is None:
            state = _lock_state(user) if persist else RiskLevelState.objects.filter(user=user).first()
        fresh = (state is None
                 or (state.source == 'init' and state.next_recheck_at is None))

        # 契约签名：decide_level(p30, cha, profile=..., ...)；cha=None 时由
        # grading 内部按 profile 计算 CHA2DS2-VA，避免调用方各自实现一份评分。
        proposed = grading.decide_level(
            (computed or {}).get('p30'), None,
            profile=profile, red_flags=red_flags, weak_evidence=weak_evidence,
            recent_event=recent_event, ecg_conclusion=ecg_conclusion, config=config,
        )
        current_state = None if fresh else state
        decision = _transition_decision(
            current_state, proposed['level'], now, config, source,
            ecg_positive=(ecg_conclusion == 'suspected_af'),
            red_flag=bool(red_flags),
        )
        reason = '；'.join(proposed['reasons'])
        action = decision['action']
        streak, pending_level, stable_since = _decision_extra(
            decision, state, proposed['level'], now)

        task = alert = None
        if action in ('init', 'escalate', 'downgrade', 'reassess'):
            if persist:
                state.level = decision['level']
                state.set_at = now
                state.reason = reason
                state.source = source
                state.residency_until = decision.get('residency_until')
                state.next_recheck_at = decision['next_recheck_at']
                state.pending_level = pending_level
                state.confirm_streak = streak
                state.stable_since = stable_since
                state.save()
                channels = grading.channels_for(decision['level'], config)
                task = _ensure_recheck_task(user, decision['level'],
                                            decision['next_recheck_at'], channels, config)
                if action == 'escalate' or (action == 'init' and decision['level'] == grading.LEVEL_HIGH):
                    RecheckEvent.objects.create(
                        user=user, task=task, level_from=decision.get('previous_level') or '',
                        level_to=decision['level'], action='escalated', note=reason[:200],
                    )
                elif action == 'downgrade':
                    RecheckEvent.objects.create(
                        user=user, task=task, level_from=decision.get('previous_level') or '',
                        level_to=decision['level'], action='downgraded',
                        note=(decision.get('note') or reason)[:200],
                    )
                elif decision.get('reassess'):
                    # 同等级停留超过上限触发的强制重评：等级不变但必须留痕，
                    # 否则「每 14 天强制重评」在审计上无任何记录。
                    RecheckEvent.objects.create(
                        user=user, task=task, level_from=decision['level'],
                        level_to=decision['level'], action='reminded',
                        note='同等级停留超过上限，已触发强制重评',
                    )
        else:
            if persist:
                state.confirm_streak = streak
                state.pending_level = pending_level
                state.stable_since = stable_since
                state.next_recheck_at = decision['next_recheck_at']
                state.residency_until = decision.get('residency_until') or state.residency_until
                state.save()
                if decision.get('reassess'):
                    RecheckEvent.objects.create(
                        user=user, task=None, level_from=state.level, level_to=state.level,
                        action='reminded', note='同等级停留超过上限，已触发强制重评',
                    )

        if (persist and action in ('init', 'escalate')
                and decision['level'] == grading.LEVEL_HIGH):
            # P1：高风险达到 pierce_dnd_level 时穿透免打扰（仍受 email_enabled 约束）
            force = grading.should_pierce_dnd(decision['level'], config)
            alert = _create_risk_alert(
                user, grading.LEVEL_HIGH,
                '房颤风险筛查提示：高风险',
                f'系统筛查为高风险：{reason}。请立即上传心电并尽快就医复核；'
                '本提示为筛查结果，不构成诊断。',
                force=force, config=config,
            )

    return {
        'level': decision['level'],
        'level_text': grading.LEVEL_TEXT.get(decision['level'], decision['level']),
        'previous_level': decision.get('previous_level'),
        'action': action,
        'reasons': proposed['reasons'],
        'rules_fired': proposed['rules_fired'],
        'note': decision.get('note'),
        'next_recheck_at': (decision['next_recheck_at'].isoformat()
                            if decision.get('next_recheck_at') else None),
        'task_id': task.id if task else None,
        'channels': grading.channels_for(decision['level'], config),
        'alert_id': alert.id if alert else None,
        'confirm_streak': streak,
        'pending_level': pending_level or None,
        'stable_since': stable_since.isoformat() if stable_since else None,
    }


# --------------------------------------------------------------------------
# 心电上传与推理
# --------------------------------------------------------------------------
ECG_SOURCE_CHOICES = ('device', 'manual', 'api', 'demo')


def derive_ecg_source(device_id='', requested=None):
    """归一化心电来源（R2-04）：客户端原始 source 不直接落库。

    信任边界在接口层：main.py 的 _upload_actor() 已按凭据派生来源
    （设备令牌校验通过 -> 'device'，Django 会话 -> 'manual'，服务端同步 -> 'api'），
    且不再接收客户端的 source 字段。本函数只做白名单归一化与兜底：

    - demo 只有服务端代码显式传入才保留（演示数据，客户端无法触发）
    - 有 device_id 时强制 device（会话上传但带绑定设备号，仍算设备来源）
    - requested 为 device/api/manual 时原样保留（调用方已完成鉴权派生）
    - 其余一律降级为 manual
    """
    requested = (requested or '').strip().lower()
    if requested == 'demo':
        return 'demo'
    if (device_id or '').strip():
        return 'device'
    if requested in ('device', 'api', 'manual'):
        return requested
    return 'manual'


def ingest_ecg(user, samples, sample_rate, unit='mV', device_id='', sampled_at=None,
               source='manual', duration_s=None, lead_count=1, notes=''):
    """质量门控 -> 推理 -> 基线比对 -> 等级更新 -> 复核任务闭环，返回结果字典。

    整个写入链路（记录、基线、等级、任务、事件）在同一个事务里完成；告警邮件
    由 _create_risk_alert 注册到 transaction.on_commit，提交后才外发（C1）。
    """
    # R2-04：source 由服务端派生，客户端传入的 device/manual/api 只在无 device_id
    # 时作为服务端调用方的声明使用，长度始终落在 EcgRecord.source 的 10 字符内。
    source = derive_ecg_source(device_id, source)
    if isinstance(samples, (list, tuple)) and len(samples) > MAX_WAVEFORM_SAMPLES:
        return {'ok': False, 'message': f'波形样本数超过上限 {MAX_WAVEFORM_SAMPLES}，请重测',
                'status': 'rejected', 'record_id': None}
    sampled_at = sampled_at or timezone.now()
    rules, rules_source = ecg_rules()
    baseline = current_baseline(user, device_id=(device_id or ''))
    result = None
    try:
        result = ecg_signal.analyze(samples, sample_rate, unit=unit,
                                    duration_s=duration_s, baseline=baseline,
                                    rules=rules, rules_source=rules_source)
    except ecg_signal.SignalValidationError as exc:
        result = {
            'status': 'rejected', 'message': str(exc), 'conclusion': 'inconclusive',
            'quality': {'ok': False, 'score': 0, 'flags': ['invalid_payload'], 'metrics': {}},
            'sample_rate': float(sample_rate or 0), 'duration_s': float(duration_s or 0),
            'af_probability': None, 'confidence': None, 'metrics': {},
            'algorithm_version': ecg_signal.ALGORITHM_VERSION, 'storage': {},
        }

    quality = result.get('quality') or {}
    hrv = (result.get('metrics') or {}).get('hrv') or {}
    storage = result.get('storage') or {}

    with transaction.atomic():
        record = EcgRecord.objects.create(
            user=user, device_id=(device_id or '')[:64], source=source,
            sampled_at=sampled_at, sample_rate=result.get('sample_rate') or 0,
            duration_s=result.get('duration_s') or 0, lead_count=max(1, int(lead_count or 1)),
            waveform=pack_waveform({'sample_rate': storage.get('sample_rate', 250),
                                    'waveform': storage.get('waveform') or []}),
            quality_score=int(quality.get('score') or 0),
            quality_flags=quality.get('flags') or [],
            algorithm_version=result.get('algorithm_version', ''),
            status=result.get('status', 'rejected'),
            conclusion=result.get('conclusion') or '',
            af_probability=result.get('af_probability'),
            confidence=result.get('confidence'),
            heart_rate=hrv.get('mean_hr'),
            metrics={'hrv': hrv,
                     'rhythm_screen': (result.get('metrics') or {}).get('rhythm_screen') or {},
                     'morphology': storage.get('morphology') or [],
                     'quality_metrics': quality.get('metrics') or {},
                     'baseline_comparison': result.get('baseline_comparison') or {},
                     'message': result.get('message', '')},
            is_demo=(source == 'demo'), notes=(notes or '')[:200],
        )

        payload = {
            'ok': result.get('status') == 'analyzed',
            'status': result.get('status'),
            'record_id': record.id,
            'conclusion': record.conclusion,
            'conclusion_text': record.conclusion_text,
            'quality': {'score': record.quality_score, 'flags': record.quality_flags,
                        'ok': bool(quality.get('ok'))},
            'af_probability': record.af_probability,
            'heart_rate': record.heart_rate,
            'message': result.get('message', ''),
            'hv': hrv,
            'baseline_comparison': result.get('baseline_comparison'),
            'model_status': result.get('model_status', 'screening_rule_based'),
            'algorithm_version': record.algorithm_version,
            'disclaimer': '筛查提示，不构成诊断；疑似需由医生判读',
        }
        if result.get('status') != 'analyzed':
            return payload

        # R2-03 锁序：RiskLevelState -> RecheckTask。先锁状态并把同一实例交给
        # grade()（grade 不再重复加锁）；旧 pending 任务会被 grade 取消，这里只
        # 记 id，等 grade 完成后按锁序再取任务行闭环。
        state = _lock_state(user)
        previous_pending_id = (RecheckTask.objects
                               .filter(user=user, status='pending')
                               .order_by('due_at', 'id')
                               .values_list('id', flat=True).first())

        baseline_note = None
        if baseline is None and record.conclusion == 'normal' and record.quality_score >= 60:
            created = set_baseline(user, record)
            baseline_note = created

        payload['level'] = grade(
            user, {'p30': None}, ecg_conclusion=record.conclusion, source='ecg',
            config=get_config(), state=state,
        )
        payload['baseline'] = baseline_note

        if previous_pending_id:
            previous_pending = (RecheckTask.objects.select_for_update()
                                .filter(pk=previous_pending_id).first())
            # grade() 可能已把它置为 cancelled（换新任务），上传闭环应记 completed
            if (previous_pending is not None
                    and previous_pending.status in ('pending', 'cancelled')):
                previous_pending.status = 'completed'
                previous_pending.completed_at = timezone.now()
                previous_pending.save(update_fields=['status', 'completed_at'])
                RecheckEvent.objects.create(
                    user=user, task=previous_pending, ecg_record=record, action='uploaded',
                    level_from=previous_pending.level_at_creation,
                    level_to=payload['level']['level'],
                    note='用户按复核节奏上传心电',
                )
        return payload


# --------------------------------------------------------------------------
# 复核任务
# --------------------------------------------------------------------------
def pending_tasks(user=None, due_only=False):
    qs = RecheckTask.objects.filter(status='pending')
    if user is not None:
        qs = qs.filter(user=user)
    if due_only:
        qs = qs.filter(due_at__lte=timezone.now())
    return qs.select_related('user').order_by('due_at')


def complete_recheck(task, user=None, action='completed', note='', ecg_record=None):
    """完成复核任务；同时推进 next_recheck_at，避免 5 分钟内又被补建。"""
    now = timezone.now()
    with transaction.atomic():
        # R2-03 锁序：RiskLevelState -> RecheckTask（全模块统一）
        state = (RiskLevelState.objects.select_for_update()
                 .filter(user=task.user).first())
        task = RecheckTask.objects.select_for_update().get(pk=task.pk)
        if user is not None and task.user_id != user.id:
            raise PermissionError('只能操作本人的复核任务')
        if task.status != 'pending':
            return {'ok': False, 'message': '任务已结束'}
        task.status = 'completed'
        task.completed_at = now
        task.save(update_fields=['status', 'completed_at'])

        config = get_config()
        if state is not None:
            _advance_next_recheck(state, now, config, last_check=task.due_at)

        RecheckEvent.objects.create(
            user=task.user, task=task, ecg_record=ecg_record, action=action,
            level_from=task.level_at_creation,
            level_to=state.level if state else '', note=(note or '')[:200],
        )
    return {'ok': True, 'task_id': task.id, 'completed_at': task.completed_at.isoformat()}


def scan_recheck(now=None, max_reminders=3):
    """每 5 分钟扫描：到点提醒、超时记错过、按 next_recheck_at 补建任务。

    修复点：
    - 补建 / 错过之后都推进 state.next_recheck_at，不会每轮重复补建同一到期时刻；
    - missed 写 RecheckEvent 审计（action='missed'）；
    - 提醒按任务间隔（interval_minutes）分批，而不是 5 分钟内连发 3 次；
    - 宽限期由 interval_minutes 派生（高风险用 medium_min_interval_hours 兜底）。
    """
    now = now or timezone.now()
    config = get_config()
    created = reminded = missed = 0

    due_states = (RiskLevelState.objects.exclude(next_recheck_at=None)
                  .filter(next_recheck_at__lte=now)
                  .select_related('user').order_by('next_recheck_at'))
    for candidate in due_states:
        with transaction.atomic():
            state = RiskLevelState.objects.select_for_update().get(pk=candidate.pk)
            if state.next_recheck_at is None or state.next_recheck_at > now:
                continue
            if RecheckTask.objects.filter(user=state.user, status='pending').exists():
                continue        # 已有待办：由任务自身的 due_at 驱动，不重复补建
            task = _ensure_recheck_task(state.user, state.level, state.next_recheck_at,
                                        grading.channels_for(state.level, config), config)
            if task is None:
                continue        # 当日中风险额度用尽：不推进，等次日再补建
            _advance_next_recheck(state, now, config)
            created += 1

    for candidate in (RecheckTask.objects.filter(status='pending', due_at__lte=now)
                      .select_related('user').order_by('due_at')):
        with transaction.atomic():
            # R2-03 锁序：RiskLevelState -> RecheckTask（与 complete_recheck 一致）
            state = (RiskLevelState.objects.select_for_update()
                     .filter(user=candidate.user).first())
            task = RecheckTask.objects.select_for_update().get(pk=candidate.pk)
            if task.status != 'pending' or task.due_at > now:
                continue
            interval_minutes = int(task.interval_minutes or
                                   (config.get('medium_min_interval_hours', 4) * 60) or 60)
            interval = timedelta(minutes=max(1, interval_minutes))
            if task.attempts < max_reminders and now >= task.due_at + interval * task.attempts:
                task.attempts += 1
                task.save(update_fields=['attempts'])
                RecheckEvent.objects.create(
                    user=task.user, task=task, action='reminded',
                    level_from=task.level_at_creation, level_to=task.level_at_creation,
                    note=f'复核任务到点提醒（第 {task.attempts} 次）',
                )
                reminded += 1
            elif task.attempts >= max_reminders and (now - task.due_at) > interval:
                task.status = 'missed'
                task.save(update_fields=['status'])
                RecheckEvent.objects.create(
                    user=task.user, task=task, action='missed',
                    level_from=task.level_at_creation, level_to=task.level_at_creation,
                    note=f'复核任务超过 {max_reminders} 次提醒仍未完成，标记错过',
                )
                if state is not None:
                    _advance_next_recheck(state, now, config, last_check=task.due_at)
                missed += 1

    return {'created': created, 'reminded': reminded, 'missed': missed,
            'scanned_at': now.isoformat()}


# --------------------------------------------------------------------------
# 设备令牌
# --------------------------------------------------------------------------
def _hash_token(token):
    return hashlib.sha256(token.encode()).hexdigest()


def issue_device_token(user, device_id, scopes=None, expires_at=None):
    """签发设备令牌；已吊销的同一设备必须人工重新绑定，不允许静默复活。"""
    device_id = (device_id or '')[:64]
    existing = DeviceToken.objects.filter(user=user, device_id=device_id).first()
    if existing is not None and existing.revoked_at is not None:
        return {'ok': False, 'device_id': device_id,
                'message': '该设备令牌已被吊销，需管理员确认后重新绑定，不能自动复用'}
    token = secrets.token_urlsafe(32)
    if expires_at is None:
        expires_at = timezone.now() + timedelta(days=DEVICE_TOKEN_TTL_DAYS)
    DeviceToken.objects.update_or_create(
        user=user, device_id=device_id,
        defaults={'token_hash': _hash_token(token),
                  'scopes': scopes or ['ecg:upload'], 'revoked_at': None,
                  'expires_at': expires_at},
    )
    return {'ok': True, 'device_id': device_id, 'token': token,
            'expires_at': expires_at.isoformat(),
            'note': '令牌只显示一次，服务端仅保存 sha256 哈希'}


def revoke_device_token(user, device_id):
    """吊销设备令牌（保留行做审计；再次签发需人工确认）。"""
    updated = DeviceToken.objects.filter(
        user=user, device_id=(device_id or '')[:64], revoked_at__isnull=True,
    ).update(revoked_at=timezone.now())
    return {'ok': bool(updated), 'device_id': device_id, 'revoked': bool(updated)}


def resolve_device_token(token, required_scope=None):
    """校验并解析令牌：未吊销、未过期、用户可用、scopes 覆盖所需权限。

    R2-09：失败原因分状态记日志（不存在 / 已吊销 / 用户停用 / 已过期 /
    scope 不足），不再全部混成一行「无效」，否则线上无法区分是安全问题
    （吊销后复用）还是配置问题（主账号停用）。
    """
    if not token:
        return None
    now = timezone.now()
    row = (DeviceToken.objects.filter(token_hash=_hash_token(token))
           .select_related('user').first())
    if row is None:
        logger.warning('设备令牌无效：未找到该令牌（token 前缀 %s…）', token[:6])
        return None
    if row.revoked_at is not None:
        logger.warning('设备令牌已吊销：device=%s user=%s revoked_at=%s',
                       row.device_id, row.user_id, row.revoked_at.isoformat())
        return None
    if not row.user.is_active:
        logger.warning('设备令牌所属用户已停用：device=%s user=%s',
                       row.device_id, row.user_id)
        return None
    if row.expires_at is not None and row.expires_at <= now:
        logger.warning('设备令牌已过期：device=%s user=%s expires_at=%s',
                       row.device_id, row.user_id, row.expires_at.isoformat())
        return None
    if required_scope and required_scope not in (row.scopes or []):
        logger.warning('设备令牌缺少 scope：需要 %s 实际 %s device=%s',
                       required_scope, row.scopes, row.device_id)
        return None
    DeviceToken.objects.filter(pk=row.pk).update(last_used_at=now)
    return row.user


# --------------------------------------------------------------------------
# 心电记录读取 / 重算（接口层只做薄封装）
# --------------------------------------------------------------------------
def ecg_record_dict(record, include_metrics=False):
    data = {
        'id': record.id, 'device_id': record.device_id, 'source': record.source,
        'sampled_at': record.sampled_at.isoformat(),
        'sample_rate': record.sample_rate, 'duration_s': record.duration_s,
        'lead_count': record.lead_count, 'quality_score': record.quality_score,
        'quality_flags': record.quality_flags, 'status': record.status,
        'conclusion': record.conclusion, 'conclusion_text': record.conclusion_text,
        'af_probability': record.af_probability, 'confidence': record.confidence,
        'heart_rate': record.heart_rate,
        'algorithm_version': record.algorithm_version,
        'is_demo': record.is_demo, 'received_at': record.received_at.isoformat(),
    }
    if include_metrics:
        data['metrics'] = record.metrics or {}
    return data


def waveform_payload(record):
    """解密 + 解压后的波形，供前端画图；仅返回 250 Hz 存储版本。"""
    payload = unpack_waveform(record.waveform)
    return {
        'record_id': record.id,
        'sample_rate': payload.get('sample_rate') or ecg_signal.STORAGE_SAMPLE_RATE,
        'unit': 'mV',
        'samples': payload.get('waveform') or [],
    }


def reanalyze_record(user, record):
    """对已入库波形重新跑一遍质量门控 + 节律分析（阈值/算法升级或首次失败后重试）。"""
    if record.user_id != user.id:
        raise PermissionError('只能重算本人的心电记录')
    payload = unpack_waveform(record.waveform)
    samples = payload.get('waveform') or []
    if not samples:
        return {'ok': False, 'message': '波形数据缺失，无法重算', 'record_id': record.id}
    rules, rules_source = ecg_rules()
    try:
        result = ecg_signal.analyze(
            samples, payload.get('sample_rate') or ecg_signal.STORAGE_SAMPLE_RATE,
            unit='mV', baseline=current_baseline(user, device_id=record.device_id),
            rules=rules, rules_source=rules_source,
        )
    except ecg_signal.SignalValidationError as exc:
        return {'ok': False, 'message': str(exc), 'record_id': record.id}

    quality = result.get('quality') or {}
    hrv = (result.get('metrics') or {}).get('hrv') or {}
    storage = result.get('storage') or {}
    metrics = dict(record.metrics or {})
    metrics.update({
        'hrv': hrv,
        'rhythm_screen': (result.get('metrics') or {}).get('rhythm_screen') or {},
        'morphology': storage.get('morphology') or [],
        'quality_metrics': quality.get('metrics') or {},
        'baseline_comparison': result.get('baseline_comparison') or {},
        'message': result.get('message', ''),
    })
    record.status = result.get('status', 'rejected')
    record.conclusion = result.get('conclusion') or ''
    record.af_probability = result.get('af_probability')
    record.confidence = result.get('confidence')
    record.quality_score = int(quality.get('score') or 0)
    record.quality_flags = quality.get('flags') or []
    record.heart_rate = hrv.get('mean_hr')
    record.metrics = metrics
    record.algorithm_version = result.get('algorithm_version', ecg_signal.ALGORITHM_VERSION)
    record.save()
    return {
        'ok': record.status == 'analyzed',
        'record': ecg_record_dict(record, include_metrics=True),
        'message': result.get('message', ''),
        'model_status': result.get('model_status', 'screening_rule_based'),
        'disclaimer': '筛查提示，不构成诊断；疑似需由医生判读',
    }


# --------------------------------------------------------------------------
# 机构端看板（必须按 ResidentAuthorization 过滤，红线）
# --------------------------------------------------------------------------
def _mask_name(username):
    """统一只保留首字符：三字名也不泄露末字符。"""
    if not username:
        return '匿名'
    return username[0] + '**'


def org_risk_board(user, limit=200):
    membership = getattr(user, 'org_membership', None)
    if membership is None:
        raise PermissionError('仅机构账号可查看看板')
    auth_qs = authorized_residents(membership.org)
    # R2-07：先取全量授权居民（total 用全量）、排序后再截断，避免「按姓名
    # 截断 200 人」把真正的高风险居民挡在看板外。
    auths = list(auth_qs.select_related('resident').order_by('resident__username'))
    total = len(auths)
    ids = [auth.resident_id for auth in auths]

    states = {s.user_id: s for s in RiskLevelState.objects.filter(user_id__in=ids)}
    latest = RiskSnapshot.objects.filter(user_id=OuterRef('pk')).order_by('-assessed_at', '-id')
    residents = {
        row['id']: row for row in
        user.__class__.objects.filter(id__in=ids).annotate(
            unread_alerts=Count('alerts', filter=Q(alerts__is_read=False)),
            latest_p30=Subquery(latest.values('p30')[:1]),
            latest_assessed_at=Subquery(latest.values('assessed_at')[:1]),
        ).values('id', 'username', 'unread_alerts', 'latest_p30', 'latest_assessed_at')
    }

    rows = []
    for resident_id in ids:
        resident = residents.get(resident_id)
        if resident is None:
            continue
        state = states.get(resident_id)
        rows.append({
            'resident_id': resident_id,
            'display_name': _mask_name(resident['username']),
            'level': state.level if state else 'low',
            'level_text': state.level_text if state else '未评估',
            'p30': resident['latest_p30'],
            'assessed_at': (resident['latest_assessed_at'].isoformat()
                            if resident['latest_assessed_at'] else None),
            'next_recheck_at': (state.next_recheck_at.isoformat()
                                if state and state.next_recheck_at else None),
            'reason': (state.reason[:120] if state else ''),
            'unread_alerts': resident['unread_alerts'],
        })
    rows.sort(key=lambda r: (-grading.LEVEL_ORDER.get(r['level'], 0), r['display_name']))
    shown = rows[:limit] if limit and limit > 0 else rows
    return {'org': membership.org.name, 'count': total, 'total': total,
            'shown': len(shown), 'rows': shown,
            'generated_at': timezone.now().isoformat()}


# --------------------------------------------------------------------------
# 当前状态（页面与接口共用）
# --------------------------------------------------------------------------
def current_state(user):
    state = RiskLevelState.objects.filter(user=user).first()
    snapshot = RiskSnapshot.objects.filter(user=user).order_by('-assessed_at', '-id').first()
    task = RecheckTask.objects.filter(user=user, status='pending').order_by('due_at').first()
    baseline = current_baseline(user)
    return {
        'level': state.level if state else 'unassessed',
        'level_text': state.level_text if state else '未评估',
        'set_at': state.set_at.isoformat() if state else None,
        'reason': state.reason if state else '',
        'next_recheck_at': state.next_recheck_at.isoformat() if state and state.next_recheck_at else None,
        'stable_since': (state.stable_since.isoformat()
                         if state and state.stable_since else None),
        'p30': snapshot.p30 if snapshot else None,
        'ci': [snapshot.ci_low, snapshot.ci_high] if snapshot else None,
        'evidence_level': snapshot.evidence_level if snapshot else None,
        'attributions': snapshot.feature_attributions if snapshot else [],
        'model_status': snapshot.model_status if snapshot else None,
        'assessed_at': snapshot.assessed_at.isoformat() if snapshot else None,
        'task': ({'id': task.id, 'due_at': task.due_at.isoformat(),
                  'level': task.level_at_creation, 'channels': task.channels}
                 if task else None),
        'baseline': ({'version': baseline['version'],
                      'created_at': baseline['created_at'].isoformat(),
                      'valid_until': (baseline['valid_until'].isoformat()
                                      if baseline['valid_until'] else None)}
                     if baseline else None),
    }


def risk_history(user, hours=24, limit=96):
    """最近 limit 条（取最新的再按时间升序返回），避免截断掉最新数据。"""
    since = timezone.now() - timedelta(hours=hours)
    rows = list(RiskSnapshot.objects.filter(user=user, assessed_at__gte=since)
                .order_by('-assessed_at', '-id')[:limit])
    rows.reverse()
    return [{'t': row.assessed_at.isoformat(), 'p30': row.p30,
             'ci_low': row.ci_low, 'ci_high': row.ci_high} for row in rows]
