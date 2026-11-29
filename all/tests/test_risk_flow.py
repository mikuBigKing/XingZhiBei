# -*- coding: utf-8 -*-
"""端到端流程测试：上传 -> 基线 -> 定级 -> 告警 -> 复核 -> 机构看板隔离。

运行（Windows，需先装好 requirements.txt）：
    cd all
    set DJANGO_DEBUG=1 && set DJANGO_SECRET_KEY=tests-only-key
    python manage.py test tests -v 2
"""
from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

import risk_core
from diagnosis.models import (Alert, EcgRecord, GlucoseSample, Organization,
                              OrgMembership, RecheckEvent, RecheckTask,
                              ResidentAuthorization, RiskLevelState,
                              RiskSnapshot)
from ecg import grading
from tests.synthetic import ecg_samples, irregular_rr, regular_rr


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

    def test_rejected_waveform_is_stored_but_not_graded(self):
        out = risk_core.ingest_ecg(self.user, [0.0] * 7500, 250, source='manual')
        self.assertFalse(out['ok'])
        self.assertEqual(out['status'], 'rejected')
        self.assertFalse(RiskLevelState.objects.filter(user=self.user).exists())

    def test_irregular_ecg_escalates_to_high_and_alerts(self):
        risk_core.ingest_ecg(self.user, ecg_samples(regular_rr()), 250, source='manual')
        out = risk_core.ingest_ecg(self.user, ecg_samples(irregular_rr()), 250, source='manual')
        self.assertEqual(out['conclusion'], 'suspected_af')
        state = RiskLevelState.objects.get(user=self.user)
        self.assertEqual(state.level, grading.LEVEL_HIGH)
        alert = Alert.objects.filter(user=self.user, category='af_risk').first()
        self.assertIsNotNone(alert)
        self.assertEqual(alert.level, 'HIGH')
        task = RecheckTask.objects.filter(user=self.user, status='pending').first()
        self.assertIn('sms', task.channels)
        self.assertTrue(RecheckEvent.objects.filter(user=self.user, action='escalated').exists())

    def test_reanalyze_requires_owner(self):
        out = risk_core.ingest_ecg(self.user, ecg_samples(regular_rr()), 250, source='manual')
        record = EcgRecord.objects.get(pk=out['record_id'])
        other = User.objects.create_user('resident_b')
        with self.assertRaises(PermissionError):
            risk_core.reanalyze_record(other, record)
        self.assertTrue(risk_core.reanalyze_record(self.user, record)['ok'])


class RiskAssessmentTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('resident_c', password='Test-pass-123')
        risk_core.update_profile(self.user, age=71, diabetes_years=14, hba1c=9.1,
                                 hypertension=True, osa=True)
        now = timezone.now()
        for minutes, value in ((5, 150), (35, 188), (65, 132), (95, 210), (125, 96)):
            GlucoseSample.objects.create(user=self.user, value=value,
                                         created_at=now - timedelta(minutes=minutes))

    def test_assess_persists_snapshot(self):
        out = risk_core.assess_risk(self.user)
        self.assertGreaterEqual(out['p30'], 0.0)
        self.assertLessEqual(out['p30'], 1.0)
        self.assertLessEqual(out['ci'][0], out['p30'])
        self.assertGreaterEqual(out['ci'][1], out['p30'])
        self.assertEqual(out['model']['status'], 'prior_uncalibrated')
        self.assertIsNotNone(RiskSnapshot.objects.filter(user=self.user).first())
        self.assertEqual(out['state']['level'], RiskLevelState.objects.get(user=self.user).level)

    def test_red_flag_forces_high(self):
        out = risk_core.assess_risk(self.user, red_flags=['syncope'])
        self.assertEqual(out['state']['level'], grading.LEVEL_HIGH)

    def test_recheck_task_can_be_completed(self):
        risk_core.assess_risk(self.user)
        task = risk_core.pending_tasks(self.user).first()
        result = risk_core.complete_recheck(task, self.user, note='测试完成')
        self.assertTrue(result['ok'])
        task.refresh_from_db()
        self.assertEqual(task.status, 'completed')
        self.assertTrue(RecheckEvent.objects.filter(user=self.user, action='completed').exists())

    def test_config_roundtrip(self):
        risk_core.update_config({'low_interval_days': 3}, user=self.user)
        self.assertEqual(risk_core.get_config(refresh=True)['low_interval_days'], 3)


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

    def test_board_masks_names(self):
        board = risk_core.org_risk_board(self.staff)
        self.assertNotIn('resident_x', board['rows'][0]['display_name'])
        self.assertIn('**', board['rows'][0]['display_name'])

    def test_non_org_user_is_denied(self):
        with self.assertRaises(PermissionError):
            risk_core.org_risk_board(self.resident)

    def test_revoked_authorization_disappears(self):
        ResidentAuthorization.objects.filter(org=self.org, resident=self.resident).update(
            revoked_at=timezone.now())
        board = risk_core.org_risk_board(self.staff)
        self.assertEqual(board['rows'], [])
