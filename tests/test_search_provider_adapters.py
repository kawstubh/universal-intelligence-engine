from universal_intelligence_engine.contracts import IntelligenceRequest
from universal_intelligence_engine.providers import FreePublicKnowledgeProvider


def test_optional_search_adapters_normalize_exa_tavily_brave(monkeypatch):
    from universal_intelligence_engine import providers

    monkeypatch.setenv("EXA_API_KEY", "exa-test")
    monkeypatch.setenv("TAVILY_API_KEY", "tavily-test")
    monkeypatch.setenv("BRAVE_SEARCH_API_KEY", "brave-test")
    calls = []

    def fake_request(url, **kwargs):
        calls.append((url, kwargs))
        if "api.exa.ai" in url:
            return {"results":[{"title":"Exa result","url":"https://exa.example/a","highlights":["Exa passage"],"score":0.9}]}
        if "api.tavily.com" in url:
            return {"results":[{"title":"Tavily result","url":"https://tavily.example/a","content":"Tavily passage","score":0.8}]}
        if "api.search.brave.com" in url:
            return {"web":{"results":[{"title":"Brave result","url":"https://brave.example/a","description":"Brave passage"}]}}
        raise AssertionError(url)

    monkeypatch.setattr(providers, "_json_request", fake_request)
    provider = FreePublicKnowledgeProvider.__new__(FreePublicKnowledgeProvider)
    provider.max_results = 5
    request = IntelligenceRequest(goal="compare dental practice software", language="en", locale="IN-MH")

    exa = provider._search_exa(request, request.goal)
    tavily = provider._search_tavily(request, request.goal)
    brave = provider._search_brave(request, request.goal)

    assert exa[0].source == "exa-web-search" and exa[0].content == "Exa passage"
    assert tavily[0].source == "tavily-web-search" and tavily[0].content == "Tavily passage"
    assert brave[0].source == "brave-web-search" and brave[0].content == "Brave passage"
    assert len(calls) == 3


def test_perplexity_and_jina_adapters_normalize_results(monkeypatch):
    from universal_intelligence_engine import providers

    monkeypatch.setenv("PERPLEXITY_API_KEY", "perplexity-test")
    monkeypatch.setenv("JINA_API_KEY", "jina-test")

    def fake_request(url, **kwargs):
        if "api.perplexity.ai" in url:
            return {"results": [{"title": "Perplexity result", "url": "https://perplexity.example/a", "snippet": "Perplexity passage", "score": 0.91}]}
        if "s.jina.ai" in url:
            return {"data": [{"title": "Jina result", "url": "https://jina.example/a", "content": "Jina passage", "score": 0.88}]}
        raise AssertionError(url)

    monkeypatch.setattr(providers, "_json_request", fake_request)
    provider = FreePublicKnowledgeProvider.__new__(FreePublicKnowledgeProvider)
    provider.max_results = 5
    request = IntelligenceRequest(goal="dental research", language="en", locale="IN-MH")

    perplexity = provider._search_perplexity(request, request.goal)
    jina = provider._search_jina(request, request.goal)

    assert perplexity[0].source == "perplexity-web-search"
    assert perplexity[0].content == "Perplexity passage"
    assert jina[0].source == "jina-web-search"
    assert jina[0].content == "Jina passage"


def test_search_adapters_skip_cleanly_without_keys(monkeypatch):
    from universal_intelligence_engine import providers

    for name in ("EXA_API_KEY", "TAVILY_API_KEY", "BRAVE_SEARCH_API_KEY", "PERPLEXITY_API_KEY", "JINA_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    provider = FreePublicKnowledgeProvider.__new__(FreePublicKnowledgeProvider)
    provider.max_results = 5
    request = IntelligenceRequest(goal="dental research")
    assert provider._search_exa(request, request.goal) == []
    assert provider._search_tavily(request, request.goal) == []
    assert provider._search_brave(request, request.goal) == []
    assert provider._search_perplexity(request, request.goal) == []
    assert provider._search_jina(request, request.goal) == []
