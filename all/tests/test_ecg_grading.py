# -*- coding: utf-8 -*-
"""分级决策纯函数测试：p30 边界、升级确认方向、24h 降级、告警上限、配置值域。"""
from datetime import timedelta
from unittest import TestCase

from django.utils import timezone

from ecg import grading

HIGH_PROFILE = {'age': 70, 'hypertension': True}      # CHA2DS2-VA = 2
LOW_PROFILE = {'age': 45}                             # CHA2DS2-VA = 0


class DecideLevelTests(TestCase):
    def setUp(self):
        self.config = grading.merge_config()
        self.profile = {
            'age': 70, 'hypertension': True, 'diabetes': True,
            'long_diabetes': True, 'poor_glycemia': True,
        }

    def test_low_risk_by_default(self):
        out = grading.decide_level(p30=0.05, profile={'age': 45}, config=self.config)
        self.assertEqual(out['level'], 'low')
        self.assertEqual(out['rules_fired'], ['low_default'])

    def test_high_cha_with_low_probability_is_conservative_medium(self):
        out = grading.decide_level(p30=0.02, profile=self.profile, config=self.config)
        self.assertEqual(out['level'], 'medium')
        self.assertIn('fallback_medium', out['rules_fired'])

    def test_medium_by_probability(self):
        self.assertEqual(grading.decide_level(p30=0.15, config=self.config)['level'], 'medium')

    def test_high_needs_probability_plus_risk_score(self):
        self.assertEqual(grading.decide_level(p30=0.31, profile=self.profile, config=self.config)['level'], 'high')
        self.assertNotEqual(grading.decide_level(p30=0.31, profile={'age': 40}, config=self.config)['level'], 'high')

    def test_red_flag_is_immediate_high(self):
        self.assertEqual(grading.decide_level(p30=0.0, red_flags=['syncope'], config=self.config)['level'], 'high')

    def test_ecg_positive_is_high(self):
        self.assertEqual(
            grading.decide_level(p30=0.0, ecg_conclusion='suspected_af', config=self.config)['level'], 'high')

    def test_p30_missing_defaults_to_medium_with_reason(self):
        out = grading.decide_level(p30=None, profile=LOW_PROFILE, config=self.config)
        self.assertEqual(out['level'], 'medium')
        self.assertIn('p30_missing', out['rules_fired'])


class P30BoundaryTests(TestCase):
    """docx 要求 p30>=0.30 且 CHA2DS2-VA>=2 高风险、p30>=0.10 中风险，边界是「含等号」。"""

    def setUp(self):
        self.config = grading.merge_config()

    def test_exactly_030_with_cha2_is_high(self):
        out = grading.decide_level(p30=0.30, profile=HIGH_PROFILE, config=self.config)
        self.assertEqual(out['level'], 'high')
        self.assertEqual(out['cha2ds2_va'], 2)

    def test_just_below_030_with_cha2_is_medium(self):
        out = grading.decide_level(p30=0.2999, profile=HIGH_PROFILE, config=self.config)
        self.assertEqual(out['level'], 'medium')

    def test_exactly_010_is_medium(self):
        out = grading.decide_level(p30=0.10, profile=LOW_PROFILE, config=self.config)
        self.assertEqual(out['level'], 'medium')
        self.assertEqual(out['rules_fired'], ['p30_medium'])

    def test_just_below_010_is_low(self):
        out = grading.decide_level(p30=0.0999, profile=LOW_PROFILE, config=self.config)
        self.assertEqual(out['level'], 'low')

    def test_missing_p30_is_medium_not_low(self):
        out = grading.decide_level(p30=None, profile=LOW_PROFILE, config=self.config)
        self.assertEqual(out['level'], 'medium')
        self.assertEqual(out['rules_fired'], ['p30_missing'])


class TransitionTests(TestCase):
    def setUp(self):
        self.now = timezone.now()
        self.config = grading.merge_config()

    def _current(self, level='low', hours_ago=0, residency_hours=24):
        return {
            'level': level,
            'set_at': self.now - timedelta(hours=hours_ago),
            'residency_until': self.now + timedelta(hours=residency_hours) if residency_hours is not None else None,
        }

    def test_red_flag_escalates_without_confirmation(self):
        out = grading.transition(self._current(), 'high', self.now, self.config, red_flag=True)
        self.assertEqual(out['action'], 'escalate')

    def test_probability_only_needs_confirmations(self):
        # 第一次同向评估只记 pending，不升级
        first = grading.transition(self._current(), 'high', self.now, self.config)
        self.assertEqual(first['action'], 'hold')
        self.assertTrue(first['needs_confirmation'])
        self.assertEqual(first['confirm_streak'], 1)
        self.assertEqual(first['pending_level'], 'high')
        # 调用方把上次的 confirm_streak/pending_level 回传，第二次才确认升级
        second = grading.transition(self._current(), 'high', self.now, self.config,
                                    confirm_streak=first['confirm_streak'],
                                    pending_level=first['pending_level'])
        self.assertEqual(second['action'], 'escalate')

    def test_pending_direction_reset_when_direction_changes(self):
        out = grading.transition(self._current(), 'high', self.now, self.config,
                                 confirm_streak=1, pending_level='medium')
        self.assertEqual(out['action'], 'hold')
        self.assertEqual(out['confirm_streak'], 1)
        self.assertEqual(out['pending_level'], 'high')

    def test_downgrade_requires_24h_stable_since(self):
        current = self._current(level='high', hours_ago=72, residency_hours=1)
        out = grading.transition(current, 'low', self.now, self.config,
                                 stable_since=self.now - timedelta(hours=23))
        self.assertEqual(out['action'], 'hold')
        out = grading.transition(current, 'low', self.now, self.config,
                                 stable_since=self.now - timedelta(hours=25))
        self.assertEqual(out['action'], 'downgrade')

    def test_red_flag_blocks_downgrade(self):
        current = self._current(level='high', hours_ago=72, residency_hours=1)
        out = grading.transition(current, 'low', self.now, self.config, red_flag=True,
                                 stable_since=self.now - timedelta(hours=48))
        self.assertEqual(out['action'], 'hold')
        self.assertEqual(out['level'], 'high')

    def test_same_level_over_14_days_triggers_reassess(self):
        out = grading.transition(self._current(hours_ago=20 * 24, residency_hours=None), 'low',
                                 self.now, self.config)
        self.assertTrue(out['reassess'])
        self.assertEqual(out['action'], 'reassess')

    def test_same_level_13_days_does_not_reassess(self):
        out = grading.transition(self._current(hours_ago=13 * 24, residency_hours=None), 'low',
                                 self.now, self.config)
        self.assertFalse(out['reassess'])

    def test_same_level_assessment_keeps_stable_since(self):
        """同级复核不能清零降级计时（R2-10）：low->medium->low 不应重开 24 h。"""
        t0 = self.now - timedelta(hours=30)
        current = {'level': 'medium', 'set_at': t0,
                   'residency_until': t0 + timedelta(hours=24)}
        first = grading.transition(current, 'low', self.now, self.config)
        self.assertEqual(first['action'], 'hold')
        self.assertIsNotNone(first['stable_since'])
        back = grading.transition(current, 'medium', self.now, self.config,
                                  stable_since=first['stable_since'])
        self.assertEqual(back['action'], 'hold')
        self.assertEqual(back['stable_since'], first['stable_since'])
        again = grading.transition(current, 'low', self.now, self.config,
                                   stable_since=back['stable_since'])
        self.assertEqual(again['action'], 'hold')
        self.assertEqual(again['stable_since'], first['stable_since'])

    def test_expired_residency_does_not_downgrade_instantly(self):
        """residency 过期也不能一跳即降：必须先记录 stable_since 再等 24 h。"""
        t0 = self.now - timedelta(hours=30)
        current = {'level': 'medium', 'set_at': t0,
                   'residency_until': t0 + timedelta(hours=24)}
        out = grading.transition(current, 'low', self.now, self.config)
        self.assertEqual(out['action'], 'hold')
        self.assertEqual(out['level'], 'medium')
        self.assertEqual(out['stable_since'], self.now)


class AlertAndChannelTests(TestCase):
    def setUp(self):
        self.config = grading.merge_config()

    def test_daily_alert_cap(self):
        self.assertTrue(grading.alert_allowed(1, self.config, 'medium'))
        self.assertTrue(grading.alert_allowed(2, self.config, 'medium'))
        self.assertFalse(grading.alert_allowed(3, self.config, 'medium'))

    def test_low_level_cap_is_halved(self):
        # low 级别干扰最小，上限取 (cap+1)//2 = 2
        self.assertTrue(grading.alert_allowed(1, self.config, 'low'))
        self.assertFalse(grading.alert_allowed(2, self.config, 'low'))

    def test_high_channels_follow_three_switches(self):
        self.assertEqual(grading.channels_for('high', self.config), ['inapp', 'sms', 'org', 'family'])
        off = grading.merge_config({'notify_sms_on_high': False, 'notify_org_on_high': False,
                                    'notify_family_on_high': False})
        self.assertEqual(grading.channels_for('high', off), ['inapp'])
        only_sms = grading.merge_config({'notify_org_on_high': False, 'notify_family_on_high': False})
        self.assertEqual(grading.channels_for('high', only_sms), ['inapp', 'sms'])

    def test_medium_and_low_channels_ignore_high_switches(self):
        self.assertEqual(grading.channels_for('medium', self.config), ['inapp', 'email'])
        self.assertEqual(grading.channels_for('low', self.config), ['inapp', 'email'])

    def test_should_pierce_dnd_only_for_configured_level(self):
        self.assertTrue(grading.should_pierce_dnd('high', self.config))
        self.assertFalse(grading.should_pierce_dnd('medium', self.config))
        self.assertFalse(grading.should_pierce_dnd('low', self.config))

    def test_medium_min_interval_and_high_immediate(self):
        now = timezone.now()
        self.assertEqual(grading.next_check_at('high', now, self.config), now)
        self.assertEqual(
            grading.next_check_at('medium', now, self.config, last_check=now - timedelta(hours=1)),
            now + timedelta(hours=3))
        self.assertEqual(
            grading.next_check_at('low', now, self.config), now + timedelta(days=7))


class ConfigValidationTests(TestCase):
    def test_default_config_is_valid(self):
        self.assertEqual(grading.validate_config(grading.merge_config()), [])

    def test_invalid_values_are_rejected(self):
        bad = {
            'p30_high': 0.05,          # p30_high 必须大于 p30_medium
            'p30_medium': 0.5,
            'medium_per_day': 13,
            'medium_min_interval_hours': 0,
            'downgrade_residency_hours': 200,
            'max_same_level_days': 0,
            'daily_alert_cap': 0,
            'pierce_dnd_level': 'urgent',
            'notify_sms_on_high': 'yes',
            'low_interval_days': 5,    # 不在 low_interval_options 中
        }
        errors = grading.validate_config(grading.merge_config(bad))
        self.assertGreaterEqual(len(errors), 8)
        with self.assertRaises(ValueError):
            grading.merge_config(bad, validate=True)

    def test_nan_inf_and_bool_fall_back_to_default(self):
        # _as_number 拒绝非有限值/布尔值，merge_config 回退到默认而非写库；
        # 因此校验不会报错，但写库值也不会被污染（回归点：不能把 NaN 存进配置）
        for value in (float('nan'), float('inf'), True, 'abc'):
            with self.subTest(value=value):
                merged = grading.merge_config({'p30_high': value})
                self.assertEqual(merged['p30_high'], grading.DEFAULT_CONFIG['p30_high'])
                self.assertEqual(grading.validate_config(merged), [])

    def test_unknown_keys_are_ignored(self):
        merged = grading.merge_config({'not_a_key': 1})
        self.assertNotIn('not_a_key', merged)
