/* ==========================================================================
   后端对接层（零侵入）
   - 依赖 server.mjs 的同源代理：/api/* -> FastAPI :8000，/django/* -> Django :8001
   - 未登录时保留内置空态；登录后用真实接口覆盖 data.js 的全局对象并重绘
   - 拦截登录 / 反馈表单，写入真实后端；其余本机交互保持可用
   ========================================================================== */
(function () {
  'use strict';

  const FAST = '/api';
  const DJ = '/django';
  const status = { connected: false, user: null, reason: '' };
  /* 本标签页身份 vs 服务端会话的对照状态；每次 hydrate 刷新，供状态条与外部读取 */
  let mismatchNotified = '';

  function cookie(name) {
    const parts = document.cookie.split(';').map((s) => s.trim());
    for (const part of parts) {
      if (part.startsWith(name + '=')) {
        return decodeURIComponent(part.slice(name.length + 1));
      }
    }
    return '';
  }

  async function request(base, pathname, opts) {
    const options = opts || {};
    const headers = Object.assign({}, options.headers);
    const init = {
      method: options.method || 'GET',
      credentials: 'include',
      headers,
      redirect: 'manual',
    };
    if (options.body !== undefined) {
      headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(options.body);
    }
    if (init.method !== 'GET' && init.method !== 'HEAD') {
      headers['X-Requested-With'] = 'XMLHttpRequest';
    }
    let response;
    try {
      response = await fetch(base + pathname, init);
    } catch (err) {
      return { ok: false, status: 0, data: { message: '后端不可达' } };
    }
    const type = response.headers.get('content-type') || '';
    let data;
    if (type.indexOf('json') >= 0) {
      data = await response.json().catch(() => null);
    } else {
      data = await response.text().catch(() => null);
    }
    return { ok: response.ok, status: response.status, data };
  }

  async function ensureCsrf() {
    const existing = cookie('csrftoken');
    if (existing) return existing;
    await request(DJ, '/login/');
    return cookie('csrftoken');
  }

  async function djangoWrite(pathname, body) {
    const token = await ensureCsrf();
    const headers = token ? { 'X-CSRFToken': token } : {};
    return request(DJ, pathname, { method: 'POST', headers, body });
  }

  const API = {
    status,
    /* { role, user, serverUser, mismatch }：本标签页身份（sessionStorage）与服务端当前会话 */
    tabIdentity: { role: null, user: null, serverUser: null, mismatch: false },
    me: () => request(FAST, '/auth/me'),
    login: (username, password) =>
      request(FAST, '/auth/login', { method: 'POST', body: { username, password } }),
    register: (username, password, passwordConfirm) =>
      request(FAST, '/auth/register', {
        method: 'POST',
        body: { username, password, password_confirm: passwordConfirm },
      }),
    logout: () => request(FAST, '/auth/logout', { method: 'POST', body: {} }),
    history: () => request(FAST, '/glucose_history'),
    predict: () => request(FAST, '/predict'),
    explain: () => request(FAST, '/explain'),
    input: (value) =>
      request(FAST, '/input_glucose', { method: 'POST', body: { glucose: Number(value) } }),
    reset: () => request(FAST, '/reset', { method: 'POST', body: {} }),
    combined: () => request(DJ, '/api/combined/risk/'),
    orgOverview: () => request(DJ, '/api/org/overview/'),
    feedbackList: () => request(DJ, '/api/feedback/'),
    feedbackCreate: (kind, content) =>
      djangoWrite('/api/feedback/', { kind, content }),
    afPredict: (signal) => djangoWrite('/api/af/predict/', { signal }),
    exportUrl: DJ + '/api/records/export/',
    isConnected: () => status.connected,
    hydrate,
    connect,
  };
  window.LumenAPI = API;
  if (typeof clearRole === 'function') window.LumenClearRole = clearRole;

  /* -------------------------------------------------------------- 状态条 */
  function banner() {
    let node = document.getElementById('lumen-bridge-status');
    if (!node) {
      node = document.createElement('button');
      node.id = 'lumen-bridge-status';
      node.type = 'button';
      node.className = 'bridge-chip';
      const dot = document.createElement('span');
      dot.className = 'bridge-chip__dot';
      const label = document.createElement('span');
      label.className = 'bridge-chip__label';
      node.appendChild(dot);
      node.appendChild(label);
      node.addEventListener('click', () => {
        if (status.connected) hydrate();
        else if (typeof navigate === 'function') navigate('login');
      });
      const topbar = document.querySelector('.topbar');
      const anchor = document.getElementById('topbar-date');
      if (topbar) topbar.insertBefore(node, anchor);
      else document.body.insertBefore(node, document.body.firstChild);
    }
    const label = node.querySelector('.bridge-chip__label');
    const tab = API.tabIdentity || {};
    const mismatched = !!(status.connected && tab.mismatch);
    const roleText = (typeof ROLE_LABELS !== 'undefined' && ROLE_LABELS[tab.role]) || tab.role || '';
    const chipText = mismatched
      ? '本标签页身份：' + roleText + ' · 服务端会话：' + tab.serverUser
      : (status.connected ? '已连接 · ' + status.user : '未登录 · 点击登录');
    if (label) label.textContent = chipText;
    node.dataset.state = status.connected ? 'on' : 'off';
    /* 窄屏（<=1180px）标签文字被隐藏，用 aria-label 保证名称仍可被读屏读出 */
    node.setAttribute('aria-label', chipText + (status.connected ? '，点击刷新真实数据' : '，点击前往登录'));
    node.title = mismatched
      ? '本标签页身份：' + roleText + (tab.user ? '（' + tab.user + '）' : '') +
        ' · 服务端会话：' + tab.serverUser + '；本页保持标签页身份，不会静默切换账号'
      : (status.connected ? '点击刷新真实数据' : (status.reason || '未连接后端'));
  }

  function notify(message, type) {
    if (typeof window.toast === 'function') window.toast(message, type || 'info');
    else console.log('[LUMEN]', message);
  }

  /* --------------------------------------------------------- 数据注入 */
  function hhmm(value) {
    if (!value) return '';
    const d = new Date(value);
    if (isNaN(d.getTime())) return String(value).slice(11, 16) || String(value);
    return String(d.getHours()).padStart(2, '0') + ':' +
           String(d.getMinutes()).padStart(2, '0');
  }

  const levelText = (v) =>
    ({ HIGH: '高风险', MEDIUM: '中风险', LOW: '低风险', PENDING: '待评估' }[v] || v || '待评估');

  function applyHistory(data) {
    if (!data || !Array.isArray(data.glucose)) return;
    const values = data.glucose.slice(-6);
    const times = Array.isArray(data.time) ? data.time.slice(-6) : [];
    const rows = values
      .map((v, i) => ({ t: hhmm(times[i]) || String(i), v: Number(v) }))
      .filter((x) => Number.isFinite(x.v));
    // 后端没有记录时保持 data.js 的空窗口（[]），不写入占位采样点
    GLUCOSE.window6 = rows.slice(-6);
  }

  function applyPrediction(data) {
    if (!data) return;
    GLUCOSE.prediction.pending = data.status !== 'success';
    GLUCOSE.prediction.note = data.message || '';
    if (data.status !== 'success') {
      // 数据不足（waiting）时回到 data.js 的空态结构，不写入会误导的数值
      GLUCOSE.prediction.min = null;
      GLUCOSE.prediction.probability = null;
      GLUCOSE.prediction.level = 'INFO';
      GLUCOSE.prediction.slope = null;
      GLUCOSE.prediction.pending = true;
      return;
    }
    GLUCOSE.prediction.min = data.predicted_min;
    GLUCOSE.prediction.probability = data.probability;
    GLUCOSE.prediction.level = data.risk;
    GLUCOSE.prediction.slope = data.slope;
    GLUCOSE.prediction.curveNote = data.prediction_curve_note || data.curve_note ||
      '示意线性插值，非实测时序预测';
  }

  function applyExplain(data) {
    if (!data) return;
    SHAP.method = data.method || SHAP.method;
    SHAP.methodLabel = data.method === 'shap_tree_explainer'
      ? 'SHAP TreeExplainer' : '局部扰动敏感度（降级口径）';
    if (data.method_note) SHAP.note = data.method_note;
    const items = data.top_features || data.features || data.items || [];
    if (Array.isArray(items) && items.length) {
      SHAP.features = items.slice(0, 6).map((it) => ({
        name: it.feature || it.name || '特征',
        value: Math.abs(Number(it.contribution || it.value || 0)),
        dir: Number(it.contribution || it.value || 0) > 0 ? 'pos' : 'neg',
      }));
    }
  }

  function applyCombined(data) {
    if (!data) return;
    if (data.combined_level) COMBINED_RISK.level = data.combined_level;
    COMBINED_RISK.label = levelText(COMBINED_RISK.level);
    COMBINED_RISK.updated = hhmm(data.glucose_last_at || data.af_last_at) || COMBINED_RISK.updated;
    if (data.af_probability !== null && data.af_probability !== undefined) {
      COMBINED_RISK.af.value = (data.af_probability * 100).toFixed(2) + '%';
      COMBINED_RISK.af.state = data.af_probability > 0.5 ? 'HIGH' : 'LOW';
    }
    if (data.glucose_value !== null && data.glucose_value !== undefined) {
      COMBINED_RISK.glucose.value = data.glucose_value + ' mg/dL';
      COMBINED_RISK.glucose.note = '风险等级 ' + (data.glucose_risk || '待评估') +
        ' · HIGH 记录 ' + (data.high_episode_count || 0) +
        ' 条 · 告警事件 ' + (data.alarm_event_count || 0) + ' 条';
      COMBINED_RISK.glucose.state = data.glucose_risk || 'LOW';
    }
    if (data.note) COMBINED_RISK.rule = data.note;
  }

  function applyFeedback(data) {
    if (!data || !Array.isArray(data.items)) return;
    FEEDBACK.length = 0;
    data.items.forEach((it) => {
      FEEDBACK.push({
        id: 'FB-' + it.id,
        date: hhmm(it.created_at) || '',
        target: it.kind || '随访记录',
        status: '已记录',
        note: it.content || '',
        by: status.user || '本人',
      });
    });
  }

  /* 机构端：把后端「全部个人账户」注入居民名单与预警，并刷新统计 */
  function roleIsInstitution() {
    if (typeof isInstitution === 'function') return isInstitution();
    try { return localStorage.getItem('lumen-role') === 'institution'; } catch (e) { return false; }
  }

  window.LumenApplyOrgOverview = function (data) { return applyOrgOverview(data); };

  function applyOrgOverview(data) {
    if (!data || !Array.isArray(data.residents)) return false;
    const alertRows = Array.isArray(data.alerts) ? data.alerts : [];
    const pendingByResident = {};
    alertRows.forEach((a) => {
      if (a && a.state === '待处理') {
        pendingByResident[a.resident_id] = (pendingByResident[a.resident_id] || 0) + 1;
      }
    });
    RESIDENTS.length = 0;
    data.residents.forEach((r) => {
      const hasValue = r.glucose !== null && r.glucose !== undefined;
      const value = hasValue ? String(r.glucose) : '';
      RESIDENTS.push({
        id: r.id,
        name: r.username || '未命名账户',
        account: r.username || '',
        age: '—',
        sex: '—',
        level: r.level || 'PENDING',
        glucose: value || '—',
        af: (r.af === null || r.af === undefined) ? '—' : Number(r.af).toFixed(2) + '%',
        last: r.updated || '—',
        status: r.status || '未归属',
        org: r.org || '—',
        phone: '—',
        authorizedAt: '',
        alarmCount: pendingByResident[r.id] || 0,
        followup: '待随访',
        tags: (r.predicted_min === null || r.predicted_min === undefined) ? [] : ['预测最低 ' + r.predicted_min],
        active7: !!r.updated,
        glucoseSeries: value ? [Number(value)] : [],
        note: '该行来自服务端账户数据（只读）。',
      });
    });
    WEEKLY_ALARMS.length = 0;
    alertRows.forEach((a) => {
      WEEKLY_ALARMS.push({
        id: a.id, time: a.time, level: a.level, source: a.source,
        title: a.title, state: a.state, residentId: a.resident_id,
      });
    });
    RESIDENT_FOLLOWUPS.length = 0;
    if (roleIsInstitution()) {
      ALARMS.length = 0;
      alertRows.forEach((a) => {
        ALARMS.push({ id: a.id, time: a.time, level: a.level, source: a.source, title: a.title, state: a.state });
      });
    }
    syncResidentViews();
    if (data.stats && USER_OVERVIEW.stats) {
      if (USER_OVERVIEW.stats[3]) USER_OVERVIEW.stats[3].value = String(data.stats.coverage === undefined ? 0 : data.stats.coverage);
    }
    return true;
  }

  async function hydrate() {
    const me = await API.me();
    if (!me.ok || !me.data || !me.data.user) {
      status.connected = false;
      status.user = null;
      status.reason = '未登录后端账号';
      API.tabIdentity.serverUser = null;
      API.tabIdentity.mismatch = false;
      // 退出登录后回到未登录身份，避免侧栏残留上一个账号的名字
      CURRENT_USER.name = '未登录';
      CURRENT_USER.initials = '未';
      if (typeof window.paintIdentity === 'function') window.paintIdentity();
      banner();
      return false;
    }
    status.connected = true;
    status.user = me.data.user.username || me.data.user;
    const backendUser = me.data.user;
    const serverRole = (backendUser && (backendUser.is_staff || backendUser.is_superuser))
      ? 'institution' : 'personal';
    // 本标签页身份（sessionStorage）优先：同一浏览器另一标签页/账号登录不会翻转本页角色
    const tabRole = typeof getTabRole === 'function' ? getTabRole() : null;
    const tabUser = typeof getTabUser === 'function' ? getTabUser() : null;
    let legacyRole = null;
    try { legacyRole = localStorage.getItem('lumen-role'); } catch (e) { /* 隐私模式忽略 */ }
    const mismatch = typeof tabRoleMismatch === 'function'
      ? tabRoleMismatch(status.user)
      : !!(tabRole && tabUser && status.user && tabUser !== status.user);
    API.tabIdentity.role = tabRole || serverRole;
    API.tabIdentity.user = tabUser;
    API.tabIdentity.serverUser = status.user;
    API.tabIdentity.mismatch = mismatch;
    if (tabRole) {
      // 有标签页身份：无条件沿用本页角色（不被 is_staff 翻转），刷新后仍是同一个身份
      if (applyRole(tabRole, true, tabUser || status.user) && typeof window.refreshRoleShell === 'function') {
        window.refreshRoleShell();
      }
      if (mismatch && mismatchNotified !== tabUser) {
        mismatchNotified = tabUser;
        if (typeof window.toast === 'function') {
          const label = (typeof ROLE_LABELS !== 'undefined' && ROLE_LABELS[tabRole]) || tabRole;
          window.toast('本标签页身份 ' + label + '（' + tabUser + '），服务端会话为 ' + status.user);
        }
      }
    } else {
      // 没有标签页身份（首次打开 / 新标签页）：按服务端默认端推角色，并固化到本标签页
      if (applyRole(serverRole, true, status.user) && typeof window.refreshRoleShell === 'function') {
        window.refreshRoleShell();
      }
      if (legacyRole && legacyRole !== serverRole && typeof window.toast === 'function') {
        window.toast('已切换到当前登录账号 ' + status.user);
      }
    }
    CURRENT_USER.name = status.user;
    CURRENT_USER.initials = nameInitial(status.user);
    if (typeof window.paintIdentity === 'function') window.paintIdentity();

    const results = await Promise.all([
      API.history(), API.predict(), API.explain(), API.combined(), API.feedbackList(),
    ]);
    // 404 / 未登录时各接口返回 {ok:false}，此时保持 data.js 的空态，不写死演示值
    const pick = (r) => (r && r.ok && r.data ? r.data : null);
    applyHistory(pick(results[0]));
    applyPrediction(pick(results[1]));
    applyExplain(pick(results[2]));
    applyCombined(pick(results[3]));
    applyFeedback(pick(results[4]));
    // 机构角色：拉取服务端全部个人账户，注入名单/预警后再重绘
    if (roleIsInstitution()) {
      const orgData = await API.orgOverview();
      applyOrgOverview(pick(orgData));
    }
    banner();
    if (typeof renderView === 'function') renderView();
    return true;
  }

  async function connect() { return hydrate(); }

  /* ------------------------------------------------- 表单拦截（capture） */
  document.addEventListener('submit', async (event) => {
    const form = event.target;

    if (form.id === 'auth-form') {
      event.preventDefault();
      event.stopImmediatePropagation();
      const name = form.querySelector('#auth-name');
      const pwd = form.querySelector('#auth-pwd');
      const pwd2 = form.querySelector('#auth-pwd2');
      const agree = form.querySelector('#auth-agree');
      const isRegister = form.dataset.mode === 'register';
      if (!name.value.trim() || pwd.value.length < 8) {
        notify('请填写账号与至少 8 位密码', 'error');
        return;
      }
      if (agree && !agree.checked) {
        notify('请先阅读并同意数据处理说明', 'error');
        return;
      }
      if (isRegister && pwd2 && pwd2.value !== pwd.value) {
        notify('两次密码不一致', 'error');
        return;
      }
      const roleInput = document.querySelector('input[name="auth-role"]:checked');
      const selectedRole = roleInput && roleInput.value === 'institution' ? 'institution' : 'personal';
      const result = isRegister
        ? await API.register(name.value.trim(), pwd.value, pwd2 ? pwd2.value : pwd.value)
        : await API.login(name.value.trim(), pwd.value);
      if (!result.ok && [0, 502, 503, 504].includes(result.status)) {
        // 后端不可达时保留原型演示登录，仅按所选角色进入对应端
        if (typeof setTabRole === 'function') setTabRole(selectedRole, name.value.trim());
        applyRole(selectedRole, true, name.value.trim());
        CURRENT_USER.name = name.value.trim();
        CURRENT_USER.initials = nameInitial(name.value.trim());
        state.view = homeView();
        history.replaceState(null, '', '#/' + state.view);
        if (typeof render === 'function') render();
        notify(`后端不可达，已以${CURRENT_USER.role}进入界面`);
        return;
      }
      if (!result.ok) {
        notify('后端返回：' +
          ((result.data && (result.data.detail || result.data.message)) || result.status), 'error');
        return;
      }
      const loginUsername =
        (result.data && result.data.user && result.data.user.username) ||
        (result.data && result.data.username) ||
        name.value.trim();
      if (typeof setTabRole === 'function') setTabRole(selectedRole, loginUsername);
      applyRole(selectedRole, true, loginUsername);
      await hydrate();
      state.view = homeView();
      history.replaceState(null, '', '#/' + state.view);
      notify(`已连接后端 · ${status.user} · ${CURRENT_USER.role}`);
      if (typeof render === 'function') render();
      return;
    }

  }, true);

  window.addEventListener('load', () => {
    banner();
    hydrate();
  });
})();
