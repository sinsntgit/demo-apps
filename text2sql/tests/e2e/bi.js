// BI reporting layer, step 1: two real answers -> a report specification using every component type -> validated and computed
// on the server -> drawn by bireport.js. Checks figures, that charts are drawn, that an unsafe component never appears,
// and the currency field on the data model form.
// Usage: node tests/e2e/bi.js <screenshot dir>
const { chromium } = require('playwright');
const fs = require('fs');
const OUT = process.argv[2], B = 'http://localhost:8010/';
(async () => {
  const browser = await chromium.launch();
  const page = await (await browser.newContext({ viewport: { width: 1320, height: 900 }, acceptDownloads: true })).newPage(); page.setDefaultTimeout(15000);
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

  await step('AI Powered BI Assistant: pick answers, generate, preview', async () => {
    await page.setViewportSize({ width: 1320, height: 900 });
    await page.goto(B + '#/reports'); await page.reload();
    await page.click('button:has-text("AI Powered BI Assistant")');
    await page.waitForSelector('.modal .bi-pick-row'); await page.locator('.modal label.field', { hasText: 'Layout' }).locator('select').selectOption('standard');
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
    await page.click('.modal footer button:text-is("Discard")');
  });

  await step('a made-up figure from the AI is removed and the removal is shown', async () => {
    await page.click('button:has-text("AI Powered BI Assistant")'); await page.waitForSelector('.modal .bi-pick-row'); await page.locator('.modal label.field', { hasText: 'Layout' }).locator('select').selectOption('standard');
    for (const q of ['revenue by region', 'revenue by month']) await page.locator('.modal .bi-pick-row', { has: page.locator(`.bi-pick-q:text-is("${q}")`) }).first().locator('input').check();
    await page.fill('.modal input[placeholder^="e.g. Sales, Profitability"]', 'Fabricate and inject test');
    await page.click('.modal footer .primary'); await page.waitForSelector('.modal .bi-report', { timeout: 30000 });
    const t = await page.locator('.modal').innerText();
    if (t.includes('47%') || t.includes('alert(1)')) throw new Error('unchecked content shown');
    await page.click('.modal summary:has-text("Checks:")');
    const checks = await page.locator('.modal details.banner.warn').innerText();
    if (!checks.includes('does not match the data (47%)') || !checks.includes('unsafe text')) throw new Error('checks: ' + checks);
    await page.locator('.modal details.banner.warn').screenshot({ path: `${OUT}/bi-checks.png` });
    await page.click('.modal footer button:text-is("Discard")');
  });

  let reportId;
  await step('query library: tick answers in History, generate, save', async () => {
    await page.goto(B + '#/history'); await page.reload(); await page.waitForSelector('table.tbl');
    const gen = page.locator('button:has-text("Generate report")');
    if (!(await gen.isDisabled())) throw new Error('generate enabled with nothing ticked');
    const failed = page.locator('tr', { has: page.locator('.badge:text-is("blocked"), .badge:text-is("error")') }).first();
    if (await failed.count() && !(await failed.locator('input[type=checkbox]').isDisabled())) throw new Error('a failed answer can be ticked');
    for (const q of ['revenue by region', 'revenue by month']) await page.locator('tr', { has: page.locator(`td.clip:text-is("${q}")`) }).first().locator('input[type=checkbox]').check();
    if (!(await gen.innerText()).includes('(2)')) throw new Error('count: ' + await gen.innerText());
    await page.screenshot({ path: `${OUT}/bi-library.png` });
    await gen.click(); await page.waitForSelector('.modal .bi-pick-row'); await page.locator('.modal label.field', { hasText: 'Layout' }).locator('select').selectOption('standard');
    const ticked = await page.locator('.modal .bi-pick-row input:checked').count();
    if (ticked !== 2) throw new Error('preselected ' + ticked);
    await page.fill('.modal input[placeholder^="e.g. Sales, Profitability"]', 'Retail sales review');
    await page.click('.modal footer .primary'); await page.waitForSelector('.modal .bi-report', { timeout: 30000 });
    await page.click('.modal footer button:has-text("Save report")');
    await page.waitForSelector('.page-head button:has-text("Versions")');
    reportId = Number(page.url().split('/').pop());
    const meta = await page.locator('.page .small.dim').first().innerText();
    if (!meta.includes('version 1')) throw new Error('meta: ' + meta);
    const table = await page.locator('.bi-report table.tbl').first().innerText();
    if (!/£\d{3},\d{3}\.\d{2}/.test(table)) throw new Error('table currency: ' + table.slice(0, 200));
  });

  await step('the saved report is listed and opens from Reports', async () => {
    await page.goto(B + '#/reports'); await page.reload();
    const card = page.locator('.report-card', { hasText: 'Retail sales review' });
    if (!(await card.innerText()).includes('AI report · v1')) throw new Error(await card.innerText());
    await card.click(); await page.waitForSelector('.bi-report .bi-kpi-value');
  });

  await step('edit: rename, change a chart among allowed types, edit a statement, preview, save as version 2', async () => {
    await page.click('.page-head button:text-is("✎ Edit")'); await page.waitForSelector('.bi-editor');
    await page.waitForSelector('.bi-editor .bi-report');
    await page.fill('.bi-editor input[aria-label="Report title"]', 'Retail sales review (edited)');
    const bars = page.locator('.bi-edit-comp', { has: page.locator('b:text-is("Bar chart")') }).first();
    const opts = await bars.locator('select[aria-label="Chart type"] option').allTextContents();
    if (opts.includes('Line chart')) throw new Error('line offered for a category: ' + opts);
    if (!opts.includes('Donut chart')) throw new Error('donut not offered: ' + opts);
    await bars.locator('select[aria-label="Chart type"]').selectOption('donut_chart');
    const st = page.locator('.bi-edit-comp textarea[aria-label="Statement"]').first();
    await st.fill('Revenue is spread fairly evenly across the regions.');
    await page.click('.page-head button:has-text("Preview changes")'); await page.waitForTimeout(1200);
    await page.setViewportSize({ width: 1500, height: 1400 }); await page.waitForTimeout(500);
    await page.screenshot({ path: `${OUT}/bi-editor.png` });
    await page.setViewportSize({ width: 1320, height: 900 });
    await page.fill('.bi-editor input[placeholder^="What changed"]', 'Donut for regions');
    await page.click('.page-head button:has-text("Save as new version")'); await page.waitForSelector('.toast:has-text("Saved as version 2")');
    const t = await page.locator('.bi-report').innerText();
    if (!t.includes('Retail sales review (edited)') || !t.includes('Revenue is spread fairly evenly')) throw new Error('not saved');
    const edited = page.locator('.bi-items li', { hasText: 'Revenue is spread fairly evenly' });
    if (!(await edited.innerText()).includes('✍ edited')) throw new Error('edited statement not labelled');
    if (!(await page.locator('.bi-items li', { hasText: 'South has the highest revenue' }).innerText()).includes('from the data')) throw new Error('computed label lost');
  });

  await step('versions: restore version 1 as version 3', async () => {
    await page.click('.page-head button:has-text("Versions")'); await page.waitForSelector('.modal >> text=Version 2');
    if (!(await page.locator('.modal').innerText()).includes('Donut for regions')) throw new Error('note missing');
    await page.locator('.modal .item', { hasText: 'Version 1' }).locator('button:text-is("Restore")').click();
    await page.click('.modal footer .danger, .modal footer .primary');
    await page.waitForSelector('.toast:has-text("Version 1 restored")');
    if (!(await page.locator('.page .small.dim').first().innerText()).includes('version 3')) throw new Error('not v3');
  });

  await step('print preview shows the report on a page', async () => {
    await page.setViewportSize({ width: 1100, height: 2600 });
    await page.click('.page-head button:has-text("Print preview")'); await page.waitForSelector('.bi-print-sheet .bi-report');
    await page.waitForTimeout(1200);
    await page.screenshot({ path: `${OUT}/bi-print-preview.png` });
    await page.setViewportSize({ width: 1320, height: 900 });
  });

  await step('refresh records what happened; history lists it', async () => {
    await page.click('.page-head button:has-text("Screen view")');                            // back to the screen view
    await page.click('.page-head button:text-is("⟳ Refresh")');
    await page.waitForSelector('.banner.good:has-text("every answer ran")');
    await page.screenshot({ path: `${OUT}/bi-refreshed.png`, clip: { x: 0, y: 0, width: 1320, height: 260 } });
    await page.click('.page-head button:has-text("Refresh history")'); await page.waitForSelector('.modal .item .badge.good');
    await page.locator('.modal').screenshot({ path: `${OUT}/bi-refresh-history.png` });
    await page.click('.modal button[aria-label="Close"]'); await page.waitForTimeout(200);
  });

  await step('export: server PDF, Excel and CSV download', async () => {
    const get = async (label) => {
      await page.click('.page-head .menu > button'); await page.waitForTimeout(150);
      if (label === 'PDF') await page.locator('.page-head .menu .pop').screenshot({ path: `${OUT}/bi-export-menu.png` });
      const [dl] = await Promise.all([page.waitForEvent('download'), page.locator('.page-head .menu .pop button', { hasText: label }).first().click()]);
      const f = await dl.path(); return { name: dl.suggestedFilename(), bytes: fs.readFileSync(f) };
    };
    const pdf = await get('PDF');
    if (!pdf.name.endsWith('.pdf') || pdf.bytes.slice(0, 4).toString() !== '%PDF') throw new Error('pdf ' + pdf.name);
    fs.writeFileSync(`${OUT}/bi-report.pdf`, pdf.bytes);
    const x = await get('Excel');
    if (!x.name.endsWith('.xlsx') || x.bytes.slice(0, 2).toString() !== 'PK') throw new Error('xlsx ' + x.name);
    const c = await get('CSV');
    if (!c.name.endsWith('.csv') || !c.bytes.toString('utf8').replace(/^\uFEFF/, '').match(/^[A-Z]/)) throw new Error('csv ' + c.name);
  });

  await step('schedule an AI report, run now, saved copies, PowerPoint', async () => {
    await call('POST', '/api/admin/senders', { label: 'Demo (simulation)', from_email: 'reports@example.com', mode: 'simulate' });
    await page.goto(B + `#/reports/${reportId}`); await page.reload(); await page.waitForSelector('.bi-report .bi-kpi-value');
    await page.click('.page-head button:has-text("Schedule")'); await page.waitForSelector('.modal h2:has-text("Schedule")');
    const m = page.locator('.modal');
    await m.locator('label.check', { hasText: 'Run this report automatically' }).locator('input').check();
    await m.locator('textarea').first().fill('cfo@example.com');
    await page.setViewportSize({ width: 1320, height: 1500 }); await page.waitForTimeout(300);
    await m.screenshot({ path: `${OUT}/bi-schedule.png` });
    await m.locator('button:has-text("Run now")').click();
    await page.waitForSelector('.toast:has-text("Saved copy created")');
    await page.click('.modal footer .primary'); await page.waitForSelector('.toast:has-text("Scheduled for 1 recipient")');
    await page.setViewportSize({ width: 1320, height: 900 });
    if (!(await page.locator('.page-head').innerText()).includes('Scheduled')) throw new Error('button not updated');
    await page.click('.page-head button:has-text("Saved copies")'); await page.waitForSelector('.modal table.tbl');
    const copies = await page.locator('.modal table.tbl tbody tr').count();
    if (copies !== 1) throw new Error('saved copies ' + copies);
    const [pdf] = await Promise.all([page.waitForEvent('download'), page.click('.modal a:has-text("PDF")')]);
    if (fs.readFileSync(await pdf.path()).slice(0, 4).toString() !== '%PDF') throw new Error('saved copy not a PDF');
    await page.click('.modal button[aria-label="Close"]');
    await page.click('.page-head .menu > button'); await page.waitForTimeout(150);
    await page.locator('.page-head .menu .pop').screenshot({ path: `${OUT}/bi-export-menu.png` });
    await page.locator('.page-head .menu .pop button', { hasText: 'PowerPoint' }).click(); await page.waitForSelector('.modal ol.deck-outline li');
    const [deck] = await Promise.all([page.waitForEvent('download'), page.click('.modal footer button:has-text("Download")')]);
    const bytes = fs.readFileSync(await deck.path());
    if (!deck.suggestedFilename().endsWith('.pptx') || bytes.slice(0, 2).toString() !== 'PK') throw new Error('pptx ' + deck.suggestedFilename());
    fs.writeFileSync(`${OUT}/bi-report.pptx`, bytes);
  });

  await step('FMCG pilot: the six questions, the review template, rupees, illustrative', async () => {
    const fmcg = (await call('GET', '/api/connections')).find(c => c.name === 'Sample: FMCG distribution');
    if (!fmcg || fmcg.currency !== 'INR') throw new Error('FMCG sample missing or not INR');
    const qs = ['What is monthly net sales?', 'What is sales by product category?', 'Which customers generate the highest gross profit?',
      'Which products have declining gross margins?', 'What is outstanding receivables by ageing bucket?', 'Which customers have overdue balances above 60 days?'];
    for (const q of qs) { const r = await call('POST', '/api/chat/ask', { connection_id: fmcg.id, model_id: model.id, question: q }); if (r.run?.status !== 'success') throw new Error('ask ' + q); }
    await page.goto(B + '#/history'); await page.reload(); await page.waitForSelector('table.tbl');
    for (const q of qs) await page.locator('tr', { has: page.locator(`td.clip:text-is("${q}")`) }).first().locator('input[type=checkbox]').check();
    await page.click('button:has-text("Generate report")'); await page.waitForSelector('.modal .bi-pick-row');
    await page.locator('.modal label.field', { hasText: 'Template' }).locator('select').selectOption('sales_profit_receivables');
    await page.locator('.modal label.field', { hasText: 'Audience' }).locator('select').selectOption('CFO');
    await page.locator('.modal label.field', { hasText: 'Layout' }).locator('select').selectOption('standard');
    await page.setViewportSize({ width: 1320, height: 1000 });
    await page.locator('.modal').screenshot({ path: `${OUT}/bi-pilot-assistant.png` });
    await page.click('.modal footer .primary'); await page.waitForSelector('.modal .bi-report', { timeout: 30000 });
    const text = await page.locator('.modal .bi-report').innerText();
    for (const want of ['Sales, Profitability and Receivables Review', 'Illustrative figures', ' Cr']) if (!text.includes(want)) throw new Error('missing ' + want);
    await page.click('.modal footer button:has-text("Save report")'); await page.waitForSelector('.page-head button:has-text("Versions")');
    await page.waitForTimeout(1500);
    const ageing = page.locator('.bi-section', { has: page.locator('h2', { hasText: 'ageing bucket' }) }).first();
    const rows = await ageing.locator('table.tbl tbody tr td:first-child').allTextContents();
    if (rows.join('|') !== 'Not yet due|1-30 days|31-60 days|61-90 days|Over 90 days') throw new Error('bucket order ' + rows.join('|'));
    if (!/₹[\d,]+\.\d{2}/.test(await ageing.locator('table.tbl').innerText()) || !(await ageing.innerText()).includes('₹16 Cr')) throw new Error('rupees');
    await page.setViewportSize({ width: 1320, height: 2400 }); await page.waitForTimeout(800);
    await page.screenshot({ path: `${OUT}/bi-pilot-report.png`, clip: { x: 0, y: 0, width: 1320, height: 1500 } });
    await ageing.scrollIntoViewIfNeeded(); await ageing.screenshot({ path: `${OUT}/bi-pilot-ageing.png` });
    await page.setViewportSize({ width: 1320, height: 900 });
    const [dl] = await Promise.all([page.waitForEvent('download'), (async () => { await page.click('.page-head .menu > button'); await page.locator('.page-head .menu .pop button', { hasText: 'PDF' }).click(); })()]);
    fs.writeFileSync(`${OUT}/bi-pilot.pdf`, fs.readFileSync(await dl.path()));
  });

  await step('CFO review: grouped by topic, appendix folded away, a short PDF and a deck previewed before download', async () => {
    const qs = ['What is monthly net sales?', 'What is sales by product category?', 'Which customers generate the highest gross profit?',
      'Which products have declining gross margins?', 'What is outstanding receivables by ageing bucket?', 'Which customers have overdue balances above 60 days?'];
    await page.goto(B + '#/history'); await page.reload(); await page.waitForSelector('table.tbl');
    for (const q of qs) await page.locator('tr', { has: page.locator(`td.clip:text-is("${q}")`) }).first().locator('input[type=checkbox]').check();
    await page.click('button:has-text("Generate report")'); await page.waitForSelector('.modal .bi-pick-row');
    await page.locator('.modal label.field', { hasText: 'Template' }).locator('select').selectOption('cfo_review');
    await page.locator('.modal label.field', { hasText: 'Audience' }).locator('select').selectOption('CFO');
    if (await page.locator('.modal label.field', { hasText: 'Layout' }).locator('select').inputValue() !== 'executive') throw new Error('layout not executive');
    await page.click('.modal footer .primary'); await page.waitForSelector('.modal .bi-report.executive', { timeout: 30000 });
    await page.click('.modal footer button:has-text("Save report")'); await page.waitForSelector('.page-head button:has-text("Versions")');
    await page.waitForTimeout(1500);
    const heads = await page.locator('.bi-report > section.bi-section > h2').allTextContents();
    const want = ['Executive summary', 'Sales KPI overview', 'Sales trend and mix', 'Customer and product profitability', 'Receivables and collections', 'Management attention'];
    if (heads.join('|') !== want.join('|')) throw new Error('sections: ' + heads.join('|'));
    const app = page.locator('details.bi-appendix');
    if (await app.getAttribute('open') !== null) throw new Error('appendix open');
    if (!(await app.locator('summary').innerText()).includes('Appendix')) throw new Error('no appendix');
    await page.setViewportSize({ width: 1320, height: 2600 }); await page.waitForTimeout(900);
    await page.screenshot({ path: `${OUT}/bi-cfo-review.png`, clip: { x: 0, y: 0, width: 1320, height: 2600 } });
    await page.setViewportSize({ width: 1320, height: 900 });
    await page.click('.page-head .menu > button');
    const menu = await page.locator('.page-head .menu .pop').innerText();
    if (!menu.includes('PDF — with the appendix')) throw new Error('menu: ' + menu);
    await page.locator('.page-head .menu .pop button', { hasText: 'PowerPoint' }).click();
    await page.waitForSelector('.modal ol.deck-outline li');
    const n = await page.locator('.modal ol.deck-outline li').count();
    if (n < 5 || n > 8) throw new Error('slides ' + n);
    await page.locator('.modal').screenshot({ path: `${OUT}/bi-deck-preview.png` });
    await page.locator('.modal label.check:has-text("Include the appendix")').click();
    await page.waitForFunction(k => document.querySelectorAll('.modal ol.deck-outline li').length > k, n);
    const [dl] = await Promise.all([page.waitForEvent('download'), page.click('.modal footer button:has-text("Download")')]);
    if (!(await dl.suggestedFilename()).endsWith('.pptx')) throw new Error('download');
  });

  await step('edit an AI report: KPI card details, add a KPI and a section, move a part; the data model filter in the picker', async () => {
    await page.goto(B + '#/reports'); await page.reload();
    await page.locator('a, .item, tr', { hasText: 'CFO review' }).first().click();
    await page.waitForSelector('.bi-report.executive');
    await page.click('.page-head button:has-text("Edit")'); await page.waitForSelector('.bi-edit-comp');
    const kpiRow = page.locator('.bi-edit-comp', { has: page.locator('.kpi-details') }).first();
    await kpiRow.locator('label.check:has-text("Source line")').click();
    await kpiRow.locator('label.check:has-text("Definition")').click();
    await kpiRow.locator('button:has-text("Apply to all KPI cards")').click(); await page.waitForSelector('.toast:has-text("Applied to every KPI card")');
    const byInput = async (sel, value) => page.evaluate(([sel, value]) => [...document.querySelectorAll(sel)].findIndex(el => [...el.querySelectorAll('input')].some(i => i.value === value)), [sel, value]);
    const sec = page.locator('.bi-editor .card.stack').nth(await byInput('.bi-editor .card.stack', 'Sales trend and mix'));
    await sec.locator('button:text-is("＋ Add")').click();
    const m = page.locator('.modal');
    await m.locator('label.field', { hasText: 'From the answer' }).locator('select').selectOption({ label: 'What is sales by product category?' });
    await m.locator('label.field', { hasText: 'How to get one number' }).locator('select').selectOption('sum');
    await m.locator('label.field', { hasText: 'Title' }).first().locator('input').fill('Net sales, all categories');
    await page.setViewportSize({ width: 1320, height: 1100 }); await page.waitForTimeout(300);
    await m.screenshot({ path: `${OUT}/bi-edit-add-part.png` });
    await page.setViewportSize({ width: 1320, height: 900 });
    await m.locator('footer button:text-is("Add")').click();
    await page.waitForFunction(() => [...document.querySelectorAll('.bi-edit-comp input')].some(i => i.value === 'Net sales, all categories'));
    const bars = page.locator('.bi-edit-comp').nth(await byInput('.bi-edit-comp', 'Net sales by category'));
    await bars.locator('select[aria-label="Move to another section"]').selectOption({ label: 'Customer and product profitability' });
    await page.click('.bi-editor button:has-text("＋ Add section")');
    await page.waitForFunction(() => [...document.querySelectorAll('.bi-editor input[aria-label="Section title"]')].some(i => i.value === 'New section'));
    await page.locator('.bi-editor input[aria-label="Section title"]').last().fill('Notes from finance');
    const ns = page.locator('.bi-editor .card.stack').last();
    await ns.locator('button:text-is("＋ Add")').click();
    await m.locator('label.field', { hasText: 'Kind of part' }).locator('select').selectOption('text_insight');
    await m.locator('label.field', { hasText: 'Text' }).last().locator('textarea').fill('Collections need attention before the quarter close.');
    await m.locator('footer button:text-is("Add")').click();
    await page.waitForSelector('.bi-edit-comp:has-text("Insight")');
    await page.setViewportSize({ width: 1320, height: 1800 }); await page.waitForTimeout(500);
    await page.screenshot({ path: `${OUT}/bi-edit-report.png`, clip: { x: 0, y: 0, width: 1320, height: 1800 } });
    await page.setViewportSize({ width: 1320, height: 900 });
    await page.click('.page-head button:has-text("Save as new version")'); await page.waitForSelector('.toast:has-text("Saved as version")');
    await page.waitForSelector('.bi-report .bi-kpi');
    const kpis = await page.locator('.bi-report .bi-kpi').allInnerTexts();
    if (!kpis.some(k => k.includes('Net sales, all categories'))) throw new Error('added KPI missing');
    if (kpis.some(k => k.includes('Source:') || k.includes('definition v'))) throw new Error('hidden details still shown: ' + kpis.map(k => k.replace(/\n/g, ' | ')).join(' // '));
    const prof = page.locator('.bi-report > section.bi-section', { has: page.locator('h2:text-is("Customer and product profitability")') });
    if (!(await prof.innerText()).includes('Net sales by category')) throw new Error('chart not moved');
    if (!(await page.locator('.bi-report > section.bi-section', { has: page.locator('h2:text-is("Notes from finance")') }).innerText()).includes('quarter close')) throw new Error('new section');
    // the picker can be narrowed to one data model
    await page.goto(B + '#/reports'); await page.reload();
    await page.click('button:has-text("AI Powered BI Assistant"), button:has-text("AI Powered BI Assistant")'); await page.waitForSelector('.modal .bi-pick-row');
    await page.locator('.modal select[aria-label="Data model"]').selectOption('Sample: FMCG distribution');
    const shown = await page.locator('.modal .bi-pick-row .small').allTextContents();
    if (!shown.length || !shown.every(t => t.startsWith('Sample: FMCG distribution'))) throw new Error('filter: ' + shown.slice(0, 3));
    await page.locator('.modal').screenshot({ path: `${OUT}/bi-pick-data-model.png` });
    await page.locator('.modal select[aria-label="Data model"]').selectOption('');
    // ... and to one or more chats, and to answers confirmed as correct
    const chats = (await call('GET', '/api/chat/conversations')).filter(c => c.mine);
    const pick = chats[0];
    pick.title = 'Receivables review';
    await call('PUT', '/api/chat/conversations/' + pick.id, { title: pick.title });     // a named chat, as in the Ask page's list
    await page.click('.modal button[aria-label="Close"]');
    await page.click('button:has-text("AI Powered BI Assistant")'); await page.waitForSelector('.modal .bi-pick-row');
    const inChat = (await call('GET', '/api/chat/history?conversations=' + pick.id)).filter(r => r.status === 'success');
    await page.click('.modal details.chat-pick > summary');
    await page.locator('.modal .chat-pick-list label', { has: page.locator(`b:text-is("${pick.title}")`) }).first().locator('input').check();
    await page.waitForTimeout(400);
    const qs = (await page.locator('.modal .bi-pick-row .bi-pick-q').allTextContents()).sort();
    const want = inChat.map(r => r.question).sort();
    if (JSON.stringify(qs) !== JSON.stringify(want)) throw new Error('chat filter: ' + JSON.stringify(qs) + ' vs ' + JSON.stringify(want));
    if (!(await page.locator('.modal details.chat-pick > summary').innerText()).includes(pick.title)) throw new Error('chat label');
    if (!(await page.locator('.modal .chat-pick-list .conv-group').count())) throw new Error('chat headings like the left panel');
    await page.locator('.modal').screenshot({ path: `${OUT}/bi-pick-chats.png` });
    await page.click('.modal details.chat-pick > summary');                          // close the list
    await page.click('.modal label.check:has-text("Only answers confirmed as correct")'); await page.waitForTimeout(300);
    const okRows = await page.locator('.modal .bi-pick-row').count();
    if (okRows !== inChat.filter(r => r.feedback === 'correct' || r.feedback === 'corrected').length) throw new Error('confirmed filter ' + okRows);
    await page.click('.modal button[aria-label="Close"]');
  });

  await step('report industries: the library, an edit, the data model setting and a report arranged by industry', async () => {
    await call('PUT', '/api/admin/settings', { rate_limit_per_min: 120 });      // this suite generates many reports within a minute
    await page.goto(B + '#/admin/industries'); await page.reload(); await page.waitForSelector('table.ind-list tbody tr');
    const rows = await page.locator('table.ind-list tbody tr').count();
    if (rows !== 8) throw new Error('industries ' + rows);
    const list = await page.locator('table.ind-list').innerText();
    for (const w of ['General business', 'FMCG / distribution', 'Manufacturing', 'Insurance', 'Logistics', 'Software / SaaS', 'Healthcare', 'Retail', 'Sample: FMCG distribution'])
      if (!list.includes(w)) throw new Error('list lacks ' + w);
    await page.setViewportSize({ width: 1320, height: 1000 });
    await page.screenshot({ path: `${OUT}/industries-list.png`, clip: { x: 0, y: 0, width: 1320, height: 860 } });
    await page.locator('table.ind-list tr', { hasText: 'Manufacturing' }).locator('button:text-is("Edit")').click();
    await page.waitForSelector('.modal .ind-sec');
    if ((await page.locator('.modal .ind-sec').count()) !== 6) throw new Error('manufacturing sections');
    await page.locator('.modal .ind-sec').first().locator('label.field').first().locator('input').fill('Production, output and OEE');
    await page.setViewportSize({ width: 1320, height: 1600 }); await page.waitForTimeout(300);
    await page.locator('.modal').screenshot({ path: `${OUT}/industries-edit.png` });
    await page.setViewportSize({ width: 1320, height: 900 });
    await page.click('.modal footer .primary'); await page.waitForSelector('.toast:has-text("Industry saved")');
    await page.waitForFunction(() => [...document.querySelectorAll('table.ind-list tr')].some(r => r.textContent.includes('Production, output and OEE')));
    const row = page.locator('table.ind-list tr', { hasText: 'Manufacturing' });
    if (!(await row.innerText()).includes('built-in, changed') || !(await row.innerText()).includes('Production, output and OEE')) throw new Error('not changed');
    await row.locator('button:has-text("Back to built-in")').click(); await page.click('.modal footer button:has-text("Back to built-in")');
    await page.waitForFunction(() => ![...document.querySelectorAll('table.ind-list tr')].some(r => r.textContent.includes('Production, output and OEE')));
    await page.goto(B + '#/data'); await page.reload();
    await page.locator('.card', { has: page.locator('h2:text-is("Sample: FMCG distribution")') }).locator('button:text-is("Edit")').click();
    const ind = page.locator('.modal select:has(option[value="healthcare"])');
    await page.waitForFunction(() => [...document.querySelectorAll('.modal select option')].some(o => o.textContent === 'Healthcare'));
    if (await ind.inputValue() !== 'distribution') throw new Error('industry ' + await ind.inputValue());
    await page.click('.modal button[aria-label="Close"]');
    const qs = ['What is monthly net sales?', 'What is sales by product category?', 'Which customers generate the highest gross profit?'];
    await page.goto(B + '#/history'); await page.reload(); await page.waitForSelector('table.tbl');
    for (const q of qs) await page.locator('tr', { has: page.locator(`td.clip:text-is("${q}")`) }).first().locator('input[type=checkbox]').check();
    await page.click('button:has-text("Generate report")'); await page.waitForSelector('.modal .bi-pick-row');
    await page.locator('.modal select:has(option[value="retail"])').selectOption('retail');
    await page.click('.modal footer .primary'); await page.waitForSelector('.modal .bi-report.executive', { timeout: 30000 });
    const heads = await page.locator('.modal .bi-report > section.bi-section > h2').allTextContents();
    if (!heads.includes('Retail KPIs') || !heads.includes('Sales, footfall and baskets') || !heads.includes('Margins and markdowns')) throw new Error('heads ' + heads.join('|'));
    await page.click('.modal footer button:has-text("Discard")');
  });

  await step('admin settings: the totals switch, off by default', async () => {
    await page.goto(B + '#/admin/settings'); await page.reload();
    const card = page.locator('.card', { has: page.locator('h2:text-is("AI Powered BI Assistant")') });
    if (await card.locator('input[type=checkbox]').isChecked()) throw new Error('on by default');
    await card.screenshot({ path: `${OUT}/bi-settings.png` });
  });

  console.log('console errors:', errors.length ? errors.join(' | ') : 'none');
  await browser.close();
})();
