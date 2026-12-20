# ShopIQ: handoff for Claude Code

Read this first. It is the state of the project and the rules for building the rest.

## What ShopIQ does

A shopper describes what they want. ShopIQ:
1. Finds matching products (research agent).
2. Finds the best in-stock USD offer at or below a hard cap per item (price agent).
3. Summarises reviews for products that passed the cap (quality agent).
4. Merges, ranks and returns the result with a trace. Late results go out as an app notification.

Hard rules, from the approved blueprint:
- **Search only.** No buying, booking, ordering, logging in or checkout. Do not add any code that does these.
- **Never invent data.** A gap is reported as a gap: no price, no review score, no shipping time.
- **Hard cap:** 200 USD per item by default. Offers above it are excluded, never ranked lower.
- **No API keys in code, logs, traces, tests or the browser prototype.** Keys come from environment variables only.

## Current state

| Area | Status |
|---|---|
| Research agent (`shopiq/agents/research.py`) | Built. Search tool only. Max 10 candidates. Tests pass. |
| Price agent (`shopiq/agents/price.py`) | Built. `get_offers` only. USD, in stock, at or below cap. Tests pass. |
| Quality agent (`shopiq/agents/quality.py`) | Built. `get_reviews` only. Runs only on products that passed the cap. Tests pass. |
| Orchestrator (`shopiq/orchestrator.py`) | Built. Research, then price, then quality, then merge. Cap check after price. Retries. Job log. |
| Scope enforcement (`shopiq/scope.py`) | Built. Each agent sees only its approved tools. Other calls raise `ToolNotAllowed`. |
| ShopSavvy adapter (`shopiq/shopsavvy.py`) | Built, not run live. Reads `SHOPSAVVY_API_KEY`. |
| Synthetic source (`shopiq/sources.py`) | Built. Fixed fake data, labelled synthetic. Default for tests. |
| Tests | 66 passing. Run from the project root (see below). |
| Browser prototype | Built as an artifact. Same logic ported to JavaScript. Not executed or tested. Demo only. |

## Architecture

```
query ──► Orchestrator (the Brain + Loop)
             │
             ├─ ProductResearchAgent ──► search_products          (ShopSavvy)
             ├─ PriceAvailabilityAgent ──► get_offers            (ShopSavvy)   cap check
             └─ QualityReviewsAgent ──► get_reviews              (no source yet)
                     │
                     └─ merge, rank, log ──► notify (not connected)
```

- **Brain:** the orchestrator. Deterministic rules, no language model.
- **Hands:** the three agents. Each gets a `ScopedView` of its data source with only its own tool.
- **Loop:** `Orchestrator.run` retries an agent only when it returns `ERROR`. `OK`, `PARTIAL` and `NO_DATA` are not retried.

### Retry rules (as built)
- Up to 3 attempts per agent: the first attempt plus 2 re-sends.
- 3 hours between attempts (`RETRY_GAP_HOURS`). The real wait uses `asyncio.sleep`. Tests inject a fake sleep.
- Only the failed agent is re-sent. Research is not re-run; its candidates are reused.

## Decisions (approved or defaulted)

| Decision | Value | Status |
|---|---|---|
| Price cap | 200 USD per item, hard | Approved |
| Price source | ShopSavvy | Approved |
| Reviews source | Oxylabs (Amazon product target) | Approved, but not connected and not built |
| Retry attempts | 3 total (2 re-sends) | Approved |
| Gap between attempts | 3 hours | Approved |
| Late results | App notification | Approved, not connected |
| Date checks | Both: delivery deadline and price freshness | Chosen, values not given |
| Currency | Exclude non-USD offers, do not convert | Default, not confirmed |
| Cap boundary | Inclusive at 200.00, strict above | Default, not confirmed |
| Score weights | price 0.4, quality 0.4, availability 0.2 | Default, not confirmed |
| Unknown shipping | Half credit in score; never zero days | Default, not confirmed |
| Review average | Verified buyers if at least 3, otherwise all reviews | Default, not confirmed |
| Low confidence | Fewer than 3 reviews | Default, not confirmed |

## Open items (blocking or needed before live use)

1. **Date checks.** Need two values: the shopper's delivery deadline rule, and the maximum age of a price in hours. ShopSavvy returns a `timestamp` per offer, so freshness can be checked once the adapter maps it. The orchestrator currently logs "dates not defined yet".
2. **Review source.** Oxylabs is not connected. Until a review source exists, every product reports "no reviews found". Before using Oxylabs, confirm its terms allow this use of Amazon review data.
3. **Notifications.** Nothing is sent. The orchestrator logs "not connected". Needs a real notification channel.
4. **Persistence.** Job state lives in memory. A retry 3 hours later works only while the process is running. A real deployment needs a job store.
5. **Live source switch.** `python -m shopiq` still uses the synthetic source. Passing `ShopSavvySource()` to `Orchestrator` enables live search and prices, but no CLI flag exists yet.

## ShopSavvy facts (from its documentation, to verify live)

- Auth: `Authorization: Bearer <key>`. Keys start with `ss_live_`.
- Keyword search: `GET https://api.shopsavvy.com/v1/products/search?q=...&limit=...`
- Offers: `GET https://api.shopsavvy.com/v1/products/offers?ids=...` (up to 100 ids; retailer filter available).
- Offer fields: `price`, `retailer`, `availability` (`"in"`, `"out"`, or omitted), `timestamp`.
- Shipping: not documented. Always `None`.
- Currency: documented as USD only.
- The docs show two response shapes (plain array, and `{success, data, meta}`). The adapter accepts both.
- Search result field names are not confirmed. The adapter reads `id`, `name`, `brand`, and must be checked on the first live run.

## File map

```
shopiq/
  __main__.py            CLI (uses synthetic source)
  models.py              Product, Offer, Review, AgentResult, ProductReport, ShopReport
  sources.py             DataSource protocol, SyntheticSource (fake data)
  shopsavvy.py           ShopSavvy adapter (env key) + live smoke test
  scope.py               ScopedView and ToolNotAllowed
  orchestrator.py        Orchestrator: flow, checks, retries, merge
  agents/
    base.py              Agent base class
    research.py          Agent 1: search_products only
    price.py             Agent 2: get_offers only, cap rules
    quality.py           Agent 3: get_reviews only, passing products only
tests/
  test_orchestrator.py
  test_loop.py                     retries, gives up, no-data not retried
  test_research_agent.py           blueprint test case 1 (research step)
  test_price_and_quality_agents.py blueprint test cases 4, 5, 6 at agent level
  test_shopsavvy.py                adapter parsing, auth, no key leak
README.md
```

## How to run

```bash
cd shopiq
python -m unittest discover -s tests -v        # 66 tests, no network, no key needed
python -m shopiq "wireless headphones" --budget 300   # synthetic data

# Live, on your machine only, after setting the key:
export SHOPSAVVY_API_KEY=your_key              # Windows: $env:SHOPSAVVY_API_KEY="your_key"
python -m shopiq.shopsavvy "wireless headphones"
```

## Blueprint test cases (acceptance criteria)

1. **Happy path.** "wireless headphones", cap 200. One product at 199 USD with reviews ranks first. The other has no offer under the cap. One notification sent.
2. **Hard cap holds.** "wireless earbuds", every offer at 230 USD or more. Nothing matches. No retry scheduled.
3. **Transient failure.** Price times out on attempt 1, succeeds on attempt 2 three hours later. Research not re-run. Total failure gives one failure notice and no invented price.
4. **Cap boundary.** 200.00 USD included, 200.01 excluded.
5. **Non-USD excluded.** 150 EUR excluded, not converted.
6. **Reviews unavailable.** Price shown, quality reported as "no reviews", score uses price and availability only, no review score invented.

Cases 1 (research step), 4, 5 and 6 are covered by tests. Case 1 end to end, case 2 and case 3 need tests written against the orchestrator, and case 1 needs the notification stub asserted.

## Known issues and cleanup

- `research.py` has its own `SearchOnlyView`, duplicating `scope.ScopedView`. Unify on `ScopedView`.
- The orchestrator's notification log line has no `t+` prefix. Cosmetic.
- The browser prototype (artifact) duplicates the logic in JavaScript. Keep the Python version as the source of truth. Do not put API calls in the browser.

## Next tasks, in order

1. Add the missing orchestrator tests for blueprint cases 2 and 3 (end to end), and assert the notification stub is called.
2. Unify the scope helper (remove `SearchOnlyView` from `research.py`).
3. Add a live-source flag to the CLI (`--live`) that uses `ShopSavvySource`, and refuses to run without the env key.
4. When the user gives the date rules: add the delivery-deadline and price-freshness checks to the orchestrator, with tests.
5. Connect a review source only after the terms check (open item 2).
6. Replace the in-memory job record with a store only when the user confirms where jobs must survive restarts (open item 4).

Do not start any of these without the user's go-ahead on open items 1 and 2.

## Unattended watch wake (shadow mode, level 1)

Added from the Lesson 9 layer kit rules, applied directly (the kit zip was not supplied, so its three skills and templates are not used).

- Entry point: `python -m shopiq.wake [--input inbox/night1.csv] [--source mock|live] [--max-credits 30]`
- Input: CSV in `inbox/` with header `query,cap_usd`. Newest CSV is used when `--input` is not given.
- Memory: `state/seen.json` (last known in-cap offer per query and product), `state/events.json` (event ids already handled), `state/wakes.jsonl` (one record per wake).
- Output: `output/proposals/<wake>.json`, `output/digests/<wake>.md`, `output/alerts.log`. Nothing is sent, bought, booked or posted.
- Decision rules (code, not the model): new in-cap in-stock offer; price down 5% or more; a product that no longer fits; an agent error is escalated, and the last good state is kept.
- Limits: at most 3 orchestrator runs per wake; live credits capped by `--max-credits`; `model_cost_usd` is 0 because this runner calls no model.
- Kill switch: create `control/PAUSE` (delete it to resume). The wake stops before its next run.
- Duplicates: unchanged known offers and already-handled events are counted and skipped.
- Sample nights: `nights/night1.csv` to `night4.csv`. Night 2 repeats night 1 (all duplicates); night 4 has two bad rows (quarantined).
- Not built: the Autopilot GUI tab, notifications, and a scheduler. A scheduled run can call the command above (for example with Windows Task Scheduler).
- Tests: `tests/test_wake.py`.

## Public watch page (Render)

- Entry point: `python -m shopiq.web`. Serves a read-only page on `$PORT` (default 8000) and runs a mock wake every `WAKE_EVERY_HOURS` (default 3).
- Storage: set `SHOPIQ_HOME` to a folder that persists. On Render's free plan, files reset on restart and the service sleeps when idle, so the wake only runs while the service is awake.
- The page shows the wake log, the latest digest and alerts. It never changes data, sends or buys anything.
- Search: `/search` runs the full orchestration (research, price, quality, merge) on SYNTHETIC data only. It is off unless `SEARCH_PASSWORD` is set, and each search needs that password (constant-time check). Live ShopSavvy is not reachable from the public page.
- Data: mock only.
