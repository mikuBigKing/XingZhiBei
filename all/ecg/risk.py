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
from pathlib import Path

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


def load_model(path=None):
    """读取模型 JSON；缺失/损坏时回落到先验模型（降级不崩溃）。"""
    model = json.loads(json.dumps(DEFAULT_MODEL))
    source = 'builtin'
    if path is not None:
        candidate = Path(path)
        if candidate.exists():
            try:
                with candidate.open(encoding='utf-8') as fh:
                    loaded = json.load(fh)
                if isinstance(loaded, dict) and loaded.get('schema_version'):
                    model.update(loaded)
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
    now = float(now) if now is not None else (parsed[-1][0] if parsed else 0.0)
    within = [(t, v) for t, v in parsed if now - window_hours * 3600 <= t <= now + 300]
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
    result['hypo_count'] = sum(1 for v in values if v < 3.9)
    from datetime import datetime
    result['night_flag'] = 1 if datetime.fromtimestamp(now).hour in (0, 1, 2, 3, 4, 5) else 0
    # 24 小时按 5 分钟桶应有 288 个点；12 个点视为「足够」，超出按 1 计
    result['completeness'] = round(min(1.0, len(values) / 12.0), 3)
    return result


# --------------------------------------------------------------------------
# 临床信息
# --------------------------------------------------------------------------
def cha2ds2_va(profile):
    """CHA2DS2-VA 评分（2024 ESC 去性别化版本，范围 0–9）。

    C 充血性心衰 1；H 高血压 1；A2 年龄≥75 2；D 糖尿病 1；
    S2 卒中/TIA 2；V 血管疾病 1；A 年龄 65–74 1。
    """
    profile = profile or {}
    score = 0
    if profile.get('heart_failure'):
        score += 1
    if profile.get('hypertension'):
        score += 1
    age = profile.get('age')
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
    return min(9, score)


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
        'osa': 1 if profile.get('osa') else 0,
        'bmi': profile.get('bmi'),
        'recent_event_7d': 1 if recent_event else 0,
        'ecg_irregularity': ecg_irregularity,
    }


def compute_p30(features, model=None):
    """计算 p30、贡献度归因与证据等级。"""
    model = model or DEFAULT_MODEL
    weights = model['weights']
    reference = model['reference']
    scale = model['scale']
    logit = float(model.get('intercept', 0.0))
    contributions = []
    missing = []
    for name in FEATURE_ORDER:
        value = features.get(name)
        if value is None:
            missing.append(name)
            continue
        z = (float(value) - float(reference.get(name, 0.0))) / float(scale.get(name, 1.0) or 1.0)
        contribution = float(weights.get(name, 0.0)) * z
        logit += contribution
        contributions.append({
            'feature': name, 'label': FEATURE_LABELS.get(name, name),
            'value': round(float(value), 3),
            'contribution': round(contribution, 4),
            'direction': 'increase' if contribution > 0 else 'decrease',
        })

    p = 1.0 / (1.0 + math.exp(-logit))
    completeness = _completeness(features)
    unc = model.get('uncertainty', {})
    se = float(unc.get('base_se_logit', 0.35)) + \
        float(unc.get('missing_data_se_logit', 0.6)) * (1.0 - completeness)
    lo = 1.0 / (1.0 + math.exp(-(logit - 1.96 * se)))
    hi = 1.0 / (1.0 + math.exp(-(logit + 1.96 * se)))
    contributions.sort(key=lambda c: abs(c['contribution']), reverse=True)
    return {
        'p30': round(p, 4),
        'ci_low': round(lo, 4),
        'ci_high': round(hi, 4),
        'ci_method': 'logit-normal-approx',
        'evidence_level': _evidence_level(completeness),
        'data_completeness': completeness,
        'top_attributions': contributions[:3],
        'missing_features': missing,
        'model_version': model.get('version', MODEL_VERSION),
        'model_status': ('trained' if has_trained_weights(model) else 'prior_uncalibrated'),
        'window_minutes': int(model.get('window_minutes', 30)),
    }


def _completeness(features):
    core = ['glucose_cv', 'tir_24h', 'glucose_mean_30', 'heart_rate', 'cha2ds2_va']
    present = sum(1 for k in core if features.get(k) is not None)
    return round(present / len(core), 3)


def _evidence_level(completeness):
    if completeness >= 0.8:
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
