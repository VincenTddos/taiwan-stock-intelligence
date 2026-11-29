# ADR-031 — History comes from the dated whole-market quotes, and they establish the calendar

- **Status**: Accepted
- **Date**: 2026-11-29
- **Phase**: 2 (the 10-year backfill, PHASE_2_REPORT L1), needed by Phase 3 factor validation and everything after it

## Decision

1. A whole-market session on a named date is fetched from the exchange's dated
   closing quotes, `www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?date=YYYYMMDD&type=ALLBUT0999`
   — one request per session. Per-symbol `STOCK_DAY` stays for single-symbol
   work. The OpenAPI snapshot `STOCK_DAY_ALL` stays for "the latest session".
2. For years the published holiday schedule no longer covers, the trading
   calendar is **established from those same responses** during the backfill
   (`backfill --dataset daily_prices --observe-calendar`). If the exchange
   published closing quotes for a date, it was a trading day. If it answered
   "no data", the day was closed. These rows carry `source = TWSE_OBSERVED`.
3. Monday to Saturday are requested. Sundays are not; they get a closed row
   that says it is an assumption.
4. Where a calendar row already exists (a year built from the published
   schedule), an observation corroborates it and never replaces it, with one
   exception: published quotes reopen a day the schedule had closed. That rule
   already applies in `verify_against_observations`.
5. Requests to `www.twse.com.tw` are spaced at least 3 s apart
   (`RWD_MIN_INTERVAL_MS`). They have their own rate-limit bucket, separate
   from the OpenAPI snapshots.

## Context

The holiday endpoint serves only the schedule the exchange currently
publishes. This was measured live on 2026-11-23, when it had already rolled
over to 2027 (commit `5d4d3a1`, `ScheduleYearMismatch`). So a
calendar for 2016–2025 cannot come from it. Without a calendar the backfill has
nothing to iterate: `plan_units` is calendar-driven, and the ingestion guard
quarantines every record whose date has no calendar row (CAL00). That is why
the data-ops report showed 2,194 CAL00 rejections.

The only whole-market path the provider had for a past date was per symbol per
month (`STOCK_DAY`): about 1,000 symbols × 120 months ≈ 120,000 requests for
ten years. The dated `MI_INDEX` returns the exchange's own 每日收盤行情 for
every listed stock and ETF in one response.

Measured live on 2026-11-29 (all from the owner's machine):

| date | weekday | answer |
|---|---|---|
| 2016-01-04 | Mon | OK, 939 securities, ~2 s |
| 2016-06-04 | **Sat** | OK, 951 securities |
| 2017-02-18 | **Sat** | OK, 989 securities |
| 2018-03-31 | **Sat** | OK, 1,046 securities |
| 2026-08-14 | Fri | OK, 1,378 securities, 248 KB |
| 2026-08-15 | Sat | `stat` = 很抱歉，沒有符合條件的資料! |

The Saturdays are the reason for decision 3. Make-up Saturday sessions really
traded. A calendar that assumed "weekends are closed", like `build_year` does
for schedule years, would have quarantined three real sessions in this sample
alone.

For 2026-08-14, the dated response agrees field for field with the
`STOCK_DAY_ALL` snapshot on every symbol both carry: open, high, low, close,
change, volume, turnover and trade count (`test_daily_quotes_by_date.py`).

### Alternatives considered

- **Third-party datasets (FinMind, GitHub CSV dumps, Kaggle/Mendeley):**
  - FinMind's free tier serves one symbol per request, at 600 to 1,500 requests
    per hour. A whole-market date query needs a paid tier.
  - The public CSV collections examined have no stated licence, or cover a
    handful of firms or about two years.
  - All of them are copies of this same exchange data. Using them would add a
    provenance hop and a licence question, and save nothing over going to the
    source.
- **Probe every day including Sundays:** about 520 more requests over ten
  years, to confirm something no observed date contradicts. Rejected for now.
  The Sunday rows are labelled as an assumption, so this can be revisited
  without ambiguity.
- **A separate calendar pass before the price backfill:** this doubles the
  requests, because the same response answers both questions.

## Consequences

- Ten years of whole-market daily prices is about 3,100 requests (Mon–Sat,
  minus days already known closed). At 3 s spacing that is about 2.6 hours.
  The backfill is checkpointed and resumes where it stopped.
- An observed calendar cannot tell an unannounced closure from an exchange-side
  gap. Neither can a published one. A day the schedule says was open but which
  returns no data is left open and logged (`trading_calendar_observation_conflict`).
  It is not silently closed.
- The universe is the exchange's `ALLBUT0999`: stocks, ETFs and other
  instruments, but no warrants or callable bull/bear contracts. This is the
  same universe as institutional flow (ADR-030). TPEx (上櫃) is not covered by
  this endpoint, and the platform does not ingest TPEx yet.
- The dated quotes carry the exchange's "not comparable" marker (`X`) on
  ex-rights and ex-dividend days, and the OpenAPI snapshot does not. On
  2026-08-14, 00401A went ex-dividend (NT$0.121): the dated response marks it
  `X`, while the snapshot reports a change of `0.0000`. That is a flat day
  which did not happen. Sessions ingested through the dated path store
  `change = NULL` with `note = NOT_COMPARABLE`. Snapshot-ingested sessions
  before this change may hold a 0 on such days.
- A dated request for "today" before the exchange publishes returns NO_DATA.
  It does not return yesterday's data.
- 3 s is a conservative choice, not a published limit; the exchange publishes
  none. If the exchange starts refusing, the backfill aborts after 10
  consecutive failures (`MAX_CONSECUTIVE_FAILURES`) instead of continuing to
  call it.
