# ADR-032 — An ex-rights event known only by its reference prices is adjusted by them

- **Status**: Accepted (decision approved by the owner on 2026-11-29)
- **Date**: 2026-11-29
- **Phase**: 3 (adjustment), needed by factor validation and Phase 6 backtests
- **Amends**: ADR-023. The coverage rule is not relaxed for any other source.

## Decision

1. TWT49U `權` and `權息` rows are stored as a new action type,
   `EX_RIGHTS_REFERENCE`. The row carries the exchange's own 除權息前收盤價
   and 除權息參考價. No stock ratio, subscription ratio or cash is inferred
   from them.
2. For a day whose only statement of an ex-rights event is such a row, the
   adjustment factor is `參考價 / 前收盤價`, the ratio the exchange itself
   published. Cash is included in that ratio, because `權息` is one combined
   figure. Any cash row for the same day carries a factor of 1.
3. Where the same event is also known decomposed (TWT48U_ALL), the
   decomposition is computed as before, and the reference ratio is the
   reconciliation check on it. If the decomposition cannot be resolved, or
   misses the published ratio by more than the reconciliation tolerance
   (30 bps), the published ratio replaces it. The substitution is recorded on
   the day (`DayFactor.substituted`) and listed by `adjust`.

   Measured on the first whole-market run (2024-01-02 → 2026-11-27, 2,831
   ex-dates):
   - Three rights issues still had no subscription price in the forecast long
     after going ex: 3016 on 2026-08-27, 4977 on 09-01 and 6533 on 09-07. They
     blocked their symbols.
   - 2614 on 2026-10-06 was forecast as NT$0.40 cash plus 0.08 shares, which
     implies a reference of 17.31. The exchange published 16.13, a miss of
     734 bps.

   The forecast describes an event before it happens; the reference is what
   the exchange computed when it did.
4. For adjustment coverage, a source that declares `EX_RIGHTS_REFERENCE`
   satisfies the `STOCK_DIVIDEND` and `RIGHTS_ISSUE` requirements
   (`COVERED_BY_REFERENCE`). Nothing else changes: `CASH_DIVIDEND` and
   `CAPITAL_REDUCTION` still need their own coverage. A dividends-only source
   still opens nothing.
5. The same event reported by two sources counts once. Rows of one kind that
   agree on their terms keep one row; the other carries a factor of 1. Rows
   that disagree block the day.

## Context

ADR-023 refuses an adjusted series until every price-affecting action class
has been searched for over the window. TWT49U is the only source with history,
and it publishes stock dividends and rights issues as one combined
`權值+息值`, so it could not claim either class. The forecast table can, but
only from the day it is fetched onward. The result, measured on 2026-11-29:
**all 1,100 listed symbols were refused for any window before 2026-08-19**,
and the 2,044 historical `權`/`權息` rows sat in quarantine as
"undecomposable". Factor validation and any backtest would therefore have run
on raw prices, where every ex-dividend gap reads as a loss. Taiwanese ex-dates
cluster in Q3, so that bias has calendar structure. That was the reason for
ADR-023 in the first place.

The decomposition is not needed for a return series. An adjustment needs
only the event's price effect, and the exchange prints that next to every
event. This is also how Taiwanese vendors build adjusted series.

### Evidence that TWT49U lists every stock dividend and rights issue

The 2026-08-17 forecast snapshot (TWT48U_ALL) decomposed 8 stock-dividend and
rights events that went ex by 2026-08-20. Fetched live on 2026-11-29, TWT49U
lists **all 8** as `權` or `權息` rows. Three of them are rights issues
(6698, 6225, 4764).

For 6698 (rights issue, 0.076002 new shares per share at NT$25.5), the
exchange's formula from the forecast terms gives a reference of 31.03. TWT49U
published 31.02, which is within one tick.

### History

Measured live on 2026-11-29:

- TWT49U answers for 2016: 734 rows, of which 599 are `息`, 101 `權息` and
  34 `權`.
- TWTAUU answers for 2016, 2017 and 2018: 33, 37 and 34 rows.

Both providers' `history_starts` move from 2019 to 2016. Earlier years were not
probed, so nothing earlier is claimed.

### The double count found on the way

The natural key includes the source. The forecast and results tables can
therefore each store the same cash dividend, and `compute_day_factor` summed
them. On 2026-11-29, **53 symbol-days** were stored that way. One example is
00690 on 2026-08-18: NT$2.19 from both sources, adjusted as NT$4.38.
Decision 5 fixes this.

## Alternatives considered

- **Back-solve the stock ratio from the combined figure.** With cash known
  from elsewhere, `權值` can sometimes be turned into a ratio. It cannot tell a
  stock dividend from a rights issue without the subscription price, so the
  result would be a fabricated term in the record. Rejected.
- **MOPS 股利分派 for decomposed history.** This is the better long-term
  source for *what an event was*, and remains open. It is not needed to know
  *what it did to the price*.
- **Keep the guard and validate on raw prices, labelled RAW.** Honest, but the
  verdicts would still be biased by every dividend. A label does not remove a
  bias from an IC.

## Consequences

- Adjusted series become possible back to the start of corporate action
  coverage, once corporate actions are re-ingested from 2016. The re-ingest
  promotes the quarantined `權` rows to actions.
- An `EX_RIGHTS_REFERENCE` row cannot be explained as "a 10% stock dividend".
  It can be explained as "the exchange restated the price from X to Y". The
  stored per-row factor says exactly that.
- A day whose two sources disagree on a dividend now blocks its symbol, where
  before it silently used the sum. This is visible in `adjust` output as
  `unresolved`.
- Migration 0009 widens the `action_type` CHECK. Its downgrade refuses while
  such rows exist rather than deleting them.

## Revisit when

A decomposed historical source (MOPS) is added. The reference ratio then
becomes the check for every event rather than the factor for some.
