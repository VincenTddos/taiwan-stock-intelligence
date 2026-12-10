"""Index history through the real backfill, on recorded exchange responses.

Beta, idiosyncratic volatility and relative strength read TAIEX. With index
quotes only from 2026-08, the first validation over years of prices
(2026-11-29) reported all three as INSUFFICIENT_DATA. The dated index closes
give one request per session, calendar-driven like every other backfill.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.ingest import jobs
from app.models.market import IndexQuote
from app.services.backfill_service import BackfillService

pytestmark = pytest.mark.integration


@pytest.fixture
async def calendar_ready(session, registry, seeded_sources):
    await jobs.ingest_trading_calendar(session, registry, year=2026)
    await session.commit()


async def test_a_week_of_index_history(session, registry, calendar_ready):
    provider = await registry.get(session, "TWSE")
    svc = BackfillService(session)
    cp = await svc.get_or_create(
        job_key="t:index",
        dataset="index_quotes",
        source="TWSE",
        range_start=date(2026, 8, 10),
        range_end=date(2026, 8, 16),
    )

    async def fetch(p, day):  # type: ignore[no-untyped-def]
        return await p.get_market_index(trading_date=day)

    progress = await svc.run(cp, provider, fetch=fetch)
    await session.commit()

    # Five calendar trading days; only 2026-08-14 has a recording, and a day
    # without one has no data — exactly as a closed session has none.
    assert progress.units_total == 5
    assert progress.units_done == 1
    assert progress.units_skipped == 4
    assert progress.units_failed == 0

    count = (
        await session.execute(
            select(func.count())
            .select_from(IndexQuote)
            .where(IndexQuote.trading_date == date(2026, 8, 14))
        )
    ).scalar_one()
    assert count == 267

    taiex = (
        await session.execute(
            select(IndexQuote).where(
                IndexQuote.index_code == "TAIEX", IndexQuote.trading_date == date(2026, 8, 14)
            )
        )
    ).scalar_one()
    assert taiex.close == Decimal("45811.01")
    assert taiex.change == Decimal("-210.47")
