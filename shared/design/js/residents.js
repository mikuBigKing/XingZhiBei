/* ==========================================================================
   机构端在管居民 / 单一数据源
   --------------------------------------------------------------------------
   - 用户名单、高风险名单、统计数字、个人档案全部读 RESIDENTS，避免多份名单互相对不上
   - 新增居民后调用 syncResidentViews()，列表与统计同时更新
   - 默认清空；由机构端新增或后端同步，非真实居民数据
   ========================================================================== */

const RESIDENTS = [];

const WEEKLY_ALARMS = [];

const RESIDENT_FOLLOWUPS = [];

let residentSeq = 1302;

function residentById(id) {
  return RESIDENTS.find(function (r) { return r.id === id; }) || null;
}

/* 展示层脱敏：入库可存真实姓名，列表/档案/导出统一走这里 */
function maskResidentName(name) {
  const s = String(name === null || name === undefined ? '' : name).trim();
  if (!s) return '—';
  if (s.indexOf('*') >= 0) return s;
  const chars = Array.from(s);
  if (chars.length === 1) return '*';
  if (chars.length === 2) return chars[0] + '*';
  return chars[0] + '*' + chars[chars.length - 1];
}

function residentDisplayName(r) {
  if (r && r.account) return r.account;
  return r ? maskResidentName(r.name) : '—';
}

function residentDistribution() {
  function count(level) {
    return RESIDENTS.filter(function (r) { return r.level === level; }).length;
  }
  return [
    { label: 'HIGH', count: count('HIGH'), color: 'var(--risk-high)' },
    { label: 'MEDIUM', count: count('MEDIUM'), color: 'var(--risk-medium)' },
    { label: 'LOW', count: count('LOW'), color: 'var(--risk-low)' },
  ];
}

function residentAlarms(id) {
  return WEEKLY_ALARMS.filter(function (a) { return a.residentId === id; });
}

function residentFollowups(id) {
  return RESIDENT_FOLLOWUPS.filter(function (f) { return f.residentId === id; });
}

/* 依据当前血糖值判定初始等级，口径与后端 get_risk_level 的阈值保持一致 */
function levelFromGlucose(v) {
  const n = Number(v);
  if (!Number.isFinite(n)) return 'PENDING';
  if (n < 70) return 'HIGH';
  if (n < 85) return 'MEDIUM';
  return 'LOW';
}

function nextResidentId() {
  let id;
  do {
    id = 'U-' + residentSeq;
    residentSeq += 1;
  } while (residentById(id));
  return id;
}

function addResidentRecord(input) {
  const now = new Date();
  const stamp = pad2(now.getMonth() + 1) + '-' + pad2(now.getDate()) + ' ' +
    pad2(now.getHours()) + ':' + pad2(now.getMinutes());
  const glucose = Number(input.glucose);
  const rec = {
    id: nextResidentId(),
    name: input.name,
    age: Number(input.age),
    sex: input.sex,
    level: levelFromGlucose(input.glucose),
    glucose: String(input.glucose),
    af: '—',
    last: stamp,
    status: input.status || '已授权',
    org: input.org || '第 1 家庭医生团队',
    phone: input.phone || '—',
    authorizedAt: todayISO(),
    alarmCount: 0,
    followup: '待随访',
    tags: input.tags || [],
    active7: true,
    glucoseSeries: Number.isFinite(glucose) ? [glucose] : [],
    note: '本次新增居民，暂无更多历史记录。',
  };
  RESIDENTS.push(rec);
  syncResidentViews();
  return rec;
}

/* 名单 / 统计 / 分布 一次性同步：任何新增或改动后调用 */
function syncResidentViews() {
  const active = RESIDENTS.filter(function (r) { return r.active7; }).length;
  const authorized = RESIDENTS.filter(function (r) { return r.status === '已授权'; }).length;
  const done = RESIDENT_FOLLOWUPS.filter(function (f) { return f.status === '已完成'; }).length;
  const high = RESIDENTS.filter(function (r) { return r.level === 'HIGH'; });
  const watch = RESIDENTS.filter(function (r) { return r.level === 'HIGH' || r.level === 'MEDIUM'; });
  const complete = RESIDENTS.filter(function (r) { return r.glucose && r.glucose !== '—' && r.af && r.af !== '—'; }).length;

  INSTITUTION.highRisk = watch;
  INSTITUTION.distribution = residentDistribution();
  INSTITUTION.stats = [
    { label: '在管居民', value: String(RESIDENTS.length), unit: '人', meta: '本次名单合计 · 点击查看', action: 'view-residents' },
    { label: '高风险名单', value: String(high.length), unit: '人', meta: '联合风险 HIGH · 点击查看', action: 'view-highrisk' },
    { label: '本周预警', value: String(WEEKLY_ALARMS.length), unit: '条', meta: '按居民去重 · 点击查看', action: 'view-alarms' },
    { label: '随访完成', value: String(Math.round((done / Math.max(RESIDENT_FOLLOWUPS.length, 1)) * 100)), unit: '%', meta: done + ' / ' + RESIDENT_FOLLOWUPS.length + ' 条已完成 · 点击查看', action: 'view-followups' },
  ];

  USER_OVERVIEW.rows = RESIDENTS;
  USER_OVERVIEW.distribution = INSTITUTION.distribution;
  USER_OVERVIEW.stats = [
    { label: '已授权用户', value: String(authorized), unit: '人', meta: '名单内已授权 · 点击查看', action: 'view-residents' },
    { label: '近 7 日活跃', value: String(active), unit: '人', meta: '有检测或录入', action: 'view-residents' },
    { label: '高风险用户', value: String(high.length), unit: '人', meta: '联合 HIGH · 待随访', action: 'view-highrisk' },
    { label: '数据完整率', value: String(RESIDENTS.length ? Math.round((complete / RESIDENTS.length) * 100) : 0), unit: '%', meta: '近 30 日 · 血糖与房颤均有记录' },
  ];
}

syncResidentViews();
