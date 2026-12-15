"""Free PubMed retrieval for evidence-based dental research.

PubMed metadata and abstracts are public. Full text is linked only when a
publisher/PMC record makes it openly available; this module never bypasses
publisher access controls.
"""
from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .contracts import Evidence, IntelligenceRequest


def _get(url: str, timeout: float = 12.0) -> bytes:
    request = Request(url, headers={"User-Agent": "Oralyn-UIE/1.0 (dental evidence retrieval)"})
    with urlopen(request, timeout=timeout) as response:
        data = response.read(2_000_001)
    if len(data) > 2_000_000:
        raise RuntimeError("PubMed response exceeded size limit")
    return data


class PubMedDentalEvidenceProvider:
    """Search PubMed for dental literature and return traceable evidence records."""

    DENTAL_TERMS = re.compile(
        r"\b(dent(al|ist|istry)|tooth|teeth|oral|periodont(al|ics)|"
        r"endodont(ics|ic)|orthodont(ics|ic)|prosthodont(ics|ic)|"
        r"implant(s|ology)?|caries|gingiv(a|itis)|dentin|enamel|"
        r"pulp(itis)?|root canal|oral surgery|oral medicine)\b",
        re.IGNORECASE,
    )

    def __init__(self, max_results: int = 6, email: str | None = None):
        self.max_results = max(1, min(int(max_results), 10))
        self.email = email or os.getenv("NCBI_EMAIL")

    @classmethod
    def is_dental_query(cls, query: str) -> bool:
        return bool(cls.DENTAL_TERMS.search(query))

    def search(self, request: IntelligenceRequest) -> list[Evidence]:
        query = request.goal.strip()
        if not query or not self.is_dental_query(query):
            return []
        params = {
            "db": "pubmed",
            "term": query[:350],
            "retmax": str(self.max_results),
            "sort": "relevance",
            "retmode": "json",
        }
        if self.email:
            params["email"] = self.email
        base = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"
        search = _get(base + "esearch.fcgi?" + urlencode(params))
        import json
        ids = json.loads(search.decode("utf-8")).get("esearchresult", {}).get("idlist", [])
        ids = [str(value) for value in ids[:self.max_results] if str(value).isdigit()]
        if not ids:
            return []
        fetch_params = {"db": "pubmed", "id": ",".join(ids), "retmode": "xml"}
        if self.email:
            fetch_params["email"] = self.email
        root = ET.fromstring(_get(base + "efetch.fcgi?" + urlencode(fetch_params)))
        retrieved = datetime.now(UTC).isoformat()
        evidence: list[Evidence] = []
        for article in root.findall(".//PubmedArticle"):
            pmid = (article.findtext(".//PMID") or "").strip()
            title = " ".join("".join(article.find(".//ArticleTitle").itertext()).split()) if article.find(".//ArticleTitle") is not None else ""
            if not pmid or not title:
                continue
            abstract_parts = []
            for node in article.findall(".//Abstract/AbstractText"):
                text = " ".join("".join(node.itertext()).split())
                label = node.attrib.get("Label") or node.attrib.get("NlmCategory")
                if text:
                    abstract_parts.append(f"{label}: {text}" if label else text)
            journal = (article.findtext(".//Journal/Title") or "").strip()
            pub_date = article.find(".//PubDate")
            published = ""
            if pub_date is not None:
                published = " ".join(part.text.strip() for part in list(pub_date) if part.text and part.text.strip())
            doi = ""
            for ident in article.findall(".//ArticleId"):
                if ident.attrib.get("IdType") == "doi":
                    doi = (ident.text or "").strip()
                    break
            pmc_id = ""
            for ident in article.findall(".//ArticleId"):
                if ident.attrib.get("IdType") == "pmc":
                    pmc_id = (ident.text or "").strip()
                    break
            url = f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/"
            content = " ".join(abstract_parts)[:5000]
            if journal:
                content = (f"Journal: {journal}. " + content).strip()
            evidence.append(Evidence(
                source="pubmed-ncbi",
                title=title,
                retrieved_at=retrieved,
                content=content or "PubMed record retrieved; abstract not available in this record.",
                url=url,
                published_at=published or None,
                language=request.language or "en",
                locale=request.locale,
                confidence=0.78 if content else 0.55,
                metadata={
                    "provider": "pubmed",
                    "pmid": pmid,
                    "doi": doi or None,
                    "pmcid": pmc_id or None,
                    "full_text_open_access": bool(pmc_id),
                    "evidence_type": "bibliographic_record_and_abstract",
                    "clinical_interpretation": "not_performed",
                },
            ))
        return evidence
