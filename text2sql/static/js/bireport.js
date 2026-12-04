// BI report renderer (step 1): draws a validated report specification v1.0 from the server's preview. Only the fixed
// components below exist; every text goes through h() (text nodes, never HTML); every number shown was computed on the
// server (KPIs, totals) or is drawn from the answer's own rows by the same chart and table code as the Ask page.
import { h, fill, fmtNum, fmtCompact, fmtTime, fullscreenButton } from './core.js';
import { chartBlock, dataTable, measureDetails, graphText } from './results.js';
import { graphBlock } from './kgview.js';

const KIND = { fact: ['Fact', 'good'], interpretation: ['Interpretation', 'info'], recommendation: ['Recommendation', 'warn'] };

export function formatValue(v, meta = {}, fmt = {}, currency) {
  if (v == null) return '–';
  if (typeof v !== 'number') return String(v).replace(/ 00:00:00$/, '');
  const style = fmt.number_style || (meta.semantic_type === 'currency' ? 'currency' : meta.semantic_type === 'percentage' ? 'percent' : 'compact');
  const d = fmt.decimals;
  if (style === 'percent') return `${v.toLocaleString(undefined, { maximumFractionDigits: d ?? 1 })}%`;
  if (style === 'currency' && currency === 'INR') return inr(v, d, !fmt.full);
  if (style === 'currency' && currency) {
    try {
      const compact = !fmt.full && Math.abs(v) >= 1e5;
      return new Intl.NumberFormat(undefined, { style: 'currency', currency, notation: compact ? 'compact' : 'standard',
        maximumFractionDigits: d ?? (compact ? 1 : 2) }).format(v);
    } catch { /* unknown code: fall through */ }
  }
  if (style === 'plain' || fmt.full) return fmtNum(v, d);
  return Math.abs(v) >= 1e4 ? fmtCompact(v) : fmtNum(v, d);
}

/** Rupees the Indian way: ₹12,34,567.89 in full; ₹3.2 Cr / ₹45.6 L when compact (1 lakh = 1,00,000; 1 crore = 100 lakh). */
export function inr(v, d, compact) {
  const a = Math.abs(v);
  if (compact && a >= 1e7) return `₹${(v / 1e7).toLocaleString('en-IN', { maximumFractionDigits: d ?? 2 })} Cr`;
  if (compact && a >= 1e5) return `₹${(v / 1e5).toLocaleString('en-IN', { maximumFractionDigits: d ?? 1 })} L`;
  return '₹' + v.toLocaleString('en-IN', { minimumFractionDigits: d ?? 2, maximumFractionDigits: d ?? 2 });
}

const periodText = p => p && p.start ? (p.start === p.end ? p.start : `${p.start} – ${p.end}`) : '';

/** payload = the /api/bi/preview response. Returns { el, destroy }. */
export function renderReport(payload, opts = {}) {
  const { spec, values = {}, results = {} } = payload;
  const blocks = [];
  const titles = {};
  (spec.sections || []).forEach(s => s.components.forEach(c => { titles[c.component_id] = c.title || c.type.replace(/_/g, ' '); }));
  Object.entries(results).forEach(([rid, r]) => { titles[rid] = r.contract.question; });
  const contractOf = c => c.data && results[c.data.result_id]?.contract;
  const metaOf = (c, col) => contractOf(c)?.columns.find(m => m.name === col) || {};

  const source = c => {
    const k = contractOf(c);
    if (!k) return null;
    const p = periodText(k.reporting_context);
    return h('div', { class: 'bi-source small dim', title: k.sql ? k.sql : '' }, 'Source: “', k.question, '” · ', k.data_source.source_name,
      p ? ` · ${p}` : '', k.truncated ? ' · first rows only (row limit reached)' : '', k.reporting_context.row_filters_applied ? ' · 🔒 your data filters applied' : '');
  };

  function kpi(c) {
    const v = values[c.component_id] || {};
    const meta = metaOf(c, c.data.value_column), k = contractOf(c);
    const cur = meta.currency || k?.reporting_context.currency;
    const def = k?.business_definitions?.find(b => b.metric === c.data.value_column);
    const prev = v.previous;
    const show = x => !(c.format?.hide || []).includes(x);       // the editor can leave details off a card (Edit → KPI card)
    return h('div', { class: 'bi-kpi' + (c.format?.icon ? ' with-icon' : ''), title: def ? `${def.title}: ${def.definition}` : '' },
      c.format?.icon ? h('div', { class: 'bi-kpi-icon', 'aria-hidden': 'true' }, ICONS[c.format.icon] || '•') : null,
      h('div', { class: 'bi-kpi-label' }, c.title || meta.label || c.data.value_column),
      h('div', { class: 'bi-kpi-value' }, formatValue(v.value, meta, c.format, cur)),
      v.period && show('period') ? h('div', { class: 'small dim' }, String(v.period).replace(/ 00:00:00$/, '')) : null,
      prev && prev.change_pct != null && show('change') ? h('div', { class: 'bi-kpi-delta ' + (prev.change_pct >= 0 ? 'up' : 'down') },
        `${prev.change_pct >= 0 ? '▲' : '▼'} ${Math.abs(prev.change_pct).toLocaleString()}% vs ${String(prev.period).replace(/ 00:00:00$/, '')} (${formatValue(prev.value, meta, c.format, cur)})`) : null,
      v.trend?.length > 1 ? sparkline(v.trend) : null,
      v.blanks && show('notes') ? h('div', { class: 'small dim' }, `${v.blanks} blank value${v.blanks === 1 ? '' : 's'} left out`) : null,
      v.caution && show('notes') ? h('div', { class: 'small', style: 'color:var(--warn)' }, '⚠ ', v.caution) : null,
      meta.measure && show('definition') ? measureDetails(meta.measure, { compact: true }) : null,
      show('source') ? source(c) : null);
  }

  // dashboards: a click on a category value filters every answer (the server finds the column's table in each data model)
  function pick(c, col, label) {
    const r = results[c.data.result_id], i = r.columns.findIndex(x => x.name === col);
    const raw = r.rows.map(row => row[i]).find(v => v != null && String(v).replace(/ 00:00:00$/, '') === String(label));
    if (raw !== undefined) opts.onPick({ result_id: c.data.result_id, column: col, value: raw });
  }

  // a country map: the server worked out one figure per country (bi_map.values); the outlines are the vendored world file
  function mapChart(c) {
    const v = values[c.component_id] || { countries: {}, raw: {}, unmatched: [] };
    const meta = metaOf(c, c.data.value_column), cur = contractOf(c)?.reporting_context?.currency;
    const fmt = x => formatValue(x, meta, c.format || {}, cur);
    const box = h('div', { class: 'bi-map' }, h('div', { class: 'small dim' }, 'Loading the map…'));
    const names = Object.keys(v.countries || {});
    world().then(w => {
      const NS = 'http://www.w3.org/2000/svg';
      const svg = document.createElementNS(NS, 'svg');
      svg.setAttribute('viewBox', `0 0 ${w.width} ${w.height}`); svg.setAttribute('class', 'bi-map-svg');
      for (const ctry of w.countries) {
        const val = v.countries[ctry.name];
        const p = document.createElementNS(NS, 'path');
        p.setAttribute('d', ctry.rings.map(r => 'M' + r.map(pt => pt.join(',')).join('L') + 'Z').join(''));
        p.setAttribute('class', val == null ? 'none' : `s${shade(val, v.min, v.max)}`);
        const t = document.createElementNS(NS, 'title');
        t.textContent = val == null ? ctry.name : `${ctry.name}: ${fmt(val)}` + (opts.onPick ? ' — click to filter the dashboard' : '');
        p.append(t);
        if (val != null && opts.onPick) {
          p.classList.add('pick'); p.setAttribute('tabindex', '0'); p.setAttribute('role', 'button');
          const go = () => opts.onPick({ result_id: c.data.result_id, column: c.data.country_column, value: v.raw[ctry.name] });
          p.addEventListener('click', go); p.addEventListener('keydown', e => { if (e.key === 'Enter') go(); });
        }
        svg.append(p);
      }
      const top = [...names].sort((a, b) => v.countries[b] - v.countries[a]);
      fill(box, svg,
        names.length ? h('div', { class: 'bi-map-legend small' }, h('span', {}, fmt(v.min)), h('span', { class: 'bi-map-scale' }, [0, 1, 2, 3, 4].map(i => h('i', { class: `s${i}` }))), h('span', {}, fmt(v.max)),
          h('span', { class: 'dim' }, ` · highest: ${top.slice(0, 3).map(n => `${n} ${fmt(v.countries[n])}`).join(', ')}`)) : h('div', { class: 'small dim' }, 'No row could be placed on the map.'),
        v.unmatched?.length ? h('div', { class: 'small dim' }, 'Not on the map: ', v.unmatched.slice(0, 8).join(', '), v.unmatched.length > 8 ? '…' : '') : null);
    }).catch(() => fill(box, h('div', { class: 'banner bad' }, 'The map outlines could not be loaded.')));
    const alt = c.alt_text || `${c.title || 'Map'}: ${c.data.value_column} by country, ${names.length} countries.`;
    return h('div', { role: 'img', 'aria-label': alt }, box, source(c));
  }

  function graphChart(c) {
    const r = results[c.data.result_id], g = values[c.component_id]?.graph;
    if (!g?.nodes?.length) return h('p', { class: 'small dim' }, 'There is nothing to draw: the answer returned no nodes.');
    const b = graphBlock({ id: r.contract.run_id, graph: g, connection_id: r.contract.data_source.source_id, language: 'Cypher' }, { readonly: !!opts.readonly, layout: c.data.layout });
    blocks.push(b);
    return h('div', { class: 'bi-graph' }, b.el, source(c));
  }

  function chart(c) {
    if (c.type === 'graph_chart') return graphChart(c);
    if (c.type === 'map_chart') return mapChart(c);
    const r = results[c.data.result_id];
    const d = c.data;
    let rows = r.rows;
    let cfg;
    if (c.type === 'line_chart') cfg = { type: 'line', x: d.x_column, y: d.series.map(s => s.column), series: d.split_column || null };
    else if (c.type === 'area_chart') cfg = { type: 'area', x: d.x_column, y: d.series.map(s => s.column), series: null };
    else if (c.type === 'bar_chart') {
      cfg = { type: d.orientation === 'horizontal' ? 'hbar' : 'bar', x: d.x_column, y: [...d.series.map(s => s.column), ...(d.reference_column ? [d.reference_column] : [])], series: null };   // actual beside its target
      const xi = r.columns.findIndex(col => col.name === d.x_column), yi = r.columns.findIndex(col => col.name === d.series[0].column);
      const unique = new Set(rows.map(row => String(row[xi]))).size === rows.length;
      if (unique && d.sort !== 'none') rows = [...rows].sort((a, b) => (d.sort === 'desc' ? -1 : 1) * ((a[yi] ?? -Infinity) - (b[yi] ?? -Infinity)));
      if (unique && d.limit) rows = rows.slice(0, d.limit);
    } else if (c.type === 'stacked_bar_chart') cfg = { type: 'stacked', x: d.x_column, y: [d.value_column], series: d.split_column };
    else cfg = { type: 'doughnut', x: d.category_column, y: [d.value_column], series: null, keepOrder: !!metaOf(c, d.category_column).ranges };   // as bi_pdf.chart_cfg
    if (r.contract?.reporting_context?.currency === 'INR') cfg.indian = true;
    const pickable = opts.onPick && ['category', 'identifier'].includes(metaOf(c, cfg.x).semantic_type) && !cfg.series;
    const block = chartBlock({ ...r, rows }, cfg, { controls: false, onPick: pickable ? (col, label) => pick(c, col, label) : null });
    blocks.push(block);
    const alt = c.alt_text || `${c.title || 'Chart'}: ${cfg.y.join(', ')} by ${cfg.x}${cfg.series ? ' and ' + cfg.series : ''}.`;
    return h('div', { role: 'img', 'aria-label': alt }, block.el, source(c));
  }

  function table(c) {
    const r = results[c.data.result_id];
    const idx = c.data.columns.map(n => r.columns.findIndex(col => col.name === n));
    let rows = r.rows.map(row => idx.map(i => row[i]));
    if (c.data.sort_column) {
      const si = c.data.columns.indexOf(c.data.sort_column), dir = c.data.sort === 'asc' ? 1 : -1;
      rows.sort((a, b) => (a[si] == null) - (b[si] == null) || (a[si] > b[si] ? dir : a[si] < b[si] ? -dir : 0));
    }
    const shown = rows.slice(0, c.data.max_rows);
    const totals = values[c.component_id]?.totals;
    const metas = c.data.columns.map(n => metaOf(c, n));
    const cur = r.contract.reporting_context.currency;
    const fmt = (i, v) => typeof v === 'number' && ['currency', 'percentage', 'quantity', 'number'].includes(metas[i].semantic_type)
      ? formatValue(v, metas[i], { full: true, decimals: c.format.decimals ?? (metas[i].semantic_type === 'quantity' ? 0 : 2), number_style: c.format.number_style || (metas[i].semantic_type === 'currency' ? 'currency' : metas[i].semantic_type === 'percentage' ? 'percent' : 'plain') }, metas[i].currency || cur)
      : typeof v === 'number' ? String(v) : (graphText(v) ?? String(v).replace(/ 00:00:00$/, ''));
    const bars = (c.data.bars || []).map(n => c.data.columns.indexOf(n)).filter(i => i >= 0);
    const pickCol = metas.findIndex(m => ['category', 'identifier'].includes(m.semantic_type));     // a row click filters by its first category
    const peak = Object.fromEntries(bars.map(i => [i, Math.max(...shown.map(row => Math.abs(typeof row[i] === 'number' ? row[i] : 0)), 0) || 1]));
    const cell = (i, v) => bars.includes(i) && typeof v === 'number'     // a bar inside the cell, as long as the value's share of the largest
      ? h('div', { class: 'bi-cellbar' }, h('span', { class: 'bar' + (v < 0 ? ' neg' : ''), style: `width:${Math.round(Math.abs(v) / peak[i] * 100)}%` }), h('span', { class: 'v' }, fmt(i, v)))
      : fmt(i, v);
    return h('div', {}, dataTable({ columns: idx.map(i => r.columns[i]), rows: shown.map(row => row.map((v, i) => v == null ? { blank: blankText(metas[i]) } : v)), truncated: r.contract.truncated },
      { format: (i, v) => v && typeof v === 'object' && 'blank' in v ? v.blank : cell(i, v), label: col => metaOf(c, col.name).label || col.name, blank: '(blank)',
        ...(opts.onPick && pickCol >= 0 ? { rowTitle: `Click to filter the dashboard by this ${metas[pickCol].label || c.data.columns[pickCol]}`,
          rowClick: row => { const v = row[pickCol]; if (v != null && typeof v !== 'object') opts.onPick({ result_id: c.data.result_id, column: c.data.columns[pickCol], value: v }); } } : {}) }),
      shown.length < rows.length ? h('div', { class: 'small dim' }, `First ${shown.length} of ${rows.length} rows.`) : null,
      totals && Object.keys(totals).length ? h('div', { class: 'bi-total small' }, h('b', {}, 'Total: '),
        Object.entries(totals).map(([n, v], i) => [i ? ' · ' : '', `${metaOf(c, n).label || n} ${formatValue(v, metaOf(c, n), c.format, metaOf(c, n).currency)}`])) : null,
      source(c));
  }

  function statements(c) {
    return h('ul', { class: 'bi-items' }, c.items.map(it => h('li', {},
      h('span', { class: 'badge ' + KIND[it.kind][1] }, KIND[it.kind][0]),
      it.source === 'computed' ? h('span', { class: 'badge', title: 'Written by AskData from the data, not by the AI' }, '∑ from the data')
        : it.source === 'ai' ? h('span', { class: 'badge', title: 'Written by the AI; any figure in it was checked against the data' }, '✨ AI')
        : h('span', { class: 'badge', title: 'Written or edited by a person; not checked against the data' }, '✍ edited'), ' ', it.text,
      h('span', { class: 'small dim' }, '  — based on ', it.evidence.map(e => titles[e] || e).join('; ')))));
  }

  function filterBar() {
    const p = periodText(spec.reporting_period) || [...new Set(Object.values(results).map(r => periodText(r.contract.reporting_context)).filter(Boolean))].join(' · ');
    const filtered = Object.values(results).some(r => r.contract.reporting_context.row_filters_applied);
    return h('div', { class: 'row wrap bi-filters' }, p ? h('span', { class: 'badge' }, '📅 ', p) : null,
      spec.currency ? h('span', { class: 'badge' }, spec.currency) : null,
      [...new Set(Object.values(results).map(r => r.contract.data_source.source_name))].map(n => h('span', { class: 'badge' }, '🗄 ', n)),
      filtered ? h('span', { class: 'badge warn' }, '🔒 your data filters applied') : null);
  }

  function component(c) {
    let body;
    try {
      if (c.type === 'kpi') body = kpi(c);
      else if (c.type.endsWith('_chart')) body = chart(c);
      else if (c.type === 'table') body = table(c);
      else if (['text_insight', 'executive_summary', 'recommendations'].includes(c.type)) body = statements(c);
      else if (c.type === 'filter_bar') body = filterBar();
      else if (c.type === 'section_heading') return h('div', { class: 'bi-cell span-12' }, h('h3', {}, c.title), c.text ? h('p', { class: 'muted' }, c.text) : null);
    } catch (e) {
      body = h('div', { class: 'banner bad' }, 'This part could not be drawn.');
    }
    const plain = c.type === 'kpi' || c.type === 'filter_bar';
    const k = contractOf(c);
    const labelOf = fid => (spec.filters || []).find(f => f.filter_id === fid)?.label || fid;
    const tags = spec.layout === 'dashboard' && k ? [
      k.verified === false ? h('span', { class: 'badge warn', title: 'This answer was written by the AI and is not one of the verified questions yet. A steward can confirm it in the chat it came from.' }, 'Not yet verified') : null,
      ...(k.picked_filters?.not_applied || []).map(fid => h('span', { class: 'badge', title: 'This filter is not linked to this answer\'s data model, so the figures here are not narrowed by it.' }, `Not filtered by ${labelOf(fid)}`))] : [];
    const cell = h('div', { class: `bi-cell span-${c.layout.column_span}` + (plain ? '' : ' card'), 'data-component': c.component_id },
      opts.tileTools ? opts.tileTools(c) : null,
      !plain && c.title ? h('h3', { class: 'bi-title' }, c.title) : null, !plain && c.subtitle ? h('div', { class: 'small dim' }, c.subtitle) : null,
      tags.some(Boolean) ? h('div', { class: 'row wrap bi-tags' }, tags) : null, body);
    if (!plain && !['text_insight', 'executive_summary', 'recommendations'].includes(c.type)) cell.prepend(fullscreenButton(cell, 'Show this part on the full screen'));
    return cell;
  }

  const k = Object.values(results)[0]?.contract;
  const ctx = Object.values(results).map(r => r.contract?.reporting_context || {});
  const starts = ctx.map(c => c.start).filter(Boolean).sort(), ends = ctx.map(c => c.end).filter(Boolean).sort();
  const overall = periodText(spec.reporting_period) || (starts.length && ends.length ? periodText({ start: starts[0], end: ends[ends.length - 1] }) : '');   // as the PDF
  const section = s => h('section', { class: 'bi-section' }, s.title ? h('h2', {}, s.title) : null,
    s.description ? h('p', { class: 'muted' }, s.description) : null, h('div', { class: 'bi-grid' }, s.components.map(component)));
  const appendix = (spec.sections || []).filter(s => s.role === 'appendix');
  const dash = spec.layout === 'dashboard';
  const onPage = s => !dash || !opts.page || s.page === opts.page;
  const el = h('div', { class: 'bi-report' + (spec.layout === 'executive' ? ' executive' : '') + (dash ? ` dashboard theme-${spec.theme || 'ocean'}` : '') },
    h('header', { class: 'bi-head' }, h('h1', {}, spec.title), spec.description ? h('p', { class: 'muted' }, spec.description) : null,
      h('div', { class: 'small dim' }, [spec.audience ? `For ${spec.audience}` : null, overall ? `Period ${overall}` : null,
        `Live data, refreshed ${fmtTime(payload.refreshed_at)}`].filter(Boolean).join(' · ')),
      Object.values(results).some(r => r.contract?.data_source?.illustrative)
        ? h('div', { class: 'banner warn small bi-illustrative' }, '🧪 Illustrative figures: they come from a bundled sample data model whose data is invented for demonstration.') : null),
    payload.warnings?.length && opts.showWarnings !== false ? h('details', { class: 'banner warn' }, h('summary', {}, `${payload.warnings.length} note${payload.warnings.length === 1 ? '' : 's'} on this report`),
      h('ul', {}, payload.warnings.map(w => h('li', {}, w)))) : null,
    opts.top || null,
    (spec.sections || []).filter(s => s.role !== 'appendix' && onPage(s)).map(section),
    appendix.length ? h('details', { class: 'bi-appendix', open: !!opts.openAppendix }, h('summary', {}, `Appendix — supporting detail (${appendix.length} part${appendix.length === 1 ? '' : 's'})`),
      appendix.map(section)) : null);
  return { el, destroy: () => blocks.forEach(b => b.destroy()), repaint: () => blocks.forEach(b => b.repaint?.()) };
}

const ICONS = { sales: '🛒', target: '🎯', profit: '💰', percent: '％', money: '💵', orders: '📦', customers: '👥', units: '🔢', time: '⏱', alert: '⚠', growth: '📈', stock: '🏬' };

/** The small trend inside a KPI card: one point per period, the highest green and the lowest red (inline SVG, no library). */
let WORLD = null;
function world() {           // the country outlines, fetched once (static/vendor/world-countries.json, Natural Earth)
  WORLD = WORLD || fetch('/static/vendor/world-countries.json').then(r => { if (!r.ok) throw new Error('map'); return r.json(); }).catch(e => { WORLD = null; throw e; });
  return WORLD;
}

/** The colour step of a value, 0-4: keep identical to bi_map.shade. */
function shade(v, lo, hi) {
  if (lo == null || hi == null || hi === lo) return 4;
  return Math.min(4, Math.floor((v - lo) / (hi - lo) * 5));
}

function sparkline(trend) {
  const NS = 'http://www.w3.org/2000/svg';
  const W = 160, H = 36, pad = 3;
  const vals = trend.map(p => p.value), lo = Math.min(...vals), hi = Math.max(...vals), span = hi - lo || 1;
  const x = i => pad + i * (W - 2 * pad) / Math.max(vals.length - 1, 1), y = v => H - pad - (v - lo) / span * (H - 2 * pad);
  const svg = document.createElementNS(NS, 'svg');
  svg.setAttribute('viewBox', `0 0 ${W} ${H}`); svg.setAttribute('class', 'bi-spark'); svg.setAttribute('role', 'img');
  svg.setAttribute('aria-label', `Trend over ${vals.length} periods, from ${trend[0].period} to ${trend[trend.length - 1].period}`);
  const path = document.createElementNS(NS, 'polyline');
  path.setAttribute('points', vals.map((v, i) => `${x(i)},${y(v)}`).join(' ')); path.setAttribute('class', 'line');
  svg.append(path);
  for (const [v, cls] of [[hi, 'hi'], [lo, 'lo']]) {
    const i = vals.indexOf(v), dot = document.createElementNS(NS, 'circle');
    dot.setAttribute('cx', x(i)); dot.setAttribute('cy', y(v)); dot.setAttribute('r', 3); dot.setAttribute('class', cls);
    const t = document.createElementNS(NS, 'title'); t.textContent = `${cls === 'hi' ? 'Highest' : 'Lowest'}: ${String(trend[i].period).replace(/ 00:00:00$/, '')}`;
    dot.append(t); svg.append(dot);
  }
  return svg;
}

/** A missing value: 'n/a' for a ratio or percentage (nothing to work it out from), else '(blank)' - never 0. Keep identical to bi_pdf.blank_text. */
export function blankText(meta) {
  const ratio = meta.semantic_type === 'percentage' || ['ratio', 'non_additive'].includes(meta.measure?.aggregation);
  return ratio ? 'n/a' : '(blank)';
}
