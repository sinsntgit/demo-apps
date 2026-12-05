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
        h('button', { class: 'btn', onclick: () => suggest() }, '✨ Suggest measures'),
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
      sql_expression: area(v.sql_expression, data.language === 'Cypher' ? 'sum(Transaction.amount)' : 'SUM(invoice_lines.net_amount)', 3), columns: inp(v.columns.join(', '), 'net_sales, sales_net'),
      source_fields: inp(v.source_fields.join(', '), data.language === 'Cypher' ? 'Transaction.amount' : 'invoice_lines.net_amount'), grain: inp(v.grain, 'invoice line'), date_basis: inp(v.date_basis, 'invoice date'),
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
      field(`How to compute it in ${data.language || 'SQL'}`, f.sql_expression, data.language === 'Cypher' ? 'one Cypher expression written as Label.property, given to the AI' : 'given to the AI'),
      expressionBuilder(connId, f.sql_expression, f.source_fields),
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

  // ✨ Suggest measures: the AI proposes KPI definitions for an industry from this data model's names, field dictionary and notes
  // (never data); the steward ticks the ones to keep, which are saved as drafts that wait for approval.
  async function suggest() {
    const models = await api('GET', '/api/models').catch(e => { fail(e); return null; });
    if (!models) return;
    if (!models.length) return toast('No AI model is available. Ask an admin to add one under Admin → AI models.', 'error');
    // the data model's industry when it has one (Data models → Edit → Industry); otherwise the person picks one, or types another
    const OTHER = '__other__';
    const pick = select([...(data.industry ? [] : [['', 'Choose an industry…']]), ...data.industries.map(i => [i, i]), [OTHER, 'Other — type it']], data.industry || '');
    const typed = h('input', { type: 'text', placeholder: 'e.g. Banking, Pharma distribution…', style: 'display:none;margin-top:6px' });
    pick.addEventListener('change', () => { typed.style.display = pick.value === OTHER ? '' : 'none'; if (pick.value === OTHER) typed.focus(); });
    const industry = { get value() { return pick.value === OTHER ? typed.value.trim() : pick.value; } };
    const opts = h('div', {}, typed, data.industry ? h('div', { class: 'small dim', style: 'margin-top:4px' }, 'The industry of this data model (Data models → Edit).') : null);
    const model = select(models.map(m => [String(m.id), m.name + (m.is_default ? ' (default)' : '')]), String(models[0].id));
    const out = h('div', {});
    let found = [];
    const ticks = [];
    const go = h('button', { class: 'btn primary', type: 'button', onclick: () => busy(go, async () => {
      if (!industry.value) return toast('Choose the industry first.', true);
      fill(out, h('div', { class: 'small dim' }, h('span', { class: 'spinner' }), ' The AI is reading the field dictionary and notes…'));
      const r = await api('POST', `/api/measures/${connId}/suggest`, { industry: industry.value, model_id: Number(model.value) }).catch(e => { fail(e); return null; });
      if (!r) return fill(out, '');
      found = r.measures; ticks.length = 0;
      fill(out, !found.length ? h('div', { class: 'empty' }, 'No new measures were suggested. The data model may already have them, or its tables do not fit this industry.')
        : h('div', { class: 'stack' }, h('div', { class: 'small dim' }, `${found.length} suggestion${found.length === 1 ? '' : 's'} from ${r.model} for ${r.industry}. Tick the ones to keep: they are saved as drafts and are used only once approved. Check each formula against how your business really counts it.`),
          h('div', { class: 'card flush' }, found.map((m, i) => { const ok = !m.check || m.check.ok;
            const box = h('input', { type: 'checkbox', checked: ok }); ticks[i] = box;
            return h('label', { class: 'item suggestion', style: 'display:flex;gap:10px;align-items:flex-start;cursor:pointer' }, box, h('div', { style: 'flex:1;min-width:0' },
              h('div', {}, h('b', {}, m.name), h('span', { class: 'small dim' }, ` ${m.key} · ${UNIT[m.unit] || m.unit} · ${m.aggregation.replace('_', '-')}`)),
              h('div', { class: 'small' }, m.formula),
              m.sql_expression ? h('div', { class: 'small' }, h('code', {}, m.sql_expression)) : null,
              m.check && !m.check.ok ? h('div', { class: 'small', style: 'color:var(--warn)' }, '⚠ ' + m.check.problems.join(' ') + ' Fix it after saving, or leave it unticked.') : null,
              m.assumptions.length ? h('div', { class: 'small dim' }, 'Open decisions: ' + m.assumptions.map(a => a.text).join(' · ')) : null)); }))));
    }) }, '✨ Suggest');
    modal('Suggest measures with AI', h('div', { class: 'stack' },
      h('p', { class: 'small dim', style: 'margin:0' }, 'The AI proposes the measures a business in this industry tracks, using only this data model’s table and field names, its field dictionary, its business notes and the names of the measures it already has. It never sees any data. The suggestions are checked against the real fields; nothing is saved until you choose.'),
      h('div', { class: 'grid2' }, field('Industry', h('div', {}, pick, opts), data.industry ? 'from the data model; change it here for this suggestion only' : 'pick one, or choose Other to type your own'), field('AI model', model)),
      h('div', {}, go), out), {
      wide: true, actions: close => [h('button', { class: 'btn', onclick: close }, 'Close'), h('button', { class: 'btn primary', onclick: e => busy(e.target, async () => {
        const keep = found.filter((_, i) => ticks[i]?.checked);
        if (!keep.length) return toast('Tick at least one suggestion first.', 'error');
        let saved = 0;
        for (const m of keep) {
          const { check, ...body } = m;
          try { await api('POST', `/api/measures/${connId}`, { ...body, note: `Suggested by AI for ${industry.value}` }); saved++; } catch (ex) { fail(ex); }
        }
        if (saved) { close(); toast(`${saved} draft measure${saved === 1 ? '' : 's'} saved — waiting for approval`); draw(); }
      }) }, 'Save ticked as drafts')] });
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

// The expression builder under “How to compute it in SQL / Cypher”: the data model's fields, the functions of its database and the operators,
// each inserted at the cursor (a … placeholder is selected, so the next click or typing fills it); ✓ Check reads the expression and
// ▶ Try on the data computes it over the rows you may see. Nothing here is sent to the AI.
function expressionBuilder(connId, ta, sourceFields) {
  const box = h('div', { class: 'card xb', style: 'padding:10px 12px;display:none' });
  let loaded = false;
  const insert = text => {
    const a = ta.selectionStart ?? ta.value.length, b = ta.selectionEnd ?? a;
    ta.value = ta.value.slice(0, a) + text + ta.value.slice(b);
    const hole = ta.value.indexOf('…', a);              // the next … (in what was inserted or after it) is selected for the next click
    ta.focus();
    if (hole >= 0) ta.setSelectionRange(hole, hole + 1); else ta.setSelectionRange(a + text.length, a + text.length);
  };
  const result = h('div', { class: 'small' });
  const show = r => fill(result,
    r.ok ? h('div', { class: 'banner good small' }, '✓ Valid expression', r.fields.length ? ` · uses ${r.fields.join(', ')}` : '') : h('div', { class: 'banner warn small' }, r.problems.map(p => h('div', {}, p))),
    (r.warnings || []).map(w => h('div', { class: 'small dim' }, '⚠ ' + w)),
    r.ok && r.fields.length && r.fields.join(', ') !== sourceFields.value ? h('button', { class: 'btn sm', type: 'button', onclick: () => { sourceFields.value = r.fields.join(', '); toast('Source fields filled in'); } }, 'Use these as the source fields') : null,
    r.trial ? (r.trial.error ? h('div', { class: 'banner warn small' }, r.trial.error)
      : h('div', { class: 'xb-trial' }, 'On all the rows you may see: ', h('b', {}, r.trial.value == null ? 'blank (no rows)' : typeof r.trial.value === 'number' ? r.trial.value.toLocaleString(undefined, { maximumFractionDigits: 4 }) : String(r.trial.value)),
        h('div', { class: 'small dim' }, 'Your data filters apply. This figure is shown to you only and is not sent to the AI.'))) : null);
  const run = (btn, trial) => busy(btn, async () => show(await api('POST', `/api/measures/${connId}/check-expression`, { expression: ta.value, run: trial })));
  const toggle = h('button', { class: 'btn sm', type: 'button', onclick: async () => {
    const open = box.style.display === 'none'; box.style.display = open ? '' : 'none'; toggle.textContent = open ? '▾ Hide the expression builder' : '🧮 Expression builder';
    if (!open || loaded) return;
    fill(box, h('span', { class: 'spinner' }));
    try { draw(await api('GET', `/api/measures/${connId}/builder`)); loaded = true; } catch (ex) { fail(ex); fill(box, 'Could not load the fields.'); }
  } }, '🧮 Expression builder');
  function draw(b) {
    const search = h('input', { type: 'search', placeholder: 'Find a field…' });
    const fields = h('div', { class: 'xb-list' });
    const paint = () => { const q = search.value.trim().toLowerCase();
      fill(fields, b.tables.map(t => { const cols = t.columns.filter(c => !q || (t.name + '.' + c.name).toLowerCase().includes(q));
        return cols.length ? h('details', { open: !!q }, h('summary', {}, h('b', {}, t.name), h('span', { class: 'dim' }, ` ${cols.length}`)),
          cols.map(c => h('button', { class: 'xb-item', type: 'button', title: `Insert ${t.name}.${c.name}`, onclick: () => insert(`${t.name}.${c.name}`) }, c.name, h('span', { class: 'dim' }, ' ' + (c.type || '').toLowerCase())))) : null; })); };
    search.oninput = paint; paint();
    const groups = [...new Set(b.functions.map(x => x.group))];
    fill(box, h('div', { class: 'small dim', style: 'margin-bottom:6px' }, `Click to insert at the cursor. Functions are those of ${b.database}; the next … is selected so the field you click goes there. ${b.language === 'Cypher' ? 'Write each property with its label (or relationship type), for example Transaction.amount.' : 'Write each field with its table.'}`),
      h('div', { class: 'xb-grid' },
        h('div', {}, h('div', { class: 'xb-h' }, 'Fields'), search, fields),
        h('div', {}, h('div', { class: 'xb-h' }, 'Functions'), h('div', { class: 'xb-list' }, groups.map(g => h('div', {}, h('div', { class: 'small dim', style: 'margin-top:4px' }, g),
          b.functions.filter(x => x.group === g).map(x => h('button', { class: 'xb-item', type: 'button', title: x.help, onclick: () => insert(x.insert) }, h('code', {}, x.name), h('span', { class: 'dim' }, ' ' + x.help))))))),
        h('div', {}, h('div', { class: 'xb-h' }, 'Operators'), h('div', { class: 'row wrap', style: 'gap:4px' },
          b.operators.map(o => h('button', { class: 'btn sm', type: 'button', onclick: () => insert(` ${o} `.replace('( ', '(').replace(' )', ')')) }, o))),
          h('div', { class: 'row wrap', style: 'margin-top:12px;gap:6px' },
            h('button', { class: 'btn sm primary', type: 'button', onclick: e => run(e.target, false) }, '✓ Check'),
            h('button', { class: 'btn sm', type: 'button', title: 'Compute it over all the rows you may see', onclick: e => run(e.target, true) }, '▶ Try on the data')),
          h('div', { style: 'margin-top:8px' }, result))));
  }
  return h('div', { class: 'stack', style: 'gap:6px;margin-top:-6px' }, h('div', {}, toggle), box);
}
