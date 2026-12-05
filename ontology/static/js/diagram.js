// Draws a diagram spec (app/layout.py) as SVG: zoom, drag to pan, clickable boxes and links.
// The server draws the same spec with matplotlib for PDF and PowerPoint (app/render.py) - change both.
import { h } from './core.js';
import { iconPath, iconColour } from './icons.js';

const NS = 'http://www.w3.org/2000/svg';
function s(tag, attrs, ...kids) {
  const el = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs || {})) { if (v != null && v !== false) el.setAttribute(k, v); }
  for (const kid of kids.flat()) { if (kid != null && kid !== false) el.append(kid.nodeType ? kid : document.createTextNode(String(kid))); }
  return el;
}
/** Point where the line from the centre of box a towards (bx, by) leaves the box. */
function clip(a, bx, by) {
  const dx = bx - a.x, dy = by - a.y;
  if (!dx && !dy) return [a.x, a.y];
  const t = Math.min(dx ? (a.w / 2) / Math.abs(dx) : 9e9, dy ? (a.h / 2) / Math.abs(dy) : 9e9);
  return [a.x + dx * t, a.y + dy * t];
}
let uid = 0;

/** opts: onNode(node, event), picked (Set of node ids ticked by Ctrl / Shift + click), onEdge(edge), selected (node id), maxHeight (px), legend (default true),
 *  onToggle(node) - show a +/− on hierarchy boxes that have subclasses, to expand or collapse that branch,
 *  onExpandAll() / onCollapseAll() - toolbar buttons for the whole tree,
 *  maxTarget - the element that "Maximise" fills the window with (default: the diagram itself; pass a
 *              surrounding element to keep side panels visible and to survive a redraw),
 *  keep - an object the caller keeps between redraws; zoom and scroll position are remembered in it. */
export function diagram(spec, opts = {}) {
  const id = 'dg' + (++uid);
  const neo = spec.nodes.length > 0 && spec.nodes[0].r != null;
  const icons = neo && opts.style === 'icons';
  let W = Math.max(spec.width, 120), H = Math.max(spec.height, 60);
  const nodes = Object.fromEntries(spec.nodes.map(n => [n.id, n]));
  const marker = (name, cls) => s('marker', { id: `${id}-${name}`, viewBox: '0 0 10 10', refX: 9, refY: 5, markerWidth: 7, markerHeight: 7, orient: 'auto-start-reverse' },
    s('path', { d: 'M0,0 L10,5 L0,10 z', class: cls }));
  const svg = s('svg', { viewBox: `0 0 ${W} ${H}`, class: 'dg-svg' + (spec.nodes[0]?.r != null ? ' dg-neosvg' + (opts.style === 'icons' ? ' dg-icons' : '') : ''), role: 'img', 'aria-label': 'Ontology diagram' },
    s('defs', {}, marker('rel', 'dg-m-rel'), marker('gap', 'dg-m-gap'), marker('sub', 'dg-m-sub'), marker('or', 'dg-m-or'),
      s('linearGradient', { id: `${id}-hex`, x1: 0, y1: 0, x2: 1, y2: 1 }, s('stop', { offset: '0%', 'stop-color': '#2d2b7a' }), s('stop', { offset: '52%', 'stop-color': '#25236a' }),
        s('stop', { offset: '52.5%', 'stop-color': '#16163f' }), s('stop', { offset: '100%', 'stop-color': '#12122f' }))));
  const gEdges = s('g', {}), gLabels = s('g', {}), gNodes = s('g', {});
  if (neo) svg.append(gEdges, gNodes, gLabels); else svg.append(gEdges, gLabels, gNodes);

  // the "graph" look (round nodes, label pills): used for the knowledge graph overview
  const has = new Set(spec.edges.map(e => e.a + '>' + e.b));
  const live = [];                                                          // drawn edges, redrawn when something is dragged
  const pop = {};                                                           // saved arrangement: node positions and label offsets
  const storeKey = opts.persist ? 'onto-graph-layout-' + opts.persist : null;
  try { Object.assign(pop, JSON.parse((storeKey && localStorage.getItem(storeKey)) || '{}')); } catch { /* none saved */ }
  const origin = Object.fromEntries(spec.nodes.map(n => [n.id, [n.x, n.y]]));
  if (neo && pop.n) for (const n of spec.nodes) if (pop.n[n.id]) { n.x = pop.n[n.id][0]; n.y = pop.n[n.id][1]; }
  function geom(e) {
    let a = nodes[e.a], b = nodes[e.b];
    if (e.style.endsWith('sub')) [a, b] = [b, a];
    const off = e.off || [0, 0];
    if (a === b) {                                                          // a relationship from a class to itself: a loop above the circle
      const r = a.r, x = a.x, y = a.y - r;
      return { d: `M${x - r * 0.45},${y + r * 0.1} C${x - r * 1.0 + off[0]},${y - r * 1.5 + off[1]} ${x + r * 1.0 + off[0]},${y - r * 1.5 + off[1]} ${x + r * 0.45},${y + r * 0.1}`,
        lx: x + off[0], ly: y - r * 1.05 + off[1] };
    }
    const dx = b.x - a.x, dy = b.y - a.y, len = Math.hypot(dx, dy) || 1, ux = dx / len, uy = dy / len;
    const bend = has.has(e.b + '>' + e.a) ? 26 : 0;                         // two links in opposite directions do not lie on one line
    const mx = (a.x + b.x) / 2 - uy * bend + off[0], my = (a.y + b.y) / 2 + ux * bend + off[1];   // where the curve passes in the middle
    const cx = 2 * mx - (a.x + b.x) / 2, cy = 2 * my - (a.y + b.y) / 2;     // the control point that makes it pass there
    const ta = Math.hypot(cx - a.x, cy - a.y) || 1, tb = Math.hypot(cx - b.x, cy - b.y) || 1;
    const ka = icons ? 0.9 : 1, p1 = [a.x + (cx - a.x) / ta * a.r * ka, a.y + (cy - a.y) / ta * a.r * ka], p2 = [b.x + (cx - b.x) / tb * (b.r * ka + 3), b.y + (cy - b.y) / tb * (b.r * ka + 3)];
    const straight = !bend && !off[0] && !off[1];
    return { d: straight ? `M${p1[0]},${p1[1]} L${p2[0]},${p2[1]}` : `M${p1[0]},${p1[1]} Q${cx},${cy} ${p2[0]},${p2[1]}`, lx: (p1[0] + 2 * cx + p2[0]) / 4, ly: (p1[1] + 2 * cy + p2[1]) / 4 };
  }
  function place(rec) {
    const { d, lx, ly } = geom(rec.e);
    rec.path.setAttribute('d', d);
    if (rec.pill) {
      const w = rec.w;
      rec.rect.setAttribute('x', lx - w / 2); rec.rect.setAttribute('y', ly - 11);
      rec.text.setAttribute('x', lx); rec.text.setAttribute('y', ly + 4);
    }
  }
  function drawNeoEdge(e) {
    const sub = e.style.endsWith('sub');
    const k = e.a + '>' + e.b;
    e.off = (pop.e && pop.e[k]) || [0, 0];
    const rec = { e, path: s('path', { class: `dg-edge dg-rel${sub ? ' dashed' : ''}${icons ? ' dg-or' : ''}`, 'marker-end': `url(#${id}-${icons ? 'or' : 'rel'})` }) };
    gEdges.append(rec.path);
    const caption = icons ? (e.plain || e.label || '').replace(/_/g, ' ') : e.label;
    if (e.label) {
      rec.w = caption.length * (icons ? 7.4 : 6.9) + 18;
      rec.rect = s('rect', { width: rec.w, height: 22, rx: 4 }); rec.text = s('text', { 'text-anchor': 'middle' }, caption);
      rec.pill = s('g', { class: 'dg-pill click', 'data-edge': k }, s('title', {}, 'Drag to bend the line or move the label'), rec.rect, rec.text);
      gLabels.append(rec.pill);
    }
    live.push(rec); place(rec);
  }
  for (const e of spec.edges) {
    let a = nodes[e.a], b = nodes[e.b];
    if (spec.kind === 'hierarchy') {
      const x1 = a.x + a.w / 2, x2 = b.x - b.w / 2, mid = x1 + 18;
      gEdges.append(s('path', { d: `M${x1},${a.y} H${mid} V${b.y} H${x2}`, class: 'dg-tree' }));
      continue;
    }
    if (neo) { drawNeoEdge(e); continue; }
    const gap = e.style.startsWith('gap'), sub = e.style.endsWith('sub');
    if (sub) [a, b] = [b, a];                                  // "is a kind of": the arrow points at the parent
    const kind = gap ? 'gap' : sub ? 'sub' : 'rel';
    let d, lx, ly;
    if (e.cx != null) {
      const cx = 2 * e.cx - (a.x + b.x) / 2, cy = e.cy;
      const p1 = clip(a, cx, cy), p2 = clip(b, cx, cy);
      d = `M${p1[0]},${p1[1]} Q${cx},${cy} ${p2[0]},${p2[1]}`;
      lx = (p1[0] + 2 * cx + p2[0]) / 4; ly = (p1[1] + 2 * cy + p2[1]) / 4;
    } else {
      const p1 = clip(a, b.x, b.y), p2 = clip(b, a.x, a.y);
      d = `M${p1[0]},${p1[1]} L${p2[0]},${p2[1]}`;
      lx = (p1[0] + p2[0]) / 2; ly = (p1[1] + p2[1]) / 2;
    }
    const path = s('path', { d, class: `dg-edge dg-${kind}${gap || sub ? ' dashed' : ''}`, 'marker-end': `url(#${id}-${kind})` });
    gEdges.append(path);
    if (opts.onEdge && e.style === 'rel') {
      const hit = s('path', { d, class: 'dg-hit' }, s('title', {}, 'Click to edit this relationship'));
      hit.addEventListener('click', ev => { ev.stopPropagation(); opts.onEdge(e); });
      gEdges.append(hit);
    }
    if (e.label) {
      const t = s('text', { x: lx, y: ly + 3.5, class: `dg-elabel dg-t-${kind}${opts.onEdge && e.style === 'rel' ? ' click' : ''}`, 'text-anchor': 'middle' }, e.label);
      if (opts.onEdge && e.style === 'rel') t.addEventListener('click', ev => { ev.stopPropagation(); opts.onEdge(e); });
      gLabels.append(t);
    }
  }
  for (const n of spec.nodes) {
    if (neo) {
      const g = s('g', { class: `dg-node dg-neo click${opts.selected === n.id ? ' sel' : ''}${opts.picked?.has(n.id) ? ' pick' : ''}`, 'data-id': n.id, transform: `translate(${n.x},${n.y})` },
        s('title', {}, `${n.lines.join(' ')}${n.records != null ? ' — ' + n.records.toLocaleString() + ' records' : ''}\nDrag to move; click to see its properties`));
      if (icons) {
        const pts = Array.from({ length: 6 }, (_, k) => { const a = (Math.PI / 3) * k - Math.PI / 2; return `${(n.r * 0.96 * Math.cos(a)).toFixed(1)},${(n.r * 0.96 * Math.sin(a)).toFixed(1)}`; }).join(' ');
        g.append(s('polygon', { points: pts, class: 'dg-hex', fill: `url(#${id}-hex)` }),
          s('g', { class: 'dg-ico', transform: `translate(${-n.r * 0.5},${-n.r * 0.5}) scale(${(n.r * 1.0) / 24})`, fill: 'none', stroke: iconColour(n.icon), 'stroke-width': 1.7, 'stroke-linecap': 'round', 'stroke-linejoin': 'round', innerHTML: null }));
        g.lastChild.innerHTML = iconPath(n.icon);
        n.lines.forEach((t, i) => g.append(s('text', { x: 0, y: n.r + 20 + i * 16, class: 'dg-neo-name dg-below', 'text-anchor': 'middle' }, t)));
        if (n.records != null) g.append(s('text', { x: 0, y: n.r + 20 + n.lines.length * 16, class: 'dg-neo-sub dg-below', 'text-anchor': 'middle' }, n.records.toLocaleString() + (n.records === 1 ? ' record' : ' records')));
      } else {
        g.append(s('circle', { cx: 0, cy: 0, r: n.r }));
        const rows = [...n.lines.map(t => ({ t, c: 'dg-neo-name' })), n.records != null ? { t: n.records.toLocaleString() + (n.records === 1 ? ' record' : ' records'), c: 'dg-neo-sub' } : null,
          n.props ? { t: n.props + ' props', c: 'dg-neo-sub' } : null].filter(Boolean);
        const lh = 16, y0 = -((rows.length - 1) * lh) / 2 - (n.key ? 7 : 0);
        rows.forEach((r, i) => g.append(s('text', { x: 0, y: y0 + i * lh + 4, class: r.c, 'text-anchor': 'middle' }, r.t)));
        if (n.key) g.append(s('text', { x: 0, y: y0 + rows.length * lh + 6, class: 'dg-neo-key', 'text-anchor': 'middle' }, '⚷ ' + (n.key.length > 14 ? n.key.slice(0, 13) + '…' : n.key)));
      }
      n.el = g;
      gNodes.append(g);
      continue;
    }
    const cls = `dg-node s-${n.style}${n.group >= 0 && n.style !== 'gap' && n.style !== 'dim' ? ' g' + (n.group % 9) : ''}${opts.selected === n.id ? ' sel' : ''}${opts.picked?.has(n.id) ? ' pick' : ''}${opts.onNode && n.style !== 'root' ? ' click' : ''}`;
    const top = n.attrs.length ? n.y - n.h / 2 + 15 : n.y;
    const g = s('g', { class: cls, 'data-id': n.id },
      s('rect', { x: n.x - n.w / 2, y: n.y - n.h / 2, width: n.w, height: n.h, rx: 7 }),
      n.sub ? s('text', { x: n.x - n.w / 2 + 10, y: top + 4, class: 'dg-label' }, n.label) : s('text', { x: n.x, y: top + 4, class: 'dg-label', 'text-anchor': 'middle' }, n.label),
      n.sub ? s('text', { x: n.x + n.w / 2 - 9, y: top + 3.5, class: 'dg-sub', 'text-anchor': 'end' }, n.sub) : null,
      n.attrs.map((a, i) => s('text', { x: n.x - n.w / 2 + 10, y: top + 20 + i * 15, class: 'dg-attr' + (a.startsWith('+') ? ' gap' : '') }, a)),
      opts.picked?.has(n.id) ? s('text', { x: n.x + n.w / 2 - 6, y: n.y - n.h / 2 + 12, class: 'dg-pickmark', 'text-anchor': 'end' }, '✓') : null);
    if (opts.onNode && n.style !== 'root') g.addEventListener('click', ev => { ev.stopPropagation(); opts.onNode(n, ev); });
    gNodes.append(g);
    if (spec.kind === 'hierarchy' && n.kids && opts.onToggle) {           // expand / collapse this branch
      const tx = n.x + n.w / 2 + 11, title = n.collapsed ? `Expand: show the ${n.sub.replace(/^\+(\d+) more$/, '$1')} classes under ${n.label}` : `Collapse: hide the subclasses of ${n.label}`;
      const tg = s('g', { class: 'dg-toggle', 'data-id': n.id, role: 'button', 'aria-label': title },
        s('title', {}, title), s('circle', { cx: tx, cy: n.y, r: 8 }),
        s('path', { d: n.collapsed ? `M${tx - 4},${n.y} H${tx + 4} M${tx},${n.y - 4} V${n.y + 4}` : `M${tx - 4},${n.y} H${tx + 4}` }));
      tg.addEventListener('click', ev => { ev.stopPropagation(); opts.onToggle(n); });
      gNodes.append(tg);
    }
  }

  // zoom and pan
  const keep = opts.keep || {};
  const scroller = h('div', { class: 'dg-scroll', style: neo && opts.fillOffset ? `height:max(460px, calc(100vh - ${opts.fillOffset}px))` : opts.maxHeight ? (neo ? `height:${opts.maxHeight}px` : `max-height:${opts.maxHeight}px`) : null,
    onscroll: () => { keep.left = scroller.scrollLeft; keep.top = scroller.scrollTop; } }, svg);
  let zoom = 1;
  const apply = () => { svg.style.width = W * zoom + 'px'; svg.style.height = H * zoom + 'px'; pct.textContent = Math.round(zoom * 100) + '%'; };
  // dragging: circles and label pills move; a click that does not move still lists the class's records
  const GROW = 60;
  const resize = () => {
    const need = [Math.max(...spec.nodes.map(n => n.x + n.r)) + GROW, Math.max(...spec.nodes.map(n => n.y + n.r)) + GROW + (icons ? 56 : 0)];
    if (need[0] > W || need[1] > H) { W = Math.max(W, need[0]); H = Math.max(H, need[1]); svg.setAttribute('viewBox', `0 0 ${W} ${H}`); apply(); }
  };
  const save = () => {
    if (!storeKey) return;
    try { localStorage.setItem(storeKey, JSON.stringify({ n: Object.fromEntries(spec.nodes.map(n => [n.id, [Math.round(n.x), Math.round(n.y)]])),
      e: Object.fromEntries(live.filter(r => r.e.off && (r.e.off[0] || r.e.off[1])).map(r => [r.e.a + '>' + r.e.b, r.e.off.map(Math.round)])) })); } catch { /* storage unavailable */ }
  };
  const redraw = n => { n.el.setAttribute('transform', `translate(${n.x},${n.y})`); for (const r of live) if (!n || r.e.a === n.id || r.e.b === n.id) place(r); };
  if (neo) {
    let d = null;
    svg.addEventListener('pointerdown', ev => {
      const node = ev.target.closest('.dg-neo'), pill = ev.target.closest('.dg-pill');
      if (!node && !pill || ev.button) return;
      ev.preventDefault(); ev.stopPropagation();
      d = { node: node && nodes[node.dataset.id], rec: pill && live.find(r => r.pill === pill), x: ev.clientX, y: ev.clientY, moved: false };
      svg.setPointerCapture?.(ev.pointerId);
    });
    svg.addEventListener('pointermove', ev => {
      if (!d) return;
      const dx = (ev.clientX - d.x) / zoom, dy = (ev.clientY - d.y) / zoom;
      if (!d.moved && Math.hypot(ev.clientX - d.x, ev.clientY - d.y) < 4) return;
      d.moved = true; d.x = ev.clientX; d.y = ev.clientY;
      if (d.node) { d.node.x = Math.max(d.node.r + 10, d.node.x + dx); d.node.y = Math.max(d.node.r + 10, d.node.y + dy); redraw(d.node); }
      else if (d.rec) { d.rec.e.off = [(d.rec.e.off?.[0] || 0) + dx, (d.rec.e.off?.[1] || 0) + dy]; place(d.rec); }
    });
    const end = ev => {
      if (!d) return;
      const was = d; d = null;
      if (was.moved) { resize(); save(); }
      else if (was.node && opts.onNode) opts.onNode(was.node, ev);
    };
    svg.addEventListener('pointerup', end); svg.addEventListener('pointercancel', () => { d = null; });
  }
  const reset = () => {
    for (const n of spec.nodes) { n.x = origin[n.id][0]; n.y = origin[n.id][1]; }
    for (const r of live) r.e.off = [0, 0];
    for (const n of spec.nodes) n.el.setAttribute('transform', `translate(${n.x},${n.y})`);
    live.forEach(place);
    try { storeKey && localStorage.removeItem(storeKey); } catch { /* ignore */ }
    fit();
  };
  let autoFit = true;                                    // still showing the whole picture: keep it fitted when the window changes
  const set = z => { autoFit = false; zoom = Math.max(neo ? 0.12 : 0.25, Math.min(2.5, z)); keep.zoom = zoom; apply(); };
  const fit = () => {
    const w = scroller.clientWidth - 4;
    if (neo) { const hh = (scroller.clientHeight || opts.maxHeight || 640) - 4; set(w > 0 ? Math.min(1.6, Math.max(0.15, Math.min(w / W, hh / H))) : 1); autoFit = true; return; }
    set(w > 0 ? Math.min(1, Math.max(0.3, w / W)) : 1); autoFit = true;
  };
  const pct = h('span', { class: 'small dim', style: 'min-width:38px;text-align:center' });
  // maximise: the target fills the window; Esc or the button restores it
  const target = () => opts.maxTarget || el;
  const isMax = () => target().classList.contains('dg-max');
  const label = () => { maxBtn.textContent = isMax() ? '⤡ Restore' : '⤢ Maximise'; maxBtn.title = isMax() ? 'Back to normal size (Esc)' : 'Fill the window with the diagram'; };
  const setMax = on => {
    target().classList.toggle('dg-max', on);
    document.body.classList.toggle('dg-max-open', !!document.querySelector('.dg-max'));
    label(); requestAnimationFrame(fit);
    if (opts.onMax) opts.onMax(on);
  };
  const maxBtn = h('button', { class: 'btn sm', onclick: () => setMax(!isMax()) });
  const onKey = e => {
    if (!el.isConnected) return window.removeEventListener('keydown', onKey, true);
    if (e.key === 'Escape' && isMax() && !document.querySelector('.overlay .modal:not(:has(.dg-max))')) { e.stopPropagation(); e.preventDefault(); setMax(false); }
  };
  window.addEventListener('keydown', onKey, true);       // capture: closes the maximised view before a dialog's Esc handler runs
  const bar = h('div', { class: 'dg-bar' },
    h('button', { class: 'btn sm', title: 'Zoom out', onclick: () => set(zoom / 1.2) }, '−'), pct,
    h('button', { class: 'btn sm', title: 'Zoom in', onclick: () => set(zoom * 1.2) }, '+'),
    h('button', { class: 'btn sm', title: 'Fit to width', onclick: fit }, 'Fit'),
    h('button', { class: 'btn sm', title: 'Actual size', onclick: () => set(1) }, '100%'),
    neo ? h('button', { class: 'btn sm', title: 'Put the circles back where they were first placed', onclick: reset }, '↺ Reset layout') : null,
    neo ? h('span', { class: 'small dim dg-hint' }, 'Drag a circle or a label to rearrange') : null,
    opts.onExpandAll ? h('span', { class: 'dg-sep' }) : null,
    opts.onExpandAll ? h('button', { class: 'btn sm', title: 'Show every class', onclick: () => opts.onExpandAll() }, '⊞ Expand all') : null,
    opts.onCollapseAll ? h('button', { class: 'btn sm', title: 'Show only the top-level classes', onclick: () => opts.onCollapseAll() }, '⊟ Collapse all') : null,
    spec.kind === 'hierarchy' && opts.onToggle ? h('span', { class: 'small dim dg-hint' }, '⊕ / ⊖ beside a box: expand / collapse') : null,
    h('span', { class: 'spacer' }), opts.extra || null, maxBtn);
  scroller.addEventListener('wheel', e => { if (e.ctrlKey || e.metaKey) { e.preventDefault(); set(zoom * (e.deltaY < 0 ? 1.1 : 1 / 1.1)); } }, { passive: false });
  let drag = null;
  scroller.addEventListener('mousedown', e => { if (e.target.closest('.click, .dg-hit')) return; drag = { x: e.clientX, y: e.clientY, l: scroller.scrollLeft, t: scroller.scrollTop }; scroller.classList.add('grabbing'); });
  window.addEventListener('mousemove', e => { if (drag) { scroller.scrollLeft = drag.l - (e.clientX - drag.x); scroller.scrollTop = drag.t - (e.clientY - drag.y); } });
  window.addEventListener('mouseup', () => { drag = null; scroller.classList.remove('grabbing'); });
  const legend = opts.legend === false || !spec.legend?.length ? null :
    h('div', { class: 'dg-legend' }, spec.legend.map(l => h('span', {}, h('i', { class: 'g' + (l.group % 9) }), l.name)),
      spec.nodes.some(n => n.style === 'gap') ? h('span', {}, h('i', { class: 'gapbox' }), 'Proposed addition (not in the ontology yet)') : null,
      spec.nodes.some(n => n.style === 'hit') ? h('span', {}, h('i', { class: 'hitbox' }), spec.kind === 'instances' ? 'In the answer' : spec.kind === 'relations' && opts.hitLabel ? opts.hitLabel : 'Used by this use case') : null,
      spec.nodes.some(n => n.style === 'dim') ? h('span', {}, h('i', { class: 'dimbox' }), spec.kind === 'instances' ? 'More records, not drawn' : 'Other module') : null);
  const el = h('div', { class: 'dg' }, bar, scroller, legend);
  el.fit = fit; el.setMax = setMax; el.isMax = isMax;
  if (typeof ResizeObserver === 'function') {            // the window, the screen resolution or a panel changed size: fit again
    let t = null;
    new ResizeObserver(() => { if (!el.isConnected) return; clearTimeout(t); t = setTimeout(() => { if (autoFit) fit(); }, 60); }).observe(scroller);
  }
  el.select = nodeId => { for (const n of spec.nodes) n.el?.classList.toggle('sel', n.id === nodeId); };
  if (opts.selected && neo) el.select(opts.selected);
  if (neo) resize();
  label();
  if (keep.zoom) {                    // a redraw (expand / collapse) keeps the zoom and the part of the picture in view
    set(keep.zoom);
    requestAnimationFrame(() => { scroller.scrollLeft = keep.left || 0; scroller.scrollTop = keep.top || 0; });
  } else requestAnimationFrame(fit);
  apply();
  return el;
}
