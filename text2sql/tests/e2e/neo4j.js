// Neo4j (graph) data model: connect, ask in words, Graph / Table / Summary views, select nodes and relationships, expand and
// collapse, relationships between selected nodes, masked property, writes refused.
// Needs T2S_TEST_NEO4J (bolt URI of a server holding tests/neo4j_seed.cypher). Usage: node tests/e2e/neo4j.js <screenshot dir>
const { chromium } = require('playwright');
const OUT = process.argv[2], B = 'http://localhost:8010/', URI = process.env.T2S_TEST_NEO4J;
(async () => {
  const browser = await chromium.launch();
  const page = await (await browser.newContext({ viewport: { width: 1320, height: 960 } })).newPage(); page.setDefaultTimeout(15000);
  const errors = []; page.on('console', m => { if (m.type() === 'error' && !/40[13]/.test(m.text())) errors.push(m.text()); }); page.on('pageerror', e => errors.push('PAGEERROR ' + e.message));
  const call = (method, path, body) => page.evaluate(async ([m, u, b]) => (await fetch(u, { method: m, headers: { 'X-Requested-With': 'fetch', 'Content-Type': 'application/json' }, body: b ? JSON.stringify(b) : undefined })).json(), [method, path, body]);
  const step = async (name, fn) => { try { await fn(); console.log('ok  ', name); } catch (e) { console.log('FAIL', name, '-', e.message.split('\n')[0]); await page.screenshot({ path: `${OUT}/FAIL-${name.replace(/\W+/g, '_')}.png` }); } };
  await page.goto(B); await call('POST', '/api/auth/login', { email: 'admin@example.com', password: 'Admin-Passw0rd!' });
  await call('POST', '/api/admin/models', { name: 'Demo model', provider: 'openai_compatible', model_id: 'fake-1', base_url: 'http://127.0.0.1:8765/v1', is_default: true });
  let conn;
  const cy = fn => page.evaluate(fn);
  const status = () => page.locator('.kg .kg-bar > span.small').last().innerText();
  const clickNode = async (name, opts = {}) => {            // a real mouse click on the drawn node
    await page.locator('.kg-canvas').last().scrollIntoViewIfNeeded(); await page.waitForTimeout(250);
    const pos = await page.evaluate(n => { const c = document.querySelector('.kg')._cy(); const x = c.nodes().filter(e => e.data('name') === n)[0].renderedPosition(); const r = document.querySelector('.kg-canvas').getBoundingClientRect(); return { x: r.left + x.x, y: r.top + x.y }; }, name);
    if (opts.shift) await page.keyboard.down('Shift');
    await page.mouse.click(pos.x, pos.y, { clickCount: opts.double ? 2 : 1 });
    if (opts.shift) await page.keyboard.up('Shift');
    await page.waitForTimeout(250);
  };

  await step('a Neo4j data model is created from the form, tested and synced', async () => {
    await page.goto(B + '#/data'); await page.reload(); await page.waitForSelector('h1:has-text("Data models")');
    await page.click('button:has-text("Connect a data source")'); await page.waitForSelector('.modal');
    await page.locator('.modal select').first().selectOption('neo4j');
    await page.waitForSelector('.modal input[placeholder="neo4j://127.0.0.1:7687"]');
    await page.fill('.modal input[placeholder="neo4j://127.0.0.1:7687"]', URI);
    await page.locator('.modal label.field', { hasText: 'Name' }).first().locator('input').fill('Test graph');
    await page.locator('.modal').screenshot({ path: `${OUT}/neo4j-form.png` });
    await page.click('.modal footer .primary'); await page.waitForSelector('.card:has-text("Test graph")');
    conn = (await call('GET', '/api/connections')).find(c => c.name === 'Test graph');
    await call('PUT', '/api/connections/' + conn.id, { ...conn, masked_columns: ['salary'], config: { uri: URI } });
    await page.reload(); await page.waitForSelector('.card:has-text("Test graph")');
    const card = page.locator('.card', { hasText: 'Test graph' });
    await card.locator('button:has-text("Test connection")').click(); await page.waitForSelector('.card:has-text("Test graph") >> text=Connection successful');
    await card.locator('button:has-text("Sync schema")').click(); await page.waitForSelector('.card:has-text("Test graph") >> text=/\\d+ tables/');
  });

  await step('asking "who knows whom" opens the knowledge-graph view', async () => {
    await page.goto(B + '#/ask'); await page.reload(); await page.waitForSelector('.composer textarea');
    await page.selectOption('.ask-bar select >> nth=0', String(conn.id));
    await page.fill('.composer textarea', 'Show who knows whom'); await page.keyboard.press('Enter');
    await page.waitForSelector('.kg-canvas canvas', { timeout: 30000 });
    await page.waitForFunction(() => document.querySelector('.kg')?._cy()?.nodes().length === 3);
    if (!(await status()).includes('3 nodes · 3 relationships')) throw new Error('status ' + await status());
    await page.waitForSelector('.kg-panel h4:has-text("The graph")');
    await page.locator('.run').last().screenshot({ path: `${OUT}/neo4j-graph.png` });
  });

  await step('clicking a node shows all its properties (masked ones hidden) and its relationships', async () => {
    await clickNode('Ann');
    await page.waitForSelector('.kg-panel .kg-card:has-text("Ann")'); await page.waitForSelector('.kg-panel :text("WORKS_AT")');
    const t = await page.locator('.kg-panel').innerText();
    for (const w of ['Person', 'born', '1980', 'KNOWS', 'WORKS_AT', '••••••']) if (!t.includes(w)) throw new Error('missing ' + w + ' in ' + t.slice(0, 300));
    if (t.includes('90000')) throw new Error('masked salary shown');
    await page.locator('.kg').screenshot({ path: `${OUT}/neo4j-node.png` });
  });

  await step('clicking a relationship shows its type and all its properties', async () => {
    await page.locator('.kg-canvas').last().scrollIntoViewIfNeeded(); await page.waitForTimeout(250);
    const pos = await page.evaluate(() => { const c = document.querySelector('.kg')._cy(); const e = c.edges().filter(x => x.data('props').how)[0]; const m = e.renderedMidpoint(); const r = document.querySelector('.kg-canvas').getBoundingClientRect(); return { x: r.left + m.x, y: r.top + m.y }; });
    await page.mouse.click(pos.x, pos.y); await page.waitForSelector('.kg-panel summary:has-text("KNOWS")');
    const t = await page.locator('.kg-panel').innerText();
    for (const w of ['Ann → Bob', 'since', '2015', 'how', 'college']) if (!t.includes(w)) throw new Error('missing ' + w + ' in ' + t.slice(0, 300));
  });

  await step('several nodes: compared side by side, with the relationships between them', async () => {
    await clickNode('Ann'); await clickNode('Bob', { shift: true });
    await page.waitForSelector('.kg-panel h4:has-text("2 nodes selected")').catch(async e => { throw new Error('selected: ' + await page.evaluate(() => document.querySelector('.kg')._cy().nodes(':selected').map(n => n.data('name')).join(',')) + ' / ' + (await page.locator('.kg-panel').innerText()).slice(0, 80)); });
    const t = await page.locator('.kg-panel').innerText();
    for (const w of ['Compared', 'Property', 'Ann', 'Bob', 'Relationships between the selected nodes (1)', 'KNOWS']) if (!t.includes(w)) throw new Error('missing ' + w + ' in ' + t.slice(0, 400));
    await page.locator('.kg').screenshot({ path: `${OUT}/neo4j-multi.png` });
  });

  await step('a click only selects; Expand adds the neighbours of a node and Collapse removes them again', async () => {
    await page.click('.kg button:text-is("Reset")'); await page.waitForTimeout(400);
    await clickNode('Cara'); await page.waitForTimeout(500);
    if (await page.evaluate(() => document.querySelector('.kg')._cy().nodes().filter(n => n.data('name') === 'Globex').length) !== 0) throw new Error('a click alone must not expand');
    await page.click('.kg .kg-bar button:has-text("Expand")');
    await page.waitForFunction(() => document.querySelector('.kg')._cy().nodes().filter(n => n.data('name') === 'Globex').length === 1, null, { timeout: 8000 });
    if (!(await status()).includes('4 nodes')) throw new Error('after expand: ' + await status());
    const lab = n => page.evaluate(x => document.querySelector('.kg')._cy().nodes().filter(e => e.data('name') === x)[0].renderedStyle('background-image'), n).then(u => decodeURIComponent(u.replace(/^.*?utf8,/, '').replace(/"\)?$/, '')).match(/font-weight="700"[^>]*>([^<]*)</)?.[1] ?? '');
    if (!(await lab('Cara')).startsWith('− ') || !(await lab('Ann')).startsWith('+ ')) throw new Error('markers: ' + await lab('Cara') + ' / ' + await lab('Ann'));
    await page.locator('.kg-canvas').click({ position: { x: 5, y: 5 } }); await page.click('.kg button:has-text("Collapse")');
    await page.waitForSelector('.toast:has-text("shows a")', { timeout: 5000 });
    await page.locator('.kg').screenshot({ path: `${OUT}/neo4j-expanded.png` });
    await clickNode('Cara'); await page.click('.kg .kg-bar button:has-text("Collapse")');
    await page.waitForFunction(() => document.querySelector('.kg')._cy().nodes().filter(n => n.data('name') === 'Globex').length === 0, null, { timeout: 8000 });
    if (!(await status()).includes('3 nodes')) throw new Error('after collapse: ' + await status());
  });

  await step('Table and Summary views show the same answer; node cells read as labels', async () => {
    await page.click('.run button:text-is("Table")'); await page.waitForSelector('.run table.tbl');
    const t = await page.locator('.run table.tbl').last().innerText();
    if (!t.includes('Person') || !t.includes('KNOWS') || t.includes('"props"')) throw new Error('table: ' + t.slice(0, 300));
    await page.locator('.run').last().screenshot({ path: `${OUT}/neo4j-table.png` });
    await page.click('.run button:text-is("Summary")'); await page.waitForSelector('.run .bul');
  });

  await step('a question that would write is refused and the graph is unchanged', async () => {
    await page.fill('.composer textarea', 'delete everything'); await page.keyboard.press('Enter');
    await page.waitForSelector('.banner.bad:has-text("not allowed")', { timeout: 30000 });
    await page.screenshot({ path: `${OUT}/neo4j-blocked.png` });
    const r = await call('POST', `/api/connections/${conn.id}/cypher`, { cypher: 'MATCH (p:Person) RETURN count(p) AS n' });
    if (r.rows[0][0] !== 3) throw new Error('graph changed: ' + JSON.stringify(r));
  });

  await step('Cypher typed into the Ask box runs without the AI model, as Cypher', async () => {
    await page.fill('.composer textarea', 'MATCH (p:Person)-[r:WORKS_AT]->(c:Company) RETURN p, r, c'); await page.keyboard.press('Enter');
    await page.waitForFunction(() => document.querySelectorAll('.kg').length >= 1 && [...document.querySelectorAll('.run')].some(r => r.innerText.includes('Typed by you')), null, { timeout: 30000 });
    const t = await page.locator('.run').last().innerText();
    for (const w of ['Typed by you', 'Edit Cypher', 'Is this Cypher correct?']) if (!t.includes(w)) throw new Error('missing ' + w);
    if (t.includes('Add to a report')) throw new Error('graph answers must not offer reports');
    await page.locator('.run').last().screenshot({ path: `${OUT}/neo4j-typed.png` });
  });

  await step('the graph opens on the first node and what it touches; Expand on a selected node shows what it touches; the legend names the colours', async () => {
    const st = () => page.locator('.run').last().locator('.kg-bar > span.small').last().innerText();
    const names = () => page.evaluate(() => document.querySelector('.run:last-child .kg, .kg')._cy && [...document.querySelectorAll('.kg')].pop()._cy().nodes().filter(n => n.style('display') !== 'none').map(n => n.data('name')).sort().join(','));
    await page.waitForFunction(() => { const k = [...document.querySelectorAll('.kg')].pop(); return k && k._cy() && k._cy().nodes().length === 5; });
    if (!(await st()).startsWith('2 of 5 nodes shown')) throw new Error('first view: ' + await st());
    if (await names() !== 'Acme,Ann') throw new Error('first view shows ' + await names());
    const pos = n => page.evaluate(x => { const k = [...document.querySelectorAll('.kg')].pop(); const p = k._cy().nodes().filter(e => e.data('name') === x)[0].renderedPosition(); const r = k.querySelector('.kg-canvas').getBoundingClientRect(); return { x: r.left + p.x, y: r.top + p.y }; }, n);
    await page.locator('.run').last().locator('.kg-canvas').scrollIntoViewIfNeeded(); await page.waitForTimeout(700);
    const p = await pos('Acme'); await page.mouse.move(p.x, p.y); await page.mouse.click(p.x, p.y); await page.waitForTimeout(600);
    if ((await st()).startsWith('3 of 5')) throw new Error('a click alone must not expand');
    await page.locator('.run').last().locator('.kg-bar button:has-text("Expand")').click();
    await page.waitForFunction(() => [...document.querySelectorAll('.kg')].pop()._cy().nodes().filter(n => n.style('display') !== 'none').length === 3, null, { timeout: 8000 });
    if (await names() !== 'Acme,Ann,Bob') throw new Error('after the click: ' + await names());
    const legend = await page.locator('.run').last().locator('.kg-legend').innerText();
    if (!/Person/.test(legend) || !/Company/.test(legend)) throw new Error('legend: ' + legend);
    const colours = await page.evaluate(() => { const c = [...document.querySelectorAll('.kg')].pop()._cy(); return [...new Set(c.nodes().map(n => n.style('border-color')))].length; });
    if (colours < 2) throw new Error('node types share one colour');
    const box = await page.evaluate(() => { const k = [...document.querySelectorAll('.kg')].pop(); const a = k.querySelector('.kg-legend').getBoundingClientRect(), b = k.querySelector('.kg-canvas').getBoundingClientRect(), st = k.querySelector('.kg-stage').getBoundingClientRect(); return a.left >= st.left && a.right <= st.right && a.bottom <= b.top + 1; });
    if (!box) throw new Error('the legend is not in a strip above the nodes');
    await page.locator('.run').last().locator('.kg').screenshot({ path: `${OUT}/neo4j-graph-hops.png` });
    await page.locator('.run').last().locator('button:text-is("Show all")').click(); await page.waitForTimeout(300);
    if (!(await st()).startsWith('5 nodes')) throw new Error('show all: ' + await st());
  });

  await step('PDF report of a graph answer holds the graph picture and the table, not a chart', async () => {
    const run = page.locator('.run').last();
    for (const view of ['graph', 'table']) {
      if (view === 'table') { await run.locator('button:text-is("Table")').click(); await page.waitForSelector('.run table.tbl'); }
      await run.locator('button:has-text("Export")').click();
      const [dl] = await Promise.all([page.waitForEvent('download', { timeout: 30000 }), run.locator('.pop button:text-is("PDF report")').click()]);
      const file = `${OUT}/neo4j-${view}.pdf`; await dl.saveAs(file);
      require('child_process').execSync(`pdftoppm -r 70 -png "${file}" "${OUT}/neo4j-pdf-${view}"`);
      const txt = require('child_process').execSync(`pdftotext -layout "${file}" -`).toString();
      const imgs = require('child_process').execSync(`pdfimages -list "${file}" | tail -n +3 | wc -l`).toString().trim();
      if (!txt.includes('Graph') || !txt.includes('Table') || !txt.includes('Cypher') || txt.includes('"props"') || !txt.includes('(Person)')) throw new Error(view + ' pdf text: ' + txt.slice(0, 600));
      if (Number(imgs) < 1) throw new Error('no graph picture in the PDF (' + view + ')');
    }
  });

  await step('a Cypher answer made of plain values can be shown as a graph', async () => {
    await page.fill('.composer textarea', 'MATCH (p:Person)-[:WORKS_AT]->(c:Company) RETURN p.name AS person, c.name AS company'); await page.keyboard.press('Enter');
    await page.waitForFunction(() => [...document.querySelectorAll('.run')].some(r => r.innerText.includes('company') && r.innerText.includes('Show as graph')), null, { timeout: 30000 });
    if (await page.locator('.run').last().locator('.kg').count()) throw new Error('a values-only answer must not open as a graph');
    await page.locator('.run').last().locator('button:has-text("Show as graph")').click();
    await page.click('.modal button:text-is("Show graph")');
    await page.waitForFunction(() => { const c = [...document.querySelectorAll('.kg')].pop()?._cy?.(); return c && c.nodes().length === 5 && c.edges().length === 3; }, null, { timeout: 10000 });
    await page.locator('.run').last().screenshot({ path: `${OUT}/neo4j-from-table.png` });
  });

  await step('the result can be shown on the full screen and its graph still works there', async () => {
    await page.goto(B + '#/ask'); await page.reload();
    await page.fill('.composer textarea', 'who knows whom'); await page.keyboard.press('Enter');
    await page.waitForFunction(() => [...document.querySelectorAll('.run')].some(r => r.querySelector('.kg')), null, { timeout: 30000 });
    const run = page.locator('.run').last();
    await page.waitForFunction(() => document.querySelectorAll('.run')[document.querySelectorAll('.run').length - 1].querySelector('.kg')?._cy?.()?.nodes().length === 3);
    await run.locator('.maxbtn').click(); await page.waitForSelector('.maxed .kg');
    const h = await page.locator('.maxed .kg-canvas').evaluate(e => e.getBoundingClientRect().height);
    if (h < 560) throw new Error('graph did not grow: ' + h);
    await page.waitForTimeout(400);
    await page.screenshot({ path: `${OUT}/neo4j-fullscreen.png` });
    const pos = await page.evaluate(() => { const c = document.querySelector('.maxed .kg')._cy(); const x = c.nodes().filter(e => e.data('name') === 'Cara')[0].renderedPosition(); const r = document.querySelector('.maxed .kg-canvas').getBoundingClientRect(); return { x: r.left + x.x, y: r.top + x.y }; });
    await page.mouse.click(pos.x, pos.y); await page.waitForTimeout(300); await page.click('.maxed .kg-bar button:has-text("Expand")');
    await page.waitForFunction(() => document.querySelector('.maxed .kg')._cy().nodes().filter(n => n.data('name') === 'Globex').length === 1, null, { timeout: 8000 });
    await page.keyboard.press('Escape'); await page.waitForFunction(() => !document.querySelector('.maxed'));
  });

  await step('a report and a dashboard can hold the graph; PDF, Excel and CSV show it readably', async () => {
    await page.goto(B + '#/history'); await page.reload(); await page.waitForSelector('table.tbl');
    await page.locator('tr', { has: page.locator('td.clip:text-is("who knows whom")') }).first().locator('input[type=checkbox]').check();
    await page.locator('button:has-text("Generate report")').click(); await page.waitForSelector('.modal .bi-pick-row');
    await page.fill('.modal input[placeholder^="e.g. Sales, Profitability"]', 'People graph review');
    await page.click('.modal footer .primary'); await page.waitForSelector('.modal .bi-report .bi-graph .kg', { timeout: 30000 });
    await page.waitForFunction(() => document.querySelector('.modal .bi-graph .kg')?._cy?.()?.nodes().length === 3);
    await page.click('.modal footer button:has-text("Save report")'); await page.waitForSelector('.page-head button:has-text("Versions")');
    await page.waitForSelector('.bi-report .bi-graph .kg-canvas'); await page.waitForTimeout(800);
    const cell = page.locator('.bi-cell', { has: page.locator('.bi-graph') }).first();
    await cell.locator('.maxbtn').click(); await page.waitForSelector('.bi-cell.maxed .kg');
    await page.waitForTimeout(500); await page.screenshot({ path: `${OUT}/neo4j-report-fullscreen.png` });
    if (!(await page.locator('.bi-cell.maxed .kg-bar button:has-text("Expand")').count())) throw new Error('expand is not offered in the report graph');
    await page.keyboard.press('Escape'); await page.waitForFunction(() => !document.querySelector('.maxed'));
    await page.screenshot({ path: `${OUT}/neo4j-report.png` });
    const get = async label => {
      await page.click('.page-head .menu > button'); await page.waitForTimeout(150);
      const [dl] = await Promise.all([page.waitForEvent('download'), page.locator('.page-head .menu .pop button', { hasText: label }).first().click()]);
      return { name: dl.suggestedFilename(), path: await dl.path() };
    };
    const pdf = await get('PDF'), fs = require('fs'), cp = require('child_process');
    fs.copyFileSync(pdf.path, `${OUT}/neo4j-report.pdf`);
    cp.execSync(`pdftoppm -r 60 -png "${OUT}/neo4j-report.pdf" "${OUT}/neo4j-report-pdf"`);
    if (Number(cp.execSync(`pdfimages -list "${OUT}/neo4j-report.pdf" | tail -n +3 | wc -l`).toString().trim()) < 1) throw new Error('no graph picture in the report PDF');
    const csv = await get('CSV'); const text = fs.readFileSync(csv.path, 'utf8');
    if (!text.includes('(Person)') || text.includes('"props"')) throw new Error('csv: ' + text.slice(0, 200));
  });

  await step('New dashboard > Propose with AI accepts a Neo4j data model', async () => {
    await page.goto(B + '#/reports'); await page.reload(); await page.click('button:has-text("New dashboard")');
    await page.waitForSelector('.modal textarea');
    await page.fill('.modal textarea', 'Analyse who knows whom and where people work');
    await page.locator('.modal .dash-models label.check', { hasText: 'graph' }).first().locator('input').check();
    await page.click('.modal button:has-text("Propose")');
    await page.waitForSelector('.modal .dash-proposal, .modal button:has-text("Build")', { timeout: 30000 });
    if (await page.locator('.toast.bad').count()) throw new Error('refused: ' + await page.locator('.toast.bad').first().innerText());
    await page.screenshot({ path: `${OUT}/neo4j-new-dashboard.png` });
  });

  await step('a dashboard and a report made with the assistant can be deleted', async () => {
    await page.goto(B + '#/reports'); await page.reload();
    const before = await page.locator('.report-card, .card.report').count().catch(() => 0);
    const list = await page.evaluate(async () => (await (await fetch('/api/reports')).json()).filter(r => r.kind === 'bi' && r.mine).map(r => r.id));
    if (!list.length) throw new Error('no assistant report to delete');
    await page.goto(B + '#/reports/' + list[0]); await page.waitForSelector('button:has-text("Delete")');
    await page.screenshot({ path: `${OUT}/neo4j-delete-button.png` });
    await page.click('button:has-text("Delete")');
    await page.waitForSelector('.modal button:has-text("Delete")');
    await page.screenshot({ path: `${OUT}/neo4j-delete-confirm.png` });
    await page.click('.modal button:has-text("Delete")');
    await page.waitForFunction(() => location.hash === '#/reports');
    const left = await page.evaluate(async () => (await (await fetch('/api/reports')).json()).map(r => r.id));
    if (left.includes(list[0])) throw new Error('still listed');
  });

  await step('dashboard editor header is tidy and a filter on a graph property lists its values', async () => {
    await page.goto(B + '#/reports'); await page.reload(); await page.click('button:has-text("New dashboard")');
    await page.waitForSelector('.modal textarea');
    await page.click('.modal button:has-text("Build it by hand")');
    await page.waitForSelector('button:has-text("Tidy layout")');
    await page.screenshot({ path: `${OUT}/neo4j-editor-header.png` });
    const conn = await page.evaluate(async () => (await (await fetch('/api/connections')).json()).find(c => c.db_type === 'neo4j').id);
    const vals = await page.evaluate(async id => (await (await fetch('/api/bi/filter-values', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'fetch' }, body: JSON.stringify({ kind: 'values', links: [{ source_id: id, table: 'Person', column: 'name' }] }) })).json()), conn);
    if (!vals.values || vals.values.length < 3) throw new Error('no values: ' + JSON.stringify(vals));
  });

  let bankConn = null;
  await step('a bank demo graph: syncing adds a chat with the forecast, churn, spend, segments and anomaly answers; the chat opens with them', async () => {
    if (!process.env.T2S_TEST_NEO4J_BANK) return console.log('     (skipped: T2S_TEST_NEO4J_BANK not set)');
    const made = await page.evaluate(async uri => {
      const sleep = ms => new Promise(r => setTimeout(r, ms));
      const h = { 'X-Requested-With': 'fetch', 'Content-Type': 'application/json' };
      const c = await (await fetch('/api/connections', { method: 'POST', headers: h, body: JSON.stringify({ name: 'Bank risk graph', db_type: 'neo4j', config: { uri } }) })).json();
      const sync = await (await fetch(`/api/connections/${c.id}/sync`, { method: 'POST', headers: h })).json();
      let conv = null;
      for (let i = 0; i < 90 && !conv; i++) { await sleep(500); conv = (await (await fetch('/api/chat/conversations')).json()).find(x => x.connection_id === c.id); }
      return { sync, conv };
    }, URI);
    if (!made.conv || !/demo chat/.test(made.sync.note || '')) throw new Error('no demo chat: ' + JSON.stringify(made));
    bankConn = made.conv.connection_id;
    await page.goto(B + '#/ask/' + made.conv.id); await page.reload(); await page.waitForSelector('.run', { timeout: 20000 });
    await page.waitForFunction(() => document.querySelectorAll('.run').length >= 10, null, { timeout: 30000 });
    const text = await page.locator('.thread').innerText();
    for (const w of ['Forecast', 'churn', 'Segment', 'unusual']) if (!text.includes(w)) throw new Error('missing ' + w);
    await page.locator('.run').nth(1).scrollIntoViewIfNeeded();
    await page.screenshot({ path: `${OUT}/neo4j-demo-chat-churn.png` });
    await page.locator('.run').nth(0).scrollIntoViewIfNeeded();
    await page.screenshot({ path: `${OUT}/neo4j-demo-chat-forecast.png` });
  });

  const skipBank = () => !process.env.T2S_TEST_NEO4J_BANK || !bankConn;
  await step('Training > Relationships on a graph shows its labels, relationship types and their properties', async () => {
    if (skipBank()) return console.log('     (skipped: no bank graph)');
    await page.goto(B + '#/training/' + bankConn); await page.reload(); await page.waitForSelector('.tabs');
    await page.click('.tabs button:has-text("Relationships")'); await page.waitForSelector('.kg .kg-canvas');
    await page.waitForFunction(() => { const k = document.querySelector('.kg'); return k && k._cy && k._cy() && k._cy().nodes().length >= 5 && k._cy().edges().length >= 5; }, null, { timeout: 15000 });
    const t = await page.locator('.kg').innerText();
    for (const w of ['OWNS', 'MADE', 'REFERRED', 'USES', 'Relationship type', 'Properties', 'Customer', 'Transaction']) if (!t.includes(w)) throw new Error('missing ' + w);
    const pos = await page.evaluate(() => { const k = document.querySelector('.kg'); const p = k._cy().nodes().filter(e => e.data('name') === 'Transaction')[0].renderedPosition(); const r = k.querySelector('.kg-canvas').getBoundingClientRect(); return { x: r.left + p.x, y: r.top + p.y }; });
    await page.mouse.click(pos.x, pos.y); await page.waitForSelector('.kg-panel:has-text("amount")');
    await page.locator('.kg').screenshot({ path: `${OUT}/neo4j-training-model.png` });
  });

  await step('Training > Documentation holds the Bank risk notes', async () => {
    if (skipBank()) return console.log('     (skipped: no bank graph)');
    await page.goto(B + '#/training/' + bankConn); await page.reload(); await page.waitForSelector('.tabs');
    await page.click('.tabs button:has-text("Documentation")'); await page.waitForSelector('text=Bank risk graph - overview');
    const t = await page.locator('main, .main').first().innerText();
    for (const w of ['Node labels and what they mean', 'Relationship types and how to join them', 'Business rules', 'Known patterns in the data']) if (!t.includes(w)) throw new Error('missing ' + w);
    await page.screenshot({ path: `${OUT}/neo4j-training-docs.png` });
  });

  await step('Training > Measures on a graph asks for Cypher, offers its labels and functions, checks and tries an expression', async () => {
    if (skipBank()) return console.log('     (skipped: no bank graph)');
    await page.goto(B + '#/training/' + bankConn); await page.reload(); await page.waitForSelector('.tabs');
    await page.click('.tabs button:has-text("Measures")'); await page.click('button:has-text("Add measure")'); await page.waitForSelector('.modal');
    if (!(await page.locator('.modal').innerText()).includes('How to compute it in Cypher')) throw new Error('the form still says SQL');
    await page.click('.modal button:has-text("Expression builder")'); await page.waitForSelector('.modal .xb-grid');
    const bt = await page.locator('.modal .xb').innerText();
    for (const w of ['Cypher (Neo4j)', 'Transaction', 'stDev', 'date.truncate', 'Safe ratio']) if (!bt.includes(w)) throw new Error('builder lacks ' + w);
    const ta = page.locator('.modal textarea[placeholder="sum(Transaction.amount)"]'); await ta.fill("sum(CASE WHEN Transaction.status = 'Settled' THEN Transaction.amount ELSE 0 END)");
    await page.click('.modal button:has-text("Check")'); await page.waitForSelector('.modal .banner.good:has-text("Valid expression")');
    await page.click('.modal button:has-text("Try on the data")'); await page.waitForSelector('.modal .xb-trial');
    if (!/\d/.test(await page.locator('.modal .xb-trial').innerText())) throw new Error('no figure');
    await ta.fill('sum(Transaction.nope)'); await page.click('.modal button:has-text("Check")'); await page.waitForSelector('.modal .banner.warn:has-text("not a property of Transaction")');
    await page.locator('.modal').screenshot({ path: `${OUT}/neo4j-training-measure.png` });
    await page.click('.modal button:has-text("Cancel")');
  });

  await step('History: filter by date, data source and person, and clear the filters', async () => {
    await page.goto(B + '#/history'); await page.reload(); await page.waitForSelector('.page-head h1:has-text("History")');
    await page.waitForSelector('table.tbl tbody tr');
    const rows = () => page.locator('table.tbl tbody tr:not(.group)').count();
    const all = await rows();
    if (!all) throw new Error('no history');
    await page.selectOption('select[aria-label="Data source"]', { label: 'Bank risk graph' }).catch(() => {});
    await page.waitForTimeout(500);
    const bank = await rows();
    if (process.env.T2S_TEST_NEO4J_BANK && !(bank > 0 && bank < all)) throw new Error(`data source filter: ${bank} of ${all}`);
    await page.fill('input[aria-label="From date"]', '2999-01-01'); await page.waitForTimeout(500);
    if (!(await page.locator('.empty:has-text("No questions match")').count())) throw new Error('a future start date should leave nothing');
    await page.click('button:text-is("Clear filters")'); await page.waitForTimeout(600);
    if (await rows() !== all) throw new Error('clearing the filters did not bring everything back');
    await page.selectOption('select[aria-label="User"]', { index: 1 }); await page.waitForTimeout(500);
    if (await rows() !== all) throw new Error('the person filter should keep your own questions');
    await page.screenshot({ path: `${OUT}/history-filters.png` });
  });

  console.log(errors.length ? 'console errors: ' + errors.join(' | ') : 'console errors: none');
  await browser.close();
})();
