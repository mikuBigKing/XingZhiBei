# -*- coding: utf-8 -*-
"""30 分钟房颤风险预警的数据模型（v1.0，2026-11）。

独立成文件是为了让 models.py 保持在可读长度；Django 会按模块路径把这里的模型
归到 diagnosis app，迁移由 manage.py makemigrations 统一生成（0008）。

合规红线：本组模型只承载「筛查提示 / 疑似 / 建议复核或就医」，
任何字段都不得被界面表述为「诊断 / 确诊」。
"""
from django.contrib.auth.models import User
from django.db import models
from django.utils import timezone


class EcgRecord(models.Model):
    """单导联心电记录。

    原始波形压缩后加密入库（BinaryField），结论与质量指标单独留痕；
    质量门控不通过时 status='rejected'，不进入节律分析，也不写风险等级。
    """

    STATUS_CHOICES = [
        ('rejected', '质量不合格（未进推理）'),
        ('analyzed', '已分析'),
        ('failed', '分析失败'),
    ]
    CONCLUSION_CHOICES = [
        ('normal', '未见明显节律异常'),
        ('suspected_af', '疑似节律不规整（建议医生判读）'),
        ('inconclusive', '无法判断'),
    ]
    SOURCE_CHOICES = [
        ('device', '手持设备'),
        ('manual', '手工导入'),
        ('api', '接口上传'),
        ('demo', '演示数据'),
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='ecg_records')
    device_id = models.CharField(max_length=64, blank=True)
    source = models.CharField(max_length=10, choices=SOURCE_CHOICES, default='device')
    sampled_at = models.DateTimeField(default=timezone.now, db_index=True)
    received_at = models.DateTimeField(auto_now_add=True)
    sample_rate = models.FloatField()
    duration_s = models.FloatField()
    lead_count = models.PositiveSmallIntegerField(default=1)
    waveform = models.BinaryField(blank=True)   # zlib(JSON) + Fernet；未配置密钥时仅压缩
    quality_score = models.PositiveSmallIntegerField(default=0)
    quality_flags = models.JSONField(default=list, blank=True)
    algorithm_version = models.CharField(max_length=64, blank=True)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default='rejected')
    conclusion = models.CharField(max_length=20, choices=CONCLUSION_CHOICES, blank=True)
    af_probability = models.FloatField(null=True, blank=True)
    confidence = models.FloatField(null=True, blank=True)
    heart_rate = models.FloatField(null=True, blank=True)
    metrics = models.JSONField(default=dict, blank=True)
    is_demo = models.BooleanField(default=False)
    notes = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ['-sampled_at', '-id']
        indexes = [models.Index(fields=['user', '-sampled_at'], name='idx_ecg_user_time')]

    @property
    def conclusion_text(self):
        return dict(self.CONCLUSION_CHOICES).get(self.conclusion, '未分析')

    @property
    def is_high_quality(self):
        return self.status == 'analyzed' and self.quality_score >= 60

    def __str__(self):
        return f'{self.user} - {self.sampled_at:%Y-%m-%d %H:%M} - {self.conclusion or self.status}'


class EcgBaseline(models.Model):
    """个人心电参考基线（版本化，不覆盖历史版本，可回滚）。

    template 存加密后的形态模板与 RR 统计；is_current=True 的行唯一有效。
    只允许在「质量合格 + 判未见异常」的记录上建立，版本号自增，保留最近 5 版。
    """

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='ecg_baselines')
    version = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    source_record = models.ForeignKey(
        EcgRecord, on_delete=models.SET_NULL, null=True, blank=True, related_name='baselines')
    template = models.BinaryField(blank=True)
    mean_hr = models.FloatField(null=True, blank=True)
    rr_cv = models.FloatField(null=True, blank=True)
    rmssd_ms = models.FloatField(null=True, blank=True)
    device_id = models.CharField(max_length=64, blank=True)
    is_current = models.BooleanField(default=True, db_index=True)
    replaced_version = models.PositiveIntegerField(null=True, blank=True)
    valid_until = models.DateField(null=True, blank=True)   # 超 90 天需重测
    note = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ['-version']
        constraints = [
            models.UniqueConstraint(fields=['user', 'version'], name='uniq_ecg_baseline_version'),
            # 每用户最多一条 is_current=True，防止并发/后台误操作出现多条「当前基线」
            models.UniqueConstraint(fields=['user'], condition=models.Q(is_current=True),
                                    name='uniq_ecg_baseline_current'),
        ]

    def __str__(self):
        return f'{self.user} 基线 v{self.version}（{"有效" if self.is_current else "历史"}）'


class RiskProfile(models.Model):
    """临床信息与个体特征（CHA2DS2-VA、糖尿病病程、HbA1c、OSA、BMI）。

    这些字段只用于风险分层与复核节奏，不参与任何诊断结论。
    """

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='risk_profile')
    age = models.PositiveSmallIntegerField(null=True, blank=True)
    diabetes_years = models.PositiveSmallIntegerField(null=True, blank=True)
    hba1c = models.FloatField(null=True, blank=True)
    hypertension = models.BooleanField(default=False)
    heart_failure = models.BooleanField(default=False)
    stroke = models.BooleanField(default=False)          # 卒中 / TIA 史
    vascular_disease = models.BooleanField(default=False)
    # 三态：None=未登记（不参与打分，按缺失处理）、True/False=已确认
    osa = models.BooleanField(null=True, blank=True, default=None)
    bmi = models.FloatField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f'{self.user} 风险画像'


class RiskSnapshot(models.Model):
    """一次 p30 评估的结果（每 5 分钟滚动计算，建议 15 分钟落一条）。"""

    EVIDENCE_CHOICES = [('strong', '强'), ('weak', '弱'), ('insufficient', '不足')]
    SOURCE_CHOICES = [('auto', '定时滚动'), ('api', '接口轮询'),
                      ('ecg', '心电上传触发'), ('manual', '用户手动')]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='risk_snapshots')
    assessed_at = models.DateTimeField(default=timezone.now, db_index=True)
    window_minutes = models.PositiveSmallIntegerField(default=30)
    p30 = models.FloatField(null=True, blank=True)
    ci_low = models.FloatField(null=True, blank=True)
    ci_high = models.FloatField(null=True, blank=True)
    evidence_level = models.CharField(max_length=12, choices=EVIDENCE_CHOICES, default='insufficient')
    data_completeness = models.FloatField(default=0.0)
    feature_attributions = models.JSONField(default=list, blank=True)
    features = models.JSONField(default=dict, blank=True)
    model_version = models.CharField(max_length=64, blank=True)
    model_status = models.CharField(max_length=32, blank=True)
    source = models.CharField(max_length=10, choices=SOURCE_CHOICES, default='auto')

    class Meta:
        ordering = ['-assessed_at', '-id']
        indexes = [models.Index(fields=['user', '-assessed_at'], name='idx_risk_user_time')]

    def __str__(self):
        p = f'{self.p30:.2f}' if self.p30 is not None else '—'
        return f'{self.user} p30={p} @ {self.assessed_at:%Y-%m-%d %H:%M}'


class RiskLevelState(models.Model):
    """当前风险等级（每用户唯一有效行），带迟滞状态机所需的字段。"""

    LEVEL_CHOICES = [('low', '低风险'), ('medium', '中风险'), ('high', '高风险')]
    SOURCE_CHOICES = [
        ('model', '模型评估'), ('api', '接口评估'), ('ecg', '心电筛查'),
        ('rule', '临床规则'), ('manual', '人工调整'), ('init', '首次定级'),
    ]

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='risk_state')
    level = models.CharField(max_length=10, choices=LEVEL_CHOICES, default='low')
    set_at = models.DateTimeField(default=timezone.now)
    reason = models.TextField(blank=True)
    source = models.CharField(max_length=10, choices=SOURCE_CHOICES, default='init')
    residency_until = models.DateTimeField(null=True, blank=True)
    next_recheck_at = models.DateTimeField(null=True, blank=True)
    pending_level = models.CharField(max_length=10, blank=True)
    confirm_streak = models.PositiveSmallIntegerField(default=0)
    # 降级驻留计时起点：同一等级区间内首次出现降级方向时写入，升级/降级后清空
    stable_since = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-updated_at']

    @property
    def level_text(self):
        return dict(self.LEVEL_CHOICES).get(self.level, self.level)

    def __str__(self):
        return f'{self.user} - {self.level_text}'


class RecheckTask(models.Model):
    """复核任务：由等级决定节奏（低风险按天、中风险每日 3 次、高风险立即）。"""

    STATUS_CHOICES = [
        ('pending', '待复核'),
        ('completed', '已完成'),
        ('missed', '已错过'),
        ('cancelled', '已取消'),
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='recheck_tasks')
    level_at_creation = models.CharField(max_length=10, choices=RiskLevelState.LEVEL_CHOICES)
    interval_minutes = models.PositiveIntegerField(null=True, blank=True)  # 空 = 立即
    due_at = models.DateTimeField(db_index=True)
    created_at = models.DateTimeField(default=timezone.now)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default='pending')
    channels = models.JSONField(default=list, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    completed_at = models.DateTimeField(null=True, blank=True)
    note = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ['due_at', 'id']
        indexes = [models.Index(fields=['status', 'due_at'], name='idx_recheck_status_due')]

    @property
    def is_due(self):
        return self.status == 'pending' and self.due_at <= timezone.now()

    def __str__(self):
        return f'{self.user} {self.get_level_at_creation_display()} 复核 @ {self.due_at:%m-%d %H:%M}'


class RecheckEvent(models.Model):
    """复核闭环留痕：任务、心电记录、等级变化与用户动作。"""

    ACTION_CHOICES = [
        ('uploaded', '已上传心电'),
        ('completed', '标记完成'),
        ('skipped', '跳过'),
        ('reminded', '已提醒'),
        ('escalated', '等级升级'),
        ('downgraded', '等级下调'),
        ('missed', '已错过'),
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='recheck_events')
    task = models.ForeignKey(RecheckTask, on_delete=models.SET_NULL, null=True, blank=True,
                             related_name='events')
    ecg_record = models.ForeignKey(EcgRecord, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='recheck_events')
    happened_at = models.DateTimeField(default=timezone.now, db_index=True)
    level_from = models.CharField(max_length=10, blank=True)
    level_to = models.CharField(max_length=10, blank=True)
    action = models.CharField(max_length=20, choices=ACTION_CHOICES, default='completed')
    note = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ['-happened_at', '-id']

    def __str__(self):
        return f'{self.user} {self.action} @ {self.happened_at:%m-%d %H:%M}'


class RiskConfig(models.Model):
    """风险配置：复核间隔、阈值、告警上限等参数的唯一载体（键值对）。"""

    key = models.CharField(max_length=64, unique=True)
    value = models.JSONField()
    scope = models.CharField(max_length=20, default='global')
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    updated_at = models.DateTimeField(auto_now=True)
    note = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ['key']

    def __str__(self):
        return f'{self.key}={self.value!r}'


class DeviceToken(models.Model):
    """设备令牌：只存 sha256 哈希，可吊销；用于手持设备免交互上传波形。"""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='device_tokens')
    device_id = models.CharField(max_length=64)
    token_hash = models.CharField(max_length=64, unique=True)
    scopes = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    last_used_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)   # 空 = 历史令牌不设过期

    class Meta:
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(fields=['user', 'device_id'], name='uniq_device_token_device'),
        ]

    @property
    def is_active(self):
        return self.revoked_at is None

    def __str__(self):
        return f'{self.user} / {self.device_id}'
