"""009 — allow EX_RIGHTS_REFERENCE corporate actions (ADR-032)

TWT49U lists every ex-rights event (權 / 權息) with the exchange's own before
and after reference prices, but as one combined 權值+息值 figure that cannot be
split into stock dividend versus rights issue. Until now those rows were
quarantined as undecomposable, which left every symbol's stock dividends and
rights issues outside any coverage window and blocked every historical
adjustment. They are now stored as their own action type, whose price effect
is the ratio the exchange published.

The downgrade refuses while such rows exist rather than deleting them: removing
them would silently turn adjusted history back into an unadjusted one.

Revision ID: 0009_ex_rights_reference
Revises: 0008_news
Create Date: 2026-11-29
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009_ex_rights_reference"
down_revision: str | None = "0008_news"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_BASE = (
    "'CASH_DIVIDEND','STOCK_DIVIDEND','SPLIT','REVERSE_SPLIT',"
    "'RIGHTS_ISSUE','CAPITAL_REDUCTION','PAR_VALUE_CHANGE'"
)


def upgrade() -> None:
    op.drop_constraint(
        op.f("ck_corporate_actions_action_type_allowed"), "corporate_actions", type_="check"
    )
    op.create_check_constraint(
        op.f("ck_corporate_actions_action_type_allowed"),
        "corporate_actions",
        f"action_type IN ({_BASE},'EX_RIGHTS_REFERENCE')",
    )


def downgrade() -> None:
    remaining = (
        op.get_bind()
        .execute(
            sa.text("SELECT count(*) FROM corporate_actions WHERE action_type = 'EX_RIGHTS_REFERENCE'")
        )
        .scalar_one()
    )
    if remaining:
        raise RuntimeError(
            f"{remaining} EX_RIGHTS_REFERENCE corporate actions exist; downgrading would "
            "have to delete them and un-adjust history. Remove them deliberately first."
        )
    op.drop_constraint(
        op.f("ck_corporate_actions_action_type_allowed"), "corporate_actions", type_="check"
    )
    op.create_check_constraint(
        op.f("ck_corporate_actions_action_type_allowed"),
        "corporate_actions",
        f"action_type IN ({_BASE})",
    )
