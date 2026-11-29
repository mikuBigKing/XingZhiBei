# -*- coding: utf-8 -*-
"""模型层：群体模型（Ridge + 梯度提升 的线性混合）× 每位用户的习惯画像。

设计取舍（详见 reports 中的说明）：
1. 只用 6 位受试者、每位约 2000 个样本时，**群体线性模型 + 个体习惯特征** 明显优于
   单人黑盒模型（数据量差 6 倍）。因此线上只维护一套"群体模型"，个体差异由
   HabitProfile（日周期基线、习惯餐点）与实时状态特征表达；
2. 线性项负责外推与均值回归（30~180 分钟的基本形状），梯度提升项负责非线性修正；
   两者权重在验证集上按步长搜索；
3. 目标为"相对习惯基线的残差"，因此模型天然输出周期性预测，偏离习惯时由实时特征校正。
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

import joblib
import numpy as np

from . import features as F
from .series import CgmSeries, MealEvent
from .habit import HabitProfile

try:
    from sklearn.ensemble import HistGradientBoostingRegressor
    from sklearn.linear_model import Ridge
    from sklearn.preprocessing import StandardScaler
except Exception as e:  # pragma: no cover
    raise ImportError("需要 scikit-learn: pip install scikit-learn==1.9.1") from e

HGBR_PARAMS = dict(max_iter=400, learning_rate=0.05, max_leaf_nodes=31,
                   min_samples_leaf=20, l2_regularization=0.5, max_bins=128,
                   early_stopping=False, random_state=42)
RIDGE_ALPHAS = (0.3, 1.0, 3.0, 10.0, 30.0, 100.0, 300.0, 1000.0)
MODEL_VERSION = "1.0"


# ---------------------------------------------------------------- 工具
def robust_sigma(resid: np.ndarray) -> float:
    r = np.asarray(resid, dtype=float)
    r = r[np.isfinite(r)]
    if len(r) < 10:
        return 30.0
    mad = np.median(np.abs(r - np.median(r)))
    return float(max(5.0, 1.4826 * mad))


def build_feats(habit: HabitProfile, segments: Sequence[CgmSeries],
                events_per_segment: Sequence[Sequence[MealEvent]]) -> List[Dict]:
    return [F.build_segment_features(s, habit, e) for s, e in zip(segments, events_per_segment)]


def stack_features(feats_list: List[Dict], h: int) -> Optional[Dict[str, np.ndarray]]:
    """按步长 h 把多段特征拼成矩阵，返回 X/y/baseline_next/g。"""
    Xs, ys, Bs, gs = [], [], [], []
    for f in feats_list:
        X, y, idx = F.assemble_xy(f, h)
        if len(X) == 0:
            continue
        Xs.append(X); ys.append(y)
        Bs.append(f["per_h"][h]["baseline_next"][idx])
        gs.append(f["base"]["g"][idx])
    if not Xs:
        return None
    return {"X": np.vstack(Xs), "y": np.concatenate(ys),
            "B_next": np.concatenate(Bs), "g": np.concatenate(gs)}


@dataclass
class HorizonModel:
    """单个步长的混合模型：标准化 Ridge + 梯度提升，按验证集搜索混合权重。"""
    h: int
    scaler: StandardScaler
    ridge: Ridge
    hgbr: HistGradientBoostingRegressor
    w_hgb: float
    sigma: float
    feature_names: List[str]
    val_mae: float
    alpha: float

    def predict(self, X: np.ndarray) -> np.ndarray:
        lin = self.ridge.predict(self.scaler.transform(X))
        gb = self.hgbr.predict(X)
        return (1.0 - self.w_hgb) * lin + self.w_hgb * gb


@dataclass
class GlobalModel:
    horizons: Tuple[int, ...]
    models: Dict[int, HorizonModel]
    habits: Dict[str, HabitProfile]
    offsets: Dict[str, float] = field(default_factory=dict)
    meta: Dict = field(default_factory=dict)

    # ---------------- 训练 ----------------
    @classmethod
    def train(cls, patients: Sequence[Dict],
              horizons: Sequence[int] = F.HORIZONS_MIN) -> "GlobalModel":
        """patients: [{'pid','fit_segments','fit_events','val_segments','val_events',
                       'habit_segments','habit_events','main_meal_ts'}]"""
        habits: Dict[str, HabitProfile] = {}
        fit_feats: List[Dict] = []
        val_feats: List[Dict] = []
        for p in patients:
            hp = HabitProfile.fit(p["habit_segments"], p.get("main_meal_ts"),
                                  p.get("habit_events"))
            habits[p["pid"]] = hp
            fit_feats.extend(build_feats(hp, p["fit_segments"], p["fit_events"]))
            val_feats.extend(build_feats(hp, p["val_segments"], p["val_events"]))

        models: Dict[int, HorizonModel] = {}
        mu = {h: {} for h in horizons}
        for h in horizons:
            A = stack_features(fit_feats, h)
            V = stack_features(val_feats, h)
            X, y = A["X"], A["y"]
            Xv, yv = V["X"], V["y"]
            sc = StandardScaler().fit(X)
            best = (1e18, RIDGE_ALPHAS[0])
            for a in RIDGE_ALPHAS:
                r = Ridge(alpha=a).fit(sc.transform(X), y)
                e = float(np.mean(np.abs(r.predict(sc.transform(Xv)) - yv)))
                if e < best[0]:
                    best = (e, a)
            ridge = Ridge(alpha=best[1]).fit(sc.transform(X), y)
            hg = HistGradientBoostingRegressor(**HGBR_PARAMS).fit(X, y)
            lin_v = ridge.predict(sc.transform(Xv))
            gb_v = hg.predict(Xv)
            best_w = (1e18, 0.5)
            for w in np.arange(0.0, 1.0001, 0.05):
                e = float(np.mean(np.abs((1 - w) * lin_v + w * gb_v - yv)))
                if e < best_w[0]:
                    best_w = (e, float(w))
            w = best_w[1]
            resid_v = (1 - w) * lin_v + w * gb_v - yv
            models[h] = HorizonModel(h=h, scaler=sc, ridge=ridge, hgbr=hg,
                                     w_hgb=w, sigma=robust_sigma(resid_v),
                                     feature_names=F.feature_names(h),
                                     val_mae=best_w[0], alpha=float(best[1]))
            mu[h] = {"n_fit": int(len(y)), "n_val": int(len(yv)),
                     "alpha": float(best[1]), "w_hgb": w,
                     "val_mae": round(best_w[0], 2),
                     "sigma": round(models[h].sigma, 2)}
        # 个体水平偏移（用验证集残差中位数做在线前的静态校准）
        offsets = {pid: 0.0 for pid in habits}
        for pid in habits:
            pv = [p for p in patients if p["pid"] == pid][0]
            fv = build_feats(habits[pid], pv["val_segments"], pv["val_events"])
            errs = []
            for h in horizons:
                B = stack_features(fv, h)
                if B is None:
                    continue
                pred = models[h].predict(B["X"]) + B["B_next"]
                errs.append(pred - (B["y"] + B["B_next"]))
            offsets[pid] = float(np.median(np.concatenate(errs))) if errs else 0.0
        return cls(horizons=tuple(horizons), models=models, habits=habits,
                   offsets=offsets, meta={"per_horizon": mu, "version": MODEL_VERSION})

    # ---------------- 推理 ----------------
    def _rows(self, feats: Dict, h: int, positions: np.ndarray) -> np.ndarray:
        base = feats["base"]; per = feats["per_h"][h]
        cols = [base[f] for f in F.BASE_FEATURES] + [per[f] for f in F.PER_H_FEATURES]
        X = np.column_stack(cols).astype(float)[positions]
        # 有效位置（>=2h 历史）特征必然有限；此处仅作防御，避免任何 NaN 进入线性项
        return np.nan_to_num(X, nan=0.0, posinf=0.0, neginf=0.0)

    def predict_anchors(self, feats: Dict, positions: np.ndarray,
                        offset: float = 0.0) -> Dict[int, np.ndarray]:
        """返回 {h: 绝对血糖预测数组}。"""
        out: Dict[int, np.ndarray] = {}
        pos = np.asarray(positions, dtype=int)
        for h in self.horizons:
            B_next = feats["per_h"][h]["baseline_next"][pos]
            out[h] = self.models[h].predict(self._rows(feats, h, pos)) + B_next + offset
        return out

    def predict_point(self, pid: str, feats: Dict, i: int,
                      offset: Optional[float] = None) -> Dict[int, float]:
        if offset is None:
            offset = self.offsets.get(pid, 0.0)
        preds = self.predict_anchors(feats, np.array([i], dtype=int), offset)
        return {h: float(v[0]) for h, v in preds.items()}

    def curve(self, current_glucose: float, anchors: Dict[int, float],
              step_min: int = 5) -> List[Tuple[int, float, float]]:
        """5 分钟一条的 3 小时预测曲线 [(分钟, 血糖, 80% 半带宽)]。"""
        hs = [0] + sorted(anchors.keys())
        vs = [float(current_glucose)] + [float(anchors[h]) for h in hs[1:]]
        sig = [0.0] + [self.models[h].sigma for h in hs[1:]]
        out = []
        for t in range(0, max(hs) + 1, step_min):
            out.append((t, round(float(np.interp(t, hs, vs)), 1),
                        round(1.28 * float(np.interp(t, hs, sig)), 1)))
        return out

    # ---------------- 持久化 ----------------
    def save(self, dirpath: str) -> str:
        os.makedirs(dirpath, exist_ok=True)
        for h in self.horizons:
            joblib.dump(self.models[h], os.path.join(dirpath, "model_h%d.joblib" % h))
        meta = {
            "version": MODEL_VERSION,
            "horizons": list(self.horizons),
            "habits": {pid: hp.to_dict() for pid, hp in self.habits.items()},
            "offsets": self.offsets,
            "meta": self.meta,
        }
        with open(os.path.join(dirpath, "model_meta.json"), "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=2)
        return dirpath

    @classmethod
    def load(cls, dirpath: str) -> "GlobalModel":
        with open(os.path.join(dirpath, "model_meta.json"), encoding="utf-8") as f:
            meta = json.load(f)
        models = {}
        for h in meta["horizons"]:
            models[h] = joblib.load(os.path.join(dirpath, "model_h%d.joblib" % h))
        habits = {pid: HabitProfile.from_dict(d) for pid, d in meta["habits"].items()}
        return cls(horizons=tuple(meta["horizons"]), models=models, habits=habits,
                   offsets=meta.get("offsets", {}), meta=meta.get("meta", {}))

    # ---------------- 线上加载（项目内唯一合法入口） ----------------
    @classmethod
    def load_from_registry(cls, subdir: str = "glucose_forecast") -> "GlobalModel":
        """经 all/model_registry.py 校验 sha256/体积后加载线上权重。

        all/models/manifest.json 是唯一登记清单；任何文件缺失或哈希不符都会
        抛 RuntimeError 并拒绝加载，绝不静默降级到可疑权重。
        """
        import model_registry  # all/ 已在 sys.path（health_core 的同一约定）

        prefix = f"{subdir}/"
        with open(model_registry.checked_path(prefix + "model_meta.json"),
                  encoding="utf-8") as fh:
            meta = json.load(fh)
        models = {}
        for h in meta["horizons"]:
            models[int(h)] = joblib.load(
                model_registry.checked_path(prefix + "model_h%d.joblib" % int(h)))
        habits = {pid: HabitProfile.from_dict(d)
                  for pid, d in (meta.get("habits") or {}).items()}
        return cls(horizons=tuple(int(h) for h in meta["horizons"]),
                   models=models, habits=habits,
                   offsets=meta.get("offsets", {}), meta=meta.get("meta", {}))

    def size_kb(self, dirpath: str = "") -> float:
        if not dirpath or not os.path.isdir(dirpath):
            return 0.0
        return sum(os.path.getsize(os.path.join(dirpath, f))
                   for f in os.listdir(dirpath)) / 1024.0

    def summary(self) -> Dict:
        return {"version": MODEL_VERSION, "horizons": list(self.horizons),
                "patients": list(self.habits.keys()),
                "per_horizon": self.meta.get("per_horizon", {}),
                "offsets": {k: round(v, 2) for k, v in self.offsets.items()}}


# ---------------------------------------------------------------- 线上辅助
def population_habit(habits: Dict[str, HabitProfile]) -> HabitProfile:
    """把训练期多个受试者的习惯画像聚合成群体先验（冷启动回退）。

    - baseline：各受试者 96 桶基线的逐桶中位数（昼夜节律主形状）；
    - meal_prob：各受试者进餐概率的逐桶均值（群体常见进餐时段）；
    - response_scale：各受试者餐后升幅尺度的中位数。
    训练集没有习惯时退化为常量基线 110 mg/dL、无进餐先验，保证服务可启动。
    """
    if not habits:
        n_bins = 96
        return HabitProfile(
            baseline_bins=np.full(n_bins, 110.0),
            meal_prob_bins=np.zeros(n_bins),
            meal_centers_min=[],
            response_scale=40.0,
            n_days=1,
            n_events=0,
        )
    values = list(habits.values())
    n_bins = len(values[0].baseline_bins)
    baselines = np.vstack([np.asarray(hp.baseline_bins, dtype=float) for hp in values])
    baseline = np.nanmedian(baselines, axis=0)
    if not np.isfinite(baseline).all():
        fallback = float(np.nanmedian(baseline)) if np.isfinite(baseline).any() else 110.0
        baseline = np.where(np.isfinite(baseline), baseline, fallback)
    probs = np.vstack([np.asarray(hp.meal_prob_bins, dtype=float) for hp in values])
    meal_prob = np.nanmean(probs, axis=0)
    meal_prob = np.where(np.isfinite(meal_prob), meal_prob, 0.0)
    scales = [float(hp.response_scale) for hp in values if np.isfinite(hp.response_scale)]
    response_scale = float(np.median(scales)) if scales else 40.0
    if not np.isfinite(response_scale) or response_scale <= 0:
        response_scale = 40.0
    days = [int(hp.n_days) for hp in values if int(hp.n_days) > 0]
    return HabitProfile(
        baseline_bins=baseline,
        meal_prob_bins=meal_prob,
        meal_centers_min=HabitProfile._find_centers(meal_prob, min_gap_min=120),
        response_scale=response_scale,
        n_days=int(np.median(days)) if days else 1,
        n_events=0,
    )
