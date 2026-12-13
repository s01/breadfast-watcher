# Breadfast Telegram discount watcher

For the independent native Mac monitor, see [Breadfast Local](local/README.md).
Its price checks cover all known grocery/Mall IDs, discover home collections,
and run independently per catalogue. Its 30-second/3-minute targets are distinct
from the cloud bot's five-minute/hourly schedule described below.

Monitors three catalogues and sends **new or improved in-stock discounts of at least 50%**, highest percentage first:

- Grocery: October FP #6.
- Restaurants: menu items from restaurants returned for an approximate District 5, October area lookup.

The Mall catalogue is paused. Its listing, subcategory and deals endpoints return `salePrice` 0 for every product (3,438 checked on 13 Dec 2026) and an empty deals feed for all 11 categories, so it cannot produce an offer from the data available here. `scan.py --catalogue mall` still runs if the app's real mall discounts feed is ever wired in. This is not a claim of citywide restaurant coverage or exact delivery eligibility.

## Schedule and controls

A free cron-job.org job dispatches `.github/workflows/watch.yml` every five minutes. GitHub's native cron trigger was removed after it produced no automatic events during verification. The watcher does not require the Mac or Codex to stay running. External outages, network failures and runner queues can delay checks.

Each regular check reads the Grocery deals feeds and all discovered nearby restaurant menus. A complete scan of the advertised Grocery subcategories is due once an hour. Grocery catalogue discovery is refreshed on each scan, and restaurant discovery follows the service's pagination on each scan.

Quick and full checks also discover every advertised `virtualCategories` campaign
and query its category/type pairs. This covers dynamically named tabs such as
Black Friday, flash deals and new arrivals without hardcoding campaign names.
Product counts are de-duplicated across feeds; these are scan counts, not counts
of qualifying discounts. The app's captured EGP 1 Nescafe product confirmed that
campaign tabs use different query types from the ordinary `deals` feed.
Quick checks additionally refresh previously known qualifying product IDs using
the app's observed indexed-ID batch endpoint. This checks a known offer even
when it is not listed in a current campaign tab. Entirely new products absent
from every advertised campaign still depend on full catalogue discovery.

The owner's private Telegram chat has **Offers scan** and **Full scan** buttons. `/offers`, `/full`, `/menu`, `/start` and `/status` are also supported. `/status` replies with the last check time, current state, how many offers went out today, how many products each catalogue covered, and any recorded failure. Requests are polled on the next five-minute execution, receive a start reply and completion summary, and retain discount de-duplication. A single daily check-in arrives on the first check after 09:00 Cairo with the products covered, the offers sent that day and the three best live offers, so a quiet chat means no qualifying discounts rather than a stalled watcher. Offers scan covers both deals feeds plus restaurant menus; Full scan covers all three catalogues. Repeated pending taps are combined, prioritizing a full scan. Unchanged offers are not resent.

## Failures

Transient request failures are retried rather than failing the check. A check that still cannot read a catalogue reports it and the next check retries; only a check that read no data at all is fatal. The first failure is announced in the private chat, and the workflow only turns red, and emails, from the third consecutive failed check. The last error and the current failure count are kept in `health-state.json` on the `monitor-state` branch.

## Prices and availability

Each alert identifies the catalogue and, for restaurant items, the restaurant. English/Arabic names come from the catalogue. Prices, savings and percentages are calculated from the observed original and sale price fields. Product-photo links use observed image hosts. Open Breadfast links open the app landing page; product-specific deep links remain unverified.

A qualifying offer has positive stock, a positive sale price lower than the original price, and a discount of 50% or more. Items from restaurants not currently marked OPEN do not alert. Restaurant item IDs include the restaurant ID to avoid cross-restaurant collisions. Mandatory customization is flagged as a base item price whose checkout total can change.

Zero sale prices are excluded because they may mean no active sale. Order-level discounts, coupons, minimum-spend offers, payment promotions, shipping fees and optional/mandatory add-on pricing are not treated as unconditional item discounts. Prices and stock are snapshots, not reservations or guarantees of checkout price. The observed APIs and field meanings may change.

## Private configuration

GitHub Actions secrets:

- `TELEGRAM_BOT_TOKEN`
- `TELEGRAM_CHAT_ID`
- `BREADFAST_FOOD_LATITUDE`
- `BREADFAST_FOOD_LONGITUDE`

Restaurant coordinates use an approximate area lookup, remain encrypted deployment configuration, and are not published in source or reports. No Breadfast login credentials are used. Only the configured private Telegram chat can trigger commands.

The external scheduler uses a fine-grained GitHub token restricted to this repository with Actions: Read and write and required Metadata: Read-only. Store it privately in cron-job.org, never in this repository. The trigger is a POST to `https://api.github.com/repos/s01/breadfast-watcher/actions/workflows/watch.yml/dispatches`, with JSON body `{"ref":"main","inputs":{"full_scan":false}}`, Content-Type `application/json`, and Accept `application/vnd.github+json`.

## Delivery and history

Separate histories are persisted on the [`monitor-state`](https://github.com/s01/breadfast-watcher/tree/monitor-state) branch:

- `telegram-state.json`: Grocery offers.
- `mall-state.json`: Mall offers.
- `restaurants-state.json`: restaurant menu offers.
- `full-scan.json`, `mall-full-scan.json`, `restaurants-full-scan.json`: successful full-scan timestamps.
- `bot-state.json`: command cursor and pending scan mode, without chat IDs or message text.
- `health-state.json`: failure/recovery notice state.

Git commits preserve revisions of qualifying-offer state, not the complete price history of all products. Each Telegram batch is compared with Telegram's returned text before its offers are acknowledged. A delivery timeout after acceptance can still cause a duplicate retry. A partial catalogue failure is reported explicitly; successfully checked catalogues may still send their offers. Requested scan completion is confirmed only after all catalogues succeed.

Workflow summaries include per-catalogue product counts, endpoint counts, delivery batch IDs, verified offer counts and errors. No new Telegram offer message is expected when there are no new qualifying offers. Inspect cron-job.org execution history and GitHub run logs to verify operation without routine Telegram spam.

## Commands

```sh
python3 scan.py --auto --catalogue grocery
python3 scan.py --full --catalogue mall
python3 scan.py --full --catalogue restaurants
python3 run_once.py
python3 -m unittest discover -p 'test_*.py'
```

Single-catalogue commands do not send or acknowledge offers unless `--telegram` is supplied. `run_once.py` checks all three and sends eligible offers. Set `BREADFAST_STATE_DIR` to persistent storage outside GitHub.

To stop monitoring, disable the cron-job.org job. Disabling the GitHub workflow prevents dispatches from running as well. Never commit `.env` or other credentials. The temporary iPhone inspection proxy is not required for deployed monitoring.
