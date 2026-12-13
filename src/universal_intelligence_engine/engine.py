"""Orchestration kernel for the Universal Intelligence Engine."""

from .algorithm import AdaptiveReasoningCore
from .contracts import Evaluator, IntelligenceRequest, IntelligenceResponse, KnowledgeProvider, LearningStore, ReasoningProvider
from .knowledge import rank_evidence
from .persistent_memory import PersistentMemoryEngine
from .reasoning import NativeReasoningProvider, UIEReasoningCoordinator
from .runtime import SenseActRuntime
from .planner import AdaptivePlanner, topological_steps, validate_plan


class UniversalIntelligenceEngine:
    """Run UIE's native cognitive-control algorithm around replaceable providers."""

    def __init__(self, knowledge: KnowledgeProvider, reasoning: ReasoningProvider | None = None,
                 evaluator: Evaluator | None = None, learning_store: LearningStore | None = None,
                 algorithm: AdaptiveReasoningCore | None = None, runtime: SenseActRuntime | None = None,
                 lesson_memory: PersistentMemoryEngine | None = None,
                 reasoning_coordinator: UIEReasoningCoordinator | None = None) -> None:
        self.knowledge = knowledge
        # Native reasoning is the fail-safe baseline; external providers are optional accelerators.
        self.reasoning = reasoning or NativeReasoningProvider()
        self.reasoning_coordinator = reasoning_coordinator or UIEReasoningCoordinator()
        self.evaluator = evaluator
        self.learning_store = learning_store
        self.lesson_memory = lesson_memory
        self.algorithm = algorithm or AdaptiveReasoningCore()
        self.runtime = runtime or SenseActRuntime()
        self.planner = AdaptivePlanner(max_steps=8)

    def observe_url(self, url: str):
        """Observe an external HTTP resource through UIE eyes."""
        return self.runtime.observe_url(url)

    def execute_http(self, **kwargs):
        """Execute an external HTTP action through UIE hands and policy gates."""
        return self.runtime.execute_http(**kwargs)

    def run(self, request: IntelligenceRequest, *, persist_memory: bool = True) -> IntelligenceResponse:
        # The planner is now part of every live request. Its graph is validated
        # before any provider is called; execution stages below map to the
        # engine-owned research/reason/verify pipeline. Consequential actions
        # remain outside this path and require the governed tool runtime.
        plan = self.planner.build(request.goal, request.context)
        validate_plan(plan, allowed_capabilities={"research", "reason", "verify", "act"})
        ordered_plan = topological_steps(plan)
        execution_graph = {
            "planner": "adaptive-native",
            "plan_version": "0.1.0",
            "steps": [
                {"id": step.id, "capability": step.capability,
                 "depends_on": list(step.depends_on),
                 "requires_approval": step.requires_approval,
                 "status": "pending"}
                for step in ordered_plan
            ],
        }
        # Only an explicitly selected domain can recall lessons; never infer a
        # clinical/domain scope from untrusted free text. Only reviewed lessons
        # are injected into the separate, provenance-labelled context field.
        recalled_lessons = []
        # Reserve this namespace for engine-generated data; clients cannot forge
        # trusted review metadata by sending the same context key themselves.
        safe_context = dict(request.context)
        safe_context.pop("uie_reviewed_lessons", None)
        domain = safe_context.get("domain")
        if persist_memory and self.lesson_memory is not None and isinstance(domain, str) and domain.strip():
            recalled_lessons = self.lesson_memory.recall_lessons(
                domain=domain, query=request.goal, require_validated_only=True, limit=5
            )
        if recalled_lessons:
            safe_context["uie_reviewed_lessons"] = [
                {
                    "id": item["id"],
                    "lesson_text": item["lesson_text"],
                    "domain": item["domain"],
                    "validation_status": item["validation_status"],
                    "source_origin": item["source_origin"],
                    "reviewer_id": item.get("reviewer_id"),
                    "confidence": item["confidence"],
                }
                for item in recalled_lessons
            ]
        if safe_context != dict(request.context):
            request = IntelligenceRequest(
                goal=request.goal, context=safe_context, locale=request.locale,
                language=request.language, constraints=request.constraints,
            )
        raw_evidence = tuple(self.knowledge.search(request))
        for step in execution_graph["steps"]:
            if step["id"] == "research":
                step["status"] = "completed"
                step["result"] = {"evidence_count": len(raw_evidence)}
        fused_evidence = tuple(rank_evidence(raw_evidence))
        decision = self.algorithm.decide(request, fused_evidence)
        evidence = decision.evidence
        primary_provider = self.reasoning.__class__.__name__
        fallback_used = False
        provider_failure = None
        try:
            response = self.reasoning_coordinator.reason(request, evidence, self.reasoning)
        except Exception as exc:
            # External reasoning providers are accelerators, never a single point
            # of failure. Recover with the deterministic native reasoning baseline.
            # Preserve a visible degraded-mode marker; never mislabel fallback output.
            if isinstance(self.reasoning, NativeReasoningProvider):
                raise
            provider_failure = type(exc).__name__
            response = NativeReasoningProvider().reason(request, evidence)
            fallback_used = True
            fallback_metadata = dict(response.metadata)
            fallback_metadata.update({
                "provider": "native-fallback",
                "primary_provider": primary_provider,
                "fallback_used": True,
                "fallback_reason": provider_failure,
                "service_degraded": True,
            })
            response = IntelligenceResponse(
                answer=response.answer,
                evidence=response.evidence or evidence,
                actions=response.actions,
                confidence=response.confidence,
                metadata=fallback_metadata,
            )
        for step in execution_graph["steps"]:
            if step["id"] == "reason":
                step["status"] = "completed"
                step["result"] = {"provider": response.metadata.get("provider", "unknown")}
        evaluation = self.evaluator.evaluate(response) if self.evaluator else None
        for step in execution_graph["steps"]:
            if step["id"] == "verify":
                step["status"] = "completed" if evaluation is None or evaluation.get("passed") else "needs_review"
                step["result"] = dict(evaluation or {"status": "evaluator_not_configured"})
            elif step["id"] == "act":
                step["status"] = "approval_required"

        if persist_memory and self.learning_store is not None:
            evaluation_map = dict(evaluation or {})
            reward = float(evaluation_map.get("score", 0.0) or 0.0)
            self.learning_store.record({
                "capability": request.context.get("capability", "intelligence"),
                "outcome": "passed" if evaluation_map.get("passed") else "completed",
                "reward": reward, "goal": request.goal, "locale": request.locale,
                "language": request.language, "evidence_count": len(evidence),
                "evaluation": evaluation_map, "algorithm": "ARC", "algorithm_version": "0.2.0",
                "decision": decision.action, "decision_confidence": decision.confidence,
                "decision_signals": decision.signals,
                "reasoning_mode": response.metadata.get("reasoning_mode", "direct"),
                "deliberation": {
                    "trajectory_count": (response.metadata.get("deliberation") or {}).get("trajectory_count", 0),
                    "selected_score": (response.metadata.get("deliberation") or {}).get("selected_score"),
                    "selected_verified": (response.metadata.get("deliberation") or {}).get("selected_verified", False),
                    "selection_reason": (response.metadata.get("deliberation") or {}).get("selection_reason", "direct_lookup"),
                },
            })

        metadata = dict(response.metadata)
        metadata.update({
            "primary_provider": primary_provider,
            "fallback_used": fallback_used,
            "service_degraded": fallback_used,
            "evidence_count": len(evidence),
            "raw_evidence_count": len(raw_evidence),
            "algorithm": "ARC",
            "algorithm_version": "0.2.0",
            "decision": decision.action,
            "decision_confidence": decision.confidence,
            "decision_signals": decision.signals,
            "decision_trace": list(decision.trace),
            "execution_graph": execution_graph,
            "reviewed_lessons_recalled": len(recalled_lessons),
            "applied_lesson_ids": [item["id"] for item in recalled_lessons],
        })
        if evaluation is not None:
            metadata["evaluation"] = evaluation

        return IntelligenceResponse(
            answer=response.answer,
            evidence=response.evidence or evidence,
            actions=response.actions,
            confidence=response.confidence if response.confidence is not None else decision.confidence,
            metadata=metadata,
        )

    def run_autonomous(
        self,
        request: IntelligenceRequest,
        *,
        max_iterations: int = 3,
        target_confidence: float = 0.72,
        persist_memory: bool = True,
    ) -> IntelligenceResponse:
        """Run a bounded observe→reason→verify→replan loop.

        The control layer remains deterministic and bounded: each iteration
        records observations, low-confidence results trigger another evidence
        pass, and the run stops at a confidence target or iteration budget.
        """
        budget = max(1, min(int(max_iterations), 8))
        target = max(0.0, min(float(target_confidence), 1.0))
        current = request
        trajectory: list[dict[str, object]] = []
        best: IntelligenceResponse | None = None

        for iteration in range(1, budget + 1):
            try:
                result = self.run(current, persist_memory=persist_memory)
            except Exception as exc:
                trajectory.append({
                    "iteration": iteration,
                    "status": "failed",
                    "error": str(exc),
                    "replanned": iteration < budget,
                })
                if best is not None:
                    metadata = dict(best.metadata)
                    metadata.update({
                        "autonomous": True,
                        "trajectory": trajectory,
                        "recovered": True,
                    })
                    return IntelligenceResponse(
                        best.answer, best.evidence, best.actions,
                        best.confidence, metadata,
                    )
                raise

            score = float(result.confidence or 0.0)
            evaluation = result.metadata.get("evaluation") or {}
            passed = bool(evaluation.get("passed", False))
            decision = str(result.metadata.get("decision", ""))
            best = result if best is None or score >= float(best.confidence or 0.0) else best
            should_stop = (
                score >= target
                and decision != "research"
                and (passed or self.evaluator is None)
            )
            trajectory.append({
                "iteration": iteration,
                "status": "completed",
                "confidence": score,
                "decision": decision,
                "evidence_count": len(result.evidence),
                "replanned": not should_stop and iteration < budget,
            })
            if should_stop or iteration >= budget:
                metadata = dict(best.metadata)
                metadata.update({
                    "autonomous": True,
                    "iterations": iteration,
                    "trajectory": trajectory,
                    "termination": "target_reached" if should_stop else "budget_exhausted",
                })
                return IntelligenceResponse(
                    best.answer, best.evidence, best.actions,
                    best.confidence, metadata,
                )

            prior = dict(current.context)
            prior.update({
                "autonomous_iteration": iteration,
                "previous_decision": decision,
                "previous_confidence": score,
                "previous_evidence_count": len(result.evidence),
                "replan_reason": "confidence_below_target_or_research_required",
            })
            current = IntelligenceRequest(
                goal=request.goal,
                context=prior,
                locale=request.locale,
                language=request.language,
                constraints=request.constraints,
            )

        return best or self.run(request, persist_memory=persist_memory)
