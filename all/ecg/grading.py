# -*- coding: utf-8 -*-
"""三级风险分级、迟滞（防抖）与复核节奏（纯函数，无 Django 依赖）。

规则来源：《技术栈总结-血糖与房颤30分钟预警》第 4 节，阈值全部可配置，
配置载体是 Django 的 RiskConfig 表，缺省值就是本文件的 DEFAULT_CONFIG。
模型概率只是定级输入之一，指南评分与红旗症状可以独立抬升等级。
"""
from __future__ import annotations

from datetime import timedelta

LEVEL_LOW = 'low'
LEVEL_MEDIUM = 'medium'
LEVEL_HIGH = 'high'
LEVEL_ORDER = {LEVEL_LOW: 0, LEVEL_MEDIUM: 1, LEVEL_HIGH: 2}
LEVEL_TEXT = {LEVEL_LOW: '低风险', LEVEL_MEDIUM: '中风险', LEVEL_HIGH: '高风险'}

DEFAULT_CONFIG = {
    'low_interval_days': 7,
    'low_interval_options': [1, 3, 7, 14, 30],
    'medium_per_day': 3,
    'medium_min_interval_hours': 4,
    'medium_times': ['08:00', '13:00', '19:00'],
    'p30_high': 0.30,
    'p30_medium': 0.10,
    'downgrade_residency_hours': 24,
    'escalation_confirmations': 2,
    'max_same_level_days': 14,
    'daily_alert_cap': 3,
    'pierce_dnd_level': LEVEL_HIGH,
    'notify_family_on_high': True,
    'notify_org_on_high': True,
}

RED_FLAGS = {
    'syncope': '晕厥或黑矇',
    'chest_pain': '胸痛',
    'dyspnea_rest': '静息呼吸困难',
    'palpitations_hours': '持续心悸数小时',
    'hypotension_symptomatic': '低血压伴症状',
}

WEAK_EVIDENCE = {
    'irregular_pulse': '心率不规则',
    'nocturnal_desaturation': '夜间血氧下降',
}


def merge_config(overrides=None):
    """把数据库里的配置覆盖到默认值上；类型统一（数字/布尔/列表）。"""
    config = dict(DEFAULT_CONFIG)
    for key, value in (overrides or {}).items():
        if key not in DEFAULT_CONFIG:
            continue
        default = DEFAULT_CONFIG[key]
        try:
            if isinstance(default, bool):
                config[key] = bool(value) if not isinstance(value, str) else value.lower() in ('1', 'true', 'yes', 'on')
            elif isinstance(default, (int, float)) and not isinstance(default, bool):
                config[key] = float(value) if isinstance(default, float) else int(float(value))
            elif isinstance(default, list):
                config[key] = value if isinstance(value, list) else [value]
            else:
                config[key] = value
        except (TypeError, ValueError):
            continue
    return config


def decide_level(assessment=None, red_flags=None, weak_evidence=None,
                 recent_event=False, ecg_conclusion=None, profile=None, config=None):
    """按文档规则给出「建议等级」，不做迟滞（迟滞在 transition 里）。

    assessment: {'p30': float} 或 None
    red_flags: 症状代码列表（RED_FLAGS 的键）
    ecg_conclusion: 'suspected_af' / 'normal' / 'inconclusive' / None
    """
    config = merge_config(config)
    p30 = (assessment or {}).get('p30')
    cha = (profile or {}).get('cha2ds2_va')
    if cha is None:
        from .risk import cha2ds2_va
        cha = cha2ds2_va(profile)
    reasons, rules_fired = [], []

    if ecg_conclusion == 'suspected_af':
        reasons.append('最近一次心电筛查提示疑似房颤，需医生判读')
        rules_fired.append('ecg_suspected_af')
        level = LEVEL_HIGH

    flags = [f for f in (red_flags or []) if f in RED_FLAGS]
    if flags:
        reasons.append('红旗症状：' + '、'.join(RED_FLAGS[f] for f in flags))
        rules_fired.append('red_flag')
        level = LEVEL_HIGH

    p30_high = p30 is not None and p30 >= config['p30_high']
    p30_medium = p30 is not None and p30 >= config['p30_medium']
    if p30_high and (cha >= 2 or recent_event):
        reasons.append(f'p30={p30:.2f}≥{config["p30_high"]:.2f} 且 '
                       + ('CHA2DS2-VA≥2' if cha >= 2 else '近 7 天有疑似事件'))
        rules_fired.append('p30_high_with_clinical_risk')
        level = LEVEL_HIGH

    high_by_rule = bool(rules_fired)
    if not high_by_rule:
        if p30_medium:
            reasons.append(f'p30={p30:.2f} 处于 {config["p30_medium"]:.2f}–{config["p30_high"]:.2f}')
            rules_fired.append('p30_medium')
            level = LEVEL_MEDIUM
        weak = [w for w in (weak_evidence or []) if w in WEAK_EVIDENCE]
        if weak:
            reasons.append('弱证据：' + '、'.join(WEAK_EVIDENCE[w] for w in weak))
            rules_fired.append('weak_evidence')
            level = LEVEL_MEDIUM
        if (cha in (1, 2) and (profile or {}).get('long_diabetes')
                and ((profile or {}).get('poor_glycemia') or (profile or {}).get('high_variability'))):
            reasons.append('CHA2DS2-VA=1–2 且糖尿病病程长 / 血糖控制差')
            rules_fired.append('cha_with_diabetes_burden')
            level = LEVEL_MEDIUM
        if not rules_fired and (p30 is None or p30 < config['p30_medium']) \
                and cha <= 1 and not recent_event:
            reasons.append('p30 低于中风险阈值、无红旗症状、CHA2DS2-VA≤1')
            rules_fired.append('low_default')
            level = LEVEL_LOW

    if 'level' not in locals():
        level = LEVEL_MEDIUM
        reasons.append('证据不足，按中风险保守处理，建议补测')
        rules_fired.append('fallback_medium')
    return {
        'level': level,
        'reasons': reasons,
        'rules_fired': rules_fired,
        'p30': p30,
        'cha2ds2_va': cha,
    }


def channels_for(level, config=None):
    config = merge_config(config)
    if level == LEVEL_HIGH:
        channels = ['inapp', 'sms', 'org']
        if config.get('notify_family_on_high'):
            channels.append('family')
        return channels
    return ['inapp', 'email']


def next_check_at(level, now, config=None, last_check=None):
    """高风险立刻上传（返回 now）；中风险按每日 3 次的最小间隔；低风险按天数。"""
    config = merge_config(config)
    if level == LEVEL_HIGH:
        return now
    if level == LEVEL_MEDIUM:
        min_gap = timedelta(hours=config['medium_min_interval_hours'])
        if last_check is None:
            return now
        return max(now, last_check + min_gap)
    return now + timedelta(days=config['low_interval_days'])


def transition(current, proposed, now, config=None, source='model', ecg_positive=False,
               red_flag=False, stable_since=None, confirm_streak=0):
    """迟滞状态机。

    current: 现有 RiskLevelState 或 None；字段 level/set_at/residency_until/next_recheck_at
    规则：
      - 红旗或 ECG 阳性：直接升级，不需要连续确认；
      - 其他升级：需连续 N 次同向评估（默认 2 次）；
      - 降级：需在低等级方向稳定满 downgrade_residency_hours（默认 24h）；
      - 同等级驻留超过 max_same_level_days（14 天）强制重评（reassess=True）。
    """
    config = merge_config(config)
    proposed = proposed if proposed in LEVEL_ORDER else LEVEL_MEDIUM
    if current is None:
        return {
            'action': 'init', 'level': proposed, 'previous_level': None,
            'residency_until': now + timedelta(hours=config['downgrade_residency_hours']),
            'next_recheck_at': next_check_at(proposed, now, config),
            'reassess': False, 'needs_confirmation': False,
            'note': '首次定级',
        }

    prev = current['level'] if isinstance(current, dict) else current.level
    set_at = current['set_at'] if isinstance(current, dict) else current.set_at
    prev_residency = current.get('residency_until') if isinstance(current, dict) else getattr(current, 'residency_until', None)

    forced = bool(ecg_positive or red_flag)
    if LEVEL_ORDER[proposed] > LEVEL_ORDER[prev]:
        needed = 1 if forced else max(1, int(config['escalation_confirmations']))
        streak = confirm_streak + 1
        if streak >= needed:
            return {
                'action': 'escalate', 'level': proposed, 'previous_level': prev,
                'residency_until': now + timedelta(hours=config['downgrade_residency_hours']),
                'next_recheck_at': next_check_at(proposed, now, config),
                'reassess': False, 'needs_confirmation': False,
                'note': ('红旗症状或心电阳性，直接升级' if forced
                         else f'连续 {streak} 次同向评估，确认升级'),
            }
        return {
            'action': 'hold', 'level': prev, 'previous_level': prev,
            'residency_until': prev_residency,
            'next_recheck_at': next_check_at(prev, now, config),
            'reassess': False, 'needs_confirmation': True,
            'note': f'升级需连续 {needed} 次同向评估，当前第 {streak} 次',
        }

    if LEVEL_ORDER[proposed] < LEVEL_ORDER[prev]:
        baseline = set_at or stable_since or now
        stable = (now - baseline) >= timedelta(hours=config['downgrade_residency_hours'])
        if stable and not forced:
            return {
                'action': 'downgrade', 'level': proposed, 'previous_level': prev,
                'residency_until': now + timedelta(hours=config['downgrade_residency_hours']),
                'next_recheck_at': next_check_at(proposed, now, config),
                'reassess': False, 'needs_confirmation': False,
                'note': f'连续 {config["downgrade_residency_hours"]} 小时稳定后降级',
            }
        return {
            'action': 'hold', 'level': prev, 'previous_level': prev,
            'residency_until': baseline + timedelta(hours=config['downgrade_residency_hours']),
            'next_recheck_at': next_check_at(prev, now, config),
            'reassess': False, 'needs_confirmation': True,
            'note': '降级需先稳定满 24 小时',
        }

    overdue = bool(set_at) and (now - set_at) >= timedelta(days=config['max_same_level_days'])
    return {
        'action': 'reassess' if overdue else 'hold',
        'level': prev, 'previous_level': prev,
        'residency_until': prev_residency,
        'next_recheck_at': next_check_at(prev, now, config),
        'reassess': overdue,
        'needs_confirmation': False,
        'note': (f'同等级已满 {config["max_same_level_days"]} 天，强制重评' if overdue
                 else '维持当前等级'),
    }


def alert_allowed(alerts_today, config=None, level=LEVEL_MEDIUM):
    """每人每日告警上限（默认 3 次）；高风险也不突破上限，但穿透免打扰。"""
    config = merge_config(config)
    return int(alerts_today) < int(config['daily_alert_cap'])


def should_pierce_dnd(level, config=None):
    config = merge_config(config)
    return LEVEL_ORDER.get(level, 0) >= LEVEL_ORDER.get(config.get('pierce_dnd_level', LEVEL_HIGH), 2)
