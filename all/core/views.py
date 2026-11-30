from django.shortcuts import render, redirect
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.conf import settings
from django.db import transaction
from django.http import JsonResponse
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_http_methods, require_POST
import json
import logging
import math
import os
import re
import io
import sys
import torch
import numpy as np

from af_model import SimpleDNNModel  # 模型结构单一来源：all/af_model.py

logger = logging.getLogger('core')

# 单条房颤信号文件大小上限：Django 已设 5MB 全局限制，
# 此处做二次校验并给出友好提示（避免超大文件耗尽内存）。
MAX_AF_FILE_BYTES = 5 * 1024 * 1024

# 共享业务主干：血糖算法、模型权重、落库逻辑由 all/health_core.py 统一提供，
# Django 主系统与 FastAPI 预警服务引用同一份实现，避免两套规则各自漂移。
ALL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ALL_DIR not in sys.path:
    sys.path.insert(0, ALL_DIR)
import health_core as hc
import model_registry  # 权重登记 / 哈希校验（单一来源）

DEVICE = 'cuda' if torch.cuda.is_available() else 'cpu'
MIN_AF_SIGNAL_POINTS = 100
EXPECTED_AF_MODELS = 3
AF_MODEL_ERRORS = []


def _safe_error(message, status=400, exc=None):
    """统一错误响应：对外只返回固定文案，异常细节记入日志不回传前端。"""
    if exc is not None:
        logger.error('%s: %s', message, exc, exc_info=True)
    else:
        logger.warning(message)
    return JsonResponse({'error': message}, status=status)


def load_ensemble_models():
    """加载前逐个校验 sha256，键名必须严格匹配，任何失败都记录而不是吞掉。"""
    models = []
    for seed in (42, 53, 71):
        name = f'dnn_model_seed_{seed}.pth'
        try:
            model_path = model_registry.checked_path(name)
            # weights_only=True 禁止加载 pickle 中的任意对象，
            # 防止恶意 .pth 在加载时执行任意代码。state_dict 只含张量，兼容此模式。
            checkpoint = torch.load(
                model_path, map_location=DEVICE, weights_only=True
            )
            if isinstance(checkpoint, dict) and 'model_state_dict' in checkpoint:
                state_dict = checkpoint['model_state_dict']
            else:
                state_dict = checkpoint
            model = SimpleDNNModel().to(DEVICE)
            model.load_state_dict(state_dict, strict=True)
            model.eval()
            models.append(model)
        except Exception as exc:
            # 仅记录错误类型与文件名，不把完整异常（含路径/堆栈）回传前端
            AF_MODEL_ERRORS.append(f'{name}: {type(exc).__name__}')
            logger.error('房颤模型加载失败 %s: %s', name, exc, exc_info=True)
    return models


ENSEMBLE_MODELS = load_ensemble_models()
if len(ENSEMBLE_MODELS) != EXPECTED_AF_MODELS:
    # 少一个都不允许：避免用 2 模型集成"看起来正常"地给出错误概率
    ENSEMBLE_MODELS = []
    logger.warning('房颤模型不完整（期望 %d 个），检测接口将返回明确错误', EXPECTED_AF_MODELS)
else:
    logger.info('加载了 %d 个房颤检测模型（哈希与结构校验通过）', len(ENSEMBLE_MODELS))

# 权重来源：manifest 里 role=af_ensemble 的 trainer 含 synthetic 即为演示权重。
# 判定在模块加载时执行一次；换真实数据重新训练并更新 manifest 后自动变 False。
AF_MODELS_SYNTHETIC = hc.af_model_is_synthetic()
if AF_MODELS_SYNTHETIC:
    logger.warning('房颤集成权重由合成数据训练（演示权重）：检测接口只返回 demo_synthetic '
                   '标记，不输出概率与置信度分级')


def predict_af(ecg_signal):
    if not ENSEMBLE_MODELS:
        return {
            'error': '房颤模型未就绪（权重校验或加载失败）',
            'detail': AF_MODEL_ERRORS or ['模型数量不足'],
            'af_probability': 0,
        }

    if AF_MODELS_SYNTHETIC:
        # 合成数据训练出来的权重没有临床意义：宁可明确标注演示状态并置空概率，
        # 也不能输出一个看起来像真实预测的概率和 High/Medium 置信度分级。
        return {
            'error': '当前房颤模型为合成样本训练的演示权重，不提供风险概率',
            'af_probability': None,
            'prediction': 'Unknown',
            'confidence': 'Unknown',
            'model_status': 'demo_synthetic',
            'method_note': '检测模型由合成 ECG 样本训练（AF_DATA_DIR 未接入），仅用于链路演示；'
                           '不输出概率与置信度分级，请勿用于临床判断。',
        }

    signal = np.array(ecg_signal, dtype=float)
    if len(signal) < 600:
        signal = np.pad(signal, (0, 600 - len(signal)))
    elif len(signal) > 600:
        signal = signal[:600]

    signal_tensor = torch.FloatTensor(signal).unsqueeze(0).to(DEVICE)

    with torch.no_grad():
        outputs = []
        for model in ENSEMBLE_MODELS:
            out = model(signal_tensor)
            prob = torch.sigmoid(out).cpu().numpy()[0]
            outputs.append(prob)
        avg_prob = np.mean(outputs)

    return {
        'af_probability': float(avg_prob),
        'prediction': 'AF' if avg_prob > 0.5 else 'Normal',
        'confidence': 'High' if avg_prob > 0.8 or avg_prob < 0.2 else 'Medium'
    }


# ============================================================
# 房颤记录落库：检测完成时直接写数据表，不依赖前端额外点击
# ============================================================
def serialize_signal(signal_data, limit=600):
    vals = []
    for v in signal_data[:limit]:
        try:
            vals.append(str(round(float(v), 4)))
        except (TypeError, ValueError):
            continue
    return ','.join(vals)


def save_af_result(user, result, signal_data, source='manual'):
    from diagnosis.models import DiagnosisRecord
    # 演示权重不写诊断记录：避免「我的记录」里留下一份看起来真实的检测结论
    if isinstance(result, dict) and result.get('model_status') == 'demo_synthetic':
        return None
    if not isinstance(result, dict) or 'error' in result or 'af_probability' not in result:
        return None
    is_af = result.get('prediction') == 'AF'
    record = DiagnosisRecord.objects.create(
        user=user,
        ecg_signal=serialize_signal(signal_data),
        af_probability=float(result.get('af_probability') or 0),
        ai_prediction=result.get('prediction') or 'Unknown',
        confidence=result.get('confidence') or 'Unknown',
        recommendations=('检测到房颤风险，建议尽快就医进行心电图复核。'
                         if is_af else '本次未见明显房颤风险，请保持健康生活习惯。'),
        notes=f'来源={source}；有效信号点={len(signal_data)}',
    )
    # 房颤阳性预警落库 + 邮件触达；预警失败不影响检测主流程
    try:
        hc.maybe_alert_af_positive(user, record)
    except Exception:
        pass
    return record.id


def parse_signal_values(items):
    if isinstance(items, str):
        items = re.split(r'[\s,;]+', items.strip())
    values = []
    for item in items:
        try:
            v = float(item)
        except (TypeError, ValueError):
            continue
        if math.isfinite(v) and -10 < v < 10:
            values.append(v)
    return values


def index(request):
    context = hc.get_dashboard_counts(request.user) if request.user.is_authenticated else {}
    return render(request, 'core/index.html', context)


def client_ip(request):
    """反代下取 nginx 覆盖写的 X-Real-IP；直连时回退 REMOTE_ADDR。

    不能让登录节流/注册限额直接读 REMOTE_ADDR：nginx 反代后恒为 127.0.0.1，
    会让所有用户共享同一个计数键（可被匿名者批量锁号 / 阻断注册）。
    不要信任 X-Forwarded-For 的第一项（客户端可伪造）。
    """
    return (request.META.get('HTTP_X_REAL_IP')
            or request.META.get('REMOTE_ADDR', ''))


def login_view(request):
    if request.method == 'POST':
        username = request.POST.get('username') or ''
        password = request.POST.get('password') or ''
        ip = client_ip(request)
        identifier = hc.login_identifier(username, ip)

        locked, wait_seconds = hc.login_throttle_status(identifier)
        if locked:
            messages.error(
                request, f'登录失败次数过多，请 {wait_seconds} 秒后再试'
            )
            return render(request, 'core/login.html',
                  {'show_demo_account': settings.DEBUG})

        user = authenticate(request, username=username, password=password)
        hc.record_login_attempt(username, ip, user is not None)
        if user is not None:
            login(request, user)
            return redirect('index')
        messages.error(request, '用户名或密码错误')
    return render(request, 'core/login.html',
                  {'show_demo_account': settings.DEBUG})


def register_view(request):
    """自助注册：创建普通账号并自动登录，与 FastAPI 的 /auth/register 共用校验。"""
    if request.method == 'POST':
        username = (request.POST.get('username') or '').strip()
        password = request.POST.get('password') or ''
        password2 = request.POST.get('password2') or ''
        ip = client_ip(request)

        if not hc.registration_allowed(ip):
            messages.error(request, '注册过于频繁，请稍后再试')
            return render(request, 'core/register.html',
                          {'username': username, 'show_demo_account': settings.DEBUG})

        errors, name = hc.validate_registration(username, password, password2)
        if errors:
            for err in errors:
                messages.error(request, err)
            return render(request, 'core/register.html',
                          {'username': username, 'show_demo_account': settings.DEBUG})

        user = hc.create_user(name, password)
        hc.record_registration(ip, name)
        login(request, user)
        messages.success(request, f'注册成功，欢迎 {user.username}！已为你自动登录')
        return redirect('index')

    return render(request, 'core/register.html',
                  {'show_demo_account': settings.DEBUG})


@require_POST
def logout_view(request):
    """退出登录只接受 POST：GET 退出可被第三方页面（<img src=/logout/>）触发。"""
    logout(request)
    return redirect('index')


@login_required
@ensure_csrf_cookie
def af_detection(request):
    return render(request, 'core/af_detection.html')


@login_required
@ensure_csrf_cookie
def glucose_monitoring(request):
    from diagnosis.models import GlucoseRecord
    recent_records = GlucoseRecord.objects.filter(user=request.user)[:8]
    return render(request, 'core/glucose_monitoring.html', {'recent_records': recent_records})


@login_required
def my_records(request):
    from diagnosis.models import DiagnosisRecord, GlucoseRecord, GlucoseSample
    af_qs = DiagnosisRecord.objects.filter(user=request.user)
    glucose_qs = GlucoseRecord.objects.filter(user=request.user)
    sample_qs = GlucoseSample.objects.filter(user=request.user)
    return render(request, 'core/my_records.html', {
        'af_records': af_qs[:50],
        'glucose_records': glucose_qs[:50],
        'af_total': af_qs.count(),
        'glucose_total': glucose_qs.count(),
        'sample_total': sample_qs.count(),
        'recent_samples': list(sample_qs.order_by('-created_at', '-id')
                               .values_list('value', flat=True)[:8]),
        'warning_total': (af_qs.filter(ai_prediction='AF').count()
                          + glucose_qs.filter(risk_level='HIGH').count()),
    })


@login_required
def api_af_predict(request):
    """手动输入信号：解析 -> 推理 -> 自动写入 DiagnosisRecord。"""
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    try:
        data = json.loads(request.body)
        signal_data = parse_signal_values(data.get('signal', []))
        if len(signal_data) < MIN_AF_SIGNAL_POINTS:
            return JsonResponse({
                'error': f'有效信号点不足（{len(signal_data)}），至少需要 '
                         f'{MIN_AF_SIGNAL_POINTS} 个 -10~10 之间的数值'
            }, status=400)

        result = predict_af(signal_data)
        # 演示权重是「明确的降级状态」而不是服务故障：200 + 标记，不伪装成 500；
        # 真实模型故障（加载失败等）仍然 500。
        if 'error' in result and result.get('model_status') != 'demo_synthetic':
            return JsonResponse(result, status=500)

        record_id = save_af_result(request.user, result, signal_data, source='manual')
        result.update({
            'record_id': record_id,
            'saved': record_id is not None,
            'signal_length': len(signal_data),
            'source': 'manual',
        })
        return JsonResponse(result)
    except Exception as e:
        return _safe_error('请求处理失败，请稍后重试', status=400, exc=e)


@login_required
def api_af_upload(request):
    """上传 CSV / TXT / NPY：解析 -> 推理 -> 自动写入 DiagnosisRecord。"""
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    try:
        ecg_file = request.FILES.get('ecg_file')
        if not ecg_file:
            return JsonResponse({'error': '未选择文件'}, status=400)

        # 文件大小二次校验（Django 全局 5MB 限制之外，给出业务友好提示）
        if ecg_file.size > MAX_AF_FILE_BYTES:
            return JsonResponse({
                'error': f'文件过大（{ecg_file.size} 字节），上限 {MAX_AF_FILE_BYTES} 字节'
            }, status=400)

        # 仅接受明确的文本/数组格式，避免任意扩展名校验绕过
        name = (ecg_file.name or '').lower()
        if not name.endswith(('.csv', '.txt', '.npy')):
            return JsonResponse({'error': '仅支持 .csv / .txt / .npy 格式'}, status=400)

        raw = ecg_file.read()

        if name.endswith('.npy'):
            try:
                arr = np.load(io.BytesIO(raw), allow_pickle=False)
                signal_data = parse_signal_values(np.asarray(arr).ravel().tolist())
            except Exception as e:
                return _safe_error('NPY 文件解析失败，请确认格式正确', status=400, exc=e)
            source = 'upload:npy'
        else:
            text = raw.decode('utf-8', errors='replace')
            match = re.search(r'\[([\d.,\s\-+eE]+)\]', text)
            signal_data = parse_signal_values(match.group(1) if match else text)
            if len(signal_data) < MIN_AF_SIGNAL_POINTS:
                signal_data = parse_signal_values(text.replace('\n', ' '))
            source = 'upload:' + (name.rsplit('.', 1)[-1] if '.' in name else 'text')

        if len(signal_data) < MIN_AF_SIGNAL_POINTS:
            return JsonResponse({
                'error': f'无法从文件中解析出足够信号点（{len(signal_data)}），'
                         f'至少需要 {MIN_AF_SIGNAL_POINTS} 个 -10~10 之间的数值'
            }, status=400)

        result = predict_af(signal_data)
        if 'error' in result and result.get('model_status') != 'demo_synthetic':
            return JsonResponse(result, status=500)

        record_id = save_af_result(request.user, result, signal_data, source=source)
        result.update({
            'record_id': record_id,
            'saved': record_id is not None,
            'signal_length': len(signal_data),
            'source': source,
        })
        return JsonResponse(result)
    except Exception as e:
        return _safe_error('请求处理失败，请稍后重试', status=400, exc=e)


@login_required
def api_save_af(request):
    """兼容旧前端：检测接口已自动落库，此处只补充备注，不再重复插入记录。"""
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    try:
        from diagnosis.models import DiagnosisRecord
        data = json.loads(request.body)
        record_id = data.get('record_id')
        if not record_id:
            return JsonResponse({
                'status': 'noop',
                'message': '检测结果已在检测时自动保存，无需重复提交',
            })
        record = DiagnosisRecord.objects.get(id=record_id, user=request.user)
        if data.get('notes'):
            record.notes = data['notes']
            record.save(update_fields=['notes'])
        return JsonResponse({'status': 'saved', 'id': record.id, 'updated': True})
    except DiagnosisRecord.DoesNotExist:
        return JsonResponse({'error': '记录不存在'}, status=404)
    except Exception as e:
        return _safe_error('请求处理失败，请稍后重试', status=400, exc=e)


@login_required
def api_glucose_input(request):
    """录入血糖：走共享主干，写采样点 + 生成一条血糖记录。"""
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    try:
        data = json.loads(request.body)
        value, err = hc.validate_glucose_value(data.get('glucose'))
        if err:
            return JsonResponse({'error': err}, status=400)
        return JsonResponse(hc.save_glucose_sample(request.user, value))
    except (ValueError, TypeError):
        return JsonResponse({'error': '血糖值格式不正确'}, status=400)
    except Exception as e:
        return _safe_error('请求处理失败，请稍后重试', status=400, exc=e)


@login_required
def api_glucose_history(request):
    return JsonResponse(hc.get_glucose_history(request.user))


@login_required
def api_glucose_clear(request):
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    deleted = hc.clear_glucose_samples(request.user)
    return JsonResponse({
        'status': 'success',
        'message': '已清空输入序列；已生成的血糖记录作为历史档案保留',
        'deleted': deleted,
    })


@login_required
def api_glucose_predict(request):
    values = hc.get_glucose_values(request.user, hc.WINDOW_SIZE)
    result = hc.analyze_glucose(values)
    result['count'] = len(values)
    return JsonResponse(result)


@login_required
def api_glucose_explain(request):
    """本次风险判定的特征归因（SHAP 或降级扰动敏感度）。"""
    values = hc.get_glucose_values(request.user, hc.WINDOW_SIZE)
    return JsonResponse(hc.explain_glucose(values))


@login_required
def api_save_glucose(request):
    """兼容旧前端：录入接口已自动落库。

    仅当最近一条记录还没有预测结果、且传入完整预测字段时才补写；
    不覆盖已入库的血糖值，也不重复插入记录。
    """
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    try:
        from diagnosis.models import GlucoseRecord
        data = json.loads(request.body)
        # 读-改-写必须锁住这一行，否则并发请求都看到「未回填」时会互相覆盖
        with transaction.atomic():
            record = (GlucoseRecord.objects.select_for_update()
                      .filter(user=request.user)
                      .order_by('-record_date', '-id').first())
            if not record:
                return JsonResponse({'error': '暂无可更新的血糖记录'}, status=404)
            if record.has_prediction:
                return JsonResponse({
                    'status': 'noop', 'id': record.id,
                    'message': '该记录已包含预测结果，无需重复保存',
                })
            if data.get('predicted_min') is None or data.get('probability') is None:
                return JsonResponse({
                    'status': 'noop', 'id': record.id,
                    'message': '缺少完整预测结果，记录保持不变',
                })
            # 风险等级与预测值一律由服务端重新计算，客户端传值只作参考：
            # 客户端可任意伪造 risk_level/predicted_min，不能直接落库。
            values = hc.get_glucose_values(request.user, hc.WINDOW_SIZE)
            analysis = hc.analyze_glucose(values)
            if analysis.get('status') != 'success':
                return JsonResponse({
                    'status': 'noop', 'id': record.id,
                    'message': '采样点不足，服务端暂时无法生成预测结果，记录保持不变',
                })
            try:
                client_mismatch = (
                    round(float(data['predicted_min']), 1) != analysis['predicted_min']
                    or round(float(data['probability']), 3) != analysis['probability'])
            except (TypeError, ValueError):
                client_mismatch = True
            if client_mismatch:
                # 客户端预测与服务端本次分析不一致：忽略客户端值，以服务端结果为准
                logger.info('api_save_glucose: 客户端预测值与服务端分析不一致，已按服务端结果写入')
            record.predicted_min = analysis['predicted_min']
            record.probability = analysis['probability']
            # get_risk_level 在 analyze_glucose 内部按当前值/概率/预测最低值/斜率重算
            record.risk_level = analysis['risk']
            record.suggestion = data.get('suggestion') or analysis['suggestion']
            record.save()
        return JsonResponse({'status': 'saved', 'id': record.id, 'updated': True})
    except Exception as e:
        return _safe_error('请求处理失败，请稍后重试', status=400, exc=e)


# ============================================================
# 预警中心：站内预警列表 / 已读 / 触达设置（DND 与邮件开关）
# ============================================================
@login_required
@ensure_csrf_cookie
def alerts_page(request):
    from diagnosis.models import Alert
    alerts = list(Alert.objects.filter(user=request.user)[:100])
    alert_settings = hc.get_alert_settings(request.user)
    return render(request, 'core/alerts.html', {
        'alerts': alerts,
        # 未读数用全量计数，与导航徽标一致（列表只显示前 100 条）
        'unread': hc.unread_alert_count(request.user),
        'alert_settings': alert_settings,
    })


@login_required
def api_alerts_list(request):
    from diagnosis.models import Alert
    rows = list(Alert.objects.filter(user=request.user)[:50])
    return JsonResponse({
        'status': 'success',
        'count': len(rows),
        'unread': hc.unread_alert_count(request.user),
        'alerts': [{
            'id': a.id, 'level': a.level, 'category': a.category,
            'title': a.title, 'message': a.message,
            'created_at': a.created_at.isoformat(),
            'is_read': a.is_read,
            'email_sent': a.email_sent, 'email_note': a.email_note,
        } for a in rows],
    })


@login_required
def api_alerts_read(request):
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    try:
        data = json.loads(request.body)
        updated = hc.mark_alerts_read(request.user, data.get('alert_id'))
        return JsonResponse({'status': 'success', 'updated': updated,
                             'unread': hc.unread_alert_count(request.user)})
    except Exception as e:
        return _safe_error('请求处理失败，请稍后重试', status=400, exc=e)


@login_required
@require_http_methods(['GET', 'POST'])
def api_alerts_settings(request):
    """预警触达设置：邮件开关 + 免打扰时段（HH:MM，留空为不启用）。

    GET 读当前设置、POST 保存；两者返回同一形状，前端表单首屏可直接回填（P1-3）。
    """
    if request.method == 'GET':
        try:
            from diagnosis.models import AlertSettings
            settings, _ = AlertSettings.objects.get_or_create(user=request.user)
            return JsonResponse({'status': 'success', 'settings': {
                'email_enabled': settings.email_enabled,
                'dnd_start': settings.dnd_start.strftime('%H:%M') if settings.dnd_start else '',
                'dnd_end': settings.dnd_end.strftime('%H:%M') if settings.dnd_end else '',
            }})
        except Exception as e:
            return _safe_error('读取设置失败，请稍后重试', status=400, exc=e)
    try:
        from diagnosis.models import AlertSettings
        data = json.loads(request.body)
        settings, _ = AlertSettings.objects.get_or_create(user=request.user)
        if 'email_enabled' in data:
            raw_enabled = data['email_enabled']
            if isinstance(raw_enabled, bool):
                settings.email_enabled = raw_enabled
            else:
                # 字符串 "false"/"0"/"off" 不能被 bool() 判成 True
                settings.email_enabled = str(raw_enabled).strip().lower() in (
                    '1', 'true', 'on', 'yes')
        for key in ('dnd_start', 'dnd_end'):
            if key in data:
                raw = (data[key] or '').strip()
                if raw:
                    from datetime import datetime as _dt
                    parsed = _dt.strptime(raw, '%H:%M').time()
                    setattr(settings, key, parsed)
                else:
                    setattr(settings, key, None)
        settings.save()
        return JsonResponse({'status': 'success', 'settings': {
            'email_enabled': settings.email_enabled,
            'dnd_start': settings.dnd_start.strftime('%H:%M') if settings.dnd_start else '',
            'dnd_end': settings.dnd_end.strftime('%H:%M') if settings.dnd_end else '',
        }})
    except ValueError:
        return JsonResponse({'error': '时间格式应为 HH:MM'}, status=400)
    except Exception as e:
        return _safe_error('请求处理失败，请稍后重试', status=400, exc=e)


# ============================================================
# 前端对接补充：联合风险 / 反馈随访 / 档案导出
# ============================================================
@login_required
def api_combined_risk(request):
    """双病种联合风险对外入口：异常统一转 JSON（避免 500 HTML 打崩前端）。"""
    try:
        return _combined_risk_impl(request)
    except Exception as e:
        return _safe_error('联合风险评估失败，请稍后重试', status=500, exc=e)


def _combined_risk_impl(request):
    """双病种联合风险：读取房颤与血糖最近一条记录，输出统一风险等级。"""
    from diagnosis.models import DiagnosisRecord, GlucoseRecord, Alert

    af = (DiagnosisRecord.objects.filter(user=request.user)
          .order_by('-diagnosis_date', '-id').first())
    latest_glucose = (GlucoseRecord.objects.filter(user=request.user)
                      .order_by('-record_date', '-id').first())
    # 最新记录可能因采样点不足而为 PENDING；风险口径回退到最近一次已评估记录，
    # 避免把既往 HIGH 历史误降为 LOW。
    if latest_glucose and latest_glucose.risk_level not in ('', 'PENDING'):
        evaluated_glucose = latest_glucose
    else:
        evaluated_glucose = (GlucoseRecord.objects.filter(user=request.user)
                             .exclude(risk_level__in=['', 'PENDING'])
                             .order_by('-record_date', '-id').first())

    af_prob = af.af_probability if af and af.af_probability is not None else None
    glucose_risk = evaluated_glucose.risk_level if evaluated_glucose else 'PENDING'
    af_positive = af_prob is not None and af_prob > 0.5

    if af_positive or glucose_risk == 'HIGH':
        level = 'HIGH'
    elif glucose_risk == 'MEDIUM' or (af_prob is not None and af_prob > 0.3):
        level = 'MEDIUM'
    elif glucose_risk == 'PENDING':
        level = 'PENDING'
    else:
        level = 'LOW'

    return JsonResponse({
        'combined_level': level,
        'af_probability': round(float(af_prob), 3) if af_prob is not None else None,
        'af_prediction': af.ai_prediction if af else None,
        'af_last_at': af.diagnosis_date.isoformat() if af else None,
        'glucose_risk': glucose_risk,
        'glucose_value': latest_glucose.glucose if latest_glucose else None,
        'glucose_last_at': latest_glucose.record_date.isoformat() if latest_glucose else None,
        'glucose_evaluated_at': (evaluated_glucose.record_date.isoformat()
                                 if evaluated_glucose else None),
        'glucose_pending': bool(latest_glucose and latest_glucose.risk_level in ('', 'PENDING')),
        'high_episode_count': GlucoseRecord.objects.filter(
            user=request.user, risk_level='HIGH').count(),
        'alarm_event_count': Alert.objects.filter(user=request.user).count(),
        'note': '联合风险由房颤与血糖两条链路共同得出；仅供辅助参考，不构成诊断依据',
    })


@login_required
def api_feedback(request):
    """反馈与随访：GET 列表 / POST 新增，按用户隔离。"""
    from diagnosis.models import FeedbackRecord

    if request.method == 'POST':
        try:
            data = json.loads(request.body or '{}')
            kind = data.get('kind', 'other')
            content = (data.get('content') or '').strip()
            if not content:
                return JsonResponse({'status': 'error', 'message': '反馈内容不能为空'}, status=400)
            if len(content) > 1000:
                return JsonResponse({'status': 'error', 'message': '反馈内容不得超过 1000 字'}, status=400)
            if kind not in {'effect', 'symptom', 'followup', 'other'}:
                return JsonResponse({'status': 'error', 'message': '反馈类型不合法'}, status=400)
            record = FeedbackRecord.objects.create(
                user=request.user, kind=kind, content=content,
                related_id=data.get('related_id'))
            return JsonResponse({'status': 'success', 'id': record.id,
                                 'message': '反馈已记录'})
        except Exception:
            logger.exception('feedback create failed')
            return JsonResponse({'status': 'error', 'message': '反馈提交失败'}, status=400)

    items = [{
        'id': r.id,
        'kind': r.kind,
        'content': r.content,
        'related_id': r.related_id,
        'created_at': r.created_at.isoformat(),
    } for r in FeedbackRecord.objects.filter(user=request.user)[:50]]
    return JsonResponse({'status': 'success', 'items': items})


@login_required
def api_export_records(request):
    """房颤 + 血糖档案 CSV 导出，字段与健康档案一致。"""
    import csv
    from django.http import HttpResponse
    from diagnosis.models import DiagnosisRecord, GlucoseRecord

    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = 'attachment; filename="health_records.csv"'
    response.write('\ufeff')
    writer = csv.writer(response)
    writer.writerow(['记录类型', '时间', '数值(mg/dL)', '检测结果', '风险等级', '概率', '建议'])
    for r in DiagnosisRecord.objects.filter(user=request.user).order_by('-diagnosis_date'):
        writer.writerow(['房颤检测', r.diagnosis_date.isoformat(), '', r.ai_prediction, '',
                         r.af_probability, r.recommendations])
    for r in GlucoseRecord.objects.filter(user=request.user).order_by('-record_date'):
        writer.writerow(['血糖记录', r.record_date.isoformat(), r.glucose, '', r.risk_level,
                         r.probability, r.suggestion])
    return response
