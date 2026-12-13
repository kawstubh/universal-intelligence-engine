"""HTTP API for running UIE as a shared intelligence service."""

from __future__ import annotations

import hmac
import os
from typing import Any

from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from .contracts import IntelligenceRequest
from .engine import UniversalIntelligenceEngine
from .evaluation import BasicResponseEvaluator
from .memory import LearningMemory
from .persistent_memory import PersistentMemoryEngine
from .providers import FreePublicKnowledgeProvider, OpenAIResponsesReasoningProvider
from .sarvam import SarvamTokenFactoryReasoningProvider
from .web_knowledge import PublicWebKnowledgeStore
from .ingestion.pipeline import CrossDomainIngestionPipeline
from .service import IntelligenceService
from .public_demo import (
    close_public_demo_storage,
    initialize_public_demo_storage,
    router as public_demo_router,
)


class IntelligenceRunBody(BaseModel):
    goal: str = Field(min_length=1, max_length=12000)
    context: dict[str, Any] = Field(default_factory=dict)
    locale: str | None = None
    language: str | None = None
    constraints: dict[str, Any] = Field(default_factory=dict)
    autonomous: bool = False
    max_iterations: int = Field(default=3, ge=1, le=8)
    target_confidence: float = Field(default=0.72, ge=0.0, le=1.0)
    persist_memory: bool = True


class KnowledgeHarvestBody(BaseModel):
    urls: list[str] = Field(min_length=1, max_length=10)


def _selected_reasoning_provider():
    selected = os.getenv("UIE_REASONING_PROVIDER", "native").strip().lower()
    if selected == "sarvam":
        return SarvamTokenFactoryReasoningProvider()
    if selected == "openai":
        return OpenAIResponsesReasoningProvider()
    if selected == "native":
        return None
    if selected != "auto":
        raise RuntimeError("UIE_REASONING_PROVIDER must be auto, native, openai, or sarvam")
    if os.getenv("SARVAM_API_KEY"):
        return SarvamTokenFactoryReasoningProvider()
    if os.getenv("OPENAI_API_KEY"):
        return OpenAIResponsesReasoningProvider()
    return None


def build_service() -> IntelligenceService:
    web_knowledge = PublicWebKnowledgeStore(
        os.getenv("UIE_WEB_KNOWLEDGE_PATH", ".data/web_knowledge.sqlite3")
    )
    knowledge = FreePublicKnowledgeProvider(web_knowledge=web_knowledge)
    reasoning = _selected_reasoning_provider()
    memory = LearningMemory(
        os.getenv("UIE_MEMORY_PATH", ".data/learning.jsonl")
    )
    engine = UniversalIntelligenceEngine(
        knowledge=knowledge,
        reasoning=reasoning,
        evaluator=BasicResponseEvaluator(),
        learning_store=memory,
        lesson_memory=PersistentMemoryEngine(
            os.getenv("UIE_PERSISTENT_MEMORY_PATH", ".data/persistent_memory.sqlite3")
        ),
    )
    return IntelligenceService(engine)


app = FastAPI(
    title="Universal Intelligence Engine",
    version="0.5.1",
    description="Shared intelligence API for research, reasoning, applications and agents.",
)
service = build_service()
_background_scheduler = None

# Browser access is restricted to explicit Oralyn origins. Add preview origins
# through UIE_CORS_ORIGINS; do not use wildcard origins or credentials.
_cors_origins = {
    "https://oralyn.co.in",
    "https://www.oralyn.co.in",
    *[item.strip() for item in os.getenv("UIE_CORS_ORIGINS", "").split(",") if item.strip()],
}
app.add_middleware(
    CORSMiddleware,
    allow_origins=sorted(_cors_origins),
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization"],
)
app.include_router(public_demo_router)

@app.on_event("startup")
async def start_public_demo_storage() -> None:
    if os.getenv("PUBLIC_UIE_DEMO_ENABLED", "false").strip().lower() in {"1", "true", "yes", "on"}:
        await initialize_public_demo_storage()

@app.on_event("shutdown")
async def stop_public_demo_storage() -> None:
    await close_public_demo_storage()


@app.on_event("startup")
async def start_background_learning() -> None:
    """Enable autonomous harvesting only when explicitly opted in by deployment config."""
    global _background_scheduler
    if os.getenv("UIE_BACKGROUND_SCHEDULER_ENABLED", "false").strip().lower() not in {"1", "true", "yes", "on"}:
        return
    from .learning.scheduler import CuriosityScheduler
    _background_scheduler = CuriosityScheduler(
        state_path=os.getenv("UIE_SCHEDULER_STATE_PATH", ".data/learning_scheduler.sqlite3"),
        interval_seconds=float(os.getenv("UIE_SCHEDULER_INTERVAL_SECONDS", "300")),
    )
    await _background_scheduler.start()


@app.on_event("shutdown")
async def stop_background_learning() -> None:
    if _background_scheduler is not None:
        await _background_scheduler.stop()


def _authorize(authorization: str | None) -> None:
    # Environment dashboards and HTTP clients can preserve accidental outer
    # whitespace. Normalize only surrounding whitespace and scheme casing;
    # never trim or otherwise rewrite the credential itself.
    expected = (os.getenv("UIE_API_KEY") or "").strip()
    if not expected:
        raise HTTPException(
            status_code=503,
            detail="UIE_API_KEY is not configured; API access is fail-closed.",
        )

    # Accept a raw key or the standard Bearer form. This keeps the header
    # usable from Swagger's plain Authorization input as well as API clients.
    # Also tolerate an environment value accidentally stored with "Bearer ".
    if expected[:7].lower() == "bearer ":
        expected = expected[7:].strip()

    supplied = authorization.strip() if authorization else ""
    parts = supplied.split()
    if len(parts) == 2 and parts[0].lower() == "bearer":
        supplied = parts[1]
    elif len(parts) != 1:
        supplied = ""

    if not supplied or not hmac.compare_digest(supplied, expected):
        raise HTTPException(status_code=401, detail="Invalid API credentials")


@app.get("/health")
def health() -> dict[str, Any]:
    selected = os.getenv("UIE_REASONING_PROVIDER", "native").strip().lower()
    if selected == "auto":
        selected = "sarvam" if os.getenv("SARVAM_API_KEY") else ("openai" if os.getenv("OPENAI_API_KEY") else "native")
    if selected == "sarvam":
        model = os.getenv("SARVAM_MODEL", "sarvam-105b")
        configured = bool(os.getenv("SARVAM_API_KEY"))
    elif selected == "openai":
        model = os.getenv("OPENAI_MODEL", "configured")
        configured = bool(os.getenv("OPENAI_API_KEY"))
    else:
        model = "native"
        configured = True
    return {
        "status": "ok",
        "engine": "universal-intelligence-engine",
        "version": "0.5.1",
        "providers": {
            "knowledge": True,
            "knowledge_provider": "wikipedia+europe-pmc-public-api",
            "knowledge_mode": "best-effort-public-sources",
            "knowledge_limitations": "Not broad web search; evidence may be empty if public sources are unavailable or return no results.",
            "reasoning": True,
            "reasoning_provider": "sarvam-token-factory" if selected == "sarvam" else ("openai-responses" if selected == "openai" else "native"),
            "reasoning_model": model,
            "reasoning_configured": configured,
        },
    }


@app.post("/v1/intelligence/run")
def run_intelligence(
    body: IntelligenceRunBody,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _authorize(authorization)
    try:
        request = IntelligenceRequest(
            goal=body.goal,
            context=body.context,
            locale=body.locale,
            language=body.language,
            constraints=body.constraints,
        )
        result = (
            service.engine.run_autonomous(
                request,
                max_iterations=body.max_iterations,
                target_confidence=body.target_confidence,
                persist_memory=body.persist_memory,
            )
            if body.autonomous
            else service.execute(request, persist_memory=body.persist_memory)
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return {
        "answer": result.answer,
        "evidence": [item.__dict__ for item in result.evidence],
        "actions": list(result.actions),
        "confidence": result.confidence,
        "metadata": dict(result.metadata),
    }


@app.get("/v1/knowledge/stats")
def knowledge_stats(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _authorize(authorization)
    store = PublicWebKnowledgeStore(
        os.getenv("UIE_WEB_KNOWLEDGE_PATH", ".data/web_knowledge.sqlite3")
    )
    from .learning.contradiction import ContradictionEngine
    claims = ContradictionEngine(os.getenv("UIE_CLAIM_MEMORY_PATH", ".data/claim_memory.sqlite3"))
    scheduler_metrics = (_background_scheduler.health() if _background_scheduler is not None else {"enabled": False, "status": "disabled_by_configuration"})
    return {"status": "ok", "corpus": store.stats(),
            "claims": {"total": len(claims.get_claims()), "contradictions": len(claims.contradictions())},
            "background_learning": scheduler_metrics,
            "mode": "bounded-public-web-harvesting-and-claim-distillation",
            "limitations": ["approved-domain allowlist", "robots.txt required",
                            "rule-based extraction; claims remain unverified", "no model-weight training"]}


@app.post("/v1/knowledge/queue/seed")
def seed_knowledge_queue(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _authorize(authorization)
    store = PublicWebKnowledgeStore(os.getenv("UIE_WEB_KNOWLEDGE_PATH", ".data/web_knowledge.sqlite3"))
    pipeline = CrossDomainIngestionPipeline(store, os.getenv("UIE_INGESTION_QUEUE_PATH", ".data/ingestion_queue.sqlite3"))
    return {"status": "ok", **pipeline.seed(), "queue": pipeline.stats()}


@app.post("/v1/knowledge/queue/discover")
def discover_knowledge_queue(
    max_sources: int = 3,
    max_urls_per_source: int = 20,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _authorize(authorization)
    store = PublicWebKnowledgeStore(os.getenv("UIE_WEB_KNOWLEDGE_PATH", ".data/web_knowledge.sqlite3"))
    pipeline = CrossDomainIngestionPipeline(store, os.getenv("UIE_INGESTION_QUEUE_PATH", ".data/ingestion_queue.sqlite3"))
    return {"status": "ok", **pipeline.discover(max_sources, max_urls_per_source)}


@app.post("/v1/knowledge/queue/run")
def run_knowledge_queue(
    limit: int = 5,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _authorize(authorization)
    store = PublicWebKnowledgeStore(os.getenv("UIE_WEB_KNOWLEDGE_PATH", ".data/web_knowledge.sqlite3"))
    pipeline = CrossDomainIngestionPipeline(store, os.getenv("UIE_INGESTION_QUEUE_PATH", ".data/ingestion_queue.sqlite3"))
    return {"status": "ok", **pipeline.run_batch(limit)}


@app.post("/v1/knowledge/harvest")
def harvest_public_knowledge(
    body: KnowledgeHarvestBody,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _authorize(authorization)
    store = PublicWebKnowledgeStore(
        os.getenv("UIE_WEB_KNOWLEDGE_PATH", ".data/web_knowledge.sqlite3")
    )
    results = []
    for url in body.urls:
        try:
            results.append(store.ingest_url(url))
        except ValueError as exc:
            results.append({"url": url, "status": "rejected", "reason": str(exc)})
    return {"results": results, "corpus": store.stats()}
