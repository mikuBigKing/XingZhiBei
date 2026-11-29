# -*- coding: utf-8 -*-
"""30 分钟房颤风险中心页面（服务端渲染外壳）。

页面只负责呈现与入口；评估、心电上传、复核完成、配置修改全部调用 FastAPI
的 /api 接口（nginx 把 /api/ 转发到 8000），避免同一业务出现第二份实现。
"""
import logging

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render

import risk_core
from diagnosis.models import EcgRecord, RecheckEvent, get_org_membership

logger = logging.getLogger('core')

DISCLAIMER = '本系统只做房颤风险筛查提示，不构成诊断；疑似必须由医生判读。'


def _safe(fn, default, errors=None):
    """读取单块数据；失败时记日志并登记，页面据此提示「部分数据读取失败」。"""
    try:
        return fn()
    except Exception:
        logger.warning('风险中心数据读取失败', exc_info=True)
        if errors is not None:
            errors.append(1)
        return default


def _task_rows(user):
    rows = []
    for task in risk_core.pending_tasks(user):
        rows.append({
            'id': task.id,
            'created_at': task.created_at,
            'level': task.level_at_creation,
            'level_text': task.get_level_at_creation_display(),
            'due_at': task.due_at,
            'attempts': task.attempts,
            'channels': '、'.join(task.channels or []),
            'overdue': task.is_due,
            'note': task.note,
        })
    return rows


def _ecg_rows(user, limit=5):
    rows = []
    for record in EcgRecord.objects.filter(user=user).order_by('-sampled_at')[:limit]:
        rows.append({
            'id': record.id,
            'sampled_at': record.sampled_at,
            'status': record.status,
            'conclusion': record.conclusion,
            'conclusion_text': record.conclusion_text,
            'quality_score': record.quality_score,
            'af_probability': record.af_probability,
            'heart_rate': record.heart_rate,
        })
    return rows


@login_required
def risk_center(request):
    """个人风险中心：当前等级、p30 曲线、心电上传、复核任务、临床资料。"""
    user = request.user
    errors = []
    state = _safe(lambda: risk_core.current_state(user), {}, errors=errors)
    context = {
        'state': state,
        'profile': _safe(lambda: risk_core.profile_dict(user), {}, errors=errors),
        'tasks': _safe(lambda: _task_rows(user), [], errors=errors),
        'history': _safe(lambda: risk_core.risk_history(user, hours=24), [], errors=errors),
        'ecgs': _safe(lambda: _ecg_rows(user), [], errors=errors),
        'config': _safe(lambda: risk_core.get_config(), {}, errors=errors),
        'data_error': bool(errors),
        'risk_api_base': getattr(settings, 'RISK_API_BASE', ''),
        'can_edit_config': bool(user.is_staff or user.is_superuser),
        'disclaimer': DISCLAIMER,
    }
    return render(request, 'core/risk_center.html', context)


@login_required
def recheck_center(request):
    """复核任务中心：待办 + 最近留痕（上传 / 完成 / 提醒 / 升级）。"""
    user = request.user
    errors = []
    events = []
    try:
        for event in RecheckEvent.objects.filter(user=user).order_by('-happened_at')[:50]:
            events.append({
                'happened_at': event.happened_at,
                'action': event.get_action_display(),
                'level_from': event.level_from,
                'level_to': event.level_to,
                'note': event.note,
            })
    except Exception:
        logger.warning('复核留痕读取失败', exc_info=True)
        errors.append('events')
    context = {
        'tasks': _safe(lambda: _task_rows(user), [], errors=errors),
        'events': events,
        'state': _safe(lambda: risk_core.current_state(user), {}, errors=errors),
        'data_error': bool(errors),
        'risk_api_base': getattr(settings, 'RISK_API_BASE', ''),
        'disclaimer': DISCLAIMER,
    }
    return render(request, 'core/recheck_center.html', context)


@login_required
def risk_board(request):
    """机构端风险看板：只显示 ResidentAuthorization 授权范围内的居民。"""
    user = request.user
    if get_org_membership(user) is None:
        return redirect('risk_center')
    errors = []
    board = _safe(lambda: risk_core.org_risk_board(user),
                  {'rows': [], 'count': 0, 'org': ''}, errors=errors)
    context = {
        'board': board,
        'data_error': bool(errors),
        'risk_api_base': getattr(settings, 'RISK_API_BASE', ''),
        'disclaimer': DISCLAIMER,
    }
    return render(request, 'core/risk_board.html', context)
