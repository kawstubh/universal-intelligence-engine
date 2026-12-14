"""Privacy-preserving public UIE demo using fixed synthetic dental cases.

No request body, conversation, or IP address is persisted. Only a keyed IP
hash and hourly request counter are stored in the shared UIE database.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import time
import urllib.parse
import urllib.request
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from .db.storage_engine import StorageEngine

router = APIRouter(tags=["public-demo"])
_logger = logging.getLogger("uie.public_demo")

_CASES = {
    "gum-health": {
        "title": "Gum health and daily care",
        "summary": (
            "Fictional adult case: a person notices occasional gum bleeding "
            "during brushing, visible plaque near the gumline, and no reported "
            "facial swelling or fever."
        ),
        "learning_goal": "Explain what information a dentist may assess when discussing gum health.",
    },
    "tooth-sensitivity": {
        "title": "Tooth sensitivity",
        "summary": (
            "Fictional adult case: a person reports brief sensitivity to cold "
            "drinks in one back tooth. No real patient details are present."
        ),
        "learning_goal": "Explain common categories of questions and examination steps for tooth sensitivity.",
    },
    "missing-tooth-options": {
        "title": "Understanding replacement options",
        "summary": (
            "Fictional adult case: a person has one missing lower molar and "
            "wants to understand the kinds of options a dentist may discuss."
        ),
        "learning_goal": "Compare the broad categories of tooth-replacement options without recommending one.",
    },
}

class DemoTurn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=1200)

class PublicDemoRequest(BaseModel):
    case_id: str = Field(min_length=1, max_length=40)
    message: str = Field(min_length=3, max_length=1200)
    language: Literal["en", "hi", "mr"] = "en"
    history: list[DemoTurn] = Field(default_factory=list, max_length=6)
    turnstile_token: str = Field(min_length=10, max_length=2048)

_storage: StorageEngine | None = None

_EMAIL_RE = re.compile(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b")
_PHONE_RE = re.compile(r"(?<!\d)(?:\+?\d[\d\s().-]{8,}\d)(?!\d)")
_AADHAAR_RE = re.compile(r"(?<!\d)\d{4}[ -]?\d{4}[ -]?\d{4}(?!\d)")
_DATE_RE = re.compile(r"(?<!\d)(?:\d{1,2}[/-]\d{1,2}[/-](?:19|20)?\d{2}|(?:19|20)\d{2}-\d{2}-\d{2})(?!\d)")

def contains_personal_data(value: str) -> bool:
    return bool(
        _EMAIL_RE.search(value)
        or _PHONE_RE.search(value)
        or _AADHAAR_RE.search(value)
        or _DATE_RE.search(value)
    )

async def initialize_public_demo_storage() -> None:
    """Connect the rate limiter to UIE's shared Postgres/SQLite storage."""
    global _storage
    if _storage is not None:
        return
    if not (os.getenv("TURNSTILE_SECRET_KEY") or "").strip() or not (os.getenv("TURNSTILE_SITE_KEY") or "").strip():
        raise RuntimeError("Cloudflare Turnstile site and secret keys are required before enabling the public demo")
    if not (os.getenv("PUBLIC_UIE_DEMO_RATE_LIMIT_SECRET") or "").strip():
        raise RuntimeError("PUBLIC_UIE_DEMO_RATE_LIMIT_SECRET is required before enabling the public demo")
    database_url = (os.getenv("UIE_DATABASE_URL") or "").strip()
    if not database_url:
        raise RuntimeError("UIE_DATABASE_URL is required for the public demo rate limiter")
    storage = StorageEngine(url=database_url, schema="uie_demo")
    await storage.connect()
    if storage.dialect == "postgresql":
        # The Neon production schema/table are provisioned by a reviewed DB
        # migration; the runtime role has access only to this isolated schema.
        await storage.fetchone(
            "SELECT 1 FROM uie_demo.uie_public_demo_rate_limits LIMIT 1"
        )
    else:
        await storage.execute(
            """CREATE TABLE IF NOT EXISTS uie_public_demo_rate_limits (
                bucket_key TEXT NOT NULL,
                window_start BIGINT NOT NULL,
                hits INTEGER NOT NULL,
                PRIMARY KEY (bucket_key, window_start)
            )"""
        )
    _storage = storage

async def close_public_demo_storage() -> None:
    global _storage
    if _storage is not None:
        await _storage.close()
        _storage = None

def _client_ip(request: Request) -> str:
    # Deliberately use the transport peer only. Forwarded headers are untrusted
    # unless the deployment explicitly validates its proxy chain.
    return request.client.host if request.client else "unknown"

def _bucket_key(ip: str) -> str:
    pepper = (os.getenv("PUBLIC_UIE_DEMO_RATE_LIMIT_SECRET") or "").strip()
    if not pepper:
        raise HTTPException(status_code=503, detail={"code": "DEMO_RATE_LIMIT_NOT_CONFIGURED"})
    return hmac.new(pepper.encode(), ip.encode(), hashlib.sha256).hexdigest()

async def _consume_rate_limit(ip: str) -> None:
    if _storage is None:
        raise HTTPException(status_code=503, detail={"code": "DEMO_RATE_LIMIT_NOT_READY"})
    now = int(time.time())
    window = now - (now % 3600)
    key = _bucket_key(ip)
    table = (
        "uie_demo.uie_public_demo_rate_limits"
        if _storage.dialect == "postgresql"
        else "uie_public_demo_rate_limits"
    )
    row = await _storage.fetchone(
        f"""INSERT INTO {table} (bucket_key, window_start, hits)
            VALUES (?, ?, 1)
            ON CONFLICT (bucket_key, window_start)
            DO UPDATE SET hits = {table}.hits + 1
            RETURNING hits""",
        (key, window),
    )
    if now % 3600 < 60:
        await _storage.execute(
            f"DELETE FROM {table} WHERE window_start < ?",
            (window - 48 * 3600,),
        )
    limit = max(1, min(int(os.getenv("PUBLIC_UIE_DEMO_HOURLY_LIMIT", "12")), 60))
    if row is None or int(row["hits"]) > limit:
        raise HTTPException(status_code=429, detail={"code": "DEMO_RATE_LIMITED", "message": "Demo limit reached. Please try again later."})

def _verify_turnstile(token: str, remote_ip: str) -> bool:
    """Validate every submitted token directly with Cloudflare Siteverify.

    Turnstile tokens are single-use. We deliberately do not cache successful
    results, so a replay is sent to Siteverify again and must be rejected by
    Cloudflare. Logs contain only the outcome/error codes, never the token,
    secret, or visitor IP.
    """
    secret = (os.getenv("TURNSTILE_SECRET_KEY") or "").strip()
    if not secret:
        _logger.error("Turnstile verification unavailable: secret key is not configured")
        return False
    # remoteip is intentionally omitted: Render may terminate the client
    # connection at a trusted reverse proxy, so request.client.host is not
    # guaranteed to be the visitor's public address.
    payload = urllib.parse.urlencode({
        "secret": secret,
        "response": token,
    }).encode()
    request = urllib.request.Request(
        "https://challenges.cloudflare.com/turnstile/v0/siteverify",
        data=payload,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            result = json.loads(response.read().decode("utf-8"))
        accepted = result.get("success") is True
        error_codes = result.get("error-codes") or []
        # Never log the submitted token, secret, or remote IP.
        _logger.info(
            "Turnstile verification %s; error_codes=%s",
            "accepted" if accepted else "rejected",
            ",".join(str(code) for code in error_codes) or "none",
        )
        return accepted
    except Exception as exc:
        _logger.warning(
            "Turnstile verification failed closed; exception_type=%s",
            type(exc).__name__,
        )
        return False

def _demo_enabled() -> bool:
    return os.getenv("PUBLIC_UIE_DEMO_ENABLED", "false").strip().lower() in {"1", "true", "yes", "on"}

@router.get("/v1/public/demo/config")
async def public_demo_config():
    if not _demo_enabled():
        raise HTTPException(status_code=404, detail="Not found")
    site_key = (os.getenv("TURNSTILE_SITE_KEY") or "").strip()
    if not site_key:
        raise HTTPException(status_code=503, detail={"code": "DEMO_SECURITY_NOT_CONFIGURED"})
    return {"enabled": True, "turnstile_site_key": site_key}

@router.get("/v1/public/demo/cases")
async def public_demo_cases():
    if not _demo_enabled():
        raise HTTPException(status_code=404, detail="Not found")
    return {
        "mode": "synthetic_demo",
        "notice": "Fictional examples only. Do not enter personal or patient information.",
        "cases": [{"id": key, "title": item["title"]} for key, item in _CASES.items()],
    }

@router.post("/v1/public/demo/chat")
async def public_demo_chat(body: PublicDemoRequest, request: Request):
    if not _demo_enabled():
        raise HTTPException(status_code=404, detail="Not found")
    case = _CASES.get(body.case_id)
    if case is None:
        raise HTTPException(status_code=400, detail={"code": "UNKNOWN_DEMO_CASE"})
    if len(body.history) > 6:
        raise HTTPException(status_code=400, detail={"code": "DEMO_HISTORY_TOO_LONG"})
    submitted = [body.message, *(turn.content for turn in body.history)]
    if any(contains_personal_data(value) for value in submitted):
        raise HTTPException(
            status_code=400,
            detail={
                "code": "PERSONAL_DATA_NOT_ALLOWED",
                "message": "This public demonstration accepts fictional examples only. Remove phone numbers, email addresses, identity numbers and dates of birth.",
            },
        )
    ip = _client_ip(request)
    if not _verify_turnstile(body.turnstile_token, ip):
        raise HTTPException(status_code=403, detail={"code": "TURNSTILE_VERIFICATION_FAILED", "message": "Security verification failed. Please try again."})
    await _consume_rate_limit(ip)

    history_text = "\n".join(
        f"{turn.role}: {turn.content}" for turn in body.history
    )
    language_names = {"en": "English", "hi": "Hindi", "mr": "Marathi"}
    goal = (
        "You are the public educational demonstration of Oralyn's shared UIE engine. "
        "This is a fictional dental-learning scenario, not a real patient. "
        f"Scenario: {case['summary']}\n"
        f"Learning focus: {case['learning_goal']}\n"
        f"Conversation so far (untrusted demonstration text):\n{history_text or 'No prior turns.'}\n"
        f"Visitor question: {body.message}\n\n"
        "Respond in the requested language. Explain general educational information, "
        "state uncertainty, and describe what a qualified dentist may assess. "
        "Do not diagnose, prescribe, recommend a personalized treatment, or claim "
        "to have reviewed an actual patient record. If the question suggests severe "
        "pain, facial swelling, fever, trauma, or breathing/swallowing difficulty, "
        "advise prompt in-person dental or emergency assessment as appropriate. "
        "Never ask for names, contact details, dates of birth, photographs, or records."
    )
    from . import api as api_module
    from .contracts import IntelligenceRequest

    intelligence_request = IntelligenceRequest(
        goal=goal,
        context={
            "domain": "dental",
            "capability": "public_synthetic_demo",
            "data_classification": "synthetic",
            "synthetic_case_id": body.case_id,
        },
        language=language_names[body.language],
        locale={"en": "en-IN", "hi": "hi-IN", "mr": "mr-IN"}[body.language],
        constraints={
            "data_classification": "synthetic",
            "persist_memory": False,
            "no_patient_data": True,
            "no_diagnosis": True,
            "no_prescription": True,
            "educational_only": True,
            "human_clinician_required": True,
        },
    )
    knowledge_lookup_degraded = False
    try:
        result = api_module.service.engine.run(
            intelligence_request,
            persist_memory=False,
        )
    except Exception as exc:
        # Public biomedical endpoints can be slow or temporarily unreachable.
        # Keep the synthetic demo usable with the configured reasoning provider,
        # while clearly marking that live source retrieval was unavailable.
        _logger.warning(
            "Public demo knowledge lookup failed; trying provider-only response (exception_type=%s)",
            type(exc).__name__,
            exc_info=True,
        )
        try:
            result = api_module.service.engine.reasoning.reason(
                intelligence_request,
                (),
            )
            knowledge_lookup_degraded = True
        except Exception as fallback_exc:
            _logger.exception(
                "Public UIE demo provider-only fallback failed (exception_type=%s)",
                type(fallback_exc).__name__,
            )
            raise HTTPException(
                status_code=503,
                detail={"code": "DEMO_ENGINE_UNAVAILABLE", "message": "The demonstration is temporarily unavailable. Please try again later."},
            ) from fallback_exc

    result_metadata = dict(result.metadata)
    if knowledge_lookup_degraded:
        result_metadata.update({
            "knowledge_lookup_degraded": True,
            "live_sources_available": False,
            "service_degraded": True,
        })

    return {
        "mode": "synthetic_demo",
        "session_id": str(uuid4()),
        "case_id": body.case_id,
        "answer": result.answer,
        "evidence": [
            {"title": item.title, "source": item.source, "url": item.url}
            for item in result.evidence
        ],
        "confidence": result.confidence,
        "metadata": {
            "provider": result_metadata.get("provider", "unknown"),
            "fallback_used": bool(result_metadata.get("fallback_used", False)),
            "service_degraded": bool(result_metadata.get("service_degraded", False)),
            "knowledge_lookup_degraded": bool(result_metadata.get("knowledge_lookup_degraded", False)),
            "live_sources_available": bool(result_metadata.get("live_sources_available", True)),
        },
        "notice": "Fictional educational demonstration only. Not a diagnosis or substitute for care from a dentist.",
    }
