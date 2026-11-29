from django.urls import path
from . import views
from . import org_views
from . import risk_views
from . import glucose_forecast_views

urlpatterns = [
    path('', views.index, name='index'),
    path('org/', org_views.org_dashboard, name='org_dashboard'),
    path('org/residents/', org_views.org_residents, name='org_residents'),
    path('org/residents/<int:user_id>/', org_views.org_resident_detail, name='org_resident_detail'),
    path('org/residents/<int:user_id>/visit/', org_views.org_visit_add, name='org_visit_add'),
    path('org/stats/', org_views.org_stats, name='org_stats'),
    path('login/', views.login_view, name='login'),
    path('register/', views.register_view, name='register'),
    path('logout/', views.logout_view, name='logout'),
    path('af/', views.af_detection, name='af_detection'),
    path('glucose/', views.glucose_monitoring, name='glucose_monitoring'),
    path('glucose/forecast/', glucose_forecast_views.forecast_center, name='glucose_forecast'),
    path('records/', views.my_records, name='my_records'),
    path('alerts/', views.alerts_page, name='alerts'),
    path('risk/', risk_views.risk_center, name='risk_center'),
    path('risk/recheck/', risk_views.recheck_center, name='recheck_center'),
    path('risk/board/', risk_views.risk_board, name='risk_board'),
    path('api/alerts/list/', views.api_alerts_list, name='api_alerts_list'),
    path('api/alerts/read/', views.api_alerts_read, name='api_alerts_read'),
    path('api/alerts/settings/', views.api_alerts_settings, name='api_alerts_settings'),

    path('api/af/predict/', views.api_af_predict, name='api_af_predict'),
    path('api/af/upload/', views.api_af_upload, name='api_af_upload'),
    path('api/af/save/', views.api_save_af, name='api_save_af'),
    path('api/glucose/input/', views.api_glucose_input, name='api_glucose_input'),
    path('api/glucose/predict/', views.api_glucose_predict, name='api_glucose_predict'),
    path('api/glucose/explain/', views.api_glucose_explain, name='api_glucose_explain'),
    path('api/glucose/save/', views.api_save_glucose, name='api_save_glucose'),
    path('api/glucose/history/', views.api_glucose_history, name='api_glucose_history'),
    path('api/glucose/clear/', views.api_glucose_clear, name='api_glucose_clear'),
    path('api/combined/risk/', views.api_combined_risk, name='api_combined_risk'),
    path('api/feedback/', views.api_feedback, name='api_feedback'),
    path('api/records/export/', views.api_export_records, name='api_export_records'),
    path('api/org/overview/', org_views.org_overview_json, name='api_org_overview'),
]