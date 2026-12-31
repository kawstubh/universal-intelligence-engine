"""Regression tests for Oralyn multi-tenant workspace boundaries.

These tests exercise server-side organisation membership checks independently
of the portal UI. A workspace identifier supplied by a client is never proof
of access; the authenticated actor's memberships remain authoritative.
"""
import pytest
from fastapi import HTTPException

from universal_intelligence_engine import dental_api


class WorkspaceStore:
    def __init__(self, workspaces=None, organisations=None):
        self._workspaces = workspaces or []
        self._organisations = organisations or []

    def organisations_for_doctor(self, doctor_id):
        return self._organisations

    def workspaces_for_doctor(self, doctor_id):
        return self._workspaces


def test_clinic_context_is_required_and_never_defaults_to_another_tenant():
    with pytest.raises(HTTPException) as exc:
        dental_api._clinic_id({"id": "doctor-without-workspace"})
    assert exc.value.status_code == 403
    assert exc.value.detail["code"] == "CLINIC_CONTEXT_REQUIRED"


def test_organisation_admin_requires_active_workspace_in_same_organisation():
    store = WorkspaceStore(
        workspaces=[
            {"id": "clinic-a", "organisation_id": "org-a", "role": "owner"}
        ],
        organisations=[{"id": "org-a"}],
    )
    actor = {"id": "doctor-a", "clinic_id": "clinic-a", "role": "owner"}
    result = dental_api._require_organisation_admin(store, actor, "org-a")
    assert result["id"] == "clinic-a"


def test_organisation_admin_cannot_manage_another_tenant():
    store = WorkspaceStore(
        workspaces=[
            {"id": "clinic-a", "organisation_id": "org-a", "role": "owner"}
        ],
        organisations=[{"id": "org-a"}],
    )
    actor = {"id": "doctor-a", "clinic_id": "clinic-a", "role": "owner"}
    with pytest.raises(HTTPException) as exc:
        dental_api._require_organisation_admin(store, actor, "org-b")
    assert exc.value.status_code == 403
    assert exc.value.detail["code"] == "ORGANISATION_ACCESS_DENIED"


def test_doctor_cannot_be_assigned_to_unrelated_organisation():
    store = WorkspaceStore(
        workspaces=[],
        organisations=[{"id": "org-a"}],
    )
    doctor = {"id": "doctor-b", "clinic_id": "clinic-b"}
    with pytest.raises(HTTPException) as exc:
        dental_api._require_doctor_same_organisation(store, doctor, "org-a")
    assert exc.value.status_code == 403
    assert exc.value.detail["code"] == "DOCTOR_ORGANISATION_MISMATCH"


def test_doctor_can_be_assigned_within_home_organisation():
    class Store(WorkspaceStore):
        def _execute(self, sql, params=()):
            assert "FROM dental_clinics WHERE id=" in sql
            return [{
                "id": "clinic-b",
                "organisation_id": "org-a",
                "name": "Branch B",
                "clinic_type": "branch",
                "parent_clinic_id": "clinic-a",
                "active": True,
                "created_at": "2026-01-01T00:00:00Z",
            }]

    store = Store()
    doctor = {"id": "doctor-b", "clinic_id": "clinic-b"}
    dental_api._require_doctor_same_organisation(store, doctor, "org-a")
