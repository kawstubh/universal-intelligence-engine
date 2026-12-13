"""Reference service facade for applications embedding UIE."""

from .contracts import IntelligenceRequest, IntelligenceResponse
from .engine import UniversalIntelligenceEngine


class IntelligenceService:
    def __init__(self, engine: UniversalIntelligenceEngine):
        self.engine = engine

    def execute(self, request: IntelligenceRequest, *, persist_memory: bool = True) -> IntelligenceResponse:
        return self.engine.run(request, persist_memory=persist_memory)

    def health(self) -> dict[str, str]:
        return {"status": "ok", "engine": "universal-intelligence-engine"}
