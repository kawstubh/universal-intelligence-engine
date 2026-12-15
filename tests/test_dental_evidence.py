from universal_intelligence_engine.contracts import IntelligenceRequest
from universal_intelligence_engine.dental_evidence import PubMedDentalEvidenceProvider


def test_pubmed_provider_only_runs_for_dental_queries():
    assert PubMedDentalEvidenceProvider.is_dental_query("evidence for periodontal disease")
    assert not PubMedDentalEvidenceProvider.is_dental_query("best laptop for programming")


def test_pubmed_search_normalizes_records(monkeypatch):
    import json
    from universal_intelligence_engine import dental_evidence

    xml = b"""<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>12345</PMID><Article><ArticleTitle>Periodontal treatment outcomes</ArticleTitle><Journal><Title>Dental Journal</Title></Journal><Abstract><AbstractText Label="RESULTS">Treatment improved measured outcomes.</AbstractText></Abstract><ArticleDate><Year>2025</Year></ArticleDate></Article></MedlineCitation><PubmedData><ArticleIdList><ArticleId IdType="doi">10.1000/example</ArticleId><ArticleId IdType="pmc">PMC123</ArticleId></ArticleIdList></PubmedData></PubmedArticle></PubmedArticleSet>"""
    calls = []

    def fake_get(url, timeout=12.0):
        calls.append(url)
        if "esearch.fcgi" in url:
            return json.dumps({"esearchresult": {"idlist": ["12345"]}}).encode()
        return xml

    monkeypatch.setattr(dental_evidence, "_get", fake_get)
    provider = PubMedDentalEvidenceProvider(max_results=3)
    results = provider.search(IntelligenceRequest(goal="periodontal treatment outcomes"))

    assert len(results) == 1
    assert results[0].source == "pubmed-ncbi"
    assert results[0].metadata["pmid"] == "12345"
    assert results[0].metadata["pmcid"] == "PMC123"
    assert "Treatment improved" in results[0].content
    assert len(calls) == 2


def test_pubmed_search_skips_non_dental_queries(monkeypatch):
    from universal_intelligence_engine import dental_evidence
    monkeypatch.setattr(dental_evidence, "_get", lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("must not call API")))
    assert PubMedDentalEvidenceProvider().search(IntelligenceRequest(goal="general software architecture")) == []
