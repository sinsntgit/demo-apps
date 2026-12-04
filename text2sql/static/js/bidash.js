// Dashboards: an AI report with layout "dashboard" - pages as tabs, filters at the top, KPI cards with their trend, charts
// and tables on a 12-column grid. Three ways in: describe what you want (the AI proposes questions from names and training,
// you review them, AskData answers them and lays them out), build it by hand by dragging answers onto the grid, or open a saved
// one. Every figure is computed on the server for the person looking; filters only narrow what they may already see.
import { h, fill, api, busy, fail, toast, modal, field, select, check, confirmDialog, deleteReport, fmtTime } from './core.js';
import { renderReport } from './bireport.js';
import { shareReport, scheduleReport, savedCopies, dataModelFilter, chatFilter } from './reports.js';

const VISUALS = [['kpi', 'KPI card'], ['trend', 'Trend over time'], ['bar', 'Bar chart'], ['donut', 'Donut'], ['map', 'Map (by country)'], ['table', 'Table'], ['graph', 'Graph (Neo4j nodes)']];
const WIDTHS = [[2, '⅙ width'], [3, '¼ width'], [4, '⅓ width'], [6, '½ width'], [8, '⅔ width'], [12, 'Full width']];
const THEMES = [['ocean', 'Ocean blue'], ['earth', 'Earth brown'], ['teal', 'Teal'], ['slate', 'Slate'], ['enterprise_light', 'Light'], ['enterprise_dark', 'Dark']];
const KINDS = [['values', 'A list to tick (region, channel, product …)'], ['year', 'Year'], ['date_range', 'Date range (from – to)']];
const DRAFT_KEY = 't2s-dashboard-draft';
const clone = x => JSON.parse(JSON.stringify(x));
const sel = x => encodeURIComponent(JSON.stringify(x || {}));

// ---------------------------------------------------------------------------------------------------- the filter bar
/** The filters at the top of a dashboard. onApply(selection) is called with the new choice ({} = clear all). */
export function filterBar(spec, selection, onApply, { editing = false } = {}) {
  const filters = spec.filters || [];
  if (!filters.length) return editing ? h('div', { class: 'small dim dash-filters' }, 'No filters yet - add them with “⚙ Filters”.') : null;
  const chosen = clone(selection || {});
  const parts = filters.map(f => {
    const cur = chosen[f.filter_id];
    const summary = !cur ? 'All' : f.kind === 'date_range' ? `${cur.from || '…'} – ${cur.to || '…'}`
      : (cur.years || cur.values || []).length === 1 ? String((cur.years || cur.values)[0]) : `${(cur.years || cur.values).length} chosen`;
    if (f.kind === 'date_range') {
      const from = h('input', { type: 'date', value: cur?.from || '' }), to = h('input', { type: 'date', value: cur?.to || '' });
      return h('details', { class: 'dash-filter' }, h('summary', {}, h('span', { class: 'small dim' }, f.label), h('b', {}, summary)),
        h('div', { class: 'dash-filter-pop stack' }, field('From', from), field('To', to),
          h('div', { class: 'row' }, h('button', { class: 'btn sm', onclick: () => { delete chosen[f.filter_id]; onApply(chosen); } }, 'All'),
            h('span', { class: 'spacer' }), h('button', { class: 'btn sm primary', onclick: () => {
              if (from.value || to.value) chosen[f.filter_id] = { ...(from.value ? { from: from.value } : {}), ...(to.value ? { to: to.value } : {}) };
              else delete chosen[f.filter_id];
              onApply(chosen);
            } }, 'Apply'))));
    }
    const box = h('div', { class: 'dash-filter-list' }, h('span', { class: 'spinner' }));
    const picked = new Set((cur?.years || cur?.values || []).map(String));
    let values = [];
    const det = h('details', { class: 'dash-filter' }, h('summary', {}, h('span', { class: 'small dim' }, f.label), h('b', {}, summary)),
      h('div', { class: 'dash-filter-pop stack' }, box, h('div', { class: 'row' },
        h('button', { class: 'btn sm', onclick: () => { delete chosen[f.filter_id]; onApply(chosen); } }, 'All'), h('span', { class: 'spacer' }),
        h('button', { class: 'btn sm primary', onclick: () => {
          const vs = values.filter(v => picked.has(String(v)));
          if (vs.length) chosen[f.filter_id] = f.kind === 'year' ? { years: vs.map(Number) } : { values: vs }; else delete chosen[f.filter_id];
          onApply(chosen);
        } }, 'Apply'))));
    det.addEventListener('toggle', () => {           // the list is read when opened, with the viewer's own access
      if (!det.open || values.length) return;
      api('POST', '/api/bi/filter-values', { kind: f.kind, links: f.links || [] }).then(out => {
        values = out.values;
        fill(box, values.length ? values.map(v => h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: picked.has(String(v)),
          onchange: e => e.target.checked ? picked.add(String(v)) : picked.delete(String(v)) }), h('span', {}, String(v).replace(/ 00:00:00$/, ''))))
          : h('div', { class: 'small dim' }, (f.links || []).length ? 'No values.' : 'This filter is not linked to a data model yet.'),
          out.more ? h('div', { class: 'small dim' }, 'Showing the first 500.') : null);
      }).catch(e => fill(box, h('div', { class: 'small', style: 'color:var(--bad)' }, e.message)));
    });
    return det;
  });
  const any = Object.keys(chosen).length;
  return h('div', { class: 'row wrap dash-filters', role: 'group', 'aria-label': 'Dashboard filters' }, parts,
    h('button', { class: 'btn sm ghost', disabled: !any, onclick: () => onApply({}) }, 'Clear all'));
}

function pageTabs(spec, page, onPick, extra) {
  const pages = spec.pages || [];
  return h('div', { class: 'tabs dash-tabs', role: 'tablist' }, pages.map(p => h('button', { class: p.page_id === page ? 'on' : '', role: 'tab',
    'aria-selected': String(p.page_id === page), onclick: () => onPick(p.page_id) }, p.title)), extra || null);
}

// ---------------------------------------------------------------------------------------------------- a saved dashboard
export async function dashboardView(root, id, def, data) {
  const page = h('div', { class: 'page dash-page' });
  fill(root, page);
  let current = null, tab = data.spec?.pages?.[0]?.page_id;
  const clickOf = d => d.click?.applied ? { click: { result_id: d.click.result_id, column: d.click.column, values: d.click.values } } : {};
  const full = () => ({ ...data.selection, ...clickOf(data) });          // what this viewer chose, including a click
  const reload = async chosen => {
    data = await api('GET', `/api/bi/reports/${id}?filters=${sel(chosen)}`);
    if (data.click && !data.click.applied) toast(data.click.message, true);
    show();
  };
  // a click on a bar, slice, table row or country: through the dashboard's own filter on that column when it has one,
  // otherwise as a temporary filter the server links to the same column in every data model (never saved)
  const onPick = ({ result_id, column, value }) => busy(page, () => {
    const sid = data.results[result_id]?.contract?.data_source?.source_id;
    const own = (data.spec.filters || []).find(f => f.filter_id !== 'click' && f.kind === 'values'
      && (f.links || []).some(l => l.source_id === sid && l.column.toLowerCase() === column.toLowerCase()));
    if (own) return reload({ ...data.selection, ...clickOf(data), [own.filter_id]: { values: [value] } });
    return reload({ ...data.selection, click: { result_id, column, values: [value] } });
  });
  function show() {
    current?.destroy();
    const spec = { ...(data.spec || { pages: [] }) };
    spec.filters = (spec.filters || []).filter(f => f.filter_id !== 'click');
    if (!spec.pages?.some(p => p.page_id === tab)) tab = spec.pages?.[0]?.page_id;
    const chip = data.click?.applied ? h('span', { class: 'dash-click', title: 'You clicked this value; every answer linked to it is narrowed' },
      `🖱 ${data.click.label}: ${String(data.click.values?.[0] ?? '').replace(/ 00:00:00$/, '')}`,
      h('button', { class: 'btn ghost sm', 'aria-label': 'Remove this click filter', onclick: () => busy(page, () => reload({ ...data.selection })) }, '✕')) : null;
    const bar = filterBar(spec, data.selection, chosen => busy(page, () => reload(Object.keys(chosen).length ? { ...chosen, ...clickOf(data) } : {})));
    const top = h('div', { class: 'stack', style: 'gap:8px' },
      bar || chip ? h('div', { class: 'row wrap', style: 'gap:8px;align-items:center' }, bar ? h('div', { style: 'flex:1;min-width:0' }, bar) : null, chip) : null,
      h('div', { class: 'small dim' }, 'Tip: click a bar, slice, country or table row to filter the whole dashboard by it.'),
      (spec.pages || []).length > 1 ? pageTabs(spec, tab, p => { tab = p; show(); }) : null);
    current = renderReport(data, { page: tab, top, onPick });
    const q = `filters=${sel(full())}`;
    const pop = h('div', { class: 'pop hidden', style: 'min-width:260px' },
      h('button', { onclick: () => { toast('Preparing PDF…'); location.href = `/api/bi/reports/${id}/pdf?${q}`; } }, 'PDF - with the filters chosen'),
      h('button', { onclick: () => { location.href = `/api/bi/reports/${id}/pptx?${q}`; } }, 'PowerPoint (.pptx)'),
      h('button', { onclick: () => { location.href = `/api/bi/reports/${id}/export.xlsx?${q}`; } }, 'Excel - every table (.xlsx)'));
    pop.addEventListener('click', () => pop.classList.add('hidden'));
    const r = data.report;
    fill(page, h('div', { class: 'page-head', style: 'flex-wrap:wrap;row-gap:8px' }, h('a', { class: 'btn ghost', href: '#/reports' }, '← Reports'), h('span', { class: 'spacer' }),
      h('button', { class: 'btn', onclick: e => busy(e.target, () => reload(full())) }, '⟳ Refresh'),
      h('div', { class: 'menu' }, h('button', { class: 'btn', onclick: e => { e.stopPropagation(); pop.classList.toggle('hidden'); } }, '⬇ Export'), pop),
      h('button', { class: 'btn', onclick: e => busy(e.target, async () => { const c = await api('POST', `/api/bi/reports/${id}/duplicate`); toast('Copy created'); location.hash = `#/reports/${c.id}`; }) }, '⧉ Duplicate'),
      r.is_owner ? h('button', { class: 'btn', onclick: () => scheduleReport(id, def, show) }, def.scheduled ? '🕒 Scheduled' : '🕒 Schedule') : null,
      r.is_owner ? h('button', { class: 'btn', onclick: () => savedCopies(id, def) }, '🗂 Saved copies') : null,
      r.is_owner ? h('button', { class: 'btn', onclick: () => shareReport(id, def) }, '👥 Share') : null,
      r.is_owner ? h('button', { class: 'btn danger', onclick: () => deleteReport(id, r.title, 'dashboard').catch(fail) }, '🗑 Delete') : null,
      r.can_edit ? h('button', { class: 'btn primary', onclick: () => { current?.destroy(); editDashboard(root, { id, spec: { ...data.spec, filters: (data.spec.filters || []).filter(f => f.filter_id !== 'click') }, results: data.results }); }, title: 'Change, add, remove and rearrange the cards (drag and drop), pages and filters' }, '✎ Edit / rearrange') : null),
    h('div', { class: 'small dim', style: 'margin:-6px 0 10px' }, `📊 Dashboard · version ${r.version} · saved ${fmtTime(r.updated_at)}${r.owner ? ' · owner ' + r.owner : ''}`),
    current.el);
  }
  show();
}

// ---------------------------------------------------------------------------------------------------- the editor
/** The drag-and-drop editor. A saved dashboard ({id, spec, results}) or a new one ({spec, resultIds, notice}). */
export function editDashboard(root, { id = null, spec: start, results = {}, resultIds = [], notice = null }) {
  const page = h('div', { class: 'page dash-page' });
  fill(root, page);
  const spec = clone(start || { schema_version: '1.0', title: 'New dashboard', layout: 'dashboard', theme: 'ocean', pages: [{ page_id: 'overview', title: 'Overview' }], filters: [], sections: [] });
  // one section per page while editing: the tiles of a page in their order
  spec.sections = (spec.pages || []).map(p => ({ section_id: `p_${p.page_id}`, title: '', page: p.page_id,
    components: (spec.sections || []).filter(s => s.page === p.page_id).flatMap(s => s.components) }));
  const ids = new Set([...resultIds, ...Object.keys(results)]), stored = new Set(Object.keys(results)), added = new Set();
  let tab = spec.pages[0].page_id, payload = null, rendered = null, seq = 0, notes = notice ? [notice] : [];
  const secOf = p => spec.sections.find(s => s.page === p);
  const uid = () => { let x; do { x = `u${++seq}_${Date.now() % 100000}`; } while (spec.sections.some(s => s.components.some(c => c.component_id === x))); return x; };
  const canvas = h('div', {}), head = h('div', {}), msg = h('div', {});

  async function refresh() {
    const comps = spec.sections.flatMap(s => s.components);
    spec.source_result_ids = [...new Set(comps.map(c => c.data?.result_id).filter(Boolean))];
    if (!comps.length) { payload = null; return draw(); }
    try {
      payload = id ? await api('POST', `/api/bi/reports/${id}/preview`, { spec, result_ids: [...added] })
        : await api('POST', '/api/bi/preview', { spec, result_ids: [...ids].filter(r => spec.source_result_ids.includes(r)) });
    } catch (e) { fail(e); }
    draw();
  }

  function tools(c) {
    const where = () => { const s = spec.sections.find(x => x.components.some(y => y.component_id === c.component_id)); return [s, s.components.findIndex(y => y.component_id === c.component_id)]; };
    const handle = h('div', { class: 'dash-handle', role: 'button', tabindex: 0, draggable: 'true', title: 'Drag to move', 'aria-label': 'Move this tile' }, '⠿');
    handle.addEventListener('dragstart', e => { e.dataTransfer.setData('text/plain', 'tile:' + c.component_id); e.dataTransfer.effectAllowed = 'move';
      const cell = handle.closest('.bi-cell'); if (cell) { e.dataTransfer.setDragImage(cell, 20, 20); setTimeout(() => cell.classList.add('dragging')); } });
    handle.addEventListener('dragend', () => handle.closest('.bi-cell')?.classList.remove('dragging'));
    const width = select(c.type === 'kpi' ? WIDTHS : WIDTHS.slice(1), c.layout.column_span, v => { const [s, i] = where(); s.components[i].layout.column_span = Number(v); refresh(); }, { 'aria-label': 'Width', class: 'inline' });
    const asSel = c.data?.result_id ? select([['', 'Show as…'], ...VISUALS], '', v => v && busy(canvas, () => replaceAnswer(c, v)), { 'aria-label': 'Show as', class: 'inline' }) : null;
    const movePage = spec.pages.length > 1 ? select([['', 'Move to page…'], ...spec.pages.filter(p => p.page_id !== tab).map(p => [p.page_id, p.title])], '', v => {
      if (!v) return; const [s, i] = where(); const [comp] = s.components.splice(i, 1); secOf(v).components.push(comp); refresh(); }, { 'aria-label': 'Move to page', class: 'inline' }) : null;
    const remove = h('button', { class: 'btn ghost sm', title: 'Remove this tile', 'aria-label': 'Remove this tile', onclick: () => { const [s, i] = where(); s.components.splice(i, 1); refresh(); } }, '✕');
    return h('div', { class: 'dash-tools' }, handle, width, asSel, movePage, remove);
  }

  async function partsFor(rid, visual) {           // how AskData would show this answer (the server decides from its data)
    const d = await api('POST', '/api/bi/dashboard-draft', { result_ids: [rid], visuals: visual ? { [rid]: visual } : {} });
    const secs = d.spec?.sections || [];
    const main = secs.filter(s => s.page !== 'details').flatMap(s => s.components);
    return (main.length ? main : secs.flatMap(s => s.components)).map(c => ({ ...c, component_id: uid() }));
  }
  const placeAt = (s, target, after) => { const i = target ? s.components.findIndex(c => c.component_id === target) : -1; return i < 0 ? s.components.length : i + (after ? 1 : 0); };
  async function addAnswer(rid, before = null, after = false) {
    const parts = await partsFor(rid);
    if (!ids.has(rid)) { ids.add(rid); if (id && !stored.has(rid)) added.add(rid); }
    const s = secOf(tab);
    const at = placeAt(s, before, after) === s.components.length ? -1 : placeAt(s, before, after);
    s.components.splice(at < 0 ? s.components.length : at, 0, ...parts);
    await refresh();
  }
  async function replaceAnswer(c, visual) {
    const parts = await partsFor(c.data.result_id, visual);
    const s = spec.sections.find(x => x.components.some(y => y.component_id === c.component_id));
    const i = s.components.findIndex(y => y.component_id === c.component_id);
    s.components.splice(i, 1, ...parts.slice(0, visual === 'kpi' ? 4 : 1));
    await refresh();
  }
  function tidy(s) {        // KPI cards in one row (up to six), charts in pairs (one left over: full row), tables full width
    const kpis = s.components.filter(c => c.type === 'kpi'), tables = s.components.filter(c => c.type === 'table');
    const charts = s.components.filter(c => c.type !== 'kpi' && c.type !== 'table');
    const kspan = kpis.length <= 4 ? 3 : 2;
    kpis.forEach(c => { c.layout.column_span = kspan; });
    const halves = charts.filter(c => !['section_heading', 'text_insight', 'executive_summary', 'recommendations'].includes(c.type));
    halves.forEach((c, i) => { c.layout.column_span = halves.length % 2 && i === halves.length - 1 ? 12 : 6; });
    tables.forEach(c => { c.layout.column_span = 12; });
    s.components = [...kpis, ...charts, ...tables];
  }
  function onDrop(e, before, after = false) {
    e.preventDefault(); e.stopPropagation();
    const what = e.dataTransfer.getData('text/plain');
    if (what.startsWith('ans:')) return busy(canvas, () => addAnswer(what.slice(4), before, after));
    if (what.startsWith('tile:')) {
      const cid = what.slice(5);
      if (cid === before) return;
      const from = spec.sections.find(x => x.components.some(y => y.component_id === cid));
      const [comp] = from.components.splice(from.components.findIndex(y => y.component_id === cid), 1);
      const s = secOf(tab);
      s.components.splice(placeAt(s, before, after), 0, comp);
      refresh();
    }
  }

  function draw() {
    rendered?.destroy(); rendered = null;
    const title = h('input', { type: 'text', value: spec.title, 'aria-label': 'Dashboard title', class: 'dash-title-input', oninput: e => { spec.title = e.target.value; const t = canvas.querySelector('.bi-head h1'); if (t) t.textContent = spec.title; } });
    const addPage = h('button', { class: 'btn sm ghost', title: 'Add a page', onclick: () => {
      const n = spec.pages.length + 1, pid = `page_${Date.now() % 100000}`;
      spec.pages.push({ page_id: pid, title: `Page ${n}` }); spec.sections.push({ section_id: `p_${pid}`, title: '', page: pid, components: [] }); tab = pid; draw();
    } }, '＋ Page');
    const cur = spec.pages.find(p => p.page_id === tab);
    const pageTools = h('span', { class: 'row', style: 'gap:4px' },
      h('button', { class: 'btn sm ghost', title: 'Rename this page', onclick: () => { const t = prompt_('Page name', cur.title, v => { cur.title = v || cur.title; draw(); }); return t; } }, '✎ Rename'),
      spec.pages.length > 1 ? h('button', { class: 'btn sm ghost', title: 'Delete this page (its tiles move to the first page)', onclick: () => {
        const s = secOf(tab); const first = spec.pages.find(p => p.page_id !== tab);
        secOf(first.page_id).components.push(...s.components);
        spec.pages = spec.pages.filter(p => p.page_id !== tab); spec.sections = spec.sections.filter(x => x.page !== tab); tab = first.page_id; refresh();
      } }, '🗑 Page') : null);
    fill(head, h('div', { class: 'page-head', style: 'flex-wrap:wrap;row-gap:8px;align-items:center' }, title, h('span', { class: 'spacer' }),
      h('label', { class: 'small dim', style: 'display:flex;align-items:center;gap:6px;margin:0' }, 'Colours', select(THEMES, spec.theme || 'ocean', v => { spec.theme = v; refresh(); }, { class: 'inline' })),
      h('button', { class: 'btn', title: 'On this page: every KPI card in one row at the top (¼ width each, ⅙ from five cards on), then charts two per row, then tables full width', onclick: () => { tidy(secOf(tab)); refresh(); } }, '▦ Tidy layout'),
      h('button', { class: 'btn', onclick: () => editFilters(spec, payload, () => draw()) }, `⚙ Filters (${(spec.filters || []).length})`),
      h('button', { class: 'btn', onclick: () => id ? location.reload() : (location.hash = '#/reports') }, 'Cancel'),
      h('button', { class: 'btn primary', onclick: e => busy(e.target, save) }, 'Save')),
    pageTabs(spec, tab, p => { tab = p; draw(); }, [addPage, pageTools]));
    fill(msg, [...notes, ...(payload?.errors || []), ...(payload?.warnings || [])].length
      ? h('details', { class: 'banner warn small' }, h('summary', {}, 'Notes on this dashboard'), h('ul', {}, [...notes, ...(payload?.errors || []), ...(payload?.warnings || [])].map(n => h('li', {}, n)))) : null);
    const end = h('div', { class: 'dash-drop', role: 'region', 'aria-label': 'Drop here to add at the end' }, 'Drag an answer here to add it at the end. Drop on the left or right half of a tile to put it before or after that tile; drag a tile by ⠿ to move it.');
    end.addEventListener('dragover', e => { e.preventDefault(); end.classList.add('over'); });
    end.addEventListener('dragleave', () => end.classList.remove('over'));
    end.addEventListener('drop', e => { end.classList.remove('over'); onDrop(e, null); });
    if (payload?.spec?.sections?.length) {
      const shown = { ...payload, spec: { ...payload.spec, layout: 'dashboard', theme: spec.theme } };
      rendered = renderReport(shown, { page: tab, showWarnings: false, tileTools: tools, top: filterBar(spec, {}, () => toast('Filters work on the saved dashboard; here every figure is unfiltered.'), { editing: true }) });
      rendered.el.querySelectorAll('[data-component]').forEach(cell => {
        const right = e => { const b = cell.getBoundingClientRect(); return e.clientX > b.left + b.width / 2; };   // right half = after this tile
        const clear = () => cell.classList.remove('over-before', 'over-after');
        cell.addEventListener('dragover', e => { e.preventDefault(); clear(); cell.classList.add(right(e) ? 'over-after' : 'over-before'); });
        cell.addEventListener('dragleave', clear);
        cell.addEventListener('drop', e => { clear(); onDrop(e, cell.dataset.component, right(e)); });
      });
      fill(canvas, rendered.el, end);
    } else fill(canvas, h('div', { class: 'empty' }, 'This page is empty. Drag answers from the list on the left onto it.'), end);
  }

  async function save() {
    const out = { ...spec, sections: spec.sections.filter(s => s.components.length) };
    if (!out.sections.length) return toast('Add at least one answer first.', true);
    if (id) {
      await api('PUT', `/api/bi/reports/${id}`, { spec: out, result_ids: [...added], note: 'Edited the dashboard' });
      toast('Dashboard saved'); location.reload();
    } else {
      const r = await api('POST', '/api/bi/reports', { spec: out, result_ids: out.source_result_ids, note: 'Created a dashboard' });
      sessionStorage.removeItem(DRAFT_KEY); toast('Dashboard saved'); location.hash = `#/reports/${r.id}`;
    }
  }

  // the answers to drag: the person's own answered questions, narrowed by data model and chats
  const list = h('div', { class: 'dash-answers' });
  const q = h('input', { type: 'search', placeholder: 'Search your questions…', 'aria-label': 'Search your questions' });
  let all = [];
  const dm = dataModelFilter(() => paint());
  const chats = chatFilter(() => api('GET', chats.query()).then(r => { all = r.filter(x => x.status === 'success'); paint(); }).catch(fail));
  const paint = () => fill(list, all.filter(r => dm.matches(r) && chats.matches(r) && (!q.value || r.question.toLowerCase().includes(q.value.toLowerCase()))).slice(0, 200).map(r => {
    const item = h('div', { class: 'dash-answer', role: 'button', tabindex: 0, draggable: 'true', title: 'Drag onto the dashboard, or press Enter to add it to this page' },
      h('b', {}, r.question), h('div', { class: 'small dim' }, r.connection_name));
    item.addEventListener('dragstart', e => e.dataTransfer.setData('text/plain', `ans:r${r.id}`));
    item.addEventListener('keydown', e => { if (e.key === 'Enter') busy(canvas, () => addAnswer(`r${r.id}`)); });
    return item;
  }));
  q.addEventListener('input', paint);
  api('GET', '/api/chat/history').then(r => { all = r.filter(x => x.status === 'success'); paint(); }).catch(fail);

  fill(page, head, msg, h('div', { class: 'dash-editor' },
    h('aside', { class: 'dash-side card' }, h('h3', { style: 'margin-top:0' }, 'Your answers'), h('p', { class: 'small dim' }, 'Drag an answer onto the dashboard. Each becomes a KPI card, chart or table chosen from its data; change it with “Show as…”.'),
      dm.el, chats.el, q, list),
    h('div', { class: 'dash-canvas' }, canvas)));
  refresh();
}

function prompt_(label, value, done) {
  const input = h('input', { type: 'text', value, maxlength: 60 });
  modal(label, field(label, input), { actions: close => [h('button', { class: 'btn', onclick: close }, 'Cancel'),
    h('button', { class: 'btn primary', onclick: () => { done(input.value.trim()); close(); } }, 'OK')] });
}

// ---------------------------------------------------------------------------------------------------- filters: set up
function editFilters(spec, payload, done) {
  spec.filters = spec.filters || [];
  const sources = {};
  Object.values(payload?.results || {}).forEach(r => { const d = r.contract?.data_source; if (d && !d.combined) sources[d.source_id] = d.source_name; });
  const body = h('div', { class: 'stack' });
  let columns = null;
  const loadColumns = async () => { columns = columns || await api('GET', `/api/bi/columns?source_ids=${Object.keys(sources).join(',')}`); return columns; };
  const paint = () => fill(body,
    h('p', { class: 'small dim', style: 'margin:0' }, 'A filter narrows every answer of the data models it is linked to - and the tables that refer to the linked table (a filter on customers also narrows their invoices). People still see only what their own data access allows. Answers a filter is not linked to say “Not filtered by …”.'),
    spec.filters.length ? h('div', { class: 'card flush' }, spec.filters.map((f, i) => h('div', { class: 'item row' },
      h('div', { style: 'flex:1' }, h('b', {}, f.label), h('div', { class: 'small dim' }, `${KINDS.find(k => k[0] === f.kind)?.[1] || f.kind} · ${(f.links || []).map(l => `${sources[l.source_id] || 'data model ' + l.source_id}: ${l.table}.${l.column}`).join(' · ') || 'not linked yet'}`)),
      h('button', { class: 'btn sm', onclick: () => one(f, i) }, 'Edit'),
      h('button', { class: 'btn sm danger', onclick: () => { spec.filters.splice(i, 1); paint(); } }, 'Delete'))))
      : h('div', { class: 'empty small' }, 'No filters yet.'),
    h('div', { class: 'row' }, h('button', { class: 'btn', onclick: () => one({ filter_id: `f${Date.now() % 100000}`, label: '', kind: 'values', multi: true, links: [] }, -1) }, '＋ Add filter'),
      h('button', { class: 'btn', onclick: e => busy(e.target, async () => {
        const d = await api('POST', '/api/bi/dashboard-draft', { result_ids: spec.source_result_ids || [] });
        const have = new Set(spec.filters.map(f => f.label.toLowerCase()));
        const fresh = (d.spec?.filters || []).filter(f => !have.has(f.label.toLowerCase()));
        spec.filters.push(...fresh); toast(fresh.length ? `${fresh.length} filter(s) suggested` : 'No new filters to suggest'); paint();
      }) }, '✨ Suggest filters')));
  async function one(f, i) {
    const g = clone(f);
    const label = h('input', { type: 'text', value: g.label, maxlength: 40, placeholder: 'e.g. Region' });
    const kind = select(KINDS, g.kind, v => { g.kind = v; });
    const cols = await loadColumns().catch(fail);
    if (!cols) return;
    const linkRows = h('div', { class: 'stack', style: 'gap:6px' });
    const drawLinks = () => fill(linkRows, cols.map(m => {
      const mine = g.links.filter(l => l.source_id === m.source_id);
      const row = (l, j) => {
        const table = select([['', '— not linked —'], ...m.tables.map(t => [t.table, t.table])], l?.table || '', v => { setLink(m.source_id, j, v ? { source_id: m.source_id, table: v, column: '' } : null); drawLinks(); }, { 'aria-label': `Table in ${m.source_name}` });
        const t = m.tables.find(t => t.table === l?.table);
        const column = select([['', 'Column…'], ...(t?.columns || []).map(c => [c.name, `${c.name}${c.type ? ' (' + c.type.toLowerCase() + ')' : ''}`])], l?.column || '', v => { l.column = v; }, { 'aria-label': `Column in ${m.source_name}` });
        return h('div', { class: 'row wrap', style: 'gap:6px' }, table, l?.table ? column : null);
      };
      return h('div', {}, h('div', { class: 'small', style: 'font-weight:600' }, m.source_name),
        ...(mine.length ? mine : [null]).map((l, j) => row(l, j)),
        mine.length ? h('button', { class: 'btn sm ghost', onclick: () => { g.links.push({ source_id: m.source_id, table: '', column: '' }); drawLinks(); } }, '＋ another table of this data model') : null);
    }));
    const setLink = (sid, j, val) => {
      const idx = g.links.map((l, k) => [l, k]).filter(([l]) => l.source_id === sid).map(([, k]) => k);
      if (idx[j] !== undefined) { if (val) g.links[idx[j]] = val; else g.links.splice(idx[j], 1); } else if (val) g.links.push(val);
    };
    drawLinks();
    modal(i < 0 ? 'Add a filter' : 'Edit filter', h('div', { class: 'stack' }, field('Label', label), field('Kind', kind),
      h('div', {}, h('div', { class: 'small', style: 'font-weight:600;margin-bottom:4px' }, 'What it means in each data model'),
        h('div', { class: 'small dim', style: 'margin-bottom:6px' }, 'Pick the table and column. A Year or date filter can link several tables of one data model (e.g. invoice dates and credit-note dates).'), linkRows)), {
      wide: true, actions: close => [h('button', { class: 'btn', onclick: close }, 'Cancel'), h('button', { class: 'btn primary', onclick: () => {
        g.label = label.value.trim() || g.links[0]?.column || 'Filter';
        g.links = g.links.filter(l => l.table && l.column);
        if (i < 0) spec.filters.push(g); else spec.filters[i] = g;
        close(); paint();
      } }, 'OK')] });
  }
  paint();
  modal('Dashboard filters', body, { wide: true, onClose: done, actions: close => [h('button', { class: 'btn primary', onclick: close }, 'Done')] });
}

// ---------------------------------------------------------------------------------------------------- new dashboard
export async function newDashboard() {
  const [conns, models] = await Promise.all([api('GET', '/api/connections'), api('GET', '/api/models')]);
  const usable = conns.filter(c => c.db_type !== 'combined' && c.is_active !== false);
  const body = h('div', { class: 'stack' });
  const chosen = new Set();
  const goal = h('textarea', { rows: 3, placeholder: 'e.g. Product analysis and inventory turnover', maxlength: 600 });
  const title = h('input', { type: 'text', placeholder: 'optional - the AI proposes one', maxlength: 120 });
  const model = select(models.map(m => [m.id, m.name + (m.is_default ? ' (default)' : '')]), models.find(m => m.is_default)?.id || models[0]?.id);
  const theme = select(THEMES, 'ocean');
  const list = h('div', { class: 'card flush dash-models', style: 'max-height:24vh;overflow:auto' }, usable.map(c => check(c.name, false, on => on ? chosen.add(c.id) : chosen.delete(c.id))));
  let close;
  const describe = () => fill(body,
    h('p', { class: 'muted', style: 'margin:0' }, 'Say what you want to analyse. The AI proposes the questions the dashboard should answer - using the names, definitions and verified questions of the data models you choose, never your data. You check the list, then AskData answers each question and lays the dashboard out.'),
    field('What do you want to analyse?', goal), field('Data models to use', list),
    h('div', { class: 'grid2' }, field('Title', title), field('AI model', model)), field('Colours', theme),
    h('div', { class: 'row' }, h('button', { class: 'btn', onclick: () => { close(); handBuilt(theme.value); } }, '✋ Build it by hand instead'), h('span', { class: 'spacer' }),
      h('button', { class: 'btn primary', onclick: e => busy(e.target, propose) }, '✨ Propose questions')));
  async function propose() {
    if (!chosen.size) return toast('Choose at least one data model.', true);
    const out = await api('POST', '/api/bi/dashboard-plan', { goal: goal.value, connection_ids: [...chosen], model_id: Number(model.value) || null });
    if (!title.value) title.value = out.title;
    review(out);
  }
  function review(out) {
    const rows = out.items.map(it => ({ ...it, on: true }));
    const table = h('div', { class: 'card flush' });
    const names = Object.fromEntries(usable.map(c => [c.id, c.name]));
    const draw = () => fill(table, rows.map((it, i) => h('div', { class: 'item row dash-proposal' },
      h('input', { type: 'checkbox', checked: it.on, 'aria-label': 'Use this question', onchange: e => { it.on = e.target.checked; } }),
      h('div', { style: 'flex:1;min-width:0' }, h('input', { type: 'text', value: it.question, 'aria-label': 'Question', oninput: e => { it.question = e.target.value; it.verified = false; } }),
        h('div', { class: 'small dim' }, names[it.connection_id] || it.data_model, it.why ? ' · ' + it.why : '')),
      it.verified ? h('span', { class: 'badge good', title: 'A verified question: answered with its verified SQL' }, '✓ verified') : h('span', { class: 'badge warn', title: 'New: written by the AI and shown “not yet verified” until someone confirms it' }, 'new'),
      select(VISUALS, it.visual, v => { it.visual = v; }, { 'aria-label': 'Show as', class: 'inline' }),
      h('button', { class: 'btn ghost sm', 'aria-label': 'Remove', onclick: () => { rows.splice(i, 1); draw(); } }, '✕'))));
    draw();
    const extra = h('input', { type: 'text', placeholder: 'Add a question of your own…', maxlength: 300 });
    const where = select([...chosen].map(id => [id, names[id]]), [...chosen][0]);
    fill(body, out.problem ? h('div', { class: 'banner warn small' }, out.problem) : null,
      h('p', { class: 'muted', style: 'margin:0' }, `${rows.length} questions proposed. Untick, reword or add questions, choose how each is shown, then build. Verified questions are answered with their verified SQL; new ones by the AI, marked “Not yet verified”.`),
      table, h('div', { class: 'row wrap', style: 'gap:6px' }, h('div', { style: 'flex:1;min-width:220px' }, extra), where,
        h('button', { class: 'btn', onclick: () => { if (extra.value.trim()) { rows.push({ question: extra.value.trim(), connection_id: Number(where.value), visual: 'bar', verified: false, on: true, why: 'Added by you.' }); extra.value = ''; draw(); } } }, '＋ Add')),
      h('div', { class: 'row' }, h('button', { class: 'btn', onclick: describe }, '← Back'), h('span', { class: 'spacer' }),
        h('button', { class: 'btn primary', onclick: e => busy(e.target, async () => {
          const items = rows.filter(r => r.on && r.question.trim()).map(r => ({ question: r.question.trim(), connection_id: r.connection_id, visual: r.visual }));
          if (!items.length) return toast('Tick at least one question.', true);
          const d = await api('POST', '/api/bi/dashboard-build', { items, title: title.value || out.title, theme: theme.value, model_id: Number(model.value) || null });
          const notice = d.problems?.length ? `${d.problems.length} question(s) could not be answered and were left out: ${d.problems.map(p => '“' + p.question + '” (' + p.message + ')').join('; ')}` : null;
          sessionStorage.setItem(DRAFT_KEY, JSON.stringify({ spec: d.spec, resultIds: d.result_ids, notice }));
          close(); location.hash = '#/reports/new-dashboard';
        }) }, `Build the dashboard`)));
  }
  describe();
  close = modal('New dashboard', body, { wide: true, maximizable: true });
}

function handBuilt(theme) {
  sessionStorage.setItem(DRAFT_KEY, JSON.stringify({ spec: { schema_version: '1.0', title: 'New dashboard', layout: 'dashboard', theme,
    pages: [{ page_id: 'overview', title: 'Overview' }], filters: [], sections: [] }, resultIds: [] }));
  location.hash = '#/reports/new-dashboard';
}

/** #/reports/new-dashboard: the editor on the draft that "New dashboard" left in this browser tab. */
export function newDashboardPage(root) {
  let draft = null;
  try { draft = JSON.parse(sessionStorage.getItem(DRAFT_KEY) || 'null'); } catch { /* storage may be off */ }
  if (!draft) { location.hash = '#/reports'; return; }
  editDashboard(root, { spec: draft.spec, resultIds: draft.resultIds || [], notice: draft.notice });
}
