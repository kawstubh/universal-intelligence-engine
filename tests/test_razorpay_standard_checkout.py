import hashlib
import hmac
import time

import pytest
from fastapi import HTTPException

from universal_intelligence_engine import dental_api, dental_store
from universal_intelligence_engine.dental_checkout import verify_standard_payment
from universal_intelligence_engine.dental_store import get_dental_store


def setup_store(tmp_path, monkeypatch):
    monkeypatch.setenv("DENTAL_SQLITE_PATH", str(tmp_path / "checkout.sqlite3"))
    monkeypatch.setenv("DENTAL_AUTO_MIGRATE", "true")
    monkeypatch.setenv("DENTAL_MASTER_CLINIC_ID", "master")
    monkeypatch.setenv("RAZORPAY_KEY_SECRET", "test-secret")
    dental_api._store = None
    dental_store._store = None
    store = get_dental_store()
    store._execute(
        "INSERT INTO dental_membership_orders(id,clinic_id,plan_id,razorpay_order_id,amount_inr,status,created_at) VALUES (?,?,?,?,?,?,?)",
        ("local-order", "clinic-a", "clinic", "order_test_123", 4999, "created", str(int(time.time()))),
    )
    return store


def signature(order_id, payment_id):
    return hmac.new(
        b"test-secret",
        f"{order_id}|{payment_id}".encode(),
        hashlib.sha256,
    ).hexdigest()


def test_standard_checkout_signature_verifies_and_does_not_activate_before_webhook(tmp_path, monkeypatch):
    store = setup_store(tmp_path, monkeypatch)
    result = verify_standard_payment(
        "clinic-a", "order_test_123", "pay_test_123",
        signature("order_test_123", "pay_test_123"),
    )
    assert result["verified"] is True
    assert result["membership_status"] == "awaiting_capture_webhook"
    row = store._execute(
        "SELECT status,razorpay_payment_id FROM dental_membership_orders WHERE razorpay_order_id=?",
        ("order_test_123",),
    )[0]
    assert row["status"] == "verified"
    assert row["razorpay_payment_id"] == "pay_test_123"


def test_standard_checkout_rejects_invalid_signature(tmp_path, monkeypatch):
    setup_store(tmp_path, monkeypatch)
    with pytest.raises(HTTPException) as error:
        verify_standard_payment("clinic-a", "order_test_123", "pay_test_123", "bad")
    assert error.value.status_code == 400


def test_standard_checkout_rejects_order_from_another_clinic(tmp_path, monkeypatch):
    setup_store(tmp_path, monkeypatch)
    with pytest.raises(HTTPException) as error:
        verify_standard_payment(
            "clinic-b", "order_test_123", "pay_test_123",
            signature("order_test_123", "pay_test_123"),
        )
    assert error.value.status_code == 404


def test_standard_checkout_rejects_missing_fields(tmp_path, monkeypatch):
    setup_store(tmp_path, monkeypatch)
    with pytest.raises(HTTPException) as error:
        verify_standard_payment("clinic-a", "order_test_123", "", "")
    assert error.value.status_code == 400
