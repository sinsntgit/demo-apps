// Answer first (part E): the answer's headline, period and condition chips and "How this was calculated" come before the data and
// the SQL; a figure opens the records behind it; zero, blank, not applicable and hidden values look different.
// Usage: node tests/e2e/answers.js <screenshot dir>
const { chromium } = require('playwright');
const OUT = process.argv[2], B = 'http://localhost:8010/';
(async () => {
  const browser = await chromium.launch();
  const page = await (await browser.newContext({ viewport: { width: 1320, height: 1000 } })).newPage(); page.setDefaultTimeout(20000);
  const errors = []; page.on('console', m => { if (m.type() === 'error' && !/40[013]/.test(m.text())) errors.push(m.text()); }); page.on('pageerror', e => errors.push('PAGEERROR ' + e.message));
  const call = (method, path, body) => page.evaluate(async ([m, u, b]) => (await fetch(u, { method: m, headers: { 'X-Requested-With': 'fetch', 'Content-Type': 'application/json' }, body: b ? JSON.stringify(b) : undefined })).json(), [method, path, body]);
  const step = async (name, fn) => { try { await fn(); console.log('ok  ', name); } catch (e) { console.log('FAIL', name, '-', e.message.split('\n')[0]); await page.screenshot({ path: `${OUT}/FAIL-${name.replace(/\W+/g, '_')}.png` }); } };
  await page.goto(B); await call('POST', '/api/auth/login', { email: 'admin@example.com', password: 'Admin-Passw0rd!' });
  await call('POST', '/api/admin/models', { name: 'Demo model', provider: 'openai_compatible', model_id: 'fake-1', base_url: 'http://127.0.0.1:8765/v1', is_default: true, is_demo: true });
  const fm = (await call('GET', '/api/connections')).find(c => c.name === 'Sample: FMCG distribution');
  const run = () => page.locator('.run').last();

  await step('the answer comes first, with period chips and how it was calculated', async () => {
    await page.goto(B + '#/ask'); await page.reload(); await page.waitForSelector('.composer textarea');
    await page.selectOption('.ask-bar select >> nth=0', String(fm.id));
    await page.fill('.composer textarea', 'What were the credit notes by reason this financial year?'); await page.keyboard.press('Enter');
    await page.waitForSelector('.run .answer .headline');
    const order = await run().evaluate(el => [...el.querySelectorAll('.sec h3')].map(x => x.textContent));
    if (order[0] !== 'Answer' || order.indexOf('Result') > order.findIndex(t => /SQL/.test(t))) throw new Error('order: ' + order);
    const chips = await run().locator('.fchips').innerText();
    if (!chips.includes('Apr 1, 2026') && !chips.includes('1 Apr 2026')) throw new Error('chips: ' + chips);
    if (!chips.includes('Sample data')) throw new Error('chips: ' + chips + ' / ' + await run().locator('.fchips').innerHTML());
    await run().locator('details.calc summary').click();
    const calc = await run().locator('details.calc').innerText();
    for (const w of ['Data model', 'Period', 'Conditions asked for', 'credit note date from 2026-04-01', 'Answer number', 'Demo stand-in'])
      if (!calc.includes(w)) throw new Error('panel lacks ' + w);
    await run().locator('.answer').screenshot({ path: `${OUT}/answer-first.png` });
  });

  await step('a figure opens the records behind it', async () => {
    await page.fill('.composer textarea', 'What is net sales by region?'); await page.keyboard.press('Enter');
    await page.waitForFunction(() => document.querySelectorAll('.run').length === 2 && document.querySelectorAll('.run')[1].querySelector('.answer .headline'));
    await run().locator('button:text-is("Table")').click();
    const cell = run().locator('td.drill').first(); await cell.click();
    await page.waitForSelector('.modal table.tbl');
    const head = await page.locator('.modal').innerText();
    if (!/region: \w+/.test(head) || !head.includes('500 records')) throw new Error('records head: ' + head.slice(0, 200));
    await page.locator('.modal').screenshot({ path: `${OUT}/drill-records.png` });
    await page.click('.modal footer button:text-is("Close")');
    if (await page.locator('.modal').count()) throw new Error('not closed');
  });

  await step('zero, blank, not applicable and hidden look different', async () => {
    await run().locator('button:has-text("Edit SQL")').click();
    await run().locator('textarea.sql-edit').fill("SELECT 'North' AS region, 0 AS net_sales, NULL AS gross_margin_pct, NULL AS city UNION ALL SELECT 'South', 120.5, 12.5, 'Pune'");
    await run().locator('button:has-text("Run edited SQL")').click();
    await page.waitForFunction(() => document.querySelectorAll('.run')[1].querySelector('.tbl td.na'));
    const first = await run().locator('.tbl tbody tr').first().innerText();
    if (!first.includes('0') || !first.includes('n/a') || !first.includes('—')) throw new Error('row: ' + first);
    if (!(await run().locator('.empty-legend').innerText()).includes('0 is a real zero')) throw new Error('legend missing');
    if (await run().locator('td.drill').count()) throw new Error('a list of values offers drill-through');
    await run().locator('.sec', { has: page.locator('h3:text-is("Result")') }).screenshot({ path: `${OUT}/answer-empty-values.png` });
  });

  await step('a condition chip can be dropped by asking again', async () => {
    await run().locator('button:has-text("Edit SQL")').click();
    await run().locator('textarea.sql-edit').fill("SELECT c.region, SUM(i.net_amount) AS net FROM invoices i JOIN customers c ON c.customer_id = i.customer_id WHERE c.channel = 'Modern Trade' AND i.invoice_date >= '2026-04-01' GROUP BY 1");
    await run().locator('button:has-text("Run edited SQL")').click();
    await page.waitForFunction(() => [...document.querySelectorAll('.run')[1].querySelectorAll('.fchip')].some(c => c.textContent.includes('channel is Modern Trade')));
    await run().locator('.fchip:has-text("channel is Modern Trade") .fchip-x').click();
    await page.waitForFunction(() => document.querySelectorAll('.run').length === 3);
    if (!(await page.locator('.q').last().innerText()).includes('without the condition: channel is Modern Trade')) throw new Error('follow-up not asked');
  });

  await step('industry samples: questions to try on the Ask page, and a ready-made report for each', async () => {
    const mfg = (await call('GET', '/api/connections')).find(c => c.name === 'Sample: Manufacturing');
    if (!mfg || mfg.industry !== 'manufacturing') throw new Error('manufacturing sample missing');
    await page.goto(B + '#/ask'); await page.reload(); await page.waitForSelector('.composer textarea');
    await page.selectOption('.ask-bar select >> nth=0', String(mfg.id));
    await page.waitForSelector('.try-these .chip');
    const chips = await page.locator('.try-these .chip').allTextContents();
    if (chips.length < 9 || !chips.includes('What is OEE by production line?')) throw new Error('chips: ' + chips.join('|'));
    await page.locator('.empty').screenshot({ path: `${OUT}/ask-try-these.png` });
    await page.locator('.try-these .chip:text-is("What is OEE by production line?")').click();
    await page.waitForSelector('.run .answer .headline');
    if (!(await page.locator('.run .answer').innerText()).includes('for each of 4 lines')) throw new Error('answer');
    await page.goto(B + '#/reports'); await page.reload();
    for (const t of ['Plant and business review', 'Underwriting review', 'Logistics operations review', 'SaaS business review', 'Hospital performance review'])
      await page.waitForSelector(`text=${t}`);
    await page.click('text=Hospital performance review');
    await page.waitForSelector('.bi-report.executive section.bi-section h2');
    const heads = await page.locator('.bi-report > section.bi-section > h2').allTextContents();
    for (const want of ['Executive summary', 'Hospital KPIs', 'Patient volume', 'Capacity and occupancy']) if (!heads.includes(want)) throw new Error('heads ' + heads.join('|'));
    await page.setViewportSize({ width: 1320, height: 2200 }); await page.waitForTimeout(900);
    await page.screenshot({ path: `${OUT}/sample-report-healthcare.png`, clip: { x: 0, y: 0, width: 1320, height: 2200 } });
    await page.setViewportSize({ width: 1320, height: 1000 });
  });

  console.log('console errors:', errors.length ? errors.join(' | ') : 'none');
  await browser.close();
})();
