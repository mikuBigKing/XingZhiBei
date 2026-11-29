/* 图标集：内联线性 SVG，无外部依赖、无 emoji */
const svg = (body, size = 20) =>
  `<svg viewBox="0 0 24 24" width="${size}" height="${size}" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${body}</svg>`;

const I = {
  dashboard: (s) => svg('<rect x="3" y="3" width="7" height="9" rx="1.2"/><rect x="14" y="3" width="7" height="5" rx="1.2"/><rect x="14" y="12" width="7" height="9" rx="1.2"/><rect x="3" y="16" width="7" height="5" rx="1.2"/>', s),
  pulse: (s) => svg('<path d="M2 12h4l2.5-6 4 12 2.5-6H22"/>', s),
  heart: (s) => svg('<path d="M20.8 5.8a5.2 5.2 0 0 0-7.4 0L12 7.2l-1.4-1.4a5.2 5.2 0 0 0-7.4 7.4L12 21.6l8.8-8.4a5.2 5.2 0 0 0 0-7.4Z"/><path d="M3 12h4l1.6-2.6 2.4 5 2-2.4H21"/>', s),
  drop: (s) => svg('<path d="M12 2.7S5.5 9.5 5.5 14a6.5 6.5 0 0 0 13 0c0-4.5-6.5-11.3-6.5-11.3Z"/><path d="M9 15.5a3 3 0 0 0 3 2.6"/>', s),
  bell: (s) => svg('<path d="M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9Z"/><path d="M10 21h4"/>', s),
  explain: (s) => svg('<path d="M4 19V5"/><path d="M4 19h16"/><rect x="7" y="11" width="3" height="5" rx=".5"/><rect x="12" y="7" width="3" height="9" rx=".5"/><rect x="17" y="13" width="3" height="3" rx=".5"/>', s),
  leaf: (s) => svg('<path d="M20 4c-9 0-15 3.5-15 10a6 6 0 0 0 6 6c6.5 0 9-7 9-16Z"/><path d="M4 20c3-6 7-9 12-11"/>', s),
  archive: (s) => svg('<rect x="3" y="4" width="18" height="4" rx="1"/><path d="M5 8v11a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V8"/><path d="M10 12h4"/>', s),
  trend: (s) => svg('<path d="M3 17l5-6 4 3 5-8 4 4"/><path d="M17 6h4v4"/>', s),
  chat: (s) => svg('<path d="M20 15a3 3 0 0 1-3 3H8l-4 3V6a3 3 0 0 1 3-3h10a3 3 0 0 1 3 3Z"/><path d="M8 9h8M8 13h5"/>', s),
  building: (s) => svg('<rect x="4" y="3" width="16" height="18" rx="1"/><path d="M9 21v-5h6v5"/><path d="M8 7h2M14 7h2M8 11h2M14 11h2"/>', s),
  sliders: (s) => svg('<path d="M4 7h9M17 7h3M4 17h3M11 17h9"/><circle cx="15" cy="7" r="2"/><circle cx="9" cy="17" r="2"/>', s),
  palette: (s) => svg('<path d="M12 3a9 9 0 1 0 0 18h1.5a2 2 0 0 0 0-4H12a2 2 0 0 1 0-4h6a3 3 0 0 0 3-3A7 7 0 0 0 12 3Z"/><circle cx="7.5" cy="11" r=".9" fill="currentColor" stroke="none"/><circle cx="9.5" cy="7" r=".9" fill="currentColor" stroke="none"/><circle cx="14" cy="6.5" r=".9" fill="currentColor" stroke="none"/>', s),
  search: (s) => svg('<circle cx="11" cy="11" r="7"/><path d="m20 20-3.6-3.6"/>', s),
  menu: (s) => svg('<path d="M4 7h16M4 12h16M4 17h16"/>', s),
  close: (s) => svg('<path d="M6 6l12 12M18 6 6 18"/>', s),
  chevronRight: (s) => svg('<path d="m9 5 7 7-7 7"/>', s),
  chevronDown: (s) => svg('<path d="m5 9 7 7 7-7"/>', s),
  arrowRight: (s) => svg('<path d="M4 12h16M14 6l6 6-6 6"/>', s),
  upload: (s) => svg('<path d="M12 16V4M7 9l5-5 5 5"/><path d="M4 16v3a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-3"/>', s),
  download: (s) => svg('<path d="M12 4v12M7 11l5 5 5-5"/><path d="M4 17v2a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-2"/>', s),
  check: (s) => svg('<path d="m4 12 5 5L20 6"/>', s),
  checkCircle: (s) => svg('<circle cx="12" cy="12" r="9"/><path d="m8 12 3 3 5-6"/>', s),
  warning: (s) => svg('<path d="M12 3 2.5 20h19L12 3Z"/><path d="M12 9v5M12 17.5h.01"/>', s),
  info: (s) => svg('<circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 8h.01"/>', s),
  shield: (s) => svg('<path d="M12 2.5 4 6v6c0 5 3.4 8.4 8 9.5 4.6-1.1 8-4.5 8-9.5V6l-8-3.5Z"/><path d="m9 12 2 2 4-4"/>', s),
  clock: (s) => svg('<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3.5 2"/>', s),
  plus: (s) => svg('<path d="M12 5v14M5 12h14"/>', s),
  filter: (s) => svg('<path d="M3 5h18l-7 8v6l-4 2v-8L3 5Z"/>', s),
  user: (s) => svg('<circle cx="12" cy="8" r="4"/><path d="M4.5 20a7.5 7.5 0 0 1 15 0"/>', s),
  users: (s) => svg('<circle cx="9" cy="8" r="3.5"/><path d="M2.5 19a6.5 6.5 0 0 1 13 0"/><path d="M16 5.2a3.5 3.5 0 0 1 0 6.6M17.5 19a6 6 0 0 0-1.2-3.6"/>', s),
  logout: (s) => svg('<path d="M10 4H5a1 1 0 0 0-1 1v14a1 1 0 0 0 1 1h5"/><path d="M15 8l4 4-4 4M19 12H9"/>', s),
  file: (s) => svg('<path d="M13 3H6a1 1 0 0 0-1 1v16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V9l-6-6Z"/><path d="M13 3v6h6M8 14h8M8 17h5"/>', s),
  copy: (s) => svg('<rect x="8" y="8" width="12" height="12" rx="1.5"/><path d="M16 8V5a1 1 0 0 0-1-1H5a1 1 0 0 0-1 1v10a1 1 0 0 0 1 1h3"/>', s),
  eye: (s) => svg('<path d="M2.5 12S6 6 12 6s9.5 6 9.5 6-3.5 6-9.5 6-9.5-6-9.5-6Z"/><circle cx="12" cy="12" r="2.6"/>', s),
  refresh: (s) => svg('<path d="M20 11a8 8 0 0 0-14-4L4 9"/><path d="M4 4v5h5"/><path d="M4 13a8 8 0 0 0 14 4l2-2"/><path d="M20 20v-5h-5"/>', s),
  lock: (s) => svg('<rect x="4" y="10" width="16" height="11" rx="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3"/>', s),
  calendar: (s) => svg('<rect x="3" y="5" width="18" height="16" rx="1.5"/><path d="M3 10h18M8 3v4M16 3v4"/>', s),
  database: (s) => svg('<ellipse cx="12" cy="5.5" rx="8" ry="3"/><path d="M4 5.5v13c0 1.7 3.6 3 8 3s8-1.3 8-3v-13"/><path d="M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/>', s),
  cpu: (s) => svg('<rect x="6" y="6" width="12" height="12" rx="1.5"/><rect x="9.5" y="9.5" width="5" height="5" rx=".5"/><path d="M9 2v4M15 2v4M9 18v4M15 18v4M2 9h4M2 15h4M18 9h4M18 15h4"/>', s),
  target: (s) => svg('<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1.4" fill="currentColor" stroke="none"/>', s),
  clipboard: (s) => svg('<rect x="5" y="4" width="14" height="17" rx="1.5"/><path d="M9 4V2.8h6V4"/><path d="M9 10h6M9 14h6M9 18h3"/>', s),
  sun: (s) => svg('<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>', s),
  moon: (s) => svg('<path d="M20 14.5A8.5 8.5 0 0 1 9.5 4 8.5 8.5 0 1 0 20 14.5Z"/>', s),
  keyboard: (s) => svg('<rect x="2" y="6" width="20" height="12" rx="2"/><path d="M6 10h.01M10 10h.01M14 10h.01M18 10h.01M6 14h.01M10 14h.01M14 14h.01M18 14h.01M8 18h8"/>', s),
  external: (s) => svg('<path d="M14 4h6v6M20 4l-9 9"/><path d="M19 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1h5"/>', s),
  print: (s) => svg('<path d="M7 8V3h10v5"/><rect x="4" y="8" width="16" height="8" rx="1"/><path d="M7 14h10v7H7z"/>', s),
  xCircle: (s) => svg('<circle cx="12" cy="12" r="9"/><path d="m9 9 6 6M15 9l-6 6"/>', s),
  more: (s) => svg('<circle cx="5" cy="12" r="1.4" fill="currentColor" stroke="none"/><circle cx="12" cy="12" r="1.4" fill="currentColor" stroke="none"/><circle cx="19" cy="12" r="1.4" fill="currentColor" stroke="none"/>', s),
  spark: (s) => svg('<path d="M12 2.5 13.8 9l6.2 1.8-6.2 1.8L12 19l-1.8-6.4L4 10.8 10.2 9 12 2.5Z"/>', s),
  layers: (s) => svg('<path d="m12 3 9 5-9 5-9-5 9-5Z"/><path d="m3 13 9 5 9-5M3 17l9 5 9-5"/>', s),
};

/* 品牌光迹：脉搏节律线 */
function lumenTrace(width = 220, height = 22, amplitude = 7) {
  const pts = [];
  const n = 90;
  for (let i = 0; i <= n; i++) {
    const t = i / n;
    let y = height / 2;
    const beat = (t * 3) % 1;
    if (beat < 0.07) y -= amplitude * (1 - beat / 0.07) * 1.4;
    else if (beat < 0.15) y += amplitude * 0.55 * (1 - (beat - 0.07) / 0.08);
    else if (beat < 0.24) y -= amplitude * 0.35 * Math.sin(((beat - 0.15) / 0.09) * Math.PI);
    y += Math.sin(t * 34) * 0.7;
    pts.push(`${(t * width).toFixed(1)},${y.toFixed(1)}`);
  }
  return `<svg class="lumen-line" viewBox="0 0 ${width} ${height}" preserveAspectRatio="none" aria-hidden="true"><polyline points="${pts.join(' ')}" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linejoin="round" stroke-linecap="round"/></svg>`;
}
