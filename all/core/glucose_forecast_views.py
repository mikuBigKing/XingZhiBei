# -*- coding: utf-8 -*-
"""血糖 3 小时预测页面（服务端渲染外壳）。

页面只负责呈现；预测计算、快照落库、历史查询全部调用 FastAPI 的
/glucose/forecast* 接口（nginx 把 /api/ 转发到 8000 并剥掉前缀），
避免同一业务出现第二份实现。
"""
from django.contrib.auth.decorators import login_required
from django.shortcuts import render

DISCLAIMER = '本系统只做血糖趋势提示，不构成诊断或治疗建议；调整用药必须由医生决定。'


@login_required
def forecast_center(request):
    """个人血糖预测页：3 小时曲线、区间带、最低点与风险等级。"""
    return render(request, 'core/glucose_forecast.html', {
        'disclaimer': DISCLAIMER,
    })
