# -*- coding: utf-8 -*-
"""SiamAF 推理适配层（权重：all/models/af_siamaf_final.pt）。

定位
----
这是**外部预训练**的单导联心电分类模型：上游 SiamAF 在院内床旁 ECG/PPG 数据上
自监督预训练，权重以 MIT 许可发布（版权声明见 all/ecg/siamaf_model.py）。
它在本系统里只作为规则筛查之外的**第二条证据**：

- 权重未在本系统的采集设备与目标人群上校准，跨域表现未知；
- 因此 `all/ecg/signal.py` 只允许它做「安全升级」：规则结论 normal 且模型概率
  >= ESCALATE_THRESHOLD 时升级为 inconclusive；
- 不会用它直接判疑似房颤，也不会用它把疑似房颤降级（筛查系统的红线：宁可多复核，
  不可漏报）。

接口
----
predict(signal, sample_rate) -> dict
    输入：已滤波的 mV 波形（任意采样率，时长 >= MIN_DURATION_S 秒）
    输出：status = 'ok' / 'insufficient_duration' / 'unusable_signal' /
          'model_unavailable'，成功时附 probability / label / input_seconds 等。
load_model()          严格加载（哈希不符直接抛错），供测试与 /health 探针使用。
reset_cache()         清空进程内缓存（测试用；生产不调用）。
"""
from __future__ import annotations

import logging
import threading

try:  # numpy 在 requirements.txt 中是必选依赖，仍保留兜底
    import numpy as np
except Exception:  # pragma: no cover
    np = None

try:
    import torch
except Exception:  # pragma: no cover - 依赖损坏时整体降级为不可用
    torch = None

logger = logging.getLogger(__name__)

MODEL_FILE = 'af_siamaf_final.pt'
MODEL_NAME = 'SiamAF-Res34SimSiam'
MODEL_SOURCE = 'external_pretrained'
MODEL_VERSION = 1
INPUT_POINTS = 2400          # 上游固定输入：30 s @ 80 Hz 等效点数
MAX_SECONDS = 30             # 超过 30 s 只取末尾 30 s（与上游训练片段一致）
MIN_DURATION_S = 20          # 少于 20 s 不推理：片段太短，概率不可信
AF_THRESHOLD = 0.5           # 模型侧「判为房颤」的阈值（仅用于 label）
ESCALATE_THRESHOLD = 0.80    # 管线侧「升级为 inconclusive」的保守阈值

_lock = threading.Lock()
_model = None
_load_error = None
_loaded = False


def _load():
    global _model, _load_error, _loaded
    with _lock:
        if _loaded:
            return _model
        _loaded = True
        if torch is None:
            _load_error = 'torch 未安装'
            return None
        try:
            import model_registry  # all/ 目录在 Django / FastAPI 的 sys.path 上
            path = model_registry.checked_path(MODEL_FILE)
            from .siamaf_model import SiamAFNet
            state = torch.load(str(path), map_location='cpu', weights_only=True)
            if isinstance(state, dict) and not any(
                    isinstance(v, torch.Tensor) for v in state.values()):
                # 兼容 {epoch, state_dict, ...} 形式的封装检查点
                state = state.get('state_dict') or state
            cleaned = {(k[7:] if k.startswith('module.') else k): v
                       for k, v in state.items()}
            model = SiamAFNet()
            model.load_state_dict(cleaned, strict=True)
            model.eval()
            _model = model
        except Exception as exc:  # pragma: no cover - 依赖/文件异常
            _load_error = f'{type(exc).__name__}: {exc}'
            logger.warning('SiamAF 权重加载失败，分类模型降级不可用: %s', _load_error)
            _model = None
        return _model


def load_model():
    """严格加载权重；不可用时抛 RuntimeError（附带原因），不静默返回 None。"""
    model = _load()
    if model is None:
        raise RuntimeError(f'SiamAF 权重不可用：{_load_error or "未知原因"}')
    return model


def reset_cache():
    """清空进程内模型缓存（测试专用）。"""
    global _model, _load_error, _loaded
    with _lock:
        _model = None
        _load_error = None
        _loaded = False


def is_available():
    return _load() is not None


def _result(status, **kwargs):
    data = {
        'status': status,
        'model_file': MODEL_FILE,
        'model_name': MODEL_NAME,
        'model_source': MODEL_SOURCE,
        'model_version': MODEL_VERSION,
        'trained': True,
        'probability': None,
        'label': None,
        'input_points': INPUT_POINTS,
        'input_seconds': None,
        'threshold': AF_THRESHOLD,
        'escalate_threshold': ESCALATE_THRESHOLD,
        'note': '外部预训练权重，未在本系统设备/人群上校准；仅作筛查证据，不构成诊断',
    }
    data.update(kwargs)
    return data


def _to_float_list(signal):
    if np is not None:
        arr = np.asarray(signal, dtype='float64').ravel()
        return arr
    return [float(v) for v in signal]


def _model_input(arr):
    """重采样到 2400 点并 min-max 归一到 [0, 1]；幅值恒定时返回 None。"""
    if arr is None or arr.size < 2:
        return None
    if not np.all(np.isfinite(arr)):
        arr = np.nan_to_num(arr, nan=0.0, posinf=0.0, neginf=0.0)
    src = np.arange(arr.size, dtype='float64')
    dst = np.linspace(0.0, float(arr.size - 1), INPUT_POINTS)
    res = np.interp(dst, src, arr)
    span = float(res.max() - res.min())
    if span < 1e-8:
        return None
    return ((res - res.min()) / span).astype('float32')


def predict(signal, sample_rate):
    """对已滤波的单导联心电做房颤 2 分类，返回带状态的结构化结果。"""
    fs = float(sample_rate or 0)
    if fs <= 0:
        return _result('unusable_signal', message='采样率无效')
    if np is None:  # pragma: no cover
        return _result('model_unavailable', message='numpy 未安装，无法推理')
    arr = _to_float_list(signal)
    if arr.size == 0:
        return _result('unusable_signal', message='波形为空')

    duration = arr.size / fs
    if duration < MIN_DURATION_S:
        return _result('insufficient_duration', input_seconds=round(duration, 2),
                       message=(f'波形时长 {duration:.1f}s，不足分类模型要求的 '
                                f'{MIN_DURATION_S}s，不做模型判定'))

    max_len = int(round(MAX_SECONDS * fs))
    if arr.size > max_len:
        arr = arr[-max_len:]
    model_input = _model_input(arr)
    if model_input is None:
        return _result('unusable_signal', message='波形幅值恒定，无法归一化')

    model = _load()
    if model is None:
        return _result('model_unavailable',
                       message=f'分类模型不可用：{_load_error or "未知原因"}')
    try:
        with torch.no_grad():
            batch = torch.from_numpy(model_input).view(1, 1, -1).float()
            logits = model(batch)
            probs = torch.softmax(logits, dim=1)[0].tolist()
    except Exception as exc:  # pragma: no cover - 推理异常按不可用处理
        return _result('model_unavailable',
                       message=f'模型推理失败：{type(exc).__name__}: {exc}')

    probability = round(float(probs[1]), 6)
    label = 'af' if probability >= AF_THRESHOLD else 'normal'
    return _result(
        'ok',
        probability=probability,
        label=label,
        label_text='房颤（疑似）' if label == 'af' else '未见房颤',
        input_seconds=round(arr.size / fs, 2),
        sample_rate=fs,
    )
