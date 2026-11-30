# -*- coding: utf-8 -*-
"""习惯画像：日周期基线、进餐时段分布、餐后响应尺度。

画像只使用"训练期历史"构建；线上按天增量更新。所有时间特征都是 24 小时周期，
因此能表达"用户习惯在 13:00 吃饭"这类周期性规律。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional

import numpy as np
import pandas as pd

BINS_PER_DAY = 96          # 15 分钟一格
MIN_PER_DAY = 1440


def _circ_smooth(arr: np.ndarray, kernel=(1, 2, 3, 2, 1), passes: int = 2) -> np.ndarray:
    k = np.asarray(kernel, dtype=float)
    k = k / k.sum()
    pad = len(k) // 2
    a = arr.astype(float).copy()
    for _ in range(passes):
        ext = np.concatenate([a[-pad:], a, a[:pad]])
        a = np.convolve(ext, k, mode="valid")
    return a


def _fill_nan_circular(arr: np.ndarray) -> np.ndarray:
    a = arr.copy()
    if np.all(~np.isfinite(a)):
        return np.full_like(a, np.nanmean(a) if np.isfinite(a).any() else 120.0)
    idx = np.arange(len(a))
    good = np.isfinite(a)
    # 用环形最近邻 + 线性插值填洞
    ext_x = np.concatenate([idx[good] - len(a), idx[good], idx[good] + len(a)])
    ext_y = np.concatenate([a[good], a[good], a[good]])
    return np.interp(idx, ext_x, ext_y)


@dataclass
class HabitProfile:
    """单个用户的习惯画像（可序列化为 json）。"""
    baseline_bins: np.ndarray                     # (96,) 日周期基线血糖
    meal_prob_bins: np.ndarray                    # (96,) 各时段"每小时出现进餐"的相对强度
    meal_centers_min: List[int]                   # 习惯进餐时刻（当天分钟数，升序）
    response_scale: float                         # 餐后上升幅度中位数
    n_days: int = 0
    n_events: int = 0

    # ---------- 构建 ----------
    @classmethod
    def fit(cls, segments, main_meal_ts=None, events_per_segment=None,
            meal_types=None) -> "HabitProfile":
        """构建习惯画像。

        - baseline：训练期各 15 分钟桶内血糖中位数（环形平滑），表示"典型一天"的血糖曲线；
        - meal_prob / meal_centers：优先用"自报主餐（早/午/晚）"的时刻统计，因为自动检测
          会混入加餐与低血糖纠正而失真；没有自报餐时退化为检测事件；
        - response_scale：检测到的进餐事件所引起上升幅度的中位数，用于告警提示文案的量级。
        """
        vals: List[List[float]] = [[] for _ in range(BINS_PER_DAY)]
        dates = set()
        rises: List[float] = []
        for seg in segments:
            mins = (seg.ts.hour.to_numpy() * 60 + seg.ts.minute.to_numpy())
            bids = np.clip((mins // 15).astype(int), 0, BINS_PER_DAY - 1)
            for b in np.unique(bids):
                vals[b].extend(seg.glucose[bids == b].tolist())
            for t in seg.ts:
                dates.add(t.date())
        for events in (events_per_segment or []):
            for e in events:
                rises.append(e.rise)

        baseline = np.array([np.median(v) if len(v) >= 3 else np.nan for v in vals], dtype=float)
        baseline = _circ_smooth(_fill_nan_circular(baseline))

        meal_times: List[pd.Timestamp] = []
        if main_meal_ts is not None and len(main_meal_ts) > 0:
            meal_times = [pd.Timestamp(t) for t in main_meal_ts]
        elif events_per_segment:
            meal_times = [e.ts for events in events_per_segment for e in events]

        counts = np.zeros(BINS_PER_DAY, dtype=float)
        for t in meal_times:
            counts[min(int((t.hour * 60 + t.minute) // 15), BINS_PER_DAY - 1)] += 1
        n_days = max(1, len(dates))
        meal_prob = _circ_smooth(counts / n_days, kernel=(1, 2, 1), passes=1)
        centers = cls._find_centers(meal_prob, min_gap_min=120)
        response_scale = float(np.median(rises)) if rises else 40.0
        return cls(baseline_bins=baseline, meal_prob_bins=meal_prob,
                   meal_centers_min=centers, response_scale=response_scale,
                   n_days=len(dates), n_events=len(meal_times))

    @staticmethod
    def _find_centers(meal_prob: np.ndarray, thresh_ratio: float = 0.35,
                      min_gap_min: int = 90) -> List[int]:
        if not np.isfinite(meal_prob).any() or meal_prob.max() <= 0:
            return []
        thr = meal_prob.max() * thresh_ratio
        order = np.argsort(-meal_prob)
        chosen: List[int] = []
        for b in order:
            if meal_prob[b] < thr:
                break
            minute = int(b * 15 + 7)
            if all(abs(minute - c) >= min_gap_min for c in chosen):
                chosen.append(minute)
        return sorted(chosen)

    # ---------- 查询（向量化） ----------
    @staticmethod
    def _bins(minute_of_day: np.ndarray) -> np.ndarray:
        return np.clip((np.asarray(minute_of_day) // 15).astype(int), 0, BINS_PER_DAY - 1)

    def baseline_at(self, minute_of_day: np.ndarray) -> np.ndarray:
        return self.baseline_bins[self._bins(minute_of_day)]

    def meal_prob_at(self, minute_of_day: np.ndarray) -> np.ndarray:
        return self.meal_prob_bins[self._bins(minute_of_day)]

    def future_meal_prob_max(self, minute_of_day: np.ndarray, horizon_min: float) -> np.ndarray:
        """未来 horizon 分钟内习惯进餐概率的最大值（环状，避免段尾边界缺失）。"""
        bins = np.asarray(self.meal_prob_bins, dtype=float)
        nb = len(bins)
        win = max(1, int(round(horizon_min / 15.0)))
        pad = np.concatenate([bins, bins[:win]])
        if len(pad) >= win + 1:
            rolled = np.lib.stride_tricks.sliding_window_view(pad, win + 1).max(axis=1)[:nb]
        else:
            rolled = bins
        return rolled[self._bins(minute_of_day)]

    def next_meal_in(self, minute_of_day: np.ndarray, horizon_min: float) -> np.ndarray:
        """返回从给定时刻到最近一个习惯进餐时刻的分钟数（不在 horizon 内则为 NaN）。"""
        m = np.asarray(minute_of_day, dtype=float)
        out = np.full_like(m, np.nan)
        for c in self.meal_centers_min:
            d = (c - m) % MIN_PER_DAY
            d = np.where(d <= 0, d + MIN_PER_DAY, d)
            cand = np.where(d <= horizon_min, d, np.nan)
            out = np.where(np.isnan(out), cand, np.minimum(out, cand))
        return out

    # ---------- 序列化 ----------
    def to_dict(self) -> Dict:
        return {
            "baseline_bins": [round(float(x), 3) for x in self.baseline_bins],
            "meal_prob_bins": [round(float(x), 5) for x in self.meal_prob_bins],
            "meal_centers_min": [int(x) for x in self.meal_centers_min],
            "response_scale": float(self.response_scale),
            "n_days": int(self.n_days), "n_events": int(self.n_events),
        }

    @classmethod
    def from_dict(cls, d: Dict) -> "HabitProfile":
        return cls(baseline_bins=np.array(d["baseline_bins"], dtype=float),
                   meal_prob_bins=np.array(d["meal_prob_bins"], dtype=float),
                   meal_centers_min=[int(x) for x in d["meal_centers_min"]],
                   response_scale=float(d["response_scale"]),
                   n_days=int(d.get("n_days", 0)), n_events=int(d.get("n_events", 0)))

    def summary(self) -> Dict:
        b = self.baseline_bins
        return {
            "baseline_min": round(float(np.nanmin(b)), 1),
            "baseline_max": round(float(np.nanmax(b)), 1),
            "meal_centers": [self._fmt(m) for m in self.meal_centers_min],
            "response_scale": round(self.response_scale, 1),
            "n_days": self.n_days, "n_events": self.n_events,
        }

    @staticmethod
    def _fmt(minute: int) -> str:
        return "%02d:%02d" % (minute // 60, minute % 60)
