# Index ticker: design

**Why:** see the Indian market at a glance on every page, without leaving CA Mode.

## What it shows

- A thin strip at the top of the main column on every page: NIFTY, SENSEX, BANKNIFTY, MIDCPNIFTY, FINNIFTY.
- Each item: name, price, change and percent (`19.35 (0.08%)`), green up, red down, a minus sign on falls.
- **E** badge on days the index's options expire.
- A quiet caption with the source and the time of the prices. Yahoo's SENSEX price runs about 15 minutes late.
- It never moves by itself; it scrolls sideways when it does not fit (the caption stays in view on wide screens). On phones it sits under the header.

## Rules

- Prices refresh about once a minute while the market is open and the page is visible.
- A missing price is "—", never 0. With no prices at all the strip hides.
- Demo mode shows sample prices, labelled as samples.
- Polling must not keep an idle profile unlocked.
- The request to Yahoo is the same for everyone and carries nothing about a user.

## Approaches

| Approach | Trade-off |
|---|---|
| **Yahoo Finance, fetched by the server (picked by the user)** | Everyone sees it; unofficial feed that can break or be refused, and its terms may not allow a public product |
| INDmoney, per profile | Official per-user access; hidden for people without INDmoney |
| Browser calls Yahoo directly | Blocked by the Content-Security-Policy, and Yahoo would see each visitor |

## How

- `app/market_indices.py`: one small request for all five (Yahoo's spark endpoint takes up to 20 indices), cached in memory and shared by every profile. A failed try waits 5 minutes and the last prices stay, with their time, for up to a day.
- `GET /api/market/indices`: signed-in profiles only. `MARKET_INDICES_ENABLED=false` turns it off.
- `frontend/js/ticker.js` draws and polls; formatting helpers live in `finance.js`.
- Expiry days: NIFTY every Tuesday; BANKNIFTY, MIDCPNIFTY and FINNIFTY the last Tuesday of the month; SENSEX every Thursday; the previous trading day when that is a holiday. Holidays are a hand-kept list per year; a year without a list shows no badge.

## Not included

Clicking an index, choosing indices.

## Added later: See more

- A **See more** button stays in view at the end of the strip and opens a side panel with every major index: India, US and Americas, Asia Pacific, Europe, Indian sectors.
- Each row has its own time, because markets keep different hours.
- `GET /api/market/indices/all` reads the extra indices (about 50) only while a panel is open, every 5 minutes, in three requests of up to 20 indices, separately from the strip. A failed request loses only its own indices, which keep their last prices.
- `POLICY_VERSION` is unchanged: still only index names go to the same service, and nothing about a user.
