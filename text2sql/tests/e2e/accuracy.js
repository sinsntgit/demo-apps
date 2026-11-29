// Accuracy tests page: choose a data model, question set and AI model, run, watch progress, read the results by category and
// question. Uses the stand-in model, marked as a demo stand-in, so the page must say so.
// Usage: node tests/e2e/accuracy.js <screenshot dir>
const { chromium } = require('playwright');
const OUT = process.argv[2], B = 'http://localhost:8010/';
(async () => {
  const browser = await chromium.launch();
  const page = await (await browser.newContext({ viewport: { width: 1320, height: 900 } })).newPage(); page.setDefaultTimeout(20000);
  const errors = []; page.on('console', m => { if (m.type() === 'error' && !/40[013]/.test(m.text())) errors.push(m.text()); }); page.on('pageerror', e => errors.push('PAGEERROR ' + e.message));
  const call = (method, path, body) => page.evaluate(async ([m, u, b]) => (await fetch(u, { method: m, headers: { 'X-Requested-With': 'fetch', 'Content-Type': 'application/json' }, body: b ? JSON.stringify(b) : undefined })).json(), [method, path, body]);
  const step = async (name, fn) => { try { await fn(); console.log('ok  ', name); } catch (e) { console.log('FAIL', name, '-', e.message.split('\n')[0]); await page.screenshot({ path: `${OUT}/FAIL-${name.replace(/\W+/g, '_')}.png` }); } };
  await page.goto(B); await call('POST', '/api/auth/login', { email: 'admin@example.com', password: 'Admin-Passw0rd!' });
  await call('POST', '/api/admin/models', { name: 'Demo model', provider: 'openai_compatible', model_id: 'fake-1', base_url: 'http://127.0.0.1:8765/v1', is_default: true, is_demo: true });

  await step('the page is in the menu for admins and offers the golden set', async () => {
    await page.goto(B + '#/accuracy'); await page.reload(); await page.waitForSelector('h1:text-is("Accuracy tests")');
    if (!(await page.locator('.nav').innerText()).includes('Accuracy tests')) throw new Error('not in the menu');
    const sets = await page.locator('label.field', { hasText: 'Question set' }).locator('option').allTextContents();
    if (!sets[0].includes('Golden questions (fmcg-golden-3) · 49 questions')) throw new Error('sets: ' + sets);
    await page.screenshot({ path: `${OUT}/accuracy-start.png`, clip: { x: 0, y: 0, width: 1320, height: 560 } });
  });

  await step('run the golden set; progress, then results by category and question', async () => {
    await page.click('button:has-text("Run accuracy test")');
    await page.waitForSelector('.banner.info:has-text("Running")');
    await page.waitForSelector('.banner.info:has-text("Running")', { state: 'detached', timeout: 180000 });
    await page.waitForSelector('.kpi .l:text-is("Passed")');
    const tiles = await page.locator('.kpis').innerText();
    if (!tiles.includes('All passed') || !tiles.includes('Reworded')) throw new Error('tiles: ' + tiles);
    if (!(await page.locator('.banner.warn').first().innerText()).includes('demo stand-in')) throw new Error('demo warning missing');
    const failed = await page.locator('.card table.tbl').last().locator('tbody tr').count();
    if (failed < 10) throw new Error('not-passed list ' + failed);
    await page.setViewportSize({ width: 1320, height: 1700 }); await page.waitForTimeout(400);
    await page.screenshot({ path: `${OUT}/accuracy-results.png`, fullPage: false });
    await page.setViewportSize({ width: 1320, height: 900 });
    await page.click('.card button:text-is("All")');
    if ((await page.locator('.card table.tbl').last().locator('tbody tr').count()) !== 49) throw new Error('all questions not listed');
    const row = page.locator('.runs, table.tbl').first().locator('tbody tr').first();
    if (!(await row.innerText()).includes('demo stand-in')) throw new Error('run list lacks the demo label');
  });

  await step('an answer shows where it came from and the definitions behind it', async () => {
    const fmcg = (await call('GET', '/api/connections')).find(c => c.name === 'Sample: FMCG distribution');
    await page.goto(B + '#/ask'); await page.reload(); await page.waitForSelector('.composer textarea');
    await page.selectOption('.ask-bar select >> nth=0', String(fmcg.id));
    await page.fill('.composer textarea', 'What is net sales and gross margin by channel?'); await page.keyboard.press('Enter');
    await page.waitForSelector('.run .chart-box canvas', { timeout: 30000 });
    const badge = await page.locator('.run .answer-source').innerText();
    if (!badge.includes('Demo answer')) throw new Error('badge: ' + badge);
    const defs = page.locator('.run .measure-def');
    if ((await defs.count()) !== 3) throw new Error('definitions: ' + await defs.count());
    await defs.nth(2).locator('summary').click();
    const gm = await defs.nth(2).innerText();
    if (!gm.includes('Gross margin %') || !gm.includes('never an average') || !gm.includes('Not yet decided')) throw new Error('gm: ' + gm);
    const res = page.locator('.run .sec', { has: page.locator('h3:text-is("Result")') }).last();
    await res.scrollIntoViewIfNeeded(); await page.waitForTimeout(400);
    await res.screenshot({ path: `${OUT}/answer-definitions.png` });
  });

  await step('Training → Measures: approved list, add, approve, versions', async () => {
    const fmcg = (await call('GET', '/api/connections')).find(c => c.name === 'Sample: FMCG distribution');
    await page.goto(B + `#/training/${fmcg.id}`); await page.reload();
    await page.click('.tabs button:has-text("Measures")'); await page.waitForSelector('table.tbl >> text=Gross margin %');
    if ((await page.locator('table.tbl tbody tr').count()) !== 11) throw new Error('rows');
    await page.setViewportSize({ width: 1320, height: 1100 }); await page.waitForTimeout(300);
    await page.screenshot({ path: `${OUT}/measures-list.png` });
    await page.setViewportSize({ width: 1320, height: 900 });
    await page.click('button:has-text("Add measure")');
    const m = page.locator('.modal');
    await m.locator('label.field', { hasText: 'Name' }).first().locator('input').fill('Average invoice value');
    await m.locator('label.field', { hasText: 'Key' }).locator('input').fill('avg_invoice_value');
    await m.locator('label.field', { hasText: 'Formula' }).locator('textarea').fill('Net sales divided by the number of invoices.');
    await m.locator('label.field', { hasText: 'Adding up' }).locator('select').selectOption('ratio');
    await m.locator('label.field', { hasText: 'Open business decisions' }).locator('textarea').fill('Count cancelled invoices?');
    await page.setViewportSize({ width: 1320, height: 1400 }); await page.waitForTimeout(300);
    await m.screenshot({ path: `${OUT}/measures-edit.png` });
    await page.setViewportSize({ width: 1320, height: 900 });
    await page.click('.modal footer .primary'); await page.waitForSelector('.toast:has-text("waiting for approval")');
    const row = page.locator('table.tbl tbody tr', { hasText: 'Average invoice value' });
    if (!(await row.innerText()).includes('draft')) throw new Error('not a draft');
    await row.locator('button:has-text("Approve")').click(); await page.click('.modal footer .primary');
    await page.waitForSelector('.toast:has-text("Approved")');
    if (!(await page.locator('table.tbl tbody tr', { hasText: 'Average invoice value' }).innerText()).includes('approved v1')) throw new Error('not approved');
    await page.locator('table.tbl tbody tr', { hasText: 'Average invoice value' }).locator('button:has-text("Versions")').click();
    await page.waitForSelector('.modal .badge:text-is("approved")');
  });

  console.log('console errors:', errors.length ? errors.join(' | ') : 'none');
  await browser.close();
})();
