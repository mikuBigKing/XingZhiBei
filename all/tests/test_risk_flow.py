# -*- coding: utf-8 -*-
"""端到端流程测试：上传 -> 基线 -> 定级 -> 告警 -> 复核 -> 机构看板隔离。

断言口径（与实现契约一致，均为实测值）：
- 评级边界 >= ；中风险复核间隔 240 分钟，低风险 10080 分钟（7 天）
- 快照落库节流 15 分钟；persist=False 时五张表零副作用
- 每日告警上限 3 次（category='af_risk'）
"""
from datetime import time, timedelta

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.utils import timezone

import health_core
import risk_core
from diagnosis.models import (Alert, AlertSettings, DeviceToken, EcgRecord,
                              GlucoseSample, Organization, OrgMembership,
                              RecheckEvent, RecheckTask,
                              ResidentAuthorization, RiskLevelState,
                              RiskSnapshot)
from ecg import grading
from tests.synthetic import ecg_samples, irregular_rr, regular_rr

MODEL_VERSION = 'risk30-prior-logistic-2026.11-v1'


class EcgIngestTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('resident_a', password='Test-pass-123')
        risk_core.update_profile(self.user, age=68, diabetes_years=12, hba1c=8.7,
                                 hypertension=True)

    def test_first_normal_ecg_becomes_baseline(self):
        out = risk_core.ingest_ecg(self.user, ecg_samples(regular_rr()), 250,
                                   source='manual', device_id='test-dev')
        self.assertTrue(out['ok'])
        self.assertEqual(out['conclusion'], 'normal')
        self.assertEqual(EcgRecord.objects.filter(user=self.user).count(), 1)
        baseline = risk_core.current_baseline(self.user)
        self.assertIsNotNone(baseline)
        self.assertEqual(baseline['version'], 1)
        self.assertIsNotNone(RiskLevelState.objects.get(user=self.user))
        self.assertTrue(RecheckTask.objects.filter(user=self.user, status='pending').exists())

    def test_waveform_roundtrip(self):
        out = risk_core.ingest_ecg(self.user, ecg_samples(regular_rr()), 250, source='manual')
        record = EcgRecord.objects.get(pk=out['record_id'])
        payload = risk_core.waveform_payload(record)
        self.assertEqual(payload['sample_rate'], 250)
        self.assertGreater(len(payload['samples']), 1000)
        # 存储波形按 250Hz 重采样，长度应约等于时长 * 250
        self.assertAlmostEqual(len(payload['samples']) / 250.0, record.duration_s, delta=0.5)

    def test_rejected_waveform_is_stored_but_not_graded(self):
        out = risk_core.ingest_ecg(self.user, [0.0] * 7500, 250, source='manual')
        self.assertFalse(out['ok'])
        self.assertEqual(out['status'], 'rejected')
        # 记录本身仍要落库（便于事后复核），但不产生等级/任务
        record = EcgRecord.objects.get(pk=out['record_id'])
        self.assertEqual(record.status, 'rejected')
        self.assertFalse(RiskLevelState.objects.filter(user=self.user).exists())

    def test_irregular_ecg_escalates_to_high_and_alerts(self):
        risk_core.ingest_ecg(self.user, ecg_samples(regular_rr()), 250, source='manual')
        with self.captureOnCommitCallbacks(execute=True):
            out = risk_core.ingest_ecg(self.user, ecg_samples(irregular_rr()), 250,
                                       source='manual')
        self.assertEqual(out['conclusion'], 'suspected_af')
        state = RiskLevelState.objects.get(user=self.user)
        self.assertEqual(state.level, grading.LEVEL_HIGH)
        alert = Alert.objects.filter(user=self.user, category='af_risk').first()
        self.assertIsNotNone(alert)
        self.assertEqual(alert.level, 'HIGH')
        # 高风险同时走 sms/org/family（默认开关全开），且邮件回调已执行
        task = RecheckTask.objects.filter(user=self.user, status='pending').first()
        self.assertEqual(task.channels, ['inapp', 'sms', 'org', 'family'])
        self.assertNotEqual(alert.email_note, 'pending')
        self.assertTrue(RecheckEvent.objects.filter(user=self.user, action='escalated').exists())

    @override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
    def test_high_alert_is_created_even_during_dnd(self):
        # 免打扰只影响邮件，不影响站内告警；高风险必须穿透免打扰真正发出邮件
        self.user.email = 'resident_a@example.com'
        self.user.save(update_fields=['email'])
        AlertSettings.objects.create(user=self.user, email_enabled=True,
                                     dnd_start=time(0, 0), dnd_end=time(23, 59))
        with self.captureOnCommitCallbacks(execute=True):
            risk_core.grade(self.user, {'p30': None}, red_flags=['syncope'])
        alert = Alert.objects.filter(user=self.user, category='af_risk').first()
        self.assertIsNotNone(alert)
        self.assertEqual(grading.should_pierce_dnd(grading.LEVEL_HIGH), True)
        # force=True 必须绕过 health_core 的 DND 判断（R2 P1：此前 pierce 对邮件零效果）
        self.assertTrue(alert.email_sent)
        self.assertEqual(alert.email_note, 'sent')

    def test_scan_recheck_reminds_three_times_then_misses(self):
        """提醒按 interval 分批、满 3 次才记 missed，并推进下一次复核时间。"""
        user = User.objects.create_user('resident_remind')
        risk_core.grade(user, {'p30': 0.15})
        RecheckTask.objects.filter(user=user).delete()
        now = timezone.now()
        risk_core.scan_recheck(now=now)
        task = RecheckTask.objects.get(user=user, status='pending')
        task.interval_minutes = 240
        task.due_at = now - timedelta(hours=13)
        task.attempts = 0
        task.save()
        reminded = [risk_core.scan_recheck(now=now)['reminded'] for _ in range(3)]
        task.refresh_from_db()
        self.assertEqual(reminded, [1, 1, 1])
        self.assertEqual(task.attempts, 3)
        self.assertEqual(task.status, 'pending')
        self.assertEqual(RecheckEvent.objects.filter(task=task, action='reminded').count(), 4)
        missed = risk_core.scan_recheck(now=now)
        self.assertEqual(missed['missed'], 1)
        task.refresh_from_db()
        self.assertEqual(task.status, 'missed')
        self.assertTrue(RecheckEvent.objects.filter(task=task, action='missed').exists())
        state = RiskLevelState.objects.get(user=user)
        self.assertGreater(state.next_recheck_at, now)

    def test_alert_cap_resets_next_day(self):
        """每日 3 次上限按本地自然日计：昨天的告警不能吃掉今天的额度。"""
        for _ in range(3):
            Alert.objects.create(user=self.user, category='af_risk', level='HIGH',
                                 title='t', message='m')
        Alert.objects.filter(user=self.user).update(
            created_at=timezone.now() - timedelta(days=1))
        config = risk_core.get_config(refresh=True)
        alert = risk_core._create_risk_alert(self.user, 'high', '今日告警', '内容',
                                             force=True, config=config)
        self.assertIsNotNone(alert)
        self.assertEqual(Alert.objects.filter(user=self.user, category='af_risk').count(), 4)

    def test_reanalyze_requires_owner(self):
        out = risk_core.ingest_ecg(self.user, ecg_samples(regular_rr()), 250, source='manual')
        record = EcgRecord.objects.get(pk=out['record_id'])
        other = User.objects.create_user('resident_b')
        with self.assertRaises(PermissionError):
            risk_core.reanalyze_record(other, record)
        self.assertTrue(risk_core.reanalyze_record(self.user, record)['ok'])

    def test_baseline_is_per_device(self):
        risk_core.ingest_ecg(self.user, ecg_samples(regular_rr()), 250,
                             source='manual', device_id='dev-1')
        self.assertEqual(risk_core.current_baseline(self.user, device_id='dev-1')['version'], 1)
        self.assertIsNone(risk_core.current_baseline(self.user, device_id='dev-2'))

    def test_demo_record_cannot_be_baseline(self):
        out = risk_core.ingest_ecg(self.user, ecg_samples(regular_rr()), 250, source='demo')
        self.assertTrue(out['ok'])
        self.assertFalse(out['baseline']['ok'])
        self.assertIn('演示数据', out['baseline']['message'])
        self.assertIsNone(risk_core.current_baseline(self.user))


class RiskAssessmentTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('resident_c', password='Test-pass-123')
        risk_core.update_profile(self.user, age=71, diabetes_years=14, hba1c=9.1,
                                 hypertension=True, osa=True)
        # get_config 有 60 秒进程缓存，跨用例的 update_config 会污染默认值
        risk_core.get_config(refresh=True)
        now = timezone.now()
        for minutes, value in ((5, 150), (35, 188), (65, 132), (95, 210), (125, 96)):
            GlucoseSample.objects.create(user=self.user, value=value,
                                         created_at=now - timedelta(minutes=minutes))

    def test_assess_persists_snapshot_with_model_identity(self):
        out = risk_core.assess_risk(self.user)
        self.assertGreaterEqual(out['p30'], 0.0)
        self.assertLessEqual(out['p30'], 1.0)
        self.assertLessEqual(out['ci'][0], out['p30'])
        self.assertGreaterEqual(out['ci'][1], out['p30'])
        # 证明真的加载了 models/risk30_logistic.json，而不是缺文件时的默认模型
        self.assertEqual(out['model']['version'], MODEL_VERSION)
        snapshot = RiskSnapshot.objects.get(user=self.user)
        self.assertEqual(snapshot.model_version, MODEL_VERSION)
        self.assertEqual(snapshot.model_status, 'prior_uncalibrated')
        self.assertEqual(out['state']['level'], RiskLevelState.objects.get(user=self.user).level)

    def test_snapshot_is_throttled_to_15_minutes(self):
        first = risk_core.assess_risk(self.user, source='api')
        self.assertIsNotNone(first['snapshot_id'])
        second = risk_core.assess_risk(self.user, source='api')
        self.assertIsNone(second['snapshot_id'])
        self.assertEqual(RiskSnapshot.objects.filter(user=self.user).count(), 1)
        # 把上一条快照时间往前拨 16 分钟，新的评估应落库
        RiskSnapshot.objects.filter(user=self.user).update(
            assessed_at=timezone.now() - timedelta(minutes=16))
        third = risk_core.assess_risk(self.user, source='api')
        self.assertIsNotNone(third['snapshot_id'])
        self.assertEqual(RiskSnapshot.objects.filter(user=self.user).count(), 2)

    def test_persist_false_has_no_side_effects(self):
        models = (RiskSnapshot, RiskLevelState, RecheckTask, RecheckEvent, Alert)
        before = [m.objects.count() for m in models]
        out = risk_core.assess_risk(self.user, persist=False)
        self.assertIsNone(out['snapshot_id'])
        self.assertEqual([m.objects.count() for m in models], before)
        self.assertEqual(out['state']['level'], grading.LEVEL_MEDIUM)

    def test_p30_missing_falls_back_to_medium(self):
        # p30 缺失走 grade 兜底分支（assess_risk 总会算出 p30）
        out = risk_core.grade(self.user, {'p30': None})
        self.assertEqual(out['level'], grading.LEVEL_MEDIUM)
        self.assertIn('p30_missing', out['rules_fired'])

    def test_red_flag_forces_high(self):
        out = risk_core.assess_risk(self.user, red_flags=['syncope'])
        self.assertEqual(out['state']['level'], grading.LEVEL_HIGH)

    def test_medium_recheck_needs_240_minutes(self):
        out = risk_core.assess_risk(self.user, samples=[])
        self.assertEqual(out['state']['level'], grading.LEVEL_MEDIUM)
        task = RecheckTask.objects.get(user=self.user, status='pending')
        self.assertEqual(task.interval_minutes, 240)
        self.assertEqual(task.level_at_creation, grading.LEVEL_MEDIUM)
        delta = task.due_at - timezone.now()
        self.assertLess(abs(delta.total_seconds()), 120)

    def test_low_recheck_uses_7_days(self):
        user = User.objects.create_user('resident_low')
        risk_core.update_profile(user, age=45)
        out = risk_core.grade(user, {'p30': 0.01})
        self.assertEqual(out['level'], grading.LEVEL_LOW)
        task = RecheckTask.objects.get(user=user, status='pending')
        self.assertEqual(task.interval_minutes, 10080)
        self.assertAlmostEqual((task.due_at - timezone.now()).total_seconds(),
                               7 * 24 * 3600, delta=120)

    def test_recheck_task_can_be_completed_and_advances_schedule(self):
        risk_core.assess_risk(self.user, samples=[])
        task = risk_core.pending_tasks(self.user).first()
        result = risk_core.complete_recheck(task, self.user, note='测试完成')
        self.assertTrue(result['ok'])
        task.refresh_from_db()
        self.assertEqual(task.status, 'completed')
        self.assertTrue(RecheckEvent.objects.filter(user=self.user, action='completed').exists())
        state = RiskLevelState.objects.get(user=self.user)
        self.assertAlmostEqual((state.next_recheck_at - timezone.now()).total_seconds(),
                               240 * 60, delta=180)

    def test_complete_other_users_task_is_denied(self):
        risk_core.assess_risk(self.user, samples=[])
        task = risk_core.pending_tasks(self.user).first()
        other = User.objects.create_user('resident_other')
        with self.assertRaises(PermissionError):
            risk_core.complete_recheck(task, other)

    def test_daily_alert_cap_is_three(self):
        risk_core.grade(self.user, {'p30': 0.01})  # 先进入低风险
        alerts = []
        for _ in range(4):
            RiskLevelState.objects.filter(user=self.user).update(
                level=grading.LEVEL_LOW, set_at=timezone.now(),
                next_recheck_at=timezone.now(), pending_level='', confirm_streak=0,
                stable_since=timezone.now(), residency_until=timezone.now(), source='init')
            out = risk_core.grade(self.user, {'p30': None}, red_flags=['syncope'])
            alerts.append(out['alert_id'])
        self.assertEqual(alerts[:3], [a for a in alerts[:3] if a is not None])
        self.assertIsNone(alerts[3])
        self.assertEqual(Alert.objects.filter(user=self.user, category='af_risk').count(), 3)

    def test_same_level_over_14_days_forces_reassess(self):
        first = risk_core.grade(self.user, {'p30': 0.15})
        self.assertEqual(first['action'], 'init')
        RiskLevelState.objects.filter(user=self.user).update(
            set_at=timezone.now() - timedelta(days=15))
        out = risk_core.grade(self.user, {'p30': 0.15})
        self.assertEqual(out['action'], 'reassess')
        state = RiskLevelState.objects.get(user=self.user)
        # 重评会把 set_at 推到当前时间，重置 14 天计时
        self.assertLess((timezone.now() - state.set_at).total_seconds(), 60)
        self.assertEqual(state.level, grading.LEVEL_MEDIUM)
        # 强制重评必须留痕：等级不变，但要写一条 reminded 事件并带复核任务
        event = RecheckEvent.objects.get(user=self.user, action='reminded')
        self.assertIsNotNone(event.task_id)
        self.assertIn('强制重评', event.note)

    def test_scan_recheck_creates_once_and_marks_missed(self):
        user = User.objects.create_user('resident_scan')
        risk_core.grade(user, {'p30': 0.15})
        RecheckTask.objects.filter(user=user).delete()
        now = timezone.now()
        first = risk_core.scan_recheck(now=now)
        self.assertEqual(first['created'], 1)
        second = risk_core.scan_recheck(now=now)
        self.assertEqual(second['created'], 0)
        self.assertEqual(RecheckTask.objects.filter(user=user, status='pending').count(), 1)

        task = RecheckTask.objects.get(user=user, status='pending')
        task.interval_minutes = 240
        task.due_at = now - timedelta(hours=5)
        task.attempts = 3
        task.save()
        result = risk_core.scan_recheck(now=now)
        self.assertEqual(result['missed'], 1)
        task.refresh_from_db()
        self.assertEqual(task.status, 'missed')
        self.assertTrue(RecheckEvent.objects.filter(user=user, action='missed').exists())

    def test_risk_history_is_ascending_and_limit_keeps_latest(self):
        values = []
        for _ in range(3):
            out = risk_core.assess_risk(self.user, samples=[])
            if out['snapshot_id'] is None:  # 绕过 15 分钟节流
                RiskSnapshot.objects.filter(user=self.user).update(
                    assessed_at=timezone.now() - timedelta(minutes=20))
                out = risk_core.assess_risk(self.user, samples=[])
            self.assertIsNotNone(out['snapshot_id'])
            values.append(out['p30'])
        self.assertEqual(RiskSnapshot.objects.filter(user=self.user).count(), 3)
        history = risk_core.risk_history(self.user, hours=24)
        self.assertEqual(len(history), 3)
        self.assertEqual([h['p30'] for h in history], values)
        self.assertLessEqual(history[0]['t'], history[-1]['t'])
        latest = risk_core.risk_history(self.user, hours=24, limit=1)
        self.assertEqual(len(latest), 1)
        self.assertEqual(latest[0]['p30'], values[-1])

    def test_config_rejects_invalid_value_and_unknown_key(self):
        with self.assertRaises(ValueError):
            risk_core.update_config({'p30_high': 0.05}, user=self.user)
        self.assertEqual(risk_core.get_config(refresh=True)['p30_high'], 0.30)
        out = risk_core.update_config({'nope': 1, 'low_interval_days': 3}, user=self.user)
        self.assertEqual(out['rejected'], ['nope'])
        self.assertEqual(out['applied'], {'low_interval_days': 3})
        self.assertEqual(risk_core.get_config(refresh=True)['low_interval_days'], 3)

    def test_same_level_assessment_keeps_downgrade_timer(self):
        """R2-10 集成回归：low->medium->low 不得重开 24 h 降级计时。"""
        user = User.objects.create_user('resident_timer', password='Test-pass-123')
        risk_core.update_profile(user, age=45)
        risk_core.get_config(refresh=True)
        risk_core.grade(user, {'p30': 0.15})          # medium init
        state = RiskLevelState.objects.get(user=user)
        t0 = timezone.now() - timedelta(hours=30)
        RiskLevelState.objects.filter(user=user).update(
            set_at=t0, residency_until=t0 + timedelta(hours=24), stable_since=None)
        first = risk_core.grade(user, {'p30': 0.01})  # 提出 low：记录稳定起点
        self.assertEqual(first['action'], 'hold')
        stable = RiskLevelState.objects.get(user=user).stable_since
        self.assertIsNotNone(stable)
        # 同级评估不能清空计时
        risk_core.grade(user, {'p30': 0.15})
        self.assertEqual(RiskLevelState.objects.get(user=user).stable_since, stable)
        # 再次低风险：仍不足 24 h，保持 medium 且起点不重开
        again = risk_core.grade(user, {'p30': 0.01})
        self.assertEqual(again['action'], 'hold')
        self.assertEqual(RiskLevelState.objects.get(user=user).level, grading.LEVEL_MEDIUM)
        self.assertEqual(RiskLevelState.objects.get(user=user).stable_since, stable)


class DeviceTokenTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('resident_tok', password='Test-pass-123')

    def test_scope_expiry_and_revocation(self):
        issued = risk_core.issue_device_token(self.user, 'dev-A', scopes=['ecg:upload'])
        self.assertTrue(issued['ok'])
        token = issued['token']
        self.assertEqual(risk_core.resolve_device_token(token, required_scope='ecg:upload'),
                         self.user)
        # scope 不足
        self.assertIsNone(risk_core.resolve_device_token(token, required_scope='ecg:read'))
        self.assertIsNone(risk_core.resolve_device_token('not-a-token', required_scope='ecg:upload'))
        # 过期
        DeviceToken.objects.filter(user=self.user).update(
            expires_at=timezone.now() - timedelta(seconds=1))
        self.assertIsNone(risk_core.resolve_device_token(token, required_scope='ecg:upload'))
        # 吊销后不能复用同一设备
        risk_core.revoke_device_token(self.user, 'dev-A')
        self.assertIsNone(risk_core.resolve_device_token(token, required_scope='ecg:upload'))
        again = risk_core.issue_device_token(self.user, 'dev-A')
        self.assertFalse(again['ok'])


class OrgBoardIsolationTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name='示例社区卫生服务中心', code='ORG-TEST')
        self.staff = User.objects.create_user('org_staff', password='Test-pass-123')
        OrgMembership.objects.create(user=self.staff, org=self.org, role='admin')
        self.resident = User.objects.create_user('resident_x')
        ResidentAuthorization.objects.create(org=self.org, resident=self.resident)
        self.outsider = User.objects.create_user('resident_y')
        risk_core.grade(self.resident, {'p30': 0.42}, red_flags=['syncope'])
        risk_core.grade(self.outsider, {'p30': 0.55}, red_flags=['syncope'])

    def test_board_only_contains_authorized_residents(self):
        board = risk_core.org_risk_board(self.staff)
        ids = [row['resident_id'] for row in board['rows']]
        self.assertEqual(ids, [self.resident.id])
        self.assertNotIn(self.outsider.id, ids)

    def test_board_masks_names_and_reports_latest_p30(self):
        # setUp 的 grade 高风险已建 1 条未读告警；grade() 不落快照，看板 p30 取 assess 快照
        RiskSnapshot.objects.create(
            user=self.resident, assessed_at=timezone.now(), window_minutes=30,
            p30=0.42, ci_low=0.3, ci_high=0.55, evidence_level='high',
            data_completeness=0.8, source='api')
        board = risk_core.org_risk_board(self.staff)
        row = board['rows'][0]
        self.assertEqual(row['display_name'], 'r**')
        self.assertEqual(row['level'], grading.LEVEL_HIGH)
        self.assertEqual(row['p30'], 0.42)
        self.assertEqual(row['unread_alerts'], 1)
        self.assertEqual(Alert.objects.filter(user=self.resident, is_read=False).count(), 1)

    def test_inactive_resident_disappears(self):
        User.objects.filter(pk=self.resident.pk).update(is_active=False)
        board = risk_core.org_risk_board(self.staff)
        self.assertEqual(board['rows'], [])
        # total 统计的是有效授权（已排除停用账号）
        self.assertEqual(board['total'], 0)

    def test_non_org_user_is_denied(self):
        with self.assertRaises(PermissionError):
            risk_core.org_risk_board(self.resident)

    def test_revoked_authorization_disappears(self):
        ResidentAuthorization.objects.filter(org=self.org, resident=self.resident).update(
            revoked_at=timezone.now())
        board = risk_core.org_risk_board(self.staff)
        self.assertEqual(board['rows'], [])


class AlertEmailTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('resident_mail', email='r@example.com')

    def test_email_skipped_when_disabled_or_dnd(self):
        settings_obj = health_core.get_alert_settings(self.user)
        ok, reason = health_core._send_alert_email(self.user, '标题', '内容', settings_obj)
        self.assertFalse(ok)
        self.assertEqual(reason, 'disabled')

        AlertSettings.objects.update_or_create(
            user=self.user, defaults={'email_enabled': True,
                                      'dnd_start': time(0, 0), 'dnd_end': time(23, 59)})
        settings_obj = health_core.get_alert_settings(self.user)
        ok, reason = health_core._send_alert_email(self.user, '标题', '内容', settings_obj)
        self.assertFalse(ok)
        self.assertEqual(reason, 'dnd')

    @override_settings(EMAIL_BACKEND='django.core.mail.backends.console.EmailBackend')
    def test_console_backend_is_reported_not_sent(self):
        AlertSettings.objects.update_or_create(
            user=self.user, defaults={'email_enabled': True})
        settings_obj = health_core.get_alert_settings(self.user)
        ok, reason = health_core._send_alert_email(self.user, '标题', '内容', settings_obj)
        self.assertFalse(ok)
        self.assertEqual(reason, 'disabled_console_backend')


class OsaTriStateTests(TestCase):
    """OSA 三态：None=未采集按缺失，False=明确无病史按 0 参与打分。"""

    PROFILE = {'age': 70, 'diabetes_years': 12, 'hba1c': 8.7,
               'hypertension': True, 'bmi': 28}

    def _features(self, osa):
        from ecg.risk import build_features
        profile = dict(self.PROFILE, osa=osa)
        return build_features({}, profile, {'heart_rate': 72})

    def test_none_is_missing_and_false_participates(self):
        from ecg.risk import compute_p30
        model, source = risk_core.risk_model()
        self.assertIn('risk30_logistic.json', source)

        none_features = self._features(None)
        false_features = self._features(False)
        true_features = self._features(True)
        self.assertIsNone(none_features['osa'])
        self.assertEqual(false_features['osa'], 0)
        self.assertEqual(true_features['osa'], 1)

        none_result = compute_p30(none_features, model)
        false_result = compute_p30(false_features, model)
        true_result = compute_p30(true_features, model)
        # None 按缺失处理；False 是明确阴性，进入模型（reference=0，z=0，贡献 0）
        self.assertIn('osa', none_result['missing_features'])
        self.assertNotIn('osa', false_result['missing_features'])
        # True 有可见贡献：p30 必须高于 None/False，且 osa 进入归因列表
        self.assertGreater(true_result['p30'], false_result['p30'])
        self.assertGreater(true_result['p30'], none_result['p30'])
        self.assertIn('osa', [c['feature'] for c in true_result['top_attributions']])
        # 缺失只影响完整度/区间宽度，不改变 False 与 None 的点估计（z=0 与缺失同值）
        self.assertEqual(false_result['p30'], none_result['p30'])
