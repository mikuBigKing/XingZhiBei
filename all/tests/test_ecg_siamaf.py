# -*- coding: utf-8 -*-
"""SiamAF 外部预训练权重：登记一致性、严格加载、推理方向、管线安全升级。

这组测试只验证「权重可用 + 接入行为符合筛查口径」，不宣称模型准确率：
上游权重是院内床旁 ECG/PPG 自监督预训练产物，跨设备/跨人群表现未知。
"""
import json
import unittest
from unittest import mock

import model_registry
from ecg import siamaf, signal as ecg_signal
from tests.synthetic import ecg_samples, irregular_rr, regular_rr

MODEL_FILE = 'af_siamaf_final.pt'


class SiamAFAssetTests(unittest.TestCase):
    def test_weight_is_registered_as_optional(self):
        meta = model_registry.entry(MODEL_FILE)
        self.assertIsNotNone(meta)
        self.assertEqual(meta['role'], 'af_dnn_siamaf')
        self.assertFalse(meta['required'])
        ok, err = model_registry.check_file(MODEL_FILE)
        self.assertTrue(ok, err)

    def test_state_dict_loads_strictly(self):
        if siamaf.torch is None:
            self.skipTest('torch 未安装')
        siamaf.reset_cache()
        model = siamaf.load_model()
        self.assertFalse(model.training)
        count = sum(p.numel() for p in model.parameters())
        self.assertEqual(count, 2701458)


class SiamAFPredictTests(unittest.TestCase):
    def setUp(self):
        if siamaf.torch is None:
            self.skipTest('torch 未安装')
        siamaf.reset_cache()

    def test_regular_rhythm_has_low_af_probability(self):
        out = siamaf.predict(ecg_samples(regular_rr(), fs=250), 250)
        self.assertEqual(out['status'], 'ok')
        self.assertLess(out['probability'], 0.5)
        self.assertEqual(out['label'], 'normal')
        self.assertAlmostEqual(out['input_seconds'], 29.7, delta=0.3)

    def test_irregular_rhythm_has_high_af_probability(self):
        out = siamaf.predict(ecg_samples(irregular_rr(), fs=250), 250)
        self.assertEqual(out['status'], 'ok')
        self.assertGreater(out['probability'], 0.5)
        self.assertEqual(out['label'], 'af')

    def test_short_signal_is_not_inferred(self):
        out = siamaf.predict(ecg_samples(regular_rr(8), fs=250), 250)
        self.assertEqual(out['status'], 'insufficient_duration')
        self.assertIsNone(out['probability'])

    def test_constant_signal_is_unusable(self):
        out = siamaf.predict([0.0] * 7500, 250)
        self.assertEqual(out['status'], 'unusable_signal')

    def test_invalid_sample_rate_is_unusable(self):
        out = siamaf.predict(ecg_samples(regular_rr(), fs=250), 0)
        self.assertEqual(out['status'], 'unusable_signal')

    def test_deterministic(self):
        sig = ecg_samples(irregular_rr(), fs=250)
        self.assertEqual(siamaf.predict(sig, 250)['probability'],
                         siamaf.predict(sig, 250)['probability'])

    def test_result_is_json_serializable(self):
        out = siamaf.predict(ecg_samples(regular_rr(), fs=250), 250)
        self.assertIn('probability', json.loads(json.dumps(out, ensure_ascii=False)))


class SiamAFPipelineTests(unittest.TestCase):
    """接入 ecg_signal.analyze 后的安全升级行为（只用两条安全方向）。"""

    def setUp(self):
        if siamaf.torch is None:
            self.skipTest('torch 未安装')
        siamaf.reset_cache()
        self.rules, self.source = ecg_signal.load_rules(
            str(model_registry.MODELS_DIR / 'ecg_quality_rules.json'))

    def _analyze(self, samples):
        return ecg_signal.analyze(samples, 250, rules=self.rules,
                                  rules_source=self.source)

    def test_rule_result_carries_dnn_evidence(self):
        result = self._analyze(ecg_samples(regular_rr()))
        self.assertEqual(result['status'], 'analyzed')
        self.assertIsNotNone(result['dnn'])
        self.assertEqual(result['dnn']['status'], 'ok')
        self.assertEqual(result['model_status'], 'screening_rule_based+dnn')
        self.assertEqual(result['metrics']['dnn']['status'], 'ok')
        self.assertEqual(result['conclusion'], 'normal')
        self.assertFalse(result['escalated_by_dnn'])

    def test_irregular_is_never_downgraded_by_dnn(self):
        with mock.patch.object(siamaf, 'predict',
                               return_value={'status': 'ok', 'probability': 0.01}):
            result = self._analyze(ecg_samples(irregular_rr()))
        self.assertEqual(result['conclusion'], 'suspected_af')
        self.assertFalse(result['escalated_by_dnn'])

    def test_high_probability_escalates_normal_to_inconclusive(self):
        fake = {'status': 'ok', 'probability': 0.93, 'escalate_threshold': 0.80}
        with mock.patch.object(siamaf, 'predict', return_value=fake):
            result = self._analyze(ecg_samples(regular_rr()))
        self.assertEqual(result['conclusion'], 'inconclusive')
        self.assertTrue(result['escalated_by_dnn'])
        self.assertEqual(result['model_status'], 'screening_rule_based+dnn')

    def test_model_unavailable_keeps_rule_result(self):
        fake = {'status': 'model_unavailable', 'probability': None}
        with mock.patch.object(siamaf, 'predict', return_value=fake):
            result = self._analyze(ecg_samples(regular_rr()))
        self.assertEqual(result['model_status'], 'screening_rule_based')
        self.assertEqual(result['conclusion'], 'normal')
        self.assertFalse(result['escalated_by_dnn'])

    def test_rejected_signal_skips_dnn(self):
        result = self._analyze([0.0] * 7500)
        self.assertEqual(result['status'], 'rejected')
        self.assertIsNone(result['dnn'])


if __name__ == '__main__':
    unittest.main()
