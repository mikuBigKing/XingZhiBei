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

import model_registry  # noqa: E402
from ecg import risk as risk_engine  # noqa: E402
from ecg import signal as ecg_signal  # noqa: E402

problems = []

# 必须显式传入登记过的文件路径，否则 load_rules() 只返回内置默认值，
# 「规则文件损坏/篡改」会被默认值掩盖（原冒烟测试的假绿缺陷）。
rules_path = model_registry.checked_path('ecg_quality_rules.json')
rules, source = ecg_signal.load_rules(rules_path)
print(f'心电规则: {source}')
if str(rules_path) != str(source):
    problems.append(f'心电规则未从登记文件加载: {source}')
if not rules.get('quality') or not rules.get('af_screen'):
    problems.append('心电规则缺少 quality / af_screen 段')

model_path = model_registry.checked_path('risk30_logistic.json')
model, model_source = risk_engine.load_model(model_path)
print(f'风险模型: {model_source} version={model.get("version")} '
      f'trained={risk_engine.has_trained_weights(model)}')
if str(model_path) != str(model_source):
    problems.append(f'风险模型未从登记文件加载: {model_source}')
if not model.get('version'):
    problems.append('风险模型缺少 version')
if len(model.get('weights', {})) != len(risk_engine.FEATURE_ORDER):
    problems.append('风险模型权重维度与 FEATURE_ORDER 不一致')
if risk_engine.has_trained_weights(model):
    print('提示：风险模型已带训练权重，请确认评估口径')

if problems:
    print('冒烟失败：' + '；'.join(problems))
    sys.exit(1)
print('冒烟通过')
