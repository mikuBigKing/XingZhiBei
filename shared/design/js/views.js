/* ==========================================================================
   页面视图 / 13 个页面模板（#/advice 保留为兼容别名）
   内容严格对应计划书八大模块、六步闭环、机构端与 03 号 UI 规范
   ========================================================================== */

const V = {};

const levelText = (l) => ({ HIGH: '高风险', MEDIUM: '中风险', LOW: '低风险', PENDING: '待评估', INFO: '提示' }[l] || l);
const esc = C.esc;
/* 渲染兜底：字段缺失时不要把 undefined / NaN 直接写进 DOM */
const safeText = (v, d = '—') => (v === null || v === undefined || v === '' ? d : String(v));
const safeList = (v) => (Array.isArray(v) ? v : []);

const H = {
  riskBadge: (level, text) => `<span class="badge badge--risk" data-risk="${level === 'PENDING' ? 'INFO' : level}"><span class="badge__dot"></span>${esc(text || levelText(level))}</span>`,
  pageHead: (o) => `
    <div class="page-head">
      <div>
        <div class="page-head__eyebrow">${esc(o.eyebrow || 'LUMEN LEDGER')}</div>
        <h1 class="t-h1">${esc(o.title)}</h1>
        ${o.desc ? `<p class="page-head__desc">${o.desc}</p>` : ''}
      </div>
      ${o.actions ? `<div class="page-head__actions">${o.actions}</div>` : ''}
    </div>`,
  panel: (o) => `
    <section class="panel ${o.accent ? 'panel--accent' : ''} ${o.cls || ''}" ${o.id ? `id="${o.id}"` : ''}>
      ${o.title ? `<div class="panel__head"><div><div class="panel__title">${esc(o.title)}</div>${o.sub ? `<div class="panel__sub">${esc(o.sub)}</div>` : ''}</div>${o.actions || ''}</div>` : ''}
      <div class="panel__body ${o.tight ? 'panel__body--tight' : ''}">${o.body}</div>
      ${o.foot ? `<div class="panel__foot">${o.foot}</div>` : ''}
    </section>`,
  alert: (type, title, text) => `<div class="alert" data-risk="${type}" role="status">${I[type === 'HIGH' ? 'warning' : type === 'MEDIUM' ? 'warning' : type === 'LOW' ? 'checkCircle' : 'info'](18)}<div><span class="alert__title">${esc(title)}</span>${esc(text)}</div></div>`,
  disclaimer: () => `<div class="footnote">${I.shield(14)}<span><strong>${esc(APP.disclaimer)}</strong> · ${esc(APP.disclaimerLong)}</span></div>`,
  sectionLabel: (t) => `<div class="section-label"><span class="t-label">${esc(t)}</span></div>`,
  legend: () => `<div class="legend"><span class="legend__item"><span class="legend__swatch"></span>实测采样</span><span class="legend__item"><span class="legend__swatch legend__swatch--dashed"></span>示意线性插值（非实测预测）</span><span class="legend__item"><span class="legend__swatch legend__swatch--threshold"></span>70 mg/dL 参考线</span><span class="legend__item"><span class="legend__swatch legend__swatch--area"></span>血糖区间</span></div>`,
  legendTrend: () => `<div class="legend"><span class="legend__item"><span class="legend__swatch"></span>实测采样</span><span class="legend__item"><span class="legend__swatch legend__swatch--threshold"></span>70 mg/dL 参考线</span><span class="legend__item"><span class="legend__swatch legend__swatch--area"></span>血糖区间</span><span class="legend__item">本图不含预测曲线</span></div>`,
  skeleton: (lines = 4) => `<div aria-busy="true" aria-label="内容加载中">${Array.from({ length: lines }, (_, i) => `<div class="skeleton skeleton-line" style="width:${[92, 76, 84, 60, 70][i % 5]}%"></div>`).join('')}</div>`,
  empty: (title, desc, action) => `<div class="empty">${I.archive(34)}<div class="empty__title">${esc(title)}</div><div class="empty__desc">${esc(desc)}</div>${action || ''}</div>`,
  /* 值默认按纯文本转义输出；确需嵌入组件 HTML 时用 H.raw() 显式声明，避免把用户输入当标记解析 */
  kv: (rows) => `<div class="kv">${rows.map(([k, v]) => `<div class="kv__row"><div class="kv__key">${esc(k)}</div><div class="kv__val">${v && v.__raw ? v.__raw : esc(v === null || v === undefined ? '—' : v)}</div></div>`).join('')}</div>`,
  raw: (html) => ({ __raw: String(html) }),
  statRow: (stats) => `<div class="stat-row">${stats.map((s) => {
    const body = `<div class="stat__label">${esc(s.label)}</div><div class="stat__value">${esc(s.value)}<span class="stat__unit">${esc(s.unit || '')}</span></div><div class="stat__meta">${esc(s.meta || '')}</div>${s.action ? '<span class="stat__more">查看明细 →</span>' : ''}`;
    return s.action
      ? `<button type="button" class="stat stat--link" data-action="${esc(s.action)}" aria-label="${esc(s.label)}，${esc(s.value)}${esc(s.unit || '')}，点击查看明细">${body}</button>`
      : `<div class="stat">${body}</div>`;
  }).join('')}</div>`,
  /* 5 分钟录入提醒：状态、倒计时与到期提示由 app.js 的 reminderTick() 实时填充 */
  reminder: () => `<div class="reminder" id="glucose-reminder" data-state="due" role="status">
    <span class="reminder__icon">${I.clock(18)}</span>
    <div class="u-grow"><div class="reminder__title">每 5 分钟录入一次血糖</div><div class="reminder__text" id="reminder-text">正在读取上次录入时间…</div></div>
    <span class="reminder__clock" id="reminder-clock">--:--</span>
    <button class="btn btn--primary btn--sm" data-action="input-glucose">现在录入</button>
    <button class="icon-btn icon-btn--sm" data-action="reminder-dismiss" aria-label="本次提醒稍后再说">${I.close(14)}</button>
  </div>`,
};

/* 30 分钟推断由 app.js 渲染；数据缺失或异常时保留可读兜底 */
const FORECAST30_FALLBACK = '<div class="t-body">暂无足够采样点，录入一次血糖后即可生成 30 分钟推断。</div>';
const safeForecast30 = () => {
  try {
    const html = typeof forecast30Html === 'function' ? forecast30Html() : '';
    return html && String(html).trim() ? html : FORECAST30_FALLBACK;
  } catch (e) {
    return FORECAST30_FALLBACK;
  }
};

/* ======================================================================== 01 工作台 */
V.dashboard = () => {
  const pendingAlarms = ALARMS.filter((a) => a.state === '待处理').length;
  const quick = [
    { icon: 'upload', title: '上传 PPG 信号', desc: '房颤辅助筛查 · 600 点', view: 'af' },
    { icon: 'drop', title: '录入血糖采样', desc: '每 5 分钟一点 · 6 点窗口', view: 'glucose' },
    { icon: 'bell', title: '处理待办预警', desc: pendingAlarms ? pendingAlarms + ' 条待处理' : '暂无待处理预警', view: 'alerts' },
    { icon: 'chat', title: '填写随访反馈', desc: '闭环第 5 步', view: 'feedback' },
  ];
  const recentItems = ARCHIVE.length && ARCHIVE[0] && Array.isArray(ARCHIVE[0].items) ? ARCHIVE[0].items.slice(0, 4) : [];
  const pendingTodos = ALARMS.filter((a) => a.state === '待处理').slice(0, 3);
  return `
  ${H.pageHead({
    eyebrow: 'OVERVIEW / 总览',
    title: `${greetingText()}，${CURRENT_USER.name}`,
    desc: `${todayCn()} · 双病种联合风险更新于 ${esc(COMBINED_RISK.updated)}。${window.LumenAPI && window.LumenAPI.isConnected && window.LumenAPI.isConnected() ? '以下内容来自当前账号的真实记录。' : '当前账号暂无记录，数据由本机录入生成。'}`,
    actions: `<button class="btn btn--secondary" data-go="glucose">${I.drop(16)} 录入血糖</button><button class="btn btn--primary" data-go="alerts">${I.bell(16)} 查看预警</button>`,
  })}
  ${H.reminder()}
  <div class="page-grid">
    <div class="stack">
      ${H.panel({
        accent: true, title: '双病种联合风险', sub: 'get_combined_risk · 房颤与血糖链路协同评估',
        actions: `<span class="u-mono-label">更新 ${esc(COMBINED_RISK.updated)} · ${esc(APP.timezone)}</span>`,
        body: `<div class="grid grid--7-5">
          <div>
            <div class="u-row-tight" style="margin-bottom:var(--sp-3)">${H.riskBadge(COMBINED_RISK.level)}<span class="t-small">取两条链路中较高等级</span></div>
            <div class="t-h1" style="font-size:var(--fs-36);line-height:1.1">${esc(levelText(COMBINED_RISK.level))}</div>
            <div class="t-small" style="margin-top:var(--sp-2)">更新时间 ${esc(COMBINED_RISK.updated)} · 两条链路各自判定后取较高者，不另造综合分值</div>
            <div class="risk-bar" data-risk="${COMBINED_RISK.level === 'PENDING' ? 'INFO' : COMBINED_RISK.level}" style="margin-top:var(--sp-5)"><span style="width:${COMBINED_RISK.level === 'HIGH' ? 100 : COMBINED_RISK.level === 'MEDIUM' ? 62 : COMBINED_RISK.level === 'LOW' ? 26 : 0}%"></span></div>
            ${COMBINED_RISK.level === 'PENDING' ? '<div class="t-micro" style="margin-top:var(--sp-2)">暂无评估数据</div>' : ''}
          </div>
          <div class="u-divide-y">
            <div style="padding:var(--sp-3) 0">
              <div class="u-between"><span class="t-small">${esc(COMBINED_RISK.af.label)}</span>${H.riskBadge(COMBINED_RISK.af.state)}</div>
              <div class="t-num t-h2" style="margin-top:6px">${esc(COMBINED_RISK.af.value)}</div>
              <div class="t-micro">${esc(COMBINED_RISK.af.note)}</div>
            </div>
            <div style="padding:var(--sp-3) 0">
              <div class="u-between"><span class="t-small">${esc(COMBINED_RISK.glucose.label)}</span>${H.riskBadge(COMBINED_RISK.glucose.state)}</div>
              <div class="t-num t-h2" style="margin-top:6px">${esc(COMBINED_RISK.glucose.value)}</div>
              <div class="t-micro">${esc(COMBINED_RISK.glucose.note)}</div>
            </div>
          </div>
        </div>`,
        foot: `<div class="footnote">${I.info(14)}<span>${esc(COMBINED_RISK.rule)}</span></div>`,
      })}

      ${H.panel({
        title: '六步干预闭环', sub: '检测 → 预警 → 分析 → 建议 → 反馈 → 优化',
        actions: `<button class="btn btn--quiet btn--sm" data-go="archive">查看档案 ${I.arrowRight(14)}</button>`,
        body: `<div class="steps">${CLOSED_LOOP.map((s) => `<div class="step" data-state="${s.key}"><div class="step__no">${s.no}</div><div class="step__name">${s.name}</div><div class="step__state">${s.state}</div></div>`).join('')}</div>
          <div class="callout" style="margin-top:var(--sp-5)">第 6 步「优化」为<b>降级实现</b>：按版本离线重训并登记权重 SHA-256，系统运行中不会自动更新模型参数。</div>`,
      })}

      ${H.panel({
        title: '快捷操作', sub: '高频任务一步可达',
        tight: true,
        body: `<div class="u-divide-y">${quick.map((q) => `
          <button class="nav-link" style="width:100%;border-radius:0;padding:var(--sp-4) var(--sp-5);text-align:left" data-go="${q.view}">
            <span style="color:var(--brand-700)">${I[q.icon](20)}</span>
            <span class="u-grow"><span class="t-h4" style="display:block">${q.title}</span><span class="t-small">${q.desc}</span></span>
            ${I.chevronRight(16)}
          </button>`).join('')}</div>`,
      })}

      ${H.panel({
        title: '血糖与风险趋势 · 近 7 日', sub: '实测采样 + 风险等级色带',
        actions: `<button class="btn btn--quiet btn--sm" data-go="trends">完整趋势 ${I.arrowRight(14)}</button>`,
        body: `${GLUCOSE.history7.length ? `<div class="chart">${trendChart(GLUCOSE.history7)}</div>
          <div class="legend" style="margin-top:var(--sp-3)"><span class="legend__item"><span class="dot dot--high"></span>HIGH</span><span class="legend__item"><span class="dot dot--medium"></span>MEDIUM</span><span class="legend__item"><span class="dot dot--low"></span>LOW</span><span class="legend__item">单位 mg/dL</span></div>` : H.empty('暂无趋势数据', '录入血糖记录后，这里会显示近 7 日血糖与风险等级趋势。')}`,
      })}
    </div>

    <aside class="app-aside">
      ${H.panel({ title: '今日待办', body: pendingTodos.length ? `<div class="u-divide-y">
        ${pendingTodos.map((a) => `
        <label class="check" style="padding:var(--sp-3) 0"><input type="checkbox" data-todo="${esc(a.id)}"><span><span style="display:block">${esc(a.title)}</span><span class="t-micro">${esc(a.id)}</span></span></label>`).join('')}
      </div>` : H.empty('今日暂无待办', '产生预警或完成一次检测后，待办会自动出现在这里。') })}
      ${H.panel({ title: '风险判定口径', body: `<div class="t-body">${esc(COMBINED_RISK.rule)}</div><div class="rule-ticks" style="margin-top:var(--sp-4)"></div><p class="t-small" style="margin-top:var(--sp-3)">分级颜色与后端 <span class="tag-code">get_risk_level</span> 枚举一致，前端不另造分级。</p>` })}
      ${H.panel({ title: '最近记录', body: recentItems.length ? `<div class="timeline">${recentItems.map((r) => `<div class="tl-item" data-type="${r.type}"><div class="tl-head"><span class="tl-title">${r.title}</span><span class="tl-time">${r.time}</span></div><div class="tl-desc">${r.desc}</div></div>`).join('')}</div>` : H.empty('暂无记录', '完成一次检测、产生一次预警或提交一次反馈后，记录会出现在这里。'), foot: `<button class="btn btn--quiet btn--sm btn--block" data-go="archive">打开健康档案 ${I.arrowRight(14)}</button>` })}
      ${H.panel({ title: '合规提示', body: H.disclaimer() })}
    </aside>
  </div>`;
};

/* ======================================================================== 02 房颤智能检测 */
V.af = () => `
  ${H.pageHead({
    eyebrow: 'MODULE 01 / 房颤智能检测',
    title: '房颤智能检测',
    desc: '上传 PPG 信号文件，系统调用 3 × DNN 集成模型输出风险概率与等级。属于辅助筛查，不构成诊断。',
    actions: `<button class="btn btn--secondary" data-action="export-af">${I.download(16)} 导出检测记录 CSV</button>`,
  })}
  <div class="stack">
    <div class="grid grid--7-5">
      ${H.panel({
        accent: true, title: '上传信号', sub: '支持 CSV / TXT / NPY，单文件 ≤ 5 MB',
        body: `<div class="file-drop" id="af-drop" tabindex="0" role="button" aria-label="点击或拖放上传 PPG 信号文件">
            ${I.upload(30)}
            <div class="file-drop__name">拖放文件到此处，或点击选择</div>
            <div class="file-drop__hint">${AF.current.level === 'PENDING' ? '尚未选择文件 · 支持 600 采样点的单次记录' : `当前文件：${esc(AF.current.filename)}`}</div>
            <input type="file" id="af-file" accept=".csv,.txt,.npy" class="visually-hidden">
          </div>
          <details style="margin-top:var(--sp-4)"><summary class="link" style="cursor:pointer">手动录入信号数值（逗号分隔）</summary>
            <div class="field" style="margin-top:var(--sp-3)"><label class="field__label" for="af-manual">信号序列</label>
              <textarea class="textarea" id="af-manual" placeholder="例如：0.12, 0.18, 0.09, ...（至少 100 点）"></textarea>
              <div class="field__hint">少于 100 点返回 <span class="tag-code">insufficient_evidence</span>，不输出结论、不落库。</div>
            </div>
          </details>
          <div style="margin-top:var(--sp-4)"><button class="btn btn--primary" data-action="run-af">${I.pulse(16)} 开始辅助筛查</button></div>`,
        foot: `<div class="t-small">${AF.constraints.map((c) => `<div>· ${esc(c)}</div>`).join('')}</div>`,
      })}
      ${H.panel({
        title: '检测结果', sub: AF.current.id,
        actions: H.riskBadge(AF.current.level),
        body: AF.current.level === 'PENDING' ? H.empty('暂无检测记录', '请上传 PPG 信号开始筛查；完成后这里会显示风险概率、等级、模型与检测时间。') : `<div class="u-between" style="align-items:flex-start">
            <div><div class="t-label">房颤风险概率</div><div class="t-num" style="font-size:var(--fs-46);line-height:1.1;margin-top:var(--sp-2)">${AF.current.probability}<span class="stat__unit">%</span></div></div>
            <div class="t-num" style="font-size:var(--fs-13);color:var(--ink-3)">阈值 0.5</div>
          </div>
          <div class="risk-bar" data-risk="HIGH" style="margin:var(--sp-4) 0"><span style="width:${AF.current.probability}%"></span></div>
          <div class="t-h4" style="margin-bottom:var(--sp-3)">${esc(AF.current.label)}</div>
          ${H.kv([
            ['模型', esc(AF.current.model)],
            ['采样点', `${AF.current.points} 点（补齐 / 截断）`],
            ['检测时间', esc(AF.current.sampledAt)],
            ['记录编号', `<span class="tag-code">${esc(AF.current.id)}</span>`],
          ])}
          <div class="callout" style="margin-top:var(--sp-4)">${esc(AF.current.note)}</div>`,
        foot: `<div class="u-between"><span class="t-micro">${esc(APP.disclaimer)}</span><button class="btn btn--secondary btn--sm" data-action="export-af">${I.download(14)} 导出报告</button></div>`,
      })}
    </div>

    ${H.panel({
      title: 'PPG 波形对照', sub: '示意波形，非诊断依据',
      actions: `<div class="segmented" role="group" aria-label="波形类型"><button data-wave="af" aria-pressed="true">房颤样节律</button><button data-wave="normal" aria-pressed="false">正常节律</button></div>`,
      body: `<div class="chart" id="af-wave">${waveform('af')}</div>`,
    })}

    ${H.panel({
      title: '历史检测记录', sub: '检测记录统一归档至健康档案',
      tight: true,
      body: `<div class="table-wrap"><table class="table"><thead><tr><th>时间</th><th>文件</th><th>风险概率</th><th>等级</th><th>结果</th><th></th></tr></thead><tbody>
        ${AF.records.length ? AF.records.map((r) => `<tr><td class="cell-num">${r.time}</td><td class="cell-strong">${esc(r.file)}</td><td class="cell-num">${r.prob}</td><td>${H.riskBadge(r.level)}</td><td>${esc(r.result)}</td><td class="table__actions"><button class="icon-btn icon-btn--sm" data-action="record-detail" data-id="${r.id}" aria-label="查看 ${r.id} 详情">${I.chevronRight(16)}</button></td></tr>`).join('') : '<tr><td colspan="6" style="text-align:center;color:var(--ink-3)">暂无检测记录</td></tr>'}
      </tbody></table></div>`,
      foot: H.disclaimer(),
    })}
  </div>`;

/* ======================================================================== 03 低血糖风险预测 */
V.glucose = () => {
  const p = GLUCOSE.prediction;
  const hasData = Array.isArray(GLUCOSE.window6) && GLUCOSE.window6.length > 0;
  const last = hasData ? GLUCOSE.window6[GLUCOSE.window6.length - 1] : null;
  // 仅当存在有效预测最低值时才画示意插值；否则只画实测点，避免 null 被当成 0 拉出假曲线
  const hasPred = typeof p.min === 'number' && Number.isFinite(p.min);
  /* 示意插值统一夹取到 20–600 mg/dL 量程：越界点截断到边界，并联动口径文案说明 */
  const GLUCOSE_MIN = 20;
  const GLUCOSE_MAX = 600;
  const clampGlucose = (v) => Math.round(Math.min(GLUCOSE_MAX, Math.max(GLUCOSE_MIN, Number(v))));
  const lastV = hasData && last ? Number(last.v) : NaN;
  const baseV = Number.isFinite(lastV) ? lastV : (hasPred ? p.min : GLUCOSE_MIN);
  /* 只有「末次实测 > 预测最低值」即预期下行时才画 15/30 分钟示意插值；
     上升或平稳趋势下不画下折线，避免把实测最低值误画成未来预测点 */
  const showForecast = hasData && hasPred && Number.isFinite(lastV) && p.min < lastV;
  const forecast = showForecast ? [
    { t: addMinutes(last.t, 15), v: clampGlucose((baseV + p.min) / 2) },
    { t: addMinutes(last.t, 30), v: clampGlucose(p.min) },
  ] : [];
  const forecastClipped = showForecast && (
    p.min < GLUCOSE_MIN || p.min > GLUCOSE_MAX ||
    (baseV + p.min) / 2 < GLUCOSE_MIN || (baseV + p.min) / 2 > GLUCOSE_MAX
  );
  const predMinShown = hasPred ? (p.min > GLUCOSE_MAX ? '>600' : p.min < GLUCOSE_MIN ? '<20' : Math.round(p.min)) : p.min;
  const windowCount = Array.isArray(GLUCOSE.window6) ? GLUCOSE.window6.length : 0;
  return `
  ${H.pageHead({
    eyebrow: 'MODULE 02 / 低血糖风险预测',
    title: '低血糖风险预测',
    desc: '基于连续 6 个采样点（17 维特征）输出预测最低值与低血糖发生概率，并按统一规则划分风险等级。',
    actions: `<button class="btn btn--primary" data-action="input-glucose">${I.plus(16)} 录入血糖</button><button class="btn btn--secondary" data-go="alerts">${I.leaf(16)} 查看干预建议</button>`,
  })}
  ${H.reminder()}
  <div class="stack">
    ${p.pending
      ? H.alert('INFO', '数据不足，待评估', p.note || '请先录入至少 6 条血糖记录，系统将自动生成预测最低值、低血糖概率与风险等级。')
      : H.alert(p.level, '当前判定为' + levelText(p.level), `预测最低值 ${predMinShown} mg/dL，${Number(p.slope) < 0 ? '下行' : '上行'}斜率 ${p.slope}，低血糖发生概率 ${p.probability}。请按分级建议及时处置。`)}
    <div class="grid grid--7-5">
      ${H.panel({
        accent: true, title: '血糖趋势与预测', sub: !hasData ? '暂无实测数据' : (showForecast ? '实测 ' + windowCount + ' 点 + 2 点示意插值' : (hasPred ? '实测 ' + windowCount + ' 点 · 预测最低值 ' + predMinShown + ' mg/dL' : '实测 ' + windowCount + ' 点')),
        body: hasData
          ? `<div class="chart" id="glucose-chart">${glucoseChart({ data: GLUCOSE.window6, forecast })}</div>
          <div style="margin-top:var(--sp-4)">${H.legend()}</div>
          <div class="callout" style="margin-top:var(--sp-4)"><b>口径标注：</b>${esc(GLUCOSE.prediction.curveNote)}${forecastClipped ? '（示意插值超出 20–600 mg/dL 量程，已截断显示）' : ''}。系统不以示意插值曲线冒充真实时序预测；血糖图固定 70 mg/dL 参考线。</div>`
          : H.empty('暂无血糖数据', '请先录入至少 6 条血糖记录，系统将自动生成预测最低值、低血糖概率与风险等级。'),
        foot: `<div class="footnote">${I.clock(14)} 单位 ${esc(APP.unit)} · 时间 ${esc(APP.timezone)} · ${(window.LumenAPI && window.LumenAPI.isConnected && window.LumenAPI.isConnected()) ? '数据来自当前账号' : '数据由本机录入生成'}</div>`,
      })}
      ${H.panel({
        title: '预测结果', sub: GLUCOSE.prediction.horizon,
        actions: p.pending ? H.riskBadge('INFO', '待评估') : H.riskBadge(p.level),
        body: `<div class="t-label">预测最低值</div>
          <div class="t-num" style="font-size:var(--fs-46);line-height:1.1;margin-top:var(--sp-2)"><span id="pred-min">${p.pending ? '—' : predMinShown}</span><span class="stat__unit">mg/dL</span></div>
          <div class="grid grid--2 grid--tight" style="margin-top:var(--sp-5)">
            <div class="stat"><div class="stat__label">低血糖发生概率</div><div class="stat__value" style="font-size:var(--fs-22)"><span id="pred-prob">${(p.pending || typeof p.probability !== 'number') ? '—' : (p.probability * 100).toFixed(0)}</span><span class="stat__unit">%</span></div></div>
            <div class="stat"><div class="stat__label">窗口斜率</div><div class="stat__value" style="font-size:var(--fs-22)" id="pred-slope">${p.pending ? '—' : p.slope}</div></div>
          </div>
          <div style="margin-top:var(--sp-5)">${H.kv([
            ['特征口径', '6 点窗口 / 17 维'],
            ['分类模型', 'XGBClassifier'],
            ['回归模型', 'XGBRegressor'],
            ['判定规则', '预测最低值 < 70 且斜率 < -1.5 且概率 > 0.75 → HIGH'],
          ])}</div>`,
      })}
    </div>

    ${H.panel({
      accent: true, title: '未来 30 分钟低血糖推断', sub: '最近 6 点（每 5 分钟一次）线性外推，共 6 个 5 分钟点',
      body: `<div id="forecast30-body">${safeForecast30()}</div>`,
      foot: `<div class="footnote">${I.info(14)} 外推曲线用于提示「是否需要现在补糖或复测」，不是逐点模型输出；正式风险等级仍以服务端判定为准。</div>`,
    })}

    ${H.panel({
      title: '6 点采样窗口', sub: '每 5 分钟录入一次，范围 20–600 mg/dL；异常输入会触发校验提示',
      tight: true,
      body: `<div class="table-wrap"><table class="table"><thead><tr><th>序号</th><th>时间（本地）</th><th>血糖值 mg/dL</th><th>来源</th><th>状态</th></tr></thead><tbody id="glucose-inputs">
        ${(GLUCOSE.window6.length ? GLUCOSE.window6 : Array.from({ length: 6 }, () => null)).map((d, i) => d
          ? `<tr><td class="cell-num">${String(i + 1).padStart(2, '0')}</td><td class="cell-num">${d.t}</td><td><input class="input input--num" type="number" min="20" max="600" step="1" value="${d.v}" data-glucose="${i}" aria-label="第 ${i + 1} 个血糖采样值"></td><td>手动录入</td><td><span class="badge">有效</span></td></tr>`
          : `<tr><td class="cell-num">${String(i + 1).padStart(2, '0')}</td><td class="cell-num">—</td><td><input class="input input--num" type="number" min="20" max="600" step="1" value="" placeholder="—" data-glucose="${i}" aria-label="第 ${i + 1} 个血糖采样值"></td><td>手动录入</td><td><span class="badge">待录入</span></td></tr>`).join('')}
      </tbody></table></div>`,
      foot: `<div class="u-between"><span class="t-small" id="glucose-validation">${GLUCOSE.window6.length} / 6 个采样点已录入${GLUCOSE.window6.length === 6 ? '，满足窗口要求' : '，录入后自动计算'}</span><button class="btn btn--primary btn--sm" data-action="recalc">${I.refresh(14)} 应用并重新计算</button></div>`,
    })}

    <div class="grid grid--7-5">
      ${H.panel({ title: '17 维特征工程', sub: '口径来自 02 号技术架构，改动须同步 manifest', body: `<div class="u-divide-y">${GLUCOSE.features.map((f) => `<div style="padding:var(--sp-3) 0"><div class="u-between"><span class="t-h4">${f.group}</span><span class="u-mono-label">${f.count} 维</span></div><div class="t-small">${f.items}</div></div>`).join('')}</div>` })}
      ${H.panel({ title: '实验评估与边界', body: `<div class="t-body">${esc(GLUCOSE.experiment)}</div><div class="rule-ticks" style="margin:var(--sp-4) 0"></div>${H.disclaimer()}` })}
    </div>
  </div>`;
};

/* ======================================================================== 04 智能预警与干预（个人端合并单页） */
V.alerts = (filter = 'ALL', adviceLevel = null) => {
  const inst = isInstitution();
  const all = safeList(ALARMS);
  const list = filter === 'ALL' ? all : all.filter((a) => a.level === filter);
  /* 干预等级：显式切到有方案的等级时优先；否则跟随联合风险等级，无对应方案回退 HIGH */
  const level = ADVICE[adviceLevel] ? adviceLevel : (ADVICE[COMBINED_RISK.level] ? COMBINED_RISK.level : 'HIGH');
  const plan = ADVICE[level] || ADVICE.HIGH || { headline: '', intro: '', blocks: [] };
  const blocks = safeList(plan.blocks);
  const checklist = blocks[0] ? safeList(blocks[0].items) : [];
  return `
  ${H.pageHead({
    eyebrow: 'MODULE 03 / 智能预警与干预',
    title: '智能预警与干预',
    desc: inst
      ? '机构端只读视图：联合风险判定与预警记录仅供查看，无处置入口。<b>机构端不提供预警处置，请在居民档案中处置。</b>'
      : '预警与干预在同一页处理：先看为什么预警，再按等级执行干预。房颤与血糖链路各自判定后取较高者，同一风险在去重窗口内只提醒一次。',
    actions: inst ? '' : `<button class="btn btn--secondary" data-action="mark-all">${I.check(16)} 全部标记已确认</button><button class="btn btn--secondary" data-action="print">${I.print(16)} 打印建议</button>`,
  })}
  <div class="stack">
    ${H.panel({
      accent: true, title: '联合风险判定', sub: 'get_combined_risk 同时读取房颤与血糖链路',
      actions: H.riskBadge(COMBINED_RISK.level),
      body: `${COMBINED_RISK.level === 'PENDING' ? '<div class="t-small" style="margin-bottom:var(--sp-4)">暂无评估数据 · 完成一次 PPG 检测或录入 6 条血糖记录后自动生成联合判定。</div>' : ''}<div class="grid grid--2">
        <div class="u-row" style="align-items:flex-start;gap:var(--sp-4)"><span style="color:var(--brand-700);margin-top:2px">${I.heart(22)}</span><div><div class="t-h4">房颤链路</div><div class="t-num t-h2">${COMBINED_RISK.af.value}</div><div class="t-small">${COMBINED_RISK.af.note}</div></div></div>
        <div class="u-row" style="align-items:flex-start;gap:var(--sp-4)"><span style="color:var(--brand-700);margin-top:2px">${I.drop(22)}</span><div><div class="t-h4">血糖链路</div><div class="t-num t-h2">${COMBINED_RISK.glucose.value}</div><div class="t-small">${COMBINED_RISK.glucose.note}</div></div></div>
      </div>
      <div class="callout" style="margin-top:var(--sp-5)"><b>判定规则：</b>${esc(COMBINED_RISK.rule)}</div>`,
    })}
    <div class="grid grid--8-4">
      ${H.panel({
        title: '预警记录', sub: `共 ${list.length} 条 · ${list.filter((a) => a.state === '待处理').length} 条待处理`,
        actions: `<div class="chip-group" role="group" aria-label="按等级筛选">${[['ALL', '全部'], ['HIGH', '高风险'], ['MEDIUM', '中风险'], ['LOW', '低风险']].map(([k, t]) => `<button class="chip" data-alert-filter="${k}" aria-pressed="${filter === k}">${t}</button>`).join('')}</div>`,
        tight: true,
        body: list.length ? `<div class="table-wrap"><table class="table"><thead><tr><th>时间</th><th>等级</th><th>来源</th><th>预警内容</th><th>状态</th>${inst ? '' : '<th class="table__actions">操作</th>'}</tr></thead><tbody>
          ${list.map((a) => `<tr data-clickable="true" data-alarm="${esc(safeText(a.id, ''))}"><td class="cell-num">${esc(safeText(a.time))}</td><td>${H.riskBadge(a.level || 'INFO')}</td><td>${esc(safeText(a.source))}</td><td class="cell-strong">${esc(safeText(a.title))}</td><td><span class="badge" data-alarm-state="${esc(safeText(a.id, ''))}"${a.state === '待处理' ? ' data-risk="HIGH"' : a.state === '已确认' ? ' data-risk="LOW"' : ''}>${esc(safeText(a.state))}</span></td>${inst ? '' : `<td class="table__actions">${a.state === '待处理' ? `<button class="btn btn--quiet btn--sm" data-action="ack-alarm" data-id="${esc(safeText(a.id, ''))}">确认</button>` : '<span class="t-micro">查看 →</span>'}</td>`}</tr>`).join('')}
        </tbody></table></div>` : H.empty('该等级下暂无预警记录', '切换筛选条件查看其他等级的预警。'),
        foot: H.disclaimer(),
      })}
      <div class="stack">
        ${H.panel({ title: '处理状态说明', body: `<div class="t-body">预警从「待处理」开始：确认后转为「已确认」，处置完成后归档为「已归档」。只有「待处理」的预警会计入顶部角标，避免已处理记录重复提醒。</div><div class="rule-ticks" style="margin-top:var(--sp-4)"></div><div class="t-small" style="margin-top:var(--sp-3)">同一风险在去重窗口内只生成一条记录。</div>` })}
        ${H.panel({ title: '等级口径', body: `<div class="u-divide-y">${[['HIGH', '当前值 < 70，或预测最低值 < 70 且斜率 < -1.5 且概率 > 0.75'], ['MEDIUM', '当前值 < 85 且下行，或概率 > 0.8'], ['LOW', '未触发上述条件']].map(([l, t]) => `<div style="padding:var(--sp-3) 0"><div class="u-row-tight">${H.riskBadge(l)}</div><div class="t-small" style="margin-top:6px">${t}</div></div>`).join('')}</div>` })}
      </div>
    </div>
    ${inst ? '' : `
    ${H.sectionLabel('干预方案 · 按风险等级执行')}
    ${level === 'HIGH' ? H.alert('HIGH', '高风险：建议及时就医', '若出现意识模糊、出汗、抽搐等症状，请立即联系急救；本系统不提供处方或用药调整建议。') : ''}
    <div class="grid grid--8-4">
      <div class="stack">
        ${H.panel({
          accent: true, title: '当前方案', sub: '等级切换查看不同风险等级下的差异化建议',
          actions: `<div class="segmented" role="group" aria-label="风险等级">${['LOW', 'MEDIUM', 'HIGH'].map((l) => `<button data-advice="${l}" aria-pressed="${level === l}">${levelText(l)}</button>`).join('')}</div>`,
          body: `<div class="u-row-tight" style="margin-bottom:var(--sp-3)">${H.riskBadge(level)}<span class="t-small">方案版本 v1.0 · 依据 generate_suggestion</span></div>
            <h2 class="t-h2">${esc(plan.headline)}</h2><p class="t-body" style="margin-top:var(--sp-2)">${esc(plan.intro)}</p>`,
        })}
        <div class="grid grid--2">
          ${blocks.map((b) => H.panel({
            title: b.title,
            body: `<div style="color:var(--brand-700);margin-bottom:var(--sp-3)">${I[b.icon](22)}</div><ul>${safeList(b.items).map((t) => `<li style="display:flex;gap:var(--sp-2);padding:6px 0;border-bottom:1px solid var(--line-soft)"><span style="color:var(--brand-700);flex:none">${I.check(14)}</span><span class="t-body">${esc(t)}</span></li>`).join('')}</ul>`,
          })).join('')}
        </div>
        ${H.panel({ title: '执行清单', sub: '勾选后记录本次干预执行情况', body: `<div class="u-divide-y" id="advice-checklist">${checklist.map((t, i) => `<label class="check" style="padding:var(--sp-3) 0"><input type="checkbox" data-advice-check="${i}"><span>${esc(t)}</span></label>`).join('')}</div>`, foot: `<div class="u-between"><span class="t-small">执行进度</span><button class="btn btn--primary btn--sm" data-go="feedback">${I.chat(14)} 提交执行反馈</button></div>` })}
      </div>
      <aside class="app-aside">
        ${H.panel({ title: '执行进度', body: `<div class="meter"><span id="advice-meter" style="width:0%"></span></div><div class="t-small" style="margin-top:var(--sp-3)" id="advice-meter-text">0 / ${checklist.length} 项已完成</div><div class="rule-ticks" style="margin-top:var(--sp-4)"></div>` })}
        ${H.panel({ title: '分级规则', body: `<div class="u-divide-y">${[['LOW', '维持健康行为'], ['MEDIUM', '加强监测与生活方式调整'], ['HIGH', '立即干预并提示及时就医']].map(([l, t]) => `<div style="padding:var(--sp-3) 0"><div class="u-row-tight">${H.riskBadge(l)}</div><div class="t-small" style="margin-top:6px">${t}</div></div>`).join('')}</div>` })}
        ${H.panel({ title: '合规提示', body: H.disclaimer() })}
      </aside>
    </div>`}
  </div>`;
};

/* ======================================================================== 05 可解释 AI 分析 */
V.explain = (degraded = false) => `
  ${H.pageHead({
    eyebrow: 'MODULE 04 / 可解释 AI 分析',
    title: '可解释 AI 分析',
    desc: '把「为什么判定为这个风险」讲清楚：哪些因素把风险推高、哪些拉低，以及这张图能回答与不能回答的问题。',
    actions: `<div class="segmented" role="group" aria-label="解释方法"><button data-method="shap" aria-pressed="${!degraded}">特征贡献</button><button data-method="fallback" aria-pressed="${degraded}">简化说明</button></div>`,
  })}
  <div class="stack">
    ${degraded
      ? H.alert('MEDIUM', '当前为降级口径：局部扰动敏感度', 'shap 未安装时，接口返回 method=local_perturbation，并在 method_note 中如实标注。以下数值仅表示局部扰动敏感度，不是 SHAP 值。')
      : H.alert('LOW', '解释方法：SHAP TreeExplainer', 'shap 0.54.1 已安装，接口返回 method=shap_tree_explainer。')}
    <div class="grid grid--7-5">
      ${H.panel({
        accent: true, title: degraded ? '局部扰动敏感度' : '特征贡献（SHAP 值）',
        sub: degraded ? '血糖分类模型 · 非 SHAP 解释' : '血糖分类模型 · 正值推高风险，负值降低风险',
        body: `${SHAP.features.length
          ? `<div class="chart">${shapChart(SHAP.features)}</div>
          <div class="legend" style="margin-top:var(--sp-3)"><span class="legend__item"><span class="dot" style="background:var(--risk-high)"></span>推高风险</span><span class="legend__item"><span class="dot" style="background:var(--brand-600)"></span>降低风险</span><span class="legend__item">不代表临床证据</span></div>`
          : H.empty('暂无特征贡献数据', '完成一次血糖预测后可查看本次判定的特征贡献。')}`,
      })}
      ${H.panel({
        title: '怎么读这张图', sub: '右侧数值越大，说明该因素对本次判定的影响越大',
        body: H.kv([
          ['红色条', '把风险往上推的因素'],
          ['蓝色条', '把风险往下拉的因素'],
          ['排在最上面', '对本次判定影响最大'],
          ['这张图回答', '“为什么这次判成这个等级”，不改变等级本身'],
        ]),
        foot: degraded ? '' : `<div class="t-small">${esc(SHAP.note)}</div>`,
      })}
    </div>
    ${H.alert('INFO', '当前覆盖范围', SHAP.coverage)}
    ${H.panel({ title: '关联实验评估', body: `<div class="t-body">${esc(GLUCOSE.experiment)}</div><div class="rule-ticks" style="margin:var(--sp-4) 0"></div>${H.disclaimer()}` })}
  </div>`;

/* 兼容旧链接 #/advice：合并页接管后仅保留别名，未指定等级时沿用默认方案 */
V.advice = (...args) => V.alerts('ALL', args[0] || null);

/* ======================================================================== 07 健康档案 */
V.archive = (filter = 'ALL') => {
  const typeMap = { exam: '检测', alert: '预警', advice: '干预', feedback: '反馈' };
  const groups = safeList(ARCHIVE).map((g) => {
    const items = safeList(g && g.items);
    return { ...g, items: filter === 'ALL' ? items : items.filter((i) => i.type === filter) };
  }).filter((g) => g.items.length);
  const total = safeList(ARCHIVE).reduce((n, g) => n + safeList(g && g.items).length, 0);
  return `
  ${H.pageHead({
    eyebrow: 'MODULE 06 / 健康档案管理',
    title: '健康档案',
    desc: '检测、预警、干预与反馈记录统一按时间维度归档，形成连续的个人健康轨迹。',
    actions: `<button class="btn btn--secondary" data-action="export-archive">${I.download(16)} 导出档案 CSV</button>`,
  })}
  <div class="grid grid--8-4">
    <div class="stack">
      ${H.panel({
        accent: true, title: '档案时间轴', sub: `共 ${total} 条记录`,
        actions: `<div class="chip-group" role="group" aria-label="按记录类型筛选">${[['ALL', '全部'], ['exam', '检测'], ['alert', '预警'], ['advice', '干预'], ['feedback', '反馈']].map(([k, t]) => `<button class="chip" data-archive-filter="${k}" aria-pressed="${filter === k}">${t}</button>`).join('')}</div>`,
        body: groups.length ? groups.map((g) => `
          <div class="tl-day">${esc(safeText(g.date))} · ${esc(safeText(g.day))}</div>
          <div class="timeline">${g.items.map((it) => `<div class="tl-item" data-type="${esc(it && it.type ? it.type : 'exam')}" data-archive-item="${esc(safeText(it && it.title, ''))}" data-clickable="true"><div class="tl-head"><span class="tl-title">${esc(safeText(it && it.title, '未命名记录'))}</span><span class="tl-time">${esc(safeText(it && it.time))}</span></div><div class="tl-desc">${esc(safeText(it && it.desc, ''))} · <span class="tag-code">${esc(typeMap[it && it.type] || '记录')}</span></div></div>`).join('')}</div>`).join('')
          : H.empty('没有符合条件的记录', '尝试切换筛选类型，或前往检测页新增一条记录。', `<button class="btn btn--secondary btn--sm" data-go="af">${I.upload(14)} 新增检测</button>`),
        foot: H.disclaimer(),
      })}
    </div>
    <aside class="app-aside">
      ${H.panel({ title: '档案构成', body: `<div class="u-divide-y">${Object.entries(typeMap).map(([k, t]) => { const n = safeList(ARCHIVE).reduce((s, g) => s + safeList(g && g.items).filter((i) => i.type === k).length, 0); return `<div class="u-between" style="padding:var(--sp-3) 0"><span class="t-body">${t}记录</span><span class="t-num t-h4">${n}</span></div>`; }).join('')}</div>` })}
      ${H.panel({ title: '数据说明', body: H.disclaimer() })}
    </aside>
  </div>`;
};

/* ======================================================================== 08 趋势可视化 */
V.trends = (range = '7') => {
  const raw = range === '7' ? GLUCOSE.history7 : range === '14' ? GLUCOSE.history14 : GLUCOSE.history30;
  /* 只保留有有效血糖值的采样点：只有 1 点时图表照常渲染，采样点数如实显示 1 */
  const data = safeList(raw).filter((d) => d && Number.isFinite(Number(d.g)));
  const hasTrend = data.length > 0;
  const vals = data.map((d) => Number(d.g));
  const avg = vals.length ? Math.round(vals.reduce((a, b) => a + b, 0) / vals.length) : null;
  const min = vals.length ? Math.min(...vals) : null;
  const highDays = hasTrend ? data.filter((d) => d.r === 3).length : 0;
  return `
  ${H.pageHead({
    eyebrow: 'MODULE 07 / 健康趋势可视化',
    title: '趋势可视化',
    desc: '血糖变化与风险等级趋势同屏呈现，帮助识别变化规律；图表口径与后端保持一致。',
    actions: `<div class="segmented" role="group" aria-label="时间范围">${[['7', '近 7 日'], ['14', '近 14 日'], ['30', '近 30 日']].map(([k, t]) => `<button data-range="${k}" aria-pressed="${range === k}">${t}</button>`).join('')}</div>`,
  })}
  <div class="stack">
    ${H.panel({
      accent: true, title: `血糖与风险等级趋势 · ${range} 日`, sub: '折线为实测采样，底部色带为风险等级',
      body: hasTrend ? `<div class="chart">${trendChart(data)}</div>
        <div style="margin-top:var(--sp-4)">${H.legendTrend()}</div>
        <div class="legend" style="margin-top:var(--sp-2)"><span class="legend__item"><span class="dot dot--high"></span>HIGH</span><span class="legend__item"><span class="dot dot--medium"></span>MEDIUM</span><span class="legend__item"><span class="dot dot--low"></span>LOW</span></div>`
        : H.empty('该区间暂无趋势数据', '当前区间还没有归档的血糖采样记录；录入后会自动生成血糖与风险等级趋势。'),
      foot: `<div class="footnote">${I.info(14)} 单位 mg/dL · 时间 ${esc(APP.timezone)} · 不含预测曲线；任何预测曲线须标注为实测 / 模型输出 / 示意插值。</div>`,
    })}
    ${H.panel({ title: '区间摘要', tight: true, body: H.statRow([
      { label: '平均血糖', value: avg === null ? '—' : String(avg), unit: avg === null ? '' : 'mg/dL', meta: `${range} 日均值` },
      { label: '最低血糖', value: min === null ? '—' : String(min), unit: min === null ? '' : 'mg/dL', meta: '区间最低点' },
      { label: '高风险天数', value: hasTrend ? String(highDays) : '—', unit: hasTrend ? '天' : '', meta: '按色带统计' },
      { label: '采样点数', value: String(data.length), unit: '点', meta: '已归档记录' },
    ]) })}
  </div>`;
};

/* ======================================================================== 09 反馈与随访 */
V.feedback = () => {
  const personal = !isInstitution();
  const list = FEEDBACK;
  const statusBadge = (f) => `<span class="badge ${f.status === '已执行' ? 'badge--brand' : f.status === '未执行' ? 'badge--risk' : ''}" ${f.status === '未执行' ? 'data-risk="HIGH"' : ''}>${esc(f.status)}</span>`;
  return `
  ${H.pageHead({
    eyebrow: 'MODULE 08 / 反馈与随访',
    title: personal ? '反馈与随访' : '随访管理',
    desc: personal
      ? '六步闭环第 5 步：记录这次干预的执行结果，提交后可在下方记录中查询。'
      : '六步闭环第 5 步：记录干预执行结果，关联预警与检测记录，形成可查询的随访轨迹。',
    actions: personal ? '' : `<button class="btn btn--secondary" data-action="export-feedback">${I.download(16)} 导出反馈记录</button>`,
  })}
  <div class="grid grid--7-5">
    <div class="stack">
      ${H.panel({
        accent: true,
        title: personal ? '我的反馈记录' : '随访反馈记录',
        sub: `共 ${list.length} 条 · ${personal ? '本人提交，按时间倒序' : '可关联用户与记录'}`,
        tight: true,
        body: list.length ? `<div class="table-wrap"><table class="table"><thead><tr><th>编号</th><th>时间</th>${personal ? '' : '<th>随访对象</th>'}<th>关联事项</th><th>执行状态</th>${personal ? '' : '<th>记录人</th>'}</tr></thead><tbody>
          ${list.map((f) => `<tr data-clickable="true" data-feedback="${esc(f.id)}"><td class="cell-strong">${esc(f.id)}</td><td class="cell-num">${esc(f.date)}</td>${personal ? '' : `<td style="white-space:nowrap">${esc(f.person || '本人')}</td>`}<td>${esc(f.target)}</td><td>${statusBadge(f)}</td>${personal ? '' : `<td>${esc(f.by)}</td>`}</tr>`).join('')}
        </tbody></table></div>` : H.empty('暂无反馈记录', '提交一次干预执行反馈后，记录会出现在这里。'),
        foot: H.disclaimer(),
      })}
      ${personal ? '' : H.panel({ title: '随访计划', body: ALARMS.length ? `<div class="u-divide-y">${ALARMS.slice(0, 3).map((a) => `<div class="u-between" style="padding:var(--sp-3) 0"><div><div class="t-h4">${esc(a.title)}</div><div class="t-small">${esc(a.id)}</div></div><span class="t-num t-small">${esc(a.time)}</span></div>`).join('')}</div>` : H.empty('暂无随访计划', '生成预警或完成检测后，随访计划会自动排期。') })}
    </div>
    <aside class="app-aside">
      ${H.panel({
        title: '新建反馈',
        sub: personal ? '记录本次干预的执行情况' : '带必填校验与错误提示',
        body: `<form id="feedback-form" novalidate>
          ${personal ? '' : `<div class="field"><label class="field__label" for="fb-person">随访对象<span class="req">*</span></label>
            <select class="select" id="fb-person" name="person"><option value="">请选择随访人</option>${RESIDENTS.filter((r) => r.status === '已授权').map((r) => `<option value="${esc(r.id)}">${esc(residentDisplayName(r))} · ${esc(r.id)} · ${esc(r.org)}</option>`).join('')}<option value="SELF">本人（当前账号）</option><option value="FAMILY">家属 / 照护者</option></select>
            <div class="field__error">请选择这次随访的对象</div></div>`}
          <div class="field" style="margin-top:var(--sp-4)"><label class="field__label" for="fb-target">关联事项<span class="req">*</span></label>
            <select class="select" id="fb-target" name="target"><option value="">请选择关联记录</option>${ALARMS.slice(0, 3).map((a) => `<option value="${esc(a.id)}">${esc(a.id)} · ${esc(a.title)}</option>`).join('')}<option value="OTHER">其他 / 常规随访</option></select>
            <div class="field__error">请选择需要反馈的关联事项</div></div>
          <div class="field" style="margin-top:var(--sp-4)"><label class="field__label" for="fb-status">执行状态<span class="req">*</span></label>
            <select class="select" id="fb-status" name="status"><option>已执行</option><option>部分执行</option><option>未执行</option></select></div>
          <div class="field" style="margin-top:var(--sp-4)"><label class="field__label" for="fb-date">随访日期<span class="req">*</span></label>
            <input class="input" id="fb-date" name="date" type="date" value="${todayISO()}"></div>
          <div class="field" style="margin-top:var(--sp-4)"><label class="field__label" for="fb-note">执行情况记录<span class="req">*</span></label>
            <textarea class="textarea" id="fb-note" name="note" placeholder="如实记录执行结果与身体感受，不填写诊断结论"></textarea>
            <div class="field__hint">请勿在此填写处方、用药调整或诊断结论。</div>
            <div class="field__error">请填写至少 5 个字的执行情况</div></div>
          <button class="btn btn--primary btn--block" type="submit" style="margin-top:var(--sp-5)">${I.check(16)} 提交反馈</button>
        </form>`,
      })}
      ${H.panel({ title: '闭环位置', body: `<div class="steps" style="grid-template-columns:repeat(3,1fr)"><div class="step" data-state="done"><div class="step__no">04</div><div class="step__name">建议</div></div><div class="step" data-state="done"><div class="step__no">05</div><div class="step__name">反馈</div></div><div class="step" data-state="degraded"><div class="step__no">06</div><div class="step__name">优化</div></div></div><div class="t-small" style="margin-top:var(--sp-3)">反馈写入 FeedbackRecord，可关联用户与记录；第 6 步为离线重训，不在运行中自动更新参数。</div>` })}
    </aside>
  </div>`;
};

/* ======================================================================== 10 机构端后台 */
V.institution = () => `
  ${H.pageHead({
    eyebrow: 'INSTITUTION / 分级权限后台',
    title: '机构端后台',
    desc: '面向社区卫生服务中心、乡镇卫生院与家庭医生团队的机构视图：在管居民名单、个人档案、统计与审计。',
    actions: `<button class="btn btn--primary" data-action="add-resident">${I.plus(16)} 新增居民</button><span class="badge badge--brand">${I.lock(13)} 机构角色</span><button class="btn btn--secondary" data-action="export-institution">${I.download(16)} 导出名单</button>`,
  })}
  <div class="stack">
    ${H.alert('INFO', '权限说明', '机构角色按授权范围查看在管居民名单与个人档案，并可登记新增居民；个人账号不展示机构端入口。')}
    ${H.panel({ tight: true, body: H.statRow(INSTITUTION.stats.map((s) => ({ ...s, meta: String(s.meta || '').replace('演示口径', '统计口径') }))), foot: `<div class="footnote">${I.info(14)} 四个统计数字都可以点开查看对应名单，再从名单进入个人档案；数据由本机录入生成。</div>` })}
    <div class="grid grid--8-4">
      ${H.panel({
        accent: true, title: '高风险与重点关注名单', sub: `共 ${INSTITUTION.highRisk.length} 条 · 点击行查看个人档案`,
        tight: true,
        body: `<div class="table-wrap"><table class="table table--compact"><thead><tr><th>档案号</th><th>居民</th><th>年龄 / 性别</th><th>房颤概率</th><th>当前血糖</th><th>联合等级</th><th>随访</th><th>最近更新</th><th></th></tr></thead><tbody>
          ${INSTITUTION.highRisk.length ? INSTITUTION.highRisk.map((r) => `<tr data-clickable="true" data-resident="${esc(r.id)}"><td class="cell-strong" style="white-space:nowrap">${esc(r.id)}</td><td style="white-space:nowrap">${esc(residentDisplayName(r))}</td><td>${esc(r.age)} / ${esc(r.sex)}</td><td class="cell-num">${esc(r.af || '—')}</td><td class="cell-num">${esc(r.glucose || '—')}</td><td>${H.riskBadge(r.level)}</td><td><span class="badge"${r.followup === '待随访' ? ' data-risk="MEDIUM"' : ''}>${esc(r.followup || '—')}</span></td><td class="cell-num">${esc(r.last)}</td><td class="table__actions">${I.chevronRight(16)}</td></tr>`).join('') : '<tr><td colspan="9" style="text-align:center;color:var(--ink-3)">暂无高风险与重点关注居民</td></tr>'}
        </tbody></table></div>`,
      })}
      <div class="stack">
        ${H.panel({ title: '风险分布', body: `<div style="max-width:200px;margin:0 auto">${INSTITUTION.distribution.reduce((s, d) => s + (Number(d.count) || 0), 0) ? donutChart(INSTITUTION.distribution) : H.empty('暂无风险分布', '在管居民完成检测与血糖录入后，这里会显示风险结构。')}</div><div class="u-divide-y" style="margin-top:var(--sp-3)">${INSTITUTION.distribution.map((d) => `<div class="u-between" style="padding:6px 0"><span class="legend__item"><span class="dot" style="background:${d.color}"></span>${d.label}</span><span class="t-num">${d.count}</span></div>`).join('')}</div>` })}
        ${H.panel({ title: '近七日预警量', body: `<div class="chart">${weeklyBars()}</div>` })}
      </div>
    </div>
    ${H.panel({
      title: '访问与操作审计', sub: '只读审计，用于分级权限核验',
      tight: true,
      body: `<div class="table-wrap"><table class="table"><thead><tr><th>时间</th><th>操作者</th><th>动作</th><th>对象</th><th>结果</th></tr></thead><tbody>
        ${INSTITUTION.audit.length ? INSTITUTION.audit.map((a) => `<tr><td class="cell-num">${a.time}</td><td>${a.actor}</td><td>${a.action}</td><td>${a.target}</td><td><span class="badge ${a.result.includes('拒绝') ? 'badge--risk' : ''}" ${a.result.includes('拒绝') ? 'data-risk="HIGH"' : ''}>${a.result}</span></td></tr>`).join('') : '<tr><td colspan="5" style="text-align:center;color:var(--ink-3)">暂无审计记录</td></tr>'}
      </tbody></table></div>`,
      foot: H.disclaimer(),
    })}
  </div>`;

/* ======================================================================== 11 用户数据总览（机构端） */
V.userdata = (filter = 'ALL') => {
  const rows = USER_OVERVIEW.rows.filter((r) => filter === 'ALL' || r.level === filter);
  const total = USER_OVERVIEW.rows.length;
  return `
  ${H.pageHead({
    eyebrow: 'INSTITUTION / 用户数据总览',
    title: '用户数据总览',
    desc: '机构端只读汇总：已授权用户规模、联合风险结构、数据覆盖与最近更新，用于运营分析与随访排期。',
    actions: `<button class="btn btn--primary" data-action="add-resident">${I.plus(16)} 新增居民</button><span class="badge badge--brand">${I.lock(13)} 机构角色</span><button class="btn btn--secondary" data-action="export-institution">${I.download(16)} 导出汇总</button>`,
  })}
  <div class="stack">
    ${H.alert('INFO', '授权与脱敏', '本页只展示已授权居民的去标识化汇总：姓名脱敏为「姓 *」，档案号不可反查身份；未授权、已撤销授权的居民不进入统计。')}
    ${H.panel({ tight: true, body: H.statRow(USER_OVERVIEW.stats.map((s) => ({ ...s, meta: String(s.meta || '').replace('演示口径', '统计口径') }))), foot: `<div class="footnote">${I.info(14)} 数据由本机录入生成，统计口径与 02 号技术架构一致。</div>` })}
    <div class="grid grid--8-4">
      ${H.panel({
        accent: true, title: '用户数据列表', sub: `共 ${rows.length} / ${total} 人 · 点击行查看只读明细`,
        actions: `<div class="chip-group" role="group" aria-label="按联合风险筛选">${[['ALL', '全部'], ['HIGH', '高风险'], ['MEDIUM', '中风险'], ['LOW', '低风险']].map(([k, t]) => `<button class="chip" data-user-filter="${k}" aria-pressed="${filter === k}">${t}</button>`).join('')}</div>`,
        tight: true,
        body: rows.length ? `<div class="table-wrap"><table class="table table--compact"><thead><tr><th>档案号</th><th>用户</th><th>年龄 / 性别</th><th>联合等级</th><th>最近血糖</th><th>房颤概率</th><th>最近更新</th><th>授权</th><th></th></tr></thead><tbody>
          ${rows.map((r) => `<tr data-clickable="true" data-resident="${esc(r.id)}"><td class="cell-strong" style="white-space:nowrap">${esc(r.id)}</td><td style="white-space:nowrap">${esc(residentDisplayName(r))}</td><td>${esc(r.age)} / ${esc(r.sex)}</td><td>${H.riskBadge(r.level)}</td><td class="cell-num">${esc(r.glucose || '—')}</td><td class="cell-num">${esc(r.af || '—')}</td><td class="cell-num">${esc(r.last)}</td><td>${r.status === '已授权' ? `<span class="badge badge--brand">${I.check(12)} ${esc(r.status)}</span>` : `<span class="badge" data-risk="MEDIUM">${esc(r.status)}</span>`}</td><td class="table__actions">${I.chevronRight(16)}</td></tr>`).join('')}
        </tbody></table></div>` : H.empty('没有符合条件的用户', '尝试切换风险筛选，或等待居民完成授权后同步。'),
        foot: '<div class="t-small">待续签居民仅保留授权状态，不展示血糖与房颤数值。</div>',
      })}
      <div class="stack">
        ${H.panel({ title: '风险结构', body: `<div style="max-width:200px;margin:0 auto">${USER_OVERVIEW.distribution.reduce((s, d) => s + (Number(d.count) || 0), 0) ? donutChart(USER_OVERVIEW.distribution) : H.empty('暂无风险分布', '用户完成检测与血糖录入后，这里会显示风险结构。')}</div><div class="u-divide-y" style="margin-top:var(--sp-3)">${USER_OVERVIEW.distribution.map((d) => `<div class="u-between" style="padding:6px 0"><span class="legend__item"><span class="dot" style="background:${d.color}"></span>${d.label}</span><span class="t-num">${d.count}</span></div>`).join('')}</div>` })}
        ${H.panel({ title: '数据覆盖', sub: '近 30 日有数据的用户占比', body: `<div>${USER_OVERVIEW.coverage.map((c) => `<div style="margin-bottom:var(--sp-3)"><div class="u-between t-small"><span>${c.label}</span><span class="t-num">${c.value}%</span></div><div class="meter" style="margin-top:6px"><span style="width:${c.value}%"></span></div></div>`).join('')}</div>` })}
        ${H.panel({ title: '数据来源', body: `<div class="u-divide-y">${USER_OVERVIEW.sources.map((s) => `<div style="padding:8px 0" class="t-small">${I.check(14)} ${s}</div>`).join('')}</div>`, foot: '<div class="t-small">导出行为会写入机构审计日志。</div>' })}
      </div>
    </div>
    ${H.panel({ title: '口径与边界', sub: '机构端只读 · 不用于个体诊断', body: `<div style="display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:var(--sp-4)">${USER_OVERVIEW.notes.map((n) => `<div class="t-small">${n}</div>`).join('')}</div>`, foot: H.disclaimer() })}
  </div>`;
};

/* ======================================================================== 11 模型与合规 */
V.system = () => `
  ${H.pageHead({
    eyebrow: 'SYSTEM / 模型与合规',
    title: '模型与合规',
    desc: '权重台账、方法口径与合规边界集中可查；所有对外表述以可运行证据为准。',
    actions: `<button class="btn btn--secondary" data-action="logout">${I.logout(16)} 退出登录</button>`,
  })}
  <div class="stack">
    ${H.panel({
      accent: true, title: '模型权重台账', sub: 'SHA-256 登记 · 6 / 6 校验一致 · 仅展示指纹前 16 位',
      tight: true,
      body: `<div class="table-wrap"><table class="table"><thead><tr><th>文件</th><th>类型</th><th>SHA-256（前 16 位）</th><th>尺寸</th><th>状态</th></tr></thead><tbody>
        ${MODEL_REGISTRY.map((m) => `<tr><td class="cell-strong">${esc(m.file)}</td><td>${m.type}</td><td><span class="tag-code">${m.sha}</span></td><td class="cell-num">${m.size}</td><td><span class="badge badge--brand">${I.check(12)} ${m.state}</span></td></tr>`).join('')}
      </tbody></table></div>`,
      foot: `<div class="t-small">权重只读，禁止在线训练；--refresh 需 --confirm。血糖主干仅校验自身 2 个权重，失败拒绝启动。</div>`,
    })}
    <div class="grid grid--2">
      ${H.panel({ title: '方法口径', body: `<div class="u-divide-y">${[
        ['可解释性', 'shap 已安装 → method=shap_tree_explainer；未安装 → 局部扰动敏感度并在 method_note 标注'],
        ['预测曲线', '如实标注 illustrative_linear_interpolation，禁止冒充真实时序预测'],
        ['模型迭代', '离线重训 + 权重 SHA-256 登记；不存在运行中自动更新参数'],
        ['前端资源', '本地 vendor 资源，ECharts 按需引入，无 CDN 依赖'],
      ].map(([k, v]) => `<div style="padding:var(--sp-3) 0"><div class="t-h4">${k}</div><div class="t-small" style="margin-top:4px">${v}</div></div>`).join('')}</div>` })}
      ${H.panel({ title: '合规与边界', body: `<div class="u-divide-y">${[
        ['免责声明', APP.disclaimer + '；全站 footer 常驻展示'],
        ['项目定位', '软件原型与实验验证，不用于临床决策'],
        ['性能指标', '现有数据集实验评估，不代表临床应用性能；2 例正确不作准确率证明'],
        ['业务范围', '不涉及医疗诊断收费、不开展互联网诊疗、不销售药品与医疗器械'],
      ].map(([k, v]) => `<div style="padding:var(--sp-3) 0"><div class="t-h4">${k}</div><div class="t-small" style="margin-top:4px">${v}</div></div>`).join('')}</div>` })}
    </div>
    ${H.panel({ title: '系统信息', body: `<div class="grid grid--2" style="gap:var(--sp-8)">${H.kv([
      ['系统名称', esc(APP.name + ' · ' + APP.tagline)],
      ['界面版本', esc(APP.version)],
      ['事实来源', 'manbing/ 代码 > 01 需求矩阵 > 计划书（目标来源）'],
      ['时间口径', esc(APP.timezone)],
    ])}${H.kv([
      ['血糖单位', esc(APP.unit)],
      ['风险分级', 'HIGH / MEDIUM / LOW（后端枚举）'],
      ['阈值参考线', '70 mg/dL'],
      ['权限', '个人用户 / 机构只读角色'],
    ])}</div>`, foot: H.disclaimer() })}
  </div>`;

/* ======================================================================== 12 设计系统 */
V.design = () => {
  const swatches = [
    { name: '品牌主色', varName: '--brand-700', chipToken: '--brand-700', fgToken: '--brand-700', bgToken: '--surface' },
    { name: '主文本', varName: '--ink', chipToken: '--ink', fgToken: '--ink', bgToken: '--surface' },
    { name: '次级文本', varName: '--ink-2', chipToken: '--ink-2', fgToken: '--ink-2', bgToken: '--surface' },
    { name: '辅助文本', varName: '--ink-3', chipToken: '--ink-3', fgToken: '--ink-3', bgToken: '--surface' },
    { name: 'HIGH 文本', varName: '--risk-high', chipToken: '--risk-high', fgToken: '--risk-high', bgToken: '--risk-high-bg' },
    { name: 'MEDIUM 文本', varName: '--risk-medium', chipToken: '--risk-medium', fgToken: '--risk-medium', bgToken: '--risk-medium-bg' },
    { name: 'LOW 文本', varName: '--risk-low', chipToken: '--risk-low', fgToken: '--risk-low', bgToken: '--risk-low-bg' },
    { name: '纸感底色', varName: '--paper', chipToken: '--paper', fgToken: '--ink', bgToken: '--paper' },
  ];
  return `
  ${H.pageHead({
    eyebrow: 'DESIGN SYSTEM / 设计系统',
    title: '界面设计系统',
    desc: '设计先于页面：令牌 → 组件 → 状态 → 无障碍 → 响应式，全部页面共用同一套规则。',
    actions: `<button class="btn btn--secondary" data-action="toggle-theme">${I.moon(16)} 切换深 / 浅色</button>`,
  })}
  <div class="stack">
    ${H.panel({ accent: true, title: '设计上下文与原则', sub: 'Lumen Ledger · 光迹档案', body: `<div class="grid grid--2">${DESIGN_FOUNDATIONS.principles.map((p) => `<div class="u-row" style="align-items:flex-start;gap:var(--sp-4)"><span class="t-num t-h3" style="color:var(--brand-700)">${p.no}</span><div><div class="t-h4">${p.title}</div><div class="t-small" style="margin-top:4px">${p.text}</div></div></div>`).join('')}</div>
      <div class="callout" style="margin-top:var(--sp-5)"><b>目标用户：</b>居家慢病患者（含数字化能力有限的高龄群体）与基层医护人员。<b>使用场景：</b>浏览器录入、风险复核、随访归档、机构端只读统计。<b>品牌语气：</b>专业、克制、可信赖，不制造紧迫感，不宣称临床有效性。</div>` })}
    ${H.panel({
      title: '色彩令牌与对比度', sub: '对比度由当前主题实时计算，正文目标 >= 4.5:1',
      body: `<div class="grid grid--auto grid--tight" id="swatch-grid">${swatches.map((s) => `<div style="border:1px solid var(--line);border-radius:var(--r-sm);overflow:hidden" data-chip-token="${s.chipToken}" data-label-token="${s.varName}" data-fg-token="${s.fgToken}" data-bg-token="${s.bgToken}"><div style="height:56px;background:var(${s.chipToken})"></div><div style="padding:var(--sp-2) var(--sp-3);background:var(--surface)"><div class="t-h4" style="font-size:var(--fs-13)">${s.name}</div><div class="u-mono-label" data-token-label>${s.varName}</div><div class="t-small" data-contrast>计算中…</div></div></div>`).join('')}</div>
        <div class="rule-ticks" style="margin:var(--sp-5) 0"></div>
        <div class="t-body">单一品牌强调色（深松绿）仅用于导航、可操作态与实测数据；风险等级使用独立语义色，禁止用品牌色表达风险。纯黑与纯白均不出现在界面中。</div>`,
    })}
    <div class="grid grid--2">
      ${H.panel({ title: '字阶', sub: '正文 >= 14px，中文无衬线 + 数字等宽', tight: true, body: `<div class="table-wrap"><table class="table"><thead><tr><th>令牌</th><th>字号</th><th>用途</th></tr></thead><tbody>${DESIGN_FOUNDATIONS.typeScale.map((t) => `<tr><td><span class="tag-code">${t.token}</span></td><td class="cell-num">${t.px}</td><td>${t.use}</td></tr>`).join('')}</tbody></table></div>` })}
      ${H.panel({ title: '间距与形状', body: `<div class="t-label">4px 基准 · 非均匀节奏</div><div style="display:flex;align-items:flex-end;gap:6px;margin:var(--sp-4) 0 var(--sp-6);height:80px">${DESIGN_FOUNDATIONS.spacing.map((v) => `<div style="width:22px;height:${Math.min(+v, 72)}px;background:var(--brand-200);border-radius:2px 2px 0 0" title="${v}px"></div>`).join('')}</div><div class="u-mono-label">4 / 8 / 12 / 16 / 20 / 24 / 32 / 40 / 48 / 64 / 80 px</div><div class="rule-ticks" style="margin:var(--sp-5) 0"></div>${H.kv([['圆角', '3 / 5 / 8 / 14 px（克制）'], ['阴影', '4 级，最大仅用于抽屉与弹层'], ['动效', '150 / 240 / 420ms · ease-out-quart'], ['可动属性', 'transform / opacity / color']])}` })}
    </div>
    ${H.panel({
      title: '组件示例与状态', sub: '所有交互元素 >= 44px 触控目标',
      body: `<div class="stack">
        <div><div class="t-label" style="margin-bottom:var(--sp-3)">按钮</div><div class="u-row u-wrap">
          <button class="btn btn--primary">主操作</button><button class="btn btn--secondary">次操作</button><button class="btn btn--ghost">文本按钮</button><button class="btn btn--quiet">链接按钮</button><button class="btn btn--danger btn--sm">危险操作</button><button class="btn btn--secondary" disabled>禁用态</button>
        </div></div>
        <div><div class="t-label" style="margin-bottom:var(--sp-3)">表单与徽标</div><div class="grid grid--2"><div class="field"><label class="field__label" for="demo-input">输入框</label><input class="input" id="demo-input" placeholder="请输入内容"><div class="field__hint">标签在上，提示常驻</div></div><div class="field"><label class="field__label">状态徽标</label><div class="chip-group" style="padding-top:8px">${H.riskBadge('HIGH')}${H.riskBadge('MEDIUM')}${H.riskBadge('LOW')}${H.riskBadge('INFO', '提示')}</div></div></div></div>
        <div><div class="t-label" style="margin-bottom:var(--sp-3)">反馈状态</div><div class="grid grid--2">${H.alert('LOW', '成功态', '记录已保存，可在健康档案中查询。')}${H.alert('HIGH', '错误态', '输入值超出 20–600 mg/dL 允许范围，请修正后重试。')}</div></div>
        <div><div class="t-label" style="margin-bottom:var(--sp-3)">加载态 / 空态</div><div class="grid grid--2"><div style="border:1px solid var(--line);border-radius:var(--r-sm);padding:var(--sp-4)">${H.skeleton(4)}</div><div style="border:1px solid var(--line);border-radius:var(--r-sm)">${H.empty('暂无记录', '完成一次检测后，记录会自动出现在这里。')}</div></div></div>
      </div>`,
    })}
    <div class="grid grid--2">
      ${H.panel({ title: '组件清单', tight: true, body: `<div class="table-wrap"><table class="table"><thead><tr><th>组件</th><th>规范</th></tr></thead><tbody>${DESIGN_FOUNDATIONS.componentList.map((c) => `<tr><td class="cell-strong">${c.name}</td><td>${c.spec}</td></tr>`).join('')}</tbody></table></div>` })}
      ${H.panel({ title: '响应式断点', tight: true, body: `<div class="table-wrap"><table class="table"><thead><tr><th>断点</th><th>范围</th><th>行为</th></tr></thead><tbody>${DESIGN_FOUNDATIONS.breakpoints.map((b) => `<tr><td class="cell-strong">${b.name}</td><td class="cell-num">${b.range}</td><td>${b.behavior}</td></tr>`).join('')}</tbody></table></div>` })}
    </div>
    ${H.panel({ title: '无障碍清单 · WCAG AA', body: `<div class="u-divide-y">${DESIGN_FOUNDATIONS.a11y.map((a, i) => `<div class="u-row" style="align-items:flex-start;gap:var(--sp-3);padding:var(--sp-3) 0"><span style="color:var(--risk-low);flex:none">${I.checkCircle(18)}</span><span class="t-body">${a}</span></div>`).join('')}</div>` })}
    ${H.panel({ title: '页面清单与路由', sub: '13 个页面 · 完整覆盖八大模块与六步闭环', tight: true, body: `<div class="table-wrap"><table class="table"><thead><tr><th>#</th><th>页面</th><th>路由</th><th>对应模块</th></tr></thead><tbody>
      ${[['01', '工作台', '#/dashboard', '八大模块总览 + 联合风险'], ['02', '房颤智能检测', '#/af', 'FR-01 房颤检测 / 报告导出'], ['03', '低血糖风险预测', '#/glucose', 'FR-02 / FR-07'], ['04', '智能预警与干预', '#/alerts', 'FR-03 / FR-05 / FR-11'], ['05', '可解释 AI 分析', '#/explain', 'FR-04 SHAP'], ['06', '健康档案', '#/archive', 'FR-06 统一档案'], ['07', '趋势可视化', '#/trends', 'FR-07 血糖 + 风险趋势'], ['08', '反馈与随访', '#/feedback', 'FR-09 闭环第 5 步'], ['09', '机构端后台', '#/institution', 'FR-08 只读分级权限'], ['10', '用户数据总览', '#/userdata', 'FR-08 机构端用户数据总览'], ['11', '模型与合规', '#/system', 'FR-10 / FR-20 / FR-22'], ['12', '设计系统', '#/design', '设计交付说明'], ['13', '登录 / 注册', '#/login', '账号权限与角色入口']].map((r) => `<tr><td class="cell-num">${r[0]}</td><td class="cell-strong">${r[1]}</td><td><span class="tag-code">${r[2]}</span></td><td>${r[3]}</td></tr>`).join('')}
    </tbody></table></div>` })}
  </div>`;
};

/* ======================================================================== 13 登录 / 注册 */
V.auth = (mode = 'login') => {
  const isLogin = mode === 'login';
  return `<div class="auth-shell">
    <div class="auth-brand">
      <div class="auth-brand__top">
        <span class="brand-mark">${I.pulse(34)}</span>
        <div><div class="brand-name t-brand" style="font-size:19px;color:#F2F7F4">${APP.name}</div><div class="brand-sub" style="color:#8FB9AE">${APP.nameEn}</div></div>
      </div>
      <div class="auth-brand__main">
        <div class="t-micro" style="color:#8FB9AE;letter-spacing:.2em">CHRONIC RISK · EARLY WARNING</div>
        <h1>让风险<br>被更早看见</h1>
        <p class="auth-brand__lede">房颤与低血糖双病种协同，检测、预警、分析、建议、反馈、优化六步成环。浏览器即用，无需额外硬件。</p>
        <div class="auth-brand__wave" id="auth-wave"></div>
      </div>
      <div class="auth-brand__foot"><span>实验原型 · 健康风险辅助提示</span><span>${APP.disclaimer}</span></div>
    </div>
    <div class="auth-form-wrap">
      <div class="auth-form">
        <div class="auth-form__head">
          <div class="page-head__eyebrow">${isLogin ? 'SIGN IN / 登录' : 'CREATE ACCOUNT / 注册'}</div>
          <h2>${isLogin ? '欢迎回来' : '创建账号'}</h2>
          <p>${isLogin ? '登录后继续管理你的健康档案与风险预警。' : '注册后可使用检测、预警与随访的完整闭环。'}</p>
        </div>
        <div class="role-picker">
          <label class="role-option"><input type="radio" name="auth-role" value="personal" checked><span><span class="role-option__t" style="display:block">个人用户</span><span class="role-option__d">居家自主健康管理</span></span></label>
          <label class="role-option"><input type="radio" name="auth-role" value="institution"><span><span class="role-option__t" style="display:block">机构用户</span><span class="role-option__d">基层医护 · 只读视图</span></span></label>
        </div>
        <form id="auth-form" novalidate data-mode="${mode}">
          <div class="field"><label class="field__label" for="auth-name">${isLogin ? '账号 / 手机号' : '姓名'}<span class="req">*</span></label>
            <input class="input" id="auth-name" name="name" autocomplete="username" placeholder="${isLogin ? '请输入账号' : '请输入真实姓名'}">
            <div class="field__error">请填写此项</div></div>
          ${!isLogin ? `<div class="field" style="margin-top:var(--sp-5)"><label class="field__label" for="auth-phone">手机号<span class="req">*</span></label><input class="input" id="auth-phone" name="phone" inputmode="numeric" placeholder="11 位手机号"><div class="field__error">请填写 11 位手机号</div></div>` : ''}
          <div class="field" style="margin-top:var(--sp-5)"><label class="field__label" for="auth-pwd">密码<span class="req">*</span></label>
            <input class="input" id="auth-pwd" name="password" type="password" autocomplete="${isLogin ? 'current-password' : 'new-password'}" placeholder="至少 8 位">
            <div class="field__error">密码至少 8 位</div></div>
          ${!isLogin ? `<div class="field" style="margin-top:var(--sp-5)"><label class="field__label" for="auth-pwd2">确认密码<span class="req">*</span></label><input class="input" id="auth-pwd2" name="password2" type="password" placeholder="再次输入密码"><div class="field__error">两次密码不一致</div></div>` : ''}
          ${isLogin ? `<div class="u-between" style="margin-top:var(--sp-4)"><label class="check"><input type="checkbox" checked><span class="t-small">记住本次会话</span></label><button type="button" class="link t-small" data-action="forgot">忘记密码？</button></div>` : `<label class="check" style="margin-top:var(--sp-4)"><input type="checkbox" id="auth-agree"><span class="t-small">已阅读并同意数据处理说明与健康风险辅助提示</span></label>`}
          <div class="auth-form__actions"><button class="btn btn--primary btn--lg btn--block" type="submit">${isLogin ? '登录并进入工作台' : '注册并进入工作台'} ${I.arrowRight(16)}</button></div>
        </form>
        <div class="auth-form__foot">
          <div class="u-between"><span class="t-small">${isLogin ? '还没有账号？' : '已有账号？'}</span><button class="btn btn--quiet btn--sm" data-go="${isLogin ? 'register' : 'login'}">${isLogin ? '立即注册' : '返回登录'} ${I.chevronRight(14)}</button></div>
          <div class="callout" style="margin-top:var(--sp-4)">原型说明：任意满足格式的非空输入即可进入界面，<b>不校验真实凭据</b>，也不硬编码固定口令。</div>
          <div style="margin-top:var(--sp-4)">${H.disclaimer()}</div>
        </div>
      </div>
    </div>
  </div>`;
};
