# -*- coding: utf-8 -*-
"""心电管线单测：解析、质量门控、节律筛查、重采样与形态模板。"""
import unittest

from ecg import signal as ecg_signal
from tests.synthetic import ecg_samples, irregular_rr, regular_rr


class ParseSamplesTests(unittest.TestCase):
    def test_json_array_string(self):
        self.assertEqual(ecg_signal.parse_samples('[0.1, 0.2, 0.3]'), [0.1, 0.2, 0.3])

    def test_comma_and_whitespace_text(self):
        text = '0.1, 0.2' + chr(10) + '0.3' + chr(9) + '0.4'
        self.assertEqual(ecg_signal.parse_samples(text), [0.1, 0.2, 0.3, 0.4])

    def test_rejects_nested_and_nan(self):
        for bad in ('[[1, 2]]', '[1, "x"]', '[1, NaN]', ''):
            with self.assertRaises(ecg_signal.SignalValidationError):
                ecg_signal.parse_samples(bad)


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.rules, self.source = ecg_signal.load_rules()

    def test_regular_rhythm_is_normal(self):
        result = ecg_signal.analyze(ecg_samples(regular_rr()), 250, rules=self.rules)
        self.assertEqual(result['status'], 'analyzed')
        self.assertEqual(result['conclusion'], 'normal')
        self.assertLess(result['metrics']['hrv']['rr_cv'], 0.10)
        self.assertEqual(len(result['storage']['model_input']), ecg_signal.MODEL_INPUT_LENGTH)
        self.assertEqual(len(result['storage']['morphology']), 32)
        self.assertEqual(result['model_status'], 'screening_rule_based')

    def test_irregular_rhythm_is_suspected(self):
        result = ecg_signal.analyze(ecg_samples(irregular_rr()), 250, rules=self.rules)
        self.assertEqual(result['status'], 'analyzed')
        self.assertEqual(result['conclusion'], 'suspected_af')
        self.assertGreater(result['metrics']['hrv']['rr_cv'], 0.12)

    def test_flatline_is_rejected_before_analysis(self):
        result = ecg_signal.analyze([0.0] * 7500, 250, rules=self.rules)
        self.assertEqual(result['status'], 'rejected')
        self.assertIn('flatline', result['quality']['flags'])
        self.assertIsNone(result['af_probability'])

    def test_storage_waveform_is_resampled_to_250hz(self):
        # 500Hz 输入：存储层应降到 250Hz，样本数约为一半
        result = ecg_signal.analyze(ecg_samples(regular_rr(), fs=500), 500, rules=self.rules)
        self.assertEqual(result['storage']['sample_rate'], ecg_signal.STORAGE_SAMPLE_RATE)
        self.assertLess(len(result['storage']['waveform']), 7500)

    def test_unit_conversion_uv(self):
        samples = [v * 1000.0 for v in ecg_samples(regular_rr())]
        validated = ecg_signal.validate(samples, 250, unit='uV', rules=self.rules)
        self.assertLess(validated['amplitude_p995_mv'], 5.0)
        result = ecg_signal.analyze(samples, 250, unit='uV', rules=self.rules)
        self.assertEqual(result['status'], 'analyzed')


if __name__ == '__main__':
    unittest.main()
