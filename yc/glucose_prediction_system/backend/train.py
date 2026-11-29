"""血糖双模型训练脚本（与线上主干口径一致的唯一训练入口）。

口径（必须与 all/health_core.py 完全一致）：
    - 窗口 6 个历史点（30 分钟 @5min 采样）
    - 特征 17 维：6 原始值 + 5 一阶差分 + mean/std/min/max + 线性斜率 + 末点变化率
    - 标签：未来 12 点（60 分钟）内最低血糖 < 70 为分类正例；回归目标为该最低值
    - 产物：classifier.pkl（XGBClassifier）+ regressor.pkl（XGBRegressor）

产物默认写入 all/models/，即 Django 主系统与 FastAPI 预警服务共同加载的位置。
同目录的 text.py 是 18 点窗口 / 43 维特征的**实验线**，其权重
与线上 17 维模型不兼容，请勿用它覆盖本脚本产出的两个文件。

用法（在任意工作目录下均可）：
    python yc/glucose_prediction_system/backend/train.py
    GLUCOSE_DATA_DIR=<archive 目录> GLUCOSE_MODEL_DIR=<模型输出目录> python train.py
"""
import os
import xml.etree.ElementTree as ET
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.metrics import (classification_report, mean_absolute_error,
                             mean_squared_error, r2_score, roc_auc_score)
from xgboost import XGBClassifier, XGBRegressor

BACKEND_DIR = Path(__file__).resolve().parent
# backend -> glucose_prediction_system -> yc -> manbing/manbing
REPO_DIR = BACKEND_DIR.parents[2]
DATA_DIR = Path(os.environ.get(
    'GLUCOSE_DATA_DIR', BACKEND_DIR.parents[1] / 'archive'))
MODEL_DIR = Path(os.environ.get(
    'GLUCOSE_MODEL_DIR', REPO_DIR / 'all' / 'models'))

WINDOW_SIZE = 6
PRED_HORIZON = 12
THRESHOLD = 70


# ============================================================
# XML 解析（OhioT1DM 风格：training-*.xml / testing-*.xml）
# ============================================================
def parse_xml(file_path):
    root = ET.parse(file_path).getroot()
    data = []
    for event in root.find('glucose_level'):
        data.append([event.attrib['ts'], float(event.attrib['value'])])
    df = pd.DataFrame(data, columns=['time', 'glucose'])
    df['time'] = pd.to_datetime(df['time'], format='%d-%m-%Y %H:%M:%S')
    return df.sort_values('time')


# ============================================================
# 特征工程：17 维，与 health_core.extract_glucose_features 一致
# ============================================================
def extract_features(past):
    past = np.asarray(past, dtype=float)
    diff = np.diff(past)
    features = list(past)
    features.extend(diff)
    features.extend([np.mean(past), np.std(past), np.min(past), np.max(past)])
    features.append(np.polyfit(range(len(past)), past, 1)[0])
    features.append(past[-1] - past[-2])
    return np.array(features)


def create_dataset(df, window_size=WINDOW_SIZE,
                   pred_horizon=PRED_HORIZON, threshold=THRESHOLD):
    X, y_cls, y_reg = [], [], []
    glucose = df['glucose'].values
    for i in range(len(glucose) - window_size - pred_horizon):
        past = glucose[i:i + window_size]
        future = glucose[i + window_size:i + window_size + pred_horizon]
        future_min = np.min(future)
        X.append(extract_features(past))
        y_cls.append(1 if future_min < threshold else 0)
        y_reg.append(future_min)
    return np.array(X), np.array(y_cls), np.array(y_reg)


def load_data(mode):
    files = sorted(f for f in DATA_DIR.iterdir()
                   if f.name.endswith(f'{mode}.xml'))
    if not files:
        raise FileNotFoundError(
            f'{DATA_DIR} 下没有找到 *{mode}.xml；'
            f'可通过 GLUCOSE_DATA_DIR 指定数据集目录'
        )
    parts = []
    for file in files:
        print('读取:', file.name)
        parts.append(create_dataset(parse_xml(file)))
    return (np.vstack([p[0] for p in parts]),
            np.hstack([p[1] for p in parts]),
            np.hstack([p[2] for p in parts]))


# ============================================================
# 训练 / 评估 / 保存
# ============================================================
def main():
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    print(f'数据目录: {DATA_DIR}')
    print(f'模型输出: {MODEL_DIR}')

    print('\n加载训练数据...')
    X_train, y_train_cls, y_train_reg = load_data('training')
    print('\n加载测试数据...')
    X_test, y_test_cls, y_test_reg = load_data('testing')
    print('\n训练集:', X_train.shape, ' 测试集:', X_test.shape)

    pos_weight = (len(y_train_cls[y_train_cls == 0])
                  / max(len(y_train_cls[y_train_cls == 1]), 1))

    print('\n训练分类模型...')
    classifier = XGBClassifier(
        n_estimators=400, max_depth=6, learning_rate=0.03,
        subsample=0.8, colsample_bytree=0.8,
        eval_metric='logloss', scale_pos_weight=pos_weight,
        random_state=42,
    )
    classifier.fit(X_train, y_train_cls)

    print('训练回归模型...')
    regressor = XGBRegressor(
        n_estimators=400, max_depth=6, learning_rate=0.03,
        subsample=0.8, colsample_bytree=0.8,
        objective='reg:squarederror', random_state=42,
    )
    regressor.fit(X_train, y_train_reg)

    print('\n==============================')
    print('分类模型评估')
    print('==============================')
    print(classification_report(y_test_cls, classifier.predict(X_test)))
    print('AUC:', roc_auc_score(
        y_test_cls, classifier.predict_proba(X_test)[:, 1]))

    print('\n==============================')
    print('回归模型评估')
    print('==============================')
    y_pred_reg = regressor.predict(X_test)
    print('MAE :', round(mean_absolute_error(y_test_reg, y_pred_reg), 3))
    print('RMSE:', round(np.sqrt(mean_squared_error(y_test_reg, y_pred_reg)), 3))
    print('R²  :', round(r2_score(y_test_reg, y_pred_reg), 3))

    clf_path = MODEL_DIR / 'classifier.pkl'
    reg_path = MODEL_DIR / 'regressor.pkl'
    joblib.dump(classifier, clf_path)
    joblib.dump(regressor, reg_path)
    print(f'\n模型保存完成：\n  {clf_path}\n  {reg_path}')
    print('注意：写入的是线上主干权重，重启 Django / FastAPI 后生效。')


if __name__ == '__main__':
    main()
