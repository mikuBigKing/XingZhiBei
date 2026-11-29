# -*- coding: utf-8 -*-
"""单导联心电（ECG）波形处理管线。

对应《技术栈总结-血糖与房颤30分钟预警》第 5 节「ECG 处理管线」：

    校验 -> 质量门控 -> 预处理 -> 节律分析 -> 重采样 -> 基线比对

设计约束（与文档一致）：
- 只做「筛查提示」：输出的任何结论都是「疑似 / 未见异常 / 无法判断」，
  不产生诊断结论，也不对外宣称房颤预测已训练完成。
- 纯函数、无 Django 依赖，便于单元测试与在 FastAPI / 管理命令中复用。
- 文档要求新增 scipy，但本模块不硬依赖：滤波用频谱掩码实现（离线波形，
  零相位）；缺 scipy 时结果一致，缺少 numpy 时退化为纯 Python 近似实现。
- 所有阈值集中在 all/models/ecg_quality_rules.json（manifest 登记），
  文件缺失或校验失败时回落到本文件的 DEFAULT_RULES，并在结果里标注来源。
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

try:  # numpy 在 requirements.txt 中是必选依赖，这里仍保留纯 Python 兜底
    import numpy as np
except Exception:  # pragma: no cover - 仅在依赖损坏时触发
    np = None

ALGORITHM_VERSION = 'ecg-pipeline-2026.11-v1'
MODEL_INPUT_LENGTH = 600          # 与 all/af_model.py 的 600 点输入保持一致
STORAGE_SAMPLE_RATE = 250         # 文档建议：入库前降到 250 Hz
MORPH_DIMS = 32

DEFAULT_RULES = {
    'schema_version': 1,
    'version': '2026.11-v1',
    'sample_rate': {'min': 100, 'max': 1000},
    'duration_s': {'min': 10, 'max': 120},
    'amplitude_mV': {'max': 5.0},
    'quality': {
        'flatline_ratio_max': 0.55,
        'saturation_ratio_max': 0.02,
        'wander_mV_max': 2.5,
        'noise_ratio_max': 2.0,
        'score_min': 60,
        'rpeak_hr_range': [30, 220],
    },
    'af_screen': {
        'rr_cv_min': 0.12,
        'rmssd_ms_min': 90.0,
        'irregular_beat_ratio_min': 0.15,
        'suspected_threshold': 0.70,
        'inconclusive_threshold': 0.40,
    },
    'baseline': {
        'morph_similarity_min': 0.80,
        'rr_cv_tolerance': 0.35,
        'max_age_days': 90,
        'keep_versions': 5,
    },
}


class SignalValidationError(ValueError):
    """波形不满足统一波形契约（采样率 / 量纲 / 时长 / 导联数）。"""


# --------------------------------------------------------------------------
# 基础工具
# --------------------------------------------------------------------------
def _to_list(x):
    if np is not None and isinstance(x, np.ndarray):
        return x.astype(float).tolist()
    return [float(v) for v in x]


def _median(values):
    if not values:
        return 0.0
    data = sorted(values)
    mid = len(data) // 2
    if len(data) % 2:
        return float(data[mid])
    return (data[mid - 1] + data[mid]) / 2.0


def _percentile(values, q):
    """线性插值分位数（与 numpy.percentile 默认算法一致）。"""
    if not values:
        return 0.0
    data = sorted(float(v) for v in values)
    if len(data) == 1:
        return data[0]
    pos = (len(data) - 1) * (q / 100.0)
    lo = int(math.floor(pos))
    hi = min(lo + 1, len(data) - 1)
    frac = pos - lo
    return data[lo] * (1 - frac) + data[hi] * frac


def moving_average(values, window):
    """居中滑动平均（边缘按可用样本数归一）。"""
    window = max(1, int(window))
    n = len(values)
    if n == 0 or window == 1:
        return [float(v) for v in values]
    if np is not None:
        arr = np.asarray(values, dtype=float)
        if window >= n:
            return [float(arr.mean())] * n
        kernel = np.ones(window, dtype=float) / window
        padded = np.concatenate([np.full(window // 2, arr[0]), arr,
                                 np.full(window - 1 - window // 2, arr[-1])])
        smoothed = np.convolve(padded, kernel, mode='valid')
        return smoothed[:n].tolist()
    half = window // 2
    prefix = [0.0]
    for v in values:
        prefix.append(prefix[-1] + v)
    out = []
    for i in range(n):
        lo = max(0, i - half)
        hi = min(n, i + half + 1)
        out.append((prefix[hi] - prefix[lo]) / (hi - lo))
    return out


def median_filter(values, window):
    """滑动中值滤波，用于去除基线漂移（窗口约 0.6 s）。"""
    window = max(3, int(window) | 1)
    n = len(values)
    half = window // 2
    if n == 0:
        return []
    if np is not None and n > half * 2:
        arr = np.asarray(values, dtype=float)
        padded = np.concatenate([np.full(half, arr[0]), arr, np.full(half, arr[-1])])
        view = np.lib.stride_tricks.sliding_window_view(padded, window)
        return np.median(view, axis=1).tolist()
    return [_median(values[max(0, i - half):min(n, i + half + 1)]) for i in range(n)]


# --------------------------------------------------------------------------
# 阈值规则
# --------------------------------------------------------------------------
def parse_samples(raw):
    """把接口收到的波形统一解析成 float 列表。

    支持：list/tuple/一维 ndarray、JSON 数组字符串、"1.2,3.4" 逗号/空白分隔文本。
    非数值、空数组、嵌套数组都抛 SignalValidationError，避免后续管线二次判空。
    """
    if np is not None and isinstance(raw, np.ndarray):
        raw = raw.tolist()
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            raise SignalValidationError('波形为空')
        if text.startswith('['):
            try:
                raw = json.loads(text)
            except ValueError as exc:
                raise SignalValidationError('波形 JSON 解析失败：%s' % exc)
        else:
            raw = [part for part in re.split(r'[,;\s]+', text) if part]
    if not isinstance(raw, (list, tuple)):
        raise SignalValidationError('波形必须是数值数组')
    values = []
    for item in raw:
        if isinstance(item, (list, tuple, dict)):
            raise SignalValidationError('波形必须是单导联一维数组')
        try:
            value = float(item)
        except (TypeError, ValueError):
            raise SignalValidationError('波形包含非数值样本')
        if not math.isfinite(value):
            raise SignalValidationError('波形包含 NaN/Inf')
        values.append(value)
    if not values:
        raise SignalValidationError('波形为空')
    return values


def load_rules(path=None):
    """读取阈值规则；失败时返回默认值副本与来源说明。不抛异常（降级而非崩溃）。"""
    rules = json.loads(json.dumps(DEFAULT_RULES))
    source = 'builtin'
    if path is not None:
        candidate = Path(path)
        if candidate.exists():
            try:
                with candidate.open(encoding='utf-8') as fh:
                    loaded = json.load(fh)
                if isinstance(loaded, dict) and loaded.get('schema_version'):
                    for key, value in loaded.items():
                        if isinstance(value, dict) and isinstance(rules.get(key), dict):
                            rules[key].update(value)
                        else:
                            rules[key] = value
                    source = str(candidate)
            except (ValueError, OSError):
                source = 'builtin (rules file unreadable)'
    return rules, source


# --------------------------------------------------------------------------
# 1. 校验：统一波形契约
# --------------------------------------------------------------------------
def validate(samples, sample_rate, unit='mV', duration_s=None, rules=None):
    """校验原始波形并归一化为 mV 浮点数组。

    返回 dict(signal, sample_rate, duration_s, unit, warnings)；不合法时抛
    SignalValidationError，调用方直接返回「请重测」提示，不进推理。
    """
    rules = rules or DEFAULT_RULES
    fs_cfg = rules.get('sample_rate', {})
    errors = []
    try:
        fs = float(sample_rate)
    except (TypeError, ValueError):
        raise SignalValidationError('采样率缺失或不是数字')

    if fs < fs_cfg.get('min', 100) or fs > fs_cfg.get('max', 1000):
        errors.append(f'采样率 {fs:g} Hz 超出支持范围 '
                      f'{fs_cfg.get("min", 100)}–{fs_cfg.get("max", 1000)} Hz')

    if isinstance(samples, str):
        raise SignalValidationError('波形必须是数值数组，不接受字符串')
    try:
        raw = _to_list(samples)
    except (TypeError, ValueError):
        raise SignalValidationError('波形包含非数值样本')

    if len(raw) < 10:
        raise SignalValidationError('波形样本过少，无法分析')

    bad_ratio = sum(1 for v in raw if v is None or not math.isfinite(v)) / len(raw)
    if bad_ratio > 0.01:
        raise SignalValidationError(f'{bad_ratio:.1%} 的样本缺失或非数值，请重测')

    finite = [v for v in raw if v is not None and math.isfinite(v)]
    unit = (unit or 'mV').strip()
    if unit in ('uV', 'µV', 'uv', 'μV'):
        scale = 0.001
    elif unit in ('mV', 'mv'):
        scale = 1.0
    elif unit in ('V', 'v'):
        scale = 1000.0
    else:
        raise SignalValidationError(f'不支持的幅值单位 {unit!r}，请使用 mV / uV / V')

    signal = [v * scale for v in raw]
    amp_p995 = _percentile([abs(v) for v in signal], 99.5)
    amp_max = max(abs(v) for v in signal)
    if amp_max > rules.get('amplitude_mV', {}).get('max', 5.0):
        errors.append(f'幅值 {amp_max:.2f} mV 超出单导联心电合理范围，疑似量纲错误')

    duration = len(signal) / fs
    dur_cfg = rules.get('duration_s', {})
    if duration < dur_cfg.get('min', 10) or duration > dur_cfg.get('max', 120):
        errors.append(f'时长 {duration:.1f}s 超出支持范围 '
                      f'{dur_cfg.get("min", 10)}–{dur_cfg.get("max", 120)}s')
    if duration_s is not None:
        try:
            declared = float(duration_s)
        except (TypeError, ValueError):
            declared = None
        if declared is not None and abs(declared - duration) > max(2.0, 0.1 * duration):
            errors.append(f'声明的时长 {declared:.1f}s 与样本数推算的 {duration:.1f}s 不一致')

    if errors:
        raise SignalValidationError('；'.join(errors))
    return {
        'signal': signal, 'sample_rate': fs, 'duration_s': duration,
        'unit': unit, 'amplitude_p995_mv': round(amp_p995, 3),
        'warnings': [],
    }


# --------------------------------------------------------------------------
# 2. 质量门控
# --------------------------------------------------------------------------
def quality_gate(signal, sample_rate, rules=None):
    """电极脱落 / 平线 / 饱和 / 严重基线漂移 / 噪声过大 → 直接「请重测」。"""
    rules = rules or DEFAULT_RULES
    qcfg = rules.get('quality', {})
    fs = float(sample_rate)
    n = len(signal)
    if n < 10:
        return {'ok': False, 'score': 0, 'flags': ['too_short'],
                'metrics': {}, 'message': '波形过短，请重测'}
    centered = [v - _median(signal) for v in signal]
    amp = max(abs(v) for v in centered) or 1e-9

    diffs = [abs(centered[i + 1] - centered[i]) for i in range(n - 1)]
    still = sum(1 for d in diffs if d <= 0.005) / max(1, len(diffs))
    flat_ratio = sum(1 for v in centered if abs(v) <= 0.02) / n

    max_v, min_v = max(signal), min(signal)
    sat_ratio = (sum(1 for v in signal if v == max_v) + sum(1 for v in signal if v == min_v)) / n

    baseline = median_filter(centered, int(0.6 * fs) | 1)
    wander = max(baseline) - min(baseline)

    # 高频噪声能量占比：原始与 10 点平滑之差的均方根 / 波幅
    smooth = moving_average(centered, max(3, int(0.02 * fs)))
    hf = [centered[i] - smooth[i] for i in range(n)]
    noise_ratio = math.sqrt(sum(v * v for v in hf) / n) / amp * 10.0

    flags, penalties = [], []
    if flat_ratio >= qcfg.get('flatline_ratio_max', 0.55) and still > 0.95:
        flags.append('flatline')
        penalties.append(55)
    if sat_ratio > qcfg.get('saturation_ratio_max', 0.02) and amp > 1.0:
        flags.append('saturation')
        penalties.append(40)
    if wander > qcfg.get('wander_mV_max', 2.5):
        flags.append('baseline_wander')
        penalties.append(35)
    if noise_ratio > qcfg.get('noise_ratio_max', 2.0):
        flags.append('high_noise')
        penalties.append(30)
    if still > 0.98:
        flags.append('electrode_off')
        penalties.append(50)

    score = max(0, 100 - sum(penalties))
    ok = score >= qcfg.get('score_min', 60) and 'flatline' not in flags and 'electrode_off' not in flags
    return {
        'ok': bool(ok),
        'score': int(score),
        'flags': flags,
        'metrics': {
            'flatline_ratio': round(flat_ratio, 3),
            'still_ratio': round(still, 3),
            'saturation_ratio': round(sat_ratio, 4),
            'wander_mv': round(wander, 3),
            'noise_ratio': round(noise_ratio, 3),
            'amplitude_mv': round(amp, 3),
        },
        'message': '' if ok else '波形质量不足（%s），请检查电极后重测' % (
            '、'.join(_FLAG_TEXT.get(f, f) for f in flags) or '信号过弱'),
    }


_FLAG_TEXT = {
    'flatline': '信号近乎平线',
    'electrode_off': '电极可能脱落',
    'saturation': '幅值饱和削顶',
    'baseline_wander': '基线漂移严重',
    'high_noise': '噪声过大',
    'too_short': '波形过短',
    'low_rpeak_quality': 'R 峰识别不稳定',
}


# --------------------------------------------------------------------------
# 3. 预处理：陷波 + 带通 + 去漂移
# --------------------------------------------------------------------------
def spectral_filter(signal, sample_rate, low=0.5, high=40.0, notch=50.0, notch_hz=1.0):
    """零相位频域滤波：0.5–40 Hz 带通 + 50 Hz 工频陷波。

    离线 30 s 单导联波形用频谱掩码实现零相位滤波，效果等价于零相位
    Butterworth + 陷波，且不依赖 scipy。
    """
    n = len(signal)
    if n < 8:
        return [float(v) for v in signal]
    if np is None:
        detrended = _detrend_pure(signal, sample_rate)
        return moving_average(detrended, max(3, int(0.02 * sample_rate)))
    arr = np.asarray(signal, dtype=float)
    arr = arr - arr.mean()
    spec = np.fft.rfft(arr)
    freqs = np.fft.rfftfreq(n, d=1.0 / sample_rate)
    mask = np.clip((freqs - low) / 0.3, 0.0, 1.0) * np.clip((high - freqs) / 0.3, 0.0, 1.0)
    if 0 < notch < sample_rate / 2.0:
        mask *= 1.0 - np.exp(-((freqs - notch) ** 2) / (2.0 * notch_hz ** 2))
    filtered = np.fft.irfft(spec * mask, n)
    return filtered.tolist()


def _detrend_pure(signal, sample_rate):
    baseline = median_filter(signal, max(3, int(0.6 * sample_rate) | 1))
    return [signal[i] - baseline[i] for i in range(len(signal))]


def preprocess(signal, sample_rate):
    """返回 (滤波后波形, 去漂移后波形)。"""
    filtered = spectral_filter(signal, sample_rate)
    detrended = _detrend_pure(filtered, sample_rate)
    return filtered, detrended


# --------------------------------------------------------------------------
# 4. R 峰检测与节律分析
# --------------------------------------------------------------------------
def detect_r_peaks(signal, sample_rate, rules=None):
    """R 峰检测：极性判定 -> 平滑 -> 自适应幅值阈值 -> 不应期 -> P/T 波抑制。

    单导联波形可能是正向或倒置的，先按最大偏移量确定极性，再在选定极性上找
    局部极大值；阈值取 99 分位的比例值，配合 240 ms 不应期与中位幅值过滤，
    可以同时避开 T 波与基线抖动。规则筛查只需要 RR 间期，不要求逐搏精确。
    """
    rules = rules or DEFAULT_RULES
    fs = float(sample_rate)
    n = len(signal)
    if n < int(fs * 2):
        return []
    center = _median(signal)
    centered = [v - center for v in signal]
    pos_max = max(centered)
    neg_min = min(centered)
    polarity = 1.0 if abs(pos_max) >= abs(neg_min) else -1.0
    y = moving_average([polarity * v for v in centered], max(3, int(0.02 * fs)))
    amp_ref = _percentile(y, 99)
    if amp_ref <= 0.02:
        return []
    threshold = max(0.15 * amp_ref, 0.05)
    refractory = max(1, int(0.24 * fs))
    peaks = []
    last = -refractory
    for i in range(1, n - 1):
        if y[i] >= threshold and y[i] >= y[i - 1] and y[i] > y[i + 1] and i - last >= refractory:
            peaks.append(i)
            last = i
    if len(peaks) >= 3:
        # T 波抑制第一步：0.36 s 内只保留幅值明显更高的峰（R 波压过同一心搏的 T 波）
        guard = max(1, int(0.36 * fs))
        ordered = sorted(peaks, key=lambda p: y[p], reverse=True)
        kept = []
        for p in ordered:
            if any(abs(p - q) < guard and y[p] < 0.7 * y[q] for q in kept):
                continue
            kept.append(p)
        peaks = sorted(kept)
        # 抑制第二步：用 75 分位幅值做 R 波参考，去掉贴近基线的伪峰
        amps = sorted(y[p] for p in peaks)
        r_ref = amps[int(0.75 * (len(amps) - 1))]
        peaks = [p for p in peaks if y[p] >= 0.55 * r_ref]
    return peaks


def rr_intervals(peaks, sample_rate):
    """RR 间期（ms），过滤明显漏检/误检。"""
    fs = float(sample_rate)
    rr = [(peaks[i + 1] - peaks[i]) / fs * 1000.0 for i in range(len(peaks) - 1)]
    if not rr:
        return []
    median_rr = _median(rr)
    clean = [v for v in rr if 0.35 * median_rr <= v <= 2.0 * median_rr and 250 <= v <= 2500]
    return clean


def hrv_metrics(rr_ms):
    """时域 HRV：平均心率、SDNN、RMSSD、pNN50、RR 变异系数。"""
    if len(rr_ms) < 3:
        return {'count': len(rr_ms), 'mean_hr': None, 'sdnn_ms': None,
                'rmssd_ms': None, 'pnn50': None, 'rr_cv': None,
                'irregular_beat_ratio': None}
    mean_rr = sum(rr_ms) / len(rr_ms)
    var = sum((v - mean_rr) ** 2 for v in rr_ms) / (len(rr_ms) - 1)
    sdnn = math.sqrt(var)
    diffs = [rr_ms[i + 1] - rr_ms[i] for i in range(len(rr_ms) - 1)]
    rmssd = math.sqrt(sum(d * d for d in diffs) / len(diffs))
    pnn50 = sum(1 for d in diffs if abs(d) > 50) / len(diffs)
    irregular = sum(1 for d in diffs if max(rr_ms) and abs(d) > 0.12 * mean_rr) / len(diffs)
    return {
        'count': len(rr_ms),
        'mean_hr': round(60000.0 / mean_rr, 1),
        'sdnn_ms': round(sdnn, 1),
        'rmssd_ms': round(rmssd, 1),
        'pnn50': round(pnn50, 3),
        'rr_cv': round(sdnn / mean_rr, 4) if mean_rr else None,
        'irregular_beat_ratio': round(irregular, 3),
    }


def rhythm_screen(metrics, rules=None):
    """规则化的节律筛查（不是训练好的分类器，仅用于筛查提示）。"""
    rules = rules or DEFAULT_RULES
    cfg = rules.get('af_screen', {})
    cv = metrics.get('rr_cv')
    rmssd = metrics.get('rmssd_ms')
    irregular = metrics.get('irregular_beat_ratio')
    if cv is None or metrics.get('count', 0) < 5:
        return {'af_probability': None, 'irregular': None,
                'reason_codes': ['insufficient_beats'],
                'method': 'rr-irregularity-v1', 'trained': False}
    cv_part = min(1.6, max(0.0, (cv - 0.03) / max(cfg.get('rr_cv_min', 0.12), 1e-6)))
    rmssd_part = min(1.6, max(0.0, (rmssd or 0.0) / max(cfg.get('rmssd_ms_min', 90.0), 1e-6)))
    irregular_part = min(1.6, max(0.0, (irregular or 0.0) / max(cfg.get('irregular_beat_ratio_min', 0.15), 1e-6)))
    score = 0.45 * cv_part + 0.30 * rmssd_part + 0.25 * irregular_part
    prob = 1.0 / (1.0 + math.exp(-3.2 * (score - 0.95)))
    prob = round(min(0.98, max(0.02, prob)), 4)
    return {
        'af_probability': prob,
        'irregular': bool(score >= 0.95),
        'reason_codes': ['rr_irregularity'],
        'method': 'rr-irregularity-v1',
        'trained': False,
    }


# --------------------------------------------------------------------------
# 5. 重采样 / 模型输入 / 形态模板
# --------------------------------------------------------------------------
def resample(signal, sample_rate, target_rate=STORAGE_SAMPLE_RATE):
    fs = float(sample_rate)
    if abs(fs - target_rate) < 1e-6 or not signal:
        return [float(v) for v in signal]
    duration = len(signal) / fs
    target_len = max(2, int(round(duration * target_rate)))
    return resample_to_length(signal, target_len)


def resample_to_length(signal, length):
    n = len(signal)
    if n == length or n == 0:
        return [float(v) for v in signal]
    if np is not None:
        src = np.linspace(0.0, 1.0, n, endpoint=False)
        dst = np.linspace(0.0, 1.0, length, endpoint=False)
        return np.interp(dst, src, np.asarray(signal, dtype=float)).tolist()
    out = []
    for i in range(length):
        pos = i * (n - 1) / max(1, length - 1)
        lo = int(math.floor(pos))
        hi = min(n - 1, lo + 1)
        frac = pos - lo
        out.append(signal[lo] * (1 - frac) + signal[hi] * frac)
    return out


def model_input(signal, sample_rate, length=MODEL_INPUT_LENGTH, filtered=None):
    """重采样到 600 点并按最大值归一化（与 af 模型输入规格一致）。"""
    source = filtered if filtered is not None else spectral_filter(signal, sample_rate)
    vec = resample_to_length(resample(source, sample_rate, STORAGE_SAMPLE_RATE), length)
    peak = max((abs(v) for v in vec), default=0.0) or 1.0
    return [round(v / peak, 5) for v in vec]


def morphology_template(signal, peaks, sample_rate, dims=MORPH_DIMS):
    """心搏形态模板：截取 R 峰前后 0.4 s，逐点中位数合成，归一化后降到 dims 维。"""
    fs = float(sample_rate)
    before, after = int(0.30 * fs), int(0.40 * fs)
    beats = []
    for idx in peaks:
        lo, hi = idx - before, idx + after
        if lo < 0 or hi > len(signal):
            continue
        beat = signal[lo:hi]
        base = _median(beat[:max(2, int(0.05 * fs))])
        beats.append([v - base for v in beat])
    if len(beats) < 3:
        return None
    if np is not None:
        template = np.median(np.asarray(beats, dtype=float), axis=0)
        vec = resample_to_length(template.tolist(), dims)
    else:
        width = len(beats[0])
        vec = []
        for k in range(dims):
            pos = int(round(k * (width - 1) / (dims - 1)))
            vec.append(_median([b[pos] for b in beats]))
    peak = max((abs(v) for v in vec), default=0.0) or 1.0
    return [round(v / peak, 5) for v in vec]


def compare_with_baseline(rr_stats, morph, baseline, rules=None):
    """基线比对：RR 变异范围 + 形态相似度；基线缺失返回 inconclusive。"""
    rules = rules or DEFAULT_RULES
    cfg = rules.get('baseline', {})
    if not baseline:
        return {'available': False, 'conclusion': 'inconclusive',
                'confidence': 0.0, 'rr_deviation': None, 'morph_similarity': None,
                'message': '尚无个人参考基线，建议先在状态平稳时建立基线'}
    base_cv = baseline.get('rr_cv')
    base_morph = baseline.get('morphology') or []
    cv = rr_stats.get('rr_cv')
    rr_dev = None
    if base_cv is not None and cv is not None:
        rr_dev = round((cv - base_cv) / max(abs(base_cv), 0.02), 3)
    similarity = None
    if base_morph and morph and len(base_morph) == len(morph):
        dot = sum(a * b for a, b in zip(base_morph, morph))
        na = math.sqrt(sum(a * a for a in base_morph)) or 1.0
        nb = math.sqrt(sum(b * b for b in morph)) or 1.0
        similarity = round(dot / (na * nb), 3)
    changed = ((rr_dev is not None and rr_dev > cfg.get('rr_cv_tolerance', 0.35))
               or (similarity is not None and similarity < cfg.get('morph_similarity_min', 0.80)))
    return {
        'available': True,
        'conclusion': 'changed' if changed else 'normal',
        'confidence': 0.75 if similarity is not None else 0.55,
        'rr_deviation': rr_dev,
        'morph_similarity': similarity,
        'message': ('与个人基线相比形态/节律有变化，建议复核' if changed
                    else '与个人基线基本一致'),
    }


# --------------------------------------------------------------------------
# 6. 完整管线
# --------------------------------------------------------------------------
def analyze(samples, sample_rate, unit='mV', duration_s=None, baseline=None,
            rules=None, rules_source='builtin'):
    """执行完整管线，返回可直接入库/回传的结构化结果。

    结果里的 model_status 恒为 'screening_rule_based'：规则筛查不是训练过的
    房颤分类器，接口与界面据此措辞，不得对外称「房颤预测」。
    """
    rules = rules or DEFAULT_RULES
    validated = validate(samples, sample_rate, unit=unit, duration_s=duration_s, rules=rules)
    signal, fs = validated['signal'], validated['sample_rate']
    quality = quality_gate(signal, fs, rules=rules)
    result = {
        'algorithm_version': ALGORITHM_VERSION,
        'sample_rate': fs,
        'duration_s': round(validated['duration_s'], 2),
        'quality': quality,
        'rules_source': rules_source,
        'status': 'rejected' if not quality['ok'] else 'analyzed',
        'conclusion': 'inconclusive',
        'af_probability': None,
        'confidence': None,
        'metrics': {},
        'baseline_comparison': None,
        'message': quality['message'],
        'model_status': 'screening_rule_based',
    }
    if not quality['ok']:
        return result

    filtered, detrended = preprocess(signal, fs)
    peaks = detect_r_peaks(detrended, fs, rules=rules)
    rr = rr_intervals(peaks, fs)
    stats = hrv_metrics(rr)
    hr = stats.get('mean_hr')
    hr_range = rules.get('quality', {}).get('rpeak_hr_range', [30, 220])
    if len(peaks) < 4 or hr is None or not (hr_range[0] <= hr <= hr_range[1]):
        quality['ok'] = False
        quality['flags'] = list(dict.fromkeys(quality['flags'] + ['low_rpeak_quality']))
        result.update({
            'status': 'rejected', 'quality': quality,
            'message': 'R 峰识别不稳定，请保持静止、贴合电极后重测',
            'metrics': {'r_peaks': len(peaks), 'hrv': stats},
        })
        return result

    screen = rhythm_screen(stats, rules=rules)
    morph = morphology_template(detrended, peaks, fs)
    comparison = compare_with_baseline(stats, morph, baseline, rules=rules)
    cfg = rules.get('af_screen', {})
    prob = screen['af_probability']
    if prob is None:
        conclusion = 'inconclusive'
    elif prob >= cfg.get('suspected_threshold', 0.70):
        conclusion = 'suspected_af'
    elif prob >= cfg.get('inconclusive_threshold', 0.40):
        conclusion = 'inconclusive'
    else:
        conclusion = 'normal'
    if conclusion == 'normal' and comparison.get('conclusion') == 'changed':
        conclusion = 'inconclusive'

    result.update({
        'status': 'analyzed',
        'conclusion': conclusion,
        'af_probability': prob,
        'confidence': round(0.55 + 0.4 * min(1.0, stats['count'] / 20.0), 3),
        'metrics': {
            'r_peaks': len(peaks),
            'hrv': stats,
            'rhythm_screen': screen,
            'morphology_dims': len(morph) if morph else 0,
        },
        'baseline_comparison': comparison,
        'message': {
            'normal': '未见明显节律异常（筛查结果，不能替代医生判读）',
            'inconclusive': '节律特征不典型，建议按提示复核或就医',
            'suspected_af': '检测到节律不规整（疑似），请尽快由医生判读',
        }[conclusion],
        'storage': {
            'sample_rate': STORAGE_SAMPLE_RATE,
            'waveform': [round(v, 4) for v in resample(filtered, fs, STORAGE_SAMPLE_RATE)],
            'model_input': model_input(signal, fs, filtered=filtered),
            'morphology': morph,
        },
    })
    return result
