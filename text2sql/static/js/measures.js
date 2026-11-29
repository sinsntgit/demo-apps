// Training → Measures: a data model's governed business measures (KPI definitions). A change takes effect only once approved;
// until then the approved version stays in force. Every save, approval and retirement is kept as a version.
import { h, fill, api, busy, fail, toast, modal, field, select, fmtTime, confirmDialog } from './core.js';

const UNIT = { currency: 'Amount (currency)', percentage: 'Percentage', quantity: 'Quantity', number: 'Number', days: 'Days' };

export async function measuresTab(el, connId) {
  let data;
  const draw = async () => {
    data = await api('GET', `/api/measures/${connId}`).catch(e => { fail(e); return null; });
    if (!data) return;
    const status = m => m.status === 'retired' ? h('span', { class: 'badge' }, 'retired')
      : m.status === 'approved' ? h('span', { class: 'badge good' }, `approved v${m.version}`)
      : m.pending_changes ? [h('span', { class: 'badge good' }, `v${m.approved_version} in force`), ' ', h('span', { class: 'badge warn' }, `v${m.version} waiting for approval`)]
      : h('span', { class: 'badge warn' }, 'draft — not used until approved');
    fill(el, h('div', { class: 'stack' },
      h('div', { class: 'row wrap' }, h('p', { class: 'small dim', style: 'margin:0;flex:1;min-width:260px' },
        'The agreed definitions of this data model’s KPIs. Approved definitions are given to the AI with every question, decide how report figures may be added up, ' +
        'and are shown next to the figures that use them. Open business decisions are shown with the measure until someone decides them.' +
        (data.four_eyes ? ' A different steward or administrator must approve each change.' : '')),
        h('button', { class: 'btn primary', onclick: () => edit(null) }, '＋ Add measure')),
      data.measures.length ? h('div', { class: 'tbl-wrap' }, h('table', { class: 'tbl' },
        h('thead', {}, h('tr', {}, ['Measure', 'Formula', 'Adding up', 'Status', 'Open decisions', ''].map(t => h('th', {}, t)))),
        h('tbody', {}, data.measures.map(m => h('tr', {},
          h('td', {}, h('b', {}, m.name), h('div', { class: 'small dim' }, m.key + ' · ' + (UNIT[m.unit] || m.unit))),
          h('td', { class: 'small', style: 'max-width:420px' }, m.formula),
          h('td', { class: 'small' }, m.aggregation.replace('_', '-')),
          h('td', {}, status(m), m.approved_by ? h('div', { class: 'small dim' }, `approved by ${m.approved_by}`) : null),
          h('td', { class: 'small' }, (m.assumptions || []).filter(a => a.status !== 'decided').length || '–'),
          h('td', { class: 'right nowrap' },
            m.status !== 'retired' ? h('button', { class: 'btn sm', onclick: () => edit(m) }, 'Edit') : null,
            m.status === 'draft' ? h('button', { class: 'btn sm primary', onclick: e => approve(e.target, m) }, '✔ Approve') : null,
            h('button', { class: 'btn sm', onclick: () => versions(m) }, 'Versions'),
            m.status === 'retired' ? h('button', { class: 'btn sm', onclick: e => busy(e.target, async () => { await api('POST', `/api/measures/item/${m.id}/restore`); toast('Restored'); draw(); }) }, 'Restore')
              : h('button', { class: 'btn sm danger', onclick: async () => { if (await confirmDialog(`Retire “${m.name}”?`, 'It is no longer given to the AI or shown with figures. It can be restored.', 'Retire')) { await api('POST', `/api/measures/item/${m.id}/retire`, {}).catch(fail); draw(); } } }, 'Retire')))))))
        : h('div', { class: 'empty' }, 'No measures yet. Add the KPIs people ask about, such as net sales or gross margin, with their exact formula.')));
  };

  async function approve(btn, m) {
    if (!await confirmDialog(`Approve “${m.name}” v${m.version}?`, 'From now on the AI, reports and answers use this definition.', 'Approve', false)) return;
    busy(btn, async () => { await api('POST', `/api/measures/item/${m.id}/approve`, {}); toast('Approved'); draw(); });
  }

  function edit(m) {
    const v = m || { key: '', name: '', description: '', formula: '', sql_expression: '', columns: [], source_fields: [], grain: '', aggregation: 'additive', unit: 'currency', date_basis: '', exclusions: '', assumptions: [], owner: '' };
    const inp = (val, ph) => h('input', { type: 'text', value: val || '', placeholder: ph || '' });
    const area = (val, ph, rows = 2) => h('textarea', { rows, placeholder: ph || '' }, val || '');
    const f = {
      key: inp(v.key, 'net_sales'), name: inp(v.name, 'Net sales'), description: area(v.description), formula: area(v.formula, 'Gross sales minus trade discounts, excluding GST.'),
      sql_expression: area(v.sql_expression, 'SUM(invoice_lines.net_amount)'), columns: inp(v.columns.join(', '), 'net_sales, sales_net'),
      source_fields: inp(v.source_fields.join(', '), 'invoice_lines.net_amount'), grain: inp(v.grain, 'invoice line'), date_basis: inp(v.date_basis, 'invoice date'),
      exclusions: area(v.exclusions), owner: inp(v.owner, 'Finance'),
      open: area(v.assumptions.filter(a => a.status !== 'decided').map(a => a.text).join('\n'), 'One per line, e.g. Does net sales deduct returns?', 3),
      decided: area(v.assumptions.filter(a => a.status === 'decided').map(a => a.text).join('\n'), 'One per line, with the decision', 2),
      note: inp('', 'What changed and why'),
    };
    const agg = select(Object.entries(data.aggregations).map(([k, d]) => [k, d[0].toUpperCase() + d.slice(1)]), v.aggregation);
    const unit = select(Object.entries(UNIT), v.unit);
    const list = x => x.value.split(/[,\n]/).map(s => s.trim()).filter(Boolean);
    modal(m ? `Edit ${m.name}` : 'Add a measure', h('div', { class: 'stack' },
      m?.status === 'approved' || m?.pending_changes ? h('div', { class: 'banner info small' }, `Saving makes a new version that waits for approval; v${m.approved_version ?? m.version} stays in force until then.`) : null,
      h('div', { class: 'grid2' }, field('Name', f.name), field('Key', f.key, 'used to name result columns')),
      field('Formula', f.formula, 'in business words, exactly as agreed'), field('Description', f.description),
      h('div', { class: 'grid2' }, field('Unit', unit), field('Adding up', agg)),
      field('How to compute it in SQL', f.sql_expression, 'given to the AI'),
      h('div', { class: 'grid2' }, field('Result columns that carry it', f.columns, 'comma-separated'), field('Source fields', f.source_fields, 'comma-separated')),
      h('div', { class: 'grid2' }, field('Grain', f.grain), field('Date basis', f.date_basis)),
      field('Exclusions', f.exclusions), field('Owner', f.owner),
      field('Open business decisions', f.open, 'shown with the measure until decided'), field('Decided', f.decided),
      field('Note for the version history', f.note)), {
      wide: true, actions: close => [h('button', { class: 'btn', onclick: close }, 'Cancel'), h('button', { class: 'btn primary', onclick: e => busy(e.target, async () => {
        const body = { key: f.key.value, name: f.name.value, description: f.description.value, formula: f.formula.value, sql_expression: f.sql_expression.value,
          columns: list(f.columns), source_fields: list(f.source_fields), grain: f.grain.value, aggregation: agg.value, unit: unit.value, date_basis: f.date_basis.value,
          exclusions: f.exclusions.value, owner: f.owner.value, note: f.note.value,
          assumptions: [...f.open.value.split('\n').map(t => ({ text: t.trim(), status: 'open' })), ...f.decided.value.split('\n').map(t => ({ text: t.trim(), status: 'decided' }))].filter(a => a.text) };
        await (m ? api('PUT', `/api/measures/item/${m.id}`, body) : api('POST', `/api/measures/${connId}`, body));
        close(); toast('Saved — waiting for approval'); draw();
      }) }, 'Save')] });
  }

  async function versions(m) {
    const list = await api('GET', `/api/measures/item/${m.id}/versions`).catch(fail);
    if (!list) return;
    modal(`${m.name}: versions`, h('div', { class: 'card flush' }, list.map(x => h('div', { class: 'item' },
      h('div', { class: 'row' }, h('b', {}, `v${x.version}`), h('span', { class: 'badge ' + ({ approved: 'good', retired: '', saved: 'info', restored: 'info' }[x.action] || '') }, x.action),
        h('span', { class: 'small dim' }, `${fmtTime(x.at)} · ${x.by || 'bundled sample'}${x.note ? ' · ' + x.note : ''}`)),
      h('div', { class: 'small' }, x.snapshot.formula)))), { wide: true });
  }

  await draw();
}
