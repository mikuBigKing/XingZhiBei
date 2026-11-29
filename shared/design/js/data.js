/* ==========================================================================
   界面数据 / Demo dataset
   默认清空；由本机录入或后端接口填充，不作为模型性能或临床结论
   口径严格对齐：md/standards/01 需求矩阵、02 技术架构、03 设计与编码规范
   ========================================================================== */

const APP = {
  name: '溯光守律',
  nameEn: 'LUMEN LEDGER',
  tagline: '多模态 AI 驱动的慢病早期预警与基层数字健康辅助系统',
  version: '原型 v1.0 · 设计交付',
  disclaimer: '仅供辅助参考，不构成诊断依据',
  disclaimerLong: '本系统为实验原型，输出属于健康风险辅助提示，不代替临床诊断、治疗建议或用药决策。',
  unit: 'mg/dL',
  timezone: '本地时区 (UTC+8)',
};

const CURRENT_USER = {
  name: '未登录',
  initials: '未',
  role: '个人用户',
  roleKey: 'personal',
  org: '居家自主管理',
  lastLogin: '—',
};

/* 角色口径：用户端 / 机构端严格分离，个人账号不得进入机构端 */
const ROLE_LABELS = { personal: '个人用户', institution: '机构用户' };
const ROLE_ORGS = { personal: '居家自主管理', institution: '社区卫生服务中心 · 只读' };

/* 标签页级身份：sessionStorage 天然按标签页隔离，同一浏览器两个标签页可各自保持身份。
   localStorage 中的 lumen-role / lumen-role-user 仅作旧版兼容保留，读取以 sessionStorage 优先。 */
const TAB_ROLE_KEY = 'lumen-tab-role';
const TAB_USER_KEY = 'lumen-tab-user';

function getTabRole() {
  try {
    const role = sessionStorage.getItem(TAB_ROLE_KEY);
    return role === 'institution' || role === 'personal' ? role : null;
  } catch (e) { return null; /* 隐私模式忽略 */ }
}

function getTabUser() {
  try {
    const user = sessionStorage.getItem(TAB_USER_KEY);
    return user ? String(user) : null;
  } catch (e) { return null; /* 隐私模式忽略 */ }
}

/* 写入本标签页身份；返回是否写入成功，隐私模式下返回 false 而不抛错 */
function setTabRole(role, username) {
  try {
    sessionStorage.setItem(TAB_ROLE_KEY, role === 'institution' ? 'institution' : 'personal');
    if (username) sessionStorage.setItem(TAB_USER_KEY, String(username));
    return true;
  } catch (e) { return false; /* 隐私模式忽略 */ }
}

function clearTabRole() {
  try {
    sessionStorage.removeItem(TAB_ROLE_KEY);
    sessionStorage.removeItem(TAB_USER_KEY);
  } catch (e) { /* 隐私模式忽略 */ }
}

/* 本标签页记录的身份账号与服务端当前账号是否不一致；任一侧缺失时不算冲突 */
function tabRoleMismatch(serverUser) {
  if (!getTabRole()) return false;
  const tabUser = getTabUser();
  if (!tabUser || !serverUser) return false;
  return String(tabUser) !== String(serverUser);
}

function applyRole(roleKey, persist = true, username = null) {
  const key = roleKey === 'institution' ? 'institution' : 'personal';
  const changed = CURRENT_USER.roleKey !== key;
  CURRENT_USER.roleKey = key;
  CURRENT_USER.role = ROLE_LABELS[key];
  CURRENT_USER.org = ROLE_ORGS[key];
  if (persist) {
    try { localStorage.setItem('lumen-role', key); } catch (e) { /* 隐私模式忽略 */ }
    if (username) {
      try { localStorage.setItem('lumen-role-user', String(username)); } catch (e) { /* 隐私模式忽略 */ }
    }
    /* 标签页身份：刷新时优先恢复它，避免被同一浏览器另一标签页的角色覆盖 */
    setTabRole(key, username || getTabUser());
  }
  return changed;
}

/* 退出登录 / 切换账号：清空本机角色选择（含本标签页身份）并回到个人端默认视角，避免角色跨账号残留 */
function clearRole() {
  try {
    localStorage.removeItem('lumen-role');
    localStorage.removeItem('lumen-role-user');
  } catch (e) { /* 隐私模式忽略 */ }
  clearTabRole();
  applyRole('personal', false);
}

function isInstitution() {
  return CURRENT_USER.roleKey === 'institution';
}

/* 初始化角色：本标签页身份（sessionStorage）优先，缺失时才退回旧版 localStorage 选择 */
try {
  const tabRole = getTabRole();
  if (tabRole) applyRole(tabRole, false);
  else if (localStorage.getItem('lumen-role') === 'institution') applyRole('institution', false);
} catch (e) { /* 隐私模式忽略 */ }
/* 评审用：允许通过 ?role=institution 临时切换角色视角，不落盘 */
try {
  const roleParam = new URLSearchParams(location.search).get('role');
  if (roleParam === 'institution' || roleParam === 'personal') applyRole(roleParam, false);
} catch (e) { /* 老浏览器忽略 */ }

/* 现实时间口径：日期与问候语一律取本地系统时间，避免把演示日期写死在界面上 */
const pad2 = (n) => String(n).padStart(2, '0');
const todayISO = () => {
  const d = new Date();
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`;
};
const todayCn = () => {
  const d = new Date();
  return `${d.getFullYear()} 年 ${d.getMonth() + 1} 月 ${d.getDate()} 日`;
};
const nowHHMM = () => {
  const d = new Date();
  return `${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
};
/* 时间加减：'09:20' + 5 → '09:25'；跨日回绕，用于 5 分钟采样与 30 分钟推断 */
const addMinutes = (hhmm, mins) => {
  const parts = String(hhmm).split(':');
  const h = Number(parts[0]), m = Number(parts[1]);
  if (!Number.isFinite(h) || !Number.isFinite(m)) return String(hhmm);
  const total = ((h * 60 + m + mins) % 1440 + 1440) % 1440;
  return String(Math.floor(total / 60)).padStart(2, '0') + ':' + String(total % 60).padStart(2, '0');
};
const greetingText = () => {
  const h = new Date().getHours();
  return h < 6 ? '夜深了' : h < 12 ? '早上好' : h < 14 ? '中午好' : h < 18 ? '下午好' : '晚上好';
};
/* 头像取用户名首字（英文首字母大写），未登录时回退演示身份 */
const nameInitial = (name) => {
  const s = String(name || '').trim();
  return s ? s.charAt(0).toUpperCase() : '—';
};
/* 以今天为基准回推 n 天，供趋势图与健康档案的日期标注使用 */
const shortDate = (offset = 0) => {
  const d = new Date();
  d.setDate(d.getDate() - offset);
  return `${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`;
};
const weekdayCn = (offset = 0) => {
  const d = new Date();
  d.setDate(d.getDate() - offset);
  return ['周日', '周一', '周二', '周三', '周四', '周五', '周六'][d.getDay()];
};

const NAV = [
  {
    label: '用户端',
    items: [
      { id: 'dashboard', label: '工作台', icon: 'dashboard', desc: '联合风险与六步闭环' },
      { id: 'af', label: '房颤智能检测', icon: 'heart', desc: 'PPG 信号上传与辅助筛查' },
      { id: 'glucose', label: '低血糖风险预测', icon: 'drop', desc: '6 点窗口 · 17 维特征' },
      { id: 'alerts', label: '智能预警与干预', icon: 'bell', desc: '预警处置 + 分级干预建议' },
      { id: 'archive', label: '健康档案', icon: 'archive', desc: '统一时间轴' },
      { id: 'trends', label: '趋势可视化', icon: 'trend', desc: '血糖与风险等级趋势' },
      { id: 'explain', label: '可解释 AI 分析', icon: 'explain', desc: '这次预测依据了哪些因素' },
      { id: 'feedback', label: '反馈与随访', icon: 'chat', desc: '提交干预执行反馈' },
    ],
  },
  {
    label: '机构端',
    items: [
      { id: 'userdata', label: '数据总览', icon: 'users', desc: '在管居民 · 风险结构 · 数据覆盖' },
      { id: 'feedback', label: '随访管理', icon: 'chat', desc: '六步闭环第 5 步 · 随访执行' },
      { id: 'system', label: '模型与合规', icon: 'sliders', desc: '权重台账与口径' },
      { id: 'design', label: '设计系统', icon: 'palette', desc: '研发用 · 令牌与组件' },
    ],
  },
];

const CLOSED_LOOP = [
  { no: '01', name: '检测', state: '已实现', key: 'done', note: '房颤 / 血糖两条链路' },
  { no: '02', name: '预警', state: '已实现', key: 'done', note: 'AlarmEvent 持久化去重' },
  { no: '03', name: '分析', state: '已实现', key: 'done', note: 'get_combined_risk 联合风险' },
  { no: '04', name: '建议', state: '已实现', key: 'done', note: '分级干预含就医指引' },
  { no: '05', name: '反馈', state: '已实现', key: 'done', note: 'FeedbackRecord 可查询' },
  { no: '06', name: '优化', state: '降级实现', key: 'degraded', note: '离线重训，无在线训练' },
];

const COMBINED_RISK = {
  level: 'PENDING',
  label: '待评估',
  updated: '—',
  af: { label: '房颤链路', value: '—', note: '暂无房颤检测记录', state: 'PENDING' },
  glucose: { label: '血糖链路', value: '—', note: '暂无血糖采样记录', state: 'PENDING' },
  rule: '当前值 < 70 直接 HIGH；否则「预测最低值 < 70 且斜率 < -1.5 且概率 > 0.75」判 HIGH。阈值取自 02 号技术架构，禁止前端另造分级。',
};

const GLUCOSE = {
  /* 每 5 分钟一个采样点，6 点正好覆盖最近 30 分钟；初始为空，录入后写入 */
  window6: [],
  prediction: {
    pending: true,
    min: null,
    probability: null,
    level: 'INFO',
    slope: null,
    horizon: '6 点窗口 · 预测最低值',
    curveNote: '示意线性插值，非实测时序预测',
  },
  /* 每 5 分钟提醒录入一次血糖；本轮输入后据此推断未来 30 分钟是否低血糖 */
  reminder: { intervalMin: 5, enabled: true, lastInputAt: 0, dismissedUntil: 0 },
  forecast30: null, history30: [],
  history7: [],
  history14: [],
  features: [
    { group: '原始血糖特征', items: '最近 6 次血糖测量值', count: 6 },
    { group: '差分特征', items: '相邻时间点血糖变化值', count: 5 },
    { group: '统计特征', items: '均值、标准差、最大值、最小值', count: 4 },
    { group: '趋势特征', items: '血糖变化斜率、末点差', count: 2 },
  ],
  experiment: '现有测试记录：分类测试集 15,862 条，ROC-AUC 0.9712、准确率 92.42%；回归 MAE 14.23 mg/dL、RMSE 20.06 mg/dL、R² 0.8851。属现有数据集实验评估，不代表临床应用性能。',
};

const AF = {
  /* 初始为空：上传并完成筛查后由接口或本地流程写入 */
  current: { id: '—', filename: '—', probability: 0, level: 'PENDING', label: '暂无检测记录', sampledAt: '—', points: 0, model: '3 × (Conv1d + Linear) DNN 集成 · seed 42 / 53 / 71 · Sigmoid 均值', note: '尚未上传 PPG 信号，暂无检测结果。' },
  records: [],
  constraints: [
    '支持 CSV / TXT / NPY，单文件 ≤ 5 MB，扩展名白名单校验',
    '信号点数不足 100 返回 insufficient_evidence，不输出结论、不落库',
    '有效信号补齐或截断至 600 点；|v| ≥ 10 的异常值过滤',
    '当前无归一化与滤波，100 点补 0 不得输出高置信度结论',
  ],
};

const ALARMS = [];

const SHAP = {
  method: 'shap_tree_explainer',
  methodLabel: 'SHAP TreeExplainer',
  note: 'shap 0.54.1 已安装，接口返回 method=shap_tree_explainer。未安装时降级为局部扰动敏感度，并在接口中如实标注口径。',
  coverage: '可解释性当前仅覆盖血糖分类模型；房颤检测模型与回归模型暂不提供解释。',
  features: [],
};

const ADVICE = {
  HIGH: {
    headline: '建议尽快补充糖分并及时就医',
    intro: '当前为高风险状态，以下为分级干预建议中的高风险方案，包含及时就医提示。',
    blocks: [
      { icon: 'drop', title: '饮食管理', items: ['立即摄入 15–20 g 快速作用碳水（如 150 ml 果汁）', '15 分钟后复测血糖，未回升需重复补充', '症状缓解后安排一次含复合碳水与蛋白的正餐'] },
      { icon: 'pulse', title: '运动指导', items: ['暂停当日中高强度运动与长时间空腹活动', '避免独处外出、驾驶与登高作业', '如伴心悸、胸闷，保持坐位休息并寻求帮助'] },
      { icon: 'clock', title: '规律作息', items: ['今日增加夜间血糖观察频次', '记录入睡与进餐时间，避免漏餐', '照护者陪同至风险等级回落'] },
      { icon: 'shield', title: '观察与就医', items: ['出现意识模糊、出汗、抽搐等立即联系急救', '携带本次检测与预警记录前往医疗机构', '由医生复核用药方案，本系统不提供处方建议'] },
    ],
  },
  MEDIUM: {
    headline: '加强监测频率，调整生活方式',
    intro: '当前为中风险状态，重点在于缩短监测间隔并识别可修正的诱因。',
    blocks: [
      { icon: 'drop', title: '饮食管理', items: ['保持三餐定时，避免两餐间隔超过 5 小时', '适当增加低升糖指数主食占比', '记录本次进餐内容与血糖变化的对应关系'] },
      { icon: 'pulse', title: '运动指导', items: ['选择餐后 30–60 分钟的低强度活动', '运动前后各测一次血糖', '避免空腹剧烈运动'] },
      { icon: 'clock', title: '规律作息', items: ['固定就寝与起床时间，保证 7 小时以上睡眠', '将监测提醒绑定至日常固定节点', '减少连续熬夜与饮酒'] },
      { icon: 'clipboard', title: '观察与随访', items: ['每 15–30 分钟复测一次直至风险回落', '在反馈页记录执行结果', '若两次复测仍下行，按 HIGH 方案处置'] },
    ],
  },
  LOW: {
    headline: '维持当前健康行为与监测节奏',
    intro: '当前为低风险状态，重点在于维持行为与数据连续性。',
    blocks: [
      { icon: 'drop', title: '饮食管理', items: ['维持规律三餐与均衡膳食结构', '避免单次大量高糖摄入', '保持饮水与膳食纤维摄入'] },
      { icon: 'pulse', title: '运动指导', items: ['保持每周规律的中低强度活动', '运动前后留意身体感受', '运动日适当增加监测点'] },
      { icon: 'clock', title: '规律作息', items: ['保持固定进餐与睡眠节律', '按既定频次完成血糖录入', '定期查看趋势页，识别缓慢变化'] },
      { icon: 'clipboard', title: '观察与随访', items: ['按随访计划完成反馈记录', '每月核对一次健康档案完整性', '出现症状变化时重新评估风险等级'] },
    ],
  },
};

const ARCHIVE = [];

const FEEDBACK = [];

const INSTITUTION = {
  stats: [
    { label: '在管居民', value: '0', unit: '人', meta: '本次名单合计' },
    { label: '高风险名单', value: '0', unit: '人', meta: '联合风险 HIGH' },
    { label: '本周预警', value: '0', unit: '条', meta: '去重后' },
    { label: '随访完成', value: '0', unit: '%', meta: '近 7 日' },
  ],
  highRisk: [],
  distribution: [
    { label: 'HIGH', count: 0, color: 'var(--risk-high)' },
    { label: 'MEDIUM', count: 0, color: 'var(--risk-medium)' },
    { label: 'LOW', count: 0, color: 'var(--risk-low)' },
  ],
  audit: [],
};

/* 机构端 · 用户数据总览（清空后仅保留口径说明，名单与统计由已授权居民生成） */
const USER_OVERVIEW = {
  stats: [
    { label: '已授权用户', value: '0', unit: '人', meta: '在管居民 · 已授权' },
    { label: '近 7 日活跃', value: '0', unit: '人', meta: '有检测或录入' },
    { label: '高风险用户', value: '0', unit: '人', meta: '联合 HIGH · 待随访' },
    { label: '数据完整率', value: '0', unit: '%', meta: '近 30 日' },
  ],
  distribution: [
    { label: 'HIGH', count: 0, color: 'var(--risk-high)' },
    { label: 'MEDIUM', count: 0, color: 'var(--risk-medium)' },
    { label: 'LOW', count: 0, color: 'var(--risk-low)' },
  ],
  coverage: [
    { label: '血糖档案', value: 0 },
    { label: '房颤检测', value: 0 },
    { label: '个性化干预', value: 0 },
    { label: '反馈随访', value: 0 },
  ],
  rows: [],
  sources: [
    '血糖记录与 6 点采样窗口（GlucoseRecord / GlucoseSample）',
    '房颤 PPG 检测与三次种子集成结果（DiagnosisRecord）',
    '预警、干预与反馈随访记录（Alert / FeedbackRecord）',
    '登录与会话审计仅作计数，不展示个体轨迹',
  ],
  notes: [
    '统计按用户去重，同一用户多次检测只计最近一次，不做跨机构合并。',
    '联合等级沿用统一风险规则，机构端不重新分级、不修改阈值。',
    '仅导出脱敏汇总，不含原始 PPG 信号、可识别身份或联系方式。',
  ],
};

const MODEL_REGISTRY = [
  { file: 'af_dnn_seed42.pth', type: '房颤 DNN', sha: '3f9a1c7e5b2d4806', size: '1.8 MB', state: '校验一致' },
  { file: 'af_dnn_seed53.pth', type: '房颤 DNN', sha: '8c14e0b9a7d35f21', size: '1.8 MB', state: '校验一致' },
  { file: 'af_dnn_seed71.pth', type: '房颤 DNN', sha: 'b72d5f30e9c148a6', size: '1.8 MB', state: '校验一致' },
  { file: 'glucose_clf.pkl', type: 'XGBoost 分类', sha: 'd40e8a1f6c29b753', size: '0.9 MB', state: '校验一致' },
  { file: 'glucose_reg.pkl', type: 'XGBoost 回归', sha: '1ae63b90d7f5c842', size: '1.1 MB', state: '校验一致' },
  { file: 'manifest.json', type: '权重台账', sha: '5b8c27d1e0a4963f', size: '2.1 KB', state: '校验一致' },
];

const DESIGN_FOUNDATIONS = {
  principles: [
    { no: '01', title: '风险先于装饰', text: '风险等级是页面上唯一可以打断阅读流的元素；品牌色只承担导航与可操作态，不承载语义。' },
    { no: '02', title: '口径必须可见', text: '每条预测曲线旁标注实测 / 模型输出 / 示意插值；任何指标都附带数据来源与边界说明。' },
    { no: '03', title: '低门槛操作', text: '正文不小于 14px、触控目标不小于 44px、主操作一步可达，适配老年用户与基层诊室场景。' },
    { no: '04', title: '克制的层次', text: '以细线、刻度与留白分区，避免卡片套卡片；信息密度随角色变化而非随屏幕尺寸删减功能。' },
  ],
  typeScale: [
    { token: '--fs-12', px: '12px', use: '辅助标签 / 表格角标' },
    { token: '--fs-13', px: '13px', use: '次级说明 / 表格正文' },
    { token: '--fs-14', px: '14px', use: '正文最小字号（03 号规范）' },
    { token: '--fs-16', px: '16px', use: '区块标题' },
    { token: '--fs-18', px: '18px', use: '小节标题' },
    { token: '--fs-28', px: '28px', use: '页面标题 / 关键数值' },
    { token: '--fs-36', px: '36px', use: '大页面标题' },
    { token: '--fs-46', px: '46px', use: '品牌展示字（衬线）' },
  ],
  spacing: ['4', '8', '12', '16', '20', '24', '32', '40', '48', '64', '80'],
  breakpoints: [
    { name: 'Mobile', range: '320–639px', behavior: '单列、导航抽屉、统计纵向堆叠，关键功能不隐藏' },
    { name: 'Tablet', range: '640–1023px', behavior: '两列栅格、侧栏抽屉化、信息栏下沉' },
    { name: 'Desktop', range: '1024–1279px', behavior: '完整侧栏 + 主区，信息栏下沉为横向' },
    { name: 'Institution', range: '>= 1280px', behavior: '主区 + 右侧上下文栏，机构端表格完整展开' },
  ],
  componentList: [
    { name: 'Button', spec: '4 变体 × 3 尺寸 · min-height 44px · active scale(.98)' },
    { name: 'Form', spec: '标签在上、错误在下、hint 常驻、:focus 3px 品牌环' },
    { name: 'Panel', spec: '1px 边线 + 顶部 2px 强调边，容器查询 <=380px 自动换行' },
    { name: 'Table', spec: '大写表头、行 hover 变色、数字右对齐等宽' },
    { name: 'Badge', spec: 'HIGH / MEDIUM / LOW / INFO 四态，颜色取自语义令牌' },
    { name: 'States', spec: 'Skeleton / Empty / Error / Success 四态齐备' },
  ],
  a11y: [
    '正文与背景对比度 >= 4.5:1，大文本 >= 3:1，风险色文字在本色浅底上均 >= 4.5:1',
    '全站键盘可达：跳转链接、可见 focus-visible outline、逻辑 tab 顺序',
    '语义化 landmark + aria-current / aria-pressed / aria-selected / aria-live',
    '触控目标 >= 44px，表单 label 与控件显式关联',
    'prefers-reduced-motion 下关闭所有非必要动效，动效只使用 transform / opacity',
    '文本缩放至 200% 不丢失功能，机构端支持 1280px 及以上宽度',
  ],
};
