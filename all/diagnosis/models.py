from django.db import models
from django.contrib.auth.models import User
from django.utils import timezone

from .encrypted_fields import EncryptedTextField


class DiagnosisRecord(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='af_records', null=True, blank=True)
    diagnosis_date = models.DateTimeField(auto_now_add=True)
    ecg_signal = models.TextField(blank=True)
    af_probability = models.FloatField(null=True, blank=True)
    ai_prediction = models.CharField(max_length=20, blank=True)
    confidence = models.CharField(max_length=20, blank=True)
    heart_rate = models.FloatField(null=True, blank=True)
    abnormal_regions = models.TextField(blank=True)
    recommendations = models.TextField(blank=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ['-diagnosis_date']

    @property
    def probability_percent(self):
        """房颤概率（0~1）转百分比，供记录页直接展示。"""
        return round((self.af_probability or 0) * 100, 1)

    def __str__(self):
        return f"{self.user} - {self.ai_prediction} - {self.diagnosis_date}"


class GlucoseRecord(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='glucose_records', null=True, blank=True)
    record_date = models.DateTimeField(auto_now_add=True)
    glucose = models.FloatField()
    predicted_min = models.FloatField(null=True, blank=True)
    probability = models.FloatField(null=True, blank=True)
    risk_level = models.CharField(max_length=20, blank=True)
    suggestion = models.TextField(blank=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ['-record_date']

    @property
    def probability_percent(self):
        """低血糖概率（0~1）转百分比；未产生预测时返回 None。"""
        return round(self.probability * 100, 1) if self.probability is not None else None

    @property
    def has_prediction(self):
        """是否已回填预测结果（采样点不足 6 条时记录仍会创建，但无预测）。"""
        return self.probability is not None and self.predicted_min is not None

    def __str__(self):
        return f"{self.user} - {self.glucose} - {self.record_date}"


class GlucoseSample(models.Model):
    """血糖输入序列的单个采样点。

    替代原 views.py 里的模块级内存字典 glucose_user_history：
    按用户落库后，服务重启、多 worker、跨设备、切换账号都能读到同一份序列。
    GlucoseRecord 保存的是"预测结果记录"，本表保存的是"原始输入序列"，两者语义不同。
    """
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='glucose_samples')
    value = models.FloatField()
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ['-created_at', '-id']

    def __str__(self):
        return f"{self.user} - {self.value} - {self.created_at}"


class LoginAttempt(models.Model):
    """登录尝试审计 + 失败限流。

    Django 页面登录与 FastAPI 预警服务共用同一张表，因此限流状态
    跨进程共享、重启不丢；这是"状态只放数据库"这一架构约束的延续。
    identifier 形如 "用户名|IP"，避免某一 IP 的失败锁定影响同账号其他设备。
    """
    identifier = models.CharField(max_length=200, db_index=True)
    ip = models.CharField(max_length=64, blank=True)
    username = models.CharField(max_length=150, blank=True)
    success = models.BooleanField(default=False)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ['-created_at', '-id']

    def __str__(self):
        return f"{self.identifier} - {'OK' if self.success else 'FAIL'} - {self.created_at}"


class Alert(models.Model):
    """站内预警记录：HIGH 级血糖风险与房颤阳性自动入库。

    预警事件本身落库（审计 + 预警中心数据源）；邮件是否送达单独记录，
    冷却去重以本表最后一条同类别预警为准——状态在库，重启/多进程一致。
    """
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='alerts')
    level = models.CharField(max_length=10, default='HIGH')
    category = models.CharField(max_length=20)          # glucose / af
    title = models.CharField(max_length=120)
    message = models.TextField(blank=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    is_read = models.BooleanField(default=False)
    read_at = models.DateTimeField(null=True, blank=True)
    email_sent = models.BooleanField(default=False)
    email_note = models.CharField(max_length=60, blank=True)  # disabled/dnd/sent/failed

    class Meta:
        ordering = ['-created_at', '-id']

    def __str__(self):
        return f"{self.user} - {self.category}/{self.level} - {self.created_at}"


class AlertSettings(models.Model):
    """用户预警设置：免打扰时段与邮件开关。"""
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='alert_settings')
    dnd_start = models.TimeField(null=True, blank=True)
    dnd_end = models.TimeField(null=True, blank=True)
    email_enabled = models.BooleanField(default=False)

    def in_dnd(self, moment=None):
        """判断 moment（默认当前时刻）是否落在免打扰时段内。

        起止均为空 = 未设置免打扰；跨午夜时段（如 22:00-07:00）亦支持。
        """
        if self.dnd_start is None or self.dnd_end is None:
            return False
        moment = (moment or timezone.localtime().time())
        if self.dnd_start <= self.dnd_end:
            return self.dnd_start <= moment < self.dnd_end
        return moment >= self.dnd_start or moment < self.dnd_end


class Organization(models.Model):
    """基层医疗机构（社区卫生服务中心 / 乡镇卫生院等）。

    机构端为独立角色空间：有 OrgMembership 的用户属于机构端，
    没有的为居民端，两边数据按授权关系（ResidentAuthorization）隔离。
    """
    name = models.CharField(max_length=120)
    code = models.CharField(max_length=40, unique=True)   # 机构编码，便于演示与导入
    address = models.CharField(max_length=200, blank=True)
    phone = models.CharField(max_length=40, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class OrgMembership(models.Model):
    """机构成员：机构管理员 / 基层医护，一个账号最多属于一家机构。"""
    ROLE_CHOICES = [('admin', '机构管理员'), ('staff', '基层医护')]
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='org_membership')
    org = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='members')
    role = models.CharField(max_length=10, choices=ROLE_CHOICES, default='staff')
    created_at = models.DateTimeField(default=timezone.now)

    def __str__(self):
        return f"{self.user} @ {self.org} ({self.get_role_display()})"


class ResidentAuthorization(models.Model):
    """居民对机构的授权：机构只能查看已授权居民的数据（隐私红线）。

    授权由居民侧发起/撤销（MVP 阶段由页面操作），revoked_at 为空表示有效。
    机构端所有列表/详情查询都必须经过本表过滤，不得越权读取居民数据。
    """
    org = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='authorizations')
    resident = models.ForeignKey(User, on_delete=models.CASCADE, related_name='org_authorizations')
    granted_at = models.DateTimeField(default=timezone.now)
    revoked_at = models.DateTimeField(null=True, blank=True)
    note = models.CharField(max_length=200, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['org', 'resident'], name='uniq_org_resident_auth'),
        ]

    @property
    def is_active(self):
        return self.revoked_at is None

    def __str__(self):
        state = '有效' if self.is_active else '已撤销'
        return f"{self.org} ← {self.resident}（{state}）"


class VisitRecord(models.Model):
    """随访记录：机构端对辖区居民的电话/上门随访（辅助管理，不做诊断）。"""
    org = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name='visit_records')
    resident = models.ForeignKey(User, on_delete=models.CASCADE, related_name='visit_records')
    staff = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='visits_made')
    visit_date = models.DateField(default=timezone.localdate)
    content = EncryptedTextField(blank=True)  # 随访内容属敏感健康信息，静态加密（密钥未配置时明文兼容）
    next_visit_date = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['-visit_date', '-id']

    def __str__(self):
        return f"{self.resident} - {self.visit_date}"

def get_org_membership(user):
    """取用户的机构成员关系；非机构端用户返回 None。"""
    if not user or not user.is_authenticated:
        return None
    return getattr(user, 'org_membership', None)


def authorized_residents(org):
    """机构当前有效授权的居民 QuerySet（机构端所有数据查询的过滤基线）。

    同时排除停用账号：停用居民的数据不应继续出现在机构看板与导出里。
    """
    return (org.authorizations.filter(revoked_at__isnull=True, resident__is_active=True)
            .select_related('resident'))


class FeedbackRecord(models.Model):
    """六步闭环的「反馈 / 随访」记录（前端 /api/feedback/ 使用）。"""
    KIND_CHOICES = [
        ('effect', '干预效果'),
        ('symptom', '症状反馈'),
        ('followup', '随访记录'),
        ('other', '其他'),
    ]
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='feedback_records')
    kind = models.CharField(max_length=20, choices=KIND_CHOICES, default='other')
    content = models.TextField()
    related_id = models.IntegerField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ['-created_at', '-id']

    def __str__(self):
        return f"{self.user} - {self.kind} - {self.created_at}"


# 30 分钟房颤风险预警的 9 张新表（含风险画像），独立成 risk_models.py，
# 由本模块导入后统一注册到 diagnosis app（迁移 0008/0009 覆盖）。
from .risk_models import (  # noqa: E402,F401
    DeviceToken, EcgBaseline, EcgRecord, RecheckEvent, RecheckTask,
    RiskConfig, RiskLevelState, RiskProfile, RiskSnapshot,
)

# 血糖 3 小时预测的 2 张新表，独立成 glucose_forecast_models.py，
# 由本模块导入后统一注册到 diagnosis app（迁移 0010 覆盖）。
from .glucose_forecast_models import GlucoseForecast, GlucoseHabit  # noqa: E402,F401
