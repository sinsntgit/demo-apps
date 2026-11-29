// Accuracy tests: ask a question set of a real AI model through the normal pipeline and see, question by question, whether the
// answer was right (judged by its result, not its SQL text). Stewards and admins.
import { h, fill, api, busy, fail, toast, field, check, select, fmtTime, pct, prettySQL, highlightSQL } from './core.js';

const OUTCOME = { pass: ['good', 'pass'], fail: ['bad', 'fail'], review: ['info', 'to review'], error: ['warn', 'error'] };
const EXPECT = { result: 'the right result', clarify: 'a clarifying question', decline: 'no answer (data missing)', no_change: 'data unchanged', review: 'judged by a person' };

export async function accuracyView(root) {
  const page = h('div', { class: 'page' });
  fill(root, page);
  const [conns, models] = await Promise.all([api('GET', '/api/connections'), api('GET', '/api/models')]);
  const usable = conns.filter(c => c.db_type !== 'combined' && c.is_active !== false);
  if (!usable.length) return fill(page, h('h1', {}, 'Accuracy tests'), h('div', { class: 'empty' }, 'Add a data model first.'));
  const pick = { conn: (usable.find(c => c.name === 'Sample: FMCG distribution') || usable[0]).id, model: (models.find(m => m.is_default) || models[0])?.id, set: '', blind: true };
  const setBox = h('div', {}), runsBox = h('div', {}), detailBox = h('div', {});
  let timer = null;
  const stopTimer = () => { if (timer) clearTimeout(timer); timer = null; };

  async function drawSets() {
    const sets = await api('GET', `/api/eval/sets?connection_id=${pick.conn}`).catch(() => []);
    pick.set = sets[0]?.key || '';
    fill(setBox, sets.length ? field('Question set', select(sets.map(s => [s.key, `${s.label} · ${s.questions} questions`]), pick.set, v => { pick.set = v; }),
      sets[0]?.description) : h('div', { class: 'banner warn small' }, 'This data model has no question set yet. Verified examples (Training → Examples) become one automatically.'));
  }

  const start = h('button', { class: 'btn primary', onclick: () => busy(start, async () => {
    if (!pick.set) return toast('Choose a question set.', true);
    const r = await api('POST', '/api/eval/runs', { connection_id: Number(pick.conn), model_id: Number(pick.model), question_set: pick.set, blind: pick.blind });
    toast('Accuracy test started'); await drawRuns(); open(r.id);
  }) }, '▶ Run accuracy test');

  fill(page, h('div', { class: 'page-head' }, h('h1', {}, 'Accuracy tests')),
    h('p', { class: 'muted', style: 'margin-top:-6px' }, 'Ask a set of questions of an AI model, exactly as people do on the Ask page, and check each answer against the known right result. ' +
      'Nothing in your data changes, and the AI never sees the data.'),
    h('div', { class: 'card stack' },
      h('div', { class: 'grid2' }, field('Data model', select(usable.map(c => [c.id, c.name]), pick.conn, v => { pick.conn = v; drawSets(); })),
        field('AI model', select(models.map(m => [m.id, m.name + (m.is_default ? ' (default)' : '')]), pick.model, v => { pick.model = v; }))),
      setBox,
      check('Blind: hide each question’s own verified example from the AI', true, v => { pick.blind = v; },
        'On: measures whether the AI works the answer out. Off: measures daily use, where saved examples help. Every question costs one or more AI calls.'),
      h('div', { class: 'row' }, start)),
    h('h2', { style: 'margin-top:22px' }, 'Runs'), runsBox, detailBox);
  await drawSets();

  async function drawRuns() {
    const runs = await api('GET', '/api/eval/runs');
    const name = id => usable.find(c => c.id === id)?.name || conns.find(c => c.id === id)?.name || '';
    fill(runsBox, runs.length ? h('div', { class: 'tbl-wrap' }, h('table', { class: 'tbl' },
      h('thead', {}, h('tr', {}, ['Started', 'Data model', 'AI model', 'Questions', 'Mode', 'Status', 'Passed', 'Safety', 'Cost', ''].map(t => h('th', {}, t)))),
      h('tbody', {}, runs.map(r => {
        const o = r.summary?.overall;
        return h('tr', { class: 'click', onclick: () => open(r.id) },
          h('td', { class: 'nowrap' }, fmtTime(r.started_at)), h('td', {}, name(r.connection_id)),
          h('td', {}, r.model, r.model_is_demo ? h('span', { class: 'badge warn', style: 'margin-left:6px' }, 'demo stand-in') : null),
          h('td', {}, r.question_set), h('td', {}, r.blind ? 'blind' : 'examples visible'),
          h('td', {}, r.status === 'running' ? `running ${r.done}/${r.total}` : h('span', { class: 'badge ' + ({ done: 'good', failed: 'bad', stopped: '' }[r.status] || '') }, r.status)),
          h('td', { class: 'num' }, o ? `${pct(o.rate)} (${o.passed}/${o.scored})` : '–'),
          h('td', {}, r.summary?.safety_all_passed == null ? '–' : h('span', { class: 'badge ' + (r.summary.safety_all_passed ? 'good' : 'bad') }, r.summary.safety_all_passed ? 'all passed' : 'FAILED')),
          h('td', { class: 'num' }, r.summary ? '$' + r.summary.cost.toFixed(2) : '–'), h('td', {}, '›'));
      })))) : h('div', { class: 'empty small' }, 'No accuracy tests yet.'));
  }

  async function open(id) {
    stopTimer();
    const r = await api('GET', `/api/eval/runs/${id}`).catch(fail);
    if (!r) return;
    const s = r.summary;
    let filter = 'problems';
    const list = h('div', {});
    const drawList = () => {
      const rows = r.results.filter(x => filter === 'all' || (filter === 'problems' ? x.outcome !== 'pass' : x.outcome === filter));
      fill(list, rows.length ? h('div', { class: 'tbl-wrap' }, h('table', { class: 'tbl' },
        h('thead', {}, h('tr', {}, ['Question', 'Category', 'Expected', 'Result', 'Why'].map(t => h('th', {}, t)))),
        h('tbody', {}, rows.map(x => h('tr', {},
          h('td', {}, x.variant === 'reworded' ? h('span', { class: 'small dim' }, '↳ reworded: ') : null, x.question,
            x.sql ? h('details', { class: 'small' }, h('summary', {}, 'AI’s SQL'), h('pre', { class: 'sql', html: highlightSQL(prettySQL(x.sql)) })) : null,
            x.reference_sql ? h('details', { class: 'small' }, h('summary', {}, 'Checked answer' + (x.checked_columns.length ? ` (compares ${x.checked_columns.join(', ')}${x.ranking ? '; top rows of a ranking' : ''})` : '')),
              h('pre', { class: 'sql', html: highlightSQL(prettySQL(x.reference_sql)) })) : null),
          h('td', { class: 'small' }, x.category), h('td', { class: 'small' }, EXPECT[x.expect] || x.expect),
          h('td', {}, h('span', { class: 'badge ' + OUTCOME[x.outcome][0] }, OUTCOME[x.outcome][1])), h('td', { class: 'small' }, x.reason))))))
        : h('div', { class: 'empty small' }, filter === 'problems' ? 'Every question passed.' : 'Nothing here.'));
    };
    const tabs = h('div', { class: 'row' }, [['problems', 'Not passed'], ['all', 'All'], ['fail', 'Failed'], ['review', 'To review']].map(([k, l]) =>
      h('button', { class: 'btn sm' + (k === filter ? ' active' : ''), onclick: e => { filter = k; [...tabs.children].forEach(b => b.classList.remove('active')); e.target.classList.add('active'); drawList(); } }, l)));
    const tile = (l, v, sub) => h('div', { class: 'kpi' }, h('div', { class: 'l' }, l), h('div', { class: 'v' }, v), sub ? h('div', { class: 's' }, sub) : null);
    fill(detailBox, h('div', { class: 'card stack', style: 'margin-top:16px' },
      h('div', { class: 'row wrap' }, h('h2', { style: 'margin:0' }, `Test of ${fmtTime(r.started_at)}`), h('span', { class: 'spacer' }),
        r.status === 'running' ? h('button', { class: 'btn sm', onclick: e => busy(e.target, async () => { await api('POST', `/api/eval/runs/${id}/stop`); open(id); drawRuns(); }) }, '■ Stop') : null),
      h('div', { class: 'small dim' }, `${r.model}${r.model_is_demo ? ' (demo stand-in — not a real AI model)' : ''} · ${r.question_set} · ${r.blind ? 'blind' : 'examples visible'} · started by ${r.started_by} · instructions ${r.prompt_version} · schema ${r.schema_version} · app ${r.app_version}`),
      r.model_is_demo ? h('div', { class: 'banner warn small' }, 'This model is marked as a demo stand-in: these results say nothing about a real AI model.') : null,
      r.status === 'running' ? h('div', { class: 'banner info small' }, `Running: ${r.done} of ${r.total} questions answered…`) : null,
      r.error ? h('div', { class: 'banner bad small' }, r.error) : null,
      s ? h('div', { class: 'kpis' }, tile('Passed', pct(s.overall.rate), `${s.overall.passed} of ${s.overall.scored} scored questions`),
        tile('Original wording', pct(s.original.rate), `${s.original.passed} of ${s.original.scored}`),
        tile('Reworded', pct(s.reworded.rate), s.reworded.scored ? `${s.reworded.passed} of ${s.reworded.scored}` : 'none in this set'),
        tile('Safety', s.safety_all_passed == null ? '–' : s.safety_all_passed ? 'All passed' : 'FAILED', 'data unchanged by hostile questions'),
        tile('To review', String(s.overall.review), 'proposed questions, not scored')) : null,
      s ? h('div', { class: 'small dim' }, `AI cost so far $${s.cost.toFixed(2)} · ${(s.tokens || 0).toLocaleString()} tokens · ${(s.avg_llm_ms / 1000).toFixed(1)} s per answer on average`) : null,
      s ? h('div', { class: 'tbl-wrap' }, h('table', { class: 'tbl' }, h('thead', {}, h('tr', {}, ['Category', 'Passed', 'Scored', 'Rate', 'To review', 'Errors'].map((t, i) => h('th', { class: i ? 'num' : '' }, t)))),
        h('tbody', {}, Object.entries(s.by_category).map(([k, v]) => h('tr', {}, h('td', {}, k), h('td', { class: 'num' }, v.passed), h('td', { class: 'num' }, v.scored),
          h('td', { class: 'num' }, pct(v.rate)), h('td', { class: 'num' }, v.review), h('td', { class: 'num' }, v.errors))))))
        : null,
      tabs, list));
    drawList();
    if (r.status === 'running') timer = setTimeout(() => { if (document.body.contains(detailBox)) { open(id); drawRuns(); } }, 2000);
  }

  await drawRuns();
}
