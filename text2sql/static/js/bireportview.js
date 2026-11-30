// A saved report of the AI based Business Intelligence Assistant: view (re-run for whoever opens it), print preview,
// versions, duplicate, share, and the editor. The editor changes a working copy of the specification; the server checks it
// again on Preview and on Save (every save is a new version), so the browser can never save something the checks would refuse.
import { h, fill, api, busy, fail, toast, modal, field, select, fmtTime, confirmDialog } from './core.js';
import { renderReport } from './bireport.js';
import { shareReport, scheduleReport, savedCopies } from './reports.js';
import { BI_TITLE } from './biassistant.js';

const TYPE = { kpi: 'KPI card', line_chart: 'Line chart', bar_chart: 'Bar chart', stacked_bar_chart: 'Stacked bar chart', donut_chart: 'Donut chart',
  table: 'Table', text_insight: 'Insight', executive_summary: 'Summary', recommendations: 'Recommendations', section_heading: 'Heading', filter_bar: 'Period bar' };

/** Chart types a component can change to, given its data (the server checks again; this only offers sensible ones). */
export function alternatives(c, contract) {
  const meta = n => contract?.columns.find(m => m.name === n) || {};
  const d = c.data || {};
  const out = [];
  if (c.type === 'line_chart') out.push(['bar_chart', { x_column: d.x_column, series: d.series, orientation: 'vertical', sort: 'none' }]);
  if (c.type === 'bar_chart') {
    if (meta(d.x_column).semantic_type === 'time') out.push(['line_chart', { x_column: d.x_column, series: d.series }]);
    const v = meta(d.series?.[0]?.column);
    if (d.series?.length === 1 && v.additive && meta(d.x_column).distinct <= 8 && !contract.truncated) out.push(['donut_chart', { category_column: d.x_column, value_column: d.series[0].column }]);
  }
  if (c.type === 'donut_chart') out.push(['bar_chart', { x_column: d.category_column, series: [{ column: d.value_column, label: '' }], orientation: 'horizontal', sort: 'desc' }]);
  if (c.type === 'stacked_bar_chart') out.push(['bar_chart', { x_column: d.x_column, series: [{ column: d.value_column, label: '' }], orientation: 'vertical', sort: 'none' }]);
  if (c.type.endsWith('_chart')) {
    const cols = [...new Set([d.x_column, d.category_column, d.split_column, d.value_column, ...(d.series || []).map(s => s.column)].filter(Boolean))];
    out.push(['table', { columns: cols }]);
  }
  return out;
}

export async function biReportView(root, id, def) {
  const page = h('div', { class: 'page' });
  fill(root, page);
  let data, current = null, printMode = false, lastRefresh = null;
  const load = async () => { data = await api('GET', `/api/bi/reports/${id}`); };
  try { await load(); } catch (e) { return fill(page, h('div', { class: 'banner bad' }, e.message), h('p', {}, h('a', { href: '#/reports' }, '← All reports'))); }
  const cleanup = () => { current?.destroy(); current = null; };

  function view() {
    cleanup();
    const r = data.report;
    const refresh = h('button', { class: 'btn', onclick: () => busy(refresh, async () => {
      data = await api('POST', `/api/bi/reports/${id}/refresh`); lastRefresh = data.status; view();
      toast(data.status === 'ok' ? 'Refreshed with the latest data' : 'Refreshed — see the notes at the top', data.status !== 'ok');
    }) }, '⟳ Refresh');
    const hasAppendix = (data.spec?.sections || []).some(s => s.role === 'appendix');
    const exportMenu = h('div', { class: 'menu' });
    const pop = h('div', { class: 'pop hidden', style: 'min-width:290px' },
      h('button', { onclick: () => { toast('Preparing PDF…'); location.href = `/api/bi/reports/${id}/pdf`; } }, hasAppendix ? 'PDF — the report (made on the server)' : 'PDF (made on the server)'),
      hasAppendix ? h('button', { onclick: () => { toast('Preparing PDF…'); location.href = `/api/bi/reports/${id}/pdf?appendix=true`; } }, 'PDF — with the appendix') : null,
      h('button', { onclick: () => deckPreview(id, hasAppendix) }, 'PowerPoint (.pptx)…'),
      h('button', { onclick: () => { location.href = `/api/bi/reports/${id}/export.xlsx`; } }, 'Excel — every table (.xlsx)'),
      ...Object.entries(data.results).map(([rid, x]) => h('button', { onclick: () => { location.href = `/api/bi/reports/${id}/export.csv?result=${encodeURIComponent(rid)}`; } },
        `CSV — ${(x.contract?.question || rid).slice(0, 48)}`)));
    pop.addEventListener('click', () => pop.classList.add('hidden'));
    exportMenu.append(h('button', { class: 'btn', onclick: e => { e.stopPropagation(); pop.classList.toggle('hidden'); } }, '⬇ Export'), pop);
    const status = lastRefresh ? h('div', { class: 'banner small ' + (data.status === 'ok' ? 'good' : data.status === 'changed' ? 'warn' : 'bad') },
      data.status === 'ok' ? `Refreshed ${fmtTime(data.refreshed_at)}: every answer ran and no columns changed.`
        : data.status === 'changed' ? `Refreshed ${fmtTime(data.refreshed_at)}: ${data.changes.length} answer(s) changed at the source. The saved layout was not changed; parts that no longer fit are left out and listed below.`
        : `Refreshed ${fmtTime(data.refreshed_at)}: ${data.problems.length} answer(s) could not be run${data.changes.length ? `, ${data.changes.length} changed at the source` : ''}. Their parts are left out; the saved layout was not changed.`,
      ' ', h('a', { href: '#', onclick: e => { e.preventDefault(); history_(); } }, 'Refresh history')) : null;
    const printBtn = h('button', { class: 'btn' + (printMode ? ' active' : ''), onclick: () => { printMode = !printMode; view(); } }, printMode ? '🖥 Screen view' : '🖨 Print preview');
    current = renderReport(data, { openAppendix: printMode });
    const sheet = h('div', { class: printMode ? 'bi-print-sheet' : '' }, current.el);
    fill(page, h('div', { class: 'page-head', style: 'flex-wrap:wrap;row-gap:8px' }, h('a', { class: 'btn ghost', href: '#/reports' }, '← Reports'), h('span', { class: 'spacer' }),
      refresh, h('button', { class: 'btn', onclick: history_ }, '📜 Refresh history'), exportMenu, printBtn, printMode ? h('button', { class: 'btn', onclick: () => window.print() }, 'Print / save as PDF') : null,
      h('button', { class: 'btn', onclick: versions }, '🕘 Versions'),
      h('button', { class: 'btn', onclick: e => busy(e.target, async () => { const c = await api('POST', `/api/bi/reports/${id}/duplicate`); toast('Copy created'); location.hash = `#/reports/${c.id}`; }) }, '⧉ Duplicate'),
      r.is_owner ? h('button', { class: 'btn', onclick: () => scheduleReport(id, def, view) }, def.scheduled ? '🕒 Scheduled' : '🕒 Schedule') : null,
      r.is_owner ? h('button', { class: 'btn', onclick: () => savedCopies(id, def) }, '🗂 Saved copies') : null,
      r.is_owner ? h('button', { class: 'btn', onclick: () => shareReport(id, def) }, '👥 Share') : null,
      r.can_edit ? h('button', { class: 'btn primary', onclick: edit }, '✎ Edit') : null),
    h('div', { class: 'small dim', style: 'margin:-6px 0 10px' }, `✨ ${BI_TITLE} · version ${r.version} · saved ${fmtTime(r.updated_at)}${r.owner ? ' · owner ' + r.owner : ''}`),
    status, sheet);
  }

  async function history_() {
    const list = await api('GET', `/api/bi/reports/${id}/refreshes`).catch(fail);
    if (!list) return;
    const badge = { ok: ['good', 'ok'], changed: ['warn', 'columns changed'], partial: ['bad', 'some answers failed'], failed: ['bad', 'failed'] };
    modal('Refresh history', list.length ? h('div', { class: 'card flush' }, list.map(x => {
      const d = x.details || {};
      const [cls, label] = badge[x.status] || ['', x.status];
      return h('div', { class: 'item' },
        h('div', { class: 'row' }, h('b', {}, fmtTime(x.at)), h('span', { class: 'badge ' + cls }, label), h('span', { class: 'small dim' }, `${x.by} · ${d.answers ?? '?'} answer(s)`)),
        (d.failed || []).length ? h('ul', { class: 'small' }, d.failed.map(f => h('li', {}, `Could not run “${f.question}”: ${f.message}`))) : null,
        (d.changed || []).length ? h('ul', { class: 'small' }, d.changed.map(c => h('li', {}, `“${c.question}” changed: ` +
          [c.gone.length ? `${c.gone.join(', ')} no longer returned` : '', c.new.length ? `new ${c.new.join(', ')}` : '', c.changed_type.length ? `type ${c.changed_type.join(', ')}` : ''].filter(Boolean).join('; ')))) : null);
    })) : h('div', { class: 'empty small' }, 'No refreshes yet. ⟳ Refresh re-runs every answer and records what failed or changed.'), { wide: true });
  }

  async function versions() {
    const list = await api('GET', `/api/bi/reports/${id}/versions`).catch(fail);
    if (!list) return;
    modal('Versions', h('div', { class: 'card flush' }, list.map(v => h('div', { class: 'item row' },
      h('div', { style: 'flex:1' }, h('b', {}, `Version ${v.version}`), v.current ? h('span', { class: 'badge good', style: 'margin-left:6px' }, 'current') : null,
        h('div', { class: 'small dim' }, `${fmtTime(v.at)} · ${v.by}${v.note ? ' · ' + v.note : ''}`)),
      !v.current && data.report.can_edit ? h('button', { class: 'btn sm', onclick: e => busy(e.target, async () => {
        if (!await confirmDialog(`Restore version ${v.version}?`, 'It becomes a new version; nothing is deleted.', 'Restore')) return;
        data = await api('POST', `/api/bi/reports/${id}/versions/${v.version}/restore`); toast(`Version ${v.version} restored`);
        document.querySelector('.overlay')?.remove(); view();
      }) }, 'Restore') : null))), { wide: true });
  }

  // ---------------------------------------------------------------- the editor
  function edit() {
    cleanup();
    let spec = JSON.parse(JSON.stringify(data.spec));
    let results = data.results;
    const contractOf = c => results[c.data?.result_id]?.contract;
    const preview = h('div', {});
    const notes = h('div', {});
    const list = h('div', { class: 'stack', style: 'gap:14px' });
    const move = (arr, i, d) => { const j = i + d; if (j < 0 || j >= arr.length) return; [arr[i], arr[j]] = [arr[j], arr[i]]; };
    const reorder = s => s.components.forEach((c, i) => { c.layout = { ...c.layout, order: i }; });

    async function showPreview() {
      const out = await api('POST', `/api/bi/reports/${id}/preview`, { spec });
      results = out.results;
      fill(notes, out.errors.length ? h('div', { class: 'banner bad small' }, h('b', {}, 'These parts would be removed when saving: '), h('ul', {}, out.errors.map(e => h('li', {}, e)))) : null);
      current?.destroy();
      current = renderReport(out, { showWarnings: false });
      fill(preview, current.el);
    }

    function componentRow(s, c, i) {
      const k = contractOf(c);
      const title = h('input', { type: 'text', value: c.title || '', placeholder: TYPE[c.type], 'aria-label': `Title of ${c.component_id}`, oninput: e => { c.title = e.target.value; } });
      const span = select([[3, '¼'], [4, '⅓'], [6, '½'], [8, '⅔'], [12, 'Full']], c.layout.column_span, v => { c.layout = { ...c.layout, column_span: Number(v) }; }, { 'aria-label': 'Width', class: 'inline' });
      const alts = alternatives(c, k);
      const typeSel = alts.length ? select([[c.type, TYPE[c.type]], ...alts.map(([t]) => [t, TYPE[t]])], c.type, v => {
        const alt = alts.find(([t]) => t === v);
        if (alt) { c.type = alt[0]; c.data = { result_id: c.data.result_id, ...alt[1] }; drawList(); }
      }, { 'aria-label': 'Chart type', class: 'inline' }) : h('span', { class: 'badge' }, TYPE[c.type]);
      const measures = (k?.columns || []).filter(m => ['currency', 'percentage', 'quantity', 'number'].includes(m.semantic_type));
      const styles = [['', 'Automatic'], ['plain', 'Plain'], ['compact', 'Compact'], ...(measures.some(m => m.semantic_type === 'currency') ? [['currency', 'Currency']] : []),
        ...(measures.some(m => m.semantic_type === 'percentage') ? [['percent', 'Percent']] : [])];
      const fmt = c.data && c.type !== 'filter_bar' ? [select(styles, c.format?.number_style || '', v => { c.format = { ...c.format }; if (v) c.format.number_style = v; else delete c.format.number_style; }, { 'aria-label': 'Number format', class: 'inline' }),
        select([['', 'Decimals: auto'], [0, '0 decimals'], [1, '1'], [2, '2'], [3, '3'], [4, '4']], c.format?.decimals ?? '', v => { c.format = { ...c.format }; if (v === '') delete c.format.decimals; else c.format.decimals = Number(v); }, { 'aria-label': 'Decimals', class: 'inline' })] : null;
      // figures written by the server from the data can be removed, not reworded; AI or edited statements can be rewritten (then marked edited)
      const items = c.items ? h('div', { class: 'stack', style: 'gap:6px;margin-top:6px' }, c.items.map((it, j) => h('div', { class: 'row top' },
        h('span', { class: 'badge' }, it.kind),
        it.source === 'computed' ? h('div', { style: 'flex:1', class: 'small' }, h('span', { class: 'badge', title: 'Computed from the data each time the report opens' }, '∑ from the data'), ' ', it.text)
          : h('textarea', { style: 'min-height:44px;flex:1', 'aria-label': 'Statement', oninput: e => { it.text = e.target.value; it.source = 'user'; } }, it.text),
        it.source === 'computed' ? null : h('button', { class: 'btn sm ghost', title: 'Remove this statement', onclick: () => { c.items.splice(j, 1); drawList(); } }, '✕')))) : null;
      const computedNote = c.component_id.startsWith('computed_') ? h('div', { class: 'small dim' }, 'Recalculated from the data every time the report opens. Remove the whole block with ✕ if you do not want it.') : null;
      const text = c.type === 'section_heading' ? h('textarea', { style: 'min-height:44px', 'aria-label': 'Heading text', oninput: e => { c.text = e.target.value; } }, c.text || '') : null;
      return h('div', { class: 'bi-edit-comp' }, h('div', { class: 'row wrap' },
        h('b', { class: 'small', style: 'min-width:110px' }, TYPE[c.type]), title, typeSel, span, fmt,
        h('span', { class: 'spacer' }),
        h('button', { class: 'btn sm ghost', title: 'Move up', 'aria-label': 'Move up', onclick: () => { move(s.components, i, -1); reorder(s); drawList(); } }, '↑'),
        h('button', { class: 'btn sm ghost', title: 'Move down', 'aria-label': 'Move down', onclick: () => { move(s.components, i, 1); reorder(s); drawList(); } }, '↓'),
        h('button', { class: 'btn sm ghost danger', title: 'Remove', 'aria-label': 'Remove', onclick: () => { s.components.splice(i, 1); reorder(s); drawList(); } }, '✕')),
        k ? h('div', { class: 'small dim' }, 'From “', k.question, '”') : null, computedNote, text, items);
    }

    function drawList() {
      fill(list, spec.sections.map((s, si) => h('div', { class: 'card stack', style: 'gap:8px' },
        h('div', { class: 'row wrap' }, h('input', { type: 'text', value: s.title || '', placeholder: 'Section title', 'aria-label': 'Section title', style: 'font-weight:600;flex:1', oninput: e => { s.title = e.target.value; } }),
          s.section_id.startsWith('computed_') ? null : h('button', { class: 'btn sm', title: 'Ask the AI for a new version of this section', onclick: e => busy(e.target, async () => {
            const out = await api('POST', `/api/bi/reports/${id}/regenerate-section`, { section_id: s.section_id, spec });
            spec.sections[si] = out.section; drawList(); await showPreview();
            toast(out.errors.length || out.warnings.length ? `New section — ${out.errors.length + out.warnings.length} note(s) from the checks` : 'New section ready — review it, then save');
          }) }, '✨ Regenerate'),
          h('button', { class: 'btn sm ghost', 'aria-label': 'Move section up', onclick: () => { move(spec.sections, si, -1); drawList(); } }, '↑'),
          h('button', { class: 'btn sm ghost', 'aria-label': 'Move section down', onclick: () => { move(spec.sections, si, 1); drawList(); } }, '↓'),
          h('button', { class: 'btn sm ghost danger', 'aria-label': 'Remove section', onclick: () => { spec.sections.splice(si, 1); drawList(); } }, '✕')),
        s.components.length ? s.components.map((c, i) => componentRow(s, c, i)) : h('div', { class: 'small dim' }, 'Empty section — it is left out when saved.'))));
    }

    const title = h('input', { type: 'text', value: spec.title, 'aria-label': 'Report title', oninput: e => { spec.title = e.target.value; } });
    const desc = h('input', { type: 'text', value: spec.description || '', 'aria-label': 'Description', oninput: e => { spec.description = e.target.value; } });
    const audience = h('input', { type: 'text', value: spec.audience || '', 'aria-label': 'Audience', oninput: e => { spec.audience = e.target.value; } });
    const note = h('input', { type: 'text', placeholder: 'What changed (optional, shown in Versions)' });
    const save = h('button', { class: 'btn primary', onclick: () => busy(save, async () => {
      data = await api('PUT', `/api/bi/reports/${id}`, { spec, note: note.value });
      toast(`Saved as version ${data.report.version}`); view();
    }) }, 'Save as new version');
    drawList();
    fill(page, h('div', { class: 'page-head' }, h('h1', {}, 'Edit report'), h('span', { class: 'spacer' }),
      h('button', { class: 'btn', onclick: view }, 'Cancel'), h('button', { class: 'btn', onclick: e => busy(e.target, showPreview) }, '👁 Preview changes'), save),
    h('div', { class: 'bi-editor' },
      h('div', { class: 'stack' }, h('div', { class: 'card stack' }, field('Title', title), h('div', { class: 'grid2' }, field('Description', desc), field('Audience', audience)), field('Version note', note)),
        h('p', { class: 'small muted', style: 'margin:0' }, 'Chart types offer only what the data supports. Statements you edit are marked as edited. Every change is checked again by the server when you preview or save.'),
        list),
      h('div', { class: 'stack' }, h('h3', { style: 'margin:0' }, 'Preview'), notes, preview)));
    showPreview().catch(fail);
  }

  view();
}

// PowerPoint: show the slides before downloading - exactly the deck that will be made, with or without the appendix.
async function deckPreview(id, hasAppendix) {
  const list = h('div', {}, h('span', { class: 'spinner' }));
  const withApp = h('input', { type: 'checkbox' });
  const draw = async () => {
    fill(list, h('span', { class: 'spinner' }));
    try {
      const o = await api('GET', `/api/bi/reports/${id}/pptx?outline=true&appendix=${withApp.checked}`);
      fill(list, h('div', { class: 'small dim', style: 'margin-bottom:6px' }, `${o.slides.length} slides`),
        h('ol', { class: 'deck-outline' }, o.slides.map(sl => h('li', {}, h('b', {}, sl.title), sl.subtitle ? h('span', { class: 'small dim' }, ' — ' + sl.subtitle) : null))));
    } catch (ex) { fail(ex); fill(list, 'Could not prepare the preview.'); }
  };
  withApp.addEventListener('change', draw);
  modal('PowerPoint — the slides', h('div', { class: 'stack' },
    hasAppendix ? h('label', { class: 'check' }, withApp, ' Include the appendix (supporting tables, one slide each)') : null, list), {
    actions: close => [h('button', { class: 'btn', onclick: close }, 'Cancel'),
      h('button', { class: 'btn primary', onclick: () => { toast('Preparing PowerPoint…'); location.href = `/api/bi/reports/${id}/pptx?appendix=${withApp.checked}`; close(); } }, '⬇ Download')] });
  draw();
}
