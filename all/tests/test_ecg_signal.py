# -*- coding: utf-8 -*-
"""心电信号管线测试：解析/校验、存储重采样、真实规则文件加载、T 波误判回归。"""
import json
import math
import os
import random
import tempfile
import unittest
from pathlib import Path

from ecg import signal as ecg_signal
from tests.synthetic import ecg_samples, irregular_rr, regular_rr

MODELS_DIR = Path(__file__).resolve().parents[1] / 'models'
RULES_FILE = MODELS_DIR / 'ecg_quality_rules.json'


class ParseSamplesTests(unittest.TestCase):
    def test_json_array_string(self):
        self.assertEqual(ecg_signal.parse_samples('[0.1, 0.2, 0.3]'), [0.1, 0.2, 0.3])

    def test_comma_and_whitespace_text(self):
        self.assertEqual(ecg_signal.parse_samples('0.1, 0.2\n0.3'), [0.1, 0.2, 0.3])

    def test_scientific_notation_is_accepted(self):
        # 设备固件常以 1e-3 形式导出毫伏值，解析层必须接受
        self.assertEqual(ecg_signal.parse_samples('[1e-3, 2.5E-2, -3e0]'), [0.001, 0.025, -3.0])
        self.assertEqual(ecg_signal.parse_samples('1e-3 2e-3'), [0.001, 0.002])

    def test_rejects_nested_and_nan(self):
        for payload in ('[[1, 2]]', '[1, "x"]', '[1, NaN]', ''):
            with self.subTest(payload=payload):
                with self.assertRaises(ecg_signal.SignalValidationError):
                    ecg_signal.parse_samples(payload)

    def test_rejects_infinity_and_overflow(self):
        # Infinity 字符串与 1e400（float 溢出成 inf）都必须拒绝，不能带着 inf 进 FFT
        for payload in ('[Infinity]', '[-inf]', '[1e400]', '[1, inf, 2]'):
            with self.subTest(payload=payload):
                with self.assertRaises(ecg_signal.SignalValidationError):
                    ecg_signal.parse_samples(payload)


class ValidateTests(unittest.TestCase):
    def setUp(self):
        self.rules, self.source = ecg_signal.load_rules(str(RULES_FILE))
        self.samples = ecg_samples(regular_rr(14), fs=250)

    def test_sample_rate_out_of_range(self):
        for fs in (99, 1001):
            with self.subTest(fs=fs):
                with self.assertRaises(ecg_signal.SignalValidationError):
                    ecg_signal.validate(ecg_samples(regular_rr(20), fs=fs), fs, rules=self.rules)

    def test_duration_out_of_range(self):
        with self.assertRaisesRegex(ecg_signal.SignalValidationError, '时长'):
            ecg_signal.validate([0.0] * 2250, 250, rules=self.rules)
        with self.assertRaisesRegex(ecg_signal.SignalValidationError, '时长'):
            ecg_signal.validate([0.0] * (121 * 250), 250, rules=self.rules)

    def test_amplitude_out_of_range(self):
        with self.assertRaisesRegex(ecg_signal.SignalValidationError, '幅值'):
            ecg_signal.validate([6.0] * 5000, 250, rules=self.rules)

    def test_declared_duration_mismatch(self):
        with self.assertRaisesRegex(ecg_signal.SignalValidationError, '声明的时长'):
            ecg_signal.validate(self.samples, 250, duration_s=1.0, rules=self.rules)

    def test_unknown_unit(self):
        with self.assertRaisesRegex(ecg_signal.SignalValidationError, '单位'):
            ecg_signal.validate(self.samples, 250, unit='mV2', rules=self.rules)

    def test_small_amount_of_non_finite_is_interpolated(self):
        samples = list(self.samples)
        samples[100] = float('nan')
        out = ecg_signal.validate(samples, 250, rules=self.rules)
        self.assertTrue(out['warnings'])
        self.assertTrue(all(v == v for v in out['signal']))


class PipelineTests(unittest.TestCase):
    """真实规则文件 + 合成 PQRST 的端到端行为断言。"""

    def setUp(self):
        # 必须显式传 manifest 里的规则文件：不传 path 时 load_rules 恒返回内置默认值，
        # 之前这里不传 path，导致「规则文件是否可用」完全没被验证。
        self.rules, self.source = ecg_signal.load_rules(str(RULES_FILE))
        self.assertEqual(self.source, str(RULES_FILE))

    def _analyze(self, samples, fs=250, unit='mV', duration_s=None):
        return ecg_signal.analyze(
            samples, fs, unit=unit, duration_s=duration_s,
            rules=self.rules, rules_source=self.source,
        )

    def test_rules_file_is_really_loaded(self):
        # 文件内容恰好等于内置默认值（当前仓库事实），所以不能只比内容；
        # 用来源字符串与 analyze 透传的 rules_source 证明文件路径真的被读取。
        self.assertIsInstance(self.rules, dict)
        result = self._analyze(ecg_samples(regular_rr(14)))
        self.assertEqual(result['rules_source'], str(RULES_FILE))
        self.assertTrue(result['status'] == 'analyzed')

    def test_corrupt_rules_file_degrades_to_builtin_with_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = os.path.join(tmp, 'rules.json')
            with open(bad, 'w', encoding='utf-8') as fh:
                fh.write('{not json')
            rules, source = ecg_signal.load_rules(bad)
        self.assertEqual(rules, ecg_signal.DEFAULT_RULES)
        self.assertIn('unreadable', source)

    def test_regular_rhythm_is_normal(self):
        result = self._analyze(ecg_samples(regular_rr()))
        self.assertEqual(result['status'], 'analyzed')
        self.assertEqual(result['conclusion'], 'normal')
        self.assertLess(result['metrics']['hrv']['rr_cv'], 0.10)
        self.assertGreaterEqual(len(result['storage']['model_input']), ecg_signal.MODEL_INPUT_LENGTH)
        self.assertEqual(len(result['storage']['morphology']), 32)
        self.assertEqual(result['model_status'], 'screening_rule_based')

    def test_irregular_rhythm_is_suspected(self):
        result = self._analyze(ecg_samples(irregular_rr()))
        self.assertEqual(result['status'], 'analyzed')
        self.assertEqual(result['conclusion'], 'suspected_af')
        self.assertGreater(result['metrics']['hrv']['rr_cv'], 0.12)

    def test_flatline_is_rejected_with_flag(self):
        result = self._analyze([0.0] * 7500)
        self.assertEqual(result['status'], 'rejected')
        self.assertIn('flatline', result['quality']['flags'])
        self.assertIsNone(result['af_probability'])

    def test_storage_is_resampled_to_250hz(self):
        # 500Hz 输入：入库波形必须重采样到 STORAGE_SAMPLE_RATE，且长度与时长自洽
        result = self._analyze(ecg_samples(regular_rr(20), fs=500), fs=500)
        storage = result['storage']
        self.assertEqual(result['sample_rate'], 500)
        self.assertEqual(storage['sample_rate'], ecg_signal.STORAGE_SAMPLE_RATE)
        expected = round(result['duration_s'] * ecg_signal.STORAGE_SAMPLE_RATE)
        self.assertLessEqual(abs(len(storage['waveform']) - expected), 2)
        self.assertAlmostEqual(len(storage['waveform']) / result['duration_s'],
                               ecg_signal.STORAGE_SAMPLE_RATE, delta=1)

    def test_250hz_storage_length_matches_duration(self):
        result = self._analyze(ecg_samples(regular_rr(34)))
        self.assertEqual(result['sample_rate'], 250)
        self.assertLessEqual(abs(len(result['storage']['waveform']) - round(result['duration_s'] * 250)), 2)

    def test_unit_conversion_uv(self):
        samples = ecg_samples(regular_rr(20), lead_scale=1000.0, noise=12.0)
        result = self._analyze(samples, unit='uV')
        # 1000 uV 应被换算成 1 mV 量级；换算错会触发幅值超限（>5mV）
        self.assertLess(result['quality']['metrics']['amplitude_mv'], 5.0)
        self.assertEqual(result['status'], 'analyzed')

    def test_tall_t_wave_is_not_miscounted_as_r_peak(self):
        """T/R=0.55、HR 55、T 波滞后 0.36–0.40s 时 R 峰数必须等于真实心搏数。

        旧实现在 T 波高尖且 QRS 较窄时会把 T 波当成 R 峰，RR 间期被腰斩。
        """
        rr = regular_rr(20, rr=60 / 55)
        expected_intervals = len(rr) - 1
        for qrs_width in (0.018, 0.028):
            for t_offset in (0.36, 0.38, 0.40):
                with self.subTest(qrs_width=qrs_width, t_offset=t_offset):
                    samples = ecg_samples(
                        rr, fs=250, t_amp=0.55, t_offset=t_offset,
                        t_width=0.05, qrs_width=qrs_width,
                    )
                    result = self._analyze(samples)
                    self.assertEqual(result['status'], 'analyzed')
                    self.assertEqual(result['conclusion'], 'normal')
                    self.assertEqual(result['metrics']['hrv']['count'], expected_intervals)
                    self.assertLess(result['metrics']['hrv']['rr_cv'], 0.10)

    def test_narrow_qrs_at_100_and_110hz_counts_true_beats(self):
        """100/110 Hz 下 20 ms 平滑窗只剩 2 点，T/R 被抬高，必须靠半高宽判据区分 T 波。

        回归 R2-01：窄 QRS（sigma 8 ms）+ T/R 0.60 时旧实现把 T 波计成 R 峰，
        27 个真实心搏被数成 54 个峰并判 suspected_af。
        """
        rng = random.Random(3)
        rr = [60 / 55 + rng.uniform(-0.04, 0.04) for _ in range(27)]
        for fs in (100, 110):
            with self.subTest(fs=fs):
                samples = ecg_samples(rr, fs=fs, qrs_width=0.008, t_amp=0.60,
                                      t_offset=0.36, t_width=0.05, noise=0.004)
                result = self._analyze(samples, fs=fs)
                self.assertEqual(result['status'], 'analyzed')
                self.assertEqual(result['metrics']['r_peaks'], 27)
                self.assertEqual(result['conclusion'], 'normal')
                self.assertLess(result['af_probability'], 0.40)
                self.assertNotIn('long_pause', result['quality']['flags'])

    def test_three_second_pause_is_inconclusive(self):
        """3 s 停搏不能报「未见异常」：必须 inconclusive + long_pause 标记。"""
        rr = [0.8] * 6 + [3.0] + [0.8] * 5
        result = self._analyze(ecg_samples(rr, fs=250, noise=0.006))
        self.assertEqual(result['status'], 'analyzed')
        self.assertEqual(result['metrics']['hrv']['long_pause_count'], 1)
        self.assertIn('long_pause', result['quality']['flags'])
        self.assertEqual(result['conclusion'], 'inconclusive')
        self.assertIn('长间歇', result['message'])

    def test_saturation_over_two_percent_is_rejected(self):
        """3% 采样点削顶到 3.5 mV（超过 2% 饱和阈值）时必须请重测。"""
        samples = ecg_samples(regular_rr(20), fs=250, noise=0.004)
        for index in range(0, len(samples), 33):
            samples[index] = 3.5
        result = self._analyze(samples)
        self.assertEqual(result['status'], 'rejected')
        self.assertFalse(result['quality']['ok'])
        self.assertIn('saturation', result['quality']['flags'])
        self.assertIsNone(result['af_probability'])
        self.assertIn('重测', result['message'])

    def test_baseline_wander_is_rejected(self):
        """2.97 mV 漂移（旧规则只扣 35 分，score 65 仍放行）必须 rejected。

        硬性不可用项命中即拒绝：漂移会让 ST 段与 T 波失真，不能据此报正常。
        """
        base = ecg_samples(regular_rr(20), fs=250, noise=0.004)
        samples = [v + 1.5 * math.sin(2 * math.pi * 0.2 * i / 250)
                   for i, v in enumerate(base)]
        result = self._analyze(samples)
        self.assertEqual(result['status'], 'rejected')
        self.assertFalse(result['quality']['ok'])
        self.assertIn('baseline_wander', result['quality']['flags'])
        self.assertEqual(result['conclusion'], 'inconclusive')
        self.assertIsNone(result['af_probability'])
        self.assertGreater(result['quality']['metrics']['wander_mv'], 2.5)
        # 拒绝分支的固定结构：不得留下半成品指标
        self.assertEqual(result['metrics'], {'r_peaks': 0, 'hrv': {},
                                             'rhythm_screen': {},
                                             'morphology_dims': 0})
        self.assertEqual(result['storage']['waveform'], [])

    def test_high_frequency_noise_is_rejected(self):
        """45 Hz/0.5 mV 噪声（noise_ratio≈2.37）必须 rejected，而不是 score 70 放行。"""
        base = ecg_samples(regular_rr(20), fs=250, noise=0.004)
        samples = [v + 0.5 * math.sin(2 * math.pi * 45 * i / 250)
                   for i, v in enumerate(base)]
        result = self._analyze(samples)
        self.assertEqual(result['status'], 'rejected')
        self.assertFalse(result['quality']['ok'])
        self.assertIn('high_noise', result['quality']['flags'])
        self.assertEqual(result['conclusion'], 'inconclusive')
        self.assertIsNone(result['af_probability'])
        self.assertGreater(result['quality']['metrics']['noise_ratio'], 2.0)
        self.assertEqual(result['metrics']['r_peaks'], 0)
        self.assertEqual(result['metrics']['hrv'], {})


if __name__ == '__main__':
    unittest.main()
