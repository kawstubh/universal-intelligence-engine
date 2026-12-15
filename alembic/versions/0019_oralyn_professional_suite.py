"""Oralyn Professional clinic operations foundation.

Additive, tenant-scoped tables for staff access, attendance, internal chat,
inventory/procurement, dental laboratory, quotations, expenses, consent,
prescriptions, messaging, and storage accounting. Existing clinical and billing
records are not rewritten.
"""
from __future__ import annotations

import json

import sqlalchemy as sa
from sqlalchemy import inspect

from alembic import op

revision = "0019_oralyn_professional_suite"
down_revision = "0018_owner_activation_tokens"
branch_labels = None
depends_on = None


def _create_table_if_missing(name: str, *columns, **kwargs) -> None:
    if not inspect(op.get_bind()).has_table(name):
        op.create_table(name, *columns, **kwargs)


def _index_if_missing(table: str, name: str, columns: list[str], *, unique: bool = False) -> None:
    inspector = inspect(op.get_bind())
    if inspector.has_table(table):
        indexes = {item["name"] for item in inspector.get_indexes(table)}
        if name not in indexes:
            op.create_index(name, table, columns, unique=unique)


def upgrade() -> None:
    _create_table_if_missing(
        "dental_professional_plans",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("included_doctors", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("included_staff", sa.Integer(), nullable=False, server_default="6"),
        sa.Column("included_storage_bytes", sa.BigInteger(), nullable=False, server_default="5368709120"),
        sa.Column("included_branches", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("features_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.Text(), nullable=False),
    )
    _create_table_if_missing(
        "dental_professional_subscriptions",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("organisation_id", sa.String(128), sa.ForeignKey("dental_organisations.id"), nullable=False),
        sa.Column("plan_id", sa.String(40), sa.ForeignKey("dental_professional_plans.id"), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="pending"),
        sa.Column("additional_staff_seats", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("additional_branches", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("storage_bytes_override", sa.BigInteger(), nullable=True),
        sa.Column("razorpay_subscription_id", sa.String(128), nullable=True),
        sa.Column("current_period_start", sa.BigInteger(), nullable=True),
        sa.Column("current_period_end", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.CheckConstraint("additional_staff_seats >= 0", name="ck_prof_sub_extra_staff_nonnegative"),
        sa.CheckConstraint("additional_branches >= 0", name="ck_prof_sub_extra_branches_nonnegative"),
        sa.UniqueConstraint("organisation_id", name="uq_prof_sub_organisation"),
    )
    _create_table_if_missing(
        "dental_staff",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("organisation_id", sa.String(128), sa.ForeignKey("dental_organisations.id"), nullable=False),
        sa.Column("home_clinic_id", sa.String(128), sa.ForeignKey("dental_clinics.id"), nullable=False),
        sa.Column("email", sa.String(320), nullable=False),
        sa.Column("display_name", sa.String(200), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("role", sa.String(32), nullable=False),
        sa.Column("permissions_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_by_doctor_id", sa.String(64), sa.ForeignKey("dental_doctors.id"), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.UniqueConstraint("email", name="uq_dental_staff_email"),
        sa.CheckConstraint("role IN ('receptionist','assistant','accountant','manager','inventory','lab_technician','custom')", name="ck_dental_staff_role"),
    )
    _create_table_if_missing(
        "dental_staff_clinic_memberships",
        sa.Column("staff_id", sa.String(64), sa.ForeignKey("dental_staff.id"), primary_key=True),
        sa.Column("clinic_id", sa.String(128), sa.ForeignKey("dental_clinics.id"), primary_key=True),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.Text(), nullable=False),
    )
    _create_table_if_missing(
        "dental_staff_sessions",
        sa.Column("token_hash", sa.String(64), primary_key=True),
        sa.Column("staff_id", sa.String(64), sa.ForeignKey("dental_staff.id"), nullable=False),
        sa.Column("clinic_id", sa.String(128), sa.ForeignKey("dental_clinics.id"), nullable=False),
        sa.Column("expires_at", sa.BigInteger(), nullable=False),
        sa.Column("revoked", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.Text(), nullable=False),
    )
    _create_table_if_missing(
        "dental_staff_attendance",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("organisation_id", sa.String(128), sa.ForeignKey("dental_organisations.id"), nullable=False),
        sa.Column("clinic_id", sa.String(128), sa.ForeignKey("dental_clinics.id"), nullable=False),
        sa.Column("staff_id", sa.String(64), sa.ForeignKey("dental_staff.id"), nullable=False),
        sa.Column("check_in_at", sa.BigInteger(), nullable=False),
        sa.Column("check_out_at", sa.BigInteger(), nullable=True),
        sa.Column("note", sa.String(500), nullable=False, server_default=""),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.CheckConstraint("check_out_at IS NULL OR check_out_at >= check_in_at", name="ck_dental_attendance_time"),
    )
    _create_table_if_missing(
        "dental_staff_chat_messages",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("organisation_id", sa.String(128), sa.ForeignKey("dental_organisations.id"), nullable=False),
        sa.Column("clinic_id", sa.String(128), sa.ForeignKey("dental_clinics.id"), nullable=False),
        sa.Column("sender_type", sa.String(16), nullable=False),
        sa.Column("sender_id", sa.String(64), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("edited_at", sa.Text(), nullable=True),
        sa.CheckConstraint("sender_type IN ('doctor','staff')", name="ck_dental_chat_sender_type"),
    )
    _create_table_if_missing(
        "dental_suppliers",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("organisation_id", sa.String(128), sa.ForeignKey("dental_organisations.id"), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("phone", sa.String(40), nullable=False, server_default=""),
        sa.Column("email", sa.String(320), nullable=False, server_default=""),
        sa.Column("gstin", sa.String(15), nullable=False, server_default=""),
        sa.Column("address", sa.Text(), nullable=False, server_default=""),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.Text(), nullable=False),
    )
    _create_table_if_missing(
        "dental_inventory_items",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("organisation_id", sa.String(128), sa.ForeignKey("dental_organisations.id"), nullable=False),
        sa.Column("clinic_id", sa.String(128), sa.ForeignKey("dental_clinics.id"), nullable=False),
        sa.Column("sku", sa.String(80), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("unit", sa.String(32), nullable=False, server_default="unit"),
        sa.Column("quantity_on_hand", sa.Numeric(14, 3), nullable=False, server_default="0"),
        sa.Column("reorder_level", sa.Numeric(14, 3), nullable=False, server_default="0"),
        sa.Column("unit_cost_paise", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.UniqueConstraint("clinic_id", "sku", name="uq_dental_inventory_clinic_sku"),
        sa.CheckConstraint("quantity_on_hand >= 0", name="ck_dental_inventory_qty_nonnegative"),
        sa.CheckConstraint("reorder_level >= 0", name="ck_dental_inventory_reorder_nonnegative"),
    )
    _create_table_if_missing(
        "dental_inventory_movements",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("organisation_id", sa.String(128), sa.ForeignKey("dental_organisations.id"), nullable=False),
        sa.Column("clinic_id", sa.String(128), sa.ForeignKey("dental_clinics.id"), nullable=False),
        sa.Column("item_id", sa.String(64), sa.ForeignKey("dental_inventory_items.id"), nullable=False),
        sa.Column("movement_type", sa.String(24), nullable=False),
        sa.Column("quantity_delta", sa.Numeric(14, 3), nullable=False),
        sa.Column("reference_type", sa.String(40), nullable=False, server_default="manual"),
        sa.Column("reference_id", sa.String(64), nullable=True),
        sa.Column("note", sa.String(500), nullable=False, server_default=""),
        sa.Column("actor_type", sa.String(16), nullable=False),
        sa.Column("actor_id", sa.String(64), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.CheckConstraint("movement_type IN ('receipt','consumption','adjustment','return')", name="ck_dental_inventory_movement_type"),
    )
    _create_table_if_missing(
        "dental_purchase_orders",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("organisation_id", sa.String(128), sa.ForeignKey("dental_organisations.id"), nullable=False),
        sa.Column("clinic_id", sa.String(128), sa.ForeignKey("dental_clinics.id"), nullable=False),
        sa.Column("supplier_id", sa.String(64), sa.ForeignKey("dental_suppliers.id"), nullable=False),
        sa.Column("order_number", sa.String(80), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="draft"),
        sa.Column("subtotal_paise", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("tax_paise", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("total_paise", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("expected_at", sa.BigInteger(), nullable=True),
        sa.Column("received_at", sa.BigInteger(), nullable=True),
        sa.Column("created_by", sa.String(64), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.UniqueConstraint("clinic_id", "order_number", name="uq_dental_purchase_order_number"),
    )
    _create_table_if_missing(
        "dental_purchase_order_items",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("purchase_order_id", sa.String(64), sa.ForeignKey("dental_purchase_orders.id"), nullable=False),
        sa.Column("inventory_item_id", sa.String(64), sa.ForeignKey("dental_inventory_items.id"), nullable=False),
        sa.Column("quantity", sa.Numeric(14, 3), nullable=False),
        sa.Column("received_quantity", sa.Numeric(14, 3), nullable=False, server_default="0"),
        sa.Column("unit_cost_paise", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
    )
    _create_table_if_missing(
        "dental_lab_orders",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("organisation_id", sa.String(128), sa.ForeignKey("dental_organisations.id"), nullable=False),
        sa.Column("clinic_id", sa.String(128), sa.ForeignKey("dental_clinics.id"), nullable=False),
        sa.Column("patient_id", sa.String(64), sa.ForeignKey("dental_patients.id"), nullable=False),
        sa.Column("appointment_id", sa.String(64), sa.ForeignKey("dental_appointments.id"), nullable=True),
        sa.Column("lab_name", sa.String(200), nullable=False),
        sa.Column("work_type", sa.String(120), nullable=False),
        sa.Column("shade", sa.String(40), nullable=False, server_default=""),
        sa.Column("status", sa.String(24), nullable=False, server_default="requested"),
        sa.Column("sent_at", sa.BigInteger(), nullable=True),
        sa.Column("due_at", sa.BigInteger(), nullable=True),
        sa.Column("received_at", sa.BigInteger(), nullable=True),
        sa.Column("cost_paise", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("notes", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_by", sa.String(64), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.CheckConstraint("status IN ('requested','sent','in_progress','ready','received','cancelled')", name="ck_dental_lab_order_status"),
    )
    _create_table_if_missing(
        "dental_quotations",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("organisation_id", sa.String(128), sa.ForeignKey("dental_organisations.id"), nullable=False),
        sa.Column("clinic_id", sa.String(128), sa.ForeignKey("dental_clinics.id"), nullable=False),
        sa.Column("patient_id", sa.String(64), sa.ForeignKey("dental_patients.id"), nullable=False),
        sa.Column("quote_number", sa.String(80), nullable=False),
        sa.Column("items_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("subtotal_paise", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("tax_paise", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("total_paise", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(24), nullable=False, server_default="draft"),
        sa.Column("accepted_at", sa.BigInteger(), nullable=True),
        sa.Column("created_by", sa.String(64), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.UniqueConstraint("clinic_id", "quote_number", name="uq_dental_quotation_number"),
    )
    _create_table_if_missing(
        "dental_expenses",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("organisation_id", sa.String(128), sa.ForeignKey("dental_organisations.id"), nullable=False),
        sa.Column("clinic_id", sa.String(128), sa.ForeignKey("dental_clinics.id"), nullable=False),
        sa.Column("supplier_id", sa.String(64), sa.ForeignKey("dental_suppliers.id"), nullable=True),
        sa.Column("category", sa.String(80), nullable=False),
        sa.Column("description", sa.String(500), nullable=False),
        sa.Column("amount_paise", sa.BigInteger(), nullable=False),
        sa.Column("tax_paise", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("expense_date", sa.BigInteger(), nullable=False),
        sa.Column("invoice_reference", sa.String(100), nullable=False, server_default=""),
        sa.Column("created_by", sa.String(64), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.CheckConstraint("amount_paise >= 0 AND tax_paise >= 0", name="ck_dental_expense_amounts"),
    )
    _create_table_if_missing(
        "dental_consent_forms",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("organisation_id", sa.String(128), sa.ForeignKey("dental_organisations.id"), nullable=False),
        sa.Column("clinic_id", sa.String(128), sa.ForeignKey("dental_clinics.id"), nullable=False),
        sa.Column("patient_id", sa.String(64), sa.ForeignKey("dental_patients.id"), nullable=False),
        sa.Column("treatment_name", sa.String(200), nullable=False),
        sa.Column("form_version", sa.String(40), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("acknowledgement_method", sa.String(24), nullable=False),
        sa.Column("acknowledged_at", sa.BigInteger(), nullable=True),
        sa.Column("document_id", sa.String(64), nullable=True),
        sa.Column("created_by_doctor_id", sa.String(64), sa.ForeignKey("dental_doctors.id"), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
    )
    _create_table_if_missing(
        "dental_prescriptions",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("organisation_id", sa.String(128), sa.ForeignKey("dental_organisations.id"), nullable=False),
        sa.Column("clinic_id", sa.String(128), sa.ForeignKey("dental_clinics.id"), nullable=False),
        sa.Column("patient_id", sa.String(64), sa.ForeignKey("dental_patients.id"), nullable=False),
        sa.Column("items_json", sa.Text(), nullable=False),
        sa.Column("instructions", sa.Text(), nullable=False, server_default=""),
        sa.Column("status", sa.String(20), nullable=False, server_default="draft"),
        sa.Column("created_by_doctor_id", sa.String(64), sa.ForeignKey("dental_doctors.id"), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
    )
    _create_table_if_missing(
        "dental_message_outbox",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("organisation_id", sa.String(128), sa.ForeignKey("dental_organisations.id"), nullable=False),
        sa.Column("clinic_id", sa.String(128), sa.ForeignKey("dental_clinics.id"), nullable=False),
        sa.Column("channel", sa.String(16), nullable=False),
        sa.Column("recipient", sa.String(320), nullable=False),
        sa.Column("template_key", sa.String(120), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("status", sa.String(20), nullable=False, server_default="queued"),
        sa.Column("provider_message_id", sa.String(160), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_error", sa.String(500), nullable=True),
        sa.Column("scheduled_at", sa.BigInteger(), nullable=True),
        sa.Column("sent_at", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.CheckConstraint("channel IN ('whatsapp','sms')", name="ck_dental_message_channel"),
    )
    _create_table_if_missing(
        "dental_storage_usage",
        sa.Column("organisation_id", sa.String(128), sa.ForeignKey("dental_organisations.id"), primary_key=True),
        sa.Column("used_bytes", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("quota_bytes", sa.BigInteger(), nullable=False, server_default="5368709120"),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.CheckConstraint("used_bytes >= 0 AND quota_bytes >= 0", name="ck_dental_storage_usage"),
    )
    _create_table_if_missing(
        "dental_priority_support_cases",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("organisation_id", sa.String(128), sa.ForeignKey("dental_organisations.id"), nullable=False),
        sa.Column("clinic_id", sa.String(128), sa.ForeignKey("dental_clinics.id"), nullable=False),
        sa.Column("created_by_doctor_id", sa.String(64), sa.ForeignKey("dental_doctors.id"), nullable=False),
        sa.Column("subject", sa.String(200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("priority", sa.String(16), nullable=False, server_default="normal"),
        sa.Column("status", sa.String(20), nullable=False, server_default="open"),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
    )

    for table, name, columns in [
        ("dental_staff", "idx_dental_staff_org_active", ["organisation_id", "active"]),
        ("dental_staff_clinic_memberships", "idx_dental_staff_clinic_active", ["clinic_id", "active"]),
        ("dental_staff_sessions", "idx_dental_staff_sessions_staff_expiry", ["staff_id", "expires_at"]),
        ("dental_staff_attendance", "idx_dental_attendance_org_date", ["organisation_id", "check_in_at"]),
        ("dental_staff_chat_messages", "idx_dental_chat_clinic_created", ["clinic_id", "created_at"]),
        ("dental_inventory_items", "idx_dental_inventory_clinic_active", ["clinic_id", "active"]),
        ("dental_inventory_movements", "idx_dental_inventory_movements_item_created", ["item_id", "created_at"]),
        ("dental_purchase_orders", "idx_dental_purchase_orders_clinic_status", ["clinic_id", "status"]),
        ("dental_lab_orders", "idx_dental_lab_orders_clinic_status_due", ["clinic_id", "status", "due_at"]),
        ("dental_quotations", "idx_dental_quotations_patient_created", ["patient_id", "created_at"]),
        ("dental_expenses", "idx_dental_expenses_clinic_date", ["clinic_id", "expense_date"]),
        ("dental_message_outbox", "idx_dental_message_outbox_status_schedule", ["status", "scheduled_at"]),
    ]:
        _index_if_missing(table, name, columns)

    # Seed the standard Professional plan; pricing is intentionally configured separately.
    now = "2026-12-15T00:00:00+00:00"
    op.get_bind().execute(
        sa.text(
            """INSERT INTO dental_professional_plans
            (id,name,included_doctors,included_staff,included_storage_bytes,included_branches,features_json,active,created_at)
            VALUES (:id,:name,:included_doctors,:included_staff,:included_storage_bytes,:included_branches,:features_json,:active,:created_at)
            ON CONFLICT (id) DO NOTHING"""
        ),
        {
            "id": "professional",
            "name": "Oralyn Professional",
            "included_doctors": 1,
            "included_staff": 6,
            "included_storage_bytes": 5 * 1024 * 1024 * 1024,
            "included_branches": 1,
            "features_json": json.dumps({
                "staff_management": True, "attendance": True, "internal_chat": True,
                "inventory": True, "procurement": True, "laboratory": True,
                "quotations": True, "expenses": True, "consent_forms": True,
                "prescriptions": True, "whatsapp": True, "sms": True,
                "analytics": True, "priority_support": True, "secure_storage": True,
                "uie_doctor_only": True,
            }),
            "active": True,
            "created_at": now,
        },
    )


def downgrade() -> None:
    # Forward-only: preserve operational, financial and clinical history.
    pass
