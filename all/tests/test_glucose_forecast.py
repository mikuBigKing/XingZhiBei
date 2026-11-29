# -*- coding: utf-8 -*-
"""血糖 3 小时预测适配的测试：纯函数、模型资产、快照落库与 CGM 批量写入。

运行（Windows，需先装好 requirements.txt）：
    cd all
    set DJANGO_DEBUG=1 && set DJANGO_SECRET_KEY=tests-only-key
    python manage.py test tests.test_glucose_forecast -v 2

测试数据全部现场合成（5 分钟一条、基线 110 mg/dL + 三餐式升幅），不依赖
本地训练工程的任何 CSV，也不写真实数据库。
"""
from datetime import timedelta

import numpy as np
import pandas as pd
from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

import glucose_forecast_core as core
from diagnosis.models import Alert, GlucoseForecast, GlucoseHabit, GlucoseSample
from glucose_forecast import features as feature_lib
from glucose_forecast import pipeline
from glucose_forecast.model import GlobalModel, population_habit
from glucose_forecast.series import (build_grid, detect_meal_events,
                                     samples_to_frame)


def synthetic_samples(hours=6.0, start=None, baseline=110.0, step_min=5):
    """合成 5 分钟一条的 CGM 序列：基线 110，三餐位置叠加高斯升幅。"""
    start = start or (timezone.localtime().replace(second=0, microsecond=0)
                      - timedelta(hours=hours))
    n = int(hours * 60 / step_min) + 1
    rows = []
    for i in range(n):
        ts = start + timedelta(minutes=step_min * i)
        minute_of_day = ts.hour * 60 + ts.minute
        value = baseline
        for meal_at, rise in ((7 * 60 + 30, 55.0), (12 * 60 + 15, 70.0), (18 * 60 + 45, 60.0)):
            delta = (minute_of_day - meal_at)
            if -30 <= delta <= 180:
                value += rise * np.exp(-0.5 * ((delta - 45.0) / 35.0) ** 2)
        value += float(np.sin(i / 7.0)) * 3.0
        rows.append((ts, round(value, 2)))
    return rows


class SeriesPipelineTests(SimpleTestCase):
    """纯函数层：不查库，验证移植口径与训练端一致。"""

    def test_samples_to_frame_and_grid(self):
        rows = synthetic_samples(hours=3)
        frame = samples_to_frame(rows)
        self.assertEqual(len(frame), len(rows))
        segments = build_grid(frame)
        self.assertEqual(len(segments), 1)
        segment = segments[0]
        # 3 小时 5 分钟网格：36~37 个点，且间隔严格 5 分钟
        self.assertGreaterEqual(len(segment), 30)
        gaps = pd.Series(segment.ts).diff().dropna().dt.total_seconds() / 60
        self.assertTrue((gaps == 5).all())

    def test_detect_meal_events_finds_rises(self):
        rows = synthetic_samples(hours=8)
        series = build_grid(samples_to_frame(rows))[0]
        events = detect_meal_events(series)
        self.assertGreaterEqual(len(events), 1)
        self.assertTrue(all(e.rise >= 15.0 for e in events))

    def test_model_loads_from_registry(self):
        model = GlobalModel.load_from_registry()
        self.assertEqual(list(model.horizons), [30, 60, 90, 120, 150, 180])
        for horizon in model.horizons:
            self.assertIn(int(horizon), model.models)
        self.assertTrue(model.habits)

    def test_population_habit_shape(self):
        model = GlobalModel.load_from_registry()
        prior = population_habit(model.habits)
        self.assertEqual(len(prior.baseline_bins), 96)
        self.assertEqual(len(prior.meal_prob_bins), 96)
        self.assertTrue(np.isfinite(prior.baseline_bins).all())
        self.assertGreater(prior.response_scale, 0)

    def test_feature_dimensions(self):
        model = GlobalModel.load_from_registry()
        prior = population_habit(model.habits)
        rows = synthetic_samples(hours=6)
        series = build_grid(samples_to_frame(rows))[0]
        events = detect_meal_events(series)
        bundle = feature_lib.build_segment_features(series, prior, events)
        self.assertTrue(set(feature_lib.BASE_FEATURES) <= set(bundle['base']))
        self.assertEqual(set(bundle['base']) - set(feature_lib.BASE_FEATURES), {'minute_of_day'})
        for horizon in (30, 60, 90, 120, 150, 180):
            per_h = bundle['per_h'][horizon]
            self.assertEqual(set(per_h) - {'target'}, set(feature_lib.PER_H_FEATURES))
        # 每个基础特征的长度等于段长
        self.assertEqual(len(bundle['base']['g']), len(series))


class ForecastFlowTests(TestCase):
    """业务层：快照落库、幂等节流、CGM 批量写入、数据不足/过期分支。"""

    def setUp(self):
        self.user = User.objects.create_user('cgm_user', password='Test-pass-123')
        self.now = timezone.localtime().replace(second=0, microsecond=0)

    def _seed(self, hours=6.0):
        end = self.now
        start = end - timedelta(hours=hours)
        rows = synthetic_samples(hours=hours, start=start)
        created = []
        for ts, value in rows:
            created.append(GlucoseSample(user=self.user, value=value,
                                         created_at=core._aware(ts)))
        GlucoseSample.objects.bulk_create(created)
        return rows

    def test_end_to_end_forecast_persists_snapshot(self):
        self._seed()
        result = core.forecast(self.user, now=self.now, persist=True)
        self.assertEqual(result['status'], 'success', getattr(result, 'get', lambda *_: None) and result)
        self.assertEqual(result['risk_level'] in ('HIGH', 'MEDIUM', 'LOW'), True)
        self.assertGreaterEqual(len(result['curve']), 30)
        self.assertTrue(all(len(point) == 3 for point in result['curve']))
        # 30 分钟处曲线点应等于 30 分钟 horizon 的锚点预测
        curve_at_30 = [point[1] for point in result['curve'] if point[0] == 30][0]
        self.assertAlmostEqual(result['horizons'][30], curve_at_30, places=1)
        self.assertEqual(result['curve'][0][0], 0)
        self.assertEqual(result['curve'][0][1], result['current_value'])
        snapshot = GlucoseForecast.objects.get(user=self.user)
        self.assertEqual(snapshot.risk_level, result['risk_level'])
        self.assertGreater(snapshot.current_value, 20)
        # 个人历史不足 3 天：必须回退群体先验且不写 GlucoseHabit
        self.assertEqual(result['habit_source'], 'population')
        self.assertFalse(GlucoseHabit.objects.filter(user=self.user).exists())

    def test_snapshot_is_idempotent_and_throttled(self):
        self._seed()
        first = core.forecast(self.user, now=self.now, persist=True)
        self.assertEqual(first['status'], 'success')
        snapshot_id = first['snapshot']['id']
        second = core.forecast(self.user, now=self.now, persist=True)
        self.assertEqual(second['snapshot']['id'], snapshot_id)
        self.assertFalse(second['snapshot']['created'])
        self.assertEqual(GlucoseForecast.objects.filter(user=self.user).count(), 1)

    def test_insufficient_history_returns_unavailable(self):
        self._seed(hours=1.0)
        result = core.forecast(self.user, now=self.now, persist=False)
        self.assertEqual(result['status'], 'unavailable')
        self.assertEqual(result['reason'], 'insufficient_history')
        self.assertFalse(GlucoseForecast.objects.filter(user=self.user).exists())

    def test_stale_data_returns_unavailable(self):
        self._seed(hours=6)
        result = core.forecast(self.user, now=self.now + timedelta(hours=3), persist=False)
        self.assertEqual(result['status'], 'unavailable')
        self.assertEqual(result['reason'], 'stale_data')

    def test_no_data_returns_unavailable(self):
        result = core.forecast(self.user, now=self.now, persist=False)
        self.assertEqual(result['status'], 'unavailable')
        self.assertEqual(result['reason'], 'no_data')

    def test_ingest_series_dedup(self):
        rows = synthetic_samples(hours=1)
        payload = [(ts.isoformat(), value) for ts, value in rows]
        first = core.ingest_series(self.user, payload)
        self.assertEqual(first['status'], 'success')
        self.assertEqual(first['accepted'], len(payload))
        second = core.ingest_series(self.user, payload)
        self.assertEqual(second['status'], 'success')
        self.assertEqual(second['accepted'], 0)
        self.assertEqual(second['duplicates'], len(payload))

    def test_ingest_series_rejects_bad_values(self):
        payload = [
            ('2026-11-29T10:00:00+08:00', 999),
            ('not-a-time', 120),
            ('2026-11-29T10:05:00+08:00', 120),
        ]
        result = core.ingest_series(self.user, payload)
        self.assertEqual(result['error_count'], 2)
        self.assertEqual(result['accepted'], 1)

    def test_high_risk_creates_alert(self):
        # 构造持续下降的低血糖序列，触发 HIGH 后应落 Alert（冷却内只一条）
        start = self.now - timedelta(hours=3)
        rows = [(start + timedelta(minutes=5 * i), 160.0 - 3.4 * i)
                for i in range(37)]
        GlucoseSample.objects.bulk_create([
            GlucoseSample(user=self.user, value=value, created_at=core._aware(ts))
            for ts, value in rows])
        result = core.forecast(self.user, now=self.now, persist=True)
        self.assertEqual(result['status'], 'success')
        self.assertEqual(result['risk_level'], 'HIGH')
        self.assertEqual(Alert.objects.filter(user=self.user, category='glucose_forecast').count(), 1)
        # 再跑一次在冷却内，不应新增
        core.forecast(self.user, now=self.now, persist=True)
        self.assertEqual(Alert.objects.filter(user=self.user, category='glucose_forecast').count(), 1)

    def test_scan_forecasts_batch(self):
        self._seed(hours=6)
        summary = core.scan_forecasts(now=self.now, persist=False)
        self.assertEqual(summary['users'], 1)
        self.assertEqual(summary['success'], 1)
        self.assertEqual(summary['errors'], 0)
        self.assertFalse(GlucoseForecast.objects.exists())
