# -*- coding: utf-8 -*-
"""机构端视图（阶段4）。

权限红线：
- 只有拥有 OrgMembership 的账号可访问（org_required 装饰器）；
- 居民数据一律经 ResidentAuthorization 有效授权过滤，绝不越权读取；
- 机构端只做健康管理与随访辅助，不做诊断结论。
"""
import json
from functools import wraps

from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.contrib import messages
from django.db.models import Count, Q, OuterRef, Subquery
from django.http import JsonResponse
from django.db.models.functions import TruncDate
from django.shortcuts import redirect, render
from django.utils import timezone

from diagnosis.models import (
    Alert, GlucoseRecord, DiagnosisRecord, VisitRecord,
    get_org_membership, authorized_residents,
)


def org_required(view_func):
    """登录 + 机构成员双重校验；非机构用户回首页并提示。"""
    @wraps(view_func)
    @login_required
    def wrapper(request, *args, **kwargs):
        membership = get_org_membership(request.user)
        if membership is None:
            messages.warning(request, '该功能仅面向基层医疗机构账号开放。')
            return redirect('index')
        request.org_membership = membership
        request.organization = membership.org
        return view_func(request, *args, **kwargs)
    return wrapper


def _authorized_ids(org):
    return authorized_residents(org).values_list('resident_id', flat=True)


def _resident_risk(resident):
    """居民当前风险口径：最近一条血糖记录的风险等级（无记录返回空串）。"""
    latest = resident.glucose_records.exclude(risk_level='').first()
    return latest.risk_level if latest else ''


def _risk_badge_class(risk_level):
    return {'HIGH': 'bg-danger', 'MEDIUM': 'bg-warning text-dark', 'LOW': 'bg-success'}.get(risk_level, 'bg-secondary')


@org_required
def org_dashboard(request):
    org = request.organization
    resident_ids = list(_authorized_ids(org))
    residents = authorized_residents(org)

    high_risk = 0
    risk_rows = []
    for auth in residents:
        risk = _resident_risk(auth.resident)
        unread_alerts = auth.resident.alerts.filter(is_read=False).count()
        risk_rows.append({
            'auth': auth, 'resident': auth.resident, 'risk': risk,
            'badge': _risk_badge_class(risk), 'unread_alerts': unread_alerts,
        })
        if risk == 'HIGH':
            high_risk += 1

    stats = {
        'resident_count': residents.count(),
        'high_risk_count': high_risk,
        'alert_total': Alert.objects.filter(user_id__in=resident_ids).count() if resident_ids else 0,
        'alert_unread': Alert.objects.filter(user_id__in=resident_ids, is_read=False).count() if resident_ids else 0,
        'visit_total': VisitRecord.objects.filter(org=org).count(),
    }
    return render(request, 'core/org_dashboard.html', {
        'org': org, 'membership': request.org_membership,
        'stats': stats, 'risk_rows': risk_rows,
    })


@org_required
def org_residents(request):
    """辖区居民列表：搜索 + 高风险筛选，全部经授权关系过滤。"""
    org = request.organization
    keyword = (request.GET.get('q') or '').strip()
    risk_filter = (request.GET.get('risk') or '').strip()

    auths = authorized_residents(org)
    if keyword:
        auths = auths.filter(
            Q(resident__username__icontains=keyword)
            | Q(resident__first_name__icontains=keyword)
            | Q(resident__email__icontains=keyword)
        )

    rows = [{
        'auth': a, 'resident': a.resident, 'risk': _resident_risk(a.resident),
        'badge': _risk_badge_class(_resident_risk(a.resident)),
        'unread_alerts': a.resident.alerts.filter(is_read=False).count(),
    } for a in auths]
    if risk_filter:
        rows = [r for r in rows if r['risk'] == risk_filter]
    return render(request, 'core/org_residents.html', {
        'org': org, 'membership': request.org_membership,
        'rows': rows, 'keyword': keyword, 'risk_filter': risk_filter,
    })


@org_required
def org_resident_detail(request, user_id):
    """居民健康档案（机构端只读视图）：血糖/房颤记录与预警，均需有效授权。"""
    org = request.organization
    auth = authorized_residents(org).filter(resident_id=user_id).first()
    if auth is None:
        messages.warning(request, '该居民未授权给本机构，或授权已撤销。')
        return redirect('org_residents')

    resident = auth.resident
    glucose_records = resident.glucose_records.all()[:20]
    af_records = resident.af_records.all()[:20]
    alerts = resident.alerts.all()[:30]
    visits = VisitRecord.objects.filter(org=org, resident=resident)[:20]
    return render(request, 'core/org_resident_detail.html', {
        'org': org, 'membership': request.org_membership,
        'auth': auth, 'resident': resident,
        'glucose_records': glucose_records, 'af_records': af_records,
        'alerts': alerts, 'visits': visits,
    })


@org_required
def org_visit_add(request, user_id):
    """新增随访记录（GET 表单 / POST 保存）。需有效授权；内容限长防注入滥用。"""
    from django.utils.dateparse import parse_date
    org = request.organization
    auth = authorized_residents(org).filter(resident_id=user_id).first()
    if auth is None:
        messages.warning(request, '该居民未授权给本机构，或授权已撤销。')
        return redirect('org_residents')

    if request.method == 'POST':
        content = (request.POST.get('content') or '').strip()[:2000]
        # 留空不能写 NULL：随访日期是必填语义，缺省用今天，避免 NOT NULL 约束导致 500
        visit_date = parse_date(request.POST.get('visit_date') or '') or timezone.localdate()
        next_date = parse_date(request.POST.get('next_visit_date') or '') or None
        if not content:
            messages.warning(request, '随访内容不能为空。')
        else:
            VisitRecord.objects.create(
                org=org, resident=auth.resident, staff=request.user,
                content=content, visit_date=visit_date, next_visit_date=next_date,
            )
            messages.success(request, '随访记录已保存。')
            return redirect('org_resident_detail', user_id=user_id)

    return render(request, 'core/org_visit_add.html', {
        'org': org, 'membership': request.org_membership, 'resident': auth.resident,
        'today': timezone.localdate(),
    })


@org_required
def org_stats(request):
    """统计报表：辖区健康态势（风险分布、预警趋势、随访量）。

    全部统计只基于已授权居民；仅做聚合展示，不涉及个人明细越权。
    """
    from datetime import timedelta
    from django.db.models.functions import TruncDate

    org = request.organization
    resident_ids = list(_authorized_ids(org))
    today = timezone.localdate()

    # 风险分布：每位居民取最近一条血糖记录的风险等级
    risk_dist = {'HIGH': 0, 'MEDIUM': 0, 'LOW': 0, 'NONE': 0}
    for auth in authorized_residents(org):
        risk = _resident_risk(auth.resident)
        risk_dist[risk if risk in risk_dist else 'NONE'] += 1

    # 近 14 天预警趋势
    days = [today - timedelta(days=i) for i in range(13, -1, -1)]
    if resident_ids:
        qs = (Alert.objects
              .filter(user_id__in=resident_ids, created_at__date__gte=days[0])
              .annotate(d=TruncDate('created_at'))
              .values('d').annotate(c=Count('id')))
        alert_by_day = {row['d']: row['c'] for row in qs}
    else:
        alert_by_day = {}
    alert_trend = {'labels': [d.isoformat() for d in days],
                   'values': [alert_by_day.get(d, 0) for d in days]}

    # 近 6 个月随访量
    months = []
    m = today.replace(day=1)
    for _ in range(6):
        months.insert(0, m)
        m = (m - timedelta(days=1)).replace(day=1)
    visit_qs = (VisitRecord.objects
                .filter(org=org, visit_date__gte=months[0])
                .values('visit_date__year', 'visit_date__month')
                .annotate(c=Count('id')))
    visit_by_month = {(r['visit_date__year'], r['visit_date__month']): r['c'] for r in visit_qs}
    visit_trend = {
        'labels': [f'{m.year}-{m.month:02d}' for m in months],
        'values': [visit_by_month.get((m.year, m.month), 0) for m in months],
    }

    from django.utils.safestring import mark_safe
    return render(request, 'core/org_stats.html', {
        'org': org, 'membership': request.org_membership,
        'risk_dist': mark_safe(json.dumps(risk_dist)),
        'alert_trend': mark_safe(json.dumps(alert_trend)),
        'visit_trend': mark_safe(json.dumps(visit_trend)),
    })

@login_required
def org_overview_json(request):
    """机构端 JSON：本机构已授权居民的概况。

    权限口径（隐私红线）：
    - 机构成员：只看本机构 ResidentAuthorization 有效授权的居民；
    - staff / superuser：系统管理员，可看全量个人账户（演示与运维用途）；
    - 其他登录用户：直接 403，绝不返回任何居民数据。
    - 停用账号一律排除；
    - 风险等级优先取最新 GlucoseRecord.risk_level，缺失时按血糖阈值计算，
      与后端 get_risk_level 的 70/85 阈值一致；
    - 只读接口：不写库、不触发模型推理。
    """
    membership = get_org_membership(request.user)
    is_admin = bool(request.user.is_staff or request.user.is_superuser)
    if membership is None and not is_admin:
        return JsonResponse(
            {'status': 'error', 'message': '仅机构账号或管理员可查看居民概览'},
            status=403,
        )

    org = membership.org if membership else None
    if org is not None:
        resident_ids = list(_authorized_ids(org))
    else:
        # 管理员视角：全量个人账户（演示/运维），与页面端 org_dashboard 口径一致
        resident_ids = list(
            User.objects.filter(is_active=True, is_staff=False, is_superuser=False)
            .values_list('id', flat=True))
    can_manage = True

    latest_glucose = GlucoseRecord.objects.filter(user=OuterRef('pk')).order_by('-record_date', '-id')
    latest_af = DiagnosisRecord.objects.filter(user=OuterRef('pk')).order_by('-diagnosis_date', '-id')
    users = (User.objects
             .filter(id__in=resident_ids, is_active=True, is_staff=False, is_superuser=False)
             .annotate(
                 g_value=Subquery(latest_glucose.values('glucose')[:1]),
                 g_risk=Subquery(latest_glucose.values('risk_level')[:1]),
                 g_min=Subquery(latest_glucose.values('predicted_min')[:1]),
                 g_prob=Subquery(latest_glucose.values('probability')[:1]),
                 g_time=Subquery(latest_glucose.values('record_date')[:1]),
                 af_prob=Subquery(latest_af.values('af_probability')[:1]),
                 af_time=Subquery(latest_af.values('diagnosis_date')[:1]),
             ).order_by('id'))

    authorized_ids = set(resident_ids)

    def _fmt(dt):
        return timezone.localtime(dt).strftime('%m-%d %H:%M') if dt else ''

    def _level(value, risk):
        if risk in ('HIGH', 'MEDIUM', 'LOW'):
            return risk
        if value is None:
            return 'PENDING'
        if value < 70:
            return 'HIGH'
        if value < 85:
            return 'MEDIUM'
        return 'LOW'

    residents = []
    for u in users:
        level = _level(u.g_value, u.g_risk)
        updated = u.g_time or u.af_time
        residents.append({
            'id': 'U-%04d' % u.id,
            'user_id': u.id,
            'username': u.get_username(),
            'level': level,
            'glucose': round(float(u.g_value), 1) if u.g_value is not None else None,
            'predicted_min': round(float(u.g_min), 1) if u.g_min is not None else None,
            'probability': round(float(u.g_prob) * 100, 1) if u.g_prob is not None else None,
            'af': round(float(u.af_prob) * 100, 2) if u.af_prob is not None else None,
            'updated': _fmt(updated),
            'updated_at': updated.isoformat() if updated else None,
            'status': (('已授权' if (u.id in authorized_ids) else '待授权')
                       if org is not None else '未归属'),
            'org': org.name if org else '',
        })

    alerts = (Alert.objects
              .filter(user_id__in=resident_ids, user__is_active=True)
              .select_related('user').order_by('-created_at')[:200])
    alert_rows = [{
        'id': 'AL-%04d' % a.id,
        'resident_id': 'U-%04d' % a.user_id,
        'time': _fmt(a.created_at),
        'level': a.level,
        'source': {'glucose': '血糖链路', 'af': '房颤链路',
                   'af_risk': '房颤风险链路',
                   'glucose_forecast': '血糖预测链路'}.get(a.category, '联合风险'),
        'title': a.title,
        'state': '已确认' if a.is_read else '待处理',
    } for a in alerts]

    total = len(residents)
    high = sum(1 for r in residents if r['level'] == 'HIGH')
    pending = sum(1 for a in alert_rows if a['state'] == '待处理')
    covered = sum(1 for r in residents if r['glucose'] is not None or r['af'] is not None)
    return JsonResponse({
        'status': 'success',
        'can_manage': can_manage,
        'org': {'name': org.name, 'code': org.code} if org else None,
        'stats': {
            'residents': total,
            'high': high,
            'pending_alerts': pending,
            'coverage': int(round(covered * 100.0 / total)) if total else 0,
            'alerts': len(alert_rows),
        },
        'residents': residents,
        'alerts': alert_rows,
    })
