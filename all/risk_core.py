# -*- coding: utf-8 -*-
"""30 分钟房颤风险业务主干（Django 侧共享层）。

职责边界：
    - 纯算法在 all/ecg/（signal / risk / grading），本模块只做「数据库 + 事务 +
      告警 + 复核任务」的编排，供 Django 页面（core/risk_views.py）与
      FastAPI 推理服务（yc/glucose_prediction_system/backend/main.py）共用。
    - 状态全部落库：等级、复核任务、配置、快照都在数据库里，进程重启/多 worker
      结果一致（沿用 health_core 的架构约束）。
    - 合规：只输出「筛查提示 / 疑似 / 建议复核或就医」，不输出诊断结论。

单位约定：
    - 血糖在库内是 mg/dL（与 GlucoseSample / health_core 一致），进入风险模型前
      统一除以 18 换算成 mmol/L。
    - 波形幅值统一 mV，入库前重采样到 250 Hz。
"""
from __future__ import annotations

import hashlib
import json
import secrets
import zlib
from datetime import timedelta
from pathlib import Path

from django.db import transaction
from django.utils import timezone

import health_core as hc
from diagnosis.encrypted_fields import decrypt_bytes, encrypt_bytes
from diagnosis.models import (
    Alert, DeviceToken, EcgBaseline, EcgRecord, GlucoseSample, RecheckEvent,
    RecheckTask, RiskConfig, RiskLevelState, RiskProfile, RiskSnapshot,
    authorized_residents,
)
from ecg import grading
from ecg import risk as risk_engine
from ecg import signal as ecg_signal

BASE_DIR = Path(__file__).resolve().parent
MODELS_DIR = BASE_DIR / 'models'
MAX_WAVEFORM_SAMPLES = 120 * 1000      # 120 s × 1000 Hz 的硬上限，先于解析拒绝
SNAPSHOT_MIN_GAP = timedelta(minutes=15)   # 文档建议：5 分钟滚动、15 分钟落库
BASELINE_KEEP_VERSIONS = 5
BASELINE_VALID_DAYS = 90
MG_PER_MMOL = 18.0


# --------------------------------------------------------------------------
# 配置：RiskConfig 是唯一载体，缺省值来自 ecg.grading.DEFAULT_CONFIG
# --------------------------------------------------------------------------
def get_config(refresh=False):
    if refresh:
        return _load_config()
    cached = getattr(get_config, '_cache', None)
    if cached is None:
        cached = _load_config()
    return cached


def _load_config():
    overrides = {}
    try:
        for row in RiskConfig.objects.filter(scope='global'):
            overrides[row.key] = row.value
    except Exception:      # 迁移未执行时也要能用默认值启动
        overrides = {}
    config = grading.merge_config(overrides)
    get_config._cache = config
    return config


def update_config(values, user=None):
    """写入风险配置（只接受 DEFAULT_CONFIG 里存在的键），返回合并后的完整配置。"""
    if not isinstance(values, dict):
        raise ValueError('配置必须是键值对象')
    applied, rejected = {}, []
    for key, value in values.items():
        if key not in grading.DEFAULT_CONFIG:
            rejected.append(key)
            continue
        RiskConfig.objects.update_or_create(
            key=key, defaults={'value': value, 'scope': 'global', 'updated_by': user},
        )
        applied[key] = value
    config = _load_config()
    return {'applied': applied, 'rejected': rejected, 'config': config}


def risk_model():
    return risk_engine.load_model(MODELS_DIR / 'risk30_logistic.json')


def ecg_rules():
    return ecg_signal.load_rules(MODELS_DIR / 'ecg_quality_rules.json')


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
    except (zlib.error, ValueError, UnicodeDecodeError):
        return {}


# --------------------------------------------------------------------------
# 个人基线
# --------------------------------------------------------------------------
def current_baseline(user):
    row = (EcgBaseline.objects.filter(user=user, is_current=True)
           .order_by('-version').first())
    if row is None:
        return None
    if row.valid_until and row.valid_until < timezone.localdate():
        return None      # 超过 90 天需重测，视为没有可用基线
    payload = unpack_waveform(row.template)
    return {
        'version': row.version,
        'created_at': row.created_at,
        'mean_hr': row.mean_hr,
        'rr_cv': row.rr_cv,
        'rmssd_ms': row.rmssd_ms,
        'morphology': payload.get('morphology') or [],
    }


def set_baseline(user, record):
    """用一条「质量合格 + 判未见异常」的记录建立新基线（版本自增，保留 5 版）。"""
    if record.user_id != user.id:
        raise PermissionError('只能使用本人的心电记录建立基线')
    if record.status != 'analyzed' or record.conclusion != 'normal' or record.quality_score < 60:
        return {'ok': False, 'message': '仅质量合格且未见明显节律异常的记录可设为基线'}

    hrv = (record.metrics or {}).get('hrv') or {}
    morphology = (record.metrics or {}).get('morphology') or []
    with transaction.atomic():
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
    return {'ok': True, 'baseline': {'version': baseline.version,
                                     'rr_cv': baseline.rr_cv,
                                     'mean_hr': baseline.mean_hr,
                                     'valid_until': baseline.valid_until.isoformat()}}


# --------------------------------------------------------------------------
# 风险快照
# --------------------------------------------------------------------------
def _should_persist(user, now, source):
    if source != 'auto':
        return True
    last = RiskSnapshot.objects.filter(user=user).order_by('-assessed_at').first()
    return last is None or (now - last.assessed_at) >= SNAPSHOT_MIN_GAP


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
                  config=config, recent_event=recent)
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


def _create_risk_alert(user, level, title, message, pierce=False, config=None):
    config = config or get_config()
    if not grading.alert_allowed(_today_alert_count(user), config, level):
        return None
    settings = hc.get_alert_settings(user)
    in_dnd = settings.in_dnd()
    if in_dnd and not pierce:
        email_sent, email_note = False, 'dnd'
    else:
        # 复用 health_core 的唯一邮件出口：console backend 不会被记成已发送
        email_sent, email_note = hc._send_alert_email(user, title, message, settings)
    return Alert.objects.create(
        user=user, category='af_risk',
        level='HIGH' if level == grading.LEVEL_HIGH else ('MEDIUM' if level == grading.LEVEL_MEDIUM else 'LOW'),
        title=title, message=message, email_sent=email_sent, email_note=email_note,
    )


def _ensure_recheck_task(user, level, due_at, channels, config):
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


def _state_level(state):
    if state is None:
        return grading.LEVEL_LOW
    return state.level


def grade(user, computed, red_flags=None, weak_evidence=None, ecg_conclusion=None,
          source='model', profile=None, config=None, recent_event=False):
    """按文档规则定级并落库（含迟滞、告警上限、复核任务）。"""
    now = timezone.now()
    config = config or get_config()
    profile = profile or profile_dict(user)
    state, _ = RiskLevelState.objects.get_or_create(user=user)
    fresh = (state.source == 'init' and state.next_recheck_at is None)

    proposed = grading.decide_level(
        {'p30': computed.get('p30') if computed else None},
        red_flags=red_flags, weak_evidence=weak_evidence, recent_event=recent_event,
        ecg_conclusion=ecg_conclusion, profile=profile, config=config,
    )
    current = None if fresh else {
        'level': state.level, 'set_at': state.set_at,
        'residency_until': state.residency_until,
    }
    decision = grading.transition(
        current, proposed['level'], now, config=config,
        source=source, ecg_positive=(ecg_conclusion == 'suspected_af'),
        red_flag=bool(red_flags), confirm_streak=state.confirm_streak,
    )
    reason = '；'.join(proposed['reasons'])

    with transaction.atomic():
        if decision['action'] in ('init', 'escalate', 'downgrade', 'reassess'):
            state.level = decision['level']
            state.set_at = now
            state.reason = reason
            state.source = source
            state.residency_until = decision['residency_until']
            state.next_recheck_at = decision['next_recheck_at']
            state.pending_level = ''
            state.confirm_streak = 0
            state.save()
            channels = grading.channels_for(decision['level'], config)
            task = _ensure_recheck_task(user, decision['level'], decision['next_recheck_at'],
                                        channels, config)
            if decision['action'] in ('escalate', 'init') and decision['level'] == grading.LEVEL_HIGH:
                RecheckEvent.objects.create(
                    user=user, task=task, level_from=decision['previous_level'] or '',
                    level_to=decision['level'], action='escalated', note=reason[:200],
                )
        else:
            # 维持原等级：记录待确认方向，供下一次评估累计
            if decision.get('needs_confirmation'):
                state.confirm_streak = state.confirm_streak + 1
                state.pending_level = proposed['level']
            else:
                state.confirm_streak = 0
                state.pending_level = ''
            state.next_recheck_at = decision['next_recheck_at']
            state.save()
            task = None
            if decision.get('reassess'):
                RecheckEvent.objects.create(
                    user=user, task=None, level_from=state.level, level_to=state.level,
                    action='reminded', note='同等级停留超过上限，已触发强制重评',
                )

        alert = None
        if decision['action'] in ('init', 'escalate') and decision['level'] == grading.LEVEL_HIGH:
            pierce = grading.should_pierce_dnd(grading.LEVEL_HIGH, config)
            alert = _create_risk_alert(
                user, grading.LEVEL_HIGH,
                '房颤风险筛查提示：高风险',
                f'系统筛查为高风险：{reason}。请立即上传心电并尽快就医复核；'
                '本提示为筛查结果，不构成诊断。',
                pierce=pierce, config=config,
            )

    return {
        'level': decision['level'],
        'level_text': grading.LEVEL_TEXT.get(decision['level'], decision['level']),
        'previous_level': decision['previous_level'],
        'action': decision['action'],
        'reasons': proposed['reasons'],
        'rules_fired': proposed['rules_fired'],
        'note': decision['note'],
        'next_recheck_at': decision['next_recheck_at'].isoformat(),
        'task_id': task.id if task else None,
        'channels': grading.channels_for(decision['level'], config),
        'alert_id': alert.id if alert else None,
    }


# --------------------------------------------------------------------------
# 心电上传与推理
# --------------------------------------------------------------------------
def ingest_ecg(user, samples, sample_rate, unit='mV', device_id='', sampled_at=None,
               source='manual', duration_s=None, lead_count=1, notes=''):
    """质量门控 -> 推理 -> 基线比对 -> 等级更新 -> 复核任务闭环，返回结果字典。"""
    if isinstance(samples, (list, tuple)) and len(samples) > MAX_WAVEFORM_SAMPLES:
        return {'ok': False, 'message': f'波形样本数超过上限 {MAX_WAVEFORM_SAMPLES}，请重测',
                'status': 'rejected', 'record_id': None}
    sampled_at = sampled_at or timezone.now()
    rules, rules_source = ecg_rules()
    baseline = current_baseline(user)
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

    baseline_note = None
    if baseline is None and record.conclusion == 'normal' and record.quality_score >= 60:
        created = set_baseline(user, record)
        baseline_note = created

    # 先记下上传前的待复核任务：grade() 会取消旧任务并新建升级后的任务，
    # 这次上传只应闭环「上传前」的那一条，不能把新建的高风险任务立刻完成。
    previous_pending = RecheckTask.objects.filter(user=user, status='pending').first()
    payload['level'] = grade(
        user, {'p30': None}, ecg_conclusion=record.conclusion, source='ecg',
    )
    payload['baseline'] = baseline_note

    if previous_pending:
        previous_pending.status = 'completed'
        previous_pending.completed_at = timezone.now()
        previous_pending.save(update_fields=['status', 'completed_at'])
        RecheckEvent.objects.create(
            user=user, task=previous_pending, ecg_record=record, action='uploaded',
            level_from=previous_pending.level_at_creation, level_to=payload['level']['level'],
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
    if user is not None and task.user_id != user.id:
        raise PermissionError('只能操作本人的复核任务')
    if task.status != 'pending':
        return {'ok': False, 'message': '任务已结束'}
    task.status = 'completed'
    task.completed_at = timezone.now()
    task.save(update_fields=['status', 'completed_at'])
    state = RiskLevelState.objects.filter(user=task.user).first()
    RecheckEvent.objects.create(
        user=task.user, task=task, ecg_record=ecg_record, action=action,
        level_from=task.level_at_creation,
        level_to=state.level if state else '', note=(note or '')[:200],
    )
    return {'ok': True, 'task_id': task.id, 'completed_at': task.completed_at.isoformat()}


def scan_recheck(now=None, max_reminders=3):
    """每 5 分钟扫描：到点提醒、超时记错过、按 next_recheck_at 补建任务。"""
    now = now or timezone.now()
    config = get_config()
    created = reminded = missed = 0
    states = RiskLevelState.objects.exclude(next_recheck_at=None).select_related('user')
    for state in states:
        if state.next_recheck_at <= now and not RecheckTask.objects.filter(
                user=state.user, status='pending').exists():
            _ensure_recheck_task(state.user, state.level, state.next_recheck_at,
                                 grading.channels_for(state.level, config), config)
            created += 1
    for task in RecheckTask.objects.filter(status='pending', due_at__lte=now).select_related('user'):
        overdue = now - task.due_at
        grace = timedelta(hours=config['medium_min_interval_hours'])
        if task.attempts < max_reminders:
            task.attempts += 1
            task.save(update_fields=['attempts'])
            RecheckEvent.objects.create(
                user=task.user, task=task, action='reminded',
                level_from=task.level_at_creation, level_to=task.level_at_creation,
                note=f'复核任务到点提醒（第 {task.attempts} 次）',
            )
            reminded += 1
        elif overdue > grace:
            task.status = 'missed'
            task.save(update_fields=['status'])
            missed += 1
    return {'created': created, 'reminded': reminded, 'missed': missed,
            'scanned_at': now.isoformat()}


# --------------------------------------------------------------------------
# 设备令牌
# --------------------------------------------------------------------------
def _hash_token(token):
    return hashlib.sha256(token.encode()).hexdigest()


def issue_device_token(user, device_id, scopes=None):
    token = secrets.token_urlsafe(32)
    DeviceToken.objects.update_or_create(
        user=user, device_id=device_id[:64],
        defaults={'token_hash': _hash_token(token),
                  'scopes': scopes or ['ecg:upload'], 'revoked_at': None},
    )
    return {'device_id': device_id[:64], 'token': token,
            'note': '令牌只显示一次，服务端仅保存 sha256 哈希'}


def resolve_device_token(token):
    if not token:
        return None
    row = (DeviceToken.objects.filter(token_hash=_hash_token(token), revoked_at__isnull=True)
           .select_related('user').first())
    if row is None:
        return None
    DeviceToken.objects.filter(pk=row.pk).update(last_used_at=timezone.now())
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
            unit='mV', baseline=current_baseline(user), rules=rules,
            rules_source=rules_source,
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
    if not username:
        return '匿名'
    return username[0] + '**' if len(username) <= 2 else username[0] + '**' + username[-1:]


def org_risk_board(user, limit=200):
    membership = getattr(user, 'org_membership', None)
    if membership is None:
        raise PermissionError('仅机构账号可查看看板')
    auths = list(authorized_residents(membership.org)[:limit])
    ids = [auth.resident_id for auth in auths]
    states = {s.user_id: s for s in RiskLevelState.objects.filter(user_id__in=ids)}
    latest = {}
    for snapshot in (RiskSnapshot.objects.filter(user_id__in=ids)
                     .order_by('-assessed_at')[:limit * 3]):
        latest.setdefault(snapshot.user_id, snapshot)
    rows = []
    for auth in auths:
        resident = auth.resident
        state = states.get(resident.id)
        snapshot = latest.get(resident.id)
        rows.append({
            'resident_id': resident.id,
            'display_name': _mask_name(resident.username),
            'level': state.level if state else 'low',
            'level_text': state.level_text if state else '未评估',
            'p30': snapshot.p30 if snapshot else None,
            'assessed_at': snapshot.assessed_at.isoformat() if snapshot else None,
            'next_recheck_at': state.next_recheck_at.isoformat() if state and state.next_recheck_at else None,
            'reason': (state.reason[:120] if state else ''),
            'unread_alerts': Alert.objects.filter(user=resident, is_read=False).count(),
        })
    rows.sort(key=lambda r: (-grading.LEVEL_ORDER.get(r['level'], 0), r['display_name']))
    return {'org': membership.org.name, 'count': len(rows), 'rows': rows,
            'generated_at': timezone.now().isoformat()}


# --------------------------------------------------------------------------
# 当前状态（页面与接口共用）
# --------------------------------------------------------------------------
def current_state(user):
    state = RiskLevelState.objects.filter(user=user).first()
    snapshot = RiskSnapshot.objects.filter(user=user).order_by('-assessed_at').first()
    task = RecheckTask.objects.filter(user=user, status='pending').order_by('due_at').first()
    return {
        'level': state.level if state else 'unassessed',
        'level_text': state.level_text if state else '未评估',
        'set_at': state.set_at.isoformat() if state else None,
        'reason': state.reason if state else '',
        'next_recheck_at': state.next_recheck_at.isoformat() if state and state.next_recheck_at else None,
        'p30': snapshot.p30 if snapshot else None,
        'ci': [snapshot.ci_low, snapshot.ci_high] if snapshot else None,
        'evidence_level': snapshot.evidence_level if snapshot else None,
        'attributions': snapshot.feature_attributions if snapshot else [],
        'model_status': snapshot.model_status if snapshot else None,
        'assessed_at': snapshot.assessed_at.isoformat() if snapshot else None,
        'task': ({'id': task.id, 'due_at': task.due_at.isoformat(),
                  'level': task.level_at_creation, 'channels': task.channels}
                 if task else None),
        'baseline': (lambda b: {'version': b['version'],
                                'created_at': b['created_at'].isoformat(),
                                'valid_until': (b['created_at'].date() +
                                                timedelta(days=BASELINE_VALID_DAYS)).isoformat()}
                     if b else None)(current_baseline(user)),
    }


def risk_history(user, hours=24, limit=96):
    since = timezone.now() - timedelta(hours=hours)
    rows = (RiskSnapshot.objects.filter(user=user, assessed_at__gte=since)
            .order_by('assessed_at')[:limit])
    return [{'t': row.assessed_at.isoformat(), 'p30': row.p30,
             'ci_low': row.ci_low, 'ci_high': row.ci_high} for row in rows]
