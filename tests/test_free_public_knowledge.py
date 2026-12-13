from universal_intelligence_engine import providers
from universal_intelligence_engine.contracts import IntelligenceRequest


def test_free_public_provider_uses_europe_pmc_for_medical_and_wikipedia(monkeypatch):
    requested_urls = []

    def fake_request(url, **kwargs):
        requested_urls.append(url)
        if "europepmc" in url:
            return {
                "resultList": {
                    "result": [
                        {
                            "title": "Dental research study",
                            "abstractText": "Study abstract",
                            "pubYear": "2025",
                            "journalTitle": "Dental Journal",
                            "pmid": "123456",
                        }
                    ]
                }
            }
        return {
            "query": {
                "search": [
                    {
                        "title": "Dental caries",
                        "pageid": 987,
                        "snippet": "A <span>common</span> oral disease &amp; condition.",
                    }
                ]
            }
        }

    monkeypatch.setattr(providers, "_json_request", fake_request)
    evidence = providers.FreePublicKnowledgeProvider().search(
        IntelligenceRequest(goal="dental caries evidence", locale="IN-MH", language="en")
    )

    assert len(evidence) == 2
    assert evidence[0].source == "europe-pmc-public-api"
    assert evidence[0].url == "https://europepmc.org/article/MED/123456"
    assert evidence[0].metadata["publication_year"] == "2025"
    assert evidence[1].source == "wikipedia-public-api"
    assert evidence[1].url == "https://en.wikipedia.org/?curid=987"
    assert evidence[1].content == "A common oral disease & condition."
    assert any("europepmc" in url for url in requested_urls)
    assert any("wikipedia.org" in url for url in requested_urls)


def test_free_public_provider_returns_no_fabricated_evidence_when_sources_fail(monkeypatch):
    def fail_request(url, **kwargs):
        raise RuntimeError("source unavailable")

    monkeypatch.setattr(providers, "_json_request", fail_request)
    evidence = providers.FreePublicKnowledgeProvider().search(
        IntelligenceRequest(goal="dental caries evidence")
    )

    assert evidence == []


def test_free_public_provider_general_query_uses_wikipedia_only(monkeypatch):
    requested_urls = []

    def fake_request(url, **kwargs):
        requested_urls.append(url)
        return {"query": {"search": [{"title": "Photosynthesis", "pageid": 24544, "snippet": "Plants convert light into chemical energy."}]}}

    monkeypatch.setattr(providers, "_json_request", fake_request)
    evidence = providers.FreePublicKnowledgeProvider().search(
        IntelligenceRequest(goal="photosynthesis", language="en")
    )

    assert len(evidence) == 1
    assert evidence[0].source == "wikipedia-public-api"
    assert all("europepmc" not in url for url in requested_urls)

def test_free_public_provider_adds_openalex_for_research_and_reconstructs_abstract(monkeypatch):
    requested = []

    def fake_request(url, **kwargs):
        requested.append(url)
        if "api.openalex.org" in url:
            return {"results": [{
                "id": "https://openalex.org/W123",
                "doi": "https://doi.org/10.1000/example",
                "title": "A systematic study of dental caries",
                "publication_date": "2026-01-12",
                "publication_year": 2026,
                "authorships": [{"author": {"display_name": "A Researcher"}}],
                "open_access": {"is_oa": True},
                "cited_by_count": 12,
                "abstract_inverted_index": {"Dental": [0], "caries": [1], "is": [2], "common": [3]},
            }]}
        if "europepmc" in url:
            return {"resultList": {"result": []}}
        return {"query": {"search": []}}

    monkeypatch.setattr(providers, "_json_request", fake_request)
    evidence = providers.FreePublicKnowledgeProvider().search(
        IntelligenceRequest(goal="systematic research evidence on dental caries", language="en")
    )

    openalex = next(item for item in evidence if item.source == "openalex-public-api")
    assert openalex.title == "A systematic study of dental caries"
    assert openalex.content == "Dental caries is common"
    assert openalex.published_at == "2026-01-12"
    assert openalex.metadata["authors"] == ["A Researcher"]
    assert openalex.metadata["open_access"] is True
    assert any("api.openalex.org/works" in url for url in requested)


def test_openalex_is_not_called_for_ordinary_non_research_query(monkeypatch):
    requested = []

    def fake_request(url, **kwargs):
        requested.append(url)
        return {"query": {"search": []}}

    monkeypatch.setattr(providers, "_json_request", fake_request)
    providers.FreePublicKnowledgeProvider().search(
        IntelligenceRequest(goal="What is photosynthesis?", language="en")
    )
    assert all("api.openalex.org" not in url for url in requested)


def test_osv_uses_only_explicit_package_coordinates(monkeypatch):
    calls = []

    def fake_request(url, **kwargs):
        calls.append((url, kwargs))
        if "querybatch" in url:
            assert kwargs["payload"]["queries"] == [{
                "package": {"name": "fastapi", "ecosystem": "PyPI"},
                "version": "0.100.0",
            }]
            return {"results": [{"vulns": [{"id": "GHSA-test-1234", "modified": "2026-12-01T00:00:00Z"}]}]}
        if "nvd" in url:
            return {"vulnerabilities": []}
        return {"query": {"search": []}}

    monkeypatch.setattr(providers, "_json_request", fake_request)
    request = IntelligenceRequest(
        goal="check dependency vulnerabilities",
        context={"packages": [{"name": "fastapi", "ecosystem": "PyPI", "version": "0.100.0"}]},
    )
    evidence = providers.FreePublicKnowledgeProvider().search(request)

    osv = next(item for item in evidence if item.source == "osv-public-api")
    assert osv.metadata["package"]["name"] == "fastapi"
    assert osv.metadata["version"] == "0.100.0"
    assert osv.url == "https://osv.dev/vulnerability/GHSA-test-1234"
    assert any("api.osv.dev/v1/querybatch" in url for url, _ in calls)


def test_osv_does_not_guess_unstructured_package_version(monkeypatch):
    calls = []

    def fake_request(url, **kwargs):
        calls.append(url)
        if "nvd" in url:
            return {"vulnerabilities": []}
        return {"query": {"search": []}}

    monkeypatch.setattr(providers, "_json_request", fake_request)
    providers.FreePublicKnowledgeProvider().search(
        IntelligenceRequest(goal="check dependency vulnerabilities in fastapi")
    )
    assert all("api.osv.dev" not in url for url in calls)


def test_nvd_security_query_maps_cve_records_to_evidence(monkeypatch):
    requested = []

    def fake_request(url, **kwargs):
        requested.append((url, kwargs))
        if "nvd.nist.gov" in url:
            return {"vulnerabilities": [{
                "cve": {
                    "id": "CVE-2026-12345",
                    "published": "2026-11-15T00:00:00.000",
                    "lastModified": "2026-12-01T00:00:00.000",
                    "vulnStatus": "Analyzed",
                    "sourceIdentifier": "cve@mitre.org",
                    "descriptions": [{"lang": "en", "value": "A test vulnerability description."}],
                }
            }]}
        return {"query": {"search": []}}

    monkeypatch.setattr(providers, "_json_request", fake_request)
    evidence = providers.FreePublicKnowledgeProvider().search(
        IntelligenceRequest(goal="research CVE vulnerability details")
    )
    nvd = next(item for item in evidence if item.source == "nvd-cve-api")
    assert nvd.title == "CVE-2026-12345"
    assert nvd.content == "A test vulnerability description."
    assert nvd.published_at == "2026-11-15T00:00:00.000"
    assert any("services.nvd.nist.gov/rest/json/cves/2.0" in url for url, _ in requested)
