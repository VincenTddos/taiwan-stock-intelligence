"""Dated whole-market closing quotes (RWD MI_INDEX, ALLBUT0999) — contract tests.

Run against verbatim recordings made 2026-11-29 (ADR-031):

* 2026-08-14 — the session every other fixture covers, so the two whole-market
  endpoints can be checked against each other.
* 2026-08-15 — a Saturday; the exchange's own "no data" answer.
* 2018-03-31 — a Saturday make-up session that really traded. A calendar that
  assumed "weekends are closed" would have quarantined it.
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from app.providers import twse
from app.providers.base import ProviderError, ProviderErrorKind
from app.providers.replay import ReplayFetcher

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "twse"
SESSION = date(2026, 8, 14)


def load(name: str):  # type: ignore[no-untyped-def]
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def parse(day: date):  # type: ignore[no-untyped-def]
    return twse.parse_daily_quotes_by_date(load(f"mi_index_allbut0999_{day:%Y%m%d}.json"), day)


class TestDatedQuotesContract:
    def test_whole_market_in_one_response(self):
        records, errors = parse(SESSION)
        assert not errors
        assert len(records) == 1378
        assert all(r["trading_date"] == SESSION for r in records)
        assert len({r["symbol"] for r in records}) == 1378

    def test_no_warrants(self):
        """ALLBUT0999 is the exchange's own "no warrants" selector (ADR-030):
        warrant codes are six characters starting 03-08."""
        records, _ = parse(SESSION)
        assert not [
            r["symbol"]
            for r in records
            if len(r["symbol"]) == 6 and r["symbol"][:2] in {"03", "04", "05", "06", "07", "08"}
        ]

    def test_agrees_with_the_snapshot_for_the_same_session(self):
        """Two exchange endpoints, one session: every field the pipeline stores
        must match for every symbol both carry."""
        dated = {r["symbol"]: r for r in parse(SESSION)[0]}
        snapshot, _ = twse.parse_stock_day_all(load("stock_day_all_1150814.json"))
        assert snapshot, "snapshot fixture is empty"
        fields = ("open", "high", "low", "close", "volume", "turnover", "trade_count")
        for snap in snapshot:
            mine = dated[snap["symbol"]]
            for field in fields:
                assert mine[field] == snap[field], (snap["symbol"], field)
            if mine["note"] != "NOT_COMPARABLE":
                assert mine["change"] == snap["change"], snap["symbol"]

    def test_the_dated_quotes_keep_the_ex_dividend_marker_the_snapshot_drops(self):
        """00401A went ex-dividend on 2026-08-14 (NT$0.121, TWSE_EXRIGHT_RESULTS).
        The dated quotes mark the change `X` — not comparable to the previous
        close. The snapshot reports `0.0000`, a flat day that did not happen.
        Only the dated endpoint lets the pipeline store NULL instead of 0."""
        dated = {r["symbol"]: r for r in parse(SESSION)[0]}
        snapshot = {
            r["symbol"]: r for r in twse.parse_stock_day_all(load("stock_day_all_1150814.json"))[0]
        }
        assert dated["00401A"]["note"] == "NOT_COMPARABLE"
        assert dated["00401A"]["change"] is None
        assert snapshot["00401A"]["change"] == Decimal("0")
        assert snapshot["00401A"]["note"] is None

    def test_record_shape_matches_the_snapshot(self):
        dated, _ = parse(SESSION)
        snapshot, _ = twse.parse_stock_day_all(load("stock_day_all_1150814.json"))
        assert set(dated[0]) == set(snapshot[0])

    def test_sign_lives_in_an_html_column(self):
        """`<p style= color:green>-</p>` is the sign. Lose it and every decline
        becomes a rise (the TAIEX bug, normalize.parse_change)."""
        records, _ = parse(SESSION)
        table = next(
            t
            for t in load("mi_index_allbut0999_20260814.json")["tables"]
            if "證券代號" in (t.get("fields") or [])
        )
        sign_at = table["fields"].index("漲跌(+/-)")
        green = sum(1 for row in table["data"] if "-" in row[sign_at])
        assert green == 854
        declines = [r for r in records if r["change"] is not None and r["change"] < 0]
        # Every green sign with a non-zero magnitude is a decline, and nothing else is.
        assert len(declines) == sum(
            1
            for row in table["data"]
            if "-" in row[sign_at] and Decimal(row[sign_at + 1].replace(",", "")) != 0
        )
        assert next(r for r in records if r["symbol"] == "00404A")["change"] == Decimal("-0.06")

    def test_x_means_not_comparable_not_flat(self):
        records, _ = parse(SESSION)
        marked = [r for r in records if r["note"] == "NOT_COMPARABLE"]
        assert len(marked) == 8
        assert all(r["change"] is None for r in marked)

    def test_untraded_security_has_null_prices_not_zero(self):
        records, _ = parse(SESSION)
        untraded = [r for r in records if r["volume"] == 0]
        assert untraded
        assert all(r["close"] is None and r["open"] is None for r in untraded)

    def test_closed_day_is_no_data(self):
        with pytest.raises(ProviderError) as exc:
            parse(date(2026, 8, 15))
        assert exc.value.kind is ProviderErrorKind.NO_DATA

    def test_answer_for_another_date_is_refused(self):
        """Stamping a response with the requested date when the exchange says it
        answered for a different one is the error the calendar guard exists for."""
        with pytest.raises(ProviderError) as exc:
            twse.parse_daily_quotes_by_date(
                load("mi_index_allbut0999_20260814.json"), date(2026, 8, 13)
            )
        assert exc.value.kind is ProviderErrorKind.SCHEMA_CHANGED

    def test_saturday_make_up_session_traded(self):
        records, errors = parse(date(2018, 3, 31))
        assert not errors
        assert len(records) == 1046
        assert date(2018, 3, 31).weekday() == 5

    def test_table_found_by_columns_not_position(self):
        payload = load("mi_index_allbut0999_20260814.json")
        payload["tables"].reverse()
        records, _ = twse.parse_daily_quotes_by_date(payload, SESSION)
        assert len(records) == 1378

    def test_missing_table_is_a_schema_change(self):
        payload = load("mi_index_allbut0999_20260814.json")
        payload["tables"] = [
            t for t in payload["tables"] if "證券代號" not in (t.get("fields") or [])
        ]
        with pytest.raises(ProviderError) as exc:
            twse.parse_daily_quotes_by_date(payload, SESSION)
        assert exc.value.kind is ProviderErrorKind.SCHEMA_CHANGED


class TestDatedQuotesRequest:
    async def test_a_named_session_uses_the_dated_endpoint(self):
        """The real provider, transport swapped for the recording."""
        provider = twse.TWSEProvider()
        await provider._rwd.aclose()
        provider._rwd = ReplayFetcher(  # type: ignore[assignment]
            source="TWSE",
            recordings={"/afterTrading/MI_INDEX": "mi_index_allbut0999_20260814.json"},
        )
        try:
            result = await provider.get_daily_prices(trading_date=SESSION)
        finally:
            await provider.aclose()

        assert result.metadata.params["type"] == "ALLBUT0999"
        assert result.metadata.params["date"] == "20260814"
        assert result.metadata.data_as_of == SESSION
        assert len(result.records) == 1378

    async def test_the_dated_endpoint_is_paced_separately_and_slowly(self):
        provider = twse.TWSEProvider()
        try:
            rwd = provider._rwd.rate_limit
            assert rwd.min_interval_ms >= twse.RWD_MIN_INTERVAL_MS == 3000
            assert rwd.max_concurrency == 1
            assert rwd.source != provider._openapi.rate_limit.source
        finally:
            await provider.aclose()
