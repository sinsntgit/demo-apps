// Dashboards: describe one (propose -> review -> build -> edit -> save), filters (suggest, pick, clear all, export with
// filters), and build one by hand by dragging answers onto the grid.
// Usage: node tests/e2e/dashboards.js <screenshot dir>
const { chromium } = require('playwright');
const OUT = process.argv[2], B = 'http://localhost:8010/';
(async () => {
  const browser = await chromium.launch();
  const page = await (await browser.newContext({ viewport: { width: 1440, height: 950 }, acceptDownloads: true })).newPage(); page.setDefaultTimeout(20000);
  const errors = []; page.on('console', m => { if (m.type() === 'error' && !/40[013]/.test(m.text())) errors.push(m.text()); }); page.on('pageerror', e => errors.push('PAGEERROR ' + e.message));
  const call = (method, path, body) => page.evaluate(async ([m, u, b]) => (await fetch(u, { method: m, headers: { 'X-Requested-With': 'fetch', 'Content-Type': 'application/json' }, body: b ? JSON.stringify(b) : undefined })).json(), [method, path, body]);
  const step = async (name, fn) => { try { await fn(); console.log('ok  ', name); } catch (e) { console.log('FAIL', name, '-', e.message.split('\n')[0]); await page.screenshot({ path: `${OUT}/FAIL-${name.replace(/\W+/g, '_')}.png`, fullPage: true }); } };
  await page.goto(B); await call('POST', '/api/auth/login', { email: 'admin@example.com', password: 'Admin-Passw0rd!' });
  const model = await call('POST', '/api/admin/models', { name: 'Demo model', provider: 'openai_compatible', model_id: 'fake-1', base_url: 'http://127.0.0.1:8765/v1', is_default: true });
  const conns = await call('GET', '/api/connections');
  const retail = conns.find(c => c.name === 'Sample: Retail sales');
  let dashId;

  await step('describe it: the AI proposes questions, verified ones marked, a new one marked "new"', async () => {
    await page.goto(B + '#/reports'); await page.reload();
    await page.click('button:has-text("New dashboard")');
    await page.fill('.modal textarea', 'Product analysis and revenue by region');
    await page.locator('.modal .dash-models label', { hasText: 'Sample: Retail sales' }).locator('input').check();
    await page.click('.modal button:has-text("Propose questions")');
    await page.waitForSelector('.modal .dash-proposal');
    const n = await page.locator('.modal .dash-proposal').count();
    const verified = await page.locator('.modal .dash-proposal .badge.good').count(), fresh = await page.locator('.modal .dash-proposal .badge.warn').count();
    if (n < 3 || !verified || fresh !== 1) throw new Error(`proposals ${n}, verified ${verified}, new ${fresh}`);
    await page.screenshot({ path: `${OUT}/dashboard-propose.png` });
  });

  await step('review and build: lands in the editor with tiles laid out', async () => {
    await page.locator('.modal .dash-proposal').last().locator('select').selectOption('donut');
    await page.click('.modal button:has-text("Build the dashboard")');
    await page.waitForURL(/new-dashboard/);
    await page.waitForSelector('.dash-canvas .bi-cell');
    const tiles = await page.locator('.dash-canvas .bi-cell').count();
    if (tiles < 3) throw new Error('tiles ' + tiles);
    if (!await page.locator('.dash-canvas .badge:has-text("Not yet verified")').count()) throw new Error('no "Not yet verified" tag');
    await page.screenshot({ path: `${OUT}/dashboard-editor.png`, fullPage: true });
  });

  await step('editor: change a tile width, then save; the saved dashboard opens with page tabs', async () => {
    const first = page.locator('.dash-canvas .bi-cell').first();
    const cid = await first.getAttribute('data-component');
    await first.locator('select[aria-label="Width"]').selectOption('12');
    await page.waitForFunction(id => document.querySelector(`[data-component="${id}"]`)?.classList.contains('span-12'), cid);
    await page.click('button:text-is("Save")');
    await page.waitForURL(/#\/reports\/\d+$/);
    dashId = Number(page.url().split('/').pop());
    await page.waitForSelector('.dash-page button:has-text("Refresh")');
    const tabs = await page.locator('.dash-tabs [role=tab]').allTextContents();
    if (!tabs.includes('Overview') || !tabs.includes('Details')) throw new Error('tabs ' + tabs);
    await page.click('.dash-tabs [role=tab]:text-is("Details")');
    await page.waitForSelector('.bi-cellbar');
    await page.click('.dash-tabs [role=tab]:text-is("Overview")');
    await page.screenshot({ path: `${OUT}/dashboard-view.png`, fullPage: true });
    const list = await call('GET', '/api/reports');
    if (list.find(r => r.id === dashId)?.layout !== 'dashboard') throw new Error('list does not mark it a dashboard');
  });

  await step('filters: suggested in the editor, picked on the dashboard, cleared again', async () => {
    await page.click('button:has-text("Edit")');
    await page.waitForSelector('.dash-canvas .bi-cell');
    await page.click('button:has-text("Filters (")');
    await page.click('.modal button:has-text("Suggest filters")');
    await page.waitForSelector('.modal .item:has-text("Region")');
    await page.click('.modal button:text-is("Done")');
    await page.click('button:text-is("Save")');
    await page.waitForSelector('.dash-page button:has-text("Refresh")');
    await page.waitForSelector('.dash-filters .dash-filter');
    const rows = () => page.evaluate(() => [...document.querySelectorAll('.bi-cell tbody tr')].map(r => r.textContent).join('|'));
    const before = await rows();
    const region = page.locator('.dash-filter', { hasText: 'Region' });
    await region.locator('summary').click();
    await region.locator('.dash-filter-list label').first().waitFor();
    await region.locator('.dash-filter-list input').first().check();
    await region.locator('button:text-is("Apply")').click();
    await page.waitForFunction(() => [...document.querySelectorAll('.dash-filter summary')].some(x => /^Region/.test(x.textContent) && !/All/.test(x.querySelector('b').textContent)));
    await page.waitForSelector('.dash-page button:has-text("Refresh")');
    const after = await rows();
    if (before === after) throw new Error('figures unchanged by the filter');
    await page.screenshot({ path: `${OUT}/dashboard-filtered.png`, fullPage: true });
    const sel = encodeURIComponent(JSON.stringify((await call('GET', `/api/bi/reports/${dashId}`)).selection));
    const res = await page.evaluate(async u => (await fetch(u)).status, `/api/bi/reports/${dashId}/pdf?filters=${sel}`);
    if (res !== 200) throw new Error('pdf ' + res);
    await page.click('.dash-filters button:text-is("Clear all")');
    await page.waitForFunction(b => [...document.querySelectorAll('.bi-cell tbody tr')].map(r => r.textContent).join('|') === b, before);
  });

  await step('build by hand: drag answers onto the grid, move a tile after another, tidy the layout, save', async () => {
    await call('POST', '/api/chat/ask', { connection_id: retail.id, model_id: model.id, question: 'revenue by month' });
    await page.goto(B + '#/reports'); await page.reload();
    await page.click('button:has-text("New dashboard")');
    await page.click('.modal button:has-text("Build it by hand")');
    await page.waitForURL(/new-dashboard/);
    const item = q => page.locator('.dash-answer', { hasText: q }).first();
    await item('revenue by month').waitFor();
    await page.locator('.dash-drop').scrollIntoViewIfNeeded();
    await item('revenue by month').dragTo(page.locator('.dash-drop'));
    await page.waitForSelector('.dash-canvas .bi-cell');
    const one = await page.locator('.dash-canvas .bi-cell').count();
    const firstCell = page.locator('.dash-canvas .bi-cell').first();
    await firstCell.scrollIntoViewIfNeeded();
    const fb = await firstCell.boundingBox();
    await item('What is revenue by region').dragTo(firstCell, { targetPosition: { x: 12, y: Math.round(fb.height / 2) } });
    await page.waitForFunction(n => document.querySelectorAll('.dash-canvas .bi-cell').length > n, one).catch(e => { throw new Error('answer dropped on a tile was not added: ' + e.message); });
    const order = await page.locator('.dash-canvas .bi-title').allTextContents();
    await page.locator('.dash-canvas .bi-cell').first().locator('select[aria-label="Show as"]').selectOption('table');
    await page.waitForFunction(() => document.querySelector('.dash-canvas .bi-cell table'));
    await page.setViewportSize({ width: 1440, height: 2200 });      // source and target on screen together: drag and drop does not scroll
    await page.evaluate(() => window.scrollTo(0, 0));
    const ids = () => page.$$eval('.dash-canvas .bi-cell', els => els.map(e => e.dataset.component));
    const before = await ids();
    const lastBox = await page.locator('.dash-canvas .bi-cell').last().boundingBox();
    await page.locator('.dash-canvas .bi-cell').first().locator('.dash-handle').dragTo(page.locator('.dash-canvas .bi-cell').last(), { targetPosition: { x: lastBox.width - 12, y: Math.round(lastBox.height / 2) } });
    await page.waitForFunction(([b]) => { const now = [...document.querySelectorAll('.dash-canvas .bi-cell')].map(e => e.dataset.component); return now[now.length - 1] === b[0]; }, [before]).catch(async e => { throw new Error('tile not moved: ' + JSON.stringify(before) + ' -> ' + JSON.stringify(await ids())); });
    await page.click('button:has-text("Tidy layout")');
    await page.waitForFunction(() => { const f = document.querySelector('.dash-canvas .bi-cell'); return f && f.querySelector('.bi-kpi') && !f.querySelector('table'); });
    const kpiCells = await page.$$eval('.dash-canvas .bi-cell', els => els.filter(e => e.querySelector('.bi-kpi')).map(e => e.className));
    if (!kpiCells.length || kpiCells.some(c => !c.includes('span-3'))) throw new Error('tidy: ' + kpiCells);
    await page.setViewportSize({ width: 1440, height: 950 });
    await page.fill('.dash-title-input', 'Hand-built dashboard');
    await page.screenshot({ path: `${OUT}/dashboard-dragdrop.png`, fullPage: true });
    await page.click('button:text-is("Save")');
    await page.waitForURL(/#\/reports\/\d+$/);
    await page.waitForSelector('.dash-page .bi-head h1:text-is("Hand-built dashboard")');
    if (!order.length) throw new Error('no titles');
  });

  await step('sample dashboards: each bundled sample has one; a country on the map filters the whole dashboard', async () => {
    const list = await call('GET', '/api/reports');
    for (const t of ['Retail sales dashboard', 'SAP sales and finance dashboard', 'FMCG distribution dashboard', 'Customer service dashboard', 'Hospital dashboard'])
      if (!list.some(r => r.title === t && r.layout === 'dashboard')) throw new Error('missing sample dashboard ' + t);
    const sap = list.find(r => r.title === 'SAP sales and finance dashboard');
    await page.setViewportSize({ width: 1440, height: 1900 });
    await page.goto(B + '#/reports/' + sap.id); await page.reload();
    await page.waitForSelector('.bi-map-svg path.pick');
    if (await page.locator('.bi-map-svg path.s4').count() < 1) throw new Error('no shaded country');
    await page.waitForTimeout(1500);
    await page.screenshot({ path: `${OUT}/dashboard-map.png` });
    const rows = () => page.locator('.bi-cell tbody tr').count();
    const before = await rows();
    await page.locator('.bi-map-svg path.pick', { has: page.locator('title', { hasText: /^United Kingdom/ }) }).click();
    await page.waitForSelector('.dash-click:has-text("Country: GB")');
    await page.waitForSelector('.dash-page button:has-text("Refresh")');
    const after = await rows();
    if (!(after < before)) throw new Error(`rows ${before} -> ${after}`);
    await page.click('.dash-click button');
    await page.waitForFunction(() => !document.querySelector('.dash-click'));
    await page.setViewportSize({ width: 1440, height: 950 });
  });

  await step('click to filter: a bar sets its filter, a table row adds a click filter; both narrow the whole dashboard and clear again', async () => {
    const retail = (await call('GET', '/api/reports')).find(r => r.title === 'Retail sales dashboard');
    await page.setViewportSize({ width: 1440, height: 1900 });
    await page.goto(B + '#/reports/' + retail.id); await page.reload();
    await page.waitForSelector('.dash-page button:has-text("Refresh")');
    const text = () => page.evaluate(() => [...document.querySelectorAll('.bi-cell')].map(c => c.innerText).join('|'));
    const same = b => [...document.querySelectorAll('.bi-cell')].map(c => c.innerText).join('|') === b;
    const before = await text();
    const bars = page.locator('.bi-cell', { hasText: 'Revenue by category' }).locator('canvas');
    const bx = await bars.boundingBox();
    const catSet = () => [...document.querySelectorAll('.dash-filter summary')].some(x => /^Category/.test(x.textContent) && !/All/.test(x.querySelector('b').textContent));
    let hit = false;                                 // a horizontal bar chart, the longest bar on top; Category is a filter, so it is set
    for (const y of [0.12, 0.2, 0.3]) {
      await bars.click({ position: { x: bx.width * 0.35, y: bx.height * y } });
      if (await page.waitForFunction(catSet, null, { timeout: 2500 }).catch(() => null)) { hit = true; break; }
    }
    if (!hit) throw new Error('a bar click did not set the Category filter');
    await page.waitForSelector('.dash-page button:has-text("Refresh")');
    await page.waitForFunction(b => [...document.querySelectorAll('.bi-cell')].map(c => c.innerText).join('|') !== b, before);
    await page.waitForTimeout(1500);                // charts finish their animation
    await page.screenshot({ path: `${OUT}/dashboard-click.png` });
    await page.click('.dash-filters button:text-is("Clear all")');
    await page.waitForFunction(same, before);
    await page.locator('.bi-cell tr.pick').first().click();
    await page.waitForSelector('.dash-click:has-text("Customer name")');    // not a filter of the dashboard: a click filter
    await page.waitForFunction(b => [...document.querySelectorAll('.bi-cell')].map(c => c.innerText).join('|') !== b, before);
    await page.click('.dash-click button');
    await page.waitForFunction(b => !document.querySelector('.dash-click') && [...document.querySelectorAll('.bi-cell')].map(c => c.innerText).join('|') === b, before);
    await page.setViewportSize({ width: 1440, height: 950 });
  });

  console.log('console errors:', errors.length ? errors.join(' | ') : 'none');
  await browser.close();
})();
