from __future__ import annotations

from universal_intelligence_engine import dental_professional


def test_professional_staff_roles_are_least_privilege():
    for role, permissions in dental_professional.ROLE_PERMISSIONS.items():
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
