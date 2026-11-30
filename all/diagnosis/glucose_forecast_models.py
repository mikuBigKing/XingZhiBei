# -*- coding: utf-8 -*-
"""血糖 3 小时预测的数据模型（v1.0，2026-11）。

独立成文件是为了让 models.py 保持可读长度；Django 会按模块路径把这里的模型
归到 diagnosis app，迁移由 manage.py makemigrations 统一生成（0010_glucose_forecast）。

合规红线：本组模型只承载「模型估计值 / 趋势提示 / 建议」，任何字段与界面文案
都不得表述为「诊断」或「治疗处方」。
"""
from django.contrib.auth.models import User
from django.db import models


class GlucoseHabit(models.Model):
    """用户血糖习惯画像（个人基线 + 进餐节律）。

    由近 14 天连续血糖数据拟合；个人历史不足 habit_min_days（默认 3 天）时
    预测改用训练期群体先验，本表此时可能不存在记录或保持旧值。
    所有字段都是推理输入，不含任何原始采样点。
    """

    SOURCE_CHOICES = [
        ('user', '个人历史拟合'),
        ('population', '训练期群体先验'),
        ('manual', '人工修正'),
    ]

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='glucose_habit')
    baseline_bins = models.JSONField(default=list)      # 96 桶（15 分钟粒度）个人基线
    meal_prob_bins = models.JSONField(default=list)     # 96 桶进餐概率
    meal_centers_min = models.JSONField(default=list)   # 习惯进餐时刻（当天分钟数）
    response_scale = models.FloatField(default=40.0)    # 餐后升幅尺度（mg/dL）
    n_days = models.PositiveSmallIntegerField(default=0)
    n_events = models.PositiveIntegerField(default=0)
    source = models.CharField(max_length=12, choices=SOURCE_CHOICES, default='user')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'glucose_habit'
        verbose_name = '血糖习惯画像'
        verbose_name_plural = '血糖习惯画像'

    def __str__(self):
        return f'{self.user} 习惯 {self.n_days} 天 / {self.source}'


class GlucoseForecast(models.Model):
    """一次 3 小时血糖预测快照。

    锚点 anchor_at 取「参与预测的最新 CGM 网格点」（而非请求时刻），避免数据
    延迟造成系统性偏差；unique(user, anchor_at) 保证同一锚点只有一条记录，
    定时任务重跑是幂等的。payload 保存建议文案、归因、horizons 等非检索字段。
    """

    RISK_CHOICES = [
        ('HIGH', '高风险（预测低血糖）'),
        ('MEDIUM', '中风险（需关注）'),
        ('LOW', '低风险'),
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='glucose_forecasts')
    anchor_at = models.DateTimeField(db_index=True)     # 本地时区（USE_TZ 下统一 aware）
    current_value = models.FloatField()
    curve = models.JSONField(default=list)              # [[分钟, mg/dL, 半带宽], ...]
    pred_min = models.FloatField(null=True, blank=True)
    pred_min_eta_min = models.PositiveSmallIntegerField(null=True, blank=True)
    pred_max = models.FloatField(null=True, blank=True)
    risk_level = models.CharField(max_length=8, choices=RISK_CHOICES, default='LOW')
    habit_source = models.CharField(max_length=12, default='population')
    bias = models.FloatField(default=0.0)               # 在线偏差校正量（mg/dL）
    model_version = models.CharField(max_length=32, default='1.0')
    payload = models.JSONField(default=dict, blank=True)  # warning/reminder/suggestion/horizons...
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'glucose_forecast'
        ordering = ['-anchor_at', '-id']
        verbose_name = '血糖预测快照'
        verbose_name_plural = '血糖预测快照'
        constraints = [
            models.UniqueConstraint(fields=['user', 'anchor_at'], name='uniq_gforecast_user_anchor'),
        ]
        indexes = [
            models.Index(fields=['user', '-anchor_at'], name='idx_gforecast_user_time'),
        ]

    def __str__(self):
        return f'{self.user} {self.anchor_at:%m-%d %H:%M} {self.risk_level}'
