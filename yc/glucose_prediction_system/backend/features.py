# 【训练实验线专用 · 运行主线不使用】
# 本文件是 18 点窗口 / 43 维特征版本，仅被 text.py 训练脚本引用。
# 运行主线的 6 点窗口 / 17 维特征工程在 all/health_core.py::extract_glucose_features，
# Django 与 FastAPI 共用该实现。两者维度不同，切勿混用。
import numpy as np


def extract_features(past):

    diff = np.diff(past)

    features = []

    # 原始血糖
    features.extend(past)

    # 差分特征
    features.extend(diff)

    # 统计特征
    features.extend([
        np.mean(past),
        np.std(past),
        np.min(past),
        np.max(past)
    ])

    # 趋势斜率
    slope = np.polyfit(range(len(past)), past, 1)[0]
    features.append(slope)

    # 最近变化
    if len(diff) >= 3:
        features.extend(diff[-3:])
    else:
        features.extend([0, 0, 0])

    return np.array(features, dtype=np.float32)