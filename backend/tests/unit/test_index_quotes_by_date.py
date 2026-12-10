"""Dated index closes (RWD MI_INDEX, type=IND) — contract tests.

Recorded verbatim on 2026-12-10 for 2026-08-14 (the session every other fixture
covers, so the dated and snapshot endpoints can be checked against each other)
and 2016-01-04 (the first session of the history the quant engine now needs:
beta, idiosyncratic volatility and relative strength all read TAIEX).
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
FIRST = date(2016, 1, 4)


def load(name: str):  # type: ignore[no-untyped-def]
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def parse(day: date):  # type: ignore[no-untyped-def]
    return twse.parse_index_quotes_by_date(load(f"mi_index_ind_{day:%Y%m%d}.json"), day)


class TestDatedIndexContract:
    def test_every_index_table_in_one_response(self):
        records, errors = parse(SESSION)
        assert not errors
        assert len(records) == 267, "the same 267 the OpenAPI snapshot returns"
        assert len({r["index_code"] for r in records}) == 267
        assert all(r["trading_date"] == SESSION for r in records)

    def test_history_has_the_indices_that_existed_then(self):
        records, errors = parse(FIRST)
        assert not errors
        assert len(records) == 95
        taiex = next(r for r in records if r["index_code"] == "TAIEX")
        assert taiex["close"] == Decimal("8114.26")
        assert taiex["change"] == Decimal("-223.80")
        assert taiex["change_pct"] == Decimal("-2.68")

    def test_agrees_with_the_snapshot_for_the_same_session(self):
        dated = {r["index_code"]: r for r in parse(SESSION)[0]}
        snapshot, _ = twse.parse_index_quotes(load("mi_index_1150814.json"))
        assert snapshot
        for snap in snapshot:
            mine = dated[snap["index_code"]]
            for field in ("index_name", "index_type", "close", "change", "change_pct"):
                assert mine[field] == snap[field], (snap["index_code"], field)

    def test_record_shape_matches_the_snapshot(self):
        dated, _ = parse(SESSION)
        snapshot, _ = twse.parse_index_quotes(load("mi_index_1150814.json"))
        assert set(dated[0]) == set(snapshot[0])

    def test_the_html_sign_is_read(self):
        """`<p style ='color:green'>-</p>` is the sign. Lose it and every
        decline becomes a rise — the TAIEX bug normalize.parse_change exists for."""
        payload = load("mi_index_ind_20160104.json")
        green = sum(
            1
            for t in payload["tables"]
            if (t.get("fields") or [""])[0] in ("指數", "報酬指數")
            for row in t["data"]
            if "-" in row[2]
        )
        records, _ = parse(FIRST)
        assert sum(1 for r in records if r["change"] is not None and r["change"] < 0) == green

    def test_closed_day_is_no_data(self):
        with pytest.raises(ProviderError) as exc:
            twse.parse_index_quotes_by_date(
                {"stat": "很抱歉，沒有符合條件的資料!"}, date(2026, 8, 15)
            )
        assert exc.value.kind is ProviderErrorKind.NO_DATA

    def test_answer_for_another_date_is_refused(self):
        with pytest.raises(ProviderError) as exc:
            twse.parse_index_quotes_by_date(load("mi_index_ind_20260814.json"), date(2026, 8, 13))
        assert exc.value.kind is ProviderErrorKind.SCHEMA_CHANGED


class TestDatedIndexRequest:
    async def test_a_named_session_uses_the_dated_endpoint(self):
        provider = twse.TWSEProvider()
        await provider._rwd.aclose()
        provider._rwd = ReplayFetcher(  # type: ignore[assignment]
            source="TWSE",
            recordings={"/afterTrading/MI_INDEX": "mi_index_ind_20160104.json"},
        )
        try:
            result = await provider.get_market_index(trading_date=FIRST)
        finally:
            await provider.aclose()

        assert result.metadata.params["type"] == "IND"
        assert result.metadata.params["date"] == "20160104"
        assert len(result.records) == 95
