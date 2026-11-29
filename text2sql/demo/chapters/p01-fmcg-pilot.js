// Short pilot walkthrough (not part of the full video: record with  node demo/record.js p01-fmcg-pilot,
// assemble with  python3 demo/assemble_short.py p01-fmcg-pilot <output-dir>). Six FMCG questions, their charts, and the
// "Sales, Profitability and Receivables Review" built from them by the AI based Business Intelligence Assistant.
const { sleep, vo } = require('../lib');
const state = require('../out/state.json');
exports.step = 'FMCG pilot';
const QS = [
  ['What is monthly net sales?', 'Monthly net sales, as a trend. Nineteen months, April twenty twenty-five to October twenty twenty-six, in rupees.'],
  ['What is sales by product category?', 'Net sales by product category. Dairy and staples lead.'],
  ['Which customers generate the highest gross profit?', 'The fifteen customers with the highest gross profit, with their gross margin.'],
  ['Which products have declining gross margins?', 'Products whose gross margin fell in the last three months: ghee, sunflower oil, masala chips.'],
  ['What is outstanding receivables by ageing bucket?', 'Outstanding receivables by ageing bucket, kept in their natural order, from not yet due to over ninety days.'],
  ['Which customers have overdue balances above 60 days?', 'And the customers with balances overdue by more than sixty days, against their credit limit.'],
];

exports.run = async r => {
  const p = r.page;
  const fmcg = (await p.evaluate(async () => (await fetch('/api/connections')).json())).find(c => c.name === 'Sample: FMCG distribution');
  await r.intro('FMCG pilot', 'Six business questions → one management report', 'AskData · illustrative sample data', 3400, undefined,
    vo('This is the F M C G pilot. A distributor asks six everyday business questions in plain English, and gets a management report from the answers.'));

  r.mark('hl-start');
  await r.say('The data model: an invented FMCG distributor in India. Customers, products, invoices and payments, in **rupees**.', async () => {
    await r.select('.ask-bar select >> nth=0', String(fmcg.id)); await sleep(700);
    await r.select('.ask-bar select >> nth=1', String(state.fast)); await sleep(500);
  }, 5200);

  for (let i = 0; i < QS.length; i++) {
    const [q, line] = QS[i];
    const before = await p.locator('.run').count();
    await r.clearCaption();
    await r.type('.composer textarea', q, 34);
    await p.keyboard.press('Enter');
    await p.waitForFunction(n => { const rs = document.querySelectorAll('.run'); const l = rs[rs.length - 1];
      return rs.length > n && l && (l.querySelector('.chart-box canvas') || l.querySelector('table.tbl')); }, before, { timeout: 60000 });
    await sleep(600);
    const run = p.locator('.run').last();
    await r.say(line, async () => {
      await r.reveal(run.locator('.chart-box, table.tbl').first(), 'center', 1200);
      if (i === 0) await r.ring('.run >> nth=-1 >> pre.sql');
    }, 4200);
    if (i === 0) {
      await r.ring(null, false);
      await r.say('Each answer shows the SQL the AI wrote, run **read-only** on the data. The figures come from the data, never from the AI.', null, 4800);
    }
  }

  await r.say('Now turn the six answers into a report. In History, tick them and choose **Generate report**.', async () => {
    await p.goto(p.url().replace(/#.*$/, '#/history')); await p.waitForSelector('table.tbl'); await sleep(600);
    for (const [q] of QS) await r.click(p.locator('tr', { has: p.locator(`td.clip:text-is("${q}")`) }).first().locator('input[type=checkbox]'));
    await sleep(400);
  }, 6000);
  await r.say('Pick the template: **Sales, Profitability and Receivables Review**, for the CFO.', async () => {
    await r.click('button:has-text("Generate report")'); await p.waitForSelector('.modal .bi-pick-row'); await sleep(500);
    await r.select(p.locator('.modal label.field', { hasText: 'Template' }).locator('select'), 'sales_profit_receivables');
    await r.select(p.locator('.modal label.field', { hasText: 'Audience' }).locator('select'), 'CFO');
    await r.ring('.modal .banner.info');
  }, 5600);
  await r.ring(null, false);
  await r.say('The AI sees only the questions and column names, no figures. It plans the sections and picks the charts.', async () => {
    await r.click('.modal footer .primary');
    await p.waitForSelector('.modal .bi-report', { timeout: 60000 }); await sleep(800);
  }, 5200);
  await r.say('Every number is computed by the platform: key figures in **lakh and crore**, marked as illustrative sample data.', async () => {
    await r.reveal('.modal .bi-report .bi-items', 'start', 1500);
  }, 5600);
  await r.say('Save it. From now on it re-runs with the latest data for whoever opens it.', async () => {
    await r.click('.modal footer button:has-text("Save report")');
    await p.waitForSelector('.page-head button:has-text("Versions")'); await sleep(1200);
  }, 4200);
  await r.say('Net sales by month, with the latest month against the one before.', async () => {
    await r.reveal(p.locator('.bi-section', { has: p.locator('h2', { hasText: 'monthly net sales' }) }).first(), 'start', 2200);
  }, 4200);
  await r.say('Receivables ageing: sixteen crore outstanding, buckets in order, with the detail in rupees.', async () => {
    await r.reveal(p.locator('.bi-section', { has: p.locator('h2', { hasText: 'ageing bucket' }) }).first(), 'start', 2600);
  }, 5000);
  await r.say('Export it as **PDF, PowerPoint or Excel**, or schedule it by email. Each person gets their own figures.', async () => {
    await p.evaluate(() => window.scrollTo({ top: 0, behavior: 'smooth' })); await sleep(700);
    await r.click('.page-head .menu > button'); await sleep(1800);
    await r.click('.page-head', { fx: 0.2, fy: 0.5 });
  }, 5200);
  r.mark('hl-end');
  await r.card('Ask your data.\nGet the report.', '', 'Recorded with a stand-in AI model on invented sample data');
  await sleep(await r.voice(vo('Recorded with a stand-in A I model, on invented sample data. Ask your data, and get the report.')) + 1500);
};
