/* ── Index strip ────────────────────────────────────────────────────────
   Five Indian indices at the top of every page, from GET /api/market/indices
   (app/market_indices.py). The server says when to ask again (refreshSeconds);
   nothing is asked while the page is hidden or nobody is signed in. Formatting
   is in finance.js (indexFigure, indexCaption). Loaded after shell.js. */
const marketStrip = document.getElementById('market-strip');
const marketList = document.getElementById('market-list');
const marketCaption = document.getElementById('market-caption');
const MARKET_RETRY_SECONDS = 300;
const MARKET_TIMEOUT_MS = 20000;
const MARKET_KEEP_MS = 24 * 3600 * 1000; // As the server's KEEP_SECONDS.

let marketToken = 0; // Bumped when the session ends, so a late answer is dropped.
let marketTimer = null;
let marketDueAt = Infinity; // When to ask again; Infinity: not until the next sign-in.
let marketLoading = false;
let marketLast = null; // The last good answer since sign-in and when it came: { payload, at }.

function marketItemHtml(row) {
  const figure = indexFigure(row);
  const expiry = row.expiresToday
    ? '<abbr class="market-expiry" title="Options expire today"><span aria-hidden="true">E</span><span class="sr-only">options expire today</span></abbr>' : '';
  return `<li class="market-item"${figure.asOf ? ` title="${escHtml(`${row.label} as of ${figure.asOf}`)}"` : ''}>
    <span class="market-name">${escHtml(row.label)}</span>
    <span class="market-price">${escHtml(figure.price)}</span>
    ${figure.change ? `<span class="market-change ${figure.tone}">${escHtml(figure.change)}</span>` : ''}${expiry}</li>`;
}

function renderMarketStrip(payload) {
  const shown = Boolean(payload?.available);
  marketStrip.hidden = !shown;
  marketList.innerHTML = shown ? payload.indices.map(marketItemHtml).join('') : '';
  marketCaption.textContent = shown ? indexCaption(payload) : '';
}

// After a failed refresh: the last prices again, now dated, without a past day's expiry badges, for up to a day.
function renderLastMarketStrip(now = Date.now()) {
  if (!marketLast || now - marketLast.at > MARKET_KEEP_MS) {
    renderMarketStrip(null);
    return;
  }
  const { payload, at } = marketLast;
  const sameDay = indiaDay(at) === indiaDay(now);
  renderMarketStrip({ ...payload, indices: payload.indices.map((row) => ({ ...row, expiresToday: sameDay && row.expiresToday })) });
}

// Under the chat header on a phone's Ask AI (it replaces the top bar and clears the notch), else above the page.
// Moved in the document, not with CSS order, so Tab and screen readers follow what is on screen.
const marketPhone = window.matchMedia('(max-width: 900px)');
function placeMarketStrip(route) {
  const head = document.getElementById('chat-head');
  const below = marketPhone.matches && route === 'chat';
  if (below && head.nextElementSibling !== marketStrip) head.after(marketStrip);
  else if (!below && head.previousElementSibling !== marketStrip) head.before(marketStrip);
}

function scheduleMarket() {
  clearTimeout(marketTimer);
  marketTimer = null;
  if (document.hidden || !Number.isFinite(marketDueAt)) return;
  marketTimer = setTimeout(loadMarketStrip, Math.max(0, marketDueAt - Date.now()));
}

async function loadMarketStrip() {
  if (marketLoading) return;
  const token = marketToken;
  marketLoading = true;
  let next = MARKET_RETRY_SECONDS;
  try {
    const response = await fetch('/api/market/indices', { signal: AbortSignal.timeout(MARKET_TIMEOUT_MS) });
    if (token !== marketToken) return;
    if (response.status === 401) {
      // Signed out elsewhere: the page's own requests handle that; stop until the next sign-in.
      next = null;
      renderMarketStrip(null);
    } else if (response.ok) {
      const payload = await response.json();
      if (token !== marketToken) return;
      next = payload.refreshSeconds;
      marketLast = payload.available ? { payload, at: Date.now() } : null;
      renderMarketStrip(payload);
    } else {
      renderLastMarketStrip();
    }
  } catch (error) {
    console.warn('Index prices did not load:', error);
    if (token === marketToken) renderLastMarketStrip();
  } finally {
    marketLoading = false;
    if (token === marketToken) {
      marketDueAt = next ? Date.now() + next * 1000 : Infinity;
      scheduleMarket();
    } else if (Number.isFinite(marketDueAt)) {
      scheduleMarket(); // Signed in again while the old request was still out.
    }
  }
}

document.addEventListener('ca:session', () => {
  marketToken += 1;
  marketDueAt = Date.now();
  marketStrip.hidden = false; // Hold its row while the first prices load, so the page does not jump.
  scheduleMarket();
});
document.addEventListener('ca:session-ended', () => {
  marketToken += 1;
  marketDueAt = Infinity;
  marketLast = null;
  scheduleMarket();
  renderMarketStrip(null);
});
document.addEventListener('visibilitychange', scheduleMarket);
document.addEventListener('ca:route', (event) => placeMarketStrip(event.detail?.route));
marketPhone.addEventListener('change', () => placeMarketStrip(currentRoute));
placeMarketStrip(currentRoute);
// A plain mouse wheel over the strip moves it sideways; nothing scrolls up or down there.
marketStrip.addEventListener('wheel', (event) => {
  if (Math.abs(event.deltaY) > Math.abs(event.deltaX)) marketStrip.scrollLeft += event.deltaY;
}, { passive: true });
