# -*- coding: utf-8 -*-
"""30 分钟房颤风险模型的后台视图（v1.0）。

单独成文件的原因：diagnosis/admin.py 已承担旧的血糖/房颤/机构三类表的巡检视图，
新增的 9 张表再塞进去会让该文件难读；Django 的 admin 自动发现只要求模块被导入，
因此在 admin.py 里显式 import 本模块即可完成注册。

合规口径：后台只用于运维审计与排障，不提供「确诊」类操作；波形与指标均只读。
"""
from django.contrib import admin

from .risk_models import (DeviceToken, EcgBaseline, EcgRecord, RecheckEvent,
                          RecheckTask, RiskConfig, RiskLevelState, RiskProfile,
                          RiskSnapshot)


@admin.register(EcgRecord)
class EcgRecordAdmin(admin.ModelAdmin):
    list_display = ('id', 'user', 'sampled_at', 'status', 'conclusion',
                    'quality_score', 'heart_rate', 'af_probability')
    list_filter = ('status', 'conclusion', 'source', 'sampled_at')
    search_fields = ('user__username', 'device_id')
    date_hierarchy = 'sampled_at'
    ordering = ('-sampled_at', '-id')
    # 波形是压缩+加密后的二进制，后台不渲染原始内容，避免误拷贝出去
    readonly_fields = ('received_at', 'waveform', 'quality_flags', 'metrics',
                       'algorithm_version', 'af_probability', 'confidence')


@admin.register(EcgBaseline)
class EcgBaselineAdmin(admin.ModelAdmin):
    list_display = ('id', 'user', 'version', 'is_current', 'mean_hr', 'rr_cv',
                    'rmssd_ms', 'valid_until', 'created_at')
    list_filter = ('is_current',)
    search_fields = ('user__username',)
    ordering = ('-version',)
    readonly_fields = ('template', 'created_at')


@admin.register(RiskProfile)
class RiskProfileAdmin(admin.ModelAdmin):
    list_display = ('user', 'age', 'diabetes_years', 'hba1c', 'hypertension',
                    'heart_failure', 'stroke', 'osa', 'bmi', 'updated_at')
    search_fields = ('user__username',)


@admin.register(RiskSnapshot)
class RiskSnapshotAdmin(admin.ModelAdmin):
    """p30 历史：只读，防止后台伪造风险轨迹。"""
    list_display = ('user', 'assessed_at', 'p30', 'ci_low', 'ci_high',
                    'evidence_level', 'model_status', 'source')
    list_filter = ('evidence_level', 'source', 'assessed_at')
    search_fields = ('user__username',)
    date_hierarchy = 'assessed_at'
    ordering = ('-assessed_at', '-id')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(RiskLevelState)
class RiskLevelStateAdmin(admin.ModelAdmin):
    list_display = ('user', 'level', 'set_at', 'source', 'pending_level',
                    'confirm_streak', 'next_recheck_at')
    list_filter = ('level', 'source')
    search_fields = ('user__username',)


@admin.register(RecheckTask)
class RecheckTaskAdmin(admin.ModelAdmin):
    list_display = ('id', 'user', 'level_at_creation', 'due_at', 'status',
                    'attempts', 'interval_minutes', 'completed_at')
    list_filter = ('status', 'level_at_creation')
    search_fields = ('user__username',)
    ordering = ('-due_at',)


@admin.register(RecheckEvent)
class RecheckEventAdmin(admin.ModelAdmin):
    """复核闭环留痕：审计数据，禁止手工增删改。"""
    list_display = ('id', 'user', 'action', 'happened_at', 'level_from',
                    'level_to', 'note')
    list_filter = ('action', 'happened_at')
    search_fields = ('user__username',)
    date_hierarchy = 'happened_at'
    actions = None

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(RiskConfig)
class RiskConfigAdmin(admin.ModelAdmin):
    """风险参数（阈值/复核间隔/告警上限）：运维可改，页面改走 /api/risk/config。"""
    list_display = ('key', 'scope', 'value', 'updated_by', 'updated_at')
    list_filter = ('scope',)
    search_fields = ('key', 'note')
    readonly_fields = ('updated_at',)


@admin.register(DeviceToken)
class DeviceTokenAdmin(admin.ModelAdmin):
    """设备令牌只存哈希：后台可见设备与吊销时间，不展示明文令牌。"""
    list_display = ('user', 'device_id', 'created_at', 'last_used_at', 'revoked_at')
    list_filter = ('revoked_at',)
    search_fields = ('user__username', 'device_id')
    readonly_fields = ('token_hash', 'created_at')
