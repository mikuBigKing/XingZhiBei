# -*- coding: utf-8 -*-
"""CGM 数据层：采样点 → 5 分钟网格 → 连续段 → 进餐事件。

从本地训练工程「血糖预测模型/gfc/data.py」移植，去掉 OhioT1DM XML / 归档读取，
只保留线上推理链路需要的部分。**网格、插值上限、进餐检测参数与训练端保持完全
一致**：这些口径一旦漂移，特征分布就会偏移，模型输出会系统性失真。

时间约定：本模块处理的时刻一律是**本地时间且不带时区**（naive），由调用方
（all/glucose_forecast_core.py）用 Django 的 timezone.localtime() 转换。
习惯画像的 96 个 15 分钟桶按本地时钟切分，用 UTC 会让"早上 8 点"错位 8 小时。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import List, Sequence, Tuple

import numpy as np
import pandas as pd

GRID = "5min"
STEP_MIN = 5               # 网格步长（分钟）
BIN_MIN = 15               # 习惯画像时间分辨率
STEPS_PER_BIN = BIN_MIN // STEP_MIN


@dataclass
class CgmSeries:
    """一段连续 CGM（无超过 max_gap_min 的缺口），按 5 分钟网格排列。"""
    ts: pd.DatetimeIndex
    glucose: np.ndarray
    segment_id: int = 0

    def __len__(self) -> int:
        return len(self.glucose)


@dataclass
class MealEvent:
    """由 CGM 曲线自动检测到的进餐事件（因果：detected_idx 之后才可见）。"""
    onset_idx: int          # 估计的进食起点（数组下标）
    detected_idx: int       # 算法真正识别到的位置，比 onset 晚约 10~20 分钟
    ts: pd.Timestamp
    rise: float = 0.0       # onset 之后 180 分钟内的升幅（用于习惯统计）


def samples_to_frame(samples: Sequence[Tuple[object, float]]) -> pd.DataFrame:
    """把 [(本地 naive datetime, mg/dL), ...] 转成 build_grid 需要的 DataFrame。"""
    rows = [(pd.Timestamp(ts), float(value)) for ts, value in samples
            if value is not None and np.isfinite(float(value))]
    df = pd.DataFrame(rows, columns=["ts", "glucose"])
    return df.dropna().sort_values("ts").reset_index(drop=True)


def build_grid(df: pd.DataFrame,
               max_interp_min: int = 30,
               max_gap_min: int = 35,
               min_segment_hours: float = 2.0) -> List[CgmSeries]:
    """把不规则采样重采样到 5 分钟网格，并切出连续段。

    - 对不超过 max_interp_min 的空缺做时间插值（CGM 偶发丢点）；
    - 剩余缺口视为中断（> max_gap_min），在此切段；
    - 过短的段（< min_segment_hours）丢弃，避免脏数据参与预测。
    """
    df = df.dropna().sort_values("ts").reset_index(drop=True)
    if len(df) < 12:
        return []
    g = df.set_index("ts")["glucose"].astype(float)
    g = g.resample(GRID).mean()
    # 允许容忍的缺口由 max_gap_min 决定；max_interp_min 只是单次插值步数下限。
    # 原实现只用 max_interp_min，导致 31–59 分钟丢点被切段（文档承诺 60 分钟才切）。
    tol_min = max(int(max_interp_min), int(max_gap_min))
    limit_steps = max(1, int(tol_min // STEP_MIN))
    g = g.interpolate(method="time", limit=limit_steps, limit_area="inside")

    idx = g.index
    arr = g.to_numpy(dtype=float)
    segs: List[CgmSeries] = []
    n = len(arr)
    i = 0
    sid = 0
    # predict 需要 MIN_HISTORY_STEPS+1 个点（120 分钟=25 点），段短于此值白算一遍
    min_len = int(min_segment_hours * 60 / STEP_MIN) + 1
    while i < n:
        while i < n and not np.isfinite(arr[i]):
            i += 1
        j = i
        while j < n and np.isfinite(arr[j]):
            j += 1
        if j - i >= min_len:
            segs.append(CgmSeries(ts=pd.DatetimeIndex(idx[i:j]),
                                  glucose=arr[i:j].copy(), segment_id=sid))
            sid += 1
        i = j
    return segs


def detect_meal_events(series: CgmSeries,
                       slope_thresh: float = 0.8,
                       rise_thresh: float = 15.0,
                       refractory_min: int = 120) -> List[MealEvent]:
    """从 CGM 曲线检测进餐事件（与训练端同一套启发式）。

    判据：全窗口 15 分钟斜率 >= slope_thresh，且相对过去 60 分钟最低点升幅
    >= rise_thresh；同一事件在 refractory_min 内不重复触发，onset 回溯到局部低点。
    只使用历史信息，避免训练/推理口径不一致。
    """
    g = series.glucose
    n = len(g)
    if n < 12:
        return []
    slope15 = np.full(n, np.nan)
    slope15[3:] = (g[3:] - g[:-3]) / 15.0
    rmin = pd.Series(g).rolling(13, min_periods=3).min().to_numpy()
    rise = g - rmin

    events: List[MealEvent] = []
    last_detected = -10 ** 9
    for i in range(6, n):
        if not np.isfinite(slope15[i]) or not np.isfinite(rise[i]):
            continue
        if slope15[i] < slope_thresh or rise[i] < rise_thresh:
            continue
        if (i - last_detected) < refractory_min // STEP_MIN:
            continue
        k = i
        while k > 0 and g[k - 1] <= g[k] + 0.6:
            k -= 1
        peak = g[i:min(n, i + 36)].max() if i + 1 < n else g[i]
        events.append(MealEvent(onset_idx=int(k), detected_idx=int(i),
                                ts=series.ts[k], rise=float(peak - g[k])))
        last_detected = i
    return events
