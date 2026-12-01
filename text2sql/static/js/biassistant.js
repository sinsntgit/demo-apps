// AI Powered BI Assistant (step 2): pick answered questions, generate a report with the AI, preview it.
// Every figure is computed on the server; the preview shows what the checks removed and what the AI was given.
import { h, fill, api, busy, fail, toast, modal, field, select, fmtTime, state } from './core.js';
import { renderReport } from './bireport.js';
import { dataModelFilter, chatFilter } from './reports.js';

export const BI_TITLE = 'AI Powered BI Assistant';

export async function openAssistant(preselected = []) {
  const [hist, opts, models] = await Promise.all([api('GET', '/api/chat/history'), api('GET', '/api/bi/options'), api('GET', '/api/models')]);
  let ok = hist.filter(r => r.status === 'success');
  const picked = new Set(preselected.map(String));
  const list = h('div', { class: 'bi-pick' });
  const q = h('input', { type: 'search', placeholder: 'Filter your answered questions…' });
  const count = h('span', { class: 'small dim' });
  const dmFilter = dataModelFilter(() => draw());
  const chatsF = chatFilter(() => api('GET', chatsF.query()).then(all => { ok = all.filter(r => r.status === 'success'); draw(); }).catch(fail));
  const draw = () => {
    const f = q.value.trim().toLowerCase();
    const rows = ok.filter(r => dmFilter.matches(r) && chatsF.matches(r) && (!f || r.question.toLowerCase().includes(f) || (r.connection_name || '').toLowerCase().includes(f))).slice(0, 150);
    fill(list, rows.length ? rows.map(r => h('label', { class: 'bi-pick-row' },
      h('input', { type: 'checkbox', checked: picked.has(String(r.id)), onchange: e => { e.target.checked ? picked.add(String(r.id)) : picked.delete(String(r.id)); count.textContent = `${picked.size} selected`; } }),
      h('span', { class: 'bi-pick-q' }, r.question), h('span', { class: 'small dim' }, `${r.connection_name} · ${r.row_count} rows · ${fmtTime(r.created_at)}`)))
      : h('div', { class: 'empty small' }, ok.length ? 'No answered question matches.' : 'Ask some questions on the Ask page first; answered questions appear here.'));
    count.textContent = `${picked.size} selected`;
  };
  q.addEventListener('input', draw);
  draw();
  const title = h('input', { type: 'text', placeholder: 'e.g. Sales, Profitability and Receivables Review' });
  const audience = select([['', 'Choose…'], ...opts.audiences.map(a => [a, a])], '');
  const template = select(opts.templates.map(t => [t.key, t.key ? t.label : 'No template']), '');
  const model = select(models.map(m => [m.id, m.name + (m.is_default ? ' (default)' : '')]), models.find(m => m.is_default)?.id || models[0]?.id);
  const industry = select([['', 'From the data model'], ...(opts.industries || []).map(i => [i.key, i.name])], '');
  const layout = select([['executive', 'Executive review — grouped by topic, 3–5 pages, detail in an appendix'], ['standard', 'One part per answer — every answer in full']], 'executive');
  template.addEventListener('change', () => { if (template.value === 'cfo_review') layout.value = 'executive'; });
  const sees = opts.ai_sees_totals
    ? 'The AI sees each question, its column names and meanings, row counts and small totals computed here (totals, first and last period, top 5 of each breakdown) — never individual rows. An administrator switched totals on.'
    : 'The AI sees only each question, its column names and meanings and row counts — no figures. Every number in the report is computed here, from your data, with your access.';
  modal(BI_TITLE, h('div', { class: 'stack' },
    h('p', { class: 'muted', style: 'margin:0' }, 'Pick two or more answered questions. The assistant groups them into a management report with KPI cards, charts, tables and observations; every figure is checked against your data.'),
    h('div', { class: 'row wrap', style: 'gap:8px;align-items:flex-end' }, dmFilter.el, chatsF.el, h('div', { style: 'flex:1;min-width:220px' }, q), count), list,
    h('div', { class: 'grid2' }, field('Report title', title, 'optional — the assistant proposes one'), field('Audience', audience)),
    h('div', { class: 'grid2' }, field('Template', template, 'a starting point; only what your answers support is used'), field('AI model', model)),
    h('div', { class: 'grid2' }, field('Layout', layout, 'the executive review puts each answer where a reader of that industry looks for it, once, and moves full tables to an appendix'),
      field('Industry', industry, 'the sections of an executive review; by default the data model’s industry')),
    h('div', { class: 'banner info small' }, '🔒 ', sees)), {
    wide: true, maximizable: true, actions: close => [h('button', { class: 'btn', onclick: close }, 'Cancel'),
      h('button', { class: 'btn primary', onclick: e => busy(e.target, async () => {
        if (!picked.size) return toast('Select at least one answered question.', true);
        const out = await api('POST', '/api/bi/generate', { result_ids: [...picked].map(id => 'r' + id), title: title.value, audience: audience.value,
          template: template.value, model_id: Number(model.value) || null, layout: layout.value, industry: industry.value });
        close(); showPreview(out);
      }) }, '✨ Generate report')] });
}

export function showPreview(out) {
  if (!out.spec || !out.spec.sections) return toast('The assistant could not produce a report from these answers.', true);
  const report = renderReport(out, { showWarnings: false });
  const g = out.generation || {};
  const removed = out.errors || [];
  const notes = out.warnings || [];
  const about = h('details', { class: 'bi-about' }, h('summary', {}, 'About this report'),
    h('div', { class: 'small stack', style: 'gap:4px;margin-top:6px' },
      h('div', {}, h('b', {}, 'Written by: '), `${g.model} · ${g.calls} AI calls · ${(g.ms / 1000).toFixed(1)} s · ${g.input_tokens + g.output_tokens} tokens · $${(g.cost || 0).toFixed(4)} · instructions ${g.prompt_version}`),
      h('div', {}, h('b', {}, 'What the AI saw: '), g.mode === 'with totals' ? 'questions, column names and meanings, row counts and small computed totals — never rows.'
        : 'questions, column names and meanings and row counts — no figures.'),
      h('div', {}, h('b', {}, 'Figures: '), 'every number is computed on the server from your data, re-run just now with your access. Statements are marked as computed from the data or written by the AI.'),
      g.ai_saw ? h('details', {}, h('summary', {}, 'Exactly what was sent to the AI'), h('pre', { class: 'sql', style: 'max-height:320px' }, JSON.stringify(g.ai_saw, null, 2))) : null));
  const checks = removed.length || notes.length ? h('details', { class: 'banner warn' }, h('summary', {}, `Checks: ${removed.length} part${removed.length === 1 ? '' : 's'} removed, ${notes.length} note${notes.length === 1 ? '' : 's'}`),
    removed.length ? [h('b', { class: 'small' }, 'Removed'), h('ul', { class: 'small' }, removed.map(e => h('li', {}, e)))] : null,
    notes.length ? [h('b', { class: 'small' }, 'Notes'), h('ul', { class: 'small' }, notes.map(w => h('li', {}, w)))] : null) : null;
  modal(`${BI_TITLE} — preview`, h('div', { class: 'stack' }, h('div', { class: 'banner info small' },
    'Preview. Save it to keep it as a report: it then re-runs with the latest data for whoever opens it, and you can edit, version and share it.'), checks, about, report.el), {
    wide: true, maximizable: true, onClose: () => report.destroy(),
    actions: close => [h('button', { class: 'btn', onclick: close }, 'Discard'),
      h('button', { class: 'btn primary', onclick: e => busy(e.target, async () => {
        const saved = await api('POST', '/api/bi/reports', { spec: out.spec, result_ids: Object.keys(out.results) });
        close(); toast('Report saved'); location.hash = `#/reports/${saved.id}`;
      }) }, '💾 Save report')] });
}
