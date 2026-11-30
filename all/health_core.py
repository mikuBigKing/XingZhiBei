"""血糖业务主干（共享层）。

Django 主系统（all/core/views.py）与 FastAPI 预警服务
（yc/glucose_prediction_system/backend/main.py）共同引用本模块：

    - 同一份模型权重：all/models/classifier.pkl + regressor.pkl
    - 同一套特征工程 / 风险分级 / 干预建议
    - 同一个数据库：GlucoseSample（输入序列）+ GlucoseRecord（档案记录）
    - 同一条写入路径：一次录入 = 一个采样点 + 一条记录

本模块不 import core.views，避免连带加载房颤 DNN 权重；
在 FastAPI 进程中被首次导入时会自行完成 django.setup()。
所有状态都从数据库读取，服务本身无进程内可变状态。
"""
import os
import sys
import math
import logging
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent          # all/
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))


def _load_dotenv():
    """让 FastAPI 进程也能读到仓库根的 .env（Django settings 里另有一份等价实现）。"""
    for candidate in (BASE_DIR.parent / '.env', BASE_DIR / '.env'):
        if not candidate.exists():
            continue
        for raw in candidate.read_text(encoding='utf-8').splitlines():
            line = raw.strip()
            if not line or line.startswith('#') or '=' not in line:
                continue
            key, value = line.split('=', 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
        break


_load_dotenv()
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'chronic_disease.settings')

import django
from django.apps import apps
if not apps.ready:
    django.setup()

from django.utils import timezone
import numpy as np
import joblib

logger = logging.getLogger('health_core')

MODELS_DIR = BASE_DIR / 'models'
MAX_GLUCOSE_SAMPLES = 200
WINDOW_SIZE = 6

# 与 extract_glucose_features 的 17 维严格一一对应
FEATURE_NAMES = [
    '血糖 t-5', '血糖 t-4', '血糖 t-3', '血糖 t-2', '血糖 t-1', '血糖当前值',
    '差分 1', '差分 2', '差分 3', '差分 4', '差分 5',
    '窗口均值', '窗口标准差', '窗口最小值', '窗口最大值',
    '趋势斜率', '末点变化率',
]

import model_registry  # noqa: E402  （权重登记与哈希校验，单一来源）

MODEL_INTEGRITY = model_registry.verify()
MODEL_LOAD_ERRORS = list(MODEL_INTEGRITY['errors'])
classifier = None
regressor = None

if not MODEL_INTEGRITY['ok']:
    print('血糖模型权重校验未通过，拒绝加载：', *MODEL_LOAD_ERRORS, sep='\n  ')
else:
    try:
        classifier = joblib.load(model_registry.checked_path('classifier.pkl'))
        regressor = joblib.load(model_registry.checked_path('regressor.pkl'))
        # 维度口径校验：防止误把 18 点/43 维实验线权重放到主干位置
        for name, model in (('classifier', classifier), ('regressor', regressor)):
            n_features = getattr(model, 'n_features_in_', None)
            if n_features is not None and n_features != len(FEATURE_NAMES):
                raise RuntimeError(
                    f'{name} 期望 {n_features} 维特征，与主干 '
                    f'{len(FEATURE_NAMES)} 维不一致'
                )
        print(f"血糖模型加载成功（共享主干，哈希校验通过）: {MODELS_DIR}")
    except Exception as exc:
        classifier = None
        regressor = None
        MODEL_LOAD_ERRORS.append(f'加载异常: {exc}')
        print(f'血糖模型加载失败（共享主干）: {exc}')


# ============================================================
# 权重来源判定：合成数据训练的 AF 权重不得冒充真实预测
# ============================================================
SYNTHETIC_TRAIN_TAG = 'synthetic'


def af_model_is_synthetic():
    """AF 集成权重是否由合成数据训练（演示权重）。

    判据是 manifest.json 里 role=af_ensemble 条目的 trainer 字段：
    train_af.py 在 AF_DATA_DIR 未接入时固定写入 'synthetic-v1'，
    因此 trainer 含 'synthetic' 即视为演示权重。
    接入真实数据重新训练、把 trainer 改成 real:... 后本函数自动返回 False，
    接口自动恢复真实概率输出，无需改代码。
    """
    try:
        models = model_registry.load_manifest().get('models', [])
    except Exception as exc:                      # 无法判定时按演示权重处理：宁可少报，不可假报
        logger.warning('无法读取模型登记清单，房颤结果按演示权重处理: %s', exc)
        return True
    trainers = [str(m.get('trainer') or '').lower()
                for m in models if m.get('role') == 'af_ensemble']
    if not trainers:
        logger.warning('manifest 未登记 role=af_ensemble 权重，房颤结果按演示权重处理')
        return True
    # 只要有一个权重是合成数据训练的，整个集成的输出就不能当成真实预测
    return any(SYNTHETIC_TRAIN_TAG in t for t in trainers)


# ============================================================
# 校验
# ============================================================
def validate_glucose_value(value):
    """返回 (规范化数值, 错误文本)；错误时数值为 None。"""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None, '血糖值格式不正确'
    if not math.isfinite(v) or not (20.0 <= v <= 600.0):
        return None, '血糖值需在 20-600 mg/dL 之间'
    return v, None


# ============================================================
# 算法：特征工程 / 风险分级 / 建议
# ============================================================
def extract_glucose_features(past):
    past = np.array(past, dtype=float)
    diff = np.diff(past)
    features = list(past)
    features.extend(diff)
    features.append(np.mean(past))
    features.append(np.std(past))
    features.append(np.min(past))
    features.append(np.max(past))
    slope = np.polyfit(range(len(past)), past, 1)[0]
    features.append(slope)
    features.append(past[-1] - past[-2])
    return np.array(features).reshape(1, -1)


def get_risk_level(current, prob, predicted_min, slope):
    if current < 70:
        return "HIGH"
    future_low = predicted_min < 70
    downward_trend = slope < -1.5
    high_probability = prob > 0.75
    if future_low and downward_trend and high_probability:
        return "HIGH"
    elif predicted_min < 85 and downward_trend:
        return "MEDIUM"
    elif prob > 0.8:
        return "MEDIUM"
    return "LOW"


def build_advice(risk, current, predicted_min):
    """按风险等级生成分维度干预建议（饮食/运动/作息/监测/就医）。

    纯规则库，不含个体化画像逻辑（画像维度留待接入用户健康档案后扩展）。
    文案口径为健康风险提示，不涉及诊断与用药指导。
    """
    if risk == "HIGH":
        return {
            '饮食': '立即补充约 15-20g 快速碳水化合物（葡萄糖片、含糖饮料或糖果），避免空腹等待。',
            '运动': '立即停止活动并坐下休息，当前不宜驾驶、洗澡或独自外出。',
            '作息': '今日避免熬夜与长时间空腹，身边常备快速升糖食品。',
            '监测': '15 分钟后复测血糖；若仍低于 70 mg/dL 或出现手抖、冷汗、意识模糊，立即拨打急救电话。',
            '就医': '建议尽快就医，由医生评估是否需要调整降糖方案。',
        }
    if risk == "MEDIUM":
        return {
            '饮食': '适量加餐（碳水搭配蛋白质，如牛奶加饼干），避免长时间空腹。',
            '运动': '避免空腹运动；如运动，安排在餐后 1 小时并随身携带糖果。',
            '作息': '保持规律三餐与作息，避免饮酒尤其是空腹饮酒。',
            '监测': '1 小时内复测血糖，观察是否继续下降。',
            '就医': '若中风险反复出现，建议就诊评估血糖管理方案。',
        }
    return {
        '饮食': '保持规律三餐，控制精制糖摄入，避免空腹饮酒。',
        '运动': '坚持适度规律运动（建议餐后 1 小时进行）。',
        '作息': '保持规律作息，避免过度疲劳。',
        '监测': '按当前节奏继续监测，无需额外操作。',
        '就医': '无需就医，继续保持当前健康管理习惯。',
    }


def generate_suggestion(risk, current, predicted_min):
    """聚合建议（向后兼容的单字符串字段）。结构化维度见 build_advice。"""
    advice = build_advice(risk, current, predicted_min)
    head = {
        'HIGH': '检测到高风险低血糖趋势，请立即处理：',
        'MEDIUM': '存在一定低血糖风险，请注意以下事项：',
        'LOW': '当前血糖状态稳定，请继续保持健康生活习惯：',
    }[risk]
    body = '；'.join(f'{k}：{v}' for k, v in advice.items())
    return head + body


CURVE_NOTE = ('趋势示意（当前值与预测最低值的线性插值），非模型逐点输出；'
              '模型回归目标为未来 60 分钟窗口内的最低血糖。')


def analyze_glucose(signal):
    """基于最近 WINDOW_SIZE 个采样点做双模型推理。"""
    if classifier is None or regressor is None:
        return {'status': 'error', 'message': '模型未加载'}
    if len(signal) < WINDOW_SIZE:
        return {'status': 'waiting',
                'message': f'需要至少{WINDOW_SIZE}条数据，当前{len(signal)}条',
                'count': len(signal)}

    past = list(signal[-WINDOW_SIZE:])
    current = past[-1]
    features = extract_glucose_features(past)
    prob = classifier.predict_proba(features)[0][1]
    predicted_min = regressor.predict(features)[0]
    slope = np.polyfit(range(len(past)), past, 1)[0]

    risk = get_risk_level(current, prob, predicted_min, slope)
    suggestion = generate_suggestion(risk, current, predicted_min)
    advice = build_advice(risk, current, predicted_min)

    prediction_curve = []
    for i in range(1, 7):
        # 从当前值线性过渡到预测最低值：i=6 时必须正好等于 predicted_min
        # （旧实现是 predicted_min + (predicted_min - current) * i / 6，i=6 会变成 2*pred-current）
        prediction_curve.append(
            round(float(current + (predicted_min - current) * i / 6), 1))

    return {
        'status': 'success',
        'current': round(float(current), 1),
        'predicted_min': round(float(predicted_min), 1),
        'probability': round(float(prob), 3),
        'slope': round(float(slope), 4),
        'risk': risk,
        'suggestion': suggestion,
        'advice': advice,
        'prediction_curve': prediction_curve,
        'prediction_labels': ['+5min', '+10min', '+15min', '+20min', '+25min', '+30min'],
        'curve_note': CURVE_NOTE,
        # 前端读的是 prediction_curve_note；两个键都给，保持旧调用方兼容
        'prediction_curve_note': CURVE_NOTE,
    }


# ============================================================
# 可解释性：解释"为什么判定为该风险"
# ============================================================
def explain_glucose(signal, top_n=5):
    """返回本次分类预测的特征归因。

    环境装了 shap 时用 TreeExplainer 给出真正的 SHAP 值；
    未安装时降级为「局部扰动敏感度」——对每个特征做 ±5% 扰动，
    观察低血糖概率的变化方向与幅度。

    两者不等价：SHAP 值是可加的贡献分解，扰动敏感度只是局部梯度近似，
    因此响应里明确返回 method / method_note，避免把降级结果当 SHAP 汇报。
    无论哪种方式都只解释 classifier 的输出，回归模型的 predicted_min
    由独立模型给出，不在本解释范围内。
    """
    if classifier is None:
        return {'status': 'error', 'message': '分类模型未加载'}
    if len(signal) < WINDOW_SIZE:
        return {'status': 'waiting',
                'message': f'需要至少 {WINDOW_SIZE} 条数据才能解释，当前 {len(signal)} 条',
                'count': len(signal)}

    past = np.array(signal[-WINDOW_SIZE:], dtype=float)
    X = extract_glucose_features(past)
    base_prob = round(float(classifier.predict_proba(X)[0][1]), 3)

    contributions = None
    method = 'local_perturbation_sensitivity'
    try:
        import shap  # 可选依赖，未安装时直接降级
        explainer = shap.TreeExplainer(classifier)
        values = explainer.shap_values(X)
        if isinstance(values, list):
            values = values[1]
        arr = np.asarray(values).reshape(-1)
        if arr.size == X.shape[1]:
            contributions = arr.tolist()
            method = 'shap_tree_explainer'
    except Exception:
        contributions = None

    if contributions is None:
        contributions = []
        for i in range(X.shape[1]):
            delta = max(abs(float(X[0, i])) * 0.05, 0.01)
            plus, minus = X.copy(), X.copy()
            plus[0, i] += delta
            minus[0, i] -= delta
            p_plus = float(classifier.predict_proba(plus)[0][1])
            p_minus = float(classifier.predict_proba(minus)[0][1])
            contributions.append((p_plus - p_minus) / 2.0)

    items = []
    for i, contribution in enumerate(contributions[:len(FEATURE_NAMES)]):
        items.append({
            'feature': FEATURE_NAMES[i],
            'value': round(float(X[0, i]), 3),
            'contribution': round(float(contribution), 4),
            'direction': '升高风险' if contribution > 0 else '降低风险',
        })
    ranked = sorted(items, key=lambda it: abs(it['contribution']), reverse=True)

    global_importance = []
    importance = getattr(classifier, 'feature_importances_', None)
    if importance is not None:
        pairs = sorted(
            ((FEATURE_NAMES[i], round(float(v), 4))
             for i, v in enumerate(importance[:len(FEATURE_NAMES)])),
            key=lambda p: p[1], reverse=True,
        )
        global_importance = [
            {'feature': name, 'importance': value}
            for name, value in pairs[:top_n] if value > 0
        ]

    return {
        'status': 'success',
        'method': method,
        'method_note': (
            'TreeExplainer SHAP 值（可加贡献分解）'
            if method == 'shap_tree_explainer' else
            '未安装 shap，使用局部扰动敏感度近似；仅反映概率对该特征的局部敏感方向，'
            '不是严格 SHAP 贡献，数值不可跨特征相加'
        ),
        'base_probability': base_prob,
        'top_features': ranked[:top_n],
        'all_features': ranked,
        'global_importance': global_importance,
        'window': [round(float(v), 1) for v in past],
    }


# ============================================================
# 数据访问：全部按 user 隔离，状态来自数据库
# ============================================================
def get_glucose_values(user, limit=WINDOW_SIZE):
    """按时间升序返回该用户最近 limit 条采样值。"""
    from diagnosis.models import GlucoseSample
    rows = (GlucoseSample.objects.filter(user=user)
            .order_by('-created_at', '-id')[:limit]
            .values_list('value', flat=True))
    return list(rows)[::-1]


def get_glucose_history(user):
    from diagnosis.models import GlucoseSample
    samples = list(
        GlucoseSample.objects.filter(user=user)
        .order_by('created_at', 'id')
        .values('value', 'created_at')[:MAX_GLUCOSE_SAMPLES]
    )
    return {
        'glucose': [s['value'] for s in samples],
        'time': [s['created_at'].isoformat() for s in samples],
        'count': len(samples),
        'last_input_at': samples[-1]['created_at'].isoformat() if samples else None,
    }


def get_last_input_timestamp(user):
    """最后一次录入的时间戳；用于 5 分钟输入节流，无需进程内状态。"""
    from diagnosis.models import GlucoseSample
    sample = (GlucoseSample.objects.filter(user=user)
              .order_by('-created_at', '-id').first())
    return sample.created_at.timestamp() if sample else 0.0


def get_alarm_state(user):
    """从记录表推导 (上一次风险, 上次 HIGH 时间)，用于状态型 + 时间型告警冷却。

    这样冷却状态天然按用户隔离、重启不丢、多 worker 共享，
    替代 FastAPI 原型里的模块级 last_risk_state / last_alarm_time。
    「上一次风险」取倒数第二条记录：最新一条是本次录入刚生成的，
    用倒数第二条才能判断是否"首次进入 HIGH"。
    """
    from diagnosis.models import GlucoseRecord
    recent = list(GlucoseRecord.objects.filter(user=user)
                  .order_by('-record_date', '-id')[:2]
                  .values_list('risk_level', flat=True))
    last_risk = recent[1] if len(recent) > 1 else 'LOW'
    last_high = (GlucoseRecord.objects.filter(user=user, risk_level='HIGH')
                 .order_by('-record_date', '-id').first())
    last_alarm_ts = last_high.record_date.timestamp() if last_high else 0.0
    return last_risk, last_alarm_ts


def save_glucose_sample(user, value):
    """一次录入 = 一个 GlucoseSample + 一条 GlucoseRecord。

    采样点用于构造预测特征；记录表保存档案（够 6 条时回填预测结果）。
    这是 Django 与 FastAPI 唯一的写入入口。
    """
    from django.db import transaction
    from diagnosis.models import GlucoseSample, GlucoseRecord
    # 采样点写入、旧点清理、档案记录三步必须同成败：
    # 只写一半会让输入序列与记录表不一致（例如记录已生成但对应采样点已被裁掉）。
    with transaction.atomic():
        GlucoseSample.objects.create(user=user, value=value)

        stale_ids = list(
            GlucoseSample.objects.filter(user=user)
            .order_by('-created_at', '-id')
            .values_list('id', flat=True)[MAX_GLUCOSE_SAMPLES:]
        )
        if stale_ids:
            GlucoseSample.objects.filter(id__in=stale_ids).delete()

        values = get_glucose_values(user, WINDOW_SIZE)
        pred = analyze_glucose(values)
        record = GlucoseRecord(
            user=user,
            glucose=value,
            risk_level='PENDING' if pred.get('status') != 'success' else pred['risk'],
            notes='由共享业务主干自动生成',
        )
        if pred.get('status') == 'success':
            record.predicted_min = pred['predicted_min']
            record.probability = pred['probability']
            record.suggestion = pred['suggestion']
        record.save()

    # 预警落库与邮件必须在事务之外：外部 IO 失败不能回滚已提交的血糖数据

    # HIGH 预警落库 + 邮件触达；预警失败不影响录入主流程
    try:
        maybe_alert_glucose_high(user, record)
    except Exception:
        pass

    history = get_glucose_history(user)
    return {
        'status': 'success',
        'message': '输入成功',
        'current': value,
        'count': history['count'],
        'record_id': record.id,
        'prediction': pred if pred.get('status') == 'success' else None,
        'last_input_at': history['last_input_at'],
    }


def clear_glucose_samples(user):
    """清空输入序列；已生成的记录作为档案保留（与 Django 侧语义一致）。"""
    from diagnosis.models import GlucoseSample
    deleted, _ = GlucoseSample.objects.filter(user=user).delete()
    return deleted


def get_dashboard_counts(user):
    """首页统计卡：全部来自记录表。"""
    from diagnosis.models import DiagnosisRecord, GlucoseRecord
    return {
        'af_count': DiagnosisRecord.objects.filter(user=user).count(),
        'glucose_count': GlucoseRecord.objects.filter(user=user).count(),
        'warning_count': (
            DiagnosisRecord.objects.filter(user=user, ai_prediction='AF').count()
            + GlucoseRecord.objects.filter(user=user, risk_level='HIGH').count()
        ),
    }


# ============================================================
# 登录限流（Django 页面 / FastAPI 共用，状态存数据库）
# ============================================================
def login_identifier(username, ip):
    return f"{(username or '').strip().lower()}|{ip or 'unknown'}"


def login_throttle_status(identifier):
    """返回 (是否锁定, 还需等待秒数)。

    统计窗口内的连续失败次数；成功后清零。达到阈值后锁定 LOCK_SECONDS。
    """
    from django.conf import settings
    from django.utils import timezone as tz
    from datetime import timedelta
    from diagnosis.models import LoginAttempt

    window = getattr(settings, 'LOGIN_FAILURE_WINDOW', 300)
    max_fail = getattr(settings, 'LOGIN_MAX_FAILURES', 5)
    lock_seconds = getattr(settings, 'LOGIN_LOCK_SECONDS', 300)
    cutoff = tz.now() - timedelta(seconds=window)

    rows = list(
        LoginAttempt.objects.filter(identifier=identifier, created_at__gte=cutoff)
        .order_by('-created_at', '-id')
        .values_list('success', 'created_at')
    )
    consecutive = 0
    for ok, _ts in rows:
        if ok:
            break
        consecutive += 1
    if consecutive < max_fail or not rows:
        return False, 0

    elapsed = (tz.now() - rows[0][1]).total_seconds()
    if elapsed < lock_seconds:
        return True, int(lock_seconds - elapsed)
    return False, 0


def record_login_attempt(username, ip, success):
    """记录一次登录尝试；成功时清空该 identifier 的失败历史。"""
    from django.utils import timezone as tz
    from datetime import timedelta
    from diagnosis.models import LoginAttempt

    identifier = login_identifier(username, ip)
    LoginAttempt.objects.create(
        identifier=identifier,
        ip=ip or '',
        username=username or '',
        success=bool(success),
    )
    if success:
        LoginAttempt.objects.filter(identifier=identifier).delete()
    # 审计数据只保留 7 天，避免表无限增长
    LoginAttempt.objects.filter(
        created_at__lt=tz.now() - timedelta(days=7)
    ).delete()
    return identifier


# ============================================================
# 注册：两个后端共用的用户创建 + 轻量防刷
# ============================================================
def validate_registration(username, password, password_confirm=None):
    """返回 (错误列表, 规范化用户名)。不发通知、不写库，两个后端共用。"""
    from django.contrib.auth.models import User
    from django.contrib.auth.password_validation import validate_password
    from django.core.exceptions import ValidationError

    name = (username or '').strip()
    errors = []
    if not name:
        errors.append('用户名不能为空')
    elif len(name) > 150 or not all(c.isprintable() for c in name):
        errors.append('用户名长度或字符不合法')
    elif User.objects.filter(username__iexact=name).exists():
        errors.append('该用户名已被注册')
    if not password:
        errors.append('密码不能为空')
    if password_confirm is not None and password != password_confirm:
        errors.append('两次输入的密码不一致')
    if password and not errors:
        try:
            # 传入未保存的 User 实例，让 UserAttributeSimilarityValidator 生效
            validate_password(password, user=User(username=name))
        except ValidationError as exc:
            errors.extend(exc.messages)
    return errors, name


def registration_allowed(ip, limit=10, window=3600):
    """同一 IP 一小时内最多注册 limit 个账号，防批量刷号。"""
    from django.utils import timezone as tz
    from datetime import timedelta
    from diagnosis.models import LoginAttempt
    cutoff = tz.now() - timedelta(seconds=window)
    return LoginAttempt.objects.filter(
        identifier=f'register|{ip or "unknown"}', created_at__gte=cutoff
    ).count() < limit


def create_user(username, password):
    """创建普通用户（绝不接受前端传入的 is_staff / is_superuser）。"""
    from django.contrib.auth.models import User
    return User.objects.create_user(username=username, password=password)


def record_registration(ip, username):
    from diagnosis.models import LoginAttempt
    LoginAttempt.objects.create(
        identifier=f'register|{ip or "unknown"}',
        ip=ip or '', username=username, success=True,
    )


# ============================================================
# 预警触达：Alert 落库 + 邮件推送 + 免打扰（状态全部在数据库）
# ============================================================
def alert_cooldown_seconds():
    """与 FastAPI 告警冷却同一环境变量，默认 30 分钟。"""
    return int(os.environ.get('GLUCOSE_ALARM_COOLDOWN', 30 * 60))


def get_alert_settings(user):
    """取用户预警设置；不存在则返回未设置（无 DND、邮件关闭）的惰性对象。"""
    from diagnosis.models import AlertSettings
    settings = AlertSettings.objects.filter(user=user).first()
    if settings is None:
        settings = AlertSettings(user=user)
    return settings


def unread_alert_count(user):
    from diagnosis.models import Alert
    return Alert.objects.filter(user=user, is_read=False).count()


_CONSOLE_BACKEND_WARNED = False


def _warn_console_backend_once(backend):
    """console backend 只在首次触达时 warning 一次，避免每条预警都刷日志。"""
    global _CONSOLE_BACKEND_WARNED
    if not _CONSOLE_BACKEND_WARNED:
        _CONSOLE_BACKEND_WARNED = True
        logger.warning(
            'EMAIL_BACKEND 当前为 %s（只把邮件打印到服务日志，不会真实投递）；'
            '预警邮件将记录为未发送（email_note=disabled_console_backend）。',
            backend,
        )


def _send_alert_email(user, title, message, settings, force=False):
    """按用户设置发送预警邮件；返回 (是否已发, 备注)。

    邮件开关默认关闭；免打扰时段内跳过。SMTP 由 Django settings 配置，
    未配置时使用 console backend（开发环境打印到服务日志）。

    force=True 时穿透免打扰（高风险告警），但**不**绕过 email_enabled 与
    EMAIL_BACKEND：免打扰只是「别打扰」，不能变成「不发」。
    """
    if not settings.email_enabled:
        return False, 'disabled'
    if not force and settings.in_dnd():
        return False, 'dnd'
    # console backend 没有任何真实投递，绝不能把 email_sent 记成 True（假成功）
    from django.conf import settings as dj_settings
    backend = str(getattr(dj_settings, 'EMAIL_BACKEND', '') or '')
    if 'console' in backend.lower():
        _warn_console_backend_once(backend)
        return False, 'disabled_console_backend'
    if not user.email:
        # 空收件人时 send_mail 返回 0 且不抛错，绝不能记成已发送（假成功）
        return False, 'no_email'
    try:
        from django.core.mail import send_mail
        send_mail(
            subject=f'[溯光守律预警] {title}',
            message=message,
            from_email=None,  # 使用 DEFAULT_FROM_EMAIL
            recipient_list=[user.email],
            fail_silently=False,
        )
        return True, 'sent'
    except Exception:
        return False, 'failed'


def create_alert(user, category, title, message, force=False):
    """创建一条预警：入库（审计 + 预警中心），并按设置尝试邮件触达。

    冷却去重由调用方决定（见 maybe_alert_*）；本函数只做"记录 + 触达"，
    不做去重，便于测试和审计口径清晰。
    """
    from diagnosis.models import Alert
    settings = get_alert_settings(user)
    email_sent, email_note = _send_alert_email(user, title, message, settings,
                                              force=force)
    return Alert.objects.create(
        user=user, category=category, level='HIGH',
        title=title, message=message,
        email_sent=email_sent, email_note=email_note,
    )


def _last_alert_ts(user, category):
    from diagnosis.models import Alert
    last = (Alert.objects.filter(user=user, category=category)
            .order_by('-created_at', '-id').first())
    return last.created_at.timestamp() if last else 0.0


def maybe_alert_glucose_high(user, record):
    """血糖记录为 HIGH 时按需生成预警（冷却去重基于 Alert 表）。"""
    if record.risk_level != 'HIGH':
        return None
    import time as _time
    if _time.time() - _last_alert_ts(user, 'glucose') < alert_cooldown_seconds():
        return None
    return create_alert(
        user, 'glucose',
        '低血糖高风险预警',
        f'检测到高风险低血糖趋势：当前 {record.glucose} mg/dL，'
        f'预测最低 {record.predicted_min} mg/dL。'
        f'建议立即补充碳水化合物，15 分钟后复测；'
        f'如出现意识模糊请立即拨打急救电话。',
    )


def maybe_alert_af_positive(user, record):
    """房颤检测为阳性时按需生成预警（10 分钟去重，避免重复上传刷屏）。"""
    # 合成数据训练的权重不具备临床意义：不落预警、不发邮件、不打扰用户
    if af_model_is_synthetic():
        return None
    if record.ai_prediction != 'AF':
        return None
    import time as _time
    if _time.time() - _last_alert_ts(user, 'af') < 10 * 60:
        return None
    return create_alert(
        user, 'af',
        '房颤风险预警',
        f'本次房颤风险评估概率 {record.probability_percent}%。'
        f'建议尽快就医进行心电图复核。',
    )


def mark_alerts_read(user, alert_id=None):
    """标记预警已读；alert_id 为空则全部标记。返回更新条数。"""
    from django.utils import timezone as tz
    from diagnosis.models import Alert
    qs = Alert.objects.filter(user=user, is_read=False)
    if alert_id:
        qs = qs.filter(id=alert_id)
    return qs.update(is_read=True, read_at=tz.now())
