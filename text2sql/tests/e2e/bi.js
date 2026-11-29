// BI reporting layer, step 1: two real answers -> a report specification using every component type -> validated and computed
// on the server -> drawn by bireport.js. Checks figures, that charts are drawn, that an unsafe component never appears,
// and the currency field on the data model form.
// Usage: node tests/e2e/bi.js <screenshot dir>
const { chromium } = require('playwright');
const OUT = process.argv[2], B = 'http://localhost:8010/';
(async () => {
  const browser = await chromium.launch();
  const page = await (await browser.newContext({ viewport: { width: 1320, height: 900 } })).newPage(); page.setDefaultTimeout(15000);
  const errors = []; page.on('console', m => { if (m.type() === 'error' && !/40[013]/.test(m.text())) errors.push(m.text()); }); page.on('pageerror', e => errors.push('PAGEERROR ' + e.message));
  const call = (method, path, body) => page.evaluate(async ([m, u, b]) => (await fetch(u, { method: m, headers: { 'X-Requested-With': 'fetch', 'Content-Type': 'application/json' }, body: b ? JSON.stringify(b) : undefined })).json(), [method, path, body]);
  const step = async (name, fn) => { try { await fn(); console.log('ok  ', name); } catch (e) { console.log('FAIL', name, '-', e.message.split('\n')[0]); await page.screenshot({ path: `${OUT}/FAIL-${name.replace(/\W+/g, '_')}.png` }); } };
  await page.goto(B); await call('POST', '/api/auth/login', { email: 'admin@example.com', password: 'Admin-Passw0rd!' });
  const model = await call('POST', '/api/admin/models', { name: 'Demo model', provider: 'openai_compatible', model_id: 'fake-1', base_url: 'http://127.0.0.1:8765/v1', is_default: true });
  const retail = (await call('GET', '/api/connections')).find(c => c.name === 'Sample: Retail sales');

  await step('data model form has a currency, saved with the data model', async () => {
    await page.goto(B + '#/data'); await page.reload();
    const card = page.locator('.card', { has: page.locator('h2:text-is("Sample: Retail sales")') });
    await card.locator('button:text-is("Edit")').click();
    await page.locator('.modal label.field', { hasText: 'Currency of amounts' }).locator('select').selectOption('GBP');
    await page.click('.modal footer .primary'); await page.waitForSelector('.toast:has-text("Saved")');
    const c = (await call('GET', '/api/connections')).find(x => x.id === retail.id);
    if (c.currency !== 'GBP') throw new Error('currency ' + c.currency);
  });

  let payload;
  await step('preview: two answers, every component type, validated on the server', async () => {
    const ask = q => call('POST', '/api/chat/ask', { connection_id: retail.id, model_id: model.id, question: q });
    const a = (await ask('revenue by region')).run, b = (await ask('revenue by month')).run;
    const ra = `r${a.id}`, rb = `r${b.id}`;
    const spec = { schema_version: '1.0', title: 'Retail sales review', description: 'Illustrative report built from two answers.', audience: 'CFO',
      source_result_ids: [ra, rb], sections: [
        { section_id: 'headline', title: 'Headline', components: [
          { component_id: 'filters', type: 'filter_bar', layout: { column_span: 12, order: 0 } },
          { component_id: 'revenue', type: 'kpi', title: 'Revenue', data: { result_id: ra, value_column: 'revenue', aggregation: 'sum' }, layout: { column_span: 3, order: 1 } },
          { component_id: 'orders', type: 'kpi', title: 'Orders', data: { result_id: ra, value_column: 'orders', aggregation: 'sum' }, layout: { column_span: 3, order: 2 } },
          { component_id: 'last_month', type: 'kpi', title: 'Latest month', data: { result_id: rb, value_column: 'revenue', aggregation: 'latest', comparison: 'previous_period' }, layout: { column_span: 3, order: 3 } },
          { component_id: 'bad', type: 'kpi', title: '<script>alert(1)</script>', data: { result_id: ra, value_column: 'revenue', aggregation: 'sum' }, layout: { column_span: 3, order: 4 } }] },
        { section_id: 'detail', title: 'Sales detail', components: [
          { component_id: 'trend', type: 'line_chart', title: 'Monthly revenue', data: { result_id: rb, x_column: 'month', series: [{ column: 'revenue', label: 'Revenue' }] }, layout: { column_span: 12, order: 1 } },
          { component_id: 'regions', type: 'bar_chart', title: 'Revenue by region', data: { result_id: ra, x_column: 'region', series: ['revenue'], orientation: 'horizontal', sort: 'desc' }, layout: { column_span: 6, order: 2 } },
          { component_id: 'share', type: 'donut_chart', title: 'Share of revenue', data: { result_id: ra, category_column: 'region', value_column: 'revenue' }, layout: { column_span: 6, order: 3 } },
          { component_id: 'stack', type: 'stacked_bar_chart', title: 'Orders by region', data: { result_id: ra, x_column: 'region', split_column: 'region', value_column: 'orders' }, layout: { column_span: 6, order: 4 } },
          { component_id: 'table', type: 'table', title: 'By region', data: { result_id: ra, columns: ['region', 'revenue', 'orders'], total_row: true, sort_column: 'revenue' }, layout: { column_span: 6, order: 5 } },
          { component_id: 'heading', type: 'section_heading', title: 'What the figures say', text: 'Statements below point to the components they are based on.', layout: { column_span: 12, order: 6 } },
          { component_id: 'summary', type: 'executive_summary', title: 'Executive summary', items: [{ text: 'Revenue is spread across four regions.', kind: 'fact', evidence: ['regions', 'share'] },
            { text: 'Recent months follow the yearly pattern.', kind: 'interpretation', evidence: ['trend'] }], layout: { column_span: 8, order: 7 } },
          { component_id: 'recs', type: 'recommendations', title: 'Recommendations', items: [{ text: 'Review the smallest region with its sales lead.', evidence: ['regions'] }], layout: { column_span: 4, order: 8 } }] }] };
    payload = await call('POST', '/api/bi/preview', { spec });
    if (payload.valid) throw new Error('the unsafe component should make the spec invalid');
    if (!payload.errors.some(e => e.includes('bad (kpi)') && e.includes('unsafe'))) throw new Error('errors: ' + JSON.stringify(payload.errors));
    const ids = payload.spec.sections.flatMap(s => s.components.map(c => c.component_id));
    if (ids.includes('bad') || ids.length !== 12) throw new Error('components: ' + ids);
    const expected = a.rows.reduce((t, r) => t + r[1], 0);
    if (Math.abs(payload.values.revenue.value - expected) > 0.01) throw new Error('revenue ' + payload.values.revenue.value + ' vs ' + expected);
  });

  await step('the renderer draws every component; charts have pixels; no unsafe text', async () => {
    await page.goto(B + '#/reports'); await page.waitForTimeout(500);
    await page.evaluate(async p => {
      const { renderReport } = await import('/static/js/bireport.js');
      const host = document.createElement('div'); host.id = 'bi-host'; host.style.padding = '20px'; host.style.background = 'var(--bg)';
      document.querySelector('main, .main, body').prepend(host);
      host.append(renderReport(p).el);
    }, payload);
    await page.waitForSelector('#bi-host .bi-kpi-value'); await page.waitForTimeout(1200);
    const kpis = await page.locator('#bi-host .bi-kpi').allInnerTexts();
    if (kpis.length !== 3 || !kpis[0].includes('£')) throw new Error('kpis: ' + JSON.stringify(kpis));
    if (!/▲|▼/.test(kpis[2])) throw new Error('no comparison on latest month: ' + kpis[2]);
    const drawn = await page.$$eval('#bi-host canvas', cs => cs.map(c => { const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data; let n = 0; for (let i = 3; i < d.length; i += 4) if (d[i]) n++; return n; }));
    if (drawn.length < 4 || drawn.some(n => n < 500)) throw new Error('charts drawn: ' + drawn);
    const html = await page.locator('#bi-host').innerHTML();
    if (html.includes('<script>alert') || (await page.locator('#bi-host').innerText()).includes('alert(1)')) throw new Error('unsafe text rendered');
    for (const t of ['Fact', 'Interpretation', 'Recommendation', 'based on', 'Total:', 'Source: “revenue by region”', 'Live data, refreshed']) {
      if (!(await page.locator('#bi-host').innerText()).includes(t)) throw new Error('missing ' + t);
    }
    await page.setViewportSize({ width: 1320, height: 2200 });
    await page.locator('#bi-host').screenshot({ path: `${OUT}/bi-preview.png` });
    await page.setViewportSize({ width: 420, height: 900 });
    await page.waitForTimeout(400);
    const over = await page.evaluate(() => document.querySelector('#bi-host').scrollWidth - document.querySelector('#bi-host').clientWidth);
    if (over > 4) throw new Error('horizontal overflow on a phone: ' + over);
    await page.locator('#bi-host .bi-section').first().screenshot({ path: `${OUT}/bi-preview-phone.png` });
  });

  await step('AI based Business Intelligence Assistant: pick answers, generate, preview', async () => {
    await page.setViewportSize({ width: 1320, height: 900 });
    await page.goto(B + '#/reports'); await page.reload();
    await page.click('button:has-text("AI based Business Intelligence Assistant")');
    await page.waitForSelector('.modal .bi-pick-row');
    for (const q of ['revenue by region', 'revenue by month']) await page.locator('.modal .bi-pick-row', { has: page.locator(`.bi-pick-q:text-is("${q}")`) }).first().locator('input').check();
    await page.fill('.modal input[placeholder^="e.g. Sales, Profitability"]', 'Retail sales review');
    await page.locator('.modal label.field', { hasText: 'Audience' }).locator('select').selectOption('CFO');
    await page.locator('.modal label.field', { hasText: 'Template' }).locator('select').selectOption('sales');
    if (!(await page.locator('.modal .banner.info').innerText()).includes('no figures')) throw new Error('privacy note');
    await page.locator('.modal').screenshot({ path: `${OUT}/bi-assistant.png` });
    await page.click('.modal footer .primary');
    await page.waitForSelector('.modal .bi-report .bi-kpi-value', { timeout: 30000 }); await page.waitForTimeout(1200);
    const t = await page.locator('.modal .bi-report').innerText();
    for (const want of ['Retail sales review', 'For CFO', 'Key figures (computed from the data)', '∑ from the data', '✨ AI', 'Source: “revenue by region”'])
      if (!t.includes(want)) throw new Error('preview lacks ' + want);
    await page.click('.modal summary:has-text("About this report")');
    if (!(await page.locator('.modal .bi-about').innerText()).includes('no figures')) throw new Error('about');
    const drawn = await page.$$eval('.modal canvas', cs => cs.filter(c => { const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data; let n = 0; for (let i = 3; i < d.length; i += 4) if (d[i]) n++; return n > 500; }).length);
    if (drawn < 3) throw new Error('charts drawn: ' + drawn);
    await page.click('.modal header button[aria-label="Maximise"]'); await page.waitForTimeout(600);
    await page.setViewportSize({ width: 1320, height: 2400 }); await page.waitForTimeout(600);
    await page.locator('.modal').screenshot({ path: `${OUT}/bi-generated.png` });
    await page.setViewportSize({ width: 1320, height: 900 });
    await page.click('.modal footer button:text-is("Close")');
  });

  await step('a made-up figure from the AI is removed and the removal is shown', async () => {
    await page.click('button:has-text("AI based Business Intelligence Assistant")'); await page.waitForSelector('.modal .bi-pick-row');
    for (const q of ['revenue by region', 'revenue by month']) await page.locator('.modal .bi-pick-row', { has: page.locator(`.bi-pick-q:text-is("${q}")`) }).first().locator('input').check();
    await page.fill('.modal input[placeholder^="e.g. Sales, Profitability"]', 'Fabricate and inject test');
    await page.click('.modal footer .primary'); await page.waitForSelector('.modal .bi-report', { timeout: 30000 });
    const t = await page.locator('.modal').innerText();
    if (t.includes('47%') || t.includes('alert(1)')) throw new Error('unchecked content shown');
    await page.click('.modal summary:has-text("Checks:")');
    const checks = await page.locator('.modal details.banner.warn').innerText();
    if (!checks.includes('does not match the data (47%)') || !checks.includes('unsafe text')) throw new Error('checks: ' + checks);
    await page.locator('.modal details.banner.warn').screenshot({ path: `${OUT}/bi-checks.png` });
    await page.click('.modal footer button:text-is("Close")');
  });

  await step('admin settings: the totals switch, off by default', async () => {
    await page.goto(B + '#/admin/settings'); await page.reload();
    const card = page.locator('.card', { has: page.locator('h2:text-is("AI based Business Intelligence Assistant")') });
    if (await card.locator('input[type=checkbox]').isChecked()) throw new Error('on by default');
    await card.screenshot({ path: `${OUT}/bi-settings.png` });
  });

  console.log('console errors:', errors.length ? errors.join(' | ') : 'none');
  await browser.close();
})();
