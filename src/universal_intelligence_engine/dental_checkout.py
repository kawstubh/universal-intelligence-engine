"""Razorpay Standard Checkout order creation and signature verification."""

from __future__ import annotations

import hashlib
import hmac
import os
import time
import uuid

import httpx
from fastapi import HTTPException

from .dental_billing import _plan
from .dental_store import get_dental_store


async def create_standard_order(clinic_id: str, plan_id: str, actor_id: str) -> dict:
    if clinic_id and clinic_id == os.getenv("DENTAL_MASTER_CLINIC_ID", "").strip():
        return {"free": True, "plan": {"id": "master", "name": "Dr. Pranali Master", "price_inr": 0, "period": "forever"}}

    plan = _plan(plan_id)
    amount = int(plan["price_inr"]) * 100
    if amount < 100:
        raise HTTPException(400, "Minimum Razorpay order amount is 100 paise")

    key_id = os.getenv("RAZORPAY_KEY_ID", "").strip()
    key_secret = os.getenv("RAZORPAY_KEY_SECRET", "").strip()
    if not key_id or not key_secret:
        raise HTTPException(503, "Online membership checkout is not configured")

    receipt = "oralyn_" + uuid.uuid4().hex[:20]
    payload = {
        "amount": amount,
        "currency": "INR",
        "receipt": receipt,
        "notes": {"clinic_id": clinic_id, "plan_id": plan_id, "actor_id": actor_id, "product": "oralyn_membership"},
    }
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.post(
                "https://api.razorpay.com/v1/orders",
                auth=(key_id, key_secret),
                json=payload,
            )
    except httpx.HTTPError as exc:
        raise HTTPException(502, "Razorpay order service is unavailable") from exc
    if response.status_code in {401, 403}:
        raise HTTPException(502, "Razorpay rejected the configured API credentials")
    if response.status_code >= 400:
        raise HTTPException(502, "Razorpay could not create the order")

    order = response.json()
    store = get_dental_store()
    store._execute(
        "INSERT INTO dental_membership_orders(id,clinic_id,plan_id,razorpay_order_id,amount_inr,status,created_at) VALUES (%s,%s,%s,%s,%s,%s,%s)"
        if store.database_url else
        "INSERT INTO dental_membership_orders(id,clinic_id,plan_id,razorpay_order_id,amount_inr,status,created_at) VALUES (?,?,?,?,?,?,?)",
        (str(uuid.uuid4()), clinic_id, plan_id, order["id"], plan["price_inr"], "created", str(int(time.time()))),
    )
    return {
        "free": False,
        "key_id": key_id,
        "order_id": order["id"],
        "amount": order["amount"],
        "currency": order["currency"],
        "plan": plan,
    }


def verify_standard_payment(clinic_id: str, order_id: str, payment_id: str, signature: str) -> dict:
    if not all(str(value or "").strip() for value in (order_id, payment_id, signature)):
        raise HTTPException(400, "razorpay_order_id, razorpay_payment_id and razorpay_signature are required")

    key_secret = os.getenv("RAZORPAY_KEY_SECRET", "").strip()
    if not key_secret:
        raise HTTPException(503, "Payment verification is not configured")

    expected = hmac.new(
        key_secret.encode("utf-8"),
        f"{order_id}|{payment_id}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(expected, signature):
        raise HTTPException(400, "Razorpay payment signature mismatch")

    store = get_dental_store()
    rows = store._execute(
        "SELECT * FROM dental_membership_orders WHERE razorpay_order_id=%s" if store.database_url else
        "SELECT * FROM dental_membership_orders WHERE razorpay_order_id=?",
        (order_id,),
    )
    order = rows[0] if rows else None
    if not order or str(order.get("clinic_id")) != str(clinic_id):
        raise HTTPException(404, "Checkout order not found for this clinic")

    store._execute(
        "UPDATE dental_membership_orders SET status=%s,razorpay_payment_id=%s WHERE razorpay_order_id=%s"
        if store.database_url else
        "UPDATE dental_membership_orders SET status=?,razorpay_payment_id=? WHERE razorpay_order_id=?",
        ("verified", payment_id, order_id),
    )
    # Entitlements are activated only by the signed payment.captured webhook.
    return {"ok": True, "verified": True, "order_id": order_id, "payment_id": payment_id, "membership_status": "awaiting_capture_webhook"}
