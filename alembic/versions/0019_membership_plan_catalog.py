"""Add configurable clinic membership plans and term metadata."""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy import inspect

from alembic import op

revision = "0019_membership_plan_catalog"
down_revision = "0018_owner_activation_tokens"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)
    if not inspector.has_table("dental_membership_plans"):
        op.create_table(
            "dental_membership_plans",
            sa.Column("id", sa.String(80), primary_key=True),
            sa.Column("name", sa.String(120), nullable=False),
            sa.Column("amount_inr", sa.Integer(), nullable=False),
            sa.Column("duration_days", sa.Integer(), nullable=False),
            sa.Column("features_json", sa.Text(), nullable=False, server_default="[]"),
            sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("created_at", sa.Text(), nullable=False),
            sa.Column("updated_at", sa.Text(), nullable=False),
            sa.CheckConstraint("amount_inr >= 0", name="ck_membership_plan_amount_nonnegative"),
            sa.CheckConstraint("duration_days > 0", name="ck_membership_plan_duration_positive"),
        )
    if inspector.has_table("dental_membership_orders"):
        columns = {item["name"] for item in inspect(bind).get_columns("dental_membership_orders")}
        if "duration_days" not in columns:
            op.add_column("dental_membership_orders", sa.Column("duration_days", sa.Integer(), nullable=True))
        if "plan_name" not in columns:
            op.add_column("dental_membership_orders", sa.Column("plan_name", sa.String(120), nullable=True))
    indexes = {item["name"] for item in inspect(bind).get_indexes("dental_membership_plans")}
    if "idx_dental_membership_plans_active" not in indexes:
        op.create_index(
            "idx_dental_membership_plans_active",
            "dental_membership_plans",
            ["active", "amount_inr"],
        )

    plans = sa.table(
        "dental_membership_plans",
        sa.column("id", sa.String), sa.column("name", sa.String),
        sa.column("amount_inr", sa.Integer), sa.column("duration_days", sa.Integer),
        sa.column("features_json", sa.Text), sa.column("active", sa.Boolean),
        sa.column("created_at", sa.Text), sa.column("updated_at", sa.Text),
    )
    now = "0"
    features = '["Appointments and patient records", "Dental chart and periodontogram", "Treatment planning", "Doctor clinical workspace", "Clinic staff roles"]'
    seed = []
    for tier, name, monthly in (("clinic", "Clinic", 4999), ("enterprise", "Enterprise", 9999)):
        for term, label, days in (("monthly", "Monthly", 30), ("quarterly", "Quarterly", 90), ("half_yearly", "Half-yearly", 180), ("annual", "Annual", 365)):
            plan_id = tier if term == "monthly" else f"{tier}-{term}"
            plan_name = f"{name} · {label}"
            amount = monthly * {30: 1, 90: 3, 180: 6, 365: 12}[days]
            seed.append({"id": plan_id, "name": plan_name, "amount_inr": amount, "duration_days": days, "features_json": features, "active": True, "created_at": now, "updated_at": now})
    for row in seed:
        exists = bind.execute(sa.text("SELECT 1 FROM dental_membership_plans WHERE id=:id"), {"id": row["id"]}).first()
        if not exists:
            op.bulk_insert(plans, [row])


def downgrade() -> None:
    # Forward-only: preserve membership catalog and payment history.
    pass
