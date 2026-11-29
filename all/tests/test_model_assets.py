# -*- coding: utf-8 -*-
"""模型/规则资产与 manifest 登记一致性（含 required=false 的可选资产）。"""
import hashlib
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

from django.test import SimpleTestCase

import model_registry
import risk_core
from ecg import grading
from ecg import risk as risk_engine

ALL_DIR = Path(__file__).resolve().parents[1]

# ecg_quality_rules.json 是运行时必需（risk_core.ecg_rules 硬依赖），manifest 已改 required=true
OPTIONAL_ASSETS = ('xgb_model.pkl',)


class ManifestTests(SimpleTestCase):
    def test_manifest_schema_is_valid(self):
        self.assertEqual(model_registry.manifest_schema_errors(), [])

    def test_all_registered_assets_pass_including_optional(self):
        report = model_registry.verify(required_only=False)
        self.assertTrue(report['ok'], report['errors'])
        checked = {item['file'] for item in report['checked']}
        declared = {item['file'] for item in model_registry.load_manifest()['models']}
        self.assertEqual(checked, declared)
        for name in OPTIONAL_ASSETS:
            entry = model_registry.entry(name)
            self.assertIsNotNone(entry, name)
            self.assertFalse(entry.get('required', True), name)
            self.assertIn(name, checked)
        # 规则资产曾被误标 required=false：缺失时部署卡口放行、运行时全部 500
        self.assertTrue(model_registry.entry('ecg_quality_rules.json')['required'])

    def test_required_only_skips_optional_but_manifest_declares_them(self):
        report = model_registry.verify(required_only=True)
        self.assertTrue(report['ok'], report['errors'])
        names = {item['file'] for item in report['checked']}
        for name in OPTIONAL_ASSETS:
            self.assertNotIn(name, names)
        # 规则资产属必需，required_only 必须校验并包含它
        self.assertIn('ecg_quality_rules.json', names)
        self.assertEqual(model_registry.entry('ecg_quality_rules.json')['size'], 884)

    def test_optional_asset_corruption_is_detected(self):
        # 临时目录 + 空文件模拟可选资产被截断：大小不符必须报错
        meta = model_registry.entry('xgb_model.pkl')
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / 'xgb_model.pkl').write_bytes(b'x')
            with mock.patch.object(model_registry, 'MODELS_DIR', Path(tmp)):
                ok, err = model_registry.check_file('xgb_model.pkl')
        self.assertFalse(ok)
        self.assertIn('大小不符', err)
        self.assertGreater(meta['size'], 1)


class AssetLoadTests(SimpleTestCase):
    def test_risk_model_loaded_from_registered_file(self):
        model, source = risk_core.risk_model()
        self.assertEqual(Path(source).name, 'risk30_logistic.json')
        self.assertEqual(model['version'], 'risk30-prior-logistic-2026.11-v1')
        self.assertEqual(len(model['weights']), len(risk_engine.FEATURE_ORDER))

    def test_ecg_rules_loaded_from_registered_file(self):
        rules, source = risk_core.ecg_rules()
        self.assertEqual(Path(source).name, 'ecg_quality_rules.json')
        self.assertIn('quality', rules)
        self.assertIn('af_screen', rules)
        self.assertNotEqual(source, 'builtin')

    def test_default_config_is_valid(self):
        self.assertEqual(grading.validate_config(grading.DEFAULT_CONFIG), [])

    def test_manifest_digest_matches_file(self):
        meta = model_registry.entry('risk30_logistic.json')
        digest = hashlib.sha256((model_registry.MODELS_DIR / 'risk30_logistic.json')
                                .read_bytes()).hexdigest()
        self.assertEqual(digest, meta['sha256'])


class CheckScriptTests(SimpleTestCase):
    def _run(self, script):
        # 清掉测试进程注入的 settings：脚本必须能在干净环境独立跑（部署卡口前提）
        env = {k: v for k, v in os.environ.items()
               if k not in ('DJANGO_SETTINGS_MODULE', 'DJANGO_DEBUG', 'DJANGO_SECRET_KEY')}
        return subprocess.run([sys.executable, str(ALL_DIR / 'tests' / script)],
                              cwd=str(ALL_DIR), capture_output=True, text=True,
                              env=env, timeout=180)

    def test_check_models_script_passes(self):
        result = self._run('check_models.py')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_smoke_test_script_passes(self):
        result = self._run('smoke_test.py')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_check_models_fails_when_optional_asset_drifts(self):
        from tests import check_models
        data = model_registry.load_manifest()
        tampered = {'models': [dict(item) for item in data['models']],
                    'changelog': data.get('changelog', [])}
        for item in tampered['models']:
            if item['file'] == 'xgb_model.pkl':
                item['size'] = item['size'] + 1
        stat = model_registry.MANIFEST_PATH.stat()
        stamp = (stat.st_mtime_ns, stat.st_size)
        with mock.patch.object(model_registry, '_MANIFEST_CACHE', (stamp, tampered)):
            self.assertEqual(check_models.main(), 1)
