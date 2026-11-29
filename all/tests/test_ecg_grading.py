# -*- coding: utf-8 -*-
"""三级分级与迟滞逻辑单测（纯函数，不碰数据库）。"""
import unittest
from datetime import timedelta

from django.utils import timezone

from ecg import grading


class DecideLevelTests(unittest.TestCase):
    def setUp(self):
        self.config = grading.merge_config()
        self.profile = {'age': 70, 'hypertension': True, 'diabetes': True,
                        'diabetes_years': 12, 'hba1c': 8.6,
                        'heart_failure': False, 'stroke': False,
                        'vascular_disease': False, 'long_diabetes': True,
                        'poor_glycemia': True}

    def test_low_risk_by_default(self):
        out = grading.decide_level({'p30': 0.05}, profile={'age': 45}, config=self.config)
        self.assertEqual(out['level'], grading.LEVEL_LOW)

    def test_high_cha_with_low_probability_is_conservative_medium(self):
        # p30 很低但 CHA2DS2-VA≥2：文档的低风险门槛是 CHA≤1，因此保守判中风险
        out = grading.decide_level({'p30': 0.02}, profile=self.profile, config=self.config)
        self.assertEqual(out['level'], grading.LEVEL_MEDIUM)
        self.assertIn('fallback_medium', out['rules_fired'])

    def test_medium_by_probability(self):
        out = grading.decide_level({'p30': 0.15}, profile=self.profile, config=self.config)
        self.assertEqual(out['level'], grading.LEVEL_MEDIUM)

    def test_high_needs_probability_plus_risk_score(self):
        out = grading.decide_level({'p30': 0.31}, profile=self.profile, config=self.config)
        self.assertEqual(out['level'], grading.LEVEL_HIGH)
        # CHA2DS2-VA 低分时同样的概率不足以定高风险
        low_score = {'age': 40}
        out2 = grading.decide_level({'p30': 0.31}, profile=low_score, config=self.config)
        self.assertNotEqual(out2['level'], grading.LEVEL_HIGH)

    def test_red_flag_is_immediate_high(self):
        out = grading.decide_level({'p30': 0.01}, red_flags=['syncope'],
                                   profile={'age': 40}, config=self.config)
        self.assertEqual(out['level'], grading.LEVEL_HIGH)
        self.assertIn('red_flag', out['rules_fired'])

    def test_ecg_positive_is_high(self):
        out = grading.decide_level({'p30': 0.0}, ecg_conclusion='suspected_af',
                                   profile={'age': 40}, config=self.config)
        self.assertEqual(out['level'], grading.LEVEL_HIGH)


class TransitionTests(unittest.TestCase):
    def setUp(self):
        self.config = grading.merge_config()
        self.now = timezone.now()

    def current(self, level, hours_ago=0, residency_hours=24):
        return {'level': level, 'set_at': self.now - timedelta(hours=hours_ago),
                'residency_until': self.now + timedelta(hours=residency_hours)}

    def test_red_flag_escalates_without_confirmation(self):
        out = grading.transition(self.current('low'), 'high', self.now,
                                 config=self.config, red_flag=True)
        self.assertEqual(out['action'], 'escalate')
        self.assertEqual(out['level'], 'high')

    def test_probability_only_needs_confirmations(self):
        first = grading.transition(self.current('low'), 'high', self.now, config=self.config)
        self.assertTrue(first.get('needs_confirmation'))
        second = grading.transition(self.current('low'), 'high', self.now,
                                    config=self.config, confirm_streak=1)
        self.assertEqual(second['action'], 'escalate')

    def test_downgrade_requires_residency(self):
        hold = grading.transition(self.current('high', hours_ago=2, residency_hours=22),
                                  'low', self.now, config=self.config)
        self.assertNotEqual(hold['action'], 'downgrade')
        done = grading.transition(self.current('high', hours_ago=26, residency_hours=-1),
                                  'low', self.now, config=self.config)
        self.assertEqual(done['action'], 'downgrade')

    def test_same_level_over_limit_forces_reassess(self):
        stale = {'level': 'medium', 'set_at': self.now - timedelta(days=20),
                 'residency_until': self.now - timedelta(days=1)}
        out = grading.transition(stale, 'medium', self.now, config=self.config)
        self.assertTrue(out.get('reassess'))


class ConfigAndChannelsTests(unittest.TestCase):
    def test_merge_config_overrides_and_ignores_unknown(self):
        cfg = grading.merge_config({'p30_high': 0.2, 'not_a_key': 1})
        self.assertEqual(cfg['p30_high'], 0.2)
        self.assertNotIn('not_a_key', cfg)
        self.assertEqual(cfg['p30_medium'], grading.DEFAULT_CONFIG['p30_medium'])

    def test_channels(self):
        cfg = grading.merge_config()
        self.assertIn('sms', grading.channels_for('high', cfg))
        self.assertIn('email', grading.channels_for('medium', cfg))
        self.assertEqual(grading.channels_for('low', cfg), ['inapp', 'email'])

    def test_daily_alert_cap(self):
        cfg = grading.merge_config()
        self.assertTrue(grading.alert_allowed(0, cfg, 'high'))
        self.assertFalse(grading.alert_allowed(cfg['daily_alert_cap'], cfg, 'high'))

    def test_low_interval_options(self):
        cfg = grading.merge_config({'low_interval_days': 3})
        self.assertEqual(cfg['low_interval_days'], 3)
        self.assertIn(3, cfg['low_interval_options'])


if __name__ == '__main__':
    unittest.main()
