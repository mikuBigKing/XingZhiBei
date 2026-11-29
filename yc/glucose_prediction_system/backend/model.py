# 【已废弃 · 训练/脚手架实验线，运行主线不使用】
# xgb_model.pkl 是 text.py 用 18 点窗口 / 43 维训练的产物，与运行主线
# （6 点窗口 / 17 维，classifier.pkl + regressor.pkl）不兼容，误加载会报维度错误。
# 合并后服务统一使用 all/health_core.py；本文件仅供 yc/1.py 脚手架与训练实验追溯。
from pathlib import Path

import joblib

# 仓库内唯一的实验线权重位置（all/models/manifest.json 标记为 experimental_legacy）。
# 不再用相对路径指向已移除的 yc/glucose_prediction_system/models/ 重复副本。
MODEL_PATH = str(
    Path(__file__).resolve().parents[2] / 'all' / 'models' / 'xgb_model.pkl'
)


def load_model():

    model = joblib.load(MODEL_PATH)

    print("✅ 模型加载成功")

    return model


def predict(model, features):

    pred = float(model.predict([features])[0])

    # 风险概率映射
    prob = max(0, min(1, (90 - pred) / 30))

    return pred, prob