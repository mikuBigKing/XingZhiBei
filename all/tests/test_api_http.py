# -*- coding: utf-8 -*-
"""FastAPI HTTP 层回归：鉴权 / 参数校验 / 越权 / 配置权限 / 机构看板。

运行前提：venv 已安装 fastapi + httpx（本机已装）。所有写请求必须带
X-Requested-With: XMLHttpRequest（same_origin_write_guard 中间件）。
使用 TransactionTestCase：FastAPI 端点在线程池里另开数据库连接，只有已提交
的数据对其他连接可见。
"""
import os
import sys
from datetime import timedelta
from pathlib import Path

os.environ.setdefault('GLUCOSE_INPUT_COOLDOWN', '0')

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / 'yc' / 'glucose_prediction_system' / 'backend'
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from django.contrib.auth.models import User  # noqa: E402
from django.contrib.sessions.backends.db import SessionStore  # noqa: E402
from django.test import TransactionTestCase  # noqa: E402
from django.utils import timezone  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import main as api  # noqa: E402
import risk_core  # noqa: E402
from diagnosis.models import (Alert, EcgRecord, Organization, OrgMembership,  # noqa: E402
                              RecheckEvent, RecheckTask, ResidentAuthorization,
                              RiskLevelState, RiskSnapshot)
from tests.synthetic import ecg_samples, regular_rr  # noqa: E402

WRITE_HEADERS = {'X-Requested-With': 'XMLHttpRequest'}


class ApiTestCase(TransactionTestCase):
    def setUp(self):
        self.http = TestClient(api.app)
        self.user = User.objects.create_user('api_user', password='Test-pass-123')
        self.staff = User.objects.create_user('api_staff', password='Test-pass-123',
                                              is_staff=True)
        self.cookies = {u.username: self._session_cookies(u)
                        for u in (self.user, self.staff)}

    def tearDown(self):
        # get_config 有 60 秒进程缓存；本类会改配置，跑完必须刷新避免污染后续用例
        risk_core.get_config(refresh=True)

    @staticmethod
    def _session_cookies(user):
        session = SessionStore()
        session[api._SESSION_KEY] = str(user.pk)
        session[api._BACKEND_SESSION_KEY] = api._AUTH_BACKEND
        session[api._HASH_SESSION_KEY] = user.get_session_auth_hash()
        session.save()
        return {'sessionid': session.session_key}

    def login(self, user):
        return self.cookies[user.username]

    def post(self, url, user=None, device_token=None, **kwargs):
        headers = dict(WRITE_HEADERS)
        cookies = self.login(user) if user is not None else {}
        if device_token is not None:
            headers['x-device-token'] = device_token
        kwargs.setdefault('json', {})
        return self.http.post(url, headers=headers, cookies=cookies, **kwargs)

    def put(self, url, user, **kwargs):
        kwargs.setdefault('json', {})
        return self.http.put(url, headers=WRITE_HEADERS,
                             cookies=self.login(user), **kwargs)


class HealthAndAuthTests(ApiTestCase):
    def test_health_does_not_leak_model_paths(self):
        resp = self.http.get('/health')
        self.assertEqual(resp.status_code, 200)
        payload = resp.json()
        self.assertEqual(set(payload.keys()), {'status', 'model_ready'})
        self.assertEqual(payload['status'], 'ok')
        self.assertIsInstance(payload['model_ready'], bool)
        text = resp.text.lower()
        for leaked in ('models', '.json', '.pkl', '.pth', 'error', 'traceback'):
            self.assertNotIn(leaked, text)

    def test_ecg_upload_requires_login_or_device_token(self):
        resp = self.post('/api/ecg/upload', json={'samples': [0.0] * 100,
                                                  'sample_rate': 250})
        self.assertEqual(resp.status_code, 401)
        self.assertIn('未登录', resp.json()['detail'])

    def test_device_token_without_upload_scope_is_rejected(self):
        issued = risk_core.issue_device_token(self.user, 'api-dev', scopes=['ecg:read'])
        resp = self.post('/api/ecg/upload', device_token=issued['token'],
                         json={'samples': [0.0] * 100, 'sample_rate': 250})
        self.assertEqual(resp.status_code, 401)
        self.assertIn('ecg:upload', resp.json()['detail'])

    def test_device_token_with_upload_scope_can_upload(self):
        issued = risk_core.issue_device_token(self.user, 'api-dev', scopes=['ecg:upload'])
        resp = self.post('/api/ecg/upload', device_token=issued['token'],
                         json={'samples': ecg_samples(regular_rr()), 'sample_rate': 250})
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()['ok'])
        record = EcgRecord.objects.get(pk=resp.json()['record_id'])
        self.assertEqual(record.user_id, self.user.id)


class EcgApiTests(ApiTestCase):
    def upload(self, samples=None, **overrides):
        payload = {'samples': samples if samples is not None else ecg_samples(regular_rr()),
                   'sample_rate': 250}
        payload.update(overrides)
        return self.post('/api/ecg/upload', user=self.user, json=payload)

    def test_valid_upload_returns_record(self):
        resp = self.upload()
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertTrue(body['ok'])
        self.assertEqual(body['status'], 'analyzed')
        self.assertEqual(body['conclusion'], 'normal')
        self.assertIsNotNone(body['record_id'])
        self.assertIsNotNone(EcgRecord.objects.get(pk=body['record_id']))

    def test_flatline_returns_200_with_rejected_status(self):
        resp = self.upload(samples=[0.0] * 7500)
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body['status'], 'rejected')
        self.assertFalse(body['ok'])
        self.assertIsNotNone(EcgRecord.objects.get(pk=body['record_id']))

    def test_oversized_batch_is_400(self):
        payload = ','.join(['0'] * (api.MAX_BATCH_SAMPLES + 1))
        resp = self.upload(samples=payload)
        self.assertEqual(resp.status_code, 400)
        self.assertIn('上限', resp.json()['detail'])

    def test_unknown_unit_is_400(self):
        resp = self.upload(unit='furlong')
        self.assertEqual(resp.status_code, 400)
        self.assertIn('unit 不支持', resp.json()['detail'])

    def test_sampled_at_out_of_range_is_400(self):
        future = (timezone.now() + timedelta(hours=1)).isoformat()
        resp = self.upload(sampled_at=future)
        self.assertEqual(resp.status_code, 400)
        self.assertIn('sampled_at', resp.json()['detail'])
        old = (timezone.now() - timedelta(days=8)).isoformat()
        resp = self.upload(sampled_at=old)
        self.assertEqual(resp.status_code, 400)

    def test_other_users_ecg_is_404(self):
        body = self.upload().json()
        other = User.objects.create_user('api_other', password='Test-pass-123')
        cookies = self._session_cookies(other)
        self.assertEqual(self.http.get(f"/api/ecg/{body['record_id']}",
                                       cookies=cookies).status_code, 404)
        self.assertEqual(self.http.get(f"/api/ecg/{body['record_id']}/waveform",
                                       cookies=cookies).status_code, 404)
        self.assertEqual(self.http.get('/api/ecg/999999',
                                       cookies=self.login(self.user)).status_code, 404)

    def test_waveform_roundtrip_via_api(self):
        body = self.upload().json()
        resp = self.http.get(f"/api/ecg/{body['record_id']}/waveform",
                             cookies=self.login(self.user))
        self.assertEqual(resp.status_code, 200)
        payload = resp.json()
        self.assertGreater(len(payload['samples']), 1000)
        self.assertEqual(payload['unit'], 'mV')

    def test_session_upload_derives_manual_source(self):
        # source 由服务端按上传通道派生：普通会话 = manual，客户端伪造值必须被忽略
        resp = self.upload(source='demo')
        self.assertEqual(resp.status_code, 200)
        record = EcgRecord.objects.get(pk=resp.json()['record_id'])
        self.assertEqual(record.source, 'manual')
        self.assertFalse(record.is_demo)

    def test_device_token_upload_derives_device_source(self):
        issued = risk_core.issue_device_token(self.user, 'api-dev',
                                              scopes=['ecg:upload'])
        resp = self.post('/api/ecg/upload', device_token=issued['token'],
                         json={'samples': ecg_samples(regular_rr()),
                               'sample_rate': 250, 'device_id': 'api-dev',
                               'source': 'manual'})
        self.assertEqual(resp.status_code, 200)
        record = EcgRecord.objects.get(pk=resp.json()['record_id'])
        self.assertEqual(record.source, 'device')
        self.assertEqual(record.device_id, 'api-dev')


class RiskApiTests(ApiTestCase):
    def test_current_requires_login(self):
        self.assertEqual(self.http.get('/api/risk/current').status_code, 401)
        resp = self.http.get('/api/risk/current', cookies=self.login(self.user))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['status'], 'success')

    def test_config_read_allowed_but_write_requires_staff(self):
        resp = self.http.get('/api/risk/config', cookies=self.login(self.user))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['config']['p30_high'], 0.30)
        resp = self.put('/api/risk/config', self.user, json={'low_interval_days': 3})
        self.assertEqual(resp.status_code, 403)
        self.assertIn('仅管理员', resp.json()['detail'])

    def test_config_invalid_value_returns_list_detail(self):
        resp = self.put('/api/risk/config', self.staff, json={'p30_high': 0.05})
        self.assertEqual(resp.status_code, 400)
        detail = resp.json()['detail']
        self.assertIsInstance(detail, list)
        self.assertTrue(any('p30_high' in part for part in detail))
        # 非法配置不得写库
        config = self.http.get('/api/risk/config',
                               cookies=self.login(self.staff)).json()['config']
        self.assertEqual(config['p30_high'], 0.30)

    def test_config_valid_update_applies(self):
        resp = self.put('/api/risk/config', self.staff, json={'low_interval_days': 3})
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body['applied'], {'low_interval_days': 3})
        self.assertEqual(body['config']['low_interval_days'], 3)

    def test_assess_persist_false_has_no_side_effects(self):
        samples = [{'t': (timezone.now() - timedelta(minutes=5 * i)).isoformat(),
                    'value': 6.0 + i} for i in range(5)]
        models = (RiskSnapshot, RiskLevelState, RecheckTask, RecheckEvent, Alert)
        before = [m.objects.count() for m in models]
        resp = self.post('/api/risk/assess', user=self.user,
                         json={'samples': samples, 'persist': False})
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertIsNone(body['snapshot_id'])
        self.assertEqual([m.objects.count() for m in models], before)

    def test_assess_persist_true_records_api_source(self):
        samples = [{'t': (timezone.now() - timedelta(minutes=5 * i)).isoformat(),
                    'value': 6.0 + i} for i in range(5)]
        resp = self.post('/api/risk/assess', user=self.user,
                         json={'samples': samples, 'persist': True})
        self.assertEqual(resp.status_code, 200)
        snapshot = RiskSnapshot.objects.get(user=self.user)
        self.assertEqual(snapshot.source, 'api')
        self.assertEqual(resp.json()['model']['version'], 'risk30-prior-logistic-2026.11-v1')

    def test_hr_context_type_errors_are_422(self):
        samples = [{'value': 6.0}]
        for bad in ('oops', {'heart_rate': 'fast'}, {'rmssd_ms': -1}):
            with self.subTest(hr_context=bad):
                resp = self.post('/api/risk/assess', user=self.user,
                                 json={'samples': samples, 'persist': False,
                                       'hr_context': bad})
                self.assertEqual(resp.status_code, 422)

    def test_history_hours_outside_range_is_422(self):
        for hours in (0, 721):
            with self.subTest(hours=hours):
                resp = self.http.get(f'/api/risk/history?hours={hours}',
                                     cookies=self.login(self.user))
                self.assertEqual(resp.status_code, 422)
        ok = self.http.get('/api/risk/history?hours=24',
                           cookies=self.login(self.user))
        self.assertEqual(ok.status_code, 200)


class RecheckAndBoardApiTests(ApiTestCase):
    def test_recheck_done_of_other_user_is_404(self):
        risk_core.grade(self.user, {'p30': 0.15})
        task = RecheckTask.objects.get(user=self.user, status='pending')
        self.assertEqual(self.post(f'/api/recheck/{task.id}/done', user=self.staff).status_code, 404)

    def test_org_board_denied_for_non_org_user(self):
        resp = self.http.get('/api/org/risk-board', cookies=self.login(self.user))
        self.assertEqual(resp.status_code, 403)

    def test_org_board_only_authorized_residents(self):
        org = Organization.objects.create(name='中心', code='ORG-API')
        OrgMembership.objects.create(user=self.staff, org=org, role='admin')
        authorized = User.objects.create_user('api_resident_a')
        outsider = User.objects.create_user('api_resident_b')
        ResidentAuthorization.objects.create(org=org, resident=authorized)
        risk_core.grade(authorized, {'p30': 0.42}, red_flags=['syncope'])
        risk_core.grade(outsider, {'p30': 0.55}, red_flags=['syncope'])
        resp = self.http.get('/api/org/risk-board', cookies=self.login(self.staff))
        self.assertEqual(resp.status_code, 200)
        rows = resp.json()['rows']
        self.assertEqual([row['resident_id'] for row in rows], [authorized.id])
        self.assertEqual(rows[0]['display_name'], 'a**')


class AuthAndCsrfTests(ApiTestCase):
    """登录会话互通与写接口跨站防护（same_origin_write_guard）。"""

    def test_write_guard_requires_custom_header(self):
        client = TestClient(api.app)
        resp = client.post('/api/risk/assess',
                           json={'samples': [], 'persist': False})
        self.assertEqual(resp.status_code, 403)
        self.assertIn('X-Requested-With', resp.json()['detail'])
        # GET 不受写保护影响，保持原有未登录语义
        self.assertEqual(client.get('/api/risk/current').status_code, 401)

    def test_write_guard_rejects_foreign_origin(self):
        client = TestClient(api.app)
        foreign = dict(WRITE_HEADERS, Origin='https://evil.example')
        resp = client.post('/api/risk/assess', headers=foreign,
                           cookies=self.login(self.user),
                           json={'samples': [], 'persist': False})
        self.assertEqual(resp.status_code, 403)
        self.assertIn('来源不在允许列表', resp.json()['detail'])
        # 同源 Origin 放行（TestClient 的 base_url 即 http://testserver）
        same = dict(WRITE_HEADERS, Origin='http://testserver')
        resp = client.post('/api/risk/assess', headers=same,
                           cookies=self.login(self.user),
                           json={'samples': [], 'persist': False})
        self.assertEqual(resp.status_code, 200)

    def test_login_me_logout_flow(self):
        client = TestClient(api.app)
        resp = client.post('/auth/login', headers=WRITE_HEADERS,
                           json={'username': 'api_user',
                                 'password': 'Test-pass-123'})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['user']['username'], 'api_user')
        self.assertIn('sessionid', resp.cookies)
        # 测试库 DEBUG=False 时 cookie 带 Secure，httpx 不会在 http 请求里回传，
        # 因此显式携带会话值，验证的仍是服务端会话校验语义
        sid = resp.cookies['sessionid']
        me = client.get('/auth/me', cookies={'sessionid': sid})
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.json()['user']['username'], 'api_user')
        self.assertEqual(me.json()['user']['is_staff'], False)
        out = client.post('/auth/logout', headers=WRITE_HEADERS,
                          cookies={'sessionid': sid})
        self.assertEqual(out.status_code, 200)
        # 会话已删除：旧 cookie 立即失效
        self.assertEqual(client.get('/auth/me',
                                    cookies={'sessionid': sid}).status_code, 401)

    def test_login_wrong_password_is_401(self):
        client = TestClient(api.app)
        resp = client.post('/auth/login', headers=WRITE_HEADERS,
                           json={'username': 'api_user', 'password': 'wrong-pass'})
        self.assertEqual(resp.status_code, 401)
        self.assertIn('用户名或密码错误', resp.json()['detail'])
