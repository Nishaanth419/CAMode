// Tests for frontend/js/ticker.js in a fake page with a fake clock. Run with: node --test tests/js/*.test.js
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const finance = require('../../frontend/js/finance.js');

const SOURCE = fs.readFileSync(path.join(__dirname, '../../frontend/js/ticker.js'), 'utf8');
const CLOSE = Date.UTC(2026, 11, 29, 10, 0); // 3:30 pm in India
const HOUR = 3_600_000;
const prices = (extra = {}) => ({
  available: true, refreshSeconds: 60, source: 'Yahoo Finance',
  indices: [{ id: 'nifty', label: 'NIFTY', price: 25410, change: 19.35, changePct: 0.08, asOf: CLOSE, expiresToday: true }], ...extra,
});

function loadTicker() {
  const page = { now: CLOSE + 60_000, listeners: {}, timers: [], calls: 0, urls: [], answer: () => ({ status: 200, body: prices() }) };
  const element = () => ({ open: false, showModal() { this.open = true; }, close() { if (this.open) { this.open = false; this.listeners.close?.(); } }, getBoundingClientRect: () => ({ left: 800 }), hidden: true, innerHTML: '', textContent: '', scrollLeft: 0, listeners: {}, before() {}, after() {}, addEventListener(type, handler) { this.listeners[type] = handler; } });
  const elements = { 'market-strip': element(), 'market-list': element(), 'market-caption': element(), 'chat-head': element(),
    'market-dialog': element(), 'market-note': element(), 'market-groups': element(), 'market-more': element() };
  class FakeDate extends Date { static now() { return page.now; } }
  const context = {
    ...finance,
    indexFigure: (row) => finance.indexFigure(row, page.now),
    indexCaption: (payload) => finance.indexCaption(payload, page.now),
    Date: FakeDate, AbortSignal, currentRoute: 'home', escHtml: String, console: { warn() {} },
    window: { matchMedia: () => ({ matches: false, addEventListener() {} }) },
    document: { hidden: false, getElementById: (id) => elements[id], addEventListener: (type, handler) => { page.listeners[type] = handler; } },
    setTimeout: (run, wait) => { page.timers.push({ run, at: page.now + wait }); return page.timers.length; },
    clearTimeout: (id) => { if (id) page.timers[id - 1] = null; },
    fetch: async (url) => {
      page.calls += 1;
      page.urls.push(url);
      const { status, body } = page.answer(url);
      return { status, ok: status === 200, json: async () => body };
    },
  };
  vm.runInNewContext(SOURCE, context);
  page.document = context.document;
  page.strip = elements['market-strip'];
  page.list = elements['market-list'];
  page.caption = elements['market-caption'];
  page.dialog = elements['market-dialog'];
  page.note = elements['market-note'];
  page.groups = elements['market-groups'];
  page.seeMore = () => elements['market-more'].listeners.click();
  page.pending = () => page.timers.filter(Boolean);
  // Moves the clock to the next request and lets it finish.
  page.next = async (at) => {
    const timer = page.pending()[0];
    page.timers = [];
    page.now = Math.max(at ?? 0, timer.at);
    await timer.run();
  };
  return page;
}

async function signedIn() {
  const page = loadTicker();
  page.listeners['ca:session']();
  assert.equal(page.strip.hidden, false, 'the row is held while the first prices load');
  await page.next();
  return page;
}

test('prices show after sign-in and are asked for again when the server says', async () => {
  const page = await signedIn();
  assert.match(page.list.innerHTML, /25,410\.00/);
  assert.equal(page.caption.textContent, 'Yahoo Finance · 3:30 pm');
  assert.equal(page.pending()[0].at - page.now, 60_000);
});

for (const [name, answer] of [
  ['a server error', () => ({ status: 500 })],
  ['a lost connection', () => { throw new TypeError('Failed to fetch'); }],
]) {
  test(`after ${name} the last prices stay, dated the next day, and go after a day`, async () => {
    const page = await signedIn();
    page.answer = answer;
    await page.next();
    assert.match(page.list.innerHTML, /25,410\.00[\s\S]*market-expiry/);
    await page.next(CLOSE + 20 * HOUR);
    assert.equal(page.caption.textContent, 'Yahoo Finance · 29 Dec, 3:30 pm');
    assert.doesNotMatch(page.list.innerHTML, /market-expiry/);
    await page.next(CLOSE + 25 * HOUR);
    assert.equal(page.strip.hidden, true);
    assert.equal(page.pending().length, 1, 'it keeps trying');
  });
}

test('a first failure hides the held row', async () => {
  const page = loadTicker();
  page.answer = () => ({ status: 500 });
  page.listeners['ca:session']();
  await page.next();
  assert.equal(page.strip.hidden, true);
});

test('a 401, the switch turned off and signing out all stop the requests', async () => {
  for (const answer of [{ status: 401 }, { status: 200, body: { available: false, refreshSeconds: null, indices: [] } }]) {
    const page = await signedIn();
    page.answer = () => answer;
    await page.next();
    assert.equal(page.strip.hidden, true);
    assert.equal(page.pending().length, 0);
  }
  const page = await signedIn();
  page.listeners['ca:session-ended']();
  assert.equal(page.strip.hidden, true);
  assert.equal(page.pending().length, 0);
});

test('an answer that arrives after signing out is dropped', async () => {
  const page = await signedIn();
  const timer = page.pending()[0];
  const late = timer.run();
  page.listeners['ca:session-ended']();
  await late;
  assert.equal(page.strip.hidden, true);
  assert.equal(page.list.innerHTML, '');
});

test('nothing is asked while the page is hidden, and at once when it is shown again', async () => {
  const page = await signedIn();
  page.document.hidden = true;
  page.listeners.visibilitychange();
  assert.equal(page.pending().length, 0);
  page.now += HOUR;
  page.document.hidden = false;
  page.listeners.visibilitychange();
  assert.equal(page.pending()[0].at, page.now);
});

/* ── The See more panel ─────────────────────────────────────────────── */
const ALL = '/api/market/indices/all';
const everything = () => ({
  available: true, refreshSeconds: 60, source: 'Yahoo Finance', groups: [
    { title: 'India', indices: prices().indices },
    { title: 'US and Americas', indices: [
      { id: 'sp500', label: 'S&P 500', price: 7418.97, change: -11.96, changePct: -0.16, asOf: CLOSE - 13 * HOUR, expiresToday: false },
      { id: 'vix', label: 'VIX (US)', price: null, change: null, changePct: null, asOf: null, expiresToday: false }] }],
});
const answerBoth = (url) => ({ status: 200, body: url === ALL ? everything() : prices() });

// Signed in with the panel opened; ``load`` runs its waiting request (the one due first).
async function panelOpen(answer = answerBoth) {
  const page = await signedIn();
  page.answer = answer;
  page.load = async () => {
    const timer = page.pending().sort((a, b) => a.at - b.at)[0];
    page.timers[page.timers.indexOf(timer)] = null;
    page.now = Math.max(page.now, timer.at);
    await timer.run();
  };
  page.seeMore();
  assert.equal(page.note.textContent, 'Loading prices…');
  await page.load();
  return page;
}

test('the long list is asked for only once See more is pressed, and shows each market with its own time', async () => {
  const page = await signedIn();
  assert.deepEqual(page.urls, ['/api/market/indices']);
  const open = await panelOpen();
  assert.equal(open.dialog.open, true);
  assert.deepEqual(open.urls, ['/api/market/indices', ALL]);
  assert.match(open.groups.innerHTML, /India[\s\S]*25,410\.00[\s\S]*US and Americas[\s\S]*7,418\.97[\s\S]*2:30 am[\s\S]*−11\.96 \(−0\.16%\)/);
  assert.match(open.groups.innerHTML, /VIX \(US\)[\s\S]*—/);
  assert.equal(open.note.textContent, 'Yahoo Finance · Times are Indian time. Some prices arrive late.');
});

test('the long list stops when the panel closes, and shows at once when it is opened again', async () => {
  const page = await panelOpen();
  assert.equal(page.pending().length, 2, 'the strip and the panel');
  page.dialog.close();
  assert.equal(page.pending().length, 1, 'only the strip');
  page.now += 10_000;
  page.seeMore();
  assert.match(page.groups.innerHTML, /S&P 500/);
  assert.deepEqual(page.pending().map((timer) => timer.at - page.now).sort((a, b) => a - b), [50_000, 50_000], 'not asked again early');
});

test('the long list is not asked for while the page is hidden', async () => {
  const page = await panelOpen();
  page.document.hidden = true;
  page.listeners.visibilitychange();
  assert.equal(page.pending().length, 0);
});

test('a panel that could not load says so, and tries again when opened again', async () => {
  const page = await panelOpen((url) => (url === ALL ? { status: 500 } : { status: 200, body: prices() }));
  assert.match(page.note.textContent, /did not load/);
  assert.equal(page.groups.innerHTML, '');
  page.dialog.close();
  page.answer = answerBoth;
  page.seeMore();
  await page.load();
  assert.match(page.groups.innerHTML, /S&P 500/);
});

test('signing out closes and empties the panel', async () => {
  const page = await panelOpen();
  page.listeners['ca:session-ended']();
  assert.equal(page.dialog.open, false);
  assert.equal(page.groups.innerHTML, '');
  assert.equal(page.pending().length, 0);
});

test('a 401 stops the long list', async () => {
  const page = await panelOpen((url) => ({ status: url === ALL ? 401 : 200, body: prices() }));
  assert.equal(page.groups.innerHTML, '');
  assert.equal(page.pending().length, 1, 'only the strip');
  assert.equal(page.note.textContent, 'Prices did not load. Reload the page to try again.', 'no promise to try again');
});

test('opened again after more than a day, the panel says it is loading', async () => {
  const page = await panelOpen();
  page.dialog.close();
  page.now += 25 * HOUR;
  page.seeMore();
  assert.equal(page.note.textContent, 'Loading prices…');
  assert.equal(page.pending().some((timer) => timer.at === page.now), true, 'asked at once');
});

test('a click beside the panel closes it; one on its own empty space does not', async () => {
  const page = await panelOpen();
  const click = (target, clientX) => page.dialog.listeners.click({ target, clientX });
  click(page.dialog, 900);
  click(page.groups, 0);
  assert.equal(page.dialog.open, true);
  click(page.dialog, 400);
  assert.equal(page.dialog.open, false);
});
