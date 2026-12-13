"""Regression tests for the engine-wide no-learning privacy switch."""
from universal_intelligence_engine.contracts import Evidence, IntelligenceRequest, IntelligenceResponse
from universal_intelligence_engine.engine import UniversalIntelligenceEngine

class Knowledge:
    def search(self, request):
        return [Evidence(source="test", title="Synthetic", retrieved_at="2026-12-14T00:00:00Z", content="Synthetic evidence.")]

class Reasoning:
    def reason(self, request, evidence):
        return IntelligenceResponse(answer="Synthetic response.")

class Evaluator:
    def evaluate(self, response):
        return {"passed": True, "score": 1.0}

class Learning:
    def __init__(self):
        self.events = []
    def record(self, event):
        self.events.append(event)

class LessonMemory:
    def __init__(self):
        self.calls = 0
    def recall_lessons(self, **kwargs):
        self.calls += 1
        return []

def test_sensitive_run_bypasses_short_and_persistent_memory():
    learning = Learning()
    lessons = LessonMemory()
    engine = UniversalIntelligenceEngine(
        Knowledge(), Reasoning(), Evaluator(), learning, lesson_memory=lessons
    )
    request = IntelligenceRequest(
        goal="Summarize this synthetic clinical scenario.",
        context={"domain": "dental", "data_classification": "synthetic"},
    )

    engine.run(request, persist_memory=False)

    assert learning.events == []
    assert lessons.calls == 0

def test_ordinary_run_retains_existing_learning_behavior():
    learning = Learning()
    lessons = LessonMemory()
    engine = UniversalIntelligenceEngine(
        Knowledge(), Reasoning(), Evaluator(), learning, lesson_memory=lessons
    )

    engine.run(IntelligenceRequest(goal="Explain a general research topic."))

    assert len(learning.events) == 1
    assert lessons.calls == 0
