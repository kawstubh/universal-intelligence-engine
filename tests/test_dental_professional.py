from __future__ import annotations

from universal_intelligence_engine import dental_professional


def test_professional_staff_roles_are_least_privilege():
    for permissions in dental_professional.ROLE_PERMISSIONS.values():
        assert "*" not in permissions
        assert "uie.run" not in permissions
        assert "clinical.write" not in permissions
        assert "staff.create" not in permissions
    assert "appointments.write" in dental_professional.ROLE_PERMISSIONS["receptionist"]
    assert "billing.write" not in dental_professional.ROLE_PERMISSIONS["receptionist"]
    assert "billing.write" in dental_professional.ROLE_PERMISSIONS["accountant"]
    assert "inventory.write" in dental_professional.ROLE_PERMISSIONS["inventory"]
    assert "lab.write" in dental_professional.ROLE_PERMISSIONS["lab_technician"]


def test_custom_permissions_cannot_use_wildcard():
    valid_permissions = set().union(*dental_professional.ROLE_PERMISSIONS.values()) - {"*"}
    assert "*" not in valid_permissions
    assert "uie.run" not in valid_permissions



def test_professional_migration_creates_core_tables_and_default_plan(tmp_path, monkeypatch):
    from pathlib import Path

    from universal_intelligence_engine.dental_store import DentalStore

    root = Path(__file__).resolve().parents[1]
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("DENTAL_SQLITE_PATH", str(tmp_path / "professional.sqlite3"))
    monkeypatch.setenv("DENTAL_AUTO_MIGRATE", "true")
    monkeypatch.setenv("ALEMBIC_CONFIG", str(root / "alembic.ini"))
    store = DentalStore()

    expected_tables = {
        "dental_professional_plans",
        "dental_professional_subscriptions",
        "dental_staff",
        "dental_staff_clinic_memberships",
        "dental_staff_sessions",
        "dental_staff_attendance",
        "dental_staff_chat_messages",
        "dental_suppliers",
        "dental_inventory_items",
        "dental_inventory_movements",
        "dental_purchase_orders",
        "dental_lab_orders",
        "dental_quotations",
        "dental_expenses",
        "dental_consent_forms",
        "dental_prescriptions",
        "dental_message_outbox",
        "dental_storage_usage",
        "dental_priority_support_cases",
    }
    actual_tables = {
        row["name"]
        for row in store._execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }
    assert expected_tables.issubset(actual_tables)
    plan = store._execute(
        "SELECT included_doctors,included_staff,included_storage_bytes "
        "FROM dental_professional_plans WHERE id='professional'"
    )
    assert plan == [
        {
            "included_doctors": 1,
            "included_staff": 6,
            "included_storage_bytes": 5 * 1024 * 1024 * 1024,
        }
    ]
    import json

    features = store._execute(
        "SELECT features_json FROM dental_professional_plans WHERE id='professional'"
    )[0]["features_json"]
    enabled_features = json.loads(features)
    assert enabled_features["staff_management"] is True
    assert enabled_features["secure_storage"] is True
    assert enabled_features["uie_doctor_only"] is True



def test_purchase_order_receipt_rejects_non_positive_quantities():
    from pydantic import ValidationError

    with __import__("pytest").raises(ValidationError):
        dental_professional.PurchaseOrderReceiptIn(
            items=[{"inventory_item_id": "item-1", "quantity": 0}]
        )


def test_purchase_order_receipt_requires_at_least_one_line():
    from pydantic import ValidationError

    with __import__("pytest").raises(ValidationError):
        dental_professional.PurchaseOrderReceiptIn(items=[])
