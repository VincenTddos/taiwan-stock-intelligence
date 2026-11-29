"""A symbol with no size control must not poison its whole cross-section.

On real data, ETFs and companies outside the register have no market cap. The
size residual for them was NaN, polars carried the NaN into the cross-section's
mean and standard deviation, and every symbol's z-score became NaN — so the
size-neutralised momentum factors had no observations at all (2026-11-29).
"""

from __future__ import annotations

import math

import polars as pl

from app.quant.factors import REGISTRY, pipeline
from app.quant.factors.spec import Neutralisation


def test_symbols_without_size_drop_out_and_the_rest_still_score():
    n = 40
    raw = pl.Series("raw", [float(i) for i in range(n)])
    size = pl.Series("size", [None, None] + [float(10 + (i % 7)) for i in range(2, n)])

    spec = REGISTRY["momentum_12_1"]
    assert Neutralisation.SIZE in spec.neutralize
    out = pipeline.process_cross_section(raw, spec, size=size)

    z = out["zscore"].to_list()
    assert z[0] is None and z[1] is None, "no size, no size-neutral score"
    scored = [v for v in z[2:] if v is not None]
    assert len(scored) == n - 2
    assert all(math.isfinite(v) for v in scored)


def test_residual_has_nulls_not_nans():
    values = pl.Series("v", [1.0, 2.0, 3.0, 4.0, 5.0])
    control = pl.Series("c", [None, 1.0, 2.0, 4.0, 3.0])
    out = pipeline._residualise(values, control)
    assert out.null_count() == 1
    assert out.is_nan().sum() == 0
