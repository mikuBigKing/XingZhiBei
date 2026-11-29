"""模板上下文处理器：全站导航栏未读预警角标 + 机构端入口标识。"""
import health_core as hc
from diagnosis.models import get_org_membership


def unread_alerts(request):
    if request.user.is_authenticated:
        try:
            return {'unread_alert_count': hc.unread_alert_count(request.user)}
        except Exception:
            pass
    return {'unread_alert_count': 0}


def org_context(request):
    """导航栏按角色分流：机构用户看到机构工作台入口，居民看到个人功能。"""
    membership = get_org_membership(request.user) if request.user.is_authenticated else None
    return {'org_membership': membership}
