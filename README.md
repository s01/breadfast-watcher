# Breadfast Telegram discount watcher

For the independent native Mac monitor, see [Breadfast Local](local/README.md).
Its price checks cover all known grocery/Mall IDs, discover home collections,
and run independently per catalogue. Its 30-second/3-minute targets are distinct
from the cloud bot's schedule described below.

Monitors three catalogues and sends **new or improved in-stock discounts of at least 50%**, highest percentage first:

- Grocery: October FP #6.
- Restaurants: menu items from restaurants returned for an approximate District 5, October area lookup.

The Mall catalogue is paused. Its listing, subcategory and deals endpoints return `salePrice` 0 for every product (3,438 checked on 13 Dec 2026) and an empty deals feed for all 11 categories, so it cannot produce an offer from the data available here. `scan.py --catalogue mall` still runs if the app's real mall discounts feed is ever wired in. This is not a claim of citywide restaurant coverage or exact delivery eligibility.

## What you receive

| Message | When | Sound |
| --- | --- | --- |
| New offers | As soon as a check finds them, one message per catalogue | Yes, once |
| Daily check-in | Once a day, after 09:00 Cairo: offers sent since the last one and everything live now | No |
| Outage note | Once, only when a catalogue has been unreachable for 2 hours. The same message is edited when it works again | No |
| Scan result | Only after you tap a button. The "running" message turns into the result | No |

There are no messages for single failed checks or recoveries. No daily check-in by 10:00 means the watcher itself is not running.

An offer is sent when it is **new**, when it becomes **cheaper** than the price already sent, or when it is **back** after being gone for at least 24 hours. Sales that blink off, stock that flickers and restaurants that close overnight are not announced again. Undelivered offers are kept and sent on the next check.

Small batches show each offer on two lines. In larger ones the first six are shown and the rest fold into a tap-to-open list; nothing is left out. During very big sales extra messages arrive without sound.

## Schedule and controls

A free cron-job.org job dispatches `.github/workflows/watch.yml` every five minutes. GitHub's native cron trigger was removed after it produced no automatic events during verification. The watcher does not require the Mac to stay running. External outages and runner queues can delay checks.

- **Every check:** the Grocery deals feeds, every advertised campaign tab (`virtualCategories`, so new campaigns need no code change), every remembered offer by product ID, and all nearby restaurant menus.
- **Every 15 minutes:** also every Grocery subcategory. Many discounts never appear in a campaign tab: on 22 Dec 2026, 13 of 20 live Grocery offers were only found here.

The ID lookup leaves out sold-out products, so a remembered product that is missing after a complete scan is treated as gone. A partial scan never marks anything as gone.

The private chat has **Offers scan** and **Full scan** buttons, plus `/offers`, `/full`, `/menu`, `/start` and `/status`. Taps are read at the start of the next check. Repeated taps become one scan.

## Failures

Breadfast refuses requests from some GitHub runners with HTTP 403. In 119 checks on 22 Dec 2026 it refused all 15 that ran on Amazon-hosted runners (`us-west-2`, `us-east-1`) and none of the 104 on Azure. The watcher does not try to get around this: it skips that catalogue and the next check, usually on another machine, picks it up.

| Problem | What happens |
| --- | --- |
| One request fails | Retried within the check |
| A catalogue cannot be read | Recorded for `/status`; the next check retries |
| Unreachable for 2 hours | One Telegram note, edited when it ends |
| Alert history cannot be loaded from GitHub | The check is skipped, because without history every offer would be sent again |
| Telegram unreachable for 2 hours | The workflow turns red, so GitHub emails you, at most once a day |

Errors in GitHub's own steps, such as checking out the code or saving the history after five attempts, still turn the run red.

## Prices and availability

Each alert identifies the catalogue and, for restaurant items, the restaurant. Names are English, or Arabic when there is no English one. Percentages come from the observed original and sale prices and are rounded down. A single offer shows its product photo. The Open Breadfast button opens the app landing page; product-specific deep links remain unverified.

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
- `health-state.json`: current problems, daily counters and the last check-in date. A failed check never resets the counters.

Git commits preserve revisions of qualifying-offer state, not the complete price history of all products. Ended offers are remembered for 30 days. History is saved after every delivered message. A message Telegram accepts counts as delivered; a timeout after acceptance can still cause one duplicate.

Workflow summaries include per-catalogue product counts, endpoint counts, delivered offer IDs and errors.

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
