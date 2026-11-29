# -*- coding: utf-8 -*-
"""特征工程：把"当前状态 + 习惯画像 + 进餐状态"变成可训练/可推理的特征。

设计要点
- 所有特征都是因果的：时刻 t 只使用 t 及以前的数据（习惯画像除外，它来自历史训练期）。
- 预测目标不是绝对血糖，而是"相对习惯基线的残差"，因此模型天然具备周期性；
  当实际行为偏离习惯（例如提前吃饭），残差与进餐状态特征会把它纠正过来。
- 对每个预测步长 h（30~180 分钟）单独组织特征，包含 h 步长特有的基线增量、
  习惯进餐概率、冲突标记（"习惯餐点已提前发生"）。
"""
from __future__ import annotations

from typing import Dict, Iterable, List, Optional, Tuple

import numpy as np
import pandas as pd

from .series import CgmSeries, MealEvent, STEP_MIN
from .habit import HabitProfile

HORIZONS_MIN: Tuple[int, ...] = (30, 60, 90, 120, 150, 180)
MIN_HISTORY_STEPS = 24          # 至少 2 小时历史才出预测（最长滞后特征 120min）
MAX_LOOKBACK_MEAL_MIN = 300     # 进餐状态回看窗口


def _roll(x: np.ndarray, w: int, fn) -> np.ndarray:
    return fn(pd.Series(x).rolling(w, min_periods=2)).to_numpy()


def _shift(x: np.ndarray, k: int) -> np.ndarray:
    out = np.full_like(x, np.nan, dtype=float)
    if k > 0:
        out[k:] = x[:-k]
    elif k < 0:
        out[:k] = x[-k:]
    else:
        out[:] = x
    return out


def _angle(minute_of_day: np.ndarray, harmonics: int) -> List[np.ndarray]:
    feats = []
    for k in range(1, harmonics + 1):
        a = 2.0 * np.pi * k * minute_of_day / 1440.0
        feats.append(np.sin(a))
        feats.append(np.cos(a))
    return feats


def build_segment_features(series: CgmSeries, habit: HabitProfile,
                           events: List[MealEvent]) -> Dict:
    """返回该段所有点的基础特征与各 horizon 特征（数组长度 = 段长）。"""
    g = np.asarray(series.glucose, dtype=float)
    n = len(g)
    ts = series.ts
    minute_of_day = ts.hour.to_numpy() * 60 + ts.minute.to_numpy() + ts.second.to_numpy() / 60.0

    B = habit.baseline_at(minute_of_day)
    dev = g - B

    base: Dict[str, np.ndarray] = {}
    base["g"] = g
    base["baseline"] = B
    base["dev"] = dev

    slope15 = np.full(n, np.nan); slope15[3:] = (g[3:] - g[:-3]) / 15.0
    slope30 = np.full(n, np.nan); slope30[6:] = (g[6:] - g[:-6]) / 30.0
    slope60 = np.full(n, np.nan); slope60[12:] = (g[12:] - g[:-12]) / 60.0
    base["slope15"] = slope15
    base["slope30"] = slope30
    base["slope60"] = slope60
    base["accel"] = slope15 - slope30
    base["std60"] = _roll(g, 13, lambda s: s.std())
    base["range60"] = _roll(g, 13, lambda s: s.max() - s.min())
    base["dev_change30"] = dev - _shift(dev, 6)
    base["dev_change60"] = dev - _shift(dev, 12)
    # 自回归项：过去 30/60/120 分钟的水平，帮助模型学习"回到基线"的时间常数
    base["g_lag30"] = _shift(g, 6)
    base["g_lag60"] = _shift(g, 12)
    base["g_lag120"] = _shift(g, 24)
    base["dev_lag30"] = _shift(dev, 6)
    base["dev_lag60"] = _shift(dev, 12)
    base["dev_lag120"] = _shift(dev, 24)
    slope120 = np.full(n, np.nan)
    slope120[24:] = (g[24:] - g[:-24]) / 120.0
    base["slope120"] = slope120

    for i, feat in enumerate(_angle(minute_of_day, 2)):
        base["tod_%d" % i] = feat
    base["minute_of_day"] = minute_of_day

    # ---- 进餐状态（只使用已检测到的事件） ----
    onset_arr = np.array([e.onset_idx for e in events], dtype=int)
    det_arr = np.array([e.detected_idx for e in events], dtype=int)
    mins_since_detect = np.full(n, np.nan)
    mins_since_onset = np.full(n, np.nan)
    meal_rise = np.full(n, np.nan)
    meals_today = np.zeros(n, dtype=float)
    postprandial = np.zeros(n, dtype=float)
    day_key = np.array([t.date().toordinal() for t in ts])

    if len(det_arr):
        order = np.argsort(det_arr)
        det_sorted = det_arr[order]
        pos = np.searchsorted(det_sorted, np.arange(n), side="right") - 1
        has = pos >= 0
        det_idx = np.where(has, det_sorted[np.clip(pos, 0, len(det_sorted) - 1)], -1)
        # 找最近一次 onset
        on_sorted = np.sort(onset_arr)
        pos2 = np.searchsorted(on_sorted, np.arange(n), side="right") - 1
        has2 = pos2 >= 0
        on_idx = np.where(has2, on_sorted[np.clip(pos2, 0, len(on_sorted) - 1)], -1)

        d1 = np.where(has, (np.arange(n) - det_idx) * STEP_MIN, np.nan)
        mins_since_detect = np.where(d1 <= MAX_LOOKBACK_MEAL_MIN, d1, np.nan)
        d2 = np.where(has2, (np.arange(n) - on_idx) * STEP_MIN, np.nan)
        mins_since_onset = np.where(d2 <= MAX_LOOKBACK_MEAL_MIN, d2, np.nan)
        meal_rise = np.where(has2, g - g[np.clip(on_idx, 0, n - 1)], np.nan)
        postprandial = np.where(np.isfinite(d2) & (d2 <= 180), 1.0, 0.0)

        # 只统计「同一天且已经检测到」的进餐事件：原实现按日期累计全部事件，
        # 同一天上午的行会把晚上才发生的餐也算进去（前视泄漏），且逐日累加。
        det_pos = np.asarray(det_arr, dtype=int)
        det_day = day_key[det_pos]
        for row in range(n):
            meals_today[row] = float(np.count_nonzero(
                (det_day == day_key[row]) & (det_pos <= row)))

    # 缺失统一填哨兵值，并加"是否有近期进餐"标志位，保证训练/推理口径一致且矩阵全有限
    base["has_recent_detect"] = np.isfinite(mins_since_detect).astype(float)
    base["has_recent_onset"] = np.isfinite(mins_since_onset).astype(float)
    base["mins_since_detect"] = np.where(np.isfinite(mins_since_detect), mins_since_detect, 360.0)
    base["mins_since_onset"] = np.where(np.isfinite(mins_since_onset), mins_since_onset, 360.0)
    base["meal_rise"] = np.where(np.isfinite(meal_rise), meal_rise, 0.0)
    base["meals_today"] = meals_today
    base["postprandial"] = postprandial

    # ---- 各 horizon ----
    per_h: Dict[int, Dict[str, np.ndarray]] = {}
    for h in HORIZONS_MIN:
        k = h // STEP_MIN
        # 未来时刻的习惯基线：按"时刻 + h"在环状画像上取值，段尾也有效（线上推理必需）
        B_next = habit.baseline_at(np.mod(minute_of_day + h, 1440.0))
        per_h[h] = {
            "baseline_next": B_next,
            "baseline_delta": B_next - B,
        }
        # 习惯进餐概率（未来窗口内的最大值，环状计算）
        per_h[h]["habit_meal_prob"] = habit.future_meal_prob_max(minute_of_day, h)
        m2h = habit.next_meal_in(minute_of_day, h)
        per_h[h]["habit_meal_soon"] = np.isfinite(m2h).astype(float)
        per_h[h]["mins_to_habit_meal"] = np.where(np.isfinite(m2h), m2h, 999.0)
        conflict = np.where(np.isfinite(per_h[h]["mins_to_habit_meal"]) &
                            np.isfinite(mins_since_detect) & (mins_since_detect <= 120), 1.0, 0.0)
        per_h[h]["early_meal_conflict"] = conflict
        per_h[h]["target"] = _shift(g, -k) - B_next

    return {"base": base, "per_h": per_h, "minute_of_day": minute_of_day}


BASE_FEATURES = ["g", "baseline", "dev", "slope15", "slope30", "slope60", "accel",
                 "std60", "range60", "dev_change30", "dev_change60",
                 "g_lag30", "g_lag60", "g_lag120", "dev_lag30", "dev_lag60", "dev_lag120", "slope120",
                 "tod_0", "tod_1", "tod_2", "tod_3",
                 "has_recent_detect", "mins_since_detect", "has_recent_onset",
                 "mins_since_onset", "meal_rise", "meals_today", "postprandial"]
PER_H_FEATURES = ["baseline_next", "baseline_delta", "habit_meal_prob",
                  "habit_meal_soon", "mins_to_habit_meal", "early_meal_conflict"]


def feature_names(h: int) -> List[str]:
    return ["h%d_%s" % (h, f) for f in BASE_FEATURES] + \
           ["h%d_%s" % (h, f) for f in PER_H_FEATURES]


def assemble(feats: Dict, h: int) -> Tuple[np.ndarray, np.ndarray]:
    """把一段的特征按行拼成矩阵，返回 (X, 目标 y)，自动过滤缺失历史/目标的点。"""
    base = feats["base"]
    per = feats["per_h"][h]
    n = len(base["g"])
    cols = [base[f] for f in BASE_FEATURES] + [per[f] for f in PER_H_FEATURES]
    X = np.column_stack(cols).astype(float)
    y = per["target"].astype(float)
    valid = np.isfinite(base["g"]) & np.isfinite(y)
    hist_ok = np.isfinite(base["slope60"])
    idx = np.arange(n)
    valid &= (idx >= MIN_HISTORY_STEPS) & hist_ok
    return X[valid], y[valid], idx[valid]


def assemble_xy(feats: Dict, h: int):
    """同 assemble，但把特征矩阵做有限性兜底（哨兵已在特征层填好，这里再保险一次）。"""
    X, y, idx = assemble(feats, h)
    if len(X) and not np.isfinite(X).all():
        # 特征层已保证有效行全部有限；若仍出现 NaN（例如极端短段），用列中位数兜底
        col_med = np.nanmedian(X, axis=0)
        col_med = np.where(np.isfinite(col_med), col_med, 0.0)
        X = np.where(np.isfinite(X), X, np.broadcast_to(col_med, X.shape))
    return X, y, idx
