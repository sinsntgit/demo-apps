import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import http from 'node:http';
import { createRequire } from 'node:module';
const { SMTPServer } = createRequire(import.meta.url)('smtp-server');

// ---- fake SMTP server (captures mail) and fake Claude API ----
const inbox = []; let rejectAddr = null;
const smtp = new SMTPServer({
  authOptional: false, logger: false,
  onAuth(auth, _s, cb) { const ok = (auth.username === 'santosh@syncsense.in' && auth.password === 'app-pass-1234') || (auth.username === 'titan@syncsense.in' && auth.password === 'P#ss w0rd é$!&"<>'); ok ? cb(null, { user: 1 }) : cb(Object.assign(new Error('authentication failed: '), { responseCode: 535 })); },
  onRcptTo(addr, _s, cb) { if (addr.address === rejectAddr) { const e = new Error('550 mailbox unavailable'); e.responseCode = 550; return cb(e); } cb(); },
  onData(stream, session, cb) { let raw = ''; stream.on('data', (c) => (raw += c)); stream.on('end', () => { inbox.push({ raw, to: session.envelope.rcptTo.map((r) => r.address), from: session.envelope.mailFrom.address }); cb(); }); },
});
const aiCalls = [];
const ai = http.createServer((req, res) => {
  let b = ''; req.on('data', (c) => (b += c)); req.on('end', () => {
    aiCalls.push({ headers: req.headers, body: JSON.parse(b) });
    if (req.headers['x-api-key'] !== 'sk-ant-test-key') { res.writeHead(401, { 'content-type': 'application/json' }); return res.end('{"error":{"message":"invalid x-api-key"}}'); }
    const draft = { subject: 'Meet Ovantaa CRM', subject_alternatives: ['A', 'B', 'C'], preheader: 'Pre', body_html: '<p onclick="x()">Hello {{first_name|there}}</p><script>alert(1)</script><a href="javascript:alert(1)">bad</a><a href="https://example.com/go">Go</a>' };
    res.writeHead(200, { 'content-type': 'application/json' });
    res.end(JSON.stringify({ model: 'claude-sonnet-5-5', content: [{ type: 'text', text: 'Here you go:\n' + JSON.stringify(draft) }] }));
  });
});
await new Promise((r) => smtp.listen(0, '127.0.0.1', r)); await new Promise((r) => ai.listen(0, '127.0.0.1', r));
process.env.DB_PATH = ':memory:'; process.env.SESSION_SECRET = 'feat-secret'; process.env.SEND_DELAY_MS = '1';
process.env.SMTP_TIMEOUT_MS = '1200'; process.env.BASE_URL = 'http://crm.test'; process.env.SMTP_TLS_INSECURE = '1';
process.env.ANTHROPIC_BASE_URL = `http://127.0.0.1:${ai.address().port}`;
const { server } = await import('../server/index.js');
const { seedIfEmpty } = await import('../server/seed.js');
const { db } = await import('../server/db.js');
const { processCampaign } = await import('../server/campaigns.js');

let base, cookie = '';
before(async () => { seedIfEmpty(); await new Promise((r) => server.listen(0, r)); base = `http://localhost:${server.address().port}`; });
after(() => { server.close(); smtp.close(); ai.close(); });
async function api(method, path, body, { nocookie, ck } = {}) {
  const r = await fetch(base + path, { method, headers: { ...(body ? { 'Content-Type': 'application/json' } : {}), ...(nocookie ? {} : { cookie: ck ?? cookie }) }, body: body ? JSON.stringify(body) : undefined });
  const sc = r.headers.get('set-cookie'); if (sc && path.includes('login') && !ck) cookie = sc.split(';')[0];
  const t = await r.text(); let j; try { j = JSON.parse(t); } catch { j = t; }
  return { status: r.status, body: j };
}
const wait = async (fn, ms = 6000) => { const t = Date.now(); while (Date.now() - t < ms) { const v = await fn(); if (v) return v; await new Promise((r) => setTimeout(r, 40)); } return null; };
const smtpSender = (extra = {}) => ({ label: 'Santosh (SyncSense)', from_name: 'Santosh T', from_email: 'santosh@syncsense.in', host: '127.0.0.1', port: smtp.server.address().port, secure: false, username: 'santosh@syncsense.in', password: 'app-pass-1234', delay_ms: 0, ...extra });

test('login', async () => { assert.equal((await api('POST', '/api/auth/login', { email: 'admin@ovantaa.com', password: 'Ovantaa@123' }, { nocookie: true })).status, 200); });

test('senders: validation, encrypted password, never returned, verify + test send', async () => {
  assert.equal((await api('POST', '/api/senders', { label: 'x', from_email: 'bad' })).status, 400);
  assert.equal((await api('POST', '/api/senders', { label: 'x', from_email: 'a@b.co', mode: 'smtp' })).status, 400, 'host required');
  const bad = await api('POST', '/api/senders', smtpSender({ password: 'wrong' }));
  const v1 = await api('POST', `/api/senders/${bad.body.id}/verify`);
  assert.equal(v1.body.ok, false); assert.match(v1.body.error, /Authentication failed/);
  const good = await api('POST', '/api/senders', smtpSender({ is_default: true }));
  assert.equal(good.status, 200); assert.equal(good.body.has_password, true); assert.equal(good.body.password, undefined);
  assert.ok(!JSON.stringify((await api('GET', '/api/senders')).body).includes('app-pass-1234'));
  const stored = db.prepare('SELECT password_enc FROM senders WHERE id=?').get(good.body.id).password_enc;
  assert.ok(stored.startsWith('v1:') && !stored.includes('app-pass'));
  assert.equal((await api('POST', `/api/senders/${good.body.id}/verify`)).body.ok, true);
  const t = await api('POST', `/api/senders/${good.body.id}/test`, { to: 'me@example.com' });
  assert.equal(t.status, 200); assert.equal(t.body.simulated, false);
  const m = await wait(() => inbox.find((x) => x.to.includes('me@example.com')));
  assert.ok(m); assert.equal(m.from, 'santosh@syncsense.in'); assert.match(m.raw, /From: "?Santosh T"? <santosh@syncsense.in>/);
  // wrong-password sender reports a readable failure on test send
  const f = await api('POST', `/api/senders/${bad.body.id}/test`, { to: 'x@example.com' });
  assert.equal(f.status, 400); assert.match(f.body.error, /Authentication failed/);
  await api('DELETE', `/api/senders/${bad.body.id}`);
  // multiple senders, single default
  const s2 = await api('POST', '/api/senders', { label: 'Janvi', from_email: 'janvi@syncsense.in', mode: 'simulate', is_default: true });
  const list = (await api('GET', '/api/senders')).body; assert.equal(list.filter((s) => s.is_default).length, 1); assert.equal(list.find((s) => s.is_default).id, s2.body.id);
  await api('PUT', `/api/senders/${good.body.id}`, { ...smtpSender(), is_default: true });
  assert.equal((await api('GET', '/api/senders')).body.find((s) => s.is_default).label, 'Santosh (SyncSense)');
});

test('passwords with spaces/special characters survive storage; pasted outer spaces are trimmed; error names the provider', async () => {
  const t = await api('POST', '/api/senders', smtpSender({ label: 'Titan-like', from_email: 'titan@syncsense.in', username: 'titan@syncsense.in', host: '127.0.0.1', password: '  P#ss w0rd é$!&"<>  ' }));
  assert.equal(t.status, 200);
  assert.equal((await api('POST', `/api/senders/${t.body.id}/verify`)).body.ok, true);
  const bad = await api('PUT', `/api/senders/${t.body.id}`, { ...smtpSender({ label: 'Titan-like', from_email: 'titan@syncsense.in', username: 'titan@syncsense.in' }), password: 'nope' });
  const v = await api('POST', `/api/senders/${bad.body.id}/verify`);
  assert.equal(v.body.ok, false); assert.match(v.body.error, /server was reached but rejected the login/);
  await api('PUT', `/api/senders/${t.body.id}`, { ...smtpSender({ label: 'Titan-like', from_email: 'titan@syncsense.in', username: 'titan@syncsense.in' }), password: '' }); // blank keeps saved ('nope')
  assert.equal((await api('POST', `/api/senders/${t.body.id}/verify`)).body.ok, false, 'blank password keeps the previously saved one');
  await api('DELETE', `/api/senders/${t.body.id}`);
});

test('a server that greets too slowly gets a clear message (not "cannot reach")', async () => {
  const net = await import('node:net');
  const slow = net.createServer((sock) => { setTimeout(() => { try { sock.write('220 slow.example ESMTP\r\n'); } catch {} }, 4000); sock.on('error', () => {}); });
  await new Promise((r) => slow.listen(0, '127.0.0.1', r));
  const s = await api('POST', '/api/senders', { label: 'Slow', from_email: 'slow@syncsense.in', host: '127.0.0.1', port: slow.address().port, username: 'x', password: 'y' });
  const v = await api('POST', `/api/senders/${s.body.id}/verify`);
  assert.equal(v.body.ok, false); assert.match(v.body.error, /did not greet us within/); assert.match(v.body.error, /wait 15/);
  await api('DELETE', `/api/senders/${s.body.id}`); slow.close();
});

test('campaign sends through SMTP sender: headers, tracking, per-recipient failure, statuses', async () => {
  const sender = (await api('GET', '/api/senders')).body.find((s) => s.is_default);
  const seg = await api('POST', '/api/segments', { name: 'vip', filter: { match: 'all', rules: [{ field: 'tags', op: 'is', value: 'vip' }] } });
  const prev = await api('POST', '/api/segments/preview', { filter: { match: 'all', rules: [{ field: 'tags', op: 'is', value: 'vip' }] } });
  assert.ok(prev.body.emailable >= 3);
  rejectAddr = prev.body.sample[0].email; inbox.length = 0;
  const c = await api('POST', '/api/campaigns', { name: 'SMTP camp', subject: 'Hi {{first_name|there}}', body_html: '<p>Hello</p><a href="https://example.org/x">x</a>', segment_id: seg.body.id, sender_id: sender.id });
  const L = await api('POST', `/api/campaigns/${c.body.id}/launch`);
  assert.equal(L.status, 200); assert.equal(L.body.simulated, false);
  const done = await wait(async () => (await api('GET', `/api/campaigns/${c.body.id}`)).body.status === 'sent');
  assert.ok(done);
  const d = (await api('GET', `/api/campaigns/${c.body.id}`)).body;
  assert.equal(d.stats.failed, 1); assert.equal(d.stats.sent, L.body.recipients - 1); assert.equal(d.simulated, 0);
  assert.match(d.stats.failures[0].error, /Rejected by server/);
  const mails = inbox.filter((m) => m.raw.includes('List-Unsubscribe'));
  assert.equal(mails.length, d.stats.sent);
  assert.match(mails[0].raw, /List-Unsubscribe-Post: List-Unsubscribe=One-Click/); assert.match(mails[0].raw.replace(/=\r?\n/g, ""), /crm\.test\/t\/o\//); assert.match(mails[0].raw, /From: "?Santosh T"?/);
  const rec = (await api('GET', `/api/campaigns/${c.body.id}/recipients`)).body;
  assert.ok(rec.some((r) => r.state === 'failed' && r.error) && rec.some((r) => r.state === 'sent' && r.message_id));
  const ok = rec.find((r) => r.state === 'sent');
  const token = db.prepare('SELECT token FROM campaign_recipients WHERE id=?').get(ok.id).token;
  await fetch(`${base}/t/o/${token}.gif`);
  assert.equal((await api('GET', `/api/campaigns/${c.body.id}/recipients`)).body.find((r) => r.id === ok.id).state, 'opened');
  rejectAddr = null;
});

test('daily limit pauses a campaign and resumes when raised', async () => {
  const sender = (await api('GET', '/api/senders')).body.find((s) => s.is_default);
  await api('PUT', `/api/senders/${sender.id}`, { ...smtpSender(), daily_limit: 1 });
  const seg = await api('POST', '/api/segments', { name: 'cust', filter: { match: 'all', rules: [{ field: 'status', op: 'is', value: 'customer' }] } });
  const c = await api('POST', '/api/campaigns', { name: 'Limit camp', subject: 's', body_html: '<p>x</p>', segment_id: seg.body.id, sender_id: sender.id });
  await api('POST', `/api/campaigns/${c.body.id}/launch`);
  const paused = await wait(async () => (await api('GET', `/api/campaigns/${c.body.id}`)).body.note);
  assert.match(paused, /daily limit/); 
  const st = (await api('GET', `/api/campaigns/${c.body.id}`)).body; assert.equal(st.status, 'sending'); assert.ok(st.stats.queued > 0);
  await api('PUT', `/api/senders/${sender.id}`, { ...smtpSender(), daily_limit: 5000 });
  processCampaign(c.body.id);
  assert.ok(await wait(async () => (await api('GET', `/api/campaigns/${c.body.id}`)).body.status === 'sent'));
});

test('simulated sender never touches the network and is flagged', async () => {
  const sim = (await api('GET', '/api/senders')).body.find((s) => s.mode === 'simulate');
  const seg = (await api('GET', '/api/segments')).body[0];
  const before = inbox.length;
  const c = await api('POST', '/api/campaigns', { name: 'Sim', subject: 's', body_html: '<p>x</p>', segment_id: seg.id, sender_id: sim.id });
  const L = await api('POST', `/api/campaigns/${c.body.id}/launch`); assert.equal(L.body.simulated, true);
  await wait(async () => (await api('GET', `/api/campaigns/${c.body.id}`)).body.status === 'sent');
  assert.equal(inbox.length, before); assert.equal((await api('GET', `/api/campaigns/${c.body.id}`)).body.simulated, 1);
});

test('notification rules: CRUD, permissions, deal/contact/import events, dedupe, filters, log', async () => {
  const sender = (await api('GET', '/api/senders')).body.find((s) => s.label.startsWith('Santosh'));
  assert.equal((await api('POST', '/api/notifications/rules', { name: 'x', event: 'nope', extra_emails: 'a@b.co' })).status, 400);
  assert.equal((await api('POST', '/api/notifications/rules', { name: 'x', event: 'deal.created' })).status, 400, 'needs a recipient');
  assert.equal((await api('POST', '/api/notifications/rules', { name: 'x', event: 'deal.created', extra_emails: 'not-an-email' })).status, 400);
  const mk = (b) => api('POST', '/api/notifications/rules', { sender_id: sender.id, ...b });
  const r1 = await mk({ name: 'Stage moves', event: 'deal.stage_changed', extra_emails: 'boss@syncsense.in', notify_owner: true });
  const r2 = await mk({ name: 'Any deal change', event: 'deal.updated', extra_emails: 'boss@syncsense.in' });
  const r3 = await mk({ name: 'Big deals only', event: 'deal.created', extra_emails: 'big@syncsense.in', min_amount: 50000 });
  const r4 = await mk({ name: 'New contacts', event: 'contact.created', user_ids: [1], subject_template: 'Welcome {{name}}' });
  const r5 = await mk({ name: 'Imports', event: 'contact.imported', extra_emails: 'ops@syncsense.in' });
  assert.equal(r1.status, 200);
  inbox.length = 0;
  const deal = await api('POST', '/api/deals', { name: 'Small deal', amount: 1000 });
  const big = await api('POST', '/api/deals', { name: 'Big deal', amount: 90000 });
  await api('POST', `/api/deals/${deal.body.id}/stage`, { stage: 'proposal' });
  const bossMails = await wait(() => inbox.filter((m) => m.to.includes('boss@syncsense.in')).length >= 1 && inbox.filter((m) => m.to.includes('big@syncsense.in')).length >= 1);
  assert.ok(bossMails);
  await new Promise((r) => setTimeout(r, 400));
  assert.equal(inbox.filter((m) => m.to.includes('boss@syncsense.in')).length, 1, 'one email despite two matching rules');
  assert.equal(inbox.filter((m) => m.to.includes('big@syncsense.in')).length, 1, 'only the >= $50k deal triggers rule 3');
  assert.match(inbox.find((m) => m.to.includes('boss@syncsense.in')).raw, /Deal moved to proposal/);
  const c1 = await api('POST', '/api/contacts', { first_name: 'Nora', email: 'nora@example.com' });
  assert.ok(await wait(() => inbox.some((m) => /Welcome Nora/.test(m.raw))));
  inbox.length = 0;
  await api('POST', '/api/contacts/import', { rows: [{ first_name: 'A', email: 'a1@imp.example' }, { first_name: 'B', email: 'b1@imp.example' }, { first_name: 'C', email: 'c1@imp.example' }] });
  assert.ok(await wait(() => inbox.some((m) => m.to.includes('ops@syncsense.in'))));
  await new Promise((r) => setTimeout(r, 300));
  assert.equal(inbox.filter((m) => m.to.includes('ops@syncsense.in')).length, 1, 'import sends one summary, not one per row');
  assert.equal(inbox.filter((m) => /Welcome/.test(m.raw)).length, 0, 'no per-row contact.created for imports');
  const log = (await api('GET', '/api/email-log?kind=notification')).body;
  assert.ok(log.length >= 4 && log.every((l) => l.status === 'sent'));
  // test-send a rule, toggle off, and permissions
  const t = await api('POST', `/api/notifications/rules/${r4.body.id}/test`); assert.equal(t.status, 200);
  assert.ok(await wait(() => inbox.some((m) => /\[TEST\]/.test(m.raw))));
  await api('PUT', `/api/notifications/rules/${r3.body.id}`, { ...r3.body, active: false });
  inbox.length = 0; await api('POST', '/api/deals', { name: 'Big 2', amount: 99000 }); await new Promise((r) => setTimeout(r, 400));
  assert.equal(inbox.filter((m) => m.to.includes('big@syncsense.in')).length, 0, 'inactive rule is silent');
  const rep = await api('POST', '/api/auth/login', { email: 'liam@ovantaa.com', password: 'Ovantaa@123' }, { nocookie: true, ck: 'x' });
  const repCookie = (await fetch(base + '/api/auth/login', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ email: 'liam@ovantaa.com', password: 'Ovantaa@123' }) })).headers.get('set-cookie').split(';')[0];
  assert.equal((await api('GET', '/api/notifications/rules', null, { ck: repCookie })).status, 403);
  assert.equal((await api('POST', '/api/notifications/rules', { name: 'x', event: 'deal.created', extra_emails: 'a@b.co' }, { ck: repCookie })).status, 403);
  assert.equal((await api('POST', '/api/senders', smtpSender(), { ck: repCookie })).status, 403);
  assert.equal((await api('DELETE', `/api/notifications/rules/${r5.body.id}`)).status, 200);
});

test('AI: not configured → clear error; configured → sanitised draft; bad key → friendly error', async () => {
  assert.equal((await api('GET', '/api/ai/status')).body.configured, false);
  const none = await api('POST', '/api/ai/campaign', { brief: 'Announce our new analytics module to customers' });
  assert.equal(none.status, 400); assert.match(none.body.error, /not configured/);
  assert.equal((await api('PUT', '/api/settings/ai', { api_key: 'nope' })).status, 400);
  await api('PUT', '/api/settings/ai', { api_key: 'sk-ant-wrong' });
  const wrong = await api('POST', '/api/ai/campaign', { brief: 'Announce our new analytics module to customers' });
  assert.equal(wrong.status, 502); assert.match(wrong.body.error, /key was rejected/);
  await api('PUT', '/api/settings/ai', { api_key: 'sk-ant-test-key' });
  assert.equal((await api('GET', '/api/ai/status')).body.configured, true);
  assert.ok(!db.prepare("SELECT value FROM settings WHERE key='anthropic_api_key'").get().value.includes('sk-ant'), 'key stored encrypted');
  assert.equal((await api('POST', '/api/ai/campaign', { brief: 'short' })).status, 400);
  const r = await api('POST', '/api/ai/campaign', { brief: 'Announce our new analytics module to customers', tone: 'friendly', cta_url: 'https://example.com/go', audience: 'CFOs' });
  assert.equal(r.status, 200); assert.equal(r.body.subject, 'Meet Ovantaa CRM'); assert.equal(r.body.subject_alternatives.length, 3);
  assert.ok(!/script|onclick|javascript:/i.test(r.body.body_html), 'model HTML is sanitised'); assert.match(r.body.body_html, /https:\/\/example.com\/go/);
  const call = aiCalls.at(-1); assert.equal(call.headers['x-api-key'], 'sk-ant-test-key'); assert.equal(call.headers['anthropic-version'], '2023-06-01');
  assert.match(call.body.messages[0].content, /CFOs/); assert.match(call.body.messages[0].content, /https:\/\/example.com\/go/); assert.equal(call.body.model, 'claude-sonnet-5-5');
  assert.equal((await api('POST', '/api/ai/campaign', { brief: 'x'.repeat(20), cta_url: 'javascript:alert(1)' })).status, 400);
  const rw = await api('POST', '/api/ai/campaign', { task: 'rewrite', instruction: 'shorter', current_html: '<p>long text</p>', current_subject: 's' });
  assert.equal(rw.status, 200); assert.match(aiCalls.at(-1).body.messages[0].content, /long text/);
});

test('theme: public read, admin-only write, invalid colours ignored', async () => {
  assert.equal((await api('GET', '/api/theme', null, { nocookie: true })).body.primary, '#4f46e5');
  const t = await api('PUT', '/api/theme', { primary: '#0d9488', sidebar: 'red; background:url(x)', mode: 'dark' });
  assert.equal(t.body.primary, '#0d9488'); assert.equal(t.body.sidebar, '#12142b'); assert.equal(t.body.mode, 'dark');
  assert.equal((await api('GET', '/api/theme', null, { nocookie: true })).body.mode, 'dark');
});

test('import options: default tag/source, subscribed column, skip-existing', async () => {
  const r = await api('POST', '/api/contacts/import', { options: { tag: 'expo-2026', source: 'Expo', status: 'qualified' }, rows: [{ first_name: 'Opt', email: 'opt1@imp.example', subscribed: 'no' }, { first_name: 'Opt2', email: 'opt2@imp.example', tags: 'vip' }] });
  assert.equal(r.body.created, 2);
  const c = (await api('GET', '/api/contacts?q=opt1@imp.example')).body.rows[0];
  assert.equal(c.subscribed, 0); assert.equal(c.source, 'Expo'); assert.equal(c.status, 'qualified'); assert.match(c.tags, /expo-2026/);
  assert.match((await api('GET', '/api/contacts?q=opt2@imp.example')).body.rows[0].tags, /vip.*expo-2026|expo-2026.*vip/);
  const multi = await api('POST', '/api/contacts/import', { options: { tag: 'mumbai-leads, expo-2026' }, rows: [{ first_name: 'Multi', email: 'multi@imp.example' }] });
  assert.equal(multi.body.created, 1);
  assert.match((await api('GET', '/api/contacts?q=multi@imp.example')).body.rows[0].tags, /mumbai-leads.*expo-2026|expo-2026.*mumbai-leads/, 'several tags separated by commas');
  assert.ok((await api('GET', '/api/meta')).body.contactTags.includes('mumbai-leads'), 'tag list for the filter');
  assert.ok((await api('GET', '/api/contacts?tag=mumbai-leads')).body.rows.some((r) => r.email === 'multi@imp.example'), 'filter by tag');
  assert.ok((await api('GET', '/api/contacts?q=mumbai-leads')).body.rows.some((r) => r.email === 'multi@imp.example'), 'the search box finds contacts by tag');
  const sg = await api('POST', '/api/segments', { name: 'Mumbai batch', filter: { match: 'all', rules: [{ field: 'tags', op: 'is', value: 'mumbai-leads' }] } });
  const cp = await api('POST', '/api/campaigns', { name: 'Mumbai push', subject: 's', body_html: '<p>x</p>', segment_id: sg.body.id });
  assert.deepEqual((await api('GET', '/api/campaigns')).body.find((x) => x.id === cp.body.id).segment_tags, ['mumbai-leads'], 'campaign list shows the tags its audience uses');
  const again = await api('POST', '/api/contacts/import', { options: { update_existing: false }, rows: [{ first_name: 'Opt', email: 'opt1@imp.example' }] });
  assert.equal(again.body.skipped, 1); assert.equal(again.body.updated, 0);
});

test('deal stage history: every move recorded with who/when/owner/comment; none when unchanged', async () => {
  const { backfillDealHistory } = await import('../server/db.js');
  const repCookie = (await fetch(base + '/api/auth/login', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ email: 'liam@ovantaa.com', password: 'Ovantaa@123' }) })).headers.get('set-cookie').split(';')[0];
  const d = (await api('POST', '/api/deals', { name: 'History deal', amount: 12000 })).body;
  let h = (await api('GET', `/api/deals/${d.id}/history`)).body;
  assert.equal(h.length, 1); assert.equal(h[0].from_stage, null); assert.equal(h[0].to_stage, 'prospecting'); assert.equal(h[0].comment, 'Deal created');
  assert.equal(h[0].changed_by_name, 'Admin User'); assert.equal(h[0].owner_name, 'Admin User'); assert.equal(h[0].amount, 12000);
  await api('POST', `/api/deals/${d.id}/stage`, { stage: 'qualification', comment: '  Budget confirmed  ' });
  await api('POST', `/api/deals/${d.id}/stage`, { stage: 'qualification', comment: 'no change' });           // same stage -> nothing
  assert.equal((await api('POST', `/api/deals/${d.id}/stage`, { stage: 'bogus' })).status, 400);                // invalid -> nothing
  await api('PUT', `/api/deals/${d.id}`, { stage: 'proposal', stage_comment: 'Sent proposal', amount: 15000 });   // edit form path
  await api('PUT', `/api/deals/${d.id}`, { name: 'History deal (renamed)' });                                   // no stage change -> nothing
  await api('PUT', `/api/deals/${d.id}`, { owner_id: 3 });                                                      // owner reassigned
  await api('POST', `/api/deals/${d.id}/stage`, { stage: 'won', comment: 'x'.repeat(1500) }, { ck: repCookie });  // moved by a rep, new owner
  h = (await api('GET', `/api/deals/${d.id}/history`)).body;
  assert.deepEqual(h.map((r) => `${r.from_stage}>${r.to_stage}`), ['null>prospecting', 'prospecting>qualification', 'qualification>proposal', 'proposal>won']);
  assert.equal(h[1].comment, 'Budget confirmed'); assert.equal(h[2].comment, 'Sent proposal'); assert.equal(h[2].amount, 15000);
  assert.equal(h[3].comment.length, 1000, 'comment capped'); assert.equal(h[3].changed_by_name, 'Liam Chen'); assert.equal(h[3].owner_name, 'Liam Chen', 'owner at the time of the move');
  assert.equal(h[2].owner_name, 'Admin User', 'earlier rows keep the owner they had then');
  assert.ok(h.every((r) => r.changed_at) && typeof h[1].days_in_previous === 'number' && h[0].days_in_previous === null);
  const full = (await api('GET', `/api/deals/${d.id}/360`)).body; assert.equal(full.history.length, 4); assert.ok(full.deal.closed_at);
  // reopening a won deal is recorded too
  await api('POST', `/api/deals/${d.id}/stage`, { stage: 'negotiation', comment: 'Customer reopened' });
  assert.equal((await api('GET', `/api/deals/${d.id}/history`)).body.at(-1).from_stage, 'won');
  // deals that predate history get one starting entry (idempotent); deleting a deal removes its history
  const old = Number(db.prepare("INSERT INTO deals (name,amount,stage,owner_id) VALUES ('Legacy',500,'proposal',1)").run().lastInsertRowid);
  backfillDealHistory(); backfillDealHistory();
  const lh = (await api('GET', `/api/deals/${old}/history`)).body; assert.equal(lh.length, 1); assert.match(lh[0].comment, /Existing deal/); assert.equal(lh[0].to_stage, 'proposal');
  await api('DELETE', `/api/deals/${d.id}`); assert.equal(db.prepare('SELECT COUNT(*) n FROM deal_stage_history WHERE deal_id=?').get(d.id).n, 0);
  assert.equal((await api('GET', '/api/deals/999999/history')).status, 404);
  // seeded demo deals have journeys that end at their current stage
  const seeded = db.prepare("SELECT d.id, d.stage FROM deals d WHERE d.name LIKE '% – %' LIMIT 15").all();
  for (const x of seeded) { const j = (await api('GET', `/api/deals/${x.id}/history`)).body; assert.ok(j.length >= 1 && j.at(-1).to_stage === x.stage, `deal ${x.id}`); }
});

test('delete all: admin-only, typed confirmation, guards, cascades, audited', async () => {
  const repCookie = (await fetch(base + '/api/auth/login', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ email: 'liam@ovantaa.com', password: 'Ovantaa@123' }) })).headers.get('set-cookie').split(';')[0];
  const counts = (await api('GET', '/api/admin/data-counts')).body;
  assert.ok(counts.contacts.count > 50 && counts.deals.count > 10 && counts.contacts.effects);
  assert.equal((await api('GET', '/api/admin/data-counts', null, { ck: repCookie })).status, 403);
  assert.equal((await api('POST', '/api/admin/purge', { entity: 'contacts', confirm: 'DELETE' }, { ck: repCookie })).status, 403);
  assert.equal((await api('POST', '/api/admin/purge', { entity: 'contacts' })).status, 400, 'confirmation required');
  assert.equal((await api('POST', '/api/admin/purge', { entity: 'contacts', confirm: 'delete' })).status, 400, 'case-sensitive');
  assert.equal((await api('POST', '/api/admin/purge', { entity: 'users', confirm: 'DELETE' })).status, 400, 'users cannot be purged');
  assert.equal((await api('POST', '/api/admin/purge', { entity: 'audit_log', confirm: 'DELETE' })).status, 400, 'audit log cannot be purged');
  assert.ok((await api('GET', '/api/contacts?limit=1')).body.total > 0, 'nothing deleted by rejected calls');
  // guard: sending campaign blocks campaign purge
  db.prepare("INSERT INTO campaigns (name,subject,body_html,status) VALUES ('Busy','s','b','sending')").run();
  const blocked = await api('POST', '/api/admin/purge', { entity: 'campaigns', confirm: 'DELETE' });
  assert.equal(blocked.status, 400); assert.match(blocked.body.error, /sending/);
  db.prepare("DELETE FROM campaigns WHERE name='Busy'").run();
  // contacts purge cascades to their tasks/activities; deals survive
  const tasksBefore = (await api('GET', '/api/tasks?limit=1')).body.total, dealsBefore = counts.deals.count;
  const r = await api('POST', '/api/admin/purge', { entity: 'contacts', confirm: 'DELETE' });
  assert.equal(r.status, 200); assert.equal(r.body.deleted, counts.contacts.count);
  assert.equal((await api('GET', '/api/contacts')).body.total, 0);
  assert.equal(db.prepare('SELECT COUNT(*) n FROM activities WHERE contact_id IS NOT NULL').get().n, 0);
  assert.ok((await api('GET', '/api/tasks?limit=1')).body.total < tasksBefore, 'contact tasks removed');
  assert.equal((await api('GET', '/api/deals?limit=1')).body.total, dealsBefore, 'deals are kept');
  for (const e of ['deals', 'accounts', 'tasks', 'activities', 'campaigns', 'segments', 'templates', 'email_log', 'notification_rules']) {
    assert.equal((await api('POST', '/api/admin/purge', { entity: e, confirm: 'DELETE' })).status, 200, e);
  }
  const after = (await api('GET', '/api/admin/data-counts')).body;
  assert.ok(Object.values(after).every((v) => v.count === 0), JSON.stringify(Object.fromEntries(Object.entries(after).map(([k, v]) => [k, v.count]))));
  assert.ok((await api('GET', '/api/senders')).body.length >= 1, 'senders are never purged');
  assert.ok((await api('GET', '/api/users')).body.length >= 4, 'users are never purged');
  assert.ok((await api('GET', '/api/audit')).body.some((a) => a.action === 'delete_all' && a.entity === 'contacts'), 'purge is audited');
});

test('Tag 1-4: shared dropdown list on leads, accounts and deals; rename follows data, removal clears it; usable in filters and segments', async () => {
  const cust = (await api('GET', '/api/customization')).body;
  for (const e of ['contacts', 'accounts', 'deals']) assert.deepEqual(cust.entities[e].fields.filter((f) => /^cf_tag[1-4]$/.test(f.key)).map((f) => f.label), ['Tag 1', 'Tag 2', 'Tag 3', 'Tag 4'], e);
  const t0 = (await api('GET', '/api/customization/tags')).body; assert.deepEqual(t0.list, ['Text2SQL', 'AI Consulting', 'Staffing', 'BI Reporting']);
  const ct = (await api('POST', '/api/contacts', { first_name: 'Tagy', email: 'tagy@t.example', custom: { cf_tag1: 'Text2SQL', cf_tag2: 'Staffing' } })).body;
  assert.equal((await api('GET', `/api/contacts/${ct.id}`)).body.custom.cf_tag2, 'Staffing');
  const bad = await api('POST', '/api/contacts', { first_name: 'Nope', email: 'nope@t.example', custom: { cf_tag1: 'Not in list' } }); assert.equal(bad.status, 400);
  const dl = (await api('POST', '/api/deals', { name: 'Tag deal', amount: 100, custom: { cf_tag3: 'Staffing' } })); assert.ok(dl.status < 300, JSON.stringify(dl.body));
  assert.ok((await api('GET', '/api/contacts?cf_tag2=Staffing')).body.rows.some((r) => r.id === ct.id), 'list filter');
  assert.ok((await api('POST', '/api/segments/preview', { filter: { match: 'all', rules: [{ field: 'custom.cf_tag1', op: 'is', value: 'Text2SQL' }] } })).body.matching >= 1, 'segment rule on Tag 1');
  // the field editor cannot override the shared list
  const f = cust.entities.contacts.fields.find((x) => x.key === 'cf_tag1');
  await api('PUT', `/api/customization/fields/${f.id}`, { label: 'Product line', options: ['Hacked'] });
  const after = (await api('GET', '/api/customization')).body.entities.contacts.fields.find((x) => x.key === 'cf_tag1'); assert.equal(after.label, 'Product line'); assert.deepEqual(after.options, t0.list);
  // rename + remove
  const r = await api('PUT', '/api/customization/tags', { items: [{ orig: 'Text2SQL', text: 'Text-to-SQL' }, { orig: 'AI Consulting', text: 'AI Consulting' }, { orig: 'BI Reporting', text: 'BI Reporting' }, { orig: null, text: 'Analytics' }] });
  assert.equal(r.status, 200, JSON.stringify(r.body)); assert.deepEqual(r.body.list, ['Text-to-SQL', 'AI Consulting', 'BI Reporting', 'Analytics']);
  const c2 = (await api('GET', `/api/contacts/${ct.id}`)).body.custom; assert.equal(c2.cf_tag1, 'Text-to-SQL', 'rename updated the record'); assert.equal(c2.cf_tag2, undefined, 'removed tag cleared');
  assert.equal((await api('PUT', '/api/customization/tags', { items: [{ text: 'a' }, { text: 'A' }] })).status, 400, 'duplicates refused');
  assert.equal((await api('PUT', '/api/customization/tags', { items: [] })).status, 400, 'empty list refused');
});

test('bulk "Set tag": value must come from the list; first empty slot, explicit slot, and clearing', async () => {
  const mk = async (n, custom) => (await api('POST', '/api/contacts', { first_name: n, email: `${n.toLowerCase()}@bulk.example`, custom })).body.id;
  const list = (await api('GET', '/api/customization/tags')).body.list; const pick = list[0], other = list[2];
  const a = await mk('Bulka', { cf_tag1: other }), b = await mk('Bulkb', {});
  assert.equal((await api('POST', '/api/contacts/bulk', { action: 'tagset', ids: [a, b], value: 'Not in list' })).status, 400);
  const r = await api('POST', '/api/contacts/bulk', { action: 'tagset', ids: [a, b], value: pick });
  assert.equal(r.status, 200); assert.equal(r.body.changed, 2);
  const ca = (await api('GET', `/api/contacts/${a}`)).body.custom, cb = (await api('GET', `/api/contacts/${b}`)).body.custom;
  assert.equal(ca.cf_tag1, other); assert.equal(ca.cf_tag2, pick, 'went to the first empty slot'); assert.equal(cb.cf_tag1, pick);
  assert.equal((await api('POST', '/api/contacts/bulk', { action: 'tagset', ids: [a, b], value: pick })).body.changed, 0, 'already tagged: nothing to do');
  await api('POST', '/api/contacts/bulk', { action: 'tagset', ids: [a], slot: '3', value: list[1] });
  assert.equal((await api('GET', `/api/contacts/${a}`)).body.custom.cf_tag3, list[1]);
  await api('POST', '/api/contacts/bulk', { action: 'tagset', ids: [a], slot: '3', value: '' });
  assert.equal((await api('GET', `/api/contacts/${a}`)).body.custom.cf_tag3, undefined, 'cleared');
});

test('review fixes: a tag named "constructor" is not a rename; bulk first-empty-slot skips archived Tag fields', async () => {
  const cur = (await api('GET', '/api/customization/tags')).body.list;
  const r = await api('PUT', '/api/customization/tags', { items: [...cur.map((x) => ({ orig: x, text: x })), { orig: null, text: 'constructor' }] }); assert.equal(r.status, 200);
  const id = (await api('POST', '/api/contacts', { first_name: 'Ctor', email: 'ctor@t.example', custom: { cf_tag1: 'constructor' } })).body.id;
  assert.equal((await api('PUT', '/api/customization/tags', { items: [...cur.map((x) => ({ orig: x, text: x })), { orig: 'constructor', text: 'constructor' }] })).status, 200);
  assert.equal((await api('GET', `/api/contacts/${id}`)).body.custom.cf_tag1, 'constructor');
  const f = (await api('GET', '/api/customization')).body.entities.contacts.fields.find((x) => x.key === 'cf_tag2');
  await api('POST', `/api/customization/fields/${f.id}/archive`);
  await api('POST', '/api/contacts/bulk', { action: 'tagset', ids: [id], value: cur[0] });
  const c = (await api('GET', `/api/contacts/${id}`)).body.custom; assert.equal(c.cf_tag2, undefined, 'archived slot untouched'); assert.equal(c.cf_tag3, cur[0], 'went to the next live slot');
  assert.equal((await api('POST', '/api/contacts/bulk', { action: 'tagset', ids: [id], slot: '2', value: cur[1] })).status, 400);
  await api('POST', `/api/customization/fields/${f.id}/restore`);
});
