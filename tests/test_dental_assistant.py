from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from universal_intelligence_engine import dental_auth, dental_store
from universal_intelligence_engine.api import app
from universal_intelligence_engine.dental_auth import hash_password
from universal_intelligence_engine.dental_store import DentalStore


@pytest.fixture
def assistant_api(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("DENTAL_SQLITE_PATH", str(tmp_path / "assistant.sqlite3"))
    monkeypatch.setenv("DENTAL_AUTO_MIGRATE", "true")
    monkeypatch.setenv(
        "ALEMBIC_CONFIG",
        str(Path(__file__).resolve().parents[1] / "alembic.ini"),
    )
    monkeypatch.setattr(dental_store, "_store", None)
    store = DentalStore()
    store.create_organisation(
        {"id": "org-assistant-a", "name": "Assistant Clinic", "organisation_type": "clinic"}
    )
    store.create_clinic(
        {"id": "clinic-assistant-a", "organisation_id": "org-assistant-a", "name": "Main Clinic", "clinic_type": "clinic"}
    )
    store.create_organisation(
        {"id": "org-assistant-b", "name": "Other Clinic", "organisation_type": "clinic"}
    )
    store.create_clinic(
        {"id": "clinic-assistant-b", "organisation_id": "org-assistant-b", "name": "Other Clinic", "clinic_type": "clinic"}
    )
    store.create_doctor(
        {
            "id": "doctor-assistant-owner",
            "email": "owner@example.test",
            "password_hash": hash_password("OwnerPassword!123"),
            "role": "admin",
            "clinic_id": "clinic-assistant-a",
        }
    )
    store.create_doctor_membership(
        "doctor-assistant-owner", "clinic-assistant-a", "owner"
    )
    patient_a = store.create_patient(
        {"name": "Synthetic Patient A", "phone": "9000000001", "age": "35"},
        "clinic-assistant-a",
    )
    patient_b = store.create_patient(
        {"name": "Synthetic Patient B", "phone": "9000000002", "age": "29"},
        "clinic-assistant-b",
    )
    starts_at = (datetime.now(UTC) + timedelta(days=7)).isoformat()
    appointment_a = store.create_appointment(
        {
            "patient_id": patient_a["id"],
            "starts_at": starts_at,
            "treatment_type": "Dental check-up",
            "note": "Private clinical note must not be returned",
            "status": "requested",
        },
        "clinic-assistant-a",
    )
    appointment_b = store.create_appointment(
        {
            "patient_id": patient_b["id"],
            "starts_at": starts_at,
            "treatment_type": "Cleaning",
            "note": "Other clinic private note",
            "status": "requested",
        },
        "clinic-assistant-b",
    )
    invoice_a = store.create_invoice(
        {
            "patient_id": patient_a["id"],
            "idempotency_key": "assistant-invoice-key-001",
            "items": [
                {
                    "description": "Sensitive clinical treatment description",
                    "quantity_milli": 1000,
                    "unit_price_paise": 10000,
                    "tax_rate_bps": 0,
                }
            ],
            "discount_paise": 0,
            "patient_note": "Private clinical/billing note",
        },
        "clinic-assistant-a",
        "doctor-assistant-owner",
    )
    store.issue_invoice(
        invoice_a["id"], "clinic-assistant-a", "doctor-assistant-owner", None
    )
    invoice_b = store.create_invoice(
        {
            "patient_id": patient_b["id"],
            "idempotency_key": "assistant-invoice-key-002",
            "items": [
                {
                    "description": "Other clinic treatment",
                    "quantity_milli": 1000,
                    "unit_price_paise": 5000,
                    "tax_rate_bps": 0,
                }
            ],
            "discount_paise": 0,
        },
        "clinic-assistant-b",
        "doctor-assistant-owner",
    )
    store.issue_invoice(
        invoice_b["id"], "clinic-assistant-b", "doctor-assistant-owner", None
    )
    client = TestClient(app)
    owner_login = client.post(
        "/v1/dental/auth/password/login",
        json={"email": "owner@example.test", "password": "OwnerPassword!123"},
    )
    assert owner_login.status_code == 200, owner_login.text
    owner_token = owner_login.json()["access_token"]
    created = client.post(
        "/v1/dental/clinic-assistants",
        headers={"Authorization": f"Bearer {owner_token}"},
        json={"email": "reception@example.test", "password": "ReceptionPassword!123"},
    )
    assert created.status_code == 201, created.text
    assistant_id = created.json()["result"]["id"]
    assistant_login = client.post(
        "/v1/dental/assistant/auth/login",
        json={"email": "reception@example.test", "password": "ReceptionPassword!123"},
    )
    assert assistant_login.status_code == 200, assistant_login.text
    assistant_token = assistant_login.json()["access_token"]
    return {
        "client": client,
        "store": store,
        "owner_token": owner_token,
        "assistant_token": assistant_token,
        "assistant_id": assistant_id,
        "patient_a": patient_a,
        "patient_b": patient_b,
        "appointment_a": appointment_a,
        "appointment_b": appointment_b,
        "invoice_a": invoice_a,
        "invoice_b": invoice_b,
    }


def _assistant_headers(context):
    return {"Authorization": f"Bearer {context['assistant_token']}"}


def _owner_headers(context):
    return {"Authorization": f"Bearer {context['owner_token']}"}


def test_assistant_has_a_distinct_identity_and_can_only_use_reception_and_billing_api(assistant_api):
    context = assistant_api
    client = context["client"]
    headers = _assistant_headers(context)

    me = client.get("/v1/dental/assistant/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["user"]["role"] == "assistant"
    assert me.json()["user"]["id"] == context["assistant_id"]

    patients = client.get("/v1/dental/assistant/patients", headers=headers)
    assert patients.status_code == 200
    assert len(patients.json()["result"]) == 1
    patient = patients.json()["result"][0]
    assert patient["name"] == "Synthetic Patient A"
    assert patient["phone"] == "9000000001"
    assert "id" not in patient
    assert "age" not in patient
    assert "clinic_id" not in patient

    created_patient = client.post(
        "/v1/dental/assistant/patients",
        headers=headers,
        json={"name": "Reception Intake", "phone": "9000000010"},
    )
    assert created_patient.status_code == 201, created_patient.text
    assert "age" not in created_patient.json()["result"]
    assert "id" not in created_patient.json()["result"]

    appointments = client.get("/v1/dental/assistant/appointments", headers=headers)
    assert appointments.status_code == 200
    assert len(appointments.json()["result"]) == 1
    appointment = appointments.json()["result"][0]
    assert appointment["patient_name"] == "Synthetic Patient A"
    assert appointment["status"] == "requested"
    assert "note" not in appointment
    assert "patient_id" not in appointment
    assert "treatment_type" not in appointment

    confirmed = client.patch(
        f"/v1/dental/assistant/appointments/{context['appointment_a']['id']}",
        headers=headers,
        json={"status": "confirmed"},
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["result"]["status"] == "confirmed"
    assert "treatment_type" not in confirmed.json()["result"]
    assert "patient_id" not in confirmed.json()["result"]

    denied_cancellation = client.patch(
        f"/v1/dental/assistant/appointments/{context['appointment_a']['id']}",
        headers=headers,
        json={"status": "cancelled"},
    )
    assert denied_cancellation.status_code == 403
    assert denied_cancellation.json()["detail"]["code"] == "ASSISTANT_APPOINTMENT_CANCELLATION_FORBIDDEN"
    assistant_status_schema = client.get("/openapi.json").json()["components"]["schemas"]["AssistantAppointmentUpdateIn"]["properties"]["status"]
    assert set(assistant_status_schema["enum"]) == {"confirmed", "rescheduled", None}
    after_denial = client.get("/v1/dental/assistant/appointments", headers=headers).json()["result"]
    assert any(
        row["id"] == context["appointment_a"]["id"] and row["status"] == "confirmed"
        for row in after_denial
    )

    missing_reschedule_time = client.patch(
        f"/v1/dental/assistant/appointments/{context['appointment_a']['id']}",
        headers=headers,
        json={"status": "rescheduled"},
    )
    assert missing_reschedule_time.status_code == 422
    naive_reschedule_time = client.patch(
        f"/v1/dental/assistant/appointments/{context['appointment_a']['id']}",
        headers=headers,
        json={"starts_at": "2026-11-20T10:00:00"},
    )
    assert naive_reschedule_time.status_code == 422

    future_start = (datetime.now(UTC) + timedelta(days=3)).replace(microsecond=0).isoformat()
    rescheduled = client.patch(
        f"/v1/dental/assistant/appointments/{context['appointment_a']['id']}",
        headers=headers,
        json={"status": "rescheduled", "starts_at": future_start},
    )
    assert rescheduled.status_code == 200, rescheduled.text
    assert rescheduled.json()["result"]["status"] == "rescheduled"
    assert rescheduled.json()["result"]["starts_at"] == future_start
    assert "patient_id" not in rescheduled.json()["result"]
    assert "treatment_type" not in rescheduled.json()["result"]

    invalid_intake = client.post(
        "/v1/dental/assistant/patients",
        headers=headers,
        json={"name": "Invalid Contact", "phone": "1234567890"},
    )
    assert invalid_intake.status_code == 422

    invoices = client.get("/v1/dental/assistant/billing/invoices", headers=headers)
    assert invoices.status_code == 200
    assert len(invoices.json()["result"]) == 1
    invoice_summary = invoices.json()["result"][0]
    assert invoice_summary["patient_name"] == "Synthetic Patient A"
    assert invoice_summary["balance_paise"] == 10000
    assert "items" not in invoice_summary
    assert "patient_note" not in invoice_summary
    assert "patient_id" not in invoice_summary

    receipt = client.post(
        f"/v1/dental/assistant/billing/invoices/{context['invoice_a']['id']}/receipts",
        headers=headers,
        json={
            "amount_paise": 2500,
            "method": "upi",
            "reference": "SYNTHETIC-UPI-REF",
            "idempotency_key": "assistant-receipt-key-001",
        },
    )
    assert receipt.status_code == 201, receipt.text
    assert receipt.json()["result"]["amount_paise"] == 2500
    persisted = context["store"].get_invoice(
        context["invoice_a"]["id"], "clinic-assistant-a"
    )
    assert persisted["paid_paise"] == 2500
    assert persisted["status"] == "partially_paid"
    receipt_row = context["store"]._execute(
        "SELECT created_by_doctor_id,created_by_assistant_id FROM dental_receipts WHERE invoice_id=?",
        (context["invoice_a"]["id"],),
    )[0]
    assert receipt_row["created_by_doctor_id"] is None
    assert receipt_row["created_by_assistant_id"] == context["assistant_id"]


def test_assistant_receipt_idempotency_and_overpayment_are_enforced(assistant_api):
    context = assistant_api
    client = context["client"]
    headers = _assistant_headers(context)
    path = f"/v1/dental/assistant/billing/invoices/{context['invoice_a']['id']}/receipts"
    payload = {
        "amount_paise": 1000,
        "method": "cash",
        "reference": "CASH-REF-001",
        "idempotency_key": "assistant-receipt-key-002",
    }
    first = client.post(path, headers=headers, json=payload)
    second = client.post(path, headers=headers, json=payload)
    assert first.status_code == 201
    assert second.status_code == 201
    assert first.json()["result"]["id"] == second.json()["result"]["id"]

    normalized_reference_retry = client.post(
        path,
        headers=headers,
        json={**payload, "reference": "  CASH-REF-001  "},
    )
    assert normalized_reference_retry.status_code == 201
    assert normalized_reference_retry.json()["result"]["id"] == first.json()["result"]["id"]

    changed_reference = client.post(
        path,
        headers=headers,
        json={**payload, "reference": "CASH-REF-002"},
    )
    assert changed_reference.status_code == 409
    assert changed_reference.json()["detail"]["code"] == "RECEIPT_IDEMPOTENCY_CONFLICT"
    persisted_after_conflict = context["store"].get_invoice(
        context["invoice_a"]["id"], "clinic-assistant-a"
    )
    assert persisted_after_conflict["paid_paise"] == 1000

    overpayment = client.post(
        path,
        headers=headers,
        json={
            "amount_paise": 999999,
            "method": "cash",
            "idempotency_key": "assistant-receipt-key-003",
        },
    )
    assert overpayment.status_code == 409
    assert overpayment.json()["detail"]["code"] == "RECEIPT_EXCEEDS_BALANCE"



def test_assistant_receipt_idempotency_checks_explicit_paid_at_instant(assistant_api):
    context = assistant_api
    client = context["client"]
    headers = _assistant_headers(context)
    path = f"/v1/dental/assistant/billing/invoices/{context['invoice_a']['id']}/receipts"
    payload = {
        "amount_paise": 1000,
        "method": "upi",
        "reference": "TIME-REF-001",
        "idempotency_key": "assistant-receipt-paid-at-003",
        "paid_at": "2026-11-19T12:00:00+05:30",
    }

    first = client.post(path, headers=headers, json=payload)
    equivalent_instant = client.post(
        path,
        headers=headers,
        json={**payload, "paid_at": "2026-11-19T06:30:00Z"},
    )
    assert first.status_code == 201, first.text
    assert equivalent_instant.status_code == 201, equivalent_instant.text
    assert equivalent_instant.json()["result"]["id"] == first.json()["result"]["id"]

    changed_instant = client.post(
        path,
        headers=headers,
        json={**payload, "paid_at": "2026-11-19T06:31:00Z"},
    )
    assert changed_instant.status_code == 409
    assert changed_instant.json()["detail"]["code"] == "RECEIPT_IDEMPOTENCY_CONFLICT"
    persisted = context["store"].get_invoice(
        context["invoice_a"]["id"], "clinic-assistant-a"
    )
    assert persisted["paid_paise"] == 1000

def test_assistant_is_denied_all_doctor_clinical_and_owner_routes_with_403(assistant_api):
    context = assistant_api
    client = context["client"]
    headers = _assistant_headers(context)
    patient_id = context["patient_a"]["id"]
    denied = [
        ("GET", "/v1/dental/patients"),
        ("GET", "/v1/dental/appointments"),
        ("GET", f"/v1/dental/patients/{patient_id}/chart"),
        ("GET", f"/v1/dental/patients/{patient_id}/periodontogram"),
        ("POST", "/v1/dental/intelligence/run"),
        ("GET", f"/v1/dental/doctor/patients/{patient_id}/clinical-notes"),
        ("POST", f"/v1/dental/doctor/patients/{patient_id}/treatment-plans"),
        ("GET", f"/v1/dental/doctor/patients/{patient_id}/invoices"),
        ("POST", "/v1/dental/organisations"),
        ("GET", "/v1/dental/auth/workspaces"),
    ]
    bodies = {
        ("POST", "/v1/dental/intelligence/run"): {"goal": "Summarise clinical findings"},
        ("POST", f"/v1/dental/doctor/patients/{patient_id}/treatment-plans"): {
            "title": "Not allowed",
            "items": [{"description": "Not allowed"}],
        },
        ("POST", "/v1/dental/organisations"): {
            "name": "Not allowed",
            "organisation_type": "clinic",
        },
    }
    for method, path in denied:
        response = client.request(
            method,
            path,
            headers=headers,
            json=bodies.get((method, path)),
        )
        assert response.status_code == 403, (method, path, response.status_code, response.text)


def test_assistant_tenant_isolation_and_cross_clinic_account_management(assistant_api):
    context = assistant_api
    client = context["client"]
    headers = _assistant_headers(context)

    patients = client.get("/v1/dental/assistant/patients", headers=headers).json()["result"]
    assert {item["name"] for item in patients} == {"Synthetic Patient A"}

    appointments = client.get("/v1/dental/assistant/appointments", headers=headers).json()["result"]
    assert {item["id"] for item in appointments} == {context["appointment_a"]["id"]}
    assert "patient_id" not in appointments[0]

    invoices = client.get("/v1/dental/assistant/billing/invoices", headers=headers).json()["result"]
    assert {item["id"] for item in invoices} == {context["invoice_a"]["id"]}

    cross_appointment = client.patch(
        f"/v1/dental/assistant/appointments/{context['appointment_b']['id']}",
        headers=headers,
        json={"status": "confirmed"},
    )
    assert cross_appointment.status_code == 404

    cross_receipt = client.post(
        f"/v1/dental/assistant/billing/invoices/{context['invoice_b']['id']}/receipts",
        headers=headers,
        json={
            "amount_paise": 1000,
            "method": "cash",
            "idempotency_key": "assistant-cross-tenant-001",
        },
    )
    assert cross_receipt.status_code == 404

    owner = _owner_headers(context)
    cross_account = client.patch(
        f"/v1/dental/clinic-assistants/{context['assistant_id']}",
        headers=owner,
        json={"active": False},
    )
    assert cross_account.status_code == 200
    revoked = client.get("/v1/dental/assistant/me", headers=headers)
    assert revoked.status_code == 401


def test_doctor_token_cannot_be_used_as_an_assistant_token(assistant_api):
    context = assistant_api
    response = context["client"].get(
        "/v1/dental/assistant/patients",
        headers=_owner_headers(context),
    )
    assert response.status_code == 401


def test_assistant_cannot_reuse_a_revoked_session_after_logout(assistant_api):
    context = assistant_api
    client = context["client"]
    headers = _assistant_headers(context)
    logout = client.post("/v1/dental/assistant/auth/logout", headers=headers)
    assert logout.status_code == 200
    denied = client.get("/v1/dental/assistant/me", headers=headers)
    assert denied.status_code == 401


def test_assistant_session_persists_across_store_reopen_and_expiry_is_enforced(assistant_api, monkeypatch):
    context = assistant_api
    client = context["client"]
    headers = _assistant_headers(context)

    # Re-open the same SQLite database to prove the session is stored server-side,
    # not only held by the in-process store object.
    reopened_store = DentalStore()
    monkeypatch.setattr(dental_store, "_store", reopened_store)
    still_authenticated = client.get("/v1/dental/assistant/me", headers=headers)
    assert still_authenticated.status_code == 200
    assert still_authenticated.json()["user"]["role"] == "assistant"

    reopened_store._execute(
        "UPDATE dental_assistant_sessions SET expires_at=? WHERE assistant_id=?",
        (0, context["assistant_id"]),
    )
    expired = client.get("/v1/dental/assistant/me", headers=headers)
    assert expired.status_code == 401


def test_assistant_cannot_read_private_care_documents_messages_or_owner_billing(assistant_api):
    context = assistant_api
    client = context["client"]
    headers = _assistant_headers(context)
    patient_id = context["patient_a"]["id"]

    denied_gets = [
        f"/v1/dental/doctor/patients/{patient_id}/clinical-notes",
        f"/v1/dental/doctor/patients/{patient_id}/treatment-plans",
        f"/v1/dental/doctor/patients/{patient_id}/documents",
        f"/v1/dental/doctor/patients/{patient_id}/messages",
        "/v1/dental/billing/membership",
        "/v1/dental/auth/workspaces",
        "/v1/dental/organisations/org-assistant-a/workspaces",
    ]
    for path in denied_gets:
        response = client.get(path, headers=headers)
        assert response.status_code == 403, (path, response.status_code, response.text)

    # Patient-account invitation routes are intentionally absent from the public/account-free release.
    invite = client.post(
        f"/v1/dental/doctor/patients/{patient_id}/invite",
        headers=headers,
    )
    assert invite.status_code == 404, invite.text

    workspace_switch = client.post(
        "/v1/dental/auth/workspace/switch",
        headers=headers,
        json={"clinic_id": "clinic-assistant-b"},
    )
    assert workspace_switch.status_code == 403, workspace_switch.text

    membership_create = client.post(
        "/v1/dental/workspaces/clinic-assistant-a/memberships",
        headers=headers,
        json={"doctor_id": "doctor-assistant-owner", "role": "doctor"},
    )
    assert membership_create.status_code == 403, membership_create.text

    openapi_paths = client.get("/openapi.json").json()["paths"]
    assert not any("prescription" in path.lower() for path in openapi_paths), (
        "No prescription signing route should be exposed in this release."
    )


def test_non_admin_doctor_cannot_manage_clinic_assistants(assistant_api):
    context = assistant_api
    client = context["client"]
    store = context["store"]
    store.create_doctor(
        {
            "id": "doctor-assistant-staff",
            "email": "staff@example.test",
            "password_hash": hash_password("StaffPassword!123"),
            "role": "doctor",
            "clinic_id": "clinic-assistant-a",
        }
    )
    store.create_doctor_membership(
        "doctor-assistant-staff", "clinic-assistant-a", "doctor"
    )
    login = client.post(
        "/v1/dental/auth/password/login",
        json={"email": "staff@example.test", "password": "StaffPassword!123"},
    )
    assert login.status_code == 200, login.text
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    listed = client.get("/v1/dental/clinic-assistants", headers=headers)
    assert listed.status_code == 403, listed.text
    created = client.post(
        "/v1/dental/clinic-assistants",
        headers=headers,
        json={"email": "not-allowed@example.test", "password": "NotAllowedPassword!123"},
    )
    assert created.status_code == 403, created.text


def test_clinic_assistant_account_management_is_tenant_scoped(assistant_api):
    context = assistant_api
    client = context["client"]
    store = context["store"]

    store.create_doctor(
        {
            "id": "doctor-assistant-owner-b",
            "email": "owner-b@example.test",
            "password_hash": hash_password("OwnerBPassword!123"),
            "role": "admin",
            "clinic_id": "clinic-assistant-b",
        }
    )
    store.create_doctor_membership(
        "doctor-assistant-owner-b", "clinic-assistant-b", "owner"
    )
    owner_b_login = client.post(
        "/v1/dental/auth/password/login",
        json={"email": "owner-b@example.test", "password": "OwnerBPassword!123"},
    )
    assert owner_b_login.status_code == 200, owner_b_login.text
    owner_b_headers = {
        "Authorization": f"Bearer {owner_b_login.json()['access_token']}"
    }
    created = client.post(
        "/v1/dental/clinic-assistants",
        headers=owner_b_headers,
        json={"email": "reception-b@example.test", "password": "ReceptionBPassword!123"},
    )
    assert created.status_code == 201, created.text
    assistant_b_id = created.json()["result"]["id"]

    owner_a_list = client.get(
        "/v1/dental/clinic-assistants",
        headers=_owner_headers(context),
    )
    assert owner_a_list.status_code == 200, owner_a_list.text
    assert assistant_b_id not in {
        item["id"] for item in owner_a_list.json()["result"]
    }

    cross_tenant_deactivation = client.patch(
        f"/v1/dental/clinic-assistants/{assistant_b_id}",
        headers=_owner_headers(context),
        json={"active": False},
    )
    assert cross_tenant_deactivation.status_code == 404, cross_tenant_deactivation.text



def test_assistant_cannot_mutate_clinical_notes_plans_billing_documents_or_use_clinical_ai(assistant_api):
    context = assistant_api
    client = context["client"]
    headers = _assistant_headers(context)
    patient_id = context["patient_a"]["id"]
    invoice_id = context["invoice_a"]["id"]
    document_id = "assistant-denied-document"
    note_id = "assistant-denied-note"
    plan_id = "assistant-denied-plan"

    denied = [
        ("POST", f"/v1/dental/doctor/patients/{patient_id}/clinical-notes", {
            "title": "Not allowed",
            "content": "Synthetic denied write",
        }),
        ("PATCH", f"/v1/dental/doctor/clinical-notes/{note_id}", {
            "content": "Synthetic denied update",
            "expected_version": 1,
        }),
        ("POST", f"/v1/dental/doctor/patients/{patient_id}/messages", {
            "body": "Synthetic denied clinical message",
        }),
        ("PATCH", f"/v1/dental/doctor/treatment-plans/{plan_id}", {
            "status": "accepted",
            "expected_version": 1,
        }),
        ("POST", f"/v1/dental/doctor/patients/{patient_id}/invoices", {
            "idempotency_key": "assistant-denied-invoice-001",
            "items": [{
                "description": "Not allowed",
                "quantity_milli": 1000,
                "unit_price_paise": 1000,
                "tax_rate_bps": 0,
            }],
        }),
        ("POST", f"/v1/dental/doctor/invoices/{invoice_id}/issue", {
            "due_date": "2026-12-01",
        }),
        ("POST", f"/v1/dental/doctor/invoices/{invoice_id}/void", None),
        ("POST", f"/v1/dental/doctor/patients/{patient_id}/documents/upload-intent", {
            "file_name": "not-allowed.pdf",
            "content_type": "application/pdf",
            "size_bytes": 1024,
            "checksum_sha256": "a" * 64,
        }),
        ("POST", f"/v1/dental/doctor/documents/{document_id}/review", None),
        ("POST", "/v1/dental/ai/doctor/patient-summary", {"patient_id": patient_id}),
        ("POST", "/v1/dental/ai/doctor/treatment-plan", {"patient_id": patient_id}),
        ("POST", "/v1/dental/ai/doctor/chart-insights", {"patient_id": patient_id}),
        ("POST", "/v1/dental/ai/doctor/clinical-note", {
            "patient_id": patient_id,
            "visit_context": "Synthetic denied AI request",
        }),
        ("POST", "/v1/dental/ai/doctor/follow-up", {"patient_id": patient_id}),
        ("POST", "/v1/dental/ai/doctor/daily-summary", None),
        ("POST", "/v1/dental/ai/doctor/scan-analysis", {
            "patient_id": patient_id,
            "scan_reference": "synthetic-denied-scan",
        }),
        ("POST", "/v1/dental/ai/doctor/approve", {
            "patient_id": patient_id,
            "capability": "clinical_note",
            "action": "accepted",
            "content": {"text": "not allowed"},
        }),
    ]

    for method, path, payload in denied:
        kwargs = {"headers": headers}
        if payload is not None:
            kwargs["json"] = payload
        response = client.request(method, path, **kwargs)
        assert response.status_code == 403, (
            method, path, response.status_code, response.text
        )

def test_assistant_intake_rejects_whitespace_only_patient_names(assistant_api):
    context = assistant_api
    response = context["client"].post(
        "/v1/dental/assistant/patients",
        headers=_assistant_headers(context),
        json={"name": "  ", "phone": "9000000011"},
    )
    assert response.status_code == 422


def test_assistant_patient_and_appointment_writes_roll_back_if_audit_fails(assistant_api, monkeypatch):
    context = assistant_api
    client = context["client"]
    store = context["store"]
    headers = _assistant_headers(context)

    def fail_audit(*args, **kwargs):
        raise RuntimeError("audit unavailable")

    before_patients = store._execute(
        "SELECT COUNT(*) AS count FROM dental_patients WHERE clinic_id=?",
        ("clinic-assistant-a",),
    )[0]["count"]
    monkeypatch.setattr(DentalStore, "audit", fail_audit)

    with pytest.raises(RuntimeError, match="audit unavailable"):
        client.post(
            "/v1/dental/assistant/patients",
            headers=headers,
            json={"name": "Synthetic Rollback Patient", "phone": "9000000011"},
        )

    after_patients = store._execute(
        "SELECT COUNT(*) AS count FROM dental_patients WHERE clinic_id=?",
        ("clinic-assistant-a",),
    )[0]["count"]
    assert after_patients == before_patients

    before_status = store._execute(
        "SELECT status FROM dental_appointments WHERE id=?",
        (context["appointment_a"]["id"],),
    )[0]["status"]
    with pytest.raises(RuntimeError, match="audit unavailable"):
        client.patch(
            f"/v1/dental/assistant/appointments/{context['appointment_a']['id']}",
            headers=headers,
            json={"status": "confirmed"},
        )
    after_status = store._execute(
        "SELECT status FROM dental_appointments WHERE id=?",
        (context["appointment_a"]["id"],),
    )[0]["status"]
    assert after_status == before_status == "requested"


def test_assistant_login_rate_limit_uses_validated_client_ip(assistant_api):
    client = assistant_api["client"]
    path = "/v1/dental/assistant/auth/login"
    first_ip = {"CF-Connecting-IP": "198.51.100.10"}
    payload = {"email": "missing@example.test", "password": "not-the-password"}

    for _ in range(10):
        response = client.post(path, headers=first_ip, json=payload)
        assert response.status_code == 401

    blocked = client.post(path, headers=first_ip, json=payload)
    assert blocked.status_code == 429
    assert blocked.headers["retry-after"]

    # Render requests share a proxy socket IP. A second validated Cloudflare
    # client IP must have an independent rate-limit bucket.
    second_ip = {"CF-Connecting-IP": "198.51.100.11"}
    other_client = client.post(path, headers=second_ip, json=payload)
    assert other_client.status_code == 401


def test_doctor_login_rate_limit_uses_validated_client_ip(assistant_api):
    context = assistant_api
    client = context["client"]
    path = "/v1/dental/auth/password/login"
    payload = {"email": "missing@example.test", "password": "not-the-password"}
    first_ip = {"CF-Connecting-IP": "198.51.100.20"}

    for _ in range(10):
        response = client.post(path, headers=first_ip, json=payload)
        assert response.status_code == 401

    blocked = client.post(path, headers=first_ip, json=payload)
    assert blocked.status_code == 429
    assert blocked.headers["retry-after"]

    # Render's proxy socket is shared; a different validated Cloudflare
    # client IP must have an independent Doctor sign-in rate-limit bucket.
    second_ip = {"CF-Connecting-IP": "198.51.100.21"}
    other_client = client.post(path, headers=second_ip, json=payload)
    assert other_client.status_code == 401


def test_doctor_login_rate_limit_persists_across_store_instances(assistant_api, monkeypatch):
    context = assistant_api
    client = context["client"]
    path = "/v1/dental/auth/password/login"
    payload = {"email": "missing@example.test", "password": "not-the-password"}
    headers = {"CF-Connecting-IP": "198.51.100.30"}

    for _ in range(10):
        response = client.post(path, headers=headers, json=payload)
        assert response.status_code == 401

    # A second store object opens an independent database connection to the
    # same SQLite file; the shared counter must still reject the next attempt.
    second_store = DentalStore()
    monkeypatch.setattr(dental_auth, "get_dental_store", lambda: second_store)
    blocked = client.post(path, headers=headers, json=payload)
    assert blocked.status_code == 429
    assert blocked.json()["detail"]["code"] == "LOGIN_RATE_LIMITED"
    assert blocked.headers["retry-after"]


def test_guest_patient_booking_appears_in_assistant_queue_and_doctor_workspace(assistant_api, monkeypatch):
    """Guest intake, Assistant reception and Doctor schedule share one clinic record."""
    context = assistant_api
    client = context["client"]
    monkeypatch.setenv("DENTAL_MASTER_CLINIC_ID", "clinic-assistant-a")
    monkeypatch.setenv(
        "DENTAL_PUBLIC_BOOKING_HASH_KEY",
        "synthetic-public-booking-hash-key-32-bytes-minimum",
    )
    starts_at = (datetime.now(UTC) + timedelta(days=14)).replace(hour=4, minute=30, second=0, microsecond=0).isoformat()
    guest_response = client.post(
        "/v1/dental/public/appointments",
        json={
            "idempotency_key": "oralyn-cross-app-booking-00001",
            "name": "Synthetic Guest Patient",
            "phone": "9876543210",
            "starts_at": starts_at,
            "treatment_type": "Dental Check-up & Consultation",
            "intelligence_request": False,
        },
    )
    assert guest_response.status_code == 200, guest_response.text
    assert guest_response.json()["status"] == "requested"
    assert "patient_id" not in guest_response.json()
    assert "appointment" not in guest_response.json()

    assistant_response = client.get(
        "/v1/dental/assistant/appointments",
        headers=_assistant_headers(context),
    )
    assert assistant_response.status_code == 200, assistant_response.text
    assistant_rows = assistant_response.json()["result"]
    guest_row = next(
        row for row in assistant_rows
        if row["patient_name"] == "Synthetic Guest Patient"
    )
    assert guest_row["status"] == "requested"
    assert "note" not in guest_row
    assert "patient_id" not in guest_row

    doctor_response = client.get(
        "/v1/dental/appointments",
        headers=_owner_headers(context),
    )
    assert doctor_response.status_code == 200, doctor_response.text
    doctor_rows = doctor_response.json()
    doctor_row = next(
        row for row in doctor_rows
        if row["patient_name"] == "Synthetic Guest Patient"
    )
    assert doctor_row["status"] == "requested"
    assert doctor_row["patient_phone"] == "9876543210"

def test_doctor_login_rate_limit_falls_back_for_missing_or_malformed_forwarded_ip(assistant_api):
    """Untrusted/malformed forwarding values share the connection-peer bucket."""
    context = assistant_api
    client = context["client"]
    # The fixture's owner bootstrap login also used the TestClient peer IP.
    context["store"]._execute("DELETE FROM dental_rate_limit_buckets")
    path = "/v1/dental/auth/password/login"
    payload = {"email": "missing@example.test", "password": "not-the-password"}

    for attempt in range(10):
        headers = (
            {"CF-Connecting-IP": "not-an-ip"}
            if attempt % 2 == 0
            else {}
        )
        response = client.post(path, headers=headers, json=payload)
        assert response.status_code == 401

    blocked = client.post(
        path,
        headers={"CF-Connecting-IP": "still-not-an-ip"},
        json=payload,
    )
    assert blocked.status_code == 429
    assert blocked.headers["retry-after"]
