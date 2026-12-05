// Layout at different window sizes and browser zooms (a zoom of 150% on a 1920 px screen is a 1280 px window; 200% is 960 px; 250% is 768 px):
// the menu and the chat list, expanded and collapsed, never push the page sideways, never hide the menu links, never take more than 40%
// of the window, and give the area back when collapsed. Usage: node tests/e2e/layout.js <screenshot dir>
const { chromium } = require('playwright');
const OUT = process.argv[2], B = 'http://localhost:8010/';
(async () => {
  const browser = await chromium.launch();
  const page = await (await browser.newContext({ viewport: { width: 1600, height: 900 } })).newPage(); page.setDefaultTimeout(15000);
  const errors = []; page.on('console', m => { if (m.type() === 'error' && !/40[13]/.test(m.text())) errors.push(m.text()); }); page.on('pageerror', e => errors.push('PAGEERROR ' + e.message));
  const step = async (name, fn) => { try { await fn(); console.log('ok  ', name); } catch (e) { console.log('FAIL', name, '-', e.message.split('\n')[0]); await page.screenshot({ path: `${OUT}/FAIL-${name.replace(/\W+/g, '_').slice(0, 60)}.png` }).catch(() => {}); } };
  await page.goto(B); await page.evaluate(async () => { await fetch('/api/auth/login', { method: 'POST', headers: { 'X-Requested-With': 'fetch', 'Content-Type': 'application/json' }, body: JSON.stringify({ email: 'admin@example.com', password: 'Admin-Passw0rd!' }) }); });
  const setState = async (menu, chats) => page.evaluate(([m, c]) => { localStorage.setItem('askdata.panel.menu', JSON.stringify({ w: 208, docked: m, pinned: true })); localStorage.setItem('askdata.panel.chats', JSON.stringify({ w: 520, docked: c, pinned: true })); }, [menu, chats]);
  const measure = () => page.evaluate(() => {
    const r = s => document.querySelector(s)?.getBoundingClientRect();
    const links = [...document.querySelectorAll('.nav a')].filter(a => { const b = a.getBoundingClientRect(); return b.width > 20 && b.height > 8 && getComputedStyle(a).visibility !== 'hidden'; }).length;
    return { vw: innerWidth, over: document.documentElement.scrollWidth - innerWidth, links, nav: r('.nav')?.width, convs: r('.convs')?.width, thread: r('.thread-col')?.width, hasConvs: !!document.querySelector('.convs') && getComputedStyle(document.querySelector('.convs')).display !== 'none' };
  });
  for (const w of [2560, 1920, 1280, 1000, 880, 768]) {
    for (const [menu, chats] of [[true, true], [false, true], [true, false], [false, false]]) {
      await step(`${w}px wide, menu ${menu ? 'open' : 'collapsed'}, chats ${chats ? 'open' : 'collapsed'}`, async () => {
        await page.setViewportSize({ width: w, height: 800 }); await setState(menu, chats);
        await page.goto(B + '#/ask'); await page.reload(); await page.waitForSelector('.thread-col'); await page.waitForTimeout(250);
        const m = await measure();
        if (m.over > 1) throw new Error(`the page is ${m.over}px wider than the window`);
        if ((menu || w <= 900) && m.links < 4) throw new Error(`only ${m.links} menu links are visible`);
        if (w > 900) {
          const cap = Math.round(w * 0.4) + 1;
          if (menu && m.nav > cap) throw new Error(`menu ${m.nav}px is more than 40% of ${w}`);
          if (!menu && m.nav > 60) throw new Error(`collapsed menu still ${m.nav}px`);
          if (chats && m.convs > cap) throw new Error(`chat list ${m.convs}px is more than 40% of ${w}`);
          if (!chats && m.convs > 60) throw new Error(`collapsed chat list still ${m.convs}px`);
          if (m.thread < w * 0.3) throw new Error(`the conversation only has ${m.thread}px of ${w}`);
        } else if (m.thread < w * 0.9) throw new Error(`on a narrow window the conversation has ${m.thread}px of ${w}`);
        if (w === 1280 || w === 880) await page.screenshot({ path: `${OUT}/layout-${w}-${menu ? 'menu' : 'nomenu'}-${chats ? 'chats' : 'nochats'}.png` });
      });
    }
  }
  await step('the window is resized while the panels are open: the page follows without a reload', async () => {
    await setState(true, true); await page.setViewportSize({ width: 1600, height: 800 }); await page.goto(B + '#/ask'); await page.reload(); await page.waitForSelector('.thread-col');
    const wide = await measure();
    await page.setViewportSize({ width: 1000, height: 800 }); await page.waitForTimeout(300);
    const small = await measure();
    if (small.over > 1 || small.convs > 401 || small.nav > 401) throw new Error('after shrinking: ' + JSON.stringify(small));
    if (!(small.thread > 300)) throw new Error('conversation squeezed to ' + small.thread);
    await page.setViewportSize({ width: 1600, height: 800 }); await page.waitForTimeout(300);
    const back = await measure();
    if (Math.abs(back.convs - wide.convs) > 2) throw new Error(`chat list ${wide.convs} -> ${back.convs} after growing back`);
  });
  await step('the toggle buttons collapse and expand both panels and give the room back', async () => {
    await setState(true, true); await page.setViewportSize({ width: 1400, height: 800 }); await page.goto(B + '#/ask'); await page.reload(); await page.waitForSelector('.convs .dock-close');
    const open = await measure();
    await page.click('.nav .dock-close'); await page.click('.convs .dock-close'); await page.waitForTimeout(200);
    const shut = await measure();
    if (!(shut.nav < 60 && shut.convs < 60 && shut.thread > open.thread + 300)) throw new Error('collapsed: ' + JSON.stringify(shut) + ' open: ' + JSON.stringify(open));
    await page.click('.nav .dock-open'); await page.click('.convs .dock-open'); await page.waitForTimeout(200);
    const again = await measure();
    if (Math.abs(again.thread - open.thread) > 2 || Math.abs(again.nav - open.nav) > 2) throw new Error('expanded again: ' + JSON.stringify(again));
  });
  console.log(errors.length ? 'console errors: ' + errors.join(' | ') : 'console errors: none');
  await browser.close();
})();
