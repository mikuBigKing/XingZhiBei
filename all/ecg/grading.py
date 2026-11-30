# -*- coding: utf-8 -*-
"""三级风险分级、迟滞（防抖）与复核节奏（纯函数，无 Django 依赖）。

规则来源：《技术栈总结-血糖与房颤30分钟预警》第 4 节，阈值全部可配置，
配置载体是 Django 的 RiskConfig 表，缺省值就是本文件的 DEFAULT_CONFIG。
模型概率只是定级输入之一，指南评分与红旗症状可以独立抬升等级。
"""
from __future__ import annotations

import copy
from datetime import timedelta

LEVEL_LOW = 'low'
LEVEL_MEDIUM = 'medium'
LEVEL_HIGH = 'high'
LEVEL_ORDER = {LEVEL_LOW: 0, LEVEL_MEDIUM: 1, LEVEL_HIGH: 2}
LEVEL_TEXT = {LEVEL_LOW: '低风险', LEVEL_MEDIUM: '中风险', LEVEL_HIGH: '高风险'}

DEFAULT_CONFIG = {
    'low_interval_days': 7,
    'low_interval_options': [1, 3, 7, 14, 30],
    # 已弃用：纯函数层没有「当日已复核次数」状态，无法直接执行每日次数上限；
    # 中风险复核节奏由 medium_min_interval_hours 决定（24 / 间隔 = 每日上限，
    # 例如 4 h → 最多 6 次/日），该键仅保留以兼容已保存的旧配置，不再影响调度。
    'medium_per_day': 3,
    'medium_min_interval_hours': 4,
    'p30_high': 0.30,
    'p30_medium': 0.10,
    # p30 缺失（没有血糖数据、也没有红旗/心电阳性）时的保守等级，不再直接落低风险
    'p30_missing_level': LEVEL_MEDIUM,
    'downgrade_residency_hours': 24,
    'escalation_confirmations': 2,
    'max_same_level_days': 14,
    'daily_alert_cap': 3,
    'pierce_dnd_level': LEVEL_HIGH,
    'notify_sms_on_high': True,
    'notify_family_on_high': True,
    'notify_org_on_high': True,
}

BOOLEAN_KEYS = ('notify_sms_on_high', 'notify_family_on_high', 'notify_org_on_high')
# 仍接受并校验（旧配置可能写入），但不参与调度的键。
DEPRECATED_CONFIG_KEYS = ('medium_per_day',)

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


# --------------------------------------------------------------------------
# 配置合并与校验
# --------------------------------------------------------------------------
def _as_bool(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ('1', 'true', 'yes', 'on'):
            return True
        if text in ('0', 'false', 'no', 'off', ''):
            return False
    raise ValueError('不是布尔值')


def _as_number(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number in (float('inf'), float('-inf')):
        return None
    return number


def validate_config(config):
    """校验合并后的配置，返回错误字符串列表（空列表表示通过）。

    只做语义校验，不抛异常；merge_config(validate=True) 会把结果拼成
    一条 ValueError 抛出，供管理命令 / 接口层直接展示。
    """
    data = config or {}
    errors = []

    def number(key):
        return _as_number(data.get(key))

    def integer(key):
        value = number(key)
        if value is None or not float(value).is_integer():
            return None
        return int(value)

    p_high, p_medium = number('p30_high'), number('p30_medium')
    if p_high is None or not 0.0 < p_high < 1.0:
        errors.append('p30_high 必须是 (0,1) 之间的小数')
    if p_medium is None or not 0.0 < p_medium < 1.0:
        errors.append('p30_medium 必须是 (0,1) 之间的小数')
    if p_high is not None and p_medium is not None and not p_high > p_medium:
        errors.append('p30_high 必须大于 p30_medium（不能相等或倒挂）')

    options = data.get('low_interval_options')
    if not isinstance(options, (list, tuple)) or not options:
        errors.append('low_interval_options 必须是非空列表')
        options = []
    valid_options = []
    for item in options:
        value = _as_number(item)
        if value is not None and float(value).is_integer() and value > 0:
            valid_options.append(int(value))
    low_days = integer('low_interval_days')
    if low_days is None or low_days <= 0:
        errors.append('low_interval_days 必须是大于 0 的整数天')
    elif low_days not in valid_options:
        errors.append('low_interval_days 必须取自 low_interval_options %s' % valid_options)

    medium_per_day = integer('medium_per_day')
    if medium_per_day is None or not 1 <= medium_per_day <= 12:
        errors.append('medium_per_day 必须是 1–12 之间的整数')
    gap = number('medium_min_interval_hours')
    if gap is None or not 1.0 <= gap <= 24.0:
        errors.append('medium_min_interval_hours 必须在 1–24 小时之间')
    residency = number('downgrade_residency_hours')
    if residency is None or not 1.0 <= residency <= 168.0:
        errors.append('downgrade_residency_hours 必须在 1–168 小时之间')
    confirmations = integer('escalation_confirmations')
    if confirmations is None or not 1 <= confirmations <= 10:
        errors.append('escalation_confirmations 必须是 1–10 之间的整数')
    same_level = number('max_same_level_days')
    if same_level is None or not 1.0 <= same_level <= 90.0:
        errors.append('max_same_level_days 必须在 1–90 天之间')
    cap = integer('daily_alert_cap')
    if cap is None or not 1 <= cap <= 20:
        errors.append('daily_alert_cap 必须是 1–20 之间的整数')
    if data.get('pierce_dnd_level') not in LEVEL_ORDER:
        errors.append("pierce_dnd_level 必须是 'low' / 'medium' / 'high'")
    if data.get('p30_missing_level') not in LEVEL_ORDER:
        errors.append("p30_missing_level 必须是 'low' / 'medium' / 'high'")
    for key in BOOLEAN_KEYS:
        if not isinstance(data.get(key), bool):
            errors.append('%s 必须是布尔值（true/false）' % key)
    return errors


def merge_config(config=None, validate=False):
    """把数据库 / 调用方的配置覆盖到默认值上并统一类型。

    - 深拷贝默认值（含 low_interval_options 列表），调用方修改返回值不会污染
      DEFAULT_CONFIG，也不会反向污染传入的配置；
    - 未知键直接忽略，类型转换失败保留默认值；
    - validate=True 时对合并结果做语义校验，不合法抛 ValueError（; 拼接）。
    """
    merged = copy.deepcopy(DEFAULT_CONFIG)
    overrides = config or {}
    if not isinstance(overrides, dict):
        raise ValueError('配置必须是键值对象')
    for key, value in overrides.items():
        if key not in DEFAULT_CONFIG:
            continue
        default = DEFAULT_CONFIG[key]
        try:
            if isinstance(default, bool):
                merged[key] = _as_bool(value)
            elif isinstance(default, (int, float)):
                number = _as_number(value)
                if number is None:
                    continue
                merged[key] = int(number) if isinstance(default, int) else number
            elif isinstance(default, list):
                merged[key] = copy.deepcopy(value if isinstance(value, list) else [value])
            else:
                merged[key] = copy.deepcopy(value)
        except (TypeError, ValueError):
            continue
    errors = validate_config(merged)
    if errors and validate:
        raise ValueError('; '.join(errors))
    return merged


# --------------------------------------------------------------------------
# 定级（无迟滞）
# --------------------------------------------------------------------------
def decide_level(p30=None, cha=None, profile=None, red_flags=None, weak_evidence=None,
                 recent_event=False, config=None, ecg_conclusion=None,
                 evidence_level=None):
    """按文档规则给出「建议等级」，不做迟滞（迟滞在 transition 里）。

    p30: 未来 30 分钟房颤概率；None 表示「无血糖数据」，此时不再默认低风险，
         而是按 p30_missing_level（默认 medium）保守处理。
    evidence_level: p30 的证据强度（strong/weak/insufficient）；insufficient 表示
         模型输入严重缺失、概率不可采信，同样不能落低风险（避免漏警）。
    cha: CHA2DS2-VA 评分；None 时由 profile 计算（旧调用方仍可传 {'p30': x}）。
    red_flags: 症状代码列表（RED_FLAGS 的键）
    ecg_conclusion: 'suspected_af' / 'normal' / 'inconclusive' / None
    """
    if isinstance(p30, dict):          # 兼容旧接口：首个位置参数为 assessment 字典
        p30 = p30.get('p30')
    config = merge_config(config)
    profile = profile or {}
    if cha is None:
        from .risk import cha2ds2_va
        cha = cha2ds2_va(profile)
    reasons, rules_fired = [], []
    level = None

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
        if (cha in (1, 2) and profile.get('long_diabetes')
                and (profile.get('poor_glycemia') or profile.get('high_variability'))):
            reasons.append('CHA2DS2-VA=1–2 且糖尿病病程长 / 血糖控制差')
            rules_fired.append('cha_with_diabetes_burden')
            level = LEVEL_MEDIUM
        insufficient = (evidence_level == 'insufficient')
        if not rules_fired and (p30 is None or insufficient):
            # 无血糖数据 / 证据强度不足时不能落低风险，否则会漏警
            reasons.append('p30 缺失或证据不足（无血糖数据），按中风险保守处理')
            rules_fired.append('p30_missing')
            level = config.get('p30_missing_level', LEVEL_MEDIUM)
        elif not rules_fired and p30 < config['p30_medium'] and cha <= 1 and not recent_event:
            reasons.append('p30 低于中风险阈值、无红旗症状、CHA2DS2-VA≤1')
            rules_fired.append('low_default')
            level = LEVEL_LOW

    if level is None:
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


# --------------------------------------------------------------------------
# 通知渠道 / 复核节奏
# --------------------------------------------------------------------------
def channels_for(level, config=None):
    """高风险渠道按开关下发（inapp 必发）；中/低风险统一 inapp + email。"""
    config = merge_config(config)
    if level == LEVEL_HIGH:
        channels = ['inapp']
        if config.get('notify_sms_on_high', True):
            channels.append('sms')
        if config.get('notify_org_on_high', True):
            channels.append('org')
        if config.get('notify_family_on_high', True):
            channels.append('family')
        return channels
    return ['inapp', 'email']


def next_check_at(level, now, config=None, last_check=None):
    """高风险立刻上传（返回 now）；中风险按最小间隔；低风险按天数。

    medium_per_day 已弃用（见 DEFAULT_CONFIG 注释）：每日复核次数由
    medium_min_interval_hours 间接决定，不再单独读取该键，避免「页面可改、
    调度无感」的假配置。
    """
    config = merge_config(config)
    if level == LEVEL_HIGH:
        return now
    if level == LEVEL_MEDIUM:
        min_gap = timedelta(hours=config['medium_min_interval_hours'])
        if last_check is None:
            # 首次进入中风险立即提醒做第一次检查（契约见 tests/test_risk_flow.py），
            # 4 小时最小间隔只约束之后两次检查之间。
            return now
        return max(now, last_check + min_gap)
    return now + timedelta(days=config['low_interval_days'])


# --------------------------------------------------------------------------
# 迟滞状态机
# --------------------------------------------------------------------------
def transition(current, proposed, now, config=None, source='model', ecg_positive=False,
               red_flag=False, stable_since=None, confirm_streak=0, pending_level=None):
    """迟滞状态机（返回键固定，供 risk_core 与接口层直接落库）。

    current: 现有 RiskLevelState 或 None；读取 level/set_at/residency_until
    规则：
      - 红旗或 ECG 阳性：直接升级，不需要连续确认；
      - 其他升级：需连续 N 次同向评估（默认 2 次），方向由 pending_level 记录，
        方向改变时计数归 1；
      - 降级：必须有显式 stable_since，并自其起稳定满 downgrade_residency_hours
        （默认 24h）；不再回退 set_at，防止「一跳即降」；
      - 同等级：保留入参 stable_since（同级评估不清零稳定计时），驻留超过
        max_same_level_days（14 天）强制重评（reassess=True）。
    """
    config = merge_config(config)
    proposed = proposed if proposed in LEVEL_ORDER else LEVEL_MEDIUM
    hours = config['downgrade_residency_hours']
    streak_value = max(0, int(confirm_streak or 0))
    # 稳定计时只在「同等级」与「降级等待」之间延续，升级会重新计；同级评估
    # 不得把它清零（否则夹一次同级复核就要重新等满 24 h，降级永远推迟）。

    if current is None:
        return {
            'action': 'init', 'level': proposed, 'previous_level': None,
            'residency_until': now + timedelta(hours=hours),
            'next_recheck_at': next_check_at(proposed, now, config),
            'reassess': False, 'needs_confirmation': False,
            'note': '首次定级',
            'confirm_streak': 0, 'pending_level': None, 'stable_since': None,
        }

    if isinstance(current, dict):
        prev = current.get('level')
        set_at = current.get('set_at')
        prev_residency = current.get('residency_until')
    else:
        prev = getattr(current, 'level', None)
        set_at = getattr(current, 'set_at', None)
        prev_residency = getattr(current, 'residency_until', None)
    prev = prev if prev in LEVEL_ORDER else LEVEL_MEDIUM
    forced = bool(ecg_positive or red_flag)

    # ---- 升级 ----
    if LEVEL_ORDER[proposed] > LEVEL_ORDER[prev]:
        needed = 1 if forced else max(1, int(config['escalation_confirmations']))
        if pending_level is None:
            # 兼容旧调用方：没有 pending_level 时无法判断方向是否改变，按同向累计
            streak = streak_value + 1
        elif pending_level == proposed:
            streak = streak_value + 1
        else:
            streak = 1
        if streak >= needed:
            return {
                'action': 'escalate', 'level': proposed, 'previous_level': prev,
                'residency_until': now + timedelta(hours=hours),
                'next_recheck_at': next_check_at(proposed, now, config),
                'reassess': False, 'needs_confirmation': False,
                'note': ('红旗症状或心电阳性，直接升级' if forced
                         else f'连续 {streak} 次同向评估，确认升级'),
                'confirm_streak': 0, 'pending_level': None, 'stable_since': None,
            }
        return {
            'action': 'hold', 'level': prev, 'previous_level': prev,
            'residency_until': prev_residency,
            'next_recheck_at': next_check_at(prev, now, config),
            'reassess': False, 'needs_confirmation': True,
            'note': f'升级需连续 {needed} 次同向评估，当前第 {streak} 次',
            'confirm_streak': streak, 'pending_level': proposed, 'stable_since': None,
        }

    # ---- 降级 ----
    if LEVEL_ORDER[proposed] < LEVEL_ORDER[prev]:
        # 降级只认显式 stable_since：绝不能因为「当前等级的 residency_until 已过」
        # 就回退到 set_at，否则一次低风险评估就能立即降级，24 h 稳定期失去意义。
        start = stable_since
        if start is None:
            return {
                'action': 'hold', 'level': prev, 'previous_level': prev,
                'residency_until': prev_residency,
                'next_recheck_at': next_check_at(prev, now, config),
                'reassess': False, 'needs_confirmation': True,
                'note': '降级需先稳定满 %g 小时，已记录稳定起点' % hours,
                'confirm_streak': streak_value, 'pending_level': proposed,
                'stable_since': now,
            }
        deadline = start + timedelta(hours=hours)
        if not forced and now >= deadline:
            return {
                'action': 'downgrade', 'level': proposed, 'previous_level': prev,
                'residency_until': now + timedelta(hours=hours),
                'next_recheck_at': next_check_at(proposed, now, config),
                'reassess': False, 'needs_confirmation': False,
                'note': f'连续 {hours:g} 小时稳定后降级',
                'confirm_streak': 0, 'pending_level': None, 'stable_since': None,
            }
        return {
            'action': 'hold', 'level': prev, 'previous_level': prev,
            'residency_until': deadline,
            'next_recheck_at': next_check_at(prev, now, config),
            'reassess': False, 'needs_confirmation': True,
            'note': ('降级方向与红旗 / 心电阳性冲突，维持原等级' if forced
                     else '降级需先稳定满 %g 小时' % hours),
            'confirm_streak': streak_value, 'pending_level': proposed,
            'stable_since': start,
        }

    # ---- 同等级 ----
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
        # 同级评估保留稳定起点：降级等待不能因为一次同级复核而清零
        'confirm_streak': 0, 'pending_level': None, 'stable_since': stable_since,
    }


# --------------------------------------------------------------------------
# 告警上限 / 免打扰
# --------------------------------------------------------------------------
def alert_allowed(alerts_today, config=None, level=LEVEL_MEDIUM):
    """每人每日告警上限（默认 3 次）；高风险也不突破上限，只影响是否穿透免打扰。"""
    config = merge_config(config)
    level = level if level in LEVEL_ORDER else LEVEL_MEDIUM
    used = int(alerts_today or 0)
    cap = int(config['daily_alert_cap'])
    # 低风险告警只占当日额度的一半（向上取整），避免低风险提示挤占高风险额度
    if level == LEVEL_LOW:
        cap = max(1, (cap + 1) // 2)
    return used < cap


def should_pierce_dnd(level, config=None):
    config = merge_config(config)
    return LEVEL_ORDER.get(level, 0) >= LEVEL_ORDER.get(config.get('pierce_dnd_level', LEVEL_HIGH), 2)
