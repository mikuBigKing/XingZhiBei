# -*- coding: utf-8 -*-
"""未来 30 分钟房颤概率 p30 的基线模型（先验 Logistic，未校准）。

p30 定义（与文档一致）：
    P(未来 30 分钟内 ECG 确认房颤 | 截至 t 的血糖 + 心率上下文 + 个人基线)

诚实性约束（重要）：
- 本仓库没有任何真实的「血糖 + ECG 标签」训练数据，因此这里给出的是
  **文献方向先验 + 可解释权重** 的基线 Logistic，模型文件标注
  "trained": false / "status": "prior_uncalibrated"；接口与界面必须显示
  model_status，不得宣称模型已训练或已校准。
- 权重、截距、特征缩放全部放在 all/models/risk30_logistic.json（manifest 登记），
  换模型只改 JSON，不改代码；文件缺失时使用本文件 DEFAULT_MODEL。
- 训练/评估脚本的接入点：训练产出同格式 JSON 后把 trained 改为 true，
  并在 manifest 更新 sha256 与体积（仓库红线：换权重必须同步 manifest）。
"""
from __future__ import annotations

import json
import math
import os
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

MODEL_VERSION = 'risk30-prior-logistic-2026.11-v1'

# 特征顺序即接口契约：新增特征只能追加，不能改变已有顺序。
FEATURE_ORDER = [
    'hypo_count_24h', 'glucose_cv', 'tir_24h', 'glucose_mean_30',
    'glucose_drop_flag', 'night_flag', 'heart_rate', 'rmssd_deficit',
    'age', 'diabetes_years', 'hba1c', 'cha2ds2_va', 'osa', 'bmi',
    'recent_event_7d', 'ecg_irregularity',
]

FEATURE_LABELS = {
    'hypo_count_24h': '24 小时低血糖次数',
    'glucose_cv': '血糖变异系数',
    'tir_24h': '24 小时目标范围内时间（TIR）',
    'glucose_mean_30': '近 30 分钟平均血糖',
    'glucose_drop_flag': '近期处于血糖下降段',
    'night_flag': '当前处于夜间时段',
    'heart_rate': '静息心率',
    'rmssd_deficit': '心率变异性低于个人基线',
    'age': '年龄',
    'diabetes_years': '糖尿病病程',
    'hba1c': 'HbA1c',
    'cha2ds2_va': 'CHA2DS2-VA 评分',
    'osa': '阻塞性睡眠呼吸暂停',
    'bmi': 'BMI',
    'recent_event_7d': '近 7 天疑似房颤事件',
    'ecg_irregularity': '最近一次心电节律不规整程度',
}

DEFAULT_MODEL = {
    'schema_version': 1,
    'version': MODEL_VERSION,
    'window_minutes': 30,
    'trained': False,
    'status': 'prior_uncalibrated',
    'note': ('文献方向先验 + 可解释权重；未使用真实标签训练，概率仅作筛查排序依据，'
             '不得对外宣称已校准或已训练。替换为训练产出的同结构 JSON 并更新 '
             'manifest.json 后 trained 才可为 true。'),
    'intercept': -4.20,
    'weights': {
        'hypo_count_24h': 0.45,
        'glucose_cv': 1.20,
        'tir_24h': -1.00,
        'glucose_mean_30': 0.15,
        'glucose_drop_flag': 0.30,
        'night_flag': 0.35,
        'heart_rate': 0.02,
        'rmssd_deficit': 0.80,
        'age': 0.03,
        'diabetes_years': 0.02,
        'hba1c': 0.15,
        'cha2ds2_va': 0.55,
        'osa': 0.40,
        'bmi': 0.05,
        'recent_event_7d': 1.60,
        'ecg_irregularity': 2.20,
    },
    # 特征参照点与缩放：贡献 = w * (x - reference) / scale，保证权重可解释
    'reference': {
        'hypo_count_24h': 0.0, 'glucose_cv': 0.30, 'tir_24h': 0.70,
        'glucose_mean_30': 7.8, 'glucose_drop_flag': 0.0, 'night_flag': 0.0,
        'heart_rate': 70.0, 'rmssd_deficit': 0.0, 'age': 60.0,
        'diabetes_years': 5.0, 'hba1c': 7.0, 'cha2ds2_va': 0.0,
        'osa': 0.0, 'bmi': 24.0, 'recent_event_7d': 0.0, 'ecg_irregularity': 0.0,
    },
    'scale': {
        'hypo_count_24h': 1.0, 'glucose_cv': 0.10, 'tir_24h': 0.20,
        'glucose_mean_30': 3.0, 'glucose_drop_flag': 1.0, 'night_flag': 1.0,
        'heart_rate': 10.0, 'rmssd_deficit': 0.30, 'age': 10.0,
        'diabetes_years': 5.0, 'hba1c': 1.0, 'cha2ds2_va': 1.0,
        'osa': 1.0, 'bmi': 3.0, 'recent_event_7d': 1.0, 'ecg_irregularity': 1.0,
    },
    'uncertainty': {'base_se_logit': 0.35, 'missing_data_se_logit': 0.60},
}


def _deep_merge(base, override):
    """递归合并：override 里缺的子键保留 base 的默认值。"""
    merged = dict(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def load_model(path=None):
    """读取模型 JSON；缺失/损坏时回落到先验模型（降级不崩溃）。

    用递归合并而不是 dict.update：模型文件若只写了 intercept/weights 的一部分，
    浅覆盖会把 DEFAULT_MODEL 的 reference/scale/uncertainty 子键整体替换掉，
    缺项在 compute_p30 里会静默按 0 参考/1 缩放计算，权重含义被悄悄改变。
    """
    model = json.loads(json.dumps(DEFAULT_MODEL))
    source = 'builtin'
    if path is not None:
        candidate = Path(path)
        if candidate.exists():
            try:
                with candidate.open(encoding='utf-8') as fh:
                    loaded = json.load(fh)
                if isinstance(loaded, dict) and loaded.get('schema_version'):
                    model = _deep_merge(model, loaded)
                    source = str(candidate)
            except (ValueError, OSError):
                source = 'builtin (model file unreadable)'
    return model, source


def has_trained_weights(model):
    return bool(model.get('trained')) and model.get('status') not in (None, 'prior_uncalibrated', 'placeholder')


# --------------------------------------------------------------------------
# 血糖特征
# --------------------------------------------------------------------------
def _parse_ts(value):
    """接受 epoch 秒/毫秒、datetime、ISO 字符串；解析失败返回 None。"""
    if value is None:
        return None
    if hasattr(value, 'timestamp'):
        return float(value.timestamp())
    if isinstance(value, (int, float)):
        v = float(value)
        return v / 1000.0 if v > 1e11 else v
    try:
        from datetime import datetime
        return datetime.fromisoformat(str(value).replace('Z', '+00:00')).timestamp()
    except (ValueError, TypeError):
        return None


def glucose_features(samples, now=None, window_hours=24):
    """从 [(时间, 血糖 mmol/L)] 提取文档要求的血糖特征。

    样本少于 3 个时返回 available=False（证据等级会降为「不足」）。
    """
    parsed = []
    for item in samples or []:
        if isinstance(item, dict):
            ts_raw, val = item.get('t', item.get('time')), item.get('v', item.get('value'))
        elif isinstance(item, (list, tuple)) and len(item) >= 2:
            ts_raw, val = item[0], item[1]
        else:
            continue
        ts = _parse_ts(ts_raw)
        try:
            value = float(val)
        except (TypeError, ValueError):
            continue
        if ts is None or not math.isfinite(value):
            continue
        parsed.append((ts, value))
    parsed.sort(key=lambda p: p[0])
    # now=None 时不能拿「最后一个样本时间」冒充现在：这样陈旧数据会被当成实时
    # 证据，夜间标记也会算在错误的时间点上。缺省用真实当前时间。
    if now is None:
        import time as _time
        now = _time.time()
    now = float(now)
    # 只取到 now 为止：未来时间戳（设备时钟漂移/脏数据）不能计入均值
    within = [(t, v) for t, v in parsed if now - window_hours * 3600 <= t <= now]
    values = [v for _, v in within]
    result = {
        'available': len(values) >= 3, 'count': len(values),
        'mean_30': None, 'mean_60': None, 'mean_180': None,
        'slope_30': None, 'accel': None, 'cv': None, 'drop_flag': 0,
        'tir': None, 'hypo_count': 0, 'night_flag': 0,
        'completeness': 0.0,
    }
    if len(values) < 3:
        return result

    def window_mean(minutes):
        lo = now - minutes * 60
        vals = [v for t, v in within if t >= lo]
        return round(sum(vals) / len(vals), 3) if vals else None

    result['mean_30'] = window_mean(30)
    result['mean_60'] = window_mean(60)
    result['mean_180'] = window_mean(180)

    def slope(minutes):
        lo = now - minutes * 60
        pts = [(t, v) for t, v in within if t >= lo]
        if len(pts) < 2:
            return None
        t0 = pts[0][0]
        xs = [(t - t0) / 60.0 for t, _ in pts]
        ys = [v for _, v in pts]
        n = len(xs)
        mx, my = sum(xs) / n, sum(ys) / n
        denom = sum((x - mx) ** 2 for x in xs)
        if denom <= 0:
            return None
        return round(sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / denom, 4)

    result['slope_30'] = slope(30)
    earlier_slope = slope(60)
    if result['slope_30'] is not None and earlier_slope is not None:
        result['accel'] = round(result['slope_30'] - earlier_slope, 4)
    mean = sum(values) / len(values)
    sd = math.sqrt(sum((v - mean) ** 2 for v in values) / (len(values) - 1)) if len(values) > 1 else 0.0
    result['cv'] = round(sd / mean, 4) if mean else None
    result['drop_flag'] = 1 if (result['slope_30'] is not None and result['slope_30'] <= -0.06) else 0
    result['tir'] = round(sum(1 for v in values if 3.9 <= v <= 10.0) / len(values), 3)
    # 低血糖「事件」而不是样本点：一次持续低血糖按 30 分钟内连续样本合并为 1 次，
    # 否则采样越密次数越多，模型权重被采样频率而不是病情驱动。
    result['hypo_count'] = _count_hypo_events(within)
    result['night_flag'] = 1 if _is_night(now) else 0
    # 24 小时按 5 分钟桶应有 288 个点；12 个点视为「足够」，超出按 1 计
    result['completeness'] = round(min(1.0, len(values) / 12.0), 3)
    return result


def _count_hypo_events(points, threshold=3.9, gap_seconds=1800):
    """把 <threshold mmol/L 的连续样本段合并成一次低血糖事件。

    段内相邻样本间隔 <= gap_seconds（30 分钟）视为同一次事件；中间夹着一次
    正常读数则结束当前事件。
    """
    events = 0
    last_low_ts = None
    for ts, value in points:
        if value >= threshold:
            last_low_ts = None
            continue
        if last_low_ts is None or ts - last_low_ts > gap_seconds:
            events += 1
        last_low_ts = ts
    return events


def _project_timezone():
    """项目时区：优先 Django settings.TIME_ZONE，无 Django 时回退 TZ / Asia/Shanghai。

    ecg 包是可独立导入的纯算法层（离线批算、单元测试都不该先配 Django），
    所以这里不能出现没有兜底的 django 导入。
    """
    try:
        from django.utils import timezone as dj_timezone
        return dj_timezone.get_current_timezone()
    except Exception:
        pass
    try:
        return ZoneInfo(os.environ.get('TZ') or 'Asia/Shanghai')
    except Exception:
        return timezone.utc


def _is_night(now):
    """按项目时区判断 22:00–06:00，而不是服务器本地时区。"""
    moment = datetime.fromtimestamp(float(now), tz=timezone.utc)
    hour = moment.astimezone(_project_timezone()).hour
    return hour >= 22 or hour < 6


# --------------------------------------------------------------------------
# 临床信息
# --------------------------------------------------------------------------
def cha2ds2_va(profile):
    """CHA2DS2-VA 评分（2024 ESC 去性别化版本，范围 0–8）。

    C 充血性心衰 1；H 高血压 1；A2 年龄≥75 2；D 糖尿病 1；
    S2 卒中/TIA 2；V 血管疾病 1；A 年龄 65–74 1。最高 8 分。
    """
    profile = profile or {}
    score = 0
    if profile.get('heart_failure'):
        score += 1
    if profile.get('hypertension'):
        score += 1
    age = profile.get('age')
    try:
        # profile 可能来自前端表单/JSON，age 是字符串 "72" 时直接比较会 TypeError
        age = float(age) if age is not None else None
    except (TypeError, ValueError):
        age = None
    if age is not None:
        if age >= 75:
            score += 2
        elif age >= 65:
            score += 1
    if profile.get('diabetes', True if (profile.get('diabetes_years') or 0) > 0 else False):
        score += 1
    if profile.get('stroke'):
        score += 2
    if profile.get('vascular_disease'):
        score += 1
    return min(8, score)


def build_features(glucose, profile=None, hr_context=None, baseline=None,
                   recent_event=False, ecg_irregularity=None, now=None):
    """把血糖特征 / 临床信息 / 心率上下文拼成模型输入（缺项记为 None）。"""
    profile = profile or {}
    hr_context = hr_context or {}
    glucose = glucose or {}
    hr = hr_context.get('heart_rate')
    baseline = baseline or {}
    base_rmssd = baseline.get('rmssd_ms')
    rmssd_now = hr_context.get('rmssd_ms')
    deficit = None
    if base_rmssd and rmssd_now is not None:
        deficit = max(0.0, (float(base_rmssd) - float(rmssd_now)) / max(float(base_rmssd), 1.0))
    age = profile.get('age')
    return {
        'hypo_count_24h': glucose.get('hypo_count'),
        'glucose_cv': glucose.get('cv'),
        'tir_24h': glucose.get('tir'),
        'glucose_mean_30': glucose.get('mean_30'),
        'glucose_drop_flag': glucose.get('drop_flag'),
        'night_flag': glucose.get('night_flag'),
        'heart_rate': hr,
        'rmssd_deficit': deficit,
        'age': age,
        'diabetes_years': profile.get('diabetes_years'),
        'hba1c': profile.get('hba1c'),
        'cha2ds2_va': cha2ds2_va(profile),
        # 三态：未登记/未问诊 → None（按缺失处理，不参与 logit），不能把「没采集」
        # 当成「确认无 OSA」；只有明确 False 才计 0。recent_event_7d 是显式布尔
        # 参数（近 7 天是否有事件），0/1 是它的定义，不是缺失填充。
        'osa': None if profile.get('osa') is None else (1 if profile.get('osa') else 0),
        'bmi': profile.get('bmi'),
        'recent_event_7d': 1 if recent_event else 0,
        'ecg_irregularity': ecg_irregularity,
    }


_P_FLOOR = 1e-6


def _sigmoid(x):
    """数值稳定的 sigmoid：极端 logit 下 exp 不会溢出。"""
    if x >= 0:
        z = math.exp(-x) if x < 709.0 else 0.0
        return 1.0 / (1.0 + z)
    z = math.exp(x) if x > -709.0 else 0.0
    return z / (1.0 + z)


def _clamp_probability(value):
    return min(1.0 - _P_FLOOR, max(_P_FLOOR, value))


def compute_p30(features, model=None):
    """计算 p30、贡献度归因与证据等级。

    模型文件缺 reference/scale 的单个特征键时，该特征按缺失处理（而不是按
    0 参考/1 缩放）：否则模型升级缺键会让 z 静默放大/缩小，权重含义被改变。
    """
    model = model or DEFAULT_MODEL
    weights = model.get('weights') or {}
    reference = model.get('reference') or {}
    scale = model.get('scale') or {}
    logit = float(model.get('intercept', 0.0))
    contributions = []
    missing = []
    for name in FEATURE_ORDER:
        value = features.get(name)
        if value is None:
            missing.append(name)
            continue
        try:
            numeric = float(value)
        except (TypeError, ValueError):
            missing.append(name)
            continue
        if not math.isfinite(numeric):
            # NaN/inf 会让整条 logit 变成 NaN 或溢出，按缺失处理
            missing.append(name)
            continue
        ref, sc = reference.get(name), scale.get(name)
        if ref is None or sc is None:
            # 缺 reference/scale 无法换算 z，按缺失处理并降证据等级
            missing.append(name)
            continue
        try:
            ref, sc = float(ref), float(sc)
        except (TypeError, ValueError):
            missing.append(name)
            continue
        if not math.isfinite(ref) or not math.isfinite(sc) or sc == 0.0:
            missing.append(name)
            continue
        value = numeric
        z = (value - ref) / sc
        contribution = float(weights.get(name, 0.0)) * z
        logit += contribution
        contributions.append({
            'feature': name, 'label': FEATURE_LABELS.get(name, name),
            'value': round(float(value), 3),
            'contribution': round(contribution, 4),
            'direction': 'increase' if contribution > 0 else 'decrease',
        })

    # 极端特征组合会把 logit 推成 ±几百，sigmoid 在未裁剪时会溢出；p30 用裁剪
    # 到 ±30 的 logit（与 0/1 的差异低于双精度分辨率）。CI 用未裁剪 logit 计算
    # 真实尾部，再统一裁剪到 [1e-6, 1-1e-6]：既避免 CI 变成 0/1 单点，也保留
    # 「极端样本区间应更宽」的语义。
    raw_logit = logit
    clipped = min(30.0, max(-30.0, raw_logit))
    p = _sigmoid(clipped)
    completeness = _completeness(features, model)
    unc = model.get('uncertainty') or {}
    try:
        base_se = float(unc.get('base_se_logit', 0.35))
    except (TypeError, ValueError):
        base_se = 0.35
    try:
        missing_se = float(unc.get('missing_data_se_logit', 0.6))
    except (TypeError, ValueError):
        missing_se = 0.6
    se = base_se + missing_se * (1.0 - completeness)
    if not math.isfinite(se) or se < 0:
        se = 0.35
    se = min(5.0, se)
    lo = _sigmoid(raw_logit - 1.96 * se) if math.isfinite(raw_logit) else 0.0
    hi = _sigmoid(raw_logit + 1.96 * se) if math.isfinite(raw_logit) else 1.0
    p, lo, hi = _clamp_probability(p), _clamp_probability(lo), _clamp_probability(hi)
    lo, hi = min(lo, p), max(hi, p)
    evidence = _evidence_level(completeness)
    saturated = lo <= _P_FLOOR or hi >= 1.0 - _P_FLOOR
    if evidence == 'strong' and (saturated or (hi - lo) >= 0.9):
        # 区间已顶到 [0,1]（或宽到没有信息量）时，不能与「强证据」同时出现：
        # 完整度再高，模型对极端样本也只是饱和输出，按弱证据标注。
        evidence = 'weak'
    contributions.sort(key=lambda c: abs(c['contribution']), reverse=True)
    return {
        'p30': round(p, 6),
        'ci_low': round(lo, 6),
        'ci_high': round(hi, 6),
        'ci_method': 'logit-normal-approx',
        'evidence_level': evidence,
        'data_completeness': completeness,
        'top_attributions': contributions[:3],
        'missing_features': missing,
        'model_version': model.get('version', MODEL_VERSION),
        'model_status': ('trained' if has_trained_weights(model) else 'prior_uncalibrated'),
        'window_minutes': int(model.get('window_minutes', 30)),
    }


def _completeness(features, model=None):
    """核心特征完整度（0–1）。

    - cha2ds2_va 由 profile 计算恒有值，不放进核心集（否则完整度被永久抬高）；
    - 传入 model 时，reference/scale 缺键的特征也算缺失：模型文件缺键时该特征
      本来就要按 missing 处理，完整度必须同步下降，证据等级才会跟着降。
    """
    core = ['glucose_cv', 'tir_24h', 'glucose_mean_30', 'heart_rate', 'age']
    reference = (model or {}).get('reference') or {}
    scale = (model or {}).get('scale') or {}
    present = 0
    for key in core:
        if features.get(key) is None:
            continue
        if model is not None:
            ref, sc = reference.get(key), scale.get(key)
            if ref is None or sc is None:
                continue
            try:
                if not math.isfinite(float(sc)) or float(sc) == 0.0:
                    continue
            except (TypeError, ValueError):
                continue
        present += 1
    return round(present / len(core), 3)


def _evidence_level(completeness):
    # strong 要求 5/5 核心特征齐全：缺 heart_rate（唯一 ECG 特征）时证据再全
    # 也不能对外称「强证据」。
    if completeness >= 0.999:
        return 'strong'
    if completeness >= 0.4:
        return 'weak'
    return 'insufficient'


def combine_with_ecg(p30, ecg_probability, prior=0.06):
    """与 ECG 节律筛查做朴素贝叶斯合成（文档「贝叶斯合成」的落地）。

    仅当 ECG 有可信概率时使用；返回合成概率与两者是否一致。
    """
    def logit(p):
        p = min(0.999, max(0.001, float(p)))
        return math.log(p / (1 - p))
    if p30 is None or ecg_probability is None:
        return None
    combined = 1.0 / (1.0 + math.exp(-(logit(p30) + logit(ecg_probability) - logit(prior))))
    return {
        'combined_probability': round(combined, 4),
        'p30': p30, 'ecg_probability': ecg_probability,
        'prior': prior, 'method': 'naive-bayes-logit',
        'consistent': (p30 >= 0.10) == (ecg_probability >= 0.70),
    }
