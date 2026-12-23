from __future__ import annotations

import hashlib
import hmac
import json
from pathlib import Path

import pytest
from fastapi import HTTPException

from universal_intelligence_engine import dental_billing, dental_entitlements
from universal_intelligence_engine.dental_store import DentalStore


@pytest.fixture
def billing_store(tmp_path: Path, monkeypatch):
    database_path = tmp_path / "membership.sqlite3"
    root = Path(__file__).resolve().parents[1]
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("DENTAL_SQLITE_PATH", str(database_path))
    monkeypatch.setenv("DENTAL_AUTO_MIGRATE", "true")
    monkeypatch.setenv("ALEMBIC_CONFIG", str(root / "alembic.ini"))
    store = DentalStore()
    store.create_organisation(
        {"id": "org-membership", "name": "Membership Group", "organisation_type": "clinic"}
    )
    store.create_clinic(
        {
            "id": "clinic-membership",
            "organisation_id": "org-membership",
            "name": "Membership Clinic",
            "clinic_type": "clinic",
        }
    )
    monkeypatch.setattr(dental_billing, "get_dental_store", lambda: store)
    monkeypatch.setattr(dental_entitlements, "get_dental_store", lambda: store)
    return store


def test_catalog_contains_monthly_quarterly_half_yearly_and_annual_terms(billing_store):
    catalog = dental_billing.plans()
    clinic = {item["id"]: item for item in catalog if item["id"].startswith("clinic")}

    assert clinic["clinic"]["duration_days"] == 30
    assert clinic["clinic"]["price_inr"] == 4999
    assert clinic["clinic"]["period"] == "monthly"
    assert clinic["clinic"]["custom"] is False
    assert clinic["clinic-quarterly"]["duration_days"] == 90
    assert clinic["clinic-quarterly"]["price_inr"] == 14997
    assert clinic["clinic-quarterly"]["period"] == "quarterly"
    assert clinic["clinic-half_yearly"]["duration_days"] == 180
    assert clinic["clinic-half_yearly"]["price_inr"] == 29994
    assert clinic["clinic-half_yearly"]["period"] == "half_yearly"
    assert clinic["clinic-annual"]["duration_days"] == 365
    assert clinic["clinic-annual"]["price_inr"] == 59988
    assert clinic["clinic-annual"]["period"] == "annual"
    assert all(item["custom"] is False for item in clinic.values())


def test_renewal_extends_from_existing_expiry_not_from_payment_date(monkeypatch):
    monkeypatch.setattr(dental_billing.time, "time", lambda: 2_000_000_000)
    existing_expiry = str(2_000_000_000 + 10 * 86400)

    assert int(dental_billing._period_end(existing_expiry, 90)) == 2_000_000_000 + 100 * 86400


def test_paid_webhook_activates_the_stored_plan_term_and_is_idempotent(
    billing_store, monkeypatch
):
    now = 2_000_000_000
    monkeypatch.setattr(dental_billing.time, "time", lambda: now)
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SECRET", "test-webhook-secret")
    billing_store._execute(
        "INSERT INTO dental_membership_orders(id,clinic_id,plan_id,razorpay_order_id,amount_inr,status,created_at,duration_days,plan_name) VALUES (?,?,?,?,?,?,?,?,?)",
        ("order-local-1", "clinic-membership", "clinic-quarterly", "plink_test_1", 14997, "created", str(now), 90, "Clinic Quarterly"),
    )
    event = {
        "id": "evt_paid_1",
        "event": "payment_link.paid",
        "payload": {
            "payment_link": {
                "entity": {
                    "id": "plink_test_1",
                    "amount": 1499700,
                    "currency": "INR",
                    "status": "paid",
                    "notes": {"clinic_id": "clinic-membership", "plan_id": "clinic-quarterly"},
                }
            },
            "payment": {"entity": {"id": "pay_test_1", "amount": 1499700, "currency": "INR"}},
        },
    }
    raw = json.dumps(event, separators=(",", ":")).encode()
    signature = hmac.new(b"test-webhook-secret", raw, hashlib.sha256).hexdigest()

    first = dental_billing.handle_webhook(raw, signature)
    entitlement = dental_entitlements.get_clinic_entitlement("clinic-membership")
    assert first["ok"] is True
    assert entitlement["status"] == "active"
    assert entitlement["plan_id"] == "clinic-quarterly"
    assert entitlement["current_period_end"] == now + 90 * 86400

    second_event = dict(event, id="evt_paid_2")
    second_raw = json.dumps(second_event, separators=(",", ":")).encode()
    second_signature = hmac.new(b"test-webhook-secret", second_raw, hashlib.sha256).hexdigest()
    dental_billing.handle_webhook(second_raw, second_signature)
    renewed = dental_entitlements.get_clinic_entitlement("clinic-membership")
    assert renewed["current_period_end"] == now + 90 * 86400

    duplicate = dental_billing.handle_webhook(raw, signature)
    assert duplicate["duplicate"] is True


def test_webhook_rejects_invalid_signature(billing_store, monkeypatch):
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SECRET", "test-webhook-secret")
    with pytest.raises(HTTPException) as exc:
        dental_billing.handle_webhook(b'{"event":"payment_link.paid"}', "invalid")
    assert exc.value.status_code == 401


def test_paid_and_complimentary_entitlements_expire_server_side(billing_store, monkeypatch):
    now = 2_100_000_000
    monkeypatch.setattr(dental_entitlements.time, "time", lambda: now)
    billing_store._execute(
        "INSERT INTO dental_clinic_entitlements(id,clinic_id,entitlement_type,status,plan_id,trial_started_at,trial_ends_at,current_period_end,source_order_id,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        ("entitlement-expiring", "clinic-membership", "manual", "active", "clinic", None, None, now - 1, None, str(now - 100), str(now - 100)),
    )
    result = dental_entitlements.get_clinic_entitlement("clinic-membership")
    assert result["status"] == "expired"
    with pytest.raises(HTTPException) as exc:
        dental_entitlements.require_entitled("clinic-membership")
    assert exc.value.status_code == 402


def test_cancel_at_period_end_preserves_existing_access(billing_store, monkeypatch):
    now = 2_200_000_000
    monkeypatch.setattr(dental_billing.time, "time", lambda: now)
    billing_store._execute(
        "INSERT INTO dental_memberships(id,clinic_id,plan_id,status,started_at,current_period_end,cancelled_at,updated_at,created_at) VALUES (?,?,?,?,?,?,?,?,?)",
        ("membership-cancel", "clinic-membership", "clinic", "active", str(now - 100), str(now + 1000), None, str(now), str(now)),
    )
    dental_entitlements.ensure_clinic_entitlement("clinic-membership")
    dental_entitlements.activate_paid_entitlement(
        "clinic-membership", "clinic", "plink_existing", period_end=now + 1000
    )
    cancelled = dental_billing.cancel_at_period_end("clinic-membership")
    assert cancelled["status"] == "cancelled"
    assert cancelled["current_period_end"] == str(now + 1000)
    assert dental_entitlements.get_clinic_entitlement("clinic-membership")["status"] == "active"



def test_disabling_all_catalog_plans_does_not_reenable_builtins(billing_store):
    billing_store._execute("UPDATE dental_membership_plans SET active=0")
    assert dental_billing.plans() == []
    with pytest.raises(HTTPException) as exc:
        dental_billing._plan("clinic")
    assert exc.value.status_code == 404


def test_failed_renewal_does_not_revoke_current_paid_term(billing_store, monkeypatch):
    now = 2_300_000_000
    monkeypatch.setattr(dental_billing.time, "time", lambda: now)
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SECRET", "test-webhook-secret")
    billing_store._execute(
        "INSERT INTO dental_membership_orders(id,clinic_id,plan_id,razorpay_order_id,amount_inr,status,created_at,duration_days,plan_name) VALUES (?,?,?,?,?,?,?,?,?)",
        ("order-failed-renewal", "clinic-membership", "clinic", "plink_failed", 4999, "created", str(now), 30, "Clinic Monthly"),
    )
    billing_store._execute(
        "INSERT INTO dental_memberships(id,clinic_id,plan_id,status,started_at,current_period_end,cancelled_at,updated_at,created_at) VALUES (?,?,?,?,?,?,?,?,?)",
        ("membership-existing", "clinic-membership", "clinic", "active", str(now - 1000), str(now + 5000), None, str(now), str(now)),
    )
    dental_entitlements.activate_paid_entitlement(
        "clinic-membership", "clinic", "plink_existing", period_end=now + 5000
    )
    event = {
        "id": "evt_failed_renewal",
        "event": "payment_link.failed",
        "payload": {
            "payment_link": {
                "entity": {
                    "id": "plink_failed",
                    "notes": {"clinic_id": "clinic-membership", "plan_id": "clinic"},
                }
            },
            "payment": {"entity": {"id": "pay_failed", "amount": 499900, "currency": "INR"}},
        },
    }
    raw = json.dumps(event, separators=(",", ":")).encode()
    signature = hmac.new(b"test-webhook-secret", raw, hashlib.sha256).hexdigest()
    dental_billing.handle_webhook(raw, signature)
    assert dental_entitlements.get_clinic_entitlement("clinic-membership")["status"] == "active"
