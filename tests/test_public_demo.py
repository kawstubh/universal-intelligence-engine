"""Tests for the privacy boundary and public synthetic UIE demo."""
from __future__ import annotations

import asyncio
import pytest
from fastapi import HTTPException

from universal_intelligence_engine.public_demo import (
    _CASES,
    _demo_enabled,
    contains_personal_data,
    public_demo_cases,
)

def test_demo_is_disabled_by_default(monkeypatch):
    monkeypatch.delenv("PUBLIC_UIE_DEMO_ENABLED", raising=False)
    assert _demo_enabled() is False

@pytest.mark.parametrize("value", [
    "Call me at +91 98765 43210",
    "Email me at test@example.com",
    "Aadhaar 1234 5678 9012",
    "DOB 12/04/1988",
    "Date 1988-04-12",
])
def test_personal_data_patterns_are_rejected(value):
    assert contains_personal_data(value)

@pytest.mark.parametrize("value", [
    "What are common causes of tooth sensitivity?",
    "How does a dentist assess gum health?",
    "Can you explain the difference between a bridge and an implant?",
])
def test_general_questions_are_not_flagged(value):
    assert not contains_personal_data(value)

def test_only_three_fixed_synthetic_cases_exist():
    assert set(_CASES) == {"gum-health", "tooth-sensitivity", "missing-tooth-options"}
    assert all("Fictional" in item["summary"] for item in _CASES.values())

def test_case_catalog_is_hidden_when_demo_disabled(monkeypatch):
    monkeypatch.setenv("PUBLIC_UIE_DEMO_ENABLED", "false")
    async def call():
        await public_demo_cases()
    with pytest.raises(HTTPException) as exc:
        asyncio.run(call())
    assert exc.value.status_code == 404
