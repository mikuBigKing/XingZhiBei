# -*- coding: utf-8 -*-
"""模型/规则资产与 manifest 登记一致性（含 required=false 的可选资产）。"""
import hashlib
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

OPTIONAL_ASSETS = ('xgb_model.pkl', 'ecg_quality_rules.json', 'af_siamaf_final.pt')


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

    def test_required_only_skips_optional_but_manifest_declares_them(self):
        report = model_registry.verify(required_only=True)
        names = {item['file'] for item in report['checked']}
        for name in OPTIONAL_ASSETS:
            self.assertNotIn(name, names)
        # 不再写死体积：清单登记值必须等于文件实际体积（真实哈希由
        # test_all_registered_assets_pass_including_optional 与 check_models.py 卡口校验）
        rules_size = (model_registry.MODELS_DIR / 'ecg_quality_rules.json').stat().st_size
        self.assertEqual(model_registry.entry('ecg_quality_rules.json')['size'], rules_size)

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
        # 固定 UTF-8 解码：子进程输出含中文，Windows 默认 GBK 会把断言消息变成 None
        return subprocess.run([sys.executable, str(ALL_DIR / 'tests' / script)],
                              cwd=str(ALL_DIR), capture_output=True, text=True,
                              encoding='utf-8', errors='replace',
                              timeout=180)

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
        with mock.patch.object(model_registry, '_MANIFEST_CACHE', tampered):
            self.assertEqual(check_models.main(), 1)
