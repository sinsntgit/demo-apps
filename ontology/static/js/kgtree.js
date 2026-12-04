// The record tree: start from one record and expand it, step by step, to the records it is linked to.
// Click a box -> the records around it are listed by relationship; tick the ones to show (one, several or a whole relationship).
import { h, fill, api, fail } from './core.js';
import { diagram } from './diagram.js';

const W = 176, HGT = 34, COL = 310, ROW = 48;

/** hooks (all optional) let the same widget expand something other than records:
 *  fetch(id) -> { groups: [{ property, dir, label, total, items: [{ iri, name, class }] }] }, group(node) -> colour index, legend(nodes) -> [{ group, name }],
 *  showClass (false: no class badge / suffix), hint (text above the picture). */
export function recordTree(ctx, root, hooks = {}) {
  const nodes = new Map();                       // iri -> { iri, name, cls, parent, depth }
  const edges = new Map();                       // key -> { a, b, label }
  const cache = new Map();                       // iri -> neighbours
  const keep = {};
  let selected = root.iri;
  nodes.set(root.iri, { ...root, parent: null, depth: 0 });
  const box = h('div', { class: 'stack' }), panel = h('div', {}), pic = h('div', {});
  const inverse = pid => ctx.c.properties.find(x => x.id === pid)?.inverse;
  const linked = (a, pid, b) => edges.has(`${a}|${pid}|${b}`) || (inverse(pid) && edges.has(`${b}|${inverse(pid)}|${a}`));   // a link and its inverse are one line
  const clsName = k => ctx.c.classes.find(x => x.id === k)?.label || k || '';

  const spec = () => {
    const kids = new Map();
    for (const n of nodes.values()) if (n.parent) (kids.get(n.parent) || kids.set(n.parent, []).get(n.parent)).push(n.iri);
    let leaf = 0;
    const pos = new Map();
    const walk = iri => {
      const ks = kids.get(iri) || [];
      const n = nodes.get(iri);
      if (!ks.length) { pos.set(iri, leaf++ * ROW); return pos.get(iri); }
      const ys = ks.map(walk);
      const y = (ys[0] + ys[ys.length - 1]) / 2;
      pos.set(iri, y);
      return y;
    };
    walk(root.iri);
    const order = []; for (const n of nodes.values()) if (n.cls && !order.includes(n.cls)) order.push(n.cls);
    const grp = n => hooks.group ? hooks.group(n) : Math.max(order.indexOf(n.cls), 0);
    const depth = Math.max(...[...nodes.values()].map(n => n.depth));
    return {
      kind: 'records', width: (depth + 1) * COL + W, height: Math.max(leaf, 1) * ROW + 30,
      nodes: [...nodes.values()].map(n => ({ id: n.iri, label: n.name.length > 26 ? n.name.slice(0, 25) + '…' : n.name, sub: '', attrs: [], style: 'class',
        group: grp(n), x: n.depth * COL + W / 2 + 10, y: pos.get(n.iri) + 24, w: W, h: HGT })),
      edges: [...edges.values()].map(e => ({ a: e.a, b: e.b, style: 'rel', label: e.label })),
      legend: hooks.legend ? hooks.legend([...nodes.values()]) : order.map((k, i) => ({ group: i, name: clsName(k) })),
    };
  };

  const draw = () => fill(pic, diagram(spec(), { maxHeight: 520, selected, keep, onNode: nd => { selected = nd.id; draw(); expand(nd.id); } }));

  const hide = iri => {                          // a record and everything that was opened from it
    const gone = new Set([iri]);
    for (let moved = true; moved;) { moved = false; for (const n of nodes.values()) if (n.parent && gone.has(n.parent) && !gone.has(n.iri)) { gone.add(n.iri); moved = true; } }
    gone.forEach(i => nodes.delete(i));
    for (const [k, e] of edges) if (gone.has(e.a) || gone.has(e.b)) edges.delete(k);
    selected = root.iri; draw(); expand(root.iri);
  };

  async function expand(iri) {
    const me = nodes.get(iri);
    fill(panel, h('div', { class: 'row' }, h('span', { class: 'spinner' }), ' Looking for related records…'));
    let r = cache.get(iri);
    try { if (!r) { r = hooks.fetch ? hooks.fetch(iri) : await api('GET', `/api/ontologies/${ctx.id}/graph/neighbours?iri=${encodeURIComponent(iri)}`); cache.set(iri, r); } } catch (e) { return fill(panel, h('div', { class: 'banner bad' }, e.message)); }
    if (selected !== iri) return;
    const ticks = [];                            // { cb, g, it }
    const count = h('span', { class: 'small dim' });
    const upd = () => { const k = ticks.filter(t => t.cb.checked && !t.cb.disabled).length; count.textContent = k ? `${k} ticked` : ''; add.disabled = !k; };
    const add = h('button', { class: 'btn primary sm', disabled: true, onclick: () => {
      for (const t of ticks.filter(t => t.cb.checked && !t.cb.disabled)) {
        if (!nodes.has(t.it.iri)) nodes.set(t.it.iri, { iri: t.it.iri, name: t.it.name, cls: t.it.class, parent: iri, depth: me.depth + 1 });
        const out = t.g.dir === 'out', key = `${out ? iri : t.it.iri}|${t.g.property}|${out ? t.it.iri : iri}`;
        if (!linked(out ? iri : t.it.iri, t.g.property, out ? t.it.iri : iri)) edges.set(key, { a: out ? iri : t.it.iri, b: out ? t.it.iri : iri, label: t.g.label.replace(/ \(from\)$/, '') });
      }
      draw(); expand(iri);
    } }, 'Show ticked records');
    const groups = r.groups.map(g => {
      const items = g.items.map(it => {
        const shown = nodes.has(it.iri) && linked(g.dir === 'out' ? iri : it.iri, g.property, g.dir === 'out' ? it.iri : iri);
        const cb = h('input', { type: 'checkbox', checked: shown, disabled: shown, onchange: upd });
        ticks.push({ cb, g, it });
        return h('label', { class: 'small', style: 'display:flex;gap:6px;align-items:center;cursor:pointer' }, cb, it.name, it.class && hooks.showClass !== false ? h('span', { class: 'dim' }, ` · ${clsName(it.class)}`) : null, shown ? h('span', { class: 'dim' }, ' (shown)') : null);
      });
      const mine = ticks.slice(-items.length);
      const all = h('input', { type: 'checkbox', onchange: e => { mine.forEach(t => { if (!t.cb.disabled) t.cb.checked = e.target.checked; }); upd(); } });
      return h('div', { style: 'margin-bottom:8px' },
        h('label', { class: 'small', style: 'display:flex;gap:6px;align-items:center;font-weight:600;cursor:pointer' }, all, `${g.label} — ${g.total}`),
        h('div', { style: 'margin-left:22px;max-height:150px;overflow:auto;display:grid;gap:2px' }, items),
        g.total > g.items.length ? h('div', { class: 'small dim', style: 'margin-left:22px' }, `The first ${g.items.length} of ${g.total} are listed.`) : null);
    });
    fill(panel, h('div', { class: 'card stack', style: 'background:var(--surface-2)' },
      h('div', { class: 'row wrap' }, h('b', { style: 'flex:1' }, `${me.name}`, me.cls && hooks.showClass !== false ? h('span', { class: 'badge info', style: 'margin-left:8px' }, clsName(me.cls)) : null),
        iri !== root.iri ? h('button', { class: 'btn sm', title: 'Remove this record and what was opened from it', onclick: () => hide(iri) }, 'Hide this branch') : null),
      groups.length ? [h('div', { class: 'small muted' }, hooks.related || 'Related records — tick the ones to add to the picture:'), groups,
        h('div', { class: 'row' }, add, count)] : h('p', { class: 'small dim', style: 'margin:0' }, hooks.none || 'This record is not linked to other records.')));
    upd();
  }

  const el = h('div', { class: 'stack' }, h('p', { class: 'small muted', style: 'margin:0' }, hooks.hint || 'Click a box to see the records it is linked to; tick the ones to add. Click another box to continue from there.'), pic, panel);
  draw(); expand(root.iri);
  el.reset = () => { for (const i of [...nodes.keys()]) if (i !== root.iri) nodes.delete(i); edges.clear(); selected = root.iri; draw(); expand(root.iri); };
  return el;
}
