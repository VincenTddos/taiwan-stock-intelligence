"""Observed trading calendar (ADR-031), end to end through the real backfill.

The holiday endpoint serves only the schedule the exchange currently publishes,
so years before it cannot be built from a schedule. For those years the
calendar is established from the exchange's own dated whole-market quotes, in
the same pass that backfills the prices. These tests run that pass against
verbatim recordings through the replay provider.
"""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import func, select

from app.ingest import jobs
from app.models.market import DailyPrice, TradingCalendar
from app.models.ops import DataQuarantine
from app.services.backfill_service import BackfillService
from app.services.calendar_service import OBSERVED_SOURCE, TradingCalendarService

pytestmark = pytest.mark.integration


async def _observe(session, registry, start: date, end: date, key: str):  # type: ignore[no-untyped-def]
    provider = await registry.get(session, "TWSE")
    svc = BackfillService(session)
    cp = await svc.get_or_create(
        job_key=key, dataset="daily_prices", source="TWSE", range_start=start, range_end=end
    )

    async def fetch(p, day):  # type: ignore[no-untyped-def]
        return await p.get_daily_prices(trading_date=day)

    progress = await svc.run(cp, provider, fetch=fetch, observe_calendar=True)
    await session.commit()
    return svc, cp, progress


async def _cal_rejections(session) -> int:  # type: ignore[no-untyped-def]
    rows = (await session.execute(select(DataQuarantine.rule_ids))).scalars().all()
    return sum(1 for ids in rows if any(str(i).startswith("CAL") for i in ids))


class TestObservedCalendar:
    async def test_quotes_open_a_day_and_no_data_closes_one(
        self, session, registry, seeded_sources
    ):
        _, _, progress = await _observe(
            session, registry, date(2026, 8, 14), date(2026, 8, 16), "t:obs:week"
        )

        friday = await session.get(TradingCalendar, ("TWSE", date(2026, 8, 14)))
        assert friday.is_trading_day is True
        assert friday.source == OBSERVED_SOURCE
        assert friday.verified_by_volume is True
        assert friday.observed_symbol_count == 1378

        saturday = await session.get(TradingCalendar, ("TWSE", date(2026, 8, 15)))
        assert saturday.is_trading_day is False
        assert saturday.holiday_name == "週六"
        assert "no session" in (saturday.description or "")

        sunday = await session.get(TradingCalendar, ("TWSE", date(2026, 8, 16)))
        assert sunday.is_trading_day is False
        assert "not probed" in (sunday.description or "")

        assert progress.units_total == 2  # Friday and Saturday; Sunday is not requested
        assert progress.units_done == 1
        assert progress.units_skipped == 1

    async def test_prices_pass_the_calendar_guard_they_established(
        self, session, registry, seeded_sources
    ):
        _, _, progress = await _observe(
            session, registry, date(2026, 8, 14), date(2026, 8, 14), "t:obs:prices"
        )
        written = (
            await session.execute(
                select(func.count())
                .select_from(DailyPrice)
                .where(DailyPrice.trading_date == date(2026, 8, 14))
            )
        ).scalar_one()
        assert written == progress.records_written > 1300
        assert progress.records_written + progress.records_quarantined == 1378
        assert await _cal_rejections(session) == 0

    async def test_saturday_make_up_session_is_a_trading_day(
        self, session, registry, seeded_sources
    ):
        """2018-03-31 was a Saturday the market traded. "Weekends are closed"
        would have quarantined a real session's 1,046 quotes."""
        await _observe(session, registry, date(2018, 3, 31), date(2018, 3, 31), "t:obs:sat")
        svc = TradingCalendarService(session)
        assert await svc.is_trading_day(date(2018, 3, 31)) is True
        written = (
            await session.execute(
                select(func.count())
                .select_from(DailyPrice)
                .where(DailyPrice.trading_date == date(2018, 3, 31))
            )
        ).scalar_one()
        assert written > 1000
        assert await _cal_rejections(session) == 0

    async def test_published_schedule_is_corroborated_not_overwritten(
        self, session, registry, seeded_sources
    ):
        await jobs.ingest_trading_calendar(session, registry, year=2026)
        await session.commit()

        _, _, progress = await _observe(
            session, registry, date(2026, 8, 10), date(2026, 8, 16), "t:obs:published"
        )

        # Saturday and Sunday are already known closed: neither is requested.
        assert progress.units_total == 5
        confirmed = await session.get(TradingCalendar, ("TWSE", date(2026, 8, 14)))
        assert confirmed.is_trading_day is True
        assert confirmed.source != OBSERVED_SOURCE  # still the published row
        assert confirmed.verified_by_volume is True

        # No recording for 08-13: the schedule says open, the source says
        # nothing. That is left as it is — a gap and an unannounced closure
        # look the same from here.
        gap = await session.get(TradingCalendar, ("TWSE", date(2026, 8, 13)))
        assert gap.is_trading_day is True
        assert gap.verified_by_volume is False

    async def test_resume_does_not_re_request(self, session, registry, seeded_sources):
        provider = await registry.get(session, "TWSE")
        svc = BackfillService(session)
        cp = await svc.get_or_create(
            job_key="t:obs:resume",
            dataset="daily_prices",
            source="TWSE",
            range_start=date(2026, 8, 14),
            range_end=date(2026, 8, 15),
        )
        calls: list[date] = []

        async def fetch(p, day):  # type: ignore[no-untyped-def]
            calls.append(day)
            return await p.get_daily_prices(trading_date=day)

        await svc.run(cp, provider, fetch=fetch, observe_calendar=True, max_units=1)
        await svc.run(cp, provider, fetch=fetch, observe_calendar=True)
        await session.commit()
        assert calls == [date(2026, 8, 14), date(2026, 8, 15)]
