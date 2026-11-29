# -*- coding: utf-8 -*-
"""Django 页面层：登录保护 / 机构看板过滤 / 数据读取失败降级提示。"""
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.utils import timezone

import risk_core
from diagnosis.models import (Organization, OrgMembership, RecheckEvent,
                              RecheckTask, ResidentAuthorization)
from ecg import grading


@override_settings(ROOT_URLCONF='tests.urls_test')
class ViewSmokeTests(TestCase):
    def setUp(self):
        self.resident = User.objects.create_user('view_resident', password='Test-pass-123')
        self.staff = User.objects.create_user('view_staff', password='Test-pass-123',
                                              is_staff=True)
        risk_core.grade(self.resident, {'p30': 0.15})

    def test_risk_center_requires_login(self):
        resp = self.client.get('/risk/')
        self.assertEqual(resp.status_code, 302)
        self.assertIn('login', resp['Location'])

    def test_risk_center_renders_for_resident(self):
        self.client.force_login(self.resident)
        resp = self.client.get('/risk/')
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.context['data_error'])
        self.assertFalse(resp.context['can_edit_config'])
        self.assertEqual(resp.context['state']['level'], grading.LEVEL_MEDIUM)
        self.assertIsNotNone(resp.context['tasks'])

    def test_staff_can_edit_config_flag(self):
        self.client.force_login(self.staff)
        resp = self.client.get('/risk/')
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.context['can_edit_config'])

    @mock.patch('risk_core.current_state', side_effect=RuntimeError('db down'))
    def test_data_error_shows_warning(self, _patched):
        self.client.force_login(self.resident)
        resp = self.client.get('/risk/')
        self.assertEqual(resp.status_code, 200)  # 降级而不是 500
        self.assertTrue(resp.context['data_error'])
        self.assertContains(resp, '部分数据读取失败')

    def test_recheck_center_renders_events(self):
        RecheckEvent.objects.create(user=self.resident, task=None, action='reminded',
                                    note='提醒', level_from='medium', level_to='medium')
        self.client.force_login(self.resident)
        resp = self.client.get('/risk/recheck/')
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.context['data_error'])
        self.assertEqual(resp.context['events'][0]['note'], '提醒')
        self.assertContains(resp, '提醒')
        self.assertTrue(RecheckTask.objects.filter(user=self.resident).exists())

    @mock.patch('risk_core.current_state', side_effect=RuntimeError('db down'))
    def test_recheck_center_data_error_shows_warning(self, _patched):
        self.client.force_login(self.resident)
        resp = self.client.get('/risk/recheck/')
        self.assertEqual(resp.status_code, 200)  # 降级而不是 500
        self.assertTrue(resp.context['data_error'])
        self.assertContains(resp, '部分数据读取失败')


@override_settings(ROOT_URLCONF='tests.urls_test')
class RiskBoardViewTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name='中心', code='ORG-VIEW')
        self.staff = User.objects.create_user('board_staff', password='Test-pass-123')
        OrgMembership.objects.create(user=self.staff, org=self.org, role='admin')
        self.resident = User.objects.create_user('board_resident')
        ResidentAuthorization.objects.create(org=self.org, resident=self.resident)
        self.outsider = User.objects.create_user('board_outsider')
        risk_core.grade(self.resident, {'p30': 0.42}, red_flags=['syncope'])

    def test_non_org_user_redirected(self):
        self.client.force_login(self.outsider)
        resp = self.client.get('/risk/board/')
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp['Location'], '/risk/')

    def test_board_shows_only_authorized_and_masks_name(self):
        self.client.force_login(self.staff)
        resp = self.client.get('/risk/board/')
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.context['data_error'])
        rows = resp.context['board']['rows']
        self.assertEqual([row['resident_id'] for row in rows], [self.resident.id])
        self.assertContains(resp, 'b**')
        self.assertNotContains(resp, 'board_outsider')

    @mock.patch('risk_core.org_risk_board', side_effect=RuntimeError('db down'))
    def test_board_data_error_shows_warning(self, _patched):
        self.client.force_login(self.staff)
        resp = self.client.get('/risk/board/')
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.context['data_error'])
        self.assertContains(resp, '看板数据读取失败')
