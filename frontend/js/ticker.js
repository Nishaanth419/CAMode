/* ── Index prices ───────────────────────────────────────────────────────
   The strip of five Indian indices at the top of every page (GET
   /api/market/indices) and the panel its See more button opens, with every
   Indian and world index (GET /api/market/indices/all; app/market_indices.py).
   The server says when to ask again (refreshSeconds). Nothing is asked while
   the page is hidden or nobody is signed in, nor for the panel while it is
   closed. Formatting is in finance.js (indexFigure, indexCaption). Loaded
   after shell.js. */
const marketStrip = document.getElementById('market-strip');
const marketList = document.getElementById('market-list');
const marketCaption = document.getElementById('market-caption');
const marketDialog = document.getElementById('market-dialog');
const marketNote = document.getElementById('market-note');
const marketGroups = document.getElementById('market-groups');
const MARKET_RETRY_SECONDS = 300;
const MARKET_TIMEOUT_MS = 20000;
const MARKET_KEEP_MS = 24 * 3600 * 1000; // As the server's KEEP_SECONDS.

// Keeps one list of prices fresh. ``wanted()``: someone is looking at it. ``show(payload, today, retrying)`` draws it,
// or its empty state for null. ``today`` is false for an answer from an earlier Indian day, whose expiry badges are
// over; ``retrying`` is false once nothing more will be asked (signed out elsewhere, or turned off).
function marketFeed({ url, wanted, show }) {
  let token = 0; // Bumped when the session changes, so a late answer is dropped.
  let timer = null;
  let dueAt = Infinity; // When to ask again; Infinity: not until started.
  let loading = false;
  let last = null; // The last good answer and when it came: { payload, at }.

  const hasPrices = (now = Date.now()) => Boolean(last) && now - last.at <= MARKET_KEEP_MS;

  // The last prices again, now dated, for up to a day.
  function redraw(now = Date.now()) {
    const kept = hasPrices(now);
    show(kept ? last.payload : null, kept && indiaDay(last.at) === indiaDay(now), Number.isFinite(dueAt));
  }

  function schedule() {
    clearTimeout(timer);
    timer = null;
    if (document.hidden || !wanted() || !Number.isFinite(dueAt)) return;
    timer = setTimeout(load, Math.max(0, dueAt - Date.now()));
  }

  async function load() {
    if (loading) return;
    const mine = token;
    loading = true;
    let next = MARKET_RETRY_SECONDS;
    try {
      const response = await fetch(url, { signal: AbortSignal.timeout(MARKET_TIMEOUT_MS) });
      if (mine !== token) return;
      if (response.status === 401) {
        // Signed out elsewhere: the page's own requests handle that; stop until the next sign-in.
        next = null;
        last = null;
      } else if (response.ok) {
        const payload = await response.json();
        if (mine !== token) return;
        next = payload.refreshSeconds;
        last = payload.available ? { payload, at: Date.now() } : null;
      }
    } catch (error) {
      console.warn('Index prices did not load:', error);
    } finally {
      loading = false;
      if (mine === token) dueAt = next ? Date.now() + next * 1000 : Infinity;
      schedule(); // Also for a session that began while the old request was still out.
      if (mine === token) redraw();
    }
  }

  return {
    redraw,
    schedule,
    hasPrices: () => hasPrices(),
    start() {
      token += 1;
      dueAt = Date.now();
      schedule();
    },
    stop() {
      token += 1;
      dueAt = Infinity;
      last = null;
      schedule();
      show(null, false, false);
    },
  };
}

const marketExpiryHtml = (row, today) => (today && row.expiresToday
  ? '<abbr class="market-expiry" title="Options expire today"><span aria-hidden="true">E</span><span class="sr-only">options expire today</span></abbr>' : '');

function marketItemHtml(row, today) {
  const figure = indexFigure(row);
  return `<li class="market-item"${figure.asOf ? ` title="${escHtml(`${row.label} as of ${figure.asOf}`)}"` : ''}>
    <span class="market-name">${escHtml(row.label)}</span>
    <span class="market-price">${escHtml(figure.price)}</span>
    ${figure.change ? `<span class="market-change ${figure.tone}">${escHtml(figure.change)}</span>` : ''}${marketExpiryHtml(row, today)}</li>`;
}

// Each row has its own time: the markets open and close at different hours.
function marketRowHtml(row, today) {
  const figure = indexFigure(row);
  return `<li class="market-row">
    <span class="market-row-name"><span class="market-name">${escHtml(row.label)}</span>${marketExpiryHtml(row, today)}</span>
    <span class="market-price">${escHtml(figure.price)}</span>
    <span class="market-row-time">${escHtml(figure.asOf)}</span>
    <span class="market-change ${figure.tone}">${escHtml(figure.change)}</span></li>`;
}

const stripFeed = marketFeed({
  url: '/api/market/indices',
  wanted: () => true,
  show(payload, today) {
    marketStrip.hidden = !payload;
    marketList.innerHTML = payload ? payload.indices.map((row) => marketItemHtml(row, today)).join('') : '';
    marketCaption.textContent = payload ? indexCaption(payload) : '';
  },
});

const allFeed = marketFeed({
  url: '/api/market/indices/all',
  wanted: () => marketDialog.open,
  show(payload, today, retrying) {
    const timed = payload?.groups.some((group) => group.indices.some((row) => row.asOf)); // The demo's samples have no time.
    marketNote.textContent = payload ? `${payload.source}${timed ? ' · Times are Indian time. Some prices arrive late.' : ''}`
      : `Prices did not load. ${retrying ? 'CA Mode tries again every few minutes.' : 'Reload the page to try again.'}`;
    marketGroups.innerHTML = payload ? payload.groups.map((group) => `<section class="dialog-section">
      <h3 class="dialog-section-title">${escHtml(group.title)}</h3>
      <ul class="market-rows">${group.indices.map((row) => marketRowHtml(row, today)).join('')}</ul></section>`).join('') : '';
  },
});

document.getElementById('market-more').addEventListener('click', () => {
  if (marketDialog.open) return;
  marketDialog.showModal();
  if (allFeed.hasPrices()) {
    allFeed.redraw();
    allFeed.schedule();
  } else {
    marketNote.textContent = 'Loading prices…';
    allFeed.start();
  }
});
marketDialog.addEventListener('close', () => allFeed.schedule());
// A click on the backdrop. The panel's own empty space, below a short list, is also the dialog element: its place tells them apart.
marketDialog.addEventListener('click', (event) => {
  if (event.target === marketDialog && event.clientX < marketDialog.getBoundingClientRect().left) marketDialog.close();
});

// Under the chat header on a phone's Ask AI (it replaces the top bar and clears the notch), else above the page.
// Moved in the document, not with CSS order, so Tab and screen readers follow what is on screen.
const marketPhone = window.matchMedia('(max-width: 900px)');
function placeMarketStrip(route) {
  const head = document.getElementById('chat-head');
  const below = marketPhone.matches && route === 'chat';
  if (below && head.nextElementSibling !== marketStrip) head.after(marketStrip);
  else if (!below && head.previousElementSibling !== marketStrip) head.before(marketStrip);
}

document.addEventListener('ca:session', () => {
  marketStrip.hidden = false; // Hold its row while the first prices load, so the page does not jump.
  stripFeed.start();
});
document.addEventListener('ca:session-ended', () => {
  marketDialog.close();
  stripFeed.stop();
  allFeed.stop();
});
document.addEventListener('visibilitychange', () => {
  stripFeed.schedule();
  allFeed.schedule();
});
document.addEventListener('ca:route', (event) => placeMarketStrip(event.detail?.route));
marketPhone.addEventListener('change', () => placeMarketStrip(currentRoute));
placeMarketStrip(currentRoute);
// A plain mouse wheel over the strip moves it sideways; nothing scrolls up or down there.
marketStrip.addEventListener('wheel', (event) => {
  if (Math.abs(event.deltaY) > Math.abs(event.deltaX)) marketStrip.scrollLeft += event.deltaY;
}, { passive: true });
