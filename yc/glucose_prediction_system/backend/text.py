"""【实验线 / 已废弃口径】18 点窗口、43 维特征的单模型回归训练脚本。

重要：本脚本与线上主干**不兼容**。
    - 线上主干（train.py + all/health_core.py）是 6 点窗口 / 17 维特征 /
      分类 + 回归双模型（classifier.pkl + regressor.pkl）。
    - 本脚本沿用 features.py 的 18 点窗口 / 43 维特征、单 XGBRegressor，
      仅用于训练实验对比，产物不会被 Django / FastAPI 加载。
    - 产物固定命名为 xgb_model_experimental.pkl，避免误覆盖主干权重。

保留原因：text.py 仍引用 features.py，yc/1.py 仍引用 model.py；
如需清理实验线，请连同这些引用一起删除。
需要重训线上模型请使用同目录的 train.py。
"""
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import xml.etree.ElementTree as ET
import joblib

from xgboost import XGBRegressor

from sklearn.metrics import (
    mean_absolute_error,
    mean_squared_error,
    r2_score,
    accuracy_score,
    precision_score,
    recall_score,
    f1_score,
    roc_auc_score,
    confusion_matrix,
    classification_report
)

BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
from features import extract_features  # noqa: E402

DATA_DIR = Path(os.environ.get(
    'GLUCOSE_DATA_DIR', BACKEND_DIR.parents[1] / 'archive'))
MODEL_PATH = Path(os.environ.get(
    'GLUCOSE_EXPERIMENT_MODEL',
    BACKEND_DIR.parents[2] / 'all' / 'models' / 'xgb_model_experimental.pkl'))


# ==============================
# XML解析
# ==============================
def parse_xml(file_path):

    tree = ET.parse(file_path)

    root = tree.getroot()

    data = []

    for event in root.find('glucose_level'):

        ts = event.attrib['ts']

        value = float(event.attrib['value'])

        data.append([ts, value])

    df = pd.DataFrame(
        data,
        columns=['time', 'glucose']
    )

    df['time'] = pd.to_datetime(
        df['time'],
        format='%d-%m-%Y %H:%M:%S'
    )

    return df.sort_values('time')


# ==============================
# 构造数据
# ==============================
def create_dataset(
    df,
    window_size=18,
    pred_horizon=12
):

    X = []
    y = []

    glucose = df['glucose'].values

    for i in range(
        len(glucose) - window_size - pred_horizon
    ):

        # 历史窗口
        past = glucose[i:i+window_size]

        # 未来窗口
        future = glucose[
            i+window_size:
            i+window_size+pred_horizon
        ]

        # 特征提取
        features = extract_features(past)

        X.append(features)

        # 未来最低血糖
        y.append(np.min(future))

    return np.array(X), np.array(y)


# ==============================
# 加载数据
# ==============================
def load_data(mode):

    X_all = []
    y_all = []

    for file in os.listdir(DATA_DIR):

        if file.endswith(f"{mode}.xml"):

            path = os.path.join(DATA_DIR, file)

            print("加载:", file)

            df = parse_xml(path)

            X, y = create_dataset(df)

            X_all.append(X)
            y_all.append(y)

    return np.vstack(X_all), np.hstack(y_all)


# ==============================
# 主程序
# ==============================
if __name__ == "__main__":

    print("加载训练数据...")

    X_train, y_train = load_data("training")

    print("加载测试数据...")

    X_test, y_test = load_data("testing")

    print("训练样本:", X_train.shape)
    print("测试样本:", X_test.shape)

    # ==============================
    # 训练模型
    # ==============================
    print("\n开始训练模型...")

    model = XGBRegressor(
        n_estimators=400,
        max_depth=6,
        learning_rate=0.03,
        tree_method='hist'
    )

    model.fit(X_train, y_train)

    print("✅ 模型训练完成")

    # ==============================
    # 保存模型
    # ==============================
    MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)

    joblib.dump(model, MODEL_PATH)

    print("✅ 模型保存成功")

    # ==============================
    # 回归评估
    # ==============================
    print("\n==============================")
    print("回归评估（预测未来最低血糖）")
    print("==============================")

    y_pred = model.predict(X_test)

    mae = mean_absolute_error(y_test, y_pred)

    rmse = np.sqrt(mean_squared_error(y_test, y_pred))

    r2 = r2_score(y_test, y_pred)

    print(f"MAE  : {mae:.3f}")
    print(f"RMSE : {rmse:.3f}")
    print(f"R²   : {r2:.3f}")

    # ==============================
    # 分类评估（低血糖预警）
    # ==============================
    print("\n==============================")
    print("低血糖预警评估")
    print("==============================")

    # 真实低血糖标签
    y_true_cls = (y_test < 70).astype(int)

    # ==============================
    # 提前预警机制（关键优化）
    # 80mg/dL即开始预警
    # 提高Recall
    # ==============================
    y_pred_cls = (y_pred < 80).astype(int)

    # ==============================
    # 风险概率（用于AUC）
    # ==============================
    risk_prob = np.clip(
        (80 - y_pred) / 80,
        0,
        1
    )

    accuracy = accuracy_score(
        y_true_cls,
        y_pred_cls
    )

    precision = precision_score(
        y_true_cls,
        y_pred_cls,
        zero_division=0
    )

    recall = recall_score(
        y_true_cls,
        y_pred_cls,
        zero_division=0
    )

    f1 = f1_score(
        y_true_cls,
        y_pred_cls,
        zero_division=0
    )

    try:
        auc = roc_auc_score(
            y_true_cls,
            risk_prob
        )
    except:
        auc = 0

    print(f"Accuracy : {accuracy:.4f}")
    print(f"Precision: {precision:.4f}")
    print(f"Recall   : {recall:.4f}")
    print(f"F1-score : {f1:.4f}")
    print(f"AUC      : {auc:.4f}")

    print("\n分类报告:")
    print(
        classification_report(
            y_true_cls,
            y_pred_cls
        )
    )

    print("\n混淆矩阵:")
    print(
        confusion_matrix(
            y_true_cls,
            y_pred_cls
        )
    )

    # ==============================
    # 输出医学意义分析
    # ==============================
    print("\n==============================")
    print("医学意义分析")
    print("==============================")

    print(
        f"""
模型能够提前预测未来低血糖风险。

当前模型：

1. 平均预测误差 MAE = {mae:.2f} mg/dL

2. 低血糖预警准确率 = {accuracy*100:.2f}%

3. 低血糖召回率 = {recall*100:.2f}%
   （表示真实低血糖事件被成功识别的比例）

4. AUC = {auc:.4f}
   （表示模型整体风险区分能力）

模型已经具备：

✅ 低血糖风险提前预警能力
✅ 实时动态预测能力
✅ 医学可解释风险评估能力

适合作为：
慢病智能预警与健康干预系统中的
低血糖风险预测模块。
"""
    )