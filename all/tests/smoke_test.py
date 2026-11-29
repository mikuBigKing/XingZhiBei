# -*- coding: utf-8 -*-
"""冒烟脚本：不建库、不起服务，只验证规则与风险模型资产可加载。

替代 README 第 8 节提到的 tests/smoke_test.py（原文件在快照中缺失），
覆盖新增的 30 分钟风险模型与心电质量规则。
"""
import os
import sys
from pathlib import Path

ALL_DIR = Path(__file__).resolve().parents[1]
if str(ALL_DIR) not in sys.path:
    sys.path.insert(0, str(ALL_DIR))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'chronic_disease.settings')
os.environ.setdefault('DJANGO_DEBUG', '1')
os.environ.setdefault('DJANGO_SECRET_KEY', 'tests-only-key')

import django  # noqa: E402

django.setup()

from ecg import risk as risk_engine  # noqa: E402
from ecg import signal as ecg_signal  # noqa: E402

problems = []

rules, source = ecg_signal.load_rules()
print(f'心电规则: {source}')
if not rules.get('quality') or not rules.get('af_screen'):
    problems.append('心电规则缺少 quality / af_screen 段')

model, model_source = risk_engine.load_model()
print(f'风险模型: {model_source} version={model.get("version")} '
      f'trained={risk_engine.has_trained_weights(model)}')
if len(model.get('weights', {})) != len(risk_engine.FEATURE_ORDER):
    problems.append('风险模型权重维度与 FEATURE_ORDER 不一致')
if risk_engine.has_trained_weights(model):
    print('提示：风险模型已带训练权重，请确认评估口径')

if problems:
    print('冒烟失败：' + '；'.join(problems))
    sys.exit(1)
print('冒烟通过')
