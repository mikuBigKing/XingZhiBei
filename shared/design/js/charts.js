/* ==========================================================================
   纯 SVG 图表引擎 / 零依赖、离线可用
   不引入 ECharts / Chart.js / CDN；所有路径由数据即时生成
   ========================================================================== */

const C = {
  W: 760, H: 280,
  pad: { l: 48, r: 18, t: 18, b: 42 },
  esc: (s) => String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c])),
  scale: (v, d0, d1, r0, r1) => r0 + ((v - d0) / (d1 - d0 || 1)) * (r1 - r0),
};

/* 确定性伪随机：保证每次渲染波形一致，避免闪烁 */
function seeded(seed) {
  let s = seed;
  return () => { s = (s * 9301 + 49297) % 233280; return s / 233280; };
}

function riskColor(level) {
  return level === 'HIGH' ? 'var(--risk-high)' : level === 'MEDIUM' ? 'var(--risk-medium)' : 'var(--risk-low)';
}

/* 底部风险色带：把风险等级作为节律刻度呈现，而不是第三条折线 */
function riskRibbon(items, x0, x1, y, bandH, getX) {
  const step = (x1 - x0) / Math.max(items.length, 1);
  return items.map((it, i) => {
    const level = typeof it.r === 'number' ? (it.r === 3 ? 'HIGH' : it.r === 2 ? 'MEDIUM' : 'LOW') : it.r;
    const x = getX ? getX(i) : x0 + i * step;
    return `<rect x="${x.toFixed(1)}" y="${y}" width="${Math.max(step - 2, 2).toFixed(1)}" height="${bandH}" rx="1.5" fill="${riskColor(level)}" opacity=".82"><title>${C.esc(it.d || '')} · ${level}</title></rect>`;
  }).join('');
}

/* 血糖 Y 轴自适应域：返回 {min,max,ticks}；空数据回落 50–160，下限兜底 20、上限兜底 600 */
function yDomain(values = []) {
  const nums = values.filter((v) => typeof v === 'number' && isFinite(v));
  let min = 50, max = 160;
  if (nums.length) {
    min = Math.max(20, Math.min(50, Math.floor((Math.min(...nums) - 10) / 10) * 10));
    max = Math.min(600, Math.max(160, Math.ceil((Math.max(...nums) + 10) / 10) * 10));
  }
  const span = max - min;
  const step = span <= 120 ? 20 : span <= 240 ? 40 : 60;
  const ticks = [];
  for (let v = Math.ceil(min / step) * step; v <= max; v += step) ticks.push(v);
  return { min, max, ticks };
}

/* --------------------------------------------------------------------------
   血糖折线：实测实线 + 示意插值虚线 + 70 参考线 + 风险色带
   -------------------------------------------------------------------------- */
function glucoseChart(opts = {}) {
  const data = opts.data || GLUCOSE.window6;
  const forecast = opts.forecast || [];
  const W = C.W, H = C.H, p = C.pad;
  const x0 = p.l, x1 = W - p.r, y0 = p.t, y1 = H - p.b;
  const all = data.concat(forecast);
  const dom = yDomain(all.map((d) => d.v));
  const yMin = dom.min, yMax = dom.max;
  const stepX = (x1 - x0) / Math.max(all.length - 1, 1);
  const X = (i) => x0 + i * stepX;
  const Y = (v) => C.scale(v, yMin, yMax, y1, y0);

  let s = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="血糖趋势图：实测采样点与示意插值预测曲线，含 70 mg/dL 参考线">`;

  /* 网格与 Y 轴：刻度随数据域自适应 */
  dom.ticks.forEach((v) => {
    const y = Y(v).toFixed(1);
    s += `<line class="grid-line" x1="${x0}" y1="${y}" x2="${x1}" y2="${y}"/>`;
    s += `<text class="chart-num" x="${x0 - 10}" y="${(+y + 4).toFixed(1)}" text-anchor="end">${v}</text>`;
  });
  s += `<line class="axis-line" x1="${x0}" y1="${y1}" x2="${x1}" y2="${y1}"/>`;

  /* 低血糖阈值带与 70 线 */
  s += `<rect class="band-high" x="${x0}" y="${Y(70).toFixed(1)}" width="${x1 - x0}" height="${(y1 - Y(70)).toFixed(1)}" opacity=".55"/>`;
  s += `<line class="threshold" x1="${x0}" y1="${Y(70).toFixed(1)}" x2="${x1}" y2="${Y(70).toFixed(1)}"/>`;

  /* 面积 */
  const areaPts = data.map((d, i) => `${X(i).toFixed(1)},${Y(d.v).toFixed(1)}`).join(' ');
  s += `<polygon class="series-area" points="${x0},${y1} ${areaPts} ${X(data.length - 1).toFixed(1)},${y1}"/>`;

  /* 实测折线 */
  s += `<polyline class="series-main" points="${areaPts}"/>`;
  data.forEach((d, i) => {
    const last = i === data.length - 1;
    s += `<circle class="point${last ? '' : ''}" cx="${X(i).toFixed(1)}" cy="${Y(d.v).toFixed(1)}" r="${last ? 5 : 3.5}"><title>${C.esc(d.t)} · ${d.v} mg/dL · 实测</title></circle>`;
  });

  /* 示意插值预测：虚线 + 明确标注 */
  if (forecast.length) {
    // 无实测数据时无法与末点连线，仅绘制预测点，避免 data[data.length-1] 为 undefined 崩溃
    const tail = data.length ? [data[data.length - 1]] : [];
    const fpts = tail.concat(forecast).map((d, i) => `${X(Math.max(0, data.length - 1) + i).toFixed(1)},${Y(d.v).toFixed(1)}`).join(' ');
    s += `<polyline class="series-forecast" points="${fpts}"/>`;
    forecast.forEach((d, i) => {
      s += `<circle class="point point--alert" cx="${X(data.length + i).toFixed(1)}" cy="${Y(d.v).toFixed(1)}" r="3.5"><title>${C.esc(d.t)} · ${d.v} mg/dL · 示意插值</title></circle>`;
    });
    s += `<text x="${X(data.length).toFixed(1)}" y="${p.t + 4}" style="fill:var(--lumen)">示意插值 · 非实测预测</text>`;
  }

  /* 阈值标注最后绘制并靠左，避免与右侧预测虚线相撞 */
  s += `<text x="${x0 + 8}" y="${(Y(70) - 7).toFixed(1)}" text-anchor="start" style="fill:var(--risk-high)">70 mg/dL 参考线</text>`;

  /* X 轴标签 */
  all.forEach((d, i) => {
    s += `<text x="${X(i).toFixed(1)}" y="${y1 + 20}" text-anchor="middle">${C.esc(d.t)}</text>`;
  });
  s += `<text x="${x0}" y="${H - 4}" class="chart-num">单位 mg/dL · 时间 ${C.esc(APP.timezone)}</text>`;
  s += `</svg>`;
  return s;
}

/* --------------------------------------------------------------------------
   趋势页：多日血糖 + 风险等级色带
   -------------------------------------------------------------------------- */
function trendChart(items = []) {
  const W = 860, H = 316, p = { l: 48, r: 18, t: 22, b: 58 };
  const x0 = p.l, x1 = W - p.r, y0 = p.t, y1 = H - p.b;
  const dom = yDomain(items.map((d) => d.g));
  const yMin = dom.min, yMax = dom.max;
  const stepX = (x1 - x0) / Math.max(items.length - 1, 1);
  const X = (i) => x0 + i * stepX;
  const Y = (v) => C.scale(v, yMin, yMax, y1, y0);

  let s = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="血糖变化趋势与风险等级色带">`;
  dom.ticks.forEach((v) => {
    const y = Y(v).toFixed(1);
    s += `<line class="grid-line" x1="${x0}" y1="${y}" x2="${x1}" y2="${y}"/>`;
    s += `<text class="chart-num" x="${x0 - 10}" y="${(+y + 4).toFixed(1)}" text-anchor="end">${v}</text>`;
  });
  s += `<rect class="band-high" x="${x0}" y="${Y(70).toFixed(1)}" width="${x1 - x0}" height="${(y1 - Y(70)).toFixed(1)}" opacity=".5"/>`;
  s += `<line class="threshold" x1="${x0}" y1="${Y(70).toFixed(1)}" x2="${x1}" y2="${Y(70).toFixed(1)}"/>`;
  s += `<line class="axis-line" x1="${x0}" y1="${y1}" x2="${x1}" y2="${y1}"/>`;

  const pts = items.map((d, i) => `${X(i).toFixed(1)},${Y(d.g).toFixed(1)}`).join(' ');
  s += `<polygon class="series-area" points="${x0},${y1} ${pts} ${X(items.length - 1).toFixed(1)},${y1}"/>`;
  s += `<polyline class="series-main" points="${pts}"/>`;
  s += `<text x="${x0 + 8}" y="${(Y(70) - 7).toFixed(1)}" text-anchor="start" style="fill:var(--risk-high)">70 mg/dL 参考线</text>`;
  items.forEach((d, i) => {
    s += `<circle class="point" cx="${X(i).toFixed(1)}" cy="${Y(d.g).toFixed(1)}" r="3"><title>${C.esc(d.d)} · ${d.g} mg/dL</title></circle>`;
  });
  const labelEvery = items.length > 10 ? 2 : 1;
  items.forEach((d, i) => {
    if (i % labelEvery === 0 || i === items.length - 1) {
      s += `<text x="${X(i).toFixed(1)}" y="${y1 + 18}" text-anchor="middle">${C.esc(d.d)}</text>`;
    }
  });
  s += riskRibbon(items, x0, x1, y1 + 28, 8, X);
  s += `<text x="${x0}" y="${H - 4}">风险等级色带</text>`;
  s += `<text x="${x1}" y="${H - 4}" text-anchor="end" class="chart-num">单位 mg/dL</text>`;
  s += `</svg>`;
  return s;
}

/* --------------------------------------------------------------------------
   PPG 波形：正常节律 / 房颤节律（RR 间期不规则）
   -------------------------------------------------------------------------- */
function waveform(mode = 'af', W = 760, H = 190) {
  const rnd = seeded(mode === 'af' ? 71 : 42);
  const pts = [];
  const n = 600;
  for (let i = 0; i < n; i++) {
    const t = i / n;
    let rr = mode === 'af' ? 0.078 + (rnd() - 0.5) * 0.055 : 0.088;
    const phase = (t / rr) % 1;
    let v = 0;
    if (phase < 0.10) v = Math.sin((phase / 0.10) * Math.PI) * 1.0;
    else if (phase < 0.22) v = -Math.sin(((phase - 0.10) / 0.12) * Math.PI) * 0.22;
    else if (phase < 0.38) v = Math.sin(((phase - 0.22) / 0.16) * Math.PI) * 0.30;
    v += (rnd() - 0.5) * (mode === 'af' ? 0.075 : 0.035);
    const x = 8 + t * (W - 16);
    const y = H / 2 - v * (H * 0.36);
    pts.push(`${x.toFixed(1)},${y.toFixed(1)}`);
  }
  let s = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${mode === 'af' ? '房颤样不规则节律' : '正常窦性节律'} PPG 波形示意">`;
  for (let i = 1; i < 4; i++) {
    s += `<line class="grid-line" x1="8" y1="${(H / 4) * i}" x2="${W - 8}" y2="${(H / 4) * i}"/>`;
  }
  s += `<line class="axis-line" x1="8" y1="${H / 2}" x2="${W - 8}" y2="${H / 2}"/>`;
  s += `<polyline class="wave-line${mode === 'af' ? ' wave-alert' : ''}" points="${pts.join(' ')}"/>`;
  s += `<text x="8" y="14">600 采样点 · 波形示意（非诊断依据）</text>`;
  s += `<text x="${W - 8}" y="${H - 8}" text-anchor="end" class="chart-num">${mode === 'af' ? 'RR 间期不规则' : 'RR 间期规则'}</text>`;
  s += `</svg>`;
  return s;
}

/* --------------------------------------------------------------------------
   SHAP 贡献：零轴居中的水平发散条形
   -------------------------------------------------------------------------- */
function shapChart(features = []) {
  const W = 720, rowH = 38, p = { l: 150, r: 64, t: 18, b: 26 };
  const H = p.t + features.length * rowH + p.b;
  const x0 = p.l, x1 = W - p.r, zero = (x0 + x1) / 2;
  const max = Math.max(...features.map((f) => Math.abs(f.value)), 0.1);
  const toX = (v) => zero + (v / max) * ((x1 - x0) / 2);
  let s = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="SHAP 特征贡献发散条形图">`;
  s += `<line class="axis-line" x1="${zero}" y1="${p.t - 6}" x2="${zero}" y2="${H - p.b + 4}"/>`;
  s += `<text x="${zero}" y="${H - 6}" text-anchor="middle">0</text>`;
  s += `<text x="${x0}" y="${H - 6}" text-anchor="middle" class="chart-num">-0.45</text>`;
  s += `<text x="${x1}" y="${H - 6}" text-anchor="middle" class="chart-num">+0.45</text>`;
  features.forEach((f, i) => {
    const y = p.t + i * rowH;
    const bx = f.value >= 0 ? zero : toX(f.value);
    const bw = Math.abs(toX(f.value) - zero);
    s += `<text x="${x0 - 12}" y="${y + 20}" text-anchor="end">${C.esc(f.name)}</text>`;
    s += `<rect class="${f.value >= 0 ? 'bar-pos' : 'bar-neg'}" x="${bx.toFixed(1)}" y="${y + 7}" width="${bw.toFixed(1)}" height="16" rx="2"><title>${C.esc(f.name)} · SHAP ${f.value > 0 ? '+' : ''}${f.value.toFixed(3)}</title></rect>`;
    s += `<text class="chart-num" x="${x1 + 8}" y="${y + 20}" style="fill:var(--ink-2)">${f.value > 0 ? '+' : ''}${f.value.toFixed(3)}</text>`;
  });
  s += `</svg>`;
  return s;
}

/* --------------------------------------------------------------------------
   风险分布环形图
   -------------------------------------------------------------------------- */
function donutChart(dist = []) {
  const total = dist.reduce((a, b) => a + b.count, 0) || 1;
  const R = 62, SW = 18, cx = 100, cy = 100, circ = 2 * Math.PI * R;
  let acc = 0;
  let s = `<svg viewBox="0 0 200 200" role="img" aria-label="在管居民风险等级分布">`;
  s += `<circle cx="${cx}" cy="${cy}" r="${R}" fill="none" stroke="var(--surface-3)" stroke-width="${SW}"/>`;
  dist.forEach((d) => {
    const frac = d.count / total;
    const dash = `${(frac * circ).toFixed(2)} ${circ.toFixed(2)}`;
    s += `<circle cx="${cx}" cy="${cy}" r="${R}" fill="none" stroke="${d.color}" stroke-width="${SW}" stroke-dasharray="${dash}" stroke-dashoffset="${(-acc * circ).toFixed(2)}" transform="rotate(-90 ${cx} ${cy})"><title>${d.label} · ${d.count} 人</title></circle>`;
    acc += frac;
  });
  s += `<text x="${cx}" y="${cy - 2}" text-anchor="middle" class="chart-num" style="font-size:26px;fill:var(--ink)">${total.toLocaleString()}</text>`;
  s += `<text x="${cx}" y="${cy + 18}" text-anchor="middle">在管居民</text>`;
  s += `</svg>`;
  return s;
}

/* --------------------------------------------------------------------------
   迷你柱状：近 7 日预警量
   -------------------------------------------------------------------------- */
function weeklyBars(values = [], labels = ['一', '二', '三', '四', '五', '六', '日']) {
  if (!values.length) return '<div class="empty" role="status"><div class="empty__title">暂无预警数据</div><div class="empty__desc">本周还没有产生预警记录。</div></div>';
  const W = 420, H = 150, p = { l: 8, r: 8, t: 12, b: 28 };
  const max = Math.max(...values, 1);
  const step = (W - p.l - p.r) / values.length;
  let s = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="近七日预警量柱状图">`;
  s += `<line class="axis-line" x1="${p.l}" y1="${H - p.b}" x2="${W - p.r}" y2="${H - p.b}"/>`;
  values.forEach((v, i) => {
    const h = (v / max) * (H - p.t - p.b);
    const x = p.l + i * step + step * 0.22;
    const w = step * 0.56;
    const y = H - p.b - h;
    s += `<rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${w.toFixed(1)}" height="${h.toFixed(1)}" rx="2" fill="var(--brand-500)" opacity="${i === values.length - 1 ? 1 : 0.72}"><title>周${labels[i]} · ${v} 条</title></rect>`;
    s += `<text x="${(x + w / 2).toFixed(1)}" y="${H - 10}" text-anchor="middle">${labels[i]}</text>`;
  });
  s += `</svg>`;
  return s;
}

/* 迷你趋势线：用于卡片角标 */
function sparkline(values = [], W = 120, H = 34) {
  if (!values.length) return '';
  const min = Math.min(...values), max = Math.max(...values);
  const pts = values.map((v, i) => `${(i / Math.max(values.length - 1, 1) * W).toFixed(1)},${(H - 3 - ((v - min) / (max - min || 1)) * (H - 8)).toFixed(1)}`).join(' ');
  return `<svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" aria-hidden="true"><polyline points="${pts}" fill="none" stroke="var(--brand-600)" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round"/></svg>`;
}
