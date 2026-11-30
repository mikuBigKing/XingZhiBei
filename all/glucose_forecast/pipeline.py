# -*- coding: utf-8 -*-
"""推理管线：采样点 → 习惯画像 → 特征 → 未来 3 小时预测曲线。

口径与训练工程一致（gfc/model.py + gfc/service.py）：
- 锚点 = 最新一个 5 分钟网格点；
- 模型预测的是「未来 h 分钟相对个人习惯基线的残差」，输出时加回基线；
- 历史不足 habit_min_days 时回退到训练期群体先验（population prior），冷启动也能出曲线；
- 在线偏差校正沿用 service.py：近 24 小时快照的预测残差中位数 × 0.2，应用时 ±15 mg/dL。

本模块只做纯计算，不读写数据库；数据库编排见 all/glucose_forecast_core.py。
"""
from __future__ import annotations

import time
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

from . import features as F
from .habit import HabitProfile
from .model import GlobalModel, population_habit
from .series import CgmSeries, MealEvent, build_grid, detect_meal_events, samples_to_frame

# 与训练端一致的默认参数；可被 Django settings（GLUCOSE_FORECAST_*）覆盖
DEFAULT_CONFIG: Dict[str, object] = {
    "warn_thr": 70.0,             # 低血糖阈值（实际值或预测最低值）
    "remind_thr": 80.0,           # 预测提醒阈值
    "curve_step_min": 5,          # 曲线输出步长（分钟）
    "feature_window_min": 12 * 60,  # 特征只用最近 12 小时，避免长数组拖慢推理
    "habit_window_days": 14,      # 习惯画像回看天数
    "habit_min_days": 3,          # 至少这么多天才用个人画像，否则用群体先验
    "bias_gain": 0.2,             # 在线偏差校正增益
    "bias_clip_mgdl": 15.0,       # 偏差应用上限
    "stale_min": 60,              # 最新采样点超过该分钟数视为数据过期
}

DISCLAIMER = ("本曲线为模型估计值，仅作趋势提示，不构成诊断或治疗建议；"
              "低血糖处置请遵循医生方案，出现意识模糊立即就医。")


class ForecastUnavailable(Exception):
    """历史不足、数据过期等可预期原因，调用方转成 200 + status=unavailable。"""

    def __init__(self, reason: str, message: str, **extra):
        super().__init__(message)
        self.reason = reason
        self.message = message
        self.extra = extra

    def as_dict(self) -> Dict:
        return {"status": "unavailable", "reason": self.reason,
                "message": self.message, **self.extra}


def _cfg(config: Optional[Dict] = None) -> Dict:
    cfg = dict(DEFAULT_CONFIG)
    if config:
        cfg.update({k: v for k, v in config.items() if v is not None})
    # 曲线点数 / 0..180 分钟是硬契约（37 点、步长 5）：运维把步长改成 7 会让曲线
    # 停在 175 分钟并破坏 horizons 与 pred_min_eta_min 的语义，非法值回退默认。
    step = int(cfg["curve_step_min"])
    if step <= 0 or 180 % step:
        step = int(DEFAULT_CONFIG["curve_step_min"])
    cfg["curve_step_min"] = step
    return cfg


def segments_from_samples(samples: Sequence[Tuple[object, float]],
                          *, max_interp_min: int = 30,
                          max_gap_min: int = 60,
                          min_segment_hours: float = 2.0):
    """采样点 → (连续段列表, 原始 DataFrame)。线上对缺口更宽容（60 分钟才切段）。"""
    df = samples_to_frame(samples)
    if df.empty:
        return [], df
    return build_grid(df, max_interp_min=max_interp_min,
                      max_gap_min=max_gap_min,
                      min_segment_hours=min_segment_hours), df


def fit_habit(segments: Sequence[CgmSeries]) -> Optional[HabitProfile]:
    """用历史连续段拟合个人习惯画像（日周期基线 + 进餐时段分布）。"""
    if not segments:
        return None
    events = [detect_meal_events(seg) for seg in segments]
    return HabitProfile.fit(segments, events_per_segment=events)


def habit_to_dict(habit: HabitProfile) -> Dict:
    return habit.to_dict()


def habit_from_dict(payload: Dict) -> HabitProfile:
    return HabitProfile.from_dict(payload)


def population_prior(model: GlobalModel) -> HabitProfile:
    """训练期个体习惯的聚合先验（冷启动用；无习惯时退化为常量基线）。"""
    return population_habit(model.habits)


def predict(model: GlobalModel, pid: str, habit: HabitProfile,
            series: CgmSeries, *, bias: float = 0.0,
            config: Optional[Dict] = None) -> Dict:
    """对一段连续 CGM 的最新时刻出预测；返回可直接 JSON 化的 dict。"""
    cfg = _cfg(config)
    t0 = time.perf_counter()
    i = len(series.glucose) - 1
    if i < F.MIN_HISTORY_STEPS:
        need = F.MIN_HISTORY_STEPS * 5
        raise ForecastUnavailable(
            "insufficient_history",
            f"连续血糖历史不足：至少需要 {need} 分钟，当前只有 {i * 5} 分钟",
            n_steps=int(i + 1), required_steps=int(F.MIN_HISTORY_STEPS + 1))

    events: List[MealEvent] = detect_meal_events(series)
    feats = F.build_segment_features(series, habit, events)
    anchors = model.predict_point(pid, feats, i, offset=0.0)
    if not anchors:
        raise ForecastUnavailable("prediction_failed", "模型未产生预测结果")

    corr = float(np.clip(bias, -cfg["bias_clip_mgdl"], cfg["bias_clip_mgdl"]))
    anchors = {int(h): float(v) + corr for h, v in anchors.items()}
    current = float(series.glucose[i])
    curve = [[int(t), float(v), float(band)]
             for t, v, band in model.curve(current, anchors,
                                           step_min=int(cfg["curve_step_min"]))]
    # pred_min 只在 t>0 的曲线里取最小值：当前值就是最低点时 eta=0 会生成
    # 「预计 0 分钟后最低降至 X」这种自相矛盾的原因说明（P2-06）。
    body = curve[1:] or curve
    vals = np.array([c[1] for c in body], dtype=float)
    j = int(np.argmin(vals))
    pred_min, eta_min = float(vals[j]), int(body[j][0])
    pred_max = float(vals.max())

    warn, remind = float(cfg["warn_thr"]), float(cfg["remind_thr"])
    reasons: List[str] = []
    if current < warn:
        reasons.append(f"当前血糖 {current:.0f} mg/dL 已低于 {warn:.0f} mg/dL")
    if pred_min < warn:
        reasons.append(f"预计 {eta_min} 分钟后最低降至 {pred_min:.0f} mg/dL（低于 {warn:.0f}）")
    elif pred_min < remind:
        reasons.append(f"预计 {eta_min} 分钟后降至 {pred_min:.0f} mg/dL（低于 {remind:.0f}）")

    if current < warn or pred_min < warn:
        risk = "HIGH"
    elif pred_min < remind:
        risk = "MEDIUM"
    else:
        risk = "LOW"

    warning = reminder = suggestion = ""
    if current < warn:
        warning = (f"当前血糖 {current:.0f} mg/dL 已低于 {warn:.0f} mg/dL："
                   f"立即进食 15~20g 含糖食物，15 分钟后复测。")
    if risk in ("HIGH", "MEDIUM"):
        reminder = (f"预计约 {eta_min} 分钟后血糖可能降至 {pred_min:.0f} mg/dL"
                    f"（提醒阈值 {remind:.0f}），原因：{'；'.join(reasons) or '模型趋势'}。")
        if pred_min < 54:
            suggestion = "预计可能出现显著低血糖（<54 mg/dL）：提前补糖，必要时联系家属或医生。"
        elif eta_min <= 30:
            suggestion = "下降较快，30 分钟内可能偏低：先补 15g 碳水，避免空腹运动。"
        else:
            suggestion = "1~3 小时内偏低：下一餐前适当加餐，夜间注意复测。"

    n = int(i + 1)
    slope30 = float((series.glucose[i] - series.glucose[i - 6]) / 30.0) if i >= 6 else 0.0
    return {
        "status": "success",
        "anchor_at": series.ts[i].to_pydatetime(),
        "current_value": round(current, 1),
        "curve": curve,
        "horizons": {int(h): round(float(v), 1) for h, v in anchors.items()},
        "pred_min": round(pred_min, 1),
        "pred_min_eta_min": eta_min,
        "pred_max": round(pred_max, 1),
        "risk_level": risk,
        "risk_reasons": reasons,
        "warning": warning,
        "reminder": reminder,
        "suggestion": suggestion,
        "slope30_mgdl_per_min": round(slope30, 3),
        "n_steps": n,
        "habit_source": "unknown",   # 由 core 覆盖
        "bias": round(float(bias), 2),
        "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
        "step_min": int(cfg["curve_step_min"]),
        "disclaimer": DISCLAIMER,
    }
