"""房颤 Ensemble DNN 训练脚本（与线上推理口径一致的唯一训练入口）。

口径（必须与 all/af_model.py、all/core/views.py 完全一致）：
    - 输入：600 点 PPG 信号（不足补零 / 超出截断，由推理侧保证）
    - 结构：SimpleDNNModel（见 all/af_model.py，训练与推理共用）
    - 集成：3 个随机种子 (42, 53, 71) 独立训练，推理取 sigmoid 均值，阈值 0.5
    - 产物：all/models/dnn_model_seed_{42,53,71}.pth（含 model_state_dict 与训练元数据）

数据来源（两选一）：
    1. 真实标注数据：设置 AF_DATA_DIR 指向目录，内含 normal/ 与 af/ 两个子目录，
       每文件一条一维信号（.npy 或纯数值文本），长度 ≥100 点。
    2. 默认合成数据：内置生理启发式 PPG 仿真（窦性=规律 RR + 重搏波；
       房颤=RR 不规则 + 搏幅变异 + 重搏波消失），仅用于管线验证，
       产物 data 字段标记 synthetic-v1，不能作为临床有效性证据。

质量闸门：集成测试集 AUC < 0.90 时拒绝写入权重并退出（保护线上权重）。

用法（在 all/ 目录下）：
    python train_af.py                 # 合成数据训练 + 评估
    AF_DATA_DIR=<真实数据目录> python train_af.py
"""
import os
import sys
import time
from pathlib import Path

import numpy as np
import torch
from sklearn.metrics import accuracy_score, confusion_matrix, roc_auc_score

BASE_DIR = Path(__file__).resolve().parent          # all/
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from af_model import SimpleDNNModel  # noqa: E402  结构单一来源

MODEL_DIR = Path(os.environ.get('AF_MODEL_DIR', BASE_DIR / 'models'))
DATA_DIR = os.environ.get('AF_DATA_DIR', '')
SEEDS = (42, 53, 71)
FS = 50            # 合成信号采样率 Hz
N_POINTS = 600     # 与线上推理一致
AUC_GATE = 0.90
N_SAMPLES_PER_CLASS = int(os.environ.get('AF_N_PER_CLASS', '1500'))
EPOCHS = int(os.environ.get('AF_EPOCHS', '15'))
DATA_TAG = 'real:' + DATA_DIR if DATA_DIR else 'synthetic-v1'


# ============================================================
# 数据：真实目录加载 或 内置合成仿真
# ============================================================
def _normalize(x):
    """归一化到 ±5 量级（线上解析器要求数值在 -10~10 之间）。"""
    peak = np.max(np.abs(x))
    return (x / peak * 5.0) if peak > 0 else x


def load_real_data(data_dir):
    """AF_DATA_DIR/{normal,af}/ 下逐文件读取一维信号，截断/补零到 600 点。"""
    xs, ys = [], []
    for label, sub in ((0, 'normal'), (1, 'af')):
        folder = Path(data_dir) / sub
        if not folder.is_dir():
            raise FileNotFoundError(f'缺少子目录: {folder}')
        for f in sorted(folder.iterdir()):
            if f.suffix == '.npy':
                sig = np.load(f).ravel().astype(float)
            else:
                sig = np.loadtxt(f, delimiter=',')
            sig = np.asarray(sig, dtype=float).ravel()
            if len(sig) < 100:
                continue
            sig = np.pad(sig, (0, max(0, N_POINTS - len(sig))))[:N_POINTS]
            xs.append(_normalize(sig))
            ys.append(label)
    if not xs:
        raise RuntimeError(f'{data_dir} 下没有可用信号文件')
    return np.array(xs), np.array(ys)


def _pgg_beat_wave(t, beat_times, amps, dicrotic):
    """由搏动时刻叠加高斯搏动波；dicrotic=True 时加重搏波。"""
    x = np.zeros_like(t)
    for bt, amp in zip(beat_times, amps):
        x += amp * np.exp(-0.5 * ((t - bt) / 0.12) ** 2)
        if dicrotic:
            x += 0.25 * amp * np.exp(-0.5 * ((t - bt - 0.28) / 0.10) ** 2)
    return x


def gen_normal(rng):
    """窦性心律：RR 规律、搏幅稳定、有重搏波、心率 60-90。"""
    rr = 60.0 / rng.uniform(60, 90)
    t_beat, beats, amps = 0.3, [], []
    while t_beat < N_POINTS / FS:
        beats.append(t_beat)
        amps.append(1.0 + 0.03 * rng.standard_normal())
        t_beat += rr * (1 + 0.01 * rng.standard_normal())
    t = np.arange(N_POINTS) / FS
    x = _pgg_beat_wave(t, beats, amps, dicrotic=True)
    x += 0.05 * rng.standard_normal(N_POINTS)
    x += 0.05 * np.sin(2 * np.pi * t / (N_POINTS / FS))
    return _normalize(x)


def gen_af(rng):
    """房颤：RR 不规则（不规则中的不规则）、搏幅变异、重搏波消失、心率 70-110。"""
    base_rr = 60.0 / rng.uniform(70, 110)
    t_beat, beats, amps = 0.3, [], []
    while t_beat < N_POINTS / FS:
        beats.append(t_beat)
        amps.append(rng.uniform(0.7, 1.3))
        t_beat += base_rr * max(0.55, 1 + 0.13 * rng.standard_normal())
    t = np.arange(N_POINTS) / FS
    x = _pgg_beat_wave(t, beats, amps, dicrotic=False)
    x += 0.06 * rng.standard_normal(N_POINTS)
    return _normalize(x)


def load_data():
    if DATA_DIR:
        return load_real_data(DATA_DIR)
    rng = np.random.default_rng(2026)
    xs, ys = [], []
    for _ in range(N_SAMPLES_PER_CLASS):
        xs.append(gen_normal(rng)); ys.append(0)
        xs.append(gen_af(rng));     ys.append(1)
    return np.array(xs), np.array(ys)


# ============================================================
# 训练 / 评估 / 保存
# ============================================================
def train_one_seed(X_tr, y_tr, seed):
    torch.manual_seed(seed)
    np.random.seed(seed)
    model = SimpleDNNModel()
    opt = torch.optim.Adam(model.parameters(), lr=1e-3)
    loss_fn = torch.nn.BCEWithLogitsLoss()
    X_t = torch.FloatTensor(X_tr)
    y_t = torch.FloatTensor(y_tr)
    n = len(X_t)
    for epoch in range(EPOCHS):
        model.train()
        perm = torch.randperm(n)
        for i in range(0, n, 64):
            idx = perm[i:i + 64]
            opt.zero_grad()
            out = model(X_t[idx])
            loss = loss_fn(out, y_t[idx])
            loss.backward()
            opt.step()
        print(f'  seed={seed} epoch {epoch + 1}/{EPOCHS} loss={loss.item():.4f}')
    model.eval()
    return model


def evaluate(models, X, y):
    with torch.no_grad():
        X_t = torch.FloatTensor(X)
        probs = np.mean([
            torch.sigmoid(m(X_t)).numpy() for m in models
        ], axis=0)
    pred = (probs > 0.5).astype(int)
    return {
        'accuracy': accuracy_score(y, pred),
        'auc': roc_auc_score(y, probs),
        'confusion': confusion_matrix(y, pred).tolist(),
        'probs': probs,
    }


def main():
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    print(f'数据来源: {DATA_TAG}')
    X, y = load_data()
    print(f'样本: {len(X)}（正常 {(y == 0).sum()} / 房颤 {(y == 1).sum()}），'
          f'每段 {N_POINTS} 点 @ {FS}Hz')

    idx = np.random.default_rng(7).permutation(len(X))
    cut = int(len(X) * 0.8)
    tr, te = idx[:cut], idx[cut:]
    X_tr, y_tr, X_te, y_te = X[tr], y[tr], X[te], y[te]
    print(f'训练 {len(tr)} / 独立测试 {len(te)}\n')

    models = []
    for seed in SEEDS:
        print(f'训练 seed={seed} ...')
        models.append(train_one_seed(X_tr, y_tr, seed))

    print('\n==============================')
    print('集成模型 · 独立测试集评估')
    print('==============================')
    m = evaluate(models, X_te, y_te)
    print(f"准确率: {m['accuracy']:.4f}   AUC: {m['auc']:.4f}")
    print(f"混淆矩阵 [[TN FP] [FN TP]]: {m['confusion']}")

    if m['auc'] < AUC_GATE:
        print(f'\n[拒绝写入] 集成 AUC {m["auc"]:.4f} 低于闸门 {AUC_GATE}，'
              f'线上权重未被改动。请检查数据或训练配置。')
        return 2

    for seed, model in zip(SEEDS, models):
        path = MODEL_DIR / f'dnn_model_seed_{seed}.pth'
        torch.save({
            'model_state_dict': model.state_dict(),
            'seed': seed,
            'trained_by': 'all/train_af.py',
            'data': DATA_TAG,
            'n_train': len(tr),
            'n_test': len(te),
            'test_accuracy': round(m['accuracy'], 4),
            'test_auc': round(m['auc'], 4),
            'trained_at': time.strftime('%Y-%m-%d %H:%M:%S'),
        }, path)
        print(f'已写入: {path}')

    print('\n后续步骤：')
    print('  1. python tests/check_models.py --refresh   # 更新 manifest 哈希')
    print('  2. python tests/check_models.py             # 人工核对登记')
    print('  3. 重启服务并运行 tests/smoke_test.py')
    if not DATA_DIR:
        print('  注意：本次为合成数据训练（synthetic-v1），仅证明管线可用；'
              '正式证据需 AF_DATA_DIR 接入真实标注数据集后重训。')
    return 0


if __name__ == '__main__':
    sys.exit(main())
