# -*- coding: utf-8 -*-
"""30 分钟房颤风险模型的后台视图（v1.0）。

单独成文件的原因：diagnosis/admin.py 已承担旧的血糖/房颤/机构三类表的巡检视图，
新增的 9 张表再塞进去会让该文件难读；Django 的 admin 自动发现只要求模块被导入，
因此在 admin.py 里显式 import 本模块即可完成注册。

合规口径：后台只用于运维审计与排障，不提供「确诊」类操作；波形、指标、等级状态、
复核任务均由引擎写入，后台一律只读，避免人工把风险轨迹改得不可追溯。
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
    # 波形是压缩+加密后的二进制；质量/结论/概率/心率等均由算法写入，
    # 后台只读才能保证「记录可审计」，避免人工改出假的筛查结论。
    readonly_fields = ('received_at', 'waveform', 'quality_flags', 'metrics',
                       'algorithm_version', 'af_probability', 'confidence',
                       'status', 'conclusion', 'quality_score', 'heart_rate',
                       'sampled_at', 'sample_rate', 'duration_s')

    def has_add_permission(self, request):
        # 记录只能来自设备上传/接口，后台不提供手工造记录入口
        return False

    def has_delete_permission(self, request, obj=None):
        # 心电记录是筛查证据链的一环（关联基线/任务/告警），
        # 物理删除会让 RecheckEvent 与审计对不上，后台一律禁止。
        return False


@admin.register(EcgBaseline)
class EcgBaselineAdmin(admin.ModelAdmin):
    list_display = ('id', 'user', 'version', 'is_current', 'device_id', 'mean_hr',
                    'rr_cv', 'rmssd_ms', 'valid_until', 'created_at')
    list_filter = ('is_current',)
    search_fields = ('user__username',)
    ordering = ('-version',)
    readonly_fields = ('template', 'created_at', 'device_id', 'valid_until',
                       'mean_hr', 'rr_cv', 'rmssd_ms', 'replaced_version')

    def has_delete_permission(self, request, obj=None):
        # 基线由引擎按版本演进，后台删除会让 set_baseline 的版本号断档
        return False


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

    def has_delete_permission(self, request, obj=None):
        # 审计轨迹不允许后台删除
        return False


@admin.register(RiskLevelState)
class RiskLevelStateAdmin(admin.ModelAdmin):
    """当前等级状态：完全由 grade() 维护，后台只读（含迟滞字段）。"""
    list_display = ('user', 'level', 'set_at', 'source', 'pending_level',
                    'confirm_streak', 'stable_since', 'next_recheck_at')
    list_filter = ('level', 'source')
    search_fields = ('user__username',)
    readonly_fields = ('level', 'set_at', 'reason', 'source', 'residency_until',
                       'next_recheck_at', 'pending_level', 'confirm_streak',
                       'stable_since', 'updated_at')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(RecheckTask)
class RecheckTaskAdmin(admin.ModelAdmin):
    """复核任务：由扫描/评估自动生成与推进，后台只读。"""
    list_display = ('id', 'user', 'level_at_creation', 'due_at', 'status',
                    'attempts', 'interval_minutes', 'completed_at')
    list_filter = ('status', 'level_at_creation')
    search_fields = ('user__username',)
    ordering = ('-due_at',)
    readonly_fields = ('user', 'level_at_creation', 'due_at', 'status',
                       'attempts', 'interval_minutes', 'channels', 'note',
                       'completed_at', 'created_at')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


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
    list_display = ('user', 'device_id', 'created_at', 'last_used_at',
                    'expires_at', 'revoked_at')
    list_filter = ('revoked_at',)
    search_fields = ('user__username', 'device_id')
    readonly_fields = ('token_hash', 'created_at', 'expires_at')

    def has_add_permission(self, request):
        # 令牌必须经 issue_device_token 生成（随机数 + sha256），
        # 后台手工新增无法产生合法哈希，只会留下永远解不开的脏行。
        return False
