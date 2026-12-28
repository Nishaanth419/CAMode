/* ── Pages behind the sidebar ───────────────────────────────────────────
   Home, Portfolio Overview, Holdings, Calculators, Markets,
   Goals, Reports, Activity and All chats. Loaded after app.js and uses its state
   (currentUser, isConnected, storageMode, chats) and helpers. */

const ROUTES = ['home', 'chat', 'portfolio', 'holdings', 'returns', 'planning', 'markets', 'goals', 'reports', 'activity', 'chats'];
// Tab title and meta description for each page; `not-found` is any hash that names no page.
const ROUTE_META = {
  home: ['Home', 'Where your money stands today: net worth, goals and recent chats.'],
  chat: ['Ask AI', 'Ask finance questions or ask about the portfolio at your connected brokers.'],
  portfolio: ['Portfolio overview', 'Net worth, allocation and returns from your saved INDmoney snapshots.'],
  holdings: ['Holdings', 'Every holding from INDmoney and each connected broker, with search, CSV download and CAS statements.'],
  returns: ['Returns & tax', 'True returns (XIRR) and capital gains tax on your mutual funds from a detailed CAS.'],
  planning: ['Calculators', 'SIP, lumpsum, goal, EMI and income tax calculators that run in your browser.'],
  markets: ['Markets', 'How your holdings moved, stock price charts and mutual fund comparisons from INDmoney.'],
  goals: ['Goals', 'Your savings goals, their plans and the investments assigned to them.'],
  reports: ['Reports', 'Portfolio reports from your saved snapshots, ready to print.'],
  activity: ['Activity', 'Portfolio change investigations and the steps behind each answer, with their evidence.'],
  chats: ['All chats', 'Every saved conversation with CA Mode.'],
  'not-found': ['Page not found', 'There is no page at this address in CA Mode.'],
};
// Old addresses that now open another page: Investments was merged into Holdings.
const ROUTE_ALIASES = { investments: 'holdings' };
const metaDescription = document.querySelector('meta[name="description"]');
const pageView = document.getElementById('page-view');
const inputArea = document.getElementById('input-area');
let currentRoute = 'home';
let currentSub = '';

const ASSET_TYPE_LABELS = {
  MF: 'Mutual funds', IND_STOCK: 'Indian stocks', US_STOCK: 'US stocks', EPF: 'EPF', PPF: 'PPF', NPS: 'NPS',
  FD: 'Fixed deposits', BOND: 'Bonds', BONDS: 'Bonds', GOLD: 'Gold', CRYPTO: 'Crypto', RE: 'Real estate', REAL_ESTATE: 'Real estate',
  CASH: 'Cash', SA: 'Savings accounts', US_STOCK_WALLET: 'US stock wallet', VEHICLE: 'Vehicles', AIF: 'AIFs', PMS: 'PMS',
};

function assetTypeLabel(type) {
  if (!type) return 'Other';
  return ASSET_TYPE_LABELS[type] || String(type).toLowerCase().replace(/_/g, ' ').replace(/^\w/, (c) => c.toUpperCase());
}

/* ── Formatting ─────────────────────────────────────────────────────── */
const plainNumber = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 2 });

function toneOf(value) {
  return !Number.isFinite(value) || value === 0 ? '' : value > 0 ? 'is-up' : 'is-down';
}

function formatDate(isoDate) {
  if (!isoDate) return '';
  return new Date(`${isoDate}T00:00:00`).toLocaleDateString([], { day: 'numeric', month: 'short', year: 'numeric' });
}

/* ── Data loading ───────────────────────────────────────────────────── */
// Promises keyed by request ('portfolio', 'history:30', 'goals') so pages opened together share one request.
const pageCache = new Map();

// Goals carry the value of assigned holdings, so a new snapshot makes them stale too.
function clearPortfolioCache() {
  pageCache.clear();
}

// One session reload at a time, however many requests found the session locked.
let sessionReload = null;
function reloadSession() {
  sessionReload ||= loadChats().finally(() => { sessionReload = null; });
  return sessionReload;
}

// The first field error FastAPI reported, without Pydantic's "Value error, " prefix.
function validationMessage(detail) {
  const message = String(detail[0]?.msg || '').replace(/^Value error, /, '');
  return message ? `Check the values and try again: ${message}` : 'Check the values and try again.';
}

async function fetchJson(url, options) {
  let response;
  try {
    response = await fetch(url, options);
  } catch {
    throw new Error('Could not reach CA Mode. Check that it is still running, then try again.');
  }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    if (data.profileRequired || data.unlockRequired || data.consentRequired) reloadSession();
    throw new Error(data.error || (Array.isArray(data.detail) ? validationMessage(data.detail) : `HTTP ${response.status}`));
  }
  return data;
}

function cached(key, load) {
  if (!pageCache.has(key)) {
    // Failures are not cached, so the next visit tries again.
    pageCache.set(key, load().catch((error) => {
      pageCache.delete(key);
      throw error;
    }));
  }
  return pageCache.get(key);
}

const getPortfolio = () => cached('portfolio', () => fetchJson('/api/portfolio'));
const getHistory = (days) => cached(`history:${days}`, () => fetchJson(`/api/snapshots?days=${days}`));
const getGoalsData = () => cached('goals', () => fetchJson('/api/goals'));
const getGoals = () => getGoalsData().then((data) => data.goals || []);
const getAllocations = () => cached('allocations', () => fetchJson('/api/goals/allocations'));

function sessionReady() {
  return isSessionReady && Boolean(currentUser);
}

// What the portfolio pages can show for this profile.
function portfolioAccess() {
  if (!isConnected) return 'disconnected';
  if (storageMode === 'private') return 'private';
  return 'ok';
}

/* ── Shared building blocks ─────────────────────────────────────────── */
// A section on the canvas (batch 4 pages): heading row with optional actions, then the body.
function pageSection(title, body, { id = '', actions = '', className = '' } = {}) {
  const label = id ? ` aria-labelledby="${id}"` : '';
  const heading = `<h2${id ? ` id="${id}"` : ''} class="card-title">${escHtml(title)}</h2>`;
  return `<section class="page-section${className ? ` ${className}` : ''}"${label}><div class="card-head">${heading}${actions}</div>${body}</section>`;
}

// A table on the surface; scrolls sideways inside its block when wide.
function tableSurface(tableHtml) {
  return `<div class="table-scroll table-surface">${tableHtml}</div>`;
}

function notice(title, body, actionHtml = '') {
  return `<section class="panel empty-panel"><h2>${escHtml(title)}</h2><p>${escHtml(body)}</p>${actionHtml}</section>`;
}

const CONNECT_BUTTON = '<button class="rail-button inline-button" type="button" data-connect>Connect a broker</button>';
const REFRESH_BUTTON = '<button class="rail-button inline-button" type="button" data-refresh-snapshot>Save a snapshot now</button>';

function accessNotice(access) {
  if (access === 'disconnected') {
    return notice('Connect a broker', 'Connect a broker to see your net worth, holdings and how they change each day (daily net-worth snapshots come from INDmoney). Access is read-only.', CONNECT_BUTTON);
  }
  return notice('Private mode', 'Private mode saves no portfolio snapshots, so there is nothing to chart here. Ask Portfolio Analyzer for live figures instead, or turn on saving from your profile.',
    '<button class="rail-button inline-button" type="button" data-agent="portfolio" data-prompt="Give me a snapshot of my current net worth.">Ask Portfolio Analyzer</button>');
}

function noSnapshotNotice() {
  return notice('No snapshot yet', 'CA Mode saves one portfolio snapshot a day. The first one is on its way; you can also save one now.', REFRESH_BUTTON);
}

function loadingBlock() {
  return '<div class="page-loading" role="status">Loading…</div>';
}

function errorBlock(error) {
  return `<div class="page-error" role="alert">${escHtml(error.message || 'Something went wrong.')}</div>`;
}

function promptChips(prompts) {
  return `<div class="follow-ups page-chips">${prompts.map(([label, prompt, agent = 'portfolio']) =>
    `<button class="chip" type="button" data-agent="${agent}" data-prompt="${escHtml(prompt)}">${escHtml(label)}</button>`).join('')}</div>`;
}

// Both agents read saved goals and their plans; Portfolio Analyzer refuses every
// question until INDmoney is connected, so goal questions go to Finance Agent until then.
function goalAgent() {
  return isConnected ? 'portfolio' : 'finance';
}

// Line charts draw at most 100 points per series, so thin long histories evenly, keeping the newest.
function thin(points, limit = 100) {
  if (points.length <= limit) return points;
  const step = (points.length - 1) / (limit - 1);
  return Array.from({ length: limit }, (_, index) => points[Math.round(index * step)]);
}

function netWorthSeries(points) {
  return [{ name: 'Net worth', data: thin(points).map((point) => ({ label: point.date, value: point.networthInr })) }];
}

function chartHtml(spec, options) {
  return renderDataChart(spec, options) || '<p class="page-muted">Not enough data to chart yet.</p>';
}

// Replaces a container's HTML, cleaning up and then drawing any Plotly charts.
function setHtml(container, html) {
  destroyPlotlyCharts(container);
  container.innerHTML = html;
  renderPlotlyCharts(container);
}

let toastTimer = null;
function toast(message) {
  let box = document.getElementById('toast');
  if (!box) {
    box = document.createElement('div');
    box.id = 'toast';
    box.className = 'toast';
    box.setAttribute('role', 'alert');
    document.body.appendChild(box);
  }
  box.textContent = message;
  box.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { box.hidden = true; }, 5000);
}

function downloadCsv(filename, rows) {
  const cell = (value) => {
    const text = value === null || value === undefined ? '' : String(value);
    // Leading =, +, - or @ would run as a formula in spreadsheet apps.
    const safe = /^[=+\-@]/.test(text) && !/^-?\d/.test(text) ? `'${text}` : text;
    return /[",\n]/.test(safe) ? `"${safe.replace(/"/g, '""')}"` : safe;
  };
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob([rows.map((row) => row.map(cell).join(',')).join('\n')], { type: 'text/csv' }));
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

// Each page render gets a token so a slow response never overwrites a newer render.
const renderTokens = {};
function startRender(route) {
  renderTokens[route] = (renderTokens[route] || 0) + 1;
  const token = renderTokens[route];
  return () => renderTokens[route] === token;
}

/* ── Routing ────────────────────────────────────────────────────────── */
function parseHash() {
  const [route = '', sub = ''] = location.hash.replace(/^#\/?/, '').split('/');
  if (!route) return { route: 'home', sub: '' };
  if (ROUTE_ALIASES[route]) {
    // Keep old links and bookmarks working, and show the page's own address.
    history.replaceState(null, '', `#/${ROUTE_ALIASES[route]}`);
    return { route: ROUTE_ALIASES[route], sub: '' };
  }
  return ROUTES.includes(route) ? { route, sub: safeDecode(sub) } : { route: 'not-found', sub: '' };
}

function safeDecode(text) {
  try { return decodeURIComponent(text); } catch { return text; }
}

function routeTitle(route, sub) {
  const [title] = ROUTE_META[route] || ROUTE_META['not-found'];
  if (route === 'planning' && CALCULATORS[sub]) return `${CALCULATORS[sub].title} · ${title}`;
  if (route === 'activity' && sub) return `${sub.startsWith('answer-') ? 'Answer' : 'Investigation'} · ${title}`;
  return title;
}

// One anonymous count per page opened (app/page_views.py stores only date, page and number).
// The server decides whether to count; private mode is skipped here to save the request.
let lastCountedRoute = null;
function countPageView(route) {
  if (!sessionReady() || route === lastCountedRoute) return;
  lastCountedRoute = route;
  if (storageMode === 'private') return;
  fetch('/api/page-views', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ route }), keepalive: true,
  }).catch(() => {});
}

function updateRouteMeta(route, sub) {
  document.title = `${routeTitle(route, sub)} · CA Mode`;
  metaDescription?.setAttribute('content', (ROUTE_META[route] || ROUTE_META['not-found'])[1]);
}

function navigate(route, sub = '') {
  const hash = route === 'home' ? '#/' : `#/${route}${sub ? `/${encodeURIComponent(sub)}` : ''}`;
  if (location.hash !== hash) history.pushState(null, '', hash);
  renderRoute();
}

let routeRendered = false;
let routeToken = 0;
// Resolves once the latest route's page is showing and its post-swap work has run (already resolved when the
// change was not animated). Callers that navigate() and then need the new page visible (focus) wait on it.
let routeSwapped = Promise.resolve();
function renderRoute() {
  const { route, sub } = parseHash();
  const isChat = route === 'chat';
  const changed = route !== currentRoute;
  const animate = changed && routeRendered;
  routeRendered = true;
  currentRoute = route;
  currentSub = sub;
  const token = ++routeToken;
  // Showing and hiding the two bodies is what a view transition animates; with one it runs a frame later.
  // A superseded swap (a timer fallback arriving late) must not show its older page; the latest one always runs.
  const swap = () => {
    if (token !== routeToken) return;
    chatHead.hidden = !isChat;
    chatScroll.hidden = !isChat;
    inputArea.hidden = !isChat;
    pageView.hidden = isChat;
    document.body.classList.toggle('route-chat', isChat);
    pageView.querySelectorAll('.page').forEach((page) => { page.hidden = page.dataset.page !== route; });
  };
  // Everything that needs the new page visible (scrolling, sizing charts, the rail) runs after the swap, and only
  // for the latest route: a later navigation supersedes it.
  const after = () => {
    if (token !== routeToken) return;
    document.dispatchEvent(new CustomEvent('ca:route', { detail: { route } }));
    if (isChat) {
      scrollToBottom();
      return;
    }
    if (changed) pageView.scrollTop = 0;
    renderPage(route).catch((error) => console.warn('Page failed to render:', error));
  };
  updateRouteMeta(route, sub);
  countPageView(route);
  document.querySelectorAll('#sidebar [data-route], #tabbar [data-route]').forEach((link) => {
    if (link.dataset.route === route) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  });
  // Pages without their own tab live behind More.
  document.getElementById('menu-toggle').classList.toggle('is-active', !document.querySelector(`#tabbar [data-route="${route}"]`));
  setSidebarOpen(false);
  if (animate) {
    routeSwapped = withViewTransition(document, swap).then(after, (error) => console.warn('Page change failed:', error));
  } else {
    swap();
    after();
    routeSwapped = Promise.resolve();
  }
}

async function renderPage(route) {
  if (!sessionReady()) return;
  const renderers = {
    home: renderHome, portfolio: renderPortfolio, holdings: renderHoldings, returns: renderReturns, planning: renderPlanning,
    markets: renderMarkets, goals: renderGoals, reports: renderReports, activity: renderActivity, chats: renderAllChats,
  };
  await renderers[route]?.();
}

window.addEventListener('hashchange', renderRoute);
document.addEventListener('ca:session', () => {
  pageCache.clear();
  renderRoute();
});
// Another profile may sign in next, so drop this one's figures from the page.
document.addEventListener('ca:session-ended', () => {
  pageCache.clear();
  lastCountedRoute = null;
  latestHoldings = [];
  latestFigures = null;
  document.getElementById('holdings-csv').hidden = true;
  Object.assign(holdingsView, { type: 'ALL', query: '', sort: 'value', reversed: false });
  reportPoints = [];
  returnsBenchmark = 'nifty50';
  taxFy = null;
  resetActivity();
  for (const id of ['home-stats', 'home-chats', 'home-allocation', 'home-performance', 'home-holdings', 'home-insights', 'home-goals', 'portfolio-body', 'holdings-body', 'returns-body', 'markets-body', 'goals-body', 'saved-context-body', 'reports-body', 'activity-body', 'all-chats']) {
    setHtml(document.getElementById(id), '');
  }
  for (const id of ['portfolio-asof', 'holdings-asof', 'returns-asof', 'home-name', 'home-networth-value', 'home-networth-change']) document.getElementById(id).textContent = '';
  if (goalDialog.open) goalDialog.close();
});
document.addEventListener('ca:snapshot', () => {
  clearPortfolioCache();
  if (currentRoute !== 'chat') renderPage(currentRoute);
});
document.addEventListener('ca:chats', () => {
  if (!sessionReady()) return;
  if (currentRoute === 'chats') renderAllChats();
  if (currentRoute === 'home') renderHomeChats();
});

chatSearch.addEventListener('input', () => {
  if (currentRoute !== 'chats') navigate('chats');
  else renderAllChats();
});

document.addEventListener('click', async (event) => {
  const target = event.target.closest('[data-connect], [data-go], [data-refresh-snapshot], .js-snapshot-refresh');
  if (!target || target.disabled) return;
  if (target.matches('[data-connect]')) {
    openBrokers();
    return;
  }
  if (target.matches('[data-go]')) {
    navigate(target.dataset.go);
    if (target.hasAttribute('data-new-chat')) startNewChat().catch(showError);
    return;
  }
  const label = target.textContent;
  target.disabled = true;
  target.textContent = 'Saving snapshot…';
  try {
    await refreshSnapshot();
  } catch (error) {
    toast(error.message);
  } finally {
    target.disabled = false;
    target.textContent = label;
  }
});

/* ── Home ───────────────────────────────────────────────────────────── */
// Allocation colours, in order of size; CSS maps each to a theme colour (.series-1 … .series-8).
const SERIES_COUNT = 8;
let homeRange = 365;

// One KPI card: one label, one figure, one note.
function kpiCard(label, value, note = '', tone = '') {
  return `<div class="kpi-card"><p class="kpi-label">${escHtml(label)}</p><p class="kpi-value ${tone}">${escHtml(value)}</p>${note ? `<p class="kpi-note">${escHtml(note)}</p>` : ''}</div>`;
}

function historyChartHtml(points, title, options = {}) {
  return chartHtml({ type: 'line', title, unit: '₹', series: netWorthSeries(points) }, { history: true, ...options });
}

// Marks the history line and its area after Plotly has drawn them, so the entrance can draw the line left to right.
function drawHistoryLine(chartEl) {
  const mark = () => {
    const line = chartEl.querySelector('.scatterlayer .js-line');
    if (!line) return false;
    line.classList.add('history-line-draw');
    line.setAttribute('pathLength', '1');
    chartEl.querySelector('.scatterlayer .js-fill')?.classList.add('history-area-in');
    return true;
  };
  if (mark() || typeof MutationObserver !== 'function') return;
  const observer = new MutationObserver(() => { if (mark()) observer.disconnect(); });
  observer.observe(chartEl, { childList: true, subtree: true });
  setTimeout(() => observer.disconnect(), 3000);
}

let entranceTimer = null;
// Leaving Home ends a running entrance, so coming back within 1.6s does not replay it.
document.addEventListener('ca:route', (event) => {
  if (event.detail?.route === 'home') return;
  clearTimeout(entranceTimer);
  document.querySelector('[data-page="home"]')?.removeAttribute('data-entrance');
});

async function renderHome() {
  const isCurrent = startRender('home');
  const homePage = document.querySelector('[data-page="home"]');
  document.getElementById('home-name').textContent = currentUser ? `, ${currentUser.displayName}` : '';
  document.querySelectorAll('.js-goal-agent').forEach((chip) => { chip.dataset.agent = goalAgent(); });
  document.getElementById('home-ask-agent').textContent = `${agentName()} · opens in Ask AI`;
  updateGreeting();
  renderHomeChats();
  const stats = document.getElementById('home-stats');
  const value = document.getElementById('home-networth-value');
  const change = document.getElementById('home-networth-change');
  const chart = document.getElementById('home-performance');
  const refresh = document.querySelector('[data-page="home"] .js-snapshot-refresh');
  const parts = ['home-allocation', 'home-holdings', 'home-insights'].map((id) => document.getElementById(id));
  const goalsPromise = getGoals().catch(() => []);
  renderHomeGoals(goalsPromise, isCurrent);
  const access = portfolioAccess();
  const range = document.getElementById('home-range');
  refresh.hidden = access !== 'ok';
  range.hidden = access !== 'ok';
  if (access !== 'ok') {
    homePage.removeAttribute('data-entrance');
    value.textContent = '';
    change.textContent = '';
    stats.innerHTML = '';
    stats.hidden = true;
    setHtml(chart, access === 'private'
      ? '<div class="home-empty"><p class="home-empty-title">Live only in private mode</p><p class="page-muted">Private mode keeps no snapshots, so there is no history to chart. Portfolio Analyzer can still read your connected brokers live.</p><button class="rail-button inline-button" type="button" data-agent="portfolio" data-prompt="Give me a snapshot of my current net worth.">Ask Portfolio Analyzer</button></div>'
      : `<div class="home-empty"><p class="home-empty-title">Connect a broker</p><p class="page-muted">Connect a broker to see your net worth, holdings and how they change each day. Access is read-only.</p>${CONNECT_BUTTON}</div>`);
    const message = access === 'private'
      ? '<p class="page-muted">Private mode keeps no snapshots.</p>'
      : '<p class="page-muted">Appears once a broker is connected.</p>';
    parts.forEach((part) => { part.innerHTML = message; });
    return;
  }
  stats.hidden = false;
  stats.classList.add('is-loading');
  stats.innerHTML = ['Invested', 'Returns', "Today's change", 'Liabilities'].map((label) => kpiCard(label, '…')).join('');
  setHtml(chart, loadingBlock());
  parts.forEach((part) => { part.innerHTML = loadingBlock(); });
  const [portfolio, trend] = await Promise.all([getPortfolio().catch((error) => ({ error })), getHistory(homeRange).catch(() => null)]);
  if (!isCurrent()) return;
  if (portfolio.error || !portfolio.available) {
    homePage.removeAttribute('data-entrance');
    range.hidden = true;
    value.textContent = '';
    change.textContent = '';
    stats.innerHTML = '';
    stats.hidden = true;
    setHtml(chart, portfolio.error ? errorBlock(portfolio.error)
      : `<div class="home-empty"><p class="home-empty-title">No snapshot yet</p><p class="page-muted">CA Mode saves one portfolio snapshot a day. The first one is on its way; you can also save one now.</p>${REFRESH_BUTTON}</div>`);
    const message = portfolio.error ? '<p class="page-muted">Could not load your portfolio.</p>' : '<p class="page-muted">Appears after your first snapshot.</p>';
    parts.forEach((part) => { part.innerHTML = message; });
    return;
  }
  const figures = portfolio.figures;
  const series = historySeries(trend);
  const points = series.points;
  const netWorth = figures.totals.net_worth_inr ?? portfolio.networthInr;
  const moved = historyChange(points);
  value.textContent = money(netWorth);
  change.innerHTML = moved
    ? `<span class="change-pill ${toneOf(moved.change)}">${moved.change < 0 ? '▼' : '▲'} ${escHtml(signedMoney(moved.change))} · ${escHtml(percent(moved.pct))}</span> <span>${escHtml(spanPhrase(moved.days))}</span>`
    : `<span>From your snapshot of ${escHtml(formatDate(portfolio.asOfDate))}</span>`;
  // The entrance plays on the first Home render of a browser session only; the figures are written once, final.
  let storage = null;
  try { storage = window.sessionStorage; } catch (error) { /* blocked */ }
  const play = claimEntrance(storage);
  if (play) {
    homePage.dataset.entrance = 'play';
    clearTimeout(entranceTimer);
    entranceTimer = setTimeout(() => homePage.removeAttribute('data-entrance'), 1600);
  }
  setHtml(chart, points.length > 1
    ? historyChartHtml(points, `${series.includesBrokers ? 'Net worth with brokers' : 'Net worth'}, last ${homeRange} days`, { compact: true, area: true, height: 220 })
    : '<p class="page-muted home-chart-empty">The trend appears after a second daily snapshot.</p>');
  if (play && points.length > 1) drawHistoryLine(chart);
  stats.innerHTML = homeKpis(figures, portfolio.holdings || []);
  stats.classList.remove('is-loading');
  parts[0].innerHTML = allocationCard(figures.by_asset_type || []);
  parts[1].innerHTML = topHoldingsList(figures.top_holdings || []);
  parts[2].innerHTML = insightList(portfolio);
}

function homeKpis(figures, holdings) {
  const pnl = figures.pnl || {};
  const day = dayChange(holdings);
  return kpiCard('Invested', money(pnl.invested_inr), costNote(pnl))
    + kpiCard('Returns', signedMoney(pnl.pnl_inr), Number.isFinite(pnl.pnl_pct) ? `${percent(pnl.pnl_pct, { signed: true })} on those holdings` : '', toneOf(pnl.pnl_inr))
    + kpiCard("Today's change", day ? signedMoney(day.change) : '—', day ? `${percent(day.pct, { signed: true })} · ${day.up} up, ${day.down} down` : 'No moves in the latest snapshot', day ? toneOf(day.change) : '')
    + kpiCard('Liabilities', money(figures.totals?.liabilities_inr), 'Loans and card dues');
}

// The latest snapshot's one-day moves summed over holdings, as the rail's insight does.
function dayChange(holdings) {
  const moved = holdings.filter((item) => Number.isFinite(item.one_day_change_inr) && item.one_day_change_inr !== 0);
  if (!moved.length) return null;
  const change = moved.reduce((sum, item) => sum + item.one_day_change_inr, 0);
  const base = holdings.reduce((sum, item) => sum + (item.current_value_inr || 0), 0) - change;
  const up = moved.filter((item) => item.one_day_change_inr > 0).length;
  return { change, pct: base > 0 ? change / base * 100 : NaN, up, down: moved.length - up };
}

// A stacked bar and a list with each asset type's full name, value and share.
function allocationCard(rows) {
  const shares = allocationShares(rows);
  if (!shares.length) return '<p class="page-muted">No holdings in the latest snapshot.</p>';
  const series = (index) => `series-${(index % SERIES_COUNT) + 1}`;
  const label = shares.map((row) => `${assetTypeLabel(row.assetType)} ${percent(row.pct)}`).join(', ');
  return `<div class="stack-bar" role="img" aria-label="${escHtml(label)}">${shares.map((row, index) =>
    `<span class="${series(index)}" style="width:${row.pct.toFixed(2)}%"></span>`).join('')}</div>
    <ul class="alloc-list">${shares.map((row, index) => `<li><span class="alloc-swatch ${series(index)}" aria-hidden="true"></span>
      <span class="alloc-name">${escHtml(assetTypeLabel(row.assetType))}</span>
      <span class="alloc-value">${escHtml(money(row.value))}</span><strong class="alloc-pct">${escHtml(percent(row.pct))}</strong></li>`).join('')}</ul>`;
}

const ASSET_TYPE_SINGULAR = { MF: 'Mutual fund', IND_STOCK: 'Indian stock', US_STOCK: 'US stock', FD: 'Fixed deposit', BONDS: 'Bond' };

function topHoldingsList(rows) {
  if (!rows.length) return '<p class="page-muted">No holdings in the latest snapshot.</p>';
  return `<ul class="holding-list">${rows.slice(0, 5).map((row) => {
    const where = [ASSET_TYPE_SINGULAR[row.asset_type] || assetTypeLabel(row.asset_type), row.broker,
      Number.isFinite(row.share_of_portfolio_pct) ? percent(row.share_of_portfolio_pct) : ''].filter(Boolean).join(' · ');
    const pnl = Number.isFinite(row.pnl_pct)
      ? `<span class="holding-pnl ${toneOf(row.pnl_pct)}">${escHtml(percent(row.pnl_pct, { signed: true }))}</span>`
      : '<span class="holding-pnl page-muted">No cost reported</span>';
    return `<li><span class="holding-main"><span class="holding-title">${escHtml(row.name || row.code || 'Holding')}</span><small>${escHtml(where)}</small></span>
      <span class="holding-figures"><strong>${escHtml(money(row.current_value_inr))}</strong>${pnl}</span></li>`;
  }).join('')}</ul>`;
}

function insightList(portfolio) {
  const insights = portfolioInsights(portfolio, 3);
  if (!insights.length) return '<p class="page-muted">Nothing stood out in your latest snapshot.</p>';
  const arrows = { up: '▲', down: '▼' };
  return `<ul class="change-list">${insights.map((insight) => `<li>
      <span class="change-mark ${insight.tone === 'up' ? 'is-up' : insight.tone === 'down' ? 'is-down' : 'is-other'}" aria-hidden="true">${arrows[insight.tone] || '•'}</span>
      <span class="change-body"><span>${escHtml(insight.title)}</span><small>${escHtml(insight.detail)}</small></span>
      <button class="ask-why" type="button" data-agent="portfolio" data-prompt="${escHtml(insight.prompt)}" aria-label="Ask why: ${escHtml(insight.title)}">Ask why</button></li>`).join('')}</ul>`;
}

const GOAL_TONE_CLASSES = { good: 'is-good', conditional: 'is-conditional', behind: 'is-behind' };

function monthYear(isoDate) {
  if (!isoDate) return '';
  return new Date(`${isoDate}T00:00:00`).toLocaleDateString([], { month: 'short', year: 'numeric' });
}

async function renderHomeGoals(goalsPromise, isCurrent) {
  const box = document.getElementById('home-goals');
  box.innerHTML = loadingBlock();
  const goals = await goalsPromise;
  if (!isCurrent()) return;
  const shown = goals.filter((goal) => !isDraft(goal)).slice(0, 3);
  const add = goals.length < MAX_GOALS ? '<button class="add-row" type="button" data-add-goal>+ Add a goal</button>' : '';
  if (!shown.length) {
    box.innerHTML = `<p class="page-muted">Set what you are saving for and track it here.</p>${add}`;
    return;
  }
  box.innerHTML = `<ul class="goal-progress-list">${shown.map((goal) => {
    const progress = Number(goal.plan?.progressPct);
    const known = Number.isFinite(progress);
    const tone = GOAL_TONE_CLASSES[goalTone(goal.plan)];
    const target = headlineTarget(goal);
    const of = target.amount != null ? ` of ${amountShort(target.amount, goal.currency)}` : '';
    return `<li><button type="button" data-edit-goal="${escHtml(goal.id)}" aria-label="Edit ${escHtml(goal.name)}">
      <span class="goal-progress-head"><span class="goal-progress-name">${escHtml(goal.name)}</span><span class="tone-pill ${tone}">${escHtml(goalStatus(goal.plan)[0])}</span></span>
      <span class="progress-bar ${tone}" aria-hidden="true"><span style="width:${known ? Math.min(100, Math.max(0, progress)).toFixed(1) : 0}%"></span></span>
      <span class="goal-progress-foot"><span>${known ? `${Math.floor(progress)}%${escHtml(of)}` : 'Progress unknown'}</span><span>${goal.targetDate ? `by ${escHtml(monthYear(goal.targetDate))}` : ''}</span></span>
    </button></li>`;
  }).join('')}</ul>${add}`;
}

document.querySelectorAll('[data-home-range]').forEach((button) => button.addEventListener('click', () => {
  homeRange = Number(button.dataset.homeRange);
  document.querySelectorAll('[data-home-range]').forEach((other) => other.setAttribute('aria-pressed', String(other === button)));
  if (currentRoute === 'home') renderHome();
}));

const homeAskForm = document.getElementById('home-ask');
const homeAskInput = document.getElementById('home-ask-input');
homeAskForm.addEventListener('submit', (event) => {
  event.preventDefault();
  const text = homeAskInput.value.trim();
  if (!text) return;
  homeAskInput.value = '';
  runPrompt(text).catch(showError);
});
// Enter sends, Shift+Enter starts a new line, as in the chat composer.
homeAskInput.addEventListener('keydown', (event) => {
  if (event.key === 'Enter' && !event.shiftKey && !isComposingEnter(event)) {
    event.preventDefault();
    homeAskForm.requestSubmit();
  }
});

function renderHomeChats() {
  const list = document.getElementById('home-chats');
  list.innerHTML = '';
  // Untitled chats have no messages yet, so there is nothing to continue.
  const recent = chats.filter((chat) => chat.title && chat.title !== 'New chat').slice(0, 4);
  if (!recent.length) {
    list.innerHTML = '<p class="page-muted">No conversations yet. Ask anything to get started.</p>';
    return;
  }
  recent.forEach((chat) => list.appendChild(chatRow(chat, { showAgent: true })));
}

/* ── Portfolio Overview ─────────────────────────────────────────────── */
let trendDays = 90;

async function renderPortfolio() {
  const isCurrent = startRender('portfolio');
  const body = document.getElementById('portfolio-body');
  const asOf = document.getElementById('portfolio-asof');
  const refresh = document.querySelector('[data-page="portfolio"] .js-snapshot-refresh');
  const access = portfolioAccess();
  refresh.hidden = access !== 'ok';
  asOf.textContent = '';
  if (access !== 'ok') {
    setHtml(body, accessNotice(access));
    return;
  }
  setHtml(body, loadingBlock());
  let data;
  try {
    data = await getPortfolio();
  } catch (error) {
    if (isCurrent()) setHtml(body, errorBlock(error));
    return;
  }
  if (!isCurrent()) return;
  if (!data.available) {
    setHtml(body, noSnapshotNotice());
    return;
  }
  asOf.textContent = `From your snapshot of ${formatCaptured(data.capturedAt)}.`;
  const f = data.figures;
  const t = f.totals;
  const p = f.pnl;
  const stats = kpiCard('Net worth', money(t.net_worth_inr ?? data.networthInr), data.asOfDate ? `As of ${formatDate(data.asOfDate)}` : '')
    + kpiCard('Current value', money(t.current_value_inr), 'All investments')
    + kpiCard('Invested', money(t.invested_inr), 'As reported by INDmoney')
    + kpiCard('P&L', signedMoney(p.pnl_inr), Number.isFinite(p.pnl_pct) ? `${percent(p.pnl_pct, { signed: true })} on ${p.holdings_counted} holdings with a cost` : 'No holding reports a cost', toneOf(p.pnl_inr))
    + kpiCard('Liabilities', money(t.liabilities_inr), 'Loans and card dues');

  const allocation = (f.by_asset_type || []).filter((row) => row.current_value_inr > 0)
    .map((row) => ({ label: assetTypeLabel(row.asset_type), value: row.current_value_inr }));
  const classes = (f.by_asset_class || []).map((row) =>
    `<tr><td>${escHtml(row.assetclass_l2 || 'Other')}</td><td>${money(row.current_value_inr)}</td><td>${percent(row.share_pct)}</td></tr>`).join('');
  const caps = (f.by_market_cap_direct_stocks || []).map((row) =>
    `<tr><td>${escHtml(row.market_cap || 'Other')}</td><td>${money(row.current_value_inr)}</td><td>${percent(row.share_pct)}</td></tr>`).join('');
  const c = f.concentration || {};
  const concentration = `<dl class="fact-list">
      <div><dt>Holdings</dt><dd>${Number(c.holdings_count) || 0}</dd></div>
      <div><dt>Largest holding</dt><dd>${escHtml(c.largest_holding || '—')} ${Number.isFinite(c.largest_holding_pct) ? `(${percent(c.largest_holding_pct)})` : ''}</dd></div>
      <div><dt>Top 5 holdings</dt><dd>${percent(c.top_5_pct)} of the portfolio</dd></div>
      <div><dt>Top 10 holdings</dt><dd>${percent(c.top_10_pct)} of the portfolio</dd></div>
    </dl>`;
  const notes = [...(f.data_notes || []), ...Object.keys(data.unavailable || {}).map((name) => `${name} could not be fetched for this snapshot.`)];

  setHtml(body, `
    <div class="kpi-strip kpi-strip-5" aria-label="Key figures">${stats}</div>
    ${pageSection('Net worth trend', '<div id="trend-chart"></div>', { actions: trendControls() })}
    <div class="page-columns">
      ${pageSection('Allocation by asset type', chartHtml({ type: 'donut', title: 'Allocation by asset type', unit: '₹', data: allocation }, { page: true }))}
      <div class="page-stack">
        ${pageSection('Concentration', concentration)}
        ${classes ? pageSection('Asset classes', tableSurface(`<table class="data-table compact"><thead><tr><th>Class</th><th>Value</th><th>Share</th></tr></thead><tbody>${classes}</tbody></table>`)) : ''}
        ${caps ? pageSection('Direct stocks by market cap', tableSurface(`<table class="data-table compact"><thead><tr><th>Market cap</th><th>Value</th><th>Share</th></tr></thead><tbody>${caps}</tbody></table>`)) : ''}
      </div>
    </div>
    ${pageSection('Top holdings', holdingsTable(f.top_holdings || [], { compact: true }), { actions: '<a class="panel-link" href="#/holdings">All holdings</a>' })}
    ${notes.length ? pageSection('About these numbers', `<ul class="note-list">${notes.map((note) => `<li>${escHtml(note)}</li>`).join('')}</ul>`) : ''}
    ${promptChips([
      ['Explain my allocation', 'Explain my current asset allocation and what stands out.'],
      ['Concentration risk', 'Is my portfolio too concentrated? Look at my largest holdings and sectors.'],
      ['Rebalancing ideas', 'Based on my risk appetite and goals, how far is my allocation from a balanced mix? Explain the trade-offs, without recommending specific products.'],
    ])}`);
  renderTrend();
}

function trendControls() {
  return `<div class="seg seg-small" role="group" aria-label="Trend period">${[[30, '1M'], [90, '3M'], [180, '6M'], [365, '1Y']].map(([days, label]) =>
    `<button type="button" data-trend-days="${days}" aria-pressed="${days === trendDays}">${label}</button>`).join('')}</div>`;
}

async function renderTrend() {
  const container = document.getElementById('trend-chart');
  if (!container) return;
  let data;
  try {
    data = await getHistory(trendDays);
  } catch (error) {
    setHtml(container, errorBlock(error));
    return;
  }
  const series = historySeries(data);
  const points = series.points;
  if (points.length < 2) {
    setHtml(container, '<p class="page-muted">The trend appears once there are two days of snapshots.</p>');
    return;
  }
  setHtml(container, historyChartHtml(points, `${series.includesBrokers ? 'Net worth with brokers' : 'Net worth'}, last ${trendDays} days`)
    + (series.note ? `<p class="page-muted small">${escHtml(series.note)}</p>` : ''));
}

document.addEventListener('click', (event) => {
  const button = event.target.closest('[data-trend-days]');
  if (!button) return;
  trendDays = Number(button.dataset.trendDays);
  button.parentElement.querySelectorAll('button').forEach((item) => item.setAttribute('aria-pressed', String(item === button)));
  renderTrend();
});

function holdingsTable(holdings, { compact = false } = {}) {
  if (!holdings.length) return '<p class="page-muted">No holdings in this view.</p>';
  const rows = holdings.map((item) => {
    const where = [item.broker, assetTypeLabel(item.asset_type)].filter(Boolean).join(' · ');
    const ask = `Tell me about my holding ${item.name}: its value, P&L, share of my portfolio, and anything to keep an eye on.`;
    return `<tr>
      <td><div class="holding-name-cell">${holdingLogoHtml(item)}<span class="holding-text"><span class="holding-name">${escHtml(item.name || item.code || 'Unnamed')}</span><small>${escHtml(where)}</small></span></div></td>
      <td>${money(item.current_value_inr)}${Number.isFinite(item.current_value_usd) ? `<small>$${plainNumber.format(item.current_value_usd)}</small>` : ''}</td>
      ${compact ? '' : `<td>${money(item.invested_inr)}</td>`}
      <td class="${toneOf(item.pnl_inr)}">${item.pnl_inr === null ? '<span class="page-muted" title="No invested amount reported (usually a linked broker)">n/a</span>' : `${signedMoney(item.pnl_inr)}<small>${percent(item.pnl_pct, { signed: true })}</small>`}</td>
      <td>${percent(item.share_of_portfolio_pct)}</td>
      ${compact ? '' : `<td class="${toneOf(item.one_day_change_inr)}">${Number.isFinite(item.one_day_change_inr) && item.one_day_change_inr !== 0 ? signedMoney(item.one_day_change_inr) : '—'}</td>
      <td><button class="table-action" type="button" data-agent="portfolio" data-prompt="${escHtml(ask)}">Ask</button></td>`}
    </tr>`;
  }).join('');
  return `<div class="table-scroll table-surface"><table class="data-table"><thead><tr>
      <th>Holding</th><th>Value</th>${compact ? '' : '<th>Invested</th>'}<th>P&amp;L</th><th>Share</th>${compact ? '' : '<th>1 day</th><th><span class="sr-only">Ask AI</span></th>'}
    </tr></thead><tbody>${rows}</tbody></table></div>`;
}

/* ── Holdings (INDmoney, connected brokers and CAS statements) ──────── */
// One page for every holding: a tab per source (All, INDmoney, then each broker), the selected
// source's figures, its rows with filters, and the CAS statements card (index.html, app.js).
// The asset-type filter, search and sort stay while moving between tabs.
const holdingsView = { type: 'ALL', query: '', sort: 'value', reversed: false };
// The selected source's rows: the table, its filters and Download CSV read them.
let latestHoldings = [];
// The selected source's figures: the cards read them, or the chosen asset type's part of them.
let latestFigures = null;
// Whether a detailed CAS gives this source's mutual funds an XIRR; without one the column is left out.
let hasFundReturns = false;
// The largest share in the selected source, so share bars keep their length while filtering.
let largestShare = 0;

// Sorting is in the column headers; the cards below 640px have none, so they keep this list as a menu.
const HOLDING_SORT_LABELS = [['value', 'Value'], ['invested', 'Invested'], ['pnl', 'Gain (₹)'], ['pnlPct', 'Gain (%)'], ['xirr', 'XIRR'], ['share', 'Share'], ['day', '1-day change'], ['name', 'Name']];
// Each sortable column's header buttons; Gain shows an amount and a percentage, so it sorts by either.
const HOLDING_COLUMNS = [
  [['name', 'Holding']],
  [['value', 'Value']],
  [['invested', 'Invested']],
  [['pnl', 'Gain'], ['pnlPct', '%', 'Gain %']],
  [['xirr', 'XIRR']],
  [['share', 'Share']],
  [['day', '1 day']],
];
// Tile colours by asset type; anything else gets the neutral tile.
const HOLDING_TONES = { MF: 'tone-mf', IND_STOCK: 'tone-stock', US_STOCK: 'tone-us' };

function holdingsSourceNote(tab, source, data) {
  if (tab.id === 'all') {
    const replaced = Object.entries(data.combined.deduplicated || {})
      .map(([name, count]) => `${count} INDmoney ${count === 1 ? 'row' : 'rows'} for ${name} replaced by ${name}'s own`).join('; ');
    const missing = Object.entries(data.combined.onlyInIndmoney || {})
      .map(([name, count]) => `${count} ${count === 1 ? 'holding' : 'holdings'} INDmoney lists at ${name} ${count === 1 ? 'was' : 'were'} not found in ${name}'s own data, so ${count === 1 ? 'it is' : 'they are'} left out`).join('; ');
    return `Holdings only: INDmoney's net worth outside holdings is not included.${replaced ? ` ${replaced}, so nothing is counted twice.` : ''}${missing ? ` ${missing}.` : ''}`;
  }
  if (!source.available) return 'No holdings to show yet.';
  const when = source.asOf ? `As of ${formatCaptured(source.asOf)}.` : '';
  const moved = Object.entries(source.movedTo || {})
    .map(([name, count]) => ` ${count} ${name} ${count === 1 ? 'holding is' : 'holdings are'} shown on the ${name} tab instead.`).join('');
  return source.stale ? `${when} The login has ended, so these are the last holdings fetched.${moved}` : `${when}${moved}`;
}

// Nothing to show from any source: say why, then one action.
function holdingsEmpty() {
  if (isConnected) return storageMode === 'private' ? accessNotice('private') : noSnapshotNotice();
  return notice('No holdings yet', 'Connect a broker to see every holding here, with search and CSV download. Access is read-only.', CONNECT_BUTTON);
}

// The XIRR column shows only while the table can list mutual funds.
function showsXirr() {
  return hasFundReturns && ['ALL', 'MF'].includes(holdingsView.type);
}

// Sorting by a column that is no longer there would look like no order at all.
function settleHoldingSort() {
  if (holdingsView.sort === 'xirr' && !showsXirr()) Object.assign(holdingsView, { sort: 'value', reversed: false });
}

function holdingSortOptions() {
  return HOLDING_SORT_LABELS.filter(([value]) => value !== 'xirr' || showsXirr()).map(([value, label]) =>
    `<option value="${value}" ${value === holdingsView.sort ? 'selected' : ''}>${label}</option>`).join('');
}

function xirrCell(item) {
  const own = holdingReturn(item);
  return `<td class="h-xirr ${item.asset_type === 'MF' ? toneOf(own.value) : 'is-none'}" data-label="XIRR"${own.note ? ` title="${escHtml(own.note)}"` : ''}>${escHtml(own.text)}${own.sub ? `<small>${escHtml(own.sub)}</small>` : ''}</td>`;
}

// Under the table: where XIRR comes from, or how to get it.
function xirrNotes(returns) {
  if (!returns || !latestHoldings.some((item) => item.asset_type === 'MF')) return [];
  if (!returns.available) return ['To see XIRR on your mutual funds, upload a detailed CAS from CAMS or KFintech covering since inception, under CAS statements.'];
  const to = returns.statementTo ? ` to ${formatDate(returns.statementTo)}` : '';
  return [`XIRR uses the transactions in your detailed CAS${to}, across all folios of a fund. Later purchases and sales are not in it.`];
}

function costNote(pnl) {
  const counted = Number(pnl.holdings_counted);
  const excluded = Number(pnl.holdings_excluded);
  if (!Number.isFinite(counted)) return '';
  return Number.isFinite(excluded) && excluded > 0 ? `${counted} of ${counted + excluded} ${counted + excluded === 1 ? 'holding reports' : 'holdings report'} a cost` : `${counted} ${counted === 1 ? 'holding' : 'holdings'} with a cost`;
}

// The whole source's cards, or one asset type's (the server's figures for it; missing ones show as "—").
function holdingsKpis(source, holdings, type) {
  const figures = type === 'ALL' ? source : source?.by_held_type?.[type];
  const rows = filterHoldings(holdings, { type });
  const totals = figures?.totals || {};
  const pnl = figures?.pnl || {};
  const day = dayChange(rows);
  const hasGain = Number.isFinite(pnl.pnl_inr);
  return kpiCard('Current value', money(totals.current_value_inr), `${type === 'ALL' ? 'All ' : `${assetTypeLabel(type)} · `}${rows.length} ${rows.length === 1 ? 'holding' : 'holdings'}`)
    + kpiCard('Invested', money(pnl.invested_inr), costNote(pnl))
    + kpiCard('Gain', signedMoney(pnl.pnl_inr), hasGain ? `${percent(pnl.pnl_pct, { signed: true })} on those holdings` : 'No holding reports a cost', toneOf(pnl.pnl_inr))
    + kpiCard("Today's change", day ? signedMoney(day.change) : '—', day ? `${day.up} up, ${day.down} down` : 'No moves in this data', day ? toneOf(day.change) : '');
}

function sourceTabs(tabs, active, data) {
  const count = (id) => (id === 'all' ? data.combined : data.sources.find((item) => item.id === id))?.holdings?.length;
  return `<div class="source-tabs" role="group" aria-label="Holdings source">${tabs.map((item) => {
    const rows = item.available !== false ? count(item.id) : undefined;
    return `<button type="button" class="source-tab" data-holdings-tab="${escHtml(item.id)}" aria-pressed="${item.id === active.id}">
      ${item.logo ? brokerLogoHtml(item.id, item.label, item.logo) : ''}<span>${escHtml(item.id === 'all' ? 'All holdings' : item.label)}</span>
      ${Number.isFinite(rows) ? `<span class="seg-count">${rows}</span>` : ''}${item.stale ? '<span class="tone-pill is-behind">Stale</span>' : ''}</button>`;
  }).join('')}</div>`;
}

function holdingsFilters(rows) {
  const types = holdingTypeCounts(rows);
  const chip = (type, label) => `<button type="button" class="filter-chip" data-holding-type="${escHtml(type)}" aria-pressed="${type === holdingsView.type}">${escHtml(label)}</button>`;
  return `<div class="holdings-filters">
      <div class="filter-chips" role="group" aria-label="Filter by asset type">
        ${chip('ALL', `All · ${rows.length}`)}${types.length > 1 ? types.map(({ type, count }) => chip(type, `${assetTypeLabel(type)} · ${count}`)).join('') : ''}
      </div>
      <div class="holdings-find">
        <label class="holdings-search">
          <svg class="icon" aria-hidden="true"><use href="/icons.svg?v=4#ph-magnifying-glass"></use></svg>
          <span class="sr-only">Search holdings by name, code or broker</span>
          <input id="holding-search" type="search" placeholder="Search holdings" value="${escHtml(holdingsView.query)}" autocomplete="off" />
        </label>
        <label class="holdings-sort"><span>Sort</span>
          <select id="holding-sort">${holdingSortOptions()}</select>
        </label>
      </div>
    </div>`;
}

// Names start A to Z and figures largest first; choosing the sorted column again reverses it.
function holdingsHeader(sorts) {
  const { sort, reversed } = holdingsView;
  const active = sorts.some(([key]) => key === sort);
  const ascending = (sort === 'name') !== reversed;
  const buttons = sorts.map(([key, label, spoken]) => `<button type="button" class="column-sort${key === sort ? ' is-sorted' : ''}${key === sort && ascending ? ' is-ascending' : ''}" data-holding-sort="${key}"${spoken ? ` aria-label="${escHtml(spoken)}"` : ''}>${escHtml(label)}<svg class="icon" aria-hidden="true"><use href="/icons.svg?v=4#ph-caret-down"></use></svg></button>`).join('');
  return `<th scope="col"${active ? ` aria-sort="${ascending ? 'ascending' : 'descending'}"` : ''}>${buttons}</th>`;
}

// One row per holding. Below 640px of page width the same rows become cards (css: .holdings-table).
function holdingsRows(rows) {
  if (!rows.length) return '<p class="page-muted holdings-none">No holdings match these filters.</p>';
  const withXirr = showsXirr();
  const columns = HOLDING_COLUMNS.filter(([[key]]) => key !== 'xirr' || withXirr);
  const body = rows.map((item) => {
    const name = item.name || item.code || 'Unnamed holding';
    const kind = [ASSET_TYPE_SINGULAR[item.asset_type] || assetTypeLabel(item.asset_type), item.asset_type === 'MF' ? item.asset_class : '', item.broker]
      .filter(Boolean).join(' · ');
    const hasCost = Number.isFinite(item.pnl_inr);
    const share = item.share_of_portfolio_pct;
    const bar = Number.isFinite(share) && largestShare > 0 ? Math.max(2, Math.min(100, share / largestShare * 100)) : 0;
    const day = Number.isFinite(item.one_day_change_inr) && item.one_day_change_inr !== 0 ? item.one_day_change_inr : null;
    const ask = `Tell me about my holding ${name}: its value, P&L, share of my portfolio, and anything to keep an eye on.`;
    return `<tr>
      <th scope="row" class="h-name"><span class="holding-cell">
        ${item.logo ? holdingLogoHtml(item) : `<span class="holding-tile ${HOLDING_TONES[item.asset_type] || 'tone-other'}" aria-hidden="true">${escHtml(holdingInitials(name))}</span>`}
        <span class="holding-text"><span class="holding-name">${escHtml(name)}</span><small>${escHtml(kind)}</small></span></span></th>
      <td class="h-value">${escHtml(money(item.current_value_inr))}${Number.isFinite(item.current_value_usd) ? `<small>$${escHtml(plainNumber.format(item.current_value_usd))}</small>` : ''}</td>
      <td class="h-invested" data-label="Invested">${escHtml(money(item.invested_inr))}</td>
      <td class="h-gain ${hasCost ? toneOf(item.pnl_inr) : ''}">${hasCost
        ? `${escHtml(signedMoney(item.pnl_inr))}<small>${escHtml(percent(item.pnl_pct, { signed: true }))}</small>`
        : '—<small>No cost reported</small>'}</td>
      ${withXirr ? xirrCell(item) : ''}
      <td class="h-share"><span class="share-cell">${bar ? `<span class="share-bar" aria-hidden="true"><span style="width:${bar.toFixed(1)}%"></span></span>` : ''}<span class="share-pct">${escHtml(percent(share))}</span><span class="share-of"> of holdings</span></span></td>
      <td class="h-day ${toneOf(day)}" data-label="1 day">${escHtml(day === null ? '—' : signedMoney(day))}</td>
      <td class="h-ask"><button class="table-action" type="button" data-agent="portfolio" data-prompt="${escHtml(ask)}" aria-label="Ask AI about ${escHtml(name)}">Ask</button></td>
    </tr>`;
  }).join('');
  return `<div class="holdings-scroll"><table class="holdings-table${withXirr ? ' has-xirr' : ''}">
    <caption class="sr-only">Holdings, ${rows.length} shown</caption>
    <thead><tr>${columns.map(holdingsHeader).join('')}<th scope="col"><span class="sr-only">Ask AI</span></th></tr></thead>
    <tbody>${body}</tbody></table></div>`;
}

// Value by broker within the selected source, as a stacked bar and a list (like Home's allocation).
function brokerSplit(rows) {
  const shown = (rows || []).filter((row) => Number.isFinite(row.current_value_inr) && row.current_value_inr > 0);
  if (shown.length < 2) return '';
  const series = (index) => `series-${(index % SERIES_COUNT) + 1}`;
  const label = shown.map((row) => `${row.broker} ${percent(row.share_of_listed_holdings_pct)}`).join(', ');
  return `<section class="broker-split" aria-labelledby="by-broker-title">
    <div class="card-head"><h2 id="by-broker-title" class="card-title">By broker</h2></div>
    <div class="stack-bar" role="img" aria-label="${escHtml(label)}">${shown.map((row, index) =>
      `<span class="${series(index)}" style="width:${(Number(row.share_of_listed_holdings_pct) || 0).toFixed(2)}%"></span>`).join('')}</div>
    <ul class="alloc-list">${shown.map((row, index) => {
      const count = Number(row.holdings) || 0;
      return `<li><span class="alloc-swatch ${series(index)}" aria-hidden="true"></span>
        <span class="alloc-name">${escHtml(row.broker || 'Other')}<small>${count} ${count === 1 ? 'holding' : 'holdings'}</small></span>
        <span class="alloc-value">${escHtml(money(row.current_value_inr))}</span><strong class="alloc-pct">${escHtml(percent(row.share_of_listed_holdings_pct))}</strong></li>`;
    }).join('')}</ul>
  </section>`;
}

async function renderHoldings() {
  const isCurrent = startRender('holdings');
  const body = document.getElementById('holdings-body');
  const asOf = document.getElementById('holdings-asof');
  const csv = document.getElementById('holdings-csv');
  asOf.textContent = '';
  csv.hidden = true;
  setHtml(body, loadingBlock());
  let data;
  try {
    data = await cached('combined', () => fetchJson('/api/holdings/combined'));
  } catch (error) {
    if (isCurrent()) setHtml(body, errorBlock(error));
    return;
  }
  if (!isCurrent()) return;
  latestHoldings = [];
  latestFigures = null;
  const tabs = holdingsTabs(data);
  if (!tabs.length) {
    setHtml(body, holdingsEmpty());
    return;
  }
  const tab = tabs.find((item) => item.id === currentSub) || tabs[0];
  const source = tab.id === 'all' ? data.combined : data.sources.find((item) => item.id === tab.id);
  const isBroker = source.kind === 'broker';
  asOf.textContent = holdingsSourceNote(tab, source, data);
  const refresh = isBroker ? `<button class="gate-secondary" type="button" data-broker-refresh="${escHtml(tab.id)}">Refresh from ${escHtml(tab.label)}</button>` : '';
  const head = `<div class="source-bar">${sourceTabs(tabs, tab, data)}${refresh}</div>`;
  if (source.available === false) {
    setHtml(body, head + notice('No holdings to show', source.problem || 'Nothing has been fetched from this source yet. If its login has ended, reconnect it from your profile.'));
    showActiveSourceTab(body);
    placeTabIndicator(body, { from: lastTabIndicator });
    return;
  }
  latestHoldings = source.holdings || [];
  latestFigures = source.figures;
  // The filter carries over from another tab only where this one offers it; settled before the cards are drawn.
  const types = holdingTypeCounts(latestHoldings);
  if (types.length < 2 || !types.some((item) => item.type === holdingsView.type)) holdingsView.type = 'ALL';
  hasFundReturns = Boolean(data.fundReturns?.available) && latestHoldings.some((item) => item.asset_type === 'MF');
  settleHoldingSort();
  largestShare = Math.max(0, ...latestHoldings.map((item) => item.share_of_portfolio_pct).filter(Number.isFinite));
  csv.hidden = !latestHoldings.length;
  const notes = [...(source.figures?.data_notes || []), ...xirrNotes(data.fundReturns)];
  setHtml(body, `${head}
    <div id="holdings-kpis" class="kpi-strip" aria-label="Key figures">${holdingsKpis(latestFigures, latestHoldings, holdingsView.type)}</div>
    ${latestHoldings.length ? `<section class="panel holdings-panel" aria-label="${escHtml(tab.id === 'all' ? 'All holdings' : `${tab.label} holdings`)}">
      ${holdingsFilters(latestHoldings)}
      <div id="holdings-table"></div>
    </section>` : '<section class="panel"><p class="page-muted">No holdings in this view.</p></section>'}
    ${notes.length ? `<ul class="holdings-notes">${notes.map((note) => `<li>${escHtml(note)}</li>`).join('')}</ul>` : ''}
    ${brokerSplit(source.figures?.by_broker)}`);
  renderHoldingsTable();
  showActiveSourceTab(body);
  placeTabIndicator(body, { from: lastTabIndicator });
}

// The underline under the active source tab. renderHoldings rebuilds the body on every tab click, so the previous
// underline's place is kept here: the new bar starts there and slides (css transition) to the new tab.
let lastTabIndicator = null;
let tabIndicatorListening = false;
// Leaving Holdings forgets the underline, so coming back starts in place instead of sliding from an old spot.
document.addEventListener('ca:route', (event) => { if (event.detail?.route !== 'holdings') lastTabIndicator = null; });

function measureTabIndicator(body) {
  const bar = body.querySelector('.source-tabs');
  const active = bar?.querySelector('.source-tab[aria-pressed="true"]');
  if (!bar || !active) return null;
  // The bar is the tabs' offset parent (position: relative), so its own offset is zero in this frame.
  return { bar, ...tabIndicator(active, { offsetLeft: 0, offsetWidth: bar.offsetWidth }) };
}

function setTabIndicator(bar, { x, w }) {
  bar.style.setProperty('--tab-x', `${x}px`);
  bar.style.setProperty('--tab-w', String(w / 100));
}

// Puts the underline somewhere with its transition off, and commits it, so nothing animates to get there.
function snapTabIndicator(bar, place) {
  bar.classList.add('is-placing');
  setTabIndicator(bar, place);
  getComputedStyle(bar, '::after').transform; // commit while transitions are off
  bar.classList.remove('is-placing');
  getComputedStyle(bar, '::after').transform; // and commit with them back on, so the next change transitions
}

function placeTabIndicator(body, { from } = {}) {
  const target = measureTabIndicator(body);
  if (!target || !(target.w > 0)) return;
  // A bar may already have been styled without the variables (a forced layout earlier in the render), so the
  // start is always committed with transitions off: the previous tab's place when there is one, else the target.
  const slides = from && from.w > 0 && (from.x !== target.x || from.w !== target.w);
  snapTabIndicator(target.bar, slides ? from : target);
  if (slides) setTabIndicator(target.bar, target);
  lastTabIndicator = { x: target.x, w: target.w };
  if (tabIndicatorListening) return;
  tabIndicatorListening = true;
  // Resizes, tab logos and fonts change tab widths: the underline snaps to the new place instead of sliding.
  const settle = () => {
    const current = measureTabIndicator(body);
    if (!current || !(current.w > 0)) return;
    // A logo that loads from cache changes nothing: leave a slide in progress alone.
    if (lastTabIndicator && lastTabIndicator.x === current.x && lastTabIndicator.w === current.w) return;
    snapTabIndicator(current.bar, current);
    lastTabIndicator = { x: current.x, w: current.w };
  };
  window.addEventListener('resize', settle);
  // load does not bubble, so listen while capturing.
  body.addEventListener('load', settle, true);
  document.fonts?.ready?.then(settle);
}

// On a phone the tabs scroll sideways; keep the selected one in sight.
function showActiveSourceTab(body) {
  const active = body.querySelector('.source-tab[aria-pressed="true"]');
  const bar = active?.parentElement;
  if (!bar || bar.scrollWidth <= bar.clientWidth) return;
  bar.scrollLeft = Math.max(0, active.offsetLeft - (bar.clientWidth - active.offsetWidth) / 2);
}

function renderHoldingsTable() {
  const container = document.getElementById('holdings-table');
  if (!container) return;
  container.innerHTML = holdingsRows(filterHoldings(latestHoldings, holdingsView));
}

document.addEventListener('click', async (event) => {
  const tab = event.target.closest('[data-holdings-tab]');
  if (tab) {
    navigate('holdings', tab.dataset.holdingsTab === 'all' ? '' : tab.dataset.holdingsTab);
    return;
  }
  const type = event.target.closest('[data-holding-type]');
  if (type) {
    holdingsView.type = type.dataset.holdingType;
    type.parentElement.querySelectorAll('button').forEach((item) => item.setAttribute('aria-pressed', String(item === type)));
    document.getElementById('holdings-kpis').innerHTML = holdingsKpis(latestFigures, latestHoldings, holdingsView.type);
    settleHoldingSort();
    document.getElementById('holding-sort').innerHTML = holdingSortOptions();
    renderHoldingsTable();
    return;
  }
  const column = event.target.closest('[data-holding-sort]');
  if (column) {
    const sort = column.dataset.holdingSort;
    Object.assign(holdingsView, { sort, reversed: sort === holdingsView.sort && !holdingsView.reversed });
    document.getElementById('holding-sort').value = sort;
    renderHoldingsTable();
    // The table was redrawn, so keep keyboard focus on the same header.
    document.querySelector(`[data-holding-sort="${sort}"]`)?.focus({ preventScroll: true });
    return;
  }
  const refresh = event.target.closest('[data-broker-refresh]');
  if (!refresh) return;
  refresh.disabled = true;
  try {
    await fetchJson(`/api/brokers/${encodeURIComponent(refresh.dataset.brokerRefresh)}/holdings?refresh=1`);
  } catch (error) {
    toast(error.message);
  }
  pageCache.delete('combined');
  if (currentRoute === 'holdings') renderPage('holdings');
});
document.addEventListener('input', (event) => {
  if (event.target.id === 'holding-search') {
    holdingsView.query = event.target.value;
    renderHoldingsTable();
  }
});
document.addEventListener('change', (event) => {
  if (event.target.id === 'holding-sort') {
    Object.assign(holdingsView, { sort: event.target.value, reversed: false });
    renderHoldingsTable();
  }
});
document.addEventListener('ca:holdings', () => {
  pageCache.delete('combined');
  if (currentRoute === 'holdings') renderPage('holdings');
});

function holdingsCsvRows(holdings) {
  return [
    ['Holding', 'Code', 'Asset type', 'Broker', 'Units', 'Price (INR)', 'Value (INR)', 'Invested (INR)', 'P&L (INR)', 'P&L (%)', 'XIRR (%)', 'Share (%)', '1-day change (INR)', 'Value (USD)'],
    ...holdings.map((item) => [item.name, item.code, assetTypeLabel(item.asset_type), item.broker, item.units, item.unit_price_inr,
      item.current_value_inr, item.invested_inr, item.pnl_inr, item.pnl_pct, item.fund_return?.xirr, item.share_of_portfolio_pct, item.one_day_change_inr, item.current_value_usd]),
  ];
}

// Every row of the selected source, whatever the filters show.
document.getElementById('holdings-csv').addEventListener('click', () => {
  const source = currentSub && currentSub !== 'all' ? `-${currentSub.replace(/[^a-z0-9-]/gi, '')}` : '';
  downloadCsv(`ca-mode-holdings${source}-${new Date().toISOString().slice(0, 10)}.csv`, holdingsCsvRows(latestHoldings));
});

/* ── Returns & tax ──────────────────────────────────────────────────── */
// Mutual fund returns from GET /api/returns; every figure is computed on the server.
const RETURNS_NOTE = 'Figures are information, not advice or a recommendation to buy or sell.';
let returnsBenchmark = 'nifty50'; // The portfolio's benchmark; each fund is compared with its category's own.

function returnCell(item) {
  const figure = returnFigure(item);
  // An excluded fund's reason is already under its name.
  const note = figure.note && figure.note !== item.reason ? figure.note : '';
  return `${escHtml(figure.short)}${figure.label ? `<small class="stat-sub">${escHtml(figure.label)}</small>` : ''}${note ? `<small class="stat-sub">${escHtml(note)}</small>` : ''}`;
}

// A fund's benchmark: its return on the same cash flows and the rupee difference, or why it is not compared.
function benchmarkCell(item) {
  const b = item.benchmark || {};
  const figure = benchmarkFigure(b);
  const difference = b.status === 'ok' ? benchmarkDifference(b.differenceInr, b.label) : '';
  const sub = [figure.label, difference || figure.note].filter(Boolean);
  // An excluded fund's reason is already under its name.
  if (b.status === 'excluded') sub.length = 0;
  return `${escHtml(figure.short)}${sub.map((line) => `<small class="stat-sub">${escHtml(line)}</small>`).join('')}`;
}

function benchmarkPanel(data) {
  const p = data.portfolio;
  const b = p.benchmark || {};
  const info = data.benchmark || {};
  const chips = (info.options || []).map((option) =>
    `<button type="button" class="filter-chip" data-returns-benchmark="${escHtml(option.id)}" aria-pressed="${option.id === info.id}">${escHtml(option.label)}</button>`).join('');
  const own = returnFigure(p);
  const theirs = benchmarkFigure(b);
  const difference = b.status === 'ok' ? benchmarkDifference(b.differenceInr, b.label) : '';
  return pageSection('Compared with a benchmark', `
    <div class="filter-chips benchmark-chips" role="group" aria-label="Benchmark">${chips}</div>
    <div class="kpi-strip kpi-strip-3">
      ${kpiCard('Your mutual funds', own.short, own.label || own.note)}
      ${kpiCard(info.label || 'Benchmark', theirs.short, b.status === 'ok' ? benchmarkNavNote({ label: info.label, navDate: b.navDate }) : theirs.note)}
      ${b.status === 'ok'
    ? kpiCard('Difference', signedMoney(b.differenceInr), `${difference}: your value minus the same cash flows in the benchmark`, toneOf(b.differenceInr))
    : kpiCard('Difference', 'Not compared', theirs.note)}
    </div>
    <p class="page-muted">Benchmark fund: ${escHtml(info.schemeName || '')}${info.navDate ? `, latest NAV ${escHtml(formatDate(info.navDate))}` : ''}. ${escHtml(info.note || '')} Each fund below is compared with the index for its category.</p>`);
}

function returnsSchemeRow(item) {
  const status = returnStatus(item.status);
  const chip = status.label ? ` <span class="status-pill ${status.tone}" title="${escHtml(item.reason || '')}">${escHtml(status.label)}</span>` : '';
  const reason = item.reason ? `<small class="stat-sub">${escHtml(item.reason)}</small>` : '';
  return `<tr>
    <td>${escHtml(item.name)}${chip}${reason}</td>
    <td data-label="Return">${returnCell(item)}</td>
    <td data-label="vs benchmark">${benchmarkCell(item)}</td>
    <td data-label="Current value">${money(item.currentValue)}<small class="stat-sub">${escHtml(navNote(item))}</small></td>
    <td data-label="Invested">${money(item.invested)}</td>
    <td data-label="Unrealised">${money(item.unrealisedGain)}</td>
    <td data-label="Realised">${money(item.realisedGain)}</td>
  </tr>`;
}

function returnsTabs(active) {
  return `<div class="returns-tabs" role="tablist" aria-label="Returns and tax">${[['returns', 'Returns'], ['tax', 'Tax']].map(([id, label]) =>
    `<button type="button" class="returns-tab" role="tab" data-returns-tab="${id}" aria-selected="${id === active}" aria-pressed="${id === active}">${label}</button>`).join('')}</div>`;
}

async function renderReturns() {
  if (parseHash().sub === 'tax') return renderTax();
  const isCurrent = startRender('returns');
  const body = document.getElementById('returns-body');
  const asOf = document.getElementById('returns-asof');
  asOf.textContent = 'Returns on your mutual funds from the transactions in a detailed CAS.';
  setHtml(body, loadingBlock());
  let data;
  try {
    data = await fetchJson(`/api/returns?benchmark=${encodeURIComponent(returnsBenchmark)}`); // Not cached: a new upload changes it.
  } catch (error) {
    if (isCurrent()) setHtml(body, errorBlock(error));
    return;
  }
  if (!isCurrent()) return;
  if (!data.available) {
    setHtml(body, notice('No detailed CAS yet', data.hint || 'Upload a detailed CAS from CAMS or KFintech.',
      '<a class="rail-button inline-button" href="#/holdings">Upload a CAS</a>'));
    return;
  }
  const p = data.portfolio;
  const coverage = data.coverage || {};
  const period = data.statementPeriod || {};
  asOf.textContent = `Mutual funds from your CAS covering ${formatDate(period.from)} to ${formatDate(period.to)}; latest NAV ${formatDate(data.navDate)}.`;
  const headline = returnFigure(p);
  const unknown = Number(coverage.valueUnknown) || 0;
  const coverageText = Number.isFinite(coverage.pct) ? `${coverage.pct.toFixed(2)}% of fund value included`
    : unknown ? `Coverage not known: ${unknown} fund${unknown === 1 ? ' has' : 's have'} no NAV` : 'Coverage not known';
  const excluded = (coverage.excluded || []).map((item) =>
    `<li><strong>${escHtml(item.name)}</strong>: ${escHtml(item.reason || returnStatus(item.status).label)}</li>`).join('');
  setHtml(body, `
    ${returnsTabs('returns')}
    <div class="kpi-strip kpi-strip-5">
      ${kpiCard('Mutual fund return', headline.short, [headline.label, headline.note || coverageText].filter(Boolean).join(' · '))}
      ${kpiCard('Current value', money(p.includedValue), `${money(p.totalValue)} across ${unknown ? 'funds with a known value' : 'all funds'}`)}
      ${kpiCard('Invested (units still held)', money(p.invested), 'Cost of the units you hold')}
      ${kpiCard('Unrealised gain', money(p.unrealisedGain), '', toneOf(p.unrealisedGain))}
      ${kpiCard('Realised gain', money(p.realisedGain), 'On units already redeemed', toneOf(p.realisedGain))}
    </div>
    ${data.benchmark ? benchmarkPanel(data) : ''}
    ${excluded ? pageSection('Left out of the totals', `<p class="page-muted">${escHtml(coverageText)}.</p><ul class="note-list">${excluded}</ul>`) : ''}
    ${pageSection('By fund', tableSurface(`<table class="data-table card-table"><thead><tr>
      <th>Fund</th><th>Return</th><th>vs benchmark</th><th>Current value</th><th>Invested</th><th>Unrealised</th><th>Realised</th>
    </tr></thead><tbody>${data.schemes.map(returnsSchemeRow).join('')}</tbody></table>`))}
    <p class="page-muted">Current values use the latest NAV published by AMFI, or the statement's own NAV when that is newer. Funds held before the statement starts, or whose units do not add up, are left out of the totals. ${escHtml(RETURNS_NOTE)}</p>`);
}

/* ── Tax (Returns & tax, second tab) ───────────────────────────────── */
// Capital gains and an estimated tax from GET /api/tax; every figure is computed on the server.
let taxFy = null; // The financial year shown; null is the current one.

function taxNotes(notes) {
  return notes?.length ? `<ul class="note-list">${notes.map((note) => `<li>${escHtml(note)}</li>`).join('')}</ul>` : '';
}

function navSourceNote(item) {
  return `${navNote(item)}${item.navStale ? ' (old)' : ''}`;
}

function exemptionPanel(exemption) {
  const share = exemptionShare(exemption);
  if (share.usedPct === null) return '';
  return pageSection('Equity long-term exemption', `
    <p class="stat-sub">${escHtml(share.text)}</p>
    <span class="progress-bar exemption-meter" role="meter" aria-label="Exemption used" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${share.usedPct}"><span style="width:${share.usedPct}%"></span></span>
    <p class="page-muted">${escHtml(exemption.note || '')}</p>`);
}

function taxRowsTable(rows) {
  if (!rows.length) return '<p class="page-muted">No mutual fund units were redeemed in this financial year.</p>';
  return tableSurface(`<table class="data-table card-table"><thead><tr>
    <th>Class</th><th>Term</th><th>Rule</th><th>Section</th><th>Rate</th><th>Gains</th><th>Losses</th><th>Net</th>
  </tr></thead><tbody>${rows.map((row) => `<tr>
    <td>${escHtml(taxClassLabel(row.taxClass))}</td>
    <td data-label="Term">${escHtml(termLabel(row.term))}</td>
    <td data-label="Rule"><code>${escHtml(row.ruleId)}</code></td>
    <td data-label="Section">${escHtml(row.section || '—')}</td>
    <td data-label="Rate">${escHtml(taxRate(row.rate))}</td>
    <td data-label="Gains">${money(row.gains)}</td>
    <td data-label="Losses">${money(row.losses)}</td>
    <td data-label="Net">${money(row.net)}</td>
  </tr>`).join('')}</tbody></table>`);
}

function setOffBlock(position) {
  const lines = (position.setOff || []).map((step) =>
    `<li>${escHtml(termLabel(step.loss))} loss of ${money(step.amount)} set off against ${escHtml(termLabel(step.term).toLowerCase())} gains under <code>${escHtml(step.against)}</code></li>`);
  const carry = position.carryForward;
  if (carry) {
    lines.push(`<li>Losses left: ${money(carry.short)} short-term, ${money(carry.long)} long-term. ${escHtml(carry.note)}</li>`);
  }
  return lines.length ? pageSection('Losses', `<ul class="note-list">${lines.join('')}</ul>`) : '';
}

function leftOutBlock(position) {
  const items = [
    ...((position.unclassified?.schemes) || []).map((item) => `<li><strong>${escHtml(item.name)}</strong>: ${escHtml(item.reason)}</li>`),
    ...(position.excluded || []).map((item) => `<li><strong>${escHtml(item.name)}</strong>: ${escHtml(item.reason || returnStatus(item.status).label)}</li>`),
  ];
  if (!items.length) return '';
  const gain = position.unclassified ? `<p class="page-muted">Gains with no tax estimate: ${money(position.unclassified.gain)}.</p>` : '';
  return pageSection('Not in the estimate', `${gain}<ul class="note-list">${items.join('')}</ul>`);
}

// One group of planning options: a subheading, then each fund as a card on the surface.
function planningCard(title, items, row, empty) {
  const body = items.length ? `<ul class="note-list planning-list">${items.map((item) => `<li>${row(item)}</li>`).join('')}</ul>`
    : `<p class="page-muted">${escHtml(empty)}</p>`;
  return `<div class="planning-group"><h3 class="planning-title">${escHtml(title)}</h3>${body}</div>`;
}

function planningBlock(planning) {
  if (!planning) return '';
  const fund = (item) => `<strong>${escHtml(item.name)}</strong>`;
  const nav = (item) => `<small class="stat-sub">${escHtml(navSourceNote(item))}</small>`;
  const cards = [
    planningCard('Gains within the exemption', planning.gainHarvest, (item) =>
      `${fund(item)}: ${item.units} units, about ${money(item.value)}, long-term gain ${money(item.gain)}, tax ${money(item.tax)}${nav(item)}`,
    `No long-term equity gain fits in the ${money(planning.exemptionLeft)} left.`),
    planningCard('Units with a loss', planning.lossHarvest, (item) =>
      `${fund(item)}: ${item.units} units, about ${money(item.value)}, loss ${money(item.loss)}; could offset ${money(item.couldOffset)} of this year's gains${nav(item)}`,
    'No fund would realise a loss in FIFO order.'),
    planningCard('Turning long-term in 90 days', planning.turningLongTerm, (item) =>
      `${fund(item)}: ${item.units} units (after ${item.unitsBefore} older units) turn long-term on ${escHtml(formatDate(item.longTermOn))}; gain ${money(item.gain)}. `
      + (Number.isFinite(item.extraTax) ? `Redeeming now: ${money(item.taxNow)} tax, after that date ${money(item.taxAfter)} (${money(item.extraTax)} more now).` : `Tax after that date ${money(item.taxAfter)}.`)
      + `${item.extraTaxNote ? ` ${escHtml(item.extraTaxNote)}` : ''}${nav(item)}`,
    'No lot with a gain turns long-term in the next 90 days.'),
  ];
  if (planning.elssLocked.length) {
    cards.push(planningCard('ELSS units still locked', planning.elssLocked, (item) =>
      `${fund(item)}: ${item.units} units, free from ${escHtml(formatDate(item.unlocksOn))}`, ''));
  }
  if (planning.left.length) {
    cards.push(planningCard('Funds without planning figures', planning.left, (item) => `${fund(item)}: ${escHtml(item.reason)}`, ''));
  }
  return `${pageSection('Before 31 March', cards.join(''))}${pageSection('About these options', taxNotes(planning.notes))}`;
}

async function renderTax() {
  const isCurrent = startRender('returns');
  const body = document.getElementById('returns-body');
  const asOf = document.getElementById('returns-asof');
  asOf.textContent = 'Capital gains on your mutual funds from the transactions in a detailed CAS.';
  setHtml(body, loadingBlock());
  let data;
  try {
    data = await fetchJson(`/api/tax${taxFy ? `?fy=${encodeURIComponent(taxFy)}` : ''}`);
  } catch (error) {
    if (isCurrent()) setHtml(body, `${returnsTabs('tax')}${errorBlock(error)}`);
    return;
  }
  if (!isCurrent()) return;
  if (!data.available) {
    setHtml(body, `${returnsTabs('tax')}${notice('No detailed CAS yet', data.hint || 'Upload a detailed CAS from CAMS or KFintech.',
      '<a class="rail-button inline-button" href="#/holdings">Upload a CAS</a>')}`);
    return;
  }
  const position = data.position;
  const period = data.statementPeriod || {};
  asOf.textContent = `${fyLabel(data.fy)} (${formatDate(position.from)} to ${formatDate(position.to)}), ${position.act}. From your CAS covering ${formatDate(period.from)} to ${formatDate(period.to)}; latest NAV ${formatDate(data.navDate)}.`;
  const chips = (data.fys || []).map((fy) =>
    `<button type="button" class="filter-chip" data-tax-fy="${escHtml(fy)}" aria-pressed="${fy === data.fy}">${escHtml(fyLabel(fy))}</button>`).join('');
  const estimate = taxEstimate(position.tax);
  const totals = position.totals || {};
  const slabLine = position.tax.slabPct === null || position.tax.slabPct === undefined
    ? `<p class="page-muted slab-line">No tax slab is set, so slab-taxed gains are shown without tax. <button type="button" class="gate-secondary inline-button" data-open-profile>Add your tax slab</button></p>`
    : `<p class="page-muted slab-line">Slab-taxed gains use your ${position.tax.slabPct}% slab from your profile.</p>`;
  setHtml(body, `
    ${returnsTabs('tax')}
    <div class="filter-chips" role="group" aria-label="Financial year">${chips}</div>
    <div class="kpi-strip">
      ${kpiCard('Realised short-term', money(totals.shortTerm), 'Net of losses, before set-off', toneOf(totals.shortTerm))}
      ${kpiCard('Realised long-term', money(totals.longTerm), 'Net of losses, before set-off', toneOf(totals.longTerm))}
      ${kpiCard('Exemption left', money(position.exemption.left), `Of ${money(position.exemption.limit)} for equity long-term gains`)}
      ${kpiCard('Estimated tax', estimate.short, estimate.note)}
    </div>
    ${slabLine}
    ${exemptionPanel(position.exemption)}
    ${pageSection('Gains by rule', taxRowsTable(position.rows))}
    ${setOffBlock(position)}
    ${leftOutBlock(position)}
    ${planningBlock(data.planning)}
    ${pageSection('About these figures', taxNotes(position.notes))}`);
}

// A new tax slab changes the estimate.
document.addEventListener('ca:profile', () => {
  if (parseHash().route === 'returns' && parseHash().sub === 'tax') renderTax();
});

document.getElementById('returns-body').addEventListener('click', (event) => {
  const tab = event.target.closest('[data-returns-tab]');
  if (tab) {
    location.hash = tab.dataset.returnsTab === 'tax' ? '#/returns/tax' : '#/returns';
    return;
  }
  const year = event.target.closest('[data-tax-fy]');
  if (year) {
    taxFy = year.dataset.taxFy;
    renderTax();
  }
});

document.getElementById('returns-body').addEventListener('click', (event) => {
  const chip = event.target.closest('[data-returns-benchmark]');
  if (!chip || chip.dataset.returnsBenchmark === returnsBenchmark) return;
  returnsBenchmark = chip.dataset.returnsBenchmark;
  renderReturns();
});

/* ── Calculators ───────────────────────────────────────────────────── */
const CALCULATORS = {
  sip: {
    title: 'SIP calculator',
    fields: [
      ['amount', 'Monthly investment (₹)', 10000, 100, 10000000, 500],
      ['rate', 'Expected return (% a year)', 12, 0, 30, 0.5],
      ['years', 'Years', 10, 1, 50, 1],
    ],
    compute({ amount, rate, years }) {
      const months = years * 12;
      const value = sipValue(amount, rate, months);
      const invested = amount * months;
      return {
        results: [['Estimated value', moneyShort(value), money(value)], ['You invest', moneyShort(invested), money(invested)], ['Estimated gains', moneyShort(value - invested), percent(invested ? (value - invested) / invested * 100 : NaN, { signed: true })]],
        series: yearly(years, (y) => amount * 12 * y, (y) => sipValue(amount, rate, 12 * y)),
        prompt: `I plan a SIP of ${money(amount)} a month for ${years} years and assume ${rate}% a year. My calculator estimates ${money(value)}. Is that return assumption realistic for Indian equity or debt funds, and what risks should I keep in mind?`,
      };
    },
  },
  lumpsum: {
    title: 'Lumpsum calculator',
    fields: [
      ['amount', 'Amount invested (₹)', 100000, 1000, 1000000000, 1000],
      ['rate', 'Expected return (% a year)', 12, 0, 30, 0.5],
      ['years', 'Years', 10, 1, 50, 1],
    ],
    compute({ amount, rate, years }) {
      const value = grow(amount, rate, years * 12);
      return {
        results: [['Estimated value', moneyShort(value), money(value)], ['You invest', moneyShort(amount), money(amount)], ['Estimated gains', moneyShort(value - amount), percent((value - amount) / amount * 100, { signed: true })]],
        series: yearly(years, () => amount, (y) => grow(amount, rate, 12 * y)),
        prompt: `If I invest a lumpsum of ${money(amount)} for ${years} years at an assumed ${rate}% a year, my calculator estimates ${money(value)}. Should I invest it at once or spread it out with an STP? Explain the trade-offs.`,
      };
    },
  },
  goal: {
    title: 'Goal planner',
    fields: [
      ['target', "Goal cost in today's money (₹)", 2500000, 1000, 10000000000, 10000],
      ['years', 'Years to the goal', 8, 1, 50, 1],
      ['inflation', 'Inflation (% a year)', 6, 0, 15, 0.5],
      ['saved', 'Already saved for it (₹)', 0, 0, 10000000000, 10000],
      ['rate', 'Expected return (% a year)', 11, 0, 30, 0.5],
    ],
    compute({ target, years, inflation, saved, rate }) {
      const months = years * 12;
      const future = target * (1 + inflation / 100) ** years;
      const monthly = monthlyNeeded(future, saved, rate, months);
      return {
        results: [['Monthly SIP needed', moneyShort(monthly), `For ${years} years at ${rate}% a year`], ['Goal cost then', moneyShort(future), `${inflation}% inflation for ${years} years`], ['Savings grow to', moneyShort(grow(saved, rate, months)), money(grow(saved, rate, months))]],
        series: yearly(years, () => future, (y) => grow(saved, rate, 12 * y) + sipValue(monthly, rate, 12 * y), ['Goal cost', 'Projected savings']),
        prompt: `I want to reach a goal costing ${money(target)} today in ${years} years. With ${inflation}% inflation it will cost about ${money(future)}. I have ${money(saved)} saved and my calculator says I need a SIP of ${money(monthly)} a month at ${rate}% a year. How should I think about asset allocation for this goal as it gets closer?`,
        // Saved as the user's own assumption; the Goals page then shows no growth and scenarios around it.
        goal: { currency: 'INR', targetAmount: Math.round(future), targetDate: yearsFromToday(years), savedAmount: Math.round(saved), monthlyContribution: Math.ceil(monthly / 100) * 100, assumedReturnPct: rate },
      };
    },
  },
  tax: {
    title: `Income tax (${TAX_RULES.label})`,
    fields: [
      ['salary', 'Salary or pension a year (₹)', 1200000, 0, 1000000000, 10000],
      ['other', 'Other income a year (₹)', 0, 0, 1000000000, 10000],
      ['deductions', 'Old-regime deductions: 80C, 80D, HRA, home loan (₹)', 150000, 0, 100000000, 5000],
    ],
    compute(values) {
      const result = incomeTax(values);
      const gross = result.new.gross;
      const rows = [
        ['Gross income', 'gross'], ['Standard deduction', 'standardDeduction', true], ['Other deductions', 'deductions', true],
        ['Taxable income', 'taxable'], ['Tax on slabs', 'slabTax'], ['Rebate (section 87A)', 'rebate', true],
        ['Surcharge', 'surcharge'], [`Health and education cess (${TAX_RULES.cessPct}%)`, 'cess'],
      ].map(([label, key, minus]) => `<tr><td>${label}</td>${['new', 'old'].map((regime) =>
        `<td>${minus && result[regime][key] ? '−' : ''}${money(result[regime][key])}</td>`).join('')}</tr>`).join('');
      const effective = (regime) => percent(gross ? result[regime].total / gross * 100 : 0);
      const better = result[result.better].name;
      return {
        results: [
          ['New regime', moneyShort(result.new.total), `${money(result.new.total)} · ${effective('new')} of income`],
          ['Old regime', moneyShort(result.old.total), `${money(result.old.total)} · ${effective('old')} of income`],
          [result.saving ? `${better} saves` : 'Both regimes', result.saving ? moneyShort(result.saving) : 'Same tax', result.saving ? `${money(result.saving)} a year` : ''],
        ],
        table: `<table class="data-table"><thead><tr><th></th><th>New regime</th><th>Old regime</th></tr></thead><tbody>${rows}
          <tr class="total-row"><td>Total tax</td><td>${money(result.new.total)}</td><td>${money(result.old.total)}</td></tr></tbody></table>`,
        note: `For resident individuals below 60 in ${TAX_RULES.label}. All income is taxed at slab rates here: capital gains, senior-citizen limits and employer NPS contributions are not included. Check your final figure with a tax professional or the income tax portal.`,
        prompt: `My salary is ${money(values.salary)} a year with ${money(values.other)} of other income and ${money(values.deductions)} of old-regime deductions. A calculator estimates ${money(result.new.total)} tax under the new regime and ${money(result.old.total)} under the old regime for ${TAX_RULES.label}. What else should I consider when choosing a regime, and which deductions could I be missing?`,
      };
    },
  },
  emi: {
    title: 'Loan EMI calculator',
    fields: [
      ['principal', 'Loan amount (₹)', 3000000, 10000, 1000000000, 10000],
      ['rate', 'Interest rate (% a year)', 8.5, 0, 30, 0.05],
      ['years', 'Tenure (years)', 20, 1, 40, 1],
    ],
    compute({ principal, rate, years }) {
      const months = years * 12;
      const i = rate / 100 / 12;
      const emi = i ? principal * i * (1 + i) ** months / ((1 + i) ** months - 1) : principal / months;
      const balance = (m) => (i ? principal * (1 + i) ** m - emi * (((1 + i) ** m - 1) / i) : principal - emi * m);
      const total = emi * months;
      return {
        results: [['Monthly EMI', money(emi), `${months} instalments`], ['Total interest', moneyShort(total - principal), percent((total - principal) / principal * 100) + ' of the loan'], ['Total payment', moneyShort(total), money(total)]],
        series: yearly(years, (y) => Math.max(0, balance(12 * y)), (y) => emi * 12 * y, ['Outstanding loan', 'Paid so far']),
        prompt: `I am considering a loan of ${money(principal)} at ${rate}% for ${years} years; the EMI is about ${money(emi)} and total interest about ${money(total - principal)}. How do prepayments or a shorter tenure change the interest I pay, and what should I weigh against investing instead?`,
      };
    },
  },
};

function yearly(years, first, second, names = ['Invested', 'Estimated value']) {
  const step = Math.max(1, Math.ceil(years / 30));
  const points = [];
  for (let y = 0; y <= years; y += step) points.push(y);
  if (points[points.length - 1] !== years) points.push(years);
  return [first, second].map((fn, index) => ({
    name: names[index],
    data: points.map((y) => ({ label: String(new Date().getFullYear() + y), value: Math.round(fn(y)) })),
  }));
}

let activeCalc = 'sip';
const calcValues = {};
let calcTimer = null;

function renderPlanning() {
  if (CALCULATORS[currentSub]) activeCalc = currentSub;
  const calc = CALCULATORS[activeCalc];
  calcValues[activeCalc] ||= Object.fromEntries(calc.fields.map(([id, , value]) => [id, value]));
  document.querySelectorAll('#calc-tabs [data-calc]').forEach((tab) => {
    tab.setAttribute('aria-selected', String(tab.dataset.calc === activeCalc));
    tab.setAttribute('aria-pressed', String(tab.dataset.calc === activeCalc));
  });
  const inputs = calc.fields.map(([id, label, , min, max, step]) => `
    <label class="field calc-field"><span>${escHtml(label)}</span>
      <input type="number" data-calc-input="${id}" value="${calcValues[activeCalc][id]}" min="${min}" max="${max}" step="any" inputmode="decimal" />
      <input type="range" data-calc-input="${id}" value="${calcValues[activeCalc][id]}" min="${min}" max="${Math.min(max, rangeMax(id, max))}" step="${step}" aria-hidden="true" tabindex="-1" />
    </label>`).join('');
  // Inputs on the left, results on the right; they stack when the page is narrow (container query on #calc-body).
  setHtml(document.getElementById('calc-body'), `
    <div class="calc-layout">
      <section class="surface-block calc-inputs-card" aria-labelledby="calc-inputs-title">
        <div class="card-head"><h2 id="calc-inputs-title" class="card-title">${escHtml(calc.title)}</h2></div>
        <div class="calc-inputs">${inputs}</div>
      </section>
      <div class="calc-results" id="calc-output" aria-live="polite"></div>
    </div>`);
  renderCalcOutput();
}

// Sliders cover the usual range; the number box still accepts anything up to ``max``.
function rangeMax(id, max) {
  return { amount: activeCalc === 'sip' ? 200000 : 10000000, principal: 20000000, target: 50000000, saved: 10000000, salary: 5000000, other: 5000000, deductions: 500000 }[id] || max;
}

function renderCalcOutput() {
  const output = document.getElementById('calc-output');
  if (!output) return;
  const calc = CALCULATORS[activeCalc];
  const values = calcValues[activeCalc];
  const valid = calc.fields.every(([id, , , min, max]) => Number.isFinite(values[id]) && values[id] >= min && values[id] <= max);
  if (!valid) {
    setHtml(output, '<p class="page-error">Enter values within the allowed ranges.</p>');
    return;
  }
  const result = calc.compute(values);
  setHtml(output, `
    <div class="kpi-strip kpi-strip-3">${result.results.map(([label, value, note]) => kpiCard(label, value, note)).join('')}</div>
    ${result.series ? pageSection('Year by year', chartHtml({ type: 'line', title: calc.title, unit: '₹', series: result.series },
    { history: true, xTitle: 'Year', yTitle: 'Amount (₹)', height: 300 }), { id: 'calc-year-title' }) : ''}
    ${result.table ? pageSection('How it adds up', tableSurface(result.table), { id: 'calc-table-title' }) : ''}
    ${result.note ? `<p class="page-muted calc-note">${escHtml(result.note)}</p>` : ''}
    <div class="calc-actions">
      <button class="gate-secondary" type="button" data-agent="finance" data-prompt="${escHtml(result.prompt)}">Ask Finance Agent about this</button>
      ${result.goal ? `<button class="rail-button" type="button" data-save-calc-goal>Save as a goal</button>` : ''}
    </div>`);
}

document.getElementById('calc-tabs').addEventListener('click', (event) => {
  const tab = event.target.closest('[data-calc]');
  if (tab) navigate('planning', tab.dataset.calc);
});

document.addEventListener('input', (event) => {
  const input = event.target.closest('[data-calc-input]');
  if (!input) return;
  const id = input.dataset.calcInput;
  calcValues[activeCalc][id] = input.value === '' ? NaN : Number(input.value);
  // Keep the number box and slider in step.
  input.closest('.calc-field').querySelectorAll('[data-calc-input]').forEach((other) => {
    if (other !== input) other.value = input.value;
  });
  clearTimeout(calcTimer);
  calcTimer = setTimeout(renderCalcOutput, 200);
});

document.addEventListener('click', (event) => {
  if (!event.target.closest('[data-save-calc-goal]')) return;
  const result = CALCULATORS.goal.compute(calcValues.goal);
  openGoalDialog({ name: '', ...result.goal });
});

/* ── Markets ────────────────────────────────────────────────────────── */
async function renderMarkets() {
  const isCurrent = startRender('markets');
  if (currentSub === 'funds') {
    // Quick Tools' "Compare Funds" lands on the fund form.
    requestAnimationFrame(() => {
      document.getElementById('mf-category-form').scrollIntoView({ block: 'center' });
      document.getElementById('mf-category').focus({ preventScroll: true });
    });
  }
  const body = document.getElementById('markets-body');
  const access = portfolioAccess();
  if (access !== 'ok') {
    setHtml(body, accessNotice(access));
    return;
  }
  setHtml(body, loadingBlock());
  let data;
  try {
    data = await getPortfolio();
  } catch (error) {
    if (isCurrent()) setHtml(body, errorBlock(error));
    return;
  }
  if (!isCurrent()) return;
  if (!data.available) {
    setHtml(body, noSnapshotNotice());
    return;
  }
  const holdings = data.holdings || [];
  const moved = holdings.filter((item) => Number.isFinite(item.one_day_change_inr) && item.one_day_change_inr !== 0);
  const dayChange = moved.reduce((sum, item) => sum + item.one_day_change_inr, 0);
  const previous = holdings.reduce((sum, item) => sum + (item.current_value_inr || 0), 0) - dayChange;
  const up = moved.filter((item) => item.one_day_change_inr > 0).sort((a, b) => b.one_day_change_inr - a.one_day_change_inr);
  const down = moved.filter((item) => item.one_day_change_inr < 0).sort((a, b) => a.one_day_change_inr - b.one_day_change_inr);
  const flat = holdings.filter((item) => item.one_day_change_inr === 0).length;
  const unreported = holdings.length - moved.length - flat;
  const caps = (data.figures.by_market_cap_direct_stocks || []).map((row) => ({ label: row.market_cap || 'Other', value: row.current_value_inr }));
  document.getElementById('markets-asof').textContent = `Day moves from your snapshot of ${formatCaptured(data.capturedAt)}. Live prices come from INDmoney through Portfolio Analyzer.`;
  setHtml(body, `
    <div class="kpi-strip">
      ${kpiCard('Day change', moved.length ? signedMoney(dayChange) : '—', moved.length ? `${percent(previous ? dayChange / previous * 100 : NaN, { signed: true })} of the day before` : 'No day change reported', toneOf(dayChange))}
      ${kpiCard('Holdings up', String(up.length), up.length ? `Most: ${up[0].name || up[0].code}` : 'None rose', up.length ? 'is-up' : '')}
      ${kpiCard('Holdings down', String(down.length), down.length ? `Most: ${down[0].name || down[0].code}` : 'None fell', down.length ? 'is-down' : '')}
      ${kpiCard('Unchanged', String(flat), [unreported ? `${unreported} not reported` : '', `${holdings.length} holdings`].filter(Boolean).join(' · '))}
    </div>
    <div class="page-columns markets-movers">
      ${pageSection('Top gainers', moverTable(up, 'No holding rose in this snapshot.'))}
      ${pageSection('Top losers', moverTable(down, 'No holding fell in this snapshot.'))}
    </div>
    ${caps.length ? pageSection('Your stocks by market cap', chartHtml({ type: 'donut', title: 'Direct stocks by market cap', unit: '₹', data: caps }, { page: true })) : ''}`);
}

// Up to five movers; on phones each row becomes a card (CSS, .mover-table).
function moverTable(items, emptyText) {
  if (!items.length) return `<p class="page-muted">${escHtml(emptyText)}</p>`;
  const rows = items.slice(0, 5).map((item) => {
    const base = (item.current_value_inr || 0) - item.one_day_change_inr;
    return `<tr><td class="m-name" data-label="Holding">${escHtml(item.name || item.code)}</td><td class="m-value" data-label="Value">${money(item.current_value_inr)}</td><td class="m-change ${toneOf(item.one_day_change_inr)}" data-label="Day change">${signedMoney(item.one_day_change_inr)}<small>${percent(base ? item.one_day_change_inr / base * 100 : NaN, { signed: true })}</small></td></tr>`;
  }).join('');
  return `<div class="table-scroll table-surface"><table class="data-table card-table mover-table"><thead><tr><th>Holding</th><th>Value</th><th>Day change</th></tr></thead><tbody>${rows}</tbody></table></div>`;
}

document.getElementById('stock-chart-form').addEventListener('submit', (event) => {
  event.preventDefault();
  const input = document.getElementById('stock-symbol');
  const symbol = input.value.trim().toUpperCase();
  if (!/^[A-Z0-9&.-]{1,20}$/.test(symbol)) {
    input.setCustomValidity('Use the NSE symbol, for example INFY or HDFCBANK.');
    input.reportValidity();
    return;
  }
  input.setCustomValidity('');
  const days = Number(document.getElementById('stock-days').value);
  runPrompt(`Show a candlestick chart of ${symbol} daily prices for the last ${days} days, with a one-line summary of the move.`, 'portfolio').catch(showError);
});
document.getElementById('stock-symbol').addEventListener('input', (event) => event.target.setCustomValidity(''));

document.getElementById('mf-category-form').addEventListener('submit', (event) => {
  event.preventDefault();
  const category = document.getElementById('mf-category').value;
  runPrompt(`Compare the top ${category} mutual funds in a table: 1, 3 and 5 year returns, expense ratio and risk. Mark any I already hold.`, 'portfolio').catch(showError);
});

/* ── Goals ──────────────────────────────────────────────────────────── */
// Plans (gap, scenarios, status) come from the server with each goal; the page only formats them.
const MAX_GOALS = 10;
const goalDialog = document.getElementById('goal-dialog');
const goalForm = document.getElementById('goal-form');
const goalFields = {
  name: document.getElementById('goal-name'), kind: document.getElementById('goal-kind'),
  currency: document.getElementById('goal-currency'), date: document.getElementById('goal-date'),
  target: document.getElementById('goal-target'), saved: document.getElementById('goal-saved'),
  monthly: document.getElementById('goal-monthly'), rate: document.getElementById('goal-return'),
  notes: document.getElementById('goal-notes'), horizon: document.getElementById('goal-horizon'),
  flexibility: document.getElementById('goal-flex'), liquidityNeed: document.getElementById('goal-liquidity'),
  riskTolerance: document.getElementById('goal-risk'), lossCapacity: document.getElementById('goal-loss'),
  inflation: document.getElementById('goal-inflation'),
};
let editingGoalId = null;
// The type follows the goal's name until the user picks one.
let goalKindChosen = false;
// False while the date field still holds the dialog's pre-filled suggestion for a new goal.
let goalDateChosen = false;
let goalPreviewTimer = null;
let goalPreviewSeq = 0;

function isoDay(date) {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`;
}

function yearsFromToday(years) {
  const date = new Date();
  date.setFullYear(date.getFullYear() + years);
  return isoDay(date);
}

const RISK_NOTE = 'Illustrations under stated assumptions, not advice or promised returns. Market-linked investments can lose value.';

function savedLine(goal) {
  return `<p class="goal-meta">Saved ${escHtml(timeAgo(goal.updatedAt))} by you${goal.migratedFrom ? ' · moved from your earlier goal list (target date set to 31 Dec)' : ''}</p>`;
}

// The Scenarios disclosure: what the plan concludes, every scenario, the ways to close a no-growth gap when the
// goal is on track only if returns hold, and the assumptions behind the figures.
function scenarioDetails(plan, goal) {
  if (!plan || !(plan.scenarios || []).length) return '';
  const cur = plan.currency;
  const rows = plan.scenarios.map((item) => `<tr>
      <td>${escHtml(item.label)}</td>
      <td>${amountShort(item.projectedAmount, cur)}</td>
      <td class="${item.difference >= 0 ? 'is-up' : 'is-down'}">${item.difference >= 0 ? '+' : '−'}${amountShort(Math.abs(item.difference), cur)}</td>
      <td>${item.requiredMonthly == null ? '—' : amount(item.requiredMonthly, cur)}</td>
    </tr>`).join('');
  const notes = [...(plan.assumptions || []), RISK_NOTE];
  const inflation = plan.inflation
    ? `<p class="goal-meta">Target ${amount(plan.inflation.targetInTodayMoney, cur)} in today's money becomes ${amount(plan.inflation.inflatedTarget, cur)} at ${plan.inflation.inflationPct}% a year. Projected amounts are in money of the target date and are compared with that raised target. Total planned contributions: ${amount(plan.totalFutureContributions, cur)}.</p>`
    : `<p class="goal-meta">Projected amounts are in money of the target date; inflation is not taken into account. Total planned contributions: ${amount(plan.totalFutureContributions, cur)}.</p>`;
  const feasibility = plan.feasibility?.summary && plan.feasibility.status !== 'insufficient_data' ? `<p class="goal-advice">${escHtml(plan.feasibility.summary)}</p>` : '';
  // A goal that falls short shows these in its own panel; any other goal with options keeps them here.
  const alternatives = gapOptions(plan) ? '' : alternativesList(plan.alternatives, cur, 'If returns do not hold, ways to close the gap');
  return `${feasibility}${inflation}
    <div class="table-scroll"><table class="data-table compact"><thead><tr><th>Yearly return</th><th>Projected</th><th>vs target</th><th>Needed a month</th></tr></thead><tbody>${rows}</tbody></table></div>
    ${alternatives}
    <ul class="goal-notes">${notes.map((note) => `<li>${escHtml(note)}</li>`).join('')}</ul>
    ${savedLine(goal)}`;
}

function alternativesList(items, currency, title) {
  if (!(items || []).length) return '';
  return `<div class="goal-section"><h4>${escHtml(title)}</h4><ul class="goal-alts">${items.map((item) => {
    const { tag, text } = alternativeLabel(item, currency, formatDate);
    return `<li><span class="basis-tag ${item.basis === 'zero_return' ? 'is-certain' : ''}">${escHtml(tag)}</span> ${escHtml(text)}</li>`;
  }).join('')}</ul></div>`;
}

// "Ways to close the gap", only for a goal that falls short: up to three tiles with the server's figures, the
// other options it gave one line each.
function gapPanel(plan) {
  const gap = gapOptions(plan, monthYear);
  if (!gap) return '';
  const others = gap.others.length ? `<details class="goal-more"><summary>Other ways (${gap.others.length})</summary>
    <ul class="goal-alts">${gap.others.map(({ tag, text }) => `<li><span class="basis-tag ${tag === 'No growth' ? 'is-certain' : ''}">${escHtml(tag)}</span> ${escHtml(text)}</li>`).join('')}</ul></details>` : '';
  return `<section class="goal-gap"><h3 class="goal-gap-title">${escHtml(gap.title)}</h3>
    <ul class="goal-gap-options">${gap.options.map((option) => `<li><strong>${escHtml(option.title)}</strong><span>${escHtml(option.note)}</span></li>`).join('')}</ul>
    ${others}</section>`;
}

const VERDICT_LABELS = { allowed: 'Allowed', caution: 'Caution', unsuitable: 'Unsuitable' };

function suitabilityBlock(suitability) {
  if (!suitability) return '';
  const groups = suitabilityGroups(suitability);
  const chips = Object.entries(groups).filter(([, labels]) => labels.length).map(([verdict, labels]) =>
    `<div class="chip-row"><span class="chip-row-label">${VERDICT_LABELS[verdict]}</span>${labels.map((label) => `<span class="verdict-chip is-${verdict}">${escHtml(label)}</span>`).join('')}</div>`).join('');
  const reasons = suitability.categories.map((item) => `<li><strong>${escHtml(item.label)}</strong> (${VERDICT_LABELS[item.verdict].toLowerCase()}): ${escHtml(item.examples)}<ul>${item.reasons.map((reason) => `<li>${escHtml(reason)}</li>`).join('')}</ul></li>`).join('');
  const info = suitability.enoughInformation ? ''
    : `<p class="goal-meta is-warn">Not enough information: cautious values were assumed for ${escHtml(suitability.assumedLabels.join(', '))}. Add details to see a fuller picture.</p>`;
  return `<div class="goal-section"><h4>Kinds of investment that fit the timeline and risk</h4>${chips}${info}
    <details class="goal-scenarios"><summary>Why</summary><ul class="goal-notes">${reasons}</ul><p class="goal-meta">${escHtml(suitability.note)}</p></details></div>`;
}

/* Fund figures for a goal's suitable categories: fetched on request, every figure with its date and source */
const FUND_COLUMNS = [
  ['expenseRatioPct', 'Expense ratio'], ['return1yPct', '1Y return'], ['return3yPct', '3Y return'],
  ['return5yPct', '5Y return'], ['risk', 'Risk level'], ['benchmark', 'Benchmark'],
];

function fundBlock(goal) {
  return `<div class="goal-section" data-fund-host="${escHtml(goal.id)}"><h4>Funds in the categories that fit</h4>
    <p class="goal-meta">INDmoney's figures for the largest schemes in each suitable category, each with its date. Listed by name, not ranked. Not advice.</p>
    <div><button class="table-action" type="button" data-compare-funds="${escHtml(goal.id)}">Show fund figures</button></div></div>`;
}

function fundFigure(fund, field, label) {
  const metric = fund.metrics[field];
  if (metric) {
    return `<div><dt>${label}</dt><dd>${escHtml(fundMetricValue(field, metric))}<small class="fund-note ${metric.status === 'current' ? '' : 'is-warn'}" title="${escHtml(metric.source)}">${escHtml(fundMetricNote(metric, formatDate))}</small></dd></div>`;
  }
  const gap = fund.missing.find((item) => item.field === field);
  return `<div><dt>${label}</dt><dd>—<small class="fund-note">${escHtml(gap ? `Missing: ${gap.reason}` : 'Missing')}</small></dd></div>`;
}

function fundCategoryBlock(entry) {
  const head = `<h5>${escHtml(entry.label)} <span class="verdict-chip is-${escHtml(entry.verdict)}">${escHtml(VERDICT_LABELS[entry.verdict] || entry.verdict)}</span></h5>`;
  if (!entry.available) return `${head}<p class="goal-meta is-warn">${escHtml(entry.reason || 'No fund data.')}</p>`;
  const items = entry.funds.map((fund) => {
    const navNote = fund.missing.find((item) => item.field === 'navDate');
    return `<li class="fund-item"><strong>${escHtml(fund.name)}</strong><small class="fund-note">INDmoney category: ${escHtml(fund.category || 'not given')}${navNote ? ` · ${escHtml(navNote.reason)}` : ''}</small>
      <dl class="fund-metrics">${FUND_COLUMNS.map(([field, label]) => fundFigure(fund, field, label)).join('')}</dl></li>`;
  }).join('');
  const excluded = entry.excluded.length
    ? `<p class="goal-meta">Left out: ${entry.excluded.map((item) => `${escHtml(item.name)} (${escHtml(item.reason)})`).join('; ')}</p>` : '';
  return `${head}<ul class="fund-list">${items}</ul>${excluded}`;
}

function fundComparisonHtml(data, goalName) {
  const title = '<h4>Funds in the categories that fit</h4>';
  const notCompared = (data.unsuitableCategories || []).length
    ? `<p class="goal-meta">Not compared, because they are unsuitable for this goal: ${escHtml(data.unsuitableCategories.join(', '))}.</p>` : '';
  const footer = `${notCompared}<p class="goal-meta">${escHtml(data.selection || '')} ${escHtml(data.datedBy || '')} Figures older than ${data.staleAfterDays} days are marked old.</p>
    <p class="goal-meta">${escHtml(data.note || '')}</p>`;
  if (!data.available) {
    const reasons = (data.categories || []).map(fundCategoryBlock).join('');
    return `${title}<p class="goal-meta is-warn">${escHtml(data.reason || 'No fund data.')}</p>${reasons}${notCompared}`;
  }
  const ask = `Show the INDmoney fund figures for my goal "${goalName}" with their dates and what is missing. Do not rank them.`;
  return `${title}${data.categories.map(fundCategoryBlock).join('')}${footer}
    <div><button class="table-action" type="button" data-agent="portfolio" data-prompt="${escHtml(ask)}">Ask AI about these figures</button></div>`;
}

document.addEventListener('click', async (event) => {
  const button = event.target.closest('[data-compare-funds]');
  if (!button) return;
  const host = button.closest('[data-fund-host]');
  const goalName = host.closest('.goal-card')?.querySelector('.goal-name')?.textContent || '';
  host.innerHTML = loadingBlock();
  try {
    const data = await fetchJson(`/api/goals/${encodeURIComponent(button.dataset.compareFunds)}/funds`);
    host.innerHTML = fundComparisonHtml(data, goalName);
  } catch (error) {
    host.innerHTML = `<h4>Funds in the categories that fit</h4>${errorBlock(error)}`;
  }
});

function followUpsBlock(goal) {
  const items = goal.followUps || [];
  if (!items.length) return '';
  return `<div class="goal-section"><h4>Still to answer</h4><ul class="goal-notes">${items.map((item) => `<li>${escHtml(item.question)}${item.required ? ' <em>(needed)</em>' : ''}</li>`).join('')}</ul>
    <button class="table-action" type="button" data-edit-goal="${escHtml(goal.id)}">Add details</button></div>`;
}

function mappingBlock(goal) {
  const mapping = goal.mapping;
  if (!mapping || !mapping.available || !(mapping.holdings.length || mapping.missing.length)) return '';
  const rows = mapping.holdings.map((item) => `<li>${escHtml(item.name)} · ${item.pct}% = ${amount(item.valueInr, 'INR')}
    <span class="verdict-chip is-${item.review.verdict}" title="${escHtml(item.review.reason)}">${escHtml(item.review.verdict.replace('_', ' '))}</span></li>`).join('');
  const missing = mapping.missing.map((item) => `<li>${escHtml(item.name)} · ${item.pct}%: value unknown. ${escHtml(item.reason)}</li>`).join('');
  const notes = [];
  if (mapping.concentration?.warning) notes.push(`${mapping.concentration.name} is ${mapping.concentration.sharePct}% of what is assigned to this goal.`);
  if (mapping.overlap?.status === 'not_assessable') notes.push(`Overlap between holdings: ${mapping.overlap.reason}`);
  return `<div class="goal-section"><h4>Assigned holdings (snapshot ${escHtml(formatDate(mapping.snapshotDate))}${mapping.stale ? ', old' : ''})</h4>
    <ul class="goal-notes">${rows}${missing}</ul>${notes.map((note) => `<p class="goal-meta">${escHtml(note)}</p>`).join('')}</div>`;
}

// A total: the first currency as the figure and any others in the note, never added together.
function totalKpi(label, totals, note) {
  const [first, ...rest] = totals;
  if (!first) return kpiCard(label, '—', note);
  return kpiCard(label, amountShort(first[1], first[0]), rest.length ? `+ ${formatTotals(rest)}, kept separate` : note);
}

function goalStats(goals) {
  const active = goals.filter((goal) => !isDraft(goal));
  const onTrack = active.filter(goalIsOnTrack).length;
  const drafts = goals.length - active.length;
  return `<div class="kpi-strip goal-kpis">
    ${kpiCard('On track', `${onTrack} of ${active.length}`, drafts ? `${drafts} draft${drafts === 1 ? '' : 's'} not counted` : 'Each under its own assumption', active.length && onTrack === active.length ? 'is-up' : '')}
    ${totalKpi('Total targets', totalsByCurrency(goals.map((goal) => ({ currency: goal.currency, target: headlineTarget(goal).amount })), 'target'), 'Needed by each goal\'s date')}
    ${totalKpi('Saved so far', totalsByCurrency(goals, 'savedAmount'), 'Amounts you entered')}
    ${totalKpi('Saving each month', totalsByCurrency(goals, 'monthlyContribution'), 'Planned, across goals')}
  </div>`;
}

async function renderGoals() {
  const isCurrent = startRender('goals');
  const body = document.getElementById('goals-body');
  body.innerHTML = loadingBlock();
  let data;
  try {
    data = await getGoalsData();
  } catch (error) {
    if (isCurrent()) body.innerHTML = errorBlock(error) + '<button class="gate-secondary inline-button" type="button" data-retry-goals>Try again</button>';
    return;
  }
  if (!isCurrent()) return;
  const goals = data.goals || [];
  document.getElementById('add-goal').hidden = goals.length >= MAX_GOALS;
  renderSavedContext(goals);
  renderGoalInvestments(goals, isCurrent);
  if (!goals.length) {
    body.innerHTML = notice('No goals yet', 'Add what you are saving for, such as a home, your child\'s education or retirement, to see how far your planned contributions get you by the date you choose.',
      '<button class="rail-button inline-button" type="button" data-add-goal>Add your first goal</button>');
    return;
  }
  const fundNote = data.fundData && !data.fundData.available ? `<p class="goal-meta">No fund shortlist: ${escHtml(data.fundData.reason)}</p>` : '';
  const summary = data.portfolio?.available && (data.portfolio.underfunded || []).length
    ? `<p class="goal-callout">Short of target after assigned holdings: ${escHtml(data.portfolio.underfunded.join(', '))}.</p>` : '';
  body.innerHTML = `${goalStats(goals)}${summary}
    <div class="goal-list">${goals.map(goalCard).join('')}</div>
    ${fundNote}
    ${promptChips([['Review my goals', 'Review my goals: which are on track, which need more, and which kinds of investment fit each goal\'s timeline and risk?', goalAgent()]])}`;
}

// The share of the target counted so far as a ring; unknown progress shows a dash, never 0%.
const RING_CIRCUMFERENCE = 2 * Math.PI * 30;

function goalRing(progressPct, toneClass) {
  const known = Number.isFinite(progressPct);
  const pct = known ? Math.min(100, Math.max(0, progressPct)) : 0;
  const label = known ? `${Math.floor(pct)}%` : '—';
  const fill = pct > 0
    ? `<circle class="goal-ring-fill" cx="36" cy="36" r="30" stroke-dasharray="${(RING_CIRCUMFERENCE * pct / 100).toFixed(1)} ${RING_CIRCUMFERENCE.toFixed(1)}" transform="rotate(-90 36 36)"/>` : '';
  return `<svg class="goal-ring ${toneClass}" viewBox="0 0 72 72" role="img" aria-label="${known ? `${label} of the target counted so far` : 'Progress unknown'}">
    <circle class="goal-ring-track" cx="36" cy="36" r="30"/>${fill}<text x="36" y="41" text-anchor="middle">${label}</text></svg>`;
}

function goalFigures(goal, plan) {
  const cur = goal.currency;
  const sum = (value) => (cur && value != null && Number.isFinite(Number(value)) ? amount(Number(value), cur) : '—');
  const linked = goal.mapping?.counted && plan.mappedAmount
    ? `<small>${amountShort(goal.savedAmount, cur)} saved + ${amountShort(plan.mappedAmount, cur)} from ${goal.mapping.holdings.length} holding${goal.mapping.holdings.length === 1 ? '' : 's'}</small>` : '';
  return `<dl class="goal-figures">
    <div><dt>Saved and linked</dt><dd>${sum(plan.startingAmount ?? goal.savedAmount)}${linked}</dd></div>
    <div><dt>Each month</dt><dd>${sum(goal.monthlyContribution)}</dd></div>
    <div><dt>Assumed return</dt><dd>${goal.assumedReturnPct == null ? 'None' : `${escHtml(goal.assumedReturnPct)}%`}${goal.assumedReturnPct == null ? '' : '<small>a year</small>'}</dd></div>
  </dl>`;
}

function goalCard(goal) {
  const plan = goal.plan || {};
  const cur = goal.currency;
  const draft = isDraft(goal);
  const tone = draft ? 'is-draft' : GOAL_TONE_CLASSES[goalTone(plan)];
  const label = draft ? 'Draft' : goalStatus(plan)[0];
  const headline = headlineTarget(goal);
  const target = headline.amount != null && goal.targetDate
    ? `${amountShort(headline.amount, cur)} by ${escHtml(formatDate(goal.targetDate))}${goal.targetDateFrom === 'horizon' && goal.horizonYears ? ` (set as ${goal.horizonYears} years)` : ''}${cur !== 'INR' ? ` · ${escHtml(cur)}` : ''}`
    : 'Target not set yet';
  // A plan missing details already says so in the verdict, which is its first warning.
  const warnings = (plan.warnings || []).slice(plan.status === 'insufficient_data' ? 1 : 0);
  const scenarios = scenarioDetails(plan, goal);
  const panels = [
    ['scenarios', 'Scenarios', scenarios],
    ['suitability', 'Suitable investment types', suitabilityBlock(goal.suitability)],
    ['funds', 'Fund figures', fundBlock(goal)],
    ['holdings', 'Assigned holdings', mappingBlock(goal)],
    ['follow-ups', `Still to answer (${(goal.followUps || []).length})`, followUpsBlock(goal)],
  ].filter(([, , html]) => html);
  const id = (key) => `goal-${escHtml(goal.id)}-${key}`;
  const ask = `Explain the plan for my goal "${goal.name}": is it feasible, what are my options, and which kinds of investment suit its timeline and risk?`;
  return `<article class="goal-card ${tone}${draft ? ' is-draft' : ''}" aria-labelledby="${id('name')}">
    <div class="goal-main">
      ${goalRing(plan.progressPct, tone)}
      <div class="goal-head">
        <div class="goal-title-row"><h2 id="${id('name')}" class="goal-name">${escHtml(goal.name)}</h2><span class="tone-pill ${tone}">${escHtml(label)}</span></div>
        <p class="goal-target">${target}</p>
        ${headline.todayMoney != null ? `<p class="goal-meta">${amountShort(headline.todayMoney, cur)} in today's money, raised by ${escHtml(headline.inflationPct)}% a year of inflation</p>` : ''}
        <p class="goal-verdict">${escHtml(goalVerdict(plan, formatDate))}</p>
        ${goal.notes ? `<p class="goal-meta goal-note">${escHtml(goal.notes)}</p>` : ''}
        ${scenarios ? '' : savedLine(goal)}
      </div>
      ${goalFigures(goal, plan)}
    </div>
    ${warnings.length ? `<ul class="goal-checks">${warnings.map((warning) => `<li>${escHtml(warning)}</li>`).join('')}</ul>` : ''}
    ${gapPanel(plan)}
    <div class="goal-foot">
      ${panels.map(([key, text]) => `<button class="goal-toggle" type="button" aria-expanded="false" aria-controls="${id(key)}" data-goal-panel>${escHtml(text)}<svg class="icon" aria-hidden="true"><use href="/icons.svg?v=4#ph-caret-down"></use></svg></button>`).join('')}
      <span class="goal-foot-gap" aria-hidden="true"></span>
      <button class="goal-action" type="button" data-edit-goal="${escHtml(goal.id)}">Edit</button>
      <button class="goal-action is-danger" type="button" data-delete-goal="${escHtml(goal.id)}">Delete</button>
      <button class="goal-ask" type="button" data-agent="${goalAgent()}" data-prompt="${escHtml(ask)}">Ask about this goal</button>
    </div>
    ${panels.map(([key, text, html]) => `<div class="goal-panel" id="${id(key)}" role="region" aria-label="${escHtml(text)}" hidden>${html}</div>`).join('')}
  </article>`;
}

// One footer disclosure open at a time in a card.
document.addEventListener('click', (event) => {
  const toggle = event.target.closest('[data-goal-panel]');
  if (!toggle) return;
  const open = toggle.getAttribute('aria-expanded') !== 'true';
  toggle.closest('.goal-card').querySelectorAll('[data-goal-panel]').forEach((button) => {
    const show = open && button === toggle;
    button.setAttribute('aria-expanded', String(show));
    const target = document.getElementById(button.getAttribute('aria-controls'));
    if (target) target.hidden = !show;
  });
});

/* Your investments and goals */
async function renderGoalInvestments(goals, isCurrent) {
  const host = document.getElementById('goal-investments-body');
  if (!goals.length) { host.innerHTML = ''; return; }
  host.innerHTML = loadingBlock();
  let data;
  try {
    data = await getAllocations();
  } catch (error) {
    if (isCurrent()) host.innerHTML = errorBlock(error);
    return;
  }
  if (!isCurrent()) return;
  if (!data.available) {
    host.innerHTML = notice('Your investments and goals', data.reason || 'Holdings are not available.');
    return;
  }
  const rows = data.holdings.map((item) => {
    const chips = item.goals.map((goal) => `<span class="verdict-chip">${escHtml(goal.goalName)} ${goal.pct}%</span>`).join(' ');
    const general = item.generalWealthPct ? `<span class="verdict-chip">General ${item.generalWealthPct}%</span>` : '';
    return `<tr>
      <td>${escHtml(item.name)}<br><small class="goal-meta">${escHtml(assetTypeLabel(item.assetType))}${item.broker ? ` · ${escHtml(item.broker)}` : ''}</small></td>
      <td data-label="Value">${amount(item.currentValueInr, 'INR')}</td>
      <td class="alloc-goals" data-label="Assigned to">${chips || '<span class="goal-meta">None</span>'} ${general}</td>
      <td data-label="Unassigned">${item.unassignedPct}%</td>
      <td class="alloc-action"><button class="table-action" type="button" data-assign-holding="${escHtml(item.key)}" aria-label="Assign ${escHtml(item.name)}">Assign</button></td>
    </tr>`;
  }).join('');
  const missing = data.missing.length
    ? `<p class="goal-meta is-warn">Assigned but not in the latest snapshot (value unknown, not counted): ${data.missing.map((item) => escHtml(item.name)).join(', ')}.</p>` : '';
  const unassigned = data.holdings.filter((item) => item.unassignedPct > 0);
  host.innerHTML = pageSection('Your investments and goals', `
    <p class="goal-meta">Assign what you already hold to a goal. Only INR holdings count toward an INR goal, and a holding is never counted twice. This is bookkeeping: nothing is bought or sold. Snapshot ${escHtml(formatDate(data.asOfDate))}${data.stale ? ' (old)' : ''}.</p>
    ${tableSurface(`<table class="data-table alloc-table"><thead><tr><th>Holding</th><th>Value</th><th>Assigned to</th><th>Unassigned</th><th></th></tr></thead><tbody>${rows}</tbody></table>`)}
    <p class="goal-meta">${unassigned.length} of ${data.holdings.length} holdings have some of their value unassigned.</p>${missing}`, { id: 'goal-investments-title', className: 'goal-alloc' });
}

/* Goal editor */
function numberOrNull(input) {
  return input.value.trim() === '' ? null : Number(input.value);
}

function textOrNull(input) {
  return input.value || null;
}

function whenMode() {
  return goalForm.querySelector('input[name="goal-when"]:checked').value;
}

// The date field or the years field is shown, never both; only the shown one is required.
function applyWhenMode() {
  const horizon = whenMode() === 'horizon';
  goalFields.date.hidden = horizon;
  goalFields.horizon.hidden = !horizon;
  goalFields.date.required = !horizon;
  goalFields.horizon.required = horizon;
}

function readGoalForm(status = 'active') {
  const horizon = whenMode() === 'horizon';
  const target = numberOrNull(goalFields.target);
  const years = numberOrNull(goalFields.horizon);
  return {
    name: goalFields.name.value.trim(),
    kind: goalFields.kind.value,
    status,
    currency: goalFields.currency.value,
    // A draft keeps no date the user did not set; an active goal saves the date shown, which the form requires.
    targetDate: horizon || (status === 'draft' && !goalDateChosen) ? null : (goalFields.date.value || null),
    horizonYears: horizon && years != null ? Math.round(years) : null,
    targetAmount: target == null ? null : Math.round(target),
    savedAmount: Math.round(Number(goalFields.saved.value) || 0),
    monthlyContribution: Math.round(Number(goalFields.monthly.value) || 0),
    assumedReturnPct: numberOrNull(goalFields.rate),
    inflationPct: numberOrNull(goalFields.inflation),
    flexibility: textOrNull(goalFields.flexibility),
    liquidityNeed: textOrNull(goalFields.liquidityNeed),
    riskTolerance: textOrNull(goalFields.riskTolerance),
    lossCapacity: textOrNull(goalFields.lossCapacity),
    notes: goalFields.notes.value.trim() || null,
  };
}

function planInputsValid() {
  return [goalFields.date, goalFields.horizon, goalFields.target, goalFields.saved, goalFields.monthly, goalFields.rate, goalFields.inflation]
    .every((input) => input.hidden || input.checkValidity());
}

function setGoalPreview(text, tone = '') {
  const preview = document.getElementById('goal-preview');
  preview.className = `goal-preview ${tone}`;
  preview.textContent = text;
}

// The preview asks the server, so it shows exactly what the saved goal will show.
async function renderGoalPreview() {
  const seq = ++goalPreviewSeq;
  const draft = readGoalForm();
  const hasWhen = Boolean(draft.targetDate || draft.horizonYears);
  if (!hasWhen || !(draft.targetAmount > 0) || !planInputsValid()) {
    setGoalPreview(draft.targetAmount > 0 || hasWhen ? 'Fill in valid amounts and a date to see the projection.' : '');
    return;
  }
  setGoalPreview('Calculating…', 'is-loading');
  const { name, kind, notes, status, ...inputs } = draft;
  for (const key of Object.keys(inputs)) if (inputs[key] === null) delete inputs[key];
  // An edited goal's assigned holdings count toward the preview, as they do on the saved goal.
  if (editingGoalId) inputs.goalId = editingGoalId;
  try {
    const plan = await fetchJson('/api/goals/plan', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(inputs),
    });
    if (seq !== goalPreviewSeq) return;
    const groups = suitabilityGroups(plan.suitability);
    const lines = [goalVerdict(plan, formatDate), plan.feasibility?.summary];
    if (plan.mappedAmount) lines.push(`Includes ${amount(plan.mappedAmount, 'INR')} from holdings assigned to this goal.`);
    // Warnings about the return assumption itself belong next to the projection that uses it.
    lines.push(...(plan.warnings || []).filter((warning) => /high return|Equity is unsuitable/.test(warning)));
    if (groups.unsuitable.length) lines.push(`Unsuitable for this timeline and risk: ${groups.unsuitable.join(', ')}.`);
    if (plan.suitability && !plan.suitability.enoughInformation) lines.push('Add the flexibility and risk answers for a fuller suitability check.');
    if (plan.followUps?.length) lines.push(`Still open: ${plan.followUps.map((item) => item.question).join(' ')}`);
    setGoalPreview(lines.filter(Boolean).join(' '), goalStatus(plan)[1] === 'is-connected' ? 'is-up' : 'is-behind');
  } catch (error) {
    if (seq === goalPreviewSeq) setGoalPreview(`Could not calculate the projection: ${error.message}`, 'is-behind');
  }
}

function scheduleGoalPreview() {
  clearTimeout(goalPreviewTimer);
  goalPreviewTimer = setTimeout(renderGoalPreview, 300);
}

function openGoalDialog(goal = null) {
  if (!sessionReady()) return;
  editingGoalId = goal?.id || null;
  const today = isoDay(new Date());
  document.getElementById('goal-dialog-title').textContent = editingGoalId ? (isDraft(goal) ? 'Finish draft goal' : 'Edit goal') : 'New goal';
  goalFields.name.value = goal?.name || '';
  goalFields.kind.value = goalIcon(goal || {});
  goalKindChosen = Boolean(goal?.kind);
  goalDateChosen = Boolean(goal?.targetDate);
  goalFields.currency.value = goal?.currency || 'INR';
  // A saved goal opens with its date, even when it was entered as a number of years.
  goalForm.querySelector('input[name="goal-when"][value="date"]').checked = true;
  goalFields.horizon.value = '';
  applyWhenMode();
  // Saved goals may already be past due; new ones start today at the earliest.
  goalFields.date.min = goal?.targetDate && goal.targetDate < today ? goal.targetDate : today;
  goalFields.date.value = goal ? (goal.targetDate || '') : yearsFromToday(5);
  goalFields.target.value = goal?.targetAmount ?? '';
  goalFields.saved.value = goal?.savedAmount ?? 0;
  goalFields.monthly.value = goal?.monthlyContribution ?? 0;
  goalFields.rate.value = goal?.assumedReturnPct ?? '';
  goalFields.inflation.value = goal?.inflationPct ?? '';
  for (const field of ['flexibility', 'liquidityNeed', 'riskTolerance', 'lossCapacity']) goalFields[field].value = goal?.[field] || '';
  goalForm.querySelector('.goal-risk-inputs').open = ['flexibility', 'liquidityNeed', 'riskTolerance', 'lossCapacity', 'inflationPct']
    .some((field) => goal?.[field] != null);
  goalFields.notes.value = goal?.notes || '';
  document.getElementById('goal-status').textContent = '';
  document.getElementById('goal-delete').hidden = !editingGoalId;
  setGoalPreview('');
  renderGoalPreview();
  if (!goalDialog.open) goalDialog.showModal();
  (goal?.name ? goalFields.target : goalFields.name).focus();
}

function goalsChanged() {
  pageCache.delete('goals');
  pageCache.delete('allocations');
  document.dispatchEvent(new CustomEvent('ca:goals'));
}

async function deleteGoal(goal) {
  if (!goal || !(await confirmAction('deleteGoal', { name: goal.name }))) return false;
  await fetchJson(`/api/goals/${encodeURIComponent(goal.id)}`, { method: 'DELETE' });
  goalsChanged();
  toast('Goal deleted.');
  return true;
}

document.addEventListener('ca:goals', () => {
  if (currentRoute === 'goals' && sessionReady()) renderGoals();
  if (currentRoute === 'home' && sessionReady()) renderHome();
});

document.getElementById('add-goal').addEventListener('click', () => openGoalDialog());
goalDialog.querySelectorAll('[data-close-goal]').forEach((button) => button.addEventListener('click', () => goalDialog.close()));
goalDialog.addEventListener('close', () => { clearTimeout(goalPreviewTimer); goalPreviewSeq += 1; });
goalForm.addEventListener('change', (event) => {
  if (event.target === goalFields.date) goalDateChosen = true;
  if (event.target.name === 'goal-when') {
    applyWhenMode();
    scheduleGoalPreview();
  }
});
goalForm.addEventListener('input', (event) => {
  if (event.target === goalFields.kind) goalKindChosen = true;
  if (event.target === goalFields.date) goalDateChosen = true;
  if (event.target === goalFields.name && !goalKindChosen) goalFields.kind.value = goalKind(goalFields.name.value);
  document.getElementById('goal-status').textContent = '';
  if (event.target !== goalFields.name && event.target !== goalFields.notes) scheduleGoalPreview();
});

goalForm.addEventListener('submit', async (event) => {
  event.preventDefault();
  // "Save as draft" skips the required-field check; only a name is needed.
  const status = event.submitter?.value === 'draft' ? 'draft' : 'active';
  const message = document.getElementById('goal-status');
  if (status === 'draft' ? !goalFields.name.value.trim() : !goalForm.reportValidity()) {
    if (status === 'draft') {
      message.textContent = 'Give the goal a name.';
      goalFields.name.focus();
    }
    return;
  }
  const submits = [...goalForm.querySelectorAll('[type="submit"]')];
  const labels = submits.map((button) => button.textContent);
  submits.forEach((button) => { button.disabled = true; });
  if (event.submitter) event.submitter.textContent = 'Saving…';
  try {
    const url = editingGoalId ? `/api/goals/${encodeURIComponent(editingGoalId)}` : '/api/goals';
    await fetchJson(url, {
      method: editingGoalId ? 'PUT' : 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(readGoalForm(status)),
    });
    goalDialog.close();
    goalsChanged();
    toast(status === 'draft' ? 'Draft saved.' : editingGoalId ? 'Goal updated.' : 'Goal added.');
  } catch (error) {
    message.textContent = error.message;
  } finally {
    submits.forEach((button, index) => { button.disabled = false; button.textContent = labels[index]; });
  }
});

document.getElementById('goal-delete').addEventListener('click', async () => {
  try {
    const goal = (await getGoals()).find((item) => item.id === editingGoalId);
    if (await deleteGoal(goal)) goalDialog.close();
  } catch (error) {
    document.getElementById('goal-status').textContent = error.message;
  }
});

document.addEventListener('click', async (event) => {
  const add = event.target.closest('[data-add-goal]');
  const edit = event.target.closest('[data-edit-goal]');
  const remove = event.target.closest('[data-delete-goal]');
  if (event.target.closest('[data-retry-goals]')) renderGoals();
  if (add) openGoalDialog();
  if (!edit && !remove) return;
  try {
    const goals = await getGoals();
    if (edit) openGoalDialog(goals.find((goal) => goal.id === edit.dataset.editGoal));
    if (remove) await deleteGoal(goals.find((item) => item.id === remove.dataset.deleteGoal));
  } catch (error) {
    toast(error.message);
  }
});

/* Assign a holding to goals */
const allocationDialog = document.getElementById('allocation-dialog');
const allocationForm = document.getElementById('allocation-form');
let allocationHolding = null;

function allocationPcts() {
  const goals = [...allocationForm.querySelectorAll('[data-alloc-goal]')].map((input) => Number(input.value));
  return { goals, general: Number(allocationForm.querySelector('#alloc-general').value) };
}

function updateAllocationRemaining() {
  const { goals, general } = allocationPcts();
  const left = allocationRemaining(goals, general);
  const text = document.getElementById('allocation-remaining');
  text.textContent = left < 0 ? `${-left}% over. A holding can be assigned at most 100% in total.` : `${left}% of this holding stays unassigned.`;
  text.className = `goal-preview ${left < 0 ? 'is-behind' : ''}`;
}

async function openAllocationDialog(key) {
  const [data, goals] = await Promise.all([getAllocations(), getGoals()]);
  const holding = data.holdings.find((item) => item.key === key);
  if (!holding) return;
  allocationHolding = holding;
  document.getElementById('allocation-title').textContent = `Assign ${holding.name}`;
  document.getElementById('allocation-sub').textContent = `Worth ${amount(holding.currentValueInr, 'INR')} in your latest snapshot. Give each goal a share in whole percent; a share is valued from the snapshot and counted once.`;
  const current = Object.fromEntries(holding.goals.map((item) => [item.goalId, item.pct]));
  document.getElementById('allocation-fields').innerHTML = goals.map((goal) => `<label class="field"><span>${escHtml(goal.name)}${goal.currency && goal.currency !== 'INR' ? ` (${escHtml(goal.currency)}, not counted)` : ''} %</span>
      <input type="number" min="0" max="100" step="1" inputmode="numeric" data-alloc-goal="${escHtml(goal.id)}" value="${current[goal.id] || ''}" /></label>`).join('')
    + `<label class="field"><span>General wealth (no goal) %</span><input id="alloc-general" type="number" min="0" max="100" step="1" inputmode="numeric" value="${holding.generalWealthPct || ''}" /></label>`;
  document.getElementById('allocation-status').textContent = '';
  updateAllocationRemaining();
  if (!allocationDialog.open) allocationDialog.showModal();
}

allocationForm.addEventListener('input', () => {
  document.getElementById('allocation-status').textContent = '';
  updateAllocationRemaining();
});
allocationDialog.querySelectorAll('[data-close-allocation]').forEach((button) => button.addEventListener('click', () => allocationDialog.close()));
allocationForm.addEventListener('submit', async (event) => {
  event.preventDefault();
  const status = document.getElementById('allocation-status');
  const submit = allocationForm.querySelector('[type="submit"]');
  submit.disabled = true;
  try {
    const goals = [...allocationForm.querySelectorAll('[data-alloc-goal]')]
      .map((input) => ({ goalId: input.dataset.allocGoal, pct: Math.round(Number(input.value) || 0) })).filter((item) => item.pct > 0);
    await fetchJson('/api/goals/allocations', {
      method: 'PUT', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ holdingKey: allocationHolding.key, goals, generalWealthPct: Math.round(allocationPcts().general || 0) }),
    });
    allocationDialog.close();
    goalsChanged();
    toast('Assignment saved.');
  } catch (error) {
    // The server is authoritative: its message (for example over 100%) is shown as is.
    status.textContent = error.message;
  } finally {
    submit.disabled = false;
  }
});

document.addEventListener('click', (event) => {
  const assign = event.target.closest('[data-assign-holding]');
  if (assign) openAllocationDialog(assign.dataset.assignHolding).catch((error) => toast(error.message));
});

/* Saved context: what the assistant may use, and the decisions the user recorded */
const PREFERENCE_LABELS = {
  riskAppetite: 'Risk appetite', investmentHorizonYears: 'Investment horizon (years)', primaryGoal: 'Primary goal',
  monthlyInvestmentInr: 'Monthly investment budget (₹)', ageBand: 'Age band',
};

function decisionRow(decision, goalNames) {
  const when = decision.decidedOn ? formatDate(decision.decidedOn) : `recorded ${timeAgo(decision.createdAt)}`;
  const goal = decision.goalId ? ` · ${goalNames[decision.goalId] ? `for “${escHtml(goalNames[decision.goalId])}”` : 'for a deleted goal'}` : '';
  return `<li class="context-item"><div><p>${escHtml(decision.text)}</p><small>${escHtml(when)}${goal}</small></div>
    <button class="table-action" type="button" data-delete-decision="${escHtml(decision.id)}">Delete</button></li>`;
}

function observedLines(observed) {
  const lines = [];
  const snapshot = observed?.latestSnapshot;
  lines.push(snapshot ? `Latest portfolio snapshot from INDmoney: ${formatDate(snapshot.asOfDate)}.` : 'No portfolio snapshot saved yet.');
  const cas = observed?.casStatements;
  if (cas?.count) lines.push(`${cas.count} CAS statement${cas.count === 1 ? '' : 's'}; the latest covers up to ${formatDate(cas.latest.periodTo)}.`);
  return lines;
}

function savedContextHtml(data, goals) {
  const confirmed = data.confirmed || {};
  const fields = confirmed.preferences?.fields || {};
  const preferences = Object.entries(PREFERENCE_LABELS).filter(([key]) => fields[key] != null && fields[key] !== '')
    .map(([key, label]) => `<li><span>${escHtml(label)}</span><strong>${escHtml(String(fields[key]))}</strong></li>`).join('');
  const goalNames = Object.fromEntries(goals.map((goal) => [goal.id, goal.name]));
  const decisions = (confirmed.decisions || []).slice().reverse();
  const goalOptions = goals.map((goal) => `<option value="${escHtml(goal.id)}">${escHtml(goal.name)}</option>`).join('');
  const hasAnything = preferences || decisions.length || goals.length;
  return pageSection('What the assistant can use', `
    <p class="page-muted">Only what you entered is saved, and the assistant sees an item only when your question is about it. CA Mode never saves details the assistant infers from your chats, and goal projections are recalculated each time, never stored.</p>
    <div class="context-grid">
      <section aria-labelledby="context-profile-title">
        <h3 id="context-profile-title" class="context-title">Profile details <small>${confirmed.preferences?.updatedAt ? `saved ${escHtml(timeAgo(confirmed.preferences.updatedAt))}` : 'entered by you'}</small></h3>
        ${preferences ? `<ul class="context-facts">${preferences}</ul>` : '<p class="page-muted">None saved.</p>'}
        <button class="table-action" type="button" data-open-profile>Edit profile details</button>
      </section>
      <section aria-labelledby="context-decisions-title">
        <h3 id="context-decisions-title" class="context-title">Decisions you recorded <small>${decisions.length} of ${data.maxDecisions || 50}</small></h3>
        ${decisions.length ? `<ul class="context-list">${decisions.map((item) => decisionRow(item, goalNames)).join('')}</ul>` : '<p class="page-muted">None yet. Record a decision you have made, such as keeping six months of expenses in a liquid fund, so the assistant can take it into account.</p>'}
        <form id="decision-form" class="decision-form" novalidate>
          <label class="field field-wide"><span>Decision</span><textarea id="decision-text" maxlength="500" rows="2" required placeholder="In your own words"></textarea></label>
          <label class="field"><span>Decided on (optional)</span><input id="decision-date" type="date" min="2000-01-01" max="${isoDay(new Date())}" /></label>
          ${goalOptions ? `<label class="field"><span>Goal (optional)</span><select id="decision-goal"><option value="">None</option>${goalOptions}</select></label>` : ''}
          <p id="decision-status" class="dialog-status is-error" role="alert"></p>
          <button class="rail-button inline-button" type="submit">Record decision</button>
        </form>
      </section>
      <section aria-labelledby="context-observed-title">
        <h3 id="context-observed-title" class="context-title">Observed data <small>not entered by you</small></h3>
        <ul class="goal-notes">${observedLines(data.observed).map((line) => `<li>${escHtml(line)}</li>`).join('')}</ul>
      </section>
    </div>
    ${hasAnything ? '<button class="gate-secondary danger-text" type="button" data-clear-context>Remove all goals, decisions and profile details</button>' : ''}`,
  { id: 'saved-context-title', className: 'saved-context' });
}

async function renderSavedContext(goals) {
  const isCurrent = startRender('saved-context');
  const body = document.getElementById('saved-context-body');
  // Keep the current panel while refreshing after a change, so the page does not jump.
  if (!body.querySelector('.saved-context')) body.innerHTML = loadingBlock();
  try {
    const [data, decisions] = await Promise.all([fetchJson('/api/context'), fetchJson('/api/decisions')]);
    if (isCurrent()) body.innerHTML = savedContextHtml({ ...data, maxDecisions: decisions.maxDecisions }, goals);
  } catch (error) {
    if (isCurrent()) body.innerHTML = errorBlock(error);
  }
}

document.addEventListener('submit', async (event) => {
  if (event.target.id !== 'decision-form') return;
  event.preventDefault();
  const form = event.target;
  const status = document.getElementById('decision-status');
  if (!form.reportValidity()) return;
  const submit = form.querySelector('[type="submit"]');
  submit.disabled = true;
  status.textContent = '';
  try {
    await fetchJson('/api/decisions', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        text: document.getElementById('decision-text').value.trim(),
        decidedOn: document.getElementById('decision-date').value || null,
        goalId: document.getElementById('decision-goal')?.value || null,
      }),
    });
    toast('Decision recorded.');
    renderSavedContext(await getGoals());
  } catch (error) {
    status.textContent = error.message;
    submit.disabled = false;
  }
});

document.addEventListener('click', async (event) => {
  const removeDecision = event.target.closest('[data-delete-decision]');
  const clearAll = event.target.closest('[data-clear-context]');
  if (event.target.closest('[data-open-profile]')) openProfileDialog();
  if (!removeDecision && !clearAll) return;
  try {
    if (removeDecision) {
      if (!(await confirmAction('deleteDecision'))) return;
      await fetchJson(`/api/decisions/${encodeURIComponent(removeDecision.dataset.deleteDecision)}`, { method: 'DELETE' });
      toast('Decision deleted.');
      renderSavedContext(await getGoals());
    } else {
      if (!(await confirmAction('clearContext'))) return;
      await fetchJson('/api/context', { method: 'DELETE' });
      toast('Saved goals, decisions and profile details removed.');
      goalsChanged();
    }
  } catch (error) {
    toast(error.message);
  }
});

/* ── Reports ────────────────────────────────────────────────────────── */
let reportPoints = [];

async function renderReports() {
  const isCurrent = startRender('reports');
  const body = document.getElementById('reports-body');
  const access = portfolioAccess();
  if (access !== 'ok') {
    setHtml(body, accessNotice(access) + downloadsPanel(false));
    return;
  }
  setHtml(body, loadingBlock());
  let data;
  try {
    data = await getHistory(365);
  } catch (error) {
    if (isCurrent()) setHtml(body, errorBlock(error));
    return;
  }
  if (!isCurrent()) return;
  reportPoints = (data.history || []).filter((point) => Number.isFinite(point.networthInr));
  if (!reportPoints.length) {
    setHtml(body, noSnapshotNotice() + downloadsPanel(false));
    return;
  }
  const latest = reportPoints[reportPoints.length - 1];
  const periods = [[7, 'Last 7 days'], [30, 'Last 30 days'], [90, 'Last 3 months'], [180, 'Last 6 months'], [365, 'Last 12 months']].map(([days, label]) => {
    const cutoff = new Date(`${latest.date}T00:00:00`);
    cutoff.setDate(cutoff.getDate() - days);
    const base = reportPoints.find((point) => new Date(`${point.date}T00:00:00`) >= cutoff);
    // A period only counts when the history reaches back close to its start.
    const lateDays = base ? (new Date(`${base.date}T00:00:00`) - cutoff) / 86_400_000 : Infinity;
    if (!base || base.date === latest.date || lateDays > Math.max(3, days * 0.1)) return `<tr class="is-empty"><td class="r-label">${label}</td><td colspan="4" class="page-muted r-missing">Not enough history yet</td></tr>`;
    const change = latest.networthInr - base.networthInr;
    return `<tr><td class="r-label">${label}</td><td class="r-from" data-label="From">${formatDate(base.date)}<small>${money(base.networthInr)}</small></td><td class="r-to" data-label="To">${money(latest.networthInr)}</td><td class="r-change ${toneOf(change)}" data-label="Change">${signedMoney(change)}</td><td class="r-pct ${toneOf(change)}" data-label="%">${percent(base.networthInr ? change / base.networthInr * 100 : NaN, { signed: true })}</td></tr>`;
  }).join('');
  const values = reportPoints.map((point) => point.networthInr);
  const high = reportPoints[values.indexOf(Math.max(...values))];
  const low = reportPoints[values.indexOf(Math.min(...values))];
  const months = new Map();
  for (const point of reportPoints) months.set(point.date.slice(0, 7), point);
  let previous = null;
  const monthRows = [...months.entries()].map(([month, point]) => {
    const change = previous ? point.networthInr - previous.networthInr : NaN;
    const pct = previous?.networthInr ? change / previous.networthInr * 100 : NaN;
    previous = point;
    const label = new Date(`${month}-01T00:00:00`).toLocaleDateString([], { month: 'long', year: 'numeric' });
    return `<tr><td class="r-label">${label}</td><td class="r-to" data-label="Net worth">${money(point.networthInr)}<small>on ${formatDate(point.date)}</small></td><td class="r-change ${toneOf(change)}" data-label="Change">${Number.isFinite(change) ? signedMoney(change) : '—'}</td><td class="r-pct ${toneOf(change)}" data-label="%">${percent(pct, { signed: true })}</td></tr>`;
  }).reverse().join('');
  setHtml(body, `
    <div class="kpi-strip kpi-strip-3">
      ${kpiCard('Latest net worth', moneyShort(latest.networthInr), formatDate(latest.date))}
      ${kpiCard('12-month high', moneyShort(high.networthInr), formatDate(high.date))}
      ${kpiCard('12-month low', moneyShort(low.networthInr), formatDate(low.date))}
    </div>
    ${pageSection('Net worth over time', reportPoints.length > 1 ? historyChartHtml(reportPoints, 'Net worth, last 12 months') : '<p class="page-muted">The chart appears once there are two days of snapshots.</p>')}
    ${pageSection('Change by period', tableSurface(`<table class="data-table card-table report-table"><thead><tr><th>Period</th><th>From</th><th>To</th><th>Change</th><th>%</th></tr></thead><tbody>${periods}</tbody></table>`))}
    ${pageSection('Month-end net worth', tableSurface(`<table class="data-table card-table report-table"><thead><tr><th>Month</th><th>Net worth</th><th>Change</th><th>%</th></tr></thead><tbody>${monthRows}</tbody></table>`))}
    ${downloadsPanel(true)}`);
}

function downloadsPanel(hasSnapshots) {
  return pageSection('Downloads', `<div class="download-actions">
      ${hasSnapshots ? '<button class="gate-secondary" type="button" data-download="history">Net worth history (CSV)</button><button class="gate-secondary" type="button" data-download="holdings">Holdings (CSV)</button>' : ''}
      <button class="gate-secondary" type="button" data-download="export">Export all my data</button>
    </div>
    <p class="page-muted">CSV files open in Excel or Google Sheets. The full export (JSON) includes chats, snapshots, goals and CAS holdings and asks for your PIN.</p>`, { className: 'downloads-card' });
}

document.addEventListener('click', async (event) => {
  const button = event.target.closest('[data-download]');
  if (!button) return;
  const today = new Date().toISOString().slice(0, 10);
  if (button.dataset.download === 'history') {
    downloadCsv(`ca-mode-net-worth-${today}.csv`, [['Date', 'Net worth (INR)'], ...reportPoints.map((point) => [point.date, point.networthInr])]);
  } else if (button.dataset.download === 'holdings') {
    try {
      const data = await getPortfolio();
      downloadCsv(`ca-mode-holdings-${today}.csv`, holdingsCsvRows(data.holdings || []));
    } catch (error) {
      toast(error.message);
    }
  } else {
    await openProfileDialog().catch(showError);
    dataZone.open = true;
    document.getElementById('export-pin').focus();
  }
});

document.getElementById('print-report').addEventListener('click', () => window.print());

/* ── Activity ───────────────────────────────────────────────────────── */
// Saved portfolio investigations. The server is the source of truth: the list is fetched on every
// visit, when the tab comes back into view or the network returns, and polled only while a run is
// in progress. Responses that arrive out of order are dropped, and a finished run is never replaced
// by an older copy (see reconcileInvestigations in trace.js).
const ACTIVITY_LIMIT = 50;
const activityBody = document.getElementById('activity-body');
const activityLive = document.getElementById('activity-live');
const activityState = {
  items: [], runs: [], runsError: null, filter: 'all', loaded: false, record: null,
  listRequests: createSequencer(), detailRequests: createSequencer(), pollTimer: null, pollAttempt: 0,
};

function resetActivity() {
  stopActivityPolling();
  Object.assign(activityState, { items: [], runs: [], runsError: null, filter: 'all', loaded: false, record: null, pollAttempt: 0 });
  activityLive.textContent = '';
}

function stopActivityPolling() {
  clearTimeout(activityState.pollTimer);
  activityState.pollTimer = null;
}

function scheduleActivityPoll(load) {
  stopActivityPolling();
  activityState.pollTimer = setTimeout(() => {
    activityState.pollTimer = null;
    // A hidden tab or another page stops polling; coming back reloads from the server.
    if (currentRoute === 'activity' && !document.hidden && sessionReady()) load();
  }, pollDelay(activityState.pollAttempt++));
}

function onActivityList() {
  return currentRoute === 'activity' && !currentSub;
}

async function renderActivity() {
  stopActivityPolling();
  activityState.pollAttempt = 0;
  if (currentSub?.startsWith('answer-')) await loadRunDetail(currentSub.slice('answer-'.length));
  else if (currentSub) await loadActivityDetail(currentSub);
  else await loadActivityList();
}

async function loadActivityList({ quiet = false } = {}) {
  const ticket = activityState.listRequests.next();
  // Show what is already known straight away (e.g. coming back from a run), then refresh it.
  if (!quiet) {
    if (activityState.loaded) drawActivityList();
    else setHtml(activityBody, activitySkeleton());
  }
  // Answer runs load beside investigations; a failure there never hides the investigations.
  const [investigationResult, runResult] = await Promise.allSettled([
    fetchJson(`/api/investigations?limit=${ACTIVITY_LIMIT}`), fetchJson(`/api/runs?limit=${ACTIVITY_LIMIT}`),
  ]);
  let data;
  try {
    if (investigationResult.status === 'rejected') throw investigationResult.reason;
    data = investigationResult.value;
  } catch (error) {
    if (!activityState.listRequests.accept(ticket) || !onActivityList()) return;
    if (activityState.loaded) {
      // Keep the list on screen and say it may be out of date.
      activityLive.textContent = `Could not refresh: ${error.message}`;
      drawActivityList(error);
    } else {
      setHtml(activityBody, errorBlock(error) + '<button class="gate-secondary inline-button" type="button" data-activity-reload>Try again</button>');
    }
    return;
  }
  if (!activityState.listRequests.accept(ticket) || !onActivityList()) return;
  if (runResult.status === 'fulfilled') {
    activityState.runs = runResult.value.runs || [];
    activityState.runsError = null;
  } else {
    activityState.runsError = runResult.reason;
  }
  const before = new Map(activityState.items.map((item) => [item.id, item.status]));
  activityState.items = reconcileInvestigations(activityState.items, data.investigations || []);
  activityState.loaded = true;
  const finished = activityState.items.filter((item) => isActive({ status: before.get(item.id) }) && !isActive(item));
  if (finished.length) activityLive.textContent = finished.map((item) => `${investigationTitle(item)}: ${statusInfo(item.status).label}.`).join(' ');
  drawActivityList();
  if (activityState.items.some(isActive)) scheduleActivityPoll(() => loadActivityList({ quiet: true }));
}

// What had focus inside the list, so a redraw (filter change, poll) does not drop keyboard users.
function activityFocus() {
  const active = document.activeElement;
  if (!active || !activityBody.contains(active)) return null;
  return {
    filter: active.dataset?.activityFilter,
    item: active.closest('[data-investigation-id]')?.dataset.investigationId,
    text: active.textContent.trim(),
  };
}

function restoreActivityFocus(focus) {
  if (!focus) return;
  let target = null;
  if (focus.filter) target = activityBody.querySelector(`[data-activity-filter="${focus.filter}"]`);
  else if (focus.item) {
    const row = [...activityBody.querySelectorAll('[data-investigation-id]')].find((element) => element.dataset.investigationId === focus.item);
    target = row && [...row.querySelectorAll('a, button')].find((element) => element.textContent.trim() === focus.text);
  }
  target?.focus();
}

function drawActivityList(refreshError = null) {
  const focus = activityFocus();
  const items = activityState.items;
  const stale = refreshError ? `<div class="page-error" role="alert">Could not refresh: ${escHtml(refreshError.message)} The list below may be out of date.</div>` : '';
  if (storageMode === 'private') {
    setHtml(activityBody, stale + notice('Private mode', 'Private mode keeps no snapshots, investigations or answer records. Turn on saving from your profile to keep them here.',
      '<button class="gate-secondary inline-button" type="button" data-open-profile>Open profile settings</button>'));
    return;
  }
  const chatIds = new Set(chats.map((chat) => chat.id));
  const section = (id, title, count, body) => `<section class="page-section activity-section" aria-labelledby="${id}">
    <div class="card-head"><h2 id="${id}" class="card-title">${title}${count === null ? '' : ` <span class="seg-count">${count}</span>`}</h2></div>${body}</section>`;
  const investigationsHtml = items.length
    ? section('activity-investigations-title', 'Portfolio investigations', items.length, renderActivityList(items, { filter: activityState.filter, chatIds }))
    : notice('No investigations yet', 'An investigation compares two saved daily snapshots, checks the data and saves the evidence. Ask Portfolio Analyzer why your portfolio changed, or use Investigate latest change above.',
      '<button class="gate-secondary inline-button" type="button" data-agent="portfolio" data-prompt="Why did my portfolio change since last week?">Ask Portfolio Analyzer</button>');
  const runsBody = activityState.runsError
    ? `<p class="page-error" role="alert">Could not load answers: ${escHtml(activityState.runsError.message)}</p>`
    : renderRunList(activityState.runs, { chatIds });
  setHtml(activityBody, `${stale}${investigationsHtml}${section('activity-answers-title', 'Answers', activityState.runsError ? null : activityState.runs.length, runsBody)}`);
  restoreActivityFocus(focus);
}

async function loadActivityDetail(id) {
  const ticket = activityState.detailRequests.next();
  const back = '<a class="panel-link activity-back" href="#/activity"><svg class="icon" aria-hidden="true"><use href="/icons.svg?v=4#ph-caret-left"></use></svg>All activity</a>';
  const shown = activityState.record?.id === id ? activityState.record : null;
  if (!shown) setHtml(activityBody, back + loadingBlock());
  let record;
  try {
    record = await fetchJson('/api/investigations/' + encodeURIComponent(id));
  } catch (error) {
    if (!activityState.detailRequests.accept(ticket) || currentSub !== id) return;
    setHtml(activityBody, back + errorBlock(error) + (shown ? renderInvestigationCard(shown, { chart: renderDataChart, linkToActivity: false, openSteps: true }) : ''));
    return;
  }
  if (!activityState.detailRequests.accept(ticket) || currentRoute !== 'activity' || currentSub !== id) return;
  record = newerRun(shown, record);
  if (isActive(shown) && !isActive(record)) activityLive.textContent = `Investigation ${statusInfo(record.status).label.toLowerCase()}.`;
  activityState.record = record;
  drawActivityDetail(record, back);
  if (isActive(record)) scheduleActivityPoll(() => loadActivityDetail(id));
}

function drawActivityDetail(record, back = '<a class="panel-link activity-back" href="#/activity"><svg class="icon" aria-hidden="true"><use href="/icons.svg?v=4#ph-caret-left"></use></svg>All activity</a>') {
  const chatId = record.request?.chatId;
  const actions = [
    chatId && chats.some((chat) => chat.id === chatId)
      ? `<button class="gate-secondary small-button" type="button" data-open-chat="${escHtml(chatId)}">Open chat</button>` : '',
    canRetry(record) ? `<button class="gate-secondary small-button" type="button" data-retry-investigation="${escHtml(record.id)}">Run again</button>` : '',
  ].join('');
  const started = Number.isFinite(record.createdAt) ? new Date(record.createdAt).toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' }) : '';
  const took = Number.isFinite(record.completedAt) && !isActive(record) ? formatDuration(record.completedAt - record.createdAt) : '';
  const meta = [started && `Started ${started}`, took && `took ${took}`, record.request?.trigger === 'agent' ? 'from a chat' : ''].filter(Boolean).join(' · ');
  setHtml(activityBody, `<div class="activity-detail-head">${back}${meta ? `<span class="page-muted">${escHtml(meta)}</span>` : ''}${actions ? `<div class="activity-actions">${actions}</div>` : ''}</div>
    ${renderInvestigationCard(record, { chart: renderDataChart, linkToActivity: false, openSteps: true })}`);
}

async function loadRunDetail(id) {
  const ticket = activityState.detailRequests.next();
  const back = '<a class="panel-link activity-back" href="#/activity"><svg class="icon" aria-hidden="true"><use href="/icons.svg?v=4#ph-caret-left"></use></svg>All activity</a>';
  setHtml(activityBody, back + loadingBlock());
  let record;
  try {
    record = await fetchJson('/api/runs/' + encodeURIComponent(id));
  } catch (error) {
    if (!activityState.detailRequests.accept(ticket) || currentSub !== `answer-${id}`) return;
    setHtml(activityBody, back + errorBlock(error));
    return;
  }
  if (!activityState.detailRequests.accept(ticket) || currentRoute !== 'activity' || currentSub !== `answer-${id}`) return;
  const chatId = record.chatId;
  const openChat = chatId && chats.some((chat) => chat.id === chatId)
    ? `<div class="activity-actions"><button class="gate-secondary small-button" type="button" data-open-chat="${escHtml(chatId)}">Open chat</button></div>` : '';
  const started = Number.isFinite(record.createdAt) ? new Date(record.createdAt).toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' }) : '';
  setHtml(activityBody, `<div class="activity-detail-head">${back}${started ? `<span class="page-muted">${escHtml(`Asked ${started}`)}</span>` : ''}${openChat}</div>
    ${renderRunCard(record)}`);
}

// Starts a run only when the user asks. Runs read saved snapshots and never write to INDmoney.
async function startInvestigation(button, baselineDate = null) {
  const label = button.textContent;
  button.disabled = true;
  button.textContent = 'Investigating…';
  try {
    const record = await fetchJson('/api/investigations', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(baselineDate ? { baselineDate } : {}),
    });
    if (record.saved) {
      activityState.record = record;
      navigate('activity', record.id);
    } else {
      // Private mode, or the result could not be saved: show it once, here.
      setHtml(activityBody, `<a class="panel-link activity-back" href="#/activity"><svg class="icon" aria-hidden="true"><use href="/icons.svg?v=4#ph-caret-left"></use></svg>All activity</a>${renderInvestigationCard(record, { chart: renderDataChart, linkToActivity: false, openSteps: true })}`);
    }
  } catch (error) {
    toast(error.message);
  } finally {
    button.disabled = false;
    button.textContent = label;
  }
}

document.getElementById('activity-run').addEventListener('click', (event) => startInvestigation(event.currentTarget));
document.getElementById('activity-refresh').addEventListener('click', () => {
  if (sessionReady()) renderActivity();
});

document.addEventListener('click', (event) => {
  const target = event.target.closest('[data-activity-filter], [data-activity-reload], [data-open-chat], [data-retry-investigation]');
  if (!target || target.disabled) return;
  if (target.matches('[data-activity-filter]')) {
    activityState.filter = target.dataset.activityFilter;
    drawActivityList();
  } else if (target.matches('[data-activity-reload]')) {
    renderActivity();
  } else if (target.matches('[data-open-chat]')) {
    navigate('chat');
    selectChat(target.dataset.openChat).catch((error) => toast(error.message));
  } else {
    const id = target.dataset.retryInvestigation;
    const run = activityState.record?.id === id ? activityState.record : activityState.items.find((item) => item.id === id);
    if (!run || !canRetry(run)) return;
    startInvestigation(target, run.request?.baselineDate ?? run.baselineDate ?? null);
  }
});

// Coming back to the tab or the network: reconcile with what the server saved meanwhile.
document.addEventListener('visibilitychange', () => {
  if (!document.hidden && currentRoute === 'activity' && sessionReady()) renderActivity();
});
window.addEventListener('online', () => {
  if (currentRoute === 'activity' && sessionReady()) renderActivity();
});

/* ── All chats ──────────────────────────────────────────────────────── */
function renderAllChats() {
  const container = document.getElementById('all-chats');
  const query = chatSearch.value.trim().toLowerCase();
  const visible = query ? chats.filter((chat) => (chat.title || 'New chat').toLowerCase().includes(query)) : chats;
  document.getElementById('chats-summary').textContent = `${chats.length} conversation${chats.length === 1 ? '' : 's'}. `
    + (storageMode === 'private' ? 'Private mode: they end when you sign out.' : 'Each is kept for 30 days after its last message.');
  container.innerHTML = '';
  if (!visible.length) {
    // Say why, then one action.
    container.innerHTML = query
      ? notice('No chats match your search', `No chat title contains "${chatSearch.value.trim()}". Titles come from each chat's first question.`,
        '<button class="gate-secondary inline-button" type="button" data-clear-chat-search>Clear search</button>')
      : notice('No conversations yet', storageMode === 'private'
        ? 'Private mode keeps chats only until you sign out. Ask a question to start one.'
        : 'Each question you ask in Ask AI starts a chat, kept here for 30 days after its last message.',
      '<button class="rail-button inline-button" type="button" data-go="chat" data-new-chat>Ask a question</button>');
    return;
  }
  const groups = new Map();
  for (const chat of visible) {
    const day = relativeDay(chat.updatedAt);
    const group = day === 'Today' || day === 'Yesterday' ? day : day.endsWith('days ago') ? 'Earlier this week' : 'Older';
    if (!groups.has(group)) groups.set(group, []);
    groups.get(group).push(chat);
  }
  // One labelled list per period on the canvas, rows like Home's "Continue a chat".
  for (const [label, items] of groups) {
    const card = document.createElement('section');
    card.className = 'page-section chat-group-card';
    const heading = document.createElement('h2');
    heading.className = 'card-title chat-group';
    heading.textContent = label;
    const count = document.createElement('span');
    count.className = 'seg-count';
    count.textContent = String(items.length);
    const head = document.createElement('div');
    head.className = 'card-head';
    head.append(heading, count);
    const list = document.createElement('div');
    list.className = 'mini-chat-list home-chat-list';
    items.forEach((chat) => list.appendChild(chatRow(chat, { showAgent: true })));
    card.append(head, list);
    container.appendChild(card);
  }
}

document.addEventListener('click', (event) => {
  if (!event.target.closest('[data-clear-chat-search]')) return;
  chatSearch.value = '';
  renderAllChats();
  chatSearch.focus();
});

renderRoute();
