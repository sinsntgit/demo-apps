// Knowledge-graph view of a Neo4j answer: nodes and relationships (Cytoscape.js, vendored), expand / collapse a node and its
// sub-nodes, and a panel with every property of the selected nodes and relationships.
// Expand / details / relationships call fixed, read-only server endpoints (no query text is sent); nothing here talks to the AI.
import { h, fill, api, toast, fail, download, theme } from './core.js';

const PALETTE = ['#2a78d6', '#1a7f4b', '#c0561a', '#7a4fd0', '#b0397f', '#0f8b8d', '#9a6400', '#5c6b7a', '#c4352f', '#3f8f3f'];
const MASK = '••••••';
const NAME_KEYS = ['name', 'title', 'label', 'id', 'code', 'description'];

export const hasGraph = run => !!(run.graph && run.graph.nodes && run.graph.nodes.length);

const nodeName = n => {
  const p = n.props || {};
  for (const k of NAME_KEYS) if (p[k] != null && p[k] !== '' && typeof p[k] !== 'object') return String(p[k]);
  const first = Object.values(p).find(v => typeof v === 'string' && v);
  return first ? String(first) : (n.labels?.[0] || 'node');
};
const short = (s, n = 24) => s.length > n ? s.slice(0, n - 1) + '…' : s;
const valueText = v => v == null ? '—' : typeof v === 'object' ? JSON.stringify(v) : String(v);

function propsTable(props) {
  const keys = Object.keys(props || {});
  if (!keys.length) return h('p', { class: 'small dim', style: 'margin:4px 0' }, 'No properties.');
  return h('table', { class: 'tbl kg-props' }, h('tbody', {}, keys.sort().map(k =>
    h('tr', {}, h('th', { scope: 'row' }, k), h('td', { class: v => v }, valueText(props[k]) === MASK ? h('span', { class: 'dim', title: 'Masked by policy' }, MASK + ' 🔒') : valueText(props[k]))))));
}

const esc = t => String(t).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
/** The node's face (name in bold, "N props", a key and its first property), drawn as a picture so one node can carry three styles of text. */
function nodeFace(n, mark, dark) {
  const props = n.data('props') || {}, keys = Object.keys(props), key = keys.includes('id') ? 'id' : (keys[0] || '');
  const ink = dark ? '#9cc9ef' : '#0b4a6f', dim = dark ? '#a9a8a0' : '#6b7280';
  const name = esc(short(mark + n.data('name'), 13)), kind = esc(short(n.data('kind'), 13));
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="200" height="200" viewBox="0 0 200 200" font-family="Segoe UI,Arial,sans-serif" text-anchor="middle">` +
    `<text x="100" y="${key ? 92 : 102}" font-size="22" font-weight="700" fill="${ink}">${name}</text>` +
    `<text x="100" y="${key ? 120 : 128}" font-size="17" fill="${dim}">${keys.length} prop${keys.length === 1 ? '' : 's'}</text>` +
    (key ? `<g fill="none" stroke="#e0a100" stroke-width="2"><circle cx="${100 - key.length * 4.5 - 12}" cy="147" r="4"/><path d="M${100 - key.length * 4.5 - 8} 150 l8 6 m-3 -2.5 l-2 3 m5 0 l-2 3"/></g><text x="${100 + 6}" y="153" font-size="16" fill="#e0a100">${esc(short(key, 10))}</text>` : '') + `<title>${kind}</title></svg>`;
  return 'data:image/svg+xml;utf8,' + encodeURIComponent(svg);
}

/** The graph as a picture for the PDF: dark text on white, as drawn on screen (same colours per node type).
 *  `src` = { nodes:[data], edges:[data], pos:{id:{x,y}} | null }; without positions it is laid out here. Off-screen, nothing is shown.
 *  Resolves { url, w, h, legend:[[type, colour]] }. */
async function picture(src, colourOf) {
  if (typeof cytoscape !== 'function') throw new Error('The graph library did not load.');
  const box = h('div', { style: 'position:fixed;left:-99999px;top:0;width:1200px;height:700px' });
  document.body.append(box);
  const ink = '#16160f', line = '#8a8982';
  const cy = cytoscape({ container: box, elements: [], style: [
    { selector: 'node', style: { 'background-color': n => colourOf(n.data('kind')), label: 'data(label)', color: ink, 'font-size': 10, 'text-valign': 'bottom', 'text-margin-y': 4, width: 26, height: 26, 'border-width': 2, 'border-color': n => colourOf(n.data('kind')), 'text-wrap': 'ellipsis', 'text-max-width': 90 } },
    { selector: 'node.expanded', style: { 'border-style': 'double', 'border-width': 5 } },
    { selector: 'edge', style: { width: 1.6, 'line-color': line, 'target-arrow-color': line, 'target-arrow-shape': 'triangle', 'curve-style': 'bezier', label: 'data(label)', 'font-size': 8, color: ink, 'text-rotation': 'autorotate', 'text-background-color': '#ffffff', 'text-background-opacity': 0.85, 'text-background-padding': 1 } },
  ] });
  try {
    cy.add([...src.nodes.map(d => ({ group: 'nodes', data: d, classes: d.expanded ? 'expanded' : '', position: src.pos?.[d.id] })),
      ...src.edges.map(d => ({ group: 'edges', data: d }))]);
    if (src.pos) { cy.resize(); cy.fit(undefined, 40); }
    else cy.layout({ name: src.edges.length ? 'cose' : 'grid', animate: false, fit: true, padding: 40, randomize: false, nodeDimensionsIncludeLabels: true, idealEdgeLength: 90, nodeRepulsion: 9000 }).run();
    const url = cy.png({ output: 'base64uri', full: false, scale: 2, bg: '#ffffff' });
    const dim = await new Promise((ok, no) => { const im = new Image(); im.onload = () => ok({ w: im.naturalWidth, h: im.naturalHeight }); im.onerror = () => no(new Error('The graph picture could not be made.')); im.src = url; });
    const kinds = [...new Set(cy.nodes().map(n => n.data('kind')))].sort();
    return { url, ...dim, legend: kinds.map(k => [k, colourOf(k)]) };
  } finally { cy.destroy(); box.remove(); }
}

const plainData = {
  node: n => ({ id: n.id, label: short(nodeName(n)), name: nodeName(n), labels: n.labels || [], props: n.props || {}, kind: (n.labels || [])[0] || 'Node', via: [] }),
  edge: r => ({ id: r.id, source: r.start, target: r.end, label: r.type, type: r.type, props: r.props || {} }),
};

/** The answer's graph as it first opens (used when the Graph view is not on screen). */
export function graphPicture(run) {
  const col = {}, colourOf = l => col[l] || (col[l] = PALETTE[Object.keys(col).length % PALETTE.length]);
  const ids = new Set(run.graph.nodes.map(n => n.id));
  return picture({ nodes: run.graph.nodes.map(plainData.node), edges: run.graph.rels.filter(r => ids.has(r.start) && ids.has(r.end)).map(plainData.edge), pos: null }, colourOf);
}

/** The graph for one answer. `run` needs {graph, connection_id}. Returns { el, destroy() }. */
export function graphBlock(run, ctx = {}) {
  const connId = run.connection_id;
  const live = !!connId && !ctx.readonly;                        // shared / read-only views show the graph without server calls
  const labelColor = {};
  const colourOf = lab => labelColor[lab] || (labelColor[lab] = PALETTE[Object.keys(labelColor).length % PALETTE.length]);
  const orig = new Set((run.graph.nodes || []).map(n => n.id));
  const hidden = new Set();                                      // labels switched off in the legend
  let cy = null, layoutName = ({ force: 'cose', rings: 'concentric', tree: 'breadthfirst' })[ctx.layout] || ctx.layout || (run.graph.rels.length ? 'cose' : 'grid');
  const details = new Map();                                     // node id -> degree list from the server

  const canvas = h('div', { class: 'kg-canvas', role: 'img', 'aria-label': 'Knowledge graph of the answer' });
  const panel = h('div', { class: 'kg-panel', 'aria-live': 'polite' });
  const legend = h('div', { class: 'kg-legend' });
  const status = h('span', { class: 'small muted' });
  const bar = h('div', { class: 'kg-bar row wrap' });
  const el = h('div', { class: 'kg' }, bar, h('div', { class: 'kg-main' }, canvas, panel), legend);

  // ---- graph data ------------------------------------------------------------------
  const nodeData = n => ({ id: n.id, label: short(nodeName(n)), name: nodeName(n), labels: n.labels || [], props: n.props || {}, kind: (n.labels || [])[0] || 'Node', via: [] });
  const edgeData = r => ({ id: r.id, source: r.start, target: r.end, label: r.type, type: r.type, props: r.props || {} });

  function add(g, via) {
    const added = [];
    for (const n of g.nodes || []) {
      const ex = cy.getElementById(n.id);
      if (ex.nonempty()) {
        if (via && !orig.has(n.id)) { const v = ex.data('via') || []; if (!v.includes(via)) ex.data('via', [...v, via]); }
        continue;
      }
      cy.add({ group: 'nodes', data: { ...nodeData(n), via: via ? [via] : [] } });
      added.push(n.id);
    }
    for (const r of g.rels || []) {
      if (cy.getElementById(r.id).empty() && cy.getElementById(r.start).nonempty() && cy.getElementById(r.end).nonempty()) cy.add({ group: 'edges', data: edgeData(r) });
    }
    return added;
  }

  const relayout = (fit = false) => cy.layout({ name: layoutName, animate: false, fit, padding: 40, randomize: false, nodeDimensionsIncludeLabels: true,
    ...(layoutName === 'breadthfirst' ? { directed: true, spacingFactor: 1.5 } : {}), ...(layoutName === 'cose' ? { idealEdgeLength: 190, nodeRepulsion: 60000, nodeOverlap: 40, gravity: 0.4 } : {}) }).run();

  async function expand(ids) {
    if (!live) return toast('Expanding needs a live connection to the graph.', true);
    ids = ids.filter(i => !cy.getElementById(i).hasClass('expanded'));
    if (!ids.length) return toast('Already expanded. Collapse it to undo.');
    try {
      const g = await api('POST', `/api/connections/${connId}/graph/expand`, { ids, limit: 50 });
      let added = 0;
      for (const id of ids) {                                    // each new node remembers which expanded node brought it
        const near = { nodes: [], rels: [] };
        near.rels = g.rels.filter(r => r.start === id || r.end === id);
        const other = new Set(near.rels.flatMap(r => [r.start, r.end]));
        near.nodes = g.nodes.filter(n => other.has(n.id) && n.id !== id);
        added += add(near, id).length;
        cy.getElementById(id).addClass('expanded');
      }
      add({ nodes: g.nodes, rels: g.rels }, null);               // relationships between nodes that were already there
      relayout(true);
      afterChange();
      toast(added ? `Added ${added} connected node${added === 1 ? '' : 's'}${g.truncated ? ' (first 50 shown; there are more)' : ''}` : 'No further connected nodes');
    } catch (e) { fail(e); }
  }

  function collapse(id) {
    const node = cy.getElementById(id);
    cy.nodes().filter(n => (n.data('via') || []).includes(id)).forEach(k => {
      const v = (k.data('via') || []).filter(x => x !== id);
      k.data('via', v);
      if (!v.length && !orig.has(k.id())) { collapse(k.id()); k.remove(); }
    });
    node.removeClass('expanded');
  }

  const collapseSel = () => {
    const sel = cy.nodes(':selected').map(n => n.id());
    const open = sel.filter(i => cy.getElementById(i).hasClass('expanded'));
    if (!open.length) return toast(cy.nodes('.expanded').length ? 'That node is not expanded (it shows a +). Select a node that shows a −, then collapse.' : 'Nothing is expanded yet. Double-click a node (it shows a +) to expand it; it then shows a −.');
    open.forEach(collapse);
    relayout(true); afterChange(); showPanel();
  };

  async function between() {
    const ids = cy.nodes(':selected').map(n => n.id());
    if (ids.length < 2) return toast('Select two or more nodes first.');
    try {
      const g = await api('POST', `/api/connections/${connId}/graph/between`, { ids });
      add(g, null); relayout(true); afterChange();
      showPanel(g.rels);
      toast(g.rels.length ? `${g.rels.length} relationship${g.rels.length === 1 ? '' : 's'} between the selected nodes` : 'No direct relationship between the selected nodes');
    } catch (e) { fail(e); }
  }

  // ---- panels ----------------------------------------------------------------------
  const nameOf = id => cy.getElementById(id).data('name') || id;

  function overview() {
    const nodes = cy.nodes(), edges = cy.edges();
    const byType = {};
    edges.forEach(e => { byType[e.data('type')] = (byType[e.data('type')] || 0) + 1; });
    return h('div', { class: 'stack', style: 'gap:8px' },
      h('h4', { style: 'margin:0' }, 'The graph'),
      h('p', { class: 'small muted', style: 'margin:0' }, `${nodes.length} node${nodes.length === 1 ? '' : 's'}, ${edges.length} relationship${edges.length === 1 ? '' : 's'}${run.graph.truncated ? ' · the answer was larger than the view, so only the first part is drawn' : ''}.`),
      h('ul', { class: 'small', style: 'margin:0;padding-left:18px' }, Object.entries(byType).sort((a, b) => b[1] - a[1]).map(([t, c]) => h('li', {}, h('b', {}, t), ` × ${c}`))),
      h('p', { class: 'small muted', style: 'margin:0' }, 'Click a node or a line to see all its properties. Shift-click or drag a box to select several. Double-click a node to expand it (show what it is connected to); double-click again to collapse. A + before a name means it can be expanded; a − means it is expanded.'));
  }

  function nodeCard(n, open) {
    const d = details.get(n.id());
    return h('details', { class: 'kg-card', open: open || undefined },
      h('summary', {}, h('span', { class: 'kg-dot', style: `background:${colourOf(n.data('kind'))}` }), h('b', {}, n.data('name')), ' ',
        (n.data('labels') || []).map(l => h('span', { class: 'badge' }, l))),
      h('div', { class: 'small dim', style: 'margin:2px 0' }, `id ${n.id()}`),
      propsTable(n.data('props')),
      d ? h('div', { class: 'small', style: 'margin-top:6px' }, h('b', {}, 'Relationships: '),
        d.length ? d.map(x => h('span', { class: 'badge', title: 'outgoing / incoming' }, `${x.type} ${x.out ? '→' + x.out : ''}${x.out && x.in ? ' ' : ''}${x.in ? '←' + x.in : ''}`)) : 'none') : null,
      live ? h('div', { class: 'row', style: 'margin-top:6px' },
        h('button', { class: 'btn sm', onclick: () => expand([n.id()]) }, '＋ Expand'),
        n.hasClass('expanded') ? h('button', { class: 'btn sm', onclick: () => { collapse(n.id()); relayout(); afterChange(); showPanel(); } }, '− Collapse') : null) : null);
  }

  function edgeCard(e) {
    return h('details', { class: 'kg-card', open: true },
      h('summary', {}, h('b', {}, e.data('type')), ' ', h('span', { class: 'small' }, `${nameOf(e.data('source'))} → ${nameOf(e.data('target'))}`)),
      h('div', { class: 'small dim', style: 'margin:2px 0' }, `relationship id ${e.id()}`),
      propsTable(e.data('props')));
  }

  function compareTable(nodes) {
    const keys = [...new Set(nodes.flatMap(n => Object.keys(n.data('props') || {})))].sort();
    if (!keys.length || nodes.length < 2) return null;
    return h('div', { class: 'tbl-wrap' }, h('table', { class: 'tbl kg-props' },
      h('thead', {}, h('tr', {}, h('th', {}, 'Property'), nodes.map(n => h('th', {}, short(n.data('name'), 14))))),
      h('tbody', {}, keys.map(k => h('tr', {}, h('th', { scope: 'row' }, k), nodes.map(n => h('td', {}, valueText((n.data('props') || {})[k]))))))));
  }

  let token = 0;
  async function showPanel(found) {
    const nodes = cy.nodes(':selected'), edges = cy.edges(':selected');
    if (!nodes.length && !edges.length) return fill(panel, overview());
    const me = ++token;
    const draw = () => {
      if (me !== token) return;
      const between = found || (nodes.length > 1 ? cy.edges().filter(e => nodes.contains(e.source()) && nodes.contains(e.target())).map(e => ({ id: e.id(), type: e.data('type'), start: e.data('source'), end: e.data('target'), props: e.data('props') })) : []);
      fill(panel,
        h('h4', { style: 'margin:0 0 6px' }, `${nodes.length ? nodes.length + ' node' + (nodes.length === 1 ? '' : 's') : ''}${nodes.length && edges.length ? ' and ' : ''}${edges.length ? edges.length + ' relationship' + (edges.length === 1 ? '' : 's') : ''} selected`),
        nodes.length > 1 ? h('div', { class: 'row wrap', style: 'margin-bottom:8px' }, live ? h('button', { class: 'btn sm', onclick: between_ }, 'Show relationships between them') : null,
          h('button', { class: 'btn sm', onclick: () => { cy.fit(nodes, 40); } }, 'Zoom to selection')) : null,
        nodes.length > 1 ? h('div', {}, h('h5', { style: 'margin:6px 0 4px' }, 'Compared'), compareTable(nodes.toArray()) || h('p', { class: 'small dim' }, 'No properties to compare.')) : null,
        between.length ? h('div', {}, h('h5', { style: 'margin:8px 0 4px' }, `Relationships between the selected nodes (${between.length})`),
          between.map(r => h('details', { class: 'kg-card', open: true }, h('summary', {}, h('b', {}, r.type), ' ', h('span', { class: 'small' }, `${nameOf(r.start)} → ${nameOf(r.end)}`)), propsTable(r.props)))) : null,
        edges.map(edgeCard),
        h('div', {}, nodes.length > 1 ? h('h5', { style: 'margin:8px 0 4px' }, 'Each node') : null, nodes.map(n => nodeCard(n, nodes.length <= 3))));
    };
    draw();
    const need = nodes.filter(n => !details.has(n.id())).map(n => n.id());
    if (live && need.length) {
      try {
        const d = await api('POST', `/api/connections/${connId}/graph/details`, { ids: need });
        for (const n of d.nodes) {                              // the full property list (the answer may have returned only some)
          details.set(n.id, n.degree || []);
          const node = cy.getElementById(n.id);
          if (node.nonempty()) node.data('props', n.props);
        }
        draw();
      } catch { /* the panel already shows what the answer carried */ }
    }
  }
  const between_ = () => between();

  function drawLegend() {
    const labels = [...new Set(cy.nodes().map(n => n.data('kind')))].sort();
    fill(legend, h('span', { class: 'small muted' }, 'Node types:'), labels.map(l => h('button', {
      class: 'chip kg-chip' + (hidden.has(l) ? ' off' : ''), title: 'Show / hide this type', 'aria-pressed': String(!hidden.has(l)),
      onclick: () => { hidden.has(l) ? hidden.delete(l) : hidden.add(l); applyHidden(); drawLegend(); } },
      h('span', { class: 'kg-dot', style: `background:${colourOf(l)}` }), l)));
  }
  const applyHidden = () => cy.nodes().forEach(n => { n.style('display', hidden.has(n.data('kind')) ? 'none' : 'element'); });
  const afterChange = () => { applyHidden(); drawLegend(); fill(status, `${cy.nodes().length} nodes · ${cy.edges().length} relationships`); };

  // ---- toolbar ---------------------------------------------------------------------
  const layouts = [['cose', 'Force'], ['concentric', 'Rings'], ['breadthfirst', 'Tree'], ['circle', 'Circle'], ['grid', 'Grid']];
  const layoutSel = h('select', { 'aria-label': 'Layout', onchange: e => { layoutName = e.target.value; relayout(true); } }, layouts.map(([v, l]) => h('option', { value: v, selected: v === layoutName }, l)));
  fill(bar,
    live ? h('button', { class: 'btn sm', title: 'Show what the selected nodes are connected to', onclick: () => { const ids = cy.nodes(':selected').map(n => n.id()); ids.length ? expand(ids) : toast('Select one or more nodes first.'); } }, '＋ Expand') : null,
    live ? h('button', { class: 'btn sm', title: 'Remove what an expanded node brought in', onclick: collapseSel }, '− Collapse') : null,
    live ? h('button', { class: 'btn sm', title: 'Show the relationships between the selected nodes', onclick: between_ }, '⇄ Relationships') : null,
    h('button', { class: 'btn sm', onclick: () => cy.fit(undefined, 30) }, 'Fit'),
    h('button', { class: 'btn sm', title: 'Back to the nodes of the answer', onclick: reset }, 'Reset'),
    h('label', { class: 'small muted row', style: 'gap:4px' }, 'Layout', layoutSel),
    h('button', { class: 'btn sm', onclick: () => { const d = cy.png({ full: true, scale: 2, bg: theme() === 'dark' ? '#1c1c1a' : '#ffffff' }); fetch(d).then(r => r.blob()).then(b => download(`graph-${run.id || 'answer'}.png`, b)); } }, 'Image (PNG)'),
    h('span', { class: 'spacer' }), status);

  function reset() {
    cy.elements().remove(); cy.add([...run.graph.nodes.map(n => ({ group: 'nodes', data: nodeData(n) })), ...run.graph.rels.map(r => ({ group: 'edges', data: edgeData(r) }))].filter(x => x.group === 'nodes' || (orig.has(x.data.source) && orig.has(x.data.target))));
    hidden.clear(); relayout(true); afterChange(); showPanel();
  }

  // ---- start -----------------------------------------------------------------------
  function start() {
    if (cy || !canvas.isConnected) return;
    if (typeof cytoscape !== 'function') { fill(canvas, h('p', { class: 'banner bad' }, 'The graph library did not load.')); return; }
    const text = getComputedStyle(el).color;
    const dark = theme() === 'dark', line = dark ? '#8d8c83' : '#8a8982';
    cy = cytoscape({
      container: canvas, boxSelectionEnabled: true, wheelSensitivity: 0.25, minZoom: 0.1, maxZoom: 3,
      elements: [], style: [
        { selector: 'node', style: { shape: 'ellipse', width: 118, height: 118, 'background-color': dark ? '#1c1c1a' : '#ffffff', 'background-image': n => nodeFace(n, live ? (n.hasClass('expanded') ? '− ' : '+ ') : '', dark),
          'background-fit': 'contain', 'background-clip': 'none', 'background-image-containment': 'over', 'border-width': 2.5, 'border-color': dark ? '#4a4a44' : '#d3d7de', label: '' } },
        { selector: 'node.expanded', style: { 'border-style': 'double', 'border-width': 6 } },
        { selector: 'node:selected', style: { 'border-color': '#ffb000', 'border-width': 4, 'overlay-opacity': 0 } },
        { selector: 'edge', style: { width: 1.5, 'line-color': line, 'target-arrow-color': line, 'target-arrow-shape': 'triangle', 'arrow-scale': 1.1, 'curve-style': 'bezier', 'loop-direction': '-90deg', 'loop-sweep': '40deg', label: e => String(e.data('label')).toUpperCase(),
          'font-size': 10, 'font-weight': 600, 'letter-spacing': 0.6, color: dark ? '#c3c2b7' : '#4b5563', 'text-rotation': 'none', 'text-background-color': dark ? '#222220' : '#ffffff', 'text-background-opacity': 1, 'text-background-shape': 'roundrectangle',
          'text-background-padding': 4, 'text-border-width': 1, 'text-border-opacity': 1, 'text-border-style': 'solid', 'text-border-color': dark ? '#46463f' : '#cfd4dc' } },
        { selector: 'edge:selected', style: { 'line-color': '#ffb000', 'target-arrow-color': '#ffb000', width: 3 } },
      ] });
    cy.add([...run.graph.nodes.map(n => ({ group: 'nodes', data: nodeData(n) })), ...run.graph.rels.map(r => ({ group: 'edges', data: edgeData(r) }))]);
    relayout(true);
    cy.on('select unselect', () => { clearTimeout(cy._t); cy._t = setTimeout(() => showPanel(), 60); });
    let lastTap = { id: '', at: 0 };                               // Cytoscape has no double-click event: two taps on a node within 400 ms
    cy.on('tap', 'node', e => {
      const n = e.target, now = Date.now();
      if (lastTap.id === n.id() && now - lastTap.at < 400) {
        lastTap = { id: '', at: 0 };
        if (n.hasClass('expanded')) { collapse(n.id()); relayout(true); afterChange(); showPanel(); } else if (live) expand([n.id()]);
      } else lastTap = { id: n.id(), at: now };
    });
    afterChange(); showPanel();
    const ro = new ResizeObserver(() => { if (cy && canvas.clientWidth > 0) { cy.resize(); cy.fit(undefined, 30); } }); ro.observe(canvas); cy._ro = ro;
  }
  // the canvas needs a size before Cytoscape starts: wait until the card is in the page
  const wait = setInterval(() => { if (canvas.isConnected && canvas.clientWidth > 0) { clearInterval(wait); start(); } }, 50);
  const onTheme = () => { if (!el.isConnected) return window.removeEventListener('themechange', onTheme); if (cy) { cy.destroy(); cy = null; start(); } };
  window.addEventListener('themechange', onTheme);
  // the graph as drawn now (expanded nodes, positions, hidden types left out) for the PDF / image export
  const png = () => {
    if (!cy) return graphPicture(run);
    const vis = cy.nodes().filter(n => n.style('display') !== 'none'), pos = {};
    vis.forEach(n => { pos[n.id()] = { ...n.position() }; });
    return picture({ nodes: vis.map(n => ({ ...n.data(), expanded: n.hasClass('expanded') })), edges: cy.edges().filter(e => pos[e.data('source')] && pos[e.data('target')]).map(e => ({ ...e.data() })), pos }, colourOf);
  };
  el._cy = () => cy;                                               // lets the browser tests drive the graph
  return { el, png, destroy() { clearInterval(wait); window.removeEventListener('themechange', onTheme); cy?._ro?.disconnect(); cy?.destroy(); cy = null; } };
}
