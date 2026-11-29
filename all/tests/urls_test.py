# -*- coding: utf-8 -*-
"""测试专用 URLconf：只挂风险中心页面视图，避开 core/views.py 的 torch 顶层 import。

base.html 会无条件 reverse 导航里的所有名字，因此这里必须给齐占位路由，
否则任何页面渲染都会 NoReverseMatch（与本功能无关，纯测试夹具）。
"""
from django.http import HttpResponse
from django.urls import path

from core import risk_views


def _stub(request, *args, **kwargs):
    return HttpResponse('stub')


urlpatterns = [
    path('risk/', risk_views.risk_center, name='risk_center'),
    path('risk/recheck/', risk_views.recheck_center, name='recheck_center'),
    path('risk/board/', risk_views.risk_board, name='risk_board'),
    # base.html / 子模板 reverse 的导航占位
    path('', _stub, name='index'),
    path('org/', _stub, name='org_dashboard'),
    path('org/residents/', _stub, name='org_residents'),
    path('org/residents/<int:pk>/', _stub, name='org_resident_detail'),
    path('org/residents/<int:pk>/visit/', _stub, name='org_visit_add'),
    path('org/stats/', _stub, name='org_stats'),
    path('af/', _stub, name='af_detection'),
    path('glucose/', _stub, name='glucose_monitoring'),
    path('glucose/forecast/', _stub, name='glucose_forecast'),
    path('records/', _stub, name='my_records'),
    path('alerts/', _stub, name='alerts'),
    path('login/', _stub, name='login'),
    path('logout/', _stub, name='logout'),
    path('register/', _stub, name='register'),
]
