"""Django 后台管理：机构/运维人员查看检测档案与登录审计。

此前 admin.py 为空，三张业务表在 /admin/ 里完全不可见，
机构端只能依赖自绘页面；这里补齐只读/可检索的后台视图。
"""
from django.contrib import admin

from .models import (Alert, AlertSettings, DiagnosisRecord, FeedbackRecord,
                     GlucoseRecord, GlucoseSample, LoginAttempt, Organization,
                     OrgMembership, ResidentAuthorization, VisitRecord)

# 30 分钟房颤风险预警的 9 张新表（v1.0）独立注册，导入即完成 admin 注册
from . import admin_risk  # noqa: E402,F401


@admin.register(DiagnosisRecord)
class DiagnosisRecordAdmin(admin.ModelAdmin):
    list_display = ('id', 'user', 'diagnosis_date', 'ai_prediction',
                    'af_prob_pct', 'confidence', 'heart_rate')
    list_filter = ('ai_prediction', 'confidence', 'diagnosis_date')
    search_fields = ('user__username', 'notes', 'recommendations')
    date_hierarchy = 'diagnosis_date'
    ordering = ('-diagnosis_date',)
    # ecg_signal 可能长达数千字符，折叠展示，避免列表页被撑爆
    fieldsets = (
        ('检测结果', {
            'fields': ('user', 'diagnosis_date', 'ai_prediction',
                       'af_probability', 'confidence', 'heart_rate'),
        }),
        ('详情', {
            'fields': ('recommendations', 'notes', 'abnormal_regions', 'ecg_signal'),
            'classes': ('collapse',),
        }),
    )
    readonly_fields = ('diagnosis_date',)

    @admin.display(description='房颤概率(%)')
    def af_prob_pct(self, obj):
        return obj.probability_percent


@admin.register(GlucoseRecord)
class GlucoseRecordAdmin(admin.ModelAdmin):
    list_display = ('id', 'user', 'record_date', 'glucose', 'risk_level',
                    'probability_pct', 'predicted_min', 'has_prediction')
    list_filter = ('risk_level', 'record_date')
    search_fields = ('user__username', 'suggestion', 'notes')
    date_hierarchy = 'record_date'
    ordering = ('-record_date',)
    readonly_fields = ('record_date',)

    @admin.display(description='低血糖概率(%)')
    def probability_pct(self, obj):
        return obj.probability_percent

    @admin.display(description='已回填预测', boolean=True)
    def has_prediction(self, obj):
        return obj.has_prediction


@admin.register(GlucoseSample)
class GlucoseSampleAdmin(admin.ModelAdmin):
    """原始输入序列：允许查看与删除，不允许手工伪造采样点。"""
    list_display = ('id', 'user', 'value', 'created_at')
    list_filter = ('created_at',)
    search_fields = ('user__username',)
    date_hierarchy = 'created_at'
    ordering = ('-created_at', '-id')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(LoginAttempt)
class LoginAttemptAdmin(admin.ModelAdmin):
    """登录审计：只读，防止通过后台绕过失败限流。"""
    list_display = ('id', 'identifier', 'username', 'ip', 'success', 'created_at')
    list_filter = ('success', 'created_at')
    search_fields = ('username', 'ip', 'identifier')
    date_hierarchy = 'created_at'
    ordering = ('-created_at', '-id')

    # 审计行禁止删除：否则有 admin 权限者可清空失败记录绕过登录限流
    actions = None

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Alert)
class AlertAdmin(admin.ModelAdmin):
    list_display = ('user', 'category', 'level', 'title', 'is_read', 'email_sent', 'created_at')
    list_filter = ('category', 'level', 'is_read', 'email_sent')
    search_fields = ('user__username', 'title', 'message')
    readonly_fields = ('created_at', 'read_at')


@admin.register(AlertSettings)
class AlertSettingsAdmin(admin.ModelAdmin):
    list_display = ('user', 'email_enabled', 'dnd_start', 'dnd_end')
    search_fields = ('user__username',)


@admin.register(Organization)
class OrganizationAdmin(admin.ModelAdmin):
    list_display = ('name', 'code', 'phone', 'created_at')
    search_fields = ('name', 'code')


@admin.register(OrgMembership)
class OrgMembershipAdmin(admin.ModelAdmin):
    list_display = ('user', 'org', 'role', 'created_at')
    list_filter = ('role',)
    search_fields = ('user__username', 'org__name')


@admin.register(ResidentAuthorization)
class ResidentAuthorizationAdmin(admin.ModelAdmin):
    list_display = ('org', 'resident', 'is_active', 'granted_at', 'revoked_at')
    list_filter = ('org',)
    search_fields = ('resident__username', 'org__name')


@admin.register(VisitRecord)
class VisitRecordAdmin(admin.ModelAdmin):
    list_display = ('org', 'resident', 'staff', 'visit_date', 'next_visit_date')
    list_filter = ('org', 'visit_date')
    search_fields = ('resident__username',)  # content 已加密，不做密文内容检索
    date_hierarchy = 'visit_date'


@admin.register(FeedbackRecord)
class FeedbackRecordAdmin(admin.ModelAdmin):
    """用户反馈只读视图：后台只用来巡检，不允许改写/伪造反馈。

    content 是用户自由文本，刻意不放进 search_fields —— Django 会把它拼成
    ILIKE '%kw%'，在反馈表上就是全表扫描；只按关联用户名检索。
    """
    list_display = ('id', 'user', 'kind', 'related_id', 'created_at',
                    'content_digest')
    list_filter = ('kind', 'created_at')
    search_fields = ('user__username',)
    date_hierarchy = 'created_at'
    ordering = ('-created_at', '-id')
    actions = None

    def content_digest(self, obj):
        text = (obj.content or '').strip().replace('\n', ' ')
        return text[:40] + ('…' if len(text) > 40 else '')
    content_digest.short_description = '内容摘要'

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
