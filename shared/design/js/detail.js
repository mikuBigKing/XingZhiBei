/* ==========================================================================
   详情抽屉 / 个人档案 / 新增居民 / 反馈提交
   覆盖 app.js 的默认实现：加载顺序必须在 app.js 之后、bridge.js 之前
   约定：所有用户可见文本一律 esc()，需要嵌入组件 HTML 时用 H.raw()
   ========================================================================== */

function drawerResidentRow(r, extra) {
  return '<button class="nav-link" style="width:100%;border-radius:0;padding:var(--sp-3) var(--sp-2);text-align:left" data-resident="' + esc(r.id) + '">' +
    '<span class="u-grow"><span class="t-h4" style="display:block">' + esc(maskResidentName(r.name)) + ' · ' + esc(r.id) + '</span>' +
    '<span class="t-small">' + esc(r.age || '—') + ' 岁 / ' + esc(r.sex || '—') + ' · ' + esc(r.org || '—') + (extra ? ' · ' + esc(extra) : '') + '</span></span>' +
    H.riskBadge(r.level || 'PENDING') + '</button>';
}

/* 个人档案：机构端点开任一居民都走这里，名单与档案不再各说各话 */
function residentProfileHtml(r) {
  const pending = r.status === '待续签';
  const series = (r.glucoseSeries || []).map(function (v, i) {
    return { t: addMinutes('08:00', i * 5), v: Number(v) };
  });
  const alarms = residentAlarms(r.id);
  const followups = residentFollowups(r.id);

  const basic = H.kv([
    ['档案号', r.id],
    ['姓名（脱敏）', maskResidentName(r.name)],
    ['年龄 / 性别', (r.age || '—') + ' / ' + (r.sex || '—')],
    ['所属团队', r.org || '—'],
    ['授权状态', r.status || '—'],
    ['授权时间', r.authorizedAt || '—'],
    ['联系方式', r.phone || '—'],
  ]);

  const risk = '<div class="u-row-tight" style="margin-bottom:var(--sp-3)">' + H.riskBadge(r.level || 'PENDING') +
    '<span class="t-small">联合等级取两条链路中较高者</span></div>' +
    (pending
      ? '<div class="t-body">该居民授权已到期，按脱敏口径不展示血糖与房颤数值；完成续签后自动恢复。</div>'
      : H.kv([
        ['房颤风险概率', r.af || '—'],
        ['当前血糖', (r.glucose || '—') + ' mg/dL'],
        ['最近更新', (r.last || '—') + ' · ' + APP.timezone],
        ['风险说明', r.note || '—'],
      ]));

  const trend = series.length >= 2
    ? '<div class="chart">' + glucoseChart({ data: series.slice(-6), forecast: [] }) + '</div><div class="t-micro">最近 6 次血糖记录 · 单位 mg/dL</div>'
    : '<div class="t-small">暂无可用的连续血糖记录。</div>';

  const alarmHtml = alarms.length
    ? alarms.map(function (a) {
      return '<div class="u-between" style="padding:var(--sp-3) 0;border-bottom:1px solid var(--line-soft)">' +
        '<div><div class="t-h4">' + esc(a.title) + '</div><div class="t-small">' + esc(a.time) + ' · ' + esc(a.id) + ' · ' + esc(a.state) + '</div></div>' +
        H.riskBadge(a.level) + '</div>';
    }).join('')
    : '<div class="t-small">本周没有该居民的预警记录。</div>';

  const followupHtml = followups.length
    ? followups.map(function (f) {
      return '<div class="u-between" style="padding:var(--sp-3) 0;border-bottom:1px solid var(--line-soft)">' +
        '<div><div class="t-h4">' + esc(f.due) + '</div><div class="t-small">' + esc(f.id) + ' · 随访人 ' + esc(f.by) + '</div></div>' +
        '<span class="badge"' + (f.status === '已完成' ? ' data-risk="LOW"' : f.status === '待随访' ? ' data-risk="MEDIUM"' : ' data-risk="HIGH"') + '>' + esc(f.status) + '</span></div>';
    }).join('')
    : '<div class="t-small">暂无随访计划。</div>';

  return '<div class="profile-section"><div class="profile-section__title">基本信息</div>' + basic + '</div>' +
    '<div class="profile-section"><div class="profile-section__title">联合风险</div>' + risk + '</div>' +
    '<div class="profile-section"><div class="profile-section__title">近 7 日血糖</div>' + trend + '</div>' +
    '<div class="profile-section"><div class="profile-section__title">本周预警</div>' + alarmHtml + '</div>' +
    '<div class="profile-section"><div class="profile-section__title">随访记录</div>' + followupHtml + '</div>' +
    '<div class="profile-section"><div class="profile-section__title">档案说明</div><div class="t-small">机构端摘要视图，原始记录以血糖采样与房颤检测记录为准；导出行为写入审计日志。</div></div>';
}

/* 空态：记录不存在时不留空白抽屉 */
function emptyDrawerBody(text) {
  return '<div class="t-body" data-empty="true">' + esc(text) + '</div>' +
    '<div style="margin-top:var(--sp-5)">' + H.disclaimer() + '</div>';
}

function openMissingDrawer(title, id) {
  openDrawer(title, emptyDrawerBody('未找到编号 ' + String(id) + ' 的记录，可能已被删除或尚未同步。'),
    '<button class="btn btn--secondary" data-action="close-overlay">关闭</button>');
}

function openDetail(kind, id) {
  let title = '记录详情';
  let body = '';
  let foot = '';
  if (kind === 'alarm') {
    const a = ALARMS.find(function (x) { return x.id === id; });
    if (!a) { openMissingDrawer('预警 ' + id, id); return; }
    title = '预警 ' + a.id;
    body = H.alert(a.level, a.title, a.detail) + H.kv([
      ['发生时间', a.time + ' · ' + APP.timezone],
      ['风险等级', H.raw(H.riskBadge(a.level))],
      ['来源链路', a.source],
      ['处理状态', a.state],
    ]) + '<div style="margin-top:var(--sp-5)">' + H.disclaimer() + '</div>';
    foot = '<button class="btn btn--secondary" data-action="close-overlay">关闭</button><button class="btn btn--primary" data-go="advice">查看干预建议</button>';
  } else if (kind === 'resident') {
    const r = residentById(id);
    if (!r) { openMissingDrawer('居民档案 ' + id, id); return; }
    title = maskResidentName(r.name) + ' · ' + r.id;
    body = residentProfileHtml(r);
    foot = '<button class="btn btn--secondary" data-action="close-overlay">关闭</button><button class="btn btn--primary" data-go="feedback">登记随访</button>';
  } else if (kind === 'residents' || kind === 'highrisk') {
    const list = kind === 'highrisk'
      ? RESIDENTS.filter(function (r) { return r.level === 'HIGH' || r.level === 'MEDIUM'; })
      : RESIDENTS;
    title = kind === 'highrisk' ? '高风险与重点关注名单' : '在管居民名单';
    body = '<div class="t-small" style="margin-bottom:var(--sp-3)">共 ' + list.length + ' 人 · 点击任一居民进入个人档案</div>' +
      (list.length
        ? list.map(function (r) { return drawerResidentRow(r, r.followup); }).join('')
        : emptyDrawerBody(kind === 'highrisk' ? '当前没有高风险或需要重点关注的居民。' : '当前没有在管居民，可先在机构端新增后查看。'));
  } else if (kind === 'weekly') {
    title = '本周预警';
    body = '<div class="t-small" style="margin-bottom:var(--sp-3)">共 ' + WEEKLY_ALARMS.length + ' 条 · 点击居民进入个人档案</div>' +
      (WEEKLY_ALARMS.length ? WEEKLY_ALARMS.map(function (a) {
        const r = residentById(a.residentId);
        return '<button class="nav-link" style="width:100%;border-radius:0;padding:var(--sp-3) var(--sp-2);text-align:left" data-resident="' + esc(a.residentId) + '">' +
          '<span class="u-grow"><span class="t-h4" style="display:block">' + esc(r ? r.name : a.residentId) + ' · ' + esc(a.id) + '</span>' +
          '<span class="t-small">' + esc(a.time) + ' · ' + esc(a.title) + '</span></span>' + H.riskBadge(a.level) + '</button>';
      }).join('') : emptyDrawerBody('暂无本周预警记录。'));
  } else if (kind === 'followups') {
    title = '随访计划与完成情况';
    body = '<div class="t-small" style="margin-bottom:var(--sp-3)">共 ' + RESIDENT_FOLLOWUPS.length + ' 条 · 点击居民进入个人档案</div>' +
      (RESIDENT_FOLLOWUPS.length ? RESIDENT_FOLLOWUPS.map(function (f) {
        const r = residentById(f.residentId);
        return '<button class="nav-link" style="width:100%;border-radius:0;padding:var(--sp-3) var(--sp-2);text-align:left" data-resident="' + esc(f.residentId) + '">' +
          '<span class="u-grow"><span class="t-h4" style="display:block">' + esc(r ? r.name : f.residentId) + ' · ' + esc(f.id) + '</span>' +
          '<span class="t-small">' + esc(f.due) + ' · 随访人 ' + esc(f.by) + '</span></span>' +
          '<span class="badge"' + (f.status === '已完成' ? ' data-risk="LOW"' : f.status === '待随访' ? ' data-risk="MEDIUM"' : ' data-risk="HIGH"') + '>' + esc(f.status) + '</span></button>';
      }).join('') : emptyDrawerBody('暂无随访计划。'));
  } else if (kind === 'feedback') {
    const f = FEEDBACK.find(function (x) { return x.id === id; });
    if (!f) { openMissingDrawer('反馈 ' + id, id); return; }
    title = '反馈 ' + f.id;
    body = H.kv([['时间', f.date], ['随访对象', f.person || '本人'], ['关联事项', f.target], ['执行状态', f.status], ['记录人', f.by], ['执行记录', f.note]]) +
      '<div style="margin-top:var(--sp-5)">' + H.disclaimer() + '</div>';
  } else if (kind === 'record') {
    const rec = (AF.records || []).find(function (x) { return x.id === id; }) || ((AF.current && AF.current.id === id) ? AF.current : null);
    if (!rec) { openMissingDrawer('检测 ' + id, id); return; }
    title = '检测 ' + id;
    body = H.kv([['记录编号', id], ['模型', rec.model || '—'], ['采样点', rec.points ? rec.points + ' 点' : '—'], ['数据来源', '本机原型记录（未写入后端）']]) +
      '<div class="callout" style="margin-top:var(--sp-4)">' + esc(rec.note || '暂无补充说明。') + '</div>';
  } else if (kind === 'archive') {
    let hit = null;
    (ARCHIVE || []).forEach(function (g) {
      if (hit) return;
      (g.items || []).forEach(function (i) { if (!hit && i.title === id) hit = i; });
    });
    if (!hit) { openMissingDrawer('档案记录 ' + id, id); return; }
    title = '档案记录';
    body = H.kv([['记录标题', id], ['归档方式', '按时间维度自动归档'], ['数据来源', '本机原型档案（未写入后端）']]) +
      '<div style="margin-top:var(--sp-5)">' + H.disclaimer() + '</div>';
  }
  openDrawer(title, body, foot);
}

/* ------------------------------------------------------------ 新增在管居民 */
function openResidentForm() {
  if (!isInstitution()) { toast('只有机构账号可以新增居民', 'error'); return; }
  closeOverlays();
  const orgs = ['第 1 家庭医生团队', '第 2 家庭医生团队', '第 3 家庭医生团队'];
  el('modal').innerHTML = '<div class="modal__card">' +
    '<div class="modal__head"><span class="t-label">新增在管居民</span><button class="icon-btn icon-btn--sm" data-action="close-overlay" aria-label="关闭">' + I.close(16) + '</button></div>' +
    '<div class="modal__body">' +
    '<div class="field"><label class="field__label" for="res-name">姓名 / 档案显示名<span class="req">*</span></label>' +
    '<input class="input" id="res-name" maxlength="20" placeholder="例如：赵*"><div class="field__hint">机构端按脱敏口径展示，可填写真实姓名，列表与档案会自动脱敏。</div>' +
    '<div class="field__error">请填写居民姓名</div></div>' +
    '<div class="grid grid--2 grid--tight" style="margin-top:var(--sp-4)">' +
    '<div class="field"><label class="field__label" for="res-age">年龄<span class="req">*</span></label><input class="input" id="res-age" type="number" min="0" max="120" placeholder="例如 68"><div class="field__error">请填写 1–120 的年龄</div></div>' +
    '<div class="field"><label class="field__label" for="res-sex">性别</label><select class="select" id="res-sex"><option>女</option><option>男</option></select></div>' +
    '</div>' +
    '<div class="field" style="margin-top:var(--sp-4)"><label class="field__label" for="res-org">所属团队</label>' +
    '<select class="select" id="res-org">' + orgs.map(function (o) { return '<option>' + esc(o) + '</option>'; }).join('') + '</select></div>' +
    '<div class="field" style="margin-top:var(--sp-4)"><label class="field__label" for="res-glucose">当前血糖 mg/dL<span class="req">*</span></label>' +
    '<input class="input" id="res-glucose" type="number" min="20" max="600" placeholder="20–600"><div class="field__hint">按 20–600 mg/dL 校验，并据此给出初始风险等级。</div>' +
    '<div class="field__error">请输入 20–600 mg/dL 的血糖值</div></div>' +
    '<div class="u-between" style="margin-top:var(--sp-5)"><button class="btn btn--secondary" data-action="close-overlay">取消</button>' +
    '<button class="btn btn--primary" data-action="submit-resident">保存并生成个人档案</button></div>' +
    '</div></div>';
  el('modal').dataset.open = 'true';
  el('modal').setAttribute('aria-hidden', 'false');
  el('backdrop').dataset.open = 'true';
  setTimeout(function () { const i = el('res-name'); if (i) i.focus(); }, 30);
}

function submitResident() {
  const name = el('res-name');
  const age = el('res-age');
  const glucose = el('res-glucose');
  const nameOk = !!(name && name.value.trim().length >= 1);
  const ageOk = !!(age && Number(age.value) > 0 && Number(age.value) <= 120);
  const g = glucose ? Number(glucose.value) : NaN;
  const gOk = Number.isFinite(g) && g >= 20 && g <= 600;
  const mark = function (node, ok) { if (node) node.closest('.field').dataset.invalid = String(!ok); };
  mark(name, nameOk); mark(age, ageOk); mark(glucose, gOk);
  if (!nameOk || !ageOk || !gOk) { toast('请检查姓名、年龄与血糖值（20–600）', 'error'); return; }
  const rec = addResidentRecord({
    name: name.value.trim(),
    age: Number(age.value),
    sex: (el('res-sex') || {}).value || '女',
    org: (el('res-org') || {}).value || '第 1 家庭医生团队',
    glucose: g,
  });
  closeOverlays();
  renderView();
  toast('已新增 ' + maskResidentName(rec.name) + '（' + rec.id + '），初始风险 ' + levelText(rec.level));
  openDetail('resident', rec.id);
}

/* ------------------------------------------------------------ 反馈提交 */
async function submitFeedback(form) {
  const person = form.querySelector('#fb-person');
  const target = form.querySelector('#fb-target');
  const note = form.querySelector('#fb-note');
  const statusSel = form.querySelector('#fb-status');
  const date = form.querySelector('#fb-date');
  const okPerson = !person || !!person.value;
  const okTarget = !!(target && target.value);
  const okNote = !!(note && note.value.trim().length >= 5);
  if (person) person.closest('.field').dataset.invalid = String(!okPerson);
  if (target) target.closest('.field').dataset.invalid = String(!okTarget);
  if (note) note.closest('.field').dataset.invalid = String(!okNote);
  if (!okPerson || !okTarget || !okNote) {
    toast('请补全随访对象、关联事项与执行情况', 'error');
    const first = !okPerson ? person : (!okTarget ? target : note);
    if (first) first.focus();
    return;
  }
  const personLabel = !person ? '本人' : person.value === 'SELF' ? '本人'
    : person.value === 'FAMILY' ? '家属 / 照护者'
      : ((RESIDENTS.find(function (r) { return r.id === person.value; }) || {}).name || person.value);
  const item = {
    id: 'FB-' + String(32 + FEEDBACK.length).padStart(4, '0'),
    date: (date && date.value ? date.value.slice(5) : shortDate()) + ' ' + nowHHMM(),
    person: personLabel,
    target: target.options[target.selectedIndex].text,
    status: statusSel ? statusSel.value : '已执行',
    note: note.value.trim(),
    by: '本人',
  };
  const btn = form.querySelector('button[type="submit"]');
  const connected = !!(window.LumenAPI && window.LumenAPI.isConnected && window.LumenAPI.isConnected());
  if (btn) { btn.disabled = true; btn.textContent = '提交中…'; }
  if (connected && window.LumenAPI.feedbackCreate) {
    const res = await window.LumenAPI.feedbackCreate('effect', item.note).catch(function () { return null; });
    if (!res || !res.ok) {
      if (btn) { btn.disabled = false; btn.textContent = '提交反馈'; }
      toast('反馈未写入后端，请稍后重试；填写内容已保留', 'error');
      return;
    }
  }
  FEEDBACK.unshift(item);
  if (btn) { btn.disabled = false; btn.textContent = '提交反馈'; }
  form.reset();
  renderView();
  toast(connected ? '反馈已写入后端' : '反馈已记录（未写入后端）');
}

window.openDetail = openDetail;
