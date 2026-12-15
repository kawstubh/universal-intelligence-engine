"""HTTP API for running UIE as a shared intelligence service."""

from __future__ import annotations

import hmac
import os
import re
import asyncio
import threading
from pathlib import Path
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
from .learning.autonomous_learner import AutonomousLearner
from .learning.cognitive_memory import CognitiveMemoryEngine
from .learning.deep_reflexion import DeepReflexionEngine
from .learning.heuristic_memory import HeuristicMemory
from .reasoning.deliberation import UIEReasoningCoordinator
from .reasoning.tool_reflexion import ToolReflexionEngine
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
    if selected == "sarvam": return SarvamTokenFactoryReasoningProvider()
    if selected == "openai": return OpenAIResponsesReasoningProvider()
    if selected == "native": return None
    if selected != "auto": raise RuntimeError("UIE_REASONING_PROVIDER must be auto, native, openai, or sarvam")
    if os.getenv("SARVAM_API_KEY"): return SarvamTokenFactoryReasoningProvider()
    if os.getenv("OPENAI_API_KEY"): return OpenAIResponsesReasoningProvider()
    return None


class LearningRunBody(BaseModel):
    query: str = Field(default="scheduled epistemic curiosity: investigate unresolved, low-confidence, or stale knowledge", min_length=1, max_length=300)


DEFAULT_PROJECTS = frozenset({"default", "cuescene", "oralyn", "dental", "uie", "vedicheart", "saisha"})
_PROJECT_ID_RE = re.compile(r"^[a-z][a-z0-9-]{0,39}$")


def resolve_project_id(value: str | None) -> str:
    project_id = (value or "default").strip().lower()
    if not _PROJECT_ID_RE.fullmatch(project_id): raise ValueError("X-UIE-Project must be a lowercase project slug")
    configured = {item.strip().lower() for item in os.getenv("UIE_ALLOWED_PROJECTS", ",".join(sorted(DEFAULT_PROJECTS))).split(",") if item.strip()}
    if project_id not in configured: raise PermissionError("Project is not enabled in UIE_ALLOWED_PROJECTS")
    return project_id


def _project_data_path(project_id: str, filename: str, legacy_env: str | None = None) -> Path:
    if project_id == "default" and legacy_env and os.getenv(legacy_env): return Path(os.environ[legacy_env])
    return Path(os.getenv("UIE_DATA_ROOT", ".data/projects")) / project_id / filename


def _ingestion_pipeline(project_id: str) -> CrossDomainIngestionPipeline:
    from .learning.contradiction import ContradictionEngine
    store = PublicWebKnowledgeStore(str(_project_data_path(project_id, "web_knowledge.sqlite3", "UIE_WEB_KNOWLEDGE_PATH")))
    claims = ContradictionEngine(str(_project_data_path(project_id, "claim_memory.sqlite3", "UIE_CLAIM_MEMORY_PATH")))
    queue_path = str(_project_data_path(project_id, "ingestion_queue.sqlite3", "UIE_INGESTION_QUEUE_PATH"))
    return CrossDomainIngestionPipeline(store, queue_path, claim_memory=claims)


def _authorize_project(authorization: str | None, project_id: str) -> None:
    env_name = "UIE_API_KEY" if project_id == "default" else "UIE_API_KEY_" + re.sub(r"[^A-Z0-9]", "_", project_id.upper())
    expected = (os.getenv(env_name) or "").strip()
    if not expected: raise PermissionError(f"UIE credentials are not configured for project '{project_id}'")
    if expected[:7].lower() == "bearer ": expected = expected[7:].strip()
    supplied = authorization.strip() if authorization else ""
    parts = supplied.split()
    if len(parts) == 2 and parts[0].lower() == "bearer": supplied = parts[1]
    elif len(parts) != 1: supplied = ""
    if not supplied or not hmac.compare_digest(supplied, expected): raise PermissionError("Invalid UIE project credentials")


def _require_project(authorization: str | None, requested_project: str | None) -> str:
    try:
        project_id = resolve_project_id(requested_project)
        _authorize_project(authorization, project_id)
    except ValueError as exc: raise HTTPException(status_code=400, detail=str(exc)) from exc
    except PermissionError as exc:
        status = 503 if "not configured" in str(exc) else (403 if "not enabled" in str(exc) else 401)
        raise HTTPException(status_code=status, detail=str(exc)) from exc
    return project_id


def build_service(project_id: str = "default") -> IntelligenceService:
    web_knowledge = PublicWebKnowledgeStore(
        str(_project_data_path(project_id, "web_knowledge.sqlite3", "UIE_WEB_KNOWLEDGE_PATH"))
    )
    knowledge = FreePublicKnowledgeProvider(web_knowledge=web_knowledge)
    reasoning = _selected_reasoning_provider()
    memory = LearningMemory(
        str(_project_data_path(project_id, "learning.jsonl", "UIE_MEMORY_PATH"))
    )
    claim_path = str(_project_data_path(project_id, "claim_memory.sqlite3", "UIE_CLAIM_MEMORY_PATH"))
    # Every service gets its own reasoning/heuristic/cognitive memory namespace.
    cognitive_memory = CognitiveMemoryEngine(claim_path)
    reflexion = ToolReflexionEngine(memory=HeuristicMemory(claim_path))
    reasoning_coordinator = UIEReasoningCoordinator(
        reflexion=reflexion,
        deep_reflexion=DeepReflexionEngine(memory=cognitive_memory),
    )
    engine = UniversalIntelligenceEngine(
        knowledge=knowledge,
        reasoning=reasoning,
        evaluator=BasicResponseEvaluator(),
        learning_store=memory,
        lesson_memory=PersistentMemoryEngine(
            str(_project_data_path(project_id, "persistent_memory.sqlite3", "UIE_PERSISTENT_MEMORY_PATH"))
        ),
        reasoning_coordinator=reasoning_coordinator,
    )
    return IntelligenceService(engine)


service = build_service()
_services: dict[str, IntelligenceService] = {"default": service}
_services_lock = threading.Lock()
_learning_locks: dict[str, threading.Lock] = {}
_learning_locks_lock = threading.Lock()


def _project_learning_lock(project_id: str) -> threading.Lock:
    """Return one in-process learning-cycle lock for this isolated tenant."""
    with _learning_locks_lock:
        return _learning_locks.setdefault(project_id, threading.Lock())


def get_project_service(project_id: str) -> IntelligenceService:
    """Return a cached UIE service whose persistent stores belong only to project_id."""
    resolve_project_id(project_id)
    with _services_lock:
        if project_id not in _services:
            _services[project_id] = build_service(project_id)
        return _services[project_id]


app = FastAPI(
    title="Universal Intelligence Engine",
    version="0.6.0",
    description="Shared intelligence API for project-isolated applications and agents.",
)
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
    _require_project(authorization, "default")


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
        "version": "0.6.0",
        "providers": {
            "knowledge": True,
            "knowledge_provider": "wikipedia+pubmed+europe-pmc+openalex+exa+tavily+brave+perplexity+jina+osv+nvd",
            "knowledge_mode": "best-effort-public-sources-with-optional-multi-provider-web-search-research-and-security-adapters",
            "knowledge_capabilities": {
                "general_reference": "Wikipedia public API",
                "biomedical_research": "PubMed NCBI E-utilities and Europe PMC public API",
                "dental_evidence": "PubMed search for dental queries; abstracts and bibliographic metadata; PMC full text only when openly available",
                "general_web_search": "Exa, Tavily, Brave, Perplexity and Jina Search adapters; each activates only when its API key is configured",
                "cross_domain_scholarly_research": "OpenAlex public works API (keyless basic access; optional free API key)",
                "dependency_vulnerability_lookup": "OSV querybatch API (requires explicit package name, ecosystem and version in request context or constraints)",
                "CVE_research": "NVD CVE 2.0 API (security-intent queries; optional NVD API key)",
            },
            "knowledge_limitations": "Provider coverage and quotas vary. Exa, Tavily, Brave, Perplexity and Jina require separate API keys and are skipped when unconfigured. PubMed returns abstracts/metadata, not guaranteed full text; publisher access controls are respected. OSV needs structured package coordinates; OpenAlex only runs for research-intent queries; NVD only runs for security/CVE intent. Evidence is not automatically verified.",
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
    x_uie_project: str | None = Header(default="default"),
) -> dict[str, Any]:
    project_id = _require_project(authorization, x_uie_project)
    project_service = get_project_service(project_id)
    try:
        request = IntelligenceRequest(
            goal=body.goal,
            context={**body.context, "_uie_project": project_id},
            locale=body.locale,
            language=body.language,
            constraints=body.constraints,
        )
        result = (
            project_service.engine.run_autonomous(
                request,
                max_iterations=body.max_iterations,
                target_confidence=body.target_confidence,
                persist_memory=body.persist_memory,
            )
            if body.autonomous
            else project_service.execute(request, persist_memory=body.persist_memory)
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return {
        "project": project_id,
        "answer": result.answer,
        "evidence": [item.__dict__ for item in result.evidence],
        "actions": list(result.actions),
        "confidence": result.confidence,
        "metadata": dict(result.metadata),
    }


@app.get("/v1/knowledge/stats")
def knowledge_stats(
    authorization: str | None = Header(default=None),
    x_uie_project: str | None = Header(default="default"),
) -> dict[str, Any]:
    project_id = _require_project(authorization, x_uie_project)
    store = PublicWebKnowledgeStore(
        str(_project_data_path(project_id, "web_knowledge.sqlite3", "UIE_WEB_KNOWLEDGE_PATH"))
    )
    from .learning.contradiction import ContradictionEngine
    claims = ContradictionEngine(str(_project_data_path(project_id, "claim_memory.sqlite3", "UIE_CLAIM_MEMORY_PATH")))
    scheduler_metrics = (_background_scheduler.health() if _background_scheduler is not None else {"enabled": False, "status": "disabled_by_configuration"})
    return {"status": "ok", "corpus": store.stats(),
            "claims": {"total": len(claims.get_claims()), "contradictions": len(claims.contradictions())},
            "background_learning": scheduler_metrics,
            "mode": "bounded-public-web-harvesting-and-claim-distillation",
            "limitations": ["approved-domain allowlist", "robots.txt required",
                            "rule-based extraction; claims remain unverified", "no model-weight training"]}


@app.post("/v1/learning/run")
async def run_learning_cycle(
    body: LearningRunBody,
    authorization: str | None = Header(default=None),
    x_uie_project: str | None = Header(default="default"),
) -> dict[str, Any]:
    """Run one bounded curiosity cycle inside the authenticated tenant's data scope."""
    project_id = _require_project(authorization, x_uie_project)
    lock = _project_learning_lock(project_id)
    if not lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="A learning cycle is already running for this project")
    try:
        pipeline = _ingestion_pipeline(project_id)
        learner = AutonomousLearner(pipeline=pipeline, timeout_seconds=60.0)
        result = await learner.arun_cycle(body.query.strip()[:300])
        return {
            "project": project_id,
            "status": "completed_with_warnings" if result.get("timed_out") else "completed",
            "mode": "bounded_project_scoped_curiosity",
            "limits": {"max_seconds": 60, "max_domains": 3, "max_urls_per_domain": 5},
            "result": result,
            "limitations": [
                "Only reviewed public source seeds and existing outbound safety checks are used",
                "Automatically extracted claims remain unverified until corroborated/reviewed",
                "No model weights or application policies are changed",
                "This endpoint runs one cycle; it does not enable a permanent background scheduler",
            ],
        }
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Learning cycle failed: {type(exc).__name__}") from exc
    finally:
        lock.release()


@app.post("/v1/knowledge/queue/seed")
def seed_knowledge_queue(
    authorization: str | None = Header(default=None),
    x_uie_project: str | None = Header(default="default"),
) -> dict[str, Any]:
    project_id = _require_project(authorization, x_uie_project)
    pipeline = _ingestion_pipeline(project_id)
    return {"project": project_id, "status": "ok", **pipeline.seed(), "queue": pipeline.stats()}


@app.post("/v1/knowledge/queue/discover")
def discover_knowledge_queue(
    max_sources: int = 3,
    max_urls_per_source: int = 20,
    authorization: str | None = Header(default=None),
    x_uie_project: str | None = Header(default="default"),
) -> dict[str, Any]:
    project_id = _require_project(authorization, x_uie_project)
    pipeline = _ingestion_pipeline(project_id)
    return {"project": project_id, "status": "ok", **pipeline.discover(max_sources, max_urls_per_source)}


@app.post("/v1/knowledge/queue/run")
def run_knowledge_queue(
    limit: int = 5,
    authorization: str | None = Header(default=None),
    x_uie_project: str | None = Header(default="default"),
) -> dict[str, Any]:
    project_id = _require_project(authorization, x_uie_project)
    pipeline = _ingestion_pipeline(project_id)
    return {"project": project_id, "status": "ok", **pipeline.run_batch(limit)}


@app.post("/v1/knowledge/harvest")
def harvest_public_knowledge(
    body: KnowledgeHarvestBody,
    authorization: str | None = Header(default=None),
    x_uie_project: str | None = Header(default="default"),
) -> dict[str, Any]:
    project_id = _require_project(authorization, x_uie_project)
    store = PublicWebKnowledgeStore(
        str(_project_data_path(project_id, "web_knowledge.sqlite3", "UIE_WEB_KNOWLEDGE_PATH"))
    )
    results = []
    for url in body.urls:
        try:
            results.append(store.ingest_url(url))
        except ValueError as exc:
            results.append({"url": url, "status": "rejected", "reason": str(exc)})
    return {"project": project_id, "results": results, "corpus": store.stats()}
