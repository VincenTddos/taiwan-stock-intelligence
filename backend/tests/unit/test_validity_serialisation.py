"""A factor's report card must always be storable.

The first validation over years of real data (2026-11-29) produced a NaN
metric, and PostgreSQL refused the JSON for the whole batch — every verdict
was lost because one bucket was empty.
"""

from __future__ import annotations

import json

from app.quant.factors.validation import FactorValidity, Verdict


def test_nan_and_infinite_metrics_become_null():
    report = FactorValidity(
        factor="x",
        verdict=Verdict.RESEARCH_ONLY,
        dates=100,
        mean_symbols=float("nan"),
        ic=float("nan"),
        ic_ir=float("inf"),
        quantile_returns=[0.01, float("nan"), -0.02],
        spread_t_stat=float("-inf"),
    )
    payload = report.as_dict()
    json.dumps(payload, allow_nan=False)  # PostgreSQL's JSON has no NaN either
    assert payload["ic"] is None
    assert payload["ic_ir"] is None
    assert payload["spread_t_stat"] is None
    assert payload["mean_symbols"] is None
    assert payload["quantile_returns"] == [0.01, None, -0.02]


def test_finite_metrics_are_rounded_not_dropped():
    payload = FactorValidity(
        factor="x", verdict=Verdict.PASS, ic=0.0305214999, quantile_returns=[0.0123456789]
    ).as_dict()
    assert payload["ic"] == 0.030521
    assert payload["quantile_returns"] == [0.012346]
