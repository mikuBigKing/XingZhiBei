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
    'rpeak': {
        'smoothing_ms': 20,
        'refractory_ms': 240,
        't_guard_min_s': 0.18,
        't_guard_max_s': 0.50,
        't_amp_ratio': 0.85,
        't_slope_ratio': 0.55,
        # 低采样率（100–110 Hz）平滑窗只有 2 个点时，平滑对窄 QRS 的削弱小于对
        # 宽 T 的削弱，T/R 会被抬到 0.85 以上；此时用半高宽这一形态判据兜底。
        't_width_min_s': 0.08,
        't_width_ratio': 1.6,
        't_width_amp_ratio': 0.95,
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


def _interpolate_missing(values, bad_indices):
    """把 non-finite / None 样本按左右最近的有限样本线性插值。"""
    filled = [float(v) if (v is not None and math.isfinite(v)) else None
              for v in values]
    good = [i for i, v in enumerate(filled) if v is not None]
    if not good:
        raise SignalValidationError('波形全部缺失或非数值，请重测')
    bad = set(bad_indices)
    for i in sorted(bad):
        left = max((j for j in good if j < i), default=None)
        right = min((j for j in good if j > i), default=None)
        if left is None and right is None:
            filled[i] = 0.0
        elif left is None:
            filled[i] = filled[right]
        elif right is None:
            filled[i] = filled[left]
        else:
            span = right - left
            frac = (i - left) / float(span) if span else 0.0
            filled[i] = filled[left] * (1.0 - frac) + filled[right] * frac
    return filled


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
    if not math.isfinite(fs) or fs <= 0:
        # fs<=0 会让 duration=len/fs 直接除零，NaN 又能绕过下面的范围比较
        raise SignalValidationError('采样率必须是大于 0 的有限数值')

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

    bad = [i for i, v in enumerate(raw) if v is None or not math.isfinite(v)]
    if len(bad) / len(raw) > 0.01:
        raise SignalValidationError(
            f'{len(bad) / len(raw):.1%} 的样本缺失或非数值，请重测')
    warnings = []
    if bad:
        # 少量坏点若直接参与 FFT，会把整段频谱污染成 NaN；按相邻好点线性插值
        raw = _interpolate_missing(raw, bad)
        warnings.append(f'{len(bad)} 个缺失/非有限样本已按相邻样本线性插值')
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
        'warnings': warnings,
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
    center = _median(signal)            # 只排序一次：原写法每个样本都重排整条波形
    centered = [v - center for v in signal]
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
    # 硬性不可用项（电极/平线/饱和/严重漂移/噪声过大）一律不进推理：
    # 评分只是排序参考，不能让 65 分的漂移波形混过门控去判"正常"。
    hard_flags = {'flatline', 'electrode_off', 'saturation', 'baseline_wander', 'high_noise'}
    ok = score >= qcfg.get('score_min', 60) and not (hard_flags & set(flags))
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
    """R 峰检测：极性 -> 平滑 -> 局部极大值 -> R 幅值门 -> T 波守卫 -> 不应期。

    单导联波形可能是正向或倒置的，先按最大偏移量确定极性，再在选定极性上找
    局部极大值。处理顺序是重点：必须先把 P 波/基线抖动按幅值剔除，再做不应期。
    否则一个落在 R 前约 160 ms 的 P 波会先占住不应期窗口，把真正的 R 峰挡掉，
    整搏漏检后 RR 变成两倍，节律被判成不齐（假阳性）。T 波幅值可达 R 的
    0.55–0.7，幅值门分不开，仍需单独的形态守卫。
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
    cfg = rules.get('rpeak', {})
    # 平滑窗按采样点四舍五入：旧写法 max(3, int(...)) 在 fs=100 时把 2 点抬到
    # 3 点（30 ms），对窄 QRS（σ≈8 ms）削弱到 0.64、对宽 T（σ≈50 ms）几乎不
    # 削弱，等于把 T/R 从 0.60 抬到约 0.89，反而让 T 越过 0.85 的幅值门。
    smoothing = max(1, int(round(cfg.get('smoothing_ms', 20) * fs / 1000.0)))
    y = moving_average([polarity * v for v in centered], smoothing)
    amp_ref = _percentile(y, 99)
    if amp_ref <= 0.02:
        return []

    # 1) 低阈值收集全部局部极大值（宁多勿漏），不应期留到幅值过滤之后
    low = max(0.10 * amp_ref, 0.03)
    candidates = []
    for i in range(1, n - 1):
        if y[i] >= low and y[i] >= y[i - 1] and y[i] > y[i + 1]:
            candidates.append(i)
    if not candidates:
        return []

    # 2) R 波幅值门：取候选幅度最高四分之一的中位数作 R 参考，保留 0.45 倍以上。
    #    P 波约为 R 的 0.15–0.2、噪声更低，会在这一步被去掉。
    amps = sorted(y[p] for p in candidates)
    top = amps[max(0, int(0.75 * (len(amps) - 1))):]
    r_ref = _median(top) if top else amps[-1]
    filtered = [p for p in candidates if y[p] >= 0.45 * r_ref]
    candidates = filtered or candidates

    # 3) T 波守卫：T 在 R 后 0.18–0.50 s。幅度上 T 经 20 ms 平滑后可达 R 的
    #    0.55–0.75（平滑对窄 QRS 的削弱大于对宽 T 的削弱），所以幅值门放到
    #    0.85；真正的判别靠斜率：T 的斜率不到 R 的 0.2，而同一形态的 R 波即使
    #    落在短 RR 里，斜率比也接近 1。两者同时满足才判 T（AND 保住短 RR 真 R）。
    guard_min = float(cfg.get('t_guard_min_s', 0.18))
    guard_max = float(cfg.get('t_guard_max_s', 0.50))
    amp_ratio_max = float(cfg.get('t_amp_ratio', 0.85))
    slope_ratio_max = float(cfg.get('t_slope_ratio', 0.55))
    width_min_s = float(cfg.get('t_width_min_s', 0.08))
    width_ratio_min = float(cfg.get('t_width_ratio', 1.6))
    width_amp_max = float(cfg.get('t_width_amp_ratio', 0.95))

    def slope_at(index):
        lo, hi = max(1, index - 2), min(n - 1, index + 2)
        best = 0.0
        for k in range(lo, hi):
            best = max(best, abs(y[k + 1] - y[k - 1]) * 0.5)
        return best

    def half_width(index):
        """半高全宽（秒）：T 约 0.10–0.14 s，QRS 只有 0.02–0.07 s。"""
        peak = y[index]
        if peak <= 0:
            return 0.0
        half = peak * 0.5
        lo, hi = index, index
        while lo > 0 and y[lo - 1] > half:
            lo -= 1
        while hi < n - 1 and y[hi + 1] > half:
            hi += 1
        return (hi - lo + 1) / fs

    guarded = []
    for p in candidates:
        if guarded:
            prev = guarded[-1]
            gap = (p - prev) / fs
            if guard_min <= gap <= guard_max:
                amp_ratio = y[p] / max(y[prev], 1e-9)
                slope_prev = slope_at(prev)
                slope_ratio = slope_at(p) / slope_prev if slope_prev > 0 else 1.0
                # 形态兜底：低采样率下 T/R 可能被平滑抬到 0.85 以上（幅值门失效），
                # 但 T 的半高宽仍是 QRS 的 2–6 倍。要求「幅值仍是次峰 + 半高宽显著
                # 更宽」，同形态的真 R（即使短 RR）宽度比≈1，不会被误杀。
                width_like_t = (
                    amp_ratio < width_amp_max
                    and half_width(p) >= width_min_s
                    and half_width(p) >= width_ratio_min * max(half_width(prev), 1e-6)
                )
                if amp_ratio < amp_ratio_max and (slope_ratio < slope_ratio_max or width_like_t):
                    continue          # 判为前一搏的 T 波
        guarded.append(p)

    # 4) 不应期去重：同一窗口内保留幅值更大的那个
    refractory = max(1, int(cfg.get('refractory_ms', 240) * fs / 1000.0))
    peaks = []
    for p in guarded:
        if peaks and p - peaks[-1] < refractory:
            if y[p] > y[peaks[-1]]:
                peaks[-1] = p
            continue
        peaks.append(p)
    return peaks


def rr_intervals(peaks, sample_rate):
    """RR 间期（ms），保留相邻关系，只标记不合生理范围的间期。

    过滤不能把序列「压平」：HRV 的相邻差分必须在同一条连续段内计算，
    否则会把跨过被剔除间期的两个 RR 当成相邻搏动，凭空制造变异。
    返回 dict：all（全部 RR）、values（有效 RR）、runs（连续有效段）、
    long_pause_count（>2 s 长间歇次数）、filtered_count（被剔除个数）。
    """
    fs = float(sample_rate)
    rr = [(peaks[i + 1] - peaks[i]) / fs * 1000.0 for i in range(len(peaks) - 1)]
    if not rr:
        return {'all': [], 'values': [], 'runs': [], 'long_pause_count': 0,
                'filtered_count': 0}
    median_rr = _median(rr)
    values, runs, current = [], [], []
    long_pause = filtered = 0
    for value in rr:
        if value > 2000.0:
            long_pause += 1
        if 0.35 * median_rr <= value <= 2.0 * median_rr and 250 <= value <= 2500:
            values.append(value)
            current.append(value)
        else:
            filtered += 1
            if current:
                runs.append(current)
                current = []
    if current:
        runs.append(current)
    return {'all': rr, 'values': values, 'runs': runs,
            'long_pause_count': long_pause, 'filtered_count': filtered}


def hrv_metrics(rr_ms):
    """时域 HRV：平均心率、SDNN、RMSSD、pNN50、RR 变异系数。

    接受 rr_intervals 的返回结构（优先）或普通 RR 列表。SDNN/RMSSD/pNN50
    只在最长连续有效段内计算，避免跨过被剔除间期。
    """
    if isinstance(rr_ms, dict):
        values = list(rr_ms.get('values') or [])
        runs = [list(r) for r in (rr_ms.get('runs') or []) if r]
        long_pause = int(rr_ms.get('long_pause_count') or 0)
        filtered = int(rr_ms.get('filtered_count') or 0)
    else:
        values = list(rr_ms or [])
        runs = [values] if values else []
        long_pause = filtered = 0
    stats = {'count': len(values), 'mean_hr': None, 'sdnn_ms': None,
             'rmssd_ms': None, 'pnn50': None, 'rr_cv': None,
             'irregular_beat_ratio': None, 'long_pause_count': long_pause,
             'filtered_count': filtered}
    segment = max(runs, key=len) if runs else []
    if len(segment) < 3:
        return stats
    mean_rr = sum(segment) / len(segment)
    var = sum((v - mean_rr) ** 2 for v in segment) / (len(segment) - 1)
    sdnn = math.sqrt(var)
    diffs = [segment[i + 1] - segment[i] for i in range(len(segment) - 1)]
    rmssd = math.sqrt(sum(d * d for d in diffs) / len(diffs))
    pnn50 = sum(1 for d in diffs if abs(d) > 50) / len(diffs)
    irregular = sum(1 for d in diffs if abs(d) > 0.12 * mean_rr) / len(diffs)
    stats.update({
        'mean_hr': round(60000.0 / mean_rr, 1),
        'sdnn_ms': round(sdnn, 1),
        'rmssd_ms': round(rmssd, 1),
        'pnn50': round(pnn50, 3),
        'rr_cv': round(sdnn / mean_rr, 4) if mean_rr else None,
        'irregular_beat_ratio': round(irregular, 3),
    })
    return stats


def rhythm_screen(metrics, rules=None):
    """规则化的节律筛查（不是训练好的分类器，仅用于筛查提示）。"""
    rules = rules or DEFAULT_RULES
    cfg = rules.get('af_screen', {})
    # ≥2 s 的长间歇是临床事件，任何「节律看起来规整」的结论都不能抵消它：
    # 这里直接不出 normal（概率置 None，结论由 analyze 落 inconclusive）。
    if int(metrics.get('long_pause_count') or 0) > 0:
        return {'af_probability': None, 'irregular': None,
                'reason_codes': ['long_pause'],
                'method': 'rr-irregularity-v1', 'trained': False}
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
        # 与下面的纯 Python 分支同一语义：源序列和目标序列都按 n-1 个区间
        # 等距采样（首尾对齐）。原写法用 endpoint=False 的 n/length 步长，
        # 会截掉尾部或重复末点，两条分支对同一输入给出不同波形。
        src = np.linspace(0.0, float(n - 1), n)
        dst = np.linspace(0.0, float(n - 1), length)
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
    if rr_dev is None and similarity is None:
        # 有基线但两边没有任何可比值（缺 rr_cv 或形态维度不匹配）：
        # 不能据此判 normal，否则「没比过」会被当成「一致」。
        return {'available': True, 'conclusion': 'inconclusive',
                'confidence': 0.0, 'rr_deviation': None, 'morph_similarity': None,
                'message': '基线数据不完整，无法比对，建议重新建立基线'}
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
def _empty_metrics(r_peaks=0, hrv=None, screen=None):
    """拒绝 / 未完成分析时的固定 metrics 结构，调用方无需分支判断键是否存在。"""
    return {
        'r_peaks': r_peaks,
        'hrv': hrv if hrv is not None else {},
        'rhythm_screen': screen if screen is not None else {},
        'morphology_dims': 0,
    }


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
        'metrics': _empty_metrics(),
        'baseline_comparison': None,
        'message': quality['message'],
        'model_status': 'screening_rule_based',
        # 校验阶段的插值等提示必须透传，否则调用方看不到数据被修补过
        'warnings': list(validated.get('warnings') or []),
        # 即便被拒也给出 storage 骨架，入库方无需分支判断键是否存在
        'storage': {'sample_rate': STORAGE_SAMPLE_RATE, 'waveform': [],
                    'model_input': [], 'morphology': None},
    }
    if not quality['ok']:
        return result

    filtered, detrended = preprocess(signal, fs)
    peaks = detect_r_peaks(detrended, fs, rules=rules)
    rr = rr_intervals(peaks, fs)
    stats = hrv_metrics(rr)
    hr = stats.get('mean_hr')
    hr_range = rules.get('quality', {}).get('rpeak_hr_range', [30, 220])
    long_pause = int(stats.get('long_pause_count') or 0)
    if long_pause:
        # 长间歇是独立的临床事件：即使平均心率正常也必须显式标记，
        # 否则「3 s 停搏仍报未见异常」会静默放过需要复查的情况。
        quality['flags'] = list(dict.fromkeys(quality['flags'] + ['long_pause']))
    if len(peaks) < 4 or hr is None or not (hr_range[0] <= hr <= hr_range[1]):
        quality['ok'] = False
        quality['flags'] = list(dict.fromkeys(quality['flags'] + ['low_rpeak_quality']))
        result.update({
            'status': 'rejected', 'quality': quality,
            'message': 'R 峰识别不稳定，请保持静止、贴合电极后重测',
            'metrics': _empty_metrics(r_peaks=len(peaks), hrv=stats),
        })
        return result

    screen = rhythm_screen(stats, rules=rules)
    morph = morphology_template(detrended, peaks, fs)
    comparison = compare_with_baseline(stats, morph, baseline, rules=rules)
    cfg = rules.get('af_screen', {})
    prob = screen['af_probability']
    if long_pause:
        conclusion = 'inconclusive'
    elif prob is None:
        conclusion = 'inconclusive'
    elif prob >= cfg.get('suspected_threshold', 0.70):
        conclusion = 'suspected_af'
    elif prob >= cfg.get('inconclusive_threshold', 0.40):
        conclusion = 'inconclusive'
    else:
        conclusion = 'normal'
    if conclusion == 'normal' and comparison.get('conclusion') == 'changed':
        conclusion = 'inconclusive'

    message = {
        'normal': '未见明显节律异常（筛查结果，不能替代医生判读）',
        'inconclusive': '节律特征不典型，建议按提示复核或就医',
        'suspected_af': '检测到节律不规整（疑似），请尽快由医生判读',
    }[conclusion]
    if long_pause:
        message = (f'检测到 {long_pause} 次长间歇（>2 s），'
                   '平均心率不能代表节律安全，请尽快复核或就医')
    result.update({
        'status': 'analyzed',
        'conclusion': conclusion,
        'af_probability': prob,
        'confidence': round(0.55 + 0.4 * min(1.0, stats['count'] / 20.0), 3),
        'metrics': _empty_metrics(r_peaks=len(peaks), hrv=stats, screen=screen),
        'baseline_comparison': comparison,
        'message': message,
        'storage': {
            'sample_rate': STORAGE_SAMPLE_RATE,
            'waveform': [round(v, 4) for v in resample(filtered, fs, STORAGE_SAMPLE_RATE)],
            'model_input': model_input(signal, fs, filtered=filtered),
            'morphology': morph,
        },
    })
    return result
