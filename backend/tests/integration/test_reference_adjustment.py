"""Ex-rights events adjusted by the exchange's own reference prices (ADR-032).

TWT49U lists every 權 / 權息 event with 除權息前收盤價 and 除權息參考價 but only a
combined 權值+息值, so the event cannot be split into stock dividend versus
rights issue. Its price effect is nevertheless exactly the published ratio, and
that is what these tests pin: the ratio is used where nothing decomposed is
known, the decomposition is used (and checked against the ratio) where it is,
and the same event reported by two sources is counted once.
"""

from __future__ import annotations

import json
import pathlib
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.models.market import CorporateAction, CorporateActionType, DailyPrice
from app.providers.twse_corporate_actions import parse_results
from app.services.adjustment_service import AdjustmentService
from app.services.corporate_action_service import (
    PRICE_AFFECTING,
    AdjustmentNotPermitted,
    CorporateActionCoverageService,
)

pytestmark = pytest.mark.integration

SYMBOL = "9998"
MARKET = "TWSE"
RESULTS = "TWSE_EXRIGHT_RESULTS"
FORECAST = "TWSE_EXRIGHT_FORECAST"
EX = date(2026, 8, 18)
FIXTURES = pathlib.Path(__file__).resolve().parents[1] / "fixtures" / "twse"
REF = CorporateActionType.EX_RIGHTS_REFERENCE


def _action(kind: CorporateActionType, *, id_: int, source: str = RESULTS, **fields: object):  # type: ignore[no-untyped-def]
    return CorporateAction(
        id=id_,
        symbol=SYMBOL,
        market=MARKET,
        action_type=str(kind),
        ex_date=fields.pop("ex_date", EX),
        announced_at=datetime(2026, 8, 1, tzinfo=UTC),
        source=source,
        **fields,
    )


class TestReferenceFactor:
    def test_a_lone_reference_event_moves_the_price_by_the_published_ratio(self, session):
        """6698 on 2026-08-18 (measured live): a 權 row, 31.45 → 31.02."""
        day = AdjustmentService(session).compute_day_factor(
            [
                _action(
                    REF,
                    id_=1,
                    reference_price_before=Decimal("31.45"),
                    reference_price_after=Decimal("31.02"),
                )
            ]
        )
        assert day.resolved
        assert day.factor == Decimal("31.02") / Decimal("31.45")
        assert day.components == {1: day.factor}
        assert day.reconciled is True

    def test_a_combined_cash_and_stock_event_is_not_double_counted(self, session):
        """權息 already contains the cash. A cash row for the same day from the
        forecast must not be subtracted a second time."""
        day = AdjustmentService(session).compute_day_factor(
            [
                _action(
                    REF,
                    id_=1,
                    reference_price_before=Decimal("59.40"),
                    reference_price_after=Decimal("55.14"),
                ),
                _action(
                    CorporateActionType.CASH_DIVIDEND,
                    id_=2,
                    source=FORECAST,
                    cash_dividend=Decimal("1.5"),
                ),
            ]
        )
        assert day.resolved
        assert day.factor == Decimal("55.14") / Decimal("59.40")
        assert day.components[2] == 1

    def test_the_decomposition_wins_and_the_reference_checks_it(self, session):
        """6698 again, with the forecast's terms: 0.076002 new shares per share
        at NT$25.5. The computed factor must land on the exchange's ratio."""
        day = AdjustmentService(session).compute_day_factor(
            [
                _action(
                    REF,
                    id_=1,
                    reference_price_before=Decimal("31.45"),
                    reference_price_after=Decimal("31.02"),
                ),
                _action(
                    CorporateActionType.RIGHTS_ISSUE,
                    id_=2,
                    source=FORECAST,
                    subscription_ratio=Decimal("0.076002"),
                    subscription_price=Decimal("25.5"),
                ),
            ]
        )
        assert day.resolved
        assert day.components[1] == 1, "the reference is the check, not a second factor"
        expected = (Decimal("31.45") + Decimal("0.076002") * Decimal("25.5")) / (
            Decimal("1.076002") * Decimal("31.45")
        )
        assert day.factor == expected
        assert day.reconciled is True, f"{day.residual_bps} bps"

    def test_an_unpriced_rights_issue_falls_back_to_the_published_ratio(self, session):
        """3016 on 2026-08-27 (DB, 2026-11-29): the forecast still had no
        subscription price, but the event had gone ex and TWT49U published
        102.00 → 101.80. The exchange's ratio stands in, and says so."""
        day = AdjustmentService(session).compute_day_factor(
            [
                _action(
                    REF,
                    id_=1,
                    reference_price_before=Decimal("102.00"),
                    reference_price_after=Decimal("101.80"),
                ),
                _action(
                    CorporateActionType.RIGHTS_ISSUE,
                    id_=2,
                    source=FORECAST,
                    subscription_ratio=Decimal("0.009966"),
                    subscription_price=None,
                ),
            ]
        )
        assert day.resolved
        assert day.factor == Decimal("101.80") / Decimal("102.00")
        assert day.substituted and "subscription price" in day.substituted
        assert day.components == {1: day.factor, 2: 1}

    def test_a_decomposition_that_misses_the_exchange_is_replaced(self, session):
        """2614 on 2026-10-06: the forecast said NT$0.40 cash and 0.08 shares,
        which implies (19.10 − 0.40) / 1.08 = 17.31. The exchange published
        16.13 — 734 bps away. The published ratio is what the market used."""
        day = AdjustmentService(session).compute_day_factor(
            [
                _action(
                    REF,
                    id_=1,
                    reference_price_before=Decimal("19.10"),
                    reference_price_after=Decimal("16.13"),
                ),
                _action(
                    CorporateActionType.CASH_DIVIDEND,
                    id_=2,
                    source=FORECAST,
                    cash_dividend=Decimal("0.40"),
                ),
                _action(
                    CorporateActionType.STOCK_DIVIDEND,
                    id_=3,
                    source=FORECAST,
                    stock_dividend=Decimal("0.08"),
                ),
            ]
        )
        assert day.resolved
        assert day.factor == Decimal("16.13") / Decimal("19.10")
        assert day.substituted and "bps" in day.substituted
        product = Decimal(1)
        for share in day.components.values():
            product *= share
        assert product == day.factor

    def test_without_a_reference_an_unpriced_rights_issue_still_blocks(self, session):
        day = AdjustmentService(session).compute_day_factor(
            [
                _action(
                    CorporateActionType.RIGHTS_ISSUE,
                    id_=1,
                    source=FORECAST,
                    subscription_ratio=Decimal("0.009966"),
                    subscription_price=None,
                )
            ],
            prior_close=Decimal("102"),
        )
        assert not day.resolved
        assert day.substituted is None

    def test_disagreeing_reference_prices_block_the_day(self, session):
        day = AdjustmentService(session).compute_day_factor(
            [
                _action(
                    REF,
                    id_=1,
                    reference_price_before=Decimal("100"),
                    reference_price_after=Decimal("90"),
                ),
                _action(
                    REF,
                    id_=2,
                    source="ANOTHER",
                    reference_price_before=Decimal("100"),
                    reference_price_after=Decimal("80"),
                ),
            ]
        )
        assert not day.resolved


class TestOneEventTwoSources:
    def test_the_same_cash_dividend_from_two_sources_counts_once(self, session):
        """00690 on 2026-08-18 was stored by both the forecast and the results
        table (NT$2.19). Summing them adjusted for NT$4.38."""
        day = AdjustmentService(session).compute_day_factor(
            [
                _action(
                    CorporateActionType.CASH_DIVIDEND,
                    id_=1,
                    cash_dividend=Decimal("2.190000"),
                    reference_price_before=Decimal("80.20"),
                    reference_price_after=Decimal("78.01"),
                ),
                _action(
                    CorporateActionType.CASH_DIVIDEND,
                    id_=2,
                    source=FORECAST,
                    cash_dividend=Decimal("2.19"),
                ),
            ]
        )
        assert day.resolved
        assert day.factor == (Decimal("80.20") - Decimal("2.19")) / Decimal("80.20")
        assert day.reconciled is True
        product = Decimal(1)
        for share in day.components.values():
            product *= share
        assert product == day.factor

    def test_sources_that_disagree_on_the_dividend_block_the_day(self, session):
        day = AdjustmentService(session).compute_day_factor(
            [
                _action(CorporateActionType.CASH_DIVIDEND, id_=1, cash_dividend=Decimal("2.19")),
                _action(
                    CorporateActionType.CASH_DIVIDEND,
                    id_=2,
                    source=FORECAST,
                    cash_dividend=Decimal("2.50"),
                ),
            ],
            prior_close=Decimal("80"),
        )
        assert not day.resolved
        assert "disagree" in day.unresolved[0]


class TestAgainstTheRecording:
    def test_every_combined_row_in_the_recording_yields_its_published_ratio(self, session):
        payload = json.loads((FIXTURES / "twt49u_2026.json").read_text(encoding="utf-8"))
        records, _ = parse_results(payload)
        refs = [r for r in records if r["action_type"] is REF]
        assert refs
        svc = AdjustmentService(session)
        for n, rec in enumerate(refs):
            day = svc.compute_day_factor(
                [
                    _action(
                        REF,
                        id_=n + 1,
                        ex_date=rec["ex_date"],
                        reference_price_before=rec["reference_price_before"],
                        reference_price_after=rec["reference_price_after"],
                    )
                ]
            )
            assert day.resolved, (rec["symbol"], day.unresolved)
            assert day.factor == rec["reference_price_after"] / rec["reference_price_before"]


class TestCoverage:
    async def test_reference_coverage_stands_in_for_stock_dividends_and_rights(self, session):
        svc = CorporateActionCoverageService(session)
        for source, kinds in (
            (RESULTS, frozenset({CorporateActionType.CASH_DIVIDEND, REF})),
            ("REDUCTIONS", frozenset({CorporateActionType.CAPITAL_REDUCTION})),
        ):
            await svc.record(
                symbol="2885",
                market=MARKET,
                source=source,
                covered_from=date(2016, 1, 1),
                covered_to=date(2026, 12, 31),
                action_types=kinds,
                actions_found=0,
            )
        await session.commit()
        await svc.assert_adjustable(["2885"], date(2016, 1, 1), date(2026, 11, 27))

    async def test_cash_only_coverage_still_leaves_the_gap(self, session):
        """The concession is exactly one: a source that lists every ex-rights
        event's price effect. A dividends-only source still opens nothing."""
        svc = CorporateActionCoverageService(session)
        for source, kinds in (
            ("DIVIDENDS_ONLY", frozenset({CorporateActionType.CASH_DIVIDEND})),
            ("REDUCTIONS", frozenset({CorporateActionType.CAPITAL_REDUCTION})),
        ):
            await svc.record(
                symbol="2886",
                market=MARKET,
                source=source,
                covered_from=date(2016, 1, 1),
                covered_to=date(2026, 12, 31),
                action_types=kinds,
                actions_found=0,
            )
        await session.commit()
        with pytest.raises(AdjustmentNotPermitted, match="never searched for"):
            await svc.assert_adjustable(["2886"], date(2016, 1, 1), date(2026, 11, 27))


class TestAppliedSeries:
    async def test_a_reference_event_restates_the_bars_before_it(self, session):
        days = [date(2026, 8, d) for d in (14, 17, 18, 19)]
        for day in days:
            session.add(
                DailyPrice(
                    symbol=SYMBOL,
                    market=MARKET,
                    trading_date=day,
                    open=Decimal("31.45"),
                    high=Decimal("31.45"),
                    low=Decimal("31.45"),
                    close=Decimal("31.45"),
                    volume=1000,
                    source="TWSE",
                )
            )
        await CorporateActionCoverageService(session).record(
            symbol=SYMBOL,
            market=MARKET,
            source=RESULTS,
            covered_from=date(2026, 1, 1),
            covered_to=date(2026, 12, 31),
            action_types=PRICE_AFFECTING,
            actions_found=1,
        )
        session.add(
            _action(
                REF,
                id_=None,  # type: ignore[arg-type]
                reference_price_before=Decimal("31.45"),
                reference_price_after=Decimal("31.02"),
            )
        )
        await session.flush()

        report = await AdjustmentService(session).apply([SYMBOL], start=days[0], end=days[-1])
        assert report.blocked == []

        rows = {
            r.trading_date: r
            for r in (
                await session.execute(select(DailyPrice).where(DailyPrice.symbol == SYMBOL))
            ).scalars()
        }
        ratio = Decimal("31.02") / Decimal("31.45")
        for day in days[:2]:
            assert rows[day].adjust_factor == round(ratio, 10)
        for day in days[2:]:
            assert rows[day].adjust_factor == 1
