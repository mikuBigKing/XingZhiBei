/* ==========================================================================
   应用运行时 / hash 路由 · 交互 · 状态 · 无障碍
   纯静态、无构建、无 CDN、无外部状态存储（业务状态一律来自接口/内存演示）
   ========================================================================== */

const state = {
  theme: 'light',
  view: 'dashboard',
  alertFilter: 'ALL',
  archiveFilter: 'ALL',
  userFilter: 'ALL',
  adviceLevel: null,
  range: '7',
  degraded: false,
  wave: 'af',
  navOpen: false,
  firstLoad: true,
};

const el = (id) => document.getElementById(id);
let renderToken = 0;

const VIEW_META = {
  dashboard: { title: '工作台', group: '用户端' },
  af: { title: '房颤智能检测', group: '用户端' },
  glucose: { title: '低血糖风险预测', group: '用户端' },
  alerts: { title: '智能预警与干预', group: '用户端' },
  archive: { title: '健康档案', group: '用户端' },
  trends: { title: '趋势可视化', group: '用户端' },
  explain: { title: '可解释 AI 分析', group: '用户端' },
  feedback: { title: '反馈与随访', group: '用户端' },
  userdata: { title: '数据总览', group: '机构端' },
  residents: { title: '居民管理', group: '机构端' },
  institution: { title: '机构端后台', group: '机构端' },
  system: { title: '模型与合规', group: '机构端' },
  design: { title: '设计系统', group: '机构端' },
  login: { title: '登录', group: '账号' },
  register: { title: '注册', group: '账号' },
};

/* 同一路由在个人端 / 机构端显示不同标题 */
function metaFor(id) {
  const m = VIEW_META[id];
  if (!m) return m;
  if (isInstitution()) {
    if (id === 'feedback') return { title: '随访管理', group: '机构端' };
    if (id === 'trends' || id === 'explain') return { title: m.title, group: '机构端' };
  }
  return m;
}

/* ---------------------------------------------------------------- 导航结构 */
/* 角色可见范围：个人用户只看用户端，机构用户只看机构端；随访/趋势/解释为两端共用，预警与干预仅为用户端合并页 */
const USER_VIEWS = ['dashboard', 'af', 'glucose', 'alerts', 'archive', 'trends', 'explain', 'feedback'];
const INSTITUTION_VIEWS = ['userdata', 'residents', 'feedback', 'trends', 'explain', 'design', 'institution', 'system'];

function canAccess(id) {
  if (id === 'login' || id === 'register') return true;
  if (!VIEW_META[id]) return false;
  return isInstitution() ? INSTITUTION_VIEWS.includes(id) : USER_VIEWS.includes(id);
}
function homeView() {
  return isInstitution() ? 'userdata' : 'dashboard';
}
function navGroups() {
  const label = isInstitution() ? '机构端' : '用户端';
  return NAV.filter((g) => g.label === label);
}
function navItems() {
  return navGroups().flatMap((g) => g.items.map((i) => ({ ...i, group: g.label })));
}
function navBadge(i) {
  if (i.id !== 'alerts') return '';
  const list = (typeof ALARMS !== 'undefined' && Array.isArray(ALARMS)) ? ALARMS : [];
  const pending = list.filter(function (x) { return x.state === '待处理'; }).length;
  return pending > 0 ? '<span class="nav-count nav-count--alert">' + pending + '</span>' : '';
}

function navHtml() {
  return navGroups().map((g) => `
    <div class="nav-group">
      <div class="nav-label">${g.label}</div>
      ${g.items.map((i) => `<a class="nav-link" href="#/${i.id}" ${state.view === i.id ? 'aria-current="page"' : ''}>
        ${I[i.icon](18)}<span>${i.label}</span>
        ${navBadge(i)}
      </a>`).join('')}
    </div>`).join('');
}

function chromeHtml() {
  return `
  <a class="skip-link" href="#view-root">跳转到主要内容</a>
  <div class="app-shell" id="app-shell">
    <aside class="app-sidebar" id="app-sidebar" aria-label="主导航">
      <div class="brand-lockup"><span class="brand-mark">${I.pulse(34)}</span>
        <div><div class="brand-name">${APP.name}</div><div class="brand-sub">${APP.nameEn}</div></div></div>
      <div class="sidebar-scroll" id="sidebar-nav"></div>
      <div class="sidebar-foot">
        ${lumenTrace(210, 22, 7)}
        <div class="role-card"><span class="avatar" id="user-avatar">${CURRENT_USER.initials}</span>
          <div class="role-card__text u-grow"><div class="role-card__name" id="user-name">${CURRENT_USER.name}</div><div class="role-card__role" id="user-role">${CURRENT_USER.role} · ${CURRENT_USER.org}</div></div>
          <button class="icon-btn icon-btn--sm" data-action="logout" title="退出登录" aria-label="退出登录">${I.logout(16)}</button>
        </div>
      </div>
    </aside>
    <div class="app-main">
      <header class="topbar">
        <button class="icon-btn menu-toggle" id="menu-toggle" aria-label="打开导航" aria-expanded="false">${I.menu(20)}</button>
        <nav class="crumbs" id="crumbs" aria-label="面包屑"></nav>
        <div class="topbar__spacer"></div>
        <button class="cmdk-trigger" data-action="cmdk" aria-label="打开快捷导航">${I.search(14)}<span>快速跳转</span><kbd>Ctrl K</kbd></button>
        <span class="topbar__meta" id="topbar-date">${I.clock(14)} ${todayISO()} · ${APP.timezone}</span>
        <button class="icon-btn" data-action="toggle-theme" id="theme-btn" aria-label="切换深浅主题" title="切换深浅主题"></button>
        <span class="avatar" id="topbar-avatar">${CURRENT_USER.initials}</span>
      </header>
      <main class="page" id="view-root" tabindex="-1"></main>
      <footer class="app-footer"><div class="app-footer__inner">
        <span class="disclaimer">${I.shield(14)} ${APP.disclaimer}</span>
        <span>${APP.name} · ${APP.version} · 单位 ${APP.unit} · ${APP.timezone}</span>
      </div></footer>
    </div>
  </div>
  <div id="auth-root"></div>
  <div class="backdrop" id="backdrop" data-open="false"></div>
  <aside class="drawer" id="drawer" role="dialog" aria-modal="true" aria-labelledby="drawer-title" aria-hidden="true"></aside>
  <div class="modal" id="modal" role="dialog" aria-modal="true" aria-label="快捷导航" aria-hidden="true"></div>
  <div class="toast-stack" id="toast-stack" aria-live="polite" aria-atomic="false"></div>`;
}

/* ---------------------------------------------------------------- 视图渲染 */
function viewHtml() {
  switch (state.view) {
    case 'dashboard': return V.dashboard();
    case 'af': return V.af();
    case 'glucose': return V.glucose();
    case 'alerts': return V.alerts(state.alertFilter || 'ALL', state.adviceLevel || null);
    case 'explain': return V.explain(state.degraded);
    case 'archive': return V.archive(state.archiveFilter);
    case 'trends': return V.trends(state.range);
    case 'feedback': return V.feedback();
    case 'userdata': case 'residents': return V.userdata(state.userFilter);
    case 'institution': return V.institution();
    case 'system': return V.system();
    case 'design': return V.design();
    case 'login': case 'register': return V.auth(state.view);
    default: return V.dashboard();
  }
}

function skeletonPage() {
  return `<div class="page-head"><div><div class="skeleton skeleton-line" style="width:120px"></div><div class="skeleton skeleton-line" style="width:260px;height:26px"></div><div class="skeleton skeleton-line" style="width:420px"></div></div></div>
  <div class="grid grid--7-5">${H.panel({ body: H.skeleton(6) })}${H.panel({ body: H.skeleton(4) })}</div>
  ${H.panel({ body: H.skeleton(5) })}`;
}

function render(opts = {}) {
  syncResidentViews();
  const isAuth = state.view === 'login' || state.view === 'register';
  document.body.classList.toggle('is-auth', isAuth);
  el('app-shell').setAttribute('aria-hidden', isAuth ? 'true' : 'false');
  el('auth-root').innerHTML = isAuth ? V.auth(state.view) : '';
  el('theme-btn').innerHTML = state.theme === 'light' ? I.moon(18) : I.sun(18);
  const meta = metaFor(state.view) || VIEW_META[state.view];
  document.title = `${meta.title} · ${APP.name}`;

  if (isAuth) {
    const wave = el('auth-wave');
    if (wave) wave.innerHTML = lumenTrace(520, 64, 20).replace('class="lumen-line"', 'style="width:100%;height:64px"');
    closeOverlays();
    return;
  }

  el('sidebar-nav').innerHTML = navHtml();
  el('crumbs').innerHTML = `<span>${meta.group}</span><span class="crumbs__sep">/</span><span class="crumbs__current">${meta.title}</span>`;
  el('app-sidebar').dataset.open = String(state.navOpen);
  paintIdentity();
  paintDate();

  const token = ++renderToken;
  const root = el('view-root');
  const withSkeleton = opts.skeleton || state.firstLoad;
  if (withSkeleton) {
    root.innerHTML = skeletonPage();
    setTimeout(() => {
      if (token !== renderToken) return;
      root.innerHTML = viewHtml();
      afterRender();
    }, state.firstLoad ? 320 : 200);
  } else {
    root.innerHTML = viewHtml();
    afterRender();
  }
  state.firstLoad = false;
  if (!opts.keepScroll) window.scrollTo({ top: 0, behavior: 'auto' });
}

function renderView() {
  const root = el('view-root');
  root.innerHTML = viewHtml();
  afterRender();
}

/* 身份与日期同步：登录后由 bridge 更新 CURRENT_USER，再回写顶栏与侧栏 */
/* 预警状态变化后重渲染侧栏角标（待处理计数） */
function refreshNav() { const nav = el('sidebar-nav'); if (nav) nav.innerHTML = navHtml(); }
window.refreshNav = refreshNav;

function paintIdentity() {
  const av = el('user-avatar');
  const nm = el('user-name');
  const rl = el('user-role');
  const tav = el('topbar-avatar');
  if (av) av.textContent = CURRENT_USER.initials;
  if (nm) nm.textContent = CURRENT_USER.name;
  if (rl) rl.textContent = `${CURRENT_USER.role} · ${CURRENT_USER.org}`;
  if (tav) {
    tav.textContent = CURRENT_USER.initials;
    tav.title = `${CURRENT_USER.name} · ${CURRENT_USER.role}`;
  }
}
function paintDate() {
  const t = el('topbar-date');
  if (t) t.innerHTML = `${I.clock(14)} ${todayISO()} · ${APP.timezone}`;
}
window.paintIdentity = paintIdentity;
/* 登录后若后端角色与本地不一致，重算可见导航并回到对应端首页 */
window.refreshRoleShell = function () {
  if (!canAccess(state.view)) {
    state.view = homeView();
    history.replaceState(null, '', `#/${state.view}`);
  }
  render();
};

function afterRender() {
  computeSwatches();
  updateAdviceMeter();
  reminderTick();
  const drop = el('af-drop');
  if (drop) drop.dataset.drag = 'false';
}

function navigate(id) {
  /* 旧入口归一：#/advice 已并入 #/alerts，data-go="advice" 也落到合并页 */
  if (id === 'advice') id = 'alerts';
  if (!(id === 'login' || id === 'register' || VIEW_META[id])) return;
  if (!canAccess(id)) {
    const home = homeView();
    toast(isInstitution() ? '机构端账号不展示个人端页面' : '个人账号没有机构端权限，已返回个人端', 'error');
    closeOverlays();
    state.navOpen = false;
    if (location.hash === `#/${home}`) { state.view = home; render(); }
    else location.hash = `#/${home}`;
    return;
  }
  closeOverlays();
  state.navOpen = false;
  if (location.hash === `#/${id}`) { state.view = id; render(); }
  else location.hash = `#/${id}`;
}

function parseHash() {
  let id = (location.hash || '').replace(/^#\/?/, '').split('?')[0];
  /* 旧书签 #/advice 无缝改成 #/alerts，不留死路由 */
  if (id === 'advice') {
    id = 'alerts';
    history.replaceState(null, '', '#/alerts');
  }
  if (VIEW_META[id] && !canAccess(id)) {
    state.view = homeView();
    history.replaceState(null, '', `#/${state.view}`);
    return;
  }
  state.view = VIEW_META[id] ? id : homeView();
}

/* ---------------------------------------------------------------- 主题 */
function toggleTheme() {
  state.theme = state.theme === 'light' ? 'dark' : 'light';
  document.documentElement.setAttribute('data-theme', state.theme);
  el('theme-btn').innerHTML = state.theme === 'light' ? I.moon(18) : I.sun(18);
  computeSwatches();
  toast(`已切换为${state.theme === 'light' ? '浅色' : '深色'}主题`);
}

/* ---------------------------------------------------------------- 对比度实时计算 */
function cssColor(token) {
  return getComputedStyle(document.documentElement).getPropertyValue(token).trim();
}
function channel(c) {
  const v = c / 255;
  return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
}
function luminance(hex) {
  let h = hex.replace('#', '').trim();
  if (h.length === 3) h = h.split('').map((x) => x + x).join('');
  const r = parseInt(h.slice(0, 2), 16), g = parseInt(h.slice(2, 4), 16), b = parseInt(h.slice(4, 6), 16);
  if ([r, g, b].some(Number.isNaN)) return 0;
  return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b);
}
function contrastRatio(a, b) {
  const l1 = luminance(a), l2 = luminance(b);
  return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
}
function computeSwatches() {
  document.querySelectorAll('#swatch-grid [data-fg-token]').forEach((node) => {
    const fg = cssColor(node.dataset.fgToken), bg = cssColor(node.dataset.bgToken);
    const r = contrastRatio(fg, bg);
    const pass = r >= 4.5;
    const out = node.querySelector('[data-contrast]');
    if (out) out.innerHTML = `<span style="color:${pass ? 'var(--risk-low)' : 'var(--risk-high)'}">${pass ? '✓' : '✕'}</span> ${r.toFixed(2)} : 1 · ${pass ? 'AA 通过' : '未达 AA'}`;
    const label = node.querySelector('[data-token-label]');
    if (label) label.textContent = `${node.dataset.labelToken} · ${cssColor(node.dataset.chipToken)}`;
  });
}

/* ---------------------------------------------------------------- 浮层 */
/* 页面滚动锁：抽屉/弹窗打开时锁住背景滚动，关闭后还原原位置（修复右侧栏滑动带动整页） */
let pageScrollY = 0;
function lockPageScroll() {
  if (document.body.dataset.scrollLocked === 'true') return;
  pageScrollY = window.scrollY || window.pageYOffset || 0;
  document.body.dataset.scrollLocked = 'true';
  document.body.style.position = 'fixed';
  document.body.style.top = `-${pageScrollY}px`;
  document.body.style.left = '0';
  document.body.style.right = '0';
  document.body.style.width = '100%';
}
function unlockPageScroll() {
  if (document.body.dataset.scrollLocked !== 'true') return;
  document.body.dataset.scrollLocked = 'false';
  document.body.style.position = '';
  document.body.style.top = '';
  document.body.style.left = '';
  document.body.style.right = '';
  document.body.style.width = '';
  window.scrollTo(0, pageScrollY);
}
function openDrawer(title, body, foot = '') {
  el('drawer').innerHTML = `<div class="drawer__head"><div><div class="panel__title" id="drawer-title">${title}</div><div class="panel__sub">记录明细 · 只读</div></div><button class="icon-btn" data-action="close-overlay" aria-label="关闭详情">${I.close(18)}</button></div>
    <div class="drawer__body">${body}</div><div class="drawer__foot">${foot || '<button class="btn btn--secondary" data-action="close-overlay">关闭</button>'}</div>`;
  el('drawer').dataset.open = 'true';
  el('drawer').setAttribute('aria-hidden', 'false');
  el('backdrop').dataset.open = 'true';
  lockPageScroll();
  el('drawer').querySelector('[data-action="close-overlay"]').focus();
}
function closeOverlays() {
  ['drawer', 'modal'].forEach((id) => { el(id).dataset.open = 'false'; el(id).setAttribute('aria-hidden', 'true'); });
  el('backdrop').dataset.open = 'false';
  unlockPageScroll();
}
/* 遮罩层吞掉滚轮与触摸滚动，防止滚动穿透到底层页面 */
(function bindBackdropScrollGuard() {
  const bd = el('backdrop');
  if (!bd) return;
  ['wheel', 'touchmove'].forEach((evt) => bd.addEventListener(evt, (e) => e.preventDefault(), { passive: false }));
})();
function toast(msg, kind = 'check') {
  const node = document.createElement('div');
  node.className = 'toast';
  node.innerHTML = `${I[kind === 'error' ? 'xCircle' : 'checkCircle'](16)}<span>${C.esc(msg)}</span>`;
  el('toast-stack').appendChild(node);
  setTimeout(() => node.remove(), 3200);
}

/* ---------------------------------------------------------------- 命令面板 */
let cmdkIndex = 0;
function cmdkItems(q = '') {
  const all = navItems();
  return all.filter((i) => (i.label + i.desc + i.group).toLowerCase().includes(q.toLowerCase()));
}
function renderCmdkList(q = '') {
  const list = cmdkItems(q);
  if (cmdkIndex >= list.length) cmdkIndex = 0;
  el('cmdk-list').innerHTML = list.length
    ? list.map((i, n) => `<button class="cmdk__item" data-cmdk-go="${i.id}" data-active="${n === cmdkIndex}">${I[i.icon](16)}<span>${i.label}</span><span class="t-small">${i.group}</span><span class="cmdk__kbd">↵</span></button>`).join('')
    : H.empty('没有匹配的页面', '试试输入「血糖」「档案」或「机构」。');
}
function openCmdk() {
  closeOverlays();
  el('modal').innerHTML = `<div class="modal__card">
    <div class="modal__head"><span class="t-label">快速跳转</span><button class="icon-btn icon-btn--sm" data-action="close-overlay" aria-label="关闭">${I.close(16)}</button></div>
    <input class="input cmdk__input" id="cmdk-input" placeholder="搜索页面，例如：血糖、档案、机构…" autocomplete="off" aria-label="搜索页面">
    <div class="cmdk__list" id="cmdk-list" role="listbox"></div>
    <div class="panel__foot t-small">↑ ↓ 选择 · Enter 打开 · Esc 关闭 · 共 ${navItems().length} 个功能页面</div>
  </div>`;
  el('modal').dataset.open = 'true';
  el('modal').setAttribute('aria-hidden', 'false');
  el('backdrop').dataset.open = 'true';
  cmdkIndex = 0;
  renderCmdkList();
  el('cmdk-input').focus();
}

/* ---------------------------------------------------------------- 导出 CSV */
function exportCSV(filename, rows) {
  if (!Array.isArray(rows) || rows.length <= 1) {
    toast('暂无数据可导出：' + filename + ' 目前没有可导出的记录', 'error');
    return;
  }
  const csv = '\uFEFF' + rows.map((r) => r.map((c) => `"${String(c).replace(/"/g, '""')}"`).join(',')).join('\r\n');
  const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url; a.download = filename; document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  toast(`已导出 ${filename}`);
}

/* ---------------------------------------------------------------- 录入血糖 */
function openGlucoseInput() {
  const connected = !!(window.LumenAPI && window.LumenAPI.isConnected && window.LumenAPI.isConnected());
  closeOverlays();
  const last = (GLUCOSE.window6 || []).length ? GLUCOSE.window6[GLUCOSE.window6.length - 1].v : '';
  el('modal').innerHTML = `<div class="modal__card">
    <div class="modal__head"><span class="t-label">录入血糖</span><button class="icon-btn icon-btn--sm" data-action="close-overlay" aria-label="关闭">${I.close(16)}</button></div>
    <div class="modal__body">
      <div class="field">
        <label class="field__label" for="glucose-input">血糖值（mg/dL）</label>
        <input class="input" id="glucose-input" type="number" min="20" max="600" step="1" inputmode="decimal" value="${last}" placeholder="例如 95">
        <span class="field__hint">有效范围 20–600 mg/dL。录入后会立即刷新「未来 30 分钟低血糖推断」，并重新开始 5 分钟提醒计时。</span>
      </div>
      <div class="t-small" id="glucose-input-status" style="margin-top:var(--sp-4);color:var(--ink-3)">${connected ? '将写入当前账号的真实记录，并立即重新评估风险。' : '演示模式：本次录入只更新当前页面，不会写入服务器。'}</div>
      <div class="u-between" style="margin-top:var(--sp-5)">
        <button class="btn btn--secondary" data-action="close-overlay">取消</button>
        <button class="btn btn--primary" data-action="submit-glucose">保存并评估</button>
      </div>
    </div>
  </div>`;
  el('modal').dataset.open = 'true';
  el('modal').setAttribute('aria-hidden', 'false');
  el('backdrop').dataset.open = 'true';
  lockPageScroll();
  setTimeout(() => { const i = el('glucose-input'); if (i) { i.focus(); i.select(); } }, 30);
}

async function submitGlucose() {
  const inp = el('glucose-input');
  const hint = el('glucose-input-status');
  if (!inp) return;
  const v = Number(inp.value);
  const ok = Number.isFinite(v) && v >= 20 && v <= 600;
  inp.setAttribute('aria-invalid', String(!ok));
  inp.style.borderColor = ok ? '' : 'var(--risk-high)';
  if (!ok) {
    toast('请输入 20–600 mg/dL 之间的血糖值', 'error');
    inp.focus();
    return;
  }
  const btn = el('modal').querySelector('[data-action="submit-glucose"]');
  if (btn) { btn.disabled = true; btn.textContent = '保存中…'; }
  const fail = (msg) => {
    toast(msg, 'error');
    if (hint) hint.innerHTML = `<span style="color:var(--risk-high)">${C.esc(msg)}</span>`;
    if (btn) { btn.disabled = false; btn.textContent = '保存并评估'; }
  };
  const connected = !!(window.LumenAPI && window.LumenAPI.isConnected && window.LumenAPI.isConnected());
  if (!connected) {
    applyLocalGlucose(v);
    closeOverlays();
    toast('已记录血糖 ' + v + ' mg/dL，并重新推断未来 30 分钟');
    return;
  }
  if (!window.LumenAPI || !window.LumenAPI.input) { fail('后端连接不可用'); return; }
  const res = await window.LumenAPI.input(v).catch(() => null);
  if (!res || !res.ok) {
    const msg = (res && res.data && (res.data.detail || res.data.message)) || '录入失败，请稍后重试';
    fail(msg);
    return;
  }
  closeOverlays();
  await window.LumenAPI.hydrate();
  markGlucoseInput();
  syncCombinedRisk();
  saveLocalState();
  if (state.view === 'glucose' || state.view === 'dashboard') renderView();
  toast(`已录入 ${v} mg/dL，风险已重新评估`);
}


/* ------------------------------------------------- 5 分钟录入提醒 + 30 分钟低血糖推断 */
/* 用最近 6 点（每 5 分钟一次）的线性斜率外推未来 30 分钟，共 6 个 5 分钟点 */
function glucoseForecast30() {
  const rows = (GLUCOSE.window6 || []).filter((x) => Number.isFinite(Number(x.v)));
  /* 空态：窗口内不足 2 个有效点时不返回 null，而是返回可判断的空态对象 */
  if (rows.length < 2) {
    return {
      ok: false, points: [], min: null, prob: null, slope: null, level: 'INFO',
      note: '暂无血糖数据：至少需要 2 个采样点才能推断未来 30 分钟',
    };
  }
  const first = rows[0];
  const last = rows[rows.length - 1];
  const step = (GLUCOSE.reminder && GLUCOSE.reminder.intervalMin) || 5;
  const slope = (Number(last.v) - Number(first.v)) / (rows.length - 1);
  const points = [];
  let truncated = false;
  for (let i = 1; i <= 6; i += 1) {
    const raw = Number(last.v) + slope * i;
    /* 20–600 是录入与图表共同遵守的量程：外推越界即截断并标记，避免曲线冲出画布 */
    if (raw > 600 || raw < 20) truncated = true;
    const v = Math.round(Math.min(600, Math.max(20, raw)));
    points.push({ t: addMinutes(last.t, step * i), v: v });
  }
  /* 推断最低值只取未来 30 分钟外推点：实测值已经过去，不能拿来充当「未来最低值」 */
  const min = Math.round(Math.min.apply(null, points.map((p) => p.v)));
  /* 概率只由「预测最低值」决定；仅在下行时叠加斜率权重，上升趋势绝不能被斜率抬高概率 */
  let prob = 0;
  if (min < 95) {
    prob = (95 - min) / 75;
    if (slope < 0) prob += Math.min(0.2, Math.abs(slope) * 0.05);
    prob = Math.min(0.99, Math.max(0.01, prob));
  }
  /* 只有下行趋势才可能触发低血糖分级；单点 55 的场景由 recordGlucose 单独写 prediction，不走这里 */
  const level = slope < 0 && min < 70 ? 'HIGH'
    : slope < 0 && min < 85 ? 'MEDIUM'
      : 'LOW';
  return {
    ok: true, points: points, min: min, slope: Number(slope.toFixed(1)),
    prob: Number(prob.toFixed(2)), level: level, truncated: truncated,
  };
}

function forecast30Html() {
  const f = glucoseForecast30();
  if (!f || !f.ok) {
    const filled = (GLUCOSE.window6 || []).length;
    return '<div class="t-body" data-empty="forecast30">' + (filled === 0
      ? '暂无数据，请先录入血糖。录入第一个采样点后开始累积 6 点窗口。'
      : '已录入 ' + filled + ' 个采样点，至少需要 2 个点才能推断未来 30 分钟，请继续录入。') + '</div>';
  }
  const lowest = f.points.reduce((a, b) => (b.v < a.v ? b : a), f.points[0]);
  const advice = f.level === 'HIGH'
    ? '30 分钟内可能出现 < 70 mg/dL：建议现在补充 15–20 g 快速碳水，并在 15 分钟后复测。'
    : f.level === 'MEDIUM'
      ? '存在下行趋势：建议 15 分钟后复测一次，暂不进行空腹活动。'
      : f.slope >= 0
        ? '按当前速度，未来 30 分钟无低血糖迹象：继续按 5 分钟节奏监测，无需补糖。'
        : '当前无低血糖迹象，但呈下行趋势：建议 15 分钟后复测一次。';
  /* 概率文案必须与算法一致：只有下行趋势才用斜率加权，否则概率只由预测最低值决定 */
  const probNote = f.slope < 0 ? '按最近 6 点下行速度外推' : '当前趋势非下行，概率按预测最低值估计';
  const minNote = '出现在 ' + esc(lowest.t) + ' 附近（未来 30 分钟外推最低点）';
  const truncNote = f.truncated && f.slope < 0
    ? '<div class="t-small" style="margin-top:var(--sp-2)">外推值超出 20–600 mg/dL 显示量程，已截断显示</div>'
    : '';
  /* 外推只用于提示低血糖风险：上升趋势画到 600 会误导，直接不画 */
  const noForecastNote = f.slope >= 0
    ? '<div class="t-small" style="margin-top:var(--sp-2)">当前趋势非下行，未绘制外推曲线</div>'
    : '';
  return `<div class="forecast-grid">
      <div><div class="t-label">推断最低值</div><div class="t-num" style="font-size:var(--fs-36)">${f.min}<span class="stat__unit">mg/dL</span></div><div class="t-small">${minNote}</div></div>
      <div><div class="t-label">30 分钟内低血糖概率</div><div class="t-num" style="font-size:var(--fs-36)">${Math.round(f.prob * 100)}<span class="stat__unit">%</span></div><div class="t-small">${probNote}</div></div>
      <div><div class="t-label">本次推断</div><div style="margin-top:6px">${H.riskBadge(f.level)}</div><div class="t-small">${esc(advice)}</div></div>
    </div>
    <div class="chart" style="margin-top:var(--sp-4)">${glucoseChart({ data: (GLUCOSE.window6 || []).slice(-6), forecast: f.slope < 0 ? f.points : [] })}</div>
    ${truncNote}${noForecastNote}
    <div class="t-micro" style="margin-top:var(--sp-2)">${f.slope < 0 ? '实线为最近 6 次实测；虚线为按当前斜率外推的示意值（每 5 分钟一点，共 30 分钟）。' : '实线为最近 6 次实测；当前趋势非下行，不绘制外推曲线。'}</div>`;
}

function fmtCountdown(ms) {
  const total = Math.max(0, Math.floor(ms / 1000));
  return pad2(Math.floor(total / 60)) + ':' + pad2(total % 60);
}

function markGlucoseInput() {
  GLUCOSE.reminder.lastInputAt = Date.now();
  GLUCOSE.reminder.dismissedUntil = 0;
  GLUCOSE.reminder.notifiedAt = 0;
  const forecast = glucoseForecast30();
  GLUCOSE.forecast30 = forecast && forecast.ok ? forecast : null;
  reminderTick();
}

/* 每 5 分钟提醒录入一次：到期、超时、倒计时三种状态都在同一条里表达 */
function reminderTick() {
  const bar = el('glucose-reminder');
  const text = el('reminder-text');
  const clock = el('reminder-clock');
  if (!bar || !text) return;
  const mins = (GLUCOSE.reminder && GLUCOSE.reminder.intervalMin) || 5;
  if (!GLUCOSE.reminder.lastInputAt) {
    /* 尚未录入：不伪造「已超时」倒计时，也不弹提醒 toast */
    bar.dataset.state = 'ok';
    bar.style.display = '';
    text.textContent = '尚未录入血糖：录入第一个采样点后开始 5 分钟提醒计时';
    if (clock) clock.textContent = '--:--';
    GLUCOSE.reminder.notifiedAt = 0;
    return;
  }
  const dueAt = GLUCOSE.reminder.lastInputAt + mins * 60000;
  const left = dueAt - Date.now();
  let stateName = 'ok';
  let message = '';
  if (left <= 0) {
    const over = Math.floor(-left / 60000);
    stateName = over >= mins ? 'over' : 'due';
    message = over >= mins
      ? '已超时 ' + over + ' 分钟未录入，请尽快测量一次血糖'
      : '到录入时间了：请测量并录入当前血糖，系统会同时推断未来 30 分钟风险';
  } else {
    message = '距下次提醒还有 ' + Math.ceil(left / 60000) + ' 分钟；录入后自动重新计时';
  }
  bar.dataset.state = stateName;
  bar.style.display = GLUCOSE.reminder.dismissedUntil > Date.now() ? 'none' : '';
  text.textContent = message;
  if (clock) clock.textContent = left > 0 ? fmtCountdown(left) : '超时';
  if (left <= 0 && !GLUCOSE.reminder.notifiedAt) {
    GLUCOSE.reminder.notifiedAt = Date.now();
    toast('该录入血糖了：每 5 分钟一次', 'error');
  }
  if (left > 0) GLUCOSE.reminder.notifiedAt = 0;
}

setInterval(() => { reminderTick(); }, 15000);

/* ---------------------------------------------------------------- 业务交互 */
function recalcGlucose() {
  const inputs = Array.from(document.querySelectorAll('[data-glucose]'));
  if (!inputs.length) return;
  if (inputs.length < 6) { toast('采样点不足 6 个，补齐后再重算图表', 'error'); return; }
  const vals = [];
  let invalid = 0;
  inputs.forEach((inp) => {
    const v = Number(inp.value);
    const ok = Number.isFinite(v) && v >= 20 && v <= 600;
    if (!ok) invalid++;
    inp.setAttribute('aria-invalid', String(!ok));
    inp.style.borderColor = ok ? '' : 'var(--risk-high)';
    const badge = inp.closest('tr').querySelector('td:last-child .badge');
    if (badge) badge.textContent = ok ? '有效' : '超出范围';
    vals.push(ok ? v : 100);
  });
  const msg = el('glucose-validation');
  if (invalid) {
    if (msg) msg.innerHTML = `<span style="color:var(--risk-high)">${invalid} 个采样点超出 20–600 mg/dL，已阻止计算（服务端同样执行该校验）。</span>`;
    toast('输入校验未通过，请修正后重试', 'error');
    return;
  }
  const slope = (vals[5] - vals[0]) / 5;
  const predMin = Math.max(40, Math.round(vals[5] + slope * 1.6));
  const prob = Math.min(0.99, Math.max(0.02, (100 - predMin) / 100 + Math.abs(slope) * 0.02));
  el('pred-min').textContent = predMin;
  el('pred-prob').textContent = Math.round(prob * 100);
  el('pred-slope').textContent = slope.toFixed(1);
  const fc = [{ t: '09:30', v: Math.round((vals[5] + predMin) / 2) }, { t: '09:45', v: predMin }];
  const data = GLUCOSE.window6.map((d, i) => ({ t: d.t, v: vals[i] }));
  el('glucose-chart').innerHTML = glucoseChart({ data, forecast: fc });
  if (msg) msg.innerHTML = `6 / 6 个采样点有效。图表与数值已按本机估算更新；<b>正式风险等级由服务端 get_risk_level 判定</b>。`;
  toast('已按新采样值更新图表');
}

/* ------------------------------------------------- 本地录入 → 全站联动 */
/* 一次录入：滚动 6 点窗口 → 重算 30 分钟推断 → 同步联合风险 → 累积趋势历史 → 生成预警 → 写入档案 → 持久化 */
const LEVEL_CN = { HIGH: '高风险', MEDIUM: '中风险', LOW: '低风险', PENDING: '待评估', INFO: '待评估' };
/* null/undefined 转 Number 会得到 0，预测值缺失时必须当作 NaN 处理 */
function numOrNaN(x) { return (x === null || x === undefined || x === '') ? NaN : Number(x); }
function levelRank(l) { return l === 'HIGH' ? 3 : l === 'MEDIUM' ? 2 : l === 'LOW' ? 1 : 0; }
function glucoseDayKey() { const d = new Date(); return pad2(d.getMonth() + 1) + '-' + pad2(d.getDate()); }
function hasLS() { try { return typeof localStorage !== 'undefined' && !!localStorage; } catch (e) { return false; } }

/* 把血糖链路 / 房颤链路合成联合风险；两条链路各自判定后取较高等级，不另造综合分值 */
function syncCombinedRisk() {
  const g = Array.isArray(GLUCOSE.window6) ? GLUCOSE.window6 : [];
  const p = GLUCOSE.prediction || {};
  let gLevel = 'PENDING', gValue = '—', gNote = '暂无血糖采样记录';
  if (g.length) {
    const last = g[g.length - 1];
    const pMin = numOrNaN(p.min), pProb = numOrNaN(p.probability);
    gValue = Number.isFinite(pMin) ? pMin + ' mg/dL' : last.v + ' mg/dL';
    if (p.level === 'HIGH' || p.level === 'MEDIUM' || p.level === 'LOW') gLevel = p.level;
    else gLevel = Number(last.v) < 70 ? 'HIGH' : Number(last.v) < 85 ? 'MEDIUM' : 'LOW';
    gNote = Number.isFinite(pMin)
      ? '预测最低值 ' + pMin + ' mg/dL · 概率 ' + Math.round((Number.isFinite(pProb) ? pProb : 0) * 100) + '%'
      : '当前 ' + last.v + ' mg/dL';
  }
  const af = (typeof AF !== 'undefined' && AF.current) ? AF.current : null;
  let aLevel = 'PENDING', aValue = '—', aNote = '暂无房颤检测记录';
  if (af && af.level && af.level !== 'PENDING' && Number(af.probability) > 0) {
    aLevel = af.level === 'HIGH' || af.level === 'MEDIUM' || af.level === 'LOW' ? af.level : 'LOW';
    aValue = Number(af.probability).toFixed(2) + '%';
    aNote = '检测时间 ' + (af.sampledAt || '—');
  }
  const combo = levelRank(gLevel) >= levelRank(aLevel) ? gLevel : aLevel;
  COMBINED_RISK.level = combo;
  COMBINED_RISK.label = LEVEL_CN[combo] || '待评估';
  COMBINED_RISK.updated = combo === 'PENDING' ? '—' : nowHHMM();
  COMBINED_RISK.glucose = { label: '血糖链路', value: gValue, note: gNote, state: gLevel };
  COMBINED_RISK.af = { label: '房颤链路', value: aValue, note: aNote, state: aLevel };
  if (GLUCOSE.prediction && typeof GLUCOSE.prediction === 'object') {
    // 只有存在有效预测值时才算「已评估」，否则 null 会直接漏到界面
    const hasForecast = Number.isFinite(numOrNaN(p.min)) && Number.isFinite(numOrNaN(p.probability));
    GLUCOSE.prediction.pending = !hasForecast;
  }
  return combo;
}

/* 按日聚合 7 / 14 / 30 天趋势（同日多次录入取均值） */
function pushGlucoseHistory(v, level) {
  const d = glucoseDayKey(), r = levelRank(level) || 1;
  ['history7', 'history14', 'history30'].forEach(function (k) {
    if (!Array.isArray(GLUCOSE[k])) GLUCOSE[k] = [];
    const arr = GLUCOSE[k];
    const i = arr.findIndex(function (x) { return x.d === d; });
    if (i >= 0) arr[i] = { d: d, g: Math.round((Number(arr[i].g) + v) / 2), r: r };
    else arr.push({ d: d, g: v, r: r });
    const cap = k === 'history7' ? 7 : k === 'history14' ? 14 : 30;
    while (arr.length > cap) arr.shift();
  });
}

function nextAlarmId() {
  let seq = 142;
  if (hasLS()) { try { seq = Number(localStorage.getItem('lumen-alarm-seq') || 142) || 142; } catch (e) {} }
  seq += 1;
  if (hasLS()) { try { localStorage.setItem('lumen-alarm-seq', String(seq)); } catch (e) {} }
  return 'AL-' + String(seq).padStart(4, '0');
}

/* 同一来源 + 同一等级已有待处理预警时不重复生成（去重窗口的本地近似） */
function recordGlucoseAlarm(level) {
  if (level !== 'HIGH' && level !== 'MEDIUM') return null;
  if (!Array.isArray(ALARMS)) return null;
  const dup = ALARMS.some(function (a) { return a.source === '血糖链路' && a.level === level && a.state === '待处理'; });
  if (dup) return null;
  const p = GLUCOSE.prediction || {};
  const pMin = numOrNaN(p.min), pSlope = numOrNaN(p.slope);
  const g = Array.isArray(GLUCOSE.window6) ? GLUCOSE.window6 : [];
  const last = g.length ? numOrNaN(g[g.length - 1].v) : NaN;
  const head = Number.isFinite(pMin)
    ? '预测最低值 ' + pMin + ' mg/dL'
    : (Number.isFinite(last) ? '当前血糖 ' + last + ' mg/dL' : '血糖采样');
  const title = level === 'HIGH'
    ? head + (Number.isFinite(pSlope) ? ' · 下行斜率 ' + pSlope : '') + '，建议立即处置'
    : head + ' 持续下行，建议复测';
  const item = { id: nextAlarmId(), time: glucoseDayKey() + ' ' + nowHHMM(), level: level, source: '血糖链路', title: title, state: '待处理' };
  ALARMS.unshift(item);
  return item;
}

function pushArchiveItem(type, title, desc, level) {
  if (!Array.isArray(ARCHIVE)) return;
  const d = glucoseDayKey();
  const suffix = level && LEVEL_CN[level] ? ' · ' + LEVEL_CN[level] : '';
  const item = { type: type, title: title, desc: desc + suffix, time: nowHHMM() };
  const g = ARCHIVE.find(function (x) { return x.date === d; });
  if (g) g.items.unshift(item);
  else ARCHIVE.unshift({ date: d, day: weekdayCn(0), items: [item] });
}

/* 本机持久化：刷新 / 重开不丢；接入后端后由服务端数据覆盖 */
const LS_KEY = 'lumen-ledger-state-v1';
function saveLocalState() {
  if (!hasLS()) return;
  try {
    localStorage.setItem(LS_KEY, JSON.stringify({
      window6: GLUCOSE.window6 || [],
      prediction: GLUCOSE.prediction || null,
      history7: GLUCOSE.history7 || [], history14: GLUCOSE.history14 || [], history30: GLUCOSE.history30 || [],
      alarms: ALARMS || [], archive: ARCHIVE || [],
      combined: { level: COMBINED_RISK.level, label: COMBINED_RISK.label, updated: COMBINED_RISK.updated, glucose: COMBINED_RISK.glucose, af: COMBINED_RISK.af },
      af: (typeof AF !== 'undefined' ? { current: AF.current, records: AF.records || [] } : null),
      savedAt: Date.now(),
    }));
  } catch (e) {}
}
function loadLocalState() {
  if (!hasLS()) return false;
  try {
    const raw = localStorage.getItem(LS_KEY);
    if (!raw) return false;
    const s = JSON.parse(raw);
    if (!s) return false;
    if (Array.isArray(s.window6)) GLUCOSE.window6 = s.window6;
    if (s.prediction && typeof s.prediction === 'object') GLUCOSE.prediction = s.prediction;
    ['history7', 'history14', 'history30'].forEach(function (k) { if (Array.isArray(s[k])) GLUCOSE[k] = s[k]; });
    if (Array.isArray(s.alarms)) { ALARMS.length = 0; s.alarms.forEach(function (a) { ALARMS.push(a); }); }
    if (Array.isArray(s.archive)) { ARCHIVE.length = 0; s.archive.forEach(function (a) { ARCHIVE.push(a); }); }
    if (s.combined && s.combined.level) {
      ['level', 'label', 'updated'].forEach(function (k) { if (s.combined[k] != null) COMBINED_RISK[k] = s.combined[k]; });
      if (s.combined.glucose) COMBINED_RISK.glucose = s.combined.glucose;
      if (s.combined.af) COMBINED_RISK.af = s.combined.af;
    }
    return true;
  } catch (e) { return false; }
}

/* 已登录后端时把录入写入服务端，机构端才能看到该账户的数据 */
function pushGlucoseToBackend(v) {
  const api = window.LumenAPI;
  if (!api || typeof api.input !== 'function' || typeof api.isConnected !== 'function' || !api.isConnected()) return;
  Promise.resolve(api.input(v)).then(function (res) {
    if (res && res.ok) return;
    if (typeof toast === 'function') toast('本机已记录，但服务端同步失败（' + ((res && res.status) || '网络错误') + '）', 'warn');
  }).catch(function () {});
}

function recordGlucose(v) {
  if (!Array.isArray(GLUCOSE.window6)) GLUCOSE.window6 = [];
  GLUCOSE.window6.push({ t: nowHHMM(), v: v });
  while (GLUCOSE.window6.length > 6) GLUCOSE.window6.shift();
  markGlucoseInput();
  const f = glucoseForecast30();
  if (f && f.ok && GLUCOSE.prediction) {
    GLUCOSE.prediction.pending = false;
    GLUCOSE.prediction.min = f.min;
    GLUCOSE.prediction.probability = f.prob;
    GLUCOSE.prediction.level = f.level;
    GLUCOSE.prediction.slope = f.slope;
  }
  GLUCOSE.forecast30 = f && f.ok ? f : null;
  const level = (f && f.ok) ? f.level : (v < 70 ? 'HIGH' : v < 85 ? 'MEDIUM' : 'LOW');
  syncCombinedRisk();
  pushGlucoseHistory(v, level);
  const alarm = recordGlucoseAlarm(level);
  pushArchiveItem('exam', '血糖录入 ' + v + ' mg/dL', '本机录入' + (alarm ? '，已生成待处理预警' : ''), level);
  if (alarm) pushArchiveItem('warn', '生成' + (LEVEL_CN[level] || '风险') + '预警', alarm.title, level);
  pushGlucoseToBackend(v);
  saveLocalState();
  renderView();
  return { level: level, alarm: alarm };
}

function applyLocalGlucose(v) {
  recordGlucose(v);
}

function updateAdviceMeter() {
  const boxes = document.querySelectorAll('[data-advice-check]');
  const meter = el('advice-meter'), text = el('advice-meter-text');
  if (!meter || !text) return;
  const done = Array.from(boxes).filter((b) => b.checked).length;
  meter.style.width = `${(done / Math.max(boxes.length, 1)) * 100}%`;
  text.textContent = `${done} / ${boxes.length} 项已完成`;
}

/* 记录不存在时不留空白抽屉，统一显示空态 */
function openMissing(title, id) {
  openDrawer(title,
    '<div class="t-body" data-empty="missing">未找到编号 <span class="tag-code">' + C.esc(String(id)) + '</span> 的记录，可能已被删除或尚未同步。</div>' +
    '<div style="margin-top:var(--sp-5)">' + H.disclaimer() + '</div>',
    '<button class="btn btn--secondary" data-action="close-overlay">关闭</button>');
}

function openDetail(kind, id) {
  let title = '记录详情', body = '', foot = '';
  if (kind === 'alarm') {
    const a = ALARMS.find((x) => x.id === id); if (!a) { openMissing('预警 ' + id, id); return; }
    title = `预警 ${a.id}`;
    body = `${H.alert(a.level, a.title, a.detail)}${H.kv([
      ['发生时间', `${a.time} · ${APP.timezone}`], ['风险等级', H.riskBadge(a.level)],
      ['来源链路', a.source], ['处理状态', a.state], ['去重说明', '连续 10 次 /predict 仅产生 1 条 AlarmEvent'],
    ])}<div style="margin-top:var(--sp-5)">${H.disclaimer()}</div>`;
    foot = `<button class="btn btn--secondary" data-action="close-overlay">关闭</button><button class="btn btn--primary" data-go="alerts">查看干预建议</button>`;
  } else if (kind === 'resident') {
    const r = INSTITUTION.highRisk.find((x) => x.id === id); if (!r) { openMissing('居民档案 ' + id, id); return; }
    title = `${r.name} · ${r.id}`;
    body = `${H.alert(r.level, '双病种联合风险 ' + levelText(r.level), '机构角色只读视图，不提供任何写操作。')}${H.kv([
      ['档案号', r.id], ['年龄 / 性别', `${r.age} / ${r.sex}`], ['房颤概率', r.af],
      ['当前血糖', `${r.glu} ${APP.unit}`], ['联合等级', H.riskBadge(r.level)],
      ['最近更新', `${r.last} · ${APP.timezone}`], ['所属团队', r.org],
    ])}<div style="margin-top:var(--sp-5)">${H.disclaimer()}</div>`;
  } else if (kind === 'feedback') {
    const f = FEEDBACK.find((x) => x.id === id); if (!f) { openMissing('反馈 ' + id, id); return; }
    title = `反馈 ${f.id}`;
    body = H.kv([['时间', f.date], ['关联事项', f.target], ['执行状态', f.status], ['记录人', f.by], ['执行记录', f.note]]) + `<div style="margin-top:var(--sp-5)">${H.disclaimer()}</div>`;
  } else if (kind === 'record') {
    const rec = (AF.records || []).find((x) => x.id === id) || (AF.current && AF.current.id === id ? AF.current : null);
    if (!rec) { openMissing('检测 ' + id, id); return; }
    title = `检测 ${id}`;
    body = H.kv([['记录编号', id], ['模型', rec.model || '—'], ['采样点', rec.points ? rec.points + ' 点' : '—'], ['数据来源', '本机原型记录（未写入后端）']]) + `<div class="callout" style="margin-top:var(--sp-4)">${C.esc(rec.note || '暂无补充说明。')}</div>`;
  } else if (kind === 'archive') {
    let hit = null;
    (ARCHIVE || []).forEach((g) => { if (!hit) hit = (g.items || []).find((i) => i.title === id) || null; });
    if (!hit) { openMissing('档案记录 ' + id, id); return; }
    title = '档案记录';
    body = H.kv([['记录标题', id], ['归档方式', '按时间维度自动归档'], ['数据来源', '本机原型档案（未写入后端）']]) + `<div style="margin-top:var(--sp-5)">${H.disclaimer()}</div>`;
  }
  openDrawer(title, body, foot);
}

function submitFeedback(form) {
  const target = form.querySelector('#fb-target'), note = form.querySelector('#fb-note');
  const okTarget = !!target.value, okNote = note.value.trim().length >= 5;
  target.closest('.field').dataset.invalid = String(!okTarget);
  note.closest('.field').dataset.invalid = String(!okNote);
  if (!okTarget || !okNote) { toast('请补全必填项后再提交', 'error'); (!okTarget ? target : note).focus(); return; }
  const id = 'FB-' + String(32 + document.querySelectorAll('#feedback-form').length).padStart(4, '0');
  const tbody = document.querySelector('.table tbody');
  const tr = document.createElement('tr');
  tr.innerHTML = `<td class="cell-strong">${id}</td><td class="cell-num">${shortDate()} ${nowHHMM()}</td><td>${C.esc(target.options[target.selectedIndex].text)}</td><td><span class="badge badge--brand">${form.querySelector('#fb-status').value}</span></td><td>本人</td>`;
  tbody.prepend(tr);
  form.reset();
  toast('反馈已记录（未写入后端）');
}

function submitAuth(form) {
  const name = form.querySelector('#auth-name'), pwd = form.querySelector('#auth-pwd');
  const phone = form.querySelector('#auth-phone'), pwd2 = form.querySelector('#auth-pwd2'), agree = form.querySelector('#auth-agree');
  let firstInvalid = null;
  const mark = (node, ok) => {
    if (!node) return;
    node.closest('.field').dataset.invalid = String(!ok);
    if (!ok && !firstInvalid) firstInvalid = node;
  };
  mark(name, name.value.trim().length > 0);
  mark(pwd, pwd.value.length >= 8);
  if (phone) mark(phone, /^\d{11}$/.test(phone.value.trim()));
  if (pwd2) mark(pwd2, pwd2.value === pwd.value && pwd2.value.length > 0);
  if (agree && !agree.checked) { toast('请先阅读并同意数据处理说明', 'error'); agree.focus(); return; }
  if (firstInvalid) { toast('请检查表单中标红的字段', 'error'); firstInvalid.focus(); return; }
  const role = document.querySelector('input[name="auth-role"]:checked');
  applyRole(role && role.value === 'institution' ? 'institution' : 'personal');
  CURRENT_USER.name = name.value.trim();
  CURRENT_USER.initials = name.value.trim().slice(0, 1) || '用';
  toast(`${form.dataset.mode === 'login' ? '登录成功' : '注册成功'}，已进入${CURRENT_USER.role}视角`);
  navigate(homeView());
}

/* ---------------------------------------------------------------- 事件委托 */
document.addEventListener('click', (e) => {
  const go = e.target.closest('[data-go]');
  if (go) { e.preventDefault(); navigate(go.dataset.go); return; }

  const action = e.target.closest('[data-action]');
  if (action) {
    const a = action.dataset.action;
    if (a === 'view-residents') openDetail('residents');
    else if (a === 'view-highrisk') openDetail('highrisk');
    else if (a === 'view-alarms') openDetail('weekly');
    else if (a === 'view-followups') openDetail('followups');
    else if (a === 'add-resident') openResidentForm();
    else if (a === 'submit-resident') submitResident();
    else if (a === 'ack-alarm') {
      const target = ALARMS.find((x) => x.id === action.dataset.id);
      if (target) {
        target.state = '已确认';
        const badge = document.querySelector('[data-alarm-state="' + target.id + '"]');
        if (badge) { badge.textContent = '已确认'; badge.dataset.risk = 'LOW'; }
        saveLocalState();
        refreshNav();
        toast('预警 ' + target.id + ' 已确认');
      }
    }
    else if (a === 'reminder-dismiss') { GLUCOSE.reminder.dismissedUntil = Date.now() + 2 * 60000; reminderTick(); toast('2 分钟后再提醒，期间可随时手动录入'); }
    else if (a === 'toggle-theme') toggleTheme();
    else if (a === 'logout') {
      if (window.LumenAPI && typeof window.LumenAPI.logout === 'function') window.LumenAPI.logout();
      /* 角色/会话缓存只在存在时清理：LumenClearRole 由角色修复链路提供，缺失时不影响其它退出步骤 */
      if (typeof window.LumenClearRole === 'function') window.LumenClearRole();
      applyRole('personal');
      CURRENT_USER.name = '未登录';
      CURRENT_USER.initials = '未';
      paintIdentity();
      toast('已退出登录');
      navigate('login');
    }
    else if (a === 'cmdk') openCmdk();
    else if (a === 'close-overlay') closeOverlays();
    else if (a === 'print') window.print();
    else if (a === 'forgot') toast('请联系机构管理员重置凭据');
    else if (a === 'mark-all') {
      let changed = 0;
      ALARMS.forEach((al) => { if (al.state === '待处理') { al.state = '已确认'; changed += 1; } });
      document.querySelectorAll('[data-alarm-state]').forEach((b) => { b.textContent = '已确认'; b.dataset.risk = 'LOW'; });
      saveLocalState();
      refreshNav();
      toast(changed ? '已确认 ' + changed + ' 条待处理预警' : '当前没有待处理的预警');
    }
    else if (a === 'export-af') exportCSV('房颤检测记录.csv', [['编号', '时间', '文件', '风险概率', '等级', '结果'], ...AF.records.map((r) => [r.id, r.time, r.file, r.prob, r.level, r.result])]);
    else if (a === 'export-archive') exportCSV('健康档案记录.csv', [['日期', '时间', '类型', '标题', '说明'], ...ARCHIVE.flatMap((g) => g.items.map((i) => [g.date, i.time, i.tag, i.title, i.desc]))]);
    else if (a === 'export-feedback') exportCSV('随访反馈记录.csv', [['编号', '时间', '关联事项', '执行状态', '记录人', '执行记录'], ...FEEDBACK.map((f) => [f.id, f.date, f.target, f.status, f.by, f.note])]);
    else if (a === 'export-institution') exportCSV('机构高风险名单.csv', [['档案号', '居民', '年龄', '性别', '房颤概率', '当前血糖', '联合等级', '最近更新', '团队'], ...INSTITUTION.highRisk.map((r) => [r.id, maskResidentName(r.name), r.age, r.sex, r.af, r.glu, r.level, r.last, r.org])]);
    else if (a === 'record-detail') openDetail('record', action.dataset.id);
    else if (a === 'run-af') {
      const wave = el('af-wave');
      if (wave) { wave.innerHTML = H.skeleton(4); setTimeout(() => { wave.innerHTML = waveform(state.wave); }, 620); }
      toast('辅助筛查已完成（原型结果，未调用真实模型）');
    }
    else if (a === 'recalc') recalcGlucose();
    else if (a === 'input-glucose') openGlucoseInput();
    else if (a === 'submit-glucose') submitGlucose();
    return;
  }

  const cmdkGo = e.target.closest('[data-cmdk-go]');
  if (cmdkGo) { closeOverlays(); navigate(cmdkGo.dataset.cmdkGo); return; }

  const f = e.target.closest('[data-alert-filter]');
  if (f) { state.alertFilter = f.dataset.alertFilter; renderView(); return; }
  const ar = e.target.closest('[data-archive-filter]');
  if (ar) { state.archiveFilter = ar.dataset.archiveFilter; renderView(); return; }
  const uf = e.target.closest('[data-user-filter]');
  if (uf) { state.userFilter = uf.dataset.userFilter; renderView(); return; }
  const ad = e.target.closest('[data-advice]');
  if (ad) { state.adviceLevel = ad.dataset.advice; renderView(); return; }
  const rg = e.target.closest('[data-range]');
  if (rg) { state.range = rg.dataset.range; renderView(); return; }
  const mt = e.target.closest('[data-method]');
  if (mt) { state.degraded = mt.dataset.method === 'fallback'; renderView(); return; }
  const wv = e.target.closest('[data-wave]');
  if (wv) {
    state.wave = wv.dataset.wave;
    document.querySelectorAll('[data-wave]').forEach((b) => b.setAttribute('aria-pressed', String(b === wv)));
    el('af-wave').innerHTML = waveform(state.wave);
    return;
  }

  const drop = e.target.closest('#af-drop');
  if (drop) { el('af-file').click(); return; }

  const row = e.target.closest('[data-alarm], [data-resident], [data-feedback], [data-archive-item]');
  if (row) {
    if (row.dataset.alarm) openDetail('alarm', row.dataset.alarm);
    else if (row.dataset.resident) openDetail('resident', row.dataset.resident);
    else if (row.dataset.feedback) openDetail('feedback', row.dataset.feedback);
    else if (row.dataset.archiveItem) openDetail('archive', row.dataset.archiveItem);
    return;
  }

  if (e.target.closest('#menu-toggle')) {
    state.navOpen = !state.navOpen;
    el('app-sidebar').dataset.open = String(state.navOpen);
    e.target.closest('#menu-toggle').setAttribute('aria-expanded', String(state.navOpen));
    return;
  }
  if (e.target.closest('#backdrop')) { closeOverlays(); state.navOpen = false; el('app-sidebar').dataset.open = 'false'; return; }
});

document.addEventListener('change', (e) => {
  if (e.target.id === 'af-file' && e.target.files.length) {
    const name = e.target.files[0].name;
    const hint = document.querySelector('#af-drop .file-drop__hint');
    if (hint) hint.textContent = `已选择：${name} · 等待提交筛查`;
    toast(`已选择文件 ${name}`);
  }
  if (e.target.matches('[data-advice-check]')) updateAdviceMeter();
  if (e.target.matches('[data-todo]') && e.target.checked) toast('待办已完成');
});

document.addEventListener('dragover', (e) => {
  const drop = e.target.closest('#af-drop');
  if (drop) { e.preventDefault(); drop.dataset.drag = 'true'; }
});
document.addEventListener('dragleave', (e) => {
  const drop = e.target.closest('#af-drop');
  if (drop) drop.dataset.drag = 'false';
});
document.addEventListener('drop', (e) => {
  const drop = e.target.closest('#af-drop');
  if (!drop) return;
  e.preventDefault(); drop.dataset.drag = 'false';
  const file = e.dataTransfer.files[0];
  if (!file) return;
  const allowed = /\.(csv|txt|npy)$/i.test(file.name);
  const hint = drop.querySelector('.file-drop__hint');
  if (!allowed) { hint.innerHTML = '<span style="color:var(--risk-high)">文件类型不在白名单内（仅 CSV / TXT / NPY）</span>'; toast('文件类型校验未通过', 'error'); return; }
  if (file.size > 5 * 1024 * 1024) { hint.innerHTML = '<span style="color:var(--risk-high)">文件超过 5 MB 限制</span>'; toast('文件大小校验未通过', 'error'); return; }
  hint.textContent = `已选择：${file.name} · 等待提交筛查`;
  toast(`已选择文件 ${file.name}`);
});

document.addEventListener('submit', (e) => {
  if (e.target.id === 'feedback-form') { e.preventDefault(); submitFeedback(e.target); }
  if (e.target.id === 'auth-form') { e.preventDefault(); submitAuth(e.target); }
});

document.addEventListener('input', (e) => {
  if (e.target.id === 'cmdk-input') { cmdkIndex = 0; renderCmdkList(e.target.value); }
});

document.addEventListener('keydown', (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); openCmdk(); return; }
  if (e.key === 'Escape') { closeOverlays(); state.navOpen = false; el('app-sidebar').dataset.open = 'false'; return; }
  if (el('modal').dataset.open === 'true') {
    const cmdkInp = el('cmdk-input');
    if (e.target.id === 'glucose-input') {
      if (e.key === 'Enter') { e.preventDefault(); submitGlucose(); }
      return;
    }
    if (!cmdkInp) return;
    const list = cmdkItems(cmdkInp.value);
    if (e.key === 'ArrowDown') { e.preventDefault(); cmdkIndex = (cmdkIndex + 1) % Math.max(list.length, 1); renderCmdkList(el('cmdk-input').value); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); cmdkIndex = (cmdkIndex - 1 + list.length) % Math.max(list.length, 1); renderCmdkList(el('cmdk-input').value); }
    else if (e.key === 'Enter' && list[cmdkIndex]) { e.preventDefault(); closeOverlays(); navigate(list[cmdkIndex].id); }
  }
  if (e.key === 'Enter' && e.target.id === 'af-drop') { e.preventDefault(); el('af-file').click(); }
});

window.addEventListener('hashchange', () => { parseHash(); render(); });

/* ---------------------------------------------------------------- 启动 */
document.body.innerHTML = chromeHtml();
document.documentElement.setAttribute('data-theme', state.theme);
loadLocalState();
parseHash();
render();
