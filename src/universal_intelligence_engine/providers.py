"""Live provider adapters for UIE.

Providers are environment-configured and vendor-replaceable. No API secrets are
stored in source control.
"""

from __future__ import annotations

import json
import os
import re
from datetime import UTC, datetime
from html import unescape
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .contracts import Evidence, IntelligenceRequest, IntelligenceResponse
from .dental_evidence import PubMedDentalEvidenceProvider
from .web_knowledge import PublicWebKnowledgeStore
from .reasoning.tool_reflexion import ToolReflexionEngine


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _json_request(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    payload: dict[str, Any] | None = None,
    timeout: float = 20.0,
    max_bytes: int = 2_000_000,
) -> dict[str, Any]:
    body = None
    request_headers = {"Accept": "application/json", **(headers or {})}
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
        if len(body) > 256_000:
            raise RuntimeError("Provider request payload exceeds the configured limit")
        request_headers["Content-Type"] = "application/json"
    request = Request(url, data=body, headers=request_headers, method=method)
    try:
        with urlopen(request, timeout=timeout) as response:
            raw_bytes = response.read(max_bytes + 1)
            if len(raw_bytes) > max_bytes:
                raise RuntimeError("Provider response exceeds the configured size limit")
            raw = raw_bytes.decode("utf-8")
    except (HTTPError, URLError, TimeoutError, OSError) as exc:
        raise RuntimeError(f"Provider request failed: {type(exc).__name__}") from exc
    except UnicodeDecodeError as exc:
        raise RuntimeError("Provider returned non-UTF-8 JSON") from exc
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError("Provider returned invalid JSON") from exc
    if not isinstance(value, dict):
        raise TypeError("Provider returned a non-object JSON response")
    return value


class FreePublicKnowledgeProvider:
    """Best-effort knowledge retrieval from free public reference APIs.

    General questions use Wikipedia's public API; medical and dental questions
    also query Europe PMC's public biomedical literature API. These sources do
    not require a search API key and are not a replacement for broad web search.
    """

    _MEDICAL_TERMS = re.compile(
        r"\b(dental|dentist|tooth|teeth|oral|gum|gingiva|periodontal|caries|"
        r"cavity|endodont|orthodont|prosthodont|medicine|medical|clinical|"
        r"patient|disease|symptom|diagnosis|treatment|drug|medication|health|"
        r"anatomy|infection|surgery|therapy|pubmed|research study)\b",
        re.IGNORECASE,
    )

    def __init__(self, max_results: int = 8, web_knowledge: PublicWebKnowledgeStore | None = None, reflexion: ToolReflexionEngine | None = None):
        self.max_results = max(1, min(max_results, 12))
        self.pubmed = PubMedDentalEvidenceProvider(max_results=min(self.max_results, 6))
        self.reflexion = reflexion or ToolReflexionEngine()
        self.web_knowledge = web_knowledge or PublicWebKnowledgeStore(
            os.getenv("UIE_WEB_KNOWLEDGE_PATH", ".data/web_knowledge.sqlite3"), reflexion=self.reflexion
        )

    def search(self, request: IntelligenceRequest) -> list[Evidence]:
        query = request.goal.strip()
        if not query:
            return []
        # Previously harvested sources are searched first; online providers remain
        # available for freshness and coverage. Corpus items retain URL/hash provenance.
        query = self.reflexion.prepare_query("wikipedia", query)
        evidence: list[Evidence] = self.web_knowledge.search(query, limit=self.max_results)
        if self._MEDICAL_TERMS.search(query):
            evidence.extend(self._search_europe_pmc(request, query))
        if self.pubmed.is_dental_query(query):
            try:
                evidence.extend(self.pubmed.search(request))
            except (RuntimeError, ValueError, TypeError):
                pass  # Optional PubMed source; preserve other provider results.
        for adapter in (self._search_exa, self._search_tavily, self._search_brave, self._search_perplexity, self._search_jina):
            try:
                evidence.extend(adapter(request, query))
            except (RuntimeError, TypeError, ValueError):
                continue
        evidence.extend(self._search_wikipedia(request, query))
        # Academic discovery is useful across every product domain, but only run
        # for explicit research intent so ordinary conversational queries are not
        # flooded with paper abstracts.
        if self._is_research_intent(query):
            evidence.extend(self._search_openalex(request, query))
        # Security/CVE research is read-only. Package-specific OSV lookups require
        # structured package coordinates supplied by the caller; never guess them.
        if self._is_security_intent(query):
            evidence.extend(self._search_nvd(request, query))
        evidence.extend(self._search_osv_packages(request))
        # Stable de-duplication prevents repeated providers from crowding evidence.
        source_buckets: dict[str, list[Evidence]] = {}
        seen: set[str] = set()
        for item in evidence:
            identity = (item.url or f"{item.source}:{item.title}").casefold()
            if identity in seen:
                continue
            seen.add(identity)
            source_buckets.setdefault(item.source, []).append(item)
        # Reserve one slot for each available source before filling remaining
        # slots. This avoids a large local corpus hiding every live provider.
        deduped: list[Evidence] = []
        for bucket in source_buckets.values():
            if bucket and len(deduped) < self.max_results:
                deduped.append(bucket.pop(0))
        for bucket in source_buckets.values():
            for item in bucket:
                if len(deduped) >= self.max_results:
                    break
                deduped.append(item)
            if len(deduped) >= self.max_results:
                break
        return deduped

    @staticmethod
    def _is_research_intent(query: str) -> bool:
        return bool(re.search(
            r"\b(research|study|studies|paper|papers|evidence|scientific|academic|"
            r"journal|publication|literature|systematic review|clinical trial|"
            r"meta-analysis|meta analysis|what does research say)\b",
            query, re.IGNORECASE,
        ))

    @staticmethod
    def _is_security_intent(query: str) -> bool:
        return bool(re.search(
            r"\b(cve|vulnerabilit(?:y|ies)|security advisory|security patch|"
            r"software flaw|known exploited|dependency audit)\b",
            query, re.IGNORECASE,
        ))

    def _search_openalex(self, request: IntelligenceRequest, query: str) -> list[Evidence]:
        params: dict[str, Any] = {
            "search": query[:300],
            "per-page": min(self.max_results, 8),
            "select": "id,doi,title,publication_date,publication_year,authorships,primary_location,open_access,cited_by_count,abstract_inverted_index",
        }
        api_key = os.getenv("OPENALEX_API_KEY")
        if api_key:
            params["api_key"] = api_key
        url = "https://api.openalex.org/works?" + urlencode(params)
        try:
            data = _json_request(
                url,
                headers={"User-Agent": "UIE/0.6 (public scholarly discovery)"},
                timeout=12,
            )
        except (RuntimeError, TypeError, ValueError):
            return []
        results = data.get("results", [])
        if not isinstance(results, list):
            return []
        evidence: list[Evidence] = []
        for item in results[: self.max_results]:
            if not isinstance(item, dict) or not item.get("title"):
                continue
            abstract_index = item.get("abstract_inverted_index")
            abstract = ""
            if isinstance(abstract_index, dict):
                words: list[tuple[int, str]] = []
                for word, positions in abstract_index.items():
                    if isinstance(positions, list):
                        for position in positions:
                            if isinstance(position, int) and 0 <= position < 100_000:
                                words.append((position, str(word)))
                words.sort(key=lambda part: part[0])
                abstract = " ".join(word for _, word in words)[:5000]
            doi = item.get("doi")
            work_id = str(item.get("id") or "")
            result_url = str(doi or work_id or "https://openalex.org")
            if not result_url.startswith(("https://", "http://")):
                result_url = "https://openalex.org/" + result_url
            authorships = item.get("authorships") or []
            author_names = [
                str(author.get("author", {}).get("display_name"))
                for author in authorships[:5]
                if isinstance(author, dict) and isinstance(author.get("author"), dict)
                and author.get("author", {}).get("display_name")
            ]
            evidence.append(Evidence(
                source="openalex-public-api",
                title=str(item["title"]),
                retrieved_at=_utc_now(),
                published_at=item.get("publication_date"),
                content=abstract or (
                    f"Scholarly work published in {item.get('publication_year') or 'an unspecified year'}. "
                    f"Cited by {item.get('cited_by_count', 0)} works."
                ),
                url=result_url,
                language=request.language or "en",
                locale=request.locale,
                confidence=0.72,
                metadata={
                    "provider": "openalex",
                    "work_id": work_id,
                    "publication_year": item.get("publication_year"),
                    "cited_by_count": item.get("cited_by_count"),
                    "open_access": (item.get("open_access") or {}).get("is_oa") if isinstance(item.get("open_access"), dict) else None,
                    "authors": author_names,
                    "evidence_status": "scholarly_metadata_not_fact_verification",
                },
            ))
        return evidence

    def _search_nvd(self, request: IntelligenceRequest, query: str) -> list[Evidence]:
        params = urlencode({"keywordSearch": query[:180], "resultsPerPage": min(self.max_results, 5), "noRejected": ""})
        headers = {"User-Agent": "UIE/0.6 (read-only vulnerability intelligence)"}
        api_key = os.getenv("NVD_API_KEY")
        if api_key:
            headers["apiKey"] = api_key
        try:
            data = _json_request(
                "https://services.nvd.nist.gov/rest/json/cves/2.0?" + params,
                headers=headers,
                timeout=12,
            )
        except (RuntimeError, TypeError, ValueError):
            return []
        vulnerabilities = data.get("vulnerabilities", [])
        if not isinstance(vulnerabilities, list):
            return []
        evidence: list[Evidence] = []
        for wrapper in vulnerabilities[: min(self.max_results, 5)]:
            cve = wrapper.get("cve", {}) if isinstance(wrapper, dict) else {}
            descriptions = cve.get("descriptions", []) if isinstance(cve, dict) else []
            description = next(
                (str(entry.get("value")) for entry in descriptions
                 if isinstance(entry, dict) and entry.get("lang") == "en" and entry.get("value")),
                "",
            )
            cve_id = str(cve.get("id") or "") if isinstance(cve, dict) else ""
            if not cve_id:
                continue
            evidence.append(Evidence(
                source="nvd-cve-api",
                title=cve_id,
                retrieved_at=_utc_now(),
                published_at=cve.get("published"),
                content=description[:4000],
                url=f"https://nvd.nist.gov/vuln/detail/{cve_id}",
                language=request.language or "en",
                locale=request.locale,
                confidence=0.85,
                metadata={
                    "provider": "nvd",
                    "last_modified": cve.get("lastModified"),
                    "vulnerability_status": cve.get("vulnStatus"),
                    "source_identifier": cve.get("sourceIdentifier"),
                },
            ))
        return evidence

    def _search_osv_packages(self, request: IntelligenceRequest) -> list[Evidence]:
        raw_packages = request.context.get("packages") or request.constraints.get("packages") or []
        if isinstance(raw_packages, dict):
            raw_packages = [raw_packages]
        if not isinstance(raw_packages, list):
            return []
        queries: list[dict[str, Any]] = []
        for package in raw_packages[:10]:
            if not isinstance(package, dict):
                continue
            name = str(package.get("name") or "").strip()
            ecosystem = str(package.get("ecosystem") or "").strip()
            version = str(package.get("version") or "").strip()
            if not name or not ecosystem or not version:
                continue
            if len(name) > 200 or len(ecosystem) > 80 or len(version) > 100:
                continue
            queries.append({"package": {"name": name, "ecosystem": ecosystem}, "version": version})
        if not queries:
            return []
        try:
            data = _json_request(
                "https://api.osv.dev/v1/querybatch",
                method="POST",
                payload={"queries": queries},
                headers={"User-Agent": "UIE/0.6 (read-only dependency intelligence)"},
                timeout=12,
            )
        except (RuntimeError, TypeError, ValueError):
            return []
        results = data.get("results", [])
        if not isinstance(results, list):
            return []
        evidence: list[Evidence] = []
        for idx, result in enumerate(results[: len(queries)]):
            vulns = result.get("vulns", []) if isinstance(result, dict) else []
            for vuln in vulns[:3]:
                if not isinstance(vuln, dict) or not vuln.get("id"):
                    continue
                vuln_id = str(vuln["id"])
                pkg = queries[idx]["package"]
                evidence.append(Evidence(
                    source="osv-public-api",
                    title=f"{vuln_id}: {pkg['name']} {queries[idx]['version']}",
                    retrieved_at=_utc_now(),
                    # The batch endpoint's modified field is a revision timestamp,
                    # not the vulnerability's original publication date.
                    published_at=None,
                    content=(
                        f"OSV reports vulnerability {vuln_id} for {pkg['ecosystem']} package "
                        f"{pkg['name']} version {queries[idx]['version']}. "
                        "Retrieve the linked OSV record for affected ranges and remediation details."
                    ),
                    url=f"https://osv.dev/vulnerability/{vuln_id}",
                    language=request.language or "en",
                    locale=request.locale,
                    confidence=0.86,
                    metadata={
                        "provider": "osv",
                        "vulnerability_id": vuln_id,
                        "package": pkg,
                        "version": queries[idx]["version"],
                        "modified": vuln.get("modified"),
                    },
                ))
                if len(evidence) >= self.max_results:
                    return evidence
        return evidence


    def _search_exa(self, request: IntelligenceRequest, query: str) -> list[Evidence]:
        key = os.getenv("EXA_API_KEY")
        if not key: return []
        data = _json_request("https://api.exa.ai/search", method="POST",
            headers={"x-api-key": key},
            payload={"query": query[:500], "type": "auto", "numResults": min(self.max_results, 6),
                     "contents": {"highlights": {"maxCharacters": 1800}}}, timeout=15)
        results = data.get("results", [])
        output = []
        for item in results[:self.max_results] if isinstance(results, list) else []:
            if not isinstance(item, dict) or not item.get("url"): continue
            content = " ".join(str(x) for x in (item.get("highlights") or []) if x) or str(item.get("text") or "")
            output.append(Evidence(source="exa-web-search", title=str(item.get("title") or item["url"]),
                retrieved_at=_utc_now(), published_at=item.get("publishedDate"), content=content[:5000],
                url=str(item["url"]), language=request.language or "en", locale=request.locale,
                confidence=0.76, metadata={"provider":"exa","score":item.get("score"),"author":item.get("author")}))
        return output

    def _search_tavily(self, request: IntelligenceRequest, query: str) -> list[Evidence]:
        key = os.getenv("TAVILY_API_KEY")
        if not key: return []
        data = _json_request("https://api.tavily.com/search", method="POST",
            headers={"Authorization": f"Bearer {key}"},
            payload={"query":query[:500],"topic":"general","search_depth":"basic",
                     "max_results":min(self.max_results,6),"include_answer":False,"include_raw_content":False},
            timeout=15)
        results = data.get("results", [])
        output = []
        for item in results[:self.max_results] if isinstance(results, list) else []:
            if not isinstance(item, dict) or not item.get("url"): continue
            output.append(Evidence(source="tavily-web-search", title=str(item.get("title") or item["url"]),
                retrieved_at=_utc_now(), published_at=item.get("published_date"), content=str(item.get("content") or "")[:5000],
                url=str(item["url"]), language=request.language or "en", locale=request.locale,
                confidence=float(item.get("score") or 0.68),
                metadata={"provider":"tavily","score":item.get("score"),"published_date":item.get("published_date")}))
        return output

    def _search_brave(self, request: IntelligenceRequest, query: str) -> list[Evidence]:
        key = os.getenv("BRAVE_SEARCH_API_KEY")
        if not key: return []
        params = {"q":query[:500],"count":min(self.max_results,10),"country":"IN"}
        if request.language and re.fullmatch(r"[a-z]{2}", request.language.lower()):
            params["search_lang"] = request.language.lower()
        data = _json_request("https://api.search.brave.com/res/v1/web/search?"+urlencode(params),
            headers={"X-Subscription-Token":key}, timeout=15)
        web = data.get("web", {})
        results = web.get("results", []) if isinstance(web, dict) else []
        output = []
        for item in results[:self.max_results] if isinstance(results, list) else []:
            if not isinstance(item, dict) or not item.get("url"): continue
            output.append(Evidence(source="brave-web-search", title=str(item.get("title") or item["url"]),
                retrieved_at=_utc_now(), published_at=item.get("page_age"), content=str(item.get("description") or "")[:5000],
                url=str(item["url"]), language=request.language or "en", locale=request.locale,
                confidence=0.74, metadata={"provider":"brave","page_age":item.get("page_age")}))
        return output

    def _search_perplexity(self, request: IntelligenceRequest, query: str) -> list[Evidence]:
        """Retrieve ranked live web evidence from Perplexity Search API."""
        key = os.getenv("PERPLEXITY_API_KEY")
        if not key:
            return []
        data = _json_request(
            "https://api.perplexity.ai/search",
            method="POST",
            headers={"Authorization": f"Bearer {key}"},
            payload={"query": query[:500], "max_results": min(self.max_results, 6)},
            timeout=18,
        )
        results = data.get("results", [])
        output: list[Evidence] = []
        for item in results[:self.max_results] if isinstance(results, list) else []:
            if not isinstance(item, dict) or not item.get("url"):
                continue
            url = str(item["url"])
            output.append(Evidence(
                source="perplexity-web-search",
                title=str(item.get("title") or url),
                retrieved_at=_utc_now(),
                published_at=item.get("date") or item.get("published_date"),
                content=str(item.get("snippet") or item.get("text") or item.get("content") or "")[:5000],
                url=url,
                language=request.language or "en",
                locale=request.locale,
                confidence=0.78,
                metadata={"provider": "perplexity", "score": item.get("score"), "last_updated": item.get("last_updated")},
            ))
        return output

    def _search_jina(self, request: IntelligenceRequest, query: str) -> list[Evidence]:
        """Search web pages through Jina Search; requires a Jina API key."""
        key = os.getenv("JINA_API_KEY")
        if not key:
            return []
        data = _json_request(
            "https://s.jina.ai/search",
            method="POST",
            headers={"Authorization": f"Bearer {key}", "Accept": "application/json"},
            payload={"q": query[:500], "num": min(self.max_results, 6)},
            timeout=20,
            max_bytes=3_000_000,
        )
        results = data.get("data", data.get("results", []))
        output: list[Evidence] = []
        for item in results[:self.max_results] if isinstance(results, list) else []:
            if not isinstance(item, dict):
                continue
            url = item.get("url") or item.get("link")
            if not url:
                continue
            content = item.get("content") or item.get("description") or item.get("snippet") or ""
            output.append(Evidence(
                source="jina-web-search",
                title=str(item.get("title") or url),
                retrieved_at=_utc_now(),
                published_at=item.get("published_at") or item.get("date"),
                content=str(content)[:5000],
                url=str(url),
                language=request.language or "en",
                locale=request.locale,
                confidence=0.75,
                metadata={"provider": "jina", "score": item.get("score"), "engine": "jina-search"},
            ))
        return output

    def _search_wikipedia(self, request: IntelligenceRequest, query: str) -> list[Evidence]:
        query = self.reflexion.prepare_query("wikipedia", query)
        language = (request.language or "en").strip().lower()
        if not re.fullmatch(r"[a-z]{2,3}", language):
            language = "en"
        params = urlencode({
            "action": "query", "list": "search", "srsearch": query[:400],
            "srlimit": self.max_results, "format": "json", "utf8": 1,
        })
        url = f"https://{language}.wikipedia.org/w/api.php?{params}"
        try:
            data = self.reflexion.execute("wikipedia", query, lambda: _json_request(url, headers={"User-Agent": "UIE/0.5 (public knowledge retrieval)"}),
                                          is_empty=lambda payload: not bool((payload.get("query", {}).get("search", []) if isinstance(payload.get("query"), dict) else [])))
        except (RuntimeError, TypeError, ValueError):
            return []
        query_data = data.get("query", {})
        results = query_data.get("search", []) if isinstance(query_data, dict) else []
        evidence: list[Evidence] = []
        if not isinstance(results, list):
            return evidence
        for item in results:
            if not isinstance(item, dict) or not item.get("title") or not isinstance(item.get("pageid"), int):
                continue
            snippet = re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", str(item.get("snippet") or "")))).strip()
            evidence.append(Evidence(
                source="wikipedia-public-api",
                title=str(item["title"]),
                retrieved_at=_utc_now(),
                content=snippet,
                url=f"https://{language}.wikipedia.org/?curid={item['pageid']}",
                language=request.language or language,
                locale=request.locale,
                confidence=0.55,
                metadata={"provider": "wikipedia", "page_id": item["pageid"]},
            ))
        return evidence

    def _search_europe_pmc(self, request: IntelligenceRequest, query: str) -> list[Evidence]:
        query = self.reflexion.prepare_query("europe-pmc", query)
        params = urlencode({
            "query": query[:400], "format": "json", "pageSize": self.max_results,
            "resultType": "core",
        })
        url = f"https://www.ebi.ac.uk/europepmc/webservices/rest/search?{params}"
        try:
            data = self.reflexion.execute("europe-pmc", query, lambda: _json_request(url, headers={"User-Agent": "UIE/0.5 (public biomedical research)"}),
                                          is_empty=lambda payload: not bool((payload.get("resultList", {}).get("result", []) if isinstance(payload.get("resultList"), dict) else [])))
        except (RuntimeError, TypeError, ValueError):
            return []
        result_list = data.get("resultList", {})
        results = result_list.get("result", []) if isinstance(result_list, dict) else []
        evidence: list[Evidence] = []
        if not isinstance(results, list):
            return evidence
        for item in results:
            if not isinstance(item, dict) or not item.get("title"):
                continue
            pmid, pmcid, doi = item.get("pmid"), item.get("pmcid"), item.get("doi")
            if pmid:
                result_url = f"https://europepmc.org/article/MED/{pmid}"
            elif pmcid:
                normalized_pmcid = str(pmcid)
                if not normalized_pmcid.startswith("PMC"):
                    normalized_pmcid = f"PMC{normalized_pmcid}"
                result_url = f"https://europepmc.org/article/{normalized_pmcid}"
            elif doi:
                result_url = f"https://doi.org/{doi}"
            else:
                result_url = "https://europepmc.org/search?" + urlencode({"query": query})
            abstract = str(item.get("abstractText") or "").strip()
            if not abstract:
                abstract = " ".join(str(part) for part in (item.get("journalTitle"), item.get("pubYear")) if part)
            evidence.append(Evidence(
                source="europe-pmc-public-api",
                title=str(item["title"]),
                retrieved_at=_utc_now(),
                content=abstract[:4000],
                url=result_url,
                language=request.language or "en",
                locale=request.locale,
                confidence=0.7,
                metadata={"provider": "europe-pmc", "publication_year": item.get("pubYear"), "journal": item.get("journalTitle"), "pmid": pmid, "doi": doi},
            ))
        return evidence


class OpenAIResponsesReasoningProvider:
    """Reason over retrieved evidence through OpenAI's Responses API.

    Uses OPENAI_API_KEY and OPENAI_MODEL. The Responses API is the current API
    surface for new OpenAI integrations.
    """

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        base_url: str | None = None,
    ):
        self.api_key = api_key or os.getenv("OPENAI_API_KEY")
        self.model = model or os.getenv("OPENAI_MODEL", "gpt-6-luna")
        self.base_url = (base_url or os.getenv(
            "OPENAI_BASE_URL", "https://api.openai.com/v1"
        )).rstrip("/")

    def reason(
        self,
        request: IntelligenceRequest,
        evidence: list[Evidence] | tuple[Evidence, ...],
    ) -> IntelligenceResponse:
        if not self.api_key:
            raise RuntimeError("OPENAI_API_KEY is not configured")

        evidence_block = "\n\n".join(
            f"[{idx}] {item.title}\nSource: {item.source}\nURL: {item.url or 'n/a'}\n"
            f"{item.content}"
            for idx, item in enumerate(evidence, start=1)
        )
        system = (
            "You are the reasoning layer of a domain-agnostic intelligence engine. "
            "Use the supplied evidence, distinguish facts from uncertainty, and do "
            "not invent citations. If evidence is insufficient, say so. Respect all "
            "request constraints and return a concise useful answer."
        )
        user = (
            f"Goal: {request.goal}\n"
            f"Language: {request.language or 'en'}\n"
            f"Locale: {request.locale or 'global'}\n"
            f"Context: {json.dumps(dict(request.context), ensure_ascii=False)}\n"
            f"Constraints: {json.dumps(dict(request.constraints), ensure_ascii=False)}\n\n"
            f"Evidence:\n{evidence_block or 'No evidence was retrieved.'}"
        )
        data = _json_request(
            f"{self.base_url}/responses",
            method="POST",
            headers={"Authorization": f"Bearer {self.api_key}"},
            payload={
                "model": self.model,
                "input": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
            },
        )
        answer = data.get("output_text")
        if not answer:
            parts: list[str] = []
            for item in data.get("output", []):
                for content in item.get("content", []) if isinstance(item, dict) else []:
                    if isinstance(content, dict) and content.get("type") == "output_text":
                        parts.append(str(content.get("text", "")))
            answer = "\n".join(p for p in parts if p).strip()
        if not answer:
            raise RuntimeError("Reasoning provider returned no output text")

        return IntelligenceResponse(
            answer=answer,
            evidence=evidence,
            confidence=None,
            metadata={
                "provider": "openai-responses",
                "model": self.model,
                "response_id": data.get("id"),
                "usage": data.get("usage", {}),
            },
        )
