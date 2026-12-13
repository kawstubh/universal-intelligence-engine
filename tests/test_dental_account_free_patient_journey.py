"""The shared UIE service must not expose Dental patient or booking APIs.

Those application workflows belong to the separately authenticated Oralyn
Dental API. The shared engine exposes only its own intelligence contracts.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from universal_intelligence_engine.api import app


@pytest.fixture
def client():
    return TestClient(app)


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/v1/dental/patient/linked-records"),
        ("POST", "/v1/dental/patient/link"),
        ("GET", "/v1/dental/patient/appointments"),
        ("POST", "/v1/dental/patient/appointments"),
        ("GET", "/v1/dental/patient/chart"),
        ("GET", "/v1/dental/patient/treatment-plans"),
        ("GET", "/v1/dental/patient/invoices"),
        ("GET", "/v1/dental/patient/receipts"),
        ("GET", "/v1/dental/ai/patient/profile"),
        ("GET", "/v1/dental/ai/patient/history"),
        ("DELETE", "/v1/dental/ai/patient/history"),
        ("POST", "/v1/dental/ai/patient/chat"),
        ("POST", "/v1/dental/ai/patient/triage"),
        ("POST", "/v1/dental/ai/patient/treatment-explanation"),
        ("POST", "/v1/dental/ai/patient/aftercare"),
        ("POST", "/v1/dental/ai/patient/device"),
        ("POST", "/v1/dental/ai/patient/recall"),
        ("POST", "/v1/dental/doctor/patients/synthetic-patient/invite"),
        ("POST", "/v1/dental/public/appointments"),
    ],
)
def test_dental_application_routes_are_not_exposed_by_shared_uie(
    client: TestClient, method: str, path: str
):
    response = client.request(method, path, json={})
    assert response.status_code == 404, response.text


def test_shared_uie_openapi_contains_no_dental_application_routes():
    paths = app.openapi()["paths"]
    assert not any(path.startswith("/v1/dental/") for path in paths)
