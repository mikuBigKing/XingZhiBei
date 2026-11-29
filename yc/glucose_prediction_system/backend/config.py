# 【已废弃 · 训练实验线，运行主线不使用】
# 合并后后端 main.py 统一引用共享主干 all/health_core.py 与 all/models/ 下的
# classifier.pkl + regressor.pkl（6 点窗口 / 17 维）。本文件指向的 model.pkl 并不存在，
# 且其 18 点窗口 / 43 维口径与运行主线不兼容，切勿在服务进程中导入。
# 仅保留供 text.py 训练实验追溯使用。
from pathlib import Path

# 仅作实验占位：该权重文件不存在，也不应被运行主线加载。
MODEL_PATH = str(Path(__file__).resolve().parents[2] / 'all' / 'models' / 'model_experimental.pkl')
